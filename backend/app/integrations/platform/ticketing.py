"""Idempotent incident-to-ticket synchronization for ITSM connectors."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, NotFoundError
from app.integrations.events.redact import sanitize_text
from app.integrations.framework.contracts import CAP_TICKETING, TicketPayload
from app.integrations.framework.errors import CapabilityNotSupported, ConnectorError
from app.integrations.framework.registry import registry
from app.integrations.platform.audit import record_audit
from app.integrations.platform.service import IntegrationService
from app.models.enums import IntegrationStatus, TicketSyncStatus
from app.models.incident import Incident
from app.models.integrations_platform import IncidentTicket, IntegrationConnection


def _now(value: datetime | None = None) -> datetime:
    return value or datetime.now(timezone.utc)


def ticket_payload(incident: Incident) -> TicketPayload:
    return TicketPayload(
        incident_id=incident.id,
        number=incident.number,
        title=f"[SENTINEL] {incident.reference} {incident.title}"[:250],
        summary=sanitize_text(incident.summary or incident.title, 3000),
        severity=incident.severity.value,
        status=incident.status.value,
        service_name=incident.service.name if incident.service else "",
        url="/incidents/" + str(incident.id),
        labels={"sentinel_incident": incident.reference, "severity": incident.severity.value},
    )


def _identifier(connection: IntegrationConnection, link: IncidentTicket) -> str:
    if connection.connector_key == "jira":
        return link.external_key
    return link.external_id


class TicketService:
    def __init__(self, db: Session, service: IntegrationService | None = None, *, now: datetime | None = None) -> None:
        self.db = db
        self.service = service or IntegrationService(db, now=now)
        self.now = now

    def _incident(self, organization_id: uuid.UUID, incident_id: uuid.UUID) -> Incident:
        incident = self.db.get(Incident, incident_id)
        if incident is None or incident.organization_id != organization_id:
            raise NotFoundError("Incident not found")
        return incident

    def get_link(self, organization_id: uuid.UUID, link_id: uuid.UUID) -> IncidentTicket:
        link = self.db.get(IncidentTicket, link_id)
        if link is None or link.organization_id != organization_id:
            raise NotFoundError("Ticket link not found")
        return link

    def _require(self, connection: IntegrationConnection) -> None:
        connector = registry.get(connection.connector_key)
        if connector is None or CAP_TICKETING not in connector.definition.capabilities:
            raise BadRequestError("This connector does not support ticketing")
        if connection.status == IntegrationStatus.disconnected or not connection.enabled:
            raise BadRequestError("Enable the connection before creating tickets")

    async def create_or_sync(
        self,
        connection: IntegrationConnection,
        incident_id: uuid.UUID,
        *,
        actor=None,
        actor_label: str = "",
        comment: str | None = None,
    ) -> IncidentTicket:
        self._require(connection)
        incident = self._incident(connection.organization_id, incident_id)
        existing = self.db.scalar(
            select(IncidentTicket).where(
                IncidentTicket.incident_id == incident.id,
                IncidentTicket.integration_id == connection.id,
            )
        )
        if existing is not None:
            if comment:
                await self.add_comment(existing, comment, actor=actor, actor_label=actor_label)
            return await self.sync(existing, actor=actor, actor_label=actor_label)
        connector = self.service.require_connector(connection)
        ctx = self.service.context(connection)
        payload = ticket_payload(incident)
        try:
            receipt = await connector.create_ticket(ctx, payload)
        except CapabilityNotSupported as exc:
            raise BadRequestError(exc.message) from exc
        except ConnectorError as exc:
            self._audit_failure(connection, "ticket.failed", f"Could not create ticket: {exc.message}", actor, actor_label, {"incident_id": str(incident.id)})
            self.db.commit()
            raise BadRequestError(f"Could not create ticket: {exc.message}", {"code": exc.code}) from exc
        now = _now(self.now)
        link = IncidentTicket(
            organization_id=connection.organization_id,
            incident_id=incident.id,
            integration_id=connection.id,
            external_key=receipt.external_key[:120],
            external_id=receipt.external_id[:160],
            external_url=receipt.external_url[:500],
            external_status=receipt.external_status[:80],
            sync_status=TicketSyncStatus.synced if incident.status.value in ("resolved", "closed") else TicketSyncStatus.created,
            last_synced_at=now,
            created_by=getattr(actor, "id", None),
        )
        self.db.add(link)
        try:
            self.db.flush()
        except IntegrityError:
            self.db.rollback()
            link = self.db.scalar(
                select(IncidentTicket).where(
                    IncidentTicket.incident_id == incident.id,
                    IncidentTicket.integration_id == connection.id,
                )
            )
            return link
        record_audit(
            self.db,
            organization_id=connection.organization_id,
            event_type="ticket.created",
            message=f"Created {receipt.external_key} for {incident.reference} in '{connection.name}'",
            integration_id=connection.id,
            actor=actor,
            actor_label=actor_label,
            details={"incident_id": str(incident.id), "ticket_id": str(link.id), "external_key": link.external_key, "external_url": link.external_url},
        )
        self.db.commit()
        self.db.refresh(link)
        return link

    async def sync(self, link: IncidentTicket, *, actor=None, actor_label: str = "") -> IncidentTicket:
        connection = self.db.get(IntegrationConnection, link.integration_id)
        if connection is None:
            raise NotFoundError("Integration connection not found")
        self._require(connection)
        incident = self._incident(link.organization_id, link.incident_id)
        connector = self.service.require_connector(connection)
        ctx = self.service.context(connection)
        try:
            receipt = await connector.sync_ticket(ctx, _identifier(connection, link), ticket_payload(incident))
        except CapabilityNotSupported as exc:
            raise BadRequestError(exc.message) from exc
        except ConnectorError as exc:
            link.sync_status = TicketSyncStatus.failed
            link.last_error = sanitize_text(exc.message, 500)
            self._audit_failure(connection, "ticket.sync_failed", f"Ticket sync failed for {link.external_key}: {exc.message}", actor, actor_label, {"ticket_id": str(link.id)})
            self.db.commit()
            raise BadRequestError(f"Ticket sync failed: {exc.message}", {"code": exc.code}) from exc
        link.external_status = receipt.external_status[:80]
        if receipt.external_url:
            link.external_url = receipt.external_url[:500]
        link.sync_status = TicketSyncStatus.resolved if incident.status.value in ("resolved", "closed") else TicketSyncStatus.synced
        link.last_error = ""
        link.last_synced_at = _now(self.now)
        record_audit(
            self.db,
            organization_id=connection.organization_id,
            event_type="ticket.synced",
            message=f"Synced {link.external_key} for {incident.reference} (external status: {link.external_status or 'unknown'})",
            integration_id=connection.id,
            actor=actor,
            actor_label=actor_label,
            details={"ticket_id": str(link.id), "external_status": link.external_status, "sync_status": link.sync_status.value},
        )
        self.db.commit()
        self.db.refresh(link)
        return link

    async def add_comment(self, link: IncidentTicket, body: str, *, actor=None, actor_label: str = "") -> None:
        connection = self.db.get(IntegrationConnection, link.integration_id)
        if connection is None:
            raise NotFoundError("Integration connection not found")
        self._require(connection)
        connector = self.service.require_connector(connection)
        ctx = self.service.context(connection)
        text = sanitize_text(body, 4000)
        try:
            await connector.add_comment(ctx, _identifier(connection, link), text)
        except CapabilityNotSupported as exc:
            raise BadRequestError(exc.message) from exc
        except ConnectorError as exc:
            self._audit_failure(connection, "ticket.comment_failed", f"Comment failed for {link.external_key}: {exc.message}", actor, actor_label, {"ticket_id": str(link.id)})
            self.db.commit()
            raise BadRequestError(f"Comment failed: {exc.message}", {"code": exc.code}) from exc
        record_audit(
            self.db,
            organization_id=connection.organization_id,
            event_type="ticket.commented",
            message=f"Added comment to {link.external_key}",
            integration_id=connection.id,
            actor=actor,
            actor_label=actor_label,
            details={"ticket_id": str(link.id)},
        )
        self.db.commit()

    def list_links(self, organization_id: uuid.UUID, *, incident_id: uuid.UUID | None = None) -> list[IncidentTicket]:
        stmt = select(IncidentTicket).where(IncidentTicket.organization_id == organization_id)
        if incident_id:
            stmt = stmt.where(IncidentTicket.incident_id == incident_id)
        return list(self.db.scalars(stmt.order_by(IncidentTicket.created_at.desc())))

    def _audit_failure(self, connection: IntegrationConnection, event_type: str, message: str, actor, actor_label: str, details: dict) -> None:
        record_audit(
            self.db,
            organization_id=connection.organization_id,
            event_type=event_type,
            outcome="failed",
            severity="error",
            message=message[:500],
            integration_id=connection.id,
            actor=actor,
            actor_label=actor_label,
            details=details,
        )
