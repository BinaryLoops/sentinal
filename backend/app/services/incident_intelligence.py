"""Incident-level intelligence: correlation-driven linking and duplicate prevention.

When an alert is created it is matched against open alerts. A correlated alert joins the
existing open incident instead of opening a second incident for the same failure. A new
incident is only opened for a critical alert with no correlated incident yet; other
correlated open alerts are attached to it immediately with their correlation evidence.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models.alert import Alert
from app.models.enums import (
    AlertSeverity,
    AlertStatus,
    IncidentEventType,
    IncidentStatus,
)
from app.models.incident import Incident, IncidentEvent
from app.models.intelligence import DetectionConfig, IncidentAlert, ServiceDependency
from app.services.alert_normalize import (
    compute_fingerprint,
    compute_group_key,
    ensure_aware,
    utcnow,
)
from app.services.correlation import (
    SEVERITY_CONFIDENCE,
    AlertNode,
    CorrelationEngine,
    CorrelationHistory,
    CorrelationResult,
    Topology,
    node_from_alert,
    score_pair,
)

CLOSED_STATUSES = (IncidentStatus.resolved, IncidentStatus.closed)
OPEN_STATUSES = (AlertStatus.open, AlertStatus.acknowledged)


def ensure_alert_identity(alert: Alert) -> None:
    """Give legacy alerts (created before Milestone 3) a fingerprint and group key."""
    if alert.fingerprint:
        return
    rule = alert.rule.value if hasattr(alert.rule, "value") else str(alert.rule)
    source = alert.source.value if hasattr(alert.source, "value") else str(alert.source)
    alert.fingerprint = compute_fingerprint(
        "alert",
        {
            "source": alert.external_key or source,
            "rule": rule,
            "service_id": str(alert.service_id) if alert.service_id else None,
            "target_id": str(alert.target_id) if alert.target_id else None,
        },
    )
    alert.group_key = compute_group_key(source, alert.service_id, alert.target_id, rule)


class IncidentIntelligence:
    def __init__(self, db: Session, settings: Settings | None = None):
        self.db = db
        self.cfg = settings or get_settings()
        self.window_minutes = self.cfg.correlation_window_minutes

    # ---- public entry points ----------------------------------------------------

    def on_alert(self, alert: Alert, *, created: bool = True) -> Incident | None:
        ensure_alert_identity(alert)
        threshold = self._min_score(alert)
        if alert.incident_id is not None:
            incident = self.db.get(Incident, alert.incident_id)
            if incident is not None:
                self.link_alert(
                    incident,
                    alert,
                    role="primary",
                    score=1.0,
                    reasons=[{"detail": "Alert triggered incident creation", "contribution": 1.0}],
                )
                self.refresh_incident(incident)
                return incident
        if not created:
            existing = self._incident_for_alert(alert)
            if existing is not None:
                self.refresh_incident(existing)
            return existing

        nodes = {node.id: node for node in self._open_nodes()}
        node = nodes.get(str(alert.id)) or node_from_alert(alert)
        nodes[node.id] = node
        topology = self._topology()
        history = self._history()

        pairs: list[tuple[AlertNode, CorrelationResult]] = []
        for other in nodes.values():
            if other.id == node.id:
                continue
            result = score_pair(
                node, other, topology=topology, history=history, window_minutes=self.window_minutes
            )
            if result.eligible and result.score >= threshold:
                pairs.append((other, result))

        alert_by_id = self._alert_map()
        incident_scores: dict[uuid.UUID, list[tuple[AlertNode, CorrelationResult]]] = {}
        for other, result in pairs:
            for incident_id in self._incident_ids_for_alert(alert_by_id.get(other.id), other.id):
                incident_scores.setdefault(incident_id, []).append((other, result))

        if incident_scores:
            best_id = max(
                incident_scores,
                key=lambda key: (
                    sum(item[1].score for item in incident_scores[key]) / len(incident_scores[key]),
                    len(incident_scores[key]),
                ),
            )
            incident = self.db.get(Incident, best_id)
            if incident is not None and incident.status not in CLOSED_STATUSES:
                matches = incident_scores[best_id]
                top_node, top_result = max(matches, key=lambda item: item[1].score)
                mean_score = sum(item[1].score for item in matches) / len(matches)
                incident = self.link_alert(
                    incident,
                    alert,
                    role="correlated",
                    score=round(mean_score, 3),
                    reasons=self._reasons(top_result, top_node),
                    related_alert_ids=[item[0].id for item in matches],
                    summary=top_result.summary,
                )
                self.refresh_incident(incident)
                return incident

        if alert.severity == AlertSeverity.critical:
            from app.services.incident_service import IncidentService

            incident = IncidentService(self.db).create_from_alert(alert, actor=None)
            self.link_alert(
                incident,
                alert,
                role="primary",
                score=1.0,
                reasons=[{"detail": "Critical alert triggered incident creation", "contribution": 1.0}],
            )
            for other, result in sorted(pairs, key=lambda item: item[1].score, reverse=True):
                other_alert = alert_by_id.get(other.id)
                if other_alert is None or other_alert.incident_id is not None:
                    continue
                if self._incident_for_alert(other_alert) is not None:
                    continue
                self.link_alert(
                    incident,
                    other_alert,
                    role="correlated",
                    score=result.score,
                    reasons=self._reasons(result, other, primary_node=node),
                    summary=result.summary,
                )
            self.refresh_incident(incident)
            return incident

        return None

    def link_alert(
        self,
        incident: Incident,
        alert: Alert,
        *,
        role: str,
        score: float | None,
        reasons: list[dict[str, Any]],
        related_alert_ids: list[str] | None = None,
        summary: str | None = None,
    ) -> Incident:
        existing = self.db.scalars(
            select(IncidentAlert).where(
                IncidentAlert.incident_id == incident.id, IncidentAlert.alert_id == alert.id
            )
        ).first()
        if existing is None:
            link = IncidentAlert(
                incident_id=incident.id,
                alert_id=alert.id,
                role=role,
                correlation_score=score,
                correlation_reasons=reasons,
                linked_at=utcnow(),
            )
            self.db.add(link)
            if role == "correlated":
                message = (
                    f"Alert '{alert.title}' correlated into incident '{incident.title}' "
                    f"(score {score:.2f}). {summary or ''}"
                ).strip()
                self.db.add(
                    IncidentEvent(
                        incident_id=incident.id,
                        event_type=IncidentEventType.alert_correlated,
                        message=message[:1000],
                        event_metadata={
                            "alert_id": str(alert.id),
                            "correlation_score": score,
                            "reasons": reasons,
                            "related_alert_ids": related_alert_ids or [],
                        },
                    )
                )
        self.db.flush()
        return incident

    def refresh_incident(self, incident: Incident) -> Incident:
        links = list(
            self.db.scalars(
                select(IncidentAlert).where(IncidentAlert.incident_id == incident.id)
            ).all()
        )
        alert_ids = [str(link.alert_id) for link in links]
        alerts = {
            str(alert.id): alert
            for alert in self.db.scalars(select(Alert).where(Alert.id.in_([link.alert_id for link in links]))).all()
        } if links else {}
        nodes = [node_from_alert(alerts[alert_id]) for alert_id in alert_ids if alert_id in alerts]
        topology = self._topology()
        history = self._history()
        edges: list[dict[str, Any]] = []
        scores: list[float] = []
        for i in range(len(nodes)):
            for j in range(i + 1, len(nodes)):
                result = score_pair(
                    nodes[i], nodes[j], topology=topology, history=history, window_minutes=self.window_minutes
                )
                if result.structural and result.eligible:
                    edges.append(
                        {
                            "from": nodes[i].id,
                            "to": nodes[j].id,
                            "correlation": result.as_dict(),
                        }
                    )
                    if result.score >= self._min_score(alerts[nodes[i].id]) or result.score >= self.cfg.correlation_min_score:
                        scores.append(result.score)
                else:
                    edges.append({"from": nodes[i].id, "to": nodes[j].id, "correlation": result.as_dict()})
        edges.sort(key=lambda edge: edge["correlation"]["score"], reverse=True)

        if not links:
            incident.correlation = {
                "alert_count": 0,
                "score": None,
                "confidence": incident.confidence,
                "summary": "No correlated alerts linked to this incident.",
                "edges": [],
                "alerts": [],
                "updated_at": utcnow().isoformat(),
            }
        else:
            primary = next((link for link in links if link.role == "primary"), links[0])
            base = primary.correlation_score if primary.role == "primary" else None
            if scores:
                avg = sum(scores) / len(scores)
                confidence = min(0.95, avg + 0.05 * max(0, len(links) - 2))
            elif base is not None and base >= 1.0 and len(links) == 1:
                alert = alerts.get(str(primary.alert_id))
                confidence = SEVERITY_CONFIDENCE.get(
                    alert.severity.value if alert else "medium", 0.6
                )
            else:
                confidence = SEVERITY_CONFIDENCE.get(
                    next(iter(alerts.values())).severity.value if alerts else "medium", 0.6
                )
            distinct_services = {node.service_id for node in nodes if node.service_id}
            summary_parts = []
            for edge in edges:
                if edge["correlation"]["eligible"] and edge["correlation"]["score"] > 0:
                    summary_parts.append(edge["correlation"]["summary"])
            if len(links) > 1 and not summary_parts:
                summary = "Alerts were linked when the incident opened but no longer meet correlation thresholds."
            elif len(links) == 1:
                summary = "Single alert; no correlated alerts have joined this incident."
            else:
                summary = " | ".join(summary_parts[:4])
            incident.correlation = {
                "alert_count": len(links),
                "service_count": len(distinct_services),
                "score": round(max(scores), 3) if scores else base,
                "confidence": round(confidence, 3),
                "summary": summary,
                "edges": edges,
                "alerts": [
                    {
                        "alert_id": str(link.alert_id),
                        "title": alerts[str(link.alert_id)].title if str(link.alert_id) in alerts else None,
                        "rule": alerts[str(link.alert_id)].rule.value if str(link.alert_id) in alerts else None,
                        "severity": (
                            alerts[str(link.alert_id)].severity.value if str(link.alert_id) in alerts else None
                        ),
                        "status": (
                            alerts[str(link.alert_id)].status.value if str(link.alert_id) in alerts else None
                        ),
                        "role": link.role,
                        "correlation_score": link.correlation_score,
                        "correlation_reasons": link.correlation_reasons,
                        "linked_at": ensure_aware(link.linked_at).isoformat(),
                    }
                    for link in links
                ],
                "updated_at": utcnow().isoformat(),
            }
            incident.confidence = round(confidence, 3)
        if incident.group_key is None and links:
            incident.group_key = f"incident:{incident.fingerprint or incident.id}"
        if incident.fingerprint is None and links:
            primary_alert = alerts.get(str(links[0].alert_id))
            if primary_alert is not None and primary_alert.fingerprint:
                incident.fingerprint = primary_alert.fingerprint[:128]
        self.db.flush()
        return incident

    # ---- helpers ------------------------------------------------------------------

    def _min_score(self, alert: Alert) -> float:
        if alert.service_id is not None:
            config = self.db.scalars(
                select(DetectionConfig).where(DetectionConfig.service_id == alert.service_id)
            ).first()
            if config is not None and config.correlation_min_score is not None:
                return float(config.correlation_min_score)
        return float(self.cfg.correlation_min_score)

    def _topology(self) -> Topology:
        engine = CorrelationEngine(self.db, window_minutes=self.window_minutes)
        return engine.topology()

    def _history(self) -> CorrelationHistory:
        engine = CorrelationEngine(self.db, window_minutes=self.window_minutes)
        return engine.history()

    def _open_nodes(self) -> list[AlertNode]:
        since = utcnow() - timedelta(minutes=self.window_minutes)
        alerts = self.db.scalars(
            select(Alert)
            .where(Alert.status.in_(OPEN_STATUSES), Alert.last_seen_at >= since)
            .order_by(Alert.first_seen_at)
        ).all()
        return [node_from_alert(alert) for alert in alerts]

    def _alert_map(self) -> dict[str, Alert]:
        return {str(alert.id): alert for alert in self.db.scalars(select(Alert)).all()}

    def _incident_ids_for_alert(self, alert: Alert | None, alert_id: str) -> list[uuid.UUID]:
        ids: list[uuid.UUID] = []
        if alert is not None and alert.incident_id is not None:
            ids.append(alert.incident_id)
        rows = self.db.scalars(select(IncidentAlert).where(IncidentAlert.alert_id == uuid.UUID(alert_id))).all()
        for row in rows:
            if row.incident_id not in ids:
                ids.append(row.incident_id)
        return ids

    def _incident_for_alert(self, alert: Alert) -> Incident | None:
        for incident_id in self._incident_ids_for_alert(alert, str(alert.id)):
            incident = self.db.get(Incident, incident_id)
            if incident is not None and incident.status not in CLOSED_STATUSES:
                return incident
        return None

    def _reasons(
        self,
        result: CorrelationResult,
        matched: AlertNode,
        primary_node: AlertNode | None = None,
    ) -> list[dict[str, Any]]:
        reasons = [
            {
                "name": factor.name,
                "score": round(factor.score, 3),
                "weight": factor.weight,
                "contribution": factor.contribution,
                "detail": factor.detail,
            }
            for factor in result.factors
        ]
        reasons.append({"name": "matched_alert", "detail": f"Matched '{matched.title}'", "alert_id": matched.id})
        if primary_node is not None:
            reasons.append(
                {"name": "primary_alert", "detail": f"Primary alert '{primary_node.title}'", "alert_id": primary_node.id}
            )
        return reasons
