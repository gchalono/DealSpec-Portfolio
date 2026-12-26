"""Contractual rights analysis: grounding, attribution, interactions and fail-closed behaviour.

Fixtures under tests/fixtures/legal_rights are explicitly labelled TEST FIXTURES,
not the canonical DealSpec financing packet.
"""
from __future__ import annotations

import copy
import http.client
import json
import threading
import unittest
from pathlib import Path

from dealspec.vertical import legal_rights as L
from dealspec.vertical.extraction import ingest_document

FIXTURES = Path(__file__).parent / "fixtures" / "legal_rights"
ROLES = {"charter": "charter", "ira": "ira", "voting": "voting", "rofr": "rofr", "spa": "spa",
         "side_northstar": "side", "side_harbor": "side", "ic_memo": "ic"}
NORTHSTAR, HARBOR, CEDAR = "Northstar Ventures Fund I LP", "Harbor Seed Partners LP", "Cedar Angel Fund LLC"


def texts(**changes):
    out = {k: (FIXTURES / f"{k}.txt").read_text(encoding="utf-8") for k in ROLES}
    for k, v in changes.items():
        if v is None:
            out.pop(k)
        elif callable(v):
            out[k] = v(out[k])
        else:
            out[k] = v
    return out


def docs(roles=None, **changes):
    roles = {**ROLES, **(roles or {})}
    return [ingest_document(k.replace("_", "-"), {"role": roles[k], "format": "text", "content": t})
            for k, t in texts(**changes).items()]


def analyze(reviews=None, roles=None, **changes):
    return L.analyze_documents(docs(roles, **changes), reviews=reviews)


def finding(out, fid):
    hits = [f for f in out["findings"] if f["id"] == fid]
    if len(hits) != 1:
        raise AssertionError(f"{fid} not found exactly once in {[f['id'] for f in out['findings']]}")
    return hits[0]


def cell(out, investor, fid):
    hits = [r for r in out["investor_matrix"] if r["investor"] == investor and r["finding_id"] == fid]
    assert len(hits) == 1, (investor, fid, hits)
    return hits[0]


def drop_line(prefix):
    return lambda t: "\n".join(x for x in t.splitlines() if not x.startswith(prefix)) + "\n"


def iter_evidence(node):
    if isinstance(node, dict):
        if {"document_id", "section_id", "start", "end", "quote", "raw_sha256"} <= set(node):
            yield node
        for v in node.values():
            yield from iter_evidence(v)
    elif isinstance(node, list):
        for v in node:
            yield from iter_evidence(v)


class BaseCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = docs()
        cls.out = L.analyze_documents(cls.docs)


class ContractShapeTests(BaseCase):
    REQUIRED = {"id", "fingerprint", "category", "category_label", "subtype", "level", "beneficiaries",
                "bound_parties", "operative_rule", "summary", "summary_source", "conditions", "thresholds",
                "exceptions", "fields", "governing_document", "source_spans", "modified_by", "conflicts_with",
                "interactions", "status", "review", "uncertainty", "missing_fields", "threshold_conditioned",
                "assurance_eligible"}

    def test_top_level_contract(self):
        out = self.out
        self.assertEqual(out["schema"], "dealspec-legal-rights-0.1")
        self.assertEqual(out["status"], "analysis_review_only")
        self.assertIs(out["assurance_eligible"], False)
        self.assertEqual(out["categories"], list(L.CATEGORIES))
        self.assertEqual({c["category"] for c in out["coverage"]}, set(L.CATEGORIES))
        json.dumps(out)  # serialisable

    def test_every_finding_has_the_documented_fields_and_enums(self):
        ids = [f["id"] for f in self.out["findings"]]
        self.assertEqual(len(ids), len(set(ids)))
        for f in self.out["findings"]:
            with self.subTest(f["id"]):
                self.assertTrue(self.REQUIRED <= set(f), self.REQUIRED - set(f))
                self.assertIn(f["category"], L.CATEGORIES)
                self.assertIn(f["status"], L.STATUSES)
                self.assertIn(f["review"]["state"], L.REVIEW_STATES)
                self.assertIs(f["assurance_eligible"], False)
                self.assertNotEqual(f["status"], "verified")
                if f["status"] != "missing":
                    self.assertIn(f["level"], L.LEVELS)
                    self.assertTrue(f["source_spans"])
                    self.assertEqual(f["summary_source"], "dealspec_template_not_source_text")
        for r in self.out["investor_matrix"]:
            self.assertIn(r["applicability"], L.APPLICABILITY)
        for i in self.out["interactions"]:
            self.assertIn(i["kind"], L.INTERACTION_KINDS)

    def test_all_categories_found_in_complete_fixture(self):
        self.assertTrue(all(c["state"] == "found" for c in self.out["coverage"]), self.out["coverage"])

    def test_deterministic(self):
        again = L.analyze_documents(docs())
        self.assertEqual(json.dumps(self.out, sort_keys=True), json.dumps(again, sort_keys=True))


class EvidenceGroundingTests(BaseCase):
    def test_every_span_is_an_exact_slice_of_its_document(self):
        by_id = {d["id"]: d for d in self.docs}
        spans = list(iter_evidence(self.out))
        self.assertGreater(len(spans), 150)
        for ev in spans:
            d = by_id[ev["document_id"]]
            self.assertEqual(d["text"][ev["start"]:ev["end"]], ev["quote"])
            self.assertEqual(d["raw_sha256"], ev["raw_sha256"])
            self.assertIn(ev["section_id"], {s["id"] for s in d["sections"]})
            self.assertTrue(ev["quote"].strip())

    def test_operative_rule_is_verbatim_source_text(self):
        for f in self.out["findings"]:
            if f["status"] == "missing":
                self.assertIsNone(f["operative_rule"])
                continue
            self.assertEqual(f["operative_rule"]["text"], f["operative_rule"]["evidence"]["quote"])

    def test_unavailable_projection_is_never_read(self):
        ds = docs()
        bad = ingest_document("voting-scan", {"role": "voting", "format": "pdf", "content_base64": "JVBERi0xLjQK"})
        self.assertEqual(bad["projection_state"], "unavailable")
        ds = [d for d in ds if d["id"] != "voting"] + [bad]
        out = L.analyze_documents(ds)
        row = [r for r in out["documents_considered"] if r["document_id"] == "voting-scan"][0]
        self.assertFalse(row["read"])
        self.assertEqual(finding(out, "missing:drag_along")["status"], "missing")

    def test_section_not_matching_projection_is_never_cited(self):
        ds = docs()
        tampered = copy.deepcopy(ds)
        v = [d for d in tampered if d["id"] == "voting"][0]
        v["sections"][0]["text"] = v["sections"][0]["text"].replace("60%", "10%")
        out = L.analyze_documents(tampered)
        self.assertFalse([f for f in out["findings"] if f["governing_document"] and f["governing_document"]["document_id"] == "voting"])


class LiquidationTests(BaseCase):
    def test_series_b_preference_multiple_and_seniority(self):
        f = finding(self.out, "charter:4.1:preference")
        self.assertEqual(f["fields"]["preference_multiple"]["value"], "1.5")
        self.assertEqual(f["fields"]["senior_to"]["value"], ["Series A Preferred", "Common"])
        self.assertEqual(f["level"], "class_right")
        a = finding(self.out, "charter:4.2:preference")
        self.assertEqual(a["fields"]["preference_multiple"]["value"], "1")
        self.assertEqual(a["fields"]["junior_to"]["value"], ["Series B Preferred"])

    def test_participation_cap_and_non_participating_class(self):
        f = finding(self.out, "charter:4.3:participation")
        self.assertEqual(f["fields"]["participation"]["value"], "capped_participating")
        self.assertEqual(f["fields"]["participation_cap_multiple"]["value"], "3")
        self.assertEqual(f["fields"]["non_participating_classes"]["value"], ["Series A Preferred"])

    def test_conversion_and_deemed_conversion(self):
        self.assertEqual(finding(self.out, "charter:5.1:conversion")["fields"]["conversion"]["value"], "holder_optional")
        self.assertEqual(finding(self.out, "charter:4.4:deemed_conversion")["fields"]["deemed_conversion"]["value"],
                         "greater_of_preference_or_as_converted")

    def test_series_a_preference_attributed_only_to_series_a_holder(self):
        self.assertEqual(cell(self.out, HARBOR, "charter:4.2:preference")["applicability"], "applies")
        self.assertEqual(cell(self.out, NORTHSTAR, "charter:4.2:preference")["applicability"], "does_not_apply")

    def test_missing_multiple_is_ambiguous_not_invented(self):
        out = analyze(charter=lambda t: t.replace("an amount per share equal to 1.5 times the Series B Original Issue Price",
                                                  "an amount per share determined by the Board"))
        f = finding(out, "charter:4.1:preference")
        self.assertEqual(f["status"], "ambiguous")
        self.assertNotIn("preference_multiple", f["fields"])
        self.assertIn("preference multiple", f["missing_fields"])


class AntiDilutionTests(BaseCase):
    def test_formula_and_exempted_securities_bound_as_exceptions(self):
        f = finding(self.out, "charter:5.4:price_adjustment")
        self.assertEqual(f["fields"]["formula"]["value"], "broad_based_weighted_average")
        exempt = [e for e in f["exceptions"] if e.get("via") == "charter:5.5"]
        self.assertEqual(len(exempt), 1)
        self.assertEqual([i["key"] for i in exempt[0]["items"]], ["a", "b", "c", "d"])
        self.assertIn("charter:5.5", [q["via"] for q in f["qualifying_provisions"]])


