"""Pattern event persistence + forward paper tracking (FSD §7).
Store: data/events.json. Idempotent upsert by symbol|pattern|pivot|triggered/firstSeen.
Paper returns filled only from bars that actually exist after entry; else null."""
from __future__ import annotations
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from . import data as D

STORE = D.DATA / "events.json"
ACTIVE = ("candidate", "confirmed", "weak_breakout")


def _load(path=STORE):
    """(store, quarantined_path_or_None).

    A corrupt store is NEVER silently treated as empty: the old
    behaviour let the next upsert overwrite the file and wipe all
    event history. The corrupt bytes are quarantined aside
    (preserved for recovery) and the caller starts fresh, with the
    quarantine surfaced in its result.
    """
    path = Path(path)
    if not path.exists():
        return {"events": []}, None
    try:
        store = json.loads(path.read_text())
        if not isinstance(store, dict) or \
                not isinstance(store.get("events"), list):
            raise ValueError("events store shape invalid")
        return store, None
    except Exception:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        quarantine = path.with_name(
            f"{path.name}.corrupt-{stamp}-{os.getpid()}")
        try:
            path.replace(quarantine)
        except OSError:
            # Cannot preserve it: refuse to proceed rather than
            # overwrite the only copy.
            raise RuntimeError(
                f"corrupt events store at {path}; quarantine failed, "
                "refusing to overwrite")
        return {"events": []}, str(quarantine)


def _write_atomic(path, store):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    tmp.write_text(json.dumps(store, ensure_ascii=False, indent=1))
    with open(tmp, "rb") as f:
        os.fsync(f.fileno())
    tmp.replace(path)  # atomic: readers never see a torn store


def _paper(bars, entry_date, invalidation):
    """return_5d/10d/20d from entry close; null until that many future bars exist."""
    out = {"entryDate": entry_date, "entryClose": None,
           "return_5d": None, "return_10d": None, "return_20d": None,
           "invalidatedWithin20d": None}
    if not bars or not entry_date:
        return out
    dates, closes = bars.get("dates") or [], bars.get("close") or []
    if entry_date not in dates:
        return out
    i = dates.index(entry_date)
    if closes[i] is None:
        return out
    entry = float(closes[i]); out["entryClose"] = entry
    for n in (5, 10, 20):
        if i + n < len(closes) and closes[i + n] is not None:
            out[f"return_{n}d"] = round((float(closes[i + n]) / entry - 1) * 100, 3)
    future = [c for c in closes[i + 1:i + 21] if c is not None]
    if invalidation is not None and future:
        if any(float(c) <= invalidation for c in future):
            out["invalidatedWithin20d"] = True
        elif len(closes) - i - 1 >= 20 and len(future) >= 20:
            # False is only definitive once the whole 20d window
            # has been observed; a partial window is unknown.
            out["invalidatedWithin20d"] = False
    return out


def _merge_paper(old, new):
    """Monotonic paper merge: a field once observed never regresses
    to null (or True -> False) because a later partial/limited scan
    lacks the symbol, its bars, or the entry date. A different
    entry date is a different paper trade and replaces wholesale.
    """
    if not old or old.get("entryDate") != new.get("entryDate"):
        return new
    merged = dict(new)
    for k in ("entryClose", "return_5d", "return_10d", "return_20d"):
        if merged.get(k) is None and old.get(k) is not None:
            merged[k] = old[k]
    if old.get("invalidatedWithin20d") is True:
        merged["invalidatedWithin20d"] = True
    elif merged.get("invalidatedWithin20d") is None:
        merged["invalidatedWithin20d"] = \
            old.get("invalidatedWithin20d")
    return merged


def upsert_events(results, bars_map, as_of, path=STORE):
    store, quarantined = _load(path)
    by_key = {}
    for e in store.get("events", []):
        k="|".join(e["key"].split("|")[:3]); e=dict(e); e["key"]=k
        if k not in by_key or e.get("firstSeenAsOf","9999") < by_key[k].get("firstSeenAsOf","9999"): by_key[k]=e
    added = updated = 0
    rank = {"candidate": 0, "weak_breakout": 1, "confirmed": 2}
    for r in results:
        pat = r.get("pat") or {}
        if not pat.get("pattern"):
            continue
        key = f"{r['symbol']}|{pat['pattern']}|{pat.get('pivot')}"
        if pat.get("state") not in ACTIVE:
            # A scanned symbol whose setup died updates the stored
            # event to its terminal state; a symbol absent from a
            # partial scan is untouched (not evidence of death).
            if key in by_key and pat.get("state") in (
                    "invalidated", "expired"):
                if by_key[key].get("state") != pat["state"]:
                    updated += 1
                by_key[key]["state"] = pat["state"]
                by_key[key]["lastSeenAsOf"] = as_of
            continue
        old = by_key.get(key, {})
        # State never regresses (confirmed -> candidate on a later
        # detector window is a labelling artefact, not un-confirming
        # the event); entry dates keep the earliest observed.
        state = pat["state"]
        if rank.get(old.get("state"), -1) > rank.get(state, -1):
            state = old["state"]
        triggered = min([d for d in (old.get("triggeredAt"),
                                     pat.get("triggered_at")) if d],
                        default=None)
        confirmed = min([d for d in (old.get("confirmedAt"),
                                     pat.get("confirmed_at")) if d],
                        default=None)
        entry_date = confirmed or triggered
        rec = {"key": key, "symbol": r["symbol"], "pattern": pat["pattern"],
               "state": state, "pivot": pat.get("pivot"),
               "invalidation": pat.get("invalidation"),
               "triggeredAt": triggered,
               "confirmedAt": confirmed,
               "confirmVolRatio": pat.get("confirm_vol_ratio")
               if pat.get("confirm_vol_ratio") is not None
               else old.get("confirmVolRatio"),
               "firstSeenAsOf": old.get("firstSeenAsOf", as_of),
               "lastSeenAsOf": as_of,
               "paper": _merge_paper(
                   old.get("paper"),
                   _paper(bars_map.get(r["symbol"]), entry_date,
                          pat.get("invalidation")))}
        if key in by_key:
            if by_key[key] != rec:
                updated += 1
            by_key[key] = rec
        else:
            by_key[key] = rec; added += 1
    # Refresh paper fields for older events too (future bars may now
    # exist), monotonically: symbols absent from a partial/limited
    # scan (bars_map has no entry) keep their matured paper fields
    # instead of being wiped back to null.
    for e in by_key.values():
        entry_date = e.get("confirmedAt") or e.get("triggeredAt")
        e["paper"] = _merge_paper(
            e.get("paper"),
            _paper(bars_map.get(e["symbol"]), entry_date,
                   e.get("invalidation")))
    store = {"updatedAt": datetime.now(timezone.utc).isoformat(),
             "events": sorted(by_key.values(), key=lambda e: e["key"])}
    _write_atomic(path, store)
    states = {}
    for e in store["events"]:
        states[e["state"]] = states.get(e["state"], 0) + 1
    return {"store": str(path), "quarantinedCorruptStore": quarantined,
            "totalEvents": len(store["events"]),
            "addedThisScan": added, "updatedThisScan": updated, "byState": states,
            "paperMatured20d": sum(1 for e in store["events"]
                                    if e["paper"].get("return_20d") is not None)}
