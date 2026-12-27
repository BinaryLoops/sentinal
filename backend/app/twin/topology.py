"""Digital-twin topology: resource graph, dependency traversal, blast radius and cascades.

The service graph reuses ``ServiceDependency`` (single source of truth for service topology);
twin resources add host/container/database/network/storage layers and link to services via
``TwinResource.service_id``. No production rows are modified by this module.
"""

from __future__ import annotations

import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.enums import TargetKind, TargetStatus, TwinHealth, TwinResourceKind
from app.models.intelligence import ServiceDependency
from app.models.monitoring import TelemetrySample, TelemetryTarget
from app.models.service import Service
from app.models.twin import TwinDependency, TwinResource

CRITICALITY_WEIGHTS: dict[str, float] = {
    "critical": 4.0,
    "high": 3.0,
    "important": 3.0,
    "medium": 2.0,
    "standard": 2.0,
    "low": 1.0,
}

# Probability that a failure of the dependency (target) degrades or takes down the dependent
# (source). Explicit modelling assumption used by cascading analysis and simulation.
PROPAGATION_PROBABILITY: dict[str, float] = {
    "hosting": 1.0,
    "data_store": 1.0,
    "runtime": 0.95,
    "storage": 0.90,
    "cloud": 0.90,
    "network": 0.85,
    "queue": 0.75,
}

DEFAULT_DEPENDENCY_TYPE_BY_KIND: dict[str, str] = {
    TwinResourceKind.host.value: "hosting",
    TwinResourceKind.container.value: "hosting",
    TwinResourceKind.database.value: "data_store",
    TwinResourceKind.network.value: "network",
    TwinResourceKind.storage.value: "storage",
    TwinResourceKind.cloud_resource.value: "cloud",
}

ASSUMPTIONS: tuple[str, ...] = (
    "Service edges come from ServiceDependency; resource edges come from TwinDependency.",
    "A service depends on every resource linked to it through TwinResource.service_id.",
    "Propagation probability by dependency type: hosting/data_store 1.0, runtime 0.95, "
    "storage/cloud 0.90, network 0.85, queue 0.75.",
    "A resource with attributes.replicas = N >= 2 divides propagation probability by N.",
    "Criticality weights: critical 4, high 3, medium/standard 2, low 1.",
    "Impact score = min(100, 12 x sum(weight x propagation probability)) over affected nodes.",
)


@dataclass
class TwinNode:
    id: str
    node_type: str  # "service" | "resource"
    ref_id: uuid.UUID
    name: str
    kind: str
    criticality_score: float
    tier: str | None = None
    health: str = "healthy"
    status: str = "unknown"
    environment: str = ""
    failure_domain: str = "default"
    service_id: uuid.UUID | None = None
    target_id: uuid.UUID | None = None
    is_simulated: bool = False
    capacity: float | None = None
    capacity_unit: str | None = None
    baseline_utilization: float | None = None
    current_utilization: float | None = None
    attributes: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "type": self.node_type,
            "ref_id": str(self.ref_id),
            "name": self.name,
            "kind": self.kind,
            "tier": self.tier,
            "criticality": self.criticality_score,
            "health": self.health,
            "status": self.status,
            "environment": self.environment,
            "failure_domain": self.failure_domain,
            "service_id": str(self.service_id) if self.service_id else None,
            "target_id": str(self.target_id) if self.target_id else None,
            "simulated": self.is_simulated,
            "capacity": self.capacity,
            "capacity_unit": self.capacity_unit,
            "baseline_utilization": self.baseline_utilization,
            "current_utilization": self.current_utilization,
            "attributes": self.attributes,
        }


@dataclass
class TwinEdge:
    source: str  # depends on target
    target: str
    dependency_type: str
    description: str = ""
    is_simulated: bool = False
    probability: float = 0.85

    def to_dict(self) -> dict:
        return {
            "source": self.source,
            "target": self.target,
            "dependency_type": self.dependency_type,
            "description": self.description,
            "simulated": self.is_simulated,
            "propagation_probability": round(self.probability, 3),
        }


