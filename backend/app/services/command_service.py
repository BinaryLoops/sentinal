"""Incident Command Center core service: roles, timeline, comments, decisions, handovers, dashboard."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.models.command import (
    CommandAuditEvent,
    EscalationPolicy,
    IncidentCommandAssignment,
    IncidentComment,
    IncidentCommunication,
    IncidentDecision,
    IncidentEscalation,
    IncidentHandover,
    IncidentPostmortem,
    IncidentTimelineEvent,
    PostmortemActionItem,
)
from app.models.enums import (
    AlertSeverity,
    CommandAssignmentStatus,
    CommandRole,
    CommentAuthorType,
    CommunicationStatus,
    DecisionStatus,
    EscalationStatus,
    HandoverStatus,
    IncidentStatus,
    PostmortemStatus,
    RemediationPlanStatus,
    TimelineEventType,
    TimelineSource,
    TimelineVisibility,
)
from app.models.incident import Incident
from app.models.remediation import RemediationPlan
from app.models.user import User
from app.security.permissions import Permission
from app.services.command_common import (
    active_assignments,
    active_roles,
    actor_permission,
    append_timeline,
    as_utc,
    assert_responder,
    display_name,
    enum_value,
    get_incident,
    get_user,
    has_command_capability,
    is_org_admin,
    record_audit,
    require_commander,
    require_external_voice,
    sync_timeline_from_sources,
    timeline_event_to_dict,
    utcnow,
    validate_references,
)
from app.services.command_serializers import (
    assignment_to_dict,
    audit_to_dict,
    comment_to_dict,
    communication_to_dict,
    decision_to_dict,
    escalation_to_dict,
    handover_to_dict,
    postmortem_to_dict,
    timeline_event_to_dict as event_dict,
)

CRITICAL_ROLES = (
    CommandRole.incident_commander,
    CommandRole.deputy_commander,
    CommandRole.technical_lead,
    CommandRole.communications_lead,
    CommandRole.scribe,
)

MANUAL_TIMELINE_TYPES = {
    TimelineEventType.note,
    TimelineEventType.decision,
    TimelineEventType.link,
    TimelineEventType.evidence,
    TimelineEventType.communication,
    TimelineEventType.external_update,
    TimelineEventType.handover,
    TimelineEventType.postmortem,
}

ACTIVE_INCIDENT_STATUSES = (
    IncidentStatus.open,
    IncidentStatus.investigating,
    IncidentStatus.identified,
    IncidentStatus.monitoring,
)


class CommandService:
    def __init__(self, db: Session):
        self.db = db

    # ------------------------------------------------------------------ roles

    def _require_role_management(self, incident: Incident, actor: User) -> None:
        if is_org_admin(actor):
            return
        assert_responder(self.db, incident, actor)
        if has_command_capability(
            self.db,
            incident.id,
            actor,
            (CommandRole.incident_commander, CommandRole.deputy_commander),
        ):
            return
        if not active_assignments(self.db, incident.id):
            return
        raise ForbiddenError(
            "Only the incident commander, deputy commander, or an organization admin can manage command roles"
        )

    def list_roles(self, organization_id: uuid.UUID, incident_id: uuid.UUID) -> dict:
        incident = get_incident(self.db, organization_id, incident_id)
        rows = list(
            self.db.scalars(
                select(IncidentCommandAssignment)
                .where(IncidentCommandAssignment.incident_id == incident.id)
                .order_by(IncidentCommandAssignment.assigned_at.desc())
            )
        )
        active = [assignment_to_dict(r) for r in rows if r.status == CommandAssignmentStatus.active]
        history = [
            assignment_to_dict(r) for r in rows if r.status != CommandAssignmentStatus.active
        ]
        filled = {r.role for r in rows if r.status == CommandAssignmentStatus.active}
        missing = [role for role in CRITICAL_ROLES if role not in filled]
        return {
            "incident_id": incident.id,
            "active": active,
            "history": history,
            "filled_roles": [role for role in CRITICAL_ROLES if role in filled],
            "missing_roles": missing,
            "coverage": round((len(CRITICAL_ROLES) - len(missing)) / len(CRITICAL_ROLES), 3),
        }

    def _release_assignment(
        self,
        assignment: IncidentCommandAssignment,
        actor: User,
        status: CommandAssignmentStatus,
        reason: str | None,
    ) -> None:
        assignment.status = status
        assignment.ended_at = utcnow()
        assignment.ended_by = actor.id
        assignment.ended_by_name = display_name(actor)
        assignment.ended_reason = reason
        self.db.flush()

    def _create_assignment(
        self,
        incident: Incident,
        user: User,
        role: CommandRole,
        actor: User,
        *,
        scope: str = "",
        notes: str | None = None,
        reason: str | None = None,
    ) -> IncidentCommandAssignment:
        row = IncidentCommandAssignment(
            organization_id=incident.organization_id,
            incident_id=incident.id,
            user_id=user.id,
            user_name=display_name(user),
            role=role,
            status=CommandAssignmentStatus.active,
            scope=scope or "",
            notes=notes,
            assignment_reason=reason,
            assigned_by=actor.id,
            assigned_by_name=display_name(actor),
            assigned_at=utcnow(),
        )
        self.db.add(row)
        self.db.flush()
        return row

    def assign_role(
        self,
        organization_id: uuid.UUID,
        incident_id: uuid.UUID,
        actor: User,
        payload: dict,
    ) -> tuple[IncidentCommandAssignment, bool]:
        incident = get_incident(self.db, organization_id, incident_id)
        self._require_role_management(incident, actor)
        try:
            role = CommandRole(payload["role"])
        except ValueError:
            raise BadRequestError(f"Invalid command role: {payload['role']}") from None
        target = get_user(self.db, organization_id, payload["user_id"])
        if not target.is_active:
            raise BadRequestError("Cannot assign a role to an inactive user")

        existing = self.db.scalar(
            select(IncidentCommandAssignment).where(
                IncidentCommandAssignment.incident_id == incident.id,
                IncidentCommandAssignment.user_id == target.id,
                IncidentCommandAssignment.role == role,
                IncidentCommandAssignment.status == CommandAssignmentStatus.active,
            )
        )
        if existing is not None:
            return existing, False

        if role == CommandRole.incident_commander:
            current = self.db.scalar(
                select(IncidentCommandAssignment).where(
                    IncidentCommandAssignment.incident_id == incident.id,
                    IncidentCommandAssignment.role == CommandRole.incident_commander,
                    IncidentCommandAssignment.status == CommandAssignmentStatus.active,
                )
            )
            if current is not None:
                raise ConflictError(
                    "An active incident commander already exists; use the transfer action"
                )

        row = self._create_assignment(
            incident,
            target,
            role,
            actor,
            scope=str(payload.get("scope") or ""),
            notes=payload.get("notes"),
            reason=payload.get("reason"),
        )
        title = f"{display_name(target)} assigned as {role.value}"
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.role_change,
            title=title,
            body=str(payload.get("reason") or payload.get("notes") or ""),
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human,
            actor=actor,
            metadata={
                "assignment_id": str(row.id),
                "role": role.value,
                "user_id": str(target.id),
                "user_name": display_name(target),
                "action": "assigned",
            },
            references=[{"type": "user", "id": str(target.id)}],
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="role.assigned",
            incident_id=incident.id,
            entity_type="command_assignment",
            entity_id=str(row.id),
            summary=title,
            details={"role": role.value, "user_id": str(target.id)},
        )
        return row, True

    def release_role(
        self,
        organization_id: uuid.UUID,
        incident_id: uuid.UUID,
        assignment_id: uuid.UUID,
        actor: User,
        reason: str | None = None,
    ) -> IncidentCommandAssignment:
        incident = get_incident(self.db, organization_id, incident_id)
        assignment = self.db.scalar(
            select(IncidentCommandAssignment).where(
                IncidentCommandAssignment.id == assignment_id,
                IncidentCommandAssignment.incident_id == incident.id,
            )
        )
        if assignment is None:
            raise NotFoundError("Role assignment not found")
        if assignment.status != CommandAssignmentStatus.active:
            raise ConflictError("Role assignment is no longer active")
        is_self = assignment.user_id == actor.id
        if not is_self:
            self._require_role_management(incident, actor)
        else:
            assert_responder(self.db, incident, actor)
        if assignment.role == CommandRole.incident_commander and not is_org_admin(actor):
            raise ConflictError(
                "The incident commander role cannot be released directly; transfer command instead"
            )
        self._release_assignment(assignment, actor, CommandAssignmentStatus.released, reason)
        title = f"{assignment.user_name} released from {assignment.role.value}"
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.role_change,
            title=title,
            body=reason or "",
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human,
            actor=actor,
            metadata={
                "assignment_id": str(assignment.id),
                "role": assignment.role.value,
                "user_id": str(assignment.user_id) if assignment.user_id else None,
                "action": "released",
            },
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="role.released",
            incident_id=incident.id,
            entity_type="command_assignment",
            entity_id=str(assignment.id),
            summary=title,
            details={"role": assignment.role.value, "reason": reason or ""},
        )
        return assignment

    def _active_commander(self, incident_id: uuid.UUID) -> IncidentCommandAssignment | None:
        return self.db.scalar(
            select(IncidentCommandAssignment).where(
                IncidentCommandAssignment.incident_id == incident_id,
                IncidentCommandAssignment.role == CommandRole.incident_commander,
                IncidentCommandAssignment.status == CommandAssignmentStatus.active,
            )
        )

    def transfer_commander(
        self,
        organization_id: uuid.UUID,
        incident_id: uuid.UUID,
        actor: User,
        to_user_id: uuid.UUID,
        reason: str,
        notes: str | None = None,
    ) -> IncidentCommandAssignment:
        incident = get_incident(self.db, organization_id, incident_id)
        assert_responder(self.db, incident, actor)
        current = self._active_commander(incident.id)
        allowed = is_org_admin(actor) or (current is not None and current.user_id == actor.id)
        if not allowed:
            raise ForbiddenError("Only the current incident commander or an admin can transfer command")
        target = get_user(self.db, organization_id, to_user_id)
        if not target.is_active:
            raise BadRequestError("Cannot transfer command to an inactive user")
        if current is not None and current.user_id == target.id:
            raise BadRequestError("The target user is already the incident commander")
        reason = (reason or "").strip()
        if len(reason) < 3:
            raise BadRequestError("A transfer reason is required")
        if current is not None:
            self._release_assignment(
                current,
                actor,
                CommandAssignmentStatus.transferred,
                f"Transferred to {display_name(target)}: {reason}",
            )
        row = self._create_assignment(
            incident,
            target,
            CommandRole.incident_commander,
            actor,
            notes=notes,
            reason=f"Transfer: {reason}",
        )
        title = f"Command transferred to {display_name(target)}"
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.role_change,
            title=title,
            body=reason,
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human,
            actor=actor,
            metadata={
                "assignment_id": str(row.id),
                "role": CommandRole.incident_commander.value,
                "user_id": str(target.id),
                "user_name": display_name(target),
                "action": "transferred",
                "from_user_id": str(current.user_id) if current and current.user_id else None,
                "reason": reason,
            },
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="role.commander_transferred",
            incident_id=incident.id,
            entity_type="command_assignment",
            entity_id=str(row.id),
            summary=title,
            details={
                "to_user_id": str(target.id),
                "from_user_id": str(current.user_id) if current and current.user_id else None,
                "reason": reason,
            },
        )
        return row

    def takeover_commander(
        self,
        organization_id: uuid.UUID,
        incident_id: uuid.UUID,
        actor: User,
        reason: str,
    ) -> IncidentCommandAssignment:
        incident = get_incident(self.db, organization_id, incident_id)
        assert_responder(self.db, incident, actor)
        reason = (reason or "").strip()
        if len(reason) < 3:
            raise BadRequestError("A takeover reason is required")
        deputy = self.db.scalar(
            select(IncidentCommandAssignment).where(
                IncidentCommandAssignment.incident_id == incident.id,
                IncidentCommandAssignment.user_id == actor.id,
                IncidentCommandAssignment.role == CommandRole.deputy_commander,
                IncidentCommandAssignment.status == CommandAssignmentStatus.active,
            )
        )
        if deputy is None:
            raise ForbiddenError("Only an active deputy commander can take over command")
        current = self._active_commander(incident.id)
        if current is not None and current.user_id == actor.id:
            raise ConflictError("You are already the incident commander")
        if current is not None:
            self._release_assignment(
                current,
                actor,
                CommandAssignmentStatus.transferred,
                f"Takeover by deputy commander: {reason}",
            )
        self._release_assignment(
            deputy,
            actor,
            CommandAssignmentStatus.transferred,
            f"Promoted to incident commander via takeover: {reason}",
        )
        row = self._create_assignment(
            incident,
            actor,
            CommandRole.incident_commander,
            actor,
            reason=f"Deputy takeover: {reason}",
        )
        title = f"Command taken over by deputy {display_name(actor)}"
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.role_change,
            title=title,
            body=reason,
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human,
            actor=actor,
            metadata={
                "assignment_id": str(row.id),
                "role": CommandRole.incident_commander.value,
                "user_id": str(actor.id),
                "user_name": display_name(actor),
                "action": "takeover",
                "previous_commander_id": str(current.user_id) if current and current.user_id else None,
                "reason": reason,
            },
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="role.commander_takeover",
            incident_id=incident.id,
            entity_type="command_assignment",
            entity_id=str(row.id),
            summary=title,
            details={
                "reason": reason,
                "previous_commander_id": str(current.user_id) if current and current.user_id else None,
            },
        )
        return row

    # --------------------------------------------------------------- timeline

    def list_timeline(
        self,
        organization_id: uuid.UUID,
        incident_id: uuid.UUID,
        *,
        event_types: list[TimelineEventType] | None = None,
        visibilities: list[TimelineVisibility] | None = None,
        pinned: bool | None = None,
        order: str = "asc",
        limit: int = 50,
        cursor: str | None = None,
    ) -> dict:
        incident = get_incident(self.db, organization_id, incident_id)
        sync_timeline_from_sources(self.db, incident)
        self.db.flush()
        limit = max(1, min(limit, 200))
        query = select(IncidentTimelineEvent).where(
            IncidentTimelineEvent.incident_id == incident.id
        )
        if event_types:
            query = query.where(IncidentTimelineEvent.event_type.in_(event_types))
        if visibilities:
            query = query.where(IncidentTimelineEvent.visibility.in_(visibilities))
        if pinned is not None:
            query = query.where(IncidentTimelineEvent.pinned.is_(pinned))

        descending = order == "desc"
        cursor_seq: int | None = None
        if cursor:
            try:
                cursor_seq = int(cursor)
            except ValueError:
                raise BadRequestError("Invalid timeline cursor") from None

        if descending:
            if cursor_seq is not None:
                query = query.where(IncidentTimelineEvent.seq < cursor_seq)
            query = query.order_by(IncidentTimelineEvent.seq.desc())
        else:
            if cursor_seq is not None:
                query = query.where(IncidentTimelineEvent.seq > cursor_seq)
            query = query.order_by(IncidentTimelineEvent.seq.asc())
        rows = list(self.db.scalars(query.limit(limit + 1)))
        has_more = len(rows) > limit
        rows = rows[:limit]
        next_cursor = str(rows[-1].seq) if rows and has_more else None
        return {
            "items": [event_dict(r) for r in rows],
            "next_cursor": next_cursor,
            "has_more": has_more,
        }

    def get_timeline_entry(
        self, organization_id: uuid.UUID, incident_id: uuid.UUID, event_id: uuid.UUID
    ) -> IncidentTimelineEvent:
        incident = get_incident(self.db, organization_id, incident_id)
        event = self.db.scalar(
            select(IncidentTimelineEvent).where(
                IncidentTimelineEvent.id == event_id,
                IncidentTimelineEvent.incident_id == incident.id,
            )
        )
        if event is None:
            raise NotFoundError("Timeline entry not found")
        return event

    def create_timeline_entry(
        self,
        organization_id: uuid.UUID,
        incident_id: uuid.UUID,
        actor: User,
        payload: dict,
        *,
        idempotency_key: str | None = None,
        corrects_event_id: uuid.UUID | None = None,
    ) -> tuple[IncidentTimelineEvent, bool]:
        incident = get_incident(self.db, organization_id, incident_id)
        assert_responder(self.db, incident, actor)
        key = idempotency_key or payload.get("idempotency_key")
        if key:
            existing = self.db.scalar(
                select(IncidentTimelineEvent).where(
                    IncidentTimelineEvent.incident_id == incident.id,
                    IncidentTimelineEvent.idempotency_key == key,
                )
            )
            if existing is not None:
                return existing, False

        try:
            event_type = TimelineEventType(payload.get("event_type") or TimelineEventType.note.value)
        except ValueError:
            raise BadRequestError("Invalid timeline event_type") from None
        if event_type not in MANUAL_TIMELINE_TYPES:
            raise BadRequestError(f"event_type '{event_type.value}' is system-managed")
        try:
            visibility = TimelineVisibility(
                payload.get("visibility") or TimelineVisibility.responders.value
            )
        except ValueError:
            raise BadRequestError(
                "visibility must be internal, responders, stakeholders or public"
            ) from None
        if visibility in (TimelineVisibility.stakeholders, TimelineVisibility.public) or (
            event_type == TimelineEventType.external_update
        ):
            require_external_voice(self.db, incident, actor)
        if event_type == TimelineEventType.external_update and visibility == TimelineVisibility.responders:
            visibility = TimelineVisibility.stakeholders

        title = (payload.get("title") or "").strip()
        body = (payload.get("body") or "").strip()
        references = validate_references(self.db, organization_id, payload.get("references"))
        metadata = dict(payload.get("metadata") or {})
        if corrects_event_id is not None:
            original = self.get_timeline_entry(organization_id, incident_id, corrects_event_id)
            event_type = TimelineEventType.note
            references = [{"type": "timeline_event", "id": str(original.id)}] + [
                ref for ref in references if ref.get("type") != "timeline_event"
            ]
            metadata["corrects_event_id"] = str(original.id)
            if not title:
                title = f"Correction to: {original.title}"[:240]
            if not body:
                raise BadRequestError("A correction requires body text")
        if not title and not body:
            raise BadRequestError("A timeline entry requires a title or body")
        if not title:
            title = body[:80]

        row, _ = append_timeline(
            self.db,
            incident,
            event_type=event_type,
            title=title,
            body=body,
            visibility=visibility,
            source=TimelineSource.human,
            actor=actor,
            metadata=metadata,
            references=references,
            idempotency_key=key,
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="timeline.correction" if corrects_event_id else "timeline.created",
            incident_id=incident.id,
            entity_type="timeline_event",
            entity_id=str(row.id),
            summary=title,
            details={"event_type": event_type.value, "visibility": visibility.value},
        )
        return row, True

    def pin_timeline_entry(
        self,
        organization_id: uuid.UUID,
        incident_id: uuid.UUID,
        event_id: uuid.UUID,
        actor: User,
        pinned: bool,
    ) -> IncidentTimelineEvent:
        incident = get_incident(self.db, organization_id, incident_id)
        assert_responder(self.db, incident, actor)
        require_commander(self.db, incident, actor)
        event = self.get_timeline_entry(organization_id, incident_id, event_id)
        event.pinned = pinned
        if pinned:
            event.pinned_by = actor.id
            event.pinned_by_name = display_name(actor)
            event.pinned_at = utcnow()
        else:
            event.pinned_by = None
            event.pinned_by_name = ""
            event.pinned_at = None
        self.db.flush()
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="timeline.pinned" if pinned else "timeline.unpinned",
            incident_id=incident.id,
            entity_type="timeline_event",
            entity_id=str(event.id),
            summary=f"{'Pinned' if pinned else 'Unpinned'}: {event.title}",
        )
        return event

    def export_timeline(
        self,
        organization_id: uuid.UUID,
        incident_id: uuid.UUID,
        *,
        format: str = "markdown",
        audience: str = "internal",
    ) -> dict:
        incident = get_incident(self.db, organization_id, incident_id)
        sync_timeline_from_sources(self.db, incident)
        self.db.flush()
        query = select(IncidentTimelineEvent).where(
            IncidentTimelineEvent.incident_id == incident.id
        )
        if audience == "public":
            query = query.where(IncidentTimelineEvent.visibility == TimelineVisibility.public)
        elif audience == "stakeholders":
            query = query.where(
                IncidentTimelineEvent.visibility.in_(
                    [
                        TimelineVisibility.responders,
                        TimelineVisibility.stakeholders,
                        TimelineVisibility.public,
                    ]
                )
            )
        elif audience != "internal":
            raise BadRequestError("audience must be internal, stakeholders or public")
        rows = list(
            self.db.scalars(
                query.order_by(IncidentTimelineEvent.created_at.asc(), IncidentTimelineEvent.seq.asc())
            )
        )
        entries = [timeline_event_to_dict(r) for r in rows]
        generated_at = utcnow()
        if format == "json":
            return {
                "format": "json",
                "audience": audience,
                "incident_id": incident.id,
                "incident_reference": incident.reference,
                "generated_at": generated_at,
                "entries": entries,
            }
        if format != "markdown":
            raise BadRequestError("format must be markdown or json")
        lines = [
            f"# Incident {incident.reference} — {incident.title}",
            "",
            f"- Status: {enum_value(incident.status)}",
            f"- Severity: {enum_value(incident.severity)}",
            f"- Audience: {audience}",
            f"- Exported at: {generated_at.strftime('%Y-%m-%d %H:%M UTC')}",
            "",
            "## Timeline",
            "",
        ]
        if not entries:
            lines.append("_No timeline entries for this audience._")
        for entry in entries:
            when = entry["created_at"].strftime("%Y-%m-%d %H:%M UTC") if entry["created_at"] else ""
            pin = " (pinned)" if entry["pinned"] else ""
            lines.append(f"### {when} — {entry['title']}{pin}")
            lines.append("")
            lines.append(
                f"Type: {enum_value(entry['event_type'])} · Visibility: {enum_value(entry['visibility'])} · By: {entry['actor_name']}"
            )
            lines.append("")
            if entry["body"]:
                lines.append(entry["body"])
                lines.append("")
        return {
            "format": "markdown",
            "audience": audience,
            "incident_id": incident.id,
            "incident_reference": incident.reference,
            "generated_at": generated_at,
            "markdown": "\n".join(lines).rstrip() + "\n",
        }

    # --------------------------------------------------------------- comments

    def list_comments(
        self,
        organization_id: uuid.UUID,
        incident_id: uuid.UUID,
        *,
        include_internal: bool = True,
    ) -> list[dict]:
        incident = get_incident(self.db, organization_id, incident_id)
        query = select(IncidentComment).where(IncidentComment.incident_id == incident.id)
        if not include_internal:
            query = query.where(IncidentComment.is_internal_note.is_(False))
        rows = list(self.db.scalars(query.order_by(IncidentComment.created_at.asc())))
        return [comment_to_dict(row) for row in rows]

    def create_comment(
        self,
        organization_id: uuid.UUID,
        incident_id: uuid.UUID,
        actor: User,
        payload: dict,
        *,
        idempotency_key: str | None = None,
    ) -> tuple[IncidentComment, bool]:
        incident = get_incident(self.db, organization_id, incident_id)
        assert_responder(self.db, incident, actor)
        key = idempotency_key or payload.get("idempotency_key")
        if key:
            existing = self.db.scalar(
                select(IncidentComment).where(
                    IncidentComment.incident_id == incident.id,
                    IncidentComment.idempotency_key == key,
                )
            )
            if existing is not None:
                return existing, False
        body = (payload.get("body") or "").strip()
        if not body:
            raise BadRequestError("Comment body cannot be blank")
        parent_id = payload.get("parent_id")
        if parent_id is not None:
            parent = self.db.scalar(
                select(IncidentComment).where(
                    IncidentComment.id == parent_id,
                    IncidentComment.incident_id == incident.id,
                )
            )
            if parent is None:
                raise BadRequestError("Parent comment not found on this incident")
        is_internal = bool(payload.get("is_internal_note", False))
        visibility = (
            TimelineVisibility.internal
            if is_internal
            else TimelineVisibility(payload.get("visibility") or TimelineVisibility.responders.value)
        )
        if visibility in (TimelineVisibility.stakeholders, TimelineVisibility.public):
            require_external_voice(self.db, incident, actor)
        row = IncidentComment(
            organization_id=organization_id,
            incident_id=incident.id,
            parent_id=parent_id,
            author_id=actor.id,
            author_name=display_name(actor),
            author_type=CommentAuthorType.human,
            body=body,
            is_internal_note=is_internal,
            visibility=visibility,
            idempotency_key=key,
            created_at=utcnow(),
        )
        self.db.add(row)
        self.db.flush()
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.comment,
            title=("Internal note" if is_internal else "Comment")
            + f" from {display_name(actor)}",
            body=body,
            visibility=visibility,
            source=TimelineSource.human,
            actor=actor,
            metadata={
                "comment_id": str(row.id),
                "parent_id": str(parent_id) if parent_id else None,
                "is_internal_note": is_internal,
            },
            references=[{"type": "comment", "id": str(row.id)}],
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="comment.created",
            incident_id=incident.id,
            entity_type="comment",
            entity_id=str(row.id),
            summary=("Internal note" if is_internal else "Comment") + f" by {display_name(actor)}",
            details={"parent_id": str(parent_id) if parent_id else None, "is_internal_note": is_internal},
        )
        return row, True

    # -------------------------------------------------------------- decisions

    def list_decisions(self, organization_id: uuid.UUID, incident_id: uuid.UUID) -> list[IncidentDecision]:
        incident = get_incident(self.db, organization_id, incident_id)
        return list(
            self.db.scalars(
                select(IncidentDecision)
                .where(IncidentDecision.incident_id == incident.id)
                .order_by(IncidentDecision.created_at.asc())
            )
        )

    def get_decision(self, organization_id: uuid.UUID, decision_id: uuid.UUID) -> IncidentDecision:
        decision = self.db.scalar(
            select(IncidentDecision).where(
                IncidentDecision.id == decision_id,
                IncidentDecision.organization_id == organization_id,
            )
        )
        if decision is None:
            raise NotFoundError("Decision not found")
        return decision

    def _new_decision(
        self,
        incident: Incident,
        actor: User,
        payload: dict,
        *,
        supersedes_id: uuid.UUID | None = None,
    ) -> IncidentDecision:
        title = (payload.get("title") or "").strip()
        rationale = (payload.get("rationale") or "").strip()
        if len(title) < 3:
            raise BadRequestError("Decision title must be at least 3 characters")
        if not rationale:
            raise BadRequestError("Decision rationale is required")
        evidence_refs = validate_references(self.db, incident.organization_id, payload.get("evidence_refs"))
        now = utcnow()
        row = IncidentDecision(
            organization_id=incident.organization_id,
            incident_id=incident.id,
            title=title[:240],
            rationale=rationale,
            alternatives=list(payload.get("alternatives") or []),
            status=DecisionStatus.proposed,
            proposed_by=actor.id,
            proposed_by_name=display_name(actor),
            participants=[str(p) for p in (payload.get("participants") or [])],
            evidence_refs=evidence_refs,
            impact=str(payload.get("impact") or ""),
            review_at=payload.get("review_at"),
            supersedes_id=supersedes_id,
            history=[
                {
                    "status": DecisionStatus.proposed.value,
                    "at": now.isoformat(),
                    "by": display_name(actor),
                    "note": "",
                }
            ],
            idempotency_key=payload.get("idempotency_key"),
            created_at=now,
        )
        self.db.add(row)
        self.db.flush()
        return row

    def create_decision(
        self,
        organization_id: uuid.UUID,
        incident_id: uuid.UUID,
        actor: User,
        payload: dict,
        *,
        idempotency_key: str | None = None,
    ) -> tuple[IncidentDecision, bool]:
        incident = get_incident(self.db, organization_id, incident_id)
        assert_responder(self.db, incident, actor)
        key = idempotency_key or payload.get("idempotency_key")
        if key:
            existing = self.db.scalar(
                select(IncidentDecision).where(
                    IncidentDecision.incident_id == incident.id,
                    IncidentDecision.idempotency_key == key,
                )
            )
            if existing is not None:
                return existing, False
        payload = {**payload, "idempotency_key": key}
        row = self._new_decision(incident, actor, payload)
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.decision,
            title=f"Decision proposed: {row.title}",
            body=row.rationale,
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human,
            actor=actor,
            metadata={"decision_id": str(row.id), "status": row.status.value},
            references=[{"type": "decision", "id": str(row.id)}],
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="decision.created",
            incident_id=incident.id,
            entity_type="decision",
            entity_id=str(row.id),
            summary=f"Decision proposed: {row.title}",
        )
        return row, True

    def update_decision_status(
        self,
        organization_id: uuid.UUID,
        decision_id: uuid.UUID,
        actor: User,
        status: DecisionStatus,
        note: str = "",
    ) -> IncidentDecision:
        decision = self.get_decision(organization_id, decision_id)
        incident = get_incident(self.db, organization_id, decision.incident_id)
        assert_responder(self.db, incident, actor)
        if status not in (DecisionStatus.accepted, DecisionStatus.rejected):
            raise BadRequestError("Decision status can only move to accepted or rejected")
        if decision.status != DecisionStatus.proposed:
            raise ConflictError(f"Decision is already {decision.status.value}")
        now = utcnow()
        decision.status = status
        decision.decided_by = actor.id
        decision.decided_by_name = display_name(actor)
        decision.decided_at = now
        decision.history = list(decision.history or []) + [
            {"status": status.value, "at": now.isoformat(), "by": display_name(actor), "note": note or ""}
        ]
        self.db.flush()
        title = f"Decision {status.value}: {decision.title}"
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.decision,
            title=title,
            body=note or decision.rationale,
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human,
            actor=actor,
            metadata={"decision_id": str(decision.id), "status": status.value},
            references=[{"type": "decision", "id": str(decision.id)}],
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="decision.updated",
            incident_id=incident.id,
            entity_type="decision",
            entity_id=str(decision.id),
            summary=title,
            details={"status": status.value},
        )
        return decision

    def supersede_decision(
        self,
        organization_id: uuid.UUID,
        decision_id: uuid.UUID,
        actor: User,
        payload: dict,
    ) -> tuple[IncidentDecision, IncidentDecision]:
        old = self.get_decision(organization_id, decision_id)
        incident = get_incident(self.db, organization_id, old.incident_id)
        assert_responder(self.db, incident, actor)
        if old.status == DecisionStatus.superseded or old.superseded_by_id is not None:
            raise ConflictError("Decision has already been superseded")
        if old.status == DecisionStatus.rejected:
            raise ConflictError("A rejected decision cannot be superseded")
        now = utcnow()
        new = self._new_decision(incident, actor, payload, supersedes_id=old.id)
        new.history = [
            {
                "status": DecisionStatus.proposed.value,
                "at": now.isoformat(),
                "by": display_name(actor),
                "note": f"Supersedes decision {old.id}",
            }
        ]
        old.status = DecisionStatus.superseded
        old.superseded_by_id = new.id
        old.history = list(old.history or []) + [
            {
                "status": DecisionStatus.superseded.value,
                "at": now.isoformat(),
                "by": display_name(actor),
                "note": f"Superseded by decision {new.id}",
            }
        ]
        self.db.flush()
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.decision,
            title=f"Decision superseded: {old.title}",
            body=f"Superseded by '{new.title}': {new.rationale}",
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human,
            actor=actor,
            metadata={
                "decision_id": str(old.id),
                "superseded_by_id": str(new.id),
                "status": DecisionStatus.superseded.value,
            },
            references=[
                {"type": "decision", "id": str(old.id)},
                {"type": "decision", "id": str(new.id)},
            ],
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="decision.superseded",
            incident_id=incident.id,
            entity_type="decision",
            entity_id=str(old.id),
            summary=f"Decision {old.title} superseded by {new.title}",
            details={"new_decision_id": str(new.id)},
        )
        return old, new

    # -------------------------------------------------------------- handovers

    def _handover_snapshot(self, incident: Incident) -> dict:
        commander = self._active_commander(incident.id)
        escalations = list(
            self.db.scalars(
                select(IncidentEscalation).where(
                    IncidentEscalation.incident_id == incident.id,
                    IncidentEscalation.status.in_([EscalationStatus.open, EscalationStatus.acknowledged]),
                )
            )
        )
        pending_comms = list(
            self.db.scalars(
                select(IncidentCommunication).where(
                    IncidentCommunication.incident_id == incident.id,
                    IncidentCommunication.status == CommunicationStatus.pending_approval,
                )
            )
        )
        plans = list(
            self.db.scalars(
                select(RemediationPlan).where(
                    RemediationPlan.incident_id == incident.id,
                    RemediationPlan.status.in_(
                        [
                            RemediationPlanStatus.approved,
                            RemediationPlanStatus.executing,
                        ]
                    ),
                )
            )
        )
        postmortem = self.db.scalar(
            select(IncidentPostmortem).where(IncidentPostmortem.incident_id == incident.id)
        )
        open_items = list(
            self.db.scalars(
                select(PostmortemActionItem)
                .join(IncidentPostmortem, IncidentPostmortem.id == PostmortemActionItem.postmortem_id)
                .where(
                    IncidentPostmortem.incident_id == incident.id,
                    PostmortemActionItem.status.in_(["open", "in_progress"]),
                )
            )
        )
        return {
            "generated_at": utcnow().isoformat(),
            "incident": {
                "id": str(incident.id),
                "reference": incident.reference,
                "title": incident.title,
                "status": enum_value(incident.status),
                "severity": enum_value(incident.severity),
                "assigned_to": str(incident.assigned_to) if incident.assigned_to else None,
                "commander": commander.user_name if commander else None,
            },
            "active_escalations": [
                {
                    "id": str(e.id),
                    "policy_name": e.policy_name,
                    "status": enum_value(e.status),
                    "current_level": e.current_level,
                    "next_due_at": e.next_due_at.isoformat() if e.next_due_at else None,
                }
                for e in escalations
            ],
            "pending_approvals": [
                {
                    "id": str(c.id),
                    "subject": c.subject,
                    "channel": enum_value(c.channel),
                    "status": enum_value(c.status),
                }
                for c in pending_comms
            ],
            "active_remediation": [
                {"id": str(p.id), "number": p.number, "title": p.title, "status": enum_value(p.status)}
                for p in plans
            ],
            "open_action_items": [
                {"id": str(i.id), "title": i.title, "owner_name": i.owner_name, "status": enum_value(i.status)}
                for i in open_items
            ],
            "postmortem_status": enum_value(postmortem.status) if postmortem else None,
        }

    def list_handovers(self, organization_id: uuid.UUID, incident_id: uuid.UUID) -> list[IncidentHandover]:
        incident = get_incident(self.db, organization_id, incident_id)
        return list(
            self.db.scalars(
                select(IncidentHandover)
                .where(IncidentHandover.incident_id == incident.id)
                .order_by(IncidentHandover.created_at.desc())
            )
        )

    def get_handover(self, organization_id: uuid.UUID, handover_id: uuid.UUID) -> IncidentHandover:
        handover = self.db.scalar(
            select(IncidentHandover).where(
                IncidentHandover.id == handover_id,
                IncidentHandover.organization_id == organization_id,
            )
        )
        if handover is None:
            raise NotFoundError("Handover not found")
        return handover

    def create_handover(
        self,
        organization_id: uuid.UUID,
        incident_id: uuid.UUID,
        actor: User,
        payload: dict,
        *,
        idempotency_key: str | None = None,
    ) -> tuple[IncidentHandover, bool]:
        incident = get_incident(self.db, organization_id, incident_id)
        assert_responder(self.db, incident, actor)
        key = idempotency_key or payload.get("idempotency_key")
        if key:
            existing = self.db.scalar(
                select(IncidentHandover).where(
                    IncidentHandover.incident_id == incident.id,
                    IncidentHandover.idempotency_key == key,
                )
            )
            if existing is not None:
                return existing, False
        target = get_user(self.db, organization_id, payload["to_user_id"])
        if not target.is_active:
            raise BadRequestError("Handover recipient must be an active user")
        if target.id == actor.id:
            raise BadRequestError("You cannot hand an incident over to yourself")
        pending = self.db.scalar(
            select(IncidentHandover).where(
                IncidentHandover.incident_id == incident.id,
                IncidentHandover.status == HandoverStatus.pending,
            )
        )
        if pending is not None:
            raise ConflictError("This incident already has a pending handover")
        summary = (payload.get("shift_summary") or "").strip()
        if len(summary) < 3:
            raise BadRequestError("shift_summary is required")
        snapshot = self._handover_snapshot(incident)
        snapshot["generated_at"] = utcnow().isoformat()
        pending_approvals = (
            payload.get("pending_approvals")
            if payload.get("pending_approvals") is not None
            else snapshot["pending_approvals"]
        )
        active_remediation = (
            payload.get("active_remediation")
            if payload.get("active_remediation") is not None
            else snapshot["active_remediation"]
        )
        now = utcnow()
        row = IncidentHandover(
            organization_id=organization_id,
            incident_id=incident.id,
            from_user_id=actor.id,
            from_user_name=display_name(actor),
            to_user_id=target.id,
            to_user_name=display_name(target),
            status=HandoverStatus.pending,
            shift_summary=summary,
            current_status=str(payload.get("current_status") or f"{enum_value(incident.status)} — {incident.title}"),
            outstanding_items=list(payload.get("outstanding_items") or []),
            pending_approvals=list(pending_approvals or []),
            active_remediation=list(active_remediation or []),
            next_actions=list(payload.get("next_actions") or []),
            risks=list(payload.get("risks") or []),
            snapshot=snapshot,
            notes=payload.get("notes"),
            created_by=actor.id,
            idempotency_key=key,
            created_at=now,
        )
        self.db.add(row)
        self.db.flush()
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.handover,
            title=f"Handover created: {display_name(actor)} → {display_name(target)}",
            body=summary,
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human,
            actor=actor,
            metadata={
                "handover_id": str(row.id),
                "from_user_id": str(actor.id),
                "to_user_id": str(target.id),
                "status": HandoverStatus.pending.value,
            },
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="handover.created",
            incident_id=incident.id,
            entity_type="handover",
            entity_id=str(row.id),
            summary=f"Handover {display_name(actor)} → {display_name(target)}",
            details={"to_user_id": str(target.id)},
        )
        return row, True

    def accept_handover(
        self, organization_id: uuid.UUID, handover_id: uuid.UUID, actor: User
    ) -> IncidentHandover:
        handover = self.get_handover(organization_id, handover_id)
        incident = get_incident(self.db, organization_id, handover.incident_id)
        assert_responder(self.db, incident, actor)
        if handover.status != HandoverStatus.pending:
            raise ConflictError(f"Handover is already {handover.status.value}")
        if handover.to_user_id != actor.id:
            raise ForbiddenError("Only the designated recipient can accept this handover")
        now = utcnow()
        handover.status = HandoverStatus.accepted
        handover.responded_by = actor.id
        handover.responded_at = now
        incident.assigned_to = actor.id
        current_commander = self._active_commander(incident.id)
        if current_commander is not None and current_commander.user_id == handover.from_user_id:
            self._release_assignment(
                current_commander,
                actor,
                CommandAssignmentStatus.transferred,
                f"Handover accepted by {display_name(actor)}",
            )
            self._create_assignment(
                incident,
                actor,
                CommandRole.incident_commander,
                actor,
                reason=f"Accepted handover from {handover.from_user_name}",
            )
        self.db.flush()
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.handover,
            title=f"Handover accepted by {display_name(actor)}",
            body=handover.shift_summary,
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human,
            actor=actor,
            metadata={
                "handover_id": str(handover.id),
                "from_user_id": str(handover.from_user_id) if handover.from_user_id else None,
                "to_user_id": str(actor.id),
                "status": HandoverStatus.accepted.value,
            },
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="handover.accepted",
            incident_id=incident.id,
            entity_type="handover",
            entity_id=str(handover.id),
            summary=f"Handover accepted by {display_name(actor)}",
        )
        return handover

    def reject_handover(
        self,
        organization_id: uuid.UUID,
        handover_id: uuid.UUID,
        actor: User,
        reason: str,
    ) -> IncidentHandover:
        handover = self.get_handover(organization_id, handover_id)
        incident = get_incident(self.db, organization_id, handover.incident_id)
        assert_responder(self.db, incident, actor)
        if handover.status != HandoverStatus.pending:
            raise ConflictError(f"Handover is already {handover.status.value}")
        if handover.to_user_id != actor.id:
            raise ForbiddenError("Only the designated recipient can reject this handover")
        reason = (reason or "").strip()
        if len(reason) < 3:
            raise BadRequestError("A rejection reason is required")
        now = utcnow()
        handover.status = HandoverStatus.rejected
        handover.responded_by = actor.id
        handover.responded_at = now
        handover.rejection_reason = reason
        self.db.flush()
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.handover,
            title=f"Handover rejected by {display_name(actor)}",
            body=reason,
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human,
            actor=actor,
            metadata={"handover_id": str(handover.id), "status": HandoverStatus.rejected.value},
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="handover.rejected",
            incident_id=incident.id,
            entity_type="handover",
            entity_id=str(handover.id),
            summary=f"Handover rejected by {display_name(actor)}",
            details={"reason": reason},
        )
        return handover

    def cancel_handover(
        self, organization_id: uuid.UUID, handover_id: uuid.UUID, actor: User
    ) -> IncidentHandover:
        handover = self.get_handover(organization_id, handover_id)
        incident = get_incident(self.db, organization_id, handover.incident_id)
        assert_responder(self.db, incident, actor)
        if handover.status != HandoverStatus.pending:
            raise ConflictError(f"Handover is already {handover.status.value}")
        allowed = is_org_admin(actor) or handover.from_user_id == actor.id or has_command_capability(
            self.db,
            incident.id,
            actor,
            (CommandRole.incident_commander, CommandRole.deputy_commander),
        )
        if not allowed:
            raise ForbiddenError("Only the sender, commander, deputy, or an admin can cancel a handover")
        handover.status = HandoverStatus.cancelled
        handover.cancelled_at = utcnow()
        self.db.flush()
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.handover,
            title=f"Handover cancelled by {display_name(actor)}",
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human,
            actor=actor,
            metadata={"handover_id": str(handover.id), "status": HandoverStatus.cancelled.value},
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="handover.cancelled",
            incident_id=incident.id,
            entity_type="handover",
            entity_id=str(handover.id),
            summary=f"Handover cancelled by {display_name(actor)}",
        )
        return handover

    # --------------------------------------------------------------- dashboard

    def overview(self, organization_id: uuid.UUID, actor: User) -> dict:
        now = utcnow()
        incidents = list(
            self.db.scalars(
                select(Incident)
                .where(
                    Incident.organization_id == organization_id,
                    Incident.status.in_(ACTIVE_INCIDENT_STATUSES),
                )
                .order_by(Incident.created_at.desc())
            )
        )
        cards: list[dict] = []
        my_assignments: list[dict] = []
        unassigned: list[dict] = []
        for incident in incidents:
            assignments = active_assignments(self.db, incident.id)
            commander = next(
                (a for a in assignments if a.role == CommandRole.incident_commander), None
            )
            filled = {a.role for a in assignments}
            missing = [role.value for role in CRITICAL_ROLES if role not in filled]
            escalations = list(
                self.db.scalars(
                    select(IncidentEscalation).where(
                        IncidentEscalation.incident_id == incident.id,
                        IncidentEscalation.status.in_(
                            [EscalationStatus.open, EscalationStatus.acknowledged]
                        ),
                    )
                )
            )
            overdue = [
                e
                for e in escalations
                if e.next_due_at is not None and as_utc(e.next_due_at) <= now
            ]
            pending_comms = self.db.scalar(
                select(func.count())
                .select_from(IncidentCommunication)
                .where(
                    IncidentCommunication.incident_id == incident.id,
                    IncidentCommunication.status == CommunicationStatus.pending_approval,
                )
            ) or 0
            pending_handover = self.db.scalar(
                select(IncidentHandover).where(
                    IncidentHandover.incident_id == incident.id,
                    IncidentHandover.status == HandoverStatus.pending,
                )
            )
            last_timeline_at = self.db.scalar(
                select(func.max(IncidentTimelineEvent.created_at)).where(
                    IncidentTimelineEvent.incident_id == incident.id
                )
            )
            postmortem = self.db.scalar(
                select(IncidentPostmortem).where(IncidentPostmortem.incident_id == incident.id)
            )
            my_roles = [a.role.value for a in assignments if a.user_id == actor.id]
            card = {
                "incident_id": incident.id,
                "reference": incident.reference,
                "number": incident.number,
                "title": incident.title,
                "severity": incident.severity,
                "status": incident.status,
                "created_at": as_utc(incident.created_at),
                "acknowledged_at": as_utc(incident.acknowledged_at),
                "assigned_to": incident.assigned_to,
                "commander": (
                    {
                        "user_id": commander.user_id,
                        "user_name": commander.user_name,
                        "assignment_id": commander.id,
                    }
                    if commander
                    else None
                ),
                "roles": [
                    {
                        "role": a.role,
                        "user_id": a.user_id,
                        "user_name": a.user_name,
                    }
                    for a in assignments
                ],
                "missing_roles": missing,
                "open_escalations": len(escalations),
                "overdue_escalations": len(overdue),
                "pending_comms": int(pending_comms),
                "pending_handover": (
                    {
                        "id": pending_handover.id,
                        "to_user_name": pending_handover.to_user_name,
                    }
                    if pending_handover
                    else None
                ),
                "postmortem_status": postmortem.status if postmortem else None,
                "last_timeline_at": as_utc(last_timeline_at),
                "my_roles": my_roles,
            }
            cards.append(card)
            if commander is None:
                unassigned.append(
                    {
                        "incident_id": incident.id,
                        "reference": incident.reference,
                        "title": incident.title,
                        "severity": incident.severity,
                        "status": incident.status,
                        "created_at": as_utc(incident.created_at),
                    }
                )
            for a in assignments:
                if a.user_id == actor.id:
                    my_assignments.append(
                        {
                            "assignment_id": a.id,
                            "incident_id": incident.id,
                            "reference": incident.reference,
                            "incident_title": incident.title,
                            "role": a.role,
                            "assigned_at": as_utc(a.assigned_at),
                            "scope": a.scope,
                        }
                    )

        active_escalations = list(
            self.db.scalars(
                select(IncidentEscalation)
                .where(
                    IncidentEscalation.organization_id == organization_id,
                    IncidentEscalation.status.in_(
                        [EscalationStatus.open, EscalationStatus.acknowledged]
                    ),
                )
                .order_by(IncidentEscalation.next_due_at.asc().nullslast())
            )
        )
        incident_refs = {
            i.id: i.reference
            for i in self.db.scalars(
                select(Incident).where(Incident.organization_id == organization_id)
            )
        }
        escalation_rows = []
        for esc in active_escalations:
            data = escalation_to_dict(esc)
            data["incident_reference"] = incident_refs.get(esc.incident_id)
            data["overdue"] = bool(esc.next_due_at is not None and as_utc(esc.next_due_at) <= now)
            escalation_rows.append(data)

        pending_comms = list(
            self.db.scalars(
                select(IncidentCommunication)
                .where(
                    IncidentCommunication.organization_id == organization_id,
                    IncidentCommunication.status == CommunicationStatus.pending_approval,
                )
                .order_by(IncidentCommunication.submitted_at.asc().nullslast())
            )
        )
        comm_rows = []
        for comm in pending_comms:
            data = communication_to_dict(comm)
            data["incident_reference"] = incident_refs.get(comm.incident_id)
            comm_rows.append(data)

        pending_handovers = list(
            self.db.scalars(
                select(IncidentHandover)
                .where(
                    IncidentHandover.organization_id == organization_id,
                    IncidentHandover.status == HandoverStatus.pending,
                )
                .order_by(IncidentHandover.created_at.asc())
            )
        )
        handover_rows = []
        for handover in pending_handovers:
            data = handover_to_dict(handover)
            data["incident_reference"] = incident_refs.get(handover.incident_id)
            handover_rows.append(data)

        pending_postmortems = list(
            self.db.scalars(
                select(IncidentPostmortem)
                .where(
                    IncidentPostmortem.organization_id == organization_id,
                    IncidentPostmortem.status.in_([PostmortemStatus.in_review, PostmortemStatus.draft]),
                )
                .order_by(IncidentPostmortem.updated_at.desc())
            )
        )
        postmortem_rows = []
        for pm in pending_postmortems:
            data = postmortem_to_dict(pm)
            data["incident_reference"] = incident_refs.get(pm.incident_id)
            postmortem_rows.append(data)

        recent_events = list(
            self.db.scalars(
                select(IncidentTimelineEvent)
                .where(
                    IncidentTimelineEvent.organization_id == organization_id,
                    IncidentTimelineEvent.visibility.in_(
                        [TimelineVisibility.internal, TimelineVisibility.responders]
                    ),
                )
                .order_by(IncidentTimelineEvent.created_at.desc(), IncidentTimelineEvent.seq.desc())
                .limit(25)
            )
        )
        recent_timeline = []
        for event in recent_events:
            data = event_dict(event)
            data["incident_reference"] = incident_refs.get(event.incident_id)
            recent_timeline.append(data)

        since = now - timedelta(hours=24)
        timeline_24h = self.db.scalar(
            select(func.count())
            .select_from(IncidentTimelineEvent)
            .where(
                IncidentTimelineEvent.organization_id == organization_id,
                IncidentTimelineEvent.created_at >= since,
            )
        ) or 0
        open_action_items = self.db.scalar(
            select(func.count())
            .select_from(PostmortemActionItem)
            .where(
                PostmortemActionItem.organization_id == organization_id,
                PostmortemActionItem.status.in_(["open", "in_progress"]),
            )
        ) or 0
        overdue_items = self.db.scalar(
            select(func.count())
            .select_from(PostmortemActionItem)
            .where(
                PostmortemActionItem.organization_id == organization_id,
                PostmortemActionItem.status.in_(["open", "in_progress"]),
                PostmortemActionItem.due_date.is_not(None),
                PostmortemActionItem.due_date < now.date(),
            )
        ) or 0

        commander_cards = [c for c in cards if c["commander"] is not None]
        enabled_policies = self.db.scalar(
            select(func.count())
            .select_from(EscalationPolicy)
            .where(
                EscalationPolicy.organization_id == organization_id,
                EscalationPolicy.enabled.is_(True),
            )
        ) or 0

        return {
            "generated_at": now,
            "metrics": {
                "active_incidents": len(cards),
                "incidents_with_commander": len(commander_cards),
                "unassigned_incidents": len(unassigned),
                "commander_coverage": (
                    round(len(commander_cards) / len(cards), 3) if cards else None
                ),
                "active_escalations": len(escalation_rows),
                "overdue_escalations": sum(1 for e in escalation_rows if e["overdue"]),
                "unacknowledged_escalations": sum(
                    1 for e in escalation_rows if e["status"] == EscalationStatus.open
                ),
                "pending_comms": len(comm_rows),
                "pending_handovers": len(handover_rows),
                "postmortems_in_progress": len(postmortem_rows),
                "open_action_items": int(open_action_items),
                "overdue_action_items": int(overdue_items),
                "timeline_events_24h": int(timeline_24h),
                "enabled_policies": int(enabled_policies),
            },
            "active_incidents": cards,
            "unassigned_incidents": unassigned,
            "my_assignments": my_assignments,
            "active_escalations": escalation_rows,
            "pending_comms": comm_rows,
            "pending_handovers": handover_rows,
            "postmortems": postmortem_rows,
            "recent_timeline": recent_timeline,
        }

    # --------------------------------------------------------------- workspace

    def workspace(self, organization_id: uuid.UUID, incident_id: uuid.UUID, actor: User) -> dict:
        from app.models.slo import SLOIncidentLink
        from app.services.command_comms_service import CommandCommsService
        from app.services.command_escalation_service import CommandEscalationService
        from app.services.command_postmortem_service import CommandPostmortemService

        incident = get_incident(self.db, organization_id, incident_id)
        sync_timeline_from_sources(self.db, incident)
        self.db.flush()
        role_state = self.list_roles(organization_id, incident_id)
        assignment_rows = list(
            self.db.scalars(
                select(IncidentCommandAssignment)
                .where(IncidentCommandAssignment.incident_id == incident.id)
                .order_by(IncidentCommandAssignment.assigned_at.desc())
            )
        )
        history = [
            assignment_to_dict(r)
            for r in assignment_rows
            if r.status != CommandAssignmentStatus.active
        ]
        roles = active_roles(self.db, incident.id, actor.id)
        observer_only = bool(roles) and all(r == CommandRole.observer for r in roles)
        can_operate = actor_permission(actor, Permission.COMMAND_OPERATE) and (
            is_org_admin(actor) or not observer_only
        )
        escalation_service = CommandEscalationService(self.db)
        comms_service = CommandCommsService(self.db)
        postmortem_service = CommandPostmortemService(self.db)

        timeline = self.list_timeline(organization_id, incident_id, order="desc", limit=20)["items"]
        decisions = self.list_decisions(organization_id, incident_id)
        handovers = self.list_handovers(organization_id, incident_id)
        postmortem = postmortem_service.get_or_none(incident)
        escalations = escalation_service.list_escalations(organization_id, incident_id, with_levels=True)
        comms = comms_service.list_for_incident(organization_id, incident_id)
        comments = self.list_comments(organization_id, incident_id)
        audits = list(
            self.db.scalars(
                select(CommandAuditEvent)
                .where(
                    CommandAuditEvent.organization_id == organization_id,
                    CommandAuditEvent.incident_id == incident.id,
                )
                .order_by(CommandAuditEvent.seq.desc())
                .limit(20)
            )
        )
        slo_links = list(
            self.db.scalars(select(SLOIncidentLink).where(SLOIncidentLink.incident_id == incident.id))
        )
        return {
            "incident": {
                "id": incident.id,
                "number": incident.number,
                "reference": incident.reference,
                "title": incident.title,
                "summary": incident.summary,
                "severity": incident.severity,
                "status": incident.status,
                "service_id": incident.service_id,
                "assigned_to": incident.assigned_to,
                "root_cause": incident.root_cause,
                "resolution_summary": incident.resolution_summary,
                "acknowledged_at": as_utc(incident.acknowledged_at),
                "resolved_at": as_utc(incident.resolved_at),
                "created_at": as_utc(incident.created_at),
                "updated_at": as_utc(incident.updated_at),
            },
            "capabilities": {
                "can_operate": can_operate,
                "is_observer_only": observer_only,
                "active_roles": [r.value for r in roles],
                "is_commander": CommandRole.incident_commander in roles or is_org_admin(actor),
                "is_deputy": CommandRole.deputy_commander in roles,
                "can_manage_escalations": actor_permission(
                    actor, Permission.COMMAND_ESCALATION_MANAGE
                ),
                "can_approve_comms": actor_permission(actor, Permission.COMMAND_COMMS_APPROVE),
                "can_send_comms": actor_permission(actor, Permission.COMMAND_COMMS_SEND),
                "can_manage_postmortems": actor_permission(
                    actor, Permission.COMMAND_POSTMORTEM_MANAGE
                ),
            },
            "roles": {
                "active": role_state["active"],
                "history": history,
                "filled_roles": role_state["filled_roles"],
                "missing_roles": role_state["missing_roles"],
                "coverage": role_state["coverage"],
            },
            "timeline": timeline,
            "comments": comments,
            "escalations": escalations,
            "communications": comms,
            "decisions": [decision_to_dict(d) for d in decisions],
            "handovers": [handover_to_dict(h) for h in handovers],
            "postmortem": postmortem_service.serialize(postmortem) if postmortem else None,
            "slo_link_count": len(slo_links),
            "recent_audit": [audit_to_dict(a) for a in audits],
        }

    # ------------------------------------------------------------------- audit

    def list_audit(
        self,
        organization_id: uuid.UUID,
        *,
        incident_id: uuid.UUID | None = None,
        action: str | None = None,
        actor_id: uuid.UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict:
        limit = max(1, min(limit, 200))
        conditions = [CommandAuditEvent.organization_id == organization_id]
        if incident_id is not None:
            conditions.append(CommandAuditEvent.incident_id == incident_id)
        if action:
            conditions.append(CommandAuditEvent.action == action)
        if actor_id is not None:
            conditions.append(CommandAuditEvent.actor_id == actor_id)
        query = (
            select(CommandAuditEvent)
            .where(*conditions)
            .order_by(CommandAuditEvent.seq.desc())
            .limit(limit)
            .offset(offset)
        )
        total = self.db.scalar(select(func.count()).select_from(CommandAuditEvent).where(*conditions)) or 0
        rows = list(self.db.scalars(query))
        return {
            "items": [audit_to_dict(row) for row in rows],
            "total": int(total),
            "limit": limit,
            "offset": offset,
        }
