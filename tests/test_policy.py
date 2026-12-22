import copy
from datetime import date

from backend.policy import evaluate, expected_income_window_end, required_documents_for

TODAY = date(2026, 12, 21)


def base(**over):
    d = {
        "applicant": {"pesel": "88070979718", "id_number": "TFM542959", "first_name": "Anna", "last_name": "Wojcik",
                      "sex": "M", "birth_date": "1988-07-09", "email": "a@example.com", "phone": "500100200",
                      "residency": "PL", "geo_country": "PL", "vpn": False, "pep": False, "sanctions_hit": False,
                      "adults": 1, "children": 0, "housing": "OWN", "rent": None, "declared_instalments": 0, "declared_limits": 0,
                      "household_cost": 1_000},
        "consents": {c: True for c in ["GDPR", "AML", "KYC", "BIK", "BIG", "KRD", "CRIF", "TRUTHFULNESS"]},
        "product": {"type": "CASH_LOAN", "amount": 20000, "term_months": 48},
        "income": {"source": "UOP", "declared_net": 7000, "verified_net": 7000, "paid_to_account": True,
                   "tenure_months": 36, "window_end": expected_income_window_end(TODAY), "ais_ok": True},
        "bureau": {"available": True, "report_type": "CONSENT", "report_age_days": 0, "bik_score": 540,
                   "loans": [], "revolving_limits": []},
        "employer": {"name": "Sample Employer Sp. z o.o.", "nip": "5260250995",
                     "registry": {"status": "ACTIVE", "register": "KRS"}},
        "behaviour": {"gambling_tx": 0, "gambling_share": 0.0, "crypto_share": 0.0, "investment_tx": 0,
                      "new_credit": 0, "payday_loans": 0},
        "fraud": {}, "history": {"applications_30d": 0, "approvals_30d": 0, "past": []}, "flags": {},
        "pd": 0.02,
    }
    for path, val in over.items():
        cur = d
        keys = path.split(".")
        for k in keys[:-1]:
            cur = cur[k]
        cur[keys[-1]] = val
    return d


def ev(**over):
    return evaluate(base(**over), "FULL", TODAY)


def test_stp_approve():
    r = ev()
    assert r["outcome"] == "APPROVE", r
    assert r["segment"].startswith("SIGMA") and r["required_authority"] == 1
    assert r["scores"]["internal_score"] >= 630 and r["scores"]["pd_internal"] < 0.02


def test_hold_and_identity():
    assert ev(**{"consents.BIK": False})["outcome"] == "HOLD"
    assert ev(**{"applicant.sex": "F"})["decisive_code"] == "DQ_002"
    assert ev(**{"income.window_end": "2026-01"})["decisive_code"] == "DQ_004"


def test_hard_stops():
    assert ev(**{"bureau.arrears_30d": 150})["decisive_code"] == "HS_003"
    assert ev(**{"bureau.bankruptcy_60m": True})["reason_code"] == "RJ_BIK"
    assert ev(**{"bureau.big_krd_amount": 250})["reason_code"] == "RJ_BIG"
    assert ev(**{"applicant.sanctions_hit": True})["reason_code"] == "RJ_GEN"
    assert ev(**{"product.term_months": 120, "applicant.birth_date": "1958-07-09", "applicant.pesel": "58070979711"})["outcome"] in ("REJECT", "HOLD")
    assert ev(**{"income.source": "JDG", "income.tenure_months": 8})["decisive_code"] == "HS_010"
    assert ev(**{"income.source": "MANDATE", "income.paid_to_account": False})["decisive_code"] == "HS_009"


def test_fraud_and_velocity():
    assert ev(**{"applicant.vpn": True})["decisive_code"] == "FR_003"
    assert ev(**{"income.verified_net": 5000})["decisive_code"] == "FR_002"
    r = ev(**{"history.applications_30d": 3})
    assert r["outcome"] == "MANUAL_REVIEW" and "VEL_001" in r["trigger_codes"]
    # an approval in the last 30 days is handled by cooling-off CP_004, not by VEL_001
    assert "VEL_001" not in ev(**{"history.approvals_30d": 1})["trigger_codes"]
    assert ev(**{"history.past": [{"type": "APPROVED", "date": "2026-12-01"}]})["decisive_code"] == "CP_004"


