"""Analysis engine: profiles, anomalies, predictions, drift and overview for predictive AIOps.

Predictions produced here are advisory. Nothing in this module creates incidents, alerts
or remediation plans; incident creation stays with the existing deterministic pipeline.
"""

from __future__ import annotations

import time
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, NotFoundError
from app.models.enums import ServiceStatus
from app.models.monitoring import ServiceCheck, TelemetrySample, TelemetryTarget
from app.models.predictive import (
    BehaviorProfile,
    PredictiveAnomaly,
    PredictiveDriftSnapshot,
    PredictiveEvaluation,
    PredictiveRisk,
)
from app.models.service import Service
from app.models.user import User
from app.predictive.anomaly import assess_target_anomaly
from app.predictive.baseline import build_behavior_profile
from app.predictive.drift import compute_drift
from app.predictive.feedback import feedback_summary
from app.predictive.forecast import (
    RISK_LABELS,
    RISK_SPECS,
    RiskFinding,
    RiskSpec,
    assess_risk,
    capacity_forecast,
    specs_for_metric,
)
from app.predictive.registry import active_version, ensure_model

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}
ALGORITHM_VERSION = "m11-v1"
SERVICE_LATENCY_METRIC = "service_response_time_ms"
SERVICE_ERROR_METRIC = "service_error_rate_percent"
SERVICE_SPECS = (
    RiskSpec(
        risk_type="latency_degradation",
        metric=SERVICE_LATENCY_METRIC,
        label="Latency degradation",
        direction="high",
        baseline_multiplier=2.0,
        horizons_hours=(6, 24),
        description="Service response time forecast above twice its learned upper envelope.",
    ),
    RiskSpec(
        risk_type="error_rate_increase",
        metric=SERVICE_ERROR_METRIC,
        label="Error rate increase",
        direction="high",
        threshold=5.0,
        horizons_hours=(1, 6, 24),
        description="Service error rate trending towards or above 5%.",
    ),
)
CAPACITY_SPECS = tuple(
    spec for spec in RISK_SPECS if spec.metric in ("cpu_usage_percent", "memory_usage_percent", "disk_usage_percent")
)


def _now() -> datetime:
    return datetime.now(UTC)


def _severity_weight(value: str) -> int:
    return SEVERITY_ORDER.get(value, 9)


def _upsert_profile(db: Session, target_id: uuid.UUID, metric: str, points: list[tuple[datetime, float]], profile: dict) -> None:
    row = db.scalar(select(BehaviorProfile).where(BehaviorProfile.target_id == target_id, BehaviorProfile.metric == metric))
    if row is None:
        row = BehaviorProfile(target_id=target_id, metric=metric)
        db.add(row)
    row.sample_count = len(points)
    row.window_start = points[0][0]
    row.window_end = points[-1][0]
    row.algorithm_version = ALGORITHM_VERSION
    row.profile = profile
    row.computed_at = _now()


def _upsert_risk(
    db: Session,
    *,
    finding: RiskFinding,
    model_version: str,
    now: datetime,
    target_id: uuid.UUID | None = None,
    service_id: uuid.UUID | None = None,
) -> tuple[PredictiveRisk, bool]:
    query = select(PredictiveRisk).where(
        PredictiveRisk.risk_type == finding.risk_type,
        PredictiveRisk.metric == finding.metric,
        PredictiveRisk.status == "open",
    )
    query = query.where(
        PredictiveRisk.target_id == target_id if target_id is not None else PredictiveRisk.service_id == service_id
    )
    row = db.scalar(query.order_by(PredictiveRisk.last_seen_at.desc()).limit(1))
    created = row is None
    if row is None:
        row = PredictiveRisk(
            target_id=target_id,
            service_id=service_id,
            risk_type=finding.risk_type,
            metric=finding.metric,
            first_seen_at=now,
        )
        db.add(row)
    row.label = finding.label
    row.severity = finding.severity
    row.probability = finding.probability
    row.confidence = finding.confidence
    row.horizon_hours = finding.horizon_hours
    row.predicted_value = finding.predicted_value
    row.threshold = finding.threshold
    row.lower_bound = finding.lower_bound
    row.upper_bound = finding.upper_bound
    row.predicted_at = finding.predicted_at
    row.method = finding.method
    row.model_version = model_version
    row.statement = finding.statement
    row.evidence = finding.evidence
    row.last_seen_at = now
    return row, created


