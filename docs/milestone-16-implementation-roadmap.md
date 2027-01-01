# Milestone 16 — Implementation roadmap and test strategy

Status: **design complete; P0 contract freeze complete (documents only); P1 data layer
complete (21 tables, migration `a7d3e91c5b42`, permissions, constants, foundation tests);
P2 deterministic engine complete (eight pure modules in `backend/app/reliability/`,
93 engine tests); P3 reliability core services and API complete (33 routes, 13 API
tests); P4–P9 implementation not started.** This document plans Phase 2. The P0
scaffolding tasks listed below were not part of the documentation-only P0 contract freeze
and were delivered in P1. The P3 API routes are registered and available at runtime; no
frontend page exists yet.

Inputs: [design](milestone-16-design.md),
[data model](milestone-16-data-model.md),
[API spec](milestone-16-api-spec.md).

## Guiding rules for Phase 2

1. Keep the modular monolith: `api/v1/reliability.py` → services → pure
   `app/reliability/` engine → SQLAlchemy models. No new service process.
2. No new third-party dependency. Check `backend/pyproject.toml` for an existing
   cron parser before writing the restricted 5-field parser.
3. Nothing in M16 executes infrastructure changes. `is_automated` is rejected
   as `true`; backups are recorded, not triggered.
4. Every endpoint gets a `ROUTE_POLICY` entry in the same change that adds it;
   the existing policy-completeness test must stay green.
5. Every table is tenant-scoped; every mutation has an idempotency and audit
   story per the API spec.
6. One Alembic migration chained from the current head at the time (it was planned from
   `fa34b07874e6`; the M6 lease-fencing migration `9d1e4c7a2b10`, which itself revises
   `fa34b07874e6`, landed first, so P1 chains from `9d1e4c7a2b10`).
7. No existing test is weakened; new tests are added per phase below.

## Phase sequence

Dependencies: P0 → P1 → (P2, P3, P4, P5 in parallel where stated) → P6 → P7 →
P8 → P9. Each phase ends with a green check of the suites named in its exit
gate.

### P0 — Contract and scaffolding (size: S)

As executed, P0 was the documentation-only contract confirmation recorded in
`milestone-16-p0-contract-freeze.md` (AD-01–AD-10 confirmed, PC-01–PC-11 accepted,
CR-01–CR-17 resolved). The scaffolding tasks listed in this section were not started at P0
and move to P1; they are not part of the completed P0 contract freeze.

Original tasks:

1. Add the 5 permissions to `backend/app/security/permissions.py` and the role
   matrix additions.
2. Create `backend/app/reliability/__init__.py`, `constants.py` (weights,
   thresholds, engine versions, limits, retention), `enums` already live in
   `models/enums.py`.
3. Create empty package skeleton and schema module headers; register the router
   in `api/v1/__init__.py` only when the first route lands (no dead routes).
4. Permission tests are written in P2/P3 alongside the first routes; P0 exits
   on compile plus the existing test suites staying green.

Exit gate: full backend suite unchanged and passing; frontend unchanged.

### P1 — Data model and migration (size: L)

Status: **complete.** As executed:

1. `backend/app/models/reliability.py` — 21 models, enums in
   `backend/app/models/enums.py`, import in `backend/app/models/__init__.py`.
2. Migration `backend/alembic/versions/a7d3e91c5b42_milestone_16_reliability_foundation.py`
   with `down_revision = "9d1e4c7a2b10"` (single head; the `dr_plans` →
   `dr_plan_versions` FK is applied after table creation); `upgrade()` runs 21
   `create_table`, 67 `create_index` and 1 `create_foreign_key` operations, and
   `downgrade()` mirrors them with 21 `drop_table`, 67 `drop_index` and 1
   `drop_constraint`.
3. Migration and constraint tests live in `backend/tests/test_reliability_foundation.py`
   (23 tests) rather than the planned `test_reliability_migration.py`. The round-trip
   test runs on a freshly created scratch database (not `sentinel_test` directly):
   upgrade to `9d1e4c7a2b10`, upgrade to `a7d3e91c5b42` and compare every table, column,
   check, unique constraint, FK and named index with the models, downgrade to
   `9d1e4c7a2b10` (M16 tables removed, non-M16 tables unchanged), re-upgrade; the
   scratch database is dropped in teardown.
4. Results: `tests/test_reliability_foundation.py` 23 passed in 25.80s; full backend
   suite 290 passed in 407.49s; `alembic heads` → `a7d3e91c5b42 (head)`. The P0
   scaffolding tasks (five `reliability:*` permissions and role matrix, `app/reliability/`
   package with `constants.py`) were delivered in this phase.

Original tasks:

1. `backend/app/models/reliability.py`: 21 models with indexes, check
   constraints, partial unique indexes, FKs and relationships; enums added to
   `backend/app/models/enums.py`; import in `backend/app/models/__init__.py`.