class InformationAndProRataTests(BaseCase):
    def test_information_deliverables_and_threshold_conditioning(self):
        f = finding(self.out, "ira:3.1:information_rights")
        self.assertEqual(f["level"], "threshold_conditioned")
        self.assertEqual([(d["item"], d["days"], d["period"]) for d in f["fields"]["deliverables"]["value"]],
                         [("annual audited financial statements", 120, "fiscal year"),
                          ("quarterly unaudited financial statements", 45, "fiscal quarter")])
        self.assertEqual(f["bound_parties"][0]["party"], "Company")

    def test_major_investor_eligibility_is_computed_from_stated_holdings(self):
        fid = "ira:3.1:information_rights"
        self.assertEqual(cell(self.out, NORTHSTAR, fid)["applicability"], "applies")
        self.assertEqual(cell(self.out, HARBOR, fid)["applicability"], "applies")  # 400k B + 1.5M A preferred
        cedar = cell(self.out, CEDAR, fid)
        self.assertNotEqual(cedar["applicability"], "applies")
        self.assertIn("below the Major Investor threshold", cedar["reason"])

    def test_major_investor_unknown_without_holdings(self):
        out = analyze(spa=None)
        self.assertEqual(cell(out, NORTHSTAR, "ira:3.1:information_rights")["applicability"], "conditional_unknown")

    def test_undefined_major_investor_fails_closed(self):
        out = analyze(ira=drop_line("[1.1]"))
        f = finding(out, "ira:3.1:information_rights")
        self.assertTrue(any("Major Investor is not defined" in u for u in f["uncertainty"]))
        self.assertEqual(cell(out, NORTHSTAR, "ira:3.1:information_rights")["applicability"], "conditional_unknown")

    def test_unmeasurable_threshold_measure_fails_closed(self):
        out = analyze(ira=lambda t: t.replace("1,000,000 shares of Preferred Stock", "1,000,000 shares of Registrable Securities"))
        self.assertEqual(cell(out, NORTHSTAR, "ira:4.1:participation_right")["applicability"], "conditional_unknown")

    def test_pro_rata_exclusions_are_bound_and_resolved_across_documents(self):
        f = finding(self.out, "ira:4.1:participation_right")
        self.assertIn("ira:4.4", [e.get("via") for e in f["exceptions"]])
        kinds = {(i["from_finding"], i["to_finding"]) for i in self.out["interactions"] if i["kind"] == "cross_reference"}
        self.assertIn(("ira:4.4:participation_exclusions", "charter:5.5:exempted_securities"), kinds)

    def test_cross_document_definition_missing_is_ambiguous(self):
        out = analyze(charter=None)
        f = finding(out, "ira:4.4:participation_exclusions")
        self.assertEqual(f["status"], "ambiguous")
        self.assertTrue(any("cannot be resolved" in u for u in f["uncertainty"]))


class SideLetterTests(BaseCase):
    def test_side_letter_override_is_intentional_not_conflict(self):
        ix = [i for i in self.out["interactions"] if i["from_finding"] == "side-northstar:SL-2:side_letter_right"]
        self.assertEqual([(i["kind"], i["to_finding"], i["intentional"]) for i in ix],
                         [("side_letter_override", "ira:3.1:information_rights", True)])
        ira = finding(self.out, "ira:3.1:information_rights")
        self.assertEqual(ira["status"], "supported")
        self.assertEqual(ira["modified_by"][0]["finding_id"], "side-northstar:SL-2:side_letter_right")
        self.assertIn(NORTHSTAR, ira["modified_by"][0]["scope"])
        self.assertFalse(ira["conflicts_with"])
        sl = finding(self.out, "side-northstar:SL-2:side_letter_right")
        self.assertEqual(sl["fields"]["timing"]["value"], {"days": 30, "period": "month"})

    def test_amendment_solely_as_to_named_investor(self):
        ix = [i for i in self.out["interactions"] if i["kind"] == "amendment"]
        self.assertEqual([(i["from_finding"], i["to_finding"]) for i in ix],
                         [("side-northstar:SL-4:side_letter_right", "ira:4.1:participation_right")])
        self.assertEqual(finding(self.out, "side-northstar:SL-4:side_letter_right")["fields"]["allocation"]["value"],
                         "150% of pro rata share")

    def test_side_letter_without_reference_is_supplement_needing_review(self):
        out = analyze(side_northstar=lambda t: t.replace("Notwithstanding Section 3.1 of the Investors' Rights Agreement, the",
                                                         "The"))
        ix = [i for i in out["interactions"] if i["from_finding"] == "side-northstar:SL-2:side_letter_right"]
        self.assertEqual([(i["kind"], i["to_finding"], i["intentional"], i["status"]) for i in ix],
                         [("supplement", "ira:3.1:information_rights", None, "ambiguous")])
        self.assertFalse([i for i in out["interactions"] if i["kind"] == "conflict" and "side-northstar" in i["from_finding"]])

    def test_override_of_missing_agreement_fails_closed(self):
        out = analyze(ira=None)
        sl = finding(out, "side-northstar:SL-2:side_letter_right")
        self.assertEqual(sl["status"], "ambiguous")
        self.assertTrue(any("not located" in u for u in sl["uncertainty"]))

    def test_mfn_produces_review_candidates_never_automatic_grants(self):
        mfn = finding(self.out, "side-northstar:SL-3:mfn")
        self.assertEqual(mfn["fields"]["mfn_scope"]["value"], "Series B investor")
        self.assertTrue(any("strategic commercial agreement" in e["text"] for e in mfn["exceptions"]))
        cands = [i for i in self.out["interactions"] if i["kind"] == "mfn_election_candidate"]
        self.assertEqual([(i["to_finding"], i["status"]) for i in cands],
                         [("side-harbor:SL-2:side_letter_right", "ambiguous")])
        # The observer right is Harbor's; MFN does not make it Northstar's.
        self.assertEqual(cell(self.out, NORTHSTAR, "side-harbor:SL-2:side_letter_right")["applicability"], "does_not_apply")

    def test_mfn_scope_excludes_counterparty_without_scoped_class(self):
        out = analyze(spa=drop_line("[S-2]"))
        self.assertFalse([i for i in out["interactions"] if i["kind"] == "mfn_election_candidate"])

    def test_mfn_scope_unknown_without_holdings(self):
        out = analyze(spa=None)
        cands = [i for i in out["interactions"] if i["kind"] == "mfn_election_candidate"]
        self.assertEqual(len(cands), 1)
        self.assertIn("is not established", cands[0]["explanation"])


class InvestorAttributionTests(BaseCase):
    def test_named_side_letter_right_never_attributed_to_other_holders(self):
        fid = "side-northstar:SL-2:side_letter_right"
        self.assertEqual(cell(self.out, NORTHSTAR, fid)["applicability"], "applies")
        for other in (HARBOR, CEDAR):
            c = cell(self.out, other, fid)
            self.assertEqual(c["applicability"], "does_not_apply")
            self.assertIn("only to " + NORTHSTAR, c["reason"])

    def test_preferred_holders_do_not_share_identical_rights(self):
        rows = {}
        for r in self.out["investor_matrix"]:
            rows.setdefault(r["investor"], {})[r["finding_id"]] = r["applicability"]
        self.assertNotEqual(rows[NORTHSTAR], rows[HARBOR])
        self.assertNotEqual(rows[HARBOR], rows[CEDAR])

    def test_board_designation_conditioned_on_named_holder_threshold(self):
        fid = "voting:1.1:board_designation"
        f = finding(self.out, fid)
        self.assertEqual(f["level"], "investor_specific")
        self.assertTrue(f["threshold_conditioned"])
        self.assertEqual(cell(self.out, NORTHSTAR, fid)["applicability"], "applies")
        self.assertEqual(cell(self.out, HARBOR, fid)["applicability"], "applies")
        self.assertEqual(cell(self.out, CEDAR, fid)["applicability"], "does_not_apply")
        low = analyze(spa=lambda t: t.replace("[S-1] Northstar Ventures Fund I LP holds 2,000,000", "[S-1] Northstar Ventures Fund I LP holds 900,000"))
        self.assertEqual(cell(low, NORTHSTAR, fid)["applicability"], "does_not_apply")
        unknown = analyze(spa=None)
        self.assertEqual(cell(unknown, NORTHSTAR, fid)["applicability"], "conditional_unknown")

    def test_holdings_in_non_operative_documents_are_ignored(self):
        out = analyze(spa=None, ic_memo=lambda t: t + "[IC-2] Cedar Angel Fund LLC holds 5,000,000 Series B Preferred shares.\n")
        self.assertEqual([i for i in out["investors"] if i["name"] == CEDAR], [])

    def test_non_operative_source_confers_nothing(self):
        for inv in (NORTHSTAR, HARBOR, CEDAR):
            self.assertEqual(cell(self.out, inv, "ic-memo:IC-1:preference")["applicability"], "conditional_unknown")


class ProtectiveProvisionTests(BaseCase):
    def test_defined_requisite_holders_resolved_with_definition_evidence(self):
        f = finding(self.out, "charter:7.1:consent_right")
        th = f["thresholds"]
        self.assertEqual(len(th), 1)
        self.assertEqual((th[0]["approving_body"], th[0]["security_class"], th[0]["value"]), ("Requisite Holders", "Preferred", "majority"))
        self.assertIn('"Requisite Holders" means', th[0]["definition_evidence"]["quote"])
        self.assertEqual([a["key"] for a in f["fields"]["restricted_actions"]["value"]], ["a", "b", "c", "d", "e"])
        self.assertEqual(f["conditions"][0]["min_shares"], 500000)

    def test_series_vote_separate_class(self):
        th = finding(self.out, "charter:7.2:consent_right")["thresholds"]
        self.assertEqual([(t["security_class"], t["value"], t["basis"]) for t in th],
                         [("Series B Preferred", "60%", "voting as a separate class")])

    def test_undefined_requisite_holders_fails_closed(self):
        out = analyze(charter=drop_line("[7.3]"))
        f = finding(out, "charter:7.1:consent_right")
        self.assertEqual(f["status"], "ambiguous")
        self.assertIsNone(f["thresholds"][0]["value"])
        self.assertTrue(any("Requisite Holders is not defined" in m for m in f["missing_fields"]))