def _drift_for_series(
    db: Session, *, points: list[tuple[datetime, float]], target_id: uuid.UUID, metric: str, recent_hours: int = 72
) -> PredictiveDriftSnapshot | None:
    if len(points) < 48:
        return None
    last_at = points[-1][0]
    cutoff = last_at.timestamp() - recent_hours * 3600
    recent = [p for p in points if p[0].timestamp() >= cutoff]
    baseline = points[: max(1, len(points) - len(recent))]
    if len(recent) < 6 or len(baseline) < 12:
        return None
    result = compute_drift(baseline, recent)
    snapshot = PredictiveDriftSnapshot(
        target_id=target_id,
        metric=metric,
        psi=result["psi"],
        mean_shift_sigma=result["mean_shift_sigma"],
        status=result["status"],
        baseline_samples=result["baseline_samples"],
        current_samples=result["current_samples"],
        details={"recent_hours": recent_hours, "evaluated_through": last_at.isoformat()},
    )
    db.add(snapshot)
    return snapshot


def _resolve_stale(db: Session, existing: list[PredictiveRisk], emitted: set[tuple[str, str]], now: datetime) -> int:
    resolved = 0
    for risk in existing:
        if risk.status == "open" and (risk.risk_type, risk.metric) not in emitted:
            risk.status = "resolved"
            risk.resolved_at = now
            risk.resolution_note = "Condition no longer predicted by the latest analysis."
            resolved += 1
    return resolved


def _service_error_rate(checks: list[ServiceCheck]) -> list[tuple[datetime, float]]:
    buckets: dict[datetime, list[ServiceCheck]] = defaultdict(list)
    for check in checks:
        at = check.checked_at.replace(minute=0, second=0, microsecond=0)
        buckets[at].append(check)
    series = []
    for at in sorted(buckets):
        items = buckets[at]
        errors = sum(1 for item in items if item.status != ServiceStatus.healthy)
        series.append((at, round(errors / len(items) * 100.0, 3)))
    return series


