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


def init_audit_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            actor TEXT NOT NULL,
            actor_role TEXT NOT NULL,
            action TEXT NOT NULL,
            decision_id INTEGER,
            client_id INTEGER,
            details_json TEXT
        );
        CREATE INDEX IF NOT EXISTS audit_log_decision ON audit_log(decision_id);
        CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log
        BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
        CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log
        BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
        """
    )


def audit(conn: sqlite3.Connection, actor: str, role: str, event: str,
          decision_id=None, client_id=None, **details) -> None:
    """Append an audit event inside the caller's transaction."""
    import json
    conn.execute(
        "INSERT INTO audit_log (created_at, actor, actor_role, action, decision_id, client_id, details_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (now_utc(), actor, role, event, decision_id, client_id,
         json.dumps(details, ensure_ascii=False, default=str) if details else None),
    )
