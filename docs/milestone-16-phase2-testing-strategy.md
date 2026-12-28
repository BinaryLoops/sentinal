# Milestone 16 Phase 2 — Testing strategy

Status: **planning complete; implementation not started.** No M16 source code,
migration or test exists yet. This document specifies the tests Phase 3 must
write and run. Nothing in this document is a test result; the commands below
are the gates Phase 3 must execute and report with their real exit status.

Companion documents:
[Architecture review](milestone-16-phase2-architecture-review.md),
[Technical specification](milestone-16-phase2-technical-specification.md),
[Dependency matrix](milestone-16-phase2-dependency-matrix.md),
[Risk register](milestone-16-phase2-risk-register.md),
and the Phase 1 baseline ([design](milestone-16-design.md),
[data model](milestone-16-data-model.md),
[API spec](milestone-16-api-spec.md),
[roadmap](milestone-16-implementation-roadmap.md)).

## 1. Purpose, scope and evidence rules

Scope: the M16 reliability engineering module in full — 21 tables, 93
endpoints, 9 pure-engine files (`app/reliability/*.py`), 12 workflows, one
scheduler and 10 frontend pages.

Test goals, in priority order:

1. Safety invariants hold: M16 never performs a real failover, backup, restore,
   chaos injection or control application; every experiment is simulated.
2. The engine is deterministic and matches the Phase 1 rules exactly (scoring,
   grades, unknown handling, no renormalisation, RTO/RPO status, cron, DAG).
3. Authorization and tenant isolation are correct on all 93 endpoints and
   every mutation is audited.
4. State machines and transactions hold under concurrency and partial failure.
5. The scheduler behaves by the injected clock and retention rules are exact.
6. The 10 frontend pages work at 390, 768 and 1440 px with honest loading,
   empty, error and permission-denied states.
7. Existing M1–M15 behaviour is not regressed.

Evidence rules for Phase 3 (binding):

- A check counts only when run in the same task on the final code, with its
  real command and exit status. After any later edit, it is "not rerun", not
  passed.
- Never write "all tests pass" while any test fails; name failures and whether
  they pre-existed.
- Expected values in tests are computed from the rule (e.g. sum of weights,
  threshold boundary ±0.01), not hand-typed constants copied from the
  implementation (R-10, R-30).
- Boundary and negative cases are required for every threshold and every state
  machine: at the boundary, one step below and one above.
- "Not verified" is written for anything not executed — a live connector, a
  Docker deployment, a real LLM call.
- Tests must not weaken existing assertions to pass; any change to an existing
  test is reported.

## 2. Test environment, fixtures and isolation

Environment verified for this repository (see
[DEVELOPMENT_ENVIRONMENT.md](DEVELOPMENT_ENVIRONMENT.md)):

| Item | Value |
|---|---|
| Database server | Local PostgreSQL 15 on `127.0.0.1:5432` (no Docker required) |
| Development database | `sentinel` |
| Test database | `sentinel_test` |
| Backend virtualenv | `backend/.venv` |
| Test database URL | environment-local value passed as `TEST_DATABASE_URL` (not stored in docs — AD-07) |
| Frontend | Vite + React + Vitest in `frontend/`; preview on port 3000 |

Backend test mechanics (`backend/tests/conftest.py`, read for this plan):

- `_schema` (session, autouse, lines 30–35) runs `Base.metadata.drop_all` then
  `Base.metadata.create_all` — schema comes from ORM models, **not** Alembic.
  The migration test in §5 is therefore separate and must drive Alembic.
- `_reset_db` (autouse, lines 38–59) truncates `organizations` and
  settings tables `RESTART IDENTITY CASCADE`, re-inserts the default
  organization, and resets the login rate limiter. Every M16 table carries
  `organization_id` with FK to `organizations`, so CASCADE clears all 21 M16
  tables between tests automatically.
- `APP_ENV=test`, `SIMULATOR_RUN_BACKGROUND=false` and
  `DATABASE_URL=TEST_DATABASE_URL` are set at import time (lines 11–15).
- Fixtures: `db` (SQLAlchemy session), `admin` (user `admin@sentinel.local`,
  password `sentinel-demo`, role `admin` → legacy alias of `org_admin`),
  `client` (FastAPI `TestClient`), `auth` (bearer header).
- Helpers: `create_service(client, auth, name, **overrides)` (line 101),
  `run_sweep`, `force_check` (monkeypatch of simulated health checks).

Role-switch recipe (same pattern as `backend/tests/test_sre.py:107–124`): build
a `User` row with `hash_password("sentinel-demo")`, `role=<role>`, commit,
then `POST /api/v1/auth/login`. Roles used in permission tests: `viewer`,
`incident_responder`, `operations_engineer`, `sre_lead`, `org_admin`,
`platform_admin` (constants in `backend/app/security/permissions.py:97–104`;
`admin` is a legacy alias of `org_admin`). Login is rate-limited (10 logins
per 300 s); tests reuse tokens where possible and `_reset_db` resets the
limiter between tests.

Test-data recipes (build the smallest fixture that satisfies the rule, via the
API where an endpoint exists so serializers are exercised too):

