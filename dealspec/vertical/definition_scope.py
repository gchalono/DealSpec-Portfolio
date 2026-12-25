"""Narrow textual OIP definition parser, not operative charter interpretation.

Only a complete, explicit quoted definition with directly paired security
classes and per-share amounts is supported. Do not infer classes from defined
term names or adjacent recitals. A multi-class list is parsed as a unit; an
unrecognized continuation invalidates the entire mapping.
"""
from __future__ import annotations
import re

_NUM=r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
_MONEY=r"(?:USD[ \t]*\$?|CAD[ \t]*\$?|EUR[ \t]*\$?|GBP[ \t]*\$?|US[ \t]*\$|\$)[ \t]*"
_CLASS=r"Series[ \t]+[A-Za-z0-9-]{1,16}(?:[ \t]+(?:Plus|Convertible))?[ \t]+Preferred Stock"
_START=re.compile(r'[“"](?:(?P<series>Series[ \t]+[A-Za-z0-9-]{1,16}(?:[ \t]+Plus)?)[ \t]+)?Original Issue Price[”"][ \t]+(?:shall mean|means|is)[ \t]*,?[ \t]*',re.I)
_BEFORE=re.compile(r"with respect to (?:the )?(?P<class>"+_CLASS+r"),[ \t]*"+_MONEY+r"(?P<value>"+_NUM+r")[ \t]+per share\b",re.I)
_AFTER=re.compile(_MONEY+r"(?P<value>"+_NUM+r")[ \t]+per share[ \t]+for each share of (?:the )?(?P<class>"+_CLASS+r")\b",re.I)
_JOIN=re.compile(r"(?:[ \t]*,[ \t]*(?:and[ \t]+)?|[ \t]+and[ \t]+)",re.I)
# Only a sentence boundary or an explicit, non-operative adjustment suffix.
_END=re.compile(r"(?:[ \t]*\.(?=[ \t\n]|$)|[ \t]*(?=$)|[ \t]*,?[ \t]*(?:in each case[ \t]+)?subject to (?:appropriate[ \t]+)?adjustment\b|[ \t]*\((?:each such Original Issue Price )?as adjusted\b)",re.I)
_UNSAFE=re.compile(r"\b(?:not|never|except|excluding|unless|hypothetical|illustrative|illustration|example|nonbinding|non-binding|no longer applicable|no effect|deleted|inapplicable|former|formerly|previously|prior|proposed|draft|superseded|replaced|terminated|unlike|rather than|or)\b",re.I)
_ADJUSTMENT_UNSAFE=re.compile(r"\b(?:not|never|except|excluding|unless|hypothetical|illustrative|illustration|example|instead|otherwise|alternative|unlike|rather than|per share|USD|CAD|EUR|GBP)\b|\$|\d",re.I)

def bindings(text):
    """Yield exact matched class and number spans for a fully parsed definition.

    Deliberately single-line; page breaks and complex formulas remain unknown.
    """
    for start in _START.finditer(text):
        # Bound the definition at its line, rather than skipping across another
        # paragraph or a table cell. Require the preceding local sentence not
        # to signal nonassertion or a counterfactual.
        line_a=text.rfind("\n",0,start.start())+1
        line_b=text.find("\n",start.end())
        if line_b<0:line_b=len(text)
        if line_b-start.start()>1600:continue
        prefix=re.split(r"(?<=[.!?])[ \t]+",text[line_a:start.start()])[-1]
        if len(prefix)>200 or _UNSAFE.search(prefix):continue
        pos=start.end();pairs=[]
        matcher=_BEFORE if _BEFORE.match(text,pos,line_b) else _AFTER
        while pos<line_b:
            m=matcher.match(text,pos,line_b)
            if not m:break
            pairs.append(m);pos=m.end()
            join=_JOIN.match(text,pos,line_b)
            if join and matcher.match(text,join.end(),line_b):
                pos=join.end();continue
            break
        if not pairs:continue
        end=_END.match(text,pos,line_b)
        if not end:continue
        # endpos makes $ match an artificial end of line; never accept a
        # truncated list merely because the next cell/line was not parsed.
        if end.group().strip()=="" and line_b<len(text):continue
        # Do not ignore trailing exception/alternative clauses. Adjustment
        # language remains captured by original provision scope; other
        # remnants after a period are a separate sentence.
        tail=text[pos:line_b]
        if "adjust" in end.group().casefold():
            # An adjustment list can legitimately contain 'or' between stock
            # split/dividend events. Do not allow new amounts or exceptions.
            if _ADJUSTMENT_UNSAFE.search(tail.split(". ",1)[0]):continue
            if line_b<len(text) and not re.search(r"\.(?:[ \t]|$)",tail):continue
        elif _UNSAFE.search(tail.split(". ",1)[0]):continue
        classes=[" ".join(m.group("class").casefold().split()) for m in pairs]
        if len(set(classes))!=len(classes):continue
        label=start.group("series")
        if label is not None:
            label=" ".join(label.casefold().split())
            if len(pairs)!=1 or classes[0] not in (label+" preferred stock", label+" convertible preferred stock"):continue
        for m in pairs:
            yield {"amount_start":m.start("value"),"amount_end":m.end("value"),
                   "class_start":m.start("class"),"class_end":m.end("class"),
                   "definition_start":start.start(),"definition_end":end.end()}


def requires_binding(text):
    return bool(_START.search(text) and re.search(r"\b(?:with respect to|for each share of)\b",text,re.I))
