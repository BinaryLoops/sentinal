# Milestone 7 — Autonomous Operations Orchestrator

This document is the final report for the orchestration layer: architecture, workflow and
state machine, autonomy model, database changes, API, worker architecture, failure
handling, security boundaries, observability, performance, tests, and known limitations.
It matches the code in `backend/app/orchestration/`, `backend/app/api/v1/orchestration.py`,
`backend/app/models/orchestration.py`, the migration
`backend/alembic/versions/c4e1a7d9b2f0_milestone_7_autonomous_operations_orchestration.py`,
and the frontend pages `frontend/src/pages/OperationsCenterPage.tsx`,
`frontend/src/components/WorkflowPanel.tsx` and `frontend/src/lib/orchestration.ts`.

## 1. Architecture

The orchestrator sits on top of Milestones 1–6 and calls them through their existing
services and models; none of those subsystems were rewritten. One persisted
`WorkflowRun` exists per incident (`UNIQUE(incident_id)`) and is driven stage by stage by
a single in-process worker in the FastAPI application, reusing the existing background
worker pattern (no new queue or microservice).

```
telemetry / alert engine / Alertmanager webhook / legacy simulator
        │  (Milestone 2–3: detect, normalize, deduplicate, correlate, open/link incident)
        ▼
WorkflowRun (persisted state, checkpoint, decision, lease, attempts, priority, group)
        │  OrchestrationScheduler tick → engine.tick()
        ▼
DETECTED → TRIAGING → INVESTIGATING → ROOT_CAUSE_IDENTIFIED → PLANNING
        │                 (Milestone 3 investigation + Milestone 4 knowledge context)
        ├─ autonomy / policy gate
        ▼
AWAITING_APPROVAL (Milestone 5 approval) → APPROVED → EXECUTING → VERIFYING
        │                         (Milestone 6 gateway, adapters, verification, rollback)
        ├─ verified → RESOLVED → CLOSED (+ persisted post-incident report)
        └─ failure / denial / timeout / expiry → FAILED or ESCALATED (dead letter)
```

| Module | Responsibility |
| --- | --- |
| `app/orchestration/states.py` | State list, allowed transitions, terminal states, stage timeout states, autonomy labels and descriptions |
| `app/orchestration/decision.py` | Deterministic decisions: evidence quality, RCA confidence, priority, autonomy gate, policy interpretation |
| `app/orchestration/engine.py` | Workflow start/discovery, per-state steps, checkpoints, retries, timeouts, leases, cancellation, resume, dead letters, post-incident report trigger |
| `app/orchestration/coordinator.py` | Related-incident grouping, duplicate suppression, conflicting-remediation prevention, execution concurrency and priority scheduling |
| `app/orchestration/metrics.py` | Metrics, automation rate, queue depth, stage/workflow durations, latencies and worker health |
| `app/orchestration/reports.py` | Deterministic post-incident report built from persisted facts |
| `app/orchestration/scheduler.py` | Background asyncio loop that ticks due workflows |
| `app/orchestration/runtime.py` | In-process worker status for the health endpoint |
| `app/api/v1/orchestration.py` | Settings, runs, incident workflow, advance/retry/cancel/tick, dead letters, overview, metrics, health |
| `frontend/src/pages/OperationsCenterPage.tsx` | Operations Center: KPIs, active workflows, approvals, executions, verification, failures, dead letters, activity, settings, metrics |
| `frontend/src/components/WorkflowPanel.tsx` | Per-incident workflow timeline, state, decision reasons and actions on the incident page |

The AI investigator (Milestone 4) contributes hypotheses and prose only. Every state
transition is computed in `decision.py` and `engine.py` from stored facts (severity,
investigation confidence and evidence, service tier/status, related incidents, plan risk
and approval, policy result). An LLM cannot grant permissions, change autonomy, select an
unapproved plan or bypass the policy engine.

## 2. Database changes

Migration `c4e1a7d9b2f0` (revises `60a68c73f29d`):

