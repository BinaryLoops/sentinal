# Milestone 13 — digital operations twin and infrastructure simulation lab

The simulation lab is a **sandbox only**. Every simulation result carries `simulated: true`,
`mode: "sandbox"` and `production_writes: false`. Nothing in this milestone touches a real
binding, runs a real remediation or writes real telemetry; simulated resources are stored
with `is_simulated = true` and are labelled as sandbox models in the UI.

## Reused foundations

The twin builds on existing models instead of duplicating them: the service catalog and
`service_dependencies` (Milestone 3), monitoring targets and metric samples (Milestone 2),
alerts and incidents (Milestones 1–3), remediation plans and policies (Milestone 5),
execution runs and verification (Milestone 6) and predictive capacity data (Milestone 11).
The new tables only hold twin-specific state: `twin_resources`, `twin_dependencies`,
`simulation_scenarios`, `simulation_runs` and `simulation_evaluations` (Alembic revision
`7c3b27a37a89`).

## Infrastructure model (`backend/app/twin/`)

- `topology.py` — `TwinNode` / `TwinEdge` / `TwinGraph` built from twin resources, services
  and service dependencies. Resource kinds cover hosts, containers, services, databases,
  networks, storage and cloud resources; nodes carry capacity, health, criticality,
  failure domain and `is_simulated`. Graph analysis: downstream/upstream traversal, blast
  radius with impact scores, critical paths, shared dependencies, failure domains,
  cascading failure chains, critical services and `sync_observed_resources` (imports
  monitoring targets and services into the twin as observed, non-simulated resources).
- `capacity.py` — utilisation projections from stored metric samples where available and
  from modelled capacity otherwise, exhaustion ETA, headroom, bottlenecks and
  recommendations. Sources are labelled `twin` (observed) or `modelled`.
- `fixtures.py` — deterministic sandbox fixture graph and repeatable evaluation scenarios.

## Simulation engine (`simulation.py`)

Fault kinds: `cpu_saturation`, `memory_pressure`, `disk_exhaustion`, `network_latency`,
`packet_loss`, `app_crash`, `database_unavailable`, `dependency_failure`,
`cascading_degradation` and `workload_growth`. A run applies the fault to the in-memory
graph, propagates degradation along dependency edges with per-edge probability and
criticality weighting, records affected nodes, bottlenecks, propagation paths, candidate
root causes, recovery dependencies, an explicit assumptions list and a minute-by-minute
timeline. The same seed and inputs produce the same result.

What-if analysis resolves controlled templates (database unavailable, host at 95 % CPU,
upstream dependency failure, restart of a shared service, extra workload) into the same
sandbox engine. Remediation simulation (`remediation_sim.py`) compares candidate plans —
including the plan generated for an incident — before execution: expected service impact,
dependency consequences, resource consumption, availability change, propagation and
rollback implications. Its output is an estimate, not a guarantee.

## Evaluation (`evaluation.py`)

Repeatable sandbox scenarios measure detection, correlation, root-cause ranking, predicted
blast radius (precision/recall/F1/accuracy), remediation success, recovery verification,
time to detect and time to resolve. Results are stored in `simulation_evaluations` with
`production_metrics = false` and are never mixed with production metrics.

## API (`/api/v1/twin`)

Overview, fault catalog, resources and dependencies (CRUD plus sync), topology and
impact analysis, shared dependencies, scenarios, simulations (run, history, detail,
delete), what-if, remediation comparison, evaluation run/list and capacity.
RBAC permissions: `twin:read`, `twin:write`, `simulation:read`, `simulation:run`,
`simulation:evaluate`; every route is mapped in `app/security/route_policy.py`.

## Frontend

The **Simulation** page (`/simulation`, `frontend/src/pages/SimulationLabPage.tsx`) has six
tabs: Topology (interactive map, blast-radius preview, sync, add resource/dependency),
Simulate (fault selection, configuration, target, result with impact and propagation),
What-if, Remediation (plan comparison), Capacity and Evaluation (results and history).
Real and simulated resources are visually distinguished with a sandbox badge and
"Sandbox only" notice.

## Security controls

- Explicit simulation mode on every result; no code path calls the execution gateway or
  infrastructure adapters.
- Separate twin tables; simulated resources are flagged and filtered out of blast radius
  by default.
- RBAC on every route (read/write/run/evaluate split) and organization scoping.
- Evaluation metrics are stored separately from production metrics.
- No production credentials are used by the simulator.

## Limitations

- The propagation model is a deterministic heuristic (edge probability + criticality +
  capacity pressure), not a calibrated physical model; results are estimates and must not
  be presented as predictions of real-world outcomes.
- Capacity projections use stored metric samples when present; with little history they
  fall back to modelled capacity and are labelled `modelled`.
- Evaluations run against the sandbox fixture graph, not against live incidents.
- Simulation runs execute inline in the API request, not in a background worker.
