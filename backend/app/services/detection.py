"""Deterministic detection engine.

Pure analysis functions (easy to unit test) sit at the top; ``DetectionEngine`` persists
their findings as ``DetectionEvent`` rows and mirrors them into normalized alerts.
Every finding carries the method used, its confidence and the evidence it was based on.
"""

from __future__ import annotations

import math
import statistics
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models.alert import Alert
from app.models.enums import (
    AlertRule,
    AlertSeverity,
    AlertSource,
    AlertStatus,
    DetectionEventStatus,
    DetectionKind,
    TargetKind,
)
from app.models.intelligence import DetectionConfig, DetectionEvent
from app.models.monitoring import TelemetrySample, TelemetryTarget
from app.models.service import Service as ServiceModel
from app.services.alert_normalize import (
    AlertNormalizer,
    AlertSignal,
    compute_fingerprint,
    compute_group_key,
    ensure_aware,
    max_severity,
    utcnow,
)

# metric -> (threshold setting name, human label, threshold alert rule)
PERCENT_METRICS: dict[str, tuple[str, str, AlertRule]] = {
    "cpu_usage_percent": ("cpu_threshold", "CPU usage", AlertRule.high_cpu),
    "memory_usage_percent": ("memory_threshold", "Memory usage", AlertRule.high_memory),
    "disk_usage_percent": ("disk_threshold", "Disk usage", AlertRule.high_disk),
}
NETWORK_METRICS = {"network_receive_bps", "network_transmit_bps"}
METRIC_LABELS = {
    "cpu_usage_percent": "CPU usage",
    "memory_usage_percent": "Memory usage",
    "disk_usage_percent": "Disk usage",
    "network_receive_bps": "Network receive rate",
    "network_transmit_bps": "Network transmit rate",
}
MAX_POINTS = 160


@dataclass
class DetectionSettings:
    lookback_minutes: int = 120
    ewma_alpha: float = 0.3
    anomaly_sigma: float = 3.0
    min_baseline_samples: int = 8
    rate_of_change_pct_per_min: float = 25.0
    forecast_horizon_minutes: int = 30
    missing_telemetry_cycles: int = 3

    @classmethod
    def from_config(cls, settings: Settings, override: DetectionConfig | None = None) -> "DetectionSettings":
        return cls(
            lookback_minutes=settings.detection_lookback_minutes,
            ewma_alpha=override.ewma_alpha if override and override.ewma_alpha is not None else settings.detection_ewma_alpha,
            anomaly_sigma=override.anomaly_sigma if override and override.anomaly_sigma is not None else settings.detection_anomaly_sigma,
            min_baseline_samples=(
                override.min_baseline_samples
                if override and override.min_baseline_samples is not None
                else settings.detection_min_baseline_samples
            ),
            rate_of_change_pct_per_min=(
                override.rate_of_change_percent_per_minute
                if override and override.rate_of_change_percent_per_minute is not None
                else settings.detection_rate_of_change_pct_per_min
            ),
            forecast_horizon_minutes=(
                override.forecast_horizon_minutes
                if override and override.forecast_horizon_minutes is not None
                else settings.detection_forecast_horizon_minutes
            ),
            missing_telemetry_cycles=(
                override.missing_telemetry_cycles
                if override and override.missing_telemetry_cycles is not None
                else settings.detection_missing_telemetry_cycles
            ),
        )


@dataclass
class DetectionFinding:
    metric: str
    kind: DetectionKind
    severity: AlertSeverity
    title: str
    message: str
    value: float | None
    baseline: float | None
    score: float
    rule: AlertRule
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class ZScoreResult:
    median: float
    mad: float
    scale: float
    z: float


@dataclass
class TrendResult:
    slope_per_minute: float
    intercept: float
    r_squared: float
    mean: float
    n: int
    last_value: float
    last_at: datetime


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


# ---- pure analysis -----------------------------------------------------------------


def ewma(values: list[float], alpha: float) -> list[float]:
    if not values:
        return []
    alpha = clamp(alpha, 0.01, 1.0)
    smoothed = [float(values[0])]
    for value in values[1:]:
        smoothed.append(alpha * float(value) + (1 - alpha) * smoothed[-1])
    return smoothed


