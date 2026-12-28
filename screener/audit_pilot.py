"""Items 1+2 (2026-12-28): conflict-audit batch + prospectus pilot.

1. Blinded 30-case batch from the frozen 120 register. Reviewers see
   derived raw evidence only (no symbol, stratum, system finding, I).
   Two-axis labels: comparability, then finding (comparable only).
   Checkpoint, not validation; stratified oversampling is weighted
   back to the 120 frame for precision/recall estimates.
2. 10-series prospectus mandate pilot (5 suspected index + 5
   suspected active, largest eligible direct-holdings contribution,
   conventional open-end) + batch2 next-40 expansion (remaining
   12 suspected index -- pool exhausted -- + next 28 suspected
   active; queue frozen before reading). Mandate evidence ONLY from an effective
   prospectus covering the observation period, filed by the cutoff;
   N-CEN IS_INDEX is corroboration for selection, never evidence.
   No manager mandate is inferred. Supported requires two signoffs.
I v1 untouched; everything here is diagnostic/shadow.
"""
from __future__ import annotations

import hashlib
import html
import json
import random
import re
import time
import urllib.request
from collections import Counter
from pathlib import Path

BATCH_QUOTAS = {"material_conflict_v2": 10, "over_100pct": 5,
                "legacy_only": 10, "comparable": 5}
COMPARABILITY = ("comparable", "non_comparable",
                 "insufficient_evidence")
FINDING = ("material_contradiction", "minor_discrepancy",
           "no_contradiction", "integrity_error")
RUBRIC = (
    "Comparability first: comparable = same security/class, aligned "
    "periods, denominator basis stated; non_comparable = views "
    "measure different things (e.g. count vs share flow alone is "
    "comparable as direction, but a missing/approx denominator "
    "cannot support an over-100% claim); insufficient_evidence = "
    "missing changes/denominator. Finding (comparable only): "
    "material_contradiction = reported shares materially exceed "
    "denominator (>102% and excess>=100k) OR count/share-flow "
    "directions disagree with minority flow>=15% of reported and "
    "minority side>=40% of changers; minor_discrepancy = "
    "borderline over-100% (100-102%) or weaker disagreement; "
    "no_contradiction = two-sided flow only / aligned; "
    "integrity_error = internally impossible arithmetic. "
    "Two-sided flow alone is never material.")


def _evidence(payload):
    ch = payload.get("changes") or {}
    conc = payload.get("concentration") or {}
    den = payload.get("denominator") or {}
    total = conc.get("totalReportedShares")
    pct = payload.get("institutionalPct")
    up = (ch.get("new") or 0) + (ch.get("adding") or 0)
    down = (ch.get("trimming") or 0) + (ch.get("exit") or 0)
    up_flow = (ch.get("newShares") or 0) + (ch.get("addDeltaShares") or 0)
    down_flow = (ch.get("exitShares") or 0) - (ch.get("trimDeltaShares") or 0)
    active = up + down
    return {
        "periodOfReport": payload.get("periodOfReport"),
        "priorPeriodOfReport": payload.get("priorPeriodOfReport"),
        "status": payload.get("status"),
        "holderCount": conc.get("holderCount"),
        "totalReportedShares": total,
        "institutionalPctStrict": pct,
        "excessSharesOverDenominator": (
            round((pct - 1.0) * den["sharesOutstanding"])
            if pct is not None and den.get("sharesOutstanding")
            else None),
        "denominator": {k: den.get(k) for k in (
            "status", "denominatorTier", "ageDays",
            "sharesOutstanding", "periodEnd", "filedAt", "form")},
        "changes": {k: ch.get(k) for k in (
            "status", "panelManagers", "panelHoldersCurrent",
            "panelHoldersPrior", "new", "adding", "trimming",
            "exit", "unchanged", "netDeltaShares")},
        "derived": {
            "upManagers": up, "downManagers": down,
            "activeChangers": active,
            "minoritySideShare": (min(up, down) / active
                                  if active else None),
            "upFlowShares": up_flow, "downFlowShares": down_flow,
            "minorityFlowPctReported": (
                min(up_flow, down_flow) / total if total else None),
            "directionDisagreement": bool(
                (up - down) and (up_flow - down_flow)
                and ((up - down) < 0) != ((up_flow - down_flow) < 0)),
        },
        "trend4qHolderCounts":
            (payload.get("trend4q") or {}).get("holderCounts"),
    }


