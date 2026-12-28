"""SEC Form 13F bulk data-set ingestion into EdgarArchive (Phase 4 wiring).

The official bulk ZIPs are filing-date windows (e.g. Jun-Aug 2026
contains Q2 2026 reports plus late prior-period filings), each with
SUBMISSION / COVERPAGE / INFOTABLE TSVs. This adapter:

- archives the ZIP bytes content-addressed (raw evidence layer) and
  records its SHA-256 in the coverage watermark detail;
- ledgers every filing for the requested report periods -- original
  13F-HR, 13F-NT notices, and amendments with their declared
  COVERPAGE AMENDMENTTYPE (RESTATEMENT -> restatement, NEW HOLDINGS
  -> adds_new_holdings; anything else stays unknown and quarantines
  that manager-period in views, never guessed);
- streams INFOTABLE once, keeping normalized rows for kept filings.
  ``cusips`` scopes the normalized layer to the mapped universe
  (517/518 names, Q2+Q3 CUSIPs); ``cusips=None`` is the market-wide
  (H0) mode: every CUSIP normalized (~3.8-4.2M rows per filing-date
  window), streamed in chunks so no whole-table list is built.
- ``aggregate_cusips`` (H1) folds the effective filings into a
  per-CUSIP aggregate (manager count + comparable-panel QoQ delta)
  for every CUSIP in the market, so publishing the 518-name
  universe never rescans the market-wide table per security.

Re-ingesting the same ZIP is idempotent: filing rows are replaced
and their holdings deleted + reinserted in one transaction, so a
corrected bulk file supersedes cleanly without duplicating history.
Late filings for a period that arrive in a later window are simply
more accessions for that period -- point-in-time views key on
filed_at <= cutoff, so they never rewrite an earlier cutoff.

Descriptive only: manager count is the primary aggregate, reported
share sums are outlier-polluted, CAN SLIM I stays unknown.
"""
import csv
import hashlib
import io
import json
import os
import re
import shutil
import zipfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .edgar_archive import PARSER_VERSION, EdgarArchive, RawArchive, _epoch

AMENDMENT_TYPES = {"RESTATEMENT": "restatement",
                   "NEW HOLDINGS": "adds_new_holdings"}
BULK_URL = ("https://www.sec.gov/files/datastandardsinnovation/data/"
            "form-13f-data-sets/")


def _tsv(zf, name):
    with zf.open(name) as f:
        yield from csv.DictReader(
            io.TextIOWrapper(f, encoding="utf-8", errors="replace"),
            delimiter="\t")


def _period_iso(value):
    """'30-JUN-2026' -> '2026-06-30'; ISO passes through."""
    value = (value or "").strip()
    if not value:
        return None
    try:
        return datetime.strptime(value, "%d-%b-%Y").date().isoformat()
    except ValueError:
        return value[:10]


def _num(value):
    try:
        return float(str(value).replace(",", "")) if value not in (
            None, "") else None
    except ValueError:
        return None


def load_mapping_cusips(path):
    """Universe CUSIP scope + per-ticker history from a mapping JSON.

    Accepts the panel sec13f-data shape
    {tickers: {SYM: {cusipYYYYQn..., figi}}} -- any quarter keys
    (cusip2026Q2, cusip2026Q3, cusip2027Q1, ...), discovered
    dynamically and ordered chronologically, not hardcoded to the
    quarters that existed when this was written -- and the flat
    {SYM: {cusip, figi}} shape. Returns (cusips set, per_ticker).
    """
    raw = json.loads(Path(path).read_text())
    tickers = raw.get("tickers", raw) if isinstance(raw, dict) else {}
    cusips, per_ticker = set(), {}
    for sym, rec in tickers.items():
        if not isinstance(rec, dict):
            continue
        quarter_keys = sorted(
            (k for k in rec
             if re.fullmatch(r"cusip\d{4}Q[1-4]", k)),
            key=lambda k: (k[5:9], k[10]))
        hist = [rec[k] for k in quarter_keys if rec.get(k)]
        if rec.get("cusip"):
            hist.append(rec["cusip"])
        hist = list(dict.fromkeys(c.upper() for c in hist))
        if hist:
            per_ticker[sym.upper()] = {"cusips": hist,
                                       "figi": rec.get("figi")}
            cusips.update(hist)
    return cusips, per_ticker

