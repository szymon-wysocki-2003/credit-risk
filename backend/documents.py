"""Clients (PESEL + ID dedup) and client-submitted documents.

Rules:
- Only the client uploads documents (client endpoints). Analysts can view and review, never upload.
- Document metadata is immutable once stored (enforced by SQLite triggers).
- Analyst reviews are append-only (latest review = current status).
"""
import hashlib
import sqlite3
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend import policy_config as C
from backend.db import UPLOAD_DIR, audit, get_conn, now_utc
from backend.identity import generate_identity, normalize_id_number, validate_id_number, validate_pesel
from backend.policy import DOCUMENT_TYPES, EMPLOYMENT_TYPES, REQUIRED_DOCUMENTS, required_documents

router = APIRouter()

MAX_FILE_BYTES = 10 * 1024 * 1024
ALLOWED_MAGIC = {
    b"%PDF": ("application/pdf", ".pdf"),
    b"\x89PNG": ("image/png", ".png"),
    b"\xff\xd8\xff": ("image/jpeg", ".jpg"),
}
UPLOAD_OPEN_STATUSES = {"AWAITING_DOCUMENTS", "NEW", "IN_REVIEW", "WAITING_FOR_ADDITIONAL_DOCUMENTS"}
OPEN_APPLICATION_STATUSES = {"AWAITING_DOCUMENTS", "NEW", "IN_REVIEW", "ESCALATED", "WAITING_FOR_ADDITIONAL_DOCUMENTS",
                             "OFFER_PENDING", "ON_HOLD"}
REVIEW_STATUSES = {"VERIFIED", "REJECTED"}


def init_documents_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS clients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pesel TEXT NOT NULL UNIQUE,
            id_number TEXT NOT NULL UNIQUE,
            first_name TEXT NOT NULL,
            last_name TEXT NOT NULL,
            created_at TEXT NOT NULL,
            is_sample INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            decision_id INTEGER NOT NULL,
            client_id INTEGER NOT NULL,
            doc_type TEXT NOT NULL,
            original_filename TEXT NOT NULL,
            stored_name TEXT NOT NULL,
            content_type TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            sha256 TEXT NOT NULL,
            uploaded_by TEXT NOT NULL DEFAULT 'client',
            uploaded_at TEXT NOT NULL
        );
        CREATE TRIGGER IF NOT EXISTS documents_no_update BEFORE UPDATE ON documents
        BEGIN SELECT RAISE(ABORT, 'documents are immutable'); END;
        CREATE TRIGGER IF NOT EXISTS documents_no_delete BEFORE DELETE ON documents
        BEGIN SELECT RAISE(ABORT, 'documents are immutable'); END;
        CREATE TABLE IF NOT EXISTS document_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            document_id INTEGER NOT NULL REFERENCES documents(id),
            status TEXT NOT NULL,
            reason TEXT,
            analyst TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    if "is_sample" not in {r["name"] for r in conn.execute("PRAGMA table_info(clients)").fetchall()}:
        conn.execute("ALTER TABLE clients ADD COLUMN is_sample INTEGER NOT NULL DEFAULT 0")


# ---------- clients ----------

def list_only_id(pesel: str) -> str:
    """Placeholder ID card number of a person known only by PESEL (put on a client list before applying)."""
    return f"LIST-{pesel}"


def upsert_client(conn: sqlite3.Connection, pesel: str, id_number: str, first_name: str, last_name: str) -> int:
    """Returns client id. PESEL + ID number must identify exactly one client (no duplicates)."""
    id_number = normalize_id_number(id_number)
    if not validate_pesel(pesel):
        raise HTTPException(status_code=422, detail="Invalid PESEL (format, birth date or checksum).")
    if not validate_id_number(id_number):
        raise HTTPException(status_code=422, detail="Invalid ID card number (format ABC123456 or checksum).")

    by_pesel = conn.execute("SELECT * FROM clients WHERE pesel = ?", (pesel,)).fetchone()
    by_id = conn.execute("SELECT * FROM clients WHERE id_number = ?", (id_number,)).fetchone()
    if by_pesel and by_id is None and by_pesel["id_number"] == list_only_id(pesel):
        # first application of a person put on a client list by PESEL alone: complete the record
        conn.execute("UPDATE clients SET id_number = ?, first_name = ?, last_name = ? WHERE id = ?",
                     (id_number, first_name.strip(), last_name.strip(), by_pesel["id"]))
        return int(by_pesel["id"])
    if by_pesel or by_id:
        if not (by_pesel and by_id and by_pesel["id"] == by_id["id"]):
            raise HTTPException(
                status_code=409,
                detail="Identity conflict: PESEL and ID number do not match an existing client record.",
            )
        return int(by_pesel["id"])

    cur = conn.execute(
        "INSERT INTO clients (pesel, id_number, first_name, last_name, created_at) VALUES (?, ?, ?, ?, ?)",
        (pesel, id_number, first_name.strip(), last_name.strip(), now_utc()),
    )
    return int(cur.lastrowid)


