"""Pinned descriptive features (Sol Phase 6).

Two filing-derived features, computed point-in-time at a cutoff and
pinned into a screener release so the evidence a screen showed can be
replayed exactly, even after later filings/amendments arrive:

- ``sec13f_qoq_broadening`` -- comparable-panel 13F manager count
  QoQ delta > 0 (Sol's descriptive sponsorship metric). Manager
  count, never reported share sums (outlier-polluted, measured
  2026-12-19). Past-quarter holdings, 45d lag, never current
  ownership.
- ``form4_insider_buying_90d`` -- distinct insider purchasers
  (code P, non-derivative) in the trailing 90d at/above a stated
  threshold. Insider proxy only, never institutional sponsorship.

Outcomes are three-valued (pass/fail/unknown) with coverage-aware
semantics: positive evidence can pass on incomplete coverage, but
absence only fails when a coverage watermark proves completeness;
missing mapping, quarantined amendments, a too-small comparable
panel, or a corporate-action-sized delta are ``unknown``, never
guessed. Since 2026-12-22 the pinned set also carries
``i.public_13f_broadening.v1`` (institutional.evaluate_i) in shadow
mode by default: computed and pinned, but CAN SLIM I stays
enforced by default since 2026-12-22 (Karlos-directed;
promotion gate unmet at enforcement, labelled in outputs). Ownership-%/top-1 are nullable diagnostics, never gates.

A pinned set is content-addressed (cutoff + config + evidence) and
immutable in SQLite; publishing a release binds release -> set.
Reads never fetch: everything comes from the Phase 4 archive.
"""
import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from .edgar_archive import EdgarArchive, _date, _epoch
from .institutional import KEY_I, evaluate_i, ledger_for_rows, mode_from_env
from . import rules as _rules
from .storage.envelopes import coverage as coverage_dict
from .storage.securities import SecurityRegistry

FEATURE_VERSION = "muse.pinned_features.v1"
KEY_13F = "sec13f_qoq_broadening"
KEY_FORM4 = "form4_insider_buying_90d"
NA = "not_applicable"
PASS, FAIL, UNKNOWN = "pass", "fail", "unknown"


@dataclass(frozen=True)
class FeatureConfig:
    # Comparable panel must be at least this large before a QoQ delta
    # is evidence at all (bulk panel is ~8,698 managers; fixtures
    # override). Provisional, disclosed in every feature payload.
    min_panel_managers: int = 100
    # Unknown-semantics amendments quarantine their manager-period;
    # if too much of the quarter is quarantined the delta is unknown.
    max_quarantine_ratio: float = 0.10
    # Rename/CUSIP-change artifacts (XOM +3,807 measured) look like a
    # delta that is ~the whole current holder base appearing at once.
    artifact_min_abs_delta: int = 100
    artifact_dominance: float = 0.90
    form4_window_days: int = 90
    form4_min_purchase_owners: int = 2
    # I v1 mode: off|shadow|enforced (env I_V1_MODE, default enforced)
    i_mode: str = field(default_factory=mode_from_env)
    i_diagnostics: bool = True


def aggregate_all(outcomes):
    """Kleene AND over three-valued outcomes (fail dominates)."""
    states = list(outcomes)
    if FAIL in states:
        return FAIL
    if states and all(s == PASS for s in states):
        return PASS
    return UNKNOWN


def _canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode()


