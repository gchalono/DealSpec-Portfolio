"""Deterministic preliminary policy triage for source-linked, structured findings.
No document interpretation, legal conclusions, probability model or closing authorization.
"""
from __future__ import annotations
from fractions import Fraction
from datetime import date
import argparse, hashlib, json, re
from collections import Counter
from pathlib import Path
from .economic_oracle import waterfall, VERSION as ORACLE_VERSION
from .economic_oracle import encode as oracle_encode

LEVELS=("info","low","medium","high","critical")
STATES=("match","mismatch","indeterminate")
ROLES=("baseline","draft","support","both")
STAGES=("preclose","postclose")
def strict_pairs(pairs):
    out={}
    for k,v in pairs:
        if k in out:raise ValueError(f"duplicate key: {k}")
        out[k]=v
    return out
def read(path):
    return json.loads(Path(path).read_text(),object_pairs_hook=strict_pairs,parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))
def dump(x):return json.dumps(x,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False)
def hash_obj(x):return hashlib.sha256(dump(x).encode()).hexdigest()
def require(obj,keys,optional=()):
    if not isinstance(obj,dict) or not set(keys)<=obj.keys() or set(obj)-set(keys)-set(optional):
        raise ValueError(f"invalid fields: expected {keys}, optional {optional}")
def identifier(x):
    if not isinstance(x,str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}",x):raise ValueError("invalid identifier")
    return x
def string(x):
    if not isinstance(x,str) or not x.strip():raise ValueError("expected nonblank string")
    return x
def number(x,positive=False):
    if type(x) is int: s=str(x)
    elif isinstance(x,str):s=x
    else:raise ValueError("exact integer or rational string required")
    if len(s)>100 or not re.fullmatch(r"-?\d+(?:\.\d+|/\d+)?",s):raise ValueError("invalid rational")
    try:v=Fraction(s)
    except ZeroDivisionError:raise ValueError("zero denominator") from None
    if v<0 or (positive and v==0):raise ValueError("invalid nonnegative/positive quantity")
    return v
def date_iso(x):
    if not isinstance(x,str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}",x):raise ValueError("invalid ISO date")
    return date.fromisoformat(x)
def norm(x):return " ".join(x.casefold().split())
def maxlevel(*levels):return max(levels,key=LEVELS.index)

def validate_policy(p):
    require(p,["policy_id","version","currency","thresholds","checks"])
    identifier(p["policy_id"]);string(p["version"])
    if p["currency"]!="USD":raise ValueError("only USD supported")
    t=p["thresholds"]
    require(t,["medium","high","critical"])
    prev=(Fraction(-1),Fraction(-1))
    for level in ("medium","high","critical"):
        require(t[level],["usd","commitment_bps"])
        cur=(number(t[level]["usd"],True),number(t[level]["commitment_bps"],True))
        if any(a<=b for a,b in zip(cur,prev)):raise ValueError("thresholds must strictly increase")
        prev=cur
    if not isinstance(p["checks"],dict) or not p["checks"]:raise ValueError("checks required")
    for id,c in p["checks"].items():
        identifier(id)
        require(c,["category","severity_floor","hard_gate","impact_required","required_stages"])
        string(c["category"])
        if c["severity_floor"] not in LEVELS[1:]:raise ValueError("bad severity floor")
        if type(c["hard_gate"]) is not bool or type(c["impact_required"]) is not bool:raise ValueError("bad gate flags")
        if not isinstance(c["required_stages"],list) or not c["required_stages"] or any(s not in STAGES for s in c["required_stages"]) or len(set(c["required_stages"]))!=len(c["required_stages"]):raise ValueError("invalid stages")
    for stage in STAGES:
        if not any(stage in c["required_stages"] for c in p["checks"].values()):raise ValueError(f"no required checks for {stage}")
    return p

def documents_registry(docs):
    if not isinstance(docs,list):raise ValueError("documents must be array")
    idx={}; hashes={}
    for d in docs:
        require(d,["document_id","role","sections"]);id=identifier(d["document_id"])
        if id in hashes or d["role"] not in ROLES or not isinstance(d["sections"],list) or not d["sections"]:raise ValueError("duplicate or invalid document")
        for s in d["sections"]:
            require(s,["section_id","text"]); key=(id,identifier(s["section_id"]));text=string(s["text"])
            if key in idx:raise ValueError("duplicate section")
            idx[key]=(d["role"],text)
        hashes[id]=hash_obj(d)
    return idx,hashes

