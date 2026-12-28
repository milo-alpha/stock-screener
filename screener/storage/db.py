"""SQLite connection + embedded migrations.

Adaptive deviation from Neon's migrations/*.sql files: this engine has no
migration runner or packaging step, so the DDL lives here as versioned
constants applied idempotently. Same schema, fewer moving parts.
"""
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_DB = ROOT / "data" / "screener.db"

MIGRATIONS = [
    (16, """
-- Prospectus mandate batch2 next-40 expansion (2026-12-28).
-- Diagnostic/shadow; I v1 untouched; pilot tables unchanged.
CREATE TABLE IF NOT EXISTS prospectus_batch2 (
    series_id TEXT PRIMARY KEY, suspicion TEXT NOT NULL,
    disposition TEXT NOT NULL, evidence_json TEXT NOT NULL,
    supported_final INTEGER NOT NULL DEFAULT 0,
    signoff_json TEXT, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS prospectus_batch2_signoffs (
    series_id TEXT NOT NULL, reviewer TEXT NOT NULL,
    agree INTEGER NOT NULL, note TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL,
    PRIMARY KEY (series_id, reviewer));
"""),
    (15, """
-- Items 1+2 (2026-12-28): blinded 30-case conflict audit +
-- prospectus mandate pilot. Diagnostic/shadow; I v1 untouched.
CREATE TABLE IF NOT EXISTS conflict_audit_batch30 (
    batch_id TEXT NOT NULL, blind_id TEXT NOT NULL,
    symbol TEXT NOT NULL, stratum TEXT NOT NULL,
    frame_count INTEGER NOT NULL, updated_at REAL NOT NULL,
    PRIMARY KEY (batch_id, blind_id));
CREATE TABLE IF NOT EXISTS conflict_audit_reviews (
    batch_id TEXT NOT NULL, blind_id TEXT NOT NULL,
    reviewer TEXT NOT NULL, kind TEXT NOT NULL,
    comparability TEXT NOT NULL, finding TEXT,
    rationale TEXT NOT NULL DEFAULT '', updated_at REAL NOT NULL,
    PRIMARY KEY (batch_id, blind_id, reviewer, kind));
CREATE TABLE IF NOT EXISTS prospectus_pilot (
    series_id TEXT PRIMARY KEY, suspicion TEXT NOT NULL,
    disposition TEXT NOT NULL, evidence_json TEXT NOT NULL,
    supported_final INTEGER NOT NULL DEFAULT 0,
    signoff_json TEXT, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS prospectus_signoffs (
    series_id TEXT NOT NULL, reviewer TEXT NOT NULL,
    agree INTEGER NOT NULL, note TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL,
    PRIMARY KEY (series_id, reviewer));
"""),
    (14, """
-- Ownership next (2026-12-26): N-CEN/ADV adviser edges (as-filed
-- source facts only, no mandate labels), conflict-audit internal
-- two-axis labels (never human labels), I v2 shadow ledger
-- (shadow only, never gates; I v1 untouched).
CREATE TABLE IF NOT EXISTS adviser_series_edges (
    series_id TEXT NOT NULL,
    adviser_type TEXT NOT NULL,
    adviser_name TEXT,
    adviser_file_num TEXT,
    adviser_crd TEXT,
    adviser_lei TEXT,
    manager_cik INTEGER,
    mapping_status TEXT NOT NULL,
    ncen_accession TEXT,
    ncen_period_end TEXT,
    ncen_filed_date TEXT,
    ncen_is_index TEXT,
    registrant_cik INTEGER,
    adv_sec_num TEXT,
    adv_latest_filing_date TEXT,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    period_of_report TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (series_id, adviser_type, adviser_file_num,
                 period_of_report)
);
CREATE TABLE IF NOT EXISTS conflict_audit_internal_labels (
    run_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    materiality_axis TEXT NOT NULL,
    cause_axis TEXT NOT NULL,
    rubric_version TEXT NOT NULL,
    label_kind TEXT NOT NULL DEFAULT 'internal_rule_not_human',
    evidence_json TEXT NOT NULL DEFAULT '{}',
    updated_at REAL NOT NULL,
    PRIMARY KEY (run_id, symbol, rubric_version)
);
CREATE TABLE IF NOT EXISTS i_v2_shadow_runs (
    run_id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL,
    period_of_report TEXT NOT NULL,
    prior_period_of_report TEXT NOT NULL DEFAULT '',
    cutoff_at REAL NOT NULL,
    universe_count INTEGER NOT NULL,
    summary_json TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    computed_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS i_v2_shadow_results (
    run_id TEXT NOT NULL REFERENCES i_v2_shadow_runs(run_id),
    security_id TEXT NOT NULL,
    symbol TEXT,
    v1_outcome TEXT NOT NULL,
    v2_outcome TEXT NOT NULL,
    reason TEXT,
    evidence_json TEXT NOT NULL,
    PRIMARY KEY (run_id, security_id)
);
"""),
    (13, """
-- Ownership R1-R8 (2026-12-23): series->manager crosswalk +
-- series net assets, conflict audit sample, 13D/G pilot.
-- Diagnostic-only; I v1 untouched. Containment tier is a
-- candidate, never a mandate label.
CREATE TABLE IF NOT EXISTS nport_series_assets (
    series_id TEXT NOT NULL,
    period_end TEXT NOT NULL,
    registrant_cik INTEGER,
    registrant_name TEXT,
    series_name TEXT,
    net_assets REAL,
    total_assets REAL,
    accession TEXT,
    filed_date TEXT,
    updated_at REAL NOT NULL,
    PRIMARY KEY (series_id, period_end)
);
CREATE TABLE IF NOT EXISTS series_manager_crosswalk (
    registrant_cik INTEGER NOT NULL,
    registrant_name TEXT,
    series_count INTEGER,
    manager_cik INTEGER,
    manager_name TEXT,
    tier TEXT NOT NULL,
    containment REAL,
    registrant_net_assets REAL,
    index_named_net_assets REAL,
    index_named_share REAL,
    coverage_ratio REAL,
    nport_period_end TEXT,
    nport_filed_date TEXT,
    period_of_report TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (registrant_cik, period_of_report)
);
CREATE TABLE IF NOT EXISTS conflict_audit_sample (
    run_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    stratum TEXT NOT NULL,
    seed INTEGER NOT NULL,
    evidence_json TEXT NOT NULL,
    label TEXT,
    updated_at REAL NOT NULL,
    PRIMARY KEY (run_id, symbol)
);
CREATE TABLE IF NOT EXISTS ownership_holdings_agg (
    period_of_report TEXT NOT NULL,
    cutoff_at REAL NOT NULL,
    cusip TEXT NOT NULL,
    manager_cik INTEGER NOT NULL,
    shares REAL NOT NULL,
    PRIMARY KEY (period_of_report, cutoff_at, cusip, manager_cik)
);
CREATE TABLE IF NOT EXISTS ownership_breadth_agg (
    period_of_report TEXT NOT NULL,
    cutoff_at REAL NOT NULL,
    manager_cik INTEGER NOT NULL,
    breadth INTEGER NOT NULL,
    PRIMARY KEY (period_of_report, cutoff_at, manager_cik)
);
CREATE TABLE IF NOT EXISTS ownership_agg_meta (
    period_of_report TEXT NOT NULL,
    cutoff_at REAL NOT NULL,
    wanted_hash TEXT NOT NULL,
    built_at REAL NOT NULL,
    PRIMARY KEY (period_of_report, cutoff_at)
);
CREATE TABLE IF NOT EXISTS schedule13dg_observations (
    issuer_cik INTEGER NOT NULL,
    symbol TEXT,
    form TEXT,
    accession TEXT NOT NULL,
    filed_date TEXT,
    percent_of_class REAL,
    reporting_person TEXT,
    parse_status TEXT NOT NULL,
    reason TEXT,
    updated_at REAL NOT NULL,
    PRIMARY KEY (issuer_cik, accession)
);
"""),
    (12, """
-- Ownership P1-P6 (2026-12-23): N-PORT fund lens + mandate
-- registry, Form 4 owner roles, DEF 14A pilot observations,
-- retention log. All diagnostic-only; I v1 untouched. N-PORT
-- holdings are a separate non-additive lens, never summed with
-- 13F shares.
CREATE TABLE IF NOT EXISTS nport_series (
    series_id TEXT PRIMARY KEY,
    registrant_cik INTEGER,
    registrant_name TEXT,
    series_name TEXT,
    mandate_bucket TEXT NOT NULL DEFAULT 'unclassified',
    mandate_evidence TEXT,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS nport_holdings_agg (
    series_id TEXT NOT NULL,
    period_end TEXT NOT NULL,
    cusip TEXT NOT NULL,
    shares REAL,
    value_usd REAL,
    accession TEXT,
    filed_date TEXT,
    PRIMARY KEY (series_id, period_end, cusip)
);
CREATE INDEX IF NOT EXISTS nport_holdings_cusip
    ON nport_holdings_agg(cusip, period_end);
CREATE TABLE IF NOT EXISTS mandate_registry (
    manager_cik INTEGER PRIMARY KEY,
    bucket TEXT NOT NULL,
    source TEXT NOT NULL,
    evidence_date TEXT,
    note TEXT,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS form4_owners (
    accession TEXT NOT NULL,
    owner_cik INTEGER,
    owner_name TEXT,
    is_director INTEGER,
    is_officer INTEGER,
    is_ten_percent_owner INTEGER,
    officer_title TEXT,
    PRIMARY KEY (accession, owner_cik, owner_name)
);
CREATE TABLE IF NOT EXISTS def14a_observations (
    issuer_cik INTEGER NOT NULL,
    accession TEXT NOT NULL,
    filed_date TEXT,
    group_shares REAL,
    group_pct REAL,
    holders_json TEXT NOT NULL DEFAULT '[]',
    parse_status TEXT NOT NULL,
    reason TEXT,
    updated_at REAL NOT NULL,
    PRIMARY KEY (issuer_cik, accession)
);
CREATE TABLE IF NOT EXISTS retention_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    bytes_reclaimed INTEGER,
    created_at REAL NOT NULL
);
"""),
    (11, """
-- Ownership profile Phase 0-2 + mandate proxy (2026-12-22):
-- display-only diagnostic blocks, never a CAN SLIM gate.
-- manager_dimension: CIK -> name per period from bulk ZIP
-- COVERPAGE.tsv (DB previously stored CIK only).
-- own_nport_mandate_evidence: mandate metadata ONLY -- N-PORT
-- holdings are never summed here (double-count guard; 13F and
-- N-PORT lenses overlap and are non-additive).
-- ownership_runs/results: immutable pinned materialization;
-- reads never scan holdings_13f.
CREATE TABLE IF NOT EXISTS manager_dimension (
    manager_cik INTEGER NOT NULL,
    period_of_report TEXT NOT NULL,
    name TEXT NOT NULL,
    source TEXT NOT NULL,
    zip_sha256 TEXT,
    updated_at REAL NOT NULL,
    PRIMARY KEY (manager_cik, period_of_report)
);
CREATE TABLE IF NOT EXISTS own_nport_mandate_evidence (
    manager_cik INTEGER NOT NULL,
    nport_period_end TEXT NOT NULL,
    mandate_source TEXT NOT NULL DEFAULT 'nport',
    nport_filed_date TEXT NOT NULL,
    passive_aum_share REAL,
    coverage_ratio REAL,
    covered_aum REAL,
    total_13f_sh_value REAL,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    updated_at REAL NOT NULL,
    PRIMARY KEY (manager_cik, nport_period_end, mandate_source)
);
CREATE TABLE IF NOT EXISTS ownership_runs (
    run_id TEXT PRIMARY KEY,
    version TEXT NOT NULL,
    period_of_report TEXT NOT NULL,
    prior_period_of_report TEXT NOT NULL DEFAULT '',
    cutoff_at REAL NOT NULL,
    universe_count INTEGER NOT NULL,
    summary_json TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    computed_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS ownership_results (
    run_id TEXT NOT NULL REFERENCES ownership_runs(run_id),
    security_id TEXT NOT NULL,
    symbol TEXT,
    status TEXT NOT NULL CHECK (status IN ('known','unknown')),
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, security_id)
);
CREATE INDEX IF NOT EXISTS ownership_runs_latest
    ON ownership_runs(version, period_of_report DESC, cutoff_at DESC);
"""),
    (10, """
-- I shadow materialization (Sol A+C, 2026-12-22): i-shadow reads
-- only these pinned runs, folded offline from
-- holdings_13f_cusip_agg; it never scans holdings_13f (7.36M rows,
-- 280s timeout). Runs are content-addressed and immutable; kind
-- distinguishes manual evidence from scheduled promotion
-- candidates so the promotion gate cannot be faked by re-runs.
CREATE TABLE IF NOT EXISTS i_shadow_runs (
    run_id TEXT PRIMARY KEY,
    version TEXT NOT NULL,
    kind TEXT NOT NULL
        CHECK (kind IN ('manual','scheduled_candidate')),
    period_of_report TEXT NOT NULL,
    prior_period_of_report TEXT NOT NULL DEFAULT '',
    cutoff_at REAL NOT NULL,
    universe_count INTEGER NOT NULL,
    summary_json TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    computed_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS i_shadow_results (
    run_id TEXT NOT NULL REFERENCES i_shadow_runs(run_id),
    security_id TEXT NOT NULL,
    symbol TEXT,
    outcome TEXT NOT NULL
        CHECK (outcome IN ('pass','fail','unknown','not_applicable')),
    reason TEXT,
    h0 INTEGER,
    h1 INTEGER,
    delta INTEGER,
    required_gain INTEGER,
    cohort_resolved INTEGER,
    evidence_json TEXT NOT NULL,
    PRIMARY KEY (run_id, security_id)
);
CREATE INDEX IF NOT EXISTS i_shadow_runs_latest
    ON i_shadow_runs(version, period_of_report DESC, cutoff_at DESC);
"""),
    (9, """
-- I v1 (2026-12-22): pinned feature outcomes gain not_applicable
-- (definitively out of scope), distinct from unknown. Wrapped in
-- BEGIN IMMEDIATE so concurrent connect() calls serialize instead
-- of racing the table swap; re-running is idempotent.
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS pinned_features_v2 (
    feature_set_id TEXT NOT NULL
        REFERENCES pinned_feature_sets(feature_set_id),
    security_id TEXT NOT NULL,
    symbol TEXT,
    feature_key TEXT NOT NULL,
    outcome TEXT NOT NULL
        CHECK (outcome IN ('pass','fail','unknown','not_applicable')),
    reason TEXT,
    value_json TEXT,
    evidence_json TEXT NOT NULL,
    coverage_json TEXT NOT NULL,
    PRIMARY KEY (feature_set_id, security_id, feature_key)
);
INSERT OR IGNORE INTO pinned_features_v2
    SELECT * FROM pinned_features;
DROP TABLE pinned_features;
ALTER TABLE pinned_features_v2 RENAME TO pinned_features;
COMMIT;
"""),
    (8, """
-- H2-H5 institutional holdings operations (2026-12-21): audit
-- trails for reconciliation, Yahoo scheduler runs and drills.
-- Jobs/provider gate/vendor cache already exist (Phase 0-1); these
-- tables only record operator/scheduler evidence, never holdings.
CREATE TABLE IF NOT EXISTS reconciliation_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at REAL NOT NULL,
    period_of_report TEXT NOT NULL,
    source TEXT NOT NULL,
    expected INTEGER NOT NULL,
    actual INTEGER NOT NULL,
    missing_json TEXT NOT NULL,
    extra_json TEXT NOT NULL,
    quarantined INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL CHECK (status IN ('complete','degraded')),
    detail_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS holders_schedule_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at REAL NOT NULL,
    cycle_days REAL NOT NULL,
    symbols INTEGER NOT NULL,
    enqueued INTEGER NOT NULL,
    already_active INTEGER NOT NULL,
    skipped INTEGER NOT NULL,
    disabled INTEGER NOT NULL DEFAULT 0,
    detail_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS drill_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at REAL NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pass','fail')),
    detail_json TEXT NOT NULL
);
"""),
    (7, """
-- Market-wide 13F (H0-H1, 2026-12-21): per-CUSIP aggregate over ALL
-- CUSIPs in the bulk ZIPs, not just the 518-name universe. One row
-- per (period, prior period, evidence cutoff, cusip): effective
-- manager count (long SH, no options, shares>0 -- same scope as the
-- pinned feature), comparable-panel counts and QoQ delta. Manager
-- count is primary; reported share/value sums are deliberately not
-- stored (outlier-polluted, measured 2026-12-19). Descriptive only:
-- no CAN SLIM I pass is derived from this table.
CREATE TABLE IF NOT EXISTS holdings_13f_cusip_agg (
    period_of_report TEXT NOT NULL,
    prior_period_of_report TEXT NOT NULL DEFAULT '',
    cutoff_at REAL NOT NULL,
    cusip TEXT NOT NULL,
    figi TEXT,
    manager_count INTEGER NOT NULL,
    prior_manager_count INTEGER,
    panel_manager_count INTEGER,
    panel_prior_manager_count INTEGER,
    panel_delta INTEGER,
    managers_reported INTEGER NOT NULL,
    prior_managers_reported INTEGER,
    comparable_panel_managers INTEGER,
    managers_quarantined INTEGER NOT NULL,
    prior_managers_quarantined INTEGER,
    holding_rows INTEGER NOT NULL,
    prior_holding_rows INTEGER,
    computed_at REAL NOT NULL,
    PRIMARY KEY (period_of_report, prior_period_of_report,
                 cutoff_at, cusip)
);
CREATE INDEX IF NOT EXISTS holdings_13f_cusip_agg_cusip
    ON holdings_13f_cusip_agg(cusip, period_of_report);
"""),
    (6, """
-- Bulk 13F ingest (2026-12-21): covering index for the distinct
-- (cusip, figi, manager) panel query over ~2.5M universe rows.
CREATE INDEX IF NOT EXISTS holdings_13f_panel
    ON holdings_13f(accession, cusip, figi, manager_cik,
                    share_type, put_call, shares);
"""),
    (5, """
-- Phase 6: pinned descriptive features (13F QoQ / Form 4 90d).
-- A feature set is immutable and content-addressed: same cutoff +
-- config + evidence = same set id; a release binds to exactly one
-- set, so a later filing never rewrites a published release's
-- features. Outcomes are three-valued (pass/fail/unknown) and
-- descriptive only -- they never open a CAN SLIM I pass.
CREATE TABLE IF NOT EXISTS pinned_feature_sets (
    feature_set_id TEXT PRIMARY KEY,
    feature_version TEXT NOT NULL,
    cutoff_at REAL NOT NULL,
    config_json TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    computed_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS pinned_features (
    feature_set_id TEXT NOT NULL
        REFERENCES pinned_feature_sets(feature_set_id),
    security_id TEXT NOT NULL,
    symbol TEXT,
    feature_key TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('pass','fail','unknown')),
    reason TEXT,
    value_json TEXT,
    evidence_json TEXT NOT NULL,
    coverage_json TEXT NOT NULL,
    PRIMARY KEY (feature_set_id, security_id, feature_key)
);
CREATE TABLE IF NOT EXISTS pinned_feature_releases (
    release_id TEXT PRIMARY KEY,
    feature_set_id TEXT NOT NULL
        REFERENCES pinned_feature_sets(feature_set_id),
    pinned_at REAL NOT NULL
);
-- Phase 7: shadow-compare reports (v1 API vs legacy payload) and
-- rollback audit. Rollback itself is a release-pointer swap.
CREATE TABLE IF NOT EXISTS api_shadow_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at REAL NOT NULL,
    mode TEXT NOT NULL,
    release_id TEXT,
    summary_json TEXT NOT NULL,
    diffs_json TEXT NOT NULL
);
"""),
    (4, """
-- Phase 4: EDGAR raw archive ledger + normalized 13F/Form 4 views.
-- Raw bytes live content-addressed on disk (data/edgar_raw/<sha[:2]>/<sha>);
-- this ledger is the accession-level index. A changed payload for a known
-- accession is a new revision row, never an overwrite of history.
CREATE TABLE IF NOT EXISTS edgar_filings (
    accession TEXT PRIMARY KEY,
    form TEXT NOT NULL,
    filer_cik INTEGER,
    issuer_cik INTEGER,
    period_of_report TEXT,
    filed_at REAL NOT NULL,
    accepted_at REAL,
    amendment_of TEXT,
    amendment_type TEXT
        CHECK (amendment_type IN ('restatement','adds_new_holdings','unknown')),
    raw_sha256 TEXT,
    source_url TEXT,
    retrieved_at REAL,
    parser_version TEXT,
    parse_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (parse_status IN ('pending','parsed','quarantined','failed')),
    parse_error TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS edgar_filings_form_filer
    ON edgar_filings(form, filer_cik, period_of_report, filed_at);
CREATE INDEX IF NOT EXISTS edgar_filings_issuer
    ON edgar_filings(issuer_cik, form, filed_at);
CREATE TABLE IF NOT EXISTS edgar_raw_revisions (
    accession TEXT NOT NULL REFERENCES edgar_filings(accession),
    sha256 TEXT NOT NULL,
    byte_len INTEGER NOT NULL,
    source_url TEXT,
    retrieved_at REAL NOT NULL,
    PRIMARY KEY (accession, sha256)
);
CREATE TABLE IF NOT EXISTS holdings_13f (
    accession TEXT NOT NULL REFERENCES edgar_filings(accession),
    manager_cik INTEGER NOT NULL,
    period_of_report TEXT NOT NULL,
    cusip TEXT,
    figi TEXT,
    issuer_name TEXT,
    title_of_class TEXT,
    value_usd REAL,
    shares REAL,
    share_type TEXT,
    put_call TEXT,
    discretion TEXT,
    voting_sole REAL,
    voting_shared REAL,
    voting_none REAL
);
CREATE INDEX IF NOT EXISTS holdings_13f_cusip
    ON holdings_13f(cusip, period_of_report);
CREATE INDEX IF NOT EXISTS holdings_13f_accession ON holdings_13f(accession);
CREATE TABLE IF NOT EXISTS form4_transactions (
    accession TEXT NOT NULL REFERENCES edgar_filings(accession),
    issuer_cik INTEGER,
    issuer_ticker TEXT,
    owner_cik INTEGER,
    owner_name TEXT,
    security_title TEXT,
    transaction_date TEXT,
    code TEXT,
    acquired_disposed TEXT,
    shares REAL,
    price REAL,
    direct_indirect TEXT,
    derivative INTEGER NOT NULL DEFAULT 0,
    shares_owned_after REAL,
    is_10b5_1 INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS form4_issuer_date
    ON form4_transactions(issuer_cik, transaction_date);
CREATE TABLE IF NOT EXISTS coverage_watermarks (
    dataset TEXT NOT NULL,
    scope TEXT NOT NULL,
    complete_through TEXT,
    status TEXT NOT NULL DEFAULT 'unknown',
    detail TEXT,
    updated_at REAL NOT NULL,
    PRIMARY KEY (dataset, scope)
);
-- Phase 5: XBRL facts (point-in-time by filed_at), dirty queue, views.
CREATE TABLE IF NOT EXISTS xbrl_facts (
    issuer_cik INTEGER NOT NULL,
    taxonomy TEXT NOT NULL,
    concept TEXT NOT NULL,
    unit TEXT NOT NULL,
    period_start TEXT,
    period_end TEXT NOT NULL,
    val REAL NOT NULL,
    accession TEXT,
    form TEXT,
    fp TEXT,
    fy INTEGER,
    filed_at REAL NOT NULL,
    frame TEXT,
    PRIMARY KEY (issuer_cik, taxonomy, concept, unit,
                 period_start, period_end, accession)
);
CREATE INDEX IF NOT EXISTS xbrl_facts_lookup
    ON xbrl_facts(issuer_cik, concept, period_end, filed_at);
CREATE TABLE IF NOT EXISTS fundamentals_dirty (
    issuer_cik INTEGER PRIMARY KEY,
    reason TEXT,
    enqueued_at REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT
);
CREATE TABLE IF NOT EXISTS fundamentals_views (
    issuer_cik INTEGER PRIMARY KEY,
    cutoff_at REAL NOT NULL,
    computed_at REAL NOT NULL,
    input_hash TEXT,
    payload_json TEXT NOT NULL
);
"""),
    (1, """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    job_key TEXT NOT NULL,
    kind TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    state TEXT NOT NULL DEFAULT 'pending'
        CHECK (state IN ('pending','running','done','failed','dead')),
    priority INTEGER NOT NULL DEFAULT 100,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 5,
    next_attempt_at REAL NOT NULL DEFAULT 0,
    lease_until REAL,
    lease_token TEXT,
    heartbeat_at REAL,
    last_error TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
-- Single-flight: at most one active job per key, enforced by the DB.
CREATE UNIQUE INDEX IF NOT EXISTS jobs_active_key
    ON jobs(job_key) WHERE state IN ('pending','running');
CREATE INDEX IF NOT EXISTS jobs_claimable
    ON jobs(state, next_attempt_at, priority);
"""),
    (3, """
CREATE TABLE IF NOT EXISTS securities (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    security_id TEXT NOT NULL UNIQUE,
    name TEXT,
    issuer_cik INTEGER,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS security_identifiers (
    security_id TEXT NOT NULL REFERENCES securities(security_id),
    id_type TEXT NOT NULL CHECK (id_type IN ('ticker','cusip','figi')),
    id_value TEXT NOT NULL,
    valid_from REAL NOT NULL,
    valid_to REAL,
    PRIMARY KEY (id_type, id_value, valid_from)
);
-- At most one active owner per identifier value.
CREATE UNIQUE INDEX IF NOT EXISTS security_identifiers_active
    ON security_identifiers(id_type, id_value) WHERE valid_to IS NULL;
CREATE INDEX IF NOT EXISTS securities_issuer_cik ON securities(issuer_cik);
CREATE TABLE IF NOT EXISTS releases (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    release_id TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL,
    as_of TEXT,
    manifest_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS release_pointer (
    id INTEGER PRIMARY KEY CHECK (id=1),
    current_release_id TEXT,
    previous_release_id TEXT,
    updated_at REAL NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO release_pointer(id) VALUES (1);
"""),
    (2, """
CREATE TABLE IF NOT EXISTS provider_state (
    provider TEXT PRIMARY KEY,
    cooldown_until REAL NOT NULL DEFAULT 0,
    cooldown_level INTEGER NOT NULL DEFAULT 0,
    last_429_at REAL,
    next_allowed_at REAL NOT NULL DEFAULT 0,
    inflight_token TEXT,
    inflight_until REAL NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS vendor_cache (
    cache_key TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    dataset TEXT NOT NULL,
    symbol TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('ok','confirmed_empty','unsupported')),
    payload_json TEXT,
    report_date TEXT,
    fetched_at REAL NOT NULL,
    soft_expires_at REAL NOT NULL,
    hard_expires_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
"""),
]


def connect(path=None):
    """Open (creating parent dirs) a WAL SQLite DB and apply migrations."""
    if path is None:
        path = DEFAULT_DB
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    migrate(conn)
    return conn


def migrate(conn):
    # Read-only fast path: concurrent readers (H5 drill) must not
    # take a write lock just to discover migrations are applied.
    if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='schema_migrations'").fetchone():
        applied = {r[0] for r in conn.execute(
            "SELECT version FROM schema_migrations")}
        if {v for v, _ in MIGRATIONS} <= applied:
            return
    else:
        applied = set()
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(version INTEGER PRIMARY KEY, applied_at REAL NOT NULL)")
    import time
    for version, ddl in sorted(MIGRATIONS):
        if version in applied:
            continue
        # executescript implicitly commits any open transaction first,
        # so DDL is applied unwrapped; statements are IF NOT EXISTS.
        conn.executescript(ddl)
        conn.execute("INSERT OR IGNORE INTO schema_migrations VALUES (?,?)",
                     (version, time.time()))
