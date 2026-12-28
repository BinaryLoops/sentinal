# Milestone 16 Phase 2 — Technical specification

Status: **Phase 2 planning complete; implementation not started.** This is the
engineering-ready specification for Phase 3 (P0–P9). It refines, and does not
replace, the Phase 1 baseline:

- [Design](milestone-16-design.md) · [Data model](milestone-16-data-model.md) ·
  [API specification](milestone-16-api-spec.md) ·
  [Roadmap](milestone-16-implementation-roadmap.md)
- [Architecture review](milestone-16-phase2-architecture-review.md) defines the
  eleven refinements PC-01 to PC-11 used here.
- [Dependency matrix](milestone-16-phase2-dependency-matrix.md),
  [Testing strategy](milestone-16-phase2-testing-strategy.md) and
  [Risk register](milestone-16-phase2-risk-register.md).

No code exists yet; every path under "new" is a Phase 3 target.

## 1. Architectural decisions fixed for implementation

| Decision | Value |
|---|---|
| Deployment shape | In-process modules of the existing FastAPI modular monolith; no new service, worker, queue or package |
| New runtime dependencies | None. Cron parsing and schedule evaluation are implemented in-house; time zones use `zoneinfo` |
| Feature surface | 5 new permissions, 21 tables, 93 endpoints, 10 frontend pages, 1 scheduler loop |
| Module codes | A posture, B dependency/failure analysis, C runtime controls, D backup, E recovery orchestration, F DR planning, G RTO/RPO, H resilience testing, I insight intelligence |
| Scoring method | `resilience-v1`, seven weights 20/20/20/15/10/10/5 |
| Simulation boundary | Drills and experiments are simulation-only (`simulated IS TRUE`); no execution adapter call anywhere in M16 |
| AI boundary | Advisory only, structured facts separated from narrative, deterministic fallback, no tools or write actions |
| Baseline helper | Incident timeline writes use `command_common.append_timeline` (PC-01); incident creation uses the existing incident service (PC-08) |
| Evidence | Read-time projection over existing tables (PC-09); no evidence table |
| New tables/columns | 21 tables plus `reliability_findings.resolved_at` (PC-02) and the explicit FK/check refinements PC-03, PC-04 |

## 2. Backend layout and interfaces

### 2.1 Target files

| Layer | Existing reused | New in Phase 3 |
|---|---|---|
| Pure domain logic | `app/twin/simulation.py`, `app/twin/topology.py`, `app/sre/engine.py`, `app/command/escalation.py` | `app/reliability/{__init__,constants,scoring,dependency_analysis,backup_checks,rto_rpo,recovery_steps,controls,experiments,insights}.py` (the exact file list fixed in Phase 1 design, PC-05) |
| Models | `models/{service,slo,twin,command,enums}.py` | `models/reliability.py`; enum additions in `models/enums.py`; import in `models/__init__.py` |
| Schemas | `schemas/common.py` | `schemas/reliability.py` (request/response models, validators) |
| Services | `services/{command_common,ai_investigator,incident_service,sre_service}.py`, `integrations/platform/notifications.py` | `services/{reliability_profile_service,reliability_analysis_service,reliability_score_service,reliability_finding_service,dr_plan_service,backup_service,restore_service,recovery_service,experiment_service,reliability_insights_service,reliability_scheduler}.py` |
| API | `api/v1/__init__.py` | `api/v1/reliability.py` (all 93 routes) |
| Security | `security/{permissions,route_policy,enforcement,prompt_guard}.py` | 5 `Permission` members, role-set additions, 93 route-policy entries |
| Migration | Alembic chain from `fa34b07874e6` | `alembic/versions/<rev>_milestone_16_reliability_resilience_dr.py` |
| Config | `core/config.py` | 2 settings (§9) |
| Frontend | `api/endpoints.ts`, `api/types.ts`, `components/AppShell.tsx`, `App.tsx`, pattern of `pages/SREPage.tsx` | `reliabilityApi` in `api/endpoints.ts`, types in `api/types.ts`, `pages/Reliability*.tsx`, `components/reliability/*` (§11) |

### 2.2 Module responsibilities

| Module | Main responsibility | Pure engine module | Service |
|---|---|---|---|
| A | Profiles, analysis orchestration, score and findings | `scoring.py`, `constants.py` | `reliability_profile_service`, `reliability_analysis_service`, `reliability_score_service` |
| B | Graph analytics and findings | `dependency_analysis.py` (graph rules, severity mapping), `constants.py` | `reliability_analysis_service` |
| C | Control register assessment | `controls.py` | `reliability_profile_service` (control methods) |
| D | Backup policies, run ingest, verification, restore validation, schedule | `backup_checks.py` (cron, compliance) | `backup_service`, `restore_service` |
| E | Recovery plans, step DAG, executions | `recovery_steps.py` | `recovery_service` |
| F | DR plans, versions, drills | `rto_rpo.py` (drill measurement), `backup_checks.py` | `dr_plan_service` |
| G | Objectives and trend | `rto_rpo.py` | `reliability_profile_service`, `reliability_score_service` read methods |
| H | Experiments and events | `experiments.py` | `experiment_service` |
| I | Insights | `insights.py` | `reliability_insights_service` |

Layering rule (matches M14/M15): route → schema validation → service (owns
transaction and authorization context) → pure engine functions (no DB, no I/O)
→ models. Pure engine functions take plain dataclasses/dicts and return plain
structures so they can be unit-tested without a session.

### 2.3 Engine version constants

| Constant | Value | Used in |
|---|---|---|
| `SCORE_METHOD_VERSION` | `resilience-v1` | `resilience_score_snapshots.method_version` |
| `ANALYSIS_ENGINE_VERSION` | `analysis-v1` | `reliability_analyses.engine_version` |
| `INSIGHT_TEMPLATE_VERSION` | `insight-v1` | prompt/template and fact builder provenance in evidence |
| `OBJECTIVE_STALE_HOURS` | 168 (7 days) | staleness and `rto_rpo_unmeasured` (config-overridable) |

## 3. Security integration specification

Permissions added to `Permission` in `app/security/permissions.py`:

| Permission | Role sets |
|---|---|
| `reliability:read` | `_READ_ONLY` (includes viewer, security_auditor), `_OPERATIONS`, `_SRE_LEAD`, `_RESPONDER`, `_ADMIN` |
| `reliability:manage` | `_OPERATIONS`, `_SRE_LEAD`, `_ADMIN` |
| `reliability:analyze` | `_OPERATIONS`, `_SRE_LEAD`, `_ADMIN` |
| `reliability:operate` | `_OPERATIONS`, `_SRE_LEAD`, `_RESPONDER`, `_ADMIN` |
| `reliability:approve` | `_SRE_LEAD`, `_ADMIN` |

Route policy: every endpoint function is registered in `ROUTE_POLICY` as
`"reliability.<endpoint_fn>": Permission.RELIABILITY_<ACTION>`. Enforcement is
deny-by-default through `security/enforcement.py`; the Phase 3 test asserts 93
entries and that no reliability route is missing.

Authorization helpers in services:

- `require_org_entity(db, org_id, model, id)` — tenant-scoped lookup, raises
  `NotFoundError`; never leaks cross-tenant existence.
- `assert_can_approve(actor, requester_id)` — raises `ForbiddenError` when
  equal; used for DR plans, recovery plans, recovery execution approvals,
  experiments and SoD override.
