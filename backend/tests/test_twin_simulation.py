"""Tests for the Milestone 13 digital twin and infrastructure simulation lab."""

from __future__ import annotations

import copy

import pytest
from sqlalchemy import func, select

from app.core.security import hash_password
from app.models.alert import Alert
from app.models.execution import ExecutionRun
from app.models.incident import Incident
from app.models.monitoring import TelemetrySample
from app.models.user import User
from app.twin.capacity import assess_capacity
from app.twin.evaluation import run_evaluation_suite
from app.twin.fixtures import build_sandbox_fixture_graph
from app.twin.remediation_sim import simulate_remediation_plans
from app.twin.simulation import (
    FAULT_KINDS,
    resolve_what_if,
    run_fault_simulation,
)
from app.twin.topology import (
    blast_radius,
    build_twin_graph,
    cascading_failure,
    critical_paths,
    resource_node_id,
    shared_dependencies,
    topology_payload,
)

API = "/api/v1"


@pytest.fixture
def graph():
    return build_sandbox_fixture_graph()


# ------------------------------------------------------------------ topology
def test_topology_reuses_service_and_resource_graph(graph):
    payload = topology_payload(graph)
    names = {node["name"] for node in payload["nodes"]}
    assert {
        "Storefront",
        "Orders API",
        "Identity Service",
        "Payments Service",
        "Notification Worker",
        "primary-db",
        "core-net",
    } <= names
    assert payload["summary"]["services"] == 5
    assert payload["summary"]["resources"] == 6
    assert payload["summary"]["simulated_resources"] == 6
    assert all(node["simulated"] for node in payload["nodes"] if node["type"] == "resource")
    assert payload["simulated"] is False

    paths = critical_paths(graph)
    assert paths and len(paths[0]["names"]) >= 3
    assert "primary-db" in paths[0]["names"][-1] or "core-net" in paths[0]["names"][-1]

    shared = shared_dependencies(graph)
    shared_names = {item["name"] for item in shared}
    assert {"primary-db", "core-net", "message-queue"} <= shared_names
    primary = next(item for item in shared if item["name"] == "primary-db")
    assert primary["dependent_count"] >= 2
    assert primary["risk_score"] > 0

    domains = {d["failure_domain"]: d for d in payload["failure_domains"]}
    assert set(domains["zone-b"]["resources"]) == {"db-host-01", "primary-db", "db-storage-01"}
    assert domains["zone-b"]["single_point_of_failure"] is True


def test_blast_radius_and_cascade_from_database(graph):
    blast = blast_radius(graph, "resource:primary-db")
    service_names = {s["name"] for s in blast["affected_services"]}
    assert service_names == {"Identity Service", "Payments Service", "Orders API", "Storefront"}
    assert "Notification Worker" not in service_names
    by_name = {s["name"]: s for s in blast["affected_services"]}
    assert by_name["Identity Service"]["hop"] == 1
    assert by_name["Orders API"]["hop"] == 2
    assert by_name["Storefront"]["hop"] == 3
    assert by_name["Identity Service"]["propagation_probability"] == 1.0
    assert 0 < blast["impact_score"] <= 100
    assert blast["severity"] in ("medium", "high", "critical")

    # A leaf service has no dependents: failing it has no blast radius.
    leaf = blast_radius(graph, "service:worker")
    assert leaf["affected_services"] == []
    assert leaf["impact_score"] == 0
    assert leaf["severity"] == "low"

    # More critical upstream failure has at least as much impact as a downstream one.
    frontend = blast_radius(graph, "service:frontend")
    assert frontend["impact_score"] < blast["impact_score"]

    cascade = cascading_failure(graph, "resource:core-net")
    assert cascade["max_depth"] >= 2
    assert cascade["layers"]
    assert cascade["layers"][0]["hop"] == 1
    assert {n["name"] for n in cascade["layers"][0]["nodes"]} == {"app-host-01", "db-host-01"}


