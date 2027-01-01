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
    sre = "sre"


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
    slo_burn_rate = "slo_burn_rate"
    error_budget_exhausted = "error_budget_exhausted"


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


class SLIType(str, Enum):
    availability = "availability"
    latency = "latency"
    error_rate = "error_rate"
    throughput = "throughput"
    processing = "processing"
    custom = "custom"


class SLODataSource(str, Enum):
    service_checks = "service_checks"
    telemetry_metric = "telemetry_metric"


class MetricComparator(str, Enum):
    gte = ">="
    gt = ">"
    lte = "<="
    lt = "<"
    eq = "=="


class ErrorBudgetStatus(str, Enum):
    healthy = "healthy"
    warning = "warning"
    critical = "critical"
    exhausted = "exhausted"
    insufficient_data = "insufficient_data"


class DataQualityStatus(str, Enum):
    ok = "ok"
    partial = "partial"
    stale = "stale"
    missing = "missing"
    invalid = "invalid"


class SLOAlertRule(str, Enum):
    fast_burn = "fast_burn"
    slow_burn = "slow_burn"
    ticket_burn = "ticket_burn"
    budget_exhausted = "budget_exhausted"


class SLOAlertStatus(str, Enum):
    ok = "ok"
    pending = "pending"
    firing = "firing"
    suppressed = "suppressed"
    resolved = "resolved"


class ReliabilityReportType(str, Enum):
    weekly = "weekly"
    monthly = "monthly"
    budget_consumption = "budget_consumption"
    service_comparison = "service_comparison"
    incident_impact = "incident_impact"
    reliability_trend = "reliability_trend"


class IncidentSLOImpactStatus(str, Enum):
    open = "open"
    resolved = "resolved"


class CommandRole(str, Enum):
    incident_commander = "incident_commander"
    deputy_commander = "deputy_commander"
    communications_lead = "communications_lead"
    technical_lead = "technical_lead"
    scribe = "scribe"
    liaison = "liaison"
    observer = "observer"


class CommandAssignmentStatus(str, Enum):
    active = "active"
    released = "released"
    transferred = "transferred"


class TimelineEventType(str, Enum):
    incident_created = "incident_created"
    status_changed = "status_changed"
    severity_changed = "severity_changed"
    assignment_changed = "assignment_changed"
    note = "note"
    comment = "comment"
    decision = "decision"
    role_change = "role_change"
    escalation = "escalation"
    communication = "communication"
    external_update = "external_update"
    handover = "handover"
    postmortem = "postmortem"
    link = "link"
    evidence = "evidence"
    investigation = "investigation"
    rca = "rca"
    remediation = "remediation"
    execution = "execution"
    recovery = "recovery"
    system = "system"


class TimelineVisibility(str, Enum):
    internal = "internal"
    responders = "responders"
    stakeholders = "stakeholders"
    public = "public"


class TimelineSource(str, Enum):
    human = "human"
    system = "system"
    ai = "ai"
    integration = "integration"


class CommentAuthorType(str, Enum):
    human = "human"
    ai = "ai"
    system = "system"


class EscalationMatchMode(str, Enum):
    all = "all"
    any = "any"


class EscalationTrigger(str, Enum):
    manual = "manual"
    severity = "severity"
    unassigned = "unassigned"
    no_acknowledgement = "no_acknowledgement"
    unresolved_time = "unresolved_time"
    slo_risk = "slo_risk"
    repeated_failures = "repeated_failures"
    failed_remediation = "failed_remediation"


class EscalationStatus(str, Enum):
    open = "open"
    acknowledged = "acknowledged"
    resolved = "resolved"
    exhausted = "exhausted"
    cancelled = "cancelled"


class EscalationLevelStatus(str, Enum):
    pending = "pending"
    notified = "notified"
    acknowledged = "acknowledged"
    timed_out = "timed_out"
    skipped = "skipped"


class CommunicationStatus(str, Enum):
    draft = "draft"
    pending_approval = "pending_approval"
    approved = "approved"
    rejected = "rejected"
    sent = "sent"
    cancelled = "cancelled"


class CommunicationChannel(str, Enum):
    email = "email"
    status_page = "status_page"
    slack = "slack"
    sms = "sms"
    webhook = "webhook"
    internal = "internal"


class CommunicationCategory(str, Enum):
    initial_notice = "initial_notice"
    status_update = "status_update"
    stakeholder_update = "stakeholder_update"
    technical_update = "technical_update"
    resolution = "resolution"
    post_incident = "post_incident"


class CommunicationDeliveryStatus(str, Enum):
    not_sent = "not_sent"
    recorded = "recorded"


class DecisionStatus(str, Enum):
    proposed = "proposed"
    accepted = "accepted"
    rejected = "rejected"
    superseded = "superseded"


