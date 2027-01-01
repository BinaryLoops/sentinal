"""Error catalogue and the bridge.v1 error envelope."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# code -> (HTTP status, constant safe message). Messages never include request
# data, SQL, stack traces or credentials.
ERROR_CATALOGUE: dict[str, tuple[int, str]] = {
    "invalid_input": (422, "Request validation failed."),
    "unauthenticated": (401, "Authentication is required."),
    "forbidden": (403, "You do not have permission to perform this action."),
    "agent_scope_denied": (403, "Agents may only access their own status."),
    "task_not_found": (404, "Task was not found."),
    "not_found": (404, "Resource was not found."),
    "method_not_allowed": (405, "This method is not allowed for this resource."),
    "invalid_transition": (409, "The resource is not in a state that allows this operation."),
    "idempotency_conflict": (409, "The idempotency key was already used with a different request."),
    "conflict": (409, "The request conflicts with the current state."),
    "review_required": (409, "An approved code review is required for this action."),
    "approval_expired": (409, "The approval has expired."),
    "rate_limited": (429, "Too many requests."),
    "payload_too_large": (413, "The request payload is too large."),
    "internal_error": (500, "An unexpected server error occurred."),
    # Phase 1 extension: a tool whose caller is authorised, but whose handler is
    # not built yet, answers with this code in an isError tool result.
    "not_implemented": (501, "This operation is not implemented yet."),
}


@dataclass
class ApiError(Exception):
    code: str
    details: dict[str, Any] = field(default_factory=dict)
    message: str | None = None

    def __post_init__(self) -> None:
        if self.code not in ERROR_CATALOGUE:
            raise ValueError(f"unknown error code: {self.code}")
        super().__init__(self.code)

    @property
    def status(self) -> int:
        return ERROR_CATALOGUE[self.code][0]

    @property
    def safe_message(self) -> str:
        return self.message or ERROR_CATALOGUE[self.code][1]


def error_envelope(code: str, request_id: str, details: dict[str, Any] | None = None, message: str | None = None) -> dict[str, Any]:
    status, default_message = ERROR_CATALOGUE[code]
    return {
        "error": {
            "code": code,
            "message": message or default_message,
            "details": details or {},
            "request_id": request_id,
        }
    }
