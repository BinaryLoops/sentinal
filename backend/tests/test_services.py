import uuid

from tests.conftest import API, create_service


def test_register_service_defaults_and_validation(client, auth):
    service = create_service(client, auth, name="  orders   api  ", monitoring_source=None)
    assert service["name"] == "orders api"
    assert service["status"] == "unknown"
    # Milestone 2: services without an endpoint_url and without an explicit source default to 'none'.
    assert service["monitoring_source"] == "none"
    assert service["monitoring_enabled"] is True
    assert service["endpoint_url"] is None
    uuid.UUID(service["id"])


def test_register_duplicate_name_conflicts_case_insensitive(client, auth):
    create_service(client, auth, name="checkout-api")
    response = client.post(
        f"{API}/services",
        json={"name": "Checkout-API", "description": "dup"},
        headers=auth,
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"


def test_register_validation_errors(client, auth):
    short = client.post(f"{API}/services", json={"name": "x"}, headers=auth)
    assert short.status_code == 422
    assert short.json()["error"]["details"][0]["field"] == "name"

    bad_url = client.post(
        f"{API}/services",
        json={"name": "valid-name", "endpoint_url": "ftp://not-http"},
        headers=auth,
    )
    assert bad_url.status_code == 422
    assert bad_url.json()["error"]["details"][0]["field"] == "endpoint_url"

    bad_profile = client.post(
        f"{API}/services",
        json={"name": "valid-name", "simulation_profile": "chaos"},
        headers=auth,
    )
    assert bad_profile.status_code == 422


def test_list_filter_search_and_detail(client, auth):
    first = create_service(client, auth, name="checkout-api", environment="production")
    create_service(client, auth, name="customer-portal", environment="staging", tier="standard")
    create_service(client, auth, name="reporting", environment="demo", owner="Data Team")

    all_services = client.get(f"{API}/services", headers=auth).json()
    assert all_services["total"] == 3

    staging = client.get(f"{API}/services?environment=staging", headers=auth).json()
    assert [s["name"] for s in staging["items"]] == ["customer-portal"]

    search = client.get(f"{API}/services?q=data", headers=auth).json()
    assert [s["name"] for s in search["items"]] == ["reporting"]

    detail = client.get(f"{API}/services/{first['id']}", headers=auth)
    assert detail.status_code == 200
    body = detail.json()
    assert body["recent_checks"] == []
    assert body["open_alert_count"] == 0
    assert body["active_incident_count"] == 0

    missing = client.get(f"{API}/services/{uuid.uuid4()}", headers=auth)
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


def test_update_service_and_conflict(client, auth):
    first = create_service(client, auth, name="checkout-api")
    create_service(client, auth, name="billing-api")

    updated = client.patch(
        f"{API}/services/{first['id']}",
        json={"owner": "SRE", "simulation_profile": "outage", "monitoring_enabled": False},
        headers=auth,
    )
    assert updated.status_code == 200
    assert updated.json()["owner"] == "SRE"
    assert updated.json()["simulation_profile"] == "outage"
    assert updated.json()["monitoring_enabled"] is False
    assert updated.json()["name"] == "checkout-api"

    duplicate = client.patch(
        f"{API}/services/{first['id']}", json={"name": "billing-api"}, headers=auth
    )
    assert duplicate.status_code == 409

    cleared = client.patch(
        f"{API}/services/{first['id']}", json={"endpoint_url": ""}, headers=auth
    )
    assert cleared.status_code == 200
    assert cleared.json()["endpoint_url"] is None

    null_non_nullable = client.patch(
        f"{API}/services/{first['id']}", json={"environment": None}, headers=auth
    )
    assert null_non_nullable.status_code == 200
    assert null_non_nullable.json()["environment"] == "production"


def test_delete_service(client, auth):
    service = create_service(client, auth, name="temporary-api")
    deleted = client.delete(f"{API}/services/{service['id']}", headers=auth)
    assert deleted.status_code == 204
    assert client.get(f"{API}/services/{service['id']}", headers=auth).status_code == 404
    assert client.get(f"{API}/services", headers=auth).json()["total"] == 0
