# Resume and interview notes

## Resume bullets

- Built DealSpec, a local-first legal-financial product prototype that converts venture financing terms into source-linked, scope-bound inputs and auditable provisional calculations.
- Combined bounded extraction, server-validated source mapping, operator review, deterministic decimal arithmetic, persisted report history, and source-revision invalidation.
- Independently accepted the bounded release workflow for RR-01–RR-04; demonstrated authentic document review internally and packaged a fully synthetic, reproducible browser demo for public sharing.

Do not claim commercial readiness, verified financial assurance, or independently demonstrated LLM extraction.

## Interview explanation

“I treated document analysis as an evidence and binding problem rather than a summarization problem. DealSpec preserves document revisions, exposes review-only terms with exact mapped source intervals, and asks an operator to bind each selected input to an issuer, investor, security, financing round, and closing. A deterministic adapter checks the reviewed input contract and computes the arithmetic. The report separates source text, operator review, calculations, assumptions, and provisional conclusions. When the document changes, the prior report becomes historical. We demonstrated the full workflow with an authorized authentic packet in private and published a synthetic version so the product can be reproduced without distributing transaction material.”

## Product decisions to discuss

- Exact source intervals come from server-side parser mappings; users cannot invent coordinates.
- Unknown purchaser identities remain unknown if source evidence is absent.
- A correction's history records provenance, while an accepted corrected financial value becomes the actual reviewed input for recalculation.
- Provisional display remains useful without implying independent assurance.
- Uploaded-packet waterfall is disabled because the UI does not gather the complete required model.
- The public release uses a clean allowlist, separate from private research and audit history.
