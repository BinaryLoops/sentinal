"""Sandbox infrastructure simulation: fault injection, propagation, what-if analysis.

The simulator works on an in-memory copy of ``TwinGraph``. It has no reference to execution
adapters, never opens a network connection and never writes telemetry, alerts, incidents or
remediation runs. Every result is marked ``simulated: true`` and ``mode: "sandbox"``.
"""

from __future__ import annotations

import random
from collections import deque
from dataclasses import dataclass, field

from app.twin.topology import (
    ASSUMPTIONS as TOPOLOGY_ASSUMPTIONS,
    TwinGraph,
    TwinNode,
    blast_radius,
    resolve_target,
    shared_dependencies,
)

TICK_SECONDS = 60

DISCLAIMER = (
    "Estimate produced by the SENTINEL simulation lab. No real infrastructure was contacted "
    "or changed; outcomes depend on the modelling assumptions listed."
)

FAULT_CATALOG: list[dict] = [
    {
        "kind": "cpu_saturation",
        "label": "CPU saturation",
        "target_types": ["resource"],
        "description": "Drives a host/container CPU utilisation to the requested level.",
        "defaults": {"intensity": 95, "duration_ticks": 3},
    },
    {
        "kind": "memory_pressure",
        "label": "Memory pressure",
        "target_types": ["resource"],
        "description": "Raises memory utilisation; severe pressure can take the resource down.",
        "defaults": {"intensity": 95, "duration_ticks": 3},
    },
    {
        "kind": "disk_exhaustion",
        "label": "Disk exhaustion",
        "target_types": ["resource"],
        "description": "Fills a storage/host disk towards 100%.",
        "defaults": {"intensity": 99, "duration_ticks": 4},
    },
    {
        "kind": "network_latency",
        "label": "Network latency",
        "target_types": ["resource"],
        "description": "Injects added latency on a network or host interface.",
        "defaults": {"latency_ms": 800, "duration_ticks": 3},
    },
    {
        "kind": "packet_loss",
        "label": "Packet loss",
        "target_types": ["resource"],
        "description": "Injects packet loss on a network resource.",
        "defaults": {"loss_percent": 15, "duration_ticks": 3},
    },
    {
        "kind": "app_crash",
        "label": "Application crash",
        "target_types": ["service", "resource"],
        "description": "Takes a service or container down immediately.",
        "defaults": {"duration_ticks": 3},
    },
    {
        "kind": "database_unavailable",
        "label": "Database unavailable",
        "target_types": ["resource"],
        "description": "Makes a database resource unavailable; dependents degrade or fail.",
        "defaults": {"duration_ticks": 4},
    },
    {
        "kind": "dependency_failure",
        "label": "Dependency failure",
        "target_types": ["service", "resource", "failure_domain"],
        "description": "Fails a service, resource or every resource in a failure domain.",
        "defaults": {"duration_ticks": 4},
    },
    {
        "kind": "cascading_degradation",
        "label": "Cascading degradation",
        "target_types": ["service", "resource", "failure_domain"],
        "description": "Degrades a target and amplifies downstream propagation.",
        "defaults": {"amplification": 1.25, "duration_ticks": 4},
    },
    {
        "kind": "workload_growth",
        "label": "Workload growth",
        "target_types": ["resource", "service"],
        "description": "Raises workload utilisation by a percentage to stress capacity.",
        "defaults": {"growth_percent": 50, "duration_ticks": 4},
    },
]

FAULT_KINDS = {item["kind"]: item for item in FAULT_CATALOG}

