"""Milestone 16: reliability, resilience and recovery-readiness API (P3)."""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Body, Header, Query, Response, status

from app.api.deps import CurrentUser, DbSession
from app.schemas.common import Page
from app.schemas.reliability import (
    AnalysisCreate,
    AnalysisRead,
    ControlRead,
    ControlUpsert,
    EvidenceItem,
    FindingCreate,
    FindingLinkIncidentRequest,
    FindingNoteRequest,
    FindingRead,
    FindingResolveRequest,
    FindingRiskAcceptRequest,
    ObjectiveRead,
    ObjectiveTrendRead,
    ProfileCreate,
    ProfileRead,
    ProfileUpdate,
    ProfileVersionRead,
    ScoreComputeRequest,
    ScoreSnapshotRead,
)
from app.services import reliability_service as service

router = APIRouter(prefix="/reliability", tags=["reliability"])


def _mark_replayed(response: Response, replayed: bool) -> None:
    if replayed:
        response.headers["Idempotent-Replayed"] = "true"


@router.get("/overview")
def reliability_overview(db: DbSession, current_user: CurrentUser):
    return service.reliability_overview(db, service._org(db))


@router.get("/reports/posture")
def posture_report(db: DbSession, current_user: CurrentUser):
    return service.posture_report(db, service._org(db))


