"""Items 1+2 (2026-12-28): conflict-audit batch + prospectus pilot.

1. Blinded 30-case batch from the frozen 120 register. Reviewers see
   derived raw evidence only (no symbol, stratum, system finding, I).
   Two-axis labels: comparability, then finding (comparable only).
   Checkpoint, not validation; stratified oversampling is weighted
   back to the 120 frame for precision/recall estimates.
2. 10-series prospectus mandate pilot (5 suspected index + 5
   suspected active, largest eligible direct-holdings contribution,
   conventional open-end). Mandate evidence ONLY from an effective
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


def select_pilot_series(conn):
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
             (r[4] == "index_tracking" or r[5] == "Y")][:5]
    active = [r for r in rows if conventional(r)
              and r[4] == "unclassified" and r[5] != "Y"
              and "INDEX" not in (r[3] or "").upper()][:5]
    return ([("suspected_index", r) for r in index]
            + [("suspected_active", r) for r in active])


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
    return re.sub(r"\s+", " ", html.unescape(text))


def classify_prospectus(text, series_name):
    """Section-scoped: windows after series-name mentions only, so a
    combined prospectus cannot borrow another series' mandate."""
    low = text.lower()
    variants = [series_name.lower(),
                series_name.lower().replace("u.s.", "us"),
                series_name.lower().replace("u.s. ", "us "),
                series_name.lower().replace("u.s.", "us")
                .replace("large cap", "large-cap")
                .replace("mid cap", "mid-cap"),
                " ".join(series_name.lower().split()[1:])]
    windows = []
    for v in variants:
        for m in re.finditer(re.escape(v), low):
            w = text[m.start():m.start() + 5000]
            # Series-summary sections name the series then state
            # its objective; TOC entries (name + page number) and
            # other series' sections must not borrow mandate text.
            score = 0
            head = w[:400].lower()
            if "investment objective" in head:
                score += 2
            if "fund summary" in head:
                score += 1
            if re.match(r"^[^0-9]{0,80}\s\d{1,3}\s", w):
                score -= 3  # TOC entry: name + page number
            windows.append((score, w))
    windows = [w for _s, w in sorted(
        windows, key=lambda x: -x[0])]
    if not windows:
        windows = [text[:9000]]
    index_re = re.compile(
        r"(seeks? to (track|replicate)|seek to track|"
        r"passively managed|passive management strategy|"
        r"indexing investment approach|index investment approach|"
        r"tracks? the performance of|correspond[^.]{0,160}index|"
        r"attempts to replicate[^.]{0,60}index)",
        re.I)
    active_re = re.compile(
        r"(actively managed|employs an active management|"
        r"active management approach|seeks? to outperform|"
        r"portfolio managers? (select|choose))", re.I)
    best = ("unclassified", windows[0][:600])
    for w in windows:
        ip, ap = index_re.search(w), active_re.search(w)
        # Earliest mandate language in the series section wins;
        # later generic risk disclosure must not veto it.
        if ip and (not ap or ip.start() < ap.start()):
            return "supported_index", (w[:220] + " ... " +
                w[max(0, ip.start()-150):ip.start()+450])
        if ap and (not ip or ap.start() < ip.start()):
            return "supported_active", (w[:220] + " ... " +
                w[max(0, ap.start()-150):ap.start()+450])
    return best


def run_prospectus_pilot(conn, clock, ua=None, fetch=_fetch,
                         out="outputs/prospectus-pilot.json"):
    import os
    ua = ua or os.environ.get(
        "SCREENER_SEC_UA",
        "Muse stock-screener research milom@muse.ai")
    selected = select_pilot_series(conn)
    results = []
    for suspicion, r in selected:
        series_id, cik, reg_name, series_name, bucket, is_index, value = r
        entry = {"seriesId": series_id, "registrantCik": cik,
                 "registrantName": reg_name, "seriesName": series_name,
                 "suspicion": suspicion,
                 "ncenIsIndexCorroborationOnly": is_index,
                 "holdingsValueUsd": value,
                 "observationPeriod": OBS_PERIOD, "cutoff": CUTOFF,
                 "disposition": "unclassified", "reason": None,
                 "prospectus": None, "excerpt": None, "signoffs": []}
        try:
            subs = json.loads(fetch(
                f"https://data.sec.gov/submissions/CIK{cik:010d}.json",
                ua))
            recent = subs["filings"]["recent"]
            # Effective interval must cover observation period:
            # filed in the year up to period end (a prospectus
            # filed after period end cannot evidence that period),
            # summary prospectus 497K preferred over supplements.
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
            probe = " ".join(norm(series_name)[:-1]
                             if norm(series_name)[-1] == "fund"
                             else norm(series_name))
            found = None
            for _p, filed, form, accession, doc_name in cands[:80]:
                url = ("https://www.sec.gov/Archives/edgar/data/"
                       f"{cik}/{accession.replace('-', '')}/{doc_name}")
                text = _strip(fetch(url, ua))
                time.sleep(0.15)
                norm_text = " ".join(norm(text))
                if probe in norm_text:
                    found = (filed, form, accession, url, text)
                    break
            if not found:
                entry["reason"] = "no_prospectus_naming_series_by_cutoff"
            else:
                filed, form, accession, url, text = found
                disp, excerpt = classify_prospectus(text, series_name)
                entry.update({
                    "disposition": disp, "excerpt": excerpt,
                    "prospectus": {"form": form, "filedDate": filed,
                                   "accession": accession, "url": url},
                    "reason": None if disp != "unclassified" else
                    "no_explicit_mandate_language_near_series"})
        except Exception as exc:  # honest typed unknown
            entry["reason"] = f"fetch_error:{type(exc).__name__}"
        results.append(entry)
    now = clock()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DELETE FROM prospectus_pilot")
        conn.executemany(
            "INSERT INTO prospectus_pilot VALUES (?,?,?,?,?,?,?)",
            [(e["seriesId"], e["suspicion"], e["disposition"],
              json.dumps(e, ensure_ascii=False), 0, None, now)
             for e in results])
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    doc = {"status": "ok", "pilotSize": len(results),
           "gate": ">=8/10 supported after two signoffs",
           "supportedPreSignoff": sum(
               1 for e in results
               if e["disposition"].startswith("supported")),
           "results": results,
           "note": "mandate evidence from prospectus only; "
                   "no manager mandate inferred"}
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(json.dumps(doc, ensure_ascii=False, indent=1))
    return {k: v for k, v in doc.items() if k != "results"} | {
        "out": out,
        "dispositions": [(e["seriesName"], e["disposition"],
                          e["reason"]) for e in results]}


def import_signoffs(conn, clock, doc,
                    out="outputs/prospectus-pilot.json"):
    """doc {reviewer, verdicts:[{seriesId,agree,note}]}; supported
    only when two distinct reviewers agree with the disposition."""
    now = clock()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.executemany(
            "INSERT INTO prospectus_signoffs VALUES (?,?,?,?,?) "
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
            "SELECT series_id,reviewer,agree,note "
            "FROM prospectus_signoffs"):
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
    pilot["gateMet"] = supported >= 8
    Path(out).write_text(json.dumps(pilot, ensure_ascii=False, indent=1))
    return {"status": "ok", "supportedFinal": supported,
            "gateMet": pilot["gateMet"], "out": out}
