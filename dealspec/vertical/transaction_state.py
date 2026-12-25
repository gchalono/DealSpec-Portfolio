"""Transaction-wide operative-term consistency for uploaded financing analyses.

Individual citations can each be valid while the transaction as a whole is
inconsistent. Before any valuation or waterfall figure is presented, this
module resolves every defined term that feeds the capitalization model through
the operative-term resolver, compares the operative value with the value the
model uses, and accounts for every amendment signal in the packet.

Outcomes per class term:
- ``validated_textual``: the operative value must equal the model value.
- abstained with evidence (conflict, supersession, unsupported amendment):
  the term is unresolved, so dependent conclusions are refused.
- abstained with no evidence (term not defined in the packet): the model value
  stays bound to its capitalization citation.

Every detected amendment provision is then classified by
``amendment_disposition.classify_amendments`` as resolved, irrelevant (on
affirmative, target-based evidence; never on the absence of vocabulary) or
unresolved. Unresolved provisions withhold the conclusions they can affect.
"""
from fractions import Fraction
import re

from .amendment_disposition import classify_amendments, path_families, withheld_scope
from .operative_terms import resolve

# Model field -> defined terms that state it, in the order consulted.
CLASS_TERMS = {
    "original_price": ("Original Issue Price", "Original Purchase Price"),
    "conversion_price": ("Conversion Price",),
    "preference_multiple": ("Liquidation Preference Multiple", "Liquidation Multiple", "Preference Multiple"),
}
def _amount(value):
    match = re.fullmatch(r"(?:USD\s*)?\$?\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*(?:per share|x|times)?",
                         str(value).strip(), re.I)
    if not match:
        raise ValueError("unsupported operative amount")
    return Fraction(match.group(1).replace(",", ""))


CLASS_NAME = re.compile(r"\b(?:Series [A-Z][A-Z0-9-]*(?: Convertible)? Preferred(?: Stock)?|Common Stock)\b", re.I)


def _only_other_classes(res, cls):
    """True when every cited provision names a class, and none of them is ``cls``."""
    quotes = [r.get("quote", "") for r in res.get("evidence", [])]
    if not quotes or res.get("reason") not in ("definition_missing", "definition_scope_unresolved"):
        return False
    target = cls.casefold().removesuffix(" stock")
    for quote in quotes:
        named = [m.casefold().removesuffix(" stock") for m in CLASS_NAME.findall(quote)]
        if not named or target in named:
            return False
    return True


def reconcile_operative_terms(documents, model, *, as_of, known_at, reviewed_class=None,
                              reviewed_multiple=None, reviewed_class_terms=None,
                              amendment_signals=(), dependency_refs=(), holder_names=()):
    """Return the operative-term consistency record for a waterfall model.

    ``documents`` is the canonical real-packet document list. The reviewed
    class's preference multiple is the term under review: its operative value
    must equal ``reviewed_multiple`` rather than the base model value.
    """
    terms, conflicts, unresolved = [], [], []
    reviewed_class_terms = reviewed_class_terms if isinstance(reviewed_class_terms, dict) else {}
    for row in model.get("preferred", []):
        cls = row["id"]
        class_reviews = reviewed_class_terms.get(cls.casefold(), {})
        for field, names in CLASS_TERMS.items():
            reviewed = class_reviews.get(field) if isinstance(class_reviews, dict) else None
            if reviewed is not None and (not isinstance(reviewed, dict) or
                    reviewed.get("status") != "review_bound_term" or
                    reviewed.get("review_status") != "reviewed_operative" or
                    (reviewed.get("scope") or {}).get("security_class", "").casefold() != cls.casefold()):
                unresolved.append({"path": f"preferred.{cls}.{field}", "term": names[0],
                                   "reason": "class_scoped_operative_review_unresolved",
                                   "evidence": (reviewed or {}).get("provenance", []) if isinstance(reviewed, dict) else []})
                terms.append({"class": cls, "field": field, "term": names[0], "state": "unresolved",
                              "reason": "class_scoped_operative_review_unresolved"})
                continue
            result = None
            for name in names:
                candidate = resolve(documents, name, as_of=as_of, scope={"security_class": cls},
                                    known_at=known_at)
                if _only_other_classes(candidate, cls):
                    continue
                if candidate["status"] == "validated_textual" or candidate.get("evidence"):
                    result = (name, candidate)
                    break
            if result is None:
                terms.append({"class": cls, "field": field, "state": "not_defined_in_packet"})
                continue
            name, res = result
            path = f"preferred.{cls}.{field}"
            if res["status"] != "validated_textual":
                unresolved.append({"path": path, "term": name, "reason": res.get("reason"),
                                   "evidence": res.get("evidence", [])})
                terms.append({"class": cls, "field": field, "term": name, "state": "unresolved",
                              "reason": res.get("reason")})
                continue
            scoped = (res.get("resolved_scope") or {}).get("security_class")
            if scoped and scoped.casefold() != cls.casefold():
                unresolved.append({"path": path, "term": name, "reason": "resolved_scope_class_mismatch",
                                   "evidence": res.get("evidence", [])})
                continue
            try:
                operative = _amount(res["value"])
                if reviewed is not None and Fraction(str(reviewed.get("amount"))) != _amount(res["value"]):
                    raise ValueError("reviewed operative term differs from current resolver result")
                expected = Fraction(str(row[field]))
            except (ValueError, KeyError, ArithmeticError):
                unresolved.append({"path": path, "term": name, "reason": "unsupported_operative_amount",
                                   "evidence": res.get("evidence", [])})
                continue
            record = {"class": cls, "field": field, "term": name, "operative_value": res["value"],
                      "model_value": str(expected), "evidence": res.get("evidence", []),
                      "priority_basis": res.get("priority_basis"),
                      **({"priority_assumption": res["priority_assumption"],
                          "alternative_interpretations": res["alternative_interpretations"]}
                         if res.get("alternative_interpretations") else {})}
            if operative != expected:
                record["state"] = "conflicts_with_model"
                conflicts.append({"path": path, **record})
            else:
                record["state"] = "operative_matches_model"
            terms.append(record)
    resolved_refs = [r for t in terms if t.get("state") == "operative_matches_model" for r in t["evidence"]]
    unresolved_refs = [(path_families(item["path"]), r) for item in unresolved + conflicts
                       for r in item.get("evidence", [])]
    amendments = classify_amendments(documents, amendment_signals, dependency_refs=dependency_refs,
                                     resolved_refs=resolved_refs, unresolved_refs=unresolved_refs,
                                     class_names=[r["id"] for r in model.get("preferred", [])],
                                     holder_names=holder_names)
    unaccounted = [a for a in amendments if a["classification"] == "unresolved"]
    status = "consistent" if not (conflicts or unresolved or unaccounted) else "inconsistent"
    reason = (None if status == "consistent" else
              "operative_term_conflicts_with_capitalization_model" if conflicts else
              "operative_term_unresolved_for_waterfall_input" if unresolved else
              "operative_amendment_effect_unaccounted")
    return {"status": status, "reason": reason, "terms": terms, "conflicts": conflicts,
            "unresolved": unresolved, "unaccounted_amendments": unaccounted,
            "amendments": amendments, "withheld_scope": sorted(withheld_scope(amendments)),
            "as_of": as_of, "known_at": known_at}
