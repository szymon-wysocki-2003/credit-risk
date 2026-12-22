"""Fictional credit liabilities of a client (TEST DATA ONLY — nothing is queried from a real bureau).

One deterministic generator seeded by the PESEL feeds three consumers, so the numbers always agree:
  * the policy engine (bureau.loans / bureau.revolving_limits in the dossier),
  * the client portal (open debts only, for the consolidation choice),
  * the analyst case view (all debts + a BIK-style 5-year history with monthly payments and delays).

Rules are described in DANE.md. Reference date = first day of the current month, so a client's data is
identical on every refresh and in both views within a month.
"""
from __future__ import annotations

import json as _json
import random
from datetime import date
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from backend import policy_config as C
from backend.db import get_conn
from backend.identity import normalize_id_number, validate_id_number, validate_pesel, pesel_birth_date

HISTORY_MONTHS = 60
REVOLVING_RATE = 0.05          # monthly burden of a card / overdraft = 5 % of the limit (same as the policy)

TYPES = {
    #               label                  amount range (step)        term (months)        APR
    "CASH_LOAN": ("Cash loan",            (5_000, 60_000, 1_000),     (24, 96, 12),        (0.095, 0.144)),
    "CAR_LOAN":  ("Car loan",             (20_000, 120_000, 5_000),   (36, 84, 12),        (0.08, 0.12)),
    "MORTGAGE":  ("Mortgage",             (150_000, 600_000, 10_000), (240, 360, 60),      (0.065, 0.085)),
    "CREDIT_CARD": ("Credit card",        (2_000, 20_000, 1_000),     None,                (0.144, 0.144)),
    "OVERDRAFT": ("Overdraft (account limit)", (1_000, 10_000, 500),  None,                (0.12, 0.144)),
}
REVOLVING = ("CREDIT_CARD", "OVERDRAFT")
LENDERS = ["Test Bank A", "Test Bank B", "Test Bank C", "Test Auto Finance", "Test Mortgage Bank"]


def as_of() -> date:
    t = date.today()
    return date(t.year, t.month, 1)


def _add_months(d: date, m: int) -> date:
    y, mo = divmod(d.month - 1 + m, 12)
    return date(d.year + y, mo + 1, 1)


def _months_between(a: date, b: date) -> int:
    return (b.year - a.year) * 12 + b.month - a.month


def annuity(principal: float, term: int, apr: float) -> float:
    r = apr / 12
    return principal / term if r == 0 else principal * r / (1 - (1 + r) ** -term)


