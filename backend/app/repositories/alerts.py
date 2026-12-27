from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.models.alert import Alert
from app.models.enums import AlertRule, AlertSeverity, AlertSource, AlertStatus
from app.repositories.base import BaseRepository


def _with_relations(stmt):
    return stmt.options(
        selectinload(Alert.service), selectinload(Alert.incident), selectinload(Alert.target)
    )


class AlertRepository(BaseRepository[Alert]):
    model = Alert

    def get(self, entity_id: uuid.UUID) -> Alert | None:
        stmt = _with_relations(select(Alert).where(Alert.id == entity_id))
        return self.db.scalars(stmt).first()

    def list(
        self,
        *,
        status: AlertStatus | None = None,
        severity: AlertSeverity | None = None,
        service_id: uuid.UUID | None = None,
        source: AlertSource | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Alert], int]:
        conditions = []
        if status is not None:
            conditions.append(Alert.status == status)
        if severity is not None:
            conditions.append(Alert.severity == severity)
        if service_id is not None:
            conditions.append(Alert.service_id == service_id)
        if source is not None:
            conditions.append(Alert.source == source)
        total = self.db.scalar(select(func.count()).select_from(Alert).where(*conditions)) or 0
        stmt = (
            _with_relations(select(Alert).where(*conditions))
            .order_by(Alert.last_seen_at.desc(), Alert.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(self.db.scalars(stmt).all()), total

    def get_open_for_service_rule(self, service_id: uuid.UUID, rule: AlertRule) -> Alert | None:
        stmt = (
            _with_relations(select(Alert).where(Alert.service_id == service_id))
            .where(
                Alert.rule == rule,
                Alert.status.in_([AlertStatus.open, AlertStatus.acknowledged]),
            )
            .order_by(Alert.created_at.desc())
            .limit(1)
        )
        return self.db.scalars(stmt).first()

    def get_open_for_external_key(self, external_key: str) -> Alert | None:
        stmt = (
            _with_relations(select(Alert).where(Alert.external_key == external_key))
            .where(Alert.status.in_([AlertStatus.open, AlertStatus.acknowledged]))
            .order_by(Alert.created_at.desc())
            .limit(1)
        )
        return self.db.scalars(stmt).first()

    def count_open_for_sources(self, sources: list[AlertSource]) -> int:
        stmt = (
            select(func.count())
            .select_from(Alert)
            .where(
                Alert.source.in_(sources),
                Alert.status.in_([AlertStatus.open, AlertStatus.acknowledged]),
            )
        )
        return int(self.db.scalar(stmt) or 0)

    def list_open_for_service(self, service_id: uuid.UUID) -> list[Alert]:
        stmt = (
            _with_relations(select(Alert).where(Alert.service_id == service_id))
            .where(
                Alert.rule != AlertRule.manual,
                Alert.status.in_([AlertStatus.open, AlertStatus.acknowledged]),
            )
            .order_by(Alert.created_at)
        )
        return list(self.db.scalars(stmt).all())

    def touch(self, alert: Alert, message: str | None = None) -> None:
        alert.last_seen_at = datetime.now(timezone.utc)
        alert.occurrences = (alert.occurrences or 0) + 1
        if message is not None and message != alert.description:
            alert.description = message
