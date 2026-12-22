import json
import os
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
import xgboost as xgb
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field

from backend.oversight import router as oversight_router, init_oversight_schema
from backend.protection import protect
from backend.db import DB_PATH, audit, get_conn, init_audit_schema, now_utc
from backend.documents import (
    documents_summary,
    get_client,
    init_documents_schema,
    router as documents_router,
)
from backend import policy_config as C
from backend.applications import router as applications_router, set_scorer
from backend.workflow import client_flag_state, init_workflow_schema
from backend.workflow import router as workflow_router

ROOT_DIR = Path(__file__).resolve().parent.parent
ARTIFACTS_DIR = ROOT_DIR / "ml" / "artifacts"
MODEL_PATH = ARTIFACTS_DIR / "xgb_model.json"
META_PATH = ARTIFACTS_DIR / "metadata.json"
BASE_DIR = Path(__file__).resolve().parent
INDEX_PATH = BASE_DIR / "case.html"
PANEL_PATH = BASE_DIR / "panel.html"
CLIENT_PATH = BASE_DIR / "client.html"

app = FastAPI(
    title="Credit Risk Decision Engine API",
    description="Credit risk scoring API (PD, decision, SHAP reason codes) and analyst workflow backed by SQLite.",
    version="2.0.0",
)


@app.middleware("http")
async def no_cache_pages(request, call_next):
    response = await call_next(request)
    ct = response.headers.get("content-type", "")
    if ct.startswith("text/html") or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response

@app.exception_handler(RequestValidationError)
async def validation_error(request, exc: RequestValidationError):
    """Same 422 as FastAPI's default, but an input such as Infinity / NaN is echoed as text (JSON cannot carry it)."""
    from fastapi.encoders import jsonable_encoder
    from fastapi.responses import JSONResponse

    def safe(v):
        if isinstance(v, float) and (v != v or v in (float("inf"), float("-inf"))):
            return str(v)
        if isinstance(v, dict):
            return {k: safe(x) for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [safe(x) for x in v]
        return v
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(safe(exc.errors()))})



@app.exception_handler(OverflowError)
async def id_out_of_range(request, exc: OverflowError):
    """An id above SQLite's 64-bit integer range cannot exist: answer 404 like any unknown id, not 500."""
    if "SQLite INTEGER" not in str(exc):
        raise exc
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=404, content={"detail": "Not found."})


STAFF_PREFIXES = ("/decisions", "/qc/", "/dashboard/data", "/analyst/", "/documents/", "/admin/", "/client-lists", "/clients/")


@app.middleware("http")
async def staff_only(request, call_next):
    """Staff API (queue, cases, documents, QC, dashboard) needs a staff user: X-User header, or ?user= for plain
    links such as a document file. Client portal endpoints (/client/...) are not affected."""
    path = request.url.path
    if path.startswith(STAFF_PREFIXES) and request.method != "OPTIONS":
        who = request.headers.get("x-user") or request.query_params.get("user")
        if who not in C.USERS:
            from fastapi.responses import JSONResponse
            return JSONResponse({"detail": "Staff only: send X-User of a risk analyst or approver."}, status_code=403)
    return await call_next(request)


# The pages call the API from the same origin; other sites may call it only if listed in CRDE_CORS_ORIGINS.
CORS_ORIGINS = [o.strip() for o in os.environ.get("CRDE_CORS_ORIGINS", "").split(",") if o.strip()]
if CORS_ORIGINS:
    app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_methods=["GET", "POST"], allow_headers=["Content-Type", "X-User"])

# outermost: security headers, body limit, rate limits and the application cap for the public demo
app.middleware("http")(protect)


