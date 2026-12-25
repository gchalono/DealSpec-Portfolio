# Public publication plan

## Why this package is separate

The engineering repository is private and contains internal audit and evaluation history. Do not make that repository public. This package starts from a clean root commit containing only the product source needed by the demo, focused synthetic tests, one fictional SPA, generated synthetic artifacts, and portfolio documentation. It contains no authentic transaction documents, private corpus, audit workfiles, credentials, or inherited branch history.

## Pre-publication checklist

1. Owner chooses license terms. This package currently has no `LICENSE`; public access alone does not grant reuse rights.
2. Owner reviews the package and synthetic report. The demo, screenshots, and recording use only fictional data.
3. Create an empty public repository named `gchalono/DealSpec-Portfolio` with no generated README, license, or `.gitignore`. A repository search returned no existing match at preparation time.
4. From this package, publish the clean `main` history and version tag:

   ```sh
   git remote add origin git@github.com:gchalono/DealSpec-Portfolio.git
   git push -u origin main
   git push origin v0.1.0
   ```

5. Confirm that the repository shows the same `v0.1.0` commit and tree listed in the release handoff.

If a license is selected, add it and update the README before pushing; this will create a new package commit and the version tag should be moved to that reviewed commit. Do not copy branches, tags, audit files, or history from the private engineering repository.

## Claims permitted by the evidence

The package can be described as a local-first prototype that performs bounded candidate extraction, source mapping, operator scope review, deterministic scheduled arithmetic, report persistence, and invalidation after a source change. The synthetic demo is reproducible through ordinary controls. Independent acceptance applies to RR-01–RR-04 on the underlying exact source candidate and is bounded to portfolio schedule review. Do not claim commercial readiness, legal advice, verified financial assurance, or independently demonstrated LLM extraction.
