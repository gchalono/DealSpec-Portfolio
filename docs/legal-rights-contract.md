# Contractual rights analysis — output contract

Schema: **`dealspec-legal-rights-0.1`** (canonical) and **`dealspec.rights_analysis.v1`** (presentation view).

Producer: `dealspec/vertical/legal_rights.py` (`analyze_report(report, reviews=None)` / `analyze_documents(documents, reviews=None, snapshot_id=None)`).
Presentation view: `dealspec/vertical/legal_rights_view.py` (`presentation_view(analysis, synthetic=None)`).

HTTP (read-only, session-bound in the public demo; never allocates a demo session):

| Route | Returns |
|---|---|
| `GET /api/legal-rights` | canonical `dealspec-legal-rights-0.1` for the current snapshot |
| `GET /api/rights-analysis` | `dealspec.rights_analysis.v1` projection (legacy; the rights UI consumes the canonical route) |
| `GET /api/consent-analysis[?investor=NAME]` | `dealspec-consent-analysis-0.1`: all six actions |
| `GET /api/legal-compare?investor=A&investor=B[...]` | `dealspec-investor-comparison-0.1` (2–4 investors) |
| `GET /api/rights-history` | `dealspec-rights-history-0.1` |
| `POST /api/ask` `{question, snapshot_id, investors?[], round_id?}` | `dealspec-legal-answer-0.1` (allow-listed in the public demo: deterministic and session-bound) |

## What it is and is not

* Deterministic, literal clause recognition over the **ingested** documents of the current snapshot (`extraction.ingest_document` shape). No LLM, no network, no paid inference.
* Every structured value carries an exact span `{document_id, section_id, start, end, quote, raw_sha256}` with `quote == document.text[start:end]` (normalized Unicode code-point offsets, same as the existing evidence contract).
* Extraction is **not** legal verification. `assurance_eligible` is always `false`. A human review record changes `review.state` only; it never changes the evidence-derived `status` and never produces a "verified" conclusion. Reviewer names are not authenticated.
* Fail closed: unrecognised drafting → `ambiguous`; no recognised clause → `missing` ("not established", never "the right does not exist"); unreadable projections (`projection_state != "available"`) are never read.

## Inputs

* `documents[]`: `{id, role, raw_sha256, projection_state, text, sections[{id,start,end,text}]}`. A section whose `text` does not equal `document.text[start:end]` is skipped.
* Roles treated as **operative agreements**: `charter, spa, ira, voting, rofr, side, consent`. Other roles (`ic`, `other`, …) can be read and compared but never confer or impose rights and never establish holdings. The one exception is a document of role `other` whose display name is a **Disclosure Schedule**. It is the company's stated capitalization for the purchase agreement, so it may establish holdings and outstanding counts, but never rights.
* Clauses: one per projected line. A leading `[4.2]`, `4.2`, or `Section 4.2` sets the clause label. A labelled line with no operative language (e.g. an HTML heading `3.1 Delivery of Financial Statements`) is a heading; following unlabelled paragraphs inherit its label.
* Holdings: one sentence per position in an operative document — `Northstar Ventures Fund I LP holds 2,000,000 Series B Preferred shares.` Purchase schedules are not treated as holdings. Only holders of preferred stock are investors; stated common holdings (founders, Key Holders) are kept for approval thresholds.
* Outstanding counts: `N shares of <class> are issued and outstanding`, or a `Total outstanding immediately following the Initial Closing: N shares of <class>, …` line. Counts stated "immediately prior to the Closing" are dropped for any class that has a post-closing count.
* Enumerated items projected as their own lines (`(a) …`, `(b) …`) belong to the lead-in line ending in `:` that introduces them. Recognisers read them as that clause's items (restricted actions, drag-along obligations and conditions, board seats, information deliverables), and each item is cited from its own line.
* `“X” has the meaning given in the Restated Certificate` takes X's definition from the named agreement type instead of reporting competing definitions.
* Below a Major Investor threshold whose definition aggregates affiliates → `does_not_apply` only when the stated holdings sum exactly to the stated outstanding count of every class held, so no unlisted holder exists. Otherwise → `conditional_unknown`.
* Optional `reviews`: `{finding_id: {fingerprint, reviewer, reviewed_at, decision: confirmed|rejected|needs_changes, rationale, conclusion?}}`.

