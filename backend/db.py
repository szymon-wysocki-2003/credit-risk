"""Shared SQLite helpers. Paths can be overridden via env vars (used by tests)."""
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("CRDE_DB_PATH", BASE_DIR / "decisions.db"))
UPLOAD_DIR = Path(os.environ.get("CRDE_UPLOAD_DIR", BASE_DIR.parent / "uploads"))


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn
