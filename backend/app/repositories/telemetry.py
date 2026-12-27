from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.models.enums import ServiceEnvironment, TargetKind, TargetStatus
from app.models.monitoring import TelemetrySample, TelemetrySetting, TelemetryTarget


def ensure_telemetry_settings(db: Session) -> TelemetrySetting:
    settings = db.get(TelemetrySetting, 1)
    if settings is None:
        cfg = get_settings()
        settings = TelemetrySetting(
            id=1,
            enabled=cfg.telemetry_default_enabled,
            interval_seconds=cfg.telemetry_default_interval_seconds,
        )
        db.add(settings)
        db.commit()
        db.refresh(settings)
    return settings


class TelemetryRepository:
    def __init__(self, db: Session):
        self.db = db

    # ---- settings ----------------------------------------------------------------

    def settings(self) -> TelemetrySetting:
        return ensure_telemetry_settings(self.db)

    # ---- targets -----------------------------------------------------------------

    def get_target(self, target_id: uuid.UUID) -> TelemetryTarget | None:
        return self.db.get(TelemetryTarget, target_id)

    def get_target_by_name(self, name: str) -> TelemetryTarget | None:
        return self.db.scalars(select(TelemetryTarget).where(TelemetryTarget.name == name)).first()

    def get_target_by_series(
        self, job: str, instance: str, container_name: str | None
    ) -> TelemetryTarget | None:
        stmt = select(TelemetryTarget).where(
            TelemetryTarget.job == job,
            TelemetryTarget.instance == instance,
            TelemetryTarget.container_name.is_(None)
            if container_name is None
            else TelemetryTarget.container_name == container_name,
        )
        return self.db.scalars(stmt).first()

    def list_targets(
        self,
        *,
        environment: ServiceEnvironment | None = None,
        status: TargetStatus | None = None,
        kind: TargetKind | None = None,
        enabled: bool | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[TelemetryTarget], int]:
        conditions = []
        if environment is not None:
            conditions.append(TelemetryTarget.environment == environment)
        if status is not None:
            conditions.append(TelemetryTarget.status == status)
        if kind is not None:
            conditions.append(TelemetryTarget.kind == kind)
        if enabled is not None:
            conditions.append(TelemetryTarget.enabled == enabled)
        total = self.db.scalar(select(func.count()).select_from(TelemetryTarget).where(*conditions)) or 0
        stmt = (
            select(TelemetryTarget)
            .where(*conditions)
            .order_by(TelemetryTarget.environment, TelemetryTarget.name)
            .limit(limit)
            .offset(offset)
        )
        return list(self.db.scalars(stmt).all()), int(total)

    def list_all_targets(self) -> list[TelemetryTarget]:
        return list(self.db.scalars(select(TelemetryTarget).order_by(TelemetryTarget.name)).all())

    def list_enabled_targets(self) -> list[TelemetryTarget]:
        stmt = (
            select(TelemetryTarget)
            .where(TelemetryTarget.enabled.is_(True))
            .order_by(TelemetryTarget.name)
        )
        return list(self.db.scalars(stmt).all())

    def status_counts(self) -> dict[str, int]:
        counts = {"total": 0, "enabled": 0, "healthy": 0, "degraded": 0, "down": 0, "unknown": 0}
        rows = self.db.execute(
            select(TelemetryTarget.status, TelemetryTarget.enabled, func.count())
            .select_from(TelemetryTarget)
            .group_by(TelemetryTarget.status, TelemetryTarget.enabled)
        ).all()
        for status, enabled, count in rows:
            value = status.value if isinstance(status, TargetStatus) else str(status)
            counts["total"] += int(count)
            if enabled:
                counts["enabled"] += int(count)
            if value in counts:
                counts[value] += int(count)
        return counts

    # ---- samples -----------------------------------------------------------------

    def add_samples(
        self, target_id: uuid.UUID, metrics: dict[str, float], collected_at: datetime
    ) -> int:
        rows = [
            TelemetrySample(target_id=target_id, metric=metric, value=float(value), collected_at=collected_at)
            for metric, value in metrics.items()
            if value is not None
        ]
        self.db.add_all(rows)
        return len(rows)

    def _latest_stmt(self, *conditions):
        return (
            select(TelemetrySample)
            .where(*conditions)
            .distinct(TelemetrySample.target_id, TelemetrySample.metric)
            .order_by(
                TelemetrySample.target_id,
                TelemetrySample.metric,
                TelemetrySample.collected_at.desc(),
                TelemetrySample.id.desc(),
            )
        )

    def latest_metrics(self, target_id: uuid.UUID) -> dict[str, float]:
        rows = self.db.scalars(self._latest_stmt(TelemetrySample.target_id == target_id)).all()
        return {row.metric: row.value for row in rows}

    def latest_metrics_by_target(self, target_ids: list[uuid.UUID] | None = None) -> dict[uuid.UUID, dict[str, float]]:
        conditions = []
        if target_ids is not None:
            if not target_ids:
                return {}
            conditions.append(TelemetrySample.target_id.in_(target_ids))
        rows = self.db.scalars(self._latest_stmt(*conditions)).all()
        result: dict[uuid.UUID, dict[str, float]] = {}
        for row in rows:
            result.setdefault(row.target_id, {})[row.metric] = row.value
        return result

    def series(
        self, target_id: uuid.UUID, metric: str, since: datetime, limit: int = 1440
    ) -> list[TelemetrySample]:
        stmt = (
            select(TelemetrySample)
            .where(
                TelemetrySample.target_id == target_id,
                TelemetrySample.metric == metric,
                TelemetrySample.collected_at >= since,
            )
            .order_by(TelemetrySample.collected_at.asc(), TelemetrySample.id.asc())
            .limit(limit)
        )
        return list(self.db.scalars(stmt).all())

    def prune_samples(self, before: datetime) -> int:
        result = self.db.execute(
            delete(TelemetrySample).where(TelemetrySample.collected_at < before)
        )
        return int(result.rowcount or 0)

    def load_services_with_targets(self):
        from app.models.service import Service

        return list(
            self.db.scalars(
                select(Service).options(selectinload(Service.telemetry_target)).order_by(Service.name)
            ).all()
        )
