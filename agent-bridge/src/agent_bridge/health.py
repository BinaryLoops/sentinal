"""GET /health (liveness) and GET /health/ready (database and schema revision)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from . import __version__
from .db.schema import EXPECTED_SCHEMA_REVISION
from .runtime import BridgeContext

SERVICE_NAME = "sentinel-agent-bridge"


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _probe(context: BridgeContext) -> dict[str, Any]:
    checks: dict[str, Any] = {}
    try:
        with context.engine.connect() as connection:
            connection.execute(text("SELECT 1"))
            current = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
        checks["database"] = {"status": "ok"}
    except Exception as exc:  # noqa: BLE001 - the response never carries the driver error
        context.logger.error("readiness database check failed", extra={"error_type": type(exc).__name__})
        checks["database"] = {"status": "error"}
        checks["schema"] = {"status": "error"}
        return checks
    schema_ok = current == EXPECTED_SCHEMA_REVISION
    if not schema_ok:
        context.logger.error(
            "readiness schema check failed",
            extra={"current_revision": current, "expected_revision": EXPECTED_SCHEMA_REVISION},
        )
    checks["schema"] = {
        "status": "ok" if schema_ok else "error",
        "current_revision": current,
        "expected_revision": EXPECTED_SCHEMA_REVISION,
    }
    return checks


def build_health_router(context: BridgeContext) -> APIRouter:
    router = APIRouter()

    @router.get("/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok", "service": SERVICE_NAME, "version": __version__, "timestamp": _timestamp()}

    @router.get("/health/ready")
    async def ready(request: Request) -> JSONResponse:
        checks = await run_in_threadpool(_probe, context)
        is_ready = all(check.get("status") == "ok" for check in checks.values())
        body = {"status": "ready" if is_ready else "not_ready", "checks": checks, "timestamp": _timestamp()}
        return JSONResponse(body, status_code=200 if is_ready else 503, headers={"Cache-Control": "no-store"})

    return router
