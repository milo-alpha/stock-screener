"""Ownership profile Phase 0-2 + mandate proxy (2026-12-22 consensus).

Separate, dated evidence blocks -- never one composite score, and
never a gate: CAN SLIM I v1 (``i.public_13f_broadening.v1``,
enforced) is byte-for-byte unchanged by this module; nothing here
feeds it, ranks stocks, or breaks ties.

Blocks (all display-only diagnostics, unknown != 0/fail):
- Phase 0 concentration: holder count, top-1/5/10 share of
  *reported* common-long shares, HHI, effective holders, top-10
  holders by name (manager dimension extracted from the archived
  bulk ZIP COVERPAGE.tsv -- the DB previously stored CIK only).
- Phase 1 QoQ changes on the comparable panel (managers effective
  in both quarters): new / adding / trimming / exiting / unchanged
  with a 5% deadband, share magnitudes, and a conflict flag when
  both sides are material (>=35% of active changers each, >=10
  changers) -- conflicting evidence is surfaced, never averaged
  away. Position changes are reported-holding changes, not trades.
- Phase 2 XBRL denominator: shares outstanding (us-gaap
  CommonStockSharesOutstanding, then dei
  EntityCommonStockSharesOutstanding), exact period-end first,
  else preceding <=7 days labelled approximate; no later
  cover-page/EPS-share fallback. Institutional % = reported 13F
  shares / denominator, >100% flagged, never clamped. Issuers
  with several listed classes in the universe get unknown (the
  XBRL total is not class-specific; guessing a split would
  fabricate a denominator).
- Mandate proxy: known_passive / known_active / known_mixed /
  mandate_unknown, sourced ONLY from N-PORT mandate evidence
  (coverage >= 0.80 of the manager's 13F book, evidence period
  end within 180 days before the 13F period, filed <= cutoff;
  passive AUM share >= 0.90 / <= 0.10 / between). No evidence =
  mandate_unknown, never guessed. A broad reported book
  (>1,500 distinct CUSIPs) is a factual badge only -- it is
  NEVER labelled passive (broad quants and mixed complexes file
  broad books too). Double-count guard: N-PORT is mandate
  metadata only; every share sum here is 13F holdings only, and
  passive+mixed+active+unknown shares must reconcile to the
  reported total. Institutional (13F) and mutual-fund (N-PORT)
  lenses overlap and are non-additive.

Materialization is offline (``ownership-materialize``); reads
serve only the pinned run and never scan ``holdings_13f``.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import time
import urllib.error
import zipfile
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

from .edgar_archive import DEFAULT_RAW_DIR, EdgarArchive, _epoch
from .sec13f_bulk import _period_iso

VERSION = "ownership_profile.v1"
DEADBAND = 0.05
CONFLICT_MIN_ACTIVE = 10
CONFLICT_MIN_SIDE_SHARE = 0.35
BROAD_BOOK_CUSIPS = 1500          # strictly greater earns the badge
NARROW_BOOK_CUSIPS = 250
NPORT_MIN_COVERAGE = 0.80
NPORT_MAX_STALENESS_DAYS = 180
PASSIVE_AUM_SHARE = 0.90
ACTIVE_AUM_SHARE = 0.10
DENOM_MAX_PRECEDING_DAYS = 7
SHARES_CONCEPTS = (("us-gaap", "CommonStockSharesOutstanding"),
                   ("dei", "EntityCommonStockSharesOutstanding"))
MANDATE_STATES = ("known_passive", "known_active", "known_mixed",
                  "mandate_unknown")
_QUALIFYING = ("(put_call IS NULL OR put_call='') "
               "AND COALESCE(share_type,'SH')='SH' "
               "AND COALESCE(shares,0)>0 "
               "AND cusip IS NOT NULL AND cusip<>''")


def _iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def _d(s):
    return date.fromisoformat(str(s)[:10])


# ------------------------------------------------------------- mandate
def classify_mandate(evidence, period_of_report, cutoff_epoch):
    """Mandate context for one manager from N-PORT evidence only.

    ``evidence``: dict with passive_aum_share, coverage_ratio,
    nport_period_end, nport_filed_date (ISO dates) or None.
    Fail-closed: missing/stale/low-coverage evidence is
    mandate_unknown with the reason, never a guessed label.
    """
    base = {"mandateContext": "mandate_unknown",
            "mandateSource": None, "passiveAumShare": None,
            "coverageRatio": None, "nportPeriodEnd": None,
            "nportFiledDate": None}
    if not evidence:
        return {**base, "reason": "no_nport_mandate_evidence"}
    out = {**base,
           "mandateSource": evidence.get("mandate_source") or "nport",
           "passiveAumShare": evidence.get("passive_aum_share"),
           "coverageRatio": evidence.get("coverage_ratio"),
           "nportPeriodEnd": evidence.get("nport_period_end"),
           "nportFiledDate": evidence.get("nport_filed_date")}
    share = evidence.get("passive_aum_share")
    coverage = evidence.get("coverage_ratio")
    if share is None or not (0.0 <= float(share) <= 1.0):
        return {**out, "reason": "passive_aum_share_missing_or_invalid"}
    if coverage is None or float(coverage) < NPORT_MIN_COVERAGE:
        return {**out, "reason": "nport_coverage_below_0.80"}
    period_end = evidence.get("nport_period_end")
    filed = evidence.get("nport_filed_date")
    if not period_end or not filed:
        return {**out, "reason": "nport_dates_missing"}
    if _epoch(filed) > cutoff_epoch:
        return {**out, "reason": "nport_evidence_not_knowable_at_cutoff"}
    age = (_d(period_of_report) - _d(period_end)).days
    if age < 0:
        return {**out, "reason": "nport_period_after_13f_period"}
    if age > NPORT_MAX_STALENESS_DAYS:
        return {**out, "reason": "nport_evidence_stale_over_180d"}
    share = float(share)
    state = ("known_passive" if share >= PASSIVE_AUM_SHARE else
             "known_active" if share <= ACTIVE_AUM_SHARE else
             "known_mixed")
    return {**out, "mandateContext": state, "reason": None,
            "evidenceAgeDays": age}


def ingest_nport_evidence(conn, clock, records):
    """Store N-PORT mandate evidence rows (metadata only).

    Each record: manager_cik, passive_aum_share, coverage_ratio,
    nport_period_end, nport_filed_date, optional covered_aum /
    total_13f_sh_value / mandate_source. Holdings are never taken
    from N-PORT here (double-count guard); this table only ever
    labels the mandate behind 13F-reported shares.
    """
    now, stored = clock(), 0
    conn.execute("BEGIN IMMEDIATE")
    try:
        for r in records:
            conn.execute(
                "INSERT INTO own_nport_mandate_evidence VALUES "
                "(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(manager_cik,"
                "nport_period_end,mandate_source) DO UPDATE SET "
                "nport_filed_date=excluded.nport_filed_date,"
                "passive_aum_share=excluded.passive_aum_share,"
                "coverage_ratio=excluded.coverage_ratio,"
                "covered_aum=excluded.covered_aum,"
                "total_13f_sh_value=excluded.total_13f_sh_value,"
                "evidence_json=excluded.evidence_json,"
                "updated_at=excluded.updated_at",
                (int(r["manager_cik"]), r["nport_period_end"],
                 r.get("mandate_source") or "nport",
                 r["nport_filed_date"],
                 r.get("passive_aum_share"), r.get("coverage_ratio"),
                 r.get("covered_aum"), r.get("total_13f_sh_value"),
                 json.dumps(r, ensure_ascii=False, default=str), now))
            stored += 1
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return {"status": "ok", "stored": stored,
            "note": "mandate metadata only; no N-PORT holdings summed"}


# ------------------------------------------------------- manager dimension
def _zip_paths(raw_dir):
    root = Path(raw_dir) if raw_dir else DEFAULT_RAW_DIR
    return sorted(p for p in root.glob("*/*") if p.is_file())


def extract_manager_dimension(conn, clock, zip_paths=None,
                              periods=None, raw_dir=None):
    """Manager CIK -> name per report period, from bulk ZIPs.

    Joins SUBMISSION.tsv (accession -> CIK, period, filing date)
    with COVERPAGE.tsv (accession -> FILINGMANAGER_NAME) inside
    the archived SEC bulk ZIPs. Latest filing date wins per
    (manager, period). Periods default to the parsed 13F periods
    already in the ledger, keeping the dimension small (a few MB)
    even though the ZIP windows carry older periods.
    """
    if periods is None:
        periods = [r[0] for r in conn.execute(
            "SELECT DISTINCT period_of_report FROM edgar_filings "
            "WHERE form LIKE '13F%' AND parse_status='parsed' "
            "AND period_of_report IS NOT NULL")]
    periods = {_period_iso(p) for p in periods}
    paths = [Path(p) for p in zip_paths] if zip_paths else \
        _zip_paths(raw_dir)
    best = {}          # (cik, period) -> (filed_at, name, sha)
    zips_read = []
    for path in paths:
        try:
            zf = zipfile.ZipFile(path)
        except (zipfile.BadZipFile, OSError):
            continue
        names = set(zf.namelist())
        if not {"COVERPAGE.tsv", "SUBMISSION.tsv"} <= names:
            continue
        sha = path.name if len(path.name) == 64 else None
        subs = {}
        with zf.open("SUBMISSION.tsv") as f:
            for r in csv.DictReader(
                    io.TextIOWrapper(f, encoding="utf-8",
                                     errors="replace"),
                    delimiter="\t"):
                period = _period_iso(r.get("PERIODOFREPORT"))
                if period not in periods or not r.get("CIK"):
                    continue
                subs[r["ACCESSION_NUMBER"]] = (
                    int(r["CIK"]), period,
                    _epoch(_period_iso(r.get("FILING_DATE"))) or 0)
        with zf.open("COVERPAGE.tsv") as f:
            for r in csv.DictReader(
                    io.TextIOWrapper(f, encoding="utf-8",
                                     errors="replace"),
                    delimiter="\t"):
                sub = subs.get(r.get("ACCESSION_NUMBER"))
                name = (r.get("FILINGMANAGER_NAME") or "").strip()
                if not sub or not name:
                    continue
                key = (sub[0], sub[1])
                if key not in best or sub[2] >= best[key][0]:
                    best[key] = (sub[2], name, sha)
        zips_read.append(str(path))
    now = clock()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.executemany(
            "INSERT INTO manager_dimension VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(manager_cik,period_of_report) DO UPDATE SET "
            "name=excluded.name,source=excluded.source,"
            "zip_sha256=excluded.zip_sha256,"
            "updated_at=excluded.updated_at",
            [(cik, period, name, "sec13f_bulk_coverpage", sha, now)
             for (cik, period), (_filed, name, sha)
             in sorted(best.items())])
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return {"status": "ok", "managers": len({c for c, _ in best}),
            "rows": len(best), "periods": sorted(periods),
            "zipsRead": zips_read,
            "source": "COVERPAGE.tsv FILINGMANAGER_NAME in archived "
                      "SEC 13F bulk ZIPs"}


def _manager_names(conn, period):
    """{cik: name} for a period, falling back to the latest other
    period's name (labelled by the caller via dimensionPeriod)."""
    names, dim_period = {}, {}
    for cik, per, name in conn.execute(
            "SELECT manager_cik,period_of_report,name "
            "FROM manager_dimension ORDER BY period_of_report"):
        if per == period or cik not in names:
            names[cik], dim_period[cik] = name, per
    return names, dim_period


