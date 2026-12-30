"""Shared helpers for the execution gateway: logs, audit entries, escalation."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.exceptions import NotFoundError
from app.models.enums import AlertSeverity, IncidentEventType
from app.models.execution import ExecutionLog, ExecutionRun
from app.models.incident import Incident, IncidentEvent
from app.models.remediation import RemediationAuditLog
from app.models.user import User

SEVERITY_ESCALATION: dict[AlertSeverity, AlertSeverity] = {
    AlertSeverity.low: AlertSeverity.medium,
    AlertSeverity.medium: AlertSeverity.high,
    AlertSeverity.high: AlertSeverity.critical,
    AlertSeverity.critical: AlertSeverity.critical,
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def log_event(
    db: Session,
    run: ExecutionRun,
    level: str,
    stage: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> ExecutionLog:
    entry = ExecutionLog(run_id=run.id, level=level, stage=stage, message=message, details=details or {})
    db.add(entry)
    return entry


def audit(
    db: Session,
    actor: User | None,
    action: str,
    run: ExecutionRun | None,
    *,
    details: dict[str, Any] | None = None,
    entity_id: uuid.UUID | None = None,
    plan_id: uuid.UUID | None = None,
    incident_id: uuid.UUID | None = None,
) -> RemediationAuditLog:
    entry = RemediationAuditLog(
        actor_id=actor.id if actor else None,
        actor_email=actor.email if actor else "system",
        action=action,
        entity_type="execution_run" if run is not None else "execution",
        entity_id=run.id if run is not None else entity_id,
        plan_id=run.plan_id if run is not None else plan_id,
        incident_id=run.incident_id if run is not None else incident_id,
        details=details or {},
    )
    db.add(entry)
    db.flush()
    return entry


def incident_event(
    db: Session,
    incident_id: uuid.UUID,
    event_type: IncidentEventType,
    message: str,
    *,
    actor: User | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    db.add(
        IncidentEvent(
            incident_id=incident_id,
            event_type=event_type,
            message=message,
            actor_id=actor.id if actor else None,
            event_metadata=metadata or {},
        )
    )


def escalate_incident(
    db: Session,
    incident: Incident,
    *,
    reason: str,
    actor: User | None = None,
    run: ExecutionRun | None = None,
) -> dict[str, Any]:
    old = incident.severity
    new = SEVERITY_ESCALATION.get(old, AlertSeverity.critical)
    changed = new != old
    if changed:
        incident.severity = new
    message = (
        f"Incident escalated from {old.value} to {new.value}: {reason}"
        if changed
        else f"Incident remains at {new.value} (already maximum severity) after: {reason}"
    )
    incident_event(
        db,
        incident.id,
        IncidentEventType.remediation_escalated,
        message,
        actor=actor,
        metadata={
            "reason": reason,
            "previous_severity": old.value,
            "new_severity": new.value,
            "escalated": changed,
            "run_id": str(run.id) if run is not None else None,
            "run_reference": run.reference if run is not None else None,
        },
    )
    return {"previous_severity": old.value, "new_severity": new.value, "escalated": changed}


def load_run(db: Session, run_id: uuid.UUID, *, lock: bool = False) -> ExecutionRun:
    stmt = (
        select(ExecutionRun)
        .options(
            selectinload(ExecutionRun.steps),
            selectinload(ExecutionRun.logs),
            selectinload(ExecutionRun.verification),
        )
        .where(ExecutionRun.id == run_id)
        .execution_options(populate_existing=True)
    )
    if lock:
        stmt = stmt.with_for_update()
    run = db.scalar(stmt)
    if run is None:
        raise NotFoundError("Execution run not found")
    return run
