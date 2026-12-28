# Milestone 16 Phase 2 — Dependency matrix

Status: **Phase 2 planning complete; implementation not started.** This matrix
maps dependencies across M16 components, APIs, services, integrations,
databases, migrations, frontend components and earlier milestones. It is read
with the [architecture review](milestone-16-phase2-architecture-review.md),
[technical specification](milestone-16-phase2-technical-specification.md),
[testing strategy](milestone-16-phase2-testing-strategy.md) and
[risk register](milestone-16-phase2-risk-register.md).

Refinements PC-01 to PC-11 from the architecture review apply throughout.

## 1. Component dependency graph

```mermaid
flowchart TB
    subgraph Foundation["Existing foundation"]
        CORE["core / db / tenancy"]
        SEC["security: permissions, route_policy, audit, prompt_guard"]
        SVC["services table, users, incidents"]
        M12["integrations: connector framework, notifications"]
        M13["twin: topology, simulation, FAULT_KINDS"]
        M14["sre: slos, budgets, reliability_reports"]
        M15["command: timeline append_timeline, postmortems, action items"]
        AI["ai_investigator LLMClient"]
    end
    subgraph Engine["app/reliability pure functions"]
        CONST["constants.py"]
        SCORE["scoring.py"]
        DEPS["dependency_analysis.py"]
        BACK["backup_checks.py"]
        RTO["rto_rpo.py"]
        REC["recovery_steps.py"]
        CTRL["controls.py"]
        EXP["experiments.py"]
        INS["insights.py"]
    end
    subgraph Modules["M16 modules"]
        A["A posture"]
        B["B dependency analysis"]
        C["C runtime controls"]
        D["D backup"]
        E["E recovery orchestration"]
        F["F DR planning"]
        G["G RTO/RPO"]
        H["H resilience testing"]
        I["I insights"]
    end
    subgraph Data["M16 tables 1-21"]
        DB[("PostgreSQL")]
    end
    subgraph Front["Frontend"]
        NAV["AppShell + App routes"]
        PAGES["10 Reliability pages"]
        API["reliabilityApi"]
    end
    SVC --> A
    M14 --> A
    M13 --> B
    M13 --> H
    M13 --> F
    SVC --> C
    SVC --> D
    M12 --> D
    M12 --> E
    M15 --> E
    M14 --> G
    AI --> I
    SEC --> Modules
    CONST --> SCORE
    CONST --> DEPS
    CONST --> BACK
    CONST --> RTO
    CONST --> REC
    CONST --> CTRL
    CONST --> EXP
    CONST --> INS
    Engine --> Modules
    A --> DB
    B --> DB
    C --> DB
    D --> DB
    E --> DB
    F --> DB
    G --> DB
    H --> DB
    I --> DB
    DB --> API
    API --> PAGES
    NAV --> PAGES
```

## 2. Shared foundation dependencies

| Dependency | Exists? | Used by | Risk if changed | Fallback |
|---|---|---|---|---|
| `app.core.db`, `db.base` mixins | Yes | All 21 models | Migration/test drift | Follow existing mixin conventions; no change |
| `TenantScopedMixin` and current user deps | Yes | Every service/route | Cross-tenant leak | Mandatory tenant-scoped helper in every query; tenancy tests |
| `api.deps` current user and session | Yes | All routes | Auth regression | Reuse existing dependency; no new auth path |
| `security.permissions`, `route_policy`, `enforcement` | Yes | 5 new permissions, 93 endpoints | Route exposed without permission | Deny-by-default; 93/93 route-policy coverage test before merge |
| `security_audit.SecurityAuditService` | Yes | All mutations | Audit gap | Record in transaction; audit tests per module |
| `prompt_guard` | Yes | Insights | Prompt injection | Applies to all untrusted text; injection tests |
| `command_common.append_timeline` | Yes (PC-01) | Recovery/DR/experiment incident links | Missing timeline event or duplicate | Use `source_ref`/`idempotency_key`; replay tests |
| `services.incident_service` | Yes | Experiment incident creation (PC-08) | Duplicate incident | Existing create path and idempotent `source_ref` |
| `integrations/platform/notifications` | Yes | Scheduler findings, recovery/experiment events | Notification failure affecting domain | Post-commit delivery, dedupe keys, failure isolated |
| `twin/topology.py` graph functions | Yes | B, F, H, score redundancy/dependency inputs | Wrong findings/blast radius | If graph empty: `data_gaps`, not failures |
| `twin/simulation.py` `FAULT_KINDS`, fault simulation | Yes | H experiments, F drills | Disallowed fault or crash | Allowlist from `FAULT_KINDS`; no simulation = block experiment creation |
| `sre.engine`/`sre_service` SLO summary | Yes | A availability subscore | Wrong availability | If no SLO: 0 with `data_gaps` |
| `ai_investigator.LLMClient` and config | Yes, optional | I insights | Model outage | Deterministic fallback, `verbose` only as snippet text |
| `integrations` connector catalogue | Partial: 19 implemented, 17 catalogue-only | Evidence/attestation only | Misclassification of capability | No M16 connector action; evidence is manual/sync read |
| `execution/adapters.py` | Yes | **Not used** by M16 | Scope violation | Static import test forbids M16 services importing it |
| `alembic` chain ending `fa34b07874e6` | Yes | Migration P1 | Chain fork | `down_revision` fixed; migration test asserts |

## 3. Cross-milestone dependency matrix

