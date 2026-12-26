"""Investor-to-investor and cross-round rights comparison (review-only).

Both services are pure functions over ``dealspec-legal-rights-0.1`` analyses
(and, for history, the ingested documents of each round). They never infer
that an investor lacks a right because no clause was found, and never treat
omission from a later round as termination: only express termination,
waiver, preservation or supersession language changes that classification.
"""
import json
import re

from . import legal_rights as L

COMPARISON_SCHEMA = "dealspec-investor-comparison-0.1"
HISTORY_SCHEMA = "dealspec-rights-history-0.1"
CLASSIFICATIONS = ("same_right", "different_right", "investor_specific", "conditional_difference", "indeterminate")
CHANGES = ("added", "modified", "continued", "terminated", "waived", "indeterminate")


def _strip(node):
    """Structured content without spans, ids or citations (for comparison)."""
    if isinstance(node, dict):
        return {k: _strip(v) for k, v in sorted(node.items())
                if k not in ("evidence", "definition_evidence", "reference", "via", "item", "source_finding")}
    if isinstance(node, list):
        return [_strip(v) for v in node]
    return node


def _terms(f):
    return {"fields": _strip(f["fields"]), "thresholds": _strip(f["thresholds"]),
            "conditions": sorted(json.dumps(_strip(c), sort_keys=True) for c in f["conditions"] if c["kind"] != "termination"),
            "exceptions": sorted(e["text"] for e in f["exceptions"])}


def _effective_on(analysis, f, as_of):
    if not as_of or not f["governing_document"]:
        return True, None
    row = next((d for d in analysis["documents_considered"] if d["document_id"] == f["governing_document"]["document_id"]), None)
    if not row or row.get("effective_date_state") != "stated":
        return None, f"Effective date of {f['governing_document']['document_id']} is not established; effectiveness on {as_of} unknown."
    return row["effective_date"] <= as_of, None


# ------------------------------------------------------------ investor compare

