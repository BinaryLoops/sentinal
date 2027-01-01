"""Deterministic dependency and failure-propagation analysis over the twin graph.

Pure functions over ``app.twin.topology.TwinGraph``. Nothing here touches the
database, the clock or external systems; callers persist the returned dicts.
"""

from __future__ import annotations

import hashlib
import json
from collections import deque
from typing import Any, Iterable

from app.reliability.constants import (
    ANALYSIS_ENGINE_VERSION,
    MAX_CASCADE_DEPTH,
    MAX_GRAPH_EDGES,
    MAX_GRAPH_NODES,
    SEVERITY_MAPPING,
)
from app.twin.topology import (
    PROPAGATION_PROBABILITY,
    TwinGraph,
    TwinNode,
    blast_radius as _twin_blast_radius,
    cascading_failure as _twin_cascading_failure,
    critical_paths as _twin_critical_paths,
)

MAX_PROPAGATION_DEPTH = 6
MAX_PROPAGATION_PATHS = 50
DATA_STORE_KINDS = frozenset({"database", "data_store"})
CRITICAL_TIERS = frozenset({"critical"})
SPOF_TIERS = frozenset({"critical", "high"})


class GraphTooLargeError(ValueError):
    code = "graph_too_large"


def validate_graph(graph: TwinGraph | None) -> None:
    if graph is None:
        return
    if len(graph.nodes) > MAX_GRAPH_NODES or len(graph.edges) > MAX_GRAPH_EDGES:
        raise GraphTooLargeError(
            f"graph_too_large: {len(graph.nodes)} nodes / {len(graph.edges)} edges "
            f"exceeds the limit of {MAX_GRAPH_NODES} nodes / {MAX_GRAPH_EDGES} edges"
        )


def fingerprint(finding_type: str, target_type: str, target_ref: str | None) -> str:
    normalized_ref = (target_ref or "").strip()
    raw = f"{str(finding_type).strip().lower()}|{str(target_type).strip().lower()}|{normalized_ref}"
    return hashlib.sha256(raw.encode()).hexdigest()


def _enum_value(value: Any) -> Any:
    return value.value if hasattr(value, "value") else value


def _replicas(node: TwinNode) -> int | None:
    attributes = node.attributes or {}
    if "replicas" not in attributes or attributes.get("replicas") is None:
        return None
    try:
        return int(attributes["replicas"])
    except (TypeError, ValueError):
        return None


def _tier(node: TwinNode) -> str:
    return str(_enum_value(node.tier) or "").lower()


def _is_critical(node: TwinNode) -> bool:
    return _tier(node) in CRITICAL_TIERS


def _is_data_store(node: TwinNode) -> bool:
    return node.node_type == "resource" and (
        str(_enum_value(node.kind) or "").lower() in DATA_STORE_KINDS
    )


def _has_cross_domain_evidence(node: TwinNode) -> bool:
    attributes = node.attributes or {}
    for key in (
        "cross_domain_replicas",
        "replicated_across_domains",
        "cross_domain_evidence",
    ):
        if attributes.get(key):
            return True
    domains = attributes.get("failure_domains")
    return bool(isinstance(domains, (list, tuple, set)) and len(set(domains)) >= 2)


def _named_domain(node: TwinNode) -> str | None:
    domain = getattr(node, "failure_domain", None)
    if not domain or domain == "default":
        domain = (node.attributes or {}).get("failure_domain")
    if not domain or domain == "default":
        return None
    return str(domain)


def _targets(graph: TwinGraph, node_id: str) -> list[str]:
    return sorted(
        {edge.target for edge in graph.depends_on.get(node_id, []) if edge.target in graph.nodes}
    )


def _dependencies_depth_first(
    graph: TwinGraph, start: str, *, exclude: str | None = None
) -> set[str]:
    seen: set[str] = set()
    queue = deque(_targets(graph, start))
    while queue:
        current = queue.popleft()
        if current in seen or current == start or current == exclude:
            continue
        seen.add(current)
        queue.extend(_targets(graph, current))
    return seen