## Canonical output (`dealspec-legal-rights-0.1`)

```text
{
  schema, status: "analysis_review_only", assurance_eligible: false,
  snapshot_id, packet_fingerprint, categories[12],
  documents_considered[{document_id, role, raw_sha256, projection_state, read, operative_role, execution_qualifier,
                        effective_date, effective_date_state, effective_date_evidence[]}],
  outstanding{<security class>: [{shares, evidence}]},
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
* Major Investor / class rights are computed from stated holdings only. Missing holdings, unresolved definitions, unmeasurable measures (e.g. Registrable Securities without a conversion rule) or affiliate aggregation below threshold (unless the stated holdings cover every outstanding share; see Inputs) → `conditional_unknown`.
* Approval rows say whether the investor participates in the vote. Blocking positions are computed only by the consent analysis, from stated holdings and stated outstanding shares.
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
| `defined_term_inconsistency` | `false` | The same defined term is defined differently in two agreements (e.g. "Requisite Holders" majority vs 60%). Each agreement's provisions use its own definition; `from_finding: null`, `term`, `affected_findings[]`. |

## Categories

`liquidation_preference, anti_dilution, information_inspection, pro_rata, board_governance, protective_provisions, transfer_rofr_cosale, drag_along, registration, side_letter_mfn, voting_consent, amendment_waiver_termination`

Termination clauses ("The covenants in Sections 3 and 4 shall terminate upon …", "This letter shall terminate when X holds fewer than N shares") are findings in `amendment_waiver_termination` and are also attached as `conditions[{kind: "termination", via, trigger, min_shares?}]` to the rights they end.

## Presentation view (`dealspec.rights_analysis.v1`)

Pure projection requested by the rights interface workstream. Mapping:

* `status`: `available` if any non-missing finding, else `insufficient_evidence` (never placeholder analysis); `unavailable` if no canonical analysis.
* `rights[].status`: `conflicting → disputed`, `ambiguous → insufficient_evidence`, threshold/limitation-conditioned `supported → conditional`, else `supported`.
* `rights[].holders.investor_ids`: matrix rows with `applies`.
* `rights[].advanced`: canonical status, level, review state, fingerprint, uncertainty, full per-investor applicability.
* `drag_along.fields.*.statements[]`: exact quoted text with evidence; the first approvals statement states whether all approvals are required.
* `issues[]`: conflicts and reference mismatches (`conflict`), MFN candidates and supplements (`unresolved`), ambiguous findings (`uncertainty`), missing categories (`missing_document`).
* Every statement has ≥1 evidence span; statements without evidence are dropped.

## Consent analysis (`dealspec-consent-analysis-0.1`)

Producer: `legal_consent.analyze_action(analysis, action, investor=None)`; route payload `legal_api.consent_payload`.

```text
{schema, status, snapshot_id, investor, assurance_eligible: false,
 actions[{action_key: new_financing|sale_of_company|charter_amendment|senior_securities|board_change|liquidation,
          label, completeness: complete|conditional|unresolved,
          approval_groups[{approving_body, security_class, threshold, value (= threshold), comparator, basis, threshold_row, matched_actions[{text, evidence}],
                           source_finding, finding_status, review_state, condition_state: applies|conditional_unknown, condition_notes[],
                           evidence[], veto_holder?, investor_position?{state: can_block_alone|cannot_block_alone|indeterminate|not_this_investor,
                           can_approve_alone?, investor_shares?, class_outstanding?, reason, evidence[]}}],
          approval_combination: all_of|single|none_identified, approval_combination_note,
          investor_consents[MatrixRow], conditions[], exceptions[], missing_prerequisites[{text}], related_provisions[],
          supporting_finding_ids[], conclusion: approvals_identified_not_authorized|insufficient_evidence|no_contractual_approval_identified_in_supplied_documents,
          conclusion_text}]}
