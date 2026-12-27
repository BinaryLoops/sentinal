export type ServiceEnvironment = 'production' | 'staging' | 'development' | 'demo';
export type ServiceTier = 'critical' | 'high' | 'standard';
export type SimulationProfile = 'stable' | 'degraded' | 'flapping' | 'outage' | 'random';
export type ServiceStatus = 'unknown' | 'healthy' | 'degraded' | 'down';
export type AlertSeverity = 'critical' | 'high' | 'medium' | 'low';
export type AlertStatus = 'open' | 'acknowledged' | 'resolved';
export type AlertSource = 'monitoring_simulator' | 'telemetry' | 'alertmanager' | 'manual';
export type AlertRule =
  | 'service_down'
  | 'service_degraded'
  | 'host_down'
  | 'high_cpu'
  | 'high_memory'
  | 'high_disk'
  | 'target_down'
  | 'prometheus_rule'
  | 'manual'
  | 'anomaly'
  | 'forecast'
  | 'missing_telemetry'
  | 'dependency';
export type MonitoringSource = 'http_probe' | 'prometheus' | 'simulated' | 'none';
export type TargetKind = 'host' | 'container';
export type TargetStatus = 'healthy' | 'degraded' | 'down' | 'unknown';
export type IncidentStatus =
  | 'open'
  | 'investigating'
  | 'identified'
  | 'monitoring'
  | 'resolved'
  | 'closed';
export type IncidentEventType =
  | 'created'
  | 'status_changed'
  | 'note_added'
  | 'investigation_requested'
  | 'alert_linked'
  | 'alert_auto_resolved'
  | 'details_updated'
  | 'investigation_completed'
  | 'alert_correlated'
  | 'root_cause_suggested'
  | 'remediation_planned'
  | 'remediation_approved'
  | 'remediation_rejected'
  | 'remediation_cancelled'
  | 'remediation_executed'
  | 'execution_started'
  | 'execution_succeeded'
  | 'execution_failed'
  | 'remediation_verification_failed'
  | 'remediation_rolled_back'
  | 'remediation_escalated';
export type InvestigationStatus =
  | 'not_started'
  | 'placeholder_requested'
  | 'completed'
  | 'fallback_completed'
  | 'failed';
export type DetectionKind = 'threshold' | 'statistical' | 'rate_of_change' | 'forecast' | 'missing_telemetry';
export type DetectionEventStatus = 'active' | 'resolved';

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface User {
  id: string;
  email: string;
  full_name: string;
  role: string;
  is_active: boolean;
  created_at: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: User;
}

export interface Service {
  id: string;
  name: string;
  description: string;
  environment: ServiceEnvironment;
  tier: ServiceTier;
  owner: string;
  endpoint_url: string | null;
  monitoring_enabled: boolean;
  monitoring_source: MonitoringSource;
  telemetry_target_id: string | null;
  telemetry_target_name: string | null;
  simulation_profile: SimulationProfile;
  status: ServiceStatus;
  last_checked_at: string | null;
  last_response_time_ms: number | null;
  last_status_message: string | null;
  created_by: string | null;
  created_at: string;
  updated_at: string;
}

export interface ServicePayload {
  name: string;
  description: string;
  environment: ServiceEnvironment;
  tier: ServiceTier;
  owner: string;
  endpoint_url: string | null;
  monitoring_enabled: boolean;
  simulation_profile: SimulationProfile;
  monitoring_source?: MonitoringSource;
  telemetry_target_id?: string | null;
}

export interface ServiceCheck {
  id: string;
  service_id: string;
  status: ServiceStatus;
  response_time_ms: number | null;
  message: string;
  source: string;
  checked_at: string;
}

export interface ServiceDetail extends Service {
  recent_checks: ServiceCheck[];
  open_alert_count: number;
  active_incident_count: number;
}

export interface ServiceCheckResult {
  check: ServiceCheck;
  status_changed: boolean;
  alerts_created: number;
  alerts_resolved: number;
  incidents_created: number;
}

export interface AlertItem {
  id: string;
  service_id: string | null;
  service_name: string | null;
  target_id: string | null;
  target_name: string | null;
  title: string;
  description: string;
  severity: AlertSeverity;
  status: AlertStatus;
  source: AlertSource;
  rule: AlertRule;
  fingerprint: string | null;
  group_key: string | null;
  occurrences: number;
  confidence: number | null;
  detection_kind: string | null;
  last_value: number | null;
  evidence: Record<string, unknown>;
  first_seen_at: string;
  last_seen_at: string;
  acknowledged_at: string | null;
  acknowledged_by: string | null;
  resolved_at: string | null;
  resolved_by: string | null;
  resolution_note: string | null;
  incident_id: string | null;
  incident_reference: string | null;
  created_at: string;
  updated_at: string;
}

export interface Incident {
  id: string;
  number: number;
  reference: string;
  title: string;
  summary: string;
  severity: AlertSeverity;
  status: IncidentStatus;
  service_id: string | null;
  service_name: string | null;
  source_alert_id: string | null;
  source_alert_title: string | null;
  assigned_to: string | null;
  assigned_to_name: string | null;
  investigation_status: InvestigationStatus;
  root_cause: string | null;
  resolution_summary: string | null;
  created_by: string | null;
  created_by_name: string | null;
  created_at: string;
  updated_at: string;
  acknowledged_at: string | null;
  resolved_at: string | null;
  closed_at: string | null;
}

export interface IncidentEvent {
  id: string;
  incident_id: string;
  event_type: IncidentEventType;
  message: string;
  from_status: IncidentStatus | null;
  to_status: IncidentStatus | null;
  actor_id: string | null;
  actor_name: string;
  event_metadata: Record<string, unknown>;
  created_at: string;
}

export interface IncidentDetail extends Incident {
  events: IncidentEvent[];
  allowed_next_statuses: IncidentStatus[];
}

export interface IncidentPayload {
  title: string;
  summary: string;
  severity: AlertSeverity;
  service_id: string | null;
  assigned_to?: string | null;
}

export interface EvidenceItem {
  id: string;
  type: string;
  source: string;
  summary: string;
  observed_at: string | null;
  value: number | null;
  details: Record<string, unknown>;
}

export interface RootCauseCandidate {
  id: string;
  hypothesis: string;
  category: string;
  confidence: number;
  rationale: string;
  supporting_evidence: EvidenceItem[];
  contradicting_evidence: EvidenceItem[];
  affected_components: string[];
  missing_information: string[];
}

export interface CorrelationFactor {
  name: string;
  score: number;
  weight: number;
  contribution: number;
  detail: string;
}

export interface CorrelationResult {
  score: number;
  confidence: number;
  eligible: boolean;
  structural: boolean;
  summary: string;
  factors: CorrelationFactor[];
}

export interface CorrelationEdge {
  from: string;
  to: string;
  correlation: CorrelationResult;
}