def compare_investors(analysis, investors, as_of=None):
    if (analysis or {}).get("schema") != L.SCHEMA:
        raise ValueError("rights analysis required")
    names = [i["name"] for i in analysis["investors"]]
    if len(investors) < 2 or len(set(investors)) != len(investors):
        raise ValueError("select at least two distinct investors")
    unknown = [i for i in investors if i not in names]
    if unknown:
        raise ValueError("investor not stated in this packet: " + ", ".join(unknown))
    matrix = {}
    for r in analysis["investor_matrix"]:
        matrix.setdefault(r["finding_id"], {})[r["investor"]] = r
    by_id = {f["id"]: f for f in analysis["findings"]}
    mods = {}
    for i in analysis["interactions"]:
        if i["kind"] in ("side_letter_override", "amendment", "supplement") and i.get("to_finding"):
            mods.setdefault(i["to_finding"], []).append(i)
    rows, not_applicable = [], []
    for f in analysis["findings"]:
        if f["status"] == "missing" or f["id"] not in matrix:
            continue
        eff, eff_note = _effective_on(analysis, f, as_of)
        if eff is False:
            continue  # not yet effective on the selected date
        per = {}
        for inv in investors:
            m = matrix[f["id"]][inv]
            extra = []
            for i in mods.get(f["id"], []):
                src = by_id[i["from_finding"]]
                src_row = (matrix.get(src["id"]) or {}).get(inv)
                if src_row and src_row["applicability"] == "applies":
                    extra.append({"relation": i["kind"], "finding_id": src["id"], "summary": src["summary"],
                                  "operative_rule": src["operative_rule"], "interaction_id": i["id"]})
            per[inv] = {"applicability": m["applicability"], "role": m["role"], "reason": m["reason"],
                        "evidence": m["evidence"], "modified_by": extra}
        apps = {p["applicability"] for p in per.values()}
        mod_sets = {json.dumps(sorted(x["finding_id"] for x in p["modified_by"])) for p in per.values() if p["applicability"] == "applies"}
        if apps == {"does_not_apply"}:
            not_applicable.append(f["id"])
            continue
        if f["status"] in ("ambiguous", "conflicting") or eff is None:
            cls = "indeterminate"
            why = f"Finding is {f['status']}" + (f"; {eff_note}" if eff_note else "") + "; differences cannot be relied on."
        elif "conditional_unknown" in apps:
            cls = "indeterminate" if apps == {"conditional_unknown"} else "conditional_difference"
            why = "Applicability depends on facts the packet does not establish for at least one investor."
        elif apps == {"applies"} and sum(1 for b in f["beneficiaries"] if b["kind"] == "named_investor") > 1:
            cls = "different_right"
            why = "Separately granted to each named investor (for example one designation each); terms and conditions are stated per investor."
        elif apps == {"applies"}:
            cls = "different_right" if len(mod_sets) > 1 else "same_right"
            why = ("Applies to all selected investors, but side-letter or amendment terms differ by investor."
                   if cls == "different_right" else "Applies to all selected investors on the same stated terms.")
        elif f["level"] == "investor_specific" or any(b["kind"] == "named_investor" for b in f["beneficiaries"]):
            cls = "investor_specific"
            why = "Granted to a named investor; it applies only to that investor."
        elif f["threshold_conditioned"] or f["level"] == "threshold_conditioned":
            cls = "conditional_difference"
            why = "Applies only to investors meeting an ownership threshold; stated holdings differ."
        else:
            cls = "different_right"
            why = "Attaches to a security class or role that only some selected investors hold."
        evidence = [f["operative_rule"]["evidence"]] + [e for p in per.values() for e in p["evidence"]] + \
            [x["operative_rule"]["evidence"] for p in per.values() for x in p["modified_by"]]
        rows.append({"finding_id": f["id"], "category": f["category"], "subtype": f["subtype"], "summary": f["summary"],
                     "classification": cls, "explanation": why, "finding_status": f["status"], "per_investor": per,
                     "evidence": evidence})
    missing = [{"category": c["category"], "label": c["label"],
                "statement": "No provision recognised in the supplied documents. This does not establish that any investor lacks the right."}
               for c in analysis["coverage"] if c["state"] != "found"]
    return {"schema": COMPARISON_SCHEMA, "status": analysis["status"], "investors": investors, "as_of": as_of, "snapshot_id": analysis.get("snapshot_id"),
            "rows": rows, "not_applicable_to_selected": not_applicable, "not_established_categories": missing,
            "counts": {c: sum(1 for r in rows if r["classification"] == c) for c in CLASSIFICATIONS},
            "assurance_eligible": False}


# --------------------------------------------------------------- round history

SUPERSEDE = re.compile(r"(?:amends?,? restates?(?:,)? and supersedes|supersedes and replaces|supersedes|replaces) (?:in (?:its|their) entirety )?(?P<what>[^.;]{3,200})")
TERMINATE = re.compile(r"(?P<what>[^.;]{3,200}?) (?:is|are) hereby terminated")
WAIVE = re.compile(r"hereby (?:irrevocably )?waives? (?P<what>[^.;]{3,200})")
PRESERVE = re.compile(r"(?P<what>[^.;]{3,200}?) (?:shall )?(?:remains?|continues?|survives?) in full force and effect")


def _doc_targets(text, investors):
    """Which earlier documents a clause names: roles (by agreement name) and side letters (by counterparty)."""
    low = text.casefold().replace("’", "'")
    roles = {r for k, r in L.DOC_ALIASES.items() if k in low}
    side = {n for n in investors if n in text} if "side letter" in low or "letter agreement" in low else set()
    sections = set(re.findall(r"Sections? ((?:[A-Z]\.)?\d+(?:\.\d+)*)", text))
    return roles, side, sections


def _key(f):
    parties = sorted(b["party"] for b in f["beneficiaries"] if b["kind"] not in ("company", "approval_holders"))
    return (f["category"], f["subtype"], tuple(parties))


