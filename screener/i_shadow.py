"""Materialized I v1 shadow ledger (Sol A+C timeout fix, 2026-12-22).

Problem: ``i-shadow`` recomputed the comparable-panel feature over
the market-wide ``holdings_13f`` table (7.36M rows) on every read
and timed out at 280s on this sandbox.

Fix (A+C): the comparable cohort is already materialized offline
by ``sec13f-aggregate`` into ``holdings_13f_cusip_agg`` (one row
per CUSIP, panel counts included). ``materialize_i_shadow`` folds
that aggregate -- 518 indexed CUSIP lookups, never a holdings scan
-- into an immutable pinned run (``i_shadow_runs`` /
``i_shadow_results``). ``read_i_shadow`` serves only the pinned
run, deadline-bounded via SQLite's progress handler, and reports
``scannedHoldingsRows: 0``. No pinned run = honest ``unavailable``,
never a silent fallback to the slow path.

Evidence gates mirror ``features.PinnedFeatureEngine._feature_13f``
(panel size, quarantine ratio, corporate-action artifact) so the
materialized ledger and the pinned-feature ledger agree on the
same evidence. One deliberate divergence: a security with several
historical CUSIPs (rename) cannot be unioned from per-CUSIP
aggregate counts (manager overlap is unknowable from counts), so
it is ``unknown`` with reason
``historical_cusip_union_not_in_aggregate`` -- explained unknown,
never a guessed pass/fail. VYLR (no CUSIP) and XOM (artifact
delta) reach unknown via the same general rules; no ticker is
hardcoded.

Promotion gate (Sol): 2 real quarter pairs + 2 consecutive
scheduled candidates, each ledger reconciling. Runs record their
``kind`` (manual vs scheduled_candidate); only scheduled_candidate
runs count toward the candidate requirement, distinct evidence
slices only -- re-running the same slice is idempotent and never
double-counts. Nothing here fabricates scheduled evidence.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from datetime import datetime, timezone

from .institutional import (I_VERSION, UNKNOWN, evaluate_i,
                            ledger_for_rows, mode_from_env)

RUN_KINDS = ("manual", "scheduled_candidate")
# Mirror FeatureConfig defaults (features.py); kept local so the
# read path never imports the panel engine.
MIN_PANEL_MANAGERS = 100
MAX_QUARANTINE_RATIO = 0.10
ARTIFACT_MIN_ABS_DELTA = 100
ARTIFACT_DOMINANCE = 0.90


class DeadlineExceeded(Exception):
    pass


class _Deadline:
    """SQLite progress-handler deadline: aborts the running query
    once the wall-clock budget is spent, so a read can never hang
    past its deadline inside SQLite."""

    def __init__(self, conn, seconds):
        self.conn = conn
        self.seconds = float(seconds)
        self.start = time.monotonic()
        self.exceeded = False

    def __enter__(self):
        if self.seconds > 0:
            self.conn.set_progress_handler(self._check, 1000)
        return self

    def _check(self):
        if time.monotonic() - self.start > self.seconds:
            self.exceeded = True
            return 1  # abort statement
        return 0

    def __exit__(self, *exc):
        self.conn.set_progress_handler(None, 0)
        return False

    @property
    def elapsed_ms(self):
        return round((time.monotonic() - self.start) * 1000, 1)

    def check(self):
        if self.seconds > 0 and \
                time.monotonic() - self.start > self.seconds:
            self.exceeded = True
            raise DeadlineExceeded(
                f"deadline {self.seconds}s exceeded")


def _iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def _universe(conn):
    return [dict(r) for r in conn.execute(
        "SELECT s.security_id, i.id_value AS ticker FROM securities s "
        "JOIN security_identifiers i ON i.security_id=s.security_id "
        "AND i.id_type='ticker' AND i.valid_to IS NULL "
        "ORDER BY i.id_value")]


def _agg_slice(conn, period=None, prior_period=None, cutoff=None):
    """Latest materialized aggregate slice identity, or None."""
    sql = ("SELECT period_of_report, prior_period_of_report, "
           "cutoff_at, comparable_panel_managers, managers_reported, "
           "prior_managers_reported, managers_quarantined, "
           "prior_managers_quarantined FROM holdings_13f_cusip_agg")
    where, args = [], []
    if period:
        where.append("period_of_report=?")
        args.append(period)
    if prior_period:
        where.append("prior_period_of_report=?")
        args.append(prior_period)
    if cutoff is not None:
        where.append("cutoff_at=?")
        args.append(float(cutoff))
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY period_of_report DESC, cutoff_at DESC LIMIT 1"
    row = conn.execute(sql, args).fetchone()
    return dict(row) if row else None


def _evaluate_security(symbol, cusips, agg_by_cusip, slice_meta):
    """One security's I outcome from aggregate evidence only."""
    base_evidence = {
        "periodOfReport": slice_meta["period_of_report"],
        "priorPeriodOfReport": slice_meta["prior_period_of_report"]
        or None,
        "cusips": sorted(cusips),
        "source": "holdings_13f_cusip_agg (materialized comparable "
                  "cohort); holdings_13f not scanned",
    }
    if not cusips:
        return {"symbol": symbol, "outcome": UNKNOWN,
                "reason": "no_cusip_figi_mapping", "h0": None,
                "h1": None, "delta": None, "requiredGain": None,
                "cohortResolved": None, "cohortReference": None,
                "evidence": base_evidence}
    if len(cusips) > 1:
        return {"symbol": symbol, "outcome": UNKNOWN,
                "reason": "historical_cusip_union_not_in_aggregate",
                "h0": None, "h1": None, "delta": None,
                "requiredGain": None, "cohortResolved": None,
                "cohortReference": None, "evidence": base_evidence}
    agg = agg_by_cusip.get(cusips[0])
    if agg is None:
        return {"symbol": symbol, "outcome": UNKNOWN,
                "reason": "cusip_not_in_aggregate", "h0": None,
                "h1": None, "delta": None, "requiredGain": None,
                "cohortResolved": None, "cohortReference": None,
                "evidence": base_evidence}
    h1 = agg["panel_manager_count"]
    h0 = agg["panel_prior_manager_count"]
    panel = agg["comparable_panel_managers"]
    quarantined = (agg["managers_quarantined"] or 0) + \
        (agg["prior_managers_quarantined"] or 0)
    evidence = {**base_evidence,
                "managerCount": agg["manager_count"],
                "priorManagerCount": agg["prior_manager_count"],
                "comparablePanelManagers": panel,
                "panelManagerCount": h1,
                "panelPriorManagerCount": h0,
                "panelDelta": agg["panel_delta"],
                "managersReported": agg["managers_reported"],
                "priorManagersReported":
                    agg["prior_managers_reported"],
                "managersQuarantined": quarantined}
    gate = None
    if not slice_meta["prior_period_of_report"]:
        gate = "insufficient_13f_periods"
    elif panel is None or panel < MIN_PANEL_MANAGERS:
        gate = "comparable_panel_too_small"
    elif quarantined / max(panel + quarantined, 1) \
            > MAX_QUARANTINE_RATIO:
        gate = "amendment_quarantine_too_large"
    elif h0 is not None and h1 is not None:
        delta = h1 - h0
        if abs(delta) >= ARTIFACT_MIN_ABS_DELTA and \
                abs(delta) > ARTIFACT_DOMINANCE * max(h1, h0, 1):
            gate = "possible_corporate_action_artifact"
    result = evaluate_i(
        h0=h0, h1=h1, cohort_resolved=panel,
        cohort_reference=max(agg["managers_reported"] or 0,
                             agg["prior_managers_reported"] or 0)
        or None,
        evidence_reason=gate)
    return {"symbol": symbol, "outcome": result["outcome"],
            "reason": result["reason"], "h0": result["h0"],
            "h1": result["h1"], "delta": result["delta"],
            "requiredGain": result["requiredGain"],
            "cohortResolved": result["cohortResolved"],
            "cohortReference": result["cohortReference"],
            "evidence": {**evidence,
                         "diagnostics": result["diagnostics"]}}


