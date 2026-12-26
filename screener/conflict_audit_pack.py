"""Conflict-audit adjudication pack + internal two-axis labels.

The frozen 120-symbol sample (``conflict_audit_sample``) gets:
1. A BLINDED adjudication pack: raw evidence per symbol with the
   v2 quality finding, stratum, and conflict flags removed, in
   seeded shuffled order. A human adjudicator labels two axes:
   materiality (material / not_material / indeterminate) and
   cause/evidence (denominator_over100 /
   count_shareflow_disagreement / two_sided_flow_only /
   denominator_over100_borderline / comparable_no_conflict /
   insufficient_evidence).
2. INTERNAL rule labels under a documented independent rubric,
   stored separately (``conflict_audit_internal_labels`` +
   separate JSON) and explicitly ``internal_rule_not_human``.
   They are triage/second-opinion only: they are NOT human
   adjudication, must not be used as precision/recall truth for
   v2, and never write the sample's human ``label`` column.

No human labels are fabricated; human label count is reported
as-is (0 until adjudication returns).
"""
from __future__ import annotations

import json
import random
from collections import Counter
from pathlib import Path

RUBRIC_VERSION = "conflict_internal_rubric.v1"
MATERIALITY_AXIS = ("material", "not_material", "indeterminate")
CAUSE_AXIS = ("denominator_over100",
              "count_shareflow_disagreement",
              "two_sided_flow_only",
              "denominator_over100_borderline",
              "comparable_no_conflict",
              "insufficient_evidence")
RUBRIC = (
    "Independent internal rubric (not the v2 rule, not human): "
    "material/denominator_over100 if strict institutionalPct "
    ">102% and excess >=100k shares; else material/"
    "count_shareflow_disagreement if count direction and share-"
    "flow direction disagree AND minority-side flow >=15% of "
    "reported shares AND minority side >=40% of active changers; "
    "else indeterminate/denominator_over100_borderline if pct "
    ">100%; else not_material/two_sided_flow_only if direction "
    "disagreement or minority side >=35% of active changers; "
    "else not_material/comparable_no_conflict; missing changes "
    "=> indeterminate/insufficient_evidence.")


def internal_label(payload):
    """Two-axis internal label from raw payload evidence only.

    Deliberately does not read qualityFinding / conflictFlag.
    """
    changes = payload.get("changes") or {}
    conc = payload.get("concentration") or {}
    total = conc.get("totalReportedShares")
    pct = payload.get("institutionalPct")
    denom = (payload.get("denominator") or {}).get(
        "sharesOutstanding")
    if changes.get("status") != "known" or not total:
        return ("indeterminate", "insufficient_evidence",
                {"reason": "changes_or_total_unavailable"})
    up = (changes.get("new") or 0) + (changes.get("adding") or 0)
    down = (changes.get("trimming") or 0) \
        + (changes.get("exit") or 0)
    active = up + down
    up_flow = (changes.get("newShares") or 0) \
        + (changes.get("addDeltaShares") or 0)
    down_flow = (changes.get("exitShares") or 0) \
        - (changes.get("trimDeltaShares") or 0)
    min_flow_pct = min(up_flow, down_flow) / total if total else None
    min_side = min(up, down) / active if active else None
    count_dir = up - down
    flow_dir = up_flow - down_flow
    disagree = bool(count_dir and flow_dir
                    and (count_dir < 0) != (flow_dir < 0))
    ev = {"upManagers": up, "downManagers": down,
          "activeChangers": active, "minSideShare": min_side,
          "minFlowPctReported": min_flow_pct,
          "directionDisagreement": disagree,
          "institutionalPct": pct}
    if pct is not None and pct > 1.02 and denom \
            and (pct - 1.0) * denom >= 100_000:
        return "material", "denominator_over100", ev
    if disagree and min_flow_pct is not None \
            and min_flow_pct >= 0.15 and min_side is not None \
            and min_side >= 0.40:
        return ("material", "count_shareflow_disagreement", ev)
    if pct is not None and pct > 1.0:
        return ("indeterminate",
                "denominator_over100_borderline", ev)
    if disagree or (min_side is not None and min_side >= 0.35
                    and active >= 10):
        return "not_material", "two_sided_flow_only", ev
    return "not_material", "comparable_no_conflict", ev


