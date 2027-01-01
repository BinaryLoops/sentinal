"""MCP server definition and Streamable HTTP session manager.

Phase 2 executes the seven tools. An authorized `tools/call` runs the Phase 2
dispatcher (schema validation, channel isolation, idempotent replay, domain
service, audit event) inside one database transaction and returns the JSON body
as the tool result; catalogue errors become `isError` tool results carrying the
bridge error envelope. Denial-path audit events (e.g. cross-channel attempts)
are committed in their own transaction before the dispatcher's rollback, so
they survive the denial.
"""

from __future__ import annotations

import json
from typing import Any

from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, ListToolsResult, TextContent, Tool, ToolAnnotations

from . import __version__
from .auth.policy import authorize_tool_call
from .errors import ApiError, error_envelope
from .middleware import current_principal, current_request_id, new_request_id
from .runtime import BridgeContext
from .services.handlers import call_tool
from .tools.registry import TOOLS, TOOLS_BY_NAME, ToolSpec

SERVER_NAME = "sentinel-agent-bridge"
MAX_REQUEST_BODY_BYTES = 65536


def _to_mcp_tool(spec: ToolSpec) -> Tool:
    return Tool(
        name=spec.name,
        description=spec.description,
        input_schema=spec.input_schema,
        annotations=ToolAnnotations(
            read_only_hint=spec.read_only,
            destructive_hint=spec.destructive,
            idempotent_hint=spec.idempotent,
            open_world_hint=spec.open_world,
        ),
    )


def _tool_error(code: str, request_id: str, details: dict[str, Any] | None = None, message: str | None = None) -> CallToolResult:
    envelope = error_envelope(code, request_id, details=details, message=message)
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(envelope, separators=(",", ":")))],
        structured_content=envelope,
        is_error=True,
    )


def _tool_result(body: dict[str, Any]) -> CallToolResult:
    text = json.dumps(body, separators=(",", ":"))
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        structured_content=body,
        is_error=False,
    )


def build_mcp_server(context: BridgeContext) -> Server[Any]:
    async def on_list_tools(ctx: Any, params: Any) -> ListToolsResult:
        principal = current_principal.get()
        if principal is None:
            raise ApiError("unauthenticated")
        tools = [_to_mcp_tool(spec) for spec in TOOLS if principal.role in spec.roles]
        return ListToolsResult(tools=tools)

    async def on_call_tool(ctx: Any, params: Any) -> CallToolResult:
        request_id = current_request_id.get() or new_request_id()
        principal = current_principal.get()
        if principal is None:
            return _tool_error("unauthenticated", request_id)
        spec = TOOLS_BY_NAME.get(params.name)
        if spec is None:
            return _tool_error("not_found", request_id)
        arguments = params.arguments or {}
        try:
            authorize_tool_call(principal.role, principal.channel, spec, arguments)
        except ApiError as exc:
            return _tool_error(exc.code, request_id, details=exc.details, message=exc.safe_message)

        try:
            with context.session_factory.begin() as session:
                body = call_tool(
                    session,
                    context.settings,
                    principal=principal,
                    spec=spec,
                    arguments=arguments,
                    request_id=request_id,
                )
        except ApiError as exc:
            return _tool_error(exc.code, request_id, details=exc.details, message=exc.safe_message)
        except Exception:
            context.logger.exception("tool call failed", extra={"request_id": request_id, "tool": spec.name})
            return _tool_error("internal_error", request_id)
        return _tool_result(body)

    return Server(
        SERVER_NAME,
        version=__version__,
        instructions="SENTINEL Agent Communication Bridge. Use the tools you are authorized for.",
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )


def _transport_security(context: BridgeContext) -> TransportSecuritySettings:
    settings = context.settings
    base = settings.public_base_url
    if settings.is_production and base:
        from urllib.parse import urlsplit

        parts = urlsplit(base)
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        return TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[host],
            allowed_origins=[base.rstrip("/")],
        )
    return TransportSecuritySettings(enable_dns_rebinding_protection=False)


def build_session_manager(server: Server[Any], context: BridgeContext) -> StreamableHTTPSessionManager:
    return StreamableHTTPSessionManager(
        app=server,
        json_response=True,
        stateless=True,
        security_settings=_transport_security(context),
        max_request_body_size=MAX_REQUEST_BODY_BYTES,
    )
