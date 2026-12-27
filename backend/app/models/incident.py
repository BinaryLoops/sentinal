import uuid
from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Identity, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.tenancy import TenantScopedMixin
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import (
    AlertSeverity,
    IncidentEventType,
    IncidentStatus,
    InvestigationStatus,
    str_enum,
)


class Incident(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "incidents"

    number: Mapped[int] = mapped_column(Integer, Identity(), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    severity: Mapped[AlertSeverity] = mapped_column(str_enum(AlertSeverity), nullable=False)
    status: Mapped[IncidentStatus] = mapped_column(
        str_enum(IncidentStatus), default=IncidentStatus.open, nullable=False, index=True
    )
    service_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("services.id", ondelete="SET NULL"), index=True, nullable=True
    )
    source_alert_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("alerts.id", ondelete="SET NULL"), unique=True, nullable=True
    )
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    investigation_status: Mapped[InvestigationStatus] = mapped_column(
        str_enum(InvestigationStatus),
        default=InvestigationStatus.not_started,
        nullable=False,
    )
    root_cause: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolution_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    fingerprint: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    group_key: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    correlation: Mapped[dict] = mapped_column(
        JSONB, default=dict, server_default="{}", nullable=False
    )

    service: Mapped["Service | None"] = relationship(back_populates="incidents")
    alert_links: Mapped[list["IncidentAlert"]] = relationship(
        back_populates="incident", cascade="all, delete-orphan", passive_deletes=True
    )
    investigations: Mapped[list["Investigation"]] = relationship(
        back_populates="incident",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="Investigation.created_at.desc()",
    )
    source_alert: Mapped["Alert | None"] = relationship(
        back_populates="incident", foreign_keys=[source_alert_id]
    )
    assignee: Mapped["User | None"] = relationship(foreign_keys=[assigned_to])
    creator: Mapped["User | None"] = relationship(foreign_keys=[created_by])
    events: Mapped[list["IncidentEvent"]] = relationship(
        back_populates="incident",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="IncidentEvent.created_at",
    )

    @property
    def reference(self) -> str:
        return f"INC-{self.number:05d}"

    @property
    def service_name(self) -> str | None:
        return self.service.name if self.service else None

    @property
    def assigned_to_name(self) -> str | None:
        return self.assignee.full_name if self.assignee else None

    @property
    def created_by_name(self) -> str | None:
        return self.creator.full_name if self.creator else None

    @property
    def source_alert_title(self) -> str | None:
        return self.source_alert.title if self.source_alert else None


class IncidentEvent(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "incident_events"

    incident_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), index=True, nullable=False
    )
    event_type: Mapped[IncidentEventType] = mapped_column(
        str_enum(IncidentEventType), nullable=False
    )
    message: Mapped[str] = mapped_column(Text, nullable=False)
    from_status: Mapped[IncidentStatus | None] = mapped_column(
        str_enum(IncidentStatus), nullable=True
    )
    to_status: Mapped[IncidentStatus | None] = mapped_column(
        str_enum(IncidentStatus), nullable=True
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    event_metadata: Mapped[dict] = mapped_column("metadata", JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )

    incident: Mapped["Incident"] = relationship(back_populates="events")
    actor: Mapped["User | None"] = relationship()

    @property
    def actor_name(self) -> str:
        return self.actor.full_name if self.actor else "SENTINEL system"