export interface CorrelationAlert {
  alert_id: string;
  title: string | null;
  rule: AlertRule | null;
  severity: AlertSeverity | null;
  status: AlertStatus | null;
  role: string;
  correlation_score: number | null;
  correlation_reasons: Array<{ detail?: string; name?: string; contribution?: number }>;
  linked_at: string;
}

export interface CorrelationSummary {
  alert_count: number;
  service_count: number | null;
  score: number | null;
  confidence: number | null;
  summary: string;
  edges: CorrelationEdge[];
  alerts: CorrelationAlert[];
  updated_at: string | null;
}

export interface InvestigationHypothesis {
  id: string;
  statement: string;
  category: string;
  confidence: number;
  rationale: string;
  supporting_evidence_ids: string[];
  contradicting_evidence_ids: string[];
}

export interface InvestigationRecommendation {
  action: string;
  rationale: string;
  risk: string;
}

export interface Investigation {
  id: string;
  incident_id: string;
  trigger: string;
  status: InvestigationStatus;
  provider: string;
  model: string | null;
  llm_used: boolean;
  summary: string;
  likely_root_cause: string | null;
  confidence: number | null;
  hypotheses: InvestigationHypothesis[];
  evidence: EvidenceItem[];
  recommendations: InvestigationRecommendation[];
  missing_information: string[];
  limitations: string[];
  duration_ms: number;
  created_by: string | null;
  created_at: string;
}

export interface IncidentIntelligence {
  incident_id: string;
  incident_reference: string;
  incident_status: IncidentStatus;
  investigation_status: InvestigationStatus;
  generated_at: string;
  confidence: number | null;
  correlation: CorrelationSummary;
  root_causes: RootCauseCandidate[];
  evidence: EvidenceItem[];
  missing_information: string[];
  affected_components: string[];
  affected_services: string[];
  affected_targets: string[];
  latest_investigation: Investigation | null;
  investigation_count: number;
}

export interface DetectionEvent {
  id: string;
  service_id: string | null;
  service_name: string | null;
  target_id: string | null;
  target_name: string | null;
  metric: string;
  kind: DetectionKind;
  status: DetectionEventStatus;
  severity: AlertSeverity;
  title: string;
  message: string;
  value: number | null;
  baseline: number | null;
  score: number;
  fingerprint: string;
  evidence: Record<string, unknown>;
  detected_at: string;
  last_seen_at: string;
  resolved_at: string | null;
  alert_id: string | null;
}

export interface DetectionRunResult {
  evaluated_targets: number;
  metrics_analyzed: number;
  findings: number;
  created: number;
  updated: number;
  resolved: number;
  alerts_created: number;
  alerts_updated: number;
  alerts_resolved: number;
  enabled: boolean;
}

export interface DetectionConfigUpdate {
  enabled?: boolean;
  ewma_alpha?: number;
  anomaly_sigma?: number;
  min_baseline_samples?: number;
  rate_of_change_percent_per_minute?: number;
  forecast_horizon_minutes?: number;
  missing_telemetry_cycles?: number;
  correlation_min_score?: number;
  auto_correlate?: boolean;
  cpu_threshold?: number;
  memory_threshold?: number;
  disk_threshold?: number;
}

export interface DetectionConfigRead {
  service_id: string;
  overrides: Record<string, unknown>;
  effective: Record<string, unknown>;
}

export interface ServiceDependency {
  id: string;
  service_id: string;
  service_name: string;
  depends_on_service_id: string;
  depends_on_name: string;
  depends_on_status: ServiceStatus;
  description: string;
  created_at: string;
}

export interface TopologyNode {
  id: string;
  name: string;
  status: ServiceStatus;
  tier: ServiceTier;
}

export interface TopologyEdge {
  service_id: string;
  depends_on_service_id: string;
  description: string;
}

export interface Topology {
  nodes: TopologyNode[];
  edges: TopologyEdge[];
}

export interface AlertGroupMember {
  alert_id: string;
  title: string | null;
  rule: AlertRule | null;
  severity: AlertSeverity | null;
  service_id: string | null;
  service_name: string | null;
  target_id: string | null;
  instance: string | null;
  metric: string | null;
  status: AlertStatus | null;
  first_seen_at: string;
  last_seen_at: string;
}

export interface AlertGroup {
  alert_ids: string[];
  confidence: number;
  score: number;
  summary: string;
  edges: CorrelationEdge[];
  members: AlertGroupMember[];
}

export interface SweepResult {
  executed_at: string;
  simulated: boolean;
  skipped: boolean;
  reason: string | null;
  services_checked: number;
  status_changes: number;
  alerts_created: number;
  alerts_resolved: number;
  incidents_created: number;
}

export interface MonitoringStatus {
  simulated: boolean;
  source: string;
  simulator_enabled: boolean;
  interval_seconds: number;
  background_loop_running: boolean;
  last_sweep_at: string | null;
  last_sweep_summary: SweepResult | null;
  notice: string;
}

export interface MonitoringSettings {
  enabled: boolean;
  interval_seconds: number;
  last_sweep_at: string | null;
  last_sweep_summary: SweepResult | null;
  updated_at: string;
}

export interface ServiceCounts {
  total: number;
  monitored: number;
  by_status: Record<ServiceStatus, number>;
}

export interface AlertCounts {
  open: number;
  acknowledged: number;
  resolved: number;
  by_severity: Record<AlertSeverity, number>;
  open_by_severity: Record<AlertSeverity, number>;
}

export interface IncidentCounts {
  active: number;
  by_status: Record<IncidentStatus, number>;
  active_by_severity: Record<AlertSeverity, number>;
}

export interface ActivityBucket {
  bucket_start: string;
  alerts_created: number;
  incidents_created: number;
}

export interface MonitoringSummary {
  source: string;
  simulated: boolean;
  simulator_enabled: boolean;
  interval_seconds: number;
  last_sweep_at: string | null;
  prometheus_configured: boolean;
  telemetry_enabled: boolean;
  telemetry_interval_seconds: number;
  last_collection_at: string | null;
}

export interface DashboardSummary {
  generated_at: string;
  window_hours: number;
  services: ServiceCounts;
  alerts: AlertCounts;
  incidents: IncidentCounts;
  activity: ActivityBucket[];
  recent_alerts: AlertItem[];
  recent_incidents: Incident[];
  monitoring: MonitoringSummary;
}

export interface MonitoringSourceInfo {
  key: string;
  name: string;
  kind: string;
  status: string;
  detail: string;
  simulated: boolean;
  interval_seconds: number | null;
  last_sweep_at: string | null;
}

export interface EnvironmentGroup {
  environment: string;
  total_services: number;
  healthy: number;
  degraded: number;
  down: number;
  unknown: number;
}

export interface InfrastructureOverview {
  generated_at: string;
  simulated: boolean;
  sources: MonitoringSourceInfo[];
  environments: EnvironmentGroup[];
}

