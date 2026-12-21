# Credit Risk Decision Engine

End-to-end credit risk scoring and underwriting workflow system built with **XGBoost**, **FastAPI**, **SQLite**, and a zero-dependency **HTML/CSS/Vanilla JS** frontend.

## Architecture

- **ML Inference (`ml/artifacts/`)**: XGBoost booster (`xgb_model.json`) with 153 features (including categorical features), threshold configuration, and SHAP reason codes.
- **Backend & Workflow API (`backend/main.py`)**: FastAPI service handling scoring (`POST /predict`), decision history (`GET /decisions`), atomic queue claiming (`POST /decisions/claim-next`, `POST /decisions/{id}/claim`), releasing (`POST /decisions/{id}/release`), resolution/overrides (`POST /decisions/{id}/resolve`), analyst status tracking, and per-case messaging.
- **Persistence (`backend/decisions.db`)**: SQLite database with automatic non-destructive migrations for workflow columns, `analyst_status_events`, and `case_messages`.
- **Frontend Views**:
  - `/` (`backend/index.html`): Case review screen with Simple, Advanced (input diff + SHAP drivers + override form), and Step-by-step modes, client history grouping, theme switcher (`light`, `gray`, `dark`), and a test application modal.
  - `/panel` (`backend/panel.html`): Analyst queue panel with availability status, queue filters, claim/return actions, per-case chat, external registry links, and live metrics.

## Quick Start

```powershell
uvicorn backend.main:app --reload