@router.get("/profiles", response_model=Page[ProfileRead])
def list_profiles(
    db: DbSession,
    current_user: CurrentUser,
    criticality: str | None = Query(default=None),
    recovery_pattern: str | None = Query(default=None),
    service_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    return service.list_profiles(
        db,
        service._org(db),
        criticality=criticality,
        recovery_pattern=recovery_pattern,
        service_id=service_id,
        limit=limit,
        offset=offset,
    )


@router.post("/profiles", response_model=ProfileRead, status_code=status.HTTP_201_CREATED)
def create_profile(
    payload: ProfileCreate,
    db: DbSession,
    current_user: CurrentUser,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    data, replayed = service.create_profile(
        db,
        service._org(db),
        current_user.id,
        payload,
        idempotency_key=idempotency_key,
    )
    _mark_replayed(response, replayed)
    return data


@router.get("/profiles/{profile_id}", response_model=ProfileRead)
def get_profile(profile_id: uuid.UUID, db: DbSession, current_user: CurrentUser):
    return service.get_profile(db, service._org(db), profile_id)


@router.put("/profiles/{profile_id}", response_model=ProfileRead)
def update_profile(
    profile_id: uuid.UUID,
    payload: ProfileUpdate,
    db: DbSession,
    current_user: CurrentUser,
):
    return service.update_profile(db, service._org(db), current_user.id, profile_id, payload)


@router.delete("/profiles/{profile_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_profile(profile_id: uuid.UUID, db: DbSession, current_user: CurrentUser):
    service.delete_profile(db, service._org(db), profile_id, current_user.id)
    return None


@router.get("/profiles/{profile_id}/versions", response_model=Page[ProfileVersionRead])
def list_profile_versions(
    profile_id: uuid.UUID,
    db: DbSession,
    current_user: CurrentUser,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    return service.list_profile_versions(
        db, service._org(db), profile_id, limit=limit, offset=offset
    )


@router.get("/services/{service_id}/reliability")
def get_service_reliability(service_id: uuid.UUID, db: DbSession, current_user: CurrentUser):
    return service.get_service_reliability(db, service._org(db), service_id)


@router.post("/analyses", response_model=AnalysisRead, status_code=status.HTTP_201_CREATED)
def run_analysis(
    payload: AnalysisCreate,
    db: DbSession,
    current_user: CurrentUser,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    data, replayed = service.run_analysis(
        db,
        service._org(db),
        current_user.id,
        payload,
        idempotency_key=idempotency_key,
    )
    _mark_replayed(response, replayed)
    return data


@router.get("/analyses", response_model=Page[AnalysisRead])
def list_analyses(
    db: DbSession,
    current_user: CurrentUser,
    analysis_type: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    service_id: uuid.UUID | None = Query(default=None),
    from_dt: datetime | None = Query(default=None, alias="from"),
    to_dt: datetime | None = Query(default=None, alias="to"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    return service.list_analyses(
        db,
        service._org(db),
        analysis_type=analysis_type,
        status=status_filter,
        service_id=service_id,
        from_dt=from_dt,
        to_dt=to_dt,
        limit=limit,
        offset=offset,
    )


@router.get("/analyses/{analysis_id}", response_model=AnalysisRead)
def get_analysis(analysis_id: uuid.UUID, db: DbSession, current_user: CurrentUser):
    return service.get_analysis(db, service._org(db), analysis_id)


@router.get("/dependencies/graph")
def dependency_graph(db: DbSession, current_user: CurrentUser):
    return service.dependency_graph(db, service._org(db))


@router.get("/dependencies/failure-analysis")
def dependency_failure_analysis(db: DbSession, current_user: CurrentUser):
    return service.dependency_failure_analysis(db, service._org(db))


@router.get("/dependencies/cascade")
def dependency_cascade(
    db: DbSession,
    current_user: CurrentUser,
    start_instance: str | None = Query(default=None, min_length=1, max_length=200),
    target: str | None = Query(default=None, min_length=1, max_length=200),
    max_depth: int = Query(default=8, ge=1, le=8),
):
    node = start_instance or target
    if not node:
        return Response(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY)
    return service.dependency_cascade(db, service._org(db), target=node, max_depth=max_depth)


@router.get("/dependencies/blast-radius")
def dependency_blast_radius(
    db: DbSession,
    current_user: CurrentUser,
    start_instance: str | None = Query(default=None, max_length=200),
    node_id: str | None = Query(default=None, max_length=200),
    target: str | None = Query(default=None, max_length=200),
    service_id: uuid.UUID | None = Query(default=None),
):
    node = start_instance or node_id or target
    return service.dependency_blast_radius(
        db, service._org(db), target=node, service_id=service_id
    )


@router.get("/findings", response_model=Page[FindingRead])
def list_findings(
    db: DbSession,
    current_user: CurrentUser,
    status_filter: str | None = Query(default=None, alias="status"),
    severity: str | None = Query(default=None),
    category: str | None = Query(default=None),
    finding_type: str | None = Query(default=None),
    service_id: uuid.UUID | None = Query(default=None),
    target_type: str | None = Query(default=None),
    source_type: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    return service.list_findings(
        db,
        service._org(db),
        status=status_filter,
        severity=severity,
        category=category,
        finding_type=finding_type,
        service_id=service_id,
        target_type=target_type,
        source_type=source_type,
        limit=limit,
        offset=offset,
    )


@router.post("/findings", response_model=FindingRead, status_code=status.HTTP_201_CREATED)
def create_finding(
    payload: FindingCreate,
    db: DbSession,
    current_user: CurrentUser,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    data, replayed, created = service.create_finding(
        db,
        service._org(db),
        current_user.id,
        payload,
        idempotency_key=idempotency_key,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    _mark_replayed(response, replayed)
    return data


@router.get("/findings/{finding_id}", response_model=FindingRead)
def get_finding(finding_id: uuid.UUID, db: DbSession, current_user: CurrentUser):
    return service.get_finding(db, service._org(db), finding_id)


@router.post("/findings/{finding_id}/acknowledge", response_model=FindingRead)
def acknowledge_finding(
    finding_id: uuid.UUID,
    db: DbSession,
    current_user: CurrentUser,
    response: Response,
    payload: FindingNoteRequest | None = Body(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    data, replayed = service.acknowledge_finding(
        db,
        service._org(db),
        current_user.id,
        finding_id,
        payload.note if payload else None,
        body_key=payload.idempotency_key if payload else None,
        header_key=idempotency_key,
    )
    _mark_replayed(response, replayed)
    return data


@router.post("/findings/{finding_id}/resolve", response_model=FindingRead)
def resolve_finding(
    finding_id: uuid.UUID,
    payload: FindingResolveRequest,
    db: DbSession,
    current_user: CurrentUser,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    data, replayed = service.resolve_finding(
        db,
        service._org(db),
        current_user.id,
        finding_id,
        payload,
        header_key=idempotency_key,
    )
    _mark_replayed(response, replayed)
    return data


@router.post("/findings/{finding_id}/risk-accept", response_model=FindingRead)
def risk_accept_finding(
    finding_id: uuid.UUID,
    payload: FindingRiskAcceptRequest,
    db: DbSession,
    current_user: CurrentUser,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    data, replayed = service.risk_accept_finding(
        db,
        service._org(db),
        current_user.id,
        finding_id,
        payload,
        header_key=idempotency_key,
    )
    _mark_replayed(response, replayed)
    return data


@router.post("/findings/{finding_id}/reopen", response_model=FindingRead)
def reopen_finding(
    finding_id: uuid.UUID,
    db: DbSession,
    current_user: CurrentUser,
    response: Response,
    payload: FindingNoteRequest | None = Body(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    data, replayed = service.reopen_finding(
        db,
        service._org(db),
        current_user.id,
        finding_id,
        payload.note if payload else None,
        body_key=payload.idempotency_key if payload else None,
        header_key=idempotency_key,
    )
    _mark_replayed(response, replayed)
    return data


@router.post("/findings/{finding_id}/link-incident", response_model=FindingRead)
def link_finding_incident(
    finding_id: uuid.UUID,
    payload: FindingLinkIncidentRequest,
    db: DbSession,
    current_user: CurrentUser,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    data, replayed = service.link_finding_incident(
        db,
        service._org(db),
        current_user,
        finding_id,
        payload,
        header_key=idempotency_key,
    )
    _mark_replayed(response, replayed)
    return data


@router.post("/scores/compute", response_model=list[ScoreSnapshotRead])
def compute_scores(
    payload: ScoreComputeRequest,
    db: DbSession,
    current_user: CurrentUser,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    data, replayed = service.compute_scores(
        db, service._org(db), current_user.id, payload, header_key=idempotency_key
    )
    _mark_replayed(response, replayed)
    return data


@router.get("/scores", response_model=Page[ScoreSnapshotRead])
def list_scores(
    db: DbSession,
    current_user: CurrentUser,
    service_id: uuid.UUID | None = Query(default=None),
    grade: str | None = Query(default=None),
    confidence: str | None = Query(default=None),
    min_score: int | None = Query(default=None, ge=0, le=100),
    max_score: int | None = Query(default=None, ge=0, le=100),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    return service.list_scores(
        db,
        service._org(db),
        service_id=service_id,
        grade=grade,
        confidence=confidence,
        min_score=min_score,
        max_score=max_score,
        limit=limit,
        offset=offset,
    )


@router.get("/scores/services/{service_id}/latest", response_model=ScoreSnapshotRead)
def latest_score(service_id: uuid.UUID, db: DbSession, current_user: CurrentUser):
    return service.latest_score(db, service._org(db), service_id)


@router.get("/scores/services/{service_id}/history", response_model=Page[ScoreSnapshotRead])
def score_history(
    service_id: uuid.UUID,
    db: DbSession,
    current_user: CurrentUser,
    from_dt: datetime | None = Query(default=None, alias="from"),
    to_dt: datetime | None = Query(default=None, alias="to"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    return service.score_history(
        db,
        service._org(db),
        service_id,
        from_dt=from_dt,
        to_dt=to_dt,
        limit=limit,
        offset=offset,
    )


@router.get("/services/{service_id}/controls", response_model=Page[ControlRead])
def list_service_controls(
    service_id: uuid.UUID,
    db: DbSession,
    current_user: CurrentUser,
    control_type: str | None = Query(default=None),
    assessment_status: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    return service.list_service_controls(
        db,
        service._org(db),
        service_id=service_id,
        control_type=control_type,
        assessment_status=assessment_status or status_filter,
        limit=limit,
        offset=offset,
    )


@router.post("/services/{service_id}/controls", response_model=ControlRead, status_code=status.HTTP_201_CREATED)
def upsert_service_control(
    service_id: uuid.UUID,
    payload: ControlUpsert,
    db: DbSession,
    current_user: CurrentUser,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    data, replayed, created = service.upsert_service_control(
        db,
        service._org(db),
        current_user.id,
        service_id,
        payload,
        idempotency_key=idempotency_key,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    _mark_replayed(response, replayed)
    return data


@router.get("/objectives", response_model=Page[ObjectiveRead])
def list_objectives(
    db: DbSession,
    current_user: CurrentUser,
    criticality: str | None = Query(default=None),
    compliance: str | None = Query(default=None),
    service_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    return service.list_objectives(
        db,
        service._org(db),
        criticality=criticality,
        compliance=compliance,
        service_id=service_id,
        limit=limit,
        offset=offset,
    )


@router.get("/objectives/services/{service_id}/trend", response_model=ObjectiveTrendRead)
def objective_trend(service_id: uuid.UUID, db: DbSession, current_user: CurrentUser):
    return service.objective_trend(db, service._org(db), service_id)


@router.get("/evidence", response_model=Page[EvidenceItem])
def list_evidence(
    db: DbSession,
    current_user: CurrentUser,
    entity_type: str | None = Query(default=None),
    service_id: uuid.UUID | None = Query(default=None),
    incident_id: uuid.UUID | None = Query(default=None),
    from_dt: datetime | None = Query(default=None, alias="from"),
    to_dt: datetime | None = Query(default=None, alias="to"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    return service.list_evidence(
        db,
        service._org(db),
        entity_type=entity_type,
        service_id=service_id,
        incident_id=incident_id,
        from_dt=from_dt,
        to_dt=to_dt,
        limit=limit,
        offset=offset,
    )
