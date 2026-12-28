"""Atomic screener releases (Sol Phase 2).

A release is an immutable directory data/releases/<release_id>/
{manifest.json,payload.json}. Publication validates first, writes to
a temp dir, renames it into place, and only then swaps the single
DB pointer in one transaction -- readers see the old complete
release or the new complete one, never a half-written mix. A failed
validation or crash leaves the pointer (and last-good) untouched.
Rollback is a pointer swap back to a retained release after
re-verifying its content hash. Retention: newest `keep` releases
(default 5); the current release is never pruned.
"""
import hashlib
import json
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from .db import ROOT

DEFAULT_RELEASES = ROOT / "data" / "releases"
MIN_COVERAGE = 0.98      # Sol default: 98% valid-bar release gate
KEEP = 5
# publish() mints <UTC stamp>-<12 hex>[ -<pid> on collision].
RELEASE_ID_RE = re.compile(r"^\d{8}T\d{6}Z-[0-9a-f]{12}(-\d+)?$")


def valid_release_id(release_id):
    return isinstance(release_id, str) and \
        RELEASE_ID_RE.match(release_id) is not None


class ReleaseValidationError(Exception):
    pass


def _canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode()


def content_hash(payload):
    return hashlib.sha256(_canonical(payload)).hexdigest()


def validate_payload(payload, expected_count=None, min_coverage=MIN_COVERAGE):
    """Gate before publication. Returns coverage dict or raises.

    Rows come from payload['results'] (scan report) or payload['rows'].
    A row is valid with a symbol and a non-null close (or valid=True).
    """
    if not isinstance(payload, dict):
        raise ReleaseValidationError("payload must be a dict")
    rows = payload.get("results", payload.get("rows"))
    if not isinstance(rows, list) or not rows:
        raise ReleaseValidationError("payload has no rows/results")
    if not payload.get("asOf"):
        raise ReleaseValidationError("payload asOf required")
    symbols = [r.get("symbol") for r in rows if isinstance(r, dict)]
    if len(symbols) != len(rows) or not all(symbols):
        raise ReleaseValidationError("every row needs a symbol")
    if len(set(symbols)) != len(symbols):
        raise ReleaseValidationError("duplicate symbols in release rows")
    sids = [r["securityId"] for r in rows if r.get("securityId")]
    if len(set(sids)) != len(sids):
        raise ReleaseValidationError("duplicate securityIds in release rows")
    valid = sum(1 for r in rows
                if r.get("close") is not None or r.get("valid") is True)
    # Universe denominator: a limited/partial scan must never
    # publish as the current release. The declared full-universe
    # size in the payload wins over a caller-supplied expected_count
    # (passing len(results) made the coverage gate tautological),
    # and an explicitly partial payload is refused outright even
    # if its truncated coverage ratio would pass the gate.
    detail = payload.get("universeDetail") or {}
    declared = detail.get("unionCount") or \
        (payload.get("counts") or {}).get("universeSize")
    scanned = detail.get("scannedCount")
    if detail.get("isPartial") or (declared and scanned is not None
                                   and scanned < declared):
        raise ReleaseValidationError(
            f"partial scan ({scanned}/{declared} of universe) "
            "must not publish as a release")
    expected = max(expected_count or 0, declared or 0, len(rows)) \
        if declared else (expected_count or len(rows))
    ratio = valid / expected if expected else 0.0
    if ratio < min_coverage:
        raise ReleaseValidationError(
            f"coverage {valid}/{expected}={ratio:.3f} below gate {min_coverage}")
    return {"expected": expected, "actual": valid,
            "ratio": round(ratio, 6), "rowCount": len(rows)}


