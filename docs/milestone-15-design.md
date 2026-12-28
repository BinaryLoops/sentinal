# Milestone 15 — Incident Command Center

## What it is

Milestone 15 adds an incident command layer on top of incidents: command roles and
commander transfer, a shared append-only incident timeline, threaded collaboration
comments, escalation policies with a deterministic escalation engine, operational
communications with templates and approval/send workflow, a decision log, shift
handovers, post-incident reviews with action items, and an append-only command audit
trail. Escalation and communications are recorded in-app only; nothing here sends
external pages, email or chat messages.

## Data model (`backend/app/models/command.py`, migration `fa34b07874e6`)

Thirteen tables in the organization scope shared by all Sentinel resources
(`down_revision = 'b8c4d2e6f901'`):

- `incident_command_assignments` — command role assignments (role, user, assignment
  state, transfer/takeover history).
- `incident_timeline_events` — append-only shared timeline (`seq`, event type,
  visibility, source, actor, metadata, references, pinning, correction link,
  `source_ref` and `idempotency_key` for deduplication).
- `incident_comments` — threaded comments and internal notes.
- `escalation_policies` — named policies with JSON conditions and ordered levels.
- `incident_escalations` and `incident_escalation_levels` — escalation instances and
  per-level notification/acknowledgement/timeout state.
- `communication_templates` — reusable templates (`code`, `category`, `channel`,
  subject/body templates with `{{placeholders}}`, `is_system`, unique per
  organization + code).
- `incident_communications` — drafts with approval workflow and recorded delivery.
- `incident_decisions` — decision log (proposed, accepted/rejected, superseded).
- `incident_handovers` — shift handover records with accept/reject/cancel.
- `incident_postmortems` — post-incident review document and workflow state.
- `postmortem_action_items` — follow-up actions linked to a postmortem.
- `command_audit_events` — append-only audit trail for command actions.

Enums live in `backend/app/models/enums.py` (`CommandRole`, `TimelineEventType`,
`TimelineVisibility`, `TimelineSource`, `CommunicationCategory`, `CommunicationChannel`,
`CommunicationStatus`, escalation, decision, handover and postmortem statuses).

## Deterministic helpers (`backend/app/command/`)

- `escalation.py` — pure rule evaluation for policy conditions (severities, unassigned,
  no acknowledgement, unresolved time, SLO at risk, failed remediation, repeated
  failures) and ordered level selection. No database or clock access.
- `content.py` — system default communication templates and postmortem draft content.

## Services (`backend/app/services/`)

- `command_service.py` — workspace assembly, command roles, commander transfer and
  takeover, timeline (list/create/pin/correct/export), comments, decisions and handovers.
- `command_escalation_service.py` — policy CRUD, trigger, acknowledge, advance, resolve,
  `tick` for timeout-driven progression, and system resolution.
- `command_comms_service.py` — template CRUD (system defaults seeded per organization
  with `ON CONFLICT DO NOTHING`), draft creation/editing, submit, approve (separate
  approver), reject, send and cancel.
- `command_postmortem_service.py` — postmortem create/update/submit/approve/reject/publish
  and action-item management.
- `command_common.py` — permission helpers, audit recording, `append_timeline`
  (idempotent by `source_ref` or `idempotency_key`; a duplicate-key race inside a
  savepoint returns the existing row and reports `inserted=False`), and
  `sync_timeline_from_sources` (backfills the timeline from stored incident events and
  related records, counting only rows it actually inserted).
- `command_serializers.py` — response serializers shared by the API layer.
- `command_scheduler.py` — background asyncio worker that calls the escalation `tick`
  every 30 seconds. Enabled by `command_scheduler_enabled` (default true) and
  `command_scheduler_interval_seconds` (default 30) in `backend/app/core/config.py`;
  started and stopped in the `app/main.py` lifespan.

## API (`backend/app/api/v1/command.py`, 64 routes under `/api/v1/command`)

- Overview and workspace: `GET /overview`, `GET /incidents/{incident_id}/workspace`.
- Timeline: `GET /incidents/{incident_id}/timeline`, `GET .../timeline/export`,
  `POST /incidents/{incident_id}/timeline`, `GET/PATCH/POST` on timeline entries
  (correct, pin).
