# Milestone 16 Phase 2 — Architecture review and implementation readiness

Status: **Phase 2 planning complete; implementation not started.** Planning and
specification refinement only. No application code, migration, route, schedule,
permission or frontend file was changed, and no dependency was added.

Baseline reviewed: commit `adc286d853e037688217525ec205e8d720db73e0` on `main`.
The Phase 1 documents are preserved unchanged and remain the baseline design:

- [Milestone 16 design](milestone-16-design.md)
- [Data model](milestone-16-data-model.md)
- [REST API specification](milestone-16-api-spec.md)
- [Implementation roadmap and test strategy](milestone-16-implementation-roadmap.md)

Phase 2 companions:

- [Technical specification](milestone-16-phase2-technical-specification.md)
- [Dependency matrix](milestone-16-phase2-dependency-matrix.md)
- [Testing strategy](milestone-16-phase2-testing-strategy.md)
- [Risk register](milestone-16-phase2-risk-register.md)

## 1. Purpose and method

This review answers one question: can M16 be implemented as specified in Phase 1
without architectural ambiguity? It checks the Phase 1 design against the code
that actually exists, classifies what is implementable, simulated or blocked,
records every proposed refinement (PC-01 to PC-11), and keeps all Phase 1
decisions unless a change is justified below.

### 1.1 What was inspected

| Area | Verified in repository | Finding |
|---|---|---|
| Backend modular monolith | `backend/app/{api,services,models,schemas,security,integrations,twin,sre,command}` | FastAPI + SQLAlchemy 2 + Alembic; one router per milestone under `api/v1` |
| Routing and RBAC | `backend/app/api/v1/__init__.py`, `backend/app/security/route_policy.py`, `permissions.py`, `enforcement.py` | Deny-by-default route policy keyed by `<module>.<endpoint_fn>`; route registration table and role sets exist and are permission-tested |
| Current head | `backend/alembic/versions/fa34b07874e6_milestone_15_incident_command_center.py` | M16 migration chains from `fa34b07874e6` |
| Enums | `backend/app/models/enums.py` | Non-native string enums via `str_enum`; no `ALTER TYPE` needed; `TimelineEventType.recovery` exists |
| Incidents and timeline | `backend/app/models/command.py`, `services/command_common.py` | `append_timeline(...)` at `command_common.py:201` returns `(event, inserted)` and supports `idempotency_key` and `source_ref`; `record_audit(...)` at `command_common.py:174` writes `CommandAuditEvent` |
| Security audit | `backend/app/models/security.py`, `services/security_audit.py` | Append-only hash-chained, HMAC-signed `security_audit_events`; `SecurityAuditService.record(...)` and `verify_chain(...)` exist |
| M13 twin | `backend/app/twin/topology.py`, `twin/simulation.py`, `models/twin.py` | `build_twin_graph(db)` (topology.py:163), `blast_radius`, `cascading_failure`, `failure_domains`, `shared_dependencies`, `critical_paths`, `sync_observed_resources`; `run_fault_simulation` (simulation.py:634), `resolve_what_if`, `evaluate_blast_radius_accuracy`; `FAULT_CATALOG` and `FAULT_KINDS` (simulation.py:103); persisted `SimulationScenario`, `SimulationRun`, `SimulationEvaluation` |
| M14 SRE | `backend/app/sre/engine.py`, `services/sre_service.py`, `models/slo.py` | `slos`, `slo_versions`, `slo_budget_snapshots`, burn-rate samples, alerts, incident links, `reliability_reports`; `sre_scheduler.py` loop |
| M15 Command Center | `backend/app/command/`, `services/command_*.py`, `api/v1/command.py` | Timeline, assignments, communications, decisions, handovers, escalations, postmortems and action items; `command_scheduler.py` loop |
| Schedulers | `backend/app/main.py`, `services/sre_scheduler.py`, `command_scheduler.py` | Lifespan asyncio loops with `<name>_scheduler_enabled` and `<name>_scheduler_interval_seconds` (minimum 5 s), per-cycle exception isolation |
| Config | `backend/app/core/config.py` | Pydantic settings, feature flags such as `sre_scheduler_enabled`, `command_scheduler_enabled`, `rate_limit_enabled`, `security_audit_enabled` |
| Integration framework | `backend/app/integrations/framework/{contracts,registry,vault,http,errors}.py` | `Connector` ABC with explicit methods `test_connection`, `health_check`, `sync`, `read`, `notify`, `create_ticket`, `sync_ticket`, `add_comment`; encrypted secret fields via `vault.py` and `core/field_crypto.py` |
| Exchange/notification platform | `backend/app/integrations/platform/{notifications,worker,ticketing,audit,mcp}.py` | Notification topics include `recovery`; dedupe keys; worker retries with backoff; delivery failure is isolated from domain transactions |
| Implemented connectors | `backend/app/integrations/connectors/*.py` | Implemented: `prometheus`, `grafana`, `loki`, `otel_receiver`, `aws`, `azure`, `gcp`, `docker`, `kubernetes`, `linux_host`, `github`, `gitlab`, `ci_cd`, `jira`, `servicenow`, `slack`, `teams`, `smtp`, `webhook`. Catalogue-only (not implemented): `datadog`, `new_relic`, `elastic`, `splunk`, `jira_service_management`, `zendesk`, `freshservice`, `pagerduty`, `opsgenie`, `jenkins`, `argocd`, `ansible`, `windows_host`, `vmware_vcenter`, `database_readonly`, `network_snmp`, `oracle_cloud` |
| Execution gateway | `backend/app/execution/adapters.py`, `services/execution_service.py` | Allowlisted operations for `http_service` and `docker_engine` bindings only; no shell, cloud failover, backup or restore operation |
| AI pipeline | `backend/app/services/ai_investigator.py`, `security/prompt_guard.py` | Optional `LLMClient`, `LLMError`, `LLMUnavailable`, `LLMOutputInvalid`; deterministic default and validated summary only; model has no tools or write path |
| Test harness | `backend/tests/conftest.py` | `TEST_DATABASE_URL`, `Base.metadata.drop_all/create_all` per session, tenant truncate per test, `admin`/`auth`/`client`/`db` fixtures; 252 backend test functions across 16 test modules (18 files including `__init__.py` and `conftest.py`; last recorded run 255 passed); frontend Vitest tests exist (50 tests in 7 files) |
| M9 | `docs/ENGINEERING_STATUS.md` | **NOT IMPLEMENTED** — no reliability, scalability or performance code to reuse |
| M10 | `docker-compose.yml`, `frontend/Dockerfile`, `backend` container config, `docs/ENGINEERING_STATUS.md` | **PARTIAL** — Compose and Dockerfiles exist; Docker runtime was not available on the build host; no backup storage, restore or chaos infrastructure |
| M11 | `backend/app/predictive/`, `services/` predictive code, `models/predictive.py` | Predictive telemetry/risk forecasts exist and are reusable read-only inputs; not a resilience predictor |
| Frontend | `frontend/src/App.tsx`, `components/AppShell.tsx`, `api/endpoints.ts`, `api/types.ts`, `pages/*Page.tsx` | React + Vite + Vitest; 20 existing routes under `ProtectedLayout`; nav and API client patterns established by M14 and M15 |