def reachable_resources(
    graph: TwinGraph, service_id: str, *, exclude: str | None = None
) -> list[TwinNode]:
    return sorted(
        (
            graph.nodes[nid]
            for nid in _dependencies_depth_first(graph, service_id, exclude=exclude)
            if graph.nodes[nid].node_type == "resource"
        ),
        key=lambda n: n.id,
    )


def node_disjoint_path_count(
    graph: TwinGraph, source: str, targets: Iterable[str]
) -> int:
    """Maximum number of node-disjoint paths from source to the target set, each ending at a distinct target."""
    if source not in graph.nodes:
        return 0
    targets_set = {t for t in targets if t in graph.nodes and t != source}
    if not targets_set:
        return 0
    # Vertex splitting: in-node -> out-node with capacity 1 for every non-source
    # node, targets included; each target's out-node also reaches the sink with
    # capacity 1, so one path ends at each target at most.
    capacity: dict[tuple[str, str], int] = {}
    adjacency: dict[str, set[str]] = {}

    def add_arc(u: str, v: str, cap: int) -> None:
        capacity[(u, v)] = capacity.get((u, v), 0) + cap
        adjacency.setdefault(u, set()).add(v)
        adjacency.setdefault(v, set()).add(u)

    for node_id in graph.nodes:
        if node_id == source:
            continue
        in_id, out_id = f"in:{node_id}", f"out:{node_id}"
        if node_id in targets_set:
            capacity[(in_id, out_id)] = 1
            adjacency.setdefault(in_id, set()).add(out_id)
            adjacency.setdefault(out_id, set()).add(in_id)
        else:
            capacity[(in_id, out_id)] = 1
            adjacency.setdefault(in_id, set()).add(out_id)
            adjacency.setdefault(out_id, set()).add(in_id)

    def out_node(node_id: str) -> str:
        return node_id if node_id == source else f"out:{node_id}"

    def in_node(node_id: str) -> str:
        return f"in:{node_id}"

    for node_id in graph.nodes:
        for target in _targets(graph, node_id):
            if target == source:
                continue
            add_arc(out_node(node_id), in_node(target), 1)

    sink = "__sink__"
    for node_id in targets_set:
        add_arc(f"out:{node_id}", sink, 1)
        adjacency.setdefault(sink, set()).add(f"out:{node_id}")

    flow = 0
    while True:
        parent: dict[str, str] = {}
        visited = {source}
        queue = deque([source])
        while queue and sink not in visited:
            current = queue.popleft()
            for nxt in sorted(adjacency.get(current, ())):
                if nxt in visited or capacity.get((current, nxt), 0) <= 0:
                    continue
                visited.add(nxt)
                parent[nxt] = current
                queue.append(nxt)
        if sink not in visited:
            break
        node = sink
        while node != source:
            prev = parent[node]
            capacity[(prev, node)] -= 1
            capacity[(node, prev)] = capacity.get((node, prev), 0) + 1
            node = prev
        flow += 1
    return flow


def _essential_resources(graph: TwinGraph, service_id: str) -> list[TwinNode]:
    resources = reachable_resources(graph, service_id)
    essential: list[TwinNode] = []
    for candidate in resources:
        remaining = reachable_resources(graph, service_id, exclude=candidate.id)
        if not remaining:
            essential.append(candidate)
    return essential


def _alternate_paths_for_service(graph: TwinGraph, service_id: str) -> int:
    resources = reachable_resources(graph, service_id)
    return node_disjoint_path_count(graph, service_id, [n.id for n in resources])


def _finding(
    *,
    finding_type: str,
    category: str,
    severity: str,
    target_type: str,
    target_ref: str,
    title: str,
    summary: str,
    evidence: dict,
    data_gaps: list[str] | None = None,
) -> dict:
    return {
        "finding_type": finding_type,
        "category": category,
        "severity": severity,
        "target_type": target_type,
        "target_ref": target_ref,
        "title": title,
        "summary": summary,
        "evidence": evidence,
        "data_gaps": list(data_gaps or []),
        "fingerprint": fingerprint(finding_type, target_type, target_ref),
    }


def _severity_for(finding_type: str, condition: str, default: str) -> str:
    return SEVERITY_MAPPING.get(finding_type, {}).get(condition, default)


