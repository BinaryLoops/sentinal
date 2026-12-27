import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.tenancy import TenantScopedMixin
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import (
    DeliveryStatus,
    HealthCheckStatus,
    IntegrationAuthType,
    IntegrationCategory,
    IntegrationStatus,
    McpCallStatus,
    McpToolTier,
    SyncRunStatus,
    TicketSyncStatus,
    WebhookEventStatus,
    str_enum,
)


class IntegrationConnection(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """One configured connection to an external system. Secret values live encrypted only."""

    __tablename__ = "integration_connections"
    __table_args__ = (UniqueConstraint("organization_id", "name", name="uq_integration_connections_org_name"),)

    connector_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    category: Mapped[IntegrationCategory] = mapped_column(str_enum(IntegrationCategory), nullable=False)
    auth_type: Mapped[IntegrationAuthType] = mapped_column(str_enum(IntegrationAuthType), nullable=False)
    status: Mapped[IntegrationStatus] = mapped_column(
        str_enum(IntegrationStatus), default=IntegrationStatus.connected, nullable=False, index=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    config: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    encrypted_secrets: Mapped[str] = mapped_column(Text, default="", nullable=False)
    secret_fields: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    capabilities: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    last_health_status: Mapped[HealthCheckStatus | None] = mapped_column(
        str_enum(HealthCheckStatus), nullable=True
    )
    last_health_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_health_message: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    last_error: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class IntegrationHealthCheck(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):
    __tablename__ = "integration_health_checks"

    integration_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("integration_connections.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[HealthCheckStatus] = mapped_column(str_enum(HealthCheckStatus), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), default="health", nullable=False)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    message: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    details: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )


class IntegrationSyncRun(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):
    __tablename__ = "integration_sync_runs"

    integration_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("integration_connections.id", ondelete="CASCADE"), nullable=False, index=True
    )
    operation: Mapped[str] = mapped_column(String(64), nullable=False)
    trigger: Mapped[str] = mapped_column(String(16), default="manual", nullable=False)
    status: Mapped[SyncRunStatus] = mapped_column(str_enum(SyncRunStatus), nullable=False)
    items_processed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    summary: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    triggered_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class IntegrationAuditLog(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):
    """Append-only record of integration lifecycle, delivery and tool events."""

    __tablename__ = "integration_audit_logs"

    integration_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("integration_connections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    outcome: Mapped[str] = mapped_column(String(16), default="success", nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(16), default="info", nullable=False)
    message: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_label: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    details: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )


class IntegrationResource(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):
    """Common read-only resource abstraction for cloud and infrastructure connectors."""

    __tablename__ = "integration_resources"
    __table_args__ = (
        UniqueConstraint("integration_id", "external_id", name="uq_integration_resources_conn_ext"),
    )

    integration_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("integration_connections.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(String(48), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    external_id: Mapped[str] = mapped_column(String(300), nullable=False)
    name: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    region: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="unknown", nullable=False)
    labels: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    attributes: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    dependencies: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    monthly_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost_currency: Mapped[str] = mapped_column(String(8), default="", nullable=False)
    discovered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WebhookEvent(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):
    """Inbound normalized event. Unique per (integration, delivery id) for idempotency."""

    __tablename__ = "webhook_events"
    __table_args__ = (
        UniqueConstraint("integration_id", "delivery_id", name="uq_webhook_events_conn_delivery"),
    )

    integration_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("integration_connections.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    delivery_id: Mapped[str] = mapped_column(String(160), nullable=False)
    event_type: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(32), default="other", nullable=False, index=True)
    status: Mapped[WebhookEventStatus] = mapped_column(
        str_enum(WebhookEventStatus), default=WebhookEventStatus.received, nullable=False, index=True
    )
    signature_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    signature_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    normalized: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class EventDelivery(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):
    """Outbound notification/delivery tracking with retries and dead-letter handling."""

    __tablename__ = "event_deliveries"
    __table_args__ = (UniqueConstraint("organization_id", "idempotency_key", name="uq_event_deliveries_org_key"),)

    integration_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("integration_connections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    topic: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[DeliveryStatus] = mapped_column(
        str_enum(DeliveryStatus), default=DeliveryStatus.pending, nullable=False, index=True
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    response_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_error: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )


class IncidentTicket(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """Links an incident to an external ticket. One ticket per incident and integration."""

    __tablename__ = "incident_tickets"
    __table_args__ = (
        UniqueConstraint("incident_id", "integration_id", name="uq_incident_tickets_incident_connection"),
    )

    incident_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    integration_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("integration_connections.id", ondelete="CASCADE"), nullable=False, index=True
    )
    external_key: Mapped[str] = mapped_column(String(120), nullable=False)
    external_id: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    external_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    external_status: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    sync_status: Mapped[TicketSyncStatus] = mapped_column(
        str_enum(TicketSyncStatus), default=TicketSyncStatus.created, nullable=False
    )
    last_error: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class ChangeEvent(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):
    """Deployment/change event from a developer or CI/CD system, correlated with incidents."""

    __tablename__ = "change_events"
    __table_args__ = (UniqueConstraint("organization_id", "source", "external_id", name="uq_change_events_org_source_ext"),)

    integration_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("integration_connections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source: Mapped[str] = mapped_column(String(48), nullable=False)
    external_id: Mapped[str] = mapped_column(String(160), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), default="deployment", nullable=False)
    title: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    environment: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    service_name: Mapped[str] = mapped_column(String(160), default="", nullable=False, index=True)
    service_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("services.id", ondelete="SET NULL"), nullable=True, index=True
    )
    incident_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("incidents.id", ondelete="SET NULL"), nullable=True, index=True
    )
    actor: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    commit_sha: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    details: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class McpToolCall(UUIDPrimaryKeyMixin, TenantScopedMixin, Base):
    __tablename__ = "mcp_tool_calls"

    tool_name: Mapped[str] = mapped_column(String(96), nullable=False, index=True)
    tier: Mapped[McpToolTier] = mapped_column(str_enum(McpToolTier), nullable=False)
    status: Mapped[McpCallStatus] = mapped_column(str_enum(McpCallStatus), nullable=False, index=True)
    caller_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    caller_label: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    arguments: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    policy_decision: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    result: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    error: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )


class McpToolPolicy(UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, Base):
    """Per-organization enablement for MCP tools. Action tools are disabled by default."""

    __tablename__ = "mcp_tool_policies"
    __table_args__ = (UniqueConstraint("organization_id", "tool_name", name="uq_mcp_tool_policies_org_tool"),)

    tool_name: Mapped[str] = mapped_column(String(96), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    approval_required: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
