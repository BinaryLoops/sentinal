# SENTINEL — Engineering status

Last updated: 2027-01-01 (Milestone 15 complete; Milestone 16 Phase 1 design, Phase 2 planning, P0 contract freeze, P1 data layer, P2 deterministic engine and P3 reliability core services/API complete; P4–P9 not started)

This file reflects the repository state at the timestamp above. Evidence means a command run
on the current code; anything else is marked as not verified.

## Milestone status

| # | Milestone | Status | Evidence / gaps |
|---|-----------|--------|-----------------|
| M1 | Core platform foundation | VERIFIED | backend + frontend suites green; auth, services, alerts, incidents, dashboard |
| M2 | Real infrastructure observability | VERIFIED | Prometheus/Alertmanager/node_exporter e2e run; `promtool check config` passes; Docker runtime not installed on this host |
| M3 | Intelligent detection and root cause | VERIFIED | detection, correlation, RCA, investigations, dependency graph; tests green |
| M4 | Knowledge intelligence and RAG | VERIFIED | ingestion, retrieval, citations, gaps, audit; evaluation report in `docs/milestone-4-evaluation.md` |
| M5 | Intelligent remediation and policy engine | VERIFIED | policies, plans, approvals, audit; tests green (`docs/milestone-5-design.md` not written) |
| M6 | Secure execution and recovery verification | VERIFIED | adapters, state machine, rollback, verification; `docs/milestone-6-design.md`; lease-generation fencing, concurrent-rollback guard and cancellation/adapter-error precedence (`tests/test_execution_cancellation.py`, 10 tests); migration `9d1e4c7a2b10` (upgrade/downgrade validated) |
| M7 | Autonomous operations orchestrator | VERIFIED | orchestration engine, worker, Operations Center; `docs/milestone-7-design.md` |
| M8 | Enterprise security and governance | IMPLEMENTED | migration `f80ee1093ef7` applied to `sentinel` and `sentinel_test`; RBAC, sessions, MFA, audit chain, security API; no `docs/milestone-8-security.md` |
| M9 | Reliability, scalability and performance | NOT IMPLEMENTED | — |
| M10 | Production deployment and release readiness | PARTIAL | Compose and Dockerfiles exist; Docker runtime not installed on this host |
| M11 | Predictive intelligence and continuous learning | VERIFIED | `docs/milestone-11-design.md`; predictive tests and Predictive page |
| M12 | Integrations platform | VERIFIED | `tests/test_integrations_platform.py`; connectors, webhooks, secrets boundary, notifications, MCP permissions |
| M13 | Digital operations twin and simulation lab | VERIFIED | `docs/milestone-13-design.md`; `tests/test_twin_simulation.py`; Simulation Lab page at `/simulation` |
| M14 | SRE intelligence (SLOs, error budgets, burn-rate alerts) | VERIFIED | `docs/milestone-14-design.md`; `tests/test_sre.py` (15 tests); SRE pages at `/sre`, `/sre/reports`; migration `b8c4d2e6f901` |
| M15 | Incident Command Center | VERIFIED | `docs/milestone-15-design.md`; `tests/test_command.py` (14 tests, including 2 concurrency regression tests); pages at `/command`, `/command/settings`, `/incidents/:incidentId/command`; migration `fa34b07874e6` |
| M16 | Reliability engineering, resilience and disaster recovery | P1 DATA LAYER + P2 ENGINE + P3 SERVICES/API COMPLETE / P4–P9 NOT STARTED | Phase 1: `docs/milestone-16-design.md`, `docs/milestone-16-data-model.md`, `docs/milestone-16-api-spec.md`, `docs/milestone-16-implementation-roadmap.md`. Phase 2: `docs/milestone-16-phase2-architecture-review.md`, `docs/milestone-16-phase2-technical-specification.md`, `docs/milestone-16-phase2-dependency-matrix.md`, `docs/milestone-16-phase2-testing-strategy.md`, `docs/milestone-16-phase2-risk-register.md`. P0: `docs/milestone-16-p0-contract-freeze.md` (AD-01–AD-10 confirmed, PC-01–PC-11 accepted, 17 conflicts resolved as CR-01–CR-17, 21 tables / 93 endpoints / 12 workflows / 10 pages / 5 permissions frozen). P1: `backend/app/models/reliability.py` (21 tables), migration `a7d3e91c5b42` (down_revision `9d1e4c7a2b10`), `backend/app/reliability/constants.py`, 5 `reliability:*` permissions and role matrix, `backend/tests/test_reliability_foundation.py` (23 tests). P2: `backend/app/reliability/` pure engine modules (`dependency_analysis.py`, `rto_rpo.py`, `backup_checks.py`, `scoring.py`, `recovery_steps.py`, `controls.py`, `experiments.py`, `insights.py`) and `backend/tests/test_reliability_engine.py` (93 tests); engine + foundation 116 passed. P3: `backend/app/services/reliability_service.py`, `backend/app/services/reliability_serializers.py`, `backend/app/schemas/reliability.py`, `backend/app/api/v1/reliability.py` (33 routes across 27 paths), 33 `route_policy.py` entries, migration `b8e4f2a6c1d3` (down_revision `a7d3e91c5b42`, P3 idempotency columns/indexes), `backend/tests/test_reliability_api.py` (17 tests); reliability suites 133 passed; no M16 UI page exists yet |

