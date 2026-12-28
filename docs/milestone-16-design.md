# Milestone 16 — Reliability Engineering, Resilience and Disaster Recovery

Status: **design complete; implementation not started.** This document is Phase 1 of M16.
No M16 application code, migration, API route or frontend page exists yet.

Companion documents:

- [Data model and migration plan](milestone-16-data-model.md)
- [REST API contract](milestone-16-api-spec.md)
- [Implementation roadmap and test strategy](milestone-16-implementation-roadmap.md)

## What it is

Milestone 16 adds a reliability and disaster-recovery layer to SENTINEL:

- a reliability profile and RTO/RPO objective per service;
- structural dependency and failure analysis over the existing digital-twin
  topology (single points of failure, shared dependencies, failure-domain
  concentration, dependency cycles, blast radius and cascading failure);
- backup policies, backup run records, verification evidence and retention
  tracking;
- disaster-recovery plans (strategy, site pair, activation criteria, approval and
  versioning) with readiness gap analysis;
- recovery runbooks expressed as ordered, dependency-aware steps and *guided*
  recovery executions that record who did what and how long it took;
- simulated DR drills that reuse the deterministic twin simulation engine;
- a deterministic, explainable resilience score per service;
- findings, notifications, incident-timeline integration and audit evidence.

It is for SRE leads, operations engineers, incident responders and auditors who
need to answer: what must be back in how long, where can one failure cascade,
are our backups actually verified, can we restore, and did the last drill meet
its objectives.

### Phase 1 boundary

Phase 1 delivers design only. It changes exactly one existing file
(`docs/ENGINEERING_STATUS.md`) and adds the four `docs/milestone-16-*.md`
documents. There are no model, migration, API, worker, permission or UI changes,
and no dependency is added.

## Mission and domain boundaries

M16 serves reliability engineering, resilience and disaster recovery without
turning them into one oversized module. Six bounded areas share a common
foundation (twin topology, findings, resilience score, audit, notifications)
but own separate tables, services and APIs.

| Area | Question it answers | M16 scope | Owns (tables) |
|---|---|---|---|
| Reliability engineering | "What are our objectives and where are the structural weaknesses?" | Profiles, RTO/RPO objectives, dependency and failure analysis, scoring, posture | `service_reliability_profiles`, `service_reliability_profile_versions`, `reliability_analyses`, `reliability_findings`, `resilience_score_snapshots` |
| Runtime resilience | "Which safeguards are missing on the request path, and were recommendations applied?" | Control register for timeouts, retries, backoff/jitter, circuit breakers, bulkheads, rate limits, load shedding, graceful degradation, failover coordination | `service_resilience_controls` |
| Backup and restore | "Is critical data backed up, verified and restorable?" | Backup policies, runs, verifications, retention, restore validations | `backup_policies`, `backup_runs`, `backup_verifications`, `restore_validations` |
| Disaster recovery | "How do we recover a service group at another site, and who approves it?" | DR plans, sites, recovery patterns, versioning, approval, drills | `dr_plans`, `dr_plan_services`, `dr_plan_versions`, `recovery_drills` |
| Recovery orchestration | "What steps do we follow now, in what order, and what is the evidence?" | Recovery plans, ordered steps, guided executions, RTO/RPO measurement | `recovery_plans`, `recovery_steps`, `recovery_executions`, `recovery_step_executions` |
| Resilience testing and intelligence | "How does the system behave under failure, and what does the evidence suggest?" | Governed simulated experiments, RTO/RPO compliance views, evidence listing, advisory insights | `resilience_experiments`, `resilience_experiment_events`, `reliability_insights` (plus derived views) |

Additional bounded concerns:

- **Business continuity** stays deliberately light: `business_function`,
  `business_impact_description`, criticality and accountable owner on the
  service profile, plus RTO/RPO and DR ownership. M16 is not a full
  business-continuity-planning system; it maps technical objectives to business
  functions and keeps ownership visible.
- **Resilience testing and chaos engineering** is a governed testing area
  (drills and `resilience_experiments`). It is simulation only in v1.
- **Resilience intelligence** is an advisory view (`reliability_insights`) that
  reuses the existing AI investigation infrastructure and never owns state.

How the areas relate without collapsing into one module: every area writes
findings into the shared `reliability_findings` record and reads the shared
twin topology, SRE budgets and security audit. A finding carries a `category`
(`availability`, `runtime_resilience`, `dependency`, `backup`, `recovery`,
`dr`, `observability`) and a `source_type`; one dashboard and one lifecycle
serve all areas while each area keeps its own models, service module and API
resources. No area writes another area's tables directly; it calls the owning
service. Scoring reads all areas as inputs but writes only
`resilience_score_snapshots`.

## What SENTINEL does and does not do

| SENTINEL does (M16) | SENTINEL does not do (M16) |
|---|---|
| Track objectives, plans, policies and runbooks | Start, stop, resize or fail over real production infrastructure |
| Compute structural failure analysis and cascade estimates from the twin graph | Claim a simulation is a calibrated physical model |
| Record backup runs, checksums and verification evidence | Store backup payloads or read production databases |
| Run **simulated** failover/restore drills against the twin model | Execute a real database failover or traffic switch |
| Guide a human through an approved recovery runbook and capture evidence | Run recovery steps automatically without an approved M5/M6 remediation execution |
| Score resilience, raise findings and notify | Guarantee regulatory certification |

This boundary is mandatory: production-changing actions stay in the existing
remediation policy and execution gateway (`backend/app/remediation/service.py`,
`backend/app/execution/service.py`) where approval, verification and rollback
already exist. M16 recovery steps may reference an approved remediation action
(`linked_remediation_action_id`) but never execute infrastructure calls itself.

## Goals and non-goals

Goals:

1. Every service has explicit reliability objectives (RTO, RPO, recovery
   pattern, owner) with validation and versioned audit trail.
2. Failure analysis is deterministic, explainable, and states its evidence gaps
   instead of inventing confidence.
3. Backup compliance is computed from recorded runs and verifications, never
   assumed.
4. DR plans are approved and versioned; drills produce measurable RTO/RPO
   outcomes and findings.
5. Recovery execution is guided, ordered, auditable and always linked to the
   incident and command timeline when one exists.
6. A single deterministic resilience score with a documented formula, subscores
   and data-gap reporting.
7. All of the above is tenant-scoped, RBAC-enforced with deny-by-default route
   policy, and recorded in the hash-chained security audit log where
   security-significant.

Non-goals:

- Real infrastructure failover, traffic routing, DNS changes or database
  replication.
- External backup vendors' control planes. Integration is by reference
  (connector connection id, run metadata, webhook evidence), never by embedding
  credentials.
- A physical/calibrated reliability model. The twin simulation remains a
  deterministic sandbox estimate (`docs/milestone-13-design.md`).
- Automatic incident creation from backup failures in v1. Failures raise
  findings and notifications; a responder may link a recovery execution to an
  existing incident. (Auto-escalation would need a new M15 trigger enum value;
  it is listed as a follow-up in the roadmap.)
- SLA contract management, penalty calculation or customer-facing SLA reports.
  M14 covers error budgets; M16 references SLO results but does not duplicate
  them.

## Architecture research findings

### What reliability functionality already exists

| Capability | Evidence in repository |
|---|---|
| Service inventory with tier, environment, owner, monitoring flag | `Service` in `backend/app/models/service.py`; `ServiceDependency` edges |
| Digital-twin topology and graph analytics | `build_twin_graph`, `TwinNode`, `TwinEdge`, `TwinGraph`, `blast_radius`, `critical_paths`, `shared_dependencies`, `failure_domains`, `cascading_failure`, `PROPAGATION_PROBABILITY` in `backend/app/twin/topology.py` |
| Sandbox fault catalogue and simulation | `FAULT_CATALOG`, `FAULT_KINDS`, `WHAT_IF_TEMPLATES` in `backend/app/twin/simulation.py`; twin API `backend/app/api/v1/twin.py` |
| SLOs, error budgets, burn-rate alerts, reliability reports, service risk list | `backend/app/models/slo.py`, `backend/app/sre/engine.py` (`BudgetComputation`, `Counts`), `backend/app/services/sre_service.py`, `backend/app/api/v1/sre.py` |
| Incidents, command roles, shared timeline, postmortems, escalation | M15 `backend/app/models/command.py`, `backend/app/services/command_*.py`, `backend/app/command/escalation.py`, `backend/app/api/v1/command.py` |
| AI investigation with LLM abstraction, deterministic fallback and prompt-injection guard | `AIInvestigator`, `LLMClient`, `resolve_llm_config`, `create_llm_client`, `LLMUnavailable`, `LLMOutputInvalid` in `backend/app/services/ai_investigator.py`; `backend/app/security/prompt_guard.py`; `investigations` in `backend/app/models/intelligence.py` |
| Approval-gated remediation and execution gateway | `backend/app/remediation/service.py` (self-approval denied at line 709), `backend/app/execution/service.py`, `adapters.py` |
| Notifications and connector platform | `backend/app/integrations/platform/notifications.py` (topics `test`, `incident`, `approval`, `escalation`, `recovery`, `summary`), `worker.py` |
| Hash-chained security audit | `SecurityAuditService.record`, `verify_chain` in `backend/app/services/security_audit.py`; `SecurityAuditEvent` |
| Background schedulers | `backend/app/services/sre_scheduler.py`, `command_scheduler.py`, lifespan in `backend/app/main.py` |

### What is missing

- No reliability profile, RTO/RPO objective, recovery pattern or
  business-impact mapping per service.
- No persisted failure-analysis results or findings; twin analytics are
  on-demand reads without a problem lifecycle.
- No runtime-control register (timeouts, retries, circuit breakers, bulkheads,
  rate limits, load shedding, graceful degradation, failover coordination).
- No backup policy, run, verification, retention, restore-validation or backup
  compliance data.
- No DR plan, versioning/approval, drill or readiness-gap model.
- No recovery runbook, guided recovery execution or measured recovery time.
- No resilience score, RTO/RPO compliance view or trend.
- No controlled experiment record with scope, blast-radius limit, abort
  conditions and execution log.
- No reliability insight record.

### What to extend instead of duplicate

- Dependency graph: read `build_twin_graph`; store analysis runs and findings,
  never a second graph.
- Fault simulation: reuse `twin/simulation.py` scenarios and `FAULT_CATALOG`.
- Availability objective: reference `SLO` and `sre_service` budgets; do not copy
  SLO calculations.
- Incident timeline: append through `append_timeline_event` using
  `TimelineEventType.recovery`; no parallel timeline.
- Audit: call `SecurityAuditService`; no second audit chain.
- Notifications: existing `recovery` topic, retries and dedupe.
- AI: reuse `AIInvestigator`/`LLMClient`, config resolution and `prompt_guard`;
  no new provider integration.
- Approvals: mirror `remediation/service.py:709`.
- Scheduling: mirror `sre_scheduler.py` / `command_scheduler.py`.

### Existing APIs, services and models M16 integrates with

`build_twin_graph`, `blast_radius`, `cascading_failure`, `failure_domains`,
`shared_dependencies`, `critical_paths` (`twin/topology.py`); `FAULT_CATALOG`,
`FAULT_KINDS` (`twin/simulation.py`); `SREService` (`services/sre_service.py`);
`Incident`, `IncidentService`; `append_timeline_event` (`services/command_common.py`);
`SecurityAuditService`; notification enqueue (`integrations/platform/notifications.py`);
`resolve_llm_config`, `create_llm_client`, `build_prompt` (`services/ai_investigator.py`);
`prompt_guard`; models `Service`, `ServiceDependency`, `TwinResource`,
`TwinDependency`, `SLO`, `Incident`, `CommunicationTemplate`,
`RemediationAction`, `IntegrationConnection`, `User`; `Permission`,
`route_policy`, `enforcement.py`; `Page`; `AppError` hierarchy.

### Architectural limitations that could prevent reliable recovery

- Schedulers are in-process and single-worker; multiple workers would duplicate
  ticks. Mitigation: idempotent materialisation via unique constraints,
  conditional updates and notification dedupe keys, matching existing
  limitations.
- Notification delivery is asynchronous and may fail; a failed notification
  never rolls back the domain transaction (the finding remains the record).
- The twin simulation is deterministic and does not model physical replication
  promotion or network routing; simulated recovery times are returned with
  `simulated: true` and `simulation_fidelity: "sandbox"`.
- No connector currently exposes backup execution, runtime configuration or
  fault-injection capabilities; the design does not pretend these exist. If
  added later they must pass through the execution gateway with approval.
- SENTINEL cannot verify that a human actually restored an isolated copy or
  changed external configuration; such evidence is recorded as attestation with
  actor and timestamp and labelled `operator_reported`.
- SENTINEL itself runs on one PostgreSQL database in `docker-compose.yml`;
  backing it up is an operational deployment concern. M16 can register a policy
  for it but does not create backups.

## Repository evidence: what M16 builds on

