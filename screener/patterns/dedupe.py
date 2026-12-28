"""Overlap precedence: multiple > triple > double (same side);
harmonics one XABCD keeps most specific (Crab>Butterfly>Bat>Gartley>ABCD,
ABCD is separate 4-pivot geometry and may coexist only if no XABCD hit
same direction). Counts elsewhere remain signal counts, not exclusive."""
from __future__ import annotations
from .harmonics import PRECEDENCE


def suppress_top_bottom(found):
    names = {x["pattern"] for x in found}
    suppress = set()
    for side in ("TOP", "BOTTOM"):
        if f"MULTIPLE_{side}" in names:
            suppress |= {f"TRIPLE_{side}", f"DOUBLE_{side}"}
        elif f"TRIPLE_{side}" in names:
            suppress.add(f"DOUBLE_{side}")
    return [x for x in found if x["pattern"] not in suppress]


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
