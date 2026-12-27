import asyncio
import json
from datetime import datetime, timezone

import httpx
import pytest

from app.core.config import get_settings
from app.integrations.probes import probe_http
from app.integrations.prometheus import (
    PromSample,
    PrometheusClient,
    PrometheusTelemetryProvider,
    TelemetryUnavailable,
)
from app.models.enums import AlertRule, AlertSource, ServiceStatus, TargetStatus
from app.services.telemetry_service import (
    TelemetryService,
    downsample,
    evaluate_container_target,
    evaluate_host_target,
)
from tests.conftest import API, create_service


class FakePromClient:
    """Stands in for PrometheusClient; answers the provider's PromQL by metric name."""

    def __init__(self, host=None, container=None, *, targets_error=None):
        self.host = host or {}
        self.container = container or {}
        self.targets_error = targets_error
        self.queries: list[str] = []
        self.closed = False

    async def query(self, expression: str) -> list[PromSample]:
        self.queries.append(expression)
        if "node_cpu_seconds_total" in expression or "container_cpu_usage_seconds_total" in expression:
            value = self._pick("cpu_usage_percent")
        elif "node_memory_MemAvailable_bytes" in expression:
            value = self._pick("memory_usage_percent")
        elif "node_filesystem_avail_bytes" in expression:
            value = self._pick("disk_usage_percent")
        elif "node_network_receive_bytes_total" in expression:
            value = self._pick("network_receive_bps")
        elif "node_network_transmit_bytes_total" in expression:
            value = self._pick("network_transmit_bps")
        elif "container_memory_working_set_bytes" in expression:
            value = self._pick("memory_usage_bytes")
        elif "container_spec_memory_limit_bytes" in expression:
            value = self._pick("memory_limit_bytes")
        elif "up{" in expression:
            value = self._pick("up")
        else:
            value = None
        if value is None:
            return []
        return [PromSample(labels={"instance": "fake"}, value=float(value))]

    def _pick(self, key: str):
        pool = self.container if "container_" in (self.queries[-1] if self.queries else "") else self.host
        return pool.get(key)

    async def targets(self):
        if self.targets_error:
            raise TelemetryUnavailable(self.targets_error)
        return []

    async def ping(self):
        if self.targets_error:
            raise TelemetryUnavailable(self.targets_error)

    async def aclose(self):
        self.closed = True


HOST_GOOD = {
    "up": 1,
    "cpu_usage_percent": 23.456,
    "memory_usage_percent": 41.2,
    "disk_usage_percent": 55.0,
    "network_receive_bps": 1200.5,
    "network_transmit_bps": 800.25,
}


def _patch_prometheus(monkeypatch, fake: FakePromClient):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "prometheus_url", "http://prometheus.test:9090")
    monkeypatch.setattr(TelemetryService, "_resolve_client", lambda self: fake)


def _target_payload(**overrides):
    payload = {
        "name": "prod-web-01",
        "kind": "host",
        "environment": "production",
        "description": "Primary production web host",
        "owner": "Platform",
        "job": "node",
        "instance": "node-exporter:9100",
    }
    payload.update(overrides)
    return payload


def _create_target(client, auth, **overrides):
    response = client.post(f"{API}/telemetry/targets", json=_target_payload(**overrides), headers=auth)
    assert response.status_code == 201, response.text
    return response.json()


# ---- pure rules ---------------------------------------------------------------------


def test_host_status_rules_never_fabricate():
    cfg = get_settings()
    assert evaluate_host_target({}, cfg)[0] == TargetStatus.unknown
    assert evaluate_host_target({"up": 0}, cfg)[0] == TargetStatus.down
    assert evaluate_host_target({"up": 1}, cfg)[0] == TargetStatus.unknown
    healthy = evaluate_host_target(HOST_GOOD, cfg)
    assert healthy[0] == TargetStatus.healthy
    assert "up" not in healthy[2]
    hot = dict(HOST_GOOD, cpu_usage_percent=91.0)
    degraded = evaluate_host_target(hot, cfg)
    assert degraded[0] == TargetStatus.degraded
    assert "91.0%" in degraded[1]
    disk = evaluate_host_target(dict(HOST_GOOD, disk_usage_percent=95.0), cfg)
    assert disk[0] == TargetStatus.degraded and "disk" in disk[1]


