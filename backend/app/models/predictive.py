import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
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


class BehaviorProfile(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """Learned behaviour profile for one metric of an infrastructure target."""

    __tablename__ = "predictive_profiles"
    __table_args__ = (UniqueConstraint("organization_id", "target_id", "metric", name="uq_predictive_profiles_target_metric"),)

    target_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("infra_targets.id", ondelete="CASCADE"), nullable=False, index=True)
    metric: Mapped[str] = mapped_column(String(64), nullable=False)
    sample_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    window_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    window_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    algorithm_version: Mapped[str] = mapped_column(String(32), default="m11-v1", nullable=False)
    profile: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class PredictiveRisk(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """Advisory prediction of a future failure/capacity risk. Never opens an incident."""

    __tablename__ = "predictive_risks"

    target_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("infra_targets.id", ondelete="CASCADE"), nullable=True, index=True
    )
    service_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("services.id", ondelete="SET NULL"), nullable=True, index=True
    )
    risk_type: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    metric: Mapped[str] = mapped_column(String(64), nullable=False)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    probability: Mapped[float] = mapped_column(Float, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    horizon_hours: Mapped[int] = mapped_column(Integer, nullable=False)
    predicted_value: Mapped[float] = mapped_column(Float, nullable=False)
    threshold: Mapped[float] = mapped_column(Float, nullable=False)
    lower_bound: Mapped[float | None] = mapped_column(Float, nullable=True)
    upper_bound: Mapped[float | None] = mapped_column(Float, nullable=True)
    predicted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False, index=True)
    method: Mapped[str] = mapped_column(String(48), nullable=False)
    model_version: Mapped[str] = mapped_column(String(64), default="m11-deterministic-v1", nullable=False)
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution_note: Mapped[str] = mapped_column(String(500), default="", nullable=False)


class PredictiveAnomaly(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """Stored result of a multivariate, seasonality-aware anomaly assessment."""

    __tablename__ = "predictive_anomalies"

    target_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("infra_targets.id", ondelete="CASCADE"), nullable=False, index=True)
    verdict: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    severity: Mapped[str | None] = mapped_column(String(16), nullable=True)
    dominant_metric: Mapped[str | None] = mapped_column(String(64), nullable=True)
    suppressed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    method: Mapped[str] = mapped_column(String(48), default="robust_seasonal_multivariate", nullable=False)
    context: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class PredictiveModel(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """Registry entry describing a predictive model family."""

    __tablename__ = "predictive_models"
    __table_args__ = (UniqueConstraint("organization_id", "name", name="uq_predictive_models_org_name"),)

    name: Mapped[str] = mapped_column(String(80), nullable=False)
    kind: Mapped[str] = mapped_column(String(48), nullable=False)
    description: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    algorithm: Mapped[str] = mapped_column(String(120), default="", nullable=False)

    versions: Mapped[list["PredictiveModelVersion"]] = relationship(
        back_populates="model", cascade="all, delete-orphan", passive_deletes=True, order_by="PredictiveModelVersion.created_at"
    )


class PredictiveModelVersion(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """An immutable model version with parameters, metrics and lifecycle status."""

    __tablename__ = "predictive_model_versions"
    __table_args__ = (UniqueConstraint("model_id", "version", name="uq_predictive_model_versions_model_version"),)

    model_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("predictive_models.id", ondelete="CASCADE"), nullable=False, index=True)
    version: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="candidate", nullable=False, index=True)
    parameters: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    metrics: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    dataset: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    notes: Mapped[str] = mapped_column(String(1000), default="", nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    promoted_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    promoted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    model: Mapped["PredictiveModel"] = relationship(back_populates="versions")


class PredictiveEvaluation(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """Reproducible evaluation run with metrics, baseline comparison and gate result."""

    __tablename__ = "predictive_evaluations"

    model_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("predictive_models.id", ondelete="SET NULL"), nullable=True, index=True
    )
    model_name: Mapped[str] = mapped_column(String(80), nullable=False)
    model_version: Mapped[str] = mapped_column(String(40), nullable=False)
    dataset_name: Mapped[str] = mapped_column(String(80), nullable=False)
    seed: Mapped[int] = mapped_column(Integer, nullable=False)
    parameters: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    metrics: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    baseline_metrics: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    gate_results: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    passed_gate: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sample_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class PredictiveDriftSnapshot(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """Distribution drift indicators comparing recent telemetry with the training baseline."""

    __tablename__ = "predictive_drift_snapshots"

    scope: Mapped[str] = mapped_column(String(24), default="target_metric", nullable=False)
    model_name: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    target_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("infra_targets.id", ondelete="CASCADE"), nullable=True, index=True
    )
    metric: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    psi: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    mean_shift_sigma: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="stable", nullable=False, index=True)
    baseline_samples: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    current_samples: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    details: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)


class PredictiveFeedback(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """Human-in-the-loop feedback used as labelled data for future evaluations."""

    __tablename__ = "predictive_feedback"

    subject_type: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    subject_id: Mapped[str] = mapped_column(String(64), default="", nullable=False, index=True)
    risk_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("predictive_risks.id", ondelete="SET NULL"), nullable=True, index=True
    )
    model_name: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    label: Mapped[str] = mapped_column(String(32), nullable=False)
    note: Mapped[str] = mapped_column(String(1000), default="", nullable=False)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    actor_email: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    details: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)


class PredictiveModelEvent(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """Feature-level audit trail for model lifecycle events (promotion, rollback, drift)."""

    __tablename__ = "predictive_model_events"

    model_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("predictive_models.id", ondelete="CASCADE"), nullable=False, index=True)
    model_version: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    actor_email: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    details: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
