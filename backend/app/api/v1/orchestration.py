from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, DbSession
from app.core.exceptions import BadRequestError, ForbiddenError, NotFoundError
from app.models.enums import WorkflowRunStatus, WorkflowState
from app.models.execution import ExecutionRun
from app.models.incident import Incident
from app.models.orchestration import WorkflowDeadLetter, WorkflowRun, WorkflowTransition
from app.models.remediation import RemediationPlan
from app.models.service import Service
from app.models.user import User
from app.orchestration import engine, metrics, runtime
from app.orchestration.states import AUTONOMY_LABELS, STATE_LABELS
from app.schemas.orchestration import (
    OrchestrationSettingsUpdate,
    OrchestrationTickRequest,
    WorkflowCancelRequest,
)
from app.security.permissions import Permission, has_permission

router = APIRouter(prefix="/orchestration", tags=["orchestration"])


def _require_admin(actor: User, action: str) -> None:
    if not has_permission(actor, Permission.ORCHESTRATION_ADMIN):
        raise ForbiddenError(f"Only administrators can {action}.")


def _require_operator(actor: User, action: str) -> None:
    if not has_permission(actor, Permission.ORCHESTRATION_OPERATE):
        raise ForbiddenError(f"Only administrators and operators can {action}.")


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def serialize_transition(t: WorkflowTransition) -> dict[str, Any]:
    return {
        "id": str(t.id),
        "sequence": t.sequence,
        "from_state": t.from_state,
        "from_state_label": STATE_LABELS.get(t.from_state or "", t.from_state),
        "to_state": t.to_state,
        "to_state_label": STATE_LABELS.get(t.to_state, t.to_state),
        "action": t.action,
        "actor_email": t.actor_email,
        "autonomy_level": t.autonomy_level,
        "autonomy_label": AUTONOMY_LABELS.get(t.autonomy_level, str(t.autonomy_level)),
        "duration_ms": t.duration_ms,
        "detail": t.detail or {},
        "created_at": _iso(t.created_at),
    }


def serialize_dead_letter(dl: WorkflowDeadLetter, resolver_email: str | None = None) -> dict[str, Any]:
    return {
        "id": str(dl.id),
        "run_id": str(dl.run_id),
        "incident_id": str(dl.incident_id),
        "state": dl.state,
        "state_label": STATE_LABELS.get(dl.state, dl.state),
        "reason": dl.reason,
        "attempts": dl.attempts,
        "detail": dl.detail or {},
        "created_at": _iso(dl.created_at),
        "resolved_at": _iso(dl.resolved_at),
        "resolved_by": resolver_email,
    }


def serialize_run(
    db: Session,
    run: WorkflowRun,
    *,
    include_detail: bool = False,
    incident: Incident | None = None,
    service: Service | None = None,
) -> dict[str, Any]:
    incident = incident or db.get(Incident, run.incident_id)
    service = service or (db.get(Service, incident.service_id) if incident and incident.service_id else None)
    payload: dict[str, Any] = {
        "id": str(run.id),
        "reference": run.reference,
        "incident_id": str(run.incident_id),
        "incident_number": incident.number if incident else None,
        "incident_title": incident.title if incident else None,
        "incident_severity": incident.severity.value if incident and hasattr(incident.severity, "value") else None,
        "incident_status": incident.status.value if incident and hasattr(incident.status, "value") else None,
        "service_id": str(incident.service_id) if incident and incident.service_id else None,
        "service_name": service.name if service is not None else None,
        "state": run.state.value,
        "state_label": STATE_LABELS.get(run.state.value, run.state.value),
        "status": run.status.value,
        "autonomy_level": run.autonomy_level,
        "autonomy_label": AUTONOMY_LABELS.get(run.autonomy_level, str(run.autonomy_level)),
        "priority": run.priority,
        "group_key": run.group_key,
        "trigger": run.trigger,
        "investigation_id": str(run.investigation_id) if run.investigation_id else None,
        "plan_id": str(run.plan_id) if run.plan_id else None,
        "execution_run_id": str(run.execution_run_id) if run.execution_run_id else None,
        "attempts": run.attempts,
        "max_attempts": run.max_attempts,
        "checkpoint": run.checkpoint or {},
        "decision": run.decision or {},
        "report": run.report,
        "last_error": run.last_error,
        "dead_letter_reason": run.dead_letter_reason,
        "next_run_at": _iso(run.next_run_at),
        "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at),
        "created_at": _iso(run.created_at),
        "terminal": run.terminal,
    }
    if include_detail:
        plan = db.get(RemediationPlan, run.plan_id) if run.plan_id else None
        execution = db.get(ExecutionRun, run.execution_run_id) if run.execution_run_id else None
        payload["timeline"] = [serialize_transition(t) for t in sorted(run.transitions, key=lambda t: t.sequence)]
        payload["dead_letters"] = [serialize_dead_letter(dl) for dl in sorted(run.dead_letters, key=lambda d: d.created_at, reverse=True)]
        payload["plan"] = (
            {
                "id": str(plan.id),
                "reference": plan.reference,
                "status": plan.status.value if hasattr(plan.status, "value") else str(plan.status),
                "risk_level": plan.risk_level.value if hasattr(plan.risk_level, "value") else str(plan.risk_level),
                "risk_score": plan.risk_score,
                "expires_at": _iso(plan.expires_at),
            }
            if plan is not None
            else None
        )
        payload["execution"] = (
            {
                "id": str(execution.id),
                "reference": execution.reference,
                "status": execution.status.value if hasattr(execution.status, "value") else str(execution.status),
                "rollback_status": execution.rollback_status.value if hasattr(execution.rollback_status, "value") else str(execution.rollback_status),
            }
            if execution is not None
            else None
        )
    return payload


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


