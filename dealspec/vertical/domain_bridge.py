"""Bounded evidence-to-domain bridge. Trusted ingestion/review records are
server-side inputs, not provider assertions or proof of a signature's validity.
No automatic determination of legal effect or packet completeness.
"""
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from typing import Literal
from copy import deepcopy
import re
from .extraction import real_packet
from .entailment import EntailmentVerifier
from .coverage import KEYS_BY_ROLE, for_key
from .semantic import verify_reference
from .capitalization_evidence import bind_capitalization
from .resolution import all_evidence
from .pipeline import digest
from .runtime.financing import n, financing_round_from_valuation
from .runtime.stakeholder_waterfall import compare_scenarios, distributions
from .approval import reconcile

@dataclass(frozen=True)
class SourceRecord:
    document_version: str
    raw_sha256: str
    authenticity: Literal["authenticated", "synthetic", "source_provided_unverified"]
    authority: str
    role: str
    format: str

@dataclass(frozen=True)
class Scope:
    company: str
    financing_event: str
    security_class: str
    effective_date: str
    recorded_date: str

@dataclass(frozen=True)
class OperativeReview:
    review_id: str
    reviewer: str
    packet_fingerprint: str
    fact_fingerprint: str
    scope: Scope
    as_of: str
    known_at: str
    determination: Literal["operative", "unresolved"]
    interpretation: str
    dependencies: tuple[dict, ...]
    conditions: Literal["reviewed_none_or_satisfied", "unresolved"]
    exceptions: Literal["reviewed_none_or_resolved", "unresolved"]

def unresolved(reason):
    return {"status":"unresolved","reason":reason}

def _resolved_decimal(value):
    """Parse only the resolver's exact scalar value grammar into a rational."""
    if not isinstance(value,str):raise ValueError("resolved scalar required")
    match=re.fullmatch(r"(?:USD\s*)?\$?([0-9][0-9,]*(?:\.[0-9]+)?)(?:\s*(per share|x))?",value.strip(),re.I)
    if not match:raise ValueError("unsupported resolved scalar")
    return Fraction(match.group(1).replace(",","")),(match.group(2) or "").casefold()

def reviewed_operative_term(packet: "EvidencePacket", *, term, as_of, known_at, resolver_scope,
                            financial_scope, reviewer, review_id, interpretation,
                            decision, conditions_reviewed, exceptions_reviewed,
                            scope_evidence):
    """Re-run the PR #90 resolver and bind its textual result to a human review.

    The resolver remains the sole owner of cross-document text selection. This
    adapter adds a separately reviewed financial event/class scope and exact
    source evidence; it does not infer legal priority or event identity.
    """
    from .operative_terms import resolve
    if not isinstance(packet,EvidencePacket):return unresolved("evidence_packet_required")
    if not packet.source_ready:return unresolved("source_or_material_dependency_unresolved")
    if decision not in ("operative","unresolved"):return unresolved("operative_term_review_decision_required")
    if any(v is not True for v in (conditions_reviewed,exceptions_reviewed)):
        return unresolved("operative_term_conditions_or_exceptions_unreviewed")
    if not all(isinstance(v,str) and v.strip() for v in (reviewer,review_id,interpretation)):
        return unresolved("operative_term_review_identity_required")
    if not isinstance(resolver_scope,dict) or not isinstance(scope_evidence,list) or not scope_evidence:
        return unresolved("operative_term_scope_evidence_required")
    try:
        financial_scope=financial_scope if isinstance(financial_scope,Scope) else Scope(**financial_scope)
        if iso(financial_scope.effective_date)>iso(as_of) or iso(financial_scope.recorded_date)>iso(known_at):
            return unresolved("operative_term_not_visible_at_requested_time")
        # Do not rely on the resolver to infer financing-event scope from a
        # nearby line. Bind the model event/class to a cited scope provision.
        refs=[verify_reference(packet.documents,ref) for ref in scope_evidence]
        required=(financial_scope.company,financial_scope.financing_event,
                  financial_scope.security_class,financial_scope.effective_date,
                  financial_scope.recorded_date)
        # FA-F08: exact field values, never substrings ("Series-B" must not
        # bind a "Series-B-2" quote, nor "Acme" an "Acme Holdings" one).
        labels=("Company","Financing Event","Security Class","Effective Date","Recorded Date")
        def fields_of(quote):
            return {label:[m.group(1).strip().casefold() for m in
                           re.finditer(r"\b"+label+r"\s*:\s*([^;\n]+?)\s*(?:;|$)",quote,re.I|re.M)] for label in labels}
        def cited_context(ref):
            # A citation may start at the first value; include its label only.
            text=packet.documents[ref["document_id"]]["text"]
            before=text[max(0,ref["start"]-24):ref["start"]]
            label=re.search(r"Company\s*:\s*$",before,re.I)
            return (label.group(0) if label else "")+ref["quote"]
        bound=any(all(found[label]==[part.casefold()] for label,part in zip(labels,required))
                  for found in (fields_of(cited_context(ref)) for ref in refs))
        if not bound:return unresolved("financial_event_scope_not_bound_by_exact_source")
        queried=resolver_scope.get("security_class")
        if not isinstance(queried,str) or queried.casefold()!=financial_scope.security_class.casefold():
            return unresolved("resolver_scope_does_not_match_financial_class")
        result=resolve(packet.term_documents,term,as_of=as_of,scope=resolver_scope,known_at=known_at)
        resolved_class=(result.get("resolved_scope") or {}).get("security_class")
        if (result.get("status")=="validated_textual" and
                (not isinstance(resolved_class,str) or resolved_class.casefold()!=financial_scope.security_class.casefold())):
            return unresolved("resolved_term_scope_does_not_match_financial_class")
        if result.get("status")!="validated_textual":
            return {"status":"unresolved","reason":"operative_term_"+str(result.get("reason","unresolved")),
                    "review_status":"reviewed_unresolved","review_id":review_id,"reviewer":reviewer,
                    "financial_scope":vars(financial_scope),"operative_provision":result}
        if decision!="operative":
            return {"status":"unresolved","reason":"operative_term_review_left_unresolved",
                    "review_status":"reviewed_unresolved","review_id":review_id,"reviewer":reviewer,
                    "financial_scope":vars(financial_scope),"operative_provision":result,
                    "interpretation":interpretation,"conditions_reviewed":conditions_reviewed,
                    "exceptions_reviewed":exceptions_reviewed}
        amount,suffix=_resolved_decimal(result.get("value"))
        key=term.casefold()
        if key in ("liquidation multiple","liquidation preference multiple","preference multiple"):
            domain_key="liquidation_multiple"
            if suffix not in ("","x"):return unresolved("unsupported_liquidation_multiple_unit")
            units="multiple"
        elif key in ("original issue price","original purchase price","conversion price","purchase price per share","price per share"):
            domain_key="conversion_price" if key=="conversion price" else "original_price"
            if suffix not in ("","per share"):return unresolved("unsupported_issue_price_unit")
            units="USD/share"
        elif key in ("aggregate purchase price","aggregate cash consideration","cash consideration"):
            domain_key="cash"
            if suffix:return unresolved("unsupported_cash_unit")
            units="USD"
        elif key in ("shares","shares issued","aggregate shares issued"):
            domain_key="shares"
            if suffix or amount.denominator!=1:return unresolved("unsupported_share_quantity")
            units="shares"
        else:
            return unresolved("resolved_term_has_no_financial_domain_mapping")
        all_refs=[]
        for ref in (result.get("evidence",[])+result.get("historical_provisions",[])+
                    result.get("future_changes_not_applied",[])+
                    [x.get("evidence") for x in result.get("amendment_history",[]) if x.get("evidence")]):
            verified=verify_reference(packet.documents,ref)
            if verified not in all_refs:all_refs.append(verified)
        provenance=packet.provenance(all_refs)
        scope_provenance=packet.provenance(refs)
        return {"status":"review_bound_term","key":domain_key,"amount":str(amount),
                "units":units,"currency":"USD","scope":vars(financial_scope),
                "resolver_query":{"term":term,"as_of":as_of,"known_at":known_at,
                                  "scope":resolver_scope},
                "operative_provision":result,"source_verification":"supported",
                "operative_determination":"human_reviewed_not_automatically_established",
                "review_status":"reviewed_operative","review_id":review_id,
                "reviewer":reviewer,"interpretation":interpretation,
                "conditions":"reviewed_none_or_satisfied","exceptions":"reviewed_none_or_resolved",
                "scope_provenance":scope_provenance,"provenance":provenance,
                "packet_fingerprint":packet.fingerprint,
                "source_versions":packet.source_versions,
                "transformation":"exact rational from resolver-supported scalar; no inferred conversion"}
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):
        return unresolved("invalid_or_stale_operative_term_review")

def capitalization_term_disposition(capitalization_value, term):
    """How a capitalization statement relates to the reviewed operative term.

    ``consistent``: equal values. ``superseded``: the statement equals a value
    the resolver records as superseded by an applied, dated amendment of the
    same term (an explained stale summary; the operative term governs and the
    staleness is disclosed). ``conflict``: any other difference, which is an
    unexplained contradiction between sources and must withhold.
    """
    cap = n(capitalization_value, "capitalization value", True)
    if cap == n(term["amount"], "operative value", True):
        return "consistent"
    op = term.get("operative_provision") or {}
    superseded = []
    if op.get("status") == "validated_textual" and op.get("amendment_effective_date"):
        superseded.append(op.get("historical_definition_value"))
        superseded += [h.get("value") for h in op.get("amendment_history", []) if not h.get("selected_as_of")]
    for value in superseded:
        try:
            if _resolved_decimal(value)[0] == cap:
                return "superseded"
        except (ValueError, TypeError):
            continue
    return "conflict"


