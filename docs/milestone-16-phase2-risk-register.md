# Milestone 16 Phase 2 — Risk register

Status: **planning complete; implementation not started.** This register covers
the planned implementation of Milestone 16 (Reliability Engineering). Scores
are planning estimates of residual risk after the design controls and the
proposed refinements PC-01 to PC-11 are applied; they are not measurements.
Risk IDs are referenced by the
[dependency matrix](milestone-16-phase2-dependency-matrix.md),
[testing strategy](milestone-16-phase2-testing-strategy.md) and
[architecture review](milestone-16-phase2-architecture-review.md).

Scope: 21 tables, 93 endpoints, 12 workflows, 9 engine modules, 1 scheduler and
10 frontend pages.

## 1. Scoring scale and definitions

Likelihood (probability the risk materialises during Phase 3 or first release):

| Score | Meaning |
|---|---|
| 1 | Rare — would require an unusual sequence of events |
| 2 | Unlikely — possible but existing conventions make it not expected |
| 3 | Possible — has happened in earlier milestones of this repository |
| 4 | Likely — expected without a deliberate control |
| 5 | Almost certain — will happen unless blocked |

Impact (effect on users, data, safety or delivery):

| Score | Meaning |
|---|---|
| 1 | Negligible — cosmetic or easily corrected |
| 2 | Minor — small rework, no user-visible defect |
| 3 | Moderate — a workflow fails or is delayed; workaround exists |
| 4 | Major — wrong reliability decision, data exposure within one tenant, or a phase blocked |
| 5 | Severe — any real failover/chaos/restore action, cross-tenant data exposure, or a false "recovered" claim |

Risk score = likelihood × impact. Rating bands: **Critical 20–25**,
**High 12–19**, **Medium 6–11**, **Low 1–5**.

Status values: `Open` (not yet implemented), `Mitigated` (control built and
tested in Phase 3 — set only with a passing check), `Monitoring` (residual
risk accepted with a watch item), `Closed` (no longer applies). Owner is a
role, not a person. Phase is the roadmap phase (P0–P9) where the risk is
created or must be controlled.

Category codes: `ARCH` architecture/boundary, `SEC` security and
authorization, `DATA` data model and consistency, `API` API contracts and
state, `INT` integration, `OPS` scheduler/operations, `PERF` performance,
`AI` AI features, `TEST` test reliability, `DOC` documentation, `DELIV`.

## 2. Risk matrix

Rows: impact 5 → 1. Columns: likelihood 1 → 5. Cell shows risk IDs.

| Impact \ Likelihood | 1 Rare | 2 Unlikely | 3 Possible | 4 Likely | 5 Almost certain |
|---|---|---|---|---|---|
| 5 Severe | — | R-01, R-02, R-04 | — | — | — |
| 4 Major | — | R-03, R-05, R-10, R-16, R-28 | R-06, R-07, R-09, R-11, R-13, R-18, R-19, R-21, R-22, R-30 | R-12, R-15, R-25 | — |
| 3 Moderate | — | — | R-08, R-14, R-20, R-27, R-29 | R-23, R-24 | — |
| 2 Minor | — | — | R-26 | — | — |
| 1 Negligible | — | — | — | — | — |

No risk scores Critical (≥ 20) at planning time: the severe-impact risks
(R-01, R-02, R-04, R-03, R-05) have low residual likelihood because their
controls are mandatory, structural and testable (database check constraints,
static import tests, deny-by-default route policy, service-level SoD checks).
If any of those controls is dropped during Phase 3, the corresponding
likelihood becomes 4 and the risk becomes Critical.

Counts by rating: High 15 (R-06, R-07, R-09, R-11, R-12, R-13, R-15, R-18,
R-19, R-21, R-22, R-23, R-24, R-25, R-30); Medium 15 (R-01, R-02, R-03, R-04,
R-05, R-08, R-10, R-14, R-16, R-17, R-20, R-26, R-27, R-28, R-29); Critical 0;
Low 0. Total 30.

## 3. Risk register

### 3.1 Register (identity, score, owner)

