"""Offline bitemporal register for stipulated, evidence-linked investor rights.
Does not interpret agreements or determine legal enforceability.
"""
from __future__ import annotations
import argparse, calendar, csv, hashlib, json, re
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

RIGHT_KINDS={"information","pro_rata","board","observer","consent","mfn","other","inspection","participation","protective_provision","transfer","rofr","co_sale","major_investor","side_letter"}
EVENTS={"grant","amend","terminate","confirm","review_required","round","notice","completion","exception_open","exception_close","waive_obligation"}
SEVERITIES=("low","medium","high","critical")
MAX_PERIODS=600

def strict_pairs(pairs):
    out={}
    for k,v in pairs:
        if k in out:raise ValueError(f"duplicate key {k}")
        out[k]=v
    return out
def read(path):
    return json.loads(Path(path).read_text(),object_pairs_hook=strict_pairs,parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))
def dump(x):return json.dumps(x,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False)
def sha(x):return hashlib.sha256(dump(x).encode()).hexdigest()
def require(obj,required,optional=()):
    if not isinstance(obj,dict) or not set(required)<=obj.keys() or set(obj)-set(required)-set(optional):raise ValueError(f"expected {required}; optional {optional}")
def ident(x):
    if not isinstance(x,str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}",x):raise ValueError("invalid ID")
    return x
def string(x):
    if not isinstance(x,str) or not x.strip():raise ValueError("nonblank text required")
    return x
def day(x):
    if not isinstance(x,str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}",x):raise ValueError("invalid date")
    return date.fromisoformat(x)
def integer(x,lo=0,hi=10000):
    if type(x) is not int or not lo<=x<=hi:raise ValueError("invalid integer")
    return x
def norm(x):return " ".join(x.casefold().split())

def terms(t):
    require(t,["kind","description","schedule"],["expires_on","conditions","exceptions"])
    if t["kind"] not in RIGHT_KINDS:raise ValueError("unknown right kind")
    string(t["description"])
    if "expires_on" in t:day(t["expires_on"])
    for key in ("conditions","exceptions"):
        if key in t:
            if not isinstance(t[key],list) or len(t[key])>30 or any(not isinstance(q,str) or not q.strip() or len(q)>500 for q in t[key]):
                raise ValueError("invalid stipulated right qualifiers")
    s=t["schedule"]
    if not isinstance(s,dict):raise ValueError("schedule required")
    m=s.get("type")
    if m=="none":require(s,["type"])
    elif m=="recurring":
        require(s,["type","first_period_end","frequency_months","due_days"])
        d=day(s["first_period_end"])
        if d.day!=calendar.monthrange(d.year,d.month)[1]:raise ValueError("period end must be month-end")
        if s["frequency_months"] not in (1,3,6,12) or type(s["frequency_months"]) is not int:raise ValueError("unsupported frequency")
        integer(s["due_days"],0,730)
    elif m=="notice_window":
        require(s,["type","response_days"]);integer(s["response_days"],0,730)
        if t["kind"] not in ("pro_rata","participation","mfn","consent","other","rofr","co_sale","protective_provision","transfer","side_letter"):raise ValueError("unsupported notice-based kind")
    else:raise ValueError("unsupported schedule type")
    return t

