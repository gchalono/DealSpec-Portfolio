"""Chromium journeys for the Investor Rights presentation layer.

The rights findings are produced by a separate analysis workstream. Until those
findings are attached to the report, these journeys inject the clearly labelled,
test-only design fixture into the snapshot response; the interface must label it
as a fixture. The pending-state journey uses the unmodified server response.
"""

from __future__ import annotations

import copy
import json
import os
import unittest
from pathlib import Path

from tests.test_public_product_regression import PLAYWRIGHT_AVAILABLE, expect, public_demo, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = json.loads((ROOT / "tests" / "fixtures" / "legal_rights_ui_design_fixture.json").read_text(encoding="utf-8"))
SHOTS = os.environ.get("DEALSPEC_SCREENSHOT_DIR")


def inject(page, mutate=None):
    """Serve the design fixture as the rights findings and add its documents to the snapshot."""
    analysis = copy.deepcopy(FIXTURE["legal_rights"])
    if mutate:
        mutate(analysis)

    def snapshot(route):
        response = route.fetch()
        payload = response.json()
        payload["documents"] = payload["documents"] + copy.deepcopy(FIXTURE["fixture_documents"])
        route.fulfill(response=response, json=payload)

    page.route("**/api/snapshot", snapshot)
    page.route("**/api/legal-rights", lambda route: route.fulfill(status=200, json=analysis))


def shot(page, name, locator=None):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        (locator or page).screenshot(path=str(Path(SHOTS) / name))


def no_horizontal_overflow(page):
    return page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0


