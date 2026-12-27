from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.alert import Alert
from app.models.enums import (
    AlertSeverity,
    AlertStatus,
    IncidentStatus,
    ServiceStatus,
)
from app.models.incident import Incident
from app.models.service import Service
from app.repositories.alerts import AlertRepository
from app.repositories.incidents import IncidentRepository
from app.core.config import get_settings
from app.repositories.monitoring import MonitoringRepository
from app.repositories.telemetry import TelemetryRepository
from app.schemas.alert import AlertRead
from app.schemas.dashboard import (
    ActivityBucket,
    AlertCounts,
    DashboardSummary,
    IncidentCounts,
    MonitoringSummary,
    ServiceCounts,
)
from app.schemas.incident import IncidentRead
from app.services.incident_rules import TERMINAL_STATUSES

ACTIVITY_BUCKETS = 12


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DashboardService:
    def __init__(self, db: Session):
        self.db = db
        self.alerts = AlertRepository(db)
        self.incidents = IncidentRepository(db)
        self.monitoring = MonitoringRepository(db)

    def summary(self, window_hours: int = 24) -> DashboardSummary:
        now = utcnow()

        # ---- services
        service_by_status = {status: 0 for status in ServiceStatus}
        for status, count in self.db.execute(
            select(Service.status, func.count()).group_by(Service.status)
        ).all():
            service_by_status[status] = count
        monitored = (
            self.db.scalar(
                select(func.count()).select_from(Service).where(Service.monitoring_enabled.is_(True))
            )
            or 0
        )

        # ---- alerts
        alert_by_status = {status: 0 for status in AlertStatus}
        for status, count in self.db.execute(
            select(Alert.status, func.count()).group_by(Alert.status)
        ).all():
            alert_by_status[status] = count
        alert_by_severity = {severity: 0 for severity in AlertSeverity}
        for severity, count in self.db.execute(
            select(Alert.severity, func.count()).group_by(Alert.severity)
        ).all():
            alert_by_severity[severity] = count
        open_by_severity = {severity: 0 for severity in AlertSeverity}
        for severity, count in self.db.execute(
            select(Alert.severity, func.count())
            .where(Alert.status == AlertStatus.open)
            .group_by(Alert.severity)
        ).all():
            open_by_severity[severity] = count

        # ---- incidents
        incident_by_status = {status: 0 for status in IncidentStatus}
        for status, count in self.db.execute(
            select(Incident.status, func.count()).group_by(Incident.status)
        ).all():
            incident_by_status[status] = count
        active_incidents = sum(
            count for status, count in incident_by_status.items() if status not in TERMINAL_STATUSES
        )
        active_by_severity = {severity: 0 for severity in AlertSeverity}
        for severity, count in self.db.execute(
            select(Incident.severity, func.count())
            .where(Incident.status.notin_(list(TERMINAL_STATUSES)))
            .group_by(Incident.severity)
        ).all():
            active_by_severity[severity] = count

        # ---- activity timeline from stored records
        window_start = now - timedelta(hours=window_hours)
        bucket_seconds = (window_hours * 3600) / ACTIVITY_BUCKETS
        alert_times = self.db.scalars(
            select(Alert.created_at).where(Alert.created_at >= window_start)
        ).all()
        incident_times = self.db.scalars(
            select(Incident.created_at).where(Incident.created_at >= window_start)
        ).all()
        alert_counts = [0] * ACTIVITY_BUCKETS
        incident_counts = [0] * ACTIVITY_BUCKETS
        for ts in alert_times:
            idx = min(int((ts - window_start).total_seconds() // bucket_seconds), ACTIVITY_BUCKETS - 1)
            if idx >= 0:
                alert_counts[idx] += 1
        for ts in incident_times:
            idx = min(int((ts - window_start).total_seconds() // bucket_seconds), ACTIVITY_BUCKETS - 1)
            if idx >= 0:
                incident_counts[idx] += 1
        activity = [
            ActivityBucket(
                bucket_start=window_start + timedelta(seconds=bucket_seconds * index),
                alerts_created=alert_counts[index],
                incidents_created=incident_counts[index],
            )
            for index in range(ACTIVITY_BUCKETS)
        ]

        recent_alerts, _ = self.alerts.list(limit=5)
        recent_incidents, _ = self.incidents.list(limit=5)

        setting = self.monitoring.get_settings()
        telemetry_setting = TelemetryRepository(self.db).settings()
        self.db.commit()
        cfg = get_settings()
        if cfg.prometheus_configured:
            primary_source = "prometheus"
        elif setting.enabled:
            primary_source = "demo_simulator"
        else:
            primary_source = "none"

        return DashboardSummary(
            generated_at=now,
            window_hours=window_hours,
            services=ServiceCounts(
                total=sum(service_by_status.values()),
                monitored=monitored,
                by_status=service_by_status,
            ),
            alerts=AlertCounts(
                open=alert_by_status[AlertStatus.open],
                acknowledged=alert_by_status[AlertStatus.acknowledged],
                resolved=alert_by_status[AlertStatus.resolved],
                by_severity=alert_by_severity,
                open_by_severity=open_by_severity,
            ),
            incidents=IncidentCounts(
                active=active_incidents,
                by_status=incident_by_status,
                active_by_severity=active_by_severity,
            ),
            activity=activity,
            recent_alerts=[AlertRead.model_validate(alert) for alert in recent_alerts],
            recent_incidents=[IncidentRead.model_validate(incident) for incident in recent_incidents],
            monitoring=MonitoringSummary(
                source=primary_source,
                simulated=primary_source != "prometheus" and setting.enabled,
                simulator_enabled=setting.enabled,
                interval_seconds=setting.interval_seconds,
                last_sweep_at=setting.last_sweep_at,
                prometheus_configured=cfg.prometheus_configured,
                telemetry_enabled=telemetry_setting.enabled,
                telemetry_interval_seconds=telemetry_setting.interval_seconds,
                last_collection_at=telemetry_setting.last_collection_at,
            ),
        )