def _round_dates(analysis, supplied):
    if supplied:
        return supplied, "supplied"
    dates = sorted({d["effective_date"] for d in analysis["documents_considered"] if d.get("effective_date")})
    conflicting = any(d.get("effective_date_state") == "conflicting" for d in analysis["documents_considered"])
    if conflicting:
        return None, "conflicting"
    if not dates:
        return None, "not_stated"
    return dates[-1], "latest_stated_document_date" if len(dates) > 1 else "stated"


def _round_evidence(documents):
    packet = L._Packet(documents)
    return packet, packet.clauses


def rights_history(rounds):
    """``rounds``: chronological list of ``{round_id, label, documents, effective_date?}``."""
    if not isinstance(rounds, list) or len(rounds) < 1:
        raise ValueError("at least one round required")
    built = []
    for r in rounds:
        analysis = L.analyze_documents(r["documents"])
        date, state = _round_dates(analysis, r.get("effective_date"))
        if r.get("effective_date") and r.get("date_source"):
            state = r["date_source"]
        packet, clauses = _round_evidence(r["documents"])
        built.append({"round_id": r["round_id"], "label": r.get("label") or r["round_id"], "analysis": analysis,
                      "effective_date": date, "effective_date_state": state, "clauses": clauses, "packet": packet,
                      "supersedes": r.get("supersedes") or {}})
    order_note = []
    dates = [b["effective_date"] for b in built]
    if any(d is None for d in dates):
        order_note.append("At least one round has no established effective date; rounds are ordered as supplied.")
    elif dates != sorted(dates):
        order_note.append("Supplied round order does not match stated effective dates; rounds are ordered as supplied.")
    changes = []
    for prev, cur in zip(built, built[1:]):
        prev_f = [f for f in prev["analysis"]["findings"] if f["status"] != "missing" and f["governing_document"]["operative_role"]]
        cur_f = [f for f in cur["analysis"]["findings"] if f["status"] != "missing" and f["governing_document"]["operative_role"]]
        investors = sorted(set(prev["packet"].investors) | set(cur["packet"].investors))
        instruments = []
        for c in cur["clauses"]:
            for kind, rx in (("supersession", SUPERSEDE), ("termination", TERMINATE), ("waiver", WAIVE), ("preservation", PRESERVE)):
                for m in rx.finditer(c.text):
                    roles, side, sections = _doc_targets(m["what"], investors)
                    if roles or side:
                        instruments.append({"kind": kind, "roles": roles, "side_investors": side, "sections": sections,
                                            "text": c.body.strip(), "evidence": c.whole()})
        # The packet index may record that a document supersedes a specific earlier one (a restated charter replaces the
        # prior charter without saying so). That targets the named document only, and is labelled as packet metadata.
        for new_id, old_ids in cur["supersedes"].items():
            title = next((c for c in cur["clauses"] if c.doc["id"] == new_id), None)
            if old_ids and title is not None:
                instruments.append({"kind": "supersession", "roles": set(), "side_investors": set(), "sections": set(),
                                    "document_ids": set(old_ids), "source": "packet_index", "by": new_id,
                                    "text": f"Packet index: {new_id} supersedes {', '.join(old_ids)}.", "evidence": title.whole()})
        cur_by_key = {}
        for f in cur_f:
            cur_by_key.setdefault(_key(f), []).append(f)
        matched = set()
        for f in prev_f:
            k = _key(f)
            role = f["governing_document"]["role"]
            parties = {b["party"] for b in f["beneficiaries"] if b["kind"] == "named_investor"}
            label = f["governing_document"]["label"]

            def targets(i):
                if i.get("document_ids") is not None:
                    return f["governing_document"]["document_id"] in i["document_ids"]
                if role == "side":
                    hit = bool(i["side_investors"] & parties) or ("side" in i["roles"] and not i["side_investors"])
                else:
                    hit = role in i["roles"]
                if hit and i["sections"]:
                    hit = any(label == s or label.startswith(s + ".") for s in i["sections"])
                return hit
            hits = [i for i in instruments if targets(i)]
            base = {"right_key": list(k), "category": f["category"], "subtype": f["subtype"],
                    "beneficiaries": sorted({b["party"] for b in f["beneficiaries"] if b["kind"] not in ("company", "approval_holders")}),
                    "from_round": prev["round_id"], "to_round": cur["round_id"], "from_finding": f["id"]}
            nxt = [x for x in cur_by_key.get(k, []) if x["id"] not in matched]
            if not nxt:
                # The same class right restated with a wider or narrower set of classes (e.g. a liquidation preference that
                # now also covers a new series): same category and subtype, same agreement type, overlapping classes.
                mine = {b["party"] for b in f["beneficiaries"] if b["kind"] in ("security_class", "defined_class")}
                if not parties:
                    same = [x for x in cur_f if x["id"] not in matched and x["category"] == f["category"] and x["subtype"] == f["subtype"]
                            and x["governing_document"]["role"] == role and role != "side"
                            and not any(b["kind"] == "named_investor" for b in x["beneficiaries"])]
                    overlap = [x for x in same if mine & {b["party"] for b in x["beneficiaries"] if b["kind"] in ("security_class", "defined_class")}]
                    # With no stated classes on one side, only an unambiguous single counterpart is matched.
                    nxt = overlap if mine and overlap else same if len(same) == 1 else []
            explicit = {i["kind"] for i in hits}
            if "termination" in explicit or "waiver" in explicit:
                kind = "terminated" if "termination" in explicit else "waived"
                inst = [i for i in hits if i["kind"] in ("termination", "waiver")]
                changes.append({**base, "to_finding": nxt[0]["id"] if nxt else None, "classification": kind,
                                "basis": f"Express {inst[0]['kind']} language in {cur['label']}.",
                                "basis_kind": "waiver" if kind == "waived" else "amendment",
                                "evidence": [f["operative_rule"]["evidence"], *[i["evidence"] for i in inst]], "uncertainty": []})
                if nxt:
                    matched.add(nxt[0]["id"])
                continue
            if nxt:
                g = nxt[0]
                matched.add(g["id"])
                same = _terms(f) == _terms(g)
                unc = [] if g["status"] == "supported" and f["status"] == "supported" else [
                    f"Source finding status: {f['id']} {f['status']}, {g['id']} {g['status']}."]
                changes.append({**base, "to_finding": g["id"], "classification": "continued" if same else "modified", "basis_kind": "operative_provision",
                                "basis": ("Same provision terms in both rounds." if same else "Provision present in both rounds with different stated terms."),
                                "changed_terms": [] if same else sorted(x for x in ("fields", "thresholds", "conditions", "exceptions")
                                                                         if _terms(f)[x] != _terms(g)[x]),
                                "evidence": [f["operative_rule"]["evidence"], g["operative_rule"]["evidence"]], "uncertainty": unc})
                continue
            if "supersession" in explicit:
                inst = [i for i in hits if i["kind"] == "supersession"]
                indexed = all(i.get("source") == "packet_index" for i in inst)
                changes.append({**base, "to_finding": None, "classification": "terminated", "basis_kind": "superseding_agreement",
                                "basis": (f"The packet index records that {inst[0]['by']} supersedes {f['governing_document']['document_id']}, "
                                          "and the superseding document contains no corresponding provision." if indexed else
                                          f"The {cur['label']} agreement expressly supersedes the prior {role} agreement and contains no corresponding provision."),
                                "evidence": [f["operative_rule"]["evidence"], *[i["evidence"] for i in inst]],
                                "uncertainty": ["Confirm that no other surviving instrument preserves this right."]
                                + (["Supersession is taken from the packet index, not from express language in the agreement text."] if indexed else [])})
                continue
            if "preservation" in explicit:
                inst = [i for i in hits if i["kind"] == "preservation"]
                changes.append({**base, "to_finding": None, "classification": "continued", "basis_kind": "operative_provision",
                                "basis": f"Express preservation language in {cur['label']}; the provision remains in the earlier instrument.",
                                "evidence": [f["operative_rule"]["evidence"], *[i["evidence"] for i in inst]], "uncertainty": []})
                continue
            changes.append({**base, "to_finding": None, "classification": "indeterminate", "basis_kind": "absence_only",
                            "basis": f"Not found in the {cur['label']} documents, and no termination, waiver, supersession or preservation language "
                                     "addresses it. Omission is not termination.",
                            "evidence": [f["operative_rule"]["evidence"]],
                            "uncertainty": ["Whether the earlier provision still operates cannot be determined from the supplied documents."]})
        prev_roles = {d["role"] for d in prev["analysis"]["documents_considered"] if d["read"]}
        for g in cur_f:
            if g["id"] not in matched:
                role = g["governing_document"]["role"]
                if role not in prev_roles and role != "side":
                    changes.append({"right_key": list(_key(g)), "category": g["category"], "subtype": g["subtype"],
                                    "beneficiaries": sorted({b["party"] for b in g["beneficiaries"] if b["kind"] not in ("company", "approval_holders")}),
                                    "from_round": prev["round_id"], "to_round": cur["round_id"], "from_finding": None, "to_finding": g["id"],
                                    "classification": "indeterminate", "basis_kind": "absence_only",
                                    "basis": f"Recognised in the {cur['label']} documents, but no earlier {role} document was supplied, so whether it is new cannot be determined.",
                                    "evidence": [g["operative_rule"]["evidence"]], "uncertainty": [f"Earlier-round {role} document not supplied."]})
                    continue
                changes.append({"right_key": list(_key(g)), "category": g["category"], "subtype": g["subtype"],
                                "beneficiaries": sorted({b["party"] for b in g["beneficiaries"] if b["kind"] not in ("company", "approval_holders")}),
                                "from_round": prev["round_id"], "to_round": cur["round_id"], "from_finding": None, "to_finding": g["id"],
                                "classification": "added", "basis_kind": "operative_provision", "basis": f"First recognised in the {cur['label']} documents.",
                                "evidence": [g["operative_rule"]["evidence"]],
                                "uncertainty": [] if g["status"] == "supported" else [f"Source finding is {g['status']}."]})
    return {"schema": HISTORY_SCHEMA,
            "rounds": [{"round_id": b["round_id"], "label": b["label"], "effective_date": b["effective_date"],
                        "effective_date_state": b["effective_date_state"], "snapshot_fingerprint": b["analysis"]["packet_fingerprint"],
                        "counts": b["analysis"]["counts"]} for b in built],
            "ordering_uncertainty": order_note, "changes": changes,
            "counts": {c: sum(1 for x in changes if x["classification"] == c) for c in CHANGES},
            "analyses": {b["round_id"]: b["analysis"] for b in built}, "assurance_eligible": False}