def run_analysis(db: Session, *, lookback_days: int = 14, actor: User | None = None) -> dict:
    """Compute profiles, anomalies, risks and drift from stored telemetry. Never opens incidents."""
    started = time.perf_counter()
    now = _now()
    since = now - timedelta(days=lookback_days)
    model = ensure_model(db)
    version = active_version(model)
    model_version = f"{model.name}:{version.version if version else 'unversioned'}"
    summary = {
        "targets_analyzed": 0,
        "services_analyzed": 0,
        "profiles_updated": 0,
        "risks_new": 0,
        "risks_updated": 0,
        "risks_resolved": 0,
        "risks_open": 0,
        "anomalies_detected": 0,
        "suppressed_spikes": 0,
        "drift_snapshots": 0,
        "model_version": model_version,
        "incidents_created": 0,
        "advisory": True,
        "started_at": now.isoformat(),
    }
    open_before = db.scalar(select(func.count()).select_from(PredictiveRisk).where(PredictiveRisk.status == "open")) or 0

    targets = list(db.scalars(select(TelemetryTarget).where(TelemetryTarget.enabled.is_(True))))
    for target in targets:
        rows = db.execute(
            select(TelemetrySample.metric, TelemetrySample.collected_at, TelemetrySample.value)
            .where(TelemetrySample.target_id == target.id, TelemetrySample.collected_at >= since)
            .order_by(TelemetrySample.collected_at.asc())
            .limit(60000)
        ).all()
        if not rows:
            continue
        series: dict[str, list[tuple[datetime, float]]] = defaultdict(list)
        for metric, at, value in rows:
            series[metric].append((at, value))
        risk_metrics = {spec.metric for spec in RISK_SPECS}
        profiles: dict[str, dict] = {}
        for metric, points in sorted(series.items(), key=lambda item: (-len(item[1]), item[0])):
            if len(points) < 8:
                continue
            if len(profiles) >= 16 and metric not in risk_metrics:
                continue
            profile = build_behavior_profile(points)
            profiles[metric] = profile
            _upsert_profile(db, target.id, metric, points, profile)
            summary["profiles_updated"] += 1
        if not profiles:
            continue
        summary["targets_analyzed"] += 1

        anomaly = assess_target_anomaly({m: series[m] for m in profiles}, profiles, now)
        suppressed = any(item.get("suppressed") for item in anomaly.get("metrics", {}).values())
        if anomaly["verdict"] == "anomalous" or suppressed:
            db.add(
                PredictiveAnomaly(
                    target_id=target.id,
                    verdict=anomaly["verdict"],
                    score=float(anomaly.get("score") or 0.0),
                    severity=anomaly.get("severity"),
                    dominant_metric=anomaly.get("dominant_metric"),
                    suppressed=anomaly["verdict"] != "anomalous",
                    method=anomaly.get("method", "robust_seasonal_multivariate"),
                    context=anomaly,
                    evaluated_at=now,
                )
            )
        if anomaly["verdict"] == "anomalous":
            summary["anomalies_detected"] += 1
        if suppressed:
            summary["suppressed_spikes"] += 1

        emitted: set[tuple[str, str]] = set()
        for metric, points in series.items():
            for spec in specs_for_metric(metric):
                finding = assess_risk(spec, points[-2000:], profile=profiles.get(metric), now=now)
                if finding is None:
                    continue
                _, created = _upsert_risk(db, finding=finding, model_version=model_version, now=now, target_id=target.id)
                emitted.add((spec.risk_type, metric))
                summary["risks_new" if created else "risks_updated"] += 1
        existing = list(
            db.scalars(select(PredictiveRisk).where(PredictiveRisk.target_id == target.id, PredictiveRisk.status == "open"))
        )
        summary["risks_resolved"] += _resolve_stale(db, existing, emitted, now)

        for metric, points in series.items():
            if metric not in profiles:
                continue
            if _drift_for_series(db, points=points, target_id=target.id, metric=metric) is not None:
                summary["drift_snapshots"] += 1

    services = list(db.scalars(select(Service)))
    for service in services:
        checks = list(
            db.scalars(
                select(ServiceCheck)
                .where(ServiceCheck.service_id == service.id, ServiceCheck.checked_at >= since)
                .order_by(ServiceCheck.checked_at.asc())
                .limit(10000)
            )
        )
        if len(checks) < 8:
            continue
        latency = [(check.checked_at, float(check.response_time_ms)) for check in checks if check.response_time_ms is not None]
        error_rate = _service_error_rate(checks)
        service_series = {SERVICE_LATENCY_METRIC: latency, SERVICE_ERROR_METRIC: error_rate}
        emitted_service: set[tuple[str, str]] = set()
        analyzed = False
        for spec in SERVICE_SPECS:
            points = service_series.get(spec.metric) or []
            if len(points) < spec.min_samples:
                continue
            profile = build_behavior_profile(points)
            analyzed = True
            finding = assess_risk(spec, points[-2000:], profile=profile, now=now)
            if finding is None:
                continue
            _, created = _upsert_risk(db, finding=finding, model_version=model_version, now=now, service_id=service.id)
            emitted_service.add((spec.risk_type, spec.metric))
            summary["risks_new" if created else "risks_updated"] += 1
        if analyzed:
            summary["services_analyzed"] += 1
        existing = list(
            db.scalars(select(PredictiveRisk).where(PredictiveRisk.service_id == service.id, PredictiveRisk.status == "open"))
        )
        summary["risks_resolved"] += _resolve_stale(db, existing, emitted_service, now)

    db.commit()
    open_after = db.scalar(select(func.count()).select_from(PredictiveRisk).where(PredictiveRisk.status == "open")) or 0
    summary["risks_open"] = int(open_after)
    summary["risks_open_before"] = int(open_before)
    summary["duration_ms"] = int((time.perf_counter() - started) * 1000)
    summary["finished_at"] = _now().isoformat()
    return summary


def list_profiles(db: Session, *, target_id: uuid.UUID | None = None) -> list[BehaviorProfile]:
    query = select(BehaviorProfile).order_by(BehaviorProfile.computed_at.desc(), BehaviorProfile.metric)
    if target_id is not None:
        query = query.where(BehaviorProfile.target_id == target_id)
    return list(db.scalars(query))


def list_risks(
    db: Session,
    *,
    status: str | None = "open",
    severity: str | None = None,
    risk_type: str | None = None,
    target_id: uuid.UUID | None = None,
    limit: int = 100,
) -> list[PredictiveRisk]:
    query = select(PredictiveRisk)
    if status:
        query = query.where(PredictiveRisk.status == status)
    if severity:
        query = query.where(PredictiveRisk.severity == severity)
    if risk_type:
        query = query.where(PredictiveRisk.risk_type == risk_type)
    if target_id is not None:
        query = query.where(PredictiveRisk.target_id == target_id)
    rows = list(db.scalars(query.order_by(PredictiveRisk.last_seen_at.desc()).limit(limit * 3)))
    rows.sort(key=lambda r: (_severity_weight(r.severity), -r.probability, -r.last_seen_at.timestamp()))
    return rows[:limit]


def list_anomalies(
    db: Session, *, target_id: uuid.UUID | None = None, verdict: str | None = None, limit: int = 50
) -> list[PredictiveAnomaly]:
    query = select(PredictiveAnomaly)
    if target_id is not None:
        query = query.where(PredictiveAnomaly.target_id == target_id)
    if verdict:
        query = query.where(PredictiveAnomaly.verdict == verdict)
    return list(db.scalars(query.order_by(PredictiveAnomaly.evaluated_at.desc()).limit(limit)))


