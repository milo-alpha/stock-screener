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

VERSION = "ownership_profile.v2"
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
DENOM_APPROX_MAX_DAYS = 30  # P2 labelled approx tier 8-30d
SHARES_CONCEPTS = (("us-gaap", "CommonStockSharesOutstanding"),
                   ("dei", "EntityCommonStockSharesOutstanding"))
MANDATE_STATES = ("known_passive", "known_active", "known_mixed",
                  "mandate_unknown")
_QUALIFYING = ("(put_call IS NULL OR put_call='') "
               "AND COALESCE(share_type,'SH')='SH' "
               "AND COALESCE(shares,0)>0 "
               "AND cusip IS NOT NULL AND cusip<>''")
# Same scope minus shares>0: amendment-replace resolution must see
# zero-share supplement rows (they remove the base holding).
_QUALIFYING_ANY_SHARES = ("(put_call IS NULL OR put_call='') "
                          "AND COALESCE(share_type,'SH')='SH' "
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
    base = {"status": "unknown", "denominatorTier": "unknown",
            "ageDays": None, "sharesOutstanding": None,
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
    for approximate, lo, hi, tier in (
            (False, 0, 0, "strict_exact"),
            (True, 1, DENOM_MAX_PRECEDING_DAYS,
             "strict_preceding_7d"),
            (True, DENOM_MAX_PRECEDING_DAYS + 1,
             DENOM_APPROX_MAX_DAYS, "approx_preceding_8_30d")):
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
            if tier == "approx_preceding_8_30d":
                # P2 guard: an intervening shares fact that moved
                # >5% (split/issuance/buyback signal) blocks the
                # approximate tier -- the stale denominator would
                # misstate the ratio.
                for g in usable:
                    if f["period_end"] < g["period_end"] <= \
                            period_of_report and abs(
                                float(g["val"]) / float(f["val"])
                                - 1) > 0.05:
                        return {**base, "reason":
                                "approx_denominator_blocked_"
                                "intervening_shares_change"}
            return {"status": "known",
                    "denominatorTier": tier,
                    "ageDays": (period - _d(f["period_end"])).days,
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
            "reason": "no_shares_outstanding_within_30d_before_period",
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
            _sel = select_denominator(rows, period_of_report,
                                      cutoff_epoch)
            if _sel["status"] == "known" and _sel.get(
                    "denominatorTier", "").startswith("strict"):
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


def quality_finding_v2(changes, total_reported=None,
                       institutional_pct=None,
                       denominator=None):
    """P3: reason-coded material-conflict finding (v2).

    Legacy flag (both sides >=35% of changers) fired on 498/514
    large caps -- two-sided flow is normal, not a conflict. v2
    flags only material disagreement: count balance AND share-
    flow balance both high, minority flow material vs reported
    total, or reported shares materially over 100% of the strict
    denominator. States: material_conflict / comparable /
    not_comparable / unavailable. Starting thresholds per Sol
    P3; precision/recall audit still owed (labelled)."""
    reasons = []
    if changes is None:
        return {"state": "unavailable", "materialConflict": False,
                "reasons": ["no_prior_period_changes"],
                "version": "ownership_quality_finding_v2"}
    ev = changes.get("conflictEvidence") or {}
    up_flow = changes["newShares"] + changes["addDeltaShares"]
    down_flow = changes["exitShares"] - changes["trimDeltaShares"]
    min_flow = min(up_flow, down_flow)
    min_flow_pct = (min_flow / total_reported
                    if total_reported else None)
    # Calibrated on the 2026Q3 universe distribution: loose
    # thresholds flagged 267/514 (direction disagreement alone
    # is normal two-sided flow). Material = near-even counts,
    # balanced share flow, minority flow >=10% of reported,
    # AND count/share directions disagree (~2% of universe).
    balanced = bool(
        ev.get("activeChangers", 0) >= CONFLICT_MIN_ACTIVE
        and (ev.get("minSideShare") or 0) >= CONFLICT_MIN_SIDE_SHARE
        and (ev.get("shareFlowBalance") or 0) >= 0.70
        and (ev.get("countBalance") or 0) >= 0.90
        and min_flow_pct is not None and min_flow_pct >= 0.10)
    if balanced and ev.get("directionDisagreement"):
        reasons.append("count_vs_shareflow_direction_disagreement")
    if institutional_pct is not None and institutional_pct > 1.02 \
            and denominator and denominator.get("sharesOutstanding"):
        excess = (institutional_pct - 1.0) * \
            denominator["sharesOutstanding"]
        if excess >= 100_000:
            reasons.append("reported_shares_over_102pct_of_"
                           "strict_denominator")
    return {"state": "material_conflict" if reasons else "comparable",
            "materialConflict": bool(reasons), "reasons": reasons,
            "minSideFlowPctReported": min_flow_pct,
            "legacyConflictFlag": changes.get("conflictFlag"),
            "version": "ownership_quality_finding_v2",
            "auditStatus": "starting thresholds; blinded "
                           "precision/recall audit not yet run"}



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


def trend_4q_block(holdings_by_period, periods):
    """P6: 4-quarter breadth trend (display diagnostic only).

    holdings_by_period: {period: {manager: shares}} for this
    security; periods ascending. Direction score in [-3,3] from
    holder-count steps; raw counts always shown; no
    interpolation -- a missing quarter is unknown, not zero."""
    counts = []
    for per in periods:
        holders = holdings_by_period.get(per)
        counts.append(len([1 for v in (holders or {}).values()
                           if v and v > 0]) if holders is not None
                      else None)
    if len(periods) < 4 or any(c is None for c in counts[-4:]):
        return {"status": "unknown",
                "reason": "fewer_than_4_quarters_available",
                "periods": periods, "holderCounts": counts,
                "diagnosticOnly": True}
    counts4 = counts[-4:]
    steps = [1 if b > a else -1 if b < a else 0
             for a, b in zip(counts4, counts4[1:])]
    return {"status": "known", "periods": periods[-4:],
            "holderCounts": counts4, "steps": steps,
            "directionScore": sum(steps),
            "netChange": counts4[-1] - counts4[0],
            "netChangePct": ((counts4[-1] / counts4[0] - 1)
                             if counts4[0] else None),
            "basis": "13F holder count per quarter-end, reported "
                     "holdings; diagnostic only, does not "
                     "replace enforced 2Q I v1",
            "diagnosticOnly": True}


def retention_inventory(conn, root=None):
    """P5: storage inventory + recoverability (no deletion)."""
    from .storage.db import ROOT
    root = Path(root) if root else ROOT
    data = root / "data"

    def size(path):
        if not path.exists():
            return 0
        if path.is_file():
            return path.stat().st_size
        return sum(f.stat().st_size for f in path.rglob("*")
                   if f.is_file())

    periods = [r[0] for r in conn.execute(
        "SELECT DISTINCT period_of_report FROM edgar_filings "
        "WHERE form LIKE '13F%' AND parse_status='parsed' "
        "AND period_of_report IS NOT NULL ORDER BY 1")]
    agg_periods = [r[0] for r in conn.execute(
        "SELECT DISTINCT period_of_report FROM "
        "holdings_13f_cusip_agg ORDER BY 1")]
    items = {name: size(data / name) for name in
             ("screener.db", "edgar_raw", "backups", "downloads",
              "releases", "bars", "edgar", "xbrl_shares", "def14a")}
    return {
        "status": "ok", "dataBytes": size(data), "items": items,
        "periods13f": periods, "aggregatePeriods": agg_periods,
        "policy": "keep 8 quarters source-recoverable: bulk ZIPs "
                  "(~100MB/q) + manager dimension + aggregates "
                  "permanent; parsed raw rows are the trim "
                  "candidate only beyond 8 hot quarters and "
                  "only with archived ZIP hash + aggregate "
                  "present; downloads/ copies are redundant "
                  "once archived content-addressed",
        "trimCandidates": {
            "downloadsRedundantAfterArchive": items["downloads"],
            "backupsReview": items["backups"]},
    }


def retention_trim(conn, clock, keep_quarters=8, dry_run=True,
                   root=None):
    """P5 trim: only beyond keep_quarters, only recoverable.

    A period's parsed holdings rows may be deleted only when an
    aggregate slice exists for it (recompute source = archived
    bulk ZIP). Default dry-run. Downloads/ copies of archived
    ZIPs are removed when not dry-run."""
    from .storage.db import ROOT
    root = Path(root) if root else ROOT
    periods = [r[0] for r in conn.execute(
        "SELECT DISTINCT period_of_report FROM edgar_filings "
        "WHERE form LIKE '13F%' AND parse_status='parsed' "
        "AND period_of_report IS NOT NULL ORDER BY 1")]
    agg = {r[0] for r in conn.execute(
        "SELECT DISTINCT period_of_report FROM "
        "holdings_13f_cusip_agg")}
    excess = periods[:-keep_quarters] if len(periods) > \
        keep_quarters else []
    deletable = [p for p in excess if p in agg]
    blocked = [p for p in excess if p not in agg]
    downloads = root / "data" / "downloads"
    dl_files = [f for f in downloads.glob("*.zip")] \
        if downloads.exists() else []
    dl_bytes = sum(f.stat().st_size for f in dl_files)
    result = {"status": "ok", "dryRun": dry_run,
              "keepQuarters": keep_quarters, "periods": periods,
              "excessPeriods": excess, "deletablePeriods": deletable,
              "blockedNoAggregate": blocked,
              "downloadsBytes": dl_bytes,
              "bytesReclaimed": 0}
    if dry_run:
        return result
    reclaimed = 0
    conn.execute("BEGIN IMMEDIATE")
    try:
        for per in deletable:
            cur = conn.execute(
                "DELETE FROM holdings_13f WHERE period_of_report=?",
                (per,))
            result.setdefault("rowsDeleted", {})[per] = cur.rowcount
        conn.execute(
            "INSERT INTO retention_log(action,detail_json,"
            "bytes_reclaimed,created_at) VALUES (?,?,?,?)",
            ("trim_parsed_raw_beyond_hot_window",
             json.dumps(result, default=str), 0, clock()))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    for f in dl_files:
        # Only remove download copies whose content is archived.
        sha = hashlib.sha256(f.read_bytes()).hexdigest()
        archived = root / "data" / "edgar_raw" / sha[:2] / sha
        if archived.exists():
            reclaimed += f.stat().st_size
            f.unlink()
    result["bytesReclaimed"] = reclaimed
    result["note"] = ("parsed-row deletion frees DB pages for "
                      "reuse; file shrink needs VACUUM (offline, "
                      "operator-run)")
    return result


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

    ``accessions`` is the effective {manager: [accession,...]} map
    (a flat set is treated as one accession per manager-less row).
    Amendment semantics match EdgarArchive._effective_13f: within
    a manager, a later (adds_new_holdings) accession REPLACES the
    base row for the same (cusip, discretion, title) key -- split
    rows inside one accession sum, rows across accessions never
    sum, and a zero-share supplement row removes the holding.
    Streamed in accession chunks over the covering panel index.
    """
    if isinstance(accessions, dict):
        rank = {acc: (mgr, i, len(accs) > 1)
                for mgr, accs in accessions.items()
                for i, acc in enumerate(accs)}
    else:
        rank = {acc: (None, 0, False) for acc in accessions}
    books, deferred = {}, {}
    accs = sorted(rank)
    for i in range(0, len(accs), 2000):
        chunk = accs[i:i + 2000]
        marks = ",".join("?" * len(chunk))
        for acc, cusip, manager, shares, discretion, title in \
                conn.execute(
                    "SELECT accession,cusip,manager_cik,shares,"
                    "discretion,title_of_class FROM holdings_13f "
                    f"WHERE accession IN ({marks}) "
                    f"AND period_of_report=? AND {_QUALIFYING_ANY_SHARES}",
                    [*chunk, period]):
            _, r, multi = rank.get(acc, (None, 0, False))
            if multi:
                key = (manager, cusip, discretion, title)
                prev = deferred.get(key)
                if prev is None or r > prev[0]:
                    deferred[key] = [r, float(shares or 0)]
                elif r == prev[0]:
                    prev[1] += float(shares or 0)
            elif (shares or 0) > 0:
                book = books.setdefault(manager, set())
                if len(book) <= BROAD_BOOK_CUSIPS:
                    book.add(cusip)  # capped: badge/narrow only
    for (manager, cusip, _d, _t), (_r, shares) in deferred.items():
        if shares > 0:
            book = books.setdefault(manager, set())
            if len(book) <= BROAD_BOOK_CUSIPS:
                book.add(cusip)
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
    all_periods = [r[0] for r in conn.execute(
        "SELECT DISTINCT period_of_report FROM edgar_filings "
        "WHERE form LIKE '13F%' AND parse_status='parsed' "
        "AND period_of_report IS NOT NULL AND period_of_report<=? "
        "ORDER BY period_of_report", (period,))]
    trend_periods = all_periods[-4:]
    eff_by_period = {}
    for per in trend_periods:
        if per == period:
            eff_by_period[per] = eff_cur
        elif per == prior_period:
            eff_by_period[per] = eff_pri
        else:
            eff_by_period[per] = archive.effective_accessions(
                per, cutoff_epoch)[0]
    holdings = {per: defaultdict(lambda: defaultdict(float))
                for per in trend_periods}
    breadth = {}
    # R5: pinned aggregate cache. First materialize scans the
    # 4 periods and stores universe holdings + breadth keyed by
    # (period, cutoff, wanted-cusip-set hash); repeats load the
    # aggregate instead of rescanning ~14M holdings rows.
    # Payload is identical either way (asserted in tests).
    # Semantics version in the hash: aggregates built before the
    # amendment-replace fix (cross-accession sums) must miss and
    # rebuild instead of being served as current.
    wanted_hash = hashlib.sha256(
        ("amendment-replace-v2:" + ",".join(sorted(wanted)))
        .encode()).hexdigest()
    agg_ready = all(
        conn.execute(
            "SELECT 1 FROM ownership_agg_meta WHERE "
            "period_of_report=? AND cutoff_at=? AND wanted_hash=?",
            (per, cutoff_epoch, wanted_hash)).fetchone()
        for per in trend_periods if per)
    if agg_ready:
        for per in trend_periods:
            for cusip, manager, shares in conn.execute(
                    "SELECT cusip,manager_cik,shares FROM "
                    "ownership_holdings_agg WHERE "
                    "period_of_report=? AND cutoff_at=?",
                    (per, cutoff_epoch)):
                holdings[per][cusip][manager] += float(shares)
        breadth = {m: b for m, b in conn.execute(
            "SELECT manager_cik,breadth FROM ownership_breadth_agg "
            "WHERE period_of_report=? AND cutoff_at=?",
            (period, cutoff_epoch))}
    old_cache = conn.execute("PRAGMA cache_size").fetchone()[0]
    conn.execute("PRAGMA cache_size=-262144")
    try:
        for per in ([] if agg_ready else trend_periods):
            accs = {a for accs_ in eff_by_period[per].values()
                    for a in accs_}
            if per is None:
                continue
            books = {} if per == period else None
            # Amendment replace (canonical semantics in
            # EdgarArchive._effective_13f): managers with >1
            # effective accession (adds_new_holdings supplement)
            # are resolved per (cusip, discretion, title) key --
            # later accession replaces, never sums across
            # accessions, zero-share supplement removes. Only
            # those managers are deferred, bounding memory.
            rank = {acc: (i, len(accs_) > 1)
                    for accs_ in eff_by_period[per].values()
                    for i, acc in enumerate(accs_)}
            deferred = {}
            acc_list = sorted(accs)
            for i in range(0, len(acc_list), 2000):
                chunk = acc_list[i:i + 2000]
                marks = ",".join("?" * len(chunk))
                for acc, cusip, manager, shares, discretion, title \
                        in conn.execute(
                            "SELECT accession,cusip,manager_cik,"
                            "shares,discretion,title_of_class FROM "
                            "holdings_13f WHERE accession IN "
                            f"({marks}) AND period_of_report=? "
                            f"AND {_QUALIFYING_ANY_SHARES}",
                            [*chunk, per]):
                    r, multi = rank.get(acc, (0, False))
                    if multi:
                        key = (manager, cusip, discretion, title)
                        prev = deferred.get(key)
                        if prev is None or r > prev[0]:
                            deferred[key] = [r, float(shares or 0)]
                        elif r == prev[0]:
                            prev[1] += float(shares or 0)
                        continue
                    if not (shares or 0) > 0:
                        continue
                    if books is not None:
                        book = books.get(manager)
                        if book is None:
                            book = books[manager] = set()
                        if len(book) <= BROAD_BOOK_CUSIPS:
                            book.add(cusip)
                    if cusip in wanted:
                        holdings[per][cusip][manager] += float(shares)
            for (manager, cusip, _d, _t), (_r, shares) in \
                    deferred.items():
                if not shares > 0:
                    continue
                if books is not None:
                    book = books.get(manager)
                    if book is None:
                        book = books[manager] = set()
                    if len(book) <= BROAD_BOOK_CUSIPS:
                        book.add(cusip)
                if cusip in wanted:
                    holdings[per][cusip][manager] += shares
            if books is not None:
                breadth = {m: len(c) for m, c in books.items()}
    finally:
        conn.execute(f"PRAGMA cache_size={int(old_cache)}")
    if not agg_ready:
        conn.execute("BEGIN IMMEDIATE")
        try:
            for per in trend_periods:
                if not per:
                    continue
                conn.execute(
                    "DELETE FROM ownership_holdings_agg WHERE "
                    "period_of_report=? AND cutoff_at=?",
                    (per, cutoff_epoch))
                conn.executemany(
                    "INSERT INTO ownership_holdings_agg VALUES "
                    "(?,?,?,?,?)",
                    [(per, cutoff_epoch, cusip, manager, shares)
                     for cusip, by_mgr in holdings[per].items()
                     for manager, shares in by_mgr.items()])
                conn.execute(
                    "INSERT INTO ownership_agg_meta VALUES "
                    "(?,?,?,?) ON CONFLICT(period_of_report,"
                    "cutoff_at) DO UPDATE SET wanted_hash="
                    "excluded.wanted_hash,built_at=excluded.built_at",
                    (per, cutoff_epoch, wanted_hash, clock()))
            conn.execute(
                "DELETE FROM ownership_breadth_agg WHERE "
                "period_of_report=? AND cutoff_at=?",
                (period, cutoff_epoch))
            conn.executemany(
                "INSERT INTO ownership_breadth_agg VALUES (?,?,?,?)",
                [(period, cutoff_epoch, m, b)
                 for m, b in breadth.items()])
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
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
                         "institutionalPctApprox": None,
                         "qualityFinding": quality_finding_v2(None),
                         "mandate": None, "trend4q": None,
                         "fundLens": None, "insider": None,
                         "def14a": None, "schedule13dg": None})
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
        inst_pct_approx = None
        flags = []
        tier = denom.get("denominatorTier", "unknown")
        if denom["status"] == "known" and total and \
                tier.startswith("strict"):
            inst_pct = total / denom["sharesOutstanding"]
            if inst_pct > 1:
                flags.append("reported_shares_over_100pct_"
                             "of_outstanding")
            if denom["approximate"]:
                flags.append("denominator_preceding_within_7d_"
                             "approximate")
        elif denom["status"] == "known" and total:
            # P2: labelled approximate tier, separate field; the
            # strict institutionalPct stays unknown.
            inst_pct_approx = total / denom["sharesOutstanding"]
            flags.append("denominator_approx_preceding_8_30d")
            summary_counts["denominatorApprox8_30d"] += 1
            summary_counts["denominatorUnknown"] += 1
        else:
            summary_counts["denominatorUnknown"] += 1
        if multi_cur or multi_pri:
            flags.append("multiple_cusips_same_period_summed")
        changes = changes_block(cur_shares, pri_shares, panel) \
            if prior_period else None
        if changes and changes["conflictFlag"]:
            summary_counts["conflictLegacy"] += 1
        quality = quality_finding_v2(changes, total, inst_pct,
                                     denom)
        if quality["materialConflict"]:
            summary_counts["conflict"] += 1
        mandate = mandate_rollup(cur_shares, mandate_by_manager,
                                 breadth)
        from .insider import def14a_block, insider_block
        from .nport import fund_lens_block
        trend = trend_4q_block(
            {per: union(per)[0] for per in trend_periods},
            trend_periods)
        fund_lens = fund_lens_block(conn, cusips)
        insider = insider_block(conn, u.get("issuerCik"), period)
        def14a = def14a_block(conn, u.get("issuerCik"), period)
        from .ownership_r import schedule13dg_block
        s13dg = schedule13dg_block(conn, u.get("issuerCik"))
        if not mandate["doubleCountGuard"]["reconciles"]:
            raise AssertionError(
                f"double-count guard failed for {u['symbol']}")
        summary_counts["computed"] += 1
        if inst_pct is not None:
            summary_counts["institutionalPctKnown"] += 1
        if inst_pct is not None and inst_pct > 1:
            summary_counts["over100Pct"] += 1
        if trend["status"] == "known":
            summary_counts["trend4qKnown"] += 1
        if fund_lens["status"] == "known":
            summary_counts["fundLensKnown"] += 1
        if insider["status"] == "known":
            summary_counts["insiderKnown"] += 1
            if insider.get("clusterSignal"):
                summary_counts["insiderCluster"] += 1
        if def14a["status"] == "parsed":
            summary_counts["def14aParsed"] += 1
        if s13dg["status"] == "known" and s13dg.get("filings"):
            summary_counts["schedule13dgKnown"] += 1
            if s13dg["filings"][0].get("percentOfClass") is not None:
                summary_counts["schedule13dgPctParsed"] += 1
        rows.append({
            **base, "status": "known" if cur_shares else "unknown",
            "reason": None if cur_shares else "no_reported_holders",
            "flags": flags, "concentration": conc,
            "changes": changes, "denominator": denom,
            "institutionalPct": inst_pct,
            "institutionalPctApprox": inst_pct_approx,
            "qualityFinding": quality,
            "institutionalPctBasis": "reported 13F common-long "
            "shares / XBRL shares outstanding; >100% flagged, "
            "never clamped" if inst_pct is not None else None,
            "mandate": mandate, "trend4q": trend,
            "fundLens": fund_lens, "insider": insider,
            "def14a": def14a, "schedule13dg": s13dg})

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
        "trendPeriods": trend_periods,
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
