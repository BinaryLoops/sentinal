"""Simulated resilience experiments on top of the digital twin.

Pure planning/validation logic plus a thin wrapper over
``app.twin.simulation.run_fault_simulation``. No real fault is ever injected:
every request must be ``simulated = True``.
"""

from __future__ import annotations

from app.reliability.constants import ANALYSIS_ENGINE_VERSION
from app.reliability.controls import check_blast_radius as _check_blast_radius
from app.twin.simulation import FAULT_KINDS, run_fault_simulation
from app.twin.topology import TwinGraph, blast_radius, resolve_target

SIMULATED_ONLY_ERROR = "simulation_only_v1"
ABORT_OPERATORS = {
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    "==": lambda a, b: a == b,
}

EXPERIMENT_FAULT_MAP: dict[str, dict] = {
    "dependency_outage": {
        "fault_kind": "dependency_failure",
        "target_types": ("resource", "service"),
        "fidelity": "sandbox",
    },
    "service_unavailability": {
        "fault_kind": "app_crash",
        "target_types": ("service", "resource"),
        "fidelity": "sandbox",
    },
    "latency_injection": {
        "fault_kind": "network_latency",
        "target_types": ("resource",),
        "fidelity": "sandbox",
    },
    "network_partition": {
        "fault_kind": "packet_loss",
        "target_types": ("resource",),
        "fidelity": "sandbox",
        "note": "Twin approximation of a network partition using packet loss.",
    },
    "database_failover_simulation": {
        "fault_kind": "database_unavailable",
        "target_types": ("resource",),
        "fidelity": "sandbox",
        "scenario_flag": {"simulate_failover": True},
        "note": (
            "The twin does not model promotion, so the outcome is simulated "
            "unavailability and recovery only."
        ),
    },
}


class ExperimentValidationError(ValueError):
    code = "invalid_experiment"


def _enum_value(value):
    return value.value if hasattr(value, "value") else value


def _error(code: str, field: str, message: str) -> dict:
    return {"code": code, "field": field, "message": message}


def allowed_fault_kinds(experiment_type: str) -> dict:
    normalized = _enum_value(experiment_type)
    config = EXPERIMENT_FAULT_MAP.get(normalized)
    if config is None:
        raise ExperimentValidationError(
            f"invalid_experiment_type: unknown experiment type '{normalized}'"
        )
    fault_kind = config["fault_kind"]
    catalog_entry = FAULT_KINDS.get(fault_kind)
    twin_targets = tuple(catalog_entry["target_types"]) if catalog_entry else ()
    allowed_targets = tuple(t for t in config["target_types"] if t in twin_targets)
    return {
        "experiment_type": normalized,
        "fault_kind": fault_kind,
        "fault_kinds": [fault_kind],
        "target_types": list(allowed_targets or config["target_types"]),
        "fidelity": config.get("fidelity", "sandbox"),
        "note": config.get("note"),
        "scenario_flag": dict(config.get("scenario_flag") or {}),
    }


def validate_experiment_request(
    *,
    experiment_type: str,
    fault_kind: str,
    target_type: str,
    simulated: bool,
    parameters: dict | None = None,
) -> dict:
    errors: list[dict] = []
    if simulated is not True:
        errors.append(
            _error(
                SIMULATED_ONLY_ERROR,
                "simulated",
                "Only simulated experiments are allowed in v1 (simulated must be true).",
            )
        )
    normalized_kind = _enum_value(fault_kind)
    if normalized_kind not in FAULT_KINDS:
        errors.append(
            _error(
                "invalid_fault_kind",
                "fault_kind",
                f"Fault kind '{normalized_kind}' is not in the twin FAULT_KINDS allowlist.",
            )
        )
    config = EXPERIMENT_FAULT_MAP.get(_enum_value(experiment_type))
    if config is None:
        errors.append(
            _error(
                "invalid_experiment_type",
                "experiment_type",
                f"Unknown experiment type '{experiment_type}'.",
            )
        )
    else:
        if normalized_kind in FAULT_KINDS and normalized_kind != config["fault_kind"]:
            errors.append(
                _error(
                    "fault_kind_not_allowed",
                    "fault_kind",
                    f"Experiment type '{experiment_type}' only allows fault kind "
                    f"'{config['fault_kind']}'.",
                )
            )
        if _enum_value(target_type) not in config["target_types"]:
            errors.append(
                _error(
                    "invalid_target_type",
                    "target_type",
                    f"Experiment type '{experiment_type}' does not allow target type "
                    f"'{target_type}'.",
                )
            )
    if parameters is not None and not isinstance(parameters, dict):
        errors.append(_error("invalid_parameters", "parameters", "parameters must be an object"))
    return {"valid": not errors, "errors": errors, "engine_version": ANALYSIS_ENGINE_VERSION}


