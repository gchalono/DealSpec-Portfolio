"""Closing-statement and funds-flow cross-check for one reviewed financing scope.

The producer extracts the stated aggregate purchase price from a ``closing``
document. This module reads the rest of that document, using a bounded literal
grammar:

- investor payment lines,
- fees and expenses,
- net proceeds,
- receipt acknowledgements.

It then reconciles them against the issuance evidence and the reviewed
capitalization.

Three kinds of amount are kept apart and never treated as interchangeable:

- ``scheduled``: an amount an agreement or statement says is payable
  ("shall pay", the purchase agreement's aggregate price);
- ``stated_closing``: an amount a closing statement states for the closing;
- ``payment``: a statement that funds were paid or received. It is always a
  document assertion. Bank or escrow confirmation is outside this module, so
  payment is never reported as verified.

An amount payable is never evidence that it was paid. A "Funds Received"
heading over a purchase-price sentence is not a receipt.

Every sentence in an attributed closing document that states a USD amount must
match one grammar. Otherwise it is reported as an unparsed amount statement
and is never used.
"""
import re
from fractions import Fraction

from .scope import evidence

SCOPE_FIELDS = ("company", "financing_event", "security_class", "effective_date", "recorded_date")
_N = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
_NAME = r"[A-Z][A-Za-z0-9&'’.-]*(?: [A-Z][A-Za-z0-9&'’.-]*){0,7}"
_CLASS = r"(?:Common Stock|Series [A-Z][A-Z0-9-]{0,10} (?:Convertible )?Preferred Stock)"
_DATE = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
_SCHEDULED_VERBS = ("shall pay", "will pay", "is to pay")
_PAID_VERBS = ("paid", "has paid", "wired", "has wired")
_INVESTOR = re.compile(
    rf"(?P<holder>{_NAME}) (?P<verb>shall pay|will pay|is to pay|has paid|paid|has wired|wired) "
    rf"USD (?P<amount>{_N}) for (?P<shares>{_N}) shares of (?P<cls>{_CLASS})\.")
_FEE = re.compile(
    rf"(?P<label>Legal fees|Placement fees|Transaction expenses|Escrow deposit|Expense reimbursement) of "
    rf"USD (?P<amount>{_N}) (?:is|are) (?P<treatment>deducted from the aggregate purchase price|"
    rf"paid separately by the Company|payable by the Company)(?:(?: and paid)? to (?P<payee>{_NAME}))?\.")
_NET = re.compile(rf"Net proceeds to the Company (?:are|is) USD (?P<amount>{_N})\.")
_RECEIPT = re.compile(
    rf"The Company acknowledges receipt from (?P<holder>{_NAME}) of USD (?P<amount>{_N}) on (?P<date>{_DATE})\.")
_CLOSING_DATE = re.compile(rf"(?P<label>(?:Initial |Second |Subsequent |Final )?Closing) Date: (?P<date>{_DATE})\.?")
_AMOUNT = re.compile(r"\b(?:USD|US\$|\$)\s*[0-9]")
_TREATMENT = {"deducted from the aggregate purchase price": "deducted",
              "paid separately by the Company": "separately_paid",
              "payable by the Company": "unspecified"}
PAYMENT_LIMITATION = ("A closing statement's receipt or payment wording is a document assertion; bank, escrow or "
                      "wire confirmation was not reviewed. Payment is never inferred from an amount payable.")


_FUNDS_FLOW = (("closing_date", _CLOSING_DATE), ("investor_payment", _INVESTOR), ("fee_or_expense", _FEE),
               ("net_proceeds", _NET), ("receipt", _RECEIPT))


def funds_flow_statement(text):
    """The funds-flow concept of one complete closing-statement sentence, or None.

    Only a sentence that fully matches one bounded grammar is classified. Its
    amounts belong to that concept, not to the class-wide aggregate cash.
    """
    for concept, pattern in _FUNDS_FLOW:
        if pattern.fullmatch(text.strip()):
            return concept
    return None


def funds_flow_spans(section_text):
    """(start, end, concept) for every classified sentence in one section."""
    for match in re.finditer(r"([^\n]+?(?:\.(?=\s|$)|(?=\n|$)))", section_text):
        text = match[1].strip()
        concept = funds_flow_statement(text) if text else None
        if concept:
            start = match.start(1) + len(match[1]) - len(match[1].lstrip())
            yield start, start + len(text), concept


def _q(value):
    return Fraction(value.replace(",", ""))


def _scope_of(fact):
    identity = fact.get("identity") or {}
    return tuple(identity.get(f) for f in SCOPE_FIELDS)