- **`orchestration_settings`** — singleton row: `enabled`, `autonomy_level` (0–4),
  `worker_interval_seconds`, `max_concurrent_executions`, `max_attempts`,
  `stage_timeout_seconds`, `retry_backoff_seconds`, `min_rca_confidence`,
  `approval_wait_minutes`, `lease_seconds`, `updated_by`.
- **`workflow_runs`** — one per incident: `number`, `incident_id` (unique), `state`,
  `status`, `autonomy_level`, `priority`, `group_key`, `trigger`, `investigation_id`,
  `plan_id`, `execution_run_id`, `attempts`, `max_attempts`, `checkpoint` (JSONB
  resume data such as duplicate link and last step), `decision` (JSONB latest reason
  set), `report` (JSONB post-incident report), `last_error`, `dead_letter_reason`,
  `next_run_at`, `started_at`, `finished_at`, `lease_owner`, `lease_expires_at`.
- **`workflow_transitions`** — append-only ledger: run, sequence (unique per run),
  from/to state, action, trigger (`worker`, `operator`, `system`), actor, reasons,
  detail JSONB, timestamp. Every state change is recorded once; duplicate or invalid
  transitions are rejected by the state machine and the sequence constraint.
- **`workflow_dead_letters`** — one row per escalation/failure with reason, state,
  attempt, detail, and resolution (`resolved_at`, `resolved_by`) when an operator resumes.

Each transition also appends an incident event (`workflow_transition`) so the incident
timeline and the workflow ledger stay in step.

## 3. State machine

States: `detected`, `triaging`, `investigating`, `root_cause_identified`, `planning`,
`awaiting_approval`, `approved`, `executing`, `verifying`, `resolved`, `closed`,
`failed`, `escalated`, `cancelled`. Run status maps terminal states to `completed`,
`failed`, `escalated`, `cancelled`; all others are `active`.

Allowed transitions (`states.py`):

| From | To |
| --- | --- |
| detected | triaging, escalated, cancelled |
| triaging | investigating, escalated, failed, cancelled, closed |
| investigating | root_cause_identified, investigating, escalated, failed, cancelled |
| root_cause_identified | planning, resolved, escalated, failed, cancelled |
| planning | awaiting_approval, approved, escalated, failed, cancelled |
| awaiting_approval | approved, failed, escalated, cancelled |
| approved | executing, failed, escalated, cancelled |
| executing | verifying, failed, escalated, cancelled |
| verifying | resolved, verifying, investigating, escalated, failed, cancelled |
| resolved | closed |
| failed, escalated, cancelled, closed | none (terminal) |

Guards are deterministic: investigation must be completed (or fallback-completed) with
confidence at or above `min_rca_confidence` and supporting evidence, otherwise the run
escalates with dead-letter reason `low_confidence_rca` or `investigation_incomplete`;
planning requires a valid plan and an allowing policy decision; approval must be recorded
and not expired; execution goes through the Milestone 6 gateway and requires target,
plan digest and fresh policy to still match; resolution requires an independent
verification verdict of confirmed recovery. Same-state `investigating → investigating`
and `verifying → verifying` self-transitions record progress (e.g. a new investigation or
recheck) under the unique sequence guard. A workflow only advances while holding a lease
(`lease_owner`, `lease_expires_at`), so two workers — or a restarted worker — cannot
double-advance the same run.

## 4. Autonomy model

Configured per deployment in `orchestration_settings.autonomy_level` (admin-only PATCH)
and snapshotted onto each run at start.

| Level | Name | Behaviour |
| --- | --- | --- |
| 0 | Observe | Incidents are displayed; the orchestrator never advances a workflow |
| 1 | Investigate | Triages, runs investigation/RCA and collects evidence, then stops |
| 2 | Recommend | Also generates a remediation plan with explained risk; never executes |
| 3 | Approve-to-execute | Executes only after a human approved the plan |
| 4 | Policy-bounded autonomy | Executes plans the policy engine already approved (low risk, reversible, within policy) without waiting; high/critical, destructive or irreversible actions still require human approval |

Level 4 never overrides a policy denial. High and critical risk plans, destructive or
irreversible actions always stay in `awaiting_approval` until an admin/operator approves
them in the Milestone 5/6 flow.

