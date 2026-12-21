"""Retail credit policy engine (Layers 0-4). Parameters: backend/policy_config.py. Spec: docs/POLICY.md.

The engine is a pure function of the application dossier: no DB access, no ML calls.
Input dossier (dict):
  applicant: pesel, first_name, last_name, sex ('F'/'M'), birth_date ('YYYY-MM-DD'), email, phone,
             residency ('PL'|'EU'|'PERMIT'|'NONE'), geo_country, vpn, pep, sanctions_hit, pesel_reserved,
             adults (household adults incl. applicant), children, household_cost (declared, optional)
  consents: {GDPR: bool, ...}
  product: type, amount, term_months
  income: source, declared_net, verified_net (None before documents), paid_to_account, tenure_months,
          window_end ('YYYY-MM', last month covered), ais_ok
  bureau: available, report_type ('CONSENT'|'AFTER_REJECTION'), report_age_days, bik_score (None = thin file),
          arrears_7d, arrears_30d, chronic_arrears_36m, collection_12m, debt_sale_36m, litigation_36m,
          bankruptcy_60m, big_krd_amount, big_krd_days_since,
          loans: [{balance, instalment, consolidate}], revolving_limits: [limit, ...]
  fraud: doc_tampering
  history: applications_30d, approvals_30d, past: [{type: TECH|HARD_STOP|ANALYST_REJECT|APPROVED, date}]
  flags: blacklisted, bypass
  pd: model probability of default
"""
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from backend import policy_config as C

# --------------------------------------------------------------------------------------
# Documents (used by the documents module)
# --------------------------------------------------------------------------------------
DOCUMENT_TYPES: Dict[str, str] = {
    "PROOF_OF_INCOME": "Proof of income (employer certificate / payslips)",
    "BANK_STATEMENT": "Bank statements (6 months)",
    "EMPLOYMENT_CONTRACT": "Employment / mandate contract",
    "ZUS_CERTIFICATE": "ZUS certificate (social insurance history)",
    "TAX_RETURN": "Annual tax return (PIT) / revenue ledger (KPiR)",
    "BUSINESS_REGISTRY_EXTRACT": "Business registry extract (CEIDG)",
    "COMPANY_REGISTRY_EXTRACT": "Company registry extract (KRS)",
    "FINANCIAL_STATEMENTS": "Company financial statements (balance sheet, P&L)",
    "RENTAL_AGREEMENT": "Rental agreement",
    "COURT_DECISION": "Court decision / settlement (alimony)",
    "BENEFIT_DECISION": "Benefit decision (800+)",
    "PENSION_DECISION": "Pension decision (ZUS / KRUS)",
    "DEBT_STATEMENT": "Statement of debts to consolidate",
    "OTHER": "Other supporting document",
}

EMPLOYMENT_TYPES: Dict[str, str] = {k: v[0] for k, v in C.INCOME_SOURCES.items()}

REQUIRED_DOCUMENTS: Dict[str, List[str]] = {
    "UOP": ["EMPLOYMENT_CONTRACT", "PROOF_OF_INCOME", "BANK_STATEMENT"],
    "MANDATE": ["EMPLOYMENT_CONTRACT", "BANK_STATEMENT"],
    "JDG": ["TAX_RETURN", "BUSINESS_REGISTRY_EXTRACT", "BANK_STATEMENT"],
    "COMPANY": ["FINANCIAL_STATEMENTS", "COMPANY_REGISTRY_EXTRACT", "BANK_STATEMENT"],
    "RENTAL": ["RENTAL_AGREEMENT", "BANK_STATEMENT"],
    "ALIMONY": ["COURT_DECISION", "BANK_STATEMENT"],
    "BENEFIT_800": ["BENEFIT_DECISION", "BANK_STATEMENT"],
    "FOREIGN": ["PROOF_OF_INCOME", "BANK_STATEMENT"],
    "PENSION": ["PENSION_DECISION", "BANK_STATEMENT"],
}


def required_documents(employment_type: str) -> List[str]:
    return list(REQUIRED_DOCUMENTS.get((employment_type or "").upper(), []))


