"""Per-request metadata used by security auditing, monitoring and rate limiting."""

from __future__ import annotations

from fastapi import Request

from app.core.config import get_settings


def client_ip(request: Request) -> str:
    settings = get_settings()
    if settings.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            candidate = forwarded.split(",")[0].strip()
            if candidate:
                return candidate[:64]
        real_ip = request.headers.get("x-real-ip", "").strip()
        if real_ip:
            return real_ip[:64]
    return (request.client.host if request.client else "unknown")[:64]


def request_id(request: Request) -> str:
    return str(getattr(request.state, "request_id", "") or "")[:64]


def user_agent(request: Request) -> str:
    return request.headers.get("user-agent", "")[:255]


def request_meta(request: Request):
    from app.services.auth_service import RequestMeta

    return RequestMeta(ip_address=client_ip(request), user_agent=user_agent(request), request_id=request_id(request))