def build_batch30(conn, clock, seed=20261228,
                  out="outputs/conflict-audit-batch30-blinded.json"):
    sample = conn.execute(
        "SELECT run_id,symbol,stratum FROM conflict_audit_sample"
    ).fetchall()
    if len(sample) != 120:
        return {"status": "unavailable",
                "reason": f"frozen_register_size_{len(sample)}"}
    run_id = sample[0][0]
    frame = Counter(r[2] for r in sample)
    payloads = {s: json.loads(p) for s, p in conn.execute(
        "SELECT symbol,payload_json FROM ownership_results "
        "WHERE run_id=?", (run_id,))}
    rng = random.Random(seed)
    chosen = []
    for stratum, quota in BATCH_QUOTAS.items():
        pool = sorted(r[1] for r in sample if r[2] == stratum)
        rng.shuffle(pool)
        chosen += [(sym, stratum) for sym in pool[:quota]]
    rng.shuffle(chosen)
    items, register = [], []
    for i, (symbol, stratum) in enumerate(chosen, 1):
        blind = f"B{i:02d}"
        items.append({"blindId": blind,
                      "evidence": _evidence(payloads.get(symbol) or {})})
        register.append((blind, symbol, stratum))
    batch_id = "audit30-" + hashlib.sha256(json.dumps(
        register).encode()).hexdigest()[:12]
    now = clock()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DELETE FROM conflict_audit_batch30")
        conn.executemany(
            "INSERT INTO conflict_audit_batch30 VALUES (?,?,?,?,?,?)",
            [(batch_id, b, s, st, frame[st], now)
             for b, s, st in register])
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    doc = {"status": "ok", "batchId": batch_id, "runId": run_id,
           "sampleSize": 30, "frameSize": 120,
           "blindedTo": "symbol, stratum, system finding, I outcome",
           "rubric": RUBRIC,
           "axes": {"comparability": list(COMPARABILITY),
                    "finding": list(FINDING)},
           "instructions": ("Label every blindId: comparability, "
                            "finding (null unless comparable), "
                            "one-line rationale. Never guess; use "
                            "insufficient_evidence."),
           "items": items}
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(json.dumps(doc, ensure_ascii=False, indent=1))
    return {"status": "ok", "batchId": batch_id, "runId": run_id,
            "quotas": BATCH_QUOTAS, "frame": dict(frame), "out": out,
            "note": "checkpoint not validation; no unavailable "
                    "stratum exists in frozen frame"}


def _validate_labels(labels):
    for lab in labels:
        if lab["comparability"] not in COMPARABILITY:
            raise ValueError(f"bad comparability {lab}")
        f = lab.get("finding")
        if lab["comparability"] == "comparable":
            if f not in FINDING:
                raise ValueError(f"comparable needs finding {lab}")
        elif f is not None:
            raise ValueError(f"finding only if comparable {lab}")


def import_reviews(conn, clock, doc, kind="reviewer"):
    """doc: {reviewer, labels:[{blindId,comparability,finding,...}]}"""
    labels = doc["labels"]
    _validate_labels(labels)
    batch = conn.execute(
        "SELECT batch_id,blind_id FROM conflict_audit_batch30"
    ).fetchall()
    batch_id = batch[0][0]
    valid = {r[1] for r in batch}
    if {l["blindId"] for l in labels} != valid:
        raise ValueError("labels must cover exactly the 30 blindIds")
    now = clock()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.executemany(
            "INSERT INTO conflict_audit_reviews VALUES "
            "(?,?,?,?,?,?,?,?) ON CONFLICT(batch_id,blind_id,"
            "reviewer,kind) DO UPDATE SET "
            "comparability=excluded.comparability,"
            "finding=excluded.finding,rationale=excluded.rationale,"
            "updated_at=excluded.updated_at",
            [(batch_id, l["blindId"], doc["reviewer"], kind,
              l["comparability"], l.get("finding"),
              l.get("rationale", ""), now) for l in labels])
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return {"status": "ok", "batchId": batch_id,
            "reviewer": doc["reviewer"], "kind": kind,
            "labels": len(labels)}


def _kappa(pairs):
    n = len(pairs)
    if not n:
        return None
    po = sum(1 for a, b in pairs if a == b) / n
    ca, cb = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    pe = sum(ca[k] / n * cb[k] / n for k in set(ca) | set(cb))
    return {"rawAgreement": po,
            "kappa": ((po - pe) / (1 - pe) if pe < 1 else 1.0)}


