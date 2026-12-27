"""Integration platform service: connection lifecycle, validation, health, sync and inventory."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import httpx
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.integrations.connectors import catalog  # noqa: F401 - registers connectors
from app.integrations.framework.contracts import (
    CAP_HEALTH,
    CAP_INBOUND,
    CAP_SYNC,
    CAP_TEST,
    ConnectorContext,
    ConnectorDefinition,
    HealthResult,
    SyncResult,
)
from app.integrations.framework.errors import (
    CapabilityNotSupported,
    ConnectorError,
    IntegrationConfigError,
    WebhookSignatureError,
)
from app.integrations.framework.registry import registry
from app.integrations.framework.vault import decrypt_secrets, encrypt_secrets
from app.integrations.platform.audit import record_audit
from app.models.enums import (
    DeliveryStatus,
    HealthCheckStatus,
    IntegrationStatus,
    SyncRunStatus,
    WebhookEventStatus,
)
from app.models.integrations_platform import (
    EventDelivery,
    IntegrationAuditLog,
    IntegrationConnection,
    IntegrationHealthCheck,
    IntegrationResource,
    IntegrationSyncRun,
    WebhookEvent,
)

# Tests can patch this module attribute to route all connector traffic through a mock transport.
DEFAULT_TRANSPORT: httpx.AsyncBaseTransport | None = None
DEFAULT_OVERRIDES: dict = {}


def _now(value: datetime | None = None) -> datetime:
    return value or datetime.now(timezone.utc)


def validate_connection_values(
    definition: ConnectorDefinition,
    config: dict,
    secrets: dict,
    *,
    existing_config: dict | None = None,
    existing_secrets: dict | None = None,
) -> tuple[dict, dict]:
    """Validate user supplied values against the connector's typed schema.

    Returns (clean_config, clean_secrets). Existing secrets are preserved unless a new value is
    supplied. Unknown keys are rejected so typos never silently configure nothing.
    """
    fields = {field.key: field for field in definition.fields}
    unknown = sorted(set(config) - set(fields))
    if unknown:
        raise IntegrationConfigError(f"Unknown configuration field(s): {', '.join(unknown)}", field=unknown[0])
    unknown_secrets = sorted(set(secrets) - {key for key, item in fields.items() if item.is_secret})
    if unknown_secrets:
        raise IntegrationConfigError(f"Unknown secret field(s): {', '.join(unknown_secrets)}", field=unknown_secrets[0])
    clean_config = dict(existing_config or {})
    clean_config.pop("_previous", None)
    clean_secrets = dict(existing_secrets or {})
    for key, field in fields.items():
        if field.is_secret:
            raw_secret = secrets.get(key)
            if raw_secret is not None and str(raw_secret) != "":
                clean_secrets[key] = str(raw_secret)[:8192]
            elif field.required and not clean_secrets.get(key):
                raise IntegrationConfigError(f"{field.label} is required", field=key)
            continue
        raw = config.get(key)
        if raw is None or raw == "":
            if field.required:
                if field.default not in (None, ""):
                    clean_config[key] = field.default
                    continue
                raise IntegrationConfigError(f"{field.label} is required", field=key)
            if field.default is not None:
                clean_config[key] = field.default
            else:
                clean_config.pop(key, None)
            continue
        value = raw
        if field.type == "url":
            text = str(value).strip()
            if not (text.startswith("http://") or text.startswith("https://")) or len(text) > 500:
                raise IntegrationConfigError(f"{field.label} must be an http:// or https:// URL", field=key)
            value = text
        elif field.type == "integer":
            try:
                value = int(value)
            except (TypeError, ValueError):
                raise IntegrationConfigError(f"{field.label} must be an integer", field=key) from None
            if value < 0 or value > 10_000_000:
                raise IntegrationConfigError(f"{field.label} is out of range", field=key)
        elif field.type == "boolean":
            if isinstance(value, str):
                value = value.strip().lower() in ("1", "true", "yes", "on")
            value = bool(value)
        elif field.type == "select":
            value = str(value)
            if field.options and value not in field.options:
                raise IntegrationConfigError(f"{field.label} must be one of: {', '.join(field.options)}", field=key)
        else:
            value = str(value).strip()
            if len(value) > 4000:
                raise IntegrationConfigError(f"{field.label} is too long", field=key)
        clean_config[key] = value
    return clean_config, clean_secrets


class IntegrationService:
    def __init__(
        self,
        db: Session,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        now: datetime | None = None,
        overrides: dict | None = None,
    ) -> None:
        self.db = db
        self.transport = transport if transport is not None else DEFAULT_TRANSPORT
        self.now = now
        self.overrides = overrides if overrides is not None else DEFAULT_OVERRIDES

    # ------------------------------------------------------------------ catalog & lookup
    def catalog(self) -> list[dict]:
        return [definition.public() for definition in registry.definitions()]

    def get_connection(self, organization_id: uuid.UUID, connection_id: uuid.UUID) -> IntegrationConnection:
        connection = self.db.get(IntegrationConnection, connection_id)
        if connection is None or connection.organization_id != organization_id:
            raise NotFoundError("Integration connection not found")
        return connection

    def require_connector(self, connection: IntegrationConnection):
        connector = registry.get(connection.connector_key)
        if connector is None:
            definition = registry.definition(connection.connector_key)
            if definition is not None and not definition.implemented:
                raise BadRequestError(f"{definition.name} is evaluated but not implemented yet")
            raise BadRequestError("Connector is not available")
        return connector

    def context(self, connection: IntegrationConnection) -> ConnectorContext:
        connector = self.require_connector(connection)
        return ConnectorContext(
            connection_id=connection.id,
            organization_id=connection.organization_id,
            name=connection.name,
            connector_key=connection.connector_key,
            definition=connector.definition,
            config=dict(connection.config or {}),
            secrets=decrypt_secrets(connection.encrypted_secrets),
            transport=self.transport,
            now=self.now,
            overrides=self.overrides,
        )

    # ------------------------------------------------------------------ connection lifecycle
    def create_connection(
        self,
        *,
        organization_id: uuid.UUID,
        actor,
        connector_key: str,
        name: str,
        description: str = "",
        config: dict | None = None,
        secrets: dict | None = None,
    ) -> IntegrationConnection:
        definition = registry.definition(connector_key)
        if definition is None:
            raise NotFoundError("Unknown connector")
        if not definition.implemented or registry.get(connector_key) is None:
            raise BadRequestError(f"{definition.name} is evaluated but not implemented yet", {"evaluated_reason": definition.evaluated_reason})
        name = (name or "").strip()
        if len(name) < 2 or len(name) > 80:
            raise BadRequestError("Connection name must be 2 to 80 characters")
        clean_config, clean_secrets = validate_connection_values(definition, config or {}, secrets or {})
        connection = IntegrationConnection(
            organization_id=organization_id,
            connector_key=connector_key,
            name=name,
            description=(description or "")[:500],
            category=definition.category,
            auth_type=definition.auth_type,
            status=IntegrationStatus.connected,
            enabled=True,
            config=clean_config,
            encrypted_secrets=encrypt_secrets(clean_secrets),
            secret_fields=sorted(clean_secrets.keys()),
            capabilities=list(definition.capabilities),
            created_by=getattr(actor, "id", None),
            updated_by=getattr(actor, "id", None),
        )
        self.db.add(connection)
        try:
            self.db.flush()
        except IntegrityError:
            self.db.rollback()
            raise ConflictError("A connection with this name already exists") from None
        record_audit(
            self.db,
            organization_id=organization_id,
            event_type="connection.created",
            message=f"Connected {definition.name} as '{name}'",
            integration_id=connection.id,
            actor=actor,
            details={"connector_key": connector_key, "category": definition.category.value, "auth_type": definition.auth_type.value, "secret_fields": sorted(clean_secrets.keys())},
        )
        self.db.commit()
        self.db.refresh(connection)
        return connection

    def update_connection(
        self,
        connection: IntegrationConnection,
        *,
        actor,
        name: str | None = None,
        description: str | None = None,
        config: dict | None = None,
        secrets: dict | None = None,
        clear_secrets: list[str] | None = None,
    ) -> IntegrationConnection:
        definition = registry.definition(connection.connector_key)
        if definition is None:
            raise NotFoundError("Connector is no longer available")
        existing_secrets = decrypt_secrets(connection.encrypted_secrets)
        rotated: list[str] = []
        if config is not None or secrets is not None:
            clean_config, clean_secrets = validate_connection_values(
                definition,
                config if config is not None else dict(connection.config or {}),
                secrets or {},
                existing_config=None if config is not None else dict(connection.config or {}),
                existing_secrets=existing_secrets,
            )
            for key in clear_secrets or []:
                clean_secrets.pop(key, None)
            rotated = [key for key, value in (secrets or {}).items() if value and existing_secrets.get(key) != value]
            connection.config = clean_config
            connection.encrypted_secrets = encrypt_secrets(clean_secrets)
            connection.secret_fields = sorted(clean_secrets.keys())
        if name is not None:
            name = name.strip()
            if len(name) < 2 or len(name) > 80:
                raise BadRequestError("Connection name must be 2 to 80 characters")
            connection.name = name
        if description is not None:
            connection.description = description[:500]
        connection.updated_by = getattr(actor, "id", None)
        try:
            self.db.flush()
        except IntegrityError:
            self.db.rollback()
            raise ConflictError("A connection with this name already exists") from None
        event_type = "connection.secrets_rotated" if rotated else "connection.updated"
        record_audit(
            self.db,
            organization_id=connection.organization_id,
            event_type=event_type,
            message=f"Updated connection '{connection.name}'" + (f" (rotated: {', '.join(sorted(rotated))})" if rotated else ""),
            integration_id=connection.id,
            actor=actor,
            details={"rotated_fields": sorted(rotated), "config_changed": config is not None},
        )
        self.db.commit()
        self.db.refresh(connection)
        return connection

    def set_enabled(self, connection: IntegrationConnection, *, actor, enabled: bool) -> IntegrationConnection:
        if connection.status == IntegrationStatus.disconnected:
            raise BadRequestError("A disconnected integration must be reconfigured before it can be enabled")
        connection.enabled = enabled
        connection.status = IntegrationStatus.connected if enabled else IntegrationStatus.disabled
        connection.updated_by = getattr(actor, "id", None)
        record_audit(
            self.db,
            organization_id=connection.organization_id,
            event_type="connection.enabled" if enabled else "connection.disabled",
            message=f"{'Enabled' if enabled else 'Disabled'} connection '{connection.name}'",
            integration_id=connection.id,
            actor=actor,
        )
        self.db.commit()
        self.db.refresh(connection)
        return connection

    def disconnect_connection(self, connection: IntegrationConnection, *, actor) -> IntegrationConnection:
        connection.encrypted_secrets = ""
        connection.secret_fields = []
        connection.enabled = False
        connection.status = IntegrationStatus.disconnected
        connection.updated_by = getattr(actor, "id", None)
        record_audit(
            self.db,
            organization_id=connection.organization_id,
            event_type="connection.disconnected",
            message=f"Disconnected '{connection.name}' and removed stored secrets",
            integration_id=connection.id,
            actor=actor,
            details={"revoked_capabilities": ["inbound_webhook"]},
        )
        self.db.commit()
        self.db.refresh(connection)
        return connection

    def delete_connection(self, connection: IntegrationConnection, *, actor) -> None:
        name = connection.name
        integration_id = connection.id
        organization_id = connection.organization_id
        connection_id = connection.id
        record_audit(
            self.db,
            organization_id=organization_id,
            event_type="connection.deleted",
            message=f"Deleted connection '{name}'",
            integration_id=None,
            actor=actor,
            details={"connection_id": str(connection_id), "connector_key": connection.connector_key},
        )
        self.db.execute(delete(IntegrationConnection).where(IntegrationConnection.id == integration_id))
        self.db.commit()

    # ------------------------------------------------------------------ tests, health, sync
    async def test_connection(self, connection: IntegrationConnection, *, actor=None, actor_label: str = "") -> HealthResult:
        connector = self.require_connector(connection)
        if CAP_TEST not in connector.definition.capabilities:
            raise BadRequestError("This connector does not support connection tests")
        result = await self._run_health(connector, connection, kind="test", method=connector.test_connection, actor=actor, actor_label=actor_label)
        return result

    async def health_check(self, connection: IntegrationConnection, *, actor=None, actor_label: str = "") -> HealthResult:
        connector = self.require_connector(connection)
        if not (CAP_HEALTH in connector.definition.capabilities or CAP_TEST in connector.definition.capabilities):
            raise BadRequestError("This connector does not support health checks")
        if CAP_HEALTH not in connector.definition.capabilities and connection.connector_key in ("github", "gitlab"):
            raise BadRequestError("This connector does not support health checks")
        return await self._run_health(connector, connection, kind="health", method=connector.health_check, actor=actor, actor_label=actor_label)

    async def _run_health(self, connector, connection: IntegrationConnection, *, kind: str, method, actor=None, actor_label: str = "") -> HealthResult:
        ctx = self.context(connection)
        try:
            result = await method(ctx)
        except CapabilityNotSupported as exc:
            raise BadRequestError(exc.message) from exc
        except ConnectorError as exc:
            merged = {**exc.details, "code": exc.code, "retryable": exc.retryable}
            if actor_label:
                merged["actor"] = actor_label
            result = HealthResult(status=HealthCheckStatus.unhealthy, message=exc.message, http_status=exc.status_code, details=merged)
        check = IntegrationHealthCheck(
            organization_id=connection.organization_id,
            integration_id=connection.id,
            status=result.status,
            kind=kind,
            latency_ms=result.latency_ms,
            http_status=result.http_status,
            message=result.message[:500],
            details=result.details,
        )
        self.db.add(check)
        connection.last_health_status = result.status
        connection.last_health_at = _now(self.now)
        connection.last_health_message = result.message[:500]
        if result.status == HealthCheckStatus.healthy:
            if connection.enabled:
                connection.status = IntegrationStatus.connected
            connection.last_error = ""
        else:
            connection.last_error = result.message[:500]
            if connection.enabled:
                connection.status = IntegrationStatus.degraded if result.status == HealthCheckStatus.degraded else IntegrationStatus.error
        record_audit(
            self.db,
            organization_id=connection.organization_id,
            event_type=f"connection.{'tested' if kind == 'test' else 'health_checked'}",
            outcome="success" if result.status != HealthCheckStatus.unhealthy else "failed",
            severity="info" if result.status == HealthCheckStatus.healthy else "warning",
            message=f"{connection.name}: {result.message}",
            integration_id=connection.id,
            actor=actor,
            actor_label=actor_label,
            details={"status": result.status.value, "latency_ms": result.latency_ms, "http_status": result.http_status, "kind": kind},
        )
        self.db.commit()
        self.db.refresh(connection)
        return result

    async def sync(self, connection: IntegrationConnection, *, actor=None, actor_label: str = "", trigger: str = "manual") -> IntegrationSyncRun:
        connector = self.require_connector(connection)
        if CAP_SYNC not in connector.definition.capabilities:
            raise BadRequestError("This connector does not support inventory sync")
        if not connection.enabled:
            raise BadRequestError("Enable the connection before syncing")
        run = IntegrationSyncRun(
            organization_id=connection.organization_id,
            integration_id=connection.id,
            operation=str(connector.definition.sync_label or "sync"),
            trigger=trigger,
            status=SyncRunStatus.running,
            triggered_by=getattr(actor, "id", None),
        )
        self.db.add(run)
        self.db.flush()
        ctx = self.context(connection)
        try:
            result: SyncResult = await connector.sync(ctx)
        except CapabilityNotSupported as exc:
            self.db.rollback()
            raise BadRequestError(exc.message) from exc
        except ConnectorError as exc:
            self._fail_sync(run, connection, exc.message, actor, actor_label, {"code": exc.code, "retryable": exc.retryable})
            self.db.commit()
            raise BadRequestError(f"Sync failed: {exc.message}", {"sync_run_id": str(run.id), "code": exc.code}) from exc
        items = self._store_resources(connection, result)
        run.status = SyncRunStatus.succeeded
        run.items_processed = items
        run.summary = {**result.summary, "provider": result.provider}
        run.finished_at = _now(self.now)
        connection.last_synced_at = run.finished_at
        connection.last_error = ""
        if connection.enabled and connection.status == IntegrationStatus.error:
            connection.status = IntegrationStatus.connected
        record_audit(
            self.db,
            organization_id=connection.organization_id,
            event_type="cloud.inventory_synced" if connection.category.value == "cloud" else "connection.synced",
            message=f"Synced {connection.name}: {items} item(s)",
            integration_id=connection.id,
            actor=actor,
            actor_label=actor_label,
            details={"sync_run_id": str(run.id), "items": items, "summary": result.summary},
        )
        self.db.commit()
        self.db.refresh(run)
        return run

    def _fail_sync(self, run: IntegrationSyncRun, connection: IntegrationConnection, message: str, actor, actor_label: str, details: dict) -> None:
        run.status = SyncRunStatus.failed
        run.error = message[:500]
        run.finished_at = _now(self.now)
        connection.last_error = message[:500]
        if connection.enabled:
            connection.status = IntegrationStatus.error
        record_audit(
            self.db,
            organization_id=connection.organization_id,
            event_type="connection.sync_failed",
            outcome="failed",
            severity="error",
            message=f"Sync failed for {connection.name}: {message}",
            integration_id=connection.id,
            actor=actor,
            actor_label=actor_label,
            details={"sync_run_id": str(run.id), **details},
        )

    def _store_resources(self, connection: IntegrationConnection, result: SyncResult) -> int:
        existing = {
            item.external_id: item
            for item in self.db.scalars(select(IntegrationResource).where(IntegrationResource.integration_id == connection.id))
        }
        seen: set[str] = set()
        now = _now(self.now)
        for resource in result.resources:
            external_id = str(resource.get("external_id") or "")[:300]
            if not external_id:
                continue
            seen.add(external_id)
            row = existing.get(external_id)
            if row is None:
                row = IntegrationResource(
                    organization_id=connection.organization_id,
                    integration_id=connection.id,
                    provider=str(resource.get("provider") or connection.connector_key)[:48],
                    resource_type=str(resource.get("resource_type") or "resource")[:64],
                    external_id=external_id,
                )
                self.db.add(row)
            row.name = str(resource.get("name") or "")[:300]
            row.region = str(resource.get("region") or "")[:80]
            row.status = str(resource.get("status") or "unknown")[:32]
            row.labels = resource.get("labels") or {}
            row.attributes = resource.get("attributes") or {}
            row.dependencies = resource.get("dependencies") or []
            row.monthly_cost = resource.get("monthly_cost")
            row.cost_currency = str(resource.get("cost_currency") or "")[:8]
            row.discovered_at = now
            row.last_seen_at = now
        for external_id, row in existing.items():
            if external_id not in seen:
                self.db.delete(row)
        self.db.flush()
        return len(seen)

    # ------------------------------------------------------------------ reads
    def list_connections(self, organization_id: uuid.UUID, *, category: str | None = None, status: str | None = None, query: str | None = None) -> list[IntegrationConnection]:
        stmt = select(IntegrationConnection).where(IntegrationConnection.organization_id == organization_id)
        if category:
            stmt = stmt.where(IntegrationConnection.category == category)
        if status:
            stmt = stmt.where(IntegrationConnection.status == status)
        if query:
            like = f"%{query.strip().lower()}%"
            stmt = stmt.where(func.lower(IntegrationConnection.name).like(like))
        return list(self.db.scalars(stmt.order_by(IntegrationConnection.category, func.lower(IntegrationConnection.name))))

    def list_resources(self, organization_id: uuid.UUID, *, integration_id: uuid.UUID | None = None, resource_type: str | None = None, provider: str | None = None, environment: str | None = None, status: str | None = None, limit: int = 200) -> list[IntegrationResource]:
        stmt = select(IntegrationResource).where(IntegrationResource.organization_id == organization_id)
        if integration_id:
            stmt = stmt.where(IntegrationResource.integration_id == integration_id)
        if resource_type:
            stmt = stmt.where(IntegrationResource.resource_type == resource_type)
        if provider:
            stmt = stmt.where(IntegrationResource.provider == provider)
        if status:
            stmt = stmt.where(IntegrationResource.status == status)
        rows = list(self.db.scalars(stmt.order_by(IntegrationResource.resource_type, IntegrationResource.name).limit(min(limit, 500))))
        if environment:
            wanted = environment.lower()
            rows = [row for row in rows if str((row.labels or {}).get("environment") or row.region or "").lower() == wanted]
        return rows

    def list_health(self, connection: IntegrationConnection, limit: int = 20) -> list[IntegrationHealthCheck]:
        return list(
            self.db.scalars(
                select(IntegrationHealthCheck)
                .where(IntegrationHealthCheck.integration_id == connection.id)
                .order_by(IntegrationHealthCheck.checked_at.desc())
                .limit(limit)
            )
        )

    def list_syncs(self, connection: IntegrationConnection, limit: int = 20) -> list[IntegrationSyncRun]:
        return list(
            self.db.scalars(
                select(IntegrationSyncRun)
                .where(IntegrationSyncRun.integration_id == connection.id)
                .order_by(IntegrationSyncRun.started_at.desc())
                .limit(limit)
            )
        )

    def list_audit(self, organization_id: uuid.UUID, *, integration_id: uuid.UUID | None = None, outcome: str | None = None, event_type: str | None = None, limit: int = 50) -> list[IntegrationAuditLog]:
        stmt = select(IntegrationAuditLog).where(IntegrationAuditLog.organization_id == organization_id)
        if integration_id:
            stmt = stmt.where(IntegrationAuditLog.integration_id == integration_id)
        if outcome:
            stmt = stmt.where(IntegrationAuditLog.outcome == outcome)
        if event_type:
            stmt = stmt.where(IntegrationAuditLog.event_type == event_type)
        return list(self.db.scalars(stmt.order_by(IntegrationAuditLog.created_at.desc()).limit(min(limit, 200))))

    def overview(self, organization_id: uuid.UUID) -> dict:
        connections = self.list_connections(organization_id)
        by_status: dict[str, int] = {}
        by_category: dict[str, dict[str, int]] = {}
        degraded = 0
        for connection in connections:
            by_status[connection.status.value] = by_status.get(connection.status.value, 0) + 1
            bucket = by_category.setdefault(connection.category.value, {"total": 0, "connected": 0, "problems": 0})
            bucket["total"] += 1
            if connection.status == IntegrationStatus.connected:
                bucket["connected"] += 1
            if connection.status in (IntegrationStatus.degraded, IntegrationStatus.error):
                degraded += 1
                bucket["problems"] += 1
        deliveries = dict(
            self.db.execute(
                select(EventDelivery.status, func.count())
                .where(EventDelivery.organization_id == organization_id)
                .group_by(EventDelivery.status)
            ).all()
        )
        events = dict(
            self.db.execute(
                select(WebhookEvent.status, func.count())
                .where(WebhookEvent.organization_id == organization_id)
                .group_by(WebhookEvent.status)
            ).all()
        )
        return {
            "connections_total": len(connections),
            "connections_healthy": by_status.get("connected", 0),
            "connections_degraded_or_error": degraded,
            "by_status": {status.value: by_status.get(status.value, 0) for status in IntegrationStatus},
            "by_category": by_category,
            "webhook_events": {status.value: events.get(status, 0) for status in WebhookEventStatus},
            "deliveries": {status.value: deliveries.get(status, 0) for status in DeliveryStatus},
            "dead_letter_events": events.get(WebhookEventStatus.dead_letter, 0),
            "dead_letter_deliveries": deliveries.get(DeliveryStatus.dead_letter, 0),
            "last_synced_at": max((c.last_synced_at for c in connections if c.last_synced_at), default=None),
            "recent_errors": [
                {
                    "id": entry.id,
                    "integration_id": entry.integration_id,
                    "event_type": entry.event_type,
                    "severity": entry.severity,
                    "message": entry.message,
                    "created_at": entry.created_at,
                }
                for entry in self.list_audit(organization_id, outcome="failed", limit=8)
            ],
        }

    # ------------------------------------------------------------------ webhook inbound lookup
    def resolve_inbound(self, connection_id: uuid.UUID) -> IntegrationConnection:
        connection = self.db.get(IntegrationConnection, connection_id)
        if connection is None:
            raise NotFoundError("Webhook endpoint not found")
        if connection.status == IntegrationStatus.disconnected or not connection.enabled:
            raise BadRequestError("This integration is not accepting events")
        connector = registry.get(connection.connector_key)
        if connector is None or not connector.definition.inbound or CAP_INBOUND not in connector.definition.capabilities:
            raise NotFoundError("Webhook endpoint not found")
        if not decrypt_secrets(connection.encrypted_secrets):
            raise BadRequestError("Webhook credentials are not configured")
        return connection


def signature_error_response(exc: WebhookSignatureError) -> BadRequestError:
    return BadRequestError(f"Webhook rejected: {exc.message}", {"reason": exc.reason})