def init_db() -> None:
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS decisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                pd_probability REAL NOT NULL,
                pd_percent REAL NOT NULL,
                decision TEXT NOT NULL,
                input_features TEXT NOT NULL,
                top_risk_reason TEXT,
                reason_codes_json TEXT NOT NULL
            )
            """
        )

        # Safe non-destructive migration for existing decisions tables
        existing_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(decisions)").fetchall()
        }
        migrations = [
            ("status", "TEXT NOT NULL DEFAULT 'NEW'"),
            ("assigned_to", "TEXT"),
            ("claimed_at", "TEXT"),
            ("final_decision", "TEXT"),
            ("analyst_note", "TEXT"),
            ("decided_at", "TEXT"),
            ("policy_json", "TEXT"),
            ("client_id", "INTEGER"),
            ("employment_type", "TEXT"),
            ("documents_submitted_at", "TEXT"),
            ("docs_requested_at", "TEXT"),
            ("docs_requested_json", "TEXT"),
            ("docs_resubmitted_at", "TEXT"),
            ("application_json", "TEXT"),
            ("required_docs_json", "TEXT"),
            ("decided_by", "TEXT"),
            ("is_sample", "INTEGER NOT NULL DEFAULT 0"),
            ("product_type", "TEXT"),
            ("amount", "REAL"),
            ("term_months", "INTEGER"),
            ("risk_grade", "TEXT"),
            ("required_authority", "INTEGER"),
            ("channel", "TEXT"),
            ("recommended_by", "TEXT"),
            ("recommended_at", "TEXT"),
            ("client_reason", "TEXT"),
        ]
        for col, col_def in migrations:
            if col not in existing_cols:
                conn.execute(f"ALTER TABLE decisions ADD COLUMN {col} {col_def}")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analyst_status_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                analyst TEXT NOT NULL,
                status_key TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS case_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                decision_id INTEGER NOT NULL,
                sender TEXT NOT NULL,
                body TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        init_documents_schema(conn)
        init_workflow_schema(conn)
        init_audit_schema(conn)
        init_oversight_schema(conn)
        conn.commit()


def serialize_decision(r: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": r["id"],
        "created_at": r["created_at"],
        "pd_probability": r["pd_probability"],
        "pd_percent": r["pd_percent"],
        "decision": r["decision"],
        "top_risk_reason": r["top_risk_reason"],
        "input_features": json.loads(r["input_features"]),
        "reason_codes": json.loads(r["reason_codes_json"]) if r["reason_codes_json"] else [],
        "status": r["status"],
        "assigned_to": r["assigned_to"],
        "claimed_at": r["claimed_at"],
        "final_decision": r["final_decision"],
        "analyst_note": r["analyst_note"],
        "decided_at": r["decided_at"],
        "policy": json.loads(r["policy_json"]) if r["policy_json"] else None,
        "client_id": r["client_id"],
        "employment_type": r["employment_type"],
        "documents_submitted_at": r["documents_submitted_at"],
        "docs_requested_at": r["docs_requested_at"],
        "docs_requested": json.loads(r["docs_requested_json"]) if r["docs_requested_json"] else None,
        "docs_resubmitted_at": r["docs_resubmitted_at"],
        "decided_by": r["decided_by"],
        "is_sample": bool(r["is_sample"]),
        "product_type": r["product_type"],
        "amount": r["amount"],
        "term_months": r["term_months"],
        "risk_grade": r["risk_grade"],
        "required_authority": r["required_authority"],
        "purpose": (json.loads(r["application_json"]).get("product", {}).get("purpose") if r["application_json"] else None),
        "consolidation_balance": (round(sum(float(l.get("balance", 0)) for l in json.loads(r["application_json"]).get("bureau", {}).get("loans", [])
                                            if l.get("consolidate")), 2) if r["application_json"] and r["product_type"] == "CONSOLIDATION" else None),
        "recommended_by": r["recommended_by"],
        "recommended_at": r["recommended_at"],
        "client_reason": r["client_reason"],
        "channel": r["channel"],
    }


def save_decision(
    pd_probability: float,
    pd_percent: float,
    decision: str,
    input_features: Dict[str, Any],
    top_risk: List[Dict[str, Any]],
    status: str = "NEW",
    policy_payload: Optional[Dict[str, Any]] = None,
    client_id: Optional[int] = None,
    employment_type: Optional[str] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> int:
    top_reason = top_risk[0]["feature"] if top_risk else None
    own = conn is None
    conn = conn or get_conn()
    try:
        cursor = conn.execute(
            """
            INSERT INTO decisions (
                created_at, pd_probability, pd_percent, decision,
                input_features, top_risk_reason, reason_codes_json, status, policy_json,
                client_id, employment_type
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                now_utc(),
                pd_probability,
                pd_percent,
                decision,
                json.dumps(input_features, ensure_ascii=False),
                top_reason,
                json.dumps(top_risk, ensure_ascii=False),
                status,
                json.dumps(policy_payload, ensure_ascii=False) if policy_payload is not None else None,
                client_id,
                employment_type,
            ),
        )
        if own:
            conn.commit()
        return int(cursor.lastrowid)
    finally:
        if own:
            conn.close()