@router.get("/settings", summary="Get orchestrator settings, autonomy level and stage definitions")
def get_settings_endpoint(db: DbSession, current_user: CurrentUser):
    row = engine.get_settings_row(db)
    return {
        "settings": engine.settings_payload(row),
        "states": [{"state": state.value, "label": STATE_LABELS[state.value]} for state in WorkflowState],
    }


@router.patch("/settings", summary="Update orchestrator settings (admin)")
def update_settings_endpoint(payload: OrchestrationSettingsUpdate, db: DbSession, current_user: CurrentUser):
    _require_admin(current_user, "update orchestration settings")
    row = engine.update_settings(db, payload.model_dump(exclude_unset=True, exclude_none=True), current_user)
    return {"settings": engine.settings_payload(row)}


# ---------------------------------------------------------------------------
# Workflow queries
# ---------------------------------------------------------------------------


@router.get("/runs", summary="List workflow runs")
def list_runs(
    db: DbSession,
    current_user: CurrentUser,
    status_filter: str | None = Query(default=None, alias="status"),
    state: str | None = None,
    incident_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
):
    query = (
        select(WorkflowRun, Incident, Service)
        .outerjoin(Incident, Incident.id == WorkflowRun.incident_id)
        .outerjoin(Service, Service.id == Incident.service_id)
        .order_by(WorkflowRun.created_at.desc())
        .limit(limit)
    )
    if status_filter:
        if status_filter not in {s.value for s in WorkflowRunStatus}:
            raise BadRequestError(f"Unknown workflow status '{status_filter}'")
        query = query.where(WorkflowRun.status == WorkflowRunStatus(status_filter))
    if state:
        if state not in {s.value for s in WorkflowState}:
            raise BadRequestError(f"Unknown workflow state '{state}'")
        query = query.where(WorkflowRun.state == WorkflowState(state))
    if incident_id:
        query = query.where(WorkflowRun.incident_id == incident_id)
    rows = db.execute(query).all()
    return {"items": [serialize_run(db, run, incident=incident, service=service) for run, incident, service in rows], "total": len(rows)}


@router.get("/runs/{run_id}", summary="Get a workflow run with timeline, dead letters and report")
def get_run(run_id: uuid.UUID, db: DbSession, current_user: CurrentUser):
    run = engine.load_run(db, run_id)
    return serialize_run(db, run, include_detail=True)


@router.get("/incidents/{incident_id}/workflow", summary="Get the workflow run for an incident (or null)")
def get_incident_workflow(incident_id: uuid.UUID, db: DbSession, current_user: CurrentUser):
    incident = db.get(Incident, incident_id)
    if incident is None:
        raise NotFoundError("Incident not found")
    run = engine.run_for_incident(db, incident_id)
    if run is None:
        return {"workflow": None}
    return {"workflow": serialize_run(db, run, include_detail=True, incident=incident)}


@router.post(
    "/incidents/{incident_id}/start",
    status_code=status.HTTP_201_CREATED,
    summary="Create and immediately advance a workflow for an incident (operator/admin)",
)
def start_incident_workflow(incident_id: uuid.UUID, db: DbSession, current_user: CurrentUser):
    _require_operator(current_user, "start incident workflows")
    incident = db.get(Incident, incident_id)
    if incident is None:
        raise NotFoundError("Incident not found")
    run = engine.start_workflow(db, incident, actor=current_user, trigger="manual")
    run = engine.advance(db, run.id, actor=current_user)
    return serialize_run(db, run, include_detail=True)


@router.post("/runs/{run_id}/advance", summary="Advance a workflow by one tick now (operator/admin)")
def advance_run_endpoint(run_id: uuid.UUID, db: DbSession, current_user: CurrentUser):
    _require_operator(current_user, "advance workflows")
    run = engine.advance(db, run_id, actor=current_user)
    return serialize_run(db, run, include_detail=True)


