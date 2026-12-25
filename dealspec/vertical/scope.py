"""Scope-bearing source mentions for the existing real document intake.

A mention is not evidence that a transaction closed. Unknown qualifiers stay
None. Qualifiers are derived only from the containing provision, never packet
metadata, another class, or a default current round.
"""
from __future__ import annotations

import re
from datetime import date
from .pipeline import digest
from .definition_scope import bindings, requires_binding

FIELDS = ("company", "financing_event", "provision", "security_class", "instrument",
          "holder", "currency", "status", "effective_date", "recorded_date")
UNITS = {"price":"currency_per_share", "shares":"shares", "cash":"currency",
         "original_issue_price":"currency_per_share", "liquidation_multiple":"multiple",
         "annual_info_days":"days", "quarterly_info_days":"days"}
# Narrow positive cues. Labels and local phrases are not entity resolution.
_ENTITY = r"[A-Za-z][A-Za-z0-9 &'’(),.-]{0,100}?"
_PATTERNS = {
    "company": [r"\b(?:Company|Issuer)\s*:\s*(?P<value>"+_ENTITY+r")(?=\s*[;\n]|\.(?:\s|$)|$)"],
    "financing_event": [r"\b(?:Financing Event|Financing Round)\s*:\s*(?P<value>"+_ENTITY+r")(?=\s*[;\n]|\.(?:\s|$)|$)"],
    "provision": [r"^\s*(?:Section\s+|\[)(?P<value>\d+(?:\.\d+)*[a-z]?)(?=\]|\s|\.)"],
    "security_class": [r"\b(?P<value>Series\s+[A-Z][A-Z0-9-]{0,10}\s+(?:Convertible\s+)?Preferred(?:\s+Stock)?)\b",
                       r"\b(?:Security Class)\s*:\s*(?P<value>Common Stock)\b"],
    "instrument": [r"\b(?P<value>Preferred Stock|Common Stock|Convertible Note|SAFE)\b"],
    "holder": [r"\b(?:Holder|Beneficiary|Purchaser)\s*:\s*(?P<value>"+_ENTITY+r")(?=\s*[;\n]|\.(?:\s|$)|$)"],
    "effective_date": [r"\b(?:effective(?:\s+date)?|effective\s+as\s+of)\s*[: ]\s*(?P<value>\d{4}-\d{2}-\d{2})\b"],
    "recorded_date": [r"\b(?:recorded(?:\s+date)?|recorded\s+on)\s*[: ]\s*(?P<value>\d{4}-\d{2}-\d{2})\b"],
}
_STATUS = {
    "historical":r"\b(?:historical|previously|formerly|prior issuance|prior financing|past issuance|in an earlier financing)\b",
    "proposed":r"\b(?:proposed|draft|contemplated|non-binding|indicative)\b",
    "executed":r"\b(?:executed|closed financing|financing closed)\b",
    "amended":r"\b(?:amended|amendment|restated)\b",
    "superseded":r"\b(?:superseded|replaced|terminated)\b",
    "conditional":r"\b(?:if|unless|subject to|provided that|contingent upon|conditional(?:ly)?)\b",
}
# Never let a separator inside a decimal create an artificial clause. Semicolons
# stay inside a provision, but conflicting qualifiers across them become unknown.
_BREAK = re.compile(r"\n+|(?<=[.!?])\s+(?=[A-Z\[“\"])", re.M)
def bounds(text, start, end):
    left, right = 0, len(text)
    for m in _BREAK.finditer(text):
        if m.end() <= start:
            left=m.end()
        elif m.start() >= end:
            right=m.start(); break
    # Long provisions may contain multiple unrelated statements. Abstain rather
    # than pick the closest qualifier from an arbitrary context window.
    return left,right

def evidence(doc, sec, a, b):
    start=sec["start"]+a; end=sec["start"]+b
    return {"document_id":doc["id"],"section_id":sec["id"],"start":start,"end":end,
            "quote":doc["text"][start:end],"raw_sha256":doc["raw_sha256"],
            "projection_sha256":doc["projection_sha256"]}

def _one(matches):
    values={v.casefold():v for v,_ in matches}
    if len(values)!=1:return None, [ev for _,ev in matches]
    return next(iter(values.values())),[ev for _,ev in matches]