init_db()
app.include_router(documents_router)
app.include_router(workflow_router)
app.include_router(oversight_router)
from backend.adjust import router as adjust_router  # noqa: E402
app.include_router(adjust_router)
from backend.liabilities import router as liabilities_router  # noqa: E402
app.include_router(liabilities_router)
from backend.scorecard import router as scorecard_router  # noqa: E402
app.include_router(scorecard_router)
app.include_router(applications_router)
from backend.sample_generator import router as sample_router  # noqa: E402
app.include_router(sample_router)

with open(META_PATH, "r", encoding="utf-8") as f:
    META: Dict[str, Any] = json.load(f)

FEATURES: List[str] = META["features"]
CAT_FEATURES: set = set(META["categorical_features"])
CAT_CATEGORIES: Dict[str, List[str]] = META["categories"]
DESCRIPTIONS: Dict[str, str] = META["descriptions"]
THRESHOLDS: Dict[str, float] = META["thresholds"]

BOOSTER = xgb.Booster()
BOOSTER.load_model(MODEL_PATH)

VALID_DECISIONS = {"APPROVE", "MANUAL_REVIEW", "REJECT"}
VALID_ANALYST_STATUSES = {"avail", "break", "meet", "train", "admin"}


class LoanApplicationRequest(BaseModel):
    features: Dict[str, Any] = Field(
        default_factory=dict,
        description="Dictionary of loan application features (omitted fields are treated as missing / NaN).",
        examples=[
            {
                "dateofbirth_337D": -9400,
                "days30_165L": 4,
                "days90_310L": 5,
                "days120_123L": 5,
                "avgdpdtolclosure24_3658938P": 12.0,
                "pctinstlsallpaidlate1d_3546856L": 0.25,
            }
        ],
    )
    context: Dict[str, Any] = Field(
        default_factory=lambda: {"documents_complete": True},
        description="Optional workflow context for policy stages 2-3 (e.g. documents_complete).",
    )


class ClaimRequest(BaseModel):
    analyst: str = Field(default="analyst_1", min_length=1, max_length=64)


class ClaimNextRequest(BaseModel):
    analyst: str = Field(default="analyst_1", min_length=1, max_length=64)
    decision: Optional[str] = Field(default=None, description="Optional filter: MANUAL_REVIEW, REJECT, APPROVE")


class ResolveRequest(BaseModel):
    analyst: str = Field(default="analyst_1", min_length=1, max_length=64)
    action: str = Field(..., description="ACCEPT, ESCALATE, or OVERRIDE")
    final_decision: Optional[str] = Field(default=None, description="Required for OVERRIDE")
    note: str = Field(default="", max_length=1000)
    reject_reason: Optional[str] = Field(default=None, description="Basic reason shown to the client (RJ_*) for REJECT")


class MessageRequest(BaseModel):
    sender: str = Field(default="You", min_length=1, max_length=64)
    body: str = Field(..., min_length=1, max_length=1000)


class AnalystStatusRequest(BaseModel):
    analyst: str = Field(default="analyst_1", min_length=1, max_length=64)
    status_key: str = Field(..., description="avail, break, meet, train, or admin")


def prepare_dataframe(raw_features: Dict[str, Any]) -> pd.DataFrame:
    row = {col: raw_features.get(col, np.nan) for col in FEATURES}
    df = pd.DataFrame([row])

    for col in FEATURES:
        if col in CAT_FEATURES:
            val = df[col].astype("string")
            df[col] = pd.Categorical(val, categories=CAT_CATEGORIES.get(col, []))
        else:
            df[col] = pd.to_numeric(df[col], errors="coerce").astype("float32")

    return df


