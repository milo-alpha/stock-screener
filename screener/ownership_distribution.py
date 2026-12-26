"""SEC 13F primary ownership distribution export (diagnostic-only).

Computed from the pinned ownership profile payload
(``outputs/ownership-profile.json``). SEC 13F is the primary /
canonical ownership source. Yahoo holders data is diagnostics-only:
it is never an input here, never canonical, and never feeds a
median, bucket, or CAN SLIM I (see docs/ownership-next.md for the
Yahoo sample disposition: exact 37/518, report 2026-09-30,
retrieved 2026-12-21, 9 above 100% unclipped, diagnostic only).

Disposition accounting covers the whole universe: every ticker is
either known or unknown with a typed reason (unknown is never
coerced, dropped, or zero-filled).

Strict institutionalPct (denominator tier strict_exact /
strict_preceding_7d) values above 100% are denominator-mismatch /
flagged observations: they are listed explicitly and EXCLUDED from
the main median/quartiles/buckets -- never clamped to 100% and
never counted as-is in the main distribution. The approx
8-30d denominator tier is reported separately, labelled, with its
own >100% values excluded the same way. No composite score.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from pathlib import Path

VERSION = "ownership_distribution.v1"
OVER100_REASON = (
    "reported 13F shares exceed 100% of the XBRL shares-"
    "outstanding denominator (denominator mismatch / flagged: "
    "share-class, timing, or filing-scope mismatch); excluded "
    "from main median/quartiles/buckets, never clamped, not "
    "counted as-is")


def _quantile(sorted_values, q):
    """Linear-interpolation quantile (type 7), or None if empty."""
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    pos = q * (len(sorted_values) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return float(sorted_values[int(pos)])
    frac = pos - lo
    return float(sorted_values[lo] * (1 - frac)
                 + sorted_values[hi] * frac)


def summarize(values):
    """n/min/p10/q1/median/q3/p90/max/mean over finite values."""
    vals = sorted(float(v) for v in values
                  if v is not None and math.isfinite(float(v)))
    if not vals:
        return {"n": 0, "min": None, "p10": None, "q1": None,
                "median": None, "q3": None, "p90": None,
                "max": None, "mean": None}
    return {"n": len(vals), "min": vals[0],
            "p10": _quantile(vals, 0.10),
            "q1": _quantile(vals, 0.25),
            "median": _quantile(vals, 0.50),
            "q3": _quantile(vals, 0.75),
            "p90": _quantile(vals, 0.90), "max": vals[-1],
            "mean": sum(vals) / len(vals)}


def bucketize(values, edges, labels):
    """Counts in [edge_i, edge_{i+1}) buckets; last is >= edge."""
    if len(labels) != len(edges) + 1:
        raise ValueError("labels must be edges+1")
    counts = [0] * len(labels)
    for v in values:
        if v is None or not math.isfinite(float(v)):
            continue
        idx = 0
        while idx < len(edges) and float(v) >= edges[idx]:
            idx += 1
        counts[idx] += 1
    return [{"label": label, "count": count}
            for label, count in zip(labels, counts)]


_PCT_EDGES = [0.1 * i for i in range(1, 10)]
_PCT_LABELS = ["<10%"] + [f"{i*10}-<{i*10+10}%"
                          for i in range(1, 9)] + ["90-100%"]


def _pct_block(entries, tier_label):
    """entries: [(symbol, value, ticker)] for one denominator tier.

    Main stats/buckets cover value <= 1 only; >1 listed excluded.
    """
    main = [(s, v) for s, v, _t in entries if v <= 1.0]
    over = [(s, v, t) for s, v, t in entries if v > 1.0]
    return {
        "tier": tier_label,
        "n": len(entries),
        "mainN": len(main),
        "mainStats": summarize([v for _s, v in main]),
        "mainStatsPctPoints": {
            k: (v * 100 if isinstance(v, float) else v)
            for k, v in summarize([v for _s, v in main]).items()},
        "mainBuckets": bucketize([v for _s, v in main],
                                 _PCT_EDGES, _PCT_LABELS),
        "over100Count": len(over),
        "over100ExcludedFromMain": True,
        "over100Reason": OVER100_REASON,
        "over100Symbols": [
            {"symbol": s, "value": v, "valuePct": v * 100,
             "denominatorTier": (t.get("denominator") or {})
             .get("denominatorTier"),
             "denominatorAgeDays": (t.get("denominator") or {})
             .get("ageDays"),
             "flags": t.get("flags") or []}
            for s, v, t in sorted(over)],
    }


def build_distribution(payload, source_sha256=None):
    """Distribution over the pinned ownership payload (518)."""
    tickers = payload.get("tickers") or {}
    known = {s: t for s, t in tickers.items()
             if t.get("status") == "known"}
    unknown = {s: t for s, t in tickers.items()
               if t.get("status") != "known"}
    conc = {s: (t.get("concentration") or {})
            for s, t in known.items()
            if (t.get("concentration") or {}).get("status")
            == "known"}
    strict = [(s, t["institutionalPct"], t)
              for s, t in known.items()
              if t.get("institutionalPct") is not None]
    approx = [(s, t["institutionalPctApprox"], t)
              for s, t in known.items()
              if t.get("institutionalPctApprox") is not None]
    denom_tiers = Counter(
        (t.get("denominator") or {}).get("denominatorTier")
        or "unknown" for t in known.values())
    holder_counts = [c["holderCount"] for c in conc.values()
                     if c.get("holderCount") is not None]
    top10 = [c["top10PctReported"] for c in conc.values()
             if c.get("top10PctReported") is not None]
    hhi = [c["hhi"] for c in conc.values()
           if c.get("hhi") is not None]
    eff = [c["effectiveHolders"] for c in conc.values()
           if c.get("effectiveHolders") is not None]
    return {
        "status": "ok",
        "version": VERSION,
        "diagnosticOnly": True,
        "gatesCanSlimI": False,
        "canonicalSource": "SEC 13F (primary)",
        "yahooRole": ("diagnostics only; not an input to this "
                      "export, never canonical, never in any "
                      "median/bucket/I computation"),
        "provenance": {
            "runId": payload.get("runId"),
            "profileVersion": payload.get("version"),
            "periodOfReport": payload.get("periodOfReport"),
            "priorPeriodOfReport":
                payload.get("priorPeriodOfReport"),
            "cutoffAt": payload.get("cutoffAt"),
            "releaseId": payload.get("releaseId"),
            "sourceSha256": source_sha256,
            "managersEffective": payload.get("managersEffective"),
            "comparablePanelManagers":
                payload.get("comparablePanelManagers"),
        },
        "disposition": {
            "universe": len(tickers),
            "known": len(known),
            "unknown": len(unknown),
            "unknownByReason": dict(Counter(
                t.get("reason") or "unknown"
                for t in unknown.values())),
            "unknownSymbols": [
                {"symbol": s, "reason": t.get("reason")}
                for s, t in sorted(unknown.items())],
            "denominatorTiersKnown": dict(denom_tiers),
            "reconciles": len(known) + len(unknown)
            == len(tickers),
        },
        "holderCount": {
            "basis": ("distinct 13F managers reporting a "
                      "common-long position, pinned period/"
                      "cutoff"),
            "stats": summarize(holder_counts),
            "buckets": bucketize(
                holder_counts, [100, 250, 500, 1000, 2000],
                ["<100", "100-<250", "250-<500", "500-<1000",
                 "1000-<2000", ">=2000"]),
        },
        "institutionalPctStrict": _pct_block(
            strict,
            "strict denominator (strict_exact + "
            "strict_preceding_7d); reported 13F common-long "
            "shares / XBRL shares outstanding"),
        "institutionalPctApprox8_30d": _pct_block(
            approx,
            "APPROXIMATE denominator 8-30d preceding period "
            "end; separate labelled tier, never merged into "
            "strict main stats"),
        "concentration": {
            "basis": ("share of reported 13F common-long shares "
                      "(not shares outstanding)"),
            "top10PctReported": {
                "stats": summarize(top10),
                "buckets": bucketize(
                    top10, [0.25, 0.50, 0.75],
                    ["<25%", "25-<50%", "50-<75%", ">=75%"])},
            "hhi": {
                "stats": summarize(hhi),
                "buckets": bucketize(
                    hhi, [0.01, 0.05, 0.10, 0.25],
                    ["<0.01", "0.01-<0.05", "0.05-<0.10",
                     "0.10-<0.25", ">=0.25"])},
            "effectiveHolders": {
                "stats": summarize(eff),
                "buckets": bucketize(
                    eff, [10, 25, 50, 100],
                    ["<10", "10-<25", "25-<50", "50-<100",
                     ">=100"])},
        },
        "note": ("unknown never coerced; >100% flagged and "
                 "excluded from main stats (never clamped, not "
                 "counted as-is); approx tier separate; no "
                 "composite score"),
    }


def export_distribution(in_path="outputs/ownership-profile.json",
                        out_path="outputs/ownership-distribution.json"):
    raw = Path(in_path).read_bytes()
    payload = json.loads(raw)
    dist = build_distribution(
        payload, source_sha256=hashlib.sha256(raw).hexdigest())
    dest = Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(dist, ensure_ascii=False, indent=1))
    return {"status": "ok", "out": str(dest),
            "disposition": dist["disposition"],
            "holderCountStats": dist["holderCount"]["stats"],
            "strict": {k: dist["institutionalPctStrict"][k]
                       for k in ("n", "mainN", "over100Count")},
            "strictMainMedianPct":
                dist["institutionalPctStrict"]
                ["mainStatsPctPoints"]["median"],
            "approx": {k: dist["institutionalPctApprox8_30d"][k]
                       for k in ("n", "mainN", "over100Count")},
            "provenance": dist["provenance"]}
