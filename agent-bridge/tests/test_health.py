"""Liveness and readiness checks of the HTTP app against the scratch database."""

from __future__ import annotations

from fastapi.testclient import TestClient

from agent_bridge.app import create_app


def test_health_liveness_reports_service_and_version(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "sentinel-agent-bridge"
    assert body["version"]


def test_health_ready_passes_after_migrations(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.get("/health/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["checks"]["database"]["status"] == "ok"
    assert body["checks"]["schema"]["current_revision"] == "0002_deferrable_channel_agent_fk"
    assert body["checks"]["schema"]["status"] == "ok"
