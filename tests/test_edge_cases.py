"""Boundary cases for every policy layer (exact thresholds: value at the limit passes, one step beyond fails)."""
import random
from datetime import date

from backend import policy as P
from backend import policy_config as C
from backend.identity import pesel_for_birth_date
from backend.policy import evaluate, expected_income_window_end, required_documents_for

from test_policy import TODAY, base, ev


def codes(r, result=None):
    return {x["code"] for x in r["rules"] if result is None or x["result"] == result}


def person(birth: date) -> dict:
    pesel = pesel_for_birth_date(birth, random.Random(1))
    return {"applicant.birth_date": birth.isoformat(), "applicant.pesel": pesel,
            "applicant.sex": "F" if int(pesel[9]) % 2 == 0 else "M"}


# ---------------------------------------------------------------- Layer 0
def test_income_window_cutoff_day():
    assert expected_income_window_end(date(2026, 12, 9)) == "2026-10"     # day 9  -> M-7..M-2
    assert expected_income_window_end(date(2026, 12, 10)) == "2026-11"    # day 10 -> M-6..M-1
    assert expected_income_window_end(date(2027, 1, 9)) == "2026-11"      # year boundary
    r = evaluate(base(**{"income.window_end": "2026-10"}), "FULL", date(2026, 12, 10))
    assert r["outcome"] == "HOLD" and r["decisive_code"] == "DQ_004"


def test_bik_ttl_boundaries():
    def ttl(kind, age):
        r = ev(**{"bureau.report_type": kind, "bureau.report_age_days": age})
        return next(x["result"] for x in r["rules"] if x["code"] == "DQ_TTL")
    assert ttl("AFTER_REJECTION", 30) == "PASS" and ttl("AFTER_REJECTION", 31) == "INFO"
    assert ttl("CONSENT", 7) == "PASS" and ttl("CONSENT", 8) == "INFO"


def test_bureau_fault_boundary_and_retry():
    small = ev(**{"bureau.available": False, "product.amount": 10_000})
    assert small["outcome"] == "AUTO_CLOSE" and small["decisive_code"] == "DQ_005" and small["reason_code"] == "RJ_TECH"
    big = ev(**{"bureau.available": False, "product.amount": 10_001})
    assert big["outcome"] == "MANUAL_REVIEW" and "DQ_005b" in big["trigger_codes"]
    # CP_001: 1-day cooling-off after the auto-close
    assert ev(**{"history.past": [{"type": "TECH", "date": TODAY.isoformat()}]})["decisive_code"] == "CP_001"
    assert ev(**{"history.past": [{"type": "TECH", "date": "2026-12-20"}]})["outcome"] == "APPROVE"


def test_flt_codes_order():
    r = ev(**{"bureau.bik_score": 700})                      # corrupted score: FLT_002, not SC_001 / RS_002
    assert "FLT_002" in r["trigger_codes"] and r["decisive_code"] is None and r["outcome"] == "MANUAL_REVIEW"
    assert next(x for x in r["rules"] if x["code"] == "SC_001")["result"] == "INFO"
    r = ev(pd=None)                                          # no ML score: BIK-only PD, manual review
    assert "FLT_001" in r["trigger_codes"] and r["outcome"] == "MANUAL_REVIEW"
    assert r["scores"]["basis"].startswith("BIK only")


def test_reserved_pesel_is_informational():
    r = ev(**{"applicant.pesel_reserved": True})
    assert r["outcome"] == "APPROVE" and "DQ_007" in codes(r, "INFO")


# ---------------------------------------------------------------- Layer 1
def test_age_boundaries():
    term48 = {"product.term_months": 48}
    assert "HS_001" in codes(ev(**person(date(2008, 12, 21)), **term48), "PASS")      # 18 today
    assert ev(**person(date(2008, 12, 22)), **term48)["decisive_code"] == "HS_001"     # 18 tomorrow
    # 48 months -> maturity 2030-12-21; 75th birthday on that day is allowed, one day earlier is not
    ok = ev(**person(date(1955, 12, 21)), **term48)
    assert ok["decisive_code"] is None and "TR_007" in ok["trigger_codes"]
    assert ev(**person(date(1955, 12, 20)), **term48)["decisive_code"] == "HS_001"
    # TR_007 only above 10,000 PLN
    assert "TR_007" not in ev(**person(date(1955, 12, 21)), **term48, **{"product.amount": 10_000})["trigger_codes"]
    assert "TR_007" in ev(**person(date(1955, 12, 21)), **term48, **{"product.amount": 10_001})["trigger_codes"]


