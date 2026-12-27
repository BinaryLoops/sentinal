"""ITSM connectors: Jira and ServiceNow ticket creation, status sync and comments."""

from __future__ import annotations

from app.integrations.connectors.common import basic_auth_header, health, json_dict
from app.integrations.framework.contracts import (
    CAP_HEALTH,
    CAP_READ,
    CAP_TEST,
    CAP_TICKETING,
    ConfigField,
    Connector,
    ConnectorContext,
    ConnectorDefinition,
    HealthResult,
    TicketPayload,
    TicketReceipt,
)
from app.integrations.framework.errors import ConnectorBadResponse, ConnectorError
from app.integrations.framework.registry import registry
from app.models.enums import IntegrationAuthType, IntegrationCategory

JIRA_PRIORITY = {"critical": "Highest", "high": "High", "medium": "Medium", "low": "Low"}
SNOW_URGENCY = {"critical": "1", "high": "2", "medium": "2", "low": "3"}


class JiraConnector(Connector):
    definition = ConnectorDefinition(
        key="jira",
        name="Jira",
        category=IntegrationCategory.itsm,
        description="Create and sync Jira issues for incidents; push status and resolution comments.",
        auth_type=IntegrationAuthType.basic_auth,
        fields=(
            ConfigField("base_url", "Jira URL", "url", required=True, placeholder="https://your-site.atlassian.net"),
            ConfigField("email", "Account email", "string", required=True),
            ConfigField("api_token", "API token", "secret", required=True),
            ConfigField("project_key", "Project key", "string", required=True, placeholder="OPS"),
            ConfigField("issue_type", "Issue type", "string", default="Task"),
            ConfigField("labels", "Labels", "string", default="sentinel", help="Comma-separated labels added to created issues."),
        ),
        capabilities=(CAP_TEST, CAP_HEALTH, CAP_TICKETING, CAP_READ),
        rate_limit_per_second=3.0,
        mcp_operations=("search",),
        docs_url="https://developer.atlassian.com/cloud/jira/platform/rest/v2/",
    )

    def _headers(self, ctx: ConnectorContext) -> dict[str, str]:
        return {"Authorization": basic_auth_header(ctx.secret("email"), ctx.secret("api_token")), "Accept": "application/json"}

    async def test_connection(self, ctx: ConnectorContext) -> HealthResult:
        http = ctx.http_client(base_url=ctx.setting("base_url"), timeout=8.0)
        response = await http.request("GET", "/rest/api/2/myself", headers=self._headers(ctx))
        user = json_dict(response.body)
        return health(True, f"Authenticated to Jira as {user.get('displayName') or user.get('emailAddress') or 'account'}", latency_ms=response.elapsed_ms, http_status=response.status_code, details={"account_id": user.get("accountId", "")})

    async def health_check(self, ctx: ConnectorContext) -> HealthResult:
        return await self.test_connection(ctx)

    async def create_ticket(self, ctx: ConnectorContext, ticket: TicketPayload) -> TicketReceipt:
        http = ctx.http_client(base_url=ctx.setting("base_url"), timeout=10.0)
        labels = [item.strip() for item in str(ctx.setting("labels") or "").split(",") if item.strip()]
        if ticket.service_name:
            labels.append(ticket.service_name.strip().lower().replace(" ", "-")[:40])
        fields = {
            "project": {"key": ctx.setting("project_key")},
            "issuetype": {"name": ctx.setting("issue_type") or "Task"},
            "priority": {"name": JIRA_PRIORITY.get(ticket.severity.lower(), "Medium")},
            "summary": ticket.title[:250],
            "description": f"{ticket.summary}\n\nSentinel incident: {ticket.number} ({ticket.incident_id})\nStatus: {ticket.status}\nSeverity: {ticket.severity}\nService: {ticket.service_name or 'n/a'}",
            "labels": labels[:20],
        }
        response = await http.request("POST", "/rest/api/2/issue", headers=self._headers(ctx), json={"fields": fields})
        body = json_dict(response.body)
        key = str(body.get("key") or "")
        if not key:
            raise ConnectorBadResponse("Jira did not return an issue key")
        url = f"{str(ctx.setting('base_url')).rstrip('/')}/browse/{key}"
        return TicketReceipt(external_id=str(body.get("id") or key), external_key=key, external_url=url, external_status="Open", raw=body)

    async def sync_ticket(self, ctx: ConnectorContext, external_id: str, ticket: TicketPayload) -> TicketReceipt:
        http = ctx.http_client(base_url=ctx.setting("base_url"), timeout=10.0)
        key = external_id
        response = await http.request("GET", f"/rest/api/2/issue/{key}", params={"fields": "status"}, headers=self._headers(ctx))
        body = json_dict(response.body)
        status = str(json_dict(json_dict(body.get("fields")).get("status")).get("name") or "")
        url = f"{str(ctx.setting('base_url')).rstrip('/')}/browse/{key}"
        return TicketReceipt(external_id=key, external_key=str(body.get("key") or key), external_url=url, external_status=status, raw={"status": status})

    async def add_comment(self, ctx: ConnectorContext, external_id: str, body: str) -> None:
        http = ctx.http_client(base_url=ctx.setting("base_url"), timeout=10.0)
        await http.request("POST", f"/rest/api/2/issue/{external_id}/comment", headers=self._headers(ctx), json={"body": body[:30000]})

    async def read(self, ctx: ConnectorContext, operation: str, params: dict) -> dict:
        if operation != "search":
            raise ConnectorBadResponse(f"Unsupported operation: {operation}")
        jql = str(params.get("jql") or f"project = {ctx.setting('project_key')} ORDER BY created DESC").strip()
        http = ctx.http_client(base_url=ctx.setting("base_url"), timeout=10.0)
        response = await http.request("GET", "/rest/api/2/search", params={"jql": jql, "maxResults": 20, "fields": "summary,status,priority"}, headers=self._headers(ctx))
        issues = json_dict(response.body).get("issues") or []
        return {
            "total": json_dict(response.body).get("total", len(issues)),
            "issues": [
                {
                    "key": issue.get("key"),
                    "summary": json_dict(issue.get("fields")).get("summary"),
                    "status": json_dict(json_dict(issue.get("fields")).get("status")).get("name"),
                }
                for issue in issues
                if isinstance(issue, dict)
            ],
        }


