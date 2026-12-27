"""Typed contracts shared by every connector: definition, context, results and capabilities."""

from __future__ import annotations

import uuid
from abc import ABC
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, ClassVar

from app.integrations.framework.errors import CapabilityNotSupported
from app.models.enums import (
    HealthCheckStatus,
    IntegrationAuthType,
    IntegrationCategory,
)

# Capability keys used in connector definitions and connection rows.
CAP_HEALTH = "health_check"
CAP_TEST = "connection_test"
CAP_SYNC = "sync_inventory"
CAP_INBOUND = "ingest_events"
CAP_NOTIFY = "notify"
CAP_TICKETING = "ticketing"
CAP_DEPLOYMENTS = "deployment_events"
CAP_READ = "read_resources"

# Config field types understood by the API validator and the marketplace form.
FIELD_TYPES = ("string", "url", "integer", "boolean", "select", "secret", "textarea")


@dataclass(frozen=True)
class ConfigField:
    key: str
    label: str
    type: str = "string"
    required: bool = False
    secret: bool = False
    default: Any = None
    help: str = ""
    options: tuple[str, ...] = ()
    placeholder: str = ""

    @property
    def is_secret(self) -> bool:
        return self.secret or self.type == "secret"

    def public(self) -> dict:
        data = {
            "key": self.key,
            "label": self.label,
            "type": "secret" if self.is_secret else self.type,
            "required": self.required,
            "secret": self.is_secret,
            "help": self.help,
            "options": list(self.options),
            "placeholder": self.placeholder,
        }
        if not self.is_secret and self.default is not None:
            data["default"] = self.default
        return data


@dataclass(frozen=True)
class ConnectorDefinition:
    key: str
    name: str
    category: IntegrationCategory
    description: str
    auth_type: IntegrationAuthType
    fields: tuple[ConfigField, ...] = ()
    capabilities: tuple[str, ...] = ()
    implemented: bool = True
    evaluated_reason: str = ""
    docs_url: str = ""
    rate_limit_per_second: float = 5.0
    rate_limit_burst: int = 5
    max_retries: int = 2
    retry_base_delay: float = 0.25
    sync_label: str = "Sync"
    inbound: bool = False
    webhook_skew_seconds: int = 300
    mcp_operations: tuple[str, ...] = ()
    notes: str = ""

    def public(self) -> dict:
        return {
            "key": self.key,
            "name": self.name,
            "category": self.category.value,
            "description": self.description,
            "auth_type": self.auth_type.value,
            "fields": [item.public() for item in self.fields],
            "capabilities": list(self.capabilities),
            "implemented": self.implemented,
            "evaluated_reason": self.evaluated_reason,
            "docs_url": self.docs_url,
            "sync_label": self.sync_label,
            "inbound": self.inbound,
            "notes": self.notes,
        }


@dataclass
class HealthResult:
    status: HealthCheckStatus
    message: str
    latency_ms: int | None = None
    http_status: int | None = None
    details: dict = field(default_factory=dict)


@dataclass
class SyncResult:
    provider: str
    resources: list[dict] = field(default_factory=list)
    summary: dict = field(default_factory=dict)


@dataclass
class TicketPayload:
    incident_id: uuid.UUID
    number: int
    title: str
    summary: str
    severity: str
    status: str
    service_name: str
    url: str = ""
    labels: dict[str, str] = field(default_factory=dict)


@dataclass
class TicketReceipt:
    external_id: str
    external_key: str
    external_url: str = ""
    external_status: str = ""
    raw: dict = field(default_factory=dict)


@dataclass
class NotificationMessage:
    topic: str
    title: str
    text: str
    severity: str = "info"
    fields: dict[str, str] = field(default_factory=dict)
    url: str = ""
    dedupe_key: str = ""


@dataclass
class DeliveryResult:
    ok: bool
    response_status: int | None = None
    message: str = ""
    retryable: bool = False


class ConnectorContext:
    """Everything a connector may use for one operation. Secrets are decrypted in memory only."""

    def __init__(
        self,
        *,
        connection_id: uuid.UUID,
        organization_id: uuid.UUID,
        name: str,
        connector_key: str,
        definition: ConnectorDefinition,
        config: dict,
        secrets: dict,
        transport=None,
        now: datetime | None = None,
        sleep=None,
        overrides: dict | None = None,
    ) -> None:
        self.connection_id = connection_id
        self.organization_id = organization_id
        self.name = name
        self.connector_key = connector_key
        self.definition = definition
        self.config = config
        self.secrets = secrets
        self.transport = transport
        self.now = now or datetime.now(timezone.utc)
        self._sleep = sleep
        self.overrides = overrides or {}

    def http_client(self, *, base_url: str = "", timeout: float = 10.0, verify: bool | object = True):
        from app.integrations.framework.http import ConnectorHttpClient

        overrides = self.overrides
        kwargs = {}
        if self._sleep is not None:
            kwargs["sleep"] = self._sleep
        retries = overrides.get("max_retries", self.definition.max_retries)
        delay = overrides.get("retry_base_delay", self.definition.retry_base_delay)
        return ConnectorHttpClient(
            bucket_key=f"{self.organization_id}:{self.connection_id}",
            base_url=base_url,
            rate_per_second=self.definition.rate_limit_per_second,
            burst=self.definition.rate_limit_burst,
            max_retries=int(retries),
            base_delay=float(delay),
            timeout=timeout,
            transport=self.transport,
            verify=verify,
            **kwargs,
        )

    def setting(self, key: str, default: Any = None) -> Any:
        return self.config.get(key, default)

    def secret(self, key: str, default: str = "") -> str:
        value = self.secrets.get(key, default)
        return str(value) if value is not None else default


class Connector(ABC):
    """Base class for connectors. Read-only and write capabilities are explicit methods."""

    definition: ClassVar[ConnectorDefinition]

    async def test_connection(self, ctx: ConnectorContext) -> HealthResult:
        raise CapabilityNotSupported("This connector does not support connection tests")

    async def health_check(self, ctx: ConnectorContext) -> HealthResult:
        return await self.test_connection(ctx)

    async def sync(self, ctx: ConnectorContext) -> SyncResult:
        raise CapabilityNotSupported("This connector does not support inventory sync")

    async def read(self, ctx: ConnectorContext, operation: str, params: dict) -> dict:
        raise CapabilityNotSupported("This connector does not expose read operations")

    async def notify(self, ctx: ConnectorContext, message: NotificationMessage) -> DeliveryResult:
        raise CapabilityNotSupported("This connector does not send notifications")

    async def create_ticket(self, ctx: ConnectorContext, ticket: TicketPayload) -> TicketReceipt:
        raise CapabilityNotSupported("This connector does not create tickets")

    async def sync_ticket(
        self, ctx: ConnectorContext, external_id: str, ticket: TicketPayload
    ) -> TicketReceipt:
        raise CapabilityNotSupported("This connector does not sync tickets")

    async def add_comment(self, ctx: ConnectorContext, external_id: str, body: str) -> None:
        raise CapabilityNotSupported("This connector does not add ticket comments")
