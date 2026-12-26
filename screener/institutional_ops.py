"""Institutional holdings operations: Sol H2, H3 and H5.

H2 -- reconciliation + backfill planning. The ledger is reconciled
against an expected accession inventory (SEC bulk ZIP SUBMISSION
table or an index extract); missing accessions become durable
backfill jobs, never silent gaps. An eight-quarter backfill plan
names the official bulk filing-date window for each report period
so an operator/scheduler ingests quarters in order. Replay is the
existing idempotent ``sec13f-ingest`` -- re-running a window never
duplicates filings or holdings.

H3 -- denominators + comparisons. Four separate denominators
(inventory reconciliation, effective-chain resolution, filing
progress vs the prior reference cohort, mapping/output) so a
coverage claim never mixes them. QoQ comparison categories come
from the comparable-panel manager delta only; share sums stay
unused (outlier-polluted, measured 2026-12-19).

H5 -- drills. Non-destructive failure/load proofs: DB integrity,
release-pointer hash verification, raw-archive hash sample,
scheduler-only Yahoo (100 reads admit nothing, 429 cooldown makes
zero further calls), atomic-publish failure leaving the pointer
untouched, and concurrent reads admitting no jobs. Drills run on
throwaway DBs except read-only checks on the live connection.

Descriptive only throughout: CAN SLIM I stays unknown/non-blocking.
"""
import calendar
import json
import tempfile
import threading
import zipfile
from datetime import date, timedelta
from pathlib import Path

from .edgar_archive import EdgarArchive, RawArchive, _epoch
from .sec13f_bulk import BULK_URL, _period_iso, _tsv
from .storage.jobs import JobStore

BACKFILL_KIND = "sec13f_backfill"


# ------------------------------------------------------------------ H2
def quarter_periods(latest, count=8):
    """[latest, ..., 7 quarters earlier] as ISO quarter-end dates."""
    latest = date.fromisoformat(_period_iso(str(latest)))
    if latest.month not in (3, 6, 9, 12):
        raise ValueError(f"not a quarter-end period: {latest}")
    out, year, month = [], latest.year, latest.month
    for _ in range(count):
        out.append(date(year, month,
                        calendar.monthrange(year, month)[1]).isoformat())
        month -= 3
        if month <= 0:
            month += 12
            year -= 1
    return out


def bulk_window(period):
    """Official SEC bulk filing-date window for a report period.

    Q2 (30 Jun) reports land in the Jun-Aug window, Q3 in Sep-Nov,
    Q4 in Dec-Feb (crosses the year), Q1 in Mar-May.
    """
    period = date.fromisoformat(_period_iso(str(period)))
    start = date(period.year, period.month, 1)
    end_month = period.month + 2
    end_year = period.year + (end_month - 1) // 12
    end_month = (end_month - 1) % 12 + 1
    end = date(end_year, end_month,
               calendar.monthrange(end_year, end_month)[1])
    fmt = lambda d: d.strftime("%d%b%Y").lower()
    name = f"{fmt(start)}-{fmt(end)}_form13f.zip"
    return {"period": period.isoformat(),
            "windowStart": start.isoformat(),
            "windowEnd": end.isoformat(),
            "file": name, "url": BULK_URL + name}


