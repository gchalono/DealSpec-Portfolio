"""Affirmative, evidence-supported disposition of detected amendment provisions.

Every amendment provision detected in the packet is classified as exactly one of:

- ``resolved``: the provision is part of the evidence of an operative-term
  resolution whose value is reconciled with the model the calculation uses.
- ``irrelevant``: affirmative evidence establishes that it cannot affect a
  dependent conclusion. That requires an identified target (a quoted defined
  term, a labelled section, or a contextual reference such as "the foregoing"
  whose antecedent is itself a defined term or labelled section), the target's
  definition or section text located in the packet, and a bounded dependency
  closure showing that no provision feeding a conclusion references the
  target, while the target and the amendment reference no dependency.
  A procedural clause that only states how amendments may be made (for
  example "may be amended only in writing") or a short section heading
  ("Section 5.2 Amendments") effects no change and is irrelevant on that
  affirmative structural basis, provided it names no dependency.
- A restated-instrument title on a document's first line ("Amended and
  Restated Certificate of Incorporation") is resolved only when the same
  document contains the resolver's supported restatement clause, which then
  governs; otherwise it remains unresolved (as in the resolver).
- ``unresolved``: the target, scope or effect cannot be established.

Vocabulary never establishes irrelevance: the absence of financial words or
class names is not evidence. Words can only make a disposition *less*
favourable (a target that mentions a dependency is not independent).

Unresolved provisions carry the conclusion families they can affect. A provision whose target is unknown can
affect every conclusion; one whose target is located affects only the
conclusions that depend on that target, so independently valid conclusions
are preserved. Families: ``issuance``, ``valuation`` and ``waterfall``.
"""
import re

from .operative_terms import INSTRUMENT_TITLE, RESTATEMENT

# Conclusion families: issuance (price x shares = cash), valuation (positions
# priced from the capitalization) and waterfall (liquidation distributions).
ALL = frozenset({"issuance", "valuation", "waterfall"})
PRICED = frozenset({"valuation", "waterfall"})
CLASS_TERM_FAMILIES = {"Original Issue Price": PRICED, "Original Purchase Price": PRICED, "Conversion Price": PRICED,
                       "Liquidation Preference Multiple": frozenset({"waterfall"}),
                       "Liquidation Multiple": frozenset({"waterfall"}),
                       "Preference Multiple": frozenset({"waterfall"})}
CLASS_TERM_NAMES = tuple(CLASS_TERM_FAMILIES)
# Model input field -> families whose figures use it.
FIELD_FAMILIES = {"shares": PRICED, "original_price": PRICED, "conversion_price": PRICED,
                  "common_equivalents": PRICED}


def path_families(path):
    """Families depending on a model input path such as ``preferred.X.original_price``."""
    return FIELD_FAMILIES.get(str(path).rsplit(".", 1)[-1], frozenset({"waterfall"}))
QUOTED = re.compile(r"[“\"]([^”\"\n]{1,80})[”\"]")
DEFINES = re.compile(r"[“\"]([^”\"\n]{1,80})[”\"][^.\n]{0,40}?\b(?:means|shall mean|has the meaning|refers to|is defined)\b",
                     re.I)
SECTION_REF = re.compile(r"\b(?:Section|Article|Clause|Paragraph)\s+(\d+(?:\.\d+)*[A-Za-z]?)\b", re.I)
CONTEXTUAL = re.compile(r"\b(?:the foregoing|the preceding|the above|the immediately preceding|"
                        r"this (?:provision|section|clause|paragraph|sentence)|such (?:provision|section|clause|paragraph))\b",
                        re.I)
