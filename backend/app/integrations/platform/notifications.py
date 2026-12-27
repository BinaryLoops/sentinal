"""Outbound notifications with content sanitization, idempotent delivery tracking, retries and DLQ."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, NotFoundError
from app.integrations.events.redact import redact_secret_values, sanitize_text
from app.integrations.framework.contracts import CAP_NOTIFY, DeliveryResult, NotificationMessage
from app.integrations.framework.errors import CapabilityNotSupported, ConnectorError
from app.integrations.framework.registry import registry
from app.integrations.framework.vault import decrypt_secrets
from app.integrations.platform.audit import record_audit
from app.integrations.platform.service import IntegrationService
from app.models.enums import DeliveryStatus, IntegrationStatus
from app.models.incident import Incident
from app.models.integrations_platform import EventDelivery, IntegrationConnection

TOPICS = ("test", "incident", "approval", "escalation", "recovery", "summary")
MAX_ATTEMPTS = 5
BASE_BACKOFF_SECONDS = 30.0
MAX_BACKOFF_SECONDS = 3600.0


def _now(value: datetime | None = None) -> datetime:
    return value or datetime.now(timezone.utc)


def backoff_seconds(attempts: int, base: float = BASE_BACKOFF_SECONDS) -> float:
    return min(base * (2 ** max(attempts - 1, 0)), MAX_BACKOFF_SECONDS)


class NotificationService:
    def __init__(self, db: Session, service: IntegrationService | None = None, *, now: datetime | None = None, backoff_base: float = BASE_BACKOFF_SECONDS) -> None:
        self.db = db
        self.service = service or IntegrationService(db, now=now)
        self.now = now
        self.backoff_base = backoff_base

    # ------------------------------------------------------------------ message building
    def build_message(
        self,
        *,
        topic: str,
        title: str,
        text: str = "",
        severity: str = "info",
        fields: dict[str, str] | None = None,
        url: str = "",
        incident: Incident | None = None,
        dedupe_key: str = "",
    ) -> NotificationMessage:
        topic = topic.strip().lower()
        if topic not in TOPICS:
            raise BadRequestError(f"Unknown notification topic. Allowed: {', '.join(TOPICS)}")
        if topic != "test" and incident is None and not title.strip():
            raise BadRequestError("A title (or incident) is required")
        clean_fields: dict[str, str] = {}
        for key, value in list((fields or {}).items())[:20]:
            clean_fields[sanitize_text(str(key), 60)] = sanitize_text(str(value), 300)
        if incident is not None:
            severity = incident.severity.value
            title = title or f"[{incident.reference}] {incident.title}"
            text = text or incident.summary or incident.title
            clean_fields = {
                "Incident": incident.reference,
                "Status": incident.status.value,
                "Severity": incident.severity.value,
                "Service": incident.service.name if incident.service else "n/a",
                **clean_fields,
            }
        return NotificationMessage(
            topic=topic,
            title=sanitize_text(title or "SENTINEL notification", 200),
            text=sanitize_text(text, 2000),
            severity=sanitize_text(severity.lower(), 20) or "info",
            fields=clean_fields,
            url=url[:500],
            dedupe_key=dedupe_key[:160],
        )

    def _sanitize_for_connection(self, message: NotificationMessage, connection: IntegrationConnection) -> NotificationMessage:
        secret_values = list(decrypt_secrets(connection.encrypted_secrets).values())
        return NotificationMessage(
            topic=message.topic,
            title=redact_secret_values(message.title, secret_values),
            text=redact_secret_values(message.text, secret_values),
            severity=message.severity,
            fields={key: redact_secret_values(value, secret_values) for key, value in message.fields.items()},
            url=message.url,
            dedupe_key=message.dedupe_key,
        )

    # ------------------------------------------------------------------ send / track
    def _require_notify_connection(self, connection: IntegrationConnection) -> None:
        connector = registry.get(connection.connector_key)
        if connector is None or CAP_NOTIFY not in connector.definition.capabilities:
            raise BadRequestError("This connector does not support notifications")
        if connection.status == IntegrationStatus.disconnected:
            raise BadRequestError("This integration is disconnected")
        if not connection.enabled:
            raise BadRequestError("Enable the connection before sending notifications")

    async def send(
        self,
        connection: IntegrationConnection,
        message: NotificationMessage,
        *,
        actor=None,
        actor_label: str = "",
        idempotency_key: str = "",
    ) -> EventDelivery:
        self._require_notify_connection(connection)
        message = self._sanitize_for_connection(message, connection)
        key = (idempotency_key or message.dedupe_key or f"{connection.id}:{message.topic}:{uuid.uuid4()}")[:160]
        existing = self.db.scalar(
            select(EventDelivery).where(
                EventDelivery.organization_id == connection.organization_id,
                EventDelivery.idempotency_key == key,
            )
        )
        if existing is not None:
            return existing
        delivery = EventDelivery(
            organization_id=connection.organization_id,
            integration_id=connection.id,
            topic=message.topic,
            event_type=f"notification.{message.topic}",
            target=connection.name[:200],
            idempotency_key=key,
            status=DeliveryStatus.pending,
            attempts=0,
            max_attempts=MAX_ATTEMPTS,
            payload={
                "title": message.title,
                "text": message.text,
                "severity": message.severity,
                "fields": message.fields,
                "url": message.url,
            },
        )
        self.db.add(delivery)
        try:
            self.db.flush()
        except IntegrityError:
            self.db.rollback()
            return self.db.scalar(
                select(EventDelivery).where(
                    EventDelivery.organization_id == connection.organization_id,
                    EventDelivery.idempotency_key == key,
                )
            )
        await self._attempt(delivery, connection, message, actor=actor, actor_label=actor_label)
        self.db.commit()
        self.db.refresh(delivery)
        return delivery

    async def _attempt(self, delivery: EventDelivery, connection: IntegrationConnection, message: NotificationMessage, *, actor=None, actor_label: str = "") -> None:
        connector = registry.get(connection.connector_key)
        current = _now(self.now)
        delivery.attempts += 1
        result: DeliveryResult | None = None
        error_message = ""
        if connector is None:
            error_message = "Connector is not available"
        else:
            try:
                ctx = self.service.context(connection)
                result = await connector.notify(ctx, message)
            except CapabilityNotSupported as exc:
                error_message = exc.message
            except ConnectorError as exc:
                result = DeliveryResult(ok=False, response_status=exc.status_code, message=exc.message, retryable=exc.retryable)
            except Exception as exc:  # noqa: BLE001 - delivery failures are recorded on the row
                result = DeliveryResult(ok=False, message=f"Delivery error: {type(exc).__name__}", retryable=True)
        if result is None:
            delivery.status = DeliveryStatus.failed
            delivery.last_error = sanitize_text(error_message or "Delivery failed", 500)
        elif result.ok:
            delivery.status = DeliveryStatus.delivered
            delivery.response_status = result.response_status
            delivery.last_error = ""
            delivery.delivered_at = current
            delivery.next_attempt_at = None
        else:
            retryable = result.retryable and result.response_status not in (400, 401, 403, 404, 422)
            delivery.response_status = result.response_status
            delivery.last_error = sanitize_text(result.message or "Delivery failed", 500)
            if not retryable:
                delivery.status = DeliveryStatus.failed
                delivery.next_attempt_at = None
            elif delivery.attempts >= delivery.max_attempts:
                delivery.status = DeliveryStatus.dead_letter
                delivery.next_attempt_at = None
            else:
                delivery.status = DeliveryStatus.retrying
                delivery.next_attempt_at = current + timedelta(seconds=backoff_seconds(delivery.attempts, self.backoff_base))
        succeeded = delivery.status == DeliveryStatus.delivered
        record_audit(
            self.db,
            organization_id=connection.organization_id,
            event_type="notification.sent" if succeeded else "notification.failed",
            outcome="success" if succeeded else "failed",
            severity="info" if succeeded else ("error" if delivery.status in (DeliveryStatus.failed, DeliveryStatus.dead_letter) else "warning"),
            message=(
                f"Sent {delivery.topic} notification via '{connection.name}'"
                if succeeded
                else f"Failed to send {delivery.topic} notification via '{connection.name}' (attempt {delivery.attempts}): {delivery.last_error}"
            ),
            integration_id=connection.id,
            actor=actor,
            actor_label=actor_label,
            details={"delivery_id": str(delivery.id), "status": delivery.status.value, "attempts": delivery.attempts, "response_status": delivery.response_status},
        )

    async def retry_delivery(self, delivery_id: uuid.UUID, *, organization_id: uuid.UUID, actor=None, actor_label: str = "") -> EventDelivery:
        delivery = self.db.get(EventDelivery, delivery_id)
        if delivery is None or delivery.organization_id != organization_id:
            raise NotFoundError("Delivery not found")
        if delivery.status == DeliveryStatus.delivered:
            raise BadRequestError("Delivery was already successful")
        if delivery.integration_id is None:
            raise BadRequestError("The integration for this delivery no longer exists")
        connection = self.db.get(IntegrationConnection, delivery.integration_id)
        if connection is None:
            raise BadRequestError("The integration for this delivery no longer exists")
        self._require_notify_connection(connection)
        delivery.next_attempt_at = None
        payload = delivery.payload or {}
        message = NotificationMessage(
            topic=delivery.topic,
            title=str(payload.get("title") or "SENTINEL notification"),
            text=str(payload.get("text") or ""),
            severity=str(payload.get("severity") or "info"),
            fields={str(k): str(v) for k, v in (payload.get("fields") or {}).items()},
            url=str(payload.get("url") or ""),
            dedupe_key=delivery.idempotency_key,
        )
        await self._attempt(delivery, connection, message, actor=actor, actor_label=actor_label)
        self.db.commit()
        self.db.refresh(delivery)
        return delivery

    async def process_due(self, *, limit: int = 20) -> int:
        current = _now(self.now)
        due = list(
            self.db.scalars(
                select(EventDelivery)
                .where(
                    or_(
                        EventDelivery.status == DeliveryStatus.pending,
                        EventDelivery.status == DeliveryStatus.retrying,
                    ),
                    or_(EventDelivery.next_attempt_at.is_(None), EventDelivery.next_attempt_at <= current),
                )
                .order_by(EventDelivery.created_at)
                .limit(limit)
            )
        )
        sent = 0
        for delivery in due:
            if delivery.integration_id is None:
                continue
            connection = self.db.get(IntegrationConnection, delivery.integration_id)
            if connection is None or not connection.enabled or connection.status == IntegrationStatus.disconnected:
                continue
            payload = delivery.payload or {}
            message = NotificationMessage(
                topic=delivery.topic,
                title=str(payload.get("title") or ""),
                text=str(payload.get("text") or ""),
                severity=str(payload.get("severity") or "info"),
                fields={str(k): str(v) for k, v in (payload.get("fields") or {}).items()},
                url=str(payload.get("url") or ""),
                dedupe_key=delivery.idempotency_key,
            )
            await self._attempt(delivery, connection, message)
            if delivery.status == DeliveryStatus.delivered:
                sent += 1
        self.db.commit()
        return sent
