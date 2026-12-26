"""Evidence-grounded consent and veto analysis for specified corporate actions.

Pure function over a ``dealspec-legal-rights-0.1`` analysis. It lists the
approvals the supplied documents require for an action, evaluates stated
conditions where the packet states the facts, and reports every unresolved
fact. It never concludes that an action is authorized: corporate-law
approvals, agreements not supplied and vote outcomes are outside the packet.
"""
from fractions import Fraction
import re

from .legal_rights import SCHEMA as ANALYSIS_SCHEMA

SCHEMA = "dealspec-consent-analysis-0.1"

ACTIONS = {
    "new_financing": ("New equity financing (issuance of new shares or securities)",
                      r"\bissu(?:e|ance)\b|New Securities|\bsell\b.{0,40}securities|authorized number of shares|"
                      r"create .{0,60}(?:class|series)|reclassif"),
    "sale": ("Acquisition or sale of the company",
             r"Deemed Liquidation Event|\bmerger\b|consolidation|Sale of the Company|sale of (?:all|substantially all)|acquisition"),
    "charter_amendment": ("Amendment of the certificate of incorporation",
                          r"amend.{0,60}(?:Certificate of Incorporation|Charter|Certificate)|alter the rights, preferences or privileges"),
    "senior_securities": ("Issuance of senior or pari passu securities",
                          r"senior to|pari passu|create.{0,120}?(?:class|series)|unless the same ranks junior|reclassif"),
    "board_change": ("Change in board size or composition",
                     r"number of directors|\belect\b.{0,60}director|Board composition|remov.{0,30}director"),
    "liquidation": ("Liquidation or dissolution",
                    r"liquidat|dissol|wind(?:ing)? up|Deemed Liquidation Event"),
}
APPROVAL_CATEGORIES = ("protective_provisions", "voting_consent")
STANDING_GAP = ("Approvals required by applicable corporate law (for example board and stockholder approvals), by the "
                "company's bylaws, or by agreements not supplied are not analyzed. Vote outcomes and consents actually "
                "obtained are not evidenced in the packet.")


def _fraction(th):
    v = th.get("value")
    if v == "majority":
        return Fraction(1, 2), "more_than"
    if v == "two-thirds":
        return Fraction(2, 3), "at_least"
    if isinstance(v, str) and v.endswith("%"):
        return Fraction(v[:-1]) / 100, "at_least"
    return None, None


def _class_total(analysis, cls):
    out = analysis.get("outstanding") or {}
    if cls == "Preferred":
        rows = {k: v for k, v in out.items() if k.endswith("Preferred")}
        held = {h["security_class"] for i in analysis["investors"] for h in i["holdings"] if h["security_class"].endswith("Preferred")}
        if not rows or not held <= set(rows) or any(len(v) != 1 for v in rows.values()):
            return None, []
        return sum(v[0]["shares"] for v in rows.values()), [v[0]["evidence"] for v in rows.values()]
    rows = out.get(cls) or []
    if len(rows) != 1:
        return None, []
    return rows[0]["shares"], [rows[0]["evidence"]]


def _holding(analysis, investor, cls):
    inv = [i for i in analysis["investors"] if i["name"] == investor]
    if not inv or inv[0]["holdings_state"] != "stated":
        return None, []
    rows = [h for h in inv[0]["holdings"] if (h["security_class"].endswith("Preferred") if cls == "Preferred" else h["security_class"] == cls)]
    return sum(h["shares"] for h in rows), [h["evidence"] for h in rows]