## 5. Orchestration engine

- **Discovery** — `discover_incidents` creates a `WorkflowRun` for each active incident
  that has none (status active, `planned`, `investigating`, etc., excluding resolved and
  closed incidents), with priority from severity, service tier and open related
  incidents, and a `group_key` derived from the service/root cause for grouping.
  `POST /orchestration/runs/{id}/advance` and `POST /orchestration/tick` drive a pass on
  demand; the scheduler drives due runs (`next_run_at <= now`) by priority.
- **Checkpointing** — each step writes `checkpoint` (stage, linked investigation/plan/
  execution, duplicate link, last completed step, timestamps) before and after side
  effects, so a restarted process resumes from persisted state, not memory.
- **Retries** — unexpected step failures increment `attempts`, set
  `next_run_at = now + retry_backoff_seconds`, and after `max_attempts` escalate with
  dead letter `retry_exhausted`. Failure evidence is preserved in `last_error`, the
  transition detail and the dead letter.
- **Timeouts** — a run stuck in a stage longer than `stage_timeout_seconds` (and past its
  approval window while awaiting approval) escalates with reason `stage_timeout`, with
  the elapsed time and timeout recorded.
- **Cancellation** — an operator/admin can cancel an active workflow; the run moves to
  `cancelled`, linked plan/execution are cancelled where safe, and the action is audited.
- **Resume after restart** — expired leases are reclaimable by the next tick, and
  `POST /orchestration/runs/{id}/retry` (operator/admin) resumes a failed or escalated
  run from its dead letter's state, marks the dead letter resolved and records the actor.
- **Idempotency** — one run per incident; `start_workflow` returns the existing run;
  transition sequences are unique; discovery only creates missing runs; approval/execution
  idempotency is inherited from Milestone 5/6.
- **Concurrency** — the scheduler processes many active runs per tick; each run is
  leased; execution concurrency is capped by `max_concurrent_executions` through the
  coordinator.

## 6. Multi-incident coordination

`coordinator.py`:

- **Related grouping** — related incidents on the same service, same root cause or
  dependent services are linked and exposed in the run, post-incident report and
  Operations Center.
- **Duplicate suppression** — a lower-severity/same-root-cause incident arriving while a
  primary incident is being handled is suppressed: its workflow resolves/links to the
  primary (`duplicate_of` in checkpoint, recorded in decision and report) instead of
  opening a second parallel remediation.
- **Dependency impact** — service dependencies (Milestone 3) are used to find related
  incidents and to prevent remediating a dependency while a dependent incident is active.
- **Conflicting remediation prevention** — a workflow whose target is shared with an
  active execution (same service/dependency, overlapping target) is deferred until the
  conflict clears, then re-evaluated.
- **Execution concurrency limits** — at most `max_concurrent_executions` execution runs
  are active; further approved workflows stay in `approved` with a decision reason and
  are retried on a later tick.
- **Priority scheduling** — due runs are ordered by priority (severity, tier, number of
  related incidents) so critical incidents are advanced first.

## 7. Failure handling

| Failure | Behaviour |
| --- | --- |
| Investigation fails or throws | Retried with backoff up to `max_attempts`, then escalated; dead letter `retry_exhausted`, evidence retained |
| RCA confidence too low / no evidence | Escalated for human investigation (`low_confidence_rca` / `investigation_incomplete`); operator can resume after reviewing |
| Knowledge retrieval unavailable | Investigation continues with available evidence; no failure |
| Remediation plan invalid / missing actions | Rejected in `planning` → `failed` with dead letter `plan_invalid`; nothing executed |
| Plan denied by policy | `planning` → `failed` with dead letter `policy_denied`; no approval or execution |
| Approval rejected | `awaiting_approval` → `escalated`/`failed` with `approval_rejected`; plan marked rejected |
| Approval expires | Plan cancelled, workflow `cancelled` with `approval_expired` |
| Execution rejected by gateway or fails | Workflow escalated with `execution_rejected`/execution failure reason; existing run and logs preserved |
| Verification fails (regression / not recovered) | Rollback requested when a contract exists; escalated with `rollback_failed` or `unconfirmed_recovery`/`verification_failed`; incident stays open |
| Rollback fails | Escalated with `rollback_failed`, verification and rollback evidence retained |
| Worker crash | Lease expires; next worker resumes from the persisted state and checkpoint |
| Stage timeout | Escalated with `stage_timeout` |
| Orchestrator internal error | Caught per step and per tick, recorded in `runtime.last_error`; it never creates incidents or alerts (no monitoring loop) |

