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

// ---------------------------------------------------------------------------
// Milestone 14 — SRE intelligence: SLOs, error budgets, reliability reports
// ---------------------------------------------------------------------------

export type SLIType = 'availability' | 'latency' | 'error_rate' | 'throughput' | 'processing' | 'custom';
export type SLODataSource = 'service_checks' | 'telemetry_metric';
export type MetricComparator = '>=' | '<=' | '>' | '<';
export type ErrorBudgetStatus = 'healthy' | 'warning' | 'critical' | 'exhausted' | 'insufficient_data';
export type DataQualityStatus = 'ok' | 'partial' | 'stale' | 'missing' | 'invalid';
export type SLOAlertRule = 'fast_burn' | 'slow_burn' | 'ticket_burn';
export type SLOAlertStatus = 'ok' | 'pending' | 'firing' | 'suppressed' | 'resolved';
export type ReliabilityReportType =
  | 'weekly'
  | 'monthly'
  | 'budget_consumption'
  | 'service_comparison'
  | 'incident_impact'
  | 'reliability_trend';
export type IncidentSLOImpactStatus = 'open' | 'resolved';

export interface SLO {
  id: string;
  organization_id: string;
  service_id: string;
  telemetry_target_id: string | null;
  name: string;
  description: string;
  sli_type: SLIType;
  data_source: SLODataSource;
  metric_name: string | null;
  metric_comparator: MetricComparator | null;
  threshold_value: number | null;
  threshold_unit: string | null;
  target_percent: number;
  window_days: number;
  evaluation_interval_seconds: number;
  is_active: boolean;
  owner: string;
  labels: Record<string, unknown>;
  good_event_definition: string;
  bad_event_definition: string;
  burn_policy: unknown;
  version: number;
  last_evaluated_at: string | null;
  last_status: ErrorBudgetStatus | null;
  last_sli_percent: number | null;
  last_budget_remaining_percent: number | null;
  last_burn_rate: number | null;
  created_by: string | null;
  updated_by: string | null;
  created_at: string;
  updated_at: string;
}

export interface SLOVersion {
  id: string;
  slo_id: string;
  version: number;
  change_type: string;
  change_summary: string;
  changed_fields: string[];
  snapshot: Record<string, unknown>;
  changed_by: string | null;
  created_at: string;
}

export interface BudgetSnapshot {
  id: string;
  slo_id: string;
  as_of: string;
  window_start: string;
  window_end: string;
  window_minutes: number;
  target_percent: number;
  total_events: number;
  good_events: number;
  bad_events: number;
  excluded_events: number;
  sli_percent: number | null;
  allowed_bad_ratio: number;
  budget_total_minutes: number;
  budget_consumed_minutes: number;
  budget_remaining_minutes: number;
  budget_remaining_percent: number | null;
  burn_rate: number | null;
  burn_classification: string;
  time_to_exhaustion_minutes: number | null;
  status: ErrorBudgetStatus;
  data_quality_status: DataQualityStatus;
  data_quality: Record<string, unknown>;
  computed_at: string | null;
}

export interface BurnSample {
  id: string;
  slo_id: string;
  observed_at: string;
  rule: string;
  window_seconds: number;
  good_events: number;
  bad_events: number;
  total_events: number;
  sli_percent: number | null;
  burn_rate: number | null;
  threshold: number;
  exceeded: boolean;
  status: ErrorBudgetStatus;
}

