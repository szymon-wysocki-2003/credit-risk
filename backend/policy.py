"""Retail credit policy engine (Layers 0-4). Parameters: backend/policy_config.py. Spec: docs/POLICY.md.

The engine is a pure function of the application dossier: no DB access, no ML calls.
Input dossier (dict):
  applicant: pesel, first_name, last_name, sex ('F'/'M'), birth_date ('YYYY-MM-DD'), email, phone,
             residency ('PL'|'EU'|'PERMIT'|'NONE'), geo_country, vpn, pep, sanctions_hit, pesel_reserved,
             adults (household adults incl. applicant), children, household_cost (declared monthly costs, required),
             housing (OWN|FAMILY|RENT), rent (declared monthly rent, required for RENT),
             declared_instalments (monthly instalments of current loans, without cards / overdrafts),
             declared_limits (credit card and overdraft limits held - revolving products only)
  consents: {GDPR: bool, ...}
  product: type, amount, term_months
  income: source, declared_net, verified_net (None before documents), paid_to_account, tenure_months,
          window_end ('YYYY-MM', last month covered), ais_ok
  bureau: available, report_type ('CONSENT'|'AFTER_REJECTION'), report_age_days, bik_score (None = thin file),
          arrears_7d, arrears_30d, chronic_arrears_36m, collection_12m, debt_sale_36m, litigation_36m,
          bankruptcy_60m, big_krd_amount, big_krd_days_since,
          loans: [{balance, instalment, consolidate}], revolving_limits: [limit, ...]
  employer: name, nip, registry: {status ACTIVE|SUSPENDED|CLOSED|NOT_FOUND|UNAVAILABLE, register, regon, ...}
  behaviour (FULL, from AIS / statements, last 90 days): gambling_share, gambling_tx, crypto_share, investment_tx,
             new_credit, payday_loans; income.history_months = months of verified income on the account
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
    "FOREIGN": ["PROOF_OF_INCOME", "BANK_STATEMENT"],
    "PENSION": ["PENSION_DECISION", "BANK_STATEMENT"],
}



def child_cost(children: int) -> float:
    """Minimum living cost for dependent children: first child 1,100 PLN, each next child 300 PLN."""
    return 0 if children <= 0 else C.LIVING_COST["first_child"] + C.LIVING_COST["next_child"] * (children - 1)

def required_documents(employment_type: str) -> List[str]:
    return list(REQUIRED_DOCUMENTS.get((employment_type or "").upper(), []))


def required_documents_for(dossier: Dict[str, Any]) -> List[str]:
    """Document set for a concrete application (income source + product + special cases)."""
    inc = dossier.get("income", {})
    src = (inc.get("source") or "").upper()
    docs = required_documents(src)
    if inc.get("paid_to_account", True):
        # Income paid to the account is verified on the account history itself: PSD2/AIS needs no documents,
        # and without AIS the bank statements alone do the same job (no contract or payslips on top).
        docs = [] if inc.get("ais_ok") else ["BANK_STATEMENT"]
    elif inc.get("ais_ok"):
        # Income not paid to the account cannot be seen there, so its documents stay (statements still go).
        docs = [x for x in docs if x != "BANK_STATEMENT"]
    if src == "UOP" and not inc.get("paid_to_account", True):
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


def _add_years(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:            # 29 Feb -> 28 Feb
        return d.replace(year=d.year + years, day=28)


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    for day in (d.day, 30, 29, 28):
        try:
            return date(y, m, min(d.day, day))
        except ValueError:
            continue
    return date(y, m, 28)


def _age(birth: date, on: date) -> float:
    """Calendar age: full years + fraction of the current year (birthday-exact)."""
    years = on.year - birth.year - ((on.month, on.day) < (birth.month, birth.day))
    last = _add_years(birth, years)
    nxt = _add_years(birth, years + 1)
    return years + (on - last).days / max(1, (nxt - last).days)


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


import math

_BIK_LOGIT_MIN = math.log(C.BIK_PD_AT_MIN / (1 - C.BIK_PD_AT_MIN))
_BIK_LOGIT_MAX = math.log(C.BIK_PD_AT_MAX / (1 - C.BIK_PD_AT_MAX))
BIK_BETA = (_BIK_LOGIT_MAX - _BIK_LOGIT_MIN) / (C.BIK_MAX - C.BIK_MIN_ACCEPTED)
BIK_ALPHA = _BIK_LOGIT_MIN - BIK_BETA * C.BIK_MIN_ACCEPTED
SCORE_FACTOR = C.PDO / math.log(2)


def logit(p: float) -> float:
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def inv_logit(x: float) -> float:
    return 1 / (1 + math.exp(-x))


def pd_from_bik(score: float) -> float:
    """PD_BIK = 1 / (1 + exp(-(alpha + beta * S))), S capped at BIK_MAX."""
    return inv_logit(BIK_ALPHA + BIK_BETA * min(float(score), C.BIK_MAX))


def score_from_pd(pd: float) -> int:
    raw = C.SCORE_ANCHOR - SCORE_FACTOR * (logit(pd) - logit(C.PD_ANCHOR))
    return int(round(min(max(raw, C.SCORE_RANGE[0]), C.SCORE_RANGE[1])))


def pd_from_score(score: float) -> float:
    return inv_logit(logit(C.PD_ANCHOR) - (score - C.SCORE_ANCHOR) / SCORE_FACTOR)


# Segment floors: BETA_LOW starts at the score equivalent of the PD ceiling
MIN_ACCEPTED_SCORE = int(math.ceil(C.SCORE_ANCHOR - SCORE_FACTOR * (logit(C.PD_MAX_ACCEPTED) - logit(C.PD_ANCHOR))))
SEGMENTS = {row[0]: dict(zip(("code", "family", "min_score", "max_amount", "max_exposure", "lti", "dti",
                              "dsti_cap", "stp_max"), row)) for row in C.SEGMENTS}
SEGMENTS["BETA_LOW"]["min_score"] = MIN_ACCEPTED_SCORE
SEGMENT_ORDER = [row[0] for row in C.SEGMENTS]


def segment_for_score(score: int) -> Optional[str]:
    for code in SEGMENT_ORDER:
        if score >= SEGMENTS[code]["min_score"]:
            return code
    return None


def internal_pd(d: Dict[str, Any], on: Optional[date] = None) -> Dict[str, Any]:
    """Internal PD and score from BIK score, ML PD and application adjustments (all in log-odds)."""
    on = on or date.today()
    b, inc, a, h = d.get("bureau", {}), d.get("income", {}), d.get("applicant", {}), d.get("history", {})
    bik = b.get("bik_score") if b.get("available", True) else None
    pd_ml = d.get("pd")
    pd_bik = pd_from_bik(bik) if bik is not None else None
    parts: List[Tuple[str, float]] = []
    if pd_bik is not None and pd_ml is not None:
        base = C.W_BIK * logit(pd_bik) + C.W_ML * logit(pd_ml)
        basis = f"{C.W_BIK:.1f} x BIK + {C.W_ML:.1f} x ML"
    elif pd_bik is not None:
        base, basis = logit(pd_bik), "BIK only (ML unavailable)"
    elif pd_ml is not None:
        base, basis = logit(pd_ml), "ML only (thin BIK file)"
        parts.append(("Thin BIK file", C.THIN_FILE_PENALTY))
    else:
        base, basis = logit(C.PD_MAX_ACCEPTED), "no score - PD ceiling assumed"
    src = (inc.get("source") or "").upper()
    if C.ADJ_INCOME_SOURCE.get(src):
        parts.append((f"Income source {src}", C.ADJ_INCOME_SOURCE[src]))
    if (inc.get("tenure_months") or 0) < 12:
        parts.append(("Tenure under 12 months", C.ADJ_TENURE_UNDER_12M))
    if src == "UOP" and not inc.get("paid_to_account", True):
        parts.append(("Cash salary", C.ADJ_CASH_SALARY))
    if a.get("birth_date"):
        age = _age(datetime.strptime(a["birth_date"], "%Y-%m-%d").date(), on)
        if age < 25:
            parts.append(("Age under 25", C.ADJ_AGE_UNDER_25))
        elif age >= 60:
            parts.append(("Age 60+", C.ADJ_AGE_60_PLUS))
    past = [e.get("type") for e in h.get("past", [])]
    if "APPROVED" in past and not any(t in ("HARD_STOP", "ANALYST_REJECT") for t in past):
        parts.append(("Existing client, clean history", C.ADJ_GOOD_CLIENT))
    income = float(inc.get("verified_net") if inc.get("verified_net") is not None else inc.get("declared_net") or 0)
    eds = sum(float(l.get("instalment", 0)) for l in b.get("loans", []) or []) + \
        C.REVOLVING_INSTALMENT_RATE * sum(b.get("revolving_limits", []) or [])
    if income > 0 and eds / income > 0.30:
        parts.append(("Existing DSTI above 30 %", C.ADJ_DSTI_BEFORE_OVER_30))
    x = base + sum(v for _, v in parts)
    pdi = inv_logit(x)
    return {"bik_score": bik, "pd_bik": pd_bik, "pd_ml": pd_ml, "basis": basis,
            "adjustments": [{"factor": k, "logit": v} for k, v in parts],
            "pd_internal": pdi, "internal_score": score_from_pd(pdi),
            "disagreement": abs(logit(pd_bik) - logit(pd_ml)) if pd_bik is not None and pd_ml is not None else None}


def authority_for_amount(exposure: float) -> int:
    for lvl in sorted(C.AUTHORITY_LEVELS):
        if exposure <= C.AUTHORITY_LEVELS[lvl][1]:
            return lvl
    return 4


def _round_down(x: float, step: int = 100) -> int:
    # to the grosz first: 1.4 x 138,000 must give 193,200, not 193,199.99999 floored to 193,100
    return int(max(0, round(x, 2)) // step * step)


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
    if a.get("housing") not in C.HOUSING_TYPES:
        missing.append("housing")
    elif a["housing"] == "RENT" and not a.get("rent"):
        missing.append("rent")
    if a.get("household_cost") is None:
        missing.append("household_cost")
    if a.get("declared_instalments") is None:
        missing.append("declared_instalments")
    if a.get("declared_limits") is None:
        missing.append("declared_limits")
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
        src = ", ".join(b.get("failed_sources") or ["BIK"])
        if float(p["amount"]) <= C.SMALL_AMOUNT_MAX:
            ctx.fail(L, "DQ_005", "External databases",
                     f"{src} error, amount <= {C.SMALL_AMOUNT_MAX:,} PLN - auto-close", "AUTO_CLOSE")
            return
        ctx.add(L, "DQ_005b", "External databases", "TRIGGER",
                f"{src} error, amount > {C.SMALL_AMOUNT_MAX:,} PLN - manual query")
    else:
        ttl = C.BIK_TTL_DAYS.get(b.get("report_type", "CONSENT"), 7)
        age = b.get("report_age_days", 0) or 0
        ctx.add(L, "DQ_TTL", "BIK report validity", "PASS" if age <= ttl else "INFO",
                f"Report {age} day(s) old (TTL {ttl}){'' if age <= ttl else ' - refreshed'}")

    src = (inc.get("source") or "").upper()
    if src in C.EMPLOYER_REQUIRED_SOURCES:
        from backend.registry import valid_nip
        emp = d.get("employer") or {}
        who = "own business" if src in C.OWN_BUSINESS_SOURCES else "employer"
        if not (emp.get("name") or "").strip() or not valid_nip(emp.get("nip")):
            ctx.fail(L, "DQ_008", "Employer NIP", f"Missing {who} name or invalid NIP ({emp.get('nip') or 'none'}) - please correct", "HOLD")
            return
        ctx.add(L, "DQ_008", "Employer NIP", "PASS", f"{emp['name']} · NIP {emp['nip']} (checksum valid)")

    acc = d.get("account") or {}
    if acc.get("status") == "OK":
        ctx.add(L, "DQ_006", "PSD2 / AIS", "PASS", f"Account history downloaded ({len(acc.get('months', []))} months) - no bank statements needed")
    elif not inc.get("ais_ok", True):
        why = "client chose bank statements" if acc.get("status") == "NOT_CONSENTED" else "PSD2 download failed"
        ctx.add(L, "DQ_006", "PSD2 / AIS", "INFO", f"{why} - bank statement upload required")
    if a.get("pesel_reserved"):
        ctx.add(L, "DQ_007", "PESEL reservation", "INFO", "PESEL reserved - must be lifted before signing")

    if mode == "FULL":
        exp = expected_income_window_end(on)
        if inc.get("window_end") and inc["window_end"] < exp:
            ctx.fail(L, "DQ_004", "Income window", f"Income data ends {inc['window_end']}, required up to {exp}", "HOLD")
            return
        ctx.add(L, "DQ_004", "Income window", "PASS", f"6 months up to {exp}")


def _layer1(d, ctx: Ctx, on: date, mode: str = "FULL"):
    L = "L1_HARD_STOPS"
    a, p, inc, b = d["applicant"], d["product"], d.get("income", {}), d.get("bureau", {})
    birth = datetime.strptime(a["birth_date"], "%Y-%m-%d").date()
    age_now = _age(birth, on)
    maturity = add_months(on, int(p["term_months"]))   # revolving: end of the current 12-month period
    age_end = _age(birth, maturity)
    if on < _add_years(birth, C.MIN_AGE) or maturity > _add_years(birth, C.MAX_AGE_AT_MATURITY):
        ctx.fail(L, "HS_001", "Age", f"Age {age_now:.1f} now, {age_end:.1f} at maturity")
        return
    ctx.add(L, "HS_001", "Age", "PASS", f"Age {age_now:.0f}, {age_end:.0f} at maturity")
    if maturity > _add_years(birth, C.OLDER_AGE_TRIGGER) and float(p["amount"]) > C.OLDER_AGE_TRIGGER_AMOUNT:
        ctx.add(L, "TR_007", "Age at maturity", "TRIGGER", f"{age_end:.1f} years at final instalment")

    if a.get("residency", "PL") not in C.ELIGIBLE_RESIDENCY:
        ctx.fail(L, "HS_002", "Residency", "No PL residency / valid residence document")
        return
    ctx.add(L, "HS_002", "Residency", "PASS", a.get("residency", "PL"))

    # cooling-off & blacklist
    flags = d.get("flags", {})
    if flags.get("blacklisted"):
        ctx.fail(L, "CP_005", "Blacklist", "Client is on the blacklist")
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
        ctx.exceptions.append("EX_01")

    # tenure: below the minimum is always a rejection (no shortened-tenure exception since 2.1)
    tenure = inc.get("tenure_months") or 0
    if tenure < min_tenure:
        ctx.fail(L, "HS_010", "Tenure", f"{tenure} months, minimum {min_tenure}")
        return
    ctx.add(L, "HS_010", "Tenure", "PASS", f"{tenure} months (min {min_tenure})")
    hist = inc.get("history_months")
    if mode == "FULL" and hist is not None and min_tenure > 0:
        need = max(C.INCOME_HISTORY_MIN_MONTHS, 0)
        if hist < need:
            ctx.fail(L, "HS_012", "Verified income history", f"{hist} months of income on the account, required {need}")
            return
        ctx.add(L, "HS_012", "Verified income history", "PASS", f"{hist} months of income on the account (min {need})")

    if src in C.EMPLOYER_REQUIRED_SOURCES:
        emp = d.get("employer") or {}
        reg = emp.get("registry") or {}
        st = reg.get("status", "UNAVAILABLE")
        who = "Own business" if src in C.OWN_BUSINESS_SOURCES else "Employer"
        desc = f"{who} {emp.get('name', '')} · NIP {emp.get('nip', '')} · {reg.get('register') or 'register'}: {st}"
        if st in ("SUSPENDED", "CLOSED"):
            ctx.fail(L, "HS_011", "Employer status", desc + " - income source not active")
            return
        if st == "ACTIVE":
            ctx.add(L, "HS_011", "Employer status", "PASS", desc)
        else:
            ctx.add(L, "TR_017", C.TRIGGERS["TR_017"], "TRIGGER", desc + " - registry extract / employer certificate")
            ctx.exceptions.append("EX_02")


def _layer2(d, ctx: Ctx, mode: str):
    L = "L2_FRAUD_VELOCITY"
    a, inc, h = d["applicant"], d.get("income", {}), d.get("history", {})
    if d.get("fraud", {}).get("doc_tampering"):
        ctx.fail(L, "FR_001", "Document tampering", "Manipulated document detected")
        return
    ctx.add(L, "FR_001", "Document tampering", "PASS", "No manipulation detected")
    if mode == "FULL" and inc.get("verified_net") is not None:
        declared, verified = float(inc.get("declared_net") or 0), float(inc["verified_net"])
        if verified <= 0 or declared > verified * (1 + C.INCOME_MISMATCH_FRAUD) + 1e-6:
            ctx.fail(L, "FR_002", "Data consistency", f"Declared {declared:.0f} vs verified {verified:.0f} PLN")
            return
        ctx.add(L, "FR_002", "Data consistency", "PASS", f"Declared {declared:.0f} vs verified {verified:.0f} PLN")
    if a.get("shared_contact"):
        ctx.add(L, "FR_004", "Shared phone / e-mail", "INFO", "Contact data used by another PESEL - accepted, informational")
    if a.get("vpn"):
        ctx.fail(L, "FR_003", "VPN / proxy", "Connection through VPN or proxy")
        return
    ctx.add(L, "FR_003", "VPN / proxy", "PASS", "Direct connection")
    bh = d.get("behaviour")
    if mode == "FULL" and bh is not None:
        payday = int(bh.get("payday_loans", 0) or 0)
        if payday >= C.PAYDAY_REJECT:
            ctx.fail(L, "BH_001", "Payday loans", f"{payday} payday loans in 90 days (max {C.PAYDAY_REJECT - 1}) - excessive short-term borrowing")
            return
        if payday >= C.PAYDAY_TRIGGER:
            ctx.add(L, "TR_016", C.TRIGGERS["TR_016"], "TRIGGER", f"{payday} payday loan(s) in 90 days")
        else:
            ctx.add(L, "BH_001", "Payday loans", "PASS", "None in 90 days")
        flags = []
        if (bh.get("gambling_share", 0) or 0) >= C.GAMBLING_SHARE_TRIGGER or (bh.get("gambling_tx", 0) or 0) >= C.GAMBLING_TX_TRIGGER:
            flags.append(f"gambling {bh.get('gambling_tx', 0)} tx / {100 * (bh.get('gambling_share', 0) or 0):.0f} % of outflows")
        if (bh.get("crypto_share", 0) or 0) >= C.CRYPTO_SHARE_TRIGGER:
            flags.append(f"crypto exchanges {100 * bh['crypto_share']:.0f} % of outflows")
        if (bh.get("investment_tx", 0) or 0) >= C.INVESTMENT_TX_TRIGGER:
            flags.append(f"{bh['investment_tx']} investment / trading transfers")
        if flags:
            ctx.add(L, "TR_014", C.TRIGGERS["TR_014"], "TRIGGER", "; ".join(flags))
            ctx.exceptions.append("EX_03")
        else:
            ctx.add(L, "BH_002", "Spending patterns", "PASS", "No gambling, crypto or trading pattern")
        nc = int(bh.get("new_credit", 0) or 0)
        if nc >= C.NEW_CREDIT_TRIGGER:
            ctx.add(L, "TR_015", C.TRIGGERS["TR_015"], "TRIGGER", f"{nc} new loans / credit lines in 90 days")
        else:
            ctx.add(L, "BH_003", "New credit", "PASS", f"{nc} in 90 days")
    # an approval in the last 30 days is already blocked by cooling-off CP_004 (Layer 1)
    if (h.get("applications_30d", 0) or 0) >= C.VELOCITY_MAX_APPS_30D:
        ctx.add(L, "VEL_001", "Velocity", "TRIGGER", f"{h.get('applications_30d', 0)} applications in 30 days")
    else:
        ctx.add(L, "VEL_001", "Velocity", "PASS", f"{h.get('applications_30d', 0)} applications in 30 days")


def _pct(x: Optional[float]) -> str:
    return "n/a" if x is None else f"{x * 100:.2f} %"


def unsecured_exposure(d) -> float:
    """Unsecured debt the client keeps: bureau loans (not mortgages, not those a consolidation repays) plus credit
    limits (the higher of bureau and declaration; cards / overdrafts closed by a consolidation leave)."""
    b, a = d.get("bureau", {}), d.get("applicant", {})
    consolidating = d.get("product", {}).get("type") == "CONSOLIDATION"
    loans = b.get("loans", []) or []
    keep = [l for l in loans if not (consolidating and l.get("consolidate"))]
    limits = b.get("revolving_limits", []) or []
    closed = sum(float(l.get("limit") or 0) for l in loans if consolidating and l.get("consolidate") and l.get("revolving_closed"))
    decl_limits = max(0.0, float(a.get("declared_limits") or 0) - closed)
    return sum(float(l.get("balance", 0)) for l in keep if l.get("type") != "MORTGAGE") + max(sum(limits), decl_limits)


def _delay_stop(d, ctx: Ctx):
    """Recent serious delays in the 5-year history (even if cured): 90+ days in 24 months or 30+ days in 12 months."""
    b = d.get("bureau", {})
    if not b.get("available", True):
        return
    m12, m24 = int(b.get("worst_dpd_12m") or 0), int(b.get("worst_dpd_24m") or 0)
    if m24 >= C.DPD_REJECT_24M or m12 >= C.DPD_REJECT_12M:
        ctx.fail("L1_HARD_STOPS", "HS_014", "Recent serious delay", f"Worst delay {m12} days in 12 months, {m24} days in 24 months "
                 f"(limits {C.DPD_REJECT_12M} / {C.DPD_REJECT_24M})")
    else:
        ctx.add("L1_HARD_STOPS", "HS_014", "Recent serious delay", "PASS", f"Worst delay {m12} days in 12 months, {m24} days in 24 months")


def _exposure_stop(d, ctx: Ctx):
    """The bank never lends above 300,000 PLN total unsecured exposure: a client who already owes that much
    (and does not consolidate it) is rejected at once."""
    if not (d.get("bureau", {}).get("available", True)):
        return
    exp = unsecured_exposure(d)
    if exp >= C.BANK_MAX_EXPOSURE - 1e-6:
        ctx.fail("L1_HARD_STOPS", "HS_013", "Total exposure", f"Unsecured debt kept {exp:,.0f} PLN - at or above the bank maximum "
                 f"{C.BANK_MAX_EXPOSURE:,} PLN" + (" (consolidate more of it)" if d.get("product", {}).get("type") == "CONSOLIDATION" else ""))
    else:
        ctx.add("L1_HARD_STOPS", "HS_013", "Total exposure", "PASS", f"Unsecured debt kept {exp:,.0f} PLN (bank maximum {C.BANK_MAX_EXPOSURE:,})")


def _segment(d, ctx: Ctx, on: date) -> Tuple[Optional[str], Dict[str, Any]]:
    L = "L3_RISK_AFFORDABILITY"
    b = d.get("bureau", {})
    bik = b.get("bik_score") if b.get("available", True) else None
    if bik is not None and not (C.BIK_VALID_RANGE[0] <= bik <= C.BIK_VALID_RANGE[1]):
        ctx.add(L, "FLT_002", C.TRIGGERS["FLT_002"], "TRIGGER", f"BIK score {bik}")
        d = {**d, "bureau": {**b, "bik_score": None}}
        bik = None
    sc = internal_pd(d, on)
    if bik is not None:
        if bik < C.BIK_MIN_ACCEPTED:
            ctx.add(L, "SC_001", "BIK score", "FAIL", f"BIK {bik} < {C.BIK_MIN_ACCEPTED} (PD_BIK {_pct(sc['pd_bik'])})")
            ctx.fail(L, "RS_002", "BIK score below minimum", f"BIK {bik}, minimum {C.BIK_MIN_ACCEPTED}")
            return None, sc
        ctx.add(L, "SC_001", "BIK score", "PASS", f"BIK {bik} (min {C.BIK_MIN_ACCEPTED}) -> PD_BIK {_pct(sc['pd_bik'])}")
    else:
        ctx.add(L, "SC_001", "BIK score", "INFO", "No BIK score (thin file or bureau error)")
    if sc["pd_ml"] is None:
        ctx.add(L, "FLT_001", C.TRIGGERS["FLT_001"], "TRIGGER", "Model PD missing")
    elif sc["pd_ml"] > C.ML_PD_KNOCKOUT:
        ctx.fail(L, "RS_005", "ML model knock-out", f"Model PD {_pct(sc['pd_ml'])} > {_pct(C.ML_PD_KNOCKOUT)}")
        return None, sc
    else:
        ctx.add(L, "SC_002", "ML model PD", "PASS", f"Model PD {_pct(sc['pd_ml'])} (knock-out {_pct(C.ML_PD_KNOCKOUT)})")
    adj = ", ".join(f"{x['factor']} {x['logit']:+.2f}" for x in sc["adjustments"]) or "none"
    ok = sc["pd_internal"] <= C.PD_MAX_ACCEPTED + 1e-9
    ctx.add(L, "SC_003", "Internal PD / score", "PASS" if ok else "FAIL",
            f"PD {_pct(sc['pd_internal'])} (max {_pct(C.PD_MAX_ACCEPTED)}), score {sc['internal_score']} "
            f"[{sc['basis']}; adjustments: {adj}]")
    if not ok:
        ctx.fail(L, "RS_001", "Below lowest segment", f"Internal PD {_pct(sc['pd_internal'])} above {_pct(C.PD_MAX_ACCEPTED)}")
        return None, sc
    seg = segment_for_score(sc["internal_score"])
    if bik is None and SEGMENT_ORDER.index(seg) < SEGMENT_ORDER.index(C.THIN_FILE_MAX_SEGMENT):
        seg = C.THIN_FILE_MAX_SEGMENT
    S = SEGMENTS[seg]
    ctx.add(L, "SEG", "Segment", "INFO",
            f"{C.SEGMENT_LABELS[seg]} (score {sc['internal_score']} >= {S['min_score']}): max {S['max_amount']:,} PLN, "
            f"LTI {S['lti']}, DTI {S['dti']}, DSTI cap {S['dsti_cap'] * 100:.0f} %")
    if sc["disagreement"] is not None and sc["disagreement"] > C.SCORE_DISAGREEMENT_LOGIT:
        ctx.add(L, "TR_003", C.TRIGGERS["TR_003"], "TRIGGER",
                f"PD_BIK {_pct(sc['pd_bik'])} vs PD_ML {_pct(sc['pd_ml'])}")
    ptype = d["product"]["type"]
    if ptype in C.PRODUCTS and S["family"] not in C.PRODUCTS[ptype][6]:
        ctx.fail(L, "RS_004", "Product eligibility", f"{C.PRODUCTS[ptype][0]} not available for {C.SEGMENT_LABELS[seg]}")
    return seg, sc


def dsti_limit(income: float, seg: Optional[str] = None) -> float:
    lim = C.DSTI_BANDS[-1][1]
    for upper, l in C.DSTI_BANDS:
        if income < upper:
            lim = l
            break
    return min(lim, SEGMENTS[seg]["dsti_cap"]) if seg else lim


def _affordability(d, ctx: Ctx, seg: str) -> Dict[str, Any]:
    L = "L3_RISK_AFFORDABILITY"
    p, inc, a, b = d["product"], d.get("income", {}), d["applicant"], d.get("bureau", {})
    ptype = p["type"]
    label, pmin, pmax, tmin, tmax, apr, _ = C.PRODUCTS[ptype]
    kind = C.PRODUCT_ASSESSMENT.get(ptype, "LOAN")
    if kind == "REVOLVING":
        apr = None                                          # burden = 5 % of the limit / amount
    lti_on = kind in C.LTI_APPLIES
    amount, term = float(p["amount"]), int(p["term_months"])
    if not (pmin <= amount <= pmax) or not (tmin <= term <= tmax):
        ctx.fail(L, "PR_001", "Product parameters", f"{label}: amount {pmin}-{pmax} PLN, term {tmin}-{tmax} months")
        return {}
    ctx.add(L, "PR_001", "Product parameters", "PASS", f"{label} {amount:,.0f} PLN / {term} m")

    S = SEGMENTS[seg]
    src = (inc.get("source") or "").upper()
    declared_ni = float(inc.get("declared_net") or 0)
    # income read by the system (AIS / documents) is never used above the client's declaration
    ni = min(float(inc["verified_net"]), declared_ni) if inc.get("verified_net") is not None else declared_ni
    haircut = C.INCOME_HAIRCUT.get(src, 1.0)
    income = ni * haircut                                   # NI_adj
    consolidating = ptype == "CONSOLIDATION"
    loans = b.get("loans", []) or []
    if consolidating and not any(l.get("consolidate") for l in loans):
        ctx.fail(L, "PR_001", "Product parameters", "Consolidation requires at least one debt to repay")
        return {}
    keep = [l for l in loans if not (consolidating and l.get("consolidate"))]
    limits = b.get("revolving_limits", []) or []
    eds_bureau = sum(float(l.get("instalment", 0)) for l in keep) + C.REVOLVING_INSTALMENT_RATE * sum(limits)
    repaid = sum(float(l.get("instalment", 0)) for l in loans if consolidating and l.get("consolidate"))
    # a consolidation must still repay the chosen debts: no counter-offer below their balances
    floor_amt = max(pmin, float(math.ceil(sum(float(l.get("balance", 0)) for l in loans if consolidating and l.get("consolidate")))))
    # cards / overdrafts closed by the consolidation leave the client's declared limits too
    closed_limits = sum(float(l.get("limit") or 0) for l in loans if consolidating and l.get("consolidate") and l.get("revolving_closed"))
    decl_limits = max(0.0, float(a.get("declared_limits") or 0) - closed_limits)
    eds_declared = (max(0.0, float(a.get("declared_instalments") or 0) - repaid)
                    + C.REVOLVING_INSTALMENT_RATE * decl_limits)
    eds = max(eds_bureau, eds_declared)          # the higher of bureau and the client's declaration
    # mortgages are secured on property: their instalment counts in DSTI, the balance not in unsecured exposure
    existing_exp = unsecured_exposure(d)
    children = int(a.get("children", 0))
    rent = float(a.get("rent") or 0) if a.get("housing") == "RENT" else 0.0
    # LC = max(declared costs, 1,500 + 1,100 first child + 300 each next) + rent (rented home)
    living = max(C.LIVING_COST["household"] + child_cost(children), float(a.get("household_cost") or 0)) + rent
    buffer = C.DISPOSABLE_BUFFER + C.BUFFER_PER_CHILD * children
    lim = dsti_limit(income, seg)
    annual = 12 * income
    exp_cap = min(S["max_exposure"], C.BANK_MAX_EXPOSURE)

    def metrics(amt: float, t: int):
        inst = instalment(amt, t, apr)
        return {"instalment": round(inst, 2),
                "dsti": (eds + inst) / income if income > 0 else 9.99,
                "dti": (existing_exp + amt) / annual if annual > 0 else 9.99,
                "lti": amt / annual if annual > 0 else 9.99,
                "exposure_after": existing_exp + amt,
                "disposable": income - living - eds - inst}

    def checks(m, amt):
        return {
            "AF_001": m["dsti"] <= lim + 1e-9,
            "AF_002": m["dti"] <= S["dti"] + 1e-9,
            "AF_003": (m["lti"] <= S["lti"] + 1e-9) if lti_on else True,
            "AF_004": m["disposable"] >= buffer - 1e-6,
            "AF_005": m["exposure_after"] <= exp_cap + 1e-6,
            "AF_006": amt <= S["max_amount"] + 1e-6,
        }

    max_inst = min(lim * income - eds, income - living - eds - buffer)

    def max_amount(t: int) -> float:
        return max(0.0, min(pmax, S["max_amount"], exp_cap - existing_exp, S["lti"] * annual if lti_on else pmax,
                            S["dti"] * annual - existing_exp, amount_for_instalment(max_inst, t, apr)))

    req = metrics(amount, term)
    res = checks(req, amount)
    max_req_term = _round_down(max_amount(term))
    max_at_max_term = _round_down(max_amount(tmax))
    info = {
        "product": ptype, "product_label": label, "assessment": kind, "lti_applies": lti_on, "requested_amount": amount, "requested_term": term, "apr": apr,
        "segment": seg, "segment_label": C.SEGMENT_LABELS[seg], "segment_max_amount": S["max_amount"],
        "net_income": ni, "income_haircut": haircut, "income_used": round(income, 2),
        "income_verified": inc.get("verified_net") is not None,
        "dsti_limit": lim, "dti_limit": S["dti"], "lti_limit": S["lti"], "living_cost": living, "buffer": buffer,
        "existing_instalments": round(eds, 2), "instalments_bureau": round(eds_bureau, 2),
        "instalments_declared": round(eds_declared, 2), "limits_declared": decl_limits, "limits_bureau": sum(limits), "housing": a.get("housing"), "rent": rent, "existing_exposure": round(existing_exp, 2), "exposure_cap": exp_cap,
        "payment_capacity": round(income - living - eds, 2), "max_instalment": round(max(0.0, max_inst), 2),
        "requested": {k: round(v, 4) if isinstance(v, float) else v for k, v in req.items()},
        "max_amount_requested_term": max_req_term, "max_amount": max_at_max_term,
    }
    names = {"AF_001": ("Affordability (DSTI)", f"DSTI {req['dsti'] * 100:.1f} % (limit {lim * 100:.0f} %), instalment {req['instalment']:,.0f} PLN"),
             "AF_002": ("Debt-to-income (DTI)", f"DTI {req['dti']:.2f} (limit {S['dti']}) - all unsecured debt / annual income"),
             "AF_003": ("Loan-to-income (LTI)", f"LTI {req['lti']:.2f} (limit {S['lti']}) - new loan / annual income" if lti_on
                        else f"Not applied to {label.lower()} (simplified assessment: monthly burden {'5 % of limit' if kind == 'REVOLVING' else 'amount / term'})"),
             "AF_004": ("Residual income", f"{req['disposable']:,.0f} PLN after living cost {living:,.0f} and instalments (min {buffer:,.0f})"),
             "AF_005": ("Exposure cap", f"Exposure after {req['exposure_after']:,.0f} PLN (cap {exp_cap:,.0f} PLN)"),
             "AF_006": ("Segment maximum", f"{amount:,.0f} PLN (segment max {S['max_amount']:,} PLN)")}
    for code, ok in res.items():
        ctx.add(L, code, names[code][0], "PASS" if ok else "FAIL", names[code][1])
    ctx.add(L, "CAP", "Maximum amount", "INFO",
            f"{max_req_term:,} PLN at {term} m, {max_at_max_term:,} PLN at {tmax} m (max instalment {max(0, max_inst):,.0f} PLN)")

    if all(res.values()):
        info["decision_basis"] = "REQUESTED_FITS"
        info["offer"] = {"amount": amount, "term": term, "instalment": req["instalment"]}
        return info

    # counter-offer: same amount longer term, else max amount at requested term, else at max term
    offer = None
    for t in range(term + 1, tmax + 1):
        m = metrics(amount, t)
        if all(checks(m, amount).values()):
            offer = {"amount": amount, "term": t, "instalment": m["instalment"], "type": "LONGER_TERM"}
            break
    if offer is None:
        for t, mx in ((term, max_req_term), (tmax, max_at_max_term)):
            if mx >= floor_amt and mx < amount:
                offer = {"amount": float(mx), "term": t, "instalment": metrics(mx, t)["instalment"], "type": "LOWER_AMOUNT"}
                break

    # no exception route: affordability limits are never exceeded
    if offer:
        info["decision_basis"] = "COUNTER_OFFER"
        info["offer"] = offer
        ctx.add(L, "OFFER", "Counter-offer", "INFO",
                f"{offer['amount']:,.0f} PLN / {offer['term']} m, instalment {offer['instalment']:,.0f} PLN")
        return info
    if 0 < max_at_max_term < pmin:
        ctx.fail(L, "RS_006", "Below product minimum", f"Maximum {max_at_max_term:,} PLN below product minimum {pmin:,} PLN")
    else:
        ctx.fail(L, "RS_003", "Affordability", f"No affordable offer (max {max_at_max_term:,} PLN)")
    return info


# --------------------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------------------
EXCEPTION_TRIGGER = {"EX_01": "TR_006", "EX_02": "TR_017", "EX_03": "TR_014", "EX_04": "TR_013"}
BYPASSABLE = {"RS_001", "RS_002", "RS_003", "RS_004", "RS_005", "RS_006", "HS_003", "HS_004", "HS_007", "HS_010", "HS_014"}


def evaluate(dossier: Dict[str, Any], mode: str = "FULL", today: Optional[date] = None) -> Dict[str, Any]:
    """mode: PRESCREEN (Layers 0-2 + scoring/segment) or FULL (all layers)."""
    on = _today(today)
    ctx = Ctx()
    grade = None
    scores: Dict[str, Any] = {}
    offer_info: Dict[str, Any] = {}

    _layer0(dossier, ctx, mode, on)
    if ctx.stop is None:
        _layer1(dossier, ctx, on, mode)
    if ctx.stop is None:
        _delay_stop(dossier, ctx)
    if ctx.stop is None:
        _exposure_stop(dossier, ctx)
    if ctx.stop is None:
        _layer2(dossier, ctx, mode)
    if ctx.stop is None:
        grade, scores = _segment(dossier, ctx, on)
    if ctx.stop is None and mode == "FULL":
        offer_info = _affordability(dossier, ctx, grade)

    amount = float(dossier.get("product", {}).get("amount") or 0)
    p = dossier.get("product", {})
    trig = ctx.triggers

    # Layer 4 routing
    L = "L4_ROUTING"
    bypass_applied = False
    # the bank's exposure cap is never bypassed: no exception route above it
    over_cap = any(r.code == "AF_005" and r.result == "FAIL" for r in ctx.rules)
    if ctx.stop and ctx.stop[0] == "REJECT" and dossier.get("flags", {}).get("bypass") and ctx.stop[1] in BYPASSABLE and not over_cap:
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
        stp = SEGMENTS[grade]["stp_max"] if grade else 0
        if amount > stp:
            ctx.add(L, "TR_002", C.TRIGGERS["TR_002"], "TRIGGER", f"Amount above {stp:,} PLN ({C.SEGMENT_LABELS.get(grade, grade)})")
        thin = dossier.get("bureau", {}).get("bik_score") is None and dossier.get("bureau", {}).get("available", True)
        if thin and amount > C.THIN_FILE_TRIGGER_AMOUNT:
            ctx.add(L, "TR_004", C.TRIGGERS["TR_004"], "TRIGGER", f"No BIK history, amount above {C.THIN_FILE_TRIGGER_AMOUNT:,} PLN")
        worst = dossier.get("bureau", {}).get("worst_dpd_5y") or 0
        if worst >= C.SERIOUS_DPD:
            ctx.add(L, "TR_018", C.TRIGGERS["TR_018"], "TRIGGER", f"Worst delay {worst} days in the last 5 years (cured)")
        elif worst > 0:
            ctx.add(L, "TR_019", C.TRIGGERS["TR_019"], "TRIGGER", f"Worst delay {worst} days in the last 5 years (cured)")
        # bureau data missing (DQ_005b): no automatic counter-offer - the analyst queries the bureau first
        if basis == "COUNTER_OFFER" and not bypass_applied and "DQ_005b" not in ctx.triggers:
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
        exc.append("EX_04")
        ctx.add("L4_ROUTING", "TR_013", C.TRIGGERS["TR_013"], "TRIGGER", f"{len(exc) - 1} exceptions: {', '.join(exc[:-1])}")
        level = C.APPROVER
    if "RF_001" in ctx.triggers:
        level = max(level, C.PEP_MIN_AUTHORITY)
    if bypass_applied:
        level = max(level, C.APPROVER)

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
        "segment": grade,
        "segment_label": C.SEGMENT_LABELS.get(grade) if grade else None,
        "scores": scores,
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
        "employer": dossier.get("employer"),
        "behaviour": dossier.get("behaviour"),
        "account": dossier.get("account"),
        "marital_status": dossier.get("applicant", {}).get("marital_status"),
        "income_history_months": dossier.get("income", {}).get("history_months"),
        "rules": [r.as_dict() for r in ctx.rules],
    }


def is_hard_stop(result: Dict[str, Any]) -> bool:
    return result["outcome"] == "REJECT" and (result.get("rejected_at_stage") or "").startswith(("L1", "L2"))