def test_container_status_rules():
    cfg = get_settings()
    assert evaluate_container_target({"up": 0}, cfg)[0] == TargetStatus.unknown
    missing = evaluate_container_target({"up": 1, "cpu_usage_percent": 1.0}, cfg)
    assert missing[0] == TargetStatus.down
    ok = evaluate_container_target(
        {"up": 1, "cpu_usage_percent": 12.0, "memory_usage_bytes": 1024.0, "memory_usage_percent": 10.0}, cfg
    )
    assert ok[0] == TargetStatus.healthy
    assert "memory_limit_bytes" not in ok[2]
    hot = evaluate_container_target(
        {"up": 1, "cpu_usage_percent": 95.0, "memory_usage_bytes": 1024.0}, cfg
    )
    assert hot[0] == TargetStatus.degraded


def test_downsample_averages_into_buckets():
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    from app.schemas.telemetry import MetricPoint

    points = [MetricPoint(ts=base, value=float(i)) for i in range(100)]
    result = downsample(points, max_points=10)
    assert len(result) == 10
    assert result[0].value == pytest.approx(4.5)


# ---- Prometheus client (HTTP contract) -----------------------------------------------


def _mock_client(handler):
    return PrometheusClient("http://prom.test", timeout=0.5, transport=httpx.MockTransport(handler))


def test_prometheus_client_parses_vector_and_maps_errors():
    def handler(request: httpx.Request) -> httpx.Response:
        query = request.url.params.get("query", "")
        if query == "http_500":
            return httpx.Response(500, text="boom")
        if query == "bad_json":
            return httpx.Response(200, text="not json")
        if query == "err_status":
            return httpx.Response(200, json={"status": "error", "error": "bad query"})
        if query == "empty":
            return httpx.Response(200, json={"status": "success", "data": {"resultType": "vector", "result": []}})
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {"resultType": "vector", "result": [{"metric": {"instance": "a:9100"}, "value": [1, "42.5"]}]},
            },
        )

    async def run():
        client = _mock_client(handler)
        try:
            samples = await client.query("good")
            assert samples[0].value == 42.5 and samples[0].labels["instance"] == "a:9100"
            assert await client.query("empty") == []
            with pytest.raises(TelemetryUnavailable, match="HTTP 500"):
                await client.query("http_500")
            with pytest.raises(TelemetryUnavailable, match="invalid JSON"):
                await client.query("bad_json")
            with pytest.raises(TelemetryUnavailable, match="bad query"):
                await client.query("err_status")
        finally:
            await client.aclose()

    asyncio.run(run())


def test_prometheus_client_timeout_is_reported_as_telemetry_unavailable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    async def run():
        client = _mock_client(handler)
        try:
            with pytest.raises(TelemetryUnavailable, match="timed out after 0.5s"):
                await client.ping()
        finally:
            await client.aclose()

    asyncio.run(run())


def test_provider_escapes_label_values_and_computes_container_memory_percent():
    fake = FakePromClient(
        container={
            "up": 1,
            "cpu_usage_percent": 5.0,
            "memory_usage_bytes": 512 * 1024 * 1024,
            "memory_limit_bytes": 1024 * 1024 * 1024,
        }
    )

    async def run():
        provider = PrometheusTelemetryProvider(fake)
        result = await provider.collect_container('cad"visor', "cadvisor:8080", "sentinel-backend")
        assert result.metrics["memory_usage_percent"] == pytest.approx(50.0)
        assert any('job="cad\\"visor"' in query for query in fake.queries)

    asyncio.run(run())


# ---- target CRUD & validation -------------------------------------------------------


