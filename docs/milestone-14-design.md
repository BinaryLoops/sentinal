# Milestone 14 — SRE intelligence: SLOs, error budgets and burn-rate alerting

## What it is

Milestone 14 adds service level objective (SLO) management with deterministic error-budget
arithmetic, multi-window burn-rate alerting, incident-impact links and reliability reports,
plus an SRE page in the frontend. Everything is computed from already-stored telemetry
(service checks and telemetry samples); there are no new external dependencies and no
non-deterministic AI in the calculation path.

## Data model (`backend/app/models/slo.py`, migration `b8c4d2e6f901`)

Eight tables, in the organization scope shared by all Sentinel resources:

- `slos` — the SLO: service link, SLI type, data source
  (`service_checks` or `telemetry_metric`), target percent, window days, evaluation
  interval, active flag, `version` (a configuration revision counter, not an
  optimistic-locking check), and the last evaluation result
  (status, SLI, remaining budget percent, burn rate).
- `slo_versions` — append-only configuration snapshots (`change_type`, `change_summary`,
  `changed_fields`, full JSON snapshot).
- `slo_budget_snapshots` — one row per evaluation: event counts, SLI percent, budget
  total/consumed/remaining (minutes and percent), burn rate, classification, time to
  exhaustion, status, data-quality status and details.
- `slo_burn_samples` — per-rule multi-window burn observations.
- `slo_alerts` and `slo_alert_transitions` — alert state machine with full transition
  history (from/to status, reason, burn rate at the transition).
- `slo_incident_links` — incident impact links: status
  (`open` / `resolved`), evidence sufficiency, causal claim, overlap
  window, estimated/potential/actual budget impact, `threatens_objective`.
- `reliability_reports` — generated report documents (type, period, parameters, summary,
  content) rendered by the reports UI.

Enums live in `backend/app/models/enums.py`
(`SLIType`, `SLODataSource`, `ErrorBudgetStatus`, `DataQualityStatus`, `SLOAlertRule`,
`SLOAlertStatus`, `SLOChangeType`, `SLOAlertSeverity`, `ReliabilityReportType`,
`IncidentSLOImpactStatus`).

## Deterministic engine (`backend/app/sre/engine.py`)

Pure functions, no database or clock access:

- Budget arithmetic from event counts: SLI percent, allowed bad ratio,
  budget in minutes, remaining percent, time to exhaustion.
- Status thresholds on **remaining** budget: warning at ≤25%, critical at ≤10%,
  exhausted at 0%; `insufficient_data` when the window has no events.
- Burn-rate policy `normalize_policy`: the canonical rules are `fast_burn`, `slow_burn`
  and `ticket_burn` with default thresholds 14.4, 6.0 and 1.0. Overrides are validated
  (unknown rule, non-object rule, duplicate rule, short window > long window all raise
  `ValueError`) and merged over the defaults — the returned policy always contains all
  three rules in canonical order, keeping defaults for rules the override does not mention.
  Windows are clamped to the SLO's own window at evaluation time.
- Multi-window evaluation: a rule fires only when its short and long window burn rates
  both exceed the threshold (`exceeded`), with `pending` when only one does.

## Service and scheduler

`backend/app/services/sre_service.py` implements CRUD with versioned snapshots, the
evaluation pipeline (gather events from service checks or telemetry metrics, compute the
budget, persist a snapshot, evaluate burn rules, transition alerts, and refresh incident
impact links from overlapping incidents), `due_slos` (due filter applied **before** the limit, ordered
by `created_at`) and report generation for six report types.

`backend/app/services/sre_scheduler.py` is a background asyncio worker that evaluates due
SLOs every 30 seconds; it is enabled by the `sre_scheduler_enabled` setting and started in
`app/main.py` lifespan.

## API (`backend/app/api/v1/sre.py`, 23 routes under `/sre`)

Overview and roll-ups (`/overview`, `/violations`, `/risks/services`,
`/incident-impacts`, `/recommendations`), SLO CRUD + versions + budget + status +
snapshots + evaluate + recalculate + burn-history + alert-history + incidents,
`POST /sre/evaluate` (evaluate all due SLOs), and reports (list, create, fetch).
Every route requires an authenticated user and is mapped to an `sre:read` / `sre:write` /
`sre:evaluate` / `sre:report` permission in `backend/app/security/route_policy.py`
(`ROUTE_PERMISSIONS` keys `sre.*`).

## Integrations

- `incident_service.py`: opening or resolving an incident updates the status of SLO
  impact links that overlap the incident window (direction: incident lifecycle → SLO
  links; SLO link failures never block incident handling).
- `rca.py`: SLO error-budget context is attached to root-cause analysis output
  (`source="sre / error budget"`) as supporting evidence.

## Frontend

- `frontend/src/pages/SREPage.tsx` at `/sre` — totals, SLOs at risk, burn-rate alerts and
  incident impacts; "Evaluate due SLOs" action.
- `frontend/src/pages/SLODetailPage.tsx` at `/sre/:id` — budget snapshot cards, burn rules,
  linked incidents, budget history table, configuration versions, "Evaluate now".
- `frontend/src/pages/SREReportsPage.tsx` at `/sre/reports` — generate a report
  (type, period, optional service), list and inspect report JSON.
- API client `sreApi` in `frontend/src/api/endpoints.ts`; M14 types in
  `frontend/src/api/types.ts`; nav entries in `components/AppShell.tsx`.
- Tests: `frontend/src/pages/SREPage.test.tsx` (overview, at-risk list, alert message,
  error state, detail render, evaluate action posting to the API).

## Tests and verification

- `backend/tests/test_sre.py`: 15 tests covering CRUD and versioning, budget boundary
  determinism, warning/critical thresholds, burn classification and multi-window rules,
  `normalize_policy` merge behaviour (defaults kept for unmentioned rules), scheduling
  (`due_slos` filter-before-limit), API contracts, incident links and reports.
- Full backend suite: 241 passed (includes the 15 SRE tests).
- Frontend: typecheck clean; Vitest suite green including the 4 new SRE tests; production
  build succeeds.
- Alembic `b8c4d2e6f901` applies cleanly to a fresh database (single head).

## Known limitations

- The scheduler is in-process (single worker), matching the rest of the platform.
- Reports are computed from stored evaluations only; periods without evaluations produce
  `insufficient_data` summaries rather than synthetic numbers.
- Incident impact is a heuristic overlap-based estimate (`suspected` until confirmed);
  it is not a causal proof.
