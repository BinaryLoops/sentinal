API = "/api/v1"


def test_liveness_and_readiness(client):
    live = client.get("/api/health")
    assert live.status_code == 200
    assert live.json()["status"] == "ok"
    assert live.json()["service"] == "sentinel-api"

    ready = client.get("/api/health/ready")
    assert ready.status_code == 200
    assert ready.json() == {
        "status": "ready",
        "database": "ok",
        "timestamp": ready.json()["timestamp"],
    }


def test_protected_endpoint_requires_token(client):
    response = client.get(f"{API}/services")
    assert response.status_code == 401
    assert response.json() == {
        "error": {"code": "unauthorized", "message": "Not authenticated", "details": None}
    }


def test_login_rejects_wrong_password(client, admin):
    response = client.post(
        f"{API}/auth/login", json={"email": "admin@sentinel.local", "password": "wrong"}
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


def test_login_rejects_unknown_email(client):
    response = client.post(
        f"{API}/auth/login", json={"email": "nobody@sentinel.local", "password": "sentinel-demo"}
    )
    assert response.status_code == 401
    assert response.json()["error"]["message"] == "Invalid email or password"


def test_login_validation_error_shape(client):
    response = client.post(f"{API}/auth/login", json={"email": "not-an-email", "password": "x"})
    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["details"][0]["field"] == "email"


def test_login_and_me(client, admin):
    response = client.post(
        f"{API}/auth/login", json={"email": "ADMIN@sentinel.local", "password": "sentinel-demo"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] > 0
    assert body["user"]["email"] == "admin@sentinel.local"
    assert "hashed_password" not in body["user"]

    me = client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200
    assert me.json()["email"] == "admin@sentinel.local"


def test_invalid_and_missing_tokens(client):
    bad = client.get(f"{API}/auth/me", headers={"Authorization": "Bearer not-a-token"})
    assert bad.status_code == 401
    assert bad.json()["error"]["message"] == "Invalid access token"

    missing = client.get(f"{API}/auth/me")
    assert missing.status_code == 401


def test_inactive_user_cannot_login(client, admin, db):
    admin.is_active = False
    db.commit()
    response = client.post(
        f"{API}/auth/login", json={"email": "admin@sentinel.local", "password": "sentinel-demo"}
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


def test_unknown_route_uses_error_shape(client):
    response = client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
