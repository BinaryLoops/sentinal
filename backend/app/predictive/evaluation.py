"""Reproducible evaluation harness for the predictive models.

The harness generates seeded synthetic scenarios with known ground truth (capacity
ramps, a healthy control, injected anomalies, distribution shifts), runs the real
forecast/risk/anomaly/drift code on them, and reports precision, recall, F1, false
positive rate, detection latency, forecast error, interval coverage, calibration,
drift classification and a naive-baseline comparison.

The numbers describe behaviour on these controlled synthetic datasets only; they
are not evidence of accuracy on production telemetry.
"""

from __future__ import annotations

import json
import math
import random
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.predictive.baseline import build_behavior_profile
from app.predictive.anomaly import assess_series_anomaly
from app.predictive.forecast import RiskSpec, assess_risk
from app.predictive.statistics import (
    brier_score,
    forecast,
    interval_coverage,
    mae,
    mape,
    psi,
)

MODEL_NAME = "predictive-risk-anomaly"
MODEL_VERSION = "m11-deterministic-v1"
ALGORITHM = "seasonal linear trend + robust seasonal profile + probability threshold"

DEFAULT_GATE: dict[str, dict] = {
    "precision": {"min": 0.70},
    "recall": {"min": 0.70},
    "f1": {"min": 0.70},
    "false_positive_rate": {"max": 0.20},
    "interval_coverage": {"min": 0.50},
    "brier_score": {"max": 0.25},
    "forecast_mape_percent": {"max": 12.0},
    "anomaly_precision": {"min": 0.70},
    "anomaly_recall": {"min": 0.70},
    "anomaly_false_positive_rate": {"max": 0.10},
    "drift_cases_correct": {"min": 3},
}

SPEC_DISK = RiskSpec("disk_exhaustion", "disk_usage_percent", "Disk exhaustion", "high", threshold=95.0, horizons_hours=(24,), min_samples=8)
SPEC_MEMORY = RiskSpec("memory_exhaustion", "memory_usage_percent", "Memory exhaustion", "high", threshold=95.0, horizons_hours=(24,), min_samples=8)
SPEC_CPU = RiskSpec("cpu_saturation", "cpu_usage_percent", "CPU saturation", "high", threshold=90.0, horizons_hours=(24,), min_samples=8)
SPEC_ERROR = RiskSpec("error_rate_increase", "service_error_rate_percent", "Error rate increase", "high", threshold=5.0, horizons_hours=(24,), min_samples=8)

BASE_TIME = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)


def _seasonal(day_index: int, hour: int, amplitude: float = 0.0, weekend_bump: float = 0.0) -> float:
    return amplitude * math.sin(2 * math.pi * (hour - 6) / 24.0) + (weekend_bump if day_index % 7 >= 5 else 0.0)


