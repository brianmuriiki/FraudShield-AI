# Phase 1 implementation test and verification results

**Date:** 29 November 2026
**Environment:** Python 3.12 workspace environment; disposable SQLite databases under `/tmp`; included model artifacts and compact PaySim baseline; local Uvicorn and Vite production build. No production data or services were used.

## Final automated results

| Suite | Command | Passed | Failed | Skipped | Result |
|---|---|---:|---:|---:|---|
| Backend API/model/security/database pytest | `cd backend && ../.venv-1/bin/pytest -q` | 72 | 0 | 0 | PASS; one upstream Starlette/httpx deprecation warning |
| Frontend API unit tests | `cd frontend && npm run test:unit` | 5 | 0 | 0 | PASS |
| Playwright Chromium, production build | Local production preview + isolated API, `npx playwright test` | 9 | 0 | 0 | PASS |
| **Combined** | Above suites | **86** | **0** | **0** | **PASS** |

## Additional verification

- `npm run test:unit`, `npx tsc --noEmit`, and `VITE_API_BASE_URL=http://127.0.0.1:8123/api/v1 npm run build` — PASS. Final JS 248.12 kB (74.08 kB gzip), CSS 77.01 kB (17.62 kB gzip).
- Alembic upgrade to head, downgrade to `9ac41f2b7d31`, then upgrade to head on disposable SQLite — PASS.
- `pip check` — no broken requirements.
- `pip-audit -r backend/requirements.lock` — no known vulnerabilities found.
- `npm audit --audit-level=moderate` against a temporary lock resolved from `frontend/package.json` — no known vulnerabilities found. The frontend still needs a committed lockfile to pin the audited versions.
- `git diff --check` — PASS after final report edits.

## Browser coverage and evidence

The final 9 browser tests covered real login failures/success, dashboard data, token revocation, refresh behavior, transaction search/filter/detail, model scoring and SHAP, investigation create/assignment/priority/status/outcome/notes/history/resolve/close, analytics, CSV and PDF downloads, model metadata, on-demand monitoring and saved history, loading/error states, admin user create/role update/deactivation, BI access restrictions, keyboard focus, mobile navigation, and axe checks.

The final browser run used one isolated local API and production preview. An initial run exposed a preview CSP origin mismatch; the preview was rebuilt and served with the matching API origin before the final passing run.

Axe reported zero violations on sign-in, overview, transactions, fraud detection, investigations, analytics/reports, model intelligence including monitoring, and team/system. The production-build preview returned a CSP with `script-src 'self'` and the configured API `connect-src`; script inline execution remains disallowed. The backend returned API no-store and security headers.

Screenshots: [prediction and SHAP](screenshots/prediction-and-shap.png) and [connected application surfaces](screenshots/connected-pages.png).

## Request body evidence

Tests cover normal, exactly-at-limit, oversized declared length, missing `Content-Length`, and streamed chunks. An actual local Uvicorn request using HTTP chunked transfer encoding with no `Content-Length` and a body over 1 MiB returned **413 Request Entity Too Large**, `Cache-Control: no-store`, and `{"detail":"Request body too large"}`. Ingress behavior has not been exercised because Nginx/provider ingress is not available locally.

## Remaining limits

The preview used local HTTP and therefore did not emit HSTS. TLS certificates, externally served HSTS, provider Nginx rendering, production CORS origins, trusted proxy addresses, PostgreSQL connectivity, database restore, load/concurrency behavior, DAST, and screen-reader checks remain unverified. The local test database is SQLite. These are deployment gates, not successful test results.