def _blinded_evidence(payload):
    changes = payload.get("changes") or {}
    conc = payload.get("concentration") or {}
    denom = payload.get("denominator") or {}
    return {
        "periodOfReport": payload.get("periodOfReport"),
        "priorPeriodOfReport": payload.get("priorPeriodOfReport"),
        "status": payload.get("status"),
        "holderCount": conc.get("holderCount"),
        "totalReportedShares": conc.get("totalReportedShares"),
        "top10PctReported": conc.get("top10PctReported"),
        "institutionalPctStrict": payload.get("institutionalPct"),
        "institutionalPctApprox8_30d":
            payload.get("institutionalPctApprox"),
        "denominator": {k: denom.get(k) for k in (
            "status", "denominatorTier", "ageDays",
            "sharesOutstanding", "periodEnd", "filedAt", "form")},
        "changes": {k: changes.get(k) for k in (
            "status", "panelManagers", "panelHoldersCurrent",
            "panelHoldersPrior", "new", "adding", "trimming",
            "exit", "unchanged", "newShares", "addDeltaShares",
            "trimDeltaShares", "exitShares", "netDeltaShares")},
        "trend4qHolderCounts":
            (payload.get("trend4q") or {}).get("holderCounts"),
    }


def build_pack(conn, clock, pack_out="outputs/conflict-audit-pack.json",
               internal_out="outputs/conflict-audit-internal-labels.json",
               shuffle_seed=20261226):
    sample = conn.execute(
        "SELECT run_id,symbol,stratum,seed,label FROM "
        "conflict_audit_sample ORDER BY symbol").fetchall()
    if not sample:
        return {"status": "unavailable",
                "reason": "conflict_audit_sample_empty"}
    run_id = sample[0][0]
    human_labels = sum(1 for r in sample if r[4] is not None)
    payloads = {}
    for symbol, payload_json in conn.execute(
            "SELECT symbol,payload_json FROM ownership_results "
            "WHERE run_id=?", (run_id,)):
        payloads[symbol] = json.loads(payload_json)
    items, internal = [], {}
    now = clock()
    for _run, symbol, _stratum, _seed, _label in sample:
        payload = payloads.get(symbol) or {}
        items.append({"symbol": symbol,
                      "evidence": _blinded_evidence(payload),
                      "humanLabel": {
                          "materialityAxis": None,
                          "causeAxis": None}})
        mat, cause, ev = internal_label(payload)
        internal[symbol] = {"materialityAxis": mat,
                            "causeAxis": cause, "evidence": ev}
    rng = random.Random(shuffle_seed)
    rng.shuffle(items)
    for i, item in enumerate(items, 1):
        item["blindId"] = f"A{i:03d}"
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.executemany(
            "INSERT INTO conflict_audit_internal_labels VALUES "
            "(?,?,?,?,?,?,?,?) ON CONFLICT(run_id,symbol,"
            "rubric_version) DO UPDATE SET "
            "materiality_axis=excluded.materiality_axis,"
            "cause_axis=excluded.cause_axis,"
            "evidence_json=excluded.evidence_json,"
            "updated_at=excluded.updated_at",
            [(run_id, sym, v["materialityAxis"], v["causeAxis"],
              RUBRIC_VERSION, "internal_rule_not_human",
              json.dumps(v["evidence"], ensure_ascii=False), now)
             for sym, v in internal.items()])
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    pack = {
        "status": "ok", "version": "conflict_audit_pack.v1",
        "runId": run_id, "sampleSize": len(sample),
        "blindedTo": ("v2 qualityFinding/state/reasons, legacy "
                      "and v2 conflict flags, sampling stratum, "
                      "internal rule labels"),
        "instructions": (
            "Label each item on BOTH axes from the raw evidence "
            "only. Material = the two evidence views materially "
            "disagree or reported shares materially exceed the "
            "denominator, such that a reader should not trust a "
            "single-direction summary. Two-sided flow alone is "
            "not material. Use indeterminate when evidence is "
            "insufficient/borderline; never guess."),
        "axes": {"materialityAxis": list(MATERIALITY_AXIS),
                 "causeAxis": list(CAUSE_AXIS)},
        "humanLabelsReturned": human_labels,
        "items": items}
    internal_doc = {
        "status": "ok", "runId": run_id,
        "labelKind": "internal_rule_not_human",
        "rubricVersion": RUBRIC_VERSION, "rubric": RUBRIC,
        "warning": ("internal triage only; NOT human "
                    "adjudication and NOT precision/recall truth "
                    "for v2"),
        "counts": {
            "materiality": dict(Counter(
                v["materialityAxis"] for v in internal.values())),
            "cause": dict(Counter(
                v["causeAxis"] for v in internal.values()))},
        "labels": internal}
    for path, doc in ((pack_out, pack), (internal_out, internal_doc)):
        dest = Path(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(doc, ensure_ascii=False,
                                   indent=1))
    return {"status": "ok", "runId": run_id,
            "sampleSize": len(sample),
            "sampleByStratum": dict(Counter(r[2] for r in sample)),
            "packOut": pack_out, "internalOut": internal_out,
            "humanLabelsReturned": human_labels,
            "internalLabelCounts": internal_doc["counts"],
            "labelKind": "internal_rule_not_human",
            "note": ("human label column untouched; precision/"
                     "recall still await human adjudication")}