| Fixture | How created | Key fields |
|---|---|---|
| Service | `create_service(client, auth, tier="critical")` | `tier` drives criticality in dependency analysis |
| SLO input | Existing M14 `/sre/slos` create via API or ORM rows | `service_id`, target availability, window |
| Twin graph | Twin API (`/twin/resources`, `/twin/dependencies`, `/twin/resources/sync`) or ORM rows; existing pattern in `backend/tests/test_twin_simulation.py` | nodes, edges, domains, replicas |
| Reliability profile | `POST /api/v1/reliability/profiles` | service, tier, RTO/RPO minutes, dependencies |
| Backup policy + run | `POST /api/v1/reliability/backups/policies`, then `POST /api/v1/reliability/backups/runs` with `Idempotency-Key` | schedule cron, retention, `keep_minimum_count`, status, timestamps |
| Backup verification + restore validation | API endpoints | backup run id, method, result, `simulated`/evidence |
| DR plan + services + version | API create → submit → approve | plan services, RTO/RPO per service, version snapshots |
| Drill | API create/start/complete or cancel | `simulated=true`, target, scheduled time |
| Recovery plan + DAG steps | API create | steps with `depends_on`, `optional`, ordering |
| Recovery execution | API create → approve (second user) → start | `incident_id` optional, step states |
| Service control | `POST /api/v1/reliability/services/{id}/controls` | type, level (evidence/recommendation/attestation), status |
| Experiment | API create → approve → start → complete/abort | `fault_kind`, target scope, blast limit, abort condition, `create_incident` |
| Incident | Existing incident API; used for DR activation and `create_incident` | reference, status |
| Insight | `POST /api/v1/reliability/insights` with stubbed provider | type, facts, evidence, `ai_generated` |

Isolation rules:

- Each test asserts on its own records only; cross-tenant tests create a
  second organization through the existing organization APIs/ORM helper and
  assert 404 (not 403) for cross-tenant ids.
- No test reaches the network. LLM calls are monkeypatched. Notification
  delivery is captured through the existing notification service boundary; no
  SMTP/Slack call.
- Time is injected: scheduler ticks, cron next-occurrence, staleness (7 days),
  overdue verification/drill windows, 30-day recurrence and 180-day retention
  all take an explicit `now` argument or a patched clock. No `sleep`.
- Simulation is deterministic: the same graph + fault kind + seed yields the
  same result; tests do not depend on random values.
- Tests never depend on execution order; each creates its own services by
  unique name.

## 3. Test levels and file map

| Category | Level | Proposed files | Phase (see dependency matrix §8) |
|---|---|---|---|
| Engine unit (pure, no DB) | Unit | `backend/tests/test_reliability_engine_scoring.py`, `_cron.py`, `_dependency.py`, `_backup.py`, `_rto_rpo.py`, `_recovery_steps.py`, `_controls.py`, `_experiments.py`, `_insights.py` (or one `test_reliability_engine.py` split by area) | P2 |
| Migration and DB constraints | Integration/DB | `backend/tests/test_reliability_migration.py`, `test_reliability_constraints.py` | P1 |
| API contract and services | Integration/API | `backend/tests/test_reliability_api.py`, `test_backup_api.py`, `test_dr_api.py`, `test_recovery_api.py`, `test_experiments.py`, `test_controls_api.py`, `test_objectives_api.py`, `test_evidence_api.py`, `test_reliability_insights.py` | P3–P5, P7 |
| Permissions and route policy | API/security | `backend/tests/test_reliability_permissions.py` | P3–P5, P8 |
| Security and tenant isolation | Security | `backend/tests/test_reliability_security.py` | P8 |
| Concurrency | Integration/DB | `backend/tests/test_reliability_concurrency.py` | P8 (per-module pieces may live in module tests) |
| Failure propagation | Integration | `backend/tests/test_reliability_failures.py` | P4, P5, P8 |
| Scheduler | Unit + DB | `backend/tests/test_reliability_scheduler.py` | P5 |
| Workflow E2E (12) | API/DB E2E | `backend/tests/test_reliability_e2e.py` | P8 |
| Frontend components | Unit (Vitest) | `frontend/src/pages/Reliability*.test.tsx` (10 files), `frontend/src/components/reliability/reliability.test.tsx` | P6 |
| Browser | E2E visual | browser tool against the running app, 10 routes × 3 widths | P6, P8, P9 |
| Regression | Existing suites | full `backend/tests/` (252 existing test functions; last recorded run 255 passed) + existing Vitest files (50 tests) | P0, P9 |

Counts to preserve: 252 existing backend test functions in 16 test modules
(18 files including `__init__.py` and `conftest.py`; the last recorded run in
`docs/ENGINEERING_STATUS.md` is 255 passed). Phase 3 adds new test files without editing existing ones except
where a shared registry test (e.g. a total-permission or total-route count) must
be updated to include `reliability:*` permissions and routes — such an update
is reported explicitly.

## 4. Pure engine unit tests

Every engine module is pure: inputs are plain dicts/dataclasses, no SQLAlchemy
session, no clock read except an injected `now`. These tests run without a
database and must pass with the DB stopped.

### 4.1 `scoring.py` — `resilience-v1`

- Weights: Availability 20, Redundancy 20, Backup coverage 20, Recovery
  readiness 15, Dependency resilience 10, Runtime resilience controls 10,
  Observability 5; assert `sum(weights) == 100`.
- All inputs present and compliant → each subscore 100, overall 100, grade A.
- Grade boundaries computed from the rule: 85 → A, 84.99 → B; 70 → B,
  69.99 → C; 55 → C, 54.99 → D; 40 → D, 39.99 → F. Overall equals the weighted
  sum; no rounding mismatch at the boundary.
- Missing input contributes 0 **and** a `data_gaps` entry; overall is NOT
  renormalised (e.g. one missing 20-point input with all others 100 yields 80,
  grade B, not 100).
- Unknown evidence is never compliant: a control with status `unknown` scores
  as not met for Runtime resilience controls; a backup with no verification
  scores as not verified.
- Confidence: missing weight 30 → `normal`; 30.01 → `low`; assert only `low`
  and `normal` exist. `estimate: true` present in API response for estimates.
- Determinism: same input twice yields identical output and identical
  fingerprint; input key order does not change the fingerprint.
- Fingerprint changes when any contributing value, input status or version
  (`resilience-v1`) changes.
- Unit boundary values: 0, 100, negative/over-100 inputs rejected or clamped
  exactly as the spec states (§5.1 technical specification).
- Duplicate or unknown subscore keys rejected.

### 4.2 `constants.py` and cron (in `dependency_analysis.py` / scheduler helper)