WHAT_IF_TEMPLATES: list[dict] = [
    {
        "key": "database_outage",
        "label": "Database outage",
        "question": "What happens if the primary database becomes unavailable?",
        "fault_kind": "database_unavailable",
        "target_type": "resource",
        "target_kind": "database",
        "parameters": {},
    },
    {
        "key": "host_failure",
        "label": "Host failure",
        "question": "What happens if a host fails?",
        "fault_kind": "dependency_failure",
        "target_type": "resource",
        "target_kind": "host",
        "parameters": {},
    },
    {
        "key": "critical_service_failure",
        "label": "Critical service failure",
        "question": "What happens if the most critical service fails?",
        "fault_kind": "dependency_failure",
        "target_type": "service",
        "target_kind": "service",
        "parameters": {},
    },
    {
        "key": "shared_dependency_outage",
        "label": "Shared dependency outage",
        "question": "What is the impact of losing our most shared dependency?",
        "fault_kind": "dependency_failure",
        "target_type": "resource",
        "target_kind": "shared",
        "parameters": {},
    },
    {
        "key": "network_degradation",
        "label": "Network degradation",
        "question": "What happens if the network slows down to 800 ms latency?",
        "fault_kind": "network_latency",
        "target_type": "resource",
        "target_kind": "network",
        "parameters": {"latency_ms": 800},
    },
    {
        "key": "traffic_growth",
        "label": "Traffic growth (+50%)",
        "question": "What happens if workload grows by 50%?",
        "fault_kind": "workload_growth",
        "target_type": "resource",
        "target_kind": "highest_utilization",
        "parameters": {"growth_percent": 50},
    },
    {
        "key": "cascading_failure",
        "label": "Cascading degradation",
        "question": "How far can a degradation cascade through our services?",
        "fault_kind": "cascading_degradation",
        "target_type": "service",
        "target_kind": "critical",
        "parameters": {"amplification": 1.25},
    },
    {
        "key": "custom",
        "label": "Custom scenario",
        "question": "What happens if a chosen fault hits a chosen component?",
        "fault_kind": None,
        "target_type": None,
        "target_kind": None,
        "parameters": {},
    },
]

RECOVERY_TICKS: dict[str, int] = {
    "cpu_saturation": 3,
    "memory_pressure": 4,
    "disk_exhaustion": 8,
    "network_latency": 2,
    "packet_loss": 1,
    "app_crash": 2,
    "database_unavailable": 10,
    "dependency_failure": 5,
    "cascading_degradation": 8,
    "workload_growth": 6,
}

SEVERITY_FACTOR = {"down": 1.0, "degraded": 0.6, "healthy": 0.0}
STATE_AVAILABILITY = {"down": 0.0, "degraded": 60.0, "healthy": 100.0}

SIMULATION_ASSUMPTIONS: tuple[str, ...] = (
    "Simulations run on an in-memory copy of the twin; no adapters, cloud APIs or hosts are called.",
    "Simulation ticks represent 60 seconds; degradation propagates one dependency hop per tick.",
    "A dependent becomes degraded when an upstream failure propagates; hard dependencies "
    "(hosting, data_store) can take it down.",
    "Partial propagation is sampled with a seeded pseudo-random generator; the same seed "
    "reproduces the same result.",
    "Recovery ticks are modelled estimates after the fault clears, not measured remediation times.",
)


@dataclass
class NodeState:
    node_id: str
    state: str = "healthy"
    utilization: float | None = None
    latency_ms: float = 20.0
    packet_loss: float = 0.0
    hop: int = 0
    probability: float = 1.0
    path: list[str] = field(default_factory=list)
    reason: str = ""
    availability: float = 100.0

    def to_dict(self, graph: TwinGraph) -> dict:
        node = graph.nodes.get(self.node_id)
        return {
            "node_id": self.node_id,
            "name": node.name if node else self.node_id,
            "type": node.node_type if node else "unknown",
            "kind": node.kind if node else "unknown",
            "tier": node.tier if node else None,
            "simulated": node.is_simulated if node else False,
            "state": self.state,
            "hop": self.hop,
            "propagation_probability": round(self.probability, 3),
            "path": self.path,
            "path_names": [graph.nodes[p].name if p in graph.nodes else p for p in self.path],
            "reason": self.reason,
            "utilization": round(self.utilization, 2) if self.utilization is not None else None,
            "latency_ms": round(self.latency_ms, 1),
            "packet_loss_percent": round(self.packet_loss, 1),
            "availability_percent": round(self.availability, 1),
        }


