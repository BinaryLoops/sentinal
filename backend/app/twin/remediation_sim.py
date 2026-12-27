"""Sandbox evaluation of remediation plans before execution.

Each plan is replayed against the in-memory twin state produced by a fault simulation.
No plan is executed, approved or sent to an adapter from here.
"""

from __future__ import annotations

from app.twin.simulation import (
    RECOVERY_TICKS,
    STATE_AVAILABILITY,
    NodeState,
    _initial_states,
    run_fault_simulation,
)
from app.twin.topology import TwinGraph, downstream

ACTION_EFFECTS: dict[str, dict] = {
    "restart_service": {
        "faults": {"app_crash", "dependency_failure", "memory_pressure", "cascading_degradation"},
        "downtime_ticks": 1,
        "label": "Restart service",
    },
    "restart_container": {
        "faults": {
            "app_crash",
            "cpu_saturation",
            "memory_pressure",
            "disk_exhaustion",
            "dependency_failure",
            "database_unavailable",
        },
        "downtime_ticks": 1,
        "label": "Restart container",
    },
    "scale_service": {
        "faults": {"cpu_saturation", "memory_pressure", "workload_growth"},
        "downtime_ticks": 0,
        "label": "Scale service",
    },
    "clear_temp_cache": {
        "faults": {"disk_exhaustion"},
        "downtime_ticks": 0,
        "label": "Clear temporary cache",
    },
    "rotate_service": {
        "faults": {"app_crash", "dependency_failure", "memory_pressure", "cascading_degradation"},
        "downtime_ticks": 0,
        "label": "Rotate service (rolling restart)",
    },
    "restore_config": {
        "faults": {"dependency_failure", "app_crash", "network_latency", "packet_loss", "cascading_degradation"},
        "downtime_ticks": 1,
        "label": "Restore configuration",
    },
    "apply_config_change": {
        "faults": {"network_latency", "packet_loss", "memory_pressure", "workload_growth", "dependency_failure"},
        "downtime_ticks": 1,
        "label": "Apply configuration change",
    },
}

DATA_LOSS_DEFAULT = {
    "clear_temp_cache": "low",
    "restore_config": "medium",
    "apply_config_change": "medium",
}
ROLLBACK_DOWNTIME = {
    "restart_service": 1,
    "restart_container": 1,
    "rotate_service": 0,
    "restore_config": 1,
    "apply_config_change": 1,
    "scale_service": 0,
    "clear_temp_cache": 0,
}

ASSUMPTIONS: tuple[str, ...] = (
    "Plans are replayed only against the sandbox twin state of the simulated fault.",
    "No remediation action is executed, approved or dispatched by the simulation.",
    "Action effects are modelled per action type; production behaviour can differ.",
    "Transient downtime is estimated from the action type and the target's replica count.",
    "Availability is a criticality-weighted service average over a 15-minute minimum horizon.",
)


def _resolve_action_node(graph: TwinGraph, action: dict) -> str | None:
    for key, prefix in (("target_service_id", "service:"), ("target_resource_id", "resource:")):
        value = action.get(key)
        if value:
            node_id = f"{prefix}{value}"
            if node_id in graph.nodes:
                return node_id
    target_id = action.get("target_id")
    if target_id:
        if str(target_id) in graph.nodes:
            return str(target_id)
        for prefix in ("service:", "resource:"):
            if f"{prefix}{target_id}" in graph.nodes:
                return f"{prefix}{target_id}"
    target_name = action.get("target_name")
    if target_name:
        for node in graph.nodes.values():
            if node.name.lower() == str(target_name).lower():
                return node.id
    return None


