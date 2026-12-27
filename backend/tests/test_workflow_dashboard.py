from tests.conftest import API, create_service, force_check, run_sweep


def test_empty_dashboard_is_truthful(client, auth):
    response = client.get(f"{API}/dashboard/summary", headers=auth)
    assert response.status_code == 200
    body = response.json()
    assert body["services"] == {
        "total": 0,
        "monitored": 0,
        "by_status": {"unknown": 0, "healthy": 0, "degraded": 0, "down": 0},
    }
    assert body["alerts"]["open"] == 0
    assert body["alerts"]["by_severity"] == {
        "critical": 0,
        "high": 0,
        "medium": 0,
        "low": 0,
    }
    assert body["incidents"]["active"] == 0
    assert len(body["activity"]) == 12
    assert sum(bucket["alerts_created"] for bucket in body["activity"]) == 0
    assert body["recent_alerts"] == []
    assert body["recent_incidents"] == []
    assert body["monitoring"]["simulated"] is True
    assert body["monitoring"]["source"] == "demo_simulator"
    assert body["window_hours"] == 24

    bad_window = client.get(f"{API}/dashboard/summary?window_hours=0", headers=auth)
    assert bad_window.status_code == 422


def test_full_workflow_register_monitor_alert_incident_history(client, auth, monkeypatch):
    service = create_service(
        client,
        auth,
        name="checkout-api",
        description="Customer checkout API",
        environment="production",
        tier="critical",
        simulation_profile="stable",
    )
    assert service["status"] == "unknown"

    # 1. Monitor: simulated check reports the service down
    force_check(monkeypatch, "down", "Simulated check: connection timeout after 5000 ms", 5000)
    sweep = run_sweep(client, auth)
    assert sweep["simulated"] is True
    assert sweep["alerts_created"] == 1
    assert sweep["incidents_created"] == 1

    # 2. Alert generated and linked to an incident
    alert = client.get(f"{API}/alerts", headers=auth).json()["items"][0]
    assert alert["rule"] == "service_down"
    assert alert["incident_reference"] == "INC-00001"
    incident = client.get(f"{API}/incidents", headers=auth).json()["items"][0]
    assert incident["title"] == "checkout-api is down"

    # 3. Investigation produces a deterministic report grounded in stored evidence
    investigate = client.post(f"{API}/incidents/{incident['id']}/investigate", headers=auth)
    assert investigate.status_code == 200
    report = investigate.json()
    assert report["status"] == "completed"
    assert report["provider"] == "deterministic"
    assert report["llm_used"] is False
    assert report["hypotheses"]
    assert report["recommendations"]
    assert any(item["type"] == "alert" for item in report["evidence"])

    # 4. Status updates and notes build the history
    base = f"{API}/incidents/{incident['id']}"
    assert client.post(
        base + "/events", json={"message": "Checked upstream dependency status."}, headers=auth
    ).status_code == 201
    assert client.post(
        base + "/status", json={"status": "identified", "message": "Root cause found"}, headers=auth
    ).status_code == 200
    assert client.post(
        base + "/status",
        json={
            "status": "resolved",
            "message": "Rolled back faulty release",
            "resolution_summary": "Bad release rolled back; service restored.",
        },
        headers=auth,
    ).status_code == 200
    resolved = client.post(base + "/status", json={"status": "closed"}, headers=auth)
    assert resolved.status_code == 200
    detail = resolved.json()
    investigation_events = [
        event for event in detail["events"]
        if event["event_type"] in ("investigation_requested", "investigation_completed", "root_cause_suggested")
    ]
    assert investigation_events[0]["event_type"] == "investigation_requested"
    assert investigation_events[1]["event_type"] == "investigation_completed"
    assert investigation_events[0]["from_status"] == "open"
    assert investigation_events[0]["to_status"] == "investigating"
    assert [event["event_type"] for event in detail["events"] if event["event_type"] not in ("investigation_completed", "root_cause_suggested")] == [
        "created",
        "investigation_requested",
        "note_added",
        "status_changed",
        "status_changed",
        "status_changed",
    ]
    assert detail["status"] == "closed"
    assert detail["resolution_summary"] == "Bad release rolled back; service restored."
    status_changes = [event for event in detail["events"] if event["event_type"] == "status_changed"]
    assert status_changes[0]["from_status"] == "investigating"
    assert status_changes[0]["to_status"] == "identified"

    # 5. Resolving the incident also resolved the linked alert
    linked_alert = client.get(f"{API}/alerts/{alert['id']}", headers=auth).json()
    assert linked_alert["status"] == "resolved"

    # 6. Service recovers on the next simulated sweep
    force_check(monkeypatch, "healthy", "Simulated check: healthy response in 55 ms", 55)
    recovery = run_sweep(client, auth)
    assert recovery["alerts_resolved"] == 0
    assert recovery["alerts_created"] == 0
    assert client.get(f"{API}/services/{service['id']}", headers=auth).json()["status"] == "healthy"

    # 7. Dashboard reflects stored records
    summary = client.get(f"{API}/dashboard/summary", headers=auth).json()
    assert summary["services"]["total"] == 1
    assert summary["services"]["monitored"] == 1
    assert summary["services"]["by_status"]["healthy"] == 1
    assert summary["alerts"]["open"] == 0
    assert summary["alerts"]["resolved"] == 1
    assert summary["alerts"]["open_by_severity"]["critical"] == 0
    assert summary["incidents"]["active"] == 0
    assert summary["incidents"]["by_status"]["closed"] == 1
    assert sum(bucket["alerts_created"] for bucket in summary["activity"]) == 1
    assert sum(bucket["incidents_created"] for bucket in summary["activity"]) == 1
    assert summary["recent_alerts"][0]["id"] == alert["id"]
    assert summary["recent_incidents"][0]["id"] == incident["id"]
    assert summary["monitoring"]["last_sweep_at"] is not None


