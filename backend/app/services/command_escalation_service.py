"""Escalation policies, escalation lifecycle and the deterministic scheduled tick (M15)."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.command.escalation import (
    ACTIVE_INCIDENT_STATUSES,
    build_incident_context,
    evaluate_policy,
    next_due,
    utcnow as rule_utcnow,
    validate_conditions,
    validate_levels,
)
from app.core.exceptions import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.models.command import (
    EscalationPolicy,
    IncidentCommandAssignment,
    IncidentEscalation,
    IncidentEscalationLevel,
)
from app.models.enums import (
    CommandAssignmentStatus,
    CommandRole,
    EscalationLevelStatus,
    EscalationMatchMode,
    EscalationStatus,
    EscalationTrigger,
    IncidentStatus,
    TimelineEventType,
    TimelineSource,
    TimelineVisibility,
)
from app.models.incident import Incident
from app.models.user import User
from app.services.command_common import (
    active_assignments,
    append_timeline,
    as_utc,
    assert_responder,
    display_name,
    enum_value,
    get_incident,
    get_user,
    record_audit,
)
from app.services.command_serializers import escalation_to_dict, policy_to_dict

ACTIVE_ESCALATION_STATUSES = (EscalationStatus.open, EscalationStatus.acknowledged)


class CommandEscalationService:
    def __init__(self, db: Session):
        self.db = db

    # ---------------------------------------------------------------- policies

    def list_policies(self, organization_id: uuid.UUID) -> list[dict]:
        rows = list(
            self.db.scalars(
                select(EscalationPolicy)
                .where(EscalationPolicy.organization_id == organization_id)
                .order_by(EscalationPolicy.priority.asc(), EscalationPolicy.name.asc())
            )
        )
        return [policy_to_dict(p) for p in rows]

    def get_policy(self, organization_id: uuid.UUID, policy_id: uuid.UUID) -> EscalationPolicy:
        policy = self.db.scalar(
            select(EscalationPolicy).where(
                EscalationPolicy.id == policy_id,
                EscalationPolicy.organization_id == organization_id,
            )
        )
        if policy is None:
            raise NotFoundError("Escalation policy not found")
        return policy

    def _validate_policy_payload(
        self, organization_id: uuid.UUID, payload: dict, *, partial: bool = False
    ) -> dict:
        cleaned: dict = {}
        if "name" in payload and payload["name"] is not None:
            name = payload["name"].strip()
            if len(name) < 2 or len(name) > 120:
                raise BadRequestError("Policy name must be between 2 and 120 characters")
            cleaned["name"] = name
        elif not partial:
            raise BadRequestError("Policy name is required")
        if "description" in payload and payload["description"] is not None:
            cleaned["description"] = payload["description"].strip()[:1000]
        if "enabled" in payload and payload["enabled"] is not None:
            cleaned["enabled"] = bool(payload["enabled"])
        if "priority" in payload and payload["priority"] is not None:
            if isinstance(payload["priority"], bool) or not isinstance(payload["priority"], int):
                raise BadRequestError("priority must be an integer")
            cleaned["priority"] = payload["priority"]
        if "match_mode" in payload and payload["match_mode"] is not None:
            try:
                cleaned["match_mode"] = EscalationMatchMode(payload["match_mode"])
            except ValueError:
                raise BadRequestError("match_mode must be 'all' or 'any'") from None
        if "conditions" in payload and payload["conditions"] is not None:
            try:
                cleaned["conditions"] = validate_conditions(payload["conditions"])
            except ValueError as exc:
                raise BadRequestError(str(exc)) from None
        if "levels" in payload and payload["levels"] is not None:
            try:
                cleaned["levels"] = validate_levels(payload["levels"])
            except ValueError as exc:
                raise BadRequestError(str(exc)) from None
            for level in cleaned["levels"]:
                if level["target_user_id"]:
                    self._validate_policy_target_user(organization_id, level["target_user_id"])
        elif not partial:
            raise BadRequestError("At least one escalation level is required")
        return cleaned

    def _validate_policy_target_user(self, organization_id: uuid.UUID, user_id: str) -> None:
        target = self.db.scalar(
            select(User).where(User.id == uuid.UUID(user_id), User.organization_id == organization_id)
        )
        if target is None:
            raise BadRequestError(f"Level target user {user_id} was not found")
        if not target.is_active:
            raise BadRequestError(f"Level target user {user_id} is inactive")

    def _ensure_unique_name(self, organization_id: uuid.UUID, name: str, exclude_id: uuid.UUID | None = None) -> None:
        query = select(EscalationPolicy).where(
            EscalationPolicy.organization_id == organization_id,
            EscalationPolicy.name == name,
        )
        if exclude_id is not None:
            query = query.where(EscalationPolicy.id != exclude_id)
        if self.db.scalar(query) is not None:
            raise ConflictError("An escalation policy with this name already exists")

    def create_policy(self, organization_id: uuid.UUID, actor: User, payload: dict) -> EscalationPolicy:
        cleaned = self._validate_policy_payload(organization_id, payload, partial=False)
        self._ensure_unique_name(organization_id, cleaned["name"])
        policy = EscalationPolicy(
            organization_id=organization_id,
            name=cleaned["name"],
            description=cleaned.get("description", ""),
            enabled=cleaned.get("enabled", True),
            priority=cleaned.get("priority", 100),
            match_mode=cleaned.get("match_mode", EscalationMatchMode.all),
            conditions=cleaned.get("conditions", {}),
            levels=cleaned["levels"],
            created_by=actor.id,
            updated_by=actor.id,
        )
        self.db.add(policy)
        self.db.flush()
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="escalation_policy.created",
            entity_type="escalation_policy",
            entity_id=str(policy.id),
            summary=f"Escalation policy created: {policy.name}",
            details={"levels": len(policy.levels), "match_mode": enum_value(policy.match_mode)},
        )
        return policy

    def update_policy(
        self, organization_id: uuid.UUID, policy_id: uuid.UUID, actor: User, payload: dict
    ) -> EscalationPolicy:
        policy = self.get_policy(organization_id, policy_id)
        cleaned = self._validate_policy_payload(organization_id, payload, partial=True)
        if "name" in cleaned and cleaned["name"] != policy.name:
            self._ensure_unique_name(organization_id, cleaned["name"], exclude_id=policy.id)
        for field, value in cleaned.items():
            setattr(policy, field, value)
        policy.updated_by = actor.id
        self.db.flush()
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="escalation_policy.updated",
            entity_type="escalation_policy",
            entity_id=str(policy.id),
            summary=f"Escalation policy updated: {policy.name}",
            details={"fields": sorted(cleaned.keys())},
        )
        return policy

    def delete_policy(self, organization_id: uuid.UUID, policy_id: uuid.UUID, actor: User) -> None:
        policy = self.get_policy(organization_id, policy_id)
        used = self.db.scalar(
            select(IncidentEscalation.id).where(IncidentEscalation.policy_id == policy.id).limit(1)
        )
        if used is not None:
            raise ConflictError(
                "Escalation policy has been used by an incident; disable it instead of deleting"
            )
        name = policy.name
        self.db.delete(policy)
        self.db.flush()
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="escalation_policy.deleted",
            entity_type="escalation_policy",
            entity_id=str(policy_id),
            summary=f"Escalation policy deleted: {name}",
        )

    # ------------------------------------------------------------- escalations

    def _levels(self, escalation_id: uuid.UUID) -> list[IncidentEscalationLevel]:
        return list(
            self.db.scalars(
                select(IncidentEscalationLevel)
                .where(IncidentEscalationLevel.escalation_id == escalation_id)
                .order_by(IncidentEscalationLevel.level.asc())
            )
        )

    def _serialize(self, esc: IncidentEscalation) -> dict:
        return escalation_to_dict(esc, self._levels(esc.id))

    def list_escalations(
        self,
        organization_id: uuid.UUID,
        incident_id: uuid.UUID,
        *,
        with_levels: bool = True,
    ) -> list[dict]:
        incident = get_incident(self.db, organization_id, incident_id)
        rows = list(
            self.db.scalars(
                select(IncidentEscalation)
                .where(IncidentEscalation.incident_id == incident.id)
                .order_by(IncidentEscalation.started_at.desc())
            )
        )
        if with_levels:
            return [self._serialize(r) for r in rows]
        return [escalation_to_dict(r) for r in rows]

    def get_escalation(
        self, organization_id: uuid.UUID, incident_id: uuid.UUID, escalation_id: uuid.UUID
    ) -> IncidentEscalation:
        incident = get_incident(self.db, organization_id, incident_id)
        esc = self.db.scalar(
            select(IncidentEscalation).where(
                IncidentEscalation.id == escalation_id,
                IncidentEscalation.incident_id == incident.id,
            )
        )
        if esc is None:
            raise NotFoundError("Escalation not found")
        return esc

    def _active_escalation(self, incident_id: uuid.UUID, policy_id: uuid.UUID) -> IncidentEscalation | None:
        return self.db.scalar(
            select(IncidentEscalation).where(
                IncidentEscalation.incident_id == incident_id,
                IncidentEscalation.policy_id == policy_id,
                IncidentEscalation.status.in_(ACTIVE_ESCALATION_STATUSES),
            )
        )

    def _activate_level(
        self,
        escalation: IncidentEscalation,
        policy: EscalationPolicy,
        level_number: int,
        now,
        *,
        actor: User | None = None,
        note: str = "",
    ) -> IncidentEscalationLevel:
        level_config = next(
            (lvl for lvl in (policy.levels or []) if int(lvl.get("level", 0)) == level_number),
            None,
        )
        if level_config is None:
            raise ConflictError(f"Escalation policy has no level {level_number}")

        target_role = level_config.get("target_role")
        target_user_id = None
        target_user_name = ""
        if level_config.get("target_user_id"):
            target_user_id = uuid.UUID(str(level_config["target_user_id"]))
            user = self.db.get(User, target_user_id)
            target_user_name = display_name(user) if user is not None else ""
        elif target_role:
            try:
                role = CommandRole(target_role)
            except ValueError:
                role = None
            holders = [
                a
                for a in active_assignments(self.db, escalation.incident_id)
                if a.role == role
            ]
            if holders:
                target_user_id = holders[0].user_id
                target_user_name = holders[0].user_name

        channel = level_config.get("channel") or "in_app"
        if target_user_name:
            target_label = target_user_name
        elif target_role:
            target_label = f"role {target_role} (unfilled)"
        else:
            target_label = "unresolved target"
        notification_note = (
            f"Internal notification recorded for {target_label} via {channel}. "
            "No external paging provider is configured; nothing was sent externally."
        )
        timeout_minutes = int(level_config.get("timeout_minutes") or 15)
        due_at = next_due(now, timeout_minutes)
        level = IncidentEscalationLevel(
            organization_id=escalation.organization_id,
            escalation_id=escalation.id,
            level=level_number,
            target_role=CommandRole(target_role) if target_role else None,
            target_user_id=target_user_id,
            target_user_name=target_user_name,
            channel=channel,
            status=EscalationLevelStatus.notified,
            due_at=due_at,
            activated_at=now,
            notified_at=now,
            notification_status="recorded_internal",
            notification_note=notification_note,
            note=note or None,
        )
        self.db.add(level)
        escalation.current_level = level_number
        escalation.next_due_at = due_at
        self.db.flush()

        incident = self.db.get(Incident, escalation.incident_id)
        if incident is not None:
            append_timeline(
                self.db,
                incident,
                event_type=TimelineEventType.escalation,
                title=f"Escalation level {level_number} notified: {escalation.policy_name} → {target_label}",
                body=escalation.trigger_reason or (level_config.get("description") or ""),
                visibility=TimelineVisibility.responders,
                source=TimelineSource.human if actor is not None else TimelineSource.system,
                actor=actor,
                metadata={
                    "escalation_id": str(escalation.id),
                    "policy_id": str(escalation.policy_id),
                    "level": level_number,
                    "target_role": target_role,
                    "target_user_name": target_user_name,
                    "channel": channel,
                    "notification_status": "recorded_internal",
                    "due_at": due_at.isoformat(),
                },
            )
        record_audit(
            self.db,
            organization_id=escalation.organization_id,
            actor=actor,
            action="escalation.level_notified",
            incident_id=escalation.incident_id,
            entity_type="escalation",
            entity_id=str(escalation.id),
            summary=f"Escalation level {level_number} notified for {escalation.policy_name}",
            details={"level": level_number, "target_user_name": target_user_name, "channel": channel},
        )
        return level

    def _create_escalation(
        self,
        incident: Incident,
        policy: EscalationPolicy,
        *,
        trigger_type: EscalationTrigger,
        trigger_reason: str,
        actor: User | None,
        dedupe_key: str,
        condition_snapshot: dict | None = None,
        note: str = "",
    ) -> IncidentEscalation:
        now = utcnow()
        esc = IncidentEscalation(
            organization_id=incident.organization_id,
            incident_id=incident.id,
            policy_id=policy.id,
            policy_name=policy.name,
            status=EscalationStatus.open,
            trigger_type=trigger_type,
            trigger_reason=trigger_reason,
            triggered_by=actor.id if actor is not None else None,
            triggered_by_name=display_name(actor) if actor is not None else "SENTINEL escalation engine",
            current_level=1,
            started_at=now,
            dedupe_key=dedupe_key[:200],
            condition_snapshot=condition_snapshot or {},
        )
        self.db.add(esc)
        self.db.flush()
        self._activate_level(esc, policy, 1, now, actor=actor, note=note)
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.escalation,
            title=f"Escalation triggered: {policy.name}",
            body=trigger_reason,
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human if actor is not None else TimelineSource.system,
            actor=actor,
            metadata={
                "escalation_id": str(esc.id),
                "policy_id": str(policy.id),
                "trigger_type": trigger_type.value,
                "dedupe_key": esc.dedupe_key,
            },
        )
        record_audit(
            self.db,
            organization_id=incident.organization_id,
            actor=actor,
            action="escalation.triggered",
            incident_id=incident.id,
            entity_type="escalation",
            entity_id=str(esc.id),
            summary=f"Escalation triggered via {policy.name}: {trigger_reason}",
            details={"trigger_type": trigger_type.value, "policy_id": str(policy.id)},
        )
        return esc

    def trigger(
        self,
        organization_id: uuid.UUID,
        incident_id: uuid.UUID,
        actor: User,
        policy_id: uuid.UUID,
        reason: str = "",
        *,
        idempotency_key: str | None = None,
    ) -> tuple[IncidentEscalation, bool]:
        incident = get_incident(self.db, organization_id, incident_id)
        assert_responder(self.db, incident, actor)
        policy = self.get_policy(organization_id, policy_id)
        if not policy.enabled:
            raise BadRequestError("Escalation policy is disabled")
        dedupe_key = f"manual:{policy.id}:{idempotency_key or uuid.uuid4()}"
        if idempotency_key:
            existing = self.db.scalar(
                select(IncidentEscalation).where(
                    IncidentEscalation.incident_id == incident.id,
                    IncidentEscalation.dedupe_key == dedupe_key,
                )
            )
            if existing is not None:
                return existing, False
        active = self._active_escalation(incident.id, policy.id)
        if active is not None:
            raise ConflictError("An active escalation already exists for this policy on this incident")
        reason = (reason or "").strip() or "Manual escalation"
        esc = self._create_escalation(
            incident,
            policy,
            trigger_type=EscalationTrigger.manual,
            trigger_reason=reason,
            actor=actor,
            dedupe_key=dedupe_key,
            condition_snapshot={"manual": True, "reason": reason},
        )
        return esc, True

    def _notified_current_level(self, esc: IncidentEscalation) -> IncidentEscalationLevel | None:
        return self.db.scalar(
            select(IncidentEscalationLevel)
            .where(
                IncidentEscalationLevel.escalation_id == esc.id,
                IncidentEscalationLevel.level == esc.current_level,
            )
            .limit(1)
        )

    def acknowledge(
        self,
        organization_id: uuid.UUID,
        incident_id: uuid.UUID,
        escalation_id: uuid.UUID,
        actor: User,
        note: str = "",
    ) -> IncidentEscalation:
        esc = self.get_escalation(organization_id, incident_id, escalation_id)
        incident = get_incident(self.db, organization_id, incident_id)
        assert_responder(self.db, incident, actor)
        if esc.status not in ACTIVE_ESCALATION_STATUSES:
            raise ConflictError(f"Escalation is {esc.status.value} and cannot be acknowledged")
        level = self._notified_current_level(esc)
        if level is None or level.status not in (
            EscalationLevelStatus.pending,
            EscalationLevelStatus.notified,
        ):
            raise ConflictError("Current escalation level has already been acknowledged or timed out")
        now = utcnow()
        level.status = EscalationLevelStatus.acknowledged
        level.acknowledged_at = now
        level.acknowledged_by = actor.id
        level.acknowledged_by_name = display_name(actor)
        if note:
            level.note = note
        esc.status = EscalationStatus.acknowledged
        if esc.acknowledged_at is None:
            esc.acknowledged_at = now
            esc.acknowledged_by = actor.id
            esc.acknowledged_by_name = display_name(actor)
        esc.next_due_at = None
        self.db.flush()
        title = f"Escalation acknowledged by {display_name(actor)}: {esc.policy_name} (level {esc.current_level})"
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.escalation,
            title=title,
            body=note or "",
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human,
            actor=actor,
            metadata={
                "escalation_id": str(esc.id),
                "level": esc.current_level,
                "status": EscalationStatus.acknowledged.value,
            },
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="escalation.acknowledged",
            incident_id=incident.id,
            entity_type="escalation",
            entity_id=str(esc.id),
            summary=title,
            details={"level": esc.current_level, "note": note},
        )
        return esc

    def advance(
        self,
        organization_id: uuid.UUID,
        incident_id: uuid.UUID,
        escalation_id: uuid.UUID,
        actor: User,
        reason: str = "",
    ) -> IncidentEscalation:
        esc = self.get_escalation(organization_id, incident_id, escalation_id)
        incident = get_incident(self.db, organization_id, incident_id)
        assert_responder(self.db, incident, actor)
        if esc.status not in ACTIVE_ESCALATION_STATUSES:
            raise ConflictError(f"Escalation is {esc.status.value} and cannot be advanced")
        policy = self.get_policy(organization_id, esc.policy_id)
        now = utcnow()
        level = self._notified_current_level(esc)
        if level is not None and level.status == EscalationLevelStatus.notified:
            level.status = EscalationLevelStatus.timed_out
            level.timed_out_at = now
        max_level = max((int(lvl.get("level", 0)) for lvl in (policy.levels or [])), default=0)
        next_level = esc.current_level + 1
        if next_level <= max_level:
            esc.status = EscalationStatus.open
            self._activate_level(esc, policy, next_level, now, actor=actor, note=reason)
            append_timeline(
                self.db,
                incident,
                event_type=TimelineEventType.escalation,
                title=f"Escalation advanced to level {next_level}: {esc.policy_name}",
                body=reason or "",
                visibility=TimelineVisibility.responders,
                source=TimelineSource.human,
                actor=actor,
                metadata={
                    "escalation_id": str(esc.id),
                    "from_level": next_level - 1,
                    "to_level": next_level,
                    "status": EscalationStatus.open.value,
                },
            )
            record_audit(
                self.db,
                organization_id=organization_id,
                actor=actor,
                action="escalation.advanced",
                incident_id=incident.id,
                entity_type="escalation",
                entity_id=str(esc.id),
                summary=f"Escalation advanced to level {next_level}",
                details={"from_level": next_level - 1, "to_level": next_level, "reason": reason},
            )
        else:
            self._exhaust(esc, incident, actor=actor, now=now, reason=reason)
        self.db.flush()
        return esc

    def _exhaust(
        self,
        esc: IncidentEscalation,
        incident: Incident,
        *,
        actor: User | None,
        now,
        reason: str = "",
    ) -> None:
        esc.status = EscalationStatus.exhausted
        esc.exhausted_at = now
        esc.next_due_at = None
        level = self._notified_current_level(esc)
        if level is not None and level.status == EscalationLevelStatus.notified:
            level.status = EscalationLevelStatus.timed_out
            level.timed_out_at = now
        self.db.flush()
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.escalation,
            title=f"Escalation exhausted: {esc.policy_name}",
            body=reason or "All escalation levels have been timed out.",
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human if actor is not None else TimelineSource.system,
            actor=actor,
            metadata={
                "escalation_id": str(esc.id),
                "level": esc.current_level,
                "status": EscalationStatus.exhausted.value,
            },
        )
        record_audit(
            self.db,
            organization_id=esc.organization_id,
            actor=actor,
            action="escalation.exhausted",
            incident_id=incident.id,
            entity_type="escalation",
            entity_id=str(esc.id),
            summary=f"Escalation exhausted after level {esc.current_level}",
            details={"reason": reason},
        )

    def resolve(
        self,
        organization_id: uuid.UUID,
        incident_id: uuid.UUID,
        escalation_id: uuid.UUID,
        actor: User,
        reason: str = "",
        *,
        cancelled: bool = False,
    ) -> IncidentEscalation:
        esc = self.get_escalation(organization_id, incident_id, escalation_id)
        incident = get_incident(self.db, organization_id, incident_id)
        assert_responder(self.db, incident, actor)
        if esc.status not in ACTIVE_ESCALATION_STATUSES:
            raise ConflictError(f"Escalation is already {esc.status.value}")
        now = utcnow()
        esc.status = EscalationStatus.cancelled if cancelled else EscalationStatus.resolved
        esc.resolved_at = now
        esc.resolved_by = actor.id
        esc.resolved_by_name = display_name(actor)
        esc.resolve_reason = (reason or "").strip() or (
            "Cancelled" if cancelled else "Resolved"
        )
        esc.next_due_at = None
        for level in self._levels(esc.id):
            if level.status == EscalationLevelStatus.notified:
                level.status = EscalationLevelStatus.timed_out if not cancelled else EscalationLevelStatus.skipped
                level.timed_out_at = now if not cancelled else None
        self.db.flush()
        title = (
            f"Escalation cancelled: {esc.policy_name}"
            if cancelled
            else f"Escalation resolved: {esc.policy_name}"
        )
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.escalation,
            title=title,
            body=esc.resolve_reason or "",
            visibility=TimelineVisibility.responders,
            source=TimelineSource.human,
            actor=actor,
            metadata={
                "escalation_id": str(esc.id),
                "status": esc.status.value,
                "reason": esc.resolve_reason,
            },
        )
        record_audit(
            self.db,
            organization_id=organization_id,
            actor=actor,
            action="escalation.cancelled" if cancelled else "escalation.resolved",
            incident_id=incident.id,
            entity_type="escalation",
            entity_id=str(esc.id),
            summary=title,
            details={"reason": esc.resolve_reason},
        )
        return esc

    # -------------------------------------------------------------------- tick

    def tick(
        self,
        organization_id: uuid.UUID | None = None,
        now=None,
    ) -> dict:
        """Advance due levels, resolve escalations for closed incidents, evaluate auto rules."""
        now = now or utcnow()
        counts = {
            "evaluated_at": now,
            "incidents_evaluated": 0,
            "policies_evaluated": 0,
            "triggered": 0,
            "advanced": 0,
            "exhausted": 0,
            "resolved_incident_closed": 0,
            "timed_out_acknowledgements": 0,
        }

        esc_query = select(IncidentEscalation).where(
            IncidentEscalation.status.in_(ACTIVE_ESCALATION_STATUSES)
        )
        if organization_id is not None:
            esc_query = esc_query.where(IncidentEscalation.organization_id == organization_id)
        active = list(self.db.scalars(esc_query.order_by(IncidentEscalation.started_at.asc())))
        for esc in active:
            incident = self.db.get(Incident, esc.incident_id)
            if incident is None:
                continue
            if incident.status in (IncidentStatus.resolved, IncidentStatus.closed):
                self._system_resolve(esc, incident, now, "Incident resolved")
                counts["resolved_incident_closed"] += 1
                continue
            if (
                esc.status == EscalationStatus.open
                and esc.next_due_at is not None
                and as_utc(esc.next_due_at) <= now
            ):
                policy = self.db.get(EscalationPolicy, esc.policy_id)
                if policy is None:
                    self._system_resolve(esc, incident, now, "Escalation policy no longer exists")
                    counts["resolved_incident_closed"] += 1
                    continue
                level = self._notified_current_level(esc)
                if level is not None and level.status == EscalationLevelStatus.notified:
                    level.status = EscalationLevelStatus.timed_out
                    level.timed_out_at = now
                max_level = max(
                    (int(lvl.get("level", 0)) for lvl in (policy.levels or [])), default=0
                )
                next_level = esc.current_level + 1
                if next_level <= max_level:
                    self._activate_level(
                        esc,
                        policy,
                        next_level,
                        now,
                        actor=None,
                        note="Automatically advanced after timeout",
                    )
                    append_timeline(
                        self.db,
                        incident,
                        event_type=TimelineEventType.escalation,
                        title=f"Escalation advanced to level {next_level}: {esc.policy_name}",
                        body="Previous level timed out; next level notified internally.",
                        visibility=TimelineVisibility.responders,
                        source=TimelineSource.system,
                        metadata={
                            "escalation_id": str(esc.id),
                            "from_level": next_level - 1,
                            "to_level": next_level,
                            "status": EscalationStatus.open.value,
                        },
                    )
                    record_audit(
                        self.db,
                        organization_id=esc.organization_id,
                        actor=None,
                        action="escalation.advanced",
                        incident_id=incident.id,
                        entity_type="escalation",
                        entity_id=str(esc.id),
                        summary=f"Escalation auto-advanced to level {next_level} after timeout",
                        details={"from_level": next_level - 1, "to_level": next_level},
                    )
                    counts["advanced"] += 1
                else:
                    self._exhaust(
                        esc,
                        incident,
                        actor=None,
                        now=now,
                        reason="All escalation levels timed out",
                    )
                    counts["exhausted"] += 1

        incident_query = select(Incident).where(
            Incident.status.in_(ACTIVE_INCIDENT_STATUSES)
        )
        policy_query = select(EscalationPolicy).where(EscalationPolicy.enabled.is_(True))
        if organization_id is not None:
            incident_query = incident_query.where(Incident.organization_id == organization_id)
            policy_query = policy_query.where(EscalationPolicy.organization_id == organization_id)
        incidents = list(self.db.scalars(incident_query.order_by(Incident.created_at.asc())))
        policies = list(
            self.db.scalars(
                policy_query.order_by(EscalationPolicy.priority.asc(), EscalationPolicy.created_at.asc())
            )
        )
        policies_by_org: dict[uuid.UUID, list[EscalationPolicy]] = {}
        for policy in policies:
            if not (policy.conditions or {}):
                continue
            policies_by_org.setdefault(policy.organization_id, []).append(policy)

        for incident in incidents:
            org_policies = policies_by_org.get(incident.organization_id, [])
            if not org_policies:
                continue
            counts["incidents_evaluated"] += 1
            context = build_incident_context(self.db, incident, now)
            for policy in org_policies:
                counts["policies_evaluated"] += 1
                evaluation = evaluate_policy(policy, context, now)
                if not evaluation.matched or evaluation.trigger is None:
                    continue
                dedupe_key = f"rule:{policy.id}:{evaluation.trigger}:{evaluation.fingerprint}"
                already = self.db.scalar(
                    select(IncidentEscalation.id).where(
                        IncidentEscalation.incident_id == incident.id,
                        IncidentEscalation.dedupe_key == dedupe_key,
                    )
                )
                if already is not None:
                    continue
                if self._active_escalation(incident.id, policy.id) is not None:
                    continue
                try:
                    trigger = EscalationTrigger(evaluation.trigger)
                except ValueError:
                    trigger = EscalationTrigger.severity
                self._create_escalation(
                    incident,
                    policy,
                    trigger_type=trigger,
                    trigger_reason="; ".join(evaluation.reasons) or "Escalation rule matched",
                    actor=None,
                    dedupe_key=dedupe_key,
                    condition_snapshot=context,
                )
                counts["triggered"] += 1
        self.db.flush()
        return counts

    def _system_resolve(
        self, esc: IncidentEscalation, incident: Incident, now, reason: str
    ) -> None:
        esc.status = EscalationStatus.resolved
        esc.resolved_at = now
        esc.resolved_by = None
        esc.resolved_by_name = "SENTINEL escalation engine"
        esc.resolve_reason = reason
        esc.next_due_at = None
        for level in self._levels(esc.id):
            if level.status in (EscalationLevelStatus.notified, EscalationLevelStatus.pending):
                level.status = EscalationLevelStatus.skipped
        self.db.flush()
        append_timeline(
            self.db,
            incident,
            event_type=TimelineEventType.escalation,
            title=f"Escalation resolved: {esc.policy_name}",
            body=reason,
            visibility=TimelineVisibility.responders,
            source=TimelineSource.system,
            metadata={"escalation_id": str(esc.id), "status": EscalationStatus.resolved.value},
        )
        record_audit(
            self.db,
            organization_id=esc.organization_id,
            actor=None,
            action="escalation.resolved",
            incident_id=incident.id,
            entity_type="escalation",
            entity_id=str(esc.id),
            summary=f"Escalation resolved automatically: {reason}",
        )

    def evaluate_incident(
        self, organization_id: uuid.UUID, incident_id: uuid.UUID, actor: User, now=None
    ) -> dict:
        """Evaluate all enabled policies for one incident without advancing timers."""
        now = now or utcnow()
        incident = get_incident(self.db, organization_id, incident_id)
        assert_responder(self.db, incident, actor)
        policies = list(
            self.db.scalars(
                select(EscalationPolicy)
                .where(
                    EscalationPolicy.organization_id == organization_id,
                    EscalationPolicy.enabled.is_(True),
                )
                .order_by(EscalationPolicy.priority.asc())
            )
        )
        context = build_incident_context(self.db, incident, now)
        results = []
        triggered = []
        for policy in policies:
            evaluation = evaluate_policy(policy, context, now)
            item = {
                "policy_id": policy.id,
                "policy_name": policy.name,
                "matched": evaluation.matched,
                "reasons": evaluation.reasons,
                "trigger": evaluation.trigger,
            }
            if evaluation.matched and evaluation.trigger:
                dedupe_key = f"rule:{policy.id}:{evaluation.trigger}:{evaluation.fingerprint}"
                already = self.db.scalar(
                    select(IncidentEscalation.id).where(
                        IncidentEscalation.incident_id == incident.id,
                        IncidentEscalation.dedupe_key == dedupe_key,
                    )
                )
                active = self._active_escalation(incident.id, policy.id)
                if already is None and active is None:
                    trigger = (
                        EscalationTrigger(evaluation.trigger)
                        if evaluation.trigger in {t.value for t in EscalationTrigger}
                        else EscalationTrigger.severity
                    )
                    esc = self._create_escalation(
                        incident,
                        policy,
                        trigger_type=trigger,
                        trigger_reason="; ".join(evaluation.reasons),
                        actor=actor,
                        dedupe_key=dedupe_key,
                        condition_snapshot=context,
                    )
                    item["escalation_id"] = esc.id
                    triggered.append(esc)
                elif active is not None:
                    item["skipped_reason"] = "active_escalation_exists"
                else:
                    item["skipped_reason"] = "condition_already_escalated"
            results.append(item)
        self.db.flush()
        return {
            "evaluated_at": now,
            "incident_id": incident.id,
            "context": context,
            "results": results,
            "triggered": [self._serialize(esc) for esc in triggered],
        }


def utcnow():
    return rule_utcnow()
