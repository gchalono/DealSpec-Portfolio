"""Route payloads for the legal-intelligence UI (consent, comparison, history).

Thin, pure adapters from the analysis services to the shapes the rights UI
consumes (coordination ledger issue #9). No interpretation happens here: every
value comes from ``legal_rights`` / ``legal_consent`` / ``legal_compare`` and
keeps its evidence spans.
"""
import re

from . import legal_rights as L
from .legal_compare import SUPERSEDE, _doc_targets, compare_investors, rights_history
from .legal_consent import analyze_action

CONSENT_SCHEMA = "dealspec-consent-analysis-0.1"
HISTORY_SCHEMA = "dealspec-rights-history-0.1"
ACTION_KEYS = {"new_financing": "new_financing", "sale": "sale_of_company", "charter_amendment": "charter_amendment",
               "senior_securities": "senior_securities", "board_change": "board_change", "liquidation": "liquidation"}
INTERNAL_ACTION = {v: k for k, v in ACTION_KEYS.items()}


def _completeness(result):
    groups = result["required_approvals"] + result["investor_vetoes"]
    if not groups:
        return "unresolved"
    if any(g["finding_status"] not in ("supported", "human_reviewed") for g in groups):
        return "unresolved"
    if any(g["condition_state"] != "applies" for g in groups):
        return "conditional"
    return "complete"


def consent_payload(analysis, investor=None):
    """Every specified action, in the UI's ``actions[]`` shape."""
    by_id = {f["id"]: f for f in analysis["findings"]}
    actions = []
    for internal, key in ACTION_KEYS.items():
        r = analyze_action(analysis, internal, investor)
        groups = r["required_approvals"] + r["investor_vetoes"]
        fids = sorted({g["source_finding"] for g in groups})
        conditions, exceptions = [], []
        for fid in fids:
            f = by_id[fid]
            conditions += [{"finding_id": fid, "text": c["text"], "kind": c.get("kind"), "evidence": c["evidence"]} for c in f["conditions"]]
            exceptions += [{"finding_id": fid, "text": e["text"], "evidence": e["evidence"]} for e in f["exceptions"]]
        consents = [m for m in analysis["investor_matrix"]
                    if m["finding_id"] in fids and m["role"] in ("approver", "beneficiary")
                    and (investor is None or m["investor"] == investor)]
        actions.append({
            "action_key": key, "label": r["action_label"], "completeness": _completeness(r),
            "approval_groups": [{**g, "value": g["threshold"],
                                 # Display fields: "a majority" already means more than half, and the vote is counted on the class.
                                 **({"comparator": "at_least"} if g["threshold"] == "majority" else {}),
                                 **({"measure": f"the outstanding {g['security_class']} Stock"}
                                    if g.get("security_class") in ("Preferred", "Common") or str(g.get("security_class") or "").startswith("Series ") else {}),
                                 "threshold_row": {"value": g["threshold"], "comparator": g["comparator"],
                                                        "security_class": g["security_class"], "basis": g["basis"]}}
                                for g in groups],
            "approval_combination": ("all_of" if len(groups) > 1 else "single" if groups else "none_identified"),
            "approval_combination_note": ("Each listed approval is a separate requirement in its own document; all must be "
                                          "obtained. DealSpec does not determine whether any was obtained." if groups else
                                          "No contractual approval for this action was recognised in the supplied documents."),
            "investor_consents": consents, "conditions": conditions, "exceptions": exceptions,
            "missing_prerequisites": [{"text": t} for t in r["unresolved_facts"]],
            "related_provisions": r["related_provisions"], "supporting_finding_ids": fids,
            "conclusion": r["conclusion"], "conclusion_text": r["conclusion_text"],
        })
    return {"schema": CONSENT_SCHEMA, "status": analysis["status"], "snapshot_id": analysis["snapshot_id"],
            "investor": investor, "actions": actions, "assurance_eligible": False,
            "limitations": ["Lists approvals required by the supplied documents only; never concludes an action is authorized."]}


def compare_payload(analysis, investors):
    return compare_investors(analysis, investors)


