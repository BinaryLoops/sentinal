"""Distribution drift detection: compares recent behaviour with the training baseline."""

from __future__ import annotations

from datetime import datetime
from statistics import mean, stdev

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.monitoring import TelemetrySample
from app.models.predictive import PredictiveDriftSnapshot
from app.predictive.evaluation import classify_psi
from app.predictive.statistics import psi


def compute_drift(
    baseline_points: list[tuple[datetime, float]],
    current_points: list[tuple[datetime, float]],
) -> dict:
    baseline = [float(v) for _, v in baseline_points]
    current = [float(v) for _, v in current_points]
    value = psi(baseline, current)
    base_std = stdev(baseline) if len(baseline) >= 2 else 0.0
    shift = abs(mean(current) - mean(baseline)) / base_std if base_std > 1e-9 and current and baseline else 0.0
    status = classify_psi(value)
    if status == "stable" and shift >= 2.0:
        status = "watch"
    return {
        "psi": value,
        "mean_shift_sigma": round(shift, 3),
        "status": status,
        "baseline_samples": len(baseline),
        "current_samples": len(current),
    }


def evaluate_and_store_drift(
    db: Session,
    *,
    target_id,
    metric: str,
    window_hours: int = 336,
    recent_hours: int = 72,
) -> PredictiveDriftSnapshot | None:
    """Compare the most recent window with the earlier part of the lookback for a target metric."""
    rows = list(
        db.execute(
            select(TelemetrySample.collected_at, TelemetrySample.value)
            .where(TelemetrySample.target_id == target_id, TelemetrySample.metric == metric)
            .order_by(TelemetrySample.collected_at.desc())
            .limit(5000)
        ).all()
    )
    if len(rows) < 24:
        return None
    points = sorted((at, float(value)) for at, value in rows)
    last_at = points[-1][0]
    cutoff_current = last_at.timestamp() - recent_hours * 3600
    recent = [p for p in points if p[0].timestamp() >= cutoff_current]
    baseline_window = points[: max(1, len(points) - len(recent))]
    if len(recent) < 6 or len(baseline_window) < 12:
        return None
    result = compute_drift(baseline_window, recent)
    snapshot = PredictiveDriftSnapshot(
        target_id=target_id,
        metric=metric,
        psi=result["psi"],
        mean_shift_sigma=result["mean_shift_sigma"],
        status=result["status"],
        baseline_samples=result["baseline_samples"],
        current_samples=result["current_samples"],
        details={
            "window_hours": window_hours,
            "recent_hours": recent_hours,
            "baseline_from": baseline_window[0][0].isoformat(),
            "current_from": recent[0][0].isoformat(),
            "evaluated_through": last_at.isoformat(),
        },
    )
    db.add(snapshot)
    return snapshot
