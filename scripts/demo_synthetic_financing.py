"""Run the public-safe synthetic DealSpec browser demo using ordinary UI controls."""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
import os
import socket
import subprocess
import sys
import time

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
DOCUMENT = ROOT / "examples" / "synthetic_financing" / "synthetic_spa.html"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def start_server(database: Path, port: int) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-m", "dealspec.vertical.server",
         "--db", str(database), "--port", str(port)],
        cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def wait_ready(port: int, process: subprocess.Popen) -> None:
    url = f"http://127.0.0.1:{port}/"
    for _ in range(100):
        if process.poll() is not None:
            raise RuntimeError("DealSpec server exited before becoming ready")
        try:
            with urlopen(url, timeout=0.5):
                return
        except Exception:
            time.sleep(0.1)
    raise TimeoutError("DealSpec server did not become ready")


def scope_binding(page, row: str, key: str, value: str) -> None:
    field = page.locator(
        f'.schedule-scope-value[data-row="{row}"][data-key="{key}"]'
    )
    field.fill(value)
    page.locator(f'button[data-scope-search="{row}|{key}"]').click()
    options = page.locator(
        f'.schedule-scope-ref[data-row="{row}"][data-key="{key}"] option'
    )
    expect(page.locator(
        f'.schedule-scope-matches[data-row="{row}"][data-key="{key}"]'
    )).to_contain_text("Found", timeout=5000)
    assert options.count() > 1
    page.locator(
        f'.schedule-scope-ref[data-row="{row}"][data-key="{key}"]'
    ).select_option(index=options.count() - 1)
    page.locator(
        f'.schedule-scope-rationale[data-row="{row}"][data-key="{key}"]'
    ).fill("Fictional demo: selected the exact mapped source occurrence.")


def select_candidate(page, row: str, key: str, value: str) -> None:
    selector = f'.schedule-term[data-row="{row}"][data-key="{key}"]'
    options = page.locator(selector + " option").all()
    normalized = value.replace(",", "").replace("$", "")
    matches = [
        option.get_attribute("value") for option in options
        if option.get_attribute("value")
        and normalized in (option.text_content() or "").replace(",", "").replace("$", "")
    ]
    if not matches:
        raise AssertionError(f"No {key} candidate for {value}; options=" +
                             repr([option.text_content() for option in options]))
    match = matches[0]
    page.locator(selector).select_option(match)


def map_purchase_rows(page, *, issuer: str, security_class: str, financing_round: str) -> list:
    """Fill every buyer/closing row of the purchase review from the agreement text.

    Each row's buyer and closing come from its own heading; values are chosen by
    buyer name and every scope detail is bound to exact source text.
    Returns the [(row, title)] list that was mapped.
    """
    rows = page.locator("details.pr-closing").evaluate_all(
        "n=>n.map(x=>[x.id.slice('pr-closing-'.length),x.querySelector('summary span')?.textContent||''])"
    )
    for row, title in rows:
        details = page.locator(f"#pr-closing-{row}")
        if not details.evaluate("e=>e.open"):
            details.locator("summary").click()
        buyer = title.split(" — ", 1)[1].split(" · ")[0]
        closing = "Milestone Closing" if "Milestone" in title else "Initial Closing"
        select_candidate(page, row, "price", page.locator(
            f'.schedule-term[data-row="{row}"][data-key="price"] option').nth(1).text_content().split(" ")[0])
        select_candidate(page, row, "shares", buyer)
        select_candidate(page, row, "cash", buyer)
        for key, value in (("issuer", issuer), ("investor", buyer), ("security_class", security_class),
                           ("financing_round", financing_round), ("closing_tranche", closing)):
            scope_binding(page, row, key, value)
        page.locator(f'.schedule-assumptions[data-key="{row}"]').fill(
            "Fictional scheduled arithmetic only; no completed transaction inferred.")
    return rows


