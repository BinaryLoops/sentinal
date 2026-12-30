# Milestone 6 — Secure Execution and Recovery Verification

This document is the final report for the execution and recovery subsystem: architecture,
adapters, execution state machine, security controls, test results and limitations. It
matches the code in `backend/app/execution/`, `backend/app/api/v1/execution.py`,
`backend/app/models/execution.py` and `frontend/src/components/ExecutionWorkspace.tsx`.

## 1. Architecture and security boundary

Execution is a separate layer from the AI and planning layers. The LLM never calls an
adapter, never receives a binding endpoint and never controls a step's target.

```
investigation (AI optional, read-only)
        │
remediation planner (Milestone 5, deterministic catalog)
        │
policy engine (deny-first) ──► approval (admin/operator, digest bound)
        │
        ▼
POST /api/v1/execution/runs  ──► Execution gateway
        │  membership, approval status, expiry, digest, fresh policy,
        │  target identity, resource state, idempotency, audit
        ▼
ExecutionRun (persisted: pending → validating → authorized → executing → verifying)
        │
Typed adapter (http_service | docker_engine | simulated fallback)
        │
Independent recovery verification (telemetry, health, alerts, regression)
        │
Rollback contract (predefined, authorized, idempotent, independently verified)
```

| Module | Responsibility |
| --- | --- |
| `app/models/execution.py` | `InfrastructureBinding`, `ExecutionRun`, `ExecutionStep`, `ExecutionLog`, `ExecutionVerification` |
| `app/execution/service.py` | Gateway checks, run creation, staged orchestration, cancellation, lease recovery, timeout handling |
| `app/execution/adapters.py` | Restricted typed adapters, endpoint validation, allowlist enforcement, state/health reads |
| `app/execution/verification.py` | Pre/post state capture, telemetry/alert comparison, regression detection, verdict |
| `app/execution/rollback.py` | Rollback contracts, authorization, idempotent rollback, independent rollback verification |
| `app/execution/common.py` | Audit helper, incident escalation, log helpers, run loading |
| `app/api/v1/execution.py` | Bindings, run creation, runs, logs, audit, cancel, rollback, recovery endpoints |
| `frontend/src/components/ExecutionWorkspace.tsx` | Incident-detail execution workspace (approve/execute, progress, logs, evidence, rollback, audit) |

## 2. Data model

- **`infrastructure_bindings`** — an admin-managed endpoint for one adapter type and
  target (`http_service` or `docker_engine`), with `allowed_operations`, optional
  `token_env` (the environment variable holding a bearer token; tokens are never stored in
  the database), `health_path`/`state_path`, and enabled flag. Unique name per binding.
- **`execution_runs`** — one run per remediation plan (`UNIQUE(plan_id)`), storing the
  plan digest, authorization snapshot, lease owner/expiry, timeout, idempotency key,
  status, rollback status and rollback result.
- **`execution_steps`** — one row per plan action, with typed target, adapter operation,
  parameters, predefined rollback contract, step-level idempotency keys (`exec:…`, `rb:…`),
  attempts, timestamps, result and rollback attempts/result.
- **`execution_logs`** — ordered structured events per run (state transitions, adapter
  calls, verification, rollback).
- **`execution_verifications`** — evidence snapshots and verdicts (`passed`, `failed`,
  `regressed`, `inconclusive`) with pre/post state, collected telemetry and alerts.
- Every state change also writes to the Milestone 5 remediation audit log.

Migration: `backend/alembic/versions/60a68c73f29d_milestone_6_secure_execution_and_.py`.

## 3. Execution gateway

`POST /execution/plans/{plan_id}/execute` (and the equivalent create-run path) rejects a
request unless all of these hold:

1. The actor is an `admin` or `operator` (viewers are refused with 403).
2. The plan exists, is approved and its approval is `approved`, and no run already exists
   for that plan (approval replay is refused; duplicate requests with the same
   idempotency key return the original run; the same key for another plan is a 409).
3. The approval has not expired and the plan digest recorded at approval still equals a
   fresh digest of the plan's actions — a modified plan is rejected with 409.
