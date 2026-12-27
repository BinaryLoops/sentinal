from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.common import ORMModel


class PlanGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Literal["deterministic", "ai"] = "deterministic"
    idempotency_key: str | None = Field(default=None, min_length=4, max_length=128)


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=1000)
    idempotency_key: str | None = Field(default=None, min_length=4, max_length=128)


class ExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str | None = Field(default=None, min_length=4, max_length=128)


class RemediationActionRead(ORMModel):
    id: uuid.UUID
    plan_id: uuid.UUID
    sequence: int
    action_type: str
    target_kind: str
    target_id: str | None
    target_name: str
    target_environment: str | None
    target_tier: str | None
    parameters: dict[str, Any]
    description: str
    rationale: str
    reversible: bool
    data_loss_potential: str
    availability_impact: str
    maintenance_required: bool
    estimated_duration_seconds: int
    required_permissions: list[str]
    dependencies: list[Any]
    risk_level: str
    risk_score: float
    risk_explanation: dict[str, Any]
    validation_status: str
    validation_errors: list[Any]
    status: str
    result: dict[str, Any] | None
    executed_at: datetime | None


class RemediationApprovalRead(ORMModel):
    id: uuid.UUID
    plan_id: uuid.UUID
    status: str
    requested_by: uuid.UUID | None
    requested_by_email: str
    requested_at: datetime
    approver_id: uuid.UUID | None
    approver_email: str | None
    decided_at: datetime | None
    expires_at: datetime
    decision_note: str | None
    requested_action: dict[str, Any]
    risk_explanation: dict[str, Any]
    expected_impact: dict[str, Any]
    rollback_plan: dict[str, Any]
    audit_ref: str


class RemediationExecutionRead(ORMModel):
    id: uuid.UUID
    plan_id: uuid.UUID
    action_id: uuid.UUID | None
    adapter: str
    simulated: bool
    status: str
    output: dict[str, Any]
    error_message: str | None
    started_at: datetime
    finished_at: datetime | None
    executed_by: uuid.UUID | None


class RemediationPlanRead(ORMModel):
    id: uuid.UUID
    reference: str
    number: int
    incident_id: uuid.UUID
    investigation_id: uuid.UUID | None
    policy_id: uuid.UUID | None
    title: str
    summary: str
    root_cause_hypothesis: str | None
    hypothesis_category: str | None
    hypothesis_confidence: float | None
    source: str
    status: str
    risk_level: str
    risk_score: float
    risk_explanation: dict[str, Any]
    diagnosis_confidence: float | None
    target_resources: list[Any]
    preconditions: list[Any]
    expected_outcomes: list[Any]
    required_permissions: list[Any]
    dependencies: list[Any]
    rollback_strategy: dict[str, Any]
    verification_strategy: list[Any]
    evidence_refs: list[Any]
    policy_decision: dict[str, Any]
    validation_errors: list[Any]
    incident_status_at_plan: str
    expires_at: datetime
    ai_proposal: dict[str, Any] | None
    created_by: uuid.UUID | None
    approved_by: uuid.UUID | None
    approved_at: datetime | None
    rejected_by: uuid.UUID | None
    rejected_at: datetime | None
    decision_note: str | None
    executing_started_at: datetime | None
    executed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    actions: list[RemediationActionRead] = Field(default_factory=list)
    approval: RemediationApprovalRead | None = None
    executions: list[RemediationExecutionRead] = Field(default_factory=list)


class RemediationPolicyRead(ORMModel):
    id: uuid.UUID
    name: str
    description: str
    enabled: bool
    priority: int
    permitted_actions: list[str]
    restricted_resources: list[str]
    allowed_environments: list[str]
    max_risk_level: str
    approval_risk_threshold: str
    approver_roles: list[str]
    requester_roles: list[str]
    allow_self_approval: bool
    max_operations_per_incident: int
    max_operations_per_hour: int
    maintenance_risk_level: str
    maintenance_windows: list[Any]
    action_expiration_minutes: int
    max_scale_replicas: int
    is_default: bool
    created_by: uuid.UUID | None
    updated_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class RemediationPolicyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    enabled: bool | None = None
    priority: int | None = Field(default=None, ge=0, le=10000)
    permitted_actions: list[str] | None = None
    restricted_resources: list[str] | None = None
    allowed_environments: list[str] | None = None
    max_risk_level: Literal["low", "medium", "high", "critical"] | None = None
    approval_risk_threshold: Literal["low", "medium", "high", "critical"] | None = None
    approver_roles: list[str] | None = None
    requester_roles: list[str] | None = None
    allow_self_approval: bool | None = None
    max_operations_per_incident: int | None = Field(default=None, ge=1, le=100)
    max_operations_per_hour: int | None = Field(default=None, ge=1, le=100)
    maintenance_risk_level: Literal["low", "medium", "high", "critical"] | None = None
    maintenance_windows: list[dict[str, Any]] | None = None
    action_expiration_minutes: int | None = Field(default=None, ge=1, le=100)
    max_scale_replicas: int | None = Field(default=None, ge=1, le=100)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Policy name is required.")
        return value


class RemediationPolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    enabled: bool | None = None
    priority: int | None = Field(default=None, ge=0, le=10000)
    permitted_actions: list[str] | None = None
    restricted_resources: list[str] | None = None
    allowed_environments: list[str] | None = None
    max_risk_level: Literal["low", "medium", "high", "critical"] | None = None
    approval_risk_threshold: Literal["low", "medium", "high", "critical"] | None = None
    approver_roles: list[str] | None = None
    requester_roles: list[str] | None = None
    allow_self_approval: bool | None = None
    max_operations_per_incident: int | None = Field(default=None, ge=1, le=100)
    max_operations_per_hour: int | None = Field(default=None, ge=1, le=100)
    maintenance_risk_level: Literal["low", "medium", "high", "critical"] | None = None
    maintenance_windows: list[dict[str, Any]] | None = None
    action_expiration_minutes: int | None = Field(default=None, ge=1, le=100)
    max_scale_replicas: int | None = Field(default=None, ge=1, le=100)


class RemediationAuditRead(ORMModel):
    id: uuid.UUID
    actor_id: uuid.UUID | None
    actor_email: str
    action: str
    entity_type: str
    entity_id: uuid.UUID | None
    plan_id: uuid.UUID | None
    incident_id: uuid.UUID | None
    details: dict[str, Any]
    created_at: datetime


class ConfigSnapshotCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_label: str = Field(min_length=1, max_length=64)
    content: dict[str, Any] = Field(default_factory=dict)
    is_known_good: bool = True


class ConfigSnapshotRead(ORMModel):
    id: uuid.UUID
    service_id: uuid.UUID
    version_label: str
    checksum: str
    content: dict[str, Any]
    is_known_good: bool
    created_by: uuid.UUID | None
    created_at: datetime


class ConfigChangeCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    change_key: str = Field(min_length=1, max_length=64)
    description: str = Field(default="", max_length=500)
    patch: dict[str, Any] = Field(default_factory=dict)
    approved: bool = False


class ConfigChangeRead(ORMModel):
    id: uuid.UUID
    service_id: uuid.UUID
    change_key: str
    description: str
    patch: dict[str, Any]
    approved: bool
    approved_by: uuid.UUID | None
    approved_at: datetime | None
    created_by: uuid.UUID | None
    created_at: datetime
