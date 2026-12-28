"""SLO management, error-budget evaluation and SRE reporting services."""

from __future__ import annotations

import math
import statistics
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.models.alert import Alert
from app.models.enums import (
    AlertRule,
    AlertSeverity,
    AlertSource,
    AlertStatus,
    DataQualityStatus,
    ErrorBudgetStatus,
    IncidentSLOImpactStatus,
    IncidentStatus,
    MetricComparator,
    ReliabilityReportType,
    SLOAlertRule,
    SLOAlertStatus,
    SLODataSource,
    SLIType,
    ServiceStatus,
)
from app.models.incident import Incident
from app.models.monitoring import ServiceCheck, TelemetrySample, TelemetryTarget
from app.models.service import Service
from app.models.slo import (
    BurnRateSample,
    ReliabilityReport,
    SLO,
    SLOAlert,
    SLOAlertTransition,
    SLOBudgetSnapshot,
    SLOIncidentLink,
    SLOVersion,
)
from app.sre import engine
from app.sre.engine import BudgetComputation, Counts

SUPPORTED_SOURCE_SLI = {
    SLODataSource.service_checks: {
        SLIType.availability,
        SLIType.error_rate,
        SLIType.latency,
        SLIType.throughput,
        SLIType.processing,
        SLIType.custom,
    },
    SLODataSource.telemetry_metric: {
        SLIType.availability,
        SLIType.latency,
        SLIType.error_rate,
        SLIType.throughput,
        SLIType.processing,
        SLIType.custom,
    },
}
THRESHOLD_REQUIRED_SLI = {
    SLIType.latency,
    SLIType.throughput,
    SLIType.processing,
    SLIType.custom,
}
EDITABLE_FIELDS = (
    "name",
    "description",
    "sli_type",
    "data_source",
    "metric_name",
    "metric_comparator",
    "threshold_value",
    "threshold_unit",
    "target_percent",
    "window_days",
    "evaluation_interval_seconds",
    "is_active",
    "owner",
    "labels",
    "good_event_definition",
    "bad_event_definition",
    "burn_policy",
    "telemetry_target_id",
    "service_id",
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ensure_aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _finite(value: float | None) -> bool:
    return value is not None and math.isfinite(float(value))


@dataclass
class GatherResult:
    counts: Counts
    total_rows: int
    invalid_events: int
    excluded_events: int
    latest_at: datetime | None
    timestamps: list[datetime]

    def to_dict(self) -> dict[str, Any]:
        return {
            "good": self.counts.good,
            "bad": self.counts.bad,
            "excluded": self.counts.excluded,
            "total_rows": self.total_rows,
            "invalid_events": self.invalid_events,
            "excluded_events": self.excluded_events,
            "latest_at": self.latest_at.isoformat() if self.latest_at else None,
        }


def _empty_gather() -> GatherResult:
    return GatherResult(Counts(), 0, 0, 0, None, [])


def _median_spacing(timestamps: list[datetime], fallback_seconds: float) -> float:
    ordered = sorted(timestamps)
    if len(ordered) < 2:
        return float(fallback_seconds)
    gaps = [
        (ordered[i] - ordered[i - 1]).total_seconds()
        for i in range(1, len(ordered))
        if (ordered[i] - ordered[i - 1]).total_seconds() > 0
    ]
    if not gaps:
        return float(fallback_seconds)
    return float(statistics.median(gaps))


class SREService:
    def __init__(self, db: Session):
        self.db = db

    # ------------------------------------------------------------------ CRUD
    def _validate(self, slo: SLO) -> None:
        if not (0 < slo.target_percent < 100):
            raise BadRequestError("target_percent must be greater than 0 and less than 100")
        if not (1 <= slo.window_days <= 365):
            raise BadRequestError("window_days must be between 1 and 365")
        if not (30 <= slo.evaluation_interval_seconds <= 86400):
            raise BadRequestError("evaluation_interval_seconds must be between 30 and 86400")
        if self.db.get(Service, slo.service_id) is None:
            raise NotFoundError("Service not found")
        if slo.sli_type not in SUPPORTED_SOURCE_SLI[slo.data_source]:
            raise BadRequestError(f"SLI type '{slo.sli_type.value}' is not supported for data source '{slo.data_source.value}'")
        if not str(slo.name or "").strip():
            raise BadRequestError("SLO name is required")
        if slo.data_source == SLODataSource.service_checks:
            if slo.service_id is None:
                raise BadRequestError("service_id is required for service_checks SLOs")
            if slo.sli_type in THRESHOLD_REQUIRED_SLI:
                if slo.threshold_value is None:
                    raise BadRequestError(f"threshold_value is required for {slo.sli_type.value} SLOs")
                if slo.metric_comparator is None:
                    slo.metric_comparator = MetricComparator.lte
                if slo.sli_type == SLIType.latency and slo.metric_comparator not in (
                    MetricComparator.lte,
                    MetricComparator.lt,
                    MetricComparator.gte,
                    MetricComparator.gt,
                ):
                    raise BadRequestError("latency SLOs require an order comparator (<=, <, >= or >)")
        else:
            if slo.telemetry_target_id is None:
                raise BadRequestError("telemetry_target_id is required for telemetry_metric SLOs")
            if self.db.get(TelemetryTarget, slo.telemetry_target_id) is None:
                raise NotFoundError("Telemetry target not found")
            if not str(slo.metric_name or "").strip():
                raise BadRequestError("metric_name is required for telemetry_metric SLOs")
            if slo.metric_comparator is None or slo.threshold_value is None:
                raise BadRequestError("metric_comparator and threshold_value are required for telemetry_metric SLOs")
        try:
            slo.burn_policy = {"rules": engine.normalize_policy(slo.burn_policy)} if slo.burn_policy else None
        except ValueError as exc:
            raise BadRequestError(str(exc)) from exc

    def _snapshot_fields(self, slo: SLO) -> dict[str, Any]:
        return {
            "name": slo.name,
            "description": slo.description,
            "service_id": str(slo.service_id),
            "telemetry_target_id": str(slo.telemetry_target_id) if slo.telemetry_target_id else None,
            "sli_type": slo.sli_type.value,
            "data_source": slo.data_source.value,
            "metric_name": slo.metric_name,
            "metric_comparator": slo.metric_comparator.value if slo.metric_comparator else None,
            "threshold_value": slo.threshold_value,
            "threshold_unit": slo.threshold_unit,
            "target_percent": slo.target_percent,
            "window_days": slo.window_days,
            "evaluation_interval_seconds": slo.evaluation_interval_seconds,
            "is_active": slo.is_active,
            "owner": slo.owner,
            "labels": slo.labels,
            "good_event_definition": slo.good_event_definition,
            "bad_event_definition": slo.bad_event_definition,
            "burn_policy": slo.burn_policy,
        }

    def _version_row(self, slo: SLO, change_type: str, summary: str, changed: list[str], actor_id: uuid.UUID | None) -> SLOVersion:
        return SLOVersion(
            slo_id=slo.id,
            version=slo.version,
            change_type=change_type,
            change_summary=summary[:500],
            changed_fields=changed,
            snapshot=self._snapshot_fields(slo),
            changed_by=actor_id,
        )

    def get_slo(self, slo_id: uuid.UUID) -> SLO:
        slo = self.db.get(SLO, slo_id)
        if slo is None:
            raise NotFoundError("SLO not found")
        return slo

    def list_slos(
        self,
        *,
        service_id: uuid.UUID | None = None,
        status: ErrorBudgetStatus | None = None,
        sli_type: SLIType | None = None,
        data_source: SLODataSource | None = None,
        is_active: bool | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[SLO], int]:
        conditions = []
        if service_id is not None:
            conditions.append(SLO.service_id == service_id)
        if status is not None:
            conditions.append(SLO.last_status == status)
        if sli_type is not None:
            conditions.append(SLO.sli_type == sli_type)
        if data_source is not None:
            conditions.append(SLO.data_source == data_source)
        if is_active is not None:
            conditions.append(SLO.is_active == is_active)
        total = self.db.scalar(select(func.count()).select_from(SLO).where(*conditions)) or 0
        stmt = (
            select(SLO)
            .where(*conditions)
            .order_by(SLO.name.asc())
            .limit(limit)
            .offset(offset)
        )
        return list(self.db.scalars(stmt).all()), total

    def create_slo(self, data: Any, actor_id: uuid.UUID | None) -> SLO:
        name = str(data.name).strip()
        existing = self.db.scalars(
            select(SLO).where(
                SLO.service_id == data.service_id,
                func.lower(SLO.name) == name.lower(),
            )
        ).first()
        if existing is not None:
            raise ConflictError("An SLO with this name already exists for the service")
        slo = SLO(
            service_id=data.service_id,
            telemetry_target_id=getattr(data, "telemetry_target_id", None),
            name=name,
            description=getattr(data, "description", "") or "",
            sli_type=getattr(data, "sli_type"),
            data_source=getattr(data, "data_source"),
            metric_name=getattr(data, "metric_name", None),
            metric_comparator=getattr(data, "metric_comparator", None),
            threshold_value=getattr(data, "threshold_value", None),
            threshold_unit=getattr(data, "threshold_unit", None),
            target_percent=float(getattr(data, "target_percent")),
            window_days=int(getattr(data, "window_days", 30)),
            evaluation_interval_seconds=int(getattr(data, "evaluation_interval_seconds", 60)),
            is_active=bool(getattr(data, "is_active", True)),
            owner=getattr(data, "owner", "") or "",
            labels=getattr(data, "labels", None) or {},
            good_event_definition=getattr(data, "good_event_definition", "") or "",
            bad_event_definition=getattr(data, "bad_event_definition", "") or "",
            burn_policy=getattr(data, "burn_policy", None),
            version=1,
            created_by=actor_id,
            updated_by=actor_id,
        )
        self._validate(slo)
        self.db.add(slo)
        self.db.flush()
        self.db.add(self._version_row(slo, "created", "SLO created", [], actor_id))
        self.db.commit()
        self.db.refresh(slo)
        return slo

    def update_slo(self, slo_id: uuid.UUID, data: Any, actor_id: uuid.UUID | None) -> SLO:
        slo = self.get_slo(slo_id)
        changed: list[str] = []
        provided = data.model_fields_set if hasattr(data, "model_fields_set") else set()
        for field in EDITABLE_FIELDS:
            if field not in provided:
                continue
            value = getattr(data, field)
            if value is None and field in ("is_active", "labels"):
                continue
            current = getattr(slo, field)
            if field in ("sli_type", "data_source", "metric_comparator") and value is not None:
                value = value.value if hasattr(value, "value") else value
            if current == value:
                continue
            setattr(slo, field, value)
            changed.append(field)
        if not changed:
            return slo
        if "name" in changed:
            slo.name = str(slo.name).strip()
            existing = self.db.scalars(
                select(SLO).where(
                    SLO.service_id == slo.service_id,
                    func.lower(SLO.name) == slo.name.lower(),
                    SLO.id != slo.id,
                )
            ).first()
            if existing is not None:
                raise ConflictError("An SLO with this name already exists for the service")
        self._validate(slo)
        slo.version += 1
        slo.updated_by = actor_id
        self.db.add(
            self._version_row(
                slo,
                "updated",
                f"Updated {', '.join(changed)}",
                changed,
                actor_id,
            )
        )
        self.db.commit()
        self.db.refresh(slo)
        return slo

    def delete_slo(self, slo_id: uuid.UUID) -> None:
        slo = self.get_slo(slo_id)
        self.db.delete(slo)
        self.db.commit()

    def list_versions(self, slo_id: uuid.UUID, *, limit: int = 50) -> list[SLOVersion]:
        self.get_slo(slo_id)
        stmt = (
            select(SLOVersion)
            .where(SLOVersion.slo_id == slo_id)
            .order_by(SLOVersion.version.desc())
            .limit(max(int(limit), 0))
        )
        return list(self.db.scalars(stmt).all())

    # -------------------------------------------------------- data gathering
    def _gather(self, slo: SLO, start: datetime, end: datetime) -> GatherResult:
        if slo.data_source == SLODataSource.service_checks:
            stmt = (
                select(ServiceCheck.checked_at, ServiceCheck.status, ServiceCheck.response_time_ms)
                .where(
                    ServiceCheck.service_id == slo.service_id,
                    ServiceCheck.checked_at >= start,
                    ServiceCheck.checked_at <= end,
                )
                .order_by(ServiceCheck.checked_at.asc())
            )
            rows = self.db.execute(stmt).all()
            return self._classify_checks(slo, rows)

        stmt = (
            select(TelemetrySample.collected_at, TelemetrySample.value)
            .where(
                TelemetrySample.target_id == slo.telemetry_target_id,
                TelemetrySample.metric == slo.metric_name,
                TelemetrySample.collected_at >= start,
                TelemetrySample.collected_at <= end,
            )
            .order_by(TelemetrySample.collected_at.asc())
        )
        rows = self.db.execute(stmt).all()
        return self._classify_samples(slo, rows)

    def _classify_checks(self, slo: SLO, rows: list[Any]) -> GatherResult:
        good = bad = excluded = invalid = 0
        timestamps: list[datetime] = []
        for checked_at, status, response_time in rows:
            ts = ensure_aware(checked_at)
            timestamps.append(ts)
            if slo.sli_type in (SLIType.availability, SLIType.error_rate) and slo.data_source == SLODataSource.service_checks:
                if status == ServiceStatus.healthy:
                    good += 1
                elif status in (ServiceStatus.degraded, ServiceStatus.down):
                    bad += 1
                else:
                    excluded += 1
            else:
                if response_time is None or not _finite(response_time):
                    invalid += 1
                    continue
                comparator = slo.metric_comparator or MetricComparator.lte
                if engine.compare_value(float(response_time), comparator, float(slo.threshold_value or 0.0)):
                    good += 1
                else:
                    bad += 1
        return GatherResult(
            Counts(good=good, bad=bad, excluded=excluded),
            total_rows=len(rows),
            invalid_events=invalid,
            excluded_events=excluded,
            latest_at=max(timestamps) if timestamps else None,
            timestamps=timestamps,
        )

    def _classify_samples(self, slo: SLO, rows: list[Any]) -> GatherResult:
        good = bad = excluded = invalid = 0
        timestamps: list[datetime] = []
        comparator = slo.metric_comparator or MetricComparator.gte
        threshold = float(slo.threshold_value or 0.0)
        for collected_at, value in rows:
            ts = ensure_aware(collected_at)
            timestamps.append(ts)
            if not _finite(value):
                invalid += 1
                continue
            if engine.compare_value(float(value), comparator, threshold):
                good += 1
            else:
                bad += 1
        return GatherResult(
            Counts(good=good, bad=bad, excluded=excluded),
            total_rows=len(rows),
            invalid_events=invalid,
            excluded_events=excluded,
            latest_at=max(timestamps) if timestamps else None,
            timestamps=timestamps,
        )

    def _quality(self, slo: SLO, gather: GatherResult, start: datetime, end: datetime, as_of: datetime):
        window_seconds = (end - start).total_seconds()
        fallback = float(slo.evaluation_interval_seconds)
        spacing = _median_spacing(gather.timestamps, fallback)
        expected = max(1, int(round(window_seconds / max(spacing, 1.0))))
        stale_after = max(2.0 * slo.evaluation_interval_seconds, 2.0 * spacing, 60.0)
        latest_age = (as_of - gather.latest_at).total_seconds() if gather.latest_at else None
        return engine.classify_data_quality(
            total_rows=gather.total_rows,
            valid_events=gather.counts.total,
            invalid_events=gather.invalid_events,
            excluded_events=gather.excluded_events,
            latest_age_seconds=latest_age,
            expected_events=expected,
            stale_after_seconds=stale_after,
        )

    def _policy_rules(self, slo: SLO) -> list[dict[str, Any]]:
        raw = slo.burn_policy.get("rules") if isinstance(slo.burn_policy, dict) else slo.burn_policy
        return engine.normalize_policy(raw)

    def compute_for_window(self, slo: SLO, as_of: datetime, window_seconds: float):
        start = as_of - timedelta(seconds=window_seconds)
        gather = self._gather(slo, start, as_of)
        quality_status, quality_details = self._quality(slo, gather, start, as_of, as_of)
        comp = engine.compute_budget(
            gather.counts,
            target_percent=slo.target_percent,
            window_minutes=window_seconds / 60.0,
            data_quality_status=quality_status,
            data_quality=quality_details,
            burn_policy=self._policy_rules(slo),
        )
        return gather, quality_status, quality_details, comp

    # ---------------------------------------------------------- evaluation
    def evaluate_slo(
        self,
        slo: SLO,
        *,
        as_of: datetime | None = None,
        persist: bool = True,
        evaluate_alerts: bool = True,
        commit: bool = True,
    ) -> dict[str, Any]:
        now = ensure_aware(as_of) or utcnow()
        window_seconds = slo.window_days * 86400
        gather, quality_status, quality_details, comp = self.compute_for_window(slo, now, window_seconds)
        window_start = now - timedelta(seconds=window_seconds)

        burn_results: list[dict[str, Any]] = []
        for rule in self._policy_rules(slo):
            short_seconds = int(min(rule["short_window_seconds"], window_seconds))
            long_seconds = int(min(rule["long_window_seconds"], window_seconds))
            if short_seconds == window_seconds:
                short_counts = gather.counts
                short_quality = quality_status
            else:
                sg = self._gather(slo, now - timedelta(seconds=short_seconds), now)
                short_counts = sg.counts
                short_quality = (
                    DataQualityStatus.missing if sg.total_rows == 0 else DataQualityStatus.ok
                )
            if long_seconds == window_seconds:
                long_counts = gather.counts
                long_quality = quality_status
            else:
                lg = self._gather(slo, now - timedelta(seconds=long_seconds), now)
                long_counts = lg.counts
                long_quality = DataQualityStatus.missing if lg.total_rows == 0 else DataQualityStatus.ok
            rule_quality = (
                quality_status
                if quality_status in engine.INSUFFICIENT_DATA_QUALITY
                else min(
                    (short_quality, long_quality),
                    key=lambda q: 0 if q in engine.INSUFFICIENT_DATA_QUALITY else 1,
                )
            )
            result = engine.evaluate_burn_rule(
                short_counts=short_counts,
                long_counts=long_counts,
                threshold=float(rule["threshold"]),
                target_percent=slo.target_percent,
                data_quality_status=rule_quality,
            )
            short_comp = engine.compute_budget(
                short_counts,
                target_percent=slo.target_percent,
                window_minutes=short_seconds / 60.0,
                data_quality_status=short_quality,
                burn_policy=self._policy_rules(slo),
            )
            burn_results.append({**result, "rule": rule, "short_seconds": short_seconds, "long_seconds": long_seconds, "short_counts": short_counts, "long_counts": long_counts, "short_comp": short_comp})

        snapshot: SLOBudgetSnapshot | None = None
        samples: list[BurnRateSample] = []
        if persist:
            snapshot = self._upsert_snapshot(slo, now, window_start, window_seconds, comp)
            samples = self._upsert_burn_samples(slo, now, comp, burn_results)
            slo.last_evaluated_at = now
            slo.last_status = comp.status
            slo.last_sli_percent = comp.sli_percent
            slo.last_budget_remaining_percent = comp.budget_remaining_percent
            slo.last_burn_rate = comp.burn_rate
            if evaluate_alerts:
                self._sync_alerts(slo, now, comp, burn_results, quality_status, snapshot)
            self.db.flush()

        if commit and persist:
            self.db.commit()
        return {
            "slo": slo,
            "as_of": now,
            "window_start": window_start,
            "window_end": now,
            "window_minutes": int(window_seconds // 60),
            "computation": comp,
            "burn_rules": burn_results,
            "snapshot": snapshot,
            "burn_samples": samples,
            "counts": gather,
        }

    def _upsert_snapshot(
        self, slo: SLO, as_of: datetime, window_start: datetime, window_seconds: float, comp: BudgetComputation
    ) -> SLOBudgetSnapshot:
        existing = self.db.scalars(
            select(SLOBudgetSnapshot).where(
                SLOBudgetSnapshot.slo_id == slo.id,
                SLOBudgetSnapshot.as_of == as_of,
            )
        ).first()
        target = existing or SLOBudgetSnapshot(slo_id=slo.id, as_of=as_of)
        target.window_start = window_start
        target.window_end = as_of
        target.window_minutes = int(window_seconds // 60)
        target.target_percent = slo.target_percent
        target.total_events = comp.total_events
        target.good_events = comp.good_events
        target.bad_events = comp.bad_events
        target.excluded_events = comp.excluded_events
        target.sli_percent = comp.sli_percent
        target.allowed_bad_ratio = comp.allowed_bad_ratio
        target.budget_total_minutes = comp.budget_total_minutes
        target.budget_consumed_minutes = comp.budget_consumed_minutes
        target.budget_remaining_minutes = comp.budget_remaining_minutes
        target.budget_remaining_percent = comp.budget_remaining_percent
        target.burn_rate = comp.burn_rate
        target.burn_classification = comp.burn_classification
        target.time_to_exhaustion_minutes = comp.time_to_exhaustion_minutes
        target.status = comp.status
        target.data_quality_status = comp.data_quality_status
        target.data_quality = comp.data_quality
        target.computed_at = as_of
        if existing is None:
            self.db.add(target)
        self.db.flush()
        return target

    def _upsert_burn_samples(self, slo: SLO, now: datetime, comp: BudgetComputation, burn_results: list[dict[str, Any]]) -> list[BurnRateSample]:
        stored: list[BurnRateSample] = []
        for entry in burn_results:
            rule_name = entry["rule"]["rule"]
            for window_key, seconds_key, counts_key in (
                ("short_seconds", "short_seconds", "short_counts"),
                ("long_seconds", "long_seconds", "long_counts"),
            ):
                window_seconds = entry[seconds_key]
                counts: Counts = entry[counts_key]
                rate = engine.burn_rate_for(counts, slo.target_percent)
                existing = self.db.scalars(
                    select(BurnRateSample).where(
                        BurnRateSample.slo_id == slo.id,
                        BurnRateSample.observed_at == now,
                        BurnRateSample.rule == rule_name,
                        BurnRateSample.window_seconds == window_seconds,
                    )
                ).first()
                sample = existing or BurnRateSample(
                    slo_id=slo.id,
                    observed_at=now,
                    rule=rule_name,
                    window_seconds=window_seconds,
                )
                sample.good_events = counts.good
                sample.bad_events = counts.bad
                sample.total_events = counts.total
                sample.sli_percent = round((counts.good / counts.total) * 100.0, 6) if counts.total else None
                sample.burn_rate = round(rate, 6) if rate is not None else None
                sample.threshold = float(entry["rule"]["threshold"])
                sample.exceeded = bool(rate is not None and rate >= float(entry["rule"]["threshold"]))
                if counts.total == 0:
                    sample.status = ErrorBudgetStatus.insufficient_data
                else:
                    sample.status = engine.compute_budget(
                        counts,
                        target_percent=slo.target_percent,
                        window_minutes=window_seconds / 60.0,
                    ).status
                if existing is None:
                    self.db.add(sample)
                stored.append(sample)
        return stored

    # ------------------------------------------------------------- alerting
    def _external_key(self, slo: SLO, rule: str) -> str:
        return f"slo:{slo.id}:{rule}"

    def _fingerprint(self, slo: SLO, rule: str) -> str:
        from app.services.alert_normalize import compute_fingerprint

        return compute_fingerprint(
            "slo_alert",
            {"slo_id": str(slo.id), "rule": rule, "service_id": str(slo.service_id)},
        )

    def _transition(
        self,
        slo_alert: SLOAlert,
        *,
        new_status: SLOAlertStatus,
        now: datetime,
        reason: str,
        burn_rate: float | None,
        details: dict[str, Any],
    ) -> bool:
        previous = slo_alert.status
        if previous == new_status:
            return False
        self.db.add(
            SLOAlertTransition(
                alert_id=slo_alert.id,
                slo_id=slo_alert.slo_id,
                from_status=previous.value if previous else None,
                to_status=new_status.value,
                reason=reason[:255],
                burn_rate=burn_rate,
                observed_at=now,
                details=details,
            )
        )
        if new_status in (SLOAlertStatus.firing, SLOAlertStatus.pending) and previous not in (
            SLOAlertStatus.firing,
            SLOAlertStatus.pending,
        ):
            slo_alert.first_triggered_at = slo_alert.first_triggered_at or now
        if new_status == SLOAlertStatus.resolved:
            slo_alert.resolved_at = now
        slo_alert.status = new_status
        return True

    def _get_or_create_slo_alert(
        self, slo: SLO, rule: SLOAlertRule, severity: AlertSeverity, threshold: float,
        short_seconds: int | None, long_seconds: int | None,
    ) -> SLOAlert:
        existing = self.db.scalars(
            select(SLOAlert).where(SLOAlert.slo_id == slo.id, SLOAlert.rule == rule)
        ).first()
        if existing is None:
            existing = SLOAlert(
                slo_id=slo.id,
                rule=rule,
                severity=severity,
                status=SLOAlertStatus.ok,
                threshold=threshold,
                short_window_seconds=short_seconds,
                long_window_seconds=long_seconds,
            )
            self.db.add(existing)
            self.db.flush()
        return existing

    def _emit_alert(
        self,
        slo: SLO,
        slo_alert: SLOAlert,
        *,
        alert_rule: AlertRule,
        severity: AlertSeverity,
        title: str,
        description: str,
        now: datetime,
        evidence: dict[str, Any],
        value: float | None,
    ) -> Alert:
        from app.services.alert_normalize import AlertNormalizer, AlertSignal, compute_group_key
        from app.services.incident_intelligence import IncidentIntelligence

        external_key = self._external_key(slo, slo_alert.rule.value)
        signal = AlertSignal(
            source=AlertSource.sre,
            rule=alert_rule,
            title=title[:200],
            description=description,
            severity=severity,
            fingerprint=self._fingerprint(slo, slo_alert.rule.value),
            group_key=compute_group_key("sre", slo.id, slo_alert.rule.value),
            service_id=slo.service_id,
            external_key=external_key,
            detection_kind="slo_burn_rate" if alert_rule == AlertRule.slo_burn_rate else "slo_error_budget",
            value=value,
            evidence=evidence,
            labels={"slo": slo.name, "slo_id": str(slo.id), "rule": slo_alert.rule.value},
            occurred_at=now,
        )
        alert, created = AlertNormalizer(self.db).record(signal)
        slo_alert.linked_alert_id = alert.id
        if created:
            try:
                incident = IncidentIntelligence(self.db).on_alert(alert, created=True)
            except Exception:  # noqa: BLE001 - incident correlation must not block SLO evaluation
                incident = None
            if incident is not None:
                slo_alert.linked_incident_id = incident.id
        elif alert.incident_id is not None:
            slo_alert.linked_incident_id = alert.incident_id
        return alert

    def _resolve_linked_alert(self, slo: SLO, slo_alert: SLOAlert, note: str, now: datetime) -> None:
        from app.services.alert_normalize import AlertNormalizer

        AlertNormalizer(self.db).resolve_by_fingerprint(
            self._fingerprint(slo, slo_alert.rule.value), note, now=now
        )
        slo_alert.resolved_at = now

    def _sync_alerts(
        self,
        slo: SLO,
        now: datetime,
        comp: BudgetComputation,
        burn_results: list[dict[str, Any]],
        quality_status: DataQualityStatus,
        snapshot: SLOBudgetSnapshot,
    ) -> list[SLOAlert]:
        alerts: list[SLOAlert] = []
        data_insufficient = quality_status in engine.INSUFFICIENT_DATA_QUALITY
        for entry in burn_results:
            rule = entry["rule"]
            rule_name = rule["rule"]
            severity = AlertSeverity(rule["severity"])
            slo_alert = self._get_or_create_slo_alert(
                slo,
                SLOAlertRule(rule_name),
                severity,
                float(rule["threshold"]),
                int(entry["short_seconds"]),
                int(entry["long_seconds"]),
            )
            previous = slo_alert.status
            slo_alert.short_burn_rate = entry.get("short_burn_rate")
            slo_alert.long_burn_rate = entry.get("long_burn_rate")
            slo_alert.max_burn_rate = entry.get("max_burn_rate")
            slo_alert.threshold = float(rule["threshold"])
            slo_alert.last_evaluated_at = now
            if data_insufficient:
                target_status = SLOAlertStatus.suppressed
                reason = f"insufficient telemetry data ({quality_status.value})"
            elif entry.get("exceeded"):
                target_status = SLOAlertStatus.firing
                reason = f"short and long window burn rates exceed {rule['threshold']}x"
            elif entry.get("pending"):
                target_status = SLOAlertStatus.pending
                reason = f"short window burn rate exceeds {rule['threshold']}x; long window has not"
            elif previous in (SLOAlertStatus.firing, SLOAlertStatus.pending):
                target_status = SLOAlertStatus.resolved
                reason = "burn rate returned below the multi-window threshold"
            elif previous == SLOAlertStatus.suppressed:
                target_status = SLOAlertStatus.ok
                reason = "telemetry data quality recovered"
            elif previous == SLOAlertStatus.resolved:
                target_status = SLOAlertStatus.resolved
                reason = "burn rate remains below threshold"
            else:
                target_status = SLOAlertStatus.ok
                reason = "burn rate within budget"

            message = (
                f"{slo.name}: {rule_name} burn rate "
                f"short={slo_alert.short_burn_rate} long={slo_alert.long_burn_rate} "
                f"(threshold {rule['threshold']}x)"
            )
            slo_alert.message = message[:500]
            slo_alert.details = {
                "rule": rule_name,
                "description": rule.get("description", ""),
                "page": rule.get("page", False),
                "short_window_seconds": int(entry["short_seconds"]),
                "long_window_seconds": int(entry["long_seconds"]),
                "short_burn_rate": entry.get("short_burn_rate"),
                "long_burn_rate": entry.get("long_burn_rate"),
                "data_quality_status": quality_status.value,
            }
            changed = self._transition(
                slo_alert,
                new_status=target_status,
                now=now,
                reason=reason,
                burn_rate=entry.get("max_burn_rate"),
                details=slo_alert.details,
            )
            if target_status == SLOAlertStatus.firing:
                alert = self._emit_alert(
                    slo,
                    slo_alert,
                    alert_rule=AlertRule.slo_burn_rate,
                    severity=severity,
                    title=f"SLO {slo.name}: {rule_name.replace('_', ' ')}",
                    description=(
                        f"{message}. Target {slo.target_percent}% over {slo.window_days}d; "
                        f"recommended response: {'page on-call' if rule.get('page') else 'investigate and follow the runbook'}."
                    ),
                    now=now,
                    evidence={
                        "slo_id": str(slo.id),
                        "slo_name": slo.name,
                        "service_id": str(slo.service_id),
                        "rule": rule_name,
                        "threshold": float(rule["threshold"]),
                        "short_burn_rate": entry.get("short_burn_rate"),
                        "long_burn_rate": entry.get("long_burn_rate"),
                        "budget_remaining_percent": comp.budget_remaining_percent,
                        "data_quality_status": quality_status.value,
                    },
                    value=entry.get("max_burn_rate"),
                )
                if changed and alert.incident_id is not None:
                    slo_alert.linked_incident_id = alert.incident_id
            elif changed and previous in (SLOAlertStatus.firing, SLOAlertStatus.pending):
                self._resolve_linked_alert(
                    slo,
                    slo_alert,
                    f"Auto-resolved: {reason}.",
                    now,
                )
            alerts.append(slo_alert)

        budget_alert = self._get_or_create_slo_alert(
            slo, SLOAlertRule.budget_exhausted, AlertSeverity.critical, 0.0, None, None
        )
        previous = budget_alert.status
        budget_alert.last_evaluated_at = now
        budget_alert.short_burn_rate = comp.burn_rate
        budget_alert.long_burn_rate = comp.burn_rate
        budget_alert.max_burn_rate = comp.burn_rate
        if data_insufficient:
            budget_target = SLOAlertStatus.suppressed
            reason = f"insufficient telemetry data ({quality_status.value})"
        elif comp.status == ErrorBudgetStatus.exhausted:
            budget_target = SLOAlertStatus.firing
            reason = "error budget exhausted"
        elif previous == SLOAlertStatus.firing:
            budget_target = SLOAlertStatus.resolved
            reason = "error budget is no longer exhausted"
        elif previous == SLOAlertStatus.suppressed:
            budget_target = SLOAlertStatus.ok
            reason = "telemetry data quality recovered"
        else:
            budget_target = previous if previous == SLOAlertStatus.resolved else SLOAlertStatus.ok
            reason = "error budget available"
        budget_alert.message = (
            f"{slo.name}: error budget {comp.status.value} "
            f"({comp.budget_remaining_percent if comp.budget_remaining_percent is not None else 'n/a'}% remaining)"
        )[:500]
        budget_alert.details = {
            "status": comp.status.value,
            "budget_remaining_percent": comp.budget_remaining_percent,
            "budget_remaining_minutes": comp.budget_remaining_minutes,
            "burn_rate": comp.burn_rate,
            "data_quality_status": quality_status.value,
        }
        changed = self._transition(
            budget_alert,
            new_status=budget_target,
            now=now,
            reason=reason,
            burn_rate=comp.burn_rate,
            details=budget_alert.details,
        )
        if budget_target == SLOAlertStatus.firing:
            alert = self._emit_alert(
                slo,
                budget_alert,
                alert_rule=AlertRule.error_budget_exhausted,
                severity=AlertSeverity.critical,
                title=f"SLO {slo.name}: error budget exhausted",
                description=(
                    f"{budget_alert.message}. SLI {comp.sli_percent}% against target "
                    f"{slo.target_percent}% over {slo.window_days}d."
                ),
                now=now,
                evidence={
                    "slo_id": str(slo.id),
                    "slo_name": slo.name,
                    "service_id": str(slo.service_id),
                    "sli_percent": comp.sli_percent,
                    "target_percent": slo.target_percent,
                    "burn_rate": comp.burn_rate,
                    "budget_consumed_minutes": comp.budget_consumed_minutes,
                    "budget_total_minutes": comp.budget_total_minutes,
                },
                value=comp.burn_rate,
            )
            if changed and alert.incident_id is not None:
                budget_alert.linked_incident_id = alert.incident_id
        elif changed and previous == SLOAlertStatus.firing:
            self._resolve_linked_alert(
                slo,
                budget_alert,
                f"Auto-resolved: {reason}.",
                now,
            )
        alerts.append(budget_alert)
        return alerts

    # --------------------------------------------------- incident linkage
    def _impact_for_interval(self, slo: SLO, start: datetime, end: datetime) -> dict[str, Any]:
        start = ensure_aware(start)
        end = ensure_aware(end)
        if end < start:
            end = start
        gather = self._gather(slo, start, end)
        allowed = engine.allowed_bad_ratio(slo.target_percent)
        duration_minutes = max(0.0, (end - start).total_seconds() / 60.0)
        if gather.counts.total > 0:
            bad_ratio = gather.counts.bad / gather.counts.total
            burn_rate = bad_ratio / allowed if allowed > 0 else None
            sli = (gather.counts.good / gather.counts.total) * 100.0
            budget_minutes = duration_minutes * (burn_rate or 0.0)
        else:
            bad_ratio = None
            burn_rate = None
            sli = None
            budget_minutes = 0.0
        return {
            "gather": gather,
            "duration_minutes": duration_minutes,
            "burn_rate": round(burn_rate, 6) if burn_rate is not None else None,
            "sli_percent": round(sli, 6) if sli is not None else None,
            "budget_minutes": round(budget_minutes, 4),
            "evidence_sufficient": gather.counts.bad > 0,
        }

    def _latest_snapshot_for(self, slo_id: uuid.UUID, before: datetime | None = None) -> SLOBudgetSnapshot | None:
        stmt = select(SLOBudgetSnapshot).where(SLOBudgetSnapshot.slo_id == slo_id)
        if before is not None:
            stmt = stmt.where(SLOBudgetSnapshot.as_of <= before)
        stmt = stmt.order_by(SLOBudgetSnapshot.as_of.desc()).limit(1)
        return self.db.scalars(stmt).first()

    def on_incident_opened(self, incident: Incident) -> list[SLOIncidentLink]:
        if incident.service_id is None:
            return []
        slos = list(
            self.db.scalars(
                select(SLO).where(SLO.service_id == incident.service_id, SLO.is_active.is_(True))
            ).all()
        )
        if not slos:
            return []
        now = utcnow()
        start = ensure_aware(incident.created_at) or now
        links: list[SLOIncidentLink] = []
        for slo in slos:
            existing = self.db.scalars(
                select(SLOIncidentLink).where(
                    SLOIncidentLink.slo_id == slo.id,
                    SLOIncidentLink.incident_id == incident.id,
                )
            ).first()
            if existing is not None:
                links.append(existing)
                continue
            impact = self._impact_for_interval(slo, start, now)
            snapshot = self._latest_snapshot_for(slo.id) or self.evaluate_slo(slo, as_of=now, persist=False)["snapshot"]
            remaining = snapshot.budget_remaining_percent if snapshot is not None else slo.last_budget_remaining_percent
            potential = snapshot.budget_remaining_minutes if snapshot is not None else None
            status = snapshot.status if snapshot is not None else slo.last_status
            threatens = False
            reason = "Budget impact is currently within the remaining error budget."
            if status == ErrorBudgetStatus.exhausted:
                threatens = True
                reason = "SLO error budget is already exhausted."
            elif remaining is not None and remaining <= engine.CRITICAL_REMAINING_PERCENT:
                threatens = True
                reason = f"Only {remaining:.2f}% of the error budget remains (critical threshold {engine.CRITICAL_REMAINING_PERCENT}%)."
            elif remaining is not None and remaining <= engine.WARNING_REMAINING_PERCENT:
                threatens = True
                reason = f"Only {remaining:.2f}% of the error budget remains (warning threshold {engine.WARNING_REMAINING_PERCENT}%)."
            elif potential is not None and impact["budget_minutes"] >= potential and impact["budget_minutes"] > 0:
                threatens = True
                reason = "Estimated incident burn exceeds the remaining error budget."
            link = SLOIncidentLink(
                slo_id=slo.id,
                incident_id=incident.id,
                status=IncidentSLOImpactStatus.open,
                evidence_sufficient=impact["evidence_sufficient"],
                link_basis="same_service_bad_events" if impact["evidence_sufficient"] else "same_service_time_overlap",
                causal_claim="correlation_only",
                impact_started_at=start,
                impact_ended_at=ensure_aware(incident.resolved_at),
                impact_minutes=round(impact["duration_minutes"], 4),
                total_events=impact["gather"].counts.total,
                good_events=impact["gather"].counts.good,
                bad_events=impact["gather"].counts.bad,
                sli_percent=impact["sli_percent"],
                estimated_budget_minutes=impact["budget_minutes"],
                potential_budget_minutes=potential,
                peak_burn_rate=impact["burn_rate"],
                threatens_objective=threatens,
                threat_reason=reason[:255],
                notes=(
                    "Link is based on same-service time overlap"
                    + (" and observed bad events." if impact["evidence_sufficient"] else "; no bad telemetry observed yet.")
                ),
            )
            self.db.add(link)
            self.db.flush()
            links.append(link)
            slo_alert = self.db.scalars(
                select(SLOAlert).where(SLOAlert.slo_id == slo.id, SLOAlert.linked_incident_id == incident.id)
            ).first()
            if slo_alert is not None:
                slo_alert.details = {**slo_alert.details, "linked_incident_id": str(incident.id)}
        return links

    def on_incident_resolved(self, incident: Incident) -> list[SLOIncidentLink]:
        links = list(
            self.db.scalars(
                select(SLOIncidentLink).where(SLOIncidentLink.incident_id == incident.id)
            ).all()
        )
        if not links:
            return []
        end = ensure_aware(incident.resolved_at) or utcnow()
        for link in links:
            slo = self.db.get(SLO, link.slo_id)
            if slo is None:
                continue
            impact = self._impact_for_interval(slo, link.impact_started_at, end)
            snapshot = self._latest_snapshot_for(slo.id) or self.evaluate_slo(slo, as_of=end, persist=False)["snapshot"]
            budget_total = snapshot.budget_total_minutes if snapshot is not None else None
            link.status = IncidentSLOImpactStatus.resolved
            link.impact_ended_at = end
            link.impact_minutes = round(impact["duration_minutes"], 4)
            link.total_events = impact["gather"].counts.total
            link.good_events = impact["gather"].counts.good
            link.bad_events = impact["gather"].counts.bad
            link.sli_percent = impact["sli_percent"]
            link.actual_budget_minutes = impact["budget_minutes"]
            link.peak_burn_rate = impact["burn_rate"]
            link.evidence_sufficient = impact["evidence_sufficient"]
            link.link_basis = "same_service_bad_events" if impact["evidence_sufficient"] else "same_service_time_overlap"
            if budget_total:
                link.budget_impact_percent = round((impact["budget_minutes"] / budget_total) * 100.0, 6)
            link.actual_impact_recorded_at = utcnow()
            if impact["evidence_sufficient"] and link.bad_events > 0:
                link.notes = (
                    "Resolved impact uses observed bad events during the incident interval; "
                    "association with the incident remains correlational."
                )
            else:
                link.notes = "Resolved incident interval contained no bad events for this SLO; no budget impact recorded."
        self.db.flush()
        return links

    def slo_context_for_incident(self, incident: Incident) -> dict[str, Any]:
        links = list(
            self.db.scalars(
                select(SLOIncidentLink).where(SLOIncidentLink.incident_id == incident.id)
            ).all()
        )
        entries = []
        for link in links:
            slo = self.db.get(SLO, link.slo_id)
            if slo is None:
                continue
            entries.append(
                {
                    "slo_id": str(slo.id),
                    "slo_name": slo.name,
                    "service_id": str(slo.service_id),
                    "sli_type": slo.sli_type.value,
                    "target_percent": slo.target_percent,
                    "window_days": slo.window_days,
                    "status": link.status.value,
                    "evidence_sufficient": link.evidence_sufficient,
                    "link_basis": link.link_basis,
                    "causal_claim": link.causal_claim,
                    "impact_minutes": link.impact_minutes,
                    "bad_events": link.bad_events,
                    "total_events": link.total_events,
                    "sli_percent": link.sli_percent,
                    "estimated_budget_minutes": link.estimated_budget_minutes,
                    "actual_budget_minutes": link.actual_budget_minutes,
                    "potential_budget_minutes": link.potential_budget_minutes,
                    "budget_impact_percent": link.budget_impact_percent,
                    "peak_burn_rate": link.peak_burn_rate,
                    "threatens_objective": link.threatens_objective,
                    "threat_reason": link.threat_reason,
                }
            )
        return {
            "linked_slos": entries,
            "note": (
                "Incident-to-SLO links are based on same-service time overlap and observed telemetry; "
                "they are correlational, not causal proof."
            ),
        }

    # -------------------------------------------------------- read models
    def latest_snapshot(self, slo_id: uuid.UUID) -> SLOBudgetSnapshot | None:
        return self._latest_snapshot_for(slo_id)

    def snapshots(self, slo_id: uuid.UUID, limit: int = 200) -> list[SLOBudgetSnapshot]:
        self.get_slo(slo_id)
        stmt = (
            select(SLOBudgetSnapshot)
            .where(SLOBudgetSnapshot.slo_id == slo_id)
            .order_by(SLOBudgetSnapshot.as_of.desc())
            .limit(limit)
        )
        return list(self.db.scalars(stmt).all())

    def burn_history(
        self, slo_id: uuid.UUID, *, rule: str | None = None, window_seconds: int | None = None, limit: int = 200
    ) -> list[BurnRateSample]:
        self.get_slo(slo_id)
        conditions = [BurnRateSample.slo_id == slo_id]
        if rule:
            conditions.append(BurnRateSample.rule == rule)
        if window_seconds:
            conditions.append(BurnRateSample.window_seconds == window_seconds)
        stmt = (
            select(BurnRateSample)
            .where(*conditions)
            .order_by(BurnRateSample.observed_at.desc(), BurnRateSample.rule.asc())
            .limit(limit)
        )
        return list(self.db.scalars(stmt).all())

    def alert_history(self, slo_id: uuid.UUID, limit: int = 100) -> list[SLOAlertTransition]:
        self.get_slo(slo_id)
        stmt = (
            select(SLOAlertTransition)
            .where(SLOAlertTransition.slo_id == slo_id)
            .order_by(SLOAlertTransition.observed_at.desc())
            .limit(limit)
        )
        return list(self.db.scalars(stmt).all())

    def slo_alerts(self, slo_id: uuid.UUID) -> list[SLOAlert]:
        self.get_slo(slo_id)
        return list(self.db.scalars(select(SLOAlert).where(SLOAlert.slo_id == slo_id)).all())

    def incident_links(self, slo_id: uuid.UUID) -> list[tuple[SLOIncidentLink, Incident]]:
        self.get_slo(slo_id)
        stmt = (
            select(SLOIncidentLink, Incident)
            .join(Incident, Incident.id == SLOIncidentLink.incident_id)
            .where(SLOIncidentLink.slo_id == slo_id)
            .order_by(SLOIncidentLink.impact_started_at.desc())
        )
        return [(link, incident) for link, incident in self.db.execute(stmt).all()]

    def recommendations(self, slo: SLO, snapshot: SLOBudgetSnapshot | None = None) -> list[dict[str, Any]]:
        snapshot = snapshot or self._latest_snapshot_for(slo.id)
        recs: list[dict[str, Any]] = []

        def add(code: str, severity: str, message: str, rationale: str):
            recs.append(
                {
                    "code": code,
                    "severity": severity,
                    "message": message,
                    "rationale": rationale,
                    "advisory": True,
                    "requires_approval": True,
                }
            )

        if snapshot is None:
            add(
                "evaluate_slo",
                "info",
                "Evaluate this SLO to establish a current error-budget baseline.",
                "No stored budget snapshot exists yet.",
            )
            return recs
        status = snapshot.status
        if status == ErrorBudgetStatus.insufficient_data:
            add(
                "repair_telemetry",
                "high",
                f"Fix telemetry quality ({snapshot.data_quality_status.value}) before trusting this SLO.",
                str(snapshot.data_quality.get("reason", "No valid telemetry in the evaluation window.")),
            )
        if status in (ErrorBudgetStatus.exhausted, ErrorBudgetStatus.critical):
            add(
                "prioritize_reliability",
                "critical" if status == ErrorBudgetStatus.exhausted else "high",
                "Prioritize reliability work: freeze non-essential releases until the error budget recovers.",
                f"Error budget is {status.value} with "
                f"{snapshot.budget_remaining_percent if snapshot.budget_remaining_percent is not None else 'n/a'}% remaining.",
            )
            add(
                "incident_review",
                "high",
                "Review recent linked incidents and verify the contributing failure modes.",
                "Budget is critically consumed; incident impact is attached as correlation evidence, not proof of cause.",
            )
        if snapshot.burn_classification == "rapid":
            add(
                "page_and_mitigate",
                "critical",
                "Investigate the active fast burn now and mitigate the dominant error source.",
                f"Burn rate is {snapshot.burn_rate}x of the sustainable error rate (rapid classification).",
            )
        elif snapshot.burn_classification == "sustained":
            add(
                "investigate_sustained_burn",
                "high",
                "Investigate sustained burn and schedule a reliability hardening change.",
                f"Burn rate is {snapshot.burn_rate}x (sustained classification).",
            )
        if snapshot.data_quality_status == DataQualityStatus.partial:
            add(
                "repair_partial_telemetry",
                "medium",
                "Repair partial telemetry coverage for this SLI.",
                str(snapshot.data_quality.get("reason", "Telemetry coverage is incomplete.")),
            )
        if slo.sli_type == SLIType.latency and status in (
            ErrorBudgetStatus.warning,
            ErrorBudgetStatus.critical,
            ErrorBudgetStatus.exhausted,
        ):
            add(
                "review_latency_dependencies",
                "medium",
                "Review slow dependencies and latency thresholds with the owning team.",
                "Latency SLI is consuming error budget; confirm the latency threshold still reflects user experience.",
            )
        if status == ErrorBudgetStatus.healthy and (snapshot.budget_remaining_percent or 0) >= 50:
            add(
                "maintain_cadence",
                "info",
                "Continue the current release cadence; no reliability freeze needed.",
                "Error budget is healthy with at least half remaining.",
            )
        return recs

    def detail(self, slo: SLO) -> dict[str, Any]:
        snapshot = self._latest_snapshot_for(slo.id)
        return {
            "slo": slo,
            "latest_snapshot": snapshot,
            "recommendations": self.recommendations(slo, snapshot),
            "alerts": self.slo_alerts(slo.id),
            "incidents": self.incident_links(slo.id),
        }

    def overview(self) -> dict[str, Any]:
        slos = list(self.db.scalars(select(SLO).where(SLO.is_active.is_(True)).order_by(SLO.name.asc())).all())
        by_status: dict[str, int] = {status.value: 0 for status in ErrorBudgetStatus}
        latest_snapshots: list[tuple[SLO, SLOBudgetSnapshot | None]] = []
        for slo in slos:
            by_status[slo.last_status.value if slo.last_status else ErrorBudgetStatus.insufficient_data.value] += 1
            latest_snapshots.append((slo, self._latest_snapshot_for(slo.id)))
        firing_alerts = list(
            self.db.scalars(
                select(SLOAlert).where(SLOAlert.status.in_([SLOAlertStatus.firing, SLOAlertStatus.pending]))
            ).all()
        )
        recent_violations = [
            (slo, snap)
            for slo, snap in latest_snapshots
            if snap is not None and snap.status in (ErrorBudgetStatus.critical, ErrorBudgetStatus.exhausted)
        ]
        return {
            "totals": {
                "active_slos": len(slos),
                "healthy": by_status[ErrorBudgetStatus.healthy.value],
                "warning": by_status[ErrorBudgetStatus.warning.value],
                "critical": by_status[ErrorBudgetStatus.critical.value],
                "exhausted": by_status[ErrorBudgetStatus.exhausted.value],
                "insufficient_data": by_status[ErrorBudgetStatus.insufficient_data.value],
                "firing_alerts": sum(1 for alert in firing_alerts if alert.status == SLOAlertStatus.firing),
                "pending_alerts": sum(1 for alert in firing_alerts if alert.status == SLOAlertStatus.pending),
            },
            "by_status": by_status,
            "slos_at_risk": [
                {"slo": slo, "snapshot": snap}
                for slo, snap in recent_violations
            ]
            + [
                {"slo": slo, "snapshot": snap}
                for slo, snap in latest_snapshots
                if snap is not None and snap.status == ErrorBudgetStatus.warning
                and not any(s.id == slo.id for s, _ in recent_violations)
            ],
            "alerts": firing_alerts,
            "incident_impacts": self.incident_impacts(limit=20),
        }

    def violations(self, limit: int = 50) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        slos = list(self.db.scalars(select(SLO).where(SLO.is_active.is_(True))).all())
        for slo in slos:
            snap = self._latest_snapshot_for(slo.id)
            if snap is not None and snap.status in (ErrorBudgetStatus.critical, ErrorBudgetStatus.exhausted):
                items.append(
                    {
                        "kind": "budget_violation",
                        "slo": slo,
                        "snapshot": snap,
                        "occurred_at": snap.as_of,
                        "message": f"{slo.name}: error budget {snap.status.value}",
                    }
                )
        transitions = list(
            self.db.scalars(
                select(SLOAlertTransition)
                .where(SLOAlertTransition.to_status == SLOAlertStatus.firing.value)
                .order_by(SLOAlertTransition.observed_at.desc())
                .limit(limit)
            ).all()
        )
        transition_alert_ids = {t.alert_id for t in transitions[:limit]}
        alerts = {
            alert.id: alert
            for alert in self.db.scalars(select(SLOAlert).where(SLOAlert.id.in_(transition_alert_ids))).all()
        } if transition_alert_ids else {}
        for transition in transitions[:limit]:
            alert = alerts.get(transition.alert_id)
            if alert is None:
                continue
            slo = self.db.get(SLO, alert.slo_id)
            if slo is None:
                continue
            items.append(
                {
                    "kind": "burn_rate_alert",
                    "slo": slo,
                    "alert": alert,
                    "transition": transition,
                    "occurred_at": transition.observed_at,
                    "message": transition.reason or alert.message,
                }
            )
        items.sort(key=lambda item: ensure_aware(item["occurred_at"]), reverse=True)
        return items[:limit]

    def services_at_risk(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.db.execute(
            select(SLO, Service.name)
            .join(Service, Service.id == SLO.service_id)
            .where(SLO.is_active.is_(True))
        ).all()
        services: dict[uuid.UUID, dict[str, Any]] = {}
        for slo, service_name in rows:
            snap = self._latest_snapshot_for(slo.id)
            entry = services.setdefault(
                slo.service_id,
                {
                    "service_id": slo.service_id,
                    "service_name": service_name,
                    "slo_count": 0,
                    "worst_status": ErrorBudgetStatus.healthy.value,
                    "remaining_percent_min": None,
                    "at_risk_slos": [],
                },
            )
            entry["slo_count"] += 1
            if snap is None:
                continue
            if entry["remaining_percent_min"] is None or (
                snap.budget_remaining_percent is not None
                and snap.budget_remaining_percent < entry["remaining_percent_min"]
            ):
                entry["remaining_percent_min"] = snap.budget_remaining_percent
            rank = {
                ErrorBudgetStatus.healthy: 0,
                ErrorBudgetStatus.warning: 1,
                ErrorBudgetStatus.insufficient_data: 1,
                ErrorBudgetStatus.critical: 2,
                ErrorBudgetStatus.exhausted: 3,
            }
            current_rank = rank.get(ErrorBudgetStatus(entry["worst_status"]), 0)
            if rank.get(snap.status, 0) > current_rank:
                entry["worst_status"] = snap.status.value
            if snap.status in (
                ErrorBudgetStatus.warning,
                ErrorBudgetStatus.critical,
                ErrorBudgetStatus.exhausted,
                ErrorBudgetStatus.insufficient_data,
            ):
                entry["at_risk_slos"].append(
                    {
                        "slo_id": slo.id,
                        "name": slo.name,
                        "status": snap.status.value,
                        "remaining_percent": snap.budget_remaining_percent,
                    }
                )
        at_risk = [entry for entry in services.values() if entry["at_risk_slos"]]
        order = {"exhausted": 0, "critical": 1, "warning": 2, "insufficient_data": 3}
        at_risk.sort(key=lambda entry: (order.get(entry["worst_status"], 9), entry["service_name"]))
        return at_risk[:limit]

    def incident_impacts(self, limit: int = 100) -> list[dict[str, Any]]:
        stmt = (
            select(SLOIncidentLink, Incident, SLO)
            .join(Incident, Incident.id == SLOIncidentLink.incident_id)
            .join(SLO, SLO.id == SLOIncidentLink.slo_id)
            .order_by(SLOIncidentLink.impact_started_at.desc())
            .limit(limit)
        )
        return [
            {"link": link, "incident": incident, "slo": slo}
            for link, incident, slo in self.db.execute(stmt).all()
        ]

    # ----------------------------------------------------------- reporting
    def recalculate(
        self, slo_id: uuid.UUID, start: datetime, end: datetime, step_hours: int = 1
    ) -> list[SLOBudgetSnapshot]:
        slo = self.get_slo(slo_id)
        start = ensure_aware(start)
        end = ensure_aware(end)
        if end <= start:
            raise BadRequestError("end must be after start")
        step = timedelta(hours=max(1, step_hours))
        if (end - start) / step > 2000:
            raise BadRequestError("Recalculation range is too large; use at least 1 hour steps within 2000 points")
        snapshots: list[SLOBudgetSnapshot] = []
        cursor = start
        while cursor <= end:
            result = self.evaluate_slo(slo, as_of=cursor, persist=True, evaluate_alerts=False, commit=False)
            snapshots.append(result["snapshot"])
            cursor += step
        self.db.commit()
        return snapshots

    def generate_report(
        self,
        *,
        report_type: ReliabilityReportType,
        period_start: datetime,
        period_end: datetime,
        service_id: uuid.UUID | None = None,
        title: str | None = None,
        actor_id: uuid.UUID | None = None,
    ) -> ReliabilityReport:
        period_start = ensure_aware(period_start)
        period_end = ensure_aware(period_end)
        if period_end <= period_start:
            raise BadRequestError("period_end must be after period_start")
        if service_id is not None and self.db.get(Service, service_id) is None:
            raise NotFoundError("Service not found")
        slo_stmt = select(SLO)
        if service_id is not None:
            slo_stmt = slo_stmt.where(SLO.service_id == service_id)
        slos = list(self.db.scalars(slo_stmt.order_by(SLO.name.asc())).all())
        snap_stmt = (
            select(SLOBudgetSnapshot)
            .where(
                SLOBudgetSnapshot.as_of >= period_start,
                SLOBudgetSnapshot.as_of <= period_end,
            )
            .order_by(SLOBudgetSnapshot.as_of.asc())
        )
        if service_id is not None:
            snap_stmt = snap_stmt.where(SLOBudgetSnapshot.slo_id.in_([slo.id for slo in slos]))
        snapshots = list(self.db.scalars(snap_stmt).all())
        by_slo: dict[uuid.UUID, list[SLOBudgetSnapshot]] = {}
        for snap in snapshots:
            by_slo.setdefault(snap.slo_id, []).append(snap)

        parameters = {
            "report_type": report_type.value,
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
            "service_id": str(service_id) if service_id else None,
            "evaluated_at": period_end.isoformat(),
        }
        slo_summaries: list[dict[str, Any]] = []
        for slo in slos:
            snaps = by_slo.get(slo.id, [])
            if not snaps and report_type not in (ReliabilityReportType.weekly, ReliabilityReportType.monthly):
                continue
            latest = snaps[-1] if snaps else None
            remaining_values = [s.budget_remaining_percent for s in snaps if s.budget_remaining_percent is not None]
            sli_values = [s.sli_percent for s in snaps if s.sli_percent is not None]
            slo_summaries.append(
                {
                    "slo_id": str(slo.id),
                    "name": slo.name,
                    "service_id": str(slo.service_id),
                    "sli_type": slo.sli_type.value,
                    "target_percent": slo.target_percent,
                    "evaluation_count": len(snaps),
                    "latest_status": latest.status.value if latest else (slo.last_status.value if slo.last_status else None),
                    "latest_sli_percent": latest.sli_percent if latest else None,
                    "latest_budget_remaining_percent": latest.budget_remaining_percent if latest else None,
                    "min_budget_remaining_percent": min(remaining_values) if remaining_values else None,
                    "avg_sli_percent": round(sum(sli_values) / len(sli_values), 6) if sli_values else None,
                    "violations": sum(
                        1 for s in snaps if s.status in (ErrorBudgetStatus.critical, ErrorBudgetStatus.exhausted)
                    ),
                    "insufficient_data_points": sum(
                        1 for s in snaps if s.status == ErrorBudgetStatus.insufficient_data
                    ),
                }
            )

        content: dict[str, Any] = {"slos": slo_summaries}
        if report_type in (ReliabilityReportType.weekly, ReliabilityReportType.monthly):
            content["period_days"] = round((period_end - period_start).total_seconds() / 86400.0, 3)
            content["violations_total"] = sum(item["violations"] for item in slo_summaries)
            content["slos_with_insufficient_data"] = sum(
                1 for item in slo_summaries if item["insufficient_data_points"] > 0
            )
        elif report_type == ReliabilityReportType.budget_consumption:
            content["slos"] = sorted(
                slo_summaries,
                key=lambda item: (
                    item["latest_budget_remaining_percent"]
                    if item["latest_budget_remaining_percent"] is not None
                    else 101.0
                ),
            )
        elif report_type == ReliabilityReportType.service_comparison:
            services: dict[str, dict[str, Any]] = {}
            for item in slo_summaries:
                entry = services.setdefault(
                    item["service_id"],
                    {
                        "service_id": item["service_id"],
                        "slo_count": 0,
                        "healthy": 0,
                        "at_risk": 0,
                        "avg_budget_remaining_percent": [],
                        "violations": 0,
                    },
                )
                entry["slo_count"] += 1
                entry["violations"] += item["violations"]
                if item["latest_status"] == ErrorBudgetStatus.healthy.value:
                    entry["healthy"] += 1
                elif item["latest_status"] in (
                    ErrorBudgetStatus.warning.value,
                    ErrorBudgetStatus.critical.value,
                    ErrorBudgetStatus.exhausted.value,
                ):
                    entry["at_risk"] += 1
                if item["latest_budget_remaining_percent"] is not None:
                    entry["avg_budget_remaining_percent"].append(item["latest_budget_remaining_percent"])
            comparisons = []
            for entry in services.values():
                values = entry.pop("avg_budget_remaining_percent")
                entry["avg_budget_remaining_percent"] = round(sum(values) / len(values), 6) if values else None
                comparisons.append(entry)
            comparisons.sort(key=lambda item: (item["healthy"], -item["at_risk"], item["service_id"]))
            content["services"] = comparisons
        elif report_type == ReliabilityReportType.incident_impact:
            stmt = (
                select(SLOIncidentLink, Incident, SLO)
                .join(Incident, Incident.id == SLOIncidentLink.incident_id)
                .join(SLO, SLO.id == SLOIncidentLink.slo_id)
                .where(SLOIncidentLink.impact_started_at <= period_end)
                .where((SLOIncidentLink.impact_ended_at.is_(None)) | (SLOIncidentLink.impact_ended_at >= period_start))
            )
            if service_id is not None:
                stmt = stmt.where(SLO.service_id == service_id)
            impacts = []
            for link, incident, slo in self.db.execute(stmt.order_by(SLOIncidentLink.impact_started_at.asc())).all():
                impacts.append(
                    {
                        "incident_id": str(incident.id),
                        "incident_reference": incident.reference,
                        "incident_title": incident.title,
                        "slo_id": str(slo.id),
                        "slo_name": slo.name,
                        "status": link.status.value,
                        "evidence_sufficient": link.evidence_sufficient,
                        "link_basis": link.link_basis,
                        "causal_claim": link.causal_claim,
                        "impact_started_at": link.impact_started_at.isoformat(),
                        "impact_ended_at": link.impact_ended_at.isoformat() if link.impact_ended_at else None,
                        "estimated_budget_minutes": link.estimated_budget_minutes,
                        "actual_budget_minutes": link.actual_budget_minutes,
                        "budget_impact_percent": link.budget_impact_percent,
                        "threatens_objective": link.threatens_objective,
                        "threat_reason": link.threat_reason,
                    }
                )
            content["incidents"] = impacts
        elif report_type == ReliabilityReportType.reliability_trend:
            buckets: dict[str, list[SLOBudgetSnapshot]] = {}
            for snap in snapshots:
                key = ensure_aware(snap.as_of).date().isoformat()
                buckets.setdefault(key, []).append(snap)
            trend = []
            for day in sorted(buckets):
                day_snaps = buckets[day]
                sli_values = [s.sli_percent for s in day_snaps if s.sli_percent is not None]
                remaining_values = [
                    s.budget_remaining_percent for s in day_snaps if s.budget_remaining_percent is not None
                ]
                trend.append(
                    {
                        "date": day,
                        "evaluations": len(day_snaps),
                        "avg_sli_percent": round(sum(sli_values) / len(sli_values), 6) if sli_values else None,
                        "avg_budget_remaining_percent": round(sum(remaining_values) / len(remaining_values), 6)
                        if remaining_values
                        else None,
                        "status_counts": {
                            status.value: sum(1 for s in day_snaps if s.status == status)
                            for status in ErrorBudgetStatus
                        },
                    }
                )
            content["trend"] = trend

        summary = {
            "slo_count": len(slo_summaries),
            "at_risk_slos": sum(
                1
                for item in slo_summaries
                if item["latest_status"] in ("warning", "critical", "exhausted", "insufficient_data")
            ),
            "violations": sum(item["violations"] for item in slo_summaries),
            "generated_for": period_end.isoformat(),
        }
        default_titles = {
            ReliabilityReportType.weekly: "Weekly reliability report",
            ReliabilityReportType.monthly: "Monthly reliability report",
            ReliabilityReportType.budget_consumption: "Error budget consumption report",
            ReliabilityReportType.service_comparison: "Service reliability comparison",
            ReliabilityReportType.incident_impact: "Incident-to-SLO impact report",
            ReliabilityReportType.reliability_trend: "Reliability trend report",
        }
        report = ReliabilityReport(
            title=(title or default_titles[report_type])[:160],
            report_type=report_type,
            period_start=period_start,
            period_end=period_end,
            service_id=service_id,
            parameters=parameters,
            summary=summary,
            content=content,
            generated_by=actor_id,
            generated_at=period_end,
        )
        self.db.add(report)
        self.db.commit()
        self.db.refresh(report)
        return report

    def list_reports(
        self, *, report_type: ReliabilityReportType | None = None, service_id: uuid.UUID | None = None,
        limit: int = 50, offset: int = 0,
    ) -> tuple[list[ReliabilityReport], int]:
        conditions = []
        if report_type is not None:
            conditions.append(ReliabilityReport.report_type == report_type)
        if service_id is not None:
            conditions.append(ReliabilityReport.service_id == service_id)
        total = self.db.scalar(select(func.count()).select_from(ReliabilityReport).where(*conditions)) or 0
        stmt = (
            select(ReliabilityReport)
            .where(*conditions)
            .order_by(ReliabilityReport.generated_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(self.db.scalars(stmt).all()), total

    def get_report(self, report_id: uuid.UUID) -> ReliabilityReport:
        report = self.db.get(ReliabilityReport, report_id)
        if report is None:
            raise NotFoundError("Reliability report not found")
        return report

    # --------------------------------------------------------- scheduling
    def due_slos(self, now: datetime | None = None, limit: int = 100) -> list[SLO]:
        now = ensure_aware(now) or utcnow()
        active = self.db.scalars(
            select(SLO).where(SLO.is_active.is_(True)).order_by(SLO.created_at.asc(), SLO.id.asc())
        ).all()
        due = []
        for slo in active:
            if slo.last_evaluated_at is None:
                due.append(slo)
                continue
            elapsed = (now - ensure_aware(slo.last_evaluated_at)).total_seconds()
            if elapsed >= slo.evaluation_interval_seconds:
                due.append(slo)
        return due[: max(int(limit), 0)]

    def run_scheduled_evaluation(self, now: datetime | None = None) -> int:
        now = ensure_aware(now) or utcnow()
        due = self.due_slos(now)
        for slo in due:
            self.evaluate_slo(slo, as_of=now, persist=True, evaluate_alerts=True, commit=False)
        if due:
            self.db.commit()
        return len(due)