@unittest.skipUnless(PLAYWRIGHT_AVAILABLE, "Playwright Python dependency is not installed")
class InvestorRightsBrowserTests(unittest.TestCase):
    def open(self, playwright, base, viewport, mutate=None, fixture=True):
        browser = playwright.chromium.launch()
        page = browser.new_context(viewport=viewport).new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        if fixture:
            inject(page, mutate)
        page.goto(base + "/")
        expect(page.locator('#nav [data-page="rights"]')).to_have_count(1)
        return browser, page, errors

    def test_rights_overview_summary_drag_along_and_view_source(self):
        with public_demo() as base, sync_playwright() as playwright:
            browser, page, errors = self.open(playwright, base, {"width": 1360, "height": 900})
            try:
                nav = [page.locator("#nav .nav-item").nth(i).get_attribute("data-page") for i in range(page.locator("#nav .nav-item").count())]
                self.assertEqual(nav, ["overview", "packet-analysis", "rights", "rights-compare", "documents"])
                page.locator('#nav [data-page="rights"]').click()
                expect(page.locator("h1")).to_have_text("Investor Rights")
                expect(page.locator(".rx-fixture")).to_contain_text("Design fixture")
                expect(page.locator(".rx-assurance")).to_contain_text("not legal advice")
                summary = page.locator(".rx-narrative")
                expect(summary.locator("h2")).to_have_text("Transaction Rights Summary")
                for heading in ("How investor protections are structured", "Who exercises governance rights", "How investors differ", "Principal economic and exit protections", "How side letters modify the standard agreements", "Exceptions, uncertainties and unresolved issues"):
                    expect(summary.get_by_role("heading", name=heading)).to_be_visible()
                # every narrative paragraph is traceable
                for i in range(summary.locator(".rx-para").count()):
                    self.assertGreater(summary.locator(".rx-para").nth(i).locator(".rx-source").count(), 0)
                for cat in ("economic", "governance", "information", "transfer_exit", "side_letter"):
                    self.assertGreater(page.locator(f'.rx-right[data-right-category="{cat}"]').count(), 0, cat)
                drag = page.locator(".rx-drag")
                for label in ("Who can require a sale?", "Whose approval is required?", "Which stockholders must participate?", "Which transactions are covered?", "What must participating stockholders do?", "Important conditions and exceptions", "Supporting contractual provisions"):
                    expect(drag.get_by_role("heading", name=label)).to_be_visible()
                expect(drag.locator('[data-drag-field="approvals"] li')).to_have_count(3)
                # internal identifiers stay out of the default view
                self.assertNotIn("r-liqpref", page.locator("#content").inner_text())
                shot(page, "rights-overview.png")
                shot(page, "rights-summary.png", summary)
                shot(page, "rights-drag-along.png", drag)
                drag.locator('[data-drag-field="covered_transactions"] .rx-source').first.click()
                expect(page.locator("h1")).to_have_text("Document evidence")
                expect(page.locator(".clause.highlight")).to_contain_text("Sale of the Company means")
                self.assertEqual(errors, [])
            finally:
                browser.close()

    def test_investor_comparison_desktop_and_mobile(self):
        with public_demo() as base, sync_playwright() as playwright:
            browser, page, errors = self.open(playwright, base, {"width": 1360, "height": 900})
            try:
                page.locator('#nav [data-page="rights-compare"]').click()
                matrix = page.locator(".rx-matrix")
                expect(matrix.locator("thead th")).to_have_count(4)
                row = matrix.locator("tr", has_text="Board designation right")
                expect(row.locator("td").nth(0)).to_contain_text("Conditional")
                expect(row.locator("td").nth(1)).to_contain_text("Does not receive")
                expect(matrix.locator("tr", has_text="Drag-along obligation").locator("td").first).to_contain_text("Not attributed")
                expect(page.locator(".rx-diffs")).to_contain_text("only Sample Growth Fund LP")
                shot(page, "rights-comparison.png")
            finally:
                browser.close()
            browser, page, errors = self.open(playwright, base, {"width": 390, "height": 844})
            try:
                page.locator("#menu").click()
                page.locator('#nav [data-page="rights-compare"]').click()
                expect(page.locator(".sidebar")).not_to_have_class("sidebar open")
                expect(page.locator(".rx-inv-card").first).to_be_visible()
                expect(page.locator(".rx-matrix-card")).to_be_hidden()
                self.assertTrue(no_horizontal_overflow(page))
                page.locator("#menu").click()
                page.locator('#nav [data-page="rights"]').click()
                expect(page.locator(".rx-drag")).to_be_visible()
                self.assertTrue(no_horizontal_overflow(page))
                shot(page, "rights-mobile.png")
                self.assertEqual(errors, [])
            finally:
                browser.close()

    def test_pending_state_without_rights_findings(self):
        with public_demo() as base, sync_playwright() as playwright:
            browser, page, errors = self.open(playwright, base, {"width": 1280, "height": 850}, fixture=False)
            try:
                page.locator('#nav [data-page="rights"]').click()
                expect(page.locator(".rx-empty")).to_have_attribute("data-rights-state", "pending")
                expect(page.locator(".rx-empty h2")).to_have_text("Rights analysis pending")
                expect(page.locator(".rx-right")).to_have_count(0)
                expect(page.locator(".rx-narrative")).to_have_count(0)
                expect(page.locator(".rx-fixture")).to_have_count(0)
                page.locator('#nav [data-page="rights-compare"]').click()
                expect(page.locator(".rx-empty")).to_have_attribute("data-rights-state", "pending")
                shot(page, "rights-pending.png")
                self.assertEqual(errors, [])
            finally:
                browser.close()

    def test_untraceable_findings_are_omitted_not_presented(self):
        def mutate(analysis):
            findings = {f["id"]: f for f in analysis["findings"]}
            board = findings["r-board"]
            board["source_spans"] = [{"document_id": "not-in-packet", "section_id": "9"}]
            board["operative_rule"]["evidence"] = {"document_id": "not-in-packet", "section_id": "9"}
            info = findings["r-info"]
            bad = {"document_id": "ira--fixture", "section_id": "3.1", "quote": "a quotation that is not in the source"}
            info["source_spans"] = [bad]
            info["operative_rule"]["evidence"] = bad
            for item in findings["r-drag"]["fields"]["drag_along"]["triggering_approvals"]:
                item["evidence"] = [{"document_id": "voting--fixture", "section_id": "99"}]
            findings["r-drag"]["fields"]["drag_along"]["obligations"] = []

        with public_demo() as base, sync_playwright() as playwright:
            browser, page, errors = self.open(playwright, base, {"width": 1280, "height": 850}, mutate=mutate)
            try:
                page.locator('#nav [data-page="rights"]').click()
                content = page.locator("#content")
                expect(content).not_to_contain_text("Board designation right")
                expect(page.locator(".rx-right", has_text="Financial statements")).to_have_count(0)
                expect(page.locator('[data-drag-field="approvals"]')).to_contain_text("Not enough traceable evidence")
                expect(page.locator('[data-drag-field="approvals"] li')).to_have_count(0)
                expect(page.locator('[data-drag-field="holder_obligations"]')).to_contain_text("Not enough traceable evidence")
                expect(page.locator(".rx-dropped")).to_contain_text("could not be traced")
                expect(page.locator(".rx-narrative")).to_contain_text("left out because their source evidence could not be located")
                shot(page, "rights-missing-evidence.png")
                self.assertEqual(errors, [])
            finally:
                browser.close()

    def test_unsupported_schema_is_not_rendered(self):
        def mutate(analysis):
            analysis["schema"] = "something.else.v0"

        with public_demo() as base, sync_playwright() as playwright:
            browser, page, errors = self.open(playwright, base, {"width": 1280, "height": 850}, mutate=mutate)
            try:
                page.locator('#nav [data-page="rights"]').click()
                expect(page.locator(".rx-empty")).to_have_attribute("data-rights-state", "unavailable")
                expect(page.locator(".rx-right")).to_have_count(0)
            finally:
                browser.close()

    def test_findings_from_another_revision_are_not_rendered(self):
        def other_snapshot(analysis):
            analysis["snapshot_id"] = "an-older-snapshot"

        def stale_hash(analysis):
            finding = next(f for f in analysis["findings"] if f["id"] == "r-liqpref")
            finding["source_spans"] = [{"document_id": "charter--fixture", "section_id": "4.2", "raw_sha256": "0" * 64}]
            finding["operative_rule"]["evidence"]["raw_sha256"] = "0" * 64

        with public_demo() as base, sync_playwright() as playwright:
            browser, page, errors = self.open(playwright, base, {"width": 1280, "height": 850}, mutate=other_snapshot)
            try:
                page.locator('#nav [data-page="rights"]').click()
                expect(page.locator(".rx-empty")).to_have_attribute("data-rights-state", "unavailable")
                expect(page.locator(".rx-empty")).to_contain_text("different revision")
            finally:
                browser.close()
            browser, page, errors = self.open(playwright, base, {"width": 1280, "height": 850}, mutate=stale_hash)
            try:
                page.locator('#nav [data-page="rights"]').click()
                expect(page.locator(".rx-narrative")).to_be_visible()
                expect(page.locator(".rx-right", has_text="Non-participating liquidation preference")).to_have_count(0)
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
