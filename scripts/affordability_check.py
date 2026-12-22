"""Independent check of the affordability calculation against the written policy (docs/POLICY.md, 3.5-3.7).

The figures below are copied from the policy text, not imported from the engine, and the formulas are written
again from the text. Random applications go through the engine (`backend.policy.evaluate`); every one that reaches
the affordability step is recalculated here and compared: instalment, DSTI, DTI, LTI, residual income, exposure,
the six AF checks, the maximum amount at the requested and the maximum term, and the counter-offer.

Usage:  .venv/Scripts/python scripts/affordability_check.py [count] [seed]
"""
import math
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from backend.policy import evaluate  # noqa: E402
from test_policy import TODAY, base  # noqa: E402

# ---- policy text, 3.5 ----
SEG = {  # max amount, max exposure, LTI, DTI, DSTI cap
    "SIGMA_HIGH": (250_000, 300_000, 1.5, 2.0, 0.60), "SIGMA_LOW": (200_000, 250_000, 1.4, 1.8, 0.60),
    "ALPHA_HIGH": (150_000, 180_000, 1.2, 1.5, 0.50), "ALPHA_LOW": (100_000, 120_000, 1.0, 1.3, 0.50),
    "BETA_HIGH": (50_000, 60_000, 0.8, 1.0, 0.40), "BETA_LOW": (25_000, 30_000, 0.5, 0.8, 0.40),
}
BANK_MAX = 300_000
PRODUCTS = {  # min, max, term min, term max, APR, assessment
    "CASH_LOAN": (1_000, 250_000, 6, 120, 0.144, "LOAN"), "CONSOLIDATION": (5_000, 250_000, 12, 120, 0.129, "LOAN"),
    "OVERDRAFT": (500, 30_000, 12, 12, None, "REVOLVING"), "CREDIT_CARD": (500, 50_000, 12, 12, None, "REVOLVING"),
    "INSTALMENT_0": (300, 30_000, 3, 36, 0.0, "INSTALMENT"), "BNPL": (50, 3_000, 1, 3, None, "REVOLVING"),
}
# ---- 3.6 ----
HAIRCUT = {"UOP": 1.0, "PENSION": 1.0, "MANDATE": 0.9, "JDG": 0.8, "COMPANY": 0.8, "FOREIGN": 0.8, "RENTAL": 0.7}


def dsti_band(ni_adj):
    return 0.40 if ni_adj < 3_000 else 0.50 if ni_adj < 6_000 else 0.60


def inst(a, n, apr, kind):
    if a <= 0:
        return 0.0
    if kind == "REVOLVING":
        return 0.05 * a
    if apr == 0:
        return a / n
    r = apr / 12
    return a * r / (1 - (1 + r) ** -n)


def pv(i, n, apr, kind):
    if i <= 0:
        return 0.0
    if kind == "REVOLVING":
        return i / 0.05
    if apr == 0:
        return i * n
    r = apr / 12
    return i * (1 - (1 + r) ** -n) / r


