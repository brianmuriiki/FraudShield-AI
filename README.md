# FraudShield AI

FraudShield AI is an open-source research and development platform for transaction risk scoring. It combines a calibrated XGBoost model, SHAP explanations, analyst investigations, transaction analytics, PDF/CSV reports, and model drift monitoring.

> **Important:** FraudShield is not validated for real payment decisions. Its model and drift reference use the synthetic PaySim dataset. A `Suspicious` result is a model estimate, not proof of fraud. Use the tool for learning, research, and controlled evaluation, and keep a human reviewer responsible for decisions.

## Who is this for?

- **Developers and fintech teams** exploring fraud-risk workflows and model integrations.
- **Researchers and students** studying imbalanced classification, model explanations, and data drift.
- **Fraud and risk analysts** learning how to review model flags and record investigation outcomes in a demo environment.
- **BI analysts and product teams** exploring transaction trends and operational reports.

The included roles represent common workspace responsibilities. They are access controls in the application, not a substitute for your organization's identity, privacy, or compliance program.

| Role | Typical use |
|---|---|
| `administrator` | Manage users and roles, view audit activity, and access all application areas. |
| `senior_analyst` | Review and assign cases, record outcomes, resolve investigations, and access analytics. |
| `fraud_analyst` | Score transactions, create investigations, add notes, and update permitted case statuses. |
| `bi_analyst` | View dashboards, analytics, and CSV/PDF reports without access to investigation workflows. |

## What it does

- Scores a transaction from five user inputs encoded as the model's nine expected features.
- Shows the calibrated risk score and a SHAP explanation in raw model-score space.
- Stores prediction records and supports searching, reviewing, and investigating them.
- Separates model flags from analyst-confirmed investigation outcomes.
- Exports date-filtered reports as CSV or PDF.
- Compares transaction feature and score distributions against a compact, reproducible PaySim reference. Monitoring reports insufficient data honestly and only calculates operational performance from analyst-confirmed outcomes.

## Requirements

- Python 3.12
- Node.js 22 (see [`frontend/.mise.toml`](frontend/.mise.toml)) and npm
- Git

The checked-in model artifacts and compact drift reference are under [`models/`](models/). You do not need the raw PaySim CSV to run the application. That raw dataset is intentionally not included; it is only required if you want to regenerate the drift reference.

## Run locally

Clone the repository, then use two terminals from its root. These steps use SQLite for local development.

```bash
git clone https://github.com/brianmuriiki/FraudShield-AI.git
cd FraudShield-AI
```

### 1. Configure and start the backend

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock
cp .env.example .env
```

On Windows PowerShell, create and activate the environment with `py -3.12 -m venv .venv` and `.\.venv\Scripts\Activate.ps1`, then copy the template with `Copy-Item .env.example .env`.

Edit `backend/.env` and set a local administrator email and password. For example:

```dotenv
INITIAL_ADMIN_EMAIL=admin@example.test
INITIAL_ADMIN_PASSWORD=choose-a-local-password
INITIAL_ADMIN_NAME=Local Administrator
```

For a stable local signing key, generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"` and set it as `SECRET_KEY`. Development can generate a temporary key when this value is blank, but tokens will stop working after a restart. Never commit `.env` or reuse a real account password.

Start FastAPI while still in `backend/`:

```bash
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

The API starts with the included model artifacts and creates missing local SQLite tables automatically. Visit [API documentation](http://127.0.0.1:8000/docs) or check [health](http://127.0.0.1:8000/api/v1/health).

### 2. Install and start the frontend

In a second terminal:

```bash
cd frontend
cp .env.example .env.local
npm install
npm run dev -- --host 127.0.0.1 --port 5173
```

On Windows PowerShell, copy the template with `Copy-Item .env.example .env.local`; the npm commands are the same.

Leave `VITE_API_BASE_URL` empty in `.env.local` to use the Vite proxy to `http://127.0.0.1:8000`. Open [http://127.0.0.1:5173](http://127.0.0.1:5173) and sign in with the administrator credentials configured in `backend/.env`.

The frontend currently has no committed npm lockfile, so npm may resolve newer compatible package versions on a later install. For production use, pin and review the frontend dependency graph before deployment.

## How to use the application

1. **Sign in** with the initial administrator account, then create separate accounts for the people testing each role.
2. **Score a transaction** from Fraud detection using amount, transaction type, time step, sender balance, and recipient balance. The API stores the prediction and returns the model score; explanations are available when SHAP initializes successfully.
3. **Review stored records** in Transaction stream. A model flag indicates risk according to the configured threshold (`0.468` in the included model); it is not a confirmed outcome.
4. **Investigate a case** by creating an investigation, recording notes, and updating status. Authorized senior analysts or administrators can record outcomes such as Confirmed Fraud or Legitimate Transaction.
5. **Explore and export** date-filtered analytics from Analytics & reports. Use the CSV or PDF report buttons to download a report.
6. **Check model operations** in Model intelligence. Review feature PSI, score drift, alert-rate changes, sample volume, and window history. The monitor takes snapshots after completed prediction windows and also supports a manual run. Live performance remains unavailable until sufficient analyst-confirmed examples from both outcome classes exist.

## Model, data, and monitoring notes

- The active model is the checked-in calibrated XGBoost artifact. Its threshold is `0.468`, with nine features in the backend's canonical order.
- The included PaySim evaluation and drift reference are synthetic. They do not establish accuracy, fairness, calibration, or stability on real financial traffic.
- SHAP contributions describe model behavior; they are not causal explanations and do not prove fraud.
- Operational performance uses investigation outcomes only. Unreviewed predictions are never treated as labels.
- Monitoring uses configurable count windows and PSI/chi-square distribution comparisons. See the [backend guide](backend/README.md#pdf-reports-and-live-drift-monitoring) for reference generation, thresholds, API endpoints, and limitations.
- Use synthetic or properly authorized test data while evaluating the project. Transaction inputs and predictions are persisted in the configured database.

## Tests and builds

```bash
cd backend
python -m pytest -q
```

In another terminal:

```bash
cd frontend
npm run test:unit
npx tsc --noEmit
npm run build
```

Browser tests use a local API and frontend production preview. They require the configured test administrator and isolated test database; see [`frontend/e2e/fraudshield.spec.ts`](frontend/e2e/fraudshield.spec.ts) and [`reports/quality_audit/TEST_RESULTS.md`](reports/quality_audit/TEST_RESULTS.md) for the verified workflow and results.

## Production and deployment

Local setup is for development. Production requires a strong persistent `SECRET_KEY`, explicit HTTPS CORS origins, `AUTO_CREATE_TABLES=false`, Alembic migrations, a supported shared database such as TLS-enabled PostgreSQL, secure secret management, HTTPS ingress, backups, and deployment-specific security checks. Do not deploy this synthetic-data model for live payment decisions without separate model-risk validation.

Review the [production deployment checklist](reports/quality_audit/PRODUCTION_DEPLOYMENT_CHECKLIST.md), [full audit](reports/quality_audit/FULL_AUDIT_REPORT.md), and [security report](reports/quality_audit/SECURITY_REPORT.md). The current audit does not claim production readiness.

## Project documentation

- [Backend setup, API, configuration, and monitoring](backend/README.md)
- [Frontend API integration](frontend/API_INTEGRATION.md)
- [Feature test matrix](reports/quality_audit/FEATURE_TEST_MATRIX.md)
- [Test results](reports/quality_audit/TEST_RESULTS.md)
- [License](LICENSE) — Apache License 2.0
