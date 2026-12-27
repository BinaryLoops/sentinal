# SENTINEL

An AIOps platform for IT operations: register services, monitor their health, raise and deduplicate alerts, correlate related alerts into incidents, run explainable detection and root cause analysis, investigate incidents, and watch it all on a dark enterprise dashboard.

> **Telemetry disclosure:** Milestone 2 collects **real infrastructure metrics from Prometheus** (node_exporter and cAdvisor exporters), probes service HTTP endpoints, and ingests Alertmanager webhooks. The **Demo Monitoring Simulator** remains available as a clearly labelled legacy source for demos. Milestone 3 adds intelligent detection (threshold, statistical anomaly, rate-of-change, forecast and missing-telemetry), alert normalization and correlation, deterministic root cause ranking, and investigations that are deterministic by default with an optional validated LLM summary when a provider is configured.

## What is included

- **Backend** — Python 3.11+, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL, Pydantic validation, JWT auth, structured error responses, Swagger docs, health checks.
- **Frontend** — React 19, TypeScript, Vite, Tailwind CSS v4, React Router. Pages: Overview, Infrastructure, Target detail, Services, Service detail (with dependencies and detection settings), Alerts, Incidents, Incident detail (with intelligence, evidence and investigation timeline), Intelligence (detection history, correlated alert groups, topology), Predictive, Remediation, Operations Center, Simulation Lab, Settings, Login. Responsive from phone to desktop.
- **Telemetry (Milestone 2)** — Prometheus client, registered host/container targets with HTTP endpoint and cAdvisor metrics, metric history charts, target health rule evaluation, HTTP service probes, Alertmanager webhook ingestion, configurable collection collector.
- **Intelligence (Milestone 3)** — multi-signal detection engine, alert normalization with fingerprints and deduplication, explainable alert correlation across time/service/topology/shared resources/history, incident linking without duplicate incidents, ranked root cause candidates, stored investigation reports (deterministic plus optional validated LLM summary), service dependencies and per-service detection configuration.
- **Knowledge (Milestone 4)** — document ingestion with validation, chunking, hybrid lexical + semantic retrieval, cited incident context, coverage gaps, feedback and an evaluation command.
- **Remediation (Milestone 5)** — strict action catalog, explained risk scoring, deny-first policy engine, mandatory approval for high/critical or destructive actions, deterministic planning with validated AI proposals and fallback, config snapshots and audit.
- **Secure execution (Milestone 6)** — admin-managed typed infrastructure bindings (`http_service`, `docker_engine`), approval-gated execution runs with a resumable state machine, allowlisted adapters with fixed timeouts, independent recovery verification against fresh telemetry and state, predefined verified rollback, cancellation, timeout handling, worker-crash recovery, concurrency control and audit. Design report: `docs/milestone-6-design.md`.
- **Autonomous operations orchestrator (Milestone 7)** — one persisted workflow per incident driven through a leased, checkpointed state machine (detect → triage → investigate → RCA → plan → approve → execute → verify → resolve/close), five autonomy levels (observe to policy-bounded), multi-incident coordination (grouping, duplicate suppression, dependency impact, conflict prevention, execution concurrency limits, priority), retries, timeouts, dead letters and resume, post-incident reports, metrics/health, and an Operations Center UI. Design report: `docs/milestone-7-design.md`.
- **Digital operations twin and simulation lab (Milestone 13)** — sandbox model of monitored infrastructure (resources, services, dependencies, failure domains, capacities), topology analysis (traversal, blast radius, critical paths, shared dependencies, cascading failure, impact scores), deterministic fault simulation with explicit assumptions, what-if analysis, remediation plan comparison, capacity planning and repeatable evaluation scenarios. Every result is marked simulated and never touches real infrastructure. Design report: `docs/milestone-13-design.md`.
- **Database** — PostgreSQL schema with users, services, service checks, alerts, incidents, incident events, monitoring settings, telemetry targets, metric samples, telemetry settings, detection events, service dependencies, service detection configs, investigations, knowledge, remediation and execution tables (Alembic migrations `38cebf4ef457`, `aa9aa62b17ad`, `3f7a35f59228`, `b8e4f1a2c9d7`, `ff7601c98a7a`, `60a68c73f29d`, `f80ee1093ef7`, `7c3b27a37a89`).
- **Working workflow** — register a service and/or infrastructure target → telemetry collector or simulator checks it → detection and normalized alert → correlated into one incident → root cause analysis and investigation → remediation plan → policy and approval → controlled execution → independent recovery verification → rollback if needed → status updates → append-only history → dashboard analytics.