- Roles: `GET /incidents/{incident_id}/roles`, assign, transfer commander, takeover
  commander, release role.
- Comments: `GET/POST /incidents/{incident_id}/comments`.
- Escalation: `/escalation-policies` CRUD, `POST /escalations/tick`,
  `GET /incidents/{incident_id}/escalations`, `POST .../escalations/trigger`,
  `POST .../escalations/evaluate`, and per-escalation acknowledge, advance, resolve and
  cancel.
- Communications: `/comms/templates` CRUD, `GET /incidents/{incident_id}/comms`,
  create draft, get/edit, submit, approve, reject, send, cancel.
- Decisions: `GET /incidents/{incident_id}/decisions`, create, get, status update,
  supersede.
- Handovers: `GET /incidents/{incident_id}/handovers`, create, get, accept, reject,
  cancel.
- Postmortems: `GET /incidents/{incident_id}/postmortem`, create, get by id, edit,
  submit, approve, reject, publish, add action item; `GET /action-items`,
  `PATCH /action-items/{item_id}`.
- Audit: `GET /audit`.

Every route requires an authenticated user and is mapped in
`backend/app/security/route_policy.py` (`ROUTE_PERMISSIONS` keys `command.*`) to one of
six permissions in `backend/app/security/permissions.py`: `command:read`,
`command:operate`, `command:escalation_manage`, `command:comms_approve`,
`command:comms_send`, `command:postmortem_manage`.

## Frontend

- `frontend/src/pages/CommandCenterPage.tsx` at `/command` — dashboard with metrics,
  active incident commands, my assignments, unassigned incidents, active escalations,
  pending approvals, pending handovers, postmortems and recent timeline.
- `frontend/src/pages/IncidentCommandPage.tsx` at `/incidents/:incidentId/command` —
  incident workspace with tabs for roles, timeline, collaboration, escalation,
  communications, decisions, handovers, postmortem, investigation/SLO context and audit.
- `frontend/src/pages/CommandSettingsPage.tsx` at `/command/settings` — escalation policy
  and communication template management.
- `frontend/src/components/command/` — `RolesPanel.tsx`, `TimelinePanel.tsx`,
  `CollaborationPanel.tsx`, `EscalationPanel.tsx`, `CommunicationsPanel.tsx`,
  `DecisionsPanel.tsx`, `HandoverPanel.tsx`, `PostmortemPanel.tsx`, `ContextPanel.tsx`,
  `shared.tsx`.
- `frontend/src/lib/command.ts` — role labels, timeline/visibility/channel/category
  options and formatting helpers.
- API client `commandApi` in `frontend/src/api/endpoints.ts`; M15 types in
  `frontend/src/api/types.ts`; routes in `App.tsx`; "Command Center" nav entry in
  `components/AppShell.tsx`.
- Tests: `frontend/src/pages/CommandCenter.test.tsx` (11 tests: overview success/error,
  assign/release role, API error handling, timeline render and add, comment, escalation
  acknowledge, approve communication, create blank communication draft, 404 workspace).

## Tests and verification

- `backend/tests/test_command.py`: 14 tests covering command roles, timeline, comments,
  escalation policies and engine, communications workflow, decisions, handovers,
  postmortems, action items, audit, permissions, plus two concurrency regression tests:
  concurrent first-request template seeding and concurrent timeline backfill. Full
  backend suite: 255 passed.
- Live API checks: `GET /api/v1/command/comms/templates`,
  `GET /api/v1/command/incidents/{id}/workspace` and `GET /api/v1/command/overview`
  return 200 on the running backend.
- Frontend: `npm run typecheck` clean; `npm run test -- --run` — 50 passed in 7 files;
  `npm run build` succeeds.
- Browser check at 390/768/1440: sign-in, `/command`, `/command/settings` and the
  incident workspace load with no console errors, no horizontal overflow and no layout
  findings.
- Alembic `fa34b07874e6` applies cleanly on top of `b8c4d2e6f901` (single head).

## Known limitations

- Escalation and communication delivery are recorded in-app only; there is no external
  paging, email or chat integration.
- The escalation scheduler is in-process (single worker), matching the rest of the
  platform.
- Communication approval requires a different user than the author; single-user
  installations must create a second account to approve.
- Postmortem drafting uses deterministic templates, not generated prose.
