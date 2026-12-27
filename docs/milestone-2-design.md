# SENTINEL Milestone 2 — Real Infrastructure Observability

This document is the Phase B technical design for Milestone 2. It describes the target
architecture, the Docker Compose additions, the API contracts and the database schema
changes. Everything described here is implemented in `backend/`, `frontend/` and `infra/`.

## 1. Goals and non-goals

**Goals**

- Replace simulated health as the primary monitoring path with real telemetry collected
  from Prometheus (node_exporter for hosts, cAdvisor for containers) and real HTTP probes
  of service health endpoints.
- Register real infrastructure targets (hosts and containers) and map each registered
  service to a telemetry source.
- Show real CPU, memory, disk, network, host availability, service health, firing alerts
  and collection freshness in the dashboard.
- Never fabricate a value: when Prometheus is unreachable or a metric is absent the target
  or service is `unknown`, not `healthy`.
- Fail gracefully: Prometheus timeouts, HTTP errors, bad payloads and unreachable
  endpoints produce structured errors and keep the rest of the platform working.

**Non-goals (unchanged from the interface contracts in `app/integrations/interfaces.py`)**

- No log aggregation (Loki), no AI investigation, no RAG, no remediation actions.
- No automatic metric storage beyond 7 days of samples (configurable retention).
- The demo simulator remains in the codebase as an explicitly labelled legacy demo mode.
  It is disabled by default and is never the default monitoring source for a new service.

## 2. Architecture

```
                       ┌──────────────────────────── Docker Compose ─────────────────────────────┐
                       │                                                                          │
   Browser ──▶ frontend (nginx :3000) ──/api/──▶ backend (FastAPI :8000)                         │
                       │                             │  │  │                                    │
                       │        SQL (async? no)       │  │  └─ HTTP probe (httpx, 5s) ──▶ svc    │
                       │              ▼               │  │                                          │
                       │        postgres (:5432)      │  └─ Prometheus HTTP API (httpx, 5s)       │
                       │                              │         │                                │
                       │                              │         ▼                                │
                       │  Alertmanager ──webhook──────┘◀── prometheus (:9090) ◀── scrape ──┐    │
                       │  (:9093)                         │  rules: sentinel.rules.yml       │    │
                       │                                  │                                  │    │
                       │                                  ├── node-exporter (:9100) ─ host  │    │
                       │                                  └── cAdvisor (:8080) ─ containers  │    │
                       └──────────────────────────────────────────────────────────────────────────┘
```

**Telemetry flow**

1. Prometheus scrapes `node-exporter` (host CPU, memory, disk, network, `up`) and
   `cAdvisor` (container CPU and memory working set).
2. The SENTINEL collector loop (`TelemetryService.collect_all`) runs every
   `TELEMETRY_INTERVAL_SECONDS` (default 15 s) or on demand (`POST /api/v1/telemetry/collect`).
   - It reads Prometheus `/api/v1/targets` to learn exporter health and scrape errors.
   - For every enabled infrastructure target it runs PromQL instant queries (5 m rate
     windows for CPU/network), stores one `telemetry_samples` row per returned metric and
     derives a target status (`healthy`, `degraded`, `down`, `unknown`).
   - For every monitored service it runs the configured source:
     - `http_probe`: real HTTP GET to `endpoint_url` with a hard timeout.
     - `prometheus`: mirrors the linked infrastructure target's status (a service running
       on that host/container cannot be healthier than its host telemetry says).
     - `simulated` / `none`: skipped by the collector (legacy demo only).
   - Service results are written to `service_checks` (existing table, `source` column)
     and passed to `AlertEngine`, which creates/auto-resolves service alerts with
     source `telemetry`.
3. Prometheus alert rules (`infra/prometheus/rules/sentinel.rules.yml`) fire `HostDown`,
   `TargetDown`, `HighCpuUsage`, `HighMemoryUsage`, `HighDiskUsage`. Alertmanager routes
   them to `POST /api/v1/integrations/alertmanager/webhook` (Bearer token). The backend
   upserts alerts keyed by the Alertmanager fingerprint (source `alertmanager`) and
   auto-resolves them when Alertmanager reports `resolved`.

