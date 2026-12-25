"""Evidence-bound, human-stipulated investment approval reconciliation.

No source interpretation. An exact source anchor establishes provenance only;
caller attestation that a structured term has been reviewed is required.
"""
from fractions import Fraction as F
from .runtime.economic_oracle import fields, encode
from .runtime.financing import n
from .runtime import materiality
from .semantic import verify_reference

NUMERIC={"investment_amount","pre_money","post_money","ownership","price_per_share",
         "liquidation_multiple","participation_cap","consent_threshold"}
RATIO={"ownership","consent_threshold"}
TEXT={"security_class","seniority","participation","conversion","governance",
      "information","inspection","pro_rata","closing_conditions","additional_approvals",
      "observer","protective_provisions","rofr","co_sale","transfer","side_letter"}
KEYS=NUMERIC|TEXT
SCOPE=("company_id","fund_id","financing_event_id","investment_id")

def scope_key(s):
    fields(s,SCOPE)
    return tuple(materiality.identifier(s[k]) for k in SCOPE)
def value(key,v):
    if key in NUMERIC:
        q=n(v,key)
        if key in RATIO and q>1:raise ValueError("ratio out of range")
        return q
    if key in TEXT and isinstance(v,str) and 0<len(v)<=200 and v.strip()==v:return v
    raise ValueError("unsupported term")
import re
# AI-03: an approval anchor must be an approval of the term it supports. A
# quote that does not state the approved value, or a memo marked draft,
# proposed or not approved, is provenance of nothing.
_NOT_APPROVED=re.compile(r"\b(?:draft|for\s+discussion|discussion\s+only|not\s+(?:yet\s+)?approved|unapproved|"
                         r"proposed|proposal|preliminary|subject\s+to\s+(?:committee\s+)?approval|pending\s+approval|"
                         r"rejected|declined|tabled|withdrawn)\b",re.I)
_SUBJECT={"liquidation_multiple":r"liquidation|preference","pre_money":r"pre[-\s]?money","post_money":r"post[-\s]?money",
          "participation_cap":r"participat"}
_NUMBER=re.compile(r"(?<![\w.])([0-9][0-9,]*(?:\.[0-9]+)?)(\s*%)?")
def _states_value(key,quote,values):
    if key in _SUBJECT and not re.search(_SUBJECT[key],quote,re.I):return False
    if key in NUMERIC:
        stated=set()
        for m in _NUMBER.finditer(quote):
            try:
                q=F(m.group(1).replace(",",""))
                stated.add(q/100 if m.group(2) and key in RATIO else q)
            except (ValueError,ZeroDivisionError):pass
        # An exact rule must be stated; a range must state at least one bound.
        return any(v in stated for v in values)
    return all(isinstance(v,str) and v.casefold() in quote.casefold() for v in values)
def anchor(docs,row,approval,key=None):
    # Role separation and original projection checks, not mere quote search.
    if row["review_status"]!="reviewed":raise ValueError("term not reviewed")
    ref=verify_reference(docs,row["evidence"],max_length=400)
    doc=docs[ref["document_id"]]
    if (doc["role"]=="ic")!=approval:raise ValueError("wrong document role")
    if approval:
        text=doc.get("text") or ""
        title=next((l for l in text.splitlines() if l.strip()),"")
        if _NOT_APPROVED.search(ref["quote"]) or _NOT_APPROVED.search(title):
            raise ValueError("approval anchor is not an approval")
        if key is not None:
            lo,hi=_bound(key,row["rule"])
            if not _states_value(key,ref["quote"],sorted({lo,hi},key=str)):
                raise ValueError("approval anchor does not state the approved term")
    return ref
def _bound(key,rule):
    if isinstance(rule,dict) and set(rule)=={"equals"}:
        x=value(key,rule["equals"]);return x,x
    if key in NUMERIC and isinstance(rule,dict) and set(rule)=={"min","max"}:
        x,y=value(key,rule["min"]),value(key,rule["max"])
        if x<=y:return x,y
    raise ValueError("unsupported approval bound")