def materialize_i_shadow(conn, clock, kind="manual", period=None,
                         prior_period=None, cutoff=None,
                         deadline_seconds=30.0):
    """Offline: fold the materialized aggregate into a pinned run.

    Idempotent per (version, kind, period, prior, cutoff): the run
    id is a content hash of the evidence slice, so re-running --
    including a scheduled candidate over the same slice -- returns
    the existing run instead of double-counting promotion evidence.
    """
    if kind not in RUN_KINDS:
        raise ValueError(f"kind must be one of {RUN_KINDS}: {kind!r}")
    with _Deadline(conn, deadline_seconds) as dl:
        try:
            slice_meta = _agg_slice(conn, period, prior_period, cutoff)
            if slice_meta is None:
                return {"status": "unavailable",
                        "reason": "no_materialized_aggregate",
                        "hint": "run sec13f-aggregate first",
                        "scannedHoldingsRows": 0,
                        "elapsedMs": dl.elapsed_ms}
            universe = _universe(conn)
            cusips_by_sec = {}
            for r in conn.execute(
                    "SELECT security_id, id_value FROM "
                    "security_identifiers WHERE id_type='cusip'"):
                cusips_by_sec.setdefault(r[0], []).append(r[1])
            wanted = sorted({c for cs in cusips_by_sec.values()
                             for c in cs})
            agg_by_cusip = {}
            for i in range(0, len(wanted), 500):
                chunk = wanted[i:i + 500]
                marks = ",".join("?" * len(chunk))
                for r in conn.execute(
                        "SELECT * FROM holdings_13f_cusip_agg WHERE "
                        "period_of_report=? AND "
                        "prior_period_of_report=? AND cutoff_at=? "
                        f"AND cusip IN ({marks})",
                        [slice_meta["period_of_report"],
                         slice_meta["prior_period_of_report"],
                         slice_meta["cutoff_at"], *chunk]):
                    agg_by_cusip[r["cusip"]] = dict(r)
            dl.check()
            rows = []
            for sec in universe:
                row = _evaluate_security(
                    sec["ticker"],
                    cusips_by_sec.get(sec["security_id"], []),
                    agg_by_cusip, slice_meta)
                row["securityId"] = sec["security_id"]
                rows.append(row)
            ledger = ledger_for_rows(rows, expected=len(universe))
            summary = {
                "version": I_VERSION, "kind": kind,
                "periodOfReport": slice_meta["period_of_report"],
                "priorPeriodOfReport":
                    slice_meta["prior_period_of_report"] or None,
                "cutoffAt": _iso(slice_meta["cutoff_at"]),
                "comparablePanelManagers":
                    slice_meta["comparable_panel_managers"],
                "cohortReference": max(
                    slice_meta["managers_reported"] or 0,
                    slice_meta["prior_managers_reported"] or 0),
                "ledger": ledger,
                "unknowns": [{"symbol": r["symbol"],
                              "reason": r["reason"]}
                             for r in rows
                             if r["outcome"] == UNKNOWN],
                "source": "pinned_aggregate",
                "aggregateRowsRead": len(agg_by_cusip),
                "scannedHoldingsRows": 0,
            }
            digest = hashlib.sha256(json.dumps(
                {"version": I_VERSION, "kind": kind,
                 "period": slice_meta["period_of_report"],
                 "prior": slice_meta["prior_period_of_report"],
                 "cutoff": slice_meta["cutoff_at"],
                 "rows": [[r["securityId"], r["outcome"],
                           r["reason"], r["h0"], r["h1"]]
                          for r in rows]},
                sort_keys=True).encode()).hexdigest()
            run_id = f"ishadow-{digest[:16]}"
            now = clock()
            conn.execute("BEGIN IMMEDIATE")
            try:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO i_shadow_runs VALUES "
                    "(?,?,?,?,?,?,?,?,?,?)",
                    (run_id, I_VERSION, kind,
                     slice_meta["period_of_report"],
                     slice_meta["prior_period_of_report"],
                     slice_meta["cutoff_at"], len(universe),
                     json.dumps(summary, ensure_ascii=False),
                     digest, now))
                already = cur.rowcount == 0
                if not already:
                    conn.executemany(
                        "INSERT INTO i_shadow_results VALUES "
                        "(?,?,?,?,?,?,?,?,?,?,?)",
                        [(run_id, r["securityId"], r["symbol"],
                          r["outcome"], r["reason"], r["h0"], r["h1"],
                          r["delta"], r["requiredGain"],
                          r["cohortResolved"],
                          json.dumps(r["evidence"],
                                     ensure_ascii=False))
                         for r in rows])
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        except sqlite3.OperationalError:
            if dl.exceeded:
                raise DeadlineExceeded(
                    f"deadline {deadline_seconds}s exceeded")
            raise
    return {"status": "ok", "runId": run_id,
            "alreadyMaterialized": already, **summary,
            "elapsedMs": dl.elapsed_ms,
            "deadlineSeconds": deadline_seconds}


