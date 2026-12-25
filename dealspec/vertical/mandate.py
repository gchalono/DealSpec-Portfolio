"""Bounded fund mandate checks; explicitly stipulated reviewed facts only."""
from fractions import Fraction as F
from collections import Counter
from .approval import scope_key
from .runtime.financing import n
from .runtime.economic_oracle import fields,encode
from .runtime.materiality import date_iso,identifier
from .semantic import verify_reference

RULES={"max_investment","max_concentration","stages","geographies","sectors",
       "investment_period","min_follow_on_reserve","allowed_allocation_funds","required_approvals"}
def _strings(x):
    if not isinstance(x,list) or len(x)>100 or any(not isinstance(v,str) or not v.strip() for v in x) or len(set(x))!=len(x):
        raise ValueError("invalid explicit set")
    return set(x)
def _anchor(docs,record):
    if record["review_status"]!="reviewed":raise ValueError("not reviewed")
    return verify_reference(docs,record["evidence"],max_length=400)

def evaluate_mandate(scope,policy,observations,waivers,docs,*,as_of,known_at):
    """Evidence provenance is checked; substantive factual review is stipulated.

    No default thresholds, NAV definition, reserve metric, or missing approval inference.
    """
    sk=scope_key(scope);asof=date_iso(as_of);known=date_iso(known_at)
    fields(policy,["id","fund_id","effective_on","recorded_on","rules"])
    identifier(policy["id"])
    if (policy["fund_id"]!=scope["fund_id"] or date_iso(policy["effective_on"])>asof
            or date_iso(policy["recorded_on"])>known):
        return {"status":"unresolved","reason":"mandate_not_applicable_or_visible","checks":[]}
    if not isinstance(policy["rules"],dict) or not policy["rules"] or set(policy["rules"])-RULES:
        raise ValueError("invalid rules")
    if not isinstance(observations,dict) or not isinstance(waivers,list) or len(waivers)>100:
        raise ValueError("invalid observations or waivers")
    # Immutable IDs cannot identify two distinct visible waiver records.
    # Unknown/unparseable recorded dates do not authorize either record.
    waiver_counts=Counter()
    for w in waivers:
        try:
            wid=identifier(w["id"])
            if date_iso(w["recorded_on"])<=known:waiver_counts[wid]+=1
        except (KeyError,ValueError,TypeError):
            continue
    duplicate_ids=sorted(k for k,v in waiver_counts.items() if v>1)
    def fact(key):
        r=observations[key];fields(r,["scope","value","review_status","evidence"])
        if scope_key(r["scope"])!=sk:raise ValueError("observation scope mismatch")
        refs.append(_anchor(docs,r));return r["value"]
    checks=[]
    for key,row in policy["rules"].items():
        fields(row,["limit","review_status","evidence"]);limit=row["limit"]
        refs=[];actual=None;state="indeterminate";reason="missing_or_unreviewed_input"
        try:
            refs.append(_anchor(docs,row))
            if key=="max_investment":
                actual=n(fact("investment_amount"),"amount");ok=actual<=n(limit,"maximum")
            elif key=="max_concentration":
                maximum=n(limit,"concentration")
                if maximum>1:raise ValueError("maximum is a fraction")
                # Both exposure and denominator must be separately attested for
                # the same scope and convention, already projected post-investment.
                actual=n(fact("post_investment_exposure"),"exposure")/n(fact("post_investment_denominator"),"denominator",True)
                ok=actual<=maximum
            elif key in ("stages","geographies","sectors"):
                actual=fact({"stages":"stage","geographies":"geography","sectors":"sector"}[key])
                if not isinstance(actual,str) or not actual:raise ValueError("unknown category")
                ok=actual in _strings(limit)
            elif key=="investment_period":
                fields(limit,["start","end"]);start,end=date_iso(limit["start"]),date_iso(limit["end"])
                if end<start:raise ValueError("invalid period")
                actual=fact("investment_date");ok=start<=date_iso(actual)<=end
            elif key=="min_follow_on_reserve":
                actual=n(fact("post_investment_available_reserve"),"reserve");ok=actual>=n(limit,"minimum reserve")
            elif key=="allowed_allocation_funds":
                actual=sorted(_strings(fact("allocation_funds")))
                if scope["fund_id"] not in actual:raise ValueError("allocation missing subject fund")
                ok=set(actual)<=_strings(limit)
            else:
                required=_strings(limit);actual=sorted(_strings(fact("affirmative_approvals")))
                if not required<=set(actual):
                    # Missing affirmative approval record cannot establish
                    # refusal or breach, even with a known requirement.
                    raise ValueError("required approval evidence incomplete")
                ok=True
            state="within_stipulated_limit" if ok else "outside_stipulated_limit"
            reason="conditional_comparison"
        except (KeyError,ValueError,TypeError,ZeroDivisionError):pass
        waiver_ids=[]
        # A waiver is tied to one mandate revision ID, scope, rule, expiry and
        # exact observed value. No blanket waiver, and never waive unknown facts.
        if state=="outside_stipulated_limit":
            for w in waivers:
                try:
                    fields(w,["id","policy_id","scope","rule","effective_on","recorded_on","expires_on",
                              "observed_value","review_status","evidence"])
                    if identifier(w["id"]) in duplicate_ids:continue
                    if (w["policy_id"]!=policy["id"] or w["rule"]!=key or scope_key(w["scope"])!=sk
                            or not date_iso(w["effective_on"])<=asof<=date_iso(w["expires_on"])
                            or date_iso(w["recorded_on"])>known):continue
                    target=n(w["observed_value"],"waived value") if isinstance(actual,F) else w["observed_value"]
                    if target!=actual:continue
                    refs.append(_anchor(docs,w));waiver_ids.append(identifier(w["id"]))
                except (KeyError,ValueError,TypeError):continue
        checks.append({"rule":key,"state":state,"reason":reason,"observed":actual,"limit":limit,
                       "applicable_waiver_ids":sorted(set(waiver_ids)),"evidence":refs})
    return encode({"status":"conditional_review","policy_id":policy["id"],"scope":scope,"checks":checks,
                   "conflicting_waiver_ids":duplicate_ids,"human_signoff_required":True,"limitations":"No compliance certification; approved source meaning, fund accounting, allocation completeness and measurement conventions are stipulated by reviewer."})
