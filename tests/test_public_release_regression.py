"""Release regressions for the public synthetic demo on frozen PR #4."""

from __future__ import annotations

import http.client
import json
import threading
import unittest

from unittest.mock import patch

from dealspec.vertical.server import DealSpecHTTPServer, PublicDemoWorkspaceRouter, handler


class PublicReleaseRegressionTests(unittest.TestCase):
    def setUp(self):
        self.router = PublicDemoWorkspaceRouter(max_sessions=2, idle_seconds=300)
        self.server = DealSpecHTTPServer(
            ("127.0.0.1", 0),
            handler(self.router, public_demo=True),
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.host, self.port = self.server.server_address

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.router.close()

    def request(self, method, path, *, cookie=None, body=None):
        connection = http.client.HTTPConnection(self.host, self.port, timeout=5)
        headers = {}
        if cookie:
            headers["Cookie"] = cookie
        if body is not None:
            headers["Content-Type"] = "application/json"
        connection.request(
            method,
            path,
            body=json.dumps(body).encode("utf-8") if body is not None else None,
            headers=headers,
        )
        response = connection.getresponse()
        payload = response.read()
        result = (
            response.status,
            response.getheader("Set-Cookie"),
            payload,
        )
        connection.close()
        return result

    @staticmethod
    def cookie(set_cookie):
        return set_cookie.split(";", 1)[0]

    def allocate(self):
        status, set_cookie, body = self.request("GET", "/api/snapshot")
        self.assertEqual(status, 200)
        snapshot = json.loads(body)
        return self.cookie(set_cookie), snapshot

    def test_static_landing_and_assets_do_not_consume_the_only_session(self):
        for path in ("/", "/app.js", "/style.css"):
            status, set_cookie, _ = self.request("GET", path)
            self.assertEqual(status, 200)
            self.assertIsNone(set_cookie)
        self.assertEqual(len(self.router._sessions), 0)

        _, first = self.allocate()
        self.assertEqual(len(self.router._sessions), 1)
        status, _, body = self.request("GET", "/api/snapshot")
        self.assertEqual(status, 200)
        self.assertIn(b"Example Co", body)
        status, _, body = self.request("GET", "/api/snapshot")
        self.assertEqual(status, 503)

    def test_capacity_returns_503_after_only_session_is_allocated(self):
        first_cookie, first = self.allocate()
        second_cookie, second = self.allocate()
        status, set_cookie, body = self.request("GET", "/api/snapshot")
        self.assertEqual(status, 503)
        self.assertIsNone(set_cookie)
        self.assertIn(b"busy", body)
        self.assertEqual(len(self.router._sessions), 2)

        status, _, second_body = self.request(
            "GET", "/api/snapshot", cookie=first_cookie
        )
        self.assertEqual(status, 200)
        first_again = json.loads(second_body)
        self.assertEqual(first_again["snapshot_id"], first["snapshot_id"])
        status, _, other_body = self.request(
            "GET", "/api/snapshot", cookie=second_cookie
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(other_body)["snapshot_id"], second["snapshot_id"])

    def test_two_visitors_are_isolated_across_source_revision(self):
        first_cookie, first = self.allocate()
        second_cookie, second = self.allocate()

        status, set_cookie, body = self.request(
            "POST",
            "/api/demo-revise-source",
            cookie=first_cookie,
            body={"snapshot_id": first["snapshot_id"]},
        )
        self.assertEqual(status, 200)
        revised = json.loads(body)
        self.assertNotEqual(revised["snapshot_id"], first["snapshot_id"])

        status, _, stale_body = self.request(
            "GET",
            "/api/snapshot",
            cookie=first_cookie,
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(stale_body)["snapshot_id"], revised["snapshot_id"])
        status, _, other_body = self.request(
            "GET", "/api/snapshot",
            cookie=second_cookie,
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(other_body)["snapshot_id"], second["snapshot_id"])

    def test_candidate_evidence_changes_with_selected_candidate(self):
        cookie, snapshot = self.allocate()

        candidates = snapshot.get("review_only_candidates") or []
        if len(candidates) < 2:
            self.fail("public demo fixture lacks two review candidates")

        observed = []
        for candidate in candidates[:2]:
            candidate_id = candidate["candidate_id"]
            status, _, body = self.request(
                "GET",
                "/api/original-candidate-evidence"
                f"?candidate_id={candidate_id}&group=evidence&index=0",
                cookie=cookie,
            )
            self.assertEqual(status, 200)
            evidence = json.loads(body)
            self.assertEqual(
                evidence["document_id"],
                candidate["document_id"],
            )
            interval = evidence["source_intervals"][0]
            projection_quote = candidate.get("evidence", [{}])[0].get("quote", "")
            if not projection_quote:
                projection_quote = candidate.get("value", "")
            self.assertTrue(
                projection_quote in interval["quote"]
                or interval["quote"] in str(projection_quote)
            )
            observed.append((
                evidence["document_id"],
                interval["start"],
                interval["end"],
                interval["quote"],
            ))

        self.assertNotEqual(observed[0], observed[1])

    def test_revision_rejects_stale_snapshot_and_saved_result_is_not_current(self):
        cookie, snapshot = self.allocate()

        status, _, body = self.request(
            "POST",
            "/api/demo-revise-source",
            cookie=cookie,
            body={"snapshot_id": "stale-snapshot"},
        )
        self.assertEqual(status, 400)
        self.assertIn(b"Invalid request", body)

        status, _, body = self.request(
            "POST",
            "/api/demo-revise-source",
            cookie=cookie,
            body={"snapshot_id": snapshot["snapshot_id"]},
        )
        self.assertEqual(status, 200)
        revised = json.loads(body)

        status, _, current_body = self.request(
            "GET",
            "/api/snapshot",
            cookie=cookie,
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(current_body)["snapshot_id"], revised["snapshot_id"])

    def test_assurance_boundaries_remain_synthetic_and_not_verified(self):
        cookie, snapshot = self.allocate()
        candidates = snapshot.get("review_only_candidates") or []
        self.assertTrue(candidates)
        self.assertTrue(
            all(candidate.get("assurance_eligible") is False for candidate in candidates)
        )
        self.assertFalse(
            any(candidate.get("assurance_eligible") is True for candidate in candidates)
        )

        status, _, body = self.request(
            "GET",
            "/api/provisional-schedule-analysis",
            cookie=cookie,
        )
        self.assertIn(status, (404, 200))
        if status == 200:
            record = json.loads(body)
            self.assertIn(record["assurance_state"], ("not_verified", "withheld"))
            self.assertNotIn("verified_independent", json.dumps(record).lower())


if __name__ == "__main__":
    unittest.main()
