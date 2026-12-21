"""Routing test: how many applications the policy decides alone and how many reach an analyst.

Builds a synthetic but realistic applicant population (bureau events, income mix, product mix,
BIK score correlated with the ML risk band), scores each case with the real XGBoost model and
runs the real policy engine (FULL evaluation). Counter-offers are assumed to be accepted by a share
of clients and are re-evaluated, exactly like the portal does.

Usage:  .venv/Scripts/python scripts/routing_test.py [N] [seed]
Output: console summary + docs/ROUTING_TEST.md
"""
import math
import random
import sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend import policy_config as C  # noqa: E402
from backend.identity import pesel_for_birth_date  # noqa: E402
from backend.registry import generate_nip  # noqa: E402
from backend.policy import evaluate, expected_income_window_end, SEGMENT_ORDER  # noqa: E402
from backend.simulation import feature_pool  # noqa: E402

TODAY = date(2026, 12, 21)
OFFER_ACCEPT_RATE = 0.6

# Incidence of events in an applicant population (per application)
EVENTS = {
    "arrears": 0.06, "chronic": 0.03, "collection": 0.02, "bankruptcy": 0.005, "big_krd": 0.04,
    "sanctions": 0.001, "pep": 0.005, "vpn": 0.01, "geo": 0.015, "mismatch": 0.01, "no_residency": 0.005,
    "tenure_short": 0.04, "tenure_too_short": 0.02, "cash_salary": 0.03, "velocity": 0.04,
    "thin_file": 0.07, "bureau_down": 0.02, "missing_consent": 0.01,
    # behavioural patterns on the account (AIS, 90 days) and employer register status
    "gambling": 0.03, "crypto": 0.015, "trading": 0.015, "payday_some": 0.04, "payday_excess": 0.015,
    "new_credit": 0.04, "short_history": 0.01, "employer_unknown": 0.01, "employer_closed": 0.005,
}
SOURCES = [("UOP", 62), ("MANDATE", 8), ("JDG", 10), ("COMPANY", 3), ("PENSION", 10), ("RENTAL", 2),
           ("ALIMONY", 1), ("BENEFIT_800", 1), ("FOREIGN", 3)]
PRODUCTS = [("CASH_LOAN", 60), ("CONSOLIDATION", 8), ("OVERDRAFT", 8), ("CREDIT_CARD", 10),
            ("INSTALMENT_0", 9), ("BNPL", 5)]
BANDS = "ABCDEF"
BAND_CUTS = [0.25, 0.60, 0.78, 0.88, 0.95]   # cumulative share of model bands A..E (rest F)


def wchoice(rng, items):
    tot = sum(w for _, w in items)
    x = rng.uniform(0, tot)
    for k, w in items:
        x -= w
        if x <= 0:
            return k
    return items[-1][0]


def pd_pool():
    """Model PD for every pooled real feature vector, per band."""
    from backend.main import score_features  # loads the model once
    out = {}
    for band, rows in feature_pool().items():
        out[band] = [score_features(r["features"])["pd_score"] for r in rows]
    return out


