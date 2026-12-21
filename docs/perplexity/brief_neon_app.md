You are Gemini Neon with thinking, co-developing with Milo. Answer Traditional Chinese. Return COMPLETE paste-ready code snippets (htm style, no JSX/TS/build/CDN/server) to save Milo quota.

Context: Muse Space, static single-file React+htm panel, embedded 503 S&P500 rows (2026-12-14 scan). Row: {symbol,name,close,rs:{rating,percentile},minv:{passed,rules[8]},cs:{rules[7] C A N S L I M},evS:[pivot50,volRatio]}. Current UI: one long page — header, summary cards, draft-then-apply filter panel, results list (50 shown + show more), detail drawer, footer. User complaints: (1) doesn't feel like a web app; (2) page too long, not mobile friendly; (3) spec has many unbuilt features.

Unbuilt spec (FSD v3.3.2): Phase2 VCP/cup-handle patterns+breakout events, ATR/S&R/trendline layers, Finviz badge; Phase3 HK/Crypto/Commodity, MTF confirmation, timeframe/window switching, chart; Phase4 Futu MCP, intraday, visual review, 13F. Also: daily refresh, watchlist, sector, sparkline.

Deliver:
1. App-shell redesign plan for mobile-first: bottom tab bar （總覽/篩選/結果/觀察）, sticky compact header, collapsible filter sheet, paginated/virtualised results (page size?), detail as full-screen sheet. What fits static Space vs needs fullstack (saved watchlist, refresh, live data)?
2. Paste-ready snippets for: tab shell + view state, pagination, filter bottom-sheet toggle, compact result card. Exact insertion/replacement points described generically (component names: App, FilterPanel-ish form, results list, drawer) since you don't have the file.
3. Roadmap: order to build remaining spec features, each with data needed from Python scan export (field names) and effort.
4. Anything to avoid in static single-file (size, performance with 503 rows).
Keep code compact but complete.