| ID | Category | Risk | L | I | Score | Rating | Phase | Owner | Status |
|---|---|---|---|---|---|---|---|---|---|
| R-01 | ARCH | M16 code triggers a real failover, backup, restore, chaos or control action instead of recording evidence | 2 | 5 | 10 | Medium | P2–P5 | Security lead | Open |
| R-02 | SEC | Experiment safety contract bypassed (`simulated: false`, scope drift, blast limit not enforced at start) | 2 | 5 | 10 | Medium | P2, P4 | Backend lead | Open |
| R-03 | SEC | Self-approval or separation-of-duties bypass on DR plan, recovery plan/execution, experiment or verification override | 2 | 4 | 8 | Medium | P3–P5 | Security lead | Open |
| R-04 | SEC | Cross-tenant data leak or cross-organization reference injection in any of the 93 endpoints | 2 | 5 | 10 | Medium | P3–P8 | Security lead | Open |
| R-05 | SEC | Secret or credential leakage through evidence payloads, locators, logs or prompt text | 2 | 4 | 8 | Medium | P3–P8 | Security lead | Open |
| R-06 | SEC | Prompt injection through service names, evidence text or telemetry neutralises the insight guard | 3 | 4 | 12 | High | P2, P7 | AI lead | Open |
| R-07 | AI | Insight fabricates evidence, overstates readiness or presents a recommendation as applied | 3 | 4 | 12 | High | P2, P7 | AI lead | Open |
| R-08 | AI | LLM provider unavailable, slow (20 s timeout) or costlier than expected; synchronous insight request fails | 3 | 3 | 9 | Medium | P7 | AI lead | Open |
| R-09 | DATA | Unknown or missing evidence counted as compliant; unverified backup counted as covered; false readiness | 3 | 4 | 12 | High | P2, P3 | Backend lead | Open |
| R-10 | DATA | Scoring deviates from `resilience-v1` (weights, grade bounds, renormalisation, confidence) or low-confidence score presented as definitive | 2 | 4 | 8 | Medium | P2, P6 | Backend lead | Open |
| R-11 | DATA | Schema drift between Phase 1 data model, PC-02/PC-03/PC-04 refinements, ORM models and migration | 3 | 4 | 12 | High | P1 | Data/DB lead | Open |
| R-12 | DATA | Migration defects undetected because `conftest.py` builds schema with `Base.metadata.create_all`, not Alembic | 4 | 4 | 16 | High | P1 | Data/DB lead | Open |
| R-13 | API | Route-policy or permission-matrix omission; endpoint reachable without the right permission or 93 count short | 3 | 4 | 12 | High | P0, P3–P5, P8 | Backend lead | Open |
| R-14 | API | State-machine transition gap: illegal transition accepted or legal transition impossible (missing 409) | 3 | 3 | 9 | Medium | P2–P5 | Backend lead | Open |
| R-15 | DATA | Concurrency race: duplicate profile, finding upsert, idempotency replay, event sequence, step completion, duplicate run slot | 4 | 4 | 16 | High | P3–P5, P8 | Backend lead | Open |
| R-16 | DATA | Experiment `complete` with `create_incident` creates duplicate incident/timeline events or leaves partial state | 2 | 4 | 8 | Medium | P4, P5 | Backend lead | Open |
| R-17 | OPS | Notification failure rolls back a committed mutation or causes a notification storm | 2 | 3 | 6 | Medium | P3–P5 | Backend lead | Open |
| R-18 | OPS | Scheduler partial failure aborts a tick, or two workers create duplicate runs/findings | 3 | 4 | 12 | High | P5 | SRE/Platform lead | Open |
| R-19 | OPS | Retention pruning deletes data it must keep, or leaves data it must prune (PC-11) | 3 | 4 | 12 | High | P5 | SRE/Platform lead | Open |
| R-20 | ARCH | In-house cron/time-zone/DST evaluation wrong (no cron library in backend dependencies) | 3 | 3 | 9 | Medium | P2, P5 | Backend lead | Open |
| R-21 | PERF | Twin graph missing, stale or too large; dependency analysis fails or is slow on real data | 3 | 4 | 12 | High | P2, P3 | Backend lead | Open |
| R-22 | INT | Contract drift in M13 twin, M14 SRE, M15 Command Center helpers (timeline, notifications, incident service) | 3 | 4 | 12 | High | P3–P5, P8 | Backend lead | Open |
| R-23 | DELIV | M9 not implemented and M10 partial (no runtime host Docker): deployment, HA and recovery cannot be validated here | 4 | 3 | 12 | High | P8, P9 | Delivery lead | Open |
| R-24 | INT | Connector catalogue lacks backup/control/chaos capabilities; users expect automation that does not exist | 4 | 3 | 12 | High | P5, P8 | Product/Delivery lead | Open |
| R-25 | DELIV | Scope (93 endpoints, 21 tables, 12 workflows, 10 pages) exceeds a single implementation pass | 4 | 4 | 16 | High | P0–P9 | Delivery lead | Open |
| R-26 | TEST | Flaky browser/E2E checks or QA test data left in the development database | 3 | 2 | 6 | Medium | P6, P8, P9 | QA lead | Open |
| R-27 | DOC | Phase 1 document drift (engine file names, route names, retention table) causes divergent implementations | 3 | 3 | 9 | Medium | P0 | Docs lead | Open |
| R-28 | SEC | Missing audit record for a mutation, audit failure not rolling back, or audit chain verification regression | 2 | 4 | 8 | Medium | P3–P5 | Security lead | Open |
| R-29 | PERF | N+1 queries or unbounded reads on overview, posture report, evidence projection or lists | 3 | 3 | 9 | Medium | P3, P5, P8 | Backend lead | Open |
| R-30 | DELIV | Final checks not rerun after the last edit, or results reported inaccurately | 3 | 4 | 12 | High | P9 | QA lead | Open |

