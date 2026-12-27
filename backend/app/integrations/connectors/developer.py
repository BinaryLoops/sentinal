"""Developer and CI/CD connectors: GitHub, GitLab and a generic signed CI webhook."""

from __future__ import annotations

from app.integrations.connectors.common import health, json_dict, json_list
from app.integrations.framework.contracts import (
    CAP_DEPLOYMENTS,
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
from app.models.enums import IntegrationAuthType, IntegrationCategory


def _deployment_resource(provider: str, item: dict, repo: str) -> dict:
    env = str(item.get("environment") or item.get("environment_name") or "")
    ref = str(item.get("ref") or item.get("sha") or "")
    sha = str(item.get("sha") or item.get("commit_id") or item.get("ref") or "")[:80]
    identifier = str(item.get("id") or item.get("deployment_id") or f"{repo}:{sha}")
    return {
        "provider": provider,
        "resource_type": "deployment",
        "external_id": f"deployment:{identifier}",
        "name": f"{repo} {env or ref}".strip(),
        "region": env,
        "status": str(item.get("state") or item.get("status") or "unknown"),
        "labels": {"repository": repo, "environment": env},
        "attributes": {"ref": ref, "sha": sha, "url": item.get("web_url") or item.get("html_url") or "", "created_at": item.get("created_at") or item.get("created") or ""},
        "dependencies": [],
    }


class GitHubConnector(Connector):
    definition = ConnectorDefinition(
        key="github",
        name="GitHub",
        category=IntegrationCategory.developer,
        description="GitHub repository health, recent deployments and signed webhook events (push, deployment, release).",
        auth_type=IntegrationAuthType.bearer_token,
        fields=(
            ConfigField("api_url", "API URL", "url", default="https://api.github.com", help="Change for GitHub Enterprise Server."),
            ConfigField("token", "Personal access token", "secret", required=True, help="Fine-grained token with read-only Contents and Deployments access."),
            ConfigField("repository", "Repository", "string", placeholder="owner/repo", help="Optional; limits checks to one repository."),
            ConfigField("webhook_secret", "Webhook secret", "secret", help="Required to accept inbound GitHub webhooks."),
            ConfigField("service_name", "Service name", "string", help="Sentinel service name to attribute deployments and pushes to."),
        ),
        capabilities=(CAP_TEST, CAP_HEALTH, CAP_SYNC, CAP_INBOUND, CAP_DEPLOYMENTS, CAP_READ),
        inbound=True,
        sync_label="Sync deployments",
        mcp_operations=("repo_summary",),
        docs_url="https://docs.github.com/rest",
    )

    def _headers(self, ctx: ConnectorContext) -> dict[str, str]:
        return {"Authorization": f"Bearer {ctx.secret('token')}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}

    def _path(self, ctx: ConnectorContext) -> str:
        repo = str(ctx.setting("repository") or "").strip()
        return f"/repos/{repo}" if repo else "/user"

    async def test_connection(self, ctx: ConnectorContext) -> HealthResult:
        http = ctx.http_client(base_url=ctx.setting("api_url") or "https://api.github.com", timeout=8.0)
        response = await http.request("GET", self._path(ctx), headers=self._headers(ctx))
        body = json_dict(response.body)
        label = body.get("full_name") or body.get("login") or "account"
        return health(True, f"Authenticated to GitHub as {label}", latency_ms=response.elapsed_ms, http_status=response.status_code, details={"subject": label})

    async def health_check(self, ctx: ConnectorContext) -> HealthResult:
        return await self.test_connection(ctx)

    async def sync(self, ctx: ConnectorContext) -> SyncResult:
        repo = str(ctx.setting("repository") or "").strip()
        if not repo:
            raise ConnectorBadResponse("Set a repository (owner/name) to sync deployments")
        http = ctx.http_client(base_url=ctx.setting("api_url") or "https://api.github.com", timeout=10.0)
        response = await http.request("GET", f"/repos/{repo}/deployments", params={"per_page": 20}, headers=self._headers(ctx))
        resources = [_deployment_resource("github", json_dict(item), repo) for item in json_list(response.body)]
        return SyncResult(provider="github", resources=resources, summary={"repository": repo, "deployments": len(resources)})

    async def read(self, ctx: ConnectorContext, operation: str, params: dict) -> dict:
        if operation != "repo_summary":
            raise ConnectorBadResponse(f"Unsupported operation: {operation}")
        repo = str(params.get("repository") or ctx.setting("repository") or "").strip()
        if not repo:
            raise ConnectorBadResponse("repository is required")
        http = ctx.http_client(base_url=ctx.setting("api_url") or "https://api.github.com", timeout=10.0)
        info = await http.request("GET", f"/repos/{repo}", headers=self._headers(ctx))
        commits = await http.request("GET", f"/repos/{repo}/commits", params={"per_page": 5}, headers=self._headers(ctx))
        body = json_dict(info.body)
        return {
            "repository": repo,
            "default_branch": body.get("default_branch"),
            "open_issues": body.get("open_issues_count"),
            "pushed_at": body.get("pushed_at"),
            "recent_commits": [
                {"sha": str(json_dict(c).get("sha", ""))[:12], "message": str(json_dict(json_dict(c).get("commit")).get("message", "")).split("\n")[0][:120]}
                for c in json_list(commits.body)
            ],
        }


class GitLabConnector(Connector):
    definition = ConnectorDefinition(
        key="gitlab",
        name="GitLab",
        category=IntegrationCategory.developer,
        description="GitLab project health, deployment history and signed webhook events.",
        auth_type=IntegrationAuthType.bearer_token,
        fields=(
            ConfigField("base_url", "GitLab URL", "url", default="https://gitlab.com"),
            ConfigField("token", "Access token", "secret", required=True, help="Read-only project or personal access token."),
            ConfigField("project_id", "Project id", "string", placeholder="123 or group/project"),
            ConfigField("webhook_secret", "Webhook secret token", "secret", help="Compared with the X-Gitlab-Token header."),
            ConfigField("service_name", "Service name", "string"),
        ),
        capabilities=(CAP_TEST, CAP_HEALTH, CAP_SYNC, CAP_INBOUND, CAP_DEPLOYMENTS),
        inbound=True,
        sync_label="Sync deployments",
        docs_url="https://docs.gitlab.com/ee/api/",
    )

    def _headers(self, ctx: ConnectorContext) -> dict[str, str]:
        return {"PRIVATE-TOKEN": ctx.secret("token"), "Accept": "application/json"}

    def _project(self, ctx: ConnectorContext) -> str:
        project = str(ctx.setting("project_id") or "").strip()
        return project.replace("/", "%2F") if "/" in project else project

    async def test_connection(self, ctx: ConnectorContext) -> HealthResult:
        http = ctx.http_client(base_url=ctx.setting("base_url") or "https://gitlab.com", timeout=8.0)
        project = self._project(ctx)
        path = f"/api/v4/projects/{project}" if project else "/api/v4/user"
        response = await http.request("GET", path, headers=self._headers(ctx))
        body = json_dict(response.body)
        label = body.get("path_with_namespace") or body.get("username") or "account"
        return health(True, f"Authenticated to GitLab as {label}", latency_ms=response.elapsed_ms, http_status=response.status_code, details={"subject": label})

    async def health_check(self, ctx: ConnectorContext) -> HealthResult:
        return await self.test_connection(ctx)

    async def sync(self, ctx: ConnectorContext) -> SyncResult:
        project = self._project(ctx)
        if not project:
            raise ConnectorBadResponse("Set a project id to sync deployments")
        http = ctx.http_client(base_url=ctx.setting("base_url") or "https://gitlab.com", timeout=10.0)
        response = await http.request("GET", f"/api/v4/projects/{project}/deployments", params={"per_page": 20}, headers=self._headers(ctx))
        resources = [_deployment_resource("gitlab", json_dict(item), project) for item in json_list(response.body)]
        return SyncResult(provider="gitlab", resources=resources, summary={"project": project, "deployments": len(resources)})


class CiCdConnector(Connector):
    definition = ConnectorDefinition(
        key="ci_cd",
        name="Generic CI/CD webhook",
        category=IntegrationCategory.developer,
        description="Signed inbound deployment and change events from any CI/CD pipeline (Jenkins, Argo CD, GitHub Actions, Azure Pipelines).",
        auth_type=IntegrationAuthType.webhook_secret,
        fields=(
            ConfigField("webhook_secret", "Webhook signing secret", "secret", required=True),
            ConfigField("source_label", "Source label", "string", default="ci", help="Shown on change events, for example jenkins or argocd."),
            ConfigField("service_name", "Service name", "string", help="Default Sentinel service for events that omit one."),
        ),
        capabilities=(CAP_INBOUND, CAP_DEPLOYMENTS),
        inbound=True,
        notes="Send deployments as signed JSON (X-Sentinel-Signature, X-Sentinel-Timestamp) or plain build JSON signed with X-Hub-Signature-256.",
    )


registry.register(GitHubConnector())
registry.register(GitLabConnector())
registry.register(CiCdConnector())
