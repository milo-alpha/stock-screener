"""P4: Form 4 bulk ingest + cluster shadow + DEF 14A pilot.

Form 4 events come from the SEC insider-transactions bulk data
sets (form345 ZIPs: SUBMISSION / REPORTINGOWNER / NONDERIV_TRANS
/ DERIV_TRANS TSVs), scoped to universe issuer CIKs. Cluster
buying is a shadow diagnostic only (>=3 distinct officers/
directors, priced open-market P purchases, trailing 30d; grid
2/3/4 x 14/30/60 reported) -- never a gate, never CAN SLIM I.

DEF 14A pilot: latest proxy per pilot issuer, beneficial-
ownership group row extracted best-effort from the HTML; typed
unknown on ambiguity, staleness labelled. Insider (Form 4/14A),
institutional (13F) and fund (N-PORT) lenses are non-additive.
"""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from .edgar_archive import _epoch


def _tsv(zf, name):
    with zf.open(name) as f:
        yield from csv.DictReader(
            io.TextIOWrapper(f, encoding="utf-8", errors="replace"),
            delimiter="\t")


def _pick(row, *names):
    for n in names:
        v = row.get(n)
        if v not in (None, ""):
            return v
    return None


def _num(v):
    try:
        return float(str(v).replace(",", "")) if v not in (
            None, "") else None
    except ValueError:
        return None


def _date_iso(v):
    v = (v or "").strip()
    if not v:
        return None
    for fmt in ("%d-%b-%Y", "%Y-%m-%d", "%m/%d/%Y"):
        try:
            from datetime import datetime
            return datetime.strptime(v, fmt).date().isoformat()
        except ValueError:
            continue
    return v[:10]