### 3.2 Controls per risk (detection, mitigation, contingency)

| ID | Detection / trigger | Mitigation (planned, testable) | Contingency if it happens |
|---|---|---|---|
| R-01 | Static import test; spy on execution adapters during E2E workflows; code review checklist | Reliability modules import no execution/remediation/connector/subprocess code; all actions are evidence records; `simulated IS TRUE` check on drills (PC-04) and experiments | Remove the offending import/route before merge; block release until static and runtime boundary tests pass |
| R-02 | Schema rejects `simulated:false`; engine raises on unknown fault kind; start checks blast limit and preconditions | Fault kinds from twin `FAULT_KINDS` allowlist; blast limit comparison `equal` allowed, `over` rejected; DB checks; no real target identifiers accepted | Freeze experiment start/complete, keep read-only views, add missing validation, then re-test |
| R-03 | SoD test matrix: requester approving own plan/execution/experiment/override returns 403 | Service-level approver ≠ creator check on every approve path; two-user tests per workflow; override requires `approve` plus reason | Disable approve endpoints via feature flag/route policy until fixed |
| R-04 | Cross-tenant 404 matrix test for 21 entities and all id parameters | Tenant-scoped queries by `organization_id` from request context; reference validation rejects foreign ids; route policy deny-by-default | Fix query scoping, audit access logs, add regression test before re-release |
| R-05 | Hygiene tests with secret-pattern fixtures in evidence and locator; prompt-capture test | Reject URI userinfo and secret-like patterns; redact in logs; LLM prompt excludes secret fields | Purge affected rows, rotate the credential, add pattern to tests |
| R-06 | Hostile-string fixtures in name/evidence/telemetry; captured prompt review | Prompt guard; facts and evidence passed as data, not instructions; output schema validation; deterministic fallback | Disable AI narrative (return fallback only) while guard is fixed |
| R-07 | Insight validation tests; evidence-reference existence check; wording check (no "applied/failed over" claims) | Facts and evidence separated; references must exist in supplied set; advisory label; deterministic fallback; no write access | Replace stored insight with fallback, mark `ai_generated:false`, inform user |
| R-08 | Timeouts on insight generation; provider-error tests | 20 s timeout constant; fallback narrative on any provider failure; provider optional | Serve deterministic fallback; insights stay available without LLM |
| R-09 | Engine tests: `unknown` never compliant, unverified backup not covered, missing input 0 + `data_gaps` | Three-level control model (evidence, recommendation, applied attestation); explicit missing-input rules; estimate flag | Correct scoring version and recompute snapshots; add regression test from rule |
| R-10 | Boundary tests at 85/70/55/40, weight sum, no-renormalisation case, confidence at 30 | Constants in `app/reliability/constants.py`; tests compute expected values from rules; grade/confidence labels in UI | Recompute snapshots after fix; publish corrected scores with version bump |
| R-11 | Reflection test comparing migration schema with models; column expectation map | PC-02 (`resolved_at` + index), PC-03 (`slo_id` ON DELETE SET NULL), PC-04 (drill check) in the same migration; single expected map in test | New corrective migration; never edit an applied migration |
| R-12 | Dedicated migration test using Alembic on isolated DB; table-count delta 21; downgrade/re-upgrade | Migration test added in P1 before any service work; `create_all` vs migration comparison test | Fix migration before P1 exit; do not start P2 on an unverified schema |
| R-13 | 93/93 route-policy introspection test; permission matrix test per role | `reliability.<fn>` entries added with every route (PC-10); deny-by-default; test fails on any missing entry | Deny the missing route by policy until entry and test are added |
| R-14 | Transition table tests: one 409 test per illegal transition in 10 state machines | State constants and a transition map per entity in `constants.py`; single service-level guard | Close the transition in the guard, add test, redeploy |
| R-15 | Concurrency tests with PostgreSQL (two simultaneous requests); unique constraints from data model | Unique constraints (profile per org+service, findings fingerprint, slot, event seq, idempotency key); savepoint recovery pattern as M15; conditional UPDATE / `FOR UPDATE` | Return 409 on conflict, repair duplicates by merging, add constraint if missing |
| R-16 | Repeat-complete test; incident-creation failure injection | Incident and single timeline event created inside the experiment transaction through existing incident service + `append_timeline` (PC-01, PC-08); notifications after commit | Delete duplicate incident manually only if test data; add unique link and regression test |
| R-17 | Notification failure injection test | Notifications sent after commit; failure caught and logged; never inside transaction | Re-send from notification retry mechanism if any; no data rollback |
| R-18 | Tick with one failing item; double-tick and two-worker concurrency tests | Per-item try/except isolation; slot unique constraint; idempotent upserts for findings | Disable scheduler interval env var while fix is applied; runs can be materialised by manual endpoint replay |
| R-19 | Retention tests per data-model row with injected clock; newest-snapshot keep check | Explicit prune routine implementing every row of the retention table (PC-11); drills/executions/experiments/events excluded; dry-run count logged | Restore from backup if available (deployment-dependent, R-23); tighten to delete-only-after-double-check of `keep_minimum_count` |
| R-20 | Cron parser tests for syntax, next occurrence, DST gap/overlap, leap day | In-house 5-field parser on `zoneinfo`; invalid expressions rejected at write time; next-occurrence strictly after now | Reject affected schedules at save; recompute next occurrence on upgrade |
| R-21 | Graph-size guard tests (2,000/10,000 boundaries); empty-graph test | Guard raises `graph_too_large`; empty graph yields `data_gaps`; twin graph built via existing `build_twin_graph`; no full-graph load in list endpoints | Return structured error and keep previous snapshot; show guidance to populate twin graph |
| R-22 | Import/contract tests using real M13/M14/M15 functions on test DB; E2E workflows | Use existing helpers verified in Phase 2 (`append_timeline`, `record_audit`, incident service, `build_twin_graph`, `run_fault_simulation`); contract tests in P8 | Pin to current helper signatures; if M13/M14/M15 changes land, re-run M16 E2E in same PR |
| R-23 | Environment check: Docker daemon absent, M9 tables/routes absent | Document honestly as not verified; base decisions on evidence records and simulation; M10 Compose files left untouched | Do not claim deployment/HA verification; defer to an environment with runtime Docker |
| R-24 | Integration matrix review; UI copy states "evidence only" where no automation exists | No new connector capabilities (PC-06); record-only workflows are labelled; operator evidence path tested | Clear scope message in UI/docs; do not add connectors without scope approval |
| R-25 | Per-phase exit gates; endpoint/table/page counts from files; step budgeting | Parallel phases P3/P4/P5 and P6/P7 with single file ownership; vertical slices per phase; each phase ships working increment | Defer P7 insights or lower-priority endpoints to a follow-up milestone only with owner decision; never mark partial work done |
| R-26 | Browser check reruns; QA data inventory before/after; QA user deletion check | QA users `qa-m16-*@sentinel.local` deleted at end; QA records named `QA M16 …` and listed; no sleeps; deterministic checks; flaky tests fixed not skipped | Clean up leftover QA users/data in a dedicated step; delete the flaky test's cause before merge |
| R-27 | Consistency audit at P0 and P9: names, routes, counts, links | Phase 1 docs treated as source; PC-05 fixes canonical engine/route names; all five Phase 2 docs use the same names; link check | Correct the affected Phase 2 doc; never silently diverge from Phase 1 |
| R-28 | Audit test per mutating endpoint; forced-audit-failure rollback test; `verify_chain` after E2E | Audit record written in the same transaction via `SecurityAuditService.record`; failure rolls back the mutation | Fix missing audit call; re-verify chain; report regression |
| R-29 | Query-count tests (3 vs 25 services); pagination cap tests; EXPLAIN checklist | Eager loading / aggregate queries; list limits 200 max; evidence merge bounded | Add index or batch query; cap page size while fixing |
| R-30 | Runner and QA checklist: rerun each check after last edit | P9 rerun protocol; report command + exit status; write "Not verified" for gaps; no source edit after the final check run | Re-run the affected checks; correct the report |