def index_input(p):
    require(p,["portfolio_id","funds","companies","investments","documents","events"]);ident(p["portfolio_id"])
    def table(rows,keys):
        if not isinstance(rows,list):raise ValueError("expected array")
        out={}
        for r in rows:
            require(r,keys);id=ident(r["id"])
            if id in out:raise ValueError("duplicate ID")
            out[id]=r
        return out
    funds=table(p["funds"],["id","name"]);companies=table(p["companies"],["id","name"]);investments=table(p["investments"],["id","fund_id","company_id","holder_name"])
    for x in [*funds.values(),*companies.values()]:string(x["name"])
    for i in investments.values():
        if i["fund_id"] not in funds or i["company_id"] not in companies:raise ValueError("unknown investment relationship")
        string(i["holder_name"])
    docs=table(p["documents"],["id","company_id","investment_ids","title","recorded_on","sections"])
    anchors={}
    for d in docs.values():
        if d["company_id"] not in companies or not isinstance(d["investment_ids"],list) or not d["investment_ids"] or len(set(d["investment_ids"]))!=len(d["investment_ids"]):raise ValueError("invalid document scope")
        if any(i not in investments or investments[i]["company_id"]!=d["company_id"] for i in d["investment_ids"]):raise ValueError("document crosses company boundary")
        string(d["title"]);day(d["recorded_on"])
        for s in table(d["sections"],["id","text"]).values():anchors[d["id"],s["id"]]=string(s["text"])
    if not isinstance(p["events"],list):raise ValueError("events must be array")
    events={};order=set()
    for e in p["events"]:
        require(e,["id","investment_id","type","effective_on","recorded_on","sequence","evidence","payload"])
        id=ident(e["id"]);i=e["investment_id"]
        if i not in investments or e["type"] not in EVENTS or id in events:raise ValueError("unknown or duplicate event")
        eff,rec=day(e["effective_on"]),day(e["recorded_on"]);seq=integer(e["sequence"],0,1000000)
        if (i,eff,seq) in order:raise ValueError("duplicate investment/effective date/sequence")
        if e["type"] in ("round","notice","completion","exception_open","exception_close","review_required","confirm","waive_obligation") and rec<eff:raise ValueError("observed event cannot be recorded before occurrence")
        order.add((i,eff,seq));events[id]=e
        validate_payload(e)
    return funds,companies,investments,docs,anchors,events

def validate_payload(e):
    k=e["type"];p=e["payload"]
    if k=="grant":
        require(p,["right_id","terms"]);ident(p["right_id"]);terms(p["terms"])
    elif k in ("amend","terminate","confirm","review_required"):
        require(p,["right_id","expected_version","reason"],["terms","patch"] if k=="amend" else [])
        ident(p["right_id"]);integer(p["expected_version"],1,10000);string(p["reason"])
        if k=="amend":
            if ("terms" in p)==("patch" in p):raise ValueError("exactly one amendment form required")
            if "terms" in p:terms(p["terms"])
            else:
                patch=p["patch"]
                if not isinstance(patch,dict) or not patch or set(patch)-{"description","schedule","expires_on","conditions","exceptions"}:
                    raise ValueError("unsupported partial amendment")
    elif k=="round":require(p,["round_name"]);string(p["round_name"])
    elif k=="notice":require(p,["right_id","expected_version","notice_label"]);ident(p["right_id"]);integer(p["expected_version"],1,10000);string(p["notice_label"])
    elif k=="waive_obligation":
        require(p,["right_id","expected_version","obligation_id","reason"])
        ident(p["right_id"]);integer(p["expected_version"],1,10000);string(p["obligation_id"]);string(p["reason"])
    elif k=="completion":
        require(p,["obligation_id","outcome"],["expected_version","expected_source_event"])
        string(p["obligation_id"]);string(p["outcome"])
        if ("expected_version" in p)!=("expected_source_event" in p):
            raise ValueError("completion version and source event must be supplied together")
        if "expected_version" in p:
            integer(p["expected_version"],1,10000);ident(p["expected_source_event"])
    elif k=="exception_open":
        require(p,["exception_id","severity","description"]);ident(p["exception_id"]);string(p["description"])
        if p["severity"] not in SEVERITIES:raise ValueError("bad severity")
    elif k=="exception_close":require(p,["exception_id","resolution"]);ident(p["exception_id"]);string(p["resolution"])
    if k in ("grant","amend") and "expires_on" in p.get("terms",p.get("patch",{})) and day(p.get("terms",p.get("patch",{}))["expires_on"])<=day(e["effective_on"]):raise ValueError("expiry must follow effective date")

def evidence_ok(e,docs,anchors):
    refs=e["evidence"]
    if not isinstance(refs,list) or not 1<=len(refs)<=20:return False
    seen=set()
    for r in refs:
        try:
            require(r,["document_id","section_id","quote"])
            key=(ident(r["document_id"]),ident(r["section_id"]));q=norm(string(r["quote"]))
            if key not in anchors or e["investment_id"] not in docs[key[0]]["investment_ids"] or day(docs[key[0]]["recorded_on"])>day(e["recorded_on"]) or not 6<=len(q)<=500 or q not in norm(anchors[key]) or (*key,q) in seen:return False
            seen.add((*key,q))
        except (ValueError,TypeError):return False
    return True

