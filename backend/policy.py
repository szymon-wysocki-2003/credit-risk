from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class DecisionStage(str, Enum):
    DATABASE_CHECK = "DATABASE_CHECK"
    OFFER_CAPACITY = "OFFER_CAPACITY"
    DOCUMENT_COMPLETENESS = "DOCUMENT_COMPLETENESS"
    ANALYST_HANDOFF = "ANALYST_HANDOFF"


@dataclass(frozen=True)
class StageResult:
    stage: DecisionStage
    passed: bool
    code: str
    detail: str


@dataclass(frozen=True)
class PolicyEvaluation:
    outcome: str  # "AUTO_REJECT" | "MANUAL_REVIEW"
    panel_eligible: bool
    rejected_at_stage: Optional[str]
    stages: List[StageResult] = field(default_factory=list)
    suspicious_flags: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    policy_version: str = "skeleton-v1"


def _stage_database_check(features: Dict[str, Any]) -> StageResult:
    """Stage 1: DB / bureau checks (placeholder for X delinquencies in Y days)."""
    # TODO: plug in exact DB/bureau lookback rules and hard entry gates.
    return StageResult(
        stage=DecisionStage.DATABASE_CHECK,
        passed=True,
        code="DB_OK",
        detail="Placeholder passed; configure delinquency window rules.",
    )


def _stage_offer_capacity(
    features: Dict[str, Any],
    context: Dict[str, Any],
) -> StageResult:
    """Stage 2: Offer & affordability check (cash loan, consolidation, fallback product)."""
    # TODO: plug in DTI / LTI / disposable income and product-fit formulas.
    _ = (features, context)
    return StageResult(
        stage=DecisionStage.OFFER_CAPACITY,
        passed=True,
        code="OFFER_OK",
        detail="Placeholder passed; configure capacity & product rules.",
    )


def _stage_document_completeness(context: Dict[str, Any]) -> StageResult:
    """Stage 3: Document completeness & verification gate before analyst handoff."""
    docs_complete = bool(context.get("documents_complete", True))
    if not docs_complete:
        return StageResult(
            stage=DecisionStage.DOCUMENT_COMPLETENESS,
            passed=False,
            code="DOCS_INCOMPLETE",
            detail="Missing or unverified documents after completion gate.",
        )
    return StageResult(
        stage=DecisionStage.DOCUMENT_COMPLETENESS,
        passed=True,
        code="DOCS_OK",
        detail="Documents complete and system pre-check positive.",
    )


# --- Document requirements (data only; policy logic to be built later) ---
DOCUMENT_TYPES: Dict[str, str] = {
    "PROOF_OF_INCOME": "Proof of income (employer certificate / payslips)",
    "BANK_STATEMENT": "Bank statement (last 3-6 months)",
    "EMPLOYMENT_CONTRACT": "Employment contract",
    "TAX_RETURN": "Annual tax return (PIT) / revenue ledger (KPiR)",
    "BUSINESS_REGISTRY_EXTRACT": "Business registry extract (CEIDG)",
    "COMPANY_REGISTRY_EXTRACT": "Company registry extract (KRS)",
    "FINANCIAL_STATEMENTS": "Company financial statements (balance sheet, P&L)",
    "OTHER": "Other supporting document",
}

EMPLOYMENT_TYPES: Dict[str, str] = {
    "UOP": "Employment contract (UoP)",
    "JDG": "Sole trader (JDG)",
    "COMPANY": "Company owner / partner (spolka)",
}

REQUIRED_DOCUMENTS: Dict[str, List[str]] = {
    "UOP": ["EMPLOYMENT_CONTRACT", "PROOF_OF_INCOME", "BANK_STATEMENT"],
    "JDG": ["TAX_RETURN", "BUSINESS_REGISTRY_EXTRACT", "BANK_STATEMENT"],
    "COMPANY": ["FINANCIAL_STATEMENTS", "COMPANY_REGISTRY_EXTRACT", "BANK_STATEMENT"],
}


def required_documents(employment_type: str) -> List[str]:
    return list(REQUIRED_DOCUMENTS.get((employment_type or "").upper(), []))


def evaluate_application(
    pd_score: float,
    features: Dict[str, Any],
    thresholds: Dict[str, float],
    context: Optional[Dict[str, Any]] = None,
) -> PolicyEvaluation:
    """
    Autonomous multi-stage policy skeleton:
    - Any hard failure in Stages 1-3 -> AUTO_REJECT, panel_eligible=False (excluded from analyst panel).
    - Passing Stages 1-3 with positive system pre-check -> MANUAL_REVIEW, panel_eligible=True.
    """
    ctx = context or {}
    stages: List[StageResult] = []
    warnings: List[str] = []
    suspicious_flags: List[str] = []

    for stage_fn in (
        lambda: _stage_database_check(features),
        lambda: _stage_offer_capacity(features, ctx),
        lambda: _stage_document_completeness(ctx),
    ):
        res = stage_fn()
        stages.append(res)
        if not res.passed:
            return PolicyEvaluation(
                outcome="AUTO_REJECT",
                panel_eligible=False,
                rejected_at_stage=res.stage.value,
                stages=stages,
                suspicious_flags=suspicious_flags,
                warnings=warnings,
            )

    # Suspicious / borderline triggers routed to analyst once docs are complete
    review_max = thresholds.get("manual_review_max_pd", 0.07)
    if pd_score >= review_max:
        suspicious_flags.append("PD_ABOVE_REVIEW_THRESHOLD")

    stages.append(
        StageResult(
            stage=DecisionStage.ANALYST_HANDOFF,
            passed=True,
            code="QUEUED_MANUAL_REVIEW",
            detail="Passed automated stages; routed to analyst with MANUAL_REVIEW.",
        )
    )

    return PolicyEvaluation(
        outcome="MANUAL_REVIEW",
        panel_eligible=True,
        rejected_at_stage=None,
        stages=stages,
        suspicious_flags=suspicious_flags,
        warnings=warnings,
    )