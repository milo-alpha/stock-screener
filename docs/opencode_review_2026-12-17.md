# opencode DeepSeek Critical Review — 2026-12-17

## Result: DeepSeek did not serve (no review produced)

Probe: `cd ~/workspace/stock-screener && PATH=$HOME/.opencode/bin:$PATH timeout 120 opencode run --model opencode/deepseek-v4.1-flash-free "Reply with exactly: DEEPSEEK_OK" < /dev/null`

Output: banner only (`> build · deepseek-v4.1-flash-free`), no model response, killed at 120s (EXIT:124). Consistent with prior finding (2026-10-21): DeepSeek does not serve from this sandbox. No substitute model was used, per instruction. The critical review (egm/codebase-memory/impeccable/unslop skills; UI, logic, candlestick gaps, screener-tab redesign) remains pending a serving model or Karlos's call on an alternative.

## thepatternsite.com Top 10 (Bulkowski, stats updated 2022-07-07)

Source: https://thepatternsite.com/top10.html — average rise/decline, perfect trades, no costs.

### Top 5 Reversals, Upward Breakout, Bull Market
1. Rounded top — 61%
2. Bump-and-run reversal bottom — 55%
3. Double bottom, Eve & Eve — 50%
4. Scallop, descending and inverted — 49%
5. Broadening formation, right-angled and ascending — 47%

### Top 5 Continuations, Upward Breakout, Bull Market
1. Cup with handle — 54% (already implemented)
2. Rounded top — 51%
3. Three rising valleys — 51%
4. Rectangle top — 51% (rectangle implemented)
5. Rounded bottom — 48%

### Top 5 Reversals, Downward Breakout, Bull Market
1. V top extended — 18%
2. Diamond top — 17%
3. Big M — 17%
4. Bump-and-run reversal top — 17%
5. Head-and-shoulders top, complex — 17% (H&S implemented, complex variant not)

### Top 5 Continuations, Downward Breakout, Bull Market
1. Broadening top — 20%
2. Rounded top — 19%
3. Diamond bottom — 19%
4. V top extended — 19%
5. Scallop, ascending — 18%

Note: these are chart patterns (multi-week), distinct from candlestick patterns; site also indexes single/two/three/four/five-line candlestick patterns separately.

## Probe results 2026-12-17 23:54 HKT
All 8 free models banner-only, timeout, no reply: muse-ember-1.1-free (90s, exit124), mimo-v2.6-flash-free, big-pickle, hy4-flash-free, nemotron-3.5-lightning-free, flint-v1.1-free, iceman-free, subq-savant-1.4-free (45s each, exit124). Karlos chose Muse; it does not serve via opencode in this sandbox. Review not run; no silent substitution.
