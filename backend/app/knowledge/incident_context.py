"""Build a retrieval query from an incident, its deterministic analysis and history."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.alert import Alert
from app.models.enums import IncidentStatus
from app.models.incident import Incident
from app.models.intelligence import IncidentAlert
from app.models.service import Service

MAX_CONTEXT_CHARS = 1400


@dataclass
class IncidentQueryContext:
    query_text: str
    terms: list[str] = field(default_factory=list)
    service_ids: list[uuid.UUID] = field(default_factory=list)
    sections: dict[str, str] = field(default_factory=dict)


def _trim(value: str | None, limit: int) -> str:
    return " ".join((value or "").split())[:limit]


def build_incident_context(db: Session, incident: Incident, analysis=None) -> IncidentQueryContext:
    parts: list[str] = []
    terms: list[str] = []
    sections: dict[str, str] = {}
    service_ids: list[uuid.UUID] = []

    if incident.service_id:
        service_ids.append(incident.service_id)
        service = db.get(Service, incident.service_id)
        if service is not None:
            terms.extend([service.name, getattr(service, "slug", "") or ""])
            terms.append(" ".join(filter(None, [service.name, getattr(service, "environment", "") or ""])))

    headline = _trim(f"{incident.title}. {incident.summary or ''}", 400)
    parts.append(headline)
    sections["incident"] = headline

    meta = _trim(f"{getattr(incident.severity, 'value', incident.severity)} severity {getattr(incident.status, 'value', incident.status)}", 80)
    parts.append(meta)

    alert_rows = db.execute(
        select(Alert)
        .join(IncidentAlert, IncidentAlert.alert_id == Alert.id)
        .where(IncidentAlert.incident_id == incident.id)
        .order_by(Alert.severity.desc(), Alert.last_seen_at.desc())
        .limit(6)
    ).scalars().all()
    alert_bits: list[str] = []
    for alert in alert_rows:
        bit = _trim(f"{alert.title}. {alert.description or ''}", 180)
        if bit:
            alert_bits.append(bit)
        detection = getattr(alert, "detection_kind", None)
        if detection is not None:
            terms.append(str(getattr(detection, "value", detection)))
        rule = getattr(alert, "rule", None)
        if rule is not None:
            terms.append(str(getattr(rule, "value", rule)).replace("_", " "))
        if alert.target_id and alert.service_id and alert.service_id not in service_ids:
            service_ids.append(alert.service_id)
    if alert_bits:
        alert_text = " | ".join(alert_bits)[:500]
        parts.append(alert_text)
        sections["alerts"] = alert_text

    analysis_bits: list[str] = []
    if analysis is not None:
        for candidate in list(getattr(analysis, "candidates", []) or [])[:3]:
            bit = _trim(f"{candidate.category.replace('_', ' ')}: {candidate.hypothesis}", 200)
            analysis_bits.append(bit)
            terms.append(candidate.category.replace("_", " "))
        for label, values in (
            ("affected components", getattr(analysis, "affected_components", None)),
            ("affected services", getattr(analysis, "affected_services", None)),
        ):
            items = [str(item) for item in (values or [])][:6]
            if items:
                terms.extend(items)
                analysis_bits.append(f"{label}: {', '.join(items)}")
    # Alert signal words from titles already included; add their detection labels above.
    if analysis_bits:
        analysis_text = " | ".join(analysis_bits)[:500]
        parts.append(analysis_text)
        sections["hypotheses"] = analysis_text

    past_bits: list[str] = []
    cutoff = datetime.now(timezone.utc) - timedelta(days=180)
    past_query = (
        select(Incident)
        .where(
            Incident.id != incident.id,
            Incident.service_id.in_(service_ids) if service_ids else Incident.id.is_(None),
            Incident.created_at >= cutoff,
            Incident.status.in_([IncidentStatus.resolved, IncidentStatus.closed]),
        )
        .order_by(Incident.created_at.desc())
        .limit(3)
    )
    for past in db.scalars(past_query).all():
        cause = _trim(f"{past.title}. {past.root_cause or past.resolution_summary or ''}", 180)
        if cause:
            past_bits.append(cause)
    if past_bits:
        past_text = " | ".join(past_bits)[:400]
        parts.append(past_text)
        sections["previous_incidents"] = past_text

    deduped_terms: list[str] = []
    for term in terms:
        clean = " ".join(str(term).split()).strip()
        if len(clean) >= 2 and clean not in deduped_terms:
            deduped_terms.append(clean)
    query_text = _trim(" | ".join(parts), MAX_CONTEXT_CHARS)
    return IncidentQueryContext(
        query_text=query_text,
        terms=deduped_terms[:30],
        service_ids=service_ids,
        sections=sections,
    )
