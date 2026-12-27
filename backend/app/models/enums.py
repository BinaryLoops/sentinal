from enum import Enum

from sqlalchemy import Enum as SAEnum


def str_enum(enum_cls: type[Enum], length: int = 32) -> SAEnum:
    """Store enums as portable VARCHAR values instead of PostgreSQL enum types."""
    return SAEnum(
        enum_cls,
        native_enum=False,
        length=length,
        values_callable=lambda members: [member.value for member in members],
        validate_strings=True,
    )


class ServiceEnvironment(str, Enum):
    production = "production"
    staging = "staging"
    development = "development"
    demo = "demo"


class ServiceTier(str, Enum):
    critical = "critical"
    high = "high"
    standard = "standard"


class SimulationProfile(str, Enum):
    stable = "stable"
    degraded = "degraded"
    flapping = "flapping"
    outage = "outage"
    random = "random"


class ServiceStatus(str, Enum):
    unknown = "unknown"
    healthy = "healthy"
    degraded = "degraded"
    down = "down"


class AlertSeverity(str, Enum):
    critical = "critical"
    high = "high"
    medium = "medium"
    low = "low"


class AlertStatus(str, Enum):
    open = "open"
    acknowledged = "acknowledged"
    resolved = "resolved"


class MonitoringSource(str, Enum):
    http_probe = "http_probe"
    prometheus = "prometheus"
    simulated = "simulated"
    none = "none"


class TargetKind(str, Enum):
    host = "host"
    container = "container"


class TargetStatus(str, Enum):
    healthy = "healthy"
    degraded = "degraded"
    down = "down"
    unknown = "unknown"


class AlertSource(str, Enum):
    monitoring_simulator = "monitoring_simulator"
    telemetry = "telemetry"
    alertmanager = "alertmanager"
    manual = "manual"


class AlertRule(str, Enum):
    service_down = "service_down"
    service_degraded = "service_degraded"
    host_down = "host_down"
    high_cpu = "high_cpu"
    high_memory = "high_memory"
    high_disk = "high_disk"
    target_down = "target_down"
    prometheus_rule = "prometheus_rule"
    manual = "manual"
    anomaly = "anomaly"
    forecast = "forecast"
    missing_telemetry = "missing_telemetry"
    dependency = "dependency"


class DetectionKind(str, Enum):
    threshold = "threshold"
    statistical = "statistical"
    rate_of_change = "rate_of_change"
    forecast = "forecast"
    missing_telemetry = "missing_telemetry"


class DetectionEventStatus(str, Enum):
    active = "active"
    resolved = "resolved"


class IncidentStatus(str, Enum):
    open = "open"
    investigating = "investigating"
    identified = "identified"
    monitoring = "monitoring"
    resolved = "resolved"
    closed = "closed"


class IncidentEventType(str, Enum):
    created = "created"
    status_changed = "status_changed"
    note_added = "note_added"
    investigation_requested = "investigation_requested"
    alert_linked = "alert_linked"
    alert_auto_resolved = "alert_auto_resolved"
    details_updated = "details_updated"
    investigation_completed = "investigation_completed"
    alert_correlated = "alert_correlated"
    root_cause_suggested = "root_cause_suggested"
    remediation_planned = "remediation_planned"
    remediation_approved = "remediation_approved"
    remediation_rejected = "remediation_rejected"
    remediation_cancelled = "remediation_cancelled"
    remediation_executed = "remediation_executed"
    execution_started = "execution_started"
    execution_succeeded = "execution_succeeded"
    execution_failed = "execution_failed"
    remediation_verification_failed = "remediation_verification_failed"
    remediation_rolled_back = "remediation_rolled_back"
    remediation_escalated = "remediation_escalated"
    workflow_transition = "workflow_transition"


class InvestigationStatus(str, Enum):
    not_started = "not_started"
    placeholder_requested = "placeholder_requested"
    completed = "completed"
    fallback_completed = "fallback_completed"
    failed = "failed"


class KnowledgeSourceType(str, Enum):
    runbook = "runbook"
    postmortem = "postmortem"
    architecture = "architecture"
    vendor_doc = "vendor_doc"
    sop = "sop"
    internal_note = "internal_note"
    other = "other"


class KnowledgeAccessLevel(str, Enum):
    organization = "organization"
    restricted = "restricted"


class KnowledgeDocumentStatus(str, Enum):
    active = "active"
    needs_review = "needs_review"
    archived = "archived"


class KnowledgeIngestionStatus(str, Enum):
    pending = "pending"
    processing = "processing"
    ready = "ready"
    failed = "failed"


class KnowledgeFeedbackKind(str, Enum):
    useful = "useful"
    not_useful = "not_useful"
    outdated = "outdated"
    incorrect = "incorrect"
    missing = "missing"


class KnowledgeGapType(str, Enum):
    missing_runbook = "missing_runbook"
    missing_documentation = "missing_documentation"
    stale_document = "stale_document"
    recurring_uncovered = "recurring_uncovered"
    unresolved_incident = "unresolved_incident"


class KnowledgeGapStatus(str, Enum):
    open = "open"
    acknowledged = "acknowledged"
    resolved = "resolved"
    dismissed = "dismissed"


class KnowledgeGapPriority(str, Enum):
    high = "high"
    medium = "medium"
    low = "low"


class RemediationActionType(str, Enum):
    restart_service = "restart_service"
    restart_container = "restart_container"
    scale_service = "scale_service"
    clear_temp_cache = "clear_temp_cache"
    rotate_service = "rotate_service"
    restore_config = "restore_config"
    apply_config_change = "apply_config_change"