def audit_checkpoint(conn, clock,
                     out="outputs/conflict-audit-checkpoint.json"):
    batch = conn.execute(
        "SELECT batch_id,blind_id,symbol,stratum,frame_count "
        "FROM conflict_audit_batch30").fetchall()
    batch_id = batch[0][0]
    reviews = {}
    for blind, reviewer, kind, comp, finding, rationale in conn.execute(
            "SELECT blind_id,reviewer,kind,comparability,finding,"
            "rationale FROM conflict_audit_reviews WHERE batch_id=?",
            (batch_id,)):
        reviews.setdefault(kind, {}).setdefault(reviewer, {})[blind] = {
            "comparability": comp, "finding": finding,
            "rationale": rationale}
    reviewers = reviews.get("reviewer", {})
    adjud = next(iter(reviews.get("adjudicator", {}).values()), {})
    names = sorted(reviewers)
    agreement = {}
    if len(names) >= 2:
        a, b = reviewers[names[0]], reviewers[names[1]]
        agreement = {
            "comparability": _kappa(
                [(a[k]["comparability"], b[k]["comparability"])
                 for k in a]),
            "finding": _kappa(
                [(a[k]["finding"], b[k]["finding"]) for k in a]),
            "disagreements": sorted(
                k for k in a if a[k] != b[k] and
                (a[k]["comparability"], a[k]["finding"]) !=
                (b[k]["comparability"], b[k]["finding"]))}
    # Final label: adjudicator where present, else reviewer consensus.
    rows, integrity = [], []
    for _bid, blind, symbol, stratum, frame_n in batch:
        final = adjud.get(blind)
        if final is None and len(names) >= 2:
            a = reviewers[names[0]][blind]
            b = reviewers[names[1]][blind]
            if (a["comparability"], a["finding"]) == \
                    (b["comparability"], b["finding"]):
                final = a
        material = bool(final and final["comparability"] == "comparable"
                        and final["finding"] in
                        ("material_contradiction", "integrity_error"))
        if final and final["finding"] == "integrity_error":
            integrity.append({"blindId": blind, "symbol": symbol})
        rows.append({"blindId": blind, "symbol": symbol,
                     "stratum": stratum,
                     "weight": frame_n / BATCH_QUOTAS[stratum],
                     "systemFlagged": stratum in
                     ("material_conflict_v2", "over_100pct"),
                     "final": final, "adjudicatedMaterial": material})
    labelled = [r for r in rows if r["final"]]
    def wsum(pred):
        return sum(r["weight"] for r in labelled if pred(r))
    tp = wsum(lambda r: r["systemFlagged"] and r["adjudicatedMaterial"])
    fp = wsum(lambda r: r["systemFlagged"]
              and not r["adjudicatedMaterial"])
    fn = wsum(lambda r: not r["systemFlagged"]
              and r["adjudicatedMaterial"])
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    decision = ("retain" if precision is not None and recall is not None
                and precision >= 0.9 and recall >= 0.9 else
                "revise_and_reshadow" if len(labelled) == 30 else
                "insufficient_evidence")
    doc = {"status": "ok", "batchId": batch_id,
           "checkpointNotValidation": True,
           "reviewers": names, "labelled": len(labelled),
           "agreement": agreement,
           "finalCounts": {
               "comparability": dict(Counter(
                   r["final"]["comparability"] for r in labelled)),
               "finding": dict(Counter(
                   str(r["final"]["finding"]) for r in labelled))},
           "weightedToFrame120": {"precision": precision,
                                  "recall": recall,
                                  "tp": tp, "fp": fp, "fn": fn},
           "integrityDefectsRouted": integrity,
           "decision": decision, "rows": rows}
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(json.dumps(doc, ensure_ascii=False, indent=1))
    return {k: v for k, v in doc.items() if k != "rows"} | {"out": out}


# ------------------------------------------------------ prospectus pilot
OBS_PERIOD = "2026-09-30"
CUTOFF = "2026-11-30"
_EXCLUDE = ("ETF", "EXCHANGE-TRADED", "EXCHANGE TRADED")
BATCH2_SIZE = 40
BATCH2_INDEX_QUOTA = 20


