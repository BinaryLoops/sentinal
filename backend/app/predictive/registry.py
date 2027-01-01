"""Model registry, lifecycle (candidate -> active -> retired), validation gate and rollback.

Promotion is never automatic: the platform records evaluations and drift, but only a
human with ``predictive:model_manage`` can promote or roll back a version. Every
lifecycle change is written to the feature event log and the tamper-evident security
audit chain.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.models.predictive import (
    PredictiveEvaluation,
    PredictiveModel,
    PredictiveModelEvent,
    PredictiveModelVersion,
)
from app.models.user import User
from app.predictive.evaluation import ALGORITHM, DEFAULT_GATE, MODEL_NAME, MODEL_VERSION, evaluate_gate
from app.services.security_audit import SecurityAuditService

DEFAULT_PARAMETERS = {
    "trend_window_hours": 72,
    "risk_horizons_hours": "model_spec",
    "z_score_threshold": 3.5,
    "persistence_points": 2,
    "anomaly_scale": "residual_mad",
    "drift_psi_watch": 0.10,
    "drift_psi_drift": 0.25,
}


def _now() -> datetime:
    return datetime.now(UTC)


def _find_model(db: Session) -> PredictiveModel | None:
    return db.scalar(select(PredictiveModel).where(PredictiveModel.name == MODEL_NAME))


def _has_version(db: Session, model_id: uuid.UUID) -> bool:
    return (
        db.scalar(select(PredictiveModelVersion.id).where(PredictiveModelVersion.model_id == model_id).limit(1))
        is not None
    )


def ensure_model(db: Session) -> PredictiveModel:
    model = _find_model(db)
    if model is None:
        try:
            with db.begin_nested():
                model = PredictiveModel(
                    name=MODEL_NAME,
                    kind="risk_forecast_anomaly",
                    description="Advisory failure/capacity risk forecasting and multivariate anomaly assessment.",
                    algorithm=ALGORITHM,
                )
                db.add(model)
                db.flush()
        except IntegrityError:
            model = _find_model(db)
            if model is None:
                raise
    if not _has_version(db, model.id):
        try:
            with db.begin_nested():
                active = PredictiveModelVersion(
                    model_id=model.id,
                    version=MODEL_VERSION,
                    status="active",
                    parameters=dict(DEFAULT_PARAMETERS),
                    metrics={},
                    dataset={"name": "synthetic-controlled-v1", "note": "Baseline deterministic statistical model."},
                    notes="Initial deterministic statistical model.",
                    promoted_at=_now(),
                )
                db.add(active)
                db.flush()
        except IntegrityError:
            if not _has_version(db, model.id):
                raise
        db.expire(model, ["versions"])
    return model


def _log_event(
    db: Session,
    model: PredictiveModel,
    version: str,
    event_type: str,
    actor: User | None,
    details: dict | None = None,
) -> PredictiveModelEvent:
    event = PredictiveModelEvent(
        model_id=model.id,
        model_version=version,
        event_type=event_type,
        actor_id=actor.id if actor is not None else None,
        actor_email=actor.email if actor is not None else "",
        details=details or {},
    )
    db.add(event)
    return event


def _audit(db: Session, event_type: str, actor: User | None, model: PredictiveModel, version: str, details: dict) -> None:
    SecurityAuditService(db).record(
        event_type=event_type,
        severity="warning",
        actor=actor,
        resource_type="predictive_model",
        resource_id=str(model.id),
        details={"model": model.name, "version": version, **details},
    )


def list_models(db: Session) -> list[PredictiveModel]:
    ensure_model(db)
    db.commit()
    return list(
        db.scalars(
            select(PredictiveModel).options(selectinload(PredictiveModel.versions)).order_by(PredictiveModel.name)
        ).unique()
    )


def get_model(db: Session, name: str) -> PredictiveModel:
    ensure_model(db)
    model = db.scalar(
        select(PredictiveModel).options(selectinload(PredictiveModel.versions)).where(PredictiveModel.name == name)
    )
    if model is None:
        raise NotFoundError(f"Model '{name}' not found.")
    return model


def active_version(model: PredictiveModel) -> PredictiveModelVersion | None:
    for version in model.versions:
        if version.status == "active":
            return version
    return None


def register_candidate(
    db: Session,
    *,
    name: str = MODEL_NAME,
    version: str,
    parameters: dict | None = None,
    notes: str = "",
    actor: User | None = None,
) -> PredictiveModelVersion:
    model = get_model(db, name)
    if not version.strip():
        raise BadRequestError("Version label is required.")
    existing = db.scalar(
        select(PredictiveModelVersion.id).where(
            PredictiveModelVersion.model_id == model.id, PredictiveModelVersion.version == version.strip()[:40]
        )
    )
    if existing is not None:
        raise ConflictError(f"Version '{version}' already exists for model '{name}'.")
    merged = dict(DEFAULT_PARAMETERS)
    if parameters:
        merged.update(parameters)
    candidate = PredictiveModelVersion(
        model_id=model.id,
        version=version.strip()[:40],
        status="candidate",
        parameters=merged,
        metrics={},
        dataset={},
        notes=notes[:1000],
        created_by=actor.id if actor is not None else None,
    )
    db.add(candidate)
    db.flush()
    _log_event(db, model, candidate.version, "registered", actor, {"parameters": merged})
    db.commit()
    db.refresh(candidate)
    return candidate


def record_evaluation(
    db: Session,
    *,
    result: dict,
    name: str = MODEL_NAME,
    version: str | None = None,
    actor: User | None = None,
) -> PredictiveEvaluation:
    """Persist an evaluation run; attach its metrics to the matching version (created as candidate if new)."""
    model = get_model(db, name)
    version_label = version or result.get("model_version") or MODEL_VERSION
    passed, gate_results = evaluate_gate(result["metrics"], DEFAULT_GATE)
    version_row = db.scalar(
        select(PredictiveModelVersion).where(
            PredictiveModelVersion.model_id == model.id, PredictiveModelVersion.version == version_label
        )
    )
    if version_row is None:
        version_row = PredictiveModelVersion(
            model_id=model.id,
            version=version_label,
            status="candidate",
            parameters=result.get("parameters") or dict(DEFAULT_PARAMETERS),
            metrics={},
            dataset={},
            notes="Registered from evaluation run.",
            created_by=actor.id if actor is not None else None,
        )
        db.add(version_row)
        db.flush()
        _log_event(db, model, version_label, "registered", actor, {"source": "evaluation"})
    metrics_snapshot = dict(result["metrics"])
    metrics_snapshot["gate_passed"] = passed
    version_row.metrics = metrics_snapshot
    version_row.parameters = result.get("parameters") or version_row.parameters
    version_row.dataset = {
        "name": result.get("dataset_name", ""),
        "seed": result.get("seed"),
        "scope_note": result.get("scope_note", ""),
    }
    evaluation = PredictiveEvaluation(
        model_id=model.id,
        model_name=model.name,
        model_version=version_label,
        dataset_name=result.get("dataset_name", ""),
        seed=int(result.get("seed", 0)),
        parameters=result.get("parameters") or {},
        metrics=result["metrics"],
        baseline_metrics=result.get("baseline_metrics") or {},
        gate_results=gate_results,
        passed_gate=passed,
        sample_count=int(result.get("sample_count", 0)),
        duration_ms=int(result.get("duration_ms", 0)),
        created_by=actor.id if actor is not None else None,
    )
    db.add(evaluation)
    _log_event(
        db,
        model,
        version_label,
        "evaluated",
        actor,
        {"evaluation_id": str(evaluation.id), "passed_gate": passed, "seed": result.get("seed")},
    )
    db.commit()
    db.refresh(evaluation)
    return evaluation


def promote_version(db: Session, *, version: str, name: str = MODEL_NAME, actor: User | None = None) -> PredictiveModelVersion:
    model = get_model(db, name)
    versions = list(
        db.scalars(select(PredictiveModelVersion).where(PredictiveModelVersion.model_id == model.id))
    )
    target = next((v for v in versions if v.version == version), None)
    if target is None:
        raise NotFoundError(f"Version '{version}' not found for model '{name}'.")
    if target.status == "active":
        raise ConflictError(f"Version '{version}' is already active.")
    evaluation = db.scalar(
        select(PredictiveEvaluation)
        .where(PredictiveEvaluation.model_name == model.name, PredictiveEvaluation.model_version == version)
        .order_by(PredictiveEvaluation.created_at.desc())
    )
    if evaluation is None:
        raise ConflictError("Version has no evaluation run; run an evaluation before promoting.")
    passed, _ = evaluate_gate(evaluation.metrics, DEFAULT_GATE)
    if not evaluation.passed_gate or not passed:
        raise ConflictError("Version did not pass the evaluation gate and cannot be promoted.")
    current = next((v for v in versions if v.status == "active"), None)
    previous_label = current.version if current is not None else ""
    if current is not None:
        current.status = "retired"
        current.retired_at = _now()
    target.status = "active"
    target.promoted_at = _now()
    target.promoted_by = actor.id if actor is not None else None
    details = {"previous_active": previous_label, "evaluation_id": str(evaluation.id), "seed": evaluation.seed}
    _log_event(db, model, version, "promoted", actor, details)
    _audit(db, "predictive_model_promoted", actor, model, version, details)
    db.commit()
    db.refresh(target)
    db.expire(model, ["versions"])
    return target


def rollback_version(
    db: Session, *, version: str | None = None, name: str = MODEL_NAME, actor: User | None = None
) -> PredictiveModelVersion:
    model = get_model(db, name)
    versions = list(
        db.scalars(select(PredictiveModelVersion).where(PredictiveModelVersion.model_id == model.id))
    )
    current = next((v for v in versions if v.status == "active"), None)
    if current is None:
        raise ConflictError("No active version to roll back from.")
    if version is not None:
        target = next((v for v in versions if v.version == version), None)
        if target is None:
            raise NotFoundError(f"Version '{version}' not found for model '{name}'.")
        if target.status != "retired":
            raise ConflictError("Rollback target must be a retired version.")
    else:
        retired = [v for v in versions if v.status == "retired"]
        if not retired:
            raise ConflictError("No retired version is available for rollback.")
        target = max(retired, key=lambda v: v.retired_at or datetime.min.replace(tzinfo=UTC))
    current.status = "retired"
    current.retired_at = _now()
    target.status = "active"
    target.promoted_at = _now()
    target.promoted_by = actor.id if actor is not None else None
    details = {"rolled_back_from": current.version}
    _log_event(db, model, target.version, "rolled_back", actor, details)
    _audit(db, "predictive_model_rolled_back", actor, model, target.version, details)
    db.commit()
    db.refresh(target)
    db.expire(model, ["versions"])
    return target


def model_events(db: Session, model_id: uuid.UUID, limit: int = 30) -> list[PredictiveModelEvent]:
    return list(
        db.scalars(
            select(PredictiveModelEvent)
            .where(PredictiveModelEvent.model_id == model_id)
            .order_by(PredictiveModelEvent.created_at.desc())
            .limit(limit)
        )
    )