# ------------------------------------------------------------- denominator
def select_denominator(facts, period_of_report, cutoff_epoch,
                       multi_class=False):
    """Shares-outstanding denominator from XBRL facts.

    facts: dicts with taxonomy/concept/period_end/val/filed_at.
    Exact period-end first (us-gaap before dei), else preceding
    <=7 days labelled approximate. Facts filed after the cutoff
    are invisible (PIT). Conflicting values at the latest filed
    timestamp = unknown. Multi-class issuers = unknown (XBRL
    total is not class-specific).
    """
    base = {"status": "unknown", "sharesOutstanding": None,
            "concept": None, "taxonomy": None, "periodEnd": None,
            "filedAt": None, "accession": None, "form": None,
            "approximate": False, "reason": None}
    if multi_class:
        return {**base,
                "reason": "multi_class_issuer_denominator_not_"
                          "class_specific"}
    usable = [f for f in facts
              if f.get("val") and float(f["val"]) > 0
              and f.get("period_end")
              and float(f.get("filed_at") or 0) <= cutoff_epoch]
    if not usable:
        return {**base, "reason": "no_xbrl_shares_outstanding_facts"}
    period = _d(period_of_report)
    for approximate, lo, hi in ((False, 0, 0),
                                (True, 1, DENOM_MAX_PRECEDING_DAYS)):
        for taxonomy, concept in SHARES_CONCEPTS:
            cands = [f for f in usable
                     if f.get("taxonomy") == taxonomy
                     and f.get("concept") == concept
                     and lo <= (period - _d(f["period_end"])).days <= hi]
            if not cands:
                continue
            latest_end = max(f["period_end"] for f in cands)
            cands = [f for f in cands
                     if f["period_end"] == latest_end]
            latest_filed = max(float(f["filed_at"]) for f in cands)
            latest = [f for f in cands
                      if float(f["filed_at"]) == latest_filed]
            if len({float(f["val"]) for f in latest}) > 1:
                return {**base,
                        "reason": "conflicting_shares_outstanding_facts"}
            f = latest[0]
            return {"status": "known",
                    "sharesOutstanding": float(f["val"]),
                    "concept": concept, "taxonomy": taxonomy,
                    "periodEnd": f["period_end"],
                    "filedAt": datetime.fromtimestamp(
                        float(f["filed_at"]), timezone.utc
                    ).date().isoformat(),
                    "accession": f.get("accession"),
                    "form": f.get("form"),
                    "approximate": approximate, "reason": None}
    nearest = min(usable,
                  key=lambda f: abs((period - _d(f["period_end"])).days))
    return {**base,
            "reason": "no_shares_outstanding_within_7d_before_period",
            "nearestFact": {
                "taxonomy": nearest.get("taxonomy"),
                "concept": nearest.get("concept"),
                "periodEnd": nearest["period_end"],
                "val": float(nearest["val"]),
                "filedAt": datetime.fromtimestamp(
                    float(nearest["filed_at"]), timezone.utc
                ).date().isoformat(),
                "note": "shown for provenance only; not used as "
                        "denominator"}}


