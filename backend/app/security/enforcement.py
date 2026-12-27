"""Router-level authorization enforcement (deny by default)."""

from __future__ import annotations

import logging

from fastapi import Request

from app.api.deps import DbSession, authenticate_request
from app.core.exceptions import ForbiddenError, PasswordChangeRequiredError
from app.core.request_context import request_meta
from app.security.permissions import has_permission
from app.security.route_policy import PASSWORD_CHANGE_ALLOWED, policy_for, route_key
from app.services.security_audit import SecurityAuditService
from app.services.security_monitor import SecurityMonitor

logger = logging.getLogger("sentinel.security.enforcement")


def enforce_route_permission(request: Request, db: DbSession) -> None:
    endpoint = request.scope.get("endpoint")
    if endpoint is None:
        return
    policy = policy_for(endpoint)
    if policy is None:
        logger.error("Endpoint %s has no access policy; denying", route_key(endpoint))
        raise ForbiddenError("This endpoint is not permitted")
    public, permission = policy
    if public:
        return
    user = authenticate_request(request, db)
    key = route_key(endpoint)
    if getattr(user, "must_change_password", False) and key not in PASSWORD_CHANGE_ALLOWED:
        raise PasswordChangeRequiredError("You must change your password before continuing")
    if permission is None:
        return
    if has_permission(user, permission):
        return

    meta = request_meta(request)
    role = getattr(user, "active_role", None) or user.role
    SecurityAuditService(db).record_committed(
        event_type="authz.denied",
        outcome="denied",
        severity="warning",
        actor=user,
        actor_role=role,
        ip_address=meta.ip_address,
        user_agent=meta.user_agent,
        request_id=meta.request_id,
        resource_type="endpoint",
        resource_id=key,
        details={
            "required_permission": permission.value,
            "method": request.method,
            "path": request.url.path,
        },
    )
    SecurityMonitor(db).record_committed(
        "authorization_denied",
        severity="medium",
        description=f"{user.email} was denied access to {request.method} {request.url.path}",
        dedup_key=f"authz-denied:{user.id}:{key}",
        evidence={
            "user_id": str(user.id),
            "email": user.email,
            "role": role,
            "required_permission": permission.value,
            "endpoint": key,
            "ip": meta.ip_address,
            "path": request.url.path,
        },
    )
    raise ForbiddenError("You do not have permission to perform this action")
