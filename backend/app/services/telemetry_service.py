"""Real infrastructure telemetry collection.

The collector pulls instant PromQL results from Prometheus for every enabled target,
stores the values it actually received, derives target status from those values, runs
service health probes (or mirrors a linked target), and feeds the results into the
existing alert engine. Missing data is reported as ``unknown`` and never replaced with a
made-up value.
"""

from __future__ import annotations

import asyncio
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError, UnprocessableError
from app.integrations.probes import ProbeResult, probe_http
from app.integrations.prometheus import (
    PrometheusClient,
    PrometheusTelemetryProvider,
    PromTarget,
    TargetMetrics,
    TelemetryUnavailable,
    build_client,
)
from app.models.enums import (
    AlertSource,
    MonitoringSource,
    ServiceStatus,
    TargetKind,
    TargetStatus,
)
from app.models.monitoring import ServiceCheck, TelemetrySetting, TelemetryTarget
from app.models.service import Service
from app.repositories.alerts import AlertRepository
from app.repositories.telemetry import TelemetryRepository
from app.schemas.monitoring import MonitoringSettingsRead
from app.schemas.telemetry import (
    METRIC_UNITS,
    CollectionResult,
    InfraTargetCreate,
    InfraTargetDetail,
    InfraTargetRead,
    InfraTargetUpdate,
    MetricPoint,
    MetricSeries,
    NetworkRates,
    TargetStatusCounts,
    TelemetryOverview,
    TelemetrySettingsRead,
    TelemetrySettingsUpdate,
    TelemetryStatus,
    TelemetryThresholds,
)
from app.services.alert_engine import AlertEngine, SimulatedCheck


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class CollectorRuntime:
    loop_running: bool = False
    last_error: str | None = None


RUNTIME = CollectorRuntime()
_collect_lock = threading.Lock()

MAX_SERIES_POINTS = 240
MAX_ERRORS_REPORTED = 10


@dataclass
class CheckOutcome:
    check: ServiceCheck
    status_changed: bool = False
    previous_status: ServiceStatus | None = None
    alerts_created: int = 0
    alerts_resolved: int = 0
    incidents_created: int = 0


@dataclass
class _RunCounters:
    targets_checked: int = 0
    targets_unreachable: int = 0
    samples_written: int = 0
    services_checked: int = 0
    status_changes: int = 0
    alerts_created: int = 0
    alerts_resolved: int = 0
    incidents_created: int = 0
    errors: list[str] = field(default_factory=list)

    def add_error(self, message: str) -> None:
        if message and message not in self.errors and len(self.errors) < MAX_ERRORS_REPORTED:
            self.errors.append(message)


# ---- threshold rules (pure functions, unit-tested) ---------------------------------


def evaluate_host_target(metrics: dict[str, float], cfg: Settings) -> tuple[TargetStatus, str, dict[str, float]]:
    """Return (status, message, metrics-to-store) for a host target."""

    if "up" not in metrics:
        return TargetStatus.unknown, "No telemetry returned by Prometheus", {}
    if metrics["up"] < 1:
        return TargetStatus.down, "Host target is unreachable (Prometheus up=0)", {}
    breaches: list[str] = []
    cpu = metrics.get("cpu_usage_percent")
    memory = metrics.get("memory_usage_percent")
    disk = metrics.get("disk_usage_percent")
    if cpu is not None and cpu >= cfg.telemetry_cpu_degraded_percent:
        breaches.append(f"CPU {cpu:.1f}% ≥ {cfg.telemetry_cpu_degraded_percent:g}%")
    if memory is not None and memory >= cfg.telemetry_memory_degraded_percent:
        breaches.append(f"memory {memory:.1f}% ≥ {cfg.telemetry_memory_degraded_percent:g}%")
    if disk is not None and disk >= cfg.telemetry_disk_degraded_percent:
        breaches.append(f"disk {disk:.1f}% ≥ {cfg.telemetry_disk_degraded_percent:g}%")
    stored = {key: value for key, value in metrics.items() if key != "up"}
    if cpu is None and memory is None and disk is None:
        return (
            TargetStatus.unknown,
            "Host responds to scrapes but Prometheus returned no CPU, memory or disk metrics",
            stored,
        )
    if breaches:
        return TargetStatus.degraded, "Threshold exceeded: " + ", ".join(breaches), stored
    return TargetStatus.healthy, "Host is up and within thresholds", stored