| Milestone | State in repo | M16 dependency | Direction | Coupling | Fallback if unavailable |
|---|---|---|---|---|---|
| M9 reliability/scalability/performance | Not implemented | None required; expects standard API/query patterns | None | Low | Document performance assertions in tests; do not claim HA target |
| M10 deployment architecture | Partial (Compose/Dockerfiles) | None at runtime; deployment order documented | M16 → docs | Low | M16 works in local process/Postgres |
| M11 predictive models | Implemented | Optional read-only input for risk insight facts | M16 reads M11 | Low | Insight fact builder omits; `partial_evidence`/limitations |
| M12 integration platform | Implemented | Notification topic `recovery`, connector metadata, Vault secrets | M16 → M12 | Medium | Notification failure isolated; connector failure shows in evidence status |
| M13 digital twin and simulation | Implemented | Graph topology, fault catalogue, simulation functions | M16 → M13 | High | Empty graph yields `data_gaps` and blocks experiments with explicit error |
| M14 SRE | Implemented | `slos`, availability input, reliability reports reference | M16 → M14 | Medium | Missing SLO → data gap, no availability sub score |
| M15 Command Center | Implemented | Timeline, incidents, postmortems, escalations, M15 audit helpers | M16 → M15, M15 ← M16 events | High | Incident creation failure rolls back experiment complete transaction |
| M5 execution gateway / M6 remediation | Implemented | **No dependency**; forbidden by safety boundary | None | Low | No fallback needed; static import guard |

Direction summary: M16 depends on M12, M13, M14, M15 and core security. No
earlier milestone depends on M16 tables or routes, so M16 is additive and can
be reverted without touching M9–M15.

## 4. Database and migration dependency order

Migration revision: `<rev>_milestone_16_reliability_resilience_dr.py`,
`down_revision = "fa34b07874e6"`, `branch_labels = None`,
`depends_on = None`. It creates all 21 tables in one revision; internal order
follows FK edges below. `downgrade()` drops reverse order.

| Order | Table | Depends on (FK) | Referenced by | Notes |
|---|---|---|---|---|
| 1 | `service_reliability_profiles` | `organizations`, `services`, `slos` (SET NULL, PC-03), `users` | versions, findings? no; scores reference service | Unique per `(org, service)` |
| 2 | `service_reliability_profile_versions` | profiles (CASCADE), users | — | Append-only |
| 3 | `reliability_analyses` | organizations, services, users | — | Idempotency partial unique |
| 4 | `reliability_findings` | organizations, services, incidents (SET NULL), users | — | Unique fingerprint; `resolved_at` PC-02 |
| 5 | `resilience_score_snapshots` | organizations, services | — | Unique per fingerprint |
| 6 | `dr_plans` | organizations, users, sites (as text/JSON or existing resource refs per design) | dr_plan_services, dr_plan_versions, drills, recovery_plans, experiments | Unique name per org |
| 7 | `dr_plan_services` | dr_plans CASCADE, services | — | Unique plan/service |
| 8 | `dr_plan_versions` | dr_plans CASCADE, users | dr_plans.approved_version_id SET NULL | No self-approval check |
| 9 | `recovery_drills` | organizations, services?, users | restore_validations, recovery_executions, experiments | `simulated IS TRUE` check PC-04 |
| 10 | `backup_policies` | organizations, services, users | backup_runs, restore_validations | Unique name per org |
| 11 | `backup_runs` | backup_policies (RESTRICT or SET NULL per design), organizations, users | backup_verifications, restore_validations | Partial unique scheduled slot and idempotency |
| 12 | `backup_verifications` | backup_runs CASCADE, users | — | Idempotency; SoD in service |
| 13 | `restore_validations` | backup_runs, backup_policies, recovery_drills, services, users | — | Idempotency |
| 14 | `recovery_plans` | dr_plans, services?, users | recovery_steps, recovery_executions | Version and status |
| 15 | `recovery_steps` | recovery_plans CASCADE | recovery_step_executions | Unique order; optional external references |
| 16 | `recovery_executions` | recovery_plans, recovery_drills, incidents, users | recovery_step_executions | Idempotency; plan snapshot |
| 17 | `recovery_step_executions` | recovery_executions CASCADE, recovery_steps | — | Unique `(execution, step)` |
| 18 | `service_resilience_controls` | services CASCADE, organizations, users | — | Unique `(org, service, type, target_ref)`; applied checks |
| 19 | `resilience_experiments` | organizations, services SET NULL, dr_plans SET NULL, recovery_drills SET NULL, users | resilience_experiment_events | Simulation-only check; no self-approval; blast shape |
| 20 | `resilience_experiment_events` | resilience_experiments CASCADE | — | Unique `(experiment, seq)` |
| 21 | `reliability_insights` | organizations, services SET NULL, users | — | Idempotency; completion check |

Migration blockers:

- P1 needs final column decisions PC-02 (resolved_at), PC-03 (FK rule), PC-04
  (check) approved before writing the revision. They are settled in Phase 2.
- Migration test must run Alembic explicitly because `tests/conftest.py`
  creates schema with `Base.metadata.create_all`; the test needs an isolated
  database or schema and must not rely on conftest metadata.
- Enum columns use `str_enum`; no PostgreSQL `CREATE TYPE` dependency.

## 5. Endpoint dependency matrix (93 endpoints)

Columns: endpoint function(s) with method and path suffix, required permission,
service module, pure engine, primary tables, test file (see testing strategy).
"Idem" follows the API spec: `yes` endpoints accept `Idempotency-Key`;
`yes (required)` on `record_backup_run`. `read` = `reliability:read`,
`manage` = `reliability:manage`, `analyze` = `reliability:analyze`,
`operate` = `reliability:operate`, `approve` = `reliability:approve`.

### 5.1 Overview and profiles (9 endpoints)

| Function(s) | Method + path | Perm | Service | Engine | Tables | Test |
|---|---|---|---|---|---|---|
| `reliability_overview` | GET `/overview` | read | `reliability_score_service` | scoring, rto_rpo | profiles, findings, scores, backups, drills | `test_reliability_api` |
| `posture_report` | GET `/reports/posture` | read | `reliability_analysis_service` | scoring, rto_rpo | all read aggregates | `test_reliability_api` |
| `list_profiles`, `get_profile`, `list_profile_versions`, `get_service_reliability` | GET `/profiles`, GET `/profiles/{id}`, GET `/profiles/{id}/versions`, GET `/services/{sid}/reliability` | read | `reliability_profile_service` | scoring, rto_rpo | 1, 2, 3, 4, 5, 18 | `test_reliability_api` |
| `create_profile` (idem) | POST `/profiles` | manage | `reliability_profile_service` | scoring | 1, 2 | `test_reliability_api` |
| `update_profile` | PUT `/profiles/{id}` | manage | `reliability_profile_service` | scoring | 1, 2 | `test_reliability_api` |
| `delete_profile` | DELETE `/profiles/{id}` | manage | `reliability_profile_service` | — | 1, 2 | `test_reliability_api` |

