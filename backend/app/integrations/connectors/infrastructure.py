"""Read-only infrastructure inventory connectors: Docker Engine, Kubernetes and Linux hosts."""

from __future__ import annotations

import re
import ssl

from app.integrations.connectors.common import basic_auth_header, health, json_dict, json_list
from app.integrations.framework.contracts import (
    CAP_HEALTH,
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

METRIC_LINE = re.compile(r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{[^}]*\})?\s+([-+0-9.eE]+)")


def parse_prometheus_metrics(text: str) -> dict[str, float]:
    values: dict[str, float] = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        match = METRIC_LINE.match(line)
        if not match:
            continue
        name = match.group(1)
        try:
            values[name] = float(match.group(3))
        except ValueError:
            continue
    return values


class DockerConnector(Connector):
    definition = ConnectorDefinition(
        key="docker",
        name="Docker Engine",
        category=IntegrationCategory.infrastructure,
        description="Read-only Docker Engine inventory: containers, networks and volumes.",
        auth_type=IntegrationAuthType.basic_auth,
        fields=(
            ConfigField("url", "Docker API URL", "url", required=True, placeholder="http://docker-host:2375", help="A TLS-terminating proxy with read-only access is recommended in production."),
            ConfigField("username", "Proxy username", "string", help="Optional basic auth for an authenticating proxy."),
            ConfigField("password", "Proxy password", "secret"),
        ),
        capabilities=(CAP_TEST, CAP_HEALTH, CAP_SYNC, CAP_READ),
        rate_limit_per_second=5.0,
        sync_label="Sync containers, networks and volumes",
        notes="Uses GET /version, /containers/json, /networks and /volumes only.",
    )

    def _headers(self, ctx: ConnectorContext) -> dict[str, str]:
        if ctx.secret("username"):
            return {"Authorization": basic_auth_header(ctx.secret("username"), ctx.secret("password"))}
        return {}

    async def test_connection(self, ctx: ConnectorContext) -> HealthResult:
        http = ctx.http_client(base_url=ctx.setting("url"), timeout=8.0)
        response = await http.request("GET", "/version", headers=self._headers(ctx))
        body = json_dict(response.body)
        version = body.get("Version", "unknown")
        return health(True, f"Docker Engine reachable (version {version})", latency_ms=response.elapsed_ms, http_status=response.status_code, details={"version": version, "api_version": body.get("ApiVersion", "")})

    async def health_check(self, ctx: ConnectorContext) -> HealthResult:
        return await self.test_connection(ctx)

    async def sync(self, ctx: ConnectorContext) -> SyncResult:
        http = ctx.http_client(base_url=ctx.setting("url"), timeout=12.0)
        headers = self._headers(ctx)
        containers = json_list((await http.request("GET", "/containers/json", params={"all": 1}, headers=headers)).body)
        networks = json_list((await http.request("GET", "/networks", headers=headers)).body)
        volumes_req = await http.request("GET", "/volumes", headers=headers, raise_for_status=False)
        volumes = json_list(json_dict(volumes_req.body).get("Volumes"))
        resources: list[dict] = []
        network_names = {str(n.get("Id")): str(n.get("Name")) for n in networks if isinstance(n, dict)}
        for container in containers:
            container = json_dict(container)
            cid = str(container.get("Id") or "")[:64]
            name = str(container.get("Names", [""])[0] if container.get("Names") else cid).lstrip("/")
            deps = [f"network:{network_names.get(nid, nid)}" for nid in json_dict(container.get("NetworkSettings")).get("Networks", {})]
            resources.append(
                {
                    "provider": "docker",
                    "resource_type": "container",
                    "external_id": f"container:{cid}",
                    "name": name,
                    "region": "",
                    "status": str(container.get("State") or "unknown"),
                    "labels": {str(k): str(v) for k, v in json_dict(container.get("Labels")).items()},
                    "attributes": {"image": container.get("Image", ""), "image_id": container.get("ImageID", ""), "created": container.get("Created", 0), "ports": container.get("Ports", [])},
                    "dependencies": deps,
                }
            )
        for network in networks:
            network = json_dict(network)
            resources.append(
                {
                    "provider": "docker",
                    "resource_type": "network",
                    "external_id": f"network:{network.get('Name', network.get('Id'))}",
                    "name": str(network.get("Name", "")),
                    "region": "",
                    "status": "active",
                    "labels": {str(k): str(v) for k, v in json_dict(network.get("Labels")).items()},
                    "attributes": {"driver": network.get("Driver", ""), "scope": network.get("Scope", "")},
                    "dependencies": [],
                }
            )
        for volume in volumes:
            volume = json_dict(volume)
            resources.append(
                {
                    "provider": "docker",
                    "resource_type": "volume",
                    "external_id": f"volume:{volume.get('Name')}",
                    "name": str(volume.get("Name", "")),
                    "region": "",
                    "status": "active",
                    "labels": {str(k): str(v) for k, v in json_dict(volume.get("Labels")).items()},
                    "attributes": {"driver": volume.get("Driver", ""), "mountpoint": volume.get("Mountpoint", "")},
                    "dependencies": [],
                }
            )
        return SyncResult(provider="docker", resources=resources, summary={"containers": len(containers), "networks": len(networks), "volumes": len(volumes)})

    async def read(self, ctx: ConnectorContext, operation: str, params: dict) -> dict:
        if operation != "containers":
            raise ConnectorBadResponse(f"Unsupported operation: {operation}")
        http = ctx.http_client(base_url=ctx.setting("url"), timeout=10.0)
        containers = json_list((await http.request("GET", "/containers/json", params={"all": 1}, headers=self._headers(ctx))).body)
        return {"containers": [{"name": (c.get("Names") or [""])[0].lstrip("/"), "state": c.get("State"), "image": c.get("Image")} for c in containers if isinstance(c, dict)][:100]}