def fetch_shares_outstanding(conn, clock, universe, period_of_report,
                             cutoff_epoch, offline=False,
                             sleep_seconds=0.12, fetcher=None,
                             workers=4):
    """Fetch + store XBRL shares-outstanding facts for the universe.

    us-gaap first; dei only when us-gaap has no usable fact for
    the period (halves SEC requests). Cached per CIK/concept under
    data/xbrl_shares/ with the facts TTL; 404 is negative-cached.
    Bounded concurrency (default 4 workers, per-request sleep):
    latency-bound, aggregate rate stays well under SEC fair
    access (10 req/s). DB writes happen once, after fetching.
    """
    from concurrent.futures import ThreadPoolExecutor

    from . import data as D
    cache_dir = D.DATA / "xbrl_shares"
    by_cik = {}
    for row in universe:
        cik = row.get("issuerCik") or row.get("issuer_cik")
        if cik:
            by_cik.setdefault(int(cik), []).append(row.get("symbol"))

    def load(cik, taxonomy, concept):
        path = cache_dir / f"{cik}-{taxonomy}-{concept}.json"

        def produce():
            if fetcher is not None:
                return fetcher(cik, taxonomy, concept)
            url = ("https://data.sec.gov/api/xbrl/companyconcept/"
                   f"CIK{cik:010d}/{taxonomy}/{concept}.json")
            raw = json.loads(D._get(url, D.sec_ua()))
            return {"cik": cik, "taxonomy": taxonomy,
                    "concept": concept,
                    "facts": raw.get("units", {}).get("shares", []),
                    "retrievedAt": datetime.now(
                        timezone.utc).isoformat()}

        was_fresh = D.cache_fresh(path, D.SEC_CACHE_TTL["facts"])
        try:
            payload, _ = D._cache_json(
                path, produce, offline,
                ttl_seconds=D.SEC_CACHE_TTL["facts"])
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
            payload = {"cik": cik, "taxonomy": taxonomy,
                       "concept": concept, "facts": [],
                       "retrievedAt": datetime.now(
                           timezone.utc).isoformat()}
            D._write_json_atomic(path, payload)
        if not was_fresh and not offline and sleep_seconds:
            time.sleep(sleep_seconds)
        facts = (payload or {}).get("facts", [])
        return facts, was_fresh

    def load_issuer(cik):
        got, stats = [], {"fetched": 0, "cached": 0, "missing": 0}
        for taxonomy, concept in SHARES_CONCEPTS:
            facts, was_fresh = load(cik, taxonomy, concept)
            stats["cached" if was_fresh else "fetched"] += 1
            if not facts:
                stats["missing"] += 1
            got.append((taxonomy, concept, facts))
            rows = [{"taxonomy": taxonomy, "concept": concept,
                     "period_end": f.get("end"), "val": f.get("val"),
                     "filed_at": _epoch(f.get("filed")) or 0}
                    for f in facts]
            if select_denominator(rows, period_of_report,
                                  cutoff_epoch)["status"] == "known":
                break       # dei not needed for this issuer
        return cik, got, stats

    capped = max(1, min(int(workers), 4))
    with ThreadPoolExecutor(max_workers=capped) as ex:
        results = list(ex.map(load_issuer, sorted(by_cik)))
    fetched = sum(r[2]["fetched"] for r in results)
    cached = sum(r[2]["cached"] for r in results)
    missing = sum(r[2]["missing"] for r in results)
    facts_stored = 0
    conn.execute("BEGIN IMMEDIATE")
    try:
        for cik, got, _stats in results:
            for taxonomy, concept, facts in got:
                for fact in facts:
                    if fact.get("val") is None or not fact.get("end") \
                            or not fact.get("filed"):
                        continue
                    cur = conn.execute(
                        "INSERT OR IGNORE INTO xbrl_facts VALUES "
                        "(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (cik, taxonomy, concept, "shares", "",
                         fact["end"], float(fact["val"]),
                         fact.get("accn") or "", fact.get("form"),
                         fact.get("fp"), fact.get("fy"),
                         _epoch(fact["filed"]), fact.get("frame")))
                    facts_stored += cur.rowcount
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return {"status": "ok", "issuers": len(by_cik),
            "fetched": fetched, "cached": cached,
            "missingConceptResponses": missing,
            "factsStored": facts_stored,
            "source": "SEC EDGAR XBRL companyconcept "
                      "(us-gaap CommonStockSharesOutstanding, "
                      "dei EntityCommonStockSharesOutstanding)"}


