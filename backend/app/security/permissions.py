"""Role-based access control: permissions, built-in roles and the role -> permission matrix."""

from __future__ import annotations

from enum import Enum


class Permission(str, Enum):
    DASHBOARD_READ = "dashboard:read"
    INFRASTRUCTURE_READ = "infrastructure:read"

    SERVICES_READ = "services:read"
    SERVICES_WRITE = "services:write"
    SERVICES_DELETE = "services:delete"

    MONITORING_READ = "monitoring:read"
    MONITORING_WRITE = "monitoring:write"
    MONITORING_RUN = "monitoring:run"

    ALERTS_READ = "alerts:read"
    ALERTS_WRITE = "alerts:write"

    INCIDENTS_READ = "incidents:read"
    INCIDENTS_WRITE = "incidents:write"
    INCIDENTS_INVESTIGATE = "incidents:investigate"

    TELEMETRY_READ = "telemetry:read"
    TELEMETRY_WRITE = "telemetry:write"
    TELEMETRY_COLLECT = "telemetry:collect"

    INTELLIGENCE_READ = "intelligence:read"
    INTELLIGENCE_RUN = "intelligence:run"

    KNOWLEDGE_READ = "knowledge:read"
    KNOWLEDGE_WRITE = "knowledge:write"
    KNOWLEDGE_DELETE = "knowledge:delete"

    REMEDIATION_READ = "remediation:read"
    REMEDIATION_PLAN = "remediation:plan"
    REMEDIATION_APPROVE = "remediation:approve"
    REMEDIATION_EXECUTE = "remediation:execute"
    REMEDIATION_POLICY_MANAGE = "remediation:policy_manage"

    EXECUTION_READ = "execution:read"
    EXECUTION_RUN = "execution:run"
    EXECUTION_OPERATE = "execution:operate"
    EXECUTION_ADMIN = "execution:admin"

    ORCHESTRATION_READ = "orchestration:read"
    ORCHESTRATION_OPERATE = "orchestration:operate"
    ORCHESTRATION_ADMIN = "orchestration:admin"

    USERS_READ = "users:read"
    USERS_WRITE = "users:write"
    ROLES_READ = "roles:read"
    ROLES_MANAGE = "roles:manage"
    SESSIONS_READ = "sessions:read"
    SESSIONS_REVOKE = "sessions:revoke"
    TEAMS_MANAGE = "teams:manage"
    ORGANIZATION_MANAGE = "organization:manage"

    SECURITY_READ = "security:read"
    SECURITY_VERIFY = "security:verify"
    SECURITY_RESPOND = "security:respond"

    PREDICTIVE_READ = "predictive:read"
    PREDICTIVE_RUN = "predictive:run"
    PREDICTIVE_FEEDBACK = "predictive:feedback"
    PREDICTIVE_MODEL_MANAGE = "predictive:model_manage"

    INTEGRATIONS_READ = "integrations:read"
    INTEGRATIONS_WRITE = "integrations:write"
    INTEGRATIONS_SECRETS = "integrations:secrets"
    INTEGRATIONS_OPERATE = "integrations:operate"
    INTEGRATIONS_TOOL_ADMIN = "integrations:tool_admin"

    SRE_READ = "sre:read"
    SRE_WRITE = "sre:write"
    SRE_EVALUATE = "sre:evaluate"
    SRE_REPORT = "sre:report"

    TWIN_READ = "twin:read"
    TWIN_WRITE = "twin:write"
    SIMULATION_READ = "simulation:read"
    SIMULATION_RUN = "simulation:run"
    SIMULATION_EVALUATE = "simulation:evaluate"

    COMMAND_READ = "command:read"
    COMMAND_OPERATE = "command:operate"
    COMMAND_ESCALATION_MANAGE = "command:escalation_manage"
    COMMAND_COMMS_APPROVE = "command:comms_approve"
    COMMAND_COMMS_SEND = "command:comms_send"
    COMMAND_POSTMORTEM_MANAGE = "command:postmortem_manage"

    RELIABILITY_READ = "reliability:read"
    RELIABILITY_OPERATE = "reliability:operate"
    RELIABILITY_MANAGE = "reliability:manage"
    RELIABILITY_ANALYZE = "reliability:analyze"
    RELIABILITY_APPROVE = "reliability:approve"


