"""Deterministic sandbox infrastructure model used by evaluation scenarios.

This topology is synthetic test data owned by the simulation lab. It is never persisted into
production tables and is kept separate from the observed digital twin.
"""

from __future__ import annotations

import uuid
from collections import defaultdict

from app.twin.topology import TwinEdge, TwinGraph, TwinNode

FIXTURE_NAMESPACE = uuid.UUID("5f0c3d1e-8a4b-4b1c-9d2e-000000000013")


def fixture_id(label: str) -> uuid.UUID:
    return uuid.uuid5(FIXTURE_NAMESPACE, label)


def _node(
    node_id: str,
    node_type: str,
    ref_id: uuid.UUID,
    name: str,
    kind: str,
    criticality: float,
    *,
    tier: str | None = None,
    failure_domain: str = "default",
    service_id: uuid.UUID | None = None,
    baseline_utilization: float | None = None,
    attributes: dict | None = None,
    is_simulated: bool = False,
) -> TwinNode:
    return TwinNode(
        id=node_id,
        node_type=node_type,
        ref_id=ref_id,
        name=name,
        kind=kind,
        criticality_score=criticality,
        tier=tier or kind,
        health="healthy",
        status="healthy",
        environment="sandbox",
        failure_domain=failure_domain,
        service_id=service_id,
        is_simulated=is_simulated,
        capacity=100.0 if node_type == "resource" else None,
        capacity_unit="percent" if node_type == "resource" else None,
        baseline_utilization=baseline_utilization,
        current_utilization=baseline_utilization,
        attributes=attributes or {},
    )


def _edge(source: str, target: str, dependency_type: str, probability: float, description: str = "") -> TwinEdge:
    return TwinEdge(
        source=source,
        target=target,
        dependency_type=dependency_type,
        description=description,
        is_simulated=True,
        probability=probability,
    )


def build_sandbox_fixture_graph() -> TwinGraph:
    services = {
        "frontend": _node("service:frontend", "service", fixture_id("svc-frontend"), "Storefront", "service", 3.0, tier="high", service_id=None),
        "api": _node("service:api", "service", fixture_id("svc-api"), "Orders API", "service", 4.0, tier="critical"),
        "auth": _node("service:auth", "service", fixture_id("svc-auth"), "Identity Service", "service", 4.0, tier="critical"),
        "payments": _node("service:payments", "service", fixture_id("svc-payments"), "Payments Service", "service", 4.0, tier="critical"),
        "worker": _node("service:worker", "service", fixture_id("svc-worker"), "Notification Worker", "service", 2.0, tier="standard"),
    }
    resources = {
        "app_host": _node(
            "resource:app-host-01", "resource", fixture_id("res-app-host-01"), "app-host-01", "host", 3.0,
            tier="high", failure_domain="zone-a", service_id=services["api"].ref_id,
            baseline_utilization=58.0, attributes={"replicas": 2, "vCPU": 8, "memory_gb": 32}, is_simulated=True,
        ),
        "db_host": _node(
            "resource:db-host-01", "resource", fixture_id("res-db-host-01"), "db-host-01", "host", 3.0,
            tier="high", failure_domain="zone-b", baseline_utilization=62.0,
            attributes={"replicas": 1, "vCPU": 16, "memory_gb": 64}, is_simulated=True,
        ),
        "primary_db": _node(
            "resource:primary-db", "resource", fixture_id("res-primary-db"), "primary-db", "database", 4.0,
            tier="critical", failure_domain="zone-b", service_id=services["auth"].ref_id,
            baseline_utilization=72.0,
            attributes={"replicas": 1, "used_by_service_ids": [str(services["payments"].ref_id)], "dependency_type": "data_store"},
            is_simulated=True,
        ),
        "db_storage": _node(
            "resource:db-storage-01", "resource", fixture_id("res-db-storage-01"), "db-storage-01", "storage", 2.0,
            tier="standard", failure_domain="zone-b", baseline_utilization=68.0,
            attributes={"replicas": 1, "size_gb": 2000}, is_simulated=True,
        ),
        "message_queue": _node(
            "resource:message-queue", "resource", fixture_id("res-message-queue"), "message-queue", "cloud_resource", 3.0,
            tier="high", failure_domain="zone-a", service_id=services["worker"].ref_id,
            baseline_utilization=45.0,
            attributes={"replicas": 2, "used_by_service_ids": [str(services["payments"].ref_id)], "dependency_type": "queue"},
            is_simulated=True,
        ),
        "core_net": _node(
            "resource:core-net", "resource", fixture_id("res-core-net"), "core-net", "network", 3.0,
            tier="high", failure_domain="zone-shared", baseline_utilization=52.0,
            attributes={"replicas": 1}, is_simulated=True,
        ),
    }
    nodes = {node.id: node for node in [*services.values(), *resources.values()]}
    edges = [
        _edge("service:frontend", "service:api", "runtime", 0.95),
        _edge("service:api", "service:auth", "runtime", 0.95),
        _edge("service:api", "service:payments", "runtime", 0.95),
        _edge("service:api", "resource:app-host-01", "hosting", 1.0),
        _edge("service:auth", "resource:primary-db", "data_store", 1.0),
        _edge("service:payments", "resource:primary-db", "data_store", 1.0),
        _edge("service:payments", "resource:message-queue", "queue", 0.75),
        _edge("service:worker", "resource:message-queue", "queue", 0.75),
        _edge("resource:primary-db", "resource:db-host-01", "hosting", 1.0),
        # db-storage has a replica -> 0.9 / 1 = 0.9; keep explicit probability matching topology rule.
        _edge("resource:primary-db", "resource:db-storage-01", "storage", 0.90),
        _edge("resource:app-host-01", "resource:core-net", "network", 0.85),
        _edge("resource:db-host-01", "resource:core-net", "network", 0.85),
    ]
    depends_on: dict[str, list[TwinEdge]] = defaultdict(list)
    dependents: dict[str, list[TwinEdge]] = defaultdict(list)
    for edge in edges:
        depends_on[edge.source].append(edge)
        dependents[edge.target].append(edge)
    return TwinGraph(nodes=nodes, edges=edges, depends_on=dict(depends_on), dependents=dict(dependents))


