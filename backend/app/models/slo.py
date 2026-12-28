import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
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
from app.models.enums import (
    AlertSeverity,
    DataQualityStatus,
    ErrorBudgetStatus,
    IncidentSLOImpactStatus,
    MetricComparator,
    ReliabilityReportType,
    SLOAlertRule,
    SLOAlertStatus,
    SLODataSource,
    SLIType,
    str_enum,
)


class SLO(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """A service-level objective with its SLI definition and burn-rate policy."""

    __tablename__ = "slos"
    __table_args__ = (
        UniqueConstraint("organization_id", "service_id", "name", name="uq_slos_org_service_name"),
        CheckConstraint("target_percent > 0 AND target_percent < 100", name="slos_target_percent_range"),
        CheckConstraint("window_days >= 1 AND window_days <= 365", name="slos_window_days_range"),
        CheckConstraint(
            "evaluation_interval_seconds >= 30 AND evaluation_interval_seconds <= 86400",
            name="slos_evaluation_interval_range",
        ),
    )

    service_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("services.id", ondelete="CASCADE"), index=True, nullable=False
    )
    telemetry_target_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("infra_targets.id", ondelete="SET NULL"), index=True, nullable=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(String(1000), default="", nullable=False)
    sli_type: Mapped[SLIType] = mapped_column(str_enum(SLIType), nullable=False, index=True)
    data_source: Mapped[SLODataSource] = mapped_column(str_enum(SLODataSource), nullable=False, index=True)
    metric_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metric_comparator: Mapped[MetricComparator | None] = mapped_column(
        str_enum(MetricComparator), nullable=True
    )
    threshold_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    threshold_unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    target_percent: Mapped[float] = mapped_column(Float, nullable=False)
    window_days: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    evaluation_interval_seconds: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    owner: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    labels: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    good_event_definition: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    bad_event_definition: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    burn_policy: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    last_evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[ErrorBudgetStatus | None] = mapped_column(
        str_enum(ErrorBudgetStatus), nullable=True, index=True
    )
    last_sli_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_budget_remaining_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_burn_rate: Mapped[float | None] = mapped_column(Float, nullable=True)

    versions: Mapped[list["SLOVersion"]] = relationship(
        back_populates="slo", cascade="all, delete-orphan", passive_deletes=True
    )


class SLOVersion(UUIDPrimaryKeyMixin, Base):
    """Immutable creation/modification history for an SLO."""

    __tablename__ = "slo_versions"
    __table_args__ = (UniqueConstraint("slo_id", "version", name="uq_slo_versions_slo_version"),)

    slo_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("slos.id", ondelete="CASCADE"), index=True, nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    change_type: Mapped[str] = mapped_column(String(16), default="created", nullable=False)
    change_summary: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    changed_fields: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    changed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    slo: Mapped["SLO"] = relationship(back_populates="versions")


class SLOBudgetSnapshot(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):
    """A deterministic error-budget evaluation recorded at a point in time."""

    __tablename__ = "slo_budget_snapshots"
    __table_args__ = (
        UniqueConstraint("slo_id", "as_of", name="uq_slo_budget_snapshots_slo_as_of"),
    )

    slo_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("slos.id", ondelete="CASCADE"), index=True, nullable=False
    )
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    target_percent: Mapped[float] = mapped_column(Float, nullable=False)
    total_events: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    good_events: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    bad_events: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    excluded_events: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sli_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    allowed_bad_ratio: Mapped[float] = mapped_column(Float, nullable=False)
    budget_total_minutes: Mapped[float] = mapped_column(Float, nullable=False)
    budget_consumed_minutes: Mapped[float] = mapped_column(Float, nullable=False)
    budget_remaining_minutes: Mapped[float] = mapped_column(Float, nullable=False)
    budget_remaining_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    burn_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    burn_classification: Mapped[str] = mapped_column(String(16), default="unknown", nullable=False)
    time_to_exhaustion_minutes: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[ErrorBudgetStatus] = mapped_column(str_enum(ErrorBudgetStatus), nullable=False)
    data_quality_status: Mapped[DataQualityStatus] = mapped_column(
        str_enum(DataQualityStatus), nullable=False
    )
    data_quality: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class BurnRateSample(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):
    """Stored burn-rate measurement for one burn-rate rule window."""

    __tablename__ = "slo_burn_rate_samples"
    __table_args__ = (
        UniqueConstraint(
            "slo_id",
            "observed_at",
            "rule",
            "window_seconds",
            name="uq_slo_burn_rate_samples_slo_observed_rule_window",
        ),
    )

    slo_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("slos.id", ondelete="CASCADE"), index=True, nullable=False
    )
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    rule: Mapped[str] = mapped_column(String(32), nullable=False)
    window_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    good_events: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    bad_events: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_events: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sli_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    burn_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    threshold: Mapped[float | None] = mapped_column(Float, nullable=True)
    exceeded: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[ErrorBudgetStatus] = mapped_column(str_enum(ErrorBudgetStatus), nullable=False)