### Repository layout

```
backend/
  app/
    api/            routers: auth, services, monitoring, telemetry, integrations, alerts, incidents, intelligence, knowledge, remediation, execution, dashboard, infrastructure, health
    execution/      secure execution gateway, typed adapters, verification and rollback
    knowledge/      ingestion, retrieval, evaluation
    orchestration/  workflow engine, state machine, coordinator, decisions, reports, metrics, scheduler
    remediation/    action catalog, policy engine, planner, approval lifecycle
    core/           settings, JWT/bcrypt security, error types
    db/             engine, session, declarative base
    integrations/   reserved interfaces plus Prometheus client, HTTP probes and Alertmanager ingestion
    models/         SQLAlchemy models and enums
    repositories/   data-access helpers
    schemas/        Pydantic request/response models
    services/       business logic: registry, telemetry collector, alert engine/ingest/normalize, detection, correlation, RCA, AI investigator, incident rules, dashboard, scheduler
    cli/seed.py     seed the admin user and demo services
  alembic/          migrations
  tests/            pytest API tests
frontend/
  src/api/          typed fetch client, endpoints, shared types
  src/auth/         AuthContext (bearer token in localStorage)
  src/components/   app shell, UI primitives, service/target forms, telemetry charts, incident intelligence, service intelligence and workflow panels
  src/pages/        Login, Overview, Infrastructure, TargetDetail, Services, ServiceDetail, Alerts, Incidents, IncidentDetail, Intelligence, OperationsCenter, Settings
  src/hooks/        useResource (load / poll / refresh)
  src/lib/          formatting and telemetry helpers
  src/test/         Vitest setup
infra/
  prometheus/       scrape config (node_exporter, cAdvisor) and SENTINEL alert rules
  alertmanager/     webhook route to the SENTINEL backend
```

## Quick start (local development)

Prerequisites: Python 3.11+, Node.js 20+, PostgreSQL 14+.

### 1. Database

Create a role and two databases (one for the app, one for tests):

```bash
psql -U postgres -c "CREATE USER sentinel WITH PASSWORD 'sentinel';"
psql -U postgres -c "CREATE DATABASE sentinel OWNER sentinel;"
psql -U postgres -c "CREATE DATABASE sentinel_test OWNER sentinel;"
```

If you already run PostgreSQL with different credentials, skip this and set `DATABASE_URL` accordingly in step 2.

### 2. Backend

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
cp .env.example .env          # adjust DATABASE_URL / JWT_SECRET if needed
alembic upgrade head
python -m app.cli.seed
uvicorn app.main:app --reload --port 8000
```

- API base: `http://127.0.0.1:8000/api/v1`
- Swagger UI: `http://127.0.0.1:8000/api/docs`
- Health: `GET /api/health` (liveness) and `GET /api/health/ready` (database check)

The seed command creates the admin user `admin@sentinel.local` / `sentinel-demo` and four demo services. Override with `--email`, `--password`, `--name` or the `SEED_ADMIN_*` env vars; pass `--no-demo-services` to create only the admin user and settings. When `APP_ENV=production` the seed refuses to use the demo password.

### 3. Frontend

```bash
cd frontend
npm install
npm run dev
```

Open `http://127.0.0.1:3000` and sign in. The Vite dev server proxies `/api` to `http://127.0.0.1:8000` (override with `VITE_API_PROXY_TARGET`). The login page shows a local demo-account hint that is hidden when `VITE_SHOW_DEMO_HINT=false`.

## How the core workflow works

1. **Register a service** (`Services` → Register service), or use the seeded demo services. Each service has an environment, tier, owner, endpoint URL, a monitoring source (`prometheus`, `http_probe`, `simulated`, `none`), an optional linked infrastructure target and (for the simulator) a profile (`stable`, `degraded`, `flapping`, `outage`, `random`).
2. **Monitoring** — three sources are supported and each check records its origin:
   - **Prometheus target** — a service linked to an enabled target mirrors the target's evaluated health (CPU, memory, disk, exporter `up`). See *Milestone 2 — real infrastructure observability* below.
   - **HTTP probe** — SENTINEL requests the service's endpoint URL; HTTP 2xx is healthy, errors/timeouts degrade or mark it down, slow responses degrade it.
   - **Legacy demo simulator** — off by default (`SIMULATOR_DEFAULT_ENABLED=false`). When enabled in `Settings`, it sweeps services that opt in to `simulated`; checks are stored with `source = simulated` and labelled in the UI.