2. Alembic migration `<rev>_milestone_16_reliability_resilience_dr.py` with
   `down_revision = "fa34b07874e6"`; `upgrade()`/`downgrade()` in dependency
   order (data model § Migration plan), including
   `service_resilience_controls`, `resilience_experiments`,
   `resilience_experiment_events` and `reliability_insights`.
3. Migration tests in `backend/tests/test_reliability_migration.py`:
   - upgrade head on `sentinel_test` creates all 21 tables;
   - named unique indexes and check constraints exist (inspect via SQLAlchemy
     `inspect` and `pg_indexes`);
   - `downgrade -1` removes exactly M16 tables and leaves M15 tables;
   - repeated upgrade/downgrade/upgrade is clean;
   - `ck_resilience_experiments_simulation_only` rejects `simulated = false`
     at the database level.
4. Constraint tests on models: duplicate profile, duplicate fingerprint,
   partial unique scheduled run, self-approval check (recovery execution and
   experiment), duplicate control upsert, idempotency uniqueness (experiment
   and insight).

Exit gate: `alembic upgrade head` on `sentinel_test`; new migration tests pass;
full backend suite passes.

### P2 — Deterministic engine (size: L, pure functions, no DB)

Status: **complete.** Modules in `backend/app/reliability/`: `dependency_analysis.py`,
`rto_rpo.py`, `backup_checks.py`, `scoring.py`, `recovery_steps.py`, `controls.py`,
`experiments.py`, `insights.py`; tests in `backend/tests/test_reliability_engine.py`
(93 tests). Results: engine tests 93 passed; engine + foundation 116 passed in 88.01s;
full backend suite 383 passed. Exit-gate note: the engine test module opens no database
session, but the file takes ~64s in this environment because the shared `tests/conftest.py`
session/autouse schema-reset fixtures run for every test module, so the "under ~10 s"
target is not met.

Verification record (2026-12-30): the outstanding "independent acceptance check" failure
was an environment mismatch, not an implementation or test defect — it ran
`python -m unittest -v tests.test_reliability_foundation tests.test_reliability_engine`
with `/vercel/sandbox/.venv/bin/python`, which has no pytest/sqlalchemy, so module import
failed with `ModuleNotFoundError: No module named 'pytest'` (exit 1). Under the project
`backend/.venv` the same unittest command collects 0 tests (both test files are pytest
functions without `unittest.TestCase`), so unittest is not a valid runner for them; the
pytest equivalent passes: foundation + engine = 116 passed in 84.49s. Full backend suite
(project venv, dedicated test database, background run with persistent output):
383 passed in 450.21s (0:07:30), exit 0. `compileall -q app`, `import app.main`,
`alembic heads` (single head `a7d3e91c5b42`) and `git diff --check` clean on the final
tree. No source or test file was changed by the verification.

Tasks and files:

- `backend/app/reliability/dependency_analysis.py`: SPOF, dominators / alternate
  paths, shared dependencies, failure-domain concentration, cycles, cascade
  paths, evidence-gap handling, size guard.
- `backend/app/reliability/rto_rpo.py`: achieved RTO/RPO arithmetic, objective
  evaluation, simulated recovery extraction, rounding (1 decimal, half-up).
- `backend/app/reliability/backup_checks.py`: cron 5-field parser (or reuse),
  IANA timezone validation, next-run and missed-run arithmetic, RPO gap,
  retention expiry with `keep_minimum_count`, coverage rules, compliance ratios.
- `backend/app/reliability/scoring.py`: `resilience-v1` weighted score, grades,
  confidence, data gaps, `estimate: true`.
- `backend/app/reliability/recovery_steps.py`: DAG validation
  (cycle, self-dependency, unknown order, duplicates), longest-path planned
  RTO and critical path, step readiness recomputation.
- `backend/app/reliability/controls.py`: control assessment rules — evidence to
  `compliant`/`gap`/`unknown`/`not_applicable`, recommended config templates
  per control type, three-level separation (detect, recommend, applied
  attestation) with no function that mutates external systems.
- `backend/app/reliability/experiments.py`: experiment safety contract —
  `simulated` must be true, fault-kind allowlist checked against `FAULT_KINDS`,
  scope computation at create, precondition evaluation, blast-radius
  computation and limit comparison, abort-condition evaluation per tick,
  recovery verification summary. Pure planning functions only; simulation
  execution reuses `twin/simulation.py`.
- `backend/app/reliability/insights.py`: deterministic fact builders per
  `InsightType`, evidence allowlist filter producing `partial_evidence`,
  prompt templates, deterministic fallback narrative, response validation
  (recommendations must cite known evidence refs).

Unit tests `backend/tests/test_reliability_engine.py` (no database):