def ingest_form345_zip(conn, clock, zip_path, issuer_ciks):
    """Stream a form345 bulk ZIP, keep universe issuers only."""
    issuer_ciks = {int(c) for c in issuer_ciks if c}
    zf = zipfile.ZipFile(zip_path)
    names = {n.upper(): n for n in zf.namelist()}
    subs = {}
    for r in _tsv(zf, names["SUBMISSION.TSV"]):
        cik = _num(_pick(r, "ISSUERCIK", "ISSUER_CIK"))
        if cik is None or int(cik) not in issuer_ciks:
            continue
        acc = _pick(r, "ACCESSION_NUMBER", "ACCESSIONNUMBER")
        subs[acc] = {
            "issuer_cik": int(cik),
            "issuer_ticker": _pick(r, "ISSUERTRADINGSYMBOL"),
            "form": _pick(r, "DOCUMENT_TYPE", "FORM_TYPE") or "4",
            "filed": _date_iso(_pick(r, "FILING_DATE")),
            "period": _date_iso(_pick(r, "PERIOD_OF_REPORT",
                                      "PERIODOFREPORT")),
            "aff10b5": (_pick(r, "AFF10B5ONE") or "").strip(),
        }
    owners, txns = [], []
    if "REPORTINGOWNER.TSV" in names:
        for r in _tsv(zf, names["REPORTINGOWNER.TSV"]):
            acc = _pick(r, "ACCESSION_NUMBER", "ACCESSIONNUMBER")
            if acc not in subs:
                continue
            rel = (_pick(r, "RPTOWNER_RELATIONSHIP") or "").lower()
            owners.append((
                acc, _num(_pick(r, "RPTOWNERCIK", "RPTOWNER_CIK")),
                _pick(r, "RPTOWNERNAME", "RPTOWNER_NAME"),
                1 if "director" in rel else 0,
                1 if "officer" in rel else 0,
                1 if "10%" in rel or "ten" in rel else 0,
                _pick(r, "RPTOWNER_TITLE", "RPTOWNER_OFFICER_TITLE")))
    owner_by_acc = {}
    for o in owners:
        owner_by_acc.setdefault(o[0], o)
    for member, deriv in (("NONDERIV_TRANS.TSV", 0),
                          ("DERIV_TRANS.TSV", 1)):
        if member not in names:
            continue
        for r in _tsv(zf, names[member]):
            acc = _pick(r, "ACCESSION_NUMBER", "ACCESSIONNUMBER")
            if acc not in subs:
                continue
            o = owner_by_acc.get(acc, (None,) * 7)
            txns.append((
                acc, subs[acc]["issuer_cik"],
                subs[acc]["issuer_ticker"], o[1], o[2],
                _pick(r, "SECURITY_TITLE"),
                _date_iso(_pick(r, "TRANS_DATE", "TRANSACTION_DATE")),
                _pick(r, "TRANS_CODE", "TRANSACTION_CODE"),
                _pick(r, "TRANS_ACQUIRED_DISP_CD",
                      "ACQUIRED_DISPOSED"),
                _num(_pick(r, "TRANS_SHARES", "TRANSACTION_SHARES")),
                _num(_pick(r, "TRANS_PRICEPERSHARE",
                           "TRANS_PRICE_PER_SHARE")),
                _pick(r, "DIRECT_INDIRECT_OWNERSHIP",
                      "DIRECT_OR_INDIRECT"),
                deriv,
                _num(_pick(r, "SHRS_OWND_FOLWNG_TRANS",
                           "SHARES_OWNED_FOLLOWING")),
                1 if subs[acc].get("aff10b5") in ("1", "true", "True", "Y") else 0))
    now = clock()
    conn.execute("BEGIN IMMEDIATE")
    try:
        for acc, s in subs.items():
            conn.execute(
                "INSERT INTO edgar_filings(accession,form,filer_cik,"
                "issuer_cik,period_of_report,filed_at,source_url,"
                "retrieved_at,parser_version,parse_status,created_at,"
                "updated_at) VALUES (?,?,?,?,?,?,?,?,?,'parsed',?,?) "
                "ON CONFLICT(accession) DO UPDATE SET "
                "form=excluded.form,filed_at=excluded.filed_at,"
                "parse_status='parsed',updated_at=excluded.updated_at",
                (acc, s["form"], None, s["issuer_cik"], s["period"],
                 _epoch(s["filed"]) or now,
                 f"sec_insider_bulk:{Path(zip_path).name}", now,
                 "muse.form345.v1", now, now))
            conn.execute(
                "DELETE FROM form4_transactions WHERE accession=?",
                (acc,))
            conn.execute(
                "DELETE FROM form4_owners WHERE accession=?", (acc,))
        conn.executemany(
            "INSERT OR REPLACE INTO form4_owners VALUES "
            "(?,?,?,?,?,?,?)", owners)
        conn.executemany(
            "INSERT INTO form4_transactions VALUES "
            "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", txns)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return {"status": "ok", "zip": str(zip_path),
            "filingsKept": len(subs), "owners": len(owners),
            "transactions": len(txns),
            "source": "SEC insider transactions bulk data set "
                      "(form345), universe issuers only"}