def month_end_add(d,n):
    y,m=divmod(d.year*12+d.month-1+n,12);m+=1
    return date(y,m,calendar.monthrange(y,m)[1])

def replay(p,as_of,known_at,horizon_days=90):
    as_of,known_at=day(as_of),day(known_at);integer(horizon_days,0,366)
    funds,companies,investments,docs,anchors,events=index_input(p)
    rights={};obligations={};exceptions={};unresolved=[];audit=[];notices=[];completions=[];waivers=[]
    visible=[e for e in events.values() if day(e["recorded_on"])<=known_at and day(e["effective_on"])<=as_of]
    future=[e["id"] for e in events.values() if day(e["recorded_on"])<=known_at and day(e["effective_on"])>as_of]
    # Sort within each investment and combine deterministic cross-investment order.
    visible.sort(key=lambda e:(e["investment_id"],e["effective_on"],e["sequence"],e["id"]))
    def reject(e,reason):
        unresolved.append({"event_id":e["id"],"investment_id":e["investment_id"],"reason":reason,"right_id":e["payload"].get("right_id")})
        audit.append({"event_id":e["id"],"status":"unresolved","reason":reason})
        key=(e["investment_id"],e["payload"].get("right_id"))
        if key in rights and rights[key]["status"]!="terminated":rights[key]["review_reasons"].append(reason+":"+e["id"])
        # An unresolved round or event without a right identifier requires investment-level review, not a false termination.
    def active_on(r,when):
        v=r["versions"][-1]
        return r["status"]!="terminated" and ("expires_on" not in v["terms"] or when<day(v["terms"]["expires_on"]))
    def record_version(r,e,amended_terms=None):
        v={"version":len(r["versions"])+1,"effective_on":e["effective_on"],"event_id":e["id"],"terms":e["payload"]["terms"] if amended_terms is None else amended_terms,"evidence":e["evidence"]}
        if amended_terms is not None and "patch" in e["payload"]:
            v["amended_fields"]=sorted(e["payload"]["patch"])
            v["inherits_version"]=len(r["versions"])
            # Original evidence remains in predecessor versions, linked by ID.
        r["versions"].append(v)
    def add_obligation(key,right,version,trigger,due,source,kind,provisional=False):
        oid=f"{key[0]}:{key[1]}:{source}"
        if oid in obligations:raise ValueError("duplicate generated obligation")
        obligations[oid]={"obligation_id":oid,"investment_id":key[0],"right_id":key[1],"version":version,"kind":kind,
          "trigger_on":trigger.isoformat(),"due_on":due.isoformat(),"source_event":right["versions"][version-1]["event_id"],
          "trigger_event":source if kind=="notice" else None,"provisional":provisional,"completion":None}
    for e in visible:
        i,k,pl,eff=e["investment_id"],e["type"],e["payload"],day(e["effective_on"])
        if not evidence_ok(e,docs,anchors):reject(e,"invalid_or_missing_evidence");continue
        key=(i,pl.get("right_id"))
        if k=="grant":
            if key in rights:reject(e,"duplicate_right_grant");continue
            r={"investment_id":i,"right_id":pl["right_id"],"status":"last_known_active","versions":[],"review_reasons":[],"review_history":[],"termination":None}
            record_version(r,e);rights[key]=r
        elif k=="round":
            for rk,r in rights.items():
                if rk[0]==i and active_on(r,eff):
                    r["review_reasons"].append("round_requires_review:"+e["id"])
                    r["review_history"].append({"event_id":e["id"],"decision":"review_required"})
        elif k in ("amend","terminate","confirm","review_required","notice"):
            if key not in rights:reject(e,"right_not_visible_or_unknown");continue
            r=rights[key]
            if not active_on(r,eff):reject(e,"right_not_active_at_event");continue
            if pl["expected_version"]!=len(r["versions"]):reject(e,"stale_right_version");continue
            if k=="amend":
                candidate=pl.get("terms")
                if "patch" in pl:
                    candidate={**r["versions"][-1]["terms"],**pl["patch"]}
                try:terms(candidate)
                except (ValueError,TypeError,KeyError):reject(e,"invalid_amended_terms");continue
                if candidate["kind"]!=r["versions"][-1]["terms"]["kind"]:reject(e,"right_kind_changed");continue
                record_version(r,e,candidate)
                # Amendments explicitly replace terms, but cannot silently resolve previously flagged uncertainty.
                r["review_history"].append({"event_id":e["id"],"decision":"amended"})
            elif k=="terminate":
                r["status"]="terminated";r["termination"]={"event_id":e["id"],"effective_on":e["effective_on"],"evidence":e["evidence"],"reason":pl["reason"]}
                r["review_history"].append({"event_id":e["id"],"decision":"terminated"})
            elif k=="confirm":
                r["review_reasons"]=[];r["review_history"].append({"event_id":e["id"],"decision":"confirmed","reason":pl["reason"],"evidence":e["evidence"]})
            elif k=="review_required":
                r["review_reasons"].append("explicit_review:"+e["id"]);r["review_history"].append({"event_id":e["id"],"decision":"review_required","reason":pl["reason"]})
            else:
                v=r["versions"][-1];s=v["terms"]["schedule"]
                if s["type"]!="notice_window":reject(e,"notice_for_nonwindow_right");continue
                if v["terms"].get("conditions") or v["terms"].get("exceptions"):reject(e,"conditional_notice_requires_review");continue
                notices.append((key,r,v["version"],eff,eff+timedelta(days=s["response_days"]),e["id"],bool(r["review_reasons"])))
        elif k=="completion":completions.append(e)
        elif k=="waive_obligation":waivers.append(e)
        elif k=="exception_open":
            ek=(i,pl["exception_id"])
            if ek in exceptions:reject(e,"duplicate_exception");continue
            exceptions[ek]={"investment_id":i,"exception_id":pl["exception_id"],"severity":pl["severity"],"description":pl["description"],"opened_on":e["effective_on"],"open_event":e["id"],"open_evidence":e["evidence"],"resolution":None}
        elif k=="exception_close":
            ek=(i,pl["exception_id"])
            if ek not in exceptions or exceptions[ek]["resolution"] is not None:reject(e,"unknown_or_closed_exception");continue
            exceptions[ek]["resolution"]={"event_id":e["id"],"on":e["effective_on"],"description":pl["resolution"],"evidence":e["evidence"]}
        if k not in ("completion","waive_obligation"):audit.append({"event_id":e["id"],"status":"applied","type":k})
    # Recurring obligations accrue against the term version effective on the period end.
    # Old accrued items remain; a later amendment/termination cannot erase them.
    for key,r in rights.items():
        versions=r["versions"]
        for j,v in enumerate(versions):
            s=v["terms"]["schedule"]
            if v["terms"].get("conditions") or v["terms"].get("exceptions"):continue
            if s["type"]!="recurring":continue
            start=day(v["effective_on"]);end=as_of+timedelta(days=1)
            if j+1<len(versions):end=min(end,day(versions[j+1]["effective_on"]))
            if r["termination"]:end=min(end,day(r["termination"]["effective_on"]))
            if "expires_on" in v["terms"]:end=min(end,day(v["terms"]["expires_on"]))
            period=day(s["first_period_end"]);count=0
            while period<end:
                count+=1
                if count>MAX_PERIODS:raise ValueError("recurrence exceeds supported horizon")
                if period>=start:add_obligation(key,r,v["version"],period,period+timedelta(days=s["due_days"]),"period-"+period.isoformat(),"recurring")
                period=month_end_add(period,s["frequency_months"])
        # Project periods within the horizon under the latest effective terms (not accrued obligations).
        if active_on(r,as_of) and versions[-1]["terms"]["schedule"]["type"]=="recurring" and not (versions[-1]["terms"].get("conditions") or versions[-1]["terms"].get("exceptions")):
            v=versions[-1];s=v["terms"]["schedule"];period=day(s["first_period_end"])
            count=0
            while period<=as_of or period<day(v["effective_on"]):
                count+=1
                if count>MAX_PERIODS:raise ValueError("recurrence exceeds supported horizon")
                period=month_end_add(period,s["frequency_months"])
            end=day(v["terms"]["expires_on"]) if "expires_on" in v["terms"] else date.max
            while period<end and period+timedelta(days=s["due_days"])<=as_of+timedelta(days=horizon_days):
                add_obligation(key,r,v["version"],period,period+timedelta(days=s["due_days"]),"period-"+period.isoformat(),"recurring",True)
                period=month_end_add(period,s["frequency_months"])
    for key,r,version,trigger,due,eid,provisional in notices:add_obligation(key,r,version,trigger,due,eid,"notice",provisional)
    # Both event types are bitemporal observations over the same obligation.
    # Apply in effective-date/sequence order, not grouped by event type.
    for e in sorted(completions+waivers,key=lambda e:(e["investment_id"],e["effective_on"],e["sequence"],e["id"])):
        pl=e["payload"];o=obligations.get(pl["obligation_id"])
        if o is None or o["investment_id"]!=e["investment_id"] or day(e["effective_on"])<day(o["trigger_on"]):
            reject(e,"unknown_wrong_investment_or_premature_obligation_event");continue
        if o["trigger_event"] is not None:
            trigger=events[o["trigger_event"]]
            if day(trigger["recorded_on"])>day(e["recorded_on"]):
                reject(e,"obligation_trigger_not_known_when_observed");continue
            if e["effective_on"]==trigger["effective_on"] and e["sequence"]<=trigger["sequence"]:
                reject(e,"obligation_event_precedes_notice_trigger");continue
        # Recurring periods have no notice event, but the originating
        # grant/amendment still determines the earliest effective term.
        # On a period-end version change, a prior same-day observation
        # cannot complete or waive the newly accrued version's obligation.
        source=events[o["source_event"]]
        if e["effective_on"]==source["effective_on"] and e["sequence"]<=source["sequence"]:
            reject(e,"obligation_event_precedes_term_version");continue
        # A later-recorded retroactive source version cannot silently
        # appropriate an earlier completion or waiver. Day precision only;
        # same-recording-day ordering is not a sub-day knowledge timestamp.
        if day(source["recorded_on"])>day(e["recorded_on"]):
            reject(e,"obligation_version_not_known_when_observed");continue
        if e["type"]=="completion":
            if "expected_version" in pl and (pl["expected_version"]!=o["version"] or
                    pl["expected_source_event"]!=o["source_event"]):
                reject(e,"completion_version_or_source_mismatch");continue
            # Legacy free-form descriptions (including refusal) do not prove
            # completion. Require an explicit typed fulfillment assertion.
            if pl["outcome"]!="fulfilled":
                reject(e,"completion_outcome_not_explicit_fulfillment");continue
            if o["completion"] is not None or o.get("waiver"):
                reject(e,"duplicate_or_conflicting_completion");continue
            o["completion"]={"event_id":e["id"],"on":e["effective_on"],"outcome":pl["outcome"],"evidence":e["evidence"]}
            audit.append({"event_id":e["id"],"status":"applied","type":"completion"})
        else:
            # A waiver affects one accrued version-matched obligation only.
            if (o["right_id"]!=pl["right_id"] or o["version"]!=pl["expected_version"]
                    or o["completion"] is not None or o.get("waiver")):
                reject(e,"unknown_conflicting_or_out_of_scope_waiver");continue
            o["waiver"]={"event_id":e["id"],"on":e["effective_on"],"reason":pl["reason"],"evidence":e["evidence"]}
            audit.append({"event_id":e["id"],"status":"applied","type":"waive_obligation"})
    # Distinguish projected dates from accrued items and provisional rights.
    for key,r in rights.items():
        if r["status"]!="terminated" and not active_on(r,as_of):r["status"]="expired_by_stipulated_date"
        elif r["status"]!="terminated" and (r["versions"][-1]["terms"].get("conditions") or r["versions"][-1]["terms"].get("exceptions")):
            r["status"]="last_known_active_review_required"
            r["review_reasons"].append("stipulated_conditions_or_exceptions_require_adjudication")
        elif r["status"]!="terminated" and r["review_reasons"]:r["status"]="last_known_active_review_required"
        r["current_version"]=len(r["versions"])
        r["latest_terms"]=r["versions"][-1]["terms"]
    for o in obligations.values():
        r=rights[o["investment_id"],o["right_id"]];due=day(o["due_on"]);trigger=day(o["trigger_on"])
        o["right_review_pending"]=bool(r["review_reasons"])
        o["known_future_change_before_due"]=any(ev["investment_id"]==o["investment_id"] and ev["payload"].get("right_id")==o["right_id"] and ev["type"] in ("amend","terminate","review_required") and day(ev["effective_on"])<=due for ev in events.values() if ev["id"] in future)
        if o.get("waiver"):o["status"]="waived_stipulated_obligation"
        elif o["completion"]:
            o["status"]="completed_on_time" if day(o["completion"]["on"])<=due else "completed_late"
        elif trigger>as_of:o["status"]="projected"
        elif due<as_of:o["status"]="overdue_unverified"
        elif due==as_of:o["status"]="due_today"
        elif due<=as_of+timedelta(days=horizon_days):o["status"]="upcoming"
        else:o["status"]="future"
    def enrich(row):
        i=investments[row["investment_id"]]
        return {**row,"fund_id":i["fund_id"],"company_id":i["company_id"],"company_name":companies[i["company_id"]]["name"],"holder_name":i["holder_name"]}
    rightslist=[enrich(r) for _,r in sorted(rights.items())];obs=[enrich(o) for o in sorted(obligations.values(),key=lambda o:(o["due_on"],o["obligation_id"]))];ex=[enrich(e) for _,e in sorted(exceptions.items())]
    unresolved=[enrich(u) for u in unresolved]
    actions=[]
    for o in obs:
        if o["status"] in ("due_today","upcoming","overdue_unverified","projected"):
            actions.append({k:o[k] for k in ("investment_id","company_id","company_name","fund_id","obligation_id","right_id","status","due_on","right_review_pending","known_future_change_before_due")}|{"type":"obligation","description":"Confirm completion or review projected deadline; no actual breach inferred."})
    for r in rightslist:
        if r["review_reasons"] and r["status"] not in ("terminated","expired_by_stipulated_date"):
            actions.append({k:r[k] for k in ("investment_id","company_id","company_name","fund_id","right_id","status")}|{"type":"right_review","due_on":None,"description":"Reconcile current right; last-known terms retained."})
        expiry=r["latest_terms"].get("expires_on")
        if r["status"] in ("last_known_active","last_known_active_review_required") and expiry and as_of<day(expiry)<=as_of+timedelta(days=horizon_days):
            actions.append({k:r[k] for k in ("investment_id","company_id","company_name","fund_id","right_id")}|{"type":"right_expiry","status":"scheduled_expiry","due_on":expiry,"description":"Review documented sunset; no automatic renewal assumed."})
    registered={r["investment_id"] for r in rightslist}
    for iid in sorted(set(investments)-registered):
        i=investments[iid];actions.append({"investment_id":iid,"company_id":i["company_id"],"company_name":companies[i["company_id"]]["name"],"fund_id":i["fund_id"],"type":"coverage_review","status":"no_rights_registered","due_on":None,"description":"Confirm ingestion scope; absence of registered rights is not evidence of no rights."})
    for e in ex:
        if e["resolution"] is None:actions.append({k:e[k] for k in ("investment_id","company_id","company_name","fund_id","exception_id","severity","description")}|{"type":"exception","status":"open","due_on":None})
    for u in unresolved:actions.append({k:u[k] for k in ("investment_id","company_id","company_name","fund_id","event_id","right_id")}|{"type":"event_review","status":"unresolved","due_on":None,"description":u["reason"]})
    actions.sort(key=lambda x:(0 if x["type"]=="exception" and x.get("severity")=="critical" else 1 if x["status"]=="due_today" else 2 if x["status"]=="overdue_unverified" else 3 if x["type"] in ("right_review","event_review","coverage_review") or x.get("severity")=="high" else 4,x["due_on"] or "9999-12-31",x["investment_id"],x.get("obligation_id",x.get("right_id") or x.get("event_id",""))))
    counts={"companies":len(companies),"funds":len(funds),"investments":len(investments),"rights":len(rightslist),
        "right_status":dict(Counter(r["status"] for r in rightslist)),"obligation_status":dict(Counter(o["status"] for o in obs)),
        "open_exceptions":sum(e["resolution"] is None for e in ex),"unresolved_events":len(unresolved),"actions":len(actions)}
    per_company={}
    for cid,c in companies.items():
        rs=[r for r in rightslist if r["company_id"]==cid];os=[o for o in obs if o["company_id"]==cid]
        per_company[cid]={"name":c["name"],"rights":dict(Counter(r["status"] for r in rs)),"obligations":dict(Counter(o["status"] for o in os)),"open_exceptions":sum(e["company_id"]==cid and e["resolution"] is None for e in ex)}
    per_fund={}
    for fid,f in funds.items():
        rs=[r for r in rightslist if r["fund_id"]==fid];os=[o for o in obs if o["fund_id"]==fid]
        per_fund[fid]={"name":f["name"],"investments":sum(i["fund_id"]==fid for i in investments.values()),"rights":dict(Counter(r["status"] for r in rs)),"obligations":dict(Counter(o["status"] for o in os)),"open_exceptions":sum(e["fund_id"]==fid and e["resolution"] is None for e in ex)}
    registered={r["investment_id"] for r in rightslist}
    coverage=[{"investment_id":id,"status":"rights_registered_not_completeness_verified" if id in registered else "no_rights_registered_review_scope"} for id in sorted(investments)]
    audit.sort(key=lambda a:(events[a["event_id"]]["investment_id"],events[a["event_id"]]["effective_on"],events[a["event_id"]]["sequence"]))
    return {"engine_version":"0.1.0","portfolio_id":p["portfolio_id"],"as_of":as_of.isoformat(),"known_at":known_at.isoformat(),"horizon_days":horizon_days,"input_sha256":sha(p),
        "document_section_hashes":{id:sha(d) for id,d in docs.items() if day(d["recorded_on"])<=known_at},"counts":counts,"companies":per_company,"funds":per_fund,"coverage":coverage,"rights":rightslist,"obligations":obs,"exceptions":ex,"unresolved_events":unresolved,
        "known_future_event_ids":sorted(set(future)),"audit":audit,"action_queue":actions,"human_review_required":True,
        "limitations":["Structured stipulated events only; no legal interpretation or authenticity check.","Date arithmetic uses calendar days, no weekend/holiday adjustment.","Missing completion evidence does not prove breach; projected dates are not accrued obligations.","No implicit termination at restatement or financing; unresolved events require human review."]}