def rounds_from_report(report):
    """Group report documents into chronological rounds.

    Sources, in order: Claude 2's ``report.financing_history``
    (``rounds[{round_id, name, closing_date}]`` + ``documents[{document_id,
    round_id}]``), a report-level ``rounds[{round_id, label, effective_date?,
    document_ids[]}]`` manifest, or per-document ``round_id``. Without any of
    them the packet is one round and no cross-round change is asserted. Round
    dates from these indexes are packet metadata, not extracted from the
    agreement text, and are labelled as such.
    """
    report = report or {}
    docs = report.get("documents") or []
    by_id = {d["id"]: d for d in docs}
    fh = report.get("financing_history")
    if isinstance(fh, dict) and isinstance(fh.get("rounds"), list):
        member = {}
        for d in fh.get("documents") or []:
            if isinstance(d, dict) and d.get("document_id") in by_id and d.get("round_id"):
                member.setdefault(d["round_id"], []).append(by_id[d["document_id"]])
        for r in fh["rounds"]:
            for d in (r.get("documents") or []) if isinstance(r, dict) else []:
                if isinstance(d, dict) and d.get("document_id") in by_id and by_id[d["document_id"]] not in member.get(r.get("round_id"), []):
                    member.setdefault(r.get("round_id"), []).append(by_id[d["document_id"]])
        rounds = [{"round_id": r["round_id"], "label": r.get("name") or r["round_id"],
                   "effective_date": r.get("closing_date") or r.get("agreement_date"),
                   "date_source": "packet_index", "documents": member.get(r["round_id"], []),
                   # The packet index may state that a document supersedes an earlier one (e.g. a restated charter,
                   # whose text replaces the prior charter without saying so). Recorded as packet metadata.
                   "supersedes": {d["document_id"]: [x for x in ([d["supersedes"]] if isinstance(d.get("supersedes"), str)
                                                                 else d.get("supersedes") or []) if x in by_id]
                                  for d in (r.get("documents") or []) if isinstance(d, dict) and d.get("document_id") in by_id}}
                  for r in fh["rounds"] if isinstance(r, dict) and r.get("round_id")]
        rounds = [r for r in rounds if r["documents"]]
        if rounds:
            return sorted(rounds, key=lambda r: (r["effective_date"] is None, r["effective_date"] or ""))
    manifest = report.get("rounds")
    if isinstance(manifest, list) and manifest:
        rounds = [{"round_id": r["round_id"], "label": r.get("label") or r["round_id"], "effective_date": r.get("effective_date"),
                   "date_source": "packet_index", "documents": [by_id[i] for i in r.get("document_ids", []) if i in by_id]} for r in manifest]
        return [r for r in rounds if r["documents"]]
    if docs and all(d.get("round_id") for d in docs):
        order = []
        for d in docs:
            if d["round_id"] not in order:
                order.append(d["round_id"])
        return [{"round_id": rid, "label": rid, "documents": [d for d in docs if d["round_id"] == rid]} for rid in order]
    return [{"round_id": "current", "label": "Supplied packet", "documents": docs}]


# "the Prior Agreement shall be amended and restated in its entirety and superseded by this Agreement"
PASSIVE_SUPERSEDE = re.compile(r"(?P<what>the [A-Z][A-Za-z’' -]{2,60}?) shall be (?:amended and restated in its entirety and )?superseded by this")


def _prior_name(what, doc):
    """Resolve a defined short name ("the Prior Agreement") to the agreement it is defined as, in the same document."""
    term = re.sub(r"^the\s+", "", what.strip())
    m = re.search(r"(?P<full>[A-Z][A-Za-z’' -]{2,80}?(?:Agreement|Certificate of Incorporation))[^.(]{0,120}\(the [“\"]" + re.escape(term) + r"[”\"]\)",
                  doc.get("text") or "")
    return m["full"] if m else what


def documents_in_effect(rounds, round_id=None):
    """Documents of every round up to ``round_id`` (default: the latest), minus
    earlier documents that a later round's document expressly supersedes.

    Returns ``(documents, superseded[{document_id, by, evidence_text}])``.
    Only express supersession language removes a document; omission never does.
    """
    if round_id is not None and round_id not in {r["round_id"] for r in rounds}:
        raise ValueError("unknown round")
    current, superseded = [], []
    for r in rounds:
        earlier = list(current)
        investors = L._Packet(earlier + r["documents"]).investors if earlier else []
        for d in r["documents"]:
            for eid in (r.get("supersedes") or {}).get(d["id"], []):
                e = next((x for x in earlier if x["id"] == eid), None)
                if e is not None and e in current:
                    current.remove(e)
                    superseded.append({"document_id": eid, "by": d["id"], "basis": "packet_metadata",
                                       "evidence_text": f"Packet index: {d['id']} supersedes {eid}."})
            for line in (d.get("text") or "").splitlines():
                for m in list(SUPERSEDE.finditer(line)) + list(PASSIVE_SUPERSEDE.finditer(line)):
                    roles, side, _ = _doc_targets(_prior_name(m["what"], d) if m.re is PASSIVE_SUPERSEDE else m["what"], investors)
                    for e in earlier:
                        if e in current and ((e["role"] in roles and e["role"] != "side") or
                                             (e["role"] == "side" and side and any(n in e["text"] for n in side))):
                            current.remove(e)
                            superseded.append({"document_id": e["id"], "by": d["id"], "basis": "document_text",
                                               "evidence_text": line.strip()[:400]})
        current += r["documents"]
        if r["round_id"] == round_id:
            break
    return current, superseded