**Why two alert paths:** infrastructure threshold alerts are owned by Prometheus rules
(so alert state survives backend restarts and follows Prometheus semantics); service
health alerts are owned by the collector (it has the probe results and service tiers).
The two rule sets are disjoint, so no condition is alerted twice.

**Degradation rules** (configurable in `backend/.env`):

| Condition | Result |
| --- | --- |
| `PROMETHEUS_URL` empty | Collection marks targets `unknown` with "Prometheus is not configured"; no samples, no alerts resolved, API returns 200 with `configured: false` |
| Prometheus unreachable / timeout / non-200 / `status != success` | Collection returns `prometheus_reachable: false` and error; enabled targets become `unknown` ("Prometheus unavailable: …"); no samples written; existing status is preserved if collection is disabled |
| Host `up == 0` | Target `down`, message names the failed scrape |
| Host `up == 1` but a metric query returned nothing | That metric is absent (shown as `—`), target stays `healthy` only if no required metric is missing; if every metric is missing the target is `unknown` |
| Container missing from cAdvisor while cAdvisor is up | Target `down` ("container not found in cAdvisor metrics") |
| cAdvisor job down | Container target `unknown` ("cAdvisor target is unreachable") |
| CPU ≥ 85 %, memory ≥ 90 %, disk ≥ 90 % | Target `degraded` (thresholds per-metric, first breach named) |
| HTTP probe 2xx/3xx | Service `healthy` (or `degraded` when latency > 1500 ms) |
| HTTP probe 4xx | Service `degraded` |
| HTTP probe 5xx, timeout, DNS or connection error | Service `down`; message carries the safe error reason |
| Service source `none`, or `prometheus` without a linked target | Service `unknown`; no alert is raised or resolved |

## 3. Docker Compose additions

New file `docker-compose.yml` at the repository root. No Docker configuration existed in
the repository before this milestone.

| Service | Image / build | Port (host) | Purpose |
| --- | --- | --- | --- |
| `postgres` | `postgres:16-alpine` | 5432 (internal) | SENTINEL database, healthcheck |
| `backend` | `build: ./backend` | 8000 | FastAPI API, collector loop, migrations on start |
| `frontend` | `build: ./frontend` (nginx) | 3000 | Static dashboard, proxies `/api/` to backend |
| `prometheus` | `prom/prometheus:v2.55.1` | 9090 | Scrapes node-exporter, cAdvisor, evaluates alert rules |
| `node-exporter` | `prom/node-exporter:v1.8.2` | 9100 | Host CPU / memory / disk / network / availability |
| `cadvisor` | `gcr.io/cadvisor/cadvisor:v0.49.1` | 8080 | Container CPU and memory working set |
| `alertmanager` | `prom/alertmanager:v0.27.0` | 9093 | Routes Prometheus alerts to the SENTINEL webhook |

Configuration files:

- `infra/prometheus/prometheus.yml` — scrape jobs `node`, `cadvisor`, `prometheus`,
  `alertmanager`; rule files loaded from `rules/sentinel.rules.yml`; Alertmanager target.
- `infra/prometheus/rules/sentinel.rules.yml` — the five alert rules with thresholds matching
  the backend defaults (the single source for both is documented in README).
- `infra/alertmanager/alertmanager.yml` — one route to `backend:8000` webhook, bearer
  token `SENTINEL_ALERTMANAGER_TOKEN` (dev default in compose, override in production).
- `backend/Dockerfile`, `frontend/Dockerfile`, `frontend/nginx.conf`.
- `.dockerignore` files for backend and frontend.

The same stack also runs without Docker for local development (this workspace):
Prometheus, node_exporter, cAdvisor and Alertmanager are standard binaries, the backend
and frontend run with their existing dev commands and the same env variables.

## 4. Database schema changes (Alembic revision after `38cebf4ef457`)

