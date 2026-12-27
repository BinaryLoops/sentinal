"""HTTP security middleware: request IDs, body-size limits, rate limiting and security headers."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from collections import defaultdict, deque

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import get_settings

logger = logging.getLogger("sentinel.security.http")

REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
AUTH_PATHS = {
    "/api/v1/auth/login",
    "/api/v1/auth/forgot-password",
    "/api/v1/auth/reset-password",
}
DOC_PATHS = {"/api/docs", "/api/redoc", "/api/openapi.json"}


class _BodyTooLarge(Exception):
    pass


class RateLimiter:
    """In-memory sliding-window limiter (per process). For multi-instance deployments put a
    shared limiter at the ingress (see docs/security-architecture.md)."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._hits[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(1, int(window_seconds - (now - bucket[0])) + 1)
                return False, retry_after
            bucket.append(now)
        return True, 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()


def _response_bytes(status: int, code: str, message: str, extra_headers: list[tuple[bytes, bytes]] | None = None) -> list[tuple[bytes, bytes]]:
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(_error_body(code, message))).encode())]
    headers.extend(extra_headers or [])
    return headers


def _error_body(code: str, message: str, details=None) -> bytes:
    return json.dumps({"error": {"code": code, "message": message, "details": details}}).encode("utf-8")


class SecurityMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        settings = get_settings()
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        supplied = headers.get("x-request-id", "")
        request_id = supplied if supplied and REQUEST_ID_PATTERN.match(supplied) else uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        path = scope.get("path", "")
        method = scope.get("method", "GET").upper()
        client = scope.get("client")
        client_host = client[0] if client else "unknown"
        if settings.trust_proxy_headers and headers.get("x-forwarded-for"):
            client_host = headers["x-forwarded-for"].split(",")[0].strip() or client_host

        base_headers = [
            (b"x-request-id", request_id.encode("latin-1")),
            (b"x-content-type-options", b"nosniff"),
            (b"x-frame-options", b"DENY"),
            (b"referrer-policy", b"no-referrer"),
            (b"permissions-policy", b"geolocation=(), camera=(), microphone=(), payment=()"),
            (b"cross-origin-opener-policy", b"same-origin"),
            (b"server", b"SENTINEL"),
        ]
        if settings.security_headers_enabled:
            if path in DOC_PATHS:
                base_headers.append((b"content-security-policy", b"frame-ancestors 'none'"))
            else:
                base_headers.append(
                    (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
                )
            if path.startswith("/api/") and path != "/api/openapi.json":
                base_headers.append((b"cache-control", b"no-store"))
        proto = headers.get("x-forwarded-proto", "")
        if settings.app_env == "production" or proto == "https":
            base_headers.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))

        if settings.rate_limit_enabled and method != "OPTIONS":
            auth_path = path in AUTH_PATHS
            limit = settings.auth_rate_limit_attempts if auth_path else settings.api_rate_limit_requests
            window = settings.auth_rate_limit_window_seconds if auth_path else settings.api_rate_limit_window_seconds
            auth_header = headers.get("authorization", "")
            identity = "anon"
            if auth_header.lower().startswith("bearer "):
                identity = "t:" + auth_header[7:20]
            key = f"{'auth' if auth_path else 'api'}:{client_host}:{identity if not auth_path else ''}:{path if auth_path else ''}"
            allowed, retry_after = limiter.check(key, limit, window)
            if not allowed:
                body = _error_body("rate_limited", "Too many requests. Please try again later.", {"retry_after": retry_after})
                resp_headers = [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"retry-after", str(retry_after).encode()),
                    *base_headers,
                ]
                await send({"type": "http.response.start", "status": 429, "headers": resp_headers})
                await send({"type": "http.response.body", "body": body})
                return

        max_bytes = settings.max_request_body_bytes
        content_length = headers.get("content-length")
        if content_length and content_length.isdigit() and int(content_length) > max_bytes:
            body = _error_body("payload_too_large", "Request body is too large.")
            await send({"type": "http.response.start", "status": 413, "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()), *base_headers]})
            await send({"type": "http.response.body", "body": body})
            return

        received = 0
        response_started = False

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > max_bytes:
                    raise _BodyTooLarge()
            return message

        async def send_with_headers(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                existing = {k.lower() for k, _ in message.get("headers", [])}
                extra = [(k, v) for k, v in base_headers if k not in existing]
                message = {**message, "headers": [*message.get("headers", []), *extra]}
            await send(message)

        try:
            await self.app(scope, limited_receive, send_with_headers)
        except _BodyTooLarge:
            if response_started:
                raise
            body = _error_body("payload_too_large", "Request body is too large.")
            await send({"type": "http.response.start", "status": 413, "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()), *base_headers]})
            await send({"type": "http.response.body", "body": body})
