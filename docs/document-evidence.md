# Financing documents, history and source evidence

Owner: Claude 2. Contracts: `dealspec-sample-packet-0.2`, `dealspec-source-citation-0.2`,
`dealspec-financing-history-0.1`, `dealspec-expected-answers-0.1`.

Everything here is **fictional sample material**. No document is executed, filed or reviewed by counsel. Nothing is legal advice.

## 1. The canonical dataset

`examples/synthetic_financing/packet/` holds one fictional company, Larkspur Robotics, Inc. (`company_id: larkspur-robotics`), across two rounds.

| Round (`round_id`) | Document ID | Document | Version status |
|---|---|---|---|
| Series Seed (`series-seed-2025`), Mar 12, 2025, $0.40 | `seed-spa` | Series Seed Stock Purchase Agreement | historical |
| | `seed-exhibit-a-purchasers` | Schedule of Purchasers (table, review-only projection) | historical |
| | `seed-charter` | Amended and Restated Certificate (effective Mar 11, 2025) | superseded by `charter` |
| | `seed-ira` | Investors’ Rights Agreement | superseded by `ira` |
| | `seed-side-letter-pell` | Side Letter — Pell Street | §2 terminated; §1 unresolved (D6) |
| Series A (`series-a-2026`), Nov 18, 2026, $1.25 | `spa` | Series A Stock Purchase Agreement | current |
| | `spa-exhibit-a-purchasers` | Schedule of Purchasers (Initial and Milestone closings) | current |
| | `charter` | Second A&R Certificate (effective Nov 17, 2026) | current |
| | `ira` | Amended and Restated IRA | current |
| | `voting`, `rofr` | Voting Agreement; ROFR and Co-Sale Agreement | current |
| | `disclosure-schedule` | Disclosure Schedule (excerpt) | current |
| | `side-letter-juniper`, `management-rights-cobalt` | Side letters | current |

`packet.json` holds the following. Every relationship carries the quoted express clause it rests on:

- Securities, rounds and closings.
- Investors with stable IDs (`cobalt-ridge`, `pell-street`, `sycamore`, `fernhill`, `juniper`) and their name variants.
- Key holders and the holdings timeline.
- Document versions and dates (`date_basis` says where each date comes from).
- Relationships `R1`–`R11`.
- `referenced_documents_not_included`.
- Designed issues `D1`–`D6`.

Nothing is inferred from silence. An unresolved legal effect stays `unresolved` (see R11 and D6).

`expected_answers.json` is the **single reviewed answer set**:

- Cap tables, purchase math and threshold tests.
- Consent outcomes (`C1`–`C8`).
- Exit waterfalls (`W1`–`W4`, from the existing `stakeholder_waterfall` engine).
- Rights by investor across rounds.
- Side-letter status.
- Ask DealSpec reference answers (`Q1`–`Q10`).

Each item has a `state`:

- `determined`: follows from express text and arithmetic.
- `provisional`: a reasonable reading that depends on interpretation.
- `unresolved`: cannot be determined from the packet.

`tests/test_financing_packet.py` recomputes every value.

## 2. Citation contract `dealspec-source-citation-0.2`

```jsonc
{
  "schema": "dealspec-source-citation-0.2",
  "citation_id": "sha256(document_id|raw_sha256|start|end)",
  "company_id": "larkspur-robotics", "round_id": "series-a-2026", "round_name": "Series A",
  "document_id": "ira", "document_title": "Amended and Restated Investors’ Rights Agreement",
  "short_title": "Amended and Restated Investors’ Rights Agreement", "document_type": "investors_rights_agreement",
  "revision": {"raw_sha256": "…", "snapshot_id": "…", "packet_version": "2026-12-26.2",
               "status": "Sample document — fictional", "current_in_workspace": true,
               "version_label": "Execution version (sample)", "version_status": "current",
               "execution_date": "2026-11-18", "effective_date": "2026-11-18", "date_basis": "…",
               "supersedes": "seed-ira", "superseded_by": null, "exhibit_of": "spa"},
  "relationships": ["R2", "R3", "R5", "R8", "X-ira"],
  "provenance": {"synthetic": true, "label": "Sample document — fictional, unexecuted, unfiled"},
  "section": {"id": "3.1", "label": "Section 3.1", "heading": "Delivery of Financial Statements",
              "path": ["3", "3.1"], "anchor": "ira/3.1"},
  "span": {"start": 6814, "end": 6847, "unit": "decoded Unicode code points in original bytes",
           "quote": "Delivery of Financial Statements.", "exact": true},
  "display": "Amended and Restated Investors’ Rights Agreement § 3.1 — Delivery of Financial Statements"
}
```