def validate_evidence(refs,idx,state):
    if not isinstance(refs,list) or len(refs)>30:return False,["invalid_evidence_array"]
    problems=[];purposes=set();seen=set()
    for r in refs:
        try:
            require(r,["document_id","section_id","quote","purpose"])
            key=(identifier(r["document_id"]),identifier(r["section_id"]))
            purpose=r["purpose"];quote=norm(string(r["quote"]))
            if purpose not in ("expected","observed","context") or len(quote)<6 or len(quote)>400 or key not in idx:raise ValueError("bad reference")
            role,text=idx[key]
            if quote not in norm(text):raise ValueError("quote not found")
            if purpose=="expected" and role not in ("baseline","both"):raise ValueError("expected source role")
            if purpose=="observed" and role not in ("draft","support","both"):raise ValueError("observed source role")
            anchor=(*key,quote)
            if anchor in seen:raise ValueError("same anchor used twice")
            if any(k1==key[0] and k2==key[1] and (quote in q or q in quote) for k1,k2,q in seen):raise ValueError("overlapping anchor used twice")
            seen.add(anchor);purposes.add(purpose)
        except (ValueError,TypeError):problems.append("invalid_reference")
    if state in ("match","mismatch") and not {"expected","observed"}<=purposes:problems.append("missing_expected_or_observed_evidence")
    if state=="indeterminate" and not purposes:problems.append("missing_gap_evidence")
    return not problems,sorted(set(problems))

def cash_impact(impact):
    require(impact,["kind","expected_usd","observed_usd","adverse_when","assumption"])
    expected=number(impact["expected_usd"]);actual=number(impact["observed_usd"]);string(impact["assumption"])
    if impact["adverse_when"] not in ("higher","lower"):raise ValueError("bad adverse direction")
    signed=(actual-expected) if impact["adverse_when"]=="higher" else (expected-actual)
    return {"kind":"cash","adverse_lower_usd":max(Fraction(0),signed),"adverse_upper_usd":max(Fraction(0),signed),"signed_adverse_usd":signed,"expected_usd":expected,"observed_usd":actual,"assumption":impact["assumption"]}

def allocation_reconciliation(result, net, groups):
    """Check every returned profile, not only the first or the investor payout.
    The oracle uses exact rationals; any nonzero residual is unresolved.
    """
    checks=[]
    for profile in result["profiles"]:
        row={"status":"invalid_allocation","allocated_usd":None,"unallocated_usd":None}
        try:
            payouts=profile["payouts"]
            residual=profile["unallocated"]
            if not isinstance(payouts,dict) or set(payouts)!=groups:
                raise ValueError("incompatible payout groups")
            amounts=[*payouts.values(),residual]
            if any(type(v) not in (int,Fraction) or v<0 for v in amounts):
                raise ValueError("invalid allocation amount")
            allocated=sum(payouts.values(),Fraction(0))
            row.update(allocated_usd=allocated,unallocated_usd=residual)
            if allocated+residual!=net:
                row["reason"]="proceeds_not_reconciled"
            elif residual:
                row.update(status="incomplete_allocation",reason="unallocated_proceeds")
            else:
                row["status"]="complete"
        except (ValueError,TypeError,KeyError):
            row["reason"]="invalid_profile_or_payout_groups"
        checks.append(row)
    return checks