def _states_from_result(graph: TwinGraph, result: dict) -> dict[str, NodeState]:
    states = _initial_states(graph)
    for entry in result.get("affected_services", []) + result.get("affected_resources", []):
        state = states[entry["node_id"]]
        state.state = entry["state"]
        state.hop = entry["hop"]
        state.probability = entry["propagation_probability"]
        state.path = list(entry.get("path") or [entry["node_id"]])
        state.reason = entry.get("reason", "")
        state.availability = entry.get("availability_percent", STATE_AVAILABILITY.get(entry["state"], 100.0))
        if entry.get("utilization") is not None:
            state.utilization = entry["utilization"]
        state.latency_ms = entry.get("latency_ms", state.latency_ms)
        state.packet_loss = entry.get("packet_loss_percent", state.packet_loss)
    return states


def _action_downtime(graph: TwinGraph, action_type: str, node_id: str | None, action: dict) -> int:
    params = action.get("parameters") or {}
    base = int(ACTION_EFFECTS.get(action_type, {}).get("downtime_ticks", 0))
    if base == 0 and action_type == "rotate_service":
        replicas = int((graph.nodes[node_id].attributes or {}).get("replicas", 1) or 1) if node_id in graph.nodes else 1
        return 0 if replicas >= 2 else 1
    if action_type == "apply_config_change" and params.get("rolling"):
        return 0
    if params.get("force_downtime"):
        return max(base, int(params.get("force_downtime")))
    return base


