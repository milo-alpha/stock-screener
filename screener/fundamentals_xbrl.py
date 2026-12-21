"""SEC XBRL fundamentals precompute (Sol Phase 5).

Facts are stored point-in-time (filed_at is the knowability clock;
period end is the observation clock -- never conflated). Ingesting new
or changed facts marks the issuer dirty; a worker recomputes the view
for the whole dirty queue, so reads serve a precomputed envelope and
never fetch upstream. A dirty issuer's existing view is served stale,
labelled, until recomputed.

TTM construction, in preference order, each labelled in provenance:
1. four standalone quarters (explicit, or derived YTD-minus-prior-YTD
   within one fiscal year -- derivation is disclosed per quarter);
2. annual + current YTD - prior-year same YTD;
3. latest annual alone, labelled annual_not_ttm.
YTD facts are never added to standalone quarters. Note the CAN SLIM C
rule in screener/edgar.py still uses disclosed single quarters only
(no Q4 subtraction) -- derived quarters here feed descriptive
fundamentals, not that rule.

Same-period facts: latest filed <= cutoff wins; conflicting values at
the same latest filed timestamp mark the period conflicted and it is
excluded (unknown, not guessed), matching screener/edgar.py.
"""
import hashlib
import json
from datetime import date, datetime, timezone

from .edgar_archive import _date, _epoch
from .storage.envelopes import coverage, make_envelope

# metric -> (concept fallbacks in preference order, unit, kind)
CONCEPTS = {
    "revenue": (["RevenueFromContractWithCustomerExcludingAssessedTax",
                 "Revenues", "SalesRevenueNet"], "USD", "duration"),
    "grossProfit": (["GrossProfit"], "USD", "duration"),
    "operatingIncome": (["OperatingIncomeLoss"], "USD", "duration"),
    "netIncome": (["NetIncomeLoss", "ProfitLoss"], "USD", "duration"),
    "epsDiluted": (["EarningsPerShareDiluted"], "USD/shares", "duration"),
    "ocf": (["NetCashProvidedByUsedInOperatingActivities"], "USD",
            "duration"),
    "capex": (["PaymentsToAcquirePropertyPlantAndEquipment"], "USD",
              "duration"),
    "cash": (["CashAndCashEquivalentsAtCarryingValue"], "USD", "instant"),
    "assetsCurrent": (["AssetsCurrent"], "USD", "instant"),
    "liabilitiesCurrent": (["LiabilitiesCurrent"], "USD", "instant"),
    "equity": (["StockholdersEquity",
                "StockholdersEquityIncludingPortionAttributableTo"
                "NoncontrollingInterest"], "USD", "instant"),
    "assets": (["Assets"], "USD", "instant"),
    "liabilities": (["Liabilities"], "USD", "instant"),
    "longTermDebt": (["LongTermDebt", "LongTermDebtNoncurrent"], "USD",
                     "instant"),
}
TTM_METRICS = ("revenue", "grossProfit", "operatingIncome", "netIncome",
               "epsDiluted", "ocf", "capex")


def _d(s):
    return date.fromisoformat(str(s)[:10])