def _pick(rng: random.Random, lo: float, hi: float, step: float) -> float:
    return lo + step * rng.randint(0, int((hi - lo) // step))


def _instalment_loan(rng, kind, idx, ref, profile) -> Dict[str, Any]:
    label, (alo, ahi, ast), (tlo, thi, tst), (rlo, rhi) = TYPES[kind]
    amount = _pick(rng, alo, ahi, ast)
    term = int(_pick(rng, tlo, thi, tst))
    apr = round(rng.uniform(rlo, rhi), 4)
    # opened 1 .. (term + 30) months ago, but never more than 10 years back (mortgages: up to 10 years)
    age = min(rng.randint(2, min(term + 30, 120)), profile["adult_months"])   # never opened before 18
    birth = profile.get("birth")
    if kind == "MORTGAGE" and birth:
        age = min(age, max(1, profile["adult_months"] - 5 * 12))            # a mortgage from age 23
        opened = _add_months(ref, -age)
        to75 = _months_between(opened, date(birth.year + 75, birth.month, 1))
        term = max(60, min(term, to75 // 12 * 12))                          # repaid by age 75
    opened = _add_months(ref, -age)
    inst = round(annuity(amount, term, apr), 2)
    r = apr / 12
    # delinquency episode on this loan (months since opening), decided by the client's profile
    late = {}
    if profile["episodes"] and idx in profile["episodes"]:
        start = rng.randint(1, max(1, min(term, age) - 3))
        kind_ep = profile["episodes"][idx]
        if kind_ep == "minor":
            late[start] = ("LATE", rng.choice([5, 9, 14, 21, 26]))
        else:
            for j in range(rng.randint(1, 3)):
                late[start + j] = ("MISSED", 30 * (j + 1))
    balance, arrears, history, closed = amount, 0.0, [], None
    for k in range(1, min(term, age) + 1):                 # k-th month after opening
        month = _add_months(opened, k)
        due = inst if k < term else round(balance * (1 + r) - arrears, 2)   # last one settles the rest (arrears paid on top)
        status, dpd = late.get(k, ("OK", 0))
        if status == "MISSED":
            paid = 0.0
            arrears += due
        else:
            paid = round(due + arrears, 2)
            arrears = 0.0
        balance = max(0.0, round(balance * (1 + r) - paid, 2))
        if k == term or balance < 1:
            balance, closed = 0.0, month
        if _months_between(month, ref) <= HISTORY_MONTHS:
            history.append({"month": month.isoformat()[:7], "due": round(due, 2), "paid": paid,
                            "dpd": dpd, "status": status, "balance": balance})
        if closed:
            break
    remaining = 0 if closed else term - min(term, age)
    return {"id": f"L{idx + 1}", "type": kind, "label": label, "lender": LENDERS[4 if kind == "MORTGAGE" else 3 if kind == "CAR_LOAN" else idx % 3],
            "revolving": False, "secured": kind in ("MORTGAGE", "CAR_LOAN"),
            "opened": opened.isoformat()[:7], "closed": closed.isoformat()[:7] if closed else None,
            "status": "CLOSED" if closed else "OPEN", "original_amount": amount, "apr": apr,
            "term_months": term, "remaining_months": remaining, "instalment": 0.0 if closed else inst,
            "original_instalment": inst,
            "balance": 0.0 if closed else balance, "history": history,
            "max_dpd": max([h["dpd"] for h in history] or [0])}


def _revolving(rng, kind, idx, ref, profile) -> Dict[str, Any]:
    label, (alo, ahi, ast), _, (rlo, rhi) = TYPES[kind]
    limit = _pick(rng, alo, ahi, ast)
    age = min(rng.randint(6, 110), profile["adult_months"])                    # never opened before 18
    opened = _add_months(ref, -age)
    closed = _add_months(ref, -rng.randint(3, min(age - 1, 50))) if rng.random() < 0.2 else None
    use = rng.choice([0.0, 0.1, 0.3, 0.5, 0.8])
    late = {}
    if profile["episodes"] and idx in profile["episodes"]:
        late[rng.randint(1, max(1, min(age, HISTORY_MONTHS) - 2))] = ("LATE", rng.choice([6, 12, 25]))
    history = []
    first = max(1, age - HISTORY_MONTHS)
    end = _months_between(opened, closed) if closed else age
    for k in range(first, end + 1):
        month = _add_months(opened, k)
        bal = round(limit * max(0.0, min(1.0, use + rng.uniform(-0.1, 0.1))), 2) if use else 0.0
        due = round(max(bal * REVOLVING_RATE, min(bal, 50.0)), 2)
        status, dpd = late.get(age - k, ("OK", 0)) if bal else ("OK", 0)
        history.append({"month": month.isoformat()[:7], "due": due, "paid": due, "dpd": dpd,
                        "status": status, "balance": bal})
    balance = history[-1]["balance"] if history and not closed else 0.0
    return {"id": f"L{idx + 1}", "type": kind, "label": label, "lender": LENDERS[idx % 3],
            "revolving": True, "secured": False,
            "opened": opened.isoformat()[:7], "closed": closed.isoformat()[:7] if closed else None,
            "status": "CLOSED" if closed else "OPEN", "original_amount": limit, "limit": limit, "apr": rlo,
            "term_months": None, "remaining_months": None,
            "instalment": 0.0 if closed else round(limit * REVOLVING_RATE, 2),
            "balance": balance, "history": history, "max_dpd": max([h["dpd"] for h in history] or [0])}


def generate(pesel: str, ref: Optional[date] = None) -> Dict[str, Any]:
    """All liabilities of the client (open and closed in the last 5 years), deterministic per PESEL.
    ref = report month (default: current month); the case view passes the month of the application."""
    rng = random.Random("liabilities-" + pesel)
    ref = ref or as_of()
    n = rng.choices([0, 1, 2, 3, 4, 5], weights=[15, 25, 25, 18, 11, 6])[0]
    kinds = [rng.choices(list(TYPES), weights=[40, 14, 8, 24, 14])[0] for _ in range(n)]
    if kinds.count("MORTGAGE") > 1:
        kinds = [k for i, k in enumerate(kinds) if k != "MORTGAGE" or i == kinds.index("MORTGAGE")]
    p = rng.random()
    tier = "CLEAN" if p < 0.72 or not kinds else "MINOR" if p < 0.92 else "SERIOUS"
    episodes = {}
    if tier != "CLEAN":
        for i in rng.sample(range(len(kinds)), k=1 if tier == "SERIOUS" or len(kinds) == 1 else 2):
            episodes[i] = "minor" if tier == "MINOR" or kinds[i] in REVOLVING else "serious"
    birth = pesel_birth_date(pesel)
    adult = _months_between(_add_months(date(birth.year, birth.month, 1), 18 * 12), ref) if birth else 120
    if adult < 6:                       # not adult for long enough to hold any credit
        kinds, episodes = [], {}
    if adult < 5 * 12 + 6 or adult > 52 * 12:   # mortgages only for clients aged ~23.5 to ~70
        kinds = ["CASH_LOAN" if k == "MORTGAGE" else k for k in kinds]
    profile = {"tier": tier, "episodes": episodes, "adult_months": adult, "birth": birth}
    items = [(_revolving if k in REVOLVING else _instalment_loan)(rng, k, i, ref, profile) for i, k in enumerate(kinds)]
    items = [x for x in items if x["status"] == "OPEN" or (x["closed"] and _months_between(date.fromisoformat(x["closed"] + "-01"), ref) <= HISTORY_MONTHS)]
    worst = max([x["max_dpd"] for x in items] or [0])

    def worst_within(months: int) -> int:     # worst delay in the last `months` months before the report month
        return max([h["dpd"] for x in items for h in x["history"]
                    if h.get("dpd") and _months_between(date.fromisoformat(h["month"] + "-01"), ref) <= months] or [0])
    return {"test_data": True, "as_of": ref.isoformat(), "history_months": HISTORY_MONTHS,
            "payment_profile": "CLEAN" if worst == 0 else "MINOR_DELAYS" if worst < 30 else "SERIOUS_DELAYS",
            "worst_dpd_5y": worst, "worst_dpd_12m": worst_within(12), "worst_dpd_24m": worst_within(24), "items": items}


def open_debts(report: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [x for x in report["items"] if x["status"] == "OPEN"]


def _consolidable(x: Dict[str, Any]) -> bool:
    """A mortgage is secured on property; a card / limit with nothing used has nothing to repay."""
    return x["type"] != "MORTGAGE" and x["balance"] > 0


def client_view(report: Dict[str, Any]) -> List[Dict[str, Any]]:
    """What the client may see: open debts only, no history, no delays, no bureau data."""
    return [{"id": x["id"], "type": x["type"], "label": x["label"], "revolving": x["revolving"],
             "balance": x["balance"], "limit": x.get("limit"),
             # what the client really pays: for a card / limit the current minimum repayment, not the bank's 5 % of limit
             "instalment": (x["history"][-1]["due"] if x["history"] else 0.0) if x["revolving"] else x["instalment"],
             "remaining_months": x["remaining_months"], "term_months": x["term_months"],
             "can_consolidate": _consolidable(x)}
            for x in open_debts(report)]


def bureau_fields(report: Dict[str, Any], consolidate_ids: Optional[List[str]] = None) -> Dict[str, Any]:
    """Liabilities part of the bureau block used by the policy engine."""
    sel = {i for i in (consolidate_ids or []) if any(x["id"] == i and _consolidable(x) for x in open_debts(report))}
    loans = [{"id": x["id"], "type": x["type"], "balance": x["balance"], "instalment": x["instalment"],
              "secured": x["secured"], "consolidate": x["id"] in sel}
             for x in open_debts(report) if not x["revolving"]]
    # a card / overdraft chosen for consolidation is repaid and closed: its limit no longer counts
    limits = [x["limit"] for x in open_debts(report) if x["revolving"] and x["id"] not in sel]
    repaid_rev = [{"id": x["id"], "type": x["type"], "balance": x["balance"], "instalment": 0.0, "limit": x["limit"],
                   "secured": False, "consolidate": True, "revolving_closed": True}
                  for x in open_debts(report) if x["revolving"] and x["id"] in sel]
    return {"loans": loans + repaid_rev, "revolving_limits": limits}


# ---------------------------------------------------------------- API
router = APIRouter()


class LiabilityRequest(BaseModel):
    pesel: str
    id_number: str
    bik_consent: bool = False      # the bureau is queried only with the client's authorization


class ClientDebt(BaseModel):
    """Exactly what the client may see. The response model drops every other field
    (history, delays, lender, bureau score) even if the generator adds more later."""
    id: str
    type: str
    label: str
    revolving: bool
    balance: float
    instalment: float
    limit: Optional[float] = None
    remaining_months: Optional[int] = None
    term_months: Optional[int] = None
    can_consolidate: bool


class ClientLiabilities(BaseModel):
    test_data: bool
    as_of: str
    items: List[ClientDebt]


def _check_identity(pesel: str, id_number: str) -> None:
    """Same rule as a new application: a known PESEL or ID card must belong to the same client record."""
    from backend.documents import list_only_id
    with get_conn() as conn:
        by_pesel = conn.execute("SELECT id, id_number FROM clients WHERE pesel = ?", (pesel,)).fetchone()
        by_id = conn.execute("SELECT id FROM clients WHERE id_number = ?", (id_number,)).fetchone()
    if by_pesel and by_id is None and by_pesel["id_number"] == list_only_id(pesel):
        return                                   # put on a client list by PESEL alone, no ID card stored yet
    if (by_pesel or by_id) and not (by_pesel and by_id and by_pesel["id"] == by_id["id"]):
        raise HTTPException(status_code=409, detail="Identity conflict: PESEL and ID number do not match an existing client record.")


@router.post("/client/liabilities", tags=["client"], response_model=ClientLiabilities)
def client_liabilities(req: LiabilityRequest):
    """Open debts of the applicant for the consolidation choice (no history, no delays, no BIK data)."""
    if not validate_pesel(req.pesel) or not validate_id_number(normalize_id_number(req.id_number)):
        raise HTTPException(status_code=422, detail="Enter a valid PESEL and ID card number first.")
    if not req.bik_consent:
        raise HTTPException(status_code=403, detail="We need your authorization to check your current loans in BIK.")
    _check_identity(req.pesel, normalize_id_number(req.id_number))
    rep = generate(req.pesel)
    return {"test_data": True, "as_of": rep["as_of"], "items": client_view(rep)}


def _scenario_overrides(scenario) -> bool:
    from backend.simulation import SCENARIOS
    return bool(scenario) and bool(SCENARIOS.get(scenario, {}).get("bureau", {}).get("loans"))


def _differs(stored: List[Dict[str, Any]], rep: Dict[str, Any], scenario) -> bool:
    """True when the balances the engine stored differ from the regenerated report."""
    if _scenario_overrides(scenario):
        return False
    now = {x["id"]: x["balance"] for x in open_debts(rep)}
    return any(l.get("id") not in now or abs(float(l.get("balance", 0)) - now[l["id"]]) > 0.01 for l in stored if l.get("id") and not l.get("own_bank"))


@router.get("/decisions/{decision_id}/liabilities", tags=["analyst"])
def staff_liabilities(decision_id: int, x_user: Optional[str] = Header(None)):
    """All liabilities with the 5-year BIK-style history. Staff only (X-User must be a risk analyst / approver)."""
    if x_user not in C.USERS:
        raise HTTPException(status_code=403, detail="Staff only: send X-User of a risk analyst or approver.")
    with get_conn() as conn:
        row = conn.execute("SELECT application_json FROM decisions WHERE id = ?", (decision_id,)).fetchone()
    if not row or not row["application_json"]:
        raise HTTPException(status_code=404, detail=f"Application #{decision_id} not found")
    dossier = _json.loads(row["application_json"])
    pesel = dossier["applicant"]["pesel"]
    asof = dossier.get("bureau", {}).get("liabilities_as_of")
    rep = generate(pesel, date.fromisoformat(asof) if asof else None)     # as on the day of the application
    chosen = {l.get("id") for l in dossier.get("bureau", {}).get("loans", []) if l.get("consolidate")}
    for x in rep["items"]:
        x["consolidate"] = x["id"] in chosen
    p = dossier.get("product", {})
    sel = [x for x in rep["items"] if x["consolidate"]]
    rep["consolidation"] = {
        "requested": p.get("type") == "CONSOLIDATION", "chosen": len(sel),
        "balance": round(sum(x["balance"] for x in sel), 2),
        "instalment": round(sum(x["instalment"] or (x.get("limit") or 0) * REVOLVING_RATE for x in sel), 2),
        "scenario_override": _scenario_overrides(dossier.get("scenario")),
        # application made before this generator (or before a generator change): the engine saw other data
        "legacy": not asof or _differs(dossier.get("bureau", {}).get("loans", []), rep, dossier.get("scenario")),
    }
    if rep["consolidation"]["scenario_override"]:   # the sandbox scenario's own loans are what the engine repaid
        own = [l for l in dossier.get("bureau", {}).get("loans", []) if l.get("consolidate")]
        rep["consolidation"].update(chosen=len(own), balance=round(sum(float(l.get("balance", 0)) for l in own), 2),
                                    instalment=round(sum(float(l.get("instalment", 0)) for l in own), 2))
    return rep
