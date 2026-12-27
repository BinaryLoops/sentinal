"""Repeatable simulation evaluation scenarios with simulated ground truth.

These metrics evaluate SENTINEL's reasoning against the sandbox model. They are stored in
``simulation_evaluations`` with ``production_metrics=False`` and never mixed with production
predictive or operational metrics.
"""

from __future__ import annotations

from collections import defaultdict

from app.twin.fixtures import EVALUATION_SCENARIOS, build_sandbox_fixture_graph
from app.twin.remediation_sim import simulate_remediation_plans
from app.twin.simulation import (
    TICK_SECONDS,
    NodeState,
    _initial_states,
    blast_radius,
    candidate_root_causes,
    run_fault_simulation,
)
from app.twin.topology import TwinGraph

DEFAULT_SUITE = "default"


def _alert_stream(graph: TwinGraph, states: dict[str, NodeState]) -> list[dict]:
    alerts = []
    for node_id, state in sorted(states.items()):
        if state.state == "healthy":
            continue
        node = graph.nodes[node_id]
        alerts.append(
            {
                "node_id": node_id,
                "name": node.name,
                "type": node.node_type,
                "severity": "critical" if state.state == "down" else "warning",
                "state": state.state,
                "tick": state.hop + 1,
            }
        )
    return alerts


def _correlation_clusters(graph: TwinGraph, alerts: list[dict]) -> list[list[str]]:
    alerted = {a["node_id"] for a in alerts}
    adjacency: dict[str, set[str]] = defaultdict(set)
    for edge in graph.edges:
        if edge.source in alerted and edge.target in alerted:
            adjacency[edge.source].add(edge.target)
            adjacency[edge.target].add(edge.source)
    seen: set[str] = set()
    clusters: list[list[str]] = []
    for node_id in sorted(alerted):
        if node_id in seen:
            continue
        stack = [node_id]
        component: list[str] = []
        seen.add(node_id)
        while stack:
            current = stack.pop()
            component.append(current)
            for nxt in adjacency.get(current, set()):
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        clusters.append(sorted(component))
    return clusters


def _predicted_blast(graph: TwinGraph, roots: list[str]) -> set[str]:
    predicted: set[str] = set()
    for root in roots:
        predicted.add(root)
        predicted.update(blast_radius(graph, root, include_simulated=True)["affected_node_ids"])
    return predicted


def _evaluate_scenario(graph: TwinGraph, scenario: dict, seed: int) -> dict:
    result = run_fault_simulation(
        graph,
        scenario["fault_kind"],
        target_type=scenario["target_type"],
        target_id=scenario["target_id"],
        parameters=scenario.get("parameters") or {},
        seed=seed,
    )
    states = _initial_states(graph)
    for entry in result.get("affected_services", []) + result.get("affected_resources", []):
        state = states[entry["node_id"]]
        state.state = entry["state"]
        state.hop = entry["hop"]
        state.probability = entry["propagation_probability"]
        state.path = list(entry.get("path") or [entry["node_id"]])
        state.availability = entry.get("availability_percent", 100.0)
    affected_ids = {nid for nid, s in states.items() if s.state != "healthy"}
    roots = [t["id"] for t in result.get("targets", [result["target"]["id"]])]
    affected_services = sorted(graph.nodes[nid].name for nid in affected_ids if graph.nodes[nid].node_type == "service")

    # 1. Detection: simulated alert stream must include every injected root, with no false alerts.
    alerts = _alert_stream(graph, states)
    alerted_ids = {a["node_id"] for a in alerts}
    detected_roots = [r for r in roots if r in alerted_ids]
    detection_accuracy = len(detected_roots) / len(roots) if roots else 1.0
    root_alert_ticks = [a["tick"] for a in alerts if a["node_id"] in roots]
    time_to_detect_minutes = min(root_alert_ticks) if root_alert_ticks else None
    false_alerts = len(alerted_ids - affected_ids)

    # 2. Correlation: alerts caused by one fault must land in one connected cluster.
    clusters = _correlation_clusters(graph, alerts)
    largest = max((len(c) for c in clusters), default=0)
    correlation_accuracy = round(len(clusters[0]) / len(alerted_ids), 4) if len(clusters) == 1 and alerted_ids else (round(largest / len(alerted_ids), 4) if alerted_ids else 1.0)

    # 3. Root cause ranking: injected root(s) must rank in the top candidates.
    candidates = candidate_root_causes(graph, states)
    rank = None
    for index, candidate in enumerate(candidates, start=1):
        if candidate["node_id"] in roots:
            rank = index
            break
    root_cause_rank = rank
    root_cause_top1 = rank == 1
    root_cause_top3 = rank is not None and rank <= 3

    # 4. Blast radius: static topology prediction vs simulated affected set.
    predicted = _predicted_blast(graph, roots)
    precision = round(len(predicted & affected_ids) / len(predicted), 4) if predicted else 1.0
    recall = round(len(predicted & affected_ids) / len(affected_ids), 4) if affected_ids else 1.0
    f1 = round(2 * precision * recall / (precision + recall), 4) if (precision + recall) else 0.0
    blast_accuracy = round(len(predicted & affected_ids) / len(predicted | affected_ids), 4) if (predicted | affected_ids) else 1.0

    # 5. Remediation and recovery verification in the sandbox.
    remediation_spec = scenario.get("remediation") or {}
    remediation_success = False
    recovery_verified = False
    remediation_minutes = None
    remediation_label = ""
    if remediation_spec:
        remediation_label = remediation_spec.get("action_type", "")
        plan = {
            "key": "builtin",
            "label": f"{remediation_label} {remediation_spec.get('target_name', '')}".strip(),
            "source": "evaluation",
            "actions": [
                {
                    "action_type": remediation_spec["action_type"],
                    "target_name": remediation_spec.get("target_name"),
                    "parameters": remediation_spec.get("parameters") or {},
                }
            ],
        }
        remediation = simulate_remediation_plans(
            graph,
            [plan],
            fault_kind=scenario["fault_kind"],
            target_type=scenario["target_type"],
            target_id=scenario["target_id"],
            parameters=scenario.get("parameters") or {},
            seed=seed,
        )
        plan_result = remediation["plans"][0]
        remediation_success = bool(plan_result["remediation_success"])
        recovery_verified = bool(plan_result["recovery_verified"])
        remediation_minutes = plan_result["time_to_resolve_minutes"]

    baseline_resolve_minutes = result["recovery"]["time_to_resolve_minutes"]
    resolve_minutes = remediation_minutes if remediation_success and remediation_minutes is not None else baseline_resolve_minutes
    metrics = {
        "detection_accuracy": round(detection_accuracy, 4),
        "false_alerts": false_alerts,
        "time_to_detect_seconds": time_to_detect_minutes * TICK_SECONDS if time_to_detect_minutes is not None else None,
        "correlation_accuracy": correlation_accuracy,
        "correlation_clusters": len(clusters),
        "root_cause_rank": root_cause_rank,
        "root_cause_top1_accuracy": 1.0 if root_cause_top1 else 0.0,
        "root_cause_top3_accuracy": 1.0 if root_cause_top3 else 0.0,
        "blast_radius_precision": precision,
        "blast_radius_recall": recall,
        "blast_radius_f1": f1,
        "blast_radius_accuracy": blast_accuracy,
        "remediation_success": 1.0 if remediation_success else 0.0,
        "recovery_verified": 1.0 if recovery_verified else 0.0,
        "time_to_resolve_seconds": (resolve_minutes or 0) * TICK_SECONDS,
        "baseline_time_to_resolve_seconds": baseline_resolve_minutes * TICK_SECONDS,
        "production_metrics": False,
        "simulated": True,
    }
    passed = bool(
        detection_accuracy >= 1.0
        and false_alerts == 0
        and correlation_accuracy >= 0.999
        and root_cause_top3
        and blast_accuracy >= 0.5
        and (not remediation_spec or (remediation_success and recovery_verified))
    )
    expected = {
        "affected_services": sorted(scenario.get("expected_affected_services") or []),
        "root_cause": scenario.get("expected_root_cause"),
        "remediation": remediation_label or None,
    }
    observed = {
        "affected_services": affected_services,
        "affected_node_ids": sorted(affected_ids),
        "roots": roots,
        "root_cause_rank": root_cause_rank,
        "top_candidates": candidates[:3],
        "remediation_action": remediation_label or None,
        "time_to_detect_minutes": time_to_detect_minutes,
        "time_to_resolve_minutes": resolve_minutes,
        "summary": result["summary"],
    }
    return {
        "scenario_key": scenario["key"],
        "name": scenario["name"],
        "passed": passed,
        "metrics": metrics,
        "expected": expected,
        "observed": observed,
    }


