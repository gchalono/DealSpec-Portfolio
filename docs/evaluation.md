# Evaluation and limitations

## Public synthetic reproduction

The included browser workflow uses one fully synthetic HTML agreement. Its extracted candidate set contains five values: one price, two share counts, and two stated cash consideration amounts. The visible workflow accepts the schedule candidates, binds each row to exact mapped source text, calculates both rows, exports a source-linked provisional report, reopens it after application restart, and invalidates it after document bytes change.

Expected deterministic arithmetic:

| Scenario | Arithmetic | Difference from stated | Status |
|---|---:|---:|---|
| Initial | 10 × USD 2.01 = USD 20.10 vs USD 20.00 | +USD 0.10 | Provisional; not verified |
| Milestone | 5 × USD 2.01 = USD 10.05 vs USD 10.00 | +USD 0.05 | Conditional scenario; same-price assumption |

The synthetic test is a reproducibility demonstration, not a statistical quality benchmark. It does not establish extraction recall, legal interpretation accuracy, or assurance coverage.

## Established engineering evidence

- Hosted integration run 51758194901 passed on exact source candidate `deb7c3cba25fad8b77842b6af1992e6f2ddaf2bf`.
- Hosted integration run 51848273460 passed on the identical-tree merge commit used for PR #107 integration.
- Independent auditor PASS for RR-01–RR-04 on exact source candidate `deb7c3cba25fad8b77842b6af1992e6f2ddaf2bf`, bounded to portfolio schedule review.
- That independent acceptance included authentic document workflow, selected evidence gating, readable conclusions, bounded validation errors, persistence, and invalidation. Private source documents and audit workfiles are intentionally not distributed in this repository.

These checks do not represent independent financial assurance or commercial readiness. No independently demonstrated LLM extraction is claimed.