```

* `completeness` describes the evidence for the documented requirements, not whether they were met. `missing_prerequisites` always includes the standing gap (corporate law, bylaws, agreements not supplied, vote outcomes).
* Blocking uses exact fractions of stated holdings over stated outstanding shares of the voting class, as-converted at one vote per preferred share (stated as an assumption). Missing counts → `indeterminate`.
* Never states that an action is authorized.

## Investor comparison (`dealspec-investor-comparison-0.1`)

`compare_investors(analysis, investors)` → `{investors[], rows[{finding_id, category, subtype, summary, classification, explanation, finding_status, per_investor{name: {applicability, reason, modified_by[], evidence[]}}, evidence[]}], not_applicable_to_selected[], not_established_categories[], counts}`.

| classification | Rule |
|---|---|
| `same_right` | applies to every selected investor on identical terms |
| `different_right` | applies to some but not others because of class/threshold, or applies to all with investor-specific modifications (side letters, amendments) or separate per-investor grants |
| `investor_specific` | a right granted by name to one selected investor |
| `conditional_difference` | applies to some, `conditional_unknown` for others |
| `indeterminate` | the finding is conflicting/ambiguous, or applicability is unknown for all |

## Rights history (`dealspec-rights-history-0.1`)

`legal_compare.rights_history(rounds)` with `rounds = [{round_id, label, documents, effective_date?}]` (chronological); route payload `legal_api.history_payload(report)`.

Rounds come from Claude 2's `report.financing_history.rounds[].documents[]`, a report-level `rounds[{round_id, label, effective_date?, document_ids[]}]` manifest, or per-document `round_id`. Without any of them the packet is one round (`status: "single_round_only"`, no change asserted).

Superseded documents are removed from the current view (`round_scope.superseded_documents[{document_id, by, basis, evidence_text}]`) when:
* `basis: "document_text"`: a later document says so ("supersedes …", or "the Prior Agreement shall be amended and restated in its entirety and superseded by this Agreement", with "Prior Agreement" resolved through its definition); or
* `basis: "packet_metadata"`: the packet index lists the earlier document in a later document's `supersedes`. A restated charter replaces the prior charter without saying so. History events that rely on this carry the uncertainty "Supersession is taken from the packet index, not from express language in the agreement text."

A provision restated with a wider or narrower set of classes is matched across rounds (`modified`) when the category, subtype and agreement type agree and the classes overlap, or when it is the only candidate. Named-investor rights still need an exact match.

```text
{schema, status, rounds[{round_id, label, effective_date, effective_date_state, snapshot_fingerprint, counts, documents[{document_id, raw_sha256, role}]}],
 ordering_uncertainty[], counts{added, modified, continued, terminated, waived, indeterminate},
 events[{investor|null, beneficiary, category, subtype, round_id, change, basis: operative_provision|amendment|superseding_agreement|waiver|absence_only,
         finding_ref{round_id, finding_id, fingerprint}|null, prior_finding_ref|null, explanation, changed_terms[], evidence[], prior_evidence[], uncertainty[]}]}
```

* `terminated` / `waived` only with express termination, waiver or supersession language in the later round (evidence attached).
* A right missing from a later round with nothing addressing it → `indeterminate`, `basis: absence_only`. **Omission is never termination.**
* A later-round provision whose document type was not supplied for the earlier round → `indeterminate` (cannot tell if it is new).
* Dates in clauses that reference other instruments (e.g. "supersedes the Prior Investors' Rights Agreement dated as of …") are not taken as the document's own date.

## Ask DealSpec (`dealspec-legal-answer-0.1`)

`legal_qa.answer_question(analysis, documents, question, investors=None, round_id=None, history=None, interpreter=None)`.

```text
{schema, question, snapshot_id, status: answered|insufficient_evidence|out_of_scope,
 mode: deterministic_demo|live_model, mode_note, intent, scope{investors[], round_id},
 answer{paragraphs[{text, citations[Evidence], basis: source|derived|limitation|model_interpretation, supported}], grounding_paragraphs?},
 conditions[], exceptions[], uncertainty[{text}], supporting_finding_ids[], consent_conclusion?,
 review{state: unreviewed|human_reviewed|model_generated}, interpretation?, provenance{engine, analysis_schema, packet_fingerprint, document_versions[]},
 assurance_eligible: false, disclaimer}