class ServiceNowConnector(Connector):
    definition = ConnectorDefinition(
        key="servicenow",
        name="ServiceNow",
        category=IntegrationCategory.itsm,
        description="Create and sync ServiceNow incidents through the Table API.",
        auth_type=IntegrationAuthType.basic_auth,
        fields=(
            ConfigField("instance_url", "Instance URL", "url", required=True, placeholder="https://your-instance.service-now.com"),
            ConfigField("username", "Username", "string", required=True),
            ConfigField("password", "Password", "secret", required=True),
            ConfigField("table", "Table", "string", default="incident"),
            ConfigField("category", "Category", "string", help="Optional incident category."),
            ConfigField("assignment_group", "Assignment group", "string", help="Optional sys_id or name of the assignment group."),
        ),
        capabilities=(CAP_TEST, CAP_HEALTH, CAP_TICKETING, CAP_READ),
        rate_limit_per_second=3.0,
        mcp_operations=("get_incident",),
        docs_url="https://developer.servicenow.com/dev.do#!/reference/api/tokyo/rest/c_TableAPI",
    )

    def _headers(self, ctx: ConnectorContext) -> dict[str, str]:
        return {"Authorization": basic_auth_header(ctx.secret("username"), ctx.secret("password")), "Accept": "application/json"}

    def _table(self, ctx: ConnectorContext) -> str:
        return str(ctx.setting("table") or "incident").strip() or "incident"

    async def test_connection(self, ctx: ConnectorContext) -> HealthResult:
        http = ctx.http_client(base_url=ctx.setting("instance_url"), timeout=8.0)
        response = await http.request("GET", f"/api/now/table/{self._table(ctx)}", params={"sysparm_limit": 1, "sysparm_fields": "sys_id"}, headers=self._headers(ctx))
        return health(True, "Authenticated to ServiceNow Table API", latency_ms=response.elapsed_ms, http_status=response.status_code)

    async def health_check(self, ctx: ConnectorContext) -> HealthResult:
        return await self.test_connection(ctx)

    async def create_ticket(self, ctx: ConnectorContext, ticket: TicketPayload) -> TicketReceipt:
        http = ctx.http_client(base_url=ctx.setting("instance_url"), timeout=10.0)
        payload = {
            "short_description": ticket.title[:160],
            "description": f"{ticket.summary}\n\nSentinel incident: {ticket.number} ({ticket.incident_id})",
            "urgency": SNOW_URGENCY.get(ticket.severity.lower(), "2"),
            "correlation_id": f"sentinel-incident-{ticket.incident_id}",
            "caller_id": "sentinel",
        }
        if ctx.setting("category"):
            payload["category"] = ctx.setting("category")
        if ctx.setting("assignment_group"):
            payload["assignment_group"] = ctx.setting("assignment_group")
        response = await http.request("POST", f"/api/now/table/{self._table(ctx)}", headers=self._headers(ctx), json=payload)
        result = json_dict(json_dict(response.body).get("result"))
        sys_id = str(result.get("sys_id") or "")
        if not sys_id:
            raise ConnectorBadResponse("ServiceNow did not return a sys_id")
        number = str(result.get("number") or sys_id)
        url = f"{str(ctx.setting('instance_url')).rstrip('/')}/nav_to.do?uri={self._table(ctx)}.do?sys_id={sys_id}"
        return TicketReceipt(external_id=sys_id, external_key=number, external_url=url, external_status=str(result.get("state") or "New"), raw=result)

    async def sync_ticket(self, ctx: ConnectorContext, external_id: str, ticket: TicketPayload) -> TicketReceipt:
        http = ctx.http_client(base_url=ctx.setting("instance_url"), timeout=10.0)
        response = await http.request("GET", f"/api/now/table/{self._table(ctx)}/{external_id}", params={"sysparm_fields": "number,state,short_description"}, headers=self._headers(ctx))
        result = json_dict(json_dict(response.body).get("result"))
        sys_id = str(result.get("sys_id") or external_id)
        url = f"{str(ctx.setting('instance_url')).rstrip('/')}/nav_to.do?uri={self._table(ctx)}.do?sys_id={sys_id}"
        return TicketReceipt(external_id=sys_id, external_key=str(result.get("number") or external_id), external_url=url, external_status=str(result.get("state") or ""), raw={"state": result.get("state", "")})

    async def add_comment(self, ctx: ConnectorContext, external_id: str, body: str) -> None:
        http = ctx.http_client(base_url=ctx.setting("instance_url"), timeout=10.0)
        await http.request("PATCH", f"/api/now/table/{self._table(ctx)}/{external_id}", headers=self._headers(ctx), json={"work_notes": body[:30000]})

    async def read(self, ctx: ConnectorContext, operation: str, params: dict) -> dict:
        if operation != "get_incident":
            raise ConnectorBadResponse(f"Unsupported operation: {operation}")
        sys_id = str(params.get("sys_id") or "").strip()
        if not sys_id:
            raise ConnectorError("sys_id is required")
        http = ctx.http_client(base_url=ctx.setting("instance_url"), timeout=10.0)
        response = await http.request("GET", f"/api/now/table/{self._table(ctx)}/{sys_id}", params={"sysparm_fields": "number,state,short_description,priority"}, headers=self._headers(ctx))
        return json_dict(json_dict(response.body).get("result"))


registry.register(JiraConnector())
registry.register(ServiceNowConnector())
