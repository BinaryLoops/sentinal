import uuid
from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.tenancy import TenantScopedMixin
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import AlertRule, AlertSeverity, AlertSource, AlertStatus, str_enum


class Alert(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "alerts"

    service_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("services.id", ondelete="SET NULL"), index=True, nullable=True
    )
    target_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("infra_targets.id", ondelete="SET NULL"), index=True, nullable=True
    )
    external_key: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    severity: Mapped[AlertSeverity] = mapped_column(str_enum(AlertSeverity), nullable=False)
    status: Mapped[AlertStatus] = mapped_column(
        str_enum(AlertStatus), default=AlertStatus.open, nullable=False, index=True
    )
    source: Mapped[AlertSource] = mapped_column(
        str_enum(AlertSource), default=AlertSource.monitoring_simulator, nullable=False
    )
    rule: Mapped[AlertRule] = mapped_column(str_enum(AlertRule), nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolution_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    fingerprint: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    group_key: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    occurrences: Mapped[int] = mapped_column(
        Integer, default=1, server_default="1", nullable=False
    )
    last_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    detection_kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    evidence: Mapped[dict] = mapped_column(
        JSONB, default=dict, server_default="{}", nullable=False
    )
    source_payload: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    service: Mapped["Service | None"] = relationship(back_populates="alerts")
    incident_links: Mapped[list["IncidentAlert"]] = relationship(
        back_populates="alert", cascade="all, delete-orphan", passive_deletes=True
    )
    target: Mapped["TelemetryTarget | None"] = relationship()
    incident: Mapped["Incident | None"] = relationship(
        back_populates="source_alert",
        uselist=False,
        foreign_keys="Incident.source_alert_id",
    )

    @property
    def service_name(self) -> str | None:
        return self.service.name if self.service else None

    @property
    def target_name(self) -> str | None:
        return self.target.name if self.target else None

    @property
    def incident_id(self) -> uuid.UUID | None:
        return self.incident.id if self.incident else None

    @property
    def incident_reference(self) -> str | None:
        return self.incident.reference if self.incident else None