def _base_utilization(node: TwinNode) -> float:
    if node.current_utilization is not None:
        return float(node.current_utilization)
    if node.baseline_utilization is not None:
        return float(node.baseline_utilization)
    return 35.0


def _initial_states(graph: TwinGraph) -> dict[str, NodeState]:
    states: dict[str, NodeState] = {}
    for node in graph.nodes.values():
        util = _base_utilization(node) if node.node_type == "resource" else None
        states[node.id] = NodeState(node_id=node.id, utilization=util)
    return states


def _resolve_roots(graph: TwinGraph, target_type: str, target_id: str | None) -> tuple[list[str], str]:
    if target_type == "failure_domain":
        domain = str(target_id).lower()
        roots = sorted(
            node.id
            for node in graph.resource_nodes()
            if (node.failure_domain or "").lower() == domain
        )
        if not roots:
            raise LookupError(f"Failure domain '{target_id}' has no resources in the digital twin.")
        return roots, str(target_id)
    if not target_id:
        raise ValueError("A target is required for this scenario.")
    node_id = resolve_target(graph, target_type, target_id)
    return [node_id], graph.nodes[node_id].name


def _fault_defaults(fault_kind: str) -> dict:
    entry = FAULT_KINDS.get(fault_kind)
    return dict(entry["defaults"]) if entry else {}


def _apply_fault(
    graph: TwinGraph,
    states: dict[str, NodeState],
    roots: list[str],
    fault_kind: str,
    params: dict,
) -> list[dict]:
    events: list[dict] = []
    rng = random.Random(int(params.get("seed", 0)))  # only for tiny jitter on severity

    for root_id in roots:
        node = graph.nodes[root_id]
        state = states[root_id]
        current = state.utilization if state.utilization is not None else _base_utilization(node)
        reason = ""
        new_state = "healthy"
        if fault_kind == "cpu_saturation":
            intensity = float(params.get("intensity", 95))
            state.utilization = max(current, min(100.0, intensity))
            new_state = "down" if intensity >= 100 else "degraded" if intensity >= 90 else "healthy"
            reason = f"Simulated CPU saturation at {intensity:g}%"
        elif fault_kind == "memory_pressure":
            intensity = float(params.get("intensity", 95))
            state.utilization = max(current, min(100.0, intensity))
            new_state = "down" if intensity >= 97 else "degraded" if intensity >= 90 else "healthy"
            reason = f"Simulated memory pressure at {intensity:g}%"
        elif fault_kind == "disk_exhaustion":
            intensity = float(params.get("intensity", 99))
            state.utilization = max(current, min(100.0, intensity))
            new_state = "down" if intensity >= 100 else "degraded" if intensity >= 95 else "healthy"
            reason = f"Simulated disk usage at {intensity:g}%"
        elif fault_kind == "network_latency":
            latency = float(params.get("latency_ms", 800))
            state.latency_ms = max(state.latency_ms, latency)
            new_state = "down" if latency >= 5000 else "degraded" if latency >= 500 else "healthy"
            reason = f"Simulated network latency {latency:g} ms"
        elif fault_kind == "packet_loss":
            loss = float(params.get("loss_percent", 15))
            state.packet_loss = max(state.packet_loss, min(100.0, loss))
            new_state = "down" if loss >= 40 else "degraded" if loss >= 5 else "healthy"
            reason = f"Simulated packet loss {loss:g}%"
        elif fault_kind == "app_crash":
            new_state = "down"
            reason = "Simulated application crash"
        elif fault_kind == "database_unavailable":
            new_state = "down"
            reason = "Simulated database unavailability"
        elif fault_kind == "dependency_failure":
            new_state = "down"
            reason = "Simulated dependency failure"
        elif fault_kind == "cascading_degradation":
            new_state = "degraded"
            reason = (
                f"Simulated cascading degradation (amplification x{float(params.get('amplification', 1.25)):g})"
            )
        elif fault_kind == "workload_growth":
            growth = float(params.get("growth_percent", 50))
            state.utilization = round(min(150.0, current * (1.0 + growth / 100.0)), 2)
            new_state = "down" if state.utilization >= 100 else "degraded" if state.utilization >= 90 else "healthy"
            reason = f"Simulated workload growth +{growth:g}% (utilisation {state.utilization:g}%)"
        else:
            raise ValueError(
                f"Unknown fault kind '{fault_kind}'. Known kinds: {', '.join(sorted(FAULT_KINDS))}."
            )
        state.state = new_state
        state.hop = 0
        state.probability = 1.0
        state.path = [root_id]
        state.reason = reason
        state.availability = STATE_AVAILABILITY[new_state]
        events.append(
            {
                "node_id": root_id,
                "name": node.name,
                "event": "fault_injected",
                "state": new_state,
                "reason": reason,
            }
        )
    return events


