from fastapi import APIRouter

from app.api.deps import CurrentUser, DbSession
from app.schemas.monitoring import (
    MonitoringSettingsRead,
    MonitoringSettingsUpdate,
    MonitoringStatus,
    SweepResult,
)
from app.core.config import get_settings
from app.services.monitoring_service import MonitoringService
from app.services.scheduler import scheduler, telemetry_scheduler
from app.services.telemetry_service import TelemetryService

router = APIRouter(prefix="/monitoring", tags=["monitoring"])


@router.get(
    "/status",
    response_model=MonitoringStatus,
    summary="Telemetry collector status plus the legacy demo simulator state",
)
async def get_monitoring_status(db: DbSession, user: CurrentUser) -> MonitoringStatus:
    cfg = get_settings()
    simulator = MonitoringService(db)
    simulator_setting = simulator.get_settings()
    telemetry = await TelemetryService(db).status()
    if cfg.prometheus_configured:
        source = "prometheus"
    elif simulator_setting.enabled:
        source = "demo_simulator"
    else:
        source = "none"
    return simulator.get_status(
        loop_running=scheduler.running,
        primary_source=source,
        telemetry=telemetry,
    )


@router.post(
    "/sweep",
    response_model=SweepResult,
    summary="Run one simulated monitoring sweep now",
)
def run_sweep_now(db: DbSession, user: CurrentUser) -> SweepResult:
    return MonitoringService(db).run_sweep(force=True)


@router.get(
    "/settings",
    response_model=MonitoringSettingsRead,
    summary="Simulator settings and last sweep summary",
)
def get_monitoring_settings(db: DbSession, user: CurrentUser) -> MonitoringSettingsRead:
    setting = MonitoringService(db).get_settings()
    db.commit()
    return MonitoringSettingsRead.model_validate(setting)


@router.patch(
    "/settings",
    response_model=MonitoringSettingsRead,
    summary="Enable/disable the simulator or change its interval",
)
def update_monitoring_settings(
    payload: MonitoringSettingsUpdate, db: DbSession, user: CurrentUser
) -> MonitoringSettingsRead:
    setting = MonitoringService(db).update_settings(payload)
    return MonitoringSettingsRead.model_validate(setting)
