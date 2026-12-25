"""Capitalization model from reviewed table positions plus operative class terms.

Positions (holder, class, shares) come from operator-reviewed table cells; see
``reviewed_positions``. Class terms come from the operative documents:

- original issue price, conversion price and preference multiple: the
  operative-term resolver (``validated_textual`` only);
- seniority: the resolver's numeric "Seniority Rank" definition;
- participation and conversion option: one bounded charter sentence per
  class. The resolver does not support text values, so these are matched by
  exact sentence grammar, never inferred.

Holder balances are common equivalents: shares x original issue price /
conversion price. A term the table also states must equal the operative
value; otherwise the capitalization is a contradiction and is not built.
Nothing missing is defaulted.
"""
import re
from fractions import Fraction

from .operative_terms import resolve
from .scope import evidence
from .transaction_state import _amount

LABEL = "positions reviewed from a review-only table (operator-attested); class terms from operative documents"
RESOLVED_TERMS = {
    "original_price": ("Original Issue Price", "Original Purchase Price"),
    "conversion_price": ("Conversion Price",),
    "preference_multiple": ("Liquidation Preference Multiple", "Liquidation Multiple", "Preference Multiple"),
    "seniority": ("Seniority Rank",),
}
TABLE_TERM = {"original_issue_price": "original_price", "conversion_price": "conversion_price",
              "liquidation_multiple": "preference_multiple", "seniority": "seniority",
              "participation": "participation", "election": "election"}
_PARTICIPATION = {"nonparticipating": "none", "non-participating": "none", "participating without a cap": "uncapped"}
TERM_ROLES = ("charter",)


def _class_id(cls):
    return cls if cls.casefold().endswith(" stock") else cls + " Stock"


def _sentence_terms(documents, cls):
    """Participation and conversion option for ``cls`` from bounded charter sentences."""
    found = {"participation": [], "election": []}
    name = re.escape(cls)
    participation = re.compile(rf"{name} shares are (?P<v>nonparticipating|non-participating|participating without a cap)\.")
    election = re.compile(rf"{name} shares are convertible into Common Stock at the option of the holder\.")
    for doc in documents:
        if doc.get("role") not in TERM_ROLES or doc.get("projection_state") != "available":
            continue
        for sec in doc["sections"]:
            for m in re.finditer(r"([^\n]+?(?:\.(?=\s|$)|(?=\n|$)))", sec["text"]):
                text = m[1].strip()
                start = m.start(1) + len(m[1]) - len(m[1].lstrip())
                hit = participation.fullmatch(text)
                if hit:
                    found["participation"].append((_PARTICIPATION[hit["v"]], evidence(doc, sec, start, start + len(text))))
                elif election.fullmatch(text):
                    found["election"].append(("optional", evidence(doc, sec, start, start + len(text))))
    return found


def class_terms(documents, cls, *, as_of, known_at):
    """``({field: (value, [refs])}, [problems])`` for one preferred class."""
    terms, problems = {}, []
    for field, names in RESOLVED_TERMS.items():
        result = None
        for term in names:
            candidate = resolve(documents, term, as_of=as_of, scope={"security_class": cls}, known_at=known_at)
            if candidate["status"] == "validated_textual" or candidate.get("evidence"):
                result = candidate
                break
        if result is None:
            problems.append({"path": f"preferred.{cls}.{field}", "reason": "class_term_not_defined_in_operative_documents"})
            continue
        if result["status"] != "validated_textual":
            problems.append({"path": f"preferred.{cls}.{field}", "reason": "class_term_" + str(result.get("reason"))})
            continue
        scoped = (result.get("resolved_scope") or {}).get("security_class")
        if not scoped or scoped.casefold() != cls.casefold():
            problems.append({"path": f"preferred.{cls}.{field}", "reason": "resolved_scope_class_mismatch"})
            continue
        try:
            value = _amount(result["value"])
        except ValueError:
            problems.append({"path": f"preferred.{cls}.{field}", "reason": "unsupported_operative_amount"})
            continue
        if field == "seniority":
            if value.denominator != 1:
                problems.append({"path": f"preferred.{cls}.{field}", "reason": "unsupported_seniority_rank"})
                continue
            value = int(value)
        else:
            value = str(value)
        terms[field] = (value, list(result.get("evidence") or []))
    for field, hits in _sentence_terms(documents, cls).items():
        values = {v for v, _ in hits}
        if len(values) != 1:
            problems.append({"path": f"preferred.{cls}.{field}",
                             "reason": "class_term_conflicting_statements" if values else "class_term_not_stated"})
            continue
        terms[field] = (values.pop(), [ref for _, ref in hits])
    return terms, problems


