import uuid

from fastapi import APIRouter, Query, status

from app.api.deps import CurrentUser, DbSession
from app.core.exceptions import NotFoundError
from app.models.enums import AlertSeverity, AlertSource, AlertStatus
from app.repositories.alerts import AlertRepository
from app.schemas.alert import AlertCreate, AlertRead, AlertResolveRequest
from app.schemas.common import Page
from app.schemas.incident import IncidentRead
from app.services.alert_engine import AlertEngine
from app.services.incident_service import IncidentService

router = APIRouter(prefix="/alerts", tags=["alerts"])


@router.get("", response_model=Page[AlertRead], summary="List alerts")
def list_alerts(
    db: DbSession,
    user: CurrentUser,
    status_filter: AlertStatus | None = Query(default=None, alias="status"),
    severity: AlertSeverity | None = None,
    service_id: uuid.UUID | None = None,
    source: AlertSource | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Page[AlertRead]:
    items, total = AlertRepository(db).list(
        status=status_filter,
        severity=severity,
        service_id=service_id,
        source=source,
        limit=limit,
        offset=offset,
    )
    return Page(
        items=[AlertRead.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "",
    response_model=AlertRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a manual alert",
)
def create_alert(payload: AlertCreate, db: DbSession, user: CurrentUser) -> AlertRead:
    alert = AlertEngine(db).create_manual_alert(payload, user)
    return AlertRead.model_validate(alert)


@router.get("/{alert_id}", response_model=AlertRead, summary="Get an alert")
def get_alert(alert_id: uuid.UUID, db: DbSession, user: CurrentUser) -> AlertRead:
    alert = AlertRepository(db).get(alert_id)
    if alert is None:
        raise NotFoundError("Alert not found")
    return AlertRead.model_validate(alert)


@router.post("/{alert_id}/acknowledge", response_model=AlertRead, summary="Acknowledge an open alert")
def acknowledge_alert(alert_id: uuid.UUID, db: DbSession, user: CurrentUser) -> AlertRead:
    alert = AlertEngine(db).acknowledge(alert_id, user)
    return AlertRead.model_validate(alert)


@router.post("/{alert_id}/resolve", response_model=AlertRead, summary="Resolve an alert")
def resolve_alert(
    alert_id: uuid.UUID, payload: AlertResolveRequest, db: DbSession, user: CurrentUser
) -> AlertRead:
    alert = AlertEngine(db).resolve(alert_id, payload.note, user)
    return AlertRead.model_validate(alert)


@router.post(
    "/{alert_id}/incident",
    response_model=IncidentRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create an incident from an alert",
)
def create_incident_from_alert(alert_id: uuid.UUID, db: DbSession, user: CurrentUser) -> IncidentRead:
    alert = AlertRepository(db).get(alert_id)
    if alert is None:
        raise NotFoundError("Alert not found")
    incident = IncidentService(db).create_from_alert(alert, actor=user)
    return IncidentRead.model_validate(incident)