## Milestone 16 — Phase 1 design, Phase 2 planning, P0 contract freeze and P1 data layer complete

- Phase 1 and Phase 2 delivered documents only; no application, migration, route, schema,
  test or frontend source file was changed and no dependency was added.
- Documents:
  - `docs/milestone-16-design.md` — scope, repository reuse map, module design A–I
    (reliability posture, dependency and failure analysis, runtime resilience controls,
    DR readiness and disaster recovery planning, backup management and verification,
    recovery orchestration, RTO/RPO management, resilience testing and chaos engineering
    in simulation only, AI advisory resilience insights), resilience scoring,
    notifications, scheduler, 12 end-to-end workflows, RTO/RPO and propagation formulas,
    10-page frontend design, security and safety model, trade-offs and critical review.
  - `docs/milestone-16-data-model.md` — 21 proposed tables (including
    `service_resilience_controls`, `resilience_experiments`,
    `resilience_experiment_events`, `reliability_insights`), enums, indexes, constraints,
    state machines, retention, migration plan chained from `fa34b07874e6`.
  - `docs/milestone-16-api-spec.md` — 93 proposed REST endpoints under
    `/api/v1/reliability`, request/response contracts, error catalogue, idempotency,
    separation-of-duties rules, proposed permissions `reliability:read`, `reliability:manage`,
    `reliability:analyze`, `reliability:operate`, `reliability:approve` and role mapping.
  - `docs/milestone-16-implementation-roadmap.md` — phases P0–P9 with tasks, test strategy
    matrix, boundary cases, risks, rollout, rollback and definition of done.
- Phase 2 planning documents (planning only; no code, migration, route, schema, test or UI):
  - `docs/milestone-16-phase2-architecture-review.md` — code-reuse inventory, architecture
    findings, readiness verdict and 11 bounded refinements (PC-01–PC-11).
  - `docs/milestone-16-phase2-technical-specification.md` — backend file layout, engine
    interfaces and invariants, transactions/idempotency, permissions, 12 workflows,
    10 frontend pages, retention and test hooks.
  - `docs/milestone-16-phase2-dependency-matrix.md` — dependency edges, module owners and
    implementation order.
  - `docs/milestone-16-phase2-testing-strategy.md` — test levels, engine, API, permission,
    frontend, safety and E2E tests, CI gates and definition of done.
  - `docs/milestone-16-phase2-risk-register.md` — 30 risks, decisions (AD-01–AD-10) and
    proposed-change traceability (PC-01–PC-11).
- P0 contract confirmation document (documents only; no code, migration, route, schema, test
  or UI):
  - `docs/milestone-16-p0-contract-freeze.md` — AD-01–AD-10 confirmed, PC-01–PC-11 accepted
    (PC-04/PC-07 clarified, PC-08 amended), CR-01–CR-17 conflict resolutions, P0 idempotency
    column amendment (columns only; still 21 tables), authoritative state transitions,
    API contract (93 endpoints, 44 POST idempotent, 5 permissions), workflow/security
    freeze, 12 workflows and 10 pages verified.