### 5.2 Analyses, graph and findings (15 endpoints)

| Function(s) | Method + path | Perm | Service | Engine | Tables | Test |
|---|---|---|---|---|---|---|
| `run_analysis` (idem) | POST `/analyses` | analyze | `reliability_analysis_service` | dependency_analysis, scoring | 3, 4, 5 | `test_reliability_api` |
| `list_analyses`, `get_analysis` | GET `/analyses`, GET `/analyses/{id}` | read | `reliability_analysis_service` | — | 3 | `test_reliability_api` |
| `dependency_graph`, `dependency_failure_analysis` | GET `/dependencies/graph`, GET `/dependencies/failure-analysis` | read | `reliability_analysis_service` | dependency_analysis | M13 twin (read), 4 | `test_reliability_api` |
| `dependency_cascade`, `dependency_blast_radius` | GET `/dependencies/cascade`, GET `/dependencies/blast-radius` | read | `reliability_analysis_service` | dependency_analysis | M13 twin (read) | `test_reliability_api` |
| `list_findings`, `get_finding` | GET `/findings`, GET `/findings/{id}` | read | reliability_finding service methods | — | 4 | `test_reliability_api` |
| `create_finding` (idem) | POST `/findings` | manage | reliability_finding service | dependency_analysis | 4 | `test_reliability_api` |
| `acknowledge_finding`, `resolve_finding`, `risk_accept_finding`, `reopen_finding` (each idem) | POST `/findings/{id}/acknowledge`, `/resolve`, `/risk-accept`, `/reopen` | manage | reliability_finding service | constants | 4 | `test_reliability_api` |
| `link_finding_incident` (idem) | POST `/findings/{id}/link-incident` | operate | reliability_finding service | — | 4, M15 incidents/timeline | `test_reliability_e2e` |

### 5.3 Scores, controls and objectives (8 endpoints)

| Function(s) | Method + path | Perm | Service | Engine | Tables | Test |
|---|---|---|---|---|---|---|
| `compute_scores` (idem) | POST `/scores/compute` | analyze | `reliability_score_service` | scoring | 1–5, 10–18 | `test_reliability_api` |
| `list_scores`, `latest_score`, `score_history` | GET `/scores`, GET `/scores/services/{sid}/latest`, `/history` | read | `reliability_score_service` | scoring | 5 | `test_reliability_api` |
| `list_service_controls` | GET `/services/{sid}/controls` | read | `reliability_profile_service` | controls | 18 | `test_controls_api` |
| `upsert_service_control` (idem) | POST `/services/{sid}/controls` | manage | `reliability_profile_service` | controls | 18 | `test_controls_api` |
| `list_objectives`, `objective_trend` | GET `/objectives`, GET `/objectives/services/{sid}/trend` | read | `reliability_score_service` | rto_rpo | 1, 9, 13, 16 | `test_objectives_api` |

### 5.4 DR plans and drills (15 endpoints)

| Function(s) | Method + path | Perm | Service | Engine | Tables | Test |
|---|---|---|---|---|---|---|
| `list_dr_plans`, `get_dr_plan`, `list_dr_plan_versions`, `dr_plan_readiness` | GET `/dr-plans`, `/dr-plans/{id}`, `/versions`, `/readiness` | read | `dr_plan_service` | rto_rpo | 6, 7, 8, 9 | `test_dr_api` |
| `create_dr_plan` (idem) | POST `/dr-plans` | manage | `dr_plan_service` | — | 6, 7 | `test_dr_api` |
| `update_dr_plan` | PUT `/dr-plans/{id}` | manage | `dr_plan_service` | — | 6, 7 | `test_dr_api` |
| `submit_dr_plan`, `retire_dr_plan` (each idem) | POST `/dr-plans/{id}/submit`, `/retire` | manage | `dr_plan_service` | — | 6, 8 | `test_dr_api` |
| `approve_dr_plan` (idem) | POST `/dr-plans/{id}/approve` | approve | `dr_plan_service` | — | 6, 8 | `test_dr_api` |
| `list_drills`, `get_drill` | GET `/drills`, GET `/drills/{id}` | read | `dr_plan_service` | — | 9 | `test_dr_api` |
| `create_drill`, `start_drill`, `complete_drill`, `cancel_drill` (each idem) | POST `/drills`, `/drills/{id}/start`, `/complete`, `/cancel` | operate | `dr_plan_service` | rto_rpo, twin | 9, M13 twin | `test_dr_api` |

### 5.5 Backup and restore (17 endpoints)

| Function(s) | Method + path | Perm | Service | Engine | Tables | Test |
|---|---|---|---|---|---|---|
| `list_backup_policies`, `get_backup_policy`, `list_backup_runs`, `get_backup_run`, `list_backup_verifications`, `backup_compliance`, `list_restore_validations`, `get_restore_validation` | GET under `/backups/policies`, `/backups/runs`, `/backups/runs/{id}/verifications`, `/backups/compliance`, `/backups/restores` | read | `backup_service`, `restore_service` | backup_checks | 10–13 | `test_backup_api` |
| `create_backup_policy` (idem), `update_backup_policy`, `retire_backup_policy` (idem) | POST `/backups/policies`, PUT `/backups/policies/{id}`, POST `/retire` | manage | `backup_service` | backup_checks | 10 | `test_backup_api` |
| `record_backup_run` (idem required) | POST `/backups/runs` | operate | `backup_service` | backup_checks | 11 | `test_backup_api` |
| `complete_backup_run`, `cancel_backup_run`, `record_backup_verification` (each idem) | POST `/backups/runs/{id}/complete`, `/cancel`, `/verifications` | operate | `backup_service` | backup_checks | 11, 12, 4 | `test_backup_api` |
| `create_restore_validation`, `complete_restore_validation` (each idem) | POST `/backups/restores`, `/backups/restores/{id}/complete` | operate | `restore_service` | rto_rpo, backup_checks | 13, 4, 9 | `test_backup_api` |

