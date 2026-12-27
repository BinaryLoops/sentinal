from __future__ import annotations

import uuid
from collections.abc import Sequence

from fastapi import APIRouter, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, DbSession
from app.core.exceptions import NotFoundError
from app.models.monitoring import TelemetryTarget
from app.models.predictive import PredictiveFeedback, PredictiveModel, PredictiveRisk
from app.models.service import Service
from app.predictive import engine, feedback, registry, topology
from app.predictive.evaluation import run_full_evaluation
from app.schemas.predictive import (
    AnalyzeRequest,
    BehaviorProfileRead,
    CandidateCreate,
    DriftSnapshotRead,
    EvaluateRequest,
    EvaluationRead,
    FeedbackCreate,
    FeedbackRead,
    ModelEventRead,
    ModelRead,
    ModelVersionRead,
    PredictiveAnomalyRead,
    PredictiveRiskRead,
    PromoteRequest,
    RollbackRequest,
)

router = APIRouter(prefix="/predictive", tags=["predictive"])


def _name_maps(db: Session, risks: Sequence[PredictiveRisk]) -> tuple[dict[uuid.UUID, str], dict[uuid.UUID, str]]:
    target_ids = {r.target_id for r in risks if r.target_id}
    service_ids = {r.service_id for r in risks if r.service_id}
    targets = (
        dict(db.execute(select(TelemetryTarget.id, TelemetryTarget.name).where(TelemetryTarget.id.in_(target_ids))).all())
        if target_ids
        else {}
    )
    services = (
        dict(db.execute(select(Service.id, Service.name).where(Service.id.in_(service_ids))).all())
        if service_ids
        else {}
    )
    return targets, services


def _serialize_risks(db: Session, risks: Sequence[PredictiveRisk]) -> list[PredictiveRiskRead]:
    targets, services = _name_maps(db, risks)
    result: list[PredictiveRiskRead] = []
    for risk in risks:
        item = PredictiveRiskRead.model_validate(risk)
        item.target_name = targets.get(risk.target_id) if risk.target_id else None
        item.service_name = services.get(risk.service_id) if risk.service_id else None
        result.append(item)
    return result


def _serialize_anomalies(db: Session, anomalies) -> list[PredictiveAnomalyRead]:
    target_ids = {a.target_id for a in anomalies if a.target_id}
    targets = (
        dict(db.execute(select(TelemetryTarget.id, TelemetryTarget.name).where(TelemetryTarget.id.in_(target_ids))).all())
        if target_ids
        else {}
    )
    result: list[PredictiveAnomalyRead] = []
    for anomaly in anomalies:
        item = PredictiveAnomalyRead.model_validate(anomaly)
        item.target_name = targets.get(anomaly.target_id)
        result.append(item)
    return result


def _serialize_model(model: PredictiveModel) -> ModelRead:
    active = registry.active_version(model)
    payload = ModelRead.model_validate(model)
    payload.versions = [ModelVersionRead.model_validate(v) for v in model.versions]
    payload.active_version = active.version if active else None
    return payload


# ---------------------------------------------------------------------- overview & analysis
@router.get("/overview", summary="Predictive intelligence overview (advisory only)")
def predictive_overview(db: DbSession, user: CurrentUser) -> dict:
    data = engine.overview(db)
    db.commit()
    risk_ids = [uuid.UUID(item["id"]) for item in data["top_risks"]]
    risks = list(db.scalars(select(PredictiveRisk).where(PredictiveRisk.id.in_(risk_ids)))) if risk_ids else []
    targets, services = _name_maps(db, risks)
    for item in data["top_risks"]:
        target_id = uuid.UUID(item["target_id"]) if item.get("target_id") else None
        service_id = uuid.UUID(item["service_id"]) if item.get("service_id") else None
        item["target_name"] = targets.get(target_id) if target_id else None
        item["service_name"] = services.get(service_id) if service_id else None
    anomalies = engine.list_anomalies(db, limit=8)
    anomaly_names = (
        dict(
            db.execute(
                select(TelemetryTarget.id, TelemetryTarget.name).where(
                    TelemetryTarget.id.in_({a.target_id for a in anomalies if a.target_id})
                )
            ).all()
        )
        if anomalies
        else {}
    )
    for item in data["recent_anomalies"]:
        item["target_name"] = anomaly_names.get(uuid.UUID(item["target_id"]))
    return data


