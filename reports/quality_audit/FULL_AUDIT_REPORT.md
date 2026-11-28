# FraudShield AI — Phase 1 feature implementation and production-readiness audit

**Audit date:** 29 November 2026
**Disposition:** **Not production-ready.** PDF export and model drift monitoring are implemented and verified locally. Production TLS/ingress, PostgreSQL operation, backup recovery, frontend dependency reproducibility, and operational security/load checks still lack evidence.

## Scope and environment

Final Phase 1 verification used the Python 3.12 workspace environment, included trusted model artifacts, disposable SQLite databases under `/tmp`, a local Uvicorn API, and the Vite production build served at localhost. No production service, real credentials, or financial data was used. The browser build received a Vite preview CSP and security headers; the provider-facing Nginx template was not executed because Nginx is not installed in this workspace. The earlier Phase 3 clean-install result is historical; a fresh install was not repeated for this phase.

The PaySim source CSV was already present locally but is ignored by Git. The committed reference summary contains histograms, quantile boundaries, split metadata, and a source checksum; raw transaction rows and labels were not added. The backend runtime reads only this compact summary and the existing calibrated model artifacts.

## Phase 3 changes

- Pinned direct Python dependencies and the complete tested transitive graph. Artifact metadata records XGBoost 3.4.1 and scikit-learn 1.9.1, matching the lock. The clean install, runtime startup, prediction, SHAP, and all backend tests pass.
- Added production configuration checks for a long secret, explicit HTTPS CORS origins, production migrations, and request limits. Added a static-host CSP/header setup and an Nginx TLS/reverse-proxy template with HSTS, request size, and proxy headers.
- Added streamed ASGI request-byte enforcement that stops after the configured cap, including missing `Content-Length`. A chunked request over 1 MiB returned 413 through both the ASGI stack regression test and actual local Uvicorn.
- Connected dashboard totals, transaction list/detail/filtering, investigation CRUD/assignment/status/outcomes/notes/history, analytics/date filtering, CSV report generation/download, model metadata, and admin user operations to real API data.
- Removed sample transaction records and hard-coded drift/performance claims. Model metrics and training versions are displayed only when present in the loaded artifact metadata.
- Added role-aware navigation, regression tests, and production-build Playwright coverage.
- Added a ReportLab PDF report using existing date-filtered analytics calculations. Reports are downloadable as authenticated attachments; the browser offers CSV and PDF actions.
- Added the `model_monitoring_runs` migration, PSI/chi-square feature checks, calibrated-score PSI and alert-rate tracking, sample-size/missing-value handling, and idempotent history persistence. Predictions schedule best-effort monitoring work only at completed windows so monitoring exceptions do not fail scoring.
- Added a reproducible compact reference builder using the notebook's time split and the active calibrated model. The live UI distinguishes unavailable analyst-labelled performance from model health and provides on-demand runs, status, feature measurements, and window history.

## Verification results

- Backend: **72 passed, 0 failed, 0 skipped** using the Python 3.12 workspace environment; one upstream Starlette/httpx deprecation warning.
- Frontend API unit tests: **5 passed**.
- Playwright Chromium: **9 passed** against the production build and isolated backend. Coverage includes auth/revocation, model prediction/SHAP, PDF and CSV downloads, monitoring run/history and loading/error states, transactions, investigations, metadata, user roles, mobile navigation, and axe checks.
- Axe: **zero violations** across sign-in and seven authenticated surfaces; keyboard focus and a 375 px viewport were checked.
- Total automated tests: **86 passed, 0 failed, 0 skipped**.
- TypeScript check, Vite production build (JS 248.12 kB / 74.08 kB gzip; CSS 77.01 kB / 17.62 kB gzip), `pip check`, and SQLite Alembic upgrade/downgrade-to-previous/upgrade-to-head passed. The migration creates and removes the monitoring table cleanly.
- `pip-audit -r backend/requirements.lock` reported no known vulnerabilities. `npm audit --audit-level=moderate` against a temporary lock resolved from `frontend/package.json` also reported no vulnerabilities. The frontend still has no committed lockfile, so those resolved versions are not a reproducible install contract; check in the project's package-manager lock before release.
- Browser checks verified the production CSP's configured API origin, frontend behavior, and accessibility. Production HTTPS/HSTS through ingress was not tested.

See [TEST_RESULTS.md](TEST_RESULTS.md), [SECURITY_REPORT.md](SECURITY_REPORT.md), and [FEATURE_TEST_MATRIX.md](FEATURE_TEST_MATRIX.md). Browser evidence: [prediction and SHAP](screenshots/prediction-and-shap.png), [connected workflow surfaces](screenshots/connected-pages.png).

## Remaining issues and deployment gates

| Severity | Impact / affected feature | Required action | Blocks deployment? |
|---|---|---|---|
| High | TLS, HSTS, frontend CSP, reverse proxy, and trusted forwarded headers are not verified at a real HTTPS ingress. | Render and externally probe `deploy/nginx.conf.template`; restrict Uvicorn forwarded IPs to actual proxy addresses; verify TLS 1.2/1.3, redirects, CORS, CSP, HSTS, and chunked body handling. | Yes |
| High | PostgreSQL connectivity, production migrations, and database-specific behavior have not been exercised against a provider or staging PostgreSQL instance. | Run migrations and auth/investigation/analytics/load smoke tests on the target PostgreSQL version with TLS and least-privilege credentials. | Yes |
| High | Backup, point-in-time recovery, and restore are hosting-provider responsibilities and have not been performed. | Configure encrypted backups and demonstrate an isolated restore against the agreed RPO/RTO. | Yes |
| High | Model training/evaluation and drift reference use synthetic PaySim; monitoring cannot prove real-world model stability or effectiveness. | Obtain model-risk approval and validate representative real-world data before relying on scores in payment operations. | Yes for real-money fraud decisions |
| Medium | Database-backed login throttling can slightly exceed limits during a concurrent burst. | Load test expected concurrency; use an atomic shared limiter if strict quotas are required. | Conditional on threat/load requirements |
| Medium | No external DAST, multi-worker/load, screen-reader, or production-database test was run. | Complete these checks in staging and record results. | Yes under final acceptance criteria |
| Medium | The frontend has no committed package lock, so the clean npm advisory scan used a temporary semver resolution instead of a pinned install graph. | Choose the package manager, commit its lockfile, and run advisory scans in CI against the locked graph. | Yes for reproducible public releases |
| Low | Current styling uses inline style attributes for data bars; CSP allows only `style-src-attr 'unsafe-inline'`, with script inline execution disallowed. | Keep this narrow policy or replace style attributes with classes/CSS variables if a stricter style policy is required. | No |

## Readiness decision

**Do not call this production-ready or deploy it for live payment decisions yet.** Application-level features, dependency reproducibility, local security headers, streamed body enforcement, and browser/API regressions pass. The outstanding high-severity gates concern real hosting, database recovery, and whether the synthetic-data model is suitable for production decisions; local tests cannot establish those facts.