def cluster_block(txns, as_of):
    """Shadow cluster-buying diagnostic for one issuer.

    txns: dicts with transaction_date, code, price, shares,
    owner_cik/owner_name, is_officer, is_director, derivative.
    Priced open-market P by officers/directors only (role must
    be known; unknown-role purchases are counted separately,
    never assumed insider-officer)."""
    as_of = date.fromisoformat(str(as_of)[:10])

    def window(days):
        start = as_of - timedelta(days=days)
        sel = [t for t in txns
               if t.get("code") == "P" and not t.get("derivative")
               and t.get("price") and float(t["price"]) > 0
               and t.get("transaction_date")
               and start < date.fromisoformat(
                   str(t["transaction_date"])[:10]) <= as_of]
        officers = {t.get("owner_cik") or t.get("owner_name")
                    for t in sel
                    if t.get("is_officer") or t.get("is_director")}
        officers.discard(None)
        return {"distinctOfficersDirectors": len(officers),
                "purchases": len(sel),
                "shares": sum(float(t["shares"] or 0) for t in sel),
                "value": sum(float(t["shares"] or 0)
                             * float(t["price"]) for t in sel)}

    grid = {f"{d}d": window(d) for d in (14, 30, 60)}
    main = grid["30d"]
    purchases_90 = [t for t in txns if t.get("code") == "P"
                    and not t.get("derivative")]
    sales_90 = [t for t in txns if t.get("code") == "S"
                and not t.get("derivative")]
    return {
        "status": "known", "shadowOnly": True, "gatesCanSlimI": False,
        "asOf": as_of.isoformat(),
        "cluster30d": main,
        "clusterSignal": main["distinctOfficersDirectors"] >= 3,
        "rule": ">=3 distinct officers/directors, priced P, 30d "
                "(shadow; grid 14/30/60 reported)",
        "grid": grid,
        "purchasesInWindow": len(purchases_90),
        "salesInWindow": len(sales_90),
        "basis": "Form 4 open-market purchases; RSU/option codes "
                 "excluded; insider lens non-additive with 13F",
    }


def insider_block(conn, issuer_cik, as_of):
    if not issuer_cik:
        return {"status": "unknown", "reason": "no_issuer_cik"}
    rows = [dict(r) for r in conn.execute(
        "SELECT t.*, o.is_officer, o.is_director FROM "
        "form4_transactions t LEFT JOIN form4_owners o "
        "ON o.accession=t.accession AND "
        "(o.owner_cik=t.owner_cik OR o.owner_name=t.owner_name) "
        "WHERE t.issuer_cik=? AND t.transaction_date>? "
        "AND t.transaction_date<=?",
        (issuer_cik,
         (date.fromisoformat(str(as_of)[:10])
          - timedelta(days=90)).isoformat(),
         str(as_of)[:10]))]
    if not rows:
        return {"status": "unknown",
                "reason": "no_form4_transactions_in_90d_window_or_"
                          "coverage_incomplete",
                "shadowOnly": True}
    return cluster_block(rows, as_of)


# ------------------------------------------------------------- DEF 14A
_GROUP_LABEL_RE = re.compile(
    r"(?:all\s+)?(?:current\s+)?directors and "
    r"(?:executive\s+)?officers as a group", re.I)
_SHARES_RE = re.compile(r"([\d]{1,3}(?:,\d{3})+)")
_PCT_RE = re.compile(r"([\d.]+)\s*%")


def parse_def14a_group(html_text):
    """Best-effort group beneficial-ownership extraction.

    Scans every 'directors and executive officers as a group'
    label; the table row is the one followed shortly by a
    comma-formatted share count. Percent may be '*' (<1%):
    shares still parsed, pct None. Typed unknown (None, None)
    when no row matches -- never guessed."""
    text = re.sub(r"<[^>]+>", " ", html_text or "")
    text = re.sub(r"\s+", " ", text.replace("&nbsp;", " ")
                  .replace("&#160;", " "))
    for m in _GROUP_LABEL_RE.finditer(text):
        window = text[m.end():m.end() + 400]
        sm = _SHARES_RE.search(window)
        if not sm:
            continue
        # Person count "(12 persons)" is not comma-formatted, so
        # the first comma number is the share count.
        shares = float(sm.group(1).replace(",", ""))
        tail = window[sm.end():sm.end() + 80]
        pm = _PCT_RE.search(tail)
        return shares, float(pm.group(1)) if pm else None
    return None, None