def required_documents_for(dossier: Dict[str, Any]) -> List[str]:
    """Document set for a concrete application (income source + product + special cases)."""
    inc = dossier.get("income", {})
    src = (inc.get("source") or "").upper()
    docs = required_documents(src)
    if inc.get("ais_ok") and "BANK_STATEMENT" in docs:
        docs.remove("BANK_STATEMENT")  # PSD2/AIS replaces statements
    min_tenure = C.INCOME_SOURCES.get(src, ("", True, 6, True))[2]
    if src == "UOP" and not inc.get("paid_to_account", True):
        docs.append("ZUS_CERTIFICATE")
    elif C.REDUCED_TENURE_MIN <= (inc.get("tenure_months") or 0) < min_tenure:
        docs.append("ZUS_CERTIFICATE")
    if dossier.get("product", {}).get("type") == "CONSOLIDATION":
        docs.append("DEBT_STATEMENT")
    return list(dict.fromkeys(docs))


# --------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------
@dataclass
class Rule:
    layer: str
    code: str
    name: str
    result: str          # PASS | FAIL | TRIGGER | HOLD | INFO | SKIP
    detail: str = ""

    def as_dict(self):
        return self.__dict__.copy()


@dataclass
class Ctx:
    rules: List[Rule] = field(default_factory=list)
    triggers: List[str] = field(default_factory=list)
    exceptions: List[str] = field(default_factory=list)
    stop: Optional[Tuple[str, str, str]] = None   # (outcome, code, layer)

    def add(self, layer, code, name, result, detail=""):
        self.rules.append(Rule(layer, code, name, result, detail))
        if result == "TRIGGER" and code not in self.triggers:
            self.triggers.append(code)

    def fail(self, layer, code, name, detail, outcome="REJECT"):
        self.add(layer, code, name, "HOLD" if outcome == "HOLD" else "FAIL", detail)
        if self.stop is None:
            self.stop = (outcome, code, layer)


def _today(today: Optional[date]) -> date:
    return today or date.today()


def _age(birth: date, on: date) -> float:
    return (on - birth).days / 365.25


def expected_income_window_end(on: date) -> str:
    """Last month of the 6-month income window (cutoff day 9)."""
    back = 2 if on.day <= C.INCOME_WINDOW_CUTOFF_DAY else 1
    y, m = on.year, on.month - back
    while m <= 0:
        m += 12
        y -= 1
    return f"{y:04d}-{m:02d}"


def instalment(amount: float, term: int, apr: Optional[float]) -> float:
    if amount <= 0:
        return 0.0
    if apr is None:
        return amount * C.REVOLVING_INSTALMENT_RATE
    if apr == 0:
        return amount / max(term, 1)
    r = apr / 12
    return amount * r / (1 - (1 + r) ** -term)


def amount_for_instalment(inst: float, term: int, apr: Optional[float]) -> float:
    if inst <= 0:
        return 0.0
    if apr is None:
        return inst / C.REVOLVING_INSTALMENT_RATE
    if apr == 0:
        return inst * term
    r = apr / 12
    return inst * (1 - (1 + r) ** -term) / r


def dsti_limit(income: float) -> float:
    for upper, lim in C.DSTI_BANDS:
        if income < upper:
            return lim
    return C.DSTI_BANDS[-1][1]


def risk_grade(pd: Optional[float], bik: Optional[int]) -> Tuple[str, str, str]:
    pd_grade = "F"
    if pd is not None:
        for g, upper in C.PD_GRADE_UPPER:
            if pd < upper:
                pd_grade = g
                break
    else:
        pd_grade = "C"
    if bik is None:
        bik_grade = C.THIN_FILE_GRADE
    else:
        bik_grade = "F"
        for g, lower in C.BIK_GRADE_LOWER:
            if bik >= lower:
                bik_grade = g
                break
    final = max(pd_grade, bik_grade, key=C.GRADES.index)
    return final, pd_grade, bik_grade


def authority_for_amount(exposure: float) -> int:
    for lvl in sorted(C.AUTHORITY_LEVELS):
        if exposure <= C.AUTHORITY_LEVELS[lvl][1]:
            return lvl
    return 4


