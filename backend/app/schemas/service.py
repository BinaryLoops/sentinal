import uuid
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.models.enums import (
    MonitoringSource,
    ServiceEnvironment,
    ServiceStatus,
    ServiceTier,
    SimulationProfile,
)
from app.schemas.common import ORMModel


def _clean_name(value: str) -> str:
    cleaned = " ".join(value.split())
    if len(cleaned) < 2:
        raise ValueError("Name must be at least 2 characters")
    return cleaned


def _clean_endpoint(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if not (cleaned.startswith("http://") or cleaned.startswith("https://")):
        raise ValueError("Endpoint URL must start with http:// or https://")
    if len(cleaned) > 500:
        raise ValueError("Endpoint URL must be at most 500 characters")
    return cleaned


class ServiceCreate(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    description: str = Field(default="", max_length=500)
    environment: ServiceEnvironment = ServiceEnvironment.demo
    tier: ServiceTier = ServiceTier.standard
    owner: str = Field(default="", max_length=120)
    endpoint_url: str | None = Field(default=None, max_length=500)
    monitoring_enabled: bool = True
    simulation_profile: SimulationProfile = SimulationProfile.stable
    monitoring_source: MonitoringSource | None = None
    telemetry_target_id: uuid.UUID | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return _clean_name(value)

    @field_validator("endpoint_url")
    @classmethod
    def validate_endpoint(cls, value: str | None) -> str | None:
        return _clean_endpoint(value)

    @field_validator("description", "owner")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()


class ServiceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    environment: ServiceEnvironment | None = None
    tier: ServiceTier | None = None
    owner: str | None = Field(default=None, max_length=120)
    endpoint_url: str | None = Field(default=None, max_length=500)
    monitoring_enabled: bool | None = None
    simulation_profile: SimulationProfile | None = None
    monitoring_source: MonitoringSource | None = None
    telemetry_target_id: uuid.UUID | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        return _clean_name(value) if value is not None else None

    @field_validator("endpoint_url")
    @classmethod
    def validate_endpoint(cls, value: str | None) -> str | None:
        return _clean_endpoint(value)

    @field_validator("description", "owner")
    @classmethod
    def strip_text(cls, value: str | None) -> str | None:
        return value.strip() if value is not None else None


class ServiceRead(ORMModel):
    id: uuid.UUID
    name: str
    description: str
    environment: ServiceEnvironment
    tier: ServiceTier
    owner: str
    endpoint_url: str | None
    monitoring_enabled: bool
    monitoring_source: MonitoringSource
    telemetry_target_id: uuid.UUID | None = None
    telemetry_target_name: str | None = None
    simulation_profile: SimulationProfile
    status: ServiceStatus
    last_checked_at: datetime | None
    last_response_time_ms: int | None
    last_status_message: str | None
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class ServiceCheckRead(ORMModel):
    id: uuid.UUID
    service_id: uuid.UUID
    status: ServiceStatus
    response_time_ms: int | None
    message: str
    source: str
    checked_at: datetime


class ServiceDetail(ServiceRead):
    recent_checks: list[ServiceCheckRead] = Field(default_factory=list)
    checks: list[ServiceCheckRead] = Field(default_factory=list)
    open_alert_count: int = 0
    active_incident_count: int = 0