export interface HealthResponse {
  status: string;
  service: string;
  version: string;
  environment: string;
  timestamp: string;
}

export interface InfraTarget {
  id: string;
  name: string;
  kind: TargetKind;
  environment: ServiceEnvironment;
  description: string;
  owner: string;
  job: string;
  instance: string;
  container_name: string | null;
  enabled: boolean;
  status: TargetStatus;
  last_collected_at: string | null;
  last_status_message: string | null;
  latest_metrics: Record<string, number>;
  created_at: string;
  updated_at: string;
}

export interface InfraTargetPayload {
  name: string;
  kind: TargetKind;
  environment: ServiceEnvironment;
  description: string;
  owner: string;
  job: string;
  instance: string;
  container_name: string | null;
  enabled: boolean;
}

export interface MetricPoint {
  ts: string;
  value: number;
}

export interface MetricSeries {
  target_id: string;
  metric: string;
  label: string;
  unit: string;
  points: MetricPoint[];
  minutes: number;
}

export interface TelemetryThresholds {
  cpu_degraded_percent: number;
  memory_degraded_percent: number;
  disk_degraded_percent: number;
  container_cpu_degraded_percent: number;
  service_probe_slow_ms: number;
}

export interface TelemetrySettings {
  enabled: boolean;
  interval_seconds: number;
  last_collection_at: string | null;
  last_collection_summary: CollectionResult | null;
  updated_at: string;
  min_interval_seconds: number;
  max_interval_seconds: number;
}

export interface TelemetryStatus {
  prometheus_configured: boolean;
  prometheus_reachable: boolean | null;
  prometheus_url: string;
  prometheus_error: string | null;
  collector_running: boolean;
  enabled: boolean;
  interval_seconds: number;
  last_collection_at: string | null;
  last_collection_summary: CollectionResult | null;
  thresholds: TelemetryThresholds;
  checked_at: string;
}

export interface CollectionResult {
  collected_at: string;
  prometheus_reachable: boolean | null;
  skipped: boolean;
  reason: string | null;
  targets_checked: number;
  targets_unreachable: number;
  samples_written: number;
  services_checked: number;
  status_changes: number;
  alerts_created: number;
  alerts_resolved: number;
  incidents_created: number;
  errors: string[];
  duration_ms: number;
}

export interface TargetStatusCounts {
  total: number;
  enabled: number;
  healthy: number;
  degraded: number;
  down: number;
  unknown: number;
}

export interface NetworkRates {
  receive_bps: number | null;
  transmit_bps: number | null;
}

export interface TelemetryOverview {
  generated_at: string;
  prometheus_configured: boolean;
  prometheus_reachable: boolean | null;
  prometheus_error: string | null;
  collector_running: boolean;
  enabled: boolean;
  interval_seconds: number;
  last_collection_at: string | null;
  last_collection_summary: CollectionResult | null;
  targets: TargetStatusCounts;
  averages: Record<string, number | null>;
  network: NetworkRates;
  firing_alerts: number;
}

export type RemediationPlanStatus =
  | 'pending_approval'
  | 'approved'
  | 'rejected'
  | 'expired'
  | 'cancelled'
  | 'superseded'
  | 'executing'
  | 'executed'
  | 'failed'
  | 'blocked';

export type RemediationRiskLevel = 'low' | 'medium' | 'high' | 'critical';

export type RemediationPlanSource = 'deterministic' | 'ai';

export type RemediationActionType =
  | 'restart_service'
  | 'restart_container'
  | 'scale_service'
  | 'clear_temp_cache'
  | 'rotate_service'
  | 'restore_config'
  | 'apply_config_change';

export type RemediationApprovalStatus =
  | 'pending'
  | 'approved'
  | 'rejected'
  | 'expired'
  | 'cancelled'
  | 'superseded';

export interface RemediationRiskFactor {
  factor: string;
  points: number;
  explanation: string;
}

export interface RemediationActionRisk {
  sequence: number | null;
  action_type: string;
  target_name?: string;
  score: number;
  level: RemediationRiskLevel;
  factors: RemediationRiskFactor[];
}

export interface RemediationRiskExplanation {
  score: number;
  level: RemediationRiskLevel;
  summary?: string;
  bands?: Record<string, string>;
  factors?: RemediationRiskFactor[];
  plan_factors?: RemediationRiskFactor[];
  actions?: RemediationActionRisk[];
}

export interface RemediationPolicyReason {
  code: string;
  rule: string;
  outcome: 'allow' | 'require_approval' | 'deny';
  message: string;
  policy_id: string | null;
  policy_name: string | null;
}

export interface RemediationPolicyCheck {
  policy_id: string;
  policy_name: string;
  rule: string;
  outcome: 'allow' | 'require_approval' | 'deny';
  message: string;
}

export interface RemediationPolicyDecision {
  decision: 'allow' | 'require_approval' | 'deny';
  approval_required: boolean;
  policy_id: string | null;
  policy_name: string | null;
  approver_roles: string[];
  allow_self_approval: boolean;
  reasons: RemediationPolicyReason[];
  checks: RemediationPolicyCheck[];
  evaluated_at: string;
  risk_level: RemediationRiskLevel;
  risk_score: number;
}

export interface RemediationAction {
  id: string;
  plan_id: string;
  sequence: number;
  action_type: RemediationActionType;
  target_kind: string;
  target_id: string | null;
  target_name: string;
  target_environment: string | null;
  target_tier: string | null;
  parameters: Record<string, unknown>;
  description: string;
  rationale: string;
  reversible: boolean;
  data_loss_potential: string;
  availability_impact: string;
  maintenance_required: boolean;
  estimated_duration_seconds: number;
  required_permissions: string[];
  dependencies: Record<string, unknown>[];
  risk_level: RemediationRiskLevel;
  risk_score: number;
  risk_explanation: RemediationRiskExplanation;
  validation_status: string;
  validation_errors: Record<string, unknown>[];
  status: 'proposed' | 'executed' | 'failed' | 'skipped';
  result: Record<string, unknown> | null;
  executed_at: string | null;
}

export interface RemediationApproval {
  id: string;
  plan_id: string;
  status: RemediationApprovalStatus;
  requested_by: string | null;
  requested_by_email: string;
  requested_at: string;
  approver_id: string | null;
  approver_email: string | null;
  decided_at: string | null;
  expires_at: string;
  decision_note: string | null;
  requested_action: Record<string, unknown>;
  risk_explanation: RemediationRiskExplanation;
  expected_impact: Record<string, unknown>;
  rollback_plan: Record<string, unknown>;
  audit_ref: string;
}

export interface RemediationExecution {
  id: string;
  plan_id: string;
  action_id: string | null;
  adapter: string;
  simulated: boolean;
  status: 'succeeded' | 'failed';
  output: Record<string, unknown>;
  error_message: string | null;
  started_at: string;
  finished_at: string | null;
  executed_by: string | null;
}

