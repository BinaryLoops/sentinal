import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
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
    ExecutionRunStatus,
    ExecutionStepStatus,
    InfrastructureAdapterType,
    RollbackStatus,
    VerificationStatus,
    str_enum,
)


class InfrastructureBinding(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """Registered, admin-managed infrastructure endpoint for a typed execution adapter."""

    __tablename__ = "infrastructure_bindings"
    __table_args__ = (UniqueConstraint("name", name="uq_infrastructure_bindings_name"),)

    name: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    adapter_type: Mapped[InfrastructureAdapterType] = mapped_column(
        str_enum(InfrastructureAdapterType), nullable=False
    )
    target_kind: Mapped[str] = mapped_column(String(16), default="service", nullable=False)
    service_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("services.id", ondelete="CASCADE"), nullable=True, index=True
    )
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resource_ref: Mapped[str | None] = mapped_column(String(160), nullable=True)
    endpoint_url: Mapped[str] = mapped_column(String(500), nullable=False)
    health_path: Mapped[str] = mapped_column(String(120), default="/health", nullable=False)
    state_path: Mapped[str] = mapped_column(String(120), default="/_sentinel/state", nullable=False)
    allowed_operations: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    token_env: Mapped[str | None] = mapped_column(String(120), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class ExecutionRun(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """A persisted, resumable execution of one approved remediation plan.

    ``plan_id`` is unique: an approved plan can be executed at most once, which makes
    approval replay and duplicate action execution impossible at the database level.
    """

    __tablename__ = "execution_runs"
    __table_args__ = (UniqueConstraint("plan_id", name="uq_execution_runs_plan_id"),)

    number: Mapped[int] = mapped_column(Integer, Identity(), nullable=False, unique=True)
    plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("remediation_plans.id", ondelete="CASCADE"), nullable=False
    )
    incident_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    requested_by_email: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    status: Mapped[ExecutionRunStatus] = mapped_column(
        str_enum(ExecutionRunStatus), default=ExecutionRunStatus.pending, nullable=False, index=True
    )
    stage_message: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    timeout_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(80), nullable=True)
    lease_generation: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    cancel_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    recovery_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    authorization: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    validation: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    plan_digest: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    pre_state: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    post_state: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    verification_result: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    rollback_contract: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    rollback_status: Mapped[RollbackStatus] = mapped_column(
        str_enum(RollbackStatus), default=RollbackStatus.not_available, nullable=False
    )
    rollback_result: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    rollback_requested_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    rollback_requested_by_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    rollback_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rollback_finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    steps: Mapped[list["ExecutionStep"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="ExecutionStep.sequence"
    )
    logs: Mapped[list["ExecutionLog"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="ExecutionLog.created_at"
    )
    verification: Mapped["ExecutionVerification | None"] = relationship(
        back_populates="run", cascade="all, delete-orphan", uselist=False
    )

    @property
    def reference(self) -> str:
        return f"EXE-{self.number:04d}"


class ExecutionStep(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "execution_steps"
    __table_args__ = (UniqueConstraint("run_id", "sequence", name="uq_execution_steps_run_sequence"),)

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("execution_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    action_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("remediation_actions.id", ondelete="SET NULL"), nullable=True
    )
    action_type: Mapped[str] = mapped_column(String(48), nullable=False)
    adapter: Mapped[str] = mapped_column(String(48), default="simulated", nullable=False)
    operation: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    target: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    parameters: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    binding_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("infrastructure_bindings.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[ExecutionStepStatus] = mapped_column(
        str_enum(ExecutionStepStatus), default=ExecutionStepStatus.pending, nullable=False
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    timeout_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    result: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    rollback_operation: Mapped[str | None] = mapped_column(String(48), nullable=True)
    rollback_parameters: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    rollback_available: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    rollback_reason: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    rollback_status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    rollback_idempotency_key: Mapped[str | None] = mapped_column(String(160), unique=True, nullable=True)
    rollback_attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rollback_result: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    rollback_finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    run: Mapped[ExecutionRun] = relationship(back_populates="steps")


class ExecutionLog(UUIDPrimaryKeyMixin, Base):
    """Append-only execution log."""

    __tablename__ = "execution_logs"

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("execution_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    level: Mapped[str] = mapped_column(String(16), default="info", nullable=False)
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )

    run: Mapped[ExecutionRun] = relationship(back_populates="logs")


class ExecutionVerification(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "execution_verifications"
    __table_args__ = (UniqueConstraint("run_id", name="uq_execution_verifications_run_id"),)

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("execution_runs.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[VerificationStatus] = mapped_column(
        str_enum(VerificationStatus), default=VerificationStatus.pending, nullable=False
    )
    criteria: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    pre_state: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    post_state: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    telemetry: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    alerts: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    availability: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    outcome_confirmed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    regression_detected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    evidence: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    run: Mapped[ExecutionRun] = relationship(back_populates="verification")