def _critical_service_ids(graph: TwinGraph) -> list[str]:
    return sorted(
        node.id
        for node in graph.nodes.values()
        if node.node_type == "service" and str(node.tier or "").lower() == "critical"
    )


def compute_scope(graph: TwinGraph, target_type: str, target_id: str) -> dict:
    """Deterministic preflight scope for a target using twin blast-radius functions."""
    node_id = resolve_target(graph, target_type, target_id)
    report = blast_radius(graph, node_id, include_simulated=True)
    # The target itself is always in scope of its own fault, even when it has
    # no dependents.
    affected_set = set(report["affected_node_ids"]) | {node_id}
    affected_ids = sorted(affected_set)
    service_ids = {
        node.id
        for node in graph.nodes.values()
        if node.node_type == "service" and node.id in affected_set
    }
    critical_services = sorted(service_ids & set(_critical_service_ids(graph)))
    edges = sorted(
        (
            {
                "source": edge.source,
                "target": edge.target,
                "dependency_type": edge.dependency_type,
            }
            for edge in graph.edges
            if edge.source in affected_set and edge.target in affected_set
        ),
        key=lambda e: (e["source"], e["target"], e["dependency_type"]),
    )
    target_node = graph.nodes[node_id]
    return {
        "target_type": _enum_value(target_type),
        "target_id": node_id,
        "target_name": target_node.name,
        "target_node_type": target_node.node_type,
        "affected_node_ids": affected_ids,
        "nodes": affected_ids,
        "node_count": len(affected_ids),
        "affected_services": sorted(service_ids),
        "critical_services": critical_services,
        "critical_service_count": len(critical_services),
        "edges": edges,
        "impact_score": report["impact_score"],
        "severity": report["severity"],
        "assumptions": list(report["assumptions"]),
    }


def check_preconditions(
    graph: TwinGraph,
    experiment: dict,
    *,
    active_experiments: list[dict] | None = None,
) -> dict:
    checks: list[dict] = []

    def add(name: str, passed: bool, code: str | None, message: str, **details) -> None:
        checks.append(
            {
                "name": name,
                "passed": passed,
                "code": None if passed else code,
                "message": message,
                **details,
            }
        )

    target_type = _enum_value(experiment.get("target_type"))
    target_id = str(experiment.get("target_id") or "")
    node_id: str | None = None
    try:
        node_id = resolve_target(graph, target_type, target_id)
        add("target_exists", True, None, f"Target {node_id} exists in the twin graph.")
    except (LookupError, ValueError):
        add(
            "target_exists",
            False,
            "target_not_found",
            f"Target '{target_id}' of type '{target_type}' is not in the twin graph.",
        )

    if node_id is not None:
        node = graph.nodes[node_id]
        config = EXPERIMENT_FAULT_MAP.get(_enum_value(experiment.get("experiment_type")))
        fault_kind = _enum_value(experiment.get("fault_kind"))
        allowed = (
            config is not None
            and fault_kind == config["fault_kind"]
            and fault_kind in FAULT_KINDS
            and node.node_type in config["target_types"]
        )
        add(
            "fault_allowed",
            allowed,
            "fault_not_allowed",
            (
                f"Fault kind '{fault_kind}' is allowed for a '{node.node_type}' target."
                if allowed
                else f"Fault kind '{fault_kind}' is not allowed for this experiment/target."
            ),
        )

    simulated_ok = experiment.get("simulated") is True
    add(
        "simulated_only",
        simulated_ok,
        SIMULATED_ONLY_ERROR,
        "Experiment is simulated." if simulated_ok else "simulated must be true.",
    )

    if experiment.get("require_healthy_monitoring"):
        attributes = graph.nodes[node_id].attributes if node_id else {}
        healthy = attributes.get("monitoring_healthy", True) is not False
        add(
            "monitoring_healthy",
            healthy,
            "monitoring_unhealthy",
            "Monitoring is healthy." if healthy else "Monitoring health check failed.",
        )

    if not experiment.get("allow_concurrent_same_target"):
        active = [
            item
            for item in (active_experiments or [])
            if str(item.get("status") or "") in {"approved", "running"}
            and (
                str(item.get("target_id")) == str(experiment.get("target_id"))
                or (node_id is not None and str(item.get("target_node_id")) == node_id)
            )
        ]
        add(
            "no_active_experiment_on_target",
            not active,
            "experiment_already_active",
            "No active experiment on the target."
            if not active
            else f"{len(active)} active experiment(s) already target this node.",
        )

    if "profile_evidence" in experiment:
        present = experiment.get("profile_evidence") is not None
        add(
            "profile_evidence_present",
            present,
            "profile_evidence_missing",
            "Reliability profile evidence is present."
            if present
            else "Reliability profile evidence is missing.",
        )

    return {
        "passed": all(check["passed"] for check in checks),
        "checks": checks,
    }