export interface RemediationTargetResource {
  kind: string;
  id: string;
  name: string;
  environment: string | null;
  tier: string | null;
}

export interface RemediationEvidenceRef {
  type: string;
  id: string;
  source?: string;
  summary?: string;
  title?: string;
  snippet?: string;
  observed_at?: string | null;
  score?: number | null;
}

export interface RemediationPlan {
  id: string;
  reference: string;
  number: number;
  incident_id: string;
  investigation_id: string | null;
  policy_id: string | null;
  title: string;
  summary: string;
  root_cause_hypothesis: string | null;
  hypothesis_category: string | null;
  hypothesis_confidence: number | null;
  source: RemediationPlanSource;
  status: RemediationPlanStatus;
  risk_level: RemediationRiskLevel;
  risk_score: number;
  risk_explanation: RemediationRiskExplanation;
  diagnosis_confidence: number | null;
  target_resources: RemediationTargetResource[];
  preconditions: { key?: string; description?: string; verified?: boolean }[];
  expected_outcomes: string[];
  required_permissions: string[];
  dependencies: Record<string, unknown>[];
  rollback_strategy: { fully_reversible?: boolean; steps?: Record<string, unknown>[]; notes?: string };
  verification_strategy: Record<string, unknown>[];
  evidence_refs: RemediationEvidenceRef[];
  policy_decision: RemediationPolicyDecision;
  validation_errors: Record<string, unknown>[];
  incident_status_at_plan: string;
  expires_at: string;
  ai_proposal: Record<string, unknown> | null;
  created_by: string | null;
  approved_by: string | null;
  approved_at: string | null;
  rejected_by: string | null;
  rejected_at: string | null;
  decision_note: string | null;
  executing_started_at: string | null;
  executed_at: string | null;
  created_at: string;
  updated_at: string;
  actions: RemediationAction[];
  approval: RemediationApproval | null;
  executions: RemediationExecution[];
}

export interface RemediationPolicy {
  id: string;
  name: string;
  description: string;
  enabled: boolean;
  priority: number;
  permitted_actions: string[];
  restricted_resources: string[];
  allowed_environments: string[];
  max_risk_level: RemediationRiskLevel;
  approval_risk_threshold: RemediationRiskLevel;
  approver_roles: string[];
  requester_roles: string[];
  allow_self_approval: boolean;
  max_operations_per_incident: number;
  max_operations_per_hour: number;
  maintenance_risk_level: RemediationRiskLevel;
  maintenance_windows: { days?: number[]; start?: string; end?: string }[];
  action_expiration_minutes: number;
  max_scale_replicas: number;
  is_default: boolean;
  created_by: string | null;
  updated_by: string | null;
  created_at: string;
  updated_at: string;
}

export interface RemediationAuditEntry {
  id: string;
  actor_id: string | null;
  actor_email: string;
  action: string;
  entity_type: string;
  entity_id: string | null;
  plan_id: string | null;
  incident_id: string | null;
  details: Record<string, unknown>;
  created_at: string;
}

export interface RemediationActionCatalogItem {
  action_type: RemediationActionType;
  display_name: string;
  description: string;
  target_kinds: string[];
  parameters: Record<string, { kind: string; required: boolean; default: unknown; choices?: string[]; description?: string }>;
  reversible: boolean;
  data_loss_potential: string;
  availability_impact: string;
  maintenance_required: boolean;
  estimated_duration_seconds: number;
  required_permissions: string[];
}

export type ExecutionRunStatus =
  | 'pending'
  | 'validating'
  | 'authorized'
  | 'executing'
  | 'verifying'
  | 'succeeded'
  | 'failed'
  | 'rolled_back'
  | 'cancelled'
  | 'timed_out'
  | 'rolling_back';

export type ExecutionStepStatus = 'pending' | 'executing' | 'succeeded' | 'failed' | 'timed_out' | 'skipped' | 'rolled_back';

export type RollbackStatus = 'not_available' | 'available' | 'running' | 'completed' | 'failed';

export type VerificationStatus = 'pending' | 'passed' | 'failed' | 'regressed' | 'inconclusive';

export type InfrastructureAdapterType = 'http_service' | 'docker_engine';

export interface InfrastructureBinding {
  id: string;
  name: string;
  adapter_type: InfrastructureAdapterType;
  target_kind: 'service' | 'container';
  service_id: string | null;
  target_id: string | null;
  resource_ref: string | null;
  endpoint_url: string;
  health_path: string;
  state_path: string;
  allowed_operations: string[];
  token_env: string | null;
  enabled: boolean;
  created_by: string | null;
  updated_by: string | null;
  created_at: string;
  updated_at: string;
}

export interface InfrastructureBindingPayload {
  name?: string;
  adapter_type?: InfrastructureAdapterType;
  target_kind?: 'service' | 'container';
  service_id?: string | null;
  target_id?: string | null;
  resource_ref?: string | null;
  endpoint_url?: string;
  health_path?: string;
  state_path?: string;
  allowed_operations?: string[];
  token_env?: string | null;
  enabled?: boolean;
}

export interface ExecutionStep {
  id: string;
  run_id: string;
  sequence: number;
  action_id: string | null;
  action_type: string;
  adapter: string;
  operation: string;
  target: Record<string, unknown>;
  parameters: Record<string, unknown>;
  binding_id: string | null;
  status: ExecutionStepStatus;
  attempts: number;
  idempotency_key: string;
  timeout_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  result: Record<string, unknown> | null;
  error_message: string | null;
  rollback_operation: string | null;
  rollback_parameters: Record<string, unknown> | null;
  rollback_available: boolean;
  rollback_reason: string | null;
  rollback_status: string;
  rollback_idempotency_key: string | null;
  rollback_attempts: number;
  rollback_result: Record<string, unknown> | null;
  rollback_finished_at: string | null;
}

export interface ExecutionLogEntry {
  id: string;
  run_id: string;
  level: string;
  stage: string;
  message: string;
  details: Record<string, unknown>;
  created_at: string;
}

export interface VerificationCriterion {
  name: string;
  description: string;
  passed: boolean;
  detail: string;
}

export interface ExecutionVerification {
  id: string;
  run_id: string;
  status: VerificationStatus;
  criteria: VerificationCriterion[];
  pre_state: Record<string, unknown>;
  post_state: Record<string, unknown>;
  telemetry: Record<string, unknown>;
  alerts: Record<string, unknown>;
  availability: Record<string, unknown>;
  outcome_confirmed: boolean;
  regression_detected: boolean;
  evidence: Record<string, unknown>;
  summary: string;
  duration_ms: number | null;
  created_at: string;
  updated_at: string;
}