@router.post("/runs/{run_id}/retry", summary="Resume a failed or escalated workflow from its dead letter (operator/admin)")
def retry_run_endpoint(run_id: uuid.UUID, db: DbSession, current_user: CurrentUser):
    _require_operator(current_user, "retry workflows")
    run = engine.resume_run(db, run_id, current_user)
    return serialize_run(db, run, include_detail=True)


@router.post("/runs/{run_id}/cancel", summary="Cancel an active workflow (operator/admin)")
def cancel_run_endpoint(
    run_id: uuid.UUID,
    payload: WorkflowCancelRequest,
    db: DbSession,
    current_user: CurrentUser,
):
    _require_operator(current_user, "cancel workflows")
    run = engine.cancel_workflow(db, run_id, current_user, note=payload.note)
    return serialize_run(db, run, include_detail=True)


@router.post("/tick", summary="Run one orchestrator pass now (admin)")
def tick_endpoint(payload: OrchestrationTickRequest, db: DbSession, current_user: CurrentUser):
    _require_admin(current_user, "run an orchestration tick")
    return engine.tick(
        db,
        now=payload.now,
        worker=f"manual:{current_user.email}",
        limit=payload.limit,
        include_discovery=payload.include_discovery,
    )


@router.get("/dead-letters", summary="List workflow dead letters")
def list_dead_letters(db: DbSession, current_user: CurrentUser, open_only: bool = True, limit: int = Query(default=50, ge=1, le=200)):
    query = select(WorkflowDeadLetter).order_by(WorkflowDeadLetter.created_at.desc()).limit(limit)
    if open_only:
        query = query.where(WorkflowDeadLetter.resolved_at.is_(None))
    rows = db.scalars(query).all()
    return {"items": [serialize_dead_letter(dl) for dl in rows], "total": len(rows)}


# ---------------------------------------------------------------------------
# Operations Center, metrics and health
# ---------------------------------------------------------------------------


@router.get("/overview", summary="Operations Center: live orchestration state")
def overview(db: DbSession, current_user: CurrentUser, limit: int = Query(default=25, ge=1, le=100)):
    settings = engine.get_settings_row(db)
    rows = db.execute(
        select(WorkflowRun, Incident, Service)
        .outerjoin(Incident, Incident.id == WorkflowRun.incident_id)
        .outerjoin(Service, Service.id == Incident.service_id)
        .where(WorkflowRun.status == WorkflowRunStatus.active)
        .order_by(WorkflowRun.priority.desc(), WorkflowRun.created_at.asc())
        .limit(limit)
    ).all()
    active = [serialize_run(db, run, incident=incident, service=service) for run, incident, service in rows]

    failed_rows = db.execute(
        select(WorkflowRun, Incident, Service)
        .outerjoin(Incident, Incident.id == WorkflowRun.incident_id)
        .outerjoin(Service, Service.id == Incident.service_id)
        .where(WorkflowRun.status.in_((WorkflowRunStatus.failed, WorkflowRunStatus.escalated)))
        .order_by(WorkflowRun.finished_at.desc())
        .limit(10)
    ).all()
    attention = [serialize_run(db, run, incident=incident, service=service) for run, incident, service in failed_rows]

    recent = db.execute(
        select(WorkflowTransition, WorkflowRun, Incident)
        .join(WorkflowRun, WorkflowRun.id == WorkflowTransition.run_id)
        .join(Incident, Incident.id == WorkflowRun.incident_id)
        .order_by(WorkflowTransition.created_at.desc(), WorkflowTransition.sequence.desc())
        .limit(30)
    ).all()
    recent_activity = [
        {
            **serialize_transition(t),
            "run_reference": run.reference,
            "incident_id": str(incident.id),
            "incident_number": incident.number,
            "incident_title": incident.title,
        }
        for t, run, incident in recent
    ]

    dead_letters = db.scalars(
        select(WorkflowDeadLetter)
        .where(WorkflowDeadLetter.resolved_at.is_(None))
        .order_by(WorkflowDeadLetter.created_at.desc())
        .limit(25)
    ).all()

    return {
        "settings": engine.settings_payload(settings) if settings else None,
        "overview": {
            "active_workflows": active,
            "requires_attention": attention,
            "awaiting_approval": [w for w in active if w["state"] == WorkflowState.awaiting_approval.value],
            "escalated": [w for w in active if w["state"] == WorkflowState.escalated.value],
            "recent_activity": recent_activity,
            "dead_letters": [serialize_dead_letter(dl) for dl in dead_letters],
        },
        "metrics": metrics.collect_metrics(db),
        "health": metrics.health(db),
    }


@router.get("/metrics", summary="Orchestrator metrics: stage, workflow, failure, latency and queue")
def metrics_endpoint(db: DbSession, current_user: CurrentUser):
    return metrics.collect_metrics(db)


@router.get("/health", summary="Orchestrator worker health")
def health_endpoint(db: DbSession, current_user: CurrentUser):
    payload = metrics.health(db)
    payload["runtime"] = runtime.snapshot()
    return payload
