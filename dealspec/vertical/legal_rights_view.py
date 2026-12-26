"""Presentation view of the canonical rights analysis for the rights interface.

``dealspec-legal-rights-0.1`` (``legal_rights.analyze_*``) is the canonical,
fully structured analysis. This module derives the presentation object
``dealspec.rights_analysis.v1`` requested by the rights interface workstream
(ledger issue #9). It is a pure projection: it adds no legal content, every
statement it emits carries at least one exact source span from the canonical
analysis, and statements without evidence are dropped rather than paraphrased.
"""
import re

from .legal_rights import CATEGORY_LABELS, SCHEMA as CANONICAL_SCHEMA

SCHEMA = "dealspec.rights_analysis.v1"

_CATEGORY = {"liquidation_preference": "economic", "anti_dilution": "economic", "pro_rata": "economic",
             "board_governance": "governance", "protective_provisions": "governance",
             "information_inspection": "information", "transfer_rofr_cosale": "transfer_exit",
             "drag_along": "transfer_exit", "registration": "transfer_exit", "side_letter_mfn": "side_letter",
             "voting_consent": "governance", "amendment_waiver_termination": "governance"}
_RIGHT_TYPE = {"preference": "liquidation_preference", "participation": "liquidation_preference",
               "deemed_conversion": "liquidation_preference", "conversion": "liquidation_preference",
               "price_adjustment": "anti_dilution", "exempted_securities": "anti_dilution",
               "consent_right": "protective_provisions", "board_designation": "board_designation",
               "observer": "board_designation", "information_rights": "information", "inspection_rights": "inspection",
               "participation_right": "pro_rata", "participation_exclusions": "pro_rata", "rofr": "rofr",
               "co_sale": "co_sale", "exempt_transfers": "rofr", "drag_along": "drag_along",
               "demand_registration": "registration", "piggyback_registration": "registration",
               "registration_expenses": "registration", "form_s3_registration": "registration",
               "mfn": "other", "side_letter_right": "other", "investor_consent": "voting", "side_letter_consent": "voting",
               "amendment_waiver": "other", "termination": "other", "waiver": "other"}
_TITLE = {"preference": "Liquidation preference", "participation": "Participation after preference",
          "deemed_conversion": "Greater-of conversion on liquidation", "conversion": "Optional conversion",
          "price_adjustment": "Anti-dilution price adjustment", "exempted_securities": "Anti-dilution exempted securities",
          "consent_right": "Protective provision (consent right)", "board_designation": "Board designation",
          "observer": "Board observer", "information_rights": "Financial information delivery",
          "inspection_rights": "Inspection rights", "participation_right": "Pro rata participation right",
          "participation_exclusions": "Pro rata exclusions", "rofr": "Right of first refusal", "co_sale": "Co-sale right",
          "exempt_transfers": "Exempt transfers", "drag_along": "Drag-along", "demand_registration": "Demand registration",
          "piggyback_registration": "Piggyback registration", "registration_expenses": "Registration expenses",
          "form_s3_registration": "Form S-3 registration", "mfn": "Most favored nation (side letter)",
          "side_letter_right": "Side-letter right", "investor_consent": "Individual investor consent right",
          "side_letter_consent": "Side-letter consent (veto) right", "amendment_waiver": "Amendment and waiver procedure",
          "termination": "Termination", "waiver": "Waiver"}


def _ev(span):
    return {k: span[k] for k in ("document_id", "section_id", "start", "end", "quote")}


def _slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")


def _status(f):
    if f["status"] == "conflicting":
        return "disputed"
    if f["status"] in ("ambiguous", "missing"):
        return "insufficient_evidence"
    if f["threshold_conditioned"] or any(c["kind"] in ("ownership_threshold", "limitation") for c in f["conditions"]):
        return "conditional"
    return "supported"


def _statements(rows, text_key="text"):
    out = []
    for r in rows or []:
        ev = r.get("evidence")
        if ev and r.get(text_key):
            out.append({"text": r[text_key], "evidence": [_ev(ev)]})
    return out


def _field(statements):
    return {"status": "supported" if statements else "not_addressed", "statements": statements}


