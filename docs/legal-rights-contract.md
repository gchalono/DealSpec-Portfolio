# Contractual rights analysis — output contract

Schema: **`dealspec-legal-rights-0.1`** (canonical) and **`dealspec.rights_analysis.v1`** (presentation view).

Producer: `dealspec/vertical/legal_rights.py` (`analyze_report(report, reviews=None)` / `analyze_documents(documents, reviews=None, snapshot_id=None)`).
Presentation view: `dealspec/vertical/legal_rights_view.py` (`presentation_view(analysis, synthetic=None)`).

HTTP (read-only, session-bound in the public demo; never allocates a demo session):

| Route | Returns |
|---|---|
| `GET /api/legal-rights` | canonical `dealspec-legal-rights-0.1` for the current snapshot |
| `GET /api/rights-analysis` | `dealspec.rights_analysis.v1` projection for the rights interface |

## What it is and is not

* Deterministic, literal clause recognition over the **ingested** documents of the current snapshot (`extraction.ingest_document` shape). No LLM, no network, no paid inference.
* Every structured value carries an exact span `{document_id, section_id, start, end, quote, raw_sha256}` with `quote == document.text[start:end]` (normalized Unicode code-point offsets, same as the existing evidence contract).
* Extraction is **not** legal verification. `assurance_eligible` is always `false`. A human review record changes `review.state` only; it never changes the evidence-derived `status` and never produces a "verified" conclusion. Reviewer names are not authenticated.
* Fail closed: unrecognised drafting → `ambiguous`; no recognised clause → `missing` ("not established", never "the right does not exist"); unreadable projections (`projection_state != "available"`) are never read.

## Inputs

* `documents[]`: `{id, role, raw_sha256, projection_state, text, sections[{id,start,end,text}]}`. A section whose `text` does not equal `document.text[start:end]` is skipped.
* Roles treated as **operative agreements**: `charter, spa, ira, voting, rofr, side, consent`. Other roles (`ic`, `other`, …) can be read and compared but never confer or impose rights and never establish holdings.
* Clauses: one per projected line. A leading `[4.2]`, `4.2`, or `Section 4.2` sets the clause label. A labelled line with no operative language (e.g. an HTML heading `3.1 Delivery of Financial Statements`) is a heading; following unlabelled paragraphs inherit its label.
* Holdings: one sentence per position in an operative document — `Northstar Ventures Fund I LP holds 2,000,000 Series B Preferred shares.` Purchase schedules are not treated as holdings.
* Optional `reviews`: `{finding_id: {fingerprint, reviewer, reviewed_at, decision: confirmed|rejected|needs_changes, rationale, conclusion?}}`.

## Canonical output (`dealspec-legal-rights-0.1`)

```text
{
  schema, status: "analysis_review_only", assurance_eligible: false,
  snapshot_id, packet_fingerprint, categories[10],
  documents_considered[{document_id, role, raw_sha256, projection_state, read, operative_role, execution_qualifier}],
  investors[{name, holdings[{security_class, shares, evidence}], holdings_state: "stated"|"missing"}],
  findings[Finding], investor_matrix[MatrixRow], interactions[Interaction],
  coverage[{category, label, state: "found"|"not_found_in_supplied_documents"|"expected_document_not_supplied", finding_ids, statuses?, documents_searched?}],
  counts{supported, ambiguous, missing, conflicting, human_reviewed, review_stale},
  limitations[]
}
```

### Finding

