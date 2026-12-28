"""EDGAR raw archive + accession ledger + 13F/Form 4 views (Sol Phase 4).

Three layers, per Sol: raw evidence (content-addressed bytes on disk,
SHA-256 verified on every read, append-only -- a changed payload for a
known accession is a new revision, never an overwrite), normalized
records (holdings_13f / form4_transactions keyed by accession), and
point-in-time views computed from filings with filed_at <= cutoff, so
tomorrow's amendment never rewrites yesterday's result.

Amendment semantics are never guessed: a 13F-HR/A must declare
restatement (replaces the manager-period holdings) or adds_new_holdings
(supplements); unknown type, or an amendment with no base filing,
quarantines that manager-period out of the effective view and is
reported in coverage. 13F is past-quarter holdings (45d lag): views
carry period + manager coverage and are never current ownership.
Reported share sums are polluted by outlier filings (measured
2026-12-19), so manager count is the primary aggregate; share sums are
labelled reported, not trusted.

Ingestion is transport-injected / offline: callers fetch through the
shared ProviderGate (SEC fair access) and hand bytes here. Nothing in
this module touches the network, and reads never fetch.
"""
import hashlib
import json
import os
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

from .storage.db import ROOT
from .storage.envelopes import coverage, make_envelope

PARSER_VERSION = "muse.edgar.v1"
DEFAULT_RAW_DIR = ROOT / "data" / "edgar_raw"
# 13F value switched from thousands of USD to USD for filings from
# 2023-01-03; older XML/bulk values are multiplied accordingly.
VALUE_USD_FROM = datetime(2023, 1, 3, tzinfo=timezone.utc).timestamp()


