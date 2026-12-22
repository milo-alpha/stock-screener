# Peer-review critical assessment + CAN SLIM I completion — brief for Sol/Neon

Project: ~/workspace/stock-screener (public github.com/milo-alpha/stock-screener)
Engine: screener/ 8,506 LOC, tests 161/161. Panel: external Space ts-spaces/stock-screener (runtime constraint).
Universe: SPX ∪ NDX ∪ DJI = 518. Data/outputs inside project folder, gitignored (Karlos ruling).

Structure: screener/{data,edgar,scan,rules,patterns(791),candle,events,features,api_v1,
sec13f_bulk,institutional_ops,edgar_archive,fundamentals_xbrl,sentiment_fetch,sentiment_replica}.py
providers/{cnn_fear_greed,yahoo_holders}.py storage/{db,jobs,provider_gate,vendor_cache,
securities,envelopes,releases,clock}.py core/{capability,evaluator,volatility,swings,patterns_sr}.py
Dead: fundamentals.py(curl), edgar_thin.py(undeclared edgar), sentiment.py(facade), core/* test-only.

## Verified peer-review findings (Milo checked line-by-line)
TRUE: fetch_all_bars data.py:269 unthrottled 8-thread Yahoo no gate/429; dead stubs above;
scan.py DataFrame 4x/symbol + new_high 2x; duplicates _df/ATR/vol-ratio x3/_d x2; no pyproject;
37 except Exception, no logging (many honest envelope/quarantine, data.py ones silent);
SEC cache data.py:25 NO TTL ever — EPS/8-K freeze at first fetch (reviewer missed severity).
INTENTIONAL not defects: CAN SLIM I unknown rules.py:226; market-wide 13F 7.36M rows/25,630 agg
(Karlos direction); panel external; events.py forward returns real, evaluator missing;
HK/crypto/MTF deferred scope; api_v1 shadow default + no mutating route (no auth story).
ROADMAP ERRORS: holders gate 1req/5s on bars =43min/scan; stream-aggregate 13F destroys
point-in-time/amendments/comparable-panel; CORS before auth backwards; delta fetch breaks 2y.

## CAN SLIM I — data in place, function not completed
13F market-wide: 7,355,995 rows, agg 25,630 CUSIPs, comparable panel 8,794 managers,
517/518 mapped (VYLR unknown, XOM quarantined artifact), pinned feature sec13f_qoq_broadening
pass292/fail224/unknown2 in release. Yet rules.py:226: I = UNKNOWN reason phase1_no_institutional_source.
Question: define I pass/fail/unknown from 13F evidence without inventing IBD threshold?
IBD qualitative: sponsorship quality/broadening, ~>=10 mutual funds, increasing QoQ.
Options: (a) I pass = broadening>0 AND manager_count>=threshold; (b) I descriptive-only forever;
(c) tiered sponsorship score; (d) other. Must keep unknown for VYLR/XOM, non-blocking semantics,
point-in-time pinned, panel display.

## Ask
1. Affirm/refine/reject Milo assessment + priorities: SEC cache TTL > Yahoo bars gate policy >
   pyproject/env config > delete dead > DataFrame-once/dedupe > data.py logging.
2. Decide I definition (above) with thresholds + flip triggers.
3. Alignment %; consensus-ready merged position.
Then Sol writes implementation plan, Neon scripts.
