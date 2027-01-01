"""Application factory: `uvicorn --factory agent_bridge.app:create_app`."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__
from .config import Settings, load_settings, validate_settings
from .errors import error_envelope
from .health import build_health_router
from .mcp_server import build_mcp_server, build_session_manager
from .middleware import BridgeMiddleware, new_request_id
from .runtime import BridgeContext, build_context


def _request_id(request: Request) -> str:
    return request.scope.get("state", {}).get("request_id") or new_request_id()


def _build_http_app(context: BridgeContext, mcp_manager: Any) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with mcp_manager.run():
            context.logger.info(
                "sentinel-agent-bridge started",
                extra={"version": __version__, "env": context.settings.env},
            )
            try:
                yield
            finally:
                context.engine.dispose()

    app = FastAPI(
        title="sentinel-agent-bridge",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.include_router(build_health_router(context))

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "internal_error")
        return JSONResponse(
            error_envelope(code, _request_id(request)), status_code=exc.status_code, headers={"Cache-Control": "no-store"}
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(error_envelope("invalid_input", _request_id(request)), status_code=422)

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        context.logger.exception("unhandled application error", extra={"request_id": _request_id(request)})
        return JSONResponse(error_envelope("internal_error", _request_id(request)), status_code=500)

    return app


def create_app(settings: Settings | None = None) -> BridgeMiddleware:
    resolved = validate_settings(settings) if settings is not None else load_settings()
    context = build_context(resolved)
    server = build_mcp_server(context)
    mcp_manager = build_session_manager(server, context)
    http_app = _build_http_app(context, mcp_manager)
    return BridgeMiddleware(http_app, context=context, mcp_manager=mcp_manager)
