# Credit Risk Decision Engine

End-to-end credit risk scoring and underwriting workflow system built with **XGBoost**, **FastAPI**, **SQLite**, and a zero-dependency **HTML/CSS/Vanilla JS** frontend.

## Architecture

- **ML Inference (`ml/artifacts/`)**: XGBoost booster (`xgb_model.json`) with 153 features (including categorical features), threshold configuration, and SHAP reason codes.
- **Backend & Workflow API (`backend/main.py`)**: FastAPI service handling scoring (`POST /predict`), decision history (`GET /decisions`), atomic queue claiming (`POST /decisions/claim-next`, `POST /decisions/{id}/claim`), releasing (`POST /decisions/{id}/release`), resolution/overrides (`POST /decisions/{id}/resolve`), analyst status tracking, and per-case messaging.
- **Persistence (`backend/decisions.db`)**: SQLite database with automatic non-destructive migrations for workflow columns, `analyst_status_events`, and `case_messages`.
- **Frontend Views**:
  - `/` (`backend/index.html`): Case review screen with Simple, Advanced (input diff + SHAP drivers + override form), and Step-by-step modes, client history grouping, theme switcher (`light`, `gray`, `dark`), and a test application modal.
  - `/panel` (`backend/panel.html`): Analyst queue panel with availability status, queue filters, claim/return actions, per-case chat, external registry links, and live metrics.

- **Client portal** `/client` (`backend/client.html`): applicant (client or advisor) submits an application, uploads documents and chats with the analyst.
- **Clients & documents** (`backend/identity.py`, `backend/documents.py`): PESEL + ID card validation and de-duplication, immutable document metadata, append-only analyst reviews.
- **Workflow** (`backend/workflow.py`): client BLACKLIST / BYPASS flags, requests for additional documents, applicant chat.
- **Audit** (`audit_log` table): append-only trail of every state-changing action, shown in the case view.
- **Policy** (`backend/policy.py`): staged credit policy and required documents per income type (separate from ML scoring).

## Application lifecycle

```
Client portal ──POST /client/applications──▶ AWAITING_DOCUMENTS   (ML score stored, not in queue)
      │ upload documents (client only)
      └──POST /client/applications/{id}/submit──▶ policy ──▶ NEW (public queue) | AUTO_REJECTED
                                                              (BLACKLIST ⇒ AUTO_REJECTED, BYPASS ⇒ NEW)
Analyst: claim ──▶ IN_REVIEW (my inbox) ──request documents──▶ WAITING_FOR_ADDITIONAL_DOCUMENTS
                                         ◀──client re-submits── (back to the same analyst)
         resolve ──▶ DECIDED | ESCALATED
```

Required documents per income type (configured in `policy.py`):

| Income type | Required documents |
|---|---|
| UOP (employment contract) | Employment contract, proof of income, bank statement |
| JDG (sole trader) | Tax return (PIT/KPiR), CEIDG extract, bank statement |
| COMPANY | Financial statements, KRS extract, bank statement |

## Quick Start

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m uvicorn backend.main:app --reload
```

- Case review: http://localhost:8000/
- Analyst panel: http://localhost:8000/panel
- Client portal: http://localhost:8000/client
- API docs: http://localhost:8000/docs

The sandbox uses synthetic identities only: `GET /identity/generate` returns a checksum-valid PESEL and ID card number.

## Tests

```powershell
.venv\Scripts\python -m pytest -q
```

Tests run against a temporary database and upload folder (`CRDE_DB_PATH`, `CRDE_UPLOAD_DIR`).
