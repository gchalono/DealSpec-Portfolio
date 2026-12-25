"""Conservative resolution inside the real packet pipeline.

Textual target resolution is not execution or legal priority resolution.
No fuzzy entity linkage or automatic supersession.
"""
from __future__ import annotations
from copy import deepcopy
from decimal import Decimal
import re
from .scope import evidence,bounds
from .pipeline import digest,sha
from .coverage import scan, for_key
from .term_graph import TermGraph

ALIAS=re.compile(r'\b(Security Class|Holder|Beneficiary|Purchaser|Company|Issuer)\s*:\s*[“"]([^”"\n]{1,80})[”"]',re.I)
# One explicit grammatical subject relation, not fuzzy mention proximity.
# An alias naming a class in this syntax is a typed use, not a global identity.
CLASS_SUBJECT=re.compile(r'^\s*(?:The\s+)?[“"]([^“"”\n]{2,80})[”"](?=\s+(?:purchase price per share|per[- ]share purchase price|original issue price)\b)',re.I)
AMENDMENT=re.compile(r"\b(?:amend(?:s|ed|ment|ments)?|waiv(?:e|es|ed|er)|supersed(?:e|es|ed)|restat(?:e|ed|ement)|terminat(?:e|ed|ion)|replac(?:e|ed|ement)|modif(?:y|ied|ication)|revis(?:e|ed|ion)|rescind(?:s|ed)?|no longer apply)\b",re.I)
# Topic vocabulary is intentionally broad and shared across all clause
# dependencies, not an answer extractor. A detached referenced provision with
# the same topic is potentially applicable until legal scope is reconciled.
TOPICS={
    "price": {"price","pricing","consideration"},
    "cash": {"price","pricing","consideration","proceeds"},
    "shares": {"shares","securities","capitalization","issuance"},
    "original_issue_price": {"price","pricing","consideration"},
    "liquidation_multiple": {"liquidation","preference","distribution"},
    "annual_info_days": {"annual","reporting","statements","deadline"},
    "quarterly_info_days": {"quarterly","reporting","statements","deadline"},
}
# A tightly bounded, two-statement amendment declaration. The notice section is
# named, not located or verified legally; the second clause is evidence only
# of an explicit statement that purchase pricing is unchanged. Broad matching
# of phrases inside an otherwise unknown amendment would be unsafe.
_NOTICE_ONLY=re.compile(
    r"\s*(?P<notice>(?P<target>Section\s+[0-9]{1,6}(?:\.[0-9]{1,6}){0,4}\s+\(Notices?\))"
    r"(?:\s+of\s+the\s+Stock\s+Purchase\s+Agreement)?\s+is\s+amended\s+solely\s+to\s+"
    r"(?:update|change|correct)\s+the\s+(?:postal|mailing)\s+address\.)"
    r"\s+(?P<unchanged>The\s+(?:substantive\s+)?purchase\s+price\s+"
    r"provision(?:s\s+(?:are|remain)|\s+(?:is|remains))\s+unchanged\.)\s*",
    re.I|re.ASCII)
_NOTICE_MAX=1600

def _notice_only_relation(doc,diagnostics):
    # Only a standalone, lossless, plain-text declaration in the SPA role.
    # Normalization, hidden content, clipping and arbitrary surrounding text
    # must not transform a qualifier or extra effect into an unrelated notice.
    if (doc["role"]!="spa" or doc["projection_method"]!="canonical-text"
            or doc["projection_state"]!="available" or doc["warnings"]
            or doc["raw_sha256"]!=doc["projection_sha256"]
            or len(doc["sections"])!=1 or diagnostics.get("truncated")):
        return None
    sec=doc["sections"][0];text=sec["text"]
    if not 0<len(text)<=_NOTICE_MAX or text!=doc["text"] or sec["start"]!=0:
        return None
    m=_NOTICE_ONLY.fullmatch(text)
    if m is None:return None
    return {"document_id":doc["id"],"state":"stated_notice_only_pricing_unchanged",
            "scope_key":"price","operative_state":"unresolved",
            "source":evidence(doc,sec,0,len(text)),
            **{k:evidence(doc,sec,*m.span(k)) for k in ("target","notice","unchanged")}}

def _price_amendment_evidence(a,b,resolution,documents):
    """Malformed or stale dependency metadata is not authority to skip a veto."""
    try:return _checked_price_amendment_evidence(a,b,resolution,documents)
    except (KeyError,TypeError,ValueError,AttributeError,StopIteration):return None

