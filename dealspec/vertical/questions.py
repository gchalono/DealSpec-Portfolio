"""Question-addressable verification using the existing scoped packet snapshot."""
from __future__ import annotations
from decimal import Decimal
import re
from .scope import FIELDS,UNITS,evidence
from .resolution import all_evidence,compare
from .coverage import for_key

RIGHTS={"annual_info_days","quarterly_info_days"}
KINDS={"fact","right","discrepancy","absence"}
SCOPE_FIELDS=set(FIELDS)|{"document_id","section_id","units"}

def result(status,verification,answer,scope,reason,evidence_refs=(),missing=()):
    # Deduplicate exact source references without dropping qualifiers.
    refs={(e["document_id"],e["section_id"],e["start"],e["end"]):e for e in evidence_refs}
    return {"status":status,"verification_result":verification,"answer":answer,"scope":dict(scope),
            "reason":reason,"evidence":list(refs.values()),"missing_prerequisites":list(dict.fromkeys(missing))}
def abstain(verification,scope,reason,missing=(),refs=()):
    return result("abstained",verification,None,scope,reason,refs,missing)

def _match(m,scope):
    # Unknown does not satisfy an explicit scope predicate, but may represent
    # another competing mention: never discard it as definitely unrelated.
    unknown=False
    i=m["identity"]
    for k,v in scope.items():
        x=i.get(k)
        if x is None:unknown=True
        elif (str(x)!=v if k in ("document_id","section_id") else str(x).casefold()!=v.casefold()):return "different"
    return "unknown" if unknown else "match"
def _select(report,key,scope):
    choices=[];uncertain=[]
    for m in report["resolution"]["mentions"]:
        if m["identity"]["key"]!=key:continue
        match=_match(m,scope)
        if match=="different":continue
        if match=="unknown":uncertain.append(m)
        else:choices.append(m)
    refs=[e for m in choices+uncertain for e in all_evidence(m)]
    if any(m["state"]=="disputed" for m in choices+uncertain):
        return None,abstain("conflicting_evidence",scope,"Operator disputed a source candidate.",["resolved_dispute"],refs)
    if uncertain:
        return None,abstain("insufficient_evidence",scope,"At least one potentially relevant mention lacks requested scope.",["grounded_requested_scope"],refs)
    coverage=for_key(report["resolution"],scope.get("document_id"),key)
    if coverage["state"]!="no_detected_gap" and not choices:
        return None,abstain("insufficient_evidence",scope,"Potentially unextracted or qualified competing source text; coverage is not established.",
            ["source_coverage_review"],refs+[x["evidence"] for x in coverage["issues"]])
    if not choices:return None,abstain("insufficient_evidence",scope,"No supported scope-matched source statement. Missing evidence is not absence.",["source_statement"])
    if any(m["conflicting_qualifiers"] or not m["provision_evidence"] for m in choices):
        return None,abstain("unresolved",scope,"Clause scope is conflicting, qualified or not bounded.",["unambiguous_provision_scope"],refs)
    # Different values, classes, holders or status must not be collapsed.
    first=choices[0]["identity"]
    if any(Decimal(m["identity"]["amount"])!=Decimal(first["amount"]) for m in choices):
        return None,abstain("conflicting_evidence",scope,"Multiple distinct amounts in matching scope.",["unique_source_value"],refs)
    if any(any(m["identity"].get(k)!=first.get(k) for k in FIELDS) for m in choices):
        return None,abstain("unresolved",scope,"Multiple source scopes share the value; disambiguate.",["unique_scope"],refs)
    if coverage["state"]!="no_detected_gap" and any(m["state"]=="source_statement" for m in choices):
        return None,abstain("insufficient_evidence",scope,"Potentially unextracted or qualified competing source text; coverage is not established.",
            ["source_coverage_review"],refs+[x["evidence"] for x in coverage["issues"]])
    return next((m for m in choices if m["state"]=="source_statement"), choices[0]),None

