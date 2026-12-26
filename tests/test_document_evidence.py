"""Source-evidence contract (dealspec-source-citation-0.2) over the canonical packet.

Covers citation exactness, version identity, historical-version resolution,
fail-closed references, the financing-history annotation and the public demo
document routes. Dependency-free.
"""
import http.client
import json
import os
import tempfile
import threading
import unittest

from dealspec.vertical.document_library import (CITATION_SCHEMA, build_index, cite, expand_citation, load_packet,
                                                library)
from dealspec.vertical.server import DealSpecHTTPServer, PublicDemoWorkspaceRouter, Workspace, handler

MANIFEST, DOCS = load_packet()


def workspace(documents=None):
    directory = tempfile.mkdtemp()
    ws = Workspace(os.path.join(directory, "evidence.db"))
    ws.ingest({"mode": "real", "documents": documents or DOCS})
    return ws


class CitationContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ws = workspace()
        cls.report = cls.ws.current()
        cls.raw = Workspace._raw_text(cls.ws.store.current())

    @classmethod
    def tearDownClass(cls):
        cls.ws.close()

    def test_every_citation_is_an_exact_span_of_the_cited_version(self):
        index = self.report["citation_index"]
        self.assertEqual(index["schema"], CITATION_SCHEMA)
        self.assertEqual(index["form"], "compact")
        self.assertGreater(len(index["citations"]), 300)
        current = {d["id"]: d for d in self.report["documents"]}
        for key in index["citations"]:
            citation = expand_citation(index, key)
            doc_id = citation["document_id"]
            raw = self.raw[doc_id]
            span = citation["span"]
            self.assertEqual(raw[span["start"]:span["end"]], span["quote"], key)
            self.assertTrue(span["exact"], key)
            self.assertEqual(citation["revision"]["raw_sha256"], current[doc_id]["raw_sha256"])
            self.assertTrue(citation["revision"]["current_in_workspace"])
            self.assertEqual(citation["company_id"], "larkspur-robotics")
            self.assertEqual(citation["round_id"], current[doc_id]["round_id"])
            self.assertTrue(citation["provenance"]["synthetic"])
            self.assertTrue(citation["display"].startswith(citation["short_title"]))

    def test_round_and_effective_date_attribution(self):
        docs = {d["id"]: d for d in self.report["documents"]}
        self.assertEqual(docs["seed-ira"]["round_id"], "series-seed-2025")
        self.assertEqual(docs["seed-ira"]["status"], "superseded")
        self.assertEqual(docs["seed-ira"]["superseded_by"], "ira")
        self.assertEqual(docs["charter"]["effective_date"], "2026-11-17")
        self.assertEqual(docs["ira"]["execution_date"], "2026-11-18")
        for candidate in self.report["review_only_candidates"]:
            self.assertIn(docs[candidate["document_id"]]["round_id"], {"series-seed-2025", "series-a-2026"})

    def test_cite_resolves_exact_quotes_and_fails_closed(self):
        c = cite(self.report, self.raw, "ira", "3.1", "Delivery of Financial Statements.")
        self.assertEqual(c["section"]["id"], "3.1")
        self.assertEqual(c["display"], "Amended and Restated Investors’ Rights Agreement § 3.1 — Delivery of Financial Statements")
        self.assertEqual(c["revision"]["version_status"], "current")
        self.assertIn("R2", c["relationships"])
        historical = cite(self.report, self.raw, "seed-ira", "4.1", "Right of First Offer.")
        self.assertEqual(historical["revision"]["version_status"], "superseded")
        self.assertEqual(historical["revision"]["superseded_by"], "ira")
        for bad in [("ira", "3.1", "not in the document"), ("ira", "9.9", "Delivery"), ("ira", None, "Major Investor"),
                    ("missing-doc", "1", "x"), ("ira", "3.1", "")]:
            with self.subTest(ref=bad), self.assertRaises(ValueError):
                cite(self.report, self.raw, *bad)

    def test_stale_and_invalid_evidence_refs_are_not_indexed(self):
        stored = self.ws.store.current().report
        ref = next(c["evidence"][0] for c in stored["review_only_candidates"])
        tampered = dict(stored, review_only_candidates=[{"evidence": [dict(ref, raw_sha256="0" * 64)]},
                                                         {"evidence": [dict(ref, document_id="no-such-doc")]},
                                                         {"evidence": [dict(ref, start=10 ** 7, end=10 ** 7 + 5)]}],
                        facts=[], scoped_facts=[], resolution={}, reference_diagnostics={}, operative_terms={})
        _, _, _, citations = build_index(tampered, self.raw, MANIFEST)
        self.assertEqual(citations, {})

    def test_investor_contract_c1_is_series_a_buyers_in_schedule_order(self):
        investors = self.report["investors"]
        self.assertEqual([(i["investor_id"], i["buyer_number"]) for i in investors],
                         [("cobalt-ridge", 1), ("fernhill", 2), ("juniper", 3), ("sycamore", 4)])
        for inv in investors:
            self.assertEqual(inv["round_id"], "series-a-2026")
            for ev in inv["evidence"]:
                self.assertEqual(self.raw[ev["document_id"]][ev["start"]:ev["end"]], inv["display_name"])
            self.assertTrue(inv["candidate_ids"])
        self.assertEqual(self.report["sample_packet"]["current_round_id"], "series-a-2026")

    def test_financing_history_resolves_every_relationship_and_issue(self):
        history = self.report["financing_history"]
        self.assertEqual([r["round_id"] for r in history["rounds"]], ["series-seed-2025", "series-a-2026"])
        self.assertEqual(history["documents_missing_from_workspace"], [])
        cited = [e for r in history["relationships"] for e in r["evidence"]] + \
                [e for d in history["designed_issues"] for e in d["evidence"]]
        self.assertTrue(all(e["state"] == "resolved" for e in cited))
        for e in cited:
            self.assertEqual(self.raw[e["document_id"]][e["span"]["start"]:e["span"]["end"]], e["span"]["quote"])
        r2 = next(r for r in history["relationships"] if r["relationship_id"] == "R2")
        self.assertEqual((r2["type"], r2["from"], r2["to"]), ("amends_and_restates", "ira", "seed-ira"))
        r11 = next(r for r in history["relationships"] if r["relationship_id"] == "R11")
        self.assertEqual(r11["status"], "unresolved")  # never inferred terminated

    def test_financing_history_consumer_fields(self):
        # Fields read by the product shell (purchase_review.js prHistory) and the
        # rights analysis (legal_api.rounds_from_report): flat document → round index,
        # security_class_id on rounds and securities, and the first closed closing date.
        history = self.report["financing_history"]
        by_doc = {d["document_id"]: d["round_id"] for d in history["documents"]}
        self.assertEqual(len(by_doc), 14)
        self.assertEqual(by_doc, {d["id"]: d["round_id"] for d in self.report["documents"]})
        self.assertEqual([(r["security_class_id"], r["closing_date"]) for r in history["rounds"]],
                         [("series-seed-preferred", "2025-03-12"), ("series-a-preferred", "2026-11-18")])
        self.assertTrue(all(s["security_class_id"] == s["security_id"] for s in history["securities"]))

    def test_library_groups_by_round_then_agreement_type(self):
        lib = library(self.ws.store.current().report, self.raw, MANIFEST)
        self.assertEqual([r["name"] for r in lib["rounds"]], ["Series Seed", "Series A"])
        seed = lib["rounds"][0]
        self.assertEqual([g["name"] for g in seed["groups"]], ["Purchase agreement and exhibits", "Charter", "Investor agreements", "Side letters"])
        self.assertEqual(sum(len(g["documents"]) for r in lib["rounds"] for g in r["groups"]), 14)