def backfill_plan(conn, latest_period=None, quarters=8):
    """Eight-quarter plan: what is ingested, what is still missing.

    Status is honest about evidence: a period with a bulk-ingest
    watermark is 'ingested' (reconciliation still decides
    completeness), filings without a watermark are 'partial', and
    no filings is 'missing'. Nothing is downloaded here.
    """
    if latest_period is None:
        row = conn.execute(
            "SELECT MAX(period_of_report) FROM edgar_filings "
            "WHERE form LIKE '13F%'").fetchone()
        if not row or not row[0]:
            raise ValueError("no 13F filings; pass latest_period")
        latest_period = row[0]
    plan = []
    for period in quarter_periods(latest_period, quarters):
        filings, managers = conn.execute(
            "SELECT COUNT(*), COUNT(DISTINCT filer_cik) "
            "FROM edgar_filings WHERE form LIKE '13F%' "
            "AND period_of_report=?", (period,)).fetchone()
        wm = conn.execute(
            "SELECT status, complete_through FROM coverage_watermarks "
            "WHERE dataset='sec13f_bulk' AND scope=?",
            (period,)).fetchone()
        recon = conn.execute(
            "SELECT status FROM reconciliation_reports "
            "WHERE period_of_report=? ORDER BY id DESC LIMIT 1",
            (period,)).fetchone() if _has_table(
                conn, "reconciliation_reports") else None
        status = ("ingested" if wm else
                  "partial" if filings else "missing")
        plan.append({**bulk_window(period), "status": status,
                     "filings": filings, "managers": managers,
                     "watermarkThrough": wm[1] if wm else None,
                     "reconciliation": recon[0] if recon else None,
                     "action": None if status == "ingested" else
                     "sec13f-ingest <zip> --period " + period +
                     " --all-cusips"})
    return {"latestPeriod": _period_iso(str(latest_period)),
            "quarters": quarters, "plan": plan,
            "missing": [p["period"] for p in plan
                        if p["status"] == "missing"],
            "partial": [p["period"] for p in plan
                        if p["status"] == "partial"]}


def _has_table(conn, name):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone() is not None


def expected_accessions_from_zip(zip_path, period):
    """Accession inventory for one period from a bulk ZIP."""
    period = _period_iso(str(period))
    with zipfile.ZipFile(zip_path) as zf:
        return {r["ACCESSION_NUMBER"] for r in _tsv(zf, "SUBMISSION.tsv")
                if _period_iso(r["PERIODOFREPORT"]) == period
                and r["SUBMISSIONTYPE"].strip().startswith("13F")}


def reconcile(conn, clock, period, expected_accessions,
              source="index", enqueue_backfill=True):
    """Ledger vs expected inventory for one report period (H2).

    Missing accessions enqueue durable backfill jobs (single-flight
    per accession); extra ledger rows are reported, never deleted.
    The reconciliation watermark is 'complete' only with zero
    missing -- a degraded quarter never masquerades as complete.
    """
    period = _period_iso(str(period))
    expected = {str(a) for a in expected_accessions}
    actual_rows = conn.execute(
        "SELECT accession, parse_status FROM edgar_filings "
        "WHERE form LIKE '13F%' AND period_of_report=?",
        (period,)).fetchall()
    actual = {r[0] for r in actual_rows}
    quarantined = sum(1 for r in actual_rows
                      if r[1] == "quarantined")
    missing = sorted(expected - actual)
    extra = sorted(actual - expected)
    status = "complete" if not missing else "degraded"
    enqueued = 0
    if enqueue_backfill and missing:
        jobs = JobStore(conn, clock)
        for accession in missing:
            _, created = jobs.enqueue(
                f"{BACKFILL_KIND}:{accession}", BACKFILL_KIND,
                {"accession": accession, "period": period,
                 "source": source}, priority=50)
            enqueued += bool(created)
    detail = {"usableRatio": (len(expected & actual) / len(expected)
                              if expected else None),
              "backfillJobsEnqueued": enqueued}
    conn.execute(
        "INSERT INTO reconciliation_reports(created_at,"
        "period_of_report,source,expected,actual,missing_json,"
        "extra_json,quarantined,status,detail_json) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (clock(), period, source, len(expected), len(actual),
         json.dumps(missing), json.dumps(extra), quarantined, status,
         json.dumps(detail)))
    conn.execute(
        "INSERT INTO coverage_watermarks VALUES (?,?,?,?,?,?) "
        "ON CONFLICT(dataset,scope) DO UPDATE SET "
        "complete_through=excluded.complete_through,"
        "status=excluded.status,detail=excluded.detail,"
        "updated_at=excluded.updated_at",
        ("sec13f_reconciliation", period,
         date.fromtimestamp(clock()).isoformat()
         if status == "complete" else None,
         status, json.dumps({"source": source, **detail}), clock()))
    return {"period": period, "source": source, "status": status,
            "expected": len(expected), "actual": len(actual),
            "missing": missing, "extra": extra,
            "quarantined": quarantined, **detail}


