import pytest

from app.models.enums import ServiceStatus, SimulationProfile
from app.models.service import Service
from app.services.monitoring_service import PROFILE_WEIGHTS, simulate_health_check
from tests.conftest import API, create_service, force_check, run_sweep


def test_simulator_profiles_are_labelled_and_probabilistic():
    for profile in SimulationProfile:
        weights = PROFILE_WEIGHTS[profile]
        assert weights, profile
        assert sum(weight for _, weight in weights) == pytest.approx(1.0)
        assert all(status in ServiceStatus for status, _ in weights)

    service = Service(name="outage-api", simulation_profile=SimulationProfile.outage)
    check = simulate_health_check(service)
    assert check.status in (ServiceStatus.down, ServiceStatus.degraded)
    assert check.message.startswith("Simulated check")
    if check.status == ServiceStatus.down:
        assert check.response_time_ms == 5000


def test_down_check_creates_alert_incident_and_history(client, auth, monkeypatch):
    service = create_service(client, auth, name="outage-api", simulation_profile="outage")
    force_check(monkeypatch, "down", "Simulated check: connection timeout after 5000 ms", 5000)

    result = run_sweep(client, auth)
    assert result["simulated"] is True
    assert result["skipped"] is False
    assert result["services_checked"] == 1
    assert result["status_changes"] == 1
    assert result["alerts_created"] == 1
    assert result["alerts_resolved"] == 0
    assert result["incidents_created"] == 1

    detail = client.get(f"{API}/services/{service['id']}", headers=auth).json()
    assert detail["status"] == "down"
    assert detail["last_response_time_ms"] == 5000
    assert detail["open_alert_count"] == 1
    assert detail["active_incident_count"] == 1
    assert len(detail["recent_checks"]) == 1
    check = detail["recent_checks"][0]
    assert check["source"] == "simulated"
    assert check["status"] == "down"
    assert check["message"] == "Simulated check: connection timeout after 5000 ms"

    alerts = client.get(f"{API}/alerts", headers=auth).json()
    assert alerts["total"] == 1
    alert = alerts["items"][0]
    assert alert["severity"] == "critical"
    assert alert["status"] == "open"
    assert alert["rule"] == "service_down"
    assert alert["source"] == "monitoring_simulator"
    assert alert["service_name"] == "outage-api"
    assert alert["incident_id"] is not None
    assert alert["incident_reference"] == "INC-00001"
    assert "Demo monitoring simulator" in alert["description"]
    assert "simulated telemetry" in alert["description"]

    incidents = client.get(f"{API}/incidents", headers=auth).json()
    assert incidents["total"] == 1
    incident = incidents["items"][0]
    assert incident["reference"] == "INC-00001"
    assert incident["source_alert_id"] == alert["id"]
    assert incident["status"] == "open"
    assert incident["severity"] == "critical"
    incident_detail = client.get(f"{API}/incidents/{incident['id']}", headers=auth).json()
    assert len(incident_detail["events"]) == 1
    event = incident_detail["events"][0]
    assert event["event_type"] == "created"
    assert event["actor_name"] == "SENTINEL system"
    assert "alert engine" in event["message"]
    assert event["event_metadata"] == {"source_alert_id": alert["id"]}

    status = client.get(f"{API}/monitoring/status", headers=auth).json()
    assert status["last_sweep_at"] is not None
    assert status["last_sweep_summary"]["alerts_created"] == 1


def test_repeated_down_sweep_does_not_duplicate_alert_or_incident(client, auth, monkeypatch):
    create_service(client, auth, name="outage-api")
    force_check(monkeypatch, "down")
    run_sweep(client, auth)
    first_alert = client.get(f"{API}/alerts", headers=auth).json()["items"][0]

    second = run_sweep(client, auth)
    assert second["alerts_created"] == 0
    assert second["incidents_created"] == 0
    assert second["status_changes"] == 0
    assert second["services_checked"] == 1

    alerts = client.get(f"{API}/alerts", headers=auth).json()
    assert alerts["total"] == 1
    assert alerts["items"][0]["last_seen_at"] >= first_alert["last_seen_at"]
    assert client.get(f"{API}/incidents", headers=auth).json()["total"] == 1
    checks = client.get(f"{API}/services/{first_alert['service_id']}/checks", headers=auth).json()
    assert len(checks) == 2