class Role(str, Enum):
    PLATFORM_ADMIN = "platform_admin"
    ORG_ADMIN = "org_admin"
    SECURITY_AUDITOR = "security_auditor"
    SRE_LEAD = "sre_lead"
    OPERATIONS_ENGINEER = "operations_engineer"
    INCIDENT_RESPONDER = "incident_responder"
    VIEWER = "viewer"


# Legacy role strings stored on older user rows (and still accepted by the API).
LEGACY_ROLE_ALIASES: dict[str, Role] = {
    "admin": Role.ORG_ADMIN,
    "operator": Role.OPERATIONS_ENGINEER,
    "viewer": Role.VIEWER,
}

ROLE_LABELS: dict[Role, str] = {
    Role.PLATFORM_ADMIN: "Platform Administrator",
    Role.ORG_ADMIN: "Organization Administrator",
    Role.SECURITY_AUDITOR: "Security Auditor",
    Role.SRE_LEAD: "SRE Lead",
    Role.OPERATIONS_ENGINEER: "Operations Engineer",
    Role.INCIDENT_RESPONDER: "Incident Responder",
    Role.VIEWER: "Viewer",
}

_READ_ONLY = {
    Permission.DASHBOARD_READ,
    Permission.INFRASTRUCTURE_READ,
    Permission.SERVICES_READ,
    Permission.MONITORING_READ,
    Permission.ALERTS_READ,
    Permission.INCIDENTS_READ,
    Permission.TELEMETRY_READ,
    Permission.INTELLIGENCE_READ,
    Permission.KNOWLEDGE_READ,
    Permission.REMEDIATION_READ,
    Permission.EXECUTION_READ,
    Permission.ORCHESTRATION_READ,
    Permission.PREDICTIVE_READ,
    Permission.SRE_READ,
    Permission.INTEGRATIONS_READ,
    Permission.TWIN_READ,
    Permission.SIMULATION_READ,
    Permission.COMMAND_READ,
    Permission.RELIABILITY_READ,
}

_AUDITOR = _READ_ONLY | {
    Permission.USERS_READ,
    Permission.ROLES_READ,
    Permission.SESSIONS_READ,
    Permission.SECURITY_READ,
    Permission.SECURITY_VERIFY,
}

_OPERATIONS = _READ_ONLY | {
    Permission.SERVICES_WRITE,
    Permission.MONITORING_WRITE,
    Permission.MONITORING_RUN,
    Permission.ALERTS_WRITE,
    Permission.INCIDENTS_WRITE,
    Permission.INCIDENTS_INVESTIGATE,
    Permission.TELEMETRY_WRITE,
    Permission.TELEMETRY_COLLECT,
    Permission.INTELLIGENCE_RUN,
    Permission.KNOWLEDGE_WRITE,
    Permission.KNOWLEDGE_DELETE,
    Permission.REMEDIATION_PLAN,
    Permission.EXECUTION_RUN,
    Permission.REMEDIATION_EXECUTE,
    Permission.EXECUTION_OPERATE,
    Permission.ORCHESTRATION_OPERATE,
    Permission.PREDICTIVE_RUN,
    Permission.PREDICTIVE_FEEDBACK,
    Permission.SRE_WRITE,
    Permission.SRE_EVALUATE,
    Permission.SRE_REPORT,
    Permission.INTEGRATIONS_WRITE,
    Permission.INTEGRATIONS_OPERATE,
    Permission.TWIN_WRITE,
    Permission.SIMULATION_RUN,
    Permission.SIMULATION_EVALUATE,
    Permission.COMMAND_OPERATE,
    Permission.COMMAND_POSTMORTEM_MANAGE,
    Permission.RELIABILITY_OPERATE,
    Permission.RELIABILITY_MANAGE,
    Permission.RELIABILITY_ANALYZE,
}

_SRE_LEAD = _OPERATIONS | {
    Permission.RELIABILITY_APPROVE,
    Permission.COMMAND_ESCALATION_MANAGE,
    Permission.COMMAND_COMMS_APPROVE,
    Permission.COMMAND_COMMS_SEND,
    Permission.INTEGRATIONS_SECRETS,
    Permission.INTEGRATIONS_TOOL_ADMIN,
    Permission.SERVICES_DELETE,
    Permission.REMEDIATION_APPROVE,
    Permission.REMEDIATION_POLICY_MANAGE,
    Permission.USERS_READ,
    Permission.ROLES_READ,
    Permission.TEAMS_MANAGE,
}

