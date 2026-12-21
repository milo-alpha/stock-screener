"""Common dataset envelope (Sol Phase 2).

Every dataset the UI reads carries the same provenance shape, so a
stalled provider can never masquerade as fresh data or as zero
matches: status is one of fresh|stale|pending|unavailable|
not_applicable, distinct from any evaluator pass/fail outcome.
Observation time (when the source says the value is from) is kept
separate from fetched/computed time (when we got it).
"""
from datetime import datetime, timezone

SCHEMA_VERSION = "muse.envelope.v1"
STATUSES = ("fresh", "stale", "pending", "unavailable", "not_applicable")


def _iso(epoch):
    if epoch is None:
        return None
    if isinstance(epoch, str):
        return epoch
    return datetime.fromtimestamp(float(epoch), timezone.utc).isoformat()


def coverage(expected=None, actual=None, complete_through=None):
    ratio = None
    if expected:
        ratio = round((actual or 0) / expected, 6)
    return {"expected": expected, "actual": actual, "ratio": ratio,
            "completeThrough": complete_through}


def make_envelope(dataset, status, data=None, source=None, observed_at=None,
                  fetched_at=None, computed_at=None, coverage=None,
                  release_id=None, reason=None, security_id=None):
    env = {"schemaVersion": SCHEMA_VERSION, "dataset": dataset,
           "status": status, "data": data, "source": source,
           "observedAt": _iso(observed_at), "fetchedAt": _iso(fetched_at),
           "computedAt": _iso(computed_at),
           "coverage": coverage or globals()["coverage"](), "releaseId": release_id,
           "reason": reason, "securityId": security_id}
    validate_envelope(env)
    return env


def validate_envelope(env):
    if not isinstance(env, dict):
        raise ValueError("envelope must be a dict")
    if env.get("schemaVersion") != SCHEMA_VERSION:
        raise ValueError(f"bad envelope schemaVersion {env.get('schemaVersion')!r}")
    if not env.get("dataset"):
        raise ValueError("envelope dataset required")
    if env.get("status") not in STATUSES:
        raise ValueError(f"bad envelope status {env.get('status')!r}")
    cov = env.get("coverage") or {}
    exp, act = cov.get("expected"), cov.get("actual")
    if exp is not None and act is not None and act > exp:
        raise ValueError("coverage actual exceeds expected")
    if env["status"] in ("fresh", "stale") and env.get("data") is None:
        raise ValueError(f"{env['status']} envelope must carry data")
    if env["status"] in ("pending", "unavailable") and env.get("data") is not None:
        raise ValueError(f"{env['status']} envelope must not carry current data")
    return env
