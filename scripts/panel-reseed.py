#!/usr/bin/env python3
"""Regenerate the panel's embedded data JSONs from engine outputs.

The embedded snapshots in panel/server/src/*.json are market-data derived
and gitignored (see docs/monorepo.md); a fresh clone has none of them.
Historically each reseed was an ad-hoc trim by the Space builder, recorded
only in panel/DATA-PLAN.md. This script codifies those trims so a reseed
is reproducible from files the engine already wrote:

  scan-data.json          <- outputs/phase1_scan_<asOf>.json (newest)
  charts.json             <- outputs/charts/<SYMBOL>.json
  weekly-charts.json      <- data/bars/<SYMBOL>.json (ISO-week aggregate)
  release-data.json       <- data/releases/<newest>/{manifest,payload}.json
  ownership-data.json     <- outputs/ownership-profile.json
  pattern-scan-data.json  <- outputs/pattern-scan.json
  i-challenger-data.json  <- outputs/i-challenger-shadow.json
  changes-data.json       <- newest vs previous phase1_scan_<asOf>.json
                             (what changed since the previous scan;
                             descriptive transitions only)

NOT regenerable from files (fail-closed, never fabricated):
  institutional-data.json <- generated read-only from the engine DB
    (data/screener.db) + a pinned release; there is no file export.
    Reconstructing it here would risk silently changing the enforced
    I v1 ledger, so this script refuses to invent it. If the file
    already exists it is left untouched and reported as carried over;
    if it is missing, --write fails and writes nothing. A proper fix
    is an engine export command (follow-up, not done here).
  sec13f-data.json        <- legacy prototype snapshot, not imported by
    any panel code. Left untouched if present, warned about, never
    required.

Carry-over blocks (present in the embedded file, absent from the engine
source because they were merged in later; see panel/DATA-PLAN.md):
  ownership-data.json: qualityAuditStatus / mandateCrosswalk /
    def14aDispositions are carried over ONLY when the existing embedded
    runId matches the source runId; otherwise --write refuses rather
    than silently dropping them.
  scan-data.json: meta.patternEvents.{duplicatesMerged,
    firstSeenEarliest} likewise, only on seriesSnapshotId match.

Modes:
  --check   regenerate in memory, diff against existing embedded files,
            report per-file drift (exit 1 on drift/missing). Writes
            nothing. This is the default.
  --write   all-or-nothing: every required source must be present and
            every transform must succeed before any file is written;
            writes are atomic (tmp + rename). After --write, run
            scripts/panel-sync.sh deploy and the panel tests; if the
            engine output is newer than the embedded snapshot (e.g.
            new pattern detectors), panel test expectations that pin
            counts/best-patterns must be updated deliberately.
  --stub    CI only: write minimal, clearly-labelled stub JSONs with
            just the fields panel code accesses directly (the rest is
            cast through `unknown`), so typecheck and the
            data-independent tests can run with no market data.
            Refuses to overwrite a non-stub embedded file unless
            --force-stub is given. Stubs are NOT data: asOf/runId are
            "STUB", counts are zero, rows are empty. Never deploy a
            stubbed panel.

Exit codes: 0 ok, 1 drift (--check) , 2 missing source / refusal.
"""
import argparse
import datetime
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "outputs"
DATA = ROOT / "data"
EMB = ROOT / "panel" / "server" / "src"

REQUIRED = [
    "scan-data.json", "charts.json", "weekly-charts.json",
    "release-data.json", "ownership-data.json", "pattern-scan-data.json",
    "i-challenger-data.json", "institutional-data.json",
    "changes-data.json",
]


class Refuse(Exception):
    pass


def load(path):
    with open(path) as f:
        return json.load(f)


def r2(x):
    return round(x, 2) if isinstance(x, float) else x


def round_floats(obj, nd=6):
    if isinstance(obj, float):
        return round(obj, 2) if abs(obj) >= 1000 else round(obj, nd)
    if isinstance(obj, dict):
        return {k: round_floats(v, nd) for k, v in obj.items()}
    if isinstance(obj, list):
        return [round_floats(v, nd) for v in obj]
    return obj


def camel_key(k):
    parts = k.split("_")
    return parts[0] + "".join(p[:1].upper() + p[1:] for p in parts[1:])


