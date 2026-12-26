"""Ask DealSpec: document-grounded answers to questions about the supplied packet.

Default mode is ``deterministic_demo``: the question is routed by fixed rules
to the structured rights, consent, comparison and history analyses, and the
answer is assembled from their findings. Every paragraph carries evidence
spans re-verified against the supplied documents. No language model is called
and the response says so.

``POST /api/ask`` first tries the AI answer (``legal_ai``: cached, or live
when enabled and within budget) and falls back to this rule-based answer.
"""
import re

from . import legal_rights as L
from .legal_api import analysis_for, history_payload
from .legal_compare import compare_investors
from .legal_consent import analyze_action

SCHEMA = "dealspec-legal-answer-0.1"
MAX_QUESTION = 500
DETERMINISTIC_NOTE = ("Deterministic demonstration: this answer was assembled by fixed rules from DealSpec's structured "
                      "analysis of the supplied documents. No language model was called.")

ACTION_WORDS = (
    ("senior_securities", r"\bsenior\b|pari passu"),
    ("charter_amendment", r"amend\w*.{0,40}(?:charter|certificate)|(?:charter|certificate).{0,20}amend"),
    ("sale", r"\bsale\b|\bsell (?:the )?company|\bacqui|\bmerg|change of control|exit"),
    ("liquidation", r"liquidat|dissol|wind(?:ing)? up"),
    ("board_change", r"\bboard\b.{0,30}(?:size|seat|change|expand|increase|add)|number of directors|add (?:a )?director"),
    ("new_financing", r"financ|raise|new round|issu\w* (?:new )?(?:shares|stock|securities)|new money"),
)
CATEGORY_WORDS = (
    ("drag_along", r"drag"),
    ("liquidation_preference", r"liquidation preference|\bpreference\b|participat\w* (?:preferred|in proceeds)|seniority|\bconversion\b"),
    ("anti_dilution", r"anti-?dilution|price protection|down round|weighted average|full ratchet"),
    ("information_inspection", r"information rights?|financial statements|inspect|\bbudget\b|\breports?\b"),
    ("pro_rata", r"pro rata|pro-rata|preemptive|participation rights?|right to (?:invest|participate)|new securities"),
    ("board_governance", r"\bboard\b|director|observer|designat"),
    ("protective_provisions", r"protective provision"),
    ("transfer_rofr_cosale", r"right of first refusal|\brofr\b|co-?sale|tag-?along|\btransfer"),
    ("registration", r"registration|demand rights?|piggy-?back|\bs-[13]\b"),
    ("side_letter_mfn", r"side letter|\bmfn\b|most favou?red"),
    ("voting_consent", r"\bveto\b|consent rights?"),
    ("amendment_waiver_termination", r"\bamend\w*|\bwaive|\bterminat"),
)
FINANCIAL = r"how much (?:will|would|does)|payout|proceeds of \$|\$\s?\d|waterfall|valuation|price per share|ownership percentage|fully diluted"
HISTORY = r"\bchang\w*|history|previous|prior round|earlier round|over time|since the|seed round|series [a-z] (?:to|vs)|added|removed|lost"
COMPARE = r"compar\w*|differ\w*|versus|\bvs\.?\b|same rights|more rights|better"
CONFLICT = r"conflict\w*|inconsisten\w*|discrepan\w*|contradict\w*"
APPROVAL = r"approv\w*|consent|\bveto\b|\bblock\b|vote|sign[- ]off|need permission|who must"


def _norm(s):
    return re.sub(r"\s+", " ", s or "").strip()


def _investors_in(question, analysis, explicit):
    names = [i["name"] for i in analysis["investors"]]
    found = [n for n in (explicit or []) if n in names]
    q = question.lower()
    for n in names:
        tokens = [t for t in re.findall(r"[A-Za-z][A-Za-z'&-]+", n) if t.lower() not in
                  {"fund", "funds", "lp", "llc", "l", "p", "inc", "partners", "capital", "ventures", "the", "holdings", "i", "ii", "iii"}]
        if n.lower() in q or (tokens and re.search(r"\b" + re.escape(tokens[0].lower()) + r"\b", q)):
            if n not in found:
                found.append(n)
    return found