def _term_scope(reviewed):
    if isinstance(reviewed,dict):
        scope=reviewed.get("scope") or reviewed.get("financial_scope")
        if isinstance(scope,dict):return Scope(**scope)
    return reviewed[1].scope

def _normalize_reviewed_term(packet,key,reviewed,as_of,known_at):
    if isinstance(reviewed,dict):
        if reviewed.get("status")=="unresolved":return reviewed
        if (reviewed.get("status")!="review_bound_term" or reviewed.get("key")!=key or
                reviewed.get("packet_fingerprint")!=packet.fingerprint or
                reviewed.get("review_status")!="reviewed_operative" or
                reviewed.get("resolver_query",{}).get("as_of")!=as_of or
                date.fromisoformat(reviewed["scope"]["effective_date"])>date.fromisoformat(as_of) or
                date.fromisoformat(reviewed["scope"]["recorded_date"])>date.fromisoformat(reviewed["resolver_query"]["known_at"]) or
                reviewed.get("operative_provision",{}).get("status")!="validated_textual"):
            return unresolved("reviewed_operative_term_missing_stale_or_unresolved")
        return reviewed
    fact_id,review=reviewed
    return packet.normalize(key,fact_id,review.scope,review,as_of=as_of,known_at=known_at)


def iso(s):
    if not isinstance(s,str) or date.fromisoformat(s).isoformat()!=s:raise ValueError("invalid date")
    return s

# FA-F04: an aggregate quantity or amount is class-wide only when nothing in
# the sentence that states it limits it to a purchaser, a closing/tranche, an
# option or a maximum. Recognizable qualifiers veto; they never prove scope.
_SCOPE_HEADER = re.compile(r"^\s*Company:[^;]*;\s*Financing Event:[^;]*;\s*Security Class:[^;]*;\s*[^;]*;\s*"
                           r"Effective Date:[^;]*;\s*Recorded Date:[^;]*;\s*", re.I)
_PARTIAL_QUALIFIERS = (
    ("holder_specific", re.compile(
        # Fixed phrases match in any case ("Each Purchaser", "Payable By");
        # only the named-holder alternative relies on capitalization.
        r"(?i:\b(?:payable by|paid by|purchased by|subscribed by|issued to|sold to|for the account of|allocated to|"
        r"allocation to|of which|portion|respectively|only|each purchaser|each investor|each holder)\b)"
        r"|\b(?:[Bb]y|[Ff]or|[Tt]o|[Ff]rom)\s+(?!(?i:the\s+Company|the\s+Purchasers)\b|USD\b|Series\b)(?:[Tt]he\s+)?[A-Z][\w&.'-]*"
        r"|(?i:\b(?:purchases|shall\s+purchase|will\s+purchase|agrees?\s+to\s+purchase|subscribes?(?:\s+for)?|"
        r"shall\s+subscribe|shall\s+pay|will\s+pay|pays)\b)")),
    ("tranche_or_closing_specific", re.compile(
        r"\b(?:initial|first|second|third|subsequent|additional|milestone|later)\s+closing\b|\btranches?\b|"
        r"\bat\s+(?:the|each|any|a)\s+(?:\w+\s+)?closing\b|\bclosings\b", re.I)),
    ("optional_or_maximum", re.compile(
        r"\bmay\b|\bup\s+to\b|\bnot\s+to\s+exceed\b|\bmaximum\b|\bat\s+least\b|\bauthori[sz]ed\s+to\s+issue\b|"
        r"\breserved\b|\bif\b|\bsubject\s+to\b|\bunless\b", re.I)),
)


def aggregate_scope_qualifier(fact):
    """Return the first partial-scope qualifier in the sentence stating ``fact``."""
    for provision in fact.get("provision_evidence") or []:
        quote = provision.get("quote") or ""
        for anchor in fact.get("evidence") or []:
            if anchor.get("document_id") != provision.get("document_id"):
                continue
            offset = anchor.get("start", 0) - provision.get("start", 0)
            if not 0 <= offset <= len(quote):
                continue
            begin = max((m.end() for m in re.finditer(r"\.(?=\s|$)|\n", quote[:offset])), default=0)
            stop = re.search(r"\.(?=\s|$)|\n", quote[offset:])
            sentence = _SCOPE_HEADER.sub("", quote[begin:offset + stop.start() if stop else len(quote)])
            for name, pattern in _PARTIAL_QUALIFIERS:
                found = pattern.search(sentence)
                if found:
                    return {"qualifier": name, "text": found.group(0), "sentence": sentence.strip()[:300]}
    return None


_HEADER_FIELD = {"company": re.compile(r"\bCompany:\s*([^;\n]+);", re.I),
                 "financing_event": re.compile(r"\bFinancing Event:\s*([^;\n]+);", re.I),
                 "security_class": re.compile(r"\bSecurity Class:\s*([^;\n]+);", re.I)}


def unextracted_role_conflicts(documents, key, scope, amount):
    """FA-F09: statements of an issuance term in roles the extractor skips.

    Extraction is role-gated, so a side letter, notice or other document that
    states a different price, quantity or aggregate for the same company,
    round and class is otherwise invisible. Any such differing statement is a
    veto. Only an explicit scope header naming a different company, round or
    class excludes a document; an unlabelled document is in scope.
    """
    from .extraction import RULES, _numeric
    roles, patterns = RULES[key]
    out = []
    for document in documents.values():
        if document.get("role") in roles or document.get("projection_state") != "available":
            continue
        text = document.get("text", "")
        if any((m := rx.search(text)) and m.group(1).strip().casefold() != getattr(scope, field).casefold()
               for field, rx in _HEADER_FIELD.items()):
            continue
        for pattern in patterns:
            for m in re.finditer(pattern, text, re.I):
                value = _numeric(m.group("value"), key)
                try:
                    differs = value is None or n(value, key, True) != amount
                except (TypeError, ValueError, ArithmeticError):
                    differs = True
                if differs:
                    out.append({"document_id": document["id"], "role": document.get("role"),
                                "quote": text[max(0, m.start() - 40):m.end() + 40], "value": value})
    return out


# FA-F05: an economic term can be changed outside the definition grammar the
# resolver understands (a side letter, a "notwithstanding" clause, a
# holder-specific preference). Such a statement is never applied and never
# ignored: it withholds the waterfall until a human resolves it.
_ECONOMIC_SUBJECT = re.compile(
    r"\b(?:liquidation\s+preference|preference\s+amount|preference\s+multiple|liquidation\s+multiple|"
    r"participat\w*|conversion\s+(?:price|ratio|rate)|seniority|rank\w*\s+(?:senior|junior|pari\s+passu)|"
    r"pari\s+passu|original\s+issue\s+price|liquidation\s+(?:amount|payment|distribution)s?)\b", re.I)
_OVERRIDE_CUE = re.compile(
    r"\b(?:notwithstanding|in\s+lieu\s+of|instead\s+of|override\w*|supersed\w*|prevail\w*|"
    r"shall\s+(?:instead\s+)?(?:equal|be\s+equal\s+to|be\s+increased|be\s+reduced)|"
    r"most\s+favou?red|side\s+letter|waive[sd]?|waiver)\b"
    r"|\b(?:applicable\s+to|with\s+respect\s+to|held\s+by|for\s+the\s+benefit\s+of)\s+[A-Z][\w&.-]*(?:\s+[A-Z][\w&.-]*)*['’]s\b",
    re.I)


def economic_override_statements(documents, scope):
    """Sentences outside the term grammar that purport to change economics."""
    from .operative_terms import TERM_PREFIX, TERM_ACTION, INCORPORATION
    out = []
    for document in documents.values():
        text = document.get("text", "")
        if any((m := rx.search(text)) and m.group(1).strip().casefold() != str(scope.get(field, "")).casefold()
               for field, rx in _HEADER_FIELD.items() if field == "company"):
            continue
        for line in text.splitlines():
            if TERM_PREFIX.fullmatch(line) or TERM_ACTION.fullmatch(line) or INCORPORATION.fullmatch(line):
                continue  # governed by the operative-term resolver
            for sentence in re.split(r"(?<=[.;])\s+", line):
                if _ECONOMIC_SUBJECT.search(sentence) and _OVERRIDE_CUE.search(sentence):
                    out.append({"document_id": document["id"], "role": document.get("role"),
                                "statement": sentence.strip()[:300],
                                "reason": "economic_term_override_outside_operative_grammar"})
    return out


def _same_projection(a, b):
    # Offsets are only comparable within one projection (source text vs a
    # reviewed document's review projection).
    pa, pb = a.get("projection_sha256"), b.get("projection_sha256")
    return pa is None or pb is None or pa == pb


def _overlaps(a, b):
    return (a.get("document_id") == b.get("document_id") and a.get("section_id") == b.get("section_id")
            and _same_projection(a, b)
            and a.get("start", 0) < b.get("end", 0) and b.get("start", 0) < a.get("end", 0))


def _contains(outer, inner):
    return (outer.get("document_id") == inner.get("document_id") and outer.get("section_id") == inner.get("section_id")
            and outer.get("start", 0) <= inner.get("start", 0) and inner.get("end", 0) <= outer.get("end", 0))


def _restates_amount(ref, documents, scope, amount):
    quote = ref.get("quote") or ""
    header = _HEADER_FIELD["security_class"].search(documents.get(ref.get("document_id"), {}).get("text", ""))
    class_name = re.sub(r"\s+stock$", "", scope.security_class.casefold().strip())
    names_class = (class_name in re.sub(r"\s+", " ", quote.casefold()) or
                   bool(header and header.group(1).strip().casefold() == scope.security_class.casefold()))
    if not names_class:
        return False
    body = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", " ", _SCOPE_HEADER.sub("", quote))
    for m in re.finditer(r"(?<![\w.-])[0-9][0-9,]*(?:\.[0-9]+)?(?![\w-])", body):
        try:
            if Fraction(m.group(0).replace(",", "")) == amount:
                return True
        except (ValueError, ZeroDivisionError):
            continue
    return False