def camelize(obj):
    if isinstance(obj, dict):
        return {camel_key(k): camelize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [camelize(v) for v in obj]
    return obj


# ---------------------------------------------------------------- scan
def newest_scan():
    cands = sorted(OUT.glob("phase1_scan_????-??-??.json"))
    if not cands:
        raise Refuse("missing source: outputs/phase1_scan_<asOf>.json "
                     "(run: python3 -m screener scan)")
    return cands[-1]


def scan_row(row, chart_symbols):
    pat = camelize(row["pat"])
    pat["contractions"] = row["pat"].get("contractions")
    # keep embedded key order/shape: contractions before triggeredAt
    pat = {k: pat.get(k) for k in
           ["pattern", "state", "pivot", "invalidation", "distPct",
            "confirmVolRatio", "atr14", "trendOk", "contractions",
            "triggeredAt", "confirmedAt", "version"]}
    candle = camelize(row["candle"])
    candle["sma50"] = r2(candle.get("sma50"))
    for sig in candle.get("signals", []):
        for k in list(sig):
            if isinstance(sig[k], float):
                sig[k] = r2(sig[k])
    chart_pat = round_floats(camelize(row["chartPat"]), 2)
    can = row["can_slim"]
    evidence = camelize(can.get("evidence", {}))
    for block in evidence.values():
        if isinstance(block, dict):
            block.pop("basis", None)
    # S evidence: pivot_H_t -> pivot, drop H_t bookkeeping duplicates
    s_ev = evidence.get("S")
    if isinstance(s_ev, dict):
        # Engine pivot_H_t/B_t/B_t_1 camelize to pivotHT/BT/BT1; the
        # panel schema reads pivot/bt/bt1. Rename explicitly (the old
        # pivotHt spelling never matched, leaving pivot phantom-null).
        if "pivotHT" in s_ev:
            s_ev["pivot"] = r2(s_ev.pop("pivotHT"))
        if "BT" in s_ev:
            s_ev["bt"] = s_ev.pop("BT")
        if "BT1" in s_ev:
            s_ev["bt1"] = s_ev.pop("BT1")
        for k in ("pivot", "bt", "bt1", "volumeRatio"):
            s_ev.setdefault(k, None)
    # Engine-emitted final CAN SLIM: label/iFinal travel with
    # status/group/rules so the panel renders the engine gate
    # instead of recomputing its own in TS.
    can_slim = {
        "status": can["status"], "group": can["group"],
        "label": can.get("label"), "iFinal": bool(can.get("iFinal")),
        "rules": can["rules"], "reasons": can.get("rule_reasons", {}),
        "evidence": round_floats(evidence, 4),
    }
    rs = row.get("rs")
    if rs:
        rs = {"raw": round(rs["raw"], 3) if rs.get("raw") is not None else None,
              "percentile": r2(rs["percentile"]) if rs.get("percentile") is not None else None,
              "rating": rs.get("rating")}
    return {
        "symbol": row["symbol"], "name": row["name"],
        "sector": row["sector"], "indices": row["indices"],
        "spark20": [r2(x) for x in row.get("spark20", [])],
        "hasChart": row["symbol"] in chart_symbols,
        "pat": round_floats(pat, 4), "candle": candle,
        "chartPat": chart_pat,
        "volumeRatio50": r2(row.get("volumeRatio50")),
        "dayChangePct": r2(row.get("dayChangePct")),
        "gapPct": r2(row.get("gapPct")), "rangePct": r2(row.get("rangePct")),
        "dollarVolume": round(row["dollarVolume"]) if row.get("dollarVolume") is not None else None,
        "sModes": row.get("sModes"), "catalystProxy": row.get("catalystProxy"),
        "finvizUrl": row.get("finvizUrl"), "close": r2(row.get("close")),
        "lastBarDate": row.get("lastBarDate"),
        "dataStatus": row.get("dataStatus", "aligned"),
        "sessionAlignment": row.get("sessionAlignment"),
        "rs": rs,
        "rsExclusion": row.get("rs_exclusion"),
        "minervini": {"status": row["minervini"]["status"],
                      "passed": row["minervini"]["passed_count"],
                      "rules": row["minervini"]["rules"]},
        "canSlim": can_slim,
    }


def sentiment_trim(sent):
    cnn_src = sent.get("cnnFearGreed") or {}
    cnn = {k: r2(cnn_src.get(k)) for k in
           ["score", "rating", "timestamp", "previousClose",
            "previous1Week", "previous1Month", "previous1Year", "source"]}
    cnn["history90"] = [{"date": h["date"], "score": r2(h["score"])}
                        for h in cnn_src.get("history90", [])]
    replica_src = sent.get("replica") or {}
    replica = {k: replica_src.get(k) for k in
               ["score", "rating", "label", "version", "asOf", "role"]}
    replica["score"] = r2(replica["score"])
    comps = {}
    for name, comp in (replica_src.get("components") or {}).items():
        comps[name] = {k: r2(v) if isinstance(v, float) else v
                       for k, v in comp.items()
                       if k not in ("rawCorrVsCnnRaw", "rawCorrN")}
    replica["components"] = comps
    replica["validation90d"] = round_floats(replica_src.get("validation90d"), 4)
    replica["formula"] = replica_src.get("formula")
    replica["caveat"] = replica_src.get("caveat")
    primary = dict(sent.get("primary") or {})
    primary["score"] = r2(primary.get("score"))
    legacy = {
        "v3Score": r2((sent.get("museProxy") or {}).get("score")),
        "v2Score": r2((sent.get("museProxyV2Legacy") or {}).get("score")),
        "oldScore": r2((sent.get("museProxyLegacy") or {}).get("score")),
        "oldRating": (sent.get("museProxyLegacy") or {}).get("rating"),
    }
    return {"primary": primary, "cnn": cnn, "replica": replica,
            "legacy": legacy, "vix": sent.get("vix"),
            "breadth": round_floats(sent.get("breadth"), 4)}


def build_scan(chart_symbols, existing):
    src_path = newest_scan()
    src = load(src_path)
    # A limited/partial scan must never reseed the panel as the
    # full universe (same guard as release publish).
    scope = src.get("scanScope") or {}
    detail = src.get("universeDetail") or {}
    declared = scope.get("universeCount") or detail.get("unionCount")
    scanned = scope.get("scannedCount") or detail.get("scannedCount") \
        or len(src["results"])
    if scope.get("isPartial") or detail.get("isPartial") or (
            declared and scanned < declared):
        raise Refuse(
            f"partial scan ({scanned}/{declared} of universe) "
            "must not reseed the panel; rerun without --limit")
    results = [scan_row(r, chart_symbols) for r in src["results"]]
    rule_versions = dict(src["ruleVersions"])
    if "sentiment" not in rule_versions and src.get("sentiment", {}).get("replica"):
        rule_versions["sentiment"] = src["sentiment"]["replica"].get("version")
    universe_detail = {k: v for k, v in src["universeDetail"].items()
                       if k != "sources"}
    pattern_events = {k: v for k, v in src["patternEvents"].items()
                      if k != "store"}
    if existing and existing.get("meta", {}).get("seriesSnapshotId") == src["seriesSnapshotId"]:
        for k in ("duplicatesMerged", "firstSeenEarliest"):
            if k in existing["meta"].get("patternEvents", {}):
                pattern_events[k] = existing["meta"]["patternEvents"][k]
    cand = sum(1 for r in results
               if (r["chartPat"].get("primary") or {}).get("status") == "candidate")
    conf = sum(1 for r in results
               if (r["chartPat"].get("primary") or {}).get("status") == "confirmed")
    meta = {
        "asOf": src["asOf"], "executedAt": src["executedAt"],
        "evidenceCutoffAt": src["evidenceCutoffAt"],
        "seriesSnapshotId": src["seriesSnapshotId"],
        "ruleVersions": rule_versions, "universe": src["universe"],
        "universeDetail": universe_detail,
        "constituents": src["constituentsSnapshot"],
        "counts": src["counts"], "rs": round_floats(src["rs"], 4),
        "marketProxy": src["marketProxy"],
        "unknownCounts": src["unknownCounts"],
        "enrichment": src["enrichment"],
        "chartCoverage": len(chart_symbols),
        "sentiment": sentiment_trim(src["sentiment"]),
        "rankings": src["rankings"],
        "sModeCounts": src["sModeCounts"],
        "catalystProxyCount": src["catalystProxyCount"],
        "volumeRatio50Coverage": src["volumeRatio50Coverage"],
        "patternEvents": pattern_events,
        "candleSignalNames": src["candleSignalNames"],
        "candleCounts": src["candleCounts"],
        "chartPatternCounts": src["chartPatternCounts"],
        "chartPrimaryCandidate": cand, "chartPrimaryConfirmed": conf,
        "movers": round_floats(src["movers"], 2),
        "indices": round_floats(src["indices"], 2),
        "sectorHeatmap": round_floats(src["sectorHeatmap"], 2),
        "quickScreener": src["quickScreener"],
        "scanScope": src.get("scanScope"),
        "sessionAlignment": src.get("sessionAlignment"),
        "canSlimFinal": bool(src.get("canSlimFinal")),
    }
    return {"meta": meta, "results": results}, src_path.name


# ---------------------------------------------------------------- charts
def build_charts(symbols):
    """Embedded charts for the scan universe only (stale per-symbol files
    for dropped constituents, e.g. ALNY/CRWV, are ignored). Trendline bar
    indices are rebased from full-series to the 120-bar window using
    windowStartIdx (engine export) or, for older exports, the index of
    the window's first date in data/bars/<SYMBOL>.json. Note: the
    2026-12-22 embedded snapshot used offset 383 for full-history names
    while the bars cache holds 500 bars (offset 380), so --check shows
    trendline-index drift of 3 for those; --write applies the
    code-derived offset."""
    charts = {}
    for sym in symbols:
        f = OUT / "charts" / f"{sym}.json"
        if not f.exists():
            raise Refuse(f"missing source: outputs/charts/{sym}.json "
                         "(written by python3 -m screener scan)")
        d = load(f)
        offset = d.get("windowStartIdx")
        if offset is None:
            bars_path = DATA / "bars" / f"{sym}.json"
            if not bars_path.exists() or not d["bars"]:
                raise Refuse(f"cannot rebase trendlines for {sym}: no "
                             "windowStartIdx and no data/bars file")
            dates = load(bars_path)["dates"]
            offset = dates.index(d["bars"][0][0])
        trendlines = [{
            "kind": tl["kind"],
            "fromIdx": tl["from"]["bar"] - offset,
            "fromPrice": tl["from"]["price"],
            "toIdx": tl["to"]["bar"] - offset,
            "toPrice": tl["to"]["price"],
        } for tl in d.get("trendlines", [])]
        charts[sym] = {
            "symbol": sym, "bars": d["bars"],
            "atr14": d.get("atr14"), "pivot": d.get("pivot"),
            "invalidation": d.get("invalidation"),
            "srZones": d.get("sr_zones", d.get("srZones", [])),
            "trendlines": trendlines,
            "pattern": d.get("pattern"), "state": d.get("state"),
        }
    return charts, f"outputs/charts/ ({len(charts)} universe symbols)"


def build_weekly(symbols):
    weekly = {}
    missing = []
    for sym in symbols:
        path = DATA / "bars" / f"{sym}.json"
        if not path.exists():
            missing.append(sym)
            continue
        d = load(path)
        weeks = {}
        order = []
        for i, date in enumerate(d["dates"]):
            iso = datetime.date.fromisoformat(date).isocalendar()
            key = (iso[0], iso[1])
            bar = [date, d["open"][i], d["high"][i], d["low"][i],
                   d["close"][i], d["volume"][i]]
            if key not in weeks:
                weeks[key] = bar
                order.append(key)
            else:
                w = weeks[key]
                w[0] = date
                w[2] = max(w[2], bar[2])
                w[3] = min(w[3], bar[3])
                w[4] = bar[4]
                w[5] += bar[5]
        weekly[sym] = [[w[0], r2(w[1]), r2(w[2]), r2(w[3]), r2(w[4]), w[5]]
                       for w in (weeks[k] for k in order)]
    if missing:
        raise Refuse(f"missing source: data/bars/<SYMBOL>.json for "
                     f"{len(missing)} symbols e.g. {missing[:5]}")
    return weekly, "data/bars/<SYMBOL>.json (ISO-week aggregate)"


# ---------------------------------------------------------------- release
def build_release():
    dirs = sorted(p for p in (DATA / "releases").glob("*") if p.is_dir())
    if not dirs:
        raise Refuse("missing source: data/releases/<release>/ "
                     "(pinned release from the engine)")
    rel = dirs[-1]
    manifest = load(rel / "manifest.json")
    payload = load(rel / "payload.json")
    summary_src = payload["pinnedFeatures"]["summary"]
    summary = {k: summary_src[k] for k in
               ["currentPeriod", "cutoffAt", "form4_insider_buying_90d",
                "mapped13f", "priorPeriod", "rows",
                "sec13f_qoq_broadening"] if k in summary_src}
    stocks = {}
    for row in payload["results"]:
        feats = row["pinnedFeatures"]["features"]
        broad = feats["sec13f_qoq_broadening"]
        ev = broad.get("evidence", {})
        stocks[row["symbol"]] = {
            "securityId": row.get("securityId"),
            "broadening": {
                # quarantined delta is suppressed, never displayed
                "outcome": broad["outcome"],
                "value": None if broad.get("reason") ==
                "possible_corporate_action_artifact" else broad.get("value"),
                "reason": broad.get("reason"),
                "panelPrior": ev.get("panelPriorManagerCount"),
                "panelCurr": ev.get("panelManagerCount"),
                "panelManagers": ev.get("comparablePanelManagers"),
                "managersCurr": ev.get("managerCount"),
                "periodPrev": ev.get("priorPeriodOfReport"),
                "periodCurr": ev.get("periodOfReport"),
            },
            "form4": {
                "outcome": feats["form4_insider_buying_90d"]["outcome"],
                "reason": feats["form4_insider_buying_90d"].get("reason"),
            },
        }
    return {
        "releaseId": manifest["releaseId"],
        "schemaVersion": manifest["schemaVersion"],
        "createdAt": manifest["createdAt"], "asOf": manifest["asOf"],
        "evidenceCutoffAt": manifest["evidenceCutoffAt"],
        "contentHash": manifest["contentHash"],
        "coverage": manifest["coverage"],
        "featureSetId": payload["pinnedFeatures"]["featureSetId"],
        "summary": summary, "stocks": stocks,
    }, f"data/releases/{rel.name}/"


# ---------------------------------------------------------------- ownership
OWN_DROP_TICKER = ["symbol", "issuerCik", "periodOfReport",
                   "priorPeriodOfReport", "cutoffAt", "diagnosticOnly",
                   "gatesCanSlimI", "reason", "institutionalPctBasis"]
OWN_CARRY = ["qualityAuditStatus", "mandateCrosswalk", "def14aDispositions"]


def build_ownership(existing):
    path = OUT / "ownership-profile.json"
    if not path.exists():
        raise Refuse("missing source: outputs/ownership-profile.json "
                     "(run: python3 -m screener ownership-export)")
    src = load(path)
    basis = {}
    tickers = {}
    for sym, t in src["tickers"].items():
        t = json.loads(json.dumps(t))  # deep copy
        for block in ("concentration", "changes", "mandate", "trend4q",
                      "fundLens", "insider", "def14a", "schedule13dg"):
            b = t.get(block)
            if isinstance(b, dict) and "basis" in b:
                val = b.pop("basis")
                if block in basis and basis[block] != val:
                    raise Refuse(f"ownership basis for {block} is not "
                                 "uniform across tickers; refusing to hoist")
                basis[block] = val
        for k in OWN_DROP_TICKER:
            t.pop(k, None)
        for block in ("concentration", "changes", "mandate"):
            if isinstance(t.get(block), dict):
                t[block].pop("status", None)
                t[block].pop("reason", None)
        conc = t.get("concentration")
        if isinstance(conc, dict):
            for h in conc.get("topHolders", []):
                h.pop("namePeriod", None)
        if isinstance(t.get("insider"), dict):
            t["insider"].pop("gatesCanSlimI", None)
            t["insider"].pop("rule", None)
        if isinstance(t.get("trend4q"), dict):
            t["trend4q"].pop("diagnosticOnly", None)
            t["trend4q"].pop("periods", None)
        qf = t.get("qualityFinding")
        if isinstance(qf, dict):
            qf.pop("auditStatus", None)
            qf.pop("version", None)
        if isinstance(t.get("schedule13dg"), dict):
            t["schedule13dg"].setdefault("reason", None)
        if isinstance(t.get("denominator"), dict):
            t["denominator"].setdefault("nearestFact", None)
            if isinstance(t["denominator"].get("sharesOutstanding"), float):
                t["denominator"]["sharesOutstanding"] = int(
                    t["denominator"]["sharesOutstanding"])
        if isinstance(conc, dict) and conc.get("effectiveHolders") is not None:
            conc["effectiveHolders"] = r2(conc["effectiveHolders"])
        tickers[sym] = round_floats(t, 6)
    out = {k: src[k] for k in
           ["version", "runId", "releaseId", "periodOfReport",
            "priorPeriodOfReport", "cutoffAt", "universeCount", "counts",
            "managersEffective", "priorManagersEffective",
            "comparablePanelManagers", "mandateManagerCounts",
            "nportEvidenceManagers", "managerDimensionNames",
            "trendPeriods"]}
    if existing and existing.get("runId") == src["runId"]:
        for k in OWN_CARRY:
            if k in existing:
                out[k] = existing[k]
    elif existing and any(k in existing for k in OWN_CARRY):
        raise Refuse(
            "ownership-data.json carry-over blocks "
            f"{OWN_CARRY} belong to runId {existing.get('runId')}, source "
            f"is {src['runId']}; refusing to drop or misattribute them. "
            "Re-merge them for the new run (see panel/DATA-PLAN.md) or "
            "remove the embedded file to reseed without them.")
    out["diagnosticOnly"] = src["diagnosticOnly"]
    out["gatesCanSlimI"] = src["gatesCanSlimI"]
    out["note"] = src["note"]
    # basis strings that live outside per-ticker blocks in the source
    basis.setdefault("institutionalPct",
                     "reported 13F common-long shares / XBRL shares "
                     "outstanding; >100% flagged, never clamped")
    basis.setdefault("insiderRule",
                     ">=3 distinct officers/directors, priced P, 30d "
                     "(shadow; grid 14/30/60 reported)")
    if "def14a" in basis:
        basis["def14a"] = basis["def14a"].replace(
            "pilot extraction, unknown typed, never guessed",
            "full-universe disposition, unknown typed, never guessed")
    out["basis"] = basis
    out["tickers"] = tickers
    return out, "outputs/ownership-profile.json"


# ---------------------------------------------------------------- pattern scan
ZERO_HIT = [  # full explicit registry: zero-hit tiles stay discoverable
    {"pattern": "VCP", "nameZh": "VCP", "direction": "bullish"},
    {"pattern": "CUP_HANDLE", "nameZh": "杯柄", "direction": "bullish"},
    {"pattern": "INVERSE_CUP_HANDLE", "nameZh": "倒杯柄（熊市杯）", "direction": "bearish"},
    {"pattern": "ASCENDING_SCALLOP", "nameZh": "上升扇貝", "direction": "bullish"},
    {"pattern": "DESCENDING_SCALLOP", "nameZh": "下降扇貝", "direction": "bearish"},
    {"pattern": "DOUBLE_BOTTOM", "nameZh": "雙底", "direction": "bullish"},
    {"pattern": "DOUBLE_TOP", "nameZh": "雙頂", "direction": "bearish"},
    {"pattern": "TRIPLE_BOTTOM", "nameZh": "三重底", "direction": "bullish"},
    {"pattern": "TRIPLE_TOP", "nameZh": "三重頂", "direction": "bearish"},
    {"pattern": "MULTIPLE_BOTTOM", "nameZh": "多重底", "direction": "bullish"},
    {"pattern": "MULTIPLE_TOP", "nameZh": "多重頂", "direction": "bearish"},
    {"pattern": "HEAD_SHOULDERS", "nameZh": "頭肩頂", "direction": "bearish"},
    {"pattern": "INVERSE_HEAD_SHOULDERS", "nameZh": "頭肩底", "direction": "bullish"},
    {"pattern": "COMPLEX_HEAD_SHOULDERS", "nameZh": "複雜頭肩頂", "direction": "bearish"},
    {"pattern": "COMPLEX_INVERSE_HEAD_SHOULDERS", "nameZh": "複雜頭肩底", "direction": "bullish"},
    {"pattern": "ROUNDING_BOTTOM", "nameZh": "圓底", "direction": "bullish"},
    {"pattern": "ROUNDING_TOP", "nameZh": "圓頂", "direction": "bearish"},
    {"pattern": "BULL_FLAG", "nameZh": "牛旗", "direction": "bullish"},
    {"pattern": "BEAR_FLAG", "nameZh": "熊旗", "direction": "bearish"},
    {"pattern": "BULL_PENNANT", "nameZh": "牛三角旗", "direction": "bullish"},
    {"pattern": "BEAR_PENNANT", "nameZh": "熊三角旗", "direction": "bearish"},
    {"pattern": "HIGH_TIGHT_FLAG", "nameZh": "高而緊旗形", "direction": "bullish"},
    {"pattern": "ASCENDING_TRIANGLE", "nameZh": "上升三角形", "direction": "bullish"},
    {"pattern": "DESCENDING_TRIANGLE", "nameZh": "下降三角形", "direction": "bearish"},
    {"pattern": "SYMMETRIC_TRIANGLE", "nameZh": "對稱三角形", "direction": "neutral"},
    {"pattern": "SYMMETRIC_TRIANGLE_BULLISH", "nameZh": "對稱三角形（上升背景）", "direction": "bullish"},
    {"pattern": "SYMMETRIC_TRIANGLE_BEARISH", "nameZh": "對稱三角形（下降背景）", "direction": "bearish"},
    {"pattern": "RISING_WEDGE", "nameZh": "上升楔形", "direction": "bearish"},
    {"pattern": "FALLING_WEDGE", "nameZh": "下降楔形", "direction": "bullish"},
    {"pattern": "BROADENING_TOP", "nameZh": "擴散頂", "direction": "neutral"},
    {"pattern": "BROADENING_BOTTOM", "nameZh": "擴散底", "direction": "neutral"},
    {"pattern": "BROADENING_RIGHT_ANGLED_ASCENDING", "nameZh": "擴散直角上升", "direction": "neutral"},
    {"pattern": "BROADENING_RIGHT_ANGLED_DESCENDING", "nameZh": "擴散直角下降", "direction": "neutral"},
    {"pattern": "BROADENING_WEDGE_ASCENDING", "nameZh": "擴散楔形上升", "direction": "neutral"},
    {"pattern": "BROADENING_WEDGE_DESCENDING", "nameZh": "擴散楔形下降", "direction": "neutral"},
    {"pattern": "RECTANGLE", "nameZh": "矩形區間", "direction": "neutral"},
    {"pattern": "CHANNEL", "nameZh": "通道", "direction": "neutral"},
    {"pattern": "CHANNEL_UP", "nameZh": "上升通道", "direction": "neutral"},
    {"pattern": "CHANNEL_DOWN", "nameZh": "下降通道", "direction": "neutral"},
    {"pattern": "HORIZONTAL_SUPPORT", "nameZh": "水平支撐", "direction": "bullish"},
    {"pattern": "HORIZONTAL_RESISTANCE", "nameZh": "水平阻力", "direction": "bearish"},
    {"pattern": "TL_SUPPORT", "nameZh": "趨勢線支撐", "direction": "bullish"},
    {"pattern": "TL_RESISTANCE", "nameZh": "趨勢線阻力", "direction": "bearish"},
    {"pattern": "PIPE_TOP", "nameZh": "管狀頂", "direction": "bearish"},
    {"pattern": "PIPE_BOTTOM", "nameZh": "管狀底", "direction": "bullish"},
    {"pattern": "HORN_TOP", "nameZh": "角狀頂", "direction": "bearish"},
    {"pattern": "HORN_BOTTOM", "nameZh": "角狀底", "direction": "bullish"},
    {"pattern": "ISLAND_REVERSAL_TOP", "nameZh": "島形反轉頂", "direction": "bearish"},
    {"pattern": "ISLAND_REVERSAL_BOTTOM", "nameZh": "島形反轉底", "direction": "bullish"},
    {"pattern": "DIAMOND_TOP", "nameZh": "菱形頂", "direction": "bearish"},
    {"pattern": "DIAMOND_BOTTOM", "nameZh": "菱形底", "direction": "bullish"},
    {"pattern": "WOLFE_WAVE_BULLISH", "nameZh": "Wolfe Wave（看漲）", "direction": "bullish"},
    {"pattern": "WOLFE_WAVE_BEARISH", "nameZh": "Wolfe Wave（看跌）", "direction": "bearish"},
    {"pattern": "BARR_TOP", "nameZh": "Bump-and-Run 頂", "direction": "bearish"},
    {"pattern": "BARR_BOTTOM", "nameZh": "Bump-and-Run 底", "direction": "bullish"},
    {"pattern": "ABCD_BULLISH", "nameZh": "ABCD（看漲）", "direction": "bullish"},
    {"pattern": "ABCD_BEARISH", "nameZh": "ABCD（看跌）", "direction": "bearish"},
    {"pattern": "GARTLEY_BULLISH", "nameZh": "Gartley（看漲）", "direction": "bullish"},
    {"pattern": "GARTLEY_BEARISH", "nameZh": "Gartley（看跌）", "direction": "bearish"},
    {"pattern": "BAT_BULLISH", "nameZh": "Bat（看漲）", "direction": "bullish"},
    {"pattern": "BAT_BEARISH", "nameZh": "Bat（看跌）", "direction": "bearish"},
    {"pattern": "BUTTERFLY_BULLISH", "nameZh": "Butterfly（看漲）", "direction": "bullish"},
    {"pattern": "BUTTERFLY_BEARISH", "nameZh": "Butterfly（看跌）", "direction": "bearish"},
    {"pattern": "CRAB_BULLISH", "nameZh": "Crab（看漲）", "direction": "bullish"},
    {"pattern": "CRAB_BEARISH", "nameZh": "Crab（看跌）", "direction": "bearish"},
]


def pattern_entry(x):
    if x is None:
        return None
    rr = x.get("rr") or {}
    return {
        "pattern": x["pattern"], "nameZh": x.get("name_zh"),
        "direction": x.get("direction"), "status5": x.get("status5"),
        "quality": x.get("quality_score"),
        "trigger": round(x["trigger"], 4) if x.get("trigger") is not None else None,
        "stop": round(x["stop"], 4) if x.get("stop") is not None else None,
        "target": round(x["target"], 4) if x.get("target") is not None else None,
        "distPct": r2(x.get("dist_pct")),
        "timeframe": x.get("timeframe"), "rr": rr.get("rr"),
        "rrStatus": rr.get("status"), "rrReason": rr.get("reason"),
        "entry": round(rr["entry"], 4) if rr.get("entry") is not None else None,
        "trendGate": x.get("trend_gate"), "legacyState": x.get("legacy_state"),
        "riskPct": round(rr["risk_pct"], 3) if rr.get("risk_pct") is not None else None,
        "rewardPct": round(rr["reward_pct"], 3) if rr.get("reward_pct") is not None else None,
    }


def build_pattern_scan(existing):
    path = OUT / "pattern-scan.json"
    if not path.exists():
        raise Refuse("missing source: outputs/pattern-scan.json "
                     "(run: python3 -m screener pattern-scan --offline)")
    src = load(path)
    rows = {}
    seen = {}
    for row in src["rows"]:
        tfs = {}
        for tf in ("daily", "weekly", "monthly"):
            entries = [pattern_entry(x)
                       for x in row["timeframes"][tf]["patterns"]]
            tfs[tf] = entries
            for e in entries:
                seen.setdefault(e["pattern"],
                                {"pattern": e["pattern"],
                                 "nameZh": e["nameZh"],
                                 "direction": e["direction"]})
        rows[row["symbol"]] = {
            "bestActive": pattern_entry(row.get("best_active")),
            "bestRr": pattern_entry(row.get("best_rr")),
            "timeframes": tfs,
        }
    # Catalog: preserve existing order for known patterns, append new
    # detectors in first-occurrence order, keep zero-hit mainstream tiles.
    catalog, placed = [], set()
    for c in (existing or {}).get("catalog", []):
        if c["pattern"] in seen or c in ZERO_HIT or \
                c["pattern"] in {z["pattern"] for z in ZERO_HIT}:
            catalog.append(c)  # keep curated nameZh/direction
            placed.add(c["pattern"])
    for pat, entry in seen.items():
        if pat not in placed:
            catalog.append(entry)
            placed.add(pat)
    for z in ZERO_HIT:
        if z["pattern"] not in placed:
            catalog.append(z)
    return {
        "version": src["version"],
        "chartPatternVersion": src["chart_pattern_version"],
        "asOf": src["as_of"], "universeCount": src["universe_count"],
        "stocksWithBestActive": src["stocks_with_best_active"],
        "disclaimer": src["disclaimer"], "intraday": src["intraday"],
        "catalog": catalog, "rows": rows,
    }, "outputs/pattern-scan.json"


# ---------------------------------------------------------------- i challenger
def build_i_challenger():
    path = OUT / "i-challenger-shadow.json"
    if not path.exists():
        raise Refuse("missing source: outputs/i-challenger-shadow.json "
                     "(run: python3 -m screener i-challenger-shadow)")
    src = load(path)
    latest = src["slices"][-1]
    audit_src = latest.get("audit", {})
    meta = {
        "runId": src["runId"], "candidateId": src["candidateId"],
        "frozenV2CandidateId": src["frozenV2CandidateId"],
        "shadowOnly": src["shadowOnly"],
        "gatesCanSlimI": src["gatesCanSlimI"],
        "enforced": src["enforced"],
        "promotionGateMet": src["promotionGateMet"],
        "scheduledCandidates": src["scheduledCandidates"],
        "formula": src["formula"],
        "sensitivityNote": src["sensitivityNote"],
        "inputs": src["inputs"], "panelScope": src["panelScope"],
        "cutoffAt": datetime.datetime.fromtimestamp(
            src["cutoffAtEpoch"], datetime.timezone.utc).date().isoformat(),
        "pitLimit": src["pitLimit"], "pairs": latest["pairs"],
        "sensitivityGridCapsPct": src["sensitivityGridCapsPct"],
        "v1Ledger": src["v1LedgerLatestPair"],
        "challengerLedger": latest["challengerLedger"],
        "frozenV2Ledger": latest["frozenV2Ledger"],
        "audit": {
            "onePairTotal": audit_src.get("onePairFailTotal"),
            "priorPassLatestFail":
                audit_src.get("onePairSplit", {}).get("prior_pass_latest_fail"),
            "latestPassPriorFail":
                audit_src.get("onePairSplit", {}).get("latest_pass_prior_fail"),
            "v1PassV2FailTotal": audit_src.get("v1PassV2FailTotal"),
            "v1PassV2FailPriorNegative":
                audit_src.get("v1PassV2FailPriorGainSign", {}).get("negative"),
            "v1PassV2FailPriorPositive":
                audit_src.get("v1PassV2FailPriorGainSign", {}).get("positive"),
            "challengerAdmits":
                audit_src.get("v1PassV2FailChallengerOutcome", {}).get("pass"),
            "challengerRejects":
                audit_src.get("v1PassV2FailChallengerOutcome", {}).get("fail"),
        },
        "sensitivityGrid": [
            {k: g[k] for k in ("priorCapPct", "pass", "fail", "unknown")}
            for g in latest["sensitivityGrid"]],
        "sensitivityMonotonicPass": latest["sensitivityMonotonicPass"],
        "migrationV1ToChallenger": src["migrationV1ToChallengerLatestSlice"],
        "migrationFrozenV2ToChallenger":
            src["migrationFrozenV2ToChallengerLatestSlice"],
    }
    rows = {}
    for r in src["latestRows"]:
        rows[r["symbol"]] = {k: r[k] for k in
                             ["v1", "v2", "v2Reason", "challenger",
                              "challengerReason", "capped", "pairCounts"]}
    return {"meta": meta, "rows": rows}, "outputs/i-challenger-shadow.json"


# ---------------------------------------------------------------- changes
def _scan_files():
    return sorted(OUT.glob("phase1_scan_????-??-??.json"))


def build_changes():
    """What changed since the previous scan (Phase 5).

    Compares the newest engine scan with the previous dated scan on
    fields both carry with the same semantics (universe, Minervini
    passed_count, CAN SLIM rule letters as embedded at scan time --
    I is the scan-time unknown in both, enforced I is a panel-side
    override and is NOT diffed here -- VCP/cup pat state, chart
    primary pattern/status, RS rating). Descriptive transitions
    only; a symbol absent from one scan is universe in/out, never a
    fabricated transition. Fail-closed when no previous scan exists.
    """
    files = _scan_files()
    if len(files) < 2:
        raise Refuse("missing previous scan: need two "
                     "outputs/phase1_scan_<asOf>.json files for "
                     "changes-data.json")
    prev_path, curr_path = files[-2], files[-1]
    prev, curr = load(prev_path), load(curr_path)
    P = {r["symbol"]: r for r in prev["results"]}
    C = {r["symbol"]: r for r in curr["results"]}
    both = sorted(set(P) & set(C))

    def min8(rows):
        return {s for s, r in rows.items()
                if r["minervini"]["passed_count"] >= 8}

    def pat_active(rows):
        return {s for s, r in rows.items()
                if r["pat"]["state"] in
                ("candidate", "weak_breakout", "confirmed",
                 "confirmed_breakout")}

    def chart_primary(r):
        prim = (r.get("chartPat") or {}).get("primary")
        return (prim["pattern"], prim["status"]) if prim else None

    pat_transitions = []
    chart_transitions = []
    can_transitions = {k: [] for k in "CANSLIM"}
    rs_movers = []
    for s in both:
        a, b = P[s], C[s]
        pa = (a["pat"]["pattern"], a["pat"]["state"])
        pb = (b["pat"]["pattern"], b["pat"]["state"])
        if pa != pb:
            pat_transitions.append(
                {"symbol": s, "from": list(pa), "to": list(pb)})
        ca, cb = chart_primary(a), chart_primary(b)
        if ca != cb:
            chart_transitions.append(
                {"symbol": s,
                 "from": list(ca) if ca else None,
                 "to": list(cb) if cb else None})
        for k in "CANSLIM":
            ra = a["can_slim"]["rules"].get(k, "unknown")
            rb = b["can_slim"]["rules"].get(k, "unknown")
            if ra != rb:
                can_transitions[k].append(
                    {"symbol": s, "from": ra, "to": rb})
        ra = (a.get("rs") or {}).get("rating")
        rb = (b.get("rs") or {}).get("rating")
        if ra is not None and rb is not None and ra != rb:
            rs_movers.append({"symbol": s, "from": ra, "to": rb,
                              "delta": rb - ra})
    rs_movers.sort(key=lambda x: (-abs(x["delta"]), x["symbol"]))

    def count(rows, fn):
        return sum(1 for r in rows.values() if fn(r))

    summary = {
        "universePrev": len(P), "universeCurr": len(C),
        "minervini8Prev": len(min8(P)), "minervini8Curr": len(min8(C)),
        "patActivePrev": len(pat_active(P)),
        "patActiveCurr": len(pat_active(C)),
        "chartPrimaryCandidatePrev": count(
            P, lambda r: (chart_primary(r) or (None, None))[1] == "candidate"),
        "chartPrimaryCandidateCurr": count(
            C, lambda r: (chart_primary(r) or (None, None))[1] == "candidate"),
        "chartPrimaryConfirmedPrev": count(
            P, lambda r: (chart_primary(r) or (None, None))[1] == "confirmed"),
        "chartPrimaryConfirmedCurr": count(
            C, lambda r: (chart_primary(r) or (None, None))[1] == "confirmed"),
        "candleNamesPrev": prev.get("candleSignalNames"),
        "candleNamesCurr": curr.get("candleSignalNames"),
    }
    data = {
        "version": "muse.scan_changes.v1",
        "prevAsOf": prev["asOf"], "currAsOf": curr["asOf"],
        "prevSource": prev_path.name, "currSource": curr_path.name,
        "note": ("Descriptive transitions between the two embedded "
                 "engine scans. CAN SLIM letters are scan-time "
                 "embedded values (I unknown in both; enforced I is "
                 "panel-side and not diffed). Universe in/out is "
                 "constituent change, not a signal."),
        "summary": summary,
        "universeAdded": sorted(set(C) - set(P)),
        "universeRemoved": sorted(set(P) - set(C)),
        "minervini8Entered": sorted(min8(C) - min8(P)),
        "minervini8Left": sorted(min8(P) - min8(C)),
        "patActiveEntered": sorted(pat_active(C) - pat_active(P)),
        "patActiveLeft": sorted(pat_active(P) - pat_active(C)),
        "patTransitions": pat_transitions,
        "chartTransitions": chart_transitions,
        "canSlimTransitions": can_transitions,
        "rsMovers": rs_movers[:20],
    }
    return data, f"outputs/{prev_path.name} -> outputs/{curr_path.name}"


# ---------------------------------------------------------------- stubs (CI)
STUB_NOTE = "STUB (CI only, no market data) - regenerate with scripts/panel-reseed.py --write"


def stubs():
    return {
        "scan-data.json": {"meta": {"asOf": "STUB", "executedAt": "STUB",
                                    "note": STUB_NOTE},
                           "results": [{"symbol": "STUB"}]},
        "charts.json": {},
        "weekly-charts.json": {},
        "release-data.json": {
            "releaseId": "STUB", "schemaVersion": "STUB",
            "createdAt": "STUB", "asOf": "STUB",
            "evidenceCutoffAt": "STUB", "featureSetId": "STUB",
            "coverage": {"actual": 0, "expected": 0},
            "summary": {
                "sec13f_qoq_broadening": {"pass": 0, "fail": 0, "unknown": 0},
                "form4_insider_buying_90d": {"pass": 0, "fail": 0, "unknown": 0}},
            "stocks": {}},
        "ownership-data.json": {"version": "STUB", "runId": "STUB",
                                "note": STUB_NOTE, "tickers": {}},
        "pattern-scan-data.json": {
            "version": "STUB", "chartPatternVersion": "STUB",
            "asOf": "STUB", "universeCount": 0, "stocksWithBestActive": 0,
            "disclaimer": STUB_NOTE,
            "intraday": {"1H": "unavailable_no_source",
                         "4H": "unavailable_no_source",
                         "note": STUB_NOTE}, "catalog": [],
            "rows": {}},
        "i-challenger-data.json": {"meta": {"runId": "STUB",
                                            "note": STUB_NOTE}, "rows": {}},
        "institutional-data.json": {"source": STUB_NOTE, "tickers": {},
                                    "unknown": [], "quarantined": []},
        "changes-data.json": {"version": "STUB", "prevAsOf": "STUB",
                              "currAsOf": "STUB", "note": STUB_NOTE,
                              "summary": {}, "universeAdded": [],
                              "universeRemoved": [],
                              "minervini8Entered": [], "minervini8Left": [],
                              "patActiveEntered": [], "patActiveLeft": [],
                              "patTransitions": [], "chartTransitions": [],
                              "canSlimTransitions": {}, "rsMovers": []},
    }


def is_stub(path):
    try:
        text = path.read_text()
    except OSError:
        return False
    return "STUB" in text[:2000] or text.strip() == "{}"


# ---------------------------------------------------------------- diff
def diff_paths(a, b, path="", out=None, limit=15):
    if out is None:
        out = []
    if len(out) >= limit:
        return out
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b), key=str):
            if k not in a:
                out.append(f"{path}/{k}: only in existing")
            elif k not in b:
                out.append(f"{path}/{k}: only in regenerated")
            else:
                diff_paths(a[k], b[k], f"{path}/{k}", out, limit)
            if len(out) >= limit:
                break
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append(f"{path}: len {len(a)} (regen) vs {len(b)} (existing)")
        for i, (x, y) in enumerate(zip(a, b)):
            diff_paths(x, y, f"{path}[{i}]", out, limit)
            if len(out) >= limit:
                break
    elif a != b:
        out.append(f"{path}: {a!r:.80} (regen) vs {b!r:.80} (existing)")
    return out


