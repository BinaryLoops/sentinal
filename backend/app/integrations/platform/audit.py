"""Append-only integration audit trail, including mirroring key events to the security audit log."""

from __future__ import annotations

import logging
import uuid

from sqlalchemy.orm import Session

from app.core.tenancy import DEFAULT_ORGANIZATION_ID
from app.models.integrations_platform import IntegrationAuditLog
from app.services.security_audit import SecurityAuditService

logger = logging.getLogger("sentinel.integrations")

SECURITY_EVENT_MAP = {
    "connection.created": "integration.connected",
    "connection.disconnected": "integration.disconnected",
    "connection.deleted": "integration.disconnected",
    "connection.secrets_rotated": "integration.secret_rotated",
    "mcp.policy_changed": "integration.tool_policy_changed",
    "mcp.tool_denied": "integration.tool_denied",
    "mcp.tool_approval_decided": "integration.tool_approved",
    "cloud.inventory_synced": "integration.cloud_synced",
}


def record_audit(
    db: Session,
    *,
    organization_id: uuid.UUID | None,
    event_type: str,
    outcome: str = "success",
    severity: str = "info",
    message: str = "",
    integration_id: uuid.UUID | None = None,
    actor=None,
    actor_label: str = "",
    details: dict | None = None,
) -> IntegrationAuditLog:
    org = organization_id or DEFAULT_ORGANIZATION_ID
    entry = IntegrationAuditLog(
        organization_id=org,
        integration_id=integration_id,
        event_type=event_type[:64],
        outcome=outcome[:16],
        severity=severity[:16],
        message=(message or "")[:500],
        actor_user_id=getattr(actor, "id", None),
        actor_label=(actor_label or getattr(actor, "email", "") or "")[:160],
        details=details or {},
    )
    db.add(entry)
    db.flush()
    security_type = SECURITY_EVENT_MAP.get(event_type)
    if security_type:
        try:
            SecurityAuditService(db).record(
                event_type=security_type,
                outcome=outcome,
                severity=severity,
                actor=actor,
                actor_email=actor_label,
                resource_type="integration" if integration_id else "integration_platform",
                resource_id=str(integration_id or "")[:64],
                details={"message": (message or "")[:200], **(details or {})},
                organization_id=org,
            )
        except Exception as exc:  # noqa: BLE001 - audit mirroring must not break the operation
            logger.warning("Security audit mirror failed: %s", type(exc).__name__)
    return entry