def test_recovery_auto_resolves_alert_but_not_incident(client, auth, monkeypatch):
    service = create_service(client, auth, name="recovering-api")
    force_check(monkeypatch, "down")
    run_sweep(client, auth)
    alert = client.get(f"{API}/alerts", headers=auth).json()["items"][0]
    incident = client.get(f"{API}/incidents", headers=auth).json()["items"][0]

    force_check(monkeypatch, "healthy", "Simulated check: healthy response in 40 ms", 40)
    result = run_sweep(client, auth)
    assert result["alerts_resolved"] == 1
    assert result["alerts_created"] == 0
    assert result["status_changes"] == 1

    resolved_alert = client.get(f"{API}/alerts/{alert['id']}", headers=auth).json()
    assert resolved_alert["status"] == "resolved"
    assert resolved_alert["resolved_by"] is None
    assert resolved_alert["resolution_note"].startswith("Auto-resolved")
    assert resolved_alert["resolved_at"] is not None

    incident_detail = client.get(f"{API}/incidents/{incident['id']}", headers=auth).json()
    assert incident_detail["status"] == "open"
    event_types = [event["event_type"] for event in incident_detail["events"]]
    assert event_types == ["created", "alert_auto_resolved"]
    assert "auto-resolved" in incident_detail["events"][-1]["message"]

    service_detail = client.get(f"{API}/services/{service['id']}", headers=auth).json()
    assert service_detail["status"] == "healthy"
    assert service_detail["open_alert_count"] == 0
    assert service_detail["active_incident_count"] == 1


def test_degraded_alert_severity_depends_on_tier(client, auth, monkeypatch):
    critical = create_service(client, auth, name="critical-api", tier="critical")
    standard = create_service(client, auth, name="standard-api", tier="standard")
    force_check(monkeypatch, "degraded", "Simulated check: elevated latency (900 ms)", 900)
    run_sweep(client, auth)

    alerts = client.get(f"{API}/alerts", headers=auth).json()
    assert alerts["total"] == 2
    by_service = {alert["service_id"]: alert for alert in alerts["items"]}
    assert by_service[critical["id"]]["severity"] == "high"
    assert by_service[critical["id"]]["rule"] == "service_degraded"
    assert by_service[standard["id"]]["severity"] == "medium"
    assert by_service[critical["id"]]["incident_id"] is None
    assert client.get(f"{API}/incidents", headers=auth).json()["total"] == 0


def test_acknowledge_resolve_and_manual_alert(client, auth, monkeypatch):
    service = create_service(client, auth, name="outage-api")
    force_check(monkeypatch, "down")
    run_sweep(client, auth)
    alert = client.get(f"{API}/alerts", headers=auth).json()["items"][0]

    acknowledged = client.post(f"{API}/alerts/{alert['id']}/acknowledge", headers=auth)
    assert acknowledged.status_code == 200
    assert acknowledged.json()["status"] == "acknowledged"
    assert acknowledged.json()["acknowledged_at"] is not None
    assert acknowledged.json()["acknowledged_by"] is not None

    again = client.post(f"{API}/alerts/{alert['id']}/acknowledge", headers=auth)
    assert again.status_code == 409

    still_down = run_sweep(client, auth)
    assert still_down["alerts_created"] == 0
    assert client.get(f"{API}/alerts", headers=auth).json()["total"] == 1

    resolved = client.post(
        f"{API}/alerts/{alert['id']}/resolve", json={"note": "Rolled back release"}, headers=auth
    )
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"
    assert resolved.json()["resolution_note"] == "Rolled back release"
    assert resolved.json()["resolved_by"] is not None

    resolve_again = client.post(f"{API}/alerts/{alert['id']}/resolve", json={}, headers=auth)
    assert resolve_again.status_code == 409
    ack_resolved = client.post(f"{API}/alerts/{alert['id']}/acknowledge", headers=auth)
    assert ack_resolved.status_code == 409

    incident = client.get(f"{API}/incidents", headers=auth).json()["items"][0]
    incident_detail = client.get(f"{API}/incidents/{incident['id']}", headers=auth).json()
    assert "alert_auto_resolved" in [event["event_type"] for event in incident_detail["events"]]
    assert "resolved manually" in incident_detail["events"][-1]["message"]

    manual = client.post(
        f"{API}/alerts",
        json={
            "service_id": service["id"],
            "title": "Certificate expires in 3 days",
            "description": "Reported by on-call engineer",
            "severity": "low",
        },
        headers=auth,
    )
    assert manual.status_code == 201
    assert manual.json()["source"] == "manual"
    assert manual.json()["rule"] == "manual"
    assert manual.json()["status"] == "open"

    bad_service = client.post(
        f"{API}/alerts",
        json={"service_id": "00000000-0000-0000-0000-000000000000", "title": "Bad service"},
        headers=auth,
    )
    assert bad_service.status_code == 404
    bad_title = client.post(f"{API}/alerts", json={"title": "  "}, headers=auth)
    assert bad_title.status_code == 422