### 5.6 Recovery plans and executions (17 endpoints)

| Function(s) | Method + path | Perm | Service | Engine | Tables | Test |
|---|---|---|---|---|---|---|
| `list_recovery_plans`, `get_recovery_plan`, `list_recovery_executions`, `get_recovery_execution` | GET `/recovery-plans`, `/recovery-plans/{id}`, `/recovery-executions`, `/recovery-executions/{id}` | read | `recovery_service` | recovery_steps, rto_rpo | 14–17 | `test_recovery_api` |
| `create_recovery_plan` (idem), `update_recovery_plan`, `retire_recovery_plan` (idem) | POST `/recovery-plans`, PUT `/recovery-plans/{id}`, POST `/retire` | manage | `recovery_service` | recovery_steps | 14, 15 | `test_recovery_api` |
| `approve_recovery_plan` (idem) | POST `/recovery-plans/{id}/approve` | approve | `recovery_service` | recovery_steps | 14, 15 | `test_recovery_api` |
| `create_recovery_execution` (idem) | POST `/recovery-executions` | operate | `recovery_service` | recovery_steps | 14–17, M15 | `test_recovery_api` |
| `approve_recovery_execution` (idem) | POST `/recovery-executions/{id}/approve` | approve | `recovery_service` | — | 16 | `test_recovery_api` |
| `start_recovery_execution`, `start_recovery_step`, `complete_recovery_step`, `pause_recovery_execution`, `resume_recovery_execution`, `complete_recovery_execution`, `abort_recovery_execution` (each idem) | POST `/recovery-executions/{id}/start`, `/steps/{sid}/start`, `/steps/{sid}/complete`, `/pause`, `/resume`, `/complete`, `/abort` | operate | `recovery_service` | recovery_steps, rto_rpo | 16, 17, 4, 9, M15 timeline | `test_recovery_api` |

### 5.7 Experiments (8 endpoints)

| Function(s) | Method + path | Perm | Service | Engine | Tables | Test |
|---|---|---|---|---|---|---|
| `list_experiments`, `get_experiment`, `list_experiment_events` | GET `/experiments`, `/experiments/{id}`, `/experiments/{id}/events` | read | `experiment_service` | experiments | 19, 20 | `test_experiments` |
| `create_experiment` (idem) | POST `/experiments` | operate | `experiment_service` | experiments | 19, 20 | `test_experiments` |
| `approve_experiment` (idem) | POST `/experiments/{id}/approve` | approve | `experiment_service` | experiments | 19, 20 | `test_experiments` |
| `start_experiment`, `abort_experiment`, `complete_experiment` (each idem) | POST `/experiments/{id}/start`, `/abort`, `/complete` | operate | `experiment_service` | experiments, twin simulation | 19, 20, M13, M15 incident/timeline | `test_experiments` |

### 5.8 Insights and evidence (4 endpoints)

| Function(s) | Method + path | Perm | Service | Engine | Tables | Test |
|---|---|---|---|---|---|---|
| `list_insights`, `get_insight` | GET `/insights`, GET `/insights/{id}` | read | `reliability_insights_service` | insights | 21 | `test_reliability_insights` |
| `generate_insight` (idem) | POST `/insights` | analyze | `reliability_insights_service` | insights, AI client | 21, read-only inputs | `test_reliability_insights` |
| `list_evidence` | GET `/evidence` | read | reliability evidence service method | — | projection over 3, 4, 5, 11–13, 16, 19, 21 | `test_evidence_api` |

Count check: 9 + 15 + 8 + 15 + 17 + 17 + 8 + 4 = 93 functions covering all 93
endpoint rows. `reliability-finding service` above denotes methods of
`reliability_finding_service.py`; the file exists as a service even if folded
into `reliability_analysis_service` at implementation, in which case endpoints
keep the same service module.

## 6. Frontend page dependency matrix

All ten pages call the shared HTTP client through one new object,
`reliabilityApi`, added to `frontend/src/api/endpoints.ts`; all request and
response types are added to `frontend/src/api/types.ts` (no `api/reliability.ts`
module). Method names below are the proposed camelCase names, mapped one-to-one
to the 93 endpoint functions in §5. Pages share only
`frontend/src/components/reliability/` helpers (loading, empty, error,
permission-denied, badges, confirm dialog, chart-with-table) and `Page<T>`;
no page imports another page's state.

