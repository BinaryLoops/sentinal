import uuid

from tests.conftest import API, create_service


def make_incident(client, auth, **overrides):
    payload = {
        "title": "Checkout latency spike",
        "summary": "Customers see slow checkout responses",
        "severity": "high",
    }
    payload.update(overrides)
    response = client.post(f"{API}/incidents", json=payload, headers=auth)
    assert response.status_code == 201, response.text
    return response.json()


def make_alert(client, auth, **overrides):
    payload = {"title": "Manual alert", "description": "Observed by operator", "severity": "high"}
    payload.update(overrides)
    response = client.post(f"{API}/alerts", json=payload, headers=auth)
    assert response.status_code == 201, response.text
    return response.json()


def test_create_manual_incident(client, auth, admin):
    service = create_service(client, auth, name="checkout-api")
    incident = make_incident(
        client,
        auth,
        service_id=service["id"],
        assigned_to=str(admin.id),
        severity="critical",
    )
    assert incident["reference"] == "INC-00001"
    assert incident["status"] == "open"
    assert incident["service_name"] == "checkout-api"
    assert incident["assigned_to_name"] == "Test Admin"
    assert incident["created_by_name"] == "Test Admin"
    assert incident["source_alert_id"] is None
    assert incident["investigation_status"] == "not_started"

    detail = client.get(f"{API}/incidents/{incident['id']}", headers=auth).json()
    assert len(detail["events"]) == 1
    assert detail["events"][0]["event_type"] == "created"
    assert detail["events"][0]["actor_name"] == "Test Admin"
    assert "created manually" in detail["events"][0]["message"]
    assert set(detail["allowed_next_statuses"]) == {
        "investigating",
        "identified",
        "monitoring",
        "resolved",
        "closed",
    }

    second = make_incident(client, auth, title="Second incident")
    assert second["reference"] == "INC-00002"


def test_create_incident_validation_and_missing_relations(client, auth):
    short_title = client.post(f"{API}/incidents", json={"title": "ab"}, headers=auth)
    assert short_title.status_code == 422

    unknown_service = client.post(
        f"{API}/incidents",
        json={"title": "Valid title", "service_id": str(uuid.uuid4())},
        headers=auth,
    )
    assert unknown_service.status_code == 404

    unknown_assignee = client.post(
        f"{API}/incidents",
        json={"title": "Valid title", "assigned_to": str(uuid.uuid4())},
        headers=auth,
    )
    assert unknown_assignee.status_code == 404

    unknown_alert = client.post(
        f"{API}/incidents",
        json={"title": "Valid title", "source_alert_id": str(uuid.uuid4())},
        headers=auth,
    )
    assert unknown_alert.status_code == 404


def test_create_incident_from_alert(client, auth):
    service = create_service(client, auth, name="checkout-api")
    alert = make_alert(client, auth, service_id=service["id"], title="CPU saturation", severity="critical")

    response = client.post(f"{API}/alerts/{alert['id']}/incident", headers=auth)
    assert response.status_code == 201, response.text
    incident = response.json()
    assert incident["reference"] == "INC-00001"
    assert incident["title"] == "CPU saturation"
    assert incident["severity"] == "critical"
    assert incident["source_alert_id"] == alert["id"]
    assert incident["service_id"] == service["id"]
    assert incident["status"] == "open"

    refreshed_alert = client.get(f"{API}/alerts/{alert['id']}", headers=auth).json()
    assert refreshed_alert["status"] == "acknowledged"
    assert refreshed_alert["incident_id"] == incident["id"]
    assert refreshed_alert["incident_reference"] == "INC-00001"

    detail = client.get(f"{API}/incidents/{incident['id']}", headers=auth).json()
    assert detail["events"][0]["event_type"] == "created"
    assert "from alert 'CPU saturation'" in detail["events"][0]["message"]
    assert detail["source_alert_title"] == "CPU saturation"

    duplicate = client.post(f"{API}/alerts/{alert['id']}/incident", headers=auth)
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "conflict"

    missing = client.post(f"{API}/alerts/{uuid.uuid4()}/incident", headers=auth)
    assert missing.status_code == 404


