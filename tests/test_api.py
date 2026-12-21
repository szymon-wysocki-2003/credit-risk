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


CONSENTS = {c: True for c in ["GDPR", "AML", "KYC", "BIK", "BIG", "KRD", "CRIF", "TRUTHFULNESS"]}


def young_identity():
    ident = generate_identity()
    ident["pesel"] = generate_pesel(min_age=25, max_age=50)
    return ident


def new_app(emp="UOP", ident=None, scenario="PEP", **over):
    ident = ident or young_identity()
    body = {**ident, "email": "test@example.com", "phone": "500600700", "product_type": "CASH_LOAN",
            "amount": 10000, "term_months": 36, "income_source": emp, "declared_net": 6000,
            "tenure_months": 24, "consents": CONSENTS, "scenario": scenario}
    body.update(over)
    r = client.post("/client/applications", json=body)
    return r, ident


def upload_required(dec_id, ident):
    d = client.get(f"/decisions/{dec_id}/documents").json()
    for c in d["required"]:
        assert upload(dec_id, ident, c["doc_type"]).status_code == 200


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
    r = client.post("/predict", json={"features": FEATURES})
    assert r.status_code == 200 and r.json()["decision"] in {"APPROVE", "MANUAL_REVIEW", "REJECT"}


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

    upload_required(dec_id, ident)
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
    upload_required(dec_id, ident)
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
    assert client.post(f"/decisions/{dec_id}/resolve", json={"action": "REJECT", "note": "Fraud confirmed by analyst"}).status_code == 200
    r2, _ = new_app("UOP", ident)
    assert r2.json()["status"] == "AUTO_REJECTED"
    items = client.get("/decisions").json()["items"]
    assert next(i for i in items if i["id"] == dec_id)["client_flags"]["blacklisted"] is True


def test_bypass_overrides_auto_reject():
    r, ident = new_app(scenario="BIK_BELOW_MIN")
    first = r.json()
    assert first["status"] == "AUTO_REJECTED"
    assert client.post(f"/decisions/{first['decision_id']}/client-flag",
                       json={"action": "BYPASS", "reason": "Long-standing private banking client"}).json()["bypass"]
    r, _ = new_app(ident=ident, scenario="BIK_BELOW_MIN")
    nid = r.json()["decision_id"]
    assert r.json()["status"] == "AWAITING_DOCUMENTS"
    upload_required(nid, ident)
    assert client.post(f"/client/applications/{nid}/submit", json=ident).json()["status"] == "NEW"
    pol = client.get(f"/decisions/{nid}").json()["policy"]
    assert pol["bypass_applied"] is True and "TR_008" in pol["trigger_codes"] and pol["required_authority"] >= 3
    assert client.post(f"/decisions/{nid}/client-flag", json={"action": "REVOKE_BYPASS", "reason": "Relationship ended"}).json()["bypass"] is False


def test_stp_auto_approve_end_to_end():
    r, ident = new_app(scenario="CLEAN_PRIME", amount=8000)
    dec_id = r.json()["decision_id"]
    upload_required(dec_id, ident)
    s = client.post(f"/client/applications/{dec_id}/submit", json=ident).json()
    assert s["outcome"] == "APPROVE" and s["status"] == "DECIDED"
    d = client.get(f"/decisions/{dec_id}").json()
    assert d["decided_by"] == "ENGINE" and d["final_decision"] == "APPROVE"


def test_prescreen_hard_stop_and_cooling_off():
    r, ident = new_app(scenario="BIK_ARREARS")
    assert r.json()["status"] == "AUTO_REJECTED" and "BIK" in r.json()["client_message"]
    r2, _ = new_app(ident=ident, scenario="CLEAN_PRIME")
    assert r2.json()["status"] == "AUTO_REJECTED"           # CP_002 30-day cooling-off
    pol = client.get(f"/decisions/{r2.json()['decision_id']}").json()["policy"]
    assert pol["decisive_code"] == "CP_002"


def test_counter_offer_accept():
    r, ident = new_app(scenario="AFFORDABILITY_TIGHT", declared_net=5000, term_months=24)
    dec_id = r.json()["decision_id"]
    upload_required(dec_id, ident)
    s = client.post(f"/client/applications/{dec_id}/submit", json=ident).json()
    assert s["outcome"] == "COUNTER_OFFER", s
    q = {"pesel": ident["pesel"], "id_number": ident["id_number"]}
    view = client.get(f"/client/applications/{dec_id}", params=q).json()
    assert view["decision"]["offer"]["amount"] > 0
    a = client.post(f"/client/applications/{dec_id}/offer", json={**q, "action": "ACCEPT"}).json()
    assert a["status"] in ("DECIDED", "NEW")


def test_doa_and_document_gate():
    r, ident = new_app(scenario="HIGH_AMOUNT", amount=130000, term_months=120, declared_net=16000)
    dec_id = r.json()["decision_id"]
    upload_required(dec_id, ident)
    assert client.post(f"/client/applications/{dec_id}/submit", json=ident).json()["status"] == "NEW"
    client.post(f"/decisions/{dec_id}/claim", json={"analyst": "analyst_1"})
    # analyst (level 1, 50k) cannot approve 130k
    assert client.post(f"/decisions/{dec_id}/resolve", json={"analyst": "analyst_1", "action": "APPROVE"}).status_code == 403
    # manager (level 3) can, but only after documents are verified
    assert client.post(f"/decisions/{dec_id}/resolve", json={"analyst": "senior_1", "action": "APPROVE"}).status_code == 403
    assert client.post(f"/decisions/{dec_id}/resolve", json={"analyst": "manager_1", "action": "APPROVE"}).status_code == 409
    for doc in client.get(f"/decisions/{dec_id}/documents").json()["documents"]:
        client.post(f"/documents/{doc['id']}/review", json={"status": "VERIFIED"})
    ok = client.post(f"/decisions/{dec_id}/resolve", json={"analyst": "manager_1", "action": "APPROVE"})
    assert ok.status_code == 200 and ok.json()["final_decision"] == "APPROVE"


def test_audit_log_records_workflow_and_is_append_only():
    dec_id, ident = _submitted_case()
    client.post(f"/decisions/{dec_id}/claim", json={"analyst": "analyst_1"})
    client.post(f"/decisions/{dec_id}/request-documents", json={"analyst": "analyst_1", "doc_types": ["OTHER"]})
    actions = [e["action"] for e in client.get(f"/decisions/{dec_id}/audit").json()["items"]]
    assert actions[0] == "APPLICATION_CREATED"
    assert actions.count("DOCUMENT_UPLOADED") >= 2
    assert {"DOCUMENTS_SUBMITTED", "CASE_CLAIMED", "DOCUMENTS_REQUESTED"} <= set(actions)
    conn = sqlite3.connect(os.environ["CRDE_DB_PATH"])
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM audit_log")
    conn.close()


def test_sample_generator_covers_scenarios():
    r = client.post("/admin/sample-data", json={"count": 30, "seed": 42})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["generated"] >= 25
    statuses = set(body["by_status"])
    assert {"DECIDED", "AUTO_REJECTED", "NEW"} <= statuses, body["by_status"]
    by_scn = {i["scenario"]: i["status"] for i in body["items"]}
    assert by_scn.get("VPN") == "AUTO_REJECTED" and by_scn.get("BUREAU_ERROR_SMALL") == "AUTO_CLOSED"
    items = client.get("/decisions?limit=200").json()["items"]
    assert any(i["is_sample"] for i in items)
