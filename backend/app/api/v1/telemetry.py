import uuid

from fastapi import APIRouter, Query, status

from app.api.deps import CurrentUser, DbSession
from app.models.enums import ServiceEnvironment, TargetKind, TargetStatus
from app.schemas.common import Page
from app.schemas.telemetry import (
    CollectionResult,
    InfraTargetCreate,
    InfraTargetDetail,
    InfraTargetRead,
    InfraTargetUpdate,
    MetricSeries,
    TelemetryOverview,
    TelemetrySettingsRead,
    TelemetrySettingsUpdate,
    TelemetryStatus,
)
from app.services.telemetry_service import TelemetryService

router = APIRouter(prefix="/telemetry", tags=["telemetry"])


@router.get("/status", response_model=TelemetryStatus)
async def telemetry_status(db: DbSession, _user: CurrentUser) -> TelemetryStatus:
    return await TelemetryService(db).status()


@router.post("/collect", response_model=CollectionResult)
async def collect_now(db: DbSession, _user: CurrentUser) -> CollectionResult:
    return await TelemetryService(db).collect_all()


@router.get("/overview", response_model=TelemetryOverview)
async def telemetry_overview(db: DbSession, _user: CurrentUser) -> TelemetryOverview:
    return await TelemetryService(db).overview()


@router.get("/settings", response_model=TelemetrySettingsRead)
def telemetry_settings(db: DbSession, _user: CurrentUser) -> TelemetrySettingsRead:
    return TelemetryService(db).get_settings()


@router.patch("/settings", response_model=TelemetrySettingsRead)
def update_telemetry_settings(
    payload: TelemetrySettingsUpdate, db: DbSession, _user: CurrentUser
) -> TelemetrySettingsRead:
    return TelemetryService(db).update_settings(payload)


@router.get("/targets", response_model=Page[InfraTargetRead])
def list_targets(
    db: DbSession,
    _user: CurrentUser,
    environment: ServiceEnvironment | None = None,
    target_status: TargetStatus | None = Query(default=None, alias="status"),
    kind: TargetKind | None = None,
    enabled: bool | None = None,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Page[InfraTargetRead]:
    items, total = TelemetryService(db).list_targets(
        environment=environment,
        status=target_status,
        kind=kind,
        enabled=enabled,
        limit=limit,
        offset=offset,
    )
    return Page(items=items, total=total, limit=limit, offset=offset)


@router.post("/targets", response_model=InfraTargetRead, status_code=status.HTTP_201_CREATED)
def create_target(
    payload: InfraTargetCreate, db: DbSession, user: CurrentUser
) -> InfraTargetRead:
    return TelemetryService(db).create_target(payload, user.id)


@router.get("/targets/{target_id}", response_model=InfraTargetDetail)
def get_target(target_id: uuid.UUID, db: DbSession, _user: CurrentUser) -> InfraTargetDetail:
    return TelemetryService(db).get_target_detail(target_id)


@router.patch("/targets/{target_id}", response_model=InfraTargetRead)
def update_target(
    target_id: uuid.UUID, payload: InfraTargetUpdate, db: DbSession, _user: CurrentUser
) -> InfraTargetRead:
    return TelemetryService(db).update_target(target_id, payload)


@router.delete("/targets/{target_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_target(target_id: uuid.UUID, db: DbSession, _user: CurrentUser) -> None:
    TelemetryService(db).delete_target(target_id)


@router.get("/targets/{target_id}/metrics", response_model=MetricSeries)
def target_metrics(
    target_id: uuid.UUID,
    db: DbSession,
    _user: CurrentUser,
    metric: str = Query(default="cpu_usage_percent"),
    minutes: int = Query(default=60, ge=5, le=10080),
) -> MetricSeries:
    return TelemetryService(db).metric_series(target_id, metric, minutes)
