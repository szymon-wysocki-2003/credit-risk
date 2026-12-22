"""Protection of the public demo: headers, body size, rate limits, the application cap and links in free text."""
from test_api import CONSENTS, anon, client, new_app  # noqa: F401  (test_api sets up the test database first)

from backend import protection as G


def test_security_headers_on_pages_and_api():
    for path in ("/", "/panel", "/health"):
        h = anon.get(path).headers
        assert h["X-Frame-Options"] == "DENY" and h["X-Content-Type-Options"] == "nosniff"
        assert "frame-ancestors 'none'" in h["Content-Security-Policy"] and h["Referrer-Policy"] == "same-origin"
    assert "cdn.jsdelivr.net" in anon.get("/docs").headers["Content-Security-Policy"]   # Swagger UI still loads
    assert "access-control-allow-origin" not in anon.get("/health", headers={"Origin": "https://evil.example"}).headers


def test_oversized_request_is_refused():
    r = anon.post("/client/applications", content=b"{" + b" " * (G.MAX_BODY_BYTES + 10) + b"}",
                  headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_links_are_refused_in_free_text():
    r, ident = new_app(scenario=None)
    q = {"pesel": ident["pesel"], "id_number": ident["id_number"]}
    dec_id = r.json()["decision_id"]
    for text in ("see https://spam.example", "visit www.spam.example", "go to cheap-loans.com now"):
        assert client.post(f"/client/applications/{dec_id}/messages", json={**q, "body": text}).status_code == 422
    assert client.post(f"/client/applications/{dec_id}/messages", json={**q, "body": "Payslip for May sent, thank you."}).status_code == 200


def test_write_rate_limit_per_address(monkeypatch):
    monkeypatch.setattr(G, "RATE_LIMIT_ON", True)
    monkeypatch.setattr(G, "WRITE_LIMIT", (3, 60))
    G.reset_rate_limits()
    try:
        ip = {"X-Forwarded-For": "203.0.113.7"}
        codes = [anon.post("/client/liabilities", json={}, headers=ip).status_code for _ in range(4)]
        assert codes[:3] != [429] * 3 and codes[3] == 429
        other = anon.post("/client/liabilities", json={}, headers={"X-Forwarded-For": "203.0.113.8"})
        assert other.status_code != 429                                  # another address is not affected
        assert anon.get("/health", headers=ip).status_code == 200         # reading is never limited
    finally:
        G.reset_rate_limits()


def test_new_application_limit(monkeypatch):
    monkeypatch.setattr(G, "RATE_LIMIT_ON", True)
    monkeypatch.setattr(G, "STRICT_LIMITS", {"/client/applications": (2, 3600)})
    G.reset_rate_limits()
    try:
        codes = [new_app(scenario=None)[0].status_code for _ in range(3)]
        assert codes == [200, 200, 429]
    finally:
        G.reset_rate_limits()


def test_application_cap(monkeypatch):
    monkeypatch.setattr(G, "MAX_APPLICATIONS", 1)
    r, _ = new_app(scenario=None)
    assert r.status_code == 503 and "full" in r.json()["detail"]
    assert client.post("/admin/sample-data", json={"count": 1}).status_code == 503