# ------------------------------------------------------------------ blocks
def concentration_block(shares_by_manager, names=None,
                        denominator=None):
    """Phase 0: concentration over reported common-long shares."""
    holders = sorted(((m, float(s)) for m, s in
                      shares_by_manager.items() if s and s > 0),
                     key=lambda kv: (-kv[1], kv[0]))
    total = sum(s for _, s in holders)
    if not holders or total <= 0:
        return {"status": "unknown", "reason": "no_reported_holders",
                "holderCount": 0, "totalReportedShares": None,
                "top1PctReported": None, "top5PctReported": None,
                "top10PctReported": None, "hhi": None,
                "effectiveHolders": None, "topHolders": []}
    names = names or {}
    denom = (denominator or {}).get("sharesOutstanding")

    def pct(n):
        return sum(s for _, s in holders[:n]) / total

    hhi = sum((s / total) ** 2 for _, s in holders)
    return {
        "status": "known", "reason": None,
        "holderCount": len(holders),
        "totalReportedShares": total,
        "top1PctReported": pct(1), "top5PctReported": pct(5),
        "top10PctReported": pct(10), "hhi": hhi,
        "effectiveHolders": 1.0 / hhi if hhi else None,
        "basis": "share of reported 13F common-long shares "
                 "(not shares outstanding)",
        "topHolders": [
            {"managerCik": m, "name": names.get(m), "shares": s,
             "pctReported": s / total,
             "pctOutstanding": (s / denom if denom else None)}
            for m, s in holders[:10]],
    }


