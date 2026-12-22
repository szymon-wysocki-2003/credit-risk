"""Oversight: internal case notes, quality control (QC) of automatic decisions and the portfolio dashboard.

QC sample: an automatic (engine) decision is in the sample when a deterministic hash of its id falls below the
sampling rate, so the sample is reproducible and the rate can be changed by the approver without bias.
Dashboard: every figure is returned with its definition and the number of applications it is based on.
"""
import json
from collections import Counter, defaultdict
from datetime import datetime
from typing import Dict, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from backend import policy_config as C
from backend.db import audit, get_conn, now_utc

router = APIRouter()


def init_oversight_schema(conn) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS case_notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            decision_id INTEGER NOT NULL,
            author TEXT NOT NULL,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS qc_reviews (
            decision_id INTEGER PRIMARY KEY,
            reviewer TEXT NOT NULL,
            result TEXT NOT NULL,
            finding TEXT,
            note TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS qc_claims (
            decision_id INTEGER PRIMARY KEY,
            reviewer TEXT NOT NULL,
            claimed_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_by TEXT,
            updated_at TEXT
        );
        """
    )


# ---------------------------------------------------------------------------------------------
# Internal notes (analysts only, never shown to the client)
class NoteRequest(BaseModel):
    author: str = Field(..., min_length=1, max_length=64)
    body: str = Field(..., min_length=3, max_length=2000)


@router.get("/decisions/{decision_id}/notes", tags=["analyst"])
def list_notes(decision_id: int):
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM case_notes WHERE decision_id = ? ORDER BY id", (decision_id,)).fetchall()
    return {"count": len(rows), "items": [dict(r) for r in rows]}


@router.post("/decisions/{decision_id}/notes", tags=["analyst"])
def add_note(decision_id: int, payload: NoteRequest):
    if payload.author not in C.USERS:
        raise HTTPException(status_code=403, detail="Only analysts can write internal notes.")
    with get_conn() as conn:
        if not conn.execute("SELECT 1 FROM decisions WHERE id = ?", (decision_id,)).fetchone():
            raise HTTPException(status_code=404, detail=f"Application #{decision_id} not found")
        cur = conn.execute("INSERT INTO case_notes (decision_id, author, body, created_at) VALUES (?, ?, ?, ?)",
                           (decision_id, payload.author, payload.body.strip(), now_utc()))
        audit(conn, payload.author, "ANALYST", "NOTE_ADDED", decision_id)
        row = conn.execute("SELECT * FROM case_notes WHERE id = ?", (cur.lastrowid,)).fetchone()
        conn.commit()
    return dict(row)


# ---------------------------------------------------------------------------------------------
# Quality control of automatic decisions
QC_RESULTS = {"AGREE": "System worked correctly", "DISAGREE": "System got it wrong"}
QC_FINDINGS = {
    "DATA": "Data or document issue",
    "POLICY": "Policy rule applied incorrectly",
    "AFFORDABILITY": "Affordability calculation issue",
    "FRAUD": "Fraud signal missed",
    "OTHER": "Other",
}


def qc_rate(conn) -> float:
    r = conn.execute("SELECT value FROM settings WHERE key = 'qc_sample_rate'").fetchone()
    return float(r["value"]) if r else C.QC_SAMPLE_RATE_DEFAULT


def in_qc_sample(decision_id: int, rate: float) -> bool:
    """Deterministic, uniform: Knuth multiplicative hash of the id mapped to [0, 1)."""
    return ((decision_id * 2654435761) % 2**32) / 2**32 < rate


def _automatic(conn, include_sample: bool):
    q = "SELECT * FROM decisions WHERE decided_by = 'ENGINE' AND final_decision IS NOT NULL AND status != 'AUTO_CLOSED'"
    if not include_sample:
        q += " AND is_sample = 0"
    return conn.execute(q + " ORDER BY id DESC").fetchall()


class QcRateRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)   # Infinity / NaN from a script never reach the engine
    user: str
    rate: float = Field(..., ge=0, le=1)


class QcReviewRequest(BaseModel):
    reviewer: str
    result: str
    finding: Optional[str] = None
    note: str = Field(default="", max_length=1000)


@router.get("/qc/data", tags=["quality control"])
def qc_list(include_sample: bool = Query(default=True)):
    with get_conn() as conn:
        rate = qc_rate(conn)
        auto = _automatic(conn, include_sample)
        reviews = {r["decision_id"]: dict(r) for r in conn.execute("SELECT * FROM qc_reviews").fetchall()}
        claims = {r["decision_id"]: dict(r) for r in conn.execute("SELECT * FROM qc_claims").fetchall()}
        setting = conn.execute("SELECT * FROM settings WHERE key = 'qc_sample_rate'").fetchone()
    items = []
    for r in auto:
        if not in_qc_sample(r["id"], rate):
            continue
        pol = json.loads(r["policy_json"]) if r["policy_json"] else {}
        items.append({
            "id": r["id"], "created_at": r["created_at"], "decided_at": r["decided_at"],
            "final_decision": r["final_decision"], "status": r["status"], "product_type": r["product_type"],
            "amount": r["amount"], "pd_percent": r["pd_percent"], "segment": pol.get("segment_label"),
            "pd_internal": (pol.get("scores") or {}).get("pd_internal"),
            "decisive_code": pol.get("decisive_code"), "is_sample": bool(r["is_sample"]),
            "review": reviews.get(r["id"]), "claim": None if r["id"] in reviews else claims.get(r["id"]),
        })
    reviewed = [i for i in items if i["review"]]
    agree = sum(1 for i in reviewed if i["review"]["result"] == "AGREE")
    return {
        "rate": rate, "rate_updated_by": setting["updated_by"] if setting else None,
        "rate_updated_at": setting["updated_at"] if setting else None,
        "automatic_decisions": len(auto), "sampled": len(items), "reviewed": len(reviewed),
        "agreement_rate": round(agree / len(reviewed), 4) if reviewed else None,
        "results": QC_RESULTS, "findings": QC_FINDINGS, "min_authority_rate": C.QC_RATE_MIN_AUTHORITY,
        "items": items,
    }


@router.post("/qc/rate", tags=["quality control"])
def qc_set_rate(payload: QcRateRequest):
    level = C.USERS.get(payload.user, 0)
    if level < C.QC_RATE_MIN_AUTHORITY:
        raise HTTPException(status_code=403, detail="Only the approver can change the QC sampling rate.")
    with get_conn() as conn:
        old = qc_rate(conn)
        conn.execute("""INSERT INTO settings (key, value, updated_by, updated_at) VALUES ('qc_sample_rate', ?, ?, ?)
                        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_by = excluded.updated_by,
                        updated_at = excluded.updated_at""", (str(payload.rate), payload.user, now_utc()))
        audit(conn, payload.user, "MANAGER", "QC_RATE_CHANGED", None, old=old, new=payload.rate)
        conn.commit()
    return {"rate": payload.rate}


class QcClaimRequest(BaseModel):
    reviewer: str


def _qc_case(conn, decision_id: int):
    row = conn.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
    if not row or row["decided_by"] != "ENGINE":
        raise HTTPException(status_code=404, detail="Only automatic (engine) decisions are quality-controlled.")
    if not in_qc_sample(decision_id, qc_rate(conn)):
        raise HTTPException(status_code=409, detail="Application is not in the current QC sample.")
    if conn.execute("SELECT 1 FROM qc_reviews WHERE decision_id = ?", (decision_id,)).fetchone():
        raise HTTPException(status_code=409, detail="Already reviewed.")
    return row


@router.post("/qc/{decision_id}/take", tags=["quality control"])
def qc_take(decision_id: int, payload: QcClaimRequest):
    """QC cases are never assigned automatically: a reviewer takes one from the QC inbox."""
    if payload.reviewer not in C.USERS:
        raise HTTPException(status_code=403, detail="Unknown user.")
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")   # requests sent at once: the second sees the first one's result
        _qc_case(conn, decision_id)
        held = conn.execute("SELECT reviewer FROM qc_claims WHERE decision_id = ?", (decision_id,)).fetchone()
        if held and held["reviewer"] != payload.reviewer:
            raise HTTPException(status_code=409, detail=f"Already taken by {held['reviewer']}.")
        if not held:
            conn.execute("INSERT INTO qc_claims VALUES (?, ?, ?)", (decision_id, payload.reviewer, now_utc()))
            audit(conn, payload.reviewer, "QC", "QC_TAKEN", decision_id)
            conn.commit()
    return {"decision_id": decision_id, "reviewer": payload.reviewer}


@router.post("/qc/{decision_id}/release", tags=["quality control"])
def qc_release(decision_id: int, payload: QcClaimRequest):
    with get_conn() as conn:
        held = conn.execute("SELECT reviewer FROM qc_claims WHERE decision_id = ?", (decision_id,)).fetchone()
        if not held or held["reviewer"] != payload.reviewer:
            raise HTTPException(status_code=409, detail="You do not hold this QC case.")
        conn.execute("DELETE FROM qc_claims WHERE decision_id = ?", (decision_id,))
        audit(conn, payload.reviewer, "QC", "QC_RELEASED", decision_id)
        conn.commit()
    return {"decision_id": decision_id, "released": True}


@router.post("/qc/{decision_id}", tags=["quality control"])
def qc_review(decision_id: int, payload: QcReviewRequest):
    """Assessment of the engine's work: did the system decide correctly? Always with a justification."""
    result = payload.result.upper()
    if result not in QC_RESULTS:
        raise HTTPException(status_code=422, detail="result must be AGREE (system correct) or DISAGREE (system wrong)")
    if payload.reviewer not in C.USERS:
        raise HTTPException(status_code=403, detail="Unknown user.")
    finding = (payload.finding or "").upper() or None
    if len(payload.note.strip()) < 10:
        raise HTTPException(status_code=422, detail="Give a justification of at least 10 characters.")
    if result == "DISAGREE" and finding not in QC_FINDINGS:
        raise HTTPException(status_code=422, detail="Say what the system got wrong (finding category).")
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")   # requests sent at once: the second sees the first one's result
        _qc_case(conn, decision_id)
        held = conn.execute("SELECT reviewer FROM qc_claims WHERE decision_id = ?", (decision_id,)).fetchone()
        if not held or held["reviewer"] != payload.reviewer:
            raise HTTPException(status_code=409, detail="Take the case from the QC inbox first.")
        conn.execute("INSERT INTO qc_reviews VALUES (?, ?, ?, ?, ?, ?)",
                     (decision_id, payload.reviewer, result, finding if result == "DISAGREE" else None,
                      payload.note.strip() or None, now_utc()))
        conn.execute("DELETE FROM qc_claims WHERE decision_id = ?", (decision_id,))
        audit(conn, payload.reviewer, "QC", "QC_REVIEWED", decision_id, result=result, finding=finding)
        conn.commit()
    return {"decision_id": decision_id, "result": result}


# ---------------------------------------------------------------------------------------------
# Dashboard
ROUTES = ["STP approval", "Counter-offer", "Analyst", "Automatic rejection", "Hold (data correction)", "In progress"]
PD_BANDS = [(0, 1, "< 1 %"), (1, 3, "1-3 %"), (3, 7, "3-7 %"), (7, 12.5, "7-12.5 %"), (12.5, 101, ">= 12.5 %")]


def route_of(r, pol) -> str:
    if r["status"] == "ON_HOLD":
        return "Hold (data correction)"
    if r["status"] in ("OFFER_PENDING", "WITHDRAWN") or pol.get("accepted_offer"):
        return "Counter-offer"
    if r["status"] == "AWAITING_DOCUMENTS":
        return "In progress"
    if r["decided_by"] == "ENGINE":
        return "STP approval" if r["final_decision"] == "APPROVE" else "Automatic rejection"
    return "Analyst"


def _hours(a: Optional[str], b: Optional[str]) -> Optional[float]:
    if not a or not b:
        return None
    f = "%Y-%m-%d %H:%M:%S"
    return (datetime.strptime(b, f) - datetime.strptime(a, f)).total_seconds() / 3600


@router.get("/dashboard/data", tags=["dashboard"])
def dashboard(include_sample: bool = Query(default=True)):
    with get_conn() as conn:
        q = "SELECT * FROM decisions" + ("" if include_sample else " WHERE is_sample = 0")
        rows = conn.execute(q).fetchall()
        qc = qc_list(include_sample)
        notes = conn.execute("SELECT COUNT(*) n FROM case_notes").fetchone()["n"]
    n = len(rows)
    routes, products, days = Counter(), Counter(), Counter()
    seg = defaultdict(lambda: {"n": 0, "approved": 0, "decided": 0})
    pd_band = defaultdict(Counter)
    reject_codes, triggers, reasons = Counter(), Counter(), Counter()
    code_names: Dict[str, str] = {}
    analyst = {"decided": 0, "approved": 0, "rejected": 0, "overrides": 0, "four_eyes": 0, "hours": []}
    decided = approved = 0
    for r in rows:
        pol = json.loads(r["policy_json"]) if r["policy_json"] else {}
        rt = route_of(r, pol)
        routes[rt] += 1
        products[r["product_type"] or "n/a"] += 1
        days[(r["created_at"] or "")[:10]] += 1
        for rule in pol.get("rules", []):
            code_names.setdefault(rule["code"], rule["name"])
        for t in pol.get("trigger_codes", []):
            triggers[t] += 1
        fin = r["final_decision"]
        if fin in ("APPROVE", "REJECT") and r["status"] in ("DECIDED", "AUTO_REJECTED", "AUTO_CLOSED"):
            decided += 1
            approved += fin == "APPROVE"
        if pol.get("segment_label"):
            s = seg[pol["segment_label"]]
            s["n"] += 1
            if fin in ("APPROVE", "REJECT"):
                s["decided"] += 1
                s["approved"] += fin == "APPROVE"
        pd = r["pd_percent"] or 0
        band = next(lbl for lo, hi, lbl in PD_BANDS if lo <= pd < hi)
        pd_band[band][rt] += 1
        if rt == "Automatic rejection" and pol.get("decisive_code"):
            reject_codes[pol["decisive_code"]] += 1
        if fin == "REJECT":
            reasons[r["client_reason"] or pol.get("reason_code") or "RJ_GEN"] += 1
        if rt == "Analyst" and r["status"] == "DECIDED":
            analyst["decided"] += 1
            analyst["approved"] += fin == "APPROVE"
            analyst["rejected"] += fin == "REJECT"
            analyst["overrides"] += r["decision"] in ("APPROVE", "REJECT") and fin != r["decision"]
            analyst["four_eyes"] += bool(r["recommended_by"])
            h = _hours(r["created_at"], r["decided_at"])
            if h is not None:
                analyst["hours"].append(h)
    hrs = sorted(analyst.pop("hours"))
    analyst["median_hours"] = round(hrs[len(hrs) // 2], 2) if hrs else None
    pct = lambda a, b: round(100 * a / b, 1) if b else None
    open_queue = sum(1 for r in rows if r["status"] in ("NEW", "IN_REVIEW", "ESCALATED", "AWAITING_SECOND_APPROVAL",
                                                         "WAITING_FOR_ADDITIONAL_DOCUMENTS"))
    return {
        "generated_at": now_utc(), "policy_version": C.POLICY_VERSION, "include_sample": include_sample,
        "n": n,
        "kpi": [
            {"label": "Applications", "value": n, "definition": "All applications in the database"
             + ("" if include_sample else " (sample data excluded)") + "."},
            {"label": "Approval rate", "value": pct(approved, decided), "unit": "%", "n": decided,
             "definition": "Approved / all final decisions (engine + analyst). Open cases and offers not yet answered are excluded."},
            {"label": "Straight-through", "value": pct(routes["STP approval"] + routes["Automatic rejection"], n), "unit": "%", "n": n,
             "definition": "Decided by the engine without an analyst (STP approval + automatic rejection) / all applications."},
            {"label": "Sent to analyst", "value": pct(routes["Analyst"], n), "unit": "%", "n": n,
             "definition": "Routed to manual review / all applications."},
            {"label": "Open analyst queue", "value": open_queue,
             "definition": "Cases waiting for or in analyst review, incl. escalated and awaiting second approval."},
            {"label": "QC agreement", "value": None if qc["agreement_rate"] is None else round(100 * qc["agreement_rate"], 1),
             "unit": "%", "n": qc["reviewed"],
             "definition": f"QC reviewers agreeing with the engine / reviewed sampled cases. Sampling rate {qc['rate']:.0%}."},
        ],
        "routes": [{"label": k, "value": routes[k]} for k in ROUTES],
        "products": [{"label": C.PRODUCTS.get(k, (k,))[0], "value": v} for k, v in products.most_common()],
        "segments": [{"label": k, "n": v["n"], "decided": v["decided"], "approval_rate": pct(v["approved"], v["decided"])}
                     for k, v in sorted(seg.items(), key=lambda kv: -kv[1]["n"])],
        "pd_bands": [{"band": lbl, **{rt: pd_band[lbl][rt] for rt in ROUTES}} for _, _, lbl in PD_BANDS],
        "reject_codes": [{"code": k, "label": code_names.get(k, k), "value": v} for k, v in reject_codes.most_common(8)],
        "triggers": [{"code": k, "label": C.TRIGGERS.get(k, k), "value": v} for k, v in triggers.most_common(8)],
        "client_reasons": [{"code": k, "label": C.REASON_MESSAGES.get(k, k).split(".")[0], "value": v}
                           for k, v in reasons.most_common()],
        "daily": [{"day": k, "value": days[k]} for k in sorted(days)[-14:]],
        "analyst": {**analyst, "approval_rate": pct(analyst["approved"], analyst["decided"]),
                    "override_rate": pct(analyst["overrides"], analyst["decided"]), "notes": notes},
        "qc": {k: qc[k] for k in ("rate", "automatic_decisions", "sampled", "reviewed", "agreement_rate")},
        "definitions": {
            "routes": "Route = where the application ended: STP approval and automatic rejection are engine decisions "
                      "(decided_by = ENGINE); counter-offer = engine offered a lower amount / longer term; analyst = manual review; "
                      "hold = waiting for data correction; in progress = waiting for documents.",
            "pd_bands": "Model PD (probability of default, ML model) at application time, split by route.",
            "reject_codes": "Decisive policy rule of automatic rejections (first failing rule).",
            "client_reasons": "Basic reason the client receives (no rule details, art. 70a Banking Law).",
            "four_eyes": "Every approval: the risk analyst recommends, the risk approver approves, rejects or returns the case.",
        },
    }