def test_target_registration_validation_and_crud(client, auth):
    target = _create_target(client, auth)
    assert target["status"] == "unknown"
    assert target["latest_metrics"] == {}
    assert target["last_collected_at"] is None

    duplicate = client.post(f"{API}/telemetry/targets", json=_target_payload(), headers=auth)
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "conflict"

    missing_container = client.post(
        f"{API}/telemetry/targets",
        json=_target_payload(name="backend-container", kind="container", instance="cadvisor:8080"),
        headers=auth,
    )
    assert missing_container.status_code == 422
    host_with_container = client.post(
        f"{API}/telemetry/targets",
        json=_target_payload(name="odd-host", container_name="web"),
        headers=auth,
    )
    assert host_with_container.status_code == 422
    bad_label = client.post(
        f"{API}/telemetry/targets",
        json=_target_payload(name="bad-label", instance="node exporter 9100; drop"),
        headers=auth,
    )
    assert bad_label.status_code == 422

    container = _create_target(
        client,
        auth,
        name="sentinel-backend",
        kind="container",
        instance="cadvisor:8080",
        job="cadvisor",
        container_name="sentinel-backend",
    )
    assert container["kind"] == "container" and container["container_name"] == "sentinel-backend"

    listing = client.get(f"{API}/telemetry/targets", headers=auth)
    assert listing.status_code == 200
    assert listing.json()["total"] == 2
    only_containers = client.get(f"{API}/telemetry/targets?kind=container", headers=auth).json()
    assert only_containers["total"] == 1

    patched = client.patch(
        f"{API}/telemetry/targets/{target['id']}", json={"owner": "SRE", "enabled": False}, headers=auth
    )
    assert patched.status_code == 200
    assert patched.json()["owner"] == "SRE" and patched.json()["enabled"] is False

    same_series = client.post(
        f"{API}/telemetry/targets",
        json=_target_payload(name="another-name", instance="node-exporter:9100"),
        headers=auth,
    )
    assert same_series.status_code == 409

    detail = client.get(f"{API}/telemetry/targets/{target['id']}", headers=auth)
    assert detail.status_code == 200
    assert detail.json()["name"] == "prod-web-01"

    removed = client.delete(f"{API}/telemetry/targets/{target['id']}", headers=auth)
    assert removed.status_code == 204
    assert client.get(f"{API}/telemetry/targets/{target['id']}", headers=auth).status_code == 404


# ---- collection ---------------------------------------------------------------------


def test_collect_stores_real_samples_and_derives_status(client, auth, db, monkeypatch):
    target = _create_target(client, auth)
    fake = FakePromClient(host=HOST_GOOD)
    _patch_prometheus(monkeypatch, fake)

    first = client.post(f"{API}/telemetry/collect", headers=auth)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["prometheus_reachable"] is True
    assert body["targets_checked"] == 1
    assert body["samples_written"] == 6

    detail = client.get(f"{API}/telemetry/targets/{target['id']}", headers=auth).json()
    assert detail["status"] == "healthy"
    assert detail["latest_metrics"]["cpu_usage_percent"] == pytest.approx(23.456)
    assert detail["last_collected_at"] is not None

    series = client.get(
        f"{API}/telemetry/targets/{target['id']}/metrics?metric=cpu_usage_percent&minutes=60", headers=auth
    ).json()
    assert series["unit"] == "%"
    assert len(series["points"]) == 1
    assert series["points"][0]["value"] == pytest.approx(23.456)

    # Threshold breach -> degraded
    fake.host = dict(HOST_GOOD, cpu_usage_percent=93.0)
    second = client.post(f"{API}/telemetry/collect", headers=auth).json()
    assert second["samples_written"] == 6
    detail = client.get(f"{API}/telemetry/targets/{target['id']}", headers=auth).json()
    assert detail["status"] == "degraded"
    assert "CPU 93.0%" in detail["last_status_message"]

    # Host down -> up=0, no samples written for the failed scrape
    fake.host = {"up": 0}
    third = client.post(f"{API}/telemetry/collect", headers=auth).json()
    assert third["samples_written"] == 0
    assert third["targets_unreachable"] == 1
    detail = client.get(f"{API}/telemetry/targets/{target['id']}", headers=auth).json()
    assert detail["status"] == "down"
    assert "up=0" in detail["last_status_message"]
    # The last real values are preserved, not overwritten with zeros.
    assert detail["latest_metrics"]["cpu_usage_percent"] == pytest.approx(93.0)