def _epoch(value):
    """ISO date/datetime or epoch -> epoch float (dates = UTC midnight)."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    if len(s) == 10:
        return datetime.fromisoformat(s).replace(
            tzinfo=timezone.utc).timestamp()
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _date(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).date().isoformat()


class ArchiveCorrupt(Exception):
    """Stored raw bytes do not hash to their content address."""


class RawArchive:
    """Content-addressed raw store: <dir>/<sha[:2]>/<sha256>."""

    def __init__(self, raw_dir=None):
        self.dir = Path(raw_dir) if raw_dir else DEFAULT_RAW_DIR

    def path_for(self, sha256):
        return self.dir / sha256[:2] / sha256

    def put(self, raw: bytes):
        sha = hashlib.sha256(raw).hexdigest()
        path = self.path_for(sha)
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(raw)
            os.replace(tmp, path)  # atomic; identical content dedupes
        return sha

    def get(self, sha256):
        raw = self.path_for(sha256).read_bytes()
        if hashlib.sha256(raw).hexdigest() != sha256:
            raise ArchiveCorrupt(f"raw object {sha256} failed SHA-256 check")
        return raw

    def verify(self, sha256):
        try:
            self.get(sha256)
            return True
        except (ArchiveCorrupt, FileNotFoundError):
            return False


# ------------------------------------------------------------------ parsers
def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _children(elem, name):
    return [c for c in elem if _local(c.tag) == name]


def _find(elem, *names):
    cur = elem
    for name in names:
        nxt = _children(cur, name)
        if not nxt:
            return None
        cur = nxt[0]
    return cur


def _text(elem, *names):
    node = _find(elem, *names) if names else elem
    if node is None or node.text is None:
        return None
    return node.text.strip() or None


def _num(elem, *names):
    t = _text(elem, *names)
    try:
        return float(t.replace(",", "")) if t is not None else None
    except ValueError:
        return None


def parse_13f_infotable_xml(raw: bytes, filed_at=None):
    """13F informationTable XML -> normalized holding row dicts."""
    root = ET.fromstring(raw)
    scale = 1.0 if (filed_at or 0) >= VALUE_USD_FROM else 1000.0
    rows = []
    for info in root.iter():
        if _local(info.tag) != "infoTable":
            continue
        value = _num(info, "value")
        rows.append({
            "cusip": (_text(info, "cusip") or "").upper() or None,
            "figi": _text(info, "figi"),
            "issuer_name": _text(info, "nameOfIssuer"),
            "title_of_class": _text(info, "titleOfClass"),
            "value_usd": value * scale if value is not None else None,
            "shares": _num(info, "shrsOrPrnAmt", "sshPrnamt"),
            "share_type": _text(info, "shrsOrPrnAmt", "sshPrnamtType"),
            "put_call": _text(info, "putCall"),
            "discretion": _text(info, "investmentDiscretion"),
            "voting_sole": _num(info, "votingAuthority", "Sole"),
            "voting_shared": _num(info, "votingAuthority", "Shared"),
            "voting_none": _num(info, "votingAuthority", "None"),
        })
    return rows


def parse_form4_xml(raw: bytes):
    """Form 4 ownershipDocument XML -> (meta, transaction row dicts)."""
    root = ET.fromstring(raw)
    footnotes = {}
    for fn in root.iter():
        if _local(fn.tag) == "footnote" and fn.get("id"):
            footnotes[fn.get("id")] = "".join(fn.itertext())
    plan_ids = {fid for fid, txt in footnotes.items()
                if "10b5-1" in txt.lower() or "10b5–1" in txt.lower()}
    meta = {
        "issuer_cik": _num(root, "issuer", "issuerCik"),
        "issuer_ticker": _text(root, "issuer", "issuerTradingSymbol"),
        "owner_cik": _num(root, "reportingOwner", "reportingOwnerId",
                          "rptOwnerCik"),
        "owner_name": _text(root, "reportingOwner", "reportingOwnerId",
                            "rptOwnerName"),
        "period_of_report": _text(root, "periodOfReport"),
    }
    rows = []
    for table_name, txn_name, derivative in (
            ("nonDerivativeTable", "nonDerivativeTransaction", 0),
            ("derivativeTable", "derivativeTransaction", 1)):
        for table in _children(root, table_name):
            for txn in _children(table, txn_name):
                refs = {e.get("id") for e in txn.iter()
                        if _local(e.tag) == "footnoteId"}
                rows.append({
                    "security_title": _text(txn, "securityTitle", "value"),
                    "transaction_date": _text(txn, "transactionDate", "value"),
                    "code": _text(txn, "transactionCoding", "transactionCode"),
                    "acquired_disposed": _text(
                        txn, "transactionAmounts",
                        "transactionAcquiredDisposedCode", "value"),
                    "shares": _num(txn, "transactionAmounts",
                                   "transactionShares", "value"),
                    "price": _num(txn, "transactionAmounts",
                                  "transactionPricePerShare", "value"),
                    "direct_indirect": _text(
                        txn, "ownershipNature", "directOrIndirectOwnership",
                        "value"),
                    "derivative": derivative,
                    "shares_owned_after": _num(
                        txn, "postTransactionAmounts",
                        "sharesOwnedFollowingTransaction", "value"),
                    "is_10b5_1": 1 if refs & plan_ids else 0,
                })
    return meta, rows


# ------------------------------------------------------------------- ledger
class EdgarArchive:
    def __init__(self, conn, clock, raw_dir=None):
        self.conn = conn
        self.clock = clock
        self.raw = RawArchive(raw_dir)

    # ------------------------------------------------------------ ingest
    def ingest_filing(self, accession, form, filed_at, raw=None,
                      filer_cik=None, issuer_cik=None,
                      period_of_report=None, accepted_at=None,
                      amendment_of=None, amendment_type=None,
                      source_url=None, rows=None):
        """Record one filing (+ raw bytes, + normalized rows) idempotently.

        Same accession + same raw hash = no-op. Same accession + new hash
        = new revision; parse_status resets to pending and prior rows are
        replaced only when new rows are supplied in the same call.
        rows: pre-normalized dicts (bulk TSV adapter) -- otherwise 13F /
        Form 4 XML is parsed from raw. Parse failure quarantines the
        filing with the error recorded; it never raises into the caller
        and never fabricates rows. Returns a status dict.
        """
        now = self.clock()
        filed_epoch = _epoch(filed_at)
        sha = self.raw.put(raw) if raw is not None else None
        if form.endswith("/A") and amendment_type is None:
            amendment_type = "unknown"
        existing = self.conn.execute(
            "SELECT * FROM edgar_filings WHERE accession=?",
            (accession,)).fetchone()
        if existing and sha and existing["raw_sha256"] == sha \
                and rows is None:
            return {"accession": accession, "status": "duplicate",
                    "sha256": sha}
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            if existing is None:
                self.conn.execute(
                    "INSERT INTO edgar_filings(accession,form,filer_cik,"
                    "issuer_cik,period_of_report,filed_at,accepted_at,"
                    "amendment_of,amendment_type,raw_sha256,source_url,"
                    "retrieved_at,parser_version,parse_status,created_at,"
                    "updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'pending',?,?)",
                    (accession, form, filer_cik, issuer_cik,
                     period_of_report, filed_epoch, _epoch(accepted_at),
                     amendment_of, amendment_type, sha, source_url, now,
                     PARSER_VERSION, now, now))
            else:
                self.conn.execute(
                    "UPDATE edgar_filings SET form=?,"
                    "filer_cik=COALESCE(?,filer_cik),"
                    "issuer_cik=COALESCE(?,issuer_cik),"
                    "period_of_report=COALESCE(?,period_of_report),"
                    "filed_at=?,accepted_at=COALESCE(?,accepted_at),"
                    "amendment_of=COALESCE(?,amendment_of),"
                    "amendment_type=COALESCE(?,amendment_type),"
                    "raw_sha256=COALESCE(?,raw_sha256),"
                    "source_url=COALESCE(?,source_url),retrieved_at=?,"
                    "parser_version=?,parse_status='pending',"
                    "parse_error=NULL,updated_at=? WHERE accession=?",
                    (form, filer_cik, issuer_cik, period_of_report,
                     filed_epoch, _epoch(accepted_at), amendment_of,
                     amendment_type, sha, source_url, now, PARSER_VERSION,
                     now, accession))
            if sha:
                self.conn.execute(
                    "INSERT OR IGNORE INTO edgar_raw_revisions VALUES "
                    "(?,?,?,?,?)",
                    (accession, sha, len(raw), source_url, now))
            status, error, n_rows = self._parse_and_store(
                accession, form, raw, rows, filer_cik, issuer_cik,
                period_of_report, filed_epoch)
            self.conn.execute(
                "UPDATE edgar_filings SET parse_status=?,parse_error=?,"
                "updated_at=? WHERE accession=?",
                (status, error, now, accession))
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise
        return {"accession": accession, "status": status, "sha256": sha,
                "rows": n_rows, "error": error}

    def _parse_and_store(self, accession, form, raw, rows, filer_cik,
                         issuer_cik, period, filed_epoch):
        try:
            if rows is None and raw is not None:
                if form.startswith("13F"):
                    rows = parse_13f_infotable_xml(raw, filed_epoch)
                elif form.startswith("4"):
                    meta, rows = parse_form4_xml(raw)
                    issuer_cik = issuer_cik or (
                        int(meta["issuer_cik"]) if meta["issuer_cik"] else None)
                    for r in rows:
                        r.setdefault("issuer_cik", issuer_cik)
                        r.setdefault("issuer_ticker", meta["issuer_ticker"])
                        r.setdefault("owner_cik",
                                     int(meta["owner_cik"])
                                     if meta["owner_cik"] else None)
                        r.setdefault("owner_name", meta["owner_name"])
                else:
                    rows = []  # archived only (10-K/Q etc.): facts are Phase 5
            if rows is None:
                return "pending", None, 0
            if form.startswith("13F"):
                self.conn.execute(
                    "DELETE FROM holdings_13f WHERE accession=?", (accession,))
                for r in rows:
                    self.conn.execute(
                        "INSERT INTO holdings_13f VALUES "
                        "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (accession, r.get("manager_cik") or filer_cik,
                         r.get("period_of_report") or period,
                         (r.get("cusip") or "").upper() or None,
                         r.get("figi"), r.get("issuer_name"),
                         r.get("title_of_class"), r.get("value_usd"),
                         r.get("shares"), r.get("share_type"),
                         r.get("put_call"), r.get("discretion"),
                         r.get("voting_sole"), r.get("voting_shared"),
                         r.get("voting_none")))
            elif form.startswith("4"):
                self.conn.execute(
                    "DELETE FROM form4_transactions WHERE accession=?",
                    (accession,))
                for r in rows:
                    self.conn.execute(
                        "INSERT INTO form4_transactions VALUES "
                        "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (accession, r.get("issuer_cik") or issuer_cik,
                         r.get("issuer_ticker"), r.get("owner_cik"),
                         r.get("owner_name"), r.get("security_title"),
                         r.get("transaction_date"), r.get("code"),
                         r.get("acquired_disposed"), r.get("shares"),
                         r.get("price"), r.get("direct_indirect"),
                         int(r.get("derivative") or 0),
                         r.get("shares_owned_after"),
                         int(r.get("is_10b5_1") or 0)))
            return "parsed", None, len(rows)
        except Exception as exc:  # quarantine, keep raw evidence
            return "quarantined", f"{type(exc).__name__}: {exc}", 0

    def filing(self, accession):
        row = self.conn.execute(
            "SELECT * FROM edgar_filings WHERE accession=?",
            (accession,)).fetchone()
        if row is None:
            return None
        out = dict(row)
        out["revisions"] = [dict(r) for r in self.conn.execute(
            "SELECT sha256,byte_len,source_url,retrieved_at "
            "FROM edgar_raw_revisions WHERE accession=? "
            "ORDER BY retrieved_at", (accession,))]
        return out

    def stats(self):
        by = {}
        for r in self.conn.execute(
                "SELECT form,parse_status,COUNT(*) n FROM edgar_filings "
                "GROUP BY form,parse_status"):
            by.setdefault(r["form"], {})[r["parse_status"]] = r["n"]
        return {"filingsByForm": by,
                "holdings13fRows": self.conn.execute(
                    "SELECT COUNT(*) FROM holdings_13f").fetchone()[0],
                "form4Rows": self.conn.execute(
                    "SELECT COUNT(*) FROM form4_transactions").fetchone()[0]}

    # --------------------------------------------------------- watermarks
    def set_watermark(self, dataset, scope, complete_through,
                      status="complete", detail=None):
        self.conn.execute(
            "INSERT INTO coverage_watermarks VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(dataset,scope) DO UPDATE SET "
            "complete_through=excluded.complete_through,"
            "status=excluded.status,detail=excluded.detail,"
            "updated_at=excluded.updated_at",
            (dataset, str(scope), complete_through, status, detail,
             self.clock()))

    def watermark(self, dataset, scope):
        row = self.conn.execute(
            "SELECT * FROM coverage_watermarks WHERE dataset=? AND scope=?",
            (dataset, str(scope))).fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------ 13F view
    def effective_accessions(self, period, cutoff):
        """({manager_cik: [accession,...]}, quarantined, notices).

        Filing-level amendment resolution as knowable at cutoff,
        without loading holding rows: latest original wins,
        restatement replaces, adds_new_holdings supplements the
        current set, unknown semantics (or supplement with no base)
        quarantines the manager-period. 13F-NT and 13F-NT/A are
        notices (holdings reported by another manager), never an
        effective empty portfolio.
        """
        filings = [dict(r) for r in self.conn.execute(
            "SELECT accession,form,filer_cik,amendment_type "
            "FROM edgar_filings WHERE form LIKE '13F%' "
            "AND period_of_report=? AND filed_at<=? "
            "AND parse_status='parsed' ORDER BY filed_at,accession",
            (period, cutoff))]
        by_manager = {}
        for f in filings:
            by_manager.setdefault(f["filer_cik"], []).append(f)
        effective, quarantined, notices = {}, [], []
        for manager, group in by_manager.items():
            state, bad = None, False
            for f in group:
                if f["form"] in ("13F-NT", "13F-NT/A"):
                    notices.append(manager)
                    continue
                if not f["form"].endswith("/A"):
                    state = [f["accession"]]
                elif f["amendment_type"] == "restatement":
                    state = [f["accession"]]
                elif f["amendment_type"] == "adds_new_holdings":
                    if state is None:
                        bad = True
                        break
                    state = state + [f["accession"]]
                else:  # unknown amendment semantics: never guess
                    bad = True
                    break
            if bad:
                quarantined.append(manager)
            elif state is not None:
                effective[manager] = state
        return effective, quarantined, notices

    def _effective_13f(self, period, cutoff):
        """{manager_cik: [holding rows]} as knowable at cutoff.

        Returns (effective, quarantined_managers, notice_managers).
        Row-level view for small archives/tests; bulk-scale callers
        use effective_accessions + SQL aggregation instead of
        materialising ~1M rows.

        CANONICAL amendment semantics -- every aggregator over
        effective accessions (ownership.materialize_ownership,
        sec13f_bulk._agg_side) must match this exactly: split rows
        within one accession sum; a later adds_new_holdings
        accession REPLACES the base row for the same (cusip,
        put_call, discretion, share_type, title) key, never sums
        across accessions; a zero-share supplement row therefore
        removes that holding. Summing across accessions double-
        counts supplemented positions.
        """
        accessions, quarantined, notices = \
            self.effective_accessions(period, cutoff)
        effective = {}
        for manager, accs in accessions.items():
            # adds_new_holdings supplements: later accession wins per
            # (cusip, put_call, discretion, share_type, title) key.
            merged = {}
            for acc in accs:
                for r in self.conn.execute(
                        "SELECT * FROM holdings_13f WHERE accession=?",
                        (acc,)):
                    r = dict(r)
                    key = (r["cusip"], r["put_call"], r["discretion"],
                           r["share_type"], r["title_of_class"])
                    prev = merged.get(key)
                    if prev is not None and prev[0] == acc:
                        # Split rows within one filing (e.g. other-
                        # manager allocations): sum, never let a
                        # zero-share split erase the holder.
                        row = prev[1]
                        for field in ("shares", "value_usd",
                                      "voting_sole", "voting_shared",
                                      "voting_none"):
                            row[field] = (row[field] or 0) + \
                                (r[field] or 0)
                    else:
                        # Supplement accession replaces the base row.
                        merged[key] = (acc, r)
            effective[manager] = [row for _, row in merged.values()]
        return effective, quarantined, notices

    def _security_keys(self, cusip=None, figi=None, security_id=None):
        cusips, figis = {cusip.upper()} if cusip else set(), \
            {figi} if figi else set()
        if security_id:
            # Historical CUSIP/FIGI included: a renamed security
            # (OKE 682680103 -> 30609A109) was reported under its old
            # identifier in prior quarters. Ticker history is not an
            # identifier for holdings and is never matched here.
            for r in self.conn.execute(
                    "SELECT id_type,id_value FROM security_identifiers "
                    "WHERE security_id=? AND id_type IN ('cusip','figi')",
                    (security_id,)):
                (cusips if r["id_type"] == "cusip" else figis).add(
                    r["id_value"])
        return cusips, figis

    @staticmethod
    def _holders(effective, cusips, figis):
        holders = {}
        for manager, rows in effective.items():
            matched = [r for r in rows
                       if (r["cusip"] in cusips or r["figi"] in figis)
                       and not r["put_call"]
                       and (r["share_type"] or "SH") == "SH"
                       and (r["shares"] or 0) > 0]
            if matched:
                holders[manager] = matched
        return holders

    def holdings_13f_view(self, period, cutoff=None, cusip=None, figi=None,
                          security_id=None, prior_period=None,
                          expected_managers=None):
        """Point-in-time 13F manager-count view (descriptive, not I pass)."""
        cutoff = self.clock() if cutoff is None else _epoch(cutoff)
        cusips, figis = self._security_keys(cusip, figi, security_id)
        if not cusips and not figis:
            return make_envelope(
                "sec13f_holdings", "unavailable",
                source="SEC EDGAR Form 13F (bulk/filings)",
                reason="no_cusip_figi_mapping", security_id=security_id)
        effective, quarantined, notices = self._effective_13f(period, cutoff)
        holders = self._holders(effective, cusips, figis)
        data = {
            "periodOfReport": period,
            "managerCount": len(holders),
            "managersReported": len(effective),
            "managersQuarantined": len(quarantined),
            "managersNoticeOnly": len(set(notices) - set(effective)),
            "reportedSharesSum": sum(
                r["shares"] or 0 for rows in holders.values() for r in rows),
            "reportedSharesNote": "reported sum; outlier filings pollute "
                                  "it -- manager count is primary",
            "cusips": sorted(cusips), "figis": sorted(figis),
        }
        if prior_period:
            prior_eff, prior_q, _ = self._effective_13f(prior_period, cutoff)
            prior_holders = self._holders(prior_eff, cusips, figis)
            panel = set(effective) & set(prior_eff)
            data.update({
                "priorPeriodOfReport": prior_period,
                "priorManagerCount": len(prior_holders),
                "comparablePanelManagers": len(panel),
                "panelManagerCount": len(panel & set(holders)),
                "panelPriorManagerCount": len(panel & set(prior_holders)),
                "panelDelta": len(panel & set(holders))
                              - len(panel & set(prior_holders)),
                "priorManagersQuarantined": len(prior_q),
            })
        status = "fresh" if effective else "unavailable"
        return make_envelope(
            "sec13f_holdings", status,
            data=data if effective else None,
            source="SEC EDGAR Form 13F (bulk/filings)",
            observed_at=_epoch(period), computed_at=self.clock(),
            coverage=coverage(expected=expected_managers,
                              actual=len(effective),
                              complete_through=_date(cutoff)),
            reason=None if effective else "no_effective_13f_filings",
            security_id=security_id)

    # ----------------------------------------------------------- Form 4 view
    def form4_view(self, issuer_cik, window_days=90, cutoff=None,
                   security_id=None):
        """Insider transactions knowable at cutoff; absence needs coverage."""
        cutoff = self.clock() if cutoff is None else _epoch(cutoff)
        start = _date(cutoff - window_days * 86400)
        rows = [dict(r) for r in self.conn.execute(
            "SELECT t.* FROM form4_transactions t "
            "JOIN edgar_filings f ON f.accession=t.accession "
            "WHERE t.issuer_cik=? AND f.filed_at<=? "
            "AND t.transaction_date>? AND t.transaction_date<=? "
            "ORDER BY t.transaction_date",
            (issuer_cik, cutoff, start, _date(cutoff)))]
        wm = self.watermark("form4", issuer_cik) or \
            self.watermark("form4", "all")
        # Watermark must itself have been knowable at cutoff: a later
        # reconciliation proves history now, not what was shown then.
        complete = bool(wm and wm["complete_through"]
                        and wm["complete_through"] >= _date(cutoff)
                        and wm["updated_at"] <= cutoff)
        def agg(code):
            sel = [r for r in rows if r["code"] == code
                   and not r["derivative"]]
            return {"count": len(sel),
                    "shares": sum(r["shares"] or 0 for r in sel),
                    "value": sum((r["shares"] or 0) * r["price"]
                                 for r in sel if r["price"] is not None),
                    "owners": len({r["owner_cik"] or r["owner_name"]
                                   for r in sel})}
        data = {"issuerCik": issuer_cik, "windowDays": window_days,
                "windowStart": start, "purchases": agg("P"),
                "sales": agg("S"),
                "otherCodes": len([r for r in rows
                                   if r["code"] not in ("P", "S")]),
                "plan10b5_1Count": sum(r["is_10b5_1"] for r in rows),
                "coverageComplete": complete,
                "completeThrough": wm["complete_through"] if wm else None,
                "note": "insider proxy only; not institutional sponsorship"}
        if not rows and not complete:
            return make_envelope(
                "form4_insider", "unavailable",
                source="SEC EDGAR Form 4", computed_at=self.clock(),
                coverage=coverage(complete_through=data["completeThrough"]),
                reason="coverage_incomplete_absence_not_evidence",
                security_id=security_id)
        return make_envelope(
            "form4_insider", "fresh" if complete else "stale", data=data,
            source="SEC EDGAR Form 4", observed_at=cutoff,
            computed_at=self.clock(),
            coverage=coverage(complete_through=data["completeThrough"]),
            reason=None if complete else "discovery_coverage_incomplete",
            security_id=security_id)
