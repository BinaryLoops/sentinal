"""Pre-dispatch authorization for MCP JSON-RPC payloads.

The MCP SDK validates protocol shapes; this module decides, before the request
reaches the SDK or the database, whether the authenticated principal may call
the requested tool with the given arguments.
"""

from __future__ import annotations

import json
from typing import Any

from .auth.policy import authorize_tool_call
from .errors import ApiError
from .tools.registry import TOOLS_BY_NAME


def inspect_mcp_payload(payload: Any, *, role: str, channel: str | None, max_argument_bytes: int) -> ApiError | None:
    """Return the first ApiError the payload triggers, or None when every call may proceed."""
    items = payload if isinstance(payload, list) else [payload]
    for item in items:
        if not isinstance(item, dict) or item.get("method") != "tools/call":
            continue
        params = item.get("params")
        if not isinstance(params, dict):
            continue
        name = params.get("name")
        arguments = params.get("arguments", {})
        if not isinstance(name, str) or not isinstance(arguments, dict):
            continue
        spec = TOOLS_BY_NAME.get(name)
        if spec is None:
            continue
        try:
            authorize_tool_call(role, channel, spec, arguments)
        except ApiError as exc:
            return exc
        serialized = json.dumps(arguments, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        if len(serialized) > max_argument_bytes:
            return ApiError("payload_too_large")
    return None