export interface RollbackContractStep {
  sequence: number;
  action_type: string;
  target: Record<string, unknown>;
  rollback_operation: string | null;
  rollback_available: boolean;
  rollback_parameters: Record<string, unknown> | null;
  parameters_source: string | null;
  reason: string;
  idempotency_key: string | null;
}

export interface RollbackContract {
  contract_version: number;
  defined_before_execution: boolean;
  defined_at: string;
  materialized?: boolean;
  materialized_at?: string;
  steps: RollbackContractStep[];
  available_steps: number;
}

export interface ExecutionRun {
  id: string;
  number: number;
  reference: string;
  plan_id: string;
  plan_reference: string | null;
  incident_id: string;
  idempotency_key: string | null;
  requested_by: string | null;
  requested_by_email: string;
  status: ExecutionRunStatus;
  stage_message: string;
  timeout_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  lease_owner: string | null;
  lease_expires_at: string | null;
  cancel_requested: boolean;
  recovery_verified: boolean;
  authorization: Record<string, unknown>;
  validation: Record<string, unknown>;
  pre_state: Record<string, unknown> | null;
  post_state: Record<string, unknown> | null;
  verification_result: Record<string, unknown> | null;
  rollback_contract: RollbackContract;
  rollback_status: RollbackStatus;
  rollback_result: Record<string, unknown> | null;
  rollback_requested_by_email: string | null;
  rollback_started_at: string | null;
  rollback_finished_at: string | null;
  plan_digest: string | null;
  error_message: string | null;
  steps: ExecutionStep[];
  logs: ExecutionLogEntry[];
  verification: ExecutionVerification | null;
  created_at: string;
  updated_at: string;
}

// ---------------------------------------------------------------------------
// Milestone 7: autonomous operations orchestrator
// ---------------------------------------------------------------------------

export type WorkflowState =
  | 'detected'
  | 'triaging'
  | 'investigating'
  | 'root_cause_identified'
  | 'planning'
  | 'awaiting_approval'
  | 'approved'
  | 'executing'
  | 'verifying'
  | 'resolved'
  | 'closed'
  | 'failed'
  | 'escalated'
  | 'cancelled';

export type WorkflowRunStatus = 'active' | 'completed' | 'failed' | 'escalated' | 'cancelled';

export interface AutonomyLevelOption {
  level: number;
  label: string;
  description: string;
}

export interface OrchestrationSettings {
  enabled: boolean;
  autonomy_level: number;
  autonomy_label: string;
  autonomy_description: string;
  autonomy_levels: AutonomyLevelOption[];
  worker_interval_seconds: number;
  max_concurrent_executions: number;
  max_attempts: number;
  stage_timeout_seconds: number;
  retry_backoff_seconds: number;
  min_rca_confidence: number;
  approval_wait_minutes: number;
  lease_seconds: number;
  updated_by: string | null;
  updated_at: string | null;
}

export interface OrchestrationSettingsUpdate {
  enabled?: boolean;
  autonomy_level?: number;
  worker_interval_seconds?: number;
  max_concurrent_executions?: number;
  max_attempts?: number;
  stage_timeout_seconds?: number;
  retry_backoff_seconds?: number;
  min_rca_confidence?: number;
  approval_wait_minutes?: number;
  lease_seconds?: number;
}

export interface WorkflowDecision {
  stage?: string;
  action?: string;
  reasons?: string[];
  [key: string]: unknown;
}

export interface WorkflowTransition {
  id: string;
  sequence: number;
  from_state: WorkflowState | null;
  from_state_label?: string | null;
  to_state: WorkflowState;
  to_state_label?: string;
  action: string;
  actor_email: string;
  autonomy_level: number;
  autonomy_label?: string;
  duration_ms: number | null;
  detail: Record<string, unknown> & { reasons?: string[] };
  created_at: string;
  run_reference?: string;
  incident_id?: string;
  incident_number?: number;
  incident_title?: string;
}

export interface WorkflowDeadLetter {
  id: string;
  run_id: string;
  incident_id: string;
  state: WorkflowState;
  state_label?: string;
  reason: string;
  attempts: number;
  detail: Record<string, unknown>;
  created_at: string;
  resolved_at: string | null;
  resolved_by: string | null;
}

export interface WorkflowRun {
  id: string;
  reference: string;
  incident_id: string;
  incident_number: number | null;
  incident_title: string | null;
  incident_severity: string | null;
  incident_status: string | null;
  service_id: string | null;
  service_name: string | null;
  state: WorkflowState;
  state_label: string;
  status: WorkflowRunStatus;
  autonomy_level: number;
  autonomy_label: string;
  priority: number;
  group_key: string | null;
  trigger: string;
  investigation_id: string | null;
  plan_id: string | null;
  execution_run_id: string | null;
  attempts: number;
  max_attempts: number;
  checkpoint: Record<string, unknown>;
  decision: WorkflowDecision;
  report: Record<string, unknown> | null;
  last_error: string | null;
  dead_letter_reason: string | null;
  next_run_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
  terminal?: boolean;
  timeline?: WorkflowTransition[];
  dead_letters?: WorkflowDeadLetter[];
  plan?: {
    id: string;
    reference: string;
    status: string;
    risk_level: string;
    risk_score: number;
    expires_at: string | null;
  } | null;
  execution?: {
    id: string;
    reference: string;
    status: string;
    rollback_status: string;
  } | null;
}

export interface OrchestrationStageMetric {
  label: string;
  avg_seconds: number | null;
  avg_seconds_24h: number | null;
  samples: number;
}

export interface OrchestrationMetrics {
  generated_at: string;
  totals: {
    runs: number;
    active: number;
    completed: number;
    failed: number;
    escalated: number;
    cancelled: number;
    finished: number;
    retries: number;
    escalations: number;
    rollbacks_requested: number;
    open_dead_letters: number;
  };
  by_state: Record<string, number>;
  by_status: Record<string, number>;
  rates: {
    completion_rate: number | null;
    failure_rate: number | null;
    escalation_rate: number | null;
    automation_rate: number | null;
  };
  durations: {
    workflow_avg_seconds: number | null;
    workflow_completed: number;
    stages: Record<string, OrchestrationStageMetric>;
  };
  latencies: {
    investigation_seconds: number | null;
    planning_seconds: number | null;
    approval_wait_seconds: number | null;
    execution_seconds: number | null;
    verification_seconds: number | null;
  };
  queue: { depth: number; due_now: number; active_executions: number };
  activity: { transitions_24h: number };
  coordination: {
    active_runs: number;
    groups: Array<{ group_key: string; run_references: string[]; states: string[]; shared_root_cause: boolean }>;
    shared_root_cause_groups: number;
    queue_depth: number;
    execution_concurrency: number;
  };
  worker: Record<string, unknown>;
}

export interface OrchestrationHealth {
  status: 'healthy' | 'attention';
  worker_running: boolean;
  worker_stale: boolean;
  last_tick_at: string | null;
  tick_count: number;
  open_dead_letters: number;
  overdue_workflows: number;
  issues: string[];
  runtime?: Record<string, unknown>;
}