class EvidencePacket:
    """Reingest raw bytes, not client-supplied projections or fact objects.

    The trusted source registry must contain every expected packet document;
    completeness and authenticity are human assertions, not inferred from hashes.
    """
    def __init__(self,raw,registry: dict[str,SourceRecord],*,reviews=None,reviewed_positions=None,
                 snapshot_id=None,issuance_projection_exemptions=None):
        self._report=real_packet(raw,reviews=reviews)
        self._docs={d["id"]:d for d in self._report["documents"]}
        self._registry=deepcopy(registry)
        # A review-only table document stays in the packet and the registry.
        # It is consumable for its reviewed positions only when the operator's
        # record validates against this exact ingestion (snapshot, hashes,
        # candidate ids, re-verified cell spans) and its whole review text has
        # no amendment or definition cue. Anything else blocks as before.
        self._reviewed={};self.review_refusals=[]
        self._issuance_projection_exemptions=frozenset(issuance_projection_exemptions or ())
        from .reviewed_positions import validate_reviewed_positions
        for record in reviewed_positions or ():
            checked=validate_reviewed_positions({**self._report,"snapshot_id":snapshot_id},record)
            if checked["status"]!="reviewed" or checked["document_id"] in self._reviewed:
                self.review_refusals.append(checked.get("reason") or "duplicate_reviewed_document")
            elif self._docs[checked["document_id"]]["projection_state"]=="available":
                self.review_refusals.append("reviewed_positions_only_for_review_only_documents")
            else:
                self._reviewed[checked["document_id"]]=checked
        self._ready=(set(registry)==set(self._docs) and bool(registry) and not self.review_refusals and
             all(isinstance(r,SourceRecord) and r.document_version and r.authority and
                r.authenticity in ("synthetic","authenticated","source_provided_unverified") and
                 r.raw_sha256==self._docs[k]["raw_sha256"] and r.role==self._docs[k]["role"] and
                 r.format==self._docs[k]["format"] and
                 (self._docs[k]["projection_state"]=="available" or k in self._reviewed or
                  k in self._issuance_projection_exemptions)
                 for k,r in registry.items()))
        self._fingerprint=digest({"snapshot":self._report["snapshot_id"],"registry":
            {k:vars(v) for k,v in sorted(registry.items())},
            **({"reviewed_positions":{k:digest(v) for k,v in sorted(self._reviewed.items())}} if self._reviewed else {})})

    @property
    def reviewed_positions(self):return deepcopy(self._reviewed)

    @property
    def term_documents(self):
        """Documents that can state operative terms: all except clean reviewed table documents."""
        return [deepcopy(d) for k,d in self._docs.items() if k not in self._reviewed]

    def _scan_available(self):
        r=self._report["resolution"]
        if r["amendment_context"]["scan_available"]:return True
        if not self._reviewed and not self._issuance_projection_exemptions:return False
        from .extraction import _diagnostics
        # Every other document was scanned in full; reviewed documents were
        # scanned by the review validator over their whole review text.
        return all(k in self._reviewed or k in self._issuance_projection_exemptions or
                   (d["projection_state"]=="available" and not _diagnostics(d)["truncated"])
                   for k,d in self._docs.items())

    def review_provenance(self, refs):
        """Provenance for citations into a reviewed document's review projection."""
        from .reviewed_positions import LABEL
        result=[]
        for e in refs:
            d=self._docs.get(e.get("document_id")) if isinstance(e,dict) else None
            v=self._reviewed.get(d["id"]) if d else None
            text=(d or {}).get("review_projection",{}).get("text") or ""
            if (v is None or e.get("raw_sha256")!=d["raw_sha256"] or e.get("projection_sha256")!=v["projection_sha256"]
                    or type(e.get("start")) is not int or type(e.get("end")) is not int
                    or not 0<=e["start"]<e["end"]<=len(text) or text[e["start"]:e["end"]]!=e.get("quote")):
                raise ValueError("invalid_reviewed_position_evidence")
            r=self._registry[d["id"]]
            result.append({"reference":deepcopy(e),"document_version":r.document_version,
                "projection_method":d["review_projection"].get("method"),"source_location":d["review_projection"].get("source_location"),
                "projection_offset_units":d["projection_offset_units"],"evidence_state":LABEL,
                "reviewer":v["reviewer"],"reviewed_at":v["reviewed_at"],
                "authenticity":r.authenticity,"authentication_authority":r.authority})
        return result

    @property
    def fingerprint(self):return self._fingerprint

    @property
    def source_ready(self):
        r=self._report["resolution"]
        return (self._ready and self._scan_available() and
                not r["amendment_signals_truncated"] and
                not any(x["state"]=="unresolved" for x in r["references"]) and
                not self._report["packet_completeness"]["attachment_references_not_located_in_source_document"])

    @property
    def assurance_ready(self):
        return self.source_ready and not self._report["resolution"]["amendment_signals"]

    def provenance(self, refs):
        result=[]
        for e in refs:
            e=verify_reference(self._docs,e);d=self._docs[e["document_id"]];r=self._registry[d["id"]]
            result.append({"reference":e,"document_version":r.document_version,
                "projection_method":d["projection_method"],"source_location":d["source_location"],
                "projection_offset_units":d["projection_offset_units"],
                "authenticity":r.authenticity,"authentication_authority":r.authority})
        return result

    @property
    def documents(self):return deepcopy(self._docs)

    @property
    def facts(self):return deepcopy(self._report["resolution"]["mentions"])

    @property
    def amendment_signals(self):return deepcopy(self._report["resolution"]["amendment_signals"])

    @property
    def source_versions(self):
        return {k:v.document_version for k,v in sorted(self._registry.items())}

    def normalize(self, key, fact_id, scope: Scope, review: OperativeReview, *, as_of, known_at):
        """Only narrow class-level operative terms enter this bridge."""
        if key not in ("liquidation_multiple","original_issue_price","price","shares","cash"):
            return unresolved("unsupported_domain_term")
        if not self.source_ready:return unresolved("source_or_material_dependency_unresolved")
        if not isinstance(review,OperativeReview) or not isinstance(scope,Scope):
            return unresolved("trusted_operative_review_required")
        if (review.packet_fingerprint!=self.fingerprint or review.scope!=scope or
            review.as_of!=as_of or review.known_at!=known_at or
            review.determination!="operative" or not review.reviewer or not review.review_id or
            not review.interpretation or review.conditions!="reviewed_none_or_satisfied" or
            review.exceptions!="reviewed_none_or_resolved"):
            return unresolved("operative_review_missing_stale_or_unresolved")
        try:
            if iso(scope.effective_date)>iso(as_of) or iso(scope.recorded_date)>iso(known_at):
                return unresolved("fact_not_visible_at_requested_time")
            matches=[m for m in self._report["resolution"]["mentions"] if m["id"]==fact_id]
            if len(matches)!=1:return unresolved("source_fact_missing")
            m=matches[0];i=m["identity"]
            if (m["resolved_fingerprint"]!=review.fact_fingerprint or m["state"]!="source_statement" or
                m.get("semantic_provenance") or i["key"]!=key or i["status"]!="executed" or
                any(not v or i.get(k)!=v for k,v in vars(scope).items())):
                return unresolved("unverified_fact_or_incompatible_scope")
            if i.get("holder") is not None:return unresolved("holder_specific_term_not_class_wide")
            if key in ("shares","cash"):
                qualifier=aggregate_scope_qualifier(m)
                if qualifier:
                    return {**unresolved("possible_partial_or_holder_specific_issuance"),"qualifier":qualifier}
            if key in ("original_issue_price","price","cash") and i["currency"]!="USD":
                return unresolved("unsupported_or_unknown_currency")
            assessment=EntailmentVerifier(self._docs,self._report["resolution"]).assess(m)
            if assessment["outcome"]!="supported":return unresolved("source_entailment_"+assessment["outcome"])
            refs=[verify_reference(self._docs,e) for e in all_evidence(m)]
            # A competing unextracted provision can occur in a different
            # applicable document. A lexical scan is a veto, not proof that
            # the entire packet is complete.
            for document in self._docs.values():
                if key in KEYS_BY_ROLE.get(document["role"], ()) and for_key(
                        self._report["resolution"], document["id"], key)["state"]!="no_detected_gap":
                    return unresolved("packet_competing_coverage_gap")
            if key in ("price","shares","cash"):
                outside=unextracted_role_conflicts(self._docs,key,scope,n(i["amount"],key,True))
                if outside:
                    return {**unresolved("competing_statement_in_unextracted_role"),"conflicts":outside[:8]}
            # An unknown same-key scope may be competing; only clearly different
            # company, round or class can be ignored. Review cannot override it.
            corroborating=[]
            for other in self._report["resolution"]["mentions"]:
                if other["id"]==m["id"] or other["identity"]["key"]!=key:continue
                j=other["identity"]
                if any(j.get(k) and j[k].casefold()!=getattr(scope,k).casefold()
                       for k in ("company","financing_event","security_class")):continue
                # A statement in another document with an identical scope,
                # status, currency, units and amount corroborates; it is not
                # chosen between. Anything less than identical stays competing.
                if (key in CORROBORABLE_KEYS and other["state"]=="source_statement"
                        and not other.get("semantic_provenance") and not other.get("conflicting_qualifiers")
                        and j.get("document_id")!=i["document_id"] and j.get("status")=="executed"
                        and j.get("holder") is None
                        and all(j.get(k)==v for k,v in vars(scope).items())
                        and j.get("currency")==i.get("currency") and j.get("units")==i.get("units")
                        and n(j["amount"],key,True)==n(i["amount"],key,True)):
                    corroborating.append(other);continue
                return unresolved("competing_or_unresolved_occurrence")
            for other in corroborating:
                # Each corroborating statement must pass the same source checks.
                if EntailmentVerifier(self._docs,self._report["resolution"]).assess(other)["outcome"]!="supported":
                    return unresolved("corroborating_statement_not_source_supported")
            if not isinstance(review.dependencies,tuple) or not review.dependencies:
                return unresolved("dependency_review_required")
            dependencies=[verify_reference(self._docs,e) for e in review.dependencies]
            # AI-04: dependency evidence must bear on this fact. A reference
            # either lies within the provision that states it, or itself
            # restates the same amount for the same class. An unrelated memo
            # or a one-word quote is not provenance.
            provisions=m.get("provision_evidence") or m["evidence"]
            if key in ("price","shares","cash") and any(not (any(_overlaps(d,p) for p in provisions) or
                        _restates_amount(d,self._docs,scope,n(i["amount"],key,True))) for d in dependencies):
                return unresolved("dependency_evidence_does_not_support_fact")
            amount=n(i["amount"],key,True)
            if key=="shares" and (i["units"]!="shares" or amount.denominator!=1):
                return unresolved("fractional_or_unknown_share_quantity")
        except (ValueError,KeyError,TypeError,AttributeError):
            return unresolved("invalid_or_stale_evidence")
        provenance=self.provenance(refs+dependencies)
        corroboration=[{"document_id":o["identity"]["document_id"],"mention_id":o["id"],
                        "provenance":self.provenance(all_evidence(o))} for o in corroborating]
        return {"status":"review_bound_term","key":key,"amount":str(amount),"units":i["units"],
                **({"corroborating_statements":corroboration} if corroboration else {}),
                "currency":i["currency"],"scope":vars(scope),"source_verification":"supported",
                "operative_determination":"human_reviewed_not_automatically_established",
                "review_id":review.review_id,"reviewer":review.reviewer,"interpretation":review.interpretation,
                "conditions":review.conditions,"exceptions":review.exceptions,
                "dependency_evidence":dependencies,"provenance":provenance,
                "packet_fingerprint":self.fingerprint,"fact_fingerprint":review.fact_fingerprint,
                "transformation":"canonical exact rational; no inferred conversion"}

