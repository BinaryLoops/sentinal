"""Application service for the digital twin and simulation lab.

Orchestrates persistence of twin resources, scenarios, runs and evaluations while delegating
all reasoning to the pure topology/simulation modules. Simulation results are always stored
with simulated=True and mode="sandbox".
"""

from __future__ import annotations

import time
import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, NotFoundError
from app.models.remediation import RemediationAction, RemediationPlan
from app.models.twin import (
    SimulationEvaluation,
    SimulationRun,
    SimulationScenario,
    TwinDependency,
    TwinResource,
)
from app.models.enums import SimulationCategory, SimulationStatus
from app.schemas.twin import (
    RemediationSimulationRequest,
    SimulationRunCreate,
    SimulationScenarioCreate,
    TwinDependencyCreate,
    TwinResourceCreate,
    TwinResourceUpdate,
    WhatIfRequest,
)
from app.twin.capacity import assess_capacity
from app.twin.evaluation import run_evaluation_suite
from app.twin.remediation_sim import simulate_remediation_plans
from app.twin.simulation import run_fault_simulation
from app.twin.topology import (
    TwinGraph,
    build_twin_graph,
    resolve_target,
    topology_payload,
)


# ------------------------------------------------------------------ resources
def list_resources(db: Session) -> list[TwinResource]:
    return list(db.scalars(select(TwinResource).order_by(TwinResource.name)))


def get_resource(db: Session, resource_id: uuid.UUID) -> TwinResource:
    resource = db.get(TwinResource, resource_id)
    if resource is None:
        raise NotFoundError("Twin resource not found.")
    return resource


def create_resource(db: Session, payload: TwinResourceCreate, actor_id: uuid.UUID | None) -> TwinResource:
    resource = TwinResource(
        **payload.model_dump(),
        created_by=actor_id,
    )
    db.add(resource)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("A twin resource with this name already exists.") from exc
    db.refresh(resource)
    return resource


