"""Source-bound provisional scheduled-financing arithmetic.

This adapter uses the existing exact scheduled-consideration arithmetic while
keeping static HTML candidates separate from reviewed or verified facts.
"""
from .tranche import calculate_scheduled
import re

SCHEMA = "dealspec-provisional-scheduled-financing-analysis-0.3"
TERM_KEYS = ("price", "shares", "cash")
SCOPE_KEYS = ("issuer", "investor", "security_class", "financing_round", "closing_tranche")
# Reviewer decisions. "needs_more_information" is a distinct, stored state: the
# reviewer could not yet approve or reject the value, so it can never contribute
# to arithmetic. It is not an alias for "rejected" or for an absent decision.
DECISIONS = ("accepted", "rejected", "needs_more_information")


def _ref(doc, projection, value):
    if type(value) is not dict:
        raise ValueError("source reference required")
    text = projection.get("text") or ""
    start, end = value.get("start"), value.get("end")
    if (value.get("document_id") != doc.get("id") or value.get("raw_sha256") != doc.get("raw_sha256")
            or value.get("projection_sha256") != projection.get("projection_sha256")
            or type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text)
            or text[start:end] != value.get("quote")):
        raise ValueError("stale or inexact review-projection source reference")
    expected = [{"start": run["source_start"], "end": run["source_end"],
                 "projection_start": run["projection_start"], "projection_end": run["projection_end"]}
                for run in (projection.get("source_location") or {}).get("runs", [])
                if run["projection_start"] < end and start < run["projection_end"]]
    if not expected or value.get("source_intervals") != expected:
        raise ValueError("original-source interval mapping required")
    return {k: value[k] for k in ("document_id", "section_id", "start", "end", "quote",
                                  "raw_sha256", "projection_sha256", "source_intervals",
                                  "source_offset_unit", "projection_offset_unit") if k in value}


