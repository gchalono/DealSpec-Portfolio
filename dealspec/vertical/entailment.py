"""Bounded, provider-neutral source-statement verification.

An exact quote is evidence of its text, not its asserted relation. A source
frame independently parsed from the entire bounded clause can witness a price
relationship. Other existing source statement rules can corroborate proposals
at the same occurrence. Neither path proves legal operativity or completeness.
"""
from __future__ import annotations
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re
from .scope import FIELDS, UNITS, bounds

# Compositional grammar for a narrow transaction relation: purchaser pays
# explicit money in exchange for exactly one purchased/acquired share.
# No catch-all slots, no trailing exceptions, no named-holder inference.
_CURRENCY = r"(?:USD|CAD|EUR|GBP|US\s*\$)"
_VALUE = r"(?P<amount>(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?(?:[ \t]+(?:thousand|million|billion))?)"
_MONEY = _CURRENCY+r"[ \t]+\$?[ \t]*"+_VALUE
_PAYER = r"(?:the|each)\s+(?:buyer|purchaser|subscriber|investor)"
_SINGLE = r"(?:each|one)\s+(?:(?:acquired|purchased|subscribed)\s+share|share\s+(?:acquired|purchased|subscribed))"
_PAY = r"(?:shall|will|must)\s+(?:pay|remit|tender)"
_FRAMES = tuple(re.compile(x+r"\s*\.?\s*",re.I) for x in (
    r"\s*In\s+exchange\s+for\s+"+_SINGLE+r"\s*,?\s*"+_PAYER+r"\s+"+_PAY+r"\s+"+_MONEY,
    r"\s*"+_MONEY+r"\s+(?:is|shall\s+be)\s+payable\s+by\s+"+_PAYER+r"\s+for\s+"+_SINGLE,
    r"\s*"+_PAYER+r"\s+"+_PAY+r"\s+"+_MONEY+r"\s+for\s+"+_SINGLE,
    r"\s*"+_SINGLE+r"\s+(?:shall|will|must)\s+be\s+paid\s+for\s+at\s+"+_MONEY,
))
# Another typed relation family: a reporting duty tied to a finite day count
# after the relevant fiscal period ends. Generic recipients remain unnamed.
_DAYS = r"(?P<amount>[0-9]{1,9})"
_DUTY = r"(?:the\s+company|the\s+issuer)\s+(?:shall|must|will)\s+"
_DELIVER = r"(?:deliver|send|furnish|provide|transmit)\s+"
_RECIPIENT = r"(?:\s+to\s+(?:the|each)\s+(?:investor|holder|purchaser))?"
_LIMIT = r"\s+(?:within|no\s+later\s+than)\s+"+_DAYS+r"\s+(?:calendar\s+)?days\s+(?:after|following|of)\s+"
_BENEFICIARY = r'(?:\s*(?:Beneficiary|Holder|Purchaser)\s*:\s*[A-Za-z][A-Za-z0-9 &.\'-]{1,100}\s*;\s*)?'
_REPORT_FRAMES={}
for cadence,period in (("annual","year"),("quarterly","quarter")):
    end=r"(?:(?:each|the)\s+)?fiscal\s+"+period+r"(?:[- ]end|\s+ends)"
    _REPORT_FRAMES[cadence+"_info_days"]=(re.compile(r"\s*"+_BENEFICIARY+_DUTY+_DELIVER+cadence+r"\s+financial\s+(?:statements|accounts)"+_RECIPIENT+_LIMIT+end+r"\s*\.?\s*",re.I),)
# Explicit competing concepts: not a general taxonomy or negative entailment
# from keyword proximity. Match an entire atomic statement and its amount.
_OTHER = {
    "enterprise_valuation": re.compile(r"\s*(?:The parties acknowledge only an estimated enterprise value of|The estimated enterprise value is|The enterprise valuation is)\s+"+_MONEY+r"\s*\.?\s*",re.I),
    "appraised_value": re.compile(r"\s*"+_SINGLE+r"\s+(?:shall|will|must)\s+be\s+(?:appraised|valued)\s+at\s+"+_MONEY+r"\s*\.?\s*",re.I),
    "cash": re.compile(r"\s*In\s+exchange\s+for\s+all\s+(?:acquired|purchased|subscribed)\s+shares\s*,?\s*"+_PAYER+r"\s+"+_PAY+r"\s+"+_MONEY+r"\s*\.?\s*",re.I),
    "par_value": re.compile(r"\s*(?:(?:Each|One)\s+)?(?:preferred|common)\s+share\s+has\s+a\s+par\s+value\s+of\s+"+_MONEY+r"\s*\.?\s*",re.I),
    "reimbursement_fee": re.compile(r"\s*(?:The company reimburses the purchaser a flat fee of|The reimbursement fee is|The purchaser shall pay a filing fee of)\s+"+_MONEY+r"\s*\.?\s*",re.I),
}
@dataclass(frozen=True)
class Frame:
    concept: str
    units: str
    start: int
    end: int
    amount: str

