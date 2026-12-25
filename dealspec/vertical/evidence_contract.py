"""Consumer side of the extraction -> financial evidence contract.

The extraction layer (producer) emits a real-packet report. The transaction
proposal (consumer) reads only the fields listed in ``CONTRACT`` and never
re-extracts text. This module checks a report against that contract and turns
every gap into an explicit exception, so missing extraction evidence can
never silently become an assumed financial fact.

Information states used downstream:
- ``extracted``: a producer source statement, not yet reviewed;
- ``reviewed``: bound by an operator review/attestation in the analysis;
- ``derived``: computed exactly from extracted or reviewed values;
- ``provisional``: an explicit operator or round-price assumption;
- ``verified``: only an analysis conclusion derived from reviewed evidence;
- ``missing``: required evidence the producer did not emit.
"""

CONTRACT_SCHEMA = "dealspec-financial-evidence-contract-0.1"
SCOPE_FIELDS = ("company", "financing_event", "security_class", "effective_date", "recorded_date")
ISSUANCE_KEYS = ("price", "shares", "cash")
EVIDENCE_FIELDS = {"document_id", "section_id", "start", "end", "quote", "raw_sha256", "projection_sha256"}

CONTRACT = {
    "schema": CONTRACT_SCHEMA,
    "producer_fields": {
        "documents[]": "id, role, format, raw_sha256, projection_sha256, projection_state, text, "
                       "sections[] {id, start, end, text}",
        "resolution.mentions[]": "id, state ('source_statement'), identity {key, amount, units, currency, status, "
                                 "document_id, company, financing_event, security_class, effective_date, "
                                 "recorded_date}, evidence[] (exact spans), qualifier_evidence {field: spans}, "
                                 "conflicting_qualifiers[]",
        "resolution.amendment_signals[]": "document_id, state, evidence (exact span)",
        "resolution.amendment_signals_truncated": "bool",
        "resolution.amendment_context.scan_available": "bool",
        "resolution.references[]": "document_id, kind, label, state ('resolved_textual_target'|'unresolved'), "
                                   "reference (exact span), targets[]",
        "packet_completeness.attachment_references_not_located_in_source_document": "int",
        "review_only_candidates[]": "never consumed; listed as review exceptions (assurance_eligible=false)",
        "capitalization_positions[]": "optional structured holder rows {holder, security_class, shares, "
                                      "original_price, conversion_price, preference_multiple, seniority, "
                                      "participation, election, evidence[]}; absent -> statement rows parsed "
                                      "by capitalization_evidence (the same parser the analysis binds against)",
    },
}


def _span_ok(ref):
    return isinstance(ref, dict) and set(ref) >= EVIDENCE_FIELDS - {"projection_sha256"}


