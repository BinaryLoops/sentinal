"""Service and target behaviour profiles learned from telemetry history."""

from __future__ import annotations

from datetime import datetime
from statistics import mean, median

from app.predictive.statistics import (
    fit_trend,
    quantile,
    stdev,
)


def _iso(at: datetime | None) -> str | None:
    return at.isoformat() if at is not None else None


def build_behavior_profile(points: list[tuple[datetime, float]]) -> dict:
    """Summarise a metric series: distribution, hourly/weekday shape, trend and volatility."""
    ordered = sorted(points, key=lambda item: item[0])
    values = [float(v) for _, v in ordered]
    count = len(values)
    if count == 0:
        return {"sample_count": 0, "confidence": 0.0, "state": "no_data"}
    med = median(values)
    std = stdev(values)
    mad = median([abs(v - med) for v in values])
    fit = fit_trend(ordered)
    hourly_buckets: dict[int, list[float]] = {}
    weekday_buckets: dict[int, list[float]] = {}
    weekend: list[float] = []
    weekday: list[float] = []
    for at, value in ordered:
        hourly_buckets.setdefault(at.hour, []).append(float(value))
        weekday_buckets.setdefault(at.weekday(), []).append(float(value))
        if at.weekday() >= 5:
            weekend.append(float(value))
        else:
            weekday.append(float(value))
    hourly: list[float | None] = [round(median(hourly_buckets[h]), 4) if h in hourly_buckets else None for h in range(24)]
    residuals = []
    for at, value in ordered:
        expected = hourly[at.hour]
        if expected is not None:
            residuals.append(float(value) - float(expected))
    residual_mad = median([abs(r - median(residuals)) for r in residuals]) if residuals else 0.0
    residual_std = stdev(residuals) if len(residuals) >= 2 else 0.0
    weekday_profile: list[float | None] = [
        round(median(weekday_buckets[d]), 4) if d in weekday_buckets else None for d in range(7)
    ]
    present_hourly = [v for v in hourly if v is not None]
    diurnal_amplitude = (max(present_hourly) - min(present_hourly)) if len(present_hourly) >= 6 else 0.0
    p50 = quantile(values, 0.50)
    p95 = quantile(values, 0.95)
    p99 = quantile(values, 0.99)
    p05 = quantile(values, 0.05)
    span_hours = (ordered[-1][0] - ordered[0][0]).total_seconds() / 3600.0 if count > 1 else 0.0
    last_value = values[-1]
    state = "normal"
    if p95 is not None and last_value > max(p95 * 1.15, med + 3 * max(1.4826 * mad, 1e-6)):
        state = "elevated"
    elif p05 is not None and last_value < p05 * 0.5 and med > 0:
        state = "depressed"
    confidence = round(min(0.95, 0.25 + 0.5 * (count / (count + 30)) + 0.2 * min(span_hours / 168.0, 1.0)), 3)
    return {
        "sample_count": count,
        "window_hours": round(span_hours, 2),
        "first_at": _iso(ordered[0][0]),
        "last_at": _iso(ordered[-1][0]),
        "mean": round(mean(values), 4),
        "median": round(med, 4),
        "std": round(std, 4),
        "mad": round(mad, 4),
        "residual_mad": round(residual_mad, 4),
        "residual_std": round(residual_std, 4),
        "min": round(min(values), 4),
        "max": round(max(values), 4),
        "p05": p05,
        "p50": p50,
        "p90": quantile(values, 0.90),
        "p95": p95,
        "p99": p99,
        "volatility": round(std / abs(med), 4) if abs(med) > 1e-9 else 0.0,
        "trend_per_hour": round(fit.slope_per_minute * 60.0, 6) if fit else 0.0,
        "trend_r_squared": round(fit.r_squared, 4) if fit else 0.0,
        "hourly": hourly,
        "weekday": weekday_profile,
        "weekday_median": round(median(weekday), 4) if weekday else None,
        "weekend_median": round(median(weekend), 4) if weekend else None,
        "diurnal_amplitude": round(diurnal_amplitude, 4),
        "last_value": round(last_value, 4),
        "last_at": _iso(ordered[-1][0]),
        "state": state,
        "confidence": confidence,
    }


def expected_value(profile: dict, at: datetime, *, index: str = "hourly") -> float:
    """Expected value at a point in time: the hourly profile value, falling back to the median."""
    buckets = profile.get(index) or []
    value = None
    if index == "hourly" and 0 <= at.hour < len(buckets):
        value = buckets[at.hour]
    elif index == "weekday" and 0 <= at.weekday() < len(buckets):
        value = buckets[at.weekday()]
    if value is None:
        value = profile.get("median", 0.0)
    return float(value)


def deviation(profile: dict, value: float, at: datetime) -> dict:
    """Compare an observed value with the behaviour profile expected at ``at``."""
    expected = expected_value(profile, at)
    residual_mad = profile.get("residual_mad")
    base_mad = float(residual_mad) if residual_mad is not None else float(profile.get("mad") or 0.0)
    scale = max(1.4826 * base_mad, 0.02 * abs(expected), 1e-6)
    z = (value - expected) / scale
    direction = "above" if z > 0 and value > expected else "below" if z < 0 and value < expected else "normal"
    return {
        "expected": round(expected, 4),
        "observed": round(value, 4),
        "z": round(z, 3),
        "scale": round(scale, 6),
        "direction": direction,
        "within_profile": abs(z) < 3.0,
    }


def profile_deviation_zscore(profile: dict, value: float, at: datetime) -> float | None:
    if not profile.get("sample_count"):
        return None
    return deviation(profile, value, at)["z"]
