"""Recompute review-only schedule/disclosure comparisons from pinned annotations.

No original contract ingestion, journal writes, payment inference or admission.
The schedule packet is an existing operator annotation, not reverified evidence.
"""
import json
import re
from decimal import Decimal, localcontext
from .longitudinal_view import digest, read_local, MAX_PACKET, text, iso

MAX_ANNOTATIONS = 4_000_000

def pinned(path, expected):
    raw = read_local(path, MAX_ANNOTATIONS)
    if digest(raw) != expected:
        raise ValueError("annotation packet digest mismatch")
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate annotation key")
            result[key] = value
        return result
    return json.loads(raw, object_pairs_hook=pairs)

def money(value, *, signed=False):
    if not isinstance(value, str) or not re.fullmatch(
        (r"-?" if signed else "") + r"[0-9]{1,18}(?:\.[0-9]{1,12})?", value
    ):
        raise ValueError("invalid exact decimal annotation")
    return Decimal(value)

def shares(value):
    if type(value) is not int or not 0 < value <= 10**15:
        raise ValueError("invalid scheduled or reported share count")
    return value

def dec(value):
    return format(value, "f")

def reconcile(view, schedule, schedule_sha, supplement):
    if view.get("assurance_eligible") is not False:
        raise ValueError("review-only view required")
    if (schedule.get("review_state") != "quarantined_no_visibility_no_operative_assurance"
            or supplement.get("base_packet_sha256") != schedule_sha
            or supplement.get("base_packet_version") != schedule.get("packet_version")
            or supplement.get("status") != "quarantined_no_visible_projection_no_operative_review"
            or type(supplement.get("authorized_reviews")) is not int or supplement["authorized_reviews"] != 0
            or supplement.get("assurance_eligible_documents") != 0):
        raise ValueError("pinned provisional annotation relationship required")
    calculations = schedule["calculations"]
    comparisons = supplement["comparisons"]
    if not 1 <= len(calculations) <= 100 or len(comparisons) != len(calculations):
        raise ValueError("incomplete comparison coverage")
    by_id = {c["tranche"]: c for c in calculations}
    events = {e["id"]: e for e in view["events"]}
    if len(by_id) != len(calculations) or len(events) != len(view["events"]):
        raise ValueError("duplicate tranche or event")
    rows = []
    seen = set()
    with localcontext() as ctx:
        ctx.prec = 60
        for c in comparisons:
            tranche = text(c["tranche"], 100)
            if tranche in seen or tranche not in by_id or tranche not in events:
                raise ValueError("duplicate or unmatched comparison")
            seen.add(tranche)
            s, e = by_id[tranche], events[tranche]
            if (c["assurance_eligible"] is not False or c["independent_review"] != "not performed"
                    or s["status"] != "documentary_arithmetic_review_only"
                    or s["actual_closing"] != "unknown" or s["contractual_rounding"] != "unknown"
                    or e["assurance_eligible"] is not False or e["kind"] != "equity_purchase_reported"
                    or e["period_start"] != e["period_end"]
                    or e["period_end"] != c["reported_event_date"]
                    or e["recorded_date"] != c["filing_date"]
                    or any(c[k] != s[k] for k in ("investor", "security_class"))
                    or not iso(e["period_end"]) <= iso(e["recorded_date"])):
                raise ValueError("incompatible scope, dates or review status")
            ids = s["evidence_ids"]
            if not ids or len(set(ids)) != len(ids) or c["contract_evidence_ids"] != ids:
                raise ValueError("contract evidence identity mismatch")
            refs = []
            for eid in ids:
                ev = schedule["evidence"][eid]
                if ev["visibility_verified"] is not False or ev["operative_review_authorized"] is not False:
                    raise ValueError("unexpected operative contract annotation")
                src = [d for d in schedule["source_documents"].values() if d["id"] == ev["document_id"]]
                if len(src) != 1 or src[0]["sha256"] != ev["source_sha256"] or not ev["region_refs"]:
                    raise ValueError("contract evidence source mismatch")
                refs.append({"evidence_id": eid, "document_id": ev["document_id"],
                             "source_sha256": ev["source_sha256"], "accession": src[0]["accession"],
                             "coordinate_kind": schedule["offset_convention"],
                             "region_refs": ev["region_refs"]})
            dis = supplement["normalized_reading_aid_references"][c["disclosure_ref"]]
            matches = [r for r in e["references"] if r["source"] == dis["source"]
                       and r["source_sha256"] == dis["text_sha256"]
                       and r["span_sha256"] == dis["quote_sha256"]
                       and r["coordinate_kind"] == "normalized_reading_aid_bytes"]
            if dis["status"] != "review_only" or len(matches) != 1:
                raise ValueError("disclosure evidence mismatch")
            scheduled, reported = money(s["scheduled_consideration"]), money(e["amount_usd"])
            sq, rq = shares(s["scheduled_shares"]), shares(e["shares"])
            if (money(c["scheduled_consideration"]) != scheduled or money(c["disclosed_consideration"]) != reported
                    or shares(c["scheduled_shares"]) != sq or shares(c["disclosed_shares"]) != rq
                    or type(c["share_delta"]) is not int or c["share_delta"] != rq-sq
                    or money(c["consideration_delta"], signed=True) != reported-scheduled):
                raise ValueError("comparison annotation disagrees with recomputation")
            price = money(s["price_assumption"])
            computed = price * sq
            if price <= 0 or money(s["calculated_consideration"]) != computed or money(
                    s["calculated_minus_scheduled"], signed=True) != computed-scheduled:
                raise ValueError("schedule arithmetic annotation disagrees with recomputation")
            basis = text(s["price_basis"])
            rows.append({"tranche":tranche, "investor":text(s["investor"]),
                         "security_class":text(s["security_class"]), "scope":e["scope"],
                         "reported_event_date":e["period_end"], "filing_date":e["recorded_date"],
                         "scheduled_shares":sq, "reported_shares":rq, "share_delta":rq-sq,
                         "scheduled_consideration":dec(scheduled), "reported_consideration":dec(reported),
                         "reported_minus_scheduled":dec(reported-scheduled),
                         "price_assumption":dec(price), "price_basis":basis,
                         "shares_times_price":dec(computed),
                         "calculated_minus_scheduled":dec(computed-scheduled),
                         "comparison":"numeric_match_only" if rq==sq and reported==scheduled else "numeric_difference_only",
                         "contract_references":refs, "disclosure_references":matches,
                         "qualification":e["qualification"], "settlement":"unknown",
                         "contractual_rounding":"unknown", "assurance_eligible":False})
    return {"status":"review_only_pinned_annotations_recomputed", "assurance_eligible":False,
            "contract_source_rechecked":False, "rows":sorted(rows,key=lambda row:row["reported_event_date"]),
            "limitations":["Contract annotations are digest-pinned, not reprojected or semantically verified.",
                           "Disclosure references were byte-checked by the longitudinal view; scope pairing is operator-supplied.",
                           "Price assumptions do not establish operative terms; no payment, holdings, or breach conclusion."]}

def load_reconciliation(view, schedule_path, schedule_sha, supplement_path, supplement_sha):
    return reconcile(view, pinned(schedule_path, schedule_sha), schedule_sha,
                     pinned(supplement_path, supplement_sha))