- Design boundary: M16 records, verifies and simulates; it does not execute infrastructure
  changes, fail over production services, inject real faults or store backup payloads or
  credentials.
- P1 data layer (implemented; no route, service, engine module or UI yet):
  - `backend/app/models/reliability.py` — 21 tenant-scoped M16 tables with indexes, check
    constraints, partial unique indexes, FKs and relationships, registered in
    `backend/app/models/__init__.py`; enums in `backend/app/models/enums.py`.
  - `backend/alembic/versions/a7d3e91c5b42_milestone_16_reliability_foundation.py` —
    single head; `down_revision = "9d1e4c7a2b10"` (the head after `fa34b07874e6`), because
    the M6 execution lease-fencing migration `9d1e4c7a2b10` landed between
    `fa34b07874e6` and P1. The `dr_plans` → `dr_plan_versions` FK is applied after table
    creation.
  - `backend/app/reliability/__init__.py`, `backend/app/reliability/constants.py` —
    frozen weights, thresholds, limits, engine versions and retention constants.
  - `backend/app/security/permissions.py` — `reliability:read`, `reliability:operate`,
    `reliability:manage`, `reliability:analyze`, `reliability:approve` and role matrix
    entries (no route uses them yet).
  - `backend/tests/test_reliability_foundation.py` — 23 tests: constants, permissions and
    role matrix, model registration, constraints, cascades, named indexes/constraints on
    the migrated schema, single-head check and upgrade → downgrade → upgrade round-trip on
    a freshly created scratch database.
- P2 deterministic engine (implemented; pure functions, no DB session, no API route yet):
  - `backend/app/reliability/dependency_analysis.py` — SPOF, alternate paths, shared
    dependencies, failure-domain concentration, cycles, bounded propagation/cascade
    probability, graph size guard, evidence-gap dedup; `rto_rpo.py` — achieved RTO/RPO,
    objective evaluation, recovery extraction; `backup_checks.py` — five-field cron parser,
    timezone validation, next/missed slot arithmetic, RPO gap, retention expiry, coverage,
    policy compliance; `scoring.py` — `resilience-v1` weighted score, grades (display
    bands `A–F`; `grade_for_score` returns the lowercase `ResilienceGrade` enum value),
    confidence, data gaps; `recovery_steps.py` — recovery DAG validation, planned RTO and
    critical path, step readiness; `controls.py` — control assessment, nine templates,
    recommendations, no external change; `experiments.py` — experiment validation, scope,
    preconditions, blast-radius limit, abort conditions, recovery verification;
    `insights.py` — deterministic facts, evidence allowlist, prompt, fallback narrative,
    response validation.
  - `backend/tests/test_reliability_engine.py` — 93 tests covering the P2 engine areas
    listed in the roadmap; the module uses no database fixture (the ~64 s runtime comes
    from the shared `tests/conftest.py` autouse schema/reset fixtures that run for every
    test).
- P2 verification (2026-12-30): the previously reported "independent acceptance check"
  failure was an environment mismatch, not a code defect — the command
  `python -m unittest -v tests.test_reliability_foundation tests.test_reliability_engine`
  was run with `/vercel/sandbox/.venv/bin/python` (a non-project environment without
  pytest/sqlalchemy), reproducing `ModuleNotFoundError: No module named 'pytest'`
  (`tests/test_reliability_foundation.py:10`); under the project `backend/.venv` the same
  command collects 0 tests (both files are pytest functions, no `unittest.TestCase`), so
  the genuine equivalent is pytest: `tests/test_reliability_foundation.py` +
  `tests/test_reliability_engine.py` = 116 passed in 84.49s. Full backend suite with
  `TEST_DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1:5432/sentinel_test`:
  383 passed in 450.21s (0:07:30), exit 0 (background run with persistent output;
  `PYTEST_EXIT=0`). `compileall -q app`, `import app.main`, `alembic heads`
  (`a7d3e91c5b42` single head) and `git diff --check` all clean on the final tree.
