"""One explicit synthetic investment workflow; local deterministic provider, no paid calls."""
from __future__ import annotations
import hashlib, json, re
from pathlib import Path
from fractions import Fraction
from html.parser import HTMLParser
from typing import Protocol
from .runtime import materiality, portfolio
from .runtime.economic_oracle import waterfall, encode

CONTEXT={"transaction_id":"DS-026","company":"Aster Labs (fictional)","company_id":"aster","fund_id":"northstar-i","fund":"Northstar Ventures Fund I LP","investment_id":"aster-northstar-i","as_of":"2026-12-21","known_at":"2026-12-21","round":"Series B draft","currency":"USD"}
SLOTS={"ic":"Investment Committee Approval","spa":"Stock Purchase Agreement","charter":"Amended & Restated Charter","side":"Series A Side Letter","ira":"Investors' Rights Agreement","seriesa":"Series A Closing Record","consent":"Closing Consent"}
MAX_DOC=300000
ECONOMICS_MODEL="voluntary-class-conversion-v1"
def sha(s):return hashlib.sha256(s.encode("utf-8")).hexdigest()
def digest(x):return sha(json.dumps(x,sort_keys=True,separators=(",",":"),ensure_ascii=False))
class TextHTML(HTMLParser):
    def __init__(self):super().__init__(convert_charrefs=True);self.parts=[];self.skip=0
    def handle_starttag(self,tag,attrs):
        if tag in ("script","style"):self.skip+=1
        elif not self.skip:self.parts.append(" ")
    def handle_endtag(self,tag):
        if tag in ("script","style") and self.skip:self.skip-=1
        elif not self.skip:self.parts.append(" ")
    def handle_data(self,data):
        if not self.skip:self.parts.append(data)
def ingest(slot,text,format="text"):
    if not isinstance(text,str) or not text.strip() or len(text)>MAX_DOC:raise ValueError("invalid document size or type")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,70}",slot):raise ValueError("invalid document identifier")
    raw_hash=sha(text)
    if format=="html":
        p=TextHTML();p.feed(text);text=" ".join("".join(p.parts).split())
    elif format!="text":raise ValueError("only UTF-8 text and HTML supported")
    if format=="text":text=text.replace("\r\n","\n").replace("\r","\n")
    sections=[]; headers=list(re.finditer(r"(?m)^\[([\w.-]{1,30})\]\s*",text))
    if headers:
        if text[:headers[0].start()].strip():sections.append({"id":"preamble","start":0,"end":headers[0].start(),"text":text[:headers[0].start()]})
        for i,m in enumerate(headers):
            end=headers[i+1].start() if i+1<len(headers) else len(text)
            while end>m.end() and text[end-1].isspace():end-=1
            sections.append({"id":m[1],"start":m.end(),"end":end,"text":text[m.end():end]})
    else:sections=[{"id":"text","start":0,"end":len(text),"text":text}]
    if len({s["id"] for s in sections})!=len(sections):raise ValueError("duplicate section ID")
    return {"id":slot,"title":SLOTS.get(slot,slot),"raw_sha256":raw_hash,"projection_sha256":sha(text),"format":format,"text":text,"sections":sections}
