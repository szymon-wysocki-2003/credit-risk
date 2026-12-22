"""End-to-end application flow: client/advisor submission -> pre-screen -> documents -> full policy
evaluation -> automatic decision / counter-offer / analyst queue."""
import json
import random
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from backend import policy_config as C
from backend.db import audit, get_conn, now_utc
from backend.documents import ensure_no_open_application, load_owned_application, upsert_client
from backend.identity import normalize_id_number, pesel_birth_date
from backend.policy import evaluate, expected_income_window_end, required_documents_for
from backend.registry import lookup as registry_lookup, normalize_nip
from backend.simulation import SCENARIOS, client_band, sample_features, simulate_behaviour, simulate_bureau, psd2_account_history
from backend.workflow import add_message, client_flag_state

router = APIRouter()
_SCORER: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None


def set_scorer(fn):
    global _SCORER
    _SCORER = fn


FULL_STATUS = {"APPROVE": "DECIDED", "COUNTER_OFFER": "OFFER_PENDING", "MANUAL_REVIEW": "NEW",
               "REJECT": "AUTO_REJECTED", "HOLD": "ON_HOLD", "AUTO_CLOSE": "AUTO_CLOSED"}


class ApplicationRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)   # Infinity / NaN from a script never reach the engine
    first_name: str = Field(..., min_length=1, max_length=64)
    last_name: str = Field(..., min_length=1, max_length=64)
    pesel: str = Field(..., min_length=11, max_length=11)
    id_number: str = Field(..., min_length=9, max_length=12)
    email: str = Field(..., min_length=3, max_length=120)
    phone: str = Field(..., min_length=6, max_length=20)
    residency: str = Field(default="PL", description="PL, EU, PERMIT or NONE")
    adults: int = Field(default=1, ge=1, le=10)
    children: int = Field(default=0, ge=0, le=15)
    household_cost: float = Field(..., ge=0, description="Declared monthly household costs (bank uses at least 1,500 + rent + 1,100 first child + 300 each next)")
    housing: str = Field(..., description="OWN, FAMILY or RENT")
    marital_status: Optional[str] = Field(default=None, description="SINGLE, MARRIED_JOINT, MARRIED_SEPARATE, SEPARATED, DIVORCED or WIDOWED")
    rent: Optional[float] = Field(default=None, ge=0, description="Monthly rent (required for RENT)")
    consolidate_ids: Optional[List[str]] = Field(None, max_length=10, description="Liabilities chosen for consolidation (ids from /client/liabilities)")
    declared_instalments: float = Field(..., ge=0, description="Monthly instalments of current loans (without cards / overdrafts)")
    declared_limits: float = Field(..., ge=0, description="Credit card and overdraft limits held (revolving products only)")
    product_type: str = Field(..., description=", ".join(C.PRODUCTS))
    amount: float = Field(..., gt=0)
    term_months: int = Field(..., ge=1, le=120)
    income_source: str = Field(..., description=", ".join(C.INCOME_SOURCES))
    declared_net: float = Field(..., ge=0)
    paid_to_account: bool = True
    tenure_months: int = Field(default=12, ge=0, le=600)
    employer_name: Optional[str] = Field(default=None, max_length=200, description="Employer, or own business for JDG / COMPANY")
    employer_nip: Optional[str] = Field(default=None, max_length=13, description="Employer / own business NIP (10 digits)")
    consents: Dict[str, bool] = Field(default_factory=dict)
    channel: str = Field(default="CLIENT", description="CLIENT or ADVISOR")
    purpose: Optional[str] = Field(default=None, max_length=20, description="Loan purpose chosen by the client: CAR, RENOVATION, ANY")
    scenario: Optional[str] = Field(default=None, description="Sandbox scenario: " + ", ".join(SCENARIOS))
    features: Dict[str, Any] = Field(default_factory=dict, description="Optional model inputs (sandbox)")
    is_sample: bool = False


