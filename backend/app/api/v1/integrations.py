import hmac

from fastapi import APIRouter, Header

from app.api.deps import DbSession
from app.core.config import get_settings
from app.core.exceptions import AppError
from app.schemas.telemetry import AlertWebhookResult, AlertmanagerWebhook
from app.services.alert_ingest import AlertIngestService

router = APIRouter(prefix="/integrations", tags=["integrations"])


class WebhookNotConfiguredError(AppError):
    status_code = 503
    code = "webhook_not_configured"


class WebhookUnauthorizedError(AppError):
    status_code = 401
    code = "unauthorized"


@router.post("/alertmanager/webhook", response_model=AlertWebhookResult)
def alertmanager_webhook(
    payload: AlertmanagerWebhook,
    db: DbSession,
    authorization: str | None = Header(default=None),
) -> AlertWebhookResult:
    expected = get_settings().alertmanager_webhook_token.strip()
    if not expected:
        raise WebhookNotConfiguredError(
            "Alertmanager webhook ingestion is not configured (set ALERTMANAGER_WEBHOOK_TOKEN)"
        )
    supplied = ""
    if authorization and authorization.lower().startswith("bearer "):
        supplied = authorization[7:].strip()
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise WebhookUnauthorizedError("Invalid or missing webhook token")
    return AlertIngestService(db).ingest(payload)