# Type constrained proposals. Scope is slot+clause wording, not hidden expected values.
N=r"((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?)"; D=r"(\d{4}-\d{2}-\d{2})"
RULES={
 "ic_buyer":("ic",r"authorized (.+?) to purchase","text"),
 "ic_shares":("ic",r"purchase "+N+r" Series B shares","number"),
 "ic_price":("ic",r"at \$"+N+r" per share","number"),
 "ic_cash":("ic",r"for \$"+N+r"\.","number"),
 "ic_ownership":("ic",r"Target ownership is "+N+r"%","number"),
 "ic_multiple":("ic",r"Series B preference is "+N+r"x","number"),
 "ic_participation":("ic",r"Series B preference is [\d.]+x, (non-participating|participating)","text"),
 "ic_seniority":("ic",r"(senior to Series A)","text"),
 "ic_conversion":("ic",r"(Each Series B share converts into one common share)","text"),
 "ic_consent":("ic",r"(required closing consent must be documented)","text"),
 "buyer":("spa",r"draft purchaser is (.+?)\.","text"),
 "shares":("spa",r"purchase "+N+r" Series B shares","number"),
 "price":("spa",r"at \$"+N+r" per share","number"),
 "cash":("spa",r"for \$"+N+r"\.","number"),
 "fd":("spa",r"fully diluted shares total "+N+r"\.","number"),
 "multiple":("charter",r"Series B preference is "+N+r"x","number"),
 "participation":("charter",r"Series B preference is [\d.]+x, (non-participating|participating)","text"),
 "seniority":("charter",r"(senior to Series A)","text"),
 "conversion":("charter",r"(Each Series B share converts into one common share)","text"),
 "a_price":("charter",r"Series A preference is 1x, non-participating, original price \$"+N+r" per share, one common share per preferred share","number"),
 "a_shares":("charter",r"Series A has "+N+r" shares","number"),
 "common":("charter",r"common has "+N+r" shares","number"),
 "no_claims":("charter",r"(No unpaid dividends or other equity claims in this illustration)","text"),
 "a_record_price":("seriesa",r"Series A issued [0-9,]+ shares at \$"+N+r" per share","number"),
 "a_record_shares":("seriesa",r"Series A issued "+N+r" shares","number"),
 "a_record_holder":("seriesa",r"per share\. (.+?) received the separate signed monthly reporting side letter","text"),
 "a_closed":("seriesa",r"fictional Series A closing occurred on "+D,"date"),
 "side_effective":("side",r"On "+D+r",","date"),
 "side_holder":("side",r"On \d{4}-\d{2}-\d{2}, (.+?) acquired the right","text"),
 "side_right":("side",r"(acquired the right to receive monthly management accounts)","text"),
 "side_days":("side",r"within "+N+r" calendar days after each month end","number"),
 "side_first":("side",r"beginning "+D,"date"),
 "side_recorded":("side",r"signed Series A side letter was recorded on "+D,"date"),
 "side_survival":("side",r"(This letter continues unless terminated by writing signed by the company and Northstar Ventures Fund I LP)","text"),
 "b_draft_date":("ira",r"Series B draft dated "+D,"date"),
 "b_silent":("ira",r"(The draft is silent regarding the separate Series A side letter)","text"),
 "consent":("consent",r"(Required closing consent is signed and recorded)","text"),
}

# The demonstration is a closed grammar, not a general legal parser. A substantive
# unrecognized clause invalidates extraction from that document rather than
# allowing a familiar substring to silently mask a qualifier or amendment.
_NUM = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
_DATE = r"\d{4}-\d{2}-\d{2}"
_HOLDER = r"[A-Za-z][A-Za-z0-9 &'-]{0,100}"
def _demo_pattern(text):
    # Grammar is constructed only from the checked-in, authored fictional fixture;
    # replace known literal tokens with bounded, positive-only lexical alternatives.
    parts=[]; pos=0
    token=re.compile(r"Northstar Ventures Fund I LP|\d{4}-\d{2}-\d{2}|non-participating|participating|[0-9][0-9,]*(?:\.[0-9]+)?")
    for m in token.finditer(text):
        parts.append(re.escape(text[pos:m.start()]))
        t=m.group()
        if t=="Northstar Ventures Fund I LP":parts.append(_HOLDER)
        elif re.fullmatch(_DATE,t):parts.append(_DATE)
        elif t in ("participating","non-participating"):parts.append("(?:non-participating|participating)")
        else:parts.append(_NUM)
        pos=m.end()
    parts.append(re.escape(text[pos:]))
    return re.compile("".join(parts))
def _demo_grammar():
    source=Path(__file__).with_name("fixture")
    out={}
    for p in source.glob("*.txt"):
        clauses=ingest(p.stem,p.read_text())["sections"]
        out[p.stem]=[_demo_pattern(c["text"]) for c in clauses]
        if p.stem=="charter":
            # Series A priority/conversion and no-claims assumptions are fixed by
            # the demonstration model; do not let those clauses generalize.
            out[p.stem][1]=re.compile(r"Series A preference is 1x, non-participating, original price \$"+_NUM+r" per share, one common share per preferred share\.")
    # Allow an additional complete preference clause to expose conflicting values.
    out["charter"].append(re.compile(r"Series B preference is "+_NUM+r"x, (?:non-participating|participating), senior to Series A\."))
    out["consent"]=[re.compile(r"Required closing consent is signed and recorded\.")]
    return out
