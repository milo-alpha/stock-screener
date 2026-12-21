"""Pattern event persistence + forward paper tracking (FSD §7).
Store: data/events.json. Idempotent upsert by symbol|pattern|pivot|triggered/firstSeen.
Paper returns filled only from bars that actually exist after entry; else null."""
from __future__ import annotations
import json
from datetime import datetime, timezone
from pathlib import Path
from . import data as D

STORE = D.DATA / "events.json"
ACTIVE = ("candidate", "confirmed", "weak_breakout")


def _load(path=STORE):
    if Path(path).exists():
        try:
            return json.loads(Path(path).read_text())
        except Exception:
            return {"events": []}
    return {"events": []}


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
    if future and invalidation is not None:
        out["invalidatedWithin20d"] = any(float(c) <= invalidation for c in future)
    return out


def upsert_events(results, bars_map, as_of, path=STORE):
    store = _load(path)
    by_key = {}
    for e in store.get("events", []):
        k="|".join(e["key"].split("|")[:3]); e=dict(e); e["key"]=k
        if k not in by_key or e.get("firstSeenAsOf","9999") < by_key[k].get("firstSeenAsOf","9999"): by_key[k]=e
    added = updated = 0
    for r in results:
        pat = r.get("pat") or {}
        if pat.get("state") not in ACTIVE or not pat.get("pattern"):
            continue
        key = f"{r['symbol']}|{pat['pattern']}|{pat.get('pivot')}"
        entry_date = pat.get("confirmed_at") or pat.get("triggered_at")
        rec = {"key": key, "symbol": r["symbol"], "pattern": pat["pattern"],
               "state": pat["state"], "pivot": pat.get("pivot"),
               "invalidation": pat.get("invalidation"),
               "triggeredAt": pat.get("triggered_at"),
               "confirmedAt": pat.get("confirmed_at"),
               "confirmVolRatio": pat.get("confirm_vol_ratio"),
               "firstSeenAsOf": by_key.get(key, {}).get("firstSeenAsOf", as_of),
               "lastSeenAsOf": as_of,
               "paper": _paper(bars_map.get(r["symbol"]), entry_date, pat.get("invalidation"))}
        if key in by_key:
            if by_key[key] != rec:
                updated += 1
            by_key[key] = rec
        else:
            by_key[key] = rec; added += 1
    # refresh paper fields for older events too (future bars may now exist)
    for e in by_key.values():
        entry_date = e.get("confirmedAt") or e.get("triggeredAt")
        e["paper"] = _paper(bars_map.get(e["symbol"]), entry_date, e.get("invalidation"))
    store = {"updatedAt": datetime.now(timezone.utc).isoformat(),
             "events": sorted(by_key.values(), key=lambda e: e["key"])}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(store, ensure_ascii=False, indent=1))
    states = {}
    for e in store["events"]:
        states[e["state"]] = states.get(e["state"], 0) + 1
    return {"store": str(path), "totalEvents": len(store["events"]),
            "addedThisScan": added, "updatedThisScan": updated, "byState": states,
            "paperMatured20d": sum(1 for e in store["events"]
                                    if e["paper"].get("return_20d") is not None)}