def test_incident_lifecycle_and_alert_recovery_independent(client, auth, monkeypatch):
    create_service(client, auth, name="outage-api", environment="production", tier="critical")
    create_service(client, auth, name="staging-api", environment="staging", tier="standard")
    force_check(monkeypatch, "down")
    run_sweep(client, auth)
    assert client.get(f"{API}/alerts", headers=auth).json()["total"] == 2
    assert client.get(f"{API}/incidents", headers=auth).json()["total"] == 2

    summary = client.get(f"{API}/dashboard/summary", headers=auth).json()
    assert summary["services"]["total"] == 2
    assert summary["services"]["by_status"]["down"] == 2
    assert summary["alerts"]["open"] == 2
    assert summary["alerts"]["open_by_severity"]["critical"] == 2
    assert summary["incidents"]["active"] == 2
    assert summary["incidents"]["active_by_severity"]["critical"] == 2

    infra = client.get(f"{API}/infrastructure/overview", headers=auth).json()
    assert infra["simulated"] is True
    sources = {source["key"]: source for source in infra["sources"]}
    assert sources["demo_simulator"]["simulated"] is True
    assert sources["demo_simulator"]["status"] == "active"
    assert sources["demo_simulator"]["interval_seconds"] == 15
    assert sources["demo_simulator"]["last_sweep_at"] is not None
    assert sources["prometheus"]["status"] == "not_configured"
    assert sources["prometheus"]["simulated"] is False
    assert sources["loki"]["status"] == "planned"
    assert "No Prometheus server is connected" in sources["prometheus"]["detail"]

    environments = {group["environment"]: group for group in infra["environments"]}
    assert environments["production"]["down"] == 1
    assert environments["production"]["total_services"] == 1
    assert environments["staging"]["down"] == 1
    assert "demo" not in environments


def test_dashboard_activity_counts_respect_window(client, auth, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from app.db.session import SessionLocal
    from app.models.alert import Alert
    from app.models.enums import AlertRule, AlertSeverity, AlertSource, AlertStatus
    from app.models.incident import Incident

    create_service(client, auth, name="checkout-api")
    force_check(monkeypatch, "down")
    run_sweep(client, auth)

    old_time = datetime.now(timezone.utc) - timedelta(hours=40)
    session = SessionLocal()
    try:
        old_alert = Alert(
            title="Old alert outside window",
            description="seeded",
            severity=AlertSeverity.low,
            status=AlertStatus.resolved,
            source=AlertSource.manual,
            rule=AlertRule.manual,
            first_seen_at=old_time,
            last_seen_at=old_time,
            created_at=old_time,
            updated_at=old_time,
        )
        old_incident = Incident(
            title="Old incident outside window",
            summary="seeded",
            severity=AlertSeverity.low,
            status="resolved",
            created_at=old_time,
            updated_at=old_time,
        )
        session.add_all([old_alert, old_incident])
        session.commit()
    finally:
        session.close()

    summary = client.get(f"{API}/dashboard/summary?window_hours=24", headers=auth).json()
    assert sum(bucket["alerts_created"] for bucket in summary["activity"]) == 1
    assert sum(bucket["incidents_created"] for bucket in summary["activity"]) == 1

    wide = client.get(f"{API}/dashboard/summary?window_hours=48", headers=auth).json()
    assert sum(bucket["alerts_created"] for bucket in wide["activity"]) == 2
    assert sum(bucket["incidents_created"] for bucket in wide["activity"]) == 2
    assert len(wide["activity"]) == 12
