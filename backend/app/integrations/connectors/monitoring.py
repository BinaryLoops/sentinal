"""Monitoring connectors: Prometheus, Grafana, Loki and the OpenTelemetry receiver."""

from __future__ import annotations

from app.integrations.framework.contracts import (
    CAP_HEALTH,
    CAP_INBOUND,
    CAP_READ,
    CAP_SYNC,
    CAP_TEST,
    ConfigField,
    Connector,
    ConnectorContext,
    ConnectorDefinition,
    HealthResult,
    SyncResult,
)
from app.integrations.framework.errors import ConnectorBadResponse
from app.integrations.framework.registry import registry
from app.integrations.connectors.common import health, json_dict, json_list
from app.models.enums import IntegrationAuthType, IntegrationCategory


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"} if token else {}


class PrometheusConnector(Connector):
    definition = ConnectorDefinition(
        key="prometheus",
        name="Prometheus",
        category=IntegrationCategory.monitoring,
        description="Prometheus HTTP API: health, scrape targets and PromQL reads.",
        auth_type=IntegrationAuthType.bearer_token,
        fields=(
            ConfigField("url", "Server URL", "url", required=True, default="http://prometheus:9090", placeholder="https://prometheus.example.com"),
            ConfigField("bearer_token", "Bearer token", "secret", help="Optional; for proxies that require authentication."),
        ),
        capabilities=(CAP_TEST, CAP_HEALTH, CAP_SYNC, CAP_READ),
        rate_limit_per_second=5.0,
        rate_limit_burst=10,
        sync_label="Sync targets",
        mcp_operations=("targets",),
        docs_url="https://prometheus.io/docs/prometheus/latest/querying/api/",
    )

    async def test_connection(self, ctx: ConnectorContext) -> HealthResult:
        http = ctx.http_client(base_url=ctx.setting("url"), timeout=6.0)
        response = await http.request("GET", "/-/healthy", headers=_bearer(ctx.secret("bearer_token")))
        ok = response.ok
        return health(ok, "Prometheus is healthy" if ok else f"Prometheus returned HTTP {response.status_code}", latency_ms=response.elapsed_ms, http_status=response.status_code)

    async def health_check(self, ctx: ConnectorContext) -> HealthResult:
        http = ctx.http_client(base_url=ctx.setting("url"), timeout=6.0)
        response = await http.request("GET", "/api/v1/query", params={"query": "up"}, headers=_bearer(ctx.secret("bearer_token")))
        body = json_dict(response.body)
        if body.get("status") != "success":
            return health(False, "Prometheus query API did not return success", latency_ms=response.elapsed_ms, http_status=response.status_code)
        results = json_list(json_dict(body.get("data")).get("result"))
        up_targets = sum(1 for item in results if (json_dict(item).get("value") or [None, "0"])[1] == "1")
        details = {"targets": len(results), "up_targets": up_targets}
        if results and up_targets == 0:
            return health(True, "Prometheus is reachable but all targets are down", degraded=True, latency_ms=response.elapsed_ms, http_status=response.status_code, details=details)
        return health(True, f"Prometheus reachable ({up_targets}/{len(results)} targets up)", latency_ms=response.elapsed_ms, http_status=response.status_code, details=details)

    async def sync(self, ctx: ConnectorContext) -> SyncResult:
        http = ctx.http_client(base_url=ctx.setting("url"), timeout=8.0)
        response = await http.request("GET", "/api/v1/targets", headers=_bearer(ctx.secret("bearer_token")))
        body = json_dict(response.body)
        targets = json_list(json_dict(body.get("data")).get("activeTargets"))
        resources = []
        for target in targets:
            target = json_dict(target)
            labels = {str(k): str(v) for k, v in json_dict(target.get("labels")).items()}
            job = labels.get("job", "unknown")
            instance = labels.get("instance", target.get("scrapeUrl", ""))
            resources.append(
                {
                    "provider": "prometheus",
                    "resource_type": "target",
                    "external_id": f"{job}:{instance}",
                    "name": f"{job} {instance}".strip(),
                    "region": "",
                    "status": str(target.get("health", "unknown")),
                    "labels": labels,
                    "attributes": {
                        "scrape_url": target.get("scrapeUrl", ""),
                        "last_error": target.get("lastError", ""),
                        "last_scrape": target.get("lastScrape", ""),
                        "health": target.get("health", ""),
                    },
                    "dependencies": [],
                }
            )
        return SyncResult(provider="prometheus", resources=resources, summary={"targets": len(resources)})

    async def read(self, ctx: ConnectorContext, operation: str, params: dict) -> dict:
        http = ctx.http_client(base_url=ctx.setting("url"), timeout=10.0)
        if operation == "targets":
            response = await http.request("GET", "/api/v1/targets", headers=_bearer(ctx.secret("bearer_token")))
            data = json_dict(json_dict(response.body).get("data"))
            active = json_list(data.get("activeTargets"))
            return {"count": len(active), "targets": [{"health": t.get("health"), "labels": t.get("labels"), "lastError": t.get("lastError")} for t in active if isinstance(t, dict)][:50]}
        if operation == "query":
            expression = str(params.get("expression", "")).strip()
            if not expression:
                raise ConnectorBadResponse("A PromQL expression is required")
            response = await http.request("GET", "/api/v1/query", params={"query": expression}, headers=_bearer(ctx.secret("bearer_token")))
            body = json_dict(response.body)
            result = json_list(json_dict(body.get("data")).get("result"))
            return {"status": body.get("status"), "samples": result[:50]}
        raise ConnectorBadResponse(f"Unsupported operation: {operation}")