# A clause stating how amendments may be made effects no amendment itself.
PROCEDURAL = re.compile(
    r"\b(?:may|may not|may only|shall not|cannot|can only|will not)\s+(?:only\s+)?be\s+\w+\b[^.\n]*?\b"
    r"(?:only\s+)?(?:by|with|upon|in|unless|except)\b|"
    r"\bno\s+(?:amendment|waiver|modification)\b[^.\n]*\b(?:shall|will)\s+be\s+(?:effective|binding|valid)\b[^.\n]*\bunless\b|"
    r"\b(?:any|each)\s+(?:amendment|waiver|modification)\b[^.\n]*\b(?:requires?|shall require)\b", re.I)
HEADING = re.compile(r"^\s*(?:(?:Section|Article)\s+)?\d+(?:\.\d+)*[A-Za-z]?\.?\s+([A-Z][\w ,&'-]{0,60})$")
EFFECTING = re.compile(r"\b(?:is|are|shall be|will be|hereby)\s+(?:hereby\s+)?(?:amended|deleted|replaced|restated|"
                       r"modified|superseded|waived|terminated|revised|rescinded)\b", re.I)


def _lines(documents):
    """(document_id, start, end, text) for every non-empty line in the packet."""
    out = []
    for doc in documents:
        text = doc.get("text", "")
        pos = 0
        for raw in text.split("\n"):
            if raw.strip():
                out.append((doc["id"], pos, pos + len(raw), raw))
            pos += len(raw) + 1
    return out


def _mentions(text, name):
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", text, re.I) is not None


def _overlaps(line, ref):
    return (ref.get("document_id") == line[0] and ref.get("start", -1) < line[2] and ref.get("end", -1) > line[1])


def _section_label(text):
    match = re.match(r"\s*(?:(?:Section|Article|Clause|Paragraph)\s+)?(\d+(?:\.\d+)*[A-Za-z]?)[.):]?\s", text, re.I)
    return match.group(1) if match else None