- P3 reliability core services and API (implemented, frozen-contract remediation applied):
  - `backend/app/services/reliability_service.py` — profile CRUD with optimistic locking
    and version snapshots, analysis runner with idempotency and finding upsert, dependency
    read endpoints, finding list/detail/transitions/link-incident, runtime control
    register (upsert by control type and target ref, applied attestation evidence), score
    compute/list/latest/history with one-hour throttle, RTO/RPO objectives and trend,
    recovery evidence aggregation, overview, service reliability detail and posture
    report. Reuses the P2 engines and `backend/app/services/reliability_serializers.py`.
    Contract remediation (P0 CR-03/CR-14): idempotency key validation and request
    fingerprinting on all `Idem yes` mutations (header or body key, normalized), replay
    returns `Idempotent-Replayed: true`, reused key with different body returns 409
    `details.code = "idempotency_conflict"`, same-state transition with a fresh key
    returns 409 (CR-14), natural-key finding duplicate returns the existing finding with
    200 and does not overwrite its last transition key, list endpoints return
    `{"items", "total", "limit", "offset"}` page envelopes, and every mutation writes a
    `reliability.*` security audit event (profile create/update/delete included, CR-01).
  - `backend/app/api/v1/reliability.py` — 33 operations across 27 paths under
    `/api/v1/reliability` (overview 2, profiles 7, analyses/dependencies 7, findings 8,
    scores 4, controls 2, objectives 2, evidence 1), registered in
    `backend/app/api/v1/__init__.py`; 33 matching `reliability.*` entries in
    `backend/app/security/route_policy.py` (read / manage / analyze permissions).
    Controls live at `GET/POST /services/{service_id}/controls`; objective trend at
    `GET /objectives/services/{service_id}/trend`; cascade uses `start_instance`.
  - `backend/app/models/reliability.py` + `backend/alembic/versions/b8e4f2a6c1d3_milestone_16_p3_idempotency_columns.py`
    (down_revision `a7d3e91c5b42`) — P3 idempotency key/fingerprint columns and partial
    unique indexes on profiles, findings, score snapshots and controls.
  - `backend/app/schemas/reliability.py` — P3 request/response schemas (optional
    `idempotency_key` body fallback on mutations; `already_in_state` retained on
    `FindingRead` as an always-null compatibility field now that same-state is 409;
    control `recommendation` is text as stored in the P1 model).
  - `backend/tests/test_reliability_api.py` — 17 tests covering all 33 endpoints,
    unauthenticated access, validation errors, missing resources, transitions, page
    envelopes, idempotency key validation/replay/conflict, same-state 409, security-audit
    rows and route-policy completeness.
- P3 verification (2027-01-01): `tests/test_reliability_api.py` 17 passed in 26.35s,
  exit 0; `tests/test_reliability_foundation.py` (23) + `tests/test_reliability_engine.py`
  (93) = 116 passed in 99.12s after the foundation migration tests were updated for the
  two-revision chain (`a7d3e91c5b42` -> `b8e4f2a6c1d3`), with the P3 downgrade/re-upgrade
  check passing separately (2 passed in 6.23s); full backend suite `tests/` 400 passed
  in 541.73s (0:09:01), exit 0; `py_compile` on the changed modules, `app.main` import
  (33 reliability operations across 27 paths), `alembic heads` single head
  `b8e4f2a6c1d3` and `git diff --check` clean.
- Implementation status: P0, P1, P2 and P3 are complete; P4 is partial and P5–P9 remain open.
  P4 delivered so far: `backend/app/services/dr_service.py` (DR plans, versions, readiness,
  drills), `backend/app/services/recovery_service.py` (recovery plans, DAG validation,
  executions, step transitions), P4 schemas in `backend/app/schemas/reliability.py`,
  32 P4 routes and route-policy entries in `backend/app/api/v1/reliability.py`
  (`reliability.py` now exposes 65 operations across 54 paths),
  `backend/tests/test_reliability_p4_api.py` (6 tests passed in 13.22s). P4 experiments
  are not implemented; per-idempotency replay storage for several P4 mutations is not
  implemented. The P3 route-coverage test in `tests/test_reliability_api.py` still pins
  the route set at 33 and therefore fails against the 65 registered reliability routes.
  The M16 tables
  exist in the database after migration, the P3 reliability API routes are registered,
  and no M16 frontend page is available yet.

## Milestone 15 — what exists

