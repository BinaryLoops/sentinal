"""Multivariate, seasonality-aware anomaly assessment with persistence-based false-positive control."""

from __future__ import annotations

import math
from datetime import datetime

from app.predictive.baseline import deviation
from app.predictive.statistics import detect_change_points

Z_SINGLE_POINT = 3.5
Z_PERSISTENT_LEVEL = 2.5


def _severity(score: float) -> str:
    if score >= 6.0:
        return "critical"
    if score >= 4.5:
        return "high"
    if score >= 3.5:
        return "medium"
    return "low"


def assess_series_anomaly(
    metric: str,
    points: list[tuple[datetime, float]],
    profile: dict,
) -> dict | None:
    """Assess the most recent observation against the learned hourly behaviour profile.

    A single isolated spike is reported as ``suppressed`` (false-positive control); an
    anomaly requires the latest point to exceed the threshold and at least 2 of the
    last 3 points to deviate in the same direction.
    """
    ordered = sorted(((at, float(v)) for at, v in points if v is not None), key=lambda item: item[0])
    if len(ordered) < 6 or not profile or profile.get("sample_count", 0) < 8:
        return None
    latest_at, latest_value = ordered[-1]
    latest = deviation(profile, latest_value, latest_at)
    recent = [deviation(profile, value, at) for at, value in ordered[-3:]]
    direction = "above" if latest["z"] >= 0 else "below"
    persistent = sum(
        1 for item in recent if abs(item["z"]) >= Z_PERSISTENT_LEVEL and (item["z"] >= 0) == (direction == "above")
    )
    exceeds = abs(latest["z"]) >= Z_SINGLE_POINT
    anomalous = exceeds and persistent >= 2
    suppressed = exceeds and not anomalous
    change_points = detect_change_points(ordered[-48:])
    regime_shift = change_points[0] if change_points else None
    return {
        "metric": metric,
        "observed": latest_value,
        "expected": latest["expected"],
        "z": latest["z"],
        "direction": direction,
        "score": round(abs(latest["z"]), 3),
        "threshold_z": Z_SINGLE_POINT,
        "persistent_points": persistent,
        "verdict": "anomalous" if anomalous else "normal",
        "suppressed": suppressed,
        "severity": _severity(abs(latest["z"])) if anomalous else None,
        "evaluated_at": latest_at.isoformat(),
        "regime_shift": {
            "at": regime_shift.at.isoformat(),
            "before_mean": round(regime_shift.before_mean, 4),
            "after_mean": round(regime_shift.after_mean, 4),
            "delta_sigma": regime_shift.delta_sigma,
        }
        if regime_shift
        else None,
        "method": "robust_seasonal_profile",
    }


def assess_target_anomaly(
    series_by_metric: dict[str, list[tuple[datetime, float]]],
    profiles: dict[str, dict],
    evaluated_at: datetime,
) -> dict:
    """Multivariate assessment: combine per-metric deviations into a composite anomaly score."""
    metric_results: dict[str, dict] = {}
    for metric, points in series_by_metric.items():
        profile = profiles.get(metric)
        if not profile:
            continue
        result = assess_series_anomaly(metric, points, profile)
        if result is not None:
            metric_results[metric] = result
    if not metric_results:
        return {
            "verdict": "insufficient_data",
            "score": 0.0,
            "metrics": {},
            "dominant_metric": None,
            "evaluated_at": evaluated_at.isoformat(),
            "method": "robust_seasonal_multivariate",
        }
    z_values = [abs(item["z"]) for item in metric_results.values()]
    composite = math.sqrt(sum(z * z for z in z_values) / len(z_values))
    anomalous_metrics = [m for m, item in metric_results.items() if item["verdict"] == "anomalous"]
    elevated_metrics = [m for m, item in metric_results.items() if abs(item["z"]) >= Z_PERSISTENT_LEVEL]
    multivariate_anomalous = bool(anomalous_metrics) or (
        len(elevated_metrics) >= 2 and composite >= 3.0
    )
    dominant = max(metric_results.items(), key=lambda pair: abs(pair[1]["z"]))[0] if metric_results else None
    return {
        "verdict": "anomalous" if multivariate_anomalous else "normal",
        "score": round(composite, 3),
        "severity": _severity(composite) if multivariate_anomalous else None,
        "dominant_metric": dominant,
        "anomalous_metrics": sorted(anomalous_metrics),
        "metrics": metric_results,
        "evaluated_at": evaluated_at.isoformat(),
        "method": "robust_seasonal_multivariate",
    }
