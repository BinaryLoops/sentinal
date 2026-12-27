import uuid
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.models.enums import (
    AlertRule,
    AlertSeverity,
    AlertSource,
    AlertStatus,
)
from app.schemas.common import ORMModel


class AlertCreate(BaseModel):
    service_id: uuid.UUID | None = None
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(default="", max_length=2000)
    severity: AlertSeverity = AlertSeverity.medium

    @field_validator("title", "description")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()

    @field_validator("title")
    @classmethod
    def non_blank_title(cls, value: str) -> str:
        if not value:
            raise ValueError("Title cannot be blank")
        return value


class AlertResolveRequest(BaseModel):
    note: str = Field(default="", max_length=500)

    @field_validator("note")
    @classmethod
    def strip_note(cls, value: str) -> str:
        return value.strip()


class AlertRead(ORMModel):
    id: uuid.UUID
    service_id: uuid.UUID | None
    service_name: str | None
    target_id: uuid.UUID | None = None
    target_name: str | None = None
    title: str
    description: str
    severity: AlertSeverity
    status: AlertStatus
    source: AlertSource
    rule: AlertRule
    fingerprint: str | None = None
    group_key: str | None = None
    occurrences: int = 1
    confidence: float | None = None
    detection_kind: str | None = None
    last_value: float | None = None
    evidence: dict = Field(default_factory=dict)
    first_seen_at: datetime
    last_seen_at: datetime
    acknowledged_at: datetime | None
    acknowledged_by: uuid.UUID | None
    resolved_at: datetime | None
    resolved_by: uuid.UUID | None
    resolution_note: str | None
    incident_id: uuid.UUID | None
    incident_reference: str | None
    created_at: datetime
    updated_at: datetime