def reconcile(scope, approvals, observed, docs, *, as_of, known_at, policy, stage="preclose"):
    """Compare full revision snapshots against reviewer-stipulated observations.

    Returns no policy certification; policy triage is conditional on supplied
    scope, term normalization and approval completeness. Unknown stays unknown.
    """
    materiality.validate_policy(policy)
    if stage not in materiality.STAGES:raise ValueError("unsupported stage")
    sk=scope_key(scope);asof=materiality.date_iso(as_of);known=materiality.date_iso(known_at)
    if not isinstance(approvals,list) or len(approvals)>100:raise ValueError("approval history required")
    seen=set();visible=[]
    for row in approvals:
        fields(row,["id","scope","version","supersedes","effective_on","recorded_on","terms","status"])
        rid=materiality.identifier(row["id"])
        if rid in seen:raise ValueError("duplicate approval ID")
        seen.add(rid)
        if scope_key(row["scope"])!=sk:continue
        if type(row["version"]) is not int or row["version"]<1:raise ValueError("invalid approval version")
        eff=materiality.date_iso(row["effective_on"]);rec=materiality.date_iso(row["recorded_on"])
        if row["status"] not in ("authorized","proposed","withdrawn"):raise ValueError("invalid approval status")
        if eff<=asof and rec<=known and row["status"]!="proposed":visible.append(row)
    visible.sort(key=lambda x:x["version"])
    prior=None
    for row in visible:
        if row["version"]!=(1 if prior is None else prior["version"]+1) or row["supersedes"]!=(None if prior is None else prior["id"]):
            return {"status":"unresolved","reason":"ambiguous_or_incomplete_approval_history","checks":[]}
        if not isinstance(row["terms"],dict) or set(row["terms"])-KEYS:
            raise ValueError("unsupported approval term")
        if prior and (row["effective_on"]<prior["effective_on"] or not set(prior["terms"])<=set(row["terms"])):
            return {"status":"unresolved","reason":"revision_drops_terms_or_backdates","checks":[]}
        prior=row
    if prior is None or prior["status"]!="authorized":
        return {"status":"unresolved","reason":"no_current_authorized_record","checks":[]}
    if not isinstance(observed,dict) or set(observed)-KEYS:raise ValueError("unsupported observations")
    checks=[];visible_rows=[];expected=prior["terms"]
    # Policy check ids are term keys. Missing required approval and observation
    # become indeterminate rather than a match or a violation.
    for key in policy["checks"]:
        if key not in KEYS:raise ValueError("unknown approval check")
        e=expected.get(key);o=observed.get(key);refs=[];state="indeterminate";reason="missing_or_unreviewed_term";lo=hi=actual=None;approved_class=None
        try:
            if e is not None:
                fields(e,["rule","evidence","review_status"],["security_class"])
                if "security_class" in e:approved_class=value("security_class",e["security_class"])
                ref=anchor(docs,e,True,key);lo,hi=_bound(key,e["rule"])
                refs.append({**{k:ref[k] for k in ("document_id","section_id","quote")},"purpose":"expected"})
            if o is not None:
                fields(o,["scope","value","evidence","review_status"],["security_class"])
                observed_class=value("security_class",o["security_class"]) if "security_class" in o else None
                if approved_class!=observed_class:raise ValueError("security class binding mismatch")
                if scope_key(o["scope"])!=sk:raise ValueError("observation scope mismatch")
                ref=anchor(docs,o,False);actual=value(key,o["value"])
                refs.append({**{k:ref[k] for k in ("document_id","section_id","quote")},"purpose":"observed"})
            if lo is not None and actual is not None:
                state="match" if (lo<=actual<=hi if key in NUMERIC else actual==lo) else "mismatch"
                reason="within_stipulated_approval" if state=="match" else "outside_stipulated_approval"
        except (ValueError,TypeError,KeyError):state="indeterminate";reason="invalid_or_unreviewed_evidence_or_scope"
        row={"check_id":key,"state":state,"description":key+": "+reason,"evidence":refs}
        if key=="investment_amount" and state=="mismatch":
            # Amount above approved max is modeled adverse; amount below min
            # is a mismatch, but no assumed economic loss.
            row["impact"]={"kind":"cash","expected_usd":str(hi),"observed_usd":str(actual),
                           "adverse_when":"higher","assumption":"Conditional cash outlay above upper approved bound only."}
        checks.append(row)
        visible_rows.append({"term":key,"state":state,"reason":reason,"approved_min":lo,"approved_max":hi,"observed":actual,
                             **({"approved_security_class":approved_class} if approved_class is not None else {})})
    risk=None
    # Use the existing engine, not a new severity framework. Only on a real
    # reviewed positive approved commitment bound and explicit USD policy.
    commitment=next((x["approved_max"] for x in visible_rows if x["term"]=="investment_amount"),None)
    if commitment and isinstance(commitment,F) and commitment>0:
        # Build materiality's source registry only from assurance-eligible docs.
        registry=[{"document_id":d["id"],"role":"baseline" if d["role"]=="ic" else "draft",
                    "sections":[{"section_id":s["id"],"text":s["text"]} for s in d["sections"]]}
                  for d in docs.values() if d["projection_state"]=="available" and d["sections"]]
        risk=materiality.evaluate(policy,{"transaction_id":scope["investment_id"],"as_of":as_of,"stage":stage,
              "currency":"USD","committed_usd":str(commitment),"documents":registry,"checks":checks})
    return encode({"status":"conditional_review","approval_id":prior["id"],"approval_version":prior["version"],
                   "scope":scope,"as_of":as_of,"known_at":known_at,"checks":visible_rows,"risk":risk,
                   "unassessed_approved_terms":sorted(set(expected)-set(policy["checks"])),
                   "human_signoff_required":True,"limitations":"Reviewer-stipulated term values and scopes; exact source spans do not independently prove semantic support, authority or enforceability."})
