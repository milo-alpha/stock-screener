# Finviz Pattern Signal Draft
Goal: label 518 pool with Finviz patterns via signal lists, not per-stock scrape.
Signals ta_p_*: horizontal, tlresistance, tlsupport, wedgeup, wedgedown, triangleascending, triangledescending, wedge, channelup, channeldown, channel, doubletop, doublebottom, multipletop, multiplebottom, headandshoulders, headandshouldersinv (+strong variants?)
Method: preset screener URLs, paginate r=, intersect 518, cache daily, rate limit 3s/page, stop on 403/429, no retry hammering, browser UA, respect robots (preset allowed, custom disallowed).
Risks: Cloudflare 403, IP block, ToS, label definition opaque, delayed data.
Alternatives: finvizfinance, mariostoev/finviz, knicola/finviz-screener — all scrapers, same risk.
Fallback: own pattern detectors already built; Finviz as cross-check only.