| Area | Cases (expected values computed from the rule, not typed by hand) |
|---|---|
| Propagation paths | Chain `A→B→C` with probabilities 0.5 and 0.5 gives path probability `0.25` (product); parallel paths 0.5 and 0.5 give `1 - 0.5*0.5 = 0.75`; path cap 50 and deterministic ordering by `(-probability, node ids)` |
| SPOF | Linear graph critical service → one data store with replicas 1 yields one `single_point_of_failure` with severity `critical`; adding a parallel store removes the SPOF and yields two node-disjoint paths; missing `replicas` yields `evidence_gap`, not SPOF |
| Failure domains | Two critical resources in domain `az-a` without cross-domain evidence yields `failure_domain_concentration`; one critical yields none |
| Cycles | Two-node cycle yields one `dependency_cycle`; self-loop yields one; DAG yields none |
| Graph guard | 2,001 nodes or 10,001 edges raises the structured `graph_too_large` error |
| RTO/RPO | Start `10:00`, complete `10:42:30` → `42.5` minutes; target 45 → met, target 40 → missed; failure declared `10:00`, consistent point `09:55` → RPO `5.0`; missing point → both RPO and objective `null`; failure declared before consistent point → `0.0` (floored) |
| Backup RPO gap | Runs at 02:00 on three consecutive days, now 02:30 next day: gaps 24h each, `rpo_minutes = 1440` compliant; one day missed → gap 48h, non-compliant |
| Retention | `retention_days = 7`, `keep_minimum_count = 3`: with 5 successful older runs the 3 newest are not expired, the oldest 2 are; failed runs are never kept by the minimum rule |
| Cron/timezone | Valid `0 2 * * *` UTC next-run; invalid `@daily`, 6-field, out-of-range (`60 * * * *`) rejected; unknown timezone rejected; DST boundary in `Europe/Berlin` uses zoneinfo semantics |
| DAG | No cycle: planned RTO is the longest path sum; parallel branches take the max, not the sum; cycle/unknown/duplicate/self raise the documented reasons; empty steps rejected |
| Scoring | Seven-component `resilience-v1` weights sum to 100 (20/20/20/15/10/10/5); synthetic inputs produce hand-computable subscore totals and grade boundaries at 85/70/55/40; missing SLO lists a data gap; missing weight > 30 → `confidence = low`; score clamped 0–100 |
| Controls | Unknown observation never yields `compliant`; matching observed/expectation yields `compliant`; mismatch yields `gap` with a recommendation; `recommendation_applied` alone does not change `assessment_status`; no function in `controls.py` performs an external change |
| Experiments | `simulated = false` rejected; unknown or disallowed `fault_kind` rejected; computed blast radius above `max_nodes` or `max_critical_services` raises `blast_radius_limit_exceeded`; precondition failure returns structured results; abort condition met on a tick ends the run as `aborted`; recovery verification requires observed recovery within the planned window |
| Objectives | Target with no measurement → `unknown`; achieved equal to target → `met`; one minute over → `missed`; measurement older than the staleness window sets `measurement_stale` and `data_gaps`; tier-default target is flagged, not treated as confirmed |
| Insights | Deterministic fact builders return identical facts for identical inputs; unknown evidence refs are dropped and set `partial_evidence = true`; fallback narrative is produced when the model is unavailable and has `ai_generated = false`; template never includes secrets or raw telemetry beyond the allowlist |

Exit gate: engine test file passes in under ~10 s; no database fixture used.

### P3 — Services and API: reliability core (size: L)

Status: **complete.** Implemented in `backend/app/services/reliability_service.py`,
`backend/app/services/reliability_serializers.py`, `backend/app/schemas/reliability.py`,
`backend/app/api/v1/reliability.py` (33 routes across 27 paths, registered in
`backend/app/api/v1/__init__.py`), 33 `reliability.*` entries in
`backend/app/security/route_policy.py` and `backend/tests/test_reliability_api.py`
(17 tests). Reliability suites (foundation + engine + API) 133 passed; full backend
suite `tests/` 400 passed in 541.73s (0:09:01), exit 0.

Scope: profiles, analyses, findings, scores, overview, service detail,
dependency read endpoints.

Files: `services/reliability_service.py`,
`services/reliability_serializers.py`, `schemas/reliability.py`,
`api/v1/reliability.py` (first routes), `route_policy.py` entries.

Tasks:

1. Profile CRUD with `expected_version`, version snapshots, SLO same-service
   validation, delete cascade.
2. Analysis runner: fingerprint, idempotent adapter, finding upsert with
   savepoint recovery from unique violation, stale candidates (no
   auto-resolve), `persist_findings=false`.
3. Dependency read endpoints delegating to the engine + `build_twin_graph`.
4. Findings list/detail/transitions with status rules and audit events.
5. Score compute/list/latest/history; throttle rule.
6. Overview and posture report.
7. Runtime control register: `GET`/`POST /reliability/services/{service_id}/controls`
   (upsert by `(control_type, target_ref)`, optimistic locking, applied
   attestation requiring `applied_evidence`); `resilience_control_gap` and
   `resilience_control_unknown` findings; runtime-control subscore input.
