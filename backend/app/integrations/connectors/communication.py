"""Communication connectors: Slack, Microsoft Teams, SMTP email and generic signed webhooks."""

from __future__ import annotations

import asyncio
import json
import smtplib
import uuid
from email.message import EmailMessage

from app.integrations.connectors.common import health, json_dict
from app.integrations.events.signatures import compute_signature, signed_payload
from app.integrations.framework.contracts import (
    CAP_HEALTH,
    CAP_INBOUND,
    CAP_NOTIFY,
    CAP_TEST,
    ConfigField,
    Connector,
    ConnectorContext,
    ConnectorDefinition,
    DeliveryResult,
    HealthResult,
    NotificationMessage,
)
from app.integrations.framework.errors import ConnectorError
from app.integrations.framework.registry import registry
from app.models.enums import HealthCheckStatus, IntegrationAuthType, IntegrationCategory

SEVERITY_COLORS = {
    "critical": "#DC2626",
    "high": "#EA580C",
    "medium": "#D97706",
    "low": "#0284C7",
    "info": "#0284C7",
}


def _color(severity: str) -> str:
    return SEVERITY_COLORS.get(severity.lower(), SEVERITY_COLORS["info"])


def _lines(message: NotificationMessage) -> list[str]:
    lines = [message.text] if message.text else []
    for key, value in message.fields.items():
        lines.append(f"*{key}:* {value}")
    if message.url:
        lines.append(f"<{message.url}|Open in Sentinel>")
    return lines


