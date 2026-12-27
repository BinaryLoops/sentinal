"""Deterministic orchestration decisions.

The LLM (Milestone 4 investigator) only produces hypotheses and prose. Every
decision that changes a workflow state is computed here from stored facts:
incident severity, investigation confidence/evidence, service tier and
status, related incidents, plan risk/approval and the policy engine result.
No LLM output can grant permission or override the policy engine.
"""

from __future__ import annotations

from typing import Any

from app.models.enums import (
    InvestigationStatus,
    RemediationApprovalStatus,
    RemediationPlanStatus,
    RemediationRiskLevel,
)

SEVERITY_RANK = {"low": 1, "medium": 2, "high": 3, "critical": 4}
TIER_WEIGHT = {"critical": 8, "high": 4, "medium": 2, "standard": 0, "low": 0}
EVIDENCE_QUALITY_STRONG = 3
EVIDENCE_QUALITY_MODERATE = 1


def evidence_quality(investigation: Any) -> tuple[str, int]:
    evidence = investigation.evidence or []
    count = len([item for item in evidence if item])
    if count >= EVIDENCE_QUALITY_STRONG:
        return "strong", count
    if count >= EVIDENCE_QUALITY_MODERATE:
        return "moderate", count
    return "none", count


def evaluate_investigation(investigation: Any, min_confidence: float) -> dict[str, Any]:
    confidence = float(investigation.confidence or 0.0)
    quality, evidence_count = evidence_quality(investigation)
    root_cause = (investigation.likely_root_cause or "").strip()
    status_ok = investigation.status in (
        InvestigationStatus.completed,
        InvestigationStatus.fallback_completed,
    )
    reasons: list[str] = []
    confirmed = True
    if not status_ok:
        confirmed = False
        reasons.append(f"Investigation status is '{investigation.status.value}', not completed.")
    if not root_cause:
        confirmed = False
        reasons.append("No likely root cause was produced.")
    if confidence < min_confidence:
        confirmed = False
        reasons.append(
            f"Root-cause confidence {confidence:.2f} is below the {min_confidence:.2f} threshold; "
            "escalating for human investigation."
        )
    if confirmed:
        reasons.append(
            f"Root cause confirmed with confidence {confidence:.2f} (threshold {min_confidence:.2f})."
        )
        reasons.append(f"Evidence quality is {quality} ({evidence_count} evidence item(s)).")
    return {
        "confirmed": confirmed,
        "confidence": round(confidence, 4),
        "threshold": min_confidence,
        "evidence_quality": quality,
        "evidence_count": evidence_count,
        "investigation_status": investigation.status.value,
        "reasons": reasons,
    }


def evaluate_plan(plan: Any) -> dict[str, Any]:
    decision = plan.policy_decision or {}
    policy_action = decision.get("action") or decision.get("decision") or "unknown"
    reasons = [str(r.get("message", r)) if isinstance(r, dict) else str(r) for r in decision.get("reasons", [])]
    actions = sorted(getattr(plan, "actions", []) or [], key=lambda a: a.sequence)
    risks = [
        {
            "sequence": a.sequence,
            "action_type": a.action_type.value if hasattr(a.action_type, "value") else str(a.action_type),
            "target_name": a.target_name,
            "risk_level": a.risk_level.value if hasattr(a.risk_level, "value") else str(a.risk_level),
            "reversible": bool(a.reversible),
        }
        for a in actions
    ]
    classification: str
    if plan.status == RemediationPlanStatus.pending_approval:
        classification = "requires_approval"
    elif plan.status == RemediationPlanStatus.approved:
        classification = "auto_approved" if policy_action in ("allow", "allowed", "auto_approve") else "approved"
    elif plan.status == RemediationPlanStatus.blocked:
        classification = "policy_denied"
    elif plan.status == RemediationPlanStatus.rejected:
        classification = "rejected"
    elif plan.status == RemediationPlanStatus.expired:
        classification = "expired"
    elif plan.status == RemediationPlanStatus.cancelled:
        classification = "cancelled"
    elif plan.validation_errors:
        classification = "plan_invalid"
    else:
        classification = plan.status.value
    return {
        "classification": classification,
        "plan_status": plan.status.value,
        "policy_action": policy_action,
        "policy_reasons": reasons,
        "risk_level": plan.risk_level.value if isinstance(plan.risk_level, RemediationRiskLevel) else str(plan.risk_level),
        "risk_score": float(plan.risk_score or 0.0),
        "action_count": len(actions),
        "actions": risks,
    }


def approval_state(plan: Any) -> dict[str, Any]:
    approval = getattr(plan, "approval", None)
    if approval is None:
        return {"status": None, "approver": None, "expires_at": None}
    return {
        "status": approval.status.value if hasattr(approval.status, "value") else str(approval.status),
        "approver": approval.approver_email,
        "decided_at": approval.decided_at.isoformat() if approval.decided_at else None,
        "expires_at": approval.expires_at.isoformat() if approval.expires_at else None,
        "same_as_approved": approval.status == RemediationApprovalStatus.approved,
    }


def evaluate_execution_outcome(run: Any) -> dict[str, Any]:
    """Classify a finished execution run + its verification."""
    from app.models.enums import ExecutionRunStatus, RollbackStatus, VerificationStatus

    verification = getattr(run, "verification", None)
    verification_status = (
        verification.status.value if verification is not None and hasattr(verification.status, "value") else None
    )
    outcome = "unknown"
    reasons: list[str] = []
    if run.status == ExecutionRunStatus.succeeded and verification is not None:
        if verification.status == VerificationStatus.passed and verification.outcome_confirmed:
            outcome = "recovered"
            reasons.append("Execution succeeded and recovery verification passed with a confirmed outcome.")
        elif verification.status == VerificationStatus.passed and not verification.outcome_confirmed:
            outcome = "unconfirmed"
            reasons.append("Verification passed but the outcome was not confirmed.")
        else:
            outcome = "verification_failed"
            reasons.append(f"Recovery verification finished as '{verification_status}'.")
    elif run.status == ExecutionRunStatus.rolled_back:
        outcome = "rolled_back"
        reasons.append("Execution was rolled back.")
    elif run.status == ExecutionRunStatus.timed_out:
        outcome = "timed_out"
        reasons.append("Execution timed out.")
    elif run.status == ExecutionRunStatus.cancelled:
        outcome = "cancelled"
        reasons.append("Execution was cancelled.")
    elif run.status == ExecutionRunStatus.rolled_back:
        outcome = "rolled_back"
    else:
        outcome = "execution_failed"
        reasons.append(f"Execution finished as '{run.status.value}'.")
    rollback_status = run.rollback_status.value if hasattr(run.rollback_status, "value") else str(run.rollback_status)
    return {
        "outcome": outcome,
        "execution_status": run.status.value,
        "verification_status": verification_status,
        "rollback_status": rollback_status,
        "rollback_available": run.rollback_status == RollbackStatus.available,
        "reasons": reasons,
    }


def decision_payload(stage: str, action: str, reasons: list[str], **extra: Any) -> dict[str, Any]:
    return {"stage": stage, "action": action, "reasons": reasons, **extra}