# ------------------------------------------------------------------ H3
def classify_comparison(panel_delta, panel_prior, panel_current):
    """QoQ category from comparable-panel manager counts only."""
    if panel_delta is None:
        return "not_comparable"
    if not panel_prior and panel_current:
        return "new"
    if panel_prior and not panel_current:
        return "exited"
    if panel_delta > 0:
        return "broadening"
    if panel_delta < 0:
        return "narrowing"
    return "unchanged"


def denominators(conn, clock, period=None, prior_period=None,
                 cutoff=None):
    """Four denominators + comparison summary (H3).

    Inventory uses the latest reconciliation report when one
    exists (else expected is honestly None). Effective-chain and
    filing-progress come from the ledger at the cutoff; mapping/
    output from the security registry + per-CUSIP aggregate.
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
            raise ValueError("no parsed 13F filings")
        period = periods[0]
    period = _period_iso(str(period))
    if prior_period is None:
        older = [p for p in periods if p < period]
        prior_period = older[0] if older else None
    elif prior_period:
        prior_period = _period_iso(str(prior_period))

    recon = conn.execute(
        "SELECT expected, actual, status FROM reconciliation_reports "
        "WHERE period_of_report=? ORDER BY id DESC LIMIT 1",
        (period,)).fetchone() if _has_table(
            conn, "reconciliation_reports") else None
    ledger = conn.execute(
        "SELECT COUNT(*) FROM edgar_filings WHERE form LIKE '13F%' "
        "AND period_of_report=? AND filed_at<=?",
        (period, cutoff_epoch)).fetchone()[0]
    inventory = {
        "expectedAccessions": recon[0] if recon else None,
        "ledgerAccessions": ledger,
        "ratio": (ledger / recon[0] if recon and recon[0] else None),
        "reconciliationStatus": recon[2] if recon else None}

    effective, quarantined, notices = archive.effective_accessions(
        period, cutoff_epoch)
    denom = len(effective) + len(quarantined)
    chains = {"effectiveManagers": len(effective),
              "quarantinedManagers": len(quarantined),
              "noticeManagers": len(set(notices)),
              "usableRatio": len(effective) / denom if denom else None}

    progress = {"managersReported": len(effective),
                "priorManagersReported": None,
                "comparablePanelManagers": None, "ratio": None}
    if prior_period:
        prior_eff, _, _ = archive.effective_accessions(
            prior_period, cutoff_epoch)
        panel = set(effective) & set(prior_eff)
        progress.update(
            priorManagersReported=len(prior_eff),
            comparablePanelManagers=len(panel),
            ratio=len(panel) / len(prior_eff) if prior_eff else None)

    securities = conn.execute(
        "SELECT COUNT(*) FROM securities").fetchone()[0]
    mapped = conn.execute(
        "SELECT COUNT(DISTINCT security_id) FROM security_identifiers "
        "WHERE id_type='cusip' AND valid_to IS NULL").fetchone()[0]
    agg = conn.execute(
        "SELECT COUNT(*) FROM holdings_13f_cusip_agg "
        "WHERE period_of_report=?", (period,)).fetchone()[0] \
        if _has_table(conn, "holdings_13f_cusip_agg") else 0
    mapping = {"securities": securities, "withActiveCusip": mapped,
               "ratio": mapped / securities if securities else None,
               "aggregateCusips": agg}

    comparisons = {}
    if _has_table(conn, "holdings_13f_cusip_agg"):
        for delta, prior_c, current_c in conn.execute(
                "SELECT panel_delta, panel_prior_manager_count,"
                "panel_manager_count FROM holdings_13f_cusip_agg "
                "WHERE period_of_report=? AND prior_period_of_report=?",
                (period, prior_period or "")):
            cat = classify_comparison(delta, prior_c, current_c)
            comparisons[cat] = comparisons.get(cat, 0) + 1
    return {"period": period, "priorPeriod": prior_period,
            "cutoff": cutoff_epoch,
            "denominators": {"inventory": inventory,
                             "effectiveChains": chains,
                             "filingProgress": progress,
                             "mappingOutput": mapping},
            "comparisons": comparisons,
            "canSlimI": "unknown_non_blocking"}


# ------------------------------------------------------------------ H5
def _check(name, fn):
    try:
        detail = fn()
        return {"name": name, "status": "pass", "detail": detail}
    except Exception as e:  # drill failure is a result, not a crash
        return {"name": name, "status": "fail",
                "detail": f"{type(e).__name__}: {e}"}


def run_drills(conn, clock, raw_dir=None):
    """H5 recovery/load/failure drills; records a drill report."""
    from .providers.yahoo_holders import (
        HoldersService, RateLimited)
    from .storage import ReleaseStore, connect
    from .storage.clock import FakeClock

    def integrity():
        row = conn.execute("PRAGMA quick_check").fetchone()
        assert row and row[0] == "ok", row
        return "quick_check ok"

    def release_pointer():
        store = ReleaseStore(conn, clock)
        current = store.current_id()
        if current is None:
            return "no release published (nothing to verify)"
        store.get(current)  # hash-verified read
        return f"current release {current} hash verified"

    def raw_sample():
        rows = conn.execute(
            "SELECT DISTINCT sha256, byte_len FROM edgar_raw_revisions "
            "ORDER BY byte_len ASC LIMIT 10").fetchall()
        archive = RawArchive(raw_dir)
        verified = sum(1 for sha, _ in rows if archive.verify(sha))
        assert verified == len(rows), (verified, len(rows))
        return f"{verified}/{len(rows)} smallest raw objects verified"

    def yahoo_scheduler_only():
        fake = FakeClock()
        scratch = connect(":memory:")
        calls = []

        class Transport:
            def fetch_holders(self, symbol):
                calls.append(symbol)
                raise RateLimited(retry_after=60)

        svc = HoldersService(scratch, fake, Transport())
        for _ in range(100):
            assert svc.read("AAPL")["status"] == "unavailable"
        assert svc.jobs.active_count() == 0, "read admitted a job"
        svc.schedule(["AAPL"], cycle_days=0, allow_routine=True)
        assert svc.run_once()["status"] == "rate_limited"
        svc.schedule(["MSFT"], cycle_days=0, allow_routine=True)
        assert svc.run_once()["status"] == "gate_blocked"
        assert calls == ["AAPL"], calls  # zero calls in cooldown
        scratch.close()
        return "100 reads admitted 0 jobs; cooldown made 0 calls"

    def atomic_publish_failure():
        fake = FakeClock()
        scratch = connect(":memory:")
        with tempfile.TemporaryDirectory() as tmp:
            store = ReleaseStore(scratch, fake, root=Path(tmp))
            payload = {"asOf": "2026-12-17", "results": [
                {"symbol": "AAPL", "securityId": "SEC000001",
                 "close": 100.0}]}
            manifest = store.publish(payload, expected_count=1)
            try:
                store.publish({"asOf": "2026-12-18", "results": []},
                              expected_count=1)
                raise AssertionError("invalid publish succeeded")
            except Exception:
                pass
            assert store.current_id() == manifest["releaseId"]
        scratch.close()
        return "failed publish left pointer on last-good release"

    def concurrent_reads():
        fake = FakeClock()
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "drill.db")
            connect(path).close()
            errors = []

            def reader():
                try:
                    c = connect(path)
                    svc = HoldersService(c, fake, transport=object())
                    for _ in range(20):
                        svc.read("AAPL")
                    c.close()
                except Exception as e:
                    errors.append(str(e))

            threads = [threading.Thread(target=reader)
                       for _ in range(25)]
            [t.start() for t in threads]
            [t.join() for t in threads]
            assert not errors, errors
            c = connect(path)
            admitted = JobStore(c, fake).active_count()
            c.close()
            assert admitted == 0, admitted
        return "25 readers x20 reads admitted 0 jobs"

    checks = [_check("db_integrity", integrity),
              _check("release_pointer", release_pointer),
              _check("raw_archive_sample", raw_sample),
              _check("yahoo_scheduler_only_429", yahoo_scheduler_only),
              _check("atomic_publish_failure", atomic_publish_failure),
              _check("concurrent_reads_no_admission",
                     concurrent_reads)]
    status = "pass" if all(c["status"] == "pass" for c in checks) \
        else "fail"
    report = {"status": status, "checks": checks}
    if _has_table(conn, "drill_reports"):
        conn.execute(
            "INSERT INTO drill_reports(created_at,status,detail_json) "
            "VALUES (?,?,?)",
            (clock(), status, json.dumps(report)))
    return report
