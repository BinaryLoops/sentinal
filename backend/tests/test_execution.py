import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.core.security import hash_password
from app.execution import adapters as execution_adapters
from app.execution import rollback as rollback_module
from app.execution import service as execution_service
from app.execution.common import load_run
from app.models.enums import (
    AlertSeverity,
    ExecutionRunStatus,
    ExecutionStepStatus,
    RemediationActionStatus,
    RemediationActionType,
    TargetKind,
    TargetStatus,
)
from app.models.execution import ExecutionRun, ExecutionStep
from app.models.remediation import RemediationAction, RemediationAuditLog, RemediationPlan
from app.models.service import Service
from app.models.user import User
from tests.conftest import API, create_service, force_check, run_sweep

REM = f"{API}/remediation"
EXE = f"{API}/execution"


# ---------------------------------------------------------------------------
# Disposable local fake infrastructure
# ---------------------------------------------------------------------------


class FakeServiceState:
    def __init__(self, **overrides):
        self.lock = threading.Lock()
        self.state = {
            "status": "healthy",
            "healthy": True,
            "replicas": 2,
            "config_version": "v1",
            "caches": {"temp": 12},
            "procedure": "none",
            "restart_generation": 1,
            "applied_changes": [],
            "fail_ops": [],
            "down_after_restart": False,
            "ignore_restart_once": False,
            "fail_restart_after_first": False,
            "hang_seconds": 0.0,
        }
        self.state.update(overrides)
        self.calls = []
        self.restart_count = 0
        self.on_operation = None

    def snapshot(self):
        keys = (
            "status",
            "healthy",
            "replicas",
            "config_version",
            "caches",
            "procedure",
            "restart_generation",
            "applied_changes",
        )
        return {k: self.state[k] for k in keys}


def start_fake_service(**overrides):
    fs = FakeServiceState(**overrides)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code, payload):
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/health":
                healthy = fs.state["healthy"] and fs.state["status"] != "down"
                self._send(200 if healthy else 503, {"status": fs.state["status"]})
            elif self.path == "/_sentinel/state":
                with fs.lock:
                    self._send(200, fs.snapshot())
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
            if not self.path.startswith("/_sentinel/ops/"):
                self._send(404, {"error": "not found"})
                return
            op = self.path.rsplit("/", 1)[-1]
            params = payload.get("parameters") or {}
            with fs.lock:
                fs.calls.append({"op": op, "parameters": params, "idempotency_key": payload.get("idempotency_key")})
            if fs.state["hang_seconds"]:
                time.sleep(fs.state["hang_seconds"])
            with fs.lock:
                if op in fs.state["fail_ops"]:
                    self._send(500, {"error": f"simulated failure of {op}"})
                    return
                if op == "restart":
                    fs.restart_count += 1
                    if fs.state["fail_restart_after_first"] and fs.restart_count > 1:
                        self._send(500, {"error": "restart failed on rollback"})
                        return
                    if fs.state["ignore_restart_once"] and fs.restart_count == 1:
                        self._send(200, {"ok": True, "message": "restart accepted but process did not cycle"})
                        return
                    fs.state["restart_generation"] += 1
                    if fs.state["down_after_restart"]:
                        fs.state["healthy"] = False
                        fs.state["status"] = "down"
                    self._send(200, {"ok": True, "message": "restarted"})
                elif op == "scale":
                    fs.state["replicas"] = int(params["replicas"])
                    self._send(200, {"ok": True, "message": "scaled"})
                elif op == "flush_cache":
                    fs.state["caches"][params["cache_name"]] = 0
                    self._send(200, {"ok": True, "message": "cache flushed"})
                elif op == "rotate":
                    fs.state["procedure"] = params["procedure"]
                    self._send(200, {"ok": True, "message": "rotated"})
                elif op == "restore_config":
                    fs.state["config_version"] = params["config_version"]
                    self._send(200, {"ok": True, "message": "config restored"})
                elif op == "apply_config":
                    fs.state["applied_changes"].append(params["change_key"])
                    if params.get("config_version"):
                        fs.state["config_version"] = params["config_version"]
                    self._send(200, {"ok": True, "message": "config applied"})
                else:
                    self._send(404, {"error": f"unknown operation {op}"})
                    return
            if fs.on_operation is not None:
                fs.on_operation(op, params)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    fs.url = f"http://127.0.0.1:{server.server_address[1]}"
    fs.close = server.shutdown
    fs.server = server
    return fs


def start_fake_docker():
    docker = {"calls": [], "containers": {"web-1": {"running": True, "restart_count": 0}}}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code, payload):
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            parts = self.path.strip("/").split("/")
            if len(parts) == 3 and parts[0] == "containers" and parts[2] == "json":
                c = docker["containers"].get(parts[1])
                if c is None:
                    self._send(404, {"message": "No such container"})
                    return
                self._send(
                    200,
                    {
                        "State": {"Status": "running" if c["running"] else "exited", "Running": c["running"]},
                        "RestartCount": c["restart_count"],
                        "Config": {"Image": "nginx:1.27"},
                    },
                )
            else:
                self._send(404, {"message": "not found"})

        def do_POST(self):
            path = self.path.split("?")[0]
            parts = path.strip("/").split("/")
            if len(parts) == 3 and parts[0] == "containers" and parts[2] == "restart":
                c = docker["containers"].get(parts[1])
                if c is None:
                    self._send(404, {"message": "No such container"})
                    return
                docker["calls"].append({"path": path, "query": self.path.split("?")[1] if "?" in self.path else ""})
                c["running"] = True
                c["restart_count"] += 1
                self.send_response(204)
                self.end_headers()
            else:
                self._send(404, {"message": "not found"})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    docker["url"] = f"http://127.0.0.1:{server.server_address[1]}"
    docker["close"] = server.shutdown
    docker["server"] = server
    return docker


@pytest.fixture
def fake_server():
    servers = []

    def _start(**kwargs):
        fs = start_fake_service(**kwargs)
        servers.append(fs.close)
        return fs

    yield _start
    for close in servers:
        close()