## 4. Top risks in detail

These ten are High-rated and shape phase order and review gates.

| ID | Why it matters | Lead indicators | Concrete mitigation in Phase 3 | Verified by |
|---|---|---|---|---|
| R-25 Scope delivery | 93 endpoints, 21 tables, 12 workflows and 10 pages is larger than any earlier milestone; a single pass risks partial, unverified work | Step limit reached; phases left open; endpoints without tests | Parallel phases with file ownership; P0/P1 first; each phase exits on its own gate; tests in the same phase as code | Endpoint count 93, table count 21, page count 10, each with a passing test |
| R-12 Migration not exercised by conftest | Existing tests use `create_all`; a broken migration would reach deployments unseen | No migration test in P1 | Explicit Alembic upgrade/downgrade test on isolated DB; model-vs-migration comparison | `tests/test_reliability_migration.py` passing |
| R-15 Concurrency races | Reliability state changes from several paths (scheduler, API, experiment completion); duplicates would corrupt findings and runs | Duplicate findings/runs in manual tests; 500 errors under concurrent calls | Unique constraints + savepoint/conditional-update patterns; concurrent tests in P8; per-module tests in P3–P5 | `test_reliability_concurrency.py` passing; DB counts equal 1 |
| R-09 Unknown evidence as compliant | The product's purpose is honest readiness; a false "compliant" is the worst data outcome | Any test where `unknown`, `partial` or unverified backup counts as met | Engine rules tested from the rule; three-level control separation; explicit missing-input 0 + gap | Scoring and control unit tests; workflow 2/4/5/8 E2E |
| R-13 Route policy/permission omission | Deny-by-default protects every route; one missing entry blocks a feature or a wrong entry exposes a mutation | Endpoint works with wrong role; count ≠ 93 | Introspection test 93/93; permission matrix test over roles; route entries in the same commit as routes | `test_reliability_permissions.py`; route-policy count test |
| R-11 Schema drift | Three sources (Phase 1 data model, PC refinements, code) can disagree; drift breaks APIs silently | Migration/model comparison fails; columns missing in reflection check | Single migration implementing 21 tables + PC-02/03/04; reflection test with explicit expected map | Migration test + constraints test |
| R-22 Contract drift with M13–M15 | M16 depends on twin graph, SRE, Command Center timeline/incident/audit helpers; helpers can change | Import errors or changed signatures in integration tests | Use only helpers verified in Phase 2; integration tests in P4/P5/P8; run M16 tests with M13–M15 suites | Full backend suite passing; E2E workflows |
| R-21 Twin graph availability/size | Dependency analysis, drills and experiments all depend on the twin graph; real graphs may be large or missing | Empty graph results; slow or failing analyses; `graph_too_large` errors | Size guard 2,000 nodes/10,000 edges; empty graph → `data_gaps`; deterministic simulation; no full graph in list endpoints | Engine tests and workflow 8/9 E2E |
| R-19 Retention pruning | Scheduler deletes data; a wrong rule loses drills/execution evidence or violates retention | Prune counts exceed expected; oldest snapshot removed | Prune routine implements every retention row; keeps newest snapshot; never prunes drills/executions/experiments/events; injected-clock tests | Scheduler retention tests |
| R-07 Fabricated or overstated insight | AI narrative could claim compliance or an applied change that did not happen | Evidence reference missing; wording claims action | Fact/evidence separation, existence check on references, advisory wording, deterministic fallback, no write access | Insight validation tests; security tests §8 |

