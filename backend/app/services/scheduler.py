import asyncio
import logging

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.repositories.telemetry import TelemetryRepository
from app.schemas.monitoring import SweepResult
from app.services.monitoring_service import MonitoringService
from app.services.telemetry_service import RUNTIME, TelemetryService

logger = logging.getLogger("sentinel.simulator")
telemetry_logger = logging.getLogger("sentinel.telemetry")


def run_scheduled_sweep() -> SweepResult:
    db = SessionLocal()
    try:
        return MonitoringService(db).run_sweep()
    finally:
        db.close()


def read_schedule() -> tuple[bool, int]:
    db = SessionLocal()
    try:
        service = MonitoringService(db)
        setting = service.get_settings()
        db.commit()
        return setting.enabled, max(int(setting.interval_seconds), 1)
    finally:
        db.close()


def read_telemetry_schedule() -> tuple[bool, int]:
    db = SessionLocal()
    try:
        setting = TelemetryRepository(db).settings()
        enabled = setting.enabled
        interval = setting.interval_seconds
        db.commit()
        return enabled, max(int(interval), 1)
    finally:
        db.close()


class SimulatorScheduler:
    """Background loop that runs the legacy demo simulator sweep on its configured interval."""

    def __init__(self) -> None:
        self._task: asyncio.Task | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if not self.running:
            self._task = asyncio.create_task(self._loop(), name="sentinel-simulator")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        await asyncio.sleep(1)
        while True:
            interval = 15
            try:
                enabled, interval = await asyncio.to_thread(read_schedule)
                if enabled:
                    result = await asyncio.to_thread(run_scheduled_sweep)
                    logger.info(
                        "Simulated sweep checked %s services (%s alerts created, %s resolved)",
                        result.services_checked,
                        result.alerts_created,
                        result.alerts_resolved,
                    )
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - keep the loop alive and log the failure
                logger.exception("Simulated monitoring sweep failed")
                interval = 30
            await asyncio.sleep(max(interval, 1))


class TelemetryScheduler:
    """Background loop that collects real telemetry from Prometheus and probes services."""

    def __init__(self) -> None:
        self._task: asyncio.Task | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if not self.running:
            self._task = asyncio.create_task(self._loop(), name="sentinel-telemetry")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        RUNTIME.loop_running = False

    async def _loop(self) -> None:
        RUNTIME.loop_running = True
        await asyncio.sleep(1)
        while True:
            interval = 15
            db = None
            try:
                enabled, interval = await asyncio.to_thread(read_telemetry_schedule)
                if enabled:
                    db = SessionLocal()
                    result = await TelemetryService(db).collect_all()
                    if result.skipped:
                        telemetry_logger.debug("Telemetry collection skipped: %s", result.reason)
                    elif not result.prometheus_reachable:
                        telemetry_logger.warning(
                            "Telemetry collection: Prometheus unreachable (%s)", result.reason
                        )
                    else:
                        telemetry_logger.info(
                            "Telemetry collected: %s targets (%s unreachable), %s samples, "
                            "%s services, %s alerts created, %s resolved, %s ms",
                            result.targets_checked,
                            result.targets_unreachable,
                            result.samples_written,
                            result.services_checked,
                            result.alerts_created,
                            result.alerts_resolved,
                            result.duration_ms,
                        )
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - keep the loop alive and log the failure
                RUNTIME.last_error = "Telemetry loop error"
                telemetry_logger.exception("Telemetry collection loop failed")
                interval = 30
            finally:
                if db is not None:
                    db.close()
            # Re-read the configured interval every wake-up; cap waits so UI changes apply quickly.
            await asyncio.sleep(max(min(interval, 60), 1))


scheduler = SimulatorScheduler()
telemetry_scheduler = TelemetryScheduler()


def start_background_monitoring() -> None:
    cfg = get_settings()
    if cfg.telemetry_run_background:
        telemetry_scheduler.start()
    if cfg.simulator_run_background:
        scheduler.start()