class KubernetesConnector(Connector):
    definition = ConnectorDefinition(
        key="kubernetes",
        name="Kubernetes",
        category=IntegrationCategory.infrastructure,
        description="Read-only Kubernetes inventory: nodes, pods and deployments with ownership links.",
        auth_type=IntegrationAuthType.bearer_token,
        fields=(
            ConfigField("api_url", "API server URL", "url", required=True, placeholder="https://kubernetes.default.svc:6443"),
            ConfigField("token", "Bearer token", "secret", required=True, help="A service account token bound to a read-only ClusterRole (get/list nodes, pods, deployments, namespaces)."),
            ConfigField("namespace", "Namespace", "string", help="Optional; limits pods and deployments to one namespace."),
            ConfigField("verify_tls", "Verify TLS", "boolean", default=True),
            ConfigField("ca_cert", "CA certificate (PEM)", "textarea", secret=True, help="Optional CA bundle for the API server."),
        ),
        capabilities=(CAP_TEST, CAP_HEALTH, CAP_SYNC, CAP_READ),
        rate_limit_per_second=5.0,
        sync_label="Sync nodes, pods and deployments",
        notes="Uses GET /version, /api/v1/nodes, /api/v1/pods and /apis/apps/v1/deployments only.",
    )

    def _verify(self, ctx: ConnectorContext):
        if not ctx.setting("verify_tls", True):
            return False
        ca = ctx.secret("ca_cert")
        if ca:
            return ssl.create_default_context(cadata=ca)
        return True

    def _headers(self, ctx: ConnectorContext) -> dict[str, str]:
        return {"Authorization": f"Bearer {ctx.secret('token')}", "Accept": "application/json"}

    def _http(self, ctx: ConnectorContext, timeout: float = 10.0):
        return ctx.http_client(base_url=ctx.setting("api_url"), timeout=timeout, verify=self._verify(ctx))

    async def test_connection(self, ctx: ConnectorContext) -> HealthResult:
        response = await self._http(ctx, 8.0).request("GET", "/version", headers=self._headers(ctx))
        body = json_dict(response.body)
        version = body.get("gitVersion", "unknown")
        return health(True, f"Kubernetes API reachable ({version})", latency_ms=response.elapsed_ms, http_status=response.status_code, details={"version": version})

    async def health_check(self, ctx: ConnectorContext) -> HealthResult:
        return await self.test_connection(ctx)

    async def sync(self, ctx: ConnectorContext) -> SyncResult:
        http = self._http(ctx, 15.0)
        headers = self._headers(ctx)
        namespace = str(ctx.setting("namespace") or "").strip()
        nodes = json_list(json_dict((await http.request("GET", "/api/v1/nodes", headers=headers)).body).get("items"))
        pods_path = f"/api/v1/namespaces/{namespace}/pods" if namespace else "/api/v1/pods"
        pods = json_list(json_dict((await http.request("GET", pods_path, headers=headers)).body).get("items"))
        deployments_path = f"/apis/apps/v1/namespaces/{namespace}/deployments" if namespace else "/apis/apps/v1/deployments"
        deployments_req = await http.request("GET", deployments_path, headers=headers, raise_for_status=False)
        deployments = json_list(json_dict(deployments_req.body).get("items")) if deployments_req.ok else []
        resources: list[dict] = []
        for node in nodes:
            node = json_dict(node)
            meta = json_dict(node.get("metadata"))
            conditions = json_list(json_dict(node.get("status")).get("conditions"))
            ready = any(json_dict(c).get("type") == "Ready" and json_dict(c).get("status") == "True" for c in conditions)
            name = str(meta.get("name", ""))
            resources.append(
                {
                    "provider": "kubernetes",
                    "resource_type": "node",
                    "external_id": f"node:{name}",
                    "name": name,
                    "region": "",
                    "status": "ready" if ready else "not_ready",
                    "labels": {str(k): str(v) for k, v in json_dict(meta.get("labels")).items()},
                    "attributes": {"cpu_capacity": json_dict(json_dict(node.get("status")).get("capacity")).get("cpu", ""), "memory_capacity": json_dict(json_dict(node.get("status")).get("capacity")).get("memory", ""), "kubelet_version": json_dict(json_dict(node.get("status")).get("nodeInfo")).get("kubeletVersion", "")},
                    "dependencies": [],
                }
            )
        for pod in pods:
            pod = json_dict(pod)
            meta = json_dict(pod.get("metadata"))
            spec = json_dict(pod.get("spec"))
            name = str(meta.get("name", ""))
            pod_ns = str(meta.get("namespace", ""))
            node_name = str(spec.get("nodeName") or "")
            deps = [f"node:{node_name}"] if node_name else []
            for owner in json_list(meta.get("ownerReferences")):
                owner = json_dict(owner)
                if owner.get("kind") in ("ReplicaSet", "DaemonSet", "StatefulSet", "Job"):
                    deps.append(f"workload:{pod_ns}/{owner.get('name', '')}")
            labels = {str(k): str(v) for k, v in json_dict(meta.get("labels")).items()}
            resources.append(
                {
                    "provider": "kubernetes",
                    "resource_type": "pod",
                    "external_id": f"pod:{pod_ns}/{name}",
                    "name": f"{pod_ns}/{name}",
                    "region": pod_ns,
                    "status": str(json_dict(pod.get("status")).get("phase") or "unknown").lower(),
                    "labels": labels,
                    "attributes": {"namespace": pod_ns, "node": node_name, "service": labels.get("app") or labels.get("app.kubernetes.io/name", "")},
                    "dependencies": deps,
                }
            )
        for deployment in deployments:
            deployment = json_dict(deployment)
            meta = json_dict(deployment.get("metadata"))
            name = str(meta.get("name", ""))
            dep_ns = str(meta.get("namespace", ""))
            spec = json_dict(deployment.get("spec"))
            status = json_dict(deployment.get("status"))
            resources.append(
                {
                    "provider": "kubernetes",
                    "resource_type": "deployment",
                    "external_id": f"workload:{dep_ns}/{name}",
                    "name": f"{dep_ns}/{name}",
                    "region": dep_ns,
                    "status": "degraded" if status.get("unavailableReplicas") else "healthy",
                    "labels": {str(k): str(v) for k, v in json_dict(meta.get("labels")).items()},
                    "attributes": {"namespace": dep_ns, "replicas": spec.get("replicas", 0), "available_replicas": status.get("availableReplicas", 0)},
                    "dependencies": [],
                }
            )
        return SyncResult(provider="kubernetes", resources=resources, summary={"nodes": len(nodes), "pods": len(pods), "deployments": len(deployments)})

    async def read(self, ctx: ConnectorContext, operation: str, params: dict) -> dict:
        if operation != "workloads":
            raise ConnectorBadResponse(f"Unsupported operation: {operation}")
        result = await self.sync(ctx)
        pods = [r for r in result.resources if r["resource_type"] == "pod"]
        return {"pods": [{"name": r["name"], "status": r["status"], "node": r["attributes"]["node"]} for r in pods[:100]]}