def waterfall_impact(impact):
    require(impact,["kind","investor_group","scenarios","assumption"])
    investor=identifier(impact["investor_group"]);string(impact["assumption"])
    if not isinstance(impact["scenarios"],list) or not 1<=len(impact["scenarios"])<=20:raise ValueError("1-20 scenarios required")
    results=[];seen=set()
    for s in impact["scenarios"]:
        require(s,["id","baseline","draft"]);id=identifier(s["id"])
        if id in seen:raise ValueError("duplicate scenario")
        seen.add(id)
        a,b=s["baseline"],s["draft"]
        if not isinstance(a,dict) or not isinstance(b,dict) or a.get("kind")!="waterfall" or b.get("kind")!="waterfall" or number(a.get("net_proceeds"))!=number(b.get("net_proceeds")):raise ValueError("same net exit proceeds required")
        x,y=waterfall(a),waterfall(b)
        net=number(a["net_proceeds"])
        groups_a=set(a["common"]) | {r["id"] for r in a["preferred"]}
        groups_b=set(b["common"]) | {r["id"] for r in b["preferred"]}
        if groups_a!=groups_b or investor not in groups_a:
            raise ValueError("incompatible payout groups")
        reconciliation={"baseline":allocation_reconciliation(x,net,groups_a),
                        "draft":allocation_reconciliation(y,net,groups_b)}
        base={"id":id,"net_proceeds":net,"baseline_status":x["status"],
              "draft_status":y["status"],"allocation_reconciliation":reconciliation}
        if not x["profiles"] or not y["profiles"]:
            results.append({**base,"status":"unsupported_no_stable_profile"});continue
        statuses={r["status"] for side in reconciliation.values() for r in side}
        if statuses!={"complete"}:
            status="unsupported_invalid_allocation" if "invalid_allocation" in statuses else "incomplete_allocation"
            results.append({**base,"status":status});continue
        expected=[r["payouts"][investor] for r in x["profiles"]];actual=[r["payouts"][investor] for r in y["profiles"]]
        lo,hi=min(expected)-max(actual),max(expected)-min(actual)
        results.append({**base,"status":"modeled",
            "baseline_payout_range":[min(expected),max(expected)],"draft_payout_range":[min(actual),max(actual)],
            "signed_adverse_range":[lo,hi],"adverse_lower_usd":max(Fraction(0),lo),"adverse_upper_usd":max(Fraction(0),hi)})
    modeled=[r for r in results if r["status"]=="modeled"]
    complete=len(modeled)==len(results)
    return {"kind":"waterfall","oracle_version":ORACLE_VERSION,"assumption":impact["assumption"],
        "coverage":"complete" if complete else "partial_or_unsupported",
        "adverse_lower_usd":max(r["adverse_lower_usd"] for r in modeled) if complete else None,
        "adverse_upper_usd":max(r["adverse_upper_usd"] for r in modeled) if complete else None,
        "modeled_scenario_max_adverse_usd":max((r["adverse_upper_usd"] for r in modeled),default=None),
        "scenarios":results}

def materiality(impact,commitment,thresholds):
    if impact is None:return None
    if impact["kind"]=="cash":r=cash_impact(impact)
    elif impact["kind"]=="waterfall":r=waterfall_impact(impact)
    else:raise ValueError("unsupported impact kind")
    upper=r["adverse_upper_usd"]
    # Partial coverage has no overall bound, but a fully allocated scenario
    # can still independently warrant escalation under the policy.
    hi=upper if upper is not None else r.get("modeled_scenario_max_adverse_usd")
    if hi is None:return {**r,"severity":None,"upper_commitment_bps":None}
    bps=hi*10000/commitment
    severity="low" if hi>0 else "info"
    for level in ("medium","high","critical"):
        t=thresholds[level]
        if hi>=number(t["usd"]) or bps>=number(t["commitment_bps"]):severity=level
    return {**r,"severity":severity,"upper_commitment_bps":bps if upper is not None else None,
            **({"severity_basis":"modeled_scenarios_only"} if upper is None else {})}