class GrafanaConnector(Connector):
    definition = ConnectorDefinition(
        key="grafana",
        name="Grafana",
        category=IntegrationCategory.monitoring,
        description="Grafana health, datasources and provisioned alert rules.",
        auth_type=IntegrationAuthType.bearer_token,
        fields=(
            ConfigField("url", "Grafana URL", "url", required=True, placeholder="https://grafana.example.com"),
            ConfigField("api_token", "Service account token", "secret", required=True, help="Read-only service account token (Viewer role or datasources:read)."),
        ),
        capabilities=(CAP_TEST, CAP_HEALTH, CAP_SYNC, CAP_READ),
        sync_label="Sync datasources and alert rules",
        mcp_operations=("datasources", "alert_rules"),
        docs_url="https://grafana.com/docs/grafana/latest/developers/http_api/",
    )

    async def test_connection(self, ctx: ConnectorContext) -> HealthResult:
        http = ctx.http_client(base_url=ctx.setting("url"), timeout=6.0)
        token = _bearer(ctx.secret("api_token"))
        response = await http.request("GET", "/api/datasources", headers=token)
        data = response.body if isinstance(response.body, list) else []
        return health(True, f"Grafana reachable ({len(data)} datasources visible)", latency_ms=response.elapsed_ms, http_status=response.status_code, details={"datasources": len(data)})

    async def health_check(self, ctx: ConnectorContext) -> HealthResult:
        http = ctx.http_client(base_url=ctx.setting("url"), timeout=6.0)
        response = await http.request("GET", "/api/health")
        body = json_dict(response.body)
        database = str(body.get("database", "unknown"))
        ok = response.ok and database == "ok"
        return health(ok, f"Grafana health: {body.get('message', database)}", degraded=response.ok and not ok, latency_ms=response.elapsed_ms, http_status=response.status_code, details={"database": database, "version": body.get("version", "")})

    async def sync(self, ctx: ConnectorContext) -> SyncResult:
        http = ctx.http_client(base_url=ctx.setting("url"), timeout=8.0)
        token = _bearer(ctx.secret("api_token"))
        datasources = await http.request("GET", "/api/datasources", headers=token)
        resources = []
        for item in json_list(datasources.body):
            item = json_dict(item)
            resources.append(
                {
                    "provider": "grafana",
                    "resource_type": "datasource",
                    "external_id": f"datasource:{item.get('uid') or item.get('id')}",
                    "name": str(item.get("name", "")),
                    "region": "",
                    "status": "active",
                    "labels": {"type": str(item.get("type", "")), "default": str(bool(item.get("isDefault", False))).lower()},
                    "attributes": {"type": item.get("type", ""), "url": item.get("url", "")},
                    "dependencies": [],
                }
            )
        rules_response = await http.request("GET", "/api/v1/provisioning/alert-rules", headers=token, raise_for_status=False)
        rule_count = 0
        if rules_response.ok:
            for rule in json_list(rules_response.body):
                rule = json_dict(rule)
                rule_count += 1
                labels = {str(k): str(v) for k, v in json_dict(rule.get("labels")).items()}
                resources.append(
                    {
                        "provider": "grafana",
                        "resource_type": "alert_rule",
                        "external_id": f"alert_rule:{rule.get('uid', rule.get('id', rule_count))}",
                        "name": str(rule.get("title", "")),
                        "region": str(rule.get("folderUID", "")),
                        "status": "paused" if rule.get("isPaused") else "active",
                        "labels": labels,
                        "attributes": {"folder_uid": rule.get("folderUID", ""), "rule_group": rule.get("ruleGroup", "")},
                        "dependencies": [],
                    }
                )
        return SyncResult(provider="grafana", resources=resources, summary={"datasources": len(json_list(datasources.body)), "alert_rules": rule_count})

    async def read(self, ctx: ConnectorContext, operation: str, params: dict) -> dict:
        http = ctx.http_client(base_url=ctx.setting("url"), timeout=8.0)
        token = _bearer(ctx.secret("api_token"))
        if operation == "datasources":
            response = await http.request("GET", "/api/datasources", headers=token)
            return {"datasources": [{"name": d.get("name"), "type": d.get("type"), "uid": d.get("uid")} for d in json_list(response.body) if isinstance(d, dict)]}
        if operation == "alert_rules":
            response = await http.request("GET", "/api/v1/provisioning/alert-rules", headers=token)
            return {"alert_rules": [{"title": r.get("title"), "uid": r.get("uid"), "paused": r.get("isPaused", False)} for r in json_list(response.body) if isinstance(r, dict)][:100]}
        raise ConnectorBadResponse(f"Unsupported operation: {operation}")