### New table `infra_targets`

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `name` | varchar(80) unique | e.g. "prod-web-01" |
| `kind` | enum varchar(16) | `host`, `container` |
| `environment` | enum varchar(32) | production / staging / development / demo |
| `description` | varchar(500) | |
| `owner` | varchar(120) | |
| `job` | varchar(64) | Prometheus `job` label, e.g. `node` |
| `instance` | varchar(200) | Prometheus `instance` label, e.g. `node-exporter:9100` |
| `container_name` | varchar(120) null | cAdvisor `name` label (containers only) |
| `enabled` | bool | default true |
| `status` | enum varchar(16) | `healthy`, `degraded`, `down`, `unknown` (default) |
| `last_collected_at` | timestamptz null | |
| `last_status_message` | varchar(255) null | |
| `created_by` | UUID FK users null | on delete SET NULL |
| `created_at`, `updated_at` | timestamptz | |

Unique constraint on (`job`, `instance`, `container_name`) so the same series cannot be
registered twice.

### New table `telemetry_samples`

| Column | Type | Notes |
| --- | --- | --- |
| `id` | bigint identity PK | |
| `target_id` | UUID FK infra_targets | on delete CASCADE, indexed |
| `metric` | varchar(64) | `cpu_usage_percent`, `memory_usage_percent`, `disk_usage_percent`, `network_receive_bps`, `network_transmit_bps`, `memory_usage_bytes`, `up` |
| `value` | double precision | only stored when Prometheus returned a value |
| `collected_at` | timestamptz | indexed with (target_id, metric, collected_at) |

Samples older than `TELEMETRY_RETENTION_DAYS` (default 7) are pruned after each collection.

### New table `telemetry_settings` (singleton `id = 1`)

| Column | Type | Notes |
| --- | --- | --- |
| `id` | int PK | 1 |
| `enabled` | bool | default `TELEMETRY_DEFAULT_ENABLED` (true) |
| `interval_seconds` | int | default 15, bounds `TELEMETRY_MIN/MAX_INTERVAL_SECONDS` |
| `last_collection_at` | timestamptz null | |
| `last_collection_summary` | JSONB null | counts, `prometheus_reachable`, error |
| `updated_at` | timestamptz | |

### Changes to existing tables

- `services`: add `telemetry_target_id` UUID FK `infra_targets.id` (on delete SET NULL,
  indexed). `monitoring_source` becomes a four-value enum stored as varchar(32):
  `http_probe`, `prometheus`, `simulated`, `none`. Existing rows keep their current
  value (`simulated`) and stay labelled "Legacy demo simulator"; the demo flag is off by
  default after upgrade.
- `service_checks`: `response_time_ms` becomes nullable (a Prometheus-derived check has
  no HTTP latency).
- `alerts`: add `target_id` UUID FK `infra_targets.id` (on delete SET NULL, indexed);
  add `external_key` varchar(200) null (indexed) for Alertmanager fingerprint dedupe.
  Enum values added (stored as varchar, no PG enum type): `AlertSource` += `telemetry`,
  `alertmanager`; `AlertRule` += `host_down`, `high_cpu`, `high_memory`, `high_disk`,
  `target_down`, `prometheus_rule`.

## 5. API contracts

All endpoints are under `/api/v1`, require the existing JWT bearer token unless noted,
use the existing error shape `{"error": {"code", "message", "details"}}`, and return
422 with field details for validation errors.

### Infrastructure targets

| Method | Path | Body / query | Response |
| --- | --- | --- | --- |
| GET | `/telemetry/targets` | `environment?`, `status?`, `kind?`, `limit`, `offset` | `Page<InfraTargetRead>` |
| POST | `/telemetry/targets` | `{name, kind, environment, description?, owner?, job, instance, container_name?, enabled?}` | 201 `InfraTargetRead` |
| GET | `/telemetry/targets/{id}` | | `InfraTargetDetail` (target + `latest_metrics` map + `latest_collected_at`) |
| PATCH | `/telemetry/targets/{id}` | partial of create fields | `InfraTargetRead` |
| DELETE | `/telemetry/targets/{id}` | | 204 |
| GET | `/telemetry/targets/{id}/metrics` | `metric` (default `cpu_usage_percent`), `minutes` 5–10080 (default 60) | `MetricSeries {metric, unit, points: [{ts, value}], count}` |