def _checked_price_amendment_evidence(a,b,resolution,documents):
    """Return dependency refs only for explicitly unrelated pricing declarations.

    Missing/ambiguous relations, unclassified third documents, truncation and
    stale resolution metadata all fail closed. No legal effect is adjudicated.
    """
    if a["key"]!="price" or b["key"]!="price" or not isinstance(documents,dict):return None
    from .semantic import verify_reference
    signals=resolution["amendment_signals"];relations=resolution.get("amendment_relations",[])
    packet=resolution.get("amendment_context",{})
    compared={a["document_id"],b["document_id"]}
    if not packet.get("scan_available") or not relations or set(documents)!=set(packet.get("document_ids",[])):return None
    related={r["document_id"] for r in relations}
    if (len(related)!=len(relations) or related&compared
            or set(packet.get("document_ids",[]))!=related|compared
            or len(signals)!=len(relations)
            or {r["document_id"] for r in signals}!=related):
        return None
    refs=[]
    for r in relations:
        if (r.get("state")!="stated_notice_only_pricing_unchanged" or r.get("scope_key")!="price"
                or r.get("operative_state")!="unresolved"):
            return None
        # Validate full-source and relation-span consistency, not a detached
        # boolean on a stale report. Source was made only from a lossless
        # original projection by _notice_only_relation.
        source=r["source"];text=source["quote"]
        verify_reference(documents,source)
        if _notice_only_relation(documents[r["document_id"]],{})!=r:return None
        if (not 0<len(text)<=_NOTICE_MAX or source["start"]!=0 or source["end"]!=len(text)
                or source["document_id"]!=r["document_id"]
                or sha(text)!=source["raw_sha256"] or source["raw_sha256"]!=source["projection_sha256"]):
            return None
        match=_NOTICE_ONLY.fullmatch(text)
        if match is None:return None
        def exact(e,start,end):
            return (e.get("start")==start and e.get("end")==end
                    and e.get("quote")==text[start:end]
                    and all(e.get(k)==source[k] for k in ("document_id","section_id","raw_sha256","projection_sha256")))
        for k in ("target","notice","unchanged"):
            if not exact(r[k],*match.span(k)):return None
        signal=next(s for s in signals if s["document_id"]==r["document_id"])
        cue=list(AMENDMENT.finditer(text))
        if len(cue)!=1 or signal["state"]!="unresolved_effect" or not exact(signal["evidence"],*cue[0].span()):
            return None
        refs += [r[k] for k in ("target","notice","unchanged")]
    return refs

WORD=re.compile(r"[A-Za-z]+")
REQUIRED=("company","financing_event","security_class","instrument","holder","status","effective_date","recorded_date")
def all_evidence(m):
    refs=m["evidence"]+m["provision_evidence"]+[e for spans in m["qualifier_evidence"].values() for e in spans]
    semantic=m.get("semantic_provenance",{})
    refs += [e for link in semantic.get("definition_links",[]) for e in (link["reference"],link["target"])]
    if semantic.get("fund"):refs += semantic["fund"]["evidence"]
    return refs

