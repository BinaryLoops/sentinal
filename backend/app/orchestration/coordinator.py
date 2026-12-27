"""Multi-incident coordination: priority, grouping, duplicate suppression,
conflict prevention and execution concurrency limits."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.enums import (
    ExecutionRunStatus,
    IncidentStatus,
    RemediationPlanStatus,
    WorkflowRunStatus,
    WorkflowState,
)
from app.models.execution import ExecutionRun
from app.models.incident import Incident
from app.models.intelligence import ServiceDependency
from app.models.orchestration import WorkflowRun
from app.models.remediation import RemediationPlan
from app.models.service import Service
from app.orchestration.decision import SEVERITY_RANK, TIER_WEIGHT

ACTIVE_EXECUTION_STATUSES = {
    ExecutionRunStatus.pending,
    ExecutionRunStatus.validating,
    ExecutionRunStatus.authorized,
    ExecutionRunStatus.executing,
    ExecutionRunStatus.verifying,
    ExecutionRunStatus.rolling_back,
}
ACTIVE_INCIDENT_STATUSES = {
    status for status in IncidentStatus if status not in (IncidentStatus.resolved, IncidentStatus.closed)
}
PRIMARY_HANDLING_STATES = {
    WorkflowState.investigating,
    WorkflowState.root_cause_identified,
    WorkflowState.planning,
    WorkflowState.awaiting_approval,
    WorkflowState.approved,
    WorkflowState.executing,
    WorkflowState.verifying,
    WorkflowState.resolved,
}
EXECUTION_STATES = {WorkflowState.approved, WorkflowState.executing, WorkflowState.verifying}


def _utc(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def priority_for(incident: Incident, service: Service | None, now: datetime) -> int:
    severity = incident.severity.value if hasattr(incident.severity, "value") else str(incident.severity)
    tier = service.tier.value if service is not None and hasattr(service.tier, "value") else "standard"
    age_minutes = max(0, (_utc(now) - _utc(incident.created_at)).total_seconds() / 60)
    age_bonus = min(8, int(age_minutes // 5))
    return SEVERITY_RANK.get(severity, 2) * 10 + TIER_WEIGHT.get(tier, 0) + age_bonus


def group_signature(incident: Incident, category: str | None = None) -> str:
    return f"svc:{incident.service_id or 'unassigned'}:{category or 'pending'}"


def find_related(db: Session, incident: Incident, limit: int = 10) -> list[dict]:
    if incident.service_id is None:
        return []
    dependent_rows = db.execute(
        select(ServiceDependency.service_id, ServiceDependency.depends_on_service_id).where(
            or_(
                ServiceDependency.service_id == incident.service_id,
                ServiceDependency.depends_on_service_id == incident.service_id,
            )
        )
    ).all()
    related_service_ids: dict[uuid.UUID, str] = {}
    for service_id, depends_on_id in dependent_rows:
        if depends_on_id == incident.service_id and service_id != incident.service_id:
            related_service_ids[service_id] = "dependents"
        if service_id == incident.service_id and depends_on_id != incident.service_id:
            related_service_ids[depends_on_id] = "depends_on"
    service_ids = [incident.service_id, *related_service_ids.keys()]
    others = (
        db.scalars(
            select(Incident)
            .where(
                Incident.id != incident.id,
                Incident.service_id.in_(service_ids),
                Incident.status.in_(ACTIVE_INCIDENT_STATUSES),
            )
            .order_by(Incident.created_at.asc())
            .limit(limit)
        )
        .all()
    )
    result: list[dict] = []
    for other in others:
        if other.service_id == incident.service_id:
            relation = "same_service"
        else:
            relation = related_service_ids.get(other.service_id, "related")
        result.append(
            {
                "incident_id": str(other.id),
                "number": other.number,
                "title": other.title,
                "severity": other.severity.value if hasattr(other.severity, "value") else str(other.severity),
                "status": other.status.value if hasattr(other.status, "value") else str(other.status),
                "relation": relation,
            }
        )
    return result


def find_duplicate(db: Session, run: WorkflowRun, incident: Incident) -> WorkflowRun | None:
    """Return an earlier active workflow already handling the same service.

    Only one workflow owns remediation for a service at a time; later
    incidents on that service are suppressed and linked to the primary run.
    """
    if incident.service_id is None:
        return None
    row = db.execute(
        select(WorkflowRun)
        .join(Incident, Incident.id == WorkflowRun.incident_id)
        .where(
            WorkflowRun.id != run.id,
            WorkflowRun.status == WorkflowRunStatus.active,
            WorkflowRun.state.in_(PRIMARY_HANDLING_STATES),
            Incident.service_id == incident.service_id,
            Incident.id != incident.id,
            WorkflowRun.number < run.number,
        )
        .order_by(WorkflowRun.number.asc())
        .limit(1)
    ).scalar_one_or_none()
    return row


def active_execution_count(db: Session) -> int:
    return int(
        db.scalar(
            select(func.count(ExecutionRun.id)).where(ExecutionRun.status.in_(ACTIVE_EXECUTION_STATUSES))
        )
        or 0
    )


def execution_blockers(db: Session, run: WorkflowRun, incident: Incident, settings) -> list[dict]:
    blockers: list[dict] = []
    if incident.service_id is not None:
        conflict = db.execute(
            select(WorkflowRun, Incident)
            .join(Incident, Incident.id == WorkflowRun.incident_id)
            .where(
                WorkflowRun.id != run.id,
                WorkflowRun.status == WorkflowRunStatus.active,
                WorkflowRun.state.in_(EXECUTION_STATES),
                WorkflowRun.execution_run_id.is_not(None),
                Incident.service_id == incident.service_id,
            )
            .limit(1)
        ).first()
        if conflict is not None:
            other_run, other_incident = conflict
            blockers.append(
                {
                    "kind": "conflicting_remediation",
                    "run_reference": other_run.reference,
                    "incident_number": other_incident.number,
                    "message": (
                        f"{other_run.reference} is already executing remediation for this service; "
                        "waiting for it to finish to avoid conflicting changes."
                    ),
                }
            )
    limit = max(1, int(settings.max_concurrent_executions or 1))
    running = active_execution_count(db)
    if running >= limit:
        blockers.append(
            {
                "kind": "concurrency_limit",
                "active": running,
                "limit": limit,
                "message": f"Execution concurrency limit reached ({running}/{limit}); deferring execution.",
            }
        )
    return blockers


def plan_targets_service(db: Session, plan: RemediationPlan | None, service_id: uuid.UUID | None) -> bool:
    if plan is None or service_id is None:
        return False
    incident = db.get(Incident, plan.incident_id)
    return incident is not None and incident.service_id == service_id


def active_plans_for_runs(db: Session, runs: list[WorkflowRun]) -> dict[uuid.UUID, RemediationPlan]:
    plan_ids = [run.plan_id for run in runs if run.plan_id is not None]
    if not plan_ids:
        return {}
    plans = db.scalars(select(RemediationPlan).where(RemediationPlan.id.in_(plan_ids))).all()
    return {plan.id: plan for plan in plans}


def coordination_snapshot(db: Session) -> dict:
    runs = db.scalars(
        select(WorkflowRun).where(WorkflowRun.status == WorkflowRunStatus.active).order_by(WorkflowRun.priority.desc())
    ).all()
    groups: dict[str, list[WorkflowRun]] = {}
    for run in runs:
        key = run.group_key or f"incident:{run.incident_id}"
        groups.setdefault(key, []).append(run)
    return {
        "active_runs": len(runs),
        "groups": [
            {
                "group_key": key,
                "run_references": [run.reference for run in members],
                "states": [run.state.value for run in members],
                "shared_root_cause": len(members) > 1,
            }
            for key, members in groups.items()
        ],
        "shared_root_cause_groups": sum(1 for members in groups.values() if len(members) > 1),
        "queue_depth": int(
            db.scalar(
                select(func.count(WorkflowRun.id)).where(
                    WorkflowRun.status == WorkflowRunStatus.active,
                    WorkflowRun.state != WorkflowState.detected,
                )
            )
            or 0
        ),
        "execution_concurrency": active_execution_count(db),
    }


def plan_expired(plan: RemediationPlan, now: datetime) -> bool:
    return plan.status == RemediationPlanStatus.expired or _utc(plan.expires_at) <= _utc(now)