| # | Page (route) | Page file | `reliabilityApi` methods used | Types from `api/types.ts` | Gating (per API spec §Permissions) | Test file |
|---|---|---|---|---|---|---|
| 1 | Reliability Overview (`/reliability`) | `ReliabilityOverviewPage.tsx` | `getOverview`, `getPostureReport`, `runAnalysis`, `listFindings`, `listScores`, `listProfiles`, `createProfile` | `ReliabilityOverview`, `PostureReport`, `ReliabilityAnalysis`, `ReliabilityFinding`, `ResilienceScore`, `ReliabilityProfile` | read for view; `analyze` for `runAnalysis`; `manage` for `createProfile` | `ReliabilityOverviewPage.test.tsx` |
| 2 | Service Resilience Detail (`/reliability/services/:serviceId`) | `ServiceResiliencePage.tsx` | `getServiceReliability`, `getProfile`, `listProfileVersions`, `updateProfile`, `latestScore`, `scoreHistory`, `listServiceControls`, `upsertServiceControl`, `listFindings`, `listDrills`, `listRecoveryExecutions`, `listObjectives`, `objectiveTrend` | `ServiceReliability`, `ReliabilityProfile`, `ReliabilityProfileVersion`, `ResilienceScore`, `ServiceResilienceControl`, `TimelinePoint`, `ObjectiveTrendPoint` | read for view; `manage` for profile edit/control upsert; `analyze` for recompute; `operate` for execution start | `ServiceResiliencePage.test.tsx` |
| 3 | Dependency and Blast-Radius Explorer (`/reliability/dependencies`) | `DependencyExplorerPage.tsx` | `dependencyGraph`, `failureAnalysis`, `dependencyCascade`, `dependencyBlastRadius`, `runAnalysis`, `listAnalyses`, `getAnalysis` | `DependencyGraphView`, `FailureAnalysis`, `DependencyCascade`, `BlastRadiusResult`, `ReliabilityAnalysis` | read for on-the-fly cascade; `analyze` to persist an analysis | `DependencyExplorerPage.test.tsx` |
| 4 | Backup Inventory (`/reliability/backups`) | `BackupInventoryPage.tsx` | `listBackupPolicies`, `createBackupPolicy`, `updateBackupPolicy`, `retireBackupPolicy`, `listBackupRuns`, `recordBackupRun`, `getBackupRun`, `completeBackupRun`, `cancelBackupRun`, `backupCompliance` | `BackupPolicy`, `BackupRun`, `BackupCompliance`, `Page<T>` | read for view; `manage` for policy create/edit/retire; `operate` for runs | `BackupInventoryPage.test.tsx` |
| 5 | Backup Verification (`/reliability/backups/verification`) | `BackupVerificationPage.tsx` | `listBackupRuns`, `getBackupRun`, `listBackupVerifications`, `recordBackupVerification`, `listRestoreValidations`, `createRestoreValidation`, `getRestoreValidation`, `completeRestoreValidation` | `BackupRun`, `BackupVerification`, `RestoreValidation` | read for view; `operate` for verification and restore validation; `approve` for SoD override | `BackupVerificationPage.test.tsx` |
| 6 | Recovery Operations (`/reliability/recovery`) | `RecoveryOperationsPage.tsx` | `listRecoveryPlans`, `createRecoveryPlan`, `updateRecoveryPlan`, `approveRecoveryPlan`, `retireRecoveryPlan`, `listRecoveryExecutions`, `createRecoveryExecution`, `getRecoveryExecution`, `approveRecoveryExecution`, `startRecoveryExecution`, `startRecoveryStep`, `completeRecoveryStep`, `pauseRecoveryExecution`, `resumeRecoveryExecution`, `completeRecoveryExecution`, `abortRecoveryExecution` | `RecoveryPlan`, `RecoveryStep`, `RecoveryExecution`, `RecoveryStepExecution` | read for view; `manage` plans; `approve` plan/execution; `operate` execution and steps | `RecoveryOperationsPage.test.tsx` |
| 7 | Disaster Recovery Plans (`/reliability/dr-plans`) | `DRPlansPage.tsx` | `listDrPlans`, `createDrPlan`, `getDrPlan`, `updateDrPlan`, `submitDrPlan`, `approveDrPlan`, `retireDrPlan`, `listDrPlanVersions`, `drPlanReadiness`, `listDrills`, `createDrill`, `getDrill`, `startDrill`, `completeDrill`, `cancelDrill` | `DRPlan`, `DRPlanService`, `DRPlanVersion`, `DRPlanReadiness`, `RecoveryDrill` | read for view; `manage` create/edit/submit/retire; `approve` approve; `operate` drills | `DRPlansPage.test.tsx` |
| 8 | RTO/RPO Dashboard (`/reliability/objectives`) | `RtoRpoDashboardPage.tsx` | `listObjectives`, `objectiveTrend`, `getProfile`, `updateProfile`, `scoreHistory`, `listScores` | `ObjectiveSummary`, `ObjectiveTrendPoint`, `ReliabilityProfile`, `ResilienceScore` | read for view; `manage` objective edit via profile; `analyze` compute | `RtoRpoDashboardPage.test.tsx` |
| 9 | Resilience Testing Lab (`/reliability/testing`) | `ResilienceTestingPage.tsx` | `listExperiments`, `createExperiment`, `getExperiment`, `approveExperiment`, `startExperiment`, `abortExperiment`, `completeExperiment`, `listExperimentEvents`, `listDrills` | `ResilienceExperiment`, `ResilienceExperimentEvent`, `RecoveryDrill` | read for view; `operate` create/start/abort/complete; `approve` approve | `ResilienceTestingPage.test.tsx` |
| 10 | Recovery Evidence and Reports (`/reliability/evidence`) | `RecoveryEvidencePage.tsx` | `listEvidence`, `getPostureReport`, `listInsights`, `getInsight`, `generateInsight` | `EvidenceItem`, `PostureReport`, `ReliabilityInsight`, `Page<T>` | read for evidence/posture/export JSON; `analyze` for `generateInsight` | `RecoveryEvidencePage.test.tsx` |

Shared shell and routing dependencies (owned by P6, touched once):

| File | Change | Depends on |
|---|---|---|
| `frontend/src/api/types.ts` | reliability type block (enums as string unions matching backend enums) | API spec schemas; can start as soon as P0 contract is fixed, finished before pages |
| `frontend/src/api/endpoints.ts` | `reliabilityApi` object; reuse `newIdempotencyKey` for mutation headers (all 35 mutating POST/PUT/PATCH/DELETE calls that carry an idempotency key send `Idempotency-Key`) | 93 route paths and request types |
| `frontend/src/App.tsx` | 10 routes under `ProtectedLayout` | pages exported; route paths per design table |
| `frontend/src/components/AppShell.tsx` | one "Reliability" nav group with second-level tab bar | route list |
| `frontend/src/components/reliability/` | shared states, badges (severity label + icon; simulated; estimate; low-confidence), confirm dialog, chart+table | types |
| `frontend/src/lib/reliability.ts` | small display helpers (score grade, confidence label, status tone) | types |

Page → test dependency order: `api/types.ts` + `api/endpoints.ts` → shared
`components/reliability/` → pages 1, 4, 7, 8 can be built in parallel (list +
form pages) → pages 2, 3, 5, 6, 9, 10 (detail/operational pages) → route
registration and browser checks. Vitest mocks `reliabilityApi` at the module
boundary; no page test needs the backend.

