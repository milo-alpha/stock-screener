"""Durable job queue: single-flight enqueue, fenced leases, backoff.

Invariants (Sol Phase 0): at most one active job per job_key (partial
unique index); a worker that lost its lease cannot complete/fail the job
(fencing token + lease expiry checked on every transition); expired
leases are reclaimable.
"""
import json
import uuid

LEASE_SECONDS = 60.0
BACKOFF_BASE = 5.0
BACKOFF_CAP = 900.0


class StaleLease(Exception):
    """The caller's lease token no longer owns the job."""


class JobStore:
    def __init__(self, conn, clock):
        self.conn = conn
        self.clock = clock

    def enqueue(self, job_key, kind, payload=None, priority=100,
                max_attempts=5, run_at=None):
        """Insert if no active job with this key; return (job_id, created)."""
        now = self.clock()
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO jobs(job_key,kind,payload_json,priority,"
            "max_attempts,next_attempt_at,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (job_key, kind, json.dumps(payload or {}), priority, max_attempts,
             now if run_at is None else run_at, now, now))
        if cur.rowcount == 1:
            return cur.lastrowid, True
        row = self.conn.execute(
            "SELECT id FROM jobs WHERE job_key=? AND state IN ('pending','running')",
            (job_key,)).fetchone()
        return (row[0] if row else None), False

    def expedite(self, job_key, run_at):
        """Pull a pending job forward (never push it back). True if moved.

        A scheduled future poll must not block a stale read from
        admitting an immediate refresh (Phase 3 CNN cadence)."""
        cur = self.conn.execute(
            "UPDATE jobs SET next_attempt_at=?, updated_at=? "
            "WHERE job_key=? AND state='pending' AND next_attempt_at>?",
            (run_at, self.clock(), job_key, run_at))
        return cur.rowcount == 1

    def claim(self, kind=None):
        """Claim the next due job (or reclaim an expired lease).

        Returns dict with lease_token, or None if nothing is claimable.
        """
        now = self.clock()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            sql = ("SELECT * FROM jobs WHERE "
                   "((state='pending' AND next_attempt_at<=?) "
                   " OR (state='running' AND lease_until<?))")
            args = [now, now]
            if kind:
                sql += " AND kind=?"
                args.append(kind)
            sql += " ORDER BY priority, next_attempt_at, id LIMIT 1"
            row = self.conn.execute(sql, args).fetchone()
            if row is None:
                self.conn.execute("COMMIT")
                return None
            token = uuid.uuid4().hex
            self.conn.execute(
                "UPDATE jobs SET state='running', lease_token=?, "
                "lease_until=?, heartbeat_at=?, updated_at=? WHERE id=?",
                (token, now + LEASE_SECONDS, now, now, row["id"]))
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise
        job = dict(row)
        job.update(state="running", lease_token=token,
                   lease_until=now + LEASE_SECONDS,
                   payload=json.loads(job.pop("payload_json")))
        return job

    def _transition(self, job_id, token, assignments, args):
        now = self.clock()
        cur = self.conn.execute(
            f"UPDATE jobs SET {assignments}, updated_at=? WHERE id=? "
            "AND state='running' AND lease_token=? AND lease_until>=?",
            (*args, now, job_id, token, now))
        if cur.rowcount != 1:
            raise StaleLease(f"job {job_id} lease lost")

    def heartbeat(self, job_id, token):
        now = self.clock()
        self._transition(job_id, token,
                         "lease_until=?, heartbeat_at=?",
                         (now + LEASE_SECONDS, now))

    def complete(self, job_id, token):
        self._transition(job_id, token,
                         "state='done', lease_token=NULL, lease_until=NULL", ())

    def reschedule(self, job_id, token, run_at, error=None):
        """Back to pending at run_at without consuming an attempt (429/gate)."""
        self._transition(
            job_id, token,
            "state='pending', next_attempt_at=?, lease_token=NULL, "
            "lease_until=NULL, last_error=?", (run_at, error))

    def fail(self, job_id, token, error):
        """Consume an attempt; exponential backoff, dead after max_attempts."""
        row = self.conn.execute(
            "SELECT attempts, max_attempts FROM jobs WHERE id=?",
            (job_id,)).fetchone()
        attempts = row["attempts"] + 1
        now = self.clock()
        if attempts >= row["max_attempts"]:
            self._transition(
                job_id, token,
                "state='dead', attempts=?, lease_token=NULL, "
                "lease_until=NULL, last_error=?", (attempts, str(error)))
            return "dead"
        delay = min(BACKOFF_BASE * (2 ** (attempts - 1)), BACKOFF_CAP)
        self._transition(
            job_id, token,
            "state='pending', attempts=?, next_attempt_at=?, "
            "lease_token=NULL, lease_until=NULL, last_error=?",
            (attempts, now + delay, str(error)))
        return "pending"

    def get(self, job_id):
        row = self.conn.execute("SELECT * FROM jobs WHERE id=?",
                                (job_id,)).fetchone()
        return dict(row) if row else None

    def active_count(self, job_key=None):
        sql = "SELECT COUNT(*) FROM jobs WHERE state IN ('pending','running')"
        args = []
        if job_key:
            sql += " AND job_key=?"
            args.append(job_key)
        return self.conn.execute(sql, args).fetchone()[0]
