# Codex 3 public release acceptance ledger

Updated: 2026-12-26

## Current verdict

**CONDITIONAL PASS** for a synthetic-only portfolio demo, subject to normal merge and deployment gates. Do not describe the result as commercial production readiness or independent financial assurance.

## Exact integrated candidate

- Reviewer branch: `review/codex3-public-release-integration-20261226`
- Candidate commit: `d5a7a8d05b35b55dfb67d5a6283df635004cd3e7`
- Candidate tree: `9eca3cc5993299d97ab81a626b74a2f168c15d3c`
- Base/product commit: PR #4 `92be956caa924b92a8a6c3c89804d69bf55b09ad` (tree `1642e52ac85db318744c81d08849105e1a99ed4c`)
- Parents recorded on the integration commit: PR #4, #3, #6, and #5 heads.

## Included PRs, exact heads, and integration order

1. PR #1 — `bb227b8d4e46c50c1bf196ed5e8f2bfb5623ed27` (session allocation/expiry). Included through #2/#4 ancestry.
2. PR #2 — `89dced76943348925a9f79a43a2ea80627736786` (frontend redesign). Included through #4 ancestry.
3. PR #4 — `92be956caa924b92a8a6c3c89804d69bf55b09ad` (complete browser journey; base product candidate).
4. PR #3 — `67c7c52ee52ed6b7e20a0d437feec0c7e001b790` (adds `tests/test_public_product_regression.py`).
5. PR #6 — `72d2e0a133c1cfb3403339ad00df2adeaa8e18bd` (adds `tests/test_public_release_regression.py`).
6. PR #5 — `385e3095fecb0803971682f0156a99cba5b49cea` (updates `.python-version` and `docs/deployment.md`).

GitHub compare results show #3 and #6 each add a distinct test file. #5 changes only the runtime pin and deployment guide; those paths do not overlap the #4 product changes. The integrated tree contains the exact blobs from all three heads. No product branch or main was modified.

## Recovered AltCodex / Copilot evidence

- PR #4 body identifies hosted Chromium run 51868631751 as successful on the exact frozen #4 head, with seven journey screenshots in artifact 17880686522. Verified independently: GitHub reports that run completed with conclusion `success` and the exact #4 SHA.
- PR #6 body reports 6/6 release regressions and 13/13 combined server/product tests passing locally. It says the first capacity “mutation” changed the expected test value rather than production behavior; a separate fixture-only capacity increase made the third allocation return 200 and caused the expected 503 assertion to fail. This supports a working capacity assertion and does not establish a production defect. The runtime mutation was restored.
- PR #3 body reports 6/6 static tests, 13 passing non-browser tests, and 8 browser tests skipped because Playwright was unavailable. The report says a temporary disclosure mutation was detected and restored.
- Verified against current candidate: PR #3 and #6 are test-only additions, while #5 is documentation/runtime configuration only. Reused reports are not independent local reruns.
- PR #6's hosted workflow run 51870168968 has conclusion `action_required`; it is not a passing hosted browser result. This does not supersede the separate local server-test report.

## Independent checks performed

- Resolved current GitHub PR heads and compared each head to its stated base; no changed-path conflicts were found.
- Constructed and re-read the combined Git tree; confirmed exact candidate commit/tree, parents, files, and added blob identities.
- Inspected the integrated `render.yaml`: Python native runtime, locked requirements install, public-demo start command, `/health` check, one Free service, and session environment limits.
- Inspected the integrated server route boundary: only the public GET/POST allowlists are served; upload/reset/render and non-allowlisted routes are rejected; API requests bind to per-browser sessions; static landing/assets do not allocate sessions; session cap failures map to 503; public source is the fixed fictional SPA.
- Confirmed public frontend and report copy retain fictional/provisional and non-assurance language.
- Confirmed deployment guide documents one-instance in-memory behavior, idle expiry, cold starts, ephemeral session loss, rollback, and post-deploy browser verification.
- Render's current Python version documentation recognizes 3.14.10; this supports the configured pin but does not prove a live Blueprint build.

