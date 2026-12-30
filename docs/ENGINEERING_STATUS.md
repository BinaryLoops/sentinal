# SENTINEL — Engineering status

Last updated: 2026-12-28 (Milestone 15 complete; Milestone 16 Phase 1 design, Phase 2 planning and P0 contract freeze complete, implementation not started)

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
| M16 | Reliability engineering, resilience and disaster recovery | P0 COMPLETE / CONTRACTS FROZEN / IMPLEMENTATION NOT STARTED | Phase 1: `docs/milestone-16-design.md`, `docs/milestone-16-data-model.md`, `docs/milestone-16-api-spec.md`, `docs/milestone-16-implementation-roadmap.md`. Phase 2: `docs/milestone-16-phase2-architecture-review.md`, `docs/milestone-16-phase2-technical-specification.md`, `docs/milestone-16-phase2-dependency-matrix.md`, `docs/milestone-16-phase2-testing-strategy.md`, `docs/milestone-16-phase2-risk-register.md`. P0: `docs/milestone-16-p0-contract-freeze.md` (AD-01–AD-10 confirmed, PC-01–PC-11 accepted, 17 conflicts resolved as CR-01–CR-17, 21 tables / 93 endpoints / 12 workflows / 10 pages / 5 permissions frozen); planning documents only, no code, migration, route, schema, test or UI exists yet |

## Milestone 16 — Phase 1 design, Phase 2 planning and P0 contract freeze complete, implementation not started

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
- Implementation status: P0 is complete (contracts frozen in
  `docs/milestone-16-p0-contract-freeze.md`); P1–P9 remain open. Nothing in the proposed
  data model or API is available at runtime.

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

## Last check results (2026-12-28, current code)

- Backend: `pytest -q -ra` — 267 passed, 0 failed in 312.33s against `sentinel_test`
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