def _round_down(x: float, step: int = 100) -> int:
    return int(max(0, x) // step * step)


# --------------------------------------------------------------------------------------
# Layers
# --------------------------------------------------------------------------------------
def _layer0(d, ctx: Ctx, mode: str, on: date):
    L = "L0_DATA_QUALITY"
    a, p, inc = d.get("applicant", {}), d.get("product", {}), d.get("income", {})
    critical = {"pesel": a.get("pesel"), "first_name": a.get("first_name"), "last_name": a.get("last_name"),
                "sex": a.get("sex"), "birth_date": a.get("birth_date"), "email": a.get("email"),
                "phone": a.get("phone"), "id_number": a.get("id_number"), "product": p.get("type"),
                "amount": p.get("amount"), "term_months": p.get("term_months")}
    missing = [k for k, v in critical.items() if v in (None, "", 0)]
    consents = d.get("consents", {})
    missing_consents = [c for c in C.REQUIRED_CONSENTS if not consents.get(c)]
    if missing or missing_consents:
        ctx.fail(L, "DQ_001", "Critical fields & consents",
                 f"Missing: {', '.join(missing + ['consent ' + c for c in missing_consents])}", "HOLD")
        return
    ctx.add(L, "DQ_001", "Critical fields & consents", "PASS", "All critical fields and consents present")

    pesel = a["pesel"]
    from backend.identity import pesel_birth_date
    pb = pesel_birth_date(pesel) if len(pesel) == 11 else None
    sex_from_pesel = "F" if int(pesel[9]) % 2 == 0 else "M"
    if pb is None or pb.isoformat() != a["birth_date"] or sex_from_pesel != a["sex"]:
        ctx.fail(L, "DQ_002", "Identity consistency", "Birth date or sex does not match PESEL", "HOLD")
        return
    ctx.add(L, "DQ_002", "Identity consistency", "PASS", "Birth date and sex consistent with PESEL")

    if (a.get("geo_country") or "PL") != "PL":
        ctx.add(L, "DQ_003", "Geolocation", "TRIGGER", f"Applicant geolocated in {a.get('geo_country')}")
    else:
        ctx.add(L, "DQ_003", "Geolocation", "PASS", "Poland")

    b = d.get("bureau", {})
    if not b.get("available", True):
        if float(p["amount"]) <= C.SMALL_AMOUNT_MAX:
            ctx.fail(L, "DQ_005", "External databases", "Bureau error on a small amount - auto-close", "AUTO_CLOSE")
            return
        ctx.add(L, "DQ_005b", "External databases", "TRIGGER", "Bureau error on a larger amount - manual query")
    else:
        ttl = C.BIK_TTL_DAYS.get(b.get("report_type", "CONSENT"), 7)
        age = b.get("report_age_days", 0) or 0
        ctx.add(L, "DQ_TTL", "BIK report validity", "PASS" if age <= ttl else "INFO",
                f"Report {age} day(s) old (TTL {ttl}){'' if age <= ttl else ' - refreshed'}")

    if not inc.get("ais_ok", True):
        ctx.add(L, "DQ_006", "PSD2 / AIS", "INFO", "AIS download failed - bank statement upload required")
    if a.get("pesel_reserved"):
        ctx.add(L, "DQ_007", "PESEL reservation", "INFO", "PESEL reserved - must be lifted before signing")

    if mode == "FULL":
        exp = expected_income_window_end(on)
        if inc.get("window_end") and inc["window_end"] < exp:
            ctx.fail(L, "DQ_004", "Income window", f"Income data ends {inc['window_end']}, required up to {exp}", "HOLD")
            return
        ctx.add(L, "DQ_004", "Income window", "PASS", f"6 months up to {exp}")


def _layer1(d, ctx: Ctx, on: date):
    L = "L1_HARD_STOPS"
    a, p, inc, b = d["applicant"], d["product"], d.get("income", {}), d.get("bureau", {})
    birth = datetime.strptime(a["birth_date"], "%Y-%m-%d").date()
    age_now = _age(birth, on)
    age_end = age_now + int(p["term_months"]) / 12
    if age_now < C.MIN_AGE or age_end > C.MAX_AGE_AT_MATURITY:
        ctx.fail(L, "HS_001", "Age", f"Age {age_now:.1f} now, {age_end:.1f} at maturity")
        return
    ctx.add(L, "HS_001", "Age", "PASS", f"Age {age_now:.0f}, {age_end:.0f} at maturity")
    if age_end > C.OLDER_AGE_TRIGGER:
        ctx.add(L, "TR_007", "Age at maturity", "TRIGGER", f"{age_end:.1f} years at final instalment")

    if a.get("residency", "PL") not in C.ELIGIBLE_RESIDENCY:
        ctx.fail(L, "HS_002", "Residency", "No PL residency / valid residence document")
        return
    ctx.add(L, "HS_002", "Residency", "PASS", a.get("residency", "PL"))

    # cooling-off & blacklist
    flags = d.get("flags", {})
    if flags.get("blacklisted"):
        ctx.fail(L, "CP_005", "Blacklist", "Client permanently blacklisted")
        return
    type_code = {"TECH": "CP_001", "HARD_STOP": "CP_002", "ANALYST_REJECT": "CP_003", "APPROVED": "CP_004"}
    for ev in d.get("history", {}).get("past", []):
        code = type_code.get(ev.get("type"))
        if not code:
            continue
        until = datetime.strptime(ev["date"][:10], "%Y-%m-%d").date() + timedelta(days=C.COOLING_OFF_DAYS[code])
        if on < until:
            ctx.fail(L, code, "Cooling-off period", f"New application allowed from {until.isoformat()}")
            ctx.rules[-1].detail += f"|{until.isoformat()}"
            return
    ctx.add(L, "CP", "Cooling-off period", "PASS", "No active cooling-off")

    if b.get("available", True):
        checks = [
            ("HS_003", "BIK current arrears",
             (b.get("arrears_7d", 0) or 0) > C.ARREARS_7D_MAX or (b.get("arrears_30d", 0) or 0) > C.ARREARS_30D_MAX,
             f"7d: {b.get('arrears_7d', 0)} PLN, 30d: {b.get('arrears_30d', 0)} PLN"),
            ("HS_004", "BIK arrears history", bool(b.get("chronic_arrears_36m")), "Repeated arrears > 100 PLN in 36 months"),
            ("HS_005", "Collection & disputes",
             bool(b.get("collection_12m") or b.get("debt_sale_36m") or b.get("litigation_36m")),
             "Collection (12m) / debt sale or litigation (36m)"),
            ("HS_006", "Consumer bankruptcy", bool(b.get("bankruptcy_60m")), "Bankruptcy in the last 5 years"),
            ("HS_007", "BIG / KRD",
             (b.get("big_krd_amount", 0) or 0) > C.BIG_KRD_MAX or
             ((b.get("big_krd_amount", 0) or 0) > 0 and (b.get("big_krd_days_since") or 9999) <= C.BIG_KRD_RECENT_DAYS),
             f"Negative entry {b.get('big_krd_amount', 0)} PLN"),
        ]
        for code, name, failed, detail in checks:
            if failed:
                ctx.fail(L, code, name, detail)
                return
            ctx.add(L, code, name, "PASS", "Clean")
    else:
        ctx.add(L, "HS_003-007", "Bureau checks", "SKIP", "Bureau unavailable - manual query (DQ_005b)")

    if a.get("sanctions_hit"):
        ctx.fail(L, "HS_008", "Sanctions / AML", "Exclusion list hit")
        return
    ctx.add(L, "HS_008", "Sanctions / AML", "PASS", "No hit")
    if a.get("pep"):
        ctx.add(L, "RF_001", "PEP", "TRIGGER", "Politically exposed person")

    src = (inc.get("source") or "").upper()
    if src not in C.INCOME_SOURCES:
        ctx.fail(L, "HS_009", "Income source", f"Ineligible income source: {src or 'none'}")
        return
    label, account_only, min_tenure, reduced_ok = C.INCOME_SOURCES[src]
    paid_to_account = inc.get("paid_to_account", True)
    if account_only and not paid_to_account:
        ctx.fail(L, "HS_009", "Income source", f"{label}: income must be paid to a bank account")
        return
    ctx.add(L, "HS_009", "Income source", "PASS", label + ("" if paid_to_account else " (cash)"))
    if src == "UOP" and not paid_to_account:
        ctx.add(L, "TR_006", "Cash income", "TRIGGER", "Cash salary - ZUS + employer certificate required")

    tenure = inc.get("tenure_months") or 0
    if tenure >= min_tenure:
        ctx.add(L, "HS_010", "Tenure", "PASS", f"{tenure} months (min {min_tenure})")
    elif reduced_ok and tenure >= C.REDUCED_TENURE_MIN:
        ctx.add(L, "TR_001", "Tenure", "TRIGGER", f"{tenure} months (min {min_tenure}) - additional documents")
        ctx.exceptions.append("EX_01")
    else:
        ctx.fail(L, "HS_010", "Tenure", f"{tenure} months, minimum {min_tenure}")


def _layer2(d, ctx: Ctx, mode: str):
    L = "L2_FRAUD_VELOCITY"
    a, inc, h = d["applicant"], d.get("income", {}), d.get("history", {})
    if d.get("fraud", {}).get("doc_tampering"):
        ctx.fail(L, "FR_001", "Document tampering", "Manipulated document detected")
        return
    ctx.add(L, "FR_001", "Document tampering", "PASS", "No manipulation detected")
    if mode == "FULL" and inc.get("verified_net") is not None:
        declared, verified = float(inc.get("declared_net") or 0), float(inc["verified_net"])
        if verified <= 0 or declared > verified * (1 + C.INCOME_MISMATCH_FRAUD):
            ctx.fail(L, "FR_002", "Data consistency", f"Declared {declared:.0f} vs verified {verified:.0f} PLN")
            return
        ctx.add(L, "FR_002", "Data consistency", "PASS", f"Declared {declared:.0f} vs verified {verified:.0f} PLN")
    if a.get("vpn"):
        ctx.fail(L, "FR_003", "VPN / proxy", "Connection through VPN or proxy")
        return
    ctx.add(L, "FR_003", "VPN / proxy", "PASS", "Direct connection")
    if (h.get("applications_30d", 0) or 0) >= C.VELOCITY_MAX_APPS_30D or (h.get("approvals_30d", 0) or 0) >= C.VELOCITY_MAX_APPROVALS:
        ctx.add(L, "VEL_001", "Velocity", "TRIGGER",
                f"{h.get('applications_30d', 0)} applications / {h.get('approvals_30d', 0)} approvals in 30 days")
    else:
        ctx.add(L, "VEL_001", "Velocity", "PASS", f"{h.get('applications_30d', 0)} applications in 30 days")


def _grade(d, ctx: Ctx) -> str:
    L = "L3_RISK_AFFORDABILITY"
    b = d.get("bureau", {})
    bik = b.get("bik_score") if b.get("available", True) else None
    g, pdg, bg = risk_grade(d.get("pd"), bik)
    pd_txt = f"{d['pd'] * 100:.2f} %" if d.get("pd") is not None else "n/a"
    ctx.add(L, "GRADE", "Risk grade", "INFO",
            f"Grade {g} (model PD {pd_txt} -> {pdg}; BIK {bik if bik is not None else 'thin file'} -> {bg})")
    if g == "F":
        ctx.fail(L, "RS_002", "Risk grade", f"Grade F")
    elif d["product"]["type"] in C.PRODUCTS and g not in C.PRODUCTS[d["product"]["type"]][6]:
        ctx.fail(L, "RS_004", "Product eligibility", f"{d['product']['type']} not available for grade {g}")
    return g


def _affordability(d, ctx: Ctx, grade: str) -> Dict[str, Any]:
    L = "L3_RISK_AFFORDABILITY"
    p, inc, a, b = d["product"], d.get("income", {}), d["applicant"], d.get("bureau", {})
    ptype = p["type"]
    label, pmin, pmax, tmin, tmax, apr, _ = C.PRODUCTS[ptype]
    amount, term = float(p["amount"]), int(p["term_months"])
    if not (pmin <= amount <= pmax) or not (tmin <= term <= tmax):
        ctx.fail(L, "PR_001", "Product parameters", f"{label}: amount {pmin}-{pmax} PLN, term {tmin}-{tmax} months")
        return {}
    ctx.add(L, "PR_001", "Product parameters", "PASS", f"{label} {amount:,.0f} PLN / {term} m")

    income = float(inc.get("verified_net") if inc.get("verified_net") is not None else inc.get("declared_net") or 0)
    consolidating = ptype == "CONSOLIDATION"
    loans = b.get("loans", []) or []
    if consolidating and not any(l.get("consolidate") for l in loans):
        ctx.fail(L, "PR_001", "Product parameters", "Consolidation requires at least one debt to repay")
        return {}
    keep = [l for l in loans if not (consolidating and l.get("consolidate"))]
    limits = b.get("revolving_limits", []) or []
    existing_inst = sum(float(l.get("instalment", 0)) for l in keep) + C.REVOLVING_INSTALMENT_RATE * sum(limits)
    existing_exp = sum(float(l.get("balance", 0)) for l in keep) + sum(limits)

    standard_living = (C.LIVING_COST["applicant"] + C.LIVING_COST["adult"] * max(0, int(a.get("adults", 1)) - 1)
                       + C.LIVING_COST["child"] * int(a.get("children", 0)))
    living = max(standard_living, float(a.get("household_cost") or 0))
    lim = dsti_limit(income)
    cap_grade = "E" if grade == "E" else grade
    abs_cap, mult = C.GRADE_CAPS[cap_grade]
    cap = min(abs_cap, mult * income, C.BANK_MAX_EXPOSURE)

    def metrics(amt: float, t: int):
        inst = instalment(amt, t, apr)
        return {
            "instalment": round(inst, 2),
            "dsti": (existing_inst + inst) / income if income > 0 else 9.99,
            "exposure_after": existing_exp + amt,
            "disposable": income - living - existing_inst - inst,
        }

    def fits(m, dsti_extra=0.0, cap_extra=0.0, buffer=C.DISPOSABLE_BUFFER):
        return (m["dsti"] <= lim + dsti_extra + 1e-9
                and m["exposure_after"] <= min(cap * (1 + cap_extra), C.BANK_MAX_EXPOSURE) + 1e-6
                and m["disposable"] >= buffer)

    # max amount at a given term (standard rules)
    def max_amount(t: int) -> float:
        inst_room = min(lim * income - existing_inst, income - living - existing_inst - C.DISPOSABLE_BUFFER)
        by_afford = amount_for_instalment(inst_room, t, apr)
        return max(0.0, min(pmax, cap - existing_exp, by_afford))

    req = metrics(amount, term)
    max_at_max_term = _round_down(max_amount(tmax))
    info = {
        "product": ptype, "product_label": label, "requested_amount": amount, "requested_term": term,
        "apr": apr, "income_used": income, "income_verified": inc.get("verified_net") is not None,
        "dsti_limit": lim, "living_cost": living, "existing_instalments": round(existing_inst, 2),
        "existing_exposure": round(existing_exp, 2), "exposure_cap": round(cap, 2), "grade": grade,
        "requested": {k: round(v, 4) if isinstance(v, float) else v for k, v in req.items()},
        "max_amount": max_at_max_term,
    }
    ctx.add(L, "DSTI", "Affordability (DSTI)", "PASS" if req["dsti"] <= lim else "FAIL",
            f"DSTI {req['dsti'] * 100:.1f} % (limit {lim * 100:.0f} %), instalment {req['instalment']:,.0f} PLN")
    ctx.add(L, "EXPOSURE", "Exposure cap", "PASS" if req["exposure_after"] <= cap else "FAIL",
            f"Exposure after {req['exposure_after']:,.0f} PLN (cap {cap:,.0f} PLN, grade {grade})")
    ctx.add(L, "LIVING", "Cost of living", "PASS" if req["disposable"] >= C.DISPOSABLE_BUFFER else "FAIL",
            f"Disposable after instalments {req['disposable']:,.0f} PLN (living cost {living:,.0f} PLN)")

    if grade != "E" and fits(req):
        info["decision_basis"] = "REQUESTED_FITS"
        info["offer"] = {"amount": amount, "term": term, "instalment": req["instalment"]}
        return info

    # Grade E: exception route only for small amounts that are affordable
    if grade == "E":
        if amount <= C.GRADE_E_EXCEPTION_MAX and fits(req):
            ctx.add(L, "RS_001", "Risk grade E", "TRIGGER", "Grade E small amount - exception EX_02 required")
            if "TR_003" not in ctx.triggers:
                ctx.triggers.append("TR_003")
            ctx.exceptions.append("EX_02")
            info["decision_basis"] = "EXCEPTION_ROUTE"
            info["offer"] = {"amount": amount, "term": term, "instalment": req["instalment"]}
            return info
        ctx.fail(L, "RS_001", "Risk grade E", "Grade E above the exception amount or not affordable")
        return info

    # Counter-offer: same amount longer term, else max amount at max term
    offer = None
    for t in range(term + 1, tmax + 1):
        m = metrics(amount, t)
        if fits(m):
            offer = {"amount": amount, "term": t, "instalment": m["instalment"], "type": "LONGER_TERM"}
            break
    if offer is None and max_at_max_term >= pmin:
        m = metrics(max_at_max_term, tmax)
        offer = {"amount": float(max_at_max_term), "term": tmax, "instalment": m["instalment"], "type": "LOWER_AMOUNT"}

    # Exception route for the original request
    exc_needed = []
    if req["dsti"] > lim:
        exc_needed.append("EX_03" if req["dsti"] <= lim + C.DSTI_EXCEPTION_PP else None)
    if req["exposure_after"] > cap:
        exc_needed.append("EX_04" if req["exposure_after"] <= min(cap * (1 + C.EXPOSURE_EXCEPTION_PCT), C.BANK_MAX_EXPOSURE) else None)
    if req["disposable"] < C.DISPOSABLE_BUFFER:
        exc_needed.append("EX_05" if req["disposable"] >= 0 else None)
    exception_route = bool(exc_needed) and None not in exc_needed and amount <= pmax
    info["exception_route"] = sorted(set(e for e in exc_needed if e)) if exception_route else []

    if offer:
        info["decision_basis"] = "COUNTER_OFFER"
        info["offer"] = offer
        ctx.add(L, "OFFER", "Counter-offer", "INFO",
                f"{offer['amount']:,.0f} PLN / {offer['term']} m, instalment {offer['instalment']:,.0f} PLN")
        return info
    if exception_route:
        trig = {"EX_03": "TR_005", "EX_04": "TR_009", "EX_05": "TR_010"}
        for e in info["exception_route"]:
            ctx.add(L, trig[e], C.TRIGGERS[trig[e]], "TRIGGER", C.EXCEPTIONS[e][0])
            ctx.exceptions.append(e)
        info["decision_basis"] = "EXCEPTION_ROUTE"
        info["offer"] = {"amount": amount, "term": term, "instalment": req["instalment"]}
        return info
    ctx.fail(L, "RS_003", "Affordability", f"No affordable offer (max {max_at_max_term:,.0f} PLN)")
    return info


# --------------------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------------------
BYPASSABLE = {"RS_001", "RS_002", "RS_003", "RS_004", "HS_003", "HS_004", "HS_007", "HS_010"}


def evaluate(dossier: Dict[str, Any], mode: str = "FULL", today: Optional[date] = None) -> Dict[str, Any]:
    """mode: PRESCREEN (Layers 0-2 + grade) or FULL (all layers)."""
    on = _today(today)
    ctx = Ctx()
    grade = None
    offer_info: Dict[str, Any] = {}

    _layer0(dossier, ctx, mode, on)
    if ctx.stop is None:
        _layer1(dossier, ctx, on)
    if ctx.stop is None:
        _layer2(dossier, ctx, mode)
    if ctx.stop is None:
        grade = _grade(dossier, ctx)
    if ctx.stop is None and mode == "FULL":
        offer_info = _affordability(dossier, ctx, grade)

    amount = float(dossier.get("product", {}).get("amount") or 0)
    p = dossier.get("product", {})
    trig = ctx.triggers

    # Layer 4 routing
    L = "L4_ROUTING"
    bypass_applied = False
    if ctx.stop and ctx.stop[0] == "REJECT" and dossier.get("flags", {}).get("bypass") and ctx.stop[1] in BYPASSABLE:
        bypass_applied = True
        ctx.add(L, "TR_008", C.TRIGGERS["TR_008"], "TRIGGER", f"Would reject with {ctx.stop[1]}")
        stop_code = ctx.stop[1]
        ctx.stop = None
    else:
        stop_code = None

    if ctx.stop:
        outcome, code, layer = ctx.stop
    elif mode == "PRESCREEN":
        outcome, code, layer = "PASS", None, None
    else:
        basis = offer_info.get("decision_basis")
        if grade == "D" and "TR_003" not in trig:
            ctx.add(L, "TR_003", C.TRIGGERS["TR_003"], "TRIGGER", "Grade D")
        if grade == "C" and amount > C.GRADE_C_STP_MAX and "TR_003" not in trig:
            ctx.add(L, "TR_003", C.TRIGGERS["TR_003"], "TRIGGER", f"Grade C above {C.GRADE_C_STP_MAX:,} PLN")
        if amount > C.STP_MAX_AMOUNT:
            ctx.add(L, "TR_002", C.TRIGGERS["TR_002"], "TRIGGER", f"Amount above {C.STP_MAX_AMOUNT:,} PLN")
        thin = dossier.get("bureau", {}).get("bik_score") is None and dossier.get("bureau", {}).get("available", True)
        if thin and amount > C.THIN_FILE_TRIGGER_AMOUNT:
            ctx.add(L, "TR_004", C.TRIGGERS["TR_004"], "TRIGGER", f"No BIK history, amount above {C.THIN_FILE_TRIGGER_AMOUNT:,} PLN")
        if basis == "COUNTER_OFFER" and not bypass_applied:
            outcome = "COUNTER_OFFER"
        elif ctx.triggers or bypass_applied:
            outcome = "MANUAL_REVIEW"
        else:
            outcome = "APPROVE"
        code, layer = None, None

    # authority
    exposure_after = offer_info.get("requested", {}).get("exposure_after", amount)
    level = authority_for_amount(exposure_after)
    exc = list(dict.fromkeys(ctx.exceptions))
    for e in exc:
        level = max(level, C.EXCEPTIONS[e][1])
    if len(exc) > 2:
        exc.append("EX_06")
        level = 4
    if "RF_001" in ctx.triggers:
        level = max(level, 2)
    if bypass_applied:
        level = max(level, 3)

    reason_code = C.REASON_BY_CODE.get(code) if outcome in ("REJECT", "AUTO_CLOSE") else None
    client_message = None
    cooling_until = None
    if reason_code:
        client_message = C.REASON_MESSAGES[reason_code]
        if reason_code == "RJ_COOL":
            det = next((r.detail for r in ctx.rules if r.code == code), "")
            cooling_until = det.split("|")[-1] if "|" in det else None
            client_message = client_message.format(date=cooling_until or "the cooling-off period")
        if outcome == "REJECT":
            client_message += " " + C.AUTOMATED_DECISION_NOTE

    if layer is None and stop_code is None and outcome == "REJECT":
        layer = "L3"
    return {
        "policy_version": C.POLICY_VERSION,
        "mode": mode,
        "evaluated_on": on.isoformat(),
        "outcome": outcome,
        "decisive_code": code,
        "rejected_at_stage": layer if outcome in ("REJECT", "AUTO_CLOSE", "HOLD") else None,
        "bypass_applied": bypass_applied,
        "bypassed_code": stop_code,
        "risk_grade": grade,
        "trigger_codes": list(dict.fromkeys(ctx.triggers)),
        "trigger_labels": {t: C.TRIGGERS.get(t, t) for t in dict.fromkeys(ctx.triggers)},
        "exceptions_required": exc,
        "exception_labels": {e: C.EXCEPTIONS[e][0] for e in exc},
        "required_authority": level,
        "required_authority_label": C.AUTHORITY_LEVELS[level][0],
        "reason_code": reason_code,
        "client_message": client_message,
        "cooling_until": cooling_until,
        "affordability": offer_info,
        "rules": [r.as_dict() for r in ctx.rules],
    }


def is_hard_stop(result: Dict[str, Any]) -> bool:
    return result["outcome"] == "REJECT" and (result.get("rejected_at_stage") or "").startswith(("L1", "L2"))
