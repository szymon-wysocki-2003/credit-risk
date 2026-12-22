# Credit Risk Decision Engine

![Start page: choose the client portal or the analyst workspace](screenshots/start_page.png)

<sub>Start page at `/` · [mobile view (375 px)](screenshots/start_page_mobile.png)</sub>

**Live demo:** https://credit-risk-ehb1.onrender.com/ (free hosting: after a quiet spell the first page can take up to a minute to load; the demo data resets on every restart).

> **Sandbox demo.** All identities, bureau reports, bank data and documents are synthetic, and no real BIK, BIG, KRD, CRIF or PSD2 service is queried. There is no login: the user switch in the left menu exists only to demonstrate the four-eyes approval between the risk analyst and the risk approver.

End-to-end credit risk scoring and underwriting workflow system built with **XGBoost**, **FastAPI**, **SQLite**, and a zero-dependency **HTML/CSS/Vanilla JS** frontend.

## Architecture

- **ML Inference (`ml/artifacts/`)**: XGBoost booster (`xgb_model.json`) with 168 features (including categorical features), threshold configuration, and SHAP reason codes.
- **Backend & Workflow API (`backend/main.py`)**: FastAPI service handling sandbox model scoring (`POST /predict`: ML only, stores nothing unless `?queue=true`, then a SAMPLE case), decision history (`GET /decisions`), atomic queue claiming (`POST /decisions/claim-next`, `POST /decisions/{id}/claim`), releasing (`POST /decisions/{id}/release`), resolution/overrides (`POST /decisions/{id}/resolve`), analyst status tracking, and per-case messaging.
- **Persistence (SQLite)**: the demo runs on `backend/demo.db` with uploads in `uploads_demo/` (set by `CRDE_DB_PATH` and `CRDE_UPLOAD_DIR`, built by `scripts/reset_demo.py`); without these variables the server uses a local `backend/decisions.db`. Both are created on start, with automatic non-destructive migrations, and are not committed.
- **Analyst workspace** (shared left navigation `backend/nav.js` + `backend/shared.css`):
  - Left menu on every staff page: *Home*, the pages below, **My status** (Available, Break, Meeting, Training, Admin tasks with today's time) and the total time logged in today.
  - `/panel` (`backend/panel.html`) **Queue**: *My cases* and *Waiting for an analyst* with a "What is needed" column (documents to verify, authority level, ready for decision), *Claim next*, *Generate 30 sample applications*.
  - `/case?id=` (`backend/case.html`) **Case**: summary card (engine recommendation, plain-language reasons, key numbers, "Before you can approve" blockers), key-figure cards, *Adjust terms* (cut the amount / shorten the term with a live recalculation of instalment, DSTI, DTI), sticky decision panel (Approve or Recommend approval / Reject with client reason / Ask for documents), detail cards: Affordability, Client & employer, Rules (failed only by default), Model (PD, drivers, challenger scorecard), Documents, Account, Notes & history.
  - `/qc` **Quality control** (sampled automatic decisions), `/lists` **Client lists** (whitelist / bypass and blacklist) and `/dashboard` **Dashboard**.
- **Start page** `/` (`backend/hub.html`): choose the client portal or the analyst workspace.
- **Client portal** `/client` (`backend/client.html`): applicant (client or advisor) chooses a product, sets amount and term on sliders with an indicative offer, for a consolidation ticks the debts to repay, submits an application, uploads documents and chats with the analyst.
- **Clients & documents** (`backend/identity.py`, `backend/documents.py`): PESEL + ID card validation and de-duplication, immutable document metadata, append-only analyst reviews.
- **Workflow** (`backend/workflow.py`): client BLACKLIST / BYPASS flags, requests for additional documents, applicant chat.
- **Audit** (`audit_log` table): append-only trail of every state-changing action, shown in the case view.
- **Credit policy engine** (`backend/policy.py`, parameters in `backend/policy_config.py`, policy version **`retail-2.5`**, specification in [`docs/POLICY.md`](docs/POLICY.md)): intake validation, then Layers 0–4 — data quality, hard stops, anti-fraud & velocity, risk grade (ML PD × BIK) with exposure caps and DSTI affordability, automatic counter-offers, trigger codes, exception catalogue, delegation of authority and client reason codes.
- **Application flow** (`backend/applications.py`): pre-screen at submission, full evaluation after documents, straight-through approval / counter-offer / analyst queue / rejection.
- **Sandbox** (`backend/simulation.py`, `backend/sample_generator.py`): simulated bureau, 38 named policy scenarios and a sample-data generator (records flagged SAMPLE).
- **Liabilities (test data)** `backend/liabilities.py`: fictional loans, cards and limits generated per PESEL (rules in [DANE.md](DANE.md)) feed the engine, the client's consolidation screen (`POST /client/liabilities`, open debts only, BIK consent required) and the staff-only 5-year credit history in the case (`GET /decisions/{id}/liabilities`, header `X-User`).

## Screenshots (test data)

| Client: choose debts to consolidate | Staff: liabilities with consolidation marks | Staff: 5-year credit history |
|---|---|---|
| ![client](screenshots/v6/client_consolidation.png) | ![liabilities](screenshots/v6/case_liabilities.png) | ![history](screenshots/v6/case_credit_history.png) |

## Application lifecycle

```
Client / advisor ──POST /client/applications──▶ PRE-SCREEN (Layers 0-2 + risk grade)
   │  hard stop / fraud / grade F ─▶ AUTO_REJECTED      bureau error (small) ─▶ AUTO_CLOSED
   └─ pass ─▶ AWAITING_DOCUMENTS ──documents──▶ FULL EVALUATION (Layers 0-4)
        ├─ APPROVE (STP) ──────────────▶ DECIDED by ENGINE
        ├─ COUNTER_OFFER ─▶ OFFER_PENDING ─ accept ▶ re-evaluated · decline ▶ WITHDRAWN
        ├─ MANUAL_REVIEW (trigger codes) ▶ NEW ─claim▶ IN_REVIEW ─▶ DECIDED | AWAITING_SECOND_APPROVAL ─approver▶ DECIDED
        │                                    └─request documents▶ WAITING_FOR_ADDITIONAL_DOCUMENTS
        └─ REJECT ─────────────────────▶ AUTO_REJECTED (reason code + GDPR art. 22 notice)
```

The full evaluation ends in one of four states: `DECIDED` (straight-through approval), `OFFER_PENDING` (counter-offer), `NEW` (analyst queue) or `AUTO_REJECTED`. `AUTO_*` statuses are set by the engine alone; a rejection by a person (analyst or approver) ends as `DECIDED`.

Two roles: the **risk analyst** recommends (any amount) or rejects; the **risk approver** gives every approval, or rejects, or returns the case to the analyst, and may also analyse and decide a case alone. Every required document must be `VERIFIED`.

Required documents (configured in `policy.py`). Income paid to the bank account is verified on the account itself: with PSD2/AIS no documents are needed, and without it only bank statements (6 months). Income not paid to the account (e.g. cash salary) needs the documents for its source, plus a ZUS certificate for a cash salary; a consolidation always adds the debt statement:

| Income type (not paid to the account) | Required documents |
|---|---|
| UOP (employment contract) | Employment contract, proof of income, ZUS certificate, bank statement |
| JDG (sole trader) | Tax return (PIT/KPiR), CEIDG extract, bank statement |
| COMPANY | Financial statements, KRS extract, bank statement |
| MANDATE / RENTAL / ALIMONY / 800+ / FOREIGN / PENSION | Contract or decision for the income, bank statement |

## Quick Start

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python scripts/reset_demo.py
$env:CRDE_DB_PATH = "backend/demo.db"; $env:CRDE_UPLOAD_DIR = "uploads_demo"
.venv\Scripts\python -m uvicorn backend.main:app --reload
```

`reset_demo.py` builds the demo database (150 SAMPLE applications); the two variables point the server at it. Without them the server starts on an empty local `backend/decisions.db`. If port 8000 is busy, add `--port 8001` and use that port in the addresses below.

- Start page (client or analyst): http://localhost:8000/
- Queue: http://localhost:8000/panel
- Case: http://localhost:8000/case?id=1
- Quality control / Client lists / Dashboard: http://localhost:8000/qc, http://localhost:8000/lists, http://localhost:8000/dashboard
- Client portal: http://localhost:8000/client
- API docs: http://localhost:8000/docs

The sandbox uses synthetic identities only: `GET /identity/generate` returns a checksum-valid PESEL and ID card number.

**Try it in 2 minutes:** open the Queue → *Generate 30 sample applications* → *Claim* a case → check *What is needed* and decide in the panel on the right; then open the client portal → choose a product → *Fill personal and employer data (sample)* → pick a scenario (e.g. `AFFORDABILITY_TIGHT`) → *Continue to consents* → *Authorize consents* → *Send for assessment*. Switch *Signed in as* in the left navigation (Analyst / Approver) to see the approval path.

**Clean demo data before a showcase:** stop the server, then run

```powershell
.venv\Scripts\python scripts/reset_demo.py
```

It moves the current `backend/demo.db` and `uploads_demo` aside (`*-before-reset-<time>`, nothing is deleted) and builds a fresh database of 150 SAMPLE applications from the internal generator with a fixed seed (`reset_demo.py [count] [seed]`).

## Public demo protection

The demo has no login, so anyone who opens it can write to it. `backend/protection.py` keeps that safe:

- **Uploads:** only the sample PDFs from the internal generator are accepted (type checked by file content, max 1 MB request); own files are refused.
- **Rate limits per IP address:** 60 writes a minute, 20 new applications an hour, 3 bulk sample-data runs an hour. Reading is not limited.
- **Database cap:** at most 3,000 applications; above that new applications are refused until the next reset.
- **No links** in chat messages, notes or reasons; all text is escaped before it is shown, and every field has a length limit.
- **Security headers:** Content-Security-Policy (no external scripts, no framing), `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy`, HSTS behind HTTPS. No cross-origin API calls unless listed in `CRDE_CORS_ORIGINS`.
- **Reset:** on the free hosting plan the disk is not kept, so every restart or deploy starts again from the clean demo database.

Settings: `CRDE_RATE_LIMIT=off` (used by the tests), `CRDE_MAX_APPLICATIONS`, `CRDE_MAX_BODY_BYTES`, `CRDE_CORS_ORIGINS`.

## Documentation

- [Technical guide and user manual](docs/guide/Credit_Risk_Technical_Guide.pdf) (editable [DOCX](docs/guide/Credit_Risk_Technical_Guide.docx)): every screen, the architecture, the API and maintenance.
- [Credit policy](docs/POLICY.md) (policy `retail-2.5`) and its [HTML / PDF build](docs/Credit_Policy.pdf).
- Screenshots: `docs/guide/img/` holds the guide's screenshots; `screenshots/` holds the start page shown at the top of this README, and `screenshots/v6/` the consolidation and credit history shots in the table above.

## Tests

```powershell
.venv\Scripts\python -m pytest -q
```

Tests run against a temporary database and upload folder (`CRDE_DB_PATH`, `CRDE_UPLOAD_DIR`).

**Affordability check against the policy text:** `scripts/affordability_check.py [count] [seed]` writes the formulas of `docs/POLICY.md` (3.5–3.7) again with the figures copied from the text, runs random applications through the engine and compares every figure: instalment, DSTI, DTI, LTI, residual income, exposure, the six AF checks, the maximum amount at both terms and the counter-offer. 50,000 applications (39,621 reaching the affordability step, all products and segments): 0 differences. `tests/test_affordability_check.py` runs a smaller sample with every test run. `tests/test_liabilities.py` checks the fictional data rules on hundreds of clients (annuity, balance = payment history, no credit before 18, mortgage ages); `tests/test_api.py` proves the client API never returns history, delays or bureau data and that the staff history needs a staff user.