`InfraTargetRead`: `id, name, kind, environment, description, owner, job, instance,
container_name, enabled, status, last_collected_at, last_status_message, latest_metrics,
created_at, updated_at`.

Target validation: `kind=host` rejects `container_name`; `kind=container` requires it;
`job`/`instance` match `^[A-Za-z0-9_.:/@-]{1,200}$`.

### Collection, health and overview

| Method | Path | Response |
| --- | --- | --- |
| GET | `/telemetry/status` | `TelemetryStatus {prometheus_configured, prometheus_reachable, prometheus_url, prometheus_error, collector_running, enabled, interval_seconds, last_collection_at, last_collection_summary, ist_utc, thresholds}` |
| POST | `/telemetry/collect` | 200 `CollectionResult {prometheus_reachable, skipped, targets_checked, targets_unreachable, samples_written, services_checked, status_changes, alerts_created, alerts_resolved, incidents_created, errors[], duration_ms, collected_at}` |
| GET | `/telemetry/overview` | `TelemetryOverview {generated_at, prometheus, collector, targets: {total, enabled, healthy, degraded, down, unknown}, averages: {cpu_usage_percent?, memory_usage_percent?, disk_usage_percent?}, network: {receive_bps, transmit_bps}, firing_alerts, last_collection_at}` |
| GET | `/telemetry/settings` | `TelemetrySettingsRead {enabled, interval_seconds, min_interval_seconds, max_interval_seconds, last_collection_at, last_collection_summary, updated_at}` |
| PATCH | `/telemetry/settings` | `{enabled?, interval_seconds?}` → `TelemetrySettingsRead` (422 outside bounds) |

Prometheus failures never produce a 5xx from these endpoints: they are reported in
`prometheus_reachable: false` / `prometheus_error`.

### Alertmanager webhook (no JWT; bearer token)

`POST /integrations/alertmanager/webhook`

- Auth: `Authorization: Bearer <ALERTMANAGER_WEBHOOK_TOKEN>` (constant-time compare).
  If the token is not configured → 503 `webhook_not_configured`; wrong token → 401
  `unauthorized`.
- Body: Alertmanager webhook JSON `{receiver, status, alerts: [{status, labels,
  annotations, startsAt, endsAt, fingerprint}]}` validated by Pydantic.
- Behaviour: per alert, upsert by `fingerprint`; `firing` creates or touches an open
  alert (severity from `labels.severity`), `resolved` resolves it with an auto-resolve
  note. Target link resolved by matching `labels.job` + `labels.instance` to
  `infra_targets`. Rule mapping: `HostDown→host_down`, `HighCpuUsage→high_cpu`,
  `HighMemoryUsage→high_memory`, `HighDiskUsage→high_disk`, `TargetDown→target_down`,
  anything else → `prometheus_rule`.
- Response: `{received, created, updated, resolved, ignored}`.

### Existing endpoints changed

- `POST /services`, `PATCH /services/{id}`: accept `monitoring_source`
  (`http_probe|prometheus|simulated|none`) and `telemetry_target_id`. Default for a new
  service: `http_probe` when `endpoint_url` is set, otherwise `none`. Validation:
  `http_probe` requires `endpoint_url`; `prometheus` requires an existing
  `telemetry_target_id`. `ServiceRead` adds `monitoring_source` (now enum),
  `telemetry_target_id`, `telemetry_target_name`.
- `POST /services/{id}/check`: runs one real check for the service's source (HTTP probe
  with timeout, or a live refresh of its linked target) and returns `ServiceCheckResult`.
  For `none` returns 400 with a clear message.
- `GET /alerts`: new `source` query filter.
- `AlertRead`: adds `target_id`, `target_name`.
- `GET /infrastructure/overview`: sources list now reports `prometheus`,
  `sentinel_collector`, `alertmanager`, and the legacy `demo_simulator`; `simulated` is
  true only when no real telemetry source is configured and the legacy simulator is on.
- `GET /dashboard/summary`: monitoring summary reports the primary source
  (`prometheus` when configured, else `none`/`demo_simulator`) and collection time.