class MissingDocumentTests(unittest.TestCase):
    def test_missing_round_documents_fail_closed(self):
        ws = workspace({k: v for k, v in DOCS.items() if not k.startswith("seed-")})
        try:
            history = ws.current()["financing_history"]
            self.assertEqual(sorted(history["documents_missing_from_workspace"]),
                             sorted(k for k in DOCS if k.startswith("seed-")))
            r2 = next(r for r in history["relationships"] if r["relationship_id"] == "R2")
            self.assertTrue(all(e["state"] == "resolved" for e in r2["evidence"]))  # quotes are in the A&R IRA
            self.assertEqual(r2["consent_basis"]["provision"]["state"], "unresolved")  # Seed IRA absent
            d6 = next(d for d in history["designed_issues"] if d["id"] == "D6")
            self.assertTrue(any(e["state"] == "unresolved" for e in d6["evidence"]))
            seed_round = history["rounds"][0]
            self.assertFalse(any(d["present"] for d in seed_round["documents"]))
        finally:
            ws.close()


class HistoricalVersionTests(unittest.TestCase):
    def test_citations_to_an_earlier_version_resolve_to_that_version_only(self):
        ws = workspace()
        try:
            before = ws.current()
            old_doc = next(d for d in before["documents"] if d["id"] == "side-letter-juniper")
            old_raw = Workspace._raw_text(ws.store.current())["side-letter-juniper"]
            old_cite = cite(before, Workspace._raw_text(ws.store.current()), "side-letter-juniper", "1",
                            "under Section 2.1 of the Investors’ Rights Agreement")
            revised = dict(DOCS)
            revised["side-letter-juniper"] = dict(DOCS["side-letter-juniper"], content=DOCS["side-letter-juniper"]["content"].replace(
                "under Section 2.1 of the Investors’ Rights Agreement", "under Section 3.1 of the Investors’ Rights Agreement"))
            ws.ingest({"mode": "real", "documents": revised})
            after = ws.current()
            new_doc = next(d for d in after["documents"] if d["id"] == "side-letter-juniper")
            self.assertNotEqual(new_doc["raw_sha256"], old_doc["raw_sha256"])
            current = ws.document_view("side-letter-juniper")
            self.assertTrue(current["revision"]["current_in_workspace"])
            old = ws.document_view("side-letter-juniper", old_doc["raw_sha256"])
            self.assertFalse(old["revision"]["current_in_workspace"])
            self.assertEqual(old["revision"]["raw_sha256"], old_doc["raw_sha256"])
            span = old_cite["span"]
            self.assertEqual(old_raw[span["start"]:span["end"]], span["quote"])
            text = " ".join(r["text"] for b in old["blocks"] for r in b.get("runs", []))
            self.assertIn("under Section 2.1 of the Investors’ Rights Agreement", text)
            self.assertNotIn("under Section 2.1", " ".join(r["text"] for b in current["blocks"] for r in b.get("runs", [])))
            with self.assertRaises(ValueError):
                ws.document_view("side-letter-juniper", "f" * 64)
            with self.assertRaises(ValueError):
                ws.document_view("ira", old_doc["raw_sha256"])  # a hash of a different document
            # A stale ref against the current snapshot is not silently re-indexed.
            stale = dict(old_cite["span"], document_id="side-letter-juniper", raw_sha256=old_doc["raw_sha256"])
            _, _, _, citations = build_index({**ws.store.current().report, "x": [stale]},
                                             Workspace._raw_text(ws.store.current()), MANIFEST)
            self.assertNotIn("side-letter-juniper:%d:%d" % (stale["start"], stale["end"]),
                             {k for k, v in citations.items() if v["revision"]["raw_sha256"] == old_doc["raw_sha256"]})
        finally:
            ws.close()


