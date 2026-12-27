"""Inbound webhook ingestion: signature verification, replay window, idempotency, DLQ."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, NotFoundError
from app.integrations.events.changes import upsert_change_event
from app.integrations.events.normalize import normalize_inbound, safe_payload
from app.integrations.events.redact import redact_secret_values, sanitize_text
from app.integrations.events.signatures import (
    verify_generic_signature,
    verify_github_signature,
    verify_shared_token,
)
from app.integrations.framework.errors import WebhookSignatureError
from app.integrations.framework.registry import registry
from app.integrations.framework.vault import decrypt_secrets
from app.integrations.platform.audit import record_audit
from app.integrations.platform.service import IntegrationService
from app.models.enums import WebhookEventStatus
from app.models.integrations_platform import IntegrationConnection, WebhookEvent

MAX_EVENT_ATTEMPTS = 5


def _now(value: datetime | None = None) -> datetime:
    return value or datetime.now(timezone.utc)


def _header(headers: dict[str, str], name: str) -> str | None:
    return headers.get(name.lower()) or headers.get(name)


class IngestResult:
    def __init__(self, event: WebhookEvent, *, duplicate: bool = False, accepted: bool = True) -> None:
        self.event = event
        self.duplicate = duplicate
        self.accepted = accepted


class WebhookIngestService:
    def __init__(self, db: Session, service: IntegrationService | None = None, *, now: datetime | None = None) -> None:
        self.db = db
        self.service = service or IntegrationService(db, now=now)
        self.now = now

    # ------------------------------------------------------------------ signature
    def _verify(self, connection: IntegrationConnection, headers: dict[str, str], body: bytes) -> tuple[datetime | None, str | None]:
        """Verify the provider signature. Returns (signed timestamp, configured inbound source label)."""
        definition = registry.definition(connection.connector_key)
        secrets = decrypt_secrets(connection.encrypted_secrets)
        current = _now(self.now)
        if connection.connector_key == "github":
            verify_github_signature(secrets.get("webhook_secret", ""), _header(headers, "x-hub-signature-256"), body)
            return None, str(connection.config.get("repository") or "")
        if connection.connector_key == "gitlab":
            verify_shared_token(secrets.get("webhook_secret", ""), _header(headers, "x-gitlab-token"))
            return None, str(connection.config.get("project_id") or "")
        secret_key = "signing_secret" if connection.connector_key == "webhook" else "webhook_secret"
        skew = int(definition.webhook_skew_seconds) if definition else 300
        sent_at = verify_generic_signature(
            secrets.get(secret_key, ""),
            _header(headers, "x-sentinel-timestamp"),
            _header(headers, "x-sentinel-signature"),
            body,
            now=current,
            skew_seconds=skew,
        )
        return sent_at, None

    def _reject(self, connection: IntegrationConnection, reason: str, message: str) -> None:
        record_audit(
            self.db,
            organization_id=connection.organization_id,
            event_type="webhook.rejected",
            outcome="failed",
            severity="warning",
            message=f"Rejected webhook for '{connection.name}': {message}",
            integration_id=connection.id,
            details={"reason": reason, "connector_key": connection.connector_key},
        )
        self.db.commit()

    # ------------------------------------------------------------------ ingestion
    async def receive(
        self,
        connection: IntegrationConnection,
        *,
        headers: dict[str, str],
        body: bytes,
        event_name: str = "",
        delivery_id: str = "",
    ) -> IngestResult:
        headers = {key.lower(): value for key, value in headers.items()}
        if not connection.enabled or connection.status.value in ("disconnected", "disabled"):
            raise BadRequestError("This integration is not accepting events")
        connector = registry.get(connection.connector_key)
        if connector is None or not connector.definition.inbound:
            raise NotFoundError("Webhook endpoint not found")
        definition = connector.definition
        current = _now(self.now)

        try:
            signed_at, source_label = self._verify(connection, headers, body)
        except WebhookSignatureError as exc:
            self._reject(connection, exc.reason, exc.message)
            error = BadRequestError(f"Webhook rejected: {exc.message}", {"reason": exc.reason})
            error.status_code = 401
            error.code = "webhook_signature_invalid"
            raise error from None

        if connection.connector_key == "github":
            event_name = event_name or headers.get("x-github-event", "")
            delivery_id = delivery_id or headers.get("x-github-delivery", "")
        elif connection.connector_key == "gitlab":
            event_name = event_name or headers.get("x-gitlab-event", "")
            delivery_id = delivery_id or headers.get("x-gitlab-event-uuid", "")
        else:
            event_name = event_name or headers.get("x-sentinel-event", "")
            delivery_id = delivery_id or headers.get("x-sentinel-delivery", "")
        delivery_id = (delivery_id or f"sha256:{hashlib.sha256(body).hexdigest()}")[:160]
        event_name = (event_name or "event")[:120]

        existing = self.db.scalar(
            select(WebhookEvent).where(
                WebhookEvent.integration_id == connection.id,
                WebhookEvent.delivery_id == delivery_id,
            )
        )
        if existing is not None:
            record_audit(
                self.db,
                organization_id=connection.organization_id,
                event_type="webhook.duplicate",
                message=f"Duplicate delivery {delivery_id} ignored for '{connection.name}'",
                integration_id=connection.id,
                details={"delivery_id": delivery_id, "existing_event_id": str(existing.id)},
            )
            self.db.commit()
            return IngestResult(existing, duplicate=True, accepted=True)

        try:
            payload = json.loads(body.decode("utf-8")) if body else {}
        except (UnicodeDecodeError, ValueError):
            event = WebhookEvent(
                organization_id=connection.organization_id,
                integration_id=connection.id,
                source=connection.connector_key,
                delivery_id=delivery_id,
                event_type=event_name,
                category="other",
                status=WebhookEventStatus.dead_letter,
                signature_verified=True,
                signature_timestamp=signed_at,
                payload={},
                normalized={},
                attempts=MAX_EVENT_ATTEMPTS,
                last_error="Payload is not valid JSON",
                received_at=current,
            )
            self.db.add(event)
            record_audit(
                self.db,
                organization_id=connection.organization_id,
                event_type="webhook.failed",
                outcome="failed",
                severity="error",
                message=f"Malformed JSON webhook rejected for '{connection.name}'",
                integration_id=connection.id,
                details={"delivery_id": delivery_id, "reason": "invalid_json"},
            )
            self.db.commit()
            raise BadRequestError("Webhook payload is not valid JSON") from None

        normalized = normalize_inbound(connection.connector_key, event_name, payload, dict(connection.config or {}), current)
        secrets = decrypt_secrets(connection.encrypted_secrets)
        stored_payload = self._redact_payload(payload, list(secrets.values()))
        event = WebhookEvent(
            organization_id=connection.organization_id,
            integration_id=connection.id,
            source=connection.connector_key,
            delivery_id=delivery_id,
            event_type=normalized["event_type"],
            category=normalized["category"],
            status=WebhookEventStatus.received,
            signature_verified=True,
            signature_timestamp=signed_at,
            payload=stored_payload,
            normalized=normalized,
            attempts=0,
            received_at=current,
        )
        self.db.add(event)
        try:
            self.db.flush()
        except IntegrityError:
            self.db.rollback()
            existing = self.db.scalar(
                select(WebhookEvent).where(
                    WebhookEvent.integration_id == connection.id,
                    WebhookEvent.delivery_id == delivery_id,
                )
            )
            return IngestResult(existing, duplicate=True, accepted=True)

        record_audit(
            self.db,
            organization_id=connection.organization_id,
            event_type="webhook.received",
            message=f"Received {normalized['event_type']} from '{connection.name}'",
            integration_id=connection.id,
            details={"event_id": str(event.id), "delivery_id": delivery_id, "event_type": normalized["event_type"], "category": normalized["category"], "source_label": source_label},
        )
        self._process(event, connection, payload, event_name, source_label)
        self.db.commit()
        self.db.refresh(event)
        return IngestResult(event, duplicate=False, accepted=True)

    def _redact_payload(self, payload, secret_values: list[str]):
        cleaned = safe_payload(payload)
        for secret in secret_values:
            if secret and len(secret) >= 6:
                text = json.dumps(cleaned, default=str)
                if secret in text:
                    cleaned = json.loads(redact_secret_values(text, [secret]))
        return cleaned if isinstance(cleaned, dict) else {"value": cleaned}

    def _process(self, event: WebhookEvent, connection: IntegrationConnection, payload: dict, event_name: str, source_label: str | None) -> None:
        normalized = event.normalized or {}
        change = normalized.get("change")
        if isinstance(change, dict):
            source = str(source_label or connection.connector_key) if connection.connector_key != "ci_cd" else str((connection.config or {}).get("source_label") or "ci")
            if connection.connector_key == "github" and not source:
                source = "github"
            if connection.connector_key == "gitlab" and not source:
                source = "gitlab"
            change_event, created = upsert_change_event(
                self.db,
                organization_id=connection.organization_id,
                integration_id=connection.id,
                source=source,
                change=change,
                now=event.received_at,
            )
            normalized["change_event_id"] = str(change_event.id)
            normalized["change_event_created"] = created
            if change_event.incident_id:
                normalized["linked_incident_id"] = str(change_event.incident_id)
            event.normalized = normalized
        event.status = WebhookEventStatus.processed
        event.processed_at = _now(self.now)
        event.last_error = ""
        record_audit(
            self.db,
            organization_id=connection.organization_id,
            event_type="webhook.processed",
            message=f"Processed {event.event_type} for '{connection.name}'",
            integration_id=connection.id,
            details={"event_id": str(event.id), "linked_incident_id": normalized.get("linked_incident_id")},
        )

    # ------------------------------------------------------------------ replay & retry
    async def replay(self, event_id: uuid.UUID, *, actor=None, organization_id: uuid.UUID | None = None) -> WebhookEvent:
        event = self.db.get(WebhookEvent, event_id)
        if event is None or (organization_id is not None and event.organization_id != organization_id):
            raise NotFoundError("Webhook event not found")
        if event.status == WebhookEventStatus.processed:
            raise BadRequestError("Processed events cannot be replayed")
        connection = self.db.get(IntegrationConnection, event.integration_id)
        if connection is None or not connection.enabled or connection.status.value == "disconnected":
            raise BadRequestError("The source integration is disconnected; replay is not possible")
        event.attempts += 1
        if event.attempts > MAX_EVENT_ATTEMPTS:
            event.status = WebhookEventStatus.dead_letter
            self.db.commit()
            raise BadRequestError("Event exceeded the maximum replay attempts")
        try:
            payload = event.payload or {}
            if isinstance(payload, dict) and set(payload.keys()) == {"value"}:
                payload = payload["value"] if isinstance(payload["value"], dict) else {}
            source_label = str(connection.config.get(({"github": "repository", "gitlab": "project_id"}).get(connection.connector_key, "source_label")) or "")
            self._process(event, connection, payload, event.event_type, source_label or None)
        except Exception as exc:  # noqa: BLE001 - a failed replay is recorded, never crashes the worker
            event.last_error = sanitize_text(f"{type(exc).__name__}: {exc}", 500)
            event.status = WebhookEventStatus.dead_letter if event.attempts >= MAX_EVENT_ATTEMPTS else WebhookEventStatus.failed
            record_audit(
                self.db,
                organization_id=connection.organization_id,
                event_type="webhook.replay_failed",
                outcome="failed",
                severity="error",
                message=f"Replay failed for event {event.id}",
                integration_id=connection.id,
                actor=actor,
                details={"event_id": str(event.id), "attempts": event.attempts},
            )
            self.db.commit()
            return event
        record_audit(
            self.db,
            organization_id=connection.organization_id,
            event_type="webhook.replayed",
            message=f"Replayed event {event.id} ({event.event_type})",
            integration_id=connection.id,
            actor=actor,
            details={"event_id": str(event.id), "attempts": event.attempts},
        )
        self.db.commit()
        self.db.refresh(event)
        return event

    async def process_due(self, *, limit: int = 20) -> int:
        due = list(
            self.db.scalars(
                select(WebhookEvent)
                .where(WebhookEvent.status == WebhookEventStatus.failed, WebhookEvent.attempts < MAX_EVENT_ATTEMPTS)
                .order_by(WebhookEvent.received_at)
                .limit(limit)
            )
        )
        processed = 0
        for event in due:
            result = await self.replay(event.id)
            if result.status == WebhookEventStatus.processed:
                processed += 1
        return processed


def expected_replay_window(definition_skew: int) -> timedelta:
    return timedelta(seconds=max(int(definition_skew), 0))