def analysis_for(report, round_id=None, reviews=None):
    """Rights analysis of the documents in effect as of ``round_id`` (default latest)."""
    rounds = rounds_from_report(report)
    docs, superseded = documents_in_effect(rounds, round_id)
    a = L.analyze_documents(docs, reviews=reviews, snapshot_id=(report or {}).get("snapshot_id"))
    scope_id = round_id or rounds[-1]["round_id"]
    origin = {d["id"]: r for r in rounds for d in r["documents"]}
    for f in a["findings"]:
        r = origin.get((f.get("governing_document") or {}).get("document_id"))
        if len(rounds) > 1 and r and r["round_id"] != scope_id and f["status"] != "missing":
            f["uncertainty"].append(f"Stated in an earlier-round document ({r['label']}) that no later supplied document expressly "
                                    "supersedes; whether it remains in effect is not established.")
    a["round_scope"] = {"round_id": scope_id, "rounds": [r["round_id"] for r in rounds],
                        "superseded_documents": superseded,
                        "note": ("Analysis covers the documents in effect as of this round: earlier documents are excluded only where a "
                                 "later document expressly supersedes them.") if len(rounds) > 1 else "Single round."}
    return a


def history_payload(report=None, rounds=None):
    """The UI's ``events[]`` shape over ``legal_compare.rights_history``."""
    rounds = rounds if rounds is not None else rounds_from_report(report)
    if not rounds or not any(r["documents"] for r in rounds):
        return {"schema": HISTORY_SCHEMA, "status": "insufficient_evidence", "rounds": [], "events": [],
                "limitations": ["No documents supplied."], "assurance_eligible": False}
    h = rights_history(rounds)
    docs_by_round = {r["round_id"]: r["documents"] for r in rounds}
    fp = {rid: {f["id"]: f["fingerprint"] for f in a["findings"]} for rid, a in h["analyses"].items()}
    named = {i["name"] for a in h["analyses"].values() for i in a["investors"]}
    events = []
    for c in h["changes"]:
        bens = c["beneficiaries"] or [None]
        ref = {"round_id": c["to_round"], "finding_id": c["to_finding"], "fingerprint": fp[c["to_round"]].get(c["to_finding"])} if c["to_finding"] else None
        prior = {"round_id": c["from_round"], "finding_id": c["from_finding"], "fingerprint": fp[c["from_round"]].get(c["from_finding"])} if c["from_finding"] else None
        prior_ev = [e for e in c["evidence"] if c["from_finding"] and e["document_id"] in {d["id"] for d in docs_by_round[c["from_round"]]}]
        for b in bens:
            events.append({"investor": b if b in named else None, "beneficiary": b, "category": c["category"], "subtype": c["subtype"], "round_id": c["to_round"],
                           "change": c["classification"], "basis": c["basis_kind"], "finding_ref": ref, "prior_finding_ref": prior,
                           "explanation": c["basis"], "changed_terms": c.get("changed_terms", []),
                           "evidence": [e for e in c["evidence"] if e not in prior_ev], "prior_evidence": prior_ev,
                           "uncertainty": c["uncertainty"]})
    single = len(rounds) == 1
    return {"schema": HISTORY_SCHEMA, "status": "single_round_only" if single else "analysis_review_only",
            "rounds": [{**r, "documents": [{"document_id": d["id"], "raw_sha256": d["raw_sha256"], "role": d["role"]}
                                           for d in docs_by_round[r["round_id"]]]} for r in h["rounds"]],
            "ordering_uncertainty": h["ordering_uncertainty"], "events": events, "counts": h["counts"],
            "limitations": (["Only one round of documents is available, so no cross-round change is asserted."] if single else [])
            + ["Omission of a provision from a later round is never treated as termination."],
            "assurance_eligible": False}

