import os
import random
import sqlite3
import tempfile
from pathlib import Path

import pytest

_TMP = Path(tempfile.mkdtemp(prefix="crde_test_"))
os.environ["CRDE_DB_PATH"] = str(_TMP / "test.db")
os.environ["CRDE_UPLOAD_DIR"] = str(_TMP / "uploads")

from fastapi.testclient import TestClient  # noqa: E402

from backend.identity import generate_id_number, generate_identity, generate_pesel, validate_id_number, validate_pesel  # noqa: E402
from backend.main import app  # noqa: E402

client = TestClient(app)
PDF = b"%PDF-1.4\n%test\n"
FEATURES = {"dateofbirth_337D": -9400, "days30_165L": 4}


def new_app(emp="UOP", ident=None):
    ident = ident or generate_identity()
    r = client.post("/client/applications", json={**ident, "employment_type": emp, "features": FEATURES})
    return r, ident


def upload(dec_id, ident, doc_type, data=PDF, name="doc.pdf"):
    return client.post(
        f"/client/applications/{dec_id}/documents",
        data={"pesel": ident["pesel"], "id_number": ident["id_number"], "doc_type": doc_type},
        files={"file": (name, data, "application/pdf")},
    )


def test_generators_valid():
    rng = random.Random(1)
    for _ in range(200):
        assert validate_pesel(generate_pesel(rng))
        assert validate_id_number(generate_id_number(rng))
    assert validate_id_number("ABA300000")  # known valid sample
    assert validate_pesel("44051401458")  # known valid sample
    assert not validate_pesel("44051401459")  # bad checksum


def test_predict_smoke():
    r = client.post("/predict", json={"features": FEATURES, "context": {"documents_complete": True}})
    assert r.status_code == 200
    assert r.json()["status"] in {"NEW", "AUTO_REJECTED"}
    r = client.post("/predict", json={"features": FEATURES, "context": {"documents_complete": False}})
    assert r.json()["status"] == "AUTO_REJECTED"


def test_full_client_flow_and_queue():
    r, ident = new_app("UOP")
    assert r.status_code == 200, r.text
    dec_id = r.json()["decision_id"]
    assert r.json()["status"] == "AWAITING_DOCUMENTS"

    # not visible to claim while awaiting documents
    assert client.get(f"/decisions/{dec_id}").json()["status"] == "AWAITING_DOCUMENTS"

    # submit too early
    s = client.post(f"/client/applications/{dec_id}/submit", json=ident)
    assert s.status_code == 422

    for t in ["EMPLOYMENT_CONTRACT", "PROOF_OF_INCOME", "BANK_STATEMENT"]:
        assert upload(dec_id, ident, t).status_code == 200
    s = client.post(f"/client/applications/{dec_id}/submit", json=ident)
    assert s.status_code == 200 and s.json()["status"] == "NEW"

    d = client.get(f"/decisions/{dec_id}").json()
    assert d["client"]["pesel"] == ident["pesel"]
    assert d["documents"]["all_required_provided"] is True


def test_duplicates_blocked():
    r, ident = new_app("JDG")
    assert r.status_code == 200
    r2, _ = new_app("JDG", ident)
    assert r2.status_code == 409  # open application exists
    other = generate_identity()
    mixed = {**other, "pesel": ident["pesel"]}
    r3, _ = new_app("JDG", mixed)
    assert r3.status_code == 409  # PESEL bound to another ID number


def test_invalid_identity_rejected():
    ident = generate_identity()
    ident["pesel"] = ident["pesel"][:10] + str((int(ident["pesel"][10]) + 1) % 10)
    r, _ = new_app("UOP", ident)
    assert r.status_code == 422


def test_upload_rules_and_immutability():
    r, ident = new_app("COMPANY")
    dec_id = r.json()["decision_id"]
    assert upload(dec_id, ident, "BANK_STATEMENT", b"MZ evil", "x.exe").status_code == 415
    assert upload(dec_id, ident, "NOPE").status_code == 422
    wrong = {**ident, "pesel": generate_pesel()}
    assert upload(dec_id, wrong, "BANK_STATEMENT").status_code == 404

    doc = upload(dec_id, ident, "BANK_STATEMENT").json()
    assert doc["review_status"] == "PENDING" and doc["uploaded_by"] == "client"

    # analyst review (append-only)
    bad = client.post(f"/documents/{doc['id']}/review", json={"status": "REJECTED", "reason": ""})
    assert bad.status_code == 422
    ok = client.post(f"/documents/{doc['id']}/review", json={"status": "REJECTED", "reason": "Unreadable scan"})
    assert ok.json()["review_status"] == "REJECTED"
    client.post(f"/documents/{doc['id']}/review", json={"status": "VERIFIED"})
    assert client.get(f"/documents/{doc['id']}/reviews").json()["count"] == 2

    # file download
    f = client.get(f"/documents/{doc['id']}/file")
    assert f.status_code == 200 and f.content == PDF

    # metadata immutable at DB level
    conn = sqlite3.connect(os.environ["CRDE_DB_PATH"])
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE documents SET doc_type='OTHER' WHERE id=?", (doc["id"],))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM documents WHERE id=?", (doc["id"],))
    conn.close()


def test_no_analyst_upload_route():
    paths = {r.path for r in app.routes if "POST" in getattr(r, "methods", set())}
    assert not any(p.startswith("/decisions") and p.endswith("/documents") for p in paths)


