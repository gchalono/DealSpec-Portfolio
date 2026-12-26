"""Consistency of the canonical fictional Larkspur Robotics financing packet.

Dependency-free. Every number in expected_answers.json is recomputed here from
the packet manifest and checked against the literal document text, and the exit
scenarios are recomputed with the existing DealSpec waterfall engine.
"""
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
import re
import unittest

from dealspec.vertical.document_library import (PACKET_DIR, entry_for, load_expected_answers, load_packet, locate,
                                                parsed, section_text)
from dealspec.vertical.extraction import ingest_document
from dealspec.vertical.runtime.stakeholder_waterfall import distributions

MANIFEST, DOCS = load_packet()
ANSWERS = load_expected_answers()
RAW = {k: v["content"] for k, v in DOCS.items()}
ORDINAL_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
                  "October", "November", "December"]


def ordinal(iso):
    y, m, d = (int(x) for x in iso.split("-"))
    suffix = "th" if 11 <= d % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(d % 10, "th")
    return "%s %d%s, %d" % (ORDINAL_MONTHS[m - 1], d, suffix, y)


def money(value):
    return "$" + "{:,.2f}".format(Decimal(value))


def cents(fraction):
    return str((Decimal(fraction.numerator) / Decimal(fraction.denominator)).quantize(Decimal("0.01"), ROUND_HALF_UP))


def evidence_items(value):
    if isinstance(value, dict):
        if {"document_id", "section_id", "quote"} <= set(value) and value.get("quote"):
            yield value
        for item in value.values():
            yield from evidence_items(item)
    elif isinstance(value, list):
        for item in value:
            yield from evidence_items(item)


def schedule_rows(document_id, heading):
    source = parsed(RAW[document_id])
    table = next(b for b in source["blocks"] if b["kind"] == "table" and b["section_id"] == heading)
    return [[" ".join(r["text"] for r in cell["runs"]) for cell in row] for row in table["rows"]]


def holdings(as_of_event):
    return next(t for t in MANIFEST["holdings_timeline"] if t["event"] == as_of_event)["holdings"]


class PacketStructureTests(unittest.TestCase):
    def test_every_document_is_present_labelled_and_projects_as_designed(self):
        self.assertEqual(MANIFEST["schema"], "dealspec-sample-packet-0.2")
        self.assertEqual(len(DOCS), 14)
        for entry in MANIFEST["documents"]:
            raw = RAW[entry["document_id"]]
            with self.subTest(document=entry["document_id"]):
                self.assertTrue((PACKET_DIR / entry["file"]).is_file())
                self.assertIn("SAMPLE DOCUMENT — FICTIONAL", raw)
                state = ingest_document(entry["document_id"], DOCS[entry["document_id"]])["projection_state"]
                expected = "unavailable" if entry["document_type"] == "schedule_of_purchasers" else "available"
                self.assertEqual(state, expected)
                self.assertIn(entry["round_id"], {r["round_id"] for r in MANIFEST["rounds"]})
                self.assertIn(entry["completeness"].split(" ")[0], {"abridged", "excerpt", "complete"})

    def test_synthetic_only_material(self):
        forbidden = [r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}", r"/s/", r"\bgchalono\b", r"\bDocuSign\b",
                     r"\bexecuted (?:copy|version)\b", r"\bcertified by counsel\b"]
        for doc_id, raw in RAW.items():
            for pattern in forbidden:
                with self.subTest(document=doc_id, pattern=pattern):
                    self.assertIsNone(re.search(pattern, raw, re.I))
            if "Signature Page" in raw:
                self.assertRegex(raw, r"\[unsigned sample\]|unsigned in this sample")
        self.assertIn("Not legal advice", MANIFEST["status"])
        self.assertIn("No sentence is copied", MANIFEST["provenance"]["authorship"])
        for ref in MANIFEST["provenance"]["structural_references"]:
            self.assertIn("no", ref["reuse_basis"].lower())  # "no ... text is reproduced"