def demo_supported(docs):
    grammar=_demo_grammar()
    return {k:d for k,d in docs.items() if k in grammar and all(
        any(p.fullmatch(sec["text"]) for p in grammar[k])
        for sec in d["sections"] if sec["text"].strip())}

class Provider(Protocol):
    def proposals(self,docs:dict)->list[dict]:...
class RulesProvider:
    def proposals(self,docs):
        out=[]
        for key,(slot,pattern,kind) in RULES.items():
            if slot not in docs:continue
            d=docs[slot]
            for sec in d["sections"]:
                for m in re.finditer(pattern,sec["text"]):
                    value=m.group(1).replace(",","") if kind=="number" else m.group(1)
                    a,b=sec["start"]+m.start(1),sec["start"]+m.end(1)
                    out.append({"key":key,"value":value,"evidence":{"document_id":slot,"section_id":sec["id"],"start":a,"end":b,"quote":d["text"][a:b],"raw_sha256":d["raw_sha256"]}})
        return out
def extract(docs,provider=None,reviews=None):
    eligible=demo_supported(docs)
    proposals=(provider or RulesProvider()).proposals(eligible);reviews=reviews or {};grouped={}
    # Exact quote alone cannot establish meaning. For the closed synthetic grammar,
    # independently check key, value and location against the supported context.
    allowed={digest(p) for p in RulesProvider().proposals(eligible)}
    for p in proposals:
        if not isinstance(p,dict) or set(p)!={"key","value","evidence"} or p["key"] not in RULES:raise ValueError("invalid proposal")
        if digest(p) not in allowed:raise ValueError("unsupported proposal context")
        key=p["key"];slot,_,kind=RULES[key];e=p["evidence"];d=eligible.get(slot)
        if not d or set(e)!={"document_id","section_id","start","end","quote","raw_sha256"} or e["document_id"]!=slot or e["raw_sha256"]!=d["raw_sha256"]:raise ValueError("proposal source mismatch")
        a,b=e["start"],e["end"]
        sec=next((x for x in d["sections"] if x["id"]==e["section_id"]),None)
        if type(a)!=int or type(b)!=int or not sec or not sec["start"]<=a<b<=sec["end"] or d["text"][a:b]!=e["quote"]:raise ValueError("invalid evidence span")
        # Every supported value must be a literal source span; arbitrary model-derived normalization rejected.
        value=e["quote"].replace(",","") if kind=="number" else e["quote"]
        if not isinstance(p["value"],str) or p["value"]!=value:raise ValueError("value must match evidence quote")
        if kind=="number":
            if Fraction(value)<0:raise ValueError("negative number")
        if kind=="date":portfolio.day(value)
        grouped.setdefault(key,[]).append(p)
    facts={}
    for key in RULES:
        ps=grouped.get(key,[]);values={p["value"] for p in ps}
        fp=digest(ps);state="unknown" if not ps else "disputed" if len(values)!=1 else "extracted"
        review=reviews.get(key)
        if review and review["fingerprint"]==fp and state=="extracted":state=review["state"]
        facts[key]={"id":key,"slot":RULES[key][0],"value":next(iter(values)) if len(values)==1 else None,"state":state,"evidence":[p["evidence"] for p in ps],"fingerprint":fp}
    return facts
def available(f,key):return f[key]["state"] in ("extracted","verified") and f[key]["value"] is not None
def value(f,key):return f[key]["value"] if available(f,key) else None
def ref(f,docs,key,purpose=None):
    if not available(f,key):return None
    e=f[key]["evidence"][0];s=next(s for s in docs[e["document_id"]]["sections"] if s["id"]==e["section_id"])
    # Wider quote is contained in same source section; precise fact offset retained separately.
    offset=e["start"]-s["start"]; start=max(0,min(offset,len(s["text"])-400)); quote=s["text"][start:start+400]
    r={"document_id":e["document_id"],"section_id":e["section_id"],"quote":quote}
    if purpose:r["purpose"]=purpose
    return r