def _series(value):
    return {x.casefold() for x in re.findall(
        r"\bSeries(?:\s+|-)\s*([A-Z][A-Z0-9-]{0,10})\b",value,re.I)}

_CLASS_FORM = r"Series\s+[A-Z][A-Z0-9-]{0,10}\s+(?:Convertible\s+)?Preferred\s+Stock"
_CLASS_ALIAS = re.compile(r"(?P<full>"+_CLASS_FORM+r")\s*\(\s*(?:the\s+)?[“\"](?P<short>"+_CLASS_FORM+r")[”\"]\s*\)",re.I)

# A cover recital may scope later operative sections in the same instrument.
# Keep this deliberately explicit: all five identity qualifiers and execution
# status must occur together, before the fact, in one preceding section.
_DOCUMENT_SCOPE = re.compile(
    r"Company\s*:\s*(?P<company>[^;\n]+);\s*"
    r"Financing\s+(?:Event|Round)\s*:\s*(?P<event>[^;\n]+);\s*"
    r"Security\s+Class\s*:\s*(?P<class>[^;\n]+);\s*"
    r"(?P<status>executed|closed)\s*;\s*"
    r"Effective\s+Date\s*:\s*(?P<effective>\d{4}-\d{2}-\d{2});\s*"
    r"Recorded\s+Date\s*:\s*(?P<recorded>\d{4}-\d{2}-\d{2})\s*;?", re.I)

def _inherit_document_scope(doc, anchor, scope, refs, conflicts):
    """Inherit one unique preceding recital, preserving field-specific spans."""
    anchor_section=next((i for i,s in enumerate(doc["sections"]) if s["id"]==anchor["section_id"]),None)
    if anchor_section is None:return
    matches=[]
    for index,sec in enumerate(doc["sections"]):
        if index>=anchor_section:break
        for m in _DOCUMENT_SCOPE.finditer(sec["text"]):
            values={"company":m["company"].strip(),"financing_event":m["event"].strip(),
                    "security_class":" ".join(m["class"].split()),
                    "effective_date":m["effective"],"recorded_date":m["recorded"]}
            try:
                date.fromisoformat(values["effective_date"]);date.fromisoformat(values["recorded_date"])
            except ValueError:continue
            matches.append((sec,m,values))
    # Repeated or conflicting recitals are ambiguous. Do not pick the closest.
    if len(matches)!=1:return
    sec,m,values=matches[0]
    for field,group in (("company","company"),("financing_event","event"),("security_class","class"),
                        ("effective_date","effective"),("recorded_date","recorded")):
        if scope[field] is not None or field in conflicts:continue
        scope[field]=values[field]
        refs[field]=[evidence(doc,sec,m.start(group),m.end(group))]
    if scope["status"] is None and "status" not in conflicts:
        scope["status"]="executed"
        refs["status"]=[evidence(doc,sec,m.start("status"),m.end("status"))]

def _explicit_class_aliases(doc):
    """Return same-document exact parenthetical class aliases and their spans."""
    out=[]
    for sec in doc["sections"]:
        for match in _CLASS_ALIAS.finditer(sec["text"]):
            full=" ".join(match.group("full").split())
            short=" ".join(match.group("short").split())
            if _series(full)!=_series(short):continue
            out.append({"full":full,"short":short,
                        "evidence":evidence(doc,sec,match.start(),match.end())})
    return out

def _class_attached_to_amount(text, start, end, amount_start, amount_end):
    """Return whether this class occurrence is tied to this amount phrase."""
    # Direct class-first grammar: Series A Preferred Stock purchase price ...
    if end <= amount_start:
        between=text[end:amount_start]
        return (len(between)<=180 and not re.search(r"[.;]",between) and
                re.search(r"\b(?:purchase\s+price|price\s+per\s+share|original\s+issue\s+price|liquidation|aggregate\s+purchase\s+price)\b",between,re.I) is not None)
    # Direct amount-first grammar: 2,000 shares of Series A Preferred Stock.
    if amount_end <= start:
        between=text[amount_end:start]
        return (len(between)<=80 and not re.search(r"[.;]",between) and
                re.search(r"\b(?:shares\s+of|per\s+share\s+of|for\s+each\s+share\s+of)\b[^.;]{0,60}(?:['’]s)?\s*$",between,re.I) is not None)
    return False