```

* **Default `deterministic_demo`.** Fixed rules route the question to the category, consent, comparison, history or conflict analysis and compose the answer from findings. No model is called, and `mode_note` says so.
* Every citation is re-verified (`quote == text[start:end]`, matching `raw_sha256`); failures are removed and reported.
* Payout, valuation and ownership questions → `out_of_scope`, pointing to the financial analysis. Unrelated questions → `out_of_scope`.
* `review.state` is `human_reviewed` only when every supporting finding has a matching review record.

## AI legal analysis (`dealspec-ai-legal-analysis-0.1`, `legal_ai.py`)

This is the primary narrative layer for the Larkspur demo. It was adopted under the user's simplified, prompt-driven AI decision.

* **One model pass.** A single prompt contains every packet document and asks for plain-language sections tagged by UI area: `economics`, `rights`, `consents`, `compare`, `history`, `investors` and `issues`. Purchaser tables with no text projection are shown to the model for reading but cannot be cited.
* **Cache.** The output is stored in `dealspec/vertical/ai_cache/legal_analysis.json`. `GET /api/ai-legal-analysis` serves it only when its `packet_key` matches the current document versions; otherwise the status is `stale` or `unavailable`. The public demo makes no live call.
* **Section shape.**

  ```text
  {id, ui, topic, title, investors[], round_id|null, explanation, uncertainty|null, supported,
   references[{document_id, section_id, start, end, quote, raw_sha256, label?}], unmatched_references[]}
  ```

  `label` is the nearest numbered clause heading. It is a navigation aid, not a citation.
* **Safeguards.** Each reference quote must occur in the cited document, ignoring whitespace and quote style. Ellipses are allowed if each fragment occurs, in order. A quote that diverges after its first 40 characters resolves to the document's own sentence. The returned `quote` is always the document text. Unmatched quotes are dropped and listed, and a section with no matched reference is marked `supported: false`. Output is labelled provisional AI analysis, not legal advice. Financial figures come from the deterministic engines; the prompt forbids new arithmetic.
* **Ask DealSpec (`POST /api/ask`).**
  * Answers come from a cached answer for the question and packet, then a live model call if enabled, then the rule-based answer.
  * The model sees the same documents plus the cached analysis as context, and must quote the documents.
  * Live calls need `OPENAI_API_KEY` on the server. In the public demo they also need `DEALSPEC_OPENAI_PUBLIC_ASK=1`.
  * `GET /api/ask-suggestions` returns `{questions: [...]}`: the suggested questions in `ai_cache/suggested_questions.json` that have a stored answer for exactly the current documents. Use them as sample prompts so the public demo answers without a live call.
* **Spend.** `ai_cache/spend_ledger.json` records every call. A call is refused if spend so far plus its worst-case cost would exceed `DEALSPEC_OPENAI_BUDGET_USD`, which is hard-capped at $10. A failed call is charged at its worst case. Models without a built-in price need `DEALSPEC_OPENAI_PRICE_IN/OUT`; the operator sets a deliberately high assumption, so the ledger over-counts rather than under-counts.
* **Generation.** Run `python -m dealspec.vertical.legal_ai [--model M] [--max-tokens N] [--questions ai_cache/suggested_questions.json] [--skip-analysis]` against the public-demo packet.

## Known limitations

* Recognisers target conventional US venture drafting (NVCA-style phrasing). Different drafting falls to `ambiguous`/`missing` rather than being guessed.
* One clause per projected line; clauses spanning several paragraphs are recognised per paragraph only.
* Effective dates are read from "effective/dated as of <Month D, YYYY>" statements only. No affiliate aggregation, transfers after closing, or vote outcomes.
* Conflict detection compares preference multiples, participation, anti-dilution formulas, drag-along approval sets and protective-provision thresholds on overlapping subject matter. Other inconsistencies are not detected.
* Rights reviews are accepted as an analysis input but not yet persisted by the server (follow-up: a reviewed-rights record keyed by finding `fingerprint`).