@dataclass
class TwinGraph:
    nodes: dict[str, TwinNode]
    edges: list[TwinEdge]
    depends_on: dict[str, list[TwinEdge]] = field(default_factory=dict)  # node -> its dependencies
    dependents: dict[str, list[TwinEdge]] = field(default_factory=dict)  # node -> nodes that depend on it

    def node(self, node_id: str) -> TwinNode:
        return self.nodes[node_id]

    def service_nodes(self) -> list[TwinNode]:
        return [n for n in self.nodes.values() if n.node_type == "service"]

    def resource_nodes(self) -> list[TwinNode]:
        return [n for n in self.nodes.values() if n.node_type == "resource"]


def service_node_id(service_id: uuid.UUID | str) -> str:
    return f"service:{service_id}"


def resource_node_id(resource_id: uuid.UUID | str) -> str:
    return f"resource:{resource_id}"


def _edge_probability(dependency_type: str, target_node: TwinNode | None) -> float:
    base = PROPAGATION_PROBABILITY.get(dependency_type, 0.85)
    replicas = int((target_node.attributes or {}).get("replicas", 1) or 1) if target_node else 1
    if replicas >= 2:
        base = base / replicas
    return round(max(0.0, min(1.0, base)), 4)


def build_twin_graph(db: Session) -> TwinGraph:
    services = list(db.scalars(select(Service).order_by(Service.name)))
    service_deps = list(db.scalars(select(ServiceDependency)))
    resources = list(db.scalars(select(TwinResource).order_by(TwinResource.name)))
    twin_deps = list(db.scalars(select(TwinDependency)))

    nodes: dict[str, TwinNode] = {}
    for svc in services:
        tier = svc.tier.value if hasattr(svc.tier, "value") else str(svc.tier)
        nodes[service_node_id(svc.id)] = TwinNode(
            id=service_node_id(svc.id),
            node_type="service",
            ref_id=svc.id,
            name=svc.name,
            kind="service",
            criticality_score=CRITICALITY_WEIGHTS.get(tier, 2.0),
            tier=tier,
            health=svc.status.value if hasattr(svc.status, "value") else str(svc.status),
            status=svc.status.value if hasattr(svc.status, "value") else str(svc.status),
            environment=svc.environment.value if hasattr(svc.environment, "value") else str(svc.environment),
            failure_domain="service-mesh",
            target_id=svc.telemetry_target_id,
            is_simulated=False,
        )

    for res in resources:
        kind = res.kind.value if hasattr(res.kind, "value") else str(res.kind)
        criticality = CRITICALITY_WEIGHTS.get(str(res.criticality).lower(), 2.0)
        nodes[resource_node_id(res.id)] = TwinNode(
            id=resource_node_id(res.id),
            node_type="resource",
            ref_id=res.id,
            name=res.name,
            kind=kind,
            criticality_score=criticality,
            tier=str(res.criticality).lower(),
            health=res.health.value if hasattr(res.health, "value") else str(res.health),
            status=res.health.value if hasattr(res.health, "value") else str(res.health),
            environment=res.environment,
            failure_domain=res.failure_domain or "default",
            service_id=res.service_id,
            target_id=res.target_id,
            is_simulated=res.is_simulated,
            capacity=res.capacity,
            capacity_unit=res.capacity_unit,
            baseline_utilization=res.baseline_utilization,
            current_utilization=res.current_utilization,
            attributes=dict(res.attributes or {}),
        )

    edges: list[TwinEdge] = []
    for dep in service_deps:
        src = service_node_id(dep.service_id)
        dst = service_node_id(dep.depends_on_service_id)
        if src in nodes and dst in nodes:
            edges.append(
                TwinEdge(
                    source=src,
                    target=dst,
                    dependency_type="runtime",
                    description=dep.description or "",
                    probability=_edge_probability("runtime", nodes[dst]),
                )
            )

    for res in resources:
        attrs = res.attributes or {}
        resource_kind_value = res.kind.value if hasattr(res.kind, "value") else str(res.kind)
        dep_type = attrs.get("dependency_type") or DEFAULT_DEPENDENCY_TYPE_BY_KIND.get(
            resource_kind_value, "hosting"
        )
        linked_service_ids: list[uuid.UUID | str] = []
        if res.service_id is not None:
            linked_service_ids.append(res.service_id)
        for extra in attrs.get("used_by_service_ids", []) or []:
            try:
                extra_uuid = uuid.UUID(str(extra))
            except ValueError:
                continue
            if extra_uuid not in linked_service_ids:
                linked_service_ids.append(extra_uuid)
        for service_id in linked_service_ids:
            src = service_node_id(service_id)
            dst = resource_node_id(res.id)
            if src in nodes and dst in nodes:
                edges.append(
                    TwinEdge(
                        source=src,
                        target=dst,
                        dependency_type=dep_type,
                        description=f"Service uses resource {res.name}",
                        is_simulated=res.is_simulated,
                        probability=_edge_probability(dep_type, nodes[dst]),
                    )
                )

    for dep in twin_deps:
        src = resource_node_id(dep.source_resource_id)
        dst = resource_node_id(dep.target_resource_id)
        if src in nodes and dst in nodes:
            dep_type = dep.dependency_type.value if hasattr(dep.dependency_type, "value") else str(dep.dependency_type)
            edges.append(
                TwinEdge(
                    source=src,
                    target=dst,
                    dependency_type=dep_type,
                    description=dep.description or "",
                    is_simulated=dep.is_simulated,
                    probability=_edge_probability(dep_type, nodes[dst]),
                )
            )

    depends_on: dict[str, list[TwinEdge]] = defaultdict(list)
    dependents: dict[str, list[TwinEdge]] = defaultdict(list)
    for edge in edges:
        depends_on[edge.source].append(edge)
        dependents[edge.target].append(edge)

    return TwinGraph(
        nodes=nodes,
        edges=edges,
        depends_on=dict(depends_on),
        dependents=dict(dependents),
    )


