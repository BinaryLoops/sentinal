from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import ConflictError, NotFoundError
from app.models.alert import Alert
from app.models.enums import (
    AlertRule,
    AlertSeverity,
    AlertSource,
    AlertStatus,
    IncidentEventType,
    IncidentStatus,
    ServiceStatus,
    ServiceTier,
)
from app.models.incident import IncidentEvent
from app.models.service import Service
from app.models.user import User
from app.repositories.alerts import AlertRepository
from app.repositories.incidents import IncidentRepository


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class SimulatedCheck:
    status: ServiceStatus
    response_time_ms: int | None
    message: str


@dataclass
class AlertOutcome:
    alerts_created: int = 0
    alerts_resolved: int = 0
    incidents_created: int = 0


class AlertEngine:
    """Turns health-check outcomes into alerts and (for critical alerts) incidents.

    ``evaluate`` defaults to the legacy demo simulator wording so existing incident history
    stays readable; telemetry-driven checks pass ``source=AlertSource.telemetry`` and an
    ``origin`` label that names the real probe or Prometheus target.
    """

    def __init__(self, db: Session):
        self.db = db
        self.alerts = AlertRepository(db)
        self.incidents = IncidentRepository(db)
        self.auto_create_incidents = get_settings().auto_create_incident_for_critical

    def evaluate(
        self,
        service: Service,
        check: SimulatedCheck,
        *,
        source: AlertSource = AlertSource.monitoring_simulator,
        origin: str = "Demo monitoring simulator",
    ) -> AlertOutcome:
        outcome = AlertOutcome()
        now = utcnow()
        simulated = source == AlertSource.monitoring_simulator
        actor_label = "the monitoring simulator" if simulated else "the SENTINEL telemetry collector"
        down_description = (
            "Demo monitoring simulator reported the service as down "
            f"(simulated telemetry). Latest check: {check.message}"
            if simulated
            else f"{origin} reported the service as down. Latest check: {check.message}"
        )
        degraded_description = (
            "Demo monitoring simulator reported elevated latency / degraded health "
            f"(simulated telemetry). Latest check: {check.message}"
            if simulated
            else f"{origin} reported degraded health. Latest check: {check.message}"
        )
        healthy_note = (
            "Auto-resolved: simulated check reports the service is healthy."
            if simulated
            else f"Auto-resolved: {origin} reports the service is healthy."
        )

        if check.status == ServiceStatus.down:
            outcome.alerts_resolved += self._resolve_rule(
                service, AlertRule.service_degraded,
                "Auto-resolved: service escalated from degraded to down.",
                now,
                actor_label=actor_label,
            )
            alert = self.alerts.get_open_for_service_rule(service.id, AlertRule.service_down)
            if alert is not None:
                self.alerts.touch(alert)
            else:
                alert = Alert(
                    service_id=service.id,
                    title=f"{service.name} is down",
                    description=down_description,
                    severity=AlertSeverity.critical,
                    status=AlertStatus.open,
                    source=source,
                    rule=AlertRule.service_down,
                    first_seen_at=now,
                    last_seen_at=now,
                    **self._identity(service, AlertRule.service_down, source, origin),
                )
                self.db.add(alert)
                self.db.flush()
                outcome.alerts_created += 1
                from app.services.incident_intelligence import IncidentIntelligence

                if self.auto_create_incidents:
                    IncidentIntelligence(self.db).on_alert(alert, created=True)
                    if alert.incident_id is not None:
                        outcome.incidents_created += 1
                else:
                    IncidentIntelligence(self.db).on_alert(alert, created=True)

        elif check.status == ServiceStatus.degraded:
            outcome.alerts_resolved += self._resolve_rule(
                service, AlertRule.service_down,
                "Auto-resolved: service is no longer down (now degraded).",
                now,
                actor_label=actor_label,
            )
            alert = self.alerts.get_open_for_service_rule(service.id, AlertRule.service_degraded)
            if alert is not None:
                self.alerts.touch(alert)
            else:
                severity = (
                    AlertSeverity.high
                    if service.tier == ServiceTier.critical
                    else AlertSeverity.medium
                )
                alert = Alert(
                    service_id=service.id,
                    title=f"{service.name} is degraded",
                    description=degraded_description,
                    severity=severity,
                    status=AlertStatus.open,
                    source=source,
                    rule=AlertRule.service_degraded,
                    first_seen_at=now,
                    last_seen_at=now,
                    **self._identity(service, AlertRule.service_degraded, source, origin),
                )
                self.db.add(alert)
                self.db.flush()
                outcome.alerts_created += 1
                from app.services.incident_intelligence import IncidentIntelligence

                IncidentIntelligence(self.db).on_alert(alert, created=True)

        elif check.status == ServiceStatus.healthy:
            for rule in (AlertRule.service_down, AlertRule.service_degraded):
                outcome.alerts_resolved += self._resolve_rule(
                    service, rule, healthy_note, now, actor_label=actor_label
                )
        return outcome

    def _identity(
        self, service: Service, rule: AlertRule, source: AlertSource, origin: str
    ) -> dict:
        from app.services.alert_normalize import compute_fingerprint, compute_group_key

        source_key = source.value
        return {
            "fingerprint": compute_fingerprint(
                "alert",
                {"source": source_key, "rule": rule.value, "service_id": str(service.id), "target_id": None},
            ),
            "group_key": compute_group_key(source_key, service.id, rule.value),
            "evidence": {"labels": {"service": service.name, "origin": origin}},
        }

    def _resolve_rule(
        self,
        service: Service,
        rule: AlertRule,
        note: str,
        now: datetime,
        actor_label: str = "the monitoring simulator",
    ) -> int:
        alert = self.alerts.get_open_for_service_rule(service.id, rule)
        if alert is None:
            return 0
        alert.status = AlertStatus.resolved
        alert.resolved_at = now
        alert.resolved_by = None
        alert.resolution_note = note
        if alert.incident is not None:
            self.db.add(
                IncidentEvent(
                    incident_id=alert.incident.id,
                    event_type=IncidentEventType.alert_auto_resolved,
                    message=f"Alert '{alert.title}' was auto-resolved by {actor_label}.",
                    event_metadata={"alert_id": str(alert.id), "note": note},
                )
            )
        self.db.flush()
        return 1

    # ---- manual alert operations -------------------------------------------------

    def create_manual_alert(self, data, actor: User) -> Alert:
        if data.service_id is not None:
            service = self.db.get(Service, data.service_id)
            if service is None:
                raise NotFoundError("Service not found")
        now = utcnow()
        from app.services.alert_normalize import (
            AlertNormalizer,
            AlertSignal,
            compute_fingerprint,
            compute_group_key,
        )
        from app.services.incident_intelligence import IncidentIntelligence

        fingerprint = compute_fingerprint(
            "alert",
            {
                "source": AlertSource.manual.value,
                "rule": AlertRule.manual.value,
                "service_id": str(data.service_id) if data.service_id else None,
                "title": data.title.strip().lower(),
            },
        )
        signal = AlertSignal(
            source=AlertSource.manual,
            rule=AlertRule.manual,
            title=data.title,
            description=data.description or "Alert created manually by an operator.",
            severity=data.severity,
            fingerprint=fingerprint,
            group_key=compute_group_key("manual", data.service_id, data.title.strip().lower()),
            service_id=data.service_id,
            source_payload={"title": data.title, "description": data.description, "severity": data.severity.value},
            labels={"origin": "manual", "service": service.name if data.service_id else None},
            occurred_at=now,
        )
        alert, created = AlertNormalizer(self.db).record(signal)
        IncidentIntelligence(self.db).on_alert(alert, created=created)
        self.db.commit()
        return self.alerts.get(alert.id)

    def acknowledge(self, alert_id, actor: User) -> Alert:
        alert = self._get_or_404(alert_id)
        if alert.status != AlertStatus.open:
            raise ConflictError(
                f"Only open alerts can be acknowledged (current status: {alert.status.value})"
            )
        alert.status = AlertStatus.acknowledged
        alert.acknowledged_at = utcnow()
        alert.acknowledged_by = actor.id
        self.db.commit()
        return self.alerts.get(alert.id)

    def resolve(self, alert_id, note: str, actor: User) -> Alert:
        alert = self._get_or_404(alert_id)
        if alert.status == AlertStatus.resolved:
            raise ConflictError("Alert is already resolved")
        alert.status = AlertStatus.resolved
        alert.resolved_at = utcnow()
        alert.resolved_by = actor.id
        alert.resolution_note = note or "Resolved manually by an operator."
        if alert.incident is not None and alert.incident.status not in (
            IncidentStatus.resolved,
            IncidentStatus.closed,
        ):
            self.db.add(
                IncidentEvent(
                    incident_id=alert.incident.id,
                    event_type=IncidentEventType.alert_auto_resolved,
                    message=f"Alert '{alert.title}' was resolved manually by {actor.full_name}.",
                    actor_id=actor.id,
                    event_metadata={"alert_id": str(alert.id), "note": alert.resolution_note},
                )
            )
        self.db.commit()
        return self.alerts.get(alert.id)

    def _get_or_404(self, alert_id) -> Alert:
        alert = self.alerts.get(alert_id)
        if alert is None:
            raise NotFoundError("Alert not found")
        return alert