def test_revolving_renewal_age():
    card = {"product.type": "CREDIT_CARD", "product.amount": 5_000, "product.term_months": 12}
    birth = date(1952, 12, 21)                     # 75 on 2027-12-21 = end of the 12-month period
    assert evaluate(base(**person(birth), **card), "FULL", TODAY)["decisive_code"] is None
    # renewal a year later: the period would end after the 75th birthday -> not renewed
    renewal = date(2027, 12, 21)
    d = base(**person(birth), **card, **{"income.window_end": expected_income_window_end(renewal)})
    assert evaluate(d, "FULL", renewal)["decisive_code"] == "HS_001"


def test_bik_arrears_boundaries():
    assert ev(**{"bureau.arrears_7d": 50})["decisive_code"] is None
    assert ev(**{"bureau.arrears_7d": 51})["decisive_code"] == "HS_003"
    assert ev(**{"bureau.arrears_30d": 100})["decisive_code"] is None
    assert ev(**{"bureau.arrears_30d": 101})["decisive_code"] == "HS_003"


def test_big_krd_boundaries():
    assert ev(**{"bureau.big_krd_amount": 200, "bureau.big_krd_days_since": 31})["decisive_code"] is None
    assert ev(**{"bureau.big_krd_amount": 201, "bureau.big_krd_days_since": 400})["decisive_code"] == "HS_007"
    assert ev(**{"bureau.big_krd_amount": 1, "bureau.big_krd_days_since": 30})["decisive_code"] == "HS_007"


def test_cooling_off_beats_velocity():
    r = ev(**{"history.past": [{"type": "APPROVED", "date": "2026-12-01"}], "history.applications_30d": 3})
    assert r["decisive_code"] == "CP_004" and "VEL_001" not in r["trigger_codes"]
    r = ev(**{"history.past": [{"type": "APPROVED", "date": "2026-11-21"}]})     # 30 days later: allowed
    assert r["decisive_code"] is None


def test_income_source_and_tenure():
    cash = base(**{"income.paid_to_account": False})
    r = evaluate(cash, "FULL", TODAY)
    assert "TR_006" in r["trigger_codes"] and "ZUS_CERTIFICATE" in required_documents_for(cash)
    assert ev(**{"income.source": "MANDATE", "income.paid_to_account": False})["decisive_code"] == "HS_009"
    assert ev(**{"income.tenure_months": 2})["decisive_code"] == "HS_010"
    for t in (3, 5):
        r = ev(**{"income.tenure_months": t})
        assert "TR_001" in r["trigger_codes"] and "EX_01" in r["exceptions_required"]
    assert "TR_001" not in ev(**{"income.tenure_months": 6})["trigger_codes"]
    assert ev(**{"income.source": "JDG", "income.tenure_months": 11})["decisive_code"] == "HS_010"
    assert ev(**{"income.source": "JDG", "income.tenure_months": 12})["decisive_code"] != "HS_010"


# ---------------------------------------------------------------- Layer 2
def test_income_mismatch_boundary_and_message():
    ok = ev(**{"income.declared_net": 12_000, "income.verified_net": 10_000})          # exactly +20 %
    assert "FR_002" in codes(ok, "PASS")
    r = ev(**{"income.declared_net": 12_010, "income.verified_net": 10_000})           # +20.1 %
    assert r["decisive_code"] == "FR_002" and r["reason_code"] == "RJ_GEN"
    assert r["client_message"].startswith(C.REASON_MESSAGES["RJ_GEN"]) and "income" not in r["client_message"].lower()


def test_shared_contact_does_not_block():
    r = ev(**{"applicant.shared_contact": True})
    assert r["outcome"] == "APPROVE" and "FR_004" in codes(r, "INFO") and "FR_004" not in r["trigger_codes"]


# ---------------------------------------------------------------- Layer 3
def test_pd_boundaries():
    assert ev(pd=0.25)["decisive_code"] is None
    assert ev(pd=0.2501)["decisive_code"] == "RS_005"
    edge = {"bureau.bik_score": 400}                         # PD_BIK = 12.5 % exactly, no adjustments
    r = ev(pd=None, **edge)
    assert abs(r["scores"]["pd_internal"] - 0.125) < 1e-9 and r["decisive_code"] is None
    r = ev(pd=None, **edge, **{"income.tenure_months": 11})  # +0.25 log-odds -> above 12.5 %
    assert r["decisive_code"] == "RS_001" and r["outcome"] == "REJECT" and not r["affordability"]