def _propagate(
    graph: TwinGraph,
    states: dict[str, NodeState],
    roots: list[str],
    fault_kind: str,
    params: dict,
) -> None:
    rng = random.Random(int(params.get("seed", 42)))
    amplification = 1.0
    if fault_kind == "cascading_degradation":
        amplification = float(params.get("amplification", 1.25))
    visited: set[str] = set(roots)
    queue: deque[str] = deque(sorted(roots))
    while queue:
        current_id = queue.popleft()
        current = states[current_id]
        if current.state == "healthy":
            continue
        edges = sorted(graph.dependents.get(current_id, []), key=lambda e: (-e.probability, e.source))
        for edge in edges:
            nxt = edge.source
            if nxt in visited or nxt not in graph.nodes:
                continue
            base_p = edge.probability
            if fault_kind == "network_latency":
                latency_factor = min(1.0, current.latency_ms / 500.0) if current.latency_ms else 1.0
                base_p = base_p * latency_factor
            elif fault_kind == "packet_loss":
                loss_factor = min(1.0, current.packet_loss / 5.0) if current.packet_loss else 1.0
                base_p = base_p * loss_factor
            elif fault_kind in ("cpu_saturation", "memory_pressure"):
                stress = current.utilization or 90.0
                base_p = base_p * max(0.0, min(1.0, stress / 90.0))
            effective = max(0.0, min(1.0, base_p * amplification))
            roll = rng.random()
            if roll < effective:
                visited.add(nxt)
                cumulative = round(current.probability * edge.probability, 4)
                next_state = "down" if edge.probability >= 0.99 else "degraded"
                child = states[nxt]
                child.state = next_state
                child.hop = current.hop + 1
                child.probability = cumulative
                child.path = current.path + [nxt]
                child.reason = (
                    f"{next_state.capitalize()} because {graph.nodes[current_id].name} "
                    f"({edge.dependency_type}) is {current.state}"
                )
                child.availability = STATE_AVAILABILITY[next_state]
                if fault_kind in ("cpu_saturation", "memory_pressure", "disk_exhaustion", "workload_growth"):
                    if child.utilization is not None:
                        child.utilization = min(100.0, max(child.utilization, current.utilization or 90.0))
                queue.append(nxt)


def candidate_root_causes(graph: TwinGraph, affected: dict[str, NodeState]) -> list[dict]:
    """Rank likely causes among affected nodes: sources first, then reach and criticality."""
    affected_ids = set(affected)
    candidates = []
    for node_id, state in affected.items():
        if state.state == "healthy" or node_id not in graph.nodes:
            continue
        node = graph.nodes[node_id]
        affected_dependents = sum(
            1
            for edge in graph.dependents.get(node_id, [])
            if edge.source in affected_ids and affected[edge.source].state != "healthy"
        )
        affected_dependencies = sum(
            1
            for edge in graph.depends_on.get(node_id, [])
            if edge.target in affected_ids and affected[edge.target].state != "healthy"
        )
        direct = 1.0 if affected_dependencies == 0 else 0.0
        score = round(
            direct * 100.0
            + affected_dependents * 20.0
            + node.criticality_score * 5.0
            - state.hop * 5.0,
            2,
        )
        candidates.append(
            {
                "node_id": node_id,
                "name": node.name,
                "type": node.node_type,
                "score": score,
                "affected_dependents": affected_dependents,
                "affected_dependencies": affected_dependencies,
                "hop": state.hop,
                "is_source": affected_dependencies == 0,
            }
        )
    return sorted(candidates, key=lambda item: (-item["score"], item["name"]))


