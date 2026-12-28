import asyncio
import logging

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.services.command_escalation_service import CommandEscalationService

logger = logging.getLogger("sentinel.command_scheduler")


class CommandScheduler:
    """Background worker that advances and times out incident escalations."""

    def __init__(self) -> None:
        self._task: asyncio.Task | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if not self.running:
            self._task = asyncio.create_task(self._loop(), name="sentinel-command")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        await asyncio.sleep(10)
        while True:
            interval = 30
            db = None
            try:
                cfg = get_settings()
                interval = max(int(cfg.command_scheduler_interval_seconds), 5)
                if cfg.command_scheduler_enabled:
                    db = SessionLocal()
                    result = await asyncio.to_thread(
                        lambda: CommandEscalationService(db).tick(None)
                    )
                    db.commit()
                    if any(
                        result.get(key)
                        for key in ("triggered", "advanced", "exhausted", "resolved_incident_closed")
                    ):
                        logger.info(
                            "Command escalation worker: %s triggered, %s advanced, %s exhausted, %s resolved",
                            result.get("triggered", 0),
                            result.get("advanced", 0),
                            result.get("exhausted", 0),
                            result.get("resolved_incident_closed", 0),
                        )
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - keep the worker alive and log the failure
                logger.exception("Command escalation worker cycle failed")
                if db is not None:
                    db.rollback()
                interval = 60
            finally:
                if db is not None:
                    db.close()
            await asyncio.sleep(max(interval, 5))


command_scheduler = CommandScheduler()