@router.post("/analyze", summary="Run predictive analysis over recent telemetry (never creates incidents)")
def analyze(db: DbSession, user: CurrentUser, payload: AnalyzeRequest | None = None) -> dict:
    request = payload or AnalyzeRequest()
    return engine.run_analysis(db, lookback_days=request.lookback_days, actor=user)


# ---------------------------------------------------------------------- risks
@router.get("/risks", response_model=list[PredictiveRiskRead], summary="List predictive risks")
def list_risks(
    db: DbSession,
    user: CurrentUser,
    status_filter: str | None = Query(default="open", alias="status"),
    severity: str | None = None,
    risk_type: str | None = None,
    target_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[PredictiveRiskRead]:
    effective = None if status_filter in (None, "", "all") else status_filter
    risks = engine.list_risks(
        db, status=effective, severity=severity, risk_type=risk_type, target_id=target_id, limit=limit
    )
    return _serialize_risks(db, risks)


@router.get("/risks/{risk_id}", response_model=PredictiveRiskRead, summary="Get one predictive risk")
def get_risk(risk_id: uuid.UUID, db: DbSession, user: CurrentUser) -> PredictiveRiskRead:
    risk = db.get(PredictiveRisk, risk_id)
    if risk is None:
        raise NotFoundError("Predictive risk not found.")
    return _serialize_risks(db, [risk])[0]


# ---------------------------------------------------------------------- anomalies & profiles
@router.get("/anomalies", response_model=list[PredictiveAnomalyRead], summary="List anomaly history")
def list_anomalies(
    db: DbSession,
    user: CurrentUser,
    target_id: uuid.UUID | None = None,
    verdict: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[PredictiveAnomalyRead]:
    return _serialize_anomalies(db, engine.list_anomalies(db, target_id=target_id, verdict=verdict, limit=limit))


@router.get("/profiles", response_model=list[BehaviorProfileRead], summary="List service/target behaviour profiles")
def list_profiles(
    db: DbSession,
    user: CurrentUser,
    target_id: uuid.UUID | None = None,
) -> list[BehaviorProfileRead]:
    profiles = engine.list_profiles(db, target_id=target_id)
    target_ids = {p.target_id for p in profiles if p.target_id}
    targets = (
        dict(db.execute(select(TelemetryTarget.id, TelemetryTarget.name).where(TelemetryTarget.id.in_(target_ids))).all())
        if target_ids
        else {}
    )
    result: list[BehaviorProfileRead] = []
    for profile in profiles:
        item = BehaviorProfileRead.model_validate(profile)
        item.target_name = targets.get(profile.target_id)
        result.append(item)
    return result


# ---------------------------------------------------------------------- forecasts
@router.get("/targets/{target_id}/forecast", summary="Forecast one metric for a target with uncertainty interval")
def target_forecast(
    target_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    metric: str = Query(min_length=1),
    horizon_hours: int = Query(default=168, ge=6, le=336),
) -> dict:
    return engine.target_forecast(db, target_id, metric, horizon_hours=horizon_hours)


@router.get("/capacity", summary="Capacity exhaustion forecasts across enabled targets (advisory)")
def capacity(db: DbSession, user: CurrentUser) -> list[dict]:
    return engine.capacity_overview(db)


# ---------------------------------------------------------------------- topology
@router.get("/topology", summary="Dependency-aware risk prioritization and failure domains")
def topology_view(db: DbSession, user: CurrentUser) -> dict:
    data = topology.analyze_topology(db)
    db.commit()
    return data


# ---------------------------------------------------------------------- models & lifecycle
@router.get("/models", response_model=list[ModelRead], summary="Model registry with versions and metrics")
def list_models(db: DbSession, user: CurrentUser) -> list[ModelRead]:
    return [_serialize_model(m) for m in registry.list_models(db)]


@router.get("/models/{name}/events", response_model=list[ModelEventRead], summary="Lifecycle events for a model")
def model_events(name: str, db: DbSession, user: CurrentUser, limit: int = Query(default=30, ge=1, le=200)) -> list[ModelEventRead]:
    model = registry.get_model(db, name)
    db.commit()
    return [ModelEventRead.model_validate(e) for e in registry.model_events(db, model.id, limit=limit)]


@router.post(
    "/models/{name}/versions",
    response_model=ModelVersionRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register a candidate model version (not active until evaluated and promoted)",
)
def register_candidate(name: str, payload: CandidateCreate, db: DbSession, user: CurrentUser) -> ModelVersionRead:
    version = registry.register_candidate(
        db, name=name, version=payload.version, parameters=payload.parameters, notes=payload.notes, actor=user
    )
    return ModelVersionRead.model_validate(version)


@router.post("/models/{name}/evaluate", response_model=EvaluationRead, summary="Run the deterministic evaluation harness")
def evaluate_model(name: str, payload: EvaluateRequest | None, db: DbSession, user: CurrentUser) -> EvaluationRead:
    request = payload or EvaluateRequest()
    result = run_full_evaluation(seed=request.seed)
    record = registry.record_evaluation(db, result=result, name=name, version=request.version, actor=user)
    return EvaluationRead.model_validate(record)


@router.post("/models/{name}/promote", response_model=ModelVersionRead, summary="Promote an evaluated version that passed the gate")
def promote_model(name: str, payload: PromoteRequest, db: DbSession, user: CurrentUser) -> ModelVersionRead:
    version = registry.promote_version(db, name=name, version=payload.version, actor=user)
    return ModelVersionRead.model_validate(version)


@router.post("/models/{name}/rollback", response_model=ModelVersionRead, summary="Roll back to the previous retired version")
def rollback_model(name: str, payload: RollbackRequest | None, db: DbSession, user: CurrentUser) -> ModelVersionRead:
    version = (payload or RollbackRequest()).version
    result = registry.rollback_version(db, name=name, version=version, actor=user)
    return ModelVersionRead.model_validate(result)


@router.get("/evaluations", response_model=list[EvaluationRead], summary="Evaluation history")
def list_evaluations(db: DbSession, user: CurrentUser, limit: int = Query(default=20, ge=1, le=100)) -> list[EvaluationRead]:
    return [EvaluationRead.model_validate(e) for e in engine.list_evaluations(db, limit=limit)]


# ---------------------------------------------------------------------- drift
@router.get("/drift", summary="Model and data drift indicators")
def drift(
    db: DbSession,
    user: CurrentUser,
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    rows = engine.list_drift(db, limit=limit, status=None if status_filter in (None, "", "all") else status_filter)
    target_ids = {r.target_id for r in rows if r.target_id}
    targets = (
        dict(db.execute(select(TelemetryTarget.id, TelemetryTarget.name).where(TelemetryTarget.id.in_(target_ids))).all())
        if target_ids
        else {}
    )
    snapshots = []
    for row in rows:
        item = DriftSnapshotRead.model_validate(row)
        snapshots.append({**item.model_dump(mode="json"), "target_name": targets.get(row.target_id) if row.target_id else None})
    return {
        "summary": engine.drift_summary(db),
        "snapshots": snapshots,
    }


# ---------------------------------------------------------------------- feedback
@router.post("/feedback", response_model=FeedbackRead, status_code=status.HTTP_201_CREATED, summary="Submit human feedback on a prediction")
def submit_feedback(payload: FeedbackCreate, db: DbSession, user: CurrentUser) -> FeedbackRead:
    entry = feedback.submit_feedback(
        db,
        actor=user,
        subject_type=payload.subject_type,
        label=payload.label,
        subject_id=payload.subject_id,
        risk_id=payload.risk_id,
        note=payload.note,
        details=payload.details,
    )
    return FeedbackRead.model_validate(entry)


@router.get("/feedback", summary="Feedback summary and recent entries")
def feedback_overview(db: DbSession, user: CurrentUser, limit: int = Query(default=30, ge=1, le=200)) -> dict:
    rows = list(
        db.scalars(select(PredictiveFeedback).order_by(PredictiveFeedback.created_at.desc()).limit(limit))
    )
    return {
        "summary": feedback.feedback_summary(db),
        "recent": [FeedbackRead.model_validate(r).model_dump(mode="json") for r in rows],
    }
