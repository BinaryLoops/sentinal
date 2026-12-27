"""Request/response schemas and serializers for the integrations platform API."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.integrations.framework.registry import registry
from app.integrations.framework.vault import decrypt_secrets
from app.models.integrations_platform import (
    ChangeEvent,
    EventDelivery,
    IncidentTicket,
    IntegrationAuditLog,
    IntegrationConnection,
    IntegrationHealthCheck,
    IntegrationResource,
    IntegrationSyncRun,
    McpToolCall,
    WebhookEvent,
)


class ConnectionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connector_key: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=2, max_length=80)
    description: str = Field(default="", max_length=500)
    config: dict = Field(default_factory=dict)
    secrets: dict[str, str] = Field(default_factory=dict)


class ConnectionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    config: dict | None = None
    secrets: dict[str, str] | None = None
    clear_secrets: list[str] | None = None


class NotificationSendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connection_id: uuid.UUID
    topic: str = Field(min_length=2, max_length=32)
    title: str = Field(default="", max_length=200)
    text: str = Field(default="", max_length=4000)
    severity: str = Field(default="info", max_length=20)
    fields: dict[str, str] = Field(default_factory=dict)
    url: str = Field(default="", max_length=500)
    incident_id: uuid.UUID | None = None
    idempotency_key: str | None = Field(default=None, max_length=160)


class TicketCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    incident_id: uuid.UUID
    comment: str | None = Field(default=None, max_length=4000)


class TicketCommentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comment: str = Field(min_length=1, max_length=4000)


class ChangeLinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    incident_id: uuid.UUID


class ToolPolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    approval_required: bool = True


class ToolCallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    arguments: dict = Field(default_factory=dict)


class ToolDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approve: bool


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def connection_read(connection: IntegrationConnection, *, api_prefix: str = "/api/v1") -> dict:
    """Serialize a connection. Secret values are never included: only configured flags."""
    definition = registry.definition(connection.connector_key)
    stored_secrets = decrypt_secrets(connection.encrypted_secrets)
    secret_fields = [field.key for field in definition.fields if field.is_secret] if definition else list(connection.secret_fields or [])
    inbound_url = None
    if definition is not None and definition.inbound and connection.status.value != "disconnected":
        inbound_url = f"{api_prefix}/integrations/webhooks/{connection.id}"
    return {
        "id": str(connection.id),
        "connector_key": connection.connector_key,
        "connector_name": definition.name if definition else connection.connector_key,
        "connector_description": definition.description if definition else "",
        "category": connection.category.value,
        "name": connection.name,
        "description": connection.description,
        "auth_type": connection.auth_type.value,
        "status": connection.status.value,
        "enabled": connection.enabled,
        "capabilities": list(connection.capabilities or []),
        "config": dict(connection.config or {}),
        "secrets": {
            key: {"configured": bool(stored_secrets.get(key)), "required": bool(next((f.required for f in (definition.fields if definition else []) if f.key == key), False))}
            for key in secret_fields
        },
        "inbound_url": inbound_url,
        "last_health_status": connection.last_health_status.value if connection.last_health_status else None,
        "last_health_at": _iso(connection.last_health_at),
        "last_health_message": connection.last_health_message,
        "last_error": connection.last_error,
        "last_synced_at": _iso(connection.last_synced_at),
        "created_at": _iso(connection.created_at),
        "updated_at": _iso(connection.updated_at),
    }


def health_read(check: IntegrationHealthCheck) -> dict:
    return {
        "id": str(check.id),
        "integration_id": str(check.integration_id),
        "status": check.status.value,
        "kind": check.kind,
        "latency_ms": check.latency_ms,
        "http_status": check.http_status,
        "message": check.message,
        "details": check.details or {},
        "checked_at": _iso(check.checked_at),
    }


def health_result_read(result) -> dict:
    return {
        "status": result.status.value,
        "message": result.message,
        "latency_ms": result.latency_ms,
        "http_status": result.http_status,
        "details": result.details or {},
    }


def sync_read(run: IntegrationSyncRun) -> dict:
    return {
        "id": str(run.id),
        "integration_id": str(run.integration_id),
        "operation": run.operation,
        "trigger": run.trigger,
        "status": run.status.value,
        "items_processed": run.items_processed,
        "summary": run.summary or {},
        "error": run.error,
        "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at),
    }


def audit_read(entry: IntegrationAuditLog) -> dict:
    return {
        "id": str(entry.id),
        "integration_id": str(entry.integration_id) if entry.integration_id else None,
        "event_type": entry.event_type,
        "outcome": entry.outcome,
        "severity": entry.severity,
        "message": entry.message,
        "actor_label": entry.actor_label,
        "details": entry.details or {},
        "created_at": _iso(entry.created_at),
    }


def resource_read(resource: IntegrationResource) -> dict:
    return {
        "id": str(resource.id),
        "integration_id": str(resource.integration_id),
        "provider": resource.provider,
        "resource_type": resource.resource_type,
        "external_id": resource.external_id,
        "name": resource.name,
        "region": resource.region,
        "status": resource.status,
        "labels": resource.labels or {},
        "attributes": resource.attributes or {},
        "dependencies": resource.dependencies or [],
        "monthly_cost": resource.monthly_cost,
        "cost_currency": resource.cost_currency,
        "last_seen_at": _iso(resource.last_seen_at),
    }


def event_read(event: WebhookEvent, *, include_payload: bool = False) -> dict:
    normalized = event.normalized or {}
    data = {
        "id": str(event.id),
        "integration_id": str(event.integration_id),
        "source": event.source,
        "delivery_id": event.delivery_id,
        "event_type": event.event_type,
        "category": event.category,
        "status": event.status.value,
        "signature_verified": event.signature_verified,
        "attempts": event.attempts,
        "last_error": event.last_error,
        "summary": normalized.get("summary", ""),
        "linked_incident_id": normalized.get("linked_incident_id"),
        "received_at": _iso(event.received_at),
        "processed_at": _iso(event.processed_at),
    }
    if include_payload:
        data["payload"] = event.payload or {}
        data["normalized"] = normalized
    return data


def delivery_read(delivery: EventDelivery) -> dict:
    return {
        "id": str(delivery.id),
        "integration_id": str(delivery.integration_id) if delivery.integration_id else None,
        "topic": delivery.topic,
        "event_type": delivery.event_type,
        "target": delivery.target,
        "status": delivery.status.value,
        "attempts": delivery.attempts,
        "max_attempts": delivery.max_attempts,
        "response_status": delivery.response_status,
        "last_error": delivery.last_error,
        "next_attempt_at": _iso(delivery.next_attempt_at),
        "delivered_at": _iso(delivery.delivered_at),
        "created_at": _iso(delivery.created_at),
    }


def ticket_read(link: IncidentTicket) -> dict:
    return {
        "id": str(link.id),
        "incident_id": str(link.incident_id),
        "integration_id": str(link.integration_id),
        "external_key": link.external_key,
        "external_id": link.external_id,
        "external_url": link.external_url,
        "external_status": link.external_status,
        "sync_status": link.sync_status.value,
        "last_error": link.last_error,
        "last_synced_at": _iso(link.last_synced_at),
        "created_at": _iso(link.created_at),
    }


def change_read(change: ChangeEvent) -> dict:
    return {
        "id": str(change.id),
        "integration_id": str(change.integration_id) if change.integration_id else None,
        "source": change.source,
        "external_id": change.external_id,
        "kind": change.kind,
        "title": change.title,
        "environment": change.environment,
        "service_name": change.service_name,
        "service_id": str(change.service_id) if change.service_id else None,
        "incident_id": str(change.incident_id) if change.incident_id else None,
        "actor": change.actor,
        "commit_sha": change.commit_sha,
        "url": change.url,
        "status": change.status,
        "occurred_at": _iso(change.occurred_at),
        "created_at": _iso(change.created_at),
    }


def tool_call_read(call: McpToolCall) -> dict:
    return {
        "id": str(call.id),
        "tool_name": call.tool_name,
        "tier": call.tier.value,
        "status": call.status.value,
        "caller_label": call.caller_label,
        "arguments": call.arguments or {},
        "policy_decision": call.policy_decision or {},
        "result": call.result or {},
        "error": call.error,
        "approved_by": str(call.approved_by) if call.approved_by else None,
        "approved_at": _iso(call.approved_at),
        "created_at": _iso(call.created_at),
    }