def test_collect_marks_targets_unknown_when_prometheus_unavailable(client, auth, monkeypatch):
    target = _create_target(client, auth)
    fake = FakePromClient(host=HOST_GOOD)
    _patch_prometheus(monkeypatch, fake)
    client.post(f"{API}/telemetry/collect", headers=auth)

    fake.targets_error = "connection failed"
    monkeypatch.setattr(fake, "ping", fake.ping)
    result = client.post(f"{API}/telemetry/collect", headers=auth).json()
    assert result["prometheus_reachable"] is False
    assert result["samples_written"] == 0
    assert any("Prometheus unavailable" in error for error in result["errors"])

    detail = client.get(f"{API}/telemetry/targets/{target['id']}", headers=auth).json()
    assert detail["status"] == "unknown"
    assert "Prometheus unavailable" in detail["last_status_message"]
    # Previous real sample is still visible; no fabricated value was written.
    assert detail["latest_metrics"]["cpu_usage_percent"] == pytest.approx(23.456)

    status = client.get(f"{API}/telemetry/status", headers=auth).json()
    assert status["prometheus_configured"] is True
    assert status["prometheus_reachable"] is False
    assert "connection failed" in status["prometheus_error"]


def test_collect_without_prometheus_url_reports_not_configured(client, auth, monkeypatch):
    target = _create_target(client, auth)
    cfg = get_settings()
    monkeypatch.setattr(cfg, "prometheus_url", "")
    monkeypatch.setattr(TelemetryService, "_resolve_client", lambda self: None)
    result = client.post(f"{API}/telemetry/collect", headers=auth).json()
    assert result["prometheus_reachable"] is False
    assert "not configured" in result["reason"]
    detail = client.get(f"{API}/telemetry/targets/{target['id']}", headers=auth).json()
    assert detail["status"] == "unknown"
    status = client.get(f"{API}/telemetry/status", headers=auth).json()
    assert status["prometheus_configured"] is False
    assert status["last_collection_summary"]["prometheus_reachable"] is False


def test_collection_can_be_disabled_and_rejects_out_of_range_interval(client, auth):
    low = client.patch(f"{API}/telemetry/settings", json={"interval_seconds": 1}, headers=auth)
    assert low.status_code == 422
    assert low.json()["error"]["code"] == "validation_error"
    ok = client.patch(f"{API}/telemetry/settings", json={"interval_seconds": 30, "enabled": False}, headers=auth)
    assert ok.status_code == 200
    assert ok.json()["interval_seconds"] == 30
    skipped = client.post(f"{API}/telemetry/collect", headers=auth)
    assert skipped.status_code == 200
    assert skipped.json()["skipped"] is True
    overview = client.get(f"{API}/telemetry/overview", headers=auth).json()
    assert overview["enabled"] is False
    assert overview["interval_seconds"] == 30


def test_overview_aggregates_latest_metrics(client, auth, monkeypatch):
    _create_target(client, auth)
    _create_target(client, auth, name="prod-db-02", instance="node-exporter-2:9100")
    fake = FakePromClient(host=HOST_GOOD)
    _patch_prometheus(monkeypatch, fake)
    client.post(f"{API}/telemetry/collect", headers=auth)
    overview = client.get(f"{API}/telemetry/overview", headers=auth).json()
    assert overview["targets"]["total"] == 2
    assert overview["targets"]["healthy"] == 2
    assert overview["averages"]["cpu_usage_percent"] == pytest.approx(23.46, abs=0.01)
    assert overview["network"]["receive_bps"] == pytest.approx(2401.0)
    assert overview["prometheus_reachable"] is True
    assert overview["firing_alerts"] == 0


def test_unknown_metric_and_invalid_minutes(client, auth):
    target = _create_target(client, auth)
    bad = client.get(f"{API}/telemetry/targets/{target['id']}/metrics?metric=nope", headers=auth)
    assert bad.status_code == 400
    short = client.get(f"{API}/telemetry/targets/{target['id']}/metrics?minutes=1", headers=auth)
    assert short.status_code == 422


# ---- service monitoring sources & real probes ---------------------------------------


