"""Independent Playwright regressions for the public DealSpec product candidate."""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from urllib.request import urlopen

try:
    from playwright.sync_api import expect, sync_playwright
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    expect = None
    sync_playwright = None
    PLAYWRIGHT_AVAILABLE = False


ROOT = Path(__file__).resolve().parents[1]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextmanager
def public_demo():
    port = free_port()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "dealspec.vertical.server",
            "--public-demo",
            "--port",
            str(port),
        ],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        ready = False
        for _ in range(100):
            if process.poll() is not None:
                raise AssertionError("public demo server exited")
            try:
                with urlopen(base + "/health", timeout=2) as response:
                    payload = json.loads(response.read().decode())
                    ready = response.status == 200 and payload.get("mode") == "public-synthetic-demo"
                    if ready:
                        break
            except Exception:
                time.sleep(0.1)
        if not ready:
            raise AssertionError("public demo health check did not become ready")
        yield base
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


@unittest.skipUnless(PLAYWRIGHT_AVAILABLE, "Playwright Python dependency is not installed")
class PublicProductRegressionTests(unittest.TestCase):
    def test_landing_page_navigation_and_synthetic_disclosure(self):
        with public_demo() as base:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                context = browser.new_context(viewport={"width": 1280, "height": 850})
                page = context.new_page()
                try:
                    page.goto(base + "/")
                    expect(page.locator("#mode-label")).to_have_text("Fictional source")
                    expect(page.locator("h1")).to_contain_text("Example Co")
                    expect(page.locator(".welcome-lede")).to_contain_text(
                        "One financing round appears in the supplied documents"
                    )
                    expect(page.locator(".welcome-note")).to_contain_text(
                        "Nothing here establishes payment, issuance, closing, or legal advice"
                    )
                    page.get_by_role("button", name="Review Purchase Terms").click()
                    expect(page.locator("h1")).to_contain_text(
                        "Review Purchase Terms"
                    )
                    expect(page.locator("#footer-scope")).to_contain_text(
                        "Fictional public demo"
                    )
                finally:
                    browser.close()

    def test_financing_review_table_exposes_candidates_and_not_verified_status(self):
        with public_demo() as base:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                context = browser.new_context(viewport={"width": 1280, "height": 850})
                page = context.new_page()
                try:
                    page.goto(base + "/")
                    page.locator('#nav [data-page="packet-analysis"]').click()
                    expect(
                        page.locator("h2").filter(
                            has_text="Transaction Overview"
                        )
                    ).to_be_visible()
                    self.assertEqual(page.locator(".schedule-decision").count(), 20)
                    expect(page.locator(".schedule-assumptions").first).to_be_visible()
                    expect(page.locator(".schedule-review")).to_contain_text(
                        "Not yet verified"
                    )
                    expect(page.locator("#provisional-schedule-result")).to_be_empty()
                finally:
                    browser.close()

    def test_evidence_inspector_updates_for_a_different_candidate(self):
        with public_demo() as base:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                context = browser.new_context(viewport={"width": 1280, "height": 850})
                page = context.new_page()
                try:
                    page.goto(base + "/")
                    page.locator('#nav [data-page="packet-analysis"]').click()
                    candidates = page.locator("[data-source-candidate]")
                    self.assertGreaterEqual(candidates.count(), 2)
                    candidates.nth(0).click()
                    expect(page.locator("#original-source-evidence")).to_contain_text(
                        "Original source evidence"
                    )
                    self.assertEqual(
                        page.locator("#original-source-evidence").get_attribute(
                            "data-candidate-id"
                        ),
                        candidates.nth(0).get_attribute("data-source-candidate"),
                    )
                    first = page.locator("#original-source-evidence").inner_text()
                    candidates.nth(1).click()
                    expect(page.locator("#original-source-evidence")).to_contain_text(
                        "Original source evidence"
                    )
                    self.assertEqual(
                        page.locator("#original-source-evidence").get_attribute(
                            "data-candidate-id"
                        ),
                        candidates.nth(1).get_attribute("data-source-candidate"),
                    )
                    second = page.locator("#original-source-evidence").inner_text()
                    self.assertNotEqual(first, second)
                finally:
                    browser.close()

    def test_missing_evidence_is_not_presented_as_verified(self):
        with public_demo() as base:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                context = browser.new_context(viewport={"width": 1280, "height": 850})
                page = context.new_page()
                try:
                    page.goto(base + "/")
                    page.locator('#nav [data-page="packet-analysis"]').click()
                    page.locator("#run-provisional-schedule").click()
                    status = page.locator("#provisional-schedule-status")
                    expect(status).to_contain_text("Calculation not saved")
                    expect(status).to_contain_text("Select a Price value")
                    expect(page.locator("#provisional-schedule-result")).to_be_empty()
                finally:
                    browser.close()

    def test_mobile_layout_has_no_horizontal_page_overflow(self):
        with public_demo() as base:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                context = browser.new_context(viewport={"width": 390, "height": 844})
                page = context.new_page()
                try:
                    page.goto(base + "/")
                    expect(page.locator("#mode-label")).to_have_text("Fictional source")
                    page.locator("#menu").click()
                    expect(page.locator(".sidebar")).to_have_class(
                        "sidebar open"
                    )
                    expect(page.locator("#menu")).to_have_attribute(
                        "aria-expanded", "true"
                    )
                    page.locator('#nav [data-page="packet-analysis"]').click()
                    width = page.evaluate(
                        "document.documentElement.scrollWidth"
                    )
                    self.assertLessEqual(width, 390)
                    overflow = page.evaluate(
                        "Array.from(document.querySelectorAll('body *')).filter(e=>"
                        "(e.scrollWidth>e.clientWidth+10)&&(getComputedStyle(e).overflowX==='visible'))"
                        ".map(e=>e.className).slice(0,20)"
                    )
                    self.assertEqual(overflow, [])
                finally:
                    browser.close()

    def test_mobile_keyboard_can_open_and_close_navigation(self):
        with public_demo() as base:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                context = browser.new_context(viewport={"width": 390, "height": 844})
                page = context.new_page()
                try:
                    page.goto(base + "/")
                    menu = page.locator("#menu")
                    menu.focus()
                    page.keyboard.press("Enter")
                    expect(page.locator(".sidebar")).to_have_class(
                        "sidebar open"
                    )
                    expect(menu).to_have_attribute("aria-expanded", "true")
                    page.keyboard.press("Escape")
                    expect(page.locator(".sidebar")).not_to_have_class(
                        "sidebar open"
                    )
                    expect(menu).to_have_attribute("aria-expanded", "false")
                    expect(menu).to_be_focused()
                    page.keyboard.press("Enter")
                    expect(page.locator(".sidebar")).to_have_class(
                        "sidebar open"
                    )
                    page.locator("#close-nav").click()
                    expect(page.locator(".sidebar")).not_to_have_class(
                        "sidebar open"
                    )
                    expect(menu).to_have_attribute("aria-expanded", "false")
                    menu.focus()
                    page.keyboard.press("Enter")
                    expect(page.locator(".sidebar")).to_have_class(
                        "sidebar open"
                    )
                    packet = page.locator(
                        '#nav [data-page="packet-analysis"]'
                    )
                    expect(packet).to_be_visible()
                    packet.focus()
                    page.keyboard.press("Enter")
                    expect(page.locator(".sidebar")).not_to_have_class(
                        "sidebar open"
                    )
                    expect(menu).to_have_attribute("aria-expanded", "false")
                    expect(page.locator("h1")).to_contain_text(
                        "Review Purchase Terms"
                    )
                finally:
                    browser.close()

    def test_unauthenticated_session_cannot_read_saved_schedule(self):
        with public_demo() as base:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                first = browser.new_context(viewport={"width": 1280, "height": 850})
                second = browser.new_context(viewport={"width": 1280, "height": 850})
                try:
                    first_page = first.new_page()
                    response = first_page.goto(
                        base + "/api/provisional-schedule-analysis"
                    )
                    self.assertIsNotNone(response)
                    self.assertEqual(response.status, 403)
                    second_page = second.new_page()
                    second_response = second_page.goto(
                        base + "/api/provisional-schedule-analysis"
                    )
                    self.assertIsNotNone(second_response)
                    self.assertEqual(second_response.status, 403)
                finally:
                    browser.close()

    def test_source_revision_marks_saved_schedule_historical(self):
        with public_demo() as base:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                context = browser.new_context(viewport={"width": 1280, "height": 850})
                page = context.new_page()
                try:
                    page.goto(base + "/")
                    page.get_by_role("button", name="Review Purchase Terms").click()
                    from scripts.demo_synthetic_financing import scope_binding, select_candidate
                    for decision in page.locator(".schedule-decision").all():
                        decision.select_option("accepted")
                    for row, shares, cash in (("initial", "4,000,000", "5,000,000"), ("milestone", "2,000,000", "2,500,000")):
                        if row == "milestone":
                            page.locator(".schedule-map details").nth(1).locator("summary").click()
                        select_candidate(page, row, "price", "1.25")
                        select_candidate(page, row, "shares", shares)
                        select_candidate(page, row, "cash", cash)
                        for key, value in (
                            ("issuer", "Larkspur Robotics, Inc."),
                            ("investor", "Cobalt Ridge Ventures III, L.P."),
                            ("security_class", "Series A Preferred Stock"),
                            ("financing_round", "Series A"),
                            ("closing_tranche", "Initial Closing" if row == "initial" else "Milestone Closing"),
                        ):
                            scope_binding(page, row, key, value)
                        page.locator(f'.schedule-assumptions[data-key="{row}"]').fill(
                            "Fictional scheduled arithmetic only; no completed transaction inferred."
                        )
                    page.locator("#run-provisional-schedule").click()
                    expect(page.locator("#provisional-schedule-result")).to_contain_text(
                        "= 5000000", timeout=10000
                    )
                    page.locator('#nav [data-page="overview"]').click()
                    page.locator("#revise-demo-source").click()
                    # Wait for the revision round trip (the whole packet is re-ingested) before navigating.
                    expect(page.locator(".toast")).to_contain_text("Synthetic source revised", timeout=15000)
                    page.locator('#nav [data-page="packet-analysis"]').click()
                    expect(page.locator("#provisional-schedule-result")).to_contain_text(
                        "Historical after source revision",
                        timeout=5000,
                    )
                finally:
                    browser.close()