def list_drift(db: Session, *, limit: int = 100, status: str | None = None) -> list[PredictiveDriftSnapshot]:
    query = select(PredictiveDriftSnapshot).where(PredictiveDriftSnapshot.scope == "target_metric")
    if status:
        query = query.where(PredictiveDriftSnapshot.status == status)
    return list(db.scalars(query.order_by(PredictiveDriftSnapshot.created_at.desc()).limit(limit)))


def list_evaluations(db: Session, *, limit: int = 20) -> list[PredictiveEvaluation]:
    return list(db.scalars(select(PredictiveEvaluation).order_by(PredictiveEvaluation.created_at.desc()).limit(limit)))


def latest_drift_by_target_metric(db: Session) -> list[PredictiveDriftSnapshot]:
    rows = list(
        db.scalars(
            select(PredictiveDriftSnapshot)
            .where(PredictiveDriftSnapshot.scope == "target_metric")
            .order_by(PredictiveDriftSnapshot.created_at.desc())
            .limit(2000)
        )
    )
    seen: set[tuple[str, str]] = set()
    latest: list[PredictiveDriftSnapshot] = []
    for row in rows:
        key = (str(row.target_id), row.metric)
        if key in seen:
            continue
        seen.add(key)
        latest.append(row)
    return latest


def drift_summary(db: Session) -> dict:
    latest = latest_drift_by_target_metric(db)
    counts = {"stable": 0, "watch": 0, "drift": 0}
    for row in latest:
        counts[row.status] = counts.get(row.status, 0) + 1
    if not latest:
        overall = "no_data"
    elif counts.get("drift", 0) > 0:
        overall = "drift"
    elif counts.get("watch", 0) > 0:
        overall = "watch"
    else:
        overall = "stable"
    return {
        "status": overall,
        "counts": counts,
        "tracked_series": len(latest),
        "max_psi": max((row.psi for row in latest), default=0.0),
        "latest": [
            {
                "target_id": str(row.target_id),
                "metric": row.metric,
                "psi": row.psi,
                "mean_shift_sigma": row.mean_shift_sigma,
                "status": row.status,
                "created_at": row.created_at.isoformat(),
            }
            for row in sorted(latest, key=lambda r: -r.psi)[:15]
        ],
    }


def target_forecast(db: Session, target_id: uuid.UUID, metric: str, *, horizon_hours: int = 168) -> dict:
    target = db.get(TelemetryTarget, target_id)
    if target is None:
        raise NotFoundError("Telemetry target not found.")
    rows = list(
        db.execute(
            select(TelemetrySample.collected_at, TelemetrySample.value)
            .where(TelemetrySample.target_id == target_id, TelemetrySample.metric == metric)
            .order_by(TelemetrySample.collected_at.asc())
            .limit(10000)
        ).all()
    )
    if len(rows) < 3:
        raise BadRequestError(f"Not enough telemetry history for metric '{metric}'.")
    points = [(at, float(value)) for at, value in rows]
    profile = build_behavior_profile(points)
    specs = specs_for_metric(metric)
    spec = specs[0] if specs else RiskSpec(
        risk_type="general_trend",
        metric=metric,
        label=metric,
        direction="high",
        baseline_multiplier=1.5,
        horizons_hours=(24, 72),
        min_samples=8,
    )
    result = capacity_forecast(spec, points, profile=profile, horizon_hours=max(6, min(horizon_hours, 336)))
    findings = [assess_risk(s, points[-2000:], profile=profile) for s in (specs or [spec])]
    return {
        "target_id": str(target.id),
        "target_name": target.name,
        "metric": metric,
        "profile": profile,
        "forecast": result,
        "points": result["points"],
        "risks": [
            {
                "risk_type": f.risk_type,
                "label": f.label,
                "severity": f.severity,
                "probability": f.probability,
                "confidence": f.confidence,
                "horizon_hours": f.horizon_hours,
                "statement": f.statement,
            }
            for f in findings
            if f is not None
        ],
        "advisory": True,
    }


