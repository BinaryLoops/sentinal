import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.health import router as health_router
from app.api.v1 import api_router
from app.core.config import get_settings
from app.core.exceptions import AppError
from app.core.logging import install_log_redaction
from app.orchestration.scheduler import orchestration_scheduler
from app.services.command_scheduler import command_scheduler
from app.services.sre_scheduler import sre_scheduler
from app.security.enforcement import enforce_route_permission
from app.security.middleware import SecurityMiddleware
from app.integrations.platform.worker import integration_worker
from app.services.scheduler import scheduler, telemetry_scheduler

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
install_log_redaction()
logger = logging.getLogger("sentinel")

DESCRIPTION = """
SENTINEL is an AIOps platform for registering services, monitoring their health, raising alerts,
and managing incidents with a complete status/history trail.

**Milestone 2:** infrastructure metrics come from Prometheus (node_exporter / cAdvisor),
service health checks are real HTTP probes or linked Prometheus targets, and Prometheus
alert rules reach SENTINEL through the Alertmanager webhook. Missing telemetry is reported
as *unknown*. The legacy *Demo Monitoring Simulator* stays available as an explicitly
labelled demo mode, off by default. Automated AI investigation and remediation are not
implemented; the investigation endpoint is a placeholder.
"""


def create_app() -> FastAPI:
    settings = get_settings()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if not settings.is_test:
            if settings.telemetry_run_background:
                telemetry_scheduler.start()
                logger.info(
                    "Telemetry collector background loop started (Prometheus URL %s)",
                    settings.prometheus_url or "not configured",
                )
            if settings.simulator_run_background:
                scheduler.start()
                logger.info("Legacy demo monitoring simulator loop started (off unless enabled in Settings)")
            if settings.orchestration_scheduler_enabled:
                orchestration_scheduler.start()
                logger.info("Autonomous operations orchestrator worker started")
            if settings.integration_worker_enabled:
                integration_worker.start()
                logger.info("Integration delivery and webhook retry worker started")
            if settings.sre_scheduler_enabled:
                sre_scheduler.start()
                logger.info("SRE SLO/error-budget evaluation worker started")
            if settings.command_scheduler_enabled:
                command_scheduler.start()
                logger.info("Incident command escalation worker started")
        try:
            yield
        finally:
            await command_scheduler.stop()
            await sre_scheduler.stop()
            await integration_worker.stop()
            await orchestration_scheduler.stop()
            await telemetry_scheduler.stop()
            await scheduler.stop()

    app = FastAPI(
        title="SENTINEL API",
        description=DESCRIPTION,
        version=settings.app_version,
        docs_url="/api/docs",
        redoc_url="/api/redoc",
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Retry-After", "Content-Disposition"],
    )
    # Added last so it runs outermost: request IDs, rate limiting, size limits and security headers.
    app.add_middleware(SecurityMiddleware)

    @app.exception_handler(AppError)
    async def handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {"code": exc.code, "message": exc.message, "details": exc.details}
            },
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = []
        for error in exc.errors():
            location = [str(part) for part in error.get("loc", []) if part not in ("body", "query", "path")]
            details.append(
                {
                    "field": ".".join(location) or "request",
                    "message": error.get("msg", "Invalid value"),
                    "type": error.get("type", "value_error"),
                }
            )
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "Request validation failed",
                    "details": details,
                }
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        codes = {404: "not_found", 405: "method_not_allowed", 401: "unauthorized", 403: "forbidden"}
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": codes.get(exc.status_code, "http_error"),
                    "message": str(exc.detail),
                    "details": None,
                }
            },
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled server error", exc_info=exc)
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "internal_error",
                    "message": "An unexpected error occurred. Please try again.",
                    "details": None,
                }
            },
        )

    app.include_router(health_router, prefix="/api")
    app.include_router(
        api_router,
        prefix=settings.api_v1_prefix,
        dependencies=[Depends(enforce_route_permission)],
    )

    @app.get("/", include_in_schema=False)
    def root() -> dict:
        return {
            "name": "SENTINEL API",
            "version": settings.app_version,
            "docs": "/api/docs",
            "health": "/api/health",
            "api_base": settings.api_v1_prefix,
        }

    return app


app = create_app()