def test_service_source_validation(client, auth):
    no_endpoint = client.post(
        f"{API}/services",
        json={"name": "probe-no-url", "monitoring_source": "http_probe"},
        headers=auth,
    )
    assert no_endpoint.status_code == 400

    prom_no_target = client.post(
        f"{API}/services",
        json={"name": "prom-no-target", "monitoring_source": "prometheus"},
        headers=auth,
    )
    assert prom_no_target.status_code == 400

    unknown_target = client.post(
        f"{API}/services",
        json={
            "name": "prom-bad-target",
            "monitoring_source": "prometheus",
            "telemetry_target_id": "00000000-0000-0000-0000-000000000001",
        },
        headers=auth,
    )
    assert unknown_target.status_code == 400

    target = _create_target(client, auth)
    none_with_target = client.post(
        f"{API}/services",
        json={"name": "none-with-target", "monitoring_source": "none", "telemetry_target_id": target["id"]},
        headers=auth,
    )
    assert none_with_target.status_code == 400

    default_probe = create_service(
        client, auth, name="orders-http", monitoring_source=None, endpoint_url="https://orders.example/health"
    )
    assert default_probe["monitoring_source"] == "http_probe"

    linked = create_service(
        client,
        auth,
        name="orders-host",
        monitoring_source="prometheus",
        telemetry_target_id=target["id"],
    )
    assert linked["monitoring_source"] == "prometheus"
    assert linked["telemetry_target_id"] == target["id"]
    assert linked["telemetry_target_name"] == "prod-web-01"

    # Switching a linked service back to HTTP probe without an endpoint is rejected.
    bad_patch = client.patch(
        f"{API}/services/{linked['id']}",
        json={"monitoring_source": "http_probe", "endpoint_url": None},
        headers=auth,
    )
    assert bad_patch.status_code == 400


def test_http_probe_results_are_classified():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/ok":
            return httpx.Response(200)
        if path == "/redirect":
            return httpx.Response(302, headers={"Location": "/ok"})
        if path == "/missing":
            return httpx.Response(404)
        if path == "/broken":
            return httpx.Response(503)
        raise httpx.ConnectError("connection refused", request=request)

    async def run():
        transport = httpx.MockTransport(handler)
        ok = await probe_http("http://svc.test/ok", transport=transport)
        assert ok.status == ServiceStatus.healthy and ok.message.startswith("HTTP 200")
        redirect = await probe_http("http://svc.test/redirect", transport=transport)
        assert redirect.status == ServiceStatus.healthy
        missing = await probe_http("http://svc.test/missing", transport=transport)
        assert missing.status == ServiceStatus.degraded and "HTTP 404" in missing.message
        broken = await probe_http("http://svc.test/broken", transport=transport)
        assert broken.status == ServiceStatus.down and "HTTP 503" in broken.message
        refused = await probe_http("http://svc.test/none", transport=transport)
        assert refused.status == ServiceStatus.down and "connection refused" in refused.message

    asyncio.run(run())


def test_http_probe_service_check_creates_and_resolves_telemetry_alerts(client, auth, monkeypatch):
    service = create_service(
        client,
        auth,
        name="checkout-http",
        monitoring_source="http_probe",
        endpoint_url="http://checkout.internal/health",
        tier="critical",
    )
    state = {"status": ServiceStatus.down, "message": "Probe failed: connection refused"}

    async def fake_probe(url, *, timeout=5.0, slow_ms=1500, transport=None):
        from app.integrations.probes import ProbeResult

        return ProbeResult(status=state["status"], response_time_ms=42, message=state["message"])

    monkeypatch.setattr("app.services.telemetry_service.probe_http", fake_probe)

    first = client.post(f"{API}/services/{service['id']}/check", headers=auth)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["status_changed"] is True
    assert body["alerts_created"] == 1
    assert body["incidents_created"] == 1
    assert body["check"]["status"] == "down"
    assert body["check"]["source"] == "http_probe"
    assert body["check"]["response_time_ms"] == 42

    detail = client.get(f"{API}/services/{service['id']}", headers=auth).json()
    assert detail["status"] == "down"

    alerts = client.get(f"{API}/alerts?source=telemetry", headers=auth).json()
    assert alerts["total"] == 1
    alert = alerts["items"][0]
    assert alert["rule"] == "service_down"
    assert alert["source"] == "telemetry"
    assert alert["service_id"] == service["id"]
    assert "SENTINEL HTTP health probe" in alert["description"]
    assert "Demo monitoring simulator" not in alert["description"]

    sim_alerts = client.get(f"{API}/alerts?source=monitoring_simulator", headers=auth).json()
    assert sim_alerts["total"] == 0

    state.update(status=ServiceStatus.healthy, message="HTTP 200 in 42 ms")
    second = client.post(f"{API}/services/{service['id']}/check", headers=auth).json()
    assert second["check"]["status"] == "healthy"
    assert second["alerts_resolved"] == 1
    open_alerts = client.get(f"{API}/alerts?status=open&source=telemetry", headers=auth).json()
    assert open_alerts["total"] == 0
    resolved = client.get(f"{API}/alerts?status=resolved&source=telemetry", headers=auth).json()
    assert "SENTINEL HTTP health probe" in resolved["items"][0]["resolution_note"]


