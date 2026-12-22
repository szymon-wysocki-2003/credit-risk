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
    for t in (3, 5):                                          # shorter tenure: always reject (no exception)
        assert ev(**{"income.tenure_months": t})["decisive_code"] == "HS_010"
    assert evaluate(base(**{"income.tenure_months": 5}), "PRESCREEN", TODAY)["decisive_code"] == "HS_010"
    assert ev(**{"income.tenure_months": 6})["decisive_code"] is None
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
    a = r["affordability"]
    assert 0 < a["max_amount"] < C.PRODUCTS["CONSOLIDATION"][1]
    assert r["decisive_code"] == "RS_006" and r["reason_code"] == "RJ_AFF"


# ---------------------------------------------------------------- Layer 4
def test_more_than_two_exceptions_goes_to_approver():
    cash = {"income.paid_to_account": False}                                   # EX_01
    unknown = {"employer.registry": {"status": "NOT_FOUND"}}                   # EX_02
    gamble = {"behaviour.gambling_tx": 6}                                      # EX_03
    r = ev(**cash, **unknown)
    assert r["exceptions_required"] == ["EX_01", "EX_02"] and r["required_authority"] == 2
    r = ev(**cash, **unknown, **gamble)
    assert r["exceptions_required"] == ["EX_01", "EX_02", "EX_03", "EX_04"]
    assert "TR_013" in r["trigger_codes"] and r["required_authority"] == C.APPROVER and r["outcome"] == "MANUAL_REVIEW"


def test_affordability_is_never_exceeded():
    for seg_bik, pd in ((560, 0.01), (540, 0.02), (505, 0.03)):
        r = ev(pd=pd, **{"bureau.bik_score": seg_bik, "income.declared_net": 25_000, "income.verified_net": 25_000,
                         "bureau.loans": [{"balance": 240_000, "instalment": 1_000}],
                         "product.amount": 70_000, "product.term_months": 120})
        a = r["affordability"]
        assert a["exposure_cap"] <= C.BANK_MAX_EXPOSURE and not r["exceptions_required"]
        if r["outcome"] in ("APPROVE", "MANUAL_REVIEW", "COUNTER_OFFER"):
            assert a["offer"]["amount"] + 240_000 <= a["exposure_cap"]
    assert set(C.EXCEPTIONS) == {"EX_01", "EX_02", "EX_03", "EX_04"}


# ---------------------------------------------------------------- products (simplified assessment)
def test_revolving_burden_is_5_percent_of_limit():
    r = ev(**{"product.type": "CREDIT_CARD", "product.amount": 10_000, "product.term_months": 12})
    a = r["affordability"]
    assert a["requested"]["instalment"] == 500 and a["assessment"] == "REVOLVING" and not a["lti_applies"]
    r = ev(**{"bureau.revolving_limits": [10_000]})                              # existing card limit
    assert r["affordability"]["existing_instalments"] == 500
    b = ev(**{"product.type": "BNPL", "product.amount": 2_000, "product.term_months": 1})
    assert b["affordability"]["requested"]["instalment"] == 100                   # 5 %, not 2,000 in one month
    i = ev(**{"product.type": "INSTALMENT_0", "product.amount": 6_000, "product.term_months": 20})
    assert i["affordability"]["requested"]["instalment"] == 300 and not i["affordability"]["lti_applies"]


def test_lti_not_applied_to_card_but_dti_is():
    # 50k card on 2,000 PLN income: LTI would be 2.08 (> any limit) but is not applied; DTI 2.08 > 2.0 binds
    r = ev(**{"product.type": "CREDIT_CARD", "product.amount": 50_000, "product.term_months": 12,
              "income.declared_net": 2_000, "income.verified_net": 2_000})
    rules = {x["code"]: x["result"] for x in r["rules"]}
    assert rules["AF_003"] == "PASS" and rules["AF_002"] == "FAIL"


# ---------------------------------------------------------------- behaviour (AIS, 90 days)
def test_payday_loans_boundaries():
    assert "BH_001" in codes(ev(**{"behaviour.payday_loans": 0}), "PASS")
    for n in (1, 2):
        r = ev(**{"behaviour.payday_loans": n})
        assert "TR_016" in r["trigger_codes"] and r["outcome"] == "MANUAL_REVIEW" and not r["exceptions_required"]
    r = ev(**{"behaviour.payday_loans": 3})
    assert r["decisive_code"] == "BH_001" and r["reason_code"] == "RJ_RISK"


def test_behaviour_triggers_boundaries():
    assert "TR_014" not in ev(**{"behaviour.gambling_tx": 4, "behaviour.gambling_share": 0.049})["trigger_codes"]
    assert "TR_014" in ev(**{"behaviour.gambling_tx": 5})["trigger_codes"]
    assert "TR_014" in ev(**{"behaviour.gambling_share": 0.05})["trigger_codes"]
    assert "TR_014" not in ev(**{"behaviour.crypto_share": 0.19})["trigger_codes"]
    assert "TR_014" in ev(**{"behaviour.crypto_share": 0.20})["trigger_codes"]
    assert "TR_014" not in ev(**{"behaviour.investment_tx": 9})["trigger_codes"]
    r = ev(**{"behaviour.investment_tx": 10})
    assert "TR_014" in r["trigger_codes"] and r["exceptions_required"] == ["EX_03"]
    assert "TR_015" not in ev(**{"behaviour.new_credit": 2})["trigger_codes"]
    assert "TR_015" in ev(**{"behaviour.new_credit": 3})["trigger_codes"]
    # behaviour comes from AIS at the full assessment only
    assert evaluate(base(**{"behaviour.payday_loans": 5}), "PRESCREEN", TODAY)["outcome"] == "PASS"