- Backend: `backend/app/models/command.py` (13 tables), enums in `models/enums.py`,
  migration `fa34b07874e6`; deterministic helpers `app/command/escalation.py` and
  `app/command/content.py`; services `command_service.py`, `command_escalation_service.py`,
  `command_comms_service.py`, `command_postmortem_service.py`, `command_common.py`,
  `command_serializers.py`, `command_scheduler.py`; `api/v1/command.py` (64 routes under
  `/api/v1/command`); permissions `command:read`, `command:operate`,
  `command:escalation_manage`, `command:comms_approve`, `command:comms_send`,
  `command:postmortem_manage` mapped in `app/security/route_policy.py`.
- Idempotent seeding under concurrent first requests: default communication templates
  use `ON CONFLICT DO NOTHING` on `uq_communication_templates_org_code`; timeline
  appends recover from duplicate-key races inside a savepoint and report whether a row
  was inserted.
- Frontend: `pages/CommandCenterPage.tsx`, `pages/IncidentCommandPage.tsx`,
  `pages/CommandSettingsPage.tsx`, `components/command/` panels, `lib/command.ts`,
  `commandApi` in `api/endpoints.ts`, M15 types in `api/types.ts`, routes in `App.tsx`,
  "Command Center" nav entry in `components/AppShell.tsx`.
- Design report: `docs/milestone-15-design.md`.

## Milestone 14 — what exists

- Backend: `backend/app/sre/engine.py` (deterministic budget/burn arithmetic),
  `services/sre_service.py`, `services/sre_scheduler.py`, `api/v1/sre.py` (23 routes),
  `schemas/sre.py`, models in `models/slo.py`, migration `b8c4d2e6f901`.
- Incident and RCA integrations: `services/incident_service.py`, `services/rca.py`.
- Frontend: `pages/SREPage.tsx`, `pages/SLODetailPage.tsx`, `pages/SREReportsPage.tsx`
  with `sreApi` in `api/endpoints.ts` and M14 types in `api/types.ts`.
- Design report: `docs/milestone-14-design.md`.

## Milestone 13 — what exists

- Backend `backend/app/twin/`: topology graph and analysis (`topology.py`), sandbox fault
  simulation and what-if (`simulation.py`), remediation comparison (`remediation_sim.py`),
  capacity planning (`capacity.py`), repeatable evaluation (`evaluation.py`), fixtures and
  service layer.
- Models and migration: `backend/app/models/twin.py`, revision `7c3b27a37a89` (applied to
  `sentinel` and `sentinel_test`).
- API `/api/v1/twin` mapped in `app/security/route_policy.py` to `twin:read`, `twin:write`,
  `simulation:read`, `simulation:run`, `simulation:evaluate`.
- Frontend `frontend/src/pages/SimulationLabPage.tsx` at `/simulation` with Topology,
  Simulate, What-if, Remediation, Capacity and Evaluation tabs; sandbox badges and notice.
- Design report: `docs/milestone-13-design.md`.

## Commands that are known to work

```bash
# Backend tests (PostgreSQL test DB; set TEST_DATABASE_URL)
cd backend && TEST_DATABASE_URL='postgresql+psycopg://postgres@127.0.0.1:5432/sentinel_test' \
  .venv/bin/python -m pytest -q

# Frontend
cd frontend && npm run typecheck && npm run test -- --run && npm run build

# Migrations
cd backend && DATABASE_URL='postgresql+psycopg://postgres@127.0.0.1:5432/sentinel' .venv/bin/alembic upgrade head
cd backend && DATABASE_URL='postgresql+psycopg://postgres@127.0.0.1:5432/sentinel_test' .venv/bin/alembic upgrade head
```

## Last check results (2026-12-30, current code)

- M16 P2 deterministic engine (final code): `tests/test_reliability_engine.py` — 93
  passed; with `tests/test_reliability_foundation.py` — 116 passed in 88.01s.
- Full backend suite (final code, all 19 test files run sequentially in batches so no run
  was cut off by a session exit): 383 passed, 0 failed — engine + foundation 116, small
  API files 50, command + sre 30, remediation + twin_simulation 42, execution +
  cancellation 38, integrations/intelligence/telemetry 61, knowledge/orchestration 46.
  A single combined invocation was attempted repeatedly in the background and was
  interrupted by session exits before completing; the sequential batches cover all 19
  test files once each.