def update_resource(
    db: Session, resource_id: uuid.UUID, payload: TwinResourceUpdate
) -> TwinResource:
    resource = get_resource(db, resource_id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(resource, field, value)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("A twin resource with this name already exists.") from exc
    db.refresh(resource)
    return resource


def delete_resource(db: Session, resource_id: uuid.UUID) -> None:
    resource = get_resource(db, resource_id)
    db.delete(resource)
    db.commit()


def list_dependencies(db: Session) -> list[dict]:
    deps = list(db.scalars(select(TwinDependency).order_by(TwinDependency.created_at)))
    names = {r.id: r.name for r in db.scalars(select(TwinResource))}
    return [
        {
            "id": dep.id,
            "source_resource_id": dep.source_resource_id,
            "target_resource_id": dep.target_resource_id,
            "source_name": names.get(dep.source_resource_id),
            "target_name": names.get(dep.target_resource_id),
            "dependency_type": dep.dependency_type,
            "description": dep.description,
            "is_simulated": dep.is_simulated,
            "created_at": dep.created_at,
        }
        for dep in deps
    ]


def create_dependency(db: Session, payload: TwinDependencyCreate) -> TwinDependency:
    if payload.source_resource_id == payload.target_resource_id:
        raise ValueError("A resource cannot depend on itself.")
    get_resource(db, payload.source_resource_id)
    get_resource(db, payload.target_resource_id)
    dep = TwinDependency(**payload.model_dump())
    db.add(dep)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("This dependency already exists.") from exc
    db.refresh(dep)
    return dep


def delete_dependency(db: Session, dependency_id: uuid.UUID) -> None:
    dep = db.get(TwinDependency, dependency_id)
    if dep is None:
        raise NotFoundError("Twin dependency not found.")
    db.delete(dep)
    db.commit()


# ------------------------------------------------------------------ scenarios
def list_scenarios(db: Session) -> list[SimulationScenario]:
    return list(db.scalars(select(SimulationScenario).order_by(SimulationScenario.name)))


def get_scenario(db: Session, scenario_id: uuid.UUID) -> SimulationScenario:
    scenario = db.get(SimulationScenario, scenario_id)
    if scenario is None:
        raise NotFoundError("Simulation scenario not found.")
    return scenario


def create_scenario(
    db: Session, payload: SimulationScenarioCreate, actor_id: uuid.UUID | None
) -> SimulationScenario:
    scenario = SimulationScenario(**payload.model_dump(), created_by=actor_id)
    db.add(scenario)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("A simulation scenario with this name already exists.") from exc
    db.refresh(scenario)
    return scenario


def delete_scenario(db: Session, scenario_id: uuid.UUID) -> None:
    scenario = get_scenario(db, scenario_id)
    db.delete(scenario)
    db.commit()


# ------------------------------------------------------------------ simulations
def _default_target_for_fault(graph: TwinGraph, fault_kind: str, target_type: str | None) -> tuple[str, str]:
    if fault_kind == "database_unavailable":
        databases = sorted(graph.resource_nodes(), key=lambda n: (-n.criticality_score, n.name))
        databases = [n for n in databases if n.kind == "database"]
        if databases:
            return "resource", databases[0].id
        raise LookupError("No database resource is modelled in the digital twin.")
    if target_type == "service" or target_type is None:
        services = sorted(
            graph.service_nodes(),
            key=lambda n: (-len(graph.dependents.get(n.id, [])), -n.criticality_score, n.name),
        )
        if services:
            return "service", services[0].id
    if target_type == "failure_domain":
        domains = [n.failure_domain for n in graph.resource_nodes() if n.failure_domain and n.failure_domain != "default"]
        if domains:
            return "failure_domain", sorted(domains)[0]
    resources = sorted(graph.resource_nodes(), key=lambda n: (-n.criticality_score, n.name))
    if resources:
        return "resource", resources[0].id
    raise LookupError("The digital twin has no resources or services to simulate.")


def _persist_run(
    db: Session,
    *,
    name: str,
    category: SimulationCategory,
    fault_kind: str,
    target_type: str,
    target_id: str | None,
    target_label: str,
    parameters: dict,
    seed: int,
    result: dict,
    actor_id: uuid.UUID | None,
    scenario_id: uuid.UUID | None = None,
    duration_ms: int = 0,
) -> SimulationRun:
    run = SimulationRun(
        scenario_id=scenario_id,
        name=name,
        category=category,
        fault_kind=fault_kind,
        target_type=target_type,
        target_id=str(target_id) if target_id is not None else None,
        target_label=target_label,
        parameters=parameters,
        seed=seed,
        status=SimulationStatus.completed,
        simulated=True,
        mode="sandbox",
        result=result,
        assumptions=result.get("assumptions", []),
        uncertainty=result.get("uncertainty", "medium"),
        duration_ms=duration_ms,
        created_by=actor_id,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def run_simulation(
    db: Session, payload: SimulationRunCreate, actor_id: uuid.UUID | None = None
) -> SimulationRun:
    graph = build_twin_graph(db)
    scenario = get_scenario(db, payload.scenario_id) if payload.scenario_id else None
    fault_kind = payload.fault_kind or (scenario.fault_kind if scenario else None)
    if not fault_kind:
        raise ValueError("Provide a fault_kind or a saved scenario_id.")
    category = payload.category or (scenario.category if scenario else SimulationCategory.fault)
    parameters = dict(scenario.parameters if scenario else {})
    parameters.update(payload.parameters or {})
    seed = payload.seed if payload.seed is not None else (scenario.seed if scenario else 42)
    target_type = payload.target_type
    target_id = payload.target_id
    if target_id is None and scenario is not None:
        if scenario.target_resource_id:
            target_type, target_id = "resource", str(scenario.target_resource_id)
        elif scenario.target_service_id:
            target_type, target_id = "service", str(scenario.target_service_id)
    if target_id is None:
        target_type, target_id = _default_target_for_fault(graph, fault_kind, target_type)

    started = time.perf_counter()
    result = run_fault_simulation(
        graph,
        fault_kind,
        target_type=target_type,
        target_id=target_id,
        parameters=parameters,
        seed=seed,
    )
    duration_ms = int((time.perf_counter() - started) * 1000)
    label = result["target"]["name"]
    name = payload.name or f"{result['scenario']['label']} on {label}"

    saved_scenario_id = scenario.id if scenario else None
    if payload.save_as_scenario:
        scenario_name = payload.name or f"{name} ({seed})"
        existing = db.scalar(select(SimulationScenario).where(SimulationScenario.name == scenario_name))
        if existing is None:
            saved = SimulationScenario(
                name=scenario_name,
                description=result["summary"],
                category=category,
                fault_kind=fault_kind,
                target_resource_id=uuid.UUID(str(target_id).split(":")[-1])
                if target_type == "resource" and str(target_id).startswith("resource:")
                else (uuid.UUID(str(result["target"]["ref_id"])) if target_type == "resource" else None),
                target_service_id=uuid.UUID(str(result["target"]["ref_id"]))
                if target_type == "service"
                else None,
                parameters={k: v for k, v in parameters.items() if k != "seed"},
                seed=seed,
                created_by=actor_id,
            )
            db.add(saved)
            db.commit()
            db.refresh(saved)
            saved_scenario_id = saved.id

    return _persist_run(
        db,
        scenario_id=saved_scenario_id,
        name=name,
        category=category,
        fault_kind=fault_kind,
        target_type=target_type,
        target_id=result["target"]["id"],
        target_label=label,
        parameters={k: v for k, v in parameters.items() if k != "seed"},
        seed=seed,
        result=result,
        actor_id=actor_id,
        duration_ms=duration_ms,
    )


def list_runs(db: Session, limit: int = 50, category: SimulationCategory | None = None) -> list[SimulationRun]:
    stmt = select(SimulationRun).order_by(SimulationRun.created_at.desc()).limit(limit)
    if category:
        stmt = stmt.where(SimulationRun.category == category)
    return list(db.scalars(stmt))


def get_run(db: Session, run_id: uuid.UUID) -> SimulationRun:
    run = db.get(SimulationRun, run_id)
    if run is None:
        raise NotFoundError("Simulation run not found.")
    return run


def delete_run(db: Session, run_id: uuid.UUID) -> None:
    run = get_run(db, run_id)
    db.delete(run)
    db.commit()


def run_what_if(
    db: Session, payload: WhatIfRequest, actor_id: uuid.UUID | None = None
) -> dict:
    from app.twin.simulation import resolve_what_if

    graph = build_twin_graph(db)
    resolved = resolve_what_if(
        graph,
        payload.template,
        fault_kind=payload.fault_kind,
        target_type=payload.target_type,
        target_id=payload.target_id,
        parameters=payload.parameters,
    )
    started = time.perf_counter()
    result = run_fault_simulation(
        graph,
        resolved["fault_kind"],
        target_type=resolved["target_type"],
        target_id=resolved["target_id"],
        parameters=resolved["parameters"],
        seed=payload.seed,
    )
    duration_ms = int((time.perf_counter() - started) * 1000)
    run_id = None
    if payload.persist:
        run = _persist_run(
            db,
            name=f"What if: {resolved['question']}",
            category=SimulationCategory.what_if,
            fault_kind=resolved["fault_kind"],
            target_type=resolved["target_type"],
            target_id=result["target"]["id"],
            target_label=result["target"]["name"],
            parameters=resolved["parameters"],
            seed=payload.seed,
            result=result,
            actor_id=actor_id,
            duration_ms=duration_ms,
        )
        run_id = str(run.id)
    return {
        **result,
        "template": resolved["template"],
        "question": resolved["question"],
        "run_id": run_id,
        "saved": bool(run_id),
    }


# ------------------------------------------------------------------ remediation
def _plan_from_orm(db: Session, plan_id: uuid.UUID) -> dict:
    plan = db.get(RemediationPlan, plan_id)
    if plan is None:
        raise NotFoundError(f"Remediation plan {plan_id} was not found.")
    actions = list(
        db.scalars(
            select(RemediationAction)
            .where(RemediationAction.plan_id == plan.id)
            .order_by(RemediationAction.sequence)
        )
    )
    normalized_actions = []
    for action in actions:
        target_service_id = None
        target_resource_id = None
        target_id = action.target_id
        if action.target_kind == "service" and target_id:
            target_service_id = target_id
        elif action.target_kind in ("resource", "container", "host", "database") and target_id:
            target_resource_id = target_id
        normalized_actions.append(
            {
                "action_type": action.action_type.value
                if hasattr(action.action_type, "value")
                else str(action.action_type),
                "target_service_id": target_service_id,
                "target_resource_id": target_resource_id,
                "target_id": target_id,
                "target_name": action.target_name,
                "parameters": {
                    **dict(action.parameters or {}),
                    "maintenance_required": action.maintenance_required,
                },
                "reversible": action.reversible,
                "data_loss_potential": action.data_loss_potential,
            }
        )
    return {
        "key": f"plan:{plan.id}",
        "plan_id": str(plan.id),
        "label": plan.title or f"Plan #{plan.number}",
        "source": "saved_plan",
        "risk_level": plan.risk_level.value if hasattr(plan.risk_level, "value") else str(plan.risk_level),
        "actions": normalized_actions,
    }


def run_remediation_comparison(
    db: Session, payload: RemediationSimulationRequest, actor_id: uuid.UUID | None = None
) -> dict:
    graph = build_twin_graph(db)
    plans: list[dict] = [_plan_from_orm(db, plan_id) for plan_id in payload.plan_ids]
    if payload.actions:
        plans.append(
            {
                "key": "custom",
                "label": payload.label or "Custom plan",
                "source": "inline",
                "actions": [action.model_dump(mode="json") for action in payload.actions],
            }
        )
    if not plans:
        raise ValueError("Provide at least one plan_id or at least one action.")

    target_type = payload.target_type
    target_id = payload.target_id
    if target_id is None:
        target_type, target_id = _default_target_for_fault(graph, payload.fault_kind, target_type)
    started = time.perf_counter()
    result = simulate_remediation_plans(
        graph,
        plans,
        fault_kind=payload.fault_kind,
        target_type=target_type,
        target_id=target_id,
        parameters=payload.parameters,
        seed=payload.seed,
    )
    duration_ms = int((time.perf_counter() - started) * 1000)
    run_id = None
    if payload.persist:
        run = _persist_run(
            db,
            name=f"Remediation comparison: {payload.fault_kind.replace('_', ' ')} on {result['target']['name']}",
            category=SimulationCategory.remediation,
            fault_kind=payload.fault_kind,
            target_type=result["scenario"]["target_type"],
            target_id=result["target"]["id"],
            target_label=result["target"]["name"],
            parameters=payload.parameters,
            seed=payload.seed,
            result=result,
            actor_id=actor_id,
            duration_ms=duration_ms,
        )
        run_id = str(run.id)
    return {**result, "run_id": run_id, "saved": bool(run_id)}


# ------------------------------------------------------------------ evaluation
def run_evaluation(
    db: Session, suite: str = "default", seed: int = 42, persist: bool = True, actor_id: uuid.UUID | None = None
) -> dict:
    result = run_evaluation_suite(seed=seed, suite=suite)
    evaluation_ids: list[str] = []
    if persist:
        for scenario in result["scenarios"]:
            row = SimulationEvaluation(
                suite=result["suite"],
                scenario_key=scenario["scenario_key"],
                name=scenario["name"],
                seed=seed,
                simulated=True,
                production_metrics=False,
                passed=scenario["passed"],
                metrics=scenario["metrics"],
                expected=scenario["expected"],
                observed=scenario["observed"],
                created_by=actor_id,
            )
            db.add(row)
            evaluation_ids.append(str(row.id))
        db.commit()
    return {**result, "evaluation_ids": evaluation_ids, "persisted": persist}


def list_evaluations(db: Session, limit: int = 100) -> list[SimulationEvaluation]:
    return list(
        db.scalars(
            select(SimulationEvaluation)
            .order_by(SimulationEvaluation.created_at.desc())
            .limit(limit)
        )
    )


def latest_evaluation_summary(db: Session) -> dict | None:
    latest = db.scalar(
        select(SimulationEvaluation).order_by(SimulationEvaluation.created_at.desc()).limit(1)
    )
    if latest is None:
        return None
    rows = list(
        db.scalars(
            select(SimulationEvaluation)
            .where(SimulationEvaluation.suite == latest.suite, SimulationEvaluation.seed == latest.seed)
            .order_by(SimulationEvaluation.created_at.desc())
            .limit(25)
        )
    )
    seen: set[str] = set()
    latest_rows = []
    for row in rows:
        if row.scenario_key in seen:
            continue
        seen.add(row.scenario_key)
        latest_rows.append(row)
    count = len(latest_rows)
    if not count:
        return None
    keys = (
        "detection_accuracy",
        "correlation_accuracy",
        "root_cause_top1_accuracy",
        "blast_radius_accuracy",
        "remediation_success",
        "recovery_verified",
    )
    aggregate = {
        "scenario_count": count,
        "passed": sum(1 for row in latest_rows if row.passed),
        "failed": sum(1 for row in latest_rows if not row.passed),
    }
    for key in keys:
        aggregate[key] = round(sum(float(row.metrics.get(key, 0.0)) for row in latest_rows) / count, 4)
    aggregate["production_metrics"] = False
    aggregate["simulated"] = True
    return {
        "suite": latest.suite,
        "seed": latest.seed,
        "created_at": max(row.created_at for row in latest_rows).isoformat(),
        "aggregate": aggregate,
    }


# ------------------------------------------------------------------ overview
def get_overview(db: Session) -> dict:
    graph = build_twin_graph(db)
    payload = topology_payload(graph)
    resource_count = int(db.scalar(select(func.count()).select_from(TwinResource)) or 0)
    run_count = int(db.scalar(select(func.count()).select_from(SimulationRun)) or 0)
    scenario_count = int(db.scalar(select(func.count()).select_from(SimulationScenario)) or 0)
    recent_runs = list_runs(db, limit=5)
    return {
        "counts": {
            "resources": resource_count,
            "dependencies": len(list(db.scalars(select(TwinDependency.id)))),
            "services": payload["summary"]["services"],
            "scenarios": scenario_count,
            "runs": run_count,
            "evaluations": int(db.scalar(select(func.count()).select_from(SimulationEvaluation)) or 0),
        },
        "topology_summary": payload["summary"],
        "critical_services": payload["critical_services"][:5],
        "shared_dependencies": payload["shared_dependencies"][:5],
        "failure_domains": payload["failure_domains"],
        "recent_runs": [
            {
                "id": str(run.id),
                "name": run.name,
                "category": run.category.value if hasattr(run.category, "value") else str(run.category),
                "fault_kind": run.fault_kind,
                "status": run.status.value if hasattr(run.status, "value") else str(run.status),
                "simulated": run.simulated,
                "created_at": run.created_at.isoformat(),
            }
            for run in recent_runs
        ],
        "latest_evaluation": latest_evaluation_summary(db),
        "simulated": False,
    }


def capacity_report(
    db: Session,
    growth_percent: float = 0.0,
    horizon_days: int = 30,
    additional_load: dict[str, float] | None = None,
    target_service_id: uuid.UUID | None = None,
) -> dict:
    return assess_capacity(
        db,
        growth_percent=growth_percent,
        horizon_days=horizon_days,
        additional_load=additional_load,
        target_service_id=target_service_id,
    )


def resolve_failure_domain_target(graph: TwinGraph, target_id: str | None) -> str | None:
    if target_id is None:
        return None
    cleaned = target_id.split(":", 1)[-1]
    try:
        return resolve_target(graph, "resource", cleaned)
    except LookupError:
        return None