def find_spofs(graph: TwinGraph) -> tuple[list[dict], list[dict]]:
    findings: list[dict] = []
    exposure: list[dict] = []
    for service in sorted(graph.service_nodes(), key=lambda n: n.id):
        if _tier(service) not in SPOF_TIERS:
            continue
        resources = reachable_resources(graph, service.id)
        essential = _essential_resources(graph, service.id)
        alternate_paths = _alternate_paths_for_service(graph, service.id)
        entry = {
            "service_id": service.id,
            "name": service.name,
            "tier": _tier(service),
            "reachable_resources": [n.id for n in resources],
            "essential_resources": [n.id for n in essential],
            "alternate_paths": alternate_paths,
            "spof": False,
        }
        for resource in essential:
            replicas = _replicas(resource)
            if replicas is None:
                findings.append(
                    _finding(
                        finding_type="evidence_gap",
                        category="observability",
                        severity=_severity_for("evidence_gap", "default", "low"),
                        target_type="resource",
                        target_ref=resource.id,
                        title=f"Replica count missing for {resource.name}",
                        summary=(
                            f"{resource.name} is a single dependency path for {service.name} "
                            "but its replica count is not recorded in the twin graph."
                        ),
                        evidence={
                            "service_id": service.id,
                            "service_name": service.name,
                            "resource_id": resource.id,
                            "resource_name": resource.name,
                            "missing_attributes": ["replicas"],
                        },
                        data_gaps=["replicas_missing"],
                    )
                )
                continue
            if replicas >= 2:
                continue
            entry["spof"] = True
            condition = "critical" if _tier(service) == "critical" else "high"
            severity = _severity_for("single_point_of_failure", condition, "high")
            findings.append(
                _finding(
                    finding_type="single_point_of_failure",
                    category="dependency",
                    severity=severity,
                    target_type="service",
                    target_ref=service.id,
                    title=f"Single point of failure: {service.name} depends on {resource.name}",
                    summary=(
                        f"{service.name} ({_tier(service)}) has no alternate dependency path "
                        f"to {resource.name} (replicas={replicas})."
                    ),
                    evidence={
                        "service_id": service.id,
                        "service_name": service.name,
                        "resource_id": resource.id,
                        "resource_name": resource.name,
                        "resource_kind": _enum_value(resource.kind),
                        "replicas": replicas,
                        "alternate_paths": alternate_paths,
                    },
                )
            )
        exposure.append(entry)
    return findings, exposure


def find_unreplicated_data_stores(graph: TwinGraph) -> tuple[list[dict], list[dict]]:
    findings: list[dict] = []
    gaps: list[dict] = []
    for resource in sorted(graph.resource_nodes(), key=lambda n: n.id):
        if not _is_data_store(resource):
            continue
        critical_dependents = sorted(
            {
                edge.source
                for edge in graph.dependents.get(resource.id, [])
                if edge.source in graph.nodes
                and graph.nodes[edge.source].node_type == "service"
                and _is_critical(graph.nodes[edge.source])
            }
        )
        if not critical_dependents:
            continue
        replicas = _replicas(resource)
        if replicas is None:
            gaps.append(
                _finding(
                    finding_type="evidence_gap",
                    category="observability",
                    severity=_severity_for("evidence_gap", "default", "low"),
                    target_type="resource",
                    target_ref=resource.id,
                    title=f"Replica count missing for {resource.name}",
                    summary=(
                        f"{resource.name} backs a critical service but its replica count "
                        "is not recorded in the twin graph."
                    ),
                    evidence={
                        "resource_id": resource.id,
                        "resource_name": resource.name,
                        "critical_services": critical_dependents,
                        "missing_attributes": ["replicas"],
                    },
                    data_gaps=["replicas_missing"],
                )
            )
            continue
        if replicas >= 2:
            continue
        findings.append(
            _finding(
                finding_type="unreplicated_data_store",
                category="dependency",
                severity=_severity_for("unreplicated_data_store", "critical", "critical"),
                target_type="resource",
                target_ref=resource.id,
                title=f"Unreplicated data store: {resource.name}",
                summary=(
                    f"{resource.name} backs critical service(s) "
                    f"{', '.join(critical_dependents)} with replicas={replicas}."
                ),
                evidence={
                    "resource_id": resource.id,
                    "resource_name": resource.name,
                    "replicas": replicas,
                    "critical_services": critical_dependents,
                },
            )
        )
    return findings, gaps