class IdentityAndVersionTests(unittest.TestCase):
    def test_cross_round_investor_identity(self):
        ids = [i["investor_id"] for i in MANIFEST["investors"]]
        self.assertEqual(len(ids), len(set(ids)))
        schedules = {"series-seed-2025": schedule_rows("seed-exhibit-a-purchasers", "Closing"),
                     "series-a-2026": schedule_rows("spa-exhibit-a-purchasers", "Initial Closing")}
        for investor in MANIFEST["investors"]:
            for round_id, rows in schedules.items():
                listed = investor["display_name"] in [r[0] for r in rows]
                self.assertEqual(listed, round_id in investor["rounds"], (investor["investor_id"], round_id))
        # Pell Street did not buy in the Series A, but is a party to the Series A investor agreements.
        self.assertNotIn("Pell Street", RAW["spa-exhibit-a-purchasers"])
        for doc_id in ("ira", "voting", "rofr"):
            self.assertIn("Pell Street Seed Fund I, L.P.", section_text(parsed(RAW[doc_id]), "Schedule A"))
        # D5: the only name variant anywhere in the packet is the planted one.
        variants = {v["name"]: v for i in MANIFEST["investors"] for v in i["name_variants"]}
        self.assertEqual(set(variants), {"Fernhill Capital Partners II, L.P."})
        hits = [d for d, raw in RAW.items() if "Fernhill Capital Partners II, L.P." in raw]
        self.assertEqual(hits, ["ira"])
        for doc_id in ("spa-exhibit-a-purchasers", "voting", "rofr", "disclosure-schedule"):
            self.assertIn("Fernhill Capital Partners Fund II, L.P.", RAW[doc_id])

    def test_document_versions_dates_and_supersession(self):
        for entry in MANIFEST["documents"]:
            raw = RAW[entry["document_id"]]
            with self.subTest(document=entry["document_id"]):
                for key in ("execution_date", "effective_date"):
                    if entry.get(key) and entry["document_type"] not in {"schedule_of_purchasers", "disclosure_schedule"}:
                        self.assertIn(ordinal(entry[key]), raw, key)
                if entry.get("superseded_by"):
                    later = entry_for(MANIFEST, entry["superseded_by"])
                    self.assertEqual(later["supersedes"], entry["document_id"])
                    self.assertEqual(entry["status"], "superseded")
                    self.assertGreater(later["effective_date"], entry["effective_date"])
                if entry.get("exhibit_of"):
                    parent = entry_for(MANIFEST, entry["exhibit_of"])
                    self.assertEqual(parent["round_id"], entry["round_id"])
        self.assertEqual(entry_for(MANIFEST, "charter")["effective_date"], "2026-11-17")
        self.assertLess(entry_for(MANIFEST, "charter")["effective_date"], entry_for(MANIFEST, "spa")["execution_date"])

    def test_every_relationship_and_issue_is_backed_by_an_exact_unique_quote(self):
        allowed = {"amends_and_restates", "waives", "expressly_does_not_amend", "incorporates_definitions_from",
                   "references", "acknowledges", "termination_trigger", "exhibit_of"}
        for rel in MANIFEST["relationships"]:
            self.assertIn(rel["type"], allowed)
            if rel["type"] != "exhibit_of":
                self.assertTrue(rel["evidence"], rel["relationship_id"])
        items = list(evidence_items(MANIFEST["relationships"])) + list(evidence_items(MANIFEST["designed_issues"]))
        items += list(evidence_items(ANSWERS))
        self.assertGreater(len(items), 80)
        for ev in items:
            with self.subTest(document=ev["document_id"], section=ev["section_id"], quote=ev["quote"][:40]):
                start, end = locate(RAW[ev["document_id"]], ev["section_id"], ev["quote"])
                self.assertEqual(RAW[ev["document_id"]][start:end], ev["quote"])

    def test_exhibits_are_identified_and_missing_documents_declared(self):
        exhibits = section_text(parsed(RAW["spa"]), "Exhibits")
        included = re.findall(r"Exhibit ([A-G]) — [^\n]*\(included", exhibits)
        self.assertEqual(included, ["A", "B", "C", "D", "E", "F"])
        children = {e["document_id"] for e in MANIFEST["documents"] if e.get("exhibit_of") == "spa"}
        self.assertEqual(len(children), len(included))
        self.assertIn("Exhibit G — Form of Legal Opinion of Company Counsel (not included in this sample packet)", exhibits)
        missing = MANIFEST["referenced_documents_not_included"]
        self.assertTrue(any(m["label"].startswith("Exhibit G") for m in missing))
        # Exhibit banners name the agreement they belong to.
        for entry in MANIFEST["documents"]:
            if entry.get("exhibit_of"):
                parent_round = "Series A" if entry["round_id"] == "series-a-2026" else "Series Seed"
                self.assertIn("to the %s Preferred Stock Purchase Agreement" % parent_round, RAW[entry["document_id"]])

    def test_internal_and_cross_document_section_references_resolve(self):
        targets = {"of the Investors’ Rights Agreement": "ira", "of the Prior Agreement": "seed-ira",
                   "of the Purchase Agreement": "spa", "of the Seed Rights Agreement": "seed-ira"}
        omitted = {}
        for doc_id, raw in RAW.items():
            ranges = re.findall(r"\[Sections? ([\d.]+)(?:[–-]| through )?([\d.]+)?", raw)
            omitted[doc_id] = ranges
        checked = 0
        for doc_id, raw in RAW.items():
            text = re.sub(r"<[^>]+>", " ", raw)
            text = re.sub(r"\[[^\]]*omitted[^\]]*\]", " ", text)
            for m in re.finditer(r"Section (\d+(?:\.\d+)*)(?:\([a-z]\))?(?: of (?:this (?:Agreement|Letter)|the [A-Z][^,.;]*?(?:Agreement|Letter)))?", text):
                number, tail = m.group(1), m.group(0)[len("Section " + m.group(1)):]
                target = doc_id
                for phrase, other in targets.items():
                    if phrase in tail:
                        target = other
                if doc_id == "side-letter-juniper" and "Investors’ Rights Agreement" in tail:
                    target = "ira"
                if doc_id.startswith("seed-side") and "Seed Rights Agreement" in tail:
                    target = "seed-ira"
                after = text[m.start():m.start() + 90]
                if re.search(r"of the (?:General Corporation Law|Securities(?: Exchange)? Act|Exchange Act|Internal Revenue Code)", after):
                    continue  # statutes, not packet sections
                if entry_for(MANIFEST, doc_id)["document_type"] in {"schedule_of_purchasers", "disclosure_schedule"} and target == doc_id:
                    target = entry_for(MANIFEST, doc_id)["exhibit_of"]  # exhibits refer to "the Agreement"
                ids = {s["id"] for s in parsed(RAW[target])["sections"]}
                if entry_for(MANIFEST, target)["role"] == "charter":
                    ids |= {s.split(".", 1)[1] for s in ids if re.match(r"^[AB]\.", s)}
                with self.subTest(document=doc_id, reference=m.group(0)[:60]):
                    self.assertTrue(number in ids or number.split(".")[0] in ids, (target, number))
                checked += 1
        self.assertGreater(checked, 40)