EVALUATION_SCENARIOS: list[dict] = [
    {
        "key": "db_outage",
        "name": "Primary database outage",
        "fault_kind": "database_unavailable",
        "target_type": "resource",
        "target_id": "resource:primary-db",
        "parameters": {"duration_ticks": 4},
        "remediation": {"action_type": "restart_container", "target_name": "primary-db"},
        "expected_affected_services": ["Identity Service", "Orders API", "Payments Service", "Storefront"],
        "expected_root_cause": "primary-db",
    },
    {
        "key": "host_cpu_saturation",
        "name": "Application host CPU saturation",
        "fault_kind": "cpu_saturation",
        "target_type": "resource",
        "target_id": "resource:app-host-01",
        "parameters": {"intensity": 98, "duration_ticks": 3},
        "remediation": {"action_type": "scale_service", "target_name": "app-host-01"},
        "expected_affected_services": ["Orders API", "Storefront"],
        "expected_root_cause": "app-host-01",
    },
    {
        "key": "disk_exhaustion",
        "name": "Database storage exhaustion",
        "fault_kind": "disk_exhaustion",
        "target_type": "resource",
        "target_id": "resource:db-storage-01",
        "parameters": {"intensity": 99, "duration_ticks": 4},
        "remediation": {"action_type": "clear_temp_cache", "target_name": "db-storage-01"},
        "expected_affected_services": ["Identity Service", "Orders API", "Payments Service", "Storefront"],
        "expected_root_cause": "db-storage-01",
    },
    {
        "key": "network_degradation",
        "name": "Core network degradation",
        "fault_kind": "packet_loss",
        "target_type": "resource",
        "target_id": "resource:core-net",
        "parameters": {"loss_percent": 20, "duration_ticks": 3},
        "remediation": {"action_type": "restore_config", "target_name": "core-net"},
        "expected_affected_services": ["Identity Service", "Orders API", "Payments Service", "Storefront"],
        "expected_root_cause": "core-net",
    },
    {
        "key": "shared_dependency_failure",
        "name": "Shared network dependency failure",
        "fault_kind": "dependency_failure",
        "target_type": "resource",
        "target_id": "resource:core-net",
        "parameters": {"duration_ticks": 4},
        "remediation": {"action_type": "restart_container", "target_name": "core-net"},
        "expected_affected_services": ["Identity Service", "Orders API", "Payments Service", "Storefront"],
        "expected_root_cause": "core-net",
    },
]
