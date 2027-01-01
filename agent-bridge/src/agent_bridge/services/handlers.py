"""MCP tools/call dispatcher (Phase 2).

Runs one tool call end to end inside a single database transaction: schema
validation, authorization (Phase 1 policy runs before this in mcp_server),
idempotent replay, the domain service, a chain-appended audit event and
idempotency bookkeeping. Catalogue errors become MCP tool errors carrying the
bridge error envelope; unexpected exceptions are logged and returned as
`internal_error`.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from ..audit.chain import append_audit_event
from ..config import Settings
from ..errors import ApiError
from ..tools.registry import ToolSpec
from . import idempotency, tasks
from .validation import validate_tool_arguments

logger = logging.getLogger("agent_bridge.handlers")

_TASK_TOOLS = {
    "get_next_task",
    "submit_progress",
    "submit_test_results",
    "request_code_review",
    "report_blocker",
    "request_approval",
}


def _agent_identity(principal: Any) -> tuple[str, str]:
    """Agent key and channel key for an agent principal (they are the same value)."""
    channel = principal.channel or ""
    return channel, channel


def call_tool(
    session: Session,
    settings: Settings,
    *,
    principal: Any,
    spec: ToolSpec,
    arguments: dict[str, Any],
    request_id: str | None,
) -> dict[str, Any]:
    """Execute one authorized tool call; the caller owns the transaction."""
    args = validate_tool_arguments(spec, arguments)

    if spec.read_only:
        return _call_read_only(session, settings, principal=principal, spec=spec, args=args, request_id=request_id)
    return _call_mutating(session, settings, principal=principal, spec=spec, args=args, request_id=request_id)


def _audit_success(
    session: Session,
    settings: Settings,
    principal: Any,
    *,
    action: str,
    request_id: str | None,
    resource_type: str,
    resource_id: str | None,
    details: dict[str, Any] | None = None,
    task_id: Any = None,
) -> None:
    agent_key, channel_key = _agent_identity(principal)
    append_audit_event(
        session,
        keys=settings.audit_keys(),
        key_version=settings.audit_hmac_key_version,
        action=action,
        outcome="success",
        surface="mcp",
        request_id=request_id,
        principal_id=principal.id,
        principal_role=principal.role,
        channel_key=channel_key,
        task_id=task_id,
        resource_type=resource_type,
        resource_id=resource_id,
        details=details,
    )


def _call_read_only(
    session: Session,
    settings: Settings,
    *,
    principal: Any,
    spec: ToolSpec,
    args: dict[str, Any],
    request_id: str | None,
) -> dict[str, Any]:
    if spec.name != "get_agent_status":
        raise ApiError("not_implemented")
    agent_key, channel_key = _agent_identity(principal)
    result = tasks.get_agent_status(
        session,
        settings,
        principal_id=principal.id,
        role=principal.role,
        agent_key=agent_key or None,
        channel_key=channel_key or None,
        agent_filter=args.get("agent"),
        request_id=request_id,
    )
    body = {"request_id": request_id, **result}
    _audit_success(
        session,
        settings,
        principal,
        action="mcp.get_agent_status",
        request_id=request_id,
        resource_type="agent_status",
        resource_id=args.get("agent"),
    )
    return body


def _call_mutating(
    session: Session,
    settings: Settings,
    *,
    principal: Any,
    spec: ToolSpec,
    args: dict[str, Any],
    request_id: str | None,
) -> dict[str, Any]:
    if spec.name not in _TASK_TOOLS:
        raise ApiError("not_implemented")

    agent_key, channel_key = _agent_identity(principal)
    idempotency_key = args["idempotency_key"]
    hash_value = idempotency.request_hash(spec.name, args)

    replay = idempotency.lookup(
        session,
        principal_id=principal.id,
        tool_name=spec.name,
        idempotency_key=idempotency_key,
        hash_value=hash_value,
        now=_utcnow(),
    )
    if replay is not None:
        # Stored bodies carry the first call's request_id; replays answer the
        # same body under the current request id.
        return {**replay, "request_id": request_id}

    common = {
        "principal_id": principal.id,
        "role": principal.role,
        "agent_key": agent_key,
        "channel_key": channel_key,
        "idempotency_key": idempotency_key,
        "request_id": request_id,
    }
    service_args = {key: value for key, value in args.items() if key != "idempotency_key"}

    if spec.name == "get_next_task":
        result_body = tasks.claim_next_task(session, settings, **common)
    elif spec.name == "submit_progress":
        result_body = tasks.submit_progress(session, settings, **common, **service_args)
    elif spec.name == "submit_test_results":
        result_body = tasks.submit_test_results(session, settings, **common, **service_args)
    elif spec.name == "request_code_review":
        result_body = tasks.request_code_review(session, settings, **common, **service_args)
    elif spec.name == "report_blocker":
        result_body = tasks.report_blocker(session, settings, **common, **service_args)
    else:
        result_body = tasks.request_approval(session, settings, **common, **service_args)

    body = {"request_id": request_id, **result_body}
    idempotency.store(
        session,
        principal_id=principal.id,
        tool_name=spec.name,
        idempotency_key=idempotency_key,
        hash_value=hash_value,
        response_body=body,
        retention_hours=settings.idempotency_retention_hours,
        now=_utcnow(),
    )
    _audit_success(
        session,
        settings,
        principal,
        action=f"mcp.{spec.name}",
        request_id=request_id,
        resource_type="tool_call",
        resource_id=spec.name,
        task_id=None,
        details={"idempotency_key": idempotency_key},
    )
    return body


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)