## 5. Assumptions and decisions (AD log)

These are decisions Phase 2 takes on open points, and the way each is
confirmed or changed.

| ID | Type | Statement | Basis | Confirmation / how to change |
|---|---|---|---|---|
| AD-01 | Assumption | No runtime Docker daemon and no M9 tables/routes are available in this workspace; deployment, HA and real runbook execution are not verified here and are not claimed | Verified environment: M9 not implemented; M10 has Compose/Dockerfiles only | Provide an environment with runtime Docker and deployed stack; then add deployment verification and update R-23 |
| AD-02 | Decision | Phase 1 `docs/milestone-16-design.md` is authoritative for engine file names and for route `/reliability/backups/verification` (PC-05) | PC-05 in architecture review §10 | If Phase 1 design is revised, apply PC-05 change to Phase 2 docs in the same edit |
| AD-03 | Decision | The scheduler retention routine prunes every row of the data-model retention table, not only snapshots and insights (PC-11) | Data model retention table; design scheduler list was incomplete | Owner can narrow scope; if so, restore wording in technical spec §7 and testing strategy §11 and re-score R-19 |
| AD-04 | Assumption | Where a profile has no explicit RTO/RPO objective, M16 reports `unknown`/data gap and does not invent a tier default | Design says objectives are per profile; tier defaults are unconfirmed | Owner confirms whether tier-level defaults are wanted; if yes, add a rule to `rto_rpo.py` spec and tests |
| AD-05 | Decision | No metrics or benchmark stack is added; performance numbers in the testing strategy are proposed thresholds to record in Phase 3, not measured results | Repository has no metrics stack | Add measurement tooling only with owner approval; update testing strategy §15 with measured numbers |
| AD-06 | Decision | AI insights reuse the existing LLM configuration through `resolve_llm_config` / `create_llm_client` in `backend/app/services/ai_investigator.py` (:146, :250); no new LLM settings are added; if the provider is unconfigured or fails, deterministic fallback is used | Existing AI configuration in repo; design limits new settings to the two scheduler settings | If a separate provider config is required, add settings via a new PC and update technical spec §9 |
| AD-07 | Assumption | Test and dev database credentials are environment-local; docs show the local example command only | `backend/tests/conftest.py` default URL and development environment notes | Replace the example URL with the operator's own environment value; never commit credentials |
| AD-08 | Decision | `reliability_finding_service.py` may be folded into `reliability_analysis_service`; this is internal and changes no endpoint | Design lists it as a service; architecture review §4 permits folding | Implementer may keep the separate module; traceability unaffected |
| AD-09 | Decision | Twin graph size guard is 2,000 nodes / 10,000 edges, returning structured `graph_too_large` beyond it | Architecture review §8 and roadmap P2 test expectations | Owner can change the limits in `constants.py`; update engine tests and dependency matrix |
| AD-10 | Decision | PC-01 to PC-11 are accepted as the Phase 2 refinements and apply at the start of Phase 3 | Architecture review §10 | If a PC is rejected, revise the matching technical spec section and its tests before coding that part |