_RESPONDER = {
    Permission.DASHBOARD_READ,
    Permission.INFRASTRUCTURE_READ,
    Permission.SERVICES_READ,
    Permission.MONITORING_READ,
    Permission.ALERTS_READ,
    Permission.ALERTS_WRITE,
    Permission.INCIDENTS_READ,
    Permission.INCIDENTS_WRITE,
    Permission.INCIDENTS_INVESTIGATE,
    Permission.TELEMETRY_READ,
    Permission.INTELLIGENCE_READ,
    Permission.KNOWLEDGE_READ,
    Permission.KNOWLEDGE_WRITE,
    Permission.REMEDIATION_READ,
    Permission.EXECUTION_READ,
    Permission.ORCHESTRATION_READ,
    Permission.ORCHESTRATION_OPERATE,
    Permission.PREDICTIVE_READ,
    Permission.PREDICTIVE_FEEDBACK,
    Permission.SRE_READ,
    Permission.SRE_EVALUATE,
    Permission.INTEGRATIONS_OPERATE,
    Permission.TWIN_READ,
    Permission.SIMULATION_READ,
    Permission.COMMAND_READ,
    Permission.COMMAND_OPERATE,
    Permission.COMMAND_POSTMORTEM_MANAGE,
    Permission.RELIABILITY_READ,
    Permission.RELIABILITY_OPERATE,
}

_ADMIN = set(Permission)

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.PLATFORM_ADMIN: frozenset(_ADMIN),
    Role.ORG_ADMIN: frozenset(_ADMIN),
    Role.SECURITY_AUDITOR: frozenset(_AUDITOR),
    Role.SRE_LEAD: frozenset(_SRE_LEAD),
    Role.OPERATIONS_ENGINEER: frozenset(_OPERATIONS),
    Role.INCIDENT_RESPONDER: frozenset(_RESPONDER),
    Role.VIEWER: frozenset(_READ_ONLY),
}


def normalize_role(role: str | Role | None) -> Role | None:
    if role is None:
        return None
    if isinstance(role, Role):
        return role
    value = str(role).strip().lower()
    if value in LEGACY_ROLE_ALIASES:
        return LEGACY_ROLE_ALIASES[value]
    try:
        return Role(value)
    except ValueError:
        return None


def permissions_for_role(role: str | Role | None) -> frozenset[Permission]:
    normalized = normalize_role(role)
    if normalized is None:
        return frozenset()
    return ROLE_PERMISSIONS.get(normalized, frozenset())


def effective_role(user) -> str | None:
    """Role held in the active organization (set during authentication), else the stored role."""
    active = getattr(user, "active_role", None)
    return active if active else getattr(user, "role", None)


def canonical_role(user) -> str | None:
    """Effective role normalized to its RBAC value (legacy aliases resolved)."""
    normalized = normalize_role(effective_role(user))
    return normalized.value if normalized else None


def role_aliases(value: str | Role | None) -> set[str]:
    """All accepted spellings of a role (canonical value plus legacy aliases)."""
    normalized = normalize_role(value)
    if normalized is None:
        return set()
    return {normalized.value} | {legacy for legacy, role in LEGACY_ROLE_ALIASES.items() if role is normalized}


def has_permission(user, permission: Permission) -> bool:
    """Effective permission check. Users with no valid role get nothing (deny by default)."""
    if user is None or not getattr(user, "is_active", False):
        return False
    return permission in permissions_for_role(effective_role(user))


def permission_names(user) -> list[str]:
    if not getattr(user, "is_active", False):
        return []
    return sorted(p.value for p in permissions_for_role(effective_role(user)))


def role_label(role: str | Role | None) -> str:
    normalized = normalize_role(role)
    return ROLE_LABELS.get(normalized, "Unknown role") if normalized else "Unknown role"


def assignable_roles(actor_role: str) -> list[str]:
    """Roles an actor may grant. Only administrators can grant admin roles."""
    actor = normalize_role(actor_role)
    if actor is Role.PLATFORM_ADMIN:
        return [r.value for r in Role]
    if actor is Role.ORG_ADMIN:
        return [r.value for r in Role if r is not Role.PLATFORM_ADMIN]
    return []


def describe_matrix() -> list[dict]:
    return [
        {
            "role": role.value,
            "label": ROLE_LABELS[role],
            "permissions": sorted(p.value for p in ROLE_PERMISSIONS[role]),
        }
        for role in Role
    ]