# ------------------------------------------------------------------ simulation
def test_simulation_is_deterministic_and_isolated(graph):
    first = run_fault_simulation(graph, "database_unavailable", "resource", "primary-db", seed=42)
    second = run_fault_simulation(graph, "database_unavailable", "resource", "primary-db", seed=42)
    assert first == second
    assert first["simulated"] is True
    assert first["mode"] == "sandbox"
    assert first["touches_production"] is False
    assert first["isolation"] == "in_memory_copy"
    assert "no production infrastructure was touched" in first["summary"].lower()
    assert first["assumptions"]

    # The sandbox never mutates the graph it was given.
    before = copy.deepcopy({nid: (n.health, n.current_utilization) for nid, n in graph.nodes.items()})
    run_fault_simulation(graph, "cpu_saturation", "resource", "app-host-01", {"intensity": 100})
    after = {nid: (n.health, n.current_utilization) for nid, n in graph.nodes.items()}
    assert before == after


def test_fault_propagation_timeline_and_root_cause(graph):
    result = run_fault_simulation(graph, "database_unavailable", "resource", "primary-db", seed=42)
    affected = {s["name"]: s for s in result["affected_services"]}
    assert set(affected) == {"Identity Service", "Payments Service", "Orders API", "Storefront"}
    assert affected["Identity Service"]["state"] == "down"
    assert affected["Orders API"]["state"] == "degraded"
    assert result["root_cause"]["name"] == "primary-db"
    assert result["suspected_root_causes"][0]["name"] == "primary-db"
    assert result["impact"]["affected_services"] == 4
    assert result["impact"]["critical_services_affected"] == 3
    assert 0 < result["impact"]["availability_estimate_percent"] < 100
    labels = [entry["label"] for entry in result["timeline"]]
    assert labels[0] == "fault_injected"
    assert "impact" in labels and "fault_cleared" in labels and "recovery_estimate" in labels
    ticks = [entry["tick"] for entry in result["timeline"]]
    assert ticks == sorted(ticks)
    assert result["recovery"]["time_to_resolve_minutes"] > 0
    assert result["recovery"]["verification_checks"]
    assert result["recovery"]["sequence"][0]["name"] == "primary-db"


def test_cpu_saturation_severity_threshold(graph):
    high = run_fault_simulation(
        graph, "cpu_saturation", "resource", "app-host-01", {"intensity": 98}, seed=42
    )
    assert high["target"]["name"] == "app-host-01"
    assert {s["name"] for s in high["affected_services"]} == {"Orders API", "Storefront"}
    assert high["impact"]["severity"] in ("high", "critical")
    assert high["bottlenecks"] and high["bottlenecks"][0]["utilization"] == 98.0

    low = run_fault_simulation(
        graph, "cpu_saturation", "resource", "app-host-01", {"intensity": 60}, seed=42
    )
    assert low["affected_services"] == []
    assert low["impact"]["score"] == 0
    assert low["impact"]["severity"] == "none"
    assert "without crossing" in low["summary"] or "0 service(s) affected" in low["summary"]


def test_unknown_fault_and_unsupported_target_are_rejected(graph):
    with pytest.raises(ValueError, match="Unknown fault kind"):
        run_fault_simulation(graph, "meteor_strike", "resource", "primary-db")
    with pytest.raises(ValueError, match="supports targets"):
        run_fault_simulation(graph, "database_unavailable", "failure_domain", "zone-b")
    assert "workload_growth" in FAULT_KINDS


def test_what_if_templates_resolve_on_graph(graph):
    db = resolve_what_if(graph, "database_outage")
    assert db["fault_kind"] == "database_unavailable"
    assert db["target_id"] == "resource:primary-db"
    assert db["question"].endswith("?")

    host = resolve_what_if(graph, "host_failure")
    assert host["fault_kind"] == "dependency_failure"
    assert graph.nodes[host["target_id"]].kind == "host"

    shared = resolve_what_if(graph, "shared_dependency_outage")
    assert shared["target_id"] in {"resource:primary-db", "resource:core-net", "resource:message-queue"}

    network = resolve_what_if(graph, "network_degradation")
    assert network["target_id"] == "resource:core-net"
    assert network["parameters"]["latency_ms"] == 800

    growth = resolve_what_if(graph, "traffic_growth", parameters={"growth_percent": 75})
    assert growth["fault_kind"] == "workload_growth"
    assert growth["parameters"]["growth_percent"] == 75

    custom = resolve_what_if(
        graph, None, fault_kind="app_crash", target_type="service", target_id="service:auth"
    )
    assert custom["fault_kind"] == "app_crash"
    with pytest.raises(ValueError, match="Unknown what-if template"):
        resolve_what_if(graph, "alien_invasion")


