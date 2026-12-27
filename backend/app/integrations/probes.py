"""Real HTTP health probes for registered services."""

from __future__ import annotations

import time
from dataclasses import dataclass

import httpx

from app.models.enums import ServiceStatus


@dataclass(frozen=True)
class ProbeResult:
    status: ServiceStatus
    response_time_ms: int | None
    message: str


def _safe_reason(exc: Exception) -> str:
    if isinstance(exc, httpx.TimeoutException):
        return "timed out"
    if isinstance(exc, httpx.ConnectError):
        text = str(exc).lower()
        if "name or service not known" in text or "nodename nor servname" in text or "getaddrinfo" in text:
            return "DNS lookup failed"
        if "refused" in text:
            return "connection refused"
        return "connection failed"
    if isinstance(exc, httpx.TooManyRedirects):
        return "too many redirects"
    return "request failed"


async def probe_http(
    url: str,
    *,
    timeout: float = 5.0,
    slow_ms: int = 1500,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ProbeResult:
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            follow_redirects=False,
            transport=transport,
            headers={"User-Agent": "SENTINEL-health-probe/1.0"},
            trust_env=False,
        ) as client:
            response = await client.get(url)
    except Exception as exc:  # noqa: BLE001 - every probe failure is a healthy->down transition
        elapsed = int((time.perf_counter() - started) * 1000)
        return ProbeResult(
            status=ServiceStatus.down,
            response_time_ms=elapsed,
            message=f"Probe failed: {_safe_reason(exc)}",
        )
    elapsed = int((time.perf_counter() - started) * 1000)
    code = response.status_code
    if 200 <= code < 400:
        if elapsed > slow_ms:
            return ProbeResult(
                status=ServiceStatus.degraded,
                response_time_ms=elapsed,
                message=f"HTTP {code} in {elapsed} ms (slow: above {slow_ms} ms)",
            )
        return ProbeResult(
            status=ServiceStatus.healthy,
            response_time_ms=elapsed,
            message=f"HTTP {code} in {elapsed} ms",
        )
    if 400 <= code < 500:
        return ProbeResult(
            status=ServiceStatus.degraded,
            response_time_ms=elapsed,
            message=f"HTTP {code} in {elapsed} ms (client error response)",
        )
    return ProbeResult(
        status=ServiceStatus.down,
        response_time_ms=elapsed,
        message=f"HTTP {code} in {elapsed} ms (server error response)",
    )
