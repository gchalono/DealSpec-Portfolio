"""Evidence-bound cross-document defined-term resolution.

The parser is intentionally explicit. A source span, date, or apparent
chronology alone does not establish legal priority. Positive outcomes are
textually validated proposals that require a human operative review.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
import re

from .scope import evidence

SCHEMA = "dealspec-operative-terms-0.4"
MAX_DEFINITIONS = 2000
MAX_CHANGES = 1000
FIELDS = ("company", "financing_event", "instrument", "security_class", "effective_date", "recorded_date")
SCOPE_PREFIX = r'(?:(?:(?:Company\s*:\s*[^;\n]{2,100}|Financing\s+(?:Event|Round)\s*:\s*[^;\n]{2,100}|Instrument\s*:\s*(?:Preferred\s+Stock|Common\s+Stock|Convertible\s+Note|SAFE)|Status\s*:\s*(?:executed|closed financing|proposed|draft|amended|superseded|historical|conditional)|Effective\s+Date\s*:\s*\d{4}-\d{2}-\d{2}|Recorded\s+Date\s*:\s*\d{4}-\d{2}-\d{2})\s*;\s*){1,6})?'

TERM_PREFIX = re.compile(r'^\s*(?P<declaration>Transaction-wide|Document-specific)?\s*' + SCOPE_PREFIX + r'(?P<class>Series\s+[A-Z][A-Z0-9-]{0,10}\s+(?:Convertible\s+)?Preferred(?:\s+Stock)?\s+)?[“\"](?P<term>[^“”\"\n]{2,100})[”\"]\s+(?:means|shall\s+mean)\s+(?P<value>[^\n;]{1,400}?)\.?\s*$', re.I)
INCORPORATION = re.compile(r'^\s*' + SCOPE_PREFIX + r'(?P<class>Series\s+[A-Z][A-Z0-9-]{0,10}\s+(?:Convertible\s+)?Preferred(?:\s+Stock)?\s+)?[“\"](?P<term>[^“”\"\n]{2,100})[”\"]\s+(?:has|shall\s+have)\s+the\s+meaning\s+(?:set\s+forth|assigned)\s+in\s+(?:Document\s+)?[“\"]?(?P<doc>[A-Za-z0-9_-]{1,70})[”\"]?\.?\s*$', re.I)
TERM_ACTION = re.compile(r'^\s*' + SCOPE_PREFIX + r'(?P<class>Series\s+[A-Z][A-Z0-9-]{0,10}\s+(?:Convertible\s+)?Preferred(?:\s+Stock)?\s+)?[“\"](?P<term>[^“”\"\n]{2,100})[”\"]\s+(?:is|shall\s+be)\s+(?P<verb>amended|modified|replaced|restated|deleted|removed)\b(?P<tail>.*)$', re.I)
DATE_MARK = re.compile(r'\beffective(?:\s+as\s+of)?\s+(\d{4}-\d{2}-\d{2})\b', re.I)
CONDITION_MARK = re.compile(r'\b(if|unless|subject\s+to|provided\s+that|contingent\s+upon)\b', re.I)
SUPERSEDE_MARK = re.compile(r'\b(?:expressly\s+)?supersedes?\s+(.+?)(?=[.;]|$)', re.I)
SUPERSEDE_DOC = re.compile(r'\bDocument\s+([A-Za-z0-9_-]{1,70})\b', re.I)
ALL_PRIOR = re.compile(r'\b(?:all\s+prior|all\s+earlier|all\s+previous)\s+(?:amendments?|versions?|documents?)\b', re.I)
# A document's own title ("Amended and Restated Certificate of Incorporation
# of X") names the instrument; it does not say what is superseded. It is
# governed by that document's supported restatement clause when one exists,
# and otherwise still blocks as unsupported supersession.
INSTRUMENT_TITLE = re.compile(r'^\s*(?:amended\s+and\s+restated|restated)\s+[^.;:\n"“”]{0,80}?\b(?:certificate|agreement|'
                              r'charter|articles|bylaws|by-laws|memorandum|plan)\b[^.;:\n"“”]{0,60}$', re.I)
RESTATEMENT = re.compile(r'^\s*this\s+document\s+is\s+(?P<partial>partially\s+)?(?:amended\s+and\s+)?restated(?P<entire>\s+in\s+its\s+entirety)?(?P<tail>.*)$', re.I)
QUOTED_TERM = re.compile(r'[“\"]([^“”\"\n]{2,100})[”\"]')
CLASS = re.compile(r'\b(Series\s+[A-Z][A-Z0-9-]{0,10}\s+(?:Convertible\s+)?Preferred(?:\s+Stock)?)\b', re.I)
EVENT = re.compile(r'\b(?:Financing\s+Event|Financing\s+Round)\s*:\s*([^.;\n]+)', re.I)
COMPANY = re.compile(r'\bCompany\s*:\s*([^;\n.]{2,100})', re.I)
INSTRUMENT = re.compile(r'\bInstrument\s*:\s*(Preferred\s+Stock|Common\s+Stock|Convertible\s+Note|SAFE)\b', re.I)
VALUE = re.compile(r'^(?:USD\s*)?\$?\d[\d,]*(?:\.\d+)?(?:\s*(?:per\s+share|shares?|x))?$', re.I)
CLASS_VALUE = re.compile(r'^Series\s+[A-Z][A-Z0-9-]{0,10}\s+(?:Convertible\s+)?Preferred(?:\s+Stock)?$', re.I)
DOCUMENT_LEVEL_CUE = re.compile(r'\b(?:supersed(?:es|ed|ing)|amended\s+and\s+restated|restated\s+in\s+its\s+entirety|in\s+its\s+entirety|terminat(?:es|ed|ion)|rescind(?:s|ed))\b', re.I)
# Operative-status evidence. A provision is a candidate only when nothing in its
# own text, its introducing line, or its document's title marks it as
# non-operative. Explicit non-operative status markers are never discarded.
NON_OPERATIVE_STATUS = re.compile(r'\bStatus\s*:\s*(draft|proposed|superseded|historical|conditional)\b', re.I)
NON_OPERATIVE_TITLE = re.compile(r'\b(?:term\s+sheet|non[-\s]?binding|draft|for\s+discussion|discussion\s+only|proposal|proposed|'
                                 r'not\s+approved|illustrative|specimen|sample|form\s+of|summary\s+of\s+terms|letter\s+of\s+intent)\b', re.I)
NON_OPERATIVE_INTRO = re.compile(r'(?:\b(?:example|examples|illustrat\w*|sample|specimen|hypothetical|for\s+discussion|proposed|proposal|'
                                 r'rejected|not\s+(?:an\s+)?operative|not\s+adopted|draft|whereas)\b)', re.I)
NON_OPERATIVE_ROLES = frozenset({"ic"})
AMENDMENT_CUE = re.compile(r'\b(?:amend(?:ed|ment)?|replace(?:d|ment)?|restat(?:ed|ement)?|delet(?:ed|ion)|supersed(?:ed|es)|terminat(?:ed|ion))\b', re.I)


def _scope(text: str) -> dict:
    items = {
        "security_class": list(dict.fromkeys(x.group(1).strip() for x in CLASS.finditer(text))),
        "financing_event": list(dict.fromkeys(x.group(1).strip() for x in EVENT.finditer(text))),
        "company": list(dict.fromkeys(x.group(1).strip() for x in COMPANY.finditer(text))),
        "instrument": list(dict.fromkeys(x.group(1).strip() for x in INSTRUMENT.finditer(text))),
    }
    if not items["instrument"] and items["security_class"]:
        items["instrument"] = ["Preferred Stock"]
    dates = {}
    for field, pattern in (("effective_date", r'\bEffective\s+Date\s*:\s*(\d{4}-\d{2}-\d{2})\b'),
                           ("recorded_date", r'\bRecorded\s+Date\s*:\s*(\d{4}-\d{2}-\d{2})\b')):
        values = list(dict.fromkeys(x.group(1) for x in re.finditer(pattern, text, re.I)))
        dates[field] = values[0] if len(values) == 1 and _day(values[0]) else None
        if len(values) > 1 or (values and not _day(values[0])):
            items[field] = values + (["invalid"] if values and not _day(values[0]) else [])
    return {key: values[0] if len(values) == 1 else None for key, values in items.items()} | dates | {
        "scope_ambiguous": any(len(v) > 1 for v in items.values())}


def _definition_scope(scope: dict, declaration: str | None) -> str:
    if declaration and declaration.casefold() == "transaction-wide":
        return "transaction_wide"
    if scope.get("security_class"):
        return "class_scoped"
    if any(scope.get(k) for k in ("company", "financing_event", "instrument")):
        return "event_or_instrument_scoped"
    return "document_specific"


def _definition_matches(query: dict, item: dict) -> bool:
    scope = item.get("scope", {})
    declaration_scope = item.get("declaration_scope", "document_specific")
    if declaration_scope == "transaction_wide":
        return all(not scope.get(field) or scope[field].casefold() == wanted.casefold()
                   for field, wanted in query.items()) and not scope.get("scope_ambiguous")
    if not query:
        return not scope.get("scope_ambiguous")
    if declaration_scope == "document_specific":
        return False
    for field, wanted in query.items():
        actual = scope.get(field)
        if actual is not None:
            if not isinstance(actual, str) or actual.casefold() != wanted.casefold():
                return False
        elif field == "security_class" and any(scope.get(k) for k in ("company", "financing_event")):
            # An explicit issuer/round declaration can be class-wide. Other
            # missing identity fields remain unresolved instead of matching.
            continue
        else:
            return False
    return not scope.get("scope_ambiguous")


def _day(value):
    try:
        parsed = date.fromisoformat(value)
        return parsed if parsed.isoformat() == value else None
    except (TypeError, ValueError):
        return None


def _matches(query: dict, actual: dict) -> bool:
    return all(query.get(k) is None or isinstance(actual.get(k), str) and actual[k].casefold() == query[k].casefold()
               for k in FIELDS)


def _scope_could_overlap(query: dict, actual: dict) -> bool:
    return all(query.get(k) is None or actual.get(k) is None or actual[k].casefold() == query[k].casefold()
               for k in FIELDS)


def _scope_covers(query: dict, actual: dict) -> bool:
    """A document-level restatement can apply across classes unless it names a conflicting scope."""
    return all(not query.get(k) or not actual.get(k) or actual[k].casefold() == query[k].casefold()
               for k in FIELDS)


def _parse_action(line: str, sp: dict) -> dict | None:
    match = TERM_ACTION.fullmatch(line)
    if not match:
        return None
    tail = match["tail"].strip().rstrip(".").strip()
    date_values = list(dict.fromkeys(DATE_MARK.findall(tail)))
    date_conflict = len(date_values) > 1
    date_match = DATE_MARK.search(tail) if not date_conflict else None
    supersede_match = SUPERSEDE_MARK.search(tail)
    condition_match = CONDITION_MARK.search(tail)
    cutpoints = [m.start() for m in (date_match, supersede_match, condition_match) if m]
    value_tail = tail[:min(cutpoints)] if cutpoints else tail
    verb = match["verb"].casefold()
    value = None
    if verb not in ("deleted", "removed"):
        value = re.sub(r'^(?:to|by|as\s+follows:)\s*', "", value_tail, flags=re.I).strip().rstrip(".,;").strip()
        if not value:
            value = None
    supersedes_text = supersede_match.group(1).strip() if supersede_match else ""
    supersedes = [m.group(1) for m in SUPERSEDE_DOC.finditer(supersedes_text)]
    condition = None
    if condition_match:
        later_marks = [m.start() for m in (date_match, supersede_match) if m and m.start() > condition_match.start()]
        condition = tail[condition_match.start():min(later_marks) if later_marks else len(tail)].strip(" ,;.")
    return {"term": match["term"], "verb": verb, "value": value,
            "scope": ({**_scope(line), **({"security_class": match["class"].strip()} if match["class"] else {})}),
            "effective_date": date_match.group(1) if date_match else None,
            "date_conflict": date_conflict,
            "condition": condition, "supersedes_documents": supersedes,
            "supersedes_all": bool(ALL_PRIOR.search(supersedes_text)),
            "document_id": sp["document_id"], "evidence": sp}


def _parse_restatement(line: str, sp: dict) -> dict | None:
    match = RESTATEMENT.fullmatch(line)
    if not match:
        return None
    tail = match["tail"].strip().rstrip(".").strip()
    date_values = list(dict.fromkeys(DATE_MARK.findall(tail)))
    date_conflict = len(date_values) > 1
    dm = DATE_MARK.search(tail) if not date_conflict else None
    sm = SUPERSEDE_MARK.search(tail)
    cm = CONDITION_MARK.search(tail)
    quoted = [x.group(1) for x in QUOTED_TERM.finditer(tail)]
    partial = bool(match["partial"]) or not bool(match["entire"])
    return {"document_id": sp["document_id"], "effective_date": dm.group(1) if dm else None,
            "date_conflict": date_conflict,
            "supersedes_documents": [x.group(1) for x in SUPERSEDE_DOC.finditer(sm.group(1))] if sm else [],
            "supersedes_all": bool(ALL_PRIOR.search(sm.group(1))) if sm else False,
            "partial": partial, "terms": quoted if partial else None,
            "scope": _scope(line),
            "condition": tail[cm.start():min(m.start() for m in (dm, sm) if m and m.start() > cm.start())].strip(" ,;.") if cm and any(m and m.start() > cm.start() for m in (dm, sm)) else tail[cm.start():].strip(" ,;.") if cm else None,
            "evidence": sp}


def _evidence_valid(documents: dict, ref: dict) -> bool:
    doc = documents.get(ref.get("document_id"))
    if not doc or doc.get("raw_sha256") != ref.get("raw_sha256") or doc.get("projection_sha256") != ref.get("projection_sha256"):
        return False
    sec = next((x for x in doc.get("sections", []) if x.get("id") == ref.get("section_id")), None)
    start, end = ref.get("start"), ref.get("end")
    return bool(sec and isinstance(start, int) and isinstance(end, int) and 0 <= start < end <= len(doc["text"])
                and doc["text"][start:end] == ref.get("quote"))


def _condition_resolution(item: dict, reviews: list[dict], documents: dict, as_of: date) -> tuple[str, list[dict]]:
    condition = item.get("condition")
    if not condition:
        return "satisfied", []
    candidates = [r for r in reviews if isinstance(r, dict) and r.get("condition", "").casefold() == condition.casefold()]
    if len(candidates) != 1:
        return "unresolved", []
    review = candidates[0]
    if (review.get("determination") not in ("satisfied", "not_satisfied") or
            not isinstance(review.get("reviewer"), str) or not review["reviewer"].strip() or
            not isinstance(review.get("known_at"), str) or not _day(review["known_at"]) or
            _day(review["known_at"]) > as_of):
        return "unresolved", []
    refs = review.get("evidence")
    if not isinstance(refs, list) or not refs or not all(_evidence_valid(documents, x) for x in refs):
        return "unresolved", []
    return review["determination"], refs


def _parse(documents: list[dict], query_term: str) -> tuple[dict, list[dict], list[dict], list[dict], list[dict]]:
    defs, changes, restatements, unresolved = defaultdict(list), [], [], []
    excluded = []
    for doc in documents:
        if doc.get("projection_state") != "available":
            unresolved.append({"document_id": doc["id"], "reason": "projection_unavailable"})
            continue
        if len(doc.get("text", "")) > 2_000_000:
            raise ValueError("document exceeds resolver bound")
        first_line = next((l.strip() for l in doc.get("text", "").splitlines() if l.strip()), "")
        governed_title = (bool(INSTRUMENT_TITLE.fullmatch(first_line)) and
                          any(RESTATEMENT.fullmatch(l.strip()) for l in doc.get("text", "").splitlines()))
        title_is_provision = bool(TERM_PREFIX.fullmatch(first_line) or TERM_ACTION.fullmatch(first_line)
                                  or INCORPORATION.fullmatch(first_line) or RESTATEMENT.fullmatch(first_line))
        doc_non_operative = (doc.get("role") in NON_OPERATIVE_ROLES and "document_role_not_operative" or
                             (not title_is_provision and NON_OPERATIVE_TITLE.search(first_line) and
                              "document_marked_non_operative"))
        for sec in doc.get("sections", []):
            cursor = 0
            previous = ""
            for raw_line in sec["text"].splitlines(keepends=True):
                line = raw_line.rstrip("\r\n")
                start = cursor
                cursor += len(raw_line)
                if not line:
                    continue
                sp = evidence(doc, sec, start, start + len(line))
                intro, previous = previous, line
                if governed_title and line.strip() == first_line:
                    continue  # title governed by this document's restatement clause
                restatement = _parse_restatement(line, sp)
                action = _parse_action(line, sp)
                definition = TERM_PREFIX.fullmatch(line)
                incorporation = INCORPORATION.fullmatch(line)
                if restatement or action or definition or incorporation:
                    status = NON_OPERATIVE_STATUS.search(line)
                    why = (doc_non_operative or (status and "non_operative_status_" + status.group(1).casefold()) or
                           (re.match(r"\s*whereas\b", line, re.I) and "recital_not_operative") or
                           (intro.rstrip().endswith(":") and NON_OPERATIVE_INTRO.search(intro) and
                            "introduced_as_non_operative"))
                    if why:
                        found = definition or incorporation
                        term_name = found["term"] if found else (action or {}).get("term")
                        ex_scope = dict(action["scope"]) if action and not found else _scope(line)
                        cls = found and found["class"]
                        if cls:
                            ex_scope["security_class"] = cls.strip()
                        excluded.append({"term": term_name, "reason": why, "document_id": doc["id"],
                                         "scope": ex_scope, "evidence": sp})
                        continue
                if restatement:
                    restatements.append(restatement)
                elif action:
                    if action.get("date_conflict"):
                        unresolved.append({**action, "reason": "conflicting_amendment_dates"})
                    elif not action["effective_date"] or not _day(action["effective_date"]):
                        unresolved.append({**action, "reason": "amendment_effective_date_missing" if not action["effective_date"] else "invalid_effective_date"})
                    elif action["verb"] not in ("deleted", "removed") and action["value"] is None:
                        unresolved.append({**action, "reason": "amendment_value_missing"})
                    else:
                        changes.append(action)
                elif definition:
                    sc = _scope(line)
                    if definition["class"]:
                        sc["security_class"] = definition["class"].strip()
                    if sc.get("scope_ambiguous"):
                        unresolved.append({"term": definition["term"], "scope": sc,
                            "document_id": doc["id"], "reason": "ambiguous_definition_scope", "evidence": sp})
                        continue
                    declaration_scope = _definition_scope(sc, definition["declaration"])
                    defs[definition["term"].casefold()].append({"term": definition["term"], "value": definition["value"].strip(),
                        "scope": sc, "declaration_scope": declaration_scope,
                        "effective_date": sc.get("effective_date"), "recorded_date": sc.get("recorded_date"),
                        "document_id": doc["id"], "evidence": sp})
                elif incorporation:
                    sc = _scope(line)
                    if incorporation["class"]:
                        sc["security_class"] = incorporation["class"].strip()
                    defs[incorporation["term"].casefold()].append({"term": incorporation["term"],
                        "incorporates_document_id": incorporation["doc"], "scope": sc,
                        "declaration_scope": _definition_scope(sc, None),
                        "effective_date": sc.get("effective_date"), "recorded_date": sc.get("recorded_date"),
                        "document_id": doc["id"], "evidence": sp})
                elif AMENDMENT_CUE.search(line) and re.search(r'(?<![\w])' + re.escape(query_term) + r'(?![\w])', line, re.I):
                    # A relevant amendment, deletion or supersession clause outside the supported
                    # grammar blocks a positive answer whether or not the term is quoted.
                    unresolved.append({"term": query_term, "scope": _scope(line),
                        "document_id": doc["id"], "reason": "unsupported_or_incomplete_amendment", "evidence": sp})
                elif DOCUMENT_LEVEL_CUE.search(line) and not QUOTED_TERM.search(line):
                    # Document-level supersession/restatement prose without the supported
                    # "This document is ... restated ... supersedes Document X" grammar: the
                    # affected provisions are unknown, so every overlapping query abstains.
                    unresolved.append({"scope": _scope(line), "document_id": doc["id"],
                        "reason": "unsupported_document_supersession", "evidence": sp})
    if sum(map(len, defs.values())) > MAX_DEFINITIONS or len(changes) > MAX_CHANGES:
        unresolved.append({"reason": "diagnostic_limit"})
    return defs, changes, restatements, unresolved, excluded


def resolve(documents: list[dict], term: str, *, as_of: str, scope: dict | None = None,
            condition_reviews: list[dict] | None = None, known_at: str | None = None,
            _alias_stack: tuple = ()) -> dict:
    """Resolve explicit definitions, incorporation, restatements and changes.

    Distinct applicable amendments are ordered by an explicit supersession
    relation when the documents state one. Otherwise, successive dated
    amendments of the same term in the identical scope are ordered by
    effective date (priority_basis ``later_effective_date_same_term_and_scope``;
    this is the accepted acceptance-suite contract). That basis is an
    inference from chronology, not a stated relation: where an unsuperseded
    competing amendment states a different value the result carries
    ``priority_assumption`` and ``alternative_interpretations`` and consumers
    must present it as provisional, never verified. When every competitor
    states the same value the basis is
    ``later_effective_date_immaterial_same_value``. Any scope difference,
    same-date disagreement or supersession cycle abstains.
    """
    if not isinstance(term, str) or not term.strip() or not isinstance(scope or {}, dict):
        raise ValueError("term and scope are required")
    day = _day(as_of)
    if not day:
        raise ValueError("as_of must be an ISO date")
    knowledge_day = _day(known_at) if known_at is not None else day
    if not knowledge_day:
        raise ValueError("known_at must be an ISO date")

    def abstain(reason, *args, **kwargs):
        if reason in ("definition_missing", "definition_scope_unresolved") and relevant_excluded \
                and not any(_definition_matches(q, x) for x in defs.get(term.casefold(), [])):
            reason = "only_non_operative_definitions"
        result = _abstain(reason, *args, **kwargs)
        result["non_operative_provisions"] = relevant_excluded
        result["as_of"] = day.isoformat()
        result["known_at"] = knowledge_day.isoformat()
        return result
    if condition_reviews is None:
        condition_reviews = []
    if not isinstance(condition_reviews, list):
        raise ValueError("condition_reviews must be a list")
    docs = {d["id"]: d for d in documents}
    q = {k: v for k, v in (scope or {}).items() if k in FIELDS and v is not None}
    defs, changes, restatements, unresolved, excluded = _parse(documents, term)
    # Provisions marked as non-operative (drafts, proposals, term sheets,
    # illustrations, recitals, IC memoranda) are disclosed, never selected.
    relevant_excluded = [x for x in excluded if (x.get("term") or term).casefold() == term.casefold()
                         and _scope_could_overlap(q, x.get("scope", {}))]
    relevant = lambda x: x.get("term", term).casefold() == term.casefold() and _scope_could_overlap(q, x.get("scope", {}))
    relevant_unresolved = [x for x in unresolved if x.get("reason") == "diagnostic_limit" or relevant(x)]

    # Resolve explicit whole/partial document restatements first. Their stated
    # target relation, not document chronology, determines which definition is
    # replaced. A complete restatement also prevents fallback to omitted terms.
    applicable_restatements, future_restatements, inactive_restatement_doc_ids, restatement_history = [], [], set(), []
    for r in restatements:
        if not _scope_covers(q, r["scope"]):
            continue
        if r.get("terms") is not None and term.casefold() not in {x.casefold() for x in r["terms"]}:
            continue
        entry = {**r, "condition_status": "not_evaluated", "condition_evidence": []}
        if r.get("date_conflict"):
            entry["condition_status"] = "effective_date_conflict"
            restatement_history.append(entry)
            relevant_unresolved.append({**r, "reason": "conflicting_restatement_dates"})
            continue
        if not r.get("effective_date") or not _day(r["effective_date"]):
            entry["condition_status"] = "effective_date_unresolved"
            restatement_history.append(entry)
            relevant_unresolved.append({**r, "reason": "restatement_effective_date_missing"})
            continue
        if date.fromisoformat(r["effective_date"]) > day:
            entry["condition_status"] = "not_yet_effective"
            restatement_history.append(entry)
            future_restatements.append(r)
            continue
        state, cond_evidence = _condition_resolution(r, condition_reviews, docs, knowledge_day)
        entry["condition_status"] = state
        entry["condition_evidence"] = cond_evidence
        restatement_history.append(entry)
        if state == "unresolved":
            relevant_unresolved.append({**r, "reason": "unresolved_restatement_condition"})
        elif state == "satisfied":
            if not r["supersedes_documents"] and not r["supersedes_all"]:
                relevant_unresolved.append({**r, "reason": "restatement_supersession_target_missing"})
            else:
                applicable_restatements.append({**r, "condition_evidence": cond_evidence})
        elif state == "not_satisfied":
            inactive_restatement_doc_ids.add(r["document_id"])

    all_term_definitions = list(defs.get(term.casefold(), []))
    scoped_candidates = [x for x in all_term_definitions if _definition_matches(q, x)]
    candidates = [x for x in scoped_candidates
                  if (not x.get("effective_date") or _day(x["effective_date"]) and _day(x["effective_date"]) <= day)
                  and (not x.get("recorded_date") or _day(x["recorded_date"]) and _day(x["recorded_date"]) <= knowledge_day)]
    future_definitions = [x for x in scoped_candidates if x not in candidates]
    if not candidates and all_term_definitions and q and not scoped_candidates:
        return abstain("definition_scope_unresolved", term, q,
                        [x["evidence"] for x in all_term_definitions], [x["document_id"] for x in all_term_definitions],
                        [{"reason": "definition_scope_unresolved", "term": term,
                          "evidence": [x["evidence"] for x in all_term_definitions]}])
    if not candidates and future_definitions:
        date_reason = "definition_not_yet_effective" if any(x.get("effective_date") and _day(x["effective_date"]) and _day(x["effective_date"]) > day for x in future_definitions) else "definition_not_yet_known"
        return abstain(date_reason, term, q, [x["evidence"] for x in future_definitions],
                        [x["document_id"] for x in future_definitions],
                        [{"reason": date_reason, "term": term,
                          "evidence": [x["evidence"] for x in future_definitions]}])
    future_doc_ids = {r["document_id"] for r in future_restatements}
    candidates = [x for x in candidates if x["document_id"] not in future_doc_ids and
                  x["document_id"] not in inactive_restatement_doc_ids]
    superseded_doc_ids = {doc_id for r in applicable_restatements for doc_id in r["supersedes_documents"]}
    if any(r.get("supersedes_all") for r in applicable_restatements):
        current_restaters = {r["document_id"] for r in applicable_restatements}
        superseded_doc_ids.update(x["document_id"] for x in scoped_candidates if x["document_id"] not in current_restaters)
    superseded_definitions = [x for x in scoped_candidates if x["document_id"] in superseded_doc_ids]
    candidates = [x for x in candidates if x["document_id"] not in superseded_doc_ids]
    complete_restated = [r for r in applicable_restatements if r["terms"] is None]
    for r in complete_restated:
        if not any(x["document_id"] == r["document_id"] for x in candidates):
            relevant_unresolved.append({**r, "reason": "restatement_term_not_found"})
    if relevant_unresolved:
        first = relevant_unresolved[0]
        return abstain(first["reason"], term, q, _refs(candidates + changes + restatements, term, q),
                        _deps(candidates + changes + restatements, term, q), relevant_unresolved)

    # Explicit incorporation edges identify the starting document. If the
    # packet has a chain A→B→C, do not pick B or C merely because it is newer.
    incoming = {x.get("incorporates_document_id") for x in candidates if x.get("incorporates_document_id")}
    roots = [x for x in candidates if x["document_id"] not in incoming]
    if len(roots) == 1:
        candidates = roots
    if len(candidates) != 1:
        return abstain("definition_missing" if not candidates else "ambiguous_scoped_definition", term, q,
                        [x["evidence"] for x in candidates], [x["document_id"] for x in candidates])

    chain, seen = [], set()
    nested = None
    current = candidates[0]
    while True:
        ident = (current["document_id"], current["term"].casefold(), current["evidence"]["start"])
        if ident in seen:
            return abstain("circular_definition", term, q, [x["evidence"] for x in chain + [current]],
                            [x["document_id"] for x in chain + [current]])
        seen.add(ident)
        chain.append(current)
        if current.get("incorporates_document_id"):
            target_id = current["incorporates_document_id"]
            if target_id not in docs:
                return abstain("missing_incorporated_document", term, q, [x["evidence"] for x in chain],
                                [x["document_id"] for x in chain] + [target_id])
            targets = [x for x in defs.get(term.casefold(), []) if x["document_id"] == target_id and
                       (not x.get("effective_date") or _day(x["effective_date"]) and _day(x["effective_date"]) <= day) and
                       (not x.get("recorded_date") or _day(x["recorded_date"]) and _day(x["recorded_date"]) <= knowledge_day)]
            targets = [x for x in targets if not x["scope"].get("scope_ambiguous")]
            if current["scope"].get("security_class"):
                same = [x for x in targets if x["scope"].get("security_class", "").casefold() == current["scope"]["security_class"].casefold()]
                if same:
                    targets = same
            if len(targets) != 1:
                return abstain("incorporated_definition_missing_or_ambiguous", term, q,
                                [x["evidence"] for x in chain + targets],
                                [x["document_id"] for x in chain + targets] + [target_id])
            current = targets[0]
            continue
        alias = re.fullmatch(r'[“\"]([^“”\"\n]{2,100})[”\"]', current.get("value", ""))
        if alias:
            target_term = alias[1]
            stack = _alias_stack + (term.casefold(),)
            if target_term.casefold() in stack or len(stack) > 16:
                return abstain("circular_definition", term, q, [x["evidence"] for x in chain],
                                [x["document_id"] for x in chain])
            # The aliased term is resolved as a term in its own right, so its
            # own amendments, deletions and restatements apply (an alias never
            # freezes the target's historical value).
            sub = resolve(documents, target_term, as_of=as_of, scope=scope, condition_reviews=condition_reviews,
                          known_at=known_at, _alias_stack=stack)
            if sub["status"] != "validated_textual" and sub.get("reason") in (
                    "definition_missing", "definition_scope_unresolved", "ambiguous_scoped_definition"):
                # Fallback: an unscoped same-document target definition, only
                # when nothing in the packet amends or restates that term.
                local = [x for x in defs.get(target_term.casefold(), []) if x["document_id"] == current["document_id"]]
                touched = any(x.get("term", "").casefold() == target_term.casefold() for x in changes + unresolved) or any(
                    r.get("terms") is None or target_term.casefold() in {t.casefold() for t in r.get("terms") or []} for r in restatements)
                if len(local) == 1 and not touched:
                    current = local[0]
                    continue
                return abstain("nested_definition_missing_or_ambiguous", term, q,
                                [x["evidence"] for x in chain] + sub.get("evidence", []),
                                [x["document_id"] for x in chain] + sub.get("dependencies", []))
            if sub["status"] != "validated_textual":
                return abstain(sub["reason"] if sub["reason"] == "circular_definition" else "nested_term_" + sub["reason"], term, q,
                                [x["evidence"] for x in chain] + sub.get("evidence", []),
                                [x["document_id"] for x in chain] + sub.get("dependencies", []),
                                sub.get("unresolved_dependencies"))
            nested = sub
        break

    if nested is None and (AMENDMENT_CUE.search(current.get("value", "")) or not _supported_value(current.get("value", ""))):
        return abstain("unsupported_definition_value", term, q, [x["evidence"] for x in chain],
                        [x["document_id"] for x in chain])

    applicable, pending, future, condition_history = [], [], [], []
    for change in changes:
        if not relevant(change):
            continue
        if not _matches(q, change.get("scope", {})):
            if _scope_could_overlap(q, change.get("scope", {})):
                relevant_unresolved.append({**change, "reason": "amendment_scope_unresolved"})
            continue
        recorded = change.get("scope", {}).get("recorded_date")
        if recorded and (not _day(recorded) or _day(recorded) > knowledge_day):
            future.append(change)  # not yet known at known_at; disclosed, never applied
            continue
        state, cond_refs = _condition_resolution(change, condition_reviews, docs, knowledge_day)
        history_entry = {"term": change["term"], "action": change["verb"], "value": change["value"],
                         "effective_date": change["effective_date"], "document_id": change["document_id"],
                         "supersedes_documents": change["supersedes_documents"],
                         "supersedes_all": change["supersedes_all"], "condition": change["condition"],
                         "condition_status": state, "evidence": change["evidence"],
                         "condition_evidence": cond_refs}
        condition_history.append(history_entry)
        if date.fromisoformat(change["effective_date"]) > day:
            future.append(change)
            continue
        if state == "unresolved":
            pending.append(change)
        elif state == "satisfied":
            applicable.append(change)
    if relevant_unresolved:
        first = relevant_unresolved[0]
        return abstain(first["reason"], term, q, _refs(candidates + changes + restatements + superseded_definitions, term, q),
                        _deps(candidates + changes + restatements + superseded_definitions, term, q), relevant_unresolved)
    if pending:
        return abstain("unresolved_amendment_condition", term, q,
                        [x["evidence"] for x in chain + pending], [x["document_id"] for x in chain + pending],
                        [{"reason": "unresolved_amendment_condition", "term": term,
                          "evidence": x["evidence"], "condition": x["condition"]} for x in pending])
    winner, priority_reason, priority_basis = _select_priority(applicable)
    if priority_reason:
        return abstain(priority_reason, term, q, [x["evidence"] for x in chain + applicable],
                        [x["document_id"] for x in chain + applicable],
                        [{"reason": priority_reason, "term": term, "evidence": [x["evidence"] for x in applicable]}])
    if winner and winner["verb"] in ("deleted", "removed"):
        deletion_evidence = [x["evidence"] for x in applicable]
        return abstain("term_deleted", term, q, [x["evidence"] for x in chain] + deletion_evidence,
                        list(dict.fromkeys([x["document_id"] for x in chain] + [x["document_id"] for x in applicable])),
                        [{"reason": "term_deleted", "evidence": deletion_evidence}])
    base_value = nested["value"] if nested else current["value"]
    value = winner["value"] if winner else base_value
    if not _supported_value(value):
        return abstain("unsupported_amendment_value", term, q, [x["evidence"] for x in chain] + ([winner["evidence"]] if winner else []),
                        list(dict.fromkeys([x["document_id"] for x in chain] + ([winner["document_id"]] if winner else []))))
    # The requesting definition owns the result scope. Explicitly incorporated
    # documents retain their separate class/round scopes in scope_chain; they
    # are never silently combined into a synthetic identity.
    resolved_scope = {field: chain[0].get("scope", {}).get(field) for field in FIELDS}
    if winner:
        for field in FIELDS:
            root_value = resolved_scope.get(field)
            amendment_value = winner.get("scope", {}).get(field)
            if root_value and amendment_value and root_value.casefold() != amendment_value.casefold():
                return abstain("amendment_scope_conflict", term, q,
                                [x["evidence"] for x in chain] + [winner["evidence"]],
                                [x["document_id"] for x in chain] + [winner["document_id"]])
    active_rest_refs = [r["evidence"] for r in applicable_restatements]
    active_rest_cond_refs = [e for r in applicable_restatements for e in r.get("condition_evidence", [])]
    amendment_condition_refs = [e for h in condition_history for e in h.get("condition_evidence", [])]
    restatement_condition_refs = [e for r in restatement_history for e in r.get("condition_evidence", [])]
    active_rest_ids = {(r["document_id"], r["evidence"]["start"]) for r in applicable_restatements}
    superseded_refs = [x["evidence"] for x in superseded_definitions]
    applicable_change_refs = [x["evidence"] for x in applicable]
    nested_refs = list(nested.get("evidence", [])) if nested else []
    evidence_candidates = (superseded_refs + [x["evidence"] for x in chain] + nested_refs + applicable_change_refs +
                           active_rest_refs + active_rest_cond_refs + amendment_condition_refs + restatement_condition_refs)
    evidence_seen, evidence_chain = set(), []
    for ref in evidence_candidates:
        ident = (ref.get("document_id"), ref.get("section_id"), ref.get("start"), ref.get("end"))
        if ident not in evidence_seen:
            evidence_seen.add(ident)
            evidence_chain.append(ref)
    history = _applicability_history(condition_history, winner, day)
    return {"schema": SCHEMA, "status": "validated_textual", "term": term, "value": value,
            "non_operative_provisions": relevant_excluded,
            "scope": q, "resolved_scope": resolved_scope, "scope_chain": [x["scope"] for x in chain],
            "definition_scope": chain[0].get("declaration_scope", "document_specific"),
            "as_of": as_of, "known_at": knowledge_day.isoformat(),
            "effective_date": winner["effective_date"] if winner else current.get("effective_date"),
            "definition_effective_date": current.get("effective_date"),
            "amendment_effective_date": winner["effective_date"] if winner else None,
            "historical_definition_value": base_value,
            "alias_resolution": ({"term": nested["term"], "value": nested["value"], "priority_basis": nested.get("priority_basis"),
                                  "amendment_effective_date": nested.get("amendment_effective_date")} if nested else None), "historical_provisions": superseded_refs + [x["evidence"] for x in chain],
            "restatement_history": [{"document_id": r["document_id"], "effective_date": r["effective_date"],
                "partial": r["partial"], "terms": r["terms"], "supersedes_documents": r["supersedes_documents"],
                "supersedes_all": r["supersedes_all"], "condition": r["condition"],
                "condition_status": r["condition_status"], "applicable_as_of": (r["document_id"], r["evidence"]["start"]) in active_rest_ids,
                "superseded_definition_evidence": [x["evidence"] for x in superseded_definitions if (x["document_id"] in r["supersedes_documents"] or r.get("supersedes_all")) and (r["document_id"], r["evidence"]["start"]) in active_rest_ids],
                "evidence": r["evidence"], "condition_evidence": r.get("condition_evidence", [])}
                for r in restatement_history],
            "priority_basis": priority_basis,
            **({"priority_assumption": "the later effective amendment governs; the documents state no supersession relation",
                "alternative_interpretations": [{"value": x.get("value"), "verb": x["verb"], "effective_date": x["effective_date"],
                                                 "document_id": x["document_id"], "evidence": x["evidence"]}
                                                for x in winner["_alternatives"]]}
               if winner and winner.get("_alternatives") else {}),
            "amendment_history": history, "future_changes_not_applied": [x["evidence"] for x in future] + [r["evidence"] for r in future_restatements],
            "future_definitions_not_applied": [x["evidence"] for x in future_definitions],
            "future_dependencies": list(dict.fromkeys([x["document_id"] for x in future] +
                [x["document_id"] for x in future_definitions] + [r["document_id"] for r in future_restatements])),
            "evidence": evidence_chain,
            "dependencies": list(dict.fromkeys([x["document_id"] for x in chain] + (nested.get("dependencies", []) if nested else []) +
                [x["document_id"] for x in applicable] + [x["document_id"] for x in superseded_definitions] +
                [r["document_id"] for r in applicable_restatements] +
                [e["document_id"] for e in amendment_condition_refs + restatement_condition_refs])),
            "unresolved_dependencies": [], "conflicts": [],
            "interpretation_status": "proposed_textual_reading",
            "assurance": "Explicit text, evidence and scope validated; legal priority, execution, completeness and enforceability require review."}


def _supported_value(value: str) -> bool:
    return bool(value and (VALUE.fullmatch(value) or CLASS_VALUE.fullmatch(value) or
                           re.fullmatch(r'[“\"]([^“”\"\n]{2,100})[”\"]', value)))


def _combine_scopes(chain: list[dict]) -> tuple[dict, bool]:
    combined, conflict = {}, False
    for field in FIELDS:
        values = list(dict.fromkeys(x["scope"].get(field).casefold() for x in chain if x.get("scope", {}).get(field)))
        if len(values) > 1:
            conflict = True
        elif values:
            combined[field] = next(x["scope"][field] for x in chain if x.get("scope", {}).get(field))
        else:
            combined[field] = None
    return combined, conflict


def _select_priority(changes: list[dict]) -> tuple[dict | None, str | None, str | None]:
    """Return (winner, abstention_reason, priority_basis)."""
    if not changes:
        return None, None, None
    if len(changes) == 1:
        return changes[0], None, "single_applicable_amendment"
    # Same-valued concurrent provisions do not create a material value
    # disagreement, but every source remains in the history/evidence chain.
    values = {(x["verb"], x.get("value")) for x in changes}
    if len(values) == 1:
        return sorted(changes, key=lambda x: x["effective_date"])[-1], None, "concurrent_same_value"
    supersedes = {(x["document_id"], x["evidence"]["start"]): set() for x in changes}
    for newer in changes:
        for older in changes:
            if newer is older:
                continue
            explicit = (older["document_id"] in newer.get("supersedes_documents", []) or
                        newer.get("supersedes_all") and date.fromisoformat(newer["effective_date"]) >= date.fromisoformat(older["effective_date"]))
            if explicit:
                if date.fromisoformat(newer["effective_date"]) < date.fromisoformat(older["effective_date"]):
                    return None, "conflicting_amendment_dates", None
                supersedes[(older["document_id"], older["evidence"]["start"])].add(
                    (newer["document_id"], newer["evidence"]["start"]))
    shadowed = {old for old, replacements in supersedes.items() if replacements}
    winners = [x for x in changes if (x["document_id"], x["evidence"]["start"]) not in shadowed]
    if len(winners) == 1:
        return winners[0], None, "explicit_supersession"
    if not winners:
        return None, "conflicting_supersession_cycle", None
    # Successive dated amendments of the same term in the identical scope: each
    # rewrites the provision from its own effective date, so the latest one in
    # effect governs. Any scope difference or a tie at the latest date abstains.
    scope_keys = {tuple((x.get("scope", {}).get(f) or "").casefold() for f in ("company", "financing_event", "security_class", "instrument"))
                  for x in winners}
    if len(scope_keys) != 1:
        return None, "ambiguous_temporal_priority", None
    latest = max(x["effective_date"] for x in winners)
    top = [x for x in winners if x["effective_date"] == latest]
    if len({(x["verb"], x.get("value")) for x in top}) != 1:
        # Distinct operative values effective on the same date: a true conflict.
        return None, "conflicting_effective_amendments", None
    chosen = top[-1]
    # FA-F07 (operator decision): chronology alone supports only a provisional
    # reading where a competing, unsuperseded amendment would change the value.
    # Disclose those alternatives; when every competitor states the same value
    # the ordering is immaterial to the conclusion.
    alternatives = [x for x in winners if x is not chosen and (x["verb"], x.get("value")) != (chosen["verb"], chosen.get("value"))]
    if not alternatives:
        return chosen, None, "later_effective_date_immaterial_same_value"
    return dict(chosen, _alternatives=alternatives), None, "later_effective_date_same_term_and_scope"


def _applicability_history(history: list[dict], winner: dict | None, as_of: date) -> list[dict]:
    ordered = sorted(history, key=lambda x: (x["effective_date"] or "", x["document_id"], x["evidence"]["start"]))
    for i, item in enumerate(ordered):
        item["effective_until"] = ordered[i + 1]["effective_date"] if i + 1 < len(ordered) else None
        effective = _day(item.get("effective_date"))
        item["selected_as_of"] = bool(winner and effective and effective <= as_of and
            item["action"] == winner["verb"] and item.get("value") == winner.get("value") and
            item["condition_status"] == "satisfied")
    return ordered


def _refs(items: list[dict], term: str, scope: dict) -> list[dict]:
    out = []
    for x in items:
        if x.get("term", term).casefold() == term.casefold() and _matches(scope, x.get("scope", {})):
            if x.get("evidence"):
                out.append(x["evidence"])
    return out


def _deps(items: list[dict], term: str, scope: dict) -> list[str]:
    return list(dict.fromkeys(x["document_id"] for x in items
                              if x.get("term", term).casefold() == term.casefold() and
                              _matches(scope, x.get("scope", {})) and x.get("document_id")))


def _abstain(reason: str, term: str, scope: dict, refs: list[dict], deps: list[str], unresolved=None) -> dict:
    # Deduplicate exact evidence anchors while retaining distinct documents and spans.
    unresolved = unresolved or []
    refs = list(refs)
    deps = list(deps)
    for item in unresolved:
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("document_id"), str):
            deps.append(item["document_id"])
        evidence = item.get("evidence")
        if isinstance(evidence, dict):
            refs.append(evidence)
        elif isinstance(evidence, list):
            refs.extend(x for x in evidence if isinstance(x, dict))
        for key in ("condition_evidence", "superseded_definition_evidence"):
            if isinstance(item.get(key), list):
                refs.extend(x for x in item[key] if isinstance(x, dict))
    unique = {}
    for ref in refs:
        if isinstance(ref, dict) and ref.get("document_id"):
            key = (ref["document_id"], ref.get("section_id"), ref.get("start"), ref.get("end"))
            unique[key] = ref
    return {"schema": SCHEMA, "status": "abstained", "reason": reason, "term": term,
            "scope": scope, "value": None, "evidence": list(unique.values()),
            "dependencies": list(dict.fromkeys(deps)), "unresolved_dependencies": unresolved,
            "conflicts": [reason] if "conflict" in reason or "priority" in reason else []}


def resolve_from_report(report: dict, term: str, *, as_of: str, scope: dict | None = None,
                        condition_reviews: list[dict] | None = None, known_at: str | None = None) -> dict:
    """Stable consumer adapter over a canonical real-packet report."""
    if not isinstance(report, dict) or report.get("mode") != "real" or not isinstance(report.get("documents"), list):
        raise ValueError("a canonical real-packet report is required")
    return resolve(report["documents"], term, as_of=as_of, scope=scope,
                   condition_reviews=condition_reviews, known_at=known_at)
