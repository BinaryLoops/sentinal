"""The seven MCP tool definitions from api-contract.md section 3, with their role matrix."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

AGENT_ROLES = frozenset({"m16_agent", "m17_agent"})
STATUS_ROLES = frozenset({"m16_agent", "m17_agent", "coordinator"})

_IDEMPOTENCY_KEY: dict[str, Any] = {"type": "string", "pattern": "^[A-Za-z0-9_.:-]{8,160}$"}
_TASK_ID: dict[str, Any] = {"type": "string", "format": "uuid"}
_SHA: dict[str, Any] = {"type": "string", "pattern": "^[0-9a-f]{7,40}$"}
_REPOSITORY: dict[str, Any] = {"type": "string", "pattern": "^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$"}
_PATH_LIST = {"type": "array", "maxItems": 50, "items": {"type": "string", "minLength": 1, "maxLength": 500}}


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]
    roles: frozenset[str]
    read_only: bool
    idempotent: bool
    destructive: bool = False
    open_world: bool = False


TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="get_agent_status",
        description=(
            "Return the caller's agent status: current task, recent progress reports, blockers, "
            "reviews and approvals. A coordinator may request both agents or one."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "agent": {
                    "type": "string",
                    "enum": ["m16", "m17"],
                    "description": (
                        "Coordinator only: restrict the response to one agent. Agents must omit it "
                        "or pass their own agent id."
                    ),
                }
            },
            "additionalProperties": False,
        },
        roles=STATUS_ROLES,
        read_only=True,
        idempotent=True,
    ),
    ToolSpec(
        name="get_next_task",
        description="Claim the next pending task assigned to the caller's channel, or return the task already in progress.",
        input_schema={
            "type": "object",
            "properties": {"idempotency_key": _IDEMPOTENCY_KEY},
            "required": ["idempotency_key"],
            "additionalProperties": False,
        },
        roles=AGENT_ROLES,
        read_only=False,
        idempotent=True,
    ),
    ToolSpec(
        name="submit_progress",
        description="Append a progress report to the caller's task that is in progress.",
        input_schema={
            "type": "object",
            "properties": {
                "task_id": _TASK_ID,
                "idempotency_key": _IDEMPOTENCY_KEY,
                "summary": {"type": "string", "minLength": 1, "maxLength": 2000},
                "percent": {"type": ["integer", "null"], "minimum": 0, "maximum": 100},
                "branch": {"type": "string", "maxLength": 200},
                "commit_sha": _SHA,
                "files_touched": _PATH_LIST,
                "tests_run": {"type": "string", "maxLength": 500},
                "next_step": {"type": "string", "maxLength": 1000},
            },
            "required": ["task_id", "idempotency_key", "summary"],
            "additionalProperties": False,
        },
        roles=AGENT_ROLES,
        read_only=False,
        idempotent=True,
    ),
    ToolSpec(
        name="submit_test_results",
        description="Record a structured test run result for the caller's task in progress or review.",
        input_schema={
            "type": "object",
            "properties": {
                "task_id": _TASK_ID,
                "idempotency_key": _IDEMPOTENCY_KEY,
                "command": {"type": "string", "minLength": 1, "maxLength": 500},
                "result": {"type": "string", "enum": ["passed", "failed", "error"]},
                "exit_code": {"type": "integer", "minimum": 0, "maximum": 255},
                "counts": {
                    "type": "object",
                    "properties": {
                        "total": {"type": "integer", "minimum": 1},
                        "passed": {"type": "integer", "minimum": 0},
                        "failed": {"type": "integer", "minimum": 0},
                        "skipped": {"type": "integer", "minimum": 0},
                        "errors": {"type": "integer", "minimum": 0},
                    },
                    "required": ["total", "passed", "failed", "skipped", "errors"],
                    "additionalProperties": False,
                },
                "duration_seconds": {"type": "number", "minimum": 0, "maximum": 86400},
                "commit_sha": _SHA,
                "log_excerpt": {"type": "string", "maxLength": 4000},
                "artifact_refs": {
                    "type": "array",
                    "maxItems": 20,
                    "items": {"type": "string", "minLength": 1, "maxLength": 500},
                },
            },
            "required": ["task_id", "idempotency_key", "command", "result", "counts"],
            "additionalProperties": False,
        },
        roles=AGENT_ROLES,
        read_only=False,
        idempotent=True,
    ),
    ToolSpec(
        name="request_code_review",
        description="Submit a commit for human code review and move the caller's task to review.",
        input_schema={
            "type": "object",
            "properties": {
                "task_id": _TASK_ID,
                "idempotency_key": _IDEMPOTENCY_KEY,
                "summary": {"type": "string", "minLength": 1, "maxLength": 2000},
                "repository": _REPOSITORY,
                "commit_sha": _SHA,
                "branch": {"type": "string", "maxLength": 200},
                "files": _PATH_LIST,
            },
            "required": ["task_id", "idempotency_key", "summary", "repository", "commit_sha"],
            "additionalProperties": False,
        },
        roles=AGENT_ROLES,
        read_only=False,
        idempotent=True,
    ),
    ToolSpec(
        name="report_blocker",
        description="Report a blocker on the caller's task and state what is needed to unblock it.",
        input_schema={
            "type": "object",
            "properties": {
                "task_id": _TASK_ID,
                "idempotency_key": _IDEMPOTENCY_KEY,
                "severity": {"type": "string", "enum": ["low", "medium", "high", "critical"]},
                "needs": {"type": "string", "enum": ["clarification", "access", "dependency", "environment", "other"]},
                "summary": {"type": "string", "minLength": 1, "maxLength": 500},
                "details": {"type": "string", "maxLength": 4000},
            },
            "required": ["task_id", "idempotency_key", "severity", "needs", "summary"],
            "additionalProperties": False,
        },
        roles=AGENT_ROLES,
        read_only=False,
        idempotent=True,
    ),
    ToolSpec(
        name="request_approval",
        description="Create a single-use approval gate for a git commit, merge or deploy. It never approves the action.",
        input_schema={
            "type": "object",
            "properties": {
                "task_id": _TASK_ID,
                "idempotency_key": _IDEMPOTENCY_KEY,
                "action_type": {"type": "string", "enum": ["git_commit", "git_merge", "deploy"]},
                "repository": _REPOSITORY,
                "branch": {"type": "string", "maxLength": 200},
                "target_branch": {"type": "string", "maxLength": 200},
                "environment": {"type": "string", "pattern": "^[a-z0-9][a-z0-9_-]{1,39}$"},
                "commit_sha": _SHA,
                "justification": {"type": "string", "minLength": 1, "maxLength": 4000},
                "plan_summary": {"type": "string", "minLength": 1, "maxLength": 4000},
            },
            "required": ["task_id", "idempotency_key", "action_type", "repository", "justification", "plan_summary"],
            "additionalProperties": False,
        },
        roles=AGENT_ROLES,
        read_only=False,
        idempotent=True,
    ),
)

TOOLS_BY_NAME: dict[str, ToolSpec] = {tool.name: tool for tool in TOOLS}
