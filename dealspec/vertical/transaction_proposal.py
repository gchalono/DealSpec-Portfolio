"""Populate the canonical transaction state from extracted evidence.

The operator should review evidence, not retype it. This module turns the
packet's extracted facts and capitalization statements into a complete
proposed analysis request:

- the financing scope (company, event, class, effective and recorded dates),
- the reviewed issuance facts (price, shares, cash) and their evidence,
- the capitalization model, holder balances and one exact citation per input,
- valuation positions derived from that same capitalization,
- the operative-term review for the reviewed class's preference multiple.

Nothing here is a determination. Every proposed input still passes through
operator review, attestation and the analysis's own binding and consistency
checks. Inputs that only the operator can supply (approvals, policy, exit
proceeds, the valuation figure if not implied by the round price) are listed
explicitly rather than invented.
"""
from collections import defaultdict
from fractions import Fraction

from .capitalization_evidence import _rows, _value
from .closing_statement import closing_cross_check
from .domain_bridge import existing_positions_from_capitalization
from .evidence_contract import check_report
from .operative_terms import resolve
from .scope import evidence
from .transaction_state import reconcile_operative_terms

SCOPE_FIELDS = ("company", "financing_event", "security_class", "effective_date", "recorded_date")
ISSUANCE_KEYS = ("price", "shares", "cash")
MULTIPLE_TERMS = ("Liquidation Preference Multiple", "Liquidation Multiple", "Preference Multiple")


def _class_id(group):
    return group if group.casefold().endswith(" stock") else group + " Stock"


def _scope_key(identity):
    return tuple(identity.get(f) for f in SCOPE_FIELDS)


def candidate_scopes(packet, as_of):
    """Scopes with exactly one executed price, share and cash fact, effective by ``as_of``."""
    groups = defaultdict(lambda: defaultdict(list))
    for fact in packet.facts:
        identity = fact["identity"]
        if identity.get("status") == "executed" and identity.get("key") in (*ISSUANCE_KEYS, "liquidation_multiple"):
            if all(identity.get(f) for f in SCOPE_FIELDS):
                groups[_scope_key(identity)][identity["key"]].append(fact)
    out = []
    for key, facts in groups.items():
        for k in ISSUANCE_KEYS:
            facts[k] = _corroborated(packet, facts.get(k, []), facts)
        if all(len(facts.get(k, [])) == 1 for k in ISSUANCE_KEYS) and key[3] <= as_of:
            out.append((dict(zip(SCOPE_FIELDS, key)), facts))
    return sorted(out, key=lambda item: (item[0]["effective_date"], item[0]["security_class"]))


def _corroborates(a, b):
    i, j = a["identity"], b["identity"]
    return (i["document_id"] != j["document_id"] and i.get("currency") == j.get("currency")
            and i.get("units") == j.get("units") and Fraction(i["amount"]) == Fraction(j["amount"])
            and not a.get("conflicting_qualifiers") and not b.get("conflicting_qualifiers")
            and i.get("holder") is None and j.get("holder") is None)


def _corroborated(packet, facts, by_key):
    """One statement, with corroborating statements recorded, or the list unchanged.

    Statements in distinct documents with identical scope (the grouping key),
    currency, units and amount corroborate. The selected statement is in a
    document no other issuance key uses (the reconciliation needs independent
    documents), preferring a closing statement. Any disagreement leaves the
    list unchanged: the scope is not a candidate and the conflict is reported.
    """
    if len(facts) < 2 or not all(_corroborates(a, b) for x, a in enumerate(facts) for b in facts[x + 1:]):
        return facts
    others = {f["identity"]["document_id"] for k, v in by_key.items() if v is not facts for f in v}
    ranked = sorted(facts, key=lambda f: (f["identity"]["document_id"] in others,
                                          packet.documents[f["identity"]["document_id"]].get("role") != "closing",
                                          f["identity"]["document_id"]))
    chosen = dict(ranked[0])
    chosen["corroborating"] = [f["id"] for f in ranked[1:]]
    return [chosen]