def _submitted_case(emp="UOP"):
    r, ident = new_app(emp)
    dec_id = r.json()["decision_id"]
    from backend.policy import required_documents
    for t in required_documents(emp):
        upload(dec_id, ident, t)
    assert client.post(f"/client/applications/{dec_id}/submit", json=ident).json()["status"] == "NEW"
    return dec_id, ident


def test_request_additional_documents_flow():
    dec_id, ident = _submitted_case()
    # must be claimed by the analyst first
    req = {"analyst": "analyst_1", "doc_types": ["TAX_RETURN"], "message": "Please add last year PIT."}
    assert client.post(f"/decisions/{dec_id}/request-documents", json=req).status_code == 409
    client.post(f"/decisions/{dec_id}/claim", json={"analyst": "analyst_1"})
    r = client.post(f"/decisions/{dec_id}/request-documents", json=req)
    assert r.status_code == 200 and r.json()["status"] == "WAITING_FOR_ADDITIONAL_DOCUMENTS"
    d = client.get(f"/decisions/{dec_id}").json()
    assert d["docs_requested_at"] and d["docs_requested"]["doc_types"] == ["TAX_RETURN"]

    q = {"pesel": ident["pesel"], "id_number": ident["id_number"]}
    msgs = client.get(f"/client/applications/{dec_id}/messages", params=q).json()["items"]
    assert any("Additional documents requested" in m["body"] for m in msgs)
    assert client.post(f"/client/applications/{dec_id}/messages", json={**q, "body": "Sending today."}).status_code == 200
    assert client.post(f"/client/applications/{dec_id}/messages", json={**q, "sender_role": "ADVISOR", "body": "Advisor note"}).status_code == 200

    assert upload(dec_id, ident, "TAX_RETURN").status_code == 200
    s = client.post(f"/client/applications/{dec_id}/submit", json=ident).json()
    assert s["status"] == "IN_REVIEW"
    d = client.get(f"/decisions/{dec_id}").json()
    assert d["assigned_to"] == "analyst_1" and d["docs_resubmitted_at"]
    roles = {m["sender_role"] for m in client.get(f"/decisions/{dec_id}/messages").json()["items"]}
    assert {"ANALYST", "CLIENT", "ADVISOR", "SYSTEM"} <= roles


def test_blacklist_is_permanent_and_blocks_new_applications():
    dec_id, ident = _submitted_case()
    assert client.post(f"/decisions/{dec_id}/client-flag", json={"action": "BLACKLIST", "reason": "short"}).status_code == 422
    r = client.post(f"/decisions/{dec_id}/client-flag", json={"action": "BLACKLIST", "reason": "Confirmed document fraud"})
    assert r.json()["blacklisted"] is True
    # cannot be undone or changed
    assert client.post(f"/decisions/{dec_id}/client-flag", json={"action": "BYPASS", "reason": "Trying to whitelist"}).status_code == 409
    # close the open case, then a new application is auto-rejected
    client.post(f"/decisions/{dec_id}/resolve", json={"action": "ACCEPT"})
    r2, _ = new_app("UOP", ident)
    assert r2.json()["status"] == "AUTO_REJECTED"
    items = client.get("/decisions").json()["items"]
    assert next(i for i in items if i["id"] == dec_id)["client_flags"]["blacklisted"] is True


def test_bypass_overrides_auto_reject(monkeypatch):
    import backend.main as m
    dec_id, ident = _submitted_case()
    assert client.post(f"/decisions/{dec_id}/client-flag", json={"action": "BYPASS", "reason": "Long-standing private banking client"}).json()["bypass"]
    client.post(f"/decisions/{dec_id}/resolve", json={"action": "ACCEPT"})

    real = m.run_policy
    def rejecting(pd_score, features, ctx):
        pol, payload = real(pd_score, features, {"documents_complete": False})
        return pol, payload
    monkeypatch.setattr(m, "run_policy", rejecting)
    r, _ = new_app("UOP", ident)
    nid = r.json()["decision_id"]
    from backend.policy import required_documents
    for t in required_documents("UOP"):
        upload(nid, ident, t)
    s = client.post(f"/client/applications/{nid}/submit", json=ident).json()
    assert s["status"] == "NEW"
    assert client.get(f"/decisions/{nid}").json()["policy"]["bypass_applied"] is True
    # revoke
    assert client.post(f"/decisions/{nid}/client-flag", json={"action": "REVOKE_BYPASS", "reason": "Relationship ended"}).json()["bypass"] is False


def test_audit_log_records_workflow_and_is_append_only():
    dec_id, ident = _submitted_case()
    client.post(f"/decisions/{dec_id}/claim", json={"analyst": "analyst_1"})
    client.post(f"/decisions/{dec_id}/request-documents", json={"analyst": "analyst_1", "doc_types": ["OTHER"]})
    actions = [e["action"] for e in client.get(f"/decisions/{dec_id}/audit").json()["items"]]
    assert actions[0] == "APPLICATION_CREATED"
    assert actions.count("DOCUMENT_UPLOADED") == 3
    assert {"DOCUMENTS_SUBMITTED", "CASE_CLAIMED", "DOCUMENTS_REQUESTED"} <= set(actions)
    conn = sqlite3.connect(os.environ["CRDE_DB_PATH"])
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM audit_log")
    conn.close()