class FundamentalsStore:
    def __init__(self, conn, clock):
        self.conn = conn
        self.clock = clock

    # -------------------------------------------------------------- ingest
    def ingest_companyfacts(self, cik, payload):
        """Store curated us-gaap facts from a companyfacts payload.

        Returns {factsSeen, factsNew, dirty}. Only CONCEPTS are kept;
        unsupported/custom taxonomy facts stay unavailable, not invented.
        """
        wanted = {}
        for metric, (concepts, unit, _kind) in CONCEPTS.items():
            for concept in concepts:
                wanted[concept] = unit
        gaap = (payload or {}).get("facts", {}).get("us-gaap", {})
        seen = new = 0
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            for concept, unit in wanted.items():
                for fact in gaap.get(concept, {}).get("units", {}).get(unit, []):
                    if fact.get("val") is None or not fact.get("end") \
                            or not fact.get("filed"):
                        continue
                    seen += 1
                    cur = self.conn.execute(
                        "INSERT OR IGNORE INTO xbrl_facts VALUES "
                        "(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (cik, "us-gaap", concept, unit,
                         fact.get("start") or "", fact["end"],
                         float(fact["val"]), fact.get("accn") or "",
                         fact.get("form"), fact.get("fp"), fact.get("fy"),
                         _epoch(fact["filed"]), fact.get("frame")))
                    new += cur.rowcount
            if new:
                self._mark_dirty(cik, "new_xbrl_facts")
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise
        return {"factsSeen": seen, "factsNew": new, "dirty": bool(new)}

    def ingest_eps_facts(self, cik, facts):
        """Adapter for the existing per-symbol EPS cache shape."""
        payload = {"facts": {"us-gaap": {"EarningsPerShareDiluted":
                   {"units": {"USD/shares": facts or []}}}}}
        return self.ingest_companyfacts(cik, payload)

    # ---------------------------------------------------------- dirty queue
    def _mark_dirty(self, cik, reason):
        self.conn.execute(
            "INSERT INTO fundamentals_dirty VALUES (?,?,?,0,NULL) "
            "ON CONFLICT(issuer_cik) DO UPDATE SET reason=excluded.reason,"
            "enqueued_at=excluded.enqueued_at",
            (cik, reason, self.clock()))

    def mark_dirty(self, cik, reason="manual"):
        self._mark_dirty(cik, reason)

    def enqueue_all(self, ciks, reason="precompute"):
        for cik in ciks:
            self._mark_dirty(int(cik), reason)
        return len(list(ciks)) if not isinstance(ciks, list) else len(ciks)

    def dirty(self):
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM fundamentals_dirty ORDER BY enqueued_at")]

    def process_dirty(self, limit=None, cutoff=None):
        """Recompute views for queued issuers; failures stay queued."""
        cutoff = self.clock() if cutoff is None else _epoch(cutoff)
        queue = self.dirty()
        if limit:
            queue = queue[:limit]
        done, failed = [], []
        for item in queue:
            cik = item["issuer_cik"]
            try:
                view = self.compute(cik, cutoff)
                payload = json.dumps(view, ensure_ascii=False, sort_keys=True)
                self.conn.execute(
                    "INSERT INTO fundamentals_views VALUES (?,?,?,?,?) "
                    "ON CONFLICT(issuer_cik) DO UPDATE SET "
                    "cutoff_at=excluded.cutoff_at,"
                    "computed_at=excluded.computed_at,"
                    "input_hash=excluded.input_hash,"
                    "payload_json=excluded.payload_json",
                    (cik, cutoff, self.clock(),
                     hashlib.sha256(payload.encode()).hexdigest(), payload))
                self.conn.execute(
                    "DELETE FROM fundamentals_dirty WHERE issuer_cik=?",
                    (cik,))
                done.append(cik)
            except Exception as exc:
                self.conn.execute(
                    "UPDATE fundamentals_dirty SET attempts=attempts+1,"
                    "last_error=? WHERE issuer_cik=?",
                    (f"{type(exc).__name__}: {exc}", cik))
                failed.append(cik)
        return {"processed": done, "failed": failed,
                "remaining": len(self.dirty())}

    # ---------------------------------------------------------------- read
    def read(self, cik, security_id=None):
        """Precomputed envelope; never fetches. Dirty view = stale."""
        row = self.conn.execute(
            "SELECT * FROM fundamentals_views WHERE issuer_cik=?",
            (cik,)).fetchone()
        is_dirty = self.conn.execute(
            "SELECT 1 FROM fundamentals_dirty WHERE issuer_cik=?",
            (cik,)).fetchone() is not None
        if row is None:
            has_facts = self.conn.execute(
                "SELECT 1 FROM xbrl_facts WHERE issuer_cik=? LIMIT 1",
                (cik,)).fetchone() is not None
            return make_envelope(
                "sec_fundamentals",
                "pending" if has_facts or is_dirty else "unavailable",
                source="SEC EDGAR XBRL companyfacts",
                reason="awaiting_precompute" if has_facts or is_dirty
                       else "no_xbrl_facts",
                security_id=security_id)
        data = json.loads(row["payload_json"])
        return make_envelope(
            "sec_fundamentals", "stale" if is_dirty else "fresh",
            data=data, source="SEC EDGAR XBRL companyfacts",
            observed_at=data.get("latestPeriodEnd"),
            computed_at=row["computed_at"],
            coverage=coverage(
                expected=len(data["metrics"]),
                actual=sum(1 for m in data["metrics"].values()
                           if m.get("value") is not None),
                complete_through=_date(row["cutoff_at"])),
            reason="newer_facts_pending_recompute" if is_dirty else None,
            security_id=security_id)

    # ------------------------------------------------------------- compute
    def _facts(self, cik, concept, unit, cutoff):
        rows = [dict(r) for r in self.conn.execute(
            "SELECT * FROM xbrl_facts WHERE issuer_cik=? AND concept=? "
            "AND unit=? AND filed_at<=? ORDER BY period_end,filed_at",
            (cik, concept, unit, cutoff))]
        by_period = {}
        for r in rows:
            by_period.setdefault((r["period_start"], r["period_end"]),
                                 []).append(r)
        out = []
        for (start, end), group in by_period.items():
            latest_filed = max(r["filed_at"] for r in group)
            latest = [r for r in group if r["filed_at"] == latest_filed]
            vals = {r["val"] for r in latest}
            base = dict(latest[0])
            base["start"] = start or None
            base["end"] = end
            base["conflict"] = len(vals) > 1
            base["val"] = None if base["conflict"] else latest[0]["val"]
            out.append(base)
        return sorted(out, key=lambda f: f["end"])

    def _concept_facts(self, cik, metric, cutoff):
        concepts, unit, kind = CONCEPTS[metric]
        best = None
        for concept in concepts:
            facts = [f for f in self._facts(cik, concept, unit, cutoff)
                     if not f["conflict"]]
            if not facts:
                continue
            latest_end = facts[-1]["end"]
            if best is None or latest_end > best[1][-1]["end"]:
                best = (concept, facts)
        return best if best else (None, [])

    @staticmethod
    def _days(f):
        if not f.get("start"):
            return None
        return (_d(f["end"]) - _d(f["start"])).days

    def _standalone_quarters(self, facts):
        """Explicit quarters + disclosed YTD-subtraction derivations."""
        quarters = {}
        for f in facts:
            d = self._days(f)
            if d is not None and 60 <= d <= 120:
                quarters[f["end"]] = {**f, "derived": False}
        # YTD chain within a fiscal year: 6m-Q1, 9m-6m, annual-9m.
        ytd = [f for f in facts
               if (d := self._days(f)) is not None and d > 120]
        for f in sorted(ytd, key=lambda x: x["end"]):
            if f["end"] in quarters:
                continue
            priors = [p for p in facts
                      if p["start"] == f["start"] and p["end"] < f["end"]
                      and self._days(p) is not None]
            if not priors:
                continue
            prior = max(priors, key=lambda p: p["end"])
            # Prior must itself be a clean prefix (quarter or YTD).
            if not (60 <= self._days(prior) <= 120
                    or self._days(prior) > 120):
                continue
            gap = (_d(f["end"]) - _d(prior["end"])).days
            if 60 <= gap <= 120:
                quarters[f["end"]] = {
                    **f, "val": f["val"] - prior["val"], "derived": True,
                    "derivedFrom": [prior["accession"], f["accession"]]}
        return [quarters[k] for k in sorted(quarters)]

    def _ttm(self, facts):
        """(value, method, provenance facts) or (None, reason, [])."""
        if not facts:
            return None, "no_facts", []
        quarters = self._standalone_quarters(facts)
        if len(quarters) >= 4:
            last4 = quarters[-4:]
            gaps = [(_d(b["end"]) - _d(a["end"])).days
                    for a, b in zip(last4, last4[1:])]
            if all(60 <= g <= 120 for g in gaps):
                return (sum(q["val"] for q in last4),
                        "four_standalone_quarters", last4)
        annuals = [f for f in facts
                   if (d := self._days(f)) is not None and 330 <= d <= 400]
        ytds = [f for f in facts
                if (d := self._days(f)) is not None and 120 < d < 330]
        if annuals and ytds:
            annual, ytd = annuals[-1], ytds[-1]
            if ytd["end"] > annual["end"]:
                priors = [p for p in ytds
                          if 300 <= (_d(ytd["end"]) - _d(p["end"])).days <= 430
                          and abs(self._days(p) - self._days(ytd)) <= 15]
                if priors:
                    prior = priors[-1]
                    return (annual["val"] + ytd["val"] - prior["val"],
                            "annual_plus_ytd_minus_prior_ytd",
                            [annual, ytd, prior])
        if annuals and (not quarters or annuals[-1]["end"] >= quarters[-1]["end"]):
            return annuals[-1]["val"], "annual_not_ttm", [annuals[-1]]
        return None, "insufficient_periods_for_ttm", []

    @staticmethod
    def _prov(concept, facts, method=None):
        return {"concept": concept, "method": method,
                "periods": [{"start": f.get("start"), "end": f["end"],
                             "accession": f.get("accession"),
                             "form": f.get("form"),
                             "filedAt": _date(f["filed_at"]),
                             "derived": bool(f.get("derived"))}
                            for f in facts]}

    def compute(self, cik, cutoff=None):
        cutoff = self.clock() if cutoff is None else _epoch(cutoff)
        metrics, latest_end = {}, None
        ttm_values = {}
        for metric in TTM_METRICS:
            concept, facts = self._concept_facts(cik, metric, cutoff)
            value, method, used = self._ttm(facts)
            ttm_values[metric] = value
            metrics[metric + "Ttm"] = {
                "value": value,
                "provenance": self._prov(concept, used, method)}
            if used:
                latest_end = max(latest_end or "", used[-1]["end"])
            # Latest standalone quarter + YoY (descriptive).
            quarters = self._standalone_quarters(facts)
            if quarters:
                latest = quarters[-1]
                priors = [q for q in quarters[:-1]
                          if 300 <= (_d(latest["end"]) - _d(q["end"])).days
                          <= 430]
                yoy = None
                if priors and priors[-1]["val"] not in (None, 0):
                    yoy = latest["val"] / priors[-1]["val"] - 1
                metrics[metric + "Quarter"] = {
                    "value": latest["val"], "end": latest["end"],
                    "yoy": yoy, "derived": bool(latest.get("derived")),
                    "provenance": self._prov(concept, [latest],
                                             "standalone_quarter")}
        if ttm_values.get("ocf") is not None \
                and ttm_values.get("capex") is not None:
            metrics["fcfTtm"] = {"value": ttm_values["ocf"]
                                 - ttm_values["capex"],
                                 "provenance": {"method": "ocf_ttm-capex_ttm"}}
        rev = ttm_values.get("revenue")
        for name, num in (("grossMarginTtm", "grossProfit"),
                          ("operatingMarginTtm", "operatingIncome"),
                          ("netMarginTtm", "netIncome")):
            if rev and ttm_values.get(num) is not None:
                metrics[name] = {"value": ttm_values[num] / rev,
                                 "provenance": {"method": f"{num}_ttm/revenue_ttm"}}
        instants = {}
        for metric in CONCEPTS:
            if CONCEPTS[metric][2] != "instant":
                continue
            concept, facts = self._concept_facts(cik, metric, cutoff)
            usable = [f for f in facts if not f.get("start")]
            if usable:
                latest = usable[-1]
                instants[metric] = latest
                metrics[metric] = {
                    "value": latest["val"], "end": latest["end"],
                    "provenance": self._prov(concept, [latest], "instant")}
                latest_end = max(latest_end or "", latest["end"])
            else:
                metrics[metric] = {"value": None,
                                   "provenance": self._prov(concept, [],
                                                            "no_facts")}
        ac, lc = instants.get("assetsCurrent"), instants.get("liabilitiesCurrent")
        if ac and lc and lc["val"] \
                and abs((_d(ac["end"]) - _d(lc["end"])).days) <= 45:
            metrics["currentRatio"] = {
                "value": ac["val"] / lc["val"],
                "provenance": {"method": "assetsCurrent/liabilitiesCurrent",
                               "ends": [ac["end"], lc["end"]]}}
        equity_facts_concept, equity_facts = self._concept_facts(
            cik, "equity", cutoff)
        equity_instants = [f for f in equity_facts if not f.get("start")]
        if ttm_values.get("netIncome") is not None and len(equity_instants) >= 2:
            latest_eq = equity_instants[-1]
            priors = [f for f in equity_instants[:-1]
                      if 300 <= (_d(latest_eq["end"]) - _d(f["end"])).days
                      <= 430]
            if priors:
                avg = (latest_eq["val"] + priors[-1]["val"]) / 2
                if avg:
                    metrics["roeTtm"] = {
                        "value": ttm_values["netIncome"] / avg,
                        "provenance": self._prov(
                            equity_facts_concept,
                            [priors[-1], latest_eq],
                            "netIncome_ttm/avg_equity")}
        return {"issuerCik": cik, "cutoffAt": _date(cutoff),
                "latestPeriodEnd": latest_end, "metrics": metrics,
                "basis": "SEC XBRL us-gaap; filed_at<=cutoff; derived "
                         "quarters disclosed; descriptive, not a rule pass"}