class PublicProductStaticRegressions(unittest.TestCase):
    def test_public_landing_shell_is_accessible_and_synthetic(self):
        html = (ROOT / "dealspec" / "vertical" / "static" / "index.html").read_text(
            encoding="utf-8"
        )
        self.assertIn('href="#content"', html)
        self.assertIn('aria-label="Workspace navigation"', html)
        self.assertIn('aria-label="Toggle navigation"', html)
        self.assertIn('aria-label="Search workspace"', html)
        self.assertIn('viewport', html)

    def test_public_demo_disclosures_are_present_in_frontend_code(self):
        app_js = (
            ROOT / "dealspec" / "vertical" / "static" / "app.js"
        ).read_text(encoding="utf-8")
        self.assertIn("Fictional public demo", app_js)
        self.assertIn("no payment, issuance, closing, or legal conclusion", app_js)
        self.assertIn("not verified", app_js)
        self.assertIn("No source available", app_js)

    def test_financing_review_ui_never_lists_uploaded_waterfall_as_available(self):
        app_js = (
            ROOT / "dealspec" / "vertical" / "static" / "app.js"
        ).read_text(encoding="utf-8")
        self.assertIn("unavailable in this release", app_js)
        self.assertNotIn("fin-waterfall-json", app_js)

    def test_evidence_inspector_and_status_copy_are_implemented(self):
        # The purchase review (including the source inspector) ships as its own
        # static module alongside app.js; check the served front-end code.
        static = ROOT / "dealspec" / "vertical" / "static"
        app_js = "\n".join(
            (static / name).read_text(encoding="utf-8")
            for name in ("app.js", "purchase_review.js")
        )
        self.assertIn("original-source-evidence", app_js)
        self.assertIn("Original source evidence", app_js)
        self.assertIn("Provisional", app_js)
        self.assertIn("not verified", app_js)

    def test_mobile_and_keyboard_accessibility_contract_is_present(self):
        css = (
            ROOT / "dealspec" / "vertical" / "static" / "style.css"
        ).read_text(encoding="utf-8")
        self.assertIn("@media(max-width:900px)", css)
        self.assertIn("@media(max-width:480px)", css)
        self.assertIn("button:focus-visible", css)
        self.assertIn("a:focus-visible", css)
        html = (
            ROOT / "dealspec" / "vertical" / "static" / "index.html"
        ).read_text(encoding="utf-8")
        self.assertIn('tabindex="-1"', html)
        self.assertIn('aria-label="Close navigation"', html)

    def test_live_public_routes_and_static_assets_are_served(self):
        with public_demo() as base:
            for path in ("/", "/app.js", "/style.css", "/purchase_review.js", "/purchase_review.css", "/shell.js", "/shell.css", "/health"):
                with self.subTest(path=path):
                    with urlopen(base + path, timeout=5) as response:
                        self.assertEqual(response.status, 200)
                        self.assertTrue(response.read())


if __name__ == "__main__":
    unittest.main()