def robust_zscore(
    history: list[float],
    value: float,
    *,
    min_samples: int = 8,
    absolute_floor: float = 1.0,
    relative_floor: float = 0.01,
) -> ZScoreResult | None:
    """Median/MAD based z-score. Returns None when there are too few baseline points."""
    clean = [float(v) for v in history if v is not None and math.isfinite(float(v))]
    if len(clean) < max(2, min_samples) or value is None:
        return None
    med = statistics.median(clean)
    mad = statistics.median([abs(v - med) for v in clean])
    scale = max(1.4826 * mad, abs(med) * relative_floor, absolute_floor)
    return ZScoreResult(median=med, mad=mad, scale=scale, z=(float(value) - med) / scale)


def linear_trend(points: list[tuple[datetime, float]]) -> TrendResult | None:
    clean = [(ensure_aware(t), float(v)) for t, v in points if v is not None]
    if len(clean) < 3:
        return None
    clean.sort(key=lambda item: item[0])
    t0 = clean[0][0]
    xs = [(t - t0).total_seconds() / 60.0 for t, _ in clean]
    ys = [v for _, v in clean]
    n = len(clean)
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    var_x = sum((x - mean_x) ** 2 for x in xs)
    if var_x <= 0:
        return None
    cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    slope = cov / var_x
    intercept = mean_y - slope * mean_x
    ss_tot = sum((y - mean_y) ** 2 for y in ys)
    ss_res = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs, ys))
    r_squared = 1.0 if ss_tot <= 1e-12 else clamp(1.0 - ss_res / ss_tot)
    return TrendResult(
        slope_per_minute=slope,
        intercept=intercept,
        r_squared=r_squared,
        mean=mean_y,
        n=n,
        last_value=clean[-1][1],
        last_at=clean[-1][0],
    )


def _series_evidence(points: list[tuple[datetime, float]], limit: int = 12) -> list[dict[str, Any]]:
    recent = points[-limit:]
    return [
        {"at": ensure_aware(t).isoformat(), "value": round(float(v), 3)} for t, v in recent
    ]


def _percent_threshold(metric: str, thresholds: dict[str, float], default: float) -> float:
    spec = PERCENT_METRICS.get(metric)
    key = spec[0] if spec else metric
    return float(thresholds.get(key, thresholds.get(metric, default)))