def resolve_target(graph: TwinGraph, target_type: str, target_id: str) -> str:
    """Resolve an API target reference (node id, UUID, name, or failure domain) to a node id."""
    raw = str(target_id)
    if raw in graph.nodes:
        return raw
    prefix = "service:" if target_type == "service" else "resource:"
    if f"{prefix}{raw}" in graph.nodes:
        return f"{prefix}{raw}"
    lowered = raw.lower()
    matches = [
        n.id
        for n in graph.nodes.values()
        if n.name.lower() == lowered
        and (target_type == "failure_domain" or n.node_type == target_type)
    ]
    if matches:
        return sorted(matches)[0]
    for node in graph.nodes.values():
        if node.name.lower() == lowered:
            return node.id
    raise LookupError(f"Target '{target_id}' was not found in the digital twin.")


def downstream(graph: TwinGraph, start: str, max_hops: int = 25) -> list[dict]:
    """Nodes that depend (directly or transitively) on ``start``.

    Returns one entry per reachable node with the shortest hop count, the most probable path
    from ``start`` to that node and the cumulative propagation probability.
    """
    if start not in graph.nodes:
        return []
    seen: dict[str, dict] = {}
    queue: deque[tuple[str, int, list[str], float]] = deque([(start, 0, [start], 1.0)])
    while queue:
        current, hop, path, probability = queue.popleft()
        if hop >= max_hops:
            continue
        for edge in graph.dependents.get(current, []):
            nxt = edge.source
            if nxt == start or nxt in path:
                continue
            new_prob = round(probability * edge.probability, 4)
            if nxt not in seen:
                new_entry = {
                    "node_id": nxt,
                    "hop": hop + 1,
                    "path": path + [nxt],
                    "probability": new_prob,
                    "via_dependency_type": edge.dependency_type,
                }
                seen[nxt] = new_entry
                queue.append((nxt, hop + 1, path + [nxt], new_prob))
            else:
                entry = seen[nxt]
                if new_prob > entry["probability"] and (hop + 1) <= entry["hop"]:
                    entry["probability"] = new_prob
                    entry["path"] = path + [nxt]
                    entry["via_dependency_type"] = edge.dependency_type
    return sorted(seen.values(), key=lambda item: (item["hop"], -item["probability"], item["node_id"]))


def upstream(graph: TwinGraph, start: str, max_hops: int = 25) -> list[dict]:
    """Dependencies of ``start`` (what it relies on), closest first."""
    if start not in graph.nodes:
        return []
    seen: dict[str, dict] = {}
    queue: deque[tuple[str, int, list[str], float]] = deque([(start, 0, [start], 1.0)])
    while queue:
        current, hop, path, probability = queue.popleft()
        if hop >= max_hops:
            continue
        for edge in graph.depends_on.get(current, []):
            nxt = edge.target
            if nxt == start or nxt in path or nxt in seen:
                continue
            new_prob = round(probability * edge.probability, 4)
            seen[nxt] = {
                "node_id": nxt,
                "hop": hop + 1,
                "path": path + [nxt],
                "probability": new_prob,
                "via_dependency_type": edge.dependency_type,
            }
            queue.append((nxt, hop + 1, path + [nxt], new_prob))
    return sorted(seen.values(), key=lambda item: (item["hop"], item["node_id"]))


