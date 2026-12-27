"""Pure-Python statistical building blocks for predictive AIOps.

Everything here is deterministic, dependency-free (standard library only) and unit
testable. The higher layers (behaviour profiles, forecasts, risk assessment and the
evaluation harness) are built from these primitives.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import mean, median


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def quantile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = clamp(q) * (len(ordered) - 1)
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return ordered[lower]
    fraction = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def median_abs_deviation(values: list[float], center: float | None = None) -> float:
    if not values:
        return 0.0
    mid = median(values) if center is None else center
    return median([abs(v - mid) for v in values])


def stdev(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    avg = mean(values)
    return math.sqrt(sum((v - avg) ** 2 for v in values) / (len(values) - 1))


def robust_zscore(values: list[float], value: float, *, min_samples: int = 5) -> tuple[float, float, float] | None:
    """Return ``(z, center, scale)`` using median/MAD (scaled to sigma), or ``None``."""
    if len(values) < min_samples:
        return None
    center = median(values)
    mad = median_abs_deviation(values, center)
    scale = 1.4826 * mad
    if scale <= 1e-9:
        scale = stdev(values)
    if scale <= 1e-9:
        scale = max(abs(center) * 0.01, 1e-6)
    return (value - center) / scale, center, scale


def ewma(values: list[float], alpha: float) -> list[float]:
    if not values:
        return []
    out = [values[0]]
    for value in values[1:]:
        out.append(alpha * value + (1 - alpha) * out[-1])
    return out


def normal_cdf(x: float, mu: float = 0.0, sigma: float = 1.0) -> float:
    if sigma <= 0:
        return 1.0 if x >= mu else 0.0
    return 0.5 * (1.0 + math.erf((x - mu) / (sigma * math.sqrt(2.0))))


def probability_at_least(threshold: float, mu: float, sigma: float) -> float:
    """P(X >= threshold) for X ~ Normal(mu, sigma)."""
    return 1.0 - normal_cdf(threshold, mu, sigma)


@dataclass(frozen=True)
class TrendFit:
    slope_per_minute: float
    value_at_last: float
    last_at: datetime
    residual_std: float
    r_squared: float
    sample_count: int
    span_minutes: float


def fit_trend(points: list[tuple[datetime, float]]) -> TrendFit | None:
    """Ordinary least squares trend on (timestamp, value) points; timestamps in minutes."""
    if len(points) < 3:
        return None
    ordered = sorted(points, key=lambda item: item[0])
    t0 = ordered[0][0]
    xs = [(at - t0).total_seconds() / 60.0 for at, _ in ordered]
    ys = [float(value) for _, value in ordered]
    n = len(xs)
    span = xs[-1] - xs[0]
    if span <= 0:
        return None
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if sxx <= 1e-12:
        return None
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    slope = sxy / sxx
    intercept = mean_y - slope * mean_x
    sse = sum((y - (intercept + slope * x)) ** 2 for x, y in zip(xs, ys))
    sst = sum((y - mean_y) ** 2 for y in ys)
    r_squared = 1.0 - sse / sst if sst > 1e-12 else 0.0
    dof = max(n - 2, 1)
    residual_std = math.sqrt(sse / dof)
    value_at_last = intercept + slope * xs[-1]
    return TrendFit(
        slope_per_minute=slope,
        value_at_last=value_at_last,
        last_at=ordered[-1][0],
        residual_std=residual_std,
        r_squared=clamp(r_squared, 0.0, 1.0),
        sample_count=n,
        span_minutes=span,
    )


@dataclass(frozen=True)
class ForecastPoint:
    at: datetime
    value: float
    lower: float
    upper: float


@dataclass(frozen=True)
class Forecast:
    points: list[ForecastPoint]
    method: str
    residual_std: float
    confidence: float
    sample_count: int


def _seasonal_offsets(
    points: list[tuple[datetime, float]],
    fit: TrendFit,
    *,
    bucket_minutes: int = 60,
) -> list[float | None]:
    """Median residual per minute-of-day bucket (24 buckets by default)."""
    ordered = sorted(points, key=lambda item: item[0])
    t0 = ordered[0][0]
    buckets: dict[int, list[float]] = {}
    for at, value in ordered:
        minutes = (at - t0).total_seconds() / 60.0
        expected = fit.value_at_last + fit.slope_per_minute * (minutes - fit.span_minutes)
        index = ((at.hour * 60 + at.minute) // bucket_minutes) % 24
        buckets.setdefault(index, []).append(value - expected)
    offsets: list[float | None] = [None] * 24
    for index, residuals in buckets.items():
        offsets[index] = median(residuals)
    return offsets


def seasonal_strength(offsets: list[float | None]) -> float:
    present = [value for value in offsets if value is not None]
    if len(present) < 6:
        return 0.0
    return max(0.0, max(present) - min(present))


def forecast(
    points: list[tuple[datetime, float]],
    *,
    horizon_minutes: int,
    step_minutes: int = 15,
    z: float = 1.28,
    use_seasonality: bool = True,
) -> Forecast | None:
    """Linear trend forecast with optional hourly seasonal offsets and prediction intervals.

    The interval half-width grows with the forecast distance: ``z * residual_std * sqrt(1 + h/n)``.
    Confidence falls with horizon length and residual noise, and rises with sample size and fit quality.
    """
    fit = fit_trend(points)
    if fit is None:
        return None
    ordered = sorted(points, key=lambda item: item[0])
    span_hours = fit.span_minutes / 60.0
    offsets: list[float | None] = [None] * 24
    method = "linear_trend"
    if use_seasonality and span_hours >= 18.0 and fit.sample_count >= 24:
        candidate = _seasonal_offsets(ordered, fit)
        if seasonal_strength(candidate) > 0 and fit.residual_std >= 0:
            offsets = candidate
            method = "seasonal_trend"
    last_at = ordered[-1][0]
    last_value = ordered[-1][1]
    anchor = last_value + (fit.value_at_last - last_value)
    residual = max(fit.residual_std, abs(fit.value_at_last) * 0.005, 1e-6)
    steps = max(1, int(horizon_minutes // step_minutes))
    result: list[ForecastPoint] = []
    for step in range(1, steps + 1):
        at = last_at + timedelta(minutes=step * step_minutes)
        distance = step * step_minutes
        base = anchor + fit.slope_per_minute * distance
        offset = offsets[((at.hour * 60 + at.minute) // 60) % 24]
        if method == "seasonal_trend" and offset is not None:
            base += offset
        half = z * residual * math.sqrt(1.0 + distance / max(fit.span_minutes, 1.0))
        result.append(ForecastPoint(at=at, value=base, lower=base - half, upper=base + half))
    horizon_penalty = clamp(horizon_minutes / 1440.0) * 0.25
    confidence = clamp(
        0.35
        + 0.45 * (fit.sample_count / (fit.sample_count + 20))
        + 0.20 * fit.r_squared
        - horizon_penalty
        - 0.10 * clamp(residual / max(abs(mean([v for _, v in ordered])), 1.0)),
        0.05,
        0.95,
    )
    return Forecast(
        points=result,
        method=method,
        residual_std=residual,
        confidence=round(confidence, 3),
        sample_count=fit.sample_count,
    )


@dataclass(frozen=True)
class EtaEstimate:
    eta_minutes: float
    predicted_at: datetime
    confidence: float
    slope_per_minute: float
    r_squared: float


def time_to_threshold(
    points: list[tuple[datetime, float]],
    threshold: float,
    *,
    max_hours: float = 168.0,
) -> EtaEstimate | None:
    """Estimate when a rising series reaches ``threshold`` (linear trend)."""
    fit = fit_trend(points)
    if fit is None:
        return None
    ordered = sorted(points, key=lambda item: item[0])
    current = ordered[-1][1]
    if current >= threshold:
        return EtaEstimate(0.0, ordered[-1][0], 0.9, fit.slope_per_minute, fit.r_squared)
    if fit.slope_per_minute <= 0:
        return None
    eta = (threshold - current) / fit.slope_per_minute
    if eta > max_hours * 60.0:
        return None
    confidence = clamp(0.3 + 0.4 * fit.r_squared + 0.25 * (fit.sample_count / (fit.sample_count + 24)), 0.1, 0.9)
    return EtaEstimate(
        eta_minutes=eta,
        predicted_at=ordered[-1][0] + timedelta(minutes=eta),
        confidence=round(confidence, 3),
        slope_per_minute=fit.slope_per_minute,
        r_squared=fit.r_squared,
    )


@dataclass(frozen=True)
class ChangePoint:
    index: int
    at: datetime
    before_mean: float
    after_mean: float
    delta_sigma: float


def detect_change_points(
    points: list[tuple[datetime, float]],
    *,
    min_segment: int = 4,
    min_delta_sigma: float = 1.5,
    max_points: int = 3,
) -> list[ChangePoint]:
    """Binary segmentation on mean shift; returns the strongest change points first."""
    if len(points) < min_segment * 2:
        return []
    ordered = sorted(points, key=lambda item: item[0])
    values = [float(v) for _, v in ordered]
    segments: list[tuple[int, int]] = [(0, len(values))]
    found: list[ChangePoint] = []
    while segments and len(found) < max_points:
        best: ChangePoint | None = None
        best_segment: tuple[int, int] | None = None
        for seg_index, (start, end) in enumerate(segments):
            if end - start < min_segment * 2:
                continue
            for split in range(start + min_segment, end - min_segment + 1):
                left = values[start:split]
                right = values[split:end]
                left_mean = mean(left)
                right_mean = mean(right)
                pooled = stdev(values[start:end])
                sigma = pooled if pooled > 1e-9 else max(abs(left_mean) * 0.01, 1e-6)
                delta = abs(right_mean - left_mean) / sigma
                if delta >= min_delta_sigma and (best is None or delta > best.delta_sigma):
                    best = ChangePoint(
                        index=split,
                        at=ordered[split][0],
                        before_mean=left_mean,
                        after_mean=right_mean,
                        delta_sigma=round(delta, 3),
                    )
                    best_segment = (seg_index, start, split, end)
        if best is None or best_segment is None:
            break
        found.append(best)
        seg_index, start, split, end = best_segment
        segments.pop(seg_index)
        if split - start >= min_segment:
            segments.append((start, split))
        if end - split >= min_segment:
            segments.append((split, end))
    return found


def psi(baseline: list[float], current: list[float], *, bins: int = 10) -> float:
    """Population Stability Index between a baseline and a current distribution."""
    if len(baseline) < 5 or len(current) < 5:
        return 0.0
    ordered = sorted(baseline)
    edges = [quantile(ordered, i / bins) for i in range(0, bins + 1)]
    edges = [e for e in edges if e is not None]
    if len(set(edges)) < 2:
        return 0.0

    def bucket(values: list[float]) -> list[float]:
        counts = [0] * (len(edges) - 1)
        for value in values:
            placed = False
            for i in range(len(edges) - 1):
                upper = edges[i + 1]
                if value <= upper or i == len(edges) - 2:
                    counts[i] += 1
                    placed = True
                    break
            if not placed:
                counts[-1] += 1
        total = max(len(values), 1)
        return [max(count / total, 1e-4) for count in counts]

    base = bucket(baseline)
    curr = bucket(current)
    return round(sum((c - b) * math.log(c / b) for b, c in zip(base, curr)), 4)


def brier_score(probabilities: list[float], outcomes: list[bool]) -> float:
    if not probabilities or len(probabilities) != len(outcomes):
        return 0.0
    return round(mean([(p - (1.0 if o else 0.0)) ** 2 for p, o in zip(probabilities, outcomes)]), 4)


def mae(actual: list[float], predicted: list[float]) -> float:
    pairs = [(a, p) for a, p in zip(actual, predicted) if p is not None]
    if not pairs:
        return 0.0
    return round(mean([abs(a - p) for a, p in pairs]), 4)


def mape(actual: list[float], predicted: list[float]) -> float:
    errors = []
    for a, p in zip(actual, predicted):
        if p is None or abs(a) < 1e-9:
            continue
        errors.append(abs(a - p) / abs(a))
    if not errors:
        return 0.0
    return round(mean(errors) * 100.0, 3)


def interval_coverage(intervals: list[tuple[float, float]], actual: list[float]) -> float:
    if not intervals or len(intervals) != len(actual):
        return 0.0
    hits = sum(1 for (low, high), value in zip(intervals, actual) if low <= value <= high)
    return round(hits / len(actual), 4)