def detect_metric(
    metric: str,
    points: list[tuple[datetime, float]],
    *,
    entity_label: str,
    thresholds: dict[str, float],
    settings: DetectionSettings,
    now: datetime,
) -> DetectionFinding | None:
    """Return the single strongest finding for one metric series, or None.

    Priority: static threshold breach > rate of change > statistical anomaly > forecast.
    Each class keeps its method, score and evidence so the UI can label them distinctly.
    """
    clean = sorted(
        [(ensure_aware(t), float(v)) for t, v in points if v is not None and math.isfinite(float(v))],
        key=lambda item: item[0],
    )[-MAX_POINTS:]
    if not clean:
        return None
    times = [t for t, _ in clean]
    values = [v for _, v in clean]
    current_at, current = clean[-1]
    label = METRIC_LABELS.get(metric, metric)
    is_percent = metric in PERCENT_METRICS
    threshold = _percent_threshold(metric, thresholds, 100.0) if is_percent else None
    baseline_history = values[:-1]
    smoothed = ewma(values, settings.ewma_alpha)
    base_item: dict[str, Any] = {
        "entity": entity_label,
        "metric": metric,
        "label": label,
        "method": None,
        "threshold": threshold,
        "observed_at": current_at.isoformat(),
        "series": _series_evidence(clean),
    }

    # 1. Static threshold.
    if is_percent and threshold is not None and current >= threshold:
        excess = (current - threshold) / max(threshold, 1e-6)
        score = clamp(0.9 + min(0.09, excess * 0.3), 0.9, 0.99)
        severity = AlertSeverity.critical if current >= 95.0 else AlertSeverity.high
        rule = PERCENT_METRICS[metric][2]
        return DetectionFinding(
            metric=metric,
            kind=DetectionKind.threshold,
            severity=severity,
            title=f"{entity_label} {label.lower()} at {current:.1f}% (threshold {threshold:g}%)",
            message=(
                f"{label} on {entity_label} is {current:.1f}%, above the configured "
                f"{threshold:g}% threshold (observed {current_at.isoformat()})."
            ),
            value=current,
            baseline=threshold,
            score=round(score, 3),
            rule=rule,
            evidence={
                **base_item,
                "method": "static_threshold",
                "threshold_exceeded_by": round(current - threshold, 3),
            },
        )

    # 2. Rate of change (percent metrics and network; requires a meaningful move).
    trend = linear_trend(list(zip(times, values)))
    if trend is not None and abs(trend.mean) > 1e-9:
        pct_per_min = trend.slope_per_minute / abs(trend.mean) * 100.0
        absolute_floor = 5.0 if is_percent else 0.0
        if (
            abs(pct_per_min) >= settings.rate_of_change_pct_per_min
            and abs(trend.slope_per_minute) >= absolute_floor
            and trend.r_squared >= 0.5
            and len(clean) >= 3
        ):
            direction = "rising" if trend.slope_per_minute > 0 else "falling"
            severity = AlertSeverity.high if is_percent and current >= 60 else AlertSeverity.medium
            magnitude = clamp(
                abs(pct_per_min) / max(settings.rate_of_change_pct_per_min * 3, 1e-6), 0.0, 1.0
            )
            score = clamp(0.55 + 0.2 * magnitude + 0.15 * trend.r_squared, 0.5, 0.92)
            unit = "pts/min" if is_percent else "units/min"
            return DetectionFinding(
                metric=metric,
                kind=DetectionKind.rate_of_change,
                severity=severity,
                title=f"{entity_label} {label.lower()} {direction} rapidly ({trend.slope_per_minute:+.1f} {unit})",
                message=(
                    f"{label} on {entity_label} is {direction} at {trend.slope_per_minute:+.2f} {unit} "
                    f"({pct_per_min:+.0f}%/min) over the last {trend.n} samples; now {current:.1f}%."
                    if is_percent
                    else f"{label} on {entity_label} is {direction} at {trend.slope_per_minute:+.2f} {unit} "
                    f"({pct_per_min:+.0f}%/min) over the last {trend.n} samples."
                ),
                value=current,
                baseline=round(trend.mean, 3),
                score=round(score, 3),
                rule=AlertRule.anomaly,
                evidence={
                    **base_item,
                    "method": "linear_regression_rate_of_change",
                    "slope_per_minute": round(trend.slope_per_minute, 4),
                    "percent_per_minute": round(pct_per_min, 2),
                    "r_squared": round(trend.r_squared, 3),
                    "ewma": round(smoothed[-1], 3),
                },
            )

    # 3. Statistical anomaly against robust baseline.
    stat = robust_zscore(
        baseline_history if len(baseline_history) >= 3 else values,
        current,
        min_samples=settings.min_baseline_samples,
        absolute_floor=1.0 if is_percent else 0.0,
    )
    if stat is not None and stat.z >= settings.anomaly_sigma:
        severity = AlertSeverity.high if stat.z >= settings.anomaly_sigma * 1.5 else AlertSeverity.medium
        score = clamp(0.5 + (stat.z - settings.anomaly_sigma) / (settings.anomaly_sigma * 2) * 0.4, 0.5, 0.95)
        return DetectionFinding(
            metric=metric,
            kind=DetectionKind.statistical,
            severity=severity,
            title=f"{entity_label} {label.lower()} anomalous: {current:.1f} vs baseline {stat.median:.1f}",
            message=(
                f"{label} on {entity_label} is {current:.1f}, robust z-score {stat.z:.1f} against a "
                f"median baseline of {stat.median:.1f} (MAD {stat.mad:.2f}, {len(baseline_history)} baseline samples)."
            ),
            value=current,
            baseline=round(stat.median, 3),
            score=round(score, 3),
            rule=AlertRule.anomaly,
            evidence={
                **base_item,
                "method": "robust_zscore_ewma",
                "median": round(stat.median, 3),
                "mad": round(stat.mad, 3),
                "scale": round(stat.scale, 4),
                "z_score": round(stat.z, 3),
                "sigma_threshold": settings.anomaly_sigma,
                "ewma": round(smoothed[-1], 3),
            },
        )

    # 4. Forecasted threshold exhaustion.
    if is_percent and threshold is not None and trend is not None and len(clean) >= 5:
        if trend.slope_per_minute > 0 and trend.r_squared >= 0.6 and current < threshold:
            eta_minutes = (threshold - current) / trend.slope_per_minute
            if 0 < eta_minutes <= settings.forecast_horizon_minutes:
                eta_at = current_at + timedelta(minutes=eta_minutes)
                score = clamp(0.45 + 0.35 * trend.r_squared + 0.15 * min(1.0, len(clean) / 12), 0.45, 0.95)
                severity = (
                    AlertSeverity.high
                    if eta_minutes <= settings.forecast_horizon_minutes / 3
                    else AlertSeverity.medium
                )
                return DetectionFinding(
                    metric=metric,
                    kind=DetectionKind.forecast,
                    severity=severity,
                    title=f"{entity_label} {label.lower()} projected to reach {threshold:g}% in ~{eta_minutes:.0f} min",
                    message=(
                        f"{label} on {entity_label} is {current:.1f}% and rising {trend.slope_per_minute:.2f} "
                        f"pts/min (fit R² {trend.r_squared:.2f}). At this rate it reaches {threshold:g}% in about "
                        f"{eta_minutes:.0f} minutes ({eta_at.isoformat()})."
                    ),
                    value=current,
                    baseline=threshold,
                    score=round(score, 3),
                    rule=AlertRule.forecast,
                    evidence={
                        **base_item,
                        "method": "linear_regression_forecast",
                        "slope_per_minute": round(trend.slope_per_minute, 4),
                        "r_squared": round(trend.r_squared, 3),
                        "eta_minutes": round(eta_minutes, 1),
                        "eta_at": eta_at.isoformat(),
                        "samples_used": trend.n,
                    },
                )
    return None