def changes_block(current, prior, panel):
    """Phase 1: QoQ cohort flow on the comparable panel.

    current/prior: {manager_cik: shares}. panel: managers
    effective in both quarters. 5% deadband for adding/trimming.
    """
    cur = {m: float(s) for m, s in current.items()
           if m in panel and s and s > 0}
    pri = {m: float(s) for m, s in prior.items()
           if m in panel and s and s > 0}
    counts = Counter()
    shares = {"newShares": 0.0, "addDeltaShares": 0.0,
              "trimDeltaShares": 0.0, "exitShares": 0.0,
              "unchangedShares": 0.0}
    for m in sorted(set(cur) | set(pri)):
        c, p = cur.get(m), pri.get(m)
        if p is None:
            counts["new"] += 1
            shares["newShares"] += c
        elif c is None:
            counts["exit"] += 1
            shares["exitShares"] += p
        elif c > p * (1 + DEADBAND):
            counts["adding"] += 1
            shares["addDeltaShares"] += c - p
        elif c < p * (1 - DEADBAND):
            counts["trimming"] += 1
            shares["trimDeltaShares"] += c - p
        else:
            counts["unchanged"] += 1
            shares["unchangedShares"] += c
    up = counts["new"] + counts["adding"]
    down = counts["trimming"] + counts["exit"]
    active = up + down
    conflict = bool(active >= CONFLICT_MIN_ACTIVE and
                    min(up, down) / active >= CONFLICT_MIN_SIDE_SHARE)
    return {
        "status": "known", "basis": "comparable panel managers "
        "effective in both quarters; reported-holding changes, "
        "not trades", "deadbandPct": DEADBAND * 100,
        "panelManagers": len(panel),
        "panelHoldersCurrent": len(cur),
        "panelHoldersPrior": len(pri),
        "new": counts["new"], "adding": counts["adding"],
        "trimming": counts["trimming"], "exit": counts["exit"],
        "unchanged": counts["unchanged"],
        **shares,
        "netDeltaShares": (shares["newShares"]
                           + shares["addDeltaShares"]
                           + shares["trimDeltaShares"]
                           - shares["exitShares"]),
        "conflictFlag": conflict,
        "conflictEvidence": {
            "upManagers": up, "downManagers": down,
            "activeChangers": active,
            "minSideShare": (min(up, down) / active if active
                             else None),
            "countBalance": (min(up, down) / max(up, down)
                             if max(up, down) else None),
            "shareFlowBalance": (
                min(shares["newShares"] + shares["addDeltaShares"],
                    shares["exitShares"] - shares["trimDeltaShares"])
                / max(shares["newShares"] + shares["addDeltaShares"],
                      shares["exitShares"] - shares["trimDeltaShares"])
                if max(shares["newShares"] + shares["addDeltaShares"],
                       shares["exitShares"]
                       - shares["trimDeltaShares"]) else None),
            "directionDisagreement": bool(
                (up - down) * (shares["newShares"]
                               + shares["addDeltaShares"]
                               + shares["trimDeltaShares"]
                               - shares["exitShares"]) < 0),
            "rule": "both sides >=35% of active changers and "
                    ">=10 active changers"},
    }


def mandate_rollup(shares_by_manager, mandate_by_manager,
                   breadth_by_manager):
    """Mandate-context composition of reported shares.

    Double-count guard: buckets partition the 13F reported total
    exactly; N-PORT contributed labels only, never shares. The
    broad-book badge is reported alongside, never merged into
    passive.
    """
    buckets = {state: {"managers": 0, "shares": 0.0}
               for state in MANDATE_STATES}
    broad = {"managers": 0, "shares": 0.0}
    narrow = {"managers": 0, "shares": 0.0}
    total = 0.0
    for manager, shares in shares_by_manager.items():
        if not shares or shares <= 0:
            continue
        shares = float(shares)
        total += shares
        state = (mandate_by_manager.get(manager) or {}).get(
            "mandateContext", "mandate_unknown")
        if state not in buckets:
            state = "mandate_unknown"
        buckets[state]["managers"] += 1
        buckets[state]["shares"] += shares
        breadth = breadth_by_manager.get(manager)
        if breadth is not None and breadth > BROAD_BOOK_CUSIPS:
            broad["managers"] += 1
            broad["shares"] += shares
        if breadth is not None and breadth <= NARROW_BOOK_CUSIPS:
            narrow["managers"] += 1
            narrow["shares"] += shares
    bucket_total = sum(b["shares"] for b in buckets.values())
    for bucket in list(buckets.values()) + [broad, narrow]:
        bucket["pctReported"] = (bucket["shares"] / total
                                 if total else None)
    return {
        "status": "known" if total else "unknown",
        "basis": "13F reported shares by mandate context; N-PORT "
                 "is mandate metadata only (double-count guard); "
                 "institutional and mutual-fund lenses overlap "
                 "and are non-additive",
        "buckets": buckets,
        "broadBookBadge": {**broad,
                           "rule": f">{BROAD_BOOK_CUSIPS} distinct "
                                   "CUSIPs in reported book; "
                                   "factual badge, never passive"},
        "narrowBookSignature": {**narrow,
                                "rule": f"<={NARROW_BOOK_CUSIPS} "
                                        "distinct CUSIPs; "
                                        "signature only, never "
                                        "active by itself"},
        "doubleCountGuard": {
            "bucketShares": bucket_total,
            "totalReportedShares": total,
            "reconciles": abs(bucket_total - total) <=
            max(1e-6, total * 1e-9)},
    }


