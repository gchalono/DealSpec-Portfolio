"""Conservative detection of potentially unextracted competing source text.

This deliberately independent, broad lexical scan is a veto, never an
extractor. No detected gap is not a guarantee of completeness or operativity.
Unmatched candidates have unknown class/holder/section applicability; they
must not be silently assigned to, or excluded from, a queried scope.
"""
from __future__ import annotations

import re
from collections import defaultdict
from .scope import evidence

KEYS_BY_ROLE = {
    "spa": ("price", "cash", "shares"),
    "closing": ("price", "cash", "shares"),
    "charter": ("original_issue_price", "liquidation_multiple"),
    "ira": ("annual_info_days", "quarterly_info_days"),
    "side": ("annual_info_days", "quarterly_info_days"),
}
GROUP = {
    "price": "money", "cash": "money", "original_issue_price": "money",
    "shares": "shares", "liquidation_multiple": "multiple",
    "annual_info_days": "days", "quarterly_info_days": "days",
}
MAX_ISSUES = 64
_NUM = r"[0-9][0-9,]*(?:\.[0-9]+)?"
_WORD = r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion|trillion)"
_WORDS = _WORD + r"(?:[ \t-]+(?:"+_WORD+r"|and)){0,8}\b"
_VAL = r"(?P<value>"+_NUM+r"|"+_WORDS+r")"
_SC = r"(?:[ \t]+(?:thousand|million|billion|trillion|[kmb]|mm|mn|bn)\b)?"
# Broad patterns intentionally do not share the precision parser's RULES.
# Capture the value anchor, not a proposed fact identity.
_SCANS = {
    "money": [
        re.compile(r"(?:[$€£¥₹₽₩₣]|\b(?:USD|CAD|EUR|GBP|CHF|AUD|NZD|JPY|CNY|RMB|HKD|SGD|SEK|NOK|DKK|INR|KRW|MXN|BRL|ZAR|TWD|US\s*\$)\s*\$?)\s*[-−+]?\s*"+_VAL,re.I),
        re.compile(r"(?<![\w.,])"+_VAL+_SC+r"\s+(?:dollars?|euros?|pounds?|francs?|yen|(?:per|for each)\s+share)\b",re.I),
        re.compile(r"\b(?:price per share|per[- ]share (?:purchase )?(?:price|consideration)|consideration payable for each share|each share (?:costs|shall cost)|aggregate (?:purchase price|consideration)|original issue price)\s*[”\"]?\s*(?:(?:may|shall|will) (?:instead )?be|is|was|shall mean|means|of|:|equals)\s*"+_VAL,re.I),
    ],
    "shares": [
        re.compile(r"(?<![\w.])"+_VAL+_SC+r"\s+(?:shares|securities|units)\b",re.I),
        re.compile(r"\b(?:number of shares|shares (?:purchased|issued|sold|outstanding|authorized|reserved))\s*(?:is|shall be|:|equals)\s*"+_VAL,re.I),
    ],
    "days": [
        re.compile(r"(?<![\w.])"+_VAL+r"\s*\)?\s*(?:calendar\s+|business\s+)?(?:days?|weeks?|months?|years?)\b",re.I),
        re.compile(r"\b(?:by|before|on or before|no later than)\s+(?P<value>(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+[0-9]{1,2})\b",re.I),
    ],
    "multiple": [re.compile(r"(?<![\w.])"+_VAL+r"\s*(?:times\b|[x×](?=\s|[.;,)]|$))",re.I)],
}
# Non-operative or competing language may appear in a neighboring clause.
_EXCEPTION = re.compile(
    r"\b(?:notwithstanding|except(?:ion|ions|ing)?|in lieu of|instead of|"
    r"shall not apply|does not apply|not applicable|no longer applicable|no longer apply|"
    r"no further force(?: or effect)?|of no force or effect|is hereby deleted|"
    r"hereby (?:amends|replaces|supersedes|terminates|rescinds)|is hereby (?:amended|replaced|superseded|terminated|rescinded)|"
    r"(?:price(?: per share)?|consideration) (?:is|shall be) (?:determined|calculated|adjusted) (?:under|pursuant to|by)|"
    r"(?:price(?: per share)?|consideration)\b[^.;\n]{0,80}?\b(?:shall|will|may|must|is to|is)\s+(?:be\s+)?(?:adjusted|changed|increased|reduced|decreased|recomputed|recalculated|redetermined)\b|"
    r"(?:price(?: per share)?|consideration|delivery deadline|financial statements|information rights)\b[^.;\n]{0,80}?\b(?:waived|replaced|rescinded|withdrawn|superseded|revoked)|"
    r"(?:waiver|replacement|rescission) of (?:the )?(?:price|consideration|reporting deadline)|"
    r"provided,? however|hypothetical|illustrative|for example)\b", re.I)
_UNQUALIFIED = re.compile(
    r"\b(?:whereas|in the event(?: that)?|upon (?:the )?(?:(?:first|second|third|initial|subsequent|additional|final)\s+)?closing|"
    r"(?:first|second|third|subsequent|additional|final) closing|until|milestone|on condition(?: that)?|"
    r"if|unless|provided that|subject to|no (?:purchaser|holder|investor)\s+shall)\b",re.I)
_DATED_PAST = re.compile(
    r"\b(?:(?:in|during|on|as of)\s+(?:19|20)[0-9]{2}\b[^.;\n]{0,120}?\b(?:purchased|sold|issued|acquired|was|were|paid)\b|"
    r"(?:purchased|sold|issued|acquired|was|were|paid)\b[^.;\n]{0,120}?\b(?:in|during|on|as of)\s+(?:19|20)[0-9]{2}\b)",re.I)