8. RTO/RPO objective endpoints: `GET /reliability/objectives` and
   `/reliability/objectives/services/{service_id}/trend`; compliance computed,
   never stored; `rto_rpo_objective_missed` raised by scheduler.
9. Recovery evidence endpoint `GET /reliability/evidence` with tenant filter
   and `entity_type`, `service_id`, `incident_id`, `from`, `to` filters.
10. Audit records for each mutation.

Tests `backend/tests/test_reliability_api.py`:

- CRUD happy path, validation boundaries (`rto_minutes = 0` rejected,
  `rpo_minutes = 0` accepted), optimistic lock conflict `409`.
- Analysis: two identical runs create one finding and increment
  `occurrence_count`; a run that no longer sees it returns it as a stale
  candidate and leaves it open; `persist_findings=false` writes no findings;
  recurrence of a `resolved` finding reopens it.
- Manual finding transitions valid and invalid (`409`), risk-accept requires
  future `until`, scheduler-expired acceptance reopens.
- Controls: upsert creates then updates by `(control_type, target_ref)`;
  missing evidence yields `unknown`; `recommendation_applied: true` without
  `applied_evidence` returns `422`; service order/data separation covered by
  unit tests in P2; no API call changes any runtime config.
- Objectives: list and trend return `unknown` for an unmeasured service,
  `met`/`missed` from drill or recovery provenance; objective cannot be
  written through this endpoint; `measurement_stale` set for old evidence.
- Evidence: results are tenant-filtered and ordered newest first; every listed
  item has a resolvable `entity_type`/`entity_id`; no write route exists.
- Tenant isolation: another organisation's profile/service/SLO returns `404`.
- Permission tests per role for every route added in this phase (viewer read,
  operations manage/analyze, responder read-only for core, auditor read,
  admin all).
- Route policy completeness test remains green (every route registered).

### P4 — Services and API: DR plans, drills, recovery plans/executions (size: L)

Files: `services/dr_service.py`, `services/recovery_service.py`,
`schemas/reliability.py`, `api/v1/reliability.py`.

Tasks:

1. DR plan CRUD, submit/approve/retire, version snapshot on approval,
   author ≠ approver, review date defaults, edit-after-approval working copy.
2. Readiness gap analysis into findings.
3. Drill create/start/complete/cancel; simulate via `twin/simulation.py`; pin
   approved `dr_plan_version_id`; derive outcomes; `simulated` and
   `measured_by` provenance.
4. Recovery plan CRUD with step DAG validation and planned RTO.
5. Recovery execution lifecycle: create (+optional start), approve, step
   start/complete, pause, resume, complete, abort; row locking; step
   materialisation and readiness propagation; optional step failure; required
   step failure creates `recovery_step_failed`; incident timeline append via
   `append_timeline_event` with `TimelineEventType.recovery`; derived RTO/RPO.
6. Audit + notification hooks.

Tests `backend/tests/test_dr_recovery.py`:

- Plan lifecycle transitions, SoD `403`, approval creates immutable version,
  edit after approval keeps previous approved version usable for drills.
- Drill simulation: deterministic result on the fixture graph; `simulated:
  true`; objective evaluation for passed/missed/inconclusive; `counts_toward_
  readiness` false for draft plan or cancelled drill.
- Recovery DAG: validation errors; planned RTO = longest path; step readiness
  after dependency completion; completing out of order `409`; optional vs
  required failure; pause/resume; abort reason required; complete blocked while
  required steps pending.
- Incident integration: timeline event appended with `recovery` type and
  metadata; cross-org incident id rejected.
- SoD: requester without approve lands in `awaiting_approval`; same user
  approving own execution `403`; different approver succeeds.
- Concurrency (two sessions): parallel step completion advances once;
  concurrent start with same idempotency key returns one execution; concurrent
  completion of last two steps completes the execution exactly once.
- Tenant isolation and per-role permission tests for all new routes.

Add to this phase: `services/experiment_service.py` and the 9 experiment
routes (`GET/POST /reliability/experiments`, detail, `approve`, `start`,
`abort`, `complete`, `events`). Simulation executes on `twin/simulation.py`
with `simulated = true` only; start re-checks preconditions and blast radius
against the frozen limit; abort conditions are evaluated each tick; every
transition appends `resilience_experiment_events`; `complete` with
`create_incident: true` on failure or abort creates an incident through the
existing incident service and appends a timeline event; failures raise
`resilience_experiment_failed`, aborts raise `resilience_experiment_aborted`.

Tests `backend/tests/test_experiments.py`:

- Safety contract: `simulated: false` → `422 simulation_only_v1`; blast radius
  over limit → `422 blast_radius_limit_exceeded`; failed precondition →
  `409 conflict`, status unchanged; `approve_required` policy blocks start
  until approved; requester approving own experiment → `403`; `operate` only
  (no approve permission) can run an `operate_sufficient_simulation` experiment.