# ------------------------------------------------------------- materialize
def _default_universe(conn, clock):
    from .storage.releases import ReleaseStore
    current = ReleaseStore(conn, clock).current()
    if current is None:
        raise ValueError("no current release to define the universe")
    rows = current["payload"].get("results", [])
    universe = []
    for r in rows:
        sec = conn.execute(
            "SELECT issuer_cik,name FROM securities WHERE "
            "security_id=?", (r.get("securityId"),)).fetchone()
        universe.append({
            "symbol": r["symbol"], "securityId": r.get("securityId"),
            "issuerCik": sec[0] if sec else None,
            "name": r.get("name") or (sec[1] if sec else None)})
    return universe, current["manifest"]["releaseId"]


def _agg_slice(conn, period, prior_period, cutoff):
    sql = ("SELECT period_of_report,prior_period_of_report,cutoff_at "
           "FROM holdings_13f_cusip_agg")
    where, args = [], []
    if period:
        where.append("period_of_report=?")
        args.append(_period_iso(period))
    if prior_period:
        where.append("prior_period_of_report=?")
        args.append(_period_iso(prior_period))
    if cutoff is not None:
        where.append("cutoff_at=?")
        args.append(float(cutoff))
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY period_of_report DESC, cutoff_at DESC LIMIT 1"
    row = conn.execute(sql, args).fetchone()
    return dict(row) if row else None


def _breadth(conn, accessions, period):
    """{manager: distinct qualifying CUSIPs} market-wide.

    Streamed in accession chunks over the covering panel index
    (same pattern as sec13f_bulk._agg_side): the temp-table join
    + COUNT(DISTINCT) version timed out >110s on the 3.68M-row
    table in this sandbox.
    """
    books = {}
    accs = sorted(accessions)
    for i in range(0, len(accs), 2000):
        chunk = accs[i:i + 2000]
        marks = ",".join("?" * len(chunk))
        for manager, cusip in conn.execute(
                "SELECT manager_cik,cusip FROM holdings_13f "
                f"WHERE accession IN ({marks}) "
                f"AND period_of_report=? AND {_QUALIFYING}",
                [*chunk, period]):
            book = books.get(manager)
            if book is None:
                book = books[manager] = set()
            if len(book) <= BROAD_BOOK_CUSIPS:
                book.add(cusip)  # capped: badge/narrow only
    return {m: len(cusips) for m, cusips in books.items()}