def _sentences(doc):
    # A decimal point never ends a sentence.
    for section in doc["sections"]:
        for match in re.finditer(r"([^\n]+?(?:\.(?=\s|$)|(?=\n|$)))", section["text"]):
            text = match[1].strip()
            if not text:
                continue
            start = match.start(1) + len(match[1]) - len(match[1].lstrip())
            yield section, start, text


def _ev(doc, section, start, match, group=0):
    return evidence(doc, section, start + match.start(group), start + match.end(group))


def attributed_closing_documents(packet, scope):
    """Closing documents whose producer cash fact carries exactly this scope.

    A closing document with no scoped cash fact, or with facts for several
    scopes, is listed separately and never used for this scope.
    """
    target = tuple(scope.get(f) for f in SCOPE_FIELDS)
    by_doc = {}
    for fact in packet.facts:
        identity = fact.get("identity") or {}
        doc = packet.documents.get(identity.get("document_id"))
        if not doc or doc.get("role") != "closing" or fact.get("state") != "source_statement":
            continue
        if identity.get("key") == "cash" and identity.get("status") == "executed":
            by_doc.setdefault(doc["id"], set()).add(_scope_of(fact))
    attributed, other = [], []
    for doc_id, doc in sorted(packet.documents.items()):
        if doc.get("role") != "closing":
            continue
        scopes = by_doc.get(doc_id, set())
        if scopes == {target}:
            attributed.append(doc_id)
        elif target in scopes or not scopes:
            other.append({"document_id": doc_id,
                          "reason": "several_financing_scopes" if scopes else "no_scoped_closing_amount"})
    return attributed, other