class SlackConnector(Connector):
    definition = ConnectorDefinition(
        key="slack",
        name="Slack",
        category=IntegrationCategory.communication,
        description="Post incident, approval and recovery notifications to a Slack channel.",
        auth_type=IntegrationAuthType.bearer_token,
        fields=(
            ConfigField("webhook_url", "Incoming webhook URL", "secret", help="https://hooks.slack.com/services/... (either this or a bot token is required)."),
            ConfigField("bot_token", "Bot token", "secret", help="xoxb-... token with chat:write scope (either this or a webhook URL is required)."),
            ConfigField("channel", "Channel", "string", placeholder="C0123456789", help="Channel id for bot token delivery; the webhook's own channel is used otherwise."),
        ),
        capabilities=(CAP_TEST, CAP_HEALTH, CAP_NOTIFY),
        docs_url="https://api.slack.com/messaging/webhooks",
    )

    def _configured(self, ctx: ConnectorContext) -> bool:
        return bool(ctx.secret("webhook_url") or ctx.secret("bot_token"))

    async def test_connection(self, ctx: ConnectorContext) -> HealthResult:
        if not self._configured(ctx):
            return health(False, "Configure an incoming webhook URL or a bot token")
        if ctx.secret("bot_token"):
            http = ctx.http_client(base_url="https://slack.com", timeout=6.0)
            response = await http.request("POST", "/api/auth.test", headers={"Authorization": f"Bearer {ctx.secret('bot_token')}"})
            body = json_dict(response.body)
            ok = bool(body.get("ok"))
            return health(ok, f"Slack bot token valid for workspace {body.get('team', 'unknown')}" if ok else f"Slack rejected the token: {body.get('error', 'unknown error')}", latency_ms=response.elapsed_ms, http_status=response.status_code, details={"team": body.get("team", ""), "user": body.get("user", "")})
        return health(True, "Incoming webhook configured; Slack webhooks are validated on first delivery", degraded=True)

    async def health_check(self, ctx: ConnectorContext) -> HealthResult:
        return await self.test_connection(ctx)

    async def notify(self, ctx: ConnectorContext, message: NotificationMessage) -> DeliveryResult:
        blocks = [
            {"type": "header", "text": {"type": "plain_text", "text": message.title[:150]}},
            {"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(_lines(message))[:2900] or message.title}},
            (
                {"type": "context", "elements": [{"type": "mrkdwn", "text": f"SENTINEL · {message.topic} · severity {message.severity}"}]}
            ),
        ]
        payload = {"text": f"[{message.severity.upper()}] {message.title}", "blocks": blocks, "attachments": [{"color": _color(message.severity)}]}
        http = ctx.http_client(timeout=8.0)
        if ctx.secret("bot_token"):
            if not ctx.setting("channel"):
                raise ConnectorError("A Slack channel id is required when using a bot token")
            payload["channel"] = ctx.setting("channel")
            response = await http.request("POST", "https://slack.com/api/chat.postMessage", headers={"Authorization": f"Bearer {ctx.secret('bot_token')}"}, json=payload)
            body = json_dict(response.body)
            if not body.get("ok"):
                return DeliveryResult(ok=False, response_status=response.status_code, message=f"Slack API error: {body.get('error', 'unknown')}")
            return DeliveryResult(ok=True, response_status=response.status_code, message="Delivered via bot token")
        response = await http.request("POST", ctx.secret("webhook_url"), json=payload)
        return DeliveryResult(ok=response.ok, response_status=response.status_code, message="Delivered via incoming webhook" if response.ok else f"Slack returned HTTP {response.status_code}")


class TeamsConnector(Connector):
    definition = ConnectorDefinition(
        key="teams",
        name="Microsoft Teams",
        category=IntegrationCategory.communication,
        description="Post notifications to a Microsoft Teams channel through an incoming webhook.",
        auth_type=IntegrationAuthType.webhook_secret,
        fields=(ConfigField("webhook_url", "Incoming webhook URL", "secret", required=True),),
        capabilities=(CAP_TEST, CAP_HEALTH, CAP_NOTIFY),
        docs_url="https://learn.microsoft.com/microsoftteams/platform/webhooks-and-connectors/how-to/add-incoming-webhook",
    )

    async def test_connection(self, ctx: ConnectorContext) -> HealthResult:
        return health(True, "Incoming webhook configured; Teams webhooks are validated on first delivery", degraded=True)

    async def health_check(self, ctx: ConnectorContext) -> HealthResult:
        return await self.test_connection(ctx)

    async def notify(self, ctx: ConnectorContext, message: NotificationMessage) -> DeliveryResult:
        card = {
            "@type": "MessageCard",
            "@context": "https://schema.org/extensions",
            "summary": message.title[:150],
            "themeColor": _color(message.severity).lstrip("#"),
            "title": message.title[:150],
            "text": message.text[:2500],
            "sections": [{"facts": [{"name": key, "value": value} for key, value in list(message.fields.items())[:12]]}],
        }
        if message.url:
            card["potentialAction"] = [{"@type": "OpenUri", "name": "Open in Sentinel", "targets": [{"os": "default", "uri": message.url}]}]
        http = ctx.http_client(timeout=8.0)
        response = await http.request("POST", ctx.secret("webhook_url"), json=card)
        return DeliveryResult(ok=response.ok, response_status=response.status_code, message="Delivered to Teams" if response.ok else f"Teams returned HTTP {response.status_code}")


class EmailConnector(Connector):
    definition = ConnectorDefinition(
        key="smtp",
        name="Email (SMTP)",
        category=IntegrationCategory.communication,
        description="Send incident and approval notifications through an SMTP relay.",
        auth_type=IntegrationAuthType.smtp,
        fields=(
            ConfigField("host", "SMTP host", "string", required=True, placeholder="smtp.example.com"),
            ConfigField("port", "Port", "integer", default=587),
            ConfigField("use_tls", "STARTTLS", "boolean", default=True),
            ConfigField("use_ssl", "Implicit TLS (SMTPS)", "boolean", default=False),
            ConfigField("username", "Username", "string"),
            ConfigField("password", "Password", "secret"),
            ConfigField("from_address", "From address", "string", required=True, placeholder="sentinel@example.com"),
            ConfigField("to_addresses", "To addresses", "string", required=True, help="Comma-separated recipient addresses."),
        ),
        capabilities=(CAP_TEST, CAP_HEALTH, CAP_NOTIFY),
        rate_limit_per_second=2.0,
        rate_limit_burst=2,
    )

    def _connect(self, ctx: ConnectorContext):
        host = ctx.setting("host")
        port = int(ctx.setting("port") or 587)
        if ctx.setting("use_ssl"):
            return smtplib.SMTP_SSL(host, port, timeout=8)
        client = smtplib.SMTP(host, port, timeout=8)
        if ctx.setting("use_tls"):
            client.starttls()
        return client

    def _recipients(self, ctx: ConnectorContext) -> list[str]:
        return [item.strip() for item in str(ctx.setting("to_addresses") or "").split(",") if item.strip()]

    async def test_connection(self, ctx: ConnectorContext) -> HealthResult:
        if not self._recipients(ctx):
            return health(False, "At least one recipient address is required")
        try:
            await asyncio.to_thread(self._probe, ctx)
        except ConnectorError as exc:
            return health(False, exc.message)
        except (smtplib.SMTPException, OSError) as exc:
            return health(False, f"SMTP connection failed: {type(exc).__name__}")
        return health(True, "SMTP connection and authentication succeeded")

    def _probe(self, ctx: ConnectorContext) -> None:
        client = self._connect(ctx)
        try:
            if ctx.secret("username"):
                client.login(ctx.secret("username"), ctx.secret("password"))
        finally:
            try:
                client.quit()
            except (smtplib.SMTPException, OSError):
                client.close()

    async def health_check(self, ctx: ConnectorContext) -> HealthResult:
        return await self.test_connection(ctx)

    def _send(self, ctx: ConnectorContext, message: NotificationMessage) -> None:
        email = EmailMessage()
        email["Subject"] = f"[SENTINEL {message.severity.upper()}] {message.title}"[:250]
        email["From"] = ctx.setting("from_address")
        email["To"] = ", ".join(self._recipients(ctx))
        body = [message.text]
        body.extend(f"{key}: {value}" for key, value in message.fields.items())
        if message.url:
            body.append(f"Open in Sentinel: {message.url}")
        email.set_content("\n".join(item for item in body if item))
        client = self._connect(ctx)
        try:
            if ctx.secret("username"):
                client.login(ctx.secret("username"), ctx.secret("password"))
            client.send_message(email)
        finally:
            try:
                client.quit()
            except (smtplib.SMTPException, OSError):
                client.close()

    async def notify(self, ctx: ConnectorContext, message: NotificationMessage) -> DeliveryResult:
        try:
            await asyncio.to_thread(self._send, ctx, message)
        except (smtplib.SMTPException, OSError) as exc:
            return DeliveryResult(ok=False, message=f"SMTP delivery failed: {type(exc).__name__}", retryable=True)
        return DeliveryResult(ok=True, message="Email sent")


class WebhookConnector(Connector):
    definition = ConnectorDefinition(
        key="webhook",
        name="Generic webhook",
        category=IntegrationCategory.communication,
        description="Signed outbound webhook notifications and a signed inbound event endpoint.",
        auth_type=IntegrationAuthType.webhook_secret,
        fields=(
            ConfigField("url", "Outbound URL", "url", required=True, placeholder="https://events.example.com/sentinel", help="Receives signed JSON notifications."),
            ConfigField("signing_secret", "Signing secret", "secret", required=True, help="Signs outbound requests and verifies inbound ones (X-Sentinel-Signature)."),
            ConfigField("headers", "Extra headers (JSON)", "textarea", help='Optional JSON object, for example {"X-Tenant": "acme"}.'),
        ),
        capabilities=(CAP_TEST, CAP_HEALTH, CAP_NOTIFY, CAP_INBOUND),
        inbound=True,
    )

    def _signed_request(self, ctx: ConnectorContext, payload: dict, event_type: str, delivery_id: str):
        body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        timestamp = str(int(ctx.now.timestamp()))
        headers = {
            "Content-Type": "application/json",
            "X-Sentinel-Timestamp": timestamp,
            "X-Sentinel-Signature": compute_signature(ctx.secret("signing_secret"), timestamp, body),
            "X-Sentinel-Event": event_type,
            "X-Sentinel-Delivery": delivery_id,
        }
        headers.update(_extra_headers(ctx))
        return headers, body

    async def test_connection(self, ctx: ConnectorContext) -> HealthResult:
        http = ctx.http_client(timeout=8.0)
        delivery_id = str(uuid.uuid4())
        headers, body = self._signed_request(ctx, {"type": "sentinel.test", "message": "SENTINEL connection test"}, "sentinel.test", delivery_id)
        response = await http.request("POST", ctx.setting("url"), headers=headers, content=body)
        return health(response.ok, "Webhook endpoint accepted a signed test event" if response.ok else f"Webhook endpoint returned HTTP {response.status_code}", latency_ms=response.elapsed_ms, http_status=response.status_code)

    async def health_check(self, ctx: ConnectorContext) -> HealthResult:
        return await self.test_connection(ctx)

    async def notify(self, ctx: ConnectorContext, message: NotificationMessage) -> DeliveryResult:
        http = ctx.http_client(timeout=8.0)
        delivery_id = message.dedupe_key or str(uuid.uuid4())
        payload = {
            "type": f"sentinel.{message.topic}",
            "id": delivery_id,
            "topic": message.topic,
            "title": message.title,
            "text": message.text,
            "severity": message.severity,
            "fields": message.fields,
            "url": message.url,
        }
        headers, body = self._signed_request(ctx, payload, payload["type"], delivery_id)
        response = await http.request("POST", ctx.setting("url"), headers=headers, content=body)
        return DeliveryResult(ok=response.ok, response_status=response.status_code, message="Webhook delivered" if response.ok else f"Webhook endpoint returned HTTP {response.status_code}", retryable=not response.ok and response.status_code >= 500)


def _extra_headers(ctx: ConnectorContext) -> dict[str, str]:
    raw = ctx.setting("headers")
    if not raw:
        return {}
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    out = {}
    for key, value in list(parsed.items())[:20]:
        key = str(key)
        if key.lower() in {"host", "content-length", "x-sentinel-signature", "x-sentinel-timestamp"}:
            continue
        out[key] = str(value)[:500]
    return out


registry.register(SlackConnector())
registry.register(TeamsConnector())
registry.register(EmailConnector())
registry.register(WebhookConnector())