class LokiConnector(Connector):
    definition = ConnectorDefinition(
        key="loki",
        name="Loki",
        category=IntegrationCategory.monitoring,
        description="Loki log store: readiness, label discovery and read-only log queries.",
        auth_type=IntegrationAuthType.basic_auth,
        fields=(
            ConfigField("url", "Loki URL", "url", required=True, default="http://loki:3100", placeholder="https://loki.example.com"),
            ConfigField("username", "Username", "string", help="Optional basic auth."),
            ConfigField("password", "Password", "secret"),
        ),
        capabilities=(CAP_TEST, CAP_HEALTH, CAP_SYNC, CAP_READ),
        sync_label="Sync labels",
        mcp_operations=("labels",),
        docs_url="https://grafana.com/docs/loki/latest/reference/loki-http-api/",
    )

    def _headers(self, ctx: ConnectorContext) -> dict[str, str]:
        from app.integrations.connectors.common import basic_auth_header

        if ctx.secret("username"):
            return {"Authorization": basic_auth_header(ctx.secret("username"), ctx.secret("password"))}
        return {}

    async def test_connection(self, ctx: ConnectorContext) -> HealthResult:
        http = ctx.http_client(base_url=ctx.setting("url"), timeout=6.0)
        response = await http.request("GET", "/ready", headers=self._headers(ctx))
        return health(response.ok, "Loki is ready" if response.ok else f"Loki returned HTTP {response.status_code}", latency_ms=response.elapsed_ms, http_status=response.status_code)

    async def health_check(self, ctx: ConnectorContext) -> HealthResult:
        http = ctx.http_client(base_url=ctx.setting("url"), timeout=6.0)
        response = await http.request("GET", "/loki/api/v1/labels", headers=self._headers(ctx))
        labels = json_list(json_dict(response.body).get("data"))
        return health(True, f"Loki reachable ({len(labels)} labels)", latency_ms=response.elapsed_ms, http_status=response.status_code, details={"labels": len(labels)})

    async def sync(self, ctx: ConnectorContext) -> SyncResult:
        http = ctx.http_client(base_url=ctx.setting("url"), timeout=8.0)
        response = await http.request("GET", "/loki/api/v1/labels", headers=self._headers(ctx))
        labels = [str(item) for item in json_list(json_dict(response.body).get("data"))]
        resources = [
            {
                "provider": "loki",
                "resource_type": "label",
                "external_id": f"label:{name}",
                "name": name,
                "status": "active",
                "labels": {},
                "attributes": {},
                "dependencies": [],
            }
            for name in labels[:500]
        ]
        return SyncResult(provider="loki", resources=resources, summary={"labels": len(labels)})

    async def read(self, ctx: ConnectorContext, operation: str, params: dict) -> dict:
        http = ctx.http_client(base_url=ctx.setting("url"), timeout=10.0)
        if operation == "labels":
            response = await http.request("GET", "/loki/api/v1/labels", headers=self._headers(ctx))
            return {"labels": json_list(json_dict(response.body).get("data"))[:200]}
        raise ConnectorBadResponse(f"Unsupported operation: {operation}")


class OpenTelemetryReceiverConnector(Connector):
    definition = ConnectorDefinition(
        key="otel_receiver",
        name="OpenTelemetry receiver",
        category=IntegrationCategory.monitoring,
        description="Signed inbound OTLP/JSON receiver for metrics and logs from an OpenTelemetry Collector.",
        auth_type=IntegrationAuthType.webhook_secret,
        fields=(
            ConfigField("webhook_secret", "Webhook signing secret", "secret", required=True, help="Shared secret used to sign deliveries to this connection's webhook URL."),
            ConfigField("health_url", "Collector health URL", "url", help="Optional OTLP collector health endpoint (for example http://otel-collector:13133/)."),
            ConfigField("service_name", "Service name", "string", help="Default service name when the telemetry carries none."),
        ),
        capabilities=(CAP_TEST, CAP_HEALTH, CAP_INBOUND),
        inbound=True,
        notes="Accepts OTLP/JSON payloads (resourceMetrics, resourceLogs) signed with X-Sentinel-Signature.",
    )

    async def test_connection(self, ctx: ConnectorContext) -> HealthResult:
        if ctx.setting("health_url"):
            http = ctx.http_client(timeout=6.0)
            response = await http.request("GET", ctx.setting("health_url"))
            return health(response.ok, "OTel collector health endpoint reachable" if response.ok else f"Collector returned HTTP {response.status_code}", latency_ms=response.elapsed_ms, http_status=response.status_code)
        return health(True, "Receiver secret configured; ready to accept signed OTLP payloads", degraded=True, details={"health_url_configured": False})

    async def health_check(self, ctx: ConnectorContext) -> HealthResult:
        return await self.test_connection(ctx)


registry.register(PrometheusConnector())
registry.register(GrafanaConnector())
registry.register(LokiConnector())
registry.register(OpenTelemetryReceiverConnector())
