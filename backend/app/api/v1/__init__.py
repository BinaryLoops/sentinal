from fastapi import APIRouter

from app.api.v1 import (
    alerts,
    auth,
    command,
    dashboard,
    execution,
    incidents,
    infrastructure,
    integration_platform,
    integrations,
    intelligence,
    knowledge,
    monitoring,
    orchestration,
    predictive,
    reliability,
    remediation,
    security,
    services,
    sre,
    telemetry,
    twin,
)

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(services.router)
api_router.include_router(monitoring.router)
api_router.include_router(alerts.router)
api_router.include_router(incidents.router)
api_router.include_router(dashboard.router)
api_router.include_router(infrastructure.router)
api_router.include_router(telemetry.router)
api_router.include_router(integrations.router)
api_router.include_router(integration_platform.router)
api_router.include_router(intelligence.router)
api_router.include_router(knowledge.router)
api_router.include_router(remediation.router)
api_router.include_router(execution.router)
api_router.include_router(orchestration.router)
api_router.include_router(predictive.router)
api_router.include_router(sre.router)
api_router.include_router(command.router)
api_router.include_router(security.router)
api_router.include_router(twin.router)
api_router.include_router(reliability.router)