Every failure path writes a transition with reasons, a dead letter with detail, an
incident event and preserves the linked investigation/plan/execution records. Only
`admin`/`operator` can resume, cancel or tick; viewers are read-only.

## 8. Observability

- `GET /orchestration/metrics` — totals (runs, active, completed, failed, escalated,
  cancelled, retries, escalations, rollbacks requested, open dead letters), by state and
  status, completion/failure/escalation/automation rates, average workflow duration,
  per-stage durations, investigation/planning/execution/verification latencies, retry
  and failure breakdowns, and queue depth (due active runs and active executions).
- `GET /orchestration/health` — worker running, stale-worker check against the configured
  interval, last tick time and duration, tick count, open dead letters, overdue
  workflows and an `issues` list; status `healthy` or `attention`. Also includes the
  in-process runtime snapshot.
- `GET /orchestration/overview` — everything the Operations Center renders: settings,
  active workflows, approvals pending, escalated runs, recent orchestration activity,
  open dead letters, metrics and health.
- Self-monitoring isolation: orchestration errors are never turned into SENTINEL
  incidents or alerts; the health endpoint and worker logs report them instead.

## 9. Security boundaries

- Independent backend authorization on every endpoint (viewer read-only; admin for
  settings and tick; operator/admin for start, advance, retry and cancel).
- Capability-bounded actions only: the orchestrator calls the Milestone 5 planner,
  policy engine, approval lifecycle and the Milestone 6 execution gateway; there is no
  shell path and no direct adapter call from the orchestrator.
- Policy is re-evaluated before execution; Milestone 6 re-checks plan digest, approval
  status/expiry, fresh policy, target identity and resource state.
- Approval validation and resource identity come from persisted records, not from the
  workflow or the model.
- Autonomy is an explicit integer setting (0–4) enforced in deterministic gates; the AI
  investigator has no write path to permissions, policy, autonomy or execution.
- Idempotency: unique incident run, unique transition sequence, leased advancement,
  inherited execution idempotency keys.
- Audit integrity: append-only transitions, dead letters, incident events and the
  Milestone 5/6 audit logs; secrets remain in environment variables (bindings store env
  var names only).

## 10. API endpoints

All under `/api/v1/orchestration`:

| Method | Path | Purpose |
| --- | --- | --- |
| GET, PATCH | `/settings` | Read settings/autonomy/stages; admin updates settings |
| GET | `/runs` | List workflow runs (filters: state, status, incident/service, active) |
| GET | `/runs/{id}` | Run detail with timeline, dead letters, decision, report |
| GET | `/incidents/{incident_id}/workflow` | Workflow run for an incident (or null) |
| POST | `/incidents/{incident_id}/start` | Start a workflow for an incident (operator/admin) |
| POST | `/runs/{id}/advance` | Advance one workflow by one tick now (operator/admin) |
| POST | `/runs/{id}/retry` | Resume a failed/escalated workflow from its dead letter (operator/admin) |
| POST | `/runs/{id}/cancel` | Cancel an active workflow (operator/admin) |
| POST | `/tick` | Run one orchestrator pass now (admin) |
| GET | `/dead-letters` | Open (or all) dead letters |
| GET | `/overview` | Operations Center data |
| GET | `/metrics` | Orchestrator metrics |
| GET | `/health` | Worker and orchestrator health |

## 11. Worker architecture