---

## 7. Integration dependency matrix

| Integration | Class | Existing asset (verified in repo) | What M16 consumes | Blocking risk | Fallback if unavailable |
|---|---|---|---|---|---|
| Service inventory, tiers, ownership | A | `services` table + service endpoints | Profile targets, analysis scope, scoring inputs | R-22 | None needed; degrade to `data_gaps` if service lacks tier/owner |
| SLO availability input | A | M14 `slos`, `sre_service.py` | Availability subscore, objective rows, `rto_rpo` measurement source | R-22 | `data_gaps` entry; availability subscore 0 per `resilience-v1` (no renormalisation) |
| Dependency graph, SPOF, blast radius, cascade, failure domains | A | `app/twin/topology.py`: `build_twin_graph` (:163), `blast_radius`, `cascading_failure`, `failure_domains`, `shared_dependencies`, `critical_paths` | Module D analyses, dependency resilience subscore, workflow 8 | R-21, R-22 | Empty graph → analysis still stores with `data_gaps`; explorer shows empty state |
| Fault simulation for drills and experiments | A | `app/twin/simulation.py`: `run_fault_simulation` (:634), `resolve_what_if` (:749), `FAULT_KINDS` (:103) | Experiment run, drill result linkage | R-02, R-21 | Simulation is deterministic and local; no external fallback needed. If twin has no node for target, experiment start rejected 409 |
| Incident creation + timeline | A | Incident service; `command_common.append_timeline` (:201, PC-01); `TimelineEventType.recovery` exists | Workflow 6 (DR activation), workflow 9 `create_incident`; finding link-incident | R-16, R-22 | Incident creation failure rolls back `complete_experiment` (R-16); linking is optional metadata |
| Notifications | A | M12 notification service, topic `recovery` | Backup failed, verification overdue, control gap, experiment completed/failed, recovery execution failed | R-17 | Post-commit; failure logged and swallowed, never rolls back the mutation |
| Security audit chain | A | `SecurityAuditService.record`, `verify_chain` | Every M16 mutation | R-28 | Mandatory in transaction; failure rolls back (no silent unaudited mutation) |
| AI LLM provider for insights | B | Existing LLM client/config resolver used by M11/M14 AI features; timeout constant 20 s in `constants.py` | Workflow 10 narrative | R-07, R-08 | Deterministic fallback narrative (`ai_generated: false`) on provider error, timeout, invalid output or guard rejection |
| Cron schedule evaluation | B | No cron library in `backend/pyproject.toml` (verified) | Backup scheduling, drill scheduling, "next due" display | R-20 | In-house 5-field parser with `zoneinfo`; invalid expressions rejected at write time; unsupported macros (`@daily`) rejected |
| Connector telemetry evidence for controls | B | Existing sync summaries and authorized probe data only | `telemetry_evidence` on observations | R-24 | Manual evidence entry by `operate`; observation source `unknown` when nothing recorded |
| Backup run ingestion | B | API ingest only (`record_backup_run`) | Workflow 4, RPO calculation | R-24 | Manual record; scheduler marks `missed` for schedules with no run |
| Storage/backup creation and restore execution | D | None (no connector capability) | Not integrated | R-01, R-23 | Evidence only: operator records run/verification/restore result |
| Runtime control detection and application | C/D | None (no configuration adapter; execution adapters allowlist HTTP + Docker only, and are NOT imported by M16) | Attestation + recommendation record only | R-01, R-09 | Three-level model keeps evidence, recommendation and applied attestation separate; no apply button |
| Chaos/failover on real infrastructure | D | None | Not integrated | R-01, R-02 | Simulation only (`simulated IS TRUE` DB check, PC-04) |
| Frontend hosting/preview | A | `frontend/` Vite app; preview on port 3000 | Browser checks in P6/P9 | R-26 | — |
| Existing Alembic chain | A | Head `fa34b07874e6` (M15) | One new revision chained from it | R-11 | — |

No new connector, connector capability, storage adapter, cloud API, execution
adapter or third-party dependency is added by M16 (PC-06). The only new
integration surface is the existing LLM provider through the shared client and
the existing notification/audit/incident services.

---

## 8. Phase dependency graph and parallelization (P0–P9)

