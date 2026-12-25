# DealSpec

**Evidence-linked financing review, with arithmetic you can inspect.** DealSpec is a local-first venture financing document review prototype. It turns selected terms into source-backed inputs, deterministic calculations, and reports that keep assumptions and unresolved facts visible.

**Watch the 62-second product walkthrough:** [DealSpec synthetic demo](https://github.com/gchalono/DealSpec-Portfolio/releases/download/v0.1.0/dealspec-synthetic-demo-62s.webm) · [Open the synthetic example report](https://github.com/gchalono/DealSpec-Portfolio/releases/download/v0.1.0/synthetic-report.html) · [Browse the screenshots](artifacts/)

## Try it

Requires CPython 3.12 or newer. The tested workflow uses local SQLite and a local Chromium browser. No credentials, external services, paid inference, or AWS resources are required.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-public.lock
python -m playwright install chromium
python scripts/demo_synthetic_financing.py
```

The demo runs the real DealSpec browser application against the fully fictional agreement in [`examples/synthetic_financing/synthetic_spa.html`](examples/synthetic_financing/synthetic_spa.html). It uses ordinary upload, review, evidence, scope, calculation, report, and revision controls. It writes screenshots and a WebM recording under `artifacts/`. The demo uses a temporary local SQLite file and does not retain an uploaded file after the run. Python packages and Chromium are downloaded during setup; the running product uses no cloud service or paid inference.

To launch the interface for manual exploration instead:

```sh
python -m dealspec.vertical.server --db ./dealspec-demo.sqlite3 --port 8765
```

Open <http://127.0.0.1:8765/>. Stop with Ctrl-C. Restart with the same `--db` path to reopen saved analyses.

## What the demo shows

The synthetic agreement schedules 10 shares at USD 2.01 against USD 20 stated, plus a conditional 5-share milestone at the same assumed price against USD 10 stated. DealSpec shows:

- Initial schedule: USD 20.10 calculated; USD 20 stated; difference +USD 0.10.
- Conditional milestone scenario: USD 10.05 calculated; USD 10 stated; difference +USD 0.05, assuming the initial price applies.

These are clearly labeled provisional calculations. Neither line establishes a completed purchase, payment, issuance, settlement, or milestone satisfaction. The product preserves that boundary in its report.

## Why this is different from document summarization

A financing term is useful only when its source, issuer, investor, security, round, and closing context are reviewable. A fluent summary can silently attach a number to the wrong party or transaction. DealSpec preserves the uploaded revision and hashes, exposes review-only candidates and exact source intervals, requires operator decisions and scope bindings, validates the selections against the active snapshot, and passes reviewed inputs to deterministic arithmetic. Reports distinguish candidate text, operator-reviewed source-backed inputs, calculations, assumptions, provisional conclusions, and any independently verified conclusion. A reviewer-entered name is not authenticated independence.

## Architecture

```mermaid
flowchart LR
  A[Original document bytes] --> B[Bounded text projection]
  B --> C[Review-only candidates]
  A --> D[SQLite revision and SHA-256]
  B --> E[Mapped source intervals]
  C --> F[Operator review and scope binding]
  E --> F
  F --> G[Reviewed financial input contract]
  G --> H[Exact deterministic arithmetic]
  H --> I[Provisional conclusions and assumptions]
  D --> I
  E --> J[Source-linked report]
  I --> J
  D --> K[Source revision watcher]
  K --> L[Invalidate superseded report]
```

The browser is served locally. Candidate extraction is bounded and literal; this demonstrated workflow does not use an LLM. Original bytes and the SQLite workspace stay on the operator's machine. The product's uploaded-packet waterfall is intentionally disabled because the interface does not collect the complete required model.

## Reproducible checks

```sh
python -m unittest tests.test_provisional_schedule_product -v
node --check dealspec/vertical/static/app.js
python scripts/demo_synthetic_financing.py
```

The schedule tests cover exact arithmetic, source-mapped scope validation, explicit candidate acceptance, corrections affecting recalculation, persistence after restart, and invalidation after source revision. The Playwright demo exercises visible browser controls rather than injecting internal evidence objects.

## Evidence and release status

The source implementation in this portfolio package is copied from DealSpec candidate `deb7c3cba25fad8b77842b6af1992e6f2ddaf2bf`, tree `5f0c0339a686e8840edc170d5410591bbcd00221`. Independent acceptance returned PASS for RR-01–RR-04 on that exact candidate for bounded portfolio scope. The accepted source candidate was consolidated through PRs #112 and #107 without changing its tree; the final private integration merge is `fcce99b933cb50582ef7527606b4116a89f54c21`, tree `5f0c0339a686e8840edc170d5410591bbcd00221`. Hosted integration runs 51758194901 and 51848273460 passed.

The public demo and included report use synthetic data only. No authentic transaction documents, private corpus, independent auditor workfiles, or confidential screenshots are included. The authentic workflow was independently accepted internally, but its private documents and values are not distributed here.

## Limits

- This is a portfolio prototype for source-linked financing schedule review, not commercial production software or legal advice.
- Candidate extraction needs human review; independently demonstrated LLM extraction is not claimed.
- Provisional calculations do not establish contract interpretation, payment, issuance, settlement, closing, or milestone satisfaction.
- Reviewer names in the product are not authenticated identities. Independent financial assurance is withheld.
- Rounding and the actual price for a later milestone purchase may remain unresolved.
- Uploaded-packet waterfall analysis and broader instrument coverage are outside this release.
- The private engineering repository has internal audit and evaluation history; this clean publication package excludes that history and private artifacts.

**License:** no explicit license is included; confirm license terms before public publication or reuse.

See [architecture](docs/architecture.md), [demo guide](docs/demo.md), [evaluation and limitations](docs/evaluation.md), [resume/interview notes](docs/resume-interview.md), [demo/deployment decision](docs/deployment.md), and the [publication plan](docs/publication.md).