def _evaluate_plan(
    graph: TwinGraph,
    baseline: dict,
    baseline_states: dict[str, NodeState],
    roots: list[str],
    fault_kind: str,
    plan: dict,
) -> dict:
    affected_ids = {nid for nid, s in baseline_states.items() if s.state != "healthy"}
    affected_services = [n.id for n in graph.service_nodes() if baseline_states[n.id].state != "healthy"]
    degraded_map = {nid: STATE_AVAILABILITY[baseline_states[nid].state] for nid in affected_ids}
    baseline_resolve = int(baseline["recovery"]["time_to_resolve_minutes"] or 0)
    max_hop = int(baseline["recovery"].get("max_hop") or 0)

    action_reports: list[dict] = []
    current_tick = 0
    root_cleared = False
    clears_fault = False
    transient_targets: dict[str, dict] = {}
    total_downtime = 0
    maintenance_required = False
    reversible = True
    data_loss = "none"
    faults_cleared_by_any: set[str] = set()

    for action in plan.get("actions", []):
        action_type = str(action.get("action_type", ""))
        if hasattr(action.get("action_type"), "value"):
            action_type = action["action_type"].value
        effect = ACTION_EFFECTS.get(action_type)
        node_id = _resolve_action_node(graph, action)
        if effect is None:
            action_reports.append(
                {
                    "action_type": action_type,
                    "target": node_id,
                    "supported": False,
                    "note": f"Action type '{action_type}' has no sandbox model; treated as no-op.",
                }
            )
            continue
        downtime = _action_downtime(graph, action_type, node_id, action)
        resolves_root = False
        resolved_targets: list[str] = []
        if node_id is not None:
            root_hit = node_id in roots and fault_kind in effect["faults"]
            linked_root = any(
                (node_id == f"service:{graph.nodes[r].service_id}" or node_id == graph.nodes[r].id)
                for r in roots
                if r in graph.nodes
            )
            if root_hit:
                resolves_root = True
                resolved_targets.append(node_id)
            elif (
                linked_root
                and fault_kind in effect["faults"]
                and action_type in ("restart_service", "scale_service", "restart_container")
            ):
                # Scaling or restarting a service that owns the faulted resource resolves it.
                if action_type != "restart_service" or fault_kind in {
                    "app_crash",
                    "cpu_saturation",
                    "memory_pressure",
                    "cascading_degradation",
                }:
                    resolves_root = True
                    resolved_targets.extend(r for r in roots if r in graph.nodes)
            if resolves_root:
                clears_fault = True
                root_cleared = True
                faults_cleared_by_any.update(effect["faults"] & {fault_kind})
            # A restart/scale also refreshes the target service itself when it was degraded.
            if node_id in affected_ids and fault_kind in effect["faults"] and not resolves_root:
                # Partial mitigation: the target clears only while the root cause is resolved.
                pass
        tick_start = current_tick + 1
        if downtime > 0:
            total_downtime += downtime
            if node_id:
                transient_targets[node_id] = {
                    "node_id": node_id,
                    "name": graph.nodes[node_id].name,
                    "start_tick": tick_start,
                    "end_tick": tick_start + downtime,
                    "action_type": action_type,
                }
                for dep in [item["node_id"] for item in downstream(graph, node_id, max_hops=6)]:
                    if dep not in affected_ids:
                        transient_targets.setdefault(
                            dep,
                            {
                                "node_id": dep,
                                "name": graph.nodes[dep].name,
                                "start_tick": tick_start,
                                "end_tick": tick_start + downtime + 1,
                                "action_type": action_type,
                            },
                        )
        action_parameters = action.get("parameters") or {}
        if action_parameters.get("maintenance_required"):
            maintenance_required = True
        if action_parameters.get("reversible") is False:
            reversible = False
        reported_reversible = action.get("reversible")
        if reported_reversible is not None:
            reversible = reversible and bool(reported_reversible)
        reported_data_loss = action.get("data_loss_potential") or action_parameters.get("data_loss_potential")
        if reported_data_loss:
            if _data_loss_rank(reported_data_loss) > _data_loss_rank(data_loss):
                data_loss = reported_data_loss
        elif action_type in DATA_LOSS_DEFAULT and _data_loss_rank(DATA_LOSS_DEFAULT[action_type]) > _data_loss_rank(data_loss):
            data_loss = DATA_LOSS_DEFAULT[action_type]
        action_reports.append(
            {
                "action_type": action_type,
                "label": effect["label"],
                "target": node_id,
                "target_name": graph.nodes[node_id].name if node_id in graph.nodes else None,
                "supported": True,
                "resolves_injected_fault": resolves_root,
                "downtime_ticks": downtime,
                "start_tick": tick_start,
                "end_tick": tick_start + downtime,
            }
        )
        current_tick += max(1, downtime) if action_type in ("restart_service", "restart_container", "rotate_service", "restore_config", "apply_config_change", "scale_service", "clear_temp_cache") else 1

    resolved = root_cleared and bool(affected_ids)
    if not affected_ids:
        resolved = True  # nothing to fix; simulation of an innocuous fault
    recovery_ticks = RECOVERY_TICKS.get(fault_kind, 4) if not resolved else 0
    if resolved:
        action_resolve_tick = current_tick + total_downtime + max_hop
        resolution_tick = min(baseline_resolve, action_resolve_tick) if baseline_resolve else action_resolve_tick
        if total_downtime == 0 and root_cleared:
            resolution_tick = max(1, current_tick + max_hop)
    else:
        resolution_tick = None

    horizon = max(15, baseline_resolve + 2, (resolution_tick or 0) + 2)
    baseline_avail = _weighted_availability(graph, horizon, {}, degraded_map, {})
    with_action_map: dict[str, float] = {}
    transient_ids = set(transient_targets)
    for nid, state in baseline_states.items():
        if nid in transient_ids:
            t = transient_targets[nid]
            start = t["start_tick"] - 1
            end = t["end_tick"]
            with_action_map[nid] = max(0.0, 100.0 - (end - start) / horizon * 100.0)
        elif state.state != "healthy":
            if resolved:
                recovery_at = (current_tick + total_downtime + state.hop) if root_cleared else (current_tick + state.hop)
                recovery_at = max(1, min(recovery_at, horizon))
                avail = (recovery_at * degraded_map[nid] + (horizon - recovery_at) * 100.0) / horizon
                with_action_map[nid] = avail
            else:
                with_action_map[nid] = degraded_map[nid]
        else:
            with_action_map[nid] = 100.0
    with_action_avail = _weighted_availability(graph, horizon, with_action_map, {}, {})
    improvement = round(with_action_avail - baseline_avail, 2)

    recovery_ticks_by_service: dict[str, int | None] = {}
    for node in graph.service_nodes():
        if node.id in affected_ids and resolved:
            recovery_ticks_by_service[node.id] = current_tick + total_downtime + baseline_states[node.id].hop
        elif node.id in transient_ids:
            recovery_ticks_by_service[node.id] = transient_targets[node.id]["end_tick"]
    if not resolved:
        remediation_success = False
        recovery_verified = False
    else:
        remediation_success = bool(root_cleared or not affected_ids)
        recovery_verified = remediation_success and all(
            tick is not None and tick <= horizon for tick in recovery_ticks_by_service.values()
        )
        # A transient restart of a previously healthy service is expected to clear within the horizon.
        if transient_ids:
            recovery_verified = recovery_verified and all(
                t["end_tick"] <= horizon for t in transient_targets.values()
            )

    # Transient services: dependents that were healthy but are briefly impacted during downtime.
    services_temporarily_affected = sorted(
        {
            graph.nodes[t["node_id"]].name
            for t in transient_targets.values()
            if graph.nodes[t["node_id"]].node_type == "service"
        }
    )
    services_temporarily_affected += sorted(
        {
            t["name"]
            for t in transient_targets.values()
            if t["node_id"] in {n.id for n in graph.resource_nodes()}
            and any(
                edge.target == t["node_id"] and edge.source in {s.id for s in graph.service_nodes()}
                for edge in graph.edges
            )
        }
    )

    risks: list[str] = []
    if not resolved:
        risks.append("Plan does not resolve the injected fault; impact persists.")
    if total_downtime > 0:
        risks.append(f"Expected transient downtime of {total_downtime} minute(s) on the action target.")
    if reversible is False or not reversible:
        risks.append("Plan contains actions that are not reversible.")
    if data_loss != "none":
        risks.append(f"Data loss potential: {data_loss}.")
    if maintenance_required:
        risks.append("Maintenance window required.")

    score = 50.0
    if resolved:
        score += 25.0
    else:
        score -= 40.0
    score += improvement * 1.5
    score -= total_downtime * 6.0
    score -= _data_loss_rank(data_loss) * 5.0
    if not reversible:
        score -= 10.0
    if maintenance_required:
        score -= 5.0
    score = round(max(0.0, min(100.0, score)), 2)

    return {
        "key": plan.get("key", "plan"),
        "label": plan.get("label") or plan.get("key") or "Remediation plan",
        "source": plan.get("source", "inline"),
        "plan_id": plan.get("plan_id"),
        "actions": action_reports,
        "resolves_fault": resolved,
        "remediation_success": remediation_success,
        "recovery_verified": recovery_verified,
        "time_to_resolve_minutes": resolution_tick,
        "baseline_time_to_resolve_minutes": baseline_resolve,
        "expected_availability_percent": round(with_action_avail, 2),
        "baseline_availability_percent": round(baseline_avail, 2),
        "availability_improvement_percent": improvement,
        "horizon_minutes": horizon,
        "transient_downtime_minutes": total_downtime,
        "services_temporarily_affected": services_temporarily_affected,
        "transient_effects": sorted(transient_targets.values(), key=lambda t: t["start_tick"]),
        "resource_consumption": {
            "downtime_minutes": total_downtime,
            "maintenance_required": maintenance_required,
            "capacity_note": "Capacity is duplicated while the plan runs." if any(a["action_type"] == "scale_service" for a in action_reports) else "No capacity change modelled.",
        },
        "rollback": {
            "reversible": reversible,
            "data_loss_potential": data_loss,
            "rollback_downtime_minutes": max((ROLLBACK_DOWNTIME.get(a["action_type"], 0) for a in action_reports if a.get("supported")), default=0),
        },
        "risks": risks,
        "score": score,
        "simulated": True,
    }


