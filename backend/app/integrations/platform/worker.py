"""Background loop that retries due notification deliveries and failed webhook events."""

from __future__ import annotations

import asyncio
import logging

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.integrations.events.ingest import WebhookIngestService
from app.integrations.platform.notifications import NotificationService

logger = logging.getLogger("sentinel.integrations")


class IntegrationWorker:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._stop: asyncio.Event | None = None
        self.last_run: dict | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def run_once(self) -> dict:
        db = SessionLocal()
        try:
            deliveries = await NotificationService(db).process_due()
            events = await WebhookIngestService(db).process_due()
            self.last_run = {"deliveries_retried": deliveries, "events_processed": events}
            return self.last_run
        finally:
            db.close()

    async def _run(self) -> None:
        interval = max(int(get_settings().integration_worker_interval_seconds), 5)
        stop = self._stop or asyncio.Event()
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
                break
            except asyncio.TimeoutError:
                pass
            try:
                await self.run_once()
            except Exception as exc:  # noqa: BLE001 - keep the worker alive
                logger.warning("Integration worker tick failed: %s", type(exc).__name__)

    def start(self) -> None:
        if self.running:
            return
        self._stop = asyncio.Event()
        self._task = asyncio.get_running_loop().create_task(self._run(), name="sentinel-integrations")

    async def stop(self) -> None:
        if self._stop is not None:
            self._stop.set()
        if self._task is not None:
            try:
                await self._task
            except asyncio.CancelledError:
                pass


integration_worker = IntegrationWorker()