- `assert_no_secret_values(payload)` — scans string values for secret
  patterns using the existing prompt/secret guard conventions; raises `422`.
- Every mutation service method records a security audit event through
  `SecurityAuditService.record(...)` with `event_type` beginning
  `reliability.` (for example `reliability.profile.updated`,
  `reliability.backup_run.recorded`, `reliability.experiment.started`),
  `resource_type`, `resource_id` and bounded `details` (ids, status
  transitions, reason codes — never evidence bodies).

## 4. Transaction, idempotency and error handling

### 4.1 Transaction boundary standard

Each route is one database transaction owned by the FastAPI request:

1. Validate schema at the edge (`422 validation_error`).
2. Resolve actor from `api/deps.py`, authorize via route policy.
3. Service loads tenant-scoped entities, enforces state and SoD guards.
4. Service computes with pure engine functions.
5. Service performs writes in one `db.flush()`/commit cycle.
6. Security audit row is written in the same transaction for success;
   denied and failed paths use `record_committed(...)` so the denial is kept
   while the domain write rolls back.
7. Notifications and any external-facing side effects run after commit via the
   M12 notification service; failure is logged and never rolls back the
   domain transaction.

Nested recovery pattern: on `IntegrityError` for a known unique constraint, the
service wraps the insert in a savepoint (`db.begin_nested()`), catches the
violation, re-reads the existing row and returns it, mirroring the pattern
used by `append_timeline`. This is required for concurrent finding upsert,
profile creation, experiment start/complete and incident creation from
experiments.

### 4.2 Idempotency standard

- Header `Idempotency-Key` (preferred) or body `idempotency_key`, max 160
  chars; endpoints marked `yes` in the API spec accept it (`record_backup_run`
  already requires it in the Phase 1 catalogue).
- CAPTURE: before work, look up `(organization_id, idempotency_key)` on the
  target table. If found with the same normalized request fingerprint, return
  the stored response with `idempotent_replay: true` header/flag where the
  schema exposes it and no new writes. If found with a different fingerprint,
  return `409 idempotency_conflict`.
- RACE: insert with a partial unique index; on conflict, savepoint recovery
  re-reads and compares fingerprint.
- Upserts keyed by natural key (`service_resilience_controls`) do not need
  an idempotency key; they use `expected_version` optimistic locking.
- Transitions without an idempotency key are protected by the status guard
  (a repeated start on `running` is `409`, except where the design specifies
  idempotent replay; this is fixed per endpoint in the API spec).

### 4.3 Error mapping

| Condition | HTTP | Code | Details |
|---|---|---|---|
| Schema or semantic validation | 422 | `validation_error` | field errors; `simulation_only_v1`; `blast_radius_limit_exceeded` with `computed` and `limit`; `graph_too_large`; evidence too large |
| Unauthenticated | 401 | existing auth code | unchanged |
| Missing permission | 403 | existing forbidden code | required permission |
| Self-approval or SoD | 403 | `conflict`/forbidden as existing pattern | `reason: self_approval_not_allowed` |
| Invalid state transition | 409 | `conflict` | `current_status`, `action` |
| Experiment precondition failure | 409 | `conflict` | `preconditions: [{name, passed, detail}]` |
| Idempotency payload mismatch | 409 | `idempotency_conflict` | existing key id |
| Missing tenant entity | 404 | existing not-found code | none cross-tenant |
| Rate limit | 429 | existing rate-limit response | `Retry-After` |
| Unexpected server error | 500 | existing handler | no stack trace, logged with `request_id` |

### 4.4 Concurrency and optimistic locking

- Editable entities with `version` (profiles, DR plans, backup policies,
  controls): clients send `expected_version`; mismatch is `409`.
- Unique constraints handle creation races: one profile per service, one
  finding per fingerprint, one scheduled run per policy/slot, one event per
  `(experiment_id, seq)`.
- Execution and experiment transitions use conditional `UPDATE ... WHERE
  id = :id AND status = :expected` style guards or row locks inside the
  transaction so two concurrent transitions produce one success and one
  `409`.
- Event sequence numbers for experiments: allocate `seq = COALESCE(MAX(seq),
  0) + 1` inside the experiment's transaction under `SELECT ... FOR UPDATE` on
  the experiment row; unique `(experiment_id, seq)` is the final guard.

## 5. Pure engine specifications

Functions below take plain inputs and return plain dicts/dataclasses. Signatures
are indicative of names and shapes, not code to be copied verbatim; Phase 3
may adjust argument names while preserving inputs and outputs.

### 5.1 `scoring.py` (A)

Inputs: profile, criticality, SLO availability summary, open reliability
findings by category and severity, backup coverage/compliance, recovery
readiness from DR plans, drills and restore validations, twin dependency
metrics, control gap findings, observability coverage.

Rules follow the Phase 1 scoring table exactly. Each component returns its
weighted subscore in its own weight range: Availability 20 (20 healthy with
>= 50% budget, linear to 0 at exhausted, no SLO = 0 with data gap); Redundancy
20 minus finding penalties critical 20/high 10/medium 4/low 1 floored at 0;
Backup coverage 20 = 50% coverage + 30% success ratio in last 30 days + 20%
latest successful run verified; Recovery readiness 15 = approved DR plan 5 +
drill met objective within cadence 7 + latest restore validation passed 3,
proportional or 0; Dependency resilience 10 linear share of critical
dependency nodes with replicas or a redundant path or a documented recovery
step; Runtime resilience controls 10 minus control-gap/unknown finding
penalties critical 10/high 6/medium 3/low 1 floored at 0; Observability 5 =
2 + 2 + 1 for monitoring enabled, healthy telemetry target, profile exists.

`overall = sum of the seven integer subscores` (0–100), grade A >= 85,
B >= 70, C >= 55, D >= 40, F < 40. A missing input contributes 0 to its
component and is listed in `data_gaps`; `missing_weight` is the total weight
of missing inputs. `confidence = "low"` when `missing_weight > 30`, otherwise
`"normal"`. There is no renormalisation and no `medium`/`high` level in
`resilience-v1`. `inputs_fingerprint = sha256(canonical JSON of component
inputs + method version + weights)`. The function returns `{subscores,
weights, overall_score, grade, confidence, inputs, data_gaps,
inputs_fingerprint}`. The API adds `"estimate": true`; the score is not a
prediction of future availability.

Recompute rule: skip insert when an identical `(service_id, method_version,
inputs_fingerprint)` snapshot exists; create a new row otherwise; scheduler
recomputes only when the newest snapshot is older than the staleness window.

### 5.2 `dependency_analysis.py` and `constants.py` (A, B)

`constants.py` holds weights, grade boundaries, severity mapping, thresholds
and version constants. `fingerprint(finding_type, target_type, target_ref)` is
`sha256(f"{type}|{target_type}|{target_ref}")` normalized (lowercase type,
stripped ref, empty string for organization-level target). Upsert: existing
fingerprint updates `last_seen_at`, `occurrence_count`,
`severity/title/summary/evidence/data_gaps` when changed; if status was
`resolved`, sets `status = open`, `resolved_at = NULL`, records recurrence
audit; `risk_accepted` stays until expiry; stale candidates (not seen in this
analysis) are reported in the analysis result, never auto-resolved.