def analyze_provisional_schedule(report, mapping):
    """Calculate scheduled consideration for explicitly selected candidates.

    Caller-provided row and scope associations remain provisional. This
    function validates candidate/source identity, but cannot establish browser
    visibility, table rendering, contractual interpretation or settlement.
    """
    if (type(mapping) is not dict or set(mapping) != {"snapshot_id", "rows", "candidate_decisions"} or
            type(mapping.get("rows")) is not list or not mapping["rows"]):
        raise ValueError("provisional schedule rows required")
    if not isinstance(mapping["snapshot_id"], str) or mapping["snapshot_id"] != report.get("snapshot_id"):
        raise ValueError("stale document snapshot")
    decisions = mapping["candidate_decisions"]
    if type(decisions) is not dict or any(value not in DECISIONS for value in decisions.values()):
        raise ValueError("invalid candidate decisions")
    candidates = {c.get("candidate_id"): c for c in report.get("review_only_candidates") or []}
    documents = {d.get("id"): d for d in report.get("documents") or []}
    output = []
    used = set()
    for row in mapping["rows"]:
        if type(row) is not dict or set(row) != {"terms", "scope", "assumptions"}:
            raise ValueError("invalid provisional row")
        if type(row["terms"]) is not dict or set(row["terms"]) != set(TERM_KEYS):
            raise ValueError("price, shares and cash candidate IDs required")
        if type(row["scope"]) is not dict or set(row["scope"]) != set(SCOPE_KEYS):
            raise ValueError("all provisional scope claims required")
        assumptions = row["assumptions"]
        if (type(assumptions) is not list or not assumptions or
                any(not isinstance(x, str) or not x.strip() or len(x) > 1000 for x in assumptions)):
            raise ValueError("explicit bounded assumptions required")
        selected = {}
        for key in TERM_KEYS:
            term = row["terms"][key]
            correction = None
            if type(term) is str:
                candidate_id = term
            elif type(term) is dict and set(term) == {"candidate_id", "value", "evidence", "rationale"}:
                candidate_id = term["candidate_id"]
                if decisions.get(candidate_id) == "rejected":
                    raise ValueError("rejected candidate cannot be corrected or selected")
                if decisions.get(candidate_id) == "needs_more_information":
                    raise ValueError("candidate marked as needing more information cannot be corrected or selected")
                if (not isinstance(term["value"], str) or not term["value"].strip() or len(term["value"]) > 100 or
                        not isinstance(term["rationale"], str) or not term["rationale"].strip() or len(term["rationale"]) > 2000 or
                        type(term["evidence"]) is not list or not term["evidence"]):
                    raise ValueError("correction value, evidence and rationale required")
                correction = term
            else:
                raise ValueError("candidate ID or evidence-linked correction required")
            candidate = candidates.get(candidate_id)
            if candidate is None or candidate.get("key") != key:
                raise ValueError("candidate key mismatch or unknown candidate")
            if decisions.get(candidate_id) == "rejected":
                raise ValueError("rejected candidate cannot contribute")
            if decisions.get(candidate_id) == "needs_more_information":
                raise ValueError("candidate marked as needing more information cannot contribute")
            if decisions.get(candidate_id) != "accepted":
                raise ValueError("selected candidate must be explicitly accepted")
            doc = documents.get(candidate.get("document_id"))
            projection = (doc or {}).get("review_projection") or {}
            if (not doc or candidate.get("assurance_eligible") is not False or
                    candidate.get("raw_sha256") != doc.get("raw_sha256") or
                    candidate.get("projection_sha256") != projection.get("projection_sha256") or
                    candidate.get("visibility_status") != "unverified_review_projection"):
                raise ValueError("candidate is stale or outside review-only projection")
            refs = [_ref(doc, projection, r) for group in ("evidence", "header_evidence", "provision_evidence")
                    for r in candidate.get(group) or []]
            if not refs:
                raise ValueError("candidate lacks source-bound evidence")
            original_value = str(candidate.get("value"))
            value = original_value
            selected_term = {"candidate_id": candidate_id, "value": original_value,
                             "document_id": doc["id"], "evidence": refs,
                             "visibility_status": candidate["visibility_status"],
                             "extraction_method": candidate.get("extraction_method")}
            renderer_state = candidate.get("renderer_cell_evidence_state") or "not_attached"
            selected_term["renderer_cell_evidence_state"] = renderer_state
            if renderer_state == "bound_review_only":
                from .projection_bridge import bind_table_candidate_to_renderer
                renderer_projection = doc.get("renderer_review_projection")
                expected_renderer_evidence = bind_table_candidate_to_renderer(
                    candidate, projection, renderer_projection, cell_role="value")
                if candidate.get("renderer_cell_evidence") != expected_renderer_evidence:
                    raise ValueError("stored renderer cell evidence does not match current source")
                selected_term["renderer_cell_evidence"] = expected_renderer_evidence
            elif candidate.get("renderer_cell_evidence") is not None:
                raise ValueError("renderer cell evidence state is inconsistent")
            if correction:
                correction_refs = []
                for raw_ref in correction["evidence"]:
                    evidence_doc = documents.get(raw_ref.get("document_id")) if isinstance(raw_ref, dict) else None
                    if not evidence_doc:
                        raise ValueError("correction evidence must cite a document in this packet")
                    correction_refs.append(_ref(evidence_doc, evidence_doc.get("review_projection") or {}, raw_ref))
                if not correction_refs:
                    raise ValueError("correction evidence required")
                digits = re.sub(r"[^0-9.]", "", correction["value"])
                if not digits or any(digits not in re.sub(r"[^0-9.]", "", ref["quote"]) for ref in correction_refs):
                    raise ValueError("corrected value is not supported by cited source evidence")
                value = correction["value"]
                selected_term.update({"original_value": original_value, "value": value,
                                      "fact_state": "human_reviewed_correction",
                                      "review_state": "corrected_by_operator",
                                      "correction": {"evidence": correction_refs, "rationale": correction["rationale"]}})
            else:
                selected_term.update({"fact_state": "extracted_candidate", "review_state": "not_human_reviewed"})
            selected[key] = selected_term
            used.add(candidate_id)
        if len({selected[k]["document_id"] for k in TERM_KEYS}) != 1:
            raise ValueError("scheduled terms must come from one purchase document")
        if any(not any(re.search(r"\bUSD\b|\$", ref["quote"], re.I) for ref in selected[key]["evidence"])
               for key in ("price", "cash")):
            raise ValueError("explicit USD evidence required for price and cash")
        scope, scope_evidence = {}, {}
        for key in SCOPE_KEYS:
            claim = row["scope"][key]
            if type(claim) is not dict or set(claim) != {"value", "evidence", "rationale"}:
                raise ValueError("scope claim, evidence and rationale required")
            value, rationale = claim["value"], claim["rationale"]
            if (not isinstance(value, str) or not value.strip() or len(value) > 200 or
                    not isinstance(rationale, str) or not rationale.strip() or len(rationale) > 2000 or
                    type(claim["evidence"]) is not list or not claim["evidence"]):
                raise ValueError("scope claim, evidence and rationale required")
            refs = []
            for raw_ref in claim["evidence"]:
                doc = documents.get(raw_ref.get("document_id")) if isinstance(raw_ref, dict) else None
                projection = (doc or {}).get("review_projection") or {}
                ref = _ref(doc, projection, raw_ref) if doc else None
                if value.casefold() not in ref["quote"].casefold():
                    raise ValueError("scope claim not anchored in cited source")
                refs.append(ref)
            scope[key] = value
            scope_evidence[key] = refs
        source_document = documents[selected["price"]["document_id"]]
        # The existing exact arithmetic is reused without promoting the source
        # candidates into the assurance-ready review journal.
        normalized = {"scope": scope, "scope_evidence": scope_evidence,
                      "inputs": {key: {"amount": selected[key]["value"],
                                       "units": {"price": "USD/share", "shares": "shares", "cash": "USD"}[key],
                                       "interpretation": "Selected source candidate; association remains provisional.",
                                       "evidence": selected[key]["evidence"]} for key in TERM_KEYS},
                      "currency_evidence": [], "dependencies": [],
                      "packet_fingerprint": report.get("snapshot_id"),
                      "interpretation_status": "provisional_source_interpretation_not_human_adjudication"}
        calculation = calculate_scheduled(normalized)
        output.append({"fact_state": "human_reviewed_input" if any(selected[k]["fact_state"] == "human_reviewed_correction" for k in TERM_KEYS) else "extracted_candidate",
                       "interpretation_state": "provisional",
                       "review_state": "contains_operator_correction" if any(selected[k]["fact_state"] == "human_reviewed_correction" for k in TERM_KEYS) else "not_human_reviewed",
                       "assurance_state": "not_verified",
                       "scope": scope, "scope_evidence": scope_evidence, "terms": selected,
                       "assumptions": assumptions, "calculation": calculation,
                       "limitations": ["Source layout and visibility remain unverified.",
                                       "Candidate-to-tranche association is a provisional interpretation.",
                                       "Actual funding, issuance, conditions, rounding and legal effect are not established."],
                       "source_document_id": source_document["id"]})
    return {"schema": SCHEMA, "status": "provisional", "rows": output,
            "used_candidate_ids": sorted(used),
            "needs_more_information_candidate_ids": sorted(
                cid for cid, value in decisions.items() if value == "needs_more_information"),
            "assurance_state": "not_verified"}