| Existing capability | Location | Reused as |
|---|---|---|
| Service inventory (tier, environment, owner, monitoring) | `backend/app/models/service.py` (`Service`), `service_dependencies` via `ServiceDependency` | Anchor for reliability profiles and scoring; existing tier feeds criticality defaults |
| Digital twin topology: nodes, edges, failure domains, impact scores, critical paths, shared dependencies, `PROPAGATION_PROBABILITY`, `cascading_failure`, `blast_radius`, `failure_domains` | `backend/app/twin/topology.py` | Dependency and failure analysis reads `build_twin_graph(db)`; **no second dependency graph is stored** |
| Sandbox fault simulation and `FAULT_CATALOG` (e.g. `dependency_failure` scenarios) | `backend/app/twin/simulation.py` | Scenario engine for simulated DR drills |
| SLOs, error budgets, burn-rate alerts, reliability reports, service risk list | `backend/app/models/slo.py`, `backend/app/sre/engine.py`, `backend/app/services/sre_service.py`, `backend/app/api/v1/sre.py` | Availability subscore input and availability objective reference (`SLO`) |
| Incident lifecycle and incident events | `backend/app/models/incident.py`, `backend/app/services/incident_service.py` | Optional link from recovery executions and drills to an incident |
| Command Center timeline and postmortem action items | `backend/app/models/command.py` (`IncidentTimelineEvent`, `IncidentCommandAssignment`), `backend/app/services/command_common.py`, `TimelineEventType.recovery`, `TimelineVisibility` | Incident-linked recovery events append to the command timeline with the existing `recovery` event type |
| Remediation policies and approval (requester cannot approve own plan) | `backend/app/models/remediation.py`, `backend/app/remediation/service.py:709` | Same separation-of-duties principle for DR plan approval and backup verification |
| Execution gateway, adapters, verification, rollback | `backend/app/execution/service.py`, `adapters.py` | Out of scope for M16 calls; referenced for future automated steps |
| Integration platform: connectors, webhook/event delivery, notification topics `test/incident/approval/escalation/recovery/summary`, retries with backoff, idempotency/dedupe keys | `backend/app/integrations/platform/notifications.py`, `worker.py`, `ticketing.py`, `backend/app/models/integrations_platform.py` | Failure notifications (topic `recovery`) and non-secret evidence sync references |
| RBAC permission enum, role matrix, deny-by-default route policy, enforcement | `backend/app/security/permissions.py`, `route_policy.py`, `enforcement.py` | New `reliability:*` permissions registered for every endpoint |
| Hash-chained, HMAC-signed security audit | `backend/app/services/security_audit.py` (`SecurityAuditService.record`, `verify_chain`), `models/security.py` (`SecurityAuditEvent`) | Audit of approvals, plan changes, drills, verification overrides |
| Tenant scoping and mixins | `backend/app/core/tenancy.py`, `backend/app/db/base.py` (`UUIDPrimaryKeyMixin`, `TenantScopedMixin`, `TimestampMixin`) | Every new table is tenant-scoped |
| Background scheduler pattern (async loop, enabled flag, interval) | `backend/app/services/sre_scheduler.py`, `command_scheduler.py`, lifespan in `backend/app/main.py`, `core/config.py` (`sre_scheduler_*`, `command_scheduler_*`) | New `reliability_scheduler` |
| Pagination/error envelope | `backend/app/schemas/common.py` (`Page`), `backend/app/core/exceptions.py` (`AppError` → `{"error": {code, message, details}}`) | All list and error responses |
| Frontend conventions | `frontend/src/App.tsx`, `components/AppShell.tsx` (`NAV_ITEMS`), `api/endpoints.ts`, `api/types.ts`, `pages/SREPage.tsx`, `pages/CommandCenterPage.tsx`, `components/ui.tsx` | New Reliability pages, API client and types |
| Latest migration head | `backend/alembic/versions/fa34b07874e6_milestone_15_incident_command_center.py` | M16 migration chains from `fa34b07874e6` |

## Design constraints and assumed architecture decisions

Decisions owned by this design (change requires a design revision):

1. **New package `backend/app/reliability/`** holds pure deterministic
   functions (no database, no clock, no I/O), mirroring `app/sre/engine.py`,
   `app/command/escalation.py` and `app/twin/topology.py`.
2. **No duplicate dependency graph.** Dependency analysis reads the twin graph;
   M16 stores analysis results and findings, not a second topology.
3. **Simulated drills only.** Drill outcomes are labelled simulated wherever
   returned. Nothing in M16 calls an infrastructure adapter.
4. **Backup data is evidence, not payload.** Artifact URIs are opaque,
   non-secret locators; connector credentials stay in the integration platform
   secret boundary. Validation rejects URI userinfo.
5. **Score method is versioned and fixed.** `resilience-v1` weights live in code
   (`app/reliability/constants.py`) and are recorded on every snapshot. Changing
   weights requires a new method version.
6. **Findings are deduplicated by fingerprint.** A recurring finding reopens the
   existing row and increments `occurrence_count` rather than creating
   duplicates.
7. **Approval separation of duties** follows `remediation/service.py:709`:
   - a DR plan author cannot approve that plan;
   - the actor who recorded a backup run cannot be the sole attestor that its
     verification passed.
8. **Incident integration uses existing enum values.** Timeline entries use
   `TimelineEventType.recovery` (no `ALTER TYPE` for a new event type).
9. **No DDL outside the single Alembic migration**, no data backfill needed:
   all tables are new.
10. **No new dependency.** Bespoke DAG/cron/IANA-timezone validation is done in
    the pure engine (`zoneinfo` is standard library). Cron parsing is a small
    validated 5-field parser rather than adding a library, or reuse an existing
    dependency if one is already in `backend/pyproject.toml` at implementation
    time — verify first.

## Architecture

```mermaid
flowchart TB
    subgraph Client["Frontend (React + Vite)"]
        UI["Reliability pages<br/>10 pages under /reliability"]
        API_CLIENT["reliabilityApi in api/endpoints.ts<br/>types in api/types.ts"]
        UI --> API_CLIENT
    end

    subgraph Monolith["Backend modular monolith (FastAPI)"]
        ROUTER["api/v1/reliability.py<br/>prefix /reliability<br/>route_policy + RBAC"]
        SVC["Services<br/>reliability_service, backup_service<br/>dr_service, recovery_service<br/>reliability_insights_service"]
        ENGINE["app/reliability/<br/>pure deterministic engine<br/>dependency_analysis, controls, rto_rpo,<br/>backup_checks, scoring, recovery_steps,<br/>experiments, insights templates"]
        SCHED["reliability_scheduler<br/>(lifespan background loop)"]
        SERIALIZERS["reliability_serializers"]
        API_CLIENT --> ROUTER
        ROUTER --> SVC
        SVC --> ENGINE
        SVC --> SERIALIZERS
        SCHED --> SVC
    end

    subgraph Reuse["Existing modules reused in-process"]
        TWIN["twin/topology.py<br/>build_twin_graph, failure_domains,<br/>critical_paths, shared_dependencies,<br/>cascading_failure, blast_radius"]
        SIM["twin/simulation.py<br/>FAULT_CATALOG, FAULT_KINDS"]
        SRE["sre_service.py<br/>SLO budgets and status"]
        COMMAND["command_common.py<br/>append_timeline_event"]
        AUDIT["security_audit.py<br/>SecurityAuditService.record"]
        NOTIFY["integrations/platform/notifications.py<br/>topic recovery"]
        AI["ai_investigator.py + prompt_guard.py<br/>LLMClient, deterministic fallback"]
        EXEC["execution gateway (not called by M16)<br/>reference only via linked remediation"]
    end

    ENGINE --> TWIN
    ENGINE --> SIM
    SVC --> SRE
    SVC --> COMMAND
    SVC --> AUDIT
    SVC --> NOTIFY
    SVC -. "advisory only" .-> AI
    SVC -. "reference id only" .-> EXEC

    subgraph Data["PostgreSQL (all tables tenant-scoped, 21 tables)"]
        REL["Reliability<br/>service_reliability_profiles, profile_versions<br/>service_resilience_controls<br/>reliability_analyses, reliability_findings<br/>resilience_score_snapshots"]
        BAK["Backups<br/>backup_policies, backup_runs<br/>backup_verifications, restore_validations"]
        DR["Disaster recovery<br/>dr_plans, dr_plan_services, dr_plan_versions<br/>recovery_drills"]
        REC["Recovery<br/>recovery_plans, recovery_steps<br/>recovery_executions, recovery_step_executions"]
        TST["Testing and insights<br/>resilience_experiments, resilience_experiment_events<br/>reliability_insights"]
    end

    SVC --> Data
```

### Layering rules

- `api/v1/reliability.py` validates input with Pydantic schemas, resolves the
  current tenant user (`CurrentUser`, `DbSession`), calls one service method and
  serializes. It contains no business rules, like `api/v1/sre.py`.
- Services own transactions, tenancy, state machines, idempotency and audit
  calls. Each service method is one unit of work.
- `app/reliability/` functions accept plain data and an explicit `now`; they are
  unit-testable without PostgreSQL, like `app/sre/engine.py` and
  `app/command/escalation.py`.
- Serializers are pure functions producing response shapes from ORM rows, like
  `services/command_serializers.py`.

## Module design

### A. Reliability posture and service resilience

**Purpose.** One place that states what "recovered" means for each service and
shows whether the service is on track.

**Entities.** `service_reliability_profiles` (one per service per
organisation), `service_reliability_profile_versions`,
`resilience_score_snapshots`, and reliability findings produced by posture
analysis. Full columns are in
[milestone-16-data-model.md](milestone-16-data-model.md).

Profile fields: RTO minutes, RPO minutes, recovery pattern, business criticality
(default from service tier), owner, notes, optional availability SLO reference
(`SLO.id`, validated same organisation and same service), version and change
history summary.

**Rules.**

- One profile per `(organization_id, service_id)`; creating a second returns
  `409 conflict`.
- `rto_minutes >= 1`, `rpo_minutes >= 0`. RPO greater than RTO is allowed and
  reported as a low-severity `rpo_exceeds_rto` finding, not rejected: it is a
  valid but inconsistent configuration for most services.
- Profile version increments on each accepted update. Each version is stored
  as an immutable snapshot in `service_reliability_profile_versions`, mirroring
  `slo_versions`.
- Deleting a service with a profile follows the existing `Service` delete
  behaviour; the profile uses `ON DELETE CASCADE` on `service_id` so the
  inventory remains the source of truth.

**Posture overview** (per organisation): count of services with/without
profiles, services missing RTO/RPO, services whose latest score is below
threshold, open findings by severity/category, backup compliance gaps, upcoming
or overdue drills and plan reviews, latest verification status. It is computed
on request from current rows and cached only in the response, not stored.

**Trade-off.** Tier defaults vs explicit profile: profiles start unattached;
creating one pre-fills RTO/RPO suggestions by tier and marks them
`is_tier_default = true` until a human confirms. The UI shows "suggested" values
to avoid false confidence in numbers nobody chose.

### B. Dependency and failure analysis

**Purpose.** Answer what breaks when a dependency fails and which services are
exposed, using the topology the platform already maintains.

**Pure engine — `backend/app/reliability/dependency_analysis.py`.** All functions
take `TwinGraph` (from `build_twin_graph`) and return plain dicts with explicit
evidence and assumptions.

