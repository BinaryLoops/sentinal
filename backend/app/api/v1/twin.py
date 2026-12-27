from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Query, status

from app.api.deps import CurrentUser, DbSession
from app.core.exceptions import BadRequestError
from app.models.enums import SimulationCategory
from app.schemas.twin import (
    EvaluationRead,
    EvaluationRunRequest,
    ORMRead,
    RemediationSimulationRequest,
    SimulationRunCreate,
    SimulationRunRead,
    SimulationScenarioCreate,
    SimulationScenarioRead,
    TwinDependencyCreate,
    TwinDependencyRead,
    TwinResourceCreate,
    TwinResourceRead,
    TwinResourceUpdate,
    WhatIfRequest,
)
from app.twin import service
from app.twin.simulation import FAULT_CATALOG, SIMULATION_ASSUMPTIONS, WHAT_IF_TEMPLATES
from app.twin.topology import (
    ASSUMPTIONS as TOPOLOGY_ASSUMPTIONS,
    blast_radius,
    build_twin_graph,
    cascading_failure,
    critical_paths,
    failure_domains,
    resolve_target,
    shared_dependencies,
    topology_payload,
)

router = APIRouter(prefix="/twin", tags=["twin"])


def _bad_request(exc: Exception) -> BadRequestError:
    return BadRequestError(str(exc))


def _dependency_read(dep) -> TwinDependencyRead:
    return TwinDependencyRead.model_validate(dep)


@router.get("/overview", summary="Digital twin and simulation lab overview")
def get_twin_overview(db: DbSession, user: CurrentUser) -> dict:
    return service.get_overview(db)


@router.get("/catalog", summary="Simulation fault catalog and what-if templates")
def get_catalog(user: CurrentUser) -> dict:
    return {
        "faults": FAULT_CATALOG,
        "what_if_templates": WHAT_IF_TEMPLATES,
        "simulation_mode": "sandbox",
        "isolation": "in_memory_copy",
        "touches_production": False,
        "simulated": True,
        "disclaimer": "All simulations run in an isolated in-memory sandbox and never touch production infrastructure.",
        "assumptions": list(SIMULATION_ASSUMPTIONS) + list(TOPOLOGY_ASSUMPTIONS),
    }


# ------------------------------------------------------------------ resources
@router.get("/resources", response_model=list[TwinResourceRead], summary="List twin resources")
def list_resources(
    db: DbSession,
    user: CurrentUser,
    kind: str | None = None,
    failure_domain: str | None = None,
) -> list:
    resources = service.list_resources(db)
    if kind:
        resources = [r for r in resources if (r.kind.value if hasattr(r.kind, "value") else str(r.kind)) == kind]
    if failure_domain:
        resources = [r for r in resources if r.failure_domain == failure_domain]
    return resources


@router.post(
    "/resources",
    response_model=TwinResourceRead,
    status_code=status.HTTP_201_CREATED,
    summary="Add a resource to the digital twin",
)
def create_resource(payload: TwinResourceCreate, db: DbSession, user: CurrentUser):
    return service.create_resource(db, payload, user.id)


@router.patch("/resources/{resource_id}", response_model=TwinResourceRead, summary="Update a twin resource")
def update_resource(resource_id: uuid.UUID, payload: TwinResourceUpdate, db: DbSession, user: CurrentUser):
    return service.update_resource(db, resource_id, payload)


@router.delete("/resources/{resource_id}", status_code=204, summary="Remove a twin resource")
def delete_resource(resource_id: uuid.UUID, db: DbSession, user: CurrentUser) -> None:
    service.delete_resource(db, resource_id)


@router.post("/resources/sync", summary="Sync twin resources from the monitoring target and service registry")
def sync_resources(db: DbSession, user: CurrentUser) -> dict:
    from app.twin.topology import sync_observed_resources

    return sync_observed_resources(db, actor_id=user.id)


# ------------------------------------------------------------------ dependencies
@router.get("/dependencies", response_model=list[TwinDependencyRead], summary="List twin resource dependencies")
def list_dependencies(db: DbSession, user: CurrentUser) -> list:
    return [TwinDependencyRead(**item) for item in service.list_dependencies(db)]


@router.post(
    "/dependencies",
    response_model=TwinDependencyRead,
    status_code=status.HTTP_201_CREATED,
    summary="Add a dependency between two twin resources",
)
def create_dependency(payload: TwinDependencyCreate, db: DbSession, user: CurrentUser):
    try:
        dep = service.create_dependency(db, payload)
    except ValueError as exc:
        raise _bad_request(exc) from exc
    item = next((d for d in service.list_dependencies(db) if d["id"] == dep.id), None)
    if item:
        return TwinDependencyRead(**item)
    return _dependency_read(dep)


@router.delete("/dependencies/{dependency_id}", status_code=204, summary="Remove a twin dependency")
def delete_dependency(dependency_id: uuid.UUID, db: DbSession, user: CurrentUser) -> None:
    service.delete_dependency(db, dependency_id)


# ------------------------------------------------------------------ topology
@router.get("/topology", summary="Interactive topology graph, critical paths and shared dependencies")
def get_topology(db: DbSession, user: CurrentUser) -> dict:
    return topology_payload(build_twin_graph(db))