@dataclass(frozen=True)
class ModelReview:
    review_id: str
    reviewer: str
    packet_fingerprint: str
    model_fingerprint: str
    evidence: tuple[dict,...]

def preference_impact(packet: EvidencePacket, fact_id=None, scope: Scope=None, review: OperativeReview=None,
                      *, as_of, known_at, approval_scope, approvals, policy,
                      approved_model, holdings, exits, affected_holder, model_review: ModelReview,
                      model_input_evidence=None, exit_scenarios=None,
                      prebound_term=None):
    """Evaluate one reviewed preference change using a reviewed base model.

    Remaining capitalization, elections and exit proceeds are explicit
    assumptions, not independently extracted legal terms. Never accept an
    arbitrary proposed model: derive it by changing exactly one class multiple.
    """
    if prebound_term is None:
        term=packet.normalize("liquidation_multiple",fact_id,scope,review,as_of=as_of,known_at=known_at)
    else:
        scope=scope or Scope(**prebound_term.get("scope",{}))
        term=_normalize_reviewed_term(packet,"liquidation_multiple",prebound_term,as_of,known_at)
        if term.get("status")=="review_bound_term" and term.get("scope")!=vars(scope):
            return unresolved("resolved_preference_scope_mismatch")
    if term["status"]!="review_bound_term":return term
    docs=packet.documents
    try:
        if (not isinstance(model_review,ModelReview) or not model_review.review_id or not model_review.reviewer or
            model_review.packet_fingerprint!=packet.fingerprint or not model_review.evidence or
            model_review.model_fingerprint!=digest({"model":approved_model,"holdings":holdings,
                "approval_scope":approval_scope,"approvals":approvals,"policy":policy})):
            return unresolved("reviewed_model_missing_or_stale")
        # A model review cites the capitalization it reviewed. With a reviewed
        # capitalization table those citations are review-projection cells,
        # verified against the review projection (not the source projection).
        reviewed_docs=set(packet.reviewed_positions or ())
        def verify_model_ref(e):
            if isinstance(e,dict) and e.get("document_id") in reviewed_docs:
                try:
                    packet.review_provenance([e])
                    return dict(e),True
                except ValueError:
                    pass
            return verify_reference(docs,e),False
        verified=[verify_model_ref(e) for e in model_review.evidence]
        model_refs=[r for r,_ in verified]
        model_provenance=lambda: (packet.provenance([r for r,cell in verified if not cell])+
                                  packet.review_provenance([r for r,cell in verified if cell]))
        overrides=economic_override_statements(docs,vars(scope))
        if overrides:
            return {"status":"unresolved","reason":"economic_term_override_unresolved","term":term,"conflicts":overrides[:8]}
        if approval_scope["company_id"]!=scope.company or approval_scope["financing_event_id"]!=scope.financing_event:
            return unresolved("approval_scope_mismatch")
        if not any(e["document_id"]!=term["provenance"][0]["reference"]["document_id"] for e in model_refs):
            return unresolved("independent_model_evidence_required")
        proposed=deepcopy(approved_model)
        classes=[x for x in proposed["preferred"] if x["id"]==scope.security_class]
        if len(classes)!=1:return unresolved("model_class_not_unique")
        # The model row is the capitalization statement. For an uploaded
        # (source-bound) analysis it must agree with the operative term; the
        # approved baseline comes from the approval record, never from the
        # capitalization row, so a contradicting source cannot be overwritten.
        model_multiple=n(classes[0]["preference_multiple"],"model multiple",True)
        if (model_input_evidence is not None and
                capitalization_term_disposition(classes[0]["preference_multiple"],term)=="conflict"):
            return {"status":"unresolved","reason":"capitalization_source_conflicts_with_operative_term",
                    "term":term,"conflict":{"path":f"preferred.{scope.security_class}.preference_multiple",
                    "capitalization_value":str(model_multiple),"operative_value":term["amount"]}}
        classes[0]["preference_multiple"]=term["amount"]
        observed={"liquidation_multiple":{"scope":approval_scope,"value":term["amount"],
                   "evidence":term["provenance"][0]["reference"],"review_status":"reviewed",
                   "security_class":scope.security_class}}
        decision=reconcile(approval_scope,approvals,observed,docs,as_of=as_of,known_at=known_at,policy=policy)
        checks=[c for c in decision["checks"] if c["term"]=="liquidation_multiple"]
        if (len(checks)!=1 or checks[0]["state"] not in ("match","mismatch") or
            checks[0].get("approved_security_class")!=scope.security_class or
            checks[0]["approved_min"] is None or
            n(checks[0]["approved_min"],"approved min")!=n(checks[0]["approved_max"],"approved max")):
            return unresolved("approval_baseline_not_established")
        approved_value=n(checks[0]["approved_min"],"approved min")
        baseline=deepcopy(approved_model)
        next(x for x in baseline["preferred"] if x["id"]==scope.security_class)["preference_multiple"]=str(approved_value)
        # Direct calls can still model stipulations. Uploaded analyses always
        # supply the path evidence list and must pass it before either payout.
        scenarios = None
        if model_input_evidence is not None:
            scenarios = reviewed_waterfall_scenarios(
                packet, approved_model, holdings, exit_scenarios, model_input_evidence,
                term, reviewed=model_refs, as_of=as_of, known_at=known_at)
            if scenarios["status"] != "conditional_waterfall_scenarios":
                return {"status": "unresolved", "reason": scenarios["reason"],
                        "term": term, "waterfall_scenarios": scenarios}
            # AI-04: the model review must cite the capitalization it reviewed;
            # every other citation must be an approval anchor it relied on.
            cap_refs=[r for item in model_input_evidence for r in (item.get("evidence") or [])]
            approval_refs=[t.get("evidence") for a in approvals or [] for t in (a.get("terms") or {}).values()
                           if isinstance(t,dict) and isinstance(t.get("evidence"),dict)]
            if (not any(_overlaps(r,c) for r in model_refs for c in cap_refs) or
                    any(not any(_overlaps(r,c) for c in cap_refs+approval_refs) for r in model_refs)):
                return unresolved("model_review_evidence_does_not_cite_capitalization")
        outcome=compare_scenarios(baseline,proposed,holdings,holdings,exits,affected_holder)
        if outcome["status"]!="modeled":return unresolved("waterfall_incomplete")
        return {"status":"conditional_evidence_backed_calculation","term":term,"approval":decision,
                **({"waterfall_scenarios": scenarios} if scenarios is not None else {}),
                "economic_impact":outcome,"model_review_id":model_review.review_id,
                "model_reviewer":model_review.reviewer,"model_evidence":model_provenance(),
                "limitations":"Reviewed base model and human legal determinations are trusted stipulations, not independently established legal conclusions or realized losses."}
    except (ValueError,KeyError,TypeError,ArithmeticError):
        return unresolved("invalid_approval_or_model")