- Lifecycle and event log: every transition appends one event with
  `seq + 1`; abort reason required; terminal state cannot change; abort
  condition met during simulated run → `aborted` with reason.
- Incident link: `complete` with `create_incident: true` creates one incident
  (idempotent on replay), timeline gets `recovery` event; `false` creates none.
- Idempotency: replayed key returns same experiment; different body → `409`.
- Tenant isolation and per-role permission tests for all experiment routes.

### P5 — Services and API: backups, restores, scheduler (size: L)

Files: `services/backup_service.py`, `services/reliability_scheduler.py`,
`api/v1/reliability.py`, `core/config.py` (scheduler settings), `main.py`
(lifespan start/stop).

Tasks:

1. Backup policy CRUD, cron/timezone validation errors as `400`, retire.
2. Run record/complete/cancel; idempotency required for record; derived
   verification state; retention expiry calculation; `recorded_by` tracking.
3. Verification append; checksum mismatch forces `failed`; SoD self-verify
   `403`; state projection to run.
4. Restore validation create/complete with derived RTO/RPO/objective.
5. Compliance endpoint.
6. Scheduler ticks with per-item isolation, idempotent materialisation,
   missed-run marking, verification overdue, drill overdue, review due, score
   recompute throttling, snapshot pruning, `rto_rpo_unmeasured` for profiles
   with an unmeasured objective older than 7 days, `rto_rpo_objective_missed`
   evaluation from the newest drill/restore/recovery evidence, and pruning of
   `reliability_insights` older than 12 months.
7. Notifications via topic `recovery` with dedupe key; webhook failure never
   rolls back the domain transaction (same posture as existing notification
   callers).

Tests `backend/tests/test_backups.py`:

- Policy validation (cron, timezone, `verification_max_age_minutes >= 1`).
- Run recording with and without checksum; uppercase checksum normalized;
  invalid hex `422`; URI with userinfo `422`; failed run without error code
  `422`.
- Scheduled run materialisation is idempotent across two scheduler ticks;
  missed run marked after grace; cancelled run never marked missed.
- Verification: checksum equal → `passed`; mismatch → `failed` and finding
  `backup_verification_failed`; self-verification by recorder `403`; approver
  override allowed; multiple verifications project the newest verdict.
- RPO compliance: compliant and non-compliant windows; coverage gap finding
  for critical datastore without policy.
- Retention expiry respects `keep_minimum_count`.
- Restore validation derived values and objective.
- Scheduler tests call tick functions directly (no sleeping); one failing
  item does not stop the tick; lifespan registers and cancels the scheduler.
- Permission and tenant tests.

### P6 — Frontend (size: L)

Files:

- `frontend/src/api/types.ts` — M16 types.
- `frontend/src/api/endpoints.ts` — `reliabilityApi` for all endpoints.
- `frontend/src/App.tsx` — routes `/reliability`,
  `/reliability/services/:serviceId`, `/reliability/dependencies`,
  `/reliability/backups`, `/reliability/backups/:runId/verification`,
  `/reliability/recovery`, `/reliability/dr-plans`, `/reliability/objectives`,
  `/reliability/testing`, `/reliability/evidence`.
- `frontend/src/components/AppShell.tsx` — nav group "Reliability" with the
  ten pages (grouped so the top-level nav does not grow by ten items).
- Pages: `ReliabilityOverviewPage.tsx`, `ServiceResiliencePage.tsx`,
  `DependencyExplorerPage.tsx`, `BackupInventoryPage.tsx`,
  `BackupVerificationPage.tsx`, `RecoveryOperationsPage.tsx`,
  `DRPlansPage.tsx`, `RtoRpoDashboardPage.tsx`, `ResilienceTestingPage.tsx`,
  `RecoveryEvidencePage.tsx`.
- `frontend/src/components/reliability/` — `PosturePanel`, `DependenciesPanel`,
  `BackupsPanel`, `RecoveryPanel`, `DrillsPanel`, `DRPlansPanel`,
  `ControlsPanel`, `ObjectivesPanel`, `ExperimentsPanel`,
  `InsightsPanel`, `EvidencePanel`, `shared.tsx`.
- Tests `frontend/src/pages/ReliabilityPages.test.tsx` (plus
  `ResilienceTestingPage.test.tsx`): one mocked-API smoke per page.

Requirements per page (full specs in design doc § Frontend design):

- Loading, empty, error, and permission-denied states;
- 390/768/1440 layouts with no horizontal overflow or clipped text;
- findings show icon/text plus severity label (not colour alone);
- simulated and estimate badges visible next to drill and experiment results
  and scores;
- forms validate required fields inline and surface server `error.message`;
- confirmation required for abort (execution and experiment), retire,
  risk-accept, and step failure;
- control cards show the three levels separately (detected evidence,
  recommendation, applied attestation) and never offer an "apply" button;