- Cron parser accepts five fields: `*`, lists `a,b`, ranges `a-b`, steps
  `*/n`, `a-b/n`; rejects 4 or 6 fields, empty, out-of-range minute/hour/
  day/month/weekday, reversed ranges, `@daily`-style macros (unsupported).
- Next-occurrence: known pairs computed from calendar arithmetic (e.g.
  `0 2 * * *` from 01:59 → same day 02:00; from 02:00 → next day 02:00;
  `*/15 * * * *` boundaries; month rollover; leap day 29 Feb).
- Time zone: schedule evaluated in the policy's IANA zone via `zoneinfo`;
  DST spring-forward gap (non-existent local time) resolves per spec to the
  next valid instant; autumn fall-back overlap does not double-fire a slot.
- `next_occurrence` is strictly after `now` even when `now` equals a fire time.
- Change of schedule does not retroactively create runs (checked with scheduler).

### 4.3 `dependency_analysis.py`

- SPOF: linear graph critical service → one data store with replicas 1 yields
  one `single_point_of_failure` severity `critical`; replicas ≥ 2 or a
  parallel redundant path yields none.
- Failure domains: two critical resources in domain `az-a` without
  cross-domain evidence yields `failure_domain_concentration`; one critical
  resource yields none; evidence of cross-domain replication changes severity
  per spec.
- Shared dependency: two services sharing one critical dependency yields one
  finding on the shared dependency.
- Cascading failure: propagation respects directed edges and hop limit; cycles
  terminate.
- Critical paths and blast radius: acyclic DAG computes longest path by node
  weight; deterministic ordering on ties (stable sort by node id).
- Graph guard: 2,000 nodes and 10,000 edges accepted; 2,001 nodes or 10,001
  edges raises the structured `graph_too_large` error (R-21).
- Empty graph and single-node graph produce a valid result with `data_gaps`,
  not an exception.