def reviewed_waterfall_scenarios(packet: EvidencePacket, model, holdings, exits,
                                 model_input_evidence, preference_term, *, reviewed=(), as_of=None, known_at=None):
    """Run the existing exact waterfall for explicit reviewed exit proceeds.

    Every capitalization, class-term and ownership input must have a separately
    identified exact citation from an uploaded document. Evidence remains a
    human-reviewed assumption; citations do not prove legal effect.
    """
    try:
        if not isinstance(exits, list) or not 1 <= len(exits) <= 100:
            return unresolved("explicit_bounded_exit_scenarios_required")
        if not isinstance(model, dict) or model.get("kind") != "waterfall":
            return unresolved("explicit_waterfall_capitalization_required")
        if (preference_term.get("status") != "review_bound_term" or
                preference_term.get("packet_fingerprint") != packet.fingerprint):
            return unresolved("reviewed_preference_required")
        if packet.reviewed_positions:
            from .reviewed_capitalization import bind_reviewed_capitalization
            bindings = bind_reviewed_capitalization(packet, model, holdings, model_input_evidence,
                                                    as_of=as_of, known_at=known_at,
                                                    scope=preference_term["scope"])
        else:
            bindings = bind_capitalization(packet, model, holdings, model_input_evidence,
                                           preference_term, reviewed)
        if bindings["status"] != "bound":
            return bindings
        overrides = economic_override_statements(packet.documents, preference_term["scope"])
        if overrides:
            return {"status": "unresolved", "reason": "economic_term_override_unresolved", "conflicts": overrides[:8]}
        current = deepcopy(model)
        matching = [row for row in current["preferred"] if row["id"] == preference_term["scope"]["security_class"]]
        if len(matching) != 1:
            return unresolved("preference_class_not_unique_in_capitalization")
        disposition = capitalization_term_disposition(matching[0]["preference_multiple"], preference_term)
        if disposition == "conflict":
            return {"status": "unresolved", "reason": "capitalization_source_conflicts_with_operative_term",
                    "conflict": {"path": f"preferred.{matching[0]['id']}.preference_multiple",
                                 "capitalization_value": matching[0]["preference_multiple"],
                                 "operative_value": preference_term["amount"]}}
        stale_statements = ([{"path": f"preferred.{matching[0]['id']}.preference_multiple",
                              "capitalization_value": matching[0]["preference_multiple"],
                              "operative_value": preference_term["amount"],
                              "disposition": "capitalization_statement_states_superseded_value"}]
                            if disposition == "superseded" else [])
        matching[0]["preference_multiple"] = preference_term["amount"]
        scenarios = []
        for exit_value in exits:
            request = {**current, "net_proceeds": str(n(exit_value, "net proceeds"))}
            outcome = distributions(request, holdings)
            if outcome.get("status") not in ("modeled", "modeled_range"):
                return unresolved("waterfall_or_holder_allocation_unresolved_at_exit")
            scenarios.append({"net_proceeds": request["net_proceeds"], "distribution": outcome})
        return {"status": "conditional_waterfall_scenarios", "scenarios": scenarios,
                "reviewed_model": current, "reviewed_holdings": holdings,
                "model_input_evidence": bindings["model_input_evidence"],
                "supporting_statements": bindings["supporting_statements"],
                "superseded_capitalization_statements": stale_statements,
                **({"capitalization_review_timing": bindings["review_timing"]} if "review_timing" in bindings else {}),
                "preference_evidence": preference_term["provenance"],
                "limitations": "Exact conditional distributions use operator-reviewed, source-cited capitalization and ownership assumptions. Citations do not establish packet completeness, operative legal effect, conversion election, closing, or realized proceeds."}
    except (KeyError, TypeError, ValueError, ArithmeticError, AttributeError):
        return unresolved("invalid_or_unsupported_waterfall_inputs")



CORROBORABLE_KEYS=("price","shares","cash")


def issuance_reconciliation(packet: EvidencePacket, reviewed_terms, *, as_of, known_at):
    """Reconcile price × shares against aggregate cash in one reviewed provision.

    Every input is re-normalized; no caller-supplied amounts. Restrict this
    first convention to a single class, round and bounded contractual clause.
    Never assign aggregate shares/cash to a fund or infer payment/closing.
    The output is conditional arithmetic, not a legal breach or material loss.
    """
    keys={"price","shares","cash"}
    if not isinstance(reviewed_terms,dict) or set(reviewed_terms)!=keys:
        return unresolved("three_reviewed_issuance_terms_required")
    normalized={}
    common_clause=None
    anchors={}
    clauses_by_digest={}
    scope=None
    try:
        for key in sorted(keys):
            fact_id,review=reviewed_terms[key]
            if not isinstance(review,OperativeReview):
                return unresolved("trusted_operative_review_required")
            if scope is None:scope=review.scope
            if scope!=review.scope:return unresolved("issuance_scope_mismatch")
            term=packet.normalize(key,fact_id,scope,review,as_of=as_of,known_at=known_at)
            if term["status"]!="review_bound_term":return term
            normalized[key]=term
            fact=next(x for x in packet.facts if x["id"]==fact_id)
            # A missing parsed holder is not proof of a class-wide total.
            # Recognizable subset/allocation language is a conservative veto.
            if any(re.search(r"\b(?:payable by|paid by|purchased by|subscribed by|for the account of|"
                             r"allocated to|allocation to|of which|portion|respectively|only|"
                             r"each purchaser|each investor|each holder)\b",e["quote"],re.I)
                   for e in fact["provision_evidence"]):
                return unresolved("possible_partial_or_holder_specific_issuance")
            if len(fact["evidence"])!=1:return unresolved("single_issuance_anchor_required")
            anchors[key]=fact["evidence"][0]
            clauses={digest(e) for e in fact["provision_evidence"]}
            clauses_by_digest.update({digest(e):e for e in fact["provision_evidence"]})
            common_clause=clauses if common_clause is None else common_clause & clauses
        if not common_clause:return unresolved("same_bounded_issuance_provision_required")
        # Missing extracted qualifiers are not evidence of class-wide scope.
        # First issuance convention recognizes a *complete* canonical clause,
        # including its scope header. Do not accept arbitrary unparsed suffixes,
        # prefixes or intervening terms by adding a list of prohibited phrases.
        # The independently anchored numeric tokens must occupy the exact three
        # grammatical positions. Negotiated prose outside this grammar abstains.
        q=lambda v:re.escape(v)
        header=(r"Company:\s*"+q(scope.company)+r";\s*Financing Event:\s*"+q(scope.financing_event)+
                 r";\s*Security Class:\s*"+q(scope.security_class)+r";\s*executed;\s*Effective Date:\s*"+
                 q(scope.effective_date)+r";\s*Recorded Date:\s*"+q(scope.recorded_date)+
                 r";\s*")
        price=q(anchors["price"]["quote"]);shares=q(anchors["shares"]["quote"]);cash=q(anchors["cash"]["quote"])
        # Two complete, literal clause forms are supported. Both consume the
        # exact extracted spans; no amounts are inferred from arithmetic.
        grammars=(
            header+r"Purchase price per share is\s+USD\s+(?P<price>"+price+
            r");\s*an aggregate of\s+(?P<shares>"+shares+r")\s+shares of\s+"+
            q(scope.security_class)+r"\s+are purchased;\s*aggregate purchase price is\s+USD\s+(?P<cash>"+cash+r")\.\s*",
            header+r"Each share is purchased for\s+USD\s+(?P<price>"+price+
            r");\s*The Company shall issue an aggregate of\s+(?P<shares>"+shares+r")\s+shares of\s+"+
            q(scope.security_class)+r";\s*total consideration is\s+USD\s+(?P<cash>"+cash+r")\.\s*")
        def fully_bound(clause):
            # Neighboring sections or documents can qualify a seemingly
            # complete clause. This initial convention is deliberately a
            # single-document canonical transaction, not negotiated prose.
            documents=packet.documents
            if len(documents)!=1:return False
            document=documents.get(clause["document_id"],{})
            if document.get("text","").strip()!=clause["quote"].strip():return False
            for grammar in grammars:
                m=re.fullmatch(grammar,clause["quote"],re.I)
                if m and all(a["document_id"]==clause["document_id"] and
                    a["section_id"]==clause["section_id"] and
                    (a["start"],a["end"])==(clause["start"]+m.start(key),clause["start"]+m.end(key))
                    for key,a in anchors.items()):return True
            return False
        if not any(fully_bound(clauses_by_digest[k]) for k in common_clause):
            return unresolved("unsupported_or_unconsumed_issuance_clause")
        price,shares,cash=(n(normalized[k]["amount"],k,True) for k in ("price","shares","cash"))
        expected=price*shares
        return {"status":"conditional_issuance_reconciliation",
                "state":"matches" if cash==expected else "arithmetic_discrepancy",
                "scope":vars(scope),"units":"USD","price_per_share":str(price),
                "aggregate_shares":str(shares),"stated_aggregate_cash":str(cash),
                "calculated_aggregate_cash":str(expected),"difference":str(cash-expected),
                "terms":normalized,"packet_fingerprint":packet.fingerprint,
                "limitations":"Single reviewed class-wide provision; no holder allocation, receipt of funds, rounding convention or legal breach inferred. Nonzero difference may require contractual rounding review."}
    except (TypeError,ValueError,KeyError,StopIteration,AttributeError,ArithmeticError):
        return unresolved("invalid_issuance_review")