- experiment pages show blast-radius limit and abort controls during a run,
  and approval actions are hidden for the requester;
- AI insight cards always render deterministic facts and evidence next to the
  narrative and label fallback (`ai_generated: false`) clearly;
- links from findings/executions/experiments to the existing incident page
  and command timeline when linked.

Tests (Vitest + Testing Library, mocked API as in
`frontend/src/pages/SREPage.test.tsx` and `CommandCenter.test.tsx`):
success/error/empty for each page; form submit maps to the right
`reliabilityApi` call; permission gating hides action buttons for read-only
roles; 390 px class/layout smoke is covered by the browser check below.

Exit gate: `npm run typecheck`, `npm run test -- --run`, `npm run build`.

### P7 — AI resilience insights (size: M)

Files: `services/reliability_insights_service.py`,
`api/v1/reliability.py` (3 insight routes), reuse of
`services/ai_investigator.py` (`LLMClient`, `resolve_llm_config`,
`create_llm_client`) and `security/prompt_guard.py`.

Tasks:

1. `GET /reliability/insights`, `POST /reliability/insights`,
   `GET /reliability/insights/{insight_id}` with `reliability:analyze` on
   generation and `reliability:read` on reads.
2. Deterministic fact builder per `InsightType` from existing tables and the
   P2 pure engine; facts stored in `deterministic_facts` and rendered without
   the model.
3. Evidence allowlist: only references to entities in the same organisation
   and types on the allowlist are included; dropped refs set
   `partial_evidence`.
4. Prompt construction with prompt guard; model output parsed and validated —
   recommendations must cite allowlisted evidence; rejection or
   `LLMUnavailable`/`LLMError` falls back to deterministic narrative with
   `ai_generated: false` and `degraded_reason`.
5. Insights never mutate findings, scores, plans, approvals, executions,
   experiments or incidents; only the insight row is written.
6. Idempotency key on generation; retention pruning covered in P5 scheduler.

Tests `backend/tests/test_reliability_insights.py`:

- Each `InsightType` returns non-empty deterministic facts and a narrative on
  fallback; identical inputs give identical facts.
- Model mocked: valid output stored with `ai_generated: true`; output citing
  unknown evidence is trimmed or rejected; prompt-injection text in telemetry
  evidence is neutralised by the prompt guard; `LLMUnavailable` → fallback
  with `degraded_reason`, status `completed`.
- No-mutation test: snapshot counts/hashes of findings, scores, plans,
  executions, experiments, incidents before and after generation are equal.
- Tenant isolation: evidence from another organisation never appears in facts
  or narrative; cross-org scope returns `404`.
- Permission: `viewer`/`security_auditor` can read, `operate` without
  `analyze` gets `403` on generate.

### P8 — Integration, regression and security hardening (size: M)

1. Cross-module regression: SRE tests, command tests, twin tests, security
   audit chain verification test.
2. End-to-end API script covering all 12 design workflows against a running
   dev backend: service reliability assessment → dependency failure/blast
   radius → backup run ingestion and verification → restore drill → DR plan
   create/approve → DR activation → recovery execution and verification →
   RTO/RPO compliance → controlled resilience experiment → failed experiment
   incident creation → post-recovery review → posture improvement tracking
   (resolved finding, new score snapshot) → evidence list covers each →
   audit chain verifies.
3. Rate-limit behavior on analysis, experiment start, insight generation and
   transition endpoints (existing limiter).
4. Content checks: secret patterns rejected across all JSON fields; error
   responses never include stack traces; `simulated: false` and
   blast-radius over-limit paths exercised.
5. Update docs to match built behavior: `docs/milestone-16-design.md` status
   line, `README.md` milestone list if M16 pages are exposed,
   `docs/ENGINEERING_STATUS.md` row to VERIFIED with fresh evidence, and
   `docs/DEVELOPMENT_ENVIRONMENT.md` if new env vars are added.

### P9 — Final verification and release (size: S)

Commands (run in the repository; `sentinel_test` must be at migration head):

```bash
cd backend
TEST_DATABASE_URL='postgresql+psycopg://postgres@127.0.0.1:5432/sentinel_test' \
  .venv/bin/python -m pytest -q -ra
.venv/bin/python -m compileall -q app
.venv/bin/python -c "import app.main"
```

```bash
cd frontend
npm run typecheck
npm run test -- --run
npm run build
```

Browser check: start preview, verify `/reliability`,
`/reliability/services/:serviceId` and the incident command page at 390, 768
and 1440 px with no page errors, console errors, failed requests, overflow,
clipped text or low contrast; confirm the observation text in the final report.

Exit gate: all commands green; browser check clean; `git status` shows only
intended files; no temporary QA records left behind (name any records created
and deleted).

## Test strategy matrix

