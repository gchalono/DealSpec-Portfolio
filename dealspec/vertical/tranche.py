"""Human-adjudicated scheduled-consideration inputs, not automatic extraction.

An assurance-ready packet and two separately authorized matching reviews are
required by EvidenceStore. Exact anchors prove source identity and magnitude,
not table relationships or legal meaning. No inference of payment or issuance.
"""
import re
from .domain_bridge import iso
from .runtime.financing import n
from .semantic import verify_reference

METHOD = "reviewed-investor-tranche-scheduled-consideration/v1"
SCOPE_FIELDS = {"issuer", "investor", "security_class", "financing_round", "closing_tranche"}
KEYS = {"price", "shares", "cash"}
LABELS = {
    "price": r"(?:price|consideration)\s+per\s+share|per[- ]share\s+(?:purchase\s+)?price",
    "shares": r"(?:number|quantity)\s+of\s+shares|\bshares\b",
    "cash": r"(?:purchase\s+(?:price|consideration)|scheduled\s+consideration|aggregate\s+consideration)",
}
NUMBER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
USD = r"\b(?:USD|U\.?S\.? dollars|United States dollars)\b"

def bounded(value, limit=500):
    if not isinstance(value,str) or not value.strip() or value != value.strip() or len(value)>limit:
        raise ValueError("required bounded text")
    return value

def has_literal(text,value):
    return re.search(r"(?<!\w)"+re.escape(value)+r"(?!\w)",text,re.I) is not None

def exact_decimal(q):
    """Format a terminating rational without floating point or rounding."""
    sign="-" if q<0 else "";q=abs(q)
    whole,rest=divmod(q.numerator,q.denominator)
    digits=[]
    while rest:
        if len(digits)>=160:raise ValueError("nonterminating or oversized decimal")
        digit,rest=divmod(rest*10,q.denominator);digits.append(str(digit))
    return sign+str(whole)+("."+"".join(digits) if digits else "")