def _ranked_series(conn):
    """Eligible conventional open-end series ranked by direct-
    holdings contribution (universe-CUSIP value) at OBS_PERIOD,
    split into suspected-index / suspected-active pools. Suspicion
    is selection only: explicit index name (mandate_bucket) and/or
    N-CEN IS_INDEX=Y for index; unclassified, not N-CEN-index and
    no 'index' in name for active. N-CEN never creates a label."""
    base = """
      SELECT h.series_id,s.registrant_cik,s.registrant_name,
             s.series_name,s.mandate_bucket,
             (SELECT MAX(ncen_is_index) FROM adviser_series_edges e
              WHERE e.series_id=h.series_id),
             SUM(h.value_usd)
      FROM nport_holdings_agg h JOIN nport_series s USING(series_id)
      WHERE h.period_end=? GROUP BY h.series_id
      HAVING SUM(h.value_usd)>0 ORDER BY SUM(h.value_usd) DESC"""
    rows = conn.execute(base, (OBS_PERIOD,)).fetchall()

    def conventional(r):
        name = (r[3] or "").upper()
        reg = (r[2] or "").upper()
        return not any(x in name or x in reg for x in _EXCLUDE) \
            and "QQQ" not in name
    index = [r for r in rows if conventional(r) and
             (r[4] == "index_tracking" or r[5] == "Y")]
    active = [r for r in rows if conventional(r)
              and r[4] == "unclassified" and r[5] != "Y"
              and "INDEX" not in (r[3] or "").upper()]
    return index, active


def select_pilot_series(conn):
    index, active = _ranked_series(conn)
    return ([("suspected_index", r) for r in index[:5]]
            + [("suspected_active", r) for r in active[:5]])


def select_batch2_series(conn):
    """Next batch after the pilot, frozen before reading any
    batch-2 prospectus: suspected-index ranks 6..25 and
    suspected-active from rank 6, by contribution. The eligible
    conventional suspected-index pool has only 17 series in total,
    so ranks 6..17 (12 series, pool exhausted -- a census of the
    remainder, ETFs stay excluded as in the pilot) plus the next
    28 suspected-active series make the bounded 40. Returns
    (selected, queue_meta); selected entries are
    (suspicion, rank_in_pool, row)."""
    index, active = _ranked_series(conn)
    idx = index[5:5 + BATCH2_INDEX_QUOTA]
    act = active[5:5 + (BATCH2_SIZE - len(idx))]
    selected = ([("suspected_index", 6 + i, r)
                 for i, r in enumerate(idx)]
                + [("suspected_active", 6 + i, r)
                   for i, r in enumerate(act)])
    queue = [(s, rank, r[0]) for s, rank, r in selected]
    meta = {
        "selectionRule": (
            "next series after 10-series pilot by direct-holdings "
            "contribution at 2026-09-30, conventional open-end "
            "(ETF/QQQ excluded as pilot); suspected index = "
            "explicit index name and/or N-CEN IS_INDEX=Y "
            "(corroboration only), suspected active = unclassified "
            "and not N-CEN-index and no index in name; queue "
            "frozen before reading any batch-2 prospectus"),
        "batchSize": len(selected),
        "suspectedIndexQuota": BATCH2_INDEX_QUOTA,
        "suspectedIndexEligiblePool": len(index),
        "suspectedIndexTaken": len(idx),
        "suspectedIndexPoolExhausted": len(idx) < BATCH2_INDEX_QUOTA,
        "suspectedActiveEligiblePool": len(active),
        "suspectedActiveTaken": len(act),
        "queueHash": hashlib.sha256(
            json.dumps(queue).encode()).hexdigest(),
        "queue": [{"suspicion": s, "rankInPool": rank,
                   "seriesId": sid} for s, rank, sid in queue],
    }
    return selected, meta


def _fetch(url, ua):
    cache = Path("data/prospectus_cache")
    cache.mkdir(parents=True, exist_ok=True)
    key = cache / (hashlib.sha256(url.encode()).hexdigest() + ".txt")
    if key.exists():
        return key.read_text()
    req = urllib.request.Request(url, headers={"User-Agent": ua})
    with urllib.request.urlopen(req, timeout=60) as resp:
        body = resp.read().decode("utf-8", "replace")
    key.write_text(body)
    return body


def _strip(text):
    text = re.sub(r"(?is)<ix:header.*?</ix:header>", " ", text)
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    # Drop (R)/(TM) symbols: 'MFS (R) Research Fund' must anchor
    # as the exact series name.
    text = html.unescape(text).replace("\u00ae", "") \
        .replace("\u2122", "")
    return re.sub(r"\s+", " ", text)