def build_reviewed_capitalization(documents, validated, *, as_of, known_at):
    """The waterfall model, holdings and per-input evidence, or an unresolved result.

    ``documents`` are the operative documents (available projections). Cell
    evidence references the table document's review projection.
    """
    if validated.get("status") != "reviewed":
        return {"status": "unresolved", "reason": "reviewed_positions_required",
                "detail": validated.get("reason")}
    common, preferred, holdings, inputs, problems = {}, {}, {}, [], []
    by_class = {}
    for row in validated["rows"]:
        by_class.setdefault(row["security_class"], []).append(row)
    for cls, rows in sorted(by_class.items()):
        cells = lambda r: r["evidence"]["shares"]["value"] + r["evidence"]["shares"]["header"] + \
            r["evidence"]["shares"]["holder"] + r["evidence"]["shares"]["security_class"]
        total = sum(Fraction(r["values"]["shares"]) for r in rows)
        if cls.casefold() in ("common", "common stock"):
            common["Common"] = str(total)
            inputs.append({"path": "common.Common.shares", "evidence": [e for r in rows for e in cells(r)]})
            for r in rows:
                holdings.setdefault("Common", {})[r["holder"]] = r["values"]["shares"]
                inputs.append({"path": f"holdings.Common.{r['holder']}.common_equivalents", "evidence": cells(r)})
            continue
        cid = _class_id(cls)
        terms, issues = class_terms(documents, cid, as_of=as_of, known_at=known_at)
        problems += issues
        for r in rows:
            for field, table_field in TABLE_TERM.items():
                if field in r["values"] and table_field in terms and str(r["values"][field]) != str(terms[table_field][0]):
                    problems.append({"path": f"preferred.{cid}.{table_field}", "reason": "table_term_conflicts_with_operative_term",
                                     "table_value": r["values"][field], "operative_value": terms[table_field][0]})
        if issues:
            continue
        item = {"id": cid, "shares": str(total), **{f: v for f, (v, _) in terms.items()}}
        preferred[cid] = item
        inputs.append({"path": f"preferred.{cid}.shares", "evidence": [e for r in rows for e in cells(r)]})
        for f, (_, refs) in terms.items():
            inputs.append({"path": f"preferred.{cid}.{f}", "evidence": refs})
        ratio = Fraction(item["original_price"]) / Fraction(item["conversion_price"])
        for r in rows:
            holdings.setdefault(cid, {})[r["holder"]] = str(Fraction(r["values"]["shares"]) * ratio)
            inputs.append({"path": f"holdings.{cid}.{r['holder']}.common_equivalents",
                           "evidence": cells(r) + terms["original_price"][1] + terms["conversion_price"][1]})
    if problems:
        return {"status": "unresolved", "reason": "reviewed_capitalization_terms_unresolved", "problems": problems}
    model = {"kind": "waterfall", "common": common, "preferred": sorted(preferred.values(), key=lambda r: r["id"])}
    return {"status": "proposed", "source": "reviewed_table_positions", "label": LABEL,
            "review_document_id": validated["document_id"], "approved_model": model, "holdings": holdings,
            "model_input_evidence": inputs}


def bind_reviewed_capitalization(packet, model, holdings, inputs, *, as_of, known_at, scope=None):
    """Bind submitted model inputs to the packet's reviewed capitalization.

    The capitalization is rebuilt from the packet's validated review record
    and its operative documents. The submitted model, holdings and per-input
    citations must equal the rebuilt ones exactly. Cell citations get
    review-projection provenance (reviewed, operator-attested); class-term
    citations get ordinary verified provenance.
    """
    import json
    reviewed = packet.reviewed_positions
    if len(reviewed) != 1:
        return {"status": "unresolved", "reason": "one_reviewed_capitalization_document_required"}
    review_doc, validated = next(iter(reviewed.items()))
    # AI-06: the review time must be a real, zone-qualified, non-future
    # timestamp. A review performed after the knowledge time is a retrospective
    # attestation about sources recorded by then: it is permitted (historical
    # analysis is reviewed today) but disclosed, never presented as having
    # been known at ``known_at``.
    from .reviewed_positions import review_timestamp
    when = review_timestamp(validated.get("reviewed_at", ""))
    import datetime as _dt
    if when is None or when > _dt.datetime.now(_dt.timezone.utc):
        return {"status": "unresolved", "reason": "capitalization_review_time_invalid_or_future"}
    review_timing = ("retrospective_review_after_known_at" if when.date().isoformat() > str(known_at)
                     else "reviewed_by_known_at")
    built = build_reviewed_capitalization(packet.term_documents, validated, as_of=as_of, known_at=known_at)
    if built["status"] != "proposed":
        return {"status": "unresolved", "reason": built["reason"], "problems": built.get("problems", [])}
    if model != built["approved_model"] or holdings != built["holdings"]:
        return {"status": "unresolved", "reason": "model_not_equal_to_reviewed_capitalization"}
    key = lambda items: sorted((i["path"], json.dumps(i["evidence"], sort_keys=True)) for i in items)
    if not isinstance(inputs, list) or not all(isinstance(i, dict) and set(i) == {"path", "evidence"} for i in inputs) \
            or key(inputs) != key(built["model_input_evidence"]):
        return {"status": "unresolved", "reason": "model_input_evidence_not_reviewed_capitalization"}
    if scope is not None:
        # Any other in-scope capitalization statement must describe a modeled
        # class; a stated security outside the reviewed table makes it incomplete.
        from .capitalization_evidence import _rows, omitted_classes
        docs = packet.documents
        rows = [row for doc_id in sorted(docs) if doc_id != review_doc for row in _rows(docs[doc_id], scope)]
        omitted = omitted_classes(rows, model)
        if omitted:
            return {"status": "unresolved", "reason": "capitalization_class_omitted_from_model", "conflicts": omitted}
    provenance = {}
    for item in built["model_input_evidence"]:
        cells = [r for r in item["evidence"] if r["document_id"] == review_doc]
        terms = [r for r in item["evidence"] if r["document_id"] != review_doc]
        provenance[item["path"]] = packet.review_provenance(cells) + packet.provenance(terms)
    return {"status": "bound", "capitalization_source": "reviewed_table_positions", "label": LABEL,
            "review": {k: validated[k] for k in ("document_id", "raw_sha256", "projection_sha256", "reviewer",
                                                  "reviewed_at", "company")},
            "review_timing": review_timing,
            "model_input_evidence": provenance, "supporting_statements": {}}