def test_triggers_and_authority():
    r = ev(**{"product.amount": 130000, "product.term_months": 120, "income.declared_net": 12000, "income.verified_net": 12000})
    assert r["outcome"] == "MANUAL_REVIEW" and "TR_002" in r["trigger_codes"] and r["required_authority"] == 2   # approver
    r = ev(**{"applicant.pep": True})
    assert "RF_001" in r["trigger_codes"] and r["required_authority"] >= 2
    assert ev(**{"income.tenure_months": 4})["decisive_code"] == "HS_010"     # no shortened-tenure exception
    r = ev(**{"income.paid_to_account": False})
    assert "TR_006" in r["trigger_codes"] and r["exceptions_required"] == ["EX_01"]


def test_scores_and_segments():
    from backend import policy as P
    assert abs(P.pd_from_bik(400) - 0.125) < 1e-9 and abs(P.pd_from_bik(560) - 0.005) < 1e-9
    assert P.segment_for_score(P.MIN_ACCEPTED_SCORE) == "BETA_LOW" and P.segment_for_score(P.MIN_ACCEPTED_SCORE - 1) is None
    r = ev(**{"bureau.bik_score": 385})
    assert r["decisive_code"] == "RS_002" and r["reason_code"] == "RJ_BIK"
    assert ev(pd=0.30)["decisive_code"] == "RS_005"
    assert ev(pd=0.20, **{"bureau.bik_score": 405})["decisive_code"] == "RS_001"
    r = ev(pd=0.06, **{"bureau.bik_score": 440, "product.amount": 30000})   # Beta, above Beta STP limit
    assert r["segment"].startswith("BETA") and r["outcome"] == "MANUAL_REVIEW" and "TR_002" in r["trigger_codes"]
    r = ev(pd=0.06, **{"bureau.bik_score": 440, "product.amount": 4000, "product.term_months": 24})
    assert r["outcome"] == "APPROVE"                              # small ticket STP
    assert "TR_003" in ev(pd=0.09, **{"bureau.bik_score": 560})["trigger_codes"]
    r = ev(**{"bureau.bik_score": None})
    assert P.SEGMENT_ORDER.index(r["segment"]) >= P.SEGMENT_ORDER.index("ALPHA_LOW")
    assert ev(**{"product.type": "BNPL", "product.amount": 1000, "product.term_months": 3,
                 "bureau.bik_score": 430, "pd": 0.06})["decisive_code"] == "RS_004"


def test_segment_maximum_is_never_exceeded():
    r = ev(pd=0.05, **{"bureau.bik_score": 470, "product.amount": 60000, "product.term_months": 120,
                       "income.declared_net": 13000, "income.verified_net": 13000})
    assert r["segment"] == "BETA_HIGH" and r["outcome"] == "COUNTER_OFFER"
    assert r["affordability"]["offer"]["amount"] == 50000 and "exception_route" not in r["affordability"]


def test_ratios():
    r = ev(**{"product.amount": 110000, "product.term_months": 60, "income.declared_net": 5000, "income.verified_net": 5000})
    rules = {x["code"]: x["result"] for x in r["rules"]}
    assert rules["AF_003"] == "FAIL" and r["outcome"] == "COUNTER_OFFER"
    assert r["affordability"]["offer"]["amount"] <= 90000


def test_counter_offer_and_affordability():
    r = ev(**{"product.amount": 60000, "product.term_months": 24, "income.declared_net": 5000, "income.verified_net": 5000})
    assert r["outcome"] == "COUNTER_OFFER" and r["affordability"]["offer"]["type"] == "LONGER_TERM"
    r = ev(**{"product.amount": 110000, "product.term_months": 60, "income.declared_net": 5000, "income.verified_net": 5000})
    assert r["outcome"] == "COUNTER_OFFER" and r["affordability"]["offer"]["type"] == "LOWER_AMOUNT"
    r = ev(**{"income.declared_net": 2500, "income.verified_net": 2500, "product.amount": 5000,
              "bureau.loans": [{"balance": 20000, "instalment": 1100}]})
    assert r["decisive_code"] == "RS_003"