def _explicit_absence(report,key,scope):
    """Only an entire unqualified negative statement in a named document.
    This is document-level express absence, not absence of a legal right."""
    if key not in RIGHTS:return abstain("unsupported",scope,"Express-negative extraction is limited to financial reporting statements.",["supported_negative_rule"])
    if set(scope)!={"document_id"}:
        return abstain("insufficient_evidence",scope,"Only unqualified document-local negative statements are supported.",["scope_specific_negative_clause"])
    kind="annual" if key=="annual_info_days" else "quarterly"
    pattern=re.compile(r"(?:No "+kind+r" financial statements are required\.|The Company is not required to deliver "+kind+r" financial statements\.)",re.I)
    d=next((d for d in report["documents"] if d["id"]==scope["document_id"]),None)
    if not d:return abstain("insufficient_evidence",scope,"Named document unavailable.",["document"])
    if d["role"] not in ("ira","side") or d["format"]!="text" or d["projection_state"]!="available" or d["warnings"]:
        return abstain("insufficient_evidence",scope,"Express absence requires a complete supported plain-text rights source.",["complete_plain_text_rights_source"])
    # Restrict to a complete bounded clause; a mixed legal document cannot
    # establish express absence safely from a detached negative fragment.
    ev=[]
    for sec in d["sections"]:
        txt=sec["text"].strip()
        if pattern.fullmatch(txt):
            start=sec["text"].find(txt);ev.append(evidence(d,sec,start,start+len(txt)))
    competing=[m for m in report["resolution"]["mentions"] if m["identity"]["document_id"]==d["id"] and m["identity"]["key"]==key]
    if competing and ev:return abstain("conflicting_evidence",scope,"Both negative and positive timing statements located.",["reconciled_provisions"],ev+[e for m in competing for e in all_evidence(m)])
    if len(ev)==1 and len(d["sections"])==1 and for_key(report["resolution"],d["id"],key)["state"]=="no_detected_gap":
        return result("answered","verified_absence",False,{**scope,"basis":"document_statement"},"The complete projected source expressly states no requirement; no finding about operative or other documents.",ev)
    return abstain("insufficient_evidence",scope,"No qualifying explicit negative statement. Missing evidence does not establish absence.",["explicit_negative_statement"])

def answer(report,question):
    if not isinstance(question,dict):raise ValueError("question object required")
    if set(question)-{"kind","key","scope","basis","other_document_id"}:raise ValueError("unknown question field")
    kind,key,basis=question.get("kind"),question.get("key"),question.get("basis")
    scope=question.get("scope")
    if not isinstance(kind,str) or not isinstance(key,str) or not isinstance(basis,str) or not isinstance(scope,dict) or not scope or set(scope)-SCOPE_FIELDS:
        raise ValueError("explicit typed scope and basis required")
    if any(not isinstance(v,str) or not v.strip() or len(v)>200 for v in scope.values()):raise ValueError("scope qualifier must be a nonempty string")
    if basis not in ("document_statement","operative"):raise ValueError("invalid basis")
    scoped={**scope,"basis":basis}
    if report.get("mode")!="real" or "resolution" not in report:
        return abstain("unsupported",scoped,"Scoped verification requires a reprocessed real packet.",["real_scoped_snapshot"])
    if kind not in KINDS or key not in UNITS or (kind=="right" and key not in RIGHTS):
        return abstain("unsupported",scoped,"Requested question or field outside supported extraction semantics.",["supported_question_type"])
    if basis=="operative":
        return abstain("unresolved",scoped,"Operative terms, execution, amendments and vested holder rights not independently established.",["operative_execution_evidence","resolved_amendment_effect","complete_applicable_packet"])
    if "document_id" not in scope:
        return abstain("insufficient_evidence",scoped,"Document-statement verification requires a named source.",["document_id"])
    if kind=="absence":return _explicit_absence(report,key,scope)
    m,err=_select(report,key,scope)
    if err:err["scope"]["basis"]=basis;return err
    if kind=="discrepancy":
        other=question.get("other_document_id")
        if not isinstance(other,str) or not other or other==scope["document_id"]:raise ValueError("distinct comparison source required")
        target,err=_select(report,key,{**scope,"document_id":other})
        if err:err["scope"]["basis"]=basis;return err
        comparison=compare(m,target,report["resolution"],documents={d["id"]:d for d in report["documents"]})
        refs=all_evidence(m)+all_evidence(target)+comparison.get("evidence",[])
        combined={"basis":basis,"left":m["identity"],"right":target["identity"]}
        if comparison["state"] not in ("verified_match","verified_discrepancy"):
            return abstain(comparison["state"],combined,comparison["reason"],comparison["missing"],refs)
        return result("answered",comparison["state"],{"left":m["identity"]["amount"],"right":target["identity"]["amount"]},combined,comparison["reason"],refs)
    if m["state"]=="semantic_candidate":
        # A valid quotation is not proof of the model's semantic label.
        # Measurable experimental prediction, not an affirmative verification.
        response=result("candidate","unverified_semantic_candidate",m["identity"]["amount"],
                      {**m["identity"],"basis":basis},"Exact source reference passed; semantic entailment and operative effect not verified.",
                      all_evidence(m),["independent_semantic_entailment"])
        response["semantic_provenance"]=m["semantic_provenance"]
        return response
    # Explicit statement answer, not current issuance or a legally vested right.
    return result("answered","supported_statement",m["identity"]["amount"],
                  {**m["identity"],"basis":basis},"A source occurrence explicitly states this amount; unknown scope is retained. No detected gap is not proof of completeness, uniqueness or uncontested contractual effect. Operative effect not verified.",all_evidence(m))


