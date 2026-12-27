"""Change/deployment events derived from webhooks/syncs and correlated with incidents."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.enums import IncidentStatus
from app.models.incident import Incident
from app.models.integrations_platform import ChangeEvent
from app.models.service import Service

CORRELATION_LOOKBACK = timedelta(hours=2)
CORRELATION_LOOKAHEAD = timedelta(hours=1)
OPEN_INCIDENT_STATUSES = (
    IncidentStatus.open,
    IncidentStatus.investigating,
    IncidentStatus.identified,
    IncidentStatus.monitoring,
)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def match_service(db: Session, organization_id: uuid.UUID, service_name: str) -> Service | None:
    name = (service_name or "").strip().lower()
    if not name:
        return None
    return db.scalar(
        select(Service).where(Service.organization_id == organization_id, Service.name.ilike(name)).limit(1)
    )


def upsert_change_event(
    db: Session,
    *,
    organization_id: uuid.UUID,
    integration_id: uuid.UUID | None,
    source: str,
    change: dict,
    now: datetime | None = None,
) -> tuple[ChangeEvent, bool]:
    """Insert or update a change event by (organization, source, external id); link incidents."""
    current = now or datetime.now(timezone.utc)
    external_id = str(change.get("external_id") or "")[:160]
    if not external_id:
        external_id = f"change:{uuid.uuid4()}"
    occurred_at = change.get("occurred_at")
    if isinstance(occurred_at, str):
        try:
            occurred_at = datetime.fromisoformat(occurred_at.replace("Z", "+00:00"))
        except ValueError:
            occurred_at = current
    if not isinstance(occurred_at, datetime):
        occurred_at = current
    occurred_at = _aware(occurred_at)
    event = db.scalar(
        select(ChangeEvent).where(
            ChangeEvent.organization_id == organization_id,
            ChangeEvent.source == source,
            ChangeEvent.external_id == external_id,
        )
    )
    created = event is None
    service_name = str(change.get("service_name") or "")[:160]
    service = match_service(db, organization_id, service_name)
    if event is None:
        event = ChangeEvent(
            organization_id=organization_id,
            integration_id=integration_id,
            source=source[:48],
            external_id=external_id,
            kind=str(change.get("kind") or "change")[:32],
            occurred_at=occurred_at,
            service_name=service_name,
        )
        db.add(event)
    event.integration_id = integration_id or event.integration_id
    event.kind = str(change.get("kind") or event.kind or "change")[:32]
    event.title = str(change.get("title") or "")[:300]
    event.environment = str(change.get("environment") or "")[:48]
    event.service_name = service_name
    event.service_id = service.id if service is not None else None
    event.actor = str(change.get("actor") or "")[:160]
    event.commit_sha = str(change.get("commit_sha") or "")[:80]
    event.url = str(change.get("url") or "")[:500]
    event.status = str(change.get("status") or "")[:32]
    event.occurred_at = occurred_at
    event.details = change.get("details") or {}
    if event.incident_id is None and service is not None:
        incident = db.scalar(
            select(Incident)
            .where(
                Incident.organization_id == organization_id,
                Incident.service_id == service.id,
                Incident.status.in_(OPEN_INCIDENT_STATUSES),
            )
            .order_by(Incident.created_at.desc())
            .limit(1)
        )
        if incident is not None and _window_contains(incident, occurred_at, current):
            event.incident_id = incident.id
    db.flush()
    return event, created


def _window_contains(incident: Incident, moment: datetime, now: datetime) -> bool:
    start = _aware(incident.created_at) - CORRELATION_LOOKBACK
    end = _aware(incident.resolved_at or incident.closed_at or now) + CORRELATION_LOOKAHEAD
    return start <= moment <= end


def correlate_changes_for_incident(db: Session, incident: Incident, *, limit: int = 50) -> list[ChangeEvent]:
    now = datetime.now(timezone.utc)
    start = _aware(incident.created_at) - CORRELATION_LOOKBACK
    end = _aware(incident.resolved_at or incident.closed_at or now) + CORRELATION_LOOKAHEAD
    stmt = select(ChangeEvent).where(
        ChangeEvent.organization_id == incident.organization_id,
        ChangeEvent.occurred_at >= start,
        ChangeEvent.occurred_at <= end,
    )
    if incident.service_id is not None:
        stmt = stmt.where(or_(ChangeEvent.service_id == incident.service_id, ChangeEvent.incident_id == incident.id))
    elif incident.service_name:
        stmt = stmt.where(
            or_(
                ChangeEvent.service_name.ilike(incident.service_name),
                ChangeEvent.incident_id == incident.id,
            )
        )
    else:
        stmt = stmt.where(ChangeEvent.incident_id == incident.id)
    rows = list(db.scalars(stmt.order_by(ChangeEvent.occurred_at.desc()).limit(min(limit, 200))))
    linked_open = set()
    for row in rows:
        if row.incident_id is None and incident.status in OPEN_INCIDENT_STATUSES:
            row.incident_id = incident.id
            linked_open.add(row.id)
    if linked_open:
        db.flush()
    return rows
