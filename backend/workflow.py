"""Analyst workflow extensions:
- client flags: BLACKLIST (block until an approver removes it) and BYPASS (whitelist: automatic rules do not reject)
- request for additional documents (status WAITING_FOR_ADDITIONAL_DOCUMENTS + chat notification)
- applicant-side chat (client / advisor)
All flag events are append-only.
"""
import json
import sqlite3
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from backend.db import audit, get_conn, now_utc
from backend.policy_config import APPROVER, USERS
from backend.documents import load_owned_application
from backend.policy import DOCUMENT_TYPES

router = APIRouter()

WAITING_STATUS = "WAITING_FOR_ADDITIONAL_DOCUMENTS"
FLAG_ACTIONS = {"BLACKLIST", "REMOVE_BLACKLIST", "BYPASS", "REVOKE_BYPASS"}


def init_workflow_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS client_flags (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            client_id INTEGER NOT NULL REFERENCES clients(id),
            action TEXT NOT NULL,
            reason TEXT NOT NULL,
            analyst TEXT NOT NULL,
            decision_id INTEGER,
            created_at TEXT NOT NULL
        );
        CREATE TRIGGER IF NOT EXISTS client_flags_no_update BEFORE UPDATE ON client_flags
        BEGIN SELECT RAISE(ABORT, 'client flag history is append-only'); END;
        CREATE TRIGGER IF NOT EXISTS client_flags_no_delete BEFORE DELETE ON client_flags
        BEGIN SELECT RAISE(ABORT, 'client flag history is append-only'); END;
        """
    )
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(case_messages)").fetchall()}
    if "sender_role" not in cols:
        conn.execute("ALTER TABLE case_messages ADD COLUMN sender_role TEXT NOT NULL DEFAULT 'ANALYST'")


def client_flag_state(conn: sqlite3.Connection, client_id: Optional[int]) -> Dict[str, Any]:
    if client_id is None:
        return {"blacklisted": False, "bypass": False}
    rows = conn.execute(
        "SELECT action FROM client_flags WHERE client_id = ? ORDER BY id ASC", (client_id,)
    ).fetchall()
    blacklisted = bypass = False
    for r in rows:                       # replay the history: the latest event of each kind wins
        a = r["action"]
        if a == "BLACKLIST":
            blacklisted, bypass = True, False
        elif a == "REMOVE_BLACKLIST":
            blacklisted = False
        elif a == "BYPASS":
            bypass = True
        elif a == "REVOKE_BYPASS":
            bypass = False
    return {"blacklisted": blacklisted, "bypass": bypass and not blacklisted}


def _last_id(conn: sqlite3.Connection, table: str, decision_id: int) -> int:
    return int(conn.execute(f"SELECT COALESCE(MAX(id), 0) FROM {table} WHERE decision_id = ?", (decision_id,)).fetchone()[0])


def add_message(conn: sqlite3.Connection, decision_id: int, sender: str, role: str, body: str) -> None:
    conn.execute(
        "INSERT INTO case_messages (decision_id, sender, body, created_at, sender_role) VALUES (?, ?, ?, ?, ?)",
        (decision_id, sender, body, now_utc(), role),
    )


# ---------- client flags ----------

class ClientFlagRequest(BaseModel):
    analyst: str = Field(default="analyst_1", min_length=1, max_length=64)
    action: str = Field(..., description="BLACKLIST, BYPASS (whitelist) or REVOKE_BYPASS")
    reason: str = Field(..., max_length=500)


@router.post("/decisions/{decision_id}/client-flag", tags=["analyst"])
def set_client_flag(decision_id: int, payload: ClientFlagRequest):
    action = payload.action.upper()
    reason = payload.reason.strip()
    if action not in FLAG_ACTIONS:
        raise HTTPException(status_code=422, detail="Action must be BLACKLIST, REMOVE_BLACKLIST, BYPASS or REVOKE_BYPASS.")
    if len(reason) < 10:
        raise HTTPException(status_code=422, detail="Reason must be at least 10 characters.")
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")   # list changes sent at once are applied one after another
        row = conn.execute("SELECT client_id FROM decisions WHERE id = ?", (decision_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Application #{decision_id} not found")
        if row["client_id"] is None:
            raise HTTPException(status_code=422, detail="Application has no client identity.")
        state = _add_flag(conn, row["client_id"], action, reason, payload.analyst, decision_id)
        conn.commit()
        return {"client_id": row["client_id"], **state}


def _add_flag(conn: sqlite3.Connection, client_id: int, action: str, reason: str, analyst: str,
              decision_id: Optional[int] = None) -> Dict[str, Any]:
    """Append one flag event (the history is append-only); refuses changes that make no sense."""
    if analyst not in USERS:
        raise HTTPException(status_code=403, detail="Unknown user.")
    st = client_flag_state(conn, client_id)
    if action == "REMOVE_BLACKLIST":
        if not st["blacklisted"]:
            raise HTTPException(status_code=409, detail="Client is not on the blacklist.")
        if USERS.get(analyst) != APPROVER:
            raise HTTPException(status_code=403, detail="Only the approver can remove a client from the blacklist.")
    elif st["blacklisted"]:
        raise HTTPException(status_code=409, detail="Client is blacklisted; remove them from the blacklist first.")
    if action == "BYPASS" and st["bypass"]:
        raise HTTPException(status_code=409, detail="Bypass is already active.")
    if action == "REVOKE_BYPASS" and not st["bypass"]:
        raise HTTPException(status_code=409, detail="No active bypass to revoke.")
    conn.execute(
        "INSERT INTO client_flags (client_id, action, reason, analyst, decision_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (client_id, action, reason, analyst, decision_id, now_utc()),
    )
    audit(conn, analyst, "ANALYST", f"CLIENT_{action}", decision_id, client_id, reason=reason)
    return client_flag_state(conn, client_id)


# ---------- client lists (whitelist / blacklist), kept apart from applications ----------

class ClientListRequest(BaseModel):
    analyst: str = Field(default="analyst_1", min_length=1, max_length=64)
    action: str = Field(..., description="BYPASS (whitelist), REVOKE_BYPASS, BLACKLIST or REMOVE_BLACKLIST (approver only)")
    reason: str = Field(..., max_length=500)
    pesel: Optional[str] = Field(default=None, description="New entry: the person's PESEL")
    client_id: Optional[int] = Field(default=None, description="Existing client on a list (e.g. to revoke a bypass)")


@router.get("/client-lists", tags=["analyst"])
def client_lists():
    """Clients on the whitelist (active bypass) and the blacklist, with the full flag history."""
    with get_conn() as conn:
        ids = [r["client_id"] for r in conn.execute("SELECT DISTINCT client_id FROM client_flags").fetchall()]
        lists = {"whitelist": [], "blacklist": []}
        for cid in ids:
            c = conn.execute("SELECT id, pesel, id_number, first_name, last_name FROM clients WHERE id = ?", (cid,)).fetchone()
            if not c:
                continue
            st = client_flag_state(conn, cid)
            last = conn.execute("SELECT action, reason, analyst, created_at FROM client_flags WHERE client_id = ? ORDER BY id DESC LIMIT 1",
                                (cid,)).fetchone()
            apps = conn.execute("SELECT COUNT(*) AS n FROM decisions WHERE client_id = ?", (cid,)).fetchone()["n"]
            if c["id_number"].startswith("LIST-"):
                c = {**dict(c), "id_number": None}
            entry = {**dict(c), "since": last["created_at"], "reason": last["reason"], "by": last["analyst"], "applications": apps}
            if st["blacklisted"]:
                lists["blacklist"].append(entry)
            elif st["bypass"]:
                lists["whitelist"].append(entry)
        history = conn.execute(
            "SELECT f.*, c.first_name, c.last_name, c.pesel FROM client_flags f JOIN clients c ON c.id = f.client_id "
            "ORDER BY f.id DESC LIMIT 50").fetchall()
    for k in lists:
        lists[k].sort(key=lambda e: e["since"], reverse=True)
    return {**lists, "history": [dict(r) for r in history]}


@router.post("/client-lists", tags=["analyst"])
def add_to_client_list(payload: ClientListRequest):
    """Put a client on the whitelist (before they apply) or the blacklist, or revoke a bypass."""
    from backend.documents import list_only_id
    from backend.identity import validate_pesel
    action, reason = payload.action.upper(), payload.reason.strip()
    if action not in FLAG_ACTIONS:
        raise HTTPException(status_code=422, detail="Action must be BLACKLIST, REMOVE_BLACKLIST, BYPASS or REVOKE_BYPASS.")
    if len(reason) < 10:
        raise HTTPException(status_code=422, detail="Reason must be at least 10 characters.")
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")   # list changes sent at once are applied one after another
        if payload.client_id is not None:
            if not conn.execute("SELECT id FROM clients WHERE id = ?", (payload.client_id,)).fetchone():
                raise HTTPException(status_code=404, detail="Client not found.")
            client_id = payload.client_id
        else:
            pesel = (payload.pesel or "").strip()
            if not validate_pesel(pesel):
                raise HTTPException(status_code=422, detail="Invalid PESEL (format, birth date or checksum).")
            known = conn.execute("SELECT id FROM clients WHERE pesel = ?", (pesel,)).fetchone()
            client_id = known["id"] if known else conn.execute(
                "INSERT INTO clients (pesel, id_number, first_name, last_name, created_at) VALUES (?, ?, '', '', ?)",
                (pesel, list_only_id(pesel), now_utc())).lastrowid
        state = _add_flag(conn, client_id, action, reason, payload.analyst)
        conn.commit()
    return {"client_id": client_id, **state}


@router.get("/clients/{client_id}/flags", tags=["analyst"])
def client_flag_history(client_id: int):
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM client_flags WHERE client_id = ? ORDER BY id ASC", (client_id,)).fetchall()
        return {"client_id": client_id, **client_flag_state(conn, client_id), "events": [dict(r) for r in rows]}


# ---------- additional documents request ----------

class DocumentRequest(BaseModel):
    analyst: str = Field(default="analyst_1", min_length=1, max_length=64)
    doc_types: List[str] = Field(default_factory=list)
    message: str = Field(default="", max_length=1000)


@router.post("/decisions/{decision_id}/request-documents", tags=["analyst"])
def request_additional_documents(decision_id: int, payload: DocumentRequest):
    types = [t.upper() for t in payload.doc_types]
    bad = [t for t in types if t not in DOCUMENT_TYPES]
    if bad:
        raise HTTPException(status_code=422, detail=f"Unknown document types: {', '.join(bad)}")
    msg = payload.message.strip()
    if not types and len(msg) < 10:
        raise HTTPException(status_code=422, detail="Select document types or describe what is needed (min 10 chars).")
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Application #{decision_id} not found")
        if row["status"] != "IN_REVIEW" or row["assigned_to"] != payload.analyst:
            raise HTTPException(status_code=409, detail="Only the assigned analyst can request documents for an IN_REVIEW case.")
        ts = now_utc()
        # conditional update: of two requests sent at once only one finds the case still IN_REVIEW
        cur = conn.execute(
            "UPDATE decisions SET status = ?, docs_requested_at = ?, docs_requested_json = ? "
            "WHERE id = ? AND status = 'IN_REVIEW' AND assigned_to = ?",
            (WAITING_STATUS, ts, json.dumps({"doc_types": types, "message": msg, "analyst": payload.analyst,
                                         # what the client had sent before the request: later files / messages are new
                                         "after_document_id": _last_id(conn, "documents", decision_id),
                                         "after_message_id": _last_id(conn, "case_messages", decision_id)}), decision_id,
             payload.analyst),
        )
        if cur.rowcount != 1:
            conn.rollback()
            raise HTTPException(status_code=409, detail="Only the assigned analyst can request documents for an IN_REVIEW case.")
        labels = ", ".join(DOCUMENT_TYPES[t] for t in types)
        body = "Additional documents requested" + (f": {labels}." if labels else ".") + (f" {msg}" if msg else "")
        body += " Please upload them in the client portal and press 'Send documents for assessment'."
        add_message(conn, decision_id, payload.analyst, "ANALYST", body)
        audit(conn, payload.analyst, "ANALYST", "DOCUMENTS_REQUESTED", decision_id, row["client_id"],
              doc_types=types, message=msg)
        conn.commit()
    return {"decision_id": decision_id, "status": WAITING_STATUS, "docs_requested_at": ts}


# ---------- applicant chat ----------

class ClientMessageRequest(BaseModel):
    pesel: str
    id_number: str
    sender_role: str = Field(default="CLIENT", description="CLIENT or ADVISOR")
    body: str = Field(..., min_length=1, max_length=1000)


@router.get("/client/applications/{decision_id}/messages", tags=["client"])
def client_list_messages(decision_id: int, pesel: str = Query(...), id_number: str = Query(...)):
    with get_conn() as conn:
        load_owned_application(conn, decision_id, pesel, id_number)
        rows = conn.execute(
            "SELECT id, sender, sender_role, body, created_at FROM case_messages WHERE decision_id = ? ORDER BY id ASC",
            (decision_id,),
        ).fetchall()
    return {"count": len(rows), "items": [dict(r) for r in rows]}


@router.post("/client/applications/{decision_id}/messages", tags=["client"])
def client_post_message(decision_id: int, payload: ClientMessageRequest):
    role = payload.sender_role.upper()
    if role not in {"CLIENT", "ADVISOR"}:
        raise HTTPException(status_code=422, detail="sender_role must be CLIENT or ADVISOR.")
    with get_conn() as conn:
        load_owned_application(conn, decision_id, payload.pesel, payload.id_number)
        add_message(conn, decision_id, role.title(), role, payload.body.strip())
        audit(conn, role.lower(), role, "MESSAGE_SENT", decision_id)
        conn.commit()
    return {"ok": True}
