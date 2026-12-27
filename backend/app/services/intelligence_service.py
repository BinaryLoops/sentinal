from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings, get_settings
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.models.enums import DetectionEventStatus, DetectionKind, TargetKind
from app.models.incident import Incident
from app.models.intelligence import (
    DetectionConfig,
    DetectionEvent,
    Investigation,
    ServiceDependency,
)
from app.models.service import Service
from app.schemas.intelligence import (
    DetectionConfigRead,
    DetectionConfigUpdate,
    DetectionEventRead,
    DetectionRunRead,
    IncidentIntelligenceRead,
    InvestigationRead,
    RootCauseCandidateRead,
    ServiceDependencyCreate,
    ServiceDependencyRead,
    TopologyEdgeRead,
    TopologyNodeRead,
    TopologyRead,
)
from app.services.ai_investigator import latest_investigation, serialize_investigation
from app.services.alert_normalize import utcnow
from app.services.correlation import CorrelationEngine
from app.services.detection import DetectionEngine, DetectionSettings
from app.services.incident_intelligence import IncidentIntelligence
from app.services.rca import RootCauseAnalyzer


def incident_intelligence(
    db: Session, incident: Incident, settings: Settings | None = None, *, persist: bool = True
) -> IncidentIntelligenceRead:
    cfg = settings or get_settings()
    IncidentIntelligence(db, cfg).refresh_incident(incident)
    if persist:
        db.commit()
    analysis = RootCauseAnalyzer(db, cfg).analyze(incident)
    latest = latest_investigation(db, incident.id)
    count = db.scalar(
        select(func.count()).select_from(Investigation).where(Investigation.incident_id == incident.id)
    ) or 0
    return IncidentIntelligenceRead(
        incident_id=incident.id,
        incident_reference=incident.reference,
        incident_status=incident.status.value,
        investigation_status=incident.investigation_status,
        generated_at=utcnow(),
        confidence=incident.confidence,
        correlation=incident.correlation or {},
        root_causes=[RootCauseCandidateRead.model_validate(c.as_dict()) for c in analysis.candidates],
        evidence=analysis.as_dict()["evidence"],
        missing_information=analysis.missing_information,
        affected_components=analysis.affected_components,
        affected_services=analysis.affected_services,
        affected_targets=analysis.affected_targets,
        latest_investigation=InvestigationRead.model_validate(serialize_investigation(latest)) if latest else None,
        investigation_count=int(count),
    )


def investigation_read(investigation: Investigation) -> InvestigationRead:
    return InvestigationRead.model_validate(serialize_investigation(investigation))


def list_investigations(db: Session, incident_id: uuid.UUID, limit: int = 20) -> list[InvestigationRead]:
    rows = db.scalars(
        select(Investigation)
        .where(Investigation.incident_id == incident_id)
        .order_by(Investigation.created_at.desc(), Investigation.id.desc())
        .limit(limit)
    ).all()
    return [investigation_read(row) for row in rows]


def list_detection_events(
    db: Session,
    *,
    status: DetectionEventStatus | None = None,
    kind: DetectionKind | None = None,
    service_id: uuid.UUID | None = None,
    target_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[DetectionEvent], int]:
    query = select(DetectionEvent).options(
        selectinload(DetectionEvent.service), selectinload(DetectionEvent.target)
    )
    count_query = select(func.count()).select_from(DetectionEvent)
    conditions = []
    if status is not None:
        conditions.append(DetectionEvent.status == status)
    if kind is not None:
        conditions.append(DetectionEvent.kind == kind)
    if service_id is not None:
        conditions.append(DetectionEvent.service_id == service_id)
    if target_id is not None:
        conditions.append(DetectionEvent.target_id == target_id)
    for condition in conditions:
        query = query.where(condition)
        count_query = count_query.where(condition)
    total = db.scalar(count_query) or 0
    rows = list(
        db.scalars(query.order_by(DetectionEvent.last_seen_at.desc()).limit(limit).offset(offset)).all()
    )
    return rows, int(total)


def detection_event_read(event: DetectionEvent) -> DetectionEventRead:
    return DetectionEventRead(
        id=event.id,
        service_id=event.service_id,
        service_name=event.service_name,
        target_id=event.target_id,
        target_name=event.target_name,
        metric=event.metric,
        kind=event.kind,
        status=event.status,
        severity=event.severity,
        title=event.title,
        message=event.message,
        value=event.value,
        baseline=event.baseline,
        score=event.score,
        fingerprint=event.fingerprint,
        evidence=event.evidence or {},
        detected_at=event.detected_at,
        last_seen_at=event.last_seen_at,
        resolved_at=event.resolved_at,
        alert_id=event.alert_id,
    )


def run_detection(db: Session, settings: Settings | None = None, now: datetime | None = None) -> DetectionRunRead:
    cfg = settings or get_settings()
    summary = DetectionEngine(db, cfg).run(now=now)
    payload = summary.as_dict()
    return DetectionRunRead(**payload, enabled=bool(cfg.detection_enabled))


# ---- detection configuration --------------------------------------------------------


def _config_overrides(config: DetectionConfig | None) -> dict[str, Any]:
    fields = [
        "enabled",
        "ewma_alpha",
        "anomaly_sigma",
        "min_baseline_samples",
        "rate_of_change_percent_per_minute",
        "forecast_horizon_minutes",
        "missing_telemetry_cycles",
        "correlation_min_score",
        "auto_correlate",
        "cpu_threshold",
        "memory_threshold",
        "disk_threshold",
    ]
    if config is None:
        return {field: None for field in fields}
    return {field: getattr(config, field) for field in fields}


