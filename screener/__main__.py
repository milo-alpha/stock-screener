import argparse, json
from datetime import date
from pathlib import Path
from .scan import finalize_can_slim_report, run_scan, render_markdown
from . import sentiment_fetch as SENT

def main():
    ap = argparse.ArgumentParser(prog="screener")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sc = sub.add_parser("scan")
    sc.add_argument("--limit", type=int, default=None)
    sc.add_argument("--offline", action="store_true")
    sc.add_argument("--out-dir",
                    default=str(Path(__file__).resolve().parent.parent / "outputs"),
                    help="report output dir (default: <project>/outputs)")
    sc.add_argument("--suffix", default="", help="e.g. _enriched")
    sc.add_argument("--publish-release", action="store_true",
                    help="Phase 2: attach stable securityIds and atomically "
                         "publish this scan as the current release")
    ps = sub.add_parser("pattern-scan",
                        help="multi-timeframe (daily/weekly/monthly) "
                             "pattern + RR export from cached daily bars; "
                             "1H/4H unavailable (no source, no scraping)")
    ps.add_argument("--offline", action="store_true")
    ps.add_argument("--limit", type=int, default=None)
    ps.add_argument("--out", default="outputs/pattern-scan.json")
    fb = sub.add_parser("fetch-bundle",
                        help="fetch CNN+FRED into immutable data/bundles/<ts>/")
    fb.add_argument("--input-start", default=SENT.FRED_INPUT_START)
    hd = sub.add_parser("holders",
                        help="read Yahoo holders cache (H4: never fetches, never enqueues)")
    hd.add_argument("symbols", nargs="+")
    hw = sub.add_parser("holders-worker",
                        help="run gated Yahoo holders jobs (Phase 1 containment)")
    hw.add_argument("--once", action="store_true",
                    help="process at most one job (default: drain due jobs)")
    hs = sub.add_parser("holders-schedule",
                        help="Yahoo routine sweep: DISABLED by "
                             "default (diagnostics only, zero "
                             "routine jobs)")
    hs.add_argument("symbols", nargs="*",
                    help="symbols (default: whole registry universe)")
    hs.add_argument("--cycle-days", type=float, default=7.0)
    hs.add_argument("--force", action="store_true")
    hs.add_argument("--allow-routine-yahoo", action="store_true",
                    help="explicitly opt in to enqueueing routine "
                         "Yahoo jobs (default: enqueue nothing)")
    sub.add_parser("holders-cancel-routine",
                   help="retire pending routine Yahoo jobs "
                        "(never runs the worker)")
    odist = sub.add_parser(
        "ownership-distribution",
        help="SEC 13F primary ownership distribution export "
             "from pinned profile (diagnostic-only)")
    odist.add_argument("--in", dest="in_path",
                       default="outputs/ownership-profile.json")
    odist.add_argument("--out",
                       default="outputs/ownership-distribution.json")
    oadv = sub.add_parser(
        "ownership-adviser-mapping",
        help="N-CEN/ADV exact adviser mapping (fail-closed, "
             "source facts only, no mandate labels)")
    oadv.add_argument("--download", action="store_true",
                      help="sequentially download/cache SEC "
                           "N-CEN + ADV sources first")
    oadv.add_argument("--cache-dir",
                      default="data/adviser_mapping")
    sub.add_parser("ownership-conflict-pack",
                   help="blinded conflict-audit pack + internal "
                        "two-axis labels (not human)")
    sub.add_parser("i-v2-shadow",
                   help="I v2 candidate shadow ledger + v1 "
                        "migration (never gates)")
    chal = sub.add_parser(
        "i-challenger-shadow",
        help="I v2 primary challenger shadow + audit + "
             "capped-hurdle sensitivity (never gates)")
    chal.add_argument("--out", default=None,
                      help="also write full JSON incl. "
                           "latestRows to this path")
    sub.add_parser("conflict-audit-batch30",
                   help="blinded 30-case conflict audit batch")
    for _name, _help in (
            ("conflict-audit-import",
             "import reviewer/adjudicator labels JSON"),
            ("prospectus-signoff-import",
             "import prospectus signoff JSON"),
            ("prospectus-batch2-signoff-import",
             "import prospectus batch2 signoff JSON")):
        _p = sub.add_parser(_name, help=_help)
        _p.add_argument("path")
        _p.add_argument("--kind", default="reviewer")
    sub.add_parser("conflict-audit-checkpoint",
                   help="audit agreement/precision checkpoint")
    sub.add_parser("prospectus-pilot",
                   help="10-series prospectus mandate pilot")
    sub.add_parser("prospectus-batch2",
                   help="next-40 prospectus mandate batch")
    bp = sub.add_parser("sec13f-backfill-plan",
                        help="H2 eight-quarter 13F backfill plan")
    bp.add_argument("--latest-period", default=None)
    bp.add_argument("--quarters", type=int, default=8)
    rc = sub.add_parser("sec13f-reconcile",
                        help="H2 reconcile ledger vs bulk ZIP inventory")
    rc.add_argument("zip")
    rc.add_argument("--period", required=True)
    dn = sub.add_parser("holdings-denominators",
                        help="H3 four denominators + QoQ comparisons")
    dn.add_argument("--period", default=None)
    dn.add_argument("--prior-period", default=None)
    dn.add_argument("--cutoff", default=None)
    sub.add_parser("holdings-drills", help="H5 recovery/load drills")
    ish = sub.add_parser("i-shadow",
                        help="I v1 shadow ledger from the pinned "
                             "materialized run (deadline-bounded, "
                             "never scans holdings_13f)")
    ish.add_argument("--deadline-seconds", type=float, default=10.0)
    ish.add_argument("--expected", type=int, default=518,
                     help="ledger must reconcile to this N")
    ish.add_argument("--run-id", default=None)
    imat = sub.add_parser("i-materialize",
                          help="offline: fold holdings_13f_cusip_agg "
                               "into a pinned I shadow run")
    imat.add_argument("--kind", default="manual",
                      choices=("manual", "scheduled_candidate"))
    imat.add_argument("--period", default=None)
    imat.add_argument("--prior-period", default=None)
    imat.add_argument("--cutoff", type=float, default=None,
                      help="aggregate cutoff_at epoch")
    imat.add_argument("--deadline-seconds", type=float, default=30.0)
    od = sub.add_parser("ownership-dimension",
                        help="extract manager CIK->name dimension "
                             "from archived 13F bulk ZIP COVERPAGE")
    od.add_argument("zips", nargs="*",
                    help="bulk ZIPs (default: archived edgar_raw ZIPs)")
    ox = sub.add_parser("ownership-xbrl-fetch",
                        help="fetch XBRL shares-outstanding facts "
                             "for the current-release universe")
    ox.add_argument("--offline", action="store_true")
    om = sub.add_parser("ownership-materialize",
                        help="offline: materialize ownership Phase "
                             "0-2 + mandate proxy diagnostic run")
    om.add_argument("--period", default=None)
    om.add_argument("--prior-period", default=None)
    om.add_argument("--cutoff", type=float, default=None)
    orr = sub.add_parser("ownership-read",
                         help="read pinned ownership diagnostic "
                              "(never scans holdings_13f)")
    orr.add_argument("symbol", nargs="?", default=None)
    oe = sub.add_parser("ownership-export",
                        help="export panel-ready ownership JSON")
    oe.add_argument("--out", default="outputs/ownership-profile.json")
    onp = sub.add_parser("ownership-nport-ingest",
                         help="ingest N-PORT mandate evidence JSON "
                              "(metadata only, never holdings)")
    onp.add_argument("file")
    onb = sub.add_parser("ownership-nport-bulk",
                         help="P1: ingest SEC N-PORT bulk ZIP "
                              "(universe CUSIPs, fund lens)")
    onb.add_argument("zips", nargs="+")
    of4 = sub.add_parser("ownership-form4-bulk",
                         help="P4: ingest SEC form345 bulk ZIP "
                              "(universe issuers)")
    of4.add_argument("zips", nargs="+")
    odp = sub.add_parser("ownership-def14a-pilot",
                         help="P4: DEF 14A beneficial-ownership "
                              "pilot extraction")
    odp.add_argument("--limit", type=int, default=50)
    odp.add_argument("--offset", type=int, default=0)
    ort = sub.add_parser("ownership-retention",
                         help="P5: retention inventory / trim "
                              "(dry-run unless --trim)")
    ort.add_argument("--trim", action="store_true")
    ort.add_argument("--keep-quarters", type=int, default=8)
    for _name, _help in (
            ("ownership-baseline", "R0: baseline manifest"),
            ("ownership-crosswalk", "R1: series->manager crosswalk"),
            ("ownership-audit", "R2: conflict audit frame+sample"),
            ("ownership-def14a-dispositions",
             "R3: DEF 14A dispositions for full universe"),
            ("ownership-zip-archive",
             "R4: ZIP archive inventory/trim (dry-run unless --trim)"),
            ("ownership-benchmark", "R5: materialize/read benchmark"),
            ("ownership-13dg", "R7: SC 13D/G pilot")):
        _p = sub.add_parser(_name, help=_help)
        if _name == "ownership-zip-archive":
            _p.add_argument("--trim", action="store_true")
        if _name == "ownership-13dg":
            _p.add_argument("--limit", type=int, default=None)
            _p.add_argument("--offset", type=int, default=0)
        if _name == "ownership-crosswalk":
            _p.add_argument("zips", nargs="*")
    pp = sub.add_parser("pit-parity",
                        help="PIT parity: archive effective-accession "
                             "resolution vs independent reference")
    pp.add_argument("--period", required=True)
    pp.add_argument("--cutoff", default=None)
    fg = sub.add_parser("fear-greed",
                        help="read CNN Fear & Greed envelope (never fetches inline)")
    fw = sub.add_parser("fear-greed-worker",
                        help="run gated CNN poll jobs (Phase 3)")
    fw.add_argument("--once", action="store_true")
    rl = sub.add_parser("releases", help="list retained releases + pointer")
    rb = sub.add_parser("release-rollback", help="roll pointer back")
    rb.add_argument("release_id", nargs="?", default=None)
    ss = sub.add_parser("securities-sync",
                        help="sync stable security IDs from cached universe")
    sub.add_parser("edgar-stats",
                   help="Phase 4 EDGAR ledger/archive counts")
    si = sub.add_parser(
        "sec13f-ingest",
        help="ingest SEC 13F bulk ZIP(s) into EdgarArchive "
             "(universe-CUSIP-scoped normalized rows, raw ZIP archived)")
    si.add_argument("zips", nargs="+")
    si.add_argument("--period", action="append", required=True,
                    help="report period YYYY-MM-DD (repeatable)")
    si.add_argument("--mapping", default=None,
                    help="panel sec13f-data.json (CUSIP scope + "
                         "historical CUSIP sync)")
    si.add_argument("--all-cusips", action="store_true",
                    help="H0 market-wide: normalize every CUSIP "
                         "(~3.8-4.2M rows/window); combine with "
                         "--mapping for historical-CUSIP sync")
    sa = sub.add_parser(
        "sec13f-aggregate",
        help="H1: per-CUSIP 13F manager/panel aggregate, whole market")
    sa.add_argument("--period", default=None,
                    help="report period YYYY-MM-DD (default latest)")
    sa.add_argument("--prior-period", default=None)
    sa.add_argument("--cutoff", default=None,
                    help="evidence cutoff (default latest filed_at)")
    fd = sub.add_parser("fundamentals",
                        help="read precomputed XBRL fundamentals envelope")
    fd.add_argument("cik", type=int)
    sub.add_parser("fundamentals-worker",
                   help="Phase 5: recompute dirty fundamentals views")
    ft = sub.add_parser("features",
                        help="Phase 6: pinned descriptive features for "
                             "tickers/securityIds (never fetches)")
    ft.add_argument("symbols", nargs="+")
    ft.add_argument("--cutoff", default=None)
    isy = sub.add_parser("identifiers-sync",
                         help="sync CUSIP/FIGI identifiers from JSON "
                              "{ticker:{cusip,figi}} (13F mapping)")
    isy.add_argument("file")
    api = sub.add_parser("api", help="Phase 7: dispatch one API v1 GET")
    api.add_argument("path")
    aps = sub.add_parser("api-serve", help="Phase 7: serve API v1 (WSGI)")
    aps.add_argument("--host", default="127.0.0.1")
    aps.add_argument("--port", type=int, default=8765)
    shc = sub.add_parser("shadow-compare",
                         help="Phase 7: diff v1 rows vs legacy payload JSON")
    shc.add_argument("file", nargs="?", default=None)
    arb = sub.add_parser("api-rollback",
                         help="Phase 7: roll release pointer back")
    arb.add_argument("release_id", nargs="?", default=None)
    args = ap.parse_args()
    if args.cmd in ("features", "identifiers-sync", "api", "api-serve",
                    "shadow-compare", "api-rollback"):
        from .storage import SecurityRegistry, connect
        from .storage.clock import system_clock
        conn = connect()
        if args.cmd == "identifiers-sync":
            raw = json.loads(Path(args.file).read_text())
            items = raw.items() if isinstance(raw, dict) else (
                (r["symbol"], r) for r in raw)
            registry = SecurityRegistry(conn, system_clock)
            constituents, skipped = [], []
            for ticker, ids in items:
                if registry.by_ticker(ticker) is None:
                    skipped.append(ticker)
                    continue
                constituents.append({"symbol": ticker,
                                     "cusip": ids.get("cusip"),
                                     "figi": ids.get("figi")})
            synced = registry.sync(constituents) if constituents else {}
            print(json.dumps({"synced": len(synced),
                              "skippedUnknownTicker": skipped},
                             ensure_ascii=False))
            return
        if args.cmd == "features":
            from .features import PinnedFeatureEngine
            engine = PinnedFeatureEngine(conn, system_clock)
            registry = SecurityRegistry(conn, system_clock)
            for ident in args.symbols:
                sid = ident if registry.get(ident) else \
                    registry.by_ticker(ident)
                print(json.dumps(
                    {"ident": ident, "securityId": sid,
                     "features": engine.compute_one(
                         sid, cutoff=args.cutoff) if sid else None},
                    ensure_ascii=False))
            return
        from .api_v1 import ApiV1, make_wsgi
        api = ApiV1(conn, system_clock)
        if args.cmd == "api":
            from urllib.parse import parse_qs, urlsplit
            parts = urlsplit(args.path)
            status, headers, body = api.handle(
                "GET", parts.path, parse_qs(parts.query))
            print(json.dumps({"status": status, "headers": headers,
                              "body": body}, ensure_ascii=False))
        elif args.cmd == "api-serve":
            from wsgiref.simple_server import make_server
            print(json.dumps({"serving": f"http://{args.host}:{args.port}",
                              "flag": api.flag}), flush=True)
            make_server(args.host, args.port, make_wsgi(api)).serve_forever()
        elif args.cmd == "shadow-compare":
            legacy = json.loads(Path(args.file).read_text()) \
                if args.file else None
            print(json.dumps(api.shadow_compare(legacy),
                             ensure_ascii=False))
        else:
            print(json.dumps(api.rollback(args.release_id),
                             ensure_ascii=False))
        return
    if args.cmd in ("edgar-stats", "fundamentals", "fundamentals-worker",
                    "sec13f-ingest", "sec13f-aggregate"):
        from .storage import connect
        from .storage.clock import system_clock
        conn = connect()
        if args.cmd == "sec13f-ingest":
            from .sec13f_bulk import (ingest_bulk_zip,
                                      load_mapping_cusips,
                                      sync_historical_cusips)
            from .storage import SecurityRegistry
            cusips, per_ticker = (None, {})
            if args.mapping:
                cusips, per_ticker = load_mapping_cusips(args.mapping)
                if args.all_cusips:
                    cusips = None  # market-wide; mapping = history sync
            elif not args.all_cusips:
                ap.error("sec13f-ingest needs --mapping or --all-cusips")
            for z in args.zips:
                print(json.dumps(
                    ingest_bulk_zip(conn, system_clock, z, args.period,
                                    cusips=cusips), ensure_ascii=False))
            if per_ticker and len(args.period) >= 2:
                added = sync_historical_cusips(
                    conn, system_clock, per_ticker,
                    SecurityRegistry(conn, system_clock),
                    valid_from=min(args.period),
                    valid_to=max(args.period))
                print(json.dumps({"historicalCusipsSynced": added},
                                 ensure_ascii=False))
            return
        if args.cmd == "sec13f-aggregate":
            from .sec13f_bulk import aggregate_cusips
            print(json.dumps(
                aggregate_cusips(conn, system_clock, period=args.period,
                                 prior_period=args.prior_period,
                                 cutoff=args.cutoff),
                ensure_ascii=False))
            return
        if args.cmd == "edgar-stats":
            from .edgar_archive import EdgarArchive
            print(json.dumps(EdgarArchive(conn, system_clock).stats(),
                             ensure_ascii=False))
        else:
            from .fundamentals_xbrl import FundamentalsStore
            store = FundamentalsStore(conn, system_clock)
            print(json.dumps(
                store.read(args.cik) if args.cmd == "fundamentals"
                else store.process_dirty(), ensure_ascii=False))
        return
    if args.cmd in ("fear-greed", "fear-greed-worker", "releases",
                    "release-rollback", "securities-sync"):
        from .storage import ReleaseStore, SecurityRegistry, connect
        from .storage.clock import system_clock
        conn = connect()
        if args.cmd.startswith("fear-greed"):
            from .providers.cnn_fear_greed import FearGreedService
            svc = FearGreedService(conn, system_clock)
            if args.cmd == "fear-greed":
                print(json.dumps(svc.read(), ensure_ascii=False))
            else:
                while True:
                    res = svc.run_once()
                    print(json.dumps(res, ensure_ascii=False))
                    if args.once or res is None or res.get("status") in (
                            "disabled", "gate_blocked", "rate_limited"):
                        break
        elif args.cmd == "securities-sync":
            from . import data as D
            snap = D.fetch_universe(offline=True)
            ids = SecurityRegistry(conn, system_clock).sync(
                snap["constituents"], D.fetch_ticker_cik(offline=True))
            print(json.dumps({"synced": len(ids)}, ensure_ascii=False))
        else:
            store = ReleaseStore(conn, system_clock)
            if args.cmd == "releases":
                print(json.dumps({"current": store.current_id(),
                                  "previous": store.previous_id(),
                                  "releases": store.list()},
                                 ensure_ascii=False))
            else:
                print(json.dumps(store.rollback(args.release_id),
                                 ensure_ascii=False))
        return
    if args.cmd in ("ownership-dimension", "ownership-xbrl-fetch",
                    "ownership-materialize", "ownership-read",
                    "ownership-export", "ownership-nport-ingest",
                    "ownership-nport-bulk", "ownership-form4-bulk",
                    "ownership-def14a-pilot", "ownership-retention",
            "ownership-baseline", "ownership-crosswalk",
            "ownership-audit", "ownership-def14a-dispositions",
            "ownership-zip-archive", "ownership-benchmark",
            "ownership-13dg"):
        from .storage import connect
        from .storage.clock import system_clock
        from . import ownership as OWN
        conn = connect()
        if args.cmd == "ownership-dimension":
            out = OWN.extract_manager_dimension(
                conn, system_clock, zip_paths=args.zips or None)
        elif args.cmd == "ownership-xbrl-fetch":
            universe, _release = OWN._default_universe(
                conn, system_clock)
            sl = OWN._agg_slice(conn, None, None, None)
            out = OWN.fetch_shares_outstanding(
                conn, system_clock, universe,
                sl["period_of_report"], float(sl["cutoff_at"]),
                offline=args.offline)
        elif args.cmd == "ownership-materialize":
            out = OWN.materialize_ownership(
                conn, system_clock, period=args.period,
                prior_period=args.prior_period, cutoff=args.cutoff)
        elif args.cmd == "ownership-read":
            out = OWN.read_ownership(conn, args.symbol)
        elif args.cmd == "ownership-nport-bulk":
            from .nport import ingest_nport_zip
            cusips = [r[0] for r in conn.execute(
                "SELECT DISTINCT id_value FROM security_identifiers "
                "WHERE id_type='cusip'")]
            out = {"status": "ok", "results": [
                ingest_nport_zip(conn, system_clock, z, cusips)
                for z in args.zips]}
        elif args.cmd == "ownership-form4-bulk":
            from .insider import ingest_form345_zip
            universe, _r = OWN._default_universe(conn, system_clock)
            ciks = [u["issuerCik"] for u in universe]
            out = {"status": "ok", "results": [
                ingest_form345_zip(conn, system_clock, z, ciks)
                for z in args.zips]}
        elif args.cmd == "ownership-def14a-pilot":
            from .insider import def14a_pilot
            universe, _r = OWN._default_universe(conn, system_clock)
            out = def14a_pilot(conn, system_clock, universe,
                               limit=args.limit, offset=args.offset)
        elif args.cmd == "ownership-retention":
            out = OWN.retention_trim(
                conn, system_clock,
                keep_quarters=args.keep_quarters,
                dry_run=not args.trim)
            out["inventory"] = OWN.retention_inventory(conn)
        elif args.cmd.startswith("ownership-") and args.cmd in (
                "ownership-baseline", "ownership-crosswalk",
                "ownership-audit", "ownership-def14a-dispositions",
                "ownership-zip-archive", "ownership-benchmark",
                "ownership-13dg"):
            from . import ownership_r as OR
            if args.cmd == "ownership-baseline":
                out = OR.baseline_manifest(conn)
            elif args.cmd == "ownership-crosswalk":
                zips = args.zips or [
                    "data/downloads/2026q2_nport.zip",
                    "data/downloads/2026q3_nport.zip"]
                zips = [z for z in zips if Path(z).exists()]
                if not args.zips and conn.execute(
                        "SELECT COUNT(*) FROM nport_series_assets"
                        ).fetchone()[0]:
                    zips = []  # assets already extracted
                out = {"assets": OR.extract_series_assets(
                    conn, system_clock, zips) if zips else None,
                    "crosswalk": OR.build_crosswalk(
                        conn, system_clock)}
            elif args.cmd == "ownership-audit":
                out = OR.conflict_audit_frame(conn, system_clock)
            elif args.cmd == "ownership-def14a-dispositions":
                universe, _r = OWN._default_universe(
                    conn, system_clock)
                out = OR.def14a_dispositions(conn, universe)
                out.pop("tickers", None)
            elif args.cmd == "ownership-zip-archive":
                out = OR.zip_archive_trim(
                    conn, system_clock, dry_run=not args.trim)
            elif args.cmd == "ownership-benchmark":
                out = OR.materialize_benchmark(conn, system_clock)
            else:
                universe, _r = OWN._default_universe(
                    conn, system_clock)
                out = OR.schedule13dg_pilot(
                    conn, system_clock, universe,
                    limit_issuers=args.limit,
                    offset_issuers=args.offset)
        elif args.cmd == "ownership-nport-ingest":
            raw = json.loads(Path(args.file).read_text())
            records = raw if isinstance(raw, list) else raw["records"]
            out = OWN.ingest_nport_evidence(
                conn, system_clock, records)
        else:
            out = OWN.export_payload(conn)
            if out.get("status") == "ok":
                dest = Path(args.out)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(json.dumps(
                    out, ensure_ascii=False, indent=1))
                out = {"status": "ok", "runId": out["runId"],
                       "tickers": len(out["tickers"]),
                       "out": str(dest),
                       "counts": out.get("counts")}
        print(json.dumps(out, ensure_ascii=False))
        if out.get("status") != "ok":
            raise SystemExit(2)
        return
    if args.cmd in ("sec13f-backfill-plan", "sec13f-reconcile",
                    "holdings-denominators", "holdings-drills",
                    "i-shadow", "i-materialize", "pit-parity"):
        from .storage import connect
        from .storage.clock import system_clock
        from . import institutional_ops as OPS
        conn = connect()
        if args.cmd in ("i-shadow", "i-materialize"):
            from .i_shadow import materialize_i_shadow, read_i_shadow
            if args.cmd == "i-materialize":
                out = materialize_i_shadow(
                    conn, system_clock, kind=args.kind,
                    period=args.period, prior_period=args.prior_period,
                    cutoff=args.cutoff,
                    deadline_seconds=args.deadline_seconds)
            else:
                out = read_i_shadow(
                    conn, deadline_seconds=args.deadline_seconds,
                    expected=args.expected, run_id=args.run_id)
            print(json.dumps(out, ensure_ascii=False))
            if out.get("status") != "ok":
                raise SystemExit(2)
            return
        if args.cmd == "pit-parity":
            from .edgar_archive import EdgarArchive, _epoch
            from .institutional import effective_accessions_at
            cutoff = system_clock() if args.cutoff is None else _epoch(args.cutoff)
            archive = EdgarArchive(conn, system_clock)
            eff, quar, notices = archive.effective_accessions(
                args.period, cutoff)
            filings = [dict(r) for r in conn.execute(
                "SELECT accession,form,filer_cik,period_of_report,"
                "filed_at,amendment_type FROM edgar_filings "
                "WHERE form LIKE '13F%' AND period_of_report=? "
                "AND parse_status='parsed'", (args.period,))]
            ref, ref_quar, ref_notices = effective_accessions_at(
                filings, cutoff)
            ref_eff = {m: accs for (m, _), accs in ref.items()}
            print(json.dumps({
                "period": args.period, "cutoff": cutoff,
                "parity": eff == ref_eff
                and sorted(quar) == sorted(m for m, _ in ref_quar),
                "effectiveManagers": len(eff),
                "quarantined": len(quar), "notices": len(notices)},
                ensure_ascii=False))
            return
        if args.cmd == "sec13f-backfill-plan":
            out = OPS.backfill_plan(conn, args.latest_period,
                                    args.quarters)
        elif args.cmd == "sec13f-reconcile":
            out = OPS.reconcile(
                conn, system_clock, args.period,
                OPS.expected_accessions_from_zip(args.zip, args.period),
                source=f"bulk-zip:{args.zip}")
        elif args.cmd == "holdings-denominators":
            out = OPS.denominators(conn, system_clock, args.period,
                                   args.prior_period, args.cutoff)
        else:
            out = OPS.run_drills(conn, system_clock)
        print(json.dumps(out, ensure_ascii=False))
        return
    if args.cmd in ("ownership-distribution",
                    "ownership-adviser-mapping",
                    "ownership-conflict-pack", "i-v2-shadow",
                    "i-challenger-shadow",
                    "conflict-audit-batch30",
                    "conflict-audit-import",
                    "conflict-audit-checkpoint",
                    "prospectus-pilot",
                    "prospectus-signoff-import",
                    "prospectus-batch2",
                    "prospectus-batch2-signoff-import"):
        from .storage import connect
        from .storage.clock import system_clock
        if args.cmd == "ownership-distribution":
            from .ownership_distribution import export_distribution
            out = export_distribution(args.in_path, args.out)
        elif args.cmd == "ownership-adviser-mapping":
            from . import adviser_mapping as AM
            manifest = None
            if args.download:
                manifest = AM.download_sources(args.cache_dir)
                if manifest.get("status") != "ok":
                    print(json.dumps(manifest, ensure_ascii=False))
                    raise SystemExit(2)
                ncen_zips = manifest["ncenZips"]
                adv_zips = manifest["advZips"]
            else:
                cache = Path(args.cache_dir)
                ncen_zips = [str(cache / f"{q}_ncen.zip")
                             for q in AM.DEFAULT_QUARTERS]
                adv_zips = [str(p) for p in sorted(
                    cache.glob("ia*.zip"))]
            out = AM.build_adviser_mapping(
                connect(), system_clock, ncen_zips, adv_zips)
            if manifest:
                out["sources"] = manifest["sources"]
        elif args.cmd == "ownership-conflict-pack":
            from .conflict_audit_pack import build_pack
            out = build_pack(connect(), system_clock)
        elif args.cmd == "i-challenger-shadow":
            from .i_challenger_shadow import \
                compute_challenger_shadow
            out = compute_challenger_shadow(
                connect(), system_clock)
            if args.out:
                Path(args.out).parent.mkdir(
                    parents=True, exist_ok=True)
                Path(args.out).write_text(
                    json.dumps(out, ensure_ascii=False),
                    encoding="utf-8")
            out = {k: v for k, v in out.items()
                   if k != "latestRows"}
        elif args.cmd.startswith(("conflict-audit",
                                  "prospectus")):
            from . import audit_pilot as AP
            conn = connect()
            if args.cmd == "conflict-audit-batch30":
                out = AP.build_batch30(conn, system_clock)
            elif args.cmd == "conflict-audit-import":
                out = AP.import_reviews(
                    conn, system_clock,
                    json.loads(Path(args.path).read_text()),
                    kind=args.kind)
            elif args.cmd == "conflict-audit-checkpoint":
                out = AP.audit_checkpoint(conn, system_clock)
            elif args.cmd == "prospectus-pilot":
                out = AP.run_prospectus_pilot(conn, system_clock)
            elif args.cmd == "prospectus-batch2":
                out = AP.run_prospectus_batch2(conn, system_clock)
            elif args.cmd == "prospectus-batch2-signoff-import":
                out = AP.import_signoffs(
                    conn, system_clock,
                    json.loads(Path(args.path).read_text()),
                    out="outputs/prospectus-batch2.json",
                    table="prospectus_batch2_signoffs")
            else:
                out = AP.import_signoffs(
                    conn, system_clock,
                    json.loads(Path(args.path).read_text()))
        else:
            from .i_v2_shadow import compute_v2_shadow
            out = compute_v2_shadow(connect(), system_clock)
        print(json.dumps(out, ensure_ascii=False))
        if out.get("status") != "ok":
            raise SystemExit(2)
        return
    if args.cmd in ("holders", "holders-worker", "holders-schedule",
                    "holders-cancel-routine"):
        from .storage import connect
        from .storage.clock import system_clock
        from .providers.yahoo_holders import HoldersService
        svc = HoldersService(connect(), system_clock)
        if args.cmd == "holders":
            for s in args.symbols:
                print(json.dumps(svc.read(s), ensure_ascii=False))
        elif args.cmd == "holders-cancel-routine":
            print(json.dumps(svc.cancel_pending_routine_jobs(),
                             ensure_ascii=False))
        elif args.cmd == "holders-schedule":
            out = (svc.schedule(
                args.symbols, cycle_days=args.cycle_days,
                force=args.force,
                allow_routine=args.allow_routine_yahoo)
                if args.symbols else
                svc.schedule_universe(
                    cycle_days=args.cycle_days, force=args.force,
                    allow_routine=args.allow_routine_yahoo))
            print(json.dumps(out, ensure_ascii=False))
        else:
            while True:
                res = svc.run_once()
                print(json.dumps(res, ensure_ascii=False))
                if args.once or res is None or res.get("status") in (
                        "disabled", "gate_blocked", "rate_limited"):
                    break
        return
    if args.cmd == "pattern-scan":
        from . import data as D
        from .pattern_engine import build_pattern_scan
        snap = D.fetch_universe(offline=args.offline)
        constituents = snap["constituents"][:args.limit] if args.limit \
            else snap["constituents"]
        bars_map = D.fetch_all_bars([c["symbol"] for c in constituents],
                                    offline=args.offline)
        from collections import Counter
        lasts = Counter(b["dates"][-1] for b in bars_map.values()
                        if b.get("dates"))
        as_of = lasts.most_common(1)[0][0] if lasts else None
        from . import rules as R
        trend_ok_map = {}
        for c in constituents:
            b = bars_map.get(c["symbol"]) or {}
            bars = {"open": b.get("open") or b.get("close") or [],
                    "close": b.get("close") or [], "high": b.get("high") or [],
                    "low": b.get("low") or [], "volume": b.get("volume") or []}
            mv = R.minervini(bars, None)
            trend_ok_map[c["symbol"]] = all(
                mv["rules"][k]["status"] == "pass" for k in
                ("price_above_150_200", "price_above_50", "above_52w_low"))
        export = build_pattern_scan(bars_map, constituents, as_of=as_of,
                                    trend_ok_map=trend_ok_map)
        out = Path(args.out); out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(export, ensure_ascii=False, indent=1))
        print(json.dumps({"as_of": as_of, "out": str(out),
                          "universe": export["universe_count"],
                          "bars_available": export["bars_available"],
                          "stocks_with_best_active":
                              export["stocks_with_best_active"],
                          "counts_flat": export["counts_flat"]},
                         ensure_ascii=False))
        return
    if args.cmd == "fetch-bundle":
        b = SENT.create_input_bundle(input_start=args.input_start)
        print(json.dumps({"bundleDir": b["bundleDir"],
                          "cnnScore": b["cnn"].get("score"),
                          "cnnRating": b["cnn"].get("rating"),
                          "fredPoints": len(b["fred"]["points"]),
                          "manifest": b["manifest"]}, ensure_ascii=False))
        return
    rep = run_scan(limit=args.limit, offline=args.offline,
                   chart_dir=str(Path(args.out_dir) / "charts"))
    out = Path(args.out_dir); out.mkdir(parents=True, exist_ok=True)
    stamp = rep["asOf"] or date.today().isoformat()
    md_path = out / f"phase1_scan_{stamp}{args.suffix}.md"
    json_path = out / f"phase1_scan_{stamp}{args.suffix}.json"
    md_path.write_text(render_markdown(rep))
    json_path.write_text(json.dumps(rep, ensure_ascii=False, indent=1))
    release_id = None
    if args.publish_release:
        # Publish guard: a limited/partial scan never becomes the
        # current release. Refuse before any registry/pin side
        # effects; the scan report files above remain as evidence.
        scope = rep.get("scanScope") or {}
        if scope.get("isPartial"):
            raise SystemExit(
                f"refusing to publish partial scan "
                f"({scope.get('scannedCount')}/"
                f"{scope.get('universeCount')} of universe); "
                "rerun without --limit")
        from . import data as D
        from .storage import ReleaseStore, SecurityRegistry, connect
        from .storage.clock import system_clock
        conn = connect()
        ids = SecurityRegistry(conn, system_clock).sync(
            rep["results"], D.fetch_ticker_cik(offline=args.offline))
        for row in rep["results"]:
            row["securityId"] = ids[row["symbol"]]
        # Phase 6: pin descriptive 13F/Form 4 features at the scan
        # evidence cutoff. Failure isolation: a filing-side incident
        # makes features unavailable, never blocks the technical
        # release (Sol invariant).
        pinned = None
        try:
            from .features import FEATURE_VERSION, PinnedFeatureEngine
            engine = PinnedFeatureEngine(conn, system_clock)
            pinned = engine.pin(rep["results"],
                                cutoff=rep.get("evidenceCutoffAt"))
            rep["pinnedFeatures"] = {
                "featureSetId": pinned["featureSetId"],
                "version": FEATURE_VERSION,
                "summary": pinned["summary"]}
        except Exception as exc:
            rep["pinnedFeatures"] = {
                "status": "unavailable",
                "error": f"{type(exc).__name__}: {exc}"}
        # Rows now carry final I/status/label/group (or an honest
        # iFinal=False if pinning failed); report aggregates must
        # be recomputed from those rows before publishing.
        finalize_can_slim_report(rep)
        manifest = ReleaseStore(conn, system_clock).publish(
            rep, expected_count=(rep.get("scanScope") or {}).get(
                "universeCount") or len(rep["results"]),
            inputs={"seriesSnapshotId": rep.get("seriesSnapshotId"),
                    "featureSetId": (pinned or {}).get("featureSetId")})
        release_id = manifest["releaseId"]
        if pinned:
            engine.bind_release(release_id, pinned["featureSetId"])
        md_path.write_text(render_markdown(rep))
        json_path.write_text(json.dumps(rep, ensure_ascii=False, indent=1))
    print(json.dumps({"asOf": rep["asOf"], "counts": rep["counts"], "rs": rep["rs"],
                      "releaseId": release_id,
                      "unknownCounts": rep["unknownCounts"],
                      "md": str(md_path), "json": str(json_path)}, ensure_ascii=False))

if __name__ == "__main__":
    main()
