"""Small shared helpers for connectors."""

from __future__ import annotations

import base64
import json
from typing import Any

from app.integrations.framework.contracts import ConnectorContext, HealthResult
from app.models.enums import HealthCheckStatus


def basic_auth_header(username: str, password: str) -> str:
    token = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
    return f"Basic {token}"


def json_dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def json_list(value: Any) -> list:
    return value if isinstance(value, list) else []


def health(
    ok: bool,
    message: str,
    *,
    degraded: bool = False,
    latency_ms: int | None = None,
    http_status: int | None = None,
    details: dict | None = None,
) -> HealthResult:
    if ok and not degraded:
        status = HealthCheckStatus.healthy
    elif ok or degraded:
        status = HealthCheckStatus.degraded
    else:
        status = HealthCheckStatus.unhealthy
    return HealthResult(
        status=status,
        message=message[:500],
        latency_ms=latency_ms,
        http_status=http_status,
        details=details or {},
    )


def parse_json_config(ctx: ConnectorContext, key: str, default: Any = None) -> Any:
    raw = ctx.config.get(key)
    if raw in (None, ""):
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(str(raw))
    except ValueError:
        return default