def _frame(text):
    from .extraction import _numeric, complete_numeric_span
    for concept,units,patterns in (
        ("price","currency_per_share",_FRAMES),
        *((k,"days",v) for k,v in _REPORT_FRAMES.items()),
        *((k,"currency",(v,)) for k,v in _OTHER.items()),
    ):
        for p in patterns:
            m=p.fullmatch(text)
            if m:
                a,b=m.span("amount")
                numeric_key=concept if concept in UNITS else "price"
                amount=_numeric(m["amount"],numeric_key)
                if amount is not None and complete_numeric_span(text,a,b,numeric_key):
                    return Frame(concept,units,a,b,amount)
    return None

def source_frames(section_text,key):
    """Recognize only an atomic *complete projection* in new frame grammar.

    A detached declaration may qualify a perfectly parsed clause. No novel
    deterministic source statement is created from an isolated clause in a
    mixed document until context resolution has been independently proven.
    Caller requires one section equal to the complete projection.
    """
    frame=_frame(section_text) if len(section_text)<=1600 else None
    if frame and frame.concept==key and key in ("price","annual_info_days","quarterly_info_days"):
        yield frame.start,frame.end,frame.amount

def _same(a,b):
    return isinstance(a,str) and isinstance(b,str) and a.casefold()==b.casefold()

def _equal_amount(a,b):
    try:return Decimal(a).is_finite() and Decimal(b).is_finite() and Decimal(a)==Decimal(b)
    except (InvalidOperation,TypeError,ValueError):return False

