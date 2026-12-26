"""Non-browser contract checks for the Investor Rights presentation layer."""

from __future__ import annotations

import http.client
import json
import threading
import unittest
from pathlib import Path

from dealspec.vertical.server import DealSpecHTTPServer, PublicDemoWorkspaceRouter, handler

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "dealspec" / "vertical" / "static"
FIXTURE = ROOT / "tests" / "fixtures" / "legal_rights_ui_design_fixture.json"
CONTRACTS = ROOT / "tests" / "fixtures" / "legal_rights_ui_contract_fixtures.json"


class InvestorRightsStaticContractTests(unittest.TestCase):
    def setUp(self):
        self.router = PublicDemoWorkspaceRouter(max_sessions=1, idle_seconds=300)
        self.server = DealSpecHTTPServer(("127.0.0.1", 0), handler(self.router, public_demo=True))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.host, self.port = self.server.server_address

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.router.close()

    def get(self, path, cookie=None):
        connection = http.client.HTTPConnection(self.host, self.port, timeout=5)
        connection.request("GET", path, headers={"Cookie": cookie} if cookie else {})
        response = connection.getresponse()
        result = (response.status, response.getheader("Set-Cookie"), response.read())
        connection.close()
        return result

    def test_rights_script_is_served_without_allocating_a_session(self):
        status, cookie, body = self.get("/rights.js")
        self.assertEqual(status, 200)
        self.assertIsNone(cookie)
        self.assertIn(b"dealspec-legal-rights-0.1", body)
        self.assertEqual(len(self.router._sessions), 0)
        status, cookie, css = self.get("/rights.css")
        self.assertEqual(status, 200)
        self.assertIsNone(cookie)
        self.assertIn(b".rx-", css)
        self.assertEqual(len(self.router._sessions), 0)
        status, _, html = self.get("/")
        # Integrated page: rights.js loads before the shell and app.js, which mount its pages.
        self.assertIn(b'<script src="rights.js"></script>', html)
        self.assertLess(html.index(b'<script src="rights.js"></script>'), html.index(b'<script src="shell.js"></script>'))
        self.assertLess(html.index(b'<script src="shell.js"></script>'), html.index(b'<script src="app.js"></script>'))
        self.assertIn(b'<link rel="stylesheet" href="rights.css">', html)

    def test_new_analysis_routes_are_not_simulated_by_the_server(self):
        # History, consent and question answering belong to the analysis workstream.
        # Until it serves them, the public demo must not answer with placeholder data.
        self.get("/api/snapshot")
        for path in ("/api/rights-history", "/api/consent-analysis"):
            status, _, body = self.get(path)
            if status == 200:
                self.assertNotEqual(json.loads(body).get("fixture"), True, path)
            else:
                self.assertIn(status, (403, 404, 405), path)

    def test_public_rights_route_is_absent_or_real_analysis(self):
        # Before the rights analysis route is allow-listed for the public demo the
        # interface shows its pending state. Once served, it must be real analysis
        # output for this snapshot, never the test-only design fixture.
        # The route is session-bound: without the session cookie it fails closed.
        status, _, _ = self.get("/api/legal-rights")
        self.assertIn(status, (403, 404))
        _, cookie, _ = self.get("/api/snapshot")
        status, _, body = self.get("/api/legal-rights", cookie.split(";", 1)[0])
        self.assertIn(status, (200, 404))
        if status == 200:
            payload = json.loads(body)
            self.assertNotEqual(payload.get("fixture"), True)
            self.assertEqual(payload.get("schema"), "dealspec-legal-rights-0.1")


class InvestorRightsSourceGuardTests(unittest.TestCase):
    def setUp(self):
        self.js = (STATIC / "rights.js").read_text(encoding="utf-8")

    def test_labels_use_plain_language_questions(self):
        for label in (
            "Who can trigger a sale?",
            "Whose approval is required?",
            "Which stockholders are bound?",
            "Which transactions are covered?",
            "What must participating holders do?",
            "Important conditions and exceptions",
            "Supporting contractual provisions",
            "Transaction Rights Summary",
        ):
            self.assertIn(label, self.js)
        self.assertNotIn("Triggering consent group", self.js)

    def test_assurance_and_fixture_labels_are_present(self):
        self.assertIn("This is not legal advice", self.js)
        self.assertIn("Design fixture", self.js)
        self.assertIn("Rights analysis pending", self.js)
        self.assertIn("Not enough traceable evidence to answer this.", self.js)
        self.assertIn("Deterministic demonstration", self.js)
        self.assertIn("DealSpec does not simulate an answer", self.js)
        self.assertIn("Silence is not treated as termination", self.js)

    def test_design_fixture_is_labelled_and_not_served(self):
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertIs(fixture["legal_rights"]["fixture"], True)
        self.assertEqual(fixture["legal_rights"]["schema"], "dealspec-legal-rights-0.1")
        for doc in fixture["fixture_documents"]:
            self.assertIn("(design fixture)", doc["title"])
            for section in doc["sections"]:
                self.assertTrue(section["text"].startswith("DESIGN FIXTURE"))
        self.assertNotIn("legal_rights_ui_design_fixture", self.js)
        self.assertFalse((STATIC / "legal_rights_ui_design_fixture.json").exists())

    def test_every_fixture_claim_carries_evidence(self):
        lr = json.loads(FIXTURE.read_text(encoding="utf-8"))["legal_rights"]
        for finding in lr["findings"]:
            self.assertTrue(finding["source_spans"], finding["id"])
            for key in ("beneficiaries", "conditions", "thresholds", "exceptions"):
                for item in finding[key]:
                    self.assertTrue(item["evidence"], (finding["id"], key))
            for values in (finding["fields"].get("drag_along") or {}).values():
                for item in values if isinstance(values, list) else []:
                    self.assertTrue(item["evidence"], finding["id"])
        for interaction in lr["interactions"]:
            self.assertTrue(interaction["evidence"])


    def test_contract_fixtures_are_labelled_and_answers_are_not_live(self):
        contracts = json.loads(CONTRACTS.read_text(encoding="utf-8"))
        for key in ("rights_history", "consent_analysis", "answer"):
            self.assertIs(contracts[key]["fixture"], True, key)
        self.assertNotEqual(contracts["answer"]["mode"], "live_model")
        self.assertNotIn("legal_rights_ui_contract_fixtures", self.js)
        for event in contracts["rights_history"]["events"]:
            if event["change"] == "terminated" and event["basis"] == "absence_only":
                self.assertFalse(event["evidence"])  # exercised: must render as indeterminate


if __name__ == "__main__":
    unittest.main()