def capacity_overview(db: Session) -> list[dict]:
    targets = list(db.scalars(select(TelemetryTarget).where(TelemetryTarget.enabled.is_(True)).order_by(TelemetryTarget.name)))
    results: list[dict] = []
    for target in targets:
        for spec in CAPACITY_SPECS:
            rows = list(
                db.execute(
                    select(TelemetrySample.collected_at, TelemetrySample.value)
                    .where(TelemetrySample.target_id == target.id, TelemetrySample.metric == spec.metric)
                    .order_by(TelemetrySample.collected_at.desc())
                    .limit(800)
                ).all()
            )
            if len(rows) < max(spec.min_samples, 8):
                continue
            points = sorted((at, float(value)) for at, value in rows)
            profile = build_behavior_profile(points)
            forecast_data = capacity_forecast(spec, points, profile=profile, horizon_hours=168)
            results.append(
                {
                    "target_id": str(target.id),
                    "target_name": target.name,
                    "risk_type": spec.risk_type,
                    "label": spec.label,
                    "metric": spec.metric,
                    "latest_value": forecast_data["latest_value"],
                    "threshold": forecast_data["threshold"],
                    "eta_minutes": forecast_data["eta_minutes"],
                    "predicted_at": forecast_data["predicted_at"],
                    "confidence": forecast_data["confidence"],
                    "method": forecast_data["method"],
                    "horizon_hours": forecast_data["horizon_hours"],
                    "points": forecast_data["points"][::4],
                    "advisory": True,
                }
            )
    return sorted(results, key=lambda item: (item["eta_minutes"] is None, item["eta_minutes"] or 1e9))


def overview(db: Session) -> dict:
    risks = list_risks(db, status="open", limit=500)
    by_severity = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    by_type: dict[str, int] = {}
    for risk in risks:
        by_severity[risk.severity] = by_severity.get(risk.severity, 0) + 1
        by_type[risk.risk_type] = by_type.get(risk.risk_type, 0) + 1
    model = ensure_model(db)
    active = active_version(model)
    latest_evaluation = db.scalar(select(PredictiveEvaluation).order_by(PredictiveEvaluation.created_at.desc()).limit(1))
    candidates_times = [
        db.scalar(select(func.max(BehaviorProfile.computed_at))),
        db.scalar(select(func.max(PredictiveAnomaly.evaluated_at))),
        db.scalar(select(func.max(PredictiveRisk.last_seen_at))),
    ]
    last_analysis = max([value for value in candidates_times if value is not None], default=None)
    target_count = db.scalar(select(func.count()).select_from(TelemetryTarget).where(TelemetryTarget.enabled.is_(True))) or 0
    profile_series = db.scalar(select(func.count()).select_from(BehaviorProfile)) or 0
    latest_anomalies = list_anomalies(db, limit=8)
    return {
        "generated_at": _now().isoformat(),
        "open_risks": len(risks),
        "by_severity": by_severity,
        "by_type": by_type,
        "top_risks": [
            {
                "id": str(r.id),
                "risk_type": r.risk_type,
                "label": r.label,
                "severity": r.severity,
                "probability": r.probability,
                "confidence": r.confidence,
                "horizon_hours": r.horizon_hours,
                "statement": r.statement,
                "target_id": str(r.target_id) if r.target_id else None,
                "service_id": str(r.service_id) if r.service_id else None,
                "predicted_at": r.predicted_at.isoformat() if r.predicted_at else None,
            }
            for r in risks[:5]
        ],
        "recent_anomalies": [
            {
                "id": str(a.id),
                "target_id": str(a.target_id),
                "verdict": a.verdict,
                "severity": a.severity,
                "score": a.score,
                "dominant_metric": a.dominant_metric,
                "suppressed": a.suppressed,
                "evaluated_at": a.evaluated_at.isoformat(),
            }
            for a in latest_anomalies
        ],
        "model": {
            "name": model.name,
            "active_version": active.version if active else None,
            "algorithm": model.algorithm,
            "metrics": active.metrics if active else {},
        },
        "latest_evaluation": {
            "id": str(latest_evaluation.id),
            "model_version": latest_evaluation.model_version,
            "dataset_name": latest_evaluation.dataset_name,
            "seed": latest_evaluation.seed,
            "passed_gate": latest_evaluation.passed_gate,
            "created_at": latest_evaluation.created_at.isoformat(),
            "metrics": latest_evaluation.metrics,
        }
        if latest_evaluation is not None
        else None,
        "drift": drift_summary(db),
        "coverage": {
            "enabled_targets": int(target_count),
            "profiled_series": int(profile_series),
            "risk_metrics": sorted({spec.metric for spec in RISK_SPECS}),
        },
        "last_analysis_at": last_analysis.isoformat() if last_analysis else None,
        "feedback": feedback_summary(db),
        "safety": {
            "predictions_are_advisory": True,
            "auto_incident_creation": False,
            "auto_model_promotion": False,
            "requires_human_confirmation": True,
        },
        "labels": RISK_LABELS,
    }