def find_shared_dependencies(graph: TwinGraph) -> list[dict]:
    findings: list[dict] = []
    for node_id in sorted(graph.nodes):
        node = graph.nodes[node_id]
        critical_dependents = sorted(
            {
                edge.source
                for edge in graph.dependents.get(node_id, [])
                if edge.source in graph.nodes
                and graph.nodes[edge.source].node_type == "service"
                and _is_critical(graph.nodes[edge.source])
            }
        )
        if len(critical_dependents) < 2:
            continue
        findings.append(
            _finding(
                finding_type="shared_dependency",
                category="dependency",
                severity=_severity_for("shared_dependency", "critical", "high"),
                target_type=node.node_type,
                target_ref=node.id,
                title=f"Shared dependency: {node.name}",
                summary=(
                    f"{node.name} is a direct dependency of {len(critical_dependents)} "
                    "critical services."
                ),
                evidence={
                    "node_id": node.id,
                    "node_name": node.name,
                    "node_type": node.node_type,
                    "critical_services": critical_dependents,
                },
            )
        )
    return findings


def find_failure_domain_concentration(graph: TwinGraph) -> list[dict]:
    findings: list[dict] = []
    groups: dict[str, list[TwinNode]] = {}
    for node in graph.nodes.values():
        domain = _named_domain(node)
        if domain is None:
            continue
        if node.node_type == "resource" or _is_critical(node):
            groups.setdefault(domain, []).append(node)
    for domain in sorted(groups):
        members = sorted(groups[domain], key=lambda n: n.id)
        critical_members = [n for n in members if _is_critical(n)]
        if len(critical_members) < 2:
            continue
        if all(_has_cross_domain_evidence(n) for n in critical_members):
            continue
        evidence_nodes = [
            n for n in critical_members if not _has_cross_domain_evidence(n)
        ]
        if len(evidence_nodes) < 2:
            continue
        findings.append(
            _finding(
                finding_type="failure_domain_concentration",
                category="dependency",
                severity=_severity_for(
                    "failure_domain_concentration", "critical", "high"
                ),
                target_type="failure_domain",
                target_ref=domain,
                title=f"Failure-domain concentration: {domain}",
                summary=(
                    f"Failure domain {domain} holds {len(evidence_nodes)} critical "
                    "resources/services without cross-domain redundancy evidence."
                ),
                evidence={
                    "failure_domain": domain,
                    "node_ids": [n.id for n in evidence_nodes],
                    "node_names": [n.name for n in evidence_nodes],
                },
                data_gaps=["cross_domain_evidence_missing"],
            )
        )
    return findings