def test_status_transitions_history_and_reopen(client, auth):
    incident = make_incident(client, auth)
    base = f"{API}/incidents/{incident['id']}"

    investigating = client.post(
        base + "/status", json={"status": "investigating", "message": "Looking into it"}, headers=auth
    )
    assert investigating.status_code == 200
    body = investigating.json()
    assert body["status"] == "investigating"
    assert body["acknowledged_at"] is not None
    assert "Looking into it" in body["events"][-1]["message"]
    assert "open → investigating" in body["events"][-1]["message"]
    assert body["events"][-1]["from_status"] == "open"
    assert body["events"][-1]["to_status"] == "investigating"
    assert body["events"][-1]["actor_name"] == "Test Admin"

    same = client.post(base + "/status", json={"status": "investigating"}, headers=auth)
    assert same.status_code == 400
    assert "already in status" in same.json()["error"]["message"]

    identified = client.post(base + "/status", json={"status": "identified"}, headers=auth)
    assert identified.json()["status"] == "identified"
    monitoring = client.post(base + "/status", json={"status": "monitoring"}, headers=auth)
    assert monitoring.json()["status"] == "monitoring"
    resolved = client.post(
        base + "/status",
        json={
            "status": "resolved",
            "message": "Fix deployed",
            "resolution_summary": "Connection pool exhausted; pool size increased.",
        },
        headers=auth,
    )
    assert resolved.status_code == 200
    resolved_body = resolved.json()
    assert resolved_body["status"] == "resolved"
    assert resolved_body["resolved_at"] is not None
    assert resolved_body["resolution_summary"] == "Connection pool exhausted; pool size increased."
    assert set(resolved_body["allowed_next_statuses"]) == {"investigating", "closed"}

    closed = client.post(base + "/status", json={"status": "closed"}, headers=auth)
    assert closed.status_code == 200
    assert closed.json()["closed_at"] is not None

    invalid = client.post(base + "/status", json={"status": "resolved"}, headers=auth)
    assert invalid.status_code == 400
    assert invalid.json()["error"]["code"] == "bad_request"
    assert invalid.json()["error"]["details"] == {"allowed": ["investigating"]}

    same_closed = client.post(base + "/status", json={"status": "closed"}, headers=auth)
    assert same_closed.status_code == 400

    reopened = client.post(
        base + "/status", json={"status": "investigating", "message": "Recurring"}, headers=auth
    )
    assert reopened.status_code == 200
    reopened_body = reopened.json()
    assert reopened_body["status"] == "investigating"
    assert reopened_body["resolved_at"] is None
    assert reopened_body["closed_at"] is None

    event_types = [event["event_type"] for event in reopened_body["events"]]
    assert event_types == ["created"] + ["status_changed"] * 6
    assert reopened_body["events"][-1]["from_status"] == "closed"
    assert reopened_body["events"][-1]["to_status"] == "investigating"


def test_resolving_incident_resolves_linked_alert(client, auth):
    alert = make_alert(client, auth, title="Disk full")
    incident = client.post(f"{API}/alerts/{alert['id']}/incident", headers=auth).json()
    base = f"{API}/incidents/{incident['id']}"

    client.post(base + "/status", json={"status": "investigating"}, headers=auth)
    resolved = client.post(base + "/status", json={"status": "resolved"}, headers=auth)
    assert resolved.status_code == 200

    linked_alert = client.get(f"{API}/alerts/{alert['id']}", headers=auth).json()
    assert linked_alert["status"] == "resolved"
    assert linked_alert["resolution_note"] == f"Resolved via incident {incident['reference']}."
    assert linked_alert["resolved_by"] is not None


