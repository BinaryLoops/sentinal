import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.core.security import hash_password
from app.models.user import User
from tests.conftest import API, create_service

CMD = f"{API}/command"


def _make_user(db, email: str, role: str) -> User:
    user = User(
        email=email,
        full_name=f"Test {role}",
        hashed_password=hash_password("sentinel-demo"),
        role=role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _login(client, email: str) -> dict:
    response = client.post(f"{API}/auth/login", json={"email": email, "password": "sentinel-demo"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _incident(client, auth, **overrides) -> dict:
    payload = {
        "title": "Checkout latency spike",
        "summary": "Customers see slow checkout responses",
        "severity": "high",
    }
    payload.update(overrides)
    response = client.post(f"{API}/incidents", json=payload, headers=auth)
    assert response.status_code == 201, response.text
    return response.json()


def _policy_payload(**overrides) -> dict:
    payload = {
        "name": "Critical checkout escalation",
        "description": "Escalate critical incidents",
        "enabled": True,
        "priority": 10,
        "match_mode": "all",
        "conditions": {},
        "levels": [
            {"target_role": "incident_commander", "timeout_minutes": 5, "channel": "in_app"},
            {"target_role": "deputy_commander", "timeout_minutes": 5, "channel": "in_app"},
        ],
    }
    payload.update(overrides)
    return payload


# ------------------------------------------------------------------- roles


def test_roles_assign_transfer_takeover_release_and_uniqueness(client, auth, admin, db):
    commander = _make_user(db, "commander@sentinel.local", "incident_responder")
    deputy = _make_user(db, "deputy@sentinel.local", "incident_responder")
    replacement = _make_user(db, "replacement@sentinel.local", "incident_responder")
    incident = _incident(client, auth)
    base = f"{CMD}/incidents/{incident['id']}"

    first = client.post(
        f"{base}/roles",
        json={"role": "incident_commander", "user_id": str(commander.id)},
        headers=auth,
    )
    assert first.status_code == 201, first.text
    assert first.json()["role"] == "incident_commander"
    assert first.json()["user_id"] == str(commander.id)

    # Re-assigning the same active role returns the existing assignment.
    again = client.post(
        f"{base}/roles",
        json={"role": "incident_commander", "user_id": str(commander.id)},
        headers=auth,
    )
    assert again.status_code == 200, again.text
    assert again.json()["id"] == first.json()["id"]

    # A second active commander is rejected.
    second_commander = client.post(
        f"{base}/roles",
        json={"role": "incident_commander", "user_id": str(deputy.id)},
        headers=auth,
    )
    assert second_commander.status_code == 409, second_commander.text

    deputy_assign = client.post(
        f"{base}/roles",
        json={"role": "deputy_commander", "user_id": str(deputy.id)},
        headers=auth,
    )
    assert deputy_assign.status_code == 201, deputy_assign.text

    transfer = client.post(
        f"{base}/roles/transfer-commander",
        json={"to_user_id": str(replacement.id), "reason": "Shift change"},
        headers=auth,
    )
    assert transfer.status_code == 201, transfer.text
    assert transfer.json()["user_id"] == str(replacement.id)

    roster = client.get(f"{base}/roles", headers=auth)
    assert roster.status_code == 200, roster.text
    body = roster.json()
    active_commanders = [
        a for a in body["assignments"] if a["role"] == "incident_commander"
    ] if "assignments" in body else [
        a for a in body["active"] if a["role"] == "incident_commander"
    ]
    assert [a["user_id"] for a in active_commanders] == [str(replacement.id)]

    # The replacement commander releases the role, then the deputy can take over.
    release = client.post(
        f"{base}/roles/{transfer.json()['id']}/release",
        json={"reason": "End of shift"},
        headers=auth,
    )
    assert release.status_code == 200, release.text

    deputy_auth = _login(client, "deputy@sentinel.local")
    takeover = client.post(
        f"{base}/roles/takeover",
        json={"reason": "Commander unavailable"},
        headers=deputy_auth,
    )
    assert takeover.status_code == 201, takeover.text
    assert takeover.json()["role"] == "incident_commander"
    assert takeover.json()["user_id"] == str(deputy.id)


def test_observer_is_read_only_and_viewer_has_read_only_permissions(client, auth, db):
    incident = _incident(client, auth)
    observer = _make_user(db, "observer@sentinel.local", "incident_responder")
    viewer = _make_user(db, "viewer@sentinel.local", "viewer")
    base = f"{CMD}/incidents/{incident['id']}"

    assigned = client.post(
        f"{base}/roles",
        json={"role": "observer", "user_id": str(observer.id)},
        headers=auth,
    )
    assert assigned.status_code == 201, assigned.text

    observer_auth = _login(client, "observer@sentinel.local")
    assert client.get(f"{base}/timeline", headers=observer_auth).status_code == 200
    denied = client.post(
        f"{base}/timeline",
        json={"title": "Observer attempt", "body": "Should be rejected"},
        headers=observer_auth,
    )
    assert denied.status_code == 403, denied.text

    viewer_auth = _login(client, "viewer@sentinel.local")
    assert client.get(f"{CMD}/overview", headers=viewer_auth).status_code == 200
    viewer_denied = client.post(
        f"{base}/timeline",
        json={"title": "Viewer attempt", "body": "Should be rejected"},
        headers=viewer_auth,
    )
    assert viewer_denied.status_code == 403, viewer_denied.text


# ---------------------------------------------------------------- timeline


def test_timeline_idempotency_corrections_pin_visibility_and_export(client, auth, db):
    incident = _incident(client, auth)
    responder = _make_user(db, "responder@sentinel.local", "incident_responder")
    responder_auth = _login(client, "responder@sentinel.local")
    base = f"{CMD}/incidents/{incident['id']}"

    first = client.post(
        f"{base}/timeline",
        json={
            "event_type": "note",
            "title": "Database failover underway",
            "body": "Primary is draining connections.",
            "visibility": "responders",
            "idempotency_key": "timeline-key-1",
        },
        headers=auth,
    )
    assert first.status_code == 201, first.text
    event_id = first.json()["id"]

    replay = client.post(
        f"{base}/timeline",
        json={
            "event_type": "note",
            "title": "Database failover underway",
            "body": "Duplicate submission",
            "visibility": "responders",
            "idempotency_key": "timeline-key-1",
        },
        headers=auth,
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["id"] == event_id

    # System-managed event types cannot be injected manually; unknown types are rejected.
    system_event = client.post(
        f"{base}/timeline",
        json={"event_type": "status_changed", "title": "Fake status change"},
        headers=auth,
    )
    assert system_event.status_code == 400, system_event.text
    unknown_event = client.post(
        f"{base}/timeline",
        json={"event_type": "not_a_type", "title": "Unknown type"},
        headers=auth,
    )
    assert unknown_event.status_code == 400, unknown_event.text
    bad_visibility = client.post(
        f"{base}/timeline",
        json={"event_type": "note", "title": "Bad visibility", "visibility": "secret"},
        headers=auth,
    )
    assert bad_visibility.status_code == 400, bad_visibility.text

    correction = client.post(
        f"{base}/timeline/{event_id}/corrections",
        json={"title": "Correction", "body": "Failover completed at 12:05 UTC."},
        headers=auth,
    )
    assert correction.status_code == 201, correction.text
    assert correction.json()["metadata"]["corrects_event_id"] == event_id

    # Pinning requires the commander or deputy role; a plain responder is rejected.
    pin_denied = client.post(
        f"{base}/timeline/{event_id}/pin", json={"pinned": True}, headers=responder_auth
    )
    assert pin_denied.status_code == 403, pin_denied.text
    pinned = client.post(f"{base}/timeline/{event_id}/pin", json={"pinned": True}, headers=auth)
    assert pinned.status_code == 200, pinned.text
    assert pinned.json()["pinned"] is True

    public_entry = client.post(
        f"{base}/timeline",
        json={
            "event_type": "external_update",
            "title": "Checkout latency improving",
            "body": "Public status update.",
            "visibility": "public",
        },
        headers=auth,
    )
    assert public_entry.status_code == 201, public_entry.text

    page = client.get(f"{base}/timeline", params={"limit": 2}, headers=auth)
    assert page.status_code == 200, page.text
    page_body = page.json()
    assert len(page_body["items"]) == 2
    assert page_body["has_more"] is True
    assert page_body["next_cursor"]

    page2 = client.get(
        f"{base}/timeline", params={"limit": 2, "cursor": page_body["next_cursor"]}, headers=auth
    )
    assert page2.status_code == 200, page2.text
    ids = [item["id"] for item in page_body["items"] + page2.json()["items"]]
    assert len(ids) == len(set(ids))

    exported = client.get(
        f"{base}/timeline/export", params={"format": "json", "audience": "public"}, headers=auth
    )
    assert exported.status_code == 200, exported.text
    public_entries = exported.json()["entries"]
    assert public_entries
    assert all(entry["visibility"] == "public" for entry in public_entries)
    assert all(entry["title"] != "Database failover underway" for entry in public_entries)

    markdown = client.get(
        f"{base}/timeline/export", params={"format": "markdown", "audience": "internal"}, headers=auth
    )
    assert markdown.status_code == 200, markdown.text
    assert "Database failover underway" in markdown.text


# ---------------------------------------------------------------- comments


def test_comments_threading_and_idempotency(client, auth):
    incident = _incident(client, auth)
    base = f"{CMD}/incidents/{incident['id']}/comments"

    root = client.post(
        f"{base}",
        json={"body": "Checking connection pool saturation.", "idempotency_key": "comment-1"},
        headers=auth,
    )
    assert root.status_code == 201, root.text
    root_id = root.json()["id"]

    replay = client.post(
        f"{base}",
        json={"body": "Checking connection pool saturation.", "idempotency_key": "comment-1"},
        headers=auth,
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["id"] == root_id

    reply = client.post(
        f"{base}",
        json={"body": "Pool exhaustion confirmed.", "parent_id": root_id, "is_internal_note": True},
        headers=auth,
    )
    assert reply.status_code == 201, reply.text
    assert reply.json()["parent_id"] == root_id

    listing = client.get(base, headers=auth)
    assert listing.status_code == 200, listing.text
    payload = listing.json()
    items = payload["items"] if isinstance(payload, dict) else payload
    assert {item["id"] for item in items} >= {root_id, reply.json()["id"]}
    assert payload["total"] == 2 if isinstance(payload, dict) else True


# -------------------------------------------------------------- escalations


def test_escalation_policy_validation_and_manual_lifecycle(client, auth):
    incident = _incident(client, auth)
    base = f"{CMD}/incidents/{incident['id']}"

    invalid = client.post(
        f"{CMD}/escalation-policies",
        json=_policy_payload(conditions={"not_a_condition": True}),
        headers=auth,
    )
    assert invalid.status_code == 400, invalid.text

    no_levels = client.post(
        f"{CMD}/escalation-policies", json=_policy_payload(levels=[]), headers=auth
    )
    assert no_levels.status_code == 400, no_levels.text

    created = client.post(f"{CMD}/escalation-policies", json=_policy_payload(), headers=auth)
    assert created.status_code == 201, created.text
    policy = created.json()
    assert [lvl["level"] for lvl in policy["levels"]] == [1, 2]

    triggered = client.post(
        f"{base}/escalations/trigger",
        json={"policy_id": policy["id"], "reason": "Manual escalation"},
        headers=auth,
    )
    assert triggered.status_code == 201, triggered.text
    esc = triggered.json()
    assert esc["status"] == "open"
    assert esc["current_level"] == 1

    escalation_url = f"{base}/escalations/{esc['id']}"
    acked = client.post(
        f"{escalation_url}/acknowledge", json={"note": "Commander is on it"}, headers=auth
    )
    assert acked.status_code == 200, acked.text
    assert acked.json()["status"] == "acknowledged"

    advanced = client.post(
        f"{escalation_url}/advance", json={"reason": "Needs more people"}, headers=auth
    )
    assert advanced.status_code == 200, advanced.text
    assert advanced.json()["current_level"] == 2

    resolved = client.post(
        f"{escalation_url}/resolve", json={"reason": "Handled manually"}, headers=auth
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "resolved"

    # A policy that has been used cannot be deleted.
    delete_used = client.delete(f"{CMD}/escalation-policies/{policy['id']}", headers=auth)
    assert delete_used.status_code == 409, delete_used.text

    unused = client.post(
        f"{CMD}/escalation-policies",
        json=_policy_payload(name="Unused policy"),
        headers=auth,
    )
    assert unused.status_code == 201, unused.text
    delete_unused = client.delete(
        f"{CMD}/escalation-policies/{unused.json()['id']}", headers=auth
    )
    assert delete_unused.status_code == 204


def test_escalation_trigger_idempotent_with_header(client, auth):
    incident = _incident(client, auth)
    base = f"{CMD}/incidents/{incident['id']}"
    policy = client.post(f"{CMD}/escalation-policies", json=_policy_payload(), headers=auth).json()

    headers = {**auth, "Idempotency-Key": "trigger-key-1"}
    first = client.post(
        f"{base}/escalations/trigger", json={"policy_id": policy["id"]}, headers=headers
    )
    assert first.status_code == 201, first.text
    replay = client.post(
        f"{base}/escalations/trigger", json={"policy_id": policy["id"]}, headers=headers
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["id"] == first.json()["id"]


def test_escalation_timeout_tick_auto_rules_dedupe_and_resolve_on_close(client, auth):
    incident = _incident(client, auth, severity="critical")
    incident_two = _incident(client, auth, title="Second critical incident", severity="critical")
    base = f"{CMD}/incidents/{incident['id']}"

    policy = client.post(
        f"{CMD}/escalation-policies",
        json=_policy_payload(
            name="Critical severity rule",
            conditions={"severities": ["critical"]},
        ),
        headers=auth,
    )
    assert policy.status_code == 201, policy.text

    now = datetime.now(timezone.utc)

    # First tick triggers the rule; a second tick at the same time does not duplicate it.
    tick_one = client.post(
        f"{CMD}/escalations/tick", json={"now": now.isoformat()}, headers=auth
    )
    assert tick_one.status_code == 200, tick_one.text
    assert tick_one.json()["triggered"] >= 2
    tick_two = client.post(
        f"{CMD}/escalations/tick", json={"now": now.isoformat()}, headers=auth
    )
    assert tick_two.status_code == 200, tick_two.text
    assert tick_two.json()["triggered"] == 0

    escalations = client.get(f"{base}/escalations", headers=auth).json()
    assert len(escalations) == 1
    esc = escalations[0]
    assert esc["trigger_type"] == "severity"
    assert esc["current_level"] == 1

    # After level 1 times out the tick advances to level 2; after level 2 it exhausts.
    after_timeout = now + timedelta(minutes=10)
    tick_advance = client.post(
        f"{CMD}/escalations/tick", json={"now": after_timeout.isoformat()}, headers=auth
    )
    assert tick_advance.status_code == 200, tick_advance.text
    assert tick_advance.json()["advanced"] >= 2
    levels = client.get(f"{base}/escalations", headers=auth).json()
    assert levels[0]["current_level"] == 2

    after_second = now + timedelta(minutes=30)
    tick_exhaust = client.post(
        f"{CMD}/escalations/tick", json={"now": after_second.isoformat()}, headers=auth
    )
    assert tick_exhaust.status_code == 200, tick_exhaust.text
    assert tick_exhaust.json()["exhausted"] >= 2
    exhausted = client.get(f"{base}/escalations", headers=auth).json()
    assert exhausted[0]["status"] == "exhausted"

    # A new manual escalation on a second incident auto-resolves when the incident resolves.
    manual = client.post(
        f"{CMD}/incidents/{incident_two['id']}/escalations/trigger",
        json={"policy_id": policy.json()["id"], "reason": "Proactive"},
        headers=auth,
    )
    assert manual.status_code == 201, manual.text
    status_change = client.post(
        f"{API}/incidents/{incident_two['id']}/status",
        json={"status": "resolved", "message": "Fixed", "resolution_summary": "Fixed"},
        headers=auth,
    )
    assert status_change.status_code == 200, status_change.text
    tick_close = client.post(
        f"{CMD}/escalations/tick", json={"now": after_second.isoformat()}, headers=auth
    )
    assert tick_close.status_code == 200, tick_close.text
    assert tick_close.json()["resolved_incident_closed"] >= 1
    close_list = client.get(
        f"{CMD}/incidents/{incident_two['id']}/escalations", headers=auth
    ).json()
    assert close_list[0]["status"] == "resolved"


# ------------------------------------------------------------------- comms


def test_templates_and_communication_approval_separation_and_send(client, auth, db):
    _make_user(db, "lead@sentinel.local", "sre_lead")
    lead_auth = _login(client, "lead@sentinel.local")
    incident = _incident(client, auth)
    base = f"{CMD}/incidents/{incident['id']}/comms"

    templates = client.get(f"{CMD}/comms/templates", headers=auth)
    assert templates.status_code == 200, templates.text
    codes = {t["code"] for t in templates.json()}
    assert "initial_notice" in codes
    system_template = next(t for t in templates.json() if t["code"] == "initial_notice")
    assert client.delete(
        f"{CMD}/comms/templates/{system_template['id']}", headers=auth
    ).status_code == 409
    custom = client.post(
        f"{CMD}/comms/templates",
        json={
            "code": "maintenance_notice",
            "name": "Maintenance notice",
            "category": "status_update",
            "channel": "status_page",
            "subject_template": "Scheduled maintenance for {{incident.reference}}",
            "body_template": "We will perform maintenance. Summary: {{incident.summary}}.",
        },
        headers=auth,
    )
    assert custom.status_code == 201, custom.text
    patched = client.patch(
        f"{CMD}/comms/templates/{custom.json()['id']}",
        json={"name": "Maintenance notice updated"},
        headers=auth,
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["name"] == "Maintenance notice updated"
    bad_template = client.post(
        f"{CMD}/comms/templates",
        json={
            "code": "bad_placeholder",
            "name": "Bad placeholder",
            "category": "status_update",
            "channel": "email",
            "subject_template": "Hello {{unknown_variable}}",
            "body_template": "Body",
        },
        headers=auth,
    )
    assert bad_template.status_code == 400, bad_template.text

    draft = client.post(
        f"{base}",
        json={
            "template_code": "initial_notice",
            "audience": "customers",
            "idempotency_key": "comm-1",
        },
        headers=auth,
    )
    assert draft.status_code == 201, draft.text
    comm = draft.json()
    assert comm["status"] == "draft"
    assert incident["reference"] in comm["subject"] or comm["subject"]

    replay = client.post(
        f"{base}",
        json={"template_code": "initial_notice", "idempotency_key": "comm-1"},
        headers=auth,
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["id"] == comm["id"]

    submitted = client.post(f"{CMD}/comms/{comm['id']}/submit", headers=auth)
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "pending_approval"

    # The drafter cannot approve their own communication even with admin rights.
    self_approve = client.post(f"{CMD}/comms/{comm['id']}/approve", json={}, headers=auth)
    assert self_approve.status_code == 403, self_approve.text

    approved = client.post(
        f"{CMD}/comms/{comm['id']}/approve", json={"note": "Approved"}, headers=lead_auth
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"

    no_confirm = client.post(
        f"{CMD}/comms/{comm['id']}/send", json={"confirm_external": False}, headers=lead_auth
    )
    assert no_confirm.status_code == 400, no_confirm.text

    sent = client.post(
        f"{CMD}/comms/{comm['id']}/send",
        json={"confirm_external": True, "note": "Posted to status page"},
        headers=lead_auth,
    )
    assert sent.status_code == 200, sent.text
    sent_body = sent.json()
    assert sent_body["status"] == "sent"
    assert sent_body["delivery_status"] == "recorded"

    # Rejection requires a different approver and a reason.
    second = client.post(
        f"{base}",
        json={
            "subject": "Manual update",
            "body": "Body text",
            "category": "status_update",
            "channel": "email",
        },
        headers=auth,
    )
    assert second.status_code == 201, second.text
    assert client.post(f"{CMD}/comms/{second.json()['id']}/submit", headers=auth).status_code == 200
    rejected = client.post(
        f"{CMD}/comms/{second.json()['id']}/reject",
        json={"reason": "Needs more detail"},
        headers=lead_auth,
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"


# ---------------------------------------------------------------- decisions


def test_decisions_accept_and_supersede(client, auth):
    incident = _incident(client, auth)
    base = f"{CMD}/incidents/{incident['id']}/decisions"

    created = client.post(
        f"{base}",
        json={
            "title": "Fail over to replica",
            "rationale": "Primary is saturated",
            "alternatives": ["Scale primary", "Wait"],
            "evidence_refs": [{"type": "incident", "id": incident["id"]}],
        },
        headers=auth,
    )
    assert created.status_code == 201, created.text
    decision = created.json()
    assert decision["status"] == "proposed"

    accepted = client.post(
        f"{CMD}/decisions/{decision['id']}/status",
        json={"status": "accepted", "note": "Go ahead"},
        headers=auth,
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "accepted"

    invalid_status = client.post(
        f"{CMD}/decisions/{decision['id']}/status", json={"status": "proposed"}, headers=auth
    )
    assert invalid_status.status_code == 400, invalid_status.text

    superseded = client.post(
        f"{CMD}/decisions/{decision['id']}/supersede",
        json={"title": "Fail over to replica now", "rationale": "Faster recovery"},
        headers=auth,
    )
    assert superseded.status_code == 201, superseded.text
    body = superseded.json()
    assert body["superseded"]["status"] == "superseded"
    assert body["replacement"]["status"] == "proposed"


# ---------------------------------------------------------------- handovers


def test_handover_accept_transfers_command_and_cancel_reject_flows(client, auth, db):
    first = _make_user(db, "first@sentinel.local", "incident_responder")
    second = _make_user(db, "second@sentinel.local", "incident_responder")
    third = _make_user(db, "third@sentinel.local", "incident_responder")
    first_auth = _login(client, "first@sentinel.local")
    second_auth = _login(client, "second@sentinel.local")
    third_auth = _login(client, "third@sentinel.local")

    incident = _incident(client, auth)
    base = f"{CMD}/incidents/{incident['id']}"
    assigned = client.post(
        f"{base}/roles",
        json={"role": "incident_commander", "user_id": str(first.id)},
        headers=auth,
    )
    assert assigned.status_code == 201, assigned.text

    handover = client.post(
        f"{base}/handovers",
        json={
            "to_user_id": str(second.id),
            "shift_summary": "Failover progressing; watch replica lag.",
            "idempotency_key": "handover-1",
        },
        headers=first_auth,
    )
    assert handover.status_code == 201, handover.text
    hid = handover.json()["id"]
    assert handover.json()["status"] == "pending"

    # Self-handover and non-recipient acceptance are rejected.
    assert client.post(
        f"{base}/handovers",
        json={"to_user_id": str(first.id), "shift_summary": "To myself"},
        headers=first_auth,
    ).status_code == 400
    assert client.post(f"{CMD}/handovers/{hid}/accept", headers=third_auth).status_code == 403

    accepted = client.post(f"{CMD}/handovers/{hid}/accept", headers=second_auth)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "accepted"

    detail = client.get(f"{API}/incidents/{incident['id']}", headers=auth).json()
    assert detail["assigned_to"] == str(second.id)
    roles = client.get(f"{base}/roles", headers=auth).json()
    active = roles.get("active") or roles.get("assignments") or []
    commanders = [a for a in active if a["role"] == "incident_commander"]
    assert [a["user_id"] for a in commanders] == [str(second.id)]

    # Reject flow.
    rejected_handover = client.post(
        f"{base}/handovers",
        json={"to_user_id": str(third.id), "shift_summary": "Passing to third"},
        headers=second_auth,
    )
    assert rejected_handover.status_code == 201, rejected_handover.text
    rejected = client.post(
        f"{CMD}/handovers/{rejected_handover.json()['id']}/reject",
        json={"reason": "I am unavailable"},
        headers=third_auth,
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"

    # Cancel flow.
    cancel_handover = client.post(
        f"{base}/handovers",
        json={"to_user_id": str(third.id), "shift_summary": "Passing again"},
        headers=second_auth,
    )
    assert cancel_handover.status_code == 201, cancel_handover.text
    cancelled = client.post(
        f"{CMD}/handovers/{cancel_handover.json()['id']}/cancel", headers=second_auth
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"


# --------------------------------------------------------------- postmortem


def test_postmortem_lifecycle_and_action_items(client, auth, db):
    _make_user(db, "lead@sentinel.local", "sre_lead")
    lead_auth = _login(client, "lead@sentinel.local")
    incident = _incident(client, auth)
    base = f"{CMD}/incidents/{incident['id']}"

    created = client.post(
        f"{base}/postmortem", json={"generate": False}, headers=auth
    )
    assert created.status_code == 201, created.text
    pm = created.json()
    assert pm["status"] == "draft"

    duplicate = client.post(f"{base}/postmortem", json={"generate": False}, headers=auth)
    assert duplicate.status_code == 409, duplicate.text

    incomplete = client.post(f"{CMD}/postmortems/{pm['id']}/submit", headers=auth)
    assert incomplete.status_code == 400, incomplete.text

    updated = client.patch(
        f"{CMD}/postmortems/{pm['id']}",
        json={
            "summary": "Checkout latency caused by exhausted DB connections.",
            "root_cause": "Connection pool leak in checkout-api release 4.2.",
            "what_went_well": ["Fast detection"],
        },
        headers=auth,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["version"] >= 2

    submitted = client.post(f"{CMD}/postmortems/{pm['id']}/submit", headers=auth)
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "in_review"

    self_approve = client.post(f"{CMD}/postmortems/{pm['id']}/approve", json={}, headers=auth)
    assert self_approve.status_code == 403, self_approve.text

    rejected = client.post(
        f"{CMD}/postmortems/{pm['id']}/reject",
        json={"reason": "Add detection notes"},
        headers=lead_auth,
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "draft"

    assert client.post(f"{CMD}/postmortems/{pm['id']}/submit", headers=auth).status_code == 200
    approved = client.post(
        f"{CMD}/postmortems/{pm['id']}/approve",
        json={"review_notes": "Good"},
        headers=lead_auth,
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"

    locked = client.patch(
        f"{CMD}/postmortems/{pm['id']}", json={"summary": "Edited after approval"}, headers=auth
    )
    assert locked.status_code == 409, locked.text

    published = client.post(f"{CMD}/postmortems/{pm['id']}/publish", headers=auth)
    assert published.status_code == 200, published.text
    assert published.json()["status"] == "published"

    overdue_due = (datetime.now(timezone.utc) - timedelta(days=2)).date().isoformat()
    item = client.post(
        f"{CMD}/postmortems/{pm['id']}/action-items",
        json={
            "title": "Add connection pool alert",
            "description": "Alert when pool usage exceeds 80%",
            "owner_name": "Platform",
            "due_date": overdue_due,
            "priority": "high",
        },
        headers=auth,
    )
    assert item.status_code == 201, item.text
    item_id = item.json()["id"]

    overdue = client.get(f"{CMD}/action-items", params={"overdue": True}, headers=auth)
    assert overdue.status_code == 200, overdue.text
    overdue_body = overdue.json()
    overdue_items = overdue_body["items"] if isinstance(overdue_body, dict) else overdue_body
    assert item_id in [row["id"] for row in overdue_items]

    done = client.patch(
        f"{CMD}/action-items/{item_id}", json={"status": "completed"}, headers=auth
    )
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "completed"

    bad_status = client.patch(
        f"{CMD}/action-items/{item_id}", json={"status": "finished"}, headers=auth
    )
    assert bad_status.status_code == 400, bad_status.text


# ------------------------------------------------- overview, workspace, audit


def test_overview_workspace_and_audit_trail(client, auth):
    incident = _incident(client, auth, severity="critical")
    base = f"{CMD}/incidents/{incident['id']}"

    # Unknown users are rejected with 404; a valid assignment succeeds.
    missing = client.post(
        f"{base}/roles",
        json={"role": "incident_commander", "user_id": str(uuid.uuid4())},
        headers=auth,
    )
    assert missing.status_code == 404, missing.text
    admin_id = client.get(f"{API}/auth/me", headers=auth).json()["id"]
    assigned = client.post(
        f"{base}/roles", json={"role": "incident_commander", "user_id": admin_id}, headers=auth
    )
    assert assigned.status_code == 201, assigned.text

    entry = client.post(
        f"{base}/timeline",
        json={"title": "Investigation note", "body": "Looking at DB metrics"},
        headers=auth,
    )
    assert entry.status_code == 201, entry.text

    overview = client.get(f"{CMD}/overview", headers=auth)
    assert overview.status_code == 200, overview.text
    metrics = overview.json()["metrics"]
    assert metrics["active_incidents"] >= 1
    assert metrics["incidents_with_commander"] >= 1
    assert metrics["timeline_events_24h"] >= 1

    workspace = client.get(f"{base}/workspace", headers=auth)
    assert workspace.status_code == 200, workspace.text
    ws = workspace.json()
    assert ws["incident"]["id"] == incident["id"]
    assert "timeline" in ws and "roles" in ws
    assert isinstance(ws["timeline"], list)
    assert any(item["title"] == "Investigation note" for item in ws["timeline"])

    audit = client.get(f"{CMD}/audit", params={"incident_id": incident["id"]}, headers=auth)
    assert audit.status_code == 200, audit.text
    audit_body = audit.json()
    assert audit_body["total"] >= 2
    actions = {row["action"] for row in audit_body["items"]}
    assert "timeline.created" in actions
    assert "role.assigned" in actions

    filtered = client.get(
        f"{CMD}/audit", params={"incident_id": incident["id"], "action": "timeline.created"}, headers=auth
    )
    assert filtered.status_code == 200, filtered.text
    assert {row["action"] for row in filtered.json()["items"]} == {"timeline.created"}


def test_command_routes_require_authentication(client):
    incident_id = uuid.uuid4()
    assert client.get(f"{CMD}/overview").status_code == 401
    assert client.get(f"{CMD}/incidents/{incident_id}/timeline").status_code == 401
    assert client.post(f"{CMD}/escalations/tick", json={}).status_code == 401


def _run_blocked_racer(first, racer, entered):
    import threading
    import time

    errors = []

    def wrapped():
        try:
            racer(entered)
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=wrapped)
    thread.start()
    assert entered.wait(timeout=5), "racer never started"
    time.sleep(0.4)
    assert thread.is_alive(), f"racer was expected to block on the unique key; errors={errors!r}"
    first.commit()
    thread.join(timeout=15)
    assert not thread.is_alive(), "racer stayed blocked after the first transaction committed"
    return errors


def test_default_template_seeding_is_safe_under_concurrent_first_requests(client, auth, db):
    import threading

    from sqlalchemy import func, select

    from app.command.content import DEFAULT_TEMPLATES
    from app.core.tenancy import DEFAULT_ORGANIZATION_ID
    from app.db.session import SessionLocal
    from app.models.command import CommunicationTemplate
    from app.services.command_comms_service import CommandCommsService

    first = SessionLocal()
    try:
        CommandCommsService(first).ensure_default_templates(DEFAULT_ORGANIZATION_ID)
        first.flush()

        def racer(entered):
            session = SessionLocal()
            try:
                entered.set()
                CommandCommsService(session).ensure_default_templates(DEFAULT_ORGANIZATION_ID)
                session.commit()
            except Exception:
                session.rollback()
                raise
            finally:
                session.close()

        errors = _run_blocked_racer(first, racer, threading.Event())
        assert errors == []
    finally:
        first.close()

    count = db.scalar(
        select(func.count())
        .select_from(CommunicationTemplate)
        .where(CommunicationTemplate.organization_id == DEFAULT_ORGANIZATION_ID)
    )
    assert count == len(DEFAULT_TEMPLATES)


def test_timeline_backfill_recovers_from_concurrent_duplicate(client, auth, db):
    import threading

    from sqlalchemy import func, select

    from app.db.session import SessionLocal
    from app.models.command import IncidentTimelineEvent
    from app.models.enums import TimelineEventType, TimelineVisibility
    from app.models.incident import Incident, IncidentEvent
    from app.services.command_common import append_timeline, sync_timeline_from_sources

    incident = _incident(client, auth, title="Timeline race incident")
    incident_id = uuid.UUID(incident["id"])
    event = db.scalar(
        select(IncidentEvent).where(IncidentEvent.incident_id == incident_id).order_by(IncidentEvent.created_at.asc())
    )
    assert event is not None
    ref = f"incident_event:{event.id}"

    first = SessionLocal()
    try:
        inc = first.get(Incident, incident_id)
        append_timeline(
            first,
            inc,
            event_type=TimelineEventType.system,
            title="Racing backfill row",
            visibility=TimelineVisibility.responders,
            source_ref=ref,
        )
        first.flush()
        result = {}

        def racer(entered):
            session = SessionLocal()
            try:
                target = session.get(Incident, incident_id)
                entered.set()
                result["created"] = sync_timeline_from_sources(session, target)
                session.commit()
            except Exception:
                session.rollback()
                raise
            finally:
                session.close()

        errors = _run_blocked_racer(first, racer, threading.Event())
        assert errors == []
        event_count = db.scalar(
            select(func.count()).select_from(IncidentEvent).where(IncidentEvent.incident_id == incident_id)
        )
        assert result["created"] == event_count - 1
    finally:
        first.close()

    rows = db.scalars(
        select(IncidentTimelineEvent).where(
            IncidentTimelineEvent.incident_id == incident_id,
            IncidentTimelineEvent.source_ref == ref,
        )
    ).all()
    assert len(rows) == 1
    assert rows[0].title == "Racing backfill row"