def find_cycles(graph: TwinGraph) -> list[dict]:
    """Tarjan strongly connected components over dependency edges."""
    index_counter = 0
    stack: list[str] = []
    on_stack: set[str] = set()
    indices: dict[str, int] = {}
    lowlinks: dict[str, int] = {}
    components: list[list[str]] = []

    def strongconnect(node_id: str) -> None:
        nonlocal index_counter
        indices[node_id] = lowlinks[node_id] = index_counter
        index_counter += 1
        stack.append(node_id)
        on_stack.add(node_id)
        for target in _targets(graph, node_id):
            if target not in indices:
                strongconnect(target)
                lowlinks[node_id] = min(lowlinks[node_id], lowlinks[target])
            elif target in on_stack:
                lowlinks[node_id] = min(lowlinks[node_id], indices[target])
        if lowlinks[node_id] == indices[node_id]:
            component: list[str] = []
            while True:
                member = stack.pop()
                on_stack.discard(member)
                component.append(member)
                if member == node_id:
                    break
            components.append(component)

    for node_id in sorted(graph.nodes):
        if node_id not in indices:
            strongconnect(node_id)

    findings: list[dict] = []
    for component in components:
        members = sorted(component)
        has_self_loop = any(
            edge.target == member
            for member in members
            for edge in graph.depends_on.get(member, [])
        )
        if len(members) < 2 and not has_self_loop:
            continue
        contains_critical = any(_is_critical(graph.nodes[m]) for m in members)
        condition = "critical" if contains_critical else "default"
        findings.append(
            _finding(
                finding_type="dependency_cycle",
                category="dependency",
                severity=_severity_for("dependency_cycle", condition, "low"),
                target_type="dependency_cycle",
                target_ref=",".join(members),
                title="Dependency cycle: " + ", ".join(graph.nodes[m].name for m in members),
                summary=(
                    "Dependency cycle involving "
                    + ", ".join(graph.nodes[m].name for m in members)
                ),
                evidence={
                    "node_ids": members,
                    "node_names": [graph.nodes[m].name for m in members],
                    "self_loop": len(members) == 1 and has_self_loop,
                    "contains_critical_service": contains_critical,
                },
            )
        )
    findings.sort(key=lambda f: f["target_ref"])
    return findings


def propagation_paths(
    graph: TwinGraph,
    start: str,
    *,
    max_depth: int = MAX_PROPAGATION_DEPTH,
    max_paths: int = MAX_PROPAGATION_PATHS,
) -> list[dict]:
    """Bounded simple paths from ``start`` through its dependencies.

    Each edge probability is the likelihood that a dependency failure
    propagates back to the dependent, so a path ending at ``target`` is the
    probability that a failure there cascades to ``start``.
    """
    if start not in graph.nodes:
        return []
    results: list[dict] = []

    def walk(path: list[str], probability: float) -> None:
        if len(path) > 1:
            results.append({"nodes": list(path), "probability": probability})
        if len(path) - 1 >= max_depth:
            return
        last = path[-1]
        for edge in sorted(
            graph.depends_on.get(last, []), key=lambda e: (e.source, e.target)
        ):
            nxt = edge.target
            if nxt in path or nxt not in graph.nodes:
                continue
            walk(path + [nxt], probability * float(edge.probability))

    walk([start], 1.0)
    results.sort(key=lambda item: (-item["probability"], item["nodes"]))
    return results[:max_paths]


def cascade_probability(
    graph: TwinGraph,
    start: str,
    target: str,
    *,
    max_depth: int = MAX_PROPAGATION_DEPTH,
) -> float:
    """1 - product(1 - p_path) over bounded simple paths from start to target."""
    if start not in graph.nodes or target not in graph.nodes:
        return 0.0
    paths = propagation_paths(graph, start, max_depth=max_depth, max_paths=10_000)
    relevant = [p["probability"] for p in paths if p["nodes"][-1] == target]
    if not relevant:
        return 0.0
    survival = 1.0
    for probability in relevant:
        survival *= 1.0 - probability
    return round(1.0 - survival, 6)


def graph_projection(graph: TwinGraph) -> dict:
    nodes = []
    for node_id in sorted(graph.nodes):
        node = graph.nodes[node_id]
        nodes.append(
            {
                "id": node.id,
                "node_type": node.node_type,
                "kind": _enum_value(node.kind),
                "name": node.name,
                "tier": _enum_value(node.tier),
                "criticality": node.criticality_score,
                "failure_domain": _named_domain(node),
                "attributes": dict(node.attributes or {}),
            }
        )
    edges = sorted(
        (
            {
                "source": edge.source,
                "target": edge.target,
                "dependency_type": edge.dependency_type,
                "probability": round(float(edge.probability), 4),
                "simulated": bool(edge.is_simulated),
            }
            for edge in graph.edges
        ),
        key=lambda e: (e["source"], e["target"], e["dependency_type"]),
    )
    return {"nodes": nodes, "edges": edges}


def cascade_forecast(
    graph: TwinGraph, start: str, *, max_depth: int = MAX_PROPAGATION_DEPTH
) -> dict:
    """Layered cascade forecast; respects directed edges, hop limit and terminates on cycles."""
    validate_graph(graph)
    if start not in graph.nodes:
        raise LookupError(f"Node '{start}' is not part of the digital twin.")
    return _twin_cascading_failure(
        graph, start, max_depth=min(int(max_depth), MAX_CASCADE_DEPTH)
    )