class DragAlongTests(BaseCase):
    FID = "voting:3.1:drag_along"

    def test_multi_party_approval_is_not_collapsed(self):
        d = finding(self.out, self.FID)["fields"]["drag_along"]
        self.assertEqual(d["approval_combination"], "all_required")
        self.assertEqual([(a["item"], a["approving_body"], a["value"]) for a in d["triggering_approvals"]],
                         [("a", "Board", None), ("b", "holders of Preferred Stock", "majority"),
                          ("c", "holders of Series B Preferred Stock", "60%")])
        self.assertEqual(d["triggering_approvals"][1]["basis"], "voting together as a single class on an as-converted basis")
        self.assertIn("not stated", d["triggering_approvals"][0]["basis"])
        self.assertEqual(d["triggering_party_label"]["value"], "Selling Investors")

    def test_covered_transactions_bound_parties_and_obligations(self):
        d = finding(self.out, self.FID)["fields"]["drag_along"]
        cov = d["covered_transactions"][0]
        self.assertEqual(cov["term"], "Sale of the Company")
        self.assertEqual([i["key"] for i in cov["definition"]["items"]], ["a", "b"])
        self.assertEqual([b["party"] for b in d["bound_stockholders"]], ["Stockholder"])
        self.assertEqual([o["kind"] for o in d["obligations"]], ["vote_in_favor", "execute_documents", "waive_appraisal"])
        for inv in (NORTHSTAR, HARBOR, CEDAR):
            c = cell(self.out, inv, self.FID)
            self.assertEqual((c["role"], c["applicability"]), ("bound", "applies"))

    def test_conditions_limitations_and_exceptions_bound_with_spans(self):
        d = finding(self.out, self.FID)["fields"]["drag_along"]
        self.assertEqual(len(d["limitations"]), 1)
        self.assertEqual(d["limitations"][0]["via"], "voting:3.3")
        self.assertEqual([i["key"] for i in d["limitations"][0]["items"]], ["a", "b", "c"])
        self.assertEqual(len(d["exceptions"]), 1)
        self.assertEqual(d["exceptions"][0]["via"], "voting:3.4")
        self.assertEqual([(t["security_class"], t["value"]) for t in d["exception_overrides"]], [("Series B Preferred", "60%")])

    def test_alternative_approvals_are_any_sufficient(self):
        out = analyze(voting=lambda t: t.replace("as-converted basis, and (c)", "as-converted basis, or (c)"))
        self.assertEqual(finding(out, self.FID)["fields"]["drag_along"]["approval_combination"], "any_sufficient")

    def test_undefined_covered_transaction_is_ambiguous(self):
        out = analyze(voting=drop_line("[3.2]"))
        f = finding(out, self.FID)
        self.assertEqual(f["status"], "ambiguous")
        self.assertTrue(any("Sale of the Company is not defined" in m for m in f["missing_fields"]))

    def test_unrecognised_trigger_fails_closed(self):
        out = analyze(voting=lambda t: t.replace("If (a) the Board, (b) the holders", "Where the parties so elect and the holders").replace(
            "(together, the \"Selling Investors\") approve a Sale", "(together, the \"Selling Investors\") consider a Sale"))
        f = finding(out, self.FID)
        self.assertEqual(f["status"], "ambiguous")
        self.assertEqual(f["fields"]["drag_along"]["triggering_approvals"], [])

    def test_conflicting_drag_threshold_across_documents(self):
        extra = ("TEST FIXTURE ONLY. Fictional joinder.\n[J-1] Drag-Along. If (a) the Board and (b) the holders of at least 75% of the "
                 "outstanding Series B Preferred Stock approve a Sale of the Company, then each Stockholder shall vote all of its shares "
                 "in favor of the Sale of the Company.\n")
        ds = docs() + [ingest_document("joinder", {"role": "voting", "format": "text", "content": extra})]
        out = L.analyze_documents(ds)
        a, b = finding(out, self.FID), finding(out, "joinder:J-1:drag_along")
        self.assertEqual((a["status"], b["status"]), ("conflicting", "conflicting"))
        ix = [i for i in out["interactions"] if i["kind"] == "conflict"
              and {i["from_finding"], i["to_finding"]} == {a["id"], b["id"]}]
        self.assertEqual(len(ix), 1)
        self.assertFalse(ix[0]["intentional"])

    def test_express_amendment_is_not_a_conflict(self):
        extra = ("TEST FIXTURE ONLY. Fictional amendment.\n[A-1] Section 3.1 of the Voting Agreement is hereby amended so that if (a) the Board "
                 "and (b) the holders of at least 75% of the outstanding Series B Preferred Stock approve a Sale of the Company, then each "
                 "Stockholder shall vote all of its shares in favor of the Sale of the Company.\n")
        ds = docs() + [ingest_document("amendment", {"role": "consent", "format": "text", "content": extra})]
        out = L.analyze_documents(ds)
        a = finding(out, self.FID)
        self.assertEqual(a["status"], "supported")
        self.assertFalse(a["conflicts_with"])
        self.assertTrue([m for m in a["modified_by"] if m["relation"] == "amendment"])


class ConflictTests(BaseCase):
    def test_operative_vs_non_operative_inconsistency_is_flagged_not_resolved(self):
        a, b = finding(self.out, "charter:4.1:preference"), finding(self.out, "ic-memo:IC-1:preference")
        self.assertEqual((a["status"], b["status"]), ("conflicting", "conflicting"))
        ix = [i for i in self.out["interactions"] if i["kind"] == "conflict"][0]
        self.assertIn("preference_multiple: 1.5", ix["explanation"])
        self.assertIn("not an operative agreement", ix["explanation"])
        self.assertIn("does not decide which document governs", ix["explanation"])

    def test_no_conflict_without_the_inconsistent_document(self):
        out = analyze(ic_memo=None)
        self.assertFalse([i for i in out["interactions"] if i["kind"] == "conflict"])
        self.assertEqual(finding(out, "charter:4.1:preference")["status"], "supported")


class MissingEvidenceTests(unittest.TestCase):
    def test_missing_agreements_are_reported_not_inferred(self):
        out = analyze(voting=None, rofr=None)
        for cat in ("drag_along", "transfer_rofr_cosale"):
            f = finding(out, f"missing:{cat}")
            self.assertEqual(f["status"], "missing")
            self.assertIn("not evidence that the right does not exist", f["uncertainty"][0])
            cov = [c for c in out["coverage"] if c["category"] == cat][0]
            self.assertEqual(cov["state"], "expected_document_not_supplied")
        self.assertFalse([r for r in out["investor_matrix"] if r["finding_id"].startswith("missing:")])

    def test_draft_document_is_ambiguous(self):
        out = analyze(voting=lambda t: t.replace("TEST FIXTURE ONLY.", "TEST FIXTURE ONLY. Draft for discussion."))
        f = finding(out, "voting:3.1:drag_along")
        self.assertEqual(f["status"], "ambiguous")
        self.assertTrue(any("draft" in u for u in f["uncertainty"]))

    def test_titles_and_headings_are_never_rights(self):
        out = analyze()
        self.assertFalse([f for f in out["findings"] if f["governing_document"] and ".L" in f["governing_document"]["label"]])

    def test_empty_packet(self):
        out = L.analyze_documents([])
        self.assertEqual(out["counts"]["missing"], len(L.CATEGORIES))
        self.assertEqual(out["investor_matrix"], [])


class ReviewStateTests(unittest.TestCase):
    def setUp(self):
        self.base = analyze()
        self.fid = "voting:3.1:drag_along"
        self.fp = finding(self.base, self.fid)["fingerprint"]

    def review(self, **kw):
        return {self.fid: {"fingerprint": self.fp, "reviewer": "Test Reviewer", "reviewed_at": "2026-12-26T00:00:00Z",
                           "decision": "confirmed", "rationale": "Checked against Section 3.1-3.4.", **kw}}

    def test_matching_review_is_human_reviewed_without_assurance(self):
        out = analyze(reviews=self.review())
        f = finding(out, self.fid)
        self.assertEqual(f["review"]["state"], "human_reviewed")
        self.assertIs(f["review"]["reviewer_authenticated"], False)
        self.assertIs(f["assurance_eligible"], False)
        self.assertEqual(f["status"], "supported")
        self.assertEqual(out["counts"]["human_reviewed"], 1)

    def test_review_cannot_promote_an_ambiguous_finding(self):
        out0 = analyze(voting=drop_line("[3.2]"))
        fp = finding(out0, self.fid)["fingerprint"]
        out = analyze(reviews={self.fid: {**self.review()[self.fid], "fingerprint": fp}}, voting=drop_line("[3.2]"))
        f = finding(out, self.fid)
        self.assertEqual((f["review"]["state"], f["status"]), ("human_reviewed", "ambiguous"))

    def test_source_revision_makes_review_stale(self):
        out = analyze(reviews=self.review(), voting=lambda t: t.replace("at least 60% of the outstanding Series B Preferred Stock (together",
                                                                         "at least 66% of the outstanding Series B Preferred Stock (together"))
        self.assertEqual(finding(out, self.fid)["review"]["state"], "review_stale")

    def test_change_to_qualifying_provision_makes_review_stale(self):
        out = analyze(reviews=self.review(), voting=lambda t: t.replace("limited to title and authority", "limited to title"))
        self.assertEqual(finding(out, self.fid)["review"]["state"], "review_stale")

    def test_incomplete_review_record_is_rejected(self):
        out = analyze(reviews=self.review(rationale=" "))
        f = finding(out, self.fid)
        self.assertEqual(f["review"]["state"], "unreviewed")
        self.assertIn("rejected_review_record", f["review"])
        out = analyze(reviews=self.review(decision="verified"))
        self.assertEqual(finding(out, self.fid)["review"]["state"], "unreviewed")