def _incomplete_scope_exceptions(packet, as_of):
    """Explain why a fully scoped financing is not a candidate.

    The analysis accepts exactly one statement per issuance key and scope. A
    second statement, even with an identical amount (an agreement and its
    closing statement), is a competing occurrence. Neither is chosen here.
    """
    groups = defaultdict(lambda: defaultdict(list))
    for fact in packet.facts:
        identity = fact["identity"]
        if (identity.get("status") == "executed" and identity.get("key") in ISSUANCE_KEYS
                and all(identity.get(f) for f in SCOPE_FIELDS) and identity["effective_date"] <= as_of):
            groups[_scope_key(identity)][identity["key"]].append(fact)
    out = []
    for key, facts in sorted(groups.items()):
        for k in ISSUANCE_KEYS:
            if len(facts.get(k, [])) > 1:
                amounts = sorted({(f["identity"].get("currency") or "") + " " + str(Fraction(f["identity"]["amount"]))
                                  for f in facts[k]})
                amounts = [a.strip() for a in amounts]
                docs = sorted({f["identity"]["document_id"] for f in facts[k]})
                out.append({"kind": "duplicate_issuance_statement" if len(amounts) == 1 else "conflicting_issuance_statement",
                            "severity": "blocking", "detail": f"{key[1]} / {key[2]}: {len(facts[k])} {k} statements "
                            f"(amounts {', '.join(amounts)}) in {', '.join(docs)}; the analysis requires exactly one, "
                            "and none is selected automatically", "documents": docs})
    return out


def _header_span(packet, fact):
    """One contiguous citation within a single section covering every scope qualifier.

    Prefers the section holding the fact itself; returns None when no single
    section states the whole scope (the operator must then supply it).
    """
    doc_id = fact["identity"]["document_id"]
    by_section = {}
    for field in SCOPE_FIELDS:
        for r in fact.get("qualifier_evidence", {}).get(field, []):
            if r["document_id"] == doc_id:
                by_section.setdefault(r["section_id"], {}).setdefault(field, []).append(r)
    own = [e["section_id"] for e in fact.get("evidence", []) if e["document_id"] == doc_id]
    order = sorted(by_section, key=lambda sid: (sid not in own, sid))
    doc = packet.documents[doc_id]
    for sid in order:
        fields = by_section[sid]
        if set(fields) != set(SCOPE_FIELDS):
            continue
        refs = [r for rs in fields.values() for r in rs]
        section = next(s for s in doc["sections"] if s["id"] == sid)
        # ``evidence`` takes section-relative offsets; qualifier spans are absolute.
        return evidence(doc, section, min(r["start"] for r in refs) - section["start"],
                        max(r["end"] for r in refs) - section["start"])
    return None


def _capitalization(packet, scope, as_of=None, known_at=None):
    reviewed = getattr(packet, "reviewed_positions", None)
    if reviewed:
        from .reviewed_capitalization import build_reviewed_capitalization
        if len(reviewed) != 1:
            return {"status": "unresolved", "reason": "one_reviewed_capitalization_document_required"}
        built = build_reviewed_capitalization(packet.term_documents, next(iter(reviewed.values())),
                                              as_of=as_of, known_at=known_at)
        if built["status"] == "proposed" and built["approved_model"]["common"] and \
                scope["company"] != next(iter(reviewed.values()))["company"]:
            return {"status": "unresolved", "reason": "reviewed_capitalization_issuer_mismatch"}
        return built
    return _sentence_capitalization(packet, scope)