4. A fresh policy evaluation still allows the plan (policy changes after approval deny
   execution).
5. Target identity matches the binding and the referenced service/incident context is
   current (stale state is rejected).
6. The plan's timeout and a request idempotency key are recorded, and an
   `execution.requested` audit event is written.

Validation re-runs at each stage boundary (`_validate_stage`), so a run that was
authorized but not yet executed is still re-checked against expiry, digest and policy.

## 4. Infrastructure adapters

| Adapter | Operations (allowlisted) | Notes |
| --- | --- | --- |
| `http_service` | `restart`, `health_check`, `apply_config`, `rotate`, `flush_cache`, `scale`, `restore_config` | Typed parameters validated per operation; base URL validated (http/https, no embedded credentials, no query/fragment); redirects disabled; proxies ignored (`trust_env=False`); fixed timeouts |
| `docker_engine` | `restart_container`, `inspect_container`, `health_check` | Docker Engine HTTP API over TCP or `unix://` socket; container name/id restricted to a safe character set; no shell, no arbitrary Docker API paths |
| Simulated fallback | Catalog operations when no binding is configured | Explicitly labelled; never reports verified recovery (verification is `inconclusive`/`failed`, never `passed`) |

There is no shell execution path: each action maps to exactly one allowlisted operation,
and the binding's `allowed_operations` must contain it. A binding may not embed
credentials; a bearer token is read from the named environment variable at call time.
Endpoint schemes, Docker socket paths, container references and binding-to-service
attachment rules are validated on create and update.

### Idempotency and external side effects

- Every execution step and rollback step carries a deterministic idempotency key
  (`exec:…` / `rb:…`), persisted with the step and reused on retry.
- `http_service` sends the key as an `Idempotency-Key` request header and in the JSON
  payload (`idempotency_key`). Duplicate suppression holds only when the target service
  honors the key.
- `docker_engine` records the key in the result and step log, but Docker Engine's
  `/containers/{id}/restart` API has no idempotency-key dedupe; a retried step restarts
  the container again.
- Simulated actions have no external effect.
- Lease fencing guarantees that a stale worker or rollback cannot commit state, but it
  does not make external actions exactly-once. If a lease expires while an adapter call
  is in flight, recovery or a rollback takeover can dispatch the same operation again
  with the same idempotency key. Exactly-once requires adapter- or target-side
  idempotency (an HTTP target honoring `Idempotency-Key`, or an external fencing token).

## 5. Execution state machine

```
PENDING → VALIDATING → AUTHORIZED → EXECUTING → VERIFYING → SUCCEEDED
                 │           │           │           │
                 ▼           ▼           ▼           ▼
              FAILED      FAILED      FAILED     FAILED / REGRESSED
                                                  │
                                                  ▼ (safe contract only)
                                        ROLLING_BACK → ROLLED_BACK / FAILED
```

Additional terminal states: `CANCELLED` and `TIMED_OUT`. Every transition commits at its
stage boundary, so the persisted state survives a worker restart. A run carries a
worker lease (`lease_owner`, `lease_expires_at`) and a fencing counter
(`lease_generation`); `POST /execution/runs/{id}/recover` and
`POST /execution/recover` resume runs with expired leases. Recovery resumes from the
persisted stage and step; steps already succeeded are not re-executed, and a step left
`executing` with an unknown outcome is not blindly retried. Every write path
(authorize, validate, dispatch, verify, cancel, recover, rollback) re-reads the run
under `SELECT … FOR UPDATE` and verifies `lease_owner` and `lease_generation`; claiming
a lease increments the generation, so a stale worker's late result is discarded without
changing run state or writing audit entries.

- **Cancellation** — allowed while pending/validating/authorized/executing/verifying; the
  current step is stopped at the next boundary and remaining steps are marked `skipped`;
  cancelling a finished run is refused except for idempotent repeat of `cancelled`. If
  cancellation is requested while an adapter call is in flight and that call then fails
  or times out, the actual outcome takes precedence: the run ends `failed` or
  `timed_out` (never `cancelled`), the step keeps the adapter error, and the original
  cancellation reason is preserved in `cancel_reason`, as a suffix of `error_message`,
  and in the log, audit and incident metadata. If the in-flight call succeeds, the step
  is recorded as succeeded and remaining steps are skipped.