# input checks run before the engine, so a wrong value is answered at once (422) and not by a policy rule
NAME_RE = re.compile(r"^[^\W\d_]+(?:[ '\-][^\W\d_]+)*$")
EMAIL_RE = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]{2,}$")
PHONE_RE = re.compile(r"^\+?[\d ]{9,18}$")
RESIDENCIES = ("PL", "EU", "PERMIT", "NONE")
PURPOSES = ("CAR", "RENOVATION", "CONSOLIDATION", "ANY")


class ClientIdentity(BaseModel):
    pesel: str
    id_number: str


class OfferAction(ClientIdentity):
    action: str = Field(..., description="ACCEPT or DECLINE")


# ---------------------------------------------------------------------------------------------
def _parse(ts: str) -> datetime:
    return datetime.strptime(ts[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)


def client_history(conn: sqlite3.Connection, client_id: int, exclude_id: Optional[int] = None) -> Dict[str, Any]:
    rows = conn.execute("SELECT * FROM decisions WHERE client_id = ? AND id IS NOT ?", (client_id, exclude_id)).fetchall()
    now = datetime.now(timezone.utc)
    past, apps30, appr30 = [], 0, 0
    for r in rows:
        created = _parse(r["created_at"])
        ts = r["decided_at"] or r["created_at"]
        pol = json.loads(r["policy_json"]) if r["policy_json"] else {}
        if now - created <= timedelta(days=30):
            apps30 += 1
        if r["status"] == "AUTO_CLOSED":
            past.append({"type": "TECH", "date": ts})
        elif r["status"] == "AUTO_REJECTED" and (pol.get("rejected_at_stage") or "").startswith(("L1", "L2")):
            past.append({"type": "HARD_STOP", "date": ts})
        elif r["status"] == "DECIDED" and r["final_decision"] == "REJECT" and r["decided_by"] != "ENGINE":
            past.append({"type": "ANALYST_REJECT", "date": ts})
        elif r["status"] == "DECIDED" and r["final_decision"] == "APPROVE":
            past.append({"type": "APPROVED", "date": ts})
            if now - _parse(ts) <= timedelta(days=30):
                appr30 += 1
    return {"applications_30d": apps30, "approvals_30d": appr30, "past": past}


def add_bank_exposure(conn: sqlite3.Connection, client_id: int, dossier: Dict[str, Any], exclude_id: Optional[int] = None) -> None:
    """Credit this bank already granted the client is not in the (simulated) bureau report: add it, so the
    exposure cap (AF_005, max 300,000 PLN) and DSTI count it. Loans: remaining annuity balance; cards / overdrafts: limit."""
    from backend.policy import instalment as _inst
    rows = conn.execute("SELECT id, product_type, amount, term_months, decided_at FROM decisions "
                        "WHERE client_id = ? AND id IS NOT ? AND status = 'DECIDED' AND final_decision = 'APPROVE'",
                        (client_id, exclude_id)).fetchall()
    b = dossier.setdefault("bureau", {})
    # re-assessment of a stored dossier: drop what an earlier pass added, then add the current state
    loans = [x for x in (b.get("loans", []) or []) if not x.get("own_bank")]
    limits = list(b.get("revolving_limits", []) or [])
    for lim in b.pop("own_bank_limits", []):
        if lim in limits:
            limits.remove(lim)
    own_limits = []
    now = datetime.now(timezone.utc)
    for r in rows:
        ptype, amt, term = r["product_type"], float(r["amount"] or 0), int(r["term_months"] or 1)
        kind = C.PRODUCT_ASSESSMENT.get(ptype, "LOAN")
        if kind == "REVOLVING":
            limits.append(amt)
            own_limits.append(amt)
            continue
        apr = C.PRODUCTS.get(ptype, (None,) * 6)[5]
        paid = max(0, (now - _parse(r["decided_at"])).days // 30) if r["decided_at"] else 0
        if paid >= term:
            continue
        inst = _inst(amt, term, apr)
        m = (apr or 0) / 12
        bal = amt * (1 + m) ** paid - inst * (((1 + m) ** paid - 1) / m if m else paid)
        loans.append({"id": f"BANK-{r['id']}", "type": "CASH_LOAN", "balance": round(max(0.0, bal), 2),
                      "instalment": round(inst, 2), "own_bank": True})
    b["loans"], b["revolving_limits"] = loans, limits
    if own_limits:
        b["own_bank_limits"] = own_limits


def build_dossier(req: ApplicationRequest, rng: random.Random) -> Dict[str, Any]:
    sc = SCENARIOS.get(req.scenario or "", {})
    birth = pesel_birth_date(req.pesel)
    applicant = {
        "pesel": req.pesel, "id_number": normalize_id_number(req.id_number),
        "first_name": req.first_name.strip(), "last_name": req.last_name.strip(),
        "sex": "F" if int(req.pesel[9]) % 2 == 0 else "M",
        "birth_date": birth.isoformat() if birth else None,
        "email": req.email.strip(), "phone": req.phone.strip(), "residency": req.residency.upper(),
        "geo_country": "PL", "vpn": False, "pep": False, "sanctions_hit": False, "pesel_reserved": False,
        "adults": req.adults, "children": req.children, "household_cost": req.household_cost,
        "housing": req.housing.upper(), "rent": req.rent, "marital_status": (req.marital_status or "").upper() or None, "declared_instalments": req.declared_instalments,
        "declared_limits": req.declared_limits,
    }
    applicant.update(sc.get("applicant", {}))
    income = {"source": req.income_source.upper(), "declared_net": req.declared_net,
              "paid_to_account": req.paid_to_account, "tenure_months": req.tenure_months,
              "verified_net": None, "window_end": None, "ais_ok": True}
    employer = None
    src = req.income_source.upper()
    if src in C.EMPLOYER_REQUIRED_SOURCES:
        nip = normalize_nip(req.employer_nip)
        employer = {"name": (req.employer_name or "").strip(), "nip": nip,
                    "registry": registry_lookup(nip, req.employer_name, src in C.OWN_BUSINESS_SOURCES,
                                                sc.get("employer_status"))}
    return {
        "applicant": applicant,
        "employer": employer,
        "consents": {k.upper(): bool(v) for k, v in req.consents.items()},
        "product": {"type": req.product_type.upper(), "amount": req.amount, "term_months": req.term_months, "purpose": req.purpose},
        "income": income,
        "bureau": simulate_bureau(req.pesel, req.scenario, req.consolidate_ids),
        "fraud": dict(sc.get("fraud", {})),
        "scenario": req.scenario,
        "scenario_income": sc.get("income", {}),
        "channel": req.channel.upper(),
    }


def model_inputs(req: ApplicationRequest, dossier: Dict[str, Any], rng: random.Random) -> Dict[str, Any]:
    feats = dict(req.features)
    if not feats:
        band = SCENARIOS.get(req.scenario or "", {}).get("band") or client_band(rng)
        feats = sample_features(band, rng)
    birth = dossier["applicant"]["birth_date"]
    if birth:
        feats["dateofbirth_337D"] = -(datetime.now().date() - datetime.strptime(birth, "%Y-%m-%d").date()).days
    return feats


def _outcome_message(result: Dict[str, Any]) -> str:
    o = result["outcome"]
    aff = result.get("affordability") or {}
    offer = aff.get("offer") or {}
    if o == "APPROVE":
        return (f"Good news - your application has been approved automatically: {offer.get('amount', 0):,.0f} PLN "
                f"for {offer.get('term')} months, instalment {offer.get('instalment', 0):,.2f} PLN.")
    if o == "COUNTER_OFFER":
        txt = (f"We cannot grant the requested amount, but we can offer {offer.get('amount', 0):,.0f} PLN "
               f"for {offer.get('term')} months (instalment {offer.get('instalment', 0):,.2f} PLN). "
               "Please authorize or reject the offer on the offer screen (stage 4).")
        if aff.get("exception_route"):
            txt += " You may also ask for an individual review of your original request."
        return txt
    if o == "MANUAL_REVIEW":
        return "Your application has been passed to a credit analyst. We will contact you here if anything else is needed."
    if o == "HOLD":
        det = next((r["detail"] for r in result["rules"] if r["result"] == "HOLD"), "")
        return f"Your application needs correction before we can continue: {det}"
    return result.get("client_message") or "We are unable to grant the credit."


def apply_result(conn: sqlite3.Connection, decision_id: int, result: Dict[str, Any], dossier: Dict[str, Any],
                 actor: str = "engine") -> str:
    o = result["outcome"]
    status = FULL_STATUS[o]
    decision = {"APPROVE": "APPROVE", "REJECT": "REJECT", "AUTO_CLOSE": "REJECT"}.get(o, o)
    final = decision if o in ("APPROVE", "REJECT", "AUTO_CLOSE") else None
    conn.execute(
        """UPDATE decisions SET status = ?, decision = ?, final_decision = ?, policy_json = ?, application_json = ?,
               risk_grade = ?, required_authority = ?, decided_by = CASE WHEN ? IS NOT NULL THEN 'ENGINE' ELSE decided_by END,
               decided_at = CASE WHEN ? IS NOT NULL THEN ? ELSE decided_at END
           WHERE id = ?""",
        (status, decision, final, json.dumps(result), json.dumps(dossier), result.get("risk_grade"),
         result.get("required_authority"), final, final, now_utc(), decision_id),
    )
    add_message(conn, decision_id, "Decision engine", "SYSTEM", _outcome_message(result))
    audit(conn, actor, "SYSTEM", f"POLICY_{result['mode']}_{o}", decision_id,
          outcome=o, code=result.get("decisive_code"), grade=result.get("risk_grade"),
          triggers=result.get("trigger_codes"), policy_version=result["policy_version"])
    return status


# ---------------------------------------------------------------------------------------------
@router.get("/products", tags=["client"])
def products():
    return {
        "products": {k: {"label": v[0], "min": v[1], "max": v[2], "term_min": v[3], "term_max": v[4],
                         "apr": v[5], "grades": v[6]} for k, v in C.PRODUCTS.items()},
        "income_sources": {k: v[0] for k, v in C.INCOME_SOURCES.items()},
        "consents": C.REQUIRED_CONSENTS, "marital_statuses": C.MARITAL_STATUSES,
        "housing_types": C.HOUSING_TYPES, "living_cost": C.LIVING_COST,
        "scenarios": {k: v["label"] for k, v in SCENARIOS.items()},
        "scenarios_with_own_loans": [k for k, v in SCENARIOS.items() if v.get("bureau", {}).get("loans")],
        "policy_version": C.POLICY_VERSION,
        "bank_max_exposure": C.BANK_MAX_EXPOSURE,     # total unsecured debt the bank allows (consolidation screen)
    }


@router.post("/client/applications", tags=["client"])
def create_application(req: ApplicationRequest):
    """Applicant (client or advisor) submits an application. Pre-screen (Layers 0-2 + risk grade) runs at once."""
    if req.product_type.upper() not in C.PRODUCTS:
        raise HTTPException(status_code=422, detail=f"product_type must be one of {', '.join(C.PRODUCTS)}")
    if req.income_source.upper() not in C.INCOME_SOURCES:
        raise HTTPException(status_code=422, detail=f"income_source must be one of {', '.join(C.INCOME_SOURCES)}")
    if req.scenario and req.scenario not in SCENARIOS:
        raise HTTPException(status_code=422, detail="Unknown scenario")
    if req.channel.upper() not in ("CLIENT", "ADVISOR"):
        raise HTTPException(status_code=422, detail="channel must be CLIENT or ADVISOR")
    label, pmin, pmax, tmin, tmax, _apr, _fam = C.PRODUCTS[req.product_type.upper()]
    if not pmin <= req.amount <= pmax:
        raise HTTPException(status_code=422, detail=f"{label}: amount must be {pmin:,}-{pmax:,} PLN.")
    if not tmin <= req.term_months <= tmax:
        raise HTTPException(status_code=422, detail=f"{label}: term must be {tmin}-{tmax} months."
                            if tmin != tmax else f"{label}: term must be {tmin} months.")
    for field, value in (("first_name", req.first_name), ("last_name", req.last_name)):
        if not NAME_RE.match(value.strip()):
            raise HTTPException(status_code=422, detail=f"{field}: letters, spaces, hyphens and apostrophes only.")
    if not EMAIL_RE.match(req.email.strip()):
        raise HTTPException(status_code=422, detail="email: enter a valid e-mail address.")
    if not PHONE_RE.match(req.phone.strip()) or not 9 <= sum(ch.isdigit() for ch in req.phone) <= 15:
        raise HTTPException(status_code=422, detail="phone: 9-15 digits, optionally with + and spaces.")
    if req.residency.upper() not in RESIDENCIES:
        raise HTTPException(status_code=422, detail=f"residency must be one of {', '.join(RESIDENCIES)}")
    if req.purpose is not None and req.purpose.upper() not in PURPOSES:
        raise HTTPException(status_code=422, detail=f"purpose must be one of {', '.join(PURPOSES)}")
    if req.housing.upper() not in C.HOUSING_TYPES:
        raise HTTPException(status_code=422, detail=f"housing must be one of {', '.join(C.HOUSING_TYPES)}")
    if req.housing.upper() == "RENT" and not req.rent:
        raise HTTPException(status_code=422, detail="rent: monthly rent is required for a rented home")
    if req.product_type.upper() != "CONSOLIDATION":
        req.consolidate_ids = None                   # switched away from consolidation: the old choice is dropped
    elif req.consolidate_ids is None and not SCENARIOS.get(req.scenario or "", {}).get("bureau", {}).get("loans"):
        # without a choice the engine would reject only after the documents: say it now
        raise HTTPException(status_code=422, detail="Consolidation: choose the debts to repay (consolidate_ids from /client/liabilities).")
    elif req.consolidate_ids is not None:
        from backend import liabilities
        debts = {x["id"]: x for x in liabilities.open_debts(liabilities.generate(req.pesel))}
        ids = list(dict.fromkeys(req.consolidate_ids))
        bad = [i for i in ids if i not in debts or not liabilities._consolidable(debts[i])]
        if bad:
            raise HTTPException(status_code=422, detail=f"These debts cannot be consolidated: {', '.join(bad)}")
        if not ids:
            raise HTTPException(status_code=422, detail="Consolidation: choose at least one debt to repay.")
        total = sum(debts[i]["balance"] for i in ids)
        if req.amount < total:
            raise HTTPException(status_code=422, detail=f"Consolidation: the amount must cover the chosen debts ({total:,.0f} PLN).")
        req.consolidate_ids = ids
    if req.marital_status and req.marital_status.upper() not in C.MARITAL_STATUSES:
        raise HTTPException(status_code=422, detail=f"marital_status must be one of {', '.join(C.MARITAL_STATUSES)}")
    rng = random.Random()
    dossier = build_dossier(req, rng)
    # PSD2 (AIS): with the client's consent the account history is downloaded instead of bank statements
    if dossier["consents"].get("PSD2_AIS"):
        dossier["account"] = psd2_account_history(req.pesel, req.declared_net, req.income_source.upper(),
                                                  req.paid_to_account, rng)
    else:
        dossier["account"] = {"status": "NOT_CONSENTED"}
    dossier["income"]["ais_ok"] = dossier["account"]["status"] == "OK"
    sc_prod = SCENARIOS.get(req.scenario or "", {}).get("product", {})
    if sc_prod.get("amount_factor"):
        pmax = C.PRODUCTS[dossier["product"]["type"]][2]
        dossier["product"]["amount"] = min(pmax, round(req.declared_net * sc_prod["amount_factor"], -3))
        if dossier["product"]["type"] == "CONSOLIDATION":     # never below the debts the loan must repay
            owed = sum(float(l.get("balance", 0)) for l in dossier["bureau"].get("loans", []) if l.get("consolidate"))
            dossier["product"]["amount"] = max(dossier["product"]["amount"], float(-(-owed // 1000) * 1000))
    feats = model_inputs(req, dossier, rng)
    score = _SCORER(feats)

    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        client_id = upsert_client(conn, req.pesel, req.id_number, req.first_name, req.last_name)
        if req.is_sample:
            conn.execute("UPDATE clients SET is_sample = 1 WHERE id = ?", (client_id,))
        ensure_no_open_application(conn, client_id)
        dossier["history"] = client_history(conn, client_id)
        add_bank_exposure(conn, client_id, dossier)
        dossier["flags"] = client_flag_state(conn, client_id)
        dossier["pd"] = score["pd_score"]
        result = evaluate(dossier, "PRESCREEN")
        cur = conn.execute(
            """INSERT INTO decisions (created_at, pd_probability, pd_percent, decision, input_features, top_risk_reason,
                   reason_codes_json, status, client_id, employment_type, product_type, amount, term_months,
                   channel, is_sample, required_docs_json)
               VALUES (?, ?, ?, 'PENDING', ?, ?, ?, 'AWAITING_DOCUMENTS', ?, ?, ?, ?, ?, ?, ?, ?)""",
            (now_utc(), score["pd_probability"], score["pd_percent"], json.dumps(feats),
             score["top_risk"][0]["feature"] if score["top_risk"] else None, json.dumps(score["top_risk"]),
             client_id, dossier["income"]["source"], dossier["product"]["type"], dossier["product"]["amount"],
             dossier["product"]["term_months"], dossier["channel"], int(req.is_sample),
             json.dumps(required_documents_for(dossier))),
        )
        decision_id = int(cur.lastrowid)
        audit(conn, req.channel.lower(), req.channel.upper(), "APPLICATION_CREATED", decision_id, client_id,
              product=dossier["product"], scenario=req.scenario, sample=req.is_sample)
        if result["outcome"] == "PASS":
            conn.execute("UPDATE decisions SET policy_json = ?, application_json = ?, risk_grade = ? WHERE id = ?",
                         (json.dumps(result), json.dumps(dossier), result["risk_grade"], decision_id))
            audit(conn, "engine", "SYSTEM", "POLICY_PRESCREEN_PASS", decision_id, grade=result["risk_grade"])
            add_message(conn, decision_id, "Decision engine", "SYSTEM",
                        "Pre-check passed. Please upload the required documents and send them for assessment.")
            status = "AWAITING_DOCUMENTS"
        else:
            status = apply_result(conn, decision_id, result, dossier)
        conn.commit()
    return {"decision_id": decision_id, "status": status, "prescreen": result["outcome"], "psd2": dossier["account"]["status"],
            "psd2_error": dossier["account"].get("error"),
            "client_message": _outcome_message(result) if result["outcome"] != "PASS" else None}


@router.post("/client/applications/{decision_id}/submit", tags=["client"])
def submit_documents(decision_id: int, payload: ClientIdentity):
    """Applicant confirms documents. First submission -> full policy evaluation. After an analyst request -> back to analyst."""
    from backend.documents import documents_summary

    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")   # a double submit evaluates the application once
        row = load_owned_application(conn, decision_id, payload.pesel, payload.id_number)
        if row["status"] == "WAITING_FOR_ADDITIONAL_DOCUMENTS":
            # something new must come back: a requested file, or the client's explanation in the chat
            asked = json.loads(row["docs_requested_json"]) if row["docs_requested_json"] else {}
            wanted = asked.get("doc_types") or []
            marks = ",".join("?" * len(wanted))
            new_file = conn.execute(
                "SELECT 1 FROM documents WHERE decision_id = ? AND id > ?" + (f" AND doc_type IN ({marks})" if wanted else ""),
                (decision_id, asked.get("after_document_id", 0), *wanted)).fetchone()
            note = conn.execute("SELECT 1 FROM case_messages WHERE decision_id = ? AND id > ? AND sender_role IN ('CLIENT', 'ADVISOR')",
                                (decision_id, asked.get("after_message_id", 0))).fetchone()
            if not new_file and not note:
                raise HTTPException(status_code=422, detail="Upload at least one of the requested documents, "
                                                            "or explain in the messages below why you cannot.")
            ts = now_utc()
            conn.execute("UPDATE decisions SET status = 'IN_REVIEW', docs_resubmitted_at = ? WHERE id = ?", (ts, decision_id))
            add_message(conn, decision_id, "System", "SYSTEM", "Applicant submitted additional documents; case returned to the analyst.")
            audit(conn, "client", "CLIENT", "ADDITIONAL_DOCUMENTS_SUBMITTED", decision_id, row["client_id"])
            conn.commit()
            return {"decision_id": decision_id, "status": "IN_REVIEW", "docs_resubmitted_at": ts}
        if row["status"] != "AWAITING_DOCUMENTS":
            raise HTTPException(status_code=409, detail=f"Application is already {row['status']}.")
        summary = documents_summary(conn, decision_id, row["employment_type"])
        if not summary["all_required_provided"]:
            missing = [c["doc_type"] for c in summary["required"] if not c["provided"]]
            raise HTTPException(status_code=422, detail=f"Missing required documents: {', '.join(missing)}")

        if not row["application_json"]:
            # legacy application (created before the policy engine)
            conn.execute("UPDATE decisions SET status = 'NEW', decision = 'MANUAL_REVIEW', documents_submitted_at = ? WHERE id = ?",
                         (now_utc(), decision_id))
            conn.commit()
            return {"decision_id": decision_id, "status": "NEW"}

        dossier = json.loads(row["application_json"])
        sc_inc = dossier.get("scenario_income", {})
        inc = dossier["income"]
        # Simulated AIS / document verification of income
        inc["verified_net"] = round(inc["declared_net"] * sc_inc.get("verified_factor", 1.0), 2)
        inc["window_end"] = sc_inc.get("window_end", expected_income_window_end(datetime.now().date()))
        # Simulated AIS transaction analysis (90 days): behaviour patterns + months of income on the account
        beh = simulate_behaviour(dossier["applicant"]["pesel"], dossier.get("scenario"))
        inc["history_months"] = beh.pop("history_months")
        dossier["behaviour"] = beh
        dossier["history"] = client_history(conn, row["client_id"], decision_id)
        add_bank_exposure(conn, row["client_id"], dossier, decision_id)
        dossier["flags"] = client_flag_state(conn, row["client_id"])
        dossier["pd"] = row["pd_probability"]
        result = evaluate(dossier, "FULL")
        conn.execute("UPDATE decisions SET documents_submitted_at = ? WHERE id = ?", (now_utc(), decision_id))
        audit(conn, "client", "CLIENT", "DOCUMENTS_SUBMITTED", decision_id, row["client_id"])
        status = apply_result(conn, decision_id, result, dossier)
        conn.commit()
    return {"decision_id": decision_id, "status": status, "outcome": result["outcome"]}


@router.post("/client/applications/{decision_id}/offer", tags=["client"])
def respond_to_offer(decision_id: int, payload: OfferAction):
    action = payload.action.upper()
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")   # a double click answers the offer once
        row = load_owned_application(conn, decision_id, payload.pesel, payload.id_number)
        if row["status"] != "OFFER_PENDING":
            raise HTTPException(status_code=409, detail="No pending offer for this application.")
        dossier = json.loads(row["application_json"])
        prev = json.loads(row["policy_json"])
        aff = prev.get("affordability", {})
        if action == "DECLINE":
            conn.execute("UPDATE decisions SET status = 'WITHDRAWN', decided_at = ? WHERE id = ?", (now_utc(), decision_id))
            add_message(conn, decision_id, "System", "SYSTEM", "The applicant declined the offer. Application closed.")
            audit(conn, "client", "CLIENT", "OFFER_DECLINED", decision_id, row["client_id"])
            status = "WITHDRAWN"
        elif action == "ACCEPT":
            offer = aff["offer"]
            dossier["product"]["amount"], dossier["product"]["term_months"] = offer["amount"], offer["term"]
            dossier["flags"] = client_flag_state(conn, row["client_id"])
            result = evaluate(dossier, "FULL")
            if result["outcome"] == "COUNTER_OFFER":   # should not happen; never loop offers
                result["outcome"] = "MANUAL_REVIEW"
            result["accepted_offer"] = offer
            conn.execute("UPDATE decisions SET amount = ?, term_months = ? WHERE id = ?", (offer["amount"], offer["term"], decision_id))
            audit(conn, "client", "CLIENT", "OFFER_ACCEPTED", decision_id, row["client_id"], offer=offer)
            status = apply_result(conn, decision_id, result, dossier)
        else:
            raise HTTPException(status_code=422, detail="action must be ACCEPT or DECLINE")
        conn.commit()
    return {"decision_id": decision_id, "status": status}