def test_workload_growth_template_simulates_capacity_stress(graph):
    resolved = resolve_what_if(graph, "traffic_growth", parameters={"growth_percent": 60})
    result = run_fault_simulation(
        graph,
        resolved["fault_kind"],
        resolved["target_type"],
        resolved["target_id"],
        resolved["parameters"],
        seed=42,
    )
    assert result["scenario"]["fault_kind"] == "workload_growth"
    assert result["target"]["current_utilization"] is not None
    assert result["bottlenecks"]


# ------------------------------------------------------------------ remediation
def test_remediation_comparison_recommends_plan_that_resolves_fault(graph):
    plans = [
        {
            "key": "restart-db",
            "label": "Restart database container",
            "source": "inline",
            "actions": [{"action_type": "restart_container", "target_name": "primary-db"}],
        },
        {
            "key": "restart-auth",
            "label": "Restart identity service",
            "source": "inline",
            "actions": [{"action_type": "restart_service", "target_name": "Identity Service"}],
        },
    ]
    result = simulate_remediation_plans(
        graph, plans, fault_kind="database_unavailable", target_type="resource", target_id="primary-db", seed=42
    )
    assert result["simulated"] is True
    assert result["touches_production"] is False
    by_key = {p["key"]: p for p in result["plans"]}
    assert by_key["restart-db"]["resolves_fault"] is True
    assert by_key["restart-db"]["remediation_success"] is True
    assert by_key["restart-db"]["recovery_verified"] is True
    assert by_key["restart-db"]["transient_downtime_minutes"] == 1
    assert by_key["restart-db"]["time_to_resolve_minutes"] < result["baseline"]["time_to_resolve_minutes"]
    assert by_key["restart-auth"]["resolves_fault"] is False
    assert by_key["restart-auth"]["remediation_success"] is False
    assert result["recommendation"]["plan_key"] == "restart-db"
    assert result["ranking"][0] == "restart-db"
    assert result["baseline"]["affected_services"]
    assert by_key["restart-db"]["availability_improvement_percent"] > 0
    assert by_key["restart-db"]["rollback"]["reversible"] is True


def test_remediation_scale_and_cache_actions_have_no_downtime(graph):
    scale = simulate_remediation_plans(
        graph,
        [
            {
                "key": "scale-host",
                "label": "Scale host",
                "actions": [{"action_type": "scale_service", "target_name": "app-host-01"}],
            }
        ],
        fault_kind="cpu_saturation",
        target_type="resource",
        target_id="app-host-01",
        parameters={"intensity": 98},
        seed=42,
    )["plans"][0]
    assert scale["resolves_fault"] is True
    assert scale["transient_downtime_minutes"] == 0
    assert scale["expected_availability_percent"] > scale["baseline_availability_percent"]

    clear = simulate_remediation_plans(
        graph,
        [
            {
                "key": "clear-disk",
                "label": "Clear temp cache",
                "actions": [{"action_type": "clear_temp_cache", "target_name": "db-storage-01"}],
            }
        ],
        fault_kind="disk_exhaustion",
        target_type="resource",
        target_id="db-storage-01",
        parameters={"intensity": 99},
        seed=42,
    )["plans"][0]
    assert clear["resolves_fault"] is True
    assert clear["transient_downtime_minutes"] == 0
    assert clear["rollback"]["data_loss_potential"] == "low"
    assert any("Data loss potential" in risk for risk in clear["risks"])

    with pytest.raises(ValueError, match="at least one"):
        simulate_remediation_plans(graph, [], fault_kind="app_crash", target_type="service", target_id="service:auth")