def _sentence_capitalization(packet, scope):
    rows = defaultdict(list)
    for doc in packet.documents.values():
        for row, statement in _rows(doc, scope):
            rows[(row["group"].casefold().removesuffix(" stock"), row["holder"])].append((row, statement))
    conflicts, positions = [], []
    for (group, holder), stated in rows.items():
        signatures = {tuple(None if r[k] is None else str(_value(r, k)) for k in
                            ("shares", "original_price", "conversion_price", "preference_multiple", "seniority",
                             "participation", "election", "accrued_preference", "participation_cap_multiple"))
                      for r, _ in stated}
        if len(signatures) != 1:
            conflicts.append({"group": stated[0][0]["group"], "holder": holder,
                              "statements": [s["quote"][:300] for _, s in stated]})
            continue
        positions.append(stated)
    if conflicts:
        return {"status": "unresolved", "reason": "conflicting_capitalization_statements", "conflicts": conflicts}
    if not positions:
        return {"status": "unresolved", "reason": "no_capitalization_statements_for_issuer"}
    common, preferred, holdings, cites = {}, {}, {}, defaultdict(list)
    for stated in positions:
        row = stated[0][0]
        refs = [s for _, s in stated]
        holder = row["holder"]
        shares = _value(row, "shares")
        if row["original_price"] is None:
            group = "Common"
            common[group] = common.get(group, 0) + shares
            holdings.setdefault(group, {})[holder] = str(shares)
            cites[f"common.{group}.shares"] += refs
            cites[f"holdings.{group}.{holder}.common_equivalents"] += refs
            continue
        cls = _class_id(row["group"])
        terms = {"original_price": str(_value(row, "original_price")),
                 "conversion_price": str(_value(row, "conversion_price")),
                 "preference_multiple": str(_value(row, "preference_multiple")),
                 "seniority": int(_value(row, "seniority")),
                 "participation": _value(row, "participation"), "election": _value(row, "election")}
        if row["participation_cap_multiple"]:
            terms["participation_cap_multiple"] = str(_value(row, "participation_cap_multiple"))
        if row["accrued_preference"]:
            terms["accrued_preference"] = str(_value(row, "accrued_preference"))
        item = preferred.setdefault(cls, {"id": cls, "shares": Fraction(0), **terms})
        if any(item[k] != v for k, v in terms.items()):
            return {"status": "unresolved", "reason": "class_terms_differ_between_holders", "class": cls}
        item["shares"] += shares
        equivalents = shares * Fraction(terms["original_price"]) / Fraction(terms["conversion_price"])
        holdings.setdefault(cls, {})[holder] = str(equivalents)
        for field in ("shares", *terms):
            cites[f"preferred.{cls}.{field}"] += refs
        cites[f"holdings.{cls}.{holder}.common_equivalents"] += refs
    model = {"kind": "waterfall", "common": {k: str(v) for k, v in common.items()},
             "preferred": [{**v, "shares": str(v["shares"])} for v in preferred.values()]}
    evidence_list = [{"path": path, "evidence": list({(r["document_id"], r["start"]): r for r in refs}.values())}
                     for path, refs in cites.items()]
    return {"status": "proposed", "approved_model": model, "holdings": holdings,
            "model_input_evidence": evidence_list}


EXTRACTED, DERIVED, PROVISIONAL, MISSING = "extracted", "derived", "provisional", "missing"


