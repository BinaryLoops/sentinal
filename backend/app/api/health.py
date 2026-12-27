from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from sqlalchemy import text

from app.api.deps import DbSession
from app.core.config import get_settings

router = APIRouter(tags=["health"])


@router.get("/health", summary="Liveness check")
def liveness() -> dict:
    settings = get_settings()
    return {
        "status": "ok",
        "service": "sentinel-api",
        "version": settings.app_version,
        "environment": settings.app_env,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/health/ready", summary="Readiness check (verifies the database connection)")
def readiness(db: DbSession) -> dict:
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail="Database is not reachable") from exc
    return {"status": "ready", "database": "ok", "timestamp": datetime.now(timezone.utc).isoformat()}