class EntailmentVerifier:
    """Assess structured candidates against independent deterministic mentions.

    The caller must supply a resolution produced without the candidate provider.
    It is not a second model vote. Unknown scope is not contradictory.
    """
    def __init__(self, documents, independent_resolution):
        self.documents=documents
        self.resolution=independent_resolution

    def assess(self, candidate, *, basis="document_statement"):
        from .semantic import verify_reference
        from .coverage import for_key
        from .resolution import all_evidence
        checks={}
        def finish(outcome,reason,refs=()):
            return {"outcome":outcome,"reason":reason,"checks":checks,"evidence":list(refs),
                    "operative_state":"unresolved","method":"bounded_independent_source_entailment_v1"}
        if basis=="operative":return finish("requiring_legal_judgment","Execution, priority and effect are not established by textual support.")
        if basis!="document_statement":return finish("unsupported","Unknown verification basis.")
        try:
            i=candidate["identity"]
            provenance=candidate.get("semantic_provenance",{})
            if not isinstance(i,dict) or not isinstance(provenance,dict) or not isinstance(i.get("amount"),str):raise ValueError()
            claimed=provenance.get("claimed_qualifiers",{})
            if not isinstance(claimed,dict) or set(claimed)-set(FIELDS) or any(not isinstance(v,str) for v in claimed.values()):
                return finish("unsupported","Malformed or unsupported normalized qualifier claim.")
            refs=[verify_reference(self.documents,x) for x in all_evidence(candidate)]
            anchor=verify_reference(self.documents,candidate["evidence"][0])
            d=self.documents[anchor["document_id"]]
            if i["document_id"]!=d["id"] or i["section_id"]!=anchor["section_id"]:raise ValueError()
        except (ValueError,KeyError,TypeError,IndexError,AttributeError):
            return finish("insufficient_evidence","Invalid or stale evidence.")
        checks["exact_evidence"]="supported"
        from .extraction import _numeric, complete_numeric_span
        if not isinstance(i.get("key"),str) or i.get("key") not in UNITS or i.get("units")!=UNITS[i["key"]]:
            checks["units"]="contradicted";return finish("contradicted","Invalid concept dimensions.",refs)
        numeric=_numeric(anchor["quote"],i["key"])
        if not _equal_amount(numeric,i.get("amount")) or not complete_numeric_span(d["text"],anchor["start"],anchor["end"],i["key"]):
            checks["amount"]="contradicted";return finish("contradicted","Normalized value or complete numeric token differs.",refs)
        checks["amount"]="supported"
        sec=next(x for x in d["sections"] if x["id"]==anchor["section_id"])
        a,b=bounds(sec["text"],anchor["start"]-sec["start"],anchor["end"]-sec["start"])
        if not any(e["document_id"]==d["id"] and e["section_id"]==sec["id"] and
                   e["start"]<=sec["start"]+a<sec["start"]+b<=e["end"]
                   for e in candidate.get("provision_evidence",[])):
            return finish("insufficient_evidence","Complete bounded provision reference required.",refs)
        frame=_frame(sec["text"][a:b]) if b-a<=1600 else None
        if frame and sec["start"]+a+frame.start==anchor["start"] and sec["start"]+a+frame.end==anchor["end"] and frame.concept!=i["key"]:
            checks["financial_concept"]="contradicted"
            return finish("contradicted","Independent complete clause identifies a different financial concept.",refs)
        from .scope import make_mention
        local=make_mention(d,i["key"],numeric,anchor)
        for field,wanted in provenance.get("claimed_qualifiers",{}).items():
            actual=local["identity"].get(field)
            if actual is not None and not _same(wanted,actual) and field not in local["conflicting_qualifiers"]:
                checks[field]="contradicted"
                return finish("contradicted","Claimed local qualifier conflicts with independent bounded source evidence.",refs+all_evidence(local))
        matches=[]
        for m in self.resolution.get("mentions",[]):
            if m.get("semantic_provenance") or not m.get("evidence"):continue
            e=m["evidence"][0]
            if all(e.get(k)==anchor.get(k) for k in ("document_id","section_id","start","end","raw_sha256","projection_sha256")):
                matches.append(m)
        exact=[m for m in matches if m["identity"]["key"]==i["key"] and _equal_amount(m["identity"]["amount"],i["amount"])]
        if not exact:
            checks["financial_concept"]="unsupported"
            # A different extraction rule at the same anchor is not by itself
            # proof that the proposed concept is false.
            return finish("unsupported","No independent recognized relation supports this concept at this occurrence.",refs)
        if len(exact)!=1:return finish("ambiguous","Independent occurrence has competing interpretations.",refs)
        m=exact[0];j=m["identity"];proof=all_evidence(m)
        checks["financial_concept"]="supported"
        claimed=provenance.get("claimed_qualifiers",{})
        # Compare model assertions *before* the conflict merge erased a value.
        for field in FIELDS:
            wanted=claimed.get(field,i.get(field))
            actual=j.get(field)
            if wanted is None:
                checks[field]="not_claimed" if actual is None else "preserved_from_source"
            elif actual is None:
                checks[field]="insufficient_evidence"
            elif not _same(wanted,actual):
                checks[field]="contradicted"
            else:
                checks[field]="supported"
        if "contradicted" in checks.values():
            return finish("contradicted","A claimed scope qualifier conflicts with an independently grounded source qualifier.",refs+proof)
        # Model-derived links must not pass solely because both excerpts cite
        # the same word. Narrowly accept only the exact independently resolved
        # alias-use and target edge spans. No provider-created relation is proof.
        if provenance.get("definition_links"):
            sanctioned=[link for link in self.resolution.get("definition_links",[]) if link["mention_id"]==m["id"] and link["state"]=="resolved_textual_alias"]
            for link in provenance["definition_links"]:
                if not any(link["reference"]==x["reference"] and link["target"] in x.get("path",[]) for x in sanctioned):
                    checks["definition_links"]="insufficient_evidence"
        if provenance.get("fund"):
            checks["fund"]="insufficient_evidence" # named purchaser is not proven fund identity
        if m["state"]!="source_statement" or m["conflicting_qualifiers"] or candidate.get("conflicting_qualifiers"):
            checks["qualifications"]="ambiguous"
        if j.get("status") in ("historical","conditional","amended","superseded"):
            if claimed.get("status") is None and i.get("status")!=j["status"]:
                checks["qualifications"]="ambiguous"
        if for_key(self.resolution,i["document_id"],i["key"])["state"]!="no_detected_gap":
            checks["competing_provisions"]="ambiguous"
        # Same key/document with unknown or differing occurrence values is not
        # evidence of a unique term. Question adapter still applies exact scope.
        for other in self.resolution.get("mentions",[]):
            o=other["identity"]
            if other["id"]!=m["id"] and (o["document_id"],o["key"])==(j["document_id"],j["key"]):
                if not any(j.get(f) and o.get(f) and not _same(j[f],o[f]) for f in FIELDS):
                    if o["amount"]!=j["amount"] or other["conflicting_qualifiers"] or other["state"]!="source_statement":
                        checks["competing_provisions"]="ambiguous"
        if "ambiguous" in checks.values():
            return finish("ambiguous","Qualification, competing source or scope requires review.",refs+proof)
        if "insufficient_evidence" in checks.values() or provenance.get("uncertainty"):
            return finish("insufficient_evidence","Claimed relation or qualifier is not independently established.",refs+proof)
        return finish("supported","Independent source statement corroborates this occurrence and claimed qualifiers; not legal effect.",proof)
