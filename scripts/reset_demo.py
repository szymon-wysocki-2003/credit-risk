"""Reset the demo database to a clean, repeatable state.

The current demo database and its upload folder are moved aside (nothing is deleted), then a fresh
database is filled by the internal sample generator with a fixed seed (the same applicants and
scenarios on every reset). Stop the demo server first: the database file must not be in use.

Usage:  .venv/Scripts/python scripts/reset_demo.py [count] [seed]
        defaults: 150 applications, seed 42, backend/demo.db, uploads_demo
"""
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "backend" / "demo.db"
UPLOADS = ROOT / "uploads_demo"


def main() -> None:
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 150
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 42
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for path in (DB, UPLOADS):
        if path.exists():
            kept = path.with_name(f"{path.stem}-before-reset-{stamp}{path.suffix}")
            path.rename(kept)
            print(f"kept the old {'database' if path is DB else 'uploads'} as {kept.relative_to(ROOT)}")

    os.environ["CRDE_DB_PATH"] = str(DB)
    os.environ["CRDE_UPLOAD_DIR"] = str(UPLOADS)
    sys.path.insert(0, str(ROOT))
    from fastapi.testclient import TestClient
    from backend.main import app                      # creates the schema in the new database

    client = TestClient(app, headers={"X-User": "analyst_1"})
    r = client.post("/admin/sample-data", json={"count": count, "seed": seed})
    r.raise_for_status()
    body = r.json()
    print(f"generated {body['generated']} sample applications (seed {seed}): {body['by_status']}")


if __name__ == "__main__":
    main()