def investor_rights_in_round(history, round_id, investor):
    """Rights a named investor holds in one round, from that round's own matrix."""
    a = history["analyses"][round_id]
    rows = [r for r in a["investor_matrix"] if r["investor"] == investor]
    if not rows and investor not in {i["name"] for i in a["investors"]}:
        return {"round_id": round_id, "investor": investor, "state": "investor_not_stated_in_round", "rights": []}
    by_id = {f["id"]: f for f in a["findings"]}
    return {"round_id": round_id, "investor": investor, "state": "stated",
            "rights": [{"finding_id": r["finding_id"], "category": r["category"], "applicability": r["applicability"],
                        "reason": r["reason"], "summary": by_id[r["finding_id"]]["summary"],
                        "evidence": [by_id[r["finding_id"]]["operative_rule"]["evidence"], *r["evidence"]]}
                       for r in rows if r["applicability"] != "does_not_apply"]}


def investor_changes(history, investor):
    """Per-change applicability of one investor before and after."""
    out = []
    for ch in history["changes"]:
        def app(round_id, fid):
            if not fid:
                return None
            a = history["analyses"][round_id]
            return next((r["applicability"] for r in a["investor_matrix"] if r["finding_id"] == fid and r["investor"] == investor), None)
        before, after = app(ch["from_round"], ch["from_finding"]), app(ch["to_round"], ch["to_finding"])
        if before in (None, "does_not_apply") and after in (None, "does_not_apply"):
            continue
        out.append({**ch, "investor": investor, "before": before, "after": after})
    return out