@app.get("/", include_in_schema=False)
def serve_frontend():
    # demo start page: client portal or analyst workspace; policy version and case counts are filled in here
    conn = get_conn()
    try:
        by_status = dict(conn.execute("SELECT status, COUNT(*) FROM decisions GROUP BY status").fetchall())
    finally:
        conn.close()
    fill = {
        "POLICY_VERSION": C.POLICY_VERSION,
        "QUEUE": by_status.get("NEW", 0),
        "IN_REVIEW": by_status.get("IN_REVIEW", 0),
        "OPEN_CLIENT": by_status.get("AWAITING_DOCUMENTS", 0) + by_status.get("OFFER_PENDING", 0),
        "DECIDED": by_status.get("DECIDED", 0),
    }
    page = (BASE_DIR / "hub.html").read_text(encoding="utf-8")
    for key, value in fill.items():
        page = page.replace("{{" + key + "}}", str(value))
    return HTMLResponse(page)


@app.get("/panel", include_in_schema=False)
def serve_panel():
    if not PANEL_PATH.exists():
        raise HTTPException(status_code=404, detail="Missing backend/panel.html")
    return FileResponse(PANEL_PATH)


@app.get("/case", include_in_schema=False)
def case_page():
    return FileResponse(INDEX_PATH)


@app.get("/static/nav.js", include_in_schema=False)
def nav_js():
    return FileResponse(BASE_DIR / "nav.js", media_type="text/javascript")


@app.get("/static/shared.css", include_in_schema=False)
def shared_css():
    return FileResponse(BASE_DIR / "shared.css", media_type="text/css")


@app.get("/lists", include_in_schema=False)
def lists_page():
    return FileResponse(BASE_DIR / "lists.html")


@app.get("/qc", include_in_schema=False)
def qc_page():
    return FileResponse(BASE_DIR / "qc.html")


@app.get("/dashboard", include_in_schema=False)
def dashboard_page():
    return FileResponse(BASE_DIR / "dashboard.html")


@app.get("/client", include_in_schema=False)
def serve_client_portal():
    return FileResponse(CLIENT_PATH)


@app.get("/health")
def health_check():
    return {"status": "ok", "model_loaded": True, "num_features": len(FEATURES), "db_path": str(DB_PATH.name)}


@app.get("/model-info")
def model_info():
    return {
        "features_count": len(FEATURES),
        "categorical_features_count": len(CAT_FEATURES),
        "cutoff_week": META.get("cutoff_week"),
        "thresholds": THRESHOLDS,
        "descriptions": DESCRIPTIONS,
        "sample_features": FEATURES[:15],
    }


