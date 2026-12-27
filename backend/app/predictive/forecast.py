"""Predictive risk models: forecasts, capacity exhaustion ETA and risk classification.

Every finding is advisory (``advisory=True``, ``creates_incident=False``). The
engine never opens incidents, alerts or remediation plans from a prediction.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.predictive.statistics import (
    clamp,
    forecast,
    normal_cdf,
    probability_at_least,
    time_to_threshold,
)

MIN_PROBABILITY = 0.40


@dataclass(frozen=True)
class RiskSpec:
    risk_type: str
    metric: str
    label: str
    direction: str  # "high" or "low"
    threshold: float | None = None
    baseline_multiplier: float | None = None
    horizons_hours: tuple[int, ...] = (24, 72)
    min_samples: int = 8
    description: str = ""


RISK_SPECS: tuple[RiskSpec, ...] = (
    RiskSpec(
        risk_type="cpu_saturation",
        metric="cpu_usage_percent",
        label="CPU saturation",
        direction="high",
        threshold=90.0,
        horizons_hours=(6, 24, 72),
        description="CPU usage approaching saturation.",
    ),
    RiskSpec(
        risk_type="memory_exhaustion",
        metric="memory_usage_percent",
        label="Memory exhaustion",
        direction="high",
        threshold=95.0,
        horizons_hours=(24, 72, 168),
        description="Memory usage trending towards exhaustion.",
    ),
    RiskSpec(
        risk_type="disk_exhaustion",
        metric="disk_usage_percent",
        label="Disk exhaustion",
        direction="high",
        threshold=95.0,
        horizons_hours=(24, 72, 168),
        description="Disk usage trending towards full capacity.",
    ),
    RiskSpec(
        risk_type="network_saturation",
        metric="network_receive_bps",
        label="Network saturation (receive)",
        direction="high",
        baseline_multiplier=1.5,
        horizons_hours=(6, 24),
        description="Network receive throughput forecast above the learned upper envelope.",
    ),
    RiskSpec(
        risk_type="network_saturation",
        metric="network_transmit_bps",
        label="Network saturation (transmit)",
        direction="high",
        baseline_multiplier=1.5,
        horizons_hours=(6, 24),
        description="Network transmit throughput forecast above the learned upper envelope.",
    ),
    RiskSpec(
        risk_type="latency_degradation",
        metric="service_response_time_ms",
        label="Latency degradation",
        direction="high",
        baseline_multiplier=2.0,
        horizons_hours=(6, 24),
        description="Service response time forecast above twice its learned upper envelope.",
    ),
    RiskSpec(
        risk_type="error_rate_increase",
        metric="service_error_rate_percent",
        label="Error rate increase",
        direction="high",
        threshold=5.0,
        horizons_hours=(1, 6, 24),
        description="Service error rate trending towards or above 5%.",
    ),
    RiskSpec(
        risk_type="throughput_collapse",
        metric="requests_per_second",
        label="Throughput collapse",
        direction="low",
        baseline_multiplier=0.5,
        horizons_hours=(1, 6, 24),
        description="Throughput forecast below half of its learned lower envelope.",
    ),
    RiskSpec(
        risk_type="crash_pattern",
        metric="restart_count",
        label="Crash / restart pattern",
        direction="high",
        threshold=3.0,
        horizons_hours=(1, 6, 24),
        description="Restart count forecast to cross the crash threshold.",
    ),
)

RISK_LABELS: dict[str, str] = {spec.risk_type: spec.label for spec in RISK_SPECS}


@dataclass
class RiskFinding:
    risk_type: str
    metric: str
    label: str
    severity: str
    probability: float
    confidence: float
    horizon_hours: int
    predicted_value: float
    threshold: float
    predicted_at: datetime | None
    lower_bound: float | None
    upper_bound: float | None
    method: str
    statement: str
    evidence: dict = field(default_factory=dict)
    advisory: bool = True
    creates_incident: bool = False


def specs_for_metric(metric: str, specs: tuple[RiskSpec, ...] = RISK_SPECS) -> list[RiskSpec]:
    return [spec for spec in specs if spec.metric == metric]


def resolve_threshold(spec: RiskSpec, profile: dict | None) -> float | None:
    if spec.threshold is not None:
        return float(spec.threshold)
    if profile is None or spec.baseline_multiplier is None:
        return None
    if spec.direction == "high":
        base = profile.get("p95")
        if base is None or float(base) <= 0:
            base = profile.get("p99")
        if base is None or float(base) <= 0:
            return None
        return float(base) * spec.baseline_multiplier
    base = profile.get("p05")
    if base is None or float(base) <= 0:
        base = profile.get("min")
    if base is None or float(base) <= 0:
        return None
    return float(base) * spec.baseline_multiplier


def severity_for_probability(probability: float) -> str:
    if probability >= 0.85:
        return "critical"
    if probability >= 0.65:
        return "high"
    if probability >= 0.45:
        return "medium"
    return "low"


def assess_risk(
    spec: RiskSpec,
    points: list[tuple[datetime, float]],
    *,
    profile: dict | None = None,
    now: datetime | None = None,
    min_probability: float = MIN_PROBABILITY,
    trend_window_hours: float = 72.0,
) -> RiskFinding | None:
    """Forecast a metric and classify breach risk for the smallest horizon that crosses the threshold."""
    ordered = sorted(((at, float(v)) for at, v in points if v is not None), key=lambda item: item[0])
    if len(ordered) < spec.min_samples:
        return None
    threshold = resolve_threshold(spec, profile)
    if threshold is None:
        return None
    latest_at, latest_value = ordered[-1]
    cutoff = latest_at - timedelta(hours=trend_window_hours)
    recent = [point for point in ordered if point[0] >= cutoff]
    if len(recent) < spec.min_samples:
        recent = ordered[-spec.min_samples :]
    horizon_probabilities: dict[str, float] = {}
    candidates: list[tuple[int, object, float, datetime | None]] = []
    for horizon in sorted(spec.horizons_hours):
        horizon_minutes = horizon * 60
        step = max(15, min(60, horizon_minutes // 48))
        result = forecast(recent, horizon_minutes=horizon_minutes, step_minutes=step)
        if result is None or not result.points:
            continue
        best_prob = 0.0
        first_breach: datetime | None = None
        for index, point in enumerate(result.points):
            sigma = max((point.upper - point.value) / 1.28, result.residual_std, 1e-6)
            if spec.direction == "high":
                step_prob = probability_at_least(threshold, point.value, sigma)
            else:
                step_prob = normal_cdf(threshold, point.value, sigma)
            if spec.direction == "high" and point.value >= threshold and first_breach is None:
                first_breach = point.at
            if spec.direction == "low" and point.value <= threshold and first_breach is None:
                first_breach = point.at
            distance_weight = 1.0 - 0.08 * (index / max(len(result.points), 1))
            best_prob = max(best_prob, step_prob * distance_weight)
        current_breached = latest_value >= threshold if spec.direction == "high" else latest_value <= threshold
        if current_breached:
            best_prob = max(best_prob, 0.99)
        horizon_probabilities[f"{horizon}h"] = round(best_prob, 3)
        candidates.append((horizon, result, best_prob, first_breach))
    if not candidates:
        return None
    crossing = [item for item in candidates if item[2] >= 0.5]
    chosen = crossing[0] if crossing else max(candidates, key=lambda item: item[2])
    horizon, result, probability, first_breach = chosen
    if probability < min_probability and not (
        latest_value >= threshold if spec.direction == "high" else latest_value <= threshold
    ):
        return None
    last_point = result.points[-1]
    eta = None
    if spec.direction == "high":
        eta = time_to_threshold(recent, threshold, max_hours=max(horizon, 1))
    predicted_at = eta.predicted_at if eta is not None else first_breach
    fit_like = (last_point.upper - last_point.value) / 1.28 if last_point else 0.0
    confidence = round(clamp(result.confidence * (0.75 + 0.25 * probability), 0.05, 0.97), 3)
    severity = severity_for_probability(probability)
    if probability >= 0.5 and confidence < 0.4:
        severity = "medium" if severity == "critical" else severity
    direction_word = "above" if spec.direction == "high" else "below"
    eta_text = ""
    if predicted_at is not None:
        hours = max(0.0, (predicted_at - latest_at).total_seconds() / 3600.0)
        eta_text = f" ETA ~{hours:.1f}h." if hours >= 0.05 else " Threshold already reached."
    statement = (
        f"PREDICTED: {spec.label} on this target — {probability * 100:.0f}% chance of crossing "
        f"{threshold:.1f} within {horizon}h (forecast {last_point.value:.1f} {direction_word} threshold "
        f"by horizon end; latest observed {latest_value:.1f}).{eta_text}"
    )
    return RiskFinding(
        risk_type=spec.risk_type,
        metric=spec.metric,
        label=spec.label,
        severity=severity,
        probability=round(probability, 3),
        confidence=confidence,
        horizon_hours=horizon,
        predicted_value=round(last_point.value, 3),
        threshold=round(threshold, 3),
        predicted_at=predicted_at,
        lower_bound=round(last_point.lower, 3),
        upper_bound=round(last_point.upper, 3),
        method=result.method,
        statement=statement,
        evidence={
            "sample_count": result.sample_count,
            "latest_value": round(latest_value, 3),
            "latest_at": latest_at.isoformat(),
            "threshold": round(threshold, 3),
            "direction": spec.direction,
            "forecast_method": result.method,
            "residual_std": round(result.residual_std, 4),
            "interval_half_width": round(fit_like, 4),
            "first_breach_at": first_breach.isoformat() if first_breach else None,
            "horizon_probabilities": horizon_probabilities,
            "model_version": "m11-deterministic-v1",
        },
    )


def capacity_forecast(
    spec: RiskSpec,
    points: list[tuple[datetime, float]],
    *,
    profile: dict | None = None,
    horizon_hours: int = 168,
    step_minutes: int = 60,
) -> dict:
    """Forecast series + exhaustion ETA for a capacity metric (advisory)."""
    ordered = sorted(((at, float(v)) for at, v in points if v is not None), key=lambda item: item[0])
    threshold = resolve_threshold(spec, profile)
    result = forecast(
        ordered,
        horizon_minutes=horizon_hours * 60,
        step_minutes=step_minutes,
    ) if ordered else None
    eta = time_to_threshold(ordered, threshold, max_hours=float(horizon_hours)) if (threshold is not None and ordered) else None
    return {
        "metric": spec.metric,
        "label": spec.label,
        "threshold": round(threshold, 3) if threshold is not None else None,
        "latest_value": round(ordered[-1][1], 3) if ordered else None,
        "latest_at": ordered[-1][0].isoformat() if ordered else None,
        "horizon_hours": horizon_hours,
        "method": result.method if result else None,
        "confidence": result.confidence if result else 0.0,
        "residual_std": round(result.residual_std, 4) if result else None,
        "points": [
            {
                "at": point.at.isoformat(),
                "value": round(point.value, 3),
                "lower": round(point.lower, 3),
                "upper": round(point.upper, 3),
            }
            for point in (result.points if result else [])
        ],
        "eta_minutes": round(eta.eta_minutes, 1) if eta else None,
        "predicted_at": eta.predicted_at.isoformat() if eta else None,
        "eta_confidence": eta.confidence if eta else None,
        "advisory": True,
        "creates_incident": False,
    }