class ReleaseStore:
    def __init__(self, conn, clock, root=None, keep=KEEP):
        self.conn = conn
        self.clock = clock
        self.root = Path(root) if root else DEFAULT_RELEASES
        self.keep = keep

    # ------------------------------------------------------------ publish
    def publish(self, payload, expected_count=None, inputs=None,
                min_coverage=MIN_COVERAGE):
        cov = validate_payload(payload, expected_count, min_coverage)
        digest = content_hash(payload)
        now = self.clock()
        stamp = datetime.fromtimestamp(now, timezone.utc).strftime(
            "%Y%m%dT%H%M%SZ")
        release_id = f"{stamp}-{digest[:12]}"
        final = self.root / release_id
        if final.exists():  # identical content republished: idempotent
            if self._verify(release_id)["contentHash"] == digest:
                self._swap(release_id, now)
                return self.manifest(release_id)
            release_id = f"{release_id}-{os.getpid()}"
            final = self.root / release_id
        manifest = {"releaseId": release_id,
                    "schemaVersion": "muse.release.v1",
                    "createdAt": datetime.fromtimestamp(
                        now, timezone.utc).isoformat(),
                    "asOf": payload.get("asOf"),
                    "seriesSnapshotId": payload.get("seriesSnapshotId"),
                    "evidenceCutoffAt": payload.get("evidenceCutoffAt"),
                    "coverage": cov, "contentHash": digest,
                    "inputs": inputs or {}}
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.root / f".tmp-{release_id}-{os.getpid()}"
        try:
            tmp.mkdir(parents=True, exist_ok=False)
            (tmp / "payload.json").write_bytes(_canonical(payload))
            (tmp / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2))
            for name in ("payload.json", "manifest.json"):
                with open(tmp / name, "rb") as f:
                    os.fsync(f.fileno())
            tmp.rename(final)          # complete dir appears atomically
        except Exception:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        self.conn.execute(
            "INSERT OR IGNORE INTO releases(release_id,created_at,as_of,"
            "manifest_json) VALUES (?,?,?,?)",
            (release_id, now, manifest["asOf"],
             json.dumps(manifest, ensure_ascii=False)))
        self._swap(release_id, now)
        self._prune()
        return manifest

    def _swap(self, release_id, now):
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            cur = self.conn.execute(
                "SELECT current_release_id FROM release_pointer WHERE id=1"
            ).fetchone()[0]
            if cur != release_id:
                self.conn.execute(
                    "UPDATE release_pointer SET previous_release_id=?, "
                    "current_release_id=?, updated_at=? WHERE id=1",
                    (cur, release_id, now))
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def _prune(self):
        rows = self.conn.execute(
            "SELECT release_id FROM releases ORDER BY seq DESC").fetchall()
        current = self.current_id()
        keep_ids = {r[0] for r in rows[:self.keep]} | {current}
        for (rid,) in rows:
            if rid not in keep_ids:
                shutil.rmtree(self.root / rid, ignore_errors=True)
                self.conn.execute(
                    "DELETE FROM releases WHERE release_id=?", (rid,))

    # --------------------------------------------------------------- read
    def current_id(self):
        row = self.conn.execute(
            "SELECT current_release_id FROM release_pointer WHERE id=1"
        ).fetchone()
        return row[0] if row else None

    def previous_id(self):
        row = self.conn.execute(
            "SELECT previous_release_id FROM release_pointer WHERE id=1"
        ).fetchone()
        return row[0] if row else None

    def list(self):
        return [json.loads(r[0]) for r in self.conn.execute(
            "SELECT manifest_json FROM releases ORDER BY seq DESC")]

    def manifest(self, release_id):
        if not valid_release_id(release_id):
            raise ReleaseValidationError(
                f"release id format invalid: {release_id!r}")
        path = self.root / release_id / "manifest.json"
        if not path.exists():
            raise ReleaseValidationError(f"release not retained: {release_id}")
        return json.loads(path.read_text())

    def _verify(self, release_id):
        manifest = self.manifest(release_id)
        payload = json.loads(
            (self.root / release_id / "payload.json").read_text())
        if content_hash(payload) != manifest["contentHash"]:
            raise ReleaseValidationError(
                f"release {release_id} content hash mismatch")
        return manifest

    def get(self, release_id):
        """{manifest, payload} for a retained release (hash-verified)."""
        manifest = self._verify(release_id)
        payload = json.loads(
            (self.root / release_id / "payload.json").read_text())
        return {"manifest": manifest, "payload": payload}

    def current(self):
        """{manifest, payload} for the pointed release, or None."""
        rid = self.current_id()
        if not rid:
            return None
        return self.get(rid)

    def rollback(self, release_id=None):
        """Swap pointer back (default: previous). Hash re-verified first;
        the displaced current becomes previous, so rollback toggles."""
        target = release_id or self.previous_id()
        if not target:
            raise ReleaseValidationError("no previous release to roll back to")
        manifest = self._verify(target)
        self._swap(target, self.clock())
        return manifest