@app.get("/decisions")
def list_decisions(
    limit: int = Query(default=50, ge=1, le=200),
    status: Optional[str] = Query(default=None),
    decision: Optional[str] = Query(default=None),
    assigned_to: Optional[str] = Query(default=None),
):
    clauses = []
    params: List[Any] = []
    if status:
        clauses.append("status = ?")
        params.append(status.upper())
    if decision:
        clauses.append("decision = ?")
        params.append(decision.upper())
    if assigned_to:
        clauses.append("assigned_to = ?")
        params.append(assigned_to)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)

    with get_conn() as conn:
        rows = conn.execute(
            f"""
            SELECT *
            FROM decisions
            {where_sql}
            ORDER BY id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()

    results = []
    with get_conn() as conn:
        for r in rows:
            item = serialize_decision(r)
            summ = documents_summary(conn, r["id"], r["employment_type"])
            req = summ["required"]
            docs = summ["documents"]
            item["docs"] = {
                "required": len(req),
                "provided": sum(1 for c in req if c["provided"]),
                "verified": sum(1 for c in req if c["review_status"] == "VERIFIED"),
                "rejected": sum(1 for d in docs if d["review_status"] == "REJECTED"),
                "pending": sum(1 for d in docs if d["review_status"] == "PENDING"),
                "uploaded": len(docs),
            }
            item["client_flags"] = client_flag_state(conn, r["client_id"])
            cl = get_client(conn, r["client_id"])
            item["client_name"] = f"{cl['first_name']} {cl['last_name']}" if cl else None
            results.append(item)
    return {"count": len(results), "items": results}


@app.get("/decisions/{decision_id}")
def get_decision(decision_id: int):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=f"Application #{decision_id} not found")
    out = serialize_decision(row)
    with get_conn() as conn:
        out["client"] = get_client(conn, row["client_id"])
        out["documents"] = documents_summary(conn, decision_id, row["employment_type"])
        out["client_flags"] = client_flag_state(conn, row["client_id"])
    return out


@app.post("/decisions/claim-next")
def claim_next(payload: ClaimNextRequest):
    if payload.analyst not in C.USERS:
        raise HTTPException(status_code=403, detail="Unknown user.")
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if payload.decision and payload.decision.upper() != "ALL":
            row = conn.execute(
                """
                SELECT id FROM decisions
                WHERE status = 'NEW' AND decision = ?
                ORDER BY id ASC
                LIMIT 1
                """,
                (payload.decision.upper(),),
            ).fetchone()
        else:
            row = conn.execute(
                """
                SELECT id FROM decisions
                WHERE status = 'NEW'
                ORDER BY id ASC
                LIMIT 1
                """
            ).fetchone()

        if not row:
            conn.rollback()
            raise HTTPException(status_code=404, detail="No available applications in this queue.")

        dec_id = row["id"]
        conn.execute(
            """
            UPDATE decisions
            SET status = 'IN_REVIEW', assigned_to = ?, claimed_at = ?
            WHERE id = ? AND status = 'NEW'
            """,
            (payload.analyst, now_utc(), dec_id),
        )
        audit(conn, payload.analyst, 'ANALYST', 'CASE_CLAIMED', dec_id, via='claim-next')
        updated = conn.execute("SELECT * FROM decisions WHERE id = ?", (dec_id,)).fetchone()
        conn.commit()
    return serialize_decision(updated)


@app.post("/decisions/{decision_id}/claim")
def claim_decision(decision_id: int, payload: ClaimRequest):
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
        if not row:
            conn.rollback()
            raise HTTPException(status_code=404, detail=f"Application #{decision_id} not found")
        if payload.analyst not in C.USERS:
            conn.rollback()
            raise HTTPException(status_code=403, detail="Unknown user.")
        if row["status"] not in ("NEW", "ESCALATED"):
            conn.rollback()
            raise HTTPException(
                status_code=409,
                detail=f"Application #{decision_id} is in status {row['status']} (assigned to: {row['assigned_to']}).",
            )

        conn.execute(
            """
            UPDATE decisions
            SET status = 'IN_REVIEW', assigned_to = ?, claimed_at = ?
            WHERE id = ? AND status IN ('NEW', 'ESCALATED')
            """,
            (payload.analyst, now_utc(), decision_id),
        )
        audit(conn, payload.analyst, 'ANALYST', 'CASE_CLAIMED', decision_id)
        updated = conn.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
        conn.commit()
    return serialize_decision(updated)


@app.post("/decisions/{decision_id}/release")
def release_decision(decision_id: int, request: Request):
    who = request.headers.get("x-user") or request.query_params.get("user")     # checked by the staff middleware
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Application #{decision_id} not found")
        if row["status"] != "IN_REVIEW":
            raise HTTPException(status_code=409, detail="Only IN_REVIEW applications can be returned to the queue.")
        if row["assigned_to"] != who:
            raise HTTPException(status_code=409, detail=f"The case is assigned to {row['assigned_to']}.")

        conn.execute(
            """
            UPDATE decisions
            SET status = 'NEW', assigned_to = NULL, claimed_at = NULL
            WHERE id = ?
            """,
            (decision_id,),
        )
        audit(conn, who, 'ANALYST', 'CASE_RELEASED', decision_id)
        updated = conn.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
        conn.commit()
    return serialize_decision(updated)


def needs_four_eyes(row, pol) -> bool:
    """Four-eyes principle: analyst approvals at / above FOUR_EYES_AMOUNT or with documentary exceptions."""
    return float(row["amount"] or 0) >= C.FOUR_EYES_AMOUNT or bool(pol.get("exceptions_required"))


TERMINAL_STATUSES = {"DECIDED", "AUTO_REJECTED", "AUTO_CLOSED", "WITHDRAWN", "ON_HOLD"}


@app.post("/decisions/{decision_id}/resolve")
def resolve_decision(decision_id: int, payload: ResolveRequest):
    """Analyst decision. APPROVE requires (a) delegated authority >= the policy's required level and
    (b) every required document VERIFIED. REJECT / OVERRIDE require a justification."""
    action = payload.action.upper()
    note = payload.note.strip()
    level = C.USERS.get(payload.analyst, 1)

    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")   # two clicks at once: the second sees the first one's result
        row = conn.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Application #{decision_id} not found")
        if row["status"] in TERMINAL_STATUSES:
            raise HTTPException(status_code=409, detail=f"Application is already {row['status']}.")

        model_dec = row["decision"]
        second = row["status"] == "AWAITING_SECOND_APPROVAL"
        if second and payload.analyst == row["recommended_by"]:
            raise HTTPException(status_code=409, detail="Four-eyes principle: the second approval must come from a different user.")
        if second and action == "RETURN":
            if len(note) < 10:
                raise HTTPException(status_code=422, detail="Say what the analyst should check or fix (at least 10 characters).")
            conn.execute("""UPDATE decisions SET status = 'IN_REVIEW', assigned_to = ?, claimed_at = ?,
                            analyst_note = ? WHERE id = ?""",
                         (row["recommended_by"], now_utc(), f"{row['analyst_note'] or ''} | returned: {note}".strip(" |"), decision_id))
            audit(conn, payload.analyst, 'APPROVER', 'RECOMMENDATION_RETURNED', decision_id, to=row["recommended_by"], note=note)
            updated = conn.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
            conn.commit()
            return serialize_decision(updated)
        if second and action not in ("APPROVE", "REJECT"):
            raise HTTPException(status_code=422, detail="Risk approver: APPROVE, REJECT or RETURN to the analyst.")
        if second and C.USERS.get(payload.analyst, 0) < C.APPROVER:
            raise HTTPException(status_code=403, detail="Only the risk approver gives the second approval.")
        if not second and payload.analyst not in C.USERS:
            raise HTTPException(status_code=403, detail="Unknown user.")
        if not second and row["status"] != "IN_REVIEW":
            raise HTTPException(status_code=409, detail=f"Take the case first: it is {row['status']}.")
        if not second and row["assigned_to"] != payload.analyst:
            raise HTTPException(status_code=409, detail=f"The case is assigned to {row['assigned_to']}.")
        if action == "ESCALATE":
            raise HTTPException(status_code=422, detail="There is no escalation: APPROVE sends the case to the approver when it is above your authority.")
        else:
            if action == "APPROVE":
                final_dec = "APPROVE"
            elif action == "REJECT":
                final_dec = "REJECT"
            elif action == "ACCEPT":
                if model_dec not in ("APPROVE", "REJECT"):
                    raise HTTPException(status_code=422, detail="The engine routed this case for review: choose APPROVE or REJECT.")
                final_dec = model_dec
            elif action == "OVERRIDE":
                if not payload.final_decision or payload.final_decision.upper() not in VALID_DECISIONS:
                    raise HTTPException(status_code=422, detail="Provide a valid final_decision (APPROVE, MANUAL_REVIEW, REJECT).")
                final_dec = payload.final_decision.upper()
                if final_dec == model_dec:
                    raise HTTPException(status_code=422, detail="Override decision must differ from the model decision.")
            else:
                raise HTTPException(status_code=422, detail="Unknown action. Use APPROVE, REJECT, ESCALATE, ACCEPT or OVERRIDE.")
            if (final_dec == "REJECT" or action == "OVERRIDE") and len(note) < 10:
                raise HTTPException(status_code=422, detail="Justification must be at least 10 characters.")
            new_status = "DECIDED"

            if final_dec == "APPROVE":
                pol = json.loads(row["policy_json"]) if row["policy_json"] else {}
                required = int(row["required_authority"] or pol.get("required_authority") or 1)
                if pol.get("exceptions_required") and len(note) < 10:
                    raise HTTPException(status_code=422, detail="Exceptions are applied: justification of at least 10 characters required.")
                summ = documents_summary(conn, decision_id, row["employment_type"])
                if summ["required"] and not summ["all_required_verified"]:
                    raise HTTPException(status_code=409, detail="All required documents must be VERIFIED before approval.")
                if not second and level < C.APPROVER:   # a risk analyst only recommends; the risk approver approves
                    conn.execute("""UPDATE decisions SET status = 'AWAITING_SECOND_APPROVAL', recommended_by = ?, recommended_at = ?,
                                    analyst_note = ?, assigned_to = NULL WHERE id = ?""",
                                 (payload.analyst, now_utc(), note or None, decision_id))
                    audit(conn, payload.analyst, 'ANALYST', 'APPROVAL_RECOMMENDED', decision_id, authority_level=level,
                          amount=row["amount"], note=note or None, rule="authority" if level < required else "four-eyes", required_authority=required)
                    updated = conn.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
                    conn.commit()
                    return serialize_decision(updated)
            reason = None
            if final_dec == "REJECT":
                reason = (payload.reject_reason or "").upper()
                if reason not in C.ANALYST_REJECT_REASONS:
                    raise HTTPException(status_code=422, detail=f"Choose the reason shown to the client: {', '.join(C.ANALYST_REJECT_REASONS)}.")

        conn.execute(
            """
            UPDATE decisions
            SET status = ?, assigned_to = CASE WHEN ? = 'ESCALATED' THEN NULL ELSE COALESCE(assigned_to, ?) END,
                final_decision = ?, analyst_note = ?, decided_at = ?, decided_by = ?
            WHERE id = ?
            """,
            (new_status, new_status, payload.analyst, final_dec,
             (f"{row['analyst_note']} | 2nd: {note}" if second and row["analyst_note"] and note else note or row["analyst_note"] if second else note or None),
             now_utc(), payload.analyst if new_status == "DECIDED" else None, decision_id),
        )
        if new_status == "DECIDED" and final_dec == "REJECT":
            conn.execute("UPDATE decisions SET client_reason = ? WHERE id = ?", (reason, decision_id))
        if new_status == "DECIDED" and row["client_id"]:
            from backend.workflow import add_message as wf_msg
            if final_dec == "APPROVE":
                wf_msg(conn, decision_id, payload.analyst, "ANALYST",
                       f"Your application has been approved by our credit analyst: {row['amount'] or 0:,.0f} PLN for {row['term_months']} months.")
            elif final_dec == "REJECT":
                wf_msg(conn, decision_id, payload.analyst, "ANALYST",
                       C.REASON_MESSAGES[reason] + " " + C.HUMAN_DECISION_NOTE)
        audit(conn, payload.analyst, 'ANALYST', 'APPROVAL_CONFIRMED' if second and final_dec == "APPROVE" else 'CASE_RESOLVED',
              decision_id, action=action, authority_level=level, model_decision=model_dec, final_decision=final_dec,
              status=new_status, note=note or None, reject_reason=reason if final_dec == "REJECT" else None,
              first_approver=row["recommended_by"] if second else None)
        updated = conn.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
        conn.commit()
    return serialize_decision(updated)


@app.get("/decisions/{decision_id}/messages")
def list_messages(decision_id: int):
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, decision_id, sender, sender_role, body, created_at
            FROM case_messages
            WHERE decision_id = ?
            ORDER BY id ASC
            """,
            (decision_id,),
        ).fetchall()
    return {"count": len(rows), "items": [dict(r) for r in rows]}