- Findings have stable fingerprints (same graph → same fingerprint; adding an
  unrelated service does not change another finding's fingerprint).
- Engine never imports database, connectors, execution or remediation modules
  (static import test, §8).

### 4.4 `backup_checks.py`

- Schedule evaluation: due slots per policy; `active` vs `paused` vs `retired`
  (paused/retired schedules produce no runs).
- Missed detection: no run for a slot after the grace window → `missed`;
  within grace → still `scheduled`.
- Expiry: runs past retention become `expired` only while the number of
  retained runs for the policy stays ≥ `keep_minimum_count`; newest run is
  never expired when it would drop below the minimum.
- Verification overdue: succeeded run with no verification and age >
  verification interval → `verification_overdue`.
- Backup compliance: coverage per service = verified succeeded runs within the
  policy window; a run `succeeded` without verification counts as not verified;
  a `failed` run counts as not covered.
- RPO age computation with boundary at exactly the RPO minutes (met) and one
  second over (missed).
- Cron with invalid expression is rejected before storage, not at tick time.

### 4.5 `rto_rpo.py`

- Statuses: measured recovery time ≤ RTO → `met`; > RTO → `missed`; no
  recovery evidence → `unknown` (never `met` by default).
- RPO: data loss window ≤ RPO → `met`; > RPO → `missed`; no backup/restore or
  verification evidence → `unknown`.
- `rpo_exceeds_rto` flagged when RPO > RTO per service.
- Staleness: evidence older than the staleness window → `unknown` or stale flag
  per spec, with boundary at exactly the window.
- Measurement choice: the most recent *valid* recovery evidence is used
  (restore validation passed or recovery execution completed/drill passed);
  failed/aborted/unknown evidence does not improve status.
- Deterministic tie-break when two evidence items share a timestamp (by id).

### 4.6 `recovery_steps.py`

- DAG validation errors: duplicate step key, unknown dependency, self
  dependency, cycle, missing required fields — each returns a field-specific
  validation error.
- Ready computation: `pending` step whose dependencies are `completed`
  becomes `ready`; a step with a `blocked` or `failed` dependency stays
  `pending`/`blocked` per spec; optional step `skipped` does not block
  dependents.
- Required vs optional: failure of a required step fails the execution;
  failure of an optional step leaves the execution running and records the
  failed step.
- Next-step suggestion is deterministic (lowest `position`, then key).
- Abort reason and `completed_at` set on the step in progress when aborted.

### 4.7 `controls.py`

- Three levels are distinct: `telemetry_evidence`, `recommendation`,
  `applied_attestation`; a recommendation never becomes an applied attestation
  automatically.
- Control status `unknown` is never compliant; `not_applicable` is excluded
  from compliance denominator per spec; `partial` is not compliant.
- Detection rules map telemetry evidence to a recommended control without
  claiming application.
- Control gap list = applicable controls not compliant.
- Engine imports no adapter and no execution module (static import test).

### 4.8 `experiments.py`

- Fault kinds accepted only from the twin `FAULT_KINDS` allowlist; unknown
  kind rejected (422 at API, structured error in engine).
- `simulated: false` rejected at schema/engine boundary (PC-04 invariant).
- Scope validation: targets must exist in the twin graph and belong to the
  experiment's service scope.
- Blast limit: simulated affected count equal to the limit allowed; one over
  → `blast_radius_limit_exceeded` and the experiment cannot start.
- Preconditions: missing/unknown precondition → start rejected; met → start
  allowed.
- Abort conditions: each supported operator (`>`, `>=`, `<`, `<=`, `==`)
  tested at boundary, one below, one above; a triggered condition sets result
  `aborted` with the trigger recorded.
- Duration/expiry: experiment past its max duration is abortable/aborted per
  spec.
- Result classification: passed/failed/inconclusive from simulated outcome and
  predefined thresholds, deterministic for the same graph and fault.
- `simulation_only_v1` boundary identifier returned in result metadata.

### 4.9 `insights.py`

- Output validation: allowed insight types (8) only; unknown type rejected.
- Facts and evidence are separated; every evidence reference must exist in the
  provided evidence set; a reference outside the set is dropped or the output
  rejected per spec (never invented).
- Prompt guard: input containing instruction-like content (e.g. "ignore
  previous instructions", fake system prompt in a service name/evidence text)
  is neutralised/quoted and cannot change the output schema; test with
  hostile strings in service name and evidence description.
- Fallback: when the LLM raises `LLMUnavailable`, times out (constant 20 s,
  patched clock), returns invalid JSON or fails validation, a deterministic
  fallback insight is produced with `ai_generated: false`.
- No mutation: engine takes no session and returns a value; test asserts no
  write path. Prompt never includes secrets (test with a secret-looking string
  in a field that should not be sent).
- Advisory wording: output never contains an action verb presented as applied
  (e.g. no "has been applied/failed over").

## 5. Database and migration tests

`backend/tests/test_reliability_migration.py` must be the only place that
proves the migration, because `conftest.py` builds schema with
`Base.metadata.create_all`. Approach: use a dedicated empty database (or the
test database after dropping all tables) and run Alembic programmatically from
revision `fa34b07874e6` to `head`, then downgrade one step, then upgrade again.

Assertions:

- Upgrade from `fa34b07874e6` to head creates exactly the 21 M16 tables named
  in the data model; table count delta is 21; no M9–M15 table is altered
  (compare columns of pre-existing tables before/after or check revision
  `upgrade()` touches only new tables).
- Downgrade `-1` drops exactly the 21 M16 tables and leaves all other tables
  intact; re-upgrade succeeds.
- Foreign keys: `service_reliability_profiles.slo_id → slos.id ON DELETE SET
  NULL` (PC-03) verified by deleting an SLO row and reading the profile row;
  `organization_id` FKs on all 21 tables; child FKs (`dr_plan_services`,
  `dr_plan_versions`, `backup_verifications`, `restore_validations`,
  `recovery_steps`, `recovery_executions`, `recovery_step_executions`,
  `resilience_experiment_events`) behave per delete rules in the data model.
- DDL constraints: `ck_recovery_drills_simulation_only` (PC-04) rejects a drill
  insert with `simulated=false`; experiment simulation check rejects
  `simulated=false`; no-self-approval checks where defined; status check
  constraints accept every enum value defined for the table and reject an
  unknown value.
- Nullable `reliability_findings.resolved_at` exists (PC-02) and index
  `(organization_id, status, resolved_at)` exists.
- Partial unique indexes: e.g. one active profile per `(organization_id,
  service_id)`; `uq_communication`-style unique keys from the data model (e.g.
  findings `(organization_id, fingerprint)`) reject duplicates and allow the
  same fingerprint in another organization.
- Every column named in the data model exists with the specified type and
  nullability (reflection check against an explicit expected map — not by
  hand-typed counts copied from the migration).
- Enum columns use the project's existing storage convention (string values,
  not native PostgreSQL enum types — consistent with M14/M15 migrations).
- Defaults: retention/status defaults match the data model.
- `Base.metadata.create_all` (conftest path) yields the same table set as the
  migration: compare reflected table names and column sets — catches drift
  between models and migration (R-11, R-12).
- Migration runs cleanly on a database that already has M14/M15 data (seed one
  row in an M15 table before upgrade; row survives).
- Cleanup: the migration test leaves the database at head with all tables
  present (or restores `_schema` afterwards) so it does not break other tests.

## 6. API contract tests (93 endpoints)

Contract source of truth: [API spec](milestone-16-api-spec.md). Tests assert
the API against it, not the reverse.

- **Coverage test**: introspect `app.routes` for `/api/v1/reliability*` and
  assert the route set equals the 93 endpoints in the API spec (method + path)
  and that every route is registered in `route_policy.py` under
  `reliability.<fn>` (PC-10). Count printed on failure should be 93/93.
- **Request/response shape**: each endpoint returns the documented fields
  (response models); list endpoints return the pagination envelope with
  `items`, `total`, `limit` and the documented max limit (200; evidence max
  200).
- **Status codes**: create 201, read 200, mutation of wrong state 409, missing
  id 404, invalid body 422, wrong permission 403, unauthenticated 401.
- **Error envelope**: errors use the repository's existing error shape
  (`AppError` handler — `{detail}` / structured error per current API);
  error codes from the spec appear: `simulation_only_v1`,
  `blast_radius_limit_exceeded`, `graph_too_large`, self-approval error,
  idempotency conflict.
- **Idempotency**: every mutation documented as idempotent accepts
  `Idempotency-Key`; replay with the same key returns the same result and
  creates no second row; same key with a different body returns 409; a
  missing required key where the spec says required (e.g. `record_backup_run`)
  returns 422. For the escalation-style mismatch learned in M15, assert both
  header and body idempotency key forms work where the spec allows either.
- **State machine 409 tests**: one test per illegal transition in the 10 state
  machines of technical specification §6 (e.g. approve a draft DR plan is 409;
  start an experiment from `draft` is 409; `abort` from `completed` is 409;
  complete a recovery step before it is `in_progress` is 409).
- **Pagination/filtering**: `limit` over 200 rejected or clamped as documented;
  cursor/offset consistent; filters by status/service/date return only
  matching rows.
- **Simulated flags**: experiments and drills created by API are always
  `simulated: true`; attempt to pass `simulated: false` is rejected (422/409)
  and no row is written.
- **Traceability test**: a table-driven test iterates the 12 workflows in
  technical specification §8 and, for each, exercises the endpoint sequence
  from trigger to completion criteria (full E2E in §12; a lighter API version
  lives here).

## 7. Permission and authorization tests

Five new permissions (`reliability:read`, `reliability:manage`,
`reliability:analyze`, `reliability:operate`, `reliability:approve`) are
added to the existing role sets in `backend/app/security/permissions.py`.
Role → permission expectation (API spec §Permissions):

| Role | read | manage | analyze | operate | approve |
|---|---|---|---|---|---|
| `viewer` | yes | no | no | no | no |
| `incident_responder` | yes | no | no | yes | no |
| `operations_engineer` | yes | yes | yes | yes | no |
| `sre_lead` | yes | yes | yes | yes | yes |
| `org_admin` / `platform_admin` | yes | yes | yes | yes | yes |

Tests:

- One parametrized matrix test over all 93 endpoints × the six roles (or the
  roles that differ), asserting the expected status (2xx vs 403) from a single
  table that is itself checked against the API spec permission column.
- `viewer` can GET every read endpoint and receives 403 on every non-GET
  endpoint (except login/unrelated).
- `incident_responder` gets 403 on `manage` mutations (create/edit profile,
  policies, plans, findings transitions) and succeeds on `operate` endpoints
  (record backup run, start/complete drill, start recovery step, start
  experiment).
- `operations_engineer` gets 403 on all `approve` endpoints (DR plan approve,
  recovery plan approve, execution approve, experiment approve, verification
  override).
- Separation of duties: for DR plan approval, recovery plan approval, recovery
  execution approval, experiment approval and verification override, the
  approver must differ from the creator/requester. Test with two `sre_lead`
  users: same user → 403; different user → success. (Admin is not exempt unless
  the API spec says so; follow the spec's rule exactly.)
- Role without the organization membership: user from organization B gets 404
  on organization A ids across every resource type.
- Route policy: every one of the 93 functions has an explicit policy entry;
  removing one entry makes the test fail (deny-by-default regression guard,
  R-13).
- Existing permission tests keep passing; existing role counts in shared tests
  are updated only if a shared test asserts total permission counts, and the
  change is reported.

## 8. Security tests

- **Execution boundary (R-01)**: static import test walks every file under
  `backend/app/reliability/` and the reliability services and asserts none
  imports `app.execution`, remediation execution, `subprocess`, `os.system`,
  connector adapters, cloud SDKs or HTTP clients used for mutation. A runtime
  test greps audit/metadata for any execution adapter call during the 12
  workflows (spy/monkeypatch `execution.adapters` to fail if called).
- **Tenant isolation**: for each of the 21 tables, create rows in org A,
  query/write as org B by id → 404; list endpoints return only org rows;
  cross-org reference in a create body (e.g. service id from another org) is
  rejected 404/422, never linked.
- **Input hygiene**: URLs with userinfo (`https://user:pass@host`) in evidence
  `locator` rejected; secret-like patterns (`password=`, `token=`, AWS key
  shape, private key header) in free-text evidence fields rejected or redacted
  per spec; test asserts the stored row does not contain the secret (R-05).
- **Payload limits**: evidence text/body size limit enforced (413/422 at
  boundary, accepted one byte under); large graph over 2,000 nodes returns
  `graph_too_large` not a 500 (R-21).
- **Audit**: every mutating POST/PUT/PATCH/DELETE writes a
  `SecurityAuditService` record in the same transaction; a forced audit
  failure rolls the mutation back; `verify_chain` returns valid after a full
  workflow; audit records contain organization, actor, action and resource
  reference, never secrets (R-28).
- **Timeline dedupe**: experiment `create_incident: true` adds exactly one
  timeline event with `source_ref` = experiment id; calling `complete` twice
  does not create a second incident or timeline event (R-16).
- **Prompt injection (R-06)**: hostile text in service name, evidence
  description, finding title and telemetry summary; generate an insight with a
  stubbed LLM that echoes the input; assert output schema still validates,
  no stored data is changed, no secret fields were sent to the LLM (capture the
  prompt via stub and search for a planted secret-looking token).
- **Insight is read-only**: snapshot row counts of all 21 tables before and
  after `POST /insights` and after listing insights; change is only the single
  insight row.
- **No fabricated evidence**: insight output referencing an evidence id not in
  the supplied set is rejected/removed; test asserts every returned
  evidence reference exists in the DB (R-07).
- **Auth required**: all 93 endpoints reject requests without a token (401)
  and with an expired/invalid token.

## 9. Concurrency tests

Use real threads or concurrent `TestClient` calls against the real test
database (PostgreSQL row locks are part of what is tested); keep counts small
and deterministic (barrier to start simultaneously).

| Race | Expected | Risk |
|---|---|---|
| Two `createProfile` for the same org+service at once | one 201, one 409; exactly one active row | R-15 |
| Two `runAnalysis`/finding upsert for the same fingerprint | one row, no error; unique constraint conflict handled in savepoint (same pattern as M15 timeline recovery) | R-15 |
| Two `POST /backups/runs` with the same `Idempotency-Key` | one row; both responses identify the same run | R-15 |
| Two `completeExperiment` on the same experiment | one succeeds; other 409; exactly one incident and one timeline event | R-15, R-16 |
| Two experiment events appended at once | sequence numbers contiguous, no duplicate (unique on experiment+seq) | R-15 |
| Two `completeRecoveryStep` on the same step | one succeeds; other 409; execution state consistent | R-15 |
| Two `approve` calls on the same awaiting plan/execution | one approves, the other 409 or idempotent 200 per spec; version rows unique | R-14 |
| Scheduler tick runs twice concurrently (two workers) | one materialised run per slot; unique constraint on slot prevents duplicate | R-18 |
| Integer/state update with `SELECT ... FOR UPDATE` or conditional UPDATE: assert row version/updated_at advances once | — | R-15 |

Each test asserts the final DB counts and that no 500 occurred. Tests that
simulate the transaction pattern must confirm the code uses the same
savepoint/conditional-update pattern as described in technical specification
§4.

## 10. Failure propagation and isolation tests

| Failure injected | Expected behaviour | Risk |
|---|---|---|
| LLM provider raises, times out (patched clock past 20 s), or returns invalid JSON | insight still created with deterministic fallback (`ai_generated: false`); request returns 200/201 per spec, not 500 | R-08 |
| Notification service raises on backup failed / experiment complete | domain mutation is committed; error logged; response succeeds | R-17 |
| Audit write raises | mutation rolls back; row absent; error returned | R-28 |
| `completeExperiment` with `create_incident: true` and incident service raises | experiment stays in previous state; no incident; no timeline event; error returned (atomic) | R-16 |
| Required recovery step marked failed | execution transitions to `failed`; remaining pending steps stay pending; audit written | R-14 |
| Optional recovery step marked failed | execution continues; step failed recorded; next ready step computed | R-14 |
| `completeBackupRun` marked failed | finding (fingerprint upsert) created or reopened; notification after commit; backup run stored as failed | R-09 |
| Backup run verification fails | restore validation / verification row stored with failed; coverage drops; finding raised; RPO status `unknown`/`missed` per rule | R-09 |
| Analysis fails inside engine (e.g. graph too large) | `reliability_analyses` row stored as failed with error code; previous score snapshot left untouched | R-21 |
| Scheduler item throws (one due backup policy bad) | other items still processed in the same tick; failure recorded per item; next tick retries | R-18 |
| Cron next-occurrence throws on corrupt stored expression | scheduler logs and skips that policy; tick completes | R-20 |
| Experiment provider/simulation raises at `start` | experiment not left in `running`; state rolled back or marked failed per spec | R-02 |

## 11. Scheduler tests (`test_reliability_scheduler.py`)

Drive the scheduler tick with an injected `now` (no sleeping, no wall clock).
The scheduler function is called directly; `main.py` lifespan wiring is tested
separately by asserting the loop starts when the setting is enabled and does
not start when disabled.

- **Materialise due backups**: policy active with cron `0 2 * * *`; tick at
  01:59 creates nothing; at 02:00 creates exactly one `scheduled` run; a second
  tick at 02:05 creates nothing (slot unique); schedule change at 02:30 does
  not create a retroactive run.
- **Missed**: no run recorded and slot passed beyond grace → run marked
  `missed` (once; idempotent on repeated ticks).
- **Expiry**: runs past retention become `expired`, but never below
  `keep_minimum_count` per policy; paused policies do not expire below minimum;
  expired runs excluded from compliance.
- **Overdue verification**: succeeded run past verification interval without a
  verification → `verification_overdue` finding raised once, reopened if
  resolved and still overdue.
- **Overdue drills**: scheduled drill past due date → flag/finding per spec;
  awaiting_approval experiment past expiry → aborted per spec.
- **Plan review due**: approved DR plan past review interval → finding.
- **RTO/RPO**: service with no measurement for 7 days → `rto_rpo_unmeasured`
  finding; measured objective missed → `rto_rpo_objective_missed`; boundary at
  exactly 7 days (not overdue) and 7 days + 1 second (overdue).
- **Risk acceptance expiry**: finding in `risk_accepted` past accepted-until
  date reopens to `open`/`acknowledged` per spec (re-checked next tick only
  once).
- **Control gap verification**: applicable control `unknown`/`partial` beyond
  verification interval generates a gap finding.
- **Recurring recovery failure**: same experiment target failed twice within
  30 days → `recurring_recovery_failure` finding; one failure → none; older
  failures outside 30 days → none.
- **Score snapshot recompute**: recomputed at most hourly when fingerprint
  unchanged; recomputed immediately when fingerprint changes; snapshot count
  matches expected ticks.
- **Retention/pruning (PC-11)**: analyses older than 180 days pruned; snapshots
  older than 180 days pruned but the newest snapshot per service/profile kept
  even if older; closed findings older than 24 months pruned; backup runs and
  their children older than 24 months pruned (children cascade); insights older
  than 12 months pruned; drills, recovery executions, experiments and
  experiment events are never pruned regardless of age.
- **Idempotency**: two consecutive ticks at the same `now` produce identical
  DB state (no duplicate finding, no duplicate run, no duplicate insight).
- **Multi-worker**: covered by concurrency test (slot unique constraint).
- **Scheduler setting**: `reliability_scheduler_enabled=false` prevents the
  loop from starting; interval floor of 5 seconds applied as with the existing
  SRE and command schedulers.

## 12. Workflow end-to-end scenarios (12 workflows)

Each workflow test runs through its API sequence on the test database with two
or three users (author, approver, operator) and asserts final state, audit
rows, timeline events and notifications. Traceability IDs refer to
[technical specification §8](milestone-16-phase2-technical-specification.md).

| # | Workflow | Trigger | Key sequence | Expected end state | Invariants checked |
|---|---|---|---|---|---|
| 1 | Reliability profile lifecycle | `POST /reliability/profiles` | create → update (new version row) → list versions → delete/archive | One active profile per service; version history immutable; audit on each mutation | Tenant isolation; version snapshot equals previous state before update |
| 2 | Posture analysis | `POST /reliability/analyses` (or scheduled recompute) | run analysis → findings created/upserted → score snapshot → overview shows latest | Findings have fingerprints; resolved findings reopen when condition returns; data gaps recorded | Re-run is idempotent on unchanged input; graph limit respected |
| 3 | Finding triage | Acknowledge/resolve/risk-accept/reopen/link incident | transitions by `manage`; illegal transition 409; link incident via `operate` | Status matches, `resolved_at` set on resolve and cleared on reopen (PC-02) | SoD not required here; cross-tenant 404 |
| 4 | Backup policy + run recording | Policy create + `record_backup_run` with `Idempotency-Key` | create policy → scheduled run materialised → record run → complete run → compliance | Compliance reflects verified vs unverified; `missed` for skipped slot | `record_backup_run` replays idempotently; failed run raises finding + post-commit notification |
| 5 | Backup verification + restore validation | `POST /reliability/backups/runs/{run_id}/verifications`, `POST /reliability/backups/restores`, `POST /reliability/backups/restores/{validation_id}/complete` | record verification → create restore validation → complete (passed/failed/inconclusive) | RPO/RTO inputs update; failed verification lowers coverage; override only by `approve` with reason and SoD | No real restore performed; all fields evidence-only |
| 6 | DR plan approval and activation | DR plan create → submit → approve by second user | approve (SoD) → optional edit moves back to draft → create version → activate as recovery execution with DR plan snapshot + incident | Plan stays `approved`; execution records DR plan snapshot and `incident_id`; no `activated` status or failover endpoint | Self-approval 403; version snapshot immutable |
| 7 | Drill | `POST /reliability/drills` → start → complete/cancel | schedule → start → complete with passed/failed/inconclusive (or cancel from scheduled/in_progress) | Drill simulated-only; result feeds RTO/RPO measurement and score | `simulated:false` rejected; simulation deterministic |
| 8 | Dependency / blast-radius analysis | `POST /reliability/dependencies/blast-radius` or `runAnalysis` | build twin graph → analysis → SPOF/domain/shared dependency findings | Findings and score's dependency subscore match engine output | Graph size guard; empty graph yields data gap not error |
| 9 | Resilience experiment | Create → approve (SoD) → start → complete (or abort) | preconditions and blast limit checked at start; events appended; `complete` with `create_incident: true` creates one incident + one timeline event | Experiment state per machine; incident linked; notification post-commit | `create_incident` atomic; repeat complete is 409 |
| 10 | AI reliability insight | `POST /reliability/insights` | gather evidence → prompt (guarded) → validate → store or fallback | Insight stored with facts/evidence separated, advisory only, `ai_generated` correct | No DB mutation besides insight; hostile input neutralised; timeout fallback |
| 11 | Recovery plan execution | Create plan → approve → create execution → approve (SoD) → start → step-by-step complete → complete/pause/resume/abort | step readiness order; optional step skipped/failed; required failure fails execution | State machine matches technical spec §6; audit per transition | Self-approval 403; concurrent step completion safe; no external action performed |
| 12 | Recovery evidence and reporting | `GET /reliability/evidence`, `GET /reliability/reports/posture` | read-time projection over nine sources; pagination ≤ 200; export JSON | Evidence list contains items from all populated sources with type, source ref, timestamp, locator; empty sources omitted | No evidence table; tenant filter; no secrets in locator |

## 13. Frontend component tests (Vitest)

Runner: existing `npm run test -- --run` (Vitest) in `frontend/`. Tests mock
`reliabilityApi` (module mock) and do not need a backend. One test file per
page (`ReliabilityOverviewPage.test.tsx` … `RecoveryEvidencePage.test.tsx`),
one API-client test, one shared-component test.

Required cases per page:

- Loading state, empty state (no data → guidance, no crash), error state
  (API rejects → error message + retry, no blank page), permission-denied
  state (403 → explanation, action buttons hidden or disabled with the
  permission named).
- Score display: grade letter plus text label, confidence `low` shown as a
  labelled warning (not colour alone), `estimate` and `simulated` shown as text
  badges with accessible names.
- Forms: required-field validation messages; server 422 mapped to field
  errors; 409 state conflict shows an inline message and refreshes data.
- Approval and destructive actions (retire, abort, override) go through a
  confirm dialog that states the consequence; cancel sends no request.
- Pagination and filters update the query and reset on page change.
- Findings: status transition buttons shown only for allowed transitions and
  only with `reliability:manage` (link-incident needs `operate`).
- Experiments: create form offers only allowlisted fault kinds; a simulated
  notice is always visible; blast-limit error displays the server code.
- Recovery execution: step start/complete/pause/resume/abort buttons follow
  step state; concurrent 409 shows refresh guidance.
- Insights: advisory label and `ai_generated: false` fallback label; no button
  claims an action was applied.
- Evidence: list of nine source types renders type, source, timestamp and
  locator safely (plain text, no raw HTML injection).

API-client test (`frontend/src/api/reliabilityApi.test.ts`): assert every one
of the 93 `reliabilityApi` methods issues the method and path from the API spec
(explicit table of 93 method/path pairs, cross-checked against the backend
route list in §6). This catches path typos of the kind found in earlier
milestones. Also assert mutating calls include the `Idempotency-Key` header.

Existing frontend suite: 50 tests in 7 files (baseline). New tests are added
in new files; the existing suite must stay green.

## 14. Browser checks

Run against the running app: preview on `http://127.0.0.1:3000` (the Vite app
inside this computer) with the backend on `127.0.0.1:8000` connected to the
development database `sentinel`. Use the browser tool (`mcp__mlai__browser`),
not a locally installed Playwright.

Account and data handling:

- Create dedicated QA users with the naming convention
  `qa-m16-<role>@sentinel.local` (e.g. `qa-m16-viewer`, `qa-m16-responder`,
  `qa-m16-lead`) for the check; sign in with them; delete them at the end and
  report the deletion.
- QA records created in the dev database during checks (profiles, policies,
  plans, drills, experiments) are test data; name them `QA M16 …` so they are
  identifiable, and list what was created in the final report. Remove the QA
  users; state what remains.
- Do not sign in to existing user accounts.

Routes and assertions (390, 768 and 1440 px viewports):

| Route | Assertions |
|---|---|
| `/reliability` | Overview loads with KPIs and grade; run-analysis action visible for `operations_engineer`/`sre_lead`, hidden for viewer |
| `/reliability/services/:serviceId` | Detail tabs render; score history chart has a table alternative; control upsert dialog validates |
| `/reliability/dependencies` | Graph renders (or empty state when no twin graph); cascade/blast-radius controls work; no overflow from wide tables |
| `/reliability/backups` | Policies and runs tables; create-policy dialog; sim/evidence badges |
| `/reliability/backups/verification` | Verification form; restore validation list; override only for `sre_lead` |
| `/reliability/recovery` | Plans and executions; step controls follow state; approval disabled for creator |
| `/reliability/dr-plans` | Plan list, version history, readiness; submit/approve/retire actions gated |
| `/reliability/objectives` | RTO/RPO rows show met/missed/unknown as text; trend chart with table |
| `/reliability/testing` | Experiment create/start/abort/complete; simulated notice; events list |
| `/reliability/evidence` | Evidence list from multiple sources; posture report; insight generate with `analyze` permission |

Every page: no page errors, no console errors, no failed requests, no
horizontal page overflow, no clipped or overlapping text, text contrast meets
the existing app's standard, interactive controls have accessible names. Check
at least one signed-in mutate-and-reload flow (e.g. create a backup policy,
reload the page, see it persisted) inside one browser call.

## 15. Performance and scale checks

The repository has no metrics stack and no benchmark baseline; numbers below
are proposed thresholds for Phase 3 to measure and record, not measured
results. This phase adds no performance claim.

- **Query shape**: with a SQLAlchemy `before_cursor_execute` counter in tests,
  list/overview/report endpoints run a bounded number of queries (no per-row
  query): e.g. `GET /reliability/overview` and `GET /reliability/reports/posture`
  query count independent of the number of services (measure with 3 vs 25
  services, counts equal).
- **Pagination**: every list endpoint caps `limit` at 200; evidence projection
  queries each of the nine sources with a bounded limit and merges to at most
  200, never loading a whole table.
- **Graph guard**: analysis with 2,000 nodes / 10,000 edges completes within a
  proposed 2 s on the test host; 2,001 / 10,001 returns `graph_too_large`
  quickly (no partial work).
- **Indexes**: `EXPLAIN` on the hot queries uses the planned indexes —
  findings by `(organization_id, status, resolved_at)` (PC-02), snapshots by
  service + time, backup runs by policy + scheduled slot, analyses by
  organization + created time, insights by organization + type/time. Tests do
  not assert exact plans (host-dependent), but a checklist item in P8 records
  which index served each query.
- **Scheduler scale**: one tick with 100 policies and 1,000 due runs completes
  without N+1 per-row commits (bulk statements or batched commits); tick time
  recorded.
- **Frontend**: bundle builds with the existing Vite warning threshold; new
  chart dependency (if already present in `package.json`) does not add a new
  vendor chunk over the warning limit; page first render after mocked API data
  resolves does not block on sequential requests (pages fetch in parallel).

## 16. CI sequence, gates and definition of done

Commands (from repository root; run in this order, stop on first failure):

```bash
cd backend && .venv/bin/python -m compileall -q app && .venv/bin/python -c "import app.main"
cd backend && TEST_DATABASE_URL='postgresql+psycopg://postgres@127.0.0.1:5432/sentinel_test' .venv/bin/python -m pytest -q tests/test_reliability_migration.py
cd backend && TEST_DATABASE_URL='postgresql+psycopg://postgres@127.0.0.1:5432/sentinel_test' .venv/bin/python -m pytest -q -ra
cd frontend && npm run typecheck
cd frontend && npm run test -- --run
cd frontend && npm run build
```

Then browser checks on the ten routes at 390/768/1440 and the live API
workflow script against the dev backend. The database credential in the
command is an environment-local example; use the actual local test URL.

Coverage: neither the backend manifest (`backend/pyproject.toml`) nor the
frontend manifest (`frontend/package.json`) currently includes a coverage tool
(`pytest-cov`, `@vitest/coverage-v8`). Adding one would be a new dependency and
is out of scope for M16 Phase 2; Phase 3 should not add it without owner
approval. The gate is instead a per-test mapping: every requirement listed in
§4–§12 has at least one named test, and the review checks the mapping table in
this document against the test files.

Flaky-test rules: no `sleep`-based tests; time is injected; a test that fails
once is rerun once; if it passes on rerun it is still a defect to fix (not
skipped) and is named in the report; a test that fails deterministically is
fixed or reported as pre-existing.

Ownership of test work by phase:

| Phase | Test deliverables |
|---|---|
| P0 | compile/import check; existing suite green; route-policy convention test skeleton |
| P1 | `test_reliability_migration.py`, `test_reliability_constraints.py` |
| P2 | `test_reliability_engine_*.py` (no DB) |
| P3 | API tests for groups 5.1–5.3, permission matrix start, static import test |
| P4 | DR/drill/experiment/recovery API tests, SoD tests, state-machine 409 tests |
| P5 | backup/restore API tests, scheduler tests with injected clock, retention tests |
| P6 | 10 page test files, `reliabilityApi` path test, browser checks |
| P7 | insight tests: validation, fallback, prompt guard |
| P8 | security, tenant isolation, concurrency, failure propagation, 93-endpoint route-policy test, 12 workflow E2E, live API script |
| P9 | rerun every check on final code; report real results; no open failing check |

Definition of done for M16 implementation (Phase 3), checked by the runner:

1. All 21 tables created by one migration from `fa34b07874e6`; migration test
   passes and downgrade is clean.
2. All 93 endpoints implemented, route-policy registered 93/93, API spec
   fields and status codes match tests.
3. 12 workflows pass end to end; state machines reject illegal transitions.
4. Permission matrix, SoD, tenant isolation, security boundary and audit
   tests pass.
5. Concurrency, failure propagation and scheduler tests pass with injected
   clock; retention matches every row of the data-model retention table.
6. Frontend typecheck, Vitest and production build pass; 10 pages verified in
   the browser at three widths with loading/empty/error/permission states.
7. Existing backend suite (252 baseline test functions) and frontend suite
   (50 baseline tests) still pass.
8. Docs updated to describe built behaviour
   (`docs/milestone-16-*`, `docs/ENGINEERING_STATUS.md`; no `CHANGELOG.md`
   exists in this repository); link check passes.
9. QA users removed; background servers stopped except the preview; final
   report names what was verified and what was not.

Planning phase statement: no M16 test was written or executed for this Phase 2
document, and no runtime behaviour is claimed.