def normalize_mapping(packet, mapping):
    """Validate exact evidence, dimensions and human mapping prerequisites.

    This is intentionally a manual interpretation boundary. The reviewer
    attests row/column attachment, contractual scope, exceptions, completeness,
    and price applicability; exact citation checks alone do not establish them.
    """
    if not packet.assurance_ready:raise ValueError("source or material dependency unresolved")
    if type(mapping) is not dict or set(mapping)!={"scope","scope_evidence","terms","dependencies","currency_evidence",
            "effective_date","recorded_date","as_of","known_at","qualifications","determination","conditions_status","exceptions_status"}:
        raise ValueError("invalid mapping fields")
    if mapping["determination"]!="scheduled_terms_reviewed":
        raise ValueError("unresolved contractual interpretation")
    if mapping["conditions_status"]!="reviewed_scheduled_only" or mapping["exceptions_status"]!="reviewed_no_unresolved_effect_on_scheduled_inputs":
        raise ValueError("unresolved conditions or exceptions")
    scope=mapping["scope"]
    if type(scope) is not dict or set(scope)!=SCOPE_FIELDS:raise ValueError("exact scoped identities required")
    for v in scope.values():bounded(v)
    if iso(mapping["effective_date"])>iso(mapping["as_of"]) or iso(mapping["recorded_date"])>iso(mapping["known_at"]):
        raise ValueError("scope not visible at requested time")
    qualifications=bounded(mapping["qualifications"],4000)
    docs=packet.documents
    def ref(r):return verify_reference(docs,r)
    def refs(rs):
        if type(rs) is not list or not 1<=len(rs)<=128:raise ValueError("bounded evidence list required")
        return [ref(r) for r in rs]
    identity=mapping["scope_evidence"]
    if type(identity) is not dict or set(identity)!=SCOPE_FIELDS:raise ValueError("scope evidence required")
    ident={k:refs(rs) for k,rs in identity.items()}
    for key in scope:
        if not any(has_literal(r["quote"],scope[key]) for r in ident[key]):
            raise ValueError("scope identity not anchored: "+key)
    currency=refs(mapping["currency_evidence"])
    if not any(re.search(USD,e["quote"],re.I) for e in currency):raise ValueError("explicit USD evidence required")
    dependencies=refs(mapping["dependencies"])
    if {r["document_id"] for r in dependencies}!=set(docs):
        raise ValueError("dependency review must cover every packet document")
    terms=mapping["terms"]
    if type(terms) is not dict or set(terms)!=KEYS:raise ValueError("three distinct term mappings required")
    normalized={}; anchors=set()
    for key,term in terms.items():
        if type(term) is not dict or set(term)!={"amount","context","label","tranche","interpretation"}:
            raise ValueError("invalid term mapping")
        interpretation=bounded(term["interpretation"],4000)
        a,c,l,t=(ref(term[k]) for k in ("amount","context","label","tranche"))
        if docs[a["document_id"]]["role"]!="spa":raise ValueError("scheduled amounts require purchase agreement or attached purchase schedule role")
        if (a["document_id"]!=c["document_id"] or a["section_id"]!=c["section_id"] or
            not c["start"]<=a["start"]<a["end"]<=c["end"] or
            l["document_id"]!=a["document_id"] or t["document_id"]!=a["document_id"]):
            raise ValueError("amount/context/label/tranche attachment not anchored")
        if not re.search(LABELS[key],l["quote"],re.I) or not has_literal(t["quote"],scope["closing_tranche"]):
            raise ValueError("term dimension or tranche not anchored")
        ident_anchor=(a["document_id"],a["start"],a["end"])
        if any(d==ident_anchor[0] and start<a["end"] and a["start"]<end for d,start,end in anchors):
            raise ValueError("overlapping term anchors")
        anchors.add(ident_anchor)
        quote=a["quote"]
        match=re.fullmatch((r"(?:(?:USD\s+)|\$)" if key!="shares" else "")+r"(?P<number>"+NUMBER+r")",quote)
        if not match:raise ValueError("unsupported or ambiguous amount")
        # Look outside the anchor, including outside the selected context: no
        # partial number, sign, range or magnitude suffix may be silently lost.
        text=docs[a["document_id"]]["text"];before=text[:a["start"]];after=text[a["end"]:]
        if (re.search(r"[\w.,$]$|[+\-−–—€£¥]\s*$|\b(?:EUR|CAD|GBP|JPY|AUD|CHF|CNY|approximately|about|circa|up to|at least|at most|not more than|not less than)\s*$",before,re.I) or
                re.search(r"^(?:[\w,/]|\.[0-9]|\s*(?:million|billion|thousand|trillion|[kKmMbB]\b|[+\-−–—/%]|EUR\b|CAD\b|GBP\b|JPY\b|AUD\b|CHF\b|CNY\b|euros?\b|pounds?\b|yen\b|(?:or|and|to|through)\s+(?:USD\s+|[$€£¥]\s*)?[0-9]))",after,re.I)):
            raise ValueError("amount token may be partial or scaled")
        amount=n(match.group("number").replace(",",""),key,True)
        if key=="shares" and amount.denominator!=1:raise ValueError("fractional shares unsupported")
        normalized[key]={"amount":exact_decimal(amount),"units":{"price":"USD/share","shares":"shares","cash":"USD"}[key],
            "interpretation":interpretation,"evidence":packet.provenance([a,c,l,t])}
    return {"scope":scope,"inputs":normalized,"scope_evidence":{k:packet.provenance(v) for k,v in ident.items()},
        "currency_evidence":packet.provenance(currency),"dependencies":packet.provenance(dependencies),
        "effective_date":mapping["effective_date"],"recorded_date":mapping["recorded_date"],
        "as_of":mapping["as_of"],"known_at":mapping["known_at"],"qualifications":qualifications,
        "conditions_status":mapping["conditions_status"],"exceptions_status":mapping["exceptions_status"],
        "packet_fingerprint":packet.fingerprint,"interpretation_status":"human_adjudication_not_automatic_entailment"}

def calculate_scheduled(normalized):
    """Same exact rational primitive as the existing issuance bridge."""
    price,shares,cash=(n(normalized["inputs"][k]["amount"],k,True) for k in ("price","shares","cash"))
    calculated=price*shares
    return {**normalized,"method":METHOD,"status":"conditional_scheduled_consideration",
        "currency":"USD","calculated_consideration":exact_decimal(calculated),
        "stated_consideration":exact_decimal(cash),"difference_calculated_minus_stated":exact_decimal(calculated-cash),
        "state":"matches" if calculated==cash else "arithmetic_discrepancy",
        "actual_funding":"not_established","actual_issuance":"not_established",
        "rounding_convention":"not_established",
        "limitations":"Contractual scheduled arithmetic only; human-reviewed interpretation, not proof of payment, issuance, closing, rounding compliance, breach, or milestone satisfaction."}