@app.post("/decisions/{decision_id}/messages")
def add_message(decision_id: int, payload: MessageRequest):
    if payload.sender.strip() not in C.USERS:
        raise HTTPException(status_code=403, detail="Unknown user.")
    with get_conn() as conn:
        exists = conn.execute("SELECT id FROM decisions WHERE id = ?", (decision_id,)).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail=f"Application #{decision_id} not found")
        audit(conn, payload.sender.strip(), 'ANALYST', 'MESSAGE_SENT', decision_id)
        cur = conn.execute(
            """
            INSERT INTO case_messages (decision_id, sender, body, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (decision_id, payload.sender.strip(), payload.body.strip(), now_utc()),
        )
        row = conn.execute("SELECT * FROM case_messages WHERE id = ?", (cur.lastrowid,)).fetchone()
        conn.commit()
    return dict(row)


@app.get("/analyst/status")
def get_analyst_status(analyst: str = Query(default="analyst_1")):
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, analyst, status_key, created_at
            FROM analyst_status_events
            WHERE analyst = ?
            ORDER BY id ASC
            """,
            (analyst,),
        ).fetchall()
    events = [dict(r) for r in rows]
    current = events[-1]["status_key"] if events else "avail"
    return {"analyst": analyst, "current": current, "events": events}


