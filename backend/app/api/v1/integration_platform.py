"""Milestone 12 integration platform API: marketplace, connections, events, tickets, MCP tools."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Query, Request, status
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.core.config import get_settings
from app.core.exceptions import BadRequestError, ForbiddenError, NotFoundError
from app.integrations.events.changes import correlate_changes_for_incident
from app.integrations.events.ingest import WebhookIngestService
from app.integrations.platform.audit import record_audit
from app.integrations.platform.mcp import McpService
from app.integrations.platform.notifications import NotificationService
from app.integrations.platform.service import IntegrationService
from app.integrations.platform.ticketing import TicketService
from app.models.incident import Incident
from app.models.integrations_platform import (
    ChangeEvent,
    EventDelivery,
    IncidentTicket,
    McpToolCall,
    WebhookEvent,
)
from app.schemas.integrations_platform import (
    ChangeLinkRequest,
    ConnectionCreate,
    ConnectionUpdate,
    NotificationSendRequest,
    TicketCommentRequest,
    TicketCreateRequest,
    ToolCallRequest,
    ToolDecisionRequest,
    ToolPolicyUpdate,
    audit_read,
    change_read,
    connection_read,
    delivery_read,
    event_read,
    health_read,
    health_result_read,
    resource_read,
    sync_read,
    ticket_read,
    tool_call_read,
)
from app.security.permissions import Permission, has_permission

router = APIRouter(prefix="/integrations", tags=["integrations"])


def _conn(service: IntegrationService, current_user, connection_id: uuid.UUID):
    return service.get_connection(current_user.organization_id, connection_id)


def _require_secrets_permission(current_user) -> None:
    if not has_permission(current_user, Permission.INTEGRATIONS_SECRETS):
        raise ForbiddenError(
            "Permission integrations:secrets is required to set or rotate credentials",
            {"required_permission": Permission.INTEGRATIONS_SECRETS.value},
        )


def _incident(db, organization_id: uuid.UUID, incident_id: uuid.UUID) -> Incident:
    incident = db.get(Incident, incident_id)
    if incident is None or incident.organization_id != organization_id:
        raise NotFoundError("Incident not found")
    return incident


# --------------------------------------------------------------------------- marketplace


@router.get("/catalog")
def catalog(current_user: CurrentUser, db: DbSession):
    return {"connectors": IntegrationService(db).catalog()}


@router.get("/overview")
def overview(current_user: CurrentUser, db: DbSession):
    return IntegrationService(db).overview(current_user.organization_id)


@router.get("/connections")
def list_connections(
    current_user: CurrentUser,
    db: DbSession,
    category: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None),
):
    service = IntegrationService(db)
    rows = service.list_connections(current_user.organization_id, category=category, status=status_filter, query=q)
    prefix = get_settings().api_v1_prefix
    return {"connections": [connection_read(row, api_prefix=prefix) for row in rows]}


@router.post("/connections", status_code=status.HTTP_201_CREATED)
def create_connection(payload: ConnectionCreate, current_user: CurrentUser, db: DbSession):
    if payload.secrets:
        _require_secrets_permission(current_user)
    service = IntegrationService(db)
    connection = service.create_connection(
        organization_id=current_user.organization_id,
        actor=current_user,
        connector_key=payload.connector_key,
        name=payload.name,
        description=payload.description,
        config=payload.config,
        secrets=payload.secrets,
    )
    return connection_read(connection, api_prefix=get_settings().api_v1_prefix)


@router.get("/connections/{connection_id}")
def get_connection(connection_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    service = IntegrationService(db)
    return connection_read(_conn(service, current_user, connection_id), api_prefix=get_settings().api_v1_prefix)


@router.patch("/connections/{connection_id}")
def update_connection(connection_id: uuid.UUID, payload: ConnectionUpdate, current_user: CurrentUser, db: DbSession):
    if payload.secrets:
        _require_secrets_permission(current_user)
    service = IntegrationService(db)
    connection = service.update_connection(
        _conn(service, current_user, connection_id),
        actor=current_user,
        name=payload.name,
        description=payload.description,
        config=payload.config,
        secrets=payload.secrets,
        clear_secrets=payload.clear_secrets,
    )
    return connection_read(connection, api_prefix=get_settings().api_v1_prefix)


@router.delete("/connections/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_connection(connection_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    service = IntegrationService(db)
    service.delete_connection(_conn(service, current_user, connection_id), actor=current_user)
    return None


@router.post("/connections/{connection_id}/disconnect")
def disconnect_connection(connection_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    service = IntegrationService(db)
    connection = service.disconnect_connection(_conn(service, current_user, connection_id), actor=current_user)
    return connection_read(connection, api_prefix=get_settings().api_v1_prefix)


@router.post("/connections/{connection_id}/enable")
def enable_connection(connection_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    service = IntegrationService(db)
    connection = service.set_enabled(_conn(service, current_user, connection_id), actor=current_user, enabled=True)
    return connection_read(connection, api_prefix=get_settings().api_v1_prefix)


@router.post("/connections/{connection_id}/disable")
def disable_connection(connection_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    service = IntegrationService(db)
    connection = service.set_enabled(_conn(service, current_user, connection_id), actor=current_user, enabled=False)
    return connection_read(connection, api_prefix=get_settings().api_v1_prefix)


@router.post("/connections/{connection_id}/test")
async def test_connection(connection_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    service = IntegrationService(db)
    result = await service.test_connection(_conn(service, current_user, connection_id), actor=current_user)
    return {"test": health_result_read(result)}


@router.post("/connections/{connection_id}/health")
async def check_health(connection_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    service = IntegrationService(db)
    result = await service.health_check(_conn(service, current_user, connection_id), actor=current_user)
    return {"health": health_result_read(result)}


@router.get("/connections/{connection_id}/health")
def health_history(connection_id: uuid.UUID, current_user: CurrentUser, db: DbSession, limit: int = Query(default=20, ge=1, le=100)):
    service = IntegrationService(db)
    rows = service.list_health(_conn(service, current_user, connection_id), limit=limit)
    return {"checks": [health_read(row) for row in rows]}


@router.post("/connections/{connection_id}/sync")
async def sync_connection(connection_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    service = IntegrationService(db)
    run = await service.sync(_conn(service, current_user, connection_id), actor=current_user)
    return sync_read(run)


@router.get("/connections/{connection_id}/syncs")
def sync_history(connection_id: uuid.UUID, current_user: CurrentUser, db: DbSession, limit: int = Query(default=20, ge=1, le=100)):
    service = IntegrationService(db)
    rows = service.list_syncs(_conn(service, current_user, connection_id), limit=limit)
    return {"syncs": [sync_read(row) for row in rows]}


@router.get("/connections/{connection_id}/audit")
def connection_audit(connection_id: uuid.UUID, current_user: CurrentUser, db: DbSession, limit: int = Query(default=30, ge=1, le=100)):
    service = IntegrationService(db)
    connection = _conn(service, current_user, connection_id)
    rows = service.list_audit(current_user.organization_id, integration_id=connection.id, limit=limit)
    return {"entries": [audit_read(row) for row in rows]}


@router.get("/connections/{connection_id}/errors")
def connection_errors(connection_id: uuid.UUID, current_user: CurrentUser, db: DbSession, limit: int = Query(default=20, ge=1, le=100)):
    service = IntegrationService(db)
    connection = _conn(service, current_user, connection_id)
    audit_errors = service.list_audit(current_user.organization_id, integration_id=connection.id, outcome="failed", limit=limit)
    events = list(
        db.scalars(
            select(WebhookEvent)
            .where(WebhookEvent.integration_id == connection.id, WebhookEvent.status.in_(("failed", "dead_letter")))
            .order_by(WebhookEvent.received_at.desc())
            .limit(limit)
        )
    )
    deliveries = list(
        db.scalars(
            select(EventDelivery)
            .where(EventDelivery.integration_id == connection.id, EventDelivery.status.in_(("failed", "dead_letter")))
            .order_by(EventDelivery.created_at.desc())
            .limit(limit)
        )
    )
    return {
        "audit_errors": [audit_read(row) for row in audit_errors],
        "webhook_errors": [event_read(row) for row in events],
        "delivery_errors": [delivery_read(row) for row in deliveries],
    }


@router.get("/connections/{connection_id}/resources")
def connection_resources(connection_id: uuid.UUID, current_user: CurrentUser, db: DbSession, limit: int = Query(default=200, ge=1, le=500)):
    service = IntegrationService(db)
    connection = _conn(service, current_user, connection_id)
    rows = service.list_resources(current_user.organization_id, integration_id=connection.id, limit=limit)
    return {"resources": [resource_read(row) for row in rows]}


@router.get("/resources")
def list_resources(
    current_user: CurrentUser,
    db: DbSession,
    integration_id: uuid.UUID | None = Query(default=None),
    resource_type: str | None = Query(default=None),
    provider: str | None = Query(default=None),
    environment: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=200, ge=1, le=500),
):
    rows = IntegrationService(db).list_resources(
        current_user.organization_id,
        integration_id=integration_id,
        resource_type=resource_type,
        provider=provider,
        environment=environment,
        status=status_filter,
        limit=limit,
    )
    return {"resources": [resource_read(row) for row in rows]}


@router.get("/audit")
def list_audit(
    current_user: CurrentUser,
    db: DbSession,
    integration_id: uuid.UUID | None = Query(default=None),
    outcome: str | None = Query(default=None),
    event_type: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
):
    rows = IntegrationService(db).list_audit(
        current_user.organization_id, integration_id=integration_id, outcome=outcome, event_type=event_type, limit=limit
    )
    return {"entries": [audit_read(row) for row in rows]}


# --------------------------------------------------------------------------- webhooks & events


@router.post("/webhooks/{connection_id}", status_code=status.HTTP_202_ACCEPTED)
async def inbound_webhook(connection_id: uuid.UUID, request: Request, db: DbSession):
    """Public provider webhook endpoint. Authenticity is proven by the signature, not a session."""
    service = IntegrationService(db)
    connection = service.resolve_inbound(connection_id)
    body = await request.body()
    if len(body) > 256 * 1024:
        raise BadRequestError("Webhook payload is too large")
    ingest = WebhookIngestService(db, service)
    result = await ingest.receive(
        connection,
        headers={key: value for key, value in request.headers.items()},
        body=body,
    )
    event = result.event
    return {
        "accepted": result.accepted,
        "duplicate": result.duplicate,
        "event_id": str(event.id) if event is not None else None,
        "event_type": event.event_type if event is not None else None,
        "status": event.status.value if event is not None else None,
        "linked_incident_id": (event.normalized or {}).get("linked_incident_id") if event is not None else None,
    }


@router.get("/events")
def list_events(
    current_user: CurrentUser,
    db: DbSession,
    integration_id: uuid.UUID | None = Query(default=None),
    category: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
):
    stmt = select(WebhookEvent).where(WebhookEvent.organization_id == current_user.organization_id)
    if integration_id:
        stmt = stmt.where(WebhookEvent.integration_id == integration_id)
    if category:
        stmt = stmt.where(WebhookEvent.category == category)
    if status_filter:
        stmt = stmt.where(WebhookEvent.status == status_filter)
    rows = list(db.scalars(stmt.order_by(WebhookEvent.received_at.desc()).limit(limit)))
    return {"events": [event_read(row) for row in rows]}


@router.get("/events/{event_id}")
def get_event(event_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    event = db.get(WebhookEvent, event_id)
    if event is None or event.organization_id != current_user.organization_id:
        raise NotFoundError("Webhook event not found")
    return event_read(event, include_payload=True)


@router.post("/events/{event_id}/replay")
async def replay_event(event_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    event = await WebhookIngestService(db).replay(event_id, actor=current_user, organization_id=current_user.organization_id)
    return event_read(event, include_payload=True)


@router.get("/deliveries")
def list_deliveries(
    current_user: CurrentUser,
    db: DbSession,
    integration_id: uuid.UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
):
    stmt = select(EventDelivery).where(EventDelivery.organization_id == current_user.organization_id)
    if integration_id:
        stmt = stmt.where(EventDelivery.integration_id == integration_id)
    if status_filter:
        stmt = stmt.where(EventDelivery.status == status_filter)
    rows = list(db.scalars(stmt.order_by(EventDelivery.created_at.desc()).limit(limit)))
    return {"deliveries": [delivery_read(row) for row in rows]}


@router.post("/deliveries/{delivery_id}/retry")
async def retry_delivery(delivery_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    delivery = await NotificationService(db).retry_delivery(
        delivery_id, organization_id=current_user.organization_id, actor=current_user
    )
    return delivery_read(delivery)


@router.post("/notifications", status_code=status.HTTP_201_CREATED)
async def send_notification(payload: NotificationSendRequest, current_user: CurrentUser, db: DbSession):
    service = IntegrationService(db)
    connection = service.get_connection(current_user.organization_id, payload.connection_id)
    incident = _incident(db, current_user.organization_id, payload.incident_id) if payload.incident_id else None
    notifications = NotificationService(db, service)
    message = notifications.build_message(
        topic=payload.topic,
        title=payload.title,
        text=payload.text,
        severity=payload.severity,
        fields=payload.fields,
        url=payload.url,
        incident=incident,
        dedupe_key=payload.idempotency_key or "",
    )
    delivery = await notifications.send(
        connection, message, actor=current_user, idempotency_key=payload.idempotency_key or ""
    )
    return delivery_read(delivery)


# --------------------------------------------------------------------------- ITSM tickets


@router.post("/connections/{connection_id}/tickets", status_code=status.HTTP_201_CREATED)
async def create_ticket(connection_id: uuid.UUID, payload: TicketCreateRequest, current_user: CurrentUser, db: DbSession):
    service = IntegrationService(db)
    connection = service.get_connection(current_user.organization_id, connection_id)
    link = await TicketService(db, service).create_or_sync(
        connection, payload.incident_id, actor=current_user, comment=payload.comment
    )
    return ticket_read(link)


@router.get("/tickets")
def list_tickets(current_user: CurrentUser, db: DbSession, incident_id: uuid.UUID | None = Query(default=None)):
    rows = TicketService(db).list_links(current_user.organization_id, incident_id=incident_id)
    return {"tickets": [ticket_read(row) for row in rows]}


@router.post("/tickets/{link_id}/sync")
async def sync_ticket(link_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    service = TicketService(db)
    link = service.get_link(current_user.organization_id, link_id)
    return ticket_read(await service.sync(link, actor=current_user))


@router.post("/tickets/{link_id}/comments", status_code=status.HTTP_204_NO_CONTENT)
async def comment_ticket(link_id: uuid.UUID, payload: TicketCommentRequest, current_user: CurrentUser, db: DbSession):
    service = TicketService(db)
    link = service.get_link(current_user.organization_id, link_id)
    await service.add_comment(link, payload.comment, actor=current_user)
    return None


# --------------------------------------------------------------------------- change correlation


@router.get("/changes")
def list_changes(
    current_user: CurrentUser,
    db: DbSession,
    incident_id: uuid.UUID | None = Query(default=None),
    service_id: uuid.UUID | None = Query(default=None),
    source: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
):
    stmt = select(ChangeEvent).where(ChangeEvent.organization_id == current_user.organization_id)
    if incident_id:
        stmt = stmt.where(ChangeEvent.incident_id == incident_id)
    if service_id:
        stmt = stmt.where(ChangeEvent.service_id == service_id)
    if source:
        stmt = stmt.where(ChangeEvent.source == source)
    rows = list(db.scalars(stmt.order_by(ChangeEvent.occurred_at.desc()).limit(limit)))
    return {"changes": [change_read(row) for row in rows]}


@router.get("/incidents/{incident_id}/changes")
def incident_changes(incident_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    incident = _incident(db, current_user.organization_id, incident_id)
    rows = correlate_changes_for_incident(db, incident)
    db.commit()
    return {"incident_id": str(incident.id), "changes": [change_read(row) for row in rows]}


@router.post("/changes/{change_id}/link")
def link_change(change_id: uuid.UUID, payload: ChangeLinkRequest, current_user: CurrentUser, db: DbSession):
    change = db.get(ChangeEvent, change_id)
    if change is None or change.organization_id != current_user.organization_id:
        raise NotFoundError("Change event not found")
    incident = _incident(db, current_user.organization_id, payload.incident_id)
    change.incident_id = incident.id
    record_audit(
        db,
        organization_id=current_user.organization_id,
        event_type="change.linked",
        message=f"Linked change {change.title or change.external_id} to {incident.reference}",
        integration_id=change.integration_id,
        actor=current_user,
        details={"change_id": str(change.id), "incident_id": str(incident.id)},
    )
    db.commit()
    db.refresh(change)
    return change_read(change)


# --------------------------------------------------------------------------- MCP tools


@router.get("/mcp/tools")
def list_tools(current_user: CurrentUser, db: DbSession):
    return {"tools": McpService(db).list_tools(current_user.organization_id, current_user)}


@router.patch("/mcp/tools/{tool_name}/policy")
def update_tool_policy(tool_name: str, payload: ToolPolicyUpdate, current_user: CurrentUser, db: DbSession):
    state = McpService(db).update_policy(
        current_user.organization_id,
        tool_name=tool_name,
        enabled=payload.enabled,
        approval_required=payload.approval_required,
        actor=current_user,
        actor_label=current_user.email,
    )
    return {"tool": tool_name, **state}


@router.post("/mcp/tools/{tool_name}/call")
async def call_tool(tool_name: str, payload: ToolCallRequest, current_user: CurrentUser, db: DbSession):
    call = await McpService(db).call(
        current_user.organization_id,
        actor=current_user,
        actor_label=current_user.email,
        tool_name=tool_name,
        arguments=payload.arguments,
    )
    return tool_call_read(call)


@router.get("/mcp/calls")
def list_tool_calls(
    current_user: CurrentUser,
    db: DbSession,
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
):
    rows = McpService(db).list_calls(current_user.organization_id, limit=limit, status=status_filter)
    return {"calls": [tool_call_read(row) for row in rows]}


@router.post("/mcp/calls/{call_id}/decision")
async def decide_tool_call(call_id: uuid.UUID, payload: ToolDecisionRequest, current_user: CurrentUser, db: DbSession):
    call = await McpService(db).decide(
        current_user.organization_id,
        call_id=call_id,
        approver=current_user,
        approve=payload.approve,
        actor_label=current_user.email,
    )
    return tool_call_read(call)
