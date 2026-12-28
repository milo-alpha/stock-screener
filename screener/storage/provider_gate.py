"""Per-provider request gate (Sol Phase 1 Yahoo containment).

One shared policy per provider across all workers/processes (state in
SQLite, not memory): at most 1 request in flight, minimum spacing
between request starts, and a durable 429 cooldown honouring
Retry-After. After cooldown the next acquire is the half-open probe:
success resets the cooldown level, another 429 doubles it (cap 6h).
"""
import uuid
from email.utils import parsedate_to_datetime
from datetime import timezone

SPACING_SECONDS = 5.0        # 1 request per 5s (conservative experiment)
INFLIGHT_LEASE = 60.0
COOLDOWN_BASE = 600.0        # 10 min when no Retry-After
COOLDOWN_CAP = 6 * 3600.0


class Cooldown(Exception):
    def __init__(self, retry_at):
        self.retry_at = retry_at
        super().__init__(f"provider in cooldown until {retry_at}")


class GateBusy(Exception):
    """Spacing or in-flight limit; retry_at is when to try again."""
    def __init__(self, retry_at):
        self.retry_at = retry_at
        super().__init__(f"gate busy until {retry_at}")


def parse_retry_after(value, now):
    """Retry-After header: delta-seconds or HTTP-date. None if unusable."""
    if value is None:
        return None
    value = str(value).strip()
    if value.isdigit():
        return float(value)
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return max(0.0, dt.timestamp() - now)


class ProviderGate:
    def __init__(self, conn, clock, spacing=SPACING_SECONDS):
        self.conn = conn
        self.clock = clock
        self.spacing = spacing

    def _row(self, provider):
        self.conn.execute(
            "INSERT OR IGNORE INTO provider_state(provider) VALUES (?)",
            (provider,))
        return self.conn.execute(
            "SELECT * FROM provider_state WHERE provider=?",
            (provider,)).fetchone()

    def acquire(self, provider):
        """Reserve the single in-flight slot; returns a fencing token.

        Raises Cooldown during a 429 cooldown, GateBusy when another
        request is in flight or spacing has not elapsed. Never sleeps:
        callers reschedule instead of blocking.
        """
        now = self.clock()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            row = self._row(provider)
            if row["cooldown_until"] > now:
                raise Cooldown(row["cooldown_until"])
            if row["inflight_token"] and row["inflight_until"] > now:
                raise GateBusy(row["inflight_until"])
            if row["next_allowed_at"] > now:
                raise GateBusy(row["next_allowed_at"])
            token = uuid.uuid4().hex
            self.conn.execute(
                "UPDATE provider_state SET inflight_token=?, "
                "inflight_until=?, next_allowed_at=?, updated_at=? "
                "WHERE provider=?",
                (token, now + INFLIGHT_LEASE, now + self.spacing, now,
                 provider))
            self.conn.execute("COMMIT")
            return token
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def release(self, provider, token, success=True):
        """Fenced release; True iff this token still owned the slot."""
        now = self.clock()
        if success:
            cur = self.conn.execute(
                "UPDATE provider_state SET inflight_token=NULL, "
                "cooldown_level=0, updated_at=? WHERE provider=? "
                "AND inflight_token=?", (now, provider, token))
        else:
            cur = self.conn.execute(
                "UPDATE provider_state SET inflight_token=NULL, updated_at=? "
                "WHERE provider=? AND inflight_token=?",
                (now, provider, token))
        return cur.rowcount == 1

    def heartbeat(self, provider, token):
        """Extend the in-flight lease iff token still owns the slot."""
        now = self.clock()
        cur = self.conn.execute(
            "UPDATE provider_state SET inflight_until=?, updated_at=? "
            "WHERE provider=? AND inflight_token=?",
            (now + INFLIGHT_LEASE, now, provider, token))
        return cur.rowcount == 1

    def record_429(self, provider, token, retry_after=None):
        """Durable cooldown. Retry-After is a floor, capped at 6h.

        Transactional: the level read and the update are one
        BEGIN IMMEDIATE unit, so concurrent 429s cannot both read
        the same level. If the slot was reclaimed after lease
        expiry (token no longer current, so the fenced update
        matches 0 rows) the cooldown is still recorded -- a real
        429 must never be a silent no-op -- but the new owner's
        in-flight slot is left untouched. cooldown_until only
        ever moves forward.
        """
        now = self.clock()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            row = self._row(provider)
            level = row["cooldown_level"]
            backoff = min(COOLDOWN_BASE * (2 ** level), COOLDOWN_CAP)
            delay = min(max(backoff, retry_after or 0.0), COOLDOWN_CAP)
            until = max(now + delay, row["cooldown_until"] or 0.0)
            cur = self.conn.execute(
                "UPDATE provider_state SET cooldown_until=?, "
                "cooldown_level=?, last_429_at=?, inflight_token=NULL, "
                "updated_at=? WHERE provider=? AND inflight_token=?",
                (until, level + 1, now, now, provider, token))
            if cur.rowcount != 1:
                # Slot reclaimed (or never held): record the
                # cooldown without clearing the current owner.
                self.conn.execute(
                    "UPDATE provider_state SET cooldown_until=?, "
                    "cooldown_level=?, last_429_at=?, updated_at=? "
                    "WHERE provider=?",
                    (until, level + 1, now, now, provider))
            self.conn.execute("COMMIT")
            return until
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def state(self, provider):
        return dict(self._row(provider))
