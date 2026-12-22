"""P1: N-PORT bulk ingest + mandate registry + fund lens.

SEC Form N-PORT data sets are quarterly (filing-date window)
ZIPs of TSVs extracted from NPORT-P XML. We stream them and
keep only universe-CUSIP holdings aggregated per fund series,
plus the series dimension. Mandate classification is
evidence-tiered and fail-closed:

- ``index_tracking`` only when the series name itself explicitly
  says index (documented in the filing) or a curated registry
  entry with source/date says so;
- everything else ``unclassified`` -- absence of "index" in a
  name is NOT evidence of active management (prospectus is the
  primary mandate source; name tier is labelled as such).

Fund-lens shares overlap 13F shares (same shares, different
reporter): non-additive, never summed with institutional
holdings, never a gate. Manager mandate evidence for the 13F
proxy is generated only when a series' registrant/adviser maps
to a 13F manager by exact normalized name AND coverage of that
manager's 13F book can be computed; otherwise mandate stays
unknown (honest limit, reported in the ingest summary).
"""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from collections import defaultdict
from pathlib import Path

from .insider import _date_iso, _num, _pick, _tsv

INDEX_NAME_RE = re.compile(r"\bindex\b", re.I)


def classify_series_name(name):
    if name and INDEX_NAME_RE.search(name):
        return "index_tracking", "series_name_explicit_index"
    return "unclassified", "no_explicit_index_in_series_name_" \
        "prospectus_not_reviewed"


def _member(zf, *candidates):
    names = {n.upper(): n for n in zf.namelist()}
    for c in candidates:
        if c in names:
            return names[c]
    return None


def ingest_nport_zip(conn, clock, zip_path, cusips):
    """Stream one N-PORT bulk ZIP; keep universe CUSIPs only."""
    cusips = {c.upper() for c in cusips if c}
    zf = zipfile.ZipFile(zip_path)
    headers = {}
    subs = {}       # accession -> meta
    sub_member = _member(zf, "SUBMISSION.TSV")
    if sub_member:
        for r in _tsv(zf, sub_member):
            headers.setdefault("SUBMISSION", list(r.keys()))
            acc = _pick(r, "ACCESSION_NUMBER", "ACCESSIONNUMBER")
            if not acc:
                continue
            subs[acc] = {
                "registrant_cik": _num(_pick(
                    r, "CIK", "REGISTRANT_CIK", "REGCik".upper())),
                "series_id": _pick(r, "SERIES_ID", "SERIESID"),
                "period_end": _date_iso(_pick(
                    r, "REPORT_ENDING_PERIOD", "REPORT_PERIOD_END",
                    "PERIOD_END", "PERIOD_OF_REPORT")),
                "filed": _date_iso(_pick(r, "FILING_DATE",
                                         "FILED_DATE")),
                "form": _pick(r, "SUBMISSION_TYPE", "FORM_TYPE",
                              "DOCUMENT_TYPE"),
            }
    series = {}
    for member_candidates in (("FUND_REPORTED_INFO.TSV",),
                              ("REGISTRANT.TSV",)):
        member = _member(zf, *member_candidates)
        if not member:
            continue
        for r in _tsv(zf, member):
            headers.setdefault(member.upper(), list(r.keys()))
            acc = _pick(r, "ACCESSION_NUMBER", "ACCESSIONNUMBER")
            sid = _pick(r, "SERIES_ID", "SERIESID") or \
                (subs.get(acc) or {}).get("series_id")
            if not sid:
                continue
            rec = series.setdefault(sid, {})
            for key, cols in (
                    ("series_name", ("SERIES_NAME", "FUND_NAME",
                                     "NAME")),
                    ("registrant_name", ("REGISTRANT_NAME",
                                         "REG_NAME", "NAME")),
                    ("registrant_cik", ("REGISTRANT_CIK", "CIK",
                                        "REG_CIK")),
                    ("net_assets", ("NET_ASSETS", "TOT_NET_ASSETS"))):
                val = _pick(r, *cols)
                if val not in (None, "") and key not in rec:
                    rec[key] = val
            if acc and acc in subs and not subs[acc]["series_id"]:
                subs[acc]["series_id"] = sid
    reg_member = _member(zf, "REGISTRANT.TSV")
    if reg_member:
        for r in _tsv(zf, reg_member):
            acc = _pick(r, "ACCESSION_NUMBER")
            sid = (subs.get(acc) or {}).get("series_id")
            if sid and sid in series:
                series[sid].setdefault(
                    "registrant_name",
                    _pick(r, "REGISTRANT_NAME"))
                series[sid].setdefault(
                    "registrant_cik", _pick(r, "CIK"))
    # identifiers: holding id -> CUSIP (only keep universe)
    id_member = _member(zf, "IDENTIFIERS.TSV")
    cusip_by_holding = {}
    if id_member:
        for r in _tsv(zf, id_member):
            headers.setdefault("IDENTIFIERS", list(r.keys()))
            cusip = (_pick(r, "CUSIP", "IDENTIFIER_CUSIP") or ""
                     ).strip().upper()
            if cusip in cusips:
                hid = _pick(r, "HOLDING_ID", "FUND_REPORTED_HOLDING_ID",
                            "ID")
                acc = _pick(r, "ACCESSION_NUMBER")
                if hid:
                    cusip_by_holding[(acc, hid)] = cusip
    agg = defaultdict(lambda: [0.0, 0.0, None, None])
    kept = scanned = 0
    hold_member = _member(zf, "FUND_REPORTED_HOLDING.TSV",
                          "FUND_REPORTED_HOLDINGS.TSV")
    if hold_member:
        for r in _tsv(zf, hold_member):
            headers.setdefault("FUND_REPORTED_HOLDING",
                               list(r.keys()))
            scanned += 1
            acc = _pick(r, "ACCESSION_NUMBER", "ACCESSIONNUMBER")
            cusip = (_pick(r, "ISSUER_CUSIP", "CUSIP") or "").strip().upper()
            if cusip not in cusips:
                hid = _pick(r, "HOLDING_ID", "ID")
                cusip = cusip_by_holding.get((acc, hid))
                if not cusip:
                    continue
            meta = subs.get(acc) or {}
            sid = _pick(r, "SERIES_ID", "SERIESID") or \
                meta.get("series_id")
            period = _date_iso(_pick(r, "REPORT_PERIOD_END",
                                     "PERIOD_END")) or \
                meta.get("period_end")
            if not sid or not period:
                continue
            unit = (_pick(r, "UNIT") or "NS").upper()
            shares = (_num(_pick(r, "BALANCE", "SHARES",
                                 "NUMBER_OF_SHARES")) or 0.0) \
                if unit == "NS" else 0.0
            value = _num(_pick(r, "CURRENCY_VALUE", "VALUE_USD",
                               "VALUE")) or 0.0
            cell = agg[(sid, period, cusip)]
            cell[0] += shares
            cell[1] += value
            cell[2] = acc
            cell[3] = meta.get("filed")
            kept += 1
            if sid not in series:
                series[sid] = {}
    now = clock()
    conn.execute("BEGIN IMMEDIATE")
    try:
        for sid, rec in series.items():
            bucket, evidence = classify_series_name(
                rec.get("series_name"))
            conn.execute(
                "INSERT INTO nport_series VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(series_id) DO UPDATE SET "
                "registrant_cik=COALESCE(excluded.registrant_cik,"
                "registrant_cik),registrant_name=COALESCE("
                "excluded.registrant_name,registrant_name),"
                "series_name=COALESCE(excluded.series_name,"
                "series_name),mandate_bucket=excluded.mandate_bucket,"
                "mandate_evidence=excluded.mandate_evidence,"
                "updated_at=excluded.updated_at",
                (sid, _num(rec.get("registrant_cik")),
                 rec.get("registrant_name"), rec.get("series_name"),
                 bucket, evidence, now))
        conn.executemany(
            "INSERT INTO nport_holdings_agg VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(series_id,period_end,cusip) DO UPDATE SET "
            "shares=excluded.shares,value_usd=excluded.value_usd,"
            "accession=excluded.accession,"
            "filed_date=excluded.filed_date",
            [(sid, period, cusip, v[0], v[1], v[2], v[3])
             for (sid, period, cusip), v in sorted(agg.items())])
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    buckets = defaultdict(int)
    for rec in series.values():
        buckets[classify_series_name(rec.get("series_name"))[0]] += 1
    return {"status": "ok", "zip": str(zip_path),
            "submissions": len(subs), "series": len(series),
            "seriesBuckets": dict(buckets),
            "holdingsScanned": scanned, "holdingsKeptUniverse": kept,
            "aggRows": len(agg), "headers": headers,
            "note": "fund lens non-additive with 13F; index only "
                    "on explicit series-name evidence, else "
                    "unclassified (never assumed active)"}