def test_thin_file_trigger_boundary_all_products():
    for ptype, term in (("CASH_LOAN", 24), ("CREDIT_CARD", 12), ("OVERDRAFT", 12)):
        thin = {"bureau.bik_score": None, "product.type": ptype, "product.term_months": term}
        assert "TR_004" not in ev(**thin, **{"product.amount": 5_000})["trigger_codes"], ptype
        r = ev(**thin, **{"product.amount": 5_001})
        assert "TR_004" in r["trigger_codes"], ptype
        assert P.SEGMENT_ORDER.index(r["segment"]) >= P.SEGMENT_ORDER.index("ALPHA_LOW")


def test_product_eligibility():
    assert ev(pd=0.06, **{"bureau.bik_score": 430, "product.type": "BNPL", "product.amount": 1_000,
                          "product.term_months": 3})["decisive_code"] == "RS_004"
    assert ev(**{"product.type": "CONSOLIDATION", "product.amount": 10_000})["decisive_code"] == "PR_001"


def test_counter_offer_order_and_rounding():
    # longer term first
    r = ev(**{"product.amount": 60_000, "product.term_months": 24, "income.declared_net": 5_000, "income.verified_net": 5_000})
    assert r["affordability"]["offer"]["type"] == "LONGER_TERM"
    # then lower amount at the requested term (before the maximum term)
    r = ev(**{"product.amount": 110_000, "product.term_months": 60, "income.declared_net": 5_000, "income.verified_net": 5_000})
    o, a = r["affordability"]["offer"], r["affordability"]
    assert o["type"] == "LOWER_AMOUNT" and o["term"] == 60 and o["amount"] == a["max_amount_requested_term"]
    assert o["amount"] % 100 == 0 and a["max_amount"] % 100 == 0


def test_capacity_below_product_minimum():
    # capacity 50 PLN/month -> A_max 3,300 < 5,000 minimum; request (20,000) outside every exception band
    r = ev(**{"product.type": "CONSOLIDATION", "product.amount": 20_000, "product.term_months": 60,
              "income.declared_net": 3_000, "income.verified_net": 3_000, "applicant.household_cost": 2_650,
              "bureau.loans": [{"balance": 20_000, "instalment": 600, "consolidate": True}]})
    assert r["affordability"]["exception_route"] == []
    a = r["affordability"]
    assert 0 < a["max_amount"] < C.PRODUCTS["CONSOLIDATION"][1]
    assert r["decisive_code"] == "RS_006" and r["reason_code"] == "RJ_AFF"


# ---------------------------------------------------------------- Layer 4
def test_more_than_two_exceptions_goes_to_committee():
    r = ev(**{"income.tenure_months": 4})                    # EX_01
    assert r["exceptions_required"] == ["EX_01"]
    P.apply_review_route(r, ["EX_03", "EX_05"])
    assert "EX_07" in r["exceptions_required"] and "TR_013" in r["trigger_codes"]
    assert r["required_authority"] == 4 and r["outcome"] == "MANUAL_REVIEW"
    r2 = ev(**{"income.tenure_months": 4})
    P.apply_review_route(r2, ["EX_03"])                       # 2 exceptions: no committee
    assert "EX_07" not in r2["exceptions_required"] and r2["required_authority"] == 2


def test_exposure_exception_never_above_bank_ceiling():
    for seg_bik, pd in ((560, 0.01), (540, 0.02), (505, 0.03)):
        r = ev(pd=pd, **{"bureau.bik_score": seg_bik, "income.declared_net": 25_000, "income.verified_net": 25_000,
                         "bureau.loans": [{"balance": 240_000, "instalment": 1_000}],
                         "product.amount": 70_000, "product.term_months": 120})
        a = r["affordability"]
        if "EX_04" in a.get("exception_route", []):
            assert a["requested"]["exposure_after"] <= C.BANK_MAX_EXPOSURE
        assert a["exposure_cap"] <= C.BANK_MAX_EXPOSURE


# ---------------------------------------------------------------- legal limits
def test_interest_rates_within_legal_maximum():
    assert abs(C.MAX_NOMINAL_RATE - 2 * (C.NBP_REFERENCE_RATE + 0.035)) < 1e-12
    for code, row in C.PRODUCTS.items():
        rate = C.REVOLVING_NOMINAL_RATE if row[5] is None else row[5]
        assert rate <= C.MAX_NOMINAL_RATE + 1e-12, code
    assert C.NON_INTEREST_COSTS == 0


def test_refusal_message_has_explanation_rights():
    r = ev(**{"bureau.arrears_30d": 500})
    assert "human intervention" in r["client_message"] and "explanation" in r["client_message"]


def test_pep_requires_senior_management():
    assert ev(**{"applicant.pep": True})["required_authority"] >= C.PEP_MIN_AUTHORITY == 3