def evaluate_container_target(
    metrics: dict[str, float], cfg: Settings
) -> tuple[TargetStatus, str, dict[str, float]]:
    if "up" not in metrics:
        return TargetStatus.unknown, "No telemetry returned by Prometheus", {}
    if metrics["up"] < 1:
        return TargetStatus.unknown, "cAdvisor target is unreachable; container state unknown", {}
    stored = {
        key: value
        for key, value in metrics.items()
        if key not in {"up", "memory_limit_bytes"}
    }
    if "memory_usage_bytes" not in metrics:
        return TargetStatus.down, "Container not found in cAdvisor metrics", stored
    breaches: list[str] = []
    cpu = metrics.get("cpu_usage_percent")
    memory = metrics.get("memory_usage_percent")
    if cpu is not None and cpu >= cfg.telemetry_container_cpu_degraded_percent:
        breaches.append(
            f"CPU {cpu:.1f}% of one core ≥ {cfg.telemetry_container_cpu_degraded_percent:g}%"
        )
    if memory is not None and memory >= cfg.telemetry_memory_degraded_percent:
        breaches.append(f"memory {memory:.1f}% of limit ≥ {cfg.telemetry_memory_degraded_percent:g}%")
    if breaches:
        return TargetStatus.degraded, "Threshold exceeded: " + ", ".join(breaches), stored
    return TargetStatus.healthy, "Container is running and within thresholds", stored


TARGET_STATUS_TO_SERVICE: dict[TargetStatus, ServiceStatus] = {
    TargetStatus.healthy: ServiceStatus.healthy,
    TargetStatus.degraded: ServiceStatus.degraded,
    TargetStatus.down: ServiceStatus.down,
    TargetStatus.unknown: ServiceStatus.unknown,
}


def thresholds_from_settings(cfg: Settings) -> TelemetryThresholds:
    return TelemetryThresholds(
        cpu_degraded_percent=cfg.telemetry_cpu_degraded_percent,
        memory_degraded_percent=cfg.telemetry_memory_degraded_percent,
        disk_degraded_percent=cfg.telemetry_disk_degraded_percent,
        container_cpu_degraded_percent=cfg.telemetry_container_cpu_degraded_percent,
        service_probe_slow_ms=cfg.service_probe_slow_ms,
    )


def downsample(points: list[MetricPoint], max_points: int = MAX_SERIES_POINTS) -> list[MetricPoint]:
    if len(points) <= max_points:
        return points
    bucket_size = len(points) / max_points
    result: list[MetricPoint] = []
    for index in range(max_points):
        start = int(index * bucket_size)
        end = max(start + 1, int((index + 1) * bucket_size))
        bucket = points[start:end]
        if not bucket:
            continue
        average = sum(p.value for p in bucket) / len(bucket)
        result.append(MetricPoint(ts=bucket[-1].ts, value=round(average, 3)))
    return result