Phases follow
[implementation roadmap § Phase sequence](milestone-16-implementation-roadmap.md#phase-sequence).
Each phase has one owner (role or implementer) and ends with the exit gate
stated there; no phase starts before its hard prerequisites pass.

```mermaid
graph LR
  P0[P0 Contract and scaffolding] --> P1[P1 Data model and migration]
  P1 --> P2[P2 Deterministic engine]
  P1 --> P3[P3 Services/API: reliability core]
  P1 --> P4[P4 Services/API: DR, drills, recovery]
  P1 --> P5[P5 Services/API: backups, restores, scheduler]
  P2 --> P3
  P2 --> P4
  P2 --> P5
  P3 --> P6[P6 Frontend]
  P4 --> P6
  P5 --> P6
  P2 --> P7[P7 AI insights]
  P3 --> P7
  P5 --> P7
  P6 --> P8[P8 Integration, regression, security hardening]
  P7 --> P8
  P8 --> P9[P9 Final verification and release]
```

| Phase | Owns (files) | Hard prerequisites | Can parallelize with | Exit gate |
|---|---|---|---|---|
| P0 | `security/permissions.py` (+ role sets), `security/route_policy.py` (key convention `reliability.<fn>` prepared), `app/reliability/__init__.py`, `constants.py`, schema module headers, `core/config.py` (2 settings), `api/v1/__init__.py` router placeholder | None | — | Existing backend suite green (no regressions), compile OK; frontend unchanged |
| P1 | `models/reliability.py`, `models/enums.py`, `models/__init__.py`, one Alembic revision from `fa34b07874e6`, `tests/test_reliability_migration.py` | P0 | — | `alembic upgrade head` on `sentinel_test`; migration tests pass; full backend suite green |
| P2 | `app/reliability/{scoring,dependency_analysis,backup_checks,rto_rpo,recovery_steps,controls,experiments,insights,constants}.py`, `tests/test_reliability_engine*.py` | P1 (enums/constants only; pure functions take plain dicts, no DB) | P3–P5 can start against agreed engine signatures once P2 signatures are frozen; tests written per function alongside | Engine unit tests pass; no DB session used in engine tests |
| P3 | `services/reliability_profile_service.py`, `reliability_analysis_service.py` (incl. findings), `reliability_score_service.py`, `api/v1/reliability.py` (core groups), `schemas/reliability.py` (core), route-policy entries for overview/profiles/analyses/dependencies/findings/scores/controls/objectives, tests | P1, P2; P0 route-policy convention | P4, P5 (different service files; shared `api/v1/reliability.py` router edited by P3 owner, P4/P5 add route groups by merge order or separate router registration files if needed — single owner per file at a time) | Core group tests pass; 93-endpoint route-policy count partial (all routes added so far registered) |
| P4 | `services/dr_plan_service.py`, `recovery_service.py`, `api/v1/reliability.py` (DR/drills/recovery groups), schemas, tests | P2, P3 shared foundation (transaction/idem/audit helpers) | P5 | DR/recovery tests pass including SoD and state-machine tests |
| P5 | `services/backup_service.py`, `restore_service.py`, `reliability_scheduler.py`, `main.py` lifespan hook, `core/config.py` settings wiring, scheduler tests | P2, P3 shared foundation | P4 | Backup/restore/scheduler tests pass; full route-policy count 93/93 with P3+P4 |
| P6 | `frontend/src/api/types.ts`, `api/endpoints.ts`, `components/reliability/*`, `lib/reliability.ts`, 10 pages + tests, `App.tsx`, `AppShell.tsx` | API contract fixed (P3–P5 route list); can begin types/mocks from P0 contracts | P7 (backend-only) | `npm run typecheck`, `npm run test -- --run`, `npm run build` pass; browser check at 390/768/1440 on 10 routes |
| P7 | `services/reliability_insights_service.py`, insight prompt/fallback in `app/reliability/insights.py`, `api/v1/reliability.py` insights group, tests | P2 insights engine, P3 evidence/analysis services, P5 scheduler hook (if insight triggers) | P6 | Insight tests pass (deterministic fallback, prompt guard, no mutation) |
| P8 | Cross-cutting tests (`tests/test_reliability_e2e.py`, permission/security/concurrency suites), docs updates from built behaviour (`docs/milestone-16-*`, `ENGINEERING_STATUS.md`, `CHANGELOG.md` if present) | P3–P7 | — | All new suites + existing suite pass; live API script for 12 workflows; browser checks; docs link check |
| P9 | Final verification only (no feature edits) | P8 | — | Backend full suite, compile/import, frontend typecheck/test/build, browser check rerun after the last edit; no open failing checks |

Parallelization rules:

- P3, P4, P5 are separate service files but share `api/v1/reliability.py` and
  `schemas/reliability.py`. To parallelize safely, each adds a clearly bounded
  section (imports + router include lines reserved at the top), or the P3 owner
  creates the router file first with three include blocks; only one implementer
  edits a shared file at a time.
- Shared registry files are owned by one phase only:
  `models/enums.py`, `models/__init__.py` (P1), `security/permissions.py`
  (P0/P1), `security/route_policy.py` (each API phase appends its own entries
  under the `reliability.` prefix — append-only, no conflicts with other
  modules), `api/v1/__init__.py` (P3 once), `main.py` lifespan (P5 once),
  `core/config.py` (P0 once), frontend `api/types.ts` and `api/endpoints.ts`
  (P6 only).
- Tests for a module are written in the same phase that introduces it; P8
  adds only cross-module, security, concurrency and E2E suites.

Table-to-phase mapping (21 tables):

| Phase | Tables |
|---|---|
| P1 (all schema + migration) | 1–21 |
| P3 first use | 1 `service_reliability_profiles`, 2 `service_reliability_profile_versions`, 3 `reliability_analyses`, 4 `reliability_findings`, 5 `resilience_score_snapshots`, 9 `recovery_drills`, 18 `service_resilience_controls` |
| P4 first use | 6 `dr_plans`, 7 `dr_plan_services`, 8 `dr_plan_versions`, 14 `recovery_plans`, 15 `recovery_steps`, 16 `recovery_executions`, 17 `recovery_step_executions` |
| P5 first use | 10 `backup_policies`, 11 `backup_runs`, 12 `backup_verifications`, 13 `restore_validations` |
| P6 first use | 19 `resilience_experiments`, 20 `resilience_experiment_events` (API in P4/P5 boundary; UI page 9) |
| P7 first use | 21 `reliability_insights` |

Endpoint-group-to-phase mapping:

| Endpoint group (§5) | Count | Phase |
|---|---|---|
| 5.1 Overview + profiles | 9 | P3 |
| 5.2 Analyses, graph, findings | 15 | P3 |
| 5.3 Scores, controls, objectives | 8 | P3 |
| 5.4 DR plans + drills | 15 | P4 |
| 5.5 Backups, verifications, restores | 17 | P5 |
| 5.6 Recovery plans + executions | 17 | P4 |
| 5.7 Experiments | 8 | P4/P5 (engine P2; incident link uses M15) |
| 5.8 Insights + evidence | 4 | P7 insights (3); evidence in P3/P8 (1) |
| **Total** | **93** | |

Blocking risks for phase sequencing: R-11 (schema drift blocks P1 exit),
R-12 (migration not exercised by conftest — addressed by dedicated migration
test in P1), R-13 (route policy incomplete blocks any API phase exit), R-21
(twin graph availability blocks P2/P3 dependency analysis exit), R-22
(M13–M15 helper contract drift blocks P4/P5 integration hooks), R-01/R-02
(execution boundary and simulation-only contract block P4/P5 experiment exit),
R-25 (scope; mitigated by parallel phases and per-phase exit gates).

---

## 9. Test dependency matrix and CI order

These are the commands Phase 3 must run at each exit gate. They are listed
from the repository's existing configuration; no M16 test exists yet, so none
of these was executed for this planning phase.

| Test layer | Depends on | DB / service needed | Command (from repo root unless noted) | Gate |
|---|---|---|---|---|
| Backend compile + import | P0 | none | `cd backend && .venv/bin/python -m compileall -q app && .venv/bin/python -c "import app.main"` | P0, every phase |
| Existing backend regression | P0 | PostgreSQL `sentinel_test` | `cd backend && TEST_DATABASE_URL='postgresql+psycopg://postgres@127.0.0.1:5432/sentinel_test' .venv/bin/python -m pytest -q -ra` | P0, P1, P8, P9 |
| Migration tests | P1 | PostgreSQL `sentinel_test` (or a dedicated empty DB for Alembic; conftest uses `Base.metadata.create_all`, so the migration test must drive Alembic explicitly on an isolated database and drop M16 tables afterwards) | `cd backend && TEST_DATABASE_URL='postgresql+psycopg://postgres@127.0.0.1:5432/sentinel_test' .venv/bin/python -m pytest -q tests/test_reliability_migration.py` | P1 |
| Engine unit tests (no DB) | P2 | none | `cd backend && .venv/bin/python -m pytest -q tests/test_reliability_engine*.py` | P2 |
| API/service/permission tests | P3–P5, P7 | `sentinel_test` | `cd backend && TEST_DATABASE_URL='postgresql+psycopg://postgres@127.0.0.1:5432/sentinel_test' .venv/bin/python -m pytest -q tests/test_reliability_api.py tests/test_backup_api.py tests/test_dr_api.py tests/test_recovery_api.py tests/test_experiments.py tests/test_controls_api.py tests/test_objectives_api.py tests/test_reliability_insights.py tests/test_evidence_api.py` | P3–P5, P7 |
| Full backend suite on final code | all backend phases | `sentinel_test` | same command as "Existing backend regression" | P8, P9 (rerun after last edit) |
| Frontend typecheck | P6 | none | `cd frontend && npm run typecheck` | P6, P9 |
| Frontend unit/component tests | P6 | none | `cd frontend && npm run test -- --run` | P6, P9 |
| Frontend production build | P6 | none | `cd frontend && npm run build` | P6, P9 |
| Browser checks (10 routes × 390/768/1440) | P6 page, P5 backend for live data | preview server on port 3000 + backend API on 8000 with dev DB `sentinel`; signed-in QA account created for the check and deleted afterwards | browser tool (`mcp__mlai__browser`) against `http://127.0.0.1:3000` | P6, P8, P9 (rerun after last edit) |
| Live API workflow script (12 workflows) | P3–P7 | dev DB `sentinel` via backend on 127.0.0.1:8000 | project-local Python script run with `backend/.venv/bin/python`; QA records named `qa-m16-*@sentinel.local` and removed afterwards | P8 |

Recommended single-command CI order (fail-fast):

1. Backend compile/import.
2. Backend migration test (isolated DB).
3. Backend full `pytest -q -ra` (includes engine, API, permission, security,
   concurrency, scheduler tests).
4. Frontend `npm run typecheck`.
5. Frontend `npm run test -- --run`.
6. Frontend `npm run build`.
7. Browser checks (after preview starts).
8. Live API workflow script.

Test-file placement follows the current repository convention:
`backend/tests/test_*.py` with `conftest.py` fixtures (`admin`, `db`, `auth`,
`client`), and `frontend/src/pages/*.test.tsx` or `frontend/src/test/*.test.tsx`
run by Vitest. The suite-count expectation at P9 is "existing backend tests (252 test
functions in 16 test modules; last recorded run 255 passed) + new M16 tests,
all passing"; exact new counts come from the files written in Phase 3.