- M16 P1 foundation tests: `tests/test_reliability_foundation.py` — 23 passed in 25.80s;
  rerun after the final documentation update — 23 passed in 25.44s.
  The migration round-trip test creates its own scratch database from `sentinel_test`,
  upgrades to `9d1e4c7a2b10`, upgrades to `a7d3e91c5b42` and checks every M16 table,
  column, check constraint, unique constraint, FK and named index against the models,
  downgrades to `9d1e4c7a2b10` (M16 tables gone, non-M16 tables unchanged), then
  re-upgrades to `a7d3e91c5b42`; the database is dropped in teardown.
- Full backend suite (before P2): `pytest -q -ra -p no:cacheprovider` — 290 passed,
  0 failed in 407.49s (exit 0) against `sentinel_test`; no skips.
- Focused migration re-check on final code (2026-12-30):
  `pytest -q -ra -p no:cacheprovider tests/test_reliability_foundation.py -k "single_head or round_trip"`
  — 2 passed, 21 deselected in 7.39s.
- `alembic heads` → `a7d3e91c5b42 (head)`; `compileall -q app` and `import app.main`
  clean; `git diff --check` clean.
- Earlier (2026-12-28, superseded by the run above): Backend: `pytest -q -ra` — 267 passed, 0 failed in 312.33s against `sentinel_test`
  (includes 10 execution concurrency hardening tests in
  `tests/test_execution_cancellation.py`); `compileall` and `import app.main` clean.
- Migration `9d1e4c7a2b10`: upgraded, downgraded to `fa34b07874e6`, re-upgraded and
  offline SQL generated on a fresh PostgreSQL database.
- Execution concurrency hardening (2026-12-28): execution and rollback writes are fenced
  by `lease_owner`/`lease_generation`; concurrent rollback requests are rejected with 409
  while a rollback lease is live and an expired rollback lease resumes; an adapter
  error while cancellation is pending ends `failed`/`timed_out` with the error and the
  original cancel reason preserved; a rollback binding/allowlist error is recorded as a
  failed rollback step (HTTP 200, `rollback_status=failed`) instead of an unhandled
  error. Lease fencing stops stale commits, not duplicate
  external side effects: `http_service` sends `Idempotency-Key` (the target must honor
  it), Docker Engine restart has no dedupe, so exactly-once is not guaranteed.
- Frontend: `npm run typecheck` clean; `npm run test -- --run` — 50 passed in 7 files
  (including 11 command center page tests and 4 SRE page tests); `npm run build`
  succeeded.
- Browser checks on 2026-12-28 at 390/768/1440 widths: sign-in, `/command`,
  `/command/settings` and `/incidents/:incidentId/command` load with no console errors,
  no horizontal overflow and no layout findings. The only reported finding is the
  `{{...}}` placeholder text inside the seeded communication templates on
  `/command/settings`, which is the template content by design.
- Earlier on 2026-12-27: SRE pages and Simulation Lab checked in the browser; results
  unchanged.
- Backend API restarted on the current code and serving `/api/v1/*`.

## Known limitations

- Docker / docker compose runtime is not installed on this host; Compose files are validated
  by inspection and config checks only.
- Rate limiting is in-process (single worker); not shared across processes.
- There is no independent security assessment; nothing in this repo constitutes a
  certification.
- Milestone 13 simulation is a deterministic sandbox estimate, not a calibrated physical
  model; see `docs/milestone-13-design.md`.
- No `CHANGELOG.md` exists in the repository; milestone changes are recorded in the README
  and `docs/OVERNIGHT_ENGINEERING_LOG.md`.
- Execution lease fencing prevents stale workers or rollback attempts from committing
  state, but external actions can still be duplicated when a lease expires mid-call;
  exactly-once depends on target-side idempotency (`docs/milestone-6-design.md` §4).
  Docker Engine container restart has no idempotency-key dedupe; `http_service` sends
  `Idempotency-Key` and the target must honor it.
- A rollback interrupted by a crash or expired lease resumes on a later rollback
  request; the background recovery worker does not resume rollbacks.
