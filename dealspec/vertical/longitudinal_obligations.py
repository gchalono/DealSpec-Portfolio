"""Private review-only grouping of already byte-checked longitudinal events.

Operator annotations establish proposed mappings, never operative terms. No
source originals are rendered, journal records written, or facts promoted.
"""
from decimal import localcontext
from .longitudinal_reconcile import pinned, money, dec
from .longitudinal_view import text, iso

# Each group has a narrow economic meaning. Never net or aggregate different
# groups, even when their counterparties and amounts happen to be identical.
KINDS = {
    "equity_financing": {"equity_purchase_reported"},
    "carrying_value": {"equity_impairment_reported"},
    "asset_upfront": {"asset_acquisition_reported"},
    "asset_contingent": {"asset_milestone_accrued"},
    "license_termination": {"license_termination_reported"},
}
GAPS = {"not_retrieved", "additional_evidence_required", "not_established"}


def build_report(view, reconciliation, mapping, timeline_sha):
    if (view.get("assurance_eligible") is not False
            or reconciliation.get("assurance_eligible") is not False
            or set(mapping) != {"version", "timeline_sha256", "groups"}
            or type(mapping["version"]) is not int or mapping["version"] != 1
            or mapping["timeline_sha256"] != timeline_sha):
        raise ValueError("pinned review-only mapping required")
    events = {e["id"]: e for e in view["events"]}
    comparisons = {r["tranche"]: r for r in reconciliation["rows"]}
    if (len(events) != len(view["events"]) or len(comparisons) != len(reconciliation["rows"])
            or set(comparisons) != {eid for eid, e in events.items() if e["kind"] == "equity_purchase_reported"}):
        raise ValueError("incomplete or duplicate event reconciliation")
    groups = mapping["groups"]
    if not isinstance(groups, list) or not 1 <= len(groups) <= 100:
        raise ValueError("invalid group count")
    result, used, group_ids, cap_anchors = [], set(), set(), set()
    if any(not isinstance(g, dict) for g in groups):
        raise ValueError("invalid group")
    for g in groups:
        if set(g) != {"id", "kind", "agreement", "provision", "obligor", "beneficiary",
                      "instrument", "conditions", "events", "gaps", "cap"}:
            raise ValueError("invalid group fields")
        gid = text(g["id"], 100)
        if gid in group_ids or g["kind"] not in KINDS:
            raise ValueError("duplicate or unsupported group")
        group_ids.add(gid)
        ids = g["events"]
        if (not isinstance(ids, list) or not 1 <= len(ids) <= 100
                or len(set(ids)) != len(ids) or used.intersection(ids)):
            raise ValueError("duplicate or missing event allocation")
        rows = []
        for eid in ids:
            e = events.get(eid)
            if not e or e["kind"] not in KINDS[g["kind"]] or e["assurance_eligible"] is not False:
                raise ValueError("incompatible event scope")
            row = dict(e)
            if eid in comparisons:
                c = comparisons[eid]
                if (c["assurance_eligible"] is not False
                        or c["reported_event_date"] != e["period_end"]
                        or c["filing_date"] != e["recorded_date"]
                        or money(c["reported_consideration"]) != money(e["amount_usd"])
                        or c["reported_shares"] != e["shares"]):
                    raise ValueError("incompatible equity comparison")
                row["reconciliation"] = c
            rows.append(row)
        used.update(ids)
        gaps = g["gaps"]
        if not isinstance(gaps, list) or not 1 <= len(gaps) <= 30:
            raise ValueError("explicit unresolved evidence required")
        for gap in gaps:
            if set(gap) != {"state", "question", "required_evidence"} or gap["state"] not in GAPS:
                raise ValueError("unsupported negative evidence claim")
            text(gap["question"]); text(gap["required_evidence"])
        cap = g["cap"]
        arithmetic = None
        if cap is not None:
            if (g["kind"] != "asset_contingent"
                    or set(cap) != {"amount_usd", "anchor_event", "span_sha256", "expiration", "basis"}
                    or len(rows) != 1):
                raise ValueError("cap requires one explicit reported accrual, not cumulative accounting rows")
            anchor = events.get(cap["anchor_event"])
            if not anchor or anchor["kind"] != "asset_acquisition_reported" or anchor["assurance_eligible"] is not False:
                raise ValueError("cap anchor must be acquisition disclosure")
            linked = [h for h in groups if h.get("kind") == "asset_upfront"
                      and cap["anchor_event"] in h.get("events", [])]
            if (len(linked) != 1 or cap["anchor_event"] in cap_anchors
                    or any(not g[k] or g[k] != linked[0].get(k)
                           for k in ("agreement", "obligor", "beneficiary"))):
                raise ValueError("cap must link to one acquisition with the same annotated agreement and parties")
            cap_anchors.add(cap["anchor_event"])
            refs = [r for r in anchor["references"] if r["span_sha256"] == cap["span_sha256"]]
            if len(refs) != 1:
                raise ValueError("cap source interval must match exactly")
            if not iso(anchor["period_end"]) <= iso(rows[0]["period_end"]) <= iso(cap["expiration"]):
                raise ValueError("incompatible cap chronology")
            with localcontext() as ctx:
                ctx.prec = 60
                maximum, accrued = money(cap["amount_usd"]), money(rows[0]["amount_usd"])
                if maximum <= 0 or accrued > maximum:
                    raise ValueError("accrual exceeds annotated cap")
                arithmetic = {
                    "reported_cap_usd": dec(maximum), "reported_accrual_usd": dec(accrued),
                    "cap_minus_one_reported_accrual_usd": dec(maximum-accrued),
                    "formula": "reported cap minus one reported accrual",
                    "expiration_annotation": cap["expiration"],
                    "basis": text(cap["basis"]), "cap_reference": refs[0],
                    "accrual_references": rows[0]["references"],
                    "remaining_actual_liability": "not_established",
                    "qualification": "Conditional arithmetic only; not a balance, payment, or proof of remaining payable consideration.",
                }
        result.append({
            "id": gid, "kind": g["kind"],
            **{k: text(g[k]) if g[k] is not None else None for k in
               ("agreement", "provision", "obligor", "beneficiary", "instrument", "conditions")},
            "events": sorted(rows, key=lambda e: (e["period_end"], e["recorded_date"], e["id"])),
            "missing_evidence": gaps, "conditional_arithmetic": arithmetic,
            "settlement": "not_established", "operative_status": "not_established",
            "assurance_eligible": False,
        })
    if used != set(events):
        raise ValueError("unallocated timeline events")
    return {
        "transaction": view["transaction"], "status": "review_only_operator_mappings",
        "assurance_eligible": False, "timeline_sha256": timeline_sha,
        "groups": result, "timeline": view["events"],
        "limitations": [
            "Mappings, parties, conditions, cap and expiration are operator annotations, not independently established legal terms.",
            "Source checks establish byte correspondence, not visible or operative evidence.",
            "Reported purchases, accounting impairment, accrual and termination are distinct concepts; no net obligation, payment, cancellation or legal compliance inferred.",
            "Retrieval failure is not absence; no negative legal claim is supported.",
        ],
    }


def load_report(view, reconciliation, path, expected_sha, timeline_sha):
    report = build_report(view, reconciliation, pinned(path, expected_sha), timeline_sha)
    report["mapping_sha256"] = expected_sha
    return report
