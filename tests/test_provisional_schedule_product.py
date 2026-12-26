import tempfile
import unittest
from pathlib import Path

from dealspec.vertical.server import Workspace


SOURCE = '''<!doctype html><html><body>
<p>Company: Example Co; Series A-2 Preferred Stock purchase price of USD $2.00 per share.</p>
<p>Operator schedule note: corrected aggregate cash purchase price is $25.</p>
<h2>Initial Closing</h2><table><tr><th>Purchaser</th><th>Number of Shares of Series A-2 Preferred Stock</th><th>Aggregate Cash Purchase Price ($)</th></tr><tr><td>Example Buyer, Inc.</td><td>10</td><td>$20</td></tr></table>
</body></html>'''


def mapping_for(report, corrected=False):
    doc=report["documents"][0];projection=doc["review_projection"];text=projection["text"]
    def ref(quote):
        start=text.index(quote);end=start+len(quote)
        intervals=[{"start":r["source_start"],"end":r["source_end"],
                    "projection_start":r["projection_start"],"projection_end":r["projection_end"]}
                   for r in projection["source_location"]["runs"]
                   if r["projection_start"]<end and start<r["projection_end"]]
        return {"document_id":"spa","section_id":"review-only-static-1","start":start,"end":end,
                "quote":quote,"raw_sha256":doc["raw_sha256"],
                "projection_sha256":projection["projection_sha256"],"source_intervals":intervals}
    candidates={k:next(c for c in report["review_only_candidates"] if c["key"]==k)
                for k in ("price","shares","cash")}
    terms={k:c["candidate_id"] for k,c in candidates.items()}
    if corrected:
        terms["cash"]={"candidate_id":candidates["cash"]["candidate_id"],"value":"25",
                        "evidence":[ref("$25")],"rationale":"The cited source sentence states the corrected amount."}
    claim=lambda value,quote:{"value":value,"evidence":[ref(quote)],"rationale":"Operator mapped this exact source statement."}
    return {"snapshot_id":report["snapshot_id"],"candidate_decisions":{c["candidate_id"]:"accepted" for c in candidates.values()},
            "rows":[{"terms":terms,"scope":{
                "issuer":claim("Example Co","Example Co"),"investor":claim("Example Buyer, Inc.","Example Buyer, Inc."),
                "security_class":claim("Series A-2 Preferred Stock","Series A-2 Preferred Stock"),
                "financing_round":claim("Series A-2","Series A-2 Preferred Stock"),
                "closing_tranche":claim("Initial Closing","Initial Closing")},
                "assumptions":["Candidate values are scheduled inputs only; static HTML visibility and transaction completion remain unestablished."]}]}


