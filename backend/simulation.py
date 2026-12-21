"""Sandbox simulation: credit bureau (BIK/BIG/KRD), AIS income verification, device signals and
a pool of real out-of-time model inputs. Everything here is synthetic and only used in the demo environment.

Scenarios let a recruiter (or the sample-data generator) trigger every policy path on purpose.
"""
import json
import random
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parent.parent
POOL_PATH = ROOT / "ml" / "artifacts" / "sample_feature_pool.json"
_POOL: Optional[Dict[str, list]] = None


def feature_pool() -> Dict[str, list]:
    global _POOL
    if _POOL is None:
        _POOL = json.loads(POOL_PATH.read_text(encoding="utf-8")) if POOL_PATH.exists() else {}
    return _POOL


def sample_features(band: str, rng: random.Random) -> Dict[str, Any]:
    rows = feature_pool().get(band) or []
    return dict(rng.choice(rows)["features"]) if rows else {}


# Each scenario: description, target PD band for the model input, and overrides of the dossier.
SCENARIOS: Dict[str, Dict[str, Any]] = {
    "CLEAN_PRIME": {"label": "Clean prime client, Sigma segment (typically: STP approve)", "band": "A",
                    "bureau": {"bik_score": 552}},
    "CLEAN_STANDARD": {"label": "Standard client, Alpha segment (typically: STP approve)", "band": "B",
                       "bureau": {"bik_score": 505}},
    "AFFORDABILITY_TIGHT": {"label": "Request too high for income (typically: counter-offer)", "band": "B",
                            "bureau": {"bik_score": 510, "loans": [], "revolving_limits": []}, "product": {"amount_factor": 12, "term_months": 24},
                            "income": {"source": "UOP", "declared_net": 4_200}},
    "HIGH_AMOUNT": {"label": "Large loan above the segment STP limit (typically: manual review TR_002)", "band": "A",
                    "bureau": {"bik_score": 556}, "product": {"amount": 150_000, "term_months": 120},
                    "income": {"declared_net": 18_000}},
    "BETA_SEGMENT": {"label": "Weaker client, Beta segment (typically: manual review TR_002 or small STP)", "band": "D",
                     "bureau": {"bik_score": 440}, "product": {"type": "CASH_LOAN", "amount": 15_000, "term_months": 48}},
    "BETA_LOW_SMALL": {"label": "Beta low, small ticket (typically: STP approve up to 5,000 PLN)", "band": "D",
                       "bureau": {"bik_score": 415, "loans": [], "revolving_limits": []},
                       "product": {"type": "CASH_LOAN", "amount": 4_000, "term_months": 24}},
    "SEGMENT_STEP_UP": {"label": "Amount above segment max (typically: manual review EX_02 / counter-offer)", "band": "B",
                        "bureau": {"bik_score": 470, "loans": [], "revolving_limits": []},
                        "product": {"type": "CASH_LOAN", "amount": 60_000, "term_months": 120},
                        "income": {"source": "UOP", "declared_net": 13_000}},
    "BIK_BELOW_MIN": {"label": "BIK score below 400 (typically: reject RS_002)", "band": "D", "bureau": {"bik_score": 385}},
    "HIGH_PD": {"label": "Internal PD above 12.5 % (typically: reject RS_001)", "band": "F", "bureau": {"bik_score": 402},
                "income": {"source": "FOREIGN"}},
    "SCORE_CONFLICT": {"label": "Excellent BIK but weak ML score (typically: manual review TR_003)", "band": "E",
                       "bureau": {"bik_score": 560}},
    "THIN_FILE": {"label": "No BIK history, capped at Alpha low (typically: manual review TR_004)", "band": "B",
                  "bureau": {"bik_score": None, "loans": [], "revolving_limits": []}},
    "BIK_ARREARS": {"label": "Current arrears in BIK (typically: reject HS_003)", "band": "C",
                    "bureau": {"bik_score": 450, "arrears_30d": 340}},
    "BIG_KRD": {"label": "Negative BIG/KRD entry (typically: reject HS_007)", "band": "C",
                "bureau": {"big_krd_amount": 870, "big_krd_days_since": 200}},
    "BANKRUPTCY": {"label": "Consumer bankruptcy 3 years ago (typically: reject HS_006)", "band": "D",
                   "bureau": {"bankruptcy_60m": True}},
    "PEP": {"label": "Politically exposed person (typically: manual review RF_001)", "band": "A",
            "applicant": {"pep": True}, "bureau": {"bik_score": 545}},
    "FOREIGN_GEO": {"label": "Applies from abroad (typically: manual review DQ_003)", "band": "B",
                    "applicant": {"geo_country": "DE"}},
    "VPN": {"label": "Connection via VPN (typically: fraud reject FR_003)", "band": "B", "applicant": {"vpn": True}},
    "INCOME_MISMATCH": {"label": "Declared income much higher than verified (typically: fraud reject FR_002)",
                        "band": "B", "income": {"verified_factor": 0.6}},
    "SHORT_TENURE": {"label": "4 months in current job (typically: manual review TR_001 / EX_01)", "band": "B",
                     "income": {"source": "UOP", "tenure_months": 4}},
    "JDG_NEW": {"label": "Sole trader for 8 months (typically: reject HS_010)", "band": "B",
                "income": {"source": "JDG", "tenure_months": 8}},
    "BUREAU_ERROR_SMALL": {"label": "Bureau outage, small amount (typically: auto-close DQ_005)", "band": "B",
                           "bureau": {"available": False, "failed_sources": ["BIK"]}, "product": {"amount": 4_000, "term_months": 24}},
    "BUREAU_ERROR_LARGE": {"label": "Bureau outage, larger amount (typically: manual review DQ_005b)", "band": "B",
                           "bureau": {"available": False, "failed_sources": ["KRD"]}, "product": {"amount": 25_000, "term_months": 48}},
    "SANCTIONS": {"label": "Sanctions list hit (typically: reject HS_008)", "band": "B",
                  "applicant": {"sanctions_hit": True}},
    "CONSOLIDATION": {"label": "Consolidation of existing loans (typically: approve / counter-offer)", "band": "B",
                      "product": {"type": "CONSOLIDATION", "amount": 30_000, "term_months": 84},
                      "bureau": {"bik_score": 500, "loans": [{"balance": 18_000, "instalment": 720, "consolidate": True},
                                                            {"balance": 9_000, "instalment": 450, "consolidate": True}]}},
    "OVER_INDEBTED": {"label": "Heavy existing debt (typically: reject RS_003)", "band": "C",
                      "bureau": {"bik_score": 470, "loans": [{"balance": 60_000, "instalment": 2_100}],
                                 "revolving_limits": [15_000, 10_000]},
                      "income": {"declared_net": 4_200}},
}


def simulate_bureau(pesel: str, scenario: Optional[str] = None) -> Dict[str, Any]:
    """Deterministic, mostly-clean bureau report seeded by PESEL; scenario overrides applied on top."""
    rng = random.Random("bureau-" + pesel)
    loans = []
    for _ in range(rng.choice([0, 0, 1, 1, 2])):
        bal = rng.choice([3_000, 6_000, 12_000, 20_000])
        loans.append({"balance": bal, "instalment": round(bal / rng.choice([24, 36, 48]) * 1.08, 2)})
    report = {
        "available": True, "report_type": "CONSENT", "report_age_days": 0,
        "bik_score": rng.randint(470, 560), "arrears_7d": 0, "arrears_30d": 0, "chronic_arrears_36m": False,
        "collection_12m": False, "debt_sale_36m": False, "litigation_36m": False, "bankruptcy_60m": False,
        "big_krd_amount": 0, "big_krd_days_since": None,
        "loans": loans, "revolving_limits": rng.choice([[], [], [3_000], [5_000, 2_000]]),
    }
    if scenario and scenario in SCENARIOS:
        report.update(SCENARIOS[scenario].get("bureau", {}))
    return report
