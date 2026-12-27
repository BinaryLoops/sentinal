# SENTINEL — Overnight engineering log

Append-only record of work segments, newest last. Each entry: what was done, files touched,
checks run, result, and what comes next.

## 2026-12-24 — Session 1–2 (M1–M7)

Milestones 1 through 7 were built, tested and verified in earlier sessions of this mission.
Design notes: `docs/milestone-2-design.md`, `docs/milestone-3-design.md`,
`docs/milestone-4-design.md`, `docs/milestone-4-evaluation.md`, `docs/milestone-6-design.md`,
`docs/milestone-7-design.md`, `docs/architecture-review.md`.

## 2026-12-24 — Session 3, segment 1 (M8 backend written)

Built the Milestone 8 backend: tenancy (`core/tenancy.py`, models with `organization_id`),
RBAC (permissions, route policy, router enforcement), sessions/lockout/MFA, encrypted
fields, hash-chained audit log with HMAC signature, security events + monitor, security
admin API (`/api/v1/security/*`), HTTP security middleware, log redaction, seeded default
organization and roles. The full backend suite was green at 128 passed + 1 failed; the
failure was `remediation:execute` missing from the Operations Engineer role.

## 2026-12-24 — Session 3, segment 2 (this session)

- Fixed the failing authorization test: `backend/app/security/permissions.py` grants
  `remediation:execute` to Operations Engineer. Re-ran
  `tests/test_remediation.py::test_authorization_roles_and_separation_of_duties` — 1 passed.
- Full backend suite: `pytest -q` — 187 passed, 0 failed (pre-M8 count; no M8-specific tests yet).
- Frontend: `npm run typecheck` clean, `npx vitest --run` — 35 passed in 5 files.
- Found: no Alembic revision for M8 exists; `alembic current` on `sentinel` is
  `c4e1a7d9b2f0` (M7 head). The `sentinel-backend` job is failing on
  `column workflow_runs.organization_id does not exist`.
- Wrote `docs/ENGINEERING_STATUS.md` and this log.

Next: generate and apply migration 9, restart the backend job, then hardening, tests,
frontend Security Center, docs.

## 2026-12-25 — Milestone 13 (digital operations twin and simulation lab)

- Built backend `backend/app/twin/` (topology, simulation, remediation simulation, capacity,
  evaluation, fixtures), models `backend/app/models/twin.py`, migration `7c3b27a37a89`,
  API `/api/v1/twin`, RBAC permissions and route policy, `tests/test_twin_simulation.py`.
- Built frontend Simulation Lab at `/simulation` with six tabs; added nav entry and API types.
- Fixed execution bindings/recovery to be admin-only again (`execution:admin` permission):
  the Milestone 8 RBAC migration had widened them to `execution:operate`, which operators
  hold, contradicting `docs/milestone-6-design.md`.
- Fixed wrong assertions in `tests/test_integrations_platform.py` (connection `secrets` map,
  `/test` response shape).
- Removed unused symbols in `SimulationLabPage.tsx` that broke typecheck and the build.
- Checks: backend `pytest -q` — 226 passed; frontend typecheck clean, 35 tests passed,
  production build succeeded; browser check at 1280×900 and 390×844 passed; backend job
  restarted.
- Docs: `docs/milestone-13-design.md`, README section, updated `docs/ENGINEERING_STATUS.md`.
- Open: temporary browser-check account `m13-browser-check@example.com` could not be
  removed because the delete approval timed out; remove it before sharing the database.