def main() -> None:
    if not DOCUMENT.is_file():
        raise FileNotFoundError(DOCUMENT)
    artifacts = ROOT / "artifacts"
    artifacts.mkdir(exist_ok=True)
    port = free_port()
    with TemporaryDirectory(prefix="dealspec-synthetic-") as temp:
        database = Path(temp) / "workspace.sqlite3"
        process = start_server(database, port)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            context = browser.new_context(
                viewport={"width": 1440, "height": 900},
                record_video_dir=str(artifacts),
                record_video_size={"width": 1440, "height": 900},
            )
            page = context.new_page()
            try:
                wait_ready(port, process)
                base = f"http://127.0.0.1:{port}"
                with page.expect_response(lambda response: response.url.endswith("/api/snapshot")):
                    page.goto(base)
                page.locator("#packet-mode").select_option("real")
                expect(page.locator("#packet-mode")).to_have_value("real")
                page.locator("#packet").set_input_files({
                    "name": "spa--demo.html", "mimeType": "text/html",
                    "buffer": DOCUMENT.read_bytes(),
                })
                with page.expect_response(lambda response: response.url.endswith("/api/ingest")) as ingest:
                    page.locator("#ingest").click()
                assert ingest.value.ok, ingest.value.text()
                page.wait_for_timeout(8000)
                page.locator('#nav [data-page="packet-analysis"]').click()
                expect(page.locator("h2").filter(
                    has_text="Transaction Overview"
                )).to_be_visible()
                expect(page.locator(".schedule-decision")).to_have_count(5)
                page.locator('[data-source-candidate]').first.click()
                expect(page.locator("#original-source-evidence")).to_contain_text("Original source evidence")
                page.locator("#original-source-evidence").screenshot(path=str(artifacts / "source-evidence.png"))
                page.wait_for_timeout(8000)
                for decision in page.locator(".schedule-decision").all():
                    decision.select_option("accepted")
                for row, share_value, cash_value in (
                    ("initial", "10", "20"), ("milestone", "5", "10")
                ):
                    if row == "milestone":
                        page.locator("details").nth(1).locator("summary").click()
                    select_candidate(page, row, "price", "2.01")
                    select_candidate(page, row, "shares", share_value)
                    select_candidate(page, row, "cash", cash_value)
                    for key, value in (
                        ("issuer", "Example Co"),
                        ("investor", "Demo Buyer, Inc."),
                        ("security_class", "Series A-2 Preferred Stock"),
                        ("financing_round", "Series A-2"),
                        ("closing_tranche", "Initial Closing" if row == "initial"
                         else "Milestone Closing"),
                    ):
                        scope_binding(page, row, key, value)
                    assumption = (
                        "Fictional schedule only; no payment or closing inferred."
                        if row == "initial" else
                        "Conditional scenario only; reuse the USD 2.01 initial price as an explicit assumption. Milestone satisfaction is unknown."
                    )
                    page.locator(
                        f'.schedule-assumptions[data-key="{row}"]'
                    ).fill(assumption)
                page.locator(".schedule-decision").first.scroll_into_view_if_needed()
                page.screenshot(path=str(artifacts / "review-candidates.png"))
                with page.expect_response(
                    lambda r: r.url.endswith("/api/provisional-schedule-analysis")
                    and r.request.method == "POST"
                ) as analysis:
                    page.locator("#run-provisional-schedule").click()
                assert analysis.value.ok, analysis.value.text()
                result = analysis.value.json()
                page.wait_for_timeout(8000)
                rows = result["result"]["rows"]
                assert len(rows) == 2
                assert rows[0]["calculation"]["calculated_consideration"] == "20.1"
                assert rows[0]["calculation"]["difference_calculated_minus_stated"] == "0.1"
                assert rows[1]["calculation"]["calculated_consideration"] == "10.05"
                assert rows[1]["calculation"]["difference_calculated_minus_stated"] == "0.05"
                expect(page.locator("#provisional-schedule-result")).to_contain_text(
                    "not verified"
                )
                page.locator("#provisional-schedule-result").screenshot(path=str(artifacts / "calculation.png"))
                with page.expect_popup() as report_popup:
                    page.locator("#provisional-schedule-report").click()
                report = report_popup.value
                expect(report.locator("body")).to_contain_text(
                    "CURRENT PROVISIONAL RESULT"
                )
                expect(report.locator("body")).to_contain_text("source")
                (artifacts / "synthetic-report.html").write_text(
                    report.content(), encoding="utf-8"
                )
                report.screenshot(path=str(artifacts / "report.png"), full_page=True)
                report.close()
                page.wait_for_timeout(8000)

                process.terminate()
                process.wait(timeout=10)
                process = start_server(database, port)
                wait_ready(port, process)
                page.reload()
                page.locator('#nav [data-page="packet-analysis"]').click()
                expect(page.locator("#provisional-schedule-result")).to_contain_text(
                    "current provisional"
                )
                page.locator("#provisional-schedule-result").screenshot(
                    path=str(artifacts / "reopened-after-restart.png"))
                page.wait_for_timeout(8000)

                changed = DOCUMENT.read_text(encoding="utf-8") + "\n"
                page.locator('#nav [data-page="overview"]').click()
                page.locator("#packet-mode").select_option("real")
                page.locator("#packet").set_input_files({
                    "name": "spa--example-agreement.html",
                    "mimeType": "text/html",
                    "buffer": changed.encode(),
                })
                with page.expect_response(lambda r: r.url.endswith("/api/ingest")) as changed_ingest:
                    page.locator("#ingest").click()
                assert changed_ingest.value.ok, changed_ingest.value.text()
                page.locator('#nav [data-page="packet-analysis"]').click()
                expect(page.locator("#provisional-schedule-result")).to_contain_text(
                    "historical"
                )
                page.locator("#provisional-schedule-result").screenshot(
                    path=str(artifacts / "invalidated-after-revision.png"))
                page.wait_for_timeout(8000)
                print("Synthetic visible-control demo passed.")
                print("Initial: USD 20.10 vs USD 20.00 (difference +USD 0.10).")
                print("Milestone: USD 10.05 vs USD 10.00 (difference +USD 0.05), conditional on the explicit same-price assumption.")
                print(f"Artifacts: {artifacts}")
            finally:
                page_video = page.video
                context.close()
                if page_video:
                    print(f"Recorded browser video: {page_video.path()}")
                browser.close()
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=10)


if __name__ == "__main__":
    main()