### 1.2 Limits of this review

- This is a planning phase. No test, build, type check or migration was run to
  prove new behaviour, because no implementation exists yet.
- Commands quoted in the testing strategy and dependency matrix come from the
  repository configuration and earlier verified project runs; they are marked
  as the commands Phase 3 must run, not as results of this phase.
- M9 has no implementation and M10 has no runtime on the build host; the review
  records them as dependencies or gaps rather than assuming they exist.

## 2. Executive summary

- **Readiness verdict: READY FOR PHASE 3 with eleven bounded refinements
  (PC-01 to PC-11).** None changes a Phase 1 business decision.
- All nine modules A–I have a clear owner package, table set and API surface.
  There is no need for a new service, queue, worker process or dependency.
- Two Phase 1 text references name a non-existent helper
  (`append_timeline_event`); the real function is
  `command_common.append_timeline` (PC-01).
- Three small data gaps were found (PC-02, PC-03, PC-04) and two Phase 1
  documents disagree on names (PC-05: the roadmap's backup-verification route
  and some engine file names differ from the design document). The design
  document is authoritative for implementation.
- The execution feasibility boundary holds: nothing in M16 performs a real
  backup, restore, failover, traffic switch, runtime reconfiguration or chaos
  injection. Runtime controls are an attestation register; experiments and
  drills run only on the M13 twin; backups are recorded from external systems.
- The main implementation risks are safety-contract integrity for experiments,
  AI output quality, evidence completeness and the volume of 93 endpoints and
  10 pages in one milestone. They are recorded with mitigations in the risk
  register; none is architectural.

### 2.1 Module readiness

| Module | Responsibility | Readiness | Key dependency | Main Phase 2 note |
|---|---|---|---|---|
| A Reliability posture | Profile, objectives, findings, score, posture report | Ready | M14 `slos`, twin graph | `resolved_at` added (PC-02); `slo_id` delete rule (PC-03) |
| B Dependency and failure analysis | SPOF, shared dependency, failure domain, cycles, blast radius, cascade | Ready | M13 `twin/topology.py` | Read-only over `build_twin_graph`; no twin schema change |
| C Runtime resilience controls | Control register, evidence assessment, recommendation, applied attestation | Ready | Services | No external runtime connector; no "apply" path; `unknown` never compliant |
| D Backup and verification | Policies, runs, verifications, restore validations, compliance | Ready | Attestation API, M13 topology for targets | Execution is external; `record_backup_run` already requires an idempotency key |
| E Recovery orchestration | Recovery plans, dependency-aware steps, guided executions, measurement | Ready | M15 timeline, M14 SLO, M12 notifications | Uses `append_timeline` (PC-01); no execution gateway call |
| F Disaster recovery planning | DR plans, sites, patterns, versions, approval, drills | Ready | M13 simulation for drills | Simulation-only DB check on drills (PC-04); no activation status (PC-07) |
| G RTO/RPO management | Objectives vs measured compliance, gaps, staleness, trends | Ready | Profiles, drills, restore validations, recovery executions | Derived at read time; scheduler raises unmeasured/missed findings |
| H Resilience testing and chaos engineering | Governed simulated experiments, blast-radius limits, abort, events, incident on failure | Ready | M13 `run_fault_simulation`, `FAULT_KINDS` | Simulation-only already enforced; reuse incident service (PC-08) |
| I Resilience intelligence | Advisory insights with deterministic facts, evidence, fallback | Ready | `ai_investigator`, `prompt_guard`, read-only queries | Advisory only; no tools; deterministic fallback; evidence allowlist |

## 3. Phase 1 coverage verification

Checked against the documents on disk, not from memory:

| Phase 1 requirement | Location | Verified |
|---|---|---|
| Nine modules A–I | `docs/milestone-16-design.md` module headings | Present (order A, B, C, F, D, E, G, H, I; all nine content blocks exist) |
| 12 end-to-end workflows with trigger, inputs, validation, state, services, API, DB, permissions, approval, failure, audit, completion | `docs/milestone-16-design.md` "End-to-end workflows (requested 1–12)" | 12 complete blocks; five earlier short sketches relabelled "Sequence sketch" |
| 10 frontend pages | `docs/milestone-16-design.md` frontend table and "Frontend design and page specifications" | 10 rows with purpose, metrics, views, filters, actions, states |
| 21 tables | `docs/milestone-16-data-model.md` tables 1–21 | 21 numbered tables; 8 new enum groups defined |
| 93 endpoints | `docs/milestone-16-api-spec.md` endpoint tables | 93 `GET`/`POST`/`PUT`/`DELETE` rows |
| Seven-component score | design doc scoring section, data model, API spec | Weights 20/20/20/15/10/10/5 sum to 100; subscore keys match everywhere |
| Simulation-only experiments | design doc, data model check constraint, API spec `422 simulation_only_v1` | Present in all three |
| P0–P9 roadmap | `docs/milestone-16-implementation-roadmap.md` | Present with test matrix, risks and definition of done |

Residual Phase 1 inconsistencies found: the helper name (PC-01), `resolved_at`
(PC-02), `slo_id` delete rule (PC-03), drill simulation check (PC-04) and
naming differences between the roadmap and the design document (PC-05). No
table, workflow, page or module is missing.

## 4. Module-by-module review (A–I)

