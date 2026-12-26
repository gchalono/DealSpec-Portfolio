"""Chromium journeys for the legal-intelligence presentation layer (Claude 4).

The structured findings come from the rights-analysis workstream. These journeys
inject clearly labelled, test-only fixtures through route interception: the
design fixtures in ``tests/fixtures/legal_rights_ui_*.json`` and, once it is on
the branch, the rights analyzer's own golden output
(``tests/fixtures/legal_rights/analysis_golden.json``). Pending/unavailable
journeys use the unmodified server, which does not serve these routes.
"""

from __future__ import annotations

import copy
import json
import os
import re
import unittest
from pathlib import Path

from tests.test_public_product_regression import PLAYWRIGHT_AVAILABLE, expect, public_demo, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
FIXTURE = json.loads((FIXTURES / "legal_rights_ui_design_fixture.json").read_text(encoding="utf-8"))
CONTRACTS = json.loads((FIXTURES / "legal_rights_ui_contract_fixtures.json").read_text(encoding="utf-8"))
GOLDEN_PATH = FIXTURES / "legal_rights" / "analysis_golden.json"
SHOTS = os.environ.get("DEALSPEC_SCREENSHOT_DIR")
DESKTOP = {"width": 1360, "height": 900}
MOBILE = {"width": 390, "height": 844}
# Integrated shell navigation (Claude 1's shell mounts these pages from DealSpecRights.PAGES).
NAV = ["overview", "rounds", "packet-analysis", "economics", "documents",
       "rights", "rights-compare", "rights-history", "consents", "ask", "review"]


def rights(mutate=None):
    analysis = copy.deepcopy(FIXTURE["legal_rights"])
    if mutate:
        mutate(analysis)
    return analysis


def contract(key, mutate=None):
    value = copy.deepcopy(CONTRACTS[key])
    if mutate:
        mutate(value)
    return value


MISSING = object()


def inject(page, docs=None, legal=MISSING, history=MISSING, consent=MISSING, ask=MISSING, ai=MISSING):
    """Add fixture documents to the snapshot and serve fixture payloads; ``None`` means 404."""
    extra = copy.deepcopy(docs if docs is not None else FIXTURE["fixture_documents"])

    def snapshot(route):
        response = route.fetch()
        payload = response.json()
        payload["documents"] = payload["documents"] + extra
        route.fulfill(response=response, json=payload)

    page.route("**/api/snapshot", snapshot)
    for pattern, value in (("**/api/legal-rights", legal), ("**/api/rights-history", history),
                           ("**/api/consent-analysis", consent), ("**/api/ask", ask),
                           ("**/api/ai-legal-analysis", ai)):
        if value is MISSING:
            continue
        if value is None:
            page.route(pattern, lambda route: route.fulfill(status=404, body="{}"))
        else:
            page.route(pattern, serve(value))


def serve(value):
    # One-argument handler: Playwright passes the request too when a handler accepts two.
    def handle(route):
        route.fulfill(status=200, json=value)
    return handle


def shot(page, name, locator=None):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        (locator or page).screenshot(path=str(Path(SHOTS) / name))


def no_horizontal_overflow(page):
    return page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0


def break_evidence(a):
    by = {f["id"]: f for f in a["findings"]}
    by["r-board"]["source_spans"] = [{"document_id": "not-in-packet", "section_id": "9"}]
    by["r-board"]["operative_rule"]["evidence"] = {"document_id": "not-in-packet", "section_id": "9"}
    bad = {"document_id": "ira--fixture", "section_id": "3.1", "quote": "a quotation that is not in the source"}
    by["r-info"]["source_spans"] = [bad]
    by["r-info"]["operative_rule"]["evidence"] = bad
    for row in by["r-drag"]["fields"]["drag_along"]["triggering_approvals"]:
        row["evidence"] = [{"document_id": "voting--fixture", "section_id": "99"}]
    by["r-drag"]["fields"]["drag_along"]["obligations"] = []


