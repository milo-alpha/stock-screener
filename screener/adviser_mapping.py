"""N-CEN / Form ADV adviser mapping attempt (fail-closed).

Exact-identifier chain only, no name guessing:

  N-PORT series_id
    -> latest N-CEN filing for that series (period <= pinned
       period, filed <= pinned cutoff) : ADVISER.tsv rows carry
       adviser FILE_NUM (801-/802-), CRD, LEI -- no CIK
    -> SEC Form ADV monthly roster (registered + exempt):
       SEC# == FILE_NUM exactly, CIK# + total CIK count
    -> mapped only if exactly one CIK is reported AND that CIK
       is a 13F manager in manager_dimension for the period.

Anything else is a typed unmapped status (adv_no_cik,
adv_multi_cik_ambiguous, cik_not_13f_manager,
file_num_not_in_adv, no_file_num, series_not_in_ncen_latest).
Name similarity is never used.

Source-facts allowlist (Sol/Neon consensus 2026-12-26): only
as-filed facts are stored -- N-CEN index fund type (IS_INDEX),
adviser/subadviser edges with dates/accession, ADV identity
(SEC#/CRD/CIK/firm type/status/latest filing date). NO mandate
labels are invented from this mapping: prospectus mandate is a
separate evidence lane, so mandate evidence generated here is
honestly 0 until that lane (plus asset-coverage gates) exists.
Yahoo is not an input. Nothing here gates CAN SLIM I.

Downloads are sequential, cached under data/adviser_mapping/,
declared SEC UA from env (data.sec_ua), one request at a time
with spacing -- no burst, well under SEC fair-access limits.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import time
import urllib.request
import zipfile
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from . import data as D

NCEN_URL = ("https://www.sec.gov/files/dera/data/"
            "form-n-cen-data-sets/{q}_ncen.zip")
ADV_PAGE = "https://www.sec.gov/files/foia/docs/invafoia.htm"
DEFAULT_QUARTERS = ("2025q4", "2026q1", "2026q2", "2026q3")
DEFAULT_ADV_LABEL = "September 2026"
ALLOWLIST = (
    "N-CEN IS_INDEX fund type as filed; N-CEN adviser/subadviser "
    "edges (name, FILE_NUM, CRD, LEI, accession, period, filed "
    "date); ADV identity (SEC#, CRD, CIK#, firm type, SEC status, "
    "latest ADV filing date). No mandate label is derived; "
    "prospectus mandate is separate.")


def _fetch(url, dest, fetcher=None, sleep_seconds=0.5):
    dest = Path(dest)
    if dest.exists() and dest.stat().st_size:
        raw = dest.read_bytes()
        return {"url": url, "path": str(dest), "bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "cached": True}
    if fetcher is not None:
        raw = fetcher(url)
        if isinstance(raw, str):
            raw = raw.encode()
    else:
        req = urllib.request.Request(
            url, headers={"User-Agent": D.sec_ua(),
                          "Accept": "*/*"})
        with urllib.request.urlopen(req, timeout=120) as r:
            raw = r.read()
        if sleep_seconds:
            time.sleep(sleep_seconds)  # sequential, no burst
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(raw)
    return {"url": url, "path": str(dest), "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "cached": False}


def download_sources(cache_dir="data/adviser_mapping",
                     quarters=DEFAULT_QUARTERS,
                     adv_label=DEFAULT_ADV_LABEL, fetcher=None):
    """Sequential cached downloads; returns source manifest."""
    cache = Path(cache_dir)
    sources = []
    for q in quarters:
        sources.append(_fetch(NCEN_URL.format(q=q),
                              cache / f"{q}_ncen.zip", fetcher))
    page = _fetch(ADV_PAGE, cache / "invafoia.htm", fetcher)
    sources.append(page)
    html = Path(page["path"]).read_text(errors="replace")
    links = re.findall(
        r'href="([^"]+)"[^>]*>([^<]*'
        + re.escape(adv_label) + r'[^<]*)', html, re.I)
    if len(links) < 2:
        return {"status": "unavailable",
                "reason": f"adv_links_not_found_for_{adv_label}",
                "sources": sources}
    adv_paths = []
    for href, _label in links[:2]:
        url = href if href.startswith("http") \
            else "https://www.sec.gov" + href
        dest = cache / Path(href).name
        sources.append(_fetch(url, dest, fetcher))
        adv_paths.append(str(dest))
    return {"status": "ok", "sources": sources,
            "ncenZips": [str(cache / f"{q}_ncen.zip")
                         for q in quarters],
            "advZips": adv_paths, "advLabel": adv_label,
            "userAgent": D.sec_ua(),
            "ratePolicy": "sequential single requests, 0.5s "
                          "spacing, cached; SEC fair access"}


def _rows(zf, name, delimiter="\t"):
    with zf.open(name) as f:
        yield from csv.DictReader(
            io.TextIOWrapper(f, encoding="utf-8", errors="replace"),
            delimiter=delimiter)


def _ncen_date(s):
    try:
        return datetime.strptime(
            (s or "").strip(), "%d-%b-%Y").date().isoformat()
    except ValueError:
        return (s or "").strip() or None


def parse_ncen_latest(zip_paths, period="2026-09-30",
                      cutoff_date="2026-11-30"):
    """Latest N-CEN filing per series within period/cutoff.

    Returns {series_id: {accession, registrantCik, periodEnd,
    filedDate, isIndex, fundName, advisers:[...]}}.
    """
    subs, funds, adviser_rows = {}, {}, []
    for zp in zip_paths:
        zf = zipfile.ZipFile(zp)
        names = {n.upper(): n for n in zf.namelist()}
        for r in _rows(zf, names["SUBMISSION.TSV"]):
            subs[r["ACCESSION_NUMBER"]] = {
                "filedDate": _ncen_date(r.get("FILING_DATE")),
                "periodEnd": _ncen_date(
                    r.get("REPORT_ENDING_PERIOD")),
                "registrantCik": int(r["CIK"]) if
                (r.get("CIK") or "").strip().isdigit() else None,
                "submissionType": r.get("SUBMISSION_TYPE")}
        for r in _rows(zf, names["FUND_REPORTED_INFO.TSV"]):
            funds[r["FUND_ID"]] = {
                "seriesId": (r.get("SERIES_ID") or "").strip(),
                "isIndex": (r.get("IS_INDEX") or "").strip()
                or None,
                "fundName": r.get("FUND_NAME")}
        for r in _rows(zf, names["ADVISER.TSV"]):
            adviser_rows.append(r)
    latest = {}
    for fund_id, fund in funds.items():
        sid = fund["seriesId"]
        accession = fund_id.split("_")[0]
        sub = subs.get(accession)
        if not sid or not sub or not sub["periodEnd"] \
                or not sub["filedDate"]:
            continue
        if sub["periodEnd"] > period \
                or sub["filedDate"] > cutoff_date:
            continue
        key = (sub["periodEnd"], sub["filedDate"], accession)
        if sid not in latest or key > latest[sid]["_key"]:
            latest[sid] = {"_key": key, "fundId": fund_id,
                           "accession": accession, **sub, **fund,
                           "advisers": []}
    by_fund = {v["fundId"]: v for v in latest.values()}
    for r in adviser_rows:
        entry = by_fund.get(r.get("FUND_ID"))
        if entry is None:
            continue
        entry["advisers"].append({
            "adviserType": (r.get("ADVISER_TYPE") or "").strip(),
            "adviserName": r.get("ADVISER_NAME"),
            "fileNum": (r.get("FILE_NUM") or "").strip() or None,
            "crd": (r.get("CRD_NUM") or "").strip() or None,
            "lei": (r.get("ADVISER_LEI") or "").strip() or None,
            "terminatedDate": (r.get("ADVISOR_TERMINATED_DATE")
                               or "").strip() or None})
    for v in latest.values():
        v.pop("_key", None)
    return latest


def parse_adv(zip_paths):
    """ADV roster by exact SEC# (801-/802-)."""
    adv = {}
    for zp in zip_paths:
        zf = zipfile.ZipFile(zp)
        for name in zf.namelist():
            if not name.lower().endswith(".csv"):
                continue
            for r in _rows(zf, name, delimiter=","):
                sec = (r.get("SEC#") or "").strip()
                if not sec:
                    continue
                cik_raw = (r.get("CIK#") or "").strip()
                total_raw = (r.get("Total number of CIK numbers")
                             or "").strip()
                adv[sec] = {
                    "secNum": sec,
                    "crd": (r.get("Organization CRD#")
                            or "").strip() or None,
                    "cik": int(cik_raw) if cik_raw.isdigit()
                    else None,
                    "cikCount": int(total_raw)
                    if total_raw.isdigit() else None,
                    "firmType": r.get("Firm Type"),
                    "secStatus": r.get("SEC Current Status"),
                    "latestAdvFilingDate":
                        r.get("Latest ADV Filing Date"),
                    "primaryBusinessName":
                        r.get("Primary Business Name")}
    return adv