## Tests and verification limits

- No fresh local test execution was possible in this executor: `git ls-remote` failed with a local TLS certificate-chain error, and this environment has no checkout. No paid workflow or deployment was started.
- Reused tests: #4 hosted browser journey passed; #6 local server suite reported 13/13 passing; #3 reported 6/6 static passing and 8 browser cases skipped. These results are from distinct candidate branches, not the exact combined tree.
- No Render Blueprint build, live health check, or deployed browser journey has run.

## Open release conditions

1. Merge the accepted candidate PRs in the listed dependency order; do not merge the reviewer integration branch as a substitute for normal PR review.
2. Run the combined regression and browser journey in the deployment environment or a clean CI executor, including the PR #3 browser cases.
3. Confirm the Render Blueprint build, `/health` response, public-mode route restrictions, and the complete journey on the live service.
4. Keep the demo link unpublished until the live journey and health check pass.

The code-level review supports a synthetic-only portfolio release. Deployment and live-site verification remain outstanding; no confirmed release-blocking application defect was found.


## Priority 2 — Private PR #122 narrow acceptance

**PASS** for the narrowly scoped authenticated synthetic API conclusion envelope. This is not a public API approval or independent financial assurance.

- Repository/PR: `gchalono/DealSpec#122`, open draft, based on `main`.
- Exact candidate: `4380e9bce89396aef048770bb1052b10ce28d115`; tree `26fcfeca56f8b9be39f536cd3b418f7f16f40f1c`. Independently confirmed from GitHub commit/tree metadata.
- Changed files: `dealspec/vertical/server.py` and `tests/test_issuance_ui.py`.
- Hosted run 51869086994 completed successfully on the exact candidate. Independently checked the job and all steps: regression suite, synthetic operative-terms evaluation, frontend syntax, and Chromium browser E2E all succeeded.

### Claims verified

- The conclusion schema is `dealspec-source-linked-issuance-conclusion-0.1`, with current provisional and invalidated historical status.
- The API reader closes over an operator-selected issuance ID and a read credential requested with `getpass`; the server binds to `127.0.0.1`. EvidenceStore authenticates the read token before retrieving and replaying the stored calculation. The unauthenticated local browser reader explicitly rejects non-synthetic sources.
- The returned value fields preserve exact decimal strings from the existing deterministic issuance reconciliation: calculated USD `"250"`, stated USD `"255"`, difference `"5"`. The end-to-end assertion checks these exact strings.
- The response includes the persisted breakdown, source authentication/raw hash and projection hash, packet fingerprint/version metadata, citations with exact source quote, and reviewer IDs/actors/credential IDs/timestamps.
- EvidenceStore replay re-evaluates active source and operative review dependencies, checks method/policy/implementation identity, and marks changed or invalid dependencies historical with a reason. The test withdraws an approval and asserts `invalidated_historical` with `source_or_review_dependency_invalid`; it then revokes the analyst credential and verifies denial.
- The integrated public portfolio JavaScript was checked for the private endpoint path and contains no `/api/issuance-calculation` call or proxy URL. Its synthetic fallback remains independent.

No code or candidate branch was modified during this acceptance. No authentic documents were used.


## Final successor review — PR #8

**Overall: CONDITIONAL PASS.** Code acceptance is **PASS** for the synthetic-only portfolio demonstration. Live deployment acceptance is **not yet established**; this review did not deploy or test a live Render service.

