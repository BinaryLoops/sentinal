import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.tenancy import TenantScopedMixin
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import (
    ServiceEnvironment,
    ServiceStatus,
    TargetKind,
    TargetStatus,
    str_enum,
)


class ServiceCheck(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "service_checks"

    service_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("services.id", ondelete="CASCADE"), index=True, nullable=False
    )
    status: Mapped[ServiceStatus] = mapped_column(str_enum(ServiceStatus), nullable=False)
    response_time_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    message: Mapped[str] = mapped_column(String(255), nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="simulated", nullable=False)
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )

    service: Mapped["Service"] = relationship(back_populates="checks")


class MonitoringSetting(Base):
    """Singleton row (id=1) holding legacy demo simulator configuration and last sweep summary."""

    __tablename__ = "monitoring_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    interval_seconds: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    last_sweep_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_sweep_summary: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class TelemetryTarget(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """A real infrastructure target selected by its Prometheus job/instance labels."""

    __tablename__ = "infra_targets"
    __table_args__ = (
        UniqueConstraint("job", "instance", "container_name", name="uq_infra_targets_series"),
        UniqueConstraint("organization_id", "name", name="uq_infra_targets_org_name"),
    )

    name: Mapped[str] = mapped_column(String(80), nullable=False)
    kind: Mapped[TargetKind] = mapped_column(str_enum(TargetKind), nullable=False)
    environment: Mapped[ServiceEnvironment] = mapped_column(
        str_enum(ServiceEnvironment), default=ServiceEnvironment.production, nullable=False
    )
    description: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    owner: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    job: Mapped[str] = mapped_column(String(64), nullable=False)
    instance: Mapped[str] = mapped_column(String(200), nullable=False)
    container_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    status: Mapped[TargetStatus] = mapped_column(
        str_enum(TargetStatus), default=TargetStatus.unknown, nullable=False, index=True
    )
    last_collected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status_message: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    samples: Mapped[list["TelemetrySample"]] = relationship(
        back_populates="target", cascade="all, delete-orphan", passive_deletes=True
    )


class TelemetrySample(Base):
    """One metric reading for an infrastructure target, as returned by Prometheus."""

    __tablename__ = "telemetry_samples"
    __table_args__ = (
        Index("ix_telemetry_samples_target_metric_time", "target_id", "metric", "collected_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    target_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("infra_targets.id", ondelete="CASCADE"), index=True, nullable=False
    )
    metric: Mapped[str] = mapped_column(String(64), nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    collected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    target: Mapped["TelemetryTarget"] = relationship(back_populates="samples")


class TelemetrySetting(Base):
    """Singleton row (id=1) holding collector configuration and the last collection summary."""

    __tablename__ = "telemetry_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    interval_seconds: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    last_collection_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_collection_summary: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
