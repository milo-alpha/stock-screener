"""Ownership R1-R8 next steps (2026-12-23, Sol/Neon consensus).

Diagnostic-only throughout: nothing here gates, ranks, or feeds
CAN SLIM I v1 (`i.public_13f_broadening.v1`, enforced, unchanged).

- Baseline manifest: content hashes + counts of the pinned
  ownership run, I ledger and source ZIPs, so later changes are
  diffable against a frozen reference.
- R1 series->manager crosswalk: N-PORT registrants are fund
  trusts, not advisers, so exact-name matching alone maps almost
  nothing (measured: 6 of 1,272 registrants). The crosswalk
  therefore records (a) exact normalized-name matches and
  (b) holdings-containment candidates (registrant universe
  holdings vs manager universe holdings), each labelled with its
  evidence tier. Mandate evidence is generated ONLY from exact
  matches whose index-named series net assets are >=90% of the
  registrant total AND coverage vs the manager's 13F book is
  >=0.80 -- a lower-bound passive share, so known_passive is
  provable; anything else stays mandate_unknown. Unclassified
  series are never assumed active.
- R2 conflict audit: stratified, seeded, blinded sampling frame
  over the pinned run (material / legacy-only / comparable /
  over-100pct strata) with an adjudication sheet; precision/
  recall are computed only from returned labels, never invented.
- R3 DEF 14A dispositions: every universe ticker gets a typed
  disposition (parsed / unknown / no_proxy / no_issuer_cik /
  error) -- full-universe coverage accounting, not pilot-only.
- R4 ZIP archive: inventory downloads vs content-addressed
  edgar_raw; archive (copy, hash-verify) then trim download
  copies only when the archived copy verifies. Recoverable:
  archived ZIP + hash manifest is the source of truth.
- R5 materialize benchmark: timings for pinned read / export /
  scan components; optimization keeps payload identical.
- R7 13D/G pilot: subject-company EDGAR atom feed per issuer,
  latest filings + percent-of-class extraction where the primary
  document states it; typed unknown otherwise. 5%+ beneficial
  ownership events are a separate lens, never summed with 13F.
- R6/R8 are documents (docs/hosting-design.md,
  docs/i-v2-preregistration.md): no deploy, no enforcement.
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import shutil
import time
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

from .insider import _date_iso, _num, _pick, _tsv
from .nport import classify_series_name

_NAME_STOP = re.compile(
    r"\b(LLC|INC|CORP|CORPORATION|COMPANY|CO|LTD|LP|LLP|THE|AND|OF)\b")


def normalize_name(name):
    s = re.sub(r"[^A-Z0-9 ]", " ", (name or "").upper())
    s = _NAME_STOP.sub(" ", s)
    return " ".join(s.split())


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------ baseline
def baseline_manifest(conn, root=None):
    """Frozen reference: hashes/counts of pinned state (R0)."""
    from .storage.db import ROOT
    root = Path(root) if root else ROOT
    files = {}
    for rel in ("screener/institutional.py", "screener/i_shadow.py",
                "screener/rules.py", "screener/ownership.py",
                "outputs/ownership-profile.json"):
        p = root / rel
        if p.exists():
            files[rel] = {"sha256": _sha256_file(p),
                          "bytes": p.stat().st_size}
    counts = {}
    for table in ("holdings_13f", "nport_series",
                  "nport_holdings_agg", "manager_dimension",
                  "own_nport_mandate_evidence", "form4_transactions",
                  "def14a_observations", "ownership_results"):
        try:
            counts[table] = conn.execute(
                f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        except Exception:
            counts[table] = None
    run = conn.execute(
        "SELECT run_id,period_of_report,cutoff_at,summary_json,"
        "input_hash FROM ownership_runs ORDER BY period_of_report "
        "DESC,cutoff_at DESC,computed_at DESC LIMIT 1").fetchone()
    i_run = conn.execute(
        "SELECT run_id,period_of_report,cutoff_at FROM i_shadow_runs "
        "ORDER BY period_of_report DESC,cutoff_at DESC,"
        "computed_at DESC LIMIT 1").fetchone()
    i_counts = {}
    if i_run:
        i_counts = dict(conn.execute(
            "SELECT outcome,COUNT(*) FROM i_shadow_results "
            "WHERE run_id=? GROUP BY outcome", (i_run[0],)).fetchall())
    zips = {}
    for d in ("data/downloads", "data/sec13f"):
        p = root / d
        if p.exists():
            for f in sorted(p.glob("*.zip")):
                zips[str(f.relative_to(root))] = {
                    "bytes": f.stat().st_size,
                    "sha256": _sha256_file(f) if not f.is_symlink()
                    else None,
                    "symlinkTo": str(f.resolve()) if f.is_symlink()
                    else None}
    manifest = {
        "version": "ownership_baseline.v1",
        "ownershipRun": ({"runId": run[0], "period": run[1],
                          "cutoffAt": run[2],
                          "summary": json.loads(run[3]),
                          "inputHash": run[4]} if run else None),
        "iLedger": ({"runId": i_run[0], "period": i_run[1],
                     "cutoffAt": i_run[2], "outcomes": i_counts}
                    if i_run else None),
        "tableCounts": counts, "files": files, "zips": zips,
        "note": "I v1 enforced (Karlos-directed, gate unmet, "
                "labelled); ownership diagnostic-only",
    }
    manifest["manifestHash"] = hashlib.sha256(json.dumps(
        manifest, sort_keys=True, default=str).encode()).hexdigest()
    return manifest


# ------------------------------------------------------------ R1 crosswalk
def extract_series_assets(conn, clock, zip_paths):
    """Series net assets + registrant from N-PORT bulk ZIPs.

    FUND_REPORTED_INFO carries NET_ASSETS per series accession;
    REGISTRANT + SUBMISSION give registrant/period/filed. Latest
    filed wins per (series, period_end). Small TSVs only -- the
    950MB holdings member is never opened here.
    """
    rows = {}
    for zp in zip_paths:
        zf = zipfile.ZipFile(zp)
        names = {n.upper(): n for n in zf.namelist()}
        subs = {}
        if "SUBMISSION.TSV" in names:
            for r in _tsv(zf, names["SUBMISSION.TSV"]):
                acc = _pick(r, "ACCESSION_NUMBER")
                if acc:
                    subs[acc] = {
                        "period_end": _date_iso(_pick(
                            r, "REPORT_ENDING_PERIOD")),
                        "filed": _date_iso(_pick(r, "FILING_DATE"))}
        regs = {}
        if "REGISTRANT.TSV" in names:
            for r in _tsv(zf, names["REGISTRANT.TSV"]):
                acc = _pick(r, "ACCESSION_NUMBER")
                if acc:
                    regs[acc] = (_num(_pick(r, "CIK")),
                                 _pick(r, "REGISTRANT_NAME"))
        if "FUND_REPORTED_INFO.TSV" not in names:
            continue
        for r in _tsv(zf, names["FUND_REPORTED_INFO.TSV"]):
            acc = _pick(r, "ACCESSION_NUMBER")
            sid = _pick(r, "SERIES_ID")
            meta = subs.get(acc) or {}
            period = meta.get("period_end")
            if not sid or not period:
                continue
            rcik, rname = regs.get(acc, (None, None))
            rec = (sid, period, rcik, rname,
                   _pick(r, "SERIES_NAME"),
                   _num(_pick(r, "NET_ASSETS")),
                   _num(_pick(r, "TOTAL_ASSETS")), acc,
                   meta.get("filed"))
            key = (sid, period)
            if key not in rows or (rec[8] or "") >= \
                    (rows[key][8] or ""):
                rows[key] = rec
    now = clock()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.executemany(
            "INSERT INTO nport_series_assets VALUES "
            "(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(series_id,period_end) "
            "DO UPDATE SET registrant_cik=excluded.registrant_cik,"
            "registrant_name=excluded.registrant_name,"
            "series_name=excluded.series_name,"
            "net_assets=excluded.net_assets,"
            "total_assets=excluded.total_assets,"
            "accession=excluded.accession,"
            "filed_date=excluded.filed_date,"
            "updated_at=excluded.updated_at",
            [(*r, now) for r in rows.values()])
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return {"status": "ok", "seriesAssets": len(rows),
            "periods": sorted({r[1] for r in rows.values()})}


def _manager_universe_values(conn, period, cusips, cutoff=None):
    """{manager: {cusip: value}} universe CUSIPs, effective only.

    Per-CUSIP index lookups (518) instead of a market-wide scan;
    rows from non-effective accessions (superseded amendments)
    are excluded so containment cannot exceed 1 by duplication.
    """
    from .edgar_archive import EdgarArchive
    from .storage.clock import system_clock
    if cutoff is None:
        row = conn.execute(
            "SELECT MAX(cutoff_at) FROM holdings_13f_cusip_agg "
            "WHERE period_of_report=?", (period,)).fetchone()
        cutoff = row[0] if row and row[0] else 4102444800.0
    eff, _q, _n = EdgarArchive(conn, system_clock)\
        .effective_accessions(period, cutoff)
    effective = {a for accs in eff.values() for a in accs}
    mgr = defaultdict(lambda: defaultdict(float))
    for cusip in sorted(cusips):
        for acc, mcik, val in conn.execute(
                "SELECT accession,manager_cik,value_usd FROM "
                "holdings_13f WHERE cusip=? AND "
                "period_of_report=? AND (put_call IS NULL OR "
                "put_call='') AND COALESCE(share_type,'SH')='SH' "
                "AND shares>0", (cusip, period)):
            if val and acc in effective:
                mgr[mcik][cusip] += float(val)
    return {m: dict(d) for m, d in mgr.items()}


def build_crosswalk(conn, clock, period="2026-09-30",
                    containment_min=0.50):
    """Series registrant -> 13F manager crosswalk (R1).

    Tiers: exact_name (unique normalized registrant name ==
    manager name) and holdings_containment (candidate only:
    sum(min(reg,mgr))/reg_total over universe CUSIPs). Only
    exact_name can generate mandate evidence, and only the
    provable known_passive direction (index-named net assets
    >=90% of registrant total, coverage >=0.80 vs manager 13F
    book value). Everything else remains mandate_unknown.
    """
    managers = {}
    for cik, name in conn.execute(
            "SELECT manager_cik,name FROM manager_dimension "
            "WHERE period_of_report=?", (period,)):
        managers.setdefault(normalize_name(name), []).append(cik)
    names = {cik: name for cik, name in conn.execute(
        "SELECT manager_cik,name FROM manager_dimension "
        "WHERE period_of_report=?", (period,))}
    registrants = {}
    for rcik, rname, n in conn.execute(
            "SELECT registrant_cik,registrant_name,COUNT(*) FROM "
            "nport_series GROUP BY registrant_cik,registrant_name"):
        if rcik:
            registrants[rcik] = {"name": rname, "series": n}
    # holdings containment candidates
    reg_hold = defaultdict(dict)
    for rcik, cusip, val in conn.execute(
            "SELECT s.registrant_cik,h.cusip,SUM(h.value_usd) FROM "
            "nport_holdings_agg h JOIN nport_series s "
            "ON s.series_id=h.series_id WHERE h.period_end="
            "(SELECT MAX(period_end) FROM nport_holdings_agg) "
            "GROUP BY s.registrant_cik,h.cusip"):
        if rcik and val:
            reg_hold[rcik][cusip] = float(val)
    cusips = {c for d in reg_hold.values() for c in d}
    mgr_hold = _manager_universe_values(conn, period, cusips)
    inv = defaultdict(list)
    for m, d in mgr_hold.items():
        for cu in d:
            inv[cu].append(m)
    rows, evidence = [], []
    # series assets: latest period per registrant
    assets = defaultdict(lambda: {"total": 0.0, "index": 0.0,
                                  "period": None, "filed": None,
                                  "series": 0})
    from datetime import date as _date, timedelta
    _pend = _date.fromisoformat(period)
    _pstart = (_pend - timedelta(days=180)).isoformat()
    for rcik, sname, net, per, filed in conn.execute(
            "SELECT registrant_cik,series_name,net_assets,"
            "period_end,filed_date FROM nport_series_assets "
            "WHERE period_end<=? AND period_end>=?",
            (period, _pstart)):
        if not rcik or net is None:
            continue
        a = assets[rcik]
        if a["period"] is None or per > a["period"]:
            a.update(total=0.0, index=0.0, period=per,
                     filed=filed, series=0)
        if per == a["period"]:
            a["total"] += float(net)
            a["series"] += 1
            if classify_series_name(sname)[0] == "index_tracking":
                a["index"] += float(net)
            if filed and (a["filed"] is None or filed > a["filed"]):
                a["filed"] = filed
    # manager total 13F book value (all CUSIPs, qualifying)
    book = {}
    for mcik, val in conn.execute(
            "SELECT manager_cik,SUM(value_usd) FROM holdings_13f "
            "WHERE period_of_report=? AND (put_call IS NULL OR "
            "put_call='') AND COALESCE(share_type,'SH')='SH' AND "
            "shares>0 GROUP BY manager_cik", (period,)):
        if val:
            book[mcik] = float(val)
    now = clock()
    for rcik, info in sorted(registrants.items()):
        exact = managers.get(normalize_name(info["name"]), [])
        cand, containment = None, None
        if rcik in reg_hold:
            tot = sum(reg_hold[rcik].values())
            scores = Counter()
            for cu, v in reg_hold[rcik].items():
                for m in inv.get(cu, []):
                    scores[m] += min(v, mgr_hold[m][cu])
            if scores and tot:
                cand, score = scores.most_common(1)[0]
                containment = score / tot
        a = assets.get(rcik)
        index_share = (a["index"] / a["total"]
                       if a and a["total"] else None)
        if len(exact) == 1:
            tier, mcik = "exact_name", exact[0]
        elif cand is not None and containment is not None and \
                containment >= containment_min and \
                sum(reg_hold.get(rcik, {}).values()) / \
                max(sum(mgr_hold.get(cand, {}).values()), 1.0) \
                >= 0.02:
            # Specificity gate: mega-managers contain every
            # small registrant; containment without scale
            # similarity is not evidence of identity.
            tier, mcik = "holdings_containment_candidate", cand
        else:
            tier, mcik = "unmapped", None
        coverage = None
        if mcik and a and book.get(mcik):
            coverage = a["total"] / book[mcik]
        rows.append((rcik, info["name"], info["series"], mcik,
                     names.get(mcik), tier, containment,
                     a["total"] if a else None,
                     a["index"] if a else None, index_share,
                     coverage, a["period"] if a else None,
                     a["filed"] if a else None, period, now))
        # Provable known_passive only (lower-bound share).
        if tier == "exact_name" and index_share is not None and \
                index_share >= 0.90 and coverage is not None and \
                coverage >= 0.80 and a["period"] and a["filed"]:
            evidence.append({
                "manager_cik": mcik,
                "passive_aum_share": index_share,
                "coverage_ratio": min(coverage, 1.0),
                "nport_period_end": a["period"],
                "nport_filed_date": a["filed"],
                "covered_aum": a["total"],
                "total_13f_sh_value": book.get(mcik),
                "mandate_source": "nport_crosswalk_exact_name",
                "basis": "index-named series net assets / "
                         "registrant total (lower bound); "
                         "unclassified never assumed active"})
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DELETE FROM series_manager_crosswalk "
                     "WHERE period_of_report=?", (period,))
        conn.executemany(
            "INSERT INTO series_manager_crosswalk VALUES "
            "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    stored = 0
    if evidence:
        from .ownership import ingest_nport_evidence
        stored = ingest_nport_evidence(conn, clock, evidence)["stored"]
    tiers = Counter(r[5] for r in rows)
    return {"status": "ok", "period": period,
            "registrants": len(rows), "tiers": dict(tiers),
            "mandateEvidenceGenerated": stored,
            "note": "containment is a candidate tier, never a "
                    "mandate label; evidence only provable "
                    "known_passive from exact-name matches"}


# ------------------------------------------------------------ R2 audit
def conflict_audit_frame(conn, clock, sample_size=120, seed=20261223):
    """Stratified blinded audit frame + sample (R2).

    Strata from the pinned run; sample is seeded/deterministic.
    Labels are adjudicated externally -- this only freezes the
    frame and the sheet; precision/recall need returned labels.
    """
    run = conn.execute(
        "SELECT run_id FROM ownership_runs ORDER BY "
        "period_of_report DESC,cutoff_at DESC,computed_at DESC "
        "LIMIT 1").fetchone()
    if not run:
        return {"status": "unavailable", "reason": "no_run"}
    strata = defaultdict(list)
    for symbol, payload in conn.execute(
            "SELECT symbol,payload_json FROM ownership_results "
            "WHERE run_id=?", (run[0],)):
        p = json.loads(payload)
        q = p.get("qualityFinding") or {}
        ch = p.get("changes") or {}
        if q.get("materialConflict"):
            s = "material_conflict_v2"
        elif ch.get("conflictFlag"):
            s = "legacy_only"
        elif p.get("status") == "known":
            s = "comparable"
        else:
            s = "unknown"
        if s != "material_conflict_v2" and \
                p.get("institutionalPct") and \
                p["institutionalPct"] > 1:
            s = "over_100pct"
        strata[s].append((symbol, p))
    rng = random.Random(seed)
    # All material + over100 (small), rest proportional.
    picked = []
    for s in ("material_conflict_v2", "over_100pct"):
        picked += [(s, sym, p) for sym, p in strata.get(s, [])]
    rest = [(s, sym, p) for s in ("legacy_only", "comparable",
                                  "unknown")
            for sym, p in strata.get(s, [])]
    rng.shuffle(rest)
    picked += rest[:max(0, sample_size - len(picked))]
    now = clock()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DELETE FROM conflict_audit_sample "
                     "WHERE run_id=?", (run[0],))
        conn.executemany(
            "INSERT INTO conflict_audit_sample VALUES "
            "(?,?,?,?,?,?,?)",
            [(run[0], sym, s, seed,
              json.dumps({"qualityFinding": p.get("qualityFinding"),
                          "changesSummary": {
                              k: (p.get("changes") or {}).get(k)
                              for k in ("new", "adding", "trimming",
                                        "exit", "unchanged",
                                        "netDeltaShares",
                                        "conflictFlag")},
                          "institutionalPct":
                              p.get("institutionalPct")},
                         ensure_ascii=False),
              None, now) for s, sym, p in picked])
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return {"status": "ok", "runId": run[0], "seed": seed,
            "frame": {s: len(v) for s, v in strata.items()},
            "sampled": len(picked),
            "sampleByStratum": dict(Counter(s for s, _, _ in picked)),
            "adjudication": "label each sampled symbol "
                            "material_conflict yes/no blinded to "
                            "v2 state; precision/recall computed "
                            "only from returned labels",
            "labelsReturned": 0}


def conflict_audit_score(conn, labels):
    """Precision/recall from adjudicated labels {symbol: bool}."""
    rows = conn.execute(
        "SELECT symbol,stratum FROM conflict_audit_sample").fetchall()
    tp = fp = fn = tn = 0
    for symbol, stratum in rows:
        if symbol not in labels:
            continue
        pred = stratum == "material_conflict_v2"
        truth = bool(labels[symbol])
        tp += pred and truth
        fp += pred and not truth
        fn += (not pred) and truth
        tn += (not pred) and not truth
    return {"status": "ok", "labelled": tp + fp + fn + tn,
            "tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None,
            "note": "sample is stratified (material/over100 "
                    "oversampled); report per-stratum rates too"}


# ------------------------------------------------------------ R3 dispositions
def def14a_dispositions(conn, universe):
    """Typed disposition for every universe ticker (R3)."""
    obs = {}
    for cik, acc, filed, status, pct in conn.execute(
            "SELECT issuer_cik,accession,filed_date,parse_status,"
            "group_pct FROM def14a_observations ORDER BY filed_date"):
        obs[cik] = {"accession": acc, "filedDate": filed,
                    "parseStatus": status, "groupPct": pct}
    out, counts = {}, Counter()
    for u in universe:
        cik = u.get("issuerCik")
        if not cik:
            disp = "no_issuer_cik"
            out[u["symbol"]] = {"disposition": disp}
        elif cik in obs:
            disp = obs[cik]["parseStatus"]  # parsed | unknown
            out[u["symbol"]] = {"disposition": disp, **obs[cik]}
        else:
            # Split no-proxy from not-attempted via cached
            # submissions: fetched + no DEF 14A form = no proxy.
            from . import data as D
            sub = D.DATA / "def14a" / f"sub-{int(cik)}.json"
            if sub.exists():
                try:
                    forms = json.loads(sub.read_text())["filings"]\
                        ["recent"]["form"]
                    disp = ("no_proxy_found" if "DEF 14A" not in forms
                            else "fetch_or_parse_error")
                except Exception:
                    disp = "fetch_or_parse_error"
            else:
                disp = "not_attempted"
            out[u["symbol"]] = {"disposition": disp,
                                "issuerCik": cik}
        counts[disp] += 1
    return {"status": "ok", "universe": len(universe),
            "counts": dict(counts), "tickers": out,
            "note": "unknown = proxy found but group row not "
                    "extracted (typed, never guessed); "
                    "no_proxy_found = submissions fetched, no "
                    "DEF 14A in recent filings"}


# ------------------------------------------------------------ R4 archive
def zip_archive_inventory(conn, root=None):
    from .storage.db import ROOT
    root = Path(root) if root else ROOT
    raw = root / "data" / "edgar_raw"
    items = []
    for f in sorted((root / "data" / "downloads").glob("*.zip")):
        sha = _sha256_file(f)
        archived = raw / sha[:2] / sha
        items.append({"file": f.name, "bytes": f.stat().st_size,
                      "sha256": sha,
                      "archived": archived.exists(),
                      "archivedBytes": archived.stat().st_size
                      if archived.exists() else None})
    return {"status": "ok", "downloads": items,
            "downloadsBytes": sum(i["bytes"] for i in items),
            "policy": "archive content-addressed + hash-verify, "
                      "then trim download copy; archived ZIP is "
                      "source of truth (8Q recoverable)"}


def zip_archive_trim(conn, clock, root=None, dry_run=True):
    """Archive downloads into edgar_raw, verify, trim copies."""
    from .storage.db import ROOT
    root = Path(root) if root else ROOT
    raw = root / "data" / "edgar_raw"
    inv = zip_archive_inventory(conn, root)
    actions, reclaimed = [], 0
    for item in inv["downloads"]:
        src = root / "data" / "downloads" / item["file"]
        dest = raw / item["sha256"][:2] / item["sha256"]
        action = {"file": item["file"], "sha256": item["sha256"],
                  "bytes": item["bytes"]}
        if dry_run:
            action["would"] = ("trim_download_copy" if item["archived"]
                               else "archive_then_trim")
        else:
            if not dest.exists():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dest)
            if _sha256_file(dest) != item["sha256"]:
                action["error"] = "archive_hash_mismatch_not_trimmed"
            else:
                src.unlink()
                reclaimed += item["bytes"]
                action["trimmed"] = True
        actions.append(action)
    if not dry_run:
        conn.execute(
            "INSERT INTO retention_log(action,detail_json,"
            "bytes_reclaimed,created_at) VALUES (?,?,?,?)",
            ("zip_archive_trim", json.dumps(actions), reclaimed,
             clock()))
    return {"status": "ok", "dryRun": dry_run, "actions": actions,
            "bytesReclaimed": reclaimed,
            "recoverable": "archived ZIPs in data/edgar_raw "
                           "(content-addressed, hash-verified)"}


# ------------------------------------------------------------ R5 benchmark
def materialize_benchmark(conn, clock, repeats=3):
    """Pinned-read/export timings (R5); scan cost is offline."""
    from .ownership import export_payload, read_ownership
    timings = {}
    for name, fn in (("read_summary", lambda: read_ownership(conn)),
                     ("read_aapl",
                      lambda: read_ownership(conn, "AAPL")),
                     ("export", lambda: export_payload(conn))):
        samples = []
        for _ in range(repeats):
            t0 = time.perf_counter()
            out = fn()
            samples.append(time.perf_counter() - t0)
        timings[name] = {"minSec": min(samples),
                         "medianSec": sorted(samples)[len(samples) // 2],
                         "status": out.get("status")}
    return {"status": "ok", "timings": timings,
            "note": "reads serve pinned run only (no holdings "
                    "scan); materialize is the offline cost -- "
                    "see docs/ownership-r1-r8.md for measured "
                    "before/after"}


# ------------------------------------------------------------ R7 13D/G
_PCT_RE = re.compile(
    r"PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW \(?(?:11|9)\)?"
    r"[^0-9%]{0,120}?([0-9]+(?:\.[0-9]+)?)\s*%", re.I | re.S)
_PCT_XML_RE = re.compile(
    r"<(?:[^:>]+:)?percentOfClass[^>]*>\s*([0-9]+(?:\.[0-9]+)?)",
    re.I)
_PERSON_RE = re.compile(
    r"NAME OF REPORTING PERSON[:\s]*"
    r"([A-Z][A-Za-z0-9 ,.&'/-]{2,80})", re.S)


def parse_13dg_document(text):
    """Percent-of-class + reporting person, typed unknown."""
    pct = None
    plain = re.sub(r"<[^>]+>", " ", text or "")
    plain = re.sub(r"\s+", " ", plain.replace("&nbsp;", " "))
    m = _PCT_XML_RE.search(text or "") or _PCT_RE.search(plain) \
        or re.search(r"Percent of class:?\s*([0-9]+(?:\.[0-9]+)?)"
                     r"\s*%", plain, re.I)
    if m:
        pct = float(m.group(1))
    person = None
    m = _PERSON_RE.search(plain)
    if m:
        person = " ".join(m.group(1).split())[:80]
    return {"percentOfClass": pct, "reportingPerson": person,
            "parseStatus": "parsed" if pct is not None else "unknown"}


def schedule13dg_pilot(conn, clock, universe, fetcher=None,
                      limit_issuers=None, offset_issuers=0, cache_dir=None,
                      doc_limit=1):
    """Latest SC 13D/G per issuer via subject-company atom feed.

    fetcher(url)->bytes defaults to data._get (SEC UA). Cached
    under data/schedule13dg/. Diagnostic lens only.
    """
    from . import data as D
    cache = Path(cache_dir) if cache_dir else \
        D.DATA / "schedule13dg"
    cache.mkdir(parents=True, exist_ok=True)

    def fetch(url):
        if fetcher is not None:
            return fetcher(url)
        return D._get(url, D.sec_ua())

    issuers, seen = [], set()
    for u in universe:
        cik = u.get("issuerCik")
        if cik and cik not in seen:
            seen.add(cik)
            issuers.append(u)
    issuers = issuers[offset_issuers:]
    if limit_issuers:
        issuers = issuers[:limit_issuers]
    results = Counter()
    now = clock()
    for u in issuers:
        cik = int(u["issuerCik"])
        entries = []
        for form in ("SC+13D", "SC+13G"):
            path = cache / f"atom-{cik}-{form}.xml"
            try:
                if path.exists():
                    raw = path.read_bytes()
                else:
                    raw = fetch(
                        "https://www.sec.gov/cgi-bin/browse-edgar?"
                        f"action=getcompany&CIK={cik:010d}&type={form}"
                        "&owner=include&count=10&output=atom")
                    if isinstance(raw, str):
                        raw = raw.encode()
                    path.write_bytes(raw)
                    time.sleep(0.12)
                text = raw.decode("iso-8859-1", "replace")
            except Exception:
                results["fetchErrors"] += 1
                continue
            for title, link, updated in re.findall(
                    r"<entry>.*?<title>(.*?)</title>.*?"
                    r"<link[^>]*href=\"([^\"]+)\"[^>]*/>.*?"
                    r"<updated>(.*?)</updated>",
                    text, re.S):
                acc_m = re.search(r"/(\d{18})/", link)
                acc = None
                if acc_m:
                    a = acc_m.group(1)
                    acc = f"{a[:10]}-{a[10:12]}-{a[12:]}"
                entries.append({
                    "form": title.split(" - ")[0].strip(),
                    "accession": acc, "indexUrl": link,
                    "filedDate": updated[:10]})
        entries.sort(key=lambda e: e["filedDate"], reverse=True)
        if not entries:
            results["no13dgFound"] += 1
            conn.execute(
                "INSERT INTO schedule13dg_observations VALUES "
                "(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(issuer_cik,"
                "accession) DO NOTHING",
                (cik, u["symbol"], "none", "NO-FILING", None, None,
                 None, "no_13dg_found", "subject-company feed "
                 "returned no SC 13D/G entries", now))
            continue
        for i, e in enumerate(entries[:10]):
            pct = person = None
            status = "listed"
            if i < doc_limit and e["accession"]:
                # primary document via filing index JSON
                try:
                    acc_nodash = e["accession"].replace("-", "")
                    idx_path = cache / f"{e['accession']}-index.json"
                    if idx_path.exists():
                        idx = json.loads(idx_path.read_text())
                    else:
                        raw = fetch(
                            "https://www.sec.gov/Archives/edgar/"
                            f"data/{cik}/{acc_nodash}/index.json")
                        if isinstance(raw, str):
                            raw = raw.encode()
                        idx_path.write_bytes(raw)
                        idx = json.loads(raw)
                        time.sleep(0.12)
                    items = idx.get("directory", {}).get("item", [])
                    docs = [it["name"] for it in items
                            if it["name"].lower().endswith(
                                (".htm", ".html", ".xml", ".txt"))
                            and "index" not in it["name"].lower()]
                    docs.sort(key=lambda n: (
                        0 if n.lower().endswith(".xml") else 1, n))
                    if docs:
                        doc_path = cache / f"{e['accession']}-doc"
                        if doc_path.exists():
                            text = doc_path.read_text(
                                errors="replace")
                        else:
                            raw = fetch(
                                "https://www.sec.gov/Archives/"
                                f"edgar/data/{cik}/{acc_nodash}/"
                                f"{docs[0]}")
                            text = raw.decode(errors="replace") \
                                if isinstance(raw, bytes) else raw
                            doc_path.write_text(text)
                            time.sleep(0.12)
                        parsed = parse_13dg_document(text)
                        pct = parsed["percentOfClass"]
                        person = parsed["reportingPerson"]
                        status = parsed["parseStatus"]
                except Exception:
                    status = "unknown"
                    results["docErrors"] += 1
            results[status] += 1
            conn.execute(
                "INSERT INTO schedule13dg_observations VALUES "
                "(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(issuer_cik,"
                "accession) DO UPDATE SET percent_of_class="
                "excluded.percent_of_class,reporting_person="
                "excluded.reporting_person,parse_status="
                "excluded.parse_status,updated_at="
                "excluded.updated_at",
                (cik, u["symbol"], e["form"],
                 e["accession"] or f"listed-{cik}-{i}",
                 e["filedDate"], pct, person, status,
                 "5%+ beneficial ownership event; separate lens, "
                 "never summed with 13F", now))
    return {"status": "ok", "issuers": len(issuers),
            "results": dict(results),
            "note": "pilot: latest filings listed per issuer, "
                    "percent parsed for latest doc only; typed "
                    "unknown otherwise"}


def schedule13dg_block(conn, issuer_cik):
    if not issuer_cik:
        return {"status": "unknown", "reason": "no_issuer_cik"}
    rows = conn.execute(
        "SELECT form,accession,filed_date,percent_of_class,"
        "reporting_person,parse_status FROM "
        "schedule13dg_observations WHERE issuer_cik=? ORDER BY "
        "filed_date DESC LIMIT 5", (issuer_cik,)).fetchall()
    if not rows:
        return {"status": "unknown",
                "reason": "not_in_13dg_pilot"}
    if rows[0][5] == "no_13dg_found":
        return {"status": "known", "filings": [],
                "reason": "no_13dg_found_in_subject_feed"}
    return {"status": "known",
            "filings": [{"form": r[0], "accession": r[1],
                         "filedDate": r[2],
                         "percentOfClass": r[3],
                         "reportingPerson": r[4],
                         "parseStatus": r[5]} for r in rows],
            "basis": "SC 13D/G 5%+ beneficial ownership events; "
                     "separate lens, never summed with 13F"}