def _safe_divide(numerator: float, denominator: float) -> float:
    return round(numerator / denominator, 4) if denominator else 0.0


def run_evaluation_suite(seed: int = 42, suite: str = DEFAULT_SUITE) -> dict:
    if suite != DEFAULT_SUITE:
        raise ValueError(f"Unknown evaluation suite '{suite}'. Available: {DEFAULT_SUITE}.")
    graph = build_sandbox_fixture_graph()
    scenarios = [_evaluate_scenario(graph, scenario, seed) for scenario in EVALUATION_SCENARIOS]
    count = len(scenarios)

    def _mean(values: list[float]) -> float:
        return round(sum(values) / len(values), 4) if values else 0.0

    detect_times = [s["metrics"]["time_to_detect_seconds"] for s in scenarios if s["metrics"]["time_to_detect_seconds"] is not None]
    resolve_times = [s["metrics"]["time_to_resolve_seconds"] for s in scenarios]
    aggregate = {
        "scenario_count": count,
        "passed": sum(1 for s in scenarios if s["passed"]),
        "failed": sum(1 for s in scenarios if not s["passed"]),
        "detection_accuracy": _mean([s["metrics"]["detection_accuracy"] for s in scenarios]),
        "correlation_accuracy": _mean([s["metrics"]["correlation_accuracy"] for s in scenarios]),
        "root_cause_top1_accuracy": _mean([s["metrics"]["root_cause_top1_accuracy"] for s in scenarios]),
        "root_cause_top3_accuracy": _mean([s["metrics"]["root_cause_top3_accuracy"] for s in scenarios]),
        "blast_radius_accuracy": _mean([s["metrics"]["blast_radius_accuracy"] for s in scenarios]),
        "blast_radius_precision": _mean([s["metrics"]["blast_radius_precision"] for s in scenarios]),
        "blast_radius_recall": _mean([s["metrics"]["blast_radius_recall"] for s in scenarios]),
        "remediation_success_rate": _mean([s["metrics"]["remediation_success"] for s in scenarios]),
        "recovery_verification_rate": _mean([s["metrics"]["recovery_verified"] for s in scenarios]),
        "mean_time_to_detect_seconds": _mean(detect_times),
        "mean_time_to_resolve_seconds": _mean(resolve_times),
        "production_metrics": False,
        "simulated": True,
    }
    return {
        "suite": suite,
        "seed": seed,
        "simulated": True,
        "production_metrics": False,
        "disclaimer": (
            "Evaluation metrics come from the synthetic sandbox model and are kept separate "
            "from production metrics."
        ),
        "aggregate": aggregate,
        "scenarios": scenarios,
    }
