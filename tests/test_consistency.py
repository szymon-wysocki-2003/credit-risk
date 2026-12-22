"""Consistency checks: engine codes <-> policy_config <-> docs/POLICY.md, decision invariants on a fuzzed
population, and the routing-report totals."""
import random
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

from backend import policy as P
from backend import policy_config as C
from backend.policy import evaluate

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import routing_test as R  # noqa: E402

DOC = (ROOT / "docs" / "POLICY.md").read_text(encoding="utf-8")
SRC = (ROOT / "backend" / "policy.py").read_text(encoding="utf-8")
HOLD_CODES = {"DQ_001", "DQ_002", "DQ_004", "DQ_008"}
FAKE_PDS = {b: [v] for b, v in zip("ABCDEF", (0.022, 0.03, 0.045, 0.062, 0.085, 0.14))}


def _section(title: str) -> str:
    start = DOC.index(title)
    nxt = DOC.find("\n### ", start + len(title))
    nxt2 = DOC.find("\n## ", start + len(title))
    ends = [x for x in (nxt, nxt2) if x > 0]
    return DOC[start:min(ends) if ends else len(DOC)]


def _codes_in(text: str) -> set:
    out = set()
    for a, b in re.findall(r"\b([A-Z]{2,3}_\d{2,3}b?)\s*[–-]\s*([A-Z]{2,3}_\d{2,3})\b", text):   # ranges CP_001–CP_004
        pre, x, y = a[:a.index("_") + 1], int(a.split("_")[1][:3]), int(b.split("_")[1])
        out |= {f"{pre}{i:03d}" for i in range(x, y + 1)}
    out |= set(re.findall(r"\b[A-Z]{2,3}_\d{2,3}b?\b", text))
    return out


def _first_column_codes(section: str) -> set:
    return {m for m in re.findall(r"^\| ([A-Z]{2,3}_\d{2,3}b?) \|", section, re.M)}


def _population(n=3000, seed=7):
    rng = random.Random(seed)
    for _ in range(n):
        d = R.make_case(rng, FAKE_PDS)
        if rng.random() < 0.03:
            d["flags"]["bypass"] = True
        yield d, evaluate(d, "FULL", R.TODAY)


POP = list(_population())


# ------------------------------------------------------------------ code tables
def test_trigger_table_matches_config():
    assert _first_column_codes(_section("### 4.1 Trigger codes")) == set(C.TRIGGERS)


def test_exception_table_matches_config():
    assert _first_column_codes(_section("### 4.2 Exception catalogue")) == set(C.EXCEPTIONS)
    assert set(P.EXCEPTION_TRIGGER) == set(C.EXCEPTIONS)
    assert set(P.EXCEPTION_TRIGGER.values()) <= set(C.TRIGGERS)


def test_rejection_table_covers_every_reason_mapping():
    table = _codes_in(_section("### 4.4 Rejection codes"))
    assert set(C.REASON_BY_CODE) <= table
    assert set(C.REASON_BY_CODE.values()) <= set(C.REASON_MESSAGES)


def test_every_engine_fail_code_has_a_client_reason():
    fail_codes = set(re.findall(r'ctx\.fail\(L, "([A-Z]{2,3}_\d{2,3}b?)"', SRC))
    assert fail_codes, "parser found no codes"
    missing = {c for c in fail_codes - HOLD_CODES if c not in C.REASON_BY_CODE}
    assert not missing, f"rejection codes without client reason: {missing}"


def test_every_literal_trigger_is_catalogued():
    literal = set(re.findall(r'ctx\.add\(L, "([A-Z]{2,3}_\d{2,3}b?)", [^\n]*"TRIGGER"', SRC))
    assert literal and literal <= set(C.TRIGGERS), literal - set(C.TRIGGERS)