def test_service_without_source_cannot_be_checked_manually(client, auth):
    service = create_service(client, auth, name="unmonitored", monitoring_source="none")
    response = client.post(f"{API}/services/{service['id']}/check", headers=auth)
    assert response.status_code == 400
    assert "no real telemetry source" in response.json()["error"]["message"]


def test_prometheus_linked_service_follows_target_status(client, auth, monkeypatch):
    target = _create_target(client, auth)
    service = create_service(
        client,
        auth,
        name="payments-host",
        monitoring_source="prometheus",
        telemetry_target_id=target["id"],
        tier="critical",
    )
    fake = FakePromClient(host=HOST_GOOD)
    _patch_prometheus(monkeypatch, fake)

    first = client.post(f"{API}/telemetry/collect", headers=auth).json()
    assert first["services_checked"] == 1
    assert first["alerts_created"] == 0
    detail = client.get(f"{API}/services/{service['id']}", headers=auth).json()
    assert detail["status"] == "healthy"
    assert detail["checks"][0]["source"] == "prometheus"
    assert detail["checks"][0]["response_time_ms"] is None
    assert "prod-web-01" in detail["checks"][0]["message"]

    fake.host = {"up": 0}
    second = client.post(f"{API}/telemetry/collect", headers=auth).json()
    assert second["alerts_created"] == 1
    detail = client.get(f"{API}/services/{service['id']}", headers=auth).json()
    assert detail["status"] == "down"

    # Unreachable Prometheus -> unknown, alert is neither duplicated nor auto-resolved.
    fake.targets_error = "timed out after 5s"
    third = client.post(f"{API}/telemetry/collect", headers=auth).json()
    assert third["status_changes"] == 1
    detail = client.get(f"{API}/services/{service['id']}", headers=auth).json()
    assert detail["status"] == "unknown"
    assert detail["checks"][0]["message"].startswith("Prometheus target 'prod-web-01'")
    open_alerts = client.get(f"{API}/alerts?status=open&source=telemetry", headers=auth).json()
    assert open_alerts["total"] == 1

    # Recovered -> resolves the alert
    fake.host = HOST_GOOD
    fake.targets_error = None
    fourth = client.post(f"{API}/telemetry/collect", headers=auth).json()
    assert fourth["status_changes"] == 1
    assert fourth["alerts_resolved"] == 1
    detail = client.get(f"{API}/services/{service['id']}", headers=auth).json()
    assert detail["status"] == "healthy"


def test_deleting_target_unlinks_service(client, auth):
    target = _create_target(client, auth)
    service = create_service(
        client,
        auth,
        name="reports-host",
        monitoring_source="prometheus",
        telemetry_target_id=target["id"],
    )
    assert client.delete(f"{API}/telemetry/targets/{target['id']}", headers=auth).status_code == 204
    detail = client.get(f"{API}/services/{service['id']}", headers=auth).json()
    assert detail["telemetry_target_id"] is None
    assert detail["monitoring_source"] == "prometheus"


# ---- Alertmanager webhook -----------------------------------------------------------


def _webhook_alert(status="firing", alertname="HostDown", fingerprint="fp-1"):
    return {
        "status": status,
        "labels": {
            "alertname": alertname,
            "severity": "critical",
            "job": "node",
            "instance": "node-exporter:9100",
        },
        "annotations": {"summary": f"{alertname} on node-exporter:9100", "description": "scrape failed"},
        "startsAt": "2026-12-23T18:00:00Z",
        "fingerprint": fingerprint,
    }