class LinuxHostConnector(Connector):
    definition = ConnectorDefinition(
        key="linux_host",
        name="Linux host (node_exporter)",
        category=IntegrationCategory.infrastructure,
        description="Read-only host inventory and capacity metrics scraped from a node_exporter endpoint.",
        auth_type=IntegrationAuthType.none,
        fields=(
            ConfigField("metrics_url", "node_exporter URL", "url", required=True, placeholder="http://host:9100/metrics"),
            ConfigField("host_name", "Host name", "string", help="Optional display name."),
        ),
        capabilities=(CAP_TEST, CAP_HEALTH, CAP_SYNC, CAP_READ),
        rate_limit_per_second=5.0,
        sync_label="Sync host inventory",
        notes="Scrapes /metrics only; no remote commands are executed on the host.",
    )

    async def _scrape(self, ctx: ConnectorContext) -> tuple[dict[str, float], int, int]:
        http = ctx.http_client(timeout=8.0)
        response = await http.request("GET", ctx.setting("metrics_url"))
        return parse_prometheus_metrics(response.text), response.elapsed_ms, response.status_code

    async def test_connection(self, ctx: ConnectorContext) -> HealthResult:
        metrics, elapsed, status = await self._scrape(ctx)
        has_node_exporter = any(name.startswith("node_") for name in metrics)
        return health(has_node_exporter, "node_exporter metrics detected" if has_node_exporter else "Endpoint reachable but no node_exporter metrics found", latency_ms=elapsed, http_status=status, details={"metrics": len(metrics)})

    async def health_check(self, ctx: ConnectorContext) -> HealthResult:
        return await self.test_connection(ctx)

    async def sync(self, ctx: ConnectorContext) -> SyncResult:
        metrics, _, _ = await self._scrape(ctx)
        total = metrics.get("node_memory_MemTotal_bytes")
        available = metrics.get("node_memory_MemAvailable_bytes")
        boot = metrics.get("node_boot_time_seconds")
        uptime = max(int(ctx.now.timestamp() - boot), 0) if boot else None
        name = str(ctx.setting("host_name") or ctx.name)
        resource = {
            "provider": "linux_host",
            "resource_type": "host",
            "external_id": f"host:{name}",
            "name": name,
            "region": "",
            "status": "up",
            "labels": {},
            "attributes": {
                "memory_total_bytes": total,
                "memory_available_bytes": available,
                "memory_used_percent": round((1 - available / total) * 100, 1) if total and available is not None else None,
                "load1": metrics.get("node_load1"),
                "load5": metrics.get("node_load5"),
                "cpu_count": metrics.get("node_cpu_seconds_total"),
                "filesystem_avail_bytes": metrics.get("node_filesystem_avail_bytes"),
                "uptime_seconds": uptime,
            },
            "dependencies": [],
        }
        return SyncResult(provider="linux_host", resources=[resource], summary={"metrics": len(metrics)})

    async def read(self, ctx: ConnectorContext, operation: str, params: dict) -> dict:
        if operation != "capacity":
            raise ConnectorBadResponse(f"Unsupported operation: {operation}")
        metrics, _, _ = await self._scrape(ctx)
        total = metrics.get("node_memory_MemTotal_bytes")
        available = metrics.get("node_memory_MemAvailable_bytes")
        return {
            "memory_total_bytes": total,
            "memory_available_bytes": available,
            "memory_used_percent": round((1 - available / total) * 100, 1) if total and available is not None else None,
            "load1": metrics.get("node_load1"),
        }


registry.register(DockerConnector())
registry.register(KubernetesConnector())
registry.register(LinuxHostConnector())
