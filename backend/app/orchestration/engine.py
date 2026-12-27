"""Durable autonomous operations orchestrator.

A workflow run per incident moves through an explicit state machine. Every
step re-reads persisted state, makes a deterministic decision, calls the
existing SENTINEL subsystem for the work (investigator, planner, executor),
and commits a transition to the append-only ledger. A worker crash loses at
most the in-flight call: lease expiry lets another tick resume from the
persisted state, and external calls are guarded by deterministic
idempotency keys.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.exceptions import AppError, BadRequestError, ConflictError, NotFoundError
from app.execution.rollback import request_rollback
from app.execution.service import advance_run, cancel_execution_run, create_execution_run
from app.models.enums import (
    AutonomyLevel,
    ExecutionRunStatus,
    IncidentEventType,
    IncidentStatus,
    InvestigationStatus,
    RemediationPlanStatus,
    RollbackStatus,
    WorkflowRunStatus,
    WorkflowState as S,
)
from app.models.execution import ExecutionRun, ExecutionVerification
from app.models.incident import Incident, IncidentEvent
from app.models.intelligence import Investigation
from app.models.orchestration import OrchestrationSettings, WorkflowDeadLetter, WorkflowRun, WorkflowTransition
from app.models.remediation import RemediationApproval, RemediationPlan
from app.models.service import Service
from app.models.user import User
from app.orchestration import coordinator, decision, reports, runtime
from app.orchestration.states import (
    AUTONOMY_DESCRIPTIONS,
    AUTONOMY_LABELS,
    STAGE_TIMEOUT_STATES,
    TERMINAL_STATES,
    TERMINAL_STATUS_BY_STATE,
    VALID_AUTONOMY_LEVELS,
    transition_allowed,
)
from app.remediation.service import cancel_plan, generate_plan
from app.services.ai_investigator import AIInvestigator
from app.services.incident_rules import ALLOWED_TRANSITIONS as INCIDENT_TRANSITIONS

logger = logging.getLogger("sentinel.orchestration")

SYSTEM_EMAIL = "orchestrator@sentinel.local"
SELF_TRANSITION_ACTIONS = {"retry_scheduled", "rollback_requested", "waiting"}
ACTIVE_EXECUTION_STATUSES = coordinator.ACTIVE_EXECUTION_STATUSES


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _utc(value: datetime | None) -> datetime:
    if value is None:
        return utcnow()
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def system_actor() -> Any:
    """A non-persisted operator identity for autonomous actions.

    The orchestrator acts under its own audit identity; it cannot approve
    plans or override policy decisions, so no user account or credential is
    involved.
    """
    return SimpleNamespace(id=None, email=SYSTEM_EMAIL, role="operator", full_name="SENTINEL Orchestrator", is_active=True)


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


def get_settings_row(db: Session, *, create: bool = True) -> OrchestrationSettings | None:
    row = db.get(OrchestrationSettings, 1)
    if row is not None or not create:
        return row
    row = OrchestrationSettings(id=1)
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        row = db.scalar(
            select(OrchestrationSettings).where(OrchestrationSettings.id == 1).execution_options(populate_existing=True)
        )
        return row
    db.commit()
    return db.scalar(
        select(OrchestrationSettings).where(OrchestrationSettings.id == 1).execution_options(populate_existing=True)
    )


def settings_payload(row: OrchestrationSettings) -> dict[str, Any]:
    return {
        "enabled": row.enabled,
        "autonomy_level": row.autonomy_level,
        "autonomy_label": AUTONOMY_LABELS.get(row.autonomy_level, str(row.autonomy_level)),
        "autonomy_description": AUTONOMY_DESCRIPTIONS.get(row.autonomy_level, ""),
        "autonomy_levels": [
            {"level": level, "label": AUTONOMY_LABELS[level], "description": AUTONOMY_DESCRIPTIONS[level]}
            for level in VALID_AUTONOMY_LEVELS
        ],
        "worker_interval_seconds": row.worker_interval_seconds,
        "max_concurrent_executions": row.max_concurrent_executions,
        "max_attempts": row.max_attempts,
        "stage_timeout_seconds": row.stage_timeout_seconds,
        "retry_backoff_seconds": row.retry_backoff_seconds,
        "min_rca_confidence": row.min_rca_confidence,
        "approval_wait_minutes": row.approval_wait_minutes,
        "lease_seconds": row.lease_seconds,
        "updated_by": str(row.updated_by) if row.updated_by else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


SETTINGS_FIELDS = {
    "enabled",
    "autonomy_level",
    "worker_interval_seconds",
    "max_concurrent_executions",
    "max_attempts",
    "stage_timeout_seconds",
    "retry_backoff_seconds",
    "min_rca_confidence",
    "approval_wait_minutes",
    "lease_seconds",
}


def update_settings(db: Session, payload: dict[str, Any], actor: User) -> OrchestrationSettings:
    row = get_settings_row(db)
    if row is None:
        raise NotFoundError("Orchestration settings not found")
    data = {k: v for k, v in payload.items() if k in SETTINGS_FIELDS and v is not None}
    if "autonomy_level" in data and int(data["autonomy_level"]) not in VALID_AUTONOMY_LEVELS:
        raise BadRequestError("autonomy_level must be between 0 and 4")
    for field in ("worker_interval_seconds", "max_concurrent_executions", "max_attempts", "stage_timeout_seconds", "lease_seconds"):
        if field in data and int(data[field]) < 1:
            raise BadRequestError(f"{field} must be at least 1")
    for field in ("retry_backoff_seconds", "approval_wait_minutes"):
        if field in data and int(data[field]) < 0:
            raise BadRequestError(f"{field} cannot be negative")
    if "min_rca_confidence" in data and not 0 <= float(data["min_rca_confidence"]) <= 1:
        raise BadRequestError("min_rca_confidence must be between 0 and 1")
    for key, value in data.items():
        setattr(row, key, int(value) if key in ("autonomy_level", "worker_interval_seconds", "max_concurrent_executions", "max_attempts", "stage_timeout_seconds", "retry_backoff_seconds", "approval_wait_minutes", "lease_seconds") else value)
    row.updated_by = actor.id if isinstance(actor, User) else None
    db.flush()
    db.commit()
    return row


# ---------------------------------------------------------------------------
# Loaders
# ---------------------------------------------------------------------------


def load_run(db: Session, run_id: uuid.UUID) -> WorkflowRun:
    run = db.scalar(
        select(WorkflowRun)
        .where(WorkflowRun.id == run_id)
        .options(selectinload(WorkflowRun.transitions), selectinload(WorkflowRun.dead_letters))
        .execution_options(populate_existing=True)
    )
    if run is None:
        raise NotFoundError("Workflow run not found")
    return run


def run_for_incident(db: Session, incident_id: uuid.UUID) -> WorkflowRun | None:
    return db.scalar(
        select(WorkflowRun)
        .where(WorkflowRun.incident_id == incident_id)
        .options(selectinload(WorkflowRun.transitions), selectinload(WorkflowRun.dead_letters))
        .execution_options(populate_existing=True)
    )


def _load_plan(db: Session, plan_id: uuid.UUID | None) -> RemediationPlan | None:
    if plan_id is None:
        return None
    plan = db.scalar(
        select(RemediationPlan)
        .where(RemediationPlan.id == plan_id)
        .options(
            selectinload(RemediationPlan.actions),
            selectinload(RemediationPlan.approval),
        )
        .execution_options(populate_existing=True)
    )
    if plan is not None:
        # Approvals are decided through their own request/session; always attach a fresh row.
        approval = db.scalar(
            select(RemediationApproval)
            .where(RemediationApproval.plan_id == plan_id)
            .execution_options(populate_existing=True)
        )
        plan.__dict__["approval"] = approval
    return plan


def _load_execution(db: Session, run_id: uuid.UUID | None) -> ExecutionRun | None:
    if run_id is None:
        return None
    run = db.scalar(select(ExecutionRun).where(ExecutionRun.id == run_id).execution_options(populate_existing=True))
    if run is not None:
        verification = db.scalar(
            select(ExecutionVerification)
            .where(ExecutionVerification.run_id == run_id)
            .execution_options(populate_existing=True)
        )
        # Attach fresh verification for the decision helper without relying on stale relationship state.
        run.__dict__["verification"] = verification
    return run


def _load_investigation(db: Session, investigation_id: uuid.UUID | None) -> Investigation | None:
    if investigation_id is None:
        return None
    return db.scalar(
        select(Investigation).where(Investigation.id == investigation_id).execution_options(populate_existing=True)
    )


# ---------------------------------------------------------------------------
# Ledger
# ---------------------------------------------------------------------------


def _next_sequence(db: Session, run_id: uuid.UUID) -> int:
    value = db.scalar(select(WorkflowTransition.sequence).where(WorkflowTransition.run_id == run_id).order_by(WorkflowTransition.sequence.desc()).limit(1))
    return int(value or 0) + 1


def _record_transition(
    db: Session,
    run: WorkflowRun,
    to_state: S,
    action: str,
    *,
    detail: dict[str, Any] | None = None,
    actor: Any = None,
    actor_email: str | None = None,
    actor_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> WorkflowTransition:
    now = _utc(now)
    from_state = run.state
    if run.status != WorkflowRunStatus.active:
        allowed = to_state.value == (detail or {}).get("resume_state") and action == "operator_retry"
        if not allowed:
            raise ConflictError(f"Workflow {run.reference} is already terminal ({run.status.value}).")
    elif not (
        (from_state in (None, S.detected) and to_state == S.detected and action == "created")
        or transition_allowed(from_state, to_state)
        or (from_state == to_state and action in SELF_TRANSITION_ACTIONS)
        or (action == "operator_retry" and to_state.value == (detail or {}).get("resume_state"))
    ):
        raise ConflictError(f"Transition {from_state.value} -> {to_state.value} ({action}) is not allowed.")

    previous = db.scalar(
        select(WorkflowTransition)
        .where(WorkflowTransition.run_id == run.id)
        .order_by(WorkflowTransition.sequence.desc())
        .limit(1)
    )
    duration_ms = None
    if previous is not None and previous.created_at is not None:
        duration_ms = max(0, int((now - _utc(previous.created_at)).total_seconds() * 1000))

    if actor_id is None and isinstance(actor, User):
        actor_id = actor.id
    if actor_email is None:
        actor_email = getattr(actor, "email", None) or SYSTEM_EMAIL

    payload = dict(detail or {})
    payload.setdefault("reasons", [])
    transition = WorkflowTransition(
        run_id=run.id,
        sequence=_next_sequence(db, run.id),
        from_state=from_state.value if from_state is not None else None,
        to_state=to_state.value,
        action=action,
        actor_id=actor_id,
        actor_email=actor_email,
        autonomy_level=run.autonomy_level,
        detail=payload,
        duration_ms=duration_ms,
        created_at=now,
    )
    db.add(transition)
    run.state = to_state
    if to_state in TERMINAL_STATES:
        run.status = TERMINAL_STATUS_BY_STATE[to_state]
        run.finished_at = now
        run.lease_owner = None
        run.lease_expires_at = None
    run.next_run_at = now
    _incident_event(
        db,
        run.incident_id,
        f"{run.reference}: {from_state.value if from_state else 'new'} → {to_state.value} ({action}).",
        metadata={
            "run_id": str(run.id),
            "run_reference": run.reference,
            "from_state": from_state.value if from_state else None,
            "to_state": to_state.value,
            "action": action,
            "reasons": payload.get("reasons", []),
            "actor": actor_email,
        },
    )
    db.flush()
    return transition


def _incident_event(db: Session, incident_id: uuid.UUID, message: str, *, metadata: dict, actor_id: uuid.UUID | None = None, event_type: IncidentEventType = IncidentEventType.workflow_transition) -> None:
    db.add(
        IncidentEvent(
            incident_id=incident_id,
            event_type=event_type,
            message=message,
            actor_id=actor_id,
            event_metadata=metadata,
        )
    )


def _dead_letter(db: Session, run: WorkflowRun, reason: str, detail: dict[str, Any], now: datetime) -> WorkflowDeadLetter:
    existing = db.scalar(
        select(WorkflowDeadLetter).where(
            WorkflowDeadLetter.run_id == run.id,
            WorkflowDeadLetter.reason == reason,
            WorkflowDeadLetter.resolved_at.is_(None),
        )
    )
    if existing is not None:
        return existing
    stage = detail.get("stage") if isinstance(detail, dict) else None
    item = WorkflowDeadLetter(
        run_id=run.id,
        incident_id=run.incident_id,
        state=str(stage or run.state.value),
        reason=reason,
        detail=detail,
        attempts=int((run.checkpoint or {}).get("retry_total", 0)) + 1,
    )
    db.add(item)
    run.dead_letter_reason = reason
    db.flush()
    return item


def _checkpoint(run: WorkflowRun) -> dict[str, Any]:
    if run.checkpoint is None:
        run.checkpoint = {}
    checkpoint = dict(run.checkpoint)
    checkpoint.setdefault("retries", {})
    return checkpoint


def _save_checkpoint(run: WorkflowRun, checkpoint: dict[str, Any]) -> None:
    run.checkpoint = checkpoint
    from sqlalchemy.orm.attributes import flag_modified

    flag_modified(run, "checkpoint")


def _set_decision(run: WorkflowRun, stage: str, action: str, reason_list: list[str], **extra: Any) -> dict[str, Any]:
    extra = {k: v for k, v in extra.items() if k != "reasons"}
    payload = decision.decision_payload(stage, action, reason_list, **extra)
    run.decision = payload
    from sqlalchemy.orm.attributes import flag_modified

    flag_modified(run, "decision")
    return payload


# ---------------------------------------------------------------------------
# Workflow creation and discovery
# ---------------------------------------------------------------------------


def start_workflow(
    db: Session,
    incident: Incident,
    *,
    actor: User | None = None,
    trigger: str = "manual",
    settings: OrchestrationSettings | None = None,
    now: datetime | None = None,
) -> WorkflowRun:
    now = _utc(now)
    existing = run_for_incident(db, incident.id)
    if existing is not None:
        return existing
    settings = settings or get_settings_row(db)
    service = db.get(Service, incident.service_id) if incident.service_id else None
    run = WorkflowRun(
        incident_id=incident.id,
        state=S.detected,
        status=WorkflowRunStatus.active,
        autonomy_level=settings.autonomy_level if settings else 0,
        priority=coordinator.priority_for(incident, service, now),
        group_key=coordinator.group_signature(incident),
        trigger=trigger,
        max_attempts=settings.max_attempts if settings else 3,
        attempts=0,
        checkpoint={},
        decision={},
        next_run_at=now,
        created_by=actor.id if isinstance(actor, User) else None,
    )
    try:
        with db.begin_nested():
            db.add(run)
            db.flush()
    except IntegrityError:
        existing = run_for_incident(db, incident.id)
        if existing is not None:
            return existing
        raise
    db.refresh(run)
    label = AUTONOMY_LABELS.get(run.autonomy_level, str(run.autonomy_level))
    _record_transition(
        db,
        run,
        S.detected,
        "created",
        detail={
            "reasons": [
                f"Workflow created by {trigger} trigger at autonomy level {run.autonomy_level} ({label}).",
                "Priority " + str(run.priority) + " from incident severity, service tier and age.",
            ],
            "priority": run.priority,
            "trigger": trigger,
        },
        actor_id=actor.id if isinstance(actor, User) else None,
        actor_email=actor.email if isinstance(actor, User) else SYSTEM_EMAIL,
        now=now,
    )
    db.commit()
    return load_run(db, run.id)


def discover_incidents(db: Session, *, now: datetime | None = None, limit: int = 50) -> list[WorkflowRun]:
    now = _utc(now)
    settings = get_settings_row(db)
    if settings is not None and not settings.enabled:
        return []
    incident_ids = db.scalars(
        select(Incident.id)
        .outerjoin(WorkflowRun, WorkflowRun.incident_id == Incident.id)
        .where(
            WorkflowRun.id.is_(None),
            Incident.status.notin_((IncidentStatus.resolved, IncidentStatus.closed)),
        )
        .order_by(Incident.created_at.asc())
        .limit(limit)
    ).all()
    created: list[WorkflowRun] = []
    for incident_id in incident_ids:
        incident = db.get(Incident, incident_id)
        if incident is None:
            continue
        run = start_workflow(db, incident, trigger="auto", settings=settings, now=now)
        created.append(run)
    return created


# ---------------------------------------------------------------------------
# Incidents and external systems
# ---------------------------------------------------------------------------


def _set_incident_status(
    db: Session,
    incident: Incident,
    new_status: IncidentStatus,
    message: str,
    now: datetime,
    *,
    actor_id: uuid.UUID | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    old = incident.status
    if old == new_status:
        return
    if new_status not in INCIDENT_TRANSITIONS.get(old, set()):
        raise ConflictError(f"Incident transition {old.value} -> {new_status.value} is not allowed.")
    incident.status = new_status
    if new_status == IncidentStatus.resolved:
        incident.resolved_at = now
    elif new_status == IncidentStatus.closed:
        incident.closed_at = now
    db.add(
        IncidentEvent(
            incident_id=incident.id,
            event_type=IncidentEventType.status_changed,
            message=message,
            from_status=old,
            to_status=new_status,
            actor_id=actor_id,
            event_metadata={"source": "orchestrator", **(metadata or {})},
        )
    )


def _investigation_category(investigation: Investigation | None) -> str:
    if investigation is None:
        return "pending"
    for hypothesis in investigation.hypotheses or []:
        if isinstance(hypothesis, dict):
            category = hypothesis.get("category") or hypothesis.get("type")
            if category:
                return str(category)[:48]
    if investigation.likely_root_cause:
        words = [w.strip(".,:;").lower() for w in investigation.likely_root_cause.split()[:4] if w.strip(".,:;")]
        if words:
            return "-".join(words)[:48]
    return "pending"


def _find_existing_investigation(db: Session, incident_id: uuid.UUID) -> Investigation | None:
    return db.scalar(
        select(Investigation)
        .where(
            Investigation.incident_id == incident_id,
            Investigation.status.in_((InvestigationStatus.completed, InvestigationStatus.fallback_completed)),
        )
        .order_by(Investigation.created_at.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )


def _latest_investigation(db: Session, incident_id: uuid.UUID) -> Investigation | None:
    return db.scalar(
        select(Investigation)
        .where(Investigation.incident_id == incident_id)
        .order_by(Investigation.created_at.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )


# ---------------------------------------------------------------------------
# State handlers. Each returns True when the workflow progressed and False
# when it is waiting on an external condition (approval, execution, policy).
# ---------------------------------------------------------------------------


def _step_detected(db, run, incident, settings, now, worker, actor) -> bool:
    if not settings.enabled or run.autonomy_level < AutonomyLevel.investigate.value:
        _set_decision(
            run,
            "detected",
            "observe",
            [
                "Autonomy level 0 (Observe): the incident is monitored and displayed; no workflow action is taken."
                if run.autonomy_level == 0
                else "Orchestration is disabled in settings; the workflow is held at detected."
            ],
            autonomy_level=run.autonomy_level,
        )
        return False
    _set_decision(
        run,
        "detected",
        "start_triage",
        [
            f"Autonomy level {run.autonomy_level} ({AUTONOMY_LABELS.get(run.autonomy_level, '')}) allows triage.",
            "Workflow entered the durable state machine.",
        ],
        autonomy_level=run.autonomy_level,
    )
    if run.started_at is None:
        run.started_at = now
    _record_transition(db, run, S.triaging, "start_triage", detail={"reasons": run.decision["reasons"], "autonomy_level": run.autonomy_level}, now=now)
    return True


def _step_triaging(db, run, incident, settings, now, worker, actor) -> bool:
    service = db.get(Service, incident.service_id) if incident.service_id else None
    priority = coordinator.priority_for(incident, service, now)
    run.priority = max(run.priority, priority)
    checkpoint = _checkpoint(run)

    unique = coordinator.find_duplicate(db, run, incident)
    if unique is not None:
        checkpoint["duplicate_of"] = unique.reference
        checkpoint["primary_run_id"] = str(unique.id)
        _save_checkpoint(run, checkpoint)
        run.group_key = coordinator.group_signature(incident)
        reasons = [
            f"Duplicate of {unique.reference}: an earlier active workflow already owns remediation for this service.",
            "Remediation is suppressed for this incident to prevent duplicate or conflicting changes.",
        ]
        _set_decision(run, "triaging", "suppress_duplicate", reasons, duplicate_of=unique.reference)
        _record_transition(
            db,
            run,
            S.closed,
            "suppress_duplicate",
            detail={
                "reasons": reasons,
                "duplicate_of": unique.reference,
                "primary_run_id": str(unique.id),
                "primary_incident_id": str(unique.incident_id),
            },
            now=now,
        )
        return True

    related = coordinator.find_related(db, incident)
    checkpoint["related_incidents"] = related[:8]
    _save_checkpoint(run, checkpoint)
    severity = incident.severity.value if hasattr(incident.severity, "value") else str(incident.severity)
    tier = service.tier.value if service is not None and hasattr(service.tier, "value") else "unknown"
    reasons = [
        f"Incident severity is {severity}; service tier is {tier}.",
        f"Priority score {run.priority} from severity, tier and incident age.",
    ]
    if related:
        reasons.append(f"{len(related)} related active incident(s) on the same or dependent services.")
    if run.autonomy_level < AutonomyLevel.investigate.value:
        _set_decision(run, "triaging", "observe", reasons + ["Autonomy level 0 does not permit investigation."], priority=run.priority)
        return False
    _set_decision(run, "triaging", "investigate", reasons + ["Triage complete; starting investigation."], priority=run.priority)
    _record_transition(db, run, S.investigating, "investigate", detail={"reasons": run.decision["reasons"], "priority": run.priority, "related_incidents": len(related)}, now=now)
    return True


def _step_investigating(db, run, incident, settings, now, worker, actor) -> bool:
    investigation = _load_investigation(db, run.investigation_id)
    if investigation is None:
        investigation = _find_existing_investigation(db, incident.id)
        if investigation is None:
            investigation = AIInvestigator(db).investigate(incident.id, trigger="orchestrator", use_llm=True)
            db.commit()
        investigation = _latest_investigation(db, incident.id) or _load_investigation(db, investigation.id)
    run.investigation_id = investigation.id
    checkpoint = _checkpoint(run)
    checkpoint["investigation_id"] = str(investigation.id)
    category = _investigation_category(investigation)
    checkpoint["category"] = category
    _save_checkpoint(run, checkpoint)
    run.group_key = f"svc:{incident.service_id or 'unassigned'}:{category}"
    db.flush()

    evaluation = decision.evaluate_investigation(investigation, settings.min_rca_confidence)
    if not evaluation["confirmed"]:
        reasons = evaluation["reasons"]
        _set_decision(run, "investigating", "escalate_low_confidence", reasons, **evaluation)
        _record_transition(db, run, S.escalated, "escalate_low_confidence", detail={"reasons": reasons, **evaluation, "investigation_id": str(investigation.id)}, now=now)
        _dead_letter(db, run, "low_confidence_rca" if evaluation["confidence"] < evaluation["threshold"] else "investigation_incomplete", {"stage": "investigating", **evaluation}, now)
        return True

    reasons = evaluation["reasons"] + ["Proceeding to remediation planning."]
    _set_decision(run, "investigating", "rca_confirmed", reasons, **evaluation)
    _record_transition(
        db,
        run,
        S.root_cause_identified,
        "rca_confirmed",
        detail={"reasons": reasons, **evaluation, "investigation_id": str(investigation.id), "category": category},
        now=now,
    )
    return True


def _step_root_cause_identified(db, run, incident, settings, now, worker, actor) -> bool:
    confidence = (run.decision or {}).get("confidence")
    if run.autonomy_level < AutonomyLevel.recommend.value:
        _set_decision(
            run,
            "root_cause_identified",
            "await_human_plan",
            [
                f"Root cause identified (confidence {confidence if confidence is not None else 'n/a'}).",
                f"Autonomy level {run.autonomy_level} ({AUTONOMY_LABELS.get(run.autonomy_level, '')}) stops after investigation; "
                "remediation planning requires autonomy level 2 (Recommend) or higher.",
            ],
        )
        return False
    reasons = [
        f"Root cause confirmed{f' at confidence {confidence}' if confidence is not None else ''}.",
        f"Autonomy level {run.autonomy_level} ({AUTONOMY_LABELS.get(run.autonomy_level, '')}) allows remediation planning.",
    ]
    _set_decision(run, "root_cause_identified", "plan_remediation", reasons)
    _record_transition(db, run, S.planning, "plan_remediation", detail={"reasons": reasons}, now=now)
    return True


def _step_planning(db, run, incident, settings, now, worker, actor) -> bool:
    plan = _load_plan(db, run.plan_id)
    if plan is None:
        plan = generate_plan(
            db,
            incident.id,
            system_actor(),
            source="deterministic",
            idempotency_key=f"workflow:{run.id}:plan",
        )
        db.commit()
        plan = _load_plan(db, plan.id)
    run.plan_id = plan.id
    db.flush()
    evaluation = decision.evaluate_plan(plan)
    classification = evaluation["classification"]
    detail = {**evaluation, "plan_reference": plan.reference, "plan_id": str(plan.id)}

    if classification == "plan_invalid" or (plan.validation_errors and classification != "requires_approval"):
        reasons = ["Remediation plan failed validation and was rejected."] + [str(e) for e in (plan.validation_errors or [])[:5]]
        _set_decision(run, "planning", "reject_plan", reasons, **detail)
        _record_transition(db, run, S.failed, "reject_plan", detail={"reasons": reasons, **detail}, now=now)
        _dead_letter(db, run, "plan_invalid", {"stage": "planning", **detail}, now)
        return True
    if classification == "policy_denied":
        reasons = ["Policy engine denied the remediation plan."] + evaluation["policy_reasons"]
        _set_decision(run, "planning", "policy_denied", reasons, **detail)
        _record_transition(db, run, S.failed, "policy_denied", detail={"reasons": reasons, **detail}, now=now)
        _dead_letter(db, run, "policy_denied", {"stage": "planning", **detail}, now)
        return True
    if classification == "requires_approval":
        reasons = [
            f"Plan {plan.reference} is {evaluation['risk_level']} risk ({evaluation['action_count']} action(s)) and requires human approval."
        ] + evaluation["policy_reasons"]
        approval = decision.approval_state(plan)
        _set_decision(run, "planning", "request_approval", reasons, **detail, approval=approval)
        _record_transition(db, run, S.awaiting_approval, "request_approval", detail={"reasons": reasons, **detail, "approval": approval}, now=now)
        return True
    if classification in ("auto_approved", "approved"):
        reasons = [
            f"Policy engine approved plan {plan.reference} ({evaluation['risk_level']} risk) without human approval."
        ] + evaluation["policy_reasons"]
        _set_decision(run, "planning", "policy_approved", reasons, **detail)
        _record_transition(db, run, S.approved, "policy_approved", detail={"reasons": reasons, **detail}, now=now)
        return True
    reasons = [f"Plan {plan.reference} is not actionable (status: {evaluation['plan_status']})."]
    _set_decision(run, "planning", "plan_unavailable", reasons, **detail)
    _record_transition(db, run, S.failed, "plan_unavailable", detail={"reasons": reasons, **detail}, now=now)
    _dead_letter(db, run, f"plan_{classification}", {"stage": "planning", **detail}, now)
    return True


def _step_awaiting_approval(db, run, incident, settings, now, worker, actor) -> bool:
    plan = _load_plan(db, run.plan_id)
    if plan is None:
        _set_decision(run, "awaiting_approval", "plan_missing", ["The remediation plan linked to this workflow no longer exists."])
        _record_transition(db, run, S.failed, "plan_missing", detail={"reasons": ["The remediation plan linked to this workflow no longer exists."]}, now=now)
        _dead_letter(db, run, "plan_missing", {"stage": "awaiting_approval"}, now)
        return True
    approval = plan.approval
    approval_status = approval.status.value if approval is not None and hasattr(approval.status, "value") else None

    if plan.status == RemediationPlanStatus.approved or approval_status == "approved":
        approver = approval.approver_email if approval is not None else None
        reasons = [f"Human approval granted for plan {plan.reference}" + (f" by {approver}." if approver else ".")]
        _set_decision(run, "awaiting_approval", "approval_granted", reasons, approval=decision.approval_state(plan))
        _record_transition(
            db,
            run,
            S.approved,
            "approval_granted",
            detail={"reasons": reasons, "plan_reference": plan.reference, "approver": approver, "note": approval.decision_note if approval else None},
            actor_email=approver or None,
            actor_id=approval.approver_id if approval is not None else None,
            now=now,
        )
        return True

    if plan.status == RemediationPlanStatus.rejected or approval_status == "rejected":
        note = approval.decision_note if approval is not None else None
        reasons = [f"Plan {plan.reference} was rejected" + (f": {note}" if note else ".")]
        _set_decision(run, "awaiting_approval", "approval_rejected", reasons)
        _record_transition(db, run, S.failed, "approval_rejected", detail={"reasons": reasons, "plan_reference": plan.reference, "note": note}, actor_email=(approval.approver_email if approval else None), now=now)
        _dead_letter(db, run, "approval_rejected", {"stage": "awaiting_approval", "plan_reference": plan.reference}, now)
        return True

    expires_at = _utc(approval.expires_at) if approval is not None and approval.expires_at else _utc(plan.expires_at)
    plan_expired = _utc(plan.expires_at) <= now
    approval_expired = expires_at <= now or plan.status in (RemediationPlanStatus.expired, RemediationPlanStatus.cancelled, RemediationPlanStatus.superseded)
    if approval_expired or plan_expired:
        if plan.status in (RemediationPlanStatus.pending_approval, RemediationPlanStatus.approved):
            try:
                cancel_plan(db, plan.id, system_actor(), note="Orchestrator: approval window expired.")
                db.commit()
            except AppError:
                db.rollback()
        reasons = ["Approval window expired before a human decision; the plan was cancelled and the workflow stopped."]
        _set_decision(run, "awaiting_approval", "approval_expired", reasons, expires_at=expires_at.isoformat())
        _record_transition(db, run, S.cancelled, "approval_expired", detail={"reasons": reasons, "plan_reference": plan.reference, "expires_at": expires_at.isoformat()}, now=now)
        _dead_letter(db, run, "approval_expired", {"stage": "awaiting_approval", "plan_reference": plan.reference, "expires_at": expires_at.isoformat()}, now)
        return True

    remaining = max(0, int((expires_at - now).total_seconds()))
    reasons = [f"Waiting for a human approval decision on plan {plan.reference} ({remaining}s remaining)."]
    _set_decision(run, "awaiting_approval", "await_approval", reasons, approval=decision.approval_state(plan), expires_at=expires_at.isoformat())
    return False


def _step_approved(db, run, incident, settings, now, worker, actor) -> bool:
    plan = _load_plan(db, run.plan_id)
    if plan is None:
        _set_decision(run, "approved", "plan_missing", ["The remediation plan linked to this workflow no longer exists."])
        _record_transition(db, run, S.failed, "plan_missing", detail={"reasons": ["The remediation plan linked to this workflow no longer exists."]}, now=now)
        _dead_letter(db, run, "plan_missing", {"stage": "approved"}, now)
        return True
    if plan.status != RemediationPlanStatus.approved:
        reasons = [f"Approved plan {plan.reference} is no longer executable (status: {plan.status.value})."]
        _set_decision(run, "approved", "plan_not_executable", reasons, plan_status=plan.status.value)
        _record_transition(db, run, S.failed, "plan_not_executable", detail={"reasons": reasons, "plan_reference": plan.reference, "plan_status": plan.status.value}, now=now)
        _dead_letter(db, run, "plan_not_executable", {"stage": "approved", "plan_reference": plan.reference, "plan_status": plan.status.value}, now)
        return True
    if _utc(plan.expires_at) <= now:
        reasons = [f"Plan {plan.reference} expired at {_utc(plan.expires_at).isoformat()} before execution started."]
        _set_decision(run, "approved", "plan_expired", reasons, expires_at=_utc(plan.expires_at).isoformat())
        _record_transition(db, run, S.failed, "plan_expired", detail={"reasons": reasons, "plan_reference": plan.reference}, now=now)
        _dead_letter(db, run, "plan_expired", {"stage": "approved", "plan_reference": plan.reference}, now)
        return True
    if run.autonomy_level < AutonomyLevel.approve_to_execute.value:
        reasons = [
            f"Plan {plan.reference} is approved, but autonomy level {run.autonomy_level} "
            f"({AUTONOMY_LABELS.get(run.autonomy_level, '')}) does not allow execution; autonomy level 3 or higher is required."
        ]
        _set_decision(run, "approved", "execution_requires_autonomy", reasons, plan_reference=plan.reference)
        return False

    blockers = coordinator.execution_blockers(db, run, incident, settings)
    if blockers:
        reasons = [blocker["message"] for blocker in blockers]
        _set_decision(run, "approved", "execution_deferred", reasons, blockers=blockers, plan_reference=plan.reference)
        return False

    reasons = [
        f"Plan {plan.reference} is approved and autonomy level {run.autonomy_level} "
        f"({AUTONOMY_LABELS.get(run.autonomy_level, '')}) authorizes execution.",
    ]
    if run.autonomy_level == AutonomyLevel.policy_bounded.value and not plan.approved_by:
        reasons.append("Policy engine pre-approved this low-risk plan; no human approval was required.")
    else:
        reasons.append("Human approval was recorded for this plan.")
    _set_decision(run, "approved", "start_execution", reasons, plan_reference=plan.reference, risk_level=plan.risk_level.value if hasattr(plan.risk_level, "value") else str(plan.risk_level))
    _record_transition(db, run, S.executing, "start_execution", detail={"reasons": reasons, "plan_reference": plan.reference}, now=now)
    try:
        execution = create_execution_run(db, plan.id, system_actor(), idempotency_key=f"workflow:{run.id}:execution")
        db.commit()
        execution = _load_execution(db, execution.id)
    except AppError as exc:
        db.rollback()
        run = load_run(db, run.id)
        reasons = [f"Execution was rejected by the execution guard: {exc.message if hasattr(exc, 'message') else str(exc)}"]
        _set_decision(run, run.state.value, "execution_rejected", reasons)
        _record_transition(db, run, S.failed, "execution_rejected", detail={"reasons": reasons, "error": str(exc)}, now=now)
        _dead_letter(db, run, "execution_rejected", {"stage": "executing", "error": str(exc)}, now)
        return True
    run = load_run(db, run.id)
    run.execution_run_id = execution.id
    db.commit()
    return True


def _step_executing(db, run, incident, settings, now, worker, actor) -> bool:
    execution = _load_execution(db, run.execution_run_id)
    if execution is None:
        reasons = ["The workflow is marked executing but no execution run is linked."]
        _set_decision(run, "executing", "execution_missing", reasons)
        _record_transition(db, run, S.failed, "execution_missing", detail={"reasons": reasons}, now=now)
        _dead_letter(db, run, "execution_missing", {"stage": "executing"}, now)
        return True
    if execution.status in ACTIVE_EXECUTION_STATUSES:
        if execution.status != ExecutionRunStatus.rolling_back:
            advance_run(db, execution.id, worker=f"orchestrator-{worker}")
            execution = _load_execution(db, execution.id)
        if execution.status in ACTIVE_EXECUTION_STATUSES:
            _set_decision(run, "executing", "await_execution", [f"Execution {execution.reference} is still '{execution.status.value}'."])
            return False
    outcome = decision.evaluate_execution_outcome(execution)
    _set_decision(run, "executing", "execution_finished", outcome["reasons"], **outcome)
    _record_transition(
        db,
        run,
        S.verifying,
        "execution_finished",
        detail={"reasons": outcome["reasons"], **outcome, "execution_run_id": str(execution.id), "execution_reference": execution.reference},
        now=now,
    )
    return True


def _step_verifying(db, run, incident, settings, now, worker, actor) -> bool:
    execution = _load_execution(db, run.execution_run_id)
    if execution is None:
        reasons = ["The workflow is verifying but no execution run is linked."]
        _set_decision(run, "verifying", "execution_missing", reasons)
        _record_transition(db, run, S.failed, "execution_missing", detail={"reasons": reasons}, now=now)
        _dead_letter(db, run, "execution_missing", {"stage": "verifying"}, now)
        return True
    outcome = decision.evaluate_execution_outcome(execution)
    kind = outcome["outcome"]
    base_detail = {**outcome, "execution_run_id": str(execution.id), "execution_reference": execution.reference}

    if kind == "recovered":
        reasons = outcome["reasons"] + ["Recovery verified; resolving the incident and generating the post-incident report."]
        _set_decision(run, "verifying", "verification_passed", reasons, **outcome)
        _set_incident_status(
            db,
            incident,
            IncidentStatus.resolved,
            f"Resolved by SENTINEL orchestrator {run.reference}: recovery verified after {execution.reference}.",
            now,
            metadata={"run_id": str(run.id), "run_reference": run.reference, "execution_run_id": str(execution.id)},
        )
        incident.resolution_summary = (
            f"Resolved by {run.reference} (autonomy level {run.autonomy_level}): "
            f"remediation execution {execution.reference} completed and recovery verified."
        )
        _record_transition(db, run, S.resolved, "verification_passed", detail={"reasons": reasons, **base_detail}, now=now)
        return True

    if kind == "unconfirmed":
        reasons = outcome["reasons"] + ["Recovery could not be confirmed; escalating to a human operator."]
        _set_decision(run, "verifying", "escalate_unconfirmed_recovery", reasons, **outcome)
        _record_transition(db, run, S.escalated, "escalate_unconfirmed_recovery", detail={"reasons": reasons, **base_detail}, now=now)
        _dead_letter(db, run, "unconfirmed_recovery", {"stage": "verifying", **base_detail}, now)
        return True

    rollback_available = outcome["rollback_available"] and execution.rollback_status == RollbackStatus.available
    checkpoint = _checkpoint(run)
    if not checkpoint.get("rollback_requested") and rollback_available:
        checkpoint["rollback_requested"] = True
        _save_checkpoint(run, checkpoint)
        reasons = outcome["reasons"] + ["Rollback is available; requesting rollback before escalation."]
        _set_decision(run, "verifying", "rollback_requested", reasons, **outcome)
        _record_transition(db, run, S.verifying, "rollback_requested", detail={"reasons": reasons, **base_detail}, now=now)
        try:
            request_rollback(db, execution.id, system_actor(), note=f"Requested by orchestrator {run.reference} after remediation did not verify.")
            db.commit()
        except AppError as exc:
            db.rollback()
            checkpoint = _checkpoint(run)
            checkpoint["rollback_error"] = str(exc)
            _save_checkpoint(run, checkpoint)
        return True

    reason_by_kind = {
        "verification_failed": "verification_failed",
        "rolled_back": "rolled_back",
        "timed_out": "execution_timed_out",
        "cancelled": "execution_cancelled",
        "unconfirmed": "unconfirmed_recovery",
        "execution_failed": "execution_failed",
    }
    reason = reason_by_kind.get(kind, "execution_failed")
    reasons = outcome["reasons"] + ["Escalating to a human operator with the preserved evidence; no further automated steps."]
    _set_decision(run, "verifying", "escalate_remediation_failure", reasons, **outcome)
    _record_transition(db, run, S.escalated, "escalate_remediation_failure", detail={"reasons": reasons, **base_detail}, now=now)
    _dead_letter(db, run, reason, {"stage": "verifying", **base_detail}, now)
    return True


def _step_resolved(db, run, incident, settings, now, worker, actor) -> bool:
    from sqlalchemy.orm.attributes import flag_modified

    _set_decision(run, "resolved", "close", ["Post-incident report generated from persisted workflow facts; closing the incident."])
    _record_transition(db, run, S.closed, "close", detail={"reasons": run.decision["reasons"], "report_generated": True}, now=now)
    _set_incident_status(db, incident, IncidentStatus.closed, f"Incident closed after workflow {run.reference} completed.", now, metadata={"run_id": str(run.id), "run_reference": run.reference})
    report = reports.build_post_incident_report(db, run, incident, now=now, resolved_at=incident.resolved_at or now)
    run.report = report
    flag_modified(run, "report")
    return True


HANDLERS = {
    S.detected: _step_detected,
    S.triaging: _step_triaging,
    S.investigating: _step_investigating,
    S.root_cause_identified: _step_root_cause_identified,
    S.planning: _step_planning,
    S.awaiting_approval: _step_awaiting_approval,
    S.approved: _step_approved,
    S.executing: _step_executing,
    S.verifying: _step_verifying,
    S.resolved: _step_resolved,
}


# ---------------------------------------------------------------------------
# Cancellation, failures, retries
# ---------------------------------------------------------------------------


def _cancel(db: Session, run: WorkflowRun, now: datetime, actor: Any = None) -> None:
    if run.state in TERMINAL_STATES:
        return
    reasons = ["Cancellation requested by an operator."]
    if run.plan_id:
        plan = _load_plan(db, run.plan_id)
        if plan is not None and plan.status in (RemediationPlanStatus.pending_approval, RemediationPlanStatus.approved):
            try:
                cancel_plan(db, plan.id, system_actor(), note=f"Orchestrator: workflow {run.reference} cancelled.")
                db.commit()
            except AppError:
                db.rollback()
    if run.execution_run_id:
        execution = _load_execution(db, run.execution_run_id)
        if execution is not None and execution.status in ACTIVE_EXECUTION_STATUSES:
            try:
                cancel_execution_run(db, execution.id, system_actor(), note=f"Workflow {run.reference} cancelled.")
                db.commit()
            except AppError:
                db.rollback()
    run = load_run(db, run.id)
    run.cancel_requested = False
    _set_decision(run, run.state.value, "cancel", reasons)
    _record_transition(
        db,
        run,
        S.cancelled,
        "cancel",
        detail={"reasons": reasons},
        actor=actor,
        actor_id=run.cancelled_by,
        now=now,
    )


def _handle_step_failure(db: Session, run_id: uuid.UUID, exc: Exception, now: datetime, settings: OrchestrationSettings) -> None:
    run = load_run(db, run_id)
    if run.terminal:
        return
    stage = run.state.value
    checkpoint = _checkpoint(run)
    retries = dict(checkpoint.get("retries", {}))
    attempt = int(retries.get(stage, 0)) + 1
    retries[stage] = attempt
    checkpoint["retries"] = retries
    checkpoint["retry_total"] = int(checkpoint.get("retry_total", 0)) + 1
    checkpoint["last_error"] = {"stage": stage, "attempt": attempt, "error": f"{type(exc).__name__}: {exc}", "at": now.isoformat()}
    _save_checkpoint(run, checkpoint)
    run.attempts = int(run.attempts or 0) + 1
    run.last_error = f"{type(exc).__name__}: {exc}"[:2000]
    max_attempts = max(1, int(run.max_attempts or settings.max_attempts or 3))
    logger.warning("Workflow %s failed in %s (attempt %s/%s): %s", run.reference, stage, attempt, max_attempts, exc)
    if attempt >= max_attempts:
        reasons = [
            f"Stage '{stage}' failed after {attempt} attempt(s): {run.last_error}",
            "Retry budget exhausted; escalating to a human operator.",
        ]
        _set_decision(run, stage, "escalate_after_retries", reasons, attempts=attempt, error=run.last_error)
        _record_transition(db, run, S.escalated, "escalate_after_retries", detail={"reasons": reasons, "attempts": attempt, "error": run.last_error}, now=now)
        _dead_letter(db, run, "retry_exhausted", {"stage": stage, "attempts": attempt, "error": run.last_error}, now)
        return
    backoff = max(0, int(settings.retry_backoff_seconds or 0)) * (2 ** (attempt - 1))
    next_at = now + timedelta(seconds=backoff)
    reasons = [f"Stage '{stage}' failed on attempt {attempt}/{max_attempts}: {run.last_error}", f"Retrying in {backoff}s (exponential backoff)."]
    _set_decision(run, stage, "retry_scheduled", reasons, attempts=attempt, next_run_at=next_at.isoformat(), error=run.last_error)
    _record_transition(db, run, run.state, "retry_scheduled", detail={"reasons": reasons, "attempt": attempt, "max_attempts": max_attempts, "error": run.last_error, "next_run_at": next_at.isoformat()}, now=now)
    run.next_run_at = next_at


def resume_run(db: Session, run_id: uuid.UUID, actor: User, *, now: datetime | None = None) -> WorkflowRun:
    now = _utc(now)
    run = load_run(db, run_id)
    if run.status == WorkflowRunStatus.active:
        return advance(db, run.id, now=now, actor=actor)
    dead_letter = db.scalar(
        select(WorkflowDeadLetter)
        .where(WorkflowDeadLetter.run_id == run.id, WorkflowDeadLetter.resolved_at.is_(None))
        .order_by(WorkflowDeadLetter.created_at.desc())
        .limit(1)
    )
    if dead_letter is None:
        raise ConflictError("Workflow is terminal and has no open dead letter to resume.")
    try:
        target = S(dead_letter.state)
    except ValueError:
        raise BadRequestError("Dead letter state is not resumable.")
    if target in TERMINAL_STATES:
        raise BadRequestError("A workflow that ended in a terminal failure cannot be resumed automatically; create a new plan instead.")
    checkpoint = _checkpoint(run)
    retries = dict(checkpoint.get("retries", {}))
    retries.pop(target.value, None)
    checkpoint["retries"] = retries
    checkpoint["resumed_at"] = now.isoformat()
    checkpoint["resumed_by"] = actor.email
    _save_checkpoint(run, checkpoint)
    run.status = WorkflowRunStatus.active
    run.dead_letter_reason = None
    run.finished_at = None
    run.next_run_at = now
    dead_letter.resolved_at = now
    dead_letter.resolved_by = actor.id
    reasons = [
        f"Operator {actor.email} resumed the workflow after '{dead_letter.reason}'.",
        f"Resuming from state '{target.value}'.",
    ]
    _record_transition(
        db,
        run,
        target,
        "operator_retry",
        detail={"reasons": reasons, "resume_state": target.value, "dead_letter_id": str(dead_letter.id), "reason": dead_letter.reason},
        actor=actor,
        now=now,
    )
    db.commit()
    return advance(db, run.id, now=now, actor=actor)


def cancel_workflow(db: Session, run_id: uuid.UUID, actor: User, *, note: str | None = None, now: datetime | None = None) -> WorkflowRun:
    now = _utc(now)
    run = load_run(db, run_id)
    if run.status != WorkflowRunStatus.active:
        raise ConflictError(f"Workflow {run.reference} is already finished ({run.status.value}).")
    run.cancel_requested = True
    run.cancelled_by = actor.id
    db.commit()
    run = load_run(db, run.id)
    _cancel(db, run, now, actor)
    db.commit()
    return load_run(db, run.id)


# ---------------------------------------------------------------------------
# Advance and worker tick
# ---------------------------------------------------------------------------


def advance(
    db: Session,
    run_id: uuid.UUID,
    *,
    now: datetime | None = None,
    worker: str = "orchestrator",
    actor: User | None = None,
    settings: OrchestrationSettings | None = None,
    max_steps: int = 16,
) -> WorkflowRun:
    now = _utc(now)
    settings = settings or get_settings_row(db)
    for _ in range(max_steps):
        run = load_run(db, run_id)
        if run.terminal:
            break
        if run.cancel_requested:
            _cancel(db, run, now, actor)
            db.commit()
            continue
        if run.next_run_at is not None and _utc(run.next_run_at) > now:
            break
        incident = db.get(Incident, run.incident_id)
        if incident is None:
            break
        if incident.status == IncidentStatus.resolved and run.state not in (S.resolved, S.closed):
            reasons = ["Incident was resolved outside the orchestrator; stopping automation and closing the workflow."]
            _force_transition(db, run, S.resolved, "incident_resolved_externally", reasons, now)
            db.commit()
            continue
        if incident.status == IncidentStatus.closed and run.state != S.closed:
            reasons = ["Incident was closed outside the orchestrator; closing the workflow."]
            _force_transition(db, run, S.closed, "incident_closed_externally", reasons, now)
            db.commit()
            continue
        if run.state in STAGE_TIMEOUT_STATES:
            last = db.scalar(select(WorkflowTransition.created_at).where(WorkflowTransition.run_id == run.id).order_by(WorkflowTransition.sequence.desc()).limit(1))
            last = _utc(last) if last is not None else _utc(run.started_at or now)
            timeout = int(settings.stage_timeout_seconds or 300)
            if run.state == S.executing:
                timeout = max(timeout, timeout)
            if (now - last).total_seconds() > timeout:
                reasons = [
                    f"Stage '{run.state.value}' exceeded its {timeout}s timeout without completing.",
                    "Escalating to a human operator; persisted state allows manual resume.",
                ]
                _set_decision(run, run.state.value, "stage_timeout", reasons, timeout_seconds=timeout)
                _record_transition(db, run, S.escalated, "stage_timeout", detail={"reasons": reasons, "timeout_seconds": timeout}, now=now)
                _dead_letter(db, run, "stage_timeout", {"stage": run.state.value, "timeout_seconds": timeout}, now)
                db.commit()
                continue
        handler = HANDLERS.get(run.state)
        if handler is None:
            break
        try:
            progressed = handler(db, run, incident, settings, now, worker, actor)
            db.commit()
        except AppError as exc:
            db.rollback()
            run = load_run(db, run_id)
            if run.terminal:
                break
            reasons = [f"A permanent error stopped stage '{run.state.value}': {exc.message if hasattr(exc, 'message') else str(exc)}"]
            _set_decision(run, run.state.value, "escalate_permanent_error", reasons, error=str(exc))
            _record_transition(db, run, S.escalated, "escalate_permanent_error", detail={"reasons": reasons, "error": str(exc)}, now=now)
            _dead_letter(db, run, "permanent_error", {"stage": run.state.value, "error": str(exc)}, now)
            db.commit()
            break
        except Exception as exc:  # noqa: BLE001 - a failed step must never crash the worker
            db.rollback()
            _handle_step_failure(db, run_id, exc, now, settings)
            db.commit()
            break
        if not progressed:
            break
    run = load_run(db, run_id)
    if not run.terminal and run.lease_owner:
        run.lease_owner = None
        run.lease_expires_at = None
        db.commit()
    return load_run(db, run_id)


def _force_transition(db: Session, run: WorkflowRun, to_state: S, action: str, reasons: list[str], now: datetime) -> None:
    """Transition used when an external actor resolved or closed the incident."""
    _set_decision(run, run.state.value, action, reasons)
    if to_state in TERMINAL_STATES:
        run.status = TERMINAL_STATUS_BY_STATE[to_state]
        run.finished_at = now
        run.lease_owner = None
        run.lease_expires_at = None
    from_state = run.state
    run.state = to_state
    run.next_run_at = now
    previous = db.scalar(
        select(WorkflowTransition)
        .where(WorkflowTransition.run_id == run.id)
        .order_by(WorkflowTransition.sequence.desc())
        .limit(1)
    )
    duration_ms = None
    if previous is not None and previous.created_at is not None:
        duration_ms = max(0, int((now - _utc(previous.created_at)).total_seconds() * 1000))
    db.add(
        WorkflowTransition(
            run_id=run.id,
            sequence=_next_sequence(db, run.id),
            from_state=from_state.value,
            to_state=to_state.value,
            action=action,
            actor_email=SYSTEM_EMAIL,
            autonomy_level=run.autonomy_level,
            detail={"reasons": reasons},
            duration_ms=duration_ms,
            created_at=now,
        )
    )
    _incident_event(
        db,
        run.incident_id,
        f"{run.reference}: {from_state.value} → {to_state.value} ({action}).",
        metadata={"run_id": str(run.id), "run_reference": run.reference, "from_state": from_state.value, "to_state": to_state.value, "action": action, "reasons": reasons},
    )
    db.flush()


def tick(
    db: Session,
    *,
    now: datetime | None = None,
    worker: str = "orchestrator",
    limit: int = 20,
    include_discovery: bool = True,
) -> dict[str, Any]:
    import time

    started = time.perf_counter()
    now = _utc(now)
    settings = get_settings_row(db)
    if settings is None or not settings.enabled:
        runtime.record_tick(duration_ms=int((time.perf_counter() - started) * 1000), processed=0)
        return {"tick_at": now.isoformat(), "disabled": True, "discovered": 0, "processed": 0, "results": []}
    discovered = discover_incidents(db, now=now) if include_discovery else []
    due_ids = db.scalars(
        select(WorkflowRun.id)
        .where(
            WorkflowRun.status == WorkflowRunStatus.active,
            WorkflowRun.next_run_at <= now,
            or_(WorkflowRun.lease_expires_at.is_(None), WorkflowRun.lease_expires_at < now),
        )
        .order_by(WorkflowRun.priority.desc(), WorkflowRun.next_run_at.asc(), WorkflowRun.number.asc())
        .limit(max(1, limit))
    ).all()
    results: list[dict[str, Any]] = []
    error: str | None = None
    for run_id in due_ids:
        try:
            run = load_run(db, run_id)
            if run.terminal:
                continue
            run.lease_owner = worker
            run.lease_expires_at = now + timedelta(seconds=max(1, settings.lease_seconds))
            db.commit()
            finished = advance(db, run_id, now=now, worker=worker, settings=settings)
            results.append(
                {
                    "run_id": str(finished.id),
                    "reference": finished.reference,
                    "incident_id": str(finished.incident_id),
                    "state": finished.state.value,
                    "status": finished.status.value,
                    "decision": finished.decision or {},
                }
            )
        except Exception as exc:  # noqa: BLE001 - keep the worker alive
            db.rollback()
            error = f"{type(exc).__name__}: {exc}"
            logger.exception("Orchestrator tick failed for workflow %s", run_id)
            runtime.RUNTIME["last_error"] = error
    runtime.record_tick(duration_ms=int((time.perf_counter() - started) * 1000), processed=len(results), error=error)
    return {
        "tick_at": now.isoformat(),
        "disabled": False,
        "discovered": len(discovered),
        "processed": len(results),
        "results": results,
    }