class FinancialConsistencyTests(unittest.TestCase):
    def test_purchase_math_matches_documents_and_answer_key(self):
        checks = [("series-seed-2025", "seed-exhibit-a-purchasers", "Closing", ANSWERS["purchase_math"]["series-seed-2025"]),
                  ("series-a-2026", "spa-exhibit-a-purchasers", "Initial Closing", ANSWERS["purchase_math"]["series-a-2026"]["Initial Closing"]),
                  ("series-a-2026", "spa-exhibit-a-purchasers", "Milestone Closing", ANSWERS["purchase_math"]["series-a-2026"]["Milestone Closing"])]
        names = {i["investor_id"]: i["display_name"] for i in MANIFEST["investors"]}
        mismatches = []
        for round_id, doc_id, closing, expected in checks:
            price = Decimal(next(r for r in MANIFEST["rounds"] if r["round_id"] == round_id)["price_per_share"])
            rows = {r[0]: r for r in schedule_rows(doc_id, closing)[1:]}
            total_shares, total_cash = 0, Decimal(0)
            for row in expected["rows"]:
                computed = price * row["shares"]
                self.assertEqual(str(computed.quantize(Decimal("0.01"))), row["computed"])
                text = rows[names[row["investor_id"]]]
                self.assertEqual(text[1], "{:,}".format(row["shares"]))
                self.assertEqual(text[2], money(row["stated"]))
                self.assertEqual(row["matches"], Decimal(row["stated"]) == computed)
                if not row["matches"]:
                    mismatches.append((closing, row["investor_id"]))
                total_shares += row["shares"]
                total_cash += computed
            total = next(r for k, r in rows.items() if k.startswith("Total"))
            self.assertEqual(total[1], "{:,}".format(total_shares))
            self.assertEqual(expected["total"]["computed"], str(total_cash.quantize(Decimal("0.01"))))
            self.assertEqual(total[2], money(expected["total"]["stated"]))
        self.assertEqual(mismatches, [("Initial Closing", "sycamore")])  # D1 only

    def test_holdings_timeline_reconciles_to_schedules_and_disclosures(self):
        seed = holdings("Series Seed closing")
        initial = holdings("Series A Initial Closing")
        for row in MANIFEST["purchase_schedules"]["series-seed-2025"]["Closing"]:
            self.assertEqual(seed[row["investor_id"]]["series-seed-preferred"], row["shares"])
        for row in MANIFEST["purchase_schedules"]["series-a-2026"]["Initial Closing"]:
            self.assertEqual(initial[row["investor_id"]]["series-a-preferred"], row["shares"])
            self.assertEqual(initial[row["investor_id"]].get("series-seed-preferred"), seed.get(row["investor_id"], {}).get("series-seed-preferred"))
        expected = ANSWERS["capitalization"]["after_series_a_initial_closing"]["by_holder"]
        self.assertEqual(initial, expected)
        names = {i["investor_id"]: i["display_name"] for i in MANIFEST["investors"]}
        names.update({k["key_holder_id"]: k["name"] for k in MANIFEST["key_holders"]})
        disclosure = section_text(parsed(RAW["disclosure-schedule"]), "2.2(c)")
        labels = {"common": "Common", "series-seed-preferred": "Series Seed Preferred", "series-a-preferred": "Series A Preferred"}
        for holder, positions in initial.items():
            for cls, shares in positions.items():
                self.assertIn("%s holds %s %s shares." % (names[holder], "{:,}".format(shares), labels[cls]), disclosure)
        rofr_b = section_text(parsed(RAW["rofr"]), "Schedule B")
        for kh in MANIFEST["key_holders"]:
            self.assertIn("%s — %s shares of Common Stock" % (kh["name"], "{:,}".format(kh["common_shares"])), rofr_b)

    def test_capitalization_statements_and_authorized_capacity(self):
        cap = ANSWERS["capitalization"]["after_series_a_initial_closing"]
        auth = cap["authorized"]
        self.assertEqual(auth["total"], auth["common"] + auth["series_seed_preferred"] + auth["series_a_preferred"])
        self.assertIn("is 44,360,000 shares", RAW["charter"])
        self.assertIn("3,000,000 shares are hereby designated “Series Seed Preferred Stock” and 11,360,000 shares", RAW["charter"])
        self.assertIn("is 33,000,000 shares", RAW["seed-charter"])
        self.assertEqual(cap["total_preferred"], cap["series_seed_preferred"] + cap["series_a_preferred"])
        self.assertEqual(cap["total_outstanding_as_converted"], cap["common"] + cap["total_preferred"])
        self.assertEqual(cap["fully_diluted_spa_basis"], cap["total_outstanding_as_converted"] + cap["stock_plan_reserved_per_spa"])
        self.assertEqual(cap["fully_diluted_disclosure_schedule_basis"], cap["total_outstanding_as_converted"] + cap["stock_plan_reserved_per_disclosure_schedule"])
        milestone = sum(r["shares"] for r in MANIFEST["purchase_schedules"]["series-a-2026"]["Milestone Closing"])
        self.assertEqual(cap["series_a_preferred"] + milestone, auth["series_a_preferred"])
        spa22 = section_text(parsed(RAW["spa"]), "2.2")
        self.assertIn("10,000,000 shares of which are issued and outstanding", spa22)
        self.assertIn("3,000,000 shares have been designated Series Seed Preferred Stock, all of which are issued and outstanding", spa22)
        # D4: the SPA representation and the Disclosure Schedule disagree, and only there.
        self.assertIn("1,800,000", spa22)
        self.assertIn("2,000,000 shares of Common Stock", section_text(parsed(RAW["disclosure-schedule"]), "2.2(b)"))
        total = Fraction(cap["total_preferred"])
        for holder, row in cap["preferred_voting_share"].items():
            self.assertEqual(row["shares"], sum(v for k, v in expected_by(holder).items() if k != "common"))
            self.assertEqual(cents(Fraction(row["shares"]) * 100 / total), row["percent"])

    def test_threshold_answers(self):
        initial = holdings("Series A Initial Closing")
        seed = holdings("Series Seed closing")
        preferred = {h: sum(v for k, v in p.items() if k != "common") for h, p in initial.items()}
        series_a = {h: p.get("series-a-preferred", 0) for h, p in initial.items()}
        by_id = {t["answer_id"]: t for t in ANSWERS["thresholds"]}
        th = MANIFEST["thresholds"]
        self.assertEqual(by_id["T1"]["result"], {h: preferred[h] >= th["major_investor_min_registrable_ira"]
                                                  for h in by_id["T1"]["result"]})
        self.assertEqual(by_id["T2"]["result"], {h: series_a[h] >= th["major_investor_min_series_a_rofr"]
                                                  for h in by_id["T2"]["result"]})
        self.assertEqual(by_id["T3"]["result"], {h: seed[h]["series-seed-preferred"] >= th["major_investor_min_series_seed_seed_ira"]
                                                  for h in by_id["T3"]["result"]})
        self.assertTrue(series_a["cobalt-ridge"] >= th["series_a_director_min_series_a"])
        self.assertTrue(series_a["juniper"] >= th["juniper_side_letter_min_series_a"])
        proceeds = Decimal(MANIFEST["rounds"][1]["price_per_share"]) * sum(series_a.values())
        self.assertGreaterEqual(proceeds, Decimal(th["next_financing_min_gross_proceeds"]))

    def test_consent_answers(self):
        initial = holdings("Series A Initial Closing")
        preferred = {h: sum(v for k, v in p.items() if k != "common") for h, p in initial.items()}
        total = sum(preferred.values())
        share = lambda *hs: Fraction(sum(preferred[h] for h in hs), total)
        by_id = {c["answer_id"]: c for c in ANSWERS["consents"]}
        self.assertFalse(share("cobalt-ridge") > Fraction(1, 2))
        self.assertIs(by_id["C1"]["result"], False)
        self.assertTrue(share("cobalt-ridge", "sycamore") > Fraction(1, 2))
        self.assertFalse(share("cobalt-ridge", "sycamore") >= Fraction(60, 100))
        self.assertEqual(by_id["C2"]["result"], {"charter_definition": True, "ira_restated_60_percent": False})
        self.assertEqual(by_id["C2"]["state"], "unresolved")
        self.assertTrue(share("cobalt-ridge", "fernhill") >= Fraction(60, 100))
        seed = holdings("Series Seed closing")
        seed_total = sum(p["series-seed-preferred"] for p in seed.values() if "series-seed-preferred" in p)
        signers = section_text(parsed(RAW["ira"]), "Signature Page").split("EXISTING INVESTORS:")[1]
        signed = [i for i in MANIFEST["investors"] if i["display_name"] in signers]
        self.assertEqual({i["investor_id"] for i in signed}, {"cobalt-ridge", "sycamore"})
        self.assertTrue(Fraction(sum(seed[i["investor_id"]]["series-seed-preferred"] for i in signed), seed_total) > Fraction(1, 2))
        major_rofr = ["cobalt-ridge", "fernhill"]
        self.assertTrue(Fraction(preferred["cobalt-ridge"], sum(preferred[h] for h in major_rofr)) > Fraction(1, 2))
        milestone = {r["investor_id"]: r["shares"] for r in MANIFEST["purchase_schedules"]["series-a-2026"]["Milestone Closing"]}
        self.assertTrue(Fraction(milestone["cobalt-ridge"], sum(milestone.values())) > Fraction(1, 2))

    def test_waterfall_answers_match_existing_engine(self):
        cap = holdings("Series A Initial Closing")
        group = {"common": "common", "series-seed-preferred": "series_seed", "series-a-preferred": "series_a"}
        holders = {g: {} for g in group.values()}
        for holder, positions in cap.items():
            for cls, shares in positions.items():
                holders[group[cls]][holder.replace("-", "_")] = shares
        securities = {s["security_id"]: s for s in MANIFEST["securities"]}
        for scenario in ANSWERS["waterfall"]["scenarios"]:
            request = {"kind": "waterfall", "net_proceeds": scenario["net_proceeds"],
                       "common": {"common": sum(holders["common"].values())},
                       "preferred": [{"id": group[sid], "shares": sum(holders[group[sid]].values()),
                                      "original_price": securities[sid]["original_issue_price"],
                                      "conversion_price": securities[sid]["conversion_price"], "preference_multiple": 1,
                                      "seniority": 0, "participation": "none", "election": "optional"}
                                     for sid in ("series-seed-preferred", "series-a-preferred")]}
            with self.subTest(scenario=scenario["answer_id"]):
                result = distributions(request, holders)
                self.assertEqual(result["status"], "modeled")
                profile = result["profiles"][0]
                inverse = {v: k for k, v in group.items()}
                self.assertEqual(sorted(inverse[c] for c in profile["converted"]), sorted(scenario["converted"]))
                for g, amount in profile["group_payouts"].items():
                    self.assertEqual(cents(Fraction(amount)), scenario["classes"][inverse[g]])
                for holder, amount in profile["holder_payouts"].items():
                    self.assertEqual(cents(Fraction(amount)), scenario["holders"][holder.replace("_", "-")])
        prefs = ANSWERS["waterfall"]["preference_amounts"]
        self.assertEqual(Decimal(prefs["series-seed-preferred"]), Decimal("0.40") * 3000000)
        self.assertEqual(Decimal(prefs["series-a-preferred"]), Decimal("1.25") * 8160000)
        self.assertIn("on a pari passu basis among the series of Preferred Stock", RAW["charter"])
        self.assertIn("one times (1x) the applicable Original Issue Price", RAW["charter"])