def test_alertmanager_webhook_auth_and_upsert(client, auth, monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "alertmanager_webhook_token", "")
    not_configured = client.post(
        f"{API}/integrations/alertmanager/webhook",
        json={"receiver": "sentinel", "status": "firing", "alerts": [_webhook_alert()]},
    )
    assert not_configured.status_code == 503

    monkeypatch.setattr(cfg, "alertmanager_webhook_token", "test-webhook-token")
    payload = {"receiver": "sentinel", "status": "firing", "alerts": [_webhook_alert()]}
    no_token = client.post(f"{API}/integrations/alertmanager/webhook", json=payload)
    assert no_token.status_code == 401
    wrong = client.post(
        f"{API}/integrations/alertmanager/webhook",
        json=payload,
        headers={"Authorization": "Bearer wrong"},
    )
    assert wrong.status_code == 401

    target = _create_target(client, auth)
    headers = {"Authorization": "Bearer test-webhook-token"}
    created = client.post(f"{API}/integrations/alertmanager/webhook", json=payload, headers=headers)
    assert created.status_code == 200, created.text
    assert created.json() == {"received": 1, "created": 1, "updated": 0, "resolved": 0, "ignored": 0}

    again = client.post(f"{API}/integrations/alertmanager/webhook", json=payload, headers=headers).json()
    assert again["created"] == 0 and again["updated"] == 1

    alerts = client.get(f"{API}/alerts?source=alertmanager", headers=auth).json()
    assert alerts["total"] == 1
    alert = alerts["items"][0]
    assert alert["rule"] == "host_down"
    assert alert["severity"] == "critical"
    assert alert["source"] == "alertmanager"
    assert alert["target_id"] == target["id"]
    assert alert["target_name"] == "prod-web-01"

    resolved_payload = {"receiver": "sentinel", "status": "resolved", "alerts": [_webhook_alert(status="resolved")]}
    resolved = client.post(
        f"{API}/integrations/alertmanager/webhook", json=resolved_payload, headers=headers
    ).json()
    assert resolved["resolved"] == 1
    open_alerts = client.get(f"{API}/alerts?status=open&source=alertmanager", headers=auth).json()
    assert open_alerts["total"] == 0
    resolved_alerts = client.get(f"{API}/alerts?status=resolved&source=alertmanager", headers=auth).json()
    assert "Alertmanager" in resolved_alerts["items"][0]["resolution_note"]

    # Unknown alert names map to the generic prometheus_rule; resolved without an open alert is ignored.
    custom = {"receiver": "sentinel", "status": "firing", "alerts": [_webhook_alert(alertname="DiskInodePressure", fingerprint="fp-2")]}
    client.post(f"{API}/integrations/alertmanager/webhook", json=custom, headers=headers)
    custom_alerts = client.get(f"{API}/alerts?source=alertmanager&status=open", headers=auth).json()
    assert custom_alerts["total"] == 1
    assert custom_alerts["items"][0]["rule"] == "prometheus_rule"

    orphan = {
        "receiver": "sentinel",
        "status": "resolved",
        "alerts": [_webhook_alert(status="resolved", fingerprint="fp-unknown")],
    }
    orphan_result = client.post(
        f"{API}/integrations/alertmanager/webhook", json=orphan, headers=headers
    ).json()
    assert orphan_result["ignored"] == 1


def test_webhook_rejects_invalid_payload(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "alertmanager_webhook_token", "test-webhook-token")
    response = client.post(
        f"{API}/integrations/alertmanager/webhook",
        json={"alerts": [{"status": "exploded", "labels": {}}]},
        headers={"Authorization": "Bearer test-webhook-token"},
    )
    assert response.status_code == 422


def test_infrastructure_overview_reports_real_sources(client, auth):
    overview = client.get(f"{API}/infrastructure/overview", headers=auth).json()
    sources = {source["key"]: source for source in overview["sources"]}
    assert sources["prometheus"]["status"] == "not_configured"
    assert "No Prometheus server is connected" in sources["prometheus"]["detail"]
    assert sources["sentinel_collector"]["simulated"] is False
    assert sources["prometheus"]["simulated"] is False
    assert sources["demo_simulator"]["simulated"] is True
    assert sources["loki"]["status"] == "planned"


def test_http_clients_ignore_malformed_environment_proxies(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://[::1]:1]")
    monkeypatch.setenv("HTTPS_PROXY", "http://[::1]:1]")
    client = PrometheusClient("http://127.0.0.1:9090")
    asyncio.run(client.aclose())
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text="ok"))
    result = asyncio.run(probe_http("http://example.test/health", transport=transport))
    assert result.status == ServiceStatus.healthy