def _name_variants(series_name):
    """(variant, weight) anchor spellings for the exact series.
    Full-name variants outrank the drop-first-word variant, which
    is only used when >=3 tokens remain (a generic remainder like
    'growth fund' / 'fund' could anchor on another series)."""
    base = series_name.lower()
    stripped = re.sub(r"\s+(inc\.?|corp\.?|co\.)$", "", base)
    forms = {base, stripped,
             base.replace("u.s.", "us"),
             base.replace("u.s. ", "us "),
             base.replace("-", " "),
             base.replace("large cap", "large-cap")
                 .replace("mid cap", "mid-cap")
                 .replace("small cap", "small-cap"),
             base.replace("u.s.", "us")
                 .replace("large cap", "large-cap")
                 .replace("mid cap", "mid-cap")
                 .replace("small cap", "small-cap"),
             re.sub(r"[.,®™()]", "", base),
             base.replace("&", "and")}
    variants = [(v, 2) for v in sorted(forms) if v.strip()]
    no_fund = re.sub(r"\s+fund$", "", stripped)
    if no_fund != stripped and len(no_fund.split()) >= 2 \
            and len(no_fund) >= 12:
        variants.append((no_fund, 1))
    rest = " ".join(base.split()[1:])
    if len(rest.split()) >= 3:
        variants.append((rest, 0))
        variants.append((rest.replace("-", " "), 0))
    return variants


_INDEX_RE = re.compile(
    r"(seeks? to (track|replicate)|seek to track|"
    r"passively managed|passive management strategy|"
    r"indexing investment approach|index investment approach|"
    r"tracks? the performance of|correspond[^.]{0,160}index|"
    r"attempts to replicate[^.]{0,60}index|"
    r"replicates? the (performance|composition)|"
    r"mirrors? the (performance|composition) of[^.]{0,60}index)",
    re.I)
_ACTIVE_RE = re.compile(
    r"(actively managed|actively manages|"
    r"employs an active management|"
    r"active management (approach|strategy|style)|"
    r"seeks? to outperform|"
    r"portfolio managers? (select|choose))", re.I)