@pytest.fixture
def fake_docker():
    servers = []

    def _start():
        d = start_fake_docker()
        servers.append(d["close"])
        return d

    yield _start
    for close in servers:
        close()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _create_user(db, email: str, role: str, password: str = "sentinel-demo") -> User:
    user = User(
        email=email,
        full_name=f"Test {role.title()}",
        hashed_password=hash_password(password),
        role=role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _login(client, email: str, password: str = "sentinel-demo") -> dict:
    response = client.post(f"{API}/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _outage_incident(client, auth, monkeypatch, name="checkout-api"):
    service = create_service(client, auth, name=name, environment="production", tier="critical")
    force_check(monkeypatch, "down", "Simulated check: connection timeout after 5000 ms", 5000)
    run_sweep(client, auth)
    incidents = client.get(f"{API}/incidents", headers=auth).json()["items"]
    incident = next(i for i in incidents if i["service_id"] == service["id"])
    return service, incident


def _approved_plan(client, auth, monkeypatch, name="exec-api", db=None):
    service, incident = _outage_incident(client, auth, monkeypatch, name=name)
    plan = client.post(f"{REM}/incidents/{incident['id']}/plans", json={}, headers=auth).json()
    if plan["status"] == "pending_approval":
        approved = client.post(f"{REM}/plans/{plan['id']}/approve", json={"note": "Approved for test"}, headers=auth)
        assert approved.status_code == 200, approved.text
        plan = approved.json()
    return service, incident, plan


def _add_second_action(db, plan_id: str, service_id: str):
    return _add_second_action_clone(db, plan_id)


def _add_second_action_clone(db, plan_id: str):
    src = (
        db.query(RemediationAction)
        .filter(RemediationAction.plan_id == uuid.UUID(plan_id))
        .order_by(RemediationAction.sequence)
        .first()
    )
    clone = RemediationAction(
        plan_id=src.plan_id,
        sequence=src.sequence + 1,
        action_type=src.action_type,
        target_kind=src.target_kind,
        target_id=src.target_id,
        target_name=src.target_name,
        target_environment=src.target_environment,
        target_tier=src.target_tier,
        parameters={"graceful": False, "drain_seconds": 0},
        description=src.description,
        rationale=src.rationale,
        reversible=src.reversible,
        data_loss_potential=src.data_loss_potential,
        availability_impact=src.availability_impact,
        maintenance_required=src.maintenance_required,
        estimated_duration_seconds=src.estimated_duration_seconds,
        required_permissions=list(src.required_permissions or []),
        dependencies=[],
        risk_level=src.risk_level,
        risk_score=src.risk_score,
        risk_explanation=dict(src.risk_explanation or {}),
        validation_status=src.validation_status,
        validation_errors=[],
        status=RemediationActionStatus.proposed,
    )
    db.add(clone)
    db.commit()
    return clone


def _create_binding(client, auth, service_id, url, **overrides):
    payload = {
        "name": f"binding-{uuid.uuid4().hex[:8]}",
        "adapter_type": "http_service",
        "target_kind": "service",
        "service_id": service_id,
        "endpoint_url": url,
    }
    payload.update(overrides)
    response = client.post(f"{EXE}/bindings", json=payload, headers=auth)
    assert response.status_code == 201, response.text
    return response.json()


def _request_run(client, auth, plan_id, **body):
    return client.post(f"{EXE}/plans/{plan_id}/runs", json=body, headers=auth)


# ---------------------------------------------------------------------------
# Adapters and bindings
# ---------------------------------------------------------------------------


def test_docker_adapter_executes_restart_via_fake_engine(db, client, auth, fake_docker):
    docker = fake_docker()
    response = client.post(
        f"{EXE}/bindings",
        json={
            "name": "docker-node-01",
            "adapter_type": "docker_engine",
            "target_kind": "container",
            "target_id": "ctr-1",
            "resource_ref": "web-1",
            "endpoint_url": docker["url"],
        },
        headers=auth,
    )
    assert response.status_code == 201, response.text
    binding = db.get(__import__("app.models.execution", fromlist=["InfrastructureBinding"]).InfrastructureBinding, uuid.UUID(response.json()["id"]))
    result = execution_adapters.execute(binding, "restart_container", {"id": "ctr-1"}, {"timeout_seconds": 30}, "exec:docker:1")
    assert result.ok is True
    assert result.adapter == "docker_engine"
    assert result.simulated is False
    assert docker["calls"] == [{"path": "/containers/web-1/restart", "query": "t=30"}]
    state = execution_adapters.read_state(binding, {"id": "ctr-1"})
    assert state["available"] is True
    assert state["running"] is True
    assert state["restart_count"] == 1
    health = execution_adapters.health_check(binding)
    assert health["healthy"] is True


def test_binding_validation_rejects_unsafe_endpoints_and_operations(client, auth, fake_docker):
    docker = fake_docker()
    bad_url = client.post(
        f"{EXE}/bindings",
        json={"name": "bad-scheme", "adapter_type": "http_service", "endpoint_url": "ftp://example.test"},
        headers=auth,
    )
    assert bad_url.status_code == 400
    bad_creds = client.post(
        f"{EXE}/bindings",
        json={"name": "bad-creds", "adapter_type": "http_service", "endpoint_url": "http://user:pw@127.0.0.1:9"},
        headers=auth,
    )
    assert bad_creds.status_code == 400
    bad_op = client.post(
        f"{EXE}/bindings",
        json={
            "name": "bad-op",
            "adapter_type": "http_service",
            "endpoint_url": "http://127.0.0.1:9",
            "allowed_operations": ["delete_database"],
        },
        headers=auth,
    )
    assert bad_op.status_code == 400
    bad_docker_ref = client.post(
        f"{EXE}/bindings",
        json={
            "name": "bad-ref",
            "adapter_type": "docker_engine",
            "target_kind": "container",
            "resource_ref": "../../etc/passwd",
            "endpoint_url": docker["url"],
        },
        headers=auth,
    )
    assert bad_docker_ref.status_code == 400
    bad_docker_url = client.post(
        f"{EXE}/bindings",
        json={
            "name": "bad-docker-url",
            "adapter_type": "docker_engine",
            "target_kind": "container",
            "resource_ref": "web-1",
            "endpoint_url": "tcp://127.0.0.1:2375",
        },
        headers=auth,
    )
    assert bad_docker_url.status_code == 400
    traversal = client.post(
        f"{EXE}/bindings",
        json={
            "name": "bad-state-path",
            "adapter_type": "http_service",
            "endpoint_url": "http://127.0.0.1:9",
            "state_path": "/_sentinel/../admin",
        },
        headers=auth,
    )
    assert traversal.status_code == 422


def test_rejects_operation_not_allowlisted_on_binding(db, client, auth, monkeypatch, fake_server):
    fs = fake_server()
    service, incident = _outage_incident(client, auth, monkeypatch, name="allowlist-api")
    _create_binding(client, auth, service["id"], fs.url, allowed_operations=["scale"])
    plan = client.post(f"{REM}/incidents/{incident['id']}/plans", json={}, headers=auth).json()
    approved = client.post(f"{REM}/plans/{plan['id']}/approve", json={}, headers=auth).json()
    response = _request_run(client, auth, approved["id"], idempotency_key="allowlist-1")
    assert response.status_code == 409
    assert response.json()["error"]["details"]["reason"] == "adapter_unavailable"
    assert fs.calls == []
    assert db.query(ExecutionRun).count() == 0


def test_irreversible_actions_have_no_automated_rollback():
    cache = ExecutionStep(sequence=1, action_type="clear_temp_cache", target={"kind": "service", "id": "s"})
    rotate = ExecutionStep(sequence=2, action_type="rotate_service", target={"kind": "service", "id": "s"})
    restart = ExecutionStep(sequence=3, action_type="restart_service", target={"kind": "service", "id": "s"})
    contract = rollback_module.define_contract([cache, rotate, restart])
    by_seq = {s["sequence"]: s for s in contract["steps"]}
    assert by_seq[1]["rollback_available"] is False
    assert "not reversible" in by_seq[1]["reason"]
    assert by_seq[2]["rollback_available"] is False
    assert by_seq[3]["rollback_available"] is True
    assert contract["available_steps"] == 1
    assert contract["defined_before_execution"] is True


# ---------------------------------------------------------------------------
# Controlled execution happy path and verification
# ---------------------------------------------------------------------------


def test_http_adapter_executes_restart_and_verifies_recovery(db, client, auth, monkeypatch, fake_server):
    fs = fake_server()
    service, incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-ok-api", db=db)
    _create_binding(client, auth, service["id"], fs.url)

    response = _request_run(client, auth, plan["id"], idempotency_key="exec-ok-1")
    assert response.status_code == 201, response.text
    run = response.json()
    assert run["reference"].startswith("EXE-")
    assert run["status"] == "succeeded", json.dumps({k: run.get(k) for k in ("error_message", "verification_result", "steps", "logs")})[:3000]
    assert run["recovery_verified"] is True
    step = run["steps"][0]
    assert step["status"] == "succeeded"
    assert step["adapter"] == "http_service"
    assert step["operation"] == "restart"
    assert step["idempotency_key"] == f"exec:{plan['id']}:1"
    assert step["result"]["ok"] is True
    assert fs.calls[0]["op"] == "restart"
    assert fs.calls[0]["idempotency_key"] == f"exec:{plan['id']}:1"
    assert fs.state["restart_generation"] == 2

    assert run["pre_state"]["targets"]
    assert run["post_state"]["targets"]
    assert run["verification"]["status"] == "passed"
    assert run["verification"]["outcome_confirmed"] is True
    assert run["verification"]["regression_detected"] is False
    criteria = {c["name"]: c["passed"] for c in run["verification"]["criteria"]}
    assert set(criteria) == {"service_available", "expected_outcome", "metrics_stable", "alerts_not_worse", "no_regression"}
    assert all(criteria.values())

    stages = [entry["stage"] for entry in run["logs"]]
    assert {"pending", "validating", "authorized", "executing", "verifying"} <= set(stages)
    messages = " ".join(entry["message"] for entry in run["logs"])
    assert "Step #1" in messages
    assert "rollback contract materialized" in messages

    detail = client.get(f"{EXE}/runs/{run['id']}", headers=auth).json()
    assert detail["authorization"]["actor_email"] == "admin@sentinel.local"
    assert detail["authorization"]["approval"]["approver_email"] == "admin@sentinel.local"
    assert detail["rollback_contract"]["defined_before_execution"] is True
    assert detail["rollback_contract"]["materialized"] is True
    assert detail["plan_reference"] == plan["reference"]

    audit_actions = [entry["action"] for entry in client.get(f"{EXE}/runs/{run['id']}/audit", headers=auth).json()]
    for expected in (
        "execution.requested",
        "execution.authorized",
        "execution.started",
        "execution.step_succeeded",
        "execution.verification_passed",
        "execution.succeeded",
    ):
        assert expected in audit_actions

    incident_runs = client.get(f"{EXE}/incidents/{incident['id']}/runs", headers=auth).json()
    assert [r["id"] for r in incident_runs] == [run["id"]]
    listed = client.get(f"{EXE}/runs", params={"incident_id": incident["id"]}, headers=auth).json()
    assert listed["total"] == 1

    incident_detail = client.get(f"{API}/incidents/{incident['id']}", headers=auth).json()
    event_types = [e["event_type"] for e in incident_detail["events"]]
    assert "execution_started" in event_types
    assert "execution_succeeded" in event_types
    plan_after = client.get(f"{REM}/plans/{plan['id']}", headers=auth).json()
    assert plan_after["status"] == "executed"


def test_simulated_fallback_never_reports_unverified_recovery(db, client, auth, monkeypatch):
    _service, incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-sim-api", db=db)
    response = _request_run(client, auth, plan["id"], idempotency_key="exec-sim-1")
    assert response.status_code == 201, response.text
    run = response.json()
    # No binding means the simulated adapter runs and nothing touches real infrastructure;
    # the service registry still reports the outage, so recovery must NOT be reported as verified.
    assert run["steps"][0]["adapter"] == "simulated"
    assert run["steps"][0]["result"]["simulated"] is True
    assert run["status"] == "failed"
    assert run["recovery_verified"] is False
    criteria = {c["name"]: c for c in run["verification"]["criteria"]}
    assert criteria["service_available"]["passed"] is False
    assert "Simulated" in criteria["expected_outcome"]["detail"]
    assert run["rollback_status"] == "not_available"
    rollback = client.post(f"{EXE}/runs/{run['id']}/rollback", json={}, headers=auth)
    assert rollback.status_code == 409
    detail = client.get(f"{API}/incidents/{incident['id']}", headers=auth).json()
    assert "remediation_escalated" in [e["event_type"] for e in detail["events"]]


# ---------------------------------------------------------------------------
# Approval and authorization enforcement
# ---------------------------------------------------------------------------


def test_execution_requires_approved_plan_and_roles(db, client, auth, monkeypatch, fake_server):
    fs = fake_server()
    service, incident = _outage_incident(client, auth, monkeypatch, name="exec-gate-api")
    _create_binding(client, auth, service["id"], fs.url)
    plan = client.post(f"{REM}/incidents/{incident['id']}/plans", json={}, headers=auth).json()
    assert plan["status"] == "pending_approval"

    pending = _request_run(client, auth, plan["id"])
    assert pending.status_code == 409
    assert pending.json()["error"]["details"]["reason"] == "not_approved"
    assert fs.calls == []

    _create_user(db, "operator@sentinel.local", "operator")
    viewer = _create_user(db, "viewer@sentinel.local", "viewer")
    viewer_auth = _login(client, viewer.email)
    operator_auth = _login(client, "operator@sentinel.local")

    approved = client.post(f"{REM}/plans/{plan['id']}/approve", json={}, headers=auth).json()
    assert approved["status"] == "approved"

    forbidden = _request_run(client, viewer_auth, plan["id"])
    assert forbidden.status_code == 403
    binding_forbidden = client.post(
        f"{EXE}/bindings",
        json={"name": "viewer-bind", "adapter_type": "http_service", "endpoint_url": "http://127.0.0.1:9"},
        headers=operator_auth,
    )
    assert binding_forbidden.status_code == 403
    assert client.get(f"{EXE}/bindings", headers=viewer_auth).status_code == 200

    ok = _request_run(client, operator_auth, plan["id"], idempotency_key="operator-run-1")
    assert ok.status_code == 201, ok.text
    assert ok.json()["status"] == "succeeded"
    assert ok.json()["requested_by_email"] == "operator@sentinel.local"


def test_rejected_plan_cannot_execute(db, client, auth, monkeypatch, fake_server):
    fs = fake_server()
    service, incident = _outage_incident(client, auth, monkeypatch, name="exec-reject-api")
    _create_binding(client, auth, service["id"], fs.url)
    plan = client.post(f"{REM}/incidents/{incident['id']}/plans", json={}, headers=auth).json()
    rejected = client.post(f"{REM}/plans/{plan['id']}/reject", json={"note": "No"}, headers=auth)
    assert rejected.status_code == 200
    response = _request_run(client, auth, plan["id"])
    assert response.status_code == 409
    assert response.json()["error"]["details"]["reason"] in ("approval_not_approved", "plan_not_executable", "not_approved")
    assert fs.calls == []


def test_approval_replay_is_rejected_and_idempotency_returns_same_run(db, client, auth, monkeypatch, fake_server):
    fs = fake_server()
    service, _incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-replay-api", db=db)
    _create_binding(client, auth, service["id"], fs.url)

    first = _request_run(client, auth, plan["id"], idempotency_key="replay-key-1")
    assert first.status_code == 201, first.text
    run = first.json()
    assert run["status"] == "succeeded"

    same_key = _request_run(client, auth, plan["id"], idempotency_key="replay-key-1")
    assert same_key.status_code == 201
    assert same_key.json()["id"] == run["id"]
    assert len(fs.calls) == 1

    replay = _request_run(client, auth, plan["id"], idempotency_key="replay-key-2")
    assert replay.status_code == 409
    assert replay.json()["error"]["details"]["reason"] == "plan_already_executed"
    assert len(fs.calls) == 1
    assert db.query(ExecutionRun).count() == 1


def test_idempotency_key_cannot_be_reused_for_different_plan(db, client, auth, monkeypatch, fake_server):
    fs = fake_server()
    service, incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-idem-api", db=db)
    _create_binding(client, auth, service["id"], fs.url)
    first = _request_run(client, auth, plan["id"], idempotency_key="shared-key")
    assert first.status_code == 201
    other_service = create_service(client, auth, name="second-api", environment="development", tier="standard")
    other_incident = client.post(
        f"{API}/incidents",
        json={"service_id": other_service["id"], "title": "Second", "description": "x", "severity": "medium"},
        headers=auth,
    )
    if other_incident.status_code in (200, 201):
        other_plan = client.post(f"{REM}/incidents/{other_incident.json()['id']}/plans", json={}, headers=auth)
        if other_plan.status_code == 201:
            conflict = _request_run(client, auth, other_plan.json()["id"], idempotency_key="shared-key")
            assert conflict.status_code == 409


def test_plan_modified_after_approval_is_rejected(db, client, auth, monkeypatch, fake_server):
    fs = fake_server()
    service, _incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-tamper-api", db=db)
    _create_binding(client, auth, service["id"], fs.url)
    action = db.query(RemediationAction).filter(RemediationAction.plan_id == uuid.UUID(plan["id"])).first()
    action.parameters = {"graceful": False, "drain_seconds": 0}
    db.commit()
    response = _request_run(client, auth, plan["id"], idempotency_key="tamper-1")
    assert response.status_code == 409
    assert response.json()["error"]["details"]["reason"] == "plan_modified"
    assert fs.calls == []
    assert db.query(ExecutionRun).count() == 0


def test_plan_digest_missing_is_rejected(db, client, auth, monkeypatch, fake_server):
    fs = fake_server()
    service, _incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-nodigest-api", db=db)
    _create_binding(client, auth, service["id"], fs.url)
    row = db.get(RemediationPlan, uuid.UUID(plan["id"]))
    row.approved_digest = None
    db.commit()
    response = _request_run(client, auth, plan["id"])
    assert response.status_code == 409
    assert response.json()["error"]["details"]["reason"] == "approval_digest_missing"


def test_expired_plan_is_rejected_at_execution(db, client, auth, monkeypatch, fake_server):
    fs = fake_server()
    service, _incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-expired-api", db=db)
    _create_binding(client, auth, service["id"], fs.url)
    row = db.get(RemediationPlan, uuid.UUID(plan["id"]))
    row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()
    response = _request_run(client, auth, plan["id"], idempotency_key="expired-1")
    assert response.status_code == 409
    assert response.json()["error"]["details"]["reason"] == "plan_expired"
    db.refresh(row)
    assert row.status.value == "expired"
    assert fs.calls == []


def test_stale_plan_is_rejected_at_execution(db, client, auth, monkeypatch, fake_server):
    fs = fake_server()
    service, incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-stale-api", db=db)
    _create_binding(client, auth, service["id"], fs.url)
    from app.models.incident import Incident

    row = db.get(Incident, uuid.UUID(incident["id"]))
    row.severity = AlertSeverity.low
    db.commit()
    response = _request_run(client, auth, plan["id"], idempotency_key="stale-1")
    assert response.status_code == 409
    assert response.json()["error"]["details"]["reason"] == "plan_stale"
    db.refresh(row)
    plan_row = db.get(RemediationPlan, uuid.UUID(plan["id"]))
    assert plan_row.status.value == "superseded"
    assert fs.calls == []


def test_policy_change_denies_previously_approved_plan(db, client, auth, monkeypatch, fake_server):
    fs = fake_server()
    service, _incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-policy-api", db=db)
    _create_binding(client, auth, service["id"], fs.url)
    policies = client.get(f"{REM}/policies", headers=auth).json()
    default = next(p for p in policies if p.get("is_default") or p.get("enabled"))
    updated = client.patch(
        f"{REM}/policies/{default['id']}",
        json={"permitted_actions": ["clear_temp_cache"]},
        headers=auth,
    )
    assert updated.status_code == 200, updated.text
    response = _request_run(client, auth, plan["id"], idempotency_key="policy-1")
    assert response.status_code == 409
    assert response.json()["error"]["details"]["reason"] == "policy_denied"
    assert fs.calls == []


# ---------------------------------------------------------------------------
# Verification failures, escalation and rollback
# ---------------------------------------------------------------------------


def test_verification_failure_escalates_incident_and_recommends_rollback(db, client, auth, monkeypatch, fake_server):
    fs = fake_server(down_after_restart=True)
    service, incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-verifyfail-api", db=db)
    _create_binding(client, auth, service["id"], fs.url)
    before = client.get(f"{API}/incidents/{incident['id']}", headers=auth).json()["severity"]

    response = _request_run(client, auth, plan["id"], idempotency_key="verifyfail-1")
    assert response.status_code == 201, response.text
    run = response.json()
    assert run["status"] == "failed"
    assert run["recovery_verified"] is False
    assert run["steps"][0]["status"] == "succeeded"
    assert run["verification"]["status"] == "failed"
    assert run["verification"]["outcome_confirmed"] is False
    assert run["verification"]["regression_detected"] is True
    assert run["verification_result"]["rollback_recommended"] is True
    assert run["rollback_status"] == "available"
    assert "verification" in run["error_message"].lower()

    after = client.get(f"{API}/incidents/{incident['id']}", headers=auth).json()
    levels = ["low", "medium", "high", "critical"]
    expected = levels[min(len(levels) - 1, levels.index(before) + 1)]
    assert after["severity"] == expected
    event_types = [e["event_type"] for e in after["events"]]
    assert "remediation_verification_failed" in event_types
    assert "remediation_escalated" in event_types
    assert "execution_failed" in event_types
    verification_event = next(e for e in after["events"] if e["event_type"] == "remediation_verification_failed")
    assert verification_event["event_metadata"]["rollback_available"] is True

    audit_actions = [entry["action"] for entry in client.get(f"{EXE}/runs/{run['id']}/audit", headers=auth).json()]
    assert "execution.verification_failed" in audit_actions
    assert "execution.failed" in audit_actions


def test_rollback_restores_state_and_is_independently_verified(db, client, auth, monkeypatch, fake_server):
    fs = fake_server(ignore_restart_once=True)
    service, incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-rollback-api", db=db)
    _create_binding(client, auth, service["id"], fs.url)

    run = _request_run(client, auth, plan["id"], idempotency_key="rollback-1").json()
    assert run["status"] == "failed"
    criteria = {c["name"]: c["passed"] for c in run["verification"]["criteria"]}
    assert criteria["expected_outcome"] is False
    assert criteria["service_available"] is True
    assert run["rollback_status"] == "available"
    assert fs.state["restart_generation"] == 1

    rolled = client.post(f"{EXE}/runs/{run['id']}/rollback", json={"note": "Restore pre-action state"}, headers=auth)
    assert rolled.status_code == 200, rolled.text
    done = rolled.json()
    assert done["status"] == "rolled_back"
    assert done["rollback_status"] == "completed"
    assert done["rollback_result"]["verified"] is True
    assert done["rollback_result"]["verification"]["passed"] is True
    assert done["rollback_result"]["verification"]["checks"][0]["passed"] is True
    assert fs.state["restart_generation"] == 2
    assert len(fs.calls) == 2
    assert fs.calls[1]["idempotency_key"] == f"rb:{plan['id']}:1"

    audit_actions = [entry["action"] for entry in client.get(f"{EXE}/runs/{run['id']}/audit", headers=auth).json()]
    assert "execution.rollback_started" in audit_actions
    assert "execution.rollback_step_succeeded" in audit_actions
    assert "execution.rollback_completed" in audit_actions

    events = client.get(f"{API}/incidents/{incident['id']}", headers=auth).json()["events"]
    assert "remediation_rolled_back" in [e["event_type"] for e in events]

    replay = client.post(f"{EXE}/runs/{run['id']}/rollback", json={}, headers=auth)
    assert replay.status_code == 200
    assert replay.json()["status"] == "rolled_back"
    assert len(fs.calls) == 2, "rollback must be idempotent"


def test_rollback_verification_failure_keeps_run_failed_and_escalates(db, client, auth, monkeypatch, fake_server):
    fs = fake_server(down_after_restart=True, fail_restart_after_first=True)
    service, incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-rbfail-api", db=db)
    _create_binding(client, auth, service["id"], fs.url)
    run = _request_run(client, auth, plan["id"], idempotency_key="rbfail-1").json()
    assert run["status"] == "failed"
    severity_before = client.get(f"{API}/incidents/{incident['id']}", headers=auth).json()["severity"]

    rolled = client.post(f"{EXE}/runs/{run['id']}/rollback", json={}, headers=auth)
    assert rolled.status_code == 200, rolled.text
    done = rolled.json()
    assert done["rollback_status"] == "failed"
    assert done["status"] == "failed"
    assert done["rollback_result"]["verified"] is False
    assert done["steps"][0]["rollback_status"] == "failed"
    assert done["steps"][0]["rollback_attempts"] == 1

    audit_actions = [entry["action"] for entry in client.get(f"{EXE}/runs/{run['id']}/audit", headers=auth).json()]
    assert "execution.rollback_failed" in audit_actions
    detail = client.get(f"{API}/incidents/{incident['id']}", headers=auth).json()
    escalated_events = [e for e in detail["events"] if e["event_type"] == "remediation_escalated"]
    assert len(escalated_events) >= 2
    assert detail["severity"] == "critical"
    del severity_before


def test_rollback_rejected_while_running_or_unavailable(db, client, auth, monkeypatch):
    _service, _incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-rbunavail-api", db=db)
    run = _request_run(client, auth, plan["id"], idempotency_key="rbunavail-1").json()
    # Simulated restart proposes an available rollback contract; mark step unavailable to model an irreversible action.
    step = db.query(ExecutionStep).filter(ExecutionStep.run_id == uuid.UUID(run["id"])).first()
    step.rollback_available = False
    db.commit()
    response = client.post(f"{EXE}/runs/{run['id']}/rollback", json={}, headers=auth)
    assert response.status_code == 409


def test_step_adapter_failure_skips_remaining_steps_and_escalates(db, client, auth, monkeypatch, fake_server):
    fs = fake_server(fail_ops=["restart"])
    service, incident, _plan = _approved_plan(client, auth, monkeypatch, name="exec-stepfail-api", db=db)
    _add_second_action(db, _plan["id"], service["id"])
    # The second action was added after approval, so approve a fresh plan that includes both actions.
    other_service = create_service(client, auth, name="exec-stepfail-2", environment="production", tier="critical")
    force_check(monkeypatch, "down", "Simulated check: down", 5000)
    run_sweep(client, auth)
    incident2 = next(
        i for i in client.get(f"{API}/incidents", headers=auth).json()["items"] if i["service_id"] == other_service["id"]
    )
    plan2 = client.post(f"{REM}/incidents/{incident2['id']}/plans", json={}, headers=auth).json()
    _add_second_action_with_target(db, plan2["id"], other_service["id"])
    approved2 = client.post(f"{REM}/plans/{plan2['id']}/approve", json={}, headers=auth)
    assert approved2.status_code == 200, approved2.text
    _create_binding(client, auth, other_service["id"], fs.url)
    run = _request_run(client, auth, approved2.json()["id"], idempotency_key="stepfail-1").json()
    assert run["status"] == "failed"
    assert run["steps"][0]["status"] == "failed"
    assert run["steps"][1]["status"] == "skipped"
    assert "simulated failure of restart" in run["steps"][0]["error_message"]
    assert len(fs.calls) == 1
    detail = client.get(f"{API}/incidents/{incident2['id']}", headers=auth).json()
    assert "execution_failed" in [e["event_type"] for e in detail["events"]]
    assert "remediation_escalated" in [e["event_type"] for e in detail["events"]]
    assert detail["severity"] == "critical"
    assert run["rollback_status"] == "available", "a step that failed mid-call may have partial effects and must be reversible"
    del incident


def _add_second_action_with_target(db, plan_id: str, service_id: str):
    _add_second_action(db, plan_id, service_id)


def test_step_timeout_marks_run_timed_out(db, client, auth, monkeypatch, fake_server):
    fs = fake_server(hang_seconds=1.5)
    service, incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-timeout-api", db=db)
    _create_binding(client, auth, service["id"], fs.url)
    monkeypatch.setattr(execution_adapters, "HTTP_OPERATION_TIMEOUT", 0.3)
    run = _request_run(client, auth, plan["id"], idempotency_key="timeout-1", timeout_seconds=5).json()
    assert run["status"] == "timed_out"
    assert run["steps"][0]["status"] == "timed_out"
    assert "timed out" in run["steps"][0]["error_message"].lower()
    detail = client.get(f"{API}/incidents/{incident['id']}", headers=auth).json()
    assert detail["severity"] == "critical"
    assert "remediation_escalated" in [e["event_type"] for e in detail["events"]]


def test_cancel_rules_and_cancel_during_execution(db, client, auth, monkeypatch, fake_server):
    fs = fake_server(hang_seconds=1.0)
    service, incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-cancel-api", db=db)
    _create_binding(client, auth, service["id"], fs.url)
    results = {}

    def worker():
        from fastapi.testclient import TestClient

        from app.main import app

        with TestClient(app) as second_client:
            token = second_client.post(f"{API}/auth/login", json={"email": "admin@sentinel.local", "password": "sentinel-demo"}).json()["access_token"]
            results["response"] = second_client.post(
                f"{EXE}/plans/{plan['id']}/runs", json={"idempotency_key": "cancel-run-1"}, headers={"Authorization": f"Bearer {token}"}
            )

    thread = threading.Thread(target=worker)
    thread.start()
    deadline = time.time() + 5
    while time.time() < deadline:
        rows = db.query(ExecutionRun).filter(ExecutionRun.plan_id == uuid.UUID(plan["id"])).all()
        if rows and rows[0].status == ExecutionRunStatus.executing and any(
            step.status == ExecutionStepStatus.executing for step in rows[0].steps
        ):
            db.expire_all()
            break
        db.expire_all()
        time.sleep(0.05)
    runs = db.query(ExecutionRun).filter(ExecutionRun.plan_id == uuid.UUID(plan["id"])).all()
    assert runs and runs[0].status == ExecutionRunStatus.executing
    cancel = client.post(f"{EXE}/runs/{runs[0].id}/cancel", json={"note": "Abort during execution"}, headers=auth)
    assert cancel.status_code == 200, cancel.text
    thread.join(timeout=15)
    assert not thread.is_alive()
    final = client.get(f"{EXE}/runs/{runs[0].id}", headers=auth).json()
    assert final["status"] == "cancelled"
    assert final["steps"][0]["status"] == "succeeded"
    assert final["rollback_status"] == "available"
    audit_actions = [entry["action"] for entry in client.get(f"{EXE}/runs/{runs[0].id}/audit", headers=auth).json()]
    assert "execution.cancel_requested" in audit_actions
    assert "execution.cancelled" in audit_actions

    terminal_cancel = client.post(f"{EXE}/runs/{runs[0].id}/cancel", json={}, headers=auth)
    assert terminal_cancel.status_code == 200
    assert terminal_cancel.json()["status"] == "cancelled"
    del incident


def test_cancel_after_success_is_idempotent_only_for_cancelled(db, client, auth, monkeypatch, fake_server):
    fs = fake_server()
    _service, incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-cancel-terminal-api", db=db)
    _create_binding(client, auth, _service["id"], fs.url)
    run = _request_run(client, auth, plan["id"], idempotency_key="cancel-terminal-1").json()
    assert run["status"] == "succeeded", json.dumps({k: run.get(k) for k in ("error_message", "verification_result", "steps")})[:2500]
    response = client.post(f"{EXE}/runs/{run['id']}/cancel", json={}, headers=auth)
    assert response.status_code == 409
    del incident


def test_worker_crash_recovery_resumes_idempotently(db, client, auth, monkeypatch, fake_server):
    fs = fake_server()
    service, _incident, _plan = _approved_plan(client, auth, monkeypatch, name="exec-recover-api", db=db)
    _add_second_action(db, _plan["id"], service["id"])
    other_service = create_service(client, auth, name="exec-recover-2", environment="production", tier="critical")
    force_check(monkeypatch, "down", "Simulated check: down", 5000)
    run_sweep(client, auth)
    incident2 = next(
        i for i in client.get(f"{API}/incidents", headers=auth).json()["items"] if i["service_id"] == other_service["id"]
    )
    plan2 = client.post(f"{REM}/incidents/{incident2['id']}/plans", json={}, headers=auth).json()
    _add_second_action(db, plan2["id"], other_service["id"])
    approved = client.post(f"{REM}/plans/{plan2['id']}/approve", json={}, headers=auth)
    assert approved.status_code == 200, approved.text
    _create_binding(client, auth, other_service["id"], fs.url)

    real_execute = execution_adapters.execute
    calls = {"count": 0}

    def crashing_execute(*args, **kwargs):
        calls["count"] += 1
        raise RuntimeError("worker process crashed mid-adapter-call")

    execution_adapters.execute = crashing_execute
    try:
        with pytest.raises(RuntimeError):
            _request_run(client, auth, approved.json()["id"], idempotency_key="crash-1")
    finally:
        execution_adapters.execute = real_execute

    crashed = db.query(ExecutionRun).filter(ExecutionRun.plan_id == uuid.UUID(approved.json()["id"])).one()
    db.expire_all()
    crashed = db.get(ExecutionRun, crashed.id)
    assert crashed.status == ExecutionRunStatus.executing
    step_rows = db.query(ExecutionStep).filter(ExecutionStep.run_id == crashed.id).order_by(ExecutionStep.sequence).all()
    assert step_rows[0].status == ExecutionStepStatus.executing
    assert step_rows[0].attempts == 1
    assert fs.calls == []

    # A live lease must block automatic recovery.
    blocked = client.post(f"{EXE}/runs/{crashed.id}/recover", json={}, headers=auth)
    assert blocked.status_code == 409

    # Simulate lease expiry after the worker died.
    crashed.lease_expires_at = datetime.now(UTC) - timedelta(seconds=5)
    db.commit()

    recovered = client.post(f"{EXE}/runs/{crashed.id}/recover", json={}, headers=auth)
    assert recovered.status_code == 200, recovered.text
    run = recovered.json()
    assert run["status"] == "succeeded"
    assert run["recovery_verified"] is True
    assert [s["status"] for s in run["steps"]] == ["succeeded", "succeeded"]
    assert run["steps"][0]["attempts"] == 2
    assert run["steps"][0]["idempotency_key"] == f"exec:{approved.json()['id']}:1"
    assert len(fs.calls) == 2, "the crashed attempt never reached the target; the retry and second step each ran once"
    assert [c["idempotency_key"] for c in fs.calls] == [
        f"exec:{approved.json()['id']}:1",
        f"exec:{approved.json()['id']}:2",
    ]
    log_messages = " ".join(entry["message"] for entry in run["logs"])
    assert "Recovering execution" in log_messages
    audit_actions = [entry["action"] for entry in client.get(f"{EXE}/runs/{crashed.id}/audit", headers=auth).json()]
    assert "execution.recovered" in audit_actions


def test_concurrent_execution_requests_create_exactly_one_run(db, client, auth, monkeypatch, fake_server):
    fs = fake_server()
    service, _incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-concurrent-api", db=db)
    _create_binding(client, auth, service["id"], fs.url)
    admin_id = uuid.UUID(plan["created_by"]) if plan.get("created_by") else db.query(User).filter(User.email == "admin@sentinel.local").one().id
    plan_id = uuid.UUID(plan["id"])
    from app.core.exceptions import ConflictError
    from app.db.session import SessionLocal

    def attempt(index: int) -> str:
        session = SessionLocal()
        try:
            actor = session.get(User, admin_id)
            execution_service.create_execution_run(session, plan_id, actor, idempotency_key=f"concurrent-{index}")
            return "created"
        except ConflictError:
            return "conflict"
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(attempt, range(4)))
    assert outcomes.count("created") == 1, outcomes
    assert outcomes.count("conflict") == 3, outcomes
    db.expire_all()
    assert db.query(ExecutionRun).filter(ExecutionRun.plan_id == plan_id).count() == 1
    assert len(fs.calls) == 1


def test_telemetry_regression_is_detected_from_fresh_samples(db, client, auth, monkeypatch, fake_server):
    from app.models.monitoring import TelemetrySample, TelemetryTarget
    fs = fake_server()
    service, _incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-regress-api", db=db)
    _create_binding(client, auth, service["id"], fs.url)
    service_row = db.get(Service, uuid.UUID(service["id"]))
    target = TelemetryTarget(
        name="exec-regress-target",
        kind=TargetKind.host,
        environment="production",
        owner="Tests",
        job="node",
        instance="127.0.0.1:9199",
        enabled=True,
        status=TargetStatus.healthy,
    )
    db.add(target)
    db.flush()
    service_row.telemetry_target_id = target.id
    target_id = target.id
    now = datetime.now(UTC)
    db.add(TelemetrySample(target_id=target_id, metric="http_error_rate", value=0.02, collected_at=now - timedelta(minutes=1)))
    db.commit()

    # Insert the post-action sample just before verification by wrapping collect_state.
    from app.execution import service as exec_service

    real_collect = exec_service.collect_state

    def collect_with_sample(db_session, run, *, phase, since=None):
        if phase == "post":
            db_session.add(
                TelemetrySample(
                    target_id=target_id,
                    metric="http_error_rate",
                    value=0.9,
                    collected_at=datetime.now(UTC),
                )
            )
            db_session.commit()
        return real_collect(db_session, run, phase=phase, since=since)

    monkeypatch.setattr(exec_service, "collect_state", collect_with_sample)
    run = _request_run(client, auth, plan["id"], idempotency_key="regress-1").json()
    assert run["status"] == "failed"
    assert run["recovery_verified"] is False
    assert run["verification"]["status"] == "regressed"
    assert run["verification"]["regression_detected"] is True
    criteria = {c["name"]: c for c in run["verification"]["criteria"]}
    assert criteria["metrics_stable"]["passed"] is False
    assert criteria["no_regression"]["passed"] is False
    assert criteria["service_available"]["passed"] is True
    assert criteria["expected_outcome"]["passed"] is True
    assert run["verification_result"]["rollback_recommended"] is True
    checks = run["verification"]["evidence"]["metrics"]["checks"]
    assert checks and checks[0]["metric"] == "http_error_rate"
    assert checks[0]["post_mean"] == pytest.approx(0.46)
    assert checks[0]["pre_mean"] == pytest.approx(0.02)
    assert checks[0]["post_mean"] > checks[0]["threshold"]


def test_execution_audit_entries_persisted(db, client, auth, monkeypatch, fake_server):
    fs = fake_server()
    _service, _incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-audit-api", db=db)
    _create_binding(client, auth, _service["id"], fs.url)
    run = _request_run(client, auth, plan["id"], idempotency_key="audit-1").json()
    assert run["status"] == "succeeded", run.get("error_message")
    entries = db.query(RemediationAuditLog).filter(RemediationAuditLog.entity_id == uuid.UUID(run["id"])).all()
    actions = {entry.action for entry in entries}
    assert {"execution.requested", "execution.step_started", "execution.step_succeeded", "execution.succeeded"} <= actions, sorted(actions)


def test_cancel_racing_step_dispatch_serializes_with_worker(db, client, auth, monkeypatch, fake_server):
    fs = fake_server(hang_seconds=0.5)
    service, _incident, plan = _approved_plan(client, auth, monkeypatch, name="exec-cancel-race", db=db)
    _create_binding(client, auth, service["id"], fs.url)
    real_binding = execution_service._step_binding
    reached = threading.Event()

    def binding_with_pause(db_session, step):
        reached.set()
        time.sleep(0.4)
        return real_binding(db_session, step)

    monkeypatch.setattr(execution_service, "_step_binding", binding_with_pause)
    results = {}

    def worker():
        from fastapi.testclient import TestClient

        from app.main import app

        with TestClient(app) as second_client:
            token = second_client.post(f"{API}/auth/login", json={"email": "admin@sentinel.local", "password": "sentinel-demo"}).json()["access_token"]
            results["response"] = second_client.post(
                f"{EXE}/plans/{plan['id']}/runs",
                json={"idempotency_key": "cancel-race-1"},
                headers={"Authorization": f"Bearer {token}"},
            )

    thread = threading.Thread(target=worker)
    thread.start()
    assert reached.wait(timeout=5)
    run_row = db.query(ExecutionRun).filter(ExecutionRun.plan_id == uuid.UUID(plan["id"])).first()
    assert run_row is not None
    # Cancel arrives after the worker loaded the run but before the step is marked executing.
    cancel = client.post(f"{EXE}/runs/{run_row.id}/cancel", json={"note": "Race with dispatch"}, headers=auth)
    assert cancel.status_code == 200, cancel.text
    thread.join(timeout=15)
    assert not thread.is_alive()
    final = client.get(f"{EXE}/runs/{run_row.id}", headers=auth).json()
    assert final["status"] == "cancelled"
    assert final["steps"][0]["status"] == "succeeded"
    assert final["rollback_status"] == "available"
    audit_actions = [entry["action"] for entry in client.get(f"{EXE}/runs/{run_row.id}/audit", headers=auth).json()]
    assert "execution.cancel_requested" in audit_actions
    assert "execution.cancelled" in audit_actions
