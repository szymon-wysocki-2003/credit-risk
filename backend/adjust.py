"""Analyst adjustment of the loan terms (retail-2.4): cut the amount and / or shorten the term.

The engine re-evaluates the stored dossier with the new terms, so instalment, DSTI, DTI, LTI,
the remaining income and the required authority are always the policy's own numbers.
`apply=false` is a dry run for the live preview; `apply=true` stores the new terms and audits them.
"""
import copy
import json
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from backend import policy_config as C
from backend.db import audit, get_conn
from backend.policy import evaluate

router = APIRouter(tags=["analyst"])


class AdjustRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)   # Infinity / NaN from a script never reach the engine
    analyst: str = Field(..., min_length=1, max_length=64)
    amount: float = Field(..., gt=0)
    term_months: int = Field(..., gt=0)
    apply: bool = False
    note: Optional[str] = Field(default=None, max_length=500)


def _summary(result: Dict[str, Any]) -> Dict[str, Any]:
    a = result.get("affordability") or {}
    req = a.get("requested") or {}
    return {
        "outcome": result.get("outcome"), "decisive_code": result.get("decisive_code"),
        "amount": a.get("requested_amount"), "term_months": a.get("requested_term"),
        "instalment": req.get("instalment"), "dsti": req.get("dsti"), "dti": req.get("dti"), "lti": req.get("lti"),
        "disposable": req.get("disposable"), "dsti_limit": a.get("dsti_limit"), "dti_limit": a.get("dti_limit"),
        "lti_limit": a.get("lti_limit"), "lti_applies": a.get("lti_applies"), "max_amount": a.get("max_amount"),
        "required_authority": result.get("required_authority"),
        "required_authority_label": result.get("required_authority_label"),
        "fits": bool(req) and req.get("disposable", 0) >= 0 and req.get("dsti", 1) <= a.get("dsti_limit", 0)
        and (a.get("dti_limit") is None or req.get("dti", 0) <= a["dti_limit"])
        and (not a.get("lti_applies") or a.get("lti_limit") is None or req.get("lti", 0) <= a["lti_limit"]),
    }


@router.post("/decisions/{decision_id}/adjust")
def adjust_terms(decision_id: int, payload: AdjustRequest):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Application #{decision_id} not found")
        if payload.analyst not in C.USERS:
            raise HTTPException(status_code=403, detail="Unknown user.")
        if row["status"] != "IN_REVIEW" or row["assigned_to"] != payload.analyst:
            raise HTTPException(status_code=409, detail="Claim the case first: only the assigned analyst can change the terms.")
        if not row["application_json"]:
            raise HTTPException(status_code=409, detail="This application has no stored dossier to re-evaluate.")
        dossier = json.loads(row["application_json"])
        prod = dossier["product"]
        requested = prod.get("requested_amount", prod["amount"])
        requested_term = prod.get("requested_term", prod["term_months"])
        label, pmin, _pmax, tmin, _tmax, apr, _ = C.PRODUCTS[prod["type"]]
        amount, term = round(payload.amount, -2) if payload.amount >= 1_000 else round(payload.amount), int(payload.term_months)
        if amount > requested:
            raise HTTPException(status_code=422, detail=f"The amount can only be cut: at most the requested {requested:,.0f} PLN.")
        if amount < pmin:
            raise HTTPException(status_code=422, detail=f"{label}: minimum amount is {pmin:,} PLN.")
        to_repay = sum(float(l.get("balance", 0)) for l in dossier.get("bureau", {}).get("loans", []) if l.get("consolidate"))
        if prod["type"] == "CONSOLIDATION" and amount < to_repay:
            raise HTTPException(status_code=422, detail=f"Consolidation: the amount must still repay the chosen debts ({to_repay:,.0f} PLN).")
        if term > requested_term:
            raise HTTPException(status_code=422, detail=f"The term can only be shortened: at most the requested {requested_term} months.")
        if term < tmin:
            raise HTTPException(status_code=422, detail=f"{label}: minimum term is {tmin} months.")
        if apr is None and term != requested_term:
            raise HTTPException(status_code=422, detail=f"{label} is revolving: only the limit can be changed.")

        trial = copy.deepcopy(dossier)
        trial["product"].update(amount=amount, term_months=term, requested_amount=requested, requested_term=requested_term)
        result = evaluate(trial, "FULL")
        out = {"decision_id": decision_id, "requested": {"amount": requested, "term_months": requested_term},
               "applied": False, **_summary(result)}
        if not payload.apply:
            return out
        if amount == row["amount"] and term == row["term_months"]:
            raise HTTPException(status_code=422, detail="Nothing changed.")
        if not out["fits"]:      # affordability limits are never exceptionable (docs/POLICY.md)
            raise HTTPException(status_code=422, detail="These terms break an affordability limit (DSTI, DTI, LTI or income left "
                                                        "after costs). Affordability limits cannot be overridden: choose other terms.")
        result["adjusted_by"] = payload.analyst
        result["original_request"] = {"amount": requested, "term_months": requested_term}
        conn.execute(
            """UPDATE decisions SET amount = ?, term_months = ?, policy_json = ?, application_json = ?,
                   required_authority = ?, risk_grade = ? WHERE id = ?""",
            (amount, term, json.dumps(result), json.dumps(trial), result.get("required_authority"),
             result.get("risk_grade"), decision_id))
        audit(conn, payload.analyst, "ANALYST", "TERMS_ADJUSTED", decision_id, row["client_id"],
              from_amount=row["amount"], to_amount=amount, from_term=row["term_months"], to_term=term,
              instalment=out["instalment"], dsti=out["dsti"], dti=out["dti"], note=(payload.note or "").strip() or None)
        conn.commit()
    return {**out, "applied": True}
