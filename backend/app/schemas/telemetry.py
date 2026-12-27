import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.enums import ServiceEnvironment, TargetKind, TargetStatus
from app.schemas.common import ORMModel

METRIC_UNITS: dict[str, str] = {
    "cpu_usage_percent": "%",
    "memory_usage_percent": "%",
    "disk_usage_percent": "%",
    "network_receive_bps": "B/s",
    "network_transmit_bps": "B/s",
    "memory_usage_bytes": "B",
    "up": "",
}


def _validate_label(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or len(cleaned) > 200:
        raise ValueError("Must be 1 to 200 characters")
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.:/@-")
    if any(ch not in allowed for ch in cleaned):
        raise ValueError("Only letters, digits and _ . : / @ - are allowed")
    return cleaned


class InfraTargetCreate(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    kind: TargetKind
    environment: ServiceEnvironment = ServiceEnvironment.production
    description: str = Field(default="", max_length=500)
    owner: str = Field(default="", max_length=120)
    job: str = Field(min_length=1, max_length=64)
    instance: str = Field(min_length=1, max_length=200)
    container_name: str | None = Field(default=None, max_length=120)
    enabled: bool = True

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Name must be at least 2 characters")
        return cleaned

    @field_validator("job", "instance")
    @classmethod
    def clean_label(cls, value: str) -> str:
        return _validate_label(value)

    @field_validator("container_name")
    @classmethod
    def clean_container(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if len(cleaned) > 120 or not all(ch.isalnum() or ch in "_.-" for ch in cleaned):
            raise ValueError("Container name must be 1 to 120 letters, digits, _ . or -")
        return cleaned

    @field_validator("description", "owner")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def validate_kind_fields(self) -> "InfraTargetCreate":
        if self.kind == TargetKind.host and self.container_name:
            raise ValueError("Host targets must not set container_name")
        if self.kind == TargetKind.container and not self.container_name:
            raise ValueError("Container targets require container_name")
        return self


class InfraTargetUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    environment: ServiceEnvironment | None = None
    description: str | None = Field(default=None, max_length=500)
    owner: str | None = Field(default=None, max_length=120)
    job: str | None = Field(default=None, min_length=1, max_length=64)
    instance: str | None = Field(default=None, min_length=1, max_length=200)
    container_name: str | None = Field(default=None, max_length=120)
    enabled: bool | None = None

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Name must be at least 2 characters")
        return cleaned

    @field_validator("job", "instance")
    @classmethod
    def clean_label(cls, value: str | None) -> str | None:
        return _validate_label(value) if value is not None else None

    @field_validator("container_name")
    @classmethod
    def clean_container(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if len(cleaned) > 120 or not all(ch.isalnum() or ch in "_.-" for ch in cleaned):
            raise ValueError("Container name must be 1 to 120 letters, digits, _ . or -")
        return cleaned

    @field_validator("description", "owner")
    @classmethod
    def strip_text(cls, value: str | None) -> str | None:
        return value.strip() if value is not None else None


class InfraTargetRead(ORMModel):
    id: uuid.UUID
    name: str
    kind: TargetKind
    environment: ServiceEnvironment
    description: str
    owner: str
    job: str
    instance: str
    container_name: str | None
    enabled: bool
    status: TargetStatus
    last_collected_at: datetime | None
    last_status_message: str | None
    latest_metrics: dict[str, float] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class InfraTargetDetail(InfraTargetRead):
    pass


class MetricPoint(BaseModel):
    ts: datetime
    value: float


class MetricSeries(BaseModel):
    target_id: uuid.UUID
    metric: str
    label: str
    unit: str
    points: list[MetricPoint]
    minutes: int


class TelemetryThresholds(BaseModel):
    cpu_degraded_percent: float
    memory_degraded_percent: float
    disk_degraded_percent: float
    container_cpu_degraded_percent: float
    service_probe_slow_ms: int


class TelemetrySettingsRead(ORMModel):
    enabled: bool
    interval_seconds: int
    last_collection_at: datetime | None
    last_collection_summary: dict | None
    updated_at: datetime
    min_interval_seconds: int = 5
    max_interval_seconds: int = 3600


class TelemetrySettingsUpdate(BaseModel):
    enabled: bool | None = None
    interval_seconds: int | None = Field(default=None, ge=1, le=86400)


class TelemetryStatus(BaseModel):
    prometheus_configured: bool
    prometheus_reachable: bool | None
    prometheus_url: str
    prometheus_error: str | None
    collector_running: bool
    enabled: bool
    interval_seconds: int
    last_collection_at: datetime | None
    last_collection_summary: dict | None
    thresholds: TelemetryThresholds
    checked_at: datetime


class CollectionResult(BaseModel):
    collected_at: datetime
    prometheus_reachable: bool | None = None
    skipped: bool = False
    reason: str | None = None
    targets_checked: int = 0
    targets_unreachable: int = 0
    samples_written: int = 0
    services_checked: int = 0
    status_changes: int = 0
    alerts_created: int = 0
    alerts_resolved: int = 0
    incidents_created: int = 0
    detections_created: int = 0
    detections_resolved: int = 0
    errors: list[str] = Field(default_factory=list)
    duration_ms: int = 0


class TargetStatusCounts(BaseModel):
    total: int = 0
    enabled: int = 0
    healthy: int = 0
    degraded: int = 0
    down: int = 0
    unknown: int = 0


class NetworkRates(BaseModel):
    receive_bps: float | None = None
    transmit_bps: float | None = None


class TelemetryOverview(BaseModel):
    generated_at: datetime
    prometheus_configured: bool
    prometheus_reachable: bool | None
    prometheus_error: str | None
    collector_running: bool
    enabled: bool
    interval_seconds: int
    last_collection_at: datetime | None
    last_collection_summary: dict | None
    targets: TargetStatusCounts
    averages: dict[str, float | None]
    network: NetworkRates
    firing_alerts: int


class AlertmanagerAlert(BaseModel):
    status: Literal["firing", "resolved"]
    labels: dict[str, str] = Field(default_factory=dict)
    annotations: dict[str, str] = Field(default_factory=dict)
    startsAt: str | None = None
    endsAt: str | None = None
    fingerprint: str | None = None


class AlertmanagerWebhook(BaseModel):
    receiver: str = "sentinel"
    status: Literal["firing", "resolved"] = "firing"
    alerts: list[AlertmanagerAlert] = Field(default_factory=list, max_length=500)


class AlertWebhookResult(BaseModel):
    received: int
    created: int = 0
    updated: int = 0
    resolved: int = 0
    ignored: int = 0