Each module is checked for business responsibility, existing dependencies,
new backend components, data ownership, external integrations, security
boundary, failure scenarios, operational/performance concerns and testability.
The detailed interface, algorithm and workflow contracts are in the
[technical specification](milestone-16-phase2-technical-specification.md).

### A. Reliability posture and objectives

- **Responsibility:** one profile per service (criticality, recovery pattern,
  RTO/RPO targets, business function, impact, owner), finding register,
  deterministic score snapshots, overview and posture report.
- **Reuse:** `services`, `slos` (optional `slo_id` link), `incidents`,
  `twin_resources`, M13 topology, M14 reliability reports (not duplicated; the
  M16 posture report is a separate read endpoint).
- **Reuse decision:** M16 does not create a second SLO engine. `slos` stays the
  availability measurement source; M16 reads budget/attainment through the
  existing M14 service where a numeric availability input is needed.
- **New components:** `app/reliability/{scoring,findings,posture}.py`,
  `services/reliability_profile_service.py`,
  `services/reliability_analysis_service.py`,
  `services/reliability_score_service.py`, four endpoint groups (overview,
  reports, profiles, analyses, findings, scores).
- **Security boundary:** profiles and findings are advisory records. `manage`
  edits profiles; `analyze` runs persisted analyses and scores; `operate`
  transitions findings (resolve, risk-accept, reopen). No external call.
- **Failure scenarios:** missing SLO or missing twin graph must produce
  `data_gaps` and lower confidence, never a fabricated score; a failed
  analysis is stored as `failed` with `error_message` and creates no findings;
  score recompute uses the latest completed inputs and is idempotent on
  `inputs_fingerprint`.
- **Performance:** overview and posture aggregate per organisation; use
  grouped queries and the newest snapshot per service, not per-service loops.
- **Testability:** pure scoring and finding-fingerprint functions are fully
  unit-testable; overview/report are read-only API tests with tenant isolation.

### B. Dependency and failure analysis

- **Responsibility:** topological analytics over the existing digital twin:
  SPOF, unreplicated data stores, shared dependencies, failure-domain
  concentration, dependency cycles, blast radius, cascade depth.
- **Reuse:** `build_twin_graph(db)` (`app/twin/topology.py:163`),
  `blast_radius`, `cascading_failure`, `failure_domains`,
  `shared_dependencies`, `critical_paths`, `service_impact_scores`; graph
  payload limits are enforced before analysis.
- **Boundary decision:** M16 adds analysis and findings on top of the twin
  graph; it does not write to `twin_resources`, `twin_dependencies` or
  `simulation_*` tables. Twin sync remains owned by M13.
- **Failure scenarios:** empty graph → `422` or explicit empty result with
  `data_gaps` (Phase 1: analysis `completed` with zero findings and a gap note,
  never a false `healthy` posture); graph over limits → `422 graph_too_large`;
  unreplicated status unknown → an `evidence_gap` finding, not a guessed SPOF.
- **Legal/ops notes:** no external calls, no topology mutation, deterministic
  output for a fixed `inputs_fingerprint`.
- **Testability:** node/edge fixture graphs cover each finding type, cycles,
  diamond paths, failure domains and the graph-size boundary.

### C. Runtime resilience controls

- **Responsibility:** record which runtime safeguards a service is expected to
  have (timeout, retry, exponential backoff with jitter, circuit breaker,
  bulkhead, rate limit, load shedding, graceful degradation, failover
  coordination), classify evidence as `unknown`, `gap`, `compliant` or
  `not_applicable`, and recommend configuration.
- **Feasibility finding:** no existing connector reads or changes timeout,
  retry, breaker or failover configuration, and the M16 execution boundary
  forbids applying changes. Therefore this module is a register with
  attestation evidence only; detecting and recommending are implemented;
  applying is not.
- **Three-level separation (enforced by tests):** observed evidence →
  assessment; recommendation → advice; applied → human attestation with
  evidence, `applied_by` and `applied_at`. No function in
  `app/reliability/controls.py` or the service may call an execution adapter,
  connector action or shell.
- **Anti-fabrication rule:** `observation_source = unknown` can never produce
  `compliant`; missing evidence produces a `resilience_control_unknown`
  finding after the staleness threshold and never a silent pass.
- **Overlap check:** M11 predictive models forecast capacity/health, not
  safeguards; no overlap. M14 SLO burn-rate alerts measure symptoms, not
  safeguards; linked only through the score.

### D. Backup and verification

- **Responsibility:** backup policies (target, schedule, retention, RPO,
  encryption requirement, verification requirement), runs recorded from
  external backup systems, verifications (including checksum comparison),
  restore validations with derived RTO/RPO and objective result.
- **Feasibility boundary:** SENTINEL does not create, store, copy or restore
  backup payloads or credentials. `artifact_uri` is an opaque reference or
  locator string; no download or preview exists. No storage connector is added.
  Runs are ingested by API call or future connector sync, not executed by
  SENTINEL.
- **Reuse:** `twin_resources` and `services` for targets; `integration_connections`
  optional provenance only; M13 graph for maintenance targets; M15 timeline
  when a failed verification or restore links to an incident.
- **SoD:** recorder of a verification cannot verify it unless the approver
  (`reliability:approve`) overrides with a reason; both paths audited.
- **Overlap check:** M10's Docker deployment has no backup tooling; no overlap.
  M6 remediation actions are not used to run backups.
- **Failure scenarios:** duplicate run for policy + `scheduled_for` is rejected
  by partial unique index; out-of-order ingest is allowed with audit; checksum
  mismatch forces `failed`; backup run without error code raises
  `backup_failed`; missed schedule raises `backup_missed`; RPO exceedance is
  computed from measured point, never claimed if unmeasured.

### E. Recovery orchestration

- **Responsibility:** recovery plans per DR plan/service with ordered,
  dependency-aware steps (`depends_on`, `step_order`), guided executions with
  approval, pause/resume/complete/abort, per-step evidence, derived RTO/RPO and
  objective outcome, incident linkage.
- **Reuse:** `incidents` (existing incident service to create/attach),
  `append_timeline` (`command_common.py:201`) with
  `TimelineEventType.recovery` and `source_ref` idempotency, M12 notifications
  (topic `recovery`), M14 reliability reports for incident reporting, M15
  postmortems and action items for workflow 11.