def _severity_for(score: float) -> str:
    if score >= 70:
        return "critical"
    if score >= 40:
        return "high"
    if score >= 20:
        return "medium"
    return "low"


def blast_radius(graph: TwinGraph, start: str, include_simulated: bool = False) -> dict:
    if start not in graph.nodes:
        raise LookupError(f"Node '{start}' is not part of the digital twin.")
    affected = downstream(graph, start)
    if not include_simulated:
        affected = [a for a in affected if not graph.nodes[a["node_id"]].is_simulated]
    source = graph.nodes[start]
    weighted = 0.0
    services: list[dict] = []
    resources: list[dict] = []
    for item in affected:
        node = graph.nodes[item["node_id"]]
        weight = node.criticality_score * item["probability"]
        weighted += weight
        entry = {
            "id": node.id,
            "ref_id": str(node.ref_id),
            "name": node.name,
            "type": node.node_type,
            "kind": node.kind,
            "tier": node.tier,
            "criticality": node.criticality_score,
            "hop": item["hop"],
            "propagation_probability": item["probability"],
            "path": item["path"],
            "path_names": [graph.nodes[p].name if p in graph.nodes else p for p in item["path"]],
            "simulated": node.is_simulated,
        }
        if node.node_type == "service":
            services.append(entry)
        else:
            resources.append(entry)
    score = int(round(min(100.0, 12.0 * weighted)))
    return {
        "source": source.to_dict(),
        "affected_services": services,
        "affected_resources": resources,
        "affected_node_ids": [item["node_id"] for item in affected],
        "counts": {
            "services": len(services),
            "resources": len(resources),
            "critical_services": sum(1 for s in services if s["tier"] == "critical"),
            "direct_services": sum(1 for s in services if s["hop"] == 1),
        },
        "impact_score": score,
        "severity": _severity_for(score),
        "simulated": False,
        "assumptions": list(ASSUMPTIONS),
    }


def critical_paths(graph: TwinGraph, limit: int = 5) -> list[dict]:
    """Weighted longest dependency chains (cycles are broken at the repeated node)."""
    memo: dict[str, tuple[float, list[str]]] = {}

    def best_from(node_id: str, stack: frozenset[str]) -> tuple[float, list[str]]:
        if node_id in memo and not stack:
            return memo[node_id]
        node = graph.nodes[node_id]
        best = (node.criticality_score, [node_id])
        for edge in graph.depends_on.get(node_id, []):
            target = edge.target
            if target in stack or target == node_id:
                continue
            rest_score, rest_path = best_from(target, stack | {target})
            candidate = (node.criticality_score + rest_score, [node_id] + rest_path)
            if candidate[0] > best[0]:
                best = candidate
        if not stack:
            memo[node_id] = best
        return best

    # Roots: nodes nobody depends on (entry points); fall back to all nodes for cyclic graphs.
    roots = [nid for nid in graph.nodes if not graph.dependents.get(nid)]
    if not roots:
        roots = list(graph.nodes)
    scored = []
    for root in roots:
        weight, path = best_from(root, frozenset({root}))
        scored.append((weight, path))
    scored.sort(key=lambda item: (-item[0], item[1]))
    result = []
    for weight, path in scored[:limit]:
        if len(path) < 2:
            continue
        result.append(
            {
                "weight": round(weight, 2),
                "node_ids": path,
                "names": [graph.nodes[n].name for n in path],
                "hops": len(path) - 1,
            }
        )
    return result