Graph rules: SPOF critical service with dependency on one data store with
replicas < 2; unreplicated data store used by a critical service;
shared dependency used by two or more critical services across domains; cycle
in `twin_dependencies`; failure-domain concentration (all critical
dependents in one domain without cross-domain evidence); cascade depth above
threshold; evidence gap when graph data is absent. Each rule returns
`{finding_type, category, severity, target_type, target_ref, title, summary,
evidence, data_gaps}`.

### 5.3 `backup_checks.py` (D)

Cron: five-field parser (`minute hour day-of-month month day-of-week`),
supports lists, ranges, steps, `*`; evaluates in the policy `timezone` using
`zoneinfo`; rejects invalid expressions at schema/service boundary with `422`
or `400` per API spec. `next_expected_at` computes the next occurrence strictly
after now in the policy timezone converted to UTC. `due_policies(now)` returns
active policies whose next expected slot is due within grace. `missed(now)`
checks whether the most recent expected slot has no succeeded run and the
`grace_minutes` window passed. No external cron library.

Compliance: `verification_state` derives from latest verification verdict and
age; RPO gap uses the newest successful run's measured `consistent_point` (or
completed time as fallback, marked as such) against policy `rpo_minutes`;
objective met checks achieved <= target; missing measurement is `unknown`.

### 5.4 `recovery_steps.py` (E)

