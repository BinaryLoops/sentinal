"""Deterministic root-cause analysis.

Every candidate is built only from stored evidence (alerts, detection events, telemetry,
health checks, service dependencies, past incidents). No evidence is invented: when the
data does not support a hypothesis, it is listed as missing information instead.

Confidence model (transparent, deterministic):
- each candidate starts from an explicit base and adds fixed supporting weights;
- contradicting evidence subtracts a fixed weight;
- raw scores are normalised by ``max(1, sum(raw))`` and capped at 0.95.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models.alert import Alert
from app.models.enums import (
    AlertRule,
    AlertSeverity,
    AlertStatus,
    DetectionKind,
    IncidentStatus,
    ServiceStatus,
)
from app.models.incident import Incident
from app.models.intelligence import DetectionEvent, IncidentAlert, ServiceDependency
from app.models.monitoring import ServiceCheck, TelemetrySample, TelemetryTarget
from app.models.service import Service
from app.services.alert_normalize import ensure_aware, utcnow

MAX_CANDIDATE_CONFIDENCE = 0.95
DOWN_RULES = {AlertRule.service_down.value, AlertRule.host_down.value, AlertRule.target_down.value}


@dataclass
class EvidenceItem:
    id: str
    type: str
    source: str
    summary: str
    observed_at: str | None = None
    value: float | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "source": self.source,
            "summary": self.summary,
            "observed_at": self.observed_at,
            "value": self.value,
            "details": self.details,
        }


@dataclass
class RootCauseCandidate:
    id: str
    hypothesis: str
    category: str
    confidence: float
    supporting: list[EvidenceItem] = field(default_factory=list)
    contradicting: list[EvidenceItem] = field(default_factory=list)
    affected_components: list[str] = field(default_factory=list)
    missing_information: list[str] = field(default_factory=list)
    rationale: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "hypothesis": self.hypothesis,
            "category": self.category,
            "confidence": round(self.confidence, 3),
            "rationale": self.rationale,
            "supporting_evidence": [item.as_dict() for item in self.supporting],
            "contradicting_evidence": [item.as_dict() for item in self.contradicting],
            "affected_components": self.affected_components,
            "missing_information": self.missing_information,
        }


@dataclass
class AnalysisResult:
    candidates: list[RootCauseCandidate]
    evidence: list[EvidenceItem]
    missing_information: list[str]
    affected_components: list[str]
    affected_services: list[str]
    affected_targets: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {
            "root_causes": [candidate.as_dict() for candidate in self.candidates],
            "evidence": [item.as_dict() for item in self.evidence],
            "missing_information": self.missing_information,
            "affected_components": self.affected_components,
        }


def _iso(value: datetime | None) -> str | None:
    return ensure_aware(value).isoformat() if value is not None else None


def _value(value: float | None, digits: int = 2) -> float | None:
    return round(float(value), digits) if value is not None else None


class RootCauseAnalyzer:
    def __init__(self, db: Session, settings: Settings | None = None):
        self.db = db
        self.cfg = settings or get_settings()

    def analyze(self, incident: Incident) -> AnalysisResult:
        now = utcnow()
        started = ensure_aware(incident.created_at)
        window_start = started - timedelta(minutes=30)
        evidence: list[EvidenceItem] = []
        missing: list[str] = []

        # -- linked alerts -------------------------------------------------------------
        alert_links = list(
            self.db.scalars(select(IncidentAlert).where(IncidentAlert.incident_id == incident.id)).all()
        )
        alert_ids = {link.alert_id for link in alert_links}
        if incident.source_alert_id is not None:
            alert_ids.add(incident.source_alert_id)
        alerts = list(self.db.scalars(select(Alert).where(Alert.id.in_(alert_ids))).all()) if alert_ids else []
        alerts.sort(key=lambda a: ensure_aware(a.first_seen_at))
        alert_evidence: list[EvidenceItem] = []
        for index, alert in enumerate(alerts, start=1):
            rule = alert.rule.value
            alert_evidence.append(
                EvidenceItem(
                    id=f"ev-alert-{index}",
                    type="alert",
                    source=f"{alert.source.value} / {rule}",
                    summary=(
                        f"{alert.severity.value} alert '{alert.title}' ({rule}) seen {alert.occurrences}×"
                        + (f", detected as {alert.detection_kind}" if alert.detection_kind else "")
                        + (f", confidence {alert.confidence:.2f}" if alert.confidence is not None else "")
                    ),
                    observed_at=_iso(alert.first_seen_at),
                    value=alert.last_value,
                    details={
                        "alert_id": str(alert.id),
                        "rule": rule,
                        "severity": alert.severity.value,
                        "status": alert.status.value,
                        "target_id": str(alert.target_id) if alert.target_id else None,
                        "service_id": str(alert.service_id) if alert.service_id else None,
                        "description": alert.description,
                        "evidence": alert.evidence or {},
                        "last_seen_at": _iso(alert.last_seen_at),
                    },
                )
            )
        evidence.extend(alert_evidence)

        # -- affected services and targets ---------------------------------------------
        service_ids: list[str] = []
        if incident.service_id:
            service_ids.append(str(incident.service_id))
        for alert in alerts:
            if alert.service_id and str(alert.service_id) not in service_ids:
                service_ids.append(str(alert.service_id))
        target_ids: list[str] = []
        for alert in alerts:
            if alert.target_id and str(alert.target_id) not in target_ids:
                target_ids.append(str(alert.target_id))

        services = {
            str(service.id): service
            for service in self.db.scalars(select(Service).where(Service.id.in_(service_ids))).all()
        } if service_ids else {}
        for service in services.values():
            if service.telemetry_target_id and str(service.telemetry_target_id) not in target_ids:
                target_ids.append(str(service.telemetry_target_id))
        targets = {
            str(target.id): target
            for target in self.db.scalars(
                select(TelemetryTarget).where(TelemetryTarget.id.in_(target_ids))
            ).all()
        } if target_ids else {}

        def service_name(service_id: str | None) -> str:
            service = services.get(service_id or "") or self.db.get(Service, service_id) if service_id else None
            return service.name if service else "Unknown service"

        def target_name(target_id: str | None) -> str:
            target = targets.get(target_id or "")
            if target is None and target_id:
                target = self.db.get(TelemetryTarget, target_id)
            return target.name if target else "Unknown target"

        # -- detection events ----------------------------------------------------------
        conditions = []
        if target_ids:
            conditions.append(DetectionEvent.target_id.in_(target_ids))
        if service_ids:
            conditions.append(DetectionEvent.service_id.in_(service_ids))
        detection_evidence: list[EvidenceItem] = []
        detections: list[DetectionEvent] = []
        if conditions:
            from sqlalchemy import or_

            detections = list(
                self.db.scalars(
                    select(DetectionEvent)
                    .where(or_(*conditions), DetectionEvent.last_seen_at >= window_start)
                    .order_by(DetectionEvent.score.desc())
                ).all()
            )
        for index, event in enumerate(detections[:12], start=1):
            detection_evidence.append(
                EvidenceItem(
                    id=f"ev-detection-{index}",
                    type="detection",
                    source=f"detection engine / {event.kind.value}",
                    summary=f"{event.title} (score {event.score:.2f}, status {event.status.value})",
                    observed_at=_iso(event.detected_at),
                    value=event.value,
                    details={
                        "detection_event_id": str(event.id),
                        "kind": event.kind.value,
                        "metric": event.metric,
                        "status": event.status.value,
                        "severity": event.severity.value,
                        "baseline": event.baseline,
                        "score": event.score,
                        "message": event.message,
                        "evidence": event.evidence or {},
                    },
                )
            )
        evidence.extend(detection_evidence)

        # -- metric summaries ----------------------------------------------------------
        metric_evidence: list[EvidenceItem] = []
        metric_summaries: dict[str, dict[str, float | None]] = {}
        if target_ids:
            rows = self.db.execute(
                select(
                    TelemetrySample.target_id,
                    TelemetrySample.metric,
                    TelemetrySample.value,
                    TelemetrySample.collected_at,
                )
                .where(
                    TelemetrySample.target_id.in_(target_ids),
                    TelemetrySample.collected_at >= window_start,
                )
                .order_by(TelemetrySample.collected_at)
            ).all()
            grouped: dict[tuple[str, str], list[tuple[datetime, float]]] = {}
            for target_id, metric, value, collected_at in rows:
                grouped.setdefault((str(target_id), metric), []).append((collected_at, value))
            for (target_id, metric), points in sorted(grouped.items()):
                values = [value for _, value in points]
                latest = values[-1]
                summary = {
                    "latest": _value(latest),
                    "mean": _value(statistics.fmean(values)),
                    "max": _value(max(values)),
                    "min": _value(min(values)),
                    "samples": float(len(values)),
                }
                metric_summaries[f"{target_id}:{metric}"] = summary
                metric_evidence.append(
                    EvidenceItem(
                        id=f"ev-metric-{len(metric_evidence) + 1}",
                        type="metric",
                        source=f"telemetry / {target_name(target_id)} / {metric}",
                        summary=(
                            f"{metric} on {target_name(target_id)}: latest {latest:.1f}, "
                            f"max {max(values):.1f}, mean {statistics.fmean(values):.1f} "
                            f"over {len(values)} samples"
                        ),
                        observed_at=_iso(points[-1][0]),
                        value=_value(latest),
                        details={"target_id": target_id, "metric": metric, **summary},
                    )
                )
        evidence.extend(metric_evidence)

        # -- health checks -------------------------------------------------------------
        check_evidence: list[EvidenceItem] = []
        checks_by_service: dict[str, list[ServiceCheck]] = {}
        checks: list[ServiceCheck] = []
        if service_ids:
            checks = list(
                self.db.scalars(
                    select(ServiceCheck)
                    .where(ServiceCheck.service_id.in_(service_ids), ServiceCheck.checked_at >= window_start)
                    .order_by(ServiceCheck.checked_at.desc())
                ).all()
            )
        latest_checks: dict[str, ServiceCheck] = {}
        for check in checks:
            latest_checks.setdefault(str(check.service_id), check)
        for service_id, check in latest_checks.items():
            checks_by_service[service_id] = [check]
            check_evidence.append(
                EvidenceItem(
                    id=f"ev-check-{len(check_evidence) + 1}",
                    type="check",
                    source="health probe",
                    summary=(
                        f"Latest check for {service_name(service_id)}: {check.status.value} "
                        f"({check.message or 'no message'})"
                    ),
                    observed_at=_iso(check.checked_at),
                    value=float(check.response_time_ms) if check.response_time_ms is not None else None,
                    details={
                        "service_id": service_id,
                        "status": check.status.value,
                        "response_time_ms": check.response_time_ms,
                        "message": check.message,
                    },
                )
            )
        evidence.extend(check_evidence)

        # -- topology ------------------------------------------------------------------
        topology_evidence: list[EvidenceItem] = []
        edges: list[ServiceDependency] = []
        if service_ids:
            from sqlalchemy import or_

            edges = list(
                self.db.scalars(
                    select(ServiceDependency).where(
                        or_(
                            ServiceDependency.service_id.in_(service_ids),
                            ServiceDependency.depends_on_service_id.in_(service_ids),
                        )
                    )
                ).all()
            )
        for edge in edges:
            dependency = self.db.get(Service, edge.depends_on_service_id)
            owner = self.db.get(Service, edge.service_id)
            if dependency is None or owner is None:
                continue
            topology_evidence.append(
                EvidenceItem(
                    id=f"ev-topology-{len(topology_evidence) + 1}",
                    type="topology",
                    source="service dependency graph",
                    summary=(
                        f"{owner.name} depends on {dependency.name} (dependency status: {dependency.status.value})"
                    ),
                    observed_at=_iso(dependency.last_checked_at),
                    details={
                        "service_id": str(owner.id),
                        "depends_on_service_id": str(dependency.id),
                        "dependency_status": dependency.status.value,
                        "description": edge.description,
                    },
                )
            )
        evidence.extend(topology_evidence)

        # -- history -------------------------------------------------------------------
        history_evidence: list[EvidenceItem] = []
        past_incidents: list[Incident] = []
        if service_ids:
            past_incidents = list(
                self.db.scalars(
                    select(Incident)
                    .where(
                        Incident.id != incident.id,
                        Incident.service_id.in_(service_ids),
                        Incident.status.in_([IncidentStatus.resolved, IncidentStatus.closed]),
                        Incident.created_at >= now - timedelta(days=90),
                    )
                    .order_by(Incident.created_at.desc())
                    .limit(6)
                ).all()
            )
        for index, past in enumerate(past_incidents, start=1):
            duration = (
                (ensure_aware(past.closed_at or past.resolved_at) - ensure_aware(past.created_at)).total_seconds() / 60
                if (past.closed_at or past.resolved_at)
                else None
            )
            history_evidence.append(
                EvidenceItem(
                    id=f"ev-history-{index}",
                    type="history",
                    source="incident history",
                    summary=(
                        f"Past incident {past.reference} '{past.title}' on {service_name(str(past.service_id))}"
                        + (f" recorded root cause: {past.root_cause}" if past.root_cause else ", no root cause recorded")
                        + (f", lasted {duration:.0f} min" if duration is not None else "")
                    ),
                    observed_at=_iso(past.created_at),
                    details={
                        "incident_id": str(past.id),
                        "reference": past.reference,
                        "root_cause": past.root_cause,
                        "resolution": past.resolution,
                        "duration_minutes": _value(duration, 1),
                    },
                )
            )
        evidence.extend(history_evidence)

        # -- SLO / error-budget context ------------------------------------------------
        try:
            from app.services.sre_service import SREService

            slo_context = SREService(self.db).slo_context_for_incident(incident)
        except Exception:  # noqa: BLE001 - SLO context is supporting evidence only
            slo_context = {"linked_slos": [], "note": ""}
        slo_evidence: list[EvidenceItem] = []
        for index, entry in enumerate(slo_context.get("linked_slos", []), start=1):
            slo_evidence.append(
                EvidenceItem(
                    id=f"ev-slo-{index}",
                    type="slo",
                    source="sre / error budget",
                    summary=(
                        f"SLO '{entry['slo_name']}' ({entry['target_percent']}% over {entry['window_days']}d): "
                        f"{entry['bad_events']}/{entry['total_events']} bad events during incident, "
                        f"estimated budget impact {entry['estimated_budget_minutes']} min, "
                        f"threatens objective: {'yes' if entry['threatens_objective'] else 'no'}"
                    ),
                    observed_at=_iso(ensure_aware(incident.created_at)),
                    value=entry.get("peak_burn_rate"),
                    details={
                        **entry,
                        "note": "Correlational link based on same-service time overlap; not causal proof.",
                    },
                )
            )
        evidence.extend(slo_evidence)
        if slo_context.get("linked_slos") and any(
            not entry.get("evidence_sufficient") for entry in slo_context["linked_slos"]
        ):
            missing.append(
                "Some incident-to-SLO links lack observed bad-event telemetry, so budget impact is not confirmed."
            )

        # -- missing information -------------------------------------------------------
        if not target_ids:
            missing.append("No telemetry target is linked to the affected service, so resource metrics were unavailable.")
        if not metric_evidence:
            missing.append("No metric samples were stored for the affected targets in the incident window.")
        if not alerts:
            missing.append("No alerts are linked to this incident; it was created manually.")
        if incident.service_id is not None and not slo_context.get("linked_slos"):
            missing.append("No active SLOs are linked to the affected service, so SLO impact is unknown.")
        missing.append("No change or deployment feed is connected, so recent changes could not be checked.")
        missing.append("Log data is not collected by SENTINEL, so logs could not be inspected.")
        if any(
            event.kind == DetectionKind.statistical and len((event.evidence or {}).get("series", [])) < 8
            for event in detections
        ):
            missing.append("Some series had too few baseline samples for reliable statistical comparison.")

        # -- candidate hypotheses ------------------------------------------------------
        affected_components = []
        for service_id in service_ids:
            affected_components.append(f"service:{service_name(service_id)}")
        for target_id in target_ids:
            affected_components.append(f"target:{target_name(target_id)}")

        raw_candidates: list[dict[str, Any]] = []

        # 1. Availability failure.
        down_alerts = [
            (index, item)
            for index, (alert, item) in enumerate(zip(alerts, alert_evidence), start=1)
            if alert.rule.value in DOWN_RULES
        ]
        missing_alerts = [
            (index, item)
            for index, (alert, item) in enumerate(zip(alerts, alert_evidence), start=1)
            if alert.rule.value == AlertRule.missing_telemetry.value
        ]
        unhealthy_checks = [
            item
            for service_id, item in zip(checks_by_service.keys(), check_evidence)
            if item.details.get("status") == ServiceStatus.down.value
        ]
        healthy_checks = [
            item for item in check_evidence if item.details.get("status") == ServiceStatus.healthy.value
        ]
        down_support = [item for _, item in down_alerts] + [item for _, item in missing_alerts] + unhealthy_checks
        if down_support:
            raw = 0.35 + 0.15 * min(3, len(down_support))
            if healthy_checks:
                raw -= 0.2
            components = [
                target_name(item.details.get("target_id")) for item in alert_evidence if item.details.get("target_id")
            ] or [service_name(service_ids[0])] if service_ids or targets else []
            raw_candidates.append(
                {
                    "id": "availability_failure",
                    "hypothesis": (
                        f"{components[0] if components else 'The affected component'} became unavailable "
                        "(service down, host unreachable or telemetry stopped), removing it from service."
                    ),
                    "category": "availability_failure",
                    "raw": max(0.05, raw),
                    "supporting": down_support,
                    "contradicting": healthy_checks,
                    "affected_components": components or affected_components[:1],
                    "missing_information": [] if check_evidence else [
                        "No health check results were recorded in the incident window."
                    ],
                    "rationale": (
                        f"Base 0.35 + 0.15 per availability signal ({len(down_support)} signals)"
                        + (" − 0.20 because a healthy check also exists" if healthy_checks else "")
                    ),
                }
            )

        # 2. Dependency failure.
        dependency_signals: list[EvidenceItem] = []
        dependency_components: list[str] = []
        contradicting: list[EvidenceItem] = []
        for item in topology_evidence:
            details = item.details
            dep_id = details.get("depends_on_service_id")
            owner_id = details.get("service_id")
            if dep_id not in service_ids and owner_id not in service_ids:
                continue
            dep_status = details.get("dependency_status")
            dependency = self.db.get(Service, dep_id)
            dep_name = dependency.name if dependency else "dependency"
            if dep_status in (ServiceStatus.down.value, ServiceStatus.degraded.value):
                dependency_signals.append(item)
                dependency_components.append(f"service:{dep_name}")
                for alert in alerts:
                    if str(alert.service_id) == dep_id:
                        match = next((e for e in alert_evidence if e.details.get("alert_id") == str(alert.id)), None)
                        if match is not None:
                            dependency_signals.append(match)
            elif dep_status == ServiceStatus.healthy.value:
                contradicting.append(item)
        if dependency_signals:
            raw = 0.4 + 0.2 * min(3, len(dependency_signals))
            if contradicting:
                raw -= 0.15
            dep_name = dependency_components[0].split(":", 1)[1] if dependency_components else "a dependency"
            raw_candidates.append(
                {
                    "id": "dependency_failure",
                    "hypothesis": f"{dep_name}, which the affected service depends on, is failing and causing the symptoms.",
                    "category": "dependency_failure",
                    "raw": raw,
                    "supporting": dependency_signals,
                    "contradicting": contradicting,
                    "affected_components": dependency_components + affected_components[:2],
                    "missing_information": [],
                    "rationale": (
                        f"Base 0.40 + 0.20 per dependency signal ({len(dependency_signals)} signals)"
                        + (" − 0.15 because a dependency reports healthy" if contradicting else "")
                    ),
                }
            )

        # 3. Resource exhaustion (threshold breaches and forecasts).
        resource_events = [
            (event, item)
            for event, item in zip(detections, detection_evidence)
            if event.kind in (DetectionKind.threshold, DetectionKind.forecast, DetectionKind.missing_telemetry)
            and event.metric in ("cpu_usage_percent", "memory_usage_percent", "disk_usage_percent")
        ]
        for event, item in resource_events[:3]:
            metric_label = event.metric.replace("_usage_percent", "").replace("_percent", "")
            components = [target_name(str(event.target_id))] if event.target_id else affected_components[:1]
            support = [item]
            for other, other_item in zip(detections, detection_evidence):
                if other.id != event.id and other.metric == event.metric and other.target_id == event.target_id:
                    support.append(other_item)
            raw = 0.35 + 0.35 * event.score + 0.1 * min(2, len(support) - 1)
            raw_candidates.append(
                {
                    "id": f"resource_exhaustion:{event.id}",
                    "hypothesis": (
                        f"Resource exhaustion: {metric_label} on {components[0]} is "
                        + (
                            f"projected to reach its limit ({event.message})"
                            if event.kind == DetectionKind.forecast
                            else f"at a critical level ({event.title})"
                        )
                    ),
                    "category": "resource_exhaustion",
                    "raw": raw,
                    "supporting": support,
                    "contradicting": [],
                    "affected_components": components,
                    "missing_information": [],
                    "rationale": f"Base 0.35 + 0.35 × detection score {event.score:.2f} + 0.10 per extra detection",
                }
            )

        # 4. Anomalous behaviour.
        anomaly_events = [
            (event, item)
            for event, item in zip(detections, detection_evidence)
            if event.kind in (DetectionKind.statistical, DetectionKind.rate_of_change)
        ]
        if anomaly_events:
            event, item = max(anomaly_events, key=lambda pair: pair[0].score)
            support = [entry for _, entry in anomaly_events[:4]]
            components = [target_name(str(event.target_id))] if event.target_id else affected_components[:1]
            raw = 0.3 + 0.4 * event.score
            raw_candidates.append(
                {
                    "id": f"anomalous_behavior:{event.id}",
                    "hypothesis": (
                        f"Abnormal behaviour: {event.title}. The metric deviated from its learned baseline "
                        "without necessarily crossing a static threshold."
                    ),
                    "category": "anomalous_behavior",
                    "raw": raw,
                    "supporting": support,
                    "contradicting": [],
                    "affected_components": components,
                    "missing_information": [],
                    "rationale": f"Base 0.30 + 0.40 × detection score {event.score:.2f}",
                }
            )

        # 5. Noisy-network / high-load patterns (vision-agnostic network spike).
        network_events = [
            (event, item)
            for event, item in zip(detections, detection_evidence)
            if event.metric in ("network_receive_bps", "network_transmit_bps")
        ]
        if network_events:
            event, item = max(network_events, key=lambda pair: pair[0].score)
            raw_candidates.append(
                {
                    "id": f"network_anomaly:{event.id}",
                    "hypothesis": f"Network traffic anomaly: {event.title}",
                    "category": "anomalous_behavior",
                    "raw": 0.25 + 0.35 * event.score,
                    "supporting": [item],
                    "contradicting": [],
                    "affected_components": [target_name(str(event.target_id))] if event.target_id else [],
                    "missing_information": ["No packet-loss, retransmit or saturation metrics are collected."],
                    "rationale": f"Base 0.25 + 0.35 × detection score {event.score:.2f}",
                }
            )

        # 6. Learned history hint (helps rank, never the sole basis).
        if not raw_candidates and past_incidents:
            with_cause = [past for past in past_incidents if past.root_cause]
            if with_cause:
                past = with_cause[0]
                history_item = next(
                    (item for item in history_evidence if item.details.get("incident_id") == str(past.id)), None
                )
                if history_item is not None:
                    raw_candidates.append(
                        {
                            "id": f"history:{past.id}",
                            "hypothesis": f"Recurrence of a previous failure: {past.root_cause}",
                            "category": "historical_pattern",
                            "raw": 0.25,
                            "supporting": [history_item],
                            "contradicting": [],
                            "affected_components": affected_components[:2],
                            "missing_information": [
                                "This hypothesis rests on a past incident only; current telemetry did not confirm it."
                            ],
                            "rationale": "Base 0.25 from a recorded root cause on the same service",
                        }
                    )

        total_raw = sum(candidate["raw"] for candidate in raw_candidates)
        scale = max(1.0, total_raw)
        candidates: list[RootCauseCandidate] = []
        for candidate in raw_candidates:
            confidence = min(MAX_CANDIDATE_CONFIDENCE, candidate["raw"] / scale)
            candidates.append(
                RootCauseCandidate(
                    id=candidate["id"],
                    hypothesis=candidate["hypothesis"],
                    category=candidate["category"],
                    confidence=round(confidence, 3),
                    supporting=candidate["supporting"],
                    contradicting=candidate["contradicting"],
                    affected_components=candidate["affected_components"],
                    missing_information=candidate["missing_information"],
                    rationale=candidate["rationale"],
                )
            )
        candidates.sort(key=lambda candidate: candidate.confidence, reverse=True)
        top = candidates[0].confidence if candidates else 0.0
        if not candidates or top < 0.6:
            unknown_confidence = min(0.5, max(0.1, round(1.0 - top, 2) * 0.5))
            candidates.append(
                RootCauseCandidate(
                    id="insufficient_evidence",
                    hypothesis="The available evidence is not sufficient to identify a root cause with confidence.",
                    category="unknown",
                    confidence=unknown_confidence,
                    supporting=history_evidence[:2] if not candidates else [],
                    contradicting=[],
                    affected_components=affected_components[:4],
                    missing_information=missing,
                    rationale="Added because no candidate reached 0.60 confidence.",
                )
            )

        return AnalysisResult(
            candidates=candidates,
            evidence=evidence,
            missing_information=missing,
            affected_components=affected_components,
            affected_services=[service_name(service_id) for service_id in service_ids],
            affected_targets=[target_name(target_id) for target_id in target_ids],
        )
