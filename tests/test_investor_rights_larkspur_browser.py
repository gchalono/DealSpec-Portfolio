"""End-to-end legal views against the canonical Larkspur packet and the cached AI analysis.

Runs only when the served packet has an available cached AI analysis, i.e. once the
documents (Claude 2), analysis backend (Claude 3) and this interface are combined.
No route is intercepted and no model is called: Ask uses the stored answers.
"""

from __future__ import annotations

import json
import os
import re
import unittest
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

from tests.test_public_product_regression import PLAYWRIGHT_AVAILABLE, public_demo, sync_playwright

SHOTS = os.environ.get("DEALSPEC_SCREENSHOT_DIR")
RAW_ID = re.compile(r"canonical-html|canonical-text|\b[a-z][a-z0-9-]*:\d[\w.]*:[a-z_]+\b")
PAGES = ("rights", "rights-compare", "rights-history", "consents")


def ai_available(base):
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
    opener.open(base + "/api/snapshot", timeout=30).read()
    try:
        body = json.loads(opener.open(base + "/api/ai-legal-analysis", timeout=30).read())
    except Exception:
        return False
    return body.get("schema") == "dealspec-ai-legal-analysis-0.1" and body.get("status") == "available"


@unittest.skipUnless(PLAYWRIGHT_AVAILABLE, "Playwright Python dependency is not installed")
class LarkspurLegalViewsTests(unittest.TestCase):
    def test_legal_views_on_larkspur(self):
        with public_demo() as base:
            if not ai_available(base):
                self.skipTest("cached Larkspur AI analysis is not served on this branch")
            with sync_playwright() as p:
                browser = p.chromium.launch()
                for viewport, tag in (({"width": 1360, "height": 900}, "desktop"), ({"width": 390, "height": 844}, "mobile")):
                    page = browser.new_context(viewport=viewport).new_page()
                    errors = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.goto(base + "/")
                    page.wait_for_selector('#nav [data-page="rights"]', state="attached")

                    def go(page_id):
                        if tag == "mobile":
                            page.locator("#menu").click()
                        page.locator(f'#nav [data-page="{page_id}"]').click()
                        page.wait_for_selector(".rx-ask-form" if page_id == "ask" else ".rx-ai-item, .rx-empty", timeout=20000)
                        page.wait_for_timeout(1500)  # clause labels load from the document view

                    for page_id in PAGES:
                        go(page_id)
                        chips = page.locator(".rx-source").all_inner_texts()
                        self.assertTrue(chips, (tag, page_id))
                        self.assertFalse([c for c in chips if RAW_ID.search(c)], (tag, page_id))
                        text = page.locator("#content").inner_text()
                        self.assertIsNone(RAW_ID.search(text), (tag, page_id))
                        self.assertIn("AI analysis · provisional · not legal advice", text)
                        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth"), 0)
                        if SHOTS:
                            Path(SHOTS).mkdir(parents=True, exist_ok=True)
                            page.screenshot(path=str(Path(SHOTS) / f"larkspur-{tag}-{page_id}.png"))

                    go("ask")
                    prepared = page.locator('[data-rx-cached="1"]')
                    self.assertGreater(prepared.count(), 0)
                    prepared.first.click()
                    page.wait_for_selector(".rx-answer[data-ask-state]", timeout=20000)
                    answer = page.locator(".rx-answer").inner_text()
                    self.assertIn("Cached AI answer", answer)
                    self.assertIn("no model was called", answer)
                    # Cached citations whose quote runs past its starting section resolve by exact span.
                    self.assertNotIn("omitted", answer)
                    self.assertGreater(page.locator(".rx-answer .rx-source").count(), 0)

                    go("rights")
                    page.locator(".rx-ai .rx-source").first.click()
                    page.wait_for_timeout(1500)
                    # The documents viewer highlights the cited passage (mark.doc-cite).
                    self.assertEqual(page.locator("#crumb").inner_text(), "Documents")
                    self.assertGreater(page.locator("mark.doc-cite").count(), 0)
                    self.assertEqual(errors, [], tag)
                browser.close()


if __name__ == "__main__":
    unittest.main()