export interface SLOAlert {
  id: string;
  slo_id: string;
  rule: SLOAlertRule;
  severity: string;
  status: SLOAlertStatus;
  threshold: number;
  short_window_seconds: number | null;
  long_window_seconds: number | null;
  short_burn_rate: number | null;
  long_burn_rate: number | null;
  max_burn_rate: number | null;
  message: string;
  details: Record<string, unknown>;
  first_triggered_at: string | null;
  last_evaluated_at: string | null;
  resolved_at: string | null;
  linked_alert_id: string | null;
  linked_incident_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface SLOAlertTransition {
  id: string;
  alert_id: string;
  slo_id: string;
  from_status: string | null;
  to_status: string;
  reason: string;
  burn_rate: number | null;
  observed_at: string;
  details: Record<string, unknown>;
  created_at: string;
}

export interface SLOIncidentLink {
  id: string;
  slo_id: string;
  incident_id: string;
  status: IncidentSLOImpactStatus;
  evidence_sufficient: boolean;
  link_basis: string;
  causal_claim: string;
  impact_started_at: string;
  impact_ended_at: string | null;
  impact_minutes: number;
  total_events: number;
  good_events: number;
  bad_events: number;
  sli_percent: number | null;
  estimated_budget_minutes: number;
  potential_budget_minutes: number | null;
  actual_budget_minutes: number | null;
  budget_impact_percent: number | null;
  peak_burn_rate: number | null;
  threatens_objective: boolean;
  threat_reason: string;
  actual_impact_recorded_at: string | null;
  notes: string;
  created_at: string;
  updated_at: string;
  incident_reference: string | null;
  incident_title: string | null;
  incident_status: string | null;
  incident_severity: string | null;
  slo_name: string | null;
}

export interface SLORecommendation {
  code: string;
  severity: string;
  message: string;
  rationale: string;
  advisory: boolean;
  requires_approval: boolean;
}

export interface SLOBrief {
  id: string;
  name: string;
  service_id: string;
  service_name: string | null;
  sli_type: SLIType;
  data_source: SLODataSource;
  target_percent: number;
  window_days: number;
  last_status: ErrorBudgetStatus | null;
  last_budget_remaining_percent: number | null;
}

export interface SLOListItem {
  slo: SLO;
  service_name: string | null;
  latest_snapshot: BudgetSnapshot | null;
  open_alerts: number;
}

export interface SLODetail {
  slo: SLO;
  service_name: string | null;
  latest_snapshot: BudgetSnapshot | null;
  recommendations: SLORecommendation[];
  alerts: SLOAlert[];
  incidents: SLOIncidentLink[];
}

export interface SLOPayload {
  service_id: string;
  telemetry_target_id?: string | null;
  name: string;
  description?: string;
  sli_type: SLIType;
  data_source: SLODataSource;
  metric_name?: string | null;
  metric_comparator?: MetricComparator | null;
  threshold_value?: number | null;
  threshold_unit?: string | null;
  target_percent: number;
  window_days: number;
  evaluation_interval_seconds: number;
  is_active?: boolean;
  owner?: string;
  labels?: Record<string, unknown>;
  good_event_definition?: string;
  bad_event_definition?: string;
  burn_policy?: unknown;
}

export interface BurnRuleEvaluation {
  rule: string;
  threshold: number;
  short_window_seconds: number;
  long_window_seconds: number;
  short_burn_rate: number | null;
  long_burn_rate: number | null;
  max_burn_rate: number | null;
  exceeded: boolean;
  pending: boolean;
  reason: string;
}

export interface BudgetComputation {
  total_events: number;
  good_events: number;
  bad_events: number;
  excluded_events: number;
  sli_percent: number | null;
  allowed_bad_ratio: number;
  budget_total_minutes: number;
  budget_consumed_minutes: number;
  budget_remaining_minutes: number;
  budget_remaining_percent: number | null;
  burn_rate: number | null;
  burn_classification: string;
  time_to_exhaustion_minutes: number | null;
  status: ErrorBudgetStatus;
  data_quality_status: DataQualityStatus;
  data_quality: Record<string, unknown>;
}

export interface EvaluationResult {
  slo_id: string;
  as_of: string;
  window_start: string;
  window_end: string;
  window_minutes: number;
  computation: BudgetComputation;
  burn_rules: BurnRuleEvaluation[];
  snapshot: BudgetSnapshot | null;
  burn_samples: BurnSample[];
}

export interface BudgetResult {
  slo_id: string;
  as_of: string;
  window_start: string;
  window_end: string;
  computation: BudgetComputation;
  burn_rules: BurnRuleEvaluation[];
}

export interface RecalculateResult {
  slo_id: string;
  snapshots_created: number;
  snapshots: BudgetSnapshot[];
}

export interface OverviewCounts {
  active_slos: number;
  healthy: number;
  warning: number;
  critical: number;
  exhausted: number;
  insufficient_data: number;
  firing_alerts: number;
  pending_alerts: number;
}

export interface AtRiskItem {
  slo: SLOBrief;
  status: ErrorBudgetStatus | null;
  sli_percent: number | null;
  budget_remaining_percent: number | null;
  burn_rate: number | null;
  burn_classification: string | null;
  data_quality_status: DataQualityStatus | null;
  as_of: string | null;
}

export interface OverviewAlert {
  id: string;
  slo_id: string;
  slo_name: string | null;
  service_name: string | null;
  rule: SLOAlertRule;
  severity: string;
  status: SLOAlertStatus;
  threshold: number;
  short_burn_rate: number | null;
  long_burn_rate: number | null;
  max_burn_rate: number | null;
  message: string;
  first_triggered_at: string | null;
  last_evaluated_at: string | null;
  linked_alert_id: string | null;
  linked_incident_id: string | null;
}

export interface IncidentImpact {
  link: SLOIncidentLink;
  incident_id: string;
  incident_reference: string;
  incident_title: string;
  incident_severity: string;
  incident_status: string;
  slo_id: string;
  slo_name: string;
}

export interface SREOverview {
  totals: OverviewCounts;
  by_status: Record<string, number>;
  slos_at_risk: AtRiskItem[];
  alerts: OverviewAlert[];
  incident_impacts: IncidentImpact[];
}

export interface SREViolation {
  kind: string;
  slo: SLOBrief;
  message: string;
  occurred_at: string;
  snapshot: BudgetSnapshot | null;
  transition: SLOAlertTransition | null;
}

export interface ServiceRisk {
  service_id: string;
  service_name: string;
  slo_count: number;
  worst_status: string;
  remaining_percent_min: number | null;
  at_risk_slos: Record<string, unknown>[];
}

export interface RecommendationItem {
  slo: SLOBrief;
  recommendations: SLORecommendation[];
}

export interface ReliabilityReport {
  id: string;
  title: string;
  report_type: ReliabilityReportType;
  period_start: string;
  period_end: string;
  service_id: string | null;
  parameters: Record<string, unknown>;
  summary: Record<string, unknown>;
  content: Record<string, unknown>;
  generated_by: string | null;
  generated_at: string;
  created_at: string;
}

export interface ReportPayload {
  report_type: ReliabilityReportType;
  period_start: string;
  period_end: string;
  service_id?: string | null;
  title?: string;
}

export interface EvaluateDueResult {
  evaluated: number;
  as_of: string;
}


// ---------------------------------------------------------------------------
// Milestone 15: Incident Command Center
// ---------------------------------------------------------------------------

export type CommandRole =
  | 'incident_commander'
  | 'deputy_commander'
  | 'communications_lead'
  | 'technical_lead'
  | 'scribe'
  | 'liaison'
  | 'observer';

export type CommandAssignmentStatus = 'active' | 'released' | 'transferred';

export type TimelineEventType =
  | 'incident_created'
  | 'status_changed'
  | 'severity_changed'
  | 'assignment_changed'
  | 'note'
  | 'comment'
  | 'decision'
  | 'role_change'
  | 'escalation'
  | 'communication'
  | 'external_update'
  | 'handover'
  | 'postmortem'
  | 'link'
  | 'evidence'
  | 'investigation'
  | 'rca'
  | 'remediation'
  | 'execution'
  | 'recovery'
  | 'system';

export type TimelineVisibility = 'internal' | 'responders' | 'stakeholders' | 'public';
export type TimelineSource = 'human' | 'system' | 'ai' | 'integration';
export type CommentAuthorType = 'human' | 'ai' | 'system';
export type EscalationStatus = 'open' | 'acknowledged' | 'resolved' | 'exhausted' | 'cancelled';
export type EscalationLevelStatus = 'pending' | 'notified' | 'acknowledged' | 'timed_out' | 'skipped';
export type CommunicationStatus =
  | 'draft'
  | 'pending_approval'
  | 'approved'
  | 'rejected'
  | 'sent'
  | 'cancelled';
export type CommunicationChannel = 'email' | 'status_page' | 'slack' | 'sms' | 'webhook' | 'internal';
export type CommunicationCategory =
  | 'initial_notice'
  | 'status_update'
  | 'stakeholder_update'
  | 'technical_update'
  | 'resolution'
  | 'post_incident';
export type DecisionStatus = 'proposed' | 'accepted' | 'rejected' | 'superseded';
export type HandoverStatus = 'pending' | 'accepted' | 'rejected' | 'cancelled';
export type PostmortemStatus = 'draft' | 'in_review' | 'approved' | 'published';
export type ActionItemStatus = 'open' | 'in_progress' | 'completed' | 'cancelled';
export type ActionItemPriority = 'low' | 'medium' | 'high' | 'critical';

export interface CommandAssignment {
  id: string;
  incident_id: string;
  user_id: string;
  user_name: string;
  role: CommandRole;
  status: CommandAssignmentStatus;
  scope: string;
  notes: string | null;
  assignment_reason: string | null;
  assigned_by: string | null;
  assigned_by_name: string | null;
  assigned_at: string;
  ended_at: string | null;
  ended_by: string | null;
  ended_by_name: string | null;
  ended_reason: string | null;
}

export interface CommandRolesState {
  incident_id?: string;
  active: CommandAssignment[];
  history: CommandAssignment[];
  filled_roles: CommandRole[];
  missing_roles: CommandRole[];
  coverage: number;
}

export interface TimelineEvent {
  id: string;
  incident_id: string;
  seq: number;
  event_type: TimelineEventType;
  visibility: TimelineVisibility;
  source: TimelineSource;
  actor_id: string | null;
  actor_name: string | null;
  title: string;
  body: string;
  metadata: Record<string, unknown>;
  references: unknown[];
  pinned: boolean;
  pinned_by: string | null;
  pinned_by_name: string | null;
  pinned_at: string | null;
  idempotency_key: string | null;
  created_at: string;
}

export interface TimelineListResponse {
  items: TimelineEvent[];
  next_cursor: string | null;
  has_more: boolean;
}

export interface TimelineCreatePayload {
  event_type?: TimelineEventType | string;
  title?: string;
  body?: string;
  visibility?: TimelineVisibility;
  references?: Record<string, unknown>[];
  idempotency_key?: string;
}

export interface CommandComment {
  id: string;
  incident_id: string;
  parent_id: string | null;
  author_id: string | null;
  author_name: string;
  author_type: CommentAuthorType;
  body: string;
  is_internal_note: boolean;
  visibility: TimelineVisibility;
  idempotency_key: string | null;
  created_at: string;
}

export interface EscalationLevel {
  id?: string;
  escalation_id?: string;
  level: number;
  target_role: CommandRole | null;
  target_user_id: string | null;
  target_user_name?: string | null;
  channel: string;
  timeout_minutes?: number;
  description?: string;
  status?: EscalationLevelStatus;
  due_at?: string | null;
  activated_at?: string | null;
  notified_at?: string | null;
  notification_status?: string | null;
  notification_note?: string | null;
  acknowledged_at?: string | null;
  acknowledged_by?: string | null;
  acknowledged_by_name?: string | null;
  timed_out_at?: string | null;
  note?: string | null;
}

export interface IncidentEscalation {
  id: string;
  incident_id: string;
  policy_id: string | null;
  policy_name: string | null;
  status: EscalationStatus;
  trigger_type: string;
  trigger_reason: string | null;
  triggered_by: string | null;
  triggered_by_name: string | null;
  current_level: number;
  next_due_at: string | null;
  started_at: string;
  acknowledged_at: string | null;
  acknowledged_by: string | null;
  acknowledged_by_name: string | null;
  resolved_at: string | null;
  resolved_by: string | null;
  resolved_by_name: string | null;
  resolve_reason: string | null;
  exhausted_at: string | null;
  dedupe_key: string | null;
  condition_snapshot: Record<string, unknown>;
  levels: EscalationLevel[];
  created_at: string;
  updated_at: string;
  incident_reference?: string | null;
  overdue?: boolean;
}

export interface EscalationPolicy {
  id: string;
  name: string;
  description: string;
  enabled: boolean;
  priority: number;
  match_mode: string;
  conditions: Record<string, unknown>;
  levels: EscalationLevel[];
  created_by: string | null;
  updated_by: string | null;
  created_at: string;
  updated_at: string;
}

export interface EscalationPolicyPayload {
  name?: string;
  description?: string;
  enabled?: boolean;
  priority?: number;
  match_mode?: string;
  conditions?: Record<string, unknown>;
  levels?: EscalationLevel[];
}

export interface CommunicationTemplate {
  id: string;
  code: string;
  name: string;
  description: string;
  category: CommunicationCategory;
  channel: CommunicationChannel;
  subject_template: string;
  body_template: string;
  enabled: boolean;
  is_system: boolean;
  created_by: string | null;
  updated_by: string | null;
  created_at: string;
  updated_at: string;
}

export interface IncidentCommunication {
  id: string;
  incident_id: string;
  template_id: string | null;
  category: CommunicationCategory;
  channel: CommunicationChannel;
  audience: string;
  subject: string;
  body: string;
  status: CommunicationStatus;
  generated_from_template: boolean;
  generation_context: Record<string, unknown>;
  edit_history: unknown[];
  created_by: string | null;
  created_by_name: string | null;
  submitted_by: string | null;
  submitted_at: string | null;
  approved_by: string | null;
  approved_by_name: string | null;
  approved_at: string | null;
  rejected_by: string | null;
  rejected_at: string | null;
  rejection_reason: string | null;
  sent_by: string | null;
  sent_by_name: string | null;
  sent_at: string | null;
  cancelled_by: string | null;
  cancelled_at: string | null;
  delivery_status: string;
  delivery_note: string | null;
  idempotency_key: string | null;
  created_at: string;
  updated_at: string;
  incident_reference?: string | null;
}

export interface CommunicationCreatePayload {
  template_code?: string;
  template_id?: string;
  category?: CommunicationCategory;
  channel?: CommunicationChannel;
  subject?: string;
  body?: string;
  audience?: string;
  idempotency_key?: string;
}

export interface CommandDecision {
  id: string;
  incident_id: string;
  title: string;
  rationale: string;
  alternatives: unknown[];
  status: DecisionStatus;
  proposed_by: string | null;
  proposed_by_name: string | null;
  decided_by: string | null;
  decided_by_name: string | null;
  decided_at: string | null;
  participants: string[];
  evidence_refs: unknown[];
  impact: string;
  review_at: string | null;
  superseded_by_id: string | null;
  supersedes_id: string | null;
  history: unknown[];
  idempotency_key: string | null;
  created_at: string;
  updated_at: string;
}

export interface IncidentHandover {
  id: string;
  incident_id: string;
  from_user_id: string | null;
  from_user_name: string | null;
  to_user_id: string;
  to_user_name: string;
  status: HandoverStatus;
  shift_summary: string;
  current_status: string | null;
  outstanding_items: string[] | null;
  pending_approvals: unknown[] | null;
  active_remediation: unknown[] | null;
  next_actions: string[] | null;
  risks: string[] | null;
  snapshot: Record<string, unknown>;
  notes: string | null;
  created_by: string | null;
  responded_by: string | null;
  responded_at: string | null;
  rejection_reason: string | null;
  cancelled_at: string | null;
  idempotency_key: string | null;
  created_at: string;
  updated_at: string;
  incident_reference?: string | null;
}

export interface PostmortemActionItem {
  id: string;
  postmortem_id: string;
  title: string;
  description: string;
  owner_id: string | null;
  owner_name: string;
  due_date: string | null;
  priority: ActionItemPriority;
  status: ActionItemStatus;
  created_by: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface IncidentPostmortem {
  id: string;
  incident_id: string;
  status: PostmortemStatus;
  title: string;
  summary: string;
  impact: string;
  root_cause: string;
  contributing_factors: string[];
  detection_notes: string;
  timeline_highlights: unknown[];
  what_went_well: string[];
  what_to_improve: string[];
  severity: string | null;
  blameless: boolean;
  generated_draft: boolean;
  source_snapshot: Record<string, unknown>;
  created_by: string | null;
  updated_by: string | null;
  submitted_by: string | null;
  submitted_at: string | null;
  approved_by: string | null;
  approved_by_name: string | null;
  approved_at: string | null;
  published_by: string | null;
  published_at: string | null;
  review_notes: string;
  version: number;
  action_items: PostmortemActionItem[];
  created_at: string;
  updated_at: string;
}

export interface CommandAuditEvent {
  id: string;
  seq: number;
  incident_id: string | null;
  actor_id: string | null;
  actor_name: string | null;
  action: string;
  entity_type: string;
  entity_id: string | null;
  summary: string;
  details: Record<string, unknown>;
  created_at: string;
}

export interface CommandCapabilities {
  can_operate: boolean;
  is_observer_only: boolean;
  active_roles: CommandRole[];
  is_commander: boolean;
  is_deputy: boolean;
  can_manage_escalations: boolean;
  can_approve_comms: boolean;
  can_send_comms: boolean;
  can_manage_postmortems: boolean;
}

export interface CommandIncidentSummary {
  id: string;
  number: number;
  reference: string;
  title: string;
  summary: string | null;
  severity: AlertSeverity;
  status: IncidentStatus;
  service_id: string | null;
  assigned_to: string | null;
  root_cause: string | null;
  resolution_summary: string | null;
  acknowledged_at: string | null;
  resolved_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface CommandWorkspace {
  incident: CommandIncidentSummary;
  capabilities: CommandCapabilities;
  roles: CommandRolesState;
  timeline: TimelineEvent[];
  comments: CommandComment[];
  escalations: IncidentEscalation[];
  communications: IncidentCommunication[];
  decisions: CommandDecision[];
  handovers: IncidentHandover[];
  postmortem: IncidentPostmortem | null;
  slo_link_count: number;
  recent_audit: CommandAuditEvent[];
}

export interface CommandOverviewCard {
  incident_id: string;
  reference: string;
  number: number;
  title: string;
  severity: AlertSeverity;
  status: IncidentStatus;
  created_at: string;
  acknowledged_at: string | null;
  assigned_to: string | null;
  commander: { user_id: string; user_name: string } | null;
  roles: { role: CommandRole; user_id: string; user_name: string }[];
  missing_roles: CommandRole[];
  open_escalations: number;
  overdue_escalations: number;
  pending_comms: number;
  pending_handover: { id: string; to_user_name: string } | null;
  postmortem_status: PostmortemStatus | null;
  last_timeline_at: string | null;
  my_roles: CommandRole[];
}

export interface CommandOverviewMetrics {
  active_incidents: number;
  incidents_with_commander: number;
  unassigned_incidents: number;
  commander_coverage: number;
  active_escalations: number;
  overdue_escalations: number;
  unacknowledged_escalations: number;
  pending_comms: number;
  pending_handovers: number;
  postmortems_in_progress: number;
  open_action_items: number;
  overdue_action_items: number;
  timeline_events_24h: number;
  enabled_policies: number;
}

export interface CommandMyAssignment {
  assignment_id: string;
  incident_id: string;
  reference: string;
  incident_title: string;
  role: CommandRole;
  assigned_at: string;
  scope: string;
}

export interface CommandOverview {
  generated_at: string;
  metrics: CommandOverviewMetrics;
  active_incidents: CommandOverviewCard[];
  unassigned_incidents: {
    incident_id: string;
    reference: string;
    title: string;
    severity: AlertSeverity;
    status: IncidentStatus;
    created_at: string;
  }[];
  my_assignments: CommandMyAssignment[];
  active_escalations: IncidentEscalation[];
  pending_comms: IncidentCommunication[];
  pending_handovers: IncidentHandover[];
  postmortems: IncidentPostmortem[];
  recent_timeline: TimelineEvent[];
}

export interface EscalationTickResult {
  processed: number;
  notified?: number;
  escalated?: number;
  exhausted?: number;
  [key: string]: unknown;
}

export interface IncidentImpactItem {
  link: SLOIncidentLink;
  incident_id: string;
  incident_reference: string;
  incident_title: string;
  incident_severity: string;
  incident_status: string;
  slo_id: string;
  slo_name: string;
}