- **Timeout** — a run-level timeout (5–3600 s, default 300) and per-step timeout mark the
  run `timed_out`, preserve evidence and escalate the incident.
- **Partial execution** — if a step fails, remaining steps are marked `skipped`; the run
  fails, evidence is preserved and the incident is escalated.

## 6. Recovery verification

After all steps execute, `_verify_stage` collects fresh state for every target:

- Adapter state and health check for each bound target.
- New telemetry samples for the affected services since the run started.
- Related alerts (open alerts on the affected services).
- Comparison against the pre-action snapshot: availability, healthy state, and metrics
  (regression metrics such as error/latency/restart/failure/timeout/5xx are checked with
  a 25% tolerance and 0.05 absolute tolerance).

Recovery is declared only when the predefined criteria pass. Otherwise verification is
marked failed/regressed, evidence is preserved in `execution_verifications`, the incident
is escalated with a timeline event, and rollback is recommended when a safe contract is
available. A simulated run can never pass verification.

## 7. Rollback

- Each step's rollback contract is defined in the plan and stored on the step before
  execution starts. Irreversible actions have no automated rollback contract.
- Rollback must be requested by an admin or operator, is refused while the run is active
  or when no contract exists, and is idempotent via `rollback_idempotency_key`.
- The claim re-reads the run under `SELECT … FOR UPDATE`; a concurrent request while a
  rollback lease is live is rejected with 409, and a completed rollback returns the
  existing run. Each step claim re-locks the run and is fenced by the rollback lease
  generation (`lease_owner`, `lease_generation`, `lease_expires_at`, 60 s). A stale
  rollback attempt is discarded before any result or audit write.
- If a rollback worker crashes or its lease expires mid-rollback, a later rollback
  request resumes it: completed steps are reported as idempotent replays and incomplete
  steps are retried with the same `rollback_idempotency_key`.
- Rollback steps run through the same restricted adapters; each rollback attempt is
  logged and audited (`execution.rollback_started`, `execution.rollback_completed` or
  `execution.rollback_failed`). A binding or allowlist error while resolving a rollback
  step is recorded as that step failing (`execution.rollback_step_failed`) and rollback
  continues to verification instead of aborting the request.
- Rollback success is never inferred from the API call: after rollback, the pre-action
  snapshot is compared against a fresh snapshot. If verification fails, the run stays
  `failed`, `rollback_status` is `failed` and the incident is escalated again.

## 8. Safety controls

| Risk | Control |
| --- | --- |
| Concurrent execution | Per-plan row lock (`SELECT … FOR UPDATE`), unique `plan_id` on runs, lease check before each stage |
| Concurrent rollback | Run row lock for the claim, 409 while a rollback lease is live, per-step lease-generation fencing |
| Stale worker or rollback | `lease_generation` rechecked under the row lock before dispatch, verify, cancel, recovery and rollback writes; stale outcomes discarded |
| Cancellation during in-flight failure | Actual failure/timeout outcome wins; cancel reason preserved; a failed action is never reported as cancelled |
| Duplicate external side effects | Idempotency key on each step and rollback call; `http_service` sends `Idempotency-Key`, Docker restart has no dedupe; exactly-once is not guaranteed |
| Duplicate actions | Per-step idempotency keys (`exec:`/`rb:`), persisted attempts, idempotent request key returns existing run |
| Approval replay | A plan can execute at most once; rejected/expired approvals cannot execute |
| Target substitution | Target is bound to a binding; binding type, target kind, service attachment and container reference are validated; digest binds the approved plan |
| Stale resource state | Fresh policy + re-validation at every stage; verification compares to pre-action snapshot |
| Privilege escalation | Role checks at every write endpoint; bindings are admin-only; tokens come from env vars |
| Partial execution | Remaining steps skipped on failure, incident escalated, evidence kept |
| Worker crash | Stage-boundary commits + lease recovery endpoint; unknown outcomes are not retried |
| Network failure | Fixed adapter timeouts, redirects disabled, proxy env ignored, adapter errors recorded on the step |
| Timeout ambiguity | Run and step timeouts produce `timed_out`, never silent success; recovery requires explicit call |

