"""Alertmanager webhook ingestion.

Prometheus alert rules are evaluated by Prometheus and routed by Alertmanager to
``POST /api/v1/integrations/alertmanager/webhook``. Each Alertmanager alert is upserted
as a SENTINEL alert keyed by its fingerprint and auto-resolved when Alertmanager reports
it resolved.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.alert import Alert
from app.models.enums import AlertRule, AlertSeverity, AlertSource, AlertStatus
from app.models.incident import IncidentEvent
from app.models.enums import IncidentEventType
from app.repositories.alerts import AlertRepository
from app.repositories.telemetry import TelemetryRepository
from app.schemas.telemetry import AlertWebhookResult, AlertmanagerAlert, AlertmanagerWebhook

ALERT_RULE_MAP: dict[str, AlertRule] = {
    "HostDown": AlertRule.host_down,
    "HighCpuUsage": AlertRule.high_cpu,
    "HighMemoryUsage": AlertRule.high_memory,
    "HighDiskUsage": AlertRule.high_disk,
    "TargetDown": AlertRule.target_down,
}

SEVERITY_MAP: dict[str, AlertSeverity] = {
    "critical": AlertSeverity.critical,
    "high": AlertSeverity.high,
    "warning": AlertSeverity.high,
    "medium": AlertSeverity.medium,
    "low": AlertSeverity.low,
    "info": AlertSeverity.low,
}

RESOLUTION_NOTE = "Auto-resolved by Alertmanager: alert marked resolved."


def _fingerprint(alert: AlertmanagerAlert) -> str:
    if alert.fingerprint:
        return alert.fingerprint[:120]
    canonical = json.dumps(alert.labels, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:24]


def _severity(alert: AlertmanagerAlert) -> AlertSeverity:
    raw = (alert.labels.get("severity") or "high").strip().lower()
    return SEVERITY_MAP.get(raw, AlertSeverity.high)


class AlertIngestService:
    def __init__(self, db: Session):
        self.db = db
        self.alerts = AlertRepository(db)
        self.targets = TelemetryRepository(db)

    def _resolve_target(self, alert: AlertmanagerAlert):
        job = alert.labels.get("job")
        instance = alert.labels.get("instance")
        if not job or not instance:
            return None
        container = alert.labels.get("container") or alert.labels.get("name")
        target = self.targets.get_target_by_series(job, instance, container if container else None)
        if target is None and container:
            target = self.targets.get_target_by_series(job, instance, None)
        return target

    def ingest(self, payload: AlertmanagerWebhook) -> AlertWebhookResult:
        now = datetime.now(timezone.utc)
        result = AlertWebhookResult(received=len(payload.alerts))
        for item in payload.alerts:
            key = f"alertmanager:{_fingerprint(item)}"
            existing = self.alerts.get_open_for_external_key(key)
            if item.status == "resolved":
                if existing is None:
                    result.ignored += 1
                    continue
                existing.status = AlertStatus.resolved
                existing.resolved_at = now
                existing.resolved_by = None
                existing.resolution_note = RESOLUTION_NOTE
                incident_ids = {existing.incident.id} if existing.incident is not None else set()
                for link in existing.incident_links:
                    incident_ids.add(link.incident_id)
                for incident_id in incident_ids:
                    self.db.add(
                        IncidentEvent(
                            incident_id=incident_id,
                            event_type=IncidentEventType.alert_auto_resolved,
                            message=f"Alert '{existing.title}' was auto-resolved by Alertmanager.",
                            event_metadata={"alert_id": str(existing.id), "note": RESOLUTION_NOTE},
                        )
                    )
                result.resolved += 1
                continue

            alertname = item.labels.get("alertname") or "PrometheusAlert"
            instance = item.labels.get("instance") or "unknown target"
            title = (item.annotations.get("summary") or f"{alertname} on {instance}")[:200]
            description = item.annotations.get("description") or f"Prometheus alert {alertname} is firing."
            target = self._resolve_target(item)
            from app.services.alert_normalize import (
                canonical_labels,
                compute_fingerprint,
                compute_group_key,
            )

            rule = ALERT_RULE_MAP.get(alertname, AlertRule.prometheus_rule)
            raw = item.model_dump(mode="json")
            labels = canonical_labels(item.labels)
            fingerprint = compute_fingerprint(
                "alert",
                {
                    "source": AlertSource.alertmanager.value,
                    "rule": rule.value,
                    "alertname": alertname,
                    "labels": labels,
                    "instance": instance,
                },
            )
            if existing is not None:
                existing.title = title
                existing.description = description
                existing.severity = _severity(item)
                existing.last_seen_at = now
                existing.occurrences = (existing.occurrences or 0) + 1
                existing.fingerprint = existing.fingerprint or fingerprint
                existing.evidence = {"labels": labels}
                existing.source_payload = raw
                if target is not None and existing.target_id is None:
                    existing.target_id = target.id
                result.updated += 1
                continue

            alert = Alert(
                service_id=None,
                target_id=target.id if target is not None else None,
                external_key=key,
                title=title,
                description=description,
                severity=_severity(item),
                status=AlertStatus.open,
                source=AlertSource.alertmanager,
                rule=rule,
                first_seen_at=now,
                last_seen_at=now,
                fingerprint=fingerprint,
                group_key=compute_group_key("alertmanager", alertname, labels.get("service"), instance),
                occurrences=1,
                evidence={"labels": labels},
                source_payload=raw,
            )
            self.db.add(alert)
            self.db.flush()
            from app.services.incident_intelligence import IncidentIntelligence

            IncidentIntelligence(self.db).on_alert(alert, created=True)
            result.created += 1
        self.db.commit()
        return result