def answer_with_trace(report, question):
    """Observable stage attribution, not gold-based attribution of root cause."""
    response=answer(report,question)
    key=question["key"]
    doc=question["scope"].get("document_id")
    def local(m):
        i=m["identity"]
        return i["key"]==key and (doc is None or i["document_id"]==doc)
    raw=[m for m in report.get("scoped_facts",[]) if local(m)]
    resolved=[m for m in report.get("resolution",{}).get("mentions",[]) if local(m)]
    scope=question["scope"]
    matching=[m for m in resolved if _match(m,scope)=="match"]
    unknown=[m for m in resolved if _match(m,scope)=="unknown"]
    sides={}
    if question["kind"]=="discrepancy" and question.get("other_document_id"):
        for side,doc_id in (("left",doc),("right",question["other_document_id"])):
            predicate={**scope,"document_id":doc_id}
            rr=[m for m in report.get("scoped_facts",[]) if m["identity"]["key"]==key and m["identity"]["document_id"]==doc_id]
            rs=[m for m in report.get("resolution",{}).get("mentions",[]) if m["identity"]["key"]==key and m["identity"]["document_id"]==doc_id]
            sides[side]={"raw_key_mentions":len(rr),"resolved_key_mentions":len(rs),
                         "scope_matches":sum(_match(m,predicate)=="match" for m in rs),
                         "scope_unknown":sum(_match(m,predicate)=="unknown" for m in rs)}
    v=response["verification_result"]
    if v=="unsupported":stage="unsupported"
    elif question["basis"]=="operative":stage="operative_verification"
    elif question["kind"]=="absence":stage="absence_verification"
    elif not raw or any(not s["raw_key_mentions"] for s in sides.values()):stage="extraction"
    elif unknown or not matching or any(m["conflicting_qualifiers"] for m in matching) or any(s["scope_unknown"] or not s["scope_matches"] for s in sides.values()):stage="scope_resolution"
    elif question["kind"]=="discrepancy":stage="cross_document_verification"
    elif response["status"]=="candidate":stage="semantic_entailment"
    elif response["status"]=="answered":stage="answered"
    else:stage="answer_selection"
    return {"response":response,"trace":{"stage":stage,"raw_key_mentions":len(raw),
            "resolved_key_mentions":len(resolved),"scope_matches":len(matching),
            "scope_unknown":len(unknown),"comparison_sides":sides,"provider":report.get("semantic_extraction"),
            "attribution":"observed pipeline gate; gold review required for causal attribution"}}