def cross_document_issuance_reconciliation(packet: EvidencePacket, reviewed_terms, *, as_of, known_at):
    """Reconcile separately reviewed price, quantity and cash from one scope.

    Unlike the single-provision bridge, this requires independently reviewed
    operative evidence for each value and an identical company/event/class/
    effective/recorded scope. It reports conditional arithmetic only; shared
    labels do not prove that a packet is complete or that funds were paid.
    """
    keys={"price","shares","cash"}
    if not isinstance(reviewed_terms,dict) or set(reviewed_terms)!=keys:
        return unresolved("three_reviewed_issuance_terms_required")
    normalized={};documents=set();scope=None
    try:
        for key in sorted(keys):
            reviewed=reviewed_terms[key]
            current_scope=_term_scope(reviewed)
            if scope is None:scope=current_scope
            if scope!=current_scope:return unresolved("issuance_scope_mismatch")
            term=_normalize_reviewed_term(packet,key,reviewed,as_of,known_at)
            if term["status"]!="review_bound_term":return term
            normalized[key]=term
            documents.update(x["reference"]["document_id"] for x in
                term.get("provenance",[])+term.get("scope_provenance",[]))
        if len(documents)<2:return unresolved("distinct_source_documents_required")
        price=n(normalized["price"]["amount"],"price",True)
        shares=n(normalized["shares"]["amount"],"shares",True)
        cash=n(normalized["cash"]["amount"],"cash",True)
        if shares.denominator!=1:return unresolved("fractional_or_unknown_share_quantity")
        expected=price*shares
        return {"status":"conditional_cross_document_issuance_reconciliation",
                "state":"matches" if cash==expected else "arithmetic_discrepancy",
                "scope":vars(scope),"document_ids":sorted(documents),"units":"USD",
                "price_per_share":str(price),"aggregate_shares":str(shares),
                "stated_aggregate_cash":str(cash),"calculated_aggregate_cash":str(expected),
                "difference":str(cash-expected),"terms":normalized,
                "packet_fingerprint":packet.fingerprint,
                "limitations":"Each source value has a separate operative review and exact evidence. Matching scope labels are not proof of packet completeness, payment, closing, legal breach, or holder allocation."}
    except (TypeError,ValueError,KeyError,StopIteration,AttributeError,ArithmeticError):
        return unresolved("invalid_cross_document_issuance_review")


def existing_positions_from_capitalization(model, holdings, reviewed_class):
    """Valuation ``existing`` positions derived from the one bound capitalization.

    Callers use this instead of restating the capitalization, so valuation and
    waterfall cannot diverge. Legal shares = holder common equivalents / ratio.
    """
    rows={r["id"]:r for r in model["preferred"]};out=[]
    for group,owners in holdings.items():
        if group==reviewed_class:continue
        ratio=(Fraction(1) if group in model["common"] else
               n(rows[group]["original_price"],"original price",True)/n(rows[group]["conversion_price"],"conversion price",True))
        for owner,equivalents in owners.items():
            legal=n(equivalents,"holder equivalents",True)/ratio
            out.append({"id":f"{group}:{owner}","holder":owner,"security_class":group,
                        "legal_shares":str(legal),"ratio":str(ratio)})
    return out


def _valuation_matches_capitalization(valuation_request, purchase, model, holdings, reviewed_class):
    """Return a reconciled record when the valuation prices the waterfall capitalization.

    Valuation and waterfall must rest on one capitalization: every existing
    position is one (holder, class) row of the bound waterfall holdings with the
    same legal shares and conversion ratio, nothing is added or omitted, and the
    purchase is made by the reviewed class's holder. Totals alone never suffice.
    """
    rows={r["id"]:r for r in model["preferred"]}
    expected=[]
    for group,owners in holdings.items():
        if group==reviewed_class:continue
        if group in model["common"]:ratio=Fraction(1)
        elif group in rows:
            ratio=n(rows[group]["original_price"],"original price",True)/n(rows[group]["conversion_price"],"conversion price",True)
        else:return {"reason":"holding_group_not_in_model","group":group}
        for owner,equivalents in owners.items():
            expected.append((owner,group,n(equivalents,"holder equivalents",True)/ratio,ratio))
    actual=[]
    for item in valuation_request.get("existing") or []:
        try:
            actual.append((item.get("holder"),item.get("security_class"),
                           n(item.get("legal_shares"),"valuation legal shares",True),n(item.get("ratio"),"valuation ratio",True)))
        except (TypeError,ValueError,ArithmeticError):
            return {"reason":"invalid_valuation_position","position":item.get("id")}
    key=lambda xs:sorted(((h,c,q) for h,c,q,_ in xs),key=repr)
    if key(actual)!=key(expected):
        legal=lambda xs:[x[:3] for x in xs]
        missing=[x for x in expected if x[:3] not in legal(actual)];extra=[x for x in actual if x[:3] not in legal(expected)]
        fmt=lambda xs:[{"holder":h,"security_class":c,"legal_shares":str(q),"ratio":str(r)} for h,c,q,r in xs]
        return {"reason":"valuation_positions_differ_from_waterfall_capitalization",
                "missing_from_valuation":fmt(missing),"not_in_waterfall_capitalization":fmt(extra)}
    ratios={(h,c):r for h,c,_,r in expected}
    differing=[{"holder":h,"security_class":c,"valuation_ratio":str(r),"capitalization_ratio":str(ratios[(h,c)])}
               for h,c,_,r in actual if ratios.get((h,c))!=r]
    if differing:
        # Legal positions agree; the valuation's fully diluted conversion ratio is an
        # explicit pricing assumption that differs from the class conversion terms.
        notes=[{"reason":"valuation_conversion_ratio_assumption_differs_from_capitalization","positions":differing}]
    else:notes=[]
    if valuation_request.get("instruments"):
        return {"reason":"valuation_instruments_absent_from_waterfall_capitalization"}
    if set(holdings.get(reviewed_class,{}))!={purchase.get("holder")}:
        return {"reason":"purchase_holder_differs_from_reviewed_class_holder",
                "purchase_holder":purchase.get("holder"),"class_holders":sorted(holdings.get(reviewed_class,{}))}
    return {"status":"reconciled","provisional_notes":notes}


def conclusion_summary(result):
    """Label each financial conclusion as verified, provisional or withheld.

    verified: derived only from human-reviewed source evidence and exact arithmetic.
    provisional: exact arithmetic on an explicit operator assumption (for example the
    post-money valuation figure or stated exit proceeds); never shown as verified.
    withheld: a prerequisite is unresolved or conflicting; the figure is not presented.
    """
    rows=[]
    issuance=result.get("issuance") or {}
    ok_issuance=issuance.get("status")=="conditional_cross_document_issuance_reconciliation" and issuance.get("state")=="matches"
    # FA-F06: the reviewed aggregate is contractual consideration in every
    # mode; the consideration medium (cash vs. note cancellation etc.) is not
    # established, so the label never calls it cash.
    issuance_label = "Issuance (price x shares = contractual aggregate)"
    rows.append({"conclusion":issuance_label,
                 "status":"verified" if ok_issuance else "withheld",
                 "basis":"reviewed executed source facts, exact arithmetic" if ok_issuance else
                         (issuance.get("reason") or issuance.get("state") or result.get("reason"))})
    if result.get("status") == "conditional_issuance_only" or ok_issuance:
        classification = result.get("consideration_classification") or {}
        rows.extend([
            {"conclusion": "Contractual aggregate consideration", "status":
             "verified" if issuance.get("state") == "matches" else "withheld",
             "basis": "reviewed aggregate source statement reconciles exactly to price × issued shares; payment medium and settlement are not implied"},
            {"conclusion": "Cash consideration component", "status": "withheld",
             "basis": (classification.get("cash_component") or {}).get("reason") or "not separately evidenced"},
            {"conclusion": "Noncash consideration components", "status": "withheld",
             "basis": (classification.get("noncash_components") or {}).get("reason") or "not separately evidenced"},
            {"conclusion": "Issuer-reported transaction completion", "status": "withheld",
             "basis": (classification.get("issuer_reported_completion") or {}).get("reason") or "not separately reviewed"},
            {"conclusion": "Payment or receipt", "status": "withheld",
             "basis": "not independently verified; a payable amount or issuer report is not bank or escrow evidence"},
        ])
    valuation=result.get("valuation") or {}
    recon=result.get("valuation_reconciliation") or {}
    if valuation.get("status")=="modeled":
        notes=[n["reason"] for n in recon.get("provisional_notes",[])]
        basis=("valuation figure is an operator assumption; the purchase amount is the reviewed contractual aggregate "
               "consideration (medium not established), not verified cash; "+
               ("existing capitalization reconciled to the evidence-bound waterfall holdings" if recon.get("status")=="reconciled"
                else "existing capitalization not reconciled to an evidence-bound capitalization"))
        rows.append({"conclusion":"Valuation and price per share","status":"provisional",
                     "basis":basis+("; "+"; ".join(notes) if notes else "")})
    else:
        rows.append({"conclusion":"Valuation and price per share","status":"withheld","basis":result.get("reason")})
    consistency=result.get("operative_consistency")
    competing=[]
    if consistency is not None:
        # E06: "verified" requires every modeled class term to be defined and
        # consistent. Terms the packet does not define are operator model
        # assumptions, so an otherwise consistent record is provisional.
        undefined=[f'{t.get("class")} {t.get("field")}' for t in consistency.get("terms",[])
                   if t.get("state")=="not_defined_in_packet"]
        # FA-F07: a value chosen between several amendments by chronology
        # alone (no stated supersession relation) is an inference.
        # Operator decision: chronology may support a provisional reading but
        # never verified priority where a competing amendment would change the
        # value; the alternatives are disclosed. Same-valued competitors are
        # immaterial and do not downgrade the label.
        competing=[t for t in consistency.get("terms",[])
                   if t.get("priority_basis")=="later_effective_date_same_term_and_scope"]
        inferred=[f'{t.get("class")} {t.get("field")} = {t.get("operative_value")} (alternatives: '+
                  ", ".join(f'{a.get("value")} effective {a.get("effective_date")} in {a.get("document_id")}'
                            for a in t.get("alternative_interpretations",[]))+")" for t in competing]
        if consistency["status"]!="consistent":
            status,basis="withheld",consistency["reason"]
        elif inferred:
            status,basis="provisional",("assumes the later effective amendment governs; no stated supersession "
                                        "relation resolves competing amendments: "+"; ".join(inferred))
        elif undefined:
            status,basis="provisional",("defined terms equal the model value; not defined in the packet "
                                        "(model assumption): "+", ".join(undefined))
        else:
            status,basis="verified","every modeled term is defined, operative at as_of and equals the model value; amendments accounted for"
        rows.append({"conclusion":"Operative class terms (OIP, CP, preference multiple)",
                     "status":status,"basis":basis,**({"undefined_terms":undefined} if undefined else {}),
                     **({"priority_assumptions":[{"class":t.get("class"),"field":t.get("field"),
                                                  "assumed_value":t.get("operative_value"),
                                                  "assumption":t.get("priority_assumption"),
                                                  "alternative_interpretations":t.get("alternative_interpretations",[])}
                                                 for t in competing]} if competing and status=="provisional" else {})})
    scen=result.get("waterfall_scenarios") or {}
    if scen.get("status")=="conditional_waterfall_scenarios" and result.get("status")=="conditional_financing_packet_analysis":
        basis="evidence-bound capitalization and operative terms; exit proceeds and conversion elections are stated assumptions"
        if scen.get("capitalization_review_timing")=="retrospective_review_after_known_at":
            basis+="; capitalization reviewed after the knowledge time (retrospective attestation, not known at known_at)"
        if competing:
            basis+=("; assumes the later effective amendment governs for "+", ".join(f'{t.get("class")} {t.get("field")}' for t in competing)+
                    " (alternative interpretations disclosed under operative class terms)")
        rows.append({"conclusion":"Liquidation waterfall distributions","status":"provisional","basis":basis})
    else:
        rows.append({"conclusion":"Liquidation waterfall distributions","status":"withheld",
                     "basis":(scen.get("reason") if isinstance(scen,dict) and scen.get("reason") else result.get("reason"))})
    return rows