def resolve_packet(documents, mentions, diagnostics):
    bydoc={d["id"]:d for d in documents}
    diag={d["document_id"]:d for d in diagnostics}
    out=deepcopy(mentions);links=[];amendments=[];amendment_relations=[];amendment_truncated=False
    graphs={d["id"]:TermGraph(d,diag.get(d["id"],{})) for d in documents}
    for d in documents:
        relation=_notice_only_relation(d,diag.get(d["id"],{}))
        if relation is not None:amendment_relations.append(relation)
        for sec in d["sections"]:
            for m in AMENDMENT.finditer(sec["text"]):
                if len(amendments)>=200:
                    amendment_truncated=True;break
                amendments.append({"document_id":d["id"],"state":"unresolved_effect",
                                   "evidence":evidence(d,sec,m.start(),m.end())})
    for m in out:
        i=m["identity"];d=bydoc[i["document_id"]];di=diag.get(d["id"],{})
        if not m["provision_evidence"] or "context" in m["conflicting_qualifiers"]:continue
        span=m["provision_evidence"][0]
        sec=next(s for s in d["sections"] if s["id"]==span["section_id"])
        refs={}
        for a in ALIAS.finditer(span["quote"]):
            field={"security class":"security_class","holder":"holder","beneficiary":"holder","purchaser":"holder","company":"company","issuer":"company"}[a.group(1).lower()]
            refs.setdefault(field,[]).append((a,a.group(2),False))
        subject=CLASS_SUBJECT.match(span["quote"])
        if subject and i["key"] in ("price","original_issue_price"):
            refs.setdefault("security_class",[]).append((subject,subject.group(1),True))
        for field, occurrences in refs.items():
            for a,term,natural in occurrences:
                ref=evidence(d,sec,span["start"]-sec["start"]+a.start(),span["start"]-sec["start"]+a.end())
                state="unresolved";path=[];new=None;why="unbound_use"
                # Typed leading alias must introduce the term before the amount.
                leading=(span["start"]+a.end()<=m["evidence"][0]["start"] and (natural or bool(re.match(r"\s*;",span["quote"][a.end():]))))
                if leading and len(occurrences)==1:
                    new,path,why=graphs[d["id"]].resolve(term,field)
                target=path[-1] if new else None
                existing=i.get(field)
                if new and field not in m["conflicting_qualifiers"] and (existing is None or existing.casefold()==new.casefold()):
                    i[field]=new;m["qualifier_evidence"][field]+=[ref,*path]
                    if field=="security_class" and i.get("instrument") is None and new.lower().endswith("stock"):
                        i["instrument"]="Common Stock" if new.lower()=="common stock" else "Preferred Stock"
                        m["qualifier_evidence"]["instrument"]+=[ref,*path]
                    state="resolved_textual_alias"
                else:
                    # Unresolved alias cannot silently coexist with another
                    # positive string for the same field.
                    i[field]=None
                    m["qualifier_evidence"][field]+=[ref,*path]
                    if field=="security_class":i["instrument"]=None
                    if field not in m["conflicting_qualifiers"]:m["conflicting_qualifiers"].append(field)
                links.append({"mention_id":m["id"],"field":field,"state":state,"reference":ref,"target":target,"path":path,"reason":why})
        # A reference attached to the factual provision is a dependency.
        # Finding its heading alone cannot validate the incorporated terms.
        for r in di.get("references",[]):
            e=r["reference"]
            rs=next(x for x in d["sections"] if x["id"]==e["section_id"])
            left,right=bounds(rs["text"],e["start"]-rs["start"],e["end"]-rs["start"])
            words={w.casefold() for w in WORD.findall(rs["text"][left:right])}
            attached=e["section_id"]==span["section_id"] and span["start"]<=e["start"]<e["end"]<=span["end"]
            if attached or words & TOPICS.get(i["key"],set()):
                m["conflicting_qualifiers"].append("cross_reference")
                m["qualifier_evidence"]["provision"].append({**e,"projection_sha256":d["projection_sha256"]})
                if right-left<=1600:
                    m["qualifier_evidence"]["provision"].append(evidence(d,rs,left,right))
        if di.get("truncated"):
            m["conflicting_qualifiers"].append("reference_diagnostics_truncated")
    for m in out:
        m["conflicting_qualifiers"]=sorted(set(m["conflicting_qualifiers"]))
        m["resolved_fingerprint"]=digest({"source_id":m["id"],"identity":m["identity"],"qualifier_evidence":m["qualifier_evidence"],"conflicting_qualifiers":m["conflicting_qualifiers"]})
    references=[]
    for d in diagnostics:
        for r in d.get("references",[]):
            ok=not d.get("truncated") and r["state"]=="single_textual_target_candidate" and len(r["targets"])==1
            references.append({"document_id":d["document_id"],"kind":r["kind"],"label":r["label"],
                               "state":"resolved_textual_target" if ok else "unresolved",
                               "reference":r["reference"],"targets":r["targets"] if ok else [],
                               "operative_state":"unresolved"})
    return {"mentions":out,"definition_links":links,"references":references,
            "amendment_signals":amendments,"amendment_signals_truncated":amendment_truncated,
            "amendment_relations":amendment_relations,
            "amendment_context":{"document_ids":[d["id"] for d in documents],
                "scan_available":all(d["projection_state"]=="available" and d["id"] in diag and not diag[d["id"]].get("truncated")
                                     for d in documents)},
            "coverage_scan":scan(documents,out),"operative_state":"unresolved"}

