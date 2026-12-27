from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import (
    ExecutionRunStatus,
    ExecutionStepStatus,
    InfrastructureAdapterType,
    RollbackStatus,
    VerificationStatus,
)
from app.schemas.common import ORMModel

BINDING_NAME_RE = r"^[A-Za-z0-9][A-Za-z0-9 _.:-]{0,79}$"


class InfrastructureBindingCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80, pattern=BINDING_NAME_RE)
    adapter_type: InfrastructureAdapterType
    target_kind: Literal["service", "container"] = "service"
    service_id: uuid.UUID | None = None
    target_id: str | None = Field(default=None, max_length=64)
    resource_ref: str | None = Field(default=None, max_length=200)
    endpoint_url: str = Field(min_length=4, max_length=500)
    health_path: str = Field(default="/health", max_length=200)
    state_path: str = Field(default="/_sentinel/state", max_length=200)
    allowed_operations: list[str] = Field(default_factory=list)
    token_env: str | None = Field(default=None, max_length=120, pattern=r"^[A-Z][A-Z0-9_]{1,119}$")
    enabled: bool = True

    @field_validator("health_path", "state_path")
    @classmethod
    def _path(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned.startswith("/") or ".." in cleaned or "://" in cleaned or "?" in cleaned or " " in cleaned:
            raise ValueError("Path must be an absolute URL path without query strings or traversal")
        return cleaned


class InfrastructureBindingUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=80, pattern=BINDING_NAME_RE)
    target_kind: Literal["service", "container"] | None = None
    service_id: uuid.UUID | None = None
    target_id: str | None = Field(default=None, max_length=64)
    resource_ref: str | None = Field(default=None, max_length=200)
    endpoint_url: str | None = Field(default=None, min_length=4, max_length=500)
    health_path: str | None = Field(default=None, max_length=200)
    state_path: str | None = Field(default=None, max_length=200)
    allowed_operations: list[str] | None = None
    token_env: str | None = Field(default=None, max_length=120, pattern=r"^[A-Z][A-Z0-9_]{1,119}$")
    enabled: bool | None = None

    @field_validator("health_path", "state_path")
    @classmethod
    def _path(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned.startswith("/") or ".." in cleaned or "://" in cleaned or "?" in cleaned or " " in cleaned:
            raise ValueError("Path must be an absolute URL path without query strings or traversal")
        return cleaned


class InfrastructureBindingRead(ORMModel):
    id: uuid.UUID
    name: str
    adapter_type: InfrastructureAdapterType
    target_kind: str
    service_id: uuid.UUID | None
    target_id: str | None
    resource_ref: str | None
    endpoint_url: str
    health_path: str
    state_path: str
    allowed_operations: list[str]
    token_env: str | None
    enabled: bool
    created_by: uuid.UUID | None
    updated_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class ExecutionRunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str | None = Field(default=None, min_length=4, max_length=160)
    timeout_seconds: int | None = Field(default=None, ge=5, le=3600)


class ExecutionCancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=500)


class ExecutionRollbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=500)


class ExecutionStepRead(ORMModel):
    id: uuid.UUID
    run_id: uuid.UUID
    sequence: int
    action_id: uuid.UUID | None
    action_type: str
    adapter: str
    operation: str
    target: dict[str, Any]
    parameters: dict[str, Any]
    binding_id: uuid.UUID | None
    status: ExecutionStepStatus
    attempts: int
    idempotency_key: str
    timeout_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    result: dict[str, Any] | None
    error_message: str | None
    rollback_operation: str | None
    rollback_parameters: dict[str, Any] | None
    rollback_available: bool
    rollback_reason: str | None
    rollback_status: str
    rollback_idempotency_key: str | None
    rollback_attempts: int
    rollback_result: dict[str, Any] | None
    rollback_finished_at: datetime | None


class ExecutionLogRead(ORMModel):
    id: uuid.UUID
    run_id: uuid.UUID
    level: str
    stage: str
    message: str
    details: dict[str, Any]
    created_at: datetime


class ExecutionVerificationRead(ORMModel):
    id: uuid.UUID
    run_id: uuid.UUID
    status: VerificationStatus
    criteria: list[dict[str, Any]]
    pre_state: dict[str, Any]
    post_state: dict[str, Any]
    telemetry: dict[str, Any]
    alerts: dict[str, Any]
    availability: dict[str, Any]
    outcome_confirmed: bool
    regression_detected: bool
    evidence: dict[str, Any]
    summary: str
    duration_ms: int | None
    created_at: datetime
    updated_at: datetime


class ExecutionRunRead(ORMModel):
    id: uuid.UUID
    number: int
    reference: str
    plan_id: uuid.UUID
    plan_reference: str | None = None
    incident_id: uuid.UUID
    idempotency_key: str | None
    requested_by: uuid.UUID | None
    requested_by_email: str
    status: ExecutionRunStatus
    stage_message: str
    timeout_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    lease_owner: str | None
    lease_expires_at: datetime | None
    cancel_requested: bool
    recovery_verified: bool
    authorization: dict[str, Any]
    validation: dict[str, Any]
    pre_state: dict[str, Any] | None
    post_state: dict[str, Any] | None
    verification_result: dict[str, Any] | None
    rollback_contract: dict[str, Any]
    rollback_status: RollbackStatus
    rollback_result: dict[str, Any] | None
    rollback_requested_by_email: str | None
    rollback_started_at: datetime | None
    rollback_finished_at: datetime | None
    plan_digest: str | None
    error_message: str | None
    steps: list[ExecutionStepRead]
    logs: list[ExecutionLogRead] = Field(default_factory=list)
    verification: ExecutionVerificationRead | None = None
    created_at: datetime
    updated_at: datetime
