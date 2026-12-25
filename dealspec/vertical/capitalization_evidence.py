"""Bind uploaded financial assumptions to bounded capitalization schedule rows."""

import re

from .runtime.financing import n
from .scope import evidence
from .semantic import verify_reference

_NUMBER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
# Each sentence is one complete position. Never combine a price, a class name
# and a holder taken from separate statements.
_ROW = re.compile(
    rf"(?P<holder>[A-Za-z0-9][A-Za-z0-9 &'’()-]{{0,99}}?) (?:holds?|owns?) "
    rf"(?P<shares>{_NUMBER}) (?P<group>Common|Series [A-Z][A-Z0-9-]{{0,10}} "
    rf"(?:Convertible )?Preferred(?: Stock)?) shares"
    rf"(?:, original (?:issue )?price USD (?P<original_price>{_NUMBER})"
    rf", conversion price USD (?P<conversion_price>{_NUMBER})"
    rf", preference (?P<preference_multiple>{_NUMBER}) *(?:times|x)"
    rf"(?:, accrued preference USD (?P<accrued_preference>{_NUMBER}))?"
    rf", seniority rank (?P<seniority>[0-9]+)"
    rf", (?P<participation>non[- ]?participating|uncapped participation|"
    rf"participating(?: without a cap| capped at (?P<participation_cap_multiple>{_NUMBER}) *(?:times|x))?)"
    rf", (?P<election>optional conversion|elects to convert|elects to stay preferred))?\.?",
    re.I,
)
_UNSAFE = re.compile(
    r"\b(?:draft|proposed|historical|superseded|deleted|terminated|replaced|"
    r"prior capitalization|no longer in effect|subject to|conditional|hypothetical)\b", re.I)
_FIELDS = ("shares", "original_price", "conversion_price", "preference_multiple",
           "seniority", "participation", "election")
_OPTIONAL = ("accrued_preference", "participation_cap_multiple")


def _matches_scope(text, scope):
    if _UNSAFE.search(text):
        return False
    for key, label in (("company", r"(?:Company|Issuer)\s*:|Capitalization table for"),
                       ("financing_event", r"Financing (?:Round|Event)\s*:")):
        for match in re.finditer(rf"\b(?:{label})\s*([^.;\n]+)", text, re.I):
            if match[1].strip().casefold() != scope[key].casefold():
                return False
    # A schedule must identify the issuer it describes. Holder rows alone never
    # establish whose capitalization they are.
    return bool(re.search(rf"(?<![A-Za-z0-9]){re.escape(scope["company"])}(?![A-Za-z0-9])", text, re.I))


def _signature(row):
    return tuple(None if row[k] is None else _value(row, k) for k in (*_FIELDS, *_OPTIONAL)
                 if k != "participation_cap_multiple" or row[k] is not None)


def _conflicting_statements(docs, cited_ids, scope, model, cited_rows):
    """Rows in any other in-scope upload that disagree with the cited positions.

    A position (class, holder) stated elsewhere must be stated identically. A
    position for a modeled class that the cited schedule does not contain is
    also a conflict, because the cited capitalization is then incomplete.
    """
    names = {"common"} if model["common"] else set()
    names |= {item["id"].removesuffix(" Stock").casefold() for item in model["preferred"]}
    cited = {}
    for row, _ in cited_rows:
        cited.setdefault((row["group"].casefold().removesuffix(" stock"), row["holder"]), set()).add(_signature(row))
    conflicts = []
    for doc_id in sorted(set(docs) - set(cited_ids)):
        for row, statement in _rows(docs[doc_id], scope):
            key = (row["group"].casefold().removesuffix(" stock"), row["holder"])
            if key[0] not in names:
                # A security stated by an in-scope capitalization source but
                # absent from the model makes the model incomplete; it can
                # never be skipped (it may be senior or dilutive).
                conflicts.append({"document_id": doc_id, "statement": statement["quote"][:300],
                                  "class": row["group"], "holder": row["holder"],
                                  "reason": "capitalization_class_omitted_from_model"})
                continue
            if cited.get(key) != {_signature(row)}:
                conflicts.append({"document_id": doc_id, "statement": statement["quote"][:300],
                                  "class": row["group"], "holder": row["holder"]})
    return conflicts


def model_class_names(model):
    names = {"common"} if model.get("common") else set()
    return names | {item["id"].removesuffix(" Stock").casefold() for item in model.get("preferred", [])}


def omitted_classes(rows, model):
    """In-scope capitalization rows whose class the model does not contain."""
    names = model_class_names(model)
    return [{"document_id": statement["document_id"], "statement": statement["quote"][:300],
             "class": row["group"], "holder": row["holder"], "reason": "capitalization_class_omitted_from_model"}
            for row, statement in rows if row["group"].casefold().removesuffix(" stock") not in names]


def _rows(doc, scope):
    if not _matches_scope(doc["text"], scope):
        return
    for section in doc["sections"]:
        # A decimal point never ends a sentence.
        for statement in re.finditer(r"([^\n]+?(?:\.(?=\s|$)|(?=\n|$)))", section["text"]):
            text = statement[1].strip()
            if len(text) > 1600:
                continue
            match = _ROW.fullmatch(text)
            if match:
                start = statement.start(1) + len(statement[1]) - len(statement[1].lstrip())
                yield match, evidence(doc, section, start, start + len(text))


def _value(row, field):
    token = row[field]
    if field == "participation":
        if row["participation_cap_multiple"]:
            return "capped"
        return "none" if token.lower().startswith("non") else "uncapped"
    if field == "election":
        return {"optional conversion": "optional", "elects to convert": "convert",
                "elects to stay preferred": "stay"}[token.casefold()]
    return n(token.replace(",", ""), field)