## 9. API surface

Base `/api/v1/execution`; errors use `{"error": {"code", "message", "details"}}`.

| Method | Path | Purpose |
| --- | --- | --- |
| GET, POST | `/bindings` | List or register a typed infrastructure binding (POST admin) |
| PATCH | `/bindings/{id}` | Update a binding (admin) |
| POST | `/plans/{plan_id}/execute` | Create and drive a run for an approved plan (idempotency key supported) |
| GET | `/runs` | List runs (cursor/limit paging) |
| GET | `/incidents/{incident_id}/runs` | Runs for an incident |
| GET | `/runs/{id}` | Run detail with steps, logs, verification and rollback status |
| GET | `/runs/{id}/logs` | Ordered execution log |
| GET | `/runs/{id}/audit` | Audit trail for the run |
| POST | `/runs/{id}/cancel` | Cancel a pending/running run |
| POST | `/runs/{id}/rollback` | Roll back using the predefined contract, independently verified |
| POST | `/runs/{id}/recover`, `/recover` | Resume runs with expired worker leases (admin) |

## 10. Frontend

Incident details include an execution workspace: approved action, execution progress and
current state, target resources, execution logs, verification evidence, rollback status
and audit history. Successful execution and verified recovery are displayed separately
(e.g. `executed` vs `recovery verified`), and an unverified or failed verification is
shown as such.

## 11. Test results

Execution API tests (`backend/tests/test_execution.py`) run against PostgreSQL with
disposable fake HTTP/Docker servers and cover: successful HTTP and Docker execution and
verified recovery; simulated fallback never claiming recovery; adapter failure and step
skip; step timeout; verification failure with escalation and rollback recommendation;
telemetry regression detection; rollback restore and independent verification; rollback
verification failure; rollback rejection while active or unavailable; rejected/expired/
stale/modified plans; approval replay and idempotency (same and different plan);
operation not allowlisted; unsafe binding endpoints; policy change after approval;
cancellation (mid-run and after success); worker crash recovery; concurrent requests
creating exactly one run; audit persistence.

Execution concurrency hardening tests (`backend/tests/test_execution_cancellation.py`,
10 tests) cover: cancellation during authorization and during the transition to verifying
without overwriting state; stale worker results after lease loss are discarded; recovery
takes over expired leases without duplicate step execution; concurrent rollback requests
execute once and reject the duplicate with 409; an expired rollback lease is resumed
without the stale attempt overwriting results or audit; an adapter error during a
pending cancellation ends `failed` with the adapter outcome and cancel reason preserved;
a rollback binding/allowlist error is recorded as a failed step with audit entries
instead of returning an unhandled error or leaving rollback `running`.

Full backend suite: 267 passed in 312.33s with no skipped tests (`pytest -q -ra` against
PostgreSQL, 2026-12-28, including the 10 execution concurrency hardening tests).

## 12. Limitations

- This is a local, self-hosted execution layer, not production-hardened: there is no
  separate worker process or job queue, so execution runs inline in the API request (and
  recovery is explicit via endpoint). A real deployment should move `advance_run` to a
  worker and schedule recovery automatically.
- Adapter coverage is limited to HTTP service operations and Docker Engine; Kubernetes
  and cloud APIs are not implemented.
- The HTTP adapter expects the target service to expose the configured restart/state
  endpoints; it does not implement vendor-specific APIs or authentication other than a
  single bearer token from an environment variable.
- Docker Engine access over TCP/unix socket must be restricted by the deployment (the
  binding only validates URL shape); use a least-privilege Docker socket proxy in
  production.
- Telemetry verification depends on samples already collected by the Prometheus/collector
  pipeline; with no fresh samples the result is inconclusive rather than passing.
- The frontend is a single-user operations console; RBAC covers admin/operator/viewer
  roles but there is no per-target authorization model beyond bindings.
- Do not run destructive tests against real infrastructure; tests use disposable local
  fake servers only.