def classify_edge(adviser, adv, manager_ciks):
    """Exact chain classification; never name-based."""
    if adviser.get("terminatedDate"):
        return "terminated_adviser", None, None
    file_num = adviser.get("fileNum")
    if not file_num:
        return "no_file_num", None, None
    row = adv.get(file_num)
    if row is None:
        return "file_num_not_in_adv", None, None
    if row["cik"] is None:
        return "adv_no_cik", None, row
    if row["cikCount"] is not None and row["cikCount"] != 1:
        return "adv_multi_cik_ambiguous", None, row
    if row["cik"] not in manager_ciks:
        return "cik_not_13f_manager", None, row
    return "mapped_exact_cik", row["cik"], row


def build_adviser_mapping(conn, clock, ncen_zips, adv_zips,
                          period="2026-09-30",
                          cutoff_date="2026-11-30",
                          adv_label=DEFAULT_ADV_LABEL):
    """Store as-filed edges for N-PORT series; report counts.

    Mandate evidence generated is 0 by design (allowlist above).
    """
    if not ncen_zips or not adv_zips or not all(
            Path(p).exists() for p in [*ncen_zips, *adv_zips]):
        return {"status": "unavailable",
                "reason": "ncen_or_adv_sources_missing_run_download",
                "ncenZips": list(ncen_zips),
                "advZips": list(adv_zips)}
    latest = parse_ncen_latest(ncen_zips, period, cutoff_date)
    adv = parse_adv(adv_zips)
    if not latest or not adv:
        return {"status": "unavailable",
                "reason": "ncen_or_adv_parse_empty",
                "ncenSeriesLatest": len(latest),
                "advSecNumbers": len(adv)}
    managers = {r[0]: r[1] for r in conn.execute(
        "SELECT manager_cik,name FROM manager_dimension "
        "WHERE period_of_report=?", (period,))}
    nport_series = {r[0]: r[1] for r in conn.execute(
        "SELECT series_id,registrant_cik FROM nport_series")}
    status_counts = Counter()
    series_not_in_ncen = 0
    mapped_series, mapped_managers = set(), set()
    index_mapped_series = set()
    rows = []
    now = clock()
    for sid, registrant_cik in sorted(nport_series.items()):
        entry = latest.get(sid)
        if entry is None:
            series_not_in_ncen += 1
            continue
        if not entry["advisers"]:
            status_counts["ncen_no_adviser_rows"] += 1
            continue
        for adviser in entry["advisers"]:
            status, manager_cik, adv_row = classify_edge(
                adviser, adv, set(managers))
            status_counts[status] += 1
            if status == "mapped_exact_cik" \
                    and adviser["adviserType"] == "Advisor":
                mapped_series.add(sid)
                mapped_managers.add(manager_cik)
                if entry["isIndex"] == "Y":
                    index_mapped_series.add(sid)
            evidence = {
                "allowlist": ALLOWLIST,
                "ncenIsIndex": entry["isIndex"],
                "adv": ({k: adv_row[k] for k in (
                    "secNum", "crd", "cik", "cikCount", "firmType",
                    "secStatus", "latestAdvFilingDate")}
                    if adv_row else None),
                "advRosterLabel": adv_label,
                "managerName13f": managers.get(manager_cik),
                "nameUsedForMapping": False}
            rows.append((
                sid, adviser["adviserType"] or "unknown",
                adviser["adviserName"], adviser["fileNum"] or "",
                adviser["crd"], adviser["lei"], manager_cik,
                status, entry["accession"], entry["periodEnd"],
                entry["filedDate"], entry["isIndex"],
                entry["registrantCik"] or registrant_cik,
                adv_row["secNum"] if adv_row else None,
                adv_row["latestAdvFilingDate"] if adv_row else None,
                json.dumps(evidence, ensure_ascii=False),
                period, now))
    # Dedupe by PK (same adviser can be listed twice in N-CEN);
    # mapped_exact wins over other statuses for the same key.
    deduped = {}
    for r in rows:
        key = (r[0], r[1], r[3], r[16])
        if key not in deduped or r[7] == "mapped_exact_cik":
            deduped[key] = r
    rows = list(deduped.values())
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DELETE FROM adviser_series_edges "
                     "WHERE period_of_report=?", (period,))
        conn.executemany(
            "INSERT OR REPLACE INTO adviser_series_edges VALUES "
            "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    # Series-level disposition (Advisor edges only).
    advisor_status = Counter()
    per_series = defaultdict(list)
    for r in rows:
        if r[1] == "Advisor":
            per_series[r[0]].append(r[7])
    for sid in nport_series:
        sts = per_series.get(sid)
        if not sts:
            advisor_status["no_advisor_edge"] += 1
        elif "mapped_exact_cik" in sts:
            advisor_status["mapped_exact_cik"] += 1
        else:
            advisor_status[sorted(sts)[0]] += 1
    return {
        "status": "ok", "period": period,
        "cutoffDate": cutoff_date, "advRosterLabel": adv_label,
        "ncenSeriesLatest": len(latest),
        "advSecNumbers": len(adv),
        "nportSeries": len(nport_series),
        "edgesStored": len(rows),
        "seriesNotInNcenLatest": series_not_in_ncen,
        "edgeStatusCounts": dict(Counter(r[7] for r in rows)),
        "seriesAdvisorDisposition": dict(advisor_status),
        "mappedSeries": len(mapped_series),
        "mappedManagers": len(mapped_managers),
        "mappedSeriesNcenIsIndexY": len(index_mapped_series),
        "mandateEvidenceGenerated": 0,
        "mandateBlocker": (
            "allowlist source facts only; no mandate label is "
            "derived from N-CEN/ADV identity or IS_INDEX alone -- "
            "prospectus mandate is a separate lane and asset-"
            "coverage gates are not met by identity mapping"),
        "allowlist": ALLOWLIST,
        "note": ("exact FILE_NUM->SEC#->single CIK chain only; "
                 "no name guessing; subadviser edges stored as "
                 "facts, never asset-allocated; Yahoo not an "
                 "input; diagnostic only, does not gate I"),
    }