def materialize_ownership(conn, clock, universe=None, period=None,
                          prior_period=None, cutoff=None):
    """Offline: build the pinned ownership run for the universe."""
    slice_meta = _agg_slice(conn, period, prior_period, cutoff)
    if slice_meta is None:
        return {"status": "unavailable",
                "reason": "no_materialized_aggregate",
                "hint": "run sec13f-aggregate first"}
    period = slice_meta["period_of_report"]
    prior_period = slice_meta["prior_period_of_report"] or None
    cutoff_epoch = float(slice_meta["cutoff_at"])
    release_id = None
    if universe is None:
        universe, release_id = _default_universe(conn, clock)

    archive = EdgarArchive(conn, clock)
    eff_cur, quar_cur, _ = archive.effective_accessions(
        period, cutoff_epoch)
    eff_pri, quar_pri, _ = (archive.effective_accessions(
        prior_period, cutoff_epoch) if prior_period else ({}, [], []))
    panel = set(eff_cur) & set(eff_pri)
    acc_cur = {a for accs in eff_cur.values() for a in accs}
    acc_pri = {a for accs in eff_pri.values() for a in accs}
    cusips_by_sec = defaultdict(list)
    for sid, cusip in conn.execute(
            "SELECT security_id,id_value FROM security_identifiers "
            "WHERE id_type='cusip'"):
        cusips_by_sec[sid].append(cusip.upper())
    wanted = {c for u in universe
              for c in cusips_by_sec.get(u["securityId"], [])}
    # Single pass per period over effective accessions (covering
    # panel index): breadth books (current) + universe holdings.
    # The cusip-index universe query + separate breadth scan
    # measured >5min in this sandbox (random IO, throttled CPU).
    holdings = {period: defaultdict(lambda: defaultdict(float)),
                prior_period: defaultdict(lambda: defaultdict(float))}
    breadth = {}
    old_cache = conn.execute("PRAGMA cache_size").fetchone()[0]
    conn.execute("PRAGMA cache_size=-262144")
    try:
        for per, accs in ((period, acc_cur),
                          (prior_period, acc_pri)):
            if per is None:
                continue
            books = {} if per == period else None
            acc_list = sorted(accs)
            for i in range(0, len(acc_list), 2000):
                chunk = acc_list[i:i + 2000]
                marks = ",".join("?" * len(chunk))
                for cusip, manager, shares in conn.execute(
                        "SELECT cusip,manager_cik,shares FROM "
                        "holdings_13f WHERE accession IN "
                        f"({marks}) AND period_of_report=? "
                        f"AND {_QUALIFYING}", [*chunk, per]):
                    if books is not None:
                        book = books.get(manager)
                        if book is None:
                            book = books[manager] = set()
                        if len(book) <= BROAD_BOOK_CUSIPS:
                            book.add(cusip)
                    if cusip in wanted:
                        holdings[per][cusip][manager] += float(shares)
            if books is not None:
                breadth = {m: len(c) for m, c in books.items()}
    finally:
        conn.execute(f"PRAGMA cache_size={int(old_cache)}")
    names, dim_period = _manager_names(conn, period)

    evidence_by_manager = {}
    for r in conn.execute(
            "SELECT * FROM own_nport_mandate_evidence "
            "ORDER BY nport_period_end"):
        evidence_by_manager[r["manager_cik"]] = dict(r)
    mandate_by_manager = {
        m: classify_mandate(evidence_by_manager.get(m), period,
                            cutoff_epoch)
        for m in eff_cur}
    cik_counts = Counter(u["issuerCik"] for u in universe
                         if u.get("issuerCik"))
    facts_by_cik = defaultdict(list)
    for r in conn.execute(
            "SELECT issuer_cik,taxonomy,concept,period_end,val,"
            "filed_at,accession,form FROM xbrl_facts WHERE "
            "(taxonomy,concept) IN (('us-gaap',"
            "'CommonStockSharesOutstanding'),('dei',"
            "'EntityCommonStockSharesOutstanding'))"):
        facts_by_cik[r[0]].append({
            "taxonomy": r[1], "concept": r[2], "period_end": r[3],
            "val": r[4], "filed_at": r[5], "accession": r[6],
            "form": r[7]})

    rows, summary_counts = [], Counter()
    for u in universe:
        cusips = sorted(set(cusips_by_sec.get(u["securityId"], [])))
        base = {"symbol": u["symbol"], "securityId": u["securityId"],
                "issuerCik": u.get("issuerCik"), "cusips": cusips,
                "periodOfReport": period,
                "priorPeriodOfReport": prior_period,
                "cutoffAt": _iso(cutoff_epoch),
                "diagnosticOnly": True, "gatesCanSlimI": False}
        if not cusips:
            summary_counts["unknownNoCusip"] += 1
            rows.append({**base, "status": "unknown",
                         "reason": "no_cusip_figi_mapping",
                         "concentration": None, "changes": None,
                         "denominator": None, "institutionalPct": None,
                         "mandate": None})
            continue

        def union(per):
            merged, multi = defaultdict(float), False
            seen_cusips = defaultdict(set)
            for cusip in cusips:
                for manager, shares in holdings[per].get(
                        cusip, {}).items():
                    merged[manager] += shares
                    seen_cusips[manager].add(cusip)
            multi = any(len(s) > 1 for s in seen_cusips.values())
            return dict(merged), multi

        cur_shares, multi_cur = union(period)
        pri_shares, multi_pri = union(prior_period) \
            if prior_period else ({}, False)
        denom = select_denominator(
            facts_by_cik.get(u.get("issuerCik"), []), period,
            cutoff_epoch,
            multi_class=cik_counts.get(u.get("issuerCik"), 0) > 1)
        conc = concentration_block(cur_shares, names, denom)
        for holder in conc["topHolders"]:
            holder["namePeriod"] = dim_period.get(holder["managerCik"])
            holder["mandateContext"] = mandate_by_manager.get(
                holder["managerCik"], {}).get(
                    "mandateContext", "mandate_unknown")
            holder["broadBookBadge"] = (
                breadth.get(holder["managerCik"], 0) > BROAD_BOOK_CUSIPS)
        total = conc["totalReportedShares"]
        inst_pct = None
        flags = []
        if denom["status"] == "known" and total:
            inst_pct = total / denom["sharesOutstanding"]
            if inst_pct > 1:
                flags.append("reported_shares_over_100pct_"
                             "of_outstanding")
            if denom["approximate"]:
                flags.append("denominator_preceding_within_7d_"
                             "approximate")
        else:
            summary_counts["denominatorUnknown"] += 1
        if multi_cur or multi_pri:
            flags.append("multiple_cusips_same_period_summed")
        changes = changes_block(cur_shares, pri_shares, panel) \
            if prior_period else None
        if changes and changes["conflictFlag"]:
            summary_counts["conflict"] += 1
        mandate = mandate_rollup(cur_shares, mandate_by_manager,
                                 breadth)
        if not mandate["doubleCountGuard"]["reconciles"]:
            raise AssertionError(
                f"double-count guard failed for {u['symbol']}")
        summary_counts["computed"] += 1
        if inst_pct is not None:
            summary_counts["institutionalPctKnown"] += 1
        if inst_pct is not None and inst_pct > 1:
            summary_counts["over100Pct"] += 1
        rows.append({
            **base, "status": "known" if cur_shares else "unknown",
            "reason": None if cur_shares else "no_reported_holders",
            "flags": flags, "concentration": conc,
            "changes": changes, "denominator": denom,
            "institutionalPct": inst_pct,
            "institutionalPctBasis": "reported 13F common-long "
            "shares / XBRL shares outstanding; >100% flagged, "
            "never clamped" if inst_pct is not None else None,
            "mandate": mandate})

    mandate_manager_counts = Counter(
        m["mandateContext"] for m in mandate_by_manager.values())
    summary = {
        "version": VERSION, "periodOfReport": period,
        "priorPeriodOfReport": prior_period,
        "cutoffAt": _iso(cutoff_epoch), "releaseId": release_id,
        "universeCount": len(universe),
        "counts": dict(summary_counts),
        "managersEffective": len(eff_cur),
        "priorManagersEffective": len(eff_pri),
        "comparablePanelManagers": len(panel),
        "managersQuarantined": len(quar_cur) + len(quar_pri),
        "mandateManagerCounts": dict(mandate_manager_counts),
        "nportEvidenceManagers": len(evidence_by_manager),
        "managerDimensionNames": len(names),
        "diagnosticOnly": True, "gatesCanSlimI": False,
        "note": "separate evidence blocks, no composite score; "
                "mandate unknown without N-PORT evidence; broad "
                "book badge never passive; 13F/N-PORT lenses "
                "non-additive",
    }
    digest = hashlib.sha256(json.dumps(
        {"version": VERSION, "period": period, "prior": prior_period,
         "cutoff": cutoff_epoch, "rows": rows},
        sort_keys=True, default=str).encode()).hexdigest()
    run_id = f"own-{digest[:16]}"
    now = clock()
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute(
            "INSERT OR IGNORE INTO ownership_runs VALUES "
            "(?,?,?,?,?,?,?,?,?)",
            (run_id, VERSION, period, prior_period or "",
             cutoff_epoch, len(universe),
             json.dumps(summary, ensure_ascii=False), digest, now))
        already = cur.rowcount == 0
        if not already:
            conn.executemany(
                "INSERT INTO ownership_results VALUES (?,?,?,?,?)",
                [(run_id, r["securityId"], r["symbol"], r["status"],
                  json.dumps(r, ensure_ascii=False)) for r in rows])
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return {"status": "ok", "runId": run_id,
            "alreadyMaterialized": already, **summary}


