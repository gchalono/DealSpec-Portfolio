from __future__ import annotations

import socket
import subprocess
import sys
import time
import unittest
import os
import json
from urllib.parse import urlparse
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

ROOT=Path(__file__).resolve().parents[1]
SCREENSHOT_DIR=os.environ.get("DEALSPEC_SCREENSHOT_DIR")


def capture(page, name):
    if SCREENSHOT_DIR:
        destination=Path(SCREENSHOT_DIR)
        destination.mkdir(parents=True,exist_ok=True)
        page.screenshot(path=str(destination/name),full_page=True)


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        return sock.getsockname()[1]


class PublicSandboxBrowserTests(unittest.TestCase):
    def test_isolated_preloaded_review_report_and_source_revision(self):
        public_url=os.environ.get("DEALSPEC_PUBLIC_URL")
        process=None
        if public_url:
            parsed=urlparse(public_url)
            if parsed.scheme!="https" or not parsed.netloc or parsed.path not in {"","/"} or parsed.username or parsed.password:
                self.fail("DEALSPEC_PUBLIC_URL must be a bare public HTTPS origin")
            base=public_url.rstrip("/")
        else:
            port=free_port()
            process=subprocess.Popen([sys.executable,"-m","dealspec.vertical.server","--public-demo","--port",str(port)],cwd=ROOT,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            base=f"http://127.0.0.1:{port}"
        try:
            ready=False
            for _ in range(100):
                if process is not None and process.poll() is not None:raise AssertionError("public demo server exited")
                try:
                    with urlopen(base+"/health",timeout=2) as response:
                        payload=json.loads(response.read().decode())
                        if response.status==200 and payload.get("mode")=="public-synthetic-demo":ready=True;break
                except Exception:time.sleep(.1)
            self.assertTrue(ready,"public demo health check did not become ready")
            with sync_playwright() as p:
                browser=p.chromium.launch()
                first=browser.new_context(viewport={"width":1280,"height":850})
                second=browser.new_context(viewport={"width":390,"height":844})
                page=first.new_page();page.goto(base+"/")
                expect(page.locator('meta[name="dealspec-public-demo"]')).to_have_attribute("content","true")
                expect(page.locator("#mode-label")).to_have_text("Fictional source")
                self.assertEqual(page.locator("#packet").count(),0)
                capture(page,"01-landing.png")
                denied=page.evaluate("fetch('/api/ingest',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({documents:{}})}).then(r=>r.status)")
                self.assertEqual(denied,403)
                page.locator("#open-search").click()
                page.locator("#command-input").fill("Documents")
                page.locator("#command-input").press("Enter")
                expect(page.locator("#crumb")).to_have_text("Documents")
                page.locator('#nav [data-page="overview"]').click()
                page.get_by_role("button",name="Explore Example Deal").click()
                expect(page.locator("h2").filter(has_text="Fictional schedule candidates")).to_be_visible()
                expect(page.locator(".schedule-decision")).to_have_count(20)
                capture(page,"02-review-workspace.png")
                first_decision=page.locator(".schedule-decision").first
                first_decision.select_option("accepted")
                expect(page.locator("#original-source-evidence")).to_contain_text("Original source evidence")
                expect(page.locator("#original-source-evidence")).to_have_attribute("data-candidate-id",first_decision.get_attribute("data-id"))
                capture(page,"03-evidence-inspector.png")
                page.locator('[data-source-candidate]').first.click()
                expect(page.locator("#original-source-evidence")).to_contain_text("Original source evidence")
                for decision in page.locator(".schedule-decision").all():decision.select_option("accepted")
                page.locator("#run-provisional-schedule").click()
                expect(page.locator("#provisional-schedule-status")).to_contain_text("Calculation not saved")
                from scripts.demo_synthetic_financing import scope_binding,select_candidate
                for row,shares,cash in (("initial","4,000,000","5,000,000"),("milestone","2,000,000","2,500,000")):
                    if row=="milestone":page.locator(".schedule-map details").nth(1).locator("summary").click()
                    select_candidate(page,row,"price","1.25")
                    if row=="initial":
                        selected=page.locator('.schedule-term[data-row="initial"][data-key="price"]').input_value()
                        expect(page.locator("#original-source-evidence")).to_have_attribute("data-candidate-id",selected)
                    select_candidate(page,row,"shares",shares);select_candidate(page,row,"cash",cash)
                    for key,value in (("issuer","Larkspur Robotics, Inc."),("investor","Cobalt Ridge Ventures III, L.P."),("security_class","Series A Preferred Stock"),("financing_round","Series A"),("closing_tranche","Initial Closing" if row=="initial" else "Milestone Closing")):
                        scope_binding(page,row,key,value)
                    page.locator(f'.schedule-assumptions[data-key="{row}"]').fill("Fictional scheduled arithmetic only; no completed transaction inferred.")
                with page.expect_response(lambda r:r.url.endswith("/api/provisional-schedule-analysis") and r.request.method=="POST") as calculated:
                    page.locator("#run-provisional-schedule").click()
                self.assertTrue(calculated.value.ok,calculated.value.text())
                expect(page.locator("#provisional-schedule-result")).to_contain_text("= 5000000")
                expect(page.locator("#provisional-schedule-result")).to_contain_text("not verified")
                expect(page.locator("#provisional-schedule-result")).to_contain_text("4000000 shares × 1.25 per share")
                capture(page,"04-calculation-result.png")
                with page.expect_popup() as popup:page.locator("#provisional-schedule-report").click()
                report=popup.value
                expect(report.locator("body")).to_contain_text("CURRENT PROVISIONAL RESULT")
                expect(report.locator("body")).to_contain_text("Larkspur Robotics")
                capture(report,"05-provisional-report.png")
                report.close()
                # A separate cookie jar cannot see this browser's saved schedule.
                other=second.new_page();other.goto(base+"/")
                expect(other.locator("#mode-label")).to_have_text("Fictional source")
                status=other.evaluate("fetch('/api/provisional-schedule-analysis').then(r=>r.status)")
                self.assertEqual(status,404)
                other.locator("#menu").click()
                expect(other.locator('#nav [data-page="documents"]')).to_be_visible()
                other.locator('#nav [data-page="packet-analysis"]').click()
                expect(other.locator("h2").filter(has_text="Fictional schedule candidates")).to_be_visible()
                capture(other,"06-mobile-review-workspace.png")
                width=other.evaluate("document.documentElement.scrollWidth")
                overflow=other.evaluate("Array.from(document.querySelectorAll('body *')).map(e=>({tag:e.tagName,id:e.id,cls:e.className,text:(e.innerText||'').slice(0,100),right:Math.round(e.getBoundingClientRect().right),width:Math.round(e.getBoundingClientRect().width),scroll:e.scrollWidth,client:e.clientWidth,css:getComputedStyle(e).overflowX})).filter(x=>x.scroll>x.client+10).slice(0,30)")
                metrics=other.evaluate("({innerWidth,client:document.documentElement.clientWidth,html:document.documentElement.getBoundingClientRect().width,body:document.body.getBoundingClientRect().width,bodyScroll:document.body.scrollWidth,meta:document.querySelector('meta[name=viewport]')?.content})")
                self.assertLessEqual(width,390,repr((metrics,overflow)))
                page.locator('#nav [data-page="overview"]').click()
                page.locator("#revise-demo-source").click()
                # Wait for the revision round trip (the whole packet is re-ingested) before navigating.
                expect(page.locator(".toast")).to_contain_text("Synthetic source revised",timeout=15000)
                page.locator('#nav [data-page="packet-analysis"]').click()
                expect(page.locator("#provisional-schedule-result")).to_contain_text("Historical after source revision",timeout=5000)
                capture(page,"07-historical-after-revision.png")
                browser.close()
        finally:
            if process is not None:
                process.terminate()
                try:process.wait(timeout=10)
                except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)


if __name__=="__main__":unittest.main()