def _covers(ref, statement, row, field):
    return (ref["document_id"] == statement["document_id"]
            and ref["section_id"] == statement["section_id"]
            and ref["start"] <= statement["start"] + row.start(field)
            and ref["end"] >= statement["start"] + row.end(field))


def _supports(ref, statement, row, field, reviewed):
    if _covers(ref, statement, row, field):
        return True
    # Some short rights citations end at the participation clause. Count an
    # adjacent explicit election only when the operator also reviewed the full
    # statement. Preserve that statement alongside the exact submitted excerpt.
    return (field == "election" and _covers(ref, statement, row, "participation")
            and any(_covers(r, statement, row, 0) for r in reviewed))


def bind_capitalization(packet, model, holdings, inputs, term, reviewed=()):
    """Verify exact source references, typed values and position identities."""
    if not isinstance(inputs, list) or not isinstance(holdings, dict):
        return {"status": "unresolved", "reason": "independently_evidenced_model_inputs_required"}
    if set(model) != {"kind", "common", "preferred"} or model["kind"] != "waterfall":
        return {"status": "unresolved", "reason": "explicit_waterfall_capitalization_required"}
    docs = packet.documents
    scope = term["scope"]
    # Use opaque path keys. Never infer class or holder by splitting a name
    # containing punctuation into path segments.
    expected = {}
    classes = {item["id"]: item for item in model["preferred"]}
    if len(classes) != len(model["preferred"]) or len(model["common"]) > 1:
        return {"status": "unresolved", "reason": "ambiguous_capitalization_groups"}
    for group, shares in model["common"].items():
        expected[f"common.{group}.shares"] = (group, None, "shares", n(shares, "common"))
    for group, item in classes.items():
        for field in (*_FIELDS, *_OPTIONAL):
            if field in _OPTIONAL and field not in item:
                continue
            value = item[field] if field in ("participation", "election") else n(item[field], field)
            expected[f"preferred.{group}.{field}"] = (group, None, field, value)
    for group, owners in holdings.items():
        if not isinstance(owners, dict) or not owners:
            return {"status": "unresolved", "reason": "holder_capitalization_missing"}
        for owner, balance in owners.items():
            path = f"holdings.{group}.{owner}.common_equivalents"
            if path in expected:
                return {"status": "unresolved", "reason": "ambiguous_holder_path"}
            expected[path] = (group, owner, "shares", n(balance, path))

    citations = {}
    for item in inputs:
        if (not isinstance(item, dict) or set(item) != {"path", "evidence"}
                or not isinstance(item["path"], str)):
            return {"status": "unresolved", "reason": "invalid_model_input_evidence"}
        path = item["path"]
        if path in citations:
            return {"status": "unresolved", "reason": "duplicate_model_input_evidence"}
        refs = item["evidence"] if isinstance(item["evidence"], list) else [item["evidence"]]
        if not refs:
            return {"status": "unresolved", "reason": "model_input_citation_required"}
        citations[path] = [verify_reference(docs, ref) for ref in refs]
    if citations.keys() != expected.keys():
        return {"status": "unresolved", "reason": "model_input_evidence_incomplete_or_unexpected"}
    source_ids = {r["document_id"] for refs in citations.values() for r in refs}
    provisions = term.get("operative_provision", {}).get("evidence") or [term["provenance"][0]["reference"]]
    if source_ids.intersection(r["document_id"] for r in provisions):
        return {"status": "unresolved", "reason": "independent_capitalization_evidence_required"}
    reviewed = [verify_reference(docs, ref) for ref in reviewed]
    rows = [row for doc_id in sorted(source_ids) for row in _rows(docs[doc_id], scope)]
    contexts = {}
    failures = []
    for path, (group, owner, field, expected_value) in expected.items():
        refs = citations[path]
        common = group in model["common"]
        name = "common" if common else group.removesuffix(" Stock").casefold()
        supporting = []
        matched = set()
        quantities = {}
        for row, statement in rows:
            if row["group"].casefold().removesuffix(" stock") != name:
                continue
            if owner is not None and owner != row["holder"]:
                continue
            if ((row["original_price"] is None) != common or row[field] is None
                    or row["holder"] not in holdings[group]
                    or (not common and any((row[k] is not None) != (k in classes[group]) for k in _OPTIONAL))):
                failures.append(path)
                break
            hits = {i for i, ref in enumerate(refs) if _supports(ref, statement, row, field, reviewed)}
            value = _value(row, field)
            if field == "shares":
                if row["holder"] in quantities or not hits:
                    failures.append(path)
                    break
                if owner is not None and not common:
                    value *= _value(row, "original_price") / _value(row, "conversion_price")
                quantities[row["holder"]] = value
            elif value != expected_value:
                failures.append(path)
                break
            if hits:
                matched.update(hits)
                supporting.append(statement)
        if len(matched) != len(refs) or (field == "shares" and sum(quantities.values()) != expected_value):
            failures.append(path)
        contexts[path] = supporting
    if failures:
        return {"status": "unresolved", "reason": "model_input_value_not_bound_to_citation",
                "unbound_paths": sorted(set(failures))}
    omitted = omitted_classes(rows, model)
    if omitted:
        return {"status": "unresolved", "reason": "capitalization_class_omitted_from_model",
                "conflicts": omitted}
    conflicts = _conflicting_statements(docs, source_ids, scope, model, rows)
    if conflicts:
        return {"status": "unresolved", "reason": "conflicting_capitalization_statements",
                "conflicts": conflicts}
    return {"status": "bound",
            "model_input_evidence": {k: packet.provenance(v) for k, v in citations.items()},
            "supporting_statements": {k: packet.provenance(v) for k, v in contexts.items()}}