# ------------------------------------------------------------------ decision invariants (fuzzed)
def test_population_invariants():
    seen_triggers, seen_rejects = Counter(), Counter()
    for d, r in POP:
        out, trig, exc = r["outcome"], r["trigger_codes"], r["exceptions_required"]
        seen_triggers.update(trig)
        assert set(trig) <= set(C.TRIGGERS), trig
        assert set(r["trigger_labels"]) == set(trig)
        if out in ("REJECT", "AUTO_CLOSE"):
            code = r["decisive_code"]
            seen_rejects[code] += 1
            assert r["reason_code"] == C.REASON_BY_CODE[code], code
            assert any(x["code"] == code and x["result"] in ("FAIL", "HOLD") for x in r["rules"]), code
            assert r["client_message"]
        if out == "HOLD":
            assert r["decisive_code"] in HOLD_CODES and r["reason_code"] is None
        if out == "APPROVE":
            assert not trig and not exc
            a = r["affordability"]
            assert a["offer"]["amount"] == a["requested_amount"] <= P.SEGMENTS[r["segment"]]["stp_max"]
        if out == "MANUAL_REVIEW":
            assert trig, "manual review without a trigger"
        if out == "COUNTER_OFFER":
            o, a = r["affordability"]["offer"], r["affordability"]
            assert o["amount"] >= C.PRODUCTS[a["product"]][1]
            assert o["type"] == "LONGER_TERM" or o["amount"] < a["requested_amount"]
        for e in exc:                                     # every exception is explained by its trigger
            assert P.EXCEPTION_TRIGGER[e] in trig, (e, trig)
            assert r["required_authority"] >= C.EXCEPTIONS[e][1]
        assert ("EX_04" in exc) == ("TR_013" in trig)
        assert not r["affordability"].get("exception_route")          # no affordability exceptions
        if r["bypass_applied"]:
            assert "TR_008" in trig and r["required_authority"] == C.APPROVER
        if r.get("segment"):
            assert r["scores"]["pd_internal"] <= C.PD_MAX_ACCEPTED + 1e-9
            assert r["scores"]["internal_score"] >= P.SEGMENTS[r["segment"]]["min_score"] or \
                d["bureau"].get("bik_score") is None or not d["bureau"].get("available", True)
    # the fuzzer must actually reach the important paths, otherwise the test proves nothing
    for t in ("TR_002", "TR_004", "VEL_001", "DQ_005b", "TR_014", "TR_015", "TR_016", "TR_017"):
        assert seen_triggers[t] > 0, t
    for c in ("HS_003", "RS_003", "RS_002", "DQ_005", "BH_001", "HS_011", "HS_012"):
        assert seen_rejects[c] > 0, c


def test_outcome_counts_add_up():
    outcomes = Counter(r["outcome"] for _, r in POP)
    assert sum(outcomes.values()) == len(POP)
    stops = sum(1 for _, r in POP if r["decisive_code"])
    assert stops == outcomes["REJECT"] + outcomes["HOLD"] + outcomes["AUTO_CLOSE"]


# ------------------------------------------------------------------ routing report totals
@pytest.fixture(scope="module")
def routing():
    return R.run(400, 11)


def test_routing_totals(routing):
    n, first, final, triggers, segments, rejects, stp_by_seg, analyst_by_seg, faults = routing
    assert sum(first.values()) == n and sum(final.values()) == n
    assert final["MANUAL_REVIEW"] == sum(analyst_by_seg.values())
    assert sum(rejects.values()) == final["REJECT"]
    assert first["AUTO_CLOSE"] == final["AUTO_CLOSE"] == sum(v for (c, _), v in faults.items() if c == "DQ_005")
    assert sum(stp_by_seg.values()) == final["APPROVE"] + final["APPROVE_AFTER_OFFER"]
    assert sum(segments.values()) <= n
    # each analyst case carries at least one trigger; no trigger counted more often than analyst cases
    assert sum(triggers.values()) >= final["MANUAL_REVIEW"]
    assert all(v <= final["MANUAL_REVIEW"] for v in triggers.values())
    # first-pass counter-offers end as accepted (approve / manual) or declined
    assert first["COUNTER_OFFER"] == final["OFFER_DECLINED"] + final["APPROVE_AFTER_OFFER"] + \
        (final["MANUAL_REVIEW"] - first["MANUAL_REVIEW"]) + (final["REJECT"] - first["REJECT"])
    md = R.report(*routing, 11)
    head = re.search(r"Sent to an analyst\*\* \| \*\*([\d,]+)", md).group(1)
    assert int(head.replace(",", "")) == final["MANUAL_REVIEW"]
