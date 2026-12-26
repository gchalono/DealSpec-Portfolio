# TEST FIXTURES ONLY — not the canonical DealSpec financing packet

These fictional agreement excerpts exist solely to exercise
`dealspec/vertical/legal_rights.py` in `tests/test_legal_rights_analysis.py`.
They are **not** a competing packet: the canonical fictional financing packet is
owned by the financing-documents workstream (Claude 2, ledger issue #9). All
parties, numbers and terms are invented. Do not cite them as product data.

`analysis_golden.json` is the analyzer's complete output for these fixtures
(plus the ingested documents it cites), regenerated deliberately with
`DEALSPEC_REGENERATE_RIGHTS_GOLDEN=1 python -m unittest tests.test_legal_rights_analysis.GoldenContractTests`.
Interface work may build against it; it is test data, never served.