def _condition_state(analysis, f):
    """Evaluate ownership/termination conditions from stated facts only."""
    states, notes, ev = [], [], []
    for c in f["conditions"]:
        if c["kind"] == "ownership_threshold" and c.get("scope") == "class_outstanding":
            total, tev = _class_total(analysis, c["security_class"])
            ev.append(c["evidence"])
            if total is None:
                states.append("conditional_unknown")
                notes.append(f"Requires at least {c['min_shares']:,} {c['security_class']} shares outstanding; outstanding count not stated.")
            elif total >= c["min_shares"]:
                states.append("applies")
                ev += tev
                notes.append(f"Stated outstanding {c['security_class']} ({total:,}) meets the {c['min_shares']:,}-share condition.")
            else:
                states.append("does_not_apply")
                ev += tev
                notes.append(f"Stated outstanding {c['security_class']} ({total:,}) is below the {c['min_shares']:,}-share condition.")
        elif c["kind"] == "termination":
            ev.append(c["evidence"])
            holder = next((b["party"] for b in f["beneficiaries"] if b["kind"] == "named_investor"), None)
            if c.get("holder_below") and holder:
                held, hev = _holding(analysis, holder, "Preferred")
                if held is None:
                    states.append("conditional_unknown")
                    notes.append(f"Terminates if {holder} falls below {c['min_shares']:,} shares; holdings not stated.")
                elif held < c["min_shares"]:
                    states.append("does_not_apply")
                    ev += hev
                    notes.append(f"Termination condition met on stated holdings ({held:,} < {c['min_shares']:,}).")
                else:
                    states.append("applies")
                    ev += hev
                    notes.append(f"Termination threshold not reached on stated holdings ({held:,}); other termination events not evidenced.")
            else:
                states.append("conditional_unknown")
                notes.append(f"Subject to termination ({c.get('trigger') or c['text']}); whether the event occurred is not evidenced.")
    if "does_not_apply" in states:
        return "does_not_apply", notes, ev
    if "conditional_unknown" in states:
        return "conditional_unknown", notes, ev
    return "applies", notes, ev


def _blocking(analysis, investor, th):
    cls = th.get("security_class")
    frac, comp = _fraction(th)
    if not investor or not cls or frac is None:
        return None
    held, hev = _holding(analysis, investor, cls)
    total, tev = _class_total(analysis, cls)
    if held is None or total is None:
        return {"state": "indeterminate", "reason": "Investor holdings or the class's outstanding share count are not stated.",
                "evidence": hev + tev}
    others = total - held
    need = frac * total
    passes_without = others > need if comp == "more_than" else others >= need
    alone = held > need if comp == "more_than" else held >= need
    note = ""
    if "as-converted" in (th.get("basis") or ""):
        note = " Vote measured as-converted; assumes one vote per preferred share (no conversion-price adjustment)."
    return {"state": "can_block_alone" if not passes_without else "cannot_block_alone",
            "can_approve_alone": alone, "investor_shares": held, "class_outstanding": total,
            "reason": f"{investor} holds {held:,} of {total:,} stated outstanding {cls} shares; approval needs "
                      f"{'more than' if comp == 'more_than' else 'at least'} {float(frac) * 100:g}%." + note,
            "evidence": hev + tev}