def test_bypass_and_blacklist_and_cooling():
    assert ev(**{"bureau.bik_score": 385, "flags.bypass": True})["outcome"] == "MANUAL_REVIEW"
    assert ev(**{"applicant.vpn": True, "flags.bypass": True})["outcome"] == "REJECT"   # fraud not bypassable
    assert ev(**{"flags.blacklisted": True})["decisive_code"] == "CP_005"
    r = ev(**{"history.past": [{"type": "HARD_STOP", "date": "2026-12-10"}]})
    assert r["decisive_code"] == "CP_002" and r["cooling_until"] == "2027-01-09"


def test_bureau_error_paths():
    assert ev(**{"bureau.available": False, "product.amount": 5000})["outcome"] == "AUTO_CLOSE"
    r = ev(**{"bureau.available": False, "product.amount": 15000})
    assert r["outcome"] == "MANUAL_REVIEW" and "DQ_005b" in r["trigger_codes"]


def test_prescreen_and_documents():
    assert evaluate(base(), "PRESCREEN", TODAY)["outcome"] == "PASS"
    d = base(**{"product.type": "CONSOLIDATION", "income.ais_ok": False,
                "bureau.loans": [{"balance": 10000, "instalment": 400, "consolidate": True}]})
    assert "DEBT_STATEMENT" in required_documents_for(d) and "BANK_STATEMENT" in required_documents_for(d)
    assert "BANK_STATEMENT" not in required_documents_for(base())


def test_exposure_cap_is_never_exceeded():
    from backend import policy as P
    from backend import policy_config as C
    big = {"income.declared_net": 20000, "income.verified_net": 20000,
           "bureau.loans": [{"balance": 200000, "instalment": 1000}]}
    # Sigma low: cap 250k; 280k after the loan -> counter-offer within the cap, never an exposure exception
    r = ev(**big, **{"product.amount": 80000, "product.term_months": 120})
    assert r["segment"] == "SIGMA_LOW"
    assert r["outcome"] == "COUNTER_OFFER" and r["affordability"]["offer"]["amount"] + 200000 <= 250000
    assert not r["exceptions_required"]
    r = ev(pd=0.01, **{**big, "bureau.bik_score": 560, "product.amount": 120000, "product.term_months": 120})
    assert r["segment"] == "SIGMA_HIGH"
    assert r["affordability"]["offer"]["amount"] + 200000 <= C.BANK_MAX_EXPOSURE


def test_bureau_fault_names_source():
    r = ev(**{"bureau.available": False, "bureau.failed_sources": ["KRD"], "product.amount": 15000})
    assert "DQ_005b" in r["trigger_codes"] and any("KRD" in x["detail"] for x in r["rules"] if x["code"] == "DQ_005b")


def test_consolidation_counter_offer_never_below_the_debts_it_repays():
    loans = [{"id": "L1", "balance": 60000, "instalment": 900, "consolidate": True}]
    over = {"product.type": "CONSOLIDATION", "product.term_months": 120, "income.declared_net": 5000,
            "income.verified_net": 5000, "bureau.loans": loans}
    # the client asks for much more than the debts: a lower amount is fine as long as it covers 60,000
    r = ev(**over, **{"product.amount": 150000})
    assert r["outcome"] == "COUNTER_OFFER" and r["affordability"]["offer"]["amount"] >= 60000
    # cannot afford even the debts: no counter-offer below them
    r = ev(**{**over, "income.declared_net": 3500, "income.verified_net": 3500, "product.amount": 90000,
              "bureau.loans": [{"id": "L1", "balance": 80000, "instalment": 900, "consolidate": True}]})
    assert r["outcome"] == "REJECT" and r["decisive_code"] == "RS_003"


def test_consolidated_card_leaves_declared_limits_too():
    card = {"id": "L1", "type": "CREDIT_CARD", "balance": 9000, "instalment": 0.0, "limit": 10000,
            "consolidate": True, "revolving_closed": True}
    common = {"product.type": "CONSOLIDATION", "product.amount": 10000, "product.term_months": 60,
              "applicant.declared_limits": 10000}
    with_card = ev(**common, **{"bureau.loans": [card]})
    assert with_card["affordability"]["existing_instalments"] == 0          # 5 % of the closed limit no longer counts


