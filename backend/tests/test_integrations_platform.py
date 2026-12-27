"""Milestone 12 tests: integration framework, connectors, webhooks, notifications, ticketing and MCP."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import subprocess
import time
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.core.security import hash_password
from app.core.tenancy import DEFAULT_ORGANIZATION_ID
from app.integrations.connectors.cloud import parse_ec2_instances, rs256_sign, sigv4_headers
from app.integrations.connectors.infrastructure import parse_prometheus_metrics
from app.integrations.events.signatures import (
    compute_signature,
    verify_generic_signature,
    verify_github_signature,
    verify_shared_token,
)
from app.integrations.framework.errors import (
    ConnectorAuthError,
    ConnectorRateLimited,
    ConnectorTimeout,
    IntegrationConfigError,
    WebhookSignatureError,
)
from app.integrations.framework.http import ConnectorHttpClient, TokenBucket, rate_limiters
from app.integrations.framework.registry import registry
from app.integrations.platform import service as integration_service_module
from app.integrations.platform.service import validate_connection_values
from app.models.enums import AlertSeverity, IncidentStatus
from app.models.incident import Incident
from app.models.user import User

API = "/api/v1"


# ---------------------------------------------------------------------- helpers
def _user(db, email: str, role: str) -> User:
    user = User(
        email=email,
        full_name=f"Test {role.title()}",
        hashed_password=hash_password("TestPass123!"),
        role=role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _login(client, email: str) -> dict:
    response = client.post(f"{API}/auth/login", json={"email": email, "password": "TestPass123!"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _incident(db, service: dict, title: str = "Checkout latency spike") -> Incident:
    incident = Incident(
        organization_id=DEFAULT_ORGANIZATION_ID,
        service_id=uuid.UUID(service["id"]),
        title=title,
        summary="p95 latency crossed the SLO after a deployment",
        severity=AlertSeverity.high,
        status=IncidentStatus.open,
    )
    db.add(incident)
    db.commit()
    db.refresh(incident)
    return incident


def _use_transport(monkeypatch, handler, *, overrides: dict | None = None) -> None:
    monkeypatch.setattr(integration_service_module, "DEFAULT_TRANSPORT", httpx.MockTransport(handler))
    monkeypatch.setattr(
        integration_service_module,
        "DEFAULT_OVERRIDES",
        overrides if overrides is not None else {"retry_base_delay": 0.001, "max_retries": 2},
    )


def _create_connection(client, auth, **payload):
    response = client.post(f"{API}/integrations/connections", json=payload, headers=auth)
    assert response.status_code == 201, response.text
    return response.json()


def _signed_headers(secret: str, body: bytes, event: str = "deployment.succeeded", delivery: str | None = None, timestamp: int | None = None) -> dict:
    ts = str(int(timestamp if timestamp is not None else time.time()))
    return {
        "Content-Type": "application/json",
        "X-Sentinel-Timestamp": ts,
        "X-Sentinel-Signature": compute_signature(secret, ts, body),
        "X-Sentinel-Event": event,
        "X-Sentinel-Delivery": delivery or str(uuid.uuid4()),
    }


# ---------------------------------------------------------------------- framework unit tests


def test_configuration_validation_is_typed_and_rejects_unknown_fields():
    definition = registry.definition("grafana")
    with pytest.raises(IntegrationConfigError) as missing:
        validate_connection_values(definition, {}, {})
    assert missing.value.field == "url"
    with pytest.raises(IntegrationConfigError) as missing_token:
        validate_connection_values(definition, {"url": "https://grafana.internal"}, {})
    assert missing_token.value.field == "api_token"
    with pytest.raises(IntegrationConfigError) as bad_url:
        validate_connection_values(definition, {"url": "ftp://grafana.internal"}, {"api_token": "x"})
    assert bad_url.value.field == "url"
    with pytest.raises(IntegrationConfigError) as unknown:
        validate_connection_values(definition, {"url": "https://grafana.internal", "token": "x"}, {"api_token": "x"})
    assert unknown.value.field == "token"
    with pytest.raises(IntegrationConfigError) as unknown_secret:
        validate_connection_values(definition, {"url": "https://grafana.internal"}, {"not_a_field": "x"})
    assert unknown_secret.value.field == "not_a_field"
    clean_config, clean_secrets = validate_connection_values(definition, {"url": "https://grafana.internal"}, {"api_token": "s3cret-token"})
    assert clean_config == {"url": "https://grafana.internal"}
    assert clean_secrets == {"api_token": "s3cret-token"}
    _, prometheus_secrets = validate_connection_values(registry.definition("prometheus"), {}, {"bearer_token": "tok"})
    assert prometheus_secrets == {"bearer_token": "tok"}
    kubernetes = registry.definition("kubernetes")
    with pytest.raises(IntegrationConfigError):
        validate_connection_values(kubernetes, {"api_url": "https://k8s:6443", "verify_tls": "not-bool", "bogus": 1}, {"token": "t"})


def test_token_bucket_rate_limits_and_recovers():
    now = [100.0]
    bucket = TokenBucket(rate=2.0, burst=2, clock=lambda: now[0])
    assert bucket.reserve() == 0.0
    assert bucket.reserve() == 0.0
    wait = bucket.reserve()
    assert wait == pytest.approx(0.5, abs=0.01)
    now[0] += 1.0
    assert bucket.reserve() == 0.0


def test_http_client_retries_transient_failures_and_maps_auth_errors():
    calls: list[int] = []
    sleeps: list[float] = []

    def flaky(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(503, json={"error": "busy"})
        return httpx.Response(200, json={"ok": True})

    async def record_sleep(delay: float) -> None:
        sleeps.append(delay)

    async def run():
        client = ConnectorHttpClient(
            bucket_key=f"retry:{uuid.uuid4()}",
            transport=httpx.MockTransport(flaky),
            max_retries=3,
            base_delay=0.5,
            sleep=record_sleep,
        )
        return await client.request_json("GET", "https://example.test/health")

    assert asyncio.run(run()) == {"ok": True}
    assert len(calls) == 3
    assert sleeps == [0.5, 1.0]

    def rate_limited(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "2"}, json={})

    sleeps.clear()

    async def rate_limited_call():
        client = ConnectorHttpClient(
            bucket_key=f"retry:{uuid.uuid4()}",
            transport=httpx.MockTransport(rate_limited),
            max_retries=1,
            base_delay=0.1,
            sleep=record_sleep,
        )
        await client.request("GET", "https://example.test/limited")

    with pytest.raises(ConnectorRateLimited) as limited:
        asyncio.run(rate_limited_call())
    assert limited.value.retryable is True
    assert sleeps == [2.0]

    def unauthorized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "bad token"})

    sleeps.clear()

    async def auth_call():
        client = ConnectorHttpClient(bucket_key=f"auth:{uuid.uuid4()}", transport=httpx.MockTransport(unauthorized), max_retries=3, sleep=record_sleep)
        await client.request("GET", "https://example.test/private")

    with pytest.raises(ConnectorAuthError):
        asyncio.run(auth_call())
    assert sleeps == []

    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timeout")

    sleeps.clear()

    async def timeout_call():
        client = ConnectorHttpClient(bucket_key=f"timeout:{uuid.uuid4()}", transport=httpx.MockTransport(unreachable), max_retries=2, base_delay=0.01, sleep=record_sleep)
        await client.request("GET", "https://example.test/slow")

    with pytest.raises(ConnectorTimeout) as timed_out:
        asyncio.run(timeout_call())
    assert timed_out.value.retryable is True
    assert len(sleeps) == 2


def test_webhook_signature_verification_and_replay_window():
    body = b'{"id": 1, "action": "opened"}'
    now = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
    timestamp = str(int(now.timestamp()))
    signature = compute_signature("top-secret", timestamp, body)
    assert verify_generic_signature("top-secret", timestamp, signature, body, now=now) == now
    with pytest.raises(WebhookSignatureError) as invalid:
        verify_generic_signature("wrong-secret", timestamp, signature, body, now=now)
    assert invalid.value.reason == "invalid_signature"
    with pytest.raises(WebhookSignatureError) as stale:
        verify_generic_signature("top-secret", timestamp, signature, body, now=now + timedelta(minutes=10))
    assert stale.value.reason == "timestamp_outside_window"
    with pytest.raises(WebhookSignatureError) as missing:
        verify_generic_signature("top-secret", None, signature, body, now=now)
    assert missing.value.reason == "missing_timestamp"
    assert compute_signature("top-secret", timestamp, body).startswith("sha256=")

    github_sig = "sha256=" + hmac.new(b"github-secret", body, hashlib.sha256).hexdigest()
    verify_github_signature("github-secret", github_sig, body)
    with pytest.raises(WebhookSignatureError):
        verify_github_signature("github-secret", "sha256=" + "0" * 64, body)
    verify_shared_token("gitlab-secret", "gitlab-secret")
    with pytest.raises(WebhookSignatureError):
        verify_shared_token("gitlab-secret", "other")


def test_sigv4_matches_aws_published_test_vector():
    headers = sigv4_headers(
        method="GET",
        url="https://iam.amazonaws.com/?Action=ListUsers&Version=2010-05-08",
        region="us-east-1",
        service="iam",
        access_key="AKIDEXAMPLE",
        secret_key="wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY",
        headers={"content-type": "application/x-www-form-urlencoded; charset=utf-8", "host": "iam.amazonaws.com"},
        now=datetime(2015, 8, 30, 12, 36, 0, tzinfo=timezone.utc),
    )
    expected = (
        "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/iam/aws4_request, "
        "SignedHeaders=content-type;host;x-amz-date, "
        "Signature=5d672d79c15b13162d9279b0855cfba6789a8edb4c82c400e06b5924a6f2b5d7"
    )
    assert headers["Authorization"] == expected


def test_rs256_signing_verifies_with_openssl(tmp_path):
    key_file = tmp_path / "key.pem"
    pub_file = tmp_path / "pub.pem"
    subprocess.run(["openssl", "genrsa", "-out", str(key_file), "2048"], check=True, capture_output=True)
    message = b"header.claims"
    signature = rs256_sign(key_file.read_text(), message)
    msg_file = tmp_path / "msg.txt"
    sig_file = tmp_path / "sig.bin"
    msg_file.write_bytes(message)
    sig_file.write_bytes(signature)
    subprocess.run(["openssl", "rsa", "-in", str(key_file), "-pubout", "-out", str(pub_file)], check=True, capture_output=True)
    result = subprocess.run(["openssl", "dgst", "-sha256", "-verify", str(pub_file), "-signature", str(sig_file), str(msg_file)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    tampered = tmp_path / "tampered.txt"
    tampered.write_bytes(b"header.claims2")
    rejected = subprocess.run(["openssl", "dgst", "-sha256", "-verify", str(pub_file), "-signature", str(sig_file), str(tampered)], capture_output=True, text=True)
    assert rejected.returncode != 0


def test_cloud_and_host_parsers():
    ec2_xml = """<DescribeInstancesResponse xmlns="http://ec2.amazonaws.com/doc/2016-11-15/">
      <reservationSet><item><instancesSet><item>
        <instanceId>i-0123456789abcdef0</instanceId><instanceType>t3.large</instanceType>
        <instanceState><name>running</name></instanceState>
        <vpcId>vpc-1</vpcId><subnetId>subnet-1</subnetId>
        <groupSet><item><groupId>sg-1</groupId></item></groupSet>
        <tagSet><item><key>Name</key><value>checkout-01</value></item><item><key>env</key><value>prod</value></item></tagSet>
      </item></instancesSet></item></reservationSet>
    </DescribeInstancesResponse>"""
    resources = parse_ec2_instances(ec2_xml, "eu-west-1")
    assert len(resources) == 1
    assert resources[0]["external_id"] == "i-0123456789abcdef0"
    assert resources[0]["name"] == "checkout-01"
    assert resources[0]["dependencies"] == ["vpc-1", "subnet-1", "sg-1"]
    assert resources[0]["labels"]["env"] == "prod"
    metrics = parse_prometheus_metrics("# HELP x\nnode_memory_MemTotal_bytes 1000\nnode_load1 0.5\nbad line")
    assert metrics == {"node_memory_MemTotal_bytes": 1000.0, "node_load1": 0.5}


# ---------------------------------------------------------------------- API integration tests

SLACK_WEBHOOK_FIXTURE = "https://hooks.example.test/services/T00000000/B00000000/FIXTURETOKEN"
WEBHOOK_SIGNING_KEY_FIXTURE = "fixture-signing-key"


def test_api_auth_permissions_and_secret_boundaries(client, db):
    viewer = _user(db, "m12-viewer@example.com", "viewer")
    operator = _user(db, "m12-operator@example.com", "operations_engineer")
    lead = _user(db, "m12-lead@example.com", "sre_lead")
    viewer_auth = _login(client, viewer.email)
    operator_auth = _login(client, operator.email)
    lead_auth = _login(client, lead.email)

    assert client.get(f"{API}/integrations/catalog").status_code == 401
    catalog = client.get(f"{API}/integrations/catalog", headers=viewer_auth)
    assert catalog.status_code == 200
    assert any(entry["key"] == "prometheus" for entry in catalog.json()["connectors"])
    assert client.get(f"{API}/integrations/overview", headers=viewer_auth).status_code == 200

    payload = {"connector_key": "prometheus", "name": "Prod Prometheus", "config": {"url": "https://prom.example.com"}}
    denied = client.post(f"{API}/integrations/connections", json=payload, headers=viewer_auth)
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "forbidden"

    bad = client.post(f"{API}/integrations/connections", json={**payload, "unexpected": True}, headers=operator_auth)
    assert bad.status_code == 422

    created = _create_connection(client, operator_auth, **payload)
    assert all(not meta["configured"] for meta in created["secrets"].values())
    assert created["config"]["url"] == "https://prom.example.com"
    listing = client.get(f"{API}/integrations/connections", headers=operator_auth)
    assert listing.status_code == 200
    assert any(row["id"] == created["id"] for row in listing.json()["connections"])

    slack_payload = {"connector_key": "slack", "name": "Slack Ops", "secrets": {"webhook_url": SLACK_WEBHOOK_FIXTURE}}
    no_secrets = client.post(f"{API}/integrations/connections", json=slack_payload, headers=operator_auth)
    assert no_secrets.status_code == 403
    assert no_secrets.json()["error"]["code"] == "forbidden"

    slack = _create_connection(client, lead_auth, **slack_payload)
    assert "webhook_url" in slack["secrets"]
    assert slack["secrets"]["webhook_url"]["configured"] is True
    assert all(not meta["configured"] for key, meta in slack["secrets"].items() if key != "webhook_url")
    assert "FIXTURETOKEN" not in json.dumps(slack)
    detail = client.get(f"{API}/integrations/connections/{slack['id']}", headers=lead_auth)
    assert detail.status_code == 200
    assert "FIXTURETOKEN" not in detail.text

    viewer_write = client.patch(f"{API}/integrations/connections/{slack['id']}", json={"name": "Renamed"}, headers=viewer_auth)
    assert viewer_write.status_code == 403

    missing = client.get(f"{API}/integrations/connections/{uuid.uuid4()}", headers=lead_auth)
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


def test_api_health_retries_rate_limits_and_malformed_responses(client, db, monkeypatch):
    lead = _user(db, "m12-health@example.com", "sre_lead")
    auth = _login(client, lead.email)
    rate_limiters.reset()
    connection = _create_connection(
        client, auth, connector_key="prometheus", name="Prom API", config={"url": "https://prom.example.com"}
    )

    calls = {"query": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/-/healthy":
            return httpx.Response(200, text="Prometheus is Healthy.")
        calls["query"] += 1
        if calls["query"] <= 2:
            return httpx.Response(503, text="unavailable")
        return httpx.Response(200, json={"status": "success", "data": {"result": [{"value": [0, "1"]}]}})

    _use_transport(monkeypatch, handler, overrides={"retry_base_delay": 0.001, "max_retries": 2})
    test_result = client.post(f"{API}/integrations/connections/{connection['id']}/test", headers=auth)
    assert test_result.status_code == 200, test_result.text
    assert test_result.json()["test"]["status"] == "healthy"

    health = client.post(f"{API}/integrations/connections/{connection['id']}/health", headers=auth)
    assert health.status_code == 200, health.text
    body = health.json()["health"]
    assert body["status"] == "healthy"
    assert body["details"]["up_targets"] == 1
    assert calls["query"] == 3

    history = client.get(f"{API}/integrations/connections/{connection['id']}/health", headers=auth)
    assert history.status_code == 200
    assert len(history.json()["checks"]) >= 2

    def malformed(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>not json</html>", headers={"content-type": "text/html"})

    _use_transport(monkeypatch, malformed)
    bad = client.post(f"{API}/integrations/connections/{connection['id']}/health", headers=auth)
    assert bad.status_code == 200, bad.text
    assert bad.json()["health"]["status"] == "unhealthy"

    rate_limiters.reset()
    attempts = {"n": 0}

    def limited(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        return httpx.Response(429, headers={"Retry-After": "0"}, text="slow down")

    _use_transport(monkeypatch, limited, overrides={"retry_base_delay": 0.001, "max_retries": 2})
    throttled = client.post(f"{API}/integrations/connections/{connection['id']}/test", headers=auth)
    assert throttled.status_code == 200, throttled.text
    result = throttled.json()["test"]
    assert result["status"] == "unhealthy"
    assert result["details"]["code"] == "connector_rate_limited"
    assert attempts["n"] == 3

    audit = client.get(f"{API}/integrations/connections/{connection['id']}/audit", headers=auth)
    assert audit.status_code == 200
    assert len(audit.json()["entries"]) >= 3


def test_api_inbound_webhook_signature_replay_and_idempotency(client, db):
    lead = _user(db, "m12-webhook@example.com", "sre_lead")
    auth = _login(client, lead.email)
    connection = _create_connection(
        client,
        auth,
        connector_key="webhook",
        name="Deploy webhook",
        config={"url": "https://events.example.com/sentinel"},
        secrets={"signing_secret": WEBHOOK_SIGNING_KEY_FIXTURE},
    )

    body = json.dumps({"action": "completed", "deployment": {"id": "dep-1", "status": "success"}}).encode()
    headers = _signed_headers(WEBHOOK_SIGNING_KEY_FIXTURE, body, event="deployment.succeeded", delivery="delivery-1")
    first = client.post(f"{API}/integrations/webhooks/{connection['id']}", content=body, headers=headers)
    assert first.status_code == 202, first.text
    first_body = first.json()
    assert first_body["accepted"] is True
    assert first_body["duplicate"] is False
    assert first_body["status"] == "processed"

    duplicate = client.post(f"{API}/integrations/webhooks/{connection['id']}", content=body, headers=headers)
    assert duplicate.status_code == 202, duplicate.text
    assert duplicate.json()["duplicate"] is True
    assert duplicate.json()["event_id"] == first_body["event_id"]

    bad_sig = dict(headers)
    bad_sig["X-Sentinel-Signature"] = "sha256=" + "0" * 64
    rejected = client.post(f"{API}/integrations/webhooks/{connection['id']}", content=body, headers=bad_sig)
    assert rejected.status_code == 401
    assert "Webhook rejected" in rejected.json()["error"]["message"]

    stale = _signed_headers(WEBHOOK_SIGNING_KEY_FIXTURE, body, event="deployment.succeeded", timestamp=int(time.time()) - 3600)
    stale_response = client.post(f"{API}/integrations/webhooks/{connection['id']}", content=body, headers=stale)
    assert stale_response.status_code == 401

    replay = client.post(f"{API}/integrations/events/{first_body['event_id']}/replay", headers=auth)
    assert replay.status_code == 400
    assert "Processed events cannot be replayed" in replay.json()["error"]["message"]

    malformed = b"{not json"
    malformed_headers = _signed_headers(WEBHOOK_SIGNING_KEY_FIXTURE, malformed, event="deployment.failed", delivery="delivery-2")
    malformed_response = client.post(f"{API}/integrations/webhooks/{connection['id']}", content=malformed, headers=malformed_headers)
    assert malformed_response.status_code == 400
    dead = client.get(f"{API}/integrations/events", params={"integration_id": connection["id"], "status": "dead_letter"}, headers=auth)
    assert dead.status_code == 200
    dead_events = dead.json()["events"]
    assert len(dead_events) == 1
    exhausted = client.post(f"{API}/integrations/events/{dead_events[0]['id']}/replay", headers=auth)
    assert exhausted.status_code == 400

    events = client.get(f"{API}/integrations/events", headers=auth)
    assert events.status_code == 200
    assert len(events.json()["events"]) == 2

    audit = client.get(f"{API}/integrations/connections/{connection['id']}/audit", headers=auth)
    assert audit.status_code == 200
    assert any(entry["event_type"] == "webhook.rejected" for entry in audit.json()["entries"])


def test_api_notification_idempotency_and_delivery_tracking(client, db, monkeypatch):
    lead = _user(db, "m12-notify@example.com", "sre_lead")
    auth = _login(client, lead.email)
    rate_limiters.reset()
    connection = _create_connection(
        client, auth, connector_key="slack", name="Slack Ops", secrets={"webhook_url": SLACK_WEBHOOK_FIXTURE}
    )

    sent = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        sent["count"] += 1
        return httpx.Response(200, text="ok")

    _use_transport(monkeypatch, handler)
    payload = {
        "connection_id": connection["id"],
        "topic": "incident",
        "title": "Checkout is degraded",
        "text": "p95 latency crossed the SLO",
        "severity": "high",
        "idempotency_key": "m12-idem-1",
    }
    first = client.post(f"{API}/integrations/notifications", json=payload, headers=auth)
    assert first.status_code == 201, first.text
    first_delivery = first.json()
    assert first_delivery["status"] == "delivered"
    assert sent["count"] == 1

    second = client.post(f"{API}/integrations/notifications", json=payload, headers=auth)
    assert second.status_code == 201, second.text
    assert second.json()["id"] == first_delivery["id"]
    assert sent["count"] == 1

    deliveries = client.get(f"{API}/integrations/deliveries", params={"integration_id": connection["id"]}, headers=auth)
    assert deliveries.status_code == 200
    rows = deliveries.json()["deliveries"]
    assert len(rows) == 1
    assert rows[0]["status"] == "delivered"
    assert rows[0]["attempts"] == 1


def test_api_mcp_permissions_policy_and_approval_flow(client, db, monkeypatch):
    viewer = _user(db, "m12-mcp-viewer@example.com", "viewer")
    operator = _user(db, "m12-mcp-operator@example.com", "operations_engineer")
    lead = _user(db, "m12-mcp-lead@example.com", "sre_lead")
    admin = _user(db, "m12-mcp-admin@example.com", "org_admin")
    viewer_auth = _login(client, viewer.email)
    operator_auth = _login(client, operator.email)
    lead_auth = _login(client, lead.email)
    admin_auth = _login(client, admin.email)

    tools = client.get(f"{API}/integrations/mcp/tools", headers=viewer_auth)
    assert tools.status_code == 200
    listed = {tool["name"]: tool for tool in tools.json()["tools"]}
    assert "sentinel.list_services" in listed
    assert listed["sentinel.send_notification"]["tier"] == "action"
    assert listed["sentinel.send_notification"]["enabled"] is False

    observation = client.post(f"{API}/integrations/mcp/tools/sentinel.list_services/call", json={"arguments": {}}, headers=operator_auth)
    assert observation.status_code == 200, observation.text
    assert observation.json()["status"] == "completed"

    unknown_arg = client.post(
        f"{API}/integrations/mcp/tools/sentinel.list_services/call", json={"arguments": {"bogus": 1}}, headers=operator_auth
    )
    assert unknown_arg.status_code == 400

    connection = _create_connection(
        client, lead_auth, connector_key="slack", name="Slack MCP", secrets={"webhook_url": SLACK_WEBHOOK_FIXTURE}
    )
    args = {"connection_id": connection["id"], "topic": "incident", "title": "Approval test"}

    disabled = client.post(f"{API}/integrations/mcp/tools/sentinel.send_notification/call", json={"arguments": args}, headers=operator_auth)
    assert disabled.status_code == 403

    viewer_policy = client.patch(
        f"{API}/integrations/mcp/tools/sentinel.send_notification/policy",
        json={"enabled": True, "approval_required": True},
        headers=viewer_auth,
    )
    assert viewer_policy.status_code == 403

    enabled = client.patch(
        f"{API}/integrations/mcp/tools/sentinel.send_notification/policy",
        json={"enabled": True, "approval_required": True},
        headers=lead_auth,
    )
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["enabled"] is True
    assert enabled.json()["approval_required"] is True

    viewer_call = client.post(
        f"{API}/integrations/mcp/tools/sentinel.send_notification/call", json={"arguments": args}, headers=viewer_auth
    )
    assert viewer_call.status_code == 403

    rate_limiters.reset()
    sent = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        sent["count"] += 1
        return httpx.Response(200, text="ok")

    _use_transport(monkeypatch, handler)

    pending = client.post(
        f"{API}/integrations/mcp/tools/sentinel.send_notification/call", json={"arguments": args}, headers=lead_auth
    )
    assert pending.status_code == 200, pending.text
    pending_body = pending.json()
    assert pending_body["status"] == "pending_approval"
    assert sent["count"] == 0

    self_approval = client.post(
        f"{API}/integrations/mcp/calls/{pending_body['id']}/decision", json={"approve": True}, headers=lead_auth
    )
    assert self_approval.status_code == 403
    assert "cannot approve their own" in self_approval.json()["error"]["message"]

    operator_decision = client.post(
        f"{API}/integrations/mcp/calls/{pending_body['id']}/decision", json={"approve": True}, headers=operator_auth
    )
    assert operator_decision.status_code == 403

    approved_response = client.post(
        f"{API}/integrations/mcp/calls/{pending_body['id']}/decision", json={"approve": True}, headers=admin_auth
    )
    assert approved_response.status_code == 200, approved_response.text
    approved = approved_response.json()
    assert approved["status"] == "completed"
    assert approved["result"]["delivery_id"]
    assert sent["count"] == 1

    second = client.post(
        f"{API}/integrations/mcp/tools/sentinel.send_notification/call", json={"arguments": args}, headers=operator_auth
    )
    assert second.status_code == 200
    denied = client.post(
        f"{API}/integrations/mcp/calls/{second.json()['id']}/decision", json={"approve": False}, headers=admin_auth
    )
    assert denied.status_code == 200
    assert denied.json()["status"] == "denied"
    assert sent["count"] == 1

    calls = client.get(f"{API}/integrations/mcp/calls", headers=operator_auth)
    assert calls.status_code == 200
    statuses = {row["status"] for row in calls.json()["calls"]}
    assert {"completed", "denied"} <= statuses