def promotion_evidence(conn):
    """Sol promotion gate, from recorded runs only -- never faked.

    Gate: >=2 distinct real quarter pairs AND >=2 scheduled
    candidates over distinct evidence slices, every counted run's
    ledger reconciling. Manual runs count as quarter-pair evidence
    (the pair is real regardless of who ran it) but never as
    scheduled candidates.
    """
    pairs, candidates, runs = set(), set(), 0
    for r in conn.execute(
            "SELECT kind, period_of_report, prior_period_of_report, "
            "cutoff_at, summary_json FROM i_shadow_runs "
            "WHERE version=?", (I_VERSION,)):
        summary = json.loads(r["summary_json"])
        if not (summary.get("ledger") or {}).get("reconciles"):
            continue
        runs += 1
        if r["prior_period_of_report"]:
            pairs.add((r["prior_period_of_report"],
                       r["period_of_report"]))
        if r["kind"] == "scheduled_candidate":
            candidates.add((r["period_of_report"],
                            r["prior_period_of_report"],
                            r["cutoff_at"]))
    gate_met = len(pairs) >= 2 and len(candidates) >= 2
    return {
        "quarterPairs": sorted(map(list, pairs)),
        "quarterPairsRequired": 2,
        "scheduledCandidates": len(candidates),
        "scheduledCandidatesRequired": 2,
        "reconcilingRuns": runs,
        "gateMet": gate_met,
        "mode": mode_from_env(),
        "promoted": bool(gate_met and mode_from_env() == "enforced"),
        "enforced": mode_from_env() == "enforced",
        "enforcementProvenance": ("Karlos-directed 2026-12-22; "
                                  "promotion gate unmet"
                                  if mode_from_env() == "enforced"
                                  and not gate_met else None),
        "note": "scheduled candidates are counted only from runs "
                "recorded with kind=scheduled_candidate over "
                "distinct evidence slices; none are fabricated",
    }