def evaluate(policy,tx):
    p=validate_policy(policy)
    require(tx,["transaction_id","as_of","stage","currency","committed_usd","documents","checks"])
    identifier(tx["transaction_id"]);date_iso(tx["as_of"]);stage=tx["stage"]
    if stage not in STAGES or tx["currency"]!=p["currency"]:raise ValueError("invalid stage or currency")
    commitment=number(tx["committed_usd"],True)
    idx,hashes=documents_registry(tx["documents"])
    if not isinstance(tx["checks"],list):raise ValueError("checks must be array")
    supplied={}
    for r in tx["checks"]:
        require(r,["check_id","state","description","evidence"],["impact"])
        id=identifier(r["check_id"]);string(r["description"])
        if id not in p["checks"] or id in supplied or r["state"] not in STATES:raise ValueError("unknown/duplicate check or state")
        if r["state"]!="mismatch" and "impact" in r:raise ValueError("impact only for discrepancy")
        supplied[id]=r
    rows=[]
    for id,c in p["checks"].items():
        required=stage in c["required_stages"]
        if id not in supplied and not required:continue
        r=supplied.get(id)
        problems=[];impact=None
        if r is None:state="indeterminate";problems=["missing_required_check"]
        else:
            ok,problems=validate_evidence(r["evidence"],idx,r["state"])
            state=r["state"] if ok else "indeterminate"
            if state=="mismatch" and "impact" in r:
                try:impact=materiality(r["impact"],commitment,p["thresholds"])
                except (ValueError,TypeError,KeyError,ArithmeticError):problems.append("unsupported_or_invalid_impact")
            if state=="mismatch" and c["impact_required"] and impact is None:problems.append("impact_required_but_unquantified")
        impact_uncertain=bool(state=="mismatch" and ((c["impact_required"] and impact is None) or "unsupported_or_invalid_impact" in problems or (impact and impact.get("coverage")=="partial_or_unsupported")))
        if impact and impact.get("coverage")=="partial_or_unsupported":problems.append("partial_scenario_coverage")
        if state=="match":severity="info";action="none"
        elif state=="indeterminate":
            severity=maxlevel(c["severity_floor"],"high" if c["hard_gate"] else "medium")
            action="hold" if c["hard_gate"] or severity=="critical" else "review"
        else:
            severity=maxlevel(c["severity_floor"],impact["severity"] if impact and impact["severity"] else "info","high" if impact_uncertain else "info")
            action="hold" if c["hard_gate"] or severity=="critical" else "review"
        rows.append({"check_id":id,"category":c["category"],"required":required,"hard_gate":c["hard_gate"],"submitted_state":r["state"] if r else None,"state":state,
            "severity":severity,"action":action,"reasons":sorted(set(problems)),"description":r["description"] if r else "Required assessment missing.",
            "evidence":r["evidence"] if r else [],"economic_impact":impact,"impact_uncertain":impact_uncertain})
    rows.sort(key=lambda r:(-LEVELS.index(r["severity"]),0 if r["action"]=="hold" else 1,r["check_id"]))
    sev=maxlevel(*(r["severity"] for r in rows));actions=Counter(r["action"] for r in rows)
    known=[v for r in rows if (impact:=r["economic_impact"]) is not None
           and (v:=impact.get("modeled_scenario_max_adverse_usd",impact["adverse_upper_usd"])) is not None]
    return oracle_encode({"engine_version":"0.1.0","transaction_id":tx["transaction_id"],"as_of":tx["as_of"],"stage":stage,
        "policy_id":p["policy_id"],"policy_version":p["version"],"policy_sha256":hash_obj(p),"input_sha256":hash_obj(tx),"document_hashes":hashes,
        "triage":"hold_for_resolution" if actions["hold"] else "review_required" if actions["review"] else "no_policy_exception_detected",
        "severity":sev,"severity_ordinal":LEVELS.index(sev),"human_signoff_required":True,"checks":rows,
        "counts":{"checks":len(rows),"matched":sum(r["state"]=="match" for r in rows),"mismatches":sum(r["state"]=="mismatch" for r in rows),"unresolved":sum(r["state"]=="indeterminate" for r in rows),"holds":actions["hold"],"reviews":actions["review"]},
        "largest_single_modeled_adverse_usd":max(known) if known else None,
        "total_transaction_loss_usd":None,"unquantified_required_impacts":sum(r["impact_uncertain"] for r in rows),
        "limitations":["Policy triage, not legal materiality, enforceability, investment recommendation or closing authorization.","Source anchor matching does not validate semantic correctness or authenticity.","Scenario maxima are not expected losses and cannot be summed across findings.","Deal-specific policy and evidence mappings require qualified human approval."]})

if __name__=="__main__":
    a=argparse.ArgumentParser(description=__doc__);a.add_argument("policy");a.add_argument("transaction");a.add_argument("--out")
    args=a.parse_args()
    try:
        result=evaluate(read(args.policy),read(args.transaction));s=json.dumps(result,indent=2,sort_keys=True)+"\n"
        if args.out:
            with Path(args.out).open("x") as f:f.write(s)
        else:print(s,end="")
    except (ValueError,TypeError,KeyError,ArithmeticError) as e:a.exit(2,f"invalid input: {e}\n")