def shared_dependencies(graph: TwinGraph) -> list[dict]:
    shared = []
    for node_id, edges in graph.dependents.items():
        if len(edges) < 2 or node_id not in graph.nodes:
            continue
        node = graph.nodes[node_id]
        dependent_ids = sorted({e.source for e in edges if e.source in graph.nodes})
        dependents = sorted((graph.nodes[did] for did in dependent_ids), key=lambda n: n.name)
        service_count = sum(1 for d in dependents if d.node_type == "service")
        shared.append(
            {
                "node_id": node_id,
                "name": node.name,
                "type": node.node_type,
                "kind": node.kind,
                "criticality": node.criticality_score,
                "dependent_count": len(dependents),
                "dependent_services": service_count,
                "dependents": [{"id": d.id, "name": d.name, "type": d.node_type} for d in dependents],
                "risk_score": int(round(min(100.0, 25.0 * len(dependents) + 10.0 * node.criticality_score))),
            }
        )
    return sorted(shared, key=lambda item: (-item["risk_score"], item["name"]))


def failure_domains(graph: TwinGraph) -> list[dict]:
    groups: dict[str, list[TwinNode]] = defaultdict(list)
    for node in graph.nodes.values():
        if node.node_type == "resource" and node.failure_domain and node.failure_domain != "default":
            groups[node.failure_domain].append(node)
    result = []
    for domain, nodes in groups.items():
        linked_ids: set[str] = set()
        for n in nodes:
            if n.service_id and service_node_id(n.service_id) in graph.nodes:
                linked_ids.add(service_node_id(n.service_id))
            for item in downstream(graph, n.id, max_hops=10):
                node_id = item["node_id"]
                if node_id in graph.nodes and graph.nodes[node_id].node_type == "service":
                    linked_ids.add(node_id)
        linked_services = sorted(graph.nodes[sid].name for sid in linked_ids)
        result.append(
            {
                "failure_domain": domain,
                "resource_count": len(nodes),
                "resources": sorted(n.name for n in nodes),
                "linked_services": linked_services,
                "single_point_of_failure": len(linked_services) >= 2,
            }
        )
    return sorted(result, key=lambda item: (-item["resource_count"], item["failure_domain"]))


def service_impact_scores(graph: TwinGraph) -> list[dict]:
    scores = []
    for node in graph.service_nodes():
        radius = blast_radius(graph, node.id, include_simulated=True)
        scores.append(
            {
                "service_id": str(node.ref_id),
                "name": node.name,
                "tier": node.tier,
                "impact_score": radius["impact_score"],
                "severity": radius["severity"],
                "affected_services": radius["counts"]["services"],
                "affected_resources": radius["counts"]["resources"],
                "dependencies": len(upstream(graph, node.id)),
            }
        )
    return sorted(scores, key=lambda item: (-item["impact_score"], item["name"]))


def cascading_failure(graph: TwinGraph, start: str, max_depth: int = 8) -> dict:
    """Layered cascade forecast with propagation probabilities and top paths."""
    if start not in graph.nodes:
        raise LookupError(f"Node '{start}' is not part of the digital twin.")
    layers: dict[int, list[dict]] = defaultdict(list)
    for item in downstream(graph, start, max_hops=max_depth):
        node = graph.nodes[item["node_id"]]
        layers[item["hop"]].append(
            {
                "id": node.id,
                "name": node.name,
                "type": node.node_type,
                "tier": node.tier,
                "propagation_probability": item["probability"],
                "path_names": [graph.nodes[p].name if p in graph.nodes else p for p in item["path"]],
            }
        )
    ordered_layers = [{"hop": hop, "nodes": sorted(nodes, key=lambda n: -n["propagation_probability"])} for hop, nodes in sorted(layers.items())]
    longest_paths = sorted(
        downstream(graph, start, max_hops=max_depth),
        key=lambda item: (-item["hop"], -item["probability"], item["node_id"]),
    )[:10]
    return {
        "source": graph.nodes[start].to_dict(),
        "layers": ordered_layers,
        "max_depth": max(layers) if layers else 0,
        "deepest_paths": [
            {
                "node_id": item["node_id"],
                "name": graph.nodes[item["node_id"]].name,
                "hop": item["hop"],
                "propagation_probability": item["probability"],
                "path_names": [graph.nodes[p].name if p in graph.nodes else p for p in item["path"]],
            }
            for item in longest_paths
        ],
        "assumptions": list(ASSUMPTIONS),
    }


def critical_services(graph: TwinGraph) -> list[dict]:
    return [
        {
            "id": n.id,
            "ref_id": str(n.ref_id),
            "name": n.name,
            "tier": n.tier,
            "criticality": n.criticality_score,
            "dependents": len(graph.dependents.get(n.id, [])),
        }
        for n in sorted(graph.service_nodes(), key=lambda n: (-n.criticality_score, n.name))
    ]