def _impact(graph: TwinGraph, states: dict[str, NodeState]) -> dict:
    affected = {nid: s for nid, s in states.items() if s.state != "healthy"}
    weighted = 0.0
    total_weight = 0.0
    availability_weighted = 0.0
    for node in graph.nodes.values():
        state = states[node.id]
        if node.node_type == "service":
            weight = node.criticality_score
            total_weight += weight
            availability_weighted += STATE_AVAILABILITY[state.state] * weight
        if state.state != "healthy":
            weighted += node.criticality_score * SEVERITY_FACTOR[state.state] * state.probability
    score = int(round(min(100.0, 12.0 * weighted)))
    if score >= 70:
        severity = "critical"
    elif score >= 40:
        severity = "high"
    elif score >= 20:
        severity = "medium"
    elif score > 0:
        severity = "low"
    else:
        severity = "none"
    affected_services = [states[n.id] for n in graph.service_nodes() if states[n.id].state != "healthy"]
    affected_resources = [states[n.id] for n in graph.resource_nodes() if states[n.id].state != "healthy"]
    return {
        "score": score,
        "severity": severity,
        "affected_services": len(affected_services),
        "affected_resources": len(affected_resources),
        "services_down": sum(1 for s in affected_services if s.state == "down"),
        "services_degraded": sum(1 for s in affected_services if s.state == "degraded"),
        "critical_services_affected": sum(1 for s in affected_services if graph.nodes[s.node_id].tier == "critical"),
        "availability_estimate_percent": round(
            availability_weighted / total_weight if total_weight else 100.0, 2
        ),
    }


def _recovery_plan(
    graph: TwinGraph,
    states: dict[str, NodeState],
    fault_kind: str,
    params: dict,
    duration_ticks: int,
) -> dict:
    affected = [s for s in states.values() if s.state != "healthy"]
    base_recovery = RECOVERY_TICKS.get(fault_kind, 4)
    max_hop = max((s.hop for s in affected), default=0)
    recovery_ticks = base_recovery if affected else 0
    resolve_tick = (duration_ticks + recovery_ticks + max_hop) if affected else 0
    sequence = []
    for state in sorted(affected, key=lambda s: (s.hop, s.node_id)):
        node = graph.nodes[state.node_id]
        sequence.append(
            {
                "node_id": state.node_id,
                "name": node.name,
                "state": state.state,
                "expected_recovery_tick": duration_ticks + recovery_ticks + state.hop,
                "expected_recovery_minute": (duration_ticks + recovery_ticks + state.hop),
            }
        )
    verification_checks = []
    if affected:
        verification_checks = [
            {
                "check": f"target {graph.nodes[affected[0].node_id].name} health returns to healthy",
                "expected_by_minute": duration_ticks + recovery_ticks,
            },
            {
                "check": "all dependent services clear degraded/down state",
                "expected_by_minute": resolve_tick,
            },
            {
                "check": "no new propagation after recovery window",
                "window_minutes": resolve_tick + 2,
            },
        ]
    return {
        "fault_duration_minutes": duration_ticks,
        "recovery_minutes_after_clear": recovery_ticks,
        "time_to_resolve_minutes": resolve_tick,
        "time_to_resolve_seconds": resolve_tick * TICK_SECONDS,
        "max_hop": max_hop,
        "sequence": sequence,
        "verification_checks": verification_checks,
    }


