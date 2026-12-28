"""Harmonic XABCD family. Clean-room textbook ratios (public definitions);
descriptive geometry only, quality = ratio fit, RR from stated levels.
One direction-parameterised matcher; dedupe precedence in dedupe.py."""
from __future__ import annotations
from .contract import _mk, _recent

# name: (B retrace of XA, C retrace of AB range, D retrace/extension of XA)
RATIOS = {
    "GARTLEY": ((0.586, 0.650), (0.382, 0.886), (0.754, 0.818)),
    "BAT": ((0.354, 0.500), (0.382, 0.886), (0.854, 0.918)),
    "BUTTERFLY": ((0.754, 0.818), (0.382, 0.886), (1.200, 1.450)),
    "CRAB": ((0.354, 0.650), (0.382, 0.886), (1.550, 1.680)),
}
PRECEDENCE = {"CRAB": 0, "BUTTERFLY": 1, "BAT": 2, "GARTLEY": 3, "ABCD": 4}


def _ratio_err(v, band):
    lo, hi = band
    return 0.0 if lo <= v <= hi else min(abs(v - lo), abs(v - hi))


def harmonics(df, pivots):
    """Returns list of harmonic signals (may overlap; caller dedupes)."""
    n, close = len(df), float(df["close"].iloc[-1])
    p = _recent(pivots, n, max_age=180, last_age=30)
    closes = list(df["close"].astype(float))
    out = []
    # XABCD: 5 pivots
    for j in range(len(p) - 5, -1, -1):
        s = p[j:j + 5]
        kinds = "".join(x[1] for x in s)
        if kinds not in ("HLHLH", "LHLHL") or (n - 1) - s[-1][0] > 20 \
                or s[-1][0] - s[0][0] < 20:
            continue
        bullish = kinds == "HLHLH"  # X high ... D low = bullish reversal zone
        X, A, B, C, D = [x[2] for x in s]
        xa = abs(A - X)
        if xa <= 0 or xa / close < 0.05:
            continue
        b_r = abs(B - A) / xa
        ab = abs(B - A); bc = abs(C - B)
        c_r = bc / ab if ab > 0 else 9
        d_r = abs(D - A) / xa
        for name, (bb, cb, db) in RATIOS.items():
            errs = [_ratio_err(b_r, bb), _ratio_err(c_r, cb), _ratio_err(d_r, db)]
            if max(errs) > 0.03:
                continue
            fit = sum(errs) / 3
            if bullish:
                trigger = D + 0.382 * (C - D); stop = D - 0.10 * xa
                target = C
            else:
                trigger = D - 0.382 * (D - C); stop = D + 0.10 * xa
                target = C
            sig = _mk(f"{name}_{'BULLISH' if bullish else 'BEARISH'}",
                      "bullish" if bullish else "bearish",
                      trigger, stop, target, s[-1][3], n - 1, close,
                      {"fit_error": float(fit), "structure": 0.7,
                       "ratios": {"B_XA": round(b_r, 3), "C_AB": round(c_r, 3),
                                  "D_XA": round(d_r, 3)},
                       "prz": round(D, 4), "harmonic": name},
                      closes=closes)
            if sig:
                out.append(sig)
        if out:
            break
    # ABCD: 4 pivots, AB ~= CD, BC retraces 0.382-0.886 of AB
    for j in range(len(p) - 4, -1, -1):
        s = p[j:j + 4]
        kinds = "".join(x[1] for x in s)
        if kinds not in ("HLHL", "LHLH") or (n - 1) - s[-1][0] > 20 \
                or s[-1][0] - s[0][0] < 15:
            continue
        bullish = kinds == "HLHL"
        A, B, C, D = [x[2] for x in s]
        ab, bc, cd = abs(B - A), abs(C - B), abs(D - C)
        if ab <= 0 or ab / close < 0.05:
            continue
        if not (0.382 <= bc / ab <= 0.886 and 0.85 <= cd / ab <= 1.15):
            continue
        if bullish:
            trigger = D + 0.382 * (C - D); stop = D - 0.10 * ab; target = C
        else:
            trigger = D - 0.382 * (D - C); stop = D + 0.10 * ab; target = C
        sig = _mk(f"ABCD_{'BULLISH' if bullish else 'BEARISH'}",
                  "bullish" if bullish else "bearish",
                  trigger, stop, target, s[-1][3], n - 1, close,
                  {"fit_error": float(abs(cd / ab - 1) * 0.1),
                   "structure": 0.65,
                   "ratios": {"BC_AB": round(bc / ab, 3),
                              "CD_AB": round(cd / ab, 3)},
                   "prz": round(D, 4), "harmonic": "ABCD"},
                  closes=closes)
        if sig:
            out.append(sig)
        break
    return out