- **Boundary:** every step is performed by a human or an external runbook;
  `is_automated` is descriptive metadata only and never triggers the execution
  gateway. Baseline: no SENTINEL-initiated failover, command execution or
  infrastructure mutation.
- **Failure scenarios:** step failure marks execution `failed` when required
  (optional steps may be skipped); failed execution creates
  `recovery_step_failed` and links incident timeline; completing before
  required steps are done returns `409`; abandoned executions are flagged by
  scheduler as `aborted` only after explicit stale threshold and audit, never
  auto-completed.
- **Data integrity:** `plan_snapshot` freezes the plan version at execution
  start; later plan edits do not change a running execution.
- **Testability:** DAG validation, readiness propagation, pause/resume,
  idempotent start, concurrent step completion race.

### F. Disaster recovery planning

- **Responsibility:** DR plans (pattern, sites, RTO/RPO, activation criteria,
  runbook summary, owners, cadence, review due), covered services with roles,
  versioned snapshots with approval, retirement, and simulated drills.
- **Patterns:** backup and restore, pilot light, warm standby, hot standby,
  active-active. The module records the chosen pattern and its trade-offs; it
  never switches sites or replicates data.
- **Reuse:** `dr_plan_services` links existing `services`; drills reuse M13
  simulation (`resolve_what_if` / `run_fault_simulation`) and record
  `simulated = true`; a DB check enforces simulation (PC-04).
- **Activation decision (PC-07):** a DR activation is recorded as a recovery
  execution created with an `incident_id` and the DR plan, with the plan
  remaining `approved`; there is no `activated` plan status and no activation
  API that contacts a site. This preserves the control boundary.
- **Failure scenarios:** editing an approved plan creates a new draft version
  and keeps the approved version for execution; approving own submitted
  version is denied; drill for a retired plan is rejected; drill RTO target
  mismatch with plan is a finding (`dr_plan_rto_rpo_mismatch`).
- **Testability:** plan state machine, version immutability, SoD, drill
  completion with provenance, objective missed.

### G. RTO and RPO management

- **Responsibility:** owner-assigned business-aware targets (on the profile),
  measurement from real evidence (drills, restore validations, recovery
  executions), compliance (`met`, `missed`, `unknown`), signed gap, staleness,
  per-service trend.
- **Anti-fabrication:** compliance is computed at read time and never stored;
  an objective with no measurement is `unknown`, not `met`; a tier-default
  target is flagged `is_tier_default = true` until confirmed.
- **Staleness:** measurements older than the configured window set
  `measurement_stale = true` and `data_gaps`; the scheduler raises
  `rto_rpo_unmeasured` for objectives unmeasured for 7 days and
  `rto_rpo_objective_missed` when the newest measurement misses.
- **Overlap check:** distinct from M14 SLO error-budget reporting; M16 exports
  objectives from the profile, not a second SLO table.
- **Failure scenarios:** conflicting measurements in one run → newest
  completed wins by `measured_at`, ties broken by record id deterministically;
  drill with `objective_met` contradictory to achieved/target is recomputed
  from numbers and audited.

### H. Resilience testing and chaos engineering

- **Responsibility:** governed resilience experiments (dependency outage,
  service unavailability, latency injection, network partition, database
  failover simulation) running only on the M13 twin; scope computation,
  preconditions, blast-radius limit, approval policy, abort conditions,
  append-only event log, recovery verification, optional incident creation.
- **Feasibility:** `FAULT_KINDS` (simulation.py:103) feeds validation of
  `fault_kind`; the engine maps experiment type to an allowlisted fault kind
  and target type. Simulation is an existing capability; real chaos injection
  does not exist and is out of scope.
- **Safety controls:** API rejects `simulated: false` (`422
  simulation_only_v1`); DB check enforces `simulated IS TRUE`; blast-radius
  limit recomputed against frozen scope at start (`422
  blast_radius_limit_exceeded`); failed precondition (`409`); approval policy;
  requester cannot approve; abort on request or condition; every transition
  and tick appended to events.
- **Incident creation:** `complete` with `create_incident: true` on a failed or
  aborted run creates one incident idempotently through the existing incident
  service, appends one timeline event with `source_ref`, and sends
  notifications after commit (PC-08).
- **Overlap check:** M13 `simulation_runs` remain the generic what-if record;
  experiments are the governed, audited workflow and link to the run id in
  evidence. No duplication of the simulator itself.
- **Testability:** simulation is deterministic enough for boundary tests;
  abort-condition evaluation and event sequence are directly unit-testable.

### I. Resilience intelligence

- **Responsibility:** advisory insights of eight types (explain propagation,
  weak dependencies, predict risk, recommend recovery plan, recommend runtime
  controls, summarize test results, recurring recovery failures, summarize
  posture) produced from deterministic facts and evidence, narrated by the
  existing LLM pipeline when available and by a deterministic template
  otherwise.
- **Reuse:** `ai_investigator.py` (`LLMClient`, `resolve_llm_config`,
  `create_llm_client`, `LLMUnavailable`), `security/prompt_guard.py`,
  `investigations` table for audit-style provenance (M16 has its own
  `reliability_insights` table and does not write into `investigations`).
- **Feasibility:** `LLMClient` is optional and may be unconfigured; fallback
  must be the default-safe path. Generation is synchronous in the request with
  a bounded timeout and falls back on any model error; no background queue
  required.
- **Boundary:** insights cannot call tools, execute actions, approve, mutate
  findings/scores/plans/executions/experiments/incidents, or request
  connectors. They write only one `reliability_insights` row. Recommendations
  are advice for a human and carry `reliability:manage`/`approve` work for the
  human to perform.
- **Prompt safety:** deterministic facts and allowlisted evidence only; no
  secrets, credentials, raw backup payloads or cross-tenant data; prompt guard
  on inputs; output schema-validated; unknown evidence citations removed and
  `partial_evidence = true`.
- **Testability:** mock model success/invalid/timeout/`LLMUnavailable`; prompt
  guard injection text; no-mutation snapshot tests; identical facts for
  identical inputs.

## 5. Overlap and simplification review (M9–M15)