def count_diffs(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        return sum(count_diffs(a.get(k), b.get(k))
                   for k in set(a) | set(b))
    if isinstance(a, list) and isinstance(b, list):
        return abs(len(a) - len(b)) + sum(
            count_diffs(x, y) for x, y in zip(a, b))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return 0 if abs(a - b) <= 1e-6 * max(1, abs(a), abs(b)) else 1
    return 0 if a == b else 1


# ---------------------------------------------------------------- main
def regenerate():
    """Return {filename: (data, source_desc)} or raise Refuse."""
    existing = {}
    for name in REQUIRED:
        p = EMB / name
        existing[name] = load(p) if p.exists() and not is_stub(p) else None
    scan_src_path = newest_scan()
    symbols = [r["symbol"] for r in load(scan_src_path)["results"]]
    charts, charts_src = build_charts(symbols)
    scan, scan_src = build_scan(set(charts), existing["scan-data.json"])
    weekly, weekly_src = build_weekly(symbols)
    release, release_src = build_release()
    ownership, own_src = build_ownership(existing["ownership-data.json"])
    pattern, pat_src = build_pattern_scan(existing["pattern-scan-data.json"])
    challenger, ic_src = build_i_challenger()
    changes, changes_src = build_changes()
    return {
        "scan-data.json": (scan, f"outputs/{scan_src}"),
        "charts.json": (charts, charts_src),
        "weekly-charts.json": (weekly, weekly_src),
        "release-data.json": (release, release_src),
        "ownership-data.json": (ownership, own_src),
        "pattern-scan-data.json": (pattern, pat_src),
        "i-challenger-data.json": (challenger, ic_src),
        "changes-data.json": (changes, changes_src),
    }, existing


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true",
                    help="diff regenerated vs existing (default)")
    ap.add_argument("--write", action="store_true",
                    help="write regenerated embedded JSONs (all-or-nothing)")
    ap.add_argument("--stub", action="store_true",
                    help="CI only: write labelled stub JSONs")
    ap.add_argument("--force-stub", action="store_true",
                    help="allow --stub to overwrite non-stub files")
    args = ap.parse_args()

    if args.stub:
        for name, data in stubs().items():
            p = EMB / name
            if p.exists() and not is_stub(p) and not args.force_stub:
                print(f"refusing to stub over real data: {p} "
                      "(--force-stub to override)", file=sys.stderr)
                return 2
        for name, data in stubs().items():
            (EMB / name).write_text(json.dumps(data, indent=1) + "\n")
            print(f"stub  {name}")
        print("STUBS WRITTEN - CI only, never deploy this panel state")
        return 0

    try:
        regen, existing = regenerate()
    except Refuse as e:
        print(f"panel-reseed: {e}", file=sys.stderr)
        print("nothing written (fail-closed)", file=sys.stderr)
        return 2

    inst = EMB / "institutional-data.json"
    legacy = EMB / "sec13f-data.json"
    if legacy.exists():
        print("note: sec13f-data.json is legacy/unused (not imported); "
              "left untouched")
    if not inst.exists() or is_stub(inst):
        print("panel-reseed: institutional-data.json missing and NOT "
              "regenerable from files (engine DB export does not exist); "
              "refusing to fabricate it", file=sys.stderr)
        if args.write:
            print("nothing written (fail-closed)", file=sys.stderr)
            return 2
    else:
        print("note: institutional-data.json carried over untouched "
              "(no file source; see script docstring)")

    if args.write:
        for name, (data, src) in regen.items():
            tmp = EMB / (name + ".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False,
                                      separators=(",", ":")) + "\n")
            tmp.rename(EMB / name)
            print(f"wrote {name}  <- {src}")
        print("next: scripts/panel-sync.sh deploy, then panel tests "
              "(bun test in panel/ or the deployment target)")
        return 0

    drift = False
    for name, (data, src) in regen.items():
        cur = existing.get(name)
        if cur is None:
            print(f"MISSING {name}  (source: {src}) - run --write")
            drift = True
            continue
        n = count_diffs(data, cur)
        if n == 0:
            print(f"ok      {name}  <- {src}")
        else:
            drift = True
            print(f"DRIFT   {name}  <- {src}: {n} differing leaves")
            for line in diff_paths(data, cur):
                print(f"          {line}")
    return 1 if drift else 0


if __name__ == "__main__":
    sys.exit(main())
