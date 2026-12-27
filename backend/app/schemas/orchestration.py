from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class OrchestrationSettingsUpdate(BaseModel):
    enabled: bool | None = None
    autonomy_level: int | None = Field(default=None, ge=0, le=4)
    worker_interval_seconds: int | None = Field(default=None, ge=1, le=3600)
    max_concurrent_executions: int | None = Field(default=None, ge=1, le=50)
    max_attempts: int | None = Field(default=None, ge=1, le=10)
    stage_timeout_seconds: int | None = Field(default=None, ge=1, le=86400)
    retry_backoff_seconds: int | None = Field(default=None, ge=0, le=3600)
    min_rca_confidence: float | None = Field(default=None, ge=0, le=1)
    approval_wait_minutes: int | None = Field(default=None, ge=0, le=10080)
    lease_seconds: int | None = Field(default=None, ge=1, le=3600)


class WorkflowCancelRequest(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class OrchestrationTickRequest(BaseModel):
    now: datetime | None = None
    limit: int = Field(default=20, ge=1, le=200)
    include_discovery: bool = True


class WorkflowDecisionRead(BaseModel):
    stage: str | None = None
    action: str | None = None
    reasons: list[str] = []
    extra: dict[str, Any] = {}


class WorkflowTransitionRead(BaseModel):
    id: str
    sequence: int
    from_state: str | None
    to_state: str
    action: str
    actor_email: str
    autonomy_level: int
    duration_ms: int | None
    detail: dict[str, Any]
    created_at: datetime


class WorkflowDeadLetterRead(BaseModel):
    id: str
    run_id: str
    incident_id: str
    state: str
    reason: str
    attempts: int
    detail: dict[str, Any]
    created_at: datetime
    resolved_at: datetime | None
    resolved_by: str | None


class WorkflowRunRead(BaseModel):
    id: str
    reference: str
    incident_id: str
    incident_number: int | None = None
    incident_title: str | None = None
    incident_severity: str | None = None
    incident_status: str | None = None
    service_id: str | None = None
    service_name: str | None = None
    state: str
    state_label: str
    status: str
    autonomy_level: int
    autonomy_label: str
    priority: int
    group_key: str | None
    trigger: str
    investigation_id: str | None
    plan_id: str | None
    execution_run_id: str | None
    attempts: int
    max_attempts: int
    checkpoint: dict[str, Any]
    decision: dict[str, Any]
    report: dict[str, Any] | None
    last_error: str | None
    dead_letter_reason: str | None
    next_run_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
