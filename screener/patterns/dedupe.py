"""Overlap precedence: multiple > triple > double (same side);
harmonics one XABCD keeps most specific (Crab>Butterfly>Bat>Gartley>ABCD,
ABCD is separate 4-pivot geometry and may coexist only if no XABCD hit
same direction). Counts elsewhere remain signal counts, not exclusive."""
from __future__ import annotations
from .harmonics import PRECEDENCE


def suppress_top_bottom_with_lineage(found):
    """(kept, suppressed) with lineage: each suppressed entry names
    the stronger same-side type that removed it, so a count drop
    (e.g. DOUBLE_TOP v2->v4) is attributable per stock instead of
    inferred after the fact. Precedence multiple > triple > double;
    when multiple fires it suppresses both triple and double, so a
    double removed beside a multiple is lineage multiple, not triple.
    """
    names = {x["pattern"] for x in found}
    suppressor = {}
    for side in ("TOP", "BOTTOM"):
        if f"MULTIPLE_{side}" in names:
            suppressor[f"TRIPLE_{side}"] = f"MULTIPLE_{side}"
            suppressor[f"DOUBLE_{side}"] = f"MULTIPLE_{side}"
        elif f"TRIPLE_{side}" in names:
            suppressor[f"DOUBLE_{side}"] = f"TRIPLE_{side}"
    kept, suppressed = [], []
    for x in found:
        by = suppressor.get(x["pattern"])
        if by is None:
            kept.append(x)
        else:
            suppressed.append({"pattern": x["pattern"],
                               "suppressed_by": by,
                               "rule": "multiple>triple>double_same_side",
                               "status": x.get("status"),
                               "status5": x.get("status5")})
    return kept, suppressed


def suppress_top_bottom(found):
    return suppress_top_bottom_with_lineage(found)[0]


def dedupe_harmonics(signals):
    if not signals:
        return []
    by_dir = {}
    for s in signals:
        by_dir.setdefault(s["direction"], []).append(s)
    out = []
    for direction, group in by_dir.items():
        xabcd = [g for g in group if g.get("harmonic") != "ABCD"]
        if xabcd:
            out.append(sorted(xabcd, key=lambda g: PRECEDENCE[g["harmonic"]])[0])
        else:
            out.extend(group)
    return out