@app.post("/analyst/status")
def set_analyst_status(payload: AnalystStatusRequest):
    sk = payload.status_key.lower()
    if sk not in VALID_ANALYST_STATUSES:
        raise HTTPException(status_code=422, detail=f"Unknown status: {sk}")
    if payload.analyst not in C.USERS:
        raise HTTPException(status_code=403, detail="Unknown user.")
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO analyst_status_events (analyst, status_key, created_at)
            VALUES (?, ?, ?)
            """,
            (payload.analyst, sk, now_utc()),
        )
        row = conn.execute("SELECT * FROM analyst_status_events WHERE id = ?", (cur.lastrowid,)).fetchone()
        conn.commit()
    return dict(row)


def _contrib_items(df: pd.DataFrame, series: pd.Series) -> List[Dict[str, Any]]:
    items = []
    for feat, val in series.items():
        raw_val = df[feat].iloc[0]
        items.append(
            {
                "feature": feat,
                "value": None if pd.isna(raw_val) else (raw_val.item() if hasattr(raw_val, "item") else str(raw_val)),
                "shap_impact": round(float(val), 4),
                "description": DESCRIPTIONS.get(feat, feat),
            }
        )
    return items


def score_features(features: Dict[str, Any]) -> Dict[str, Any]:
    """ML scoring only (PD + SHAP reason codes). No policy here."""
    df = prepare_dataframe(features)
    dmatrix = xgb.DMatrix(df, enable_categorical=True)
    pd_score = float(BOOSTER.predict(dmatrix)[0])
    contribs = BOOSTER.predict(dmatrix, pred_contribs=True)[0, :-1]
    shap_series = pd.Series(contribs, index=FEATURES)
    risk = shap_series.sort_values(ascending=False).head(5)
    prot = shap_series.sort_values(ascending=True).head(3)
    return {
        "pd_score": pd_score,
        "pd_probability": round(pd_score, 4),
        "pd_percent": round(pd_score * 100, 2),
        "top_risk": _contrib_items(df, risk[risk > 0]),
        "top_protective": _contrib_items(df, prot[prot < 0]),
    }


@app.post("/predict", tags=["sandbox"])
def predict(payload: LoanApplicationRequest, queue: bool = False):
    """Sandbox: ML model only, no credit policy. Nothing is stored unless `?queue=true`; then the case
    goes to the analyst queue marked SAMPLE (model demonstration)."""
    sc = score_features(payload.features)
    p = sc["pd_score"]
    band = "APPROVE" if p < THRESHOLDS.get("approve_max_pd", 0.03) else ("MANUAL_REVIEW" if p < THRESHOLDS.get("manual_review_max_pd", 0.07) else "REJECT")
    decision_id, status = None, "NOT_STORED"
    if queue:
        policy_payload = {"mode": "MODEL_ONLY", "policy_version": "model-only", "outcome": band,
                          "note": "Sandbox: scored via /predict, ML model only, credit policy not applied."}
        decision_id = save_decision(
            pd_probability=sc["pd_probability"], pd_percent=sc["pd_percent"], decision=band,
            input_features=payload.features, top_risk=sc["top_risk"], status="NEW", policy_payload=policy_payload,
        )
        status = "NEW"
        with get_conn() as conn:
            conn.execute("UPDATE decisions SET is_sample = 1 WHERE id = ?", (decision_id,))
            audit(conn, "api", "SYSTEM", "APPLICATION_SCORED", decision_id, model_band=band, sandbox=True)
            conn.commit()
    return {
        "decision_id": decision_id, "pd_probability": sc["pd_probability"], "pd_percent": sc["pd_percent"],
        "decision": band, "status": status, "sandbox": True, "thresholds": THRESHOLDS,
        "reason_codes_increasing_risk": sc["top_risk"], "reason_codes_reducing_risk": sc["top_protective"],
    }


set_scorer(score_features)


@app.get("/analyst/users", tags=["analyst"])
def analyst_users():
    return {u: {"level": lvl, "role": C.AUTHORITY_LEVELS[lvl][0],
                "max_exposure": None if C.AUTHORITY_LEVELS[lvl][1] == float("inf") else C.AUTHORITY_LEVELS[lvl][1]}
            for u, lvl in C.USERS.items()}


@app.get("/decisions/{decision_id}/audit", tags=["audit"])
def decision_audit(decision_id: int):
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM audit_log WHERE decision_id = ? ORDER BY id ASC", (decision_id,)).fetchall()
    items = [{**dict(r), "details": json.loads(r["details_json"]) if r["details_json"] else None} for r in rows]
    for i in items:
        i.pop("details_json")
    return {"count": len(items), "items": items}