export interface OrchestrationOverview {
  settings: OrchestrationSettings | null;
  overview: {
    active_workflows: WorkflowRun[];
    requires_attention: WorkflowRun[];
    awaiting_approval: WorkflowRun[];
    escalated: WorkflowRun[];
    recent_activity: WorkflowTransition[];
    dead_letters: WorkflowDeadLetter[];
  };
  metrics: OrchestrationMetrics;
  health: OrchestrationHealth;
}

export type PredictiveSeverity = 'critical' | 'high' | 'medium' | 'low';

export interface PredictiveRisk {
  id: string;
  target_id: string | null;
  target_name: string | null;
  service_id: string | null;
  service_name: string | null;
  risk_type: string;
  metric: string;
  label: string;
  severity: PredictiveSeverity;
  probability: number;
  confidence: number;
  horizon_hours: number;
  predicted_value: number;
  threshold: number;
  lower_bound: number | null;
  upper_bound: number | null;
  predicted_at: string | null;
  status: string;
  method: string;
  model_version: string;
  statement: string;
  evidence: Record<string, unknown>;
  first_seen_at: string;
  last_seen_at: string;
  resolved_at: string | null;
  resolution_note: string;
  advisory: boolean;
  creates_incident: boolean;
}

export interface PredictiveAnomaly {
  id: string;
  target_id: string;
  target_name: string | null;
  verdict: string;
  score: number;
  severity: string | null;
  dominant_metric: string | null;
  suppressed: boolean;
  method: string;
  context: Record<string, unknown>;
  evaluated_at: string;
}

export interface BehaviorProfile {
  id: string;
  target_id: string;
  target_name: string | null;
  metric: string;
  sample_count: number;
  window_start: string | null;
  window_end: string | null;
  algorithm_version: string;
  profile: Record<string, unknown>;
  computed_at: string;
}

export interface ForecastPoint {
  at: string;
  value: number;
  lower: number;
  upper: number;
}

export interface ForecastResult {
  metric: string;
  label: string;
  threshold: number | null;
  latest_value: number | null;
  latest_at: string | null;
  horizon_hours: number;
  method: string | null;
  confidence: number;
  residual_std: number | null;
  points: ForecastPoint[];
  eta_minutes: number | null;
  predicted_at: string | null;
  advisory: boolean;
  profile: Record<string, unknown>;
  forecast: Record<string, unknown>;
}

export interface CapacityForecast {
  target_id: string;
  target_name: string;
  risk_type: string;
  label: string;
  metric: string;
  latest_value: number | null;
  threshold: number | null;
  eta_minutes: number | null;
  predicted_at: string | null;
  confidence: number;
  method: string | null;
  horizon_hours: number;
  points: ForecastPoint[];
  advisory: boolean;
}

export interface PredictiveModelVersion {
  id: string;
  version: string;
  status: string;
  parameters: Record<string, unknown>;
  metrics: Record<string, number>;
  dataset: Record<string, unknown>;
  notes: string;
  created_at: string;
  promoted_at: string | null;
  retired_at: string | null;
}

export interface PredictiveModel {
  id: string;
  name: string;
  kind: string;
  description: string;
  algorithm: string;
  versions: PredictiveModelVersion[];
  active_version: string | null;
}

export interface PredictiveEvaluation {
  id: string;
  model_name: string;
  model_version: string;
  dataset_name: string;
  seed: number;
  parameters: Record<string, unknown>;
  metrics: Record<string, number>;
  baseline_metrics: Record<string, number>;
  gate_results: Record<string, unknown>;
  passed_gate: boolean;
  sample_count: number;
  duration_ms: number;
  created_at: string;
}

export interface DriftSnapshot {
  id: string;
  scope: string;
  model_name: string;
  target_id: string | null;
  target_name: string | null;
  metric: string;
  psi: number;
  mean_shift_sigma: number;
  status: string;
  baseline_samples: number;
  current_samples: number;
  details: Record<string, unknown>;
  created_at: string;
}

export interface DriftSummary {
  status: string;
  counts: Record<string, number>;
  tracked_series: number;
  max_psi: number;
  latest: {
    target_id: string;
    metric: string;
    psi: number;
    mean_shift_sigma: number;
    status: string;
    created_at: string;
  }[];
}

export interface PredictiveOverview {
  generated_at: string;
  open_risks: number;
  by_severity: Record<string, number>;
  by_type: Record<string, number>;
  top_risks: {
    id: string;
    risk_type: string;
    label: string;
    severity: PredictiveSeverity;
    probability: number;
    confidence: number;
    horizon_hours: number;
    statement: string;
    target_id: string | null;
    target_name?: string | null;
    service_id: string | null;
    service_name?: string | null;
    predicted_at: string | null;
  }[];
  recent_anomalies: {
    id: string;
    target_id: string;
    target_name?: string | null;
    verdict: string;
    severity: string | null;
    score: number;
    dominant_metric: string | null;
    suppressed: boolean;
    evaluated_at: string;
  }[];
  model: { name: string; active_version: string | null; algorithm: string; metrics: Record<string, number> };
  latest_evaluation: {
    id: string;
    model_version: string;
    dataset_name: string;
    seed: number;
    passed_gate: boolean;
    created_at: string;
    metrics: Record<string, number>;
  } | null;
  drift: DriftSummary;
  coverage: { enabled_targets: number; profiled_series: number; risk_metrics: string[] };
  last_analysis_at: string | null;
  feedback: Record<string, unknown>;
  safety: { predictions_are_advisory: boolean; auto_incident_creation: boolean };
}

export interface PredictiveFeedback {
  id: string;
  subject_type: string;
  subject_id: string;
  risk_id: string | null;
  model_name: string;
  label: string;
  note: string;
  actor_email: string;
  created_at: string;
}

export interface AnalyzeResult {
  services_analyzed: number;
  profiles_updated: number;
  risks_new: number;
  risks_updated: number;
  risks_resolved: number;
  risks_open: number;
  anomalies_detected: number;
  targets_analyzed: number;
  [key: string]: unknown;
}

// ------------------------------------------------------------------ digital twin / simulation lab
export interface TwinNodeItem {
  id: string;
  type: 'service' | 'resource' | string;
  ref_id: string;
  name: string;
  kind: string;
  tier: string | null;
  criticality: number;
  health: string;
  status: string;
  environment: string;
  failure_domain: string;
  service_id: string | null;
  target_id: string | null;
  simulated: boolean;
  capacity: number | null;
  capacity_unit: string | null;
  baseline_utilization: number | null;
  current_utilization: number | null;
  attributes: Record<string, unknown>;
}

export interface TwinEdgeItem {
  source: string;
  target: string;
  dependency_type: string;
  description: string;
  simulated: boolean;
  propagation_probability: number;
}