def _route(question, investors):
    q = question.lower()
    if re.search(FINANCIAL, q):
        return "financial", None
    if re.search(CONFLICT, q):
        return "conflicts", None
    if re.search(HISTORY, q) and not re.search(r"change (?:in|to) (?:board|the board)", q):
        return "history", None
    if re.search(COMPARE, q) and len(investors) >= 2:
        return "compare", None
    if re.search(r"drag", q):
        return "category", "drag_along"
    if re.search(APPROVAL, q):
        for action, rx in ACTION_WORDS:
            if re.search(rx, q):
                return "consent", action
    for cat, rx in CATEGORY_WORDS:
        if re.search(rx, q):
            return "category", cat
    if investors and re.search(r"\brights?\b|entitled|get|have|hold", q):
        return "investor_overview", None
    return "out_of_scope", None


def _cite(*evs):
    out = []
    for e in evs:
        if e and e not in out:
            out.append(e)
    return out


def _para(text, citations, basis="source"):
    return {"text": text, "citations": _cite(*citations), "basis": basis}


def _term(v):
    if isinstance(v, dict):
        parts = [str(v[k]) for k in ("item", "text", "party", "class", "security_class", "value") if v.get(k) not in (None, "")]
        extra = f" within {v['days']} days" if v.get("days") and "days" not in " ".join(parts) else ""
        return (parts[0] if parts else "") + extra
    return str(v).replace("_", " ")


def _terms_text(f, limit=6):
    out = []
    for k, v in f["fields"].items():
        if not isinstance(v, dict) or "value" not in v or k in ("security_class",):
            continue
        val = v["value"]
        val = "; ".join(t for t in (_term(x) for x in val) if t) if isinstance(val, list) else _term(val)
        if val:
            out.append(f"{k.replace('_', ' ')}: {val}")
    return ("Stated terms — " + "; ".join(out[:limit]) + ".") if out else ""


def _finding_para(f, matrix_rows=()):
    text = f["summary"]
    terms = _terms_text(f)
    if terms and terms.lower()[15:60] not in text.lower():
        text += " " + terms
    if f["status"] == "conflicting":
        text += " The supplied documents state this provision inconsistently; see the uncertainty notes."
    elif f["status"] in ("ambiguous", "missing"):
        text += f" (Evidence is {f['status']}; not established.)"
    for m in matrix_rows:
        verb = {"applies": "applies to", "does_not_apply": "does not apply to", "conditional_unknown": "may apply to"}[m["applicability"]]
        text += f" It {verb} {m['investor']}: {m['reason']}"
    return _para(text, [f["operative_rule"]["evidence"], *[e for m in matrix_rows for e in m["evidence"]]])


def _rows(analysis, fid, investors):
    return [m for m in analysis["investor_matrix"] if m["finding_id"] == fid and m["investor"] in investors]


def _from_findings(analysis, findings, investors):
    paragraphs, conditions, exceptions, unc = [], [], [], []
    for f in findings:
        rows = _rows(analysis, f["id"], investors)
        if investors and rows and all(r["applicability"] == "does_not_apply" for r in rows):
            continue
        paragraphs.append(_finding_para(f, rows))
        conditions += [{"finding_id": f["id"], "text": c["text"], "evidence": c["evidence"]} for c in f["conditions"]]
        exceptions += [{"finding_id": f["id"], "text": e["text"], "evidence": e["evidence"]} for e in f["exceptions"]]
        unc += [{"finding_id": f["id"], "text": u} for u in f["uncertainty"]]
    return paragraphs, conditions, exceptions, unc


