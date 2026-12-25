# Public synthetic sandbox deployment

## Architecture

The optional `--public-demo` server mode serves the existing DealSpec browser interface with one fixed fictional SPA. A random `HttpOnly`, `SameSite=Lax` cookie selects a separate in-memory SQLite workspace per browser. No visitor-supplied document bytes are accepted. The only source revision control appends a fixed marker to the preloaded synthetic SPA, which exercises the product's normal snapshot invalidation path.

The sandbox allows at most 12 active sessions, 120 requests per session per minute, and five simulated source revisions per session. Each session expires after 30 minutes without a request; its workspace is closed and discarded. The process uses one instance and no external database, object store, inference service, or persistent disk. Process restart, idle spin-down, or redeploy clears all sessions. This is expected for a portfolio sandbox and is not durable transaction storage.

The server checks the request host against Render's `RENDER_EXTERNAL_HOSTNAME`, validates same-origin browser requests, caps public JSON requests at 64 KiB, rejects upload/render/reset endpoints, and exposes `/health`. The browser retains the existing responsive product layout and offers only Overview, Financing packet analysis, and Document evidence in public mode.

## Host and cost

The included [`render.yaml`](../render.yaml) defines one Render Free Python web service. Render currently describes free web services as suitable for hobby/testing use; they sleep after 15 minutes idle, take about a minute to wake, have a monthly 750 free instance-hour workspace allowance, and have ephemeral filesystems ([free plan limits](https://render.com/docs/free)). No persistent disk or managed database is provisioned. The service uses one process, twelve in-memory sessions maximum, and no paid inference. Expected service charge: **$0**, subject to Render's current free-plan terms and account-level included usage. A service that exceeds included limits may be suspended; do not upgrade automatically.

## Deploy from the public repository

1. Sign in to Render and create a new [Blueprint](https://dashboard.render.com/blueprint/new) from `https://github.com/gchalono/DealSpec-Portfolio`.
2. Select the public repository, branch `main`, and root file `render.yaml`.
3. Confirm the service shown is `dealspec-public-synthetic-sandbox`, plan `Free`, region `Ohio`, with no database or disk resources.
4. Review the Blueprint and deploy it. No secrets or account values are required by the app.
5. Wait for the deploy to report **Live**. Copy the generated `https://<service>.onrender.com` address.
6. From a clean checkout, install Playwright's Chromium runtime and run the browser acceptance against that exact URL:

   ```sh
   python3.15 -m venv .venv
   . .venv/bin/activate
   python -m pip install -r requirements-public.lock
   python -m playwright install chromium
   DEALSPEC_PUBLIC_URL=https://<service>.onrender.com python -m unittest tests.test_public_sandbox_browser -v
   ```

   This opens two fresh browser contexts and checks the preloaded packet, upload rejection, source evidence, scope binding, provisional calculations, report export, session isolation, mobile width, and revision invalidation. Only after this command passes should the README receive a prominent **Try DealSpec** link.

Render access, account authorization, and the final deploy action are provider-side steps. Do not add credentials to this repository or use the private engineering repository as a source.

## Local deployment-mode check

```sh
python3.15 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-public.lock
python -m dealspec.vertical.server --public-demo --port 8765
```

Open `http://127.0.0.1:8765/`. Use two separate browser contexts to check workspace isolation. Public demo mode has a local-only host check when `RENDER_EXTERNAL_HOSTNAME` is absent; it does not make a local server public.

## Operations and limitations

- Keep a single Render instance. Sessions are held in process memory and are not replicated across instances.
- Do not enable persistent storage or upload routes for this public portfolio demo.
- Use Render's deploy history to roll back to the prior known-good commit. Rollback also clears active sessions.
- Render platform logs are request/server diagnostics; the application does not write document contents or cookies to logs. The fixed fictional source is public by design.
- This is a synthetic, bounded schedule-review sandbox. It does not support arbitrary document intake, durable user accounts, authenticated reviewers, legal advice, or independently assured financial conclusions.
