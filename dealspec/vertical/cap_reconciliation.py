"""Domain-only capitalization reconciliation interface for DS-07.
A schedule adapter supplies reviewed rows; this module never extracts tables.
"""
from dataclasses import dataclass
from .domain_bridge import EvidencePacket, ModelReview, iso, unresolved
from .runtime.financing import financing_round,n
from .runtime.economic_oracle import fields,encode
from .semantic import verify_reference
from .pipeline import digest
from fractions import Fraction as F

@dataclass(frozen=True)
class ScheduleReview:
    review_id: str
    reviewer: str
    packet_fingerprint: str
    schedule_fingerprint: str
    complete: bool
    qualifications: str

def reconcile_schedule(packet: EvidencePacket, request, model_review: ModelReview,
                       schedule, review: ScheduleReview, *, company, financing_event, as_of, known_at):
    """Compare closing schedule to a freshly computed modeled issuance.
    Holder and class identifiers must be canonical stable IDs in both inputs.
    Reviewed counts are assertions, not automatic semantic verification.
    """
    if not packet.assurance_ready:return unresolved("source_authentication_or_projection_missing")
    docs=packet.documents
    try:
        context=dict(company=company,financing_event=financing_event,as_of=iso(as_of),known_at=iso(known_at))
        if not company or not financing_event:return unresolved("scope_required")
        if (not isinstance(model_review,ModelReview) or not model_review.review_id or not model_review.reviewer or
            model_review.packet_fingerprint!=packet.fingerprint or not model_review.evidence or
            model_review.model_fingerprint!=digest({"request":request,"context":context})):
            return unresolved("model_review_missing_or_stale")
        model_evidence=[verify_reference(docs,e) for e in model_review.evidence]
        if (not isinstance(review,ScheduleReview) or not review.review_id or not review.reviewer or
            review.packet_fingerprint!=packet.fingerprint or review.schedule_fingerprint!=digest(schedule) or
            review.complete is not True or review.qualifications!="reviewed_none_or_resolved"):
            return unresolved("schedule_review_missing_stale_or_incomplete")
        fields(schedule,["company","financing_event","effective_on","recorded_on","status","rows","pool","fully_diluted","totals_evidence"])
        if (schedule["company"]!=company or schedule["financing_event"]!=financing_event or
            schedule["status"]!="closing_current" or iso(schedule["effective_on"])!=as_of or iso(schedule["recorded_on"])>known_at):
            return unresolved("schedule_temporal_scope_not_current_closing")
        if not isinstance(schedule["rows"],list) or not 1<=len(schedule["rows"])<=300 or not schedule["totals_evidence"]:
            return unresolved("schedule_rows_or_totals_missing")
        refs=[verify_reference(docs,e) for e in schedule["totals_evidence"]]
        observed={};row_evidence={};ratios={};seen=set();seen_spans=set()
        for row in schedule["rows"]:
            fields(row,["id","holder","security_class","legal_shares","ratio","evidence","footnote_status","footnote_evidence"])
            if any(not isinstance(row[k],str) or not row[k].strip() for k in ("id","holder","security_class")) or row["id"] in seen:
                return unresolved("duplicate_or_unknown_holder_class")
            seen.add(row["id"])
            if row["footnote_status"] not in ("none_reviewed","resolved_reviewed") or not row["evidence"] or (row["footnote_status"]=="resolved_reviewed" and not row["footnote_evidence"]):
                return unresolved("unresolved_schedule_footnote")
            ev=[verify_reference(docs,e) for e in row["evidence"]+row["footnote_evidence"]]
            k=(row["holder"],row["security_class"]);q=n(row["legal_shares"],"shares",True);ratio=n(row["ratio"],"ratio",True)
            if k in observed:return unresolved("duplicate_holder_class_row_requires_reconciliation")
            if row["security_class"] in ratios and ratios[row["security_class"]]!=ratio:
                return unresolved("inconsistent_schedule_class_ratio")
            anchors={(e["document_id"],e["section_id"],e["start"],e["end"]) for e in row["evidence"]}
            if anchors & seen_spans:return unresolved("row_evidence_reused_for_distinct_positions")
            seen_spans.update(anchors)
            ratios[row["security_class"]]=ratio;observed[k]=(q,ratio);row_evidence[k]=ev
        modeled=financing_round(request)
        if modeled["status"]!="modeled":return unresolved("financing_model_unresolved")
        expected={};class_ratios={}
        for pos in modeled["positions"].values():
            k=(pos["holder"],pos["security_class"]);q=F(pos["legal_shares"]);ratio=F(pos["common_equivalents_per_share"])
            if k[1] in class_ratios and class_ratios[k[1]]!=ratio:return unresolved("inconsistent_modeled_class_ratio")
            class_ratios[k[1]]=ratio
            expected[k]=(expected.get(k,(F(0),ratio))[0]+q,ratio)
        pool=n(schedule["pool"],"pool");fd=n(schedule["fully_diluted"],"fully diluted",True)
        actual_fd=sum((q*r for q,r in observed.values()),pool)
        discrepancies=[]
        def check(kind,exp,obs,ev,**identity):
            if exp!=obs:discrepancies.append({"kind":kind,"expected":exp,"observed":obs,"evidence":ev,**identity})
        for k in sorted(set(expected)|set(observed)):
            if k not in expected or k not in observed:
                discrepancies.append({"kind":"unmatched_holder_class","holder":k[0],"security_class":k[1],
                    "modeled_present":k in expected,"schedule_present":k in observed,"evidence":row_evidence.get(k,refs)})
                continue
            for i,label in enumerate(("legal_shares","conversion_ratio")):
                check(label,expected[k][i],observed[k][i],row_evidence[k],holder=k[0],security_class=k[1])
        check("reported_total_vs_rows",actual_fd,fd,refs)
        check("fully_diluted",F(modeled["post_money_fd"]),fd,refs)
        check("option_pool",F(modeled["unallocated_pool"]),pool,refs)
        return encode({"status":"conditional_discrepancies" if discrepancies else "conditional_match",
            "context":context,"modeled_fd":modeled["post_money_fd"],"schedule_fd":fd,"schedule_row_fd":actual_fd,
            "discrepancies":discrepancies,"model_evidence":packet.provenance(model_evidence),"schedule_evidence":packet.provenance(refs),
            "row_evidence":[{"holder":k[0],"security_class":k[1],"evidence":packet.provenance(v)} for k,v in row_evidence.items()],
            "packet_fingerprint":packet.fingerprint,"model_review_id":model_review.review_id,"schedule_review_id":review.review_id,
            "limitations":"Reviewed schedule rows and model assumptions; no inferred holders, no contractual or closing certification."})
    except (ValueError,TypeError,KeyError,ArithmeticError,AttributeError):
        return unresolved("invalid_or_stale_schedule_or_model")