def propose_transaction(packet, *, as_of, known_at, scope=None, report=None):
    """Return a proposed analysis request built from extracted evidence.

    ``report`` is the producer report; its contract check supplies the
    exceptions the operator must review. A blocked contract yields no
    proposed figures.
    """
    reviewed = packet.reviewed_positions if hasattr(packet, "reviewed_positions") else {}
    contract = (check_report(report, reviewed, packet.source_ready if reviewed else None)
                if report is not None else None)
    if getattr(packet, "review_refusals", None):
        return {"status": "blocked_by_extraction_contract", "reason": "capitalization_review_refused",
                "review_refusals": packet.review_refusals, "contract": contract,
                "exceptions": (contract or {}).get("exceptions", [])}
    candidates = candidate_scopes(packet, as_of)
    listed = [c[0] for c in candidates]
    if contract is not None and contract["status"] == "blocked":
        return {"status": "blocked_by_extraction_contract", "reason": "producer_evidence_not_consumable",
                "candidate_scopes": listed, "contract": contract, "exceptions": contract["exceptions"]}
    if scope is not None:
        chosen = [c for c in candidates if all(c[0][f] == scope.get(f) for f in SCOPE_FIELDS if scope.get(f))]
    else:
        chosen = candidates
    exceptions = list(contract["exceptions"]) if contract else []
    if not chosen:
        exceptions += _incomplete_scope_exceptions(packet, as_of)
    if len(chosen) != 1:
        return {"status": "scope_selection_required" if chosen else "unresolved",
                "reason": "multiple_financing_scopes" if chosen else "no_complete_issuance_evidence",
                "candidate_scopes": listed, "contract": contract, "exceptions": exceptions}
    scope, facts = chosen[0]
    proposal = {"status": "proposed", "scope": scope, "candidate_scopes": listed, "contract": contract,
                "exceptions": exceptions,
                "as_of": as_of, "known_at": known_at, "input_status": {}, "required_operator_inputs": []}
    proposal["reviewed_terms"] = {k: facts[k][0]["id"] for k in ISSUANCE_KEYS}
    corroborated = {k: facts[k][0]["corroborating"] for k in ISSUANCE_KEYS if facts[k][0].get("corroborating")}
    if corroborated:
        proposal["corroborating_statements"] = corroborated
    sources = {facts[k][0]["identity"]["document_id"] for k in ISSUANCE_KEYS}
    if len(sources) < 2:
        # The issuance reconciliation needs independent documents; say so now.
        proposal["exceptions"].append({"kind": "issuance_single_source", "severity": "blocking",
                                       "detail": "price, shares and cash all come from " + sources.pop() +
                                                 "; the reconciliation requires at least two source documents"})
    proposal["dependencies"] = {k: list(facts[k][0]["evidence"]) +
                                [r for refs in facts[k][0].get("qualifier_evidence", {}).values() for r in refs]
                                for k in ISSUANCE_KEYS}
    for k in ISSUANCE_KEYS:
        proposal["input_status"][f"issuance.{k}"] = EXTRACTED
    cap = _capitalization(packet, scope, as_of, known_at)
    proposal["capitalization"] = cap
    if cap["status"] != "proposed":
        # Issuance arithmetic depends on the reviewed SPA price, share count,
        # and aggregate contractual consideration. It does not depend on a
        # complete cap table or a liquidation waterfall. Preserve those
        # supported inputs while making all downstream assumptions explicit.
        proposal["status"] = "proposed_issuance_only"
        proposal["reason"] = "capitalization_unavailable_issuance_can_be_reviewed_independently"
        proposal["input_status"]["capitalization"] = MISSING
        proposal["input_status"]["valuation"] = MISSING
        proposal["input_status"]["preference"] = MISSING
        proposal["input_status"]["consideration.cash_component"] = MISSING
        proposal["input_status"]["consideration.noncash_component"] = MISSING
        proposal["input_status"]["consideration.payment"] = MISSING
        proposal["required_operator_inputs"] += ["reviewer", "review_attestation"]
        proposal["limitations"] = [
            "Only the reviewed class-wide price, share quantity and aggregate contractual consideration can be reconciled.",
            "Cash and noncash consideration components are unresolved unless separately evidenced and reviewed.",
            "Payment or receipt is not established by an amount payable or an aggregate purchase price.",
            "No valuation, capitalization, ownership or liquidation waterfall conclusion is produced.",
        ]
        return proposal
    if any(d.get("role") == "closing" for d in packet.documents.values()):
        cross = closing_cross_check(packet, scope, issuance_cash=facts["cash"][0]["identity"]["amount"],
                                    issuance_shares=facts["shares"][0]["identity"]["amount"],
                                    expected_investors=set(cap["holdings"].get(scope["security_class"], {})))
        proposal["closing_cross_check"] = cross
        proposal["exceptions"] += cross["exceptions"]
        proposal["input_status"]["closing.payment"] = ("asserted_not_verified" if cross["payment_status"] ==
                                                       "asserted_by_closing_statement" else MISSING)
    for item in cap["model_input_evidence"]:
        # Holder common equivalents are computed (shares x OIP / CP).
        proposal["input_status"][item["path"]] = DERIVED if item["path"].endswith(".common_equivalents") else EXTRACTED
    # Preference multiple for the reviewed class: operative resolution first.
    header = _header_span(packet, facts["price"][0])
    review = None
    for term in MULTIPLE_TERMS:
        result = resolve(packet.term_documents, term, as_of=as_of,
                         scope={"security_class": scope["security_class"]}, known_at=known_at)
        if result["status"] == "validated_textual" and header is not None:
            review = {"id": "operative-" + scope["security_class"], "key": "liquidation_multiple", "term": term,
                      "resolver_scope": {"security_class": scope["security_class"]}, "financial_scope": scope,
                      "decision": None, "interpretation": None, "conditions_reviewed": None,
                      "exceptions_reviewed": None, "scope_evidence": [header],
                      "proposed_value": result["value"], "priority_basis": result.get("priority_basis")}
            break
    if header is None:
        proposal["exceptions"].append({"kind": "scope_citation_not_in_one_section", "severity": "review",
                                       "detail": "no single section of " + facts["price"][0]["identity"]["document_id"] +
                                                 " states the full financing scope; the operative-term review needs "
                                                 "an operator-supplied scope citation"})
    if review:
        proposal["operative_term_reviews"] = [review]
        proposal["input_status"]["operative.liquidation_multiple"] = EXTRACTED
        proposal["required_operator_inputs"] += ["operative_term_reviews[0].decision",
                                                 "operative_term_reviews[0].interpretation",
                                                 "operative_term_reviews[0].conditions_reviewed",
                                                 "operative_term_reviews[0].exceptions_reviewed"]
    elif facts.get("liquidation_multiple") and len(facts["liquidation_multiple"]) == 1:
        fact = facts["liquidation_multiple"][0]
        proposal["reviewed_terms"]["liquidation_multiple"] = fact["id"]
        proposal["dependencies"]["liquidation_multiple"] = list(fact["evidence"])
        proposal["input_status"]["preference.liquidation_multiple"] = EXTRACTED
    else:
        # Never assumed: the waterfall stays unavailable until evidence exists.
        proposal["input_status"]["preference.liquidation_multiple"] = MISSING
        proposal["exceptions"].append({"kind": "required_evidence_missing", "severity": "blocking",
                                       "detail": "no operative or extracted liquidation preference multiple for "
                                                 + scope["security_class"]})
    # Valuation positions come from the same capitalization; the round price
    # implies a post-money figure, which stays a labelled provisional assumption.
    model, holdings = cap["approved_model"], cap["holdings"]
    cls = scope["security_class"]
    row = next((r for r in model["preferred"] if r["id"] == cls), None)
    buyers = sorted(holdings.get(cls, {}))
    if row is None or len(buyers) != 1:
        proposal["status"] = "proposed_issuance_only"
        proposal["reason"] = "reviewed_class_not_held_by_exactly_one_holder_in_capitalization"
        proposal["input_status"]["capitalization"] = MISSING
        proposal["input_status"]["valuation"] = MISSING
        proposal["input_status"]["preference"] = MISSING
        proposal["input_status"]["consideration.cash_component"] = MISSING
        proposal["input_status"]["consideration.noncash_component"] = MISSING
        proposal["input_status"]["consideration.payment"] = MISSING
        proposal["required_operator_inputs"] += ["reviewer", "review_attestation"]
        proposal["limitations"] = [
            "Only the reviewed class-wide price, share quantity and aggregate contractual consideration can be reconciled.",
            "Cash and noncash consideration components are unresolved unless separately evidenced and reviewed.",
            "Payment or receipt is not established by an amount payable or an aggregate purchase price.",
            "No valuation, capitalization, ownership or liquidation waterfall conclusion is produced.",
        ]
        return proposal
    existing = existing_positions_from_capitalization(model, holdings, cls)
    price = Fraction(facts["price"][0]["identity"]["amount"])
    cash = Fraction(facts["cash"][0]["identity"]["amount"])
    existing_fd = sum(Fraction(p["legal_shares"]) * Fraction(p["ratio"]) for p in existing)
    ratio = Fraction(row["original_price"]) / Fraction(row["conversion_price"])
    proposal["valuation_request"] = {
        "currency": "USD", "valuation_basis": "post_money", "valuation": str(cash + price * existing_fd * 1),
        "existing": existing, "pool": "0",
        "purchases": [{"id": "reviewed-purchase", "holder": buyers[0], "security_class": cls,
                       "cash": str(cash), "ratio": str(ratio)}],
        "instruments": [], "pricing_basis": "including_conversions_and_topup",
        "pool_convention": {"kind": "fixed_topup", "amount": "0"}, "fractional_shares": "allow_exact"}
    proposal["input_status"]["valuation.valuation"] = PROVISIONAL
    proposal["input_status"]["valuation.existing"] = DERIVED
    # Preview the transaction-wide reconciliation the analysis will run, with
    # the same code, so amendment and term exceptions are reviewed up front.
    preview = reconcile_operative_terms(packet.term_documents, model, as_of=as_of, known_at=known_at,
                                        reviewed_class=cls, amendment_signals=packet.amendment_signals,
                                        dependency_refs=_dependency_refs(proposal, cap),
                                        holder_names=[h for g in holdings.values() for h in g])
    proposal["consistency_preview"] = {k: preview[k] for k in ("status", "reason", "terms", "conflicts", "unresolved",
                                                              "amendments", "withheld_scope")}
    for item in preview["amendments"]:
        if item["classification"] != "resolved":
            proposal["exceptions"].append({
                "kind": "amendment_" + item["classification"],
                "severity": "blocking" if item["classification"] == "unresolved" else "review",
                "document_id": item["document_id"],
                "detail": item["provision"] + " -> " + (item.get("reason") or item.get("basis") or ""),
                "affects": item.get("affects", [])})
    for item in preview["conflicts"] + preview["unresolved"]:
        proposal["exceptions"].append({"kind": "operative_term_" + item.get("state", "unresolved"),
                                       "severity": "blocking", "detail": item["path"] + ": " +
                                       str(item.get("reason") or (item.get("operative_value"), item.get("model_value")))})
    proposal["required_operator_inputs"] += ["reviewer", "review_attestation", "exit_scenarios",
                                             "approvals", "approval_scope", "policy", "affected_holder",
                                             "model_review"]
    return proposal


def _dependency_refs(proposal, cap):
    from .amendment_disposition import ALL, path_families
    refs = [(ALL, r) for k in ISSUANCE_KEYS for r in proposal["dependencies"][k]]
    refs += [(path_families(i["path"]), r) for i in cap["model_input_evidence"] for r in i["evidence"]]
    return refs