def _timeline(
    graph: TwinGraph,
    states: dict[str, NodeState],
    roots: list[str],
    injection_events: list[dict],
    duration_ticks: int,
    recovery: dict,
) -> list[dict]:
    timeline: list[dict] = [
        {
            "tick": 0,
            "minute": 0,
            "label": "fault_injected",
            "events": injection_events,
        }
    ]
    affected = [s for s in states.values() if s.state != "healthy"]
    by_tick: dict[int, list[dict]] = {}
    for state in affected:
        node = graph.nodes[state.node_id]
        tick = state.hop + 1 if state.node_id not in roots else 1
        by_tick.setdefault(tick, []).append(
            {
                "node_id": state.node_id,
                "name": node.name,
                "event": "degraded" if state.state == "degraded" else "down",
                "hop": state.hop,
                "propagation_probability": round(state.probability, 3),
                "reason": state.reason,
            }
        )
    for tick, events in sorted(by_tick.items()):
        timeline.append(
            {
                "tick": tick,
                "minute": tick,
                "label": "impact" if tick == 1 else "propagation",
                "events": sorted(events, key=lambda e: e["node_id"]),
            }
        )
    if affected:
        timeline.append(
            {
                "tick": duration_ticks,
                "minute": duration_ticks,
                "label": "fault_cleared",
                "events": [{"event": "fault_cleared", "nodes": sorted(roots)}],
            }
        )
        for item in recovery["sequence"]:
            timeline.append(
                {
                    "tick": item["expected_recovery_tick"],
                    "minute": item["expected_recovery_minute"],
                    "label": "recovery_estimate",
                    "events": [
                        {
                            "node_id": item["node_id"],
                            "name": item["name"],
                            "event": "expected_healthy",
                        }
                    ],
                }
            )
        timeline = _merge_timeline(timeline)
    return timeline


def _merge_timeline(entries: list[dict]) -> list[dict]:
    merged: dict[tuple[int, str], dict] = {}
    order: list[tuple[int, str]] = []
    for entry in entries:
        key = (entry["tick"], entry["label"])
        if key not in merged:
            merged[key] = {
                "tick": entry["tick"],
                "minute": entry["minute"],
                "label": entry["label"],
                "events": [],
            }
            order.append(key)
        merged[key]["events"].extend(entry["events"])
    return [merged[key] for key in sorted(order, key=lambda k: (k[0], ["fault_injected", "impact", "propagation", "fault_cleared", "recovery_estimate"].index(k[1]) if k[1] in ["fault_injected", "impact", "propagation", "fault_cleared", "recovery_estimate"] else 9))]