| Existing capability | M16 relationship | Decision |
|---|---|---|
| M14 `slos`, error budgets, burn-rate alerts, `reliability_reports` | Availability measurement and SLO reports | **Reuse read-only**; no second SLO store; M16 score reads M14 where available |
| M13 twin topology and simulator (`simulation_runs`) | Dependency graph, blast radius, drill and experiment engine | **Reuse**; no changes to twin tables; experiment stores `run_id` reference in evidence |
| M15 incident timeline, escalation, postmortems, action items | Linking recovery/DR failures and post-recovery review | **Reuse**; timeline event via `append_timeline`; postmortem actions linked by reference, not duplicated |
| M12 connector framework, execution gateway, notification platform | External evidence ingestion and notification | **Do not expand execution scope**; notifications via existing topic `recovery` |
| M11 predictive models | Forecasts of capacity/risk | **Reuse as optional input**; does not replace deterministic resilience score |
| M6 remediation and M5 execution | Remediation decisions and allowlisted HTTP/Docker operations | **Not used for backups, restores, failovers or chaos**; recovery steps are guided only |
| M7 orchestrator | Task leasing and queueing | **Not expanded** for M16; schedulers follow the in-process lifespan pattern |
| M10 Compose/Docker | Deployment | **Partial**; M16 adds no infrastructure deployment code; documentation notes no local runtime evidence |

Simplifications adopted:

- One service package per domain (`reliability_*_service.py`) rather than one
  per table; pure rules stay in `app/reliability/`.
- Evidence listing is a read-time projection over existing tables; no
  `evidence` table and no duplicated audit store.
- DR activation reuses recovery execution and incident linkage rather than a
  new activation entity (PC-07).
- No new background worker; all periodic work is one `reliability_scheduler.py`
  loop following the M14/M15 pattern with an enabled flag and interval.

## 6. Data-model review

The 21-table model is implementable on the existing SQLAlchemy + Alembic stack:
UUID primary keys, `organization_id` tenancy, `str_enum` VARCHAR(32) columns,
JSONB for evidence/parameters/snapshots, partial unique indexes for
idempotency and checks for safety invariants. Conventions come from
`backend/app/db/base.py` and the M14/M15 migrations.

### 6.1 Table-by-table verdict

| # | Table | Purpose and key relationships | Constraints and indexes | Lifecycle / retention | Verdict |
|---|---|---|---|---|---|
| 1 | `service_reliability_profiles` | One profile per service; `service_id` FK `services`; optional `slo_id` FK `slos`; RTO/RPO targets, criticality, recovery pattern, owner, business fields, `version` | Unique `(organization_id, service_id)`; version optimistic lock; `slo_id` delete rule **PC-03** | Cascade with service; versions are separate rows | Approve with PC-03 |
| 2 | `service_reliability_profile_versions` | Append-only snapshot per profile update | Unique `(profile_id, version)`; FK profile CASCADE | Indefinite; cascade with profile | Approve |
| 3 | `reliability_analyses` | Persisted analysis request and result (type `dependency_graph`, `spof`, `blast_radius`, `cascade`, `failure_domain`, `posture`, `score`); `inputs_fingerprint`; `result` JSONB | Partial unique `(organization_id, idempotency_key)`; index `(organization_id, analysis_type, created_at desc)` | 180 days retention by scheduler | Approve |
| 4 | `reliability_findings` | Deduplicated problems; fingerprint over type, target type, target ref; evidence, data gaps, status, risk acceptance | Unique `(organization_id, fingerprint)`; index status/severity/service; **missing `resolved_at` (PC-02)** | 24 months after close; stale candidates reported, not auto-resolved | Approve with PC-02 |
| 5 | `resilience_score_snapshots` | Per-service score, grade, confidence, seven subscores, weights, inputs, data gaps, inputs fingerprint | Index `(organization_id, service_id, computed_at desc)`; unique `(service_id, inputs_fingerprint)` per method version | 180 days pruning; newest retained for overview | Approve |
| 6 | `dr_plans` | DR plan: pattern, sites, RTO/RPO, activation criteria, runbook summary, external dependencies, owner, version, approved version pointer, review/drill cadence | Status check; version; FK `approved_version_id` SET NULL | Indefinite; retired plans kept | Approve |
| 7 | `dr_plan_services` | Covered services with `role_in_plan` | Unique `(dr_plan_id, service_id)`; FKs cascade plan, restrict/delete service | Cascade with plan | Approve |
| 8 | `dr_plan_versions` | Immutable approved/submitted snapshots; submitter and approver | Unique `(dr_plan_id, version)`; no self-approval check | Indefinite | Approve |
| 9 | `recovery_drills` | Simulated drill: type, scenario, targets, achieved RTO/RPO, objective, provenance, evidence | `simulated` boolean; **add check `simulated IS TRUE` (PC-04)** | Indefinite | Approve with PC-04 |
| 10 | `backup_policies` | Target, schedule cron/timezone, retention, RPO, verification settings, grace, status, next expected, last success, owner | Unique name per org; version; cron validated in engine | Indefinite (retired kept) | Approve |
| 11 | `backup_runs` | Recorded external run: status, trigger, scheduled_for, duration, size, artifact locator, external ref, verification state, error, recorded_by, `idempotency_key` | Partial unique scheduled run per policy/slot; partial unique `(organization_id, idempotency_key)`; API endpoint already requires idempotency | 24 months | Approve |
| 12 | `backup_verifications` | Verification result with method, verdict, checksum observed, evidence ref, actor | Partial unique `(organization_id, idempotency_key)`; index run; SoD service rule | With run retention | Approve |
| 13 | `restore_validations` | Restore drill record: isolated target, consistent point, failure declared, RTO/RPO targets/achieved, objective, checks, results, evidence | Index service/run/drill; idempotency key | Indefinite (evidence) | Approve |
| 14 | `recovery_plans` | Plan per DR plan/service with status, version, estimates, activation conditions | Unique `(dr_plan_id, service_id, version)` per design; status check | Indefinite | Approve |
| 15 | `recovery_steps` | Ordered DAG steps: `depends_on`, optional/automated flags, required permission, validation criteria, optional links to M6/M15 | Unique `(recovery_plan_id, step_order)`; FK plan CASCADE | With plan | Approve |
| 16 | `recovery_executions` | Guided execution: mode, status, plan snapshot, drill/incident links, failure declared, pause/abort, derived RTO/RPO, objective | Partial unique idempotency; status check; incident FK SET NULL | Indefinite; audit evidence | Approve |
| 17 | `recovery_step_executions` | Per-execution step state: status, outcome, notes, evidence, attempts | Unique `(execution_id, step_id)` per design; FK execution CASCADE | With execution | Approve |
| 18 | `service_resilience_controls` | Safeguard register per service/type/target; expectation, observed, source, status, recommendation, applied attestation | Unique `(org, service, type, target_ref)`; checks applied evidence and actor | Cascade with service | Approve |
| 19 | `resilience_experiments` | Governed simulated experiment: type, fault kind, target, scope, preconditions, blast limit, approval policy, status, abort conditions, verification, evidence | `simulated IS TRUE`; no self-approval; blast-radius shape; partial unique idempotency | Indefinite | Approve |
| 20 | `resilience_experiment_events` | Append-only event log with per-experiment `seq` | Unique `(experiment_id, seq)`; index `(org, experiment_id, seq)` | With experiment | Approve |
| 21 | `reliability_insights` | Advisory insight: type, status, scope, deterministic facts, evidence, narrative, recommendations, uncertainty, limitations, `partial_evidence`, AI metadata, degraded reason | Partial unique idempotency; completion output check; history indexes | 12 months pruning | Approve |

