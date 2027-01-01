"""HTTP middleware for the bridge.

Order of checks for a request:
1. request id (accepted from X-Request-Id when it matches the contract pattern)
2. origin policy (no wildcard CORS; cross-origin requests and preflights are refused)
3. surface routing (/mcp, /admin/v1, /health*, everything else is 404)
4. bearer authentication and surface authorization
5. pre-dispatch tool authorization for /mcp JSON-RPC bodies
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from contextvars import ContextVar
from typing import Any, Awaitable, Callable

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse

from .audit.chain import append_audit_event
from .auth import tokens
from .auth.principals import AuthFailure, Principal, parse_authorization, resolve_bearer
from .errors import ApiError, error_envelope
from .guard import inspect_mcp_payload
from .runtime import BridgeContext

Scope = dict[str, Any]
Message = dict[str, Any]
ASGIApp = Callable[[Scope, Callable[[], Awaitable[Message]], Callable[[Message], Awaitable[None]]], Awaitable[None]]

current_principal: ContextVar[Principal | None] = ContextVar("bridge_current_principal", default=None)
current_request_id: ContextVar[str | None] = ContextVar("bridge_current_request_id", default=None)

REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
HEALTH_PATHS = frozenset({"/health", "/health/ready"})
HTTP_BODY_LIMIT_BYTES = 65536
AUTH_SUCCESS_AUDIT_INTERVAL_SECONDS = 60.0


def new_request_id() -> str:
    return "req-" + uuid.uuid4().hex[:20]


class _ReplayReceive:
    """Returns the already-read body once, then reports disconnect when the response has finished."""

    def __init__(self, body: bytes, finished: asyncio.Event) -> None:
        self._body = body
        self._finished = finished
        self._delivered = False

    async def __call__(self) -> Message:
        if not self._delivered:
            self._delivered = True
            return {"type": "http.request", "body": self._body, "more_body": False}
        await self._finished.wait()
        return {"type": "http.disconnect"}


class BridgeMiddleware:
    def __init__(self, inner: ASGIApp, *, context: BridgeContext, mcp_manager: Any) -> None:
        self.inner = inner
        self.context = context
        self.mcp_manager = mcp_manager
        self._last_success_audit: dict[str, float] = {}

    async def __call__(self, scope: Scope, receive: Callable[[], Awaitable[Message]], send: Callable[[Message], Awaitable[None]]) -> None:
        if scope["type"] != "http":
            await self.inner(scope, receive, send)
            return

        request_id = self._request_id(scope)
        finished = asyncio.Event()
        started = False
        cache_control = "no-store" if self._surface_for(scope.get("path", "")) is not None else None

        async def send_with_headers(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                headers["X-Request-Id"] = request_id
                headers.setdefault("X-Content-Type-Options", "nosniff")
                if cache_control is not None:
                    headers.setdefault("Cache-Control", cache_control)
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                finished.set()

        token = current_request_id.set(request_id)
        try:
            await self._dispatch(scope, receive, send_with_headers, request_id, finished)
        except Exception:
            self.context.logger.exception("unhandled request error", extra={"request_id": request_id})
            if not started:
                await self._send_error(send_with_headers, "internal_error", request_id, 500)
        finally:
            finished.set()
            current_request_id.reset(token)

    def _request_id(self, scope: Scope) -> str:
        supplied = Headers(scope=scope).getlist("x-request-id")
        if len(supplied) == 1 and REQUEST_ID_RE.match(supplied[0]):
            return supplied[0]
        return new_request_id()

    def _surface_for(self, path: str) -> str | None:
        if path == "/mcp":
            return "mcp"
        if path == "/admin/v1" or path.startswith("/admin/v1/"):
            return "admin"
        return None

    def _origin_allowed(self, headers: Headers) -> bool:
        origins = headers.getlist("origin")
        if not origins:
            return True
        if len(origins) != 1:
            return False
        base = self.context.settings.public_base_url
        if not base:
            return False
        return origins[0].rstrip("/") == base.rstrip("/")

    async def _dispatch(
        self,
        scope: Scope,
        receive: Callable[[], Awaitable[Message]],
        send: Callable[[Message], Awaitable[None]],
        request_id: str,
        finished: asyncio.Event,
    ) -> None:
        path = scope.get("path", "")
        method = scope.get("method", "GET")
        headers = Headers(scope=scope)

        if path in HEALTH_PATHS:
            await self.inner(scope, receive, send)
            return

        surface = self._surface_for(path)
        if method == "OPTIONS" or not self._origin_allowed(headers):
            await self._send_error(send, "forbidden", request_id, 403)
            return
        if surface is None:
            await self._send_error(send, "not_found", request_id, 404)
            return

        principal = await self._authenticate(headers, scope, surface, request_id, send)
        if principal is None:
            return

        scope.setdefault("state", {})
        scope["state"]["principal"] = principal
        scope["state"]["request_id"] = request_id

        if surface == "admin":
            # No admin operation exists in this phase; the surface is authenticated and authorized only.
            await self._send_error(send, "not_found", request_id, 404)
            return

        principal_token = current_principal.set(principal)
        try:
            await self._handle_mcp(scope, receive, send, principal, request_id, finished)
        finally:
            current_principal.reset(principal_token)

    async def _authenticate(
        self,
        headers: Headers,
        scope: Scope,
        surface: str,
        request_id: str,
        send: Callable[[Message], Awaitable[None]],
    ) -> Principal | None:
        token = parse_authorization(headers.getlist("authorization"))
        source = (scope.get("client") or ("unknown", 0))[0]
        if token is None:
            reason = "missing_authorization" if not headers.getlist("authorization") else "malformed_authorization"
            await run_in_threadpool(self._record_auth_failure, surface, request_id, None, reason, source)
            await self._send_error(send, "unauthenticated", request_id, 401, www_authenticate=True)
            return None

        parsed = tokens.parse_token(token)
        try:
            principal = await run_in_threadpool(self._resolve_and_audit, token, surface, request_id)
        except AuthFailure as failure:
            await run_in_threadpool(
                self._record_auth_failure,
                surface,
                request_id,
                failure.principal_id,
                failure.reason,
                source,
                parsed.key_id if parsed else None,
            )
            if failure.code == "forbidden":
                await self._send_error(send, "forbidden", request_id, 403)
            else:
                await self._send_error(send, "unauthenticated", request_id, 401, www_authenticate=True)
            return None
        return principal

    def _resolve_and_audit(self, token: str, surface: str, request_id: str) -> Principal:
        settings = self.context.settings
        with self.context.session_factory() as session:
            principal = resolve_bearer(session, settings=settings, token=token, surface=surface)
            now = time.monotonic()
            key = f"{principal.credential_id}:{surface}"
            last = self._last_success_audit.get(key)
            try:
                if last is None or now - last >= AUTH_SUCCESS_AUDIT_INTERVAL_SECONDS:
                    append_audit_event(
                        session,
                        keys=self.context.audit_keys,
                        key_version=self.context.audit_key_version,
                        action="security.authentication_succeeded",
                        outcome="allowed",
                        surface=surface,
                        request_id=request_id,
                        principal_id=principal.id,
                        principal_role=principal.role,
                        channel_key=principal.channel,
                        details={"auth_method": principal.auth_method, "credential_type": principal.credential_type},
                    )
                    self._last_success_audit[key] = now
                session.commit()
            except Exception:
                session.rollback()
                raise
        self.context.logger.info(
            "authentication succeeded",
            extra={
                "request_id": request_id,
                "surface": surface,
                "principal_id": str(principal.id),
                "principal_role": principal.role,
            },
        )
        return principal

    def _record_auth_failure(
        self,
        surface: str,
        request_id: str,
        principal_id: uuid.UUID | None,
        reason: str,
        source: str,
        key_id: str | None = None,
    ) -> None:
        details: dict[str, Any] = {"reason": reason, "source": source}
        if key_id is not None:
            details["key_id"] = key_id
        try:
            with self.context.session_factory() as session:
                append_audit_event(
                    session,
                    keys=self.context.audit_keys,
                    key_version=self.context.audit_key_version,
                    action="security.authentication_failed",
                    outcome="denied",
                    surface=surface,
                    request_id=request_id,
                    principal_id=principal_id,
                    details=details,
                )
                session.commit()
        except Exception:
            self.context.logger.exception("failed to record authentication failure", extra={"request_id": request_id})
        self.context.logger.warning(
            "authentication failed",
            extra={"request_id": request_id, "surface": surface, "outcome": "denied", "reason": reason},
        )

    async def _handle_mcp(
        self,
        scope: Scope,
        receive: Callable[[], Awaitable[Message]],
        send: Callable[[Message], Awaitable[None]],
        principal: Principal,
        request_id: str,
        finished: asyncio.Event,
    ) -> None:
        effective_receive = receive
        if scope.get("method") == "POST":
            body, outcome = await self._read_body(receive)
            if outcome == "too_large":
                await self._send_error(send, "payload_too_large", request_id, 413)
                return
            if outcome == "disconnect":
                return
            content_type = Headers(scope=scope).get("content-type", "").split(";")[0].strip().lower()
            if content_type == "application/json":
                try:
                    payload: Any = json.loads(body)
                except (ValueError, UnicodeDecodeError):
                    payload = None
                if payload is not None:
                    error = inspect_mcp_payload(
                        payload,
                        role=principal.role,
                        channel=principal.channel,
                        max_argument_bytes=self.context.settings.max_tool_argument_bytes,
                    )
                    if error is not None:
                        await self._record_denied_call(principal, error, request_id)
                        await self._send_error(send, error.code, request_id, error.status)
                        return
            effective_receive = _ReplayReceive(body, finished)

        await self.mcp_manager.handle_request(scope, effective_receive, send)

    async def _read_body(self, receive: Callable[[], Awaitable[Message]]) -> tuple[bytes, str]:
        chunks: list[bytes] = []
        size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return b"", "disconnect"
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > HTTP_BODY_LIMIT_BYTES:
                return b"", "too_large"
            chunks.append(chunk)
            if not message.get("more_body", False):
                return b"".join(chunks), "ok"

    async def _record_denied_call(self, principal: Principal, error: ApiError, request_id: str) -> None:
        def write() -> None:
            try:
                with self.context.session_factory() as session:
                    append_audit_event(
                        session,
                        keys=self.context.audit_keys,
                        key_version=self.context.audit_key_version,
                        action="mcp.tool_call_denied",
                        outcome="denied",
                        surface="mcp",
                        request_id=request_id,
                        principal_id=principal.id,
                        principal_role=principal.role,
                        channel_key=principal.channel,
                        details={"code": error.code},
                    )
                    session.commit()
            except Exception:
                self.context.logger.exception("failed to record denied tool call", extra={"request_id": request_id})

        await run_in_threadpool(write)

    async def _send_error(
        self,
        send: Callable[[Message], Awaitable[None]],
        code: str,
        request_id: str,
        status: int,
        *,
        www_authenticate: bool = False,
    ) -> None:
        headers = {"Cache-Control": "no-store"}
        if www_authenticate:
            headers["WWW-Authenticate"] = "Bearer"
        response = JSONResponse(error_envelope(code, request_id), status_code=status, headers=headers)

        async def discard() -> Message:
            return {"type": "http.disconnect"}

        await response({"type": "http"}, discard, send)