3. **Alerts** — sustained degraded/down status opens alerts with a severity derived from service tier and status; recovery resolves them automatically. Telemetry alerts carry `source = telemetry`, Alertmanager alerts `source = alertmanager`. Alerts can also be created, acknowledged and resolved manually; manual resolution writes a note to a linked incident's history.
4. **Incidents** — critical outages auto-open an incident when `AUTO_CREATE_INCIDENT_FOR_CRITICAL=true`, or an alert can be promoted to an incident. Incidents can also be created manually.
5. **Investigation** — *Request investigation* on the incident page runs the deterministic investigation engine (evidence, correlated alerts, ranked root causes, service topology, timeline) with an optional LLM summary that never executes actions.
6. **Status updates and history** — transitions are rule-checked (`backend/app/services/incident_rules.py`); each transition, automatic event and note is appended to the incident history with the actor's name. Root cause, resolution summary and severity can be edited manually.
7. **Dashboard** — *Overview* shows live counts (services by status, open alerts by severity, active incidents, infrastructure targets, telemetry collector, last sweep) and 24-hour alert/incident activity; *Infrastructure* lists targets with latest readings, collection controls and per-target metric charts; *Settings* manages the collector and legacy simulator.

## Milestone 2 — real infrastructure observability

### Components

- **Infrastructure targets** (`/infrastructure`, `/infrastructure/targets/:id`) — register a `host` (node_exporter) or `container` (cAdvisor) target with its Prometheus `job`, `instance`, optional container name, environment, owner and description. Each card shows CPU, memory, disk, network and status; the detail page adds metric charts with selectable metric and time window (15 m to 24 h) and edit/delete actions.
- **Collector** — the backend polls Prometheus (`PROMETHEUS_URL`) on an interval configured in `Settings` (default 15 s, bounds 10–3600 s) or on *Collect now* (`POST /telemetry/collect`). It reads `up`, CPU, memory, disk and network metrics, stores samples (retention `TELEMETRY_RETENTION_DAYS`, default 7 days), evaluates thresholds, updates target status (`healthy`, `degraded`, `down`, `unknown`) and creates/auto-resolves telemetry alerts.
- **Service health** — `prometheus` services mirror their linked target; `http_probe` services call their endpoint URL (`SERVICE_PROBE_TIMEOUT_SECONDS`, slow threshold `SERVICE_PROBE_SLOW_MS`).
- **Prometheus rules** (`infra/prometheus/rules/sentinel.rules.yml`) — `HostDown`, `TargetDown`, `HighCpuUsage`, `HighMemoryUsage`, `HighDiskUsage`.
- **Alertmanager** — `infra/alertmanager/alertmanager.yml` sends alerts and resolutions to `POST /api/v1/integrations/alertmanager/webhook`, authenticated with `Authorization: Bearer $ALERTMANAGER_WEBHOOK_TOKEN`. Ingested alerts are linked to matching targets where possible and resolve when Alertmanager sends `resolved`.
- **Graceful failure** — Prometheus unreachable, timed out, non-2xx or malformed responses produce structured errors in the collection result; enabled targets become `unknown` while the rest of the platform keeps working. The Settings page and headers show collector/Prometheus status.

### Monitoring stack (Docker Compose)

`docker-compose.yml` runs PostgreSQL, the backend, the frontend (nginx on port 3000), Prometheus, node_exporter, cAdvisor and Alertmanager with the configs under `infra/`.

```bash
SENTINEL_DB_PASSWORD=... JWT_SECRET=... ALERTMANAGER_WEBHOOK_TOKEN=... docker compose up --build
```

