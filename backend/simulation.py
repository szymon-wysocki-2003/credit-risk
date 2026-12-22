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


# Model risk band of an ordinary applicant (no sandbox scenario). Bands of the feature pool by model PD:
# A < 2.5 %, B 2.5-4 %, C 4-5.5 %, D 5.5-7 %, E 7-10 %, F > 10 %. About 45 % of applicants are above 5.5 %,
# so the queue also gets weaker clients to assess.
CLIENT_BANDS = "ABBBCCDDDEE"


def client_band(rng: random.Random) -> str:
    return rng.choice(CLIENT_BANDS)


def sample_features(band: str, rng: random.Random) -> Dict[str, Any]:
    rows = feature_pool().get(band) or []
    return dict(rng.choice(rows)["features"]) if rows else {}


# Each scenario: description, target PD band for the model input, and overrides of the dossier.
SCENARIOS: Dict[str, Dict[str, Any]] = {
    "CLEAN_PRIME": {"label": "Clean prime client, Sigma segment (typically: STP approve)", "band": "A",
                    "bureau": {"bik_score": 552}},
    "CLEAN_STANDARD": {"label": "Standard client, Alpha segment (typically: STP approve)", "band": "B",
                       "bureau": {"bik_score": 505}},
    "AFFORDABILITY_TIGHT": {"label": "Request too high for income: amount is set to 12 x declared net income (typically: counter-offer)", "band": "B",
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
    "SEGMENT_STEP_UP": {"label": "Amount above segment max (typically: counter-offer at the segment maximum)", "band": "B",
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
    "SHORT_TENURE": {"label": "4 months in current job (typically: reject HS_010)", "band": "B",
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
    "CREDIT_CARD": {"label": "Credit card 10,000 PLN limit, burden 5 % of limit (typically: STP approve)", "band": "B",
                    "bureau": {"bik_score": 515}, "product": {"type": "CREDIT_CARD", "amount": 10_000, "term_months": 12}},
    "OVERDRAFT": {"label": "Overdraft 5,000 PLN (typically: STP approve)", "band": "B",
                  "bureau": {"bik_score": 500}, "product": {"type": "OVERDRAFT", "amount": 5_000, "term_months": 12}},
    "BNPL_PURCHASE": {"label": "Buy now, pay later 1,500 PLN (typically: STP approve)", "band": "A",
                      "bureau": {"bik_score": 530}, "product": {"type": "BNPL", "amount": 1_500, "term_months": 3}},
    "INSTALMENT_PURCHASE": {"label": "0 % instalment purchase 6,000 PLN / 20 m (typically: STP approve)", "band": "B",
                            "bureau": {"bik_score": 505}, "product": {"type": "INSTALMENT_0", "amount": 6_000, "term_months": 20}},
    "GAMBLING": {"label": "Gambling transactions on the account (typically: manual review TR_014)", "band": "B",
                 "behaviour": {"gambling_tx": 14, "gambling_share": 0.12}},
    "CRYPTO_TRADING": {"label": "Large transfers to crypto exchanges / brokers (typically: manual review TR_014)", "band": "B",
                       "behaviour": {"crypto_share": 0.35, "investment_tx": 18}},
    "PAYDAY_SOME": {"label": "One payday loan in 90 days (typically: manual review TR_016)", "band": "C",
                    "behaviour": {"payday_loans": 1}},
    "PAYDAY_EXCESSIVE": {"label": "Excessive payday loans, 4 in 90 days (typically: reject BH_001)", "band": "C",
                         "behaviour": {"payday_loans": 4}},
    "FREQUENT_CREDIT": {"label": "Many new loans in 90 days (typically: manual review TR_015)", "band": "C",
                        "behaviour": {"new_credit": 4}},
    "SHORT_INCOME_HISTORY": {"label": "Only 3 months of income on the account (typically: reject HS_012)", "band": "B",
                             "behaviour": {"history_months": 3}},
    "EMPLOYER_CLOSED": {"label": "Employer deleted from the register (typically: reject HS_011)", "band": "B",
                        "income": {"source": "UOP"}, "employer_status": "CLOSED"},
    "JDG_SUSPENDED": {"label": "Own business suspended in CEIDG (typically: reject HS_011)", "band": "B",
                      "income": {"source": "JDG", "tenure_months": 30}, "employer_status": "SUSPENDED"},
    "EMPLOYER_UNKNOWN": {"label": "Employer NIP not found in any register (typically: manual review TR_017)", "band": "B",
                         "income": {"source": "UOP"}, "employer_status": "NOT_FOUND"},
    "OVER_INDEBTED": {"label": "Heavy existing debt (typically: reject RS_003)", "band": "C",
                      "bureau": {"bik_score": 470, "loans": [{"balance": 60_000, "instalment": 2_100}],
                                 "revolving_limits": [15_000, 10_000]},
                      "income": {"declared_net": 4_200}},
}


def simulate_behaviour(pesel: str, scenario: Optional[str] = None) -> Dict[str, Any]:
    """Simulated AIS transaction analysis (last 90 days). Mostly clean; scenario overrides on top."""
    rng = random.Random("ais-" + pesel)
    out = {"gambling_tx": rng.choice([0] * 9 + [1]), "gambling_share": 0.0, "crypto_share": rng.choice([0.0] * 8 + [0.03]),
           "investment_tx": rng.choice([0, 0, 0, 1, 2]), "new_credit": rng.choice([0, 0, 0, 1]), "payday_loans": 0,
           "history_months": 6}
    if scenario and scenario in SCENARIOS:
        out.update(SCENARIOS[scenario].get("behaviour", {}))
    return out


def simulate_bureau(pesel: str, scenario: Optional[str] = None, consolidate_ids=None) -> Dict[str, Any]:
    """Deterministic, mostly-clean bureau report seeded by PESEL; scenario overrides applied on top.
    Loans and limits come from backend.liabilities (same data the client and the analyst see)."""
    from backend import liabilities
    rng = random.Random("bureau-" + pesel)
    liab = liabilities.generate(pesel)
    worst = liab["worst_dpd_5y"]
    report = {
        "available": True, "report_type": "CONSENT", "report_age_days": 0,
        "bik_score": rng.randint(470, 560) - (25 if worst >= 30 else 8 if worst > 0 else 0), "arrears_7d": 0, "arrears_30d": 0, "chronic_arrears_36m": False,
        "collection_12m": False, "debt_sale_36m": False, "litigation_36m": False, "bankruptcy_60m": False,
        "big_krd_amount": 0, "big_krd_days_since": None,
        **liabilities.bureau_fields(liab, consolidate_ids),
        "worst_dpd_5y": worst, "worst_dpd_12m": liab["worst_dpd_12m"], "worst_dpd_24m": liab["worst_dpd_24m"],
        "liabilities_as_of": liab["as_of"],
    }
    if scenario and scenario in SCENARIOS:
        override = dict(SCENARIOS[scenario].get("bureau", {}))
        # a scenario that only clears the debts ("no other loans") must not wipe the debts a consolidation repays
        if consolidate_ids and override.get("loans") == []:
            override.pop("loans", None)
            override.pop("revolving_limits", None)
        report.update(override)
    return report


PSD2_ERRORS = [
    "The bank's PSD2 interface did not respond (timeout).",
    "The bank's PSD2 interface is under maintenance.",
    "Authorisation at the bank was not completed.",
]
_SPEND = [("Grocery store", 60, 420), ("Fuel station", 90, 330), ("Online shop", 40, 600), ("Pharmacy", 15, 140),
          ("Restaurant", 35, 220), ("Mobile phone bill", 45, 120), ("Electricity bill", 120, 380), ("Cash withdrawal", 100, 600)]


def psd2_account_history(pesel: str, declared_net: float, source: str, paid_to_account: bool,
                         rng: Optional[random.Random] = None, fail: Optional[bool] = None) -> Dict[str, Any]:
    """Simulated PSD2 (AIS) download of the client's account history. Sometimes the bank's interface fails:
    the client must then upload bank statements. Nothing real is queried."""
    from datetime import date, timedelta
    from backend import policy_config as C
    rng = rng or random.Random()
    if fail is None:
        fail = rng.random() < C.PSD2_FAILURE_RATE
    if fail:
        return {"status": "FAILED", "error": rng.choice(PSD2_ERRORS)}
    h = random.Random("psd2-" + pesel)            # the same person always has the same account
    today = date.today()
    label = {"PENSION": "Pension (ZUS)", "RENTAL": "Rent received", "JDG": "Business income", "COMPANY": "Business income",
             "FOREIGN": "Salary from abroad"}.get(source, "Salary")
    months, tx = [], []
    balance = round(declared_net * h.uniform(0.3, 1.5), 2)
    for k in range(C.PSD2_MONTHS, 0, -1):
        y, m = today.year, today.month - k
        while m <= 0:
            y, m = y - 1, m + 12
        income = round(declared_net * h.uniform(0.97, 1.03), 2) if paid_to_account else 0.0
        other_in = round(h.choice([0, 0, 0, h.uniform(50, 900)]), 2)
        spend = round((income or declared_net) * h.uniform(0.6, 0.97), 2)
        balance = round(max(0.0, balance + income + other_in - spend), 2)
        months.append({"month": f"{y}-{m:02d}", "income": income, "other_in": other_in, "outflow": spend, "end_balance": balance})
    day = today
    for _ in range(14):
        day -= timedelta(days=h.randint(0, 3))
        name, lo, hi = h.choice(_SPEND)
        tx.append({"date": day.isoformat(), "description": name, "amount": -round(h.uniform(lo, hi), 2)})
    if paid_to_account:
        tx.append({"date": today.replace(day=min(10, today.day)).isoformat(), "description": label, "amount": months[-1]["income"]})
    tx.sort(key=lambda t: t["date"], reverse=True)
    return {"status": "OK", "bank": "Client's bank (sandbox)", "account": "PL** **** **** **** " + str(h.randint(1000, 9999)),
            "fetched_at": today.isoformat(), "months": months, "transactions": tx[:15],
            "income_label": label, "average_income": round(sum(x["income"] for x in months) / len(months), 2)}