def ensure_no_open_application(conn: sqlite3.Connection, client_id: int) -> None:
    marks = ",".join("?" * len(OPEN_APPLICATION_STATUSES))
    row = conn.execute(
        f"SELECT id, status FROM decisions WHERE client_id = ? AND status IN ({marks}) LIMIT 1",
        (client_id, *OPEN_APPLICATION_STATUSES),
    ).fetchone()
    if row:
        raise HTTPException(
            status_code=409,
            detail=f"Client already has an open application #{row['id']} ({row['status']}).",
        )


def get_client(conn: sqlite3.Connection, client_id: Optional[int]) -> Optional[Dict[str, Any]]:
    if client_id is None:
        return None
    row = conn.execute("SELECT * FROM clients WHERE id = ?", (client_id,)).fetchone()
    return dict(row) if row else None


def load_owned_application(conn: sqlite3.Connection, decision_id: int, pesel: str, id_number: str) -> sqlite3.Row:
    row = conn.execute(
        """
        SELECT d.* FROM decisions d JOIN clients c ON c.id = d.client_id
        WHERE d.id = ? AND c.pesel = ? AND c.id_number = ?
        """,
        (decision_id, pesel, normalize_id_number(id_number)),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Application not found for this client.")
    return row


# ---------- documents ----------

def list_documents(conn: sqlite3.Connection, decision_id: int) -> List[Dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT d.*,
               r.status AS review_status, r.reason AS review_reason,
               r.analyst AS reviewed_by, r.created_at AS reviewed_at
        FROM documents d
        LEFT JOIN document_reviews r ON r.id = (
            SELECT MAX(id) FROM document_reviews WHERE document_id = d.id
        )
        WHERE d.decision_id = ?
        ORDER BY d.id ASC
        """,
        (decision_id,),
    ).fetchall()
    items = []
    for r in rows:
        item = dict(r)
        item.pop("stored_name", None)
        item["review_status"] = item["review_status"] or "PENDING"
        item["doc_type_label"] = DOCUMENT_TYPES.get(item["doc_type"], item["doc_type"])
        items.append(item)
    return items


def document_checklist(employment_type: Optional[str], docs: List[Dict[str, Any]],
                       required: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """For each required type: latest document of that type and its review status."""
    out = []
    for t in (required if required is not None else required_documents(employment_type or "")):
        of_type = [d for d in docs if d["doc_type"] == t]
        latest = of_type[-1] if of_type else None
        out.append(
            {
                "doc_type": t,
                "label": DOCUMENT_TYPES[t],
                "provided": latest is not None,
                "latest_document_id": latest["id"] if latest else None,
                "review_status": latest["review_status"] if latest else "MISSING",
            }
        )
    return out


def requested_checklist(row: sqlite3.Row, docs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Documents of an analyst's request and whether each was uploaded after the request."""
    import json as _json
    req = _json.loads(row["docs_requested_json"]) if row["docs_requested_json"] else {}
    after = req.get("after_document_id", 0)
    return [{"doc_type": t, "label": DOCUMENT_TYPES.get(t, t),
             "provided": any(d["doc_type"] == t and d["id"] > after for d in docs)}
            for t in req.get("doc_types", [])]


def documents_summary(conn: sqlite3.Connection, decision_id: int, employment_type: Optional[str]) -> Dict[str, Any]:
    import json as _json
    docs = list_documents(conn, decision_id)
    row = conn.execute("SELECT required_docs_json FROM decisions WHERE id = ?", (decision_id,)).fetchone()
    required = _json.loads(row["required_docs_json"]) if row and row["required_docs_json"] else None
    checklist = document_checklist(employment_type, docs, required)
    return {
        "employment_type": employment_type,
        "required": checklist,
        "all_required_provided": all(c["provided"] for c in checklist),     # nothing required (PSD2) -> True
        "all_required_verified": all(c["review_status"] == "VERIFIED" for c in checklist),
        "documents": docs,
    }


SAMPLE_MARKER = b"SAMPLE DATA - generated by the internal generator"
SAMPLE_ONLY_UPLOADS = True   # public demo: no real files accepted


def store_document(conn: sqlite3.Connection, decision_id: int, client_id: int, doc_type: str, filename: str,
                   data: bytes, content_type: str, ext: str) -> int:
    """Persist a client document (file on disk + immutable metadata + audit). Caller commits."""
    sha = hashlib.sha256(data).hexdigest()
    stored_name = f"{decision_id}/{uuid.uuid4().hex}{ext}"
    target = UPLOAD_DIR / stored_name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    cur = conn.execute(
        """
        INSERT INTO documents (decision_id, client_id, doc_type, original_filename, stored_name,
                               content_type, size_bytes, sha256, uploaded_by, uploaded_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'client', ?)
        """,
        (decision_id, client_id, doc_type, filename[:200], stored_name, content_type, len(data), sha, now_utc()),
    )
    audit(conn, "client", "CLIENT", "DOCUMENT_UPLOADED", decision_id, client_id,
          document_id=cur.lastrowid, doc_type=doc_type, sha256=sha, size_bytes=len(data))
    return int(cur.lastrowid)


def _detect_type(head: bytes):
    for magic, info in ALLOWED_MAGIC.items():
        if head.startswith(magic):
            return info
    return None


@router.get("/identity/generate", tags=["sandbox"])
def identity_generate(with_debts: bool = False):
    """Sandbox-only generator of checksum-valid synthetic PESEL + ID card number.
    with_debts=true: a client who has something to consolidate (demo of the consolidation loan)."""
    ident = generate_identity()
    if with_debts:
        from backend import liabilities as _L
        from backend.identity import generate_pesel
        for _ in range(500):
            if any(_L._consolidable(x) for x in _L.open_debts(_L.generate(ident["pesel"]))):
                break
            ident["pesel"] = generate_pesel(min_age=25, max_age=60)
    return ident


@router.get("/document-types", tags=["documents"])
def document_types():
    return {"types": DOCUMENT_TYPES, "employment_types": EMPLOYMENT_TYPES, "required": REQUIRED_DOCUMENTS}


@router.post("/client/applications/{decision_id}/documents", tags=["client"])
async def client_upload_document(
    decision_id: int,
    pesel: str = Form(...),
    id_number: str = Form(...),
    doc_type: str = Form(...),
    file: UploadFile = File(...),
):
    doc_type = doc_type.upper()
    if doc_type not in DOCUMENT_TYPES:
        raise HTTPException(status_code=422, detail=f"Unknown document type: {doc_type}")

    data = await file.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds 10 MB limit.")
    if not data:
        raise HTTPException(status_code=422, detail="Empty file.")
    detected = _detect_type(data[:8])
    if not detected:
        raise HTTPException(status_code=415, detail="Only PDF, PNG and JPG files are accepted.")
    content_type, ext = detected
    if SAMPLE_ONLY_UPLOADS and (ext != ".pdf" or SAMPLE_MARKER not in data):
        raise HTTPException(status_code=415, detail="Demo environment: only sample documents from the internal generator can be uploaded.")

    with get_conn() as conn:
        app_row = load_owned_application(conn, decision_id, pesel, id_number)
        if app_row["status"] not in UPLOAD_OPEN_STATUSES:
            raise HTTPException(status_code=409, detail=f"Uploads closed: application is {app_row['status']}.")

        doc_id = store_document(conn, decision_id, app_row["client_id"], doc_type, file.filename or "document",
                                data, content_type, ext)
        conn.commit()
        docs = list_documents(conn, decision_id)
    return next(d for d in docs if d["id"] == doc_id)


@router.get("/client/applications/{decision_id}", tags=["client"])
def client_application_status(decision_id: int, pesel: str = Query(...), id_number: str = Query(...)):
    with get_conn() as conn:
        row = load_owned_application(conn, decision_id, pesel, id_number)
        summary = documents_summary(conn, decision_id, row["employment_type"])
    # Client sees workflow status and documents only, not model internals.
    import json as _json
    req = _json.loads(row["docs_requested_json"]) if row["docs_requested_json"] else None
    pol = _json.loads(row["policy_json"]) if row["policy_json"] else {}
    aff = pol.get("affordability") or {}
    decision_view = {
        "outcome": pol.get("outcome"),
            "client_message": (C.REASON_MESSAGES[row["client_reason"]] + " " + C.HUMAN_DECISION_NOTE) if row["client_reason"] else pol.get("client_message"),
        "offer": aff.get("offer"), "requested_amount": aff.get("requested_amount"),
        "requested_term": aff.get("requested_term"), "exception_route": bool(aff.get("exception_route")),
        "final_decision": row["final_decision"],
    } if pol.get("mode") == "FULL" or pol.get("outcome") in ("REJECT", "AUTO_CLOSE", "HOLD") else None
    # consolidation: which debts the loan repays (type, balance, instalment only - nothing from the history)
    repays = None
    if row["product_type"] == "CONSOLIDATION" and row["application_json"]:
        from backend import liabilities as _L
        _loans = _json.loads(row["application_json"]).get("bureau", {}).get("loans", [])
        repays = [{"label": _L.TYPES.get(l.get("type"), ("Loan",))[0], "balance": l.get("balance"),
                   "instalment": l.get("instalment")} for l in _loans if l.get("consolidate")]
    acc = _json.loads(row["application_json"]).get("account", {}) if row["application_json"] else {}
    psd2 = {"status": acc.get("status"), "error": acc.get("error"), "months": len(acc.get("months") or [])} if acc else None
    return {"decision_id": decision_id, "status": row["status"], "created_at": row["created_at"], "repays": repays, "psd2": psd2,
            "product_type": row["product_type"], "amount": row["amount"], "term_months": row["term_months"],
            "decision": decision_view, "is_sample": bool(row["is_sample"]),
            "docs_requested_at": row["docs_requested_at"],
            "docs_requested_types": (req or {}).get("doc_types", []),
            "requested": requested_checklist(row, summary["documents"]) if row["status"] == "WAITING_FOR_ADDITIONAL_DOCUMENTS" else [],
            **summary}


@router.get("/decisions/{decision_id}/documents", tags=["analyst"])
def analyst_list_documents(decision_id: int):
    with get_conn() as conn:
        row = conn.execute("SELECT id, employment_type FROM decisions WHERE id = ?", (decision_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Application #{decision_id} not found")
        return documents_summary(conn, decision_id, row["employment_type"])


@router.get("/documents/{document_id}/file", tags=["analyst"])
def download_document(document_id: int):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Document not found")
    path = UPLOAD_DIR / row["stored_name"]
    if not path.exists():
        raise HTTPException(status_code=410, detail="Stored file is missing.")
    return FileResponse(path, media_type=row["content_type"], filename=row["original_filename"],
                        content_disposition_type="inline")


class DocumentReviewRequest(BaseModel):
    analyst: str = Field(default="analyst_1", min_length=1, max_length=64)
    status: str = Field(..., description="VERIFIED or REJECTED")
    reason: str = Field(default="", max_length=500)


@router.post("/documents/{document_id}/review", tags=["analyst"])
def review_document(document_id: int, payload: DocumentReviewRequest):
    status = payload.status.upper()
    if status not in REVIEW_STATUSES:
        raise HTTPException(status_code=422, detail="Status must be VERIFIED or REJECTED.")
    reason = payload.reason.strip()
    if status == "REJECTED" and len(reason) < 5:
        raise HTTPException(status_code=422, detail="Rejection reason must be at least 5 characters.")
    if payload.analyst not in C.USERS:
        raise HTTPException(status_code=403, detail="Unknown user.")
    with get_conn() as conn:
        doc = conn.execute("SELECT decision_id FROM documents WHERE id = ?", (document_id,)).fetchone()
        if not doc:
            raise HTTPException(status_code=404, detail="Document not found")
        conn.execute(
            "INSERT INTO document_reviews (document_id, status, reason, analyst, created_at) VALUES (?, ?, ?, ?, ?)",
            (document_id, status, reason or None, payload.analyst, now_utc()),
        )
        audit(conn, payload.analyst, "ANALYST", "DOCUMENT_REVIEWED", doc["decision_id"],
              document_id=document_id, status=status, reason=reason or None)
        conn.commit()
        docs = list_documents(conn, doc["decision_id"])
    return next(d for d in docs if d["id"] == document_id)


@router.get("/documents/{document_id}/reviews", tags=["analyst"])
def document_review_history(document_id: int):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM document_reviews WHERE document_id = ? ORDER BY id ASC", (document_id,)
        ).fetchall()
    return {"count": len(rows), "items": [dict(r) for r in rows]}
