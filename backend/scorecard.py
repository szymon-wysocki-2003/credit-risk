"""Challenger points scorecard (ml/05_scorecard.py). Shown next to the XGBoost champion; it does not drive decisions."""
import json
import math
from bisect import bisect_right
from pathlib import Path

from fastapi import APIRouter, HTTPException

from backend.db import get_conn

router = APIRouter()
_PATH = Path(__file__).resolve().parent.parent / "ml" / "artifacts" / "scorecard.json"
SC = json.loads(_PATH.read_text(encoding="utf-8")) if _PATH.exists() else None


def _bin(value, spec):
    if value is None or (isinstance(value, float) and math.isnan(value)) or value == "":
        return "MISSING"
    if spec["type"] == "cat":
        v = str(value)
        return v if v in spec["keep"] else "OTHER"
    try:
        return str(bisect_right(spec["edges"], float(value)))
    except (TypeError, ValueError):
        return "MISSING"


def score(features: dict) -> dict:
    rows, total = [], 0
    for f in SC["features"]:
        b = _bin(features.get(f["name"]), f["bins"])
        pts = f["points"].get(b, SC["default_points"])
        total += pts
        rows.append({"feature": f["name"], "description": f["description"], "value": features.get(f["name"]),
                     "bin": b, "points": pts, "bad_rate": f["bad_rate"].get(b), "max_points": max(f["points"].values()),
                     "min_points": min(f["points"].values())})
    pd = 1 / (1 + math.exp((total - SC["offset"]) / SC["factor"]))
    return {"score": total, "pd": pd, "points": rows, "pdo": SC["pdo"], "base_score": SC["base_score"],
            "base_odds": SC["base_odds"], "validation": SC["validation"]}


@router.get("/decisions/{decision_id}/scorecard", tags=["model"])
def decision_scorecard(decision_id: int):
    if not SC:
        raise HTTPException(status_code=503, detail="Scorecard not trained - run ml/05_scorecard.py")
    with get_conn() as conn:
        row = conn.execute("SELECT input_features, pd_probability FROM decisions WHERE id = ?", (decision_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=f"Application #{decision_id} not found")
    out = score(json.loads(row["input_features"]))
    out["champion_pd"] = row["pd_probability"]
    return out
