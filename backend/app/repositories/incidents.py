from __future__ import annotations

import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload

from app.models.enums import AlertSeverity, IncidentStatus
from app.models.incident import Incident, IncidentEvent
from app.repositories.base import BaseRepository


def _with_summary_relations(stmt):
    return stmt.options(
        selectinload(Incident.service),
        selectinload(Incident.assignee),
        selectinload(Incident.creator),
        selectinload(Incident.source_alert),
    )


class IncidentRepository(BaseRepository[Incident]):
    model = Incident

    def get_detail(self, entity_id: uuid.UUID) -> Incident | None:
        stmt = _with_summary_relations(select(Incident).where(Incident.id == entity_id)).options(
            selectinload(Incident.events).selectinload(IncidentEvent.actor)
        )
        return self.db.scalars(stmt).first()

    def get(self, entity_id: uuid.UUID) -> Incident | None:
        stmt = _with_summary_relations(select(Incident).where(Incident.id == entity_id))
        return self.db.scalars(stmt).first()

    def list(
        self,
        *,
        status: IncidentStatus | None = None,
        severity: AlertSeverity | None = None,
        service_id: uuid.UUID | None = None,
        q: str | None = None,
        open_only: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Incident], int]:
        conditions = []
        if status is not None:
            conditions.append(Incident.status == status)
        if open_only:
            conditions.append(
                Incident.status.notin_([IncidentStatus.resolved, IncidentStatus.closed])
            )
        if severity is not None:
            conditions.append(Incident.severity == severity)
        if service_id is not None:
            conditions.append(Incident.service_id == service_id)
        if q:
            pattern = f"%{q.strip().lower()}%"
            conditions.append(
                or_(
                    func.lower(Incident.title).like(pattern),
                    func.lower(Incident.summary).like(pattern),
                )
            )
        total = self.db.scalar(
            select(func.count()).select_from(Incident).where(*conditions)
        ) or 0
        stmt = (
            _with_summary_relations(select(Incident).where(*conditions))
            .order_by(Incident.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(self.db.scalars(stmt).all()), total

    def refresh_detail(self, incident: Incident) -> Incident:
        self.db.expire(incident, ["events"])
        return self.get_detail(incident.id)
