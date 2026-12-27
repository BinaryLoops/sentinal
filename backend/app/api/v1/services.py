import uuid

from fastapi import APIRouter, Query, Response, status

from app.api.deps import CurrentUser, DbSession
from app.models.enums import MonitoringSource, ServiceEnvironment, ServiceStatus
from app.schemas.common import Page
from app.schemas.intelligence import (
    DetectionConfigRead,
    DetectionConfigUpdate,
    ServiceDependencyCreate,
    ServiceDependencyRead,
)
from app.schemas.monitoring import ServiceCheckResult
from app.schemas.service import (
    ServiceCheckRead,
    ServiceCreate,
    ServiceDetail,
    ServiceRead,
    ServiceUpdate,
)
from app.services.monitoring_service import MonitoringService
from app.services.registry_service import ServiceRegistryService
from app.services.telemetry_service import TelemetryService

router = APIRouter(prefix="/services", tags=["services"])


@router.get("", response_model=Page[ServiceRead], summary="List registered services")
def list_services(
    db: DbSession,
    user: CurrentUser,
    environment: ServiceEnvironment | None = None,
    status_filter: ServiceStatus | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> Page[ServiceRead]:
    items, total = ServiceRegistryService(db).list(
        environment=environment, status=status_filter, q=q, limit=limit, offset=offset
    )
    return Page(
        items=[ServiceRead.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "", response_model=ServiceRead, status_code=status.HTTP_201_CREATED, summary="Register a service"
)
def create_service(payload: ServiceCreate, db: DbSession, user: CurrentUser) -> ServiceRead:
    service = ServiceRegistryService(db).create(payload, user)
    return ServiceRead.model_validate(service)


@router.get("/{service_id}", response_model=ServiceDetail, summary="Service details with recent checks")
def get_service(service_id: uuid.UUID, db: DbSession, user: CurrentUser) -> ServiceDetail:
    return ServiceRegistryService(db).get_detail(service_id)


@router.patch("/{service_id}", response_model=ServiceRead, summary="Update a service")
def update_service(
    service_id: uuid.UUID, payload: ServiceUpdate, db: DbSession, user: CurrentUser
) -> ServiceRead:
    service = ServiceRegistryService(db).update(service_id, payload)
    return ServiceRead.model_validate(service)


@router.delete(
    "/{service_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Remove a service"
)
def delete_service(service_id: uuid.UUID, db: DbSession, user: CurrentUser) -> Response:
    ServiceRegistryService(db).delete(service_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{service_id}/checks",
    response_model=list[ServiceCheckRead],
    summary="Recent health checks for a service",
)
def list_service_checks(
    service_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    limit: int = Query(default=20, ge=1, le=100),
) -> list[ServiceCheckRead]:
    return ServiceRegistryService(db).recent_checks(service_id, limit)


@router.post(
    "/{service_id}/check",
    response_model=ServiceCheckResult,
    summary="Run one real health check now",
    description=(
        "Runs one check for the service's monitoring source: a real HTTP probe of endpoint_url, "
        "a live Prometheus refresh of the linked infrastructure target, or (legacy demo only) "
        "one simulated check. Services with monitoring_source 'none' return 400."
    ),
)
async def check_service_now(
    service_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> ServiceCheckResult:
    registry = ServiceRegistryService(db)
    service = registry.get_or_404(service_id)
    if service.monitoring_source == MonitoringSource.simulated:
        return MonitoringService(db).check_service(service)
    outcome = await TelemetryService(db).check_service(service)
    return ServiceCheckResult(
        check=ServiceCheckRead.model_validate(outcome.check),
        status_changed=outcome.status_changed,
        alerts_created=outcome.alerts_created,
        alerts_resolved=outcome.alerts_resolved,
        incidents_created=outcome.incidents_created,
    )


@router.get(
    "/{service_id}/dependencies",
    response_model=list[ServiceDependencyRead],
    summary="Services this service depends on (used by correlation and root-cause analysis)",
)
def list_service_dependencies(
    service_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> list[ServiceDependencyRead]:
    from app.services.intelligence_service import list_dependencies

    ServiceRegistryService(db).get_or_404(service_id)
    return list_dependencies(db, service_id)


@router.post(
    "/{service_id}/dependencies",
    response_model=ServiceDependencyRead,
    status_code=status.HTTP_201_CREATED,
    summary="Record that this service depends on another service",
)
def add_service_dependency(
    service_id: uuid.UUID,
    payload: ServiceDependencyCreate,
    db: DbSession,
    user: CurrentUser,
) -> ServiceDependencyRead:
    from app.services.intelligence_service import create_dependency

    service = ServiceRegistryService(db).get_or_404(service_id)
    return create_dependency(db, service, payload)


@router.delete(
    "/{service_id}/dependencies/{dependency_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a recorded service dependency",
)
def remove_service_dependency(
    service_id: uuid.UUID, dependency_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> Response:
    from app.services.intelligence_service import delete_dependency

    ServiceRegistryService(db).get_or_404(service_id)
    delete_dependency(db, service_id, dependency_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{service_id}/detection-config",
    response_model=DetectionConfigRead,
    summary="Effective detection settings for a service (defaults plus per-service overrides)",
)
def get_detection_config(
    service_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> DetectionConfigRead:
    from app.services.intelligence_service import detection_config_read

    service = ServiceRegistryService(db).get_or_404(service_id)
    return detection_config_read(db, service)


@router.put(
    "/{service_id}/detection-config",
    response_model=DetectionConfigRead,
    summary="Override detection thresholds, anomaly sensitivity and correlation score for a service",
)
def put_detection_config(
    service_id: uuid.UUID,
    payload: DetectionConfigUpdate,
    db: DbSession,
    user: CurrentUser,
) -> DetectionConfigRead:
    from app.services.intelligence_service import update_detection_config

    service = ServiceRegistryService(db).get_or_404(service_id)
    return update_detection_config(db, service, payload)