def _consideration_classification(result):
    """Keep an aggregate purchase price separate from cash, noncash and payment.

    Existing producer vocabulary calls an aggregate purchase-price statement
    ``cash``. That historical field is retained for compatibility, but it is
    never enough to identify the consideration medium or prove settlement.
    """
    issuance = result.get("issuance") or {}
    if issuance.get("status") != "conditional_cross_document_issuance_reconciliation":
        return {"state": "unresolved", "reason": issuance.get("reason") or issuance.get("status") or "issuance_not_reconciled",
                "contractual_aggregate": None, "cash_component": None,
                "noncash_components": None, "payment": None,
                "issuer_reported_completion": {"state": "unresolved", "reason": "no_separately_reviewed_completion_evidence"}}
    source_term = (issuance.get("terms") or {}).get("cash") or {}
    evidence = [p.get("reference") for p in source_term.get("provenance", [])
                if isinstance(p, dict) and isinstance(p.get("reference"), dict)]
    cross = result.get("closing_cross_check") or {}
    payment_state = cross.get("payment_status", "not_evidenced")
    return {
        "state": "reviewed_aggregate_amount" if issuance.get("state") == "matches" else "arithmetic_discrepancy",
        "contractual_aggregate": {"amount": issuance.get("stated_aggregate_cash"), "currency": "USD",
                                  "state": "reviewed_source_statement", "evidence": evidence,
                                  "meaning": "aggregate contractual consideration; consideration medium not established"},
        "cash_component": {"amount": None, "currency": "USD", "state": "unresolved",
                           "reason": "aggregate consideration does not identify a separately supported cash component"},
        "noncash_components": {"items": None, "state": "unresolved",
                               "reason": "no separately reviewed noncash consideration component is available"},
        "payment": {"amount": None, "state": payment_state,
                    "evidence": list(cross.get("receipts") or []),
                    "reason": "a scheduled or reported amount is not independently verified payment"},
        "issuer_reported_completion": {"state": "unresolved",
                                       "reason": "no separately reviewed issuer completion statement is bound to this analysis"},
    }


def analyze_financing_packet(packet: EvidencePacket, reviewed_terms, valuation_request,
                             preference_request, *, as_of, known_at):
    """Run the analysis and attach verified/provisional/withheld conclusion labels."""
    result=_analyze_financing_packet(packet,reviewed_terms,valuation_request,preference_request,
                                     as_of=as_of,known_at=known_at)
    # A review explicitly limited to price, share count and aggregate
    # consideration is complete without valuation or a liquidation model.
    if (valuation_request is None and preference_request is None and
            result.get("issuance", {}).get("status") == "conditional_cross_document_issuance_reconciliation" and
            result.get("issuance", {}).get("state") == "matches"):
        result["status"] = "conditional_issuance_only"
        result["reason"] = "valuation_and_waterfall_not_requested"
    _withhold_for_amendments(packet,result,preference_request)
    _withhold_for_closing(packet,result,valuation_request,preference_request)
    result["consideration_classification"] = _consideration_classification(result)
    result["conclusions"]=conclusion_summary(result)
    return result


CLOSING_CONFLICT="closing_statement_contradicts_issuance_or_capitalization"


def _withhold_for_closing(packet,result,valuation_request,preference_request):
    """Cross-check closing statements against the matched issuance.

    Runs only when the packet holds a closing document. A blocking
    contradiction (different consideration, misattributed investor, investor
    lines that do not sum, several closings) withholds the issuance and
    everything that consumes it. Payment is reported, never verified.
    """
    from .closing_statement import closing_cross_check
    if not any(d.get("role")=="closing" for d in packet.documents.values()):
        return
    issuance=result.get("issuance") or {}
    if issuance.get("status")!="conditional_cross_document_issuance_reconciliation" or issuance.get("state")!="matches":
        return
    scope=issuance["scope"];cls=scope["security_class"]
    expected=None
    holdings=preference_request.get("holdings") if isinstance(preference_request,dict) else None
    if isinstance(holdings,dict) and isinstance(holdings.get(cls),dict):
        expected=set(holdings[cls])
    elif isinstance(valuation_request,dict) and isinstance(valuation_request.get("purchases"),list):
        expected={p.get("holder") for p in valuation_request["purchases"]
                  if isinstance(p,dict) and p.get("security_class")==cls} or None
    expected_holdings=None
    model=preference_request.get("approved_model") if isinstance(preference_request,dict) else None
    row=next((r for r in (model or {}).get("preferred",[]) if isinstance(r,dict) and r.get("id")==cls),None)
    if expected is not None and row is not None and isinstance(holdings,dict) and isinstance(holdings.get(cls),dict):
        try:
            ratio=Fraction(row["original_price"])/Fraction(row["conversion_price"])
            expected_holdings={h:Fraction(v)/ratio for h,v in holdings[cls].items()}
        except (KeyError,TypeError,ValueError,ZeroDivisionError):
            expected_holdings=None
    cross=closing_cross_check(packet,scope,issuance_cash=issuance["stated_aggregate_cash"],
                              issuance_shares=issuance["aggregate_shares"],expected_investors=expected,
                              issuance_price=issuance.get("price_per_share"),expected_holdings=expected_holdings)
    result["closing_cross_check"]=cross
    blocking=[e for e in cross["exceptions"] if e["severity"]=="blocking"]
    if not blocking:
        return
    withheld={"status":"withheld","reason":CLOSING_CONFLICT,
              "closing_exceptions":[{k:e.get(k) for k in ("kind","document_id","detail")} for e in blocking]}
    result["issuance"]=dict(withheld)
    if (result.get("valuation") or {}).get("status")=="modeled":
        result["valuation"]=dict(withheld)
    if (result.get("waterfall_scenarios") or {}).get("status")=="conditional_waterfall_scenarios":
        result["waterfall_scenarios"]=None
    if isinstance(result.get("preference"),dict) and result["preference"].get("status")!="unresolved":
        result["preference"]={"status":"unresolved","reason":CLOSING_CONFLICT,"term":result["preference"].get("term")}
    if result.get("status")!="unresolved" or not result.get("reason"):
        result["reason"]=CLOSING_CONFLICT
    result["status"]="unresolved"


AMENDMENT_UNRESOLVED="operative_amendment_effect_unaccounted"


def _dependency_refs(result,preference_request):
    """(family, citation) pairs for every statement feeding a conclusion."""
    from .amendment_disposition import ALL, path_families
    refs=[]
    for term in ((result.get("issuance") or {}).get("terms") or {}).values():
        refs+=[(ALL,r) for r in term.get("dependency_evidence",[]) if isinstance(r,dict)]
    if isinstance(preference_request,dict):
        for fields in (preference_request.get("reviewed_class_terms") or {}).values():
            if isinstance(fields,dict):
                for term in fields.values():
                    if isinstance(term,dict):
                        refs += [(path_families("preferred.*." + ("preference_multiple" if term.get("key")=="liquidation_multiple" else "original_price")),
                                  item.get("reference"))
                                 for item in term.get("provenance",[]) if isinstance(item,dict) and isinstance(item.get("reference"),dict)]
        for item in preference_request.get("model_input_evidence") or []:
            if isinstance(item,dict):
                refs+=[(path_families(item.get("path")),r) for r in item.get("evidence",[]) if isinstance(r,dict)]
    return refs