def sync_historical_cusips(conn, clock, per_ticker, registry,
                          valid_from, valid_to):
    """Record superseded CUSIPs (e.g. OKE 682680103) as expired
    identifiers so period matching can find prior-quarter holders.
    The active identifier is untouched; VYLR-style unmapped names
    simply have no entry. Returns {ticker: [historical cusips]}."""
    added = {}
    for ticker, rec in sorted(per_ticker.items()):
        sid = registry.by_ticker(ticker)
        if sid is None:
            continue
        active = {r[0] for r in conn.execute(
            "SELECT id_value FROM security_identifiers WHERE "
            "security_id=? AND id_type='cusip' AND valid_to IS NULL",
            (sid,))}
        for cusip in rec["cusips"]:
            if cusip in active:
                continue
            owner = conn.execute(
                "SELECT security_id FROM security_identifiers WHERE "
                "id_type='cusip' AND id_value=? AND valid_to IS NULL",
                (cusip,)).fetchone()
            if owner and owner[0] != sid:
                continue  # actively owned elsewhere: never steal
            cur = conn.execute(
                "INSERT OR IGNORE INTO security_identifiers VALUES "
                "(?,'cusip',?,?,?)",
                (sid, cusip, _epoch(valid_from), _epoch(valid_to)))
            if cur.rowcount:
                added.setdefault(ticker, []).append(cusip)
    return added


