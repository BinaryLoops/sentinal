"""Prometheus HTTP API client and the PromQL used for infrastructure telemetry.

This module is the only place that talks to Prometheus. Callers receive plain values or
a ``TelemetryUnavailable`` error with a short, safe message; connection details and any
credentials in the URL never reach API responses.
"""

from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx

from app.core.config import Settings


class TelemetryUnavailable(Exception):
    """Prometheus could not be reached or returned an unusable response."""


@dataclass(frozen=True)
class PromSample:
    labels: dict[str, str]
    value: float


@dataclass(frozen=True)
class PromTarget:
    job: str
    instance: str
    health: str
    last_error: str
    last_scrape: datetime | None


@dataclass(frozen=True)
class TargetMetrics:
    metrics: dict[str, float] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


def _escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _describe_httpx_error(exc: Exception, timeout: float) -> str:
    if isinstance(exc, httpx.TimeoutException):
        return f"timed out after {timeout:g}s"
    if isinstance(exc, httpx.ConnectError):
        return "connection failed"
    if isinstance(exc, httpx.HTTPError):
        return "request failed"
    return "unexpected error"


class PrometheusClient:
    def __init__(
        self,
        base_url: str,
        timeout: float = 5.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            timeout=httpx.Timeout(timeout),
            transport=transport,
            headers={"Accept": "application/json"},
            trust_env=False,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _get(self, path: str, params: dict[str, str] | None = None) -> dict:
        try:
            response = await self._client.get(path, params=params)
        except Exception as exc:  # noqa: BLE001 - every transport failure is a telemetry gap
            raise TelemetryUnavailable(_describe_httpx_error(exc, self._timeout)) from exc
        if not response.is_success:
            raise TelemetryUnavailable(f"Prometheus returned HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise TelemetryUnavailable("Prometheus returned invalid JSON") from exc
        if not isinstance(payload, dict) or payload.get("status") != "success":
            error = payload.get("error") if isinstance(payload, dict) else None
            message = error if isinstance(error, str) and error else "query failed"
            raise TelemetryUnavailable(f"Prometheus query failed: {message[:160]}")
        return payload

    async def _get_all(self, path: str, params: dict[str, str], key: str) -> list[dict]:
        # Prometheus paginates /api/v1/targets only through targetState; a single response is enough.
        payload = await self._get(path, params)
        data = payload.get("data")
        items = data.get(key) if isinstance(data, dict) else None
        return items if isinstance(items, list) else []

    async def query(self, expression: str) -> list[PromSample]:
        payload = await self._get("/api/v1/query", {"query": expression})
        data = payload.get("data") or {}
        if not isinstance(data, dict) or data.get("resultType") != "vector":
            return []
        results = data.get("result")
        samples: list[PromSample] = []
        for item in results or []:
            if not isinstance(item, dict):
                continue
            metric = item.get("metric") or {}
            value = item.get("value")
            if not isinstance(value, list) or len(value) != 2:
                continue
            try:
                number = float(value[1])
            except (TypeError, ValueError):
                continue
            if math.isnan(number) or math.isinf(number):
                continue
            samples.append(PromSample(labels={str(k): str(v) for k, v in metric.items()}, value=number))
        return samples

    async def targets(self) -> list[PromTarget]:
        items = await self._get_all("/api/v1/targets", {"state": "any"}, "activeTargets")
        parsed: list[PromTarget] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            labels = item.get("labels") or {}
            last_scrape = None
            raw_time = item.get("lastScrape")
            if isinstance(raw_time, str):
                try:
                    last_scrape = datetime.fromisoformat(raw_time.replace("Z", "+00:00"))
                except ValueError:
                    last_scrape = None
            parsed.append(
                PromTarget(
                    job=str(labels.get("job", "")),
                    instance=str(labels.get("instance", "")),
                    health=str(item.get("health", "unknown")),
                    last_error=str(item.get("lastError") or ""),
                    last_scrape=last_scrape,
                )
            )
        return parsed

    async def ping(self) -> None:
        await self.query("vector(1)")


HOST_METRIC_QUERIES: tuple[tuple[str, str], ...] = (
    ("up", "max(up{{job=\"{job}\",instance=\"{instance}\"}})"),
    (
        "cpu_usage_percent",
        "100 * (1 - avg(rate(node_cpu_seconds_total{{job=\"{job}\",instance=\"{instance}\",mode=\"idle\"}}[5m])))",
    ),
    (
        "memory_usage_percent",
        "100 * (1 - sum(node_memory_MemAvailable_bytes{{job=\"{job}\",instance=\"{instance}\"}}) "
        "/ sum(node_memory_MemTotal_bytes{{job=\"{job}\",instance=\"{instance}\"}}) "
        "and sum(node_memory_MemTotal_bytes{{job=\"{job}\",instance=\"{instance}\"}}) > 0)",
    ),
    (
        "disk_usage_percent",
        "max(100 * (1 - node_filesystem_avail_bytes{{job=\"{job}\",instance=\"{instance}\","
        "mountpoint=\"/\",fstype!~\"tmpfs|overlay|squashfs|ramfs\"}} "
        "/ (node_filesystem_size_bytes{{job=\"{job}\",instance=\"{instance}\",mountpoint=\"/\","
        "fstype!~\"tmpfs|overlay|squashfs|ramfs\"}} > 0)))",
    ),
    (
        "network_receive_bps",
        "sum(rate(node_network_receive_bytes_total{{job=\"{job}\",instance=\"{instance}\","
        "device!~\"lo|veth.*|docker.*|br-.*|virbr.*\"}}[5m]))",
    ),
    (
        "network_transmit_bps",
        "sum(rate(node_network_transmit_bytes_total{{job=\"{job}\",instance=\"{instance}\","
        "device!~\"lo|veth.*|docker.*|br-.*|virbr.*\"}}[5m]))",
    ),
)

CONTAINER_METRIC_QUERIES: tuple[tuple[str, str], ...] = (
    ("up", "max(up{{job=\"{job}\",instance=\"{instance}\"}})"),
    (
        "cpu_usage_percent",
        "100 * sum(rate(container_cpu_usage_seconds_total{{job=\"{job}\",instance=\"{instance}\","
        "name=\"{container}\"}}[5m]))",
    ),
    (
        "memory_usage_bytes",
        "sum(container_memory_working_set_bytes{{job=\"{job}\",instance=\"{instance}\","
        "name=\"{container}\"}})",
    ),
    (
        "memory_limit_bytes",
        "sum(container_spec_memory_limit_bytes{{job=\"{job}\",instance=\"{instance}\","
        "name=\"{container}\"}} > 0)",
    ),
    (
        "network_receive_bps",
        "sum(rate(container_network_receive_bytes_total{{job=\"{job}\",instance=\"{instance}\","
        "name=\"{container}\"}}[5m]))",
    ),
    (
        "network_transmit_bps",
        "sum(rate(container_network_transmit_bytes_total{{job=\"{job}\",instance=\"{instance}\","
        "name=\"{container}\"}}[5m]))",
    ),
)


def _round(metric: str, value: float) -> float:
    if metric == "up":
        return 1.0 if value >= 1 else 0.0
    if metric.endswith("_bytes"):
        return round(value, 1)
    return round(value, 3)


class PrometheusTelemetryProvider:
    """Runs the fixed PromQL queries for host and container targets."""

    def __init__(self, client: PrometheusClient) -> None:
        self._client = client

    async def _run(self, metric: str, expression: str) -> tuple[str, float | None, str | None]:
        try:
            samples = await self._client.query(expression)
        except TelemetryUnavailable as exc:
            return metric, None, f"{metric}: {exc}"
        if not samples:
            return metric, None, None
        return metric, _round(metric, samples[0].value), None

    async def collect_host(self, job: str, instance: str) -> TargetMetrics:
        values = {"job": _escape_label(job), "instance": _escape_label(instance)}
        tasks = [self._run(metric, template.format(**values)) for metric, template in HOST_METRIC_QUERIES]
        return self._gather(await asyncio.gather(*tasks))

    async def collect_container(self, job: str, instance: str, container: str) -> TargetMetrics:
        values = {
            "job": _escape_label(job),
            "instance": _escape_label(instance),
            "container": _escape_label(container),
        }
        tasks = [
            self._run(metric, template.format(**values)) for metric, template in CONTAINER_METRIC_QUERIES
        ]
        return self._gather(await asyncio.gather(*tasks))

    @staticmethod
    def _gather(results: list[tuple[str, float | None, str | None]]) -> TargetMetrics:
        metrics: dict[str, float] = {}
        errors: list[str] = []
        for metric, value, error in results:
            if error:
                errors.append(error)
            elif value is not None:
                metrics[metric] = value
        limit = metrics.get("memory_limit_bytes")
        if "memory_usage_bytes" in metrics and limit and limit < 1e15:
            metrics["memory_usage_percent"] = _round("memory_usage_percent", metrics["memory_usage_bytes"] / limit * 100)
        return TargetMetrics(metrics=metrics, errors=errors)


def build_client(settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> PrometheusClient | None:
    url = settings.prometheus_url.strip()
    if not url:
        return None
    return PrometheusClient(url, timeout=settings.prometheus_timeout_seconds, transport=transport)