def _category(analysis, cat, investors):
    fs = [f for f in analysis["findings"] if f["status"] != "missing" and (
        f["category"] == cat
        # side-letter rights in this area (e.g. information rights granted by letter) answer the same question
        or (f["category"] == "side_letter_mfn" and (f["fields"].get("affects_category") or {}).get("value") == cat))]
    if cat == "drag_along":
        fs = [f for f in fs if f["subtype"] == "drag_along"] or fs
    label = L.CATEGORIES[cat] if isinstance(L.CATEGORIES, dict) else cat
    p, c, e, u = _from_findings(analysis, fs, investors)
    if not fs:
        cov = next((x for x in analysis["coverage"] if x["category"] == cat), {})
        return [], [], [], [{"text": f"No {label} provision was recognised in the supplied documents "
                                    f"({cov.get('state', 'not found')}). This means 'not established', not that no such right exists."}], []
    if investors and not p:
        p = [_para(f"No {label} provision in the supplied documents applies to {', '.join(investors)} on the stated holdings.",
                   [m["evidence"][0] for f in fs for m in _rows(analysis, f["id"], investors) if m["evidence"]][:3]
                   or [fs[0]["operative_rule"]["evidence"]], basis="derived")]
    return p, c, e, u, [f["id"] for f in fs]


def _consent(analysis, action, investors):
    inv = investors[0] if investors else None
    r = analyze_action(analysis, action, inv)
    p = []
    for g in r["required_approvals"] + r["investor_vetoes"]:
        t = (f"{r['action_label']}: requires approval of {g['approving_body']}"
             + (f" ({g['threshold']}, {g['basis']})" if g.get("threshold") not in (None, "consent") else " (individual consent)")
             + f" under {g['source_finding'].split(':')[0]} {g['source_finding'].split(':')[1]}.")
        if g.get("condition_notes"):
            t += " " + " ".join(g["condition_notes"])
        pos = g.get("investor_position") or {}
        if pos.get("reason"):
            phrase = {"can_block_alone": f"On stated holdings, {inv} can withhold this approval alone.",
                      "cannot_block_alone": f"On stated holdings, {inv} cannot withhold this approval alone.",
                      "holds_veto": f"{inv} holds this consent right individually.",
                      "indeterminate": f"Whether {inv} can withhold this approval alone cannot be determined from the supplied documents."
                      }.get(pos.get("state"), "")
            t += " " + pos["reason"] + (" " + phrase if phrase else "")
        p.append(_para(t, [*g["evidence"][:2], *[m["evidence"] for m in g["matched_actions"] if m.get("evidence")], *pos.get("evidence", [])],
                       basis="derived" if pos.get("reason") else "source"))
    p.append(_para(r["conclusion_text"], [], basis="limitation"))
    unc = [{"text": t} for t in r["unresolved_facts"]]
    return p, [], [], unc, sorted({g["source_finding"] for g in r["required_approvals"] + r["investor_vetoes"]}), r["conclusion"]


def _compare(analysis, investors):
    c = compare_investors(analysis, investors[:4])
    p = []
    for row in c["rows"]:
        if row["classification"] == "same_right":
            continue
        p.append(_para(f"{row['summary']} — {row['classification'].replace('_', ' ')}: {row['explanation']}", row["evidence"][:4], basis="derived"))
    same = [r for r in c["rows"] if r["classification"] == "same_right"]
    if same:
        p.append(_para(f"{len(same)} other recognised provisions apply in the same way to {' and '.join(investors[:4])}.",
                       [same[0]["evidence"][0]] if same[0]["evidence"] else [], basis="derived"))
    unc = [{"text": f"{r['summary']}: {r['explanation']}"} for r in c["rows"] if r["classification"] == "indeterminate"]
    return p, [], [], unc, [r["finding_id"] for r in c["rows"] if r["classification"] != "same_right"]


