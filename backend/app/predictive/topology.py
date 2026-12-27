"""Dependency-aware risk analysis: critical services, failure domains, cascades and topology changes."""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.intelligence import ServiceDependency
from app.models.monitoring import TelemetryTarget
from app.models.predictive import PredictiveDriftSnapshot, PredictiveRisk
from app.models.service import Service

SEVERITY_WEIGHT = {"critical": 1.0, "high": 0.75, "medium": 0.5, "low": 0.25}
TIER_WEIGHT = {"critical": 1.0, "high": 0.75, "standard": 0.5}


def _value(value) -> str:
    return str(getattr(value, "value", value))


def _transitive(graph: dict, start) -> set:
    seen: set = set()
    stack = list(graph.get(start, ()))
    while stack:
        node = stack.pop()
        if node in seen or node == start:
            continue
        seen.add(node)
        stack.extend(graph.get(node, ()))
    return seen


def _depth(graph: dict, node, memo: dict, visiting: set) -> int:
    if node in memo:
        return memo[node]
    if node in visiting:
        return 0
    visiting.add(node)
    best = 0
    for child in graph.get(node, ()):
        best = max(best, 1 + _depth(graph, child, memo, visiting))
    visiting.discard(node)
    memo[node] = best
    return best


def analyze_topology(db: Session, *, persist_changes: bool = True) -> dict:
    """Combine dependency structure with open predictive risks to prioritise what matters most."""
    services = list(db.scalars(select(Service)))
    dependencies = list(db.scalars(select(ServiceDependency)))
    targets = list(db.scalars(select(TelemetryTarget)))
    target_by_id = {target.id: target for target in targets}
    open_risks = list(db.scalars(select(PredictiveRisk).where(PredictiveRisk.status == "open")))

    depends_on: dict = defaultdict(set)  # service -> services it depends on
    dependents: dict = defaultdict(set)  # service -> services that depend on it
    for edge in dependencies:
        depends_on[str(edge.service_id)].add(str(edge.depends_on_service_id))
        dependents[str(edge.depends_on_service_id)].add(str(edge.service_id))

    risks_by_service: dict[str, list[PredictiveRisk]] = defaultdict(list)
    risks_by_target: dict[str, list[PredictiveRisk]] = defaultdict(list)
    for risk in open_risks:
        if risk.service_id is not None:
            risks_by_service[str(risk.service_id)].append(risk)
        if risk.target_id is not None:
            risks_by_target[str(risk.target_id)].append(risk)

    depth_memo: dict = {}
    service_nodes = []
    for service in services:
        sid = str(service.id)
        impact = _transitive(dependents, sid)
        upstream = _transitive(depends_on, sid)
        tier = _value(service.tier)
        tier_weight = TIER_WEIGHT.get(tier, 0.5)
        target = target_by_id.get(service.telemetry_target_id) if service.telemetry_target_id else None
        direct_risks = list(risks_by_service.get(sid, []))
        inherited_risks = list(risks_by_target.get(str(service.telemetry_target_id), [])) if service.telemetry_target_id else []
        all_risks = direct_risks + inherited_risks
        max_severity = max((SEVERITY_WEIGHT.get(r.severity, 0.0) for r in all_risks), default=0.0)
        criticality = round(
            tier_weight * 0.5
            + min(len(impact), 10) / 10.0 * 0.5
            + max_severity * 0.25,
            3,
        )
        level = "critical" if criticality >= 0.9 else "high" if criticality >= 0.65 else "medium" if criticality >= 0.4 else "low"
        service_nodes.append(
            {
                "id": sid,
                "name": service.name,
                "tier": tier,
                "status": _value(service.status),
                "target_id": str(target.id) if target else None,
                "target_name": target.name if target else None,
                "depends_on": sorted(depends_on.get(sid, ())),
                "dependents": sorted(impact),
                "upstream": sorted(upstream),
                "dependency_depth": _depth(depends_on, sid, depth_memo, set()),
                "open_risk_count": len(all_risks),
                "max_risk_severity": max((r.severity for r in all_risks), key=lambda s: SEVERITY_WEIGHT.get(s, 0.0), default=None),
                "criticality": criticality,
                "criticality_level": level,
            }
        )
    service_nodes.sort(key=lambda item: (-item["criticality"], item["name"]))

    # Shared failure domains: targets attached to more than one service, or with open risks affecting several services.
    services_by_target: dict[str, list[Service]] = defaultdict(list)
    for service in services:
        if service.telemetry_target_id is not None:
            services_by_target[str(service.telemetry_target_id)].append(service)
    shared_domains = []
    for target_id, attached in services_by_target.items():
        affected: set[str] = set()
        for service in attached:
            affected.add(str(service.id))
            affected |= _transitive(dependents, str(service.id))
        target_risks = risks_by_target.get(target_id, [])
        if len(attached) < 2 and not target_risks:
            continue
        target = target_by_id.get(attached[0].telemetry_target_id) or next(
            (t for t in targets if str(t.id) == target_id), None
        )
        shared_domains.append(
            {
                "target_id": target_id,
                "target_name": target.name if target else target_id,
                "direct_services": [service.name for service in attached],
                "affected_services": sorted(affected),
                "impacted_service_count": len(affected),
                "open_risks": [
                    {"id": str(r.id), "risk_type": r.risk_type, "severity": r.severity, "probability": r.probability}
                    for r in target_risks
                ],
                "risk_level": "high" if target_risks and len(affected) >= 2 else "medium" if target_risks else "low",
            }
        )
    shared_domains.sort(key=lambda item: (-item["impacted_service_count"], item["target_name"]))

    # Cascading risk: a predicted failure on a service or its target propagates to dependents.
    cascades = []
    for service in services:
        sid = str(service.id)
        risks = list(risks_by_service.get(sid, [])) + list(
            risks_by_target.get(str(service.telemetry_target_id), []) if service.telemetry_target_id else []
        )
        if not risks:
            continue
        blast = _transitive(dependents, sid)
        worst = max(risks, key=lambda r: (SEVERITY_WEIGHT.get(r.severity, 0.0), r.probability))
        score = round(
            SEVERITY_WEIGHT.get(worst.severity, 0.0) * worst.probability * (1 + min(len(blast), 10) / 10.0), 3
        )
        cascades.append(
            {
                "source_service_id": sid,
                "source_service": service.name,
                "target_id": str(service.telemetry_target_id) if service.telemetry_target_id else None,
                "risk_type": worst.risk_type,
                "severity": worst.severity,
                "probability": worst.probability,
                "blast_radius_services": sorted(blast),
                "blast_radius_count": len(blast),
                "cascade_score": score,
                "advisory": True,
            }
        )
    cascades.sort(key=lambda item: (-item["cascade_score"], item["source_service"]))

    names = {str(service.id): service.name for service in services}
    edges = sorted(f"{names[str(e.service_id)]}->{names[str(e.depends_on_service_id)]}" for e in dependencies)
    changes = detect_topology_changes(db, edges) if persist_changes else {"added": [], "removed": [], "changed": False, "baseline_available": False}
    return {
        "services": service_nodes,
        "shared_failure_domains": shared_domains,
        "cascading_risks": cascades,
        "topology_changes": changes,
        "summary": {
            "service_count": len(services),
            "dependency_count": len(dependencies),
            "critical_services": sum(1 for node in service_nodes if node["criticality_level"] == "critical"),
            "shared_failure_domains": len(shared_domains),
            "cascading_risks": len(cascades),
            "edges": edges,
        },
        "advisory": True,
    }


def detect_topology_changes(db: Session, edges: list[str]) -> dict:
    previous = db.scalar(
        select(PredictiveDriftSnapshot)
        .where(PredictiveDriftSnapshot.scope == "topology")
        .order_by(PredictiveDriftSnapshot.created_at.desc())
        .limit(1)
    )
    previous_edges = set((previous.details or {}).get("edges", [])) if previous is not None else None
    snapshot = PredictiveDriftSnapshot(
        scope="topology",
        metric="service_dependencies",
        psi=0.0,
        mean_shift_sigma=0.0,
        status="stable",
        details={"edges": edges},
    )
    db.add(snapshot)
    if previous_edges is None:
        return {"added": [], "removed": [], "changed": False, "baseline_available": False}
    added = sorted(set(edges) - previous_edges)
    removed = sorted(previous_edges - set(edges))
    if not added and not removed:
        return {"added": [], "removed": [], "changed": False, "baseline_available": True}
    snapshot.status = "topology_changed"
    snapshot.details = {"edges": edges, "added": added, "removed": removed}
    return {"added": added, "removed": removed, "changed": True, "baseline_available": True}