class PacketLayoutTests(unittest.TestCase):
    """Headings projected as separate lines (HTML packets) still resolve labels."""

    HTML_IRA = ("<html><body><h1>TEST FIXTURE ONLY. Fictional Investors' Rights Agreement</h1>"
                "<h2>1.1 Definitions</h2><p>\"Major Investor\" means any Investor that holds at least 1,000,000 shares of Preferred Stock.</p>"
                "<h2>3.1 Delivery of Financial Statements</h2>"
                "<p>The Company shall deliver to each Major Investor quarterly unaudited financial statements within 45 days after the end of each fiscal quarter.</p>"
                "</body></html>")
    HTML_SIDE = ("<html><body><p>[SL-1] This side letter is entered into between Example Co and Northstar Ventures Fund I LP in connection with the Series B financing.</p>"
                 "<p>[SL-2] Notwithstanding Section 3.1 of the Investors' Rights Agreement, the Company shall deliver to Northstar Ventures Fund I LP "
                 "monthly management accounts within 30 days after the end of each month.</p></body></html>")

    def test_html_heading_labels_carry_to_body_and_references_resolve(self):
        ds = [ingest_document("ira", {"role": "ira", "format": "html", "content": self.HTML_IRA}),
              ingest_document("side-northstar", {"role": "side", "format": "html", "content": self.HTML_SIDE})]
        self.assertTrue(all(d["projection_state"] == "available" for d in ds), [d["warnings"] for d in ds])
        out = L.analyze_documents(ds)
        f = finding(out, "ira:3.1:information_rights")
        self.assertEqual(f["status"], "supported")
        self.assertTrue(f["operative_rule"]["text"].startswith("The Company shall deliver"))
        self.assertEqual([(i["kind"], i["to_finding"]) for i in out["interactions"] if i["kind"] == "side_letter_override"],
                         [("side_letter_override", "ira:3.1:information_rights")])
        for ev in iter_evidence(out):
            d = [x for x in ds if x["id"] == ev["document_id"]][0]
            self.assertEqual(d["text"][ev["start"]:ev["end"]], ev["quote"])


class DesignedDiscrepancyTests(unittest.TestCase):
    """Discrepancy types announced for the canonical packet (ledger #9): detection, not resolution."""

    def test_side_letter_citing_the_wrong_section_is_a_reference_mismatch(self):
        out = analyze(side_northstar=lambda t: t.replace("Notwithstanding Section 3.1 of", "Notwithstanding Section 2.1 of"))
        ix = [i for i in out["interactions"] if i["from_finding"] == "side-northstar:SL-2:side_letter_right"]
        self.assertEqual([(i["kind"], i["to_finding"], i["intentional"]) for i in ix],
                         [("reference_mismatch", "ira:2.1:demand_registration", False)])
        self.assertFalse(finding(out, "ira:3.1:information_rights")["modified_by"])
        self.assertFalse(finding(out, "ira:2.1:demand_registration")["modified_by"])
        self.assertEqual(finding(out, "side-northstar:SL-2:side_letter_right")["status"], "ambiguous")

    def test_restated_protective_threshold_conflicts_with_charter(self):
        restated = lambda t: t + ("[6.1] Protective Provisions. So long as at least 500,000 shares of Preferred Stock remain outstanding, the Company "
                                  "shall not, without the written consent or affirmative vote of the holders of at least 60% of the outstanding Preferred Stock, "
                                  "(a) liquidate or dissolve the Company or effect any Deemed Liquidation Event, (b) amend the Certificate of Incorporation "
                                  "in a manner adverse to the Preferred Stock, or (c) increase the authorized number of directors.\n")
        out = analyze(ira=restated)
        a, b = finding(out, "charter:7.1:consent_right"), finding(out, "ira:6.1:consent_right")
        self.assertEqual((a["status"], b["status"]), ("conflicting", "conflicting"))
        ix = [i for i in out["interactions"] if i["kind"] == "conflict" and {i["from_finding"], i["to_finding"]} == {a["id"], b["id"]}]
        self.assertEqual(len(ix), 1)
        self.assertIn("0.5", ix[0]["explanation"])
        self.assertIn("0.6", ix[0]["explanation"])
        self.assertEqual(finding(out, "charter:7.2:consent_right")["status"], "supported")

    def test_unrelated_protective_covenant_with_other_threshold_is_not_a_conflict(self):
        other = lambda t: t + ("[6.2] Matters Requiring Investor Approval. The Company shall not, without the written consent of the holders of at least 60% "
                               "of the outstanding Preferred Stock, (a) hire or terminate any executive officer, or (b) adopt the annual budget.\n")
        out = analyze(ira=other)
        self.assertFalse([i for i in out["interactions"] if i["kind"] == "conflict" and "ira:6.2" in (i["from_finding"] + i["to_finding"])])


class PresentationViewTests(BaseCase):
    def setUp(self):
        from dealspec.vertical.legal_rights_view import presentation_view
        self.view = presentation_view(self.out, synthetic=True)

    def test_view_shape_and_every_statement_is_evidenced(self):
        v = self.view
        self.assertEqual((v["schema"], v["status"], v["provenance"]["kind"]), ("dealspec.rights_analysis.v1", "available", "analysis"))
        self.assertIs(v["assurance_eligible"], False)
        for r in v["rights"]:
            self.assertTrue(r["evidence"])
            for c in r["conditions"] + r["company_obligations"] + r["modified_by"]:
                self.assertTrue(c["evidence"], c)
        for fld in v["drag_along"]["fields"].values():
            for st in fld["statements"]:
                self.assertTrue(st["evidence"])
        by_id = {d["id"]: d for d in self.docs}
        for ev in iter_evidence(v):
            self.assertEqual(by_id[ev["document_id"]]["text"][ev["start"]:ev["end"]], ev["quote"])

    def test_view_preserves_attribution_status_and_drag_structure(self):
        v = self.view
        r = [x for x in v["rights"] if x["right_id"] == "side-northstar:SL-2:side_letter_right"][0]
        self.assertEqual(r["holders"]["investor_ids"], ["northstar-ventures-fund-i-lp"])
        self.assertEqual([x["status"] for x in v["rights"] if x["right_id"] == "charter:4.1:preference"], ["disputed"])
        approvals = v["drag_along"]["fields"]["approvals"]["statements"]
        self.assertEqual(approvals[0]["text"], "All of the following approvals are required.")
        self.assertEqual(len(approvals), 4)
        majors = {i["display_name"]: i["designations"] for i in v["investors"]}
        self.assertEqual(majors[NORTHSTAR], ["Major Investor"])
        self.assertEqual(majors[CEDAR], [])
        self.assertEqual({d["document_id"]: d["effect"] for d in v["documents"]}["side-northstar"], "modifies")
        self.assertEqual({d["document_id"]: d["effect"] for d in v["documents"]}["ic-memo"], "references")

    def test_view_of_empty_packet_is_insufficient_not_placeholder(self):
        from dealspec.vertical.legal_rights_view import presentation_view
        v = presentation_view(L.analyze_documents([]))
        self.assertEqual((v["status"], v["rights"]), ("insufficient_evidence", []))
        self.assertEqual(len([i for i in v["issues"] if i["kind"] == "missing_document"]), len(L.CATEGORIES))
        self.assertEqual(presentation_view(None)["status"], "unavailable")


class EntityNameAttributionTests(unittest.TestCase):
    """Entity names containing commas must not be truncated or duplicated."""
    PACKET = {
        "ira": ("ira", '[1.1] "Major Investor" means any Investor that, individually or together with its Affiliates, holds at least 1,600,000 shares of Series A Preferred Stock.\n'
                       "[3.1] The Company shall deliver to each Major Investor quarterly unaudited financial statements within 45 days after the end of each fiscal quarter.\n"),
        "voting": ("voting", "[1.1] Each Stockholder shall vote its shares to elect one individual designated by Cobalt Ridge Ventures III, L.P., for so long as "
                             "Cobalt Ridge Ventures III, L.P. and its Affiliates hold at least 2,000,000 shares of Series A Preferred Stock.\n"),
        "cap": ("spa", "[A-1] Cobalt Ridge Ventures III, L.P. holds 4,000,000 Series A Preferred shares.\n"
                       "[A-2] Juniper Strategic Holdings, LLC holds 1,600,000 Series A Preferred shares.\n"
                       "[A-3] Sycamore Angels 2025, LLC holds 160,000 Series A Preferred shares.\n"),
        "side-juniper": ("side", "[1] This side letter is entered into between Larkspur Robotics, Inc. and Juniper Strategic Holdings, LLC in connection with the Series A financing.\n"
                                 "[2] The Company shall permit Juniper Strategic Holdings, LLC to designate one non-voting observer to attend meetings of the Board.\n"),
    }

    def setUp(self):
        self.out = L.analyze_documents([ingest_document(k, {"role": r, "format": "text", "content": c}) for k, (r, c) in self.PACKET.items()])

    def test_no_truncated_or_phantom_investors(self):
        self.assertEqual([i["name"] for i in self.out["investors"]],
                         ["Cobalt Ridge Ventures III, L.P.", "Juniper Strategic Holdings, LLC", "Sycamore Angels 2025, LLC"])

    def test_named_board_seat_and_exact_threshold(self):
        self.assertEqual(cell(self.out, "Cobalt Ridge Ventures III, L.P.", "voting:1.1:board_designation")["applicability"], "applies")
        self.assertEqual(cell(self.out, "Juniper Strategic Holdings, LLC", "voting:1.1:board_designation")["applicability"], "does_not_apply")
        self.assertEqual(cell(self.out, "Juniper Strategic Holdings, LLC", "ira:3.1:information_rights")["applicability"], "applies")
        self.assertNotEqual(cell(self.out, "Sycamore Angels 2025, LLC", "ira:3.1:information_rights")["applicability"], "applies")

    def test_unmatched_named_party_is_flagged(self):
        ds = [ingest_document(k, {"role": r, "format": "text", "content": c}) for k, (r, c) in self.PACKET.items() if k != "cap"]
        out = L.analyze_documents(ds)
        f = finding(out, "voting:1.1:board_designation")
        self.assertEqual(f["status"], "ambiguous")
        self.assertTrue(any("not matched to a stated holder" in u for u in f["uncertainty"]))


