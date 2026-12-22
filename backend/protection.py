"""Protection for the public demo: anyone can open it without a login, so every write is limited.

- security headers on every response (no framing, no MIME sniffing, a content security policy);
- a request body limit (uploads are small generated sample PDFs);
- per-IP rate limits on writes, stricter for new applications and sample data;
- a cap on the number of applications, so the database cannot be flooded;
- no links in free text (chat, notes, reasons), so the demo cannot be used to spread them.

Limits come from environment variables (CRDE_RATE_LIMIT=off switches the rate limits off, e.g. for tests).
"""
import json
import os
import re
import time
from collections import defaultdict, deque
from typing import Deque, Dict, Tuple

from fastapi.responses import JSONResponse

from backend.db import get_conn

RATE_LIMIT_ON = os.environ.get("CRDE_RATE_LIMIT", "on").lower() not in ("off", "0", "false")
MAX_BODY_BYTES = int(os.environ.get("CRDE_MAX_BODY_BYTES", 1024 * 1024))
MAX_APPLICATIONS = int(os.environ.get("CRDE_MAX_APPLICATIONS", 3000))

# (requests, seconds) per client IP
WRITE_LIMIT = (60, 60)                       # any POST / PUT / PATCH / DELETE
STRICT_LIMITS = {
    "/client/applications": (20, 3600),      # new applications
    "/admin/sample-data": (3, 3600),         # bulk sample generation
}

LINK = re.compile(r"(https?://|www\.|\b[a-z0-9-]+\.(com|net|org|io|ru|xyz|info|biz|top|pl|de|uk)\b)", re.IGNORECASE)
TEXT_FIELDS = {"body", "note", "reason", "message", "client_reason"}

_hits: Dict[Tuple[str, str], Deque[float]] = defaultdict(deque)

CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
# Swagger UI loads its scripts and styles from a CDN
CSP_DOCS = ("default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; img-src 'self' data: https://fastapi.tiangolo.com; "
            "connect-src 'self'; frame-ancestors 'none'")


def _client_ip(request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _over_limit(key: Tuple[str, str], limit: Tuple[int, int]) -> bool:
    count, window = limit
    now = time.monotonic()
    q = _hits[key]
    while q and q[0] <= now - window:
        q.popleft()
    if len(q) >= count:
        return True
    q.append(now)
    return False


def _has_link(value) -> bool:
    if isinstance(value, dict):
        return any((k in TEXT_FIELDS and isinstance(v, str) and LINK.search(v)) or (isinstance(v, (dict, list)) and _has_link(v))
                   for k, v in value.items())
    if isinstance(value, list):
        return any(_has_link(v) for v in value)
    return False


def _deny(status: int, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status)


def reset_rate_limits() -> None:
    _hits.clear()


async def protect(request, call_next):
    method, path = request.method, request.url.path
    if method in ("POST", "PUT", "PATCH", "DELETE"):
        size = request.headers.get("content-length")
        if size and size.isdigit() and int(size) > MAX_BODY_BYTES:
            return _deny(413, "Request too large for the demo.")

        if RATE_LIMIT_ON:
            ip = _client_ip(request)
            if _over_limit((ip, "*"), WRITE_LIMIT):
                return _deny(429, "Too many requests. Please wait a minute and try again.")
            strict = STRICT_LIMITS.get(path)
            if strict and _over_limit((ip, path), strict):
                return _deny(429, "Too many requests of this kind from your address. Please try again later.")

        if path in ("/client/applications", "/admin/sample-data"):
            conn = get_conn()
            try:
                total = conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
            finally:
                conn.close()
            if total >= MAX_APPLICATIONS:
                return _deny(503, "The demo database is full. It is reset on the next restart; please try again later.")

        if "application/json" in request.headers.get("content-type", ""):
            raw = await request.body()
            if len(raw) > MAX_BODY_BYTES:
                return _deny(413, "Request too large for the demo.")
            try:
                payload = json.loads(raw or b"null")
            except ValueError:
                payload = None   # the endpoint answers 422 itself
            if _has_link(payload):
                return _deny(422, "Links are not allowed in messages, notes or reasons in the demo.")

    response = await call_next(request)
    h = response.headers
    h["X-Content-Type-Options"] = "nosniff"
    h["X-Frame-Options"] = "DENY"
    h["Referrer-Policy"] = "same-origin"
    h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
    h["Content-Security-Policy"] = CSP_DOCS if path in ("/docs", "/redoc") else CSP
    if request.headers.get("x-forwarded-proto") == "https":
        h["Strict-Transport-Security"] = "max-age=31536000"
    return response