| Field | Meaning |
|---|---|
| `id` | Stable `"<document_id>:<clause label>:<subtype>"` (missing: `"missing:<category>"`). Duplicates get `#n`. |
| `fingerprint` | SHA-256 over category, subtype, document hash and **all** cited spans (operative + qualifying). Any source change → new fingerprint → prior review becomes `review_stale`. |
| `category` / `category_label` | One of the 10 categories below. |
| `subtype` | e.g. `preference`, `participation`, `conversion`, `deemed_conversion`, `price_adjustment`, `exempted_securities`, `information_rights`, `inspection_rights`, `participation_right`, `participation_exclusions`, `board_designation`, `observer`, `consent_right`, `rofr`, `co_sale`, `exempt_transfers`, `drag_along`, `demand_registration`, `piggyback_registration`, `registration_expenses`, `mfn`, `side_letter_right`. |
| `level` | `company_obligation` · `class_right` · `investor_specific` · `threshold_conditioned` (beneficiary set defined by an ownership threshold, e.g. Major Investor). |
| `threshold_conditioned` | `true` if the right depends on an ownership threshold (also for named rights such as a board seat held "for so long as X holds at least N shares"). |
| `beneficiaries[]` / `bound_parties[]` | `{party, kind: named_investor|defined_class|security_class|all_holders|approval_holders|company, evidence}`. |
| `operative_rule` | `{text, evidence}` — verbatim clause text. |
| `summary` | DealSpec template sentence (`summary_source: "dealspec_template_not_source_text"`); never present it as quoted source. |
| `conditions[]` | `{kind: ownership_threshold|timing|limitation|other, text, evidence, …}`; ownership rows carry `scope: holder|class_outstanding`, `min_shares`, `security_class`, `holder?`. |
| `thresholds[]` | **One row per approving body**, never collapsed: `{approving_body, security_class?, measure, value, comparator, fraction, basis, source: clause|definition, evidence, definition_evidence?, unresolved?, item?}`. Board approval has `value: null` and states that the vote standard is not given. |
| `exceptions[]` | `{text, evidence, via?, items?}` — `via` names the qualifying clause when the exception lives elsewhere (e.g. `charter:5.5`). |
| `fields{}` | Category-specific values, each `{value, evidence}` (see below). |
| `qualifying_provisions[]` | Clauses bound to this finding because they expressly reference it (`kind: exception|limitation|related`). |
| `governing_document` | `{document_id, role, section_id, label, operative_role}`. |
| `source_spans[]` | Operative span first, then qualifying spans. |
| `modified_by[]` | `{finding_id, relation: side_letter_override|amendment, scope}`. |
| `conflicts_with[]` | `{finding_id, interaction_id}`. |
| `interactions[]` | Interaction ids touching this finding. |
| `status` | `supported` · `ambiguous` · `missing` · `conflicting`. |
| `review` | `{state: unreviewed|human_reviewed|review_stale, reviewer?, reviewer_authenticated: false, reviewed_at?, decision?, rationale?, conclusion?, detail?, rejected_review_record?}`. |
| `uncertainty[]`, `missing_fields[]` | Explicit gaps (undefined terms, unresolved references, draft source, non-operative source…). |
| `assurance_eligible` | Always `false`. |

Category-specific `fields`:

* **liquidation_preference** — `preference_multiple`, `security_class`, `senior_to[]`, `junior_to[]`, `pari_passu_with[]`, `dividends_included`; participation: `participation` (`capped_participating|full_participating`), `participation_cap_multiple`, `participating_classes[]`, `non_participating_classes[]`; `deemed_conversion`; `conversion`, `conversion_ratio_rule`.
* **anti_dilution** — `formula`, `security_class`, `trigger`; exempted securities as enumerated `exceptions` (also copied onto the price-adjustment finding with `via`).
* **information_inspection** — `deliverables[{item, days, period, evidence}]`, `scope`.
* **pro_rata** — `allocation`, `covered_securities`; exclusions bound as `exceptions`.
* **board_governance** — `designations[{designating_party, seats, kind, observer?, evidence}]`, `voting_obligation`.
* **protective_provisions** — `restricted_actions[{key, text, evidence}]` + `thresholds`.
* **transfer_rofr_cosale** — `refusal_holders[{party, priority, evidence}]`, `allocation`.
* **registration** — subtype + `thresholds` for demand.
* **side_letter_mfn** — `affects_category`, `timing`, `allocation`; MFN: `mfn_scope`, `remedy`.
* **drag_along** — `fields.drag_along`:

```text
{
  triggering_approvals[ThresholdRow + item],      # one row per approver, e.g. (a) Board, (b) majority Preferred, (c) 60% Series B
  approval_combination: "all_required"|"any_sufficient"|"single"|"unclear",
  triggering_party_label?: {value: "Selling Investors", evidence},
  covered_transactions[{term, evidence, definition?: {text, items[], evidence}, unresolved?}],
  bound_stockholders[{party, kind, evidence}],
  obligations[{kind: vote_in_favor|vote_against_competing|execute_documents|waive_appraisal|transfer_or_deposit, text, evidence}],
  conditions[], limitations[{text, items[], evidence, via}],   # e.g. reps limited to title/authority, several liability capped
  exceptions[{text, evidence, via}], exception_overrides[ThresholdRow]?
}
```

### MatrixRow (investor-specific analysis)

`{investor, finding_id, category, role: beneficiary|bound|approver, applicability: applies|does_not_apply|conditional_unknown, reason, evidence[]}`

* Named rights apply only to the named investor (and are tested against any holder-specific ownership condition).
* Major Investor / class rights are computed from stated holdings only. Missing holdings, unresolved definitions, unmeasurable measures (e.g. Registrable Securities without a conversion rule) or affiliate aggregation below threshold → `conditional_unknown`.
* Approval rows say whether the investor participates in the vote; DealSpec does not compute blocking or approval power.
* Exclusion clauses and missing findings have no matrix rows. Non-operative sources are always `conditional_unknown`.

### Interaction

`{id, kind, intentional, from_finding, to_finding, explanation, evidence[], status}`

| kind | intentional | Meaning |
|---|---|---|
| `side_letter_override` | `true` | Side letter says "Notwithstanding Section X of <agreement>" — intentional modification, not a conflict. |
| `amendment` | `true` | "Section X … is hereby amended" (scope recorded, e.g. "solely as to <investor>"). |
| `supplement` | `null` | Investor-specific side-letter right in the same area as a general right, with no stated relationship — additive pending review. |
| `cross_reference` | `null` | Express reference or "as defined in" link. |
| `mfn_election_candidate` | `null` | Another in-scope investor's side-letter right the MFN holder may be offered; "more favorable" and exclusions need human review. Never an automatic grant. |
| `reference_mismatch` | `false` | An express override/amendment points at a provision on a different subject (likely drafting error); no override applied, both findings `ambiguous`. |
| `conflict` | `false` | Same class/term, different values across documents, no amendment/override link. Both findings `conflicting`; DealSpec does not decide which governs (non-operative source is named). |

## Categories

`liquidation_preference, anti_dilution, information_inspection, pro_rata, board_governance, protective_provisions, transfer_rofr_cosale, drag_along, registration, side_letter_mfn`

## Presentation view (`dealspec.rights_analysis.v1`)

Pure projection requested by the rights interface workstream. Mapping:

* `status`: `available` if any non-missing finding, else `insufficient_evidence` (never placeholder analysis); `unavailable` if no canonical analysis.
* `rights[].status`: `conflicting → disputed`, `ambiguous → insufficient_evidence`, threshold/limitation-conditioned `supported → conditional`, else `supported`.
* `rights[].holders.investor_ids`: matrix rows with `applies`.
* `rights[].advanced`: canonical status, level, review state, fingerprint, uncertainty, full per-investor applicability.
* `drag_along.fields.*.statements[]`: exact quoted text with evidence; the first approvals statement states whether all approvals are required.
* `issues[]`: conflicts and reference mismatches (`conflict`), MFN candidates and supplements (`unresolved`), ambiguous findings (`uncertainty`), missing categories (`missing_document`).
* Every statement has ≥1 evidence span; statements without evidence are dropped.

## Known limitations

* Recognisers target conventional US venture drafting (NVCA-style phrasing). Different drafting falls to `ambiguous`/`missing` rather than being guessed.
* One clause per projected line; clauses spanning several paragraphs are recognised per paragraph only.
* No dates/effectiveness timeline, termination events, affiliate aggregation, transfers after closing, or vote outcomes.
* Conflict detection compares preference multiples, participation, anti-dilution formulas, drag-along approval sets and protective-provision thresholds on overlapping subject matter. Other inconsistencies are not detected.
* Rights reviews are accepted as an analysis input but not yet persisted by the server (follow-up: a reviewed-rights record keyed by finding `fingerprint`).