class PublicDocumentRouteTests(unittest.TestCase):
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

    def get(self, path, cookie=None, method="GET"):
        conn = http.client.HTTPConnection(self.host, self.port, timeout=10)
        conn.request(method, path, body=b"{}" if method == "POST" else None,
                     headers={"Cookie": cookie, "Content-Type": "application/json"} if cookie else {})
        response = conn.getresponse()
        result = response.status, response.getheader("Set-Cookie"), response.read()
        conn.close()
        return result

    def test_document_routes_are_read_only_and_validated(self):
        status, set_cookie, body = self.get("/api/snapshot")
        self.assertEqual(status, 200)
        cookie = set_cookie.split(";", 1)[0]
        snapshot = json.loads(body)
        self.assertEqual(snapshot["sample_packet"]["company"], "Larkspur Robotics, Inc.")
        status, _, body = self.get("/api/documents", cookie)
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body)["rounds"]), 2)
        sha = next(d["raw_sha256"] for d in snapshot["documents"] if d["id"] == "seed-ira")
        for path, expected in [("/api/document?id=seed-ira", 200), ("/api/document?id=seed-ira&raw_sha256=" + sha, 200),
                               ("/api/document?id=seed-ira&raw_sha256=" + "a" * 64, 404),
                               ("/api/document?id=seed-ira&raw_sha256=../../etc", 404),
                               ("/api/document?id=seed-ira&raw_sha256=" + sha + "&extra=1", 404),
                               ("/api/document?id=seed-ira&id=ira", 404), ("/api/document?id=nope", 404), ("/api/document", 404)]:
            with self.subTest(path=path):
                self.assertEqual(self.get(path, cookie)[0], expected)
        status, _, body = self.get("/api/document?id=seed-ira", cookie)
        view = json.loads(body)
        self.assertEqual(view["round_name"], "Series Seed")
        self.assertEqual(view["revision"]["version_status"], "superseded")
        self.assertTrue(view["provenance"]["synthetic"])
        self.assertIn("ira", view["relationships"][0]["titles"])

    def test_upload_and_real_document_processing_stay_disabled(self):
        status, set_cookie, _ = self.get("/api/snapshot")
        cookie = set_cookie.split(";", 1)[0]
        for path in ("/api/ingest", "/api/render-original"):
            with self.subTest(path=path):
                self.assertIn(self.get(path, cookie, method="POST")[0], {403, 404})


if __name__ == "__main__":
    unittest.main()
