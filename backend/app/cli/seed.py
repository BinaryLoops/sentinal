"""Create the initial admin user and optional demo services.

Usage (from backend/, with the virtualenv active):
    python -m app.cli.seed
    python -m app.cli.seed --email ops@example.com --password 'a-strong-password' --no-demo-services
"""

import argparse
import os
import sys

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import hash_password
from app.models.enums import (
    ServiceEnvironment,
    ServiceTier,
    SimulationProfile,
)
from app.models.monitoring import MonitoringSetting
from app.models.service import Service
from app.models.user import User
from app.repositories.services import ServiceRepository
from app.repositories.users import UserRepository
from app.db.session import SessionLocal

DEFAULT_EMAIL = "admin@sentinel.local"
DEFAULT_PASSWORD = "sentinel-demo"

DEMO_SERVICES: list[dict] = [
    {
        "name": "checkout-api",
        "description": "Customer checkout API. Demo service driven by the simulated monitoring profile.",
        "environment": ServiceEnvironment.production,
        "tier": ServiceTier.critical,
        "owner": "Payments Platform",
        "endpoint_url": "https://checkout-api.demo.invalid/health",
        "simulation_profile": SimulationProfile.stable,
    },
    {
        "name": "payments-worker",
        "description": "Background payment processing worker. Demo service with a degraded simulation profile.",
        "environment": ServiceEnvironment.production,
        "tier": ServiceTier.high,
        "owner": "Payments Platform",
        "endpoint_url": "https://payments-worker.demo.invalid/health",
        "simulation_profile": SimulationProfile.degraded,
    },
    {
        "name": "customer-portal",
        "description": "Self-service customer portal. Demo service with a flapping simulation profile.",
        "environment": ServiceEnvironment.staging,
        "tier": ServiceTier.standard,
        "owner": "Web Experience",
        "endpoint_url": "https://customer-portal.demo.invalid/health",
        "simulation_profile": SimulationProfile.flapping,
    },
    {
        "name": "reporting-service",
        "description": "Internal reporting API. Demo service with a random simulation profile.",
        "environment": ServiceEnvironment.demo,
        "tier": ServiceTier.standard,
        "owner": "IT Operations",
        "endpoint_url": None,
        "simulation_profile": SimulationProfile.random,
    },
]


def seed_admin(db: Session, email: str, password: str, full_name: str) -> tuple[User, bool]:
    users = UserRepository(db)
    existing = users.get_by_email(email)
    if existing is not None:
        return existing, False
    from app.core.tenancy import DEFAULT_ORGANIZATION_ID, DEFAULT_ORGANIZATION_NAME, DEFAULT_ORGANIZATION_SLUG
    from app.models.security import Organization, OrganizationMembership

    if db.get(Organization, DEFAULT_ORGANIZATION_ID) is None:
        db.add(
            Organization(
                id=DEFAULT_ORGANIZATION_ID,
                name=DEFAULT_ORGANIZATION_NAME,
                slug=DEFAULT_ORGANIZATION_SLUG,
                is_platform=True,
            )
        )
        db.flush()
    user = User(
        email=email.strip().lower(),
        full_name=full_name,
        hashed_password=hash_password(password),
        role="admin",
        is_active=True,
        organization_id=DEFAULT_ORGANIZATION_ID,
    )
    users.add(user)
    db.flush()
    db.add(OrganizationMembership(user_id=user.id, organization_id=DEFAULT_ORGANIZATION_ID, role="admin"))
    db.flush()
    return user, True


def seed_demo_services(db: Session, created_by: User) -> tuple[int, int]:
    services = ServiceRepository(db)
    created = 0
    skipped = 0
    for spec in DEMO_SERVICES:
        if services.get_by_name(spec["name"]) is not None:
            skipped += 1
            continue
        services.add(
            Service(
                **spec,
                monitoring_enabled=True,
                monitoring_source="simulated",
                created_by=created_by.id,
            )
        )
        created += 1
    db.flush()
    return created, skipped


def ensure_monitoring_settings(db: Session) -> MonitoringSetting:
    setting = db.get(MonitoringSetting, 1)
    if setting is None:
        cfg = get_settings()
        setting = MonitoringSetting(
            id=1,
            enabled=cfg.simulator_default_enabled,
            interval_seconds=cfg.simulator_default_interval_seconds,
        )
        db.add(setting)
        db.flush()
    return setting


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed the SENTINEL database.")
    parser.add_argument("--email", default=os.environ.get("SEED_ADMIN_EMAIL", DEFAULT_EMAIL))
    parser.add_argument(
        "--password", default=os.environ.get("SEED_ADMIN_PASSWORD", DEFAULT_PASSWORD)
    )
    parser.add_argument("--name", default="SENTINEL Admin")
    parser.add_argument(
        "--no-demo-services",
        action="store_true",
        help="Only create the admin user and monitoring settings.",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    if len(args.password) < 8:
        print("Password must be at least 8 characters.", file=sys.stderr)
        return 2
    if settings.app_env == "production" and args.password == DEFAULT_PASSWORD:
        print("Refusing to use the demo password when APP_ENV=production.", file=sys.stderr)
        return 2

    db = SessionLocal()
    try:
        user, user_created = seed_admin(db, args.email, args.password, args.name)
        service_created = service_skipped = 0
        if not args.no_demo_services:
            service_created, service_skipped = seed_demo_services(db, user)
        ensure_monitoring_settings(db)
        db.commit()
    finally:
        db.close()

    print(f"Admin user: {'created' if user_created else 'already existed'} ({user.email})")
    if args.no_demo_services:
        print("Demo services: skipped (--no-demo-services)")
    else:
        print(f"Demo services: {service_created} created, {service_skipped} already existed")
    print("Monitoring settings: ready")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