def _data_loss_rank(value: str) -> int:
    return {"none": 0, "low": 1, "medium": 2, "high": 3}.get(str(value).lower(), 0)


def _weighted_availability(
    graph: TwinGraph,
    horizon: int,
    overrides: dict[str, float],
    degraded_map: dict[str, float],
    _unused: dict,
) -> float:
    total_weight = 0.0
    weighted = 0.0
    for node in graph.nodes.values():
        if node.node_type != "service":
            continue
        weight = node.criticality_score
        total_weight += weight
        if node.id in overrides:
            weighted += overrides[node.id] * weight
        elif node.id in degraded_map:
            weighted += degraded_map[node.id] * weight
        else:
            weighted += 100.0 * weight
    return round(weighted / total_weight if total_weight else 100.0, 2)


def simulate_remediation_plans(
    graph: TwinGraph,
    plans: list[dict],
    *,
    fault_kind: str,
    target_type: str = "service",
    target_id: str | None = None,
    parameters: dict | None = None,
    seed: int = 42,
) -> dict:
    """Compare remediation plans against a simulated fault in the sandbox."""
    if not plans:
        raise ValueError("Provide at least one remediation plan or action set to compare.")
    baseline = run_fault_simulation(
        graph,
        fault_kind,
        target_type=target_type,
        target_id=target_id,
        parameters=parameters,
        seed=seed,
    )
    baseline_states = _states_from_result(graph, baseline)
    roots = [t["id"] for t in baseline.get("targets", [baseline["target"]["id"]])]
    baseline_availability = _weighted_availability(
        graph,
        max(15, int(baseline["recovery"]["time_to_resolve_minutes"] or 0) + 2),
        {},
        {nid: STATE_AVAILABILITY[s.state] for nid, s in baseline_states.items() if s.state != "healthy"},
        {},
    )
    evaluated = [
        _evaluate_plan(graph, baseline, baseline_states, roots, fault_kind, plan)
        for plan in plans
    ]
    ranked = sorted(evaluated, key=lambda item: (-item["score"], item["time_to_resolve_minutes"] or 1e9, item["label"]))
    best = ranked[0]
    if best["resolves_fault"]:
        reason = (
            f"{best['label']} resolves the simulated fault with an estimated availability of "
            f"{best['expected_availability_percent']}% (baseline {baseline_availability}%), "
            f"score {best['score']}."
        )
    else:
        reason = (
            f"No evaluated plan resolves the simulated {fault_kind.replace('_', ' ')} fault; "
            "the recommendation is advisory only."
        )
    return {
        "simulated": True,
        "mode": "sandbox",
        "touches_production": False,
        "disclaimer": "Remediation comparison is advisory and executed only in the simulation sandbox.",
        "scenario": baseline["scenario"],
        "target": baseline["target"],
        "baseline": {
            "impact": baseline["impact"],
            "affected_services": [s["name"] for s in baseline["affected_services"]],
            "time_to_resolve_minutes": baseline["recovery"]["time_to_resolve_minutes"],
            "availability_percent": baseline_availability,
            "summary": baseline["summary"],
        },
        "plans": evaluated,
        "ranking": [item["key"] for item in ranked],
        "recommendation": {
            "plan_key": best["key"],
            "plan_label": best["label"],
            "score": best["score"],
            "reason": reason,
        },
        "comparison": [
            {
                "key": item["key"],
                "label": item["label"],
                "score": item["score"],
                "resolves_fault": item["resolves_fault"],
                "remediation_success": item["remediation_success"],
                "recovery_verified": item["recovery_verified"],
                "time_to_resolve_minutes": item["time_to_resolve_minutes"],
                "availability_improvement_percent": item["availability_improvement_percent"],
                "transient_downtime_minutes": item["transient_downtime_minutes"],
                "reversible": item["rollback"]["reversible"],
                "data_loss_potential": item["rollback"]["data_loss_potential"],
                "score": item["score"],
            }
            for item in ranked
        ],
        "assumptions": list(ASSUMPTIONS),
        "uncertainty": "medium",
    }
