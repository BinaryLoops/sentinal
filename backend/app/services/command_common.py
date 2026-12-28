"""Shared helpers for the Incident Command Center services (M15)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, ForbiddenError, NotFoundError
from app.models.alert import Alert
from app.models.command import (
    CommandAuditEvent,
    IncidentCommandAssignment,
    IncidentTimelineEvent,
)
from app.models.enums import (
    CommandAssignmentStatus,
    CommandRole,
    IncidentEventType,
    TimelineEventType,
    TimelineSource,
    TimelineVisibility,
)
from app.models.execution import ExecutionRun, ExecutionVerification
from app.models.incident import Incident, IncidentEvent
from app.models.intelligence import Investigation
from app.models.remediation import RemediationPlan
from app.models.service import Service
from app.models.slo import SLO
from app.models.user import User
from app.security.permissions import Permission, permissions_for_role

EVENT_TYPE_MAP: dict[str, TimelineEventType] = {
    IncidentEventType.created.value: TimelineEventType.incident_created,
    IncidentEventType.status_changed.value: TimelineEventType.status_changed,
    IncidentEventType.note_added.value: TimelineEventType.note,
    IncidentEventType.investigation_requested.value: TimelineEventType.investigation,
    IncidentEventType.investigation_completed.value: TimelineEventType.investigation,
    IncidentEventType.alert_linked.value: TimelineEventType.link,
    IncidentEventType.alert_auto_resolved.value: TimelineEventType.link,
    IncidentEventType.details_updated.value: TimelineEventType.system,
    IncidentEventType.alert_correlated.value: TimelineEventType.link,
    IncidentEventType.root_cause_suggested.value: TimelineEventType.rca,
    IncidentEventType.remediation_planned.value: TimelineEventType.remediation,
    IncidentEventType.remediation_approved.value: TimelineEventType.remediation,
    IncidentEventType.remediation_rejected.value: TimelineEventType.remediation,
    IncidentEventType.remediation_cancelled.value: TimelineEventType.remediation,
    IncidentEventType.remediation_executed.value: TimelineEventType.remediation,
    IncidentEventType.execution_started.value: TimelineEventType.execution,
    IncidentEventType.execution_succeeded.value: TimelineEventType.execution,
    IncidentEventType.execution_failed.value: TimelineEventType.execution,
    IncidentEventType.remediation_verification_failed.value: TimelineEventType.recovery,
    IncidentEventType.remediation_rolled_back.value: TimelineEventType.recovery,
    IncidentEventType.remediation_escalated.value: TimelineEventType.escalation,
    IncidentEventType.workflow_transition.value: TimelineEventType.system,
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def enum_value(value) -> str:
    return value.value if hasattr(value, "value") else str(value or "")


def display_name(user: User | None) -> str:
    if user is None:
        return "SENTINEL system"
    return (user.full_name or "").strip() or user.email


def is_org_admin(user: User | None) -> bool:
    if user is None:
        return False
    return Permission.ORGANIZATION_MANAGE in permissions_for_role(user.role)


def actor_permission(user: User, permission: Permission) -> bool:
    return permission in permissions_for_role(user.role)


def get_incident(db: Session, organization_id: uuid.UUID, incident_id: uuid.UUID) -> Incident:
    incident = db.scalar(
        select(Incident).where(
            Incident.id == incident_id,
            Incident.organization_id == organization_id,
        )
    )
    if incident is None:
        raise NotFoundError("Incident not found")
    return incident


def get_user(db: Session, organization_id: uuid.UUID, user_id: uuid.UUID) -> User:
    user = db.scalar(
        select(User).where(User.id == user_id, User.organization_id == organization_id)
    )
    if user is None:
        raise NotFoundError("User not found")
    return user


def active_assignments(
    db: Session, incident_id: uuid.UUID, *, user_id: uuid.UUID | None = None
) -> list[IncidentCommandAssignment]:
    query = select(IncidentCommandAssignment).where(
        IncidentCommandAssignment.incident_id == incident_id,
        IncidentCommandAssignment.status == CommandAssignmentStatus.active,
    )
    if user_id is not None:
        query = query.where(IncidentCommandAssignment.user_id == user_id)
    return list(db.scalars(query.order_by(IncidentCommandAssignment.assigned_at.asc())))


def active_roles(
    db: Session, incident_id: uuid.UUID, user_id: uuid.UUID | None
) -> list[CommandRole]:
    if user_id is None:
        return []
    return [a.role for a in active_assignments(db, incident_id, user_id=user_id)]


def assert_responder(db: Session, incident: Incident, actor: User) -> None:
    """Observers (and only observers) are read-only; org admins are never blocked."""
    if is_org_admin(actor):
        return
    roles = active_roles(db, incident.id, actor.id)
    if roles and all(role == CommandRole.observer for role in roles):
        raise ForbiddenError("Observers are read-only on this incident")


def has_command_capability(db: Session, incident_id: uuid.UUID, actor: User, roles: Iterable[CommandRole]) -> bool:
    if is_org_admin(actor):
        return True
    wanted = set(roles)
    return any(role in wanted for role in active_roles(db, incident_id, actor.id))


def require_commander(db: Session, incident: Incident, actor: User) -> None:
    if not has_command_capability(
        db, incident.id, actor, (CommandRole.incident_commander, CommandRole.deputy_commander)
    ):
        raise ForbiddenError("Only the incident commander or deputy commander can perform this action")


def require_external_voice(db: Session, incident: Incident, actor: User) -> None:
    allowed = has_command_capability(
        db,
        incident.id,
        actor,
        (
            CommandRole.incident_commander,
            CommandRole.deputy_commander,
            CommandRole.communications_lead,
        ),
    )
    if not allowed and not actor_permission(actor, Permission.COMMAND_COMMS_APPROVE):
        raise ForbiddenError(
            "External-visibility entries require the incident commander, deputy, or communications lead"
        )


def record_audit(
    db: Session,
    *,
    organization_id: uuid.UUID,
    actor: User | None,
    action: str,
    incident_id: uuid.UUID | None = None,
    entity_type: str = "",
    entity_id: str = "",
    summary: str = "",
    details: dict | None = None,
) -> CommandAuditEvent:
    row = CommandAuditEvent(
        organization_id=organization_id,
        incident_id=incident_id,
        actor_id=actor.id if actor is not None else None,
        actor_name=display_name(actor) if actor is not None else "SENTINEL system",
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id or ""),
        summary=summary[:400],
        details=details or {},
    )
    db.add(row)
    return row


def append_timeline(
    db: Session,
    incident: Incident,
    *,
    event_type: TimelineEventType,
    title: str,
    body: str = "",
    visibility: TimelineVisibility = TimelineVisibility.responders,
    source: TimelineSource = TimelineSource.system,
    actor: User | None = None,
    actor_name: str | None = None,
    metadata: dict | None = None,
    references: list | None = None,
    idempotency_key: str | None = None,
    source_ref: str | None = None,
    created_at: datetime | None = None,
) -> tuple[IncidentTimelineEvent, bool]:
    if source_ref is not None:
        existing = db.scalar(
            select(IncidentTimelineEvent).where(
                IncidentTimelineEvent.incident_id == incident.id,
                IncidentTimelineEvent.source_ref == source_ref,
            )
        )
        if existing is not None:
            return existing, False
    if idempotency_key is not None:
        existing = db.scalar(
            select(IncidentTimelineEvent).where(
                IncidentTimelineEvent.incident_id == incident.id,
                IncidentTimelineEvent.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            return existing, False
    row = IncidentTimelineEvent(
        organization_id=incident.organization_id,
        incident_id=incident.id,
        event_type=event_type,
        visibility=visibility,
        source=source,
        actor_id=actor.id if actor is not None else None,
        actor_name=actor_name
        if actor_name is not None
        else (display_name(actor) if actor is not None else "SENTINEL system"),
        title=title[:240],
        body=body or "",
        entry_metadata=metadata or {},
        references=references or [],
        idempotency_key=idempotency_key,
        source_ref=source_ref,
        created_at=created_at or utcnow(),
    )
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        existing = None
        if source_ref is not None:
            existing = db.scalar(
                select(IncidentTimelineEvent).where(
                    IncidentTimelineEvent.incident_id == incident.id,
                    IncidentTimelineEvent.source_ref == source_ref,
                )
            )
        if existing is None and idempotency_key is not None:
            existing = db.scalar(
                select(IncidentTimelineEvent).where(
                    IncidentTimelineEvent.incident_id == incident.id,
                    IncidentTimelineEvent.idempotency_key == idempotency_key,
                )
            )
        if existing is None:
            raise
        return existing, False
    return row, True


def timeline_event_to_dict(event: IncidentTimelineEvent) -> dict:
    return {
        "id": event.id,
        "incident_id": event.incident_id,
        "seq": event.seq,
        "event_type": event.event_type,
        "visibility": event.visibility,
        "source": event.source,
        "actor_id": event.actor_id,
        "actor_name": event.actor_name,
        "title": event.title,
        "body": event.body,
        "metadata": event.entry_metadata or {},
        "references": event.references or [],
        "pinned": event.pinned,
        "pinned_by": event.pinned_by,
        "pinned_by_name": event.pinned_by_name,
        "pinned_at": as_utc(event.pinned_at),
        "idempotency_key": event.idempotency_key,
        "created_at": as_utc(event.created_at),
    }


def sync_timeline_from_sources(db: Session, incident: Incident) -> int:
    """Backfill the append-only timeline from stored incident evidence (idempotent)."""
    existing_refs = set(
        db.scalars(
            select(IncidentTimelineEvent.source_ref).where(
                IncidentTimelineEvent.incident_id == incident.id,
                IncidentTimelineEvent.source_ref.is_not(None),
            )
        )
    )
    created = 0

    events = list(
        db.scalars(
            select(IncidentEvent)
            .where(IncidentEvent.incident_id == incident.id)
            .order_by(IncidentEvent.created_at.asc())
        )
    )
    actor_ids = {e.actor_id for e in events if e.actor_id}
    names: dict[uuid.UUID, str] = {}
    if actor_ids:
        for user in db.scalars(select(User).where(User.id.in_(actor_ids))):
            names[user.id] = display_name(user)

    for event in events:
        ref = f"incident_event:{event.id}"
        if ref in existing_refs:
            continue
        raw_type = enum_value(event.event_type)
        mapped = EVENT_TYPE_MAP.get(raw_type, TimelineEventType.system)
        title = _incident_event_title(event, raw_type)
        row, inserted = append_timeline(
            db,
            incident,
            event_type=mapped,
            title=title,
            body=event.message or "",
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human if event.actor_id else TimelineSource.system,
            actor=None,
            actor_name=names.get(event.actor_id) if event.actor_id else "SENTINEL system",
            metadata={"incident_event_id": str(event.id), "incident_event_type": raw_type},
            source_ref=ref,
            created_at=as_utc(event.created_at),
        )
        if inserted:
            created += 1

    for inv in db.scalars(
        select(Investigation)
        .where(Investigation.incident_id == incident.id)
        .order_by(Investigation.created_at.asc())
    ):
        ref = f"investigation:{inv.id}"
        if ref in existing_refs:
            continue
        row, inserted = append_timeline(
            db,
            incident,
            event_type=TimelineEventType.investigation,
            title=f"Investigation {enum_value(inv.status)}: {enum_value(inv.trigger)}",
            body=inv.summary or inv.likely_root_cause or "",
            visibility=TimelineVisibility.responders,
            source=TimelineSource.ai if inv.llm_used else TimelineSource.system,
            metadata={"investigation_id": str(inv.id), "status": enum_value(inv.status)},
            references=[{"type": "investigation", "id": str(inv.id)}],
            source_ref=ref,
            created_at=as_utc(inv.created_at),
        )
        if inserted:
            created += 1

    for plan in db.scalars(
        select(RemediationPlan)
        .where(RemediationPlan.incident_id == incident.id)
        .order_by(RemediationPlan.created_at.asc())
    ):
        ref = f"remediation_plan:{plan.id}"
        if ref in existing_refs:
            continue
        row, inserted = append_timeline(
            db,
            incident,
            event_type=TimelineEventType.remediation,
            title=f"Remediation plan #{plan.number} {enum_value(plan.status)}: {plan.title}",
            body=plan.summary or "",
            visibility=TimelineVisibility.responders,
            source=TimelineSource.system,
            metadata={"remediation_plan_id": str(plan.id), "status": enum_value(plan.status)},
            references=[{"type": "remediation_plan", "id": str(plan.id)}],
            source_ref=ref,
            created_at=as_utc(plan.created_at),
        )
        if inserted:
            created += 1

    for run in db.scalars(
        select(ExecutionRun)
        .where(ExecutionRun.incident_id == incident.id)
        .order_by(ExecutionRun.created_at.asc())
    ):
        ref = f"execution_run:{run.id}"
        if ref in existing_refs:
            continue
        row, inserted = append_timeline(
            db,
            incident,
            event_type=TimelineEventType.execution,
            title=f"Execution run #{run.number} {enum_value(run.status)}",
            body=run.stage_message or "",
            visibility=TimelineVisibility.responders,
            source=TimelineSource.system,
            metadata={"execution_run_id": str(run.id), "status": enum_value(run.status)},
            references=[{"type": "execution_run", "id": str(run.id)}],
            source_ref=ref,
            created_at=as_utc(run.created_at),
        )
        if inserted:
            created += 1

    verifications = list(
        db.scalars(
            select(ExecutionVerification)
            .join(ExecutionRun, ExecutionRun.id == ExecutionVerification.run_id)
            .where(ExecutionRun.incident_id == incident.id)
            .order_by(ExecutionVerification.created_at.asc())
        )
    )
    for verification in verifications:
        ref = f"verification:{verification.id}"
        if ref in existing_refs:
            continue
        row, inserted = append_timeline(
            db,
            incident,
            event_type=TimelineEventType.recovery,
            title=f"Recovery verification {enum_value(verification.status)}",
            body=verification.summary or "",
            visibility=TimelineVisibility.responders,
            source=TimelineSource.system,
            metadata={
                "verification_id": str(verification.id),
                "run_id": str(verification.run_id),
                "status": enum_value(verification.status),
            },
            source_ref=ref,
            created_at=as_utc(verification.created_at),
        )
        if inserted:
            created += 1

    return created


def _incident_event_title(event: IncidentEvent, raw_type: str) -> str:
    if raw_type == IncidentEventType.status_changed.value and event.to_status:
        return f"Status changed to {enum_value(event.to_status)}"
    if raw_type == IncidentEventType.created.value:
        return "Incident created"
    if raw_type == IncidentEventType.root_cause_suggested.value:
        return "Root cause suggested"
    if raw_type == IncidentEventType.remediation_planned.value:
        return "Remediation plan proposed"
    if raw_type == IncidentEventType.remediation_approved.value:
        return "Remediation plan approved"
    if raw_type == IncidentEventType.remediation_rejected.value:
        return "Remediation plan rejected"
    if raw_type == IncidentEventType.execution_started.value:
        return "Execution started"
    if raw_type == IncidentEventType.execution_succeeded.value:
        return "Execution succeeded"
    if raw_type == IncidentEventType.execution_failed.value:
        return "Execution failed"
    return raw_type.replace("_", " ").capitalize()


REFERENCE_MODELS: dict[str, type] = {
    "alert": Alert,
    "investigation": Investigation,
    "remediation_plan": RemediationPlan,
    "execution_run": ExecutionRun,
    "verification": ExecutionVerification,
    "slo": SLO,
    "service": Service,
    "incident": Incident,
}


def validate_references(db: Session, organization_id: uuid.UUID, references: list | None) -> list[dict]:
    """Validate that each referenced entity exists inside the caller's organization."""
    if not references:
        return []
    if not isinstance(references, list):
        raise BadRequestError("references must be a list")
    normalized: list[dict] = []
    for index, ref in enumerate(references):
        if not isinstance(ref, dict):
            raise BadRequestError(f"references[{index}] must be an object with type and id")
        ref_type = str(ref.get("type") or "").strip()
        ref_id_raw = ref.get("id")
        if ref_type not in REFERENCE_MODELS:
            raise BadRequestError(f"references[{index}]: unknown reference type '{ref_type}'")
        try:
            ref_id = uuid.UUID(str(ref_id_raw))
        except (ValueError, TypeError, AttributeError):
            raise BadRequestError(f"references[{index}]: id must be a valid UUID") from None
        model = REFERENCE_MODELS[ref_type]
        row = db.scalar(
            select(model).where(model.id == ref_id, model.organization_id == organization_id)
        )
        if row is None:
            raise BadRequestError(f"references[{index}]: {ref_type} {ref_id} not found")
        normalized.append({"type": ref_type, "id": str(ref_id)})
    return normalized