| Layer | Tool | Scope | Runs when |
|---|---|---|---|
| Engine unit | `pytest` | `app/reliability/*` pure functions; tables in P2 including controls, experiments, insights | Every engine or schema rule change |
| Migration | `pytest` + Alembic on `sentinel_test` | upgrade/downgrade, constraints, cascades | P1 and before P9 |
| API integration | `pytest` + `TestClient` | routes, services, transactions, tenant isolation | Each API phase |
| Security / RBAC | `pytest` | permission per role per route, SoD, audit events, secret rejection, prompt guard | P3–P5, P7, P8 |
| Concurrency | `pytest` with two DB sessions/threads | finding upsert race, duplicate scheduled run, step completion, idempotent start, experiment transition replay | P4, P5 |
| Scheduler | `pytest` direct tick calls | materialisation, missed/overdue marking, unmeasured objectives, isolation, pruning | P5 |
| Frontend unit | `vitest` + Testing Library | pages, panels, forms, states, permission gating | P6 |
| Build/type | `tsc -b`, `vite build` | types and bundle | P6, P9 |
| Browser | browser tool at 390/768/1440 | ten pages, states, overflow, links | P6, P9 |
| Live API workflow | script against dev backend | all 12 design workflows, timeline/audit, experiment safety, insights fallback | P8 |

Boundary values required in tests (derived from the rules, never hand-typed
expected aggregates):

- RTO/RPO: zero-minute RPO allowed; RTO 0 rejected; exact target equal to
  achieved is "met" (`<=`).
- Score: exact grade boundaries 85, 70, 55, 40 and a subscore floor at 0.
- Retention: exactly `keep_minimum_count` kept; one more than retention window
  expired.
- RPO gap: gap equal to `rpo_minutes` compliant; one minute over not compliant.
- Finding weight missing: exactly 30% is `normal`, above 30% is `low`.
- Cron: first minute of month, leap-day cron, DST spring-forward and fall-back
  in a timezone with DST.
- Step DAG: diamond shape (two parallel paths) uses max path; 200 steps
  accepted, 201 rejected.
- Blast radius: computed critical services equal to `max_critical_services` is
  allowed; one more is `blast_radius_limit_exceeded`; same for `max_nodes`.
- Experiment `abort_conditions`: value equal to threshold does not trigger;
  strictly over triggers on the next tick and ends as `aborted`.
- Objective compliance: achieved equal to target is `met`; one minute over is
  `missed`; unmeasured is `unknown`, not `missed` or `met`.

## Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Graph analysis cost on large twin graphs | Slow request or timeout | Size guard 2,000 nodes / 10,000 edges; bounded path enumeration (depth 6, 50 paths); benchmark in P2 and tune constants |
| Overclaiming DR readiness | Operators trust a score that masks a gap | Data gaps + confidence flag + `estimate: true`; no auto-resolution of findings; UI shows simulated/operator-reported labels |
| State race in recovery execution | Double completion or skipped steps | Row lock on execution, unique `(execution_id, step_id)`, idempotency keys, concurrency tests |
| Scheduler duplication in multi-worker deployments | Duplicate scheduled runs or notifications | Partial unique `(policy_id, scheduled_for)`, conditional status updates, notification dedupe key; documented single-worker limitation matches existing schedulers |
| Scope creep into real failover automation | Safety and policy risk | `is_automated=true` rejected; all actions guided; future automation must go through M5/M6 |
| Cron/timezone parsing bugs | Missed backups or wrong next-run | Restricted parser validated against explicit test table; reuse existing dependency if present; `zoneinfo` standard behaviour |
| Secret leakage through evidence or URIs | Credential exposure | Schema-level rejection of userinfo and credential-like keys; connectors hold secrets; audit stores ids only |
| M15 enum migration churn | Deployment friction | Reuse `TimelineEventType.recovery`; no `ALTER TYPE` |
| AI insight hallucination or unsupported recommendation | Operators act on wrong advice | Narrative always shown with deterministic facts and evidence; recommendations must cite allowlisted evidence; deterministic fallback when model unavailable; advisory only, never mutates state |
| Prompt injection through telemetry, service names or evidence | Model misled or abused | Prompt guard on all inputs; evidence limited to allowlist and truncated; model output schema-validated; no tools or write actions available to the model |
| Experiment safety contract bypass or scope creep | Real fault or unbounded blast radius | `simulated IS TRUE` DB check plus API rejection; frozen scope and blast-radius limit re-checked at start; abort conditions; approval policy; events logged for every tick |
| Control evidence overstated | "Compliant" shown without evidence | `unknown` source never yields `compliant`; applied state is a separate attestation with evidence |
| Documentation drift after build | Misleading docs | P8 updates docs from built behaviour; final checks run after last edit |

## Rollout and rollback

Rollout:

1. Merge in phase order with each phase's gate green.
2. Run `alembic upgrade head` (new tables only, additive migration).
3. Deploy backend, then frontend. New routes and nav item appear; no existing
   response changes.
4. Seed nothing; empty states guide the first profile/plan creation.