# ------------------------------------------------------------------ evaluation
def test_evaluation_suite_is_deterministic_and_separate_from_production():
    first = run_evaluation_suite(seed=42)
    second = run_evaluation_suite(seed=42)
    assert first == second
    assert first["simulated"] is True
    assert first["production_metrics"] is False
    aggregate = first["aggregate"]
    assert aggregate["scenario_count"] == 5
    assert aggregate["passed"] == 5 and aggregate["failed"] == 0
    assert aggregate["detection_accuracy"] == 1.0
    assert aggregate["correlation_accuracy"] == 1.0
    assert aggregate["root_cause_top1_accuracy"] == 1.0
    assert aggregate["blast_radius_accuracy"] >= 0.75
    assert aggregate["remediation_success_rate"] == 1.0
    assert aggregate["recovery_verification_rate"] == 1.0
    assert aggregate["mean_time_to_detect_seconds"] > 0
    assert aggregate["mean_time_to_resolve_seconds"] > 0
    for scenario in first["scenarios"]:
        metrics = scenario["metrics"]
        assert metrics["production_metrics"] is False
        assert metrics["simulated"] is True
        assert 0.0 <= metrics["detection_accuracy"] <= 1.0
        assert metrics["false_alerts"] == 0
        assert metrics["correlation_clusters"] == 1
        assert metrics["root_cause_rank"] is not None and metrics["root_cause_rank"] <= 3
        assert 0.0 <= metrics["blast_radius_precision"] <= 1.0
        assert scenario["expected"]["affected_services"] == sorted(
            scenario["observed"]["affected_services"]
        ), scenario["scenario_key"]


# ------------------------------------------------------------------ DB-backed service + API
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