def test_mortgage_counts_in_instalments_not_in_unsecured_exposure():
    mort = [{"id": "L1", "type": "MORTGAGE", "balance": 300000, "instalment": 1500}]
    cash = [{"id": "L1", "type": "CASH_LOAN", "balance": 200000, "instalment": 1500}]
    common = {"income.declared_net": 12000, "income.verified_net": 12000}
    m = ev(**common, **{"bureau.loans": mort})["affordability"]
    c = ev(**common, **{"bureau.loans": cash})["affordability"]
    assert m["existing_instalments"] == c["existing_instalments"] == 1500         # DSTI: same burden
    assert m["requested"]["dti"] < c["requested"]["dti"]                          # exposure: mortgage left out


def test_unsecured_debt_at_the_bank_maximum_is_rejected_at_once():
    """300,000 PLN of unsecured debt already (not consolidated): automatic rejection, before any offer."""
    for bal, outcome in ((300000, "REJECT"), (299000, None)):
        r = ev(**{"income.declared_net": 40000, "income.verified_net": 40000,
                  "bureau.loans": [{"id": "L1", "type": "CASH_LOAN", "balance": bal, "instalment": 3000}]})
        hs = [x for x in r["rules"] if x["code"] == "HS_013"][0]
        if outcome:
            assert r["outcome"] == "REJECT" and hs["result"] == "FAIL" and r.get("rejection_code", "HS_013") == "HS_013"
        else:
            assert hs["result"] == "PASS"
    # a mortgage is secured on property: it does not count
    r = ev(**{"income.declared_net": 40000, "income.verified_net": 40000,
              "bureau.loans": [{"id": "L1", "type": "MORTGAGE", "balance": 500000, "instalment": 3000}]})
    assert [x for x in r["rules"] if x["code"] == "HS_013"][0]["result"] == "PASS"


def test_consolidation_must_repay_enough_to_stay_under_the_bank_maximum():
    loans = [{"id": "L1", "type": "CASH_LOAN", "balance": 200000, "instalment": 3000},
             {"id": "L2", "type": "CASH_LOAN", "balance": 120000, "instalment": 2000}]
    base = {"income.declared_net": 60000, "income.verified_net": 60000, "product.type": "CONSOLIDATION", "product.term_months": 120}
    # repaying only L2 keeps 200,000; new loan 120,000 -> 320,000 > 300,000: never granted as asked
    one = [dict(loans[0]), dict(loans[1], consolidate=True)]
    r = ev(**base, **{"product.amount": 120000, "bureau.loans": one})
    assert r["outcome"] == "REJECT" or (r.get("affordability", {}).get("offer", {}).get("amount", 0) + 200000 <= 300000)
    # repaying both: 320,000 kept 0 -> new loan 250,000 max... all kept debt gone, exposure = the new loan
    both = [dict(l, consolidate=True) for l in loans]
    r = ev(**base, **{"product.amount": 250000, "bureau.loans": both})
    assert [x for x in r["rules"] if x["code"] == "HS_013"][0]["result"] == "PASS"
    assert r["affordability"]["requested"]["exposure_after"] <= 300000


def test_delays_in_history_reject_recent_serious_and_flag_the_rest():
    def run(m12, m24, m5y):
        r = ev(**{"bureau.worst_dpd_12m": m12, "bureau.worst_dpd_24m": m24, "bureau.worst_dpd_5y": m5y})
        return r["outcome"], {x["code"] for x in r["rules"] if x["result"] in ("FAIL", "TRIGGER")}
    assert run(30, 30, 30) == ("REJECT", {"HS_014"})          # 30+ days in 12 months
    assert run(0, 90, 90)[0] == "REJECT"                     # 90+ days in 24 months
    assert run(0, 60, 60)[1] >= {"TR_018"} and run(0, 60, 60)[0] == "MANUAL_REVIEW"   # 60 days, 13-24 months ago
    assert run(0, 0, 90)[0] == "MANUAL_REVIEW"               # 90 days, more than 2 years ago
    out, codes = run(7, 7, 7)                                # a 7-day delay last month: analyst with a flag
    assert out == "MANUAL_REVIEW" and "TR_019" in codes and "HS_014" not in codes
    assert run(0, 0, 0)[0] == "APPROVE"