class PinnedFeatureEngine:
    def __init__(self, conn, clock, archive=None, config=None):
        self.conn = conn
        self.clock = clock
        self.archive = archive or EdgarArchive(conn, clock)
        self.registry = SecurityRegistry(conn, clock)
        self.config = config or FeatureConfig()
        self._panel_cache = {}

    # ---------------------------------------------------------- periods
    def latest_periods(self, cutoff):
        """(current, prior) 13F report periods knowable at cutoff."""
        rows = [r[0] for r in self.conn.execute(
            "SELECT DISTINCT period_of_report FROM edgar_filings "
            "WHERE form LIKE '13F%' AND parse_status='parsed' "
            "AND filed_at<=? AND period_of_report IS NOT NULL "
            "AND period_of_report<=? ORDER BY period_of_report DESC",
            (cutoff, _date(cutoff)))]
        return (rows[0] if rows else None,
                rows[1] if len(rows) > 1 else None)

    # ------------------------------------------------------------- batch
    def _panel(self, cutoff, cusips=None, figis=None):
        """Effective 13F holder sets per CUSIP/FIGI, computed once.

        holdings_13f_view() per security would rebuild the effective
        manager set 518 times; here it is built once per period and
        inverted to identifier -> {manager_cik}. ``cusips``/``figis``
        scope the inversion to the requested securities: since H0
        the normalized layer is market-wide (~8M rows), so inverting
        every CUSIP to publish 518 names would be pure waste. CUSIP
        is the 13F reporting key; FIGI is only queried for
        securities with no CUSIP (no figi index at market scale,
        and composite-vs-share-class FIGI mismatches were measured
        2026-12-19). Unscoped (both None) keeps the old behaviour
        for small archives/tests.
        """
        current, prior = self.latest_periods(cutoff)
        # Panel build streams ~1.6M distinct holder pairs; cache per
        # (cutoff, ledger state) so API detail reads in one process
        # do not rebuild it per security. A new filing changes the
        # ledger key and invalidates naturally.
        ledger = self.conn.execute(
            "SELECT COUNT(*),COALESCE(MAX(filed_at),0),"
            "COALESCE(MAX(updated_at),0) FROM edgar_filings "
            "WHERE form LIKE '13F%' AND parse_status='parsed' "
            "AND filed_at<=?", (cutoff,)).fetchone()
        scope_key = (frozenset(cusips) if cusips is not None else None,
                     frozenset(figis) if figis is not None else None)
        cache_key = (current, prior, tuple(ledger), scope_key)
        if cache_key in self._panel_cache:
            return self._panel_cache[cache_key]
        out = {"currentPeriod": current, "priorPeriod": prior,
               "cutoff": cutoff}
        for label, period in (("current", current), ("prior", prior)):
            if period is None:
                out[label] = None
                continue
            accessions, quarantined, notices = \
                self.archive.effective_accessions(period, cutoff)
            by_cusip, by_figi = {}, {}
            accs = [a for group in accessions.values() for a in group]
            effective_accs = {a for group in accessions.values()
                              for a in group}
            # Distinct (identifier, manager) streamed from SQL: the
            # bulk archive holds ~1M universe rows per period, so
            # materialising holding dicts (the old _effective_13f
            # path) is not viable at panel scale. Long SH, no
            # options, shares > 0 -- same scope as the verified
            # 2026-12-19 prototype/panel counts.
            qualifying = ("(put_call IS NULL OR put_call='') AND "
                          "COALESCE(share_type,'SH')='SH' AND "
                          "COALESCE(shares,0)>0")
            if cusips is None and figis is None:
                for i in range(0, len(accs), 5000):
                    chunk = accs[i:i + 5000]
                    marks = ",".join("?" * len(chunk))
                    for cusip, figi, manager in self.conn.execute(
                            "SELECT DISTINCT cusip,figi,manager_cik "
                            "FROM holdings_13f WHERE accession IN "
                            f"({marks}) AND {qualifying}", chunk):
                        if cusip:
                            by_cusip.setdefault(cusip, set()).add(manager)
                        if figi:
                            by_figi.setdefault(figi, set()).add(manager)
            else:
                # Scoped: drive off the (cusip, period) index for
                # the requested names only, then keep rows whose
                # accession is effective at the cutoff.
                for column, values in (("cusip", cusips),
                                       ("figi", figis)):
                    values = sorted(values or ())
                    for i in range(0, len(values), 500):
                        chunk = values[i:i + 500]
                        marks = ",".join("?" * len(chunk))
                        for cusip, figi, manager, acc in \
                                self.conn.execute(
                                    "SELECT cusip,figi,manager_cik,"
                                    "accession FROM holdings_13f "
                                    f"WHERE period_of_report=? AND "
                                    f"{column} IN ({marks}) AND "
                                    f"{qualifying}",
                                    [period, *chunk]):
                            if acc not in effective_accs:
                                continue
                            if cusip:
                                by_cusip.setdefault(
                                    cusip, set()).add(manager)
                            if figi:
                                by_figi.setdefault(
                                    figi, set()).add(manager)
            out[label] = {"effective": set(accessions),
                          "quarantined": quarantined,
                          "notices": notices,
                          "byCusip": by_cusip, "byFigi": by_figi}
        self._panel_cache = {cache_key: out}
        return out

    @staticmethod
    def _holders(panel_side, cusips, figis):
        # CUSIP is the 13F reporting key and the H1 aggregate key:
        # when a CUSIP mapping exists it alone decides holders, so
        # feature evidence and the per-CUSIP aggregate agree exactly
        # (FIGI union added +1 manager on 14/518 names, measured
        # 2026-12-21). FIGI is the fallback for CUSIP-less names.
        holders = set()
        if cusips:
            for c in cusips:
                holders |= panel_side["byCusip"].get(c, set())
            return holders
        for f in figis:
            holders |= panel_side["byFigi"].get(f, set())
        return holders

    def _feature_13f(self, security, panel):
        cfg = self.config
        base = {"key": KEY_13F, "version": FEATURE_VERSION,
                "descriptiveOnly": True,
                "canSlimI": "unknown_non_blocking",
                "threshold": "comparable-panel manager delta > 0"}
        # Historical CUSIP/FIGI count for period matching (renamed
        # securities were reported under the old identifier); the
        # no-mapping unknown only fires when neither ever existed.
        cusips = {i["id_value"] for i in security["identifiers"]
                  if i["id_type"] == "cusip"}
        figis = {i["id_value"] for i in security["identifiers"]
                 if i["id_type"] == "figi"}
        if not cusips and not figis:
            return {**base, "outcome": UNKNOWN, "value": None,
                    "reason": "no_cusip_figi_mapping",
                    "coverage": coverage_dict(expected=1, actual=0),
                    "evidence": {"cusips": [], "figis": []}}
        if panel["current"] is None or panel["prior"] is None:
            return {**base, "outcome": UNKNOWN, "value": None,
                    "reason": "insufficient_13f_periods",
                    "coverage": coverage_dict(
                        expected=2,
                        actual=sum(p is not None for p in
                                   (panel["current"], panel["prior"]))),
                    "evidence": {"currentPeriod": panel["currentPeriod"],
                                 "priorPeriod": panel["priorPeriod"]}}
        cur, pri = panel["current"], panel["prior"]
        holders = self._holders(cur, cusips, figis)
        prior_holders = self._holders(pri, cusips, figis)
        panel_managers = cur["effective"] & pri["effective"]
        panel_cur = panel_managers & holders
        panel_pri = panel_managers & prior_holders
        delta = len(panel_cur) - len(panel_pri)
        quarantined = len(set(cur["quarantined"]) | set(pri["quarantined"]))
        denom = len(panel_managers) + quarantined
        q_ratio = quarantined / denom if denom else 1.0
        evidence = {
            "periodOfReport": panel["currentPeriod"],
            "priorPeriodOfReport": panel["priorPeriod"],
            "managerCount": len(holders),
            "priorManagerCount": len(prior_holders),
            "comparablePanelManagers": len(panel_managers),
            "panelManagerCount": len(panel_cur),
            "panelPriorManagerCount": len(panel_pri),
            "panelDelta": delta,
            "managersReported": len(cur["effective"]),
            "priorManagersReported": len(pri["effective"]),
            "managersQuarantined": quarantined,
            "quarantineRatio": round(q_ratio, 6),
            "cusips": sorted(cusips), "figis": sorted(figis),
            "source": "SEC EDGAR Form 13F (bulk/filings)",
            "note": "past-quarter holdings (45d lag); manager count "
                    "primary, share sums not used",
        }
        cov = coverage_dict(expected=len(panel_managers),
                            actual=len(panel_managers),
                            complete_through=_date(panel["cutoff"]))
        if len(panel_managers) < cfg.min_panel_managers:
            outcome, reason = UNKNOWN, "comparable_panel_too_small"
        elif q_ratio > cfg.max_quarantine_ratio:
            outcome, reason = UNKNOWN, "amendment_quarantine_too_large"
        elif abs(delta) >= cfg.artifact_min_abs_delta and abs(delta) > \
                cfg.artifact_dominance * max(len(panel_cur),
                                             len(panel_pri), 1):
            # Whole holder base appearing/vanishing at once is a
            # rename/CUSIP-change signature, not sponsorship change.
            outcome, reason = UNKNOWN, \
                "possible_corporate_action_artifact"
        else:
            outcome = PASS if delta > 0 else FAIL
            reason = None
        return {**base, "outcome": outcome, "value": delta,
                "reason": reason, "coverage": cov, "evidence": evidence}

    def _feature_i(self, security, panel, f13):
        """I v1 from the same comparable-panel evidence as KEY_13F.

        Evidence gates (mapping/periods/panel/quarantine/artifact)
        propagate as unknown with the same reason -- VYLR/XOM reach
        unknown via general rules, never hardcoded tickers.
        """
        ev = f13.get("evidence") or {}
        mode = self.config.i_mode
        gate_reason = f13["reason"] if f13["outcome"] == UNKNOWN else None
        result = evaluate_i(
            h0=ev.get("panelPriorManagerCount"),
            h1=ev.get("panelManagerCount"),
            cohort_resolved=ev.get("comparablePanelManagers"),
            cohort_reference=max(ev.get("managersReported") or 0,
                                 ev.get("priorManagersReported") or 0)
            or None,
            evidence_reason=gate_reason,
            diagnostics_enabled=self.config.i_diagnostics)
        if mode == "off":
            outcome, reason = UNKNOWN, "i_v1_off"
        else:
            outcome, reason = result["outcome"], result["reason"]
        return {"key": KEY_I, "version": result["version"],
                "descriptiveOnly": mode != "enforced",
                "canSlimI": ("enforced" if mode == "enforced"
                             else "unknown_non_blocking_shadow"),
                "mode": mode,
                "threshold": "H1>=20 and H1-H0>=max(5,ceil(5% H0)) "
                             "on comparable cohort (>=95% resolution)",
                "outcome": outcome, "value": result["delta"],
                "reason": reason, "coverage": f13["coverage"],
                "evidence": {**ev, "h0": result["h0"],
                             "h1": result["h1"],
                             "requiredGain": result["requiredGain"],
                             "cohortResolved": result["cohortResolved"],
                             "cohortReference": result["cohortReference"],
                             "diagnostics": result["diagnostics"],
                             "shadowOutcome": result["outcome"]}}

    def _feature_form4(self, security, cutoff):
        cfg = self.config
        base = {"key": KEY_FORM4, "version": FEATURE_VERSION,
                "descriptiveOnly": True, "insiderProxy": True,
                "threshold": f">= {cfg.form4_min_purchase_owners} "
                             f"distinct purchasers (code P) in "
                             f"{cfg.form4_window_days}d"}
        cik = security.get("issuer_cik")
        if not cik:
            return {**base, "outcome": UNKNOWN, "value": None,
                    "reason": "no_issuer_cik",
                    "coverage": coverage_dict(expected=1, actual=0),
                    "evidence": {}}
        env = self.archive.form4_view(
            cik, window_days=cfg.form4_window_days, cutoff=cutoff,
            security_id=security["security_id"])
        if env["data"] is None:  # absence without coverage proof
            return {**base, "outcome": UNKNOWN, "value": None,
                    "reason": env["reason"],
                    "coverage": env["coverage"],
                    "evidence": {"issuerCik": cik,
                                 "envelopeStatus": env["status"]}}
        data = env["data"]
        owners = data["purchases"]["owners"]
        if owners >= cfg.form4_min_purchase_owners:
            outcome, reason = PASS, None  # positive evidence stands
        elif data["coverageComplete"]:
            outcome, reason = FAIL, None
        else:
            outcome, reason = UNKNOWN, "discovery_coverage_incomplete"
        return {**base, "outcome": outcome, "value": owners,
                "reason": reason, "coverage": env["coverage"],
                "evidence": {**data, "envelopeStatus": env["status"]}}

    # ------------------------------------------------------------ compute
    def compute(self, rows, cutoff=None):
        """Features for scan rows [{symbol, securityId}] at cutoff.

        Returns (per_security, summary); per_security keyed by
        security_id. Rows without a registered security_id get
        unknown features keyed by symbol -- never dropped silently.
        """
        cutoff = self.clock() if cutoff is None else _epoch(cutoff)
        securities = {}
        scope_cusips, scope_figis = set(), set()
        for row in rows:
            sid = row.get("securityId")
            security = self.registry.get(sid) if sid else None
            securities[id(row)] = security
            if security:
                cus = {i["id_value"] for i in security["identifiers"]
                       if i["id_type"] == "cusip"}
                scope_cusips |= cus
                if not cus:  # FIGI fallback only without a CUSIP
                    scope_figis |= {
                        i["id_value"] for i in security["identifiers"]
                        if i["id_type"] == "figi"}
        panel = self._panel(cutoff, cusips=scope_cusips,
                            figis=scope_figis)
        per_security, summary = {}, {
            KEY_13F: {PASS: 0, FAIL: 0, UNKNOWN: 0},
            KEY_FORM4: {PASS: 0, FAIL: 0, UNKNOWN: 0},
            KEY_I: {PASS: 0, FAIL: 0, UNKNOWN: 0, NA: 0},
            "iMode": self.config.i_mode,
            "rows": len(rows), "mapped13f": 0,
            "currentPeriod": panel["currentPeriod"],
            "priorPeriod": panel["priorPeriod"],
            "cutoffAt": datetime.fromtimestamp(
                cutoff, timezone.utc).isoformat()}
        for row in rows:
            sid = row.get("securityId")
            security = securities[id(row)]
            if security is None:
                feats = {
                    k: {"key": k, "version": FEATURE_VERSION,
                        "descriptiveOnly": True, "outcome": UNKNOWN,
                        "value": None, "reason": "unregistered_security",
                        "coverage": coverage_dict(expected=1, actual=0),
                        "evidence": {"symbol": row.get("symbol")}}
                    for k in (KEY_13F, KEY_FORM4, KEY_I)}
                per_security[row.get("symbol")] = feats
            else:
                f13 = self._feature_13f(security, panel)
                feats = {KEY_13F: f13,
                         KEY_FORM4: self._feature_form4(security, cutoff),
                         KEY_I: self._feature_i(security, panel, f13)}
                per_security[sid] = feats
            for key, feat in feats.items():
                summary[key][feat["outcome"]] += 1
                if key == KEY_13F and feat["reason"] != \
                        "no_cusip_figi_mapping":
                    summary["mapped13f"] += 1
        summary["iLedger"] = ledger_for_rows(
            [f[KEY_I] for f in per_security.values()],
            expected=len(rows))
        return per_security, summary

    def compute_one(self, security_id, cutoff=None):
        security = self.registry.get(security_id)
        if security is None:
            return None
        per, _ = self.compute(
            [{"symbol": security.get("ticker"),
              "securityId": security_id}], cutoff=cutoff)
        return per[security_id]

    # ---------------------------------------------------------------- pin
    def pin(self, rows, cutoff=None):
        """Compute, persist immutably, attach to rows in place.

        Returns {featureSetId, summary}. Re-pinning identical
        evidence is idempotent; the set id is a content hash, so a
        changed filing at the same cutoff yields a different set
        rather than mutating history.
        """
        cutoff = self.clock() if cutoff is None else _epoch(cutoff)
        per_security, summary = self.compute(rows, cutoff=cutoff)
        digest = hashlib.sha256(_canonical({
            "version": FEATURE_VERSION, "cutoff": cutoff,
            "config": asdict(self.config),
            "features": per_security})).hexdigest()
        set_id = f"feat-{digest[:16]}"
        now = self.clock()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self.conn.execute(
                "INSERT OR IGNORE INTO pinned_feature_sets VALUES "
                "(?,?,?,?,?,?,?)",
                (set_id, FEATURE_VERSION, cutoff,
                 json.dumps(asdict(self.config)),
                 json.dumps(summary, ensure_ascii=False), digest, now))
            symbols = {r.get("securityId") or r.get("symbol"):
                       r.get("symbol") for r in rows}
            for sid, feats in per_security.items():
                for key, feat in feats.items():
                    self.conn.execute(
                        "INSERT OR IGNORE INTO pinned_features VALUES "
                        "(?,?,?,?,?,?,?,?,?)",
                        (set_id, sid, symbols.get(sid), key,
                         feat["outcome"], feat["reason"],
                         json.dumps(feat["value"]),
                         json.dumps(feat["evidence"], ensure_ascii=False),
                         json.dumps(feat["coverage"])))
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise
        for row in rows:
            feats = per_security[row.get("securityId") or row.get("symbol")]
            row["pinnedFeatures"] = {
                "featureSetId": set_id,
                "version": FEATURE_VERSION,
                "cutoffAt": summary["cutoffAt"],
                "features": feats}
            # Shadow/off: I status never changes (non-blocking).
            # Enforced: I outcome drives the rule + label/group.
            evidence = (row.get("can_slim") or {}).get("evidence")
            if isinstance(evidence, dict):
                f13, fi = feats[KEY_13F], feats[KEY_I]
                enforced = self.config.i_mode == "enforced"
                evidence["I"] = {
                    "status": fi["outcome"] if enforced else UNKNOWN,
                    "reason": (fi["reason"] if enforced
                               else "i_v1_shadow_not_promoted"),
                    "shadowOutcome": fi["evidence"].get("shadowOutcome"),
                    "mode": self.config.i_mode,
                    "pinnedFeature": {
                        "key": KEY_I, "outcome": fi["outcome"],
                        "panelDelta": fi["value"],
                        "reason": fi["reason"],
                        "featureSetId": set_id},
                    "descriptiveFeature": {
                        "key": KEY_13F, "outcome": f13["outcome"],
                        "panelDelta": f13["value"],
                        "reason": f13["reason"]}}
                if isinstance(row.get("can_slim"), dict):
                    # Engine emits the FINAL I/status/label/group
                    # (canonical rules.apply_i_outcome); consumers
                    # render it, never re-derive the gate. Shadow/
                    # off final I is unknown/non-blocking, labelled
                    # by mode -- the shadow outcome stays evidence.
                    _rules.apply_i_outcome(
                        row["can_slim"],
                        fi["outcome"] if enforced else UNKNOWN,
                        fi["reason"] if enforced
                        else "i_v1_shadow_not_promoted")
                    row["can_slim"]["iMode"] = self.config.i_mode
        return {"featureSetId": set_id, "summary": summary}

    def bind_release(self, release_id, feature_set_id):
        self.conn.execute(
            "INSERT INTO pinned_feature_releases VALUES (?,?,?) "
            "ON CONFLICT(release_id) DO UPDATE SET "
            "feature_set_id=excluded.feature_set_id, "
            "pinned_at=excluded.pinned_at",
            (release_id, feature_set_id, self.clock()))

    def for_release(self, release_id):
        row = self.conn.execute(
            "SELECT feature_set_id FROM pinned_feature_releases "
            "WHERE release_id=?", (release_id,)).fetchone()
        if row is None:
            return None
        set_id = row[0]
        meta = self.conn.execute(
            "SELECT * FROM pinned_feature_sets WHERE feature_set_id=?",
            (set_id,)).fetchone()
        feats = {}
        for r in self.conn.execute(
                "SELECT * FROM pinned_features WHERE feature_set_id=?",
                (set_id,)):
            feats.setdefault(r["security_id"], {})[r["feature_key"]] = {
                "outcome": r["outcome"], "reason": r["reason"],
                "symbol": r["symbol"],
                "value": json.loads(r["value_json"]),
                "evidence": json.loads(r["evidence_json"]),
                "coverage": json.loads(r["coverage_json"])}
        return {"featureSetId": set_id,
                "version": meta["feature_version"],
                "cutoffAt": datetime.fromtimestamp(
                    meta["cutoff_at"], timezone.utc).isoformat(),
                "summary": json.loads(meta["summary_json"]),
                "features": feats}