def recalc(d, seg):
    """Everything 3.6 / 3.7 says, from the dossier alone."""
    p, inc, a, b = d["product"], d["income"], d["applicant"], d["bureau"]
    pmin, pmax, tmin, tmax, apr, kind = PRODUCTS[p["type"]]
    A, n = float(p["amount"]), int(p["term_months"])
    max_amt, max_exp, lti_max, dti_max, dsti_cap = SEG[seg]
    ni = min(inc["verified_net"], inc["declared_net"]) if inc.get("verified_net") is not None else inc["declared_net"]
    ni_adj = ni * HAIRCUT[inc["source"]]
    kids = a["children"]
    lc = max(a["household_cost"], 1_500 + (1_100 + 300 * (kids - 1) if kids else 0)) + (a["rent"] or 0 if a["housing"] == "RENT" else 0)
    cons = p["type"] == "CONSOLIDATION"
    loans = b["loans"]
    kept = [l for l in loans if not (cons and l.get("consolidate"))]
    repaid = [l for l in loans if cons and l.get("consolidate")]
    closed = sum(l.get("limit") or 0 for l in repaid if l.get("revolving_closed"))
    decl_limits = max(0.0, a["declared_limits"] - closed)
    eds = max(sum(l["instalment"] for l in kept) + 0.05 * sum(b["revolving_limits"]),
              max(0.0, a["declared_instalments"] - sum(l["instalment"] for l in repaid)) + 0.05 * decl_limits)
    ed = sum(l["balance"] for l in kept if l.get("type") != "MORTGAGE") + max(sum(b["revolving_limits"]), decl_limits)
    buf = 300 + 100 * kids
    lim = min(dsti_band(ni_adj), dsti_cap)
    exp_cap = min(max_exp, BANK_MAX)
    lti_on = kind == "LOAN"

    def metrics(amt, t):
        i = inst(amt, t, apr, kind)
        return {"instalment": i, "dsti": (eds + i) / ni_adj, "dti": (ed + amt) / (12 * ni_adj), "lti": amt / (12 * ni_adj),
                "residual": ni_adj - lc - eds - i, "exposure": ed + amt}

    def ok(m, amt):
        return {"AF_001": m["dsti"] <= lim + 1e-9, "AF_002": m["dti"] <= dti_max + 1e-9,
                "AF_003": m["lti"] <= lti_max + 1e-9 if lti_on else True, "AF_004": m["residual"] >= buf - 1e-6,
                "AF_005": m["exposure"] <= exp_cap + 1e-6, "AF_006": amt <= max_amt + 1e-6}

    i_max = min(lim * ni_adj - eds, ni_adj - lc - eds - buf)

    def a_max(t):
        c = [pmax, max_amt, exp_cap - ed, dti_max * 12 * ni_adj - ed, pv(i_max, t, apr, kind)]
        if lti_on:
            c.append(lti_max * 12 * ni_adj)
        return int(round(max(0.0, min(c)), 2) // 100 * 100)   # to the grosz, then down to full 100 PLN

    m = metrics(A, n)
    checks = ok(m, A)
    out = {"m": m, "checks": checks, "max_req": a_max(n), "max_max": a_max(tmax), "lc": lc, "eds": eds, "ed": ed, "ni_adj": ni_adj, "lim": lim}
    if all(checks.values()):
        out["result"] = ("FITS", A, n)
        return out
    floor_amt = max(pmin, math.ceil(sum(l["balance"] for l in repaid)))
    for t in range(n + 1, tmax + 1):
        if all(ok(metrics(A, t), A).values()):
            out["result"] = ("LONGER_TERM", A, t)
            return out
    for t, mx in ((n, out["max_req"]), (tmax, out["max_max"])):
        if floor_amt <= mx < A:
            out["result"] = ("LOWER_AMOUNT", float(mx), t)
            return out
    out["result"] = ("RS_006" if 0 < out["max_max"] < pmin else "RS_003", None, None)
    return out


def random_dossier(rng):
    ptype = rng.choice(list(PRODUCTS))
    pmin, pmax, tmin, tmax, _, _ = PRODUCTS[ptype]
    amount = round(rng.uniform(pmin, min(pmax, rng.choice([pmax, 60_000, 20_000]))) / 50) * 50
    src = rng.choice(list(HAIRCUT))
    declared = rng.choice([2_200, 3_500, 4_800, 6_500, 9_000, 14_000, 25_000]) + rng.randint(0, 900)
    verified = declared * rng.choice([1.0, 1.0, 0.9, 0.75, 1.2])
    kids = rng.choice([0, 0, 1, 2, 3])
    housing = rng.choice(["OWN", "FAMILY", "RENT"])
    loans = []
    for k in range(rng.choice([0, 0, 1, 2, 3])):
        typ = rng.choice(["CASH_LOAN", "CASH_LOAN", "CAR_LOAN", "MORTGAGE", "CREDIT_CARD"])
        bal = rng.choice([3_000, 8_000, 20_000, 45_000]) if typ != "MORTGAGE" else 250_000
        loan = {"type": typ, "balance": float(bal), "instalment": float(round(bal / rng.choice([24, 36, 60]) if typ != "MORTGAGE" else 1_900))}
        if typ == "CREDIT_CARD":
            loan.update(limit=float(bal), revolving_closed=True)
        if ptype == "CONSOLIDATION" and typ != "MORTGAGE" and (k == 0 or rng.random() < 0.5):
            loan["consolidate"] = True
        loans.append(loan)
    if ptype == "CONSOLIDATION":
        if not any(l.get("consolidate") for l in loans):
            loans.append({"type": "CASH_LOAN", "balance": 12_000.0, "instalment": 400.0, "consolidate": True})
        amount = max(amount, math.ceil(sum(l["balance"] for l in loans if l.get("consolidate"))) + rng.choice([0, 0, 5_000]))
        amount = min(amount, pmax)
    limits = [float(x) for x in rng.choice([[], [], [5_000], [2_000, 10_000]])]
    over = {
        "product.type": ptype, "product.amount": amount, "product.term_months": rng.randint(tmin, tmax),
        "income.source": src, "income.declared_net": float(declared), "income.verified_net": float(round(verified)),
        "income.tenure_months": 48,
        "applicant.children": kids, "applicant.housing": housing, "applicant.rent": float(rng.choice([1_200, 2_500])) if housing == "RENT" else None,
        "applicant.household_cost": float(rng.choice([800, 1_500, 2_500, 4_000])),
        "applicant.declared_instalments": float(sum(l["instalment"] for l in loans) * rng.choice([1.0, 1.0, 0.5, 1.3])),
        "applicant.declared_limits": float(sum(limits) * rng.choice([1.0, 0.0, 2.0])),
        "bureau.loans": loans, "bureau.revolving_limits": limits,
        "bureau.bik_score": rng.randint(480, 600), "pd": rng.choice([0.005, 0.01, 0.02, 0.04, 0.08]),
    }
    return base(**over)


def main():
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 20_000
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 7
    rng = random.Random(seed)
    checked, diffs, outcomes = 0, [], {}
    for _ in range(count):
        d = random_dossier(rng)
        r = evaluate(d, "FULL", TODAY)
        info, seg = r.get("affordability") or {}, r.get("segment")
        if not info or seg not in SEG or "requested" not in info:
            continue
        checked += 1
        x = recalc(d, seg)
        req, m = info["requested"], x["m"]
        problems = []
        for key, mine, tol in (("instalment", m["instalment"], 0.01), ("dsti", m["dsti"], 1e-4), ("dti", m["dti"], 1e-4),
                               ("lti", m["lti"], 1e-4), ("disposable", m["residual"], 0.01), ("exposure_after", m["exposure"], 0.01)):
            if abs(req[key] - mine) > tol:
                problems.append(f"{key}: engine {req[key]} vs policy {mine:.4f}")
        if info["max_amount_requested_term"] != x["max_req"]:
            problems.append(f"max at requested term: engine {info['max_amount_requested_term']} vs policy {x['max_req']}")
        if info["max_amount"] != x["max_max"]:
            problems.append(f"max at max term: engine {info['max_amount']} vs policy {x['max_max']}")
        engine_af = {rule["code"]: rule["result"] == "PASS" for rule in r["rules"] if rule["code"].startswith("AF_")}
        if engine_af != x["checks"]:
            problems.append(f"AF checks: engine {engine_af} vs policy {x['checks']}")
        basis = info.get("decision_basis")
        offer = info.get("offer") or {}
        kind, amt, term = x["result"]
        if kind == "FITS":
            mine_ok = basis == "REQUESTED_FITS"
        elif kind in ("LONGER_TERM", "LOWER_AMOUNT"):
            mine_ok = basis == "COUNTER_OFFER" and offer.get("type") == kind and offer.get("amount") == amt and offer.get("term") == term
        else:
            mine_ok = basis is None and any(rule["code"] == kind and rule["result"] == "FAIL" for rule in r["rules"])
        if not mine_ok:
            problems.append(f"result: engine {basis} {offer} vs policy {x['result']}")
        outcomes[kind] = outcomes.get(kind, 0) + 1
        if problems:
            diffs.append((d["product"], seg, problems))

    print(f"{count} random applications, {checked} reached the affordability step")
    print("results:", dict(sorted(outcomes.items())))
    print(f"differences between the engine and the policy text: {len(diffs)}")
    for prod, seg, probs in diffs[:15]:
        print(" ", prod, seg)
        for p in probs:
            print("     ", p)
    return 1 if diffs else 0


if __name__ == "__main__":
    raise SystemExit(main())