_SHARE_CONTEXT = re.compile(r"\b(?:authorized|authorised|outstanding|reserved|reservation|option pool|treasury shares)\b",re.I)
_PRICE_CONTEXT = re.compile(r"\b(?:repurchase|repurchased|buyback|redeem|redemption|conversion|exercise|strike)\b",re.I)
_SHARE_TRANSACTION = re.compile(r"\b(?:purchas(?:e|ed|es|ing)|sell|sold|sale|issu(?:e|ed|ance|ing)|subscrib(?:e|ed|es|ing|tion)|acquir(?:e|ed|es|ing)|buy)\b",re.I)
_NEGATED = re.compile(r"\b(?:not|never|hypothetical|illustrative|example)\b",re.I)


def scan(documents, mentions):
    """One record per document/key. Every issue carries an exact projection span."""
    bydoc=defaultdict(list)
    for m in mentions:
        if m["state"] in {"source_statement", "disputed"} and not m.get("semantic_provenance"):
            bydoc[m["identity"]["document_id"]].append(m)
    records=[]
    for d in documents:
        keys=KEYS_BY_ROLE.get(d["role"],())
        if not keys: continue
        issues={k:[] for k in keys}; truncated={k:False for k in keys}
        existing=bydoc[d["id"]]
        indexed=defaultdict(set)
        for m in existing:
            for e in m["evidence"]:
                # Index anchor starts; broad capture may cover just the digits of
                # an exact validated scaled amount. Precise parser owns the scale.
                indexed[(GROUP.get(m["identity"]["key"]),e["section_id"])].add(e["start"])
        def add(key,sec,start,end,reason):
            if len(issues[key])>=MAX_ISSUES:
                truncated[key]=True;return
            if end-start>1600:
                end=start+1600;truncated[key]=True
            ev=evidence(d,sec,start,end)
            if not any(x["reason"]==reason and x["evidence"]==ev for x in issues[key]):
                issues[key].append({"reason":reason,"evidence":ev})
        for sec in d["sections"]:
            text=sec["text"]
            # A closing statement's investor, fee, net-proceeds, receipt and
            # closing-date sentences are classified as their own funds-flow
            # concepts only when the whole sentence matches a bounded grammar.
            # Their amounts are not competing aggregate cash, price or shares.
            # Cue scans below still apply to them.
            classified=[]
            if d["role"]=="closing":
                from .closing_statement import funds_flow_spans
                classified=[(a,b) for a,b,_ in funds_flow_spans(text)]
            for group in set(GROUP[k] for k in keys):
                relevant=[k for k in keys if GROUP[k]==group]
                for pattern in _SCANS[group]:
                    for match in pattern.finditer(text):
                        start,end=match.span("value")
                        if any(a<=start and end<=b for a,b in classified):continue
                        if sec["start"]+start not in indexed[(group,sec["id"])]:
                            for key in relevant:add(key,sec,start,end,"unextracted_competing_candidate")
            for match in _EXCEPTION.finditer(text):
                for key in keys:add(key,sec,*match.span(),"unresolved_exception_or_supersession")
            for match in _DATED_PAST.finditer(text):
                for key in keys:add(key,sec,*match.span(),"unresolved_dated_past_statement")
            for match in _UNQUALIFIED.finditer(text):
                for key in keys:
                    # A cue covered by an explicitly historical/conditional
                    # source statement may be retained as qualified evidence.
                    covered=any(m["identity"]["key"]==key
                        and m["identity"]["status"] in ("historical","conditional")
                        and any(e["section_id"]==sec["id"] and e["start"]<=sec["start"]+match.start()
                                and e["end"]>=sec["start"]+match.end() for e in m["provision_evidence"])
                        for m in existing)
                    if match.group(0).casefold().startswith("whereas"):
                        # A recital does not prove a statement is current even
                        # if it contains a conditional status cue.
                        covered=False
                    if not covered:add(key,sec,*match.span(),"unresolved_historical_or_conditional_cue")
            for m in existing:
                key=m["identity"]["key"]
                if key not in keys: continue
                for e in m["provision_evidence"]:
                    if e["section_id"]!=sec["id"]:continue
                    pattern=_SHARE_CONTEXT if key=="shares" else _PRICE_CONTEXT if key=="price" else None
                    if pattern:
                        for match in pattern.finditer(e["quote"]):
                            offset=e["start"]-sec["start"]
                            add(key,sec,offset+match.start(),offset+match.end(),"nontransactional_amount_context")
                    if key=="shares" and not _SHARE_TRANSACTION.search(e["quote"]):
                        add(key,sec,e["start"]-sec["start"],e["end"]-sec["start"],"unresolved_share_purpose")
                    # Existing scope grammar recognizes simple If/proposed etc.
                    # Bare explicit negation within a positive fact's clause is
                    # not a safely certified statement. Pure historical or
                    # conditional status alone is not negation.
                    for match in _NEGATED.finditer(e["quote"]):
                        offset=e["start"]-sec["start"]
                        add(key,sec,offset+match.start(),offset+match.end(),"negated_or_hypothetical_context")
        for key in keys:
            status="unknown" if d["projection_state"]!="available" else "gap_detected" if issues[key] or truncated[key] else "no_detected_gap"
            records.append({"document_id":d["id"],"key":key,"state":status,
                            "issues":issues[key],"truncated":truncated[key]})
    return records


def for_key(resolution, document_id, key):
    """A stale snapshot without a scanner record is not covered."""
    return next((r for r in resolution.get("coverage_scan",[])
                 if r["document_id"]==document_id and r["key"]==key),
                {"state":"unknown","issues":[],"truncated":False})