class HandoverStatus(str, Enum):
    pending = "pending"
    accepted = "accepted"
    rejected = "rejected"
    cancelled = "cancelled"


class PostmortemStatus(str, Enum):
    draft = "draft"
    in_review = "in_review"
    approved = "approved"
    published = "published"


class ActionItemStatus(str, Enum):
    open = "open"
    in_progress = "in_progress"
    completed = "completed"
    cancelled = "cancelled"


class ActionItemPriority(str, Enum):
    low = "low"
    medium = "medium"
    high = "high"
    critical = "critical"


class RecoveryPattern(str, Enum):
    backup_restore = "backup_restore"
    pilot_light = "pilot_light"
    warm_standby = "warm_standby"
    hot_standby = "hot_standby"
    active_active = "active_active"


class ReliabilityFindingCategory(str, Enum):
    availability = "availability"
    dependency = "dependency"
    backup = "backup"
    recovery = "recovery"
    dr = "dr"
    observability = "observability"
    runtime_resilience = "runtime_resilience"


class ReliabilityFindingType(str, Enum):
    single_point_of_failure = "single_point_of_failure"
    unreplicated_data_store = "unreplicated_data_store"
    shared_dependency = "shared_dependency"
    failure_domain_concentration = "failure_domain_concentration"
    dependency_cycle = "dependency_cycle"
    evidence_gap = "evidence_gap"
    unmonitored_service = "unmonitored_service"
    backup_coverage_gap = "backup_coverage_gap"
    backup_failed = "backup_failed"
    backup_missed = "backup_missed"
    backup_verification_failed = "backup_verification_failed"
    verification_overdue = "verification_overdue"
    rpo_exceeded = "rpo_exceeded"
    dr_plan_missing = "dr_plan_missing"
    dr_plan_review_overdue = "dr_plan_review_overdue"
    dr_plan_rto_rpo_mismatch = "dr_plan_rto_rpo_mismatch"
    drill_overdue = "drill_overdue"
    drill_failed = "drill_failed"
    drill_objective_missed = "drill_objective_missed"
    restore_validation_missing = "restore_validation_missing"
    restore_validation_failed = "restore_validation_failed"
    recovery_step_failed = "recovery_step_failed"
    rpo_exceeds_rto = "rpo_exceeds_rto"
    resilience_control_gap = "resilience_control_gap"
    resilience_control_unknown = "resilience_control_unknown"
    resilience_experiment_failed = "resilience_experiment_failed"
    resilience_experiment_aborted = "resilience_experiment_aborted"
    rto_rpo_unmeasured = "rto_rpo_unmeasured"
    rto_rpo_objective_missed = "rto_rpo_objective_missed"
    recurring_recovery_failure = "recurring_recovery_failure"


class ReliabilityFindingSeverity(str, Enum):
    critical = "critical"
    high = "high"
    medium = "medium"
    low = "low"
    info = "info"


class ReliabilityFindingStatus(str, Enum):
    open = "open"
    acknowledged = "acknowledged"
    resolved = "resolved"
    risk_accepted = "risk_accepted"


class ReliabilityFindingTargetType(str, Enum):
    service = "service"
    resource = "resource"
    dependency = "dependency"
    failure_domain = "failure_domain"
    backup_policy = "backup_policy"
    backup_run = "backup_run"
    dr_plan = "dr_plan"
    recovery_plan = "recovery_plan"
    recovery_execution = "recovery_execution"
    resilience_experiment = "resilience_experiment"
    organization = "organization"


class ReliabilityFindingSourceType(str, Enum):
    analysis = "analysis"
    backup = "backup"
    drill = "drill"
    recovery = "recovery"
    scheduler = "scheduler"
    manual = "manual"
    experiment = "experiment"
    control = "control"
    objective = "objective"


class ReliabilityAnalysisType(str, Enum):
    dependency_graph = "dependency_graph"
    spof = "spof"
    blast_radius = "blast_radius"
    cascade = "cascade"
    failure_domain = "failure_domain"
    posture = "posture"
    score = "score"


class ReliabilityAnalysisStatus(str, Enum):
    queued = "queued"
    running = "running"
    completed = "completed"
    failed = "failed"


class ResilienceGrade(str, Enum):
    a = "a"
    b = "b"
    c = "c"
    d = "d"
    f = "f"


class ResilienceConfidence(str, Enum):
    normal = "normal"
    low = "low"


class DRPlanStatus(str, Enum):
    draft = "draft"
    in_review = "in_review"
    approved = "approved"
    retired = "retired"


class DrillType(str, Enum):
    tabletop = "tabletop"
    failover_simulation = "failover_simulation"
    restore_verification = "restore_verification"
    backup_verification = "backup_verification"


class DrillStatus(str, Enum):
    scheduled = "scheduled"
    in_progress = "in_progress"
    passed = "passed"
    failed = "failed"
    inconclusive = "inconclusive"
    cancelled = "cancelled"