POLICY={"policy_id":"demo-investor","version":"0.1","currency":"USD","thresholds":{"medium":{"usd":"10000","commitment_bps":"25"},"high":{"usd":"100000","commitment_bps":"100"},"critical":{"usd":"500000","commitment_bps":"500"}},"checks":{
 k:{"category":cat,"severity_floor":sev,"hard_gate":gate,"impact_required":impact,"required_stages":["preclose","postclose"]}
 for k,cat,sev,gate,impact in [
 ("reconciliation","economics","high",True,False),("buyer","authorization","high",True,False),("shares","economics","high",True,False),("price","economics","high",True,False),("cash","authorization","high",True,True),
 ("ownership","economics","high",False,False),("multiple","economics","high",True,True),("participation","economics","high",True,True),
 ("seniority","economics","high",True,False),("conversion","economics","high",True,False),("side_survival","temporal_rights","high",False,False),("consent","closing","high",True,False)]}}
def wf_inputs(f):
    needed=["buyer","ic_buyer","shares","price","cash","fd","multiple","participation","seniority","conversion","a_price","a_shares","a_record_price","a_record_shares","common","no_claims","ic_multiple","ic_participation","ic_price","ic_shares","ic_cash","ic_seniority","ic_conversion"]
    if not all(available(f,k) for k in needed):return None
    n=lambda k:Fraction(value(f,k))
    if n("shares")*n("price")!=n("cash") or n("shares")+n("common")+n("a_shares")!=n("fd") or not all(n(k)>0 for k in ("shares","price","a_price","a_shares","common","ic_shares","ic_price")):return None
    if not all(value(f,k)==CONTEXT["fund"] for k in ("buyer","ic_buyer")):return None
    if n("a_price")!=n("a_record_price") or n("a_shares")!=n("a_record_shares"):return None
    if n("ic_shares")*n("ic_price")!=n("ic_cash") or n("ic_shares")!=n("shares") or n("ic_price")!=n("price"):return None # isolate terms only
    if not all(value(f,k)=="senior to Series A" for k in ("seniority","ic_seniority")):return None
    if not all(value(f,k)=="Each Series B share converts into one common share" for k in ("conversion","ic_conversion")):return None
    def create(draft):
        mult=value(f,"multiple" if draft else "ic_multiple");part=value(f,"participation" if draft else "ic_participation")
        if part not in ("participating","non-participating"):raise ValueError("unsupported participation")
        return {"kind":"waterfall","net_proceeds":"0","common":{"common":str(n("common"))},"preferred":[
          {"id":"B","shares":str(n("shares")),"original_price":str(n("price")),"conversion_price":str(n("price")),"preference_multiple":mult,"seniority":0,"participation":"uncapped" if part=="participating" else "none","election":"optional"},
          {"id":"A","shares":str(n("a_shares")),"original_price":str(n("a_price")),"conversion_price":str(n("a_price")),"preference_multiple":"1","seniority":1,"participation":"none","election":"optional"}]}
    return create(False),create(True),needed
