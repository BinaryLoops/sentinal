"""Controlled remediation action catalog.

Only actions defined here can exist in a plan. Every action is resolved against a
known SENTINEL resource (service or registered container target) and its parameters
are validated against a strict schema. Free-form commands, scripts and paths are
never accepted, including from AI proposals.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.enums import RemediationActionType, TargetKind
from app.models.monitoring import TelemetryTarget
from app.models.remediation import ApprovedConfigChange, ServiceConfigSnapshot
from app.models.service import Service

SAFE_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SAFE_CACHE_NAME = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")
SHELL_METACHARACTERS = re.compile(r"[;&|`$<>\n\r\\\"']")


@dataclass(frozen=True)
class ParameterSpec:
    kind: str
    required: bool = False
    default: Any = None
    minimum: int | None = None
    maximum: int | None = None
    choices: tuple[str, ...] = ()
    pattern: re.Pattern[str] | None = None
    description: str = ""


@dataclass(frozen=True)
class ActionSpec:
    action_type: RemediationActionType
    display_name: str
    description: str
    target_kinds: tuple[str, ...]
    parameters: dict[str, ParameterSpec]
    reversible: bool
    data_loss_potential: str
    availability_impact: str
    maintenance_required: bool
    estimated_duration_seconds: int
    required_permissions: tuple[str, ...]
    rollback: str
    metadata: dict[str, Any] = field(default_factory=dict)


ACTION_SPECS: dict[RemediationActionType, ActionSpec] = {
    RemediationActionType.restart_service: ActionSpec(
        action_type=RemediationActionType.restart_service,
        display_name="Restart service",
        description="Restart all instances of a registered service through its orchestrator.",
        target_kinds=("service",),
        parameters={
            "graceful": ParameterSpec("bool", default=True, description="Drain connections before restart."),
            "drain_seconds": ParameterSpec(
                "int", default=10, minimum=0, maximum=120, description="Seconds to drain before stopping."
            ),
        },
        reversible=True,
        data_loss_potential="none",
        availability_impact="low",
        maintenance_required=False,
        estimated_duration_seconds=45,
        required_permissions=("remediation.execute", "services.restart"),
        rollback="Restarting is repeatable; if health does not recover, restart the previous known-good config snapshot.",
    ),
    RemediationActionType.restart_container: ActionSpec(
        action_type=RemediationActionType.restart_container,
        display_name="Restart container",
        description="Restart one registered container telemetry target.",
        target_kinds=("container",),
        parameters={
            "timeout_seconds": ParameterSpec(
                "int", default=60, minimum=5, maximum=300, description="Graceful stop timeout."
            ),
        },
        reversible=True,
        data_loss_potential="none",
        availability_impact="medium",
        maintenance_required=False,
        estimated_duration_seconds=60,
        required_permissions=("remediation.execute", "infrastructure.restart"),
        rollback="Containers are stateless; a failed restart is retried by the scheduler from the previous image.",
    ),
    RemediationActionType.scale_service: ActionSpec(
        action_type=RemediationActionType.scale_service,
        display_name="Scale service",
        description="Adjust the replica count of a registered service within policy limits.",
        target_kinds=("service",),
        parameters={
            "replicas": ParameterSpec(
                "int", required=True, minimum=1, maximum=10, description="Target replica count."
            ),
        },
        reversible=True,
        data_loss_potential="none",
        availability_impact="low",
        maintenance_required=False,
        estimated_duration_seconds=90,
        required_permissions=("remediation.execute", "services.scale"),
        rollback="Scale back to the documented baseline replica count.",
    ),
    RemediationActionType.clear_temp_cache: ActionSpec(
        action_type=RemediationActionType.clear_temp_cache,
        display_name="Clear temporary cache",
        description="Flush a named temporary cache namespace for a service. Only temporary/scratch caches are allowed.",
        target_kinds=("service",),
        parameters={
            "cache_name": ParameterSpec(
                "str", required=True, pattern=SAFE_CACHE_NAME, description="Registered temporary cache name."
            ),
            "scope": ParameterSpec(
                "str", required=True, choices=("temporary", "scratch", "ephemeral"), description="Cache scope."
            ),
        },
        reversible=False,
        data_loss_potential="medium",
        availability_impact="low",
        maintenance_required=False,
        estimated_duration_seconds=20,
        required_permissions=("remediation.execute", "cache.flush"),
        rollback="Temporary caches are rebuilt from source on demand; no persistent data is removed.",
    ),
    RemediationActionType.rotate_service: ActionSpec(
        action_type=RemediationActionType.rotate_service,
        display_name="Rotate service",
        description="Run a predefined zero- or low-downtime service rotation procedure.",
        target_kinds=("service",),
        parameters={
            "procedure": ParameterSpec(
                "str",
                required=True,
                choices=("rolling_restart", "blue_green_cutover", "certificate_rotation"),
                description="Predefined procedure name.",
            ),
        },
        reversible=False,
        data_loss_potential="none",
        availability_impact="medium",
        maintenance_required=True,
        estimated_duration_seconds=300,
        required_permissions=("remediation.execute", "services.rotate"),
        rollback="Keep the previous blue-green pool and certificate until verification passes.",
    ),
    RemediationActionType.restore_config: ActionSpec(
        action_type=RemediationActionType.restore_config,
        display_name="Restore configuration",
        description="Restore a service to a registered known-good configuration snapshot.",
        target_kinds=("service",),
        parameters={
            "config_version": ParameterSpec(
                "str", required=True, pattern=SAFE_TOKEN, description="Known-good config snapshot label."
            ),
        },
        reversible=True,
        data_loss_potential="low",
        availability_impact="medium",
        maintenance_required=True,
        estimated_duration_seconds=120,
        required_permissions=("remediation.execute", "config.restore"),
        rollback="The current configuration is captured before restore and can be re-applied.",
    ),
    RemediationActionType.apply_config_change: ActionSpec(
        action_type=RemediationActionType.apply_config_change,
        display_name="Apply approved config change",
        description="Apply a pre-approved configuration change to a service.",
        target_kinds=("service",),
        parameters={
            "change_key": ParameterSpec(
                "str", required=True, pattern=SAFE_TOKEN, description="Approved change identifier."
            ),
        },
        reversible=True,
        data_loss_potential="low",
        availability_impact="medium",
        maintenance_required=True,
        estimated_duration_seconds=90,
        required_permissions=("remediation.execute", "config.apply"),
        rollback="Capture the current configuration and restore the previous approved change.",
    ),
}

ACTION_ORDER = list(ACTION_SPECS.keys())


def spec_for(action_type: RemediationActionType | str) -> ActionSpec | None:
    if isinstance(action_type, RemediationActionType):
        return ACTION_SPECS.get(action_type)
    try:
        return ACTION_SPECS.get(RemediationActionType(action_type))
    except ValueError:
        return None


def catalog_description() -> list[dict[str, Any]]:
    items = []
    for spec in ACTION_SPECS.values():
        items.append(
            {
                "action_type": spec.action_type.value,
                "display_name": spec.display_name,
                "description": spec.description,
                "target_kinds": list(spec.target_kinds),
                "parameters": {
                    name: {
                        "kind": param.kind,
                        "required": param.required,
                        "default": param.default,
                        "min": param.minimum,
                        "max": param.maximum,
                        "choices": list(param.choices),
                        "pattern": param.pattern.pattern if param.pattern else None,
                        "description": param.description,
                    }
                    for name, param in spec.parameters.items()
                },
                "reversible": spec.reversible,
                "data_loss_potential": spec.data_loss_potential,
                "availability_impact": spec.availability_impact,
                "maintenance_required": spec.maintenance_required,
                "estimated_duration_seconds": spec.estimated_duration_seconds,
                "required_permissions": list(spec.required_permissions),
            }
        )
    return items


def _parse_uuid(value: Any) -> uuid.UUID | None:
    if isinstance(value, uuid.UUID):
        return value
    if isinstance(value, str):
        try:
            return uuid.UUID(value)
        except ValueError:
            return None
    return None


def resolve_target(db: Session, target_kind: str, target_ref: dict[str, Any]) -> tuple[dict | None, list[dict]]:
    """Resolve an action target to a concrete registered resource."""
    errors: list[dict] = []
    if not isinstance(target_ref, dict):
        return None, [{"code": "target.invalid", "field": "target", "message": "Target must be an object."}]
    ref_id = target_ref.get("id")
    ref_name = target_ref.get("name")
    if target_kind == "service":
        service = None
        parsed = _parse_uuid(ref_id)
        if parsed is not None:
            service = db.get(Service, parsed)
        if service is None and isinstance(ref_name, str) and ref_name:
            service = db.scalar(select(Service).where(Service.name == ref_name))
        if service is None:
            errors.append(
                {
                    "code": "target.not_found",
                    "field": "target",
                    "message": f"No registered service matches target '{ref_name or ref_id or ''}'.",
                }
            )
            return None, errors
        return {
            "kind": "service",
            "id": str(service.id),
            "name": service.name,
            "environment": service.environment.value if hasattr(service.environment, "value") else str(service.environment),
            "tier": service.tier.value if hasattr(service.tier, "value") else str(service.tier),
        }, errors
    if target_kind == "container":
        target = None
        parsed = _parse_uuid(ref_id)
        if parsed is not None:
            target = db.get(TelemetryTarget, parsed)
        if target is None and isinstance(ref_name, str) and ref_name:
            target = db.scalar(select(TelemetryTarget).where(TelemetryTarget.name == ref_name))
        if target is None:
            errors.append(
                {
                    "code": "target.not_found",
                    "field": "target",
                    "message": f"No registered container target matches '{ref_name or ref_id or ''}'.",
                }
            )
            return None, errors
        if target.kind != TargetKind.container:
            errors.append(
                {
                    "code": "target.kind_mismatch",
                    "field": "target",
                    "message": f"Target '{target.name}' is a {target.kind.value}, not a container.",
                }
            )
            return None, errors
        return {
            "kind": "container",
            "id": str(target.id),
            "name": target.name,
            "environment": target.environment.value
            if hasattr(target.environment, "value")
            else str(target.environment),
            "tier": None,
        }, errors
    return None, [
        {
            "code": "target.unsupported_kind",
            "field": "target",
            "message": f"Unsupported target kind '{target_kind}'.",
        }
    ]


def validate_parameters(spec: ActionSpec, parameters: Any) -> tuple[dict, list[dict]]:
    errors: list[dict] = []
    normalized: dict[str, Any] = {}
    if parameters is None:
        parameters = {}
    if not isinstance(parameters, dict):
        return {}, [{"code": "parameters.invalid", "field": "parameters", "message": "Parameters must be an object."}]
    for key in parameters:
        if key not in spec.parameters:
            errors.append(
                {
                    "code": "parameters.unknown",
                    "field": f"parameters.{key}",
                    "message": f"Parameter '{key}' is not allowed for {spec.action_type.value}.",
                }
            )
    for name, pspec in spec.parameters.items():
        value = parameters.get(name, pspec.default)
        if value is None and pspec.required:
            errors.append(
                {
                    "code": "parameters.required",
                    "field": f"parameters.{name}",
                    "message": f"Parameter '{name}' is required for {spec.action_type.value}.",
                }
            )
            continue
        if value is None:
            continue
        if pspec.kind == "int":
            if isinstance(value, bool) or not isinstance(value, int):
                errors.append(
                    {
                        "code": "parameters.type",
                        "field": f"parameters.{name}",
                        "message": f"Parameter '{name}' must be an integer.",
                    }
                )
                continue
            if pspec.minimum is not None and value < pspec.minimum:
                errors.append(
                    {
                        "code": "parameters.range",
                        "field": f"parameters.{name}",
                        "message": f"Parameter '{name}' must be at least {pspec.minimum}.",
                    }
                )
                continue
            if pspec.maximum is not None and value > pspec.maximum:
                errors.append(
                    {
                        "code": "parameters.range",
                        "field": f"parameters.{name}",
                        "message": f"Parameter '{name}' must be at most {pspec.maximum}.",
                    }
                )
                continue
        elif pspec.kind == "bool":
            if not isinstance(value, bool):
                errors.append(
                    {
                        "code": "parameters.type",
                        "field": f"parameters.{name}",
                        "message": f"Parameter '{name}' must be a boolean.",
                    }
                )
                continue
        elif pspec.kind == "str":
            if not isinstance(value, str):
                errors.append(
                    {
                        "code": "parameters.type",
                        "field": f"parameters.{name}",
                        "message": f"Parameter '{name}' must be a string.",
                    }
                )
                continue
            if SHELL_METACHARACTERS.search(value):
                errors.append(
                    {
                        "code": "parameters.unsafe",
                        "field": f"parameters.{name}",
                        "message": f"Parameter '{name}' contains characters that are not allowed.",
                    }
                )
                continue
            if pspec.choices and value not in pspec.choices:
                errors.append(
                    {
                        "code": "parameters.choice",
                        "field": f"parameters.{name}",
                        "message": f"Parameter '{name}' must be one of: {', '.join(pspec.choices)}.",
                    }
                )
                continue
            if pspec.pattern and not pspec.pattern.match(value):
                errors.append(
                    {
                        "code": "parameters.pattern",
                        "field": f"parameters.{name}",
                        "message": f"Parameter '{name}' has an invalid format.",
                    }
                )
                continue
        normalized[name] = value
    return normalized, errors


def validate_action(db: Session, payload: dict[str, Any]) -> dict[str, Any]:
    """Validate one proposed action. Never trusts the payload: catalog, target and params only."""
    errors: list[dict] = []
    if not isinstance(payload, dict):
        return {"valid": False, "errors": [{"code": "action.invalid", "field": "action", "message": "Action must be an object."}]}
    for forbidden in ("command", "script", "shell", "exec", "path", "cmd"):
        if forbidden in payload:
            errors.append(
                {
                    "code": "action.forbidden_field",
                    "field": forbidden,
                    "message": f"Field '{forbidden}' is not permitted in remediation actions.",
                }
            )
    action_type = payload.get("action_type")
    spec = spec_for(action_type) if isinstance(action_type, str) else None
    if spec is None:
        return {
            "valid": False,
            "errors": errors
            + [
                {
                    "code": "action.unsupported",
                    "field": "action_type",
                    "message": f"Action type '{action_type}' is not in the remediation catalog.",
                }
            ],
        }
    target_kind = payload.get("target_kind") or (spec.target_kinds[0] if len(spec.target_kinds) == 1 else None)
    target_ref = payload.get("target")
    if target_ref is None and ("target_id" in payload or "target_name" in payload):
        target_ref = {"id": payload.get("target_id"), "name": payload.get("target_name")}
    if not isinstance(target_kind, str) or target_kind not in spec.target_kinds:
        errors.append(
            {
                "code": "target.unsupported_kind",
                "field": "target_kind",
                "message": f"Target kind must be one of: {', '.join(spec.target_kinds)}.",
            }
        )
        return {"valid": False, "errors": errors}
    target, target_errors = resolve_target(db, target_kind, target_ref)
    errors.extend(target_errors)
    params, param_errors = validate_parameters(spec, payload.get("parameters"))
    errors.extend(param_errors)

    if target is not None and target["kind"] == "service" and target["id"]:
        service_uuid = uuid.UUID(target["id"])
        if spec.action_type == RemediationActionType.restore_config and "config_version" in params:
            snapshot = db.scalar(
                select(ServiceConfigSnapshot).where(
                    ServiceConfigSnapshot.service_id == service_uuid,
                    ServiceConfigSnapshot.version_label == params["config_version"],
                )
            )
            if snapshot is None or not snapshot.is_known_good:
                errors.append(
                    {
                        "code": "target.config_snapshot_unknown",
                        "field": "parameters.config_version",
                        "message": "No known-good configuration snapshot matches this version for the target service.",
                    }
                )
        if spec.action_type == RemediationActionType.apply_config_change and "change_key" in params:
            change = db.scalar(
                select(ApprovedConfigChange).where(
                    ApprovedConfigChange.service_id == service_uuid,
                    ApprovedConfigChange.change_key == params["change_key"],
                )
            )
            if change is None or not change.approved:
                errors.append(
                    {
                        "code": "target.config_change_unapproved",
                        "field": "parameters.change_key",
                        "message": "The configuration change is not registered and approved for the target service.",
                    }
                )
    if errors or target is None:
        return {"valid": False, "errors": errors}

    return {
        "valid": True,
        "errors": [],
        "action_type": spec.action_type.value,
        "target_kind": target["kind"],
        "target_id": target["id"],
        "target_name": target["name"],
        "target_environment": target.get("environment"),
        "target_tier": target.get("tier"),
        "parameters": params,
        "spec": spec,
    }