def read_i_shadow(conn, deadline_seconds=10.0, expected=518,
                  run_id=None):
    """Deadline-bounded read of the pinned run. Never scans
    holdings_13f; no pinned run is honest ``unavailable``."""
    with _Deadline(conn, deadline_seconds) as dl:
        try:
            if run_id:
                run = conn.execute(
                    "SELECT * FROM i_shadow_runs WHERE run_id=?",
                    (run_id,)).fetchone()
            else:
                run = conn.execute(
                    "SELECT * FROM i_shadow_runs WHERE version=? "
                    "ORDER BY period_of_report DESC, cutoff_at DESC, "
                    "computed_at DESC LIMIT 1",
                    (I_VERSION,)).fetchone()
            if run is None:
                return {"status": "unavailable",
                        "reason": "i_shadow_not_materialized",
                        "hint": "run i-materialize (offline) first; "
                                "i-shadow never scans holdings_13f",
                        "source": "pinned_aggregate",
                        "scannedHoldingsRows": 0,
                        "elapsedMs": dl.elapsed_ms,
                        "deadlineSeconds": deadline_seconds,
                        "promotionGate": promotion_evidence(conn)}
            rows = [dict(r) for r in conn.execute(
                "SELECT security_id, symbol, outcome, reason, h0, h1, "
                "delta, required_gain FROM i_shadow_results "
                "WHERE run_id=? ORDER BY symbol", (run["run_id"],))]
            dl.check()
            summary = json.loads(run["summary_json"])
            ledger = ledger_for_rows(rows, expected=expected)
            return {
                "status": "ok", "runId": run["run_id"],
                "version": run["version"], "kind": run["kind"],
                "mode": mode_from_env(),
                "periodOfReport": run["period_of_report"],
                "priorPeriodOfReport":
                    run["prior_period_of_report"] or None,
                "cutoffAt": _iso(run["cutoff_at"]),
                "materializedAt": _iso(run["computed_at"]),
                "comparablePanelManagers":
                    summary.get("comparablePanelManagers"),
                "cohortReference": summary.get("cohortReference"),
                "ledger": ledger,
                "unknowns": [{"symbol": r["symbol"],
                              "reason": r["reason"]}
                             for r in rows
                             if r["outcome"] == UNKNOWN],
                "source": "pinned_aggregate",
                "scannedHoldingsRows": 0,
                "elapsedMs": dl.elapsed_ms,
                "deadlineSeconds": deadline_seconds,
                "promotionGate": promotion_evidence(conn),
            }
        except (sqlite3.OperationalError, DeadlineExceeded):
            if dl.exceeded:
                return {"status": "deadline_exceeded",
                        "reason": f"exceeded {deadline_seconds}s "
                                  "deadline",
                        "source": "pinned_aggregate",
                        "scannedHoldingsRows": 0,
                        "elapsedMs": dl.elapsed_ms,
                        "deadlineSeconds": deadline_seconds}
            raise
