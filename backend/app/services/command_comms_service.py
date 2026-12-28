"""Operational communications: templates, drafts, approval workflow and recorded delivery (M15)."""

from __future__ import annotations

import re
import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.command.content import (
    DEFAULT_TEMPLATES,
    build_communication_values,
    render_template,
    validate_template_placeholders,
)
from app.core.exceptions import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.models.command import CommunicationTemplate, IncidentCommunication
from app.models.enums import (
    CommunicationCategory,
    CommunicationChannel,
    CommunicationDeliveryStatus,
    CommunicationStatus,
    TimelineEventType,
    TimelineSource,
    TimelineVisibility,
)
from app.models.user import User
from app.security.permissions import Permission
from app.services.command_common import (
    actor_permission,
    append_timeline,
    assert_responder,
    as_utc,
    display_name,
    enum_value,
    get_incident,
    record_audit,
    utcnow,
)
from app.services.command_serializers import communication_to_dict, template_to_dict

CODE_RE = re.compile(r"^[a-z0-9_]{2,64}$")


class CommandCommsService:
    def __init__(self, db: Session):
        self.db = db

    # --------------------------------------------------------------- templates

    def ensure_default_templates(self, organization_id: uuid.UUID) -> None:
        existing_codes = set(
            self.db.scalars(
                select(CommunicationTemplate.code).where(
                    CommunicationTemplate.organization_id == organization_id
                )
            )
        )
        missing = [spec for spec in DEFAULT_TEMPLATES if spec["code"] not in existing_codes]
        if not missing:
            return
        self.db.execute(
            pg_insert(CommunicationTemplate)
            .values(
                [
                    {
                        "id": uuid.uuid4(),
                        "organization_id": organization_id,
                        "code": spec["code"],
                        "name": spec["name"],
                        "description": spec["description"],
                        "category": CommunicationCategory(spec["category"]),
                        "channel": CommunicationChannel(spec["channel"]),
                        "subject_template": spec["subject_template"],
                        "body_template": spec["body_template"],
                        "enabled": True,
                        "is_system": True,
                    }
                    for spec in missing
                ]
            )
            .on_conflict_do_nothing(constraint="uq_communication_templates_org_code")
        )

    def list_templates(self, organization_id: uuid.UUID) -> list[dict]:
        self.ensure_default_templates(organization_id)
        rows = list(
            self.db.scalars(
                select(CommunicationTemplate)
                .where(CommunicationTemplate.organization_id == organization_id)
                .order_by(CommunicationTemplate.is_system.desc(), CommunicationTemplate.name.asc())
            )
        )
        return [template_to_dict(row) for row in rows]

    def get_template(self, organization_id: uuid.UUID, template_id: uuid.UUID) -> CommunicationTemplate:
        template = self.db.scalar(
            select(CommunicationTemplate).where(
                CommunicationTemplate.id == template_id,
                CommunicationTemplate.organization_id == organization_id,
            )
        )
        if template is None:
            raise NotFoundError("Communication template not found")
        return template

    def _template_by_code(self, organization_id: uuid.UUID, code: str) -> CommunicationTemplate:
        self.ensure_default_templates(organization_id)
        template = self.db.scalar(
            select(CommunicationTemplate).where(
                CommunicationTemplate.organization_id == organization_id,
                CommunicationTemplate.code == code,
            )
        )
        if template is None:
            raise NotFoundError(f"Communication template '{code}' not found")
        return template

    def _validate_template_payload(self, payload: dict, *, partial: bool) -> dict:
        cleaned: dict = {}
        if "code" in payload and payload["code"] is not None:
            code = payload["code"].strip().lower()
            if not CODE_RE.match(code):
                raise BadRequestError("Template code must be 2-64 lowercase letters, digits or underscores")
            cleaned["code"] = code
        elif not partial:
            raise BadRequestError("Template code is required")
        if "name" in payload and payload["name"] is not None:
            name = payload["name"].strip()
            if len(name) < 2 or len(name) > 160:
                raise BadRequestError("Template name must be between 2 and 160 characters")
            cleaned["name"] = name
        elif not partial:
            raise BadRequestError("Template name is required")
        if "description" in payload and payload["description"] is not None:
            cleaned["description"] = payload["description"].strip()[:600]
        for field, enum_cls in (
            ("category", CommunicationCategory),
            ("channel", CommunicationChannel),
        ):
            if field in payload and payload[field] is not None:
                try:
                    cleaned[field] = enum_cls(payload[field])
                except ValueError:
                    raise BadRequestError(f"Invalid {field}: {payload[field]}") from None
            elif not partial:
                raise BadRequestError(f"Template {field} is required")
        if "enabled" in payload and payload["enabled"] is not None:
            cleaned["enabled"] = bool(payload["enabled"])
        for field, limit in (("subject_template", 300), ("body_template", 8000)):
            if field in payload and payload[field] is not None:
                value = payload[field]
                if field == "subject_template" and not value.strip():
                    raise BadRequestError("Template subject cannot be blank")
                if field == "body_template" and not value.strip():
                    raise BadRequestError("Template body cannot be blank")
                try:
                    validate_template_placeholders(value)
                except ValueError as exc:
                    raise BadRequestError(str(exc)) from None
                cleaned[field] = value[:limit]
            elif not partial:
                raise BadRequestError(f"Template {field} is required")
        return cleaned

    def create_template(self, organization_id: uuid.UUID, actor: User, payload: dict) -> CommunicationTemplate:
        self.ensure_default_templates(organization_id)
        cleaned = self._validate_template_payload(payload, partial=False)
        exists = self.db.scalar(
            select(CommunicationTemplate).where(
                CommunicationTemplate.organization_id == organization_id,
                CommunicationTemplate.code == cleaned["code"],
            )
        )
        if exists is not None:
            raise ConflictError("A communication template with this code already exists")
        template = CommunicationTemplate(
            organization_id=organization_id,
            code=cleaned["code"],
            name=cleaned["name"],
            description=cleaned.get("description", ""),
            category=cleaned["category"],
            channel=cleaned["channel"],
            subject_template=cleaned["subject_template"],
            body_template=cleaned["body_template"],
            enabled=cleaned.get("enabled", True),
            is_system=False,
            created_by=actor.id,
            updated_by=actor.id,
        )
        self.db.add(template)
        self.db.flush()
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="comms_template.created",
            entity_type="communication_template",
            entity_id=str(template.id),
            summary=f"Communication template created: {template.name}",
        )
        return template

    def update_template(
        self, organization_id: uuid.UUID, template_id: uuid.UUID, actor: User, payload: dict
    ) -> CommunicationTemplate:
        template = self.get_template(organization_id, template_id)
        cleaned = self._validate_template_payload(payload, partial=True)
        if "code" in cleaned and cleaned["code"] != template.code:
            exists = self.db.scalar(
                select(CommunicationTemplate).where(
                    CommunicationTemplate.organization_id == organization_id,
                    CommunicationTemplate.code == cleaned["code"],
                    CommunicationTemplate.id != template.id,
                )
            )
            if exists is not None:
                raise ConflictError("A communication template with this code already exists")
        for field, value in cleaned.items():
            setattr(template, field, value)
        template.updated_by = actor.id
        self.db.flush()
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="comms_template.updated",
            entity_type="communication_template",
            entity_id=str(template.id),
            summary=f"Communication template updated: {template.name}",
            details={"fields": sorted(cleaned.keys())},
        )
        return template

    def delete_template(self, organization_id: uuid.UUID, template_id: uuid.UUID, actor: User) -> None:
        template = self.get_template(organization_id, template_id)
        if template.is_system:
            raise ConflictError("System communication templates cannot be deleted; disable them instead")
        name = template.name
        self.db.delete(template)
        self.db.flush()
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="comms_template.deleted",
            entity_type="communication_template",
            entity_id=str(template_id),
            summary=f"Communication template deleted: {name}",
        )

    # ------------------------------------------------------------ communications

    def list_for_incident(self, organization_id: uuid.UUID, incident_id: uuid.UUID) -> list[dict]:
        incident = get_incident(self.db, organization_id, incident_id)
        rows = list(
            self.db.scalars(
                select(IncidentCommunication)
                .where(IncidentCommunication.incident_id == incident.id)
                .order_by(IncidentCommunication.created_at.desc())
            )
        )
        return [communication_to_dict(row) for row in rows]

    def get_communication(self, organization_id: uuid.UUID, comm_id: uuid.UUID) -> IncidentCommunication:
        comm = self.db.scalar(
            select(IncidentCommunication).where(
                IncidentCommunication.id == comm_id,
                IncidentCommunication.organization_id == organization_id,
            )
        )
        if comm is None:
            raise NotFoundError("Communication not found")
        return comm

    def _incident_for(self, comm: IncidentCommunication):
        return get_incident(self.db, comm.organization_id, comm.incident_id)

    def create_draft(
        self,
        organization_id: uuid.UUID,
        incident_id: uuid.UUID,
        actor: User,
        payload: dict,
        *,
        idempotency_key: str | None = None,
    ) -> tuple[IncidentCommunication, bool]:
        incident = get_incident(self.db, organization_id, incident_id)
        assert_responder(self.db, incident, actor)
        key = idempotency_key or payload.get("idempotency_key")
        if key:
            existing = self.db.scalar(
                select(IncidentCommunication).where(
                    IncidentCommunication.incident_id == incident.id,
                    IncidentCommunication.idempotency_key == key,
                )
            )
            if existing is not None:
                return existing, False

        template = None
        if payload.get("template_id"):
            template = self.get_template(organization_id, payload["template_id"])
        elif payload.get("template_code"):
            template = self._template_by_code(organization_id, payload["template_code"])
        if template is not None and not template.enabled:
            raise BadRequestError("Communication template is disabled")

        values = build_communication_values(self.db, incident)
        if template is not None:
            category = template.category
            channel = template.channel
            subject = render_template(template.subject_template, values)
            body = render_template(template.body_template, values)
            if payload.get("subject"):
                subject = payload["subject"]
            if payload.get("body"):
                body = payload["body"]
            generated = True
        else:
            if not payload.get("category") or not payload.get("channel"):
                raise BadRequestError("category and channel are required when no template is used")
            try:
                category = CommunicationCategory(payload["category"])
                channel = CommunicationChannel(payload["channel"])
            except ValueError:
                raise BadRequestError("Invalid communication category or channel") from None
            subject = str(payload.get("subject") or "")
            body = str(payload.get("body") or "")
            generated = False

        subject = subject.strip()
        body = body.strip()
        if not subject:
            raise BadRequestError("Communication subject cannot be blank")
        if not body:
            raise BadRequestError("Communication body cannot be blank")

        comm = IncidentCommunication(
            organization_id=organization_id,
            incident_id=incident.id,
            template_id=template.id if template is not None else None,
            category=category,
            channel=channel,
            audience=str(payload.get("audience") or "stakeholders")[:160],
            subject=subject[:300],
            body=body,
            status=CommunicationStatus.draft,
            generated_from_template=generated,
            generation_context=values if generated else {},
            edit_history=[],
            created_by=actor.id,
            created_by_name=display_name(actor),
            delivery_status=CommunicationDeliveryStatus.not_sent,
            idempotency_key=key,
            created_at=utcnow(),
        )
        self.db.add(comm)
        self.db.flush()
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="communication.created",
            incident_id=incident.id,
            entity_type="communication",
            entity_id=str(comm.id),
            summary=f"Communication draft created: {comm.subject}",
            details={"channel": enum_value(channel), "template_id": str(template.id) if template else None},
        )
        return comm, True

    def update_draft(
        self,
        organization_id: uuid.UUID,
        comm_id: uuid.UUID,
        actor: User,
        payload: dict,
    ) -> IncidentCommunication:
        comm = self.get_communication(organization_id, comm_id)
        incident = self._incident_for(comm)
        assert_responder(self.db, incident, actor)
        if comm.status not in (CommunicationStatus.draft, CommunicationStatus.rejected):
            raise ConflictError(f"Communication is {comm.status.value} and can no longer be edited")
        changes: dict = {}
        for field in ("subject", "body", "audience"):
            if field in payload and payload[field] is not None:
                value = str(payload[field]).strip()
                if field in ("subject", "body") and not value:
                    raise BadRequestError(f"Communication {field} cannot be blank")
                changes[field] = value
        for field, enum_cls in (
            ("category", CommunicationCategory),
            ("channel", CommunicationChannel),
        ):
            if field in payload and payload[field] is not None:
                try:
                    changes[field] = enum_cls(payload[field])
                except ValueError:
                    raise BadRequestError(f"Invalid {field}: {payload[field]}") from None
        if not changes:
            raise BadRequestError("No editable fields were provided")
        history = list(comm.edit_history or [])
        history.append(
            {
                "at": utcnow().isoformat(),
                "by": display_name(actor),
                "before": {"subject": comm.subject, "body": comm.body},
                "after": {
                    "subject": changes.get("subject", comm.subject),
                    "body": changes.get("body", comm.body),
                },
            }
        )
        comm.edit_history = history
        for field, value in changes.items():
            setattr(comm, field, value)
        if comm.status == CommunicationStatus.rejected:
            comm.status = CommunicationStatus.draft
        self.db.flush()
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="communication.edited",
            incident_id=incident.id,
            entity_type="communication",
            entity_id=str(comm.id),
            summary=f"Communication draft edited: {comm.subject}",
            details={"fields": sorted(changes.keys())},
        )
        return comm

    def submit(self, organization_id: uuid.UUID, comm_id: uuid.UUID, actor: User) -> IncidentCommunication:
        comm = self.get_communication(organization_id, comm_id)
        incident = self._incident_for(comm)
        assert_responder(self.db, incident, actor)
        if comm.status not in (CommunicationStatus.draft, CommunicationStatus.rejected):
            raise ConflictError(f"Communication is {comm.status.value} and cannot be submitted")
        if not comm.subject.strip() or not comm.body.strip():
            raise BadRequestError("Communication subject and body are required before submission")
        now = utcnow()
        comm.status = CommunicationStatus.pending_approval
        comm.submitted_by = actor.id
        comm.submitted_at = now
        comm.rejection_reason = None
        self.db.flush()
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.communication,
            title=f"Communication submitted for approval: {comm.subject}",
            body=f"Channel: {enum_value(comm.channel)} · Audience: {comm.audience}",
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human,
            actor=actor,
            metadata={"communication_id": str(comm.id), "status": comm.status.value},
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="communication.submitted",
            incident_id=incident.id,
            entity_type="communication",
            entity_id=str(comm.id),
            summary=f"Communication submitted for approval: {comm.subject}",
        )
        return comm

    def _require_approver(self, comm: IncidentCommunication, actor: User) -> None:
        if not actor_permission(actor, Permission.COMMAND_COMMS_APPROVE):
            raise ForbiddenError("Approving communications requires the command:comms_approve permission")
        if comm.created_by is not None and comm.created_by == actor.id:
            raise ForbiddenError(
                "Separation of duties: the drafter of a communication cannot approve or reject it"
            )

    def approve(
        self, organization_id: uuid.UUID, comm_id: uuid.UUID, actor: User, note: str = ""
    ) -> IncidentCommunication:
        comm = self.get_communication(organization_id, comm_id)
        incident = self._incident_for(comm)
        assert_responder(self.db, incident, actor)
        self._require_approver(comm, actor)
        if comm.status != CommunicationStatus.pending_approval:
            raise ConflictError(f"Communication is {comm.status.value} and is not awaiting approval")
        comm.status = CommunicationStatus.approved
        comm.approved_by = actor.id
        comm.approved_by_name = display_name(actor)
        comm.approved_at = utcnow()
        self.db.flush()
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.communication,
            title=f"Communication approved by {display_name(actor)}: {comm.subject}",
            body=note or "",
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human,
            actor=actor,
            metadata={"communication_id": str(comm.id), "status": comm.status.value},
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="communication.approved",
            incident_id=incident.id,
            entity_type="communication",
            entity_id=str(comm.id),
            summary=f"Communication approved: {comm.subject}",
            details={"note": note or ""},
        )
        return comm

    def reject(
        self, organization_id: uuid.UUID, comm_id: uuid.UUID, actor: User, reason: str
    ) -> IncidentCommunication:
        comm = self.get_communication(organization_id, comm_id)
        incident = self._incident_for(comm)
        assert_responder(self.db, incident, actor)
        self._require_approver(comm, actor)
        if comm.status != CommunicationStatus.pending_approval:
            raise ConflictError(f"Communication is {comm.status.value} and is not awaiting approval")
        reason = (reason or "").strip()
        if len(reason) < 3:
            raise BadRequestError("A rejection reason is required")
        comm.status = CommunicationStatus.rejected
        comm.rejected_by = actor.id
        comm.rejected_at = utcnow()
        comm.rejection_reason = reason
        self.db.flush()
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.communication,
            title=f"Communication rejected by {display_name(actor)}: {comm.subject}",
            body=reason,
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human,
            actor=actor,
            metadata={"communication_id": str(comm.id), "status": comm.status.value},
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="communication.rejected",
            incident_id=incident.id,
            entity_type="communication",
            entity_id=str(comm.id),
            summary=f"Communication rejected: {comm.subject}",
            details={"reason": reason},
        )
        return comm

    def send(
        self,
        organization_id: uuid.UUID,
        comm_id: uuid.UUID,
        actor: User,
        *,
        confirm_external: bool,
        note: str = "",
    ) -> IncidentCommunication:
        comm = self.get_communication(organization_id, comm_id)
        incident = self._incident_for(comm)
        assert_responder(self.db, incident, actor)
        if not actor_permission(actor, Permission.COMMAND_COMMS_SEND):
            raise ForbiddenError("Recording delivery requires the command:comms_send permission")
        if comm.status != CommunicationStatus.approved:
            raise ConflictError(
                f"Communication must be approved before delivery can be recorded (status: {comm.status.value})"
            )
        if not confirm_external:
            raise BadRequestError("Explicit confirmation confirm_external=true is required to record delivery")
        now = utcnow()
        comm.status = CommunicationStatus.sent
        comm.sent_by = actor.id
        comm.sent_by_name = display_name(actor)
        comm.sent_at = now
        comm.delivery_status = CommunicationDeliveryStatus.recorded
        comm.delivery_note = (
            note.strip()
            if note and note.strip()
            else "Delivery recorded internally. No external provider is configured; nothing was transmitted."
        )
        self.db.flush()
        visibility = (
            TimelineVisibility.public
            if comm.channel == CommunicationChannel.status_page
            else TimelineVisibility.stakeholders
        )
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.external_update,
            title=f"External update recorded ({enum_value(comm.channel)}): {comm.subject}",
            body=comm.body,
            visibility=visibility,
            source=TimelineSource.human,
            actor=actor,
            metadata={
                "communication_id": str(comm.id),
                "channel": enum_value(comm.channel),
                "delivery_status": comm.delivery_status.value,
                "delivery_note": comm.delivery_note,
            },
            references=[{"type": "communication", "id": str(comm.id)}],
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="communication.sent",
            incident_id=incident.id,
            entity_type="communication",
            entity_id=str(comm.id),
            summary=f"Communication delivery recorded: {comm.subject}",
            details={
                "channel": enum_value(comm.channel),
                "delivery_status": comm.delivery_status.value,
                "external_dispatch": False,
            },
        )
        return comm

    def cancel(
        self, organization_id: uuid.UUID, comm_id: uuid.UUID, actor: User, reason: str = ""
    ) -> IncidentCommunication:
        comm = self.get_communication(organization_id, comm_id)
        incident = self._incident_for(comm)
        assert_responder(self.db, incident, actor)
        if comm.status == CommunicationStatus.sent:
            raise ConflictError("A sent communication cannot be cancelled")
        if comm.status == CommunicationStatus.cancelled:
            raise ConflictError("Communication is already cancelled")
        comm.status = CommunicationStatus.cancelled
        comm.cancelled_by = actor.id
        comm.cancelled_at = utcnow()
        self.db.flush()
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.communication,
            title=f"Communication cancelled: {comm.subject}",
            body=reason or "",
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human,
            actor=actor,
            metadata={"communication_id": str(comm.id), "status": comm.status.value},
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="communication.cancelled",
            incident_id=incident.id,
            entity_type="communication",
            entity_id=str(comm.id),
            summary=f"Communication cancelled: {comm.subject}",
            details={"reason": reason or ""},
        )
        return comm