def run_fault_simulation(
    graph: TwinGraph,
    fault_kind: str,
    target_type: str = "resource",
    target_id: str | None = None,
    parameters: dict | None = None,
    seed: int = 42,
) -> dict:
    """Run a deterministic sandbox fault simulation and return a JSON-serialisable report."""
    if fault_kind not in FAULT_KINDS:
        raise ValueError(
            f"Unknown fault kind '{fault_kind}'. Known kinds: {', '.join(sorted(FAULT_KINDS))}."
        )
    catalog_entry = FAULT_KINDS[fault_kind]
    if target_type not in catalog_entry["target_types"]:
        raise ValueError(
            f"Fault kind '{fault_kind}' supports targets of type {', '.join(catalog_entry['target_types'])}."
        )
    params = _fault_defaults(fault_kind)
    params.update(parameters or {})
    params["seed"] = seed
    roots, target_label = _resolve_roots(graph, target_type, target_id)
    states = _initial_states(graph)
    injection_events = _apply_fault(graph, states, roots, fault_kind, params)
    _propagate(graph, states, roots, fault_kind, params)

    affected = {nid: s for nid, s in states.items() if s.state != "healthy"}
    impact = _impact(graph, states)
    duration_ticks = max(1, int(params.get("duration_ticks", 3)))
    recovery = _recovery_plan(graph, states, fault_kind, params, duration_ticks)
    candidates = candidate_root_causes(graph, affected)
    bottlenecks = sorted(
        [
            {
                "node_id": s.node_id,
                "name": graph.nodes[s.node_id].name,
                "utilization": round(s.utilization, 2) if s.utilization is not None else None,
                "state": s.state,
            }
            for s in affected.values()
            if s.utilization is not None and s.utilization >= 80
        ],
        key=lambda item: -(item["utilization"] or 0),
    )
    layers: dict[int, list[dict]] = {}
    for s in affected.values():
        layers.setdefault(s.hop, []).append(s.to_dict(graph))
    timeline = _timeline(graph, states, roots, injection_events, duration_ticks, recovery)
    top_node = graph.nodes[candidates[0]["node_id"]] if candidates else graph.nodes[roots[0]]
    summary = (
        f"Simulated {catalog_entry['label'].lower()} on {target_label}: "
        f"{impact['affected_services']} service(s) affected "
        f"({impact['services_down']} down, {impact['services_degraded']} degraded), "
        f"impact score {impact['score']} ({impact['severity']}), estimated recovery in "
        f"{recovery['time_to_resolve_minutes']} min. Sandbox only - no production infrastructure was touched."
    )
    assumptions = list(SIMULATION_ASSUMPTIONS) + [
        f"Fault parameters: {', '.join(f'{k}={v}' for k, v in sorted(params.items()) if k != 'seed')}.",
        f"Recovery estimate uses {RECOVERY_TICKS.get(fault_kind, 4)} minutes after the fault clears.",
    ]
    return {
        "simulated": True,
        "mode": "sandbox",
        "isolation": "in_memory_copy",
        "touches_production": False,
        "disclaimer": DISCLAIMER,
        "scenario": {
            "fault_kind": fault_kind,
            "label": catalog_entry["label"],
            "target_type": target_type,
            "target_id": target_id,
            "target_name": target_label,
            "parameters": {k: v for k, v in params.items() if k != "seed"},
            "seed": seed,
        },
        "target": graph.nodes[roots[0]].to_dict(),
        "targets": [graph.nodes[r].to_dict() for r in roots],
        "injection": {"events": injection_events},
        "timeline": timeline,
        "affected_services": [
            states[n.id].to_dict(graph) for n in graph.service_nodes() if states[n.id].state != "healthy"
        ],
        "affected_resources": [
            states[n.id].to_dict(graph) for n in graph.resource_nodes() if states[n.id].state != "healthy"
        ],
        "affected_node_ids": sorted(affected),
        "propagation": {
            "layers": [
                {"hop": hop, "nodes": sorted(nodes, key=lambda n: n["node_id"])}
                for hop, nodes in sorted(layers.items())
            ],
            "paths": [
                {
                    "node_id": s.node_id,
                    "name": graph.nodes[s.node_id].name,
                    "state": s.state,
                    "hop": s.hop,
                    "probability": round(s.probability, 3),
                    "path_names": [graph.nodes[p].name if p in graph.nodes else p for p in s.path],
                }
                for s in sorted(affected.values(), key=lambda item: (item.hop, item.node_id))
            ],
        },
        "root_cause": top_node.to_dict(),
        "suspected_root_causes": candidates,
        "bottlenecks": bottlenecks,
        "recovery": recovery,
        "impact": impact,
        "summary": summary,
        "assumptions": assumptions,
        "topology_assumptions": list(TOPOLOGY_ASSUMPTIONS),
        "uncertainty": "medium",
    }