- App: `http://localhost:3000`, API: `http://localhost:8000`, Prometheus: `http://localhost:9090`, Alertmanager: `http://localhost:9093`.
- Prometheus scrapes `node-exporter:9100` (job `node`) and `cadvisor:8080` (job `cadvisor`).
- Register a host target with job `node` and instance `node-exporter:9100` (or the host's exporter address as seen by Prometheus), or a container target with job `cadvisor`, the cAdvisor instance and its container name.
- For local development without Docker, point `PROMETHEUS_URL` at any Prometheus instance; exporters can run as local binaries and be scraped from its `prometheus.yml`.

### Troubleshooting

- **"Prometheus not configured"** — `PROMETHEUS_URL` is empty in the backend environment. Set it and restart the backend. Settings shows the configured URL and last collection result.
- **"Prometheus unreachable"** — check `http://$PROMETHEUS_URL/-/healthy` from the backend container/host, then confirm `infra/prometheus/prometheus.yml` matches your exporter addresses (`docker compose ps`, Prometheus *Targets* page). Collection failures are recorded in the target status message, the collection summary and the backend log; enabled targets become `unknown`.
- **Target shows "No telemetry returned"** — Prometheus is reachable but has no matching series. Check the job name (`node` or `cadvisor`) and that the instance label exactly matches the target's `instance` (for example `node-exporter:9100` inside Compose).
- **Container target shows "Container not found"** — the `container_name` must match the cAdvisor `name` label (or the `name` portion of the container's cgroup mount path for cAdvisor metric sets without `name` labels).
- **Alertmanager alerts do not arrive** — confirm the webhook URL and that `ALERTMANAGER_WEBHOOK_TOKEN` is set on the backend and in `infra/alertmanager/alertmanager.yml`; empty token yields HTTP 503, wrong token HTTP 401. Alertmanager logs show delivery failures.
- **HTTP probe fails behind a corporate proxy** — Prometheus and probe clients intentionally ignore `HTTP_PROXY`/`HTTPS_PROXY` environment variables so internal monitoring traffic goes direct.
- **Collection interval or enable toggle** — change it in Settings; the collector applies changes on its next loop. *Collect now* triggers an immediate collection.

### Behaviour without Prometheus

With `PROMETHEUS_URL` empty, the app still runs: the Settings and Overview pages report that Prometheus is not configured, target collection returns `prometheus_configured: false` instead of failing, HTTP probes and the optional legacy simulator work normally. Targets can be registered in advance and start collecting once `PROMETHEUS_URL` is set.

## Milestone 3 — intelligent operations engine

Design and boundaries: `docs/milestone-3-design.md`.

- **Detection** — each telemetry collection (and `POST /intelligence/detection/run`) evaluates registered targets for static thresholds, statistical anomalies, rate of change, forecasted exhaustion and missing telemetry. Findings are stored in `detection_events` with a stable fingerprint so repeated evaluations update the same finding and alert.
- **Normalization and deduplication** — alerts from the alert engine, simulator, Alertmanager webhook and detection engine share canonical rules and fingerprints; repeat alerts increase the occurrence count instead of duplicating.
- **Correlation** — open alerts are scored across time proximity, service relationships, infrastructure topology, shared resource symptoms and related incident history. Every factor shows its score, weight, contribution and explanation. Related alerts join one incident rather than creating duplicate incidents.
- **Root cause analysis** — incident intelligence ranks explainable candidates with confidence, rationale, supporting and contradicting evidence, affected components and missing information.
- **Investigations** — `POST /incidents/{id}/investigate` always produces a deterministic report and, when an LLM provider is configured, a validated AI summary that falls back to the deterministic report if the model is unavailable or cites unknown evidence. Suggested diagnostics are read-only.
- **Configuration** — dependencies and per-service detection settings are edited on the Service detail page; detection history, alert groups and topology are on the Intelligence page; correlation, evidence and investigations are on the Incident detail page.

## Milestone 7 — autonomous operations orchestrator

Design and boundaries: `docs/milestone-7-design.md`.

- **Workflow per incident** — `WorkflowRun` advances `detected → triaging → investigating → root_cause_identified → planning → awaiting_approval → approved → executing → verifying → resolved → closed`, with `failed`, `escalated` and `cancelled` terminals. Every transition is recorded once in the append-only `workflow_transitions` ledger and mirrored into the incident timeline.
- **Autonomy levels** — admin-configured 0 Observe, 1 Investigate, 2 Recommend, 3 Approve-to-execute, 4 Policy-bounded. High/critical risk, destructive or irreversible actions always require human approval; a policy denial is never overridden.
- **Coordination** — related-incident grouping, duplicate suppression, dependency impact, prevention of conflicting remediation on shared targets, execution concurrency limits and priority scheduling.
- **Failure management** — decided retries with backoff, stage timeouts, approval expiry, dead letters with preserved evidence, lease-based worker recovery and operator retry/cancel/resume. Orchestrator errors never create incidents or alerts.
- **Observability** — `/orchestration/metrics`, `/orchestration/health` and `/orchestration/overview`; the **Operations Center** (`/operations`) shows active workflows, approvals, executions, verification, dead letters, recent activity, metrics, health and autonomy settings, and the incident page shows the workflow timeline and post-incident report.
- **Worker** — in-process `OrchestrationScheduler` loop started with the API (`ORCHESTRATION_SCHEDULER_ENABLED`), advancing due runs by priority under per-run database leases.

## Milestone 11 — predictive intelligence and continuous learning

Design and boundaries: `docs/milestone-11-design.md`.

- **Behaviour profiles** — per target and metric: quantiles, spread, hourly/weekday baselines and trend, rebuilt during analysis from stored telemetry.
- **Forecasts and risk** — threshold-crossing forecasts with uncertainty intervals, capacity exhaustion ETA, and risk classification for CPU, memory, disk, network, latency and error-rate trends. Every finding is advisory (`advisory=true`, `creates_incident=false`).
- **Anomalies and drift** — multivariate anomaly detection against learned baselines with sustained-detection and suppression; PSI / mean-shift drift snapshots with `stable` / `watch` / `drift` status; dependency-aware risk prioritisation and failure domains.
- **Continuous learning** — model registry with versions (`candidate → active → retired`), deterministic evaluation harness with a validation gate, human-approved promotion and rollback, and human feedback labels stored as outcomes. Predictions are never promoted or applied automatically.
- **UI and API** — the **Predictive** page (`/predictive`) shows predicted risks, capacity forecasts, forecast explorer, behaviour profiles, anomaly history, model versions and drift; endpoints are under `/api/v1/predictive`.

## Milestone 13 — digital operations twin and simulation lab

Design and boundaries: `docs/milestone-13-design.md`.

- **Twin model** — resources (host, container, service, database, network, storage, cloud), services and dependencies, capacities, health, criticality and failure domains. Sync imports monitoring targets and services as observed resources; hand-added resources and models are marked simulated.
- **Topology analysis** — downstream/upstream traversal, blast radius with impact scores, critical paths, shared dependencies, failure domains, cascading failure chains and critical services.
- **Simulation lab** — deterministic sandbox fault simulation (`cpu_saturation`, `memory_pressure`, `disk_exhaustion`, `network_latency`, `packet_loss`, `app_crash`, `database_unavailable`, `dependency_failure`, `cascading_degradation`, `workload_growth`) with explicit assumptions and a timeline; what-if templates; remediation plan comparison; capacity projections; repeatable evaluation scenarios. Every result is marked `simulated: true`, `mode: "sandbox"` and never touches real infrastructure or production metrics.
- **UI and API** — the **Simulation** page (`/simulation`) has Topology, Simulate, What-if, Remediation, Capacity and Evaluation tabs with a sandbox badge; endpoints are under `/api/v1/twin` and require `twin:read`, `twin:write`, `simulation:read`, `simulation:run` or `simulation:evaluate`.

## Configuration

Backend (`backend/.env`, see `backend/.env.example`):

| Variable | Purpose |
| --- | --- |
| `APP_ENV` | `development` (default), `test` or `production` |
| `DATABASE_URL` | SQLAlchemy URL, e.g. `postgresql+psycopg://sentinel:sentinel@localhost:5432/sentinel` |
| `JWT_SECRET` | Signing key; a strong unique value is required when `APP_ENV=production` |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | Token lifetime (default 480) |
| `CORS_ORIGINS` | Comma-separated browser origins for direct API calls |
| `PROMETHEUS_URL` | Base URL of Prometheus (empty = telemetry not configured) |
| `PROMETHEUS_TIMEOUT_SECONDS` | Prometheus request timeout (default 5) |
| `TELEMETRY_RUN_BACKGROUND`, `TELEMETRY_DEFAULT_ENABLED` | Start/value of the telemetry collector loop (default true; loop disabled in tests) |
| `TELEMETRY_DEFAULT_INTERVAL_SECONDS`, `TELEMETRY_MIN_INTERVAL_SECONDS`, `TELEMETRY_MAX_INTERVAL_SECONDS` | Collector interval defaults and bounds (15 s default, 10–3600 s) |
| `TELEMETRY_RETENTION_DAYS` | Metric sample retention (default 7 days) |
| `TELEMETRY_CPU_DEGRADED_PERCENT`, `TELEMETRY_MEMORY_DEGRADED_PERCENT`, `TELEMETRY_DISK_DEGRADED_PERCENT`, `TELEMETRY_CONTAINER_CPU_DEGRADED_PERCENT` | Damage thresholds for target evaluation (85 / 90 / 90 / 90) |
| `SERVICE_PROBE_TIMEOUT_SECONDS`, `SERVICE_PROBE_SLOW_MS` | HTTP probe timeout and slow-response threshold (5 s / 1500 ms) |
| `ALERTMANAGER_WEBHOOK_TOKEN` | Shared bearer token required by `/integrations/alertmanager/webhook`; empty disables the webhook with HTTP 503 |
| `SIMULATOR_RUN_BACKGROUND` | Start the legacy simulator loop (default `true`; disabled in tests) |
| `SIMULATOR_DEFAULT_ENABLED`, `SIMULATOR_DEFAULT_INTERVAL_SECONDS` | Initial legacy simulator settings (off by default, 15 s) |
| `DETECTION_ENABLED`, `DETECTION_LOOKBACK_MINUTES` | Turn the detection engine on/off and set the sample lookback window (true, 120 min) |
| `DETECTION_EWMA_ALPHA`, `DETECTION_ANOMALY_SIGMA`, `DETECTION_MIN_BASELINE_SAMPLES` | Statistical anomaly baseline smoothing, robust Z-score threshold and minimum samples (0.3, 3.0, 8) |
| `DETECTION_RATE_OF_CHANGE_PCT_PER_MIN`, `DETECTION_FORECAST_HORIZON_MINUTES`, `DETECTION_MISSING_TELEMETRY_CYCLES` | Rate-of-change trigger, forecast horizon and missed-collection threshold (25 %/min, 30 min, 3) |
| `DETECTION_CPU_THRESHOLD`, `DETECTION_MEMORY_THRESHOLD`, `DETECTION_DISK_THRESHOLD` | Default static percentage thresholds (80 / 85 / 85); per-service overrides take precedence |
| `CORRELATION_WINDOW_MINUTES`, `CORRELATION_MIN_SCORE` | Correlation time window and minimum link score (30 min, 0.5) |
| `AI_PROVIDER`, `AI_API_KEY`, `AI_BASE_URL`, `AI_MODEL`, `AI_TIMEOUT_SECONDS`, `AI_MAX_EVIDENCE` | Optional investigation LLM (`none` = deterministic only), credentials/endpoint/model, timeout and evidence bound |
| `SIMULATOR_MIN_INTERVAL_SECONDS`, `SIMULATOR_MAX_INTERVAL_SECONDS` | Allowed interval bounds (5–3600 s) |
| `AUTO_CREATE_INCIDENT_FOR_CRITICAL` | Auto-open incidents for critical outages (default `true`) |
| `ORCHESTRATION_SCHEDULER_ENABLED`, `ORCHESTRATION_SCHEDULER_INTERVAL_SECONDS` | Start the in-process orchestration worker and set its tick interval (true, 5 s, clamped 1–60 s in the loop); autonomy, timeouts, retries and concurrency are edited in the Operations Center |
| `SEED_ADMIN_EMAIL`, `SEED_ADMIN_PASSWORD` | Defaults for `python -m app.cli.seed` |

Frontend (`frontend/.env.local`, see `frontend/.env.example`): `VITE_API_BASE_URL` (default `/api/v1`), `VITE_API_PROXY_TARGET` (default `http://127.0.0.1:8000`), `VITE_SHOW_DEMO_HINT`, `VITE_DEMO_EMAIL`, `VITE_DEMO_PASSWORD`.

## API overview

Base path `/api/v1`; all endpoints except health and login require `Authorization: Bearer <token>`. Errors use the shape `{"error": {"code": "...", "message": "...", "details": ...}}`.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/health`, `/api/health/ready` | Liveness and database readiness |
| POST | `/auth/login` | Exchange email/password for a bearer token |
| GET | `/auth/me` | Current user |
| GET, POST | `/services` | List (filter: `environment`, `status`, `q`) and register services (`monitoring_source`, optional `telemetry_target_id`) |
| GET, PATCH, DELETE | `/services/{id}` | Service detail, update, remove (204) |
| POST | `/services/{id}/check` | Run one check using the service's monitoring source |
| GET | `/services/{id}/checks` | Recent check history (each check carries its `source`) |
| GET, PATCH | `/telemetry/settings` | Read or update telemetry collector enabled/interval |
| GET | `/telemetry/status` | Prometheus reachability, collector state, thresholds |
| GET | `/telemetry/overview` | Target status counts and metric averages |
| POST | `/telemetry/collect` | Run one telemetry collection now |
| GET, POST | `/telemetry/targets` | List (filter: `environment`, `status`, `kind`, `enabled`) and register targets |
| GET, PATCH, DELETE | `/telemetry/targets/{id}` | Target detail with latest metrics, update, remove (204) |
| GET | `/telemetry/targets/{id}/metrics` | Metric history series (`metric`, `minutes` 5–10080) |
| POST | `/integrations/alertmanager/webhook` | Alertmanager webhook (bearer token, not JWT) |
| GET | `/monitoring/status` | Legacy simulator runtime status and last sweep summary |
| GET, PATCH | `/monitoring/settings` | Read or update legacy simulator enabled/interval |
| POST | `/monitoring/sweep` | Run a legacy simulated sweep now |
| GET, POST | `/alerts` | List (filter: `status`, `severity`, `service_id`, `source`) and create alerts |
| POST | `/alerts/{id}/acknowledge`, `/resolve`, `/incident` | Triage actions |
| GET, POST | `/incidents` | List (filter: `status`, `severity`, `q`, `open_only`) and create incidents |
| GET, PATCH | `/incidents/{id}` | Incident detail with events and allowed transitions; edit details |
| POST | `/incidents/{id}/status` | Rule-checked status transition |
| POST | `/incidents/{id}/events` | Add a timeline note |
| POST | `/incidents/{id}/investigate` | Run an investigation (deterministic, plus validated AI summary when configured) |
| GET | `/incidents/{id}/investigations` | Investigation reports, newest first |
| GET | `/incidents/{id}/intelligence` | Correlation, ranked root causes, evidence, affected components |
| POST | `/incidents/{id}/correlate` | Recompute incident correlation |
| GET, POST | `/services/{id}/dependencies` | List or add service dependency edges |
| DELETE | `/services/{id}/dependencies/{dependency_id}` | Remove a dependency edge |
| GET, PUT | `/services/{id}/detection-config` | Per-service detection overrides and effective values |
| GET | `/intelligence/detection-events` | Detection event history (filter: `status`, `kind`, `service_id`, `target_id`) |
| POST | `/intelligence/detection/run` | Run detection now |
| GET | `/intelligence/alert-groups` | Correlated groups of open alerts with factor explanations |
| GET | `/intelligence/topology` | Service nodes and dependency edges |
| GET | `/dashboard/summary` | Overview metrics and 24-hour activity |
| GET | `/infrastructure/overview` | Monitoring sources and health by environment |
| GET, POST | `/knowledge/documents` | List or ingest knowledge documents |
| GET, DELETE | `/knowledge/documents/{id}` | Document detail or removal |
| POST | `/knowledge/search` | Hybrid retrieval with citations |
| GET | `/remediation/plans`, `/remediation/plans/{id}` | Remediation plans with actions, risk and policy decision |
| POST | `/remediation/incidents/{incident_id}/plan` | Generate a plan for an incident |
| POST | `/remediation/plans/{id}/approve`, `/reject` | Approval decisions (admin/operator) |
| GET, PATCH | `/remediation/policies` | Policy configuration |
| GET, POST, PATCH | `/execution/bindings` | List, register or update typed infrastructure bindings (writes admin-only) |
| POST | `/execution/plans/{plan_id}/execute` | Create and drive a run for an approved plan (idempotency key supported) |
| GET | `/execution/runs`, `/execution/runs/{id}` | Run list and detail with steps, logs, verification and rollback |
| GET | `/execution/runs/{id}/logs`, `/audit` | Ordered execution log and audit trail |
| POST | `/execution/runs/{id}/cancel`, `/rollback` | Cancel an active run or roll back using the predefined contract |
| POST | `/execution/runs/{id}/recover`, `/execution/recover` | Resume runs with expired worker leases (admin) |
| GET, PATCH | `/orchestration/settings` | Read settings, autonomy level and stage definitions; update settings (admin) |
| GET | `/orchestration/runs`, `/orchestration/runs/{id}` | List workflow runs (filter: `state`, `status`, `incident_id`) and run detail with timeline, dead letters, decision and report |
| GET | `/orchestration/incidents/{incident_id}/workflow` | Workflow run for an incident (or null) |
| POST | `/orchestration/incidents/{incident_id}/start` | Create and immediately advance a workflow for an incident (operator/admin) |
| POST | `/orchestration/runs/{id}/advance`, `/retry`, `/cancel` | Advance one workflow now, resume from its dead letter, or cancel it (operator/admin) |
| POST | `/orchestration/tick` | Run one orchestrator pass now (admin) |
| GET | `/orchestration/dead-letters` | Open (or all) workflow dead letters |
| GET | `/orchestration/overview`, `/metrics`, `/health` | Operations Center data, orchestrator metrics and worker health |
| GET | `/predictive/overview` | Predictive intelligence summary (advisory risks, model, drift, coverage) |
| POST | `/predictive/analyze` | Run predictive analysis over recent telemetry (operator/admin) |
| GET | `/predictive/risks`, `/risks/{id}`, `/anomalies`, `/profiles` | Risk list/detail, anomaly history and behaviour profiles |
| GET | `/predictive/targets/{id}/forecast`, `/capacity`, `/topology` | Metric forecast with interval, capacity exhaustion ETAs, dependency-aware prioritisation |
| GET, POST | `/predictive/models`, `/models/{name}/evaluate`, `/promote`, `/rollback`, `/evaluations` | Model registry, evaluation gate, human-approved promotion/rollback |
| GET, POST | `/predictive/drift`, `/feedback` | Drift indicators and human feedback on predictions |
| GET, POST, PATCH, DELETE | `/twin/overview`, `/catalog`, `/resources`, `/dependencies`, `/sync` | Twin overview, fault catalog, resources and dependencies (sandbox only) |
| GET | `/twin/topology`, `/topology/impact`, `/topology/shared`, `/capacity` | Topology, blast radius/cascading failure, shared dependencies/failure domains, capacity projections |
| GET, POST, DELETE | `/twin/scenarios`, `/simulations`, `/what-if`, `/remediation/compare` | Scenarios, sandbox simulation runs, what-if analysis, remediation plan comparison |
| GET, POST | `/twin/evaluations`, `/evaluations/run` | Repeatable sandbox evaluation results and runs (`production_metrics=false`) |

## Tests and checks

Backend (uses `sentinel_test`, which the test suite creates/drops tables in — never point it at real data):

```bash
cd backend
source .venv/bin/activate
TEST_DATABASE_URL=postgresql+psycopg://sentinel:sentinel@localhost:5432/sentinel_test pytest
```

Frontend:

```bash
cd frontend
npx vitest run      # unit tests: formatting, telemetry helpers, API client (incl. 204 handling), app flows, execution workspace
npm run typecheck
npm run build
```

## Design decisions and boundaries

- **Auth foundation** — email/password login with bcrypt hashes and JWT bearer tokens; the user model carries a role (`admin` etc.) but full RBAC and user-management UI are not part of this milestone.
- **Prometheus as the telemetry source** — the backend reads Prometheus rather than scraping exporters directly, so standard Prometheus configuration (extra exporters, relabelling) applies. Metrics are stored as samples for history charts and rule evaluation.
- **Source separation** — every check, alert and target carries its source; the legacy simulator remains opt-in and clearly labelled and never runs by default.
- **Deleting a service** keeps alerts and incidents for history (their service link is cleared) and removes the service's check history.
- **Deleting a target** removes its stored metric samples; alerts that referenced it are kept with their target link cleared. Services linked to it must be reassigned to another source.
- **Pagination** — lists return up to 100 records; there is no paged UI yet.
- **Milestone 2 limitations** — the monitoring stack runs via Docker Compose or local Prometheus/Alertmanager binaries (the workspace used for development did not have Docker installed, so the images and Compose file were not built there); metrics cover CPU, memory, root-disk usage and network throughput only; there is one shared Alertmanager webhook token and no per-sender authentication; metric retention is a simple age-based cleanup.
- **Milestone 3 boundaries** — detection covers metrics and telemetry gaps only (no logs or traces); correlation uses explainable weighted heuristics rather than a learned model; the LLM is optional and only summarises supplied evidence, and never executes actions; suggested diagnostics are read-only text for an operator; detection runs in-process on collection and on demand rather than through a separate worker queue.
- **Milestone 6 boundaries** — execution runs inline in the API request rather than in a separate worker queue, and crash recovery is triggered by an explicit recover endpoint (see `docs/milestone-6-design.md`). Adapters cover HTTP service operations and Docker Engine only; there is no shell execution path. A simulated fallback (no binding configured) never reports verified recovery. Telemetry verification needs fresh samples from the collector; without them the verdict is inconclusive.
- **Milestone 7 boundaries** — the orchestrator worker runs in-process with the API and is safe across restarts through database leases and checkpoints, not through an external queue or leader election; execution stays inline via the Milestone 6 gateway; orchestration errors are reported in worker health and never become incidents or alerts (see `docs/milestone-7-design.md`).
- **Milestone 13 boundaries** — the simulation lab is sandbox only: results are deterministic heuristic estimates (`simulated: true`, `mode: "sandbox"`), never execute real remediation or write production telemetry/metrics; capacity projections use stored samples where available and fall back to modelled values; evaluations run against the sandbox fixture graph, and simulation runs execute inline in the API request (see `docs/milestone-13-design.md`).

Architecture review and later-phase recommendations: `docs/architecture-review.md`.

## Reserved for later phases (not implemented)

These hooks exist as interfaces in `backend/app/integrations/interfaces.py` and are listed as *Reserved* on the Settings page: Loki logs, MCP tool gateway and other future integrations. The knowledge base (Milestone 4), approval-gated remediation (Milestone 5), controlled execution with recovery verification (Milestone 6) and the autonomous operations orchestrator with configurable autonomy levels (Milestone 7) are implemented; learning from operator decisions remains future work.