`OrchestrationScheduler` (`scheduler.py`) is an asyncio task started in the FastAPI
lifespan when `ORCHESTRATION_SCHEDULER_ENABLED=true`, ticking every
`ORCHESTRATION_SCHEDULER_INTERVAL_SECONDS` (default 5, clamped 1–60 in the loop). Each
tick runs in a thread with its own database session, calls `engine.tick(db, worker=...)`
to discover missing runs and advance due runs, records timing and errors in
`runtime.RUNTIME`, and never exits on an exception (rolls back and records the error).
It respects `orchestration_settings.enabled` and `worker_interval_seconds`. Because all
state is persisted and advancement is leased, the worker can be stopped and restarted at
any time; tests drive the same engine with `POST /tick` or `/advance`.

## 12. Operational dashboard

The frontend adds `/operations` ("Operations" in the navigation) and a workflow panel on
the incident detail page:

- **Operations Center** — KPI cards (active workflows, awaiting approval, running
  executions/verification, failed/escalated, open dead letters, automation and failure
  rates, average workflow duration), approval queue, active workflow list with state,
  priority, status and actions (advance, retry, cancel), recently finished workflows,
  recovery verification status, recent orchestration events with timeline, metrics and
  health, dead letters and autonomy settings (editable by admin).
- **Incident workflow panel** — current state, status, autonomy, priority, decision
  reasons, state timeline, retry/cancel/advance controls and the post-incident report.
- Everything is rendered from `/orchestration/overview`, `/runs`, `/metrics` and
  `/health`; no statistics are fabricated in the browser.

## 13. Tests and actual results

Backend (`TEST_DATABASE_URL=... pytest -q`, test database `sentinel_test`):

- `tests/test_orchestration.py` — 20 tests: all five autonomy levels (observe,
  investigate, recommend, approve-to-execute full recovery + report, policy-bounded
  auto-execute for approved low-risk plans, policy/risky approval never bypassed), low
  confidence RCA escalation, approval expiry, verification failure with rollback and
  escalation, rollback failure, policy denial, invalid plan, investigation failure
  retries and operator resume, lease expiry/durability and stage timeout, cancellation,
  duplicate suppression, conflicting remediation deferral, execution concurrency limit,
  and Operations Center API auth/metrics/health/overview plus the failure-isolation test
  (orchestrator errors never create incidents or alerts).
- Full backend suite on the final code: **187 passed** (includes the 20 orchestration
  tests and all Milestones 1–6 tests, no skips).

Frontend (final code):

- `npm run typecheck` — clean.
- `npm run test -- --run` — **35 passed in 5 files** (includes App flow tests covering
  the operations route and execution workspace).
- `npm run build` — succeeded.

Browser (final code): checked at 390 px and 1280 px on the Operations Center, incident
workflow panel and sign-in; no horizontal overflow, clipped or overlapping content.

Live environment: migration `c4e1a7d9b2f0` applied to the local `sentinel` database and
the backend restarted on the Milestone 7 code.

## 14. Performance results

- Full backend suite: 187 tests in about 150 s on this workspace (2 vCPU sandbox,
  PostgreSQL 15 local); `tests/test_orchestration.py` runs 20 end-to-end workflow tests
  in about 28 s including real Milestone 6 execution and verification.
- The scheduler tick is a single small pass over due workflows per interval (default
  5 s); metrics and overview are computed from the persisted ledger with indexed
  queries. No load or long-running soak test was performed; the tests cover bounded
  concurrency through the execution concurrency limit rather than throughput.

## 15. Known limitations

- The scheduler runs in-process inside the API application (same pattern as the
  telemetry collector and simulator); there is no external queue or multi-process
  coordinator. Leases make restarts safe, but horizontal scaling relies on database
  leases rather than leader election.
- Execution runs inline through the Milestone 6 gateway, so long adapter operations
  occupy the workflow tick; the tick clamps intervals and retries.
- Knowledge retrieval failure degrades to evidence-only investigation and is recorded in
  the decision, not surfaced as a separate metric.
- The Operations Center shows up to the configured list limit (25–100); there is no
  pagination or historical charting of metrics over time.
- This workspace had no Docker runtime, so Compose image builds were not run; the
  orchestrator was verified against the local PostgreSQL and backend process.