def analyze_action(analysis, action, investor=None):
    if action not in ACTIONS:
        raise ValueError("unsupported action; choose one of " + ", ".join(sorted(ACTIONS)))
    if (analysis or {}).get("schema") != ANALYSIS_SCHEMA:
        raise ValueError("rights analysis required")
    label, pattern = ACTIONS[action]
    rx = re.compile(pattern, re.I)
    required, vetoes, related, unresolved = [], [], [], [STANDING_GAP]
    for f in analysis["findings"]:
        if f["status"] == "missing" or not f["governing_document"]["operative_role"]:
            continue
        acts = (f["fields"].get("restricted_actions") or {}).get("value") or []
        hits = [a for a in acts if rx.search(a["text"])]
        if f["category"] in APPROVAL_CATEGORIES and hits:
            state, notes, cev = _condition_state(analysis, f)
            if state == "does_not_apply":
                related.append({"kind": "inapplicable_approval", "finding_id": f["id"], "reason": " ".join(notes),
                                "evidence": [f["operative_rule"]["evidence"], *cev]})
                continue
            definite = f["status"] == "supported"
            for th in f["thresholds"]:
                row = {"approving_body": th["approving_body"], "security_class": th.get("security_class"),
                       "threshold": th.get("value"), "comparator": th.get("comparator"), "basis": th.get("basis"),
                       "measure": th.get("measure"), "matched_actions": hits, "source_finding": f["id"],
                       "finding_status": f["status"], "review_state": f["review"]["state"],
                       "condition_state": state if definite else "conditional_unknown",
                       "condition_notes": notes + ([] if definite else [f"Source finding is {f['status']}: " + "; ".join(f["uncertainty"])]),
                       "evidence": [f["operative_rule"]["evidence"], th["evidence"], *([th["definition_evidence"]] if th.get("definition_evidence") else []), *cev]}
                if th.get("unresolved"):
                    row["condition_state"] = "conditional_unknown"
                    row["condition_notes"].append(th["unresolved"])
                    unresolved.append(f"{f['id']}: {th['unresolved']}")
                if investor and th.get("security_class"):
                    row["investor_position"] = _blocking(analysis, investor, th)
                if f["category"] == "voting_consent":
                    row["veto_holder"] = th["approving_body"]
                    if investor:
                        row["investor_position"] = {"state": "can_block_alone" if th["approving_body"] == investor else "not_this_investor",
                                                    "reason": "Individual consent right held by " + th["approving_body"] + ".",
                                                    "evidence": [th["evidence"]]}
                    vetoes.append(row)
                else:
                    required.append(row)
            for n in notes:
                if "not stated" in n or "not evidenced" in n:
                    unresolved.append(f"{f['id']}: {n}")
        elif action == "sale" and f["category"] == "drag_along":
            d = f["fields"]["drag_along"]
            related.append({"kind": "drag_along_mechanism", "finding_id": f["id"], "finding_status": f["status"],
                            "reason": "If these approvals are obtained, bound stockholders must vote for and sign the sale (subject to its conditions). "
                                      "This is a mechanism, not an approval requirement.",
                            "approvals": [{k: a.get(k) for k in ("approving_body", "value", "basis")} for a in d["triggering_approvals"]],
                            "approval_combination": d["approval_combination"], "evidence": f["source_spans"]})
        elif action in ("new_financing", "senior_securities") and f["category"] == "pro_rata" and f["subtype"] == "participation_right":
            related.append({"kind": "pro_rata_offer_obligation", "finding_id": f["id"], "finding_status": f["status"],
                            "reason": "The company must offer participation to the beneficiaries before issuing New Securities, subject to stated exclusions.",
                            "evidence": f["source_spans"]})
        elif action == "board_change" and f["category"] == "board_governance":
            related.append({"kind": "board_designation", "finding_id": f["id"], "finding_status": f["status"],
                            "reason": "Board seats are allocated by this provision; changes may require the designating party's action or a vote under it.",
                            "evidence": f["source_spans"]})
    for i in analysis["interactions"]:
        if i["kind"] in ("conflict", "defined_term_inconsistency") and any(
                x in {r["source_finding"] for r in required + vetoes} for x in [i.get("from_finding"), i.get("to_finding"), *i.get("affected_findings", [])]):
            unresolved.append(f"{i['id']}: {i['explanation']}")
    charter_read = any(d["role"] == "charter" and d["read"] for d in analysis["documents_considered"])
    if not charter_read:
        unresolved.append("No readable certificate of incorporation was supplied; class votes and protective provisions cannot be established.")
    conclusion = ("approvals_identified_not_authorized" if required or vetoes else
                  "insufficient_evidence" if not charter_read else "no_contractual_approval_identified_in_supplied_documents")
    return {"schema": SCHEMA, "action": action, "action_label": label, "investor": investor,
            "snapshot_id": analysis.get("snapshot_id"), "required_approvals": required, "investor_vetoes": vetoes,
            "related_provisions": related, "unresolved_facts": list(dict.fromkeys(unresolved)), "conclusion": conclusion,
            "conclusion_text": {
                "approvals_identified_not_authorized": "The supplied documents require the approvals listed; DealSpec does not determine that they were obtained or that the action is authorized.",
                "insufficient_evidence": "The packet does not contain the documents needed to identify required approvals.",
                "no_contractual_approval_identified_in_supplied_documents": "No contractual approval for this action was recognized in the supplied documents. This is not a finding that no approval is required.",
            }[conclusion],
            "assurance_eligible": False}
