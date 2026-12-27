"""Background worker loop that drives due workflows."""

from __future__ import annotations

import asyncio
import logging

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.orchestration import engine, runtime

logger = logging.getLogger("sentinel.orchestration")


class OrchestrationScheduler:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._interval = get_settings().orchestration_scheduler_interval_seconds

    async def _run(self) -> None:
        runtime.RUNTIME["worker_running"] = True
        try:
            while not self._stop.is_set():
                interval = await asyncio.to_thread(self._tick_once)
                wait = max(1, min(interval or self._interval, 60))
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=wait)
                except asyncio.TimeoutError:
                    continue
        finally:
            runtime.RUNTIME["worker_running"] = False

    def _tick_once(self) -> int:
        db = SessionLocal()
        try:
            settings = engine.get_settings_row(db)
            if settings is not None and not settings.enabled:
                return settings.worker_interval_seconds
            worker = f"worker-{id(self) % 10000}"
            engine.tick(db, worker=worker)
            return settings.worker_interval_seconds if settings is not None else self._interval
        except Exception as exc:  # noqa: BLE001 - keep the scheduler alive
            db.rollback()
            runtime.RUNTIME["last_error"] = f"{type(exc).__name__}: {exc}"
            logger.exception("Orchestration worker tick failed")
            return self._interval
        finally:
            db.close()

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop = asyncio.Event()
        self._task = asyncio.get_running_loop().create_task(self._run())

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            await self._task
            self._task = None


orchestration_scheduler = OrchestrationScheduler()