### 6.2 Cross-table invariants and lifecycle review

- **Tenant isolation:** every table has `organization_id NOT NULL`; every
  service query filters on it and every reference lookup (service, resource,
  plan, drill, experiment, SLO, incident, user) must also be tenant-scoped.
  Cross-tenant id in a body is `404`/`422` per existing pattern, never silently
  linked.
- **Delete and retention rules:** deleting a service cascades profile, controls
  and plan links and sets nullable references to NULL; drill, execution,
  experiment and verification history is never deleted by a service deletion.
  This preserves audit evidence while keeping tenant deletion complete.
- **Finding lifecycle:** findings are keyed by fingerprint and upserted on
  analysis; resolved findings that reappear are reopened with an audit event
  and `occurrence_count` increment; no automatic resolution. `resolved_at`
  (PC-02) is set on resolve and risk-accept, cleared on reopen, and drives
  retention and "time to resolution" metrics.
- **Risk acceptance:** requires `risk_accepted_until` in the future and a
  non-empty reason; expired risk acceptance is surfaced by overview and a
  finding is reopened or flagged by the scheduler; an expired acceptance never
  hides a gap.
- **State machines:** all transitions are enforced in service code with
  optimistic `version`/status guards and conflict errors (`409`), not only in
  UI. Every entity with a status column has an explicit transition table in
  the technical specification.
- **Immutability:** version snapshots (`service_reliability_profile_versions`,
  `dr_plan_versions`), `resilience_experiment_events`, verifications and
  restore validations are append-only; update/delete APIs do not exist.
- **Evidence size:** JSONB evidence fields are validated at the schema
  boundary to 64 KB (16 KB for experiment event data) to bound row size and
  response size.
- **Unresolved detail:** `recovery_steps.linked_remediation_action_id` and
  `linked_command_template_id` are nullable references to M6/M15 entities with
  no FK across feature modules or with tenant-validated FK as the migration
  decides; they are descriptive links only and never trigger execution.

### 6.3 Scoring model validation

| Check | Result |
|---|---|
| Weights sum | Availability 20 + Redundancy 20 + Backup coverage 20 + Recovery readiness 15 + Dependency resilience 10 + Runtime resilience controls 10 + Observability 5 = 100 |
| Grade boundaries | A >= 85, B >= 70, C >= 55, D >= 40, F < 40; no overlap or gap |
| Subscore names | Identical in design, data model and API spec (`runtime_resilience_controls` included) |
| Missing inputs | Each component has an explicit fallback: evidence gap lowers confidence and is listed in `data_gaps`; a missing component contributes its weight to missing weight |
| Confidence | `low` when missing weight > 30; otherwise `medium`/`high` per Phase 1 |
| Stability | Score is deterministic from `inputs_fingerprint`; same inputs produce the same subscores and do not create a new snapshot |
| Anti-fabrication | A service with no data never receives a passing grade; it receives `data_gaps` and low confidence (or no score when minimum inputs are absent) |
| Headroom | Weights are data in `method_version = "resilience-v1"`; a future v2 can be added without rewriting snapshots |

Scoring is validated as sound. No change to weights is proposed.

## 7. API and workflow review

### 7.1 Endpoint inventory check

The endpoint catalogue was counted on the final Phase 1 file: **93 endpoints**
(77 in the original design plus 16 added for controls, experiments, objectives,
insights and evidence). Every endpoint has a method, path, permission, endpoint
function and purpose; unsafe `POST` endpoints carry idempotency where Phase 1
marked `yes`. The per-endpoint dependency matrix is in the
[dependency matrix](milestone-16-phase2-dependency-matrix.md).

Group counts:

| Group | Endpoints | Notes |
|---|---|---|
| Overview and reports | 2 | Read-only aggregates |
| Service reliability profiles | 7 | Version snapshot, optimistic locking |
| Reliability analyses and dependency/failure analysis | 7 | Persisted analysis and read-time analytics |
| Findings | 8 | Lifecycle with reason-required transitions |
| Resilience scores | 4 | Score read and recompute |
| DR plans | 9 | Submit, approve, retire, version history |
| Recovery drills | 6 | Simulated only (PC-04) |
| Backup policies, runs, verifications and restores | 17 | Ingest + SoD verification |
| Recovery plans | 6 | Plan and step editing |
| Recovery executions | 11 | Guided execution; idempotent start |
| Service resilience controls | 2 | Upsert by control type and target |
| Resilience experiments (simulation only) | 8 | Approve, start, abort, complete, events |
| RTO/RPO objectives | 2 | Derived compliance |
| Resilience insights (advisory) | 3 | Advisory only |
| Recovery evidence | 1 | Read-time projection |
| **Total** | **93** | Counted from the API spec endpoint tables |

### 7.2 API review findings