def read_ownership(conn, symbol=None):
    """Pinned-run read only; never scans holdings_13f."""
    run = conn.execute(
        "SELECT * FROM ownership_runs WHERE version=? ORDER BY "
        "period_of_report DESC, cutoff_at DESC, computed_at DESC "
        "LIMIT 1", (VERSION,)).fetchone()
    if run is None:
        return {"status": "unavailable",
                "reason": "ownership_not_materialized",
                "hint": "run ownership-materialize (offline) first"}
    summary = json.loads(run["summary_json"])
    if symbol:
        row = conn.execute(
            "SELECT payload_json FROM ownership_results WHERE "
            "run_id=? AND symbol=?",
            (run["run_id"], symbol.upper())).fetchone()
        if row is None:
            return {"status": "unavailable",
                    "reason": "symbol_not_in_ownership_run",
                    "symbol": symbol.upper(), "runId": run["run_id"]}
        return {"status": "ok", "runId": run["run_id"],
                **summary, "result": json.loads(row[0])}
    return {"status": "ok", "runId": run["run_id"], **summary}


def export_payload(conn):
    """Panel-ready JSON: summary + per-ticker diagnostic blocks."""
    run = conn.execute(
        "SELECT * FROM ownership_runs WHERE version=? ORDER BY "
        "period_of_report DESC, cutoff_at DESC, computed_at DESC "
        "LIMIT 1", (VERSION,)).fetchone()
    if run is None:
        return {"status": "unavailable",
                "reason": "ownership_not_materialized"}
    tickers = {}
    for symbol, payload in conn.execute(
            "SELECT symbol,payload_json FROM ownership_results "
            "WHERE run_id=? ORDER BY symbol", (run["run_id"],)):
        tickers[symbol] = json.loads(payload)
    return {"status": "ok", "runId": run["run_id"],
            **json.loads(run["summary_json"]), "tickers": tickers}