def detect_missing_telemetry(
    *,
    entity_label: str,
    last_seen: datetime | None,
    reference_time: datetime | None,
    now: datetime,
    interval_seconds: int,
    cycles: int,
) -> DetectionFinding | None:
    """Flag an enabled target whose telemetry has stopped arriving."""
    now = ensure_aware(now)
    anchor = ensure_aware(last_seen) if last_seen is not None else (
        ensure_aware(reference_time) if reference_time is not None else None
    )
    if anchor is None or interval_seconds <= 0 or cycles <= 0:
        return None
    overdue_seconds = (now - anchor).total_seconds()
    allowed = interval_seconds * cycles
    if overdue_seconds <= allowed:
        return None
    missing_cycles = int(overdue_seconds // interval_seconds)
    ratio = overdue_seconds / allowed
    score = clamp(0.55 + 0.15 * (ratio - 1.0), 0.55, 0.95)
    severity = AlertSeverity.high if ratio >= 2.0 else AlertSeverity.medium
    return DetectionFinding(
        metric="telemetry",
        kind=DetectionKind.missing_telemetry,
        severity=severity,
        title=f"Telemetry missing for {entity_label}",
        message=(
            f"No telemetry has arrived from {entity_label} for {missing_cycles} collection cycles "
            f"({int(overdue_seconds)}s overdue; interval {interval_seconds}s, alarm after {cycles} cycles)."
        ),
        value=float(missing_cycles),
        baseline=float(cycles),
        score=round(score, 3),
        rule=AlertRule.missing_telemetry,
        evidence={
            "entity": entity_label,
            "metric": "telemetry",
            "method": "collection_freshness",
            "last_seen_at": anchor.isoformat() if anchor else None,
            "overdue_seconds": int(overdue_seconds),
            "interval_seconds": interval_seconds,
            "missing_cycles": missing_cycles,
            "configured_cycles": cycles,
        },
    )


# ---- persistence ------------------------------------------------------------------


@dataclass
class DetectionRunSummary:
    evaluated_targets: int = 0
    metrics_analyzed: int = 0
    findings: int = 0
    created: int = 0
    updated: int = 0
    resolved: int = 0
    alerts_created: int = 0
    alerts_updated: int = 0
    alerts_resolved: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "evaluated_targets": self.evaluated_targets,
            "metrics_analyzed": self.metrics_analyzed,
            "findings": self.findings,
            "created": self.created,
            "updated": self.updated,
            "resolved": self.resolved,
            "alerts_created": self.alerts_created,
            "alerts_updated": self.alerts_updated,
            "alerts_resolved": self.alerts_resolved,
        }