Unresolved decisions requiring the owner (none blocks Phase 3 start because
each has a default above):

- Tier-level default RTO/RPO objectives (AD-04) — default: report `unknown`/gap.
- Whether to add a coverage tool dependency (testing strategy §16) — default:
  no new dependency; mapping-based gate.

## 6. Security abuse-case register

Mirrors the abuse cases in
[architecture review §9.2](milestone-16-phase2-architecture-review.md), with
risk IDs and the test that proves the control. All rows are `Open` until the
tested control exists.

| Abuse case | Vector | Control | Test (testing strategy) | Risk |
|---|---|---|---|---|
| Run real chaos or failover under the experiment form | `simulated: false` or crafted body | Schema rejection, DB check (`simulated IS TRUE`), engine guard, simulation-only path | §4.8, §6 simulated-flag test | R-01, R-02 |
| Real backup/restore/control application through M16 | API payload or hidden import | Evidence-only records; no connector/execution import; static import test and adapter spy | §8 execution boundary | R-01 |
| Self-approve own plan, execution, experiment or override | Direct POST by requester | Service-level SoD check; approver ≠ creator | §7 SoD tests | R-03 |
| Cross-tenant reference injection | Foreign service/incident/SLO id in body or path | Tenant-scoped query and reference validation; 404/422 | §8 tenant isolation | R-04 |
| Leak credentials in evidence or prompt | Locator with userinfo; secret-like text; hostile evidence | Pattern rejection/redaction; prompt captures checked for secret sentinel | §8 input hygiene and prompt capture | R-05 |
| Prompt injection via telemetry, service name or evidence | Evidence narrative text | Prompt guard; data passed as data; output validation; fallback | §4.9, §8 prompt injection | R-06 |
| Fabricated compliance or applied status | `unknown` evidence or manual attestation | Assessment rules; three-level separation; applied is attestation only | §4.7, §4.1, workflow 4/5 | R-09 |
| Fabricated or overstated AI insight | LLM output | Evidence-reference existence check, advisory wording, fallback | §4.9, §8 no fabricated evidence | R-07 |
| Timeline/audit forgery or missing audit | Duplicate or edited event; failed audit write | Append-only timeline, idempotency keys, audit in transaction, chain verification | §8 audit, §9 concurrency | R-28, R-16 |
| Incident spam from experiments | Repeated `complete` | Terminal state guard + idempotency, one incident and one timeline event | §9 concurrency, workflow 9 | R-16 |
| Data overexposure through evidence or reports | Evidence list without tenant filter; unbounded limit | Query scoping, request context, limit 200 | §8 tenant isolation, §15 pagination | R-04, R-29 |
| Resource exhaustion through graph input | Huge graph or huge evidence payload | `graph_too_large` guard; payload size limits | §4.3, §8 payload limits | R-21 |
| Unauthenticated access | Missing/expired token | Auth dependency on all 93 routes | §8 auth required | R-13 |