def classify_prospectus_detailed(text, series_name,
                                 other_series_names=()):
    """Section-scoped: windows after exact series-name anchors
    only, so a combined prospectus cannot borrow another series'
    mandate. No anchor -> unclassified (never classify from the
    document head). Earliest explicit mandate language in the
    best-scored anchored window wins. Returns (disposition,
    excerpt, wrong_series_check)."""
    low = text.lower()
    windows = []
    for variant, weight in _name_variants(series_name):
        # End word-boundary: 'oakmark fund' must not anchor on
        # 'Oakmark funds' in another series' summary prospectus.
        for m in re.finditer(re.escape(variant) + r"(?![a-z0-9])",
                             low):
            w = text[m.start():m.start() + 5000]
            toc = bool(re.match(r"^[^0-9]{0,80}\s\d{1,3}\s", w))
            windows.append((weight, m.start(), variant, w, toc))
    check = {"exactSeriesAnchorFound": bool(windows),
             "anchorVariant": None, "anchorOffsetInDocument": None,
             "mandatePhrase": None, "mandateOffsetAfterAnchor": None,
             "competingSeriesBeforeMandate": [],
             "wrongSeriesRisk": not windows}
    if not windows:
        return "unclassified", text[:600], check

    def usable_hits(w):
        """Earliest non-historical, non-generic mandate hit.
        Historical ('Prior to 2016, the Fund employed an active
        management strategy'), negated ('not actively managed')
        and generic ('actively managed funds are subject...',
        'may be actively managed') language is not evidence of
        this series' current mandate."""
        hits = []
        for disp, rx in (("supported_index", _INDEX_RE),
                         ("supported_active", _ACTIVE_RE)):
            for hit in rx.finditer(w):
                before = w[max(0, hit.start() - 160):hit.start()]
                after = w[hit.end():hit.end() + 12].lower()
                if re.search(r"(prior to|formerly|previously|"
                             r"until)\b[^.]{0,90}$", before, re.I):
                    continue
                if re.search(r"\b(not|never|may be|might be)\s+$",
                             before, re.I):
                    continue
                if hit.group(0).lower() == "actively managed" \
                        and after.startswith(" funds"):
                    continue
                hits.append((hit.start(), disp, hit))
                break
        return min(hits) if hits else None

    # Rank: objective-section language first (investment
    # objective/goal near the anchor, hit close behind it), then
    # earliest anchored window; TOC entries last. This stops a
    # later continuation/risk/performance window outranking the
    # series' own objective section in a combined prospectus.
    own = series_name.lower()

    def competing_before(variant, w, hit):
        # Another series of the same registrant named between
        # this anchor and the mandate phrase could mean the
        # language belongs to that series (cover-list / TOC
        # anchors in a combined prospectus).
        between = w[len(variant):hit.start()].lower()
        out = []
        for other in other_series_names:
            o = (other or "").lower()
            if len(o) < 12 or o == own or o in own or own in o:
                continue
            if o in between or o.replace("-", " ") in between:
                out.append(other)
            if len(out) >= 5:
                break
        return out

    ranked = []
    for weight, offset, variant, w, toc in windows:
        found = usable_hits(w)
        if not found:
            continue
        hit_off, disp, hit = found
        head = w[:1800].lower()
        objective = ("investment objective" in head
                     or "investment goal" in head) \
            and hit_off <= 3000
        tier = 2 if toc else 0 if objective else 1
        competing = competing_before(variant, w, hit)
        ranked.append((bool(competing), tier, offset, -weight,
                       variant, w, disp, hit, competing))
    if ranked:
        ranked.sort(key=lambda x: (x[0], x[1], x[2], x[3]))
        _comp, _tier, offset, _nw, variant, w, disp, hit, \
            competing = ranked[0]
        check.update({
            "anchorVariant": variant,
            "anchorOffsetInDocument": offset,
            "mandatePhrase": hit.group(0),
            "mandateOffsetAfterAnchor": hit.start(),
            "competingSeriesBeforeMandate": competing,
            "wrongSeriesRisk": bool(competing)})
        excerpt = (w[:220] + " ... " +
                   w[max(0, hit.start() - 150):hit.start() + 450])
        return disp, excerpt, check
    windows.sort(key=lambda x: (x[4], x[1], -x[0]))
    _weight, offset, variant, w, _toc = windows[0]
    check.update({"anchorVariant": variant,
                  "anchorOffsetInDocument": offset,
                  "wrongSeriesRisk": False})
    return "unclassified", w[:600], check


def classify_prospectus(text, series_name):
    disp, excerpt, _check = classify_prospectus_detailed(
        text, series_name)
    return disp, excerpt


_SUPPLEMENT_RE = re.compile(
    r"(supplement dated|this supplement|retain this supplement|"
    r"supplement to the [^.]{0,80}prospectus)", re.I)


def _is_supplement(text, variants):
    """Sticker/supplement filings amend a base prospectus and
    usually state no mandate; they must not pre-empt the base
    summary/statutory prospectus as evidence document."""
    low = text.lower()
    head = low[:4000]
    if _SUPPLEMENT_RE.search(head):
        return True
    for v in variants:
        i = low.find(v)
        if i >= 0 and _SUPPLEMENT_RE.search(low[i:i + 900]):
            return True
    return False


def _has_heading_anchor(text, variants):
    """True if an exact-series anchor looks like a title/section
    heading (document head, or summary/objective markers nearby),
    not a mere mention inside another series' prospectus (e.g.
    Wellesley Income mentioned in a Target Maturity ETF summary,
    or a series named only in an exhibit list)."""
    low = text.lower()
    for v in variants:
        for m in re.finditer(re.escape(v) + r"(?![a-z0-9])", low):
            off = m.start()
            after = low[off:off + 700]
            before = low[max(0, off - 250):off]
            if off < 1500 or "fund summary" in before or any(
                    k in after for k in (
                        "summary prospectus", "fund summary",
                        "investment objective", "investment goal")):
                return True
    return False