def scenario(f,net):
    inp=wf_inputs(f)
    if inp is None:return {"status":"unknown","reason":"Missing/disputed or unreconciled economic inputs."}
    a,b,needed=inp
    try:
        net=Fraction(net)
        groups=set(a["common"]) | {r["id"] for r in a["preferred"]}
        ranges=[];elections=[]
        for x in (a,b):
            x["net_proceeds"]=str(net)
            result=waterfall(x)
            profiles=result["profiles"]
            coverage=materiality.allocation_reconciliation(result,net,groups)
            if not profiles or any(r["status"]!="complete" for r in coverage):
                return {"status":"unknown","reason":"No fully reconciled stable conversion outcome."}
            ranges.append({k:[min(r["payouts"][k] for r in profiles),max(r["payouts"][k] for r in profiles)]
                           for k in sorted(groups)})
            elections.append([r["converted"] for r in profiles])
        lo=ranges[1]["B"][0]-ranges[0]["B"][1]
        hi=ranges[1]["B"][1]-ranges[0]["B"][0]
        # All stable profiles count, including indifferent elections. A scalar
        # is reported only if the payout (not necessarily the election) agrees.
        point=lambda r:{k:bounds[0] if bounds[0]==bounds[1] else None for k,bounds in r.items()}
        is_range=any(bounds[0]!=bounds[1] for r in ranges for bounds in r.values())
        return encode({"status":"modeled_range" if is_range else "modeled",
                       "inputs_reviewed":all(f[k]["state"]=="verified" for k in needed),
                       "approved":point(ranges[0]),"draft":point(ranges[1]),
                       "approved_ranges":ranges[0],"draft_ranges":ranges[1],
                       "difference_B":lo if lo==hi else None,"difference_B_range":[lo,hi],
                       "stable_conversion_profiles":{"approved":elections[0],"draft":elections[1]},
                       "net_proceeds":net,
                       "assumption":"Hypothetical optional whole-series conversion; stable payout ranges. Ranges are independent extrema, not one joint payout. Conditional net equity proceeds, not legal or return forecast."})
    except (ValueError,ArithmeticError):return {"status":"unknown","reason":"Unsupported economic scenario."}
def checks_adapter(f,docs):
    rows=[];ui=[]
    pairs=[("buyer","ic_buyer","buyer","Purchaser"),("shares","ic_shares","shares","Shares"),("price","ic_price","price","Per-share price"),("cash","ic_cash","cash","Subscription"),("multiple","ic_multiple","multiple","Liquidation multiple"),("participation","ic_participation","participation","Participation"),("seniority","ic_seniority","seniority","Seniority"),("conversion","ic_conversion","conversion","Conversion")]
    def add(id,a,b,label,observed=None,state=None,extra=None):
        av=value(f,a) if a else None;bv=value(f,b) if b else observed
        refs=[x for x in (ref(f,docs,a,"expected") if a else None,ref(f,docs,b,"observed") if b else None) if x]
        for k in extra or []:
            r=ref(f,docs,k,"context")
            if r and not any((r["document_id"],r["section_id"])==(x["document_id"],x["section_id"]) for x in refs):refs.append(r)
        if state is None:
            if av is None or bv is None:state="indeterminate"
            else:
                eq=(Fraction(av)==Fraction(bv)) if RULES[a][2]=="number" else av==bv
                state="match" if eq else "mismatch"
        row={"check_id":id,"state":state,"description":label+": "+str(av or "unknown")+" vs "+str(bv or "unknown"),"evidence":refs}
        rows.append(row);ui.append({"id":id,"term":label,"approved":av,"observed":bv,"state":state,"fact_ids":[k for k in [a,b,*(extra or [])] if k],"evidence":refs})
        return row
    for id,a,b,label in pairs:add(id,a,b,label)
    def numeric_ownership():
        if not all(available(f,k) for k in ("shares","fd","ic_ownership")):return None
        n=Fraction(value(f,"fd"));s=Fraction(value(f,"shares"))
        return str(100*s/n) if n>0 and s<=n else None
    own=numeric_ownership();rr=add("ownership","ic_ownership",None,"Fully diluted ownership",observed=own,state="indeterminate" if own is None else "match" if Fraction(own)==Fraction(value(f,"ic_ownership")) else "mismatch",extra=["shares","fd"])
    # The observed ownership is a derived statement; cite the raw share/denominator section as observed.
    if own is not None:
        obs=ref(f,docs,"fd","observed");rr["evidence"][:]=[x for x in rr["evidence"] if (x["document_id"],x["section_id"])!=(obs["document_id"],obs["section_id"])]+[obs]
    add("side_survival","side_survival",None,"Prior side-letter survival",state="indeterminate",extra=["b_silent"])
    add("consent","ic_consent","consent","Closing consent evidence",state="indeterminate") # assertion alone not execution proof
    calculated=None
    if all(available(f,k) for k in ("price","shares","cash","fd","common","a_shares")):
        n=lambda k:Fraction(value(f,k))
        calculated=n("price")*n("shares")==n("cash") and n("shares")+n("common")+n("a_shares")==n("fd")
    add("reconciliation","ic_cash","cash","Purchase and capitalization arithmetic",state="indeterminate" if calculated is None else "match" if calculated else "mismatch",extra=["price","shares","fd","a_shares","common"])
    impact=wf_inputs(f)
    if impact:
        approved,draft,needed=impact
        def scenarios(check_id):
            # Isolate one clause at a time; full comparison displayed separately. Do not sum.
            out=[]
            for net in (10_000_000,50_000_000,100_000_000):
                a=json.loads(json.dumps(approved));b=json.loads(json.dumps(approved))
                field="preference_multiple" if check_id=="multiple" else "participation"
                b["preferred"][0][field]=draft["preferred"][0][field]
                a["net_proceeds"]=b["net_proceeds"]=net;out.append({"id":str(net),"baseline":a,"draft":b})
            return out
        for row in rows:
            if row["check_id"] in ("multiple","participation") and row["state"]=="mismatch":
                row["impact"]={"kind":"waterfall","investor_group":"B","scenarios":scenarios(row["check_id"]),"assumption":"Hypothetical optional whole-series conversion; stable payout ranges, investor class perspective, isolated term change. Benefit does not authorize mismatch."}
    for row in rows:
        if row["check_id"]=="cash" and row["state"]=="mismatch":
            row["impact"]={"kind":"cash","expected_usd":value(f,"ic_cash"),"observed_usd":value(f,"cash"),"adverse_when":"higher","assumption":"Explicit subscription amounts only."}
    return rows,ui