@unittest.skipUnless(PLAYWRIGHT_AVAILABLE, "Playwright Python dependency is not installed")
class InvestorRightsBrowserTests(unittest.TestCase):
    def open(self, playwright, base, viewport=DESKTOP, **routes):
        browser = playwright.chromium.launch()
        page = browser.new_context(viewport=viewport).new_page()
        page.errors = []
        page.on("pageerror", lambda error: page.errors.append(str(error)))
        inject(page, **routes)
        page.goto(base + "/")
        expect(page.locator('#nav [data-page="rights"]')).to_have_count(1)
        return page

    @staticmethod
    def go(page, page_id):
        page.locator(f'#nav [data-page="{page_id}"]').click()

    def test_dashboard_summary_drag_along_and_view_source(self):
        with public_demo() as base, sync_playwright() as p:
            page = self.open(p, base, legal=rights())
            nav = page.locator("#nav .nav-item").evaluate_all("xs => xs.map(x => x.dataset.page)")
            self.assertEqual(nav, NAV)
            self.go(page, "rights")
            expect(page.locator("h1")).to_have_text("Investor Rights")
            expect(page.locator(".rx-fixture")).to_contain_text("Design fixture")
            expect(page.locator(".rx-assurance")).to_contain_text("not legal advice")
            summary = page.locator(".rx-narrative")
            expect(summary.locator("h2")).to_have_text("Transaction Rights Summary")
            for heading in ("Overall structure", "Economic rights", "Governance and control",
                            "Investor-specific differences", "Side-letter modifications", "Significant exceptions"):
                expect(summary.get_by_role("heading", name=heading)).to_be_visible()
            for index in range(summary.locator(".rx-para").count()):
                self.assertGreater(summary.locator(".rx-para").nth(index).locator(".rx-source").count(), 0)
            for category in ("economic", "governance", "voting", "information", "transfer_exit", "side_letter"):
                self.assertGreater(page.locator(f'.rx-right[data-right-category="{category}"]').count(), 0, category)
            board = page.locator(".rx-right", has_text="Board designation right")
            expect(board).to_have_attribute("data-right-status", "conditional")
            expect(board).to_contain_text("Not established by the analysis")
            drag = page.locator(".rx-drag")
            for label in ("Who can trigger a sale?", "Whose approval is required?", "Which stockholders are bound?",
                          "Which transactions are covered?", "What must participating holders do?",
                          "Important conditions and exceptions", "Supporting contractual provisions"):
                expect(drag.get_by_role("heading", name=label)).to_be_visible()
            expect(drag.locator('[data-drag-field="approvals"] li')).to_have_count(3)
            expect(drag.locator(".rx-combination")).to_have_attribute("data-combination", "all_required")
            expect(drag.locator('[data-drag-field="approvals"]')).to_contain_text("vote standard not stated")
            text = page.locator("#content").inner_text()
            for leaked in ("r-liqpref", "Triggering consent group", "conditional_unknown", "raw_sha256"):
                self.assertNotIn(leaked, text)
            shot(page, "01-rights-dashboard.png")
            shot(page, "02-transaction-rights-summary.png", summary)
            shot(page, "03-drag-along.png", drag)
            drag.locator('[data-drag-field="covered_transactions"] .rx-source').first.click()
            # Design-fixture documents exist only in the client-patched snapshot, not on the
            # server: the integrated viewer fails closed instead of showing another document.
            expect(page.locator("#crumb")).to_have_text("Documents")
            expect(page.locator("[data-doc-missing]")).to_contain_text("Cited document not in this packet")
            self.assertEqual(page.errors, [])

    def test_compare_selection_relations_and_mobile(self):
        with public_demo() as base, sync_playwright() as p:
            page = self.open(p, base, legal=rights())
            self.go(page, "rights-compare")
            expect(page.locator("h1")).to_have_text("Compare Investors")
            matrix = page.locator(".rx-matrix")
            expect(matrix.locator("thead th")).to_have_count(4)
            board = matrix.locator("tr", has_text="Board designation right")
            # A conditional right is not flattened into yes/no.
            expect(board).to_have_attribute("data-relation", "conditional")
            expect(board.locator("td").nth(0)).to_contain_text("Depends on facts not established")
            expect(board.locator("td").nth(1)).to_contain_text("Does not receive")
            expect(matrix.locator('tr[data-relation="investor_specific"]', has_text="Management rights letter").first).to_be_visible()
            expect(matrix.locator('tr[data-relation="same"]').first).to_be_visible()
            page.wait_for_timeout(2000)  # AI panels load and re-render after the first paint
            shot(page, "04-compare-investors.png", page.locator(".rx-matrix-card"))
            page.locator('[data-rx-compare="Illustrative Angel LLC"]').uncheck()
            expect(matrix.locator("thead th")).to_have_count(3)
            page.locator("[data-rx-diff-only]").check()
            expect(page.locator('.rx-matrix tr[data-relation="same"]')).to_have_count(0)
            page.locator('[data-rx-compare="Sample Growth Fund LP"]').uncheck()
            expect(page.locator('[data-rights-state="select-more"]')).to_be_visible()

            page = self.open(p, base, MOBILE, legal=rights())
            page.locator("#menu").click()
            self.go(page, "rights-compare")
            expect(page.locator(".rx-cmp-card").first).to_be_visible()
            expect(page.locator(".rx-matrix-card")).to_be_hidden()
            self.assertTrue(no_horizontal_overflow(page))
            shot(page, "05-mobile-compare.png")
            page.locator("#menu").click()
            self.go(page, "rights")
            expect(page.locator(".rx-drag")).to_be_visible()
            self.assertTrue(no_horizontal_overflow(page))
            self.assertEqual(page.errors, [])

    def test_history_changes_continuation_and_uncertain_termination(self):
        with public_demo() as base, sync_playwright() as p:
            page = self.open(p, base, legal=rights(), history=contract("rights_history"))
            self.go(page, "rights-history")
            expect(page.locator("h1")).to_have_text("Rights History")
            expect(page.locator(".rx-fixture")).to_be_visible()
            expect(page.locator(".rx-round")).to_have_count(2)
            page.locator("[data-rx-history-investor]").select_option("Demo Buyer, Inc.")
            later = page.locator('.rx-round[data-round="r2"]')
            expect(later.locator('[data-change="continued"]')).to_contain_text("Liquidation preference")
            # Silence in a later document is never shown as termination.
            expect(later.locator('[data-change="indeterminate"]')).to_contain_text("Silence is not treated as termination")
            expect(later.locator('[data-change="terminated"]')).to_have_count(0)
            expect(later.locator('[data-change="waived"]')).to_have_count(1)
            expect(page.locator("#content")).not_to_contain_text("Untraceable event")
            expect(page.locator(".rx-dropped")).to_be_visible()
            page.locator("[data-rx-history-investor]").select_option("Sample Growth Fund LP")
            modified = page.locator('.rx-round[data-round="r2"] [data-change="modified"]')
            expect(modified).to_contain_text("monthly reporting")
            shot(page, "06-rights-history.png")
            modified.locator(".rx-source").first.click()
            expect(page.locator("#crumb")).to_have_text("Documents")
            expect(page.locator("[data-doc-missing]")).to_be_visible()
            self.assertEqual(page.errors, [])

    def test_consents_render_prerequisites_and_downgrade_untraceable(self):
        with public_demo() as base, sync_playwright() as p:
            page = self.open(p, base, legal=rights(), consent=contract("consent_analysis"))
            self.go(page, "consents")
            expect(page.locator("h1")).to_have_text("Approvals & Consents")
            expect(page.locator(".rx-action")).to_have_count(3)
            detail = page.locator(".rx-consent")
            expect(detail).to_have_attribute("data-completeness", "conditional")
            expect(detail.locator(".rx-prereq")).to_contain_text("no term sheet was supplied")
            page.locator('[data-rx-action="sale_of_company"]').click()
            expect(detail).to_have_attribute("data-completeness", "complete")
            expect(detail.locator(".rx-combination")).to_contain_text("All of these approvals are required")
            expect(detail).to_contain_text("Board of Directors — vote standard not stated")
            expect(detail).to_contain_text("Participation not established")
            shot(page, "07-approvals-consents.png")
            page.locator('[data-rx-action="charter_amendment"]').click()
            expect(detail).to_have_attribute("data-completeness", "unresolved")
            expect(detail).to_contain_text("omitted because the cited source could not be located")
            self.assertEqual(page.errors, [])

    def test_ask_answer_with_citations_and_omitted_unsupported_paragraph(self):
        with public_demo() as base, sync_playwright() as p:
            page = self.open(p, base, legal=rights(), ask=contract("answer"))
            self.go(page, "ask")
            expect(page.locator("h1")).to_have_text("Ask DealSpec")
            page.locator("[data-rx-sample]").first.click()
            expect(page.locator("[data-rx-ask-q]")).to_have_value(re.compile("block a sale"))
            page.locator(".rx-ask-form button[type=submit]").click()
            answer = page.locator(".rx-answer")
            expect(answer).to_have_attribute("data-ask-mode", "deterministic_demo")
            expect(answer).to_contain_text("Deterministic demonstration")
            expect(answer).to_contain_text("Not a live model answer")
            expect(answer.locator(".rx-para")).to_have_count(2)
            expect(answer).not_to_contain_text("must be omitted")
            expect(answer.locator('[data-ask-omitted="1"]')).to_be_visible()
            shot(page, "08-ask-dealspec.png")
            answer.locator(".rx-para .rx-source").first.click()
            expect(page.locator("#crumb")).to_have_text("Documents")
            expect(page.locator("[data-doc-missing]")).to_be_visible()
            self.assertEqual(page.errors, [])

    def test_ask_unavailable_never_simulates(self):
        with public_demo() as base, sync_playwright() as p:
            page = self.open(p, base, legal=rights(), ask=None)
            self.go(page, "ask")
            page.locator("[data-rx-ask-q]").fill("Who can block a sale?")
            page.locator(".rx-ask-form button[type=submit]").click()
            expect(page.locator('[data-ask-state="unavailable"]')).to_contain_text("does not simulate an answer")
            expect(page.locator(".rx-answer .rx-para")).to_have_count(0)

    def test_pending_states_on_unmodified_server(self):
        # The integrated server serves the analysis routes; simulate a server without them.
        with public_demo() as base, sync_playwright() as p:
            page = self.open(p, base, legal=None, history=None, consent=None, ai=None)
            self.go(page, "rights")
            expect(page.locator(".rx-empty")).to_have_attribute("data-rights-state", "pending")
            for selector in (".rx-right", ".rx-narrative", ".rx-fixture"):
                expect(page.locator(selector)).to_have_count(0)
            for page_id in ("rights-compare", "rights-history", "consents"):
                self.go(page, page_id)
                expect(page.locator(".rx-empty")).to_have_attribute("data-rights-state", "pending")

    def test_missing_findings_render_insufficient_evidence_with_coverage(self):
        def only_missing(a):
            a["fixture"] = False
            a["findings"] = [{"id": "missing:" + c, "category": c, "status": "missing", "source_spans": [],
                              "uncertainty": ["No clause recognised."]} for c in a["categories"]]
            a["investor_matrix"], a["interactions"] = [], []
            a["coverage"] = [{"category": c, "state": "expected_document_not_supplied" if i % 2 else "not_found_in_supplied_documents"}
                             for i, c in enumerate(a["categories"])]

        with public_demo() as base, sync_playwright() as p:
            page = self.open(p, base, legal=rights(only_missing))
            self.go(page, "rights")
            expect(page.locator(".rx-empty")).to_have_attribute("data-rights-state", "insufficient")
            expect(page.locator(".rx-empty h2")).to_have_text("Not enough evidence")
            expect(page.locator('.rx-coverage li[data-coverage="expected_document_not_supplied"]').first).to_be_visible()
            expect(page.locator(".rx-right")).to_have_count(0)

    def test_untraceable_statements_are_never_shown_as_confirmed(self):
        with public_demo() as base, sync_playwright() as p:
            page = self.open(p, base, legal=rights(break_evidence))
            self.go(page, "rights")
            expect(page.locator("#content")).not_to_contain_text("Board designation right")
            expect(page.locator(".rx-right", has_text="Financial information rights")).to_have_count(0)
            expect(page.locator('[data-drag-field="approvals"]')).to_contain_text("Not enough traceable evidence")
            expect(page.locator('[data-drag-field="holder_obligations"]')).to_contain_text("Not enough traceable evidence")
            expect(page.locator(".rx-dropped")).to_contain_text("could not be traced")

    def test_unsupported_schema_other_revision_and_stale_hash(self):
        with public_demo() as base, sync_playwright() as p:
            page = self.open(p, base, legal=rights(lambda a: a.update(schema="something.else.v0")))
            self.go(page, "rights")
            expect(page.locator(".rx-empty")).to_have_attribute("data-rights-state", "unavailable")
            page = self.open(p, base, legal=rights(lambda a: a.update(snapshot_id="an-older-snapshot")))
            self.go(page, "rights")
            expect(page.locator(".rx-empty")).to_contain_text("different revision")

            def stale(a):
                finding = next(f for f in a["findings"] if f["id"] == "r-liqpref")
                finding["source_spans"] = [{"document_id": "charter--fixture", "section_id": "4.2", "raw_sha256": "0" * 64}]
                finding["operative_rule"]["evidence"]["raw_sha256"] = "0" * 64

            page = self.open(p, base, legal=rights(stale))
            self.go(page, "rights")
            expect(page.locator(".rx-narrative")).to_be_visible()
            expect(page.locator('.rx-right[data-right-category="economic"]', has_text="Liquidation preference")).to_have_count(0)

    def test_ai_analysis_is_labelled_provisional_and_evidence_checked(self):
        with public_demo() as base, sync_playwright() as p:
            page = self.open(p, base, legal=rights(), consent=contract("consent_analysis"), ai=contract("ai_analysis"),
                             ask=contract("cached_answer"))
            self.go(page, "rights")
            issues = page.locator("#rx-ai-issues").locator("xpath=ancestor::section[1]")
            expect(issues).to_contain_text("AI analysis · provisional · not legal advice")
            expect(issues).to_contain_text("Which threshold governs is not established")
            expect(page.locator('[data-ai-section="ai-rights-1"]')).to_be_visible()
            expect(page.locator("#content")).not_to_contain_text("must be omitted")
            expect(page.locator(".rx-dropped", has_text="AI explanation was left out")).to_be_visible()
            shot(page, "10-ai-issues.png", issues)
            self.go(page, "rights-compare")
            expect(page.locator('[data-ai-section="ai-compare-1"]')).to_be_visible()
            self.go(page, "consents")
            page.locator('[data-rx-action="sale_of_company"]').click()
            expect(page.locator('[data-ai-section="ai-consent-1"]')).to_be_visible()
            self.go(page, "ask")
            page.locator("[data-rx-ask-q]").fill("Who can block a sale?")
            page.locator(".rx-ask-form button[type=submit]").click()
            answer = page.locator(".rx-answer")
            expect(answer).to_contain_text("Cached AI answer")
            expect(answer).to_contain_text("no model was called for this question")
            self.assertEqual(page.errors, [])

    def test_stale_ai_analysis_is_not_shown(self):
        stale = contract("ai_analysis", lambda a: a.update(status="stale"))
        with public_demo() as base, sync_playwright() as p:
            page = self.open(p, base, legal=rights(), ai=stale)
            self.go(page, "rights")
            expect(page.locator(".rx-ai-item")).to_have_count(0)
            expect(page.locator('[data-ai-status="stale"]')).to_contain_text("different set of documents")

    @unittest.skipUnless(GOLDEN_PATH.exists(), "rights analyzer golden output is not on this branch")
    def test_renders_rights_analyzer_golden_output(self):
        golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        docs = [{**d, "title": d["id"], "display_name": d["id"]} for d in golden["documents"]]
        analysis = copy.deepcopy(golden["analysis"])
        analysis.pop("snapshot_id", None)
        with public_demo() as base, sync_playwright() as p:
            page = self.open(p, base, docs=docs, legal=analysis)
            self.go(page, "rights")
            expect(page.locator(".rx-fixture")).to_have_count(0)
            expect(page.locator(".rx-dropped")).to_have_count(0)  # every analyzer statement resolves
            expect(page.locator(".rx-right")).to_have_count(sum(f["status"] != "missing" for f in analysis["findings"]))
            expect(page.locator('.rx-right[data-right-status="disputed"]')).to_have_count(
                sum(f["status"] == "conflicting" for f in analysis["findings"]))
            expect(page.locator(".rx-drag .rx-combination")).to_have_attribute("data-combination", "all_required")
            shot(page, "09-analyzer-output-dashboard.png")
            self.go(page, "rights-compare")
            expect(page.locator(".rx-matrix thead th")).to_have_count(1 + min(4, len(analysis["investors"])))
            drag = page.locator(".rx-matrix tr", has_text="Drag-along obligation")
            expect(drag).not_to_contain_text("Not assessed")
            expect(drag).to_contain_text("Bound by it")
            self.assertEqual(page.errors, [])


if __name__ == "__main__":
    unittest.main()
