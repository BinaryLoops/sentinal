from datetime import datetime

from pydantic import BaseModel

from app.models.enums import (
    AlertSeverity,
    IncidentStatus,
    ServiceStatus,
)
from app.schemas.alert import AlertRead
from app.schemas.incident import IncidentRead


class ServiceCounts(BaseModel):
    total: int
    monitored: int
    by_status: dict[ServiceStatus, int]


class AlertCounts(BaseModel):
    open: int
    acknowledged: int
    resolved: int
    by_severity: dict[AlertSeverity, int]
    open_by_severity: dict[AlertSeverity, int]


class IncidentCounts(BaseModel):
    active: int
    by_status: dict[IncidentStatus, int]
    active_by_severity: dict[AlertSeverity, int]


class ActivityBucket(BaseModel):
    bucket_start: datetime
    alerts_created: int
    incidents_created: int


class MonitoringSummary(BaseModel):
    source: str = "none"
    simulated: bool = False
    simulator_enabled: bool
    interval_seconds: int
    last_sweep_at: datetime | None
    prometheus_configured: bool = False
    telemetry_enabled: bool = True
    telemetry_interval_seconds: int = 15
    last_collection_at: datetime | None = None


class DashboardSummary(BaseModel):
    generated_at: datetime
    window_hours: int
    services: ServiceCounts
    alerts: AlertCounts
    incidents: IncidentCounts
    activity: list[ActivityBucket]
    recent_alerts: list[AlertRead]
    recent_incidents: list[IncidentRead]
    monitoring: MonitoringSummary


class MonitoringSourceRead(BaseModel):
    key: str
    name: str
    kind: str
    status: str
    detail: str
    simulated: bool
    interval_seconds: int | None = None
    last_sweep_at: datetime | None = None


class EnvironmentGroup(BaseModel):
    environment: str
    total_services: int
    healthy: int
    degraded: int
    down: int
    unknown: int


class InfrastructureOverview(BaseModel):
    generated_at: datetime
    simulated: bool = True
    sources: list[MonitoringSourceRead]
    environments: list[EnvironmentGroup]
