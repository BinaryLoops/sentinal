"""Deterministic communication templates and post-incident review draft generation."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.alert import Alert
from app.models.enums import (
    ExecutionRunStatus,
    IncidentSLOImpactStatus,
    RemediationPlanStatus,
    TimelineVisibility,
)
from app.models.execution import ExecutionRun, ExecutionVerification
from app.models.incident import Incident
from app.models.intelligence import IncidentAlert, Investigation
from app.models.remediation import RemediationPlan
from app.models.service import Service
from app.models.slo import SLO, SLOIncidentLink

PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}")

ALLOWED_PLACEHOLDERS = {
    "incident.number",
    "incident.reference",
    "incident.title",
    "incident.severity",
    "incident.status",
    "incident.summary",
    "incident.created_at",
    "incident.acknowledged_at",
    "incident.resolved_at",
    "incident.root_cause",
    "incident.resolution_summary",
    "service.name",
    "commander.name",
    "impact.summary",
    "latest_update",
    "next_update_at",
    "generated_at",
    "alert.count",
    "investigation.summary",
    "remediation.status",
    "slo.impact",
}

DEFAULT_TEMPLATES: list[dict] = [
    {
        "code": "initial_notice",
        "name": "Initial incident notice",
        "description": "First stakeholder-facing notice describing the incident and current impact.",
        "category": "initial_notice",
        "channel": "status_page",
        "subject_template": "[{{incident.reference}}] Investigating: {{incident.title}}",
        "body_template": (
            "We are investigating an issue affecting {{service.name}}.\n\n"
            "Status: {{incident.status}}\n"
            "Severity: {{incident.severity}}\n"
            "Summary: {{incident.summary}}\n\n"
            "We will share the next update by {{next_update_at}}."
        ),
    },
    {
        "code": "status_update",
        "name": "Status update",
        "description": "Periodic stakeholder status update with the latest recorded information.",
        "category": "status_update",
        "channel": "status_page",
        "subject_template": "[{{incident.reference}}] Update: {{incident.title}}",
        "body_template": (
            "Current status: {{incident.status}} (severity {{incident.severity}}).\n"
            "Impact: {{impact.summary}}\n"
            "Latest recorded update: {{latest_update}}\n\n"
            "Next update by {{next_update_at}}."
        ),
    },
    {
        "code": "stakeholder_update",
        "name": "Stakeholder email update",
        "description": "Email update for business stakeholders.",
        "category": "stakeholder_update",
        "channel": "email",
        "subject_template": "Incident {{incident.reference}} update — {{incident.title}}",
        "body_template": (
            "Incident: {{incident.reference}} — {{incident.title}}\n"
            "Severity: {{incident.severity}}\n"
            "Status: {{incident.status}}\n"
            "Commander: {{commander.name}}\n\n"
            "Impact: {{impact.summary}}\n"
            "Latest update: {{latest_update}}\n\n"
            "Next update by {{next_update_at}}."
        ),
    },
    {
        "code": "technical_update",
        "name": "Technical progress update",
        "description": "Internal technical update covering investigation and remediation status.",
        "category": "technical_update",
        "channel": "slack",
        "subject_template": "{{incident.reference}} technical update",
        "body_template": (
            "Investigation: {{investigation.summary}}\n"
            "Remediation: {{remediation.status}}\n"
            "SLO impact: {{slo.impact}}\n"
            "Latest update: {{latest_update}}"
        ),
    },
    {
        "code": "resolution",
        "name": "Resolution notice",
        "description": "Notice that the incident is resolved, including root cause and resolution summary.",
        "category": "resolution",
        "channel": "status_page",
        "subject_template": "[{{incident.reference}}] Resolved: {{incident.title}}",
        "body_template": (
            "This incident is resolved.\n\n"
            "Root cause: {{incident.root_cause}}\n"
            "Resolution: {{incident.resolution_summary}}\n"
            "Impact: {{impact.summary}}\n\n"
            "Resolved at: {{incident.resolved_at}}"
        ),
    },
    {
        "code": "post_incident",
        "name": "Post-incident summary",
        "description": "Post-incident communication referencing the published review summary.",
        "category": "post_incident",
        "channel": "email",
        "subject_template": "Post-incident summary: {{incident.reference}} — {{incident.title}}",
        "body_template": (
            "Incident: {{incident.reference}} — {{incident.title}}\n"
            "Severity: {{incident.severity}}\n"
            "Root cause: {{incident.root_cause}}\n"
            "Resolution: {{incident.resolution_summary}}\n"
            "Impact: {{impact.summary}}"
        ),
    },
]


def validate_template_placeholders(template: str) -> None:
    unknown = sorted(
        {name for name in PLACEHOLDER_RE.findall(template or "") if name not in ALLOWED_PLACEHOLDERS}
    )
    if unknown:
        raise ValueError(f"Unknown placeholder(s): {', '.join('{{' + n + '}}' for n in unknown)}")


def render_template(template: str, values: dict[str, str]) -> str:
    return PLACEHOLDER_RE.sub(lambda match: str(values.get(match.group(1), "") or ""), template or "")


def _fmt(value: datetime | None) -> str:
    if value is None:
        return "not recorded"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _enum_value(value) -> str:
    return value.value if hasattr(value, "value") else str(value or "")


def build_communication_values(
    db: Session,
    incident: Incident,
    now: datetime | None = None,
) -> dict[str, str]:
    """Build deterministic placeholder values from stored incident facts only."""
    now = now or datetime.now(timezone.utc)
    service_name = "the affected service"
    if incident.service_id:
        service = db.get(Service, incident.service_id)
        if service is not None and service.name:
            service_name = service.name

    from app.models.command import IncidentCommandAssignment  # local import avoids cycle

    commander_name = "not yet assigned"
    commander = db.scalar(
        select(IncidentCommandAssignment)
        .where(
            IncidentCommandAssignment.incident_id == incident.id,
            IncidentCommandAssignment.role == "incident_commander",
            IncidentCommandAssignment.status == "active",
        )
        .order_by(IncidentCommandAssignment.assigned_at.desc())
    )
    if commander is not None and commander.user_name:
        commander_name = commander.user_name

    alert_count = db.scalar(
        select(func.count())
        .select_from(IncidentAlert)
        .where(IncidentAlert.incident_id == incident.id)
    ) or 0

    latest_investigation = db.scalar(
        select(Investigation)
        .where(Investigation.incident_id == incident.id)
        .order_by(Investigation.created_at.desc())
        .limit(1)
    )
    investigation_summary = "No investigation has been recorded yet."
    if latest_investigation is not None and latest_investigation.summary:
        investigation_summary = latest_investigation.summary

    plans = list(
        db.scalars(
            select(RemediationPlan)
            .where(RemediationPlan.incident_id == incident.id)
            .order_by(RemediationPlan.created_at.asc())
        )
    )
    remediation_status = "No remediation plan has been proposed."
    if plans:
        remediation_status = "; ".join(
            f"#{plan.number} {plan.title}: {_enum_value(plan.status)}" for plan in plans
        )

    links = list(
        db.scalars(select(SLOIncidentLink).where(SLOIncidentLink.incident_id == incident.id))
    )
    slo_impact = "No SLO impact link recorded."
    if links:
        parts = []
        for link in links:
            slo = db.get(SLO, link.slo_id)
            slo_name = slo.name if slo is not None else str(link.slo_id)
            status = _enum_value(link.status)
            if link.threatens_objective:
                status += " (threatens objective)"
            parts.append(f"{slo_name}: {status}")
        slo_impact = "; ".join(parts)

    impact_summary = incident.summary or f"{incident.title} on {service_name}."

    from app.models.command import IncidentTimelineEvent

    latest_event = db.scalar(
        select(IncidentTimelineEvent)
        .where(IncidentTimelineEvent.incident_id == incident.id)
        .order_by(IncidentTimelineEvent.created_at.desc(), IncidentTimelineEvent.seq.desc())
        .limit(1)
    )
    latest_update = "No timeline entry recorded yet."
    if latest_event is not None:
        latest_update = f"{latest_event.title} ({_fmt(latest_event.created_at)})"
    if incident.resolution_summary:
        latest_update = incident.resolution_summary

    acknowledged_at = incident.acknowledged_at
    next_update = now.replace(second=0, microsecond=0)
    from datetime import timedelta

    next_update = next_update + timedelta(minutes=30)

    return {
        "incident.number": str(incident.number),
        "incident.reference": incident.reference,
        "incident.title": incident.title,
        "incident.severity": _enum_value(incident.severity),
        "incident.status": _enum_value(incident.status),
        "incident.summary": incident.summary or "",
        "incident.created_at": _fmt(incident.created_at),
        "incident.acknowledged_at": _fmt(acknowledged_at) if acknowledged_at else "not acknowledged",
        "incident.resolved_at": _fmt(incident.resolved_at) if incident.resolved_at else "not resolved",
        "incident.root_cause": incident.root_cause or "not yet identified",
        "incident.resolution_summary": incident.resolution_summary or "not yet recorded",
        "service.name": service_name,
        "commander.name": commander_name,
        "impact.summary": impact_summary,
        "latest_update": latest_update,
        "next_update_at": _fmt(next_update),
        "generated_at": _fmt(now),
        "alert.count": str(alert_count),
        "investigation.summary": investigation_summary,
        "remediation.status": remediation_status,
        "slo.impact": slo_impact,
    }


def generate_postmortem_draft(db: Session, incident: Incident, now: datetime | None = None) -> dict:
    """Build a postmortem draft deterministically from stored incident evidence."""
    now = now or datetime.now(timezone.utc)
    service_name = ""
    if incident.service_id:
        service = db.get(Service, incident.service_id)
        if service is not None:
            service_name = service.name

    alerts = list(
        db.scalars(
            select(Alert)
            .join(IncidentAlert, IncidentAlert.alert_id == Alert.id)
            .where(IncidentAlert.incident_id == incident.id)
            .order_by(Alert.first_seen_at.asc())
        )
    )
    investigations = list(
        db.scalars(
            select(Investigation)
            .where(Investigation.incident_id == incident.id)
            .order_by(Investigation.created_at.asc())
        )
    )
    plans = list(
        db.scalars(
            select(RemediationPlan)
            .where(RemediationPlan.incident_id == incident.id)
            .order_by(RemediationPlan.created_at.asc())
        )
    )
    runs = list(
        db.scalars(
            select(ExecutionRun)
            .where(ExecutionRun.incident_id == incident.id)
            .order_by(ExecutionRun.created_at.asc())
        )
    )
    verifications = list(
        db.scalars(
            select(ExecutionVerification)
            .join(ExecutionRun, ExecutionRun.id == ExecutionVerification.run_id)
            .where(ExecutionRun.incident_id == incident.id)
            .order_by(ExecutionVerification.created_at.asc())
        )
    )
    slo_links = list(
        db.scalars(select(SLOIncidentLink).where(SLOIncidentLink.incident_id == incident.id))
    )

    from app.models.command import IncidentTimelineEvent

    timeline = list(
        db.scalars(
            select(IncidentTimelineEvent)
            .where(
                IncidentTimelineEvent.incident_id == incident.id,
                IncidentTimelineEvent.visibility.in_(
                    [TimelineVisibility.internal, TimelineVisibility.responders]
                ),
            )
            .order_by(IncidentTimelineEvent.created_at.desc(), IncidentTimelineEvent.seq.desc())
            .limit(12)
        )
    )
    timeline.reverse()

    latest_investigation = investigations[-1] if investigations else None
    root_cause = (
        incident.root_cause
        or (latest_investigation.likely_root_cause if latest_investigation else None)
        or ""
    )

    contributing: list[str] = []
    if latest_investigation is not None:
        for hypothesis in latest_investigation.hypotheses or []:
            if isinstance(hypothesis, dict):
                title = hypothesis.get("title") or hypothesis.get("summary") or hypothesis.get("cause")
                if title:
                    contributing.append(str(title)[:400])
            elif isinstance(hypothesis, str) and hypothesis.strip():
                contributing.append(hypothesis.strip()[:400])
    seen: set[str] = set()
    contributing = [item for item in contributing if not (item in seen or seen.add(item))][:8]

    impact_parts = [incident.summary] if incident.summary else []
    if service_name:
        impact_parts.append(f"Affected service: {service_name}.")
    for link in slo_links:
        slo = db.get(SLO, link.slo_id)
        slo_name = slo.name if slo is not None else str(link.slo_id)
        line = f"SLO {slo_name}: {_enum_value(link.status)}"
        if link.impact_minutes is not None:
            line += f", {link.impact_minutes} impact minutes"
        if link.threatens_objective:
            line += ", objective threatened"
        impact_parts.append(line + ".")
    impact = "\n".join(part for part in impact_parts if part)

    detection_bits = [f"Incident {incident.reference} created at {_fmt(incident.created_at)}."]
    if alerts:
        detection_bits.append(
            f"{len(alerts)} correlated alert(s); first alert '{alerts[0].title}' "
            f"at {_fmt(alerts[0].first_seen_at)}."
        )
    if incident.acknowledged_at:
        detection_bits.append(f"Acknowledged at {_fmt(incident.acknowledged_at)}.")
    if investigations:
        detection_bits.append(
            f"{len(investigations)} investigation(s) recorded; latest status "
            f"{_enum_value(latest_investigation.status)}."
        )
    detection_notes = "\n".join(detection_bits)

    highlights = [
        {
            "at": event.created_at.isoformat() if event.created_at else None,
            "type": _enum_value(event.event_type),
            "title": event.title,
            "body": event.body[:1000],
        }
        for event in timeline
    ]

    went_well: list[str] = []
    if incident.acknowledged_at:
        went_well.append(f"Incident was acknowledged at {_fmt(incident.acknowledged_at)}.")
    if any(run.status == ExecutionRunStatus.succeeded for run in runs):
        went_well.append("At least one remediation run succeeded.")
    if any(v.status.value == "passed" for v in verifications):
        went_well.append("Recovery was verified by an execution verification run.")
    if incident.resolved_at:
        went_well.append(f"Incident was resolved at {_fmt(incident.resolved_at)}.")

    to_improve: list[str] = []
    failed_runs = [run for run in runs if run.status in (ExecutionRunStatus.failed, ExecutionRunStatus.timed_out)]
    if failed_runs:
        to_improve.append(f"{len(failed_runs)} remediation execution(s) failed or timed out.")
    if any(plan.status == RemediationPlanStatus.failed for plan in plans):
        to_improve.append("At least one remediation plan is marked failed.")
    if any(v.status.value in ("failed", "regressed") for v in verifications):
        to_improve.append("At least one verification reported failure or regression.")
    if incident.acknowledged_at is None:
        to_improve.append("Incident was never explicitly acknowledged.")
    if not investigations:
        to_improve.append("No root-cause investigation was recorded during the incident.")
    if not incident.resolved_at:
        to_improve.append("Incident does not have a recorded resolution timestamp yet.")

    draft = {
        "title": f"Post-incident review: {incident.reference} — {incident.title}",
        "summary": (
            f"{incident.title} (severity {_enum_value(incident.severity)}, "
            f"status {_enum_value(incident.status)})."
            + (f" {incident.summary}" if incident.summary else "")
        ),
        "impact": impact,
        "root_cause": root_cause,
        "contributing_factors": contributing,
        "detection_notes": detection_notes,
        "timeline_highlights": highlights,
        "what_went_well": went_well,
        "what_to_improve": to_improve,
        "severity": _enum_value(incident.severity),
        "source_snapshot": {
            "incident_id": str(incident.id),
            "incident_reference": incident.reference,
            "incident_status": _enum_value(incident.status),
            "generated_at": now.isoformat(),
            "alert_count": len(alerts),
            "investigation_count": len(investigations),
            "remediation_plan_count": len(plans),
            "execution_run_count": len(runs),
            "verification_count": len(verifications),
            "slo_link_count": len(slo_links),
            "timeline_event_count": len(timeline),
        },
    }
    return draft