Rollback:

- Before M16 rows are created: redeploy previous build; optionally
  `alembic downgrade -1` (drops only empty M16 tables).
- After rows exist: disable the scheduler with
  `RELIABILITY_SCHEDULER_ENABLED=false` (backend setting
  `reliability_scheduler_enabled`) and roll back the frontend nav; leave
  tables in place until a controlled downgrade is approved, since downgrade
  deletes M16 evidence records.

## Definition of done (Phase 2)

- [ ] 21 tables created by one migration from `fa34b07874e6`; upgrade and
      downgrade tested on `sentinel_test`.
- [ ] All 93 catalogue endpoints implemented, registered in `ROUTE_POLICY`,
      permission-tested per role, tenant-isolated.
- [ ] Engine unit tests cover every formula and boundary in the table above,
      including control assessment, experiment safety contract, objective
      compliance and insight fact building.
- [ ] Experiments are simulation-only end to end: `simulated: false` rejected
      by schema and database, blast-radius limit enforced, abort conditions
      evaluated, every transition and tick logged as events.
- [ ] AI insights are advisory only, store deterministic facts with the
      narrative, degrade to a deterministic fallback, and never mutate other
      tables.
- [ ] Scheduler runs in lifespan, stops cleanly, and is covered by direct tick
      tests.
- [ ] All 10 frontend pages load with loading/empty/error/permission states
      at 390/768/1440 with no overflow or clipping; control cards never show
      an apply action.
- [ ] Incident-linked recovery execution and failed experiment creation append
      a `recovery` timeline event and security audit entries verify.
- [ ] Full backend suite, compile/import checks, frontend typecheck/tests/build
      pass after the final edit.
- [ ] Documentation matches built behaviour; `docs/ENGINEERING_STATUS.md`
      records evidence with commands and results.
- [ ] No real infrastructure was called and no secret appears in any file,
      log, audit detail or response.

## Phase status (this change)

Phase 1 design — completed:

- `docs/milestone-16-design.md`
- `docs/milestone-16-data-model.md`
- `docs/milestone-16-api-spec.md`
- `docs/milestone-16-implementation-roadmap.md`
- `docs/ENGINEERING_STATUS.md` updated with M16 design status

P0 contract freeze — completed (documents only):

- `docs/milestone-16-p0-contract-freeze.md`

P1 data model and migration — completed:

- `backend/app/models/reliability.py`, `backend/app/models/enums.py`, `backend/app/models/__init__.py`
- `backend/alembic/versions/a7d3e91c5b42_milestone_16_reliability_foundation.py`
- `backend/app/security/permissions.py` (five `reliability:*` permissions and role matrix)
- `backend/app/reliability/__init__.py`, `backend/app/reliability/constants.py`
- `backend/tests/test_reliability_foundation.py` (23 tests)
- `docs/ENGINEERING_STATUS.md` updated with P1 status and check results

P2 deterministic engine — completed:

- `backend/app/reliability/dependency_analysis.py`, `rto_rpo.py`, `backup_checks.py`,
  `scoring.py`, `recovery_steps.py`, `controls.py`, `experiments.py`, `insights.py`
- `backend/tests/test_reliability_engine.py` (93 tests)
- `docs/ENGINEERING_STATUS.md` updated with P2 status and check results

P3 reliability core services and API — completed:

- `backend/app/services/reliability_service.py`,
  `backend/app/services/reliability_serializers.py`, `backend/app/schemas/reliability.py`
- `backend/app/api/v1/reliability.py` (33 routes across 27 paths) registered in
  `backend/app/api/v1/__init__.py`, with 33 `route_policy.py` entries
- `backend/alembic/versions/b8e4f2a6c1d3_milestone_16_p3_idempotency_columns.py`
  (down_revision `a7d3e91c5b42`) — P3 idempotency key/fingerprint columns and partial
  unique indexes for CR-03
- `backend/tests/test_reliability_api.py` (17 tests)
- `docs/ENGINEERING_STATUS.md` updated with P3 status and check results

- P4 (partial, in progress): `backend/app/services/dr_service.py` — DR plans (CRUD,
  submit, approve, retire, versions, readiness) and drills (list, create, get, start,
  complete, cancel); `backend/app/services/recovery_service.py` — recovery plans (CRUD,
  approve, retire, step-DAG validation) and recovery executions (create, list, get,
  start, approve, step start/complete, pause, resume, complete, abort); P4 schemas in
  `backend/app/schemas/reliability.py`; 32 P4 routes and `route_policy.py` entries in
  `backend/app/api/v1/reliability.py`; `backend/tests/test_reliability_p4_api.py`
  (6 tests passed in 13.22s). P4 experiments are not implemented; several P4 mutations
  accept but do not yet persist Idempotency-Key replay state.

Not started: P4 experiments; P5–P9 tasks — backups, restores, scheduler, experiments,
AI insights integration and frontend pages.