def make_case(rng, pds):
    ev = {k: rng.random() < p for k, p in EVENTS.items()}
    z = rng.gauss(0, 1)                                  # latent credit quality (higher = better)
    q = 0.5 * (1 + math.erf(-(z + rng.gauss(0, 0.6)) / math.sqrt(2) / 1.17))
    band = BANDS[sum(q > c for c in BAND_CUTS)]
    pd_ml = rng.choice(pds[band])
    bik = int(round(min(565, max(340, 505 + 42 * z + rng.gauss(0, 15)))))

    age = rng.randint(20, 68)
    birth = date(TODAY.year - age, rng.randint(1, 12), rng.randint(1, 28))
    pesel = pesel_for_birth_date(birth, rng)
    sex = "F" if int(pesel[9]) % 2 == 0 else "M"
    src = wchoice(rng, SOURCES)
    if age >= 60 and rng.random() < 0.6:
        src = "PENSION"
    income = round(min(40_000, max(2_200, rng.lognormvariate(math.log(6_000), 0.45))), -1)
    if src == "PENSION":
        income = round(min(income, rng.uniform(2_200, 5_500)), -1)
    tenure = rng.randint(12, 180) if src != "JDG" else rng.randint(14, 180)
    if ev["tenure_short"] and src not in ("JDG", "PENSION"):
        tenure = rng.randint(3, 5)
    if ev["tenure_too_short"] and src != "PENSION":
        tenure = rng.randint(0, 2)

    ptype = wchoice(rng, PRODUCTS)
    label, pmin, pmax, tmin, tmax, apr, _ = C.PRODUCTS[ptype]
    if ptype in ("CASH_LOAN", "CONSOLIDATION"):
        amount = round(min(pmax, max(pmin, rng.lognormvariate(math.log(25_000), 0.8))), -3)
        term = min(tmax, max(tmin, int(round(amount / 1_000 * 1.5 + rng.randint(12, 36)) // 6 * 6)))
    elif apr is None:
        amount, term = rng.choice([2_000, 5_000, 10_000, 15_000, 20_000]), 12
    elif ptype == "INSTALMENT_0":
        amount, term = rng.choice([1_500, 3_000, 6_000, 10_000]), rng.choice([10, 20, 30])
    else:
        amount, term = rng.choice([300, 800, 1_500, 2_500]), rng.choice([1, 3])
    amount = min(max(amount, pmin), pmax)

    loans = []
    for _ in range(rng.choice([0, 0, 1, 1, 1, 2])):
        bal = round(income * rng.choice([0.5, 1, 2, 3, 5]), -2)   # debt scales with income
        loans.append({"balance": bal, "instalment": round(bal / rng.choice([24, 48, 72]) * 1.08, 2),
                      "consolidate": ptype == "CONSOLIDATION"})
    if ptype == "CONSOLIDATION" and not loans:
        loans = [{"balance": amount * 0.8, "instalment": amount * 0.8 / 48 * 1.1, "consolidate": True}]
    adults = rng.choice([1, 1, 2, 2, 2]) if src != "PENSION" else 1
    children = rng.choice([0, 0, 0, 1, 1, 2, 3]) if age < 55 else 0
    declared = income
    verified = income * (0.6 if ev["mismatch"] else rng.uniform(0.93, 1.0))

    consents = {c: True for c in C.REQUIRED_CONSENTS}
    if ev["missing_consent"]:
        consents["BIK"] = False
    d = {
        "applicant": {"pesel": pesel, "id_number": "ABA300000", "first_name": "Sample", "last_name": "Client",
                      "sex": sex, "birth_date": birth.isoformat(), "email": "s@example.com", "phone": "500000000",
                      "residency": "NONE" if ev["no_residency"] else "PL",
                      "geo_country": "DE" if ev["geo"] else "PL", "vpn": ev["vpn"], "pep": ev["pep"],
                      "sanctions_hit": ev["sanctions"], "adults": adults, "children": children,
                      "housing": (hs := rng.choice(["OWN", "OWN", "FAMILY", "RENT"])),
                      "rent": round(min(3_500, max(900, income * rng.uniform(0.2, 0.35))), -2) if hs == "RENT" else None,
                      "household_cost": round(income * rng.uniform(0.15, 0.40), -2),
                      "declared_limits": 0,
                      "declared_instalments": round(sum(l["instalment"] for l in loans) * rng.uniform(0.9, 1.05), 2)},
        "consents": consents,
        "product": {"type": ptype, "amount": amount, "term_months": term},
        "income": {"source": src, "declared_net": declared, "verified_net": round(verified, 2),
                   "paid_to_account": not (ev["cash_salary"] and src == "UOP"), "tenure_months": tenure,
                   "window_end": expected_income_window_end(TODAY), "ais_ok": True,
                   "history_months": 3 if ev["short_history"] else 6},
        "bureau": {"available": not ev["bureau_down"], "report_type": "CONSENT", "report_age_days": 0,
                   "failed_sources": [rng.choice(C.BUREAU_SOURCES)] if ev["bureau_down"] else [],
                   "bik_score": None if ev["thin_file"] else bik,
                   "arrears_7d": 0, "arrears_30d": 300 if ev["arrears"] else 0,
                   "chronic_arrears_36m": ev["chronic"], "collection_12m": ev["collection"],
                   "bankruptcy_60m": ev["bankruptcy"], "big_krd_amount": 650 if ev["big_krd"] else 0,
                   "big_krd_days_since": 120, "loans": [] if ev["thin_file"] else loans,
                   "revolving_limits": rng.choice([[], [], [3_000], [5_000, 2_000], [10_000]])},
        "employer": ({"name": "Sample Employer Sp. z o.o.", "nip": generate_nip(rng),
                      "registry": {"status": "NOT_FOUND" if ev["employer_unknown"] else
                                   ("CLOSED" if ev["employer_closed"] else "ACTIVE"), "register": "KRS"}}
                     if src in C.EMPLOYER_REQUIRED_SOURCES else None),
        "behaviour": {"gambling_tx": 12 if ev["gambling"] else 0, "gambling_share": 0.1 if ev["gambling"] else 0.0,
                      "crypto_share": 0.3 if ev["crypto"] else 0.0, "investment_tx": 15 if ev["trading"] else 1,
                      "new_credit": 3 if ev["new_credit"] else rng.choice([0, 0, 1]),
                      "payday_loans": 4 if ev["payday_excess"] else (1 if ev["payday_some"] else 0)},
        "fraud": {},
        "history": {"applications_30d": 3 if ev["velocity"] else rng.choice([0, 0, 1]), "approvals_30d": 0, "past": []},
        "flags": {},
        "pd": pd_ml,
    }
    return d


def run(n=2000, seed=42):
    rng = random.Random(seed)
    pds = pd_pool()
    first, final, triggers, segments, rejects = Counter(), Counter(), Counter(), Counter(), Counter()
    stp_by_seg, analyst_by_seg = Counter(), Counter()
    faults = Counter()   # (code, source)
    for _ in range(n):
        d = make_case(rng, pds)
        r = evaluate(d, "FULL", TODAY)
        first[r["outcome"]] += 1
        for x in r["rules"]:
            if x["code"] in ("DQ_005", "DQ_005b"):
                faults[(x["code"], ", ".join(d["bureau"]["failed_sources"]))] += 1
        seg = r.get("segment")
        if seg:
            segments[seg] += 1
        out = r["outcome"]
        if out == "COUNTER_OFFER":
            if rng.random() < OFFER_ACCEPT_RATE:
                o = r["affordability"]["offer"]
                d["product"]["amount"], d["product"]["term_months"] = o["amount"], o["term"]
                r = evaluate(d, "FULL", TODAY)
                out = "MANUAL_REVIEW" if r["outcome"] == "COUNTER_OFFER" else r["outcome"]
                out = {"APPROVE": "APPROVE_AFTER_OFFER"}.get(out, out)
            else:
                out = "OFFER_DECLINED"
        final[out] += 1
        if out == "MANUAL_REVIEW":
            for t in r["trigger_codes"]:
                triggers[t] += 1
            analyst_by_seg[seg or "-"] += 1
        if out in ("APPROVE", "APPROVE_AFTER_OFFER"):
            stp_by_seg[seg] += 1
        if out == "REJECT":
            rejects[r["decisive_code"]] += 1
    return n, first, final, triggers, segments, rejects, stp_by_seg, analyst_by_seg, faults


def pct(x, n):
    return f"{100 * x / n:.1f} %"


def report(n, first, final, triggers, segments, rejects, stp_by_seg, analyst_by_seg, faults, seed):
    analyst = final["MANUAL_REVIEW"]
    auto = n - analyst
    lines = [
        "# Routing test — share of applications reaching an analyst", "",
        f"Policy `{C.POLICY_VERSION}` · {n:,} synthetic applications · seed {seed} · generated by `scripts/routing_test.py`.",
        "Real ML model and real policy engine; the population (bureau events, income and product mix) is synthetic.",
        f"Counter-offers: {int(OFFER_ACCEPT_RATE * 100)} % of clients assumed to accept; accepted offers are re-evaluated.", "",
        "## Headline", "",
        "| Metric | Value |", "|---|---|",
        f"| **Decided without an analyst** | **{auto:,} ({pct(auto, n)})** |",
        f"| **Sent to an analyst** | **{analyst:,} ({pct(analyst, n)})** |",
        f"| Approved straight-through (incl. accepted counter-offers) | {final['APPROVE'] + final['APPROVE_AFTER_OFFER']:,} ({pct(final['APPROVE'] + final['APPROVE_AFTER_OFFER'], n)}) |",
        f"| Rejected automatically | {final['REJECT']:,} ({pct(final['REJECT'], n)}) |", "",
        "## First engine outcome", "", "| Outcome | Count | Share |", "|---|---|---|",
    ]
    lines += [f"| {k} | {v:,} | {pct(v, n)} |" for k, v in first.most_common()]
    lines += ["", "## Final outcome (after client response to counter-offers)", "", "| Outcome | Count | Share |", "|---|---|---|"]
    lines += [f"| {k} | {v:,} | {pct(v, n)} |" for k, v in final.most_common()]
    lines += ["", "## Why cases go to an analyst (a case may carry several triggers)", "",
              "| Trigger | Meaning | Cases | Share of analyst cases |", "|---|---|---|---|"]
    lines += [f"| {k} | {C.TRIGGERS.get(k, k)} | {v:,} | {pct(v, max(analyst, 1))} |" for k, v in triggers.most_common()]
    lines += ["", "## Segments (cases that reached scoring)", "", "| Segment | Cases | Auto-approved | To analyst |", "|---|---|---|---|"]
    lines += [f"| {C.SEGMENT_LABELS[s]} | {segments[s]:,} | {stp_by_seg[s]:,} | {analyst_by_seg[s]:,} |" for s in SEGMENT_ORDER]
    lines += ["", "## Automatic rejections by code", "", "| Code | Count | Share of all applications |", "|---|---|---|"]
    lines += [f"| {k} | {v:,} | {pct(v, n)} |" for k, v in rejects.most_common()]
    lines += ["", f"## Technical faults by bureau (boundary {C.SMALL_AMOUNT_MAX:,} PLN)", "",
              f"DQ_005 = amount <= {C.SMALL_AMOUNT_MAX:,} PLN, AUTO_CLOSE (client retries tomorrow); "
              f"DQ_005b = amount above, MANUAL REVIEW (analyst queries the bureau). Test environment: outages are simulated events (2 % of applications), no bureau is queried for real.", "",
              "| Bureau | DQ_005 auto-close | DQ_005b manual | Total |", "|---|---|---|---|"]
    for src in C.BUREAU_SOURCES:
        a, b = faults[("DQ_005", src)], faults[("DQ_005b", src)]
        lines.append(f"| {src} | {a:,} | {b:,} | {a + b:,} |")
    lines.append(f"| **All** | **{sum(v for (c, _), v in faults.items() if c == 'DQ_005'):,}** | "
                 f"**{sum(v for (c, _), v in faults.items() if c == 'DQ_005b'):,}** | **{sum(faults.values()):,}** |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 2000
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 42
    res = run(n, seed)
    md = report(*res, seed)
    (ROOT / "docs" / "ROUTING_TEST.md").write_text(md, encoding="utf-8")
    print(md)