def _service(client, auth, name: str, tier: str = "critical") -> dict:
    response = client.post(
        f"{API}/services",
        json={
            "name": name,
            "description": "Service for twin tests",
            "environment": "production",
            "tier": tier,
            "owner": "Test Team",
            "simulation_profile": "stable",
            "monitoring_enabled": True,
            "monitoring_source": "simulated",
        },
        headers=auth,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _resource(client, auth, name: str, kind: str, **overrides) -> dict:
    payload = {"name": name, "kind": kind, "baseline_utilization": 55.0}
    payload.update(overrides)
    response = client.post(f"{API}/twin/resources", json=payload, headers=auth)
    assert response.status_code == 201, response.text
    return response.json()


def _counts(db) -> dict:
    return {
        "samples": db.scalar(select(func.count()).select_from(TelemetrySample)),
        "alerts": db.scalar(select(func.count()).select_from(Alert)),
        "incidents": db.scalar(select(func.count()).select_from(Incident)),
        "execution_runs": db.scalar(select(func.count()).select_from(ExecutionRun)),
    }


def test_api_twin_simulation_workflow_never_touches_production_tables(client, auth, db):
    api_service = _service(client, auth, "shop-api", tier="critical")
    host = _resource(
        client, auth, "shop-api-host", "host", service_id=api_service["id"],
        failure_domain="zone-a", criticality="high", baseline_utilization=55.0,
    )
    database = _resource(
        client, auth, "shop-db", "database", service_id=api_service["id"],
        failure_domain="zone-b", criticality="critical", baseline_utilization=70.0,
    )
    disk = _resource(client, auth, "shop-db-disk", "storage", failure_domain="zone-b", baseline_utilization=60.0)
    network = _resource(client, auth, "shop-net", "network", failure_domain="shared", baseline_utilization=40.0)

    dep = client.post(
        f"{API}/twin/dependencies",
        json={"source_resource_id": database["id"], "target_resource_id": disk["id"], "dependency_type": "storage"},
        headers=auth,
    )
    assert dep.status_code == 201, dep.text
    assert dep.json()["source_name"] == "shop-db"
    for source in (host["id"], database["id"]):
        resp = client.post(
            f"{API}/twin/dependencies",
            json={"source_resource_id": source, "target_resource_id": network["id"], "dependency_type": "network"},
            headers=auth,
        )
        assert resp.status_code == 201, resp.text
    duplicate = client.post(
        f"{API}/twin/dependencies",
        json={"source_resource_id": database["id"], "target_resource_id": disk["id"], "dependency_type": "storage"},
        headers=auth,
    )
    assert duplicate.status_code == 409

    before = _counts(db)

    sync = client.post(f"{API}/twin/resources/sync", headers=auth)
    assert sync.status_code == 200, sync.text
    assert sync.json()["resources_created"] == 0

    topology = client.get(f"{API}/twin/topology", headers=auth)
    assert topology.status_code == 200, topology.text
    topo = topology.json()
    assert topo["summary"]["services"] >= 1
    assert topo["summary"]["resources"] == 4
    assert topo["summary"]["simulated_resources"] == 0
    assert topo["edges"]

    impact = client.get(
        f"{API}/twin/topology/impact",
        params={"target_id": "shop-db", "target_type": "resource"},
        headers=auth,
    )
    assert impact.status_code == 200, impact.text
    impact_body = impact.json()
    assert impact_body["blast_radius"]["counts"]["services"] >= 1
    assert impact_body["cascading_failure"]["layers"]

    catalog = client.get(f"{API}/twin/catalog", headers=auth)
    assert catalog.status_code == 200
    assert catalog.json()["simulation_mode"] == "sandbox"
    assert any(f["kind"] == "database_unavailable" for f in catalog.json()["faults"])
    assert any(t["key"] == "database_outage" for t in catalog.json()["what_if_templates"])

    what_if = client.post(f"{API}/twin/what-if", json={"template": "database_outage"}, headers=auth)
    assert what_if.status_code == 200, what_if.text
    what_if_body = what_if.json()
    assert what_if_body["simulated"] is True
    assert what_if_body["saved"] is True
    assert what_if_body["template"] == "database_outage"
    assert "shop-api" in {s["name"] for s in what_if_body["affected_services"]}

    sim = client.post(
        f"{API}/twin/simulations",
        json={
            "fault_kind": "cpu_saturation",
            "target_type": "resource",
            "target_id": "shop-api-host",
            "parameters": {"intensity": 98},
            "seed": 7,
            "save_as_scenario": True,
            "name": "Host CPU saturation drill",
        },
        headers=auth,
    )
    assert sim.status_code == 201, sim.text
    run = sim.json()
    assert run["simulated"] is True and run["mode"] == "sandbox"
    assert run["status"] == "completed"
    assert run["result"]["scenario"]["seed"] == 7
    assert "shop-api" in {s["name"] for s in run["result"]["affected_services"]}
    assert run["scenario_id"] is not None

    history = client.get(f"{API}/twin/simulations", headers=auth)
    assert history.status_code == 200
    assert len(history.json()) == 2
    fetched = client.get(f"{API}/twin/simulations/{run['id']}", headers=auth)
    assert fetched.status_code == 200 and fetched.json()["id"] == run["id"]

    scenarios = client.get(f"{API}/twin/scenarios", headers=auth)
    assert scenarios.status_code == 200 and len(scenarios.json()) == 1

    compare = client.post(
        f"{API}/twin/remediation/compare",
        json={
            "actions": [{"action_type": "scale_service", "target_resource_id": host["id"]}],
            "label": "Scale the API host",
            "fault_kind": "cpu_saturation",
            "target_type": "resource",
            "target_id": "shop-api-host",
            "parameters": {"intensity": 98},
            "seed": 7,
        },
        headers=auth,
    )
    assert compare.status_code == 200, compare.text
    comparison = compare.json()
    assert comparison["simulated"] is True
    assert comparison["plans"][0]["resolves_fault"] is True
    assert comparison["recommendation"]["plan_key"] == "custom"
    assert comparison["plans"][0]["transient_downtime_minutes"] == 0

    evaluations = client.post(f"{API}/twin/evaluations/run", json={"seed": 42}, headers=auth)
    assert evaluations.status_code == 200, evaluations.text
    eval_body = evaluations.json()
    assert eval_body["aggregate"]["passed"] == 5
    assert eval_body["production_metrics"] is False
    assert len(eval_body["evaluation_ids"]) == 5
    stored = client.get(f"{API}/twin/evaluations", headers=auth)
    assert stored.status_code == 200
    rows = stored.json()
    assert len(rows) == 5
    assert all(row["production_metrics"] is False and row["simulated"] is True for row in rows)

    capacity = client.get(
        f"{API}/twin/capacity",
        params={"growth_percent": 40, "horizon_days": 30},
        headers=auth,
    )
    assert capacity.status_code == 200, capacity.text
    cap = capacity.json()
    assert cap["advisory"] is True
    entries = {e["name"]: e for e in cap["entries"]}
    assert entries["shop-api-host"]["projected_utilization"] == pytest.approx(55.0 * 1.4, abs=0.01)
    assert entries["shop-api-host"]["headroom_percent"] == pytest.approx(100 - 77.0, abs=0.01)
    heavy = client.get(
        f"{API}/twin/capacity",
        params={"growth_percent": 90, "horizon_days": 30},
        headers=auth,
    ).json()
    heavy_entries = {e["name"]: e for e in heavy["entries"]}
    assert heavy_entries["shop-api-host"]["projected_utilization"] >= 100
    assert heavy_entries["shop-api-host"]["status"] == "critical"
    assert heavy["bottlenecks"]
    assert heavy["recommendations"]

    overview = client.get(f"{API}/twin/overview", headers=auth)
    assert overview.status_code == 200
    overview_body = overview.json()
    assert overview_body["counts"]["resources"] == 4
    assert overview_body["counts"]["dependencies"] == 3
    assert overview_body["latest_evaluation"]["aggregate"]["passed"] == 5

    # None of the simulation activity may write telemetry, alerts, incidents or execution runs.
    assert _counts(db) == before


def test_api_rbac_viewer_reads_but_cannot_simulate_or_edit(client, auth, db):
    _resource(client, auth, "rbac-host", "host")
    viewer = _user(db, "twin-viewer@example.com", "viewer")
    headers = _login(client, viewer.email)
    assert client.get(f"{API}/twin/topology", headers=headers).status_code == 200
    assert client.get(f"{API}/twin/catalog", headers=headers).status_code == 200
    assert client.get(f"{API}/twin/capacity", headers=headers).status_code == 200
    denied = client.post(
        f"{API}/twin/simulations",
        json={"fault_kind": "dependency_failure", "target_type": "resource", "target_id": "rbac-host"},
        headers=headers,
    )
    assert denied.status_code == 403
    denied_write = client.post(
        f"{API}/twin/resources", json={"name": "viewer-host", "kind": "host"}, headers=headers
    )
    assert denied_write.status_code == 403
    denied_eval = client.post(f"{API}/twin/evaluations/run", json={"seed": 1}, headers=headers)
    assert denied_eval.status_code == 403
    assert client.get(f"{API}/twin/topology").status_code == 401


def test_model_backed_capacity_uses_twin_resources(db):
    from app.models.twin import TwinResource

    resource = TwinResource(
        name="capacity-host-01",
        kind="host",
        environment="production",
        failure_domain="zone-a",
        capacity=100.0,
        capacity_unit="percent",
        baseline_utilization=80.0,
        criticality="high",
    )
    simulated = TwinResource(
        name="sandbox-host-01",
        kind="host",
        environment="sandbox",
        failure_domain="sandbox",
        capacity=100.0,
        capacity_unit="percent",
        baseline_utilization=95.0,
        criticality="low",
        is_simulated=True,
    )
    db.add_all([resource, simulated])
    db.commit()

    graph = build_twin_graph(db)
    report = assess_capacity(db, graph, growth_percent=25, horizon_days=30)
    names = {entry["name"] for entry in report["entries"]}
    assert "capacity-host-01" in names
    assert "sandbox-host-01" not in names  # sandbox-only resources are reported separately
    entry = next(e for e in report["entries"] if e["name"] == "capacity-host-01")
    assert entry["projected_utilization"] == pytest.approx(100.0, abs=0.01)
    assert entry["status"] == "critical"
    assert report["simulated_entries"][0]["name"] == "sandbox-host-01"
    assert report["bottlenecks"]
    assert any("capacity-host-01" in rec for rec in report["recommendations"])

    default_target = blast_radius(graph, resource_node_id(resource.id))
    assert default_target["source"]["name"] == "capacity-host-01"
    assert default_target["affected_services"] == []