def engine_docs(docs):
    return [{"document_id":id,"role":"baseline" if id in ("ic","side","seriesa") else "draft","sections":[{"section_id":s["id"],"text":s["text"]} for s in d["sections"] if s["text"].strip()]} for id,d in docs.items()]
def portfolio_adapter(f,docs,risk):
    c=CONTEXT;i=c["investment_id"];co=c["company_id"];date=c["as_of"]
    p={"portfolio_id":"synthetic-northstar","funds":[{"id":c["fund_id"],"name":c["fund"]}],"companies":[{"id":co,"name":c["company"]}],"investments":[{"id":i,"company_id":co,"fund_id":c["fund_id"],"holder_name":c["fund"]}],"documents":[],"events":[]}
    for id,d in docs.items():
        recorded=value(f,"side_recorded") if id=="side" else value(f,"a_closed") if id=="seriesa" else date
        p["documents"].append({"id":id,"company_id":co,"investment_ids":[i],"title":d["title"],"recorded_on":recorded or date,"sections":[{"id":s["id"],"text":s["text"]} for s in d["sections"] if s["text"].strip()]})
    sequence={}
    def ev(id,type,eff,rec,payload,evidence):
        if not evidence:return
        sequence[eff]=sequence.get(eff,0)+1
        p["events"].append({"id":id,"investment_id":i,"type":type,"effective_on":eff,"recorded_on":rec,"sequence":sequence[eff],"payload":payload,"evidence":[{k:x[k] for k in ("document_id","section_id","quote")} for x in evidence]})
    needed=["a_closed","a_record_holder","side_effective","side_recorded","side_holder","side_right","side_days","side_first"]
    if all(available(f,k) for k in needed) and value(f,"side_holder")==value(f,"a_record_holder")==c["fund"] and value(f,"a_closed")==value(f,"side_effective"):
        try:
            days=Fraction(value(f,"side_days"));eff=value(f,"side_effective");rec=value(f,"side_recorded")
            if days.denominator!=1:raise ValueError("noninteger deadline")
            ev("a-side-grant","grant",eff,rec,{"right_id":"monthly-info","terms":{"kind":"information","description":"Monthly management accounts under prior signed side letter (source-extracted; provisional until reviewed).","schedule":{"type":"recurring","first_period_end":value(f,"side_first"),"frequency_months":1,"due_days":int(days)}}},list({(r["document_id"],r["section_id"]):r for r in (ref(f,docs,k) for k in needed)}.values()))
            # Draft triggers review only, not a closing or rights termination.
            if available(f,"b_draft_date"):ev("b-draft-review","review_required",value(f,"b_draft_date"),date,{"right_id":"monthly-info","expected_version":1,"reason":"Series B draft under review; separate letter survival unresolved."},[ref(f,docs,"b_draft_date")])
        except (ValueError,ArithmeticError):pass
    if risk:
        for r in risk["checks"]:
            if r["state"]!="match" and r["evidence"]:
                ev("risk-"+r["check_id"],"exception_open",date,date,{"exception_id":r["check_id"],"severity":r["severity"] if r["severity"]!="info" else "low","description":r["description"]},r["evidence"])
    try:
        result=portfolio.replay(p,date,c["known_at"],90)
        result["source_events"]=p["events"]
        result["provisional"]=True
        return result
    except (ValueError,ArithmeticError,TypeError):return {"status":"unknown","reason":"Unsupported or inconsistent portfolio event inputs; no portfolio state inferred.","counts":{"rights":0,"open_exceptions":0,"obligation_status":{}},"rights":[],"exceptions":[],"source_events":[],"action_queue":[],"obligations":[],"as_of":date,"known_at":c["known_at"]}
