import asyncio
import logging

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.services.sre_service import SREService

logger = logging.getLogger("sentinel.sre_scheduler")


class SREScheduler:
    """Background worker that evaluates due SLOs and error budgets."""

    def __init__(self) -> None:
        self._task: asyncio.Task | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if not self.running:
            self._task = asyncio.create_task(self._loop(), name="sentinel-sre")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        await asyncio.sleep(5)
        while True:
            interval = 30
            db = None
            try:
                cfg = get_settings()
                interval = max(int(cfg.sre_scheduler_interval_seconds), 5)
                if cfg.sre_scheduler_enabled:
                    db = SessionLocal()
                    evaluated = await asyncio.to_thread(
                        lambda: SREService(db).run_scheduled_evaluation()
                    )
                    if evaluated:
                        logger.info("SRE scheduler evaluated %s SLOs", evaluated)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - keep the worker alive and log the failure
                logger.exception("SRE scheduler cycle failed")
                interval = 60
            finally:
                if db is not None:
                    db.close()
            await asyncio.sleep(max(interval, 5))


sre_scheduler = SREScheduler()