def _archive_zip(zip_path, raw_dir, archive_raw=True):
    """Stream-hash the ZIP and archive it content-addressed.

    Returns (sha256, byte_len). Never loads the ~100MB ZIP (or its
    ~400MB INFOTABLE) into memory; an already-archived object (the
    normal re-ingest path) is not copied again.
    """
    digest = hashlib.sha256()
    size = 0
    with open(zip_path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
            size += len(chunk)
    sha = digest.hexdigest()
    if archive_raw:
        dest = RawArchive(raw_dir).path_for(sha)
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_suffix(".tmp")
            shutil.copyfile(zip_path, tmp)
            os.replace(tmp, dest)
    return sha, size


def ingest_bulk_zip(conn, clock, zip_path, periods, cusips=None,
                    raw_dir=None, source_url=None, archive_raw=True):
    """Ingest one bulk ZIP for the given ISO report periods.

    periods: iterable of 'YYYY-MM-DD'. cusips: set scope or None=all
    (market-wide H0). Returns a summary dict (counts, zip sha256,
    scope). One transaction for ledger+holdings; INFOTABLE is
    streamed and inserted in chunks inside that transaction, and
    the raw ZIP is archived first so a crash never leaves
    normalized rows without evidence.
    """
    zip_path = Path(zip_path)
    periods = {_period_iso(p) for p in periods}
    scope = {c.upper() for c in cusips} if cusips is not None else None
    sha, zip_bytes = _archive_zip(zip_path, raw_dir, archive_raw)
    url = source_url or (BULK_URL + zip_path.name)
    now = clock()

    with zipfile.ZipFile(zip_path) as zf:
        cover = {r["ACCESSION_NUMBER"]: r
                 for r in _tsv(zf, "COVERPAGE.tsv")}
        filings = {}
        for r in _tsv(zf, "SUBMISSION.tsv"):
            period = _period_iso(r["PERIODOFREPORT"])
            if period not in periods:
                continue
            form = r["SUBMISSIONTYPE"].strip()
            amendment_type = None
            if form.endswith("/A"):
                declared = (cover.get(r["ACCESSION_NUMBER"], {})
                            .get("AMENDMENTTYPE") or "").strip().upper()
                amendment_type = AMENDMENT_TYPES.get(declared, "unknown")
            filings[r["ACCESSION_NUMBER"]] = {
                "accession": r["ACCESSION_NUMBER"], "form": form,
                "filer_cik": int(r["CIK"]) if r["CIK"] else None,
                "period": period,
                "filed_at": _epoch(_period_iso(r["FILING_DATE"])),
                "amendment_type": amendment_type}

        # Bulk-load pragmas, restored after: WAL + NORMAL sync is
        # crash-safe for a re-runnable ingest (raw ZIP is evidence),
        # and a large page cache keeps the three holdings indexes
        # resident while ~4M rows stream in.
        old_sync = conn.execute("PRAGMA synchronous").fetchone()[0]
        old_cache = conn.execute("PRAGMA cache_size").fetchone()[0]
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA cache_size=-262144")
        scanned = kept = 0
        kept_by_period = Counter()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                for f in filings.values():
                    conn.execute(
                        "INSERT INTO edgar_filings(accession,form,"
                        "filer_cik,issuer_cik,period_of_report,filed_at,"
                        "accepted_at,amendment_of,amendment_type,"
                        "raw_sha256,source_url,retrieved_at,"
                        "parser_version,parse_status,parse_error,"
                        "created_at,updated_at) VALUES (?,?,?,NULL,?,?,"
                        "NULL,NULL,?,?,?,?,?,'parsed',NULL,?,?) "
                        "ON CONFLICT(accession) DO UPDATE SET "
                        "form=excluded.form,"
                        "filer_cik=excluded.filer_cik,"
                        "period_of_report=excluded.period_of_report,"
                        "filed_at=excluded.filed_at,"
                        "amendment_type=excluded.amendment_type,"
                        "raw_sha256=excluded.raw_sha256,"
                        "source_url=excluded.source_url,"
                        "retrieved_at=excluded.retrieved_at,"
                        "parser_version=excluded.parser_version,"
                        "parse_status='parsed',parse_error=NULL,"
                        "updated_at=excluded.updated_at",
                        (f["accession"], f["form"], f["filer_cik"],
                         f["period"], f["filed_at"],
                         f["amendment_type"], sha, url, now,
                         PARSER_VERSION, now, now))
                    conn.execute(
                        "INSERT OR IGNORE INTO edgar_raw_revisions "
                        "VALUES (?,?,?,?,?)",
                        (f["accession"], sha, zip_bytes, url, now))
                # Replace holdings for exactly the accessions in
                # this ZIP; accessions from other windows (late
                # filings) are untouched.
                conn.executemany(
                    "DELETE FROM holdings_13f WHERE accession=?",
                    [(a,) for a in filings])
                chunk = []
                for r in _tsv(zf, "INFOTABLE.tsv"):
                    scanned += 1
                    filing = filings.get(r["ACCESSION_NUMBER"])
                    if filing is None:
                        continue
                    cusip = (r["CUSIP"] or "").strip().upper() or None
                    if scope is not None and cusip not in scope:
                        continue
                    chunk.append((
                        r["ACCESSION_NUMBER"], filing["filer_cik"],
                        filing["period"], cusip,
                        (r.get("FIGI") or "").strip() or None,
                        r["NAMEOFISSUER"], r["TITLEOFCLASS"],
                        _num(r["VALUE"]), _num(r["SSHPRNAMT"]),
                        (r["SSHPRNAMTTYPE"] or "").strip() or None,
                        (r["PUTCALL"] or "").strip() or None,
                        (r["INVESTMENTDISCRETION"] or "").strip() or None,
                        _num(r["VOTING_AUTH_SOLE"]),
                        _num(r["VOTING_AUTH_SHARED"]),
                        _num(r["VOTING_AUTH_NONE"])))
                    kept += 1
                    kept_by_period[filing["period"]] += 1
                    if len(chunk) >= 20000:
                        conn.executemany(
                            "INSERT INTO holdings_13f VALUES "
                            "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", chunk)
                        chunk = []
                if chunk:
                    conn.executemany(
                        "INSERT INTO holdings_13f VALUES "
                        "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", chunk)
                for period in sorted(periods):
                    pf = [f for f in filings.values()
                          if f["period"] == period]
                    if not pf:
                        continue
                    detail = json.dumps({
                        "zip": zip_path.name, "zipSha256": sha,
                        "sourceUrl": url,
                        "cusipScope": (len(scope) if scope is not None
                                       else "all"),
                        "filingsInZipForPeriod": len(pf),
                        "note": ("normalized rows: all CUSIPs "
                                 "(market-wide); raw ZIP archived "
                                 "content-addressed; amendments "
                                 "carry declared type"
                                 if scope is None else
                                 "normalized rows scoped to "
                                 "mapped-universe CUSIPs; raw ZIP "
                                 "archived content-addressed; "
                                 "amendments carry declared type")},
                        ensure_ascii=False)
                    complete = datetime.fromtimestamp(
                        max(f["filed_at"] for f in pf), timezone.utc
                    ).date().isoformat()
                    conn.execute(
                        "INSERT INTO coverage_watermarks VALUES "
                        "(?,?,?,?,?,?) ON CONFLICT(dataset,scope) "
                        "DO UPDATE SET complete_through=MAX("
                        "complete_through,excluded.complete_through),"
                        "status=excluded.status,detail=excluded.detail,"
                        "updated_at=excluded.updated_at",
                        ("sec13f_bulk", period, complete, "ingested",
                         detail, now))
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        finally:
            conn.execute(f"PRAGMA synchronous={int(old_sync)}")
            conn.execute(f"PRAGMA cache_size={int(old_cache)}")

    by_period = {}
    for period in sorted(periods):
        pf = [f for f in filings.values() if f["period"] == period]
        by_period[period] = {
            "filings": len(pf),
            "byForm": dict(Counter(f["form"] for f in pf)),
            "managers": len({f["filer_cik"] for f in pf}),
            "amendmentTypes": dict(Counter(
                f["amendment_type"] for f in pf if f["amendment_type"])),
            "holdingsRows": kept_by_period.get(period, 0)}
    return {"zip": zip_path.name, "zipSha256": sha,
            "zipBytes": zip_bytes, "sourceUrl": url,
            "cusipScope": len(scope) if scope is not None else "all",
            "infotableRowsScanned": scanned,
            "filingsIngested": len(filings),
            "holdingsRowsKept": kept, "byPeriod": by_period}


# ------------------------------------------------------------ H1 aggregate
_QUALIFYING_H = ("(put_call IS NULL OR put_call='') "
                 "AND COALESCE(share_type,'SH')='SH' "
                 "AND COALESCE(shares,0)>0 "
                 "AND cusip IS NOT NULL AND cusip<>''")
# Minus shares>0, so zero-share supplement rows can replace/remove.
_QUALIFYING_H_ANY = ("(put_call IS NULL OR put_call='') "
                     "AND COALESCE(share_type,'SH')='SH' "
                     "AND cusip IS NOT NULL AND cusip<>''")


def _agg_side(conn, accessions, period, panel):
    """{cusip: (manager_count, panel_count, rows, figi)} for one
    period over its effective accessions.

    Streamed in Python over the covering panel index: the SQL
    COUNT(DISTINCT ...)+GROUP BY version measured 659s on the
    market-wide table (2026-12-21), while distinct (cusip, manager)
    sets are ~3.3M pairs. Figi is kept only when every qualifying
    row agrees on it (else None, never guessed).

    Amendment semantics match EdgarArchive._effective_13f
    (canonical): managers with >1 effective accession resolve per
    (cusip, discretion, title) key -- later accession replaces,
    split rows within one accession sum, zero-share supplement
    removes the holder. Single-accession managers stream as
    before.
    """
    agg = {}

    def add(cusip, manager, figi, rows=1):
        entry = agg.get(cusip)
        if entry is None:
            entry = agg[cusip] = [set(), 0, figi or None]
        entry[0].add(manager)
        entry[1] += rows
        if figi:
            if entry[2] is None:
                entry[2] = figi
            elif entry[2] != figi:
                entry[2] = False  # disagreement: never guess

    rank = {acc: (i, len(accs) > 1)
            for accs in accessions.values()
            for i, acc in enumerate(accs)}
    deferred = {}
    accs = list(rank)
    for i in range(0, len(accs), 5000):
        chunk = accs[i:i + 5000]
        marks = ",".join("?" * len(chunk))
        for acc, cusip, manager, figi, shares, discretion, title \
                in conn.execute(
                    "SELECT accession,cusip,manager_cik,figi,shares,"
                    "discretion,title_of_class FROM holdings_13f "
                    f"WHERE accession IN ({marks}) "
                    f"AND period_of_report=? AND {_QUALIFYING_H_ANY}",
                    [*chunk, period]):
            r, multi = rank.get(acc, (0, False))
            if multi:
                key = (manager, cusip, discretion, title)
                prev = deferred.get(key)
                if prev is None or r > prev[0]:
                    deferred[key] = [r, float(shares or 0), figi]
                elif r == prev[0]:
                    prev[1] += float(shares or 0)
                    if figi and prev[2] and figi != prev[2]:
                        prev[2] = False
                    elif figi:
                        prev[2] = figi
            elif (shares or 0) > 0:
                add(cusip, manager, figi)
    for (manager, cusip, _d, _t), (_r, shares, figi) in \
            deferred.items():
        if shares > 0:
            add(cusip, manager, figi or None)
    return {cusip: (len(managers), len(managers & panel), rows,
                    figi or None)
            for cusip, (managers, rows, figi) in agg.items()}

def aggregate_cusips(conn, clock, period=None, prior_period=None,
                     cutoff=None):
    """H1: per-CUSIP 13F aggregate for the whole market.

    Effective filings (amendment semantics via EdgarArchive) for
    ``period`` and ``prior_period`` as knowable at ``cutoff``;
    defaults: latest two report periods, cutoff = latest filed_at
    among them (deterministic, so re-running replaces the same
    aggregate instead of accumulating). Long SH, no options,
    shares>0 -- identical scope to the pinned feature, so the
    518-name publish and this market table agree by construction.
    Prior-only CUSIPs are kept with manager_count=0 (a real exit,
    not missing data). Returns a summary dict.
    """
    archive = EdgarArchive(conn, clock)
    cutoff_epoch = clock() if cutoff is None else _epoch(cutoff)
    periods = [r[0] for r in conn.execute(
        "SELECT DISTINCT period_of_report FROM edgar_filings "
        "WHERE form LIKE '13F%' AND parse_status='parsed' "
        "AND filed_at<=? AND period_of_report IS NOT NULL "
        "ORDER BY period_of_report DESC", (cutoff_epoch,))]
    if period is None:
        if not periods:
            raise ValueError("no parsed 13F filings to aggregate")
        period = periods[0]
    period = _period_iso(period)
    if prior_period is None:
        older = [p for p in periods if p < period]
        prior_period = older[0] if older else None
    if prior_period:
        prior_period = _period_iso(prior_period)
    if cutoff is None:
        row = conn.execute(
            "SELECT MAX(filed_at) FROM edgar_filings "
            "WHERE form LIKE '13F%' AND parse_status='parsed' "
            "AND period_of_report IN (?,?)",
            (period, prior_period or "")).fetchone()
        if row and row[0]:
            cutoff_epoch = row[0]

    sides = {}
    for label, per in (("current", period), ("prior", prior_period)):
        if per is None:
            sides[label] = None
            continue
        effective, quarantined, notices = \
            archive.effective_accessions(per, cutoff_epoch)
        sides[label] = {"period": per, "effective": effective,
                        "quarantined": quarantined, "notices": notices}
    cur, pri = sides["current"], sides["prior"]
    panel = (set(cur["effective"]) & set(pri["effective"])
             if pri else set())

    cur_agg = _agg_side(conn, cur["effective"], period, panel)
    pri_agg = (_agg_side(conn, pri["effective"], prior_period, panel)
               if pri else {})

    now = clock()
    rows = []
    for cusip in sorted(set(cur_agg) | set(pri_agg)):
        c = cur_agg.get(cusip)
        p = pri_agg.get(cusip)
        rows.append((
            period, prior_period or "", cutoff_epoch, cusip,
            (c[3] if c else None) or (p[3] if p else None),
            c[0] if c else 0,
            p[0] if p else (0 if pri else None),
            c[1] if c else (0 if pri else None),
            p[1] if p else (0 if pri else None),
            ((c[1] if c else 0) - (p[1] if p else 0)) if pri else None,
            len(cur["effective"]),
            len(pri["effective"]) if pri else None,
            len(panel) if pri else None,
            len(cur["quarantined"]),
            len(pri["quarantined"]) if pri else None,
            c[2] if c else 0,
            p[2] if p else (0 if pri else None),
            now))
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "DELETE FROM holdings_13f_cusip_agg WHERE "
            "period_of_report=? AND prior_period_of_report=? "
            "AND cutoff_at=?",
            (period, prior_period or "", cutoff_epoch))
        conn.executemany(
            "INSERT INTO holdings_13f_cusip_agg VALUES "
            "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    top = sorted(rows, key=lambda r: -r[5])[:5]
    return {
        "periodOfReport": period,
        "priorPeriodOfReport": prior_period,
        "cutoffAt": datetime.fromtimestamp(
            cutoff_epoch, timezone.utc).isoformat(),
        "cusips": len(rows),
        "cusipsCurrent": len(cur_agg),
        "cusipsPriorOnly": len(set(pri_agg) - set(cur_agg)),
        "managersReported": len(cur["effective"]),
        "priorManagersReported": len(pri["effective"]) if pri else None,
        "comparablePanelManagers": len(panel) if pri else None,
        "managersQuarantined": len(cur["quarantined"]),
        "priorManagersQuarantined": (len(pri["quarantined"])
                                      if pri else None),
        "qualifyingRows": sum(r[15] for r in rows),
        "priorQualifyingRows": (sum(r[16] or 0 for r in rows)
                                 if pri else None),
        "scope": "long SH, no options, shares>0; manager count "
                 "primary; descriptive only, no CAN SLIM I pass",
        "topByManagerCount": [
            {"cusip": r[3], "managerCount": r[5],
             "panelDelta": r[9]} for r in top]}


def cusip_aggregate(conn, cusip, period=None):
    """Latest stored aggregate row for one CUSIP, or None."""
    sql = ("SELECT * FROM holdings_13f_cusip_agg WHERE cusip=?")
    args = [cusip.upper()]
    if period:
        sql += " AND period_of_report=?"
        args.append(_period_iso(period))
    sql += " ORDER BY period_of_report DESC, cutoff_at DESC LIMIT 1"
    row = conn.execute(sql, args).fetchone()
    return dict(row) if row else None