def generate_scenarios(seed: int = 42) -> list[dict]:
    """Six labelled scenarios: five capacity/error ramps with a healthy control."""
    rng = random.Random(seed)
    scenarios: list[dict] = []

    def series(days: int, base: float, amplitude: float, noise: float, ramp_start_day: float, ramp_per_hour: float, weekend_bump: float = 2.0) -> list[tuple[datetime, float]]:
        points: list[tuple[datetime, float]] = []
        for hour in range(days * 24):
            at = BASE_TIME + timedelta(hours=hour)
            value = base + _seasonal(hour // 24, hour % 24, amplitude, weekend_bump)
            ramp_hours = hour - ramp_start_day * 24
            if ramp_hours > 0:
                value += ramp_per_hour * ramp_hours
            value += rng.gauss(0.0, noise)
            points.append((at, round(value, 3)))
        return points

    scenarios.append({"name": "disk_ramp", "spec": SPEC_DISK, "points": series(14, 58.0, 4.0, 1.0, 6.0, 0.21)})
    scenarios.append({"name": "memory_ramp", "spec": SPEC_MEMORY, "points": series(14, 62.0, 3.0, 1.0, 5.0, 0.14)})
    scenarios.append({"name": "cpu_ramp", "spec": SPEC_CPU, "points": series(14, 42.0, 12.0, 2.5, 7.0, 0.24)})
    scenarios.append({"name": "error_rate_ramp", "spec": SPEC_ERROR, "points": series(14, 1.0, 0.3, 0.25, 5.0, 0.022, 0.0)})
    scenarios.append({"name": "healthy_control", "spec": SPEC_CPU, "points": series(14, 40.0, 10.0, 2.0, 99.0, 0.0)})
    return scenarios


def _ground_truth_breach(points: list[tuple[datetime, float]], threshold: float) -> datetime | None:
    for at, value in points:
        if value >= threshold:
            return at
    return None


def _prf(true_positive: int, false_positive: int, true_negative: int, false_negative: int) -> dict:
    precision = true_positive / (true_positive + false_positive) if (true_positive + false_positive) else 0.0
    recall = true_positive / (true_positive + false_negative) if (true_positive + false_negative) else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    fpr = false_positive / (false_positive + true_negative) if (false_positive + true_negative) else 0.0
    return {
        "true_positive": true_positive,
        "false_positive": false_positive,
        "true_negative": true_negative,
        "false_negative": false_negative,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "false_positive_rate": round(fpr, 4),
    }


def evaluate_forecast_scenarios(
    seed: int = 42,
    *,
    horizon_hours: int = 24,
    warmup_hours: int = 72,
    checkpoint_every_hours: int = 6,
    probability_threshold: float = 0.5,
) -> dict:
    scenarios = generate_scenarios(seed)
    counts = {"tp": 0, "fp": 0, "tn": 0, "fn": 0}
    baseline_counts = {"tp": 0, "fp": 0, "tn": 0, "fn": 0}
    naive_counts = {"tp": 0, "fp": 0, "tn": 0, "fn": 0}
    probabilities: list[float] = []
    outcomes: list[bool] = []
    lead_times: list[float] = []
    baseline_lead_times: list[float] = []
    forecast_actual: list[float] = []
    forecast_predicted: list[float] = []
    intervals: list[tuple[float, float]] = []
    checkpoints = 0

    for scenario in scenarios:
        points = scenario["points"]
        spec: RiskSpec = scenario["spec"]
        if len(points) > 1 and points[1][0] - points[0][0] > timedelta(hours=1):
            step = int((points[1][0] - points[0][0]).total_seconds() // 3600)
        else:
            step = 1
        warmup = warmup_hours // step
        stride = max(1, checkpoint_every_hours // step)
        horizon = timedelta(hours=horizon_hours)
        for index in range(warmup, len(points) - 1, stride):
            prefix = points[: index + 1]
            now, latest = prefix[-1]
            if points[-1][0] - now < horizon:
                continue
            future = [(at, value) for at, value in points[index + 1 :] if at <= now + horizon]
            actual_breach = next((at for at, value in future if value >= spec.threshold), None)
            truth = actual_breach is not None
            profile = build_behavior_profile(prefix[-336:])
            finding = assess_risk(spec, prefix[-720:], profile=profile, now=now)
            probability = finding.probability if finding is not None else 0.0
            predicted = probability >= probability_threshold
            probabilities.append(round(probability, 4))
            outcomes.append(truth)
            checkpoints += 1
            key = ("t" if predicted == truth else "f") + ("p" if predicted else "n")
            counts[key] += 1
            if predicted and truth and actual_breach is not None:
                lead_times.append((actual_breach - now).total_seconds() / 60.0)
            static_predicted = latest >= spec.threshold
            naive_projected = latest + (latest - prefix[-2][1]) * (horizon_hours / max(step, 1))
            naive_predicted = naive_projected >= spec.threshold
            for counter, pred in ((baseline_counts, static_predicted), (naive_counts, naive_predicted)):
                k = ("t" if pred == truth else "f") + ("p" if pred else "n")
                counter[k] += 1
            if static_predicted and truth and actual_breach is not None:
                baseline_lead_times.append((actual_breach - now).total_seconds() / 60.0)
            if index + step < len(points):
                f = forecast(prefix[-720:], horizon_minutes=int((points[index + step][0] - now).total_seconds() // 60), step_minutes=max(step * 60, 15))
                if f is not None and f.points:
                    actual_value = points[index + step][1]
                    forecast_actual.append(actual_value)
                    forecast_predicted.append(f.points[-1].value)
                    intervals.append((f.points[-1].lower, f.points[-1].upper))

    metrics = _prf(counts["tp"], counts["fp"], counts["tn"], counts["fn"])
    metrics.update(
        {
            "checkpoints": checkpoints,
            "scenarios": [s["name"] for s in scenarios],
            "mean_lead_time_minutes": round(sum(lead_times) / len(lead_times), 1) if lead_times else None,
            "forecast_mae": mae(forecast_actual, forecast_predicted),
            "forecast_mape_percent": mape(forecast_actual, forecast_predicted),
            "interval_coverage": interval_coverage(intervals, forecast_actual),
            "brier_score": brier_score(probabilities, outcomes),
            "calibration_bins": _calibration_bins(probabilities, outcomes),
        }
    )
    baseline = _prf(baseline_counts["tp"], baseline_counts["fp"], baseline_counts["tn"], baseline_counts["fn"])
    baseline["name"] = "static_threshold"
    baseline["mean_lead_time_minutes"] = (
        round(sum(baseline_lead_times) / len(baseline_lead_times), 1) if baseline_lead_times else None
    )
    naive = _prf(naive_counts["tp"], naive_counts["fp"], naive_counts["tn"], naive_counts["fn"])
    naive["name"] = "naive_last_delta_extrapolation"
    return {"metrics": metrics, "baselines": [baseline, naive]}


def _calibration_bins(probabilities: list[float], outcomes: list[bool], bins: int = 5) -> list[dict]:
    result = []
    for bucket in range(bins):
        low, high = bucket / bins, (bucket + 1) / bins
        selected = [o for p, o in zip(probabilities, outcomes) if low <= p < high or (bucket == bins - 1 and p >= high)]
        if not selected:
            continue
        predicted = sum(p for p in probabilities if low <= p < high or (bucket == bins - 1 and p >= high)) / len(selected)
        result.append(
            {
                "range": f"{int(low * 100)}-{int(high * 100)}%",
                "samples": len(selected),
                "mean_predicted": round(predicted, 3),
                "observed_frequency": round(sum(1 for o in selected if o) / len(selected), 3),
            }
        )
    return result


def evaluate_anomalies(seed: int = 42) -> dict:
    """Seasonal series with two sustained step anomalies and two isolated spikes (false-positive traps)."""
    rng = random.Random(seed + 1)
    hours = 14 * 24
    points: list[tuple[datetime, float]] = []
    anomaly_hours: set[int] = {168, 169, 170, 171, 172, 173, 174, 175, 250, 251, 252, 253, 254, 255, 256, 257}
    spike_hours: set[int] = {120, 300}
    for hour in range(hours):
        at = BASE_TIME + timedelta(hours=hour)
        value = 50.0 + _seasonal(hour // 24, hour % 24, 10.0) + rng.gauss(0.0, 1.0)
        if hour in anomaly_hours:
            value += 24.0
        if hour in spike_hours:
            value += 45.0
        points.append((at, round(value, 3)))
    counts = {"tp": 0, "fp": 0, "tn": 0, "fn": 0}
    suppressed = 0
    for index in range(72, len(points)):
        prefix = points[: index + 1]
        profile = build_behavior_profile(prefix[:index])  # profile learned before the latest point
        result = assess_series_anomaly("metric", prefix, profile)
        if result is None:
            continue
        predicted = result["verdict"] == "anomalous"
        if result["suppressed"]:
            suppressed += 1
        truth = index in anomaly_hours
        key = ("t" if predicted == truth else "f") + ("p" if predicted else "n")
        counts[key] += 1
    metrics = _prf(counts["tp"], counts["fp"], counts["tn"], counts["fn"])
    metrics.update({"injected_anomaly_points": len(anomaly_hours), "isolated_spikes": len(spike_hours), "suppressed_spikes": suppressed})
    return metrics


def evaluate_drift(seed: int = 42) -> dict:
    rng = random.Random(seed + 2)
    baseline = [rng.gauss(50.0, 5.0) for _ in range(400)]
    cases = {
        "stable": [rng.gauss(50.2, 5.0) for _ in range(400)],
        "watch": [rng.gauss(51.5, 5.0) for _ in range(400)],
        "drift": [rng.gauss(54.0, 5.0) for _ in range(400)],
    }
    results = {}
    correct = 0
    for expected, current in cases.items():
        value = psi(baseline, current)
        observed = classify_psi(value)
        results[expected] = {"psi": value, "classified": observed, "correct": observed == expected}
        if observed == expected:
            correct += 1
    return {"cases": results, "drift_cases_correct": correct}


def classify_psi(value: float) -> str:
    if value < 0.10:
        return "stable"
    if value < 0.25:
        return "watch"
    return "drift"


def evaluate_gate(metrics: dict, gate: dict[str, dict] = DEFAULT_GATE) -> tuple[bool, dict]:
    results: dict[str, dict] = {}
    passed = True
    for name, rule in gate.items():
        value = metrics.get(name)
        ok = value is not None and all(
            (value >= bound if kind == "min" else value <= bound) for kind, bound in rule.items()
        )
        results[name] = {"value": value, "rule": rule, "passed": ok}
        if not ok:
            passed = False
    return passed, results


def run_full_evaluation(seed: int = 42) -> dict:
    started = time.perf_counter()
    forecast_result = evaluate_forecast_scenarios(seed)
    anomaly = evaluate_anomalies(seed)
    drift = evaluate_drift(seed)
    metrics = dict(forecast_result["metrics"])
    metrics.update(
        {
            "anomaly_precision": anomaly["precision"],
            "anomaly_recall": anomaly["recall"],
            "anomaly_f1": anomaly["f1"],
            "anomaly_false_positive_rate": anomaly["false_positive_rate"],
            "anomaly_suppressed_spikes": anomaly["suppressed_spikes"],
            "anomaly_isolated_spikes": anomaly["isolated_spikes"],
            "drift_cases_correct": drift["drift_cases_correct"],
            "drift_cases": drift["cases"],
        }
    )
    passed, gate_results = evaluate_gate(metrics)
    return {
        "model_name": MODEL_NAME,
        "model_version": MODEL_VERSION,
        "algorithm": ALGORITHM,
        "dataset_name": "synthetic-controlled-v1",
        "seed": seed,
        "parameters": {
            "horizon_hours": 24,
            "warmup_hours": 72,
            "checkpoint_every_hours": 6,
            "probability_threshold": 0.5,
        },
        "metrics": metrics,
        "baseline_metrics": {"baselines": forecast_result["baselines"]},
        "gate_results": gate_results,
        "passed_gate": passed,
        "sample_count": metrics["checkpoints"],
        "duration_ms": int((time.perf_counter() - started) * 1000),
        "scope_note": "Measured on seeded synthetic datasets only; not production accuracy.",
    }


def main() -> None:
    result = run_full_evaluation()
    target = Path(__file__).resolve().parents[2] / "evaluation" / "milestone-11.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, indent=2, default=str) + "\n")
    print(json.dumps({"passed_gate": result["passed_gate"], "metrics": {k: v for k, v in result["metrics"].items() if isinstance(v, (int, float))}}, indent=2))


if __name__ == "__main__":
    main()