def expected_by(holder):
    return ANSWERS["capitalization"]["after_series_a_initial_closing"]["by_holder"][holder]


class DesignedIssueTests(unittest.TestCase):
    def test_each_designed_issue_is_complete(self):
        issues = {d["id"]: d for d in MANIFEST["designed_issues"]}
        self.assertEqual(set(issues), {"D1", "D2", "D3", "D4", "D5", "D6"})
        for issue_id, issue in issues.items():
            with self.subTest(issue=issue_id):
                for key in ("expected_finding", "why_it_matters", "expected_review_state", "evidence", "owner"):
                    self.assertTrue(issue.get(key))
                self.assertEqual(issue["expected_review_state"], ANSWERS["designed_issue_states"][issue_id])
        self.assertEqual(issues["D6"]["expected_review_state"], "unresolved_missing_evidence")
        self.assertIn("breach", issues["D6"]["do_not_conclude"])
        self.assertTrue(issues["D2"]["ambiguity_preserved"])

    def test_designed_issues_are_real_in_the_text(self):
        ira = section_text(parsed(RAW["ira"]), "1")
        self.assertIn("sixty percent (60%)", ira)
        self.assertIn("a majority of the outstanding shares of Preferred Stock", section_text(parsed(RAW["charter"]), "Part B"))
        self.assertIn("Demand Registration", section_text(parsed(RAW["ira"]), "2.1"))
        self.assertIn("Section 2.1 of the Investors’ Rights Agreement", RAW["side-letter-juniper"])
        pell = RAW["seed-side-letter-pell"]
        self.assertIn("may be waived only by a writing signed by the Investor", pell)
        everywhere = " ".join(v for k, v in RAW.items() if k != "seed-side-letter-pell")
        self.assertNotRegex(everywhere, r"Pell Street[^.]{0,80}(?:waive|exercis|notice)")
        # No unplanned threshold disagreements: every other Requisite Holders use defers to the charter.
        for doc_id in ("voting",):
            self.assertIn("“Requisite Holders” has the meaning given in the Restated Certificate", RAW[doc_id])
        self.assertEqual(sum(1 for raw in RAW.values() if "sixty percent" in raw), 1)


if __name__ == "__main__":
    unittest.main()