class ProvisionalScheduleProductTests(unittest.TestCase):
    def test_scope_evidence_search_returns_only_server_mapped_exact_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace=Workspace(Path(tmp)/"evidence-search.sqlite3")
            try:
                report=workspace.ingest({"mode":"real","snapshot_id":workspace.current()["snapshot_id"],
                    "documents":{"spa":{"role":"spa","format":"html","content":SOURCE}}})
                found=workspace.source_evidence_options({"snapshot_id":report["snapshot_id"],"query":"Example Co"})
                self.assertTrue(found["matches"])
                ref=found["matches"][0]["reference"]
                self.assertEqual(ref["quote"],"Example Co")
                self.assertTrue(ref["source_intervals"])
                mapping=mapping_for(report)
                mapping["rows"][0]["scope"]["issuer"]["evidence"]=[ref]
                saved=workspace.save_provisional_schedule_analysis(mapping)
                self.assertEqual(saved["result"]["rows"][0]["scope"]["issuer"],"Example Co")
                with self.assertRaisesRegex(ValueError,"snapshot and bounded exact source text"):
                    workspace.source_evidence_options({"snapshot_id":report["snapshot_id"],"query":"Example Co",
                        "start":0,"end":1,"source_intervals":[]})
                with self.assertRaisesRegex(ValueError,"stale document snapshot"):
                    workspace.source_evidence_options({"snapshot_id":"stale","query":"Example Co"})
            finally:workspace.close()

    def test_financial_endpoint_requires_explicit_acceptance_and_export_stays_provisional(self):
        from dealspec.vertical.transaction_report import render_provisional_schedule
        with tempfile.TemporaryDirectory() as tmp:
            workspace=Workspace(Path(tmp)/"contract.sqlite3")
            try:
                report=workspace.ingest({"mode":"real","snapshot_id":workspace.current()["snapshot_id"],
                    "documents":{"spa":{"role":"spa","format":"html","content":SOURCE}}})
                mapping=mapping_for(report)
                selected=mapping["rows"][0]["terms"]["cash"]
                del mapping["candidate_decisions"][selected]
                with self.assertRaisesRegex(ValueError,"explicitly accepted"):
                    workspace.save_provisional_schedule_analysis(mapping)
                saved=workspace.save_provisional_schedule_analysis(mapping_for(report))
                self.assertEqual(saved["result"]["assurance_state"],"not_verified")
                html=render_provisional_schedule(saved)
                self.assertIn("CURRENT PROVISIONAL RESULT",html)
                self.assertIn("not independently verified",html)
                self.assertIn("does not establish payment, issuance, closing",html)
                self.assertIn("10 shares × USD 2.00 = USD 20",html)
            finally:workspace.close()

    def test_needs_more_information_is_a_distinct_blocking_review_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace=Workspace(Path(tmp)/"needs-information.sqlite3")
            try:
                report=workspace.ingest({"mode":"real","snapshot_id":workspace.current()["snapshot_id"],
                    "documents":{"spa":{"role":"spa","format":"html","content":SOURCE}}})
                # A value the reviewer flagged as needing more information can
                # neither be selected as-is nor corrected into the calculation.
                for corrected in (False,True):
                    mapping=mapping_for(report,corrected=corrected)
                    cash=mapping["rows"][0]["terms"]["cash"]
                    cash_id=cash if isinstance(cash,str) else cash["candidate_id"]
                    mapping["candidate_decisions"][cash_id]="needs_more_information"
                    with self.assertRaisesRegex(ValueError,"needing more information"):
                        workspace.save_provisional_schedule_analysis(mapping)
                # Unknown decision vocabularies are still refused.
                mapping=mapping_for(report)
                mapping["candidate_decisions"][next(iter(mapping["candidate_decisions"]))]="approved"
                with self.assertRaisesRegex(ValueError,"invalid candidate decisions"):
                    workspace.save_provisional_schedule_analysis(mapping)
                # A flagged value that is not used is recorded, and the result stays unverified.
                second=workspace.ingest({"mode":"real","snapshot_id":report["snapshot_id"],
                    "documents":{"spa":{"role":"spa","format":"html","content":SOURCE.replace("</body>",
                        "<h2>Milestone Closing</h2><table><tr><th>Purchaser</th><th>Number of Shares of Series A-2 Preferred Stock</th>"
                        "<th>Aggregate Cash Purchase Price ($)</th></tr><tr><td>Example Buyer, Inc.</td><td>5</td><td>$10</td></tr></table></body>")}}})
                mapping=mapping_for(second)
                unused=next(c["candidate_id"] for c in second["review_only_candidates"]
                            if c["candidate_id"] not in mapping["candidate_decisions"])
                mapping["candidate_decisions"][unused]="needs_more_information"
                saved=workspace.save_provisional_schedule_analysis(mapping)
                self.assertEqual(saved["result"]["needs_more_information_candidate_ids"],[unused])
                self.assertNotIn(unused,saved["result"]["used_candidate_ids"])
                self.assertEqual(saved["result"]["assurance_state"],"not_verified")
            finally:workspace.close()

    def test_schedule_extraction_lists_every_purchaser_row_for_buyer_review(self):
        rows=("<tr><td>Fernhill Capital Partners Fund II, L.P.</td><td>2,400,000</td><td>$3,000,000.00</td></tr>"
              "<tr><td>Sycamore Angels 2025, LLC</td><td>160,000</td><td>$205,000.00</td></tr>"
              "<tr><td>Total</td><td>2,560,010</td><td>$3,205,020.00</td></tr>")
        with tempfile.TemporaryDirectory() as tmp:
            workspace=Workspace(Path(tmp)/"buyers.sqlite3")
            try:
                report=workspace.ingest({"mode":"real","snapshot_id":workspace.current()["snapshot_id"],
                    "documents":{"spa":{"role":"spa","format":"html","content":SOURCE.replace("<td>$20</td></tr>","<td>$20</td></tr>"+rows)}}})
                cells=[(c["key"],c["value"],c["identity"]["holder"]) for c in report["review_only_candidates"] if c["key"] in ("shares","cash")]
                self.assertEqual(cells,[("shares","10","Example Buyer, Inc."),("cash","20","Example Buyer, Inc."),
                    ("shares","2400000","Fernhill Capital Partners Fund II, L.P."),("cash","3000000.00","Fernhill Capital Partners Fund II, L.P."),
                    ("shares","160000","Sycamore Angels 2025, LLC"),("cash","205000.00","Sycamore Angels 2025, LLC")])
                ids=[c["candidate_id"] for c in report["review_only_candidates"]]
                self.assertEqual(len(ids),len(set(ids)))
                self.assertTrue(all(c["assurance_eligible"] is False for c in report["review_only_candidates"]))
            finally:workspace.close()

    def test_correction_recalculates_and_saved_report_reopens_after_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/"product.sqlite3"
            workspace=Workspace(db)
            try:
                report=workspace.ingest({"mode":"real","snapshot_id":workspace.current()["snapshot_id"],
                    "documents":{"spa":{"role":"spa","format":"html","content":SOURCE}}})
                original=workspace.save_provisional_schedule_analysis(mapping_for(report))
                corrected=workspace.save_provisional_schedule_analysis(mapping_for(report,corrected=True))
                self.assertEqual(original["result"]["rows"][0]["calculation"]["difference_calculated_minus_stated"],"0")
                self.assertEqual(corrected["result"]["rows"][0]["calculation"]["difference_calculated_minus_stated"],"-5")
                self.assertEqual(corrected["result"]["rows"][0]["terms"]["cash"]["original_value"],"20")
                self.assertEqual(corrected["result"]["rows"][0]["terms"]["cash"]["value"],"25")
                superseded=workspace.provisional_schedule_analysis(original["id"])
                self.assertFalse(superseded["current"])
                self.assertIn("superseded",superseded["invalidity_reason"])
            finally:workspace.close()
            workspace=Workspace(db)
            try:
                reopened=workspace.provisional_schedule_analysis()
                self.assertEqual(reopened["id"],corrected["id"])
                self.assertTrue(reopened["current"])
                self.assertEqual(reopened["result"],corrected["result"])
                changed=SOURCE.replace("$20","$21")
                workspace.ingest({"mode":"real","snapshot_id":workspace.current()["snapshot_id"],
                                  "documents":{"spa":{"role":"spa","format":"html","content":changed}},"reprocess":True})
                self.assertFalse(workspace.provisional_schedule_analysis()["current"])
                self.assertEqual(workspace.provisional_schedule_analysis()["invalidity_reason"],"source revision changed")
            finally:workspace.close()

    def test_original_evidence_endpoint_source_uses_parser_mapped_intervals(self):
        workspace=Workspace()
        try:
            report=workspace.ingest({"mode":"real","snapshot_id":workspace.current()["snapshot_id"],
                "documents":{"spa":{"role":"spa","format":"html","content":SOURCE}}})
            candidate=next(c for c in report["review_only_candidates"] if c["key"]=="cash")
            evidence=workspace.original_candidate_evidence(candidate["candidate_id"])
            self.assertEqual(evidence["raw_sha256"],report["documents"][0]["raw_sha256"])
            self.assertTrue(evidence["source_intervals"])
            self.assertIn("$20",evidence["source_intervals"][0]["quote"])
        finally:workspace.close()


if __name__=="__main__":unittest.main()