def _run_prospectus(conn, clock, selected, ua, fetch, out,
                    table, doc_meta):
    """selected: [(suspicion, rank_or_None, row)]. Evidence only
    from a prospectus filed in the year to OBS_PERIOD (filed
    <=2026-09-30; a later filing cannot evidence that period),
    naming the exact series; 497K preferred. The first anchored
    candidate in priority order is the evidence document -- if it
    has no explicit mandate language the series stays
    unclassified rather than shopping later filings for a label.
    Supplement/sticker filings are skipped in favour of the base
    prospectus (fallback only if nothing else anchors)."""
    results = []
    for suspicion, rank, r in selected:
        series_id, cik, reg_name, series_name, bucket, is_index, \
            value = r
        entry = {"seriesId": series_id, "registrantCik": cik,
                 "registrantName": reg_name, "seriesName": series_name,
                 "suspicion": suspicion, "rankInPool": rank,
                 "ncenIsIndexCorroborationOnly": is_index,
                 "holdingsValueUsd": value,
                 "observationPeriod": OBS_PERIOD, "cutoff": CUTOFF,
                 "disposition": "unclassified", "reason": None,
                 "prospectus": None, "excerpt": None,
                 "wrongSeriesCheck": None, "signoffs": []}
        try:
            subs = json.loads(fetch(
                f"https://data.sec.gov/submissions/CIK{cik:010d}.json",
                ua))
            recent = subs["filings"]["recent"]
            prio = {"497K": 0, "485BPOS": 1, "485APOS": 2, "497": 3}
            cands = []
            for i, form in enumerate(recent["form"]):
                if form in prio and "2025-10-01" <= \
                        recent["filingDate"][i] <= OBS_PERIOD:
                    cands.append((prio[form],
                                  recent["filingDate"][i], form,
                                  recent["accessionNumber"][i],
                                  recent["primaryDocument"][i]))
            cands.sort(key=lambda c: (c[0], [-ord(x) for x in c[1]]))

            def norm(x):
                return re.sub(r"[^a-z0-9 ]", " ",
                              x.lower()).split()
            tokens = norm(series_name)
            while tokens and tokens[-1] in ("fund", "inc",
                                            "corp", "co"):
                tokens = tokens[:-1]
            probe = " ".join(tokens)
            variants = [v for v, _w in _name_variants(series_name)]
            others = [row[0] for row in conn.execute(
                "SELECT series_name FROM nport_series "
                "WHERE registrant_cik=? AND series_id<>?",
                (cik, series_id))]
            found = None
            supplement_fallback = None
            mention_fallback = None
            for _p, filed, form, accession, doc_name in cands[:120]:
                url = ("https://www.sec.gov/Archives/edgar/data/"
                       f"{cik}/{accession.replace('-', '')}/{doc_name}")
                text = _strip(fetch(url, ua))
                time.sleep(0.15)
                if probe not in " ".join(norm(text)):
                    continue
                low = text.lower()
                if not any(re.search(re.escape(v) + r"(?![a-z0-9])",
                                     low) for v in variants):
                    continue  # names it loosely, no exact anchor
                if _is_supplement(text, variants):
                    if supplement_fallback is None:
                        supplement_fallback = \
                            (filed, form, accession, url, text)
                    continue
                if not _has_heading_anchor(text, variants):
                    if mention_fallback is None:
                        mention_fallback = \
                            (filed, form, accession, url, text)
                    continue
                found = (filed, form, accession, url, text)
                break
            if found is None:
                found = supplement_fallback or mention_fallback
            if not found:
                entry["reason"] = \
                    "no_prospectus_naming_series_by_cutoff"
                entry["wrongSeriesCheck"] = {
                    "exactSeriesAnchorFound": False,
                    "wrongSeriesRisk": True}
            else:
                filed, form, accession, url, text = found
                disp, excerpt, check = \
                    classify_prospectus_detailed(
                        text, series_name, others)
                check["headingAnchorFound"] = \
                    _has_heading_anchor(text, variants)
                if not check["headingAnchorFound"]:
                    check["wrongSeriesRisk"] = True
                entry.update({
                    "disposition": disp, "excerpt": excerpt,
                    "wrongSeriesCheck": check,
                    "prospectus": {
                        "form": form, "filedDate": filed,
                        "filedOnOrBefore2026-09-30":
                            filed <= OBS_PERIOD,
                        "accession": accession, "url": url},
                    "reason": None if disp != "unclassified" else
                    "no_explicit_mandate_language_near_series"})
        except Exception as exc:  # honest typed unknown
            entry["reason"] = f"fetch_error:{type(exc).__name__}"
        results.append(entry)
    now = clock()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(f"DELETE FROM {table}")
        conn.executemany(
            f"INSERT INTO {table} VALUES (?,?,?,?,?,?,?)",
            [(e["seriesId"], e["suspicion"], e["disposition"],
              json.dumps(e, ensure_ascii=False), 0, None, now)
             for e in results])
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    by_suspicion = {}
    for s in ("suspected_index", "suspected_active"):
        pool = [e for e in results if e["suspicion"] == s]
        by_suspicion[s] = {
            "n": len(pool),
            "supportedPreSignoff": sum(
                1 for e in pool
                if e["disposition"].startswith("supported")),
            "dispositions": dict(Counter(
                e["disposition"] for e in pool))}
    doc = {"status": "ok", "pilotSize": len(results),
           **doc_meta,
           "supportedPreSignoff": sum(
               1 for e in results
               if e["disposition"].startswith("supported")),
           "bySuspicion": by_suspicion,
           "results": results,
           "note": "mandate evidence from prospectus only; "
                   "N-CEN corroboration only; no manager "
                   "mandate inferred; unclassified is honest, "
                   "not guessed"}
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(json.dumps(doc, ensure_ascii=False, indent=1))
    return {k: v for k, v in doc.items() if k != "results"} | {
        "out": out,
        "dispositions": [(e["seriesName"], e["disposition"],
                          e["reason"]) for e in results]}


