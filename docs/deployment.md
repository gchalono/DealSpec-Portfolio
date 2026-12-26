# Public demo deployment

## Product description

DealSpec is a venture-financing document review prototype. The public demo walks through a fictional financing agreement, operator selection of candidate terms, linked source evidence, deterministic share-price calculations, and a report that marks assumptions and unresolved items. It demonstrates review flow and traceability on synthetic data. It does not prove contract interpretation, payment or issuance, authenticated reviewer identity, independent financial assurance, or support for arbitrary uploaded documents and waterfall analysis.

## Hosting and cost

Use the existing [Render Blueprint](../render.yaml) as one Python web service on Render Free. The server is stateful per browser session, so keep exactly one instance and do not add a database, disk, queue, or second hosting stack. The service starts with the fixed fictional SPA only; it does not fetch from or mount the private DealSpec engineering repository.

Expected hosting charge is **$0** on Render Free, within the account’s current included usage. Render Free services sleep after 15 minutes idle, can take about a minute to wake, share 750 instance-hours per workspace each month, and have ephemeral filesystems. Free services may be suspended after workspace allowances are exhausted. See [Render’s current free-plan limits](https://render.com/docs/free). Do not upgrade automatically.

## Build, start, and configuration

The root `.python-version` pins Python `3.14.10`. `requirements-public.lock` pins Python packages. Render’s Blueprint runs:

```sh
python -m pip install --disable-pip-version-check -r requirements-public.lock
python -m dealspec.vertical.server --public-demo
```

Render supplies `PORT` and `RENDER_EXTERNAL_HOSTNAME`. The application has no required secrets or user-configured credentials. The Blueprint sets:

| Variable | Default | Bounds and use |
| --- | --- | --- |
| `DEALSPEC_MAX_SESSIONS` | `12` | Clamped to 1–12 in-memory browser workspaces. |
| `DEALSPEC_SESSION_IDLE_SECONDS` | `1800` | Clamped to 300–1800 seconds; an idle session is closed and discarded. |
| `PORT` | `8765` locally | Render-provided listener port. |
| `RENDER_EXTERNAL_HOSTNAME` | unset locally | Render hostname allowlist and `Secure` cookie signal; supplied by Render. |

Local run from a clean checkout:

```sh
python3.14 -m venv .venv
. .venv/bin/activate
python -m pip install --disable-pip-version-check -r requirements-public.lock
python -m dealspec.vertical.server --public-demo --port 8765
```

Then open `http://127.0.0.1:8765/`. Startup fails before listening if the session-limit variables are not integers or the configured port cannot bind. Render checks `GET /health`; a startup failure or failed health check prevents a healthy deploy. The health endpoint confirms the process is responding, not that a real financial conclusion is valid.

## Public boundary and session behavior

- Deploy only `gchalono/DealSpec-Portfolio` from its `main` branch. Never connect the private engineering repository or copy its credentials, documents, corpus, audit data, or journals into this service.
- The public mode preloads one fictional SPA. It rejects upload, reset, render, and non-allowlisted API routes. It does not use inference or external data services.
- Session cookies are random, `HttpOnly`, `SameSite=Lax`, `Secure` on Render, and idle-expire after 30 minutes by default. Each session has a separate in-memory SQLite workspace.
- The server caps sessions at 12, requests at 120 per session per minute, synthetic source revisions at five per session, and JSON request bodies at 64 KiB.
- Restarts, free-tier spin-downs, and redeploys discard every session. This is intentional; the service is a portfolio demo, not durable transaction storage.
- The public copy contains the source needed to run this portfolio demo. It does not load private DealSpec source at deployment time. The synthetic report and all demo claims must remain labeled provisional and unsupported where applicable.

## Deploy and verify

1. Wait for independent acceptance of the frontend and deployment-readiness changes. Confirm the approved code and this configuration have been merged to `main`; acceptance alone does not update the branch Render deploys.
2. In Render, create a Blueprint from `https://github.com/gchalono/DealSpec-Portfolio`, choose branch `main` and root `render.yaml`, then inspect the proposed resources. Confirm one `Free` web service named `dealspec-public-synthetic-sandbox`, no database or disk, and the configured environment values above.
3. Deploy the Blueprint and wait for **Live**. Check `https://<service>.onrender.com/health` returns status `ok` and mode `public-synthetic-demo`.
4. From a clean checkout, install dependencies and Chromium, then run the browser journey against the deployed URL:

   ```sh
   python3.14 -m venv .venv
   . .venv/bin/activate
   python -m pip install --disable-pip-version-check -r requirements-public.lock
   python -m playwright install chromium
   DEALSPEC_PUBLIC_URL=https://<service>.onrender.com python -m unittest tests.test_public_sandbox_browser -v
   ```

5. Check the landing page, evidence, calculation, report, session isolation, mobile layout, and source revision flow. Only after this succeeds, add a prominent **Try DealSpec** link to the public README.

## Rollback

In Render’s service dashboard, open deploy history and roll back to the last known-good deploy/commit. Confirm `/health` returns `ok`, then rerun the deployed browser journey before restoring the public link. A rollback restarts the process and clears all active sessions. Do not attach a persistent disk or change the service to multiple instances as a rollback workaround.

## Release checklist

- [ ] AltCodex independently accepts PRs #1–#4 and the deployment-readiness PR; the intended release commits are merged to `main`.
- [ ] Public repository and deploy source are confirmed; no private repository, authentic documents, private corpus, review journal, or credentials are included or configured.
- [ ] Render Blueprint preview shows one Free service, no add-on resources, and only the documented variables.
- [ ] Deploy is Live; `/health` reports `public-synthetic-demo`.
- [ ] Deployed Chromium browser journey passes, including evidence, calculation, report, mobile, and isolation checks.
- [ ] Landing page and report clearly identify the example as synthetic/provisional and disclose unsupported scope.
- [ ] Save the deployed commit, Render deploy ID, test output, and screenshot artifact with the release notes.
- [ ] Confirm the README link points to the tested URL; keep the prior known-good deploy available for rollback.

This can be published as a bounded synthetic portfolio demo after those gates pass. It is not cleared for production financial review or confidential document processing.