export interface CriticalPathItem {
  weight: number;
  node_ids: string[];
  names: string[];
  hops: number;
}

export interface SharedDependencyItem {
  node_id: string;
  name: string;
  type: string;
  kind: string;
  criticality: number;
  dependent_count: number;
  dependent_services: number;
  dependents: { id: string; name: string; type: string }[];
  risk_score: number;
}

export interface FailureDomainItem {
  failure_domain: string;
  resource_count: number;
  resources: string[];
  linked_services: string[];
  single_point_of_failure: boolean;
}

export interface ServiceImpactItem {
  service_id: string;
  name: string;
  tier: string | null;
  impact_score: number;
  severity: string;
  affected_services: number;
  affected_resources: number;
  dependencies: number;
}

export interface TwinTopology {
  nodes: TwinNodeItem[];
  edges: TwinEdgeItem[];
  summary: {
    services: number;
    resources: number;
    edges: number;
    simulated_resources: number;
    failure_domains: number;
    critical_services: number;
  };
  critical_paths: CriticalPathItem[];
  shared_dependencies: SharedDependencyItem[];
  failure_domains: FailureDomainItem[];
  service_impact: ServiceImpactItem[];
  critical_services: { id: string; ref_id: string; name: string; tier: string | null; criticality: number; dependents: number }[];
  assumptions: string[];
  simulated: boolean;
}