---

## 10. Critical path and blocking dependencies summary

The critical path is:

1. **PC confirmation and contract freeze** — confirm PC-01 to PC-11 (risk
   register R-11, R-27) before any model code.
2. **P0** permissions + constants + settings (R-13).
3. **P1** 21 models + migration + migration test — blocks everything backend
   (R-11, R-12).
4. **P2** pure engine functions for the eight engine modules; the cron parser
   and scoring are on the critical path for P3/P5 (R-20, R-09, R-10).
5. **P3** reliability core services + API (profiles, analyses, dependency
   analysis, findings, scores) — blocks P4/P5 shared helpers and P6 overview,
   detail, dependency pages (R-13, R-15, R-21).
6. **P4 + P5 in parallel** — DR/recovery (SoD, state machines, R-03, R-14) and
   backups/restores/scheduler (R-18, R-19); both depend on twin simulation
   (R-21, R-22) and `command_common.append_timeline` (PC-01).
7. **P6 frontend** (10 pages + `reliabilityApi`) and **P7 insights** in
   parallel; both blocked on the 93-endpoint contract being fixed (R-25).
8. **P8 integration hardening** — 93/93 route-policy test, permission matrix,
   concurrency, E2E workflow script, browser checks (R-13, R-15, R-26).
9. **P9 final verification** on the final code, rerun after the last edit
   (R-30).

Hard blockers outside code:

- Migration approval and schema freeze (the 21 tables and PC-02/03/04 changes).
- Availability of M13 twin graph data and M14/M15 functions in the same
  environment for integration tests (R-21, R-22).
- A running PostgreSQL `sentinel_test` and dev database (environment-local
  credentials; not stored in docs — AD-07).
- LLM provider settings for insight tests: not needed for unit tests because
  fallback is deterministic; needed only for a live provider check (R-08).
- Docker-free environment: M10 has no runtime host Docker, so deployment of
  the combined stack is not verified in this workspace (R-23, AD-01).

See [Risk register](milestone-16-phase2-risk-register.md) for the full R-IDs,
likelihood/impact scores and mitigations, and
[Testing strategy](milestone-16-phase2-testing-strategy.md) for test detail.