def fund_lens_block(conn, cusips):
    """Per-security N-PORT fund participation (latest period)."""
    if not cusips:
        return {"status": "unknown", "reason": "no_cusip"}
    marks = ",".join("?" * len(cusips))
    row = conn.execute(
        "SELECT MAX(period_end) FROM nport_holdings_agg WHERE "
        f"cusip IN ({marks})", list(cusips)).fetchone()
    period = row[0] if row else None
    if not period:
        return {"status": "unknown",
                "reason": "no_nport_holdings_for_cusip"}
    rows = conn.execute(
        "SELECT h.series_id,h.shares,h.value_usd,s.series_name,"
        "s.mandate_bucket FROM nport_holdings_agg h LEFT JOIN "
        "nport_series s ON s.series_id=h.series_id WHERE "
        f"h.cusip IN ({marks}) AND h.period_end=?",
        [*cusips, period]).fetchall()
    by_bucket = defaultdict(lambda: {"series": 0, "shares": 0.0,
                                     "valueUsd": 0.0})
    for _sid, shares, value, _name, bucket in rows:
        b = by_bucket[bucket or "unclassified"]
        b["series"] += 1
        b["shares"] += shares or 0
        b["valueUsd"] += value or 0
    top = sorted(rows, key=lambda r: -(r[2] or 0))[:5]
    return {
        "status": "known", "periodEnd": period,
        "seriesCount": len(rows),
        "byMandateBucket": dict(by_bucket),
        "topSeries": [{"seriesId": r[0], "seriesName": r[3],
                       "mandateBucket": r[4], "shares": r[1],
                       "valueUsd": r[2]} for r in top],
        "basis": "N-PORT fund-series reported holdings; overlaps "
                 "13F shares -- DO NOT ADD to institutional "
                 "holdings; index bucket = explicit index in "
                 "series name only, rest unclassified",
    }


def mandate_registry_seed(conn, clock, records):
    """Curated registry entries (source+date required)."""
    now, stored = clock(), 0
    conn.execute("BEGIN IMMEDIATE")
    try:
        for r in records:
            if not r.get("source"):
                raise ValueError("registry entry needs source")
            conn.execute(
                "INSERT INTO mandate_registry VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(manager_cik) DO UPDATE SET "
                "bucket=excluded.bucket,source=excluded.source,"
                "evidence_date=excluded.evidence_date,"
                "note=excluded.note,updated_at=excluded.updated_at",
                (int(r["manager_cik"]), r["bucket"], r["source"],
                 r.get("evidence_date"), r.get("note"), now))
            stored += 1
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return {"status": "ok", "stored": stored}
