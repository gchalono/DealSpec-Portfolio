"""Three-arm synthetic experiment adapter; no network client or spend authority.

The standalone arm is an *unverified prediction* from the same proposals
consumed by the hybrid arm. It cannot write product state. Independent scoring
must check semantic support, scope, evidence and candidate/verified tier.
"""
from copy import deepcopy
from time import perf_counter
from .extraction import real_packet
from .questions import answer_with_trace
from .semantic import MAX_CANDIDATES, OfflineFixtureProvider

class _Capture:
    def __init__(self, provider):
        self.provider=provider
        self.proposals=None
        self.elapsed=None
        self.calls=0

    def candidates(self, docs):
        self.calls+=1
        start=perf_counter()
        try:
            proposals=self.provider.candidates(docs)
            if isinstance(proposals,list) and len(proposals)<=MAX_CANDIDATES:
                self.proposals=deepcopy(proposals)
            return proposals
        finally:
            self.elapsed=perf_counter()-start

def _prediction(proposals,q):
    # No truth claim: this mirrors a naive standalone extraction-to-answer
    # adapter, deliberately without deterministic evidence or scope checks.
    # Operative/absence/discrepancy not addressed by raw extraction alone.
    if q["kind"] not in ("fact","right") or q["basis"]!="document_statement":
        return {"status":"abstained","answer":None,"reason":"unsupported_standalone_question","evidence":[]}
    rows=[]
    for p in proposals or []:
        if not isinstance(p,dict) or p.get("key")!=q["key"]:continue
        ev=p.get("evidence")
        if not isinstance(ev,dict) or ev.get("document_id")!=q["scope"].get("document_id"):continue
        qualifiers=p.get("qualifiers")
        if not isinstance(qualifiers,dict):continue
        scope={"document_id":ev.get("document_id"),"section_id":ev.get("section_id"),"units":p.get("units")}
        scope.update({k:v.get("value") for k,v in qualifiers.items() if isinstance(v,dict) and k not in scope})
        if any(not isinstance(scope.get(k),str) or scope[k].casefold()!=v.casefold() for k,v in q["scope"].items()):continue
        if not isinstance(p.get("amount"),str):continue
        refs=[ev]
        if isinstance(p.get("provision_evidence"),dict):refs.append(p["provision_evidence"])
        for qualifier in qualifiers.values():
            if isinstance(qualifier,dict) and isinstance(qualifier.get("evidence"),list):
                refs.extend(x for x in qualifier["evidence"] if isinstance(x,dict))
        rows.append((p["amount"],scope,refs))
    if not rows or any(a!=rows[0][0] or s!=rows[0][1] for a,s,_ in rows):
        return {"status":"abstained","answer":None,"reason":"missing_or_conflicting_prediction","evidence":[]}
    amount,scope,_=rows[0]
    return {"status":"prediction","answer":amount,"scope":scope,"evidence":[e for _,_,refs in rows for e in refs],
            "reason":"standalone_unverified_prediction"}

def compare_three(raw, questions, provider, *, synthetic_only=False):
    """One provider invocation, identical inputs, three distinguishable tiers.

    Only explicitly synthetic fixtures allowed in this adapter. This flag is a
    caller declaration, not a classifier, licensing check or budget guard.
    Actual token/cost telemetry must come from an authorized metered transport;
    the offline fixture path has no inference cost.
    """
    if synthetic_only is not True:raise PermissionError("synthetic-only experiment requires explicit declaration")
    questions=tuple(questions)
    start=perf_counter()
    deterministic=real_packet(raw)
    d_answers=[answer_with_trace(deterministic,q) for q in questions]
    d_time=perf_counter()-start
    capture=_Capture(provider)
    start=perf_counter()
    hybrid=real_packet(raw,semantic_provider=capture)
    h_answers=[answer_with_trace(hybrid,q) for q in questions]
    h_time=perf_counter()-start
    start=perf_counter()
    predictions=[_prediction(capture.proposals,q) for q in questions]
    standalone_time=perf_counter()-start
    fixture=type(provider) is OfflineFixtureProvider
    return {"provider_calls":capture.calls,"provider_state":hybrid["semantic_extraction"]["provider_state"],
            "provider_elapsed_seconds":capture.elapsed,
            "inference_cost_usd":0 if fixture else None,"input_tokens":0 if fixture else None,"output_tokens":0 if fixture else None,
            "provider_kind":"offline_fixture" if fixture else "injected_unmetered",
            "deterministic":{"answers":d_answers,"mentions":deterministic["scoped_facts"],"elapsed_seconds":d_time},
            "standalone":{"answers":predictions,"raw_proposals":capture.proposals,"selection_elapsed_seconds":standalone_time,
                          "tier":"unverified_prediction"},
            "hybrid":{"answers":h_answers,"mentions":hybrid["scoped_facts"],"elapsed_seconds_including_provider":h_time,
                      "semantic_extraction":hybrid["semantic_extraction"]},
            "limitations":"Synthetic development only; independent labels required. Standalone raw predictions are not verified. Hybrid candidates remain candidates. No credentials, budget or licensing clearance is established by this adapter."}
