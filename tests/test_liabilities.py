"""Property checks of the fictional liabilities generator (test data rules in DANE.md)."""
import random
from datetime import date

from backend import liabilities as L
from backend.identity import generate_pesel


def _months(a: str, b: str) -> int:
    ya, ma = map(int, a.split("-")); yb, mb = map(int, b.split("-"))
    return (yb - ya) * 12 + mb - ma


def test_generator_rules_hold_for_many_clients():
    rng = random.Random(2026)
    profiles = set()
    for _ in range(300):
        pesel = generate_pesel(rng, 21, 70)
        rep = L.generate(pesel)
        assert rep == L.generate(pesel)                                   # deterministic
        assert rep["test_data"] is True
        profiles.add(rep["payment_profile"])
        asof = rep["as_of"][:7]
        assert sum(1 for x in rep["items"] if x["type"] == "MORTGAGE") <= 1
        for x in rep["items"]:
            h = x["history"]
            assert all(0 <= _months(m["month"], asof) <= L.HISTORY_MONTHS for m in h)        # within 5 years
            assert all(_months(a["month"], b["month"]) == 1 for a, b in zip(h, h[1:]))      # month after month
            assert all((m["dpd"] > 0) == (m["status"] in ("LATE", "MISSED")) for m in h)
            if x["status"] == "CLOSED":
                assert x["balance"] == 0 and x["instalment"] == 0 and x["closed"]
            if x["revolving"]:
                assert all(0 <= m["balance"] <= x["limit"] for m in h)
                if x["status"] == "OPEN":
                    assert x["instalment"] == round(x["limit"] * L.REVOLVING_RATE, 2)
            else:
                lo, hi = L.TYPES[x["type"]][1][:2]
                assert lo <= x["original_amount"] <= hi
                assert abs(x["original_instalment"] - L.annuity(x["original_amount"], x["term_months"], x["apr"])) < 0.01
                assert x["apr"] <= 0.145                                    # statutory cap (Policy, Appendix E)
                if x["status"] == "OPEN" and h:
                    assert abs(h[-1]["balance"] - x["balance"]) < 0.01      # balance = history
                    assert 0 < x["remaining_months"] <= x["term_months"]
                # balance follows the payments: b' = b * (1 + r) - paid
                r = x["apr"] / 12
                for a, b in zip(h, h[1:]):
                    assert abs(a["balance"] * (1 + r) - b["paid"] - b["balance"]) < 0.05   # incl. the final payment
    assert profiles == {"CLEAN", "MINOR_DELAYS", "SERIOUS_DELAYS"}         # part of the clients have delays


def test_no_credit_opened_before_18():
    from datetime import date
    from backend.identity import generate_pesel, pesel_birth_date
    rng = random.Random(3)
    for _ in range(500):
        p = generate_pesel(rng, min_age=18, max_age=30)
        b = pesel_birth_date(p)
        for x in L.generate(p)["items"]:
            assert date.fromisoformat(x["opened"] + "-01") >= date(b.year + 18, b.month, 1), (p, x["opened"])
    for _ in range(1500):                                   # mortgages: opened from ~23, repaid by 75
        p = generate_pesel(rng, min_age=18, max_age=70)
        b = pesel_birth_date(p)
        for x in L.generate(p)["items"]:
            if x["type"] == "MORTGAGE":
                o = date.fromisoformat(x["opened"] + "-01")
                assert (o - b).days / 365.25 >= 22.9
                assert (L._add_months(o, x["term_months"]) - b).days / 365.25 <= 75.1


def test_client_view_never_carries_history():
    rng = random.Random(1)
    for _ in range(100):
        rep = L.generate(generate_pesel(rng, 25, 60))
        for d in L.client_view(rep):
            assert set(d) == {"id", "type", "label", "revolving", "balance", "limit", "instalment",
                              "remaining_months", "term_months", "can_consolidate"}


def test_stored_data_mismatch_is_detected():
    rng = random.Random(5)
    while True:
        rep = L.generate(generate_pesel(rng, 30, 60))
        if L.open_debts(rep):
            break
    stored = L.bureau_fields(rep)["loans"]
    assert not L._differs(stored, rep, None)
    if stored:
        changed = [{**stored[0], "balance": stored[0]["balance"] + 100}] + stored[1:]
        assert L._differs(changed, rep, None)
    assert L._differs([{"id": "L9", "balance": 1.0}], rep, None)          # a loan the new list no longer has


def test_client_sees_real_card_repayment_not_bank_burden():
    rng = random.Random(8)
    seen = 0
    for _ in range(400):
        rep = L.generate(generate_pesel(rng, 25, 60))
        view = {d["id"]: d for d in L.client_view(rep)}
        for x in L.open_debts(rep):
            if x["revolving"] and x["balance"] > 0:
                seen += 1
                assert view[x["id"]]["instalment"] == x["history"][-1]["due"]          # what the client really pays
                assert view[x["id"]]["instalment"] <= x["balance"]
                assert x["instalment"] == round(x["limit"] * L.REVOLVING_RATE, 2)      # bank burden stays for staff
    assert seen > 20
