import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.tenancy import TenantScopedMixin
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import (
    RemediationActionStatus,
    RemediationActionType,
    RemediationApprovalStatus,
    RemediationExecutionStatus,
    RemediationPlanSource,
    RemediationPlanStatus,
    RemediationPolicyDecision,
    RemediationRiskLevel,
    str_enum,
)


class RemediationPolicy(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """Declarative guardrails evaluated deterministically before any plan is approved or run."""

    __tablename__ = "remediation_policies"

    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(String(1000), default="", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    priority: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    permitted_actions: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    restricted_resources: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    allowed_environments: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    max_risk_level: Mapped[RemediationRiskLevel] = mapped_column(
        str_enum(RemediationRiskLevel), default=RemediationRiskLevel.high, nullable=False
    )
    approval_risk_threshold: Mapped[RemediationRiskLevel] = mapped_column(
        str_enum(RemediationRiskLevel), default=RemediationRiskLevel.medium, nullable=False
    )
    approver_roles: Mapped[list] = mapped_column(
        JSONB, default=lambda: ["admin"], server_default='["admin"]', nullable=False
    )
    requester_roles: Mapped[list] = mapped_column(
        JSONB, default=lambda: ["admin", "operator"], server_default='["admin", "operator"]', nullable=False
    )
    allow_self_approval: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    max_operations_per_incident: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    max_operations_per_hour: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    maintenance_risk_level: Mapped[RemediationRiskLevel] = mapped_column(
        str_enum(RemediationRiskLevel), default=RemediationRiskLevel.medium, nullable=False
    )
    maintenance_windows: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    action_expiration_minutes: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    max_scale_replicas: Mapped[int] = mapped_column(Integer, default=6, nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class RemediationPlan(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "remediation_plans"

    number: Mapped[int] = mapped_column(Integer, Identity(), nullable=False, unique=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    incident_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    investigation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("investigations.id", ondelete="SET NULL"), nullable=True
    )
    policy_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("remediation_policies.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    root_cause_hypothesis: Mapped[str | None] = mapped_column(Text, nullable=True)
    hypothesis_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    hypothesis_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[RemediationPlanSource] = mapped_column(
        str_enum(RemediationPlanSource), default=RemediationPlanSource.deterministic, nullable=False
    )
    status: Mapped[RemediationPlanStatus] = mapped_column(
        str_enum(RemediationPlanStatus), default=RemediationPlanStatus.blocked, nullable=False, index=True
    )
    risk_level: Mapped[RemediationRiskLevel] = mapped_column(
        str_enum(RemediationRiskLevel), default=RemediationRiskLevel.medium, nullable=False, index=True
    )
    risk_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    risk_explanation: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    diagnosis_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_resources: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    preconditions: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    expected_outcomes: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    required_permissions: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    dependencies: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    rollback_strategy: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    verification_strategy: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    evidence_refs: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    policy_decision: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    validation_errors: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    context_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    incident_status_at_plan: Mapped[str] = mapped_column(String(32), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ai_proposal: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    rejected_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    executing_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    actions: Mapped[list["RemediationAction"]] = relationship(
        back_populates="plan", cascade="all, delete-orphan", order_by="RemediationAction.sequence"
    )
    approval: Mapped["RemediationApproval | None"] = relationship(
        back_populates="plan", cascade="all, delete-orphan", uselist=False
    )
    executions: Mapped[list["RemediationExecution"]] = relationship(
        back_populates="plan", cascade="all, delete-orphan"
    )

    @property
    def reference(self) -> str:
        return f"REM-{self.number:04d}"


class RemediationAction(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "remediation_actions"

    plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("remediation_plans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    action_type: Mapped[RemediationActionType] = mapped_column(
        str_enum(RemediationActionType), nullable=False
    )
    target_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_name: Mapped[str] = mapped_column(String(160), nullable=False)
    target_environment: Mapped[str | None] = mapped_column(String(32), nullable=True)
    target_tier: Mapped[str | None] = mapped_column(String(32), nullable=True)
    parameters: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    rationale: Mapped[str] = mapped_column(Text, default="", nullable=False)
    reversible: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    data_loss_potential: Mapped[str] = mapped_column(String(16), default="none", nullable=False)
    availability_impact: Mapped[str] = mapped_column(String(16), default="low", nullable=False)
    maintenance_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    estimated_duration_seconds: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    required_permissions: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    dependencies: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    risk_level: Mapped[RemediationRiskLevel] = mapped_column(
        str_enum(RemediationRiskLevel), default=RemediationRiskLevel.medium, nullable=False
    )
    risk_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    risk_explanation: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    validation_status: Mapped[str] = mapped_column(String(16), default="valid", nullable=False)
    validation_errors: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    status: Mapped[RemediationActionStatus] = mapped_column(
        str_enum(RemediationActionStatus), default=RemediationActionStatus.proposed, nullable=False
    )
    result: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    plan: Mapped[RemediationPlan] = relationship(back_populates="actions")


class RemediationApproval(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "remediation_approvals"
    __table_args__ = (UniqueConstraint("plan_id", name="uq_remediation_approvals_plan_id"),)

    plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("remediation_plans.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[RemediationApprovalStatus] = mapped_column(
        str_enum(RemediationApprovalStatus), default=RemediationApprovalStatus.pending, nullable=False
    )
    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    requested_by_email: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    approver_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approver_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_action: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    risk_explanation: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    expected_impact: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    rollback_plan: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    audit_ref: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    request_idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    decision_idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)

    plan: Mapped[RemediationPlan] = relationship(back_populates="approval")


class RemediationExecution(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "remediation_executions"

    plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("remediation_plans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("remediation_actions.id", ondelete="SET NULL"), nullable=True
    )
    adapter: Mapped[str] = mapped_column(String(64), nullable=False)
    simulated: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    status: Mapped[RemediationExecutionStatus] = mapped_column(
        str_enum(RemediationExecutionStatus), nullable=False
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    output: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    executed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    plan: Mapped[RemediationPlan] = relationship(back_populates="executions")


class RemediationAuditLog(UUIDPrimaryKeyMixin, Base):
    """Append-only audit trail for every remediation planning, policy, approval and execution event."""

    __tablename__ = "remediation_audit_log"

    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_email: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("remediation_plans.id", ondelete="SET NULL"), nullable=True, index=True
    )
    incident_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("incidents.id", ondelete="SET NULL"), nullable=True, index=True
    )
    details: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )


class ServiceConfigSnapshot(UUIDPrimaryKeyMixin, Base):
    """Known-good configuration version that ``restore_config`` may target."""

    __tablename__ = "service_config_snapshots"
    __table_args__ = (UniqueConstraint("service_id", "version_label", name="uq_config_snapshot_service_version"),)

    service_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("services.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version_label: Mapped[str] = mapped_column(String(64), nullable=False)
    checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    content: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    is_known_good: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ApprovedConfigChange(UUIDPrimaryKeyMixin, Base):
    """Pre-approved configuration change referenced by ``apply_config_change`` actions."""

    __tablename__ = "approved_config_changes"
    __table_args__ = (UniqueConstraint("service_id", "change_key", name="uq_config_change_service_key"),)

    service_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("services.id", ondelete="CASCADE"), nullable=False, index=True
    )
    change_key: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    patch: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    approved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