class GoldenContractTests(unittest.TestCase):
    """Locks the full output for the labelled fixtures; regenerate deliberately with
    DEALSPEC_REGENERATE_RIGHTS_GOLDEN=1 after an intended contract change."""
    GOLDEN = FIXTURES / "analysis_golden.json"

    def test_golden_output(self):
        import os
        ds = docs()
        out = {"documents": [{k: d[k] for k in ("id", "role", "format", "raw_sha256", "projection_sha256", "projection_state", "text", "sections")}
                             for d in ds],
               "analysis": L.analyze_documents(ds, snapshot_id="test-fixture-snapshot")}
        rendered = json.dumps(out, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
        if os.environ.get("DEALSPEC_REGENERATE_RIGHTS_GOLDEN") == "1":
            self.GOLDEN.write_text(rendered, encoding="utf-8")
        self.assertEqual(self.GOLDEN.read_text(encoding="utf-8"), rendered)


class ConsentTerminationAndDefinitionTests(BaseCase):
    def test_named_side_letter_veto_is_investor_specific_consent(self):
        f = finding(self.out, "side-northstar:SL-5:side_letter_consent")
        self.assertEqual((f["category"], f["level"]), ("voting_consent", "investor_specific"))
        self.assertEqual([(t["approving_body"], t["measure"]) for t in f["thresholds"]], [(NORTHSTAR, "individual consent")])
        self.assertEqual(cell(self.out, NORTHSTAR, f["id"])["applicability"], "applies")
        self.assertEqual(cell(self.out, HARBOR, f["id"])["applicability"], "does_not_apply")

    def test_termination_clauses_bind_to_the_provisions_they_end(self):
        for fid, via in (("ira:3.1:information_rights", "ira:5.1"), ("ira:4.1:participation_right", "ira:5.1"),
                         ("side-northstar:SL-2:side_letter_right", "side-northstar:SL-6"),
                         ("side-northstar:SL-5:side_letter_consent", "side-northstar:SL-6")):
            conds = [c for c in finding(self.out, fid)["conditions"] if c["kind"] == "termination"]
            self.assertEqual([c["via"] for c in conds], [via], fid)
        self.assertEqual([c["min_shares"] for c in finding(self.out, "side-northstar:SL-5:side_letter_consent")["conditions"]
                          if c["kind"] == "termination"], [1000000])
        self.assertFalse([c for c in finding(self.out, "ira:2.1:demand_registration")["conditions"] if c["kind"] == "termination"])

    def test_amendment_procedure_lists_each_required_party(self):
        f = finding(self.out, "ira:7.1:amendment_waiver")
        self.assertEqual([(t["approving_body"], t.get("value")) for t in f["thresholds"]],
                         [("Company", None), ("Requisite Holders", "majority")])

    def test_effective_dates_are_stated_or_reported_missing(self):
        rows = {d["document_id"]: (d["effective_date"], d["effective_date_state"]) for d in self.out["documents_considered"]}
        self.assertEqual(rows["ira"], ("2026-06-30", "stated"))
        self.assertEqual(rows["rofr"], (None, "not_stated"))
        out = analyze(ira=lambda t: t + "[8.1] This Agreement is dated as of July 1, 2026.\n")
        row = [d for d in out["documents_considered"] if d["document_id"] == "ira"][0]
        self.assertEqual((row["effective_date"], row["effective_date_state"]), (None, "conflicting"))

    def test_same_term_defined_differently_is_flagged_not_resolved(self):
        out = analyze(ira=lambda t: t + '[1.3] "Requisite Holders" means the holders of at least 60% of the outstanding Preferred Stock.\n')
        ix = [i for i in out["interactions"] if i["kind"] == "defined_term_inconsistency"]
        self.assertEqual([i["term"] for i in ix], ["Requisite Holders"])
        self.assertIn("charter:7.1:consent_right", ix[0]["affected_findings"])
        # each agreement's own definition governs its own clauses
        self.assertEqual(finding(out, "charter:7.1:consent_right")["thresholds"][0]["value"], "majority")
        self.assertEqual([t.get("value") for t in finding(out, "ira:7.1:amendment_waiver")["thresholds"]], [None, "60%"])

    def test_registrable_securities_measure_requires_packet_support(self):
        meas = lambda t: t.replace("1,000,000 shares of Preferred Stock", "1,000,000 shares of Registrable Securities")
        out = analyze(ira=meas)
        self.assertEqual(cell(out, NORTHSTAR, "ira:3.1:information_rights")["applicability"], "conditional_unknown")
        both = analyze(ira=lambda t: meas(t) + '[1.2] "Registrable Securities" means the Common Stock issued or issuable upon conversion of the Preferred Stock.\n',
                       charter=lambda t: t + "[5.2] The initial Conversion Price of each series of Preferred Stock shall be equal to the applicable Original Issue Price.\n")
        c = cell(both, NORTHSTAR, "ira:3.1:information_rights")
        self.assertEqual(c["applicability"], "applies")
        self.assertIn("assumes no conversion-price adjustment", c["reason"])
        # Below the threshold: the definition aggregates affiliates, but the stated holdings account for every stated
        # outstanding share, so no unlisted affiliate holding exists that could count.
        c = cell(both, CEDAR, "ira:3.1:information_rights")
        self.assertEqual(c["applicability"], "does_not_apply")
        self.assertIn("account for every stated outstanding share", c["reason"])

    def test_below_threshold_stays_conditional_when_holdings_do_not_cover_outstanding(self):
        out = analyze(spa=lambda t: t.replace("2,650,000 shares of Series B Preferred Stock", "2,900,000 shares of Series B Preferred Stock"))
        c = cell(out, CEDAR, "ira:3.1:information_rights")
        self.assertEqual(c["applicability"], "conditional_unknown")
        self.assertIn("no affiliate holdings are stated", c["reason"])


class ServerRouteTests(unittest.TestCase):
    def test_workspace_analyzes_current_real_packet(self):
        from dealspec.vertical.server import Workspace
        ws = Workspace(":memory:")
        try:
            documents = {k.replace("_", "-"): {"role": ROLES[k], "format": "text", "content": t} for k, t in texts().items()}
            ws.ingest({"mode": "real", "documents": documents})
            out = ws.legal_rights()
            self.assertEqual(out["snapshot_id"], ws.current()["snapshot_id"])
            self.assertEqual(finding(out, "voting:3.1:drag_along")["status"], "supported")
        finally:
            ws.close()

    def test_public_demo_route_is_session_bound_and_fails_closed(self):
        from dealspec.vertical.server import DealSpecHTTPServer, PublicDemoWorkspaceRouter, handler
        router = PublicDemoWorkspaceRouter(max_sessions=2, idle_seconds=300)
        server = DealSpecHTTPServer(("127.0.0.1", 0), handler(router, public_demo=True))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address

        def get(path, cookie=None):
            conn = http.client.HTTPConnection(host, port, timeout=5)
            conn.request("GET", path, headers={"Cookie": cookie} if cookie else {})
            r = conn.getresponse()
            result = (r.status, r.getheader("Set-Cookie"), r.read())
            conn.close()
            return result
        try:
            status, _, _ = get("/api/legal-rights")
            self.assertEqual(status, 403)  # never allocates a session
            self.assertEqual(len(router._sessions), 0)
            _, cookie, _ = get("/api/snapshot")
            status, _, body = get("/api/legal-rights", cookie.split(";", 1)[0])
            self.assertEqual(status, 200)
            out = json.loads(body)
            self.assertEqual(out["schema"], "dealspec-legal-rights-0.1")
            self.assertIs(out["assurance_eligible"], False)
            if (Path(__file__).resolve().parents[1] / "examples" / "synthetic_financing" / "packet" / "expected_answers.json").exists():
                # Claude 2's Larkspur packet: rights are found, none is reviewed by a human, and every one is grounded
                # in a document span.
                self.assertGreater(out["counts"]["supported"], 0)
                self.assertEqual(out["counts"]["human_reviewed"], 0)
                for f in out["findings"]:
                    if f["status"] != "missing":
                        self.assertEqual(f["operative_rule"]["evidence"]["quote"], next(
                            d for d in json.loads(get("/api/snapshot", cookie.split(";", 1)[0])[2])["documents"]
                            if d["id"] == f["operative_rule"]["evidence"]["document_id"])["text"][
                            f["operative_rule"]["evidence"]["start"]:f["operative_rule"]["evidence"]["end"]])
                larkspur = True
            else:
                # The baseline synthetic demo packet contains no rights agreements: everything is missing, nothing invented.
                self.assertEqual(out["counts"]["supported"], 0)
                self.assertEqual(out["counts"]["missing"], len(L.CATEGORIES))
                larkspur = False
            status, _, body = get("/api/rights-analysis", cookie.split(";", 1)[0])
            self.assertEqual(status, 200)
            view = json.loads(body)
            self.assertEqual((view["schema"], view["provenance"]["synthetic"]), ("dealspec.rights_analysis.v1", True))
            self.assertEqual(view["status"], "available" if larkspur else "insufficient_evidence")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
            router.close()


class ConsentAnalysisTests(BaseCase):
    def test_charter_amendment_lists_approvals_and_never_authorizes(self):
        from dealspec.vertical.legal_consent import analyze_action
        r = analyze_action(self.out, "charter_amendment", NORTHSTAR)
        self.assertEqual(r["conclusion"], "approvals_identified_not_authorized")
        self.assertIn("does not determine", r["conclusion_text"])
        by = {a["source_finding"]: a for a in r["required_approvals"]}
        self.assertEqual(by["charter:7.1:consent_right"]["investor_position"]["state"], "cannot_block_alone")
        self.assertEqual(by["charter:7.2:consent_right"]["investor_position"]["state"], "can_block_alone")
        self.assertTrue(r["unresolved_facts"])
        for ev in iter_evidence(r):
            doc = next(d for d in self.docs if d["id"] == ev["document_id"])
            self.assertEqual(doc["text"][ev["start"]:ev["end"]], ev["quote"])

    def test_side_letter_veto_is_investor_specific(self):
        from dealspec.vertical.legal_consent import analyze_action
        self.assertEqual([v["source_finding"] for v in analyze_action(self.out, "senior_securities", NORTHSTAR)["investor_vetoes"]],
                         ["side-northstar:SL-5:side_letter_consent"])
        harbor = analyze_action(self.out, "senior_securities", HARBOR)["investor_vetoes"]
        self.assertEqual([(v["veto_holder"], v["investor_position"]["state"]) for v in harbor], [(NORTHSTAR, "not_this_investor")])

    def test_unstated_outstanding_makes_blocking_indeterminate(self):
        from dealspec.vertical.legal_consent import analyze_action
        out = analyze(spa=drop_line("[S-5]"))
        pos = {a["source_finding"]: a["investor_position"] for a in analyze_action(out, "charter_amendment", NORTHSTAR)["required_approvals"]}
        self.assertEqual(pos["charter:7.2:consent_right"]["state"], "indeterminate")


class InvestorComparisonTests(BaseCase):
    def test_classifications(self):
        from dealspec.vertical.legal_compare import compare_investors
        rows = {r["finding_id"]: r for r in compare_investors(self.out, [NORTHSTAR, HARBOR])["rows"]}
        self.assertEqual(rows["side-northstar:SL-5:side_letter_consent"]["classification"], "investor_specific")
        self.assertEqual(rows["ira:3.1:information_rights"]["classification"], "different_right")
        self.assertEqual(rows["rofr:2.2:co_sale"]["classification"], "same_right")
        # conflicting preference evidence is never collapsed into a same/different call
        self.assertEqual(rows["charter:4.1:preference"]["classification"], "indeterminate")


class RightsHistoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dealspec.vertical.legal_compare import rights_history
        prior_dir = FIXTURES / "prior_round"
        prior = [ingest_document("prior-" + k.replace("_", "-"), {"role": r, "format": "text", "content": (prior_dir / f"{k}.txt").read_text()})
                 for k, r in (("ira", "ira"), ("side_harbor", "side"), ("spa", "spa"))]
        cls.history = rights_history([{"round_id": "a", "label": "Series A", "documents": prior},
                                      {"round_id": "b", "label": "Series B", "documents": docs()}])

    def change(self, fid):
        hits = [c for c in self.history["changes"] if c["from_finding"] == fid or c["to_finding"] == fid]
        self.assertEqual(len(hits), 1, hits)
        return hits[0]

    def test_round_dates_ignore_dates_of_superseded_instruments(self):
        self.assertEqual([(r["effective_date"], r["effective_date_state"]) for r in self.history["rounds"]],
                         [("2024-06-21", "stated"), ("2026-06-30", "stated")])

    def test_superseded_observer_right_is_terminated_with_evidence(self):
        c = self.change("prior-ira:3.3:observer")
        self.assertEqual(c["classification"], "terminated")
        self.assertTrue(c["evidence"])

    def test_omission_is_not_termination(self):
        c = self.change("prior-side-harbor:SL-2:side_letter_consent")
        self.assertEqual(c["classification"], "indeterminate")

    def test_modified_information_right_reports_changed_terms(self):
        c = self.change("prior-ira:3.1:information_rights")
        self.assertEqual(c["classification"], "modified")
        self.assertTrue(c["changed_terms"])


class AskDealSpecTests(BaseCase):
    def ask(self, q, **kw):
        from dealspec.vertical.legal_qa import answer_question
        return answer_question(self.out, self.docs, q, **kw)

    def assert_grounded(self, r):
        self.assertEqual(r["mode"], "deterministic_demo")
        self.assertIn("No language model was called", r["mode_note"])
        self.assertTrue(r["answer"]["paragraphs"])
        for p in r["answer"]["paragraphs"]:
            self.assertTrue(p["supported"])
            for ev in p["citations"]:
                doc = next(d for d in self.docs if d["id"] == ev["document_id"])
                self.assertEqual((doc["text"][ev["start"]:ev["end"]], doc["raw_sha256"]), (ev["quote"], ev["raw_sha256"]))

    def test_drag_along_answer_is_cited(self):
        r = self.ask("What are the drag-along terms?")
        self.assertEqual((r["status"], r["supporting_finding_ids"]), ("answered", ["voting:3.1:drag_along"]))
        self.assert_grounded(r)

    def test_consent_answer_states_position_and_never_authorizes(self):
        r = self.ask("Can Northstar block a sale of the company?")
        self.assert_grounded(r)
        text = " ".join(p["text"] for p in r["answer"]["paragraphs"])
        self.assertIn("cannot withhold this approval alone", text)
        self.assertIn("does not determine", text)
        self.assertEqual(r["consent_conclusion"], "approvals_identified_not_authorized")

    def test_investor_specific_information_rights(self):
        r = self.ask("What information rights does Harbor have?")
        self.assert_grounded(r)
        self.assertEqual(r["scope"]["investors"], [HARBOR])
        self.assertIn("120 days", r["answer"]["paragraphs"][0]["text"])

    def test_conflict_is_surfaced_not_resolved(self):
        r = self.ask("What is the liquidation preference?")
        self.assertTrue(any("inconsistently" in u["text"] for u in r["uncertainty"]))

    def test_financial_and_unrelated_questions_are_out_of_scope(self):
        self.assertEqual(self.ask("How much will Northstar receive in a $50M exit?")["status"], "out_of_scope")
        self.assertEqual(self.ask("What's the weather tomorrow?")["status"], "out_of_scope")

    def test_history_without_rounds_is_insufficient(self):
        r = self.ask("How did Harbor's rights change from the prior round?")
        self.assertEqual(r["status"], "insufficient_evidence")

    def test_history_with_rounds_is_answered_from_change_records(self):
        prior_dir = FIXTURES / "prior_round"
        from dealspec.vertical.legal_api import history_payload
        prior = [ingest_document("prior-" + k.replace("_", "-"), {"role": r, "format": "text", "content": (prior_dir / f"{k}.txt").read_text()})
                 for k, r in (("ira", "ira"), ("side_harbor", "side"), ("spa", "spa"))]
        h = history_payload(rounds=[{"round_id": "a", "label": "Series A", "documents": prior},
                                    {"round_id": "b", "label": "Series B", "documents": self.docs}])
        from dealspec.vertical.legal_qa import answer_question
        r = answer_question(self.out, prior + self.docs, "How did Harbor's rights change from the prior round?", history=h)
        self.assertEqual(r["status"], "answered")
        text = " ".join(p["text"] for p in r["answer"]["paragraphs"])
        self.assertIn("terminated", text)
        self.assertIn("Omission is not termination", text)

    def test_tampered_citation_is_removed(self):
        from dealspec.vertical.legal_qa import verify_citations
        paras = [{"text": "x", "citations": [dict(finding(self.out, "voting:3.1:drag_along")["operative_rule"]["evidence"], quote="forged")], "basis": "source"}]
        self.assertEqual(len(verify_citations(paras, self.docs)), 1)
        self.assertFalse(paras[0]["supported"])


class LegalRouteTests(unittest.TestCase):
    def test_local_routes(self):
        from dealspec.vertical.server import Workspace
        ws = Workspace(":memory:")
        try:
            documents = {k.replace("_", "-"): {"role": ROLES[k], "format": "text", "content": t} for k, t in texts().items()}
            ws.ingest({"mode": "real", "documents": documents})
            consent = ws.legal_consent(NORTHSTAR)
            self.assertEqual([a["action_key"] for a in consent["actions"]],
                             ["new_financing", "sale_of_company", "charter_amendment", "senior_securities", "board_change", "liquidation"])
            self.assertEqual(ws.rights_history()["status"], "single_round_only")
            self.assertEqual(ws.legal_compare([NORTHSTAR, HARBOR])["schema"], "dealspec-investor-comparison-0.1")
            sid = ws.current()["snapshot_id"]
            self.assertEqual(ws.ask({"question": "What are the drag-along terms?", "snapshot_id": sid})["status"], "answered")
            with self.assertRaises(ValueError):
                ws.ask({"question": "What are the drag-along terms?", "snapshot_id": "stale"})
        finally:
            ws.close()

    def test_public_demo_legal_routes_are_session_bound(self):
        from dealspec.vertical.server import DealSpecHTTPServer, PublicDemoWorkspaceRouter, handler
        router = PublicDemoWorkspaceRouter(max_sessions=2, idle_seconds=300)
        server = DealSpecHTTPServer(("127.0.0.1", 0), handler(router, public_demo=True))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address

        def call(method, path, cookie=None, body=None):
            conn = http.client.HTTPConnection(host, port, timeout=5)
            headers = {"Cookie": cookie} if cookie else {}
            if body is not None:
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
            r = conn.getresponse()
            result = (r.status, r.getheader("Set-Cookie"), r.read())
            conn.close()
            return result
        try:
            for path in ("/api/consent-analysis", "/api/rights-history", "/api/legal-compare?investor=a&investor=b"):
                self.assertEqual(call("GET", path)[0], 403)
            self.assertEqual(call("POST", "/api/ask", body={"question": "x", "snapshot_id": "x"})[0], 403)
            self.assertEqual(len(router._sessions), 0)
            _, cookie, snap = call("GET", "/api/snapshot")
            cookie = cookie.split(";", 1)[0]
            sid = json.loads(snap)["snapshot_id"]
            self.assertEqual(call("GET", "/api/consent-analysis", cookie)[0], 200)
            self.assertEqual(call("GET", "/api/rights-history", cookie)[0], 200)
            self.assertEqual(call("GET", "/api/legal-compare?investor=a", cookie)[0], 400)
            status, _, body = call("POST", "/api/ask", cookie, {"question": "What are the drag-along terms?", "snapshot_id": sid})
            self.assertEqual(status, 200)
            out = json.loads(body)
            self.assertEqual(out["mode"], "deterministic_demo")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
            router.close()


class RoundScopedAnalysisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        prior_dir = FIXTURES / "prior_round"
        cls.prior = [ingest_document("prior-" + k.replace("_", "-"), {"role": r, "format": "text", "content": (prior_dir / f"{k}.txt").read_text()})
                     for k, r in (("ira", "ira"), ("side_harbor", "side"), ("spa", "spa"))]
        cls.current = docs()
        cls.report = {"snapshot_id": "s1", "documents": cls.prior + cls.current, "financing_history": {
            "rounds": [{"round_id": "series-b", "name": "Series B", "closing_date": "2026-06-30"},
                       {"round_id": "series-a", "name": "Series A", "closing_date": "2024-06-21"}],
            "documents": [{"document_id": d["id"], "round_id": "series-a"} for d in cls.prior]
                         + [{"document_id": d["id"], "round_id": "series-b"} for d in cls.current]}}

    def test_rounds_from_financing_history_are_chronological_and_labelled(self):
        from dealspec.vertical.legal_api import rounds_from_report
        rounds = rounds_from_report(self.report)
        self.assertEqual([(r["round_id"], r["date_source"]) for r in rounds], [("series-a", "packet_index"), ("series-b", "packet_index")])

    def test_only_expressly_superseded_documents_drop_out(self):
        from dealspec.vertical.legal_api import analysis_for
        a = analysis_for(self.report)
        self.assertEqual([s["document_id"] for s in a["round_scope"]["superseded_documents"]], ["prior-ira"])
        kept = finding(a, "prior-side-harbor:SL-2:side_letter_consent")
        self.assertTrue(any("not established" in u for u in kept["uncertainty"]))
        early = analysis_for(self.report, "series-a")
        self.assertIn("prior-ira:3.3:observer", {f["id"] for f in early["findings"]})

    def test_later_holdings_replace_earlier_statements(self):
        from dealspec.vertical.legal_api import analysis_for
        harbor = next(i for i in analysis_for(self.report)["investors"] if i["name"] == HARBOR)
        self.assertEqual(sorted((h["security_class"], h["shares"], h["evidence"]["document_id"]) for h in harbor["holdings"]),
                         [("Series A Preferred", 1500000, "spa"), ("Series B Preferred", 400000, "spa")])

    def test_history_and_ask_use_the_rounds(self):
        from dealspec.vertical.legal_api import history_payload
        from dealspec.vertical.legal_qa import workspace_answer
        h = history_payload(self.report)
        self.assertEqual(h["status"], "analysis_review_only")
        self.assertEqual([r["effective_date_state"] for r in h["rounds"]], ["packet_index", "packet_index"])
        r = workspace_answer(self.report, {"question": "What changed for Harbor since the prior round?", "snapshot_id": "s1"})
        self.assertEqual((r["intent"], r["status"]), ("history", "answered"))
        with self.assertRaises(ValueError):
            workspace_answer(self.report, {"question": "Drag-along?", "snapshot_id": "s1", "round_id": "nope"})


class DraftingConventionTests(unittest.TestCase):
    """Drafting forms used by the canonical packet conventions (lettered charter parts, unenumerated approver lists,
    'as if it were a Major Investor' side letters). Text below is test-only."""

    def one(self, doc_id, role, text, *extra):
        return L.analyze_documents([*extra, ingest_document(doc_id, {"role": role, "format": "text", "content": text})])

    def test_lettered_charter_labels(self):
        out = self.one("charter", "charter", "B.3.3 Protective Provisions. So long as at least 1,000,000 shares of Series A Preferred Stock "
                       "remain outstanding, the Company shall not, without the written consent of the Requisite Holders, "
                       "(a) liquidate or dissolve the Company.\n"
                       "B.6 \"Requisite Holders\" means the holders of at least a majority of the outstanding Series A Preferred Stock.\n")
        f = finding(out, "charter:B.3.3:consent_right")
        self.assertEqual(f["status"], "supported", f["uncertainty"])

    def test_unenumerated_drag_approvers_are_each_required(self):
        out = self.one("voting", "voting", "[4.1] Drag-Along. If the Board, the Requisite Holders and the holders of a majority of the shares "
                       "of Common Stock then held by the Key Holders approve a Sale of the Company, each Stockholder shall vote in favor "
                       "of the Sale of the Company, execute and deliver all related documentation and refrain from exercising any "
                       "appraisal rights.\n")
        drag = finding(out, "voting:4.1:drag_along")["fields"]["drag_along"]
        self.assertEqual([a["approving_body"] for a in drag["triggering_approvals"]],
                         ["Board", "Requisite Holders", "holders of Common Stock held by the Key Holders"])
        self.assertEqual(drag["approval_combination"], "all_required")
        self.assertEqual([o["kind"] for o in drag["obligations"]], ["vote_in_favor", "execute_documents", "waive_appraisal"])

    def test_as_if_major_investor_side_letter_applies_referenced_right(self):
        ira = ingest_document("ira", {"role": "ira", "format": "text", "content": texts()["ira"]})
        out = self.one("side-juniper", "side", "Juniper Strategic Holdings, LLC holds 600,000 Series A Preferred shares.\n"
                       "[2] Information Rights. Notwithstanding Section 3.1 of the Investors' Rights Agreement, the Company shall deliver to "
                       "Juniper Strategic Holdings, LLC the information described in Section 3.1 of the Investors' Rights Agreement as if "
                       "Juniper Strategic Holdings, LLC were a Major Investor.\n", ira)
        row = cell(out, "Juniper Strategic Holdings, LLC", "ira:3.1:information_rights")
        self.assertEqual((row["applicability"], row["via"]), ("applies", "side-juniper:2:side_letter_right"))
        # only the referenced right; other Major Investor rights stay threshold-tested
        self.assertNotEqual(cell(out, "Juniper Strategic Holdings, LLC", "ira:3.2:inspection_rights")["applicability"], "applies")


class AILegalAnalysisTests(BaseCase):
    """legal_ai with a fake transport: no network, no spend."""

    def setUp(self):
        import tempfile
        self.tmp = Path(tempfile.mkdtemp())
        self.report = {"snapshot_id": "s1", "documents": self.docs}

    def fake(self, payload, usage=None):
        calls = []

        def transport(model, messages, max_tokens):
            calls.append((model, messages, max_tokens))
            return json.dumps(payload), usage or {"prompt_tokens": 1000, "completion_tokens": 500}
        return transport, calls

    def budget(self, cap=10.0):
        from dealspec.vertical.legal_ai import Budget
        return Budget(self.tmp / "ledger.json", cap)

    def test_analysis_keeps_verbatim_references_and_drops_invented_ones(self):
        from dealspec.vertical import legal_ai as A
        drag_quote = finding(self.out, "voting:3.1:drag_along")["operative_rule"]["evidence"]["quote"][:80]
        t, calls = self.fake({"sections": [
            {"ui": "rights", "topic": "drag_along", "title": "Drag-along", "investors": [], "round_id": None,
             "explanation": "Holders must vote for an approved sale.",
             "references": [{"document_id": "voting", "quote": drag_quote.replace(" ", "  ")},
                            {"document_id": "voting", "quote": "Each holder shall receive a pony."}], "uncertainty": None},
            {"ui": "consents", "topic": "sale_of_company", "title": "Sale", "explanation": "Needs approvals.",
             "references": [{"document_id": "nope", "quote": "made up text here"}]},
            {"ui": "bogus", "topic": "x", "explanation": "dropped"}]})
        out = A.generate_analysis(self.report, transport=t, budget=self.budget(), model="gpt-4.1")
        self.assertEqual(len(calls), 1)
        self.assertEqual([s["ui"] for s in out["sections"]], ["rights", "consents"])
        ref = out["sections"][0]["references"]
        self.assertEqual(len(ref), 1)
        doc = next(d for d in self.docs if d["id"] == "voting")
        self.assertEqual(doc["text"][ref[0]["start"]:ref[0]["end"]], ref[0]["quote"])
        self.assertEqual(ref[0]["label"], "3.1")
        self.assertFalse(out["sections"][1]["supported"])
        self.assertIn("unsupported", out["sections"][1]["uncertainty"])
        self.assertEqual(out["dropped_references"], 2)
        self.assertTrue(out["provisional"])

    def test_budget_refuses_before_calling_and_records_actual_spend(self):
        from dealspec.vertical import legal_ai as A
        t, calls = self.fake({"sections": []})
        with self.assertRaises(A.BudgetExceeded):
            A.generate_analysis(self.report, transport=t, budget=self.budget(cap=0.01), model="gpt-4.1")
        self.assertEqual(calls, [])
        b = self.budget()
        A.generate_analysis(self.report, transport=t, budget=b, model="gpt-4.1", max_tokens=1000)
        self.assertAlmostEqual(b.spent(), (1000 * 2.0 + 500 * 8.0) / 1e6)
        with self.assertRaises(A.BudgetExceeded):
            A.generate_analysis(self.report, transport=t, budget=b, model="unpriced-model")
        self.assertEqual(A.Budget(self.tmp / "x.json", 50).cap, 10.0)

    def test_failed_call_is_charged_at_worst_case(self):
        from dealspec.vertical import legal_ai as A

        def boom(model, messages, max_tokens):
            raise TimeoutError("read timed out")
        b = self.budget()
        with self.assertRaises(TimeoutError):
            A.generate_analysis(self.report, transport=boom, budget=b, model="gpt-4.1", max_tokens=1000)
        self.assertGreater(b.spent(), 1000 * 8.0 / 1e6)

    def test_cached_analysis_is_bound_to_document_versions(self):
        from dealspec.vertical import legal_ai as A
        t, _ = self.fake({"sections": []})
        out = A.generate_analysis(self.report, transport=t, budget=self.budget(), model="gpt-4.1")
        path = self.tmp / "analysis.json"
        path.write_text(json.dumps(out))
        self.assertEqual(A.cached_analysis(self.report, path)["status"], "available")
        changed = {"documents": docs(spa=lambda x: x + "\nAn added line.\n")}
        self.assertEqual(A.cached_analysis(changed, path)["status"], "stale")
        self.assertEqual(A.cached_analysis(self.report, self.tmp / "missing.json")["status"], "unavailable")

    def test_ask_answers_are_cited_and_cached(self):
        from dealspec.vertical import legal_ai as A
        quote = finding(self.out, "ira:3.1:information_rights")["operative_rule"]["evidence"]["quote"][:90]
        t, calls = self.fake({"paragraphs": [{"text": "Major Investors receive annual and quarterly statements.",
                                              "references": [{"document_id": "ira", "quote": quote}]}],
                              "uncertainty": None, "answerable": True})
        kw = dict(transport=t, budget=self.budget(), model="gpt-4.1", cache_path=self.tmp / "ask.json")
        r = A.ask(self.report, "What information rights do Major Investors have?", **kw)
        self.assertEqual((r["mode"], r["status"], r["cached"], r["review"]["state"]), ("live_model", "answered", False, "model_generated"))
        self.assertTrue(r["answer"]["paragraphs"][0]["supported"])
        again = A.ask(self.report, "  what information rights do major investors have? ", **kw)
        self.assertTrue(again["cached"])
        self.assertEqual(len(calls), 1)
        self.assertIsNone(A.ask(self.report, "A new question?", live=False, cache_path=self.tmp / "ask.json"))

    def test_suggested_questions_are_only_those_with_stored_answers_for_these_documents(self):
        from dealspec.vertical import legal_ai as A
        docs = [d for d in self.docs if d.get("projection_state") == "available" and d.get("text")]
        (self.tmp / "ask.json").write_text(json.dumps({A._qkey("Answered?", docs): {"model": "m", "data": {}}}))
        (self.tmp / "q.json").write_text(json.dumps(["Answered?", "Not answered?"]))
        kw = dict(path=self.tmp / "q.json", cache_path=self.tmp / "ask.json")
        self.assertEqual(A.suggested_questions(self.report, **kw)["questions"], ["Answered?"])
        changed = {"documents": [dict(docs[0], raw_sha256="0" * 64)] + docs[1:]}
        self.assertEqual(A.suggested_questions(changed, **kw)["questions"], [])

    def test_ask_falls_back_to_rule_based_answer(self):
        from dealspec.vertical.legal_qa import workspace_answer

        def broken(report, q):
            raise RuntimeError("network down")
        r = workspace_answer(self.report, {"question": "What are the drag-along terms?", "snapshot_id": "s1"}, broken)
        self.assertEqual((r["mode"], r["status"]), ("deterministic_demo", "answered"))
        self.assertIn("AI answer unavailable", r["uncertainty"][0]["text"])
        r = workspace_answer(self.report, {"question": "What are the drag-along terms?", "snapshot_id": "s1"}, lambda rep, q: None)
        self.assertIn("not enabled", r["uncertainty"][0]["text"])

    def test_public_demo_live_ask_requires_opt_in(self):
        from unittest import mock
        from dealspec.vertical.legal_ai import live_enabled
        with mock.patch.dict("os.environ", {"OPENAI_API_KEY": "test-placeholder"}, clear=False):
            self.assertFalse(live_enabled(True))
            self.assertTrue(live_enabled(False))
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertFalse(live_enabled(False))


LARKSPUR = Path(__file__).resolve().parents[1] / "examples" / "synthetic_financing" / "packet"


@unittest.skipUnless((LARKSPUR / "expected_answers.json").exists(), "Larkspur packet (Claude 2) not on this branch")
class LarkspurPacketTests(unittest.TestCase):
    """The rule-based analysis of the canonical public-demo packet agrees with its reviewed expected answers."""

    @classmethod
    def setUpClass(cls):
        from dealspec.vertical.legal_api import analysis_for, consent_payload, history_payload
        from dealspec.vertical.server import PublicDemoWorkspaceRouter
        cls.report = PublicDemoWorkspaceRouter()._new_workspace().current()
        cls.expected = json.loads((LARKSPUR / "expected_answers.json").read_text(encoding="utf-8"))
        packet = json.loads((LARKSPUR / "packet.json").read_text(encoding="utf-8"))
        cls.name = {i["investor_id"]: i["display_name"] for i in packet["investors"]}
        cls.a = analysis_for(cls.report)
        cls.consent = staticmethod(consent_payload)
        cls.history = history_payload(cls.report)

    def applicability(self, investor, fid):
        return next(m["applicability"] for m in self.a["investor_matrix"] if m["investor"] == investor and m["finding_id"] == fid)

    def test_investors_and_holdings_match_the_capitalization(self):
        cap = self.expected["capitalization"]["after_series_a_initial_closing"]["by_holder"]
        stated = {i["name"]: {h["security_class"]: h["shares"] for h in i["holdings"]} for i in self.a["investors"]}
        want = {self.name[k]: {("Series Seed Preferred" if c == "series-seed-preferred" else "Series A Preferred"): n for c, n in v.items()}
                for k, v in cap.items() if k in self.name}
        self.assertEqual(stated, want)
        self.assertEqual({k: v[0]["shares"] for k, v in self.a["outstanding"].items()},
                         {"Common": 10_000_000, "Series Seed Preferred": 3_000_000, "Series A Preferred": 8_160_000})

    def test_superseded_seed_documents_are_out_of_the_current_view(self):
        gone = {s["document_id"] for s in self.a["round_scope"]["superseded_documents"]}
        self.assertEqual(gone, {"seed-charter", "seed-ira"})
        self.assertFalse([f for f in self.a["findings"] if (f.get("governing_document") or {}).get("document_id") in gone])

    def test_every_category_is_found_except_investor_specific_consents(self):
        self.assertEqual([c["category"] for c in self.a["coverage"] if c["state"] != "found"], ["voting_consent"])

    def test_major_investor_thresholds_T1_T2(self):
        t = {x["answer_id"]: x["result"] for x in self.expected["thresholds"]}
        for fid, key in (("ira:3.1:information_rights", "T1"), ("ira:4.1:participation_right", "T1"), ("rofr:2.2:co_sale", "T2")):
            for inv, qualifies in t[key].items():
                with self.subTest(fid=fid, investor=inv):
                    self.assertEqual(self.applicability(self.name[inv], fid), "applies" if qualifies else "does_not_apply")

    def test_liquidation_preference_and_drag_along(self):
        pref = finding(self.a, "charter:2.1:preference")
        self.assertEqual(pref["fields"]["preference_multiple"]["value"], "1")
        self.assertEqual(pref["fields"]["pari_passu_with"]["value"], ["Series A Preferred", "Series Seed Preferred"])
        self.assertEqual(pref["fields"]["senior_to"]["value"], ["Common"])
        drag = finding(self.a, "voting:3.2:drag_along")
        self.assertEqual(drag["status"], "supported")
        d = drag["fields"]["drag_along"]
        self.assertEqual(d["approval_combination"], "all_required")
        self.assertEqual([t["approving_body"] for t in d["triggering_approvals"]][:2], ["Requisite Holders", "Board"])
        self.assertEqual(d["triggering_approvals"][0]["value"], "majority")  # charter definition, via the Voting Agreement
        self.assertEqual({o["kind"] for o in d["obligations"]},
                         {"vote_in_favor", "vote_against_competing", "sell_same_proportion", "waive_appraisal", "execute_documents"})
        self.assertEqual(len(d["limitations"]), 1)
        self.assertEqual(len(d["limitations"][0]["items"]), 4)

    def test_requisite_holders_position_C1(self):
        c1 = next(x for x in self.expected["consents"] if x["answer_id"] == "C1")
        self.assertFalse(c1["result"])
        out = self.consent(self.a, self.name["cobalt-ridge"])
        sale = next(x for x in out["actions"] if x["action_key"] == "sale_of_company")
        pos = sale["approval_groups"][0]["investor_position"]
        self.assertEqual((pos["state"], pos["can_approve_alone"], pos["investor_shares"], pos["class_outstanding"]),
                         ("cannot_block_alone", False, 5_500_000, 11_160_000))

    def test_series_a_director_seat_is_cobalt_ridges_T4(self):
        self.assertEqual(self.applicability(self.name["cobalt-ridge"], "voting:1.2:board_designation"), "applies")
        self.assertEqual(self.applicability(self.name["fernhill"], "voting:1.2:board_designation"), "does_not_apply")

    def test_side_letter_rights_are_attributed_to_their_counterparty(self):
        side = [f for f in self.a["findings"] if f["category"] == "side_letter_mfn"]
        self.assertTrue(side)
        self.assertFalse([f["id"] for f in side if not f["beneficiaries"]])
        pell = finding(self.a, "seed-side-letter-pell:canonical-html-visible-9:side_letter_right")
        self.assertEqual(pell["fields"]["affects_category"]["value"], "pro_rata")
        self.assertEqual([b["party"] for b in pell["beneficiaries"]], [self.name["pell-street"]])

    def test_history_matches_restated_provisions_and_never_infers_termination_from_omission(self):
        self.assertEqual(self.history["counts"]["terminated"], 0)
        pref = [e for e in self.history["events"] if e["category"] == "liquidation_preference" and e["subtype"] == "preference"]
        self.assertTrue(pref and all(e["change"] == "modified" for e in pref))
        for e in self.history["events"]:
            if e["basis"] == "absence_only":
                self.assertEqual(e["change"], "indeterminate")


if __name__ == "__main__":
    unittest.main()