def _history(history, investors):
    if not history or history.get("status") == "single_round_only":
        return [], [], [], [{"text": "Only one round of documents is available, so changes across rounds cannot be determined."}], []
    p, fids = [], []
    for e in history["events"]:
        if investors and e["investor"] not in investors and e["investor"] is not None:
            continue
        if e["change"] == "added" and not investors:
            continue
        who = e["beneficiary"] or "holders generally"
        p.append(_para(f"{e['category'].replace('_', ' ')} ({e['subtype'].replace('_', ' ')}) for {who}: {e['change']} in round {e['round_id']}. {e['explanation']}",
                       [*e["prior_evidence"][:1], *e["evidence"][:2]], basis="derived"))
        fids += [x["finding_id"] for x in (e["finding_ref"], e["prior_finding_ref"]) if x]
    return p, [], [], [{"text": "Omission of a provision from a later round is never treated as termination."}], sorted(set(fids))


def _conflicts(analysis):
    p = []
    for i in analysis["interactions"]:
        if i["kind"] in ("conflict", "reference_mismatch", "defined_term_inconsistency"):
            p.append(_para(i.get("explanation") or i.get("summary") or i["kind"], i.get("evidence", [])[:4], basis="source"))
    ids = sorted({x for i in analysis["interactions"] if i["kind"] in ("conflict", "reference_mismatch", "defined_term_inconsistency")
                  for x in [i.get("from_finding"), i.get("to_finding"), *i.get("affected_findings", [])] if x})
    return p, [], [], [], ids


def _overview(analysis, investors):
    fids = sorted({m["finding_id"] for m in analysis["investor_matrix"] if m["investor"] in investors and m["applicability"] != "does_not_apply"})
    by = {f["id"]: f for f in analysis["findings"]}
    p, c, e, u = _from_findings(analysis, [by[i] for i in fids], investors)
    return p, c, e, u, fids


def verify_citations(paragraphs, documents):
    """Keep only citations that resolve exactly; flag paragraphs left unsupported."""
    docs = {d["id"]: d for d in documents}
    rejected = []
    for para in paragraphs:
        good = []
        for c in para["citations"]:
            d = docs.get(c.get("document_id"))
            ok = (d is not None and d.get("raw_sha256") == c.get("raw_sha256") and isinstance(c.get("start"), int)
                  and isinstance(c.get("end"), int) and 0 <= c["start"] < c["end"] <= len(d["text"])
                  and d["text"][c["start"]:c["end"]] == c.get("quote"))
            (good if ok else rejected).append(c)
        para["citations"] = good
        para["supported"] = bool(good) or para.get("basis") == "limitation"
    return rejected