def resolve_what_if(
    graph: TwinGraph,
    template: str | None,
    fault_kind: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    parameters: dict | None = None,
) -> dict:
    """Resolve a what-if template into a concrete scenario definition."""
    params = dict(parameters or {})
    if not template or template == "custom":
        if not fault_kind:
            raise ValueError("Provide a template or a fault_kind for a custom what-if scenario.")
        if fault_kind == "dependency_failure" and target_type == "failure_domain":
            resolved_type = "failure_domain"
        else:
            resolved_type = target_type or "resource"
        return {
            "template": template or "custom",
            "fault_kind": fault_kind,
            "target_type": resolved_type,
            "target_id": target_id,
            "parameters": params,
            "question": f"What happens if {FAULT_KINDS.get(fault_kind, {}).get('label', fault_kind).lower()} hits {target_id or 'the twin'}?",
        }
    template_def = next((t for t in WHAT_IF_TEMPLATES if t["key"] == template), None)
    if template_def is None:
        raise ValueError(
            f"Unknown what-if template '{template}'. Available: {', '.join(t['key'] for t in WHAT_IF_TEMPLATES)}."
        )
    merged_params = dict(template_def["parameters"])
    merged_params.update(params)
    chosen_type = target_type or template_def["target_type"]
    chosen_id = target_id
    if not chosen_id:
        target_kind = template_def["target_kind"]
        if target_kind in ("database", "network"):
            candidates = [n for n in graph.resource_nodes() if n.kind == target_kind]
        elif target_kind == "host":
            candidates = [n for n in graph.resource_nodes() if n.kind == "host"]
        elif target_kind == "highest_utilization":
            resources = graph.resource_nodes()
            candidates = sorted(resources, key=lambda n: -_base_utilization(n))[:1]
        elif target_kind == "shared":
            shared = shared_dependencies(graph)
            candidates = [graph.nodes[s["node_id"]] for s in shared if s["node_id"] in graph.nodes][:1]
        elif target_kind in ("critical", "service"):
            services = graph.service_nodes()
            candidates = sorted(
                services,
                key=lambda n: (-len(graph.dependents.get(n.id, [])), -n.criticality_score, n.name),
            )[:1]
        else:
            candidates = []
            for n in sorted(graph.resource_nodes(), key=lambda n: (-n.criticality_score, n.name)):
                if n.kind in ("host", "database", "storage", "network", "cloud_resource"):
                    candidates.append(n)
            candidates = candidates[:1]
            chosen_type = "resource"
        if not candidates:
            raise LookupError(
                f"No {target_kind.replace('_', ' ')} target is modelled in the digital twin for template '{template}'. "
                "Add a twin resource or pass target_id."
            )
        chosen_id = candidates[0].id
        if template_def["target_kind"] == "service" and candidates[0].node_type == "resource":
            chosen_type = "resource"
    return {
        "template": template,
        "fault_kind": template_def["fault_kind"],
        "target_type": target_type or template_def["target_type"],
        "target_id": chosen_id,
        "parameters": merged_params,
        "question": template_def["question"],
    }


def capacity_stress_projection(graph: TwinGraph, growth_percent: float, horizon_days: int = 30) -> list[dict]:
    """Simple model-based utilisation projection without telemetry (used for what-if only)."""
    projections = []
    for node in graph.resource_nodes():
        base = _base_utilization(node)
        projected = round(min(200.0, base * (1.0 + growth_percent / 100.0)), 2)
        headroom = round(max(0.0, 100.0 - projected), 2)
        if projected >= 95:
            status = "critical"
        elif projected >= 90:
            status = "bottleneck"
        elif projected >= 80:
            status = "watch"
        else:
            status = "healthy"
        projections.append(
            {
                "node_id": node.id,
                "name": node.name,
                "kind": node.kind,
                "current_utilization": round(base, 2),
                "projected_utilization": projected,
                "headroom_percent": headroom,
                "status": status,
            }
        )
    return sorted(projections, key=lambda item: (-item["projected_utilization"], item["name"]))


def evaluate_blast_radius_accuracy(graph: TwinGraph, start: str, actual_ids: set[str]) -> dict:
    predicted = blast_radius(graph, start, include_simulated=True)
    predicted_ids = set(predicted["affected_node_ids"])
    actual_ids = {i for i in actual_ids if i != start}
    predicted_ids.discard(start)
    tp = len(predicted_ids & actual_ids)
    fp = len(predicted_ids - actual_ids)
    fn = len(actual_ids - predicted_ids)
    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(2 * precision * recall / (precision + recall), 4) if (precision + recall) else 0.0,
        "accuracy": round(tp / max(1, len(predicted_ids | actual_ids)), 4),
        "predicted": sorted(predicted_ids),
        "actual": sorted(actual_ids),
        "true_positives": tp,
        "false_positives": fp,
        "false_negatives": fn,
    }
