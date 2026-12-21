MODEL INSTRUCTION: GPT-6.2 with thinking. Answer in Traditional Chinese, code in English comments minimal. You are co-developing with Milo. To save Milo's quota, return COMPLETE paste-ready code snippets (full replacement functions/components with exact insertion points), not pseudocode or fragments.

Attached: stock-screener-filter-panel.html — the actual built panel (static single-file, React+htm vendored, NO build step, NO JSX/TypeScript, NO server, NO CDN). Embedded real data: 503 S&P 500 rows from 2026-12-14 scan. Row schema: {symbol,name,close,lastBarDate,rs:{raw,percentile,rating},rs_exclusion,minervini:{status,passed_count,rules:{...8 keys: pass/fail/unknown}},can_slim:{status,label,group,rules:{C,A,N,S,L,I,M},rule_reasons,evidence}}.
Screenshot description (desktop+mobile verified, 0 overflow): header with asOf/coverage/M-proxy-failed badge/RS-not-IBD badge; summary cards 503 / 500 rankable / 50 Minervini 8-8 / 0 CAN SLIM complete with honest explanation; draft-then-apply filter panel (presets fill draft + diff, apply button executes); results list with RS, Minervini x/8, CAN SLIM chips; detail drawer; provenance footer.

Constraints to preserve: three-state honesty (unknown = 待補， never fail/pass), draft-then-apply, Traditional Chinese UI, warm white #FAF8F4 + gold #8C6A1F, mobile layout, no invented data. NOTE: embedded rows do NOT contain pivot price or volume ratio yet — if your enhancement needs them, say exactly which fields Milo's Python scan must export (name/type/formula) and write code that gracefully shows 待補 when absent.

Deliver:
1. UX critique from structure (top 5 issues, ranked).
2. Enhancement ranking with effort/impact.
3. Paste-ready snippets for top 3, prioritising: (a) distance-to-50-day-pivot column+sort+near-breakout preset, (b) near-miss cross-filter (Minervini 8/8 AND C/A/L pass), (c) CSV export of filtered results, (d) stale-snapshot age banner, (e) non-colour chip differentiation. Each snippet: where to insert, what it replaces, complete code in htm style matching the file.
4. Any bug you spot in the attached code.
