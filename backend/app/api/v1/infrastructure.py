from fastapi import APIRouter

from app.api.deps import CurrentUser, DbSession
from app.schemas.dashboard import InfrastructureOverview
from app.services.infrastructure_service import InfrastructureService

router = APIRouter(prefix="/infrastructure", tags=["infrastructure"])


@router.get(
    "/overview",
    response_model=InfrastructureOverview,
    summary="Monitoring sources (simulated / not configured) and service health by environment",
)
async def get_infrastructure_overview(db: DbSession, user: CurrentUser) -> InfrastructureOverview:
    return await InfrastructureService(db).overview()