def closing_cross_check(packet, scope, *, issuance_cash, issuance_shares, expected_investors=None,
                        issuance_price=None, expected_holdings=None):
    """Reconcile closing-statement content with the issuance and capitalization.

    ``issuance_cash`` and ``issuance_shares`` are the reviewed issuance values.
    ``expected_investors`` is the set of holders of the scope's class in the
    reviewed capitalization; None means it was not available, so attribution
    is not checked and that is reported.

    ``issuance_price`` is the reviewed price per share (default: the reviewed
    cash divided by the reviewed shares). Every investor line must itself be
    priced at it: matching totals do not reconcile offsetting per-investor
    errors (FA-F11). ``expected_holdings`` maps each holder of the class in the
    reviewed capitalization to its legal shares; each investor's closing
    shares must equal it.

    Blocking exceptions mean the closing evidence contradicts the issuance or
    capitalization. The caller withholds what depends on them.
    """
    target = tuple(scope.get(f) for f in SCOPE_FIELDS)
    cls = scope["security_class"]
    attributed, unattributed = attributed_closing_documents(packet, scope)
    exceptions = []
    for item in unattributed:
        exceptions.append({"kind": "closing_document_not_attributed", "severity": "review",
                           "document_id": item["document_id"],
                           "detail": item["reason"].replace("_", " ") + "; not used for " + cls})
    scoped_cash = [f for f in packet.facts if _scope_of(f) == target and f.get("state") == "source_statement"
                   and (f.get("identity") or {}).get("key") == "cash"]
    scheduled, stated = [], []
    for fact in scoped_cash:
        doc = packet.documents[fact["identity"]["document_id"]]
        item = {"document_id": doc["id"], "role": doc["role"], "amount": str(_q(fact["identity"]["amount"])),
                "evidence": fact["evidence"]}
        (stated if doc["role"] == "closing" else scheduled).append(item)
    cash = Fraction(issuance_cash)
    for item in scheduled + stated:
        if Fraction(item["amount"]) != cash:
            exceptions.append({"kind": "conflicting_consideration", "severity": "blocking",
                               "document_id": item["document_id"],
                               "detail": f"{'closing statement' if item['role'] == 'closing' else 'agreement'} "
                                         f"states USD {item['amount']} for {cls}; the reviewed issuance cash is "
                                         f"USD {cash}", "evidence": item["evidence"][0]})
    cash_spans = {(e["document_id"], e["start"], e["end"]) for f in scoped_cash for e in f["evidence"]}
    investors, fees, net, receipts, closings, unparsed = [], [], [], [], [], []
    for doc_id in attributed:
        doc = packet.documents[doc_id]
        for section, start, text in _sentences(doc):
            begin = section["start"] + start
            if any(d == doc_id and begin <= a and b <= begin + len(text) for d, a, b in cash_spans):
                continue  # the producer's scoped aggregate-amount statement
            m = _CLOSING_DATE.fullmatch(text)
            if m:
                closings.append({"document_id": doc_id, "label": m["label"], "date": m["date"],
                                 "evidence": _ev(doc, section, start, m)})
                continue
            m = _INVESTOR.fullmatch(text)
            if m:
                basis = "scheduled" if m["verb"] in _SCHEDULED_VERBS else "payment_asserted"
                investors.append({"document_id": doc_id, "holder": m["holder"], "amount": str(_q(m["amount"])),
                                  "shares": str(_q(m["shares"])), "security_class": m["cls"], "basis": basis,
                                  "evidence": _ev(doc, section, start, m)})
                continue
            m = _FEE.fullmatch(text)
            if m:
                fees.append({"document_id": doc_id, "label": m["label"], "amount": str(_q(m["amount"])),
                             "treatment": _TREATMENT[m["treatment"]], "payee": m["payee"],
                             "evidence": _ev(doc, section, start, m)})
                continue
            m = _NET.fullmatch(text)
            if m:
                net.append({"document_id": doc_id, "amount": str(_q(m["amount"])),
                            "evidence": _ev(doc, section, start, m)})
                continue
            m = _RECEIPT.fullmatch(text)
            if m:
                receipts.append({"document_id": doc_id, "holder": m["holder"], "amount": str(_q(m["amount"])),
                                 "date": m["date"], "evidence": _ev(doc, section, start, m)})
                continue
            if _AMOUNT.search(text):
                unparsed.append({"document_id": doc_id, "statement": text[:300],
                                 "evidence": evidence(doc, section, start, start + min(len(text), 1600))})
    for item in unparsed:
        exceptions.append({"kind": "unparsed_closing_amount", "severity": "blocking", "document_id": item["document_id"],
                           "detail": "amount statement outside the supported closing grammar; not used: "
                                     + item["statement"], "evidence": item["evidence"]})

    # Multiple closings: never summed or chosen between automatically.
    distinct = {(c["label"], c["date"]) for c in closings}
    if len(attributed) > 1 or len(distinct) > 1:
        exceptions.append({"kind": "multiple_closings_require_review", "severity": "blocking",
                           "detail": f"{len(attributed)} closing document(s) and {len(distinct)} closing date(s) for "
                                     f"{cls}; closing amounts are not combined or selected automatically",
                           "documents": attributed, "closings": sorted(distinct)})

    # Investor attribution and amounts.
    investor_state = "not_evidenced"
    if investors:
        wrong_class = [i for i in investors if i["security_class"] != cls]
        for item in wrong_class:
            exceptions.append({"kind": "investor_attribution_conflict", "severity": "blocking",
                               "document_id": item["document_id"],
                               "detail": f"{item['holder']} line names {item['security_class']} in a closing "
                                         f"statement attributed to {cls}", "evidence": item["evidence"]})
        if expected_investors is None:
            exceptions.append({"kind": "investor_attribution_not_checked", "severity": "review",
                               "detail": "no reviewed capitalization holders for " + cls})
        else:
            for item in investors:
                if item["holder"] not in expected_investors:
                    exceptions.append({"kind": "investor_attribution_conflict", "severity": "blocking",
                                       "document_id": item["document_id"],
                                       "detail": f"closing statement attributes USD {item['amount']} to "
                                                 f"{item['holder']}, who is not a holder of {cls} in the reviewed "
                                                 f"capitalization ({', '.join(sorted(expected_investors)) or 'none'})",
                                       "evidence": item["evidence"]})
        price = (Fraction(issuance_price) if issuance_price is not None
                 else cash / Fraction(issuance_shares) if Fraction(issuance_shares) else None)
        for item in investors:
            amount, count = Fraction(item["amount"]), Fraction(item["shares"])
            if price is not None and amount != price * count:
                exceptions.append({"kind": "investor_price_does_not_reconcile", "severity": "blocking",
                                   "document_id": item["document_id"],
                                   "detail": f"{item['holder']} line is USD {amount} for {count} shares "
                                             f"(USD {amount / count if count else 'undefined'} per share); the reviewed "
                                             f"price is USD {price} per share", "evidence": item["evidence"]})
        if expected_holdings is not None:
            by_holder = {}
            for item in investors:
                by_holder[item["holder"]] = by_holder.get(item["holder"], 0) + Fraction(item["shares"])
            for holder in sorted(set(by_holder) | set(expected_holdings)):
                want = Fraction(expected_holdings[holder]) if holder in expected_holdings else Fraction(0)
                if by_holder.get(holder, Fraction(0)) != want:
                    exceptions.append({"kind": "investor_shares_differ_from_capitalization", "severity": "blocking",
                                       "detail": f"closing lines give {holder} {by_holder.get(holder, 0)} shares of {cls}; "
                                                 f"the reviewed capitalization records {want}"})
        total = sum(Fraction(i["amount"]) for i in investors)
        shares = sum(Fraction(i["shares"]) for i in investors)
        if total != cash or shares != Fraction(issuance_shares):
            exceptions.append({"kind": "investor_payments_do_not_reconcile", "severity": "blocking",
                               "detail": f"investor lines total USD {total} for {shares} shares; reviewed issuance "
                                         f"is USD {cash} for {issuance_shares} shares"})
        investor_state = ("conflict" if any(e["kind"] in ("investor_attribution_conflict",
                                                          "investor_payments_do_not_reconcile",
                                                          "investor_price_does_not_reconcile",
                                                          "investor_shares_differ_from_capitalization")
                                            for e in exceptions) else "reconciled")

    # Fees, expenses and net proceeds. Net is reconciled only when every fee's
    # treatment is stated; an unspecified fee is an ambiguous allocation.
    funds_flow = {"state": "not_stated"}
    if fees or net:
        unspecified = [f for f in fees if f["treatment"] == "unspecified"]
        for item in unspecified:
            exceptions.append({"kind": "ambiguous_fee_allocation", "severity": "review",
                               "document_id": item["document_id"],
                               "detail": f"{item['label']} USD {item['amount']} is payable but the statement does "
                                         "not say whether it is deducted from the purchase price; net proceeds not "
                                         "reconciled", "evidence": item["evidence"]})
        deducted = sum((Fraction(f["amount"]) for f in fees if f["treatment"] == "deducted"), Fraction(0))
        if len(net) > 1:
            funds_flow = {"state": "conflict", "reason": "several net proceeds statements"}
        elif unspecified or not net:
            funds_flow = {"state": "ambiguous" if unspecified else "net_not_stated", "deducted_fees": str(deducted)}
        else:
            stated_net = Fraction(net[0]["amount"])
            calculated = cash - deducted
            funds_flow = {"state": "reconciled" if stated_net == calculated else "discrepancy",
                          "gross": str(cash), "deducted_fees": str(deducted),
                          "calculated_net": str(calculated), "stated_net": str(stated_net)}
            if stated_net != calculated:
                exceptions.append({"kind": "net_proceeds_discrepancy", "severity": "review",
                                   "detail": f"stated net USD {stated_net}; gross USD {cash} less deducted fees "
                                             f"USD {deducted} is USD {calculated}",
                                   "evidence": net[0]["evidence"]})

    # Payment: only explicit payment or receipt wording, always a document
    # assertion. Scheduled lines and headings are not payment evidence.
    asserted = [{"holder": i["holder"], "amount": i["amount"], "evidence": i["evidence"]}
                for i in investors if i["basis"] == "payment_asserted"]
    asserted += [{"holder": r["holder"], "amount": r["amount"], "evidence": r["evidence"]} for r in receipts]
    if not asserted:
        payment = "not_evidenced"
    else:
        per_holder = {}
        for item in asserted:
            per_holder.setdefault(item["holder"], set()).add(Fraction(item["amount"]))
        consistent = all(len(v) == 1 for v in per_holder.values())
        total = sum(next(iter(v)) for v in per_holder.values()) if consistent else None
        payment = "asserted_by_closing_statement" if consistent and total == cash else "asserted_amount_differs"
        if expected_investors is not None and any(h not in expected_investors for h in per_holder):
            payment = "asserted_amount_differs"
        if payment == "asserted_amount_differs":
            exceptions.append({"kind": "payment_assertion_differs", "severity": "review",
                               "detail": "payment or receipt statements do not match the reviewed issuance cash "
                                         f"USD {cash} per holder; payment not established"})
    blocking = [e for e in exceptions if e["severity"] == "blocking"]
    if not attributed and not scheduled and not stated:
        status = "not_evidenced"
    else:
        status = "conflict" if blocking else ("ambiguous" if exceptions else "consistent")
    return {"schema": "dealspec-closing-cross-check-0.1", "status": status, "scope": dict(scope),
            "closing_documents": attributed, "scheduled_consideration": scheduled,
            "stated_closing_amounts": stated, "closings": closings,
            "investor_payments": investors, "investor_state": investor_state,
            "fees_and_expenses": fees, "net_proceeds": net, "funds_flow": funds_flow,
            "receipts": receipts, "payment_status": payment, "payment_verified": False,
            "unparsed_amount_statements": unparsed, "exceptions": exceptions,
            "limitations": PAYMENT_LIMITATION}