def write_csv(report,out):
    keys=["type","fund_id","company_id","company_name","investment_id","right_id","obligation_id","exception_id","event_id","status","due_on","severity","right_review_pending","known_future_change_before_due","description"]
    with Path(out).open("x",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=keys,extrasaction="ignore");w.writeheader()
        for a in report["action_queue"]:
            # Prevent formula injection if downstream opens CSV in a spreadsheet.
            w.writerow({k:("'"+v if isinstance(v,str) and v[:1] in ("=","+","-","@","\t","\r") else v) for k,v in a.items()})
if __name__=="__main__":
    a=argparse.ArgumentParser(description=__doc__);a.add_argument("portfolio");a.add_argument("--as-of",required=True);a.add_argument("--known-at",required=True);a.add_argument("--horizon",type=int,default=90);a.add_argument("--out");a.add_argument("--csv")
    args=a.parse_args()
    try:
        report=replay(read(args.portfolio),args.as_of,args.known_at,args.horizon)
        s=json.dumps(report,indent=2,sort_keys=True)+"\n"
        if args.out:
            with Path(args.out).open("x") as f:f.write(s)
        else:print(s,end="")
        if args.csv:write_csv(report,args.csv)
    except (ValueError,TypeError,KeyError,ArithmeticError) as e:a.exit(2,f"invalid input: {e}\n")