def classify_amendments(documents, signals, *, dependency_refs=(), resolved_refs=(), unresolved_refs=(),
                        class_names=(), holder_names=()):
    """Classify every detected amendment provision.

    ``dependency_refs`` are ``(families, ref)`` pairs citing the statements
    that feed a conclusion. ``resolved_refs`` is the evidence of reconciled
    operative-term resolutions; ``unresolved_refs`` are ``(families, ref)``
    pairs for unresolved or conflicting resolutions.
    """
    lines = _lines(documents)
    # 1. Bounded dependency closure over provisions feeding a conclusion.
    tags = {}
    for line in lines:
        for families, ref in dependency_refs:
            if _overlaps(line, ref):
                tags.setdefault(line, set()).update(families)
        for name, families in CLASS_TERM_FAMILIES.items():
            if _mentions(line[3], name):
                tags.setdefault(line, set()).update(families)
    definitions = {}
    for line in lines:
        for match in DEFINES.finditer(line[3]):
            definitions.setdefault(match.group(1).casefold(), []).append(line)
    signal_lines = {l for l in lines for sig in signals
                    if l[0] == (sig.get("evidence") or {}).get("document_id")
                    and l[1] <= (sig.get("evidence") or {}).get("start", -1) <= l[2]}
    sections = {}
    for line in lines:
        label = _section_label(line[3])
        if line in signal_lines:
            continue  # an amendment of a section is not that section's body
        if label:
            sections.setdefault(label.casefold(), []).append(line)
    changed = True
    while changed:
        changed = False
        closure_text = [(l, tags[l]) for l in tags]
        for name, defs in definitions.items():
            refs = set()
            for l, t in closure_text:
                if _mentions(l[3], name) and l not in defs:
                    refs |= t
            for d in defs:
                if refs and not refs <= tags.get(d, set()):
                    tags.setdefault(d, set()).update(refs)
                    changed = True
        for l, t in closure_text:
            for label in SECTION_REF.findall(l[3]):
                for s in sections.get(label.casefold(), []):
                    if not t <= tags.get(s, set()):
                        tags.setdefault(s, set()).update(t)
                        changed = True
    # Names whose mention ties a provision to a dependency, with the
    # conclusion families that depend on them.
    name_tags = {n.casefold(): set(f) for n, f in CLASS_TERM_FAMILIES.items()}
    for name, defs in definitions.items():
        for d in defs:
            if d in tags:
                name_tags.setdefault(name, set()).update(tags[d])
    for cls in class_names:
        name_tags.setdefault(cls.casefold(), set()).update(PRICED)
        name_tags.setdefault(cls.casefold().removesuffix(" stock"), set()).update(PRICED)
    for holder in holder_names:
        if holder:
            name_tags.setdefault(holder.casefold(), set()).update(PRICED)
    dependency_names = set(name_tags)

    def dependent_mentions(text):
        return sorted(n for n in dependency_names if _mentions(text, n))

    def closure_tags_referencing(name):
        found = set()
        for l, t in tags.items():
            if _mentions(l[3], name):
                found |= t
        return found

    # 2. Group signals into amendment provisions (one per line).
    provisions = {}
    for signal in signals:
        ref = signal.get("evidence") or {}
        line = next((l for l in lines if l[0] == ref.get("document_id") and l[1] <= ref.get("start", -1) < l[2] + 1),
                    None)
        key = line or (ref.get("document_id"), ref.get("start"), ref.get("end"), "")
        provisions.setdefault(key, []).append(ref)

    out = []
    for line, refs in provisions.items():
        entry = {"document_id": line[0], "start": line[1], "end": line[2], "provision": line[3].strip()[:400],
                 "signals": refs}
        if not line[3]:
            out.append({**entry, "classification": "unresolved", "reason": "amendment_signal_not_located",
                        "affects": sorted(ALL)})
            continue
        hit = [set(f) for f, r in unresolved_refs if _overlaps(line, r)]
        if hit:
            out.append({**entry, "classification": "unresolved",
                        "reason": "operative_effect_unresolved_or_conflicts_with_model",
                        "affects": sorted(set().union(*hit))})
            continue
        if any(_overlaps(line, r) for r in resolved_refs):
            out.append({**entry, "classification": "resolved",
                        "basis": "cited by a reconciled operative-term resolution"})
            continue
        if line in tags:
            out.append({**entry, "classification": "unresolved",
                        "reason": "amendment_within_dependency_provision_without_resolution",
                        "affects": sorted(tags[line])})
            continue
        doc_lines = [l for l in lines if l[0] == line[0]]
        heading = HEADING.match(line[3])
        if (heading and len(heading.group(1).split()) <= 6 and not EFFECTING.search(line[3])
                and not dependent_mentions(line[3]) and doc_lines[-1] != line):
            out.append({**entry, "classification": "irrelevant",
                        "basis": "section heading naming the topic of the section that follows; it effects no change "
                                 "and the section body is classified separately"})
            continue
        if (INSTRUMENT_TITLE.fullmatch(line[3].strip()) and doc_lines[0] == line
                and any(RESTATEMENT.fullmatch(l[3].strip()) for l in doc_lines) and not dependent_mentions(line[3])):
            # Same rule as the resolver: the title is governed by this
            # document's supported restatement clause, resolved on its own.
            out.append({**entry, "classification": "resolved",
                        "basis": "instrument title governed by this document's supported restatement clause"})
            continue
        if PROCEDURAL.search(line[3]) and not EFFECTING.search(line[3]) and not dependent_mentions(line[3]):
            out.append({**entry, "classification": "irrelevant",
                        "basis": "procedural clause stating how amendments may be made; it effects no change"})
            continue
        # 3. Identify the target(s).
        targets = []
        own_quoted = [m.group(1) for m in QUOTED.finditer(line[3])]
        for term in dict.fromkeys(own_quoted):
            targets.append(("term", term, None))
        for label in dict.fromkeys(SECTION_REF.findall(line[3])):
            targets.append(("section", label, None))
        if CONTEXTUAL.search(line[3]):
            prior = [l for l in lines if l[0] == line[0] and l[2] < line[1]]
            if not prior:
                out.append({**entry, "classification": "unresolved", "reason": "contextual_target_not_found",
                            "affects": sorted(ALL)})
                continue
            antecedent = prior[-1]
            if antecedent in tags:
                out.append({**entry, "classification": "unresolved",
                            "reason": "amendment_targets_dependency_provision_without_resolution",
                            "target": {"kind": "contextual", "provision": antecedent[3].strip()[:400]},
                            "affects": sorted(tags[antecedent])})
                continue
            defined = [m.group(1) for m in DEFINES.finditer(antecedent[3])]
            label = _section_label(antecedent[3])
            if defined:
                targets += [("term", d, antecedent) for d in defined]
            elif label:
                targets.append(("section", label, antecedent))
            else:
                out.append({**entry, "classification": "unresolved", "reason": "contextual_target_identity_not_established",
                            "target": {"kind": "contextual", "provision": antecedent[3].strip()[:400]},
                            "affects": sorted(ALL)})
                continue
        if not targets:
            out.append({**entry, "classification": "unresolved", "reason": "amendment_target_not_identified",
                        "affects": sorted(ALL)})
            continue
        # 4. Each target must be located and independent of every dependency.
        verdicts = []
        for kind, name, antecedent in targets:
            if kind == "term":
                # The amendment cannot locate its own target: the original
                # definition must exist elsewhere in the packet.
                located = [d for d in definitions.get(name.casefold(), []) if d != line]
                if antecedent is not None:
                    located = [antecedent]
            else:
                located = [s for s in sections.get(name.casefold(), []) if s != line]
                if antecedent is not None:
                    located = [antecedent]
            reference = name if kind == "term" else f"Section {name}"
            target = {"kind": kind, "name": name,
                      "located": [{"document_id": l[0], "start": l[1], "end": l[2], "text": l[3].strip()[:400]}
                                  for l in located]}
            if kind == "term" and name.casefold() in dependency_names:
                verdicts.append(("unresolved", "amendment_targets_dependency_term_without_resolution", target,
                                 name_tags[name.casefold()] | closure_tags_referencing(name)))
                continue
            if not located:
                verdicts.append(("unresolved", "amendment_target_not_located", target, set(ALL)))
                continue
            if kind == "section" and len(located) != 1:
                verdicts.append(("unresolved", "amendment_target_section_ambiguous", target,
                                 set(ALL)))
                continue
            affected = set()
            for l in located:
                affected |= tags.get(l, set())
            affected |= closure_tags_referencing(name if kind == "term" else reference)
            mentioned = sorted(set(dependent_mentions(line[3])) | {m for l in located for m in dependent_mentions(l[3])})
            if affected:
                verdicts.append(("unresolved", "amendment_targets_dependency_provision_without_resolution", target,
                                 affected))
            elif mentioned:
                verdicts.append(("unresolved", "amendment_target_references_dependency", {**target, "references": mentioned},
                                 set().union(*(name_tags[m] for m in mentioned))))
            else:
                verdicts.append(("irrelevant", None, target, set()))
        bad = [v for v in verdicts if v[0] == "unresolved"]
        if bad:
            affects = sorted(set().union(*(v[3] for v in bad)))
            out.append({**entry, "classification": "unresolved", "reason": bad[0][1],
                        "target": bad[0][2], "affects": affects})
        else:
            out.append({**entry, "classification": "irrelevant", "targets": [v[2] for v in verdicts],
                        "basis": ("target identified and located; no provision in the bounded dependency closure "
                                  f"({len(tags)} provisions feeding issuance or capitalization) references it, and "
                                  "neither the target nor the amendment references a dependency")})
    return out


def withheld_scope(dispositions):
    """Conclusion families that unresolved amendments withhold."""
    scope = set()
    for item in dispositions:
        if item["classification"] == "unresolved":
            scope |= set(item["affects"])
    return scope