def _ua(ua):
    import os
    return ua or os.environ.get(
        "SCREENER_SEC_UA",
        "Muse stock-screener research milom@muse.ai")


def run_prospectus_pilot(conn, clock, ua=None, fetch=_fetch,
                         out="outputs/prospectus-pilot.json"):
    selected = [(s, None, r) for s, r in select_pilot_series(conn)]
    return _run_prospectus(
        conn, clock, selected, _ua(ua), fetch, out,
        "prospectus_pilot",
        {"gate": ">=8/10 supported after two signoffs"})


def run_prospectus_batch2(conn, clock, ua=None, fetch=_fetch,
                          out="outputs/prospectus-batch2.json"):
    selected, meta = select_batch2_series(conn)
    return _run_prospectus(
        conn, clock, selected, _ua(ua), fetch, out,
        "prospectus_batch2",
        {"batch": "prospectus_batch2_next40",
         "gate": "supportedFinal per series requires two distinct "
                 "signoff reviewers agreeing and no dissent; no "
                 "aggregate gate (expansion batch)",
         "queueFrozenBeforeReading": meta})


def import_signoffs(conn, clock, doc,
                    out="outputs/prospectus-pilot.json",
                    table="prospectus_signoffs"):
    """doc {reviewer, verdicts:[{seriesId,agree,note}]}; supported
    only when two distinct reviewers agree with the disposition."""
    now = clock()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.executemany(
            f"INSERT INTO {table} VALUES (?,?,?,?,?) "
            "ON CONFLICT(series_id,reviewer) DO UPDATE SET "
            "agree=excluded.agree,note=excluded.note,"
            "updated_at=excluded.updated_at",
            [(v["seriesId"], doc["reviewer"], int(bool(v["agree"])),
              v.get("note", ""), now) for v in doc["verdicts"]])
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    pilot = json.loads(Path(out).read_text())
    signoffs = {}
    for series_id, reviewer, agree, note in conn.execute(
            f"SELECT series_id,reviewer,agree,note FROM {table}"):
        signoffs.setdefault(series_id, []).append(
            {"reviewer": reviewer, "agree": bool(agree), "note": note})
    supported = 0
    for e in pilot["results"]:
        e["signoffs"] = signoffs.get(e["seriesId"], [])
        agrees = [s for s in e["signoffs"] if s["agree"]]
        e["supportedFinal"] = bool(
            e["disposition"].startswith("supported")
            and len({s["reviewer"] for s in agrees}) >= 2
            and all(s["agree"] for s in e["signoffs"]))
        supported += e["supportedFinal"]
    pilot["supportedFinal"] = supported
    pilot["supportedFinalBySuspicion"] = {
        s: sum(1 for e in pilot["results"]
               if e["suspicion"] == s and e["supportedFinal"])
        for s in ("suspected_index", "suspected_active")}
    if "gate" in pilot and pilot.get("batch") is None:
        pilot["gateMet"] = supported >= 8
    Path(out).write_text(json.dumps(pilot, ensure_ascii=False, indent=1))
    return {"status": "ok", "supportedFinal": supported,
            "supportedFinalBySuspicion":
                pilot["supportedFinalBySuspicion"],
            "gateMet": pilot.get("gateMet"), "out": out}