class SLOAlert(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """Current lifecycle state for one burn-rate or budget-exhaustion alert per SLO."""

    __tablename__ = "slo_alerts"
    __table_args__ = (
        UniqueConstraint("slo_id", "rule", name="uq_slo_alerts_slo_rule"),
    )

    slo_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("slos.id", ondelete="CASCADE"), index=True, nullable=False
    )
    rule: Mapped[SLOAlertRule] = mapped_column(str_enum(SLOAlertRule), nullable=False)
    severity: Mapped[AlertSeverity] = mapped_column(str_enum(AlertSeverity), nullable=False)
    status: Mapped[SLOAlertStatus] = mapped_column(
        str_enum(SLOAlertStatus), default=SLOAlertStatus.ok, nullable=False, index=True
    )
    threshold: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    short_window_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    long_window_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    short_burn_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    long_burn_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_burn_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    message: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    details: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    first_triggered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    linked_alert_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("alerts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    linked_incident_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("incidents.id", ondelete="SET NULL"), nullable=True, index=True
    )


class SLOAlertTransition(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):
    """Audit trail of SLO alert state transitions."""

    __tablename__ = "slo_alert_transitions"

    alert_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("slo_alerts.id", ondelete="CASCADE"), index=True, nullable=False
    )
    slo_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("slos.id", ondelete="CASCADE"), index=True, nullable=False
    )
    from_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    to_status: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    burn_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    details: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class SLOIncidentLink(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """Evidence-based association between an incident and an SLO on the same service."""

    __tablename__ = "slo_incident_links"
    __table_args__ = (
        UniqueConstraint("slo_id", "incident_id", name="uq_slo_incident_links_slo_incident"),
    )

    slo_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("slos.id", ondelete="CASCADE"), index=True, nullable=False
    )
    incident_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), index=True, nullable=False
    )
    status: Mapped[IncidentSLOImpactStatus] = mapped_column(
        str_enum(IncidentSLOImpactStatus), nullable=False, index=True
    )
    evidence_sufficient: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    link_basis: Mapped[str] = mapped_column(String(64), default="same_service_time_overlap", nullable=False)
    causal_claim: Mapped[str] = mapped_column(
        String(64), default="correlation_only", nullable=False
    )
    impact_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    impact_ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    impact_minutes: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    total_events: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    good_events: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    bad_events: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sli_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    estimated_budget_minutes: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    potential_budget_minutes: Mapped[float | None] = mapped_column(Float, nullable=True)
    actual_budget_minutes: Mapped[float | None] = mapped_column(Float, nullable=True)
    budget_impact_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    peak_burn_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    threatens_objective: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    threat_reason: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    actual_impact_recorded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    notes: Mapped[str] = mapped_column(String(500), default="", nullable=False)


class ReliabilityReport(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """A persisted, reproducible SRE reliability report."""

    __tablename__ = "reliability_reports"

    title: Mapped[str] = mapped_column(String(160), nullable=False)
    report_type: Mapped[ReliabilityReportType] = mapped_column(
        str_enum(ReliabilityReportType), nullable=False, index=True
    )
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    service_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("services.id", ondelete="SET NULL"), index=True, nullable=True
    )
    parameters: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    summary: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    content: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    generated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


__all__ = [
    "BurnRateSample",
    "ReliabilityReport",
    "SLO",
    "SLOAlert",
    "SLOAlertTransition",
    "SLOBudgetSnapshot",
    "SLOIncidentLink",
    "SLOVersion",
]