| Analysis | Definition | Reuses |
|---|---|---|
| Single point of failure (SPOF) | A node whose removal disconnects at least one critical service from all of its remaining dependency paths, or a data-store node with fewer than 2 replicas serving a critical service | Graph traversal; `TwinNode.kind`, `attributes.replicas`, `criticality_score` |
| Dominator set | For a critical service, nodes that appear on every dependency path from the service; candidates for SPOF review | New deterministic algorithm (iterative dominators or bounded path enumeration for graphs up to 2,000 nodes) |
| Alternate paths | Number of node-disjoint dependency paths between a service and its failure-critical dependencies (Menger's theorem via repeated BFS residual steps) | Graph traversal |
| Shared dependency | A node depended on by two or more critical services | `shared_dependencies(graph)` in `twin/topology.py` |
| Failure-domain concentration | A named failure domain holding two or more critical services or resources with no cross-domain redundancy evidence | `failure_domains(graph)` |
| Dependency cycle | Strongly connected component with more than one node or a self-loop | New Tarjan SCC implementation |
| Blast radius | Already computed elsewhere; exposed through M16 for a service or node with impact score and affected services | `blast_radius(graph, start)` |
| Cascading failure chains | Ordered failure propagation with probability and affected nodes | `cascading_failure(graph, start, max_depth=8)` and `PROPAGATION_PROBABILITY` |
| Propagation paths | Bounded enumeration of simple paths up to depth 6 with product probability, capped at 50 paths, deterministic ordering by probability then node id | Graph traversal |

**Evidence-first rule.** Missing metadata (no `replicas` attribute, no
`failure_domain`, no dependency `attributes`) never yields a hard "SPOF"
assertion. Those nodes produce an `evidence_gap` finding (category
`observability`, severity `low`) naming the missing attribute. Only evidence
present in the twin graph can produce `critical`/`high` findings.

**Severity mapping** (fixed in `app/reliability/constants.py`):

| Condition | Finding type | Severity |
|---|---|---|
| Critical service has a SPOF with no alternate path | `single_point_of_failure` | `critical` |
| High-tier service has a SPOF | `single_point_of_failure` | `high` |
| Data store with replicas < 2 backing a critical service | `unreplicated_data_store` | `critical` |
| Shared dependency between >= 2 critical services | `shared_dependency` | `high` |
| Failure domain holds >= 2 critical services without cross-domain evidence | `failure_domain_concentration` | `high` |
| Dependency cycle containing a critical service | `dependency_cycle` | `medium` |
| Unmonitored dependency / missing metadata | `evidence_gap` | `low` |

**Run tracking.** Every on-demand or scheduled analysis writes a
`reliability_analyses` row with `engine_version`, `inputs_fingerprint` (SHA-256
of the canonical graph projection: nodes with kind, tier, failure_domain,
attributes; edges with type and propagation probability), status and result
summary. Findings are upserted by `(organization_id, fingerprint)`:
`fingerprint = sha256(finding_type + "|" + target_type + "|" + target_ref)`. On
recurrence: `last_seen_at = now`, `occurrence_count += 1`; if the finding was
`resolved`, it reopens to `open`. A run that no longer reproduces a finding
marked `open` does not auto-resolve it — auto-resolution requires a manual
resolve or an explicit `resolve_missing=true` option, because a topology edit
that removes a resource is not proof the risk is gone. The run returns
`stale_candidates` instead.

**Trade-off.** Full dominator computation on large graphs is expensive; the
engine caps at 2,000 nodes / 10,000 edges and rejects larger graphs with a
clear `422 graph_too_large` error rather than timing out. Twin graphs in the
repository are small by design (sandbox fixtures), so this is a guard, not a
roadblock.

### C. Runtime resilience controls

**Purpose.** Record which runtime safeguards a service is expected to have,
detect gaps from evidence and recommend configuration changes without ever
claiming to enforce them. Module labels in this document follow the request
(A–I); this is request module C.

**Control types** (`ResilienceControlType`): `timeout`, `retry_policy`,
`exponential_backoff_jitter`, `circuit_breaker`, `bulkhead`, `rate_limit`,
`load_shedding`, `graceful_degradation`, `failover_coordination`.

**Entity.** `service_resilience_controls`, one row per
`(service, control_type, target_ref)`. `target_ref` names the dependency, call
path or endpoint in scope (empty string for service-wide controls).

**Three separated levels** (each surfaced as its own field in the API and UI):

1. **Detect.** `assessment_status` is `unknown`, `gap`, `compliant` or
   `not_applicable`, derived from `observed_value` plus `observation_source`
   (`manual_attestation`, `connector_evidence`, `telemetry_evidence`,
   `unknown`) and `evidence`. Missing evidence yields `unknown`, never
   `compliant`. A critical/high-tier service with a `gap` raises a
   `resilience_control_gap` finding (severity follows tier); an unassessed
   control on a critical/high-tier service raises `resilience_control_unknown`
   (`low`). Assessment for scoring and findings is deterministic
   (`app/reliability/controls.py`).
2. **Recommend.** `recommendation` (human-readable) and `recommended_config`
   (structured, e.g. `{"timeout_ms": 2000, "retry_max_attempts": 3,
   "backoff_base_ms": 200, "jitter": "full"}`) are produced by fixed templates
   and can be refined by an advisory insight. Recommendations are always
   returned with `applied: false` until a human records otherwise.
3. **Apply.** SENTINEL never changes external configuration. A user with
   `reliability:manage` may mark `recommendation_applied = true` with
   `applied_evidence` (external change record) and `applied_at`; the actor and
   time are stored and audited. A later observation may still show a `gap`,
   in which case the UI displays both facts ("marked applied" and "current
   evidence shows a gap").
   No connector capability exists today for reading or changing runtime
   configuration; that is an explicit assumption, and the API returns
   `observation_source: "unknown"` unless a human or future connector supplies
   evidence.

Finding type `resilience_control_unknown` is manual-eligible for closing with a
`not_applicable` justification. Runtime-control gaps feed the
`runtime_resilience_controls` subscore in the resilience score.

### F. Disaster recovery planning

**Purpose.** Define, approve, version and test how a service group recovers at
a secondary site or from backup.

**Recovery patterns.** Stored as an enum on the DR plan and profile; trade-offs
below are surfaced in the UI help text so the choice is informed.

| Pattern | Typical RTO | Typical RPO | Cost | Complexity | Required integrations / evidence |
|---|---|---|---|---|---|
| Backup and restore | Hours to days | Backup interval (minutes to hours) | Lowest | Low | Backup policy with verified runs, restore test drill, runbook |
| Pilot light | Tens of minutes | Minutes | Low | Medium | Data/config replication evidence, minimal standby environment, runbook to scale up |
| Warm standby | Minutes | Seconds to minutes | Medium | Medium-high | Scaled-down replica health checks, traffic-switch runbook, drill results |
| Hot standby | Seconds to minutes | Near zero | High | High | Full-size standby, replication lag telemetry, automated failover controller reference |
| Active-active | Seconds | Zero or near zero | Highest | Highest | Multi-region traffic routing and data consistency design, continuous synthetic checks |

M16 never performs the traffic switch or promotion. It records the design,
checks whether required evidence exists, and measures drills.

**Entities.** `dr_plans`, `dr_plan_services`, `dr_plan_versions`,
`recovery_drills`.

**Plan lifecycle.** `draft → in_review → approved → retired`. Only an
`approved` plan can be referenced by a planned recovery execution or a drill
that claims objective evaluation. Approving creates a `dr_plan_versions` row
containing the canonical JSON snapshot of the plan, its services and its
recovery steps. Any edit to an approved plan creates a new draft revision
(`version + 1`) and leaves the approved version immutable until re-approved;
`dr_plan_versions` is the auditable record. The approver cannot be the author
(separation of duties; requires `reliability:approve`).

**Readiness gap analysis** (pure engine `dr_gap_analysis`): for each approved
plan compare declared RTO/RPO against service profile objectives and latest
drill outcomes, and check for:
- plan services without a reliability profile;
- services in the plan with no backup policy (when pattern is
  `backup_restore`, and any data-store dependency without backup evidence);
- plan without recovery steps;
- drill overdue relative to cadence (default 90 days, configurable per plan);
- last drill failed or did not meet objectives;
- RTO/RPO mismatch between plan and service profiles.

Gaps become `reliability_findings` with `source_type = dr_plan` (or `drill`).
Readiness level is one of `ready`, `ready_with_gaps`, `not_ready`, computed
deterministically from gap severities.

**Drills.** `recovery_drills` records a drill of type `tabletop`,
`failover_simulation`, `restore_verification` or `backup_verification`.
`failover_simulation` takes a scenario: target twin node id or service id,
fault kind from `FAULT_CATALOG` in `twin/simulation.py` (for example
`dependency_failure`), and optional failure-domain override. The engine runs the
existing simulation, extracts the simulated recovery time (time until the
affected critical services return to healthy in simulation ticks) and compares
it with the plan/services RTO. Every simulated result is returned with
`"simulated": true` and a disclaimer string.

For `restore_verification`, the drill references a `restore_validations` row:
the operator records a real restore into an isolated environment, start/end
timestamps, the backup's consistent point timestamp, and observed checks. RTO
coming from an isolated restore is evidence from the operator, not measured by
SENTINEL; the response states `measured_by: "operator_reported"`.

**Ownership and status.** Each plan has an accountable owner (text field,
matching the existing `Service.owner` convention), a lifecycle status
(`draft`, `in_review`, `approved`, `retired`), version, approval actor/timestamp
and `review_due_at` (default 180 days after approval). `last_drill_at` refreshes
when a drill completes. `retired` plans remain readable for history and cannot
start new executions.

**Plan contents.** Sites (`primary_site`, `recovery_site`), recovery pattern,
RTO/RPO, activation criteria, runbook summary, covered services
(`dr_plan_services`), external dependencies (names and kinds only, never
credentials), and a link to an operational recovery plan
(`recovery_plans.dr_plan_id`) when one exists.

**Recovery sequencing and dependencies.** The plan lists covered services and
external dependencies; the operational order lives in the linked
`recovery_plans` step DAG (for example: stop writes → promote/recover data →
start dependent services in tier order → verify health → restore traffic as a
human step). The DR plan readiness view warns when a covered service has
critical dependencies outside the plan's service set.

**Evidence.** Approval snapshots are immutable (`dr_plan_versions`); drill
outcomes, restore validations and findings form the evidence trail; security
audit records submit/approve/retire actions. Evidence export is through
`GET /reliability/evidence`.

**Trade-off.** Allowing drills without an approved plan helps early adoption
but weakens objective evaluation; decision: drills may reference a draft plan
for tabletop use, but readiness scoring counts only drills linked to an approved
plan, and the response marks others `counts_toward_readiness: false`.

### D. Backup management and verification

**Purpose.** Know which critical data has a backup policy, whether backups ran,
whether their integrity was verified, and whether retention/RPO are met.

**Entities.** `backup_policies`, `backup_runs`, `backup_verifications`,
`restore_validations`.

**Scheduling model.** SENTINEL does not run backups itself. A policy declares a
schedule (validated 5-field cron plus IANA timezone) and the compliance rule.
`reliability_scheduler` wakes periodically, materialises due `backup_runs` rows
in state `scheduled` (idempotently — unique `(policy_id, scheduled_for)`), and
marks runs `missed` when `scheduled_for + grace_minutes < now` and no start was
recorded. Runs are recorded as `succeeded`/`failed` either manually or by a
connector sync through the integration platform. Optional future connector
capability (`run_backup`) is out of scope for v1; no connector currently
declares it, so the API does not pretend to trigger backups.

**Verification rules.**

- A verification attaches to a `backup_run`. Types: `checksum`,
  `encryption_attestation`, `metadata_check`, `restore_sample`.
- `checksum`: passes only when `checksum_observed` equals the run's recorded
  `checksum_sha256` (case-insensitive hex, 64 chars). A mismatch fails the
  verification.
- Any other type requires a structured `details` payload with the check name
  and outcome (`passed`/`failed`), actor and timestamp; an `inconclusive`
  verdict is allowed and is treated as `pending` for compliance.
- Separation of duties: the user who recorded (created or completed) the backup
  run cannot record a passing verification for it unless they hold
  `reliability:approve`; the attempt returns `403 forbidden` with a clear
  message.
- After verification, `backup_runs.verification_state` is updated to `passed`,
  `failed` or `inconclusive`. Verification is append-only; corrections add a new
  row.
- Verification deadline: `verification_due_at = scripted completion time +
  policy.verification_max_age_minutes`; overdue pending verifications raise a
  `verification_overdue` finding.

**Compliance calculations (`backup_checks.py`, pure):**

- **RPO gap**: for a policy with `rpo_minutes`, let `t1 < t2 < ...` be the
  completion times of successful runs and `now`. `max_gap = max(t[i+1] -
  t[i])` and `current_gap = now - t[last]`. Compliant when `max_gap <=
  rpo_minutes` and `current_gap <= rpo_minutes`. The scheduler checks current
  gaps; reports compute the window max.
- **Retention**: `retention_expires_at = completed_at + retention_days`; the
  `keep_minimum_count` newest successful runs are never marked expired even if
  older than `retention_days`. Expiry marks the row `expired`; it never deletes
  external artifacts.
- **Coverage**: a data-store twin resource `kind` in the
  database/storage categories serving a critical service is covered when an
  active policy references it (by `twin_resource_id`) or its service. Uncovered
  coverage is a `backup_coverage_gap` finding.
- **Success ratio**: successful / expected runs in the reporting window.

**Restore validation.** `restore_validations` records a restore test:
reference to a successful backup run, isolated target description (free text; no
credentials), timestamps, restored consistent point, verification checklist
(rows/collections matched, integrity check, application smoke check), and
outcome. It can be attached to a `recovery_drill` (type
`restore_verification`). RTO/RPO achieved are derived in `rto_rpo.py` from the
timestamps, not typed in by the user.

### E. Recovery orchestration

**Purpose.** Turn an approved DR plan into an ordered, dependency-aware
runbook that a responder follows and the platform records.

**Entities.** `recovery_plans`, `recovery_steps`, `recovery_executions`,
`recovery_step_executions`.

**Runbook model.** Steps have `step_order`, optional `depends_on` (list of step
ids that must complete first), `step_type` in
`manual_action | verification | communication | approval_gate | wait_condition | remediation_reference | evidence_capture`,
`expected_duration_minutes`, `assignee_role`, `required_permission`,
`is_automated` (always `false` in v1; schema rejects `true` with
`422 manual_only_v1`), `validation_criteria`, and optional
`linked_remediation_action_id` (must reference an existing remediation action
in the same organisation; it is shown to the responder with a link, never
executed by M16).

The engine (`recovery_steps.py`) validates the graph: no cycles, all
dependencies exist in the same plan, unique order values. Planned RTO estimate
= longest path through the step DAG using `expected_duration_minutes`
(topo-sort longest-path algorithm). Planned RPO = the plan's declared RPO;
if any `evidence_capture` step is flagged `captures_data_point`, the estimate
notes the presumed data point.

**Execution state machine.** See [data model — state machines](milestone-16-data-model.md#state-machines).
Transitions are validated in the service and applied under a row lock
(`SELECT ... FOR UPDATE`) on the execution so concurrent step completions cannot
double-advance. Idempotency keys are required for `start`, `complete-step`,
`abort` (header `Idempotency-Key`, optional body fallback, same pattern as
M15 command mutations); a replay returns the original result without a second
transition.

**Step readiness.** A step is `ready` when all `depends_on` steps are
`completed` or `skipped`, and the execution is `in_progress`. Completing a step
records outcome, notes, evidence and actor; failure marks the step `failed` and
the execution `failed` unless the plan step is optional
(`is_optional = true`, in which case the execution continues and a finding is
recorded). Pause and abort are allowed from `in_progress`; resume returns to
`in_progress`. `awaiting_approval` applies when a recovery execution is started
against a production incident and the caller lacks `reliability:approve`: it must
be approved by a different user holding `reliability:approve` (requester cannot
approve own execution, same rule as remediation).

**Incident and command integration.**

- Starting, pausing, resuming, completing and aborting an execution linked to
  an `incident_id` appends an `IncidentTimelineEvent` through
  `append_timeline_event` (`backend/app/services/command_common.py`) with
  `event_type=TimelineEventType.recovery`, visibility `internal` unless the
  caller explicitly chooses `responders`, and metadata containing execution id,
  step name and outcome. Duplicate-race handling in `append_timeline_event` is
  reused.
- If the incident has a command assignment for recovery/ops (`IncidentCommander`
  / lead roles from M15), the notification targets that role; otherwise it uses
  the existing notification recipient rules with topic `recovery`.
- Completed executions with failed steps create `recovery_step_failed`
  findings with the step evidence. Postmortems remain M15's
  `command_postmortem_service.py`; M16 does not duplicate them.

**What "fail over production services" means here.** The `guided_manual` mode
requires an approved DR plan and renders steps that tell a human what to do;
each step completion requires a note (and evidence for `verification` and
`evidence_capture` steps). No API in M16 connects to a production host, database
or load balancer. Automated failover remains a future milestone and must use
the M6 execution gateway with its adapters, approval and rollback.

### Resilience scoring (supports request modules A and G)

**Purpose.** One comparable 0–100 score per service with visible reasoning.
It is an aggregate heuristic, not a measurement of achieved recovery.

**Method `resilience-v1`** (`app/reliability/scoring.py`, pure):

| Component | Weight | Inputs | Scoring rule |
|---|---|---|---|
| Availability | 20 | M14 SLO status for the service's linked/active SLOs, latest budget snapshot and burn alerts | 20 if SLO healthy with >= 50% budget; linear scaling down to 0 at exhausted; no SLO = 0 and listed as a data gap |
| Redundancy | 20 | Open reliability findings of categories `availability`/`dependency` (SPOF, unreplicated data store, failure-domain concentration, shared dependency) | starts at 20; critical finding −20, high −10, medium −4, low −1, floored at 0 |
| Backup coverage | 20 | Active policies for the service's data stores, success ratio in last 30 days, verification state of latest successful run | coverage 50% of 20, success ratio 30% of 20, latest run verified 20% of 20 |
| Recovery readiness | 15 | Approved DR plan, drill within cadence with objective met, restore validation passed | approved plan 5, drill met objective within cadence 7, latest restore validation passed 3; otherwise proportional or 0 |
| Dependency resilience | 10 | Share of critical dependency nodes that either have >= 2 replicas, a healthy redundant path, or a documented recovery step | linear share of 10 |
| Runtime resilience controls | 10 | Open `resilience_control_gap` and `resilience_control_unknown` findings for the service | starts at 10; critical −10, high −6, medium −3, low −1, floored at 0 |
| Observability | 5 | Service monitoring enabled, telemetry target present and healthy, reliability profile exists | 2 + 2 + 1 |

Total weight: 100. Grade: A >= 85, B >= 70, C >= 55, D >= 40, F < 40. Scores
are integers (`round`) and each snapshot stores `subscores`, `weights`,
`method_version`, `inputs` (ids and values used), and `data_gaps` (list of
missing inputs). If total weight of missing inputs > 30, `confidence = "low"`;
otherwise `"normal"`. The formula is labelled as an estimate in the API
(`"estimate": true`) and UI; it is not a prediction of future availability.

Snapshots are written when scoring runs on demand, when the scheduler recomputes
daily, and after significant events (drill completion, backup verification,
analysis completion) if the service is in scope, throttled to at most one
snapshot per service per hour unless forced.

**Reliability reports**: `GET /reliability/reports/posture` returns an
organisation-level posture summary as JSON; PDF export is out of scope. M14's
`reliability_reports` handles SLO reports and is not duplicated.

### G. RTO and RPO management

**Purpose.** Keep configured targets and measured performance separate, and
show the gap and trend for every service.

**Targets.** Each service profile holds `rto_minutes`, `rpo_minutes`,
`criticality`, `business_function`, `business_impact_description` and
`is_tier_default`. Objectives are business-impact aware through criticality and
business context; a profile created from tier defaults stays flagged
`is_tier_default: true` until a human confirms it. Validation: `rto_minutes >= 1`,
`rpo_minutes >= 0`; `rpo_minutes > rto_minutes` is allowed and raises a
low-severity `rpo_exceeds_rto` finding. Objectives are editable by
`reliability:manage`; each change is versioned and audited.

**Measurements.** Achieved RTO and RPO come only from completed evidence:

1. latest completed drill with a non-null achieved RTO/RPO (simulation drills
   are labelled `measured_by: "simulation"`, restore and tabletop drills
   `operator_reported`);
2. otherwise the latest completed restore validation;
3. otherwise the latest completed recovery execution.

Precedence is fixed and returned as `measurement_source` with its id and
timestamp, so the reader knows what produced the number.

**Compliance** (computed, never stored; `app/reliability/rto_rpo.py`):

- `compliance = "unknown"` when no measurement exists for a dimension (target
  alone is never reported as compliant);
- `"met"` when `achieved <= target`;
- `"missed"` when `achieved > target` and raises or refreshes an
  `rto_rpo_objective_missed` finding linked to the source drill/validation;
- `"at_risk"` is not inferred from a score; it is shown only when the latest
  measurement is older than the review window (default 90 days), as
  `measurement_stale: true` with `data_gaps`.
- `gap_minutes = achieved - target`: positive is a shortfall, negative is
  margin. Returned only when both values exist.

**Trend.** `GET /reliability/objectives/services/{service_id}/trend` returns
time-ordered points from completed drills, restore validations and recovery
executions with their achieved/target values and source, plus score-snapshot
dates for context. No new table: the trend is derived from existing evidence
records.

A service with a `critical` profile and no RTO/RPO measurement receives an
`rto_rpo_unmeasured` finding (severity `medium`) from the scheduler once the
profile is older than 7 days, so a newly created profile does not immediately
create noise.

### Cross-cutting — Notifications and findings

- Notifications use `integrations/platform/notifications.py` with topic
  `recovery`. Events: backup run failed, backup missed, verification failed or
  overdue, drill failed / did not meet objective, DR plan review overdue, RTO
  objective breached in a drill, recovery execution failed or aborted.
- Dedupe key = finding fingerprint (falls back to `recovery:{event}:{entity_id}:{date}`
  when no finding exists) so repeated scheduler ticks do not storm recipients;
  the existing notification module caps length at 160 characters for keys and
  retries with backoff (max 5 attempts).
- A `reliability_findings` row is the single record of a problem. Notifications
  reference it; the UI resolves it.

### H. Resilience testing and chaos engineering

**Purpose.** Exercise the topology model and recovery plans under controlled
failure scenarios and keep durable evidence of the outcome.

**Two complementary test types.**

| Test | Answers | Table | Examples |
|---|---|---|---|
| Recovery drill (`recovery_drills`, Module F) | "Does our recovery plan meet its RTO/RPO?" | `recovery_drills` (+ `restore_validations`) | tabletop, simulated failover, backup verification, restore verification |
| Resilience experiment (`resilience_experiments`) | "How does behavior change under this fault, and does the system recover or degrade gracefully?" | `resilience_experiments`, `resilience_experiment_events` | dependency outage, service unavailability, latency injection, network partition, database failover simulation |

**Experiment types and fault mapping** (`ResilienceExperimentType`, mapped to
`FAULT_KINDS` in `backend/app/twin/simulation.py`; the service validates that
`fault_kind` exists in `FAULT_KINDS` and is allowed for the target node type):

- `dependency_outage` → `dependency_failure`
- `service_unavailability` → `app_crash`
- `latency_injection` → `network_latency`
- `network_partition` → `packet_loss` (twin approximation; labelled as such)
- `database_failover_simulation` → `database_unavailable` with a
  `simulate_failover: true` scenario flag; the twin does not model promotion,
  so the outcome is simulated unavailability and recovery only, labelled
  `simulation_fidelity: "sandbox"`.

**Safety contract** (required fields on every experiment):

| Field | Meaning | Enforcement |
|---|---|---|
| `simulated` | Must be `true` in v1 | Check constraint `simulated IS TRUE`; API rejects `false` with `422 simulation_only_v1` |
| `scope` | Computed preflight set of affected node ids and services with criticality | Computed by the engine at create; frozen at start |
| `preconditions` | Structured list of required graph/health facts (e.g. node exists, monitoring healthy) | Engine verifies before start; failed precondition → `409 conflict` with details |
| `blast_radius_limit` | `{max_nodes, max_critical_services}` | Engine computes the simulated affected set before start; if it exceeds the limit, start is refused with `422 blast_radius_limit_exceeded` (nothing runs) |
| `approval_policy` | `operate_sufficient_simulation` (default) or `approve_required` | `approve_required` puts the experiment in `awaiting_approval`; approver must differ from requester and hold `reliability:approve` |
| `abort_conditions` | Structured conditions evaluated during simulation, e.g. `{"metric": "affected_critical_services", "op": ">", "value": 2}` or `{"metric": "simulated_recovery_minutes", "op": ">", "value": 45}` | The engine checks after each simulation step; on breach the run stops, status becomes `aborted`, event `abort_condition_breached` is logged |
| `execution_log` | Append-only `resilience_experiment_events` rows (`created`, `approved`, `started`, `simulation_step`, `abort_condition_breached`, `recovery_check`, `completed`, `failed`, `aborted`) with monotonic `seq` | Every transition writes an event in the same transaction |
| `recovery_verification` | Did affected critical services return healthy within the simulation horizon? `{verified: bool, services: [...], recovery_minutes: float or null, method: "twin_simulation"}` | Recorded on completion from the simulation result |
| `evidence` | Bounded JSON facts (fault kind, parameters, affected nodes, data gaps) | No secrets; 64 KB limit |

**Approval policy in practice.** Simulation against the twin model has no real
blast radius, so the default policy needs only `reliability:operate`; teams that
want a two-person rule choose `approve_required`. No policy allows a
non-simulated run in v1. When an experiment fails or is aborted, the response
records the reason and creates a finding (`resilience_experiment_failed` or
`resilience_experiment_aborted`). An incident is created only when the caller
sets `create_incident: true` on completion; then the service calls the existing
incident creation path with the experiment as source evidence and appends the
evidence reference to the incident timeline. An explicit `recurring_recovery_failure`
finding is raised when the same experiment type/target fails twice within 30
days (computed on completion).

**Determinism.** Experiments use the same deterministic simulation engine and
fixture graph as the twin. Outcomes are reproducible for the same inputs; the
engine version is stored on the experiment evidence.

### I. Resilience intelligence

**Purpose.** Turn deterministic facts into explanations and recommendations
that a human can verify, without letting AI change state.

**Reuse.** `backend/app/services/reliability_insights_service.py` uses the
existing LLM abstraction from `backend/app/services/ai_investigator.py`
(`resolve_llm_config(get_settings())`, `create_llm_client`, `LLMClient`),
the existing `prompt_guard` for any untrusted text, and the existing
configuration. No new provider, key or dependency is introduced.

**Insight types** (`InsightType`): `explain_propagation`,
`identify_weak_dependencies`, `predict_reliability_risk`,
`recommend_recovery_plan`, `recommend_runtime_controls`,
`summarize_test_results`, `recurring_recovery_failures`, `summarize_posture`.

**How an insight is produced.**

1. Deterministic code (`app/reliability/insights.py`) assembles
   `deterministic_facts`: the scope (service, node, drill, experiment or
   organisation), the computed metrics, and an explicit list of evidence
   references `{ref_type, ref_id, label}` drawn from rows (findings, analyses,
   scores, drills, experiments, backups, profiles).
2. The facts and a strict output schema are sent to the LLM if configured. The
   response must contain `summary`, `evidence` (each entry must cite an allowed
   `ref_type`/`ref_id` from step 1; unknown references are dropped and the
   insight is marked `partial_evidence: true`), `recommendations` (title,
   rationale, evidence refs, confidence), `uncertainty` (non-empty text) and
   `limitations`.
3. If the LLM is not configured, raises `LLMUnavailable`, or returns invalid
   output, the service stores a deterministic template narrative built from the
   same facts with `ai_generated: false` and `degraded_reason` set. The endpoint
   still succeeds; it never fabricates AI output.
4. Insights are stored in `reliability_insights` with `requested_by`,
   `status`, `narrative`, `recommendations`, `evidence`, `uncertainty`,
   `limitations`, `ai_generated`, `provider`/`model_label` (non-secret labels)
   and timestamps. Generation is audited (`reliability.insight_generated`).

**Boundaries.**

- Insights are advisory read-only artifacts. They never create or modify
  findings, scores, plans, approvals, executions or incidents.
- A UI action "Use as draft" may open a pre-filled recovery plan or control
  edit form from an insight's recommendation; the human saves and approves
  through the normal endpoints, whose permissions still apply.
- The prompt receives only the scoped facts for the caller's organisation and
  no secrets or credentials. Retrieved/attacker-controlled text is treated as
  data, wrapped and guarded with `prompt_guard`.

### Cross-cutting — Scheduler

`backend/app/services/reliability_scheduler.py`, following
`sre_scheduler.py` / `command_scheduler.py` conventions: async loop with
`asyncio.Event` stop, enabled by `reliability_scheduler_enabled` (default true)
and interval `reliability_scheduler_interval_seconds` (default 60) in
`backend/app/core/config.py`, started and stopped in the `lifespan` in
`backend/app/main.py` alongside the existing schedulers.

Each tick:

1. materialise due backup runs and mark missed runs (per policy, idempotent);
2. mark expired backup records beyond retention (respecting
   `keep_minimum_count`);
3. mark overdue verifications and create/update `verification_overdue` findings;
4. mark overdue drills, experiments awaiting approval past their expiry and
   plan reviews, create findings, notify;
5. raise `rto_rpo_unmeasured` findings for profiles older than 7 days with no
   measurement and `rto_rpo_objective_missed` for the latest missed
   measurement, verify control-gap findings are still current, and raise
   `recurring_recovery_failure` when the same experiment target failed twice
   within 30 days;
6. recompute resilience snapshots for services whose inputs changed (fingerprint
   comparison) at most hourly;
7. prune score snapshots older than 180 days (keep newest per service) and
   insights older than 12 months.

The scheduler catches and logs per-item exceptions so one bad row cannot stop
the loop; each item commits independently. Like the other schedulers it is
single-process; safe multi-worker execution relies on unique constraints and
conditional updates (`UPDATE ... WHERE status = 'scheduled'`), not in-process
locks. This mirrors the existing limitation noted in
`docs/ENGINEERING_STATUS.md` (in-process scheduling, single worker).

## Key workflow sequences (sketches)

These five sketches show sequence and state detail for the most common paths.
The full specifications of all 12 requested workflows are in
"End-to-end workflows (requested 1–12)" below.

### Sequence sketch 1 — Posture assessment

```mermaid
sequenceDiagram
    participant U as SRE lead
    participant API as /api/v1/reliability
    participant S as reliability_service
    participant T as twin/topology
    participant DB as PostgreSQL
    U->>API: POST /reliability/analyses {analysis_type: "posture", service_id?}
    API->>S: run_analysis(user, payload, Idempotency-Key)
    S->>T: build_twin_graph(db)
    S->>S: dependency_analysis + scoring (pure)
    S->>DB: insert reliability_analyses (completed)
    S->>DB: upsert reliability_findings by fingerprint
    S->>DB: insert resilience_score_snapshots when requested
    S-->>API: analysis result with findings and data gaps
    API-->>U: 201 analysis
```

### Sequence sketch 2 — Backup verification and failure handling

1. A backup run is recorded (`POST /reliability/backups/runs`,
   `Idempotency-Key` required) with `artifact_uri` (no credentials),
   `checksum_sha256`, size, start/end.
2. If a run is not recorded by its scheduled time plus grace, the scheduler marks
   it `missed` and raises a `backup_missed` finding (severity by tier).
3. A verifier (different user) records a verification; checksum mismatch or
   failed check sets `verification_state = failed`, creates/updates a
   `backup_verification_failed` finding, and enqueues a `recovery` notification.
4. The finding appears on `/reliability` (Backups tab) and can be acknowledged,
   resolved or risk-accepted (with expiry) by a user with `reliability:manage`.
5. If an incident is open for the service, the UI offers "Link to incident"
   which records the finding id in the incident timeline as an `evidence`
   event through the command service — not a new event type.

### Sequence sketch 3 — DR plan approval and versioning

```mermaid
stateDiagram-v2
    [*] --> draft
    draft --> in_review: submit (reliability:manage)
    in_review --> draft: request changes
    in_review --> approved: approve (reliability:approve, not author)
    approved --> draft: edit creates version + 1 draft revision
    draft --> retired: retire
    approved --> retired: retire
    retired --> [*]
```

### Sequence sketch 4 — Recovery execution (guided, incident-linked)

1. Responder opens an incident and starts a recovery execution from an approved
   recovery plan (`POST /reliability/recovery-executions` with `incident_id`,
   `mode: "guided_manual"`).
2. If the caller lacks `reliability:approve`, the execution enters
   `awaiting_approval`; a different user with `reliability:approve` approves it.
3. On start, step executions are created in `blocked`/`ready` state according to
   the DAG and the execution becomes `in_progress`.
4. For each ready step the responder records completion (notes required,
   evidence for verification/evidence steps). Step failures fail the execution
   unless optional. Pause/abort are available throughout.
5. Every transition appends a `recovery` timeline event to the linked incident
   and a security audit entry for the lifecycle action.
6. Completing the execution computes actual RTO = `completed_at - started_at`
   (minutes, rounded to 1 decimal) and compares it with the DR plan RTO; actual
   RPO is recorded from the restored data point when supplied, otherwise left
   null with a data gap. Outcome `objective_met` is `null` when either actual
   value is missing, never inferred.

### Sequence sketch 5 — Simulated failover drill

1. Create drill (`POST /reliability/drills`) linked to an approved DR plan and a
   target service or node, with a scenario fault kind from `FAULT_CATALOG`.
2. Start drill: engine runs `twin/simulation.py` with the scenario; the response
   includes affected services, simulated recovery ticks converted to minutes
   using the simulation's existing tick definition, and `simulated: true`.
3. Complete drill with observations; achieved RTO/RPO (if supplied or derived)
   compared with plan targets; findings created for missed objectives; resilience
   snapshot refreshed for affected services.
4. Drill appears on the Reliability page and in the service detail history.

## Failure propagation and RTO/RPO calculation reference

These formulas are normative for the implementation and its tests.

**Cascade probability of a path** `v0 → v1 → ... → vk`:
`P(path) = Π edge_probability(v(i-1) → v(i))`, where existing twin edges
provide probability from `PROPAGATION_PROBABILITY` with the existing edge
override when present. `P(service affected | start fails)` is the
probability that at least one path reaches the service; paths are treated as
positively correlated estimates, so the reported figure is
`1 - Π_{paths to s} (1 - P(path))` capped at 1, and the response labels it an
estimate. The existing `blast_radius` impact score
(`min(100, 12 × Σ weight × propagation probability)`) is reused unchanged.

**Simulated recovery time (RTO in simulation):** the first tick after the fault
injection at which all critical services in scope return to `healthy` in the
simulation, multiplied by the simulation tick duration defined in
`twin/simulation.py`. If they never recover within the simulation horizon, the
drill records `rto_achieved_minutes = null` and outcome `failed` with reason
`did_not_recover_within_horizon`.

**Achieved RTO (guided execution / restore validation):**
`rto_achieved_minutes = (completed_at - started_at)` in minutes rounded to 1
decimal. `started_at` is the moment the recovery execution starts (or the
incident's failover declaration time when supplied as `failure_declared_at`).
`objective_met = rto_achieved_minutes <= rto_target_minutes` when both are
present.

**Achieved RPO:**
`rpo_achieved_minutes = max(0, (failure_declared_at - last_recoverable_data_point_at))`
in minutes rounded to 1 decimal; for backups the recoverable data point is the
successful backup's `completed_at` unless a more precise consistent point is
recorded. Missing timestamps yield `rpo_achieved_minutes = null` and
`objective_met = null` (never guessed).

**Objective evaluation:** `objective_met` is true only when both RTO and RPO
are known and within target; if one is within target and the other unknown,
the drill status is `inconclusive` and a `data_gap` is recorded.

## Frontend design and page specifications

Route and navigation decisions:

- One nav entry "Reliability" added to `NAV_ITEMS` in
  `frontend/src/components/AppShell.tsx` (existing `lucide-react` icon set,
  e.g. `ShieldCheck`).
- A second-level tab bar inside the Reliability section switches between the
  ten pages below. Deep links work directly; no page is modal-only.
- Routes in `frontend/src/App.tsx` inside the authenticated shell:
  `/reliability`, `/reliability/services/:serviceId`,
  `/reliability/dependencies`, `/reliability/backups`,
  `/reliability/backups/verification`, `/reliability/recovery`,
  `/reliability/dr-plans`, `/reliability/objectives`,
  `/reliability/testing`, `/reliability/evidence`.
- `reliabilityApi` added to `frontend/src/api/endpoints.ts` using the existing
  `api` client; types in `frontend/src/api/types.ts`. No new state library.
- Components: `frontend/src/components/reliability/` (one panel per page plus
  shared `StatusBadge`, `ScoreCard`, `EvidenceList`, `SimulatedBadge`,
  `PermissionGate` in `shared.tsx`, following `components/command/` layout).
  Pages: `ReliabilityOverviewPage.tsx`, `ServiceReliabilityPage.tsx`,
  `DependencyExplorerPage.tsx`, `BackupInventoryPage.tsx`,
  `BackupVerificationPage.tsx`, `RecoveryOperationsPage.tsx`,
  `DrPlansPage.tsx`, `RtoRpoDashboardPage.tsx`, `ResilienceTestingPage.tsx`,
  `RecoveryEvidencePage.tsx`. Tests:
  `ReliabilityPages.test.tsx` (mocked API, success/error/empty/permission
  states) mirroring `SREPage.test.tsx` and `CommandCenter.test.tsx`.
- To avoid clutter, overview pages show summaries and top items that link to
  the dedicated page; only one primary action per panel; secondary actions sit
  in an overflow menu; long tables default to the most relevant filter and
  paginate.

### Page-by-page evaluation

| # | Page | Route | Purpose | Primary metrics / visuals | Tables / charts | Filters | Detail views | User actions (permission) |
|---|---|---|---|---|---|---|---|---|
| 1 | Reliability Overview | `/reliability` | Answer "where are we exposed right now?" | Services with profile / without; average score; score distribution; open findings by severity and category; backups failing; verifications overdue; drills due | Score distribution bar; findings-by-severity list; top critical/high findings table; service list with score and compliance chips | severity, category, criticality | Finding preview drawer; click-through to service, backup or drill | Run posture analysis (`analyze`); open create-profile form (`manage`); dismiss links only visual |
| 2 | Service Resilience Detail | `/reliability/services/:serviceId` | Everything about one service in one place | Latest score + 7 subscores + data gaps; RTO/RPO target vs measured; control gaps; backup coverage; drill history | Score breakdown bars with weights; RTO/RPO comparison card; timeline of findings and tests; small trend line with text summary | date range | Profile version history; finding detail; control detail; execution history | Edit profile (`manage`); upsert control (`manage`); run analysis (`analyze`); compute score (`analyze`); start recovery execution (`operate`) |
| 3 | Dependency and Blast-Radius Explorer | `/reliability/dependencies` | Understand what breaks and how far | SPOF count; shared dependencies; failure-domain concentration; cycles; impact score; data gaps | Dependency graph (nodes coloured by criticality/tier with shape/legend, not colour alone); blast-radius panel; cascade paths table with probability; SPOF list | scope service/node; max depth; failure domain | Node side panel (dependents, replicas, evidence); propagation path list | Run analysis and persist findings (`analyze`); run cascade (`read`, on-the-fly); create finding (`manage`) |
| 4 | Backup Inventory | `/reliability/backups` | See every policy and run | Policies active/paused/retired; coverage of critical data stores; success ratio; last successful run; RPO gap | Policy table with compliance chip; runs table with status and verification state; coverage gaps | policy, service, status, verification state, date range | Policy detail; run detail (checksum, artifact locator, retention date, errors) | Create/edit/retire policy (`manage`); record run (`operate`); complete/cancel run (`operate`) |
| 5 | Backup Verification | `/reliability/backups/verification` | Work the verification queue and run restore validations | Pending / overdue verifications; failed verifications; verification pass rate; restore validations passed/failed | Verification queue table; verification history; restore validation list and form | state (pending, overdue, failed), policy, service | Verification detail with checksum comparison; restore validation detail with derived RTO/RPO | Record verification (`operate`); create/complete restore validation (`operate`); override/self-verify only with `approve` |
| 6 | Recovery Operations | `/reliability/recovery` | Prepare and run guided recovery | Active executions; awaiting approval count; completed with objective met/missed; recovery plans ready | Recovery plan list; execution board/list with status and current step; execution detail with ordered steps and blockers | status, incident, plan, mode | Execution detail: pinned plan snapshot, each step with notes/evidence, timeline link, derived RTO/RPO; plan step editor | Create/edit plans (`manage`); approve plan (`approve`); create/start/pause/resume/complete/abort execution and steps (`operate`); approve execution (`approve`) |
| 7 | Disaster Recovery Plans | `/reliability/dr-plans` | Own, review and approve DR plans and drills | Approved / draft / review overdue; plan readiness levels; next drill due; latest drill result | Plan table (pattern, sites, RTO/RPO, status, review due); readiness gaps; version history; drill table per plan | status, pattern, service | Plan detail with covered services, pattern guidance, version snapshots; drill detail with provenance badges | Create/edit/submit/retire plan (`manage`); approve (`approve`); create/start/complete/cancel drill (`operate`) |
| 8 | RTO/RPO Dashboard | `/reliability/objectives` | Track objectives vs measured performance | Objectives defined / missing; compliance counts met/missed/unknown; stale measurements; largest gaps | Objectives table with target, latest measured, gap, source and age; gap bar chart with text summary; per-service trend chart | compliance, criticality, service, date range | Per-service trend points and measurement provenance | Edit objectives via profile (`manage`); run compute (`analyze`); record drill/restore to create a measurement (`operate`) |
| 9 | Resilience Testing Lab | `/reliability/testing` | Plan, approve and run controlled tests | Experiments by status; drills due; failed/aborted experiments; recurring failures; recovery verified rate | Experiment list with type/target/scope/blast-radius limit/approval; drill list; simulation result summary | status, experiment type, service, date range | Experiment detail with preconditions, abort conditions, execution log, recovery verification, evidence; simulation result with caveats | Create experiment (`operate`); approve (`approve`); start/abort/complete (`operate`); create/complete/cancel drill (`operate`); create incident on failure (`operate`) |
| 10 | Recovery Evidence and Reports | `/reliability/evidence` | Show auditors and postmortems what happened | Evidence counts by entity type; findings resolved/risk-accepted; posture report summary | Unified evidence list (findings, analyses, verifications, restore validations, drills, experiments, executions, insights) with filters; posture report; insight cards | entity type, service, incident, date range | Evidence detail with provenance, actor, timestamps, links to source entity; insight detail with evidence refs and uncertainty | Export current view as JSON (`read`); generate insight (`analyze`); copy evidence reference; no edits to evidence |

Interaction rules:

- Every page shows loading skeletons, an empty state with the single next
  action, an inline error notice with retry (existing `ErrorNotice` pattern),
  and a permission-denied state explaining the needed permission and role. Forms
  validate required fields inline and show server `error.message` without
  losing input.
- Destructive or irreversible actions require confirmation: abort execution,
  retire plan/policy, risk-accept finding, mark a step failed, fail an
  experiment, create an incident. Confirm dialogs name the exact effect.
- Staleness and provenance are visible: `estimate` badge on scores; `simulated`
  and `simulation_fidelity` badge on simulation results; `operator_reported`
  badge on attestations; "measurement older than review window" on objectives;
  "recommendation not applied" on controls.
- Tables collapse to cards at 390 px without horizontal scrolling; key actions
  stay reachable by keyboard; no horizontal overflow at 390/768/1440.
- Findings and statuses never rely on colour alone: icon + text label.

Accessibility (WCAG 2.2 AA intent):

- Form fields have persistent labels and error associations; dialogs trap focus,
  close with Escape and restore focus; tabs use proper tab semantics;
  charts have adjacent text summaries and data tables; minimum contrast meets
  the existing app token system; no motion-only feedback for simulation or
  status changes.

## Security, tenancy and auditing

- **Permissions added to `backend/app/security/permissions.py`:**
  `reliability:read`, `reliability:manage`, `reliability:analyze`,
  `reliability:operate`, `reliability:approve`. Every new endpoint is registered
  in `ROUTE_POLICY` in `backend/app/security/route_policy.py`; unregistered
  endpoints are denied by `enforcement.py`. Role matrix additions are listed in
  the [API spec](milestone-16-api-spec.md#permissions). `reliability:approve`
  is restricted to roles that already carry approval authority (`sre_lead`,
  `org_admin`, `platform_admin`) and is not implied by `reliability:operate`.
- **Tenancy:** every new table carries `organization_id` via
  `TenantScopedMixin`; services use the existing tenancy helpers; cross-org
  references (service id, SLO id, incident id, twin resource id, remediation
  action id) are validated against the current organisation and return
  `404 not_found` rather than disclosing existence.
- **Input limits:** names <= 120 chars, evidence JSON <= 64 KB, max 200 steps
  per plan, max 100 services per plan, max 50 paths in analysis output, page
  size limit matches existing endpoints (`limit <= 200`).
- **Secret hygiene:** `artifact_uri` must be a relative/object locator without
  userinfo; fields matching credential patterns are rejected by schema
  validation; connector credentials are referenced only as
  `connection_id` (integration platform keeps the secret encrypted via
  `core/field_crypto.py` boundary). API responses never return secret values,
  and audit `details` never include evidence blobs, only ids and counts.
- **Approval SoD:** DR plan author ≠ approver; recovery execution requester ≠
  approver when approval is required; backup run recorder ≠ passing verification
  attester unless `reliability:approve`.
- **Audit events** via `SecurityAuditService.record` (hash-chained; existing
  advisory lock serialises appends): `reliability.profile_updated`,
  `reliability.analysis_run`, `reliability.finding_status_changed`,
  `reliability.dr_plan_approved`, `reliability.dr_plan_retired`,
  `reliability.backup_policy_changed`, `reliability.backup_run_recorded`,
  `reliability.backup_verified`, `reliability.restore_validated`,
  `reliability.drill_started`, `reliability.drill_completed`,
  `reliability.recovery_started`, `reliability.recovery_approved`,
  `reliability.recovery_paused`, `reliability.recovery_completed`,
  `reliability.recovery_aborted`. Failure paths use `record_committed`.
- **Concurrency:** unique constraints as the final backstop; state transitions
  use `SELECT ... FOR UPDATE`; finding upserts recover from unique violations in
  a savepoint (same recovery pattern as `append_timeline_event` in
  `command_common.py`); start/complete-step/abort are idempotent.
- **Rate limiting:** existing middleware applies to all routes; no special
  exemptions.
- **Observability of SENTINEL itself:** scheduler logs start/finish/tick counts
  and exceptions with the module logger, consistent with existing schedulers.

## Trade-offs considered

| Decision | Alternative | Why this one |
|---|---|---|
| New `reliability` package + one API router | Extend `/sre` and `/twin` routers | Keeps M14/M15 surfaces stable; one nav area; each milestone owns its module (`docs/ENGINEERING_STATUS.md` pattern) |
| Findings table as the single problem record | Separate SPOF/dependency/backup-finding tables | One lifecycle (open/ack/resolve/risk-accept), one notification hook, one dashboard list, no duplicate dedupe logic |
| No automatic finding resolution when analysis no longer sees it | Auto-resolve on next run | Topology edits are not proof of remediation; stale candidates are reported instead |
| Guided manual recovery only | Automated failover steps | Real failover requires the M6 execution gateway with adapters/approval/rollback; silently automating here would break the safety boundary |
| Drills are simulated or operator-reported | Claim measured RTO from simulations | Honest provenance fields (`simulated`, `measured_by`); avoids presenting sandbox estimates as production facts |
| Backup runs recorded/verified, not executed | Call backup vendors | No existing connector capability; avoids fake integrations |
| Fixed versioned scoring weights | Configurable weights | Comparability across services and time; changes require a new method version |
| Cron parsing in-house validated subset | Add cron library | No new dependency for a narrow need; if a dependency already exists at implementation time, reuse it |

## Self-review: weaknesses, missing failure states and open questions

Resolved in this design:

- **False precision in scoring** — handled by data gaps, confidence flag and
  `estimate: true`.
- **Duplicate findings / notification storms** — handled by fingerprint dedupe
  and notification dedupe keys.
- **Concurrent step completion or start replay** — handled by row locks,
  idempotency keys and unique constraints.
- **Self-approval / self-verification** — handled by SoD rules.
- **Simulation overclaim** — handled by explicit `simulated` flags and
  non-guarantee language.
- **Enum migration churn in M15 timeline** — avoided by reusing
  `TimelineEventType.recovery`.

Remaining risks and open questions for Phase 2 (to confirm before building that
part):

1. **Cron semantics without a library**: a minimal 5-field parser must reject
   non-standard syntax (`@daily`, 6-field seconds, `L`/`W` modifiers) with a
   clear validation error. Confirm whether a cron library already exists in
   `backend/pyproject.toml`; if not, implement the restricted parser with tests.
2. **Simulation tick semantics**: confirm the tick duration and horizon exposed
   by `twin/simulation.py` at implementation time; the drill result schema is
   designed to carry the raw tick values as well so the formula can cite the
   code.
3. **Role matrix**: exact assignment of `reliability:*` to the built-in roles
   follows the existing matrix style (`permissions.py`); `viewer` and
   `security_auditor` receive read only. Confirm during implementation with a
   permission test per role.
4. **Notification recipient resolution**: reuse whatever recipient rules the
   existing notification service applies for topic `recovery`; no new recipient
   model.
5. **TwinGraph size guard**: choose 2,000 nodes / 10,000 edges as the soft limit
   based on graph iteration cost; benchmark in Phase 2, adjust constant if
   needed.
6. **Restore validation evidence is operator-provided**; SENTINEL cannot verify
   a restore actually happened without a connector that reports it. This is
   documented in the UI as attestation, and the audit log records the actor.
7. **No SLA management**: deliberately excluded; M14 budgets remain the source
   of truth for availability objectives.

## Acceptance criteria for the design (Phase 1)

- [x] All four documents exist and are consistent with each other (table names,
      endpoint paths, permissions, state values).
- [x] Every reused module is referenced by its repository path.
- [x] Nothing in the design requires a production write or infrastructure call.
- [x] `docs/ENGINEERING_STATUS.md` lists M16 as DESIGN COMPLETE / IMPLEMENTATION
      NOT STARTED.
- [x] No application, migration, test or frontend source file changed.

## End-to-end workflows (requested 1–12)

Each workflow lists: trigger, inputs, validation, state transitions, services
involved, API calls, database writes, permissions, approvals, failure paths,
audit evidence and completion conditions. Paths are relative to
`/api/v1/reliability` unless shown in full.

### Workflow 1 — Service reliability assessment

- **Trigger:** SRE lead runs a posture assessment for one service or the
  organisation, or the scheduler recomputes an already-profiled service.
- **Inputs:** `analysis_type` (`posture` or `score`), optional `service_id`,
  `persist_findings`, optional `compute_score`.
- **Validation:** service exists in the caller's organisation; profile (if any)
  has valid RTO/RPO; twin graph loads and is within the node/edge size guard;
  `slo_id` belongs to the same service.
- **State transitions:** `reliability_analyses`: `queued → running → completed`
  (or `failed`); findings upserted (`open` / recurrence); score snapshot
  inserted.
- **Services:** `reliability_service`, pure `dependency_analysis`,
  `controls`, `scoring`; reads `twin/topology`, `SREService`, findings and
  backup/drill/control evidence.
- **API calls:** `POST /analyses`, `GET /analyses/{id}`,
  `GET /services/{service_id}/reliability`, `GET /scores/services/{service_id}/latest`.
- **DB writes:** `reliability_analyses`, `reliability_findings`,
  `resilience_score_snapshots`; security audit row.
- **Permissions:** `reliability:analyze` to run; `reliability:read` to view.
- **Approvals:** none (read-only analysis over data already in the system).
- **Failure paths:** graph too large → `422 graph_too_large`; missing twin data
  → `evidence_gap` findings and `data_gaps` in the score; analysis exception →
  status `failed` with `error_message` and no partial findings; duplicate
  idempotency key → replay original response.
- **Audit evidence:** `reliability.analysis_run` with analysis id, type,
  service id, counts; score snapshot stores method version, weights, inputs and
  data gaps; findings keep `first_seen_at`, `last_seen_at`, `occurrence_count`.
- **Completion conditions:** analysis row `completed`; findings persisted;
  score snapshot written when requested; response includes summary, findings
  and assumptions.

### Workflow 2 — Dependency failure and blast-radius analysis

- **Trigger:** user opens the Dependency Explorer, enters a node or service, or
  calls the analysis API with `spof`, `blast_radius`, `cascade` or
  `failure_domain`.
- **Inputs:** `service_id` or `target_instance` (twin node id), `max_depth`
  (1–8), optional `failure_domain`, `persist_findings`.
- **Validation:** target exists in the caller's organisation's twin graph;
  `max_depth` in range; graph size guard.
- **State transitions:** read-only endpoints return results without persisting;
  `POST /analyses` persists `reliability_analyses` row and findings.
- **Services:** pure `dependency_analysis` + `twin/topology.py`
  (`blast_radius`, `cascading_failure`, `shared_dependencies`,
  `failure_domains`, `critical_paths`, `PROPAGATION_PROBABILITY`).
- **API calls:** `GET /dependencies/graph`,
  `GET /dependencies/failure-analysis`,
  `GET /dependencies/cascade`, `GET /dependencies/blast-radius`,
  `POST /analyses`, `GET /analyses/{id}`.
- **DB writes:** none for GET; for POST: `reliability_analyses`,
  `reliability_findings`, audit row.
- **Permissions:** `reliability:read` for GET; `reliability:analyze` to persist.
- **Approvals:** none.
- **Failure paths:** missing metadata → `evidence_gap` findings and explicit
  `data_gaps`, never invented confidence; unknown target → `404 not_found`;
  path enumeration capped at 50 and reported as `truncated: true`; cycle in
  graph does not loop forever (Tarjan SCC).
- **Audit evidence:** persisted analysis row with `inputs_fingerprint`,
  engine version, assumptions, paths and probabilities; finding fingerprints.
- **Completion conditions:** response contains ordered propagation paths,
  affected services with impact score, SPOF/shared/cycle lists and assumptions.

### Workflow 3 — Backup creation, result ingestion and verification

- **Trigger:** scheduler materialises a due scheduled run; a human records a
  run; or a future connector sync posts a completed run.
- **Inputs:** policy id, status, trigger, timestamps, size, `artifact_uri`,
  `checksum_sha256`, `external_ref`, error fields, `Idempotency-Key`; later
  verification payload (`verification_type`, `method`, `verdict`,
  `checksum_observed`, `details`, `notes`).
- **Validation:** policy active/paused (retired rejected); cron/timezone
  validated at policy creation; `completed_at >= started_at`; checksum is
  64 hex chars; URI has no userinfo; failed runs require an error code;
  verification requires run status `succeeded`; performed_by ≠ run recorder
  unless caller holds `reliability:approve`.
- **State transitions:** `backup_runs`: `scheduled → running → succeeded|failed`;
  `scheduled → missed` after grace; `succeeded → expired` at retention;
  verification appended; `verification_state`: `pending → passed|failed|inconclusive`.
- **Services:** `backup_service`, pure `backup_checks`, `reliability_scheduler`;
  notifications on topic `recovery`.
- **API calls:** `POST /backups/policies`, `POST /backups/runs`,
  `POST /backups/runs/{id}/complete`,
  `POST /backups/runs/{id}/verifications`,
  `GET /backups/compliance`, `GET /backups/runs/{id}`.
- **DB writes:** `backup_policies`, `backup_runs`, `backup_verifications`,
  `reliability_findings`, notification delivery rows via integration platform,
  audit rows.
- **Permissions:** `reliability:operate` for runs and verifications;
  `reliability:manage` for policies.
- **Approvals:** separation of duties on passing verification (see SoD list);
  `reliability:approve` overrides only for the verification actor.
- **Failure paths:** checksum mismatch → verification `failed`, run
  `verification_state = failed`, `backup_verification_failed` finding and
  notification; missed schedule → `missed` + `backup_missed` finding; verification
  overdue → `verification_overdue` finding from scheduler; duplicate run →
  idempotent replay or `409 idempotency_conflict`; notification failure does not
  roll back the run record.
- **Audit evidence:** run record with external ref and checksum, append-only
  verification rows, retention timestamp, audit events
  `reliability.backup_run_recorded` and `reliability.backup_verified`.
- **Completion conditions:** run in a terminal state with verification state
  projected; compliance endpoint reflects RPO gap and coverage.

### Workflow 4 — Backup restore drill (restore validation)

- **Trigger:** responder starts a restore test from a successful backup in an
  isolated environment, or a scheduled `restore_verification` drill.
- **Inputs:** `backup_run_id`, optional `drill_id`, `isolated_target` (text, no
  credentials), `consistent_point_at`, `failure_declared_at`, target RTO/RPO,
  `validation_checks`, start/complete timestamps, outcome.
- **Validation:** backup run is `succeeded` and belongs to the organisation;
  timestamps ordered; RTO/RPO targets positive; checks required at completion;
  no secret-looking keys in evidence.
- **State transitions:** `restore_validations`: `queued → running → passed |
  failed | inconclusive | aborted`; when linked to a drill, the drill completes
  with derived outcome.
- **Services:** `backup_service`, pure `rto_rpo`; optional `dr_service` update
  of drill; notifications on failed outcome.
- **API calls:** `POST /backups/restores`,
  `POST /backups/restores/{id}/complete`, `GET /backups/restores/{id}`,
  `POST /drills/{id}/complete` (when drill-linked).
- **DB writes:** `restore_validations`, `recovery_drills` (linked),
  `reliability_findings` (`restore_validation_failed`,
  `restore_validation_missing` for backup_restore plans without one),
  audit rows.
- **Permissions:** `reliability:operate`; read `reliability:read`.
- **Approvals:** none beyond operate; the result is labelled
  `measured_by: "operator_reported"` because SENTINEL cannot verify the restore
  independently.
- **Failure paths:** unrecoverable backup → validation `failed`, finding raised
  and notification sent; incomplete timestamps → `inconclusive`, objective null
  and `rto_rpo_unmeasured` gap; aborted validation recorded with reason.
- **Audit evidence:** validation row with checks, derived RTO/RPO, consistent
  point, actor and timestamp; `reliability.restore_validated` audit event.
- **Completion conditions:** validation terminal state with derived objective
  (or explicit `inconclusive` with data gaps); drill outcome updated.

### Workflow 5 — DR plan creation and approval

- **Trigger:** SRE lead creates or edits a DR plan.
- **Inputs:** name, pattern, sites, RTO/RPO, activation criteria, runbook
  summary, external dependencies, service ids, cadence.
- **Validation:** unique name per org; services exist in org; RTO ≥ 1, RPO ≥ 0;
  external dependencies contain no credentials; approver differs from author.
- **State transitions:** `dr_plans`: `draft → in_review → approved → retired`;
  editing an approved plan creates a new working revision (`version + 1`,
  status `draft`) while `approved_version_id` keeps the previous approved
  snapshot valid.
- **Services:** `dr_service`, pure context; audit.
- **API calls:** `POST /dr-plans`, `PUT /dr-plans/{id}`,
  `POST /dr-plans/{id}/submit`, `POST /dr-plans/{id}/approve`,
  `POST /dr-plans/{id}/retire`, `GET /dr-plans/{id}/versions`,
  `GET /dr-plans/{id}/readiness`.
- **DB writes:** `dr_plans`, `dr_plan_services`, `dr_plan_versions`,
  `reliability_findings` from readiness gaps, audit rows.
- **Permissions:** `reliability:manage` for create/edit/submit/retire;
  `reliability:approve` for approval.
- **Approvals:** author ≠ approver; approval creates an immutable
  `dr_plan_versions` snapshot with `submitted_by`, `approved_by`, `approved_at`.
- **Failure paths:** self-approval → `403 forbidden`; edit with stale
  `expected_version` → `409 conflict`; approval of non-`in_review` plan → `409`;
  missing covered service → `422 validation_error`; readiness gaps become
  findings rather than blocking approval (the approver sees them).
- **Audit evidence:** version snapshot; audit events
  `reliability.dr_plan_approved`, `reliability.dr_plan_retired`.
- **Completion conditions:** approved snapshot exists and is pinned for drills
  and executions; readiness gaps visible.

### Workflow 6 — DR activation

- **Trigger:** incident declared or recovery criteria met; responder decides to
  activate the approved recovery plan.
- **Inputs:** approved recovery plan id (linked to DR plan), optional
  `incident_id`, `failure_declared_at`, notes.
- **Validation:** recovery plan `approved`; DR plan second approval already
  exists; incident belongs to org; caller has `reliability:operate`; if caller
  lacks `reliability:approve`, approval is required before start.
- **State transitions:** `recovery_executions`: `planned → awaiting_approval →
  in_progress` (or `planned → in_progress` with approve permission); steps
  materialised from snapshot as `pending`/`ready`.
- **Services:** `recovery_service`, `dr_service`, command timeline, audit,
  notifications.
- **API calls:** `POST /recovery-executions`,
  `POST /recovery-executions/{id}/approve`,
  `POST /recovery-executions/{id}/start`.
- **DB writes:** `recovery_executions`, `recovery_step_executions`,
  `incident_timeline_events` (event type `recovery`),
  `security_audit_events`, notification delivery rows.
- **Permissions:** `reliability:operate` to request; `reliability:approve` to
  approve (approver ≠ requester).
- **Approvals:** execution approval when requester lacks approve permission;
  each `approval_gate` step is a human checkpoint inside the runbook.
- **Failure paths:** no approved plan → `409 conflict`; requester self-approval
  → `403 forbidden`; concurrent start → idempotency replay; invalid state
  transition → `409 conflict` with current status; timeline append failure is
  recovered from duplicate-key race in a savepoint and never blocks the
  execution.
- **Audit evidence:** execution row with pinned `plan_snapshot`, requester,
  approver, timestamps; timeline event; audit events
  `reliability.recovery_started` and `reliability.recovery_approved`.
- **Completion conditions:** execution `in_progress` with first ready steps
  listed; incident timeline shows activation.

### Workflow 7 — Recovery orchestration and verification

- **Trigger:** responder follows the active recovery execution.
- **Inputs:** per-step outcome, notes (required), evidence (for verification and
  evidence-capture steps), optional `consistent_point_at`; pause/resume/abort
  reasons; final completion notes.
- **Validation:** only `ready`/`in_progress` steps can complete; dependencies
  must be `completed`/`skipped`; skipped only for optional steps; evidence
  required for verification/evidence types; execution row locked for update.
- **State transitions:** step `pending|blocked → ready → in_progress →
  completed|failed|skipped`; execution `in_progress ↔ paused → completed|failed|aborted`.
- **Services:** `recovery_service`, pure `recovery_steps` and `rto_rpo`,
  command timeline, notifications, audit.
- **API calls:** `POST /recovery-executions/{id}/steps/{step}/start`,
  `POST /recovery-executions/{id}/steps/{step}/complete`,
  `POST /recovery-executions/{id}/pause`,
  `POST /recovery-executions/{id}/resume`,
  `POST /recovery-executions/{id}/complete`,
  `POST /recovery-executions/{id}/abort`,
  `GET /recovery-executions/{id}`.
- **DB writes:** `recovery_step_executions`, `recovery_executions` (status,
  derived RTO/RPO), `reliability_findings` (`recovery_step_failed`),
  `incident_timeline_events`, audit rows, notifications.
- **Permissions:** `reliability:operate`; read `reliability:read`.
- **Approvals:** none per step; approval gates are steps that require the
  approver role to mark complete (permission checked from the step's
  `required_permission` when set, otherwise operate).
- **Failure paths:** required step fails → execution `failed` + finding +
  notification + timeline event; optional step fails → execution continues,
  step recorded failed; pause/abort allowed from `in_progress` (abort also from
  `planned`/`awaiting_approval`/`paused`); completion with pending required
  steps → `409 conflict`; missing RPO data → `rpo_achieved_minutes: null` and
  `objective_met: null` (never guessed).
- **Audit evidence:** every step result with actor, timestamps, notes and
  evidence; execution derived RTO/RPO and `objective_met`; audit events
  `reliability.recovery_paused/completed/aborted`.
- **Completion conditions:** execution terminal state; all required steps
  completed or skipped; timeline and audit updated; findings created for
  failures.

### Workflow 8 — RTO/RPO compliance assessment

- **Trigger:** user opens the RTO/RPO Dashboard or requests objectives/trend;
  scheduler raises overdue/unmeasured findings.
- **Inputs:** optional filters (service, criticality, compliance, date range).
- **Validation:** tenant scoping; timestamps valid; measurement precedence
  applied (drill → restore validation → recovery execution).
- **State transitions:** none persisted except scheduler-raised findings
  (`rto_rpo_objective_missed`, `rto_rpo_unmeasured`).
- **Services:** `reliability_service` + pure `rto_rpo`.
- **API calls:** `GET /objectives`,
  `GET /objectives/services/{service_id}/trend`,
  `GET /services/{service_id}/reliability`.
- **DB writes:** read-only; scheduler writes findings and audit.
- **Permissions:** `reliability:read`.
- **Approvals:** none.
- **Failure paths:** no profile → listed as "objectives missing" (not 404 in
  list); no measurement → compliance `unknown`, gap `null`, `data_gaps`; stale
  measurement → `measurement_stale: true`; missed objective → finding and
  visible gap.
- **Audit evidence:** measurement source id and type, achieved/target values,
  evidence timestamps; trend points carry provenance.
- **Completion conditions:** response lists every service with objective
  status, latest measurement, compliance and gaps; trend returns time-ordered
  points.

### Workflow 9 — Controlled resilience test (experiment or drill)

- **Trigger:** responder or SRE creates a simulation drill or resilience
  experiment.
- **Inputs:** experiment type, `fault_kind`, target instance, service, optional
  DR plan/drill link, scope inputs, preconditions, blast-radius limit,
  approval policy, abort conditions; or drill type/scenario.
- **Validation:** `simulated` must be true; `fault_kind` in `FAULT_KINDS` and
  allowed for target type; target exists; preconditions verified at start;
  computed blast radius ≤ limit; DAG/state valid; approver ≠ requester when
  approval required.
- **State transitions:** experiment `draft → awaiting_approval → approved →
  running → completed|failed|aborted`; drill `scheduled → in_progress →
  passed|failed|inconclusive|cancelled`; every experiment step appends an event
  to `resilience_experiment_events`.
- **Services:** `reliability_service`/`dr_service`, pure `experiments`
  (preflight, abort condition evaluation, simulation adapter), `twin/simulation`,
  notifications.
- **API calls:** `POST /experiments`, `POST /experiments/{id}/approve`,
  `POST /experiments/{id}/start`, `POST /experiments/{id}/complete`,
  `POST /experiments/{id}/abort`, `GET /experiments/{id}/events`;
  `POST /drills`, `POST /drills/{id}/start`, `POST /drills/{id}/complete`.
- **DB writes:** `resilience_experiments`, `resilience_experiment_events`
  (and `recovery_drills` for drills), `reliability_findings`, audit rows.
- **Permissions:** `reliability:operate` to create/start/complete/abort;
  `reliability:approve` when policy requires approval.
- **Approvals:** per experiment `approval_policy`; simulation default allows
  operate; `approve_required` needs a second user.
- **Failure paths:** non-simulation requested → `422 simulation_only_v1`;
  precondition failure → `409 conflict`; blast-radius limit exceeded →
  `422 blast_radius_limit_exceeded` before start; abort condition breached
  during run → event logged, status `aborted`; simulation never recovers in
  horizon → `failed` with reason; target missing → `404`.
- **Audit evidence:** immutable event log with sequence numbers, preflight
  scope, simulation inputs/outputs, `simulated: true`,
  `simulation_fidelity: "sandbox"`, recovery verification result.
- **Completion conditions:** terminal status, event log complete, outcome and
  recovery verification recorded, findings updated.

### Workflow 10 — Resilience test failure and incident creation

- **Trigger:** experiment or drill completes as `failed`, `aborted` or
  `inconclusive`; caller may request `create_incident: true`.
- **Inputs:** final status, reason/observations, evidence, `create_incident`
  boolean, optional `incident_severity`.
- **Validation:** caller has `reliability:operate`; incident creation allowed
  only once per experiment (idempotent link stored in the completion
  response/finding; duplicate call returns existing incident id).
- **State transitions:** finding `resilience_experiment_failed` /
  `resilience_experiment_aborted` / `drill_failed` created or updated; incident
  (if requested) created in `IncidentService` and referenced from the finding
  evidence; optional timeline evidence event appended.
- **Services:** `dr_service`/`reliability_service` → `IncidentService`,
  `append_timeline_event`, notifications, audit.
- **API calls:** `POST /experiments/{id}/complete`,
  `POST /drills/{id}/complete`, `POST /findings/{id}/link-incident`
  (for findings created later), `GET /findings?source_type=...`.
- **DB writes:** `resilience_experiments`, `recovery_drills`,
  `reliability_findings`, `incidents` (if requested), `incident_timeline_events`,
  notification rows, audit rows.
- **Permissions:** `reliability:operate`; incident creation uses the existing
  incident creation authorisation inside `IncidentService`.
- **Approvals:** none for incident creation when requested by an operator;
  incident severity limited to allowed enum values.
- **Failure paths:** incident creation fails → experiment completion still
  committed, finding records `incident_creation_failed: true` for retry;
  duplicate `create_incident` returns the same incident; notification failure
  does not fail the transaction.
- **Audit evidence:** finding with source id, incident id, severity and
  evidence; audit events for completion and notification.
- **Completion conditions:** finding visible on Reliability Overview; incident
  (if requested) exists and links back to test evidence; notification queued.

### Workflow 11 — Post-recovery incident review

- **Trigger:** incident is resolved and the M15 postmortem is opened for an
  incident with a linked recovery execution or experiment.
- **Inputs:** incident id; linked findings, executions, drill/experiment
  results, timeline events, insights.
- **Validation:** tenant scoping; incident exists.
- **State transitions:** none owned by M16; M15 postmortem lifecycle remains in
  `command_postmortem_service.py`. Findings may be resolved or risk-accepted
  with notes referencing the postmortem.
- **Services:** existing M15 postmortem + M16 read APIs; timeline events
  written by M16 during workflows 6, 7 and 10.
- **API calls:** `GET /recovery-executions?incident_id=...`,
  `GET /evidence?incident_id=...`, `GET /findings`,
  `POST /findings/{id}/resolve`, `POST /findings/{id}/risk-accept`,
  `POST /insights` (`recurring_recovery_failures` or `summarize_test_results`).
- **DB writes:** finding status updates; insight row if requested; M15
  postmortem/action item writes belong to M15.
- **Permissions:** `reliability:read`; `reliability:manage` to resolve or
  risk-accept findings; `reliability:analyze` to generate an insight.
- **Approvals:** risk acceptance records actor, reason and expiry; no AI
  involvement in decisions.
- **Failure paths:** incident not found → `404`; insight LLM failure → stored
  deterministic summary (`ai_generated: false`); resolving an already-resolved
  finding → idempotent `200`.
- **Audit evidence:** evidence listing shows execution, step evidence, derived
  RTO/RPO, experiment logs, findings and insight references;
  `reliability.finding_status_changed`.
- **Completion conditions:** reviewer has a single evidence view per incident;
  findings resolved/risk-accepted with notes; any generated insight cites its
  evidence and uncertainty.

### Workflow 12 — Reliability posture improvement tracking

- **Trigger:** periodic review, or user opens Reliability Overview, service
  detail, or evidence page after remediation work.
- **Inputs:** date range, service filter, optional `force` score recomputation.
- **Validation:** tenant scoping; date range valid; snapshot history exists.
- **State transitions:** new score snapshot on recompute (throttled hourly
  unless forced); findings move `open → acknowledged → resolved` or
  `risk_accepted` (expiry reopens); experiments/drills and verifications add
  new evidence points; resolved findings can reopen on recurrence.
- **Services:** `reliability_service`, `scoring`, `reliability_scheduler`,
  insights.
- **API calls:** `GET /overview`, `GET /scores`,
  `GET /scores/services/{service_id}/history`,
  `POST /scores/compute`, `GET /findings`, `GET /evidence`,
  `POST /insights` (`summarize_posture`).
- **DB writes:** `resilience_score_snapshots`, `reliability_findings`
  transitions, `reliability_insights`, audit rows; no edits to historical
  evidence.
- **Permissions:** `reliability:read`; `reliability:manage` for finding
  transitions; `reliability:analyze` for compute/insights.
- **Approvals:** risk acceptance is an explicit managed action with reason and
  expiry, visible to auditors.
- **Failure paths:** no history → empty trend state with next action; stale
  inputs → `data_gaps` and `confidence: low`; findings not reproduced in a new
  analysis remain open and appear as `stale_candidates` rather than
  auto-closing.
- **Audit evidence:** score snapshot sequence with method version and inputs;
  finding transition history fields; insight trail.
- **Completion conditions:** overview shows current score distribution and
  open critical/high findings; service history shows trend with evidence dates;
  resolved improvements are traceable to the evidence that reduced the risk.

## Security and safety architecture

This section extends "Security, tenancy and auditing" above with the
high-impact-operation controls required for DR, backups, testing and AI.

### RBAC permissions (final list)

| Permission | Endpoint groups |
|---|---|
| `reliability:read` | All GET routes: overview, reports, profiles, analyses, dependency reads, findings, scores, DR plans, drills, backups, recovery plans/executions, controls, experiments, objectives, insights list/detail, evidence |
| `reliability:manage` | Profile create/update/delete; manual finding create and transitions; DR plan create/update/submit/retire; backup policy create/update/retire; recovery plan create/update/retire; control upsert |
| `reliability:analyze` | `POST /analyses`, `POST /scores/compute`, `POST /insights` |
| `reliability:operate` | Record/complete/cancel backup run; record verification; create/complete restore validation; create/start/complete/cancel drill; create/approve? no — create/start/step/pause/resume/complete/abort recovery executions; create/start/abort/complete experiments; link finding to incident |
| `reliability:approve` | Approve/retire DR plans and recovery plans; approve recovery executions; approve experiments with `approve_required`; separation-of-duties override for backup verification |

Role mapping is in the [API spec](milestone-16-api-spec.md#permissions).
`reliability:approve` is never implied by `reliability:operate`.

### Tenant isolation

Every query filters by the caller's `organization_id` via the existing tenancy
helpers; every cross-entity reference (service, SLO, incident, twin resource,
remediation action, integration connection, template, drill, experiment) is
validated against the caller's organisation and returns `404` when absent,
never disclosing existence. Background scheduler work processes only rows of
the organisation that owns them, using the same predicates.

### Approval policies

| Operation | Default requirement | Two-person rule |
|---|---|---|
| DR plan approval | `reliability:approve` | Approver ≠ author |
| Recovery plan approval | `reliability:approve` | Approver ≠ author |
| Recovery execution start during an incident | `reliability:operate` | If caller lacks `reliability:approve`, another user with approve must approve; approved_by ≠ started_by (DB check) |
| Resilience experiment with `approval_policy = approve_required` | `reliability:approve` | Approver ≠ requester |
| Resilience experiment simulation (default) | `reliability:operate` | Single operator; simulation has no production blast radius |
| Backup verification passing | `reliability:operate` | Verifier ≠ run recorder unless verifier holds `reliability:approve` |
| Risk acceptance | `reliability:manage` | Reason + expiry required; visible to auditor |
| Any real infrastructure action | Not available in M16 | Must use M5/M6 remediation approval and execution gateway |

### Separation of duties

- Plan author cannot approve the plan (DR and recovery plans).
- Execution requester cannot approve the execution when approval is required;
  enforced in service and by `ck_recovery_executions_no_self_approval`.
- Backup run recorder cannot pass verification of that run without
  `reliability:approve`.
- Experiment requester cannot approve their own `approve_required` experiment.
- AI cannot approve, verify, acknowledge, resolve or accept anything.

### Credential boundaries and secrets

- M16 stores no credentials: not in `artifact_uri`, `target_locator`,
  `isolated_target`, `evidence`, `details`, `notes`, `external_dependencies`
  or `scenario`. Schema validators reject URI userinfo and credential-like JSON
  keys; everything crossing the API is bounded (64 KB evidence, string limits).
- Connector secrets remain in the integration platform, encrypted via
  `backend/app/core/field_crypto.py`; M16 stores only `connection_id`.
- No new secret or environment variable holds a credential. New settings are
  non-secret scheduler flags/intervals only.
- Notification payloads contain ids, titles and links, never evidence blobs or
  artifact locators.
- Insight prompts contain only scoped facts and non-secret labels; prompt text
  wraps any untrusted content and is passed through `prompt_guard`.

### Encryption and audit integrity

- TLS in transit and database-at-rest encryption remain deployment
  responsibilities (unchanged).
- The security audit log stays hash-chained and HMAC-signed through
  `SecurityAuditService`; M16 adds event types but no second log. New events:
  `reliability.profile_updated`, `reliability.profile_deleted`,
  `reliability.analysis_run`, `reliability.finding_status_changed`,
  `reliability.control_updated`, `reliability.dr_plan_approved`,
  `reliability.dr_plan_retired`, `reliability.backup_policy_changed`,
  `reliability.backup_run_recorded`, `reliability.backup_verified`,
  `reliability.restore_validated`, `reliability.drill_started`,
  `reliability.drill_completed`, `reliability.experiment_started`,
  `reliability.experiment_aborted`, `reliability.experiment_completed`,
  `reliability.recovery_started`, `reliability.recovery_approved`,
  `reliability.recovery_paused`, `reliability.recovery_completed`,
  `reliability.recovery_aborted`, `reliability.insight_generated`.
  Failure paths use the existing `record_committed` helper where needed.
- Audit details contain ids, counts and statuses only — no evidence blobs and no
  secrets.

### Execution authorization and recovery verification

- Every state transition is re-validated server-side against the current row;
  callers cannot skip states or complete steps out of order.
- Recovery verification is evidenced, not asserted: verification and
  evidence-capture steps require evidence; RTO/RPO are derived from
  timestamps; `objective_met` stays `null` when a dimension is unknown;
  operator attestations are labelled `operator_reported`; simulated results are
  labelled `simulated` and `simulation_fidelity: "sandbox"`.
- No endpoint accepts derived RTO, RPO or objective values from clients.

### Rollback and abort controls

- Recovery execution: pause, resume and abort are available while active;
  abort requires a reason; step failures leave an auditable record.
- Experiment: explicit abort conditions are evaluated during simulation; a
  breach stops the run and is logged; operators can abort manually; no
  production side effects exist to roll back.
- Backups: runs can be cancelled while scheduled; verification records are
  append-only; corrections add rows.
- Plans and policies: edits after approval create a new working revision while
  the approved snapshot remains pinned and immutable for in-flight work.
- Database: single additive migration; `downgrade -1` drops only M16 tables
  (documented in the roadmap).

### Emergency access

M16 introduces no break-glass bypass and no automatic privilege elevation.
An incident responder can start a guided recovery execution with
`reliability:operate`; if they do not hold `reliability:approve`, the execution
waits for a second user who does (two-person rule). If an organisation needs
emergency elevation, it must use the platform authentication and role
administration already in place, which is itself audited; M16 does not create
a separate emergency account or token path.

### AI agent permissions

| AI may | AI must not |
|---|---|
| Summarise scoped deterministic facts | Approve, verify, acknowledge, resolve, risk-accept or retire anything |
| Explain propagation using evidence references | Modify scores, findings, plans, runs or executions |
| Recommend recovery steps, runtime controls or risk focus | Call external tools, infrastructure adapters or arbitrary URLs |
| State uncertainty, limitations and data gaps | Receive credentials, secrets or data outside the caller's organisation |
| Produce structured output validated by schema | Have output stored when validation fails (deterministic fallback is stored instead) |

## Critical architecture review

| Area | Finding | Resolution / status |
|---|---|---|
| Overlapping module boundaries | Drills vs experiments; DR plans vs recovery plans; reliability score vs SRE budgets | Boundaries stated: drills = plan/backup recovery exercises; experiments = fault-behaviour tests; DR plan = strategy/approval; recovery plan = ordered runbook; score consumes SLO budgets, does not duplicate them |
| Unnecessary abstractions | A generic workflow engine or event catalog would be over-engineering | No generic engine; pure functions in `app/reliability/` plus explicit tables/services per area; cron parser restricted |
| Microservices vs monolith | Separate reliability service would add network failure modes to a reliability tool | Stay in the existing modular monolith; only scheduler is a separate loop, as existing milestones do |
| Duplicate data ownership | Topology, findings, notifications, audit, AI, SLA data could be duplicated | Single owners: twin graph (twin), findings (M16), notifications (integration platform), audit (security), AI (ai_investigator), SLO/budgets (M14). Scores/snapshots and plan versions are intentional immutable copies |
| Unsafe automation | Automated failover, backup triggering, config enforcement, production chaos | All excluded; `is_automated` rejected; `simulated` constrained true; no connector capability assumed; future automation must use M5/M6 gateway |
| Missing failure states | Notification failure, LLM unavailable, simulation non-recovery, partial restore, stale data, concurrent transitions | Each has explicit behaviour and test case in workflow and roadmap test matrix |
| Independent verification gap | Operator-reported restores and applied control changes cannot be independently proven | Labelled `operator_reported`, actor + timestamp stored and audited; no false certainty |
| Operational bottlenecks | On-demand analyses, scheduler ticks, overview aggregates | Graph size guard; bounded outputs; per-service scheduler commits; pagination; snapshots pruned; no heavy background jobs |
| Scalability | Findings/snapshots/evidence growth; payload size | Indexed tenant-scoped queries; page limits; retention/pruning; 64 KB evidence cap; no payload blobs; future partitioning unnecessary at current scale |
| Security weaknesses | Risk acceptance could hide risk; read access is broad; self-attestation | Expiry reopens risk acceptance; read access is read-only and tenant-scoped; SoD rules and audit; no secret storage; strict validation |
| AI risk | Prompt injection via service names or evidence text; hallucinated evidence; cost | `prompt_guard`, evidence allowlist validation, mandatory uncertainty, deterministic fallback, `reliability:analyze` requirement, rate limits; AI never mutates |
| Deferred features | Automated failover, backup trigger connector, runtime config connector, production chaos, PDF reports, SLA management, auto-incident on backup failure | Explicitly listed as out of scope; each has a safe extension path through M5/M6 approvals and connector capabilities |

### Remaining risks and open questions for Phase 2

1. Confirm whether a cron library already exists in `backend/pyproject.toml`;
   otherwise implement the restricted 5-field parser with the test table.
2. Confirm simulation tick duration and horizon from `twin/simulation.py` for
   the drill/experiment outcome formulas; keep raw tick values in evidence.
3. Confirm exact role-matrix placement with a permission test per role.
4. Confirm notification recipient rules reused for topic `recovery`.
5. Benchmark the graph size guard (2,000 nodes / 10,000 edges) in P2.
6. Reuse `resolve_llm_config` defaults; confirm which provider settings are
   exposed today and that no new secret is required. If no LLM is configured,
   insights use the deterministic path (`ai_generated: false`).
7. Confirm the existing `IncidentService` creation function signature for
   experiment-driven incident creation (workflow 10) and reuse it unchanged.
8. Restore validation and control-complaint evidence remain operator-attested
   until connector capabilities exist.

## Acceptance criteria for the design (Phase 1)

- [x] All four documents exist and are consistent with each other (table names,
      endpoint paths, permissions, state values, counts).
- [x] Every reused module is referenced by its repository path.
- [x] Request modules A–I, the 12 workflows, the 10 frontend pages, the security
      controls and the critical review are covered.
- [x] Nothing in the design requires a production write or infrastructure call.
- [x] `docs/ENGINEERING_STATUS.md` lists M16 as DESIGN COMPLETE / IMPLEMENTATION
      NOT STARTED.
- [x] No application, migration, test or frontend source file changed.
