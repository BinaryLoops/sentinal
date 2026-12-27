from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.integrations.interfaces import PLANNED_SOURCES
from app.models.enums import ServiceEnvironment, ServiceStatus
from app.models.service import Service
from app.repositories.monitoring import MonitoringRepository
from app.repositories.telemetry import TelemetryRepository
from app.schemas.dashboard import (
    EnvironmentGroup,
    InfrastructureOverview,
    MonitoringSourceRead,
)
from app.services.telemetry_service import TelemetryService


class InfrastructureService:
    def __init__(self, db: Session):
        self.db = db
        self.monitoring = MonitoringRepository(db)
        self.telemetry = TelemetryRepository(db)

    async def overview(self) -> InfrastructureOverview:
        cfg = get_settings()
        setting = self.monitoring.get_settings()
        self.db.commit()
        status = await TelemetryService(self.db).status()
        counts = self.telemetry.status_counts()

        if status.prometheus_configured:
            prometheus_status = "connected" if status.prometheus_reachable else "unavailable"
            if status.prometheus_reachable:
                detail = (
                    f"Connected to {status.prometheus_url}. Collecting real telemetry for "
                    f"{counts['enabled']} enabled target(s); last collection "
                    f"{status.last_collection_at.isoformat() if status.last_collection_at else 'not yet run'}."
                )
            else:
                detail = (
                    f"Prometheus at {status.prometheus_url} is not reachable: "
                    f"{status.prometheus_error or 'unknown error'}. Targets are reported as unknown."
                )
        else:
            prometheus_status = "not_configured"
            detail = (
                "No Prometheus server is connected. Set PROMETHEUS_URL (docker compose starts "
                "Prometheus for you) to collect real infrastructure telemetry."
            )

        summary = status.last_collection_summary or {}
        collector = MonitoringSourceRead(
            key="sentinel_collector",
            name="SENTINEL telemetry collector",
            kind="collector",
            status="active" if status.enabled else "paused",
            detail=(
                f"Queries Prometheus every {status.interval_seconds}s, probes service endpoints and "
                f"raises service alerts. Last run: {summary.get('samples_written', 0)} samples written, "
                f"{summary.get('errors', []) and 'errors reported' or 'no errors'}."
                if status.last_collection_summary
                else f"Queries Prometheus every {status.interval_seconds}s, probes service endpoints and "
                "raises service alerts. No collection has run yet."
            ),
            simulated=False,
            interval_seconds=status.interval_seconds,
        )
        alertmanager = MonitoringSourceRead(
            key="alertmanager",
            name="Alertmanager webhook",
            kind="alerts",
            status="configured" if cfg.alertmanager_webhook_token.strip() else "not_configured",
            detail=(
                "Receives Prometheus alert rules routed by Alertmanager at "
                "/api/v1/integrations/alertmanager/webhook."
                if cfg.alertmanager_webhook_token.strip()
                else "Set ALERTMANAGER_WEBHOOK_TOKEN to accept alerts routed by Alertmanager."
            ),
            simulated=False,
        )
        simulator = MonitoringSourceRead(
            key="demo_simulator",
            name="Demo Monitoring Simulator (legacy)",
            kind="simulated",
            status="active" if setting.enabled else "paused",
            detail=(
                "Legacy demo mode: runs synthetic health checks for services on the 'simulated' "
                "monitoring source. These values are demo data, not live infrastructure telemetry."
            ),
            simulated=True,
            interval_seconds=setting.interval_seconds,
            last_sweep_at=setting.last_sweep_at,
        )
        sources = [
            prometheus_source(
                prometheus_status,
                status.prometheus_url,
                detail,
                interval_seconds=status.interval_seconds,
                last_collection_at=status.last_collection_at,
            ),
            collector,
            alertmanager,
            simulator,
        ]
        sources += [MonitoringSourceRead(**item) for item in PLANNED_SOURCES]

        services = list(self.db.scalars(select(Service)).all())
        groups: list[EnvironmentGroup] = []
        for environment in ServiceEnvironment:
            members = [s for s in services if s.environment == environment]
            if not members:
                continue
            groups.append(
                EnvironmentGroup(
                    environment=environment.value,
                    total_services=len(members),
                    healthy=sum(1 for s in members if s.status == ServiceStatus.healthy),
                    degraded=sum(1 for s in members if s.status == ServiceStatus.degraded),
                    down=sum(1 for s in members if s.status == ServiceStatus.down),
                    unknown=sum(1 for s in members if s.status == ServiceStatus.unknown),
                )
            )

        return InfrastructureOverview(
            generated_at=datetime.now(timezone.utc),
            simulated=(not status.prometheus_configured) and setting.enabled,
            sources=sources,
            environments=groups,
        )


def prometheus_source(
    status: str,
    url: str,
    detail: str,
    *,
    interval_seconds: int | None = None,
    last_collection_at: datetime | None = None,
) -> MonitoringSourceRead:
    return MonitoringSourceRead(
        key="prometheus",
        name="Prometheus",
        kind="metrics",
        status=status,
        detail=detail,
        simulated=False,
        interval_seconds=interval_seconds if url else None,
        last_sweep_at=last_collection_at,
    )