def test_notes_and_detail_updates(client, auth, admin):
    incident = make_incident(client, auth)
    base = f"{API}/incidents/{incident['id']}"

    blank = client.post(base + "/events", json={"message": "   "}, headers=auth)
    assert blank.status_code == 422

    note = client.post(
        base + "/events", json={"message": "Checked database connection pool metrics."}, headers=auth
    )
    assert note.status_code == 201
    last_event = note.json()["events"][-1]
    assert last_event["event_type"] == "note_added"
    assert last_event["message"] == "Checked database connection pool metrics."
    assert last_event["actor_name"] == "Test Admin"

    patched = client.patch(
        base,
        json={
            "severity": "critical",
            "assigned_to": str(admin.id),
            "root_cause": "Connection pool exhausted under load.",
            "summary": "Updated summary",
        },
        headers=auth,
    )
    assert patched.status_code == 200
    body = patched.json()
    assert body["severity"] == "critical"
    assert body["assigned_to"] == str(admin.id)
    assert body["assigned_to_name"] == "Test Admin"
    assert body["root_cause"] == "Connection pool exhausted under load."
    assert body["summary"] == "Updated summary"
    update_event = body["events"][-1]
    assert update_event["event_type"] == "details_updated"
    for fragment in ("severity → critical", "assignee → Test Admin", "root cause", "summary"):
        assert fragment in update_event["message"]

    unassigned = client.patch(base, json={"assigned_to": None}, headers=auth)
    assert unassigned.status_code == 200
    assert unassigned.json()["assigned_to"] is None
    assert unassigned.json()["assigned_to_name"] is None
    assert unassigned.json()["events"][-1]["message"] == "Incident details updated: unassigned."

    bad_assignee = client.patch(base, json={"assigned_to": str(uuid.uuid4())}, headers=auth)
    assert bad_assignee.status_code == 404

    untitled = client.patch(base, json={"title": "x"}, headers=auth)
    assert untitled.status_code == 422


def test_investigation_returns_deterministic_report(client, auth):
    incident = make_incident(client, auth)
    base = f"{API}/incidents/{incident['id']}"

    response = client.post(base + "/investigate", headers=auth)
    assert response.status_code == 200
    body = response.json()
    assert body["provider"] == "deterministic"
    assert body["status"] == "completed"
    assert body["llm_used"] is False
    assert body["incident_id"] == incident["id"]
    assert body["summary"]
    assert body["hypotheses"]
    assert body["recommendations"]
    assert "No change or deployment feed is connected" in " ".join(body["missing_information"])
    assert body["limitations"]

    detail = client.get(base, headers=auth).json()
    assert detail["status"] == "investigating"
    assert detail["acknowledged_at"] is not None
    assert detail["investigation_status"] == "completed"
    event_types = [event["event_type"] for event in detail["events"]]
    assert "investigation_requested" in event_types
    assert "investigation_completed" in event_types
    requested = detail["events"][event_types.index("investigation_requested")]
    assert requested["from_status"] == "open"
    assert requested["to_status"] == "investigating"

    history = client.get(base + "/investigations", headers=auth).json()
    assert len(history) == 1
    assert history[0]["id"] == body["id"]

    client.post(base + "/status", json={"status": "resolved"}, headers=auth)
    client.post(base + "/status", json={"status": "closed"}, headers=auth)
    closed_attempt = client.post(base + "/investigate", headers=auth)
    assert closed_attempt.status_code == 400
    assert "reopen" in closed_attempt.json()["error"]["message"]


def test_incident_list_filters(client, auth):
    service = create_service(client, auth, name="checkout-api")
    first = make_incident(client, auth, title="Alpha outage", severity="critical", service_id=service["id"])
    make_incident(client, auth, title="Beta latency", severity="low")
    client.post(f"{API}/incidents/{first['id']}/status", json={"status": "resolved"}, headers=auth)

    all_incidents = client.get(f"{API}/incidents", headers=auth).json()
    assert all_incidents["total"] == 2

    open_only = client.get(f"{API}/incidents?open_only=true", headers=auth).json()
    assert [item["title"] for item in open_only["items"]] == ["Beta latency"]

    by_status = client.get(f"{API}/incidents?status=resolved", headers=auth).json()
    assert [item["title"] for item in by_status["items"]] == ["Alpha outage"]

    by_severity = client.get(f"{API}/incidents?severity=critical", headers=auth).json()
    assert by_severity["total"] == 1

    search = client.get(f"{API}/incidents?q=beta", headers=auth).json()
    assert [item["title"] for item in search["items"]] == ["Beta latency"]

    by_service = client.get(f"{API}/incidents?service_id={service['id']}", headers=auth).json()
    assert by_service["total"] == 1

    missing = client.get(f"{API}/incidents/{uuid.uuid4()}", headers=auth)
    assert missing.status_code == 404
