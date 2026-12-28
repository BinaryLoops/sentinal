import uuid

from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.models.alert import Alert
from app.models.enums import (
    AlertStatus,
    IncidentEventType,
    IncidentStatus,
    InvestigationStatus,
)
from app.models.incident import Incident, IncidentEvent
from app.models.intelligence import Investigation
from app.models.user import User
from app.repositories.alerts import AlertRepository
from app.repositories.incidents import IncidentRepository
from app.repositories.services import ServiceRepository
from app.repositories.users import UserRepository
from app.schemas.incident import (
    IncidentCreate,
    IncidentDetail,
    IncidentRead,
    IncidentStatusUpdate,
    IncidentUpdate,
    InvestigationResponse,
)
from app.services.alert_engine import utcnow
from app.services.incident_rules import allowed_transitions


class IncidentService:
    def __init__(self, db: Session):
        self.db = db
        self.incidents = IncidentRepository(db)
        self.alerts = AlertRepository(db)
        self.services = ServiceRepository(db)
        self.users = UserRepository(db)

    # ---- queries ---------------------------------------------------------------

    def list(
        self,
        *,
        status: IncidentStatus | None = None,
        severity=None,
        service_id=None,
        q: str | None = None,
        open_only: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Incident], int]:
        return self.incidents.list(
            status=status,
            severity=severity,
            service_id=service_id,
            q=q,
            open_only=open_only,
            limit=limit,
            offset=offset,
        )

    def get_or_404(self, incident_id: uuid.UUID) -> Incident:
        incident = self.incidents.get(incident_id)
        if incident is None:
            raise NotFoundError("Incident not found")
        return incident

    def get_detail_or_404(self, incident_id: uuid.UUID) -> Incident:
        incident = self.incidents.get_detail(incident_id)
        if incident is None:
            raise NotFoundError("Incident not found")
        return incident

    def to_detail(self, incident: Incident) -> IncidentDetail:
        detail = IncidentDetail.model_validate(incident)
        detail.allowed_next_statuses = allowed_transitions(incident.status)
        detail.linked_alerts = [
            {
                "alert_id": str(link.alert_id),
                "title": link.alert.title if link.alert else None,
                "rule": link.alert.rule.value if link.alert else None,
                "severity": link.alert.severity.value if link.alert else None,
                "status": link.alert.status.value if link.alert else None,
                "role": link.role,
                "correlation_score": link.correlation_score,
                "correlation_reasons": link.correlation_reasons,
                "linked_at": link.linked_at.isoformat() if link.linked_at else None,
            }
            for link in incident.alert_links
        ]
        return detail

    # ---- creation --------------------------------------------------------------

    def create(self, data: IncidentCreate, actor: User | None) -> Incident:
        alert = None
        if data.source_alert_id is not None:
            alert = self.alerts.get(data.source_alert_id)
            if alert is None:
                raise NotFoundError("Source alert not found")
            if alert.incident_id is not None:
                raise ConflictError("This alert is already linked to an incident")
        return self._create(data, actor, alert)

    def create_from_alert(self, alert: Alert, actor: User | None) -> Incident:
        if alert.incident_id is not None:
            existing = self.incidents.get(alert.incident_id)
            if (
                actor is not None
                and existing is not None
                and existing.created_by is None
                and existing.source_alert_id == alert.id
                and existing.status == IncidentStatus.open
                and alert.status == AlertStatus.open
            ):
                alert.status = AlertStatus.acknowledged
                alert.acknowledged_at = utcnow()
                alert.acknowledged_by = actor.id
                self._add_event(
                    existing.id,
                    IncidentEventType.alert_linked,
                    (
                        f"Incident {existing.reference} created from alert '{alert.title}' "
                        f"was adopted by {actor.full_name}."
                    ),
                    actor=actor,
                    metadata={"source_alert_id": str(alert.id)},
                )
                self.db.commit()
                return self.incidents.get(existing.id)
            raise ConflictError("This alert is already linked to an incident")
        data = IncidentCreate(
            title=alert.title,
            summary=alert.description,
            severity=alert.severity,
            service_id=alert.service_id,
            source_alert_id=alert.id,
        )
        incident = self._create(data, actor, alert)
        self.db.refresh(alert)
        return incident

    def _create(self, data: IncidentCreate, actor: User | None, alert: Alert | None) -> Incident:
        if data.service_id is not None and self.services.get(data.service_id) is None:
            raise NotFoundError("Service not found")
        if data.assigned_to is not None and self.users.get(data.assigned_to) is None:
            raise NotFoundError("Assignee not found")

        incident = Incident(
            title=data.title,
            summary=data.summary,
            severity=data.severity,
            status=IncidentStatus.open,
            service_id=data.service_id or (alert.service_id if alert is not None else None),
            source_alert_id=alert.id if alert is not None else data.source_alert_id,
            assigned_to=data.assigned_to,
            created_by=actor.id if actor is not None else None,
        )
        self.db.add(incident)
        self.db.flush()

        if alert is not None:
            alert.incident = incident
            if actor is not None and alert.status == AlertStatus.open:
                alert.status = AlertStatus.acknowledged
                alert.acknowledged_at = utcnow()
                alert.acknowledged_by = actor.id

        origin = actor.full_name if actor is not None else "the SENTINEL alert engine"
        metadata = {"source_alert_id": str(alert.id)} if alert is not None else {}
        if alert is not None:
            message = f"Incident {incident.reference} created from alert '{alert.title}' by {origin}."
        else:
            message = f"Incident {incident.reference} created manually by {origin}."
        self._add_event(
            incident.id,
            IncidentEventType.created,
            message,
            actor=actor,
            metadata=metadata,
        )
        self._link_slo_impact(incident, opened=True)
        self.db.commit()
        return self.incidents.get(incident.id)

    def _link_slo_impact(self, incident: Incident, *, opened: bool = False, resolved: bool = False) -> None:
        try:
            from app.services.sre_service import SREService

            service = SREService(self.db)
            if opened:
                service.on_incident_opened(incident)
            if resolved:
                service.on_incident_resolved(incident)
        except Exception:  # noqa: BLE001 - SLO linkage must not block incident handling
            import logging

            logging.getLogger("sentinel.incidents").exception("Failed to update SLO impact links")

    # ---- updates ---------------------------------------------------------------

    def update(self, incident_id: uuid.UUID, data: IncidentUpdate, actor: User) -> IncidentDetail:
        incident = self.get_detail_or_404(incident_id)
        provided = data.model_fields_set
        changes: list[str] = []

        if "title" in provided and data.title is not None and data.title != incident.title:
            incident.title = data.title
            changes.append("title")
        if "summary" in provided and data.summary is not None and data.summary != incident.summary:
            incident.summary = data.summary
            changes.append("summary")
        if "severity" in provided and data.severity is not None and data.severity != incident.severity:
            incident.severity = data.severity
            changes.append(f"severity → {data.severity.value}")
        if "assigned_to" in provided:
            if data.assigned_to is None:
                if incident.assigned_to is not None:
                    incident.assigned_to = None
                    changes.append("unassigned")
            else:
                assignee = self.users.get(data.assigned_to)
                if assignee is None:
                    raise NotFoundError("Assignee not found")
                if incident.assigned_to != assignee.id:
                    incident.assigned_to = assignee.id
                    changes.append(f"assignee → {assignee.full_name}")
        if "root_cause" in provided and data.root_cause != incident.root_cause:
            incident.root_cause = data.root_cause
            changes.append("root cause")
        if (
            "resolution_summary" in provided
            and data.resolution_summary != incident.resolution_summary
        ):
            incident.resolution_summary = data.resolution_summary
            changes.append("resolution summary")

        if changes:
            self._add_event(
                incident.id,
                IncidentEventType.details_updated,
                f"Incident details updated: {', '.join(changes)}.",
                actor=actor,
                metadata={"fields": changes},
            )
        self.db.commit()
        return self._fresh_detail(incident_id)

    def change_status(
        self, incident_id: uuid.UUID, data: IncidentStatusUpdate, actor: User
    ) -> IncidentDetail:
        incident = self.get_detail_or_404(incident_id)
        target = data.status
        previous = incident.status
        if target == previous:
            raise BadRequestError(f"Incident is already in status '{target.value}'")
        if target not in allowed_transitions(previous):
            raise BadRequestError(
                f"Cannot move incident from '{previous.value}' to '{target.value}'",
                details={"allowed": [s.value for s in allowed_transitions(previous)]},
            )

        now = utcnow()
        incident.status = target
        if target == IncidentStatus.investigating:
            incident.acknowledged_at = incident.acknowledged_at or now
            if previous in (IncidentStatus.resolved, IncidentStatus.closed):
                incident.resolved_at = None
                incident.closed_at = None
        if target == IncidentStatus.resolved:
            incident.resolved_at = now
            if data.resolution_summary:
                incident.resolution_summary = data.resolution_summary
        if target == IncidentStatus.closed:
            incident.closed_at = now

        if target in (IncidentStatus.resolved, IncidentStatus.closed) and incident.source_alert is not None:
            alert = incident.source_alert
            if alert.status != AlertStatus.resolved:
                alert.status = AlertStatus.resolved
                alert.resolved_at = now
                alert.resolved_by = actor.id
                alert.resolution_note = f"Resolved via incident {incident.reference}."

        if data.message:
            message = f"{data.message} (status: {previous.value} → {target.value})"
        else:
            message = f"Status changed from {previous.value} to {target.value}."
        self._add_event(
            incident.id,
            IncidentEventType.status_changed,
            message,
            actor=actor,
            from_status=previous,
            to_status=target,
            metadata={"resolution_summary": data.resolution_summary} if data.resolution_summary else None,
        )
        if target in (IncidentStatus.resolved, IncidentStatus.closed):
            self._link_slo_impact(incident, resolved=True)
        self.db.commit()
        return self._fresh_detail(incident_id)

    def add_note(self, incident_id: uuid.UUID, message: str, actor: User) -> IncidentDetail:
        incident = self.get_detail_or_404(incident_id)
        self._add_event(incident.id, IncidentEventType.note_added, message, actor=actor)
        self.db.commit()
        return self._fresh_detail(incident_id)

    def request_investigation(self, incident_id: uuid.UUID, actor: User) -> Investigation:
        from app.services.ai_investigator import AIInvestigator

        return AIInvestigator(self.db).investigate(incident_id, actor=actor, trigger="manual")

    # ---- helpers ---------------------------------------------------------------

    def _add_event(
        self,
        incident_id: uuid.UUID,
        event_type: IncidentEventType,
        message: str,
        *,
        actor: User | None = None,
        from_status: IncidentStatus | None = None,
        to_status: IncidentStatus | None = None,
        metadata: dict | None = None,
    ) -> IncidentEvent:
        event = IncidentEvent(
            incident_id=incident_id,
            event_type=event_type,
            message=message,
            actor_id=actor.id if actor is not None else None,
            from_status=from_status,
            to_status=to_status,
            event_metadata=metadata or {},
        )
        self.db.add(event)
        return event

    def _fresh_detail(self, incident_id: uuid.UUID) -> IncidentDetail:
        self.db.expire_all()
        return self.to_detail(self.get_detail_or_404(incident_id))


def to_incident_read(incident: Incident) -> IncidentRead:
    return IncidentRead.model_validate(incident)
