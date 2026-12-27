import uuid

from fastapi import APIRouter, Query, status

from app.api.deps import CurrentUser, DbSession
from app.models.enums import AlertSeverity, IncidentStatus
from app.schemas.common import Page
from app.schemas.incident import (
    IncidentCreate,
    IncidentDetail,
    IncidentNoteCreate,
    IncidentRead,
    IncidentStatusUpdate,
    IncidentUpdate,
)
from app.schemas.intelligence import IncidentIntelligenceRead, InvestigationRead
from app.services.incident_service import IncidentService

router = APIRouter(prefix="/incidents", tags=["incidents"])


@router.get("", response_model=Page[IncidentRead], summary="List incidents")
def list_incidents(
    db: DbSession,
    user: CurrentUser,
    status_filter: IncidentStatus | None = Query(default=None, alias="status"),
    severity: AlertSeverity | None = None,
    service_id: uuid.UUID | None = None,
    q: str | None = Query(default=None, max_length=120),
    open_only: bool = False,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Page[IncidentRead]:
    items, total = IncidentService(db).list(
        status=status_filter,
        severity=severity,
        service_id=service_id,
        q=q,
        open_only=open_only,
        limit=limit,
        offset=offset,
    )
    return Page(
        items=[IncidentRead.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "",
    response_model=IncidentRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create an incident manually",
)
def create_incident(payload: IncidentCreate, db: DbSession, user: CurrentUser) -> IncidentRead:
    incident = IncidentService(db).create(payload, actor=user)
    return IncidentRead.model_validate(incident)


@router.get("/{incident_id}", response_model=IncidentDetail, summary="Incident details and history")
def get_incident(incident_id: uuid.UUID, db: DbSession, user: CurrentUser) -> IncidentDetail:
    service = IncidentService(db)
    return service.to_detail(service.get_detail_or_404(incident_id))


@router.patch(
    "/{incident_id}",
    response_model=IncidentDetail,
    summary="Update incident details (summary, severity, assignee, root cause, resolution)",
)
def update_incident(
    incident_id: uuid.UUID, payload: IncidentUpdate, db: DbSession, user: CurrentUser
) -> IncidentDetail:
    return IncidentService(db).update(incident_id, payload, actor=user)


@router.post(
    "/{incident_id}/status",
    response_model=IncidentDetail,
    summary="Change incident status (validated transition, recorded in history)",
)
def change_incident_status(
    incident_id: uuid.UUID, payload: IncidentStatusUpdate, db: DbSession, user: CurrentUser
) -> IncidentDetail:
    return IncidentService(db).change_status(incident_id, payload, actor=user)


@router.post(
    "/{incident_id}/events",
    response_model=IncidentDetail,
    status_code=status.HTTP_201_CREATED,
    summary="Add an investigation note to the incident history",
)
def add_incident_note(
    incident_id: uuid.UUID, payload: IncidentNoteCreate, db: DbSession, user: CurrentUser
) -> IncidentDetail:
    return IncidentService(db).add_note(incident_id, payload.message, actor=user)


@router.post(
    "/{incident_id}/investigate",
    response_model=InvestigationRead,
    summary="Run an investigation (deterministic analysis plus optional AI analysis with validation)",
)
def investigate_incident(
    incident_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> InvestigationRead:
    from app.services.ai_investigator import AIInvestigator
    from app.services.intelligence_service import investigation_read

    investigation = AIInvestigator(db).investigate(incident_id, actor=user, trigger="manual")
    return investigation_read(investigation)


@router.post(
    "/{incident_id}/knowledge",
    summary="Retrieve operational knowledge referenced to this incident",
)
def retrieve_incident_knowledge(
    incident_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    top_k: int = Query(default=6, ge=1, le=25),
    min_score: float | None = Query(default=None, ge=0, le=1),
):
    from app.knowledge.retrieval import KnowledgeRetriever

    incident = IncidentService(db).get_or_404(incident_id)
    outcome = KnowledgeRetriever(db).search_for_incident(
        incident, None, user=user, top_k=top_k, min_score=min_score
    )
    db.commit()
    return {
        "incident_id": str(incident.id),
        "query_id": str(outcome.query_id) if outcome.query_id else None,
        "results": outcome.references,
        "degraded": outcome.degraded,
        "mode": outcome.mode,
        "latency_ms": outcome.latency_ms,
        "empty_reason": outcome.empty_reason,
    }


@router.get(
    "/{incident_id}/investigations",
    response_model=list[InvestigationRead],
    summary="Investigation reports for an incident (newest first)",
)
def incident_investigations(
    incident_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    limit: int = Query(default=20, ge=1, le=100),
) -> list[InvestigationRead]:
    from app.services.intelligence_service import list_investigations

    IncidentService(db).get_or_404(incident_id)
    return list_investigations(db, incident_id, limit=limit)


@router.get(
    "/{incident_id}/intelligence",
    response_model=IncidentIntelligenceRead,
    summary="Correlation summary, evidence, ranked root causes and latest investigation",
)
def incident_intelligence_view(
    incident_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> IncidentIntelligenceRead:
    from app.services.intelligence_service import incident_intelligence

    incident = IncidentService(db).get_detail_or_404(incident_id)
    return incident_intelligence(db, incident)


@router.post(
    "/{incident_id}/correlate",
    response_model=IncidentIntelligenceRead,
    summary="Recompute alert correlation and the incident confidence summary",
)
def correlate_incident(
    incident_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> IncidentIntelligenceRead:
    from app.services.intelligence_service import incident_intelligence

    incident = IncidentService(db).get_detail_or_404(incident_id)
    return incident_intelligence(db, incident)
