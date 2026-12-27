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
    DetectionEventStatus,
    DetectionKind,
    InvestigationStatus,
    str_enum,
)


class DetectionConfig(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Per-service overrides for the detection engine; missing values fall back to settings."""

    __tablename__ = "detection_configs"

    service_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("services.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    ewma_alpha: Mapped[float | None] = mapped_column(Float, nullable=True)
    anomaly_sigma: Mapped[float | None] = mapped_column(Float, nullable=True)
    min_baseline_samples: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rate_of_change_percent_per_minute: Mapped[float | None] = mapped_column(Float, nullable=True)
    forecast_horizon_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    missing_telemetry_cycles: Mapped[int | None] = mapped_column(Integer, nullable=True)
    correlation_min_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    auto_correlate: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    cpu_threshold: Mapped[float | None] = mapped_column(Float, nullable=True)
    memory_threshold: Mapped[float | None] = mapped_column(Float, nullable=True)
    disk_threshold: Mapped[float | None] = mapped_column(Float, nullable=True)

    service: Mapped["Service"] = relationship()


class DetectionEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A single deterministic detection outcome: threshold breach, anomaly, forecast or gap."""

    __tablename__ = "detection_events"

    service_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("services.id", ondelete="SET NULL"), index=True, nullable=True
    )
    target_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("infra_targets.id", ondelete="SET NULL"), index=True, nullable=True
    )
    metric: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[DetectionKind] = mapped_column(str_enum(DetectionKind), nullable=False)
    status: Mapped[DetectionEventStatus] = mapped_column(
        str_enum(DetectionEventStatus),
        default=DetectionEventStatus.active,
        nullable=False,
        index=True,
    )
    severity: Mapped[AlertSeverity] = mapped_column(str_enum(AlertSeverity), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    baseline: Mapped[float | None] = mapped_column(Float, nullable=True)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    evidence: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    alert_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("alerts.id", ondelete="SET NULL"), nullable=True
    )

    service: Mapped["Service | None"] = relationship()
    target: Mapped["TelemetryTarget | None"] = relationship()
    alert: Mapped["Alert | None"] = relationship()

    @property
    def service_name(self) -> str | None:
        return self.service.name if self.service else None

    @property
    def target_name(self) -> str | None:
        return self.target.name if self.target else None


class ServiceDependency(TenantScopedMixin, Base):
    """Directed edge: ``service`` depends on ``depends_on_service``."""

    __tablename__ = "service_dependencies"
    __table_args__ = (
        UniqueConstraint(
            "service_id", "depends_on_service_id", name="uq_service_dependencies_pair"
        ),
        CheckConstraint(
            "service_id <> depends_on_service_id", name="no_self_dependency"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    service_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("services.id", ondelete="CASCADE"), index=True, nullable=False
    )
    depends_on_service_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("services.id", ondelete="CASCADE"), index=True, nullable=False
    )
    description: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    service: Mapped["Service"] = relationship(foreign_keys=[service_id])
    depends_on: Mapped["Service"] = relationship(foreign_keys=[depends_on_service_id])


class IncidentAlert(Base):
    """Many-to-many link between an incident and every alert correlated into it."""

    __tablename__ = "incident_alerts"
    __table_args__ = (
        UniqueConstraint("incident_id", "alert_id", name="uq_incident_alerts_pair"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    incident_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), index=True, nullable=False
    )
    alert_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("alerts.id", ondelete="CASCADE"), index=True, nullable=False
    )
    role: Mapped[str] = mapped_column(String(32), default="correlated", nullable=False)
    correlation_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    correlation_reasons: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    linked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    incident: Mapped["Incident"] = relationship(back_populates="alert_links")
    alert: Mapped["Alert"] = relationship(back_populates="incident_links")


class Investigation(UUIDPrimaryKeyMixin, Base):
    """A stored investigation report produced by the deterministic analyst or an LLM."""

    __tablename__ = "investigations"

    incident_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), index=True, nullable=False
    )
    trigger: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)
    status: Mapped[InvestigationStatus] = mapped_column(
        str_enum(InvestigationStatus), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    llm_used: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    likely_root_cause: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    hypotheses: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    evidence: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    recommendations: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    missing_information: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    limitations: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    knowledge_references: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    knowledge_used: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    raw_response: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )

    incident: Mapped["Incident"] = relationship(back_populates="investigations")
    creator: Mapped["User | None"] = relationship()
