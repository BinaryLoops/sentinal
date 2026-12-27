from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel
from app.schemas.service import ServiceCheckRead


class MonitoringSettingsRead(ORMModel):
    enabled: bool
    interval_seconds: int
    last_sweep_at: datetime | None
    last_sweep_summary: dict | None
    updated_at: datetime


class MonitoringSettingsUpdate(BaseModel):
    enabled: bool | None = None
    interval_seconds: int | None = Field(default=None, ge=5, le=3600)


class SweepResult(BaseModel):
    executed_at: datetime
    simulated: bool = True
    skipped: bool = False
    reason: str | None = None
    services_checked: int = 0
    status_changes: int = 0
    alerts_created: int = 0
    alerts_resolved: int = 0
    incidents_created: int = 0


class ServiceCheckResult(BaseModel):
    check: ServiceCheckRead
    status_changed: bool = False
    alerts_created: int = 0
    alerts_resolved: int = 0
    incidents_created: int = 0


class MonitoringStatus(BaseModel):
    simulated: bool = False
    source: str = "none"
    simulator_enabled: bool
    interval_seconds: int
    background_loop_running: bool
    last_sweep_at: datetime | None
    last_sweep_summary: dict | None
    telemetry: "TelemetryStatus | None" = None
    notice: str = (
        "The demo monitoring simulator is a legacy demonstration mode, off by default. Its values "
        "are demo data, not from real infrastructure telemetry. Primary health data comes from "
        "real telemetry: Prometheus targets and HTTP health probes."
    )


from app.schemas.telemetry import TelemetryStatus  # noqa: E402

MonitoringStatus.model_rebuild()