def def14a_pilot(conn, clock, issuers, fetcher=None, limit=50,
                 offset=0,
                 cache_dir=None):
    """Latest DEF 14A per pilot issuer via EDGAR submissions.

    fetcher(url) -> bytes; defaults to data._get with SEC UA.
    Docs cached under data/def14a/. Parse success is reported
    honestly; failures stay typed unknown rows."""
    from . import data as D
    cache = Path(cache_dir) if cache_dir else D.DATA / "def14a"
    cache.mkdir(parents=True, exist_ok=True)

    def fetch(url):
        if fetcher is not None:
            return fetcher(url)
        return D._get(url, D.sec_ua())  # bytes

    results = {"attempted": 0, "parsed": 0, "unknown": 0,
               "noProxy": 0, "errors": 0}
    now = clock()
    for issuer in issuers[offset:offset + limit]:
        cik = issuer.get("issuerCik") or issuer.get("issuer_cik")
        if not cik:
            continue
        results["attempted"] += 1
        try:
            sub_path = cache / f"sub-{int(cik)}.json"
            if sub_path.exists():
                sub = json.loads(sub_path.read_text())
            else:
                raw = fetch("https://data.sec.gov/submissions/"
                            f"CIK{int(cik):010d}.json")
                sub_path.write_bytes(raw if isinstance(raw, bytes)
                                     else raw.encode())
                sub = json.loads(sub_path.read_text())
            recent = sub.get("filings", {}).get("recent", {})
            found = None
            for form, acc, filed, doc in zip(
                    recent.get("form", []),
                    recent.get("accessionNumber", []),
                    recent.get("filingDate", []),
                    recent.get("primaryDocument", [])):
                if form == "DEF 14A":
                    found = (acc, filed, doc)
                    break
            if not found:
                results["noProxy"] += 1
                continue
            acc, filed, doc = found
            doc_path = cache / f"{acc}.htm"
            if doc_path.exists():
                html = doc_path.read_text(errors="replace")
            else:
                url = ("https://www.sec.gov/Archives/edgar/data/"
                       f"{int(cik)}/{acc.replace('-', '')}/{doc}")
                raw = fetch(url)
                html = raw.decode(errors="replace") \
                    if isinstance(raw, bytes) else raw
                doc_path.write_text(html)
            shares, pct = parse_def14a_group(html)
            status = "parsed" if shares is not None else "unknown"
            results[status] += 1
            conn.execute(
                "INSERT INTO def14a_observations VALUES "
                "(?,?,?,?,?,?,?,?,?) ON CONFLICT(issuer_cik,"
                "accession) DO UPDATE SET group_shares="
                "excluded.group_shares,group_pct=excluded.group_pct,"
                "parse_status=excluded.parse_status,"
                "reason=excluded.reason,updated_at=excluded.updated_at",
                (int(cik), acc, filed, shares, pct, "[]", status,
                 None if shares is not None else
                 "group_row_not_extracted_ambiguity_typed_unknown",
                 now))
        except Exception:
            results["errors"] += 1
    return {"status": "ok", **results,
            "note": "pilot only; group row best-effort, typed "
                    "unknown on ambiguity; 15/18-month staleness "
                    "labelled at read time"}


def def14a_block(conn, issuer_cik, as_of):
    if not issuer_cik:
        return {"status": "unknown", "reason": "no_issuer_cik"}
    row = conn.execute(
        "SELECT * FROM def14a_observations WHERE issuer_cik=? "
        "ORDER BY filed_date DESC LIMIT 1", (issuer_cik,)).fetchone()
    if row is None:
        return {"status": "unknown",
                "reason": "not_in_def14a_pilot_or_no_proxy"}
    age_days = None
    if row["filed_date"]:
        age_days = (date.fromisoformat(str(as_of)[:10])
                    - date.fromisoformat(row["filed_date"])).days
    return {"status": row["parse_status"],
            "accession": row["accession"],
            "filedDate": row["filed_date"], "ageDays": age_days,
            "stale": bool(age_days and age_days > 450),
            "headlineHidden": bool(age_days and age_days > 540),
            "groupShares": row["group_shares"],
            "groupPct": row["group_pct"],
            "reason": row["reason"],
            "basis": "DEF 14A directors+officers group beneficial "
                     "ownership (includes 60-day acquirable "
                     "rights); pilot extraction"}
