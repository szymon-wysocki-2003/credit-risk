import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
import xgboost as xgb
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend.db import DB_PATH, audit, get_conn, init_audit_schema, now_utc
from backend.documents import (
    documents_summary,
    ensure_no_open_application,
    get_client,
    init_documents_schema,
    router as documents_router,
    upsert_client,
)
from backend.policy import EMPLOYMENT_TYPES, evaluate_application
from backend.workflow import WAITING_STATUS, add_message as add_case_message, client_flag_state, init_workflow_schema
from backend.workflow import router as workflow_router

ROOT_DIR = Path(__file__).resolve().parent.parent
ARTIFACTS_DIR = ROOT_DIR / "ml" / "artifacts"
MODEL_PATH = ARTIFACTS_DIR / "xgb_model.json"
META_PATH = ARTIFACTS_DIR / "metadata.json"
BASE_DIR = Path(__file__).resolve().parent
INDEX_PATH = BASE_DIR / "index.html"
PANEL_PATH = BASE_DIR / "panel.html"
CLIENT_PATH = BASE_DIR / "client.html"

app = FastAPI(
    title="Credit Risk Decision Engine API",
    description="Credit risk scoring API (PD, decision, SHAP reason codes) and analyst workflow backed by SQLite.",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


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
    return FileResponse(INDEX_PATH)


@app.get("/panel", include_in_schema=False)
def serve_panel():
    if not PANEL_PATH.exists():
        raise HTTPException(status_code=404, detail="Missing backend/panel.html")
    return FileResponse(PANEL_PATH)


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
        if row["status"] != "NEW":
            conn.rollback()
            raise HTTPException(
                status_code=409,
                detail=f"Application #{decision_id} is in status {row['status']} (assigned to: {row['assigned_to']}).",
            )

        conn.execute(
            """
            UPDATE decisions
            SET status = 'IN_REVIEW', assigned_to = ?, claimed_at = ?
            WHERE id = ? AND status = 'NEW'
            """,
            (payload.analyst, now_utc(), decision_id),
        )
        audit(conn, payload.analyst, 'ANALYST', 'CASE_CLAIMED', decision_id)
        updated = conn.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
        conn.commit()
    return serialize_decision(updated)


@app.post("/decisions/{decision_id}/release")
def release_decision(decision_id: int):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Application #{decision_id} not found")
        if row["status"] != "IN_REVIEW":
            raise HTTPException(status_code=409, detail="Only IN_REVIEW applications can be returned to the queue.")

        conn.execute(
            """
            UPDATE decisions
            SET status = 'NEW', assigned_to = NULL, claimed_at = NULL
            WHERE id = ?
            """,
            (decision_id,),
        )
        audit(conn, row["assigned_to"] or "unknown", 'ANALYST', 'CASE_RELEASED', decision_id)
        updated = conn.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
        conn.commit()
    return serialize_decision(updated)


@app.post("/decisions/{decision_id}/resolve")
def resolve_decision(decision_id: int, payload: ResolveRequest):
    action = payload.action.upper()
    note = payload.note.strip()

    with get_conn() as conn:
        row = conn.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Application #{decision_id} not found")

        model_dec = row["decision"]
        if action == "ACCEPT":
            new_status = "DECIDED"
            final_dec = model_dec
        elif action == "ESCALATE":
            new_status = "ESCALATED"
            final_dec = row["final_decision"]
        elif action == "OVERRIDE":
            if not payload.final_decision or payload.final_decision.upper() not in VALID_DECISIONS:
                raise HTTPException(status_code=422, detail="Provide a valid final_decision (APPROVE, MANUAL_REVIEW, REJECT).")
            final_dec = payload.final_decision.upper()
            if final_dec == model_dec:
                raise HTTPException(status_code=422, detail="Override decision must differ from the model decision.")
            if len(note) < 10:
                raise HTTPException(status_code=422, detail="Override justification must be at least 10 characters.")
            new_status = "DECIDED"
        else:
            raise HTTPException(status_code=422, detail="Unknown action. Use ACCEPT, ESCALATE, or OVERRIDE.")

        conn.execute(
            """
            UPDATE decisions
            SET status = ?, assigned_to = COALESCE(assigned_to, ?),
                final_decision = ?, analyst_note = ?, decided_at = ?
            WHERE id = ?
            """,
            (new_status, payload.analyst, final_dec, note or None, now_utc(), decision_id),
        )
        audit(conn, payload.analyst, 'ANALYST', 'CASE_RESOLVED', decision_id, action=action,
              model_decision=model_dec, final_decision=final_dec, status=new_status, note=note or None)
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


def run_policy(pd_score: float, features: Dict[str, Any], context: Dict[str, Any]):
    policy = evaluate_application(pd_score=pd_score, features=features, thresholds=THRESHOLDS, context=context)
    payload = {
        "outcome": policy.outcome,
        "panel_eligible": policy.panel_eligible,
        "rejected_at_stage": policy.rejected_at_stage,
        "policy_version": policy.policy_version,
        "suspicious_flags": policy.suspicious_flags,
        "warnings": policy.warnings,
        "context": context,
        "stages": [
            {"stage": st.stage.value, "passed": st.passed, "code": st.code, "detail": st.detail}
            for st in policy.stages
        ],
    }
    return policy, payload


@app.post("/predict")
def predict(payload: LoanApplicationRequest):
    sc = score_features(payload.features)
    policy, policy_payload = run_policy(sc["pd_score"], payload.features, payload.context)
    initial_status = "NEW" if policy.panel_eligible else "AUTO_REJECTED"
    decision_id = save_decision(
        pd_probability=sc["pd_probability"],
        pd_percent=sc["pd_percent"],
        decision=policy.outcome,
        input_features=payload.features,
        top_risk=sc["top_risk"],
        status=initial_status,
        policy_payload=policy_payload,
    )
    with get_conn() as conn:
        audit(conn, "api", "SYSTEM", "APPLICATION_SCORED", decision_id, status=initial_status, outcome=policy.outcome)
        conn.commit()
    return {
        "decision_id": decision_id,
        "pd_probability": sc["pd_probability"],
        "pd_percent": sc["pd_percent"],
        "decision": policy.outcome,
        "status": initial_status,
        "panel_eligible": policy.panel_eligible,
        "rejected_at_stage": policy.rejected_at_stage,
        "policy_version": policy.policy_version,
        "suspicious_flags": policy.suspicious_flags,
        "thresholds": THRESHOLDS,
        "reason_codes_increasing_risk": sc["top_risk"],
        "reason_codes_reducing_risk": sc["top_protective"],
    }


# ---------- client-facing application flow ----------

class ClientApplicationRequest(BaseModel):
    pesel: str = Field(..., min_length=11, max_length=11)
    id_number: str = Field(..., min_length=9, max_length=12, description="ID card series + number, e.g. ABC123456")
    first_name: str = Field(..., min_length=1, max_length=64)
    last_name: str = Field(..., min_length=1, max_length=64)
    employment_type: str = Field(..., description="UOP, JDG or COMPANY")
    features: Dict[str, Any] = Field(default_factory=dict)


BLACKLIST_POLICY = {
    "outcome": "AUTO_REJECT",
    "panel_eligible": False,
    "rejected_at_stage": "CLIENT_BLACKLIST",
    "policy_version": "client-flags-v1",
    "suspicious_flags": ["CLIENT_BLACKLISTED"],
    "warnings": [],
    "stages": [{"stage": "CLIENT_BLACKLIST", "passed": False, "code": "BLACKLISTED",
                "detail": "Client is permanently blacklisted by an analyst."}],
}


class ClientIdentity(BaseModel):
    pesel: str
    id_number: str


@app.post("/client/applications", tags=["client"])
def client_create_application(payload: ClientApplicationRequest):
    """Client submits an application. It waits in AWAITING_DOCUMENTS until documents are submitted."""
    emp = payload.employment_type.upper()
    if emp not in EMPLOYMENT_TYPES:
        raise HTTPException(status_code=422, detail="employment_type must be UOP, JDG or COMPANY.")
    sc = score_features(payload.features)
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        client_id = upsert_client(conn, payload.pesel, payload.id_number, payload.first_name, payload.last_name)
        ensure_no_open_application(conn, client_id)
        blacklisted = client_flag_state(conn, client_id)["blacklisted"]
        status = "AUTO_REJECTED" if blacklisted else "AWAITING_DOCUMENTS"
        decision_id = save_decision(
            pd_probability=sc["pd_probability"],
            pd_percent=sc["pd_percent"],
            decision="AUTO_REJECT" if blacklisted else "PENDING",
            input_features=payload.features,
            top_risk=sc["top_risk"],
            status=status,
            policy_payload=BLACKLIST_POLICY if blacklisted else None,
            client_id=client_id,
            employment_type=emp,
            conn=conn,
        )
        audit(conn, 'client', 'CLIENT', 'APPLICATION_CREATED', decision_id, client_id,
              employment_type=emp, status=status, pd_percent=sc['pd_percent'])
        conn.commit()
        summary = documents_summary(conn, decision_id, emp)
    return {"decision_id": decision_id, "status": status, **summary}


@app.post("/client/applications/{decision_id}/submit", tags=["client"])
def client_submit_documents(decision_id: int, payload: ClientIdentity):
    """Client confirms the document set is complete; policy runs and routes the case."""
    from backend.documents import load_owned_application

    with get_conn() as conn:
        row = load_owned_application(conn, decision_id, payload.pesel, payload.id_number)
        if row["status"] == WAITING_STATUS:
            ts = now_utc()
            conn.execute(
                "UPDATE decisions SET status = 'IN_REVIEW', docs_resubmitted_at = ? WHERE id = ?",
                (ts, decision_id),
            )
            add_case_message(conn, decision_id, "System", "SYSTEM", "Applicant submitted additional documents; case returned to the analyst.")
            audit(conn, "client", "CLIENT", "ADDITIONAL_DOCUMENTS_SUBMITTED", decision_id, row["client_id"])
            conn.commit()
            return {"decision_id": decision_id, "status": "IN_REVIEW", "docs_resubmitted_at": ts}
        if row["status"] != "AWAITING_DOCUMENTS":
            raise HTTPException(status_code=409, detail=f"Application is already {row['status']}.")
        summary = documents_summary(conn, decision_id, row["employment_type"])
        if not summary["all_required_provided"]:
            missing = [c["doc_type"] for c in summary["required"] if not c["provided"]]
            raise HTTPException(status_code=422, detail=f"Missing required documents: {', '.join(missing)}")

        features = json.loads(row["input_features"])
        policy, policy_payload = run_policy(row["pd_probability"], features, {"documents_complete": True})
        flags = client_flag_state(conn, row["client_id"])
        outcome = policy.outcome
        if flags["blacklisted"]:
            policy_payload = BLACKLIST_POLICY
            outcome, status = "AUTO_REJECT", "AUTO_REJECTED"
        elif not policy.panel_eligible and flags["bypass"]:
            # Whitelisted client: automatic rejection is overridden, case goes to an analyst.
            policy_payload["bypass_applied"] = True
            policy_payload["suspicious_flags"].append("BYPASS_APPLIED")
            outcome, status = "MANUAL_REVIEW", "NEW"
        else:
            status = "NEW" if policy.panel_eligible else "AUTO_REJECTED"
        conn.execute(
            """
            UPDATE decisions SET status = ?, decision = ?, policy_json = ?, documents_submitted_at = ?
            WHERE id = ? AND status = 'AWAITING_DOCUMENTS'
            """,
            (status, outcome, json.dumps(policy_payload), now_utc(), decision_id),
        )
        audit(conn, 'client', 'CLIENT', 'DOCUMENTS_SUBMITTED', decision_id, row['client_id'],
              status=status, outcome=outcome, bypass_applied=bool(policy_payload.get('bypass_applied')))
        conn.commit()
    return {"decision_id": decision_id, "status": status}


@app.get("/decisions/{decision_id}/audit", tags=["audit"])
def decision_audit(decision_id: int):
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM audit_log WHERE decision_id = ? ORDER BY id ASC", (decision_id,)).fetchall()
    items = [{**dict(r), "details": json.loads(r["details_json"]) if r["details_json"] else None} for r in rows]
    for i in items:
        i.pop("details_json")
    return {"count": len(items), "items": items}