class BackupTargetType(str, Enum):
    database = "database"
    storage = "storage"
    vm = "vm"
    config = "config"
    secret_store = "secret_store"
    service_state = "service_state"
    other = "other"


class BackupType(str, Enum):
    full = "full"
    incremental = "incremental"
    differential = "differential"


class BackupPolicyStatus(str, Enum):
    active = "active"
    paused = "paused"
    retired = "retired"


class BackupRunStatus(str, Enum):
    scheduled = "scheduled"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    missed = "missed"
    expired = "expired"
    cancelled = "cancelled"


class BackupRunTrigger(str, Enum):
    schedule = "schedule"
    manual = "manual"
    connector_sync = "connector_sync"


class BackupVerificationState(str, Enum):
    not_required = "not_required"
    pending = "pending"
    passed = "passed"
    failed = "failed"
    inconclusive = "inconclusive"


class BackupVerificationType(str, Enum):
    checksum = "checksum"
    encryption_attestation = "encryption_attestation"
    metadata_check = "metadata_check"
    restore_sample = "restore_sample"


class BackupVerificationMethod(str, Enum):
    manual_attestation = "manual_attestation"
    connector_check = "connector_check"
    restore_test = "restore_test"


class BackupVerificationVerdict(str, Enum):
    passed = "passed"
    failed = "failed"
    inconclusive = "inconclusive"


class RestoreValidationStatus(str, Enum):
    queued = "queued"
    running = "running"
    passed = "passed"
    failed = "failed"
    inconclusive = "inconclusive"
    aborted = "aborted"


class RecoveryPlanStatus(str, Enum):
    draft = "draft"
    approved = "approved"
    retired = "retired"


class RecoveryStepType(str, Enum):
    manual_action = "manual_action"
    verification = "verification"
    communication = "communication"
    approval_gate = "approval_gate"
    wait_condition = "wait_condition"
    remediation_reference = "remediation_reference"
    evidence_capture = "evidence_capture"


class RecoveryExecutionMode(str, Enum):
    guided_manual = "guided_manual"
    simulated_drill = "simulated_drill"


class RecoveryExecutionStatus(str, Enum):
    planned = "planned"
    awaiting_approval = "awaiting_approval"
    in_progress = "in_progress"
    paused = "paused"
    completed = "completed"
    failed = "failed"
    aborted = "aborted"


class RecoveryStepStatus(str, Enum):
    pending = "pending"
    blocked = "blocked"
    ready = "ready"
    in_progress = "in_progress"
    completed = "completed"
    skipped = "skipped"
    failed = "failed"


class RecoveryStepOutcome(str, Enum):
    success = "success"
    failure = "failure"
    skipped = "skipped"


class ResilienceControlType(str, Enum):
    timeout = "timeout"
    retry_policy = "retry_policy"
    exponential_backoff_jitter = "exponential_backoff_jitter"
    circuit_breaker = "circuit_breaker"
    bulkhead = "bulkhead"
    rate_limit = "rate_limit"
    load_shedding = "load_shedding"
    graceful_degradation = "graceful_degradation"
    failover_coordination = "failover_coordination"


class ResilienceControlStatus(str, Enum):
    unknown = "unknown"
    gap = "gap"
    compliant = "compliant"
    not_applicable = "not_applicable"


class ControlObservationSource(str, Enum):
    manual_attestation = "manual_attestation"
    connector_evidence = "connector_evidence"
    telemetry_evidence = "telemetry_evidence"
    unknown = "unknown"


class ResilienceExperimentType(str, Enum):
    dependency_outage = "dependency_outage"
    service_unavailability = "service_unavailability"
    latency_injection = "latency_injection"
    network_partition = "network_partition"
    database_failover_simulation = "database_failover_simulation"


class ExperimentApprovalPolicy(str, Enum):
    operate_sufficient_simulation = "operate_sufficient_simulation"
    approve_required = "approve_required"


class ExperimentStatus(str, Enum):
    draft = "draft"
    awaiting_approval = "awaiting_approval"
    approved = "approved"
    running = "running"
    completed = "completed"
    failed = "failed"
    aborted = "aborted"


class InsightType(str, Enum):
    explain_propagation = "explain_propagation"
    identify_weak_dependencies = "identify_weak_dependencies"
    predict_reliability_risk = "predict_reliability_risk"
    recommend_recovery_plan = "recommend_recovery_plan"
    recommend_runtime_controls = "recommend_runtime_controls"
    summarize_test_results = "summarize_test_results"
    recurring_recovery_failures = "recurring_recovery_failures"
    summarize_posture = "summarize_posture"


class InsightStatus(str, Enum):
    queued = "queued"
    completed = "completed"
    failed = "failed"
