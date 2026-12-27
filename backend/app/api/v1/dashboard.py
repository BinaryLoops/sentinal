from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, DbSession
from app.schemas.dashboard import DashboardSummary
from app.services.dashboard_service import DashboardService

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get(
    "/summary",
    response_model=DashboardSummary,
    summary="Aggregated operational overview computed from stored records",
)
def get_dashboard_summary(
    db: DbSession,
    user: CurrentUser,
    window_hours: int = Query(default=24, ge=1, le=168),
) -> DashboardSummary:
    return DashboardService(db).summary(window_hours=window_hours)