def check_blast_radius(scope: dict, limit: dict) -> dict:
    return _check_blast_radius(scope, limit)


def should_abort(abort_conditions: list[dict], step_summary: dict) -> dict:
    """Evaluate abort conditions against the step summary; first breach wins."""
    for condition in abort_conditions or []:
        op = condition.get("op")
        metric = condition.get("metric")
        threshold = condition.get("value")
        label = condition.get("label") or f"{metric} {op} {threshold}"
        if op not in ABORT_OPERATORS:
            raise ExperimentValidationError(
                f"invalid_abort_operator: unsupported operator '{op}'"
            )
        if metric not in step_summary or step_summary.get(metric) is None:
            continue
        observed = step_summary[metric]
        try:
            breached = bool(ABORT_OPERATORS[op](observed, threshold))
        except TypeError as exc:
            raise ExperimentValidationError(
                f"invalid_abort_condition: cannot compare {metric}={observed!r} with {threshold!r}"
            ) from exc
        if breached:
            return {
                "breached": True,
                "label": label,
                "metric": metric,
                "op": op,
                "observed": observed,
                "threshold": threshold,
                "condition": condition,
            }
    return {"breached": False, "label": None, "metric": None}


def build_parameters(experiment_type: str, parameters: dict | None) -> dict:
    config = EXPERIMENT_FAULT_MAP.get(_enum_value(experiment_type)) or {}
    merged = dict(parameters or {})
    for key, value in (config.get("scenario_flag") or {}).items():
        merged.setdefault(key, value)
    return merged


def run_experiment_simulation(
    graph: TwinGraph,
    *,
    experiment_type: str,
    fault_kind: str,
    target_type: str,
    target_node_id: str,
    parameters: dict | None = None,
    seed: int = 42,
) -> dict:
    """Run the deterministic twin simulation and summarise recovery/outcome."""
    parameters = build_parameters(experiment_type, parameters)
    simulation = run_fault_simulation(
        graph,
        fault_kind,
        target_type=target_type,
        target_id=target_node_id,
        parameters=parameters,
        seed=seed,
    )
    critical_ids = _critical_service_ids(graph)
    recovery = recovery_summary(simulation, critical_ids)
    outcome = classify_result(simulation, recovery)
    return {
        "engine_version": ANALYSIS_ENGINE_VERSION,
        "simulation": simulation,
        "recovery_verification": recovery,
        "outcome": outcome,
        "fidelity": "sandbox",
        "boundary": SIMULATED_ONLY_ERROR,
        "parameters": parameters,
    }


def recovery_summary(
    simulation_result: dict, critical_service_ids: list[str] | None = None
) -> dict:
    recovery = simulation_result.get("recovery") or {}
    affected_services = simulation_result.get("affected_services", [])
    critical_ids = set(critical_service_ids or [])
    affected_critical = sorted(
        service["node_id"]
        for service in affected_services
        if not critical_ids or service["node_id"] in critical_ids
    )
    if simulation_result.get("recovered") is False or recovery.get("time_to_resolve_minutes") is None:
        return {
            "verified": False,
            "services": affected_critical,
            "recovery_minutes": None,
            "method": "twin_simulation",
        }
    if not affected_critical:
        recovery_minutes = 0.0
    else:
        minutes = [
            float(item.get("expected_recovery_minute", recovery["time_to_resolve_minutes"]))
            for item in recovery.get("sequence", [])
            if item.get("node_id") in affected_critical
        ]
        recovery_minutes = max(minutes) if minutes else float(recovery["time_to_resolve_minutes"])
    return {
        "verified": True,
        "services": affected_critical,
        "recovery_minutes": round(recovery_minutes, 1),
        "method": "twin_simulation",
    }


def classify_result(simulation_result: dict, recovery: dict) -> str:
    simulated_outcome = simulation_result.get("outcome")
    if simulated_outcome in {"failed", "error"} or simulation_result.get("recovered") is False:
        return "failed"
    if simulated_outcome in {"inconclusive", "unknown"}:
        return "inconclusive"
    if recovery.get("verified") is False:
        return "failed"
    if recovery.get("recovery_minutes") is None:
        return "inconclusive"
    return "passed"