def compare(left,right,resolution,*,documents=None):
    """Compare grounded assertions only; no enforceability conclusion."""
    for input_mention in (left,right):
        matches=[m for m in resolution.get("mentions",[]) if isinstance(input_mention,dict) and m["id"]==input_mention.get("id")]
        if len(matches)!=1 or matches[0]!=input_mention:
            return {"state":"unresolved","reason":"Comparison inputs must exactly match canonical source mentions.","missing":["canonical_mentions"]}
    a,b=left["identity"],right["identity"]
    missing=[];different=[]
    if a["document_id"]==b["document_id"]:
        return {"state":"unresolved","reason":"Distinct source documents required.","missing":["distinct_documents"]}
    if left["state"]!="source_statement" or right["state"]!="source_statement":
        return {"state":"conflicting_evidence","reason":"A source mention is disputed.","missing":[]}
    if any(for_key(resolution,i["document_id"],i["key"])["state"]!="no_detected_gap" for i in (a,b)):
        return {"state":"insufficient_evidence","reason":"Potentially unextracted or qualified competing source text requires review.","missing":["source_coverage_review"]}
    # Direct comparison is also a public helper. Do not bypass the question
    # adapter's competing-mention gate by comparing two chosen rows directly.
    for chosen in (left,right):
        i=chosen["identity"]
        for m in resolution["mentions"]:
            j=m["identity"]
            if m["id"]==chosen["id"] or (j["document_id"],j["key"])!=(i["document_id"],i["key"]):continue
            # A missing qualifier cannot establish that an alternative is unrelated.
            if any(i.get(k) is not None and j.get(k) is not None and str(i[k]).casefold()!=str(j[k]).casefold()
                   for k in REQUIRED+("currency","units")):continue
            if (m["state"]!="source_statement" or m["conflicting_qualifiers"] or not m["provision_evidence"]
                or Decimal(i["amount"])!=Decimal(j["amount"])
                or any(i.get(k)!=j.get(k) for k in REQUIRED+("currency","units"))):
                return {"state":"conflicting_evidence","reason":"Other potentially compatible source statements require review.","missing":["unique_source_value"]}
    if left["conflicting_qualifiers"] or right["conflicting_qualifiers"]:
        return {"state":"unresolved","reason":"Scope qualifiers conflict or are not attached.","missing":["unambiguous_scope"]}
    if not left["provision_evidence"] or not right["provision_evidence"]:
        return {"state":"insufficient_evidence","reason":"Bounded provision text is required.","missing":["provision_evidence"]}
    for field in REQUIRED+("key","units"):
        if a.get(field) is None or b.get(field) is None:missing.append(field)
        elif field!="recorded_date" and a[field].casefold()!=b[field].casefold():different.append(field)
    if a.get("units") in ("currency","currency_per_share"):
        if a.get("currency") is None or b.get("currency") is None:missing.append("currency")
        elif a["currency"]!=b["currency"]:different.append("currency")
    if a.get("status") not in ("proposed","executed") or b.get("status") not in ("proposed","executed"):
        missing.append("compatible_nonconditional_status")
    amendment_refs=[]
    packet_ids=set(resolution.get("amendment_context",{}).get("document_ids",[]))
    # Even unrecognized third-document wording may qualify a price. In the
    # supported bounded comparison, every additional source needs an explicit
    # unrelated dependency relation. Lack of a lexical amendment cue is not
    # evidence that an additional document cannot affect the terms.
    extra_sources=bool(packet_ids-{a["document_id"],b["document_id"]})
    if documents is not None and set(documents)!=packet_ids:
        missing.append("complete_dependency_context")
    if resolution["amendment_signals"] or resolution["amendment_signals_truncated"] or resolution.get("amendment_relations") or extra_sources:
        # Always retain the underlying signals. Only an independently bounded
        # unrelated notice declaration can cease blocking a price statement
        # comparison. All raw amendment effects remain legally unresolved.
        if not resolution["amendment_signals_truncated"]:
            amendment_refs=_price_amendment_evidence(a,b,resolution,documents)
        else:amendment_refs=None
        if amendment_refs is None:
            missing.append("resolved_amendment_effect")
            amendment_refs=[]
            if documents is not None:
                from .semantic import verify_reference
                for signal in resolution["amendment_signals"]:
                    try:amendment_refs.append(verify_reference(documents,signal["evidence"]))
                    except (KeyError,TypeError,ValueError):continue
    extra={"evidence":amendment_refs} if amendment_refs else {}
    if different:return {"state":"unresolved","reason":"Document statement scopes differ: "+", ".join(different),"missing":different+missing,**extra}
    if missing:return {"state":"insufficient_evidence","reason":"Comparability not established.","missing":missing,**extra}
    notice_reason=(" Standalone notice amendment text expressly limits its target and states purchase pricing unchanged; no legal priority inferred." if amendment_refs else "")
    return {"state":"verified_match" if Decimal(a["amount"])==Decimal(b["amount"]) else "verified_discrepancy",
            "reason":"Comparison of two equally scoped explicit source occurrences only; no detected gap is not proof of exhaustive or uncontested terms. Operative legal effect unresolved."+notice_reason,"missing":[],**extra}
