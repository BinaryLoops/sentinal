"""In-process worker runtime status exposed by the health endpoint."""

from __future__ import annotations

from datetime import datetime, timezone

RUNTIME: dict[str, object] = {
    "worker_running": False,
    "last_tick_at": None,
    "last_tick_duration_ms": None,
    "last_error": None,
    "tick_count": 0,
    "processed_total": 0,
}


def record_tick(*, duration_ms: int, processed: int, error: str | None = None) -> None:
    RUNTIME["last_tick_at"] = datetime.now(timezone.utc).isoformat()
    RUNTIME["last_tick_duration_ms"] = duration_ms
    RUNTIME["tick_count"] = int(RUNTIME["tick_count"]) + 1
    RUNTIME["processed_total"] = int(RUNTIME["processed_total"]) + processed
    RUNTIME["last_error"] = error


def snapshot() -> dict:
    return dict(RUNTIME)