def critical_paths(graph: TwinGraph, limit: int = 5) -> list[dict]:
    validate_graph(graph)
    if not graph.nodes:
        return []
    return _twin_critical_paths(graph, limit=limit)


def blast_radius_of(
    graph: TwinGraph, start: str, *, include_simulated: bool = True
) -> dict:
    validate_graph(graph)
    if start not in graph.nodes:
        raise LookupError(f"Node '{start}' is not part of the digital twin.")
    return _twin_blast_radius(graph, start, include_simulated=include_simulated)


def graph_fingerprint(graph: TwinGraph) -> str:
    payload = json.dumps(graph_projection(graph), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def analyze_dependencies(graph: TwinGraph) -> dict:
    validate_graph(graph)
    findings: list[dict] = []
    data_gaps: list[str] = []
    if not graph.nodes:
        data_gaps.append("graph_empty")

    spof_findings, exposure = find_spofs(graph)
    unreplicated_findings, gap_findings = find_unreplicated_data_stores(graph)
    shared_findings = find_shared_dependencies(graph)
    domain_findings = find_failure_domain_concentration(graph)
    cycle_findings = find_cycles(graph)

    # Evidence gaps are added once below, deduplicated by fingerprint, so the
    # SPOF scan's replica evidence gaps must not bypass that dedup here.
    findings.extend(
        f for f in spof_findings if f["finding_type"] != "evidence_gap"
    )
    findings.extend(unreplicated_findings)
    findings.extend(shared_findings)
    findings.extend(domain_findings)
    findings.extend(cycle_findings)

    seen_gaps: set[str] = set()
    for gap in gap_findings:
        key = gap["fingerprint"]
        if key not in seen_gaps:
            seen_gaps.add(key)
            findings.append(gap)
    for finding in spof_findings:
        if finding["finding_type"] != "evidence_gap":
            continue
        key = finding["fingerprint"]
        if key not in seen_gaps:
            seen_gaps.add(key)
            findings.append(finding)

    findings.sort(key=lambda f: (f["finding_type"], f["target_type"], f["target_ref"]))
    for finding in findings:
        data_gaps.extend(finding.get("data_gaps", []))
    unique_gaps = sorted({gap for gap in data_gaps if gap})

    return {
        "engine_version": ANALYSIS_ENGINE_VERSION,
        "inputs_fingerprint": graph_fingerprint(graph),
        "findings": findings,
        "summary": {
            "nodes": len(graph.nodes),
            "edges": len(graph.edges),
            "services": len(graph.service_nodes()),
            "critical_services": sum(1 for n in graph.service_nodes() if _is_critical(n)),
            "resources": len(graph.resource_nodes()),
            "finding_count": len(findings),
            "single_point_of_failure": sum(
                1 for f in findings if f["finding_type"] == "single_point_of_failure"
            ),
            "unreplicated_data_store": sum(
                1 for f in findings if f["finding_type"] == "unreplicated_data_store"
            ),
            "shared_dependency": sum(
                1 for f in findings if f["finding_type"] == "shared_dependency"
            ),
            "failure_domain_concentration": sum(
                1 for f in findings if f["finding_type"] == "failure_domain_concentration"
            ),
            "dependency_cycle": sum(
                1 for f in findings if f["finding_type"] == "dependency_cycle"
            ),
            "evidence_gap": sum(
                1 for f in findings if f["finding_type"] == "evidence_gap"
            ),
        },
        "exposure": exposure,
        "data_gaps": unique_gaps,
        "assumptions": [
            "Service and resource edges come from the digital twin graph.",
            "Propagation probabilities are the edge probabilities computed by twin/topology.py.",
            "Missing replica metadata produces an evidence gap, never a SPOF finding.",
        ],
        "propagation_probabilities": dict(PROPAGATION_PROBABILITY),
        "max_cascade_depth": MAX_CASCADE_DEPTH,
    }
