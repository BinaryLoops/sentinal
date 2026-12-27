import os

import pytest

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://sentinel:sentinel@localhost:5432/sentinel_test",
)

# Must be set before any app module is imported, because settings and the engine are created at import time.
os.environ["APP_ENV"] = "test"
os.environ["SIMULATOR_RUN_BACKGROUND"] = "false"
# Existing simulator tests exercise the explicit legacy demo mode (off by default in real deploys).
os.environ["SIMULATOR_DEFAULT_ENABLED"] = "true"
os.environ["DATABASE_URL"] = TEST_DATABASE_URL

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

import app.models  # noqa: E402,F401
from app.core.security import hash_password  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models.user import User  # noqa: E402

API = "/api/v1"


@pytest.fixture(scope="session", autouse=True)
def _schema():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


@pytest.fixture(autouse=True)
def _reset_db(_schema):
    from app.core.tenancy import DEFAULT_ORGANIZATION_ID, DEFAULT_ORGANIZATION_NAME, DEFAULT_ORGANIZATION_SLUG
    from app.security.middleware import limiter

    with engine.begin() as conn:
        # Organizations are the tenant root: TRUNCATE ... CASCADE clears every tenant-scoped table.
        conn.execute(
            text(
                "TRUNCATE TABLE organizations, monitoring_settings, telemetry_settings, "
                "orchestration_settings RESTART IDENTITY CASCADE"
            )
        )
        conn.execute(
            text(
                "INSERT INTO organizations (id, name, slug, is_platform, settings) "
                "VALUES (:id, :name, :slug, false, '{}')"
            ),
            {"id": DEFAULT_ORGANIZATION_ID, "name": DEFAULT_ORGANIZATION_NAME, "slug": DEFAULT_ORGANIZATION_SLUG},
        )
    limiter.reset()
    yield


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def admin(db):
    user = User(
        email="admin@sentinel.local",
        full_name="Test Admin",
        hashed_password=hash_password("sentinel-demo"),
        role="admin",
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def auth(client, admin):
    response = client.post(
        f"{API}/auth/login", json={"email": "admin@sentinel.local", "password": "sentinel-demo"}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def create_service(client, auth, name="checkout-api", **overrides):
    payload = {
        "name": name,
        "description": "Service created by the test suite",
        "environment": "production",
        "tier": "critical",
        "owner": "Test Team",
        "simulation_profile": "stable",
        "monitoring_enabled": True,
        # Legacy simulator tests opt in explicitly; new services default to real telemetry sources.
        "monitoring_source": "simulated",
    }
    payload.update(overrides)
    response = client.post(f"{API}/services", json=payload, headers=auth)
    assert response.status_code == 201, response.text
    return response.json()


def run_sweep(client, auth):
    response = client.post(f"{API}/monitoring/sweep", headers=auth)
    assert response.status_code == 200, response.text
    return response.json()


def force_check(monkeypatch, status, message="Simulated check: forced by test", response_time_ms=120):
    from app.models.enums import ServiceStatus
    from app.services import monitoring_service
    from app.services.alert_engine import SimulatedCheck

    def fake_check(service, rng=None):
        return SimulatedCheck(
            status=ServiceStatus(status),
            response_time_ms=response_time_ms,
            message=message,
        )

    monkeypatch.setattr(monitoring_service, "simulate_health_check", fake_check)
