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
from app.models.enums import WorkflowRunStatus, WorkflowState, str_enum


class OrchestrationSettings(TimestampMixin, Base):
    """Singleton configuration row (name='default') for the orchestrator."""

    __tablename__ = "orchestration_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    autonomy_level: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    worker_interval_seconds: Mapped[int] = mapped_column(Integer, default=5, server_default="5", nullable=False)
    max_concurrent_executions: Mapped[int] = mapped_column(Integer, default=2, server_default="2", nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, server_default="3", nullable=False)
    stage_timeout_seconds: Mapped[int] = mapped_column(Integer, default=300, server_default="300", nullable=False)
    retry_backoff_seconds: Mapped[int] = mapped_column(Integer, default=5, server_default="5", nullable=False)
    min_rca_confidence: Mapped[float] = mapped_column(Float, default=0.5, server_default="0.5", nullable=False)
    approval_wait_minutes: Mapped[int] = mapped_column(Integer, default=60, server_default="60", nullable=False)
    lease_seconds: Mapped[int] = mapped_column(Integer, default=60, server_default="60", nullable=False)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class WorkflowRun(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "workflow_runs"
    __table_args__ = (UniqueConstraint("incident_id", name="uq_workflow_runs_incident"),)

    number: Mapped[int] = mapped_column(Integer, Identity(), unique=True, nullable=False)
    incident_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    state: Mapped[WorkflowState] = mapped_column(
        str_enum(WorkflowState), default=WorkflowState.detected, nullable=False, index=True
    )
    status: Mapped[WorkflowRunStatus] = mapped_column(
        str_enum(WorkflowRunStatus), default=WorkflowRunStatus.active, nullable=False, index=True
    )
    autonomy_level: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=0, nullable=False, index=True)
    group_key: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    trigger: Mapped[str] = mapped_column(String(32), default="auto", nullable=False)
    investigation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("investigations.id", ondelete="SET NULL"), nullable=True
    )
    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("remediation_plans.id", ondelete="SET NULL"), nullable=True
    )
    execution_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("execution_runs.id", ondelete="SET NULL"), nullable=True
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    checkpoint: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    decision: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    report: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    dead_letter_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    next_run_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(120), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    cancelled_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    transitions: Mapped[list["WorkflowTransition"]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="WorkflowTransition.sequence",
    )
    dead_letters: Mapped[list["WorkflowDeadLetter"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def reference(self) -> str:
        return f"WF-{self.number:04d}"

    @property
    def terminal(self) -> bool:
        return self.status != WorkflowRunStatus.active


class WorkflowTransition(UUIDPrimaryKeyMixin, Base):
    """Append-only audit of every state change, retry, hold and escalation."""

    __tablename__ = "workflow_transitions"
    __table_args__ = (UniqueConstraint("run_id", "sequence", name="uq_workflow_transition_seq"),)

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    from_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_state: Mapped[str] = mapped_column(String(32), nullable=False)
    action: Mapped[str] = mapped_column(String(48), nullable=False)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_email: Mapped[str] = mapped_column(String(255), default="orchestrator", nullable=False)
    autonomy_level: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    detail: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(160), unique=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )

    run: Mapped["WorkflowRun"] = relationship(back_populates="transitions")


class WorkflowDeadLetter(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "workflow_dead_letters"

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    incident_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(String(64), nullable=False)
    detail: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    run: Mapped["WorkflowRun"] = relationship(back_populates="dead_letters")