def answer_question(analysis, documents, question, investors=None, round_id=None, history=None):
    """Answer ``question`` from ``analysis`` (``dealspec-legal-rights-0.1``) of ``documents``."""
    question = _norm(question)
    base = {"schema": SCHEMA, "question": question, "snapshot_id": analysis.get("snapshot_id"), "mode": "deterministic_demo",
            "mode_note": DETERMINISTIC_NOTE, "answer": {"paragraphs": []}, "conditions": [], "exceptions": [], "uncertainty": [],
            "supporting_finding_ids": [], "review": {"state": "unreviewed"}, "assurance_eligible": False,
            "provenance": {"engine": "dealspec.legal_qa deterministic router", "analysis_schema": analysis.get("schema"),
                           "packet_fingerprint": analysis.get("packet_fingerprint"),
                           "document_versions": [{"document_id": d["document_id"], "raw_sha256": d["raw_sha256"]}
                                                 for d in analysis.get("documents_considered", [])]},
            "disclaimer": "Not legal advice. Review the cited provisions before relying on any answer."}
    if not question or len(question) > MAX_QUESTION:
        return {**base, "status": "out_of_scope", "intent": "invalid",
                "uncertainty": [{"text": f"Ask a question of 1–{MAX_QUESTION} characters about the supplied financing documents."}]}
    investors = _investors_in(question, analysis, investors)
    intent, arg = _route(question, investors)
    base.update({"intent": intent, "scope": {"investors": investors, "round_id": round_id}})
    if intent == "financial":
        return {**base, "status": "out_of_scope", "uncertainty": [{"text": "Payout amounts, valuations and ownership percentages are calculated in "
                                                                           "DealSpec's financial analysis, not by Ask DealSpec. Ask about the contractual terms instead "
                                                                           "(for example: 'What liquidation preference does the Series A have?')."}]}
    if intent == "out_of_scope":
        return {**base, "status": "out_of_scope", "uncertainty": [{"text": "Ask DealSpec answers questions about the rights, approvals, "
                                                                           "comparisons and changes stated in the supplied financing documents."}]}
    conclusion = None
    if intent == "category":
        out = _category(analysis, arg, investors)
    elif intent == "consent":
        *out, conclusion = _consent(analysis, arg, investors)
    elif intent == "compare":
        out = _compare(analysis, investors)
    elif intent == "history":
        out = _history(history, investors)
    elif intent == "conflicts":
        out = _conflicts(analysis)
    else:
        out = _overview(analysis, investors)
    paragraphs, conditions, exceptions, unc, fids = out
    rejected = verify_citations(paragraphs, documents)
    by = {f["id"]: f for f in analysis["findings"]}
    statuses = {by[i]["status"] for i in fids if i in by}
    if rejected:
        unc.append({"text": f"{len(rejected)} citation(s) could not be re-verified against the current documents and were removed."})
    grounded = [p for p in paragraphs if p["citations"]]
    status = "answered" if grounded and statuses & {"supported", "human_reviewed", "conflicting"} or (grounded and intent in ("history", "compare", "conflicts")) else "insufficient_evidence"
    if "conflicting" in statuses:
        unc.append({"text": "At least one supporting provision is stated inconsistently across the supplied documents."})
    review_state = "human_reviewed" if fids and all(by[i]["review"]["state"] == "human_reviewed" for i in fids if i in by) else "unreviewed"
    result = {**base, "status": status, "answer": {"paragraphs": paragraphs}, "conditions": conditions, "exceptions": exceptions,
              "uncertainty": unc, "supporting_finding_ids": fids, "review": {"state": review_state}}
    if conclusion:
        result["consent_conclusion"] = conclusion
    return result


def workspace_answer(report, body, ai=None):
    """Validated entry point for ``POST /api/ask``.

    ``ai(report, question)`` returns an AI answer envelope or None. On None or failure the
    deterministic answer is returned, with a note saying why the AI answer is absent.
    """
    if not isinstance(body, dict) or set(body) - {"question", "snapshot_id", "investors", "round_id"} or "question" not in body:
        raise ValueError("question and snapshot required")
    if not isinstance(body["question"], str) or body.get("snapshot_id") != report.get("snapshot_id"):
        raise ValueError("stale snapshot")
    investors = body.get("investors") or []
    if not isinstance(investors, list) or len(investors) > 4 or not all(isinstance(x, str) and len(x) < 200 for x in investors):
        raise ValueError("invalid investors")
    rid = body.get("round_id")
    if rid is not None and not isinstance(rid, str):
        raise ValueError("invalid round")
    question = _norm(body["question"])
    if not question or len(question) > MAX_QUESTION:
        raise ValueError("question length")
    note = None
    if ai is not None:
        scoped = question
        if investors:
            scoped += f" (Investors in focus: {', '.join(investors)}.)"
        if rid:
            scoped += f" (Round in focus: {rid}.)"
        try:
            result = ai(report, scoped)
            if result is not None:
                return result
            note = "Live AI answers are not enabled here and no cached AI answer exists for this question."
        except Exception as exc:  # budget cap, missing key, network: fall back, never fail the request
            note = f"AI answer unavailable ({type(exc).__name__}); showing DealSpec's rule-based answer."
    documents = report.get("documents") or []
    analysis = analysis_for(report, rid)
    history = history_payload(report) if documents else None
    out = answer_question(analysis, documents, question, investors, rid, history)
    if note:
        out["uncertainty"] = [{"text": note}] + out["uncertainty"]
    return out


__all__ = ["answer_question", "workspace_answer", "verify_citations", "SCHEMA"]