| Check | Result |
|---|---|
| Permissions | Five new permissions (`reliability:read`, `reliability:manage`, `reliability:analyze`, `reliability:operate`, `reliability:approve`) mapped onto the existing role sets; no new role |
| Default deny | Every route function must be registered in `ROUTE_POLICY`; deny-by-default enforcement exists in `security/enforcement.py`; test must assert 93/93 coverage |
| Idempotency | Required on all creation/transition endpoints except pure reads and upserts keyed by natural key; replay returns original result, different body returns `409 idempotency_conflict` |
| Pagination | Existing `Page` shape with `limit` (default 50, max 200) and `offset`; evidence endpoint max 200 |
| Errors | Existing `AppError` envelope `{"error": {code, message, details}}`; new codes `simulation_only_v1` (422) and `blast_radius_limit_exceeded` (422) |
| State restrictions | Transitions validated by status/version guard; invalid transition is `409` with `current_status` and `action` |
| Background jobs | None in M16 requests; reports and insights are computed synchronously or by scheduler ticks; experiment simulation runs synchronously in `start`/tick calls and persists events |
| Audit | Every mutation records `reliability.*` security audit entry with actor, org and resource; incident-linked events also write `CommandAuditEvent` through M15 helpers |
| Naming consistency | The roadmap route `/reliability/backups/:runId/verification` differs from the design route `/reliability/backups/verification`; design is authoritative (PC-05) |
| Draft endpoints | Parameter/body schemas for the 16 new endpoints exist in the API spec; detailed validation rules are fixed in the technical specification |

### 7.3 Twelve-workflow validation

Each workflow is validated here for completeness against the Phase 1 ten
aspects; full step-level contracts are in the technical specification §8, and
scenarios are in the testing strategy §7.

| # | Workflow | Trigger and actors | States and core transitions | Failure paths covered | Verdict |
|---|---|---|---|---|---|
| 1 | Service reliability assessment | Operator/system opens overview or runs analysis (`analyze`/`operate`) | Analysis queued→running→completed/failed; profile upsert; findings upsert; snapshot write | Missing SLO/twin data → `data_gaps`; analysis failure stored; no false score | Valid |
| 2 | Dependency failure and blast-radius analysis | User selects target or requests analysis (`read`/`analyze`) | Read-time analytics or persisted analysis; finding upsert | Graph too large `422`; empty graph gap; unknown target `404` | Valid |
| 3 | Backup creation, result ingestion and verification | Operator records run + verifier verifies or approver overrides (`operate`, `approve`) | Policy active→paused→retired; run scheduled→running→succeeded/failed; verification pending→passed/failed | Duplicate slot; checksum mismatch; self-verify denied unless approve; failed run finding | Valid |
| 4 | Backup restore drill | Operator creates and completes restore validation (`operate`) | pending→in_progress→passed/failed/inconclusive | Failure declared before/after, RTO/RPO derived, optional drill link, `restore_validation_failed` | Valid |
| 5 | DR plan creation and approval | Author creates, submits; approver approves (`manage`, `approve`) | draft→submitted→approved; edit after approval creates new draft version; retire | Self-approval denied; stale review; missing services; `dr_plan_missing` | Valid |
| 6 | DR activation | Incident or operator initiates guided activation (`operate`) | Recovery execution planned→awaiting_approval/in_progress→completed/failed/aborted; DR plan stays approved | No real failover; requires incident link; approval where configured; timeline event | Valid with PC-07 |
| 7 | Recovery orchestration and verification | Operator starts/advances execution, completes steps (`operate`, `approve` where required) | Execution/step transitions; optional vs required failures; completion derives RTO/RPO | Premature complete `409`; failed step; paused/aborted; idempotent replay | Valid after PC-01 |
| 8 | RTO/RPO compliance assessment | Dashboard query; scheduler tick | No state on objectives; findings `rto_rpo_unmeasured` / `rto_rpo_objective_missed` | Unknown not met; stale measurement; tier-default flagged; contradictory numbers recomputed | Valid |
| 9 | Controlled resilience test | Operator creates/starts, approver approves (`operate`, `approve`) | draft / awaiting_approval→approved→running→completed/failed/aborted; events seq | `simulated:false` 422; blast limit 422; precondition 409; abort condition; approval policy | Valid |
| 10 | Resilience test failure and incident creation | `complete` with `create_incident: true` on failure/abort (`operate`) | Experiment terminal; incident created; timeline event | Idempotent replay creates one incident; `false` creates none; notification failure isolated | Valid with PC-08 |
| 11 | Post-recovery incident review | Responder completes postmortem and actions in M15, links recovery evidence (`read` in M16) | M15 postmortem states; M16 execution/drill/evidence read | Missing evidence listed as gap; action items linked to findings and tracked to resolution | Valid |
| 12 | Reliability posture improvement tracking | Finding resolved/risk-accepted, new score computed, overview and trend | Finding open→acknowledged/resolved/risk_accepted→reopened; new snapshot when fingerprint changes | Recurrence reopens; expired acceptance; trend shows before/after in evidence | Valid |

## 8. Integration and execution feasibility

Classification required by the notes: **A** can be implemented with existing
reusable features, **B** requires adaptation/extension, **C** is feasible only
as simulation/workflow metadata, **D** is blocked/out of scope.

| Capability | Class | Evidence / boundary |
|---|---|---|
| Service inventory, tiers, ownership | A | `services` table and API |
| SLO availability input | A | M14 `slos` and SRE service |
| Dependency graph, SPOF, blast radius, cascade, failure domains | A | `twin/topology.py` graph functions |
| Fault simulation for drills and experiments | A | `run_fault_simulation`, `FAULT_KINDS` (simulation.py:103) |
| Incident creation and timeline events | A | Incident service + `append_timeline` (`command_common.py:201`) |
| Notifications | A | M12 notification topic `recovery` |
| Security audit chain | A | `SecurityAuditService.record` and `verify_chain` |
| Cron schedule evaluation | B | No cron library in `backend/pyproject.toml`; implement a bounded five-field parser in pure engine with unit tests; no new dependency |
| Connector evidence for controls (read-only telemetry) | B | Can record `telemetry_evidence` from authorized sync summaries manually/existing probe data; no new connector action; no runtime reconfiguration |
| Backup run ingestion | B | API ingest plus optional manual evidence; no storage connector |
| DR activation as guided execution | C | Recorded workflow only; no failover API, no cloud site switch |
| Runtime control detection/recommendation | C | Attestation + evidence register; no configuration read/write integration |
| Runtime control application | D | Forbidden by boundary; not implemented |
| Backup creation/restore execution | D | External system; SENTINEL records evidence only |
| Chaos injection on real infrastructure | D | Out of scope; simulation only |
| Cloud failover, traffic switching, restore automation | D | Out of scope; no connector or adapter capability |

