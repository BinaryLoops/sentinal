from __future__ import annotations

import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload

from app.models.enums import ServiceEnvironment, ServiceStatus
from app.models.monitoring import ServiceCheck
from app.models.service import Service
from app.repositories.base import BaseRepository


def _with_target(stmt):
    return stmt.options(selectinload(Service.telemetry_target))


class ServiceRepository(BaseRepository[Service]):
    model = Service

    def get(self, entity_id: uuid.UUID) -> Service | None:
        return self.db.scalars(_with_target(select(Service).where(Service.id == entity_id))).first()

    def get_by_name(self, name: str) -> Service | None:
        stmt = _with_target(select(Service).where(func.lower(Service.name) == name.strip().lower()))
        return self.db.scalars(stmt).first()

    def list(
        self,
        *,
        environment: ServiceEnvironment | None = None,
        status: ServiceStatus | None = None,
        q: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[Service], int]:
        conditions = []
        if environment is not None:
            conditions.append(Service.environment == environment)
        if status is not None:
            conditions.append(Service.status == status)
        if q:
            pattern = f"%{q.strip().lower()}%"
            conditions.append(
                or_(
                    func.lower(Service.name).like(pattern),
                    func.lower(Service.owner).like(pattern),
                    func.lower(Service.description).like(pattern),
                )
            )
        total = self.db.scalar(
            select(func.count()).select_from(Service).where(*conditions)
        ) or 0
        stmt = (
            _with_target(select(Service))
            .where(*conditions)
            .order_by(Service.created_at.desc(), Service.name)
            .limit(limit)
            .offset(offset)
        )
        return list(self.db.scalars(stmt).all()), total

    def list_monitored_simulated(self) -> list[Service]:
        stmt = (
            _with_target(select(Service))
            .where(
                Service.monitoring_enabled.is_(True),
                Service.monitoring_source == "simulated",
            )
            .order_by(Service.name)
        )
        return list(self.db.scalars(stmt).all())

    def recent_checks(self, service_id: uuid.UUID, limit: int = 20) -> list[ServiceCheck]:
        stmt = (
            select(ServiceCheck)
            .where(ServiceCheck.service_id == service_id)
            .order_by(ServiceCheck.checked_at.desc())
            .limit(limit)
        )
        return list(self.db.scalars(stmt).all())

    def count_open_alerts(self, service_id: uuid.UUID) -> int:
        from app.models.alert import Alert
        from app.models.enums import AlertStatus

        return (
            self.db.scalar(
                select(func.count())
                .select_from(Alert)
                .where(
                    Alert.service_id == service_id,
                    Alert.status.in_([AlertStatus.open, AlertStatus.acknowledged]),
                )
            )
            or 0
        )

    def count_active_incidents(self, service_id: uuid.UUID) -> int:
        from app.models.enums import IncidentStatus
        from app.models.incident import Incident

        terminal = [IncidentStatus.resolved, IncidentStatus.closed]
        return (
            self.db.scalar(
                select(func.count())
                .select_from(Incident)
                .where(
                    Incident.service_id == service_id,
                    Incident.status.notin_(terminal),
                )
            )
            or 0
        )
