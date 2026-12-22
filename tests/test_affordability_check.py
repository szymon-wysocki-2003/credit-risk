"""The engine's affordability figures match an independent recalculation from the policy text (scripts/affordability_check.py)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import affordability_check  # noqa: E402


def test_engine_matches_policy_text(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["affordability_check.py", "3000", "11"])
    assert affordability_check.main() == 0