def detection_config_read(db: Session, service: Service, settings: Settings | None = None) -> DetectionConfigRead:
    cfg = settings or get_settings()
    config = db.scalars(select(DetectionConfig).where(DetectionConfig.service_id == service.id)).first()
    det = DetectionSettings.from_config(cfg, config)
    effective = {
        "enabled": True if config is None else config.enabled,
        "ewma_alpha": det.ewma_alpha,
        "anomaly_sigma": det.anomaly_sigma,
        "min_baseline_samples": det.min_baseline_samples,
        "rate_of_change_percent_per_minute": det.rate_of_change_pct_per_min,
        "forecast_horizon_minutes": det.forecast_horizon_minutes,
        "missing_telemetry_cycles": det.missing_telemetry_cycles,
        "correlation_min_score": (
            config.correlation_min_score if config and config.correlation_min_score is not None else cfg.correlation_min_score
        ),
        "auto_correlate": True if config is None else config.auto_correlate,
        "cpu_threshold": (
            config.cpu_threshold if config and config.cpu_threshold is not None else cfg.detection_cpu_threshold
        ),
        "memory_threshold": (
            config.memory_threshold
            if config and config.memory_threshold is not None
            else cfg.detection_memory_threshold
        ),
        "disk_threshold": (
            config.disk_threshold if config and config.disk_threshold is not None else cfg.detection_disk_threshold
        ),
    }
    return DetectionConfigRead(service_id=service.id, overrides=_config_overrides(config), effective=effective)


def update_detection_config(
    db: Session, service: Service, payload: DetectionConfigUpdate, settings: Settings | None = None
) -> DetectionConfigRead:
    config = db.scalars(select(DetectionConfig).where(DetectionConfig.service_id == service.id)).first()
    if config is None:
        config = DetectionConfig(service_id=service.id)
        db.add(config)
    data = payload.model_dump(exclude_unset=True)
    if data.get("enabled") is None and "enabled" in data:
        data.pop("enabled")
    if data.get("auto_correlate") is None and "auto_correlate" in data:
        data.pop("auto_correlate")
    if data.get("enabled") is None:
        config.enabled = True if config.enabled is None else config.enabled
    if data.get("auto_correlate") is None:
        config.auto_correlate = True if config.auto_correlate is None else config.auto_correlate
    for key, value in data.items():
        setattr(config, key, value)
    db.commit()
    db.refresh(config)
    return detection_config_read(db, service, settings)


# ---- service dependencies ----------------------------------------------------------


def dependency_read(db: Session, edge: ServiceDependency) -> ServiceDependencyRead:
    service = db.get(Service, edge.service_id)
    depends_on = db.get(Service, edge.depends_on_service_id)
    if service is None or depends_on is None:
        raise NotFoundError("Service not found")
    return ServiceDependencyRead(
        id=edge.id,
        service_id=edge.service_id,
        service_name=service.name,
        depends_on_service_id=edge.depends_on_service_id,
        depends_on_name=depends_on.name,
        depends_on_status=depends_on.status,
        description=edge.description,
        created_at=edge.created_at,
    )


def list_dependencies(db: Session, service_id: uuid.UUID | None = None) -> list[ServiceDependencyRead]:
    query = select(ServiceDependency)
    if service_id is not None:
        query = query.where(ServiceDependency.service_id == service_id)
    edges = db.scalars(query.order_by(ServiceDependency.created_at)).all()
    return [dependency_read(db, edge) for edge in edges]


def create_dependency(
    db: Session, service: Service, payload: ServiceDependencyCreate
) -> ServiceDependencyRead:
    if payload.depends_on_service_id == service.id:
        raise BadRequestError("A service cannot depend on itself")
    target = db.get(Service, payload.depends_on_service_id)
    if target is None:
        raise NotFoundError("Dependency service not found")
    existing = db.scalars(
        select(ServiceDependency).where(
            ServiceDependency.service_id == service.id,
            ServiceDependency.depends_on_service_id == payload.depends_on_service_id,
        )
    ).first()
    if existing is not None:
        raise ConflictError("This dependency already exists")
    edge = ServiceDependency(
        service_id=service.id,
        depends_on_service_id=payload.depends_on_service_id,
        description=payload.description.strip(),
    )
    db.add(edge)
    db.commit()
    db.refresh(edge)
    return dependency_read(db, edge)


def delete_dependency(db: Session, service_id: uuid.UUID, dependency_id: uuid.UUID) -> None:
    edge = db.get(ServiceDependency, dependency_id)
    if edge is None or edge.service_id != service_id:
        raise NotFoundError("Dependency not found")
    db.delete(edge)
    db.commit()


def topology(db: Session) -> TopologyRead:
    services = db.scalars(select(Service).order_by(Service.name)).all()
    edges = db.scalars(select(ServiceDependency)).all()
    return TopologyRead(
        nodes=[
            TopologyNodeRead(id=s.id, name=s.name, status=s.status, tier=s.tier.value) for s in services
        ],
        edges=[
            TopologyEdgeRead(
                service_id=edge.service_id,
                depends_on_service_id=edge.depends_on_service_id,
                description=edge.description,
            )
            for edge in edges
        ],
    )