def topology_payload(graph: TwinGraph) -> dict:
    services = graph.service_nodes()
    resources = graph.resource_nodes()
    return {
        "nodes": [node.to_dict() for node in sorted(graph.nodes.values(), key=lambda n: (n.node_type, n.name))],
        "edges": [edge.to_dict() for edge in graph.edges],
        "summary": {
            "services": len(services),
            "resources": len(resources),
            "edges": len(graph.edges),
            "simulated_resources": sum(1 for r in resources if r.is_simulated),
            "failure_domains": len({r.failure_domain for r in resources if r.failure_domain != "default"}),
            "critical_services": sum(1 for s in services if s.tier == "critical"),
        },
        "critical_paths": critical_paths(graph),
        "shared_dependencies": shared_dependencies(graph),
        "failure_domains": failure_domains(graph),
        "service_impact": service_impact_scores(graph),
        "critical_services": critical_services(graph),
        "assumptions": list(ASSUMPTIONS),
        "simulated": False,
    }


def latest_utilization(db: Session, target_id: uuid.UUID | None) -> float | None:
    if target_id is None:
        return None
    for metric in ("cpu_usage_percent", "memory_usage_percent", "disk_usage_percent"):
        row = db.execute(
            select(TelemetrySample.value)
            .where(TelemetrySample.target_id == target_id, TelemetrySample.metric == metric)
            .order_by(TelemetrySample.collected_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        if row is not None:
            return float(row)
    return None


def sync_observed_resources(db: Session, actor_id: uuid.UUID | None = None) -> dict:
    """Create/update twin resources from the real target and service registry.

    Only observed (non-simulated) resources are touched. Existing manual edits to description,
    failure domain and criticality are preserved.
    """
    targets = list(db.scalars(select(TelemetryTarget).order_by(TelemetryTarget.name)))
    services = list(db.scalars(select(Service)))
    by_target: dict[uuid.UUID, Service] = {
        svc.telemetry_target_id: svc for svc in services if svc.telemetry_target_id is not None
    }
    existing = {r.name: r for r in db.scalars(select(TwinResource))}
    created = 0
    updated = 0
    for target in targets:
        name = target.name
        kind = (
            TwinResourceKind.container
            if target.kind == TargetKind.container
            else TwinResourceKind.host
        )
        linked = by_target.get(target.id)
        util = latest_utilization(db, target.id)
        health = _health_from_target(target.status)
        resource = existing.get(name)
        if resource is None or resource.is_simulated:
            resource = TwinResource(
                name=name,
                kind=kind,
                environment=target.environment.value if hasattr(target.environment, "value") else str(target.environment),
                description=target.description or f"Synced from monitoring target {target.job}/{target.instance}",
                location=target.instance,
                failure_domain="default",
                capacity=100.0,
                capacity_unit="percent",
                baseline_utilization=util if util is not None else 35.0,
                current_utilization=util,
                criticality="critical" if linked is not None and str(linked.tier).endswith("critical") else "medium",
                health=health,
                service_id=linked.id if linked else None,
                target_id=target.id,
                is_simulated=False,
                attributes={"job": target.job, "instance": target.instance},
                created_by=actor_id,
            )
            db.add(resource)
            existing[name] = resource
            created += 1
        else:
            changed = False
            if resource.target_id != target.id:
                resource.target_id = target.id
                changed = True
            if resource.kind != kind:
                resource.kind = kind
                changed = True
            if linked is not None and resource.service_id != linked.id:
                resource.service_id = linked.id
                changed = True
            if util is not None and resource.current_utilization != util:
                resource.current_utilization = util
                changed = True
            if resource.health != health:
                resource.health = health
                changed = True
            if resource.location != target.instance:
                resource.location = target.instance
                changed = True
            if changed:
                updated += 1
    db.commit()
    return {"targets_seen": len(targets), "resources_created": created, "resources_updated": updated}


def _health_from_target(status) -> TwinHealth:
    value = status.value if hasattr(status, "value") else str(status)
    mapping = {
        TargetStatus.healthy.value: TwinHealth.healthy,
        TargetStatus.degraded.value: TwinHealth.degraded,
        TargetStatus.down.value: TwinHealth.down,
    }
    return mapping.get(value, TwinHealth.unknown)