def _withhold_for_amendments(packet,result,preference_request):
    """Classify every amendment provision and withhold only what it can affect.

    When the transaction-wide reconciliation ran, its classification is used;
    otherwise the provisions are classified here so issuance-only and
    valuation-only analyses are equally fail-closed.
    """
    from .amendment_disposition import classify_amendments, withheld_scope
    consistency=result.get("operative_consistency")
    if consistency is not None:
        amendments=consistency["amendments"]
    else:
        if (result.get("issuance") or {}).get("status")!="conditional_cross_document_issuance_reconciliation":
            return
        model=(preference_request or {}).get("approved_model") if isinstance(preference_request,dict) else None
        holdings=(preference_request or {}).get("holdings") if isinstance(preference_request,dict) else None
        amendments=classify_amendments(packet.term_documents,packet.amendment_signals,
            dependency_refs=_dependency_refs(result,preference_request),
            class_names=[r.get("id","") for r in (model or {}).get("preferred",[]) if isinstance(r,dict)],
            holder_names=[h for g in (holdings or {}).values() if isinstance(g,dict) for h in g])
        result["amendment_dispositions"]=amendments
    scope=withheld_scope(amendments)
    if not scope:
        return
    blocking=[a for a in amendments if a["classification"]=="unresolved"]
    withheld={"status":"withheld","reason":AMENDMENT_UNRESOLVED,
              "unresolved_amendments":[{k:a.get(k) for k in ("document_id","start","end","provision","reason","affects")}
                                       for a in blocking]}
    # Issuance feeds the valuation purchase and the waterfall's share check.
    if "issuance" in scope:
        scope|={"valuation","waterfall"}
        if result.get("issuance"):
            result["issuance"]=dict(withheld)
    if "valuation" in scope and (result.get("valuation") or {}).get("status")=="modeled":
        result["valuation"]=dict(withheld)
    if "waterfall" in scope:
        if (result.get("waterfall_scenarios") or {}).get("status")=="conditional_waterfall_scenarios":
            result["waterfall_scenarios"]=None
        if isinstance(result.get("preference"),dict) and result["preference"].get("status")!="unresolved":
            result["preference"]={"status":"unresolved","reason":AMENDMENT_UNRESOLVED,"term":result["preference"].get("term")}
    if consistency is not None:
        consistency["status"]="inconsistent"
        consistency["reason"]=consistency.get("reason") or AMENDMENT_UNRESOLVED
    if result.get("status")!="unresolved" or not result.get("reason"):
        result["reason"]=AMENDMENT_UNRESOLVED
    result["status"]="unresolved"


def _analyze_financing_packet(packet: EvidencePacket, reviewed_terms, valuation_request,
                              preference_request, *, as_of, known_at):
    """Connect reviewed packet terms to conditional financing and waterfall math.

    This orchestration does not establish packet completeness or legal effect.
    It requires the issuance bridge to match before using its cash amount in
    valuation, and delegates preference review to the evidence-bound waterfall
    bridge. Valuation/capitalization inputs remain explicit model stipulations.
    """
    issuance=cross_document_issuance_reconciliation(packet,reviewed_terms,
                                                     as_of=as_of,known_at=known_at)
    result={"status":"unresolved","packet_fingerprint":packet.fingerprint,
            "issuance":issuance,"valuation":None,"preference":None,"waterfall_scenarios":None}
    if isinstance(preference_request,dict) and "amendment_dispositions" in preference_request:
        # Irrelevance must come from target evidence in the packet, not an assertion.
        result["reason"]="amendment_dispositions_unsupported_irrelevance_requires_target_evidence"
        return result
    if issuance.get("status")!="conditional_cross_document_issuance_reconciliation":
        result["reason"]="reviewed_issuance_prerequisites_missing"
        return result
    if issuance["state"]!="matches":
        result["reason"]="issuance_arithmetic_discrepancy_blocks_downstream_modeling"
        return result
    if not isinstance(valuation_request,dict):
        result["reason"]="explicit_valuation_model_inputs_required"
        return result
    try:
        purchases=valuation_request.get("purchases")
        if not isinstance(purchases,list) or len(purchases)!=1:
            result["reason"]="one_reconciled_class_purchase_required"
            return result
        purchase=purchases[0]
        scope=_term_scope(reviewed_terms["price"])
        if (purchase.get("security_class")!=scope.security_class or
            n(purchase.get("cash"),"valuation purchase cash",True)!=
                n(issuance["calculated_aggregate_cash"],"reconciled cash",True)):
            result["reason"]="valuation_purchase_does_not_match_reviewed_issuance"
            return result
        try:
            valuation=financing_round_from_valuation(valuation_request)
        except (TypeError,ValueError,KeyError,ArithmeticError):
            result["reason"]="valuation_prerequisite_unresolved"
            return result
        result["valuation"]=valuation
        if valuation.get("status")!="modeled":
            result["reason"]="valuation_prerequisite_unresolved"
            return result
        # Cash equality alone is insufficient: the explicit valuation inputs
        # must also price the same class and legal share count as the reviewed
        # source documents. This catches a financially material bridge drift.
        positions=valuation.get("positions",{})
        position=positions.get(purchase.get("id")) if isinstance(positions,dict) else None
        if (not isinstance(position,dict) or
            n(position.get("legal_shares"),"modeled purchase shares",True)!=
                n(issuance["aggregate_shares"],"reviewed shares",True) or
            n(position.get("price_per_legal_share"),"modeled purchase price",True)!=
                n(issuance["price_per_share"],"reviewed price",True)):
            result["reason"]="valuation_issuance_price_or_share_count_mismatch"
            return result
        if not isinstance(preference_request,dict):
            result["reason"]="reviewed_preference_and_model_inputs_required"
            return result
        try:
            model=preference_request["approved_model"]
            class_rows=[x for x in model["preferred"] if x["id"]==scope.security_class]
            class_holders=preference_request["holdings"][scope.security_class]
            if (len(class_rows)!=1 or
                n(class_rows[0]["shares"],"waterfall class shares",True)!=
                    n(position["legal_shares"],"modeled purchase shares",True) or
                n(class_rows[0]["original_price"],"original price",True) /
                    n(class_rows[0]["conversion_price"],"conversion price",True) !=
                    n(position["common_equivalents_per_share"],"purchase ratio",True) or
                sum((n(v,"holder class shares",True) for v in class_holders.values()),n("0","zero"))!=
                    (n(class_rows[0]["shares"],"waterfall class shares",True)*
                     n(class_rows[0]["original_price"],"original price",True)/
                     n(class_rows[0]["conversion_price"],"conversion price",True))):
                result["reason"]="preference_waterfall_capitalization_mismatch"
                return result
        except (KeyError,TypeError,AttributeError,ValueError,ArithmeticError):
            result["reason"]="preference_waterfall_capitalization_unresolved"
            return result
        reconciled=_valuation_matches_capitalization(valuation_request,purchase,model,
                                                     preference_request["holdings"],scope.security_class)
        result["valuation_reconciliation"]=reconciled
        if reconciled.get("status")!="reconciled":
            result["reason"]="valuation_capitalization_not_reconciled"
            return result
        scenario_args = {
            "model_input_evidence": preference_request.get("model_input_evidence") or [],
            "exit_scenarios": preference_request.get("exit_scenarios", preference_request["exits"]),
        }
        pref_keys={"fact_id","scope","review","approval_scope","approvals","policy",
                   "approved_model","holdings","exits","affected_holder","model_review"}
        if preference_request.get("resolved_term") is not None:
            pref=preference_impact(packet,**scenario_args,scope=scope,prebound_term=preference_request["resolved_term"],
                **{**{k:v for k,v in preference_request.items() if k in pref_keys and k!="scope"},
                   "as_of":as_of,"known_at":known_at})
        else:
            pref=preference_impact(packet,**scenario_args,**{**{k:v for k,v in preference_request.items() if k in pref_keys},
                                              "as_of":as_of,"known_at":known_at})
        scenarios = pref.pop("waterfall_scenarios", None)
        result["preference"]=pref
        if scenarios is not None and scenarios["status"] != "conditional_waterfall_scenarios":
            result["waterfall_scenarios"] = scenarios
            result["reason"] = "waterfall_capitalization_or_evidence_unresolved"
            return result
        if pref.get("status")!="conditional_evidence_backed_calculation":
            result["reason"]="preference_or_waterfall_prerequisite_unresolved"
            return result
        if pref["term"].get("scope")!=issuance.get("scope"):
            result["reason"]="preference_scope_does_not_match_issuance"
            return result
        if scenarios is None:
            result["reason"]="waterfall_capitalization_or_evidence_unresolved"
            return result
        # Transaction-wide check: every defined term feeding the model must be
        # operative at as_of and equal the value the calculation uses, and every
        # amendment signal must be accounted for. Otherwise withhold the
        # dependent figures; issuance and valuation results remain available.
        from .transaction_state import reconcile_operative_terms
        consistency=reconcile_operative_terms(packet.term_documents,scenarios["reviewed_model"],
            as_of=as_of,known_at=known_at,reviewed_class=scope.security_class,
            reviewed_multiple=pref["term"]["amount"],
            reviewed_class_terms=preference_request.get("reviewed_class_terms"),
            amendment_signals=packet.amendment_signals,
            dependency_refs=_dependency_refs(result,preference_request),
            holder_names=[h for g in preference_request["holdings"].values() for h in g])
        result["operative_consistency"]=consistency
        if consistency["status"]!="consistent":
            result["preference"]={"status":"unresolved","reason":consistency["reason"],"term":pref["term"]}
            result["reason"]=consistency["reason"]
            return result
        result["waterfall_scenarios"]=scenarios
        result["status"]="conditional_financing_packet_analysis"
        result["reason"]=None
        result["limitations"]=("Synthetic or authenticated source labels do not prove completeness, execution, legal effect, closing, or payment. "
            "Valuation capitalization, preference base model, holdings, approvals and exits are explicit reviewed/stipulated inputs; outputs are conditional exact arithmetic.")
        return result
    except (TypeError,ValueError,KeyError,AttributeError,ArithmeticError):
        result["reason"]="invalid_or_missing_financing_model_input"
        return result