class RemediationPlanStatus(str, Enum):
    pending_approval = "pending_approval"
    approved = "approved"
    rejected = "rejected"
    expired = "expired"
    cancelled = "cancelled"
    superseded = "superseded"
    executing = "executing"
    executed = "executed"
    failed = "failed"
    blocked = "blocked"


class RemediationRiskLevel(str, Enum):
    low = "low"
    medium = "medium"
    high = "high"
    critical = "critical"


class RemediationPolicyDecision(str, Enum):
    allow = "allow"
    require_approval = "require_approval"
    deny = "deny"


class RemediationApprovalStatus(str, Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"
    expired = "expired"
    cancelled = "cancelled"
    superseded = "superseded"


class RemediationPlanSource(str, Enum):
    deterministic = "deterministic"
    ai = "ai"


class RemediationExecutionStatus(str, Enum):
    succeeded = "succeeded"
    failed = "failed"


class RemediationActionStatus(str, Enum):
    proposed = "proposed"
    executed = "executed"
    failed = "failed"
    skipped = "skipped"


class ExecutionRunStatus(str, Enum):
    pending = "pending"
    validating = "validating"
    authorized = "authorized"
    executing = "executing"
    verifying = "verifying"
    succeeded = "succeeded"
    failed = "failed"
    rolled_back = "rolled_back"
    cancelled = "cancelled"
    timed_out = "timed_out"
    rolling_back = "rolling_back"


class ExecutionStepStatus(str, Enum):
    pending = "pending"
    executing = "executing"
    succeeded = "succeeded"
    failed = "failed"
    timed_out = "timed_out"
    skipped = "skipped"
    rolled_back = "rolled_back"


class RollbackStatus(str, Enum):
    not_available = "not_available"
    available = "available"
    running = "running"
    completed = "completed"
    failed = "failed"


class VerificationStatus(str, Enum):
    pending = "pending"
    passed = "passed"
    failed = "failed"
    regressed = "regressed"
    inconclusive = "inconclusive"


class InfrastructureAdapterType(str, Enum):
    http_service = "http_service"
    docker_engine = "docker_engine"


class WorkflowState(str, Enum):
    detected = "detected"
    triaging = "triaging"
    investigating = "investigating"
    root_cause_identified = "root_cause_identified"
    planning = "planning"
    awaiting_approval = "awaiting_approval"
    approved = "approved"
    executing = "executing"
    verifying = "verifying"
    resolved = "resolved"
    closed = "closed"
    failed = "failed"
    escalated = "escalated"
    cancelled = "cancelled"


class WorkflowRunStatus(str, Enum):
    active = "active"
    completed = "completed"
    failed = "failed"
    escalated = "escalated"
    cancelled = "cancelled"


class AutonomyLevel(int, Enum):
    observe = 0
    investigate = 1
    recommend = 2
    approve_to_execute = 3
    policy_bounded = 4


class IntegrationCategory(str, Enum):
    monitoring = "monitoring"
    cloud = "cloud"
    infrastructure = "infrastructure"
    itsm = "itsm"
    communication = "communication"
    developer = "developer"


class IntegrationStatus(str, Enum):
    connected = "connected"
    degraded = "degraded"
    error = "error"
    disabled = "disabled"
    disconnected = "disconnected"


class IntegrationAuthType(str, Enum):
    api_key = "api_key"
    bearer_token = "bearer_token"
    basic_auth = "basic_auth"
    oauth_client = "oauth_client"
    service_account = "service_account"
    aws_keys = "aws_keys"
    smtp = "smtp"
    webhook_secret = "webhook_secret"
    none = "none"


class HealthCheckStatus(str, Enum):
    healthy = "healthy"
    degraded = "degraded"
    unhealthy = "unhealthy"


class SyncRunStatus(str, Enum):
    running = "running"
    succeeded = "succeeded"
    failed = "failed"


class WebhookEventStatus(str, Enum):
    received = "received"
    processed = "processed"
    duplicate = "duplicate"
    failed = "failed"
    dead_letter = "dead_letter"


class DeliveryStatus(str, Enum):
    pending = "pending"
    delivered = "delivered"
    retrying = "retrying"
    failed = "failed"
    dead_letter = "dead_letter"


class TicketSyncStatus(str, Enum):
    created = "created"
    synced = "synced"
    failed = "failed"
    resolved = "resolved"


class McpToolTier(str, Enum):
    observation = "observation"
    diagnostic = "diagnostic"
    action = "action"


class McpCallStatus(str, Enum):
    completed = "completed"
    denied = "denied"
    pending_approval = "pending_approval"
    failed = "failed"


class TwinResourceKind(str, Enum):
    host = "host"
    container = "container"
    database = "database"
    network = "network"
    storage = "storage"
    cloud_resource = "cloud_resource"


class TwinHealth(str, Enum):
    healthy = "healthy"
    degraded = "degraded"
    down = "down"
    unknown = "unknown"


class TwinDependencyType(str, Enum):
    hosting = "hosting"
    data_store = "data_store"
    network = "network"
    storage = "storage"
    cloud = "cloud"
    queue = "queue"
    runtime = "runtime"


class SimulationCategory(str, Enum):
    fault = "fault"
    what_if = "what_if"
    remediation = "remediation"
    evaluation = "evaluation"
    capacity = "capacity"


class SimulationStatus(str, Enum):
    completed = "completed"
    failed = "failed"