def check_report(report, reviewed=None, scan_available=None):
    """Return the contract status, per-scope completeness and every exception.

    ``reviewed`` maps a review-only document id to its validated
    reviewed-position record (``EvidencePacket.reviewed_positions``). Only that
    document's unavailability, and its consumed cells, become review items.
    ``scan_available`` is the packet's scan state with reviewed documents
    scanned by the review validator.
    """
    exceptions = []
    reviewed = reviewed or {}
    resolution = report.get("resolution") or {}
    docs = report.get("documents") or []
    for doc in docs:
        if doc.get("projection_state") != "available":
            if doc.get("id") in reviewed:
                record = reviewed[doc["id"]]
                exceptions.append({"kind": "document_consumed_as_reviewed_positions", "severity": "review",
                                   "document_id": doc["id"],
                                   "detail": f"{len(record['rows'])} position(s) reviewed by {record['reviewer']} at "
                                             f"{record['reviewed_at']}; {record['label']}; the rest of the document "
                                             "is not consumed"})
                continue
            exceptions.append({"kind": "document_projection_unavailable", "severity": "blocking",
                               "document_id": doc.get("id"),
                               "detail": "; ".join(doc.get("warnings") or []) or "projection unavailable"})
    context = resolution.get("amendment_context") or {}
    if not context.get("scan_available", False) and not (reviewed and scan_available):
        exceptions.append({"kind": "amendment_scan_unavailable", "severity": "blocking",
                           "detail": "amendment signals cannot be relied on"})
    if resolution.get("amendment_signals_truncated"):
        exceptions.append({"kind": "amendment_signals_truncated", "severity": "blocking",
                           "detail": "more amendment signals than the producer bound"})
    for ref in resolution.get("references") or []:
        if ref.get("state") != "resolved_textual_target":
            exceptions.append({"kind": "unresolved_reference", "severity": "blocking",
                               "document_id": ref.get("document_id"),
                               "detail": f"{ref.get('kind')} {ref.get('label')} not located",
                               "evidence": ref.get("reference")})
    missing_attachments = (report.get("packet_completeness") or {}).get(
        "attachment_references_not_located_in_source_document") or 0
    if missing_attachments:
        exceptions.append({"kind": "attachment_reference_not_located", "severity": "blocking",
                           "detail": f"{missing_attachments} exhibit/schedule/annex reference(s) not located"})
    consumed = {f["candidate_id"] for record in reviewed.values() for row in record["rows"]
                for f in row["evidence"].values()}
    for candidate in report.get("review_only_candidates") or []:
        if candidate.get("candidate_id") in consumed:
            continue  # reported once per document as document_consumed_as_reviewed_positions
        exceptions.append({"kind": "review_only_candidate_not_consumed", "severity": "review",
                           "document_id": candidate.get("document_id"),
                           "detail": f"{candidate.get('key')} {candidate.get('value')} is review-only "
                                     "(assurance_eligible=false) and was not used",
                           "evidence": candidate.get("evidence")})
    mentions = [m for m in resolution.get("mentions") or [] if m.get("state") == "source_statement"]
    incomplete = []
    for m in mentions:
        identity = m.get("identity") or {}
        if identity.get("key") not in ISSUANCE_KEYS + ("liquidation_multiple",):
            continue
        missing = [f for f in SCOPE_FIELDS if not identity.get(f)]
        bad_spans = not m.get("evidence") or not all(_span_ok(r) for r in m["evidence"])
        if missing or bad_spans or identity.get("status") != "executed" or m.get("conflicting_qualifiers"):
            item = {"mention_id": m.get("id"), "key": identity.get("key"), "amount": identity.get("amount"),
                    "document_id": identity.get("document_id"), "missing_scope_fields": missing,
                    "conflicting_qualifiers": m.get("conflicting_qualifiers") or [],
                    "status": identity.get("status"), "evidence": (m.get("evidence") or [None])[0]}
            if bad_spans:
                item["evidence_invalid"] = True
            incomplete.append(item)
            exceptions.append({"kind": "extracted_fact_incomplete", "severity": "review",
                               "document_id": item["document_id"],
                               "detail": f"{item['key']} {item['amount']}: missing "
                                         f"{', '.join(missing) or 'none'}; conflicts "
                                         f"{', '.join(item['conflicting_qualifiers']) or 'none'}; "
                                         f"status {item['status']}",
                               "evidence": item["evidence"]})
    # Scopes with some but not all issuance facts: the missing keys are listed,
    # never assumed.
    groups = {}
    for m in mentions:
        identity = m.get("identity") or {}
        if identity.get("key") in ISSUANCE_KEYS and identity.get("security_class") and identity.get("financing_event"):
            groups.setdefault((identity.get("financing_event"), identity.get("security_class")), {}).setdefault(
                identity["key"], []).append(m)
    partial = []
    for (event, cls), by_key in sorted(groups.items()):
        absent = [k for k in ISSUANCE_KEYS if k not in by_key]
        duplicated = [k for k, v in by_key.items() if len({(x["identity"].get("amount")) for x in v}) > 1]
        if absent or duplicated:
            partial.append({"financing_event": event, "security_class": cls, "missing_keys": absent,
                            "conflicting_keys": duplicated})
            exceptions.append({"kind": "issuance_evidence_incomplete", "severity": "review",
                               "detail": f"{event} / {cls}: missing {', '.join(absent) or 'none'}; "
                                         f"conflicting {', '.join(duplicated) or 'none'}"})
    blocking = [e for e in exceptions if e["severity"] == "blocking"]
    return {"schema": CONTRACT_SCHEMA,
            "status": "blocked" if blocking else "consumable",
            "capitalization_source": ("reviewed_table_positions" if reviewed else
                                      "structured_position_facts" if report.get("capitalization_positions")
                                      else "statement_rows_via_capitalization_evidence"),
            "review_only_candidates_excluded": len(report.get("review_only_candidates") or []),
            "incomplete_facts": incomplete, "partial_scopes": partial, "exceptions": exceptions}
