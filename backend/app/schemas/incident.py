import uuid
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.models.enums import (
    AlertSeverity,
    IncidentEventType,
    IncidentStatus,
    InvestigationStatus,
)
from app.schemas.common import ORMModel


class IncidentCreate(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    summary: str = Field(default="", max_length=4000)
    severity: AlertSeverity = AlertSeverity.medium
    service_id: uuid.UUID | None = None
    source_alert_id: uuid.UUID | None = None
    assigned_to: uuid.UUID | None = None

    @field_validator("title", "summary")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()

    @field_validator("title")
    @classmethod
    def non_blank_title(cls, value: str) -> str:
        if not value:
            raise ValueError("Title cannot be blank")
        return value


class IncidentUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=200)
    summary: str | None = Field(default=None, max_length=4000)
    severity: AlertSeverity | None = None
    assigned_to: uuid.UUID | None = None
    root_cause: str | None = Field(default=None, max_length=4000)
    resolution_summary: str | None = Field(default=None, max_length=4000)

    @field_validator("title", "summary", "root_cause", "resolution_summary")
    @classmethod
    def strip_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None


class IncidentStatusUpdate(BaseModel):
    status: IncidentStatus
    message: str = Field(default="", max_length=2000)
    resolution_summary: str | None = Field(default=None, max_length=4000)

    @field_validator("message", "resolution_summary")
    @classmethod
    def strip_text(cls, value: str | None) -> str | None:
        return value.strip() if isinstance(value, str) else value


class IncidentNoteCreate(BaseModel):
    message: str = Field(min_length=1, max_length=2000)

    @field_validator("message")
    @classmethod
    def non_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Note cannot be blank")
        return cleaned


class IncidentEventRead(ORMModel):
    id: uuid.UUID
    incident_id: uuid.UUID
    event_type: IncidentEventType
    message: str
    from_status: IncidentStatus | None
    to_status: IncidentStatus | None
    actor_id: uuid.UUID | None
    actor_name: str
    event_metadata: dict
    created_at: datetime


class IncidentRead(ORMModel):
    id: uuid.UUID
    number: int
    reference: str
    title: str
    summary: str
    severity: AlertSeverity
    status: IncidentStatus
    service_id: uuid.UUID | None
    service_name: str | None
    source_alert_id: uuid.UUID | None
    source_alert_title: str | None
    assigned_to: uuid.UUID | None
    assigned_to_name: str | None
    investigation_status: InvestigationStatus
    root_cause: str | None
    resolution_summary: str | None
    created_by: uuid.UUID | None
    created_by_name: str | None
    created_at: datetime
    updated_at: datetime
    acknowledged_at: datetime | None
    resolved_at: datetime | None
    closed_at: datetime | None
    fingerprint: str | None = None
    group_key: str | None = None
    confidence: float | None = None
    correlation: dict = Field(default_factory=dict)


class IncidentDetail(IncidentRead):
    events: list[IncidentEventRead] = Field(default_factory=list)
    allowed_next_statuses: list[IncidentStatus] = Field(default_factory=list)
    linked_alerts: list[dict] = Field(default_factory=list)


class InvestigationResponse(BaseModel):
    incident_id: uuid.UUID
    incident_reference: str
    provider: str
    status: str
    message: str
    incident_status: IncidentStatus
    generated_at: datetime