def _drag(analysis):
    drags = [f for f in analysis["findings"] if f["category"] == "drag_along"]
    if not drags:
        return None
    f = drags[0]
    if f["status"] == "missing":
        return {"status": "not_found", "fields": {}}
    d = f["fields"]["drag_along"]
    combo = {"all_required": "All of the following approvals are required.",
             "any_sufficient": "Any one of the following approvals is sufficient.",
             "single": "One approval is required."}.get(d["approval_combination"])
    approvals = []
    for a in d["triggering_approvals"]:
        text = a["evidence"]["quote"] if not a.get("definition_evidence") else a["definition_evidence"]["quote"]
        approvals.append({"text": text, "evidence": [_ev(a["evidence"])] + ([_ev(a["definition_evidence"])] if a.get("definition_evidence") else [])})
    if combo and approvals:
        approvals.insert(0, {"text": combo, "evidence": [_ev(f["operative_rule"]["evidence"])]})
    initiators = [{"text": d["triggering_party_label"]["value"], "evidence": [_ev(d["triggering_party_label"]["evidence"])]}] \
        if d.get("triggering_party_label") else []
    covered = []
    for c in d["covered_transactions"]:
        if c.get("definition"):
            covered.append({"text": c["definition"]["text"], "evidence": [_ev(c["definition"]["evidence"])]})
        else:
            covered.append({"text": c["term"], "evidence": [_ev(c["evidence"])]})
    cond = _statements(d["limitations"]) + _statements(d["exceptions"])
    fields = {
        "initiators": _field(initiators),
        "approvals": _field(approvals),
        "bound_holders": _field([{"text": b["evidence"]["quote"], "evidence": [_ev(b["evidence"])]} for b in d["bound_stockholders"]]),
        "covered_transactions": _field(covered),
        "holder_obligations": _field(_statements(d["obligations"])),
        "conditions_exceptions": _field(cond),
        "supporting_provisions": _field([{"text": s["quote"], "evidence": [_ev(s)]} for s in f["source_spans"]]),
    }
    if f["status"] != "supported":
        for v in fields.values():
            if v["status"] == "supported":
                v["status"] = "insufficient_evidence"
        for k in ("approvals", "covered_transactions", "holder_obligations"):
            if not fields[k]["statements"]:
                fields[k]["status"] = "insufficient_evidence"
    return {"status": "supported" if f["status"] == "supported" else "insufficient_evidence", "fields": fields,
            "right_id": f["id"]}


