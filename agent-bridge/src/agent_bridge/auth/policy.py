"""Role, credential-type and surface rules.

Pre-dispatch authorization failures raise ApiError with the HTTP status from the
error catalogue: `forbidden` for a role outside a tool's or surface's matrix and
`agent_scope_denied` for an agent naming the other agent.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import ColumnElement, true

from ..errors import ApiError
from ..tools.registry import TOOLS_BY_NAME, ToolSpec

ROLES = ("m16_agent", "m17_agent", "coordinator", "admin", "approver")
MCP_SURFACE_ROLES = frozenset({"m16_agent", "m17_agent", "coordinator"})
ADMIN_SURFACE_ROLES = frozenset({"admin", "approver"})
SURFACE_ROLES: dict[str, frozenset[str]] = {"mcp": MCP_SURFACE_ROLES, "admin": ADMIN_SURFACE_ROLES}
CREDENTIAL_TYPE_BY_ROLE: dict[str, str] = {
    "m16_agent": "agent_bearer",
    "m17_agent": "agent_bearer",
    "coordinator": "oauth_access",
    "admin": "admin_bearer",
    "approver": "approver_bearer",
}
CHANNEL_BY_ROLE: dict[str, str] = {"m16_agent": "m16", "m17_agent": "m17"}
REQUIRED_SCOPE_BY_SURFACE: dict[str, str] = {"mcp": "bridge.status.read"}
MUTATING_TOOL_NAMES: frozenset[str] = frozenset(tool.name for tool in TOOLS_BY_NAME.values() if not tool.read_only)


def role_allowed_on_surface(role: str, surface: str) -> bool:
    return role in SURFACE_ROLES.get(surface, frozenset())


def channel_for_role(role: str) -> str | None:
    return CHANNEL_BY_ROLE.get(role)


def authorize_tool_call(principal_role: str, channel: str | None, tool: ToolSpec, arguments: dict[str, Any]) -> None:
    """Raise ApiError when this principal may not call this tool with these arguments."""
    if principal_role not in tool.roles:
        raise ApiError("forbidden")
    if tool.name == "get_agent_status" and channel is not None:
        requested = arguments.get("agent")
        if isinstance(requested, str) and requested != channel:
            raise ApiError("agent_scope_denied")


def channel_clause(column: ColumnElement[Any], role: str, channel: str | None) -> ColumnElement[bool]:
    """The channel predicate every task-scoped query applies.

    Agents are restricted to their own channel; the coordinator sees both.
    Unknown roles match nothing (fail closed).
    """
    if role in ("m16_agent", "m17_agent"):
        if channel is None:
            return column.in_([])
        return column == channel
    if role == "coordinator":
        return true()
    return column.in_([])