No capability was misclassified as automatable: the only existing execution
allowlist is HTTP service and Docker operations in `execution/adapters.py`,
and M16 does not call it.

## 9. Security and resilience review

### 9.1 Control review

| Area | Control in design | Verification required in Phase 3 |
|---|---|---|
| RBAC | Five permissions, permission per endpoint, existing roles only | Route policy completeness test for 93/93; per-role allow/deny tests |
| Separation of duties | Plan approval, execution approval, drill/verification override, experiment approval | Requester/submitter cannot approve; override requires `approve` and reason; audit both attempts |
| Tenant isolation | `organization_id` on every table and query | Cross-tenant read/write tests for each entity group |
| Simulation boundary | `simulated IS TRUE` checks, API `422 simulation_only_v1` | API and direct DB constraint tests |
| Blast radius | Limit stored, frozen scope, re-checked at start | Boundary tests equal and over limit |
| Advisory AI | No tools, no write path; facts and evidence stored separately | No-mutation snapshot test; prompt-injection test; fallback test |
| Evidence integrity | Append-only events, versions, verifications; hash-chained security audit | Audit entries for every mutation; chain verifies |
| Secrets | No credentials in evidence fields; secret-pattern rejection on JSON input | Injection of token-like strings rejected |
| Backup safety | No payload storage, no credential fields, opaque locator only | Schema checks and tests that no payload content is accepted |
| Recovery safety | Guided steps only; `is_automated` descriptive | Code review + test that no execution adapter is imported by reliability services |
| Retention and deletion | Defined retention windows; service cascade limited to non-audit data | Retention and cascade tests |

### 9.2 Abuse cases

| Abuse case | Vector | Control | Test |
|---|---|---|---|
| Run real chaos under the experiment form | `simulated: false` or manipulated body | Schema rejection + DB check + engine guard | Rejected with 422 and DB error in service test |
| Self-approve own plan/experiment/execution | Direct POST | Service SoD check | 403 for requester; approver succeeds |
| Cross-tenant reference injection | Foreign service/incident id in body | Tenant-scoped reference validation | 404/422 tests |
| Prompt injection via telemetry or service name | Evidence narrative text | Prompt guard + fact/evidence separation + output validation | Injection fixture neutralised; no mutation |
| Fabricated compliance | `unknown` evidence or manual attestation | Assessment rules; applied is separate | Tests prove unknown never compliant and applied does not change status |
| Timeline/audit forgery | Duplicate or edited event | Append-only, idempotency keys, audit chain | Replay returns existing; chain detects tampering |
| Incident spam from experiments | Repeated `complete` | Idempotency and terminal state | One incident; replay returns same result |
| Data overexposure | Evidence list without tenant filter | Query scoping and request context | Cross-tenant evidence absent |

## 10. Proposed changes (PC log)

These are the only changes to Phase 1 semantics. Each is bounded and does not
alter module boundaries, tables count, endpoint count, permissions or safety
policy.

| ID | Change | Reason | Impact | Phase 1 docs |
|---|---|---|---|---|
| PC-01 | Implementation references `command_common.append_timeline` (returns `(event, inserted)`), not `append_timeline_event` | The named helper does not exist; real function at `backend/app/services/command_common.py:201` | Technical spec and tests use real signature; no behaviour change | Design doc mentions old name; preserved as baseline, corrected here |
| PC-02 | Add nullable `reliability_findings.resolved_at` and index `(organization_id, status, resolved_at)` | 24-month post-close retention and resolution trend need a closed timestamp | One extra nullable column in M16 migration | Data-model table 4 |
| PC-03 | Explicit FK `service_reliability_profiles.slo_id → slos.id ON DELETE SET NULL` | Future SLO deletion must not be blocked; profiles survive without SLO | Migration FK rule explicit | Data-model table 1 |
| PC-04 | Add check `ck_recovery_drills_simulation_only (simulated IS TRUE)` | Drills are simulation-only like experiments; enforce at DB | Migration check | Data-model table 9 |
| PC-05 | Implementation follows the design document's canonical names: frontend routes `/reliability/backups/verification` (not the roadmap's `/reliability/backups/:runId/verification`) and engine files `constants.py`, `dependency_analysis.py`, `backup_checks.py`, `rto_rpo.py` (not ad hoc names) | Phase 1 roadmap and design disagree in two places; the design is the normative architecture | Frontend route and engine module names fixed | Roadmap P6 routes; design frontend and engine sections |
| PC-06 | No new connector capabilities; backup/restore/chaos/control application remain external via evidence | Framework connector methods are read/sync/notify/ticket only; boundary rule | None | Design doc modules C, D, H |
| PC-07 | DR activation is a recovery execution linked to a DR plan and incident; no new plan status or activation API | Preserves no-failover boundary and existing state design | Workflow 6 clarified | Design doc workflow 6 |
| PC-08 | `complete_experiment` creates incident inside the transaction through the existing incident service and appends one timeline event with `source_ref`; notifications after commit | Reuse existing incident path; avoid duplicates and partial writes | Workflow 10 clarified | Design doc workflows 9–10 |
| PC-09 | Evidence list is a read-time projection over nine entity sources with max 200 items; no evidence table | No duplicate audit store; bounded response | None | API spec evidence |
| PC-10 | Route policy registration keyed `reliability.<function>` for all 93 endpoints; test asserts 93/93 | Default-deny policy requires explicit entry per route | Test only | Roadmap P3/P8 |
| PC-11 | Scheduler retention routine implements every row of the data-model retention table (analyses, snapshots keep newest, closed findings, backup runs and children, insights); the design tick list names only snapshots and insights | Two Phase 1 sections describe the same retention differently | No behaviour change; one routine driven by `constants.py` | Data-model retention; design scheduler list |

Open assumptions and decisions that need owner confirmation at Phase 3 start
are listed in the [risk register](milestone-16-phase2-risk-register.md) §5.

## 11. Review verdict

M16 Phase 2 is **ready to enter Phase 3 (P0–P1)**. Phase 1 is consistent and
implementable without a new service, dependency, queue or connector. The eleven
refinements are small and recorded; none changes the boundary that SENTINEL
records, verifies and simulates but never executes infrastructure changes.