class DetectionEngine:
    def __init__(self, db: Session, settings: Settings | None = None):
        self.db = db
        self.cfg = settings or get_settings()
        self.normalizer = AlertNormalizer(db)

    def run(self, now: datetime | None = None) -> DetectionRunSummary:
        now = ensure_aware(now) if now else utcnow()
        summary = DetectionRunSummary()
        if not self.cfg.detection_enabled:
            return summary

        targets = list(
            self.db.scalars(
                select(TelemetryTarget).where(TelemetryTarget.enabled.is_(True)).order_by(TelemetryTarget.name)
            ).all()
        )
        if not targets:
            return summary
        summary.evaluated_targets = len(targets)

        from app.models.monitoring import TelemetrySetting

        setting = self.db.scalars(select(TelemetrySetting).limit(1)).first()
        interval_seconds = max(
            self.cfg.telemetry_min_interval_seconds,
            int(setting.interval_seconds if setting else self.cfg.telemetry_default_interval_seconds),
        )
        configs = {c.service_id: c for c in self.db.scalars(select(DetectionConfig)).all()}
        services_by_target: dict[uuid.UUID, ServiceModel] = {}
        for service in self.db.scalars(
            select(ServiceModel).where(ServiceModel.telemetry_target_id.is_not(None))
        ).all():
            if service.telemetry_target_id is not None:
                services_by_target.setdefault(service.telemetry_target_id, service)

        lookback_start = now - timedelta(minutes=self.cfg.detection_lookback_minutes)
        target_ids = [t.id for t in targets]
        rows = self.db.execute(
            select(
                TelemetrySample.target_id,
                TelemetrySample.metric,
                TelemetrySample.value,
                TelemetrySample.collected_at,
            )
            .where(TelemetrySample.target_id.in_(target_ids), TelemetrySample.collected_at >= lookback_start)
            .order_by(TelemetrySample.target_id, TelemetrySample.metric, TelemetrySample.collected_at)
        ).all()
        series: dict[tuple[uuid.UUID, str], list[tuple[datetime, float]]] = {}
        for target_id, metric, value, collected_at in rows:
            series.setdefault((target_id, metric), []).append((collected_at, value))

        findings: dict[str, tuple[DetectionFinding, TelemetryTarget, ServiceModel | None]] = {}
        for target in targets:
            service = services_by_target.get(target.id)
            service_cfg = configs.get(service.id) if service else None
            if service_cfg is not None and not service_cfg.enabled:
                continue
            det_settings = DetectionSettings.from_config(self.cfg, service_cfg)
            entity_label = f"{target.name} ({service.name})" if service else target.name

            missing = detect_missing_telemetry(
                entity_label=entity_label,
                last_seen=target.last_collected_at,
                reference_time=target.created_at,
                now=now,
                interval_seconds=interval_seconds,
                cycles=det_settings.missing_telemetry_cycles,
            )
            if missing is not None:
                fp = compute_fingerprint(
                    "det", {"target_id": str(target.id), "metric": missing.metric, "kind": missing.kind.value}
                )
                findings[fp] = (missing, target, service)
                summary.findings += 1
                continue

            thresholds = self._thresholds(target, service_cfg)
            for metric in list(PERCENT_METRICS) + sorted(NETWORK_METRICS):
                points = series.get((target.id, metric), [])
                if not points:
                    continue
                summary.metrics_analyzed += 1
                finding = detect_metric(
                    metric,
                    points,
                    entity_label=entity_label,
                    thresholds=thresholds,
                    settings=det_settings,
                    now=now,
                )
                if finding is None:
                    continue
                fp = compute_fingerprint(
                    "det", {"target_id": str(target.id), "metric": metric, "kind": finding.kind.value}
                )
                findings[fp] = (finding, target, service)
                summary.findings += 1

        active_events = list(
            self.db.scalars(
                select(DetectionEvent).where(DetectionEvent.status == DetectionEventStatus.active)
            ).all()
        )
        active_by_fp = {event.fingerprint: event for event in active_events}
        touched_alerts: list[tuple[Alert, bool]] = []

        for fp, (finding, target, service) in findings.items():
            event = active_by_fp.get(fp)
            if event is None:
                event = DetectionEvent(
                    service_id=service.id if service else None,
                    target_id=target.id,
                    metric=finding.metric,
                    kind=finding.kind,
                    status=DetectionEventStatus.active,
                    severity=finding.severity,
                    title=finding.title,
                    message=finding.message,
                    value=finding.value,
                    baseline=finding.baseline,
                    score=finding.score,
                    fingerprint=fp,
                    evidence=finding.evidence,
                    detected_at=now,
                    last_seen_at=now,
                )
                self.db.add(event)
                self.db.flush()
                summary.created += 1
            else:
                event.service_id = service.id if service else None
                event.target_id = target.id
                event.metric = finding.metric
                event.kind = finding.kind
                event.severity = max_severity(event.severity, finding.severity)
                event.title = finding.title
                event.message = finding.message
                event.value = finding.value
                event.baseline = finding.baseline
                event.score = finding.score
                event.evidence = finding.evidence
                event.last_seen_at = now
                summary.updated += 1

            alert, alert_created = self._sync_alert(event, finding, target, service, now)
            event.alert_id = alert.id
            if alert_created:
                summary.alerts_created += 1
            else:
                summary.alerts_updated += 1
            touched_alerts.append((alert, alert_created))

        current_fps = set(findings)
        for event in active_events:
            if event.fingerprint in current_fps:
                continue
            event.status = DetectionEventStatus.resolved
            event.resolved_at = now
            summary.resolved += 1
            if event.alert_id is not None:
                alert = self.db.get(Alert, event.alert_id)
                if alert is not None and alert.status in (AlertStatus.open, AlertStatus.acknowledged):
                    alert.status = AlertStatus.resolved
                    alert.resolved_at = now
                    alert.resolved_by = None
                    alert.resolution_note = "Auto-resolved: detection condition cleared."
                    summary.alerts_resolved += 1
                    self._notify_auto_resolved(alert)

        self.db.flush()
        from app.services.incident_intelligence import IncidentIntelligence

        intelligence = IncidentIntelligence(self.db, self.cfg)
        for alert, alert_created in touched_alerts:
            intelligence.on_alert(alert, created=alert_created)
        self.db.commit()
        return summary

    def _thresholds(self, target: TelemetryTarget, service_cfg: DetectionConfig | None) -> dict[str, float]:
        cpu = self.cfg.detection_cpu_threshold
        if target.kind == TargetKind.container:
            cpu = max(cpu, self.cfg.telemetry_container_cpu_degraded_percent)
        memory = self.cfg.detection_memory_threshold
        disk = self.cfg.detection_disk_threshold
        if service_cfg is not None:
            cpu = service_cfg.cpu_threshold if service_cfg.cpu_threshold is not None else cpu
            memory = service_cfg.memory_threshold if service_cfg.memory_threshold is not None else memory
            disk = service_cfg.disk_threshold if service_cfg.disk_threshold is not None else disk
        return {
            "cpu_threshold": float(cpu),
            "memory_threshold": float(memory),
            "disk_threshold": float(disk),
        }

    def _sync_alert(
        self,
        event: DetectionEvent,
        finding: DetectionFinding,
        target: TelemetryTarget,
        service: ServiceModel | None,
        now: datetime,
    ) -> tuple[Alert, bool]:
        alert_fp = compute_fingerprint(
            "alert",
            {
                "source": AlertSource.telemetry.value,
                "rule": finding.rule.value,
                "fingerprint": event.fingerprint,
            },
        )
        group_key = compute_group_key(
            "telemetry", service.id if service else None, target.id, finding.metric
        )
        signal = AlertSignal(
            source=AlertSource.telemetry,
            rule=finding.rule,
            title=finding.title[:200],
            description=finding.message,
            severity=finding.severity,
            fingerprint=alert_fp,
            group_key=group_key,
            service_id=service.id if service else None,
            target_id=target.id,
            detection_kind=finding.kind.value,
            confidence=finding.score,
            value=finding.value,
            evidence={**finding.evidence, "detection_event_id": str(event.id)},
            labels={
                "target": target.name,
                "job": target.job,
                "instance": target.instance,
                "service": service.name if service else None,
                "metric": finding.metric,
                "detection_kind": finding.kind.value,
            },
            occurred_at=now,
        )
        alert, created = self.normalizer.record(signal)
        return alert, created

    def _notify_auto_resolved(self, alert: Alert) -> None:
        from app.models.incident import IncidentEvent
        from app.models.enums import IncidentEventType

        if alert.incident is None:
            return
        self.db.add(
            IncidentEvent(
                incident_id=alert.incident.id,
                event_type=IncidentEventType.alert_auto_resolved,
                message=(
                    f"Alert '{alert.title}' was auto-resolved because its detection condition cleared."
                ),
                event_metadata={"alert_id": str(alert.id)},
            )
        )
