"""EDGAR EPS fact selection + C/A per FSD §6/§16.2/§16.7. Pure functions.

Facts: dicts from companyconcept units['USD/shares'] with keys
start,end,val,filed,form,fp,fy. availableAt := filed date (date granularity;
a fact counts if filed_date <= evidenceCutoffAt date in America/New_York).
No Q4 subtraction: only explicitly disclosed single-quarter facts count for C.
"""
from __future__ import annotations
from datetime import date, datetime


def _d(s):
    return date.fromisoformat(str(s)[:10])


def _days(f):
    if not f.get("start") or not f.get("end"):
        return None
    return (_d(f["end"]) - _d(f["start"])).days


def select_facts(facts, cutoff: datetime):
    """Dedupe by (start,end): latest filed <= cutoff wins; same filed date with
    conflicting values -> period marked conflict (value None). Returns list of
    dicts {start,end,val,filed,fp,fy,form,conflict}."""
    cutoff_date = cutoff.date()
    by_period = {}
    for f in facts or []:
        if not f.get("end") or f.get("val") is None or not f.get("filed"):
            continue
        if _d(f["filed"]) > cutoff_date:
            continue
        key = (f.get("start"), f["end"])
        by_period.setdefault(key, []).append(f)
    out = []
    for (start, end), group in by_period.items():
        latest_filed = max(_d(f["filed"]) for f in group)
        latest = [f for f in group if _d(f["filed"]) == latest_filed]
        vals = {float(f["val"]) for f in latest}
        base = dict(latest[0])
        base["conflict"] = len(vals) > 1
        base["val"] = None if base["conflict"] else float(latest[0]["val"])
        out.append(base)
    return sorted(out, key=lambda f: f["end"])


def _quarters(selected):
    return [f for f in selected if (d := _days(f)) is not None and 60 <= d <= 120]


def _annuals(selected):
    return [f for f in selected if (d := _days(f)) is not None and 330 <= d <= 400
            and (f.get("fp") == "FY" or f.get("form") in ("10-K", "10-K/A"))]


def eps_growth_c(facts, cutoff):
    """Returns (growth|None, reason|None, evidence dict)."""
    sel = select_facts(facts, cutoff)
    qs = _quarters(sel)
    if not qs:
        return None, "no_single_quarter_eps_disclosed", {}
    latest = qs[-1]
    if latest["conflict"]:
        return None, "same_timestamp_fact_conflict", {"end": latest["end"]}
    # prior-year same fiscal quarter: same fp, end ~365d earlier
    cands = []
    for f in qs[:-1]:
        gap = (_d(latest["end"]) - _d(f["end"])).days
        if 300 <= gap <= 430 and (not latest.get("fp") or not f.get("fp")
                                  or f["fp"] == latest["fp"]):
            cands.append((abs(gap - 365), f))
    if not cands:
        return None, "no_prior_year_same_quarter", {"end": latest["end"]}
    prior = min(cands, key=lambda x: x[0])[1]
    if prior["conflict"]:
        return None, "same_timestamp_fact_conflict", {"end": prior["end"]}
    ev = {"current": {"end": latest["end"], "val": latest["val"], "filed": latest["filed"]},
          "prior": {"end": prior["end"], "val": prior["val"], "filed": prior["filed"]},
          "basis": "GAAP diluted EPS, single quarter as disclosed"}
    if prior["val"] <= 0:
        return None, "prior_eps_nonpositive_incomparable", ev
    return latest["val"] / prior["val"] - 1, None, ev


def annual_a(facts, cutoff, min_cagr=0.25):
    """Returns (True/False/None, reason|None, evidence). 4 full fiscal years,
    positive, rising each year, 3y CAGR>=25%."""
    sel = select_facts(facts, cutoff)
    ann = _annuals(sel)
    # distinct fiscal year ends, consecutive-ish (gaps 300-430d)
    if len(ann) < 4:
        return None, "fewer_than_4_annual_eps", {"annual_count": len(ann)}
    last4 = ann[-4:]
    if any(f["conflict"] for f in last4):
        return None, "same_timestamp_fact_conflict", {}
    gaps = [(_d(b["end"]) - _d(a["end"])).days for a, b in zip(last4, last4[1:])]
    if not all(300 <= g <= 430 for g in gaps):
        return None, "annual_periods_not_consecutive", {"gaps": gaps}
    vals = [f["val"] for f in last4]
    ev = {"annual_eps": vals, "ends": [f["end"] for f in last4],
          "basis": "GAAP diluted EPS, full fiscal year"}
    if not all(v > 0 for v in vals):
        return False, None, ev
    cagr = (vals[-1] / vals[0]) ** (1 / 3) - 1
    ev["cagr"] = cagr
    rising = all(b > a for a, b in zip(vals, vals[1:]))
    return bool(rising and cagr >= min_cagr), None, ev