def snapshot(raw,reviews=None,provider=None):
    docs={k:ingest(k,v) for k,v in raw.items()}
    if set(docs)-set(SLOTS):raise ValueError("unknown document slot")
    f=extract(docs,provider,reviews);rows,ui=checks_adapter(f,docs);risk=None
    if available(f,"ic_cash") and Fraction(value(f,"ic_cash"))>0:
        try:risk=materiality.evaluate(POLICY,{"transaction_id":CONTEXT["transaction_id"],"as_of":CONTEXT["as_of"],"stage":"preclose","currency":"USD","committed_usd":value(f,"ic_cash"),"documents":engine_docs(docs),"checks":rows})
        except (ValueError,ArithmeticError):risk=None
    # Compare arithmetic independently; never present a reconciled claim if inputs missing.
    arithmetic="unknown"
    if all(available(f,k) for k in ("price","shares","cash","fd","common","a_shares")):
        n=lambda k:Fraction(value(f,k))
        arithmetic="match" if n("price")*n("shares")==n("cash") and n("shares")+n("common")+n("a_shares")==n("fd") else "mismatch"
    return {"schema":"vertical-0.1","economics_model":ECONOMICS_MODEL,"context":CONTEXT,"documents":list(docs.values()),"transaction":{"id":CONTEXT["transaction_id"],"stage":"draft","investment_id":CONTEXT["investment_id"],"fund_id":CONTEXT["fund_id"],"company_id":CONTEXT["company_id"],"terms":{k:f[k] for k in ("buyer","shares","price","cash","fd","multiple","participation","seniority","conversion")}},"facts":list(f.values()),"checks":ui,"risk":risk,"arithmetic":arithmetic,"waterfall":scenario(f,50000000),"portfolio":portfolio_adapter(f,docs,risk),"snapshot_id":digest({"economics_model":ECONOMICS_MODEL,"documents":{k:d["raw_sha256"] for k,d in docs.items()},"facts":f}),"provisional":any(x["state"]!="verified" for x in f.values()),"limitations":"Narrow fictional packet templates, source-linked exact extraction and conditional checks. Operator review is not legal verification. No automatic closing."}
def sample():return {p.stem:p.read_text() for p in Path(__file__).with_name("fixture").glob("*.txt")}
def real_price_diagnostic(text,doc_id):
    d=ingest(doc_id,text,"html")
    proposals=[]
    for s in d["sections"]:
        for m in re.finditer(r"(?:at a purchase price of|purchase price of)\s*\$"+N+r"\s*per share",s["text"],re.I):
            a=s["start"]+m.start(1);b=s["start"]+m.end(1)
            proposals.append({"value":m.group(1).replace(",",""),"start":a,"end":b,"quote":d["text"][a:b],"section_id":s["id"]})
    vs={p["value"] for p in proposals}
    return {"document_id":doc_id,"raw_sha256":d["raw_sha256"],"price_state":"extracted" if len(vs)==1 else "disputed" if vs else "unknown","price":next(iter(vs)) if len(vs)==1 else None,"evidence":proposals,"transaction_verification":"unknown_no_approved_baseline","portfolio":"unknown_no_verified_investor_or_rights_history"}
