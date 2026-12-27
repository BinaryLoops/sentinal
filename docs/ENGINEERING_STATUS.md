# SENTINEL — Engineering status

Last updated: 2026-12-25 (Milestone 13 complete)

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
| M6 | Secure execution and recovery verification | VERIFIED | adapters, state machine, rollback, verification; `docs/milestone-6-design.md` |
| M7 | Autonomous operations orchestrator | VERIFIED | orchestration engine, worker, Operations Center; `docs/milestone-7-design.md` |
| M8 | Enterprise security and governance | IMPLEMENTED | migration `f80ee1093ef7` applied to `sentinel` and `sentinel_test`; RBAC, sessions, MFA, audit chain, security API; no `docs/milestone-8-security.md` |
| M9 | Reliability, scalability and performance | NOT IMPLEMENTED | — |
| M10 | Production deployment and release readiness | PARTIAL | Compose and Dockerfiles exist; Docker runtime not installed on this host |
| M11 | Predictive intelligence and continuous learning | VERIFIED | `docs/milestone-11-design.md`; predictive tests and Predictive page |
| M12 | Integrations platform | VERIFIED | `tests/test_integrations_platform.py`; connectors, webhooks, secrets boundary, notifications, MCP permissions |
| M13 | Digital operations twin and simulation lab | VERIFIED | `docs/milestone-13-design.md`; `tests/test_twin_simulation.py`; Simulation Lab page at `/simulation` |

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

## Last check results (2026-12-25, current code)

- Backend: `pytest -q` — 226 passed, 0 failed.
- Frontend: `npm run typecheck` clean; `npm run test -- --run` — 35 passed in 5 files;
  `npm run build` succeeded.
- Browser at 1280×900 and 390×844: sign-in → Simulation Lab loads with the topology map and
  tabs; Simulate tab opens; no console errors, no horizontal overflow, no low-contrast text.
- `sentinel-backend` job restarted on the current code and serving `/api/v1/*`.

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
