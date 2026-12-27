from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.models.enums import MonitoringSource
from app.models.service import Service
from app.models.user import User
from app.repositories.services import ServiceRepository
from app.repositories.telemetry import TelemetryRepository
from app.schemas.service import (
    ServiceCheckRead,
    ServiceCreate,
    ServiceDetail,
    ServiceRead,
    ServiceUpdate,
)

NON_NULLABLE_FIELDS = {
    "name",
    "description",
    "environment",
    "tier",
    "owner",
    "monitoring_enabled",
    "simulation_profile",
    "monitoring_source",
}


class ServiceRegistryService:
    def __init__(self, db: Session):
        self.db = db
        self.services = ServiceRepository(db)

    def list(
        self,
        *,
        environment=None,
        status=None,
        q: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[Service], int]:
        return self.services.list(
            environment=environment, status=status, q=q, limit=limit, offset=offset
        )

    def get_or_404(self, service_id: uuid.UUID) -> Service:
        service = self.services.get(service_id)
        if service is None:
            raise NotFoundError("Service not found")
        return service

    def get_detail(self, service_id: uuid.UUID) -> ServiceDetail:
        service = self.get_or_404(service_id)
        checks = [ServiceCheckRead.model_validate(c) for c in self.services.recent_checks(service_id)]
        return ServiceDetail(
            **ServiceRead.model_validate(service).model_dump(),
            recent_checks=checks,
            checks=checks,
            open_alert_count=self.services.count_open_alerts(service_id),
            active_incident_count=self.services.count_active_incidents(service_id),
        )

    def _resolve_target(self, target_id: uuid.UUID | None):
        if target_id is None:
            return None
        target = TelemetryRepository(self.db).get_target(target_id)
        if target is None:
            raise BadRequestError("telemetry_target_id does not match a registered infrastructure target")
        return target

    @staticmethod
    def _validate_source(
        source: MonitoringSource,
        endpoint_url: str | None,
        telemetry_target_id: uuid.UUID | None,
    ) -> None:
        if source == MonitoringSource.http_probe and not endpoint_url:
            raise BadRequestError("HTTP probe monitoring requires endpoint_url")
        if source == MonitoringSource.prometheus and telemetry_target_id is None:
            raise BadRequestError("Prometheus monitoring requires telemetry_target_id")
        if source != MonitoringSource.prometheus and telemetry_target_id is not None:
            raise BadRequestError("telemetry_target_id can only be set when monitoring_source is 'prometheus'")

    def create(self, data: ServiceCreate, actor: User) -> Service:
        existing = self.services.get_by_name(data.name)
        if existing is not None:
            raise ConflictError(f"A service named '{existing.name}' is already registered")
        if data.monitoring_source is not None:
            source = data.monitoring_source
        else:
            source = MonitoringSource.http_probe if data.endpoint_url else MonitoringSource.none
        self._validate_source(source, data.endpoint_url, data.telemetry_target_id)
        telemetry_target_id = data.telemetry_target_id if source == MonitoringSource.prometheus else None
        target = self._resolve_target(telemetry_target_id)
        service = Service(
            name=data.name,
            description=data.description,
            environment=data.environment,
            tier=data.tier,
            owner=data.owner,
            endpoint_url=data.endpoint_url,
            monitoring_enabled=data.monitoring_enabled,
            simulation_profile=data.simulation_profile,
            monitoring_source=source,
            telemetry_target_id=target.id if target is not None else None,
            telemetry_target=target,
            created_by=actor.id,
        )
        self.services.add(service)
        self.db.commit()
        self.db.refresh(service)
        return self.services.get(service.id) or service

    def update(self, service_id: uuid.UUID, data: ServiceUpdate) -> Service:
        service = self.get_or_404(service_id)
        changes = data.model_dump(exclude_unset=True)
        if "name" in changes and changes["name"] is not None:
            if changes["name"].lower() != service.name.lower():
                existing = self.services.get_by_name(changes["name"])
                if existing is not None and existing.id != service.id:
                    raise ConflictError(f"A service named '{existing.name}' is already registered")
        for field, value in changes.items():
            if field in {"monitoring_source", "telemetry_target_id"}:
                continue
            if value is None and field in NON_NULLABLE_FIELDS:
                continue
            setattr(service, field, value)
        source = changes.get("monitoring_source") or service.monitoring_source
        if "telemetry_target_id" in changes:
            linked_id = changes["telemetry_target_id"]
        elif source == MonitoringSource.prometheus:
            linked_id = service.telemetry_target_id
        else:
            linked_id = None
        self._validate_source(source, service.endpoint_url, linked_id)
        target = self._resolve_target(linked_id)
        service.monitoring_source = source
        service.telemetry_target_id = target.id if target is not None else None
        service.telemetry_target = target
        self.db.commit()
        self.db.refresh(service)
        return self.services.get(service.id) or service

    def delete(self, service_id: uuid.UUID) -> None:
        service = self.get_or_404(service_id)
        self.services.delete(service)
        self.db.commit()

    def recent_checks(self, service_id: uuid.UUID, limit: int = 20) -> list[ServiceCheckRead]:
        self.get_or_404(service_id)
        return [ServiceCheckRead.model_validate(c) for c in self.services.recent_checks(service_id, limit)]