def presentation_view(analysis, *, synthetic=None, producer="dealspec.vertical.legal_rights"):
    """Project a ``dealspec-legal-rights-0.1`` analysis into ``dealspec.rights_analysis.v1``."""
    if (analysis or {}).get("schema") != CANONICAL_SCHEMA:
        return {"schema": SCHEMA, "status": "unavailable", "status_reason": "No rights analysis is available for this packet.",
                "provenance": {"kind": "analysis", "producer": producer, "snapshot_id": None, "synthetic": synthetic},
                "documents": [], "investors": [], "rights": [], "drag_along": None, "issues": []}
    findings = analysis["findings"]
    present = [f for f in findings if f["status"] != "missing"]
    by_id = {f["id"]: f for f in findings}
    inv_ids = {i["name"]: _slug(i["name"]) for i in analysis["investors"]}
    matrix = {}
    for r in analysis["investor_matrix"]:
        matrix.setdefault(r["finding_id"], []).append(r)

    modifying_docs = {by_id[i["from_finding"]]["governing_document"]["document_id"] for i in analysis["interactions"]
                      if i["kind"] in ("side_letter_override", "amendment")}
    documents = []
    for d in analysis["documents_considered"]:
        if not d["read"]:
            continue
        effect = ("references" if not d["operative_role"] else
                  "modifies" if d["document_id"] in modifying_docs else "establishes")
        documents.append({"document_id": d["document_id"], "title": d["document_id"], "role": d["role"], "effect": effect})

    major = [f for f in present if any(b["party"] == "Major Investor" for b in f["beneficiaries"])]
    investors = []
    for i in analysis["investors"]:
        classes = sorted({h["security_class"].replace(" Preferred", "") for h in i["holdings"]})
        designations = []
        if major and any(r["investor"] == i["name"] and r["applicability"] == "applies"
                         for f in major for r in matrix.get(f["id"], [])):
            designations.append("Major Investor")
        investors.append({"investor_id": inv_ids[i["name"]], "display_name": i["name"], "classes": classes,
                          "designations": designations})

    rights = []
    for f in present:
        evidence = [_ev(s) for s in f["source_spans"]]
        if not evidence:
            continue
        holders = [r for r in matrix.get(f["id"], []) if r["applicability"] == "applies" and r["role"] in ("beneficiary", "approver")]
        desc = ", ".join(b["party"] for b in f["beneficiaries"] if b["kind"] != "company") or "Not established"
        obligations = [{"text": b["evidence"]["quote"], "evidence": [_ev(b["evidence"])]}
                       for b in f["bound_parties"] if b["kind"] == "company" and b.get("evidence")]
        if obligations:
            obligations = [{"text": f["operative_rule"]["text"], "evidence": [_ev(f["operative_rule"]["evidence"])]}]
        conditions = []
        for c in f["conditions"]:
            if c.get("evidence"):
                conditions.append({"kind": "threshold" if c["kind"] == "ownership_threshold" else "condition",
                                   "text": c["text"], "evidence": [_ev(c["evidence"])]})
        for t in f["thresholds"]:
            if t.get("evidence"):
                ev = [_ev(t["evidence"])] + ([_ev(t["definition_evidence"])] if t.get("definition_evidence") else [])
                conditions.append({"kind": "threshold", "text": (t["definition_evidence"]["quote"] if t.get("definition_evidence")
                                                                  else t["evidence"]["quote"]), "evidence": ev})
        for e in f["exceptions"]:
            if e.get("evidence"):
                conditions.append({"kind": "exception", "text": e["text"], "evidence": [_ev(e["evidence"])]})
        modified = []
        for m in f["modified_by"]:
            src = by_id.get(m["finding_id"])
            if src:
                modified.append({"document_id": src["governing_document"]["document_id"],
                                 "description": f"{m['relation'].replace('_', ' ')} ({m.get('scope', '')})".strip(),
                                 "evidence": [_ev(src["operative_rule"]["evidence"])]})
        rights.append({
            "right_id": f["id"], "category": _CATEGORY[f["category"]], "right_type": _RIGHT_TYPE.get(f["subtype"], "other"),
            "title": _TITLE.get(f["subtype"], CATEGORY_LABELS[f["category"]]),
            "summary": f["summary"],
            "holders": {"investor_ids": [inv_ids[r["investor"]] for r in holders if r["investor"] in inv_ids], "description": desc},
            "company_obligations": obligations, "conditions": conditions, "status": _status(f), "modified_by": modified,
            "evidence": evidence,
            "advanced": {"canonical_schema": CANONICAL_SCHEMA, "canonical_status": f["status"], "level": f["level"],
                         "review_state": f["review"]["state"], "fingerprint": f["fingerprint"],
                         "uncertainty": f["uncertainty"], "summary_source": f["summary_source"],
                         "investor_applicability": [{k: r[k] for k in ("investor", "role", "applicability", "reason")}
                                                    for r in matrix.get(f["id"], [])]},
        })

    issues = []
    for i in analysis["interactions"]:
        if i["kind"] in ("conflict", "reference_mismatch", "mfn_election_candidate", "supplement") and i["evidence"]:
            kind = {"conflict": "conflict", "reference_mismatch": "conflict"}.get(i["kind"], "unresolved")
            issues.append({"issue_id": i["id"], "kind": kind, "description": i["explanation"],
                           "related_right_ids": [x for x in (i["from_finding"], i["to_finding"]) if x],
                           "evidence": [_ev(e) for e in i["evidence"]]})
        elif i["kind"] == "defined_term_inconsistency":
            issues.append({"issue_id": i["id"], "kind": "uncertainty", "description": i["explanation"],
                           "related_right_ids": i.get("affected_findings", []), "evidence": [_ev(e) for e in i["evidence"]]})
    for f in findings:
        if f["status"] == "missing":
            issues.append({"issue_id": f["id"], "kind": "missing_document", "description": f"{f['category_label']}: {f['uncertainty'][0]}",
                           "related_right_ids": [], "evidence": []})
        elif f["status"] == "ambiguous":
            issues.append({"issue_id": "uncertain:" + f["id"], "kind": "uncertainty", "description": "; ".join(f["uncertainty"]),
                           "related_right_ids": [f["id"]], "evidence": [_ev(f["operative_rule"]["evidence"])]})
    status = "available" if rights else "insufficient_evidence"
    return {
        "schema": SCHEMA, "status": status,
        "status_reason": None if rights else "No rights provisions were recognised in the supplied documents; nothing is inferred.",
        "provenance": {"kind": "analysis", "producer": producer, "canonical_schema": CANONICAL_SCHEMA,
                       "snapshot_id": analysis.get("snapshot_id"), "synthetic": synthetic},
        "documents": documents, "investors": investors, "rights": rights, "drag_along": _drag(analysis), "issues": issues,
        "assurance_eligible": False, "limitations": analysis["limitations"],
    }
