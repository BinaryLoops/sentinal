"""Validation of tool arguments against the registry JSON schemas."""

from __future__ import annotations

import json
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema import FormatChecker

from ..errors import ApiError
from ..tools.registry import ToolSpec

_FORMAT_CHECKER = FormatChecker()


def canonical_request_bytes(tool_name: str, arguments: dict[str, Any]) -> bytes:
    """Stable byte serialization of a tool call for idempotency hashing."""
    payload = {"tool": tool_name, "arguments": arguments}
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def validate_tool_arguments(spec: ToolSpec, arguments: dict[str, Any]) -> dict[str, Any]:
    """Return the arguments when they match the tool schema, else raise 422 invalid_input."""
    validator = Draft202012Validator(spec.input_schema, format_checker=_FORMAT_CHECKER)
    errors = sorted(validator.iter_errors(arguments), key=lambda error: list(error.absolute_path))
    if errors:
        first = errors[0]
        location = "/".join(str(part) for part in first.absolute_path) or "(root)"
        raise ApiError("invalid_input", details={"fields": [{"path": location, "message": first.message}]})
    return arguments