def test_manual_check_endpoint(client, auth, monkeypatch):
    service = create_service(client, auth, name="manual-check-api")
    force_check(monkeypatch, "down", "Simulated check: connection timeout after 5000 ms", 5000)

    response = client.post(f"{API}/services/{service['id']}/check", headers=auth)
    assert response.status_code == 200
    body = response.json()
    assert body["status_changed"] is True
    assert body["alerts_created"] == 1
    assert body["incidents_created"] == 1
    assert body["check"]["source"] == "simulated"
    assert body["check"]["status"] == "down"

    updated = client.get(f"{API}/services/{service['id']}", headers=auth).json()
    assert updated["status"] == "down"
    assert len(updated["recent_checks"]) == 1

    missing = client.post(
        f"{API}/services/00000000-0000-0000-0000-000000000000/check", headers=auth
    )
    assert missing.status_code == 404


def test_monitoring_settings_and_status(client, auth):
    status = client.get(f"{API}/monitoring/status", headers=auth).json()
    assert status["simulated"] is True
    assert status["source"] == "demo_simulator"
    assert status["simulator_enabled"] is True
    assert status["interval_seconds"] == 15
    assert status["background_loop_running"] is False
    assert "demo monitoring simulator" in status["notice"].lower()
    assert "not from real infrastructure telemetry" in status["notice"].lower()

    patched = client.patch(
        f"{API}/monitoring/settings",
        json={"enabled": False, "interval_seconds": 30},
        headers=auth,
    )
    assert patched.status_code == 200
    assert patched.json()["enabled"] is False
    assert patched.json()["interval_seconds"] == 30

    saved = client.get(f"{API}/monitoring/settings", headers=auth).json()
    assert saved["enabled"] is False
    assert saved["interval_seconds"] == 30

    too_small = client.patch(f"{API}/monitoring/settings", json={"interval_seconds": 2}, headers=auth)
    assert too_small.status_code == 422
    too_large = client.patch(
        f"{API}/monitoring/settings", json={"interval_seconds": 99999}, headers=auth
    )
    assert too_large.status_code == 422

    after = client.get(f"{API}/monitoring/status", headers=auth).json()
    assert after["simulator_enabled"] is False
    assert after["interval_seconds"] == 30


def test_disabled_simulator_skips_scheduled_sweep(client, auth, db):
    create_service(client, auth, name="paused-api")
    client.patch(f"{API}/monitoring/settings", json={"enabled": False}, headers=auth)

    from app.services.monitoring_service import MonitoringService

    result = MonitoringService(db).run_sweep()
    assert result.skipped is True
    assert result.services_checked == 0
    assert "disabled" in result.reason

    forced = run_sweep(client, auth)
    assert forced["skipped"] is False
    assert forced["services_checked"] == 1


def test_scheduled_sweep_returns_result_for_background_loop(client, auth, monkeypatch):
    create_service(client, auth, name="scheduled-api", simulation_profile="outage")
    force_check(monkeypatch, "down")

    from app.services.scheduler import run_scheduled_sweep

    result = run_scheduled_sweep()
    assert result is not None
    assert result.skipped is False
    assert result.services_checked == 1
    assert result.alerts_created == 1
    assert result.incidents_created == 1