`validate_plan(steps)` rejects duplicate order, unknown dependency, self
dependency and cycles (Kahn's algorithm) with a stable error code and the
offending step ids. `planned_rto(steps)` is longest weighted path over the
DAG (`expected_duration_minutes`); `critical_path(steps)` returns one
deterministic path (tie broken by `step_order`). `ready_steps(steps,
completed_ids)` returns steps whose dependencies are all completed/skipped and
that are not completed. `objective_met(target, achieved)` returns null when
achieved is null, else `achieved <= target`.

### 5.5 `controls.py` (C)

Nine control types with an expectation template per type (for example
circuit breaker thresholds, retry count with jitter, timeout values, bulkhead
isolation, rate limit, load shedding, degradation path, failover ownership).
`assess(control_row)`:
`not_applicable` if explicitly marked; `unknown` when `observation_source =
unknown` or `observed_value` is null; `compliant` only when a non-unknown
observation exists and `expectation` checks pass; `gap` otherwise.
`recommend(control_row)` returns text and `recommended_config` for gaps.
`recommendation_applied` never feeds `assess`; it is only exposed as an
attestation level in outputs. No import of execution adapters, connectors or
subprocess is allowed in this module (checked by test).

### 5.6 `experiments.py` (H)

`allowed_fault_kinds(experiment_type)` maps experiment type to allowlisted
`FAULT_KINDS` (from `twin/simulation.py:103`) and allowed target node types.
`compute_scope(graph, target)` returns affected nodes, critical services and
edges using M13 graph functions, deterministic ordering. `check_preconditions`
evaluates structured checks (target exists, fault allowed, monitoring healthy
when requested, no active experiment on the same target unless explicitly
permitted, profile evidence present) and returns per-check results.
`check_blast_radius(scope, limit)` fails when nodes or critical services
exceed limit; equality passes. `should_abort(abort_conditions, step_summary)`
evaluates each `{metric, op, value}` with operators `>`, `>=`, `<`, `<=`,
`==`; returns the first breached condition with its label. `recovery_summary`
records whether affected nodes returned to healthy within the simulation and
the simulated recovery minutes. The actual fault run calls
`run_fault_simulation(graph, ...)`; EventEmitter appends events; no real
system is contacted.

### 5.7 `rto_rpo.py` (G)

`latest_measurement(profile, drills, restore_validations, executions)` chooses
the newest completed measurement by `measured_at`, then record id; sources in
priority order drill, restore validation, recovery execution completion.
`compliance(target, achieved)` returns null/`unknown` if either missing, `met`
if achieved <= target, else `missed`; `gap_minutes = achieved - target`
(signed; negative is headroom). `stale(measured_at, now, threshold_minutes)`
marks `measurement_stale`; `data_gaps` lists missing target or measurement.
Trend returns ordered points with provenance ids.

### 5.8 `insights.py` (I)

`build_facts(insight_type, scope, data)` produces a JSON dict from read-only
queries and pure engine outputs; must contain only stored numeric facts,
references and timestamps. `build_evidence(facts, entity_lookup)` keeps only
allowlisted entity types that exist in the same organisation and returns
`(evidence, partial_evidence)`. `build_prompt(facts, evidence)` is a fixed
template with system constraints (advisory only, cite only provided evidence,
state uncertainty, no commands). `validate_output(raw, evidence)` enforces
JSON schema, length limits and that every cited evidence id is present;
otherwise treats output as invalid. `fallback_narrative(insight_type, facts,
evidence, reason)` produces deterministic text and `degraded_reason`. Model
call uses `ai_investigator` client with timeout; any `LLMError`/parsing
failure logs the reason and uses fallback. Service writes one row and nothing
else.

## 6. State machines

All transition rules live in service code and are exercised by state-machine
tests. A disallowed transition returns `409 conflict` with
`details.current_status` and `details.action`, writes no domain change, and
records a denied security audit event. Terminal states never change.

### 6.1 Service reliability profile

No status column. Creation inserts `version = 1`; every update requires
`expected_version`, increments `version`, and inserts a
`service_reliability_profile_versions` snapshot in the same transaction.
Concurrent update with a stale version is `409`. Deleting the underlying
service cascades the profile; there is no profile delete endpoint.

### 6.2 Reliability analysis (`reliability_analyses.status`)

| From | Action | To | Guard |
|---|---|---|---|
| — | `POST /analyses` | `queued` | valid type, scope exists, params valid |
| `queued` | worker inline start | `running` | row claimed by conditional update |
| `running` | success | `completed` | result stored, findings upserted |
| `running` | exception | `failed` | `error_message` stored; partial findings not written |

### 6.3 Finding (`reliability_findings.status`)

| From | Action | To | Guard |
|---|---|---|---|
| — | analysis upsert | `open` | fingerprint new |
| `open` | acknowledge | `acknowledged` | reason optional |
| `open`, `acknowledged` | resolve | `resolved` | resolution note required; sets `resolved_at` (PC-02) |
| `open` | risk-accept | `risk_accepted` | future `risk_accepted_until` and reason required; sets `resolved_at` |
| `acknowledged` | risk-accept | `risk_accepted` | same guard as `open`; allowed to close an acknowledged gap |
| `resolved`, `risk_accepted`, `acknowledged` | reopen | `open` | reason required; clears `resolved_at` |
| `resolved`, `risk_accepted` | analysis re-detects | `open` | automatic recurrence, audit recorded |
| any | transition to same status | same | `409` unless the endpoint is documented as idempotent replay |
| `resolved`, `risk_accepted` | analysis sees nothing | unchanged | stale candidate reported only, never auto-resolved |

Expired `risk_accepted_until` is surfaced as expired and the finding cannot be
filtered out; the scheduler reopens it to `open` with an audit event.

### 6.4 DR plan (`dr_plans.status`)

| From | Action | To | Guard |
|---|---|---|---|
| — | create | `draft` | unique name per org; all covered services resolved in org |
| `draft` | submit | `in_review` | required fields present; complete service list |
| `in_review` | request changes | `draft` | reason stored in audit |
| `in_review` | approve | `approved` | approver != author; new immutable `dr_plan_versions` row; `approved_version_id` set |
| `approved` | edit | `draft` | working copy version + 1; approved snapshot kept for drills/executions |
| `draft`, `in_review`, `approved` | retire | `retired` | reason required; no new drills or executions |
| `retired` | — | terminal | in-flight executions continue from their plan snapshot |

`dr_plan_versions` rows are immutable snapshots written on approval, with
`approved_by` different from `submitted_by` and plan `author_id`. Editing an
approved plan moves the working row to `draft` while the approved snapshot
remains valid until the new version is approved.

### 6.5 Recovery drill (`recovery_drills.status`)

`scheduled → in_progress → passed / failed / inconclusive`; `scheduled` and
`in_progress` may transition to `cancelled` with a reason. `simulated IS TRUE`
is required by database check (PC-04). Completion requires achieved RTO/RPO
where measured, objective flag (null when RTO or RPO unknown) and evidence.

### 6.6 Backup policy, backup run, verification and restore validation

- **Policy (`backup_policies.status`)**: `active ↔ paused`; `active`/`paused →
  retired` (terminal). Creating a policy requires valid target, cron and
  timezone, `rpo_minutes > 0`, retention >= 1.
- **Run (`backup_runs.status`)**: `scheduled → running → succeeded/failed`;
  `scheduled → missed` when grace elapses, `scheduled → cancelled`, and
  `succeeded → expired` when retention is reached; `failed`, `missed`,
  `cancelled`, `expired` are terminal per row. A retry is a new row. A run
  recorded with an existing `idempotency_key` returns the existing row.
- **Verification (`backup_verifications.verdict`)**: append-only rows
  (`passed`, `failed`, `inconclusive`); a failed verdict sets run
  verification state and raises `backup_verification_failed`; the newest row
  projects to the run's `verification_state` without deleting history.
  Recorder != verifier unless `approve` override with reason.
- **Restore validation (`restore_validations.status`)**: `queued → running →
  passed/failed/inconclusive`; `queued`/`running → aborted`. `failure_declared_at`
  is captured when provided; achieved RTO/RPO are derived from timestamps and
  stored numbers consistently.

### 6.7 Recovery plan and execution

- **Recovery plan (`recovery_plans.status`)**: `draft → approved → retired`.
  Approve requires `reliability:approve`, approver different from `author_id`,
  and a validated step DAG. Editing an approved plan returns it to `draft`;
  in-flight executions are isolated by `recovery_executions.plan_snapshot`.
  Only `approved` plans can create executions. Steps are editable only while
  the plan is `draft`.
- **Execution (`recovery_executions.status`)**:

| From | Action | To | Guard |
|---|---|---|---|
| — | create | `planned` | approved recovery plan; `drill_id` and `incident_id` optional; incident required for DR activation (PC-07); `plan_snapshot` frozen |
| `planned` | start | `in_progress` | caller has `reliability:approve`, or plan has no approval requirement |
| `planned` | start without approval authority | `awaiting_approval` | `started_by` recorded |
| `awaiting_approval` | approve/start by approver | `in_progress` | `approve`; approver != `started_by`; `approved_by`/`approved_at` set |
| `planned`, `awaiting_approval` | abort | `aborted` | reason required |
| `in_progress` | pause | `paused` | `paused_reason` stored |
| `paused` | resume | `in_progress` | no failed required step |
| `in_progress` | complete | `completed` | all required steps `completed` or `skipped`; RTO derived from `completed_at - started_at` |
| `in_progress` | required step fails or explicit failure | `failed` | `failure_declared_at` recorded |
| `in_progress`, `paused` | abort | `aborted` | reason required |
| terminal | any | same | `409` |

All transitions lock the execution row (`SELECT ... FOR UPDATE`).
- **Step execution (`recovery_step_executions.status`)**: `pending → ready`
  (all dependencies completed or skipped), `blocked → ready` when a blocking
  dependency resolves, `ready → in_progress → completed` (outcome `success`) or
  `failed` (outcome `failure`), `ready`/`in_progress → skipped` only for
  optional steps. `blocked` marks a step under a failed optional branch while
  the execution is still active; it is never a terminal state.

### 6.8 Resilience experiment (`resilience_experiments.status`)

| From | Action | To | Guard |
|---|---|---|---|
| — | create | `draft` or `awaiting_approval` | `simulated` must be true; `fault_kind` allowed; scope and blast limit computed; `approve_required` → `awaiting_approval` |
| `draft` | start | `approved` then `running` | `operate`; preconditions pass; blast radius within limit; simulated scope frozen |
| `awaiting_approval` | approve | `approved` | `approve`, approver != requester |
| `approved` | start | `running` | `operate`; re-check preconditions and blast limit against frozen limit |
| `running` | tick | `running` | evaluator runs each simulated tick; abort condition checked |
| `running` | abort condition or abort request | `aborted` | reason stored; event appended |
| `running` | complete | `completed` or `failed` | `recovery_verified`, `recovery_verification` recorded; `create_incident` optional on failure/abort (PC-08) |
| `draft`, `awaiting_approval`, `approved` | abort | `aborted` | reason required |
| terminal | any | same | `409` |

`approve` is not allowed on `draft`; it is valid only on `awaiting_approval`.
Tests lock this table, including the approver-not-requester rule.

### 6.9 Control assessment and insight

- **Control:** no workflow state. `assessment_status` is recomputed from
  observation and expectation; `recommendation_applied` is a separate boolean
  attestation, writable only with `applied_evidence` and `applied_by`.
- **Insight (`reliability_insights.status`)**:
  `queued → completed` (accepted model output or deterministic fallback with
  `degraded_reason`) or `queued → failed` (unexpected error with
  `error_message`). Terminal states final; a new request creates a new row.

### 6.10 Recovery execution approval

Phase 1 has no separate `approved` status. Approval is recorded by
`approved_by` / `approved_at` on `recovery_executions` with database check
`ck_recovery_executions_no_self_approval`. While `awaiting_approval`, only
approval (moving to `in_progress`) and `abort` are allowed; once in progress,
the approval fields are immutable. Service code must not allow a caller
without `reliability:approve` to move `planned → in_progress` directly.

## 7. Service layer and runtime specification

### 7.1 Service transaction rules

- All services accept `(db: Session, org_id: UUID, actor: User, ...)` and
  never accept `organization_id` from the request body.
- Each public service method owns its transaction; helper functions do not
  commit. Routes call one service method and return its result.
- Evidence JSONB payloads pass a size and secret-pattern check before write.
- List queries use a shared pagination helper returning the existing `Page`
  shape; counts and items are computed in the same request.

### 7.2 Scheduler (`services/reliability_scheduler.py`)

One asyncio loop following `sre_scheduler.py` and `command_scheduler.py`:

- Settings: `reliability_scheduler_enabled` (default `True`) and
  `reliability_scheduler_interval_seconds` (default 60, minimum 5).
- Started in `app.main` lifespan only when enabled; task is cancelled and
  awaited on shutdown with per-cycle exception logging.
- Each tick opens its own session, calls `run_reliability_tick(db, now)` and
  closes it. A failure in one item is caught per item, logged and does not
  abort remaining items.
- Tick work (aligned with the Phase 1 design scheduler list):
  1. backup policies: materialise due `scheduled` runs (unique per policy and
     slot), mark missed after grace with `backup_missed` finding; mark backup
     records past retention `expired` respecting `keep_minimum_count`;
  2. overdue verifications and missing restore validations;
  3. overdue drills, experiments awaiting approval past expiry, DR plan
     review due, plan RTO/RPO mismatch;
  4. objective sweep: `rto_rpo_unmeasured` after 7 days unmeasured,
     `rto_rpo_objective_missed` from newest measurement;
  5. verify open control-gap findings against current evidence; reopen
     expired risk acceptance;
  6. score recompute when inputs fingerprint changed, at most hourly per
     service unless forced (skip identical fingerprint);
  7. recurring recovery failure detection (`recurring_recovery_failure`:
     same experiment target failed twice within 30 days);
  8. retention pruning (PC-11): analyses older than 180 days, score snapshots
     older than 180 days while keeping the newest per service, findings 24
     months after `resolved_at`, backup runs and children 24 months, insights
     older than 12 months; batch limit per tick; never prune drills, restores,
     recovery executions, experiments or events. The design tick list names
     snapshots and insights only; the data-model retention table is the full
     policy and this routine implements all its rows.
- Notifications: for material findings and state changes, call the M12
  notification service on topic `recovery` with a stable dedupe key
  (`finding:<fingerprint>:<status>` or entity transition key). Delivery
  failure is caught and logged after commit and never rolls back the tick's
  database writes.

### 7.3 Evidence projection (`list_evidence`)

One read method runs tenant-scoped queries over findings, analyses, score
snapshots, backup runs/verifications, restore validations, drills, recovery
executions, experiments and insights. Each item is normalised to
`EvidenceItem`. `from`/`to` filter by `occurred_at`; `service_id` filters
items linked to that service; `incident_id` filters items with that incident.
Results are ordered by `occurred_at` descending then `entity_type`, `entity_id`
and sliced to `limit` (default 50, max 200). No writes.

### 7.4 AI insight execution

`generate_insight` is synchronous within the request:

1. Validate type/scope; load facts via `insights.build_facts`; build evidence
   allowlist and `partial_evidence`.
2. If LLM configuration is absent/unavailable: write fallback result
   (`ai_generated=false`, `degraded_reason="llm_unavailable"`), status
   `completed`, return 201.
3. Else call the model through the existing `LLMClient` with a timeout
   (`reliability_insight_timeout_seconds`, default 20) and prompt guard; on
   any `LLMError`, invalid JSON/schema, unknown evidence citations or timeout
   use fallback (`degraded_reason` set) and still complete with HTTP 201; only
   unexpected persistence errors become `failed`.
4. Store one row; record security audit; never write to any other table.
5. Never expose raw prompt, provider keys or raw telemetry; logs contain ids
   and outcome only.

### 7.5 Observability and operations

- Structured logs with `request_id`, `organization_id`, `actor_id`, entity ids
  and outcome for each mutation and scheduler tick.
- Repository has no metrics stack in the app; M16 does not add one. Health
  endpoint remains unchanged; the scheduler exposes last-run info through
  logs only. Performance checks are query-count and response-time assertions
  in tests.
- Failure containment: each module has isolated write tables; a failing
  insight never blocks analyses, and a failing experiment never blocks score
  recompute.

### 7.6 Backups, restore and DR safety rules in code

- Services in `app/services/reliability_*`, `backup_service`,
  `restore_service`, `recovery_service`, `experiment_service` must not import
  `app.execution.*`, `app.remediation.*`, connectors or `subprocess`; a test
  asserts this. `app.reliability.controls` likewise.
- `simulated` fields are never accepted from client as false; the API schema
  declares them constant-true or omits them with default true, and the service
  rejects false defensively.
- Step `is_automated` and plan activation methods are descriptive only; no
  code path sends a command to an external system.

## 8. Twelve workflow processing specifications

Each block covers trigger, input validation, authorization, state transitions,
business logic, database transactions, background processing, failure handling,
audit records and completion criteria. API paths refer to the
[API specification](milestone-16-api-spec.md); permissions refer to §3.

### Workflow 1 — Service reliability assessment

- **Trigger:** user opens overview or requests a persisted analysis; scheduler
  recomputes stale scores.
- **Input validation:** `service_id` exists in org; analysis type allowed;
  parameters typed and bounded; profile upsert requires criticality enum,
  `rto_minutes >= 1`, `rpo_minutes >= 0`, version match.
- **Authorization:** `reliability:manage` for profile edits,
  `reliability:analyze` for analysis and forced score recompute,
  `reliability:read` elsewhere.
- **State:** analysis `queued → running → completed/failed`; profile version
  increments; findings upserted; score snapshot inserted only when fingerprint
  changes.
- **Business logic:** engine gathers SLO, twin graph, backup, drill, restore,
  controls and observability inputs; missing inputs recorded as `data_gaps`;
  findings generated per `dependency_analysis.py` (graph rules) and
  `scoring.py` (score, control and backup rules); score per `scoring.py`.
- **Transactions:** one transaction per request; profile update + version
  snapshot + audit atomic; analysis row written then result and findings in
  one commit; concurrent finding insert handled via savepoint re-read.
- **Background:** scheduler recomputes stale services at most hourly and after
  drill, verification or analysis completion when triggered.
- **Failure handling:** failed analysis stores `failed` + `error_message` and
  writes no partial findings; missing inputs never fail the request, they
  lower confidence or become `evidence_gap`; duplicate profile is `409`.
- **Audit:** `reliability.profile.created/updated`, `reliability.analysis.*`,
  `reliability.score.computed`.
- **Completion:** analysis `completed`, current score snapshot exists (or
  explicit `data_gaps` when no score), overview reflects latest values.

### Workflow 2 — Dependency failure and blast-radius analysis

- **Trigger:** operator selects a target in the dependency explorer or runs a
  persisted dependency analysis; read-time endpoints compute on demand.
- **Input validation:** target exists in the tenant graph; graph size within
  2,000 nodes and 10,000 edges else `422 graph_too_large`; analysis type in
  `dependency_graph`, `spof`, `blast_radius`, `cascade`, `failure_domain`.
- **Authorization:** `reliability:read` for read-time analytics,
  `reliability:analyze` for persisted runs.
- **State:** persisted analysis `queued → running → completed/failed`; created
  findings `open` or updated occurrences.
- **Business logic:** load graph with `build_twin_graph(db)`; apply
  `blast_radius`, `cascading_failure`, `failure_domains`,
  `shared_dependencies`, `critical_paths`; convert to findings.
- **Transactions:** read-only computation for GET; persisted analysis writes
  analysis row, findings and audit in one transaction.
- **Background:** none; scheduler may reuse persisted findings for score
  recalculation.
- **Failure handling:** empty graph returns completed with `data_gaps`, not a
  false healthy result; unknown target `404`; concurrent re-analysis upserts
  by fingerprint.
- **Audit:** `reliability.analysis.started/completed`; finding lifecycle
  events.
- **Completion:** response contains nodes, affected critical services,
  dependency paths and failure-domain classification; persisted analysis
  completed with findings counted.

### Workflow 3 — Backup creation, result ingestion and verification

- **Trigger:** policy schedule materialisation (`scheduled` row) or external
  system run recorded through the API; verification recorded later.
- **Input validation:** valid policy cron, timezone, target, RPO, retention;
  run fields bounded, `artifact_uri` opaque string (no payload), timestamps
  coherent, `idempotency_key` required on run ingestion; verification method and
  verdict enum; no secret pattern in evidence.
- **Authorization:** `reliability:manage` for policies; `reliability:operate`
  for run and verification recording; `reliability:approve` for SoD override.
- **State:** policy lifecycle; run `scheduled → running → succeeded/failed`,
  `scheduled → missed/cancelled`, `succeeded → expired`; verification
  append-only; `verification_state` projection.
- **Business logic:** compliance computes success ratio, coverage and RPO gap;
  checksum mismatch forces `failed` verification; failed/missed runs raise
  `backup_failed` / `backup_missed`; verification failure raises
  `backup_verification_failed`; target coverage gap raises
  `backup_coverage_gap`; RPO exceedance raises `rpo_exceeded`.
- **Transactions:** each recording is one transaction; run + finding + audit
  atomic; policy creation validations before insert.
- **Background:** scheduler materialises due runs, marks missed after grace,
  flags verification overdue.
- **Failure handling:** duplicate slot `409`; duplicate idempotency key returns
  existing run; recorder equals verifier and no override → `403`; no payload is
  ever downloaded or executed.
- **Audit:** `reliability.backup_policy.*`, `reliability.backup_run.recorded`,
  `reliability.backup_verification.recorded` with override reason when used.
- **Completion:** run has final status; verification verdict recorded; RPO
  compliance updated in the next read/compute.

### Workflow 4 — Backup restore drill

- **Trigger:** operator records a restore validation from an isolated restore
  of a successful backup run, optionally linked to a recovery drill.
- **Input validation:** backup run exists in org and is `succeeded`;
  isolated target non-empty; timestamps ordered; declared point at or before
  now; evidence bounded.
- **Authorization:** `reliability:operate`; approval not required unless the
  linked drill is `simulated` policy requires; `read` to view.
- **State:** restore validation `queued → running → passed/failed/inconclusive`;
  linked drill outcome updated on completion per Phase 1 rules.
- **Business logic:** derive achieved RTO (drill start to data-available) and
  RPO (declared point distance to backup consistent point); compute objective
  result; missing numbers leave result null and gaps listed.
- **Transactions:** create validation and completion each in one transaction;
  findings and drill link in the completion transaction.
- **Background:** none; scheduler flags missing validations and overdue drills.
- **Failure handling:** failed restore raises `restore_validation_failed`
  and optional finding link to incident; backup not succeeded → `409`;
  contradictory objective flag is recomputed from numbers.
- **Audit:** `reliability.restore_validation.*`.
- **Completion:** final status recorded with achieved RTO/RPO and provenance;
  drill (if linked) has updated outcome.

### Workflow 5 — DR plan creation and approval

- **Trigger:** author creates or edits a DR plan, submits for review, approver
  approves or requests changes.
- **Input validation:** unique name, recovery pattern enum, RTO/RPO bounds,
  covered services exist in org with roles, activation criteria, runbook
  summary, external dependencies contain names/kinds/notes only and no
  credentials.
- **Authorization:** `reliability:manage` for create/edit/submit/retire;
  `reliability:approve` for approval; approver must differ from author.
- **State:** `draft → in_review → draft | approved`; `approved → draft` on
  edit; `draft | in_review | approved → retired`.
- **Business logic:** on approval write immutable `dr_plan_versions` snapshot,
  set `approved_version_id`, `approved_by/at`, `review_due_at`; validate
  covered services and RTO/RPO consistency with profile objectives.
- **Transactions:** submit, approve and retire each one transaction; version
  snapshot, plan fields and audit atomic.
- **Background:** scheduler raises `dr_plan_review_overdue`, `dr_plan_missing`
  for critical services without a plan and `dr_plan_rto_rpo_mismatch`.
- **Failure handling:** self-approval `403`; edit of approved plan keeps
  snapshot and moves working row to draft; invalid state `409`.
- **Audit:** `reliability.dr_plan.created/submitted/approved/changes_requested/
  retired/version_approved`.
- **Completion:** plan has an approved current version, or document state
  clearly in review with complete snapshot history.

### Workflow 6 — DR activation

- **Trigger:** an incident occurs and the responder decides to activate the DR
  plan; or operator records a guided activation drill.
- **Input validation:** approved DR plan; `incident_id` exists in org
  (required for activation, PC-07); recovery plan exists for the affected
  service; mode `guided_manual` or `simulated_drill`; plan snapshot present.
- **Authorization:** `reliability:operate`; approval per recovery plan policy
  (`reliability:approve`); no permission switches real traffic.
- **State:** recovery execution `planned → awaiting_approval → in_progress`
  (or immediate `in_progress` by approver), then `paused`, `completed`,
  `failed`, `aborted`; DR plan status stays `approved`.
- **Business logic:** activation creates a recovery execution with
  `incident_id` and pinned snapshot; records `failure_declared_at`; step
  readiness derived by DAG; no external API call or automation.
- **Transactions:** execution creation, snapshot and timeline event in one
  transaction; timeline uses `append_timeline` with `source_ref` unique
  (PC-01); notifications after commit.
- **Background:** notifications on topic `recovery`; scheduler flags stale
  in-progress executions for review (never auto-complete).
- **Failure handling:** no approved plan `409`; missing incident `422`;
  approval missing → `awaiting_approval`, not an error unless caller asked
  direct start without permission; failed required step marks execution failed
  and raises `recovery_step_failed`.
- **Audit:** `reliability.recovery_execution.created/started/completed/failed/
  aborted`, timeline event with recovery type.
- **Completion:** execution final status; RTO/RPO derived; incident timeline
  and evidence updated.

### Workflow 7 — Recovery orchestration and verification

- **Trigger:** execution in progress; operator completes or fails ready
  steps, pauses/resumes, or completes the execution.
- **Input validation:** step belongs to execution and is `ready`/
  `in_progress`; outcome enum required; notes/evidence bounded; completion
  allowed only when all required steps are completed or skipped.
- **Authorization:** `reliability:operate` on step transitions;
  `reliability:approve` for approval transition.
- **State:** step machine §6.7; execution transitions as §6.7; terminal
  states immutable.
- **Business logic:** recompute ready steps after completion; optional failed
  step blocks its dependents; required failed step marks execution failed;
  completion derives `rto_achieved_minutes` and objective; freezes verification
  summary.
- **Transactions:** row locks on execution; step update, execution update,
  findings and audit atomic; timeline event on completion/failure.
- **Background:** notification on failure/completion; no scheduler completion.
- **Failure handling:** completing with open required step `409`; concurrent
  step completion one succeeds, other `409`; replay idempotency key returns
  recorded outcome with no double timeline entry.
- **Audit:** per-step completion and execution transitions.
- **Completion:** execution `completed`/`failed`/`aborted` with derived RTO,
  objective result and evidence; step history reconstructable.

### Workflow 8 — RTO/RPO compliance assessment

- **Trigger:** dashboard/trend request; scheduler objective sweep.
- **Input validation:** service exists; filter enums valid; trend window
  bounded.
- **Authorization:** `reliability:read`.
- **State:** no stored objective state; findings `rto_rpo_unmeasured` and
  `rto_rpo_objective_missed` created/reopened by scheduler.
- **Business logic:** `rto_rpo.py` picks newest measurement by source
  priority drill → restore validation → recovery execution; computes
  compliance (`met`, `missed`, `unknown`), signed gap, stale flag and
  `data_gaps`; tier-default targets flagged; `rpo_exceeds_rto` low finding.
- **Transactions:** read-only endpoints; scheduler tick writes findings and
  audit in its own transaction per item.
- **Background:** daily or per configured interval; 7-day unmeasured threshold;
  missed objective raised when newest measurement misses target.
- **Failure handling:** no measurement is `unknown`, never `met` or `missed`;
  conflicting duplicate measurements deterministically resolved (newest
  `measured_at`, then id); measurement without provenance not counted.
- **Audit:** scheduler finding transitions; profile objective updates.
- **Completion:** response shows target, achieved, source, compliance, gap,
  staleness and gaps for every service; trend ordered ascending.

### Workflow 9 — Controlled resilience test

- **Trigger:** operator creates an experiment, optionally approver approves,
  operator starts, simulation ticks, operator aborts or completes.
- **Input validation:** `simulated` must be true (`422 simulation_only_v1`);
  `fault_kind` in `FAULT_KINDS` and allowed for target node type;
  `experiment_type` enum; target instance exists in graph;
  `blast_radius_limit` present with positive `max_nodes` and
  `max_critical_services`; scope computed at creation and frozen at start;
  abort conditions valid operators and metrics.
- **Authorization:** `reliability:operate` create/start/abort/complete;
  `reliability:approve` only for `awaiting_approval` approval and never the
  requester; `reliability:read` view.
- **State:** §6.8; every transition appends an event with next `seq`.
- **Business logic:** compute scope and blast radius via graph; check
  preconditions; run simulation with `run_fault_simulation`; evaluate
  `should_abort` each tick; `complete` records recovery verification and may
  create an incident (PC-08).
- **Transactions:** experiment row locked; start/abort/complete write row,
  event and audit atomically; incident creation in same transaction via
  existing incident service (idempotent `source_ref` experiment id) and
  timeline event; notifications post-commit.
- **Background:** simulation runs synchronously within start/tick requests;
  no real system contacted; no queue.
- **Failure handling:** precondition check failure `409` with per-check results
  (status unchanged); blast radius over limit `422` with computed/limit;
  abort condition met → `aborted` with reason; invalid fault kind `422`;
  approval policy not met on start `409`; model/simulation exception marks
  experiment `failed` with `failure_reason` and logs, no incident unless
  `create_incident` requested at complete.
- **Audit:** `reliability.experiment.created/approved/started/aborted/completed/
  failed`, event log, optional `reliability.experiment.incident_created`.
- **Completion:** terminal status, `recovery_verified` set, event log
  contiguous `1..N`, evidence includes run summary.

### Workflow 10 — Resilience test failure and incident creation

- **Trigger:** operator completes a failed or aborted experiment with
  `create_incident: true`.
- **Input validation:** experiment terminal-capable state; `failure_reason`
  when `status = failed`; `incident_severity` if supplied must be valid;
  idempotency key accepted.
- **Authorization:** `reliability:operate`; the incident is created with the
  actor as reporter; no extra incident permission is required for this
  system-generated link (existing pattern for system-created incidents is
  reused).
- **State:** experiment `running → failed` or `aborted →` incident created
  (evidence link); incidents follow M15 state machine.
- **Business logic:** create one incident titled from experiment and service,
  description with fault/scope/recovery summary, source evidence; append
  timeline event(s) with `TimelineEventType.recovery`; set incident id in
  experiment evidence; idempotent on experiment id.
- **Transactions:** one transaction for experiment update + incident +
  timeline + audit; dedupe lookup by `source_ref`; notifications after
  commit.
- **Background:** incident notification through existing path; failure does
  not roll back experiment completion.
- **Failure handling:** replay returns same incident and no duplicate
  timeline; `create_incident: false` creates nothing; incident creation error
  rolls back the whole complete call (experiment stays `running`), retry is
  safe.
- **Audit:** experiment transition + `reliability.experiment.incident_created`
  + incident audit.
- **Completion:** experiment final status with incident id, or failure/abort
  completed without incident when not requested.

### Workflow 11 — Post-recovery incident review

- **Trigger:** incident closed or postmortem opened; responder links recovery
  evidence, identifies recurring failures and rates objective achievement.
- **Input validation:** incident exists; execution/drill/backup evidence
  belongs to the org; texts bounded; no secret patterns; action item from M15
  references are read-only here.
- **Authorization:** `reliability:read` for evidence; M15 permissions govern
  postmortem and action-item edits; review notes in M15, not a new M16 table.
- **State:** M15 postmortem draft→completed; M16 reads recovery executions,
  drills, experiments, findings and incidents; experiment-linked evidence is
  immutable.
- **Business logic:** provide evidence bundle and recurring-failure
  detection (`recurring_recovery_failure` when same target/service has failed
  recovery or drills in the window); link postmortem action items to findings
  by id in M16 notes/text; no cross-module FK required.
- **Transactions:** M16 side is read-only for review endpoints; any M16 finding
  updates follow the finding service.
- **Background:** scheduler detects recurring failures and posts findings.
- **Failure handling:** missing recovery evidence produces an `evidence_gap`
  suggestion; closed incident still readable; cross-tenant ids `404`.
- **Audit:** M15 postmortem audit; M16 insight generation audit when used.
- **Completion:** postmortem completed in M15 with evidence list and gaps
  recorded; recurring failure finding open when detected.

### Workflow 12 — Reliability posture improvement tracking

- **Trigger:** finding resolved or risk-accepted; next analysis or scheduler
  recompute; operator reviews overview trend and posture report.
- **Input validation:** finding transition requires resolution note or risk
  acceptance reason with future date; expected version where applicable;
  analysis/score request as workflow 1.
- **Authorization:** `reliability:manage` finding transitions;
  `reliability:analyze` recompute; `reliability:read` reports.
- **State:** finding lifecycle §6.3 (`resolved_at` PC-02); new score snapshot
  when inputs fingerprint changes; recurrence reopens.
- **Business logic:** compare current snapshot with previous by service and
  organisation; compute grade distribution, resolution time, open critical
  count and objective compliance summary; trend shows before/after points with
  evidence ids.
- **Transactions:** finding transition one transaction with audit; snapshot
  insert one transaction with fingerprint uniqueness.
- **Background:** scheduler daily recompute and expired risk-acceptance
  reopening.
- **Failure handling:** identical fingerprint creates no duplicate snapshot;
  expired acceptance reopens; analysis failure never deletes prior snapshot;
  a finding re-detected after resolution reopens rather than duplicating.
- **Audit:** finding transition, score computed, report read optional (no
  audit for pure reads unless policy requires).
- **Completion:** overview and trend reflect resolved finding and updated
  score; report evidence lists the change and timestamp.

## 9. Configuration and environment

No new secret or credential-bearing environment variable is introduced.

| Setting | Default | Where | Notes |
|---|---|---|---|
| `reliability_scheduler_enabled` | `true` | `core/config.py` | Starts the reliability loop in lifespan; tests disable it for deterministic ticks |
| `reliability_scheduler_interval_seconds` | `60` | `core/config.py` | Minimum 5, same validation pattern as `sre_scheduler_interval_seconds` |

Non-secret algorithm and retention constants live in
`app/reliability/constants.py`, not in environment variables, so behaviour is
versioned with `method_version`/`engine_version` and cannot drift silently:
weights, grade thresholds, confidence threshold (30), finding severity
mapping, staleness windows (7 days for objectives), retention windows
(analyses 180 days, snapshots 180 days keep newest per service, closed
findings 24 months, backup runs and children 24 months, insights 12 months),
cron grace limits, graph limits (2,000 nodes, 10,000 edges), evidence size
limits (64 KB; 16 KB event data), insight timeout (20 seconds) and prompt
truncation limits. Changing any of these is a code change with a test update,
not an operator config change.

Schema/config deployment order (Phase 3 P9):

1. `cd backend && DATABASE_URL=<dev-db> .venv/bin/alembic upgrade head` and the
   same against `sentinel_test`; `alembic current` reports the new head.
2. Deploy backend with the two settings at their defaults; check health and
   scheduler startup log.
3. Deploy frontend build.
4. Rollback: revert backend (routes are additive; older backend ignores new
   tables), optionally `alembic downgrade -1` when no M16 data must be kept.

## 10. Migrations and backward compatibility

- One migration chained to `fa34b07874e6`, creating the 21 tables in six
  dependency groups and applying PC-02, PC-03 and PC-04 column/FK/check
  refinements. All enum columns are `sa.Enum(..., native_enum=False,
  length=32)` per existing migrations. No existing table is altered except no
  M15 column changes; the only existing-table effect is the new FK dependence
  on `services`, `slos`, `users`, `incidents` referenced with the delete rules
  in the data model.
- Downgrade drops M16 tables in reverse order; M14 and M15 tables and data are
  untouched.
- Backward compatibility: existing API responses, routes and permissions are
  unchanged. The new permissions are additive; existing roles receive
  reliability permissions per §3 only through the new permission constants, so
  existing tests that compare permission sets must be extended, not weakened.
- Legacy enum values are extended in `models/enums.py`; `str_enum` produces
  `VARCHAR(32)` so no `ALTER TYPE` statement is required.
- Seed data: none. No default profile, plan or control is inserted; empty
  states are handled in UI and API.

## 11. Frontend technical specification

- API access: extend `frontend/src/api/endpoints.ts` with a `reliabilityApi`
  object using the shared HTTP client; add all request/response types to
  `frontend/src/api/types.ts`. No new state library, router or UI framework.
- Routing: ten routes under `ProtectedLayout` in `App.tsx`; nav group
  "Reliability" in `AppShell.tsx` opens the section with a second-level tab
  bar (not ten top-level items), per design.
- Components: `frontend/src/components/reliability/` with shared loading,
  empty, error, permission-denied and badge helpers; findings use severity
  label plus icon/shape, never colour alone; simulated and estimate badges on
  drills, experiments and scores; `aria-live` for async updates.

| Page | Route | Page file | Primary API calls | Actions and permission gating |
|---|---|---|---|---|
| 1 Reliability Overview | `/reliability` | `ReliabilityOverviewPage.tsx` | overview, findings list, scores list | Run posture analysis (`analyze`); create profile (`manage`) |
| 2 Service Resilience Detail | `/reliability/services/:serviceId` | `ServiceResiliencePage.tsx` | profile + versions, score, controls, findings, drill/execution history, objectives trend | Edit profile/upsert control (`manage`); analysis/score (`analyze`); start execution (`operate`) |
| 3 Dependency and Blast-Radius Explorer | `/reliability/dependencies` | `DependencyExplorerPage.tsx` | graph read, failure analysis, blast radius, cascade | Persist analysis (`analyze`); on-the-fly cascade (`read`) |
| 4 Backup Inventory | `/reliability/backups` | `BackupInventoryPage.tsx` | policies, runs, compliance | Policy create/edit/retire (`manage`); record run (`operate`) |
| 5 Backup Verification | `/reliability/backups/verification` | `BackupVerificationPage.tsx` | verification queue/history, restore validations | Record verification, restore validation (`operate`); override (`approve`) |
| 6 Recovery Operations | `/reliability/recovery` | `RecoveryOperationsPage.tsx` | recovery plans, steps, executions, step executions | Plans (`manage`), approve (`approve`), execution and steps (`operate`) |
| 7 Disaster Recovery Plans | `/reliability/dr-plans` | `DRPlansPage.tsx` | DR plans, versions, drills, readiness | Create/edit/submit/retire (`manage`); approve (`approve`); drill (`operate`) |
| 8 RTO/RPO Dashboard | `/reliability/objectives` | `RtoRpoDashboardPage.tsx` | objectives, per-service trend | Edit objectives via profile (`manage`); compute (`analyze`) |
| 9 Resilience Testing Lab | `/reliability/testing` | `ResilienceTestingPage.tsx` | experiments, events, drills | Create/start/abort/complete (`operate`); approve (`approve`); incident on failure (`operate`) |
| 10 Recovery Evidence and Reports | `/reliability/evidence` | `RecoveryEvidencePage.tsx` | evidence list, posture report, insights | Export JSON (`read`); generate insight (`analyze`) |

Frontend state rules:

- Every data page renders explicit loading, empty, error and permission-denied
  states; forms validate required fields inline and show server
  `error.message` near the action.
- Confirmation dialogs required for abort, retire, risk-accept, step failure
  and create-incident-on-failure; dialogs state irreversibility.
- Experiment run view always shows blast-radius limit and abort control while
  `running`; approval buttons hidden when current user is requester.
- Control cards show three levels separately (evidence, recommendation,
  applied attestation) and never offer an "apply" button.
- Insight cards always show facts and evidence refs beside narrative and mark
  deterministic fallback (`ai_generated: false`) with a text badge.
- No client-side secret, payload or credential field exists on any form.
- 390/768/1440 layouts: tables become stacked cards below 640 px; charts have
  text summaries and accessible table equivalents; focus order and keyboard
  operation verified on each page.

Route note (PC-05): the design document's route list is authoritative; the
roadmap's `/reliability/backups/:runId/verification` string is superseded by
`/reliability/backups/verification`, and run detail is a panel on the
verification page.

## 12. Traceability and completion criteria

| Deliverable | Tables | Endpoints | Engine/tests |
|---|---|---|---|
| A Posture, findings, score | 1–5 (plus PC-02) | overview, reports, profiles, analyses, findings, scores | `scoring.py`, `dependency_analysis.py`; module tests A |
| B Dependency/failure analysis | 3, 4, 5 | graph, failure-analysis, blast-radius, cascade, findings | `dependency_analysis.py`; graph fixtures |
| C Runtime controls | 18 | controls list/upsert, findings | `controls.py`; 3-level separation tests |
| D Backup and verification | 10–13 | backup policies/runs/verifications/restores | `backup_checks.py`; cron and compliance tests |
| E Recovery orchestration | 14–17 | recovery plans/steps/executions/step executions | `recovery_steps.py`; DAG and execution tests |
| F DR planning | 6–9 (plus PC-04) | dr plans/versions/services, drills, activation | `rto_rpo.py`, `backup_checks.py`; plan/SOD tests |
| G RTO/RPO | profiles + 9, 13, 16 | objectives, trend | `rto_rpo.py`; compliance tests |
| H Resilience testing | 19, 20 | experiments + events | `experiments.py`; safety contract tests |
| I Insights | 21 | insights list/generate/get | `insights.py`; fallback and no-mutation tests |
| Cross-cutting | audit/timeline/notifications | evidence, all mutations | route policy test, audit/timeline/tenant tests |

Phase 3 is complete for M16 when the roadmap definition of done and the
[testing strategy](milestone-16-phase2-testing-strategy.md) gates pass on the
final code: 21 tables migrated, 93 endpoints permission-tested, 10 pages
browser-checked at 390/768/1440, 12 workflow E2E script green, safety
invariants proven, and documentation updated to built behaviour.