- `GET /monitoring/status`: keeps the legacy simulator fields and adds `telemetry`
  (collector running, last collection, prometheus reachable).

## 6. Configuration (`backend/.env`)

| Variable | Default | Purpose |
| --- | --- | --- |
| `PROMETHEUS_URL` | empty | Prometheus base URL, e.g. `http://prometheus:9090` |
| `PROMETHEUS_TIMEOUT_SECONDS` | 5 | Per-request timeout |
| `TELEMETRY_RUN_BACKGROUND` | true | Start the collector loop |
| `TELEMETRY_DEFAULT_ENABLED` | true | Initial collector state |
| `TELEMETRY_DEFAULT_INTERVAL_SECONDS` | 15 | Collection interval |
| `TELEMETRY_MIN_INTERVAL_SECONDS` / `MAX` | 10 / 3600 | Bounds for PATCH settings |
| `TELEMETRY_RETENTION_DAYS` | 7 | Sample retention |
| `TELEMETRY_CPU_DEGRADED_PERCENT` | 85 | Host CPU degraded threshold |
| `TELEMETRY_MEMORY_DEGRADED_PERCENT` | 90 | Memory degraded threshold |
| `TELEMETRY_DISK_DEGRADED_PERCENT` | 90 | Disk degraded threshold |
| `TELEMETRY_CONTAINER_CPU_DEGRADED_PERCENT` | 90 | Container CPU threshold (% of one core) |
| `SERVICE_PROBE_TIMEOUT_SECONDS` | 5 | HTTP probe timeout |
| `SERVICE_PROBE_SLOW_MS` | 1500 | Latency above which a probe is degraded |
| `ALERTMANAGER_WEBHOOK_TOKEN` | empty | Shared bearer token for the webhook |
| `SIMULATOR_DEFAULT_ENABLED` | false | Legacy demo simulator default (was true) |

## 7. Frontend changes

- **Infrastructure** (`/infrastructure`): telemetry health banner (Prometheus connected /
  unreachable / not configured, last collection time), overview tiles (hosts up, average
  CPU / memory / disk, network throughput, firing alerts), target cards with status badge,
  usage bars for CPU/memory/disk, network rates, last collected time, "Collect now" and
  "Register target" actions, and clear loading / empty / error states. Each target links
  to a detail page.
- **Target detail** (`/infrastructure/targets/:id`): status and message, latest metric
  values, metric selector with an SVG line chart (CPU / memory / disk / network), edit and
  delete actions, and empty/error states (including "Prometheus unavailable — no new data").
- **Services**: source badge on list and detail (`Prometheus`, `HTTP probe`, `Legacy
  simulator`, `No telemetry source`), real last check message/time, target link; the form
  lets the user pick the monitoring source and linked target, with the legacy simulator
  profile shown only for the legacy source.
- **Settings**: telemetry collection panel (enabled, interval, Prometheus reachability,
  last collection summary, manual collect) above the legacy demo simulator panel, which
  is labelled as such and off by default; the "Prometheus / Loki telemetry" reserved
  tile is replaced by Loki only.
- **Alerts**: source badge and filter (telemetry / alertmanager / simulator / manual).
- **Overview**: monitoring source tile reflects the primary source.

## 8. Testing strategy

- Backend unit/API tests with a fake telemetry provider and a fake Prometheus client
  (monkeypatched): collection writes samples and derives healthy/degraded/down/unknown;
  unreachable Prometheus marks targets unknown without fabricated samples; HTTP probe
  healthy/degraded/down/timeout; validation errors for targets and services; Alertmanager
  webhook auth, create/touch/resolve, unknown rule mapping; alert source filter.
- Real end-to-end check in this workspace: run Prometheus + node_exporter + Alertmanager
  (+ cAdvisor where the sandbox allows) against the live backend, register the targets,
  collect real samples, break a target and confirm degradation/unknown handling, deliver a
  real Alertmanager webhook.
- Frontend: Vitest tests for new formatting/chart helpers and rendering states, plus
  `npm run typecheck`, `npm run build`, and a browser pass at phone and desktop widths.