class TelemetryService:
    def __init__(
        self,
        db: Session,
        *,
        client: PrometheusClient | None = None,
        provider: PrometheusTelemetryProvider | None = None,
        probe=None,
        settings: Settings | None = None,
    ) -> None:
        self.db = db
        self.cfg = settings or get_settings()
        self.store = TelemetryRepository(db)
        self.alerts = AlertRepository(db)
        self.engine = AlertEngine(db)
        self._client = client
        self._provider = provider
        self._probe = probe

    # ---- client / provider wiring -------------------------------------------------

    def _resolve_client(self) -> PrometheusClient | None:
        if self._client is not None:
            return self._client
        return build_client(self.cfg)

    def _resolve_provider(self, client: PrometheusClient | None) -> PrometheusTelemetryProvider | None:
        if client is None:
            return None
        if self._provider is not None:
            return self._provider
        return PrometheusTelemetryProvider(client)

    async def _prometheus_probe(self) -> tuple[bool | None, str | None]:
        client = self._resolve_client()
        if client is None:
            return False, "Prometheus is not configured (set PROMETHEUS_URL)"
        try:
            await client.ping()
        except TelemetryUnavailable as exc:
            return False, str(exc)
        finally:
            if self._client is None:
                await self._close_client(client)
        return True, None

    @staticmethod
    async def _close_client(client: PrometheusClient) -> None:
        try:
            await client.aclose()
        except Exception:  # noqa: BLE001 - closing a broken client must not fail the request
            pass

    # ---- target CRUD ---------------------------------------------------------------

    def _to_read(self, target: TelemetryTarget, latest: dict[str, float] | None = None) -> InfraTargetRead:
        data = InfraTargetRead.model_validate(target)
        data.latest_metrics = latest if latest is not None else self.store.latest_metrics(target.id)
        return data

    def list_targets(self, **filters) -> tuple[list[InfraTargetRead], int]:
        targets, total = self.store.list_targets(**filters)
        latest = self.store.latest_metrics_by_target([t.id for t in targets])
        return [self._to_read(target, latest.get(target.id, {})) for target in targets], total

    def get_target_or_404(self, target_id: uuid.UUID) -> TelemetryTarget:
        target = self.store.get_target(target_id)
        if target is None:
            raise NotFoundError("Infrastructure target not found")
        return target

    def get_target_detail(self, target_id: uuid.UUID) -> InfraTargetDetail:
        target = self.get_target_or_404(target_id)
        detail = InfraTargetDetail.model_validate(target)
        detail.latest_metrics = self.store.latest_metrics(target.id)
        return detail

    def _assert_unique(self, name: str, job: str, instance: str, container: str | None, exclude: uuid.UUID | None = None) -> None:
        existing = self.store.get_target_by_name(name)
        if existing is not None and existing.id != exclude:
            raise ConflictError(f"An infrastructure target named '{name}' is already registered")
        series = self.store.get_target_by_series(job, instance, container)
        if series is not None and series.id != exclude:
            raise ConflictError(
                "That Prometheus series (job, instance, container) is already registered as "
                f"'{series.name}'"
            )

    def create_target(self, payload: InfraTargetCreate, user_id: uuid.UUID | None = None) -> InfraTargetRead:
        self._assert_unique(payload.name, payload.job, payload.instance, payload.container_name)
        target = TelemetryTarget(
            name=payload.name,
            kind=payload.kind,
            environment=payload.environment,
            description=payload.description,
            owner=payload.owner,
            job=payload.job,
            instance=payload.instance,
            container_name=payload.container_name,
            enabled=payload.enabled,
            status=TargetStatus.unknown,
            created_by=user_id,
        )
        self.db.add(target)
        self.db.commit()
        self.db.refresh(target)
        return self._to_read(target, {})

    def update_target(self, target_id: uuid.UUID, payload: InfraTargetUpdate) -> InfraTargetRead:
        target = self.get_target_or_404(target_id)
        data = payload.model_dump(exclude_unset=True)
        new_name = data.get("name", target.name)
        new_job = data.get("job", target.job)
        new_instance = data.get("instance", target.instance)
        new_container = data["container_name"] if "container_name" in data else target.container_name
        if target.kind == TargetKind.host and new_container:
            raise BadRequestError("Host targets must not set container_name")
        if target.kind == TargetKind.container and not new_container:
            raise BadRequestError("Container targets require container_name")
        self._assert_unique(new_name, new_job, new_instance, new_container, exclude=target.id)
        series_changed = (
            new_job != target.job or new_instance != target.instance or new_container != target.container_name
        )
        for key, value in data.items():
            setattr(target, key, value)
        if series_changed:
            target.status = TargetStatus.unknown
            target.last_status_message = "Target series changed; waiting for next collection"
            target.last_collected_at = None
        if data.get("enabled") is False:
            target.status = TargetStatus.unknown
            target.last_status_message = "Monitoring disabled for this target"
        self.db.commit()
        self.db.refresh(target)
        return self._to_read(target)

    def delete_target(self, target_id: uuid.UUID) -> None:
        target = self.get_target_or_404(target_id)
        self.db.execute(
            Service.__table__.update()
            .where(Service.telemetry_target_id == target.id)
            .values(telemetry_target_id=None)
        )
        self.db.delete(target)
        self.db.commit()

    # ---- series --------------------------------------------------------------------

    def metric_series(self, target_id: uuid.UUID, metric: str, minutes: int) -> MetricSeries:
        target = self.get_target_or_404(target_id)
        if metric not in METRIC_UNITS:
            raise BadRequestError(f"Unknown metric '{metric}'")
        since = utcnow() - timedelta(minutes=minutes)
        rows = self.store.series(target.id, metric, since)
        points = downsample([MetricPoint(ts=row.collected_at, value=row.value) for row in rows])
        return MetricSeries(
            target_id=target.id,
            metric=metric,
            label=METRIC_LABELS.get(metric, metric),
            unit=METRIC_UNITS[metric],
            points=points,
            minutes=minutes,
        )

    # ---- settings / status ---------------------------------------------------------

    def _to_settings_read(self, settings: TelemetrySetting) -> TelemetrySettingsRead:
        data = TelemetrySettingsRead.model_validate(settings)
        data.min_interval_seconds = self.cfg.telemetry_min_interval_seconds
        data.max_interval_seconds = self.cfg.telemetry_max_interval_seconds
        return data

    def get_settings(self) -> TelemetrySettingsRead:
        return self._to_settings_read(self.store.settings())

    def update_settings(self, payload: TelemetrySettingsUpdate) -> TelemetrySettingsRead:
        settings = self.store.settings()
        if payload.interval_seconds is not None:
            low = self.cfg.telemetry_min_interval_seconds
            high = self.cfg.telemetry_max_interval_seconds
            if not low <= payload.interval_seconds <= high:
                raise UnprocessableError(
                    f"interval_seconds must be between {low} and {high}",
                    details={"interval_seconds": f"Must be between {low} and {high}"},
                )
            settings.interval_seconds = payload.interval_seconds
        if payload.enabled is not None:
            settings.enabled = payload.enabled
        self.db.commit()
        self.db.refresh(settings)
        return self._to_settings_read(settings)

    async def status(self) -> TelemetryStatus:
        settings = self.store.settings()
        reachable, error = await self._prometheus_probe()
        return TelemetryStatus(
            prometheus_configured=self.cfg.prometheus_configured or self._client is not None,
            prometheus_reachable=reachable,
            prometheus_url=self.cfg.prometheus_url.strip(),
            prometheus_error=error,
            collector_running=RUNTIME.loop_running,
            enabled=settings.enabled,
            interval_seconds=settings.interval_seconds,
            last_collection_at=settings.last_collection_at,
            last_collection_summary=settings.last_collection_summary,
            thresholds=thresholds_from_settings(self.cfg),
            checked_at=utcnow(),
        )

    async def overview(self) -> TelemetryOverview:
        settings = self.store.settings()
        reachable, error = await self._prometheus_probe()
        counts = self.store.status_counts()
        targets = self.store.list_enabled_targets()
        latest = self.store.latest_metrics_by_target([t.id for t in targets])
        averages: dict[str, float | None] = {}
        for metric in ("cpu_usage_percent", "memory_usage_percent", "disk_usage_percent"):
            values = [
                metrics[metric]
                for target in targets
                if target.kind == TargetKind.host and metric in (metrics := latest.get(target.id, {}))
            ]
            averages[metric] = round(sum(values) / len(values), 2) if values else None
        rx_values = [
            metrics["network_receive_bps"]
            for target in targets
            if target.kind == TargetKind.host and "network_receive_bps" in latest.get(target.id, {})
            for metrics in [latest[target.id]]
        ]
        tx_values = [
            metrics["network_transmit_bps"]
            for target in targets
            if target.kind == TargetKind.host and "network_transmit_bps" in latest.get(target.id, {})
            for metrics in [latest[target.id]]
        ]
        firing = self.alerts.count_open_for_sources([AlertSource.telemetry, AlertSource.alertmanager])
        return TelemetryOverview(
            generated_at=utcnow(),
            prometheus_configured=self.cfg.prometheus_configured or self._client is not None,
            prometheus_reachable=reachable,
            prometheus_error=error,
            collector_running=RUNTIME.loop_running,
            enabled=settings.enabled,
            interval_seconds=settings.interval_seconds,
            last_collection_at=settings.last_collection_at,
            last_collection_summary=settings.last_collection_summary,
            targets=TargetStatusCounts(**counts),
            averages=averages,
            network=NetworkRates(
                receive_bps=round(sum(rx_values), 1) if rx_values else None,
                transmit_bps=round(sum(tx_values), 1) if tx_values else None,
            ),
            firing_alerts=firing,
        )

    # ---- collection ------------------------------------------------------------------

    async def _collect_target(
        self, target: TelemetryTarget, provider: PrometheusTelemetryProvider
    ) -> tuple[TargetStatus, str, dict[str, float], list[str]]:
        if target.kind == TargetKind.host:
            result: TargetMetrics = await provider.collect_host(target.job, target.instance)
            status, message, stored = evaluate_host_target(result.metrics, self.cfg)
        else:
            result = await provider.collect_container(
                target.job, target.instance, target.container_name or ""
            )
            status, message, stored = evaluate_container_target(result.metrics, self.cfg)
        if stored and "up" in result.metrics:
            stored = {**stored, "up": result.metrics["up"]}
        return status, message, stored, result.errors

    async def _refresh_targets(
        self, client: PrometheusClient, provider: PrometheusTelemetryProvider, now: datetime, counters: _RunCounters
    ) -> None:
        targets = self.store.list_enabled_targets()
        semaphore = asyncio.Semaphore(8)

        async def run(target: TelemetryTarget) -> None:
            async with semaphore:
                try:
                    status, message, stored, errors = await self._collect_target(target, provider)
                except TelemetryUnavailable as exc:
                    status, message, stored, errors = TargetStatus.unknown, f"Prometheus error: {exc}", {}, [str(exc)]
                for err in errors:
                    counters.add_error(err)
                counters.targets_checked += 1
                if stored:
                    counters.samples_written += self.store.add_samples(target.id, stored, now)
                    target.last_collected_at = now
                else:
                    counters.targets_unreachable += 1
                target.status = status
                target.last_status_message = message[:255]

        await asyncio.gather(*(run(target) for target in targets))

    async def _mark_targets_unknown(self, message: str) -> None:
        for target in self.store.list_enabled_targets():
            target.status = TargetStatus.unknown
            target.last_status_message = message[:255]

    def _record_service_check(
        self,
        service: Service,
        *,
        status: ServiceStatus,
        response_time_ms: int | None,
        message: str,
        source: str,
        now: datetime,
        counters: _RunCounters | None = None,
        origin: str | None = None,
    ) -> CheckOutcome:
        previous = service.status
        changed = previous != status
        service.status = status
        service.last_checked_at = now
        service.last_response_time_ms = response_time_ms
        service.last_status_message = message[:255]
        check = ServiceCheck(
            service_id=service.id,
            status=status,
            response_time_ms=response_time_ms,
            message=message[:255],
            source=source,
            checked_at=now,
        )
        self.db.add(check)
        self.db.flush()
        outcome = CheckOutcome(check=check, status_changed=changed, previous_status=previous)
        if status in (ServiceStatus.healthy, ServiceStatus.degraded, ServiceStatus.down):
            result = self.engine.evaluate(
                service,
                SimulatedCheck(status=status, response_time_ms=response_time_ms, message=message),
                source=AlertSource.telemetry,
                origin=origin or "SENTINEL HTTP health probe",
            )
            outcome.alerts_created = result.alerts_created
            outcome.alerts_resolved = result.alerts_resolved
            outcome.incidents_created = result.incidents_created
        if counters is not None:
            counters.services_checked += 1
            if changed:
                counters.status_changes += 1
            counters.alerts_created += outcome.alerts_created
            counters.alerts_resolved += outcome.alerts_resolved
            counters.incidents_created += outcome.incidents_created
        return outcome

    async def _run_service_checks(self, now: datetime, counters: _RunCounters) -> None:
        services = self.store.load_services_with_targets()
        for service in services:
            if not service.monitoring_enabled:
                continue
            if service.monitoring_source == MonitoringSource.http_probe:
                await self._check_http_service(service, now, counters)
            elif service.monitoring_source == MonitoringSource.prometheus:
                self._check_prometheus_service(service, now, counters)

    async def _check_http_service(
        self, service: Service, now: datetime, counters: _RunCounters | None
    ) -> CheckOutcome:
        if not service.endpoint_url:
            return self._record_service_check(
                service,
                status=ServiceStatus.unknown,
                response_time_ms=None,
                message="No endpoint URL configured for HTTP probe",
                source="http_probe",
                now=now,
                counters=counters,
            )
        probe_fn = self._probe or probe_http
        result: ProbeResult = await probe_fn(
            service.endpoint_url,
            timeout=self.cfg.service_probe_timeout_seconds,
            slow_ms=self.cfg.service_probe_slow_ms,
        )
        return self._record_service_check(
            service,
            status=result.status,
            response_time_ms=result.response_time_ms,
            message=result.message,
            source="http_probe",
            now=now,
            counters=counters,
            origin="SENTINEL HTTP health probe",
        )

    def _check_prometheus_service(
        self, service: Service, now: datetime, counters: _RunCounters | None
    ) -> CheckOutcome:
        target = service.telemetry_target
        if target is None:
            return self._record_service_check(
                service,
                status=ServiceStatus.unknown,
                response_time_ms=None,
                message="No infrastructure target linked to this service",
                source="prometheus",
                now=now,
                counters=counters,
            )
        status = TARGET_STATUS_TO_SERVICE.get(target.status, ServiceStatus.unknown)
        detail = target.last_status_message or "no telemetry yet"
        message = f"Prometheus target '{target.name}': {detail}"
        return self._record_service_check(
            service,
            status=status,
            response_time_ms=None,
            message=message,
            source="prometheus",
            now=now,
            counters=counters,
            origin=f"Prometheus target '{target.name}'",
        )

    async def collect_all(self, *, force: bool = False) -> CollectionResult:
        if not _collect_lock.acquire(blocking=False):
            return CollectionResult(
                collected_at=utcnow(), skipped=True, reason="A collection is already in progress"
            )
        client: PrometheusClient | None = None
        close_client = False
        try:
            started = time.perf_counter()
            now = utcnow()
            settings = self.store.settings()
            counters = _RunCounters()
            if not settings.enabled and not force:
                return CollectionResult(
                    collected_at=now, skipped=True, reason="Telemetry collection is disabled"
                )

            client = self._resolve_client()
            if client is None:
                message = "Prometheus is not configured (set PROMETHEUS_URL)"
                await self._mark_targets_unknown(message)
                result = self._finish(now, started, False, message, counters)
                self._persist_summary(settings, result)
                return result
            close_client = self._client is None
            provider = self._resolve_provider(client)
            assert provider is not None
            try:
                await client.targets()
            except TelemetryUnavailable as exc:
                message = f"Prometheus unavailable: {exc}"
                counters.add_error(message)
                await self._mark_targets_unknown(message)
                await self._run_service_checks(now, counters)
                result = self._finish(now, started, False, message, counters)
                self._persist_summary(settings, result)
                return result

            await self._refresh_targets(client, provider, now, counters)
            detection_created = 0
            detection_resolved = 0
            try:
                from app.services.detection import DetectionEngine

                detection = DetectionEngine(self.db, self.cfg).run(now=now)
                detection_created = detection.created
                detection_resolved = detection.resolved
            except Exception as exc:  # noqa: BLE001 - detection must not break collection
                self.db.rollback()
                counters.add_error(f"Detection failed: {type(exc).__name__}: {exc}")
            await self._run_service_checks(now, counters)
            self._prune_samples(now)
            result = self._finish(now, started, True, None, counters)
            result.detections_created = detection_created
            result.detections_resolved = detection_resolved
            self._persist_summary(settings, result)
            return result
        except Exception as exc:  # noqa: BLE001 - collector failures are reported, never crash the loop
            self.db.rollback()
            now = utcnow()
            message = f"Collection failed: {type(exc).__name__}"
            RUNTIME.last_error = message
            return CollectionResult(
                collected_at=now,
                prometheus_reachable=False,
                errors=[message],
            )
        finally:
            if close_client and client is not None:
                await self._close_client(client)
            _collect_lock.release()

    def _prune_samples(self, now: datetime) -> None:
        days = max(1, self.cfg.telemetry_retention_days)
        self.store.prune_samples(now - timedelta(days=days))

    def _persist_summary(self, settings: TelemetrySetting, result: CollectionResult) -> None:
        settings.last_collection_at = result.collected_at
        settings.last_collection_summary = {
            "prometheus_reachable": result.prometheus_reachable,
            "skipped": result.skipped,
            "reason": result.reason,
            "targets_checked": result.targets_checked,
            "targets_unreachable": result.targets_unreachable,
            "samples_written": result.samples_written,
            "services_checked": result.services_checked,
            "status_changes": result.status_changes,
            "alerts_created": result.alerts_created,
            "alerts_resolved": result.alerts_resolved,
            "incidents_created": result.incidents_created,
            "detections_created": result.detections_created,
            "detections_resolved": result.detections_resolved,
            "errors": result.errors,
            "duration_ms": result.duration_ms,
        }
        self.db.commit()

    @staticmethod
    def _finish(
        now: datetime, started: float, reachable: bool, reason: str | None, counters: _RunCounters
    ) -> CollectionResult:
        return CollectionResult(
            collected_at=now,
            prometheus_reachable=reachable,
            reason=reason,
            targets_checked=counters.targets_checked,
            targets_unreachable=counters.targets_unreachable,
            samples_written=counters.samples_written,
            services_checked=counters.services_checked,
            status_changes=counters.status_changes,
            alerts_created=counters.alerts_created,
            alerts_resolved=counters.alerts_resolved,
            incidents_created=counters.incidents_created,
            errors=counters.errors,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )

    # ---- single service check --------------------------------------------------------

    async def check_service(self, service: Service) -> CheckOutcome:
        now = utcnow()
        if service.monitoring_source == MonitoringSource.http_probe:
            outcome = await self._check_http_service(service, now, None)
            self.db.commit()
            return outcome
        if service.monitoring_source == MonitoringSource.prometheus:
            if service.telemetry_target is None:
                outcome = self._check_prometheus_service(service, now, None)
                self.db.commit()
                return outcome
            client = self._resolve_client()
            if client is None:
                target = service.telemetry_target
                target.status = TargetStatus.unknown
                target.last_status_message = "Prometheus is not configured (set PROMETHEUS_URL)"
            else:
                close_client = self._client is None
                provider = self._resolve_provider(client)
                assert provider is not None
                try:
                    await client.targets()
                except TelemetryUnavailable as exc:
                    target = service.telemetry_target
                    target.status = TargetStatus.unknown
                    target.last_status_message = f"Prometheus unavailable: {exc}"[:255]
                else:
                    target = service.telemetry_target
                    try:
                        status, message, stored, _ = await self._collect_target(target, provider)
                    except TelemetryUnavailable as exc:
                        status, message, stored = TargetStatus.unknown, f"Prometheus error: {exc}", {}
                    if stored:
                        self.store.add_samples(target.id, stored, now)
                        target.last_collected_at = now
                    target.status = status
                    target.last_status_message = message[:255]
                finally:
                    if close_client:
                        await self._close_client(client)
            outcome = self._check_prometheus_service(service, now, None)
            self.db.commit()
            return outcome
        raise BadRequestError(
            "This service has no real telemetry source configured "
            f"(monitoring_source is '{service.monitoring_source.value}')"
        )


METRIC_LABELS: dict[str, str] = {
    "cpu_usage_percent": "CPU usage",
    "memory_usage_percent": "Memory usage",
    "disk_usage_percent": "Disk usage",
    "network_receive_bps": "Network receive",
    "network_transmit_bps": "Network transmit",
    "memory_usage_bytes": "Memory working set",
    "up": "Target up",
}