def make_mention(doc, key, value, anchor):
    sec=next(s for s in doc["sections"] if s["id"]==anchor["section_id"])
    a,b=bounds(sec["text"],anchor["start"]-sec["start"],anchor["end"]-sec["start"])
    text=sec["text"][a:b]
    scope={k:None for k in FIELDS}
    refs={k:[] for k in FIELDS}
    candidates={"financing_event":[],"security_class":[]}
    conflicts=[]
    # Keep the entire exact supporting clause, including exceptions and status,
    # but never extract qualifiers from a sprawling unsegmented projection.
    clause=evidence(doc,sec,a,b) if b-a<=1600 else None
    if clause:
        n=anchor["start"]-sec["start"]-a
        for field,patterns in _PATTERNS.items():
            matches=[]
            for pattern in patterns:
                for m in re.finditer(pattern,text,re.I):
                    if field in ("company","financing_event","holder","effective_date","recorded_date") and m.end()>n:
                        conflicts.append(field);continue
                    if field in ("effective_date","recorded_date") and not re.match(r"\s*(?:;|$)",text[m.end():]):
                        conflicts.append(field);continue
                    v=m.group("value").strip()
                    if field.endswith("_date"):
                        try:date.fromisoformat(v)
                        except ValueError:continue
                    matches.append((v,evidence(doc,sec,a+m.start("value"),a+m.end("value"))))
                    if field in candidates:
                        candidates[field].append((v,m.start("value"),m.end("value"),
                                                  evidence(doc,sec,a+m.start("value"),a+m.end("value"))))
            scope[field],refs[field]=_one(matches)
            if len({v.casefold() for v,_ in matches})>1:conflicts.append(field)
        # A class merely named in a sentence may be a comparator, exclusion,
        # or different security. Require an explicit attachment grammar.
        if scope["security_class"]:
            cl=re.escape(scope["security_class"])
            attached=re.search(r"(?:Security Class\s*:\s*"+cl+r"\b|"+cl+r"\s+(?:purchase price|original issue price|liquidation|aggregate purchase price)|(?:shares of|per share of|for each share of)\s+(?:the\s+)?"+cl+r"\b)",text,re.I)
            if not attached:
                scope["security_class"]=None;conflicts.append("security_class")
                scope["instrument"]=None
        # When a broad sentence contains several classes, bind only a class
        # whose local attachment grammar reaches this numeric anchor. A class
        # attached to another amount in the same sentence is not a candidate.
        amount_start=anchor["start"]-sec["start"]-a
        amount_end=amount_start+len(anchor["quote"])
        attached_classes=[c for c in candidates["security_class"]
                          if _class_attached_to_amount(text,c[1],c[2],amount_start,amount_end)]
        distinct_attached={c[0].casefold():c for c in attached_classes}
        series_sets=[_series(c[0]) for c in distinct_attached.values()]
        same_preferred_series = (bool(distinct_attached) and
            len({tuple(sorted(series)) for series in series_sets}) == 1 and
            len(series_sets[0]) == 1 and
            all(re.search(r"\bPreferred(?:\s+Stock)?\b",c[0],re.I) for c in distinct_attached.values()))
        canonical_preferred=[c for c in distinct_attached.values() if re.search(r"\bPreferred\s+Stock\b",c[0],re.I)]
        if same_preferred_series and len({c[0].casefold() for c in canonical_preferred})==1:
            selected=canonical_preferred[0]
            scope["security_class"]=selected[0]
            refs["security_class"]=[c[3] for c in distinct_attached.values()]
            conflicts=[f for f in conflicts if f!="security_class"]
            scope["instrument"]="Preferred Stock"
            refs["instrument"]=[selected[3]]
        elif len(distinct_attached)==1:
            selected=next(iter(distinct_attached.values()))
            scope["security_class"]=selected[0]
            refs["security_class"]=[selected[3]]
            conflicts=[f for f in conflicts if f!="security_class"]
            if scope["instrument"] is None:
                scope["instrument"]="Preferred Stock"
                refs["instrument"]=[selected[3]]
        elif len(distinct_attached)>1:
            scope["security_class"]=None;scope["instrument"]=None
            refs["security_class"]=[c[3] for c in distinct_attached.values()]
            refs["instrument"]=[]
            conflicts.append("security_class")
        # A labeled financing event and a class are separate source claims.
        # When both carry a Series identifier, require the identifiers to
        # agree before exposing either as the amount's joint scope. This
        # prevents a sentence-wide window from joining (for example) a Series
        # A event label to an explicitly attached Series B price. The source
        # references remain available so a reviewer can resolve the mismatch.
        if scope["security_class"]:
            class_series=_series(scope["security_class"])
            event_candidates=candidates["financing_event"]
            # A unique shared Series identifier is direct evidence linking a
            # labeled event to the class attached to this amount, even when
            # the clause also names other financing events.
            linked=[c for c in event_candidates if _series(c[0])==class_series and len(class_series)==1]
            distinct_linked={c[0].casefold():c for c in linked}
            if len(distinct_linked)==1:
                selected=next(iter(distinct_linked.values()))
                scope["financing_event"]=selected[0]
                refs["financing_event"]=[selected[3]]
                conflicts=[f for f in conflicts if f!="financing_event"]
            elif event_candidates:
                # Do not carry a generic or mismatched event through a broad
                # clause window. A unique explicitly mismatched event also
                # makes the joint event/class assertion contradictory.
                scope["financing_event"]=None
                conflicts.extend(("financing_event","association"))
                if len(event_candidates)==1 and _series(event_candidates[0][0]) and class_series:
                    scope["security_class"]=None;scope["instrument"]=None
                    conflicts.append("security_class")
        # A class shorthand is canonicalized only through an explicit
        # same-document parenthetical alias with the same Series label.
        if scope["security_class"]:
            aliases=[x for x in _explicit_class_aliases(doc)
                     if x["short"].casefold()==scope["security_class"].casefold()]
            canonicals={x["full"].casefold():x for x in aliases}
            if len(canonicals)==1:
                alias=next(iter(canonicals.values()))
                scope["security_class"]=alias["full"]
                refs["security_class"].append(alias["evidence"])
                if scope["instrument"] is None:
                    scope["instrument"]="Preferred Stock"
                refs["instrument"].append(alias["evidence"])
            elif len(canonicals)>1:
                scope["security_class"]=None;scope["instrument"]=None
                refs["security_class"]=[x["evidence"] for x in canonicals.values()]
                refs["instrument"]=[]
                conflicts.append("security_class_alias")
        # Preserve the cited clause for review, but don't turn an excluded,
        # counterfactual or contrastive scope into a positive assertion.
        ambiguous_context=bool(re.search(r"\b(?:unlike|except(?:ing)?|excluded|exclusion|does not apply|not applicable|not entitled|not for|in error|to be executed|when executed|once executed|as opposed to)\b",text,re.I))
        if ambiguous_context:
            for field in ("security_class","instrument","holder","status","company","financing_event","effective_date","recorded_date"):
                if scope[field] is not None or refs[field]:conflicts.append(field)
                scope[field]=None
            conflicts.append("context")
        statuses=[(label,evidence(doc,sec,a+m.start(),a+m.end()))
                  for label,pattern in _STATUS.items() for m in re.finditer(pattern,text,re.I)]
        # Conditional/historical/ superseded cues cannot be treated as present
        # execution even if 'executed' occurs in the same sentence.
        labels={v for v,_ in statuses}
        # Negation/qualification makes a status mention non-affirmative.
        if re.search(r"\b(?:not|never|no evidence of|no proof of|whether)\b",text,re.I) and labels:
            conflicts.append("status");labels=set()
        if ambiguous_context:labels=set()
        if labels=={"executed"} and not re.search(r"(?:^|;)\s*(?:Status\s*:\s*)?executed\s*(?:;|$)|\bfinancing closed\b",text,re.I):
            conflicts.append("status");labels=set()
        if len(labels)==1:scope["status"]=next(iter(labels))
        elif labels:conflicts.append("status")
        refs["status"]=[ev for _,ev in statuses]
        # Currency must be explicitly attached to this value, not a nearby sum.
        n=anchor["start"]-sec["start"]-a
        prefix=text[:n]
        cm=re.search(r"\b(?P<value>USD|CAD|EUR|GBP)\s*\$?\s*$|(?P<us>US\s*\$)\s*$",prefix,re.I)
        suffix=text[n+len(anchor["quote"]):]
        sm=re.match(r"\s*(USD|CAD|EUR|GBP)\b",suffix,re.I)
        if cm:
            group="value" if cm.group("value") else "us"
            scope["currency"]=cm.group(group).upper() if group=="value" else "USD"
            refs["currency"]=[evidence(doc,sec,a+cm.start(group),a+cm.end(group))]
        if sm and UNITS[key] in ("currency","currency_per_share"):
            currency=sm.group(1).upper()
            refs["currency"].append(evidence(doc,sec,a+n+len(anchor["quote"])+sm.start(1),
                                                a+n+len(anchor["quote"])+sm.end(1)))
            if scope["currency"] and scope["currency"]!=currency:
                scope["currency"]=None;conflicts.append("currency")
            else:scope["currency"]=currency
    if key=="original_issue_price" and clause and "context" not in conflicts:
        # Resolve only a unique exact class/amount pairing from a fully
        # recognized definition, never a model's asserted class.
        matches=[m for m in bindings(sec["text"])
                 if m["amount_start"]==anchor["start"]-sec["start"] and m["amount_end"]==anchor["end"]-sec["start"]
                 and sec["start"]+m["definition_start"]>=clause["start"]
                 and sec["start"]+m["definition_end"]<=clause["end"]]
        if len(matches)==1:
            m=matches[0];c=evidence(doc,sec,m["class_start"],m["class_end"])
            scope["security_class"]=c["quote"];scope["instrument"]="Preferred Stock"
            refs["security_class"]=[c];refs["instrument"]=[c]
            conflicts=[f for f in conflicts if f not in ("security_class","instrument")]
        elif (requires_binding(text) or re.search(
                r"\bSeries\s+[A-Z][A-Z0-9-]{0,10}\s+[“\"]?Original\s+Issue\s+Price[”\"]?\b",text,re.I)):
            # A series-specific OIP label can bind a value without the quoted
            # grammar above, but only when the same clause also names one
            # unique preferred class with that exact Series label.
            n=anchor["start"]-sec["start"]-a
            label=re.search(r"\b(?P<series>Series\s+[A-Z][A-Z0-9-]{0,10})\s+[“\"]?Original\s+Issue\s+Price[”\"]?\s+(?:shall\s+mean|means|is)\b",text[:n],re.I)
            between=(text[label.end():n] if label else "")
            exact_value_context=bool(label and len(between)<=160 and not re.search(r"[.;\n]",between)
                and re.match(r"\s*(?:(?:USD|CAD|EUR|GBP)\s*\$?|US\s*\$|\$)?\s*$",between,re.I)
                and re.match(r"\s+per\s+share\b",text[n+len(anchor["quote"]):],re.I))
            if exact_value_context:
                label_series=_series(label.group("series"))
                classes=[]
                for match in re.finditer(_CLASS_FORM,text,re.I):
                    value=" ".join(match.group(0).split())
                    if _series(value)==label_series:
                        classes.append((value,match.start(),match.end()))
                distinct={value.casefold():(value,start,end) for value,start,end in classes}
                if len(distinct)==1 and not (scope["security_class"] and
                    scope["security_class"].casefold()!=next(iter(distinct.values()))[0].casefold()):
                    class_value,class_start,class_end=next(iter(distinct.values()))
                    scope["security_class"]=class_value;scope["instrument"]="Preferred Stock"
                    refs["security_class"]=[evidence(doc,sec,a+label.start(),a+label.end()),
                                             evidence(doc,sec,a+class_start,a+class_end)]
                    refs["instrument"]=[evidence(doc,sec,a+class_start,a+class_end)]
                    conflicts=[f for f in conflicts if f not in ("definition_scope","security_class")]
                else:
                    scope["security_class"]=None;scope["instrument"]=None
                    conflicts.append("definition_scope")
            else:
                # Existing literal regex may see only the first amount of a
                # malformed list; don't answer as if the list were complete.
                scope["security_class"]=None;scope["instrument"]=None
                conflicts.append("definition_scope")
    _inherit_document_scope(doc,anchor,scope,refs,conflicts)
    identity={"document_id":doc["id"],"section_id":sec["id"],**scope,
              "key":key,"amount":value,"units":UNITS[key]}
    return {"id":digest({"identity":identity,"anchor":anchor,"qualifier_evidence":refs}),
            "identity":identity,"evidence":[{**anchor,"projection_sha256":doc["projection_sha256"]}],
            "qualifier_evidence":refs,"provision_evidence":[clause] if clause else [],
            "conflicting_qualifiers":sorted(set(conflicts)),"state":"source_statement",
            "operative_state":"unresolved"}