export interface TwinResource {
  id: string;
  name: string;
  kind: string;
  environment: string;
  description: string;
  location: string;
  failure_domain: string;
  capacity: number;
  capacity_unit: string;
  baseline_utilization: number;
  current_utilization: number | null;
  criticality: string;
  health: string;
  service_id: string | null;
  target_id: string | null;
  is_simulated: boolean;
  attributes: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface TwinDependency {
  id: string;
  source_resource_id: string;
  target_resource_id: string;
  source_name: string | null;
  target_name: string | null;
  dependency_type: string;
  description: string;
  is_simulated: boolean;
  created_at: string;
}

export interface SimulationRunSummary {
  id: string;
  name: string;
  category: string;
  fault_kind: string;
  status: string;
  simulated: boolean;
  created_at: string;
}

export interface BlastEntry {
  id: string;
  ref_id?: string;
  name: string;
  type: string;
  kind: string;
  tier: string | null;
  criticality: number;
  hop: number;
  propagation_probability: number;
  path: string[];
  path_names: string[];
  simulated?: boolean;
}

export interface TwinImpact {
  target: TwinNodeItem;
  blast_radius: {
    source: TwinNodeItem;
    affected_services: BlastEntry[];
    affected_resources: BlastEntry[];
    affected_node_ids: string[];
    counts: { services: number; resources: number; critical_services: number; direct_services: number };
    impact_score: number;
    severity: string;
    simulated: boolean;
    assumptions: string[];
  };
  cascading_failure: {
    source: TwinNodeItem;
    layers: { hop: number; nodes: { id: string; name: string; type: string; tier: string | null; propagation_probability: number; path_names: string[] }[] }[];
    max_depth: number;
    deepest_paths: { node_id: string; name: string; hop: number; propagation_probability: number; path_names: string[] }[];
    assumptions: string[];
  };
  simulated: boolean;
}

export interface FaultCatalogItem {
  kind: string;
  label: string;
  target_types: string[];
  description: string;
  defaults: Record<string, number>;
}

export interface WhatIfTemplateItem {
  key: string;
  label: string;
  question: string;
  fault_kind: string | null;
  target_type: string | null;
  target_kind: string | null;
  parameters: Record<string, number>;
}

export interface TwinCatalog {
  faults: FaultCatalogItem[];
  what_if_templates: WhatIfTemplateItem[];
  simulation_mode: string;
  isolation: string;
  touches_production: boolean;
  simulated: boolean;
  disclaimer: string;
  assumptions: string[];
}

export interface SimulationNodeImpact {
  node_id: string;
  name: string;
  type: string;
  kind: string;
  tier: string | null;
  simulated: boolean;
  state: 'down' | 'degraded' | 'healthy' | string;
  hop: number;
  propagation_probability: number;
  path: string[];
  path_names: string[];
  reason: string;
  utilization: number | null;
  latency_ms?: number;
  packet_loss_percent?: number;
  availability_percent: number;
}

export interface SimulationTimelineEntry {
  tick: number;
  minute: number;
  label: string;
  events: {
    node_id?: string;
    name?: string;
    event: string;
    state?: string;
    reason?: string;
    hop?: number;
    propagation_probability?: number;
    nodes?: string[];
  }[];
}

export interface SimulationImpact {
  score: number;
  severity: string;
  affected_services: number;
  affected_resources: number;
  services_down: number;
  services_degraded: number;
  critical_services_affected: number;
  availability_estimate_percent: number;
}

export interface SimulationRecovery {
  fault_duration_minutes: number;
  recovery_minutes_after_clear: number;
  time_to_resolve_minutes: number;
  time_to_resolve_seconds: number;
  max_hop: number;
  sequence: { node_id: string; name: string; state: string; expected_recovery_tick: number; expected_recovery_minute: number }[];
  verification_checks: { check: string; expected_by_minute?: number; window_minutes?: number }[];
}

export interface SimulationRootCause {
  node_id: string;
  name: string;
  type: string;
  score: number;
  affected_dependents: number;
  affected_dependencies: number;
  hop: number;
  is_source: boolean;
}

export interface SimulationResult {
  simulated: boolean;
  mode: string;
  isolation: string;
  touches_production: boolean;
  disclaimer: string;
  scenario: {
    fault_kind: string;
    label: string;
    target_type: string;
    target_id: string | null;
    target_name: string;
    parameters: Record<string, number | string>;
    seed: number;
  };
  target: TwinNodeItem;
  targets: TwinNodeItem[];
  injection: { events: { node_id: string; name: string; event: string; state: string; reason: string }[] };
  timeline: SimulationTimelineEntry[];
  affected_services: SimulationNodeImpact[];
  affected_resources: SimulationNodeImpact[];
  affected_node_ids: string[];
  propagation: {
    layers: { hop: number; nodes: SimulationNodeImpact[] }[];
    paths: { node_id: string; name: string; state: string; hop: number; probability: number; path_names: string[] }[];
  };
  root_cause: TwinNodeItem;
  suspected_root_causes: SimulationRootCause[];
  bottlenecks: { node_id: string; name: string; utilization: number | null; state: string }[];
  recovery: SimulationRecovery;
  impact: SimulationImpact;
  summary: string;
  assumptions: string[];
  topology_assumptions?: string[];
  uncertainty: string;
}

export interface WhatIfResult extends SimulationResult {
  template: string;
  question: string;
  run_id: string | null;
  saved: boolean;
}

export interface SimulationRun {
  id: string;
  scenario_id: string | null;
  name: string;
  category: string;
  fault_kind: string;
  target_type: string;
  target_id: string | null;
  target_label: string;
  parameters: Record<string, unknown>;
  seed: number;
  status: string;
  simulated: boolean;
  mode: string;
  result: SimulationResult;
  assumptions: string[];
  uncertainty: string;
  duration_ms: number;
  created_by: string | null;
  created_at: string;
}

export interface SimulationScenario {
  id: string;
  name: string;
  description: string;
  category: string;
  fault_kind: string;
  target_resource_id: string | null;
  target_service_id: string | null;
  parameters: Record<string, unknown>;
  seed: number;
  created_at: string;
  updated_at: string;
}

export interface RemediationComparisonRow {
  key: string;
  label: string;
  score: number;
  resolves_fault: boolean;
  remediation_success: boolean;
  recovery_verified: boolean;
  time_to_resolve_minutes: number | null;
  availability_improvement_percent: number;
  transient_downtime_minutes: number;
  reversible: boolean;
  data_loss_potential: string;
}

export interface RemediationPlanResult {
  key: string;
  label: string;
  source: string;
  plan_id: string | null;
  actions: {
    action_type: string;
    label?: string;
    target: string | null;
    target_name: string | null;
    supported: boolean;
    resolves_injected_fault?: boolean;
    downtime_ticks?: number;
    note?: string;
  }[];
  resolves_fault: boolean;
  remediation_success: boolean;
  recovery_verified: boolean;
  time_to_resolve_minutes: number | null;
  baseline_time_to_resolve_minutes: number;
  expected_availability_percent: number;
  baseline_availability_percent: number;
  availability_improvement_percent: number;
  horizon_minutes: number;
  transient_downtime_minutes: number;
  services_temporarily_affected: string[];
  transient_effects: { node_id: string; name: string; start_tick: number; end_tick: number; action_type: string }[];
  resource_consumption: { downtime_minutes: number; maintenance_required: boolean; capacity_note: string };
  rollback: { reversible: boolean; data_loss_potential: string; rollback_downtime_minutes: number };
  risks: string[];
  score: number;
  simulated: boolean;
}

export interface RemediationComparison {
  simulated: boolean;
  mode: string;
  touches_production: boolean;
  disclaimer: string;
  scenario: SimulationResult['scenario'];
  target: TwinNodeItem;
  baseline: {
    impact: SimulationImpact;
    affected_services: string[];
    time_to_resolve_minutes: number;
    availability_percent: number;
    summary: string;
  };
  plans: RemediationPlanResult[];
  ranking: string[];
  recommendation: { plan_key: string; plan_label: string; score: number; reason: string };
  comparison: RemediationComparisonRow[];
  assumptions: string[];
  uncertainty: string;
  run_id?: string | null;
  saved?: boolean;
}

export interface CapacityEntry {
  node_id: string;
  resource_id?: string | null;
  service_id?: string | null;
  name: string;
  kind: string;
  service?: string | null;
  failure_domain?: string;
  metric: string;
  label?: string;
  source: string;
  current_utilization: number;
  projected_utilization: number;
  headroom_percent: number;
  threshold: number;
  status: 'healthy' | 'watch' | 'bottleneck' | 'critical' | string;
  eta_days: number | null;
  confidence: number;
  simulated: boolean;
  advisory: boolean;
  sample_count?: number;
}

export interface CapacityReport {
  generated_at: string;
  horizon_days: number;
  growth_percent: number;
  additional_load: Record<string, number>;
  entries: CapacityEntry[];
  simulated_entries: CapacityEntry[];
  bottlenecks: CapacityEntry[];
  status_counts: Record<string, number>;
  recommendations: string[];
  summary: {
    assessed: number;
    healthy: number;
    watch: number;
    bottleneck: number;
    critical: number;
    telemetry_backed: number;
    lowest_headroom_percent: number | null;
  };
  advisory: boolean;
  simulated: boolean;
  assumptions: string[];
}

export interface EvaluationMetrics {
  detection_accuracy: number;
  false_alerts: number;
  time_to_detect_seconds: number | null;
  correlation_accuracy: number;
  correlation_clusters: number;
  root_cause_rank: number | null;
  root_cause_top1_accuracy: number;
  root_cause_top3_accuracy: number;
  blast_radius_precision: number;
  blast_radius_recall: number;
  blast_radius_f1: number;
  blast_radius_accuracy: number;
  remediation_success: number;
  recovery_verified: number;
  time_to_resolve_seconds: number;
  baseline_time_to_resolve_seconds: number;
  production_metrics: boolean;
  simulated: boolean;
}

export interface EvaluationScenarioResult {
  scenario_key: string;
  name: string;
  passed: boolean;
  metrics: EvaluationMetrics;
  expected: { affected_services: string[]; root_cause: string | null; remediation: string | null };
  observed: {
    affected_services: string[];
    affected_node_ids: string[];
    roots: string[];
    root_cause_rank: number | null;
    top_candidates: SimulationRootCause[];
    remediation_action: string | null;
    time_to_detect_minutes: number | null;
    time_to_resolve_minutes: number | null;
    summary: string;
  };
}

export interface EvaluationAggregate {
  scenario_count: number;
  passed: number;
  failed: number;
  detection_accuracy: number;
  correlation_accuracy: number;
  root_cause_top1_accuracy: number;
  root_cause_top3_accuracy: number;
  blast_radius_accuracy: number;
  blast_radius_precision: number;
  blast_radius_recall: number;
  remediation_success_rate: number;
  recovery_verification_rate: number;
  mean_time_to_detect_seconds: number;
  mean_time_to_resolve_seconds: number;
  production_metrics: boolean;
  simulated: boolean;
}

export interface EvaluationRunResult {
  suite: string;
  seed: number;
  simulated: boolean;
  production_metrics: boolean;
  disclaimer: string;
  aggregate: EvaluationAggregate;
  scenarios: EvaluationScenarioResult[];
  evaluation_ids?: string[];
  persisted?: boolean;
}

export interface EvaluationRow {
  id: string;
  suite: string;
  scenario_key: string;
  name: string;
  seed: number;
  simulated: boolean;
  production_metrics: boolean;
  passed: boolean;
  metrics: EvaluationMetrics;
  expected: Record<string, unknown>;
  observed: Record<string, unknown>;
  created_at: string;
}

export interface TwinOverview {
  counts: { resources: number; dependencies: number; services: number; scenarios: number; runs: number; evaluations: number };
  topology_summary: TwinTopology['summary'];
  critical_services: TwinTopology['critical_services'];
  shared_dependencies: SharedDependencyItem[];
  failure_domains: FailureDomainItem[];
  recent_runs: SimulationRunSummary[];
  latest_evaluation: { suite: string; seed: number; created_at: string; aggregate: EvaluationAggregate } | null;
  simulated: boolean;
}