@router.get("/topology/impact", summary="Blast radius and cascading failure analysis for a target")
def impact_analysis(
    db: DbSession,
    user: CurrentUser,
    target_id: str = Query(..., min_length=1),
    target_type: str = Query(default="resource"),
) -> dict:
    graph = build_twin_graph(db)
    try:
        node_id = resolve_target(graph, target_type, target_id)
    except LookupError as exc:
        raise _bad_request(exc) from exc
    return {
        "target": graph.nodes[node_id].to_dict(),
        "blast_radius": blast_radius(graph, node_id),
        "cascading_failure": cascading_failure(graph, node_id),
        "simulated": False,
    }


@router.get("/topology/shared", summary="Shared dependencies, failure domains and critical paths")
def topology_risks(db: DbSession, user: CurrentUser) -> dict:
    graph = build_twin_graph(db)
    return {
        "shared_dependencies": shared_dependencies(graph),
        "failure_domains": failure_domains(graph),
        "critical_paths": critical_paths(graph),
        "simulated": False,
    }


# ------------------------------------------------------------------ scenarios
@router.get("/scenarios", response_model=list[SimulationScenarioRead], summary="List saved simulation scenarios")
def list_scenarios(db: DbSession, user: CurrentUser) -> list:
    return service.list_scenarios(db)


@router.post(
    "/scenarios",
    response_model=SimulationScenarioRead,
    status_code=status.HTTP_201_CREATED,
    summary="Save a reusable simulation scenario",
)
def create_scenario(payload: SimulationScenarioCreate, db: DbSession, user: CurrentUser):
    return service.create_scenario(db, payload, user.id)


@router.delete("/scenarios/{scenario_id}", status_code=204, summary="Delete a saved simulation scenario")
def delete_scenario(scenario_id: uuid.UUID, db: DbSession, user: CurrentUser) -> None:
    service.delete_scenario(db, scenario_id)


# ------------------------------------------------------------------ simulations
@router.post(
    "/simulations",
    response_model=SimulationRunRead,
    status_code=status.HTTP_201_CREATED,
    summary="Run a sandbox fault simulation",
)
def run_simulation(payload: SimulationRunCreate, db: DbSession, user: CurrentUser):
    try:
        return service.run_simulation(db, payload, user.id)
    except (ValueError, LookupError) as exc:
        raise _bad_request(exc) from exc


@router.get("/simulations", response_model=list[SimulationRunRead], summary="List simulation history")
def list_simulations(
    db: DbSession,
    user: CurrentUser,
    category: SimulationCategory | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> list:
    return service.list_runs(db, limit=limit, category=category)


@router.get("/simulations/{run_id}", response_model=SimulationRunRead, summary="Get a simulation result")
def get_simulation(run_id: uuid.UUID, db: DbSession, user: CurrentUser):
    return service.get_run(db, run_id)


@router.delete("/simulations/{run_id}", status_code=204, summary="Delete a simulation result")
def delete_simulation(run_id: uuid.UUID, db: DbSession, user: CurrentUser) -> None:
    service.delete_run(db, run_id)


@router.post("/what-if", summary="Interactive what-if analysis in the sandbox")
def what_if(payload: WhatIfRequest, db: DbSession, user: CurrentUser) -> dict:
    try:
        return service.run_what_if(db, payload, user.id)
    except (ValueError, LookupError) as exc:
        raise _bad_request(exc) from exc


@router.post("/remediation/compare", summary="Compare remediation plans in the sandbox before execution")
def compare_remediation(
    payload: RemediationSimulationRequest, db: DbSession, user: CurrentUser
) -> dict:
    try:
        return service.run_remediation_comparison(db, payload, user.id)
    except (ValueError, LookupError) as exc:
        raise _bad_request(exc) from exc


# ------------------------------------------------------------------ evaluation and capacity
@router.post("/evaluations/run", summary="Run repeatable sandbox evaluation scenarios")
def run_evaluations(payload: EvaluationRunRequest, db: DbSession, user: CurrentUser) -> dict:
    try:
        return service.run_evaluation(
            db, suite=payload.suite, seed=payload.seed, persist=payload.persist, actor_id=user.id
        )
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.get("/evaluations", response_model=list[EvaluationRead], summary="List stored simulation evaluations")
def list_evaluations(
    db: DbSession,
    user: CurrentUser,
    limit: int = Query(default=100, ge=1, le=500),
) -> list:
    return service.list_evaluations(db, limit=limit)


@router.get("/capacity", summary="Capacity planning over telemetry history and the twin model")
def get_capacity(
    db: DbSession,
    user: CurrentUser,
    growth_percent: float = Query(default=0.0, ge=-50, le=500),
    horizon_days: int = Query(default=30, ge=1, le=365),
    additional_cpu_percent: float = Query(default=0.0, ge=0, le=200),
    additional_memory_percent: float = Query(default=0.0, ge=0, le=200),
    additional_disk_percent: float = Query(default=0.0, ge=0, le=200),
    service_id: uuid.UUID | None = None,
) -> dict:
    additional = {}
    if additional_cpu_percent:
        additional["cpu_usage_percent"] = additional_cpu_percent
    if additional_memory_percent:
        additional["memory_usage_percent"] = additional_memory_percent
    if additional_disk_percent:
        additional["disk_usage_percent"] = additional_disk_percent
    return service.capacity_report(
        db,
        growth_percent=growth_percent,
        horizon_days=horizon_days,
        additional_load=additional,
        target_service_id=service_id,
    )
