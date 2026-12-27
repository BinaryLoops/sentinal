import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.tenancy import TenantScopedMixin
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import (
    MonitoringSource,
    ServiceEnvironment,
    ServiceStatus,
    ServiceTier,
    SimulationProfile,
    str_enum,
)


class Service(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "services"
    __table_args__ = (UniqueConstraint("organization_id", "name", name="uq_services_org_name"),)

    name: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    environment: Mapped[ServiceEnvironment] = mapped_column(
        str_enum(ServiceEnvironment), default=ServiceEnvironment.demo, nullable=False
    )
    tier: Mapped[ServiceTier] = mapped_column(
        str_enum(ServiceTier), default=ServiceTier.standard, nullable=False
    )
    owner: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    endpoint_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    monitoring_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    monitoring_source: Mapped[MonitoringSource] = mapped_column(
        str_enum(MonitoringSource), default=MonitoringSource.none, nullable=False
    )
    telemetry_target_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("infra_targets.id", ondelete="SET NULL"), index=True, nullable=True
    )
    simulation_profile: Mapped[SimulationProfile] = mapped_column(
        str_enum(SimulationProfile), default=SimulationProfile.stable, nullable=False
    )
    status: Mapped[ServiceStatus] = mapped_column(
        str_enum(ServiceStatus), default=ServiceStatus.unknown, nullable=False
    )
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_response_time_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_status_message: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    checks: Mapped[list["ServiceCheck"]] = relationship(
        back_populates="service", cascade="all, delete-orphan", passive_deletes=True
    )
    alerts: Mapped[list["Alert"]] = relationship(back_populates="service", passive_deletes=True)
    incidents: Mapped[list["Incident"]] = relationship(back_populates="service", passive_deletes=True)
    telemetry_target: Mapped["TelemetryTarget | None"] = relationship()

    @property
    def telemetry_target_name(self) -> str | None:
        return self.telemetry_target.name if self.telemetry_target else None
