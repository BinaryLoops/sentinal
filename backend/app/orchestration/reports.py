"""Deterministic post-incident report built from persisted workflow facts only."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.enums import RemediationApprovalStatus, WorkflowRunStatus
from app.models.execution import ExecutionRun, ExecutionVerification
from app.models.incident import Incident
from app.models.intelligence import Investigation
from app.models.orchestration import WorkflowRun, WorkflowTransition
from app.models.remediation import RemediationApproval, RemediationPlan
from app.models.service import Service

from app.orchestration.coordinator import find_related


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _seconds(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    return round(max(0.0, (end - start).total_seconds()), 2)


def build_post_incident_report(
    db: Session,
    run: WorkflowRun,
    incident: Incident,
    *,
    now: datetime | None = None,
    resolved_at: datetime | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    transitions = db.scalars(
        select(WorkflowTransition).where(WorkflowTransition.run_id == run.id).order_by(WorkflowTransition.sequence)
    ).all()
    investigation = db.get(Investigation, run.investigation_id) if run.investigation_id else None
    plan = db.get(RemediationPlan, run.plan_id) if run.plan_id else None
    approval = (
        db.scalar(select(RemediationApproval).where(RemediationApproval.plan_id == plan.id)) if plan else None
    )
    execution = db.get(ExecutionRun, run.execution_run_id) if run.execution_run_id else None
    verification = (
        db.scalar(select(ExecutionVerification).where(ExecutionVerification.run_id == execution.id))
        if execution
        else None
    )
    service = db.get(Service, incident.service_id) if incident.service_id else None
    related = find_related(db, incident)
    resolved_ts = resolved_at or incident.resolved_at or now
    severity = incident.severity.value if hasattr(incident.severity, "value") else str(incident.severity)
    tier = service.tier.value if service is not None and hasattr(service.tier, "value") else None

    actions = sorted(getattr(plan, "actions", None) or [], key=lambda a: a.sequence) if plan else []
    steps = sorted(getattr(execution, "steps", None) or [], key=lambda s: s.sequence) if execution else []
    timeline = [
        {
            "sequence": t.sequence,
            "from_state": t.from_state,
            "to_state": t.to_state,
            "action": t.action,
            "actor": t.actor_email,
            "autonomy_level": t.autonomy_level,
            "duration_ms": t.duration_ms,
            "at": _iso(t.created_at),
            "detail": t.detail or {},
        }
        for t in transitions
    ]
    human_decisions = [t for t in transitions if t.actor_email not in ("orchestrator", "system", "")]
    retries = sum(1 for t in transitions if t.action == "retry_scheduled")
    duration_seconds = _seconds(run.started_at, resolved_ts)

    report: dict[str, Any] = {
        "schema_version": 1,
        "generated_at": _iso(now),
        "workflow": {
            "reference": run.reference,
            "state": run.state.value,
            "status": run.status.value,
            "autonomy_level": run.autonomy_level,
            "trigger": run.trigger,
            "started_at": _iso(run.started_at),
            "resolved_at": _iso(resolved_ts),
            "finished_at": _iso(run.finished_at),
            "duration_seconds": duration_seconds,
            "retries": retries,
            "transitions": len(transitions),
        },
        "incident": {
            "number": incident.number,
            "title": incident.title,
            "severity": severity,
            "service": service.name if service is not None else None,
            "service_tier": tier,
            "started_at": _iso(incident.created_at),
            "resolved_at": _iso(resolved_ts),
            "duration_seconds": _seconds(incident.created_at, resolved_ts),
            "related_incidents": related,
            "impacted_dependents": [r for r in related if r["relation"] == "dependents"],
        },
        "root_cause": {
            "hypothesis": investigation.likely_root_cause if investigation else None,
            "confidence": float(investigation.confidence) if investigation and investigation.confidence is not None else None,
            "investigation_status": investigation.status.value if investigation else None,
            "evidence_count": len(investigation.evidence or []) if investigation else 0,
            "investigation_id": str(investigation.id) if investigation else None,
        },
        "remediation": {
            "plan_reference": plan.reference if plan else None,
            "risk_level": plan.risk_level.value if plan and hasattr(plan.risk_level, "value") else None,
            "risk_score": float(plan.risk_score) if plan else None,
            "policy_decision": plan.policy_decision if plan else None,
            "approval_status": (
                approval.status.value if approval and hasattr(approval.status, "value") else None
            ),
            "approved_by": approval.approver_email if approval else None,
            "actions": [
                {
                    "sequence": a.sequence,
                    "action_type": a.action_type.value if hasattr(a.action_type, "value") else str(a.action_type),
                    "target_name": a.target_name,
                    "risk_level": a.risk_level.value if hasattr(a.risk_level, "value") else str(a.risk_level),
                    "reversible": bool(a.reversible),
                    "status": a.status.value if hasattr(a.status, "value") else str(a.status),
                }
                for a in actions
            ],
        },
        "execution": {
            "run_reference": execution.reference if execution else None,
            "status": execution.status.value if execution else None,
            "rollback_status": (
                execution.rollback_status.value if execution and hasattr(execution.rollback_status, "value") else None
            ),
            "steps": [
                {
                    "sequence": s.sequence,
                    "action_type": s.action_type.value if hasattr(s.action_type, "value") else str(s.action_type),
                    "status": s.status.value if hasattr(s.status, "value") else str(s.status),
                    "duration_ms": (
                        int((s.finished_at - s.started_at).total_seconds() * 1000)
                        if s.started_at is not None and s.finished_at is not None
                        else None
                    ),
                }
                for s in steps
            ],
            "verification": {
                "status": (
                    verification.status.value if verification and hasattr(verification.status, "value") else None
                ),
                "outcome_confirmed": bool(verification.outcome_confirmed) if verification else None,
                "regression_detected": bool(verification.regression_detected) if verification else None,
                "summary": verification.summary if verification else None,
            },
        },
        "timeline": timeline,
        "lessons": _lessons(severity, tier, investigation, plan, approval, execution, verification, retries, related),
        "follow_ups": _follow_ups(investigation, plan, approval, verification, related),
        "automation": {
            "autonomy_level": run.autonomy_level,
            "autonomous": len(human_decisions) == 0,
            "human_decisions": [
                {"action": t.action, "actor": t.actor_email, "at": _iso(t.created_at)} for t in human_decisions
            ],
            "duplicate_of": (run.checkpoint or {}).get("duplicate_of"),
            "escalation_reason": run.dead_letter_reason,
            "completed": run.status == WorkflowRunStatus.completed,
        },
    }
    return report


def _lessons(
    severity,
    tier,
    investigation,
    plan,
    approval,
    execution,
    verification,
    retries: int,
    related: list[dict],
) -> list[str]:
    lessons: list[str] = []
    if investigation is not None and investigation.confidence is not None:
        lessons.append(
            f"Root cause was identified with confidence {float(investigation.confidence):.2f} "
            f"from {len(investigation.evidence or [])} evidence item(s)."
        )
    if plan is not None:
        risk = plan.risk_level.value if hasattr(plan.risk_level, "value") else str(plan.risk_level)
        lessons.append(
            f"Remediation used the deterministic planner at {risk} risk ({len(plan.actions or [])} action(s))."
        )
        if approval is not None and approval.status == RemediationApprovalStatus.approved and approval.approver_email:
            lessons.append(f"Plan approval was recorded by {approval.approver_email}.")
    if retries:
        lessons.append(f"The orchestrator retried {retries} time(s) before completing.")
    if verification is not None and verification.regression_detected:
        lessons.append("Verification detected a regression after remediation.")
    if execution is not None and execution.rollback_status.value == "completed":
        lessons.append("Changes were rolled back after remediation did not verify.")
    if related:
        lessons.append(f"{len(related)} related incident(s) were active on the same or dependent services.")
    if severity in ("critical", "high") or tier in ("critical", "high"):
        lessons.append("High-severity incident on a critical or high-tier service; review change controls for this path.")
    return lessons


def _follow_ups(investigation, plan, approval, verification, related: list[dict]) -> list[str]:
    items: list[str] = []
    if investigation is not None and (investigation.missing_information or []):
        items.append("Collect the missing information: " + "; ".join(str(x) for x in investigation.missing_information[:3]))
    if plan is not None and approval is not None and approval.status != RemediationApprovalStatus.approved:
        items.append("Record a formal approval decision for the remediation plan.")
    if verification is not None and not verification.outcome_confirmed:
        items.append("Confirm the recovery outcome with additional telemetry or a manual check.")
    dependents = [r for r in related if r["relation"] == "dependents"]
    if dependents:
        items.append(
            "Check dependent services for impact: " + ", ".join(f"#{r['number']} {r['title']}" for r in dependents[:3])
        )
    return items
