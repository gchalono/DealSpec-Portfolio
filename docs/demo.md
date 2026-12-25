# 60-second browser demonstration

## Recording

[`artifacts/dealspec-synthetic-demo-62s.webm`](../artifacts/dealspec-synthetic-demo-62s.webm) is a 62-second recording of the real local DealSpec interface running the fictional agreement. It shows upload, review candidates, original source inspection, source-backed scope selection, provisional calculation, report export, restart persistence, and source-change invalidation. All data is synthetic.

## Reproduce it

Follow the [quickstart](../README.md#try-it), then run:

```sh
python scripts/demo_synthetic_financing.py
```

The command performs the workflow through visible browser controls and saves the source-linked report plus screenshots under `artifacts/`. It does not post directly to internal product APIs or supply hidden evidence objects.

## 75-second talk track

- **0–10 sec:** “Financing agreements repeat numbers across clauses, exhibits, and closings. DealSpec makes the source and scope visible before it calculates.”
- **10–22 sec:** Upload the synthetic SPA. Point out the five review-only candidates. “These are candidates for an operator, not established facts.”
- **22–35 sec:** Open the price source and show the original mapped text. Bind issuer, purchaser, class, round, and closing using exact source search.
- **35–50 sec:** Run the schedule. “Ten shares at USD 2.01 equals USD 20.10 against USD 20 stated, a ten-cent difference. The milestone line is a conditional scenario at the same assumed price.”
- **50–60 sec:** Export the report. Show source references and provisional label. “This does not establish payment, issuance, settlement, or milestone completion.”
- **60–75 sec:** Restart the application against the same SQLite file and reopen the report; then upload the changed source revision and show historical invalidation.

## Included screenshots

- `artifacts/source-evidence.png` — exact source text view.
- `artifacts/calculation.png` — current provisional arithmetic.
- `artifacts/report.png` and `artifacts/synthetic-report.html` — exported source-linked report.
- `artifacts/reopened-after-restart.png` — persisted report reopened.
- `artifacts/invalidated-after-revision.png` — previous report marked historical.