Section IDs are derived from literal headings:

- Numbered sections: `1`, `2.11`, `2.2(b)`.
- Charter sections: `Part B`, `B.3.3`, `Article Fourth`.
- `Schedule A`, `Signature Page`, `Exhibits`.
- `Preamble` for text before the first heading.
- Schedule tables use their heading, for example `Initial Closing`.

## 3. Where consumers get it

| Need | Source |
|---|---|
| Readable label for any report evidence ref | `window.DealSpecEvidence.label(ev)` |
| Full citation for a report evidence ref (projection offsets) | `DealSpecEvidence.resolve(ev).citation`. In Python, `expand_citation(report["citation_index"], "doc:start:end")` |
| Open the passage in the viewer | `DealSpecEvidence.open({document_id, section_id?, start?, end?, quote?, raw_sha256?, span?, origin})` |
| Citation for an exact quote (Python) | `document_library.cite(report, raw_by_id, document_id, section_id, quote)`. Raises `ValueError` when the section is unknown or the quote is absent or ambiguous |
| Rounds, relationships, designed issues, holdings | `report.financing_history` (in `/api/snapshot`). Every evidence item is a resolved citation or `{state: "unresolved", reason}` |
| Document → round index (shell and rights analysis) | `financing_history.documents[{document_id, round_id, …version fields}]` (flat copy of `rounds[].documents`); `rounds[].security_class_id` and `securities[].security_class_id` alias `security_id`; `rounds[].closing_date` is the first closed closing |
| Reviewed answers | `document_library.load_expected_answers()` |
| Canonical investors in the current round's schedule (contract C1) | `report.investors` (Series A buyers, `buyer_number` 1–4). Cross-round: `financing_history.investors` |
| A document's round, version and dates | `report.documents[]` fields: `round_id`, `round_name`, `version_status`, `execution_date`, `effective_date`, `supersedes`, `superseded_by`, `exhibit_of` |
| Viewer data, current or historical | `GET /api/document?id=<document_id>[&raw_sha256=<64 hex>]` |

**Historical versions.** A citation whose `raw_sha256` differs from the current document is never redirected to the current text. Two things enforce this:

- **Viewer.** `DealSpecEvidence.open` requests that exact stored version, which comes from this workspace's append-only `document_versions`. It shows the version with an "Earlier version" banner (`current_in_workspace: false`). If the version is not stored, it says so and offers the current version only as an explicit choice.
- **Index.** `build_index` skips refs whose hash does not match the current document.

**Fail-closed rules.** The following return `404` or `unresolved`; nothing is substituted:

- A missing document, unknown section, or absent or ambiguous quote.
- A malformed `raw_sha256` or an unknown version.
- Extra query parameters.

## 4. Known limitations

- The generic extractor is single-series, so `original_issue_price` is reported as `disputed`: the charter states both $1.25 (Series A) and $0.40 (Series Seed). Per-series values are in `packet.json` `securities` and `expected_answers.json`.
- Schedules of Purchasers are HTML tables, so they project as review-only. Purchase candidates come from the table reader (`review_only_candidates`). Seed candidates carry `document_id = seed-exhibit-a-purchasers`; filter by `report.documents[].round_id`.
- Signature pages are unsigned placeholders. "Execution version" means the drafted final form of a sample, not an executed agreement.

## 5. Provenance

All text is original drafting for DealSpec. Structure follows common US venture financing practice:

- [NVCA model legal documents](https://nvca.org/model-legal-documents/): structural reference only. No republication licence was confirmed, so no text is reproduced.
- [Series Seed documents](https://github.com/seriesseed/equity): CC0. Consulted for structure only.

No authentic or private document, and nothing from the private DealSpec repository, is copied.
