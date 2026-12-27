"""MCP-style tool interoperability with tiered policy enforcement and human approval.

Every tool is declared with a tier (observation, diagnostic, action) and the RBAC permission
it needs. Read-only tiers execute directly. Action tools are disabled by default, need an
explicit per-organization policy, and require a second user's approval unless the policy
explicitly turns approval off.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, ForbiddenError, NotFoundError
from app.integrations.events.changes import correlate_changes_for_incident
from app.integrations.events.redact import redact, sanitize_text
from app.integrations.framework.contracts import CAP_READ
from app.integrations.framework.errors import ConnectorError
from app.integrations.framework.registry import registry
from app.integrations.platform.audit import record_audit
from app.integrations.platform.notifications import NotificationService
from app.integrations.platform.service import IntegrationService
from app.integrations.platform.ticketing import TicketService
from app.models.enums import IncidentStatus, McpCallStatus, McpToolTier
from app.models.incident import Incident
from app.models.integrations_platform import IntegrationConnection, McpToolCall, McpToolPolicy
from app.models.service import Service
from app.security.permissions import Permission, has_permission

OPEN_INCIDENT_STATUSES = (
    IncidentStatus.open,
    IncidentStatus.investigating,
    IncidentStatus.identified,
    IncidentStatus.monitoring,
)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    title: str
    description: str
    tier: McpToolTier
    permission: Permission
    required_args: tuple[str, ...] = ()
    optional_args: tuple[str, ...] = ()


TOOLS: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in (
        ToolSpec(
            "sentinel.list_services",
            "List services",
            "List registered operational services with status and environment.",
            McpToolTier.observation,
            Permission.SERVICES_READ,
            optional_args=("limit",),
        ),
        ToolSpec(
            "sentinel.list_open_incidents",
            "List open incidents",
            "List incidents that are still open, investigating, identified or monitoring.",
            McpToolTier.observation,
            Permission.INCIDENTS_READ,
            optional_args=("limit",),
        ),
        ToolSpec(
            "sentinel.get_incident",
            "Get incident",
            "Fetch one incident by id or number, including status, severity and root cause.",
            McpToolTier.observation,
            Permission.INCIDENTS_READ,
            required_args=("incident_id",),
            optional_args=("number",),
        ),
        ToolSpec(
            "sentinel.integration_health",
            "Integration health",
            "List integration connections and their last health status. Never returns credentials.",
            McpToolTier.observation,
            Permission.INTEGRATIONS_READ,
        ),
        ToolSpec(
            "sentinel.incident_changes",
            "Correlated changes",
            "List deployment and change events correlated with an incident.",
            McpToolTier.diagnostic,
            Permission.INCIDENTS_READ,
            required_args=("incident_id",),
        ),
        ToolSpec(
            "sentinel.integration_resources",
            "Integration resources",
            "Query the read-only resource inventory collected from cloud and infrastructure connectors.",
            McpToolTier.diagnostic,
            Permission.INTEGRATIONS_READ,
            optional_args=("integration_id", "resource_type", "provider", "status", "limit"),
        ),
        ToolSpec(
            "sentinel.integration_query",
            "Integration read query",
            "Run an allow-listed read-only operation on an enabled integration (for example PromQL or a JQL search).",
            McpToolTier.diagnostic,
            Permission.INTEGRATIONS_READ,
            required_args=("connection_id", "operation"),
            optional_args=("params",),
        ),
        ToolSpec(
            "sentinel.create_ticket",
            "Create or sync ticket",
            "Create (or sync the existing) external ticket for an incident through an ITSM integration.",
            McpToolTier.action,
            Permission.INTEGRATIONS_OPERATE,
            required_args=("incident_id", "connection_id"),
            optional_args=("comment",),
        ),
        ToolSpec(
            "sentinel.send_notification",
            "Send notification",
            "Send a sanitized notification to a configured communication integration.",
            McpToolTier.action,
            Permission.INTEGRATIONS_OPERATE,
            required_args=("connection_id", "topic", "title"),
            optional_args=("text", "severity", "fields", "incident_id"),
        ),
    )
}

MAX_ARGUMENT_STRING = 4000


def _now(value: datetime | None = None) -> datetime:
    return value or datetime.now(timezone.utc)


def _validate_arguments(spec: ToolSpec, arguments: dict) -> dict:
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise BadRequestError("Tool arguments must be an object")
    allowed = set(spec.required_args) | set(spec.optional_args)
    unknown = sorted(set(arguments) - allowed)
    if unknown:
        raise BadRequestError(f"Unknown argument(s) for {spec.name}: {', '.join(unknown)}")
    clean: dict = {}
    for key in spec.required_args:
        value = arguments.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            raise BadRequestError(f"Argument '{key}' is required")
        clean[key] = value
    for key in spec.optional_args:
        if key in arguments and arguments[key] is not None:
            clean[key] = arguments[key]
    for key, value in clean.items():
        if isinstance(value, str) and len(value) > MAX_ARGUMENT_STRING:
            raise BadRequestError(f"Argument '{key}' is too long")
        if key in ("limit",):
            try:
                clean[key] = max(1, min(int(value), 200))
            except (TypeError, ValueError):
                raise BadRequestError("Argument 'limit' must be an integer") from None
    return clean


class McpService:
    def __init__(self, db: Session, service: IntegrationService | None = None, *, now: datetime | None = None) -> None:
        self.db = db
        self.service = service or IntegrationService(db, now=now)
        self.now = now

    # ------------------------------------------------------------------ policy
    def _policy_row(self, organization_id: uuid.UUID, tool_name: str) -> McpToolPolicy | None:
        return self.db.scalar(
            select(McpToolPolicy).where(
                McpToolPolicy.organization_id == organization_id,
                McpToolPolicy.tool_name == tool_name,
            )
        )

    def _defaults(self, spec: ToolSpec) -> tuple[bool, bool]:
        if spec.tier == McpToolTier.action:
            return False, True
        return True, False

    def policy(self, organization_id: uuid.UUID, spec: ToolSpec) -> dict:
        row = self._policy_row(organization_id, spec.name)
        default_enabled, default_approval = self._defaults(spec)
        return {
            "enabled": row.enabled if row is not None else default_enabled,
            "approval_required": row.approval_required if row is not None else default_approval,
            "customized": row is not None,
            "updated_at": row.updated_at if row is not None else None,
        }

    def list_tools(self, organization_id: uuid.UUID, user) -> list[dict]:
        tools = []
        for spec in TOOLS.values():
            state = self.policy(organization_id, spec)
            tools.append(
                {
                    "name": spec.name,
                    "title": spec.title,
                    "description": spec.description,
                    "tier": spec.tier.value,
                    "required_permission": spec.permission.value,
                    "required_args": list(spec.required_args),
                    "optional_args": list(spec.optional_args),
                    "enabled": state["enabled"],
                    "approval_required": state["approval_required"],
                    "customized": state["customized"],
                    "caller_allowed": has_permission(user, spec.permission),
                }
            )
        return tools

    def update_policy(self, organization_id: uuid.UUID, *, tool_name: str, enabled: bool, approval_required: bool, actor, actor_label: str = "") -> dict:
        spec = TOOLS.get(tool_name)
        if spec is None:
            raise NotFoundError("Unknown tool")
        if spec.tier != McpToolTier.action:
            if not enabled or approval_required:
                raise BadRequestError("Read-only tools are always enabled and never require approval")
        row = self._policy_row(organization_id, tool_name)
        before = self.policy(organization_id, spec)
        if row is None:
            row = McpToolPolicy(organization_id=organization_id, tool_name=tool_name, enabled=enabled, approval_required=approval_required, updated_by=getattr(actor, "id", None))
            self.db.add(row)
        else:
            row.enabled = enabled
            row.approval_required = approval_required
            row.updated_by = getattr(actor, "id", None)
        record_audit(
            self.db,
            organization_id=organization_id,
            event_type="mcp.policy_changed",
            message=f"Tool {tool_name}: enabled={enabled}, approval_required={approval_required}",
            actor=actor,
            actor_label=actor_label,
            details={"tool": tool_name, "before": {"enabled": before["enabled"], "approval_required": before["approval_required"]}, "after": {"enabled": enabled, "approval_required": approval_required}},
        )
        self.db.commit()
        return self.policy(organization_id, spec)

    # ------------------------------------------------------------------ calls
    def get_call(self, organization_id: uuid.UUID, call_id: uuid.UUID) -> McpToolCall:
        call = self.db.get(McpToolCall, call_id)
        if call is None or call.organization_id != organization_id:
            raise NotFoundError("Tool call not found")
        return call

    def list_calls(self, organization_id: uuid.UUID, *, limit: int = 50, status: str | None = None) -> list[McpToolCall]:
        stmt = select(McpToolCall).where(McpToolCall.organization_id == organization_id)
        if status:
            stmt = stmt.where(McpToolCall.status == status)
        return list(self.db.scalars(stmt.order_by(McpToolCall.created_at.desc()).limit(min(limit, 200))))

    def _new_call(self, organization_id: uuid.UUID, spec: ToolSpec, *, actor, actor_label: str, arguments: dict) -> McpToolCall:
        call = McpToolCall(
            organization_id=organization_id,
            tool_name=spec.name,
            tier=spec.tier,
            status=McpCallStatus.completed,
            caller_user_id=getattr(actor, "id", None),
            caller_label=(getattr(actor, "email", "") or actor_label or "")[:160],
            arguments=redact(arguments),
            created_at=_now(self.now),
        )
        self.db.add(call)
        self.db.flush()
        return call

    def _deny(self, call: McpToolCall, organization_id: uuid.UUID, spec: ToolSpec, reason: str, message: str, actor, actor_label: str) -> None:
        call.status = McpCallStatus.denied
        call.error = message[:500]
        call.policy_decision = {"decision": "deny", "reason": reason, "permission": spec.permission.value, "tier": spec.tier.value}
        record_audit(
            self.db,
            organization_id=organization_id,
            event_type="mcp.tool_denied",
            outcome="denied",
            severity="warning",
            message=f"Tool {spec.name} denied for {call.caller_label or actor_label or 'caller'}: {message}",
            actor=actor,
            actor_label=actor_label,
            details={"tool": spec.name, "reason": reason, "call_id": str(call.id)},
        )
        self.db.commit()

    async def call(self, organization_id: uuid.UUID, *, actor, actor_label: str, tool_name: str, arguments: dict | None) -> McpToolCall:
        spec = TOOLS.get(tool_name)
        if spec is None:
            raise NotFoundError("Unknown tool")
        clean = _validate_arguments(spec, arguments or {})
        call = self._new_call(organization_id, spec, actor=actor, actor_label=actor_label, arguments=clean)
        if not has_permission(actor, spec.permission):
            self._deny(call, organization_id, spec, "missing_permission", f"Tool {spec.name} requires permission {spec.permission.value}", actor, actor_label)
            raise ForbiddenError(f"Permission {spec.permission.value} is required to call {spec.name}", {"tool": spec.name, "reason": "missing_permission"})
        state = self.policy(organization_id, spec)
        if not state["enabled"]:
            self._deny(call, organization_id, spec, "tool_disabled", "Tool is disabled by organization policy", actor, actor_label)
            raise ForbiddenError("This tool is disabled by organization policy", {"tool": spec.name, "reason": "tool_disabled"})
        if spec.tier == McpToolTier.action and state["approval_required"]:
            call.status = McpCallStatus.pending_approval
            call.policy_decision = {"decision": "pending_approval", "reason": "approval_required", "tier": spec.tier.value}
            record_audit(
                self.db,
                organization_id=organization_id,
                event_type="mcp.tool_pending_approval",
                message=f"Tool {spec.name} awaits approval",
                actor=actor,
                actor_label=actor_label,
                details={"tool": spec.name, "call_id": str(call.id), "caller": call.caller_label},
            )
            self.db.commit()
            self.db.refresh(call)
            return call
        call.policy_decision = {"decision": "allow", "reason": "permitted", "tier": spec.tier.value, "approval_required": bool(state["approval_required"])}
        await self._execute(call, spec, organization_id, actor=actor, actor_label=actor_label)
        self.db.commit()
        self.db.refresh(call)
        return call

    async def decide(self, organization_id: uuid.UUID, *, call_id: uuid.UUID, approver, approve: bool, actor_label: str = "") -> McpToolCall:
        call = self.get_call(organization_id, call_id)
        if call.status != McpCallStatus.pending_approval:
            raise BadRequestError("Only calls pending approval can be decided")
        if call.caller_user_id is not None and getattr(approver, "id", None) == call.caller_user_id:
            raise ForbiddenError("The caller cannot approve their own tool call", {"reason": "separation_of_duties"})
        spec = TOOLS.get(call.tool_name)
        if spec is None:
            raise NotFoundError("Unknown tool")
        call.approved_by = getattr(approver, "id", None)
        call.approved_at = _now(self.now)
        if not approve:
            call.status = McpCallStatus.denied
            call.error = "Rejected by approver"
            call.policy_decision = {**(call.policy_decision or {}), "decision": "rejected", "approver": actor_label or getattr(approver, "email", "")}
            record_audit(
                self.db,
                organization_id=organization_id,
                event_type="mcp.tool_approval_decided",
                outcome="denied",
                message=f"Tool call {call.tool_name} rejected",
                actor=approver,
                actor_label=actor_label,
                details={"tool": call.tool_name, "call_id": str(call.id), "approved": False},
            )
            self.db.commit()
            self.db.refresh(call)
            return call
        state = self.policy(organization_id, spec)
        if not state["enabled"]:
            call.status = McpCallStatus.denied
            call.error = "Tool was disabled by organization policy"
            call.policy_decision = {**(call.policy_decision or {}), "decision": "deny", "reason": "tool_disabled"}
            self.db.commit()
            return call
        call.policy_decision = {**(call.policy_decision or {}), "decision": "approved", "approver": actor_label or getattr(approver, "email", "")}
        record_audit(
            self.db,
            organization_id=organization_id,
            event_type="mcp.tool_approval_decided",
            message=f"Tool call {call.tool_name} approved",
            actor=approver,
            actor_label=actor_label,
            details={"tool": call.tool_name, "call_id": str(call.id), "approved": True},
        )
        await self._execute(call, spec, organization_id, actor=approver, actor_label=actor_label)
        self.db.commit()
        self.db.refresh(call)
        return call

    # ------------------------------------------------------------------ execution
    async def _execute(self, call: McpToolCall, spec: ToolSpec, organization_id: uuid.UUID, *, actor, actor_label: str) -> None:
        handler = self._handlers().get(spec.name)
        if handler is None:
            call.status = McpCallStatus.failed
            call.error = "Tool handler is not implemented"
            return
        try:
            result = await handler(organization_id, dict(call.arguments or {}), actor=actor, actor_label=actor_label)
        except (ConnectorError, BadRequestError, NotFoundError, ForbiddenError) as exc:
            call.status = McpCallStatus.failed
            call.error = sanitize_text(getattr(exc, "message", None) or str(exc), 500)
        except Exception as exc:  # noqa: BLE001 - a tool failure is recorded on the call row
            call.status = McpCallStatus.failed
            call.error = sanitize_text(f"{type(exc).__name__}: {exc}", 500)
        else:
            call.status = McpCallStatus.completed
            call.result = redact(result if isinstance(result, dict) else {"value": result})
            call.error = ""
        record_audit(
            self.db,
            organization_id=organization_id,
            event_type="mcp.tool_called",
            outcome="success" if call.status == McpCallStatus.completed else "failed",
            severity="info" if call.status == McpCallStatus.completed else "warning",
            message=f"Tool {spec.name} {call.status.value}",
            actor=actor,
            actor_label=actor_label,
            details={"tool": spec.name, "call_id": str(call.id), "status": call.status.value, "tier": spec.tier.value},
        )

    def _handlers(self) -> dict[str, Callable[..., Awaitable[dict]]]:
        return {
            "sentinel.list_services": self._list_services,
            "sentinel.list_open_incidents": self._list_open_incidents,
            "sentinel.get_incident": self._get_incident,
            "sentinel.integration_health": self._integration_health,
            "sentinel.incident_changes": self._incident_changes,
            "sentinel.integration_resources": self._integration_resources,
            "sentinel.integration_query": self._integration_query,
            "sentinel.create_ticket": self._create_ticket,
            "sentinel.send_notification": self._send_notification,
        }

    def _incident(self, organization_id: uuid.UUID, args: dict) -> Incident:
        incident_id = args.get("incident_id")
        if incident_id:
            try:
                parsed = uuid.UUID(str(incident_id))
            except ValueError:
                raise BadRequestError("incident_id must be a UUID") from None
            incident = self.db.get(Incident, parsed)
            if incident is None or incident.organization_id != organization_id:
                raise NotFoundError("Incident not found")
            return incident
        if args.get("number") is not None:
            incident = self.db.scalar(
                select(Incident).where(Incident.organization_id == organization_id, Incident.number == int(args["number"]))
            )
            if incident is None:
                raise NotFoundError("Incident not found")
            return incident
        raise BadRequestError("incident_id or number is required")

    async def _list_services(self, organization_id: uuid.UUID, args: dict, **_) -> dict:
        limit = int(args.get("limit") or 20)
        rows = list(
            self.db.scalars(
                select(Service).where(Service.organization_id == organization_id).order_by(Service.name).limit(limit)
            )
        )
        return {"services": [{"id": str(s.id), "name": s.name, "environment": s.environment.value, "tier": s.tier.value, "status": s.status.value, "owner": s.owner} for s in rows]}

    async def _list_open_incidents(self, organization_id: uuid.UUID, args: dict, **_) -> dict:
        limit = int(args.get("limit") or 20)
        rows = list(
            self.db.scalars(
                select(Incident)
                .where(Incident.organization_id == organization_id, Incident.status.in_(OPEN_INCIDENT_STATUSES))
                .order_by(Incident.created_at.desc())
                .limit(limit)
            )
        )
        return {
            "incidents": [
                {"id": str(i.id), "reference": i.reference, "number": i.number, "title": i.title, "severity": i.severity.value, "status": i.status.value, "service": i.service.name if i.service else None}
                for i in rows
            ]
        }

    async def _get_incident(self, organization_id: uuid.UUID, args: dict, **_) -> dict:
        incident = self._incident(organization_id, args)
        return {
            "id": str(incident.id),
            "reference": incident.reference,
            "number": incident.number,
            "title": incident.title,
            "summary": sanitize_text(incident.summary or "", 1000),
            "severity": incident.severity.value,
            "status": incident.status.value,
            "service": incident.service.name if incident.service else None,
            "root_cause": sanitize_text(incident.root_cause or "", 1000) or None,
            "resolution_summary": sanitize_text(incident.resolution_summary or "", 1000) or None,
            "created_at": incident.created_at.isoformat() if incident.created_at else None,
            "resolved_at": incident.resolved_at.isoformat() if incident.resolved_at else None,
        }

    async def _integration_health(self, organization_id: uuid.UUID, args: dict, **_) -> dict:
        connections = self.service.list_connections(organization_id)
        return {
            "connections": [
                {
                    "id": str(c.id),
                    "name": c.name,
                    "connector_key": c.connector_key,
                    "category": c.category.value,
                    "status": c.status.value,
                    "last_health_status": c.last_health_status.value if c.last_health_status else None,
                    "last_health_message": c.last_health_message,
                    "last_synced_at": c.last_synced_at.isoformat() if c.last_synced_at else None,
                }
                for c in connections
            ]
        }

    async def _incident_changes(self, organization_id: uuid.UUID, args: dict, **_) -> dict:
        incident = self._incident(organization_id, args)
        rows = correlate_changes_for_incident(self.db, incident)
        self.db.flush()
        return {
            "incident_id": str(incident.id),
            "changes": [
                {
                    "id": str(row.id),
                    "source": row.source,
                    "kind": row.kind,
                    "title": row.title,
                    "environment": row.environment,
                    "service_name": row.service_name,
                    "commit_sha": row.commit_sha,
                    "status": row.status,
                    "occurred_at": row.occurred_at.isoformat() if row.occurred_at else None,
                    "url": row.url,
                }
                for row in rows
            ],
        }

    async def _integration_resources(self, organization_id: uuid.UUID, args: dict, **_) -> dict:
        integration_id = args.get("integration_id")
        parsed = uuid.UUID(str(integration_id)) if integration_id else None
        rows = self.service.list_resources(
            organization_id,
            integration_id=parsed,
            resource_type=args.get("resource_type"),
            provider=args.get("provider"),
            status=args.get("status"),
            limit=int(args.get("limit") or 50),
        )
        return {
            "resources": [
                {
                    "id": str(r.id),
                    "integration_id": str(r.integration_id),
                    "provider": r.provider,
                    "resource_type": r.resource_type,
                    "external_id": r.external_id,
                    "name": r.name,
                    "region": r.region,
                    "status": r.status,
                    "labels": r.labels,
                    "last_seen_at": r.last_seen_at.isoformat() if r.last_seen_at else None,
                }
                for r in rows
            ]
        }

    async def _integration_query(self, organization_id: uuid.UUID, args: dict, **_) -> dict:
        try:
            connection_id = uuid.UUID(str(args["connection_id"]))
        except ValueError:
            raise BadRequestError("connection_id must be a UUID") from None
        connection = self.service.get_connection(organization_id, connection_id)
        connector = self.service.require_connector(connection)
        if CAP_READ not in connector.definition.capabilities:
            raise BadRequestError("This connector does not support read queries")
        operation = str(args["operation"])
        if operation not in connector.definition.mcp_operations:
            raise ForbiddenError(
                f"Operation '{operation}' is not allow-listed for {connection.connector_key}",
                {"operation": operation, "allowed": list(connector.definition.mcp_operations)},
            )
        if not connection.enabled:
            raise BadRequestError("Enable the connection before querying it")
        params = args.get("params") or {}
        if not isinstance(params, dict):
            raise BadRequestError("params must be an object")
        params = {str(k): v for k, v in list(params.items())[:10]}
        data = await connector.read(self.service.context(connection), operation, params)
        return {"connection": connection.name, "connector": connection.connector_key, "operation": operation, "data": data}

    async def _create_ticket(self, organization_id: uuid.UUID, args: dict, *, actor, actor_label: str = "", **_) -> dict:
        incident = self._incident(organization_id, {**args, "incident_id": args.get("incident_id")})
        try:
            connection_id = uuid.UUID(str(args["connection_id"]))
        except ValueError:
            raise BadRequestError("connection_id must be a UUID") from None
        connection = self.service.get_connection(organization_id, connection_id)
        tickets = TicketService(self.db, self.service, now=self.now)
        link = await tickets.create_or_sync(connection, incident.id, actor=actor, actor_label=actor_label, comment=args.get("comment"))
        return {
            "ticket_id": str(link.id),
            "incident_id": str(incident.id),
            "external_key": link.external_key,
            "external_url": link.external_url,
            "external_status": link.external_status,
            "sync_status": link.sync_status.value,
        }

    async def _send_notification(self, organization_id: uuid.UUID, args: dict, *, actor, actor_label: str = "", **_) -> dict:
        try:
            connection_id = uuid.UUID(str(args["connection_id"]))
        except ValueError:
            raise BadRequestError("connection_id must be a UUID") from None
        connection = self.service.get_connection(organization_id, connection_id)
        incident = None
        if args.get("incident_id"):
            incident = self._incident(organization_id, {"incident_id": args["incident_id"]})
        notifications = NotificationService(self.db, self.service, now=self.now)
        message = notifications.build_message(
            topic=str(args["topic"]),
            title=str(args["title"]),
            text=str(args.get("text") or ""),
            severity=str(args.get("severity") or "info"),
            fields=args.get("fields") if isinstance(args.get("fields"), dict) else None,
            incident=incident,
        )
        delivery = await notifications.send(connection, message, actor=actor, actor_label=actor_label)
        return {"delivery_id": str(delivery.id), "status": delivery.status.value, "attempts": delivery.attempts, "response_status": delivery.response_status}