## 7. Review cadence and change control

Review points in Phase 3:

| Point | When | What is checked | Register change |
|---|---|---|---|
| P0 start | Before any model code | Confirm PC-01 to PC-11 and AD-01 to AD-10 | Close or revise R-11, R-27; adjust AD-10 |
| P1 exit | Migration test passing | R-11, R-12 verified; schema frozen | Mark `Mitigated` only with passing migration and constraints tests |
| P2 exit | Engine unit tests passing | R-09, R-10, R-20 verified | Scores updated with evidence |
| P3–P5 exit | Module API tests, SoD, scheduler tests passing | R-02, R-03, R-14, R-18, R-19 verified | Update statuses |
| P8 exit | Security, concurrency, E2E and permission suites passing | R-01, R-04, R-05, R-06, R-07, R-13, R-15, R-16, R-22, R-28 verified | Update statuses |
| P9 | Final checks on final code | R-25, R-26, R-30 verified | Register closed for the release |

Change control:

- The register changes when a new risk is found, a control is built and
  tested, a phase gate fails, or an approved design change alters a rule.
- Status becomes `Mitigated` only when the named test in the testing strategy
  passes on the final code, with the command and result recorded in the phase
  report. Otherwise the status stays `Open`.
- Likelihood or impact changes are recorded with the reason (for example a
  removed control raises likelihood as stated in §2).
- Risk IDs are stable; a retired risk is marked `Closed` with its ID kept, not
  reused.

### Phase 2 refinement → risk map (PC-01 to PC-11)

| PC | Refinement | Risks addressed |
|---|---|---|
| PC-01 | Use `command_common.append_timeline` (not `append_timeline_event`) | R-22, R-16 |
| PC-02 | Add nullable `reliability_findings.resolved_at` and index `(organization_id, status, resolved_at)` | R-11, R-29 |
| PC-03 | Explicit `service_reliability_profiles.slo_id → slos.id ON DELETE SET NULL` | R-11 |
| PC-04 | DB check `ck_recovery_drills_simulation_only (simulated IS TRUE)` | R-01, R-02 |
| PC-05 | Design doc authoritative for route `/reliability/backups/verification` and engine file names `constants.py`, `dependency_analysis.py`, `backup_checks.py`, `rto_rpo.py` | R-27 |
| PC-06 | No new connector capabilities; backups/restores/chaos/control application stay external via evidence | R-01, R-24 |
| PC-07 | DR activation is a recovery execution linked to a DR plan and incident; no new status or API | R-14, R-22 |
| PC-08 | `complete_experiment` incident created inside the transaction via the existing incident service + one timeline event; notifications after commit | R-16, R-17 |
| PC-09 | `list_evidence` is a read-time projection over nine sources, max 200, no evidence table | R-29, R-04 |
| PC-10 | Route policy registers `reliability.<fn>` for all 93 endpoints; test asserts 93/93 | R-13 |
| PC-11 | Scheduler retention routine implements every row of the data-model retention table | R-19 |
