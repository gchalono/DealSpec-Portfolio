# Demo and deployment decision

| Option | Recruiter accessibility | Privacy and cost | Readiness |
|---|---|---|---|
| Local reproducible demo | An operator runs the quickstart and shares their screen | Documents and SQLite remain local; no cloud cost | Ready; verified from a fresh checkout with synthetic input |
| Recorded synthetic demo | Anyone can watch the 62-second WebM without running code | No upload endpoint or transaction material is exposed | Ready now; see `../artifacts/dealspec-synthetic-demo-62s.webm` |
| Restricted hosted deployment | Could provide a browser URL | Requires access control, persistent storage, network boundaries, logging, and renderer operations | Not qualified for this exact candidate; no AWS changes or spending authorized |

For portfolio release, use the recording as the immediate recruiter-facing path and offer the local quickstart for technical review. A hosted deployment is not needed to demonstrate the product and would add sensitive upload and operational risk.

The restricted Linux renderer package has not passed qualification for this final exact tree. Do not host the upload workflow publicly without authenticated access controls and an explicit deployment approval.