def test_income_history_on_account():
    assert ev(**{"income.history_months": 5})["decisive_code"] == "HS_012"
    assert ev(**{"income.history_months": 6})["decisive_code"] is None
    assert ev(**{"income.source": "PENSION", "income.history_months": 2, "employer": None})["decisive_code"] != "HS_012"


# ---------------------------------------------------------------- employer register
def test_employer_nip_and_status():
    assert ev(**{"employer.nip": "5260250994"})["decisive_code"] == "DQ_008"      # bad checksum -> HOLD
    assert ev(**{"employer.nip": "5260250994"})["outcome"] == "HOLD"
    assert ev(**{"employer.name": ""})["decisive_code"] == "DQ_008"
    for st in ("CLOSED", "SUSPENDED"):
        r = ev(**{"employer.registry": {"status": st}})
        assert r["decisive_code"] == "HS_011" and r["reason_code"] == "RJ_ELIG"
    for st in ("NOT_FOUND", "UNAVAILABLE"):
        r = ev(**{"employer.registry": {"status": st}})
        assert "TR_017" in r["trigger_codes"] and r["exceptions_required"] == ["EX_02"]
    r = ev(**{"income.source": "JDG", "employer.registry": {"status": "SUSPENDED"}})
    assert r["decisive_code"] == "HS_011"
    assert ev(**{"income.source": "PENSION", "employer": None})["decisive_code"] is None   # not required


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
    assert ev(**{"applicant.pep": True})["required_authority"] >= C.PEP_MIN_AUTHORITY == C.APPROVER


def test_no_counter_offer_without_bureau_data():
    r = ev(**{"bureau.available": False, "bureau.failed_sources": ["BIG"], "product.amount": 60_000,
              "product.term_months": 24, "income.declared_net": 5_000, "income.verified_net": 5_000})
    assert r["outcome"] == "MANUAL_REVIEW" and "DQ_005b" in r["trigger_codes"]
    assert r["affordability"]["offer"]["amount"] <= r["affordability"]["max_amount"] or \
        r["affordability"]["offer"]["type"] == "LONGER_TERM"


# ---------------------------------------------------------------- living cost and declared instalments
def test_mandatory_living_cost():
    lc = lambda **o: ev(**o)["affordability"]["living_cost"]
    assert lc(**{"applicant.children": 2}) == 2_900                                   # own home, 1 adult + 2 children (1,500 + 1,100 + 300)
    assert lc(**{"applicant.housing": "FAMILY"}) == 1_500
    assert lc(**{"applicant.housing": "RENT", "applicant.rent": 1_800}) == 3_300      # 1,500 + rent
    assert lc(**{"applicant.housing": "RENT", "applicant.rent": 1_800, "applicant.children": 1}) == 4_400
    assert lc(**{"applicant.adults": 2}) == 1_500                                     # no extra for other adults
    assert lc(**{"applicant.household_cost": 1_200}) == 1_500                         # floor 1,500
    assert lc(**{"applicant.household_cost": 5_000}) == 5_000                         # higher declaration wins
    assert lc(**{"applicant.household_cost": 5_000, "applicant.housing": "RENT", "applicant.rent": 1_800}) == 6_800  # rent on top


def test_housing_and_instalments_are_required():
    for o in ({"applicant.housing": None}, {"applicant.housing": "RENT", "applicant.rent": None},
              {"applicant.declared_instalments": None}, {"applicant.household_cost": None},
              {"applicant.declared_limits": None}):
        r = ev(**o)
        assert r["outcome"] == "HOLD" and r["decisive_code"] == "DQ_001"


def test_declared_instalments_higher_of_bureau_and_declaration():
    loans = [{"balance": 12_000, "instalment": 450}]
    a = ev(**{"bureau.loans": loans, "applicant.declared_instalments": 300})["affordability"]
    assert a["existing_instalments"] == 450                                           # bureau higher
    a = ev(**{"bureau.loans": loans, "applicant.declared_instalments": 900})["affordability"]
    assert a["existing_instalments"] == 900 and a["instalments_bureau"] == 450        # declaration higher
    # consolidation: the instalments being repaid are removed from the declaration too
    a = ev(**{"product.type": "CONSOLIDATION", "product.amount": 12_000, "product.term_months": 36,
              "bureau.loans": [{"balance": 12_000, "instalment": 450, "consolidate": True}],
              "applicant.declared_instalments": 450})["affordability"]
    assert a["existing_instalments"] == 0


def test_income_used_never_above_declaration():
    a = ev(**{"income.declared_net": 6_000, "income.verified_net": 7_000})["affordability"]
    assert a["net_income"] == 6_000                                                   # system read more: declaration caps it
    a = ev(**{"income.declared_net": 6_000, "income.verified_net": 5_500})["affordability"]
    assert a["net_income"] == 5_500                                                   # system read less: verified used


def test_declared_revolving_limits():
    a = ev(**{"applicant.declared_limits": 10_000})["affordability"]
    assert a["existing_instalments"] == 500 and a["existing_exposure"] == 10_000          # 5 % of the limits
    a = ev(**{"applicant.declared_limits": 4_000, "bureau.revolving_limits": [8_000]})["affordability"]
    assert a["existing_instalments"] == 400 and a["existing_exposure"] == 8_000           # bureau higher
    a = ev(**{"applicant.declared_limits": 6_000, "applicant.declared_instalments": 300})["affordability"]
    assert a["existing_instalments"] == 600                                               # 300 + 5 % of 6,000


def test_alimony_and_800_plus_are_not_income():
    for src in ("ALIMONY", "BENEFIT_800"):
        assert src not in C.INCOME_SOURCES
        assert ev(**{"income.source": src, "employer": None})["decisive_code"] == "HS_009"