- Exact successor: commit `b225d6522de2340f7c41f0afff6a9e720983b71d`; tree `863ddc590552b8acc1b7fff2b1c06488f9087891`. Independently confirmed from GitHub commit metadata; PR #8 is open and based on the earlier integrated candidate `d5a7a8d...`.
- Full validation run 51874321021 and Chromium run 51874320971 both completed successfully with this exact head SHA. The full-run log records the exact commit and tree, reports 28 tests passing, 8 browser regressions passing with no skips, and the complete browser journey passing. Browser workflow logs also show success. Artifacts include validation logs and screenshots, with 14-day retention.
- Mobile navigation changes let menu and close controls work before `report` is loaded, keep `aria-expanded` synchronized, close the menu on route navigation, and let Escape close and restore focus. The keyboard regression checks Enter open, Escape close/focus restore, close button, and keyboard route selection. Mobile width regression checks no horizontal overflow.
- Assertions were corrected to match real async UI state and exact public session behavior: candidate IDs are checked after the evidence inspector updates; missing inputs must show a not-saved error and leave the result empty; saved schedule reads without a session assert 403; source revision is tested after saving a schedule and must show historical status.
- The replacement of the old weak browser session probe does not remove isolation coverage: the integrated PR #6 HTTP regression still checks two visitors remain isolated through source revision, and the integrated suite log shows both that test and capacity enforcement passing.
- Synthetic disclosures, review-only/non-assurance assertions, route boundaries, and public/private separation remain covered. PR #8 does not change server routes; the public portfolio JS still has no private issuance API call or proxy.
- No code, product branch, merge, or deployment was performed during this independent review.

No new code blocker identified. Live Render build/health/browser verification remains the sole deployment acceptance gate before public launch.


## Final release gate — PR #8 evidence and promotion decision

**Final overall verdict: CONDITIONAL PASS. Code release: PASS. Live deployment: not yet accepted.**

- PR #8 is open and mergeable, based on `d5a7a8d05b35b55dfb67d5a6283df635004cd3e7`; GitHub compare confirms the successor is two commits ahead. Exact accepted commit/tree: `b225d6522de2340f7c41f0afff6a9e720983b71d` / `863ddc590552b8acc1b7fff2b1c06488f9087891`.
- Full run [51874321021](https://github.com/gchalono/DealSpec-Portfolio/actions/runs/51874321021) and Chromium run [51874320971](https://github.com/gchalono/DealSpec-Portfolio/actions/runs/51874320971) both pass on that SHA. The full log records commit and tree; suite summary is 28 passed, no skips; the targeted eight-browser suite is 8 passed; the complete browser journey is passed.
- The journey test directly checks synthetic landing state, `POST /api/ingest` denied with 403, candidate evidence synchronization, provisional arithmetic and report, separate browser cookie jar behavior, mobile viewport, and historical state after source revision. The six PR #6 HTTP tests remain present and passed, including capacity and visitor-isolation across source revision.
- PR #8 only changes the workflow, public JavaScript, public HTML, and frontend regression tests. No server or private API code changed. Public mode still allows only its fixed public route set; upload/reset/render routes are denied; the app references no private issuance API.
- The mobile test checks Enter-open, Escape-close with focus restored, close-nav behavior, Enter navigation, and `aria-expanded`. Revised assertions now check visible/async UI state and exact 403 behavior; the prior ineffective session probe was replaced while effective server-side isolation coverage remains in PR #6 and the complete browser journey.

### Promotion and deployment

Safe to promote to `main` as the synthetic-only portfolio release. This is an engineering handoff authorization to Codex 1 for release preparation. It does not authorize merging or deploying; those still require the user's separate approval.

Render configuration remains one Free Python web service, Python 3.14.10, locked requirements build, `--public-demo` start, `/health` health check, 12-session ceiling, 30-minute idle timeout, no persistent disk/database, and no required secrets. No code acceptance blocker remains. Before public launch, the user must approve merge/deployment; the authorized operator must create/sync the Blueprint from repository `main`, confirm one Free service/no add-ons, wait for Live, verify `/health`, run the complete browser journey against the deployed URL, and publish the public link only after that passes. Live deployment acceptance remains pending.
