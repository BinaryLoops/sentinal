import uuid

from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, DbSession
from app.models.enums import DetectionEventStatus, DetectionKind
from app.schemas.common import Page
from app.schemas.intelligence import (
    DetectionEventRead,
    DetectionRunRead,
    TopologyRead,
)
from app.services.correlation import CorrelationEngine
from app.services.intelligence_service import (
    detection_event_read,
    list_detection_events,
    run_detection,
    topology,
)

router = APIRouter(prefix="/intelligence", tags=["intelligence"])


@router.get(
    "/detection-events",
    response_model=Page[DetectionEventRead],
    summary="List deterministic detection events (threshold, statistical, trend, forecast, telemetry gaps)",
)
def detection_events(
    db: DbSession,
    user: CurrentUser,
    status_filter: DetectionEventStatus | None = Query(default=None, alias="status"),
    kind: DetectionKind | None = None,
    service_id: uuid.UUID | None = None,
    target_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Page[DetectionEventRead]:
    rows, total = list_detection_events(
        db,
        status=status_filter,
        kind=kind,
        service_id=service_id,
        target_id=target_id,
        limit=limit,
        offset=offset,
    )
    return Page(
        items=[detection_event_read(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/detection/run",
    response_model=DetectionRunRead,
    summary="Run the detection engine now across all enabled telemetry targets",
)
def run_detection_now(db: DbSession, user: CurrentUser) -> DetectionRunRead:
    return run_detection(db)


@router.get("/alert-groups", summary="Open alerts grouped by correlation with confidence and reasons")
def alert_groups(db: DbSession, user: CurrentUser) -> list[dict]:
    from app.core.config import get_settings

    config = get_settings()
    engine = CorrelationEngine(
        db, window_minutes=config.correlation_window_minutes, min_score=config.correlation_min_score
    )
    return [group.as_dict() for group in engine.grouped()]


@router.get("/topology", response_model=TopologyRead, summary="Service dependency topology")
def service_topology(db: DbSession, user: CurrentUser) -> TopologyRead:
    return topology(db)
