import { api } from './client';
import type {
  ActionItemPriority,
  ActionItemStatus,
  CommandAssignment,
  CommandAuditEvent,
  CommandComment,
  CommandDecision,
  CommandOverview,
  CommandRole,
  CommandRolesState,
  CommandWorkspace,
  CommunicationCreatePayload,
  CommunicationTemplate,
  EscalationPolicy,
  EscalationPolicyPayload,
  EscalationTickResult,
  IncidentCommunication,
  IncidentEscalation,
  IncidentHandover,
  IncidentImpactItem,
  IncidentPostmortem,
  PostmortemActionItem,
  TimelineCreatePayload,
  TimelineEvent,
  TimelineListResponse,
} from './types';
import type {
  CapacityReport,
  EvaluationRow,
  EvaluationRunResult,
  RemediationComparison,
  SimulationRun,
  SimulationScenario,
  TwinCatalog,
  TwinDependency,
  TwinImpact,
  TwinOverview,
  TwinResource,
  TwinTopology,
  WhatIfResult,
  BudgetResult,
  BurnSample,
  BudgetSnapshot,
  EvaluateDueResult,
  EvaluationResult,
  RecalculateResult,
  ReliabilityReport,
  ReportPayload,
  SLO,
  SLODetail,
  SLOListItem,
  SLOPayload,
  SREOverview,
  SREViolation,
  ServiceRisk,
  RecommendationItem,
  SLOAlertTransition,
  SLOIncidentLink,
  SLOVersion,
  AlertGroup,
  AlertItem,
  AlertSeverity,
  AlertSource,
  AlertStatus,
  CollectionResult,
  DashboardSummary,
  DetectionConfigRead,
  DetectionConfigUpdate,
  DetectionEvent,
  DetectionEventStatus,
  DetectionKind,
  DetectionRunResult,
  ExecutionRun,
  ExecutionRunStatus,
  InfrastructureBinding,
  InfrastructureBindingPayload,
  HealthResponse,
  Incident,
  IncidentDetail,
  IncidentIntelligence,
  IncidentPayload,
  IncidentStatus,
  InfrastructureOverview,
  InfraTarget,
  InfraTargetPayload,
  Investigation,
  MetricSeries,
  MonitoringSettings,
  MonitoringStatus,
  OrchestrationOverview,
  PredictiveRisk,
  PredictiveAnomaly,
  BehaviorProfile,
  ForecastResult,
  CapacityForecast,
  PredictiveModel,
  PredictiveEvaluation,
  DriftSnapshot,
  PredictiveOverview,
  PredictiveFeedback,
  AnalyzeResult,
  OrchestrationSettings,
  OrchestrationSettingsUpdate,
  OrchestrationHealth,
  OrchestrationMetrics,
  Page,
  RemediationActionCatalogItem,
  RemediationAuditEntry,
  RemediationPlan,
  RemediationPlanStatus,
  RemediationPolicy,
  RemediationRiskLevel,
  Service,
  ServiceCheckResult,
  ServiceDependency,
  ServiceDetail,
  ServiceEnvironment,
  ServicePayload,
  ServiceStatus,
  SweepResult,
  TargetKind,
  TargetStatus,
  TelemetryOverview,
  TelemetrySettings,
  TelemetryStatus,
  TokenResponse,
  Topology,
  User,
  WorkflowDeadLetter,
  WorkflowRun,
  WorkflowRunStatus,
  WorkflowState,
} from './types';

export const authApi = {
  login: (email: string, password: string) =>
    api.post<TokenResponse>('/auth/login', { email, password }),
  me: () => api.get<User>('/auth/me'),
};

export const servicesApi = {
  list: (params: { environment?: ServiceEnvironment | ''; status?: ServiceStatus | ''; q?: string } = {}) =>
    api.get<Page<Service>>('/services', params),
  create: (payload: ServicePayload) => api.post<Service>('/services', payload),
  get: (id: string) => api.get<ServiceDetail>(`/services/${id}`),
  update: (id: string, payload: Partial<ServicePayload>) => api.patch<Service>(`/services/${id}`, payload),
  remove: (id: string) => api.delete<void>(`/services/${id}`),
  runCheck: (id: string) => api.post<ServiceCheckResult>(`/services/${id}/check`),
  dependencies: (id: string) => api.get<ServiceDependency[]>(`/services/${id}/dependencies`),
  addDependency: (id: string, payload: { depends_on_service_id: string; description?: string }) =>
    api.post<ServiceDependency>(`/services/${id}/dependencies`, payload),
  removeDependency: (id: string, dependencyId: string) =>
    api.delete<void>(`/services/${id}/dependencies/${dependencyId}`),
  detectionConfig: (id: string) => api.get<DetectionConfigRead>(`/services/${id}/detection-config`),
  updateDetectionConfig: (id: string, payload: DetectionConfigUpdate) =>
    api.put<DetectionConfigRead>(`/services/${id}/detection-config`, payload),
};

export const alertsApi = {
  list: (params: { status?: AlertStatus | ''; severity?: AlertSeverity | ''; source?: AlertSource | '' } = {}) =>
    api.get<Page<AlertItem>>('/alerts', { ...params, limit: 100 }),
  create: (payload: {
    title: string;
    description: string;
    severity: AlertSeverity;
    service_id: string | null;
  }) => api.post<AlertItem>('/alerts', payload),
  acknowledge: (id: string) => api.post<AlertItem>(`/alerts/${id}/acknowledge`),
  resolve: (id: string, note: string) => api.post<AlertItem>(`/alerts/${id}/resolve`, { note }),
  createIncident: (id: string) => api.post<Incident>(`/alerts/${id}/incident`),
};

export const incidentsApi = {
  list: (params: {
    status?: IncidentStatus | '';
    severity?: AlertSeverity | '';
    q?: string;
    open_only?: boolean;
  } = {}) => api.get<Page<Incident>>('/incidents', { ...params, limit: 100 }),
  create: (payload: IncidentPayload) => api.post<Incident>('/incidents', payload),
  get: (id: string) => api.get<IncidentDetail>(`/incidents/${id}`),
  update: (
    id: string,
    payload: {
      title?: string;
      summary?: string;
      severity?: AlertSeverity;
      assigned_to?: string | null;
      root_cause?: string | null;
      resolution_summary?: string | null;
    },
  ) => api.patch<IncidentDetail>(`/incidents/${id}`, payload),
  changeStatus: (id: string, payload: { status: IncidentStatus; message?: string; resolution_summary?: string }) =>
    api.post<IncidentDetail>(`/incidents/${id}/status`, payload),
  addNote: (id: string, message: string) => api.post<IncidentDetail>(`/incidents/${id}/events`, { message }),
  investigate: (id: string) => api.post<Investigation>(`/incidents/${id}/investigate`),
  investigations: (id: string, limit = 20) =>
    api.get<Investigation[]>(`/incidents/${id}/investigations`, { limit }),
  intelligence: (id: string) => api.get<IncidentIntelligence>(`/incidents/${id}/intelligence`),
  correlate: (id: string) => api.post<IncidentIntelligence>(`/incidents/${id}/correlate`),
};

export type RemediationPolicyPayload = Partial<
  Pick<
    RemediationPolicy,
    | 'name'
    | 'description'
    | 'enabled'
    | 'priority'
    | 'permitted_actions'
    | 'restricted_resources'
    | 'allowed_environments'
    | 'max_risk_level'
    | 'approval_risk_threshold'
    | 'approver_roles'
    | 'requester_roles'
    | 'allow_self_approval'
    | 'max_operations_per_incident'
    | 'max_operations_per_hour'
    | 'maintenance_risk_level'
    | 'maintenance_windows'
    | 'action_expiration_minutes'
    | 'max_scale_replicas'
  >
>;

export const remediationApi = {
  actions: () => api.get<RemediationActionCatalogItem[]>('/remediation/actions'),
  policies: () => api.get<RemediationPolicy[]>('/remediation/policies'),
  createPolicy: (payload: RemediationPolicyPayload & { name: string }) =>
    api.post<RemediationPolicy>('/remediation/policies', payload),
  updatePolicy: (id: string, payload: RemediationPolicyPayload) =>
    api.patch<RemediationPolicy>(`/remediation/policies/${id}`, payload),
  incidentPlans: (
    incidentId: string,
    params: { status?: RemediationPlanStatus | ''; risk_level?: RemediationRiskLevel | '' } = {},
  ) => api.get<Page<RemediationPlan>>(`/remediation/incidents/${incidentId}/plans`, { ...params, limit: 50 }),
  plans: (params: {
    status?: RemediationPlanStatus | '';
    risk_level?: RemediationRiskLevel | '';
    incident_id?: string;
    limit?: number;
    offset?: number;
  } = {}) => api.get<Page<RemediationPlan>>('/remediation/plans', params),
  getPlan: (id: string) => api.get<RemediationPlan>(`/remediation/plans/${id}`),
  generatePlan: (
    incidentId: string,
    payload: { source?: 'deterministic' | 'ai'; idempotency_key?: string },
  ) => api.post<RemediationPlan>(`/remediation/incidents/${incidentId}/plans`, payload),
  approve: (id: string, payload: { note?: string; idempotency_key?: string }) =>
    api.post<RemediationPlan>(`/remediation/plans/${id}/approve`, payload),
  reject: (id: string, payload: { note?: string; idempotency_key?: string }) =>
    api.post<RemediationPlan>(`/remediation/plans/${id}/reject`, payload),
  cancel: (id: string, payload: { note?: string; idempotency_key?: string }) =>
    api.post<RemediationPlan>(`/remediation/plans/${id}/cancel`, payload),
  execute: (id: string, payload: { idempotency_key?: string }) =>
    api.post<RemediationPlan>(`/remediation/plans/${id}/execute`, payload),
  planAudit: (id: string) => api.get<RemediationAuditEntry[]>(`/remediation/plans/${id}/audit`),
  audit: (params: { plan_id?: string; incident_id?: string; limit?: number } = {}) =>
    api.get<Page<RemediationAuditEntry>>('/remediation/audit', params),
};

export const intelligenceApi = {
  detectionEvents: (params: {
    status?: DetectionEventStatus | '';
    kind?: DetectionKind | '';
    service_id?: string;
    target_id?: string;
    limit?: number;
    offset?: number;
  } = {}) => api.get<Page<DetectionEvent>>('/intelligence/detection-events', params),
  runDetection: () => api.post<DetectionRunResult>('/intelligence/detection/run'),
  alertGroups: () => api.get<AlertGroup[]>('/intelligence/alert-groups'),
  topology: () => api.get<Topology>('/intelligence/topology'),
};

export const monitoringApi = {
  status: () => api.get<MonitoringStatus>('/monitoring/status'),
  runSweep: () => api.post<SweepResult>('/monitoring/sweep'),
  getSettings: () => api.get<MonitoringSettings>('/monitoring/settings'),
  updateSettings: (payload: { enabled?: boolean; interval_seconds?: number }) =>
    api.patch<MonitoringSettings>('/monitoring/settings', payload),
};

export const telemetryApi = {
  overview: () => api.get<TelemetryOverview>('/telemetry/overview'),
  status: () => api.get<TelemetryStatus>('/telemetry/status'),
  collect: () => api.post<CollectionResult>('/telemetry/collect'),
  getSettings: () => api.get<TelemetrySettings>('/telemetry/settings'),
  updateSettings: (payload: { enabled?: boolean; interval_seconds?: number }) =>
    api.patch<TelemetrySettings>('/telemetry/settings', payload),
  targets: (params: { kind?: TargetKind | ''; status?: TargetStatus | ''; q?: string } = {}) =>
    api.get<Page<InfraTarget>>('/telemetry/targets', { ...params, limit: 100 }),
  getTarget: (id: string) => api.get<InfraTarget>(`/telemetry/targets/${id}`),
  createTarget: (payload: InfraTargetPayload) => api.post<InfraTarget>('/telemetry/targets', payload),
  updateTarget: (id: string, payload: Partial<InfraTargetPayload>) =>
    api.patch<InfraTarget>(`/telemetry/targets/${id}`, payload),
  removeTarget: (id: string) => api.delete<void>(`/telemetry/targets/${id}`),
  metrics: (id: string, params: { metric?: string; minutes?: number } = {}) =>
    api.get<MetricSeries>(`/telemetry/targets/${id}/metrics`, params),
};

export const dashboardApi = {
  summary: () => api.get<DashboardSummary>('/dashboard/summary'),
  infrastructure: () => api.get<InfrastructureOverview>('/infrastructure/overview'),
};

export const healthApi = {
  live: () => api.get<HealthResponse>('/../health'),
};

export const executionApi = {
  bindings: () => api.get<InfrastructureBinding[]>('/execution/bindings'),
  createBinding: (payload: InfrastructureBindingPayload) =>
    api.post<InfrastructureBinding>('/execution/bindings', payload),
  updateBinding: (id: string, payload: InfrastructureBindingPayload) =>
    api.patch<InfrastructureBinding>(`/execution/bindings/${id}`, payload),
  incidentRuns: (incidentId: string) => api.get<ExecutionRun[]>(`/execution/incidents/${incidentId}/runs`),
  runs: (params: { status?: ExecutionRunStatus | ''; incident_id?: string; plan_id?: string; limit?: number; offset?: number } = {}) =>
    api.get<Page<ExecutionRun>>('/execution/runs', params),
  getRun: (id: string) => api.get<ExecutionRun>(`/execution/runs/${id}`),
  createRun: (planId: string, payload: { idempotency_key?: string; timeout_seconds?: number } = {}) =>
    api.post<ExecutionRun>(`/execution/plans/${planId}/runs`, payload),
  cancelRun: (id: string, note?: string) =>
    api.post<ExecutionRun>(`/execution/runs/${id}/cancel`, { note: note ?? null }),
  rollbackRun: (id: string, note?: string) =>
    api.post<ExecutionRun>(`/execution/runs/${id}/rollback`, { note: note ?? null }),
  recoverRun: (id: string) => api.post<ExecutionRun>(`/execution/runs/${id}/recover`),
  runAudit: (id: string) => api.get<RemediationAuditEntry[]>(`/execution/runs/${id}/audit`),
};

export const orchestrationApi = {
  settings: () =>
    api.get<{ settings: OrchestrationSettings; states: Array<{ state: WorkflowState; label: string }> }>(
      '/orchestration/settings',
    ),
  updateSettings: (payload: OrchestrationSettingsUpdate) =>
    api.patch<{ settings: OrchestrationSettings }>('/orchestration/settings', payload),
  overview: () => api.get<OrchestrationOverview>('/orchestration/overview'),
  runs: (
    params: { status?: WorkflowRunStatus | ''; state?: WorkflowState | ''; incident_id?: string; limit?: number } = {},
  ) => api.get<{ items: WorkflowRun[]; total: number }>('/orchestration/runs', params),
  getRun: (id: string) => api.get<WorkflowRun>(`/orchestration/runs/${id}`),
  incidentWorkflow: (incidentId: string) =>
    api.get<{ workflow: WorkflowRun | null }>(`/orchestration/incidents/${incidentId}/workflow`),
  startForIncident: (incidentId: string) => api.post<WorkflowRun>(`/orchestration/incidents/${incidentId}/start`),
  advance: (id: string) => api.post<WorkflowRun>(`/orchestration/runs/${id}/advance`),
  retry: (id: string) => api.post<WorkflowRun>(`/orchestration/runs/${id}/retry`),
  cancel: (id: string, note?: string) =>
    api.post<WorkflowRun>(`/orchestration/runs/${id}/cancel`, { note: note ?? null }),
  tick: () =>
    api.post<{ tick_at: string; disabled: boolean; discovered: number; processed: number; results: unknown[] }>(
      '/orchestration/tick',
      {},
    ),
  deadLetters: (openOnly = true) =>
    api.get<{ items: WorkflowDeadLetter[]; total: number }>('/orchestration/dead-letters', { open_only: openOnly }),
  metrics: () => api.get<OrchestrationMetrics>('/orchestration/metrics'),
  health: () => api.get<OrchestrationHealth>('/orchestration/health'),
};

export const predictiveApi = {
  overview: () => api.get<PredictiveOverview>('/predictive/overview'),
  analyze: (lookback_days = 14) => api.post<AnalyzeResult>('/predictive/analyze', { lookback_days }),
  risks: (params: { status?: string; severity?: string; risk_type?: string; limit?: number } = {}) =>
    api.get<PredictiveRisk[]>('/predictive/risks', params),
  anomalies: (params: { limit?: number; verdict?: string } = {}) =>
    api.get<PredictiveAnomaly[]>('/predictive/anomalies', params),
  profiles: () => api.get<BehaviorProfile[]>('/predictive/profiles'),
  forecast: (targetId: string, metric: string, horizon_hours: number) =>
    api.get<ForecastResult>(`/predictive/targets/${targetId}/forecast`, { metric, horizon_hours }),
  capacity: () => api.get<CapacityForecast[]>('/predictive/capacity'),
  models: () => api.get<PredictiveModel[]>('/predictive/models'),
  evaluations: (limit = 10) => api.get<PredictiveEvaluation[]>('/predictive/evaluations', { limit }),
  drift: () => api.get<{ summary: PredictiveOverview['drift']; snapshots: DriftSnapshot[] }>('/predictive/drift'),
  evaluate: (name: string) => api.post<PredictiveEvaluation>(`/predictive/models/${name}/evaluate`, {}),
  feedback: (payload: { risk_id: string; label: string; note?: string }) =>
    api.post<PredictiveFeedback>('/predictive/feedback', { subject_type: 'risk', ...payload }),
};

export const twinApi = {
  overview: () => api.get<TwinOverview>('/twin/overview'),
  catalog: () => api.get<TwinCatalog>('/twin/catalog'),
  resources: () => api.get<TwinResource[]>('/twin/resources'),
  createResource: (payload: {
    name: string;
    kind: string;
    environment?: string;
    description?: string;
    location?: string;
    failure_domain?: string;
    capacity?: number;
    capacity_unit?: string;
    baseline_utilization?: number;
    criticality?: string;
    health?: string;
    service_id?: string | null;
    is_simulated?: boolean;
    attributes?: Record<string, unknown>;
  }) => api.post<TwinResource>('/twin/resources', payload),
  deleteResource: (id: string) => api.delete<void>(`/twin/resources/${id}`),
  syncResources: () =>
    api.post<{ targets_seen: number; resources_created: number; resources_updated: number }>(
      '/twin/resources/sync',
      {},
    ),
  dependencies: () => api.get<TwinDependency[]>('/twin/dependencies'),
  createDependency: (payload: {
    source_resource_id: string;
    target_resource_id: string;
    dependency_type: string;
    description?: string;
  }) => api.post<TwinDependency>('/twin/dependencies', payload),
  deleteDependency: (id: string) => api.delete<void>(`/twin/dependencies/${id}`),
  topology: () => api.get<TwinTopology>('/twin/topology'),
  impact: (targetId: string, targetType = 'resource') =>
    api.get<TwinImpact>('/twin/topology/impact', { target_id: targetId, target_type: targetType }),
  scenarios: () => api.get<SimulationScenario[]>('/twin/scenarios'),
  deleteScenario: (id: string) => api.delete<void>(`/twin/scenarios/${id}`),
  runSimulation: (payload: {
    fault_kind: string;
    target_type: string;
    target_id: string;
    parameters?: Record<string, number | string>;
    seed?: number;
    name?: string;
    save_as_scenario?: boolean;
    category?: string;
  }) => api.post<SimulationRun>('/twin/simulations', payload),
  simulations: (category?: string, limit = 30) =>
    api.get<SimulationRun[]>('/twin/simulations', { category, limit }),
  simulation: (id: string) => api.get<SimulationRun>(`/twin/simulations/${id}`),
  whatIf: (payload: {
    template?: string;
    fault_kind?: string;
    target_type?: string;
    target_id?: string;
    parameters?: Record<string, number | string>;
    seed?: number;
    persist?: boolean;
  }) => api.post<WhatIfResult>('/twin/what-if', payload),
  compareRemediation: (payload: {
    plan_ids?: string[];
    actions?: {
      action_type: string;
      target_service_id?: string | null;
      target_resource_id?: string | null;
      parameters?: Record<string, unknown>;
    }[];
    label?: string;
    fault_kind: string;
    target_type: string;
    target_id?: string;
    parameters?: Record<string, number | string>;
    seed?: number;
    persist?: boolean;
  }) => api.post<RemediationComparison>('/twin/remediation/compare', payload),
  capacity: (params: {
    growth_percent?: number;
    horizon_days?: number;
    additional_cpu_percent?: number;
    additional_memory_percent?: number;
    additional_disk_percent?: number;
    service_id?: string;
  } = {}) => api.get<CapacityReport>('/twin/capacity', params),
  runEvaluation: (seed = 42) => api.post<EvaluationRunResult>('/twin/evaluations/run', { seed }),
  evaluations: (limit = 100) => api.get<EvaluationRow[]>('/twin/evaluations', { limit }),
};

export const sreApi = {
  overview: () => api.get<SREOverview>('/sre/overview'),
  violations: (limit = 50) => api.get<SREViolation[]>('/sre/violations', { limit }),
  services: () => api.get<ServiceRisk[]>('/sre/risks/services'),
  recommendations: () => api.get<RecommendationItem[]>('/sre/recommendations'),
  listSLOs: (params: { status?: string; sli_type?: string; service_id?: string; limit?: number; offset?: number } = {}) =>
    api.get<Page<SLOListItem>>('/sre/slos', params),
  createSLO: (payload: SLOPayload) => api.post<SLO>('/sre/slos', payload),
  getSLO: (id: string) => api.get<SLODetail>(`/sre/slos/${id}`),
  updateSLO: (id: string, payload: Partial<SLOPayload>) => api.patch<SLO>(`/sre/slos/${id}`, payload),
  deleteSLO: (id: string) => api.delete<void>(`/sre/slos/${id}`),
  versions: (id: string, limit = 50) => api.get<SLOVersion[]>(`/sre/slos/${id}/versions`, { limit }),
  budget: (id: string) => api.get<BudgetResult>(`/sre/slos/${id}/budget`),
  history: (id: string, params: { limit?: number; offset?: number } = {}) =>
    api.get<BudgetSnapshot[]>(`/sre/slos/${id}/snapshots`, params),
  evaluate: (id: string) => api.post<EvaluationResult>(`/sre/slos/${id}/evaluate`, {}),
  recalculate: (id: string, start: string, end: string, step_hours = 1) =>
    api.post<RecalculateResult>(`/sre/slos/${id}/recalculate`, { start, end, step_hours }),
  alertHistory: (id: string, limit = 100) => api.get<SLOAlertTransition[]>(`/sre/slos/${id}/alert-history`, { limit }),
  burnHistory: (id: string, limit = 100) => api.get<BurnSample[]>(`/sre/slos/${id}/burn-history`, { limit }),
  incidents: (id: string) => api.get<SLOIncidentLink[]>(`/sre/slos/${id}/incidents`),
  incidentImpacts: (limit = 200) => api.get<IncidentImpactItem[]>('/sre/incident-impacts', { limit }),
  evaluateDue: () => api.post<EvaluateDueResult>('/sre/evaluate', {}),
  reports: (params: { report_type?: string; service_id?: string; limit?: number; offset?: number } = {}) =>
    api.get<Page<ReliabilityReport>>('/sre/reports', params),
  createReport: (payload: ReportPayload) => api.post<ReliabilityReport>('/sre/reports', payload),
  getReport: (id: string) => api.get<ReliabilityReport>(`/sre/reports/${id}`),
};



// ---------------------------------------------------------------------------
// Milestone 15: Incident Command Center (/command/*)
// ---------------------------------------------------------------------------

export function newIdempotencyKey(): string {
  const c = globalThis.crypto as Crypto | undefined;
  if (c && typeof c.randomUUID === 'function') return c.randomUUID();
  return `cmd-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export const commandApi = {
  overview: (signal?: AbortSignal) => api.get<CommandOverview>('/command/overview', undefined, signal),
  workspace: (incidentId: string, signal?: AbortSignal) =>
    api.get<CommandWorkspace>(`/command/incidents/${incidentId}/workspace`, undefined, signal),

  timeline: (
    incidentId: string,
    params: {
      event_type?: string;
      visibility?: string;
      pinned?: boolean;
      order?: 'asc' | 'desc';
      limit?: number;
      cursor?: string;
    } = {},
    signal?: AbortSignal,
  ) => api.get<TimelineListResponse>(`/command/incidents/${incidentId}/timeline`, params, signal),
  createTimelineEntry: (incidentId: string, payload: TimelineCreatePayload) =>
    api.post<TimelineEvent>(`/command/incidents/${incidentId}/timeline`, {
      ...payload,
      idempotency_key: payload.idempotency_key ?? newIdempotencyKey(),
    }),
  correctTimelineEntry: (
    incidentId: string,
    eventId: string,
    payload: { title?: string; body: string; visibility?: string },
  ) => api.post<TimelineEvent>(`/command/incidents/${incidentId}/timeline/${eventId}/corrections`, payload),
  pinTimelineEntry: (incidentId: string, eventId: string, pinned: boolean) =>
    api.post<TimelineEvent>(`/command/incidents/${incidentId}/timeline/${eventId}/pin`, { pinned }),
  exportTimeline: (incidentId: string, params: { format?: 'markdown' | 'json'; audience?: string } = {}) =>
    api.get<{ format: string; markdown?: string; entries?: TimelineEvent[] }>(
      `/command/incidents/${incidentId}/timeline/export`,
      params,
    ),

  roles: (incidentId: string, signal?: AbortSignal) =>
    api.get<CommandRolesState>(`/command/incidents/${incidentId}/roles`, undefined, signal),
  assignRole: (
    incidentId: string,
    payload: { role: CommandRole; user_id: string; scope?: string; notes?: string; reason?: string },
  ) =>
    api.post<CommandAssignment>(`/command/incidents/${incidentId}/roles`, {
      ...payload,
      idempotency_key: newIdempotencyKey(),
    }),
  releaseRole: (incidentId: string, assignmentId: string, reason?: string) =>
    api.post<CommandAssignment>(`/command/incidents/${incidentId}/roles/${assignmentId}/release`, { reason }),
  transferCommander: (
    incidentId: string,
    payload: { to_user_id: string; reason: string; notes?: string },
  ) => api.post<CommandAssignment>(`/command/incidents/${incidentId}/roles/transfer-commander`, payload),
  takeoverCommander: (incidentId: string, reason: string) =>
    api.post<CommandAssignment>(`/command/incidents/${incidentId}/roles/takeover`, { reason }),

  comments: (incidentId: string, includeInternal = true, signal?: AbortSignal) =>
    api.get<CommandComment[]>(`/command/incidents/${incidentId}/comments`, { include_internal: includeInternal }, signal),
  createComment: (
    incidentId: string,
    payload: { body: string; parent_id?: string | null; is_internal_note?: boolean; visibility?: string },
  ) =>
    api.post<CommandComment>(`/command/incidents/${incidentId}/comments`, {
      ...payload,
      idempotency_key: newIdempotencyKey(),
    }),

  escalationPolicies: (signal?: AbortSignal) =>
    api.get<EscalationPolicy[]>('/command/escalation-policies', undefined, signal),
  createEscalationPolicy: (payload: EscalationPolicyPayload) =>
    api.post<EscalationPolicy>('/command/escalation-policies', payload),
  updateEscalationPolicy: (policyId: string, payload: EscalationPolicyPayload) =>
    api.patch<EscalationPolicy>(`/command/escalation-policies/${policyId}`, payload),
  deleteEscalationPolicy: (policyId: string) => api.delete<void>(`/command/escalation-policies/${policyId}`),
  tickEscalations: () => api.post<EscalationTickResult>('/command/escalations/tick', {}),
  escalations: (incidentId: string, signal?: AbortSignal) =>
    api.get<IncidentEscalation[]>(`/command/incidents/${incidentId}/escalations`, undefined, signal),
  triggerEscalation: (incidentId: string, payload: { policy_id: string; reason?: string }) =>
    api.post<IncidentEscalation>(`/command/incidents/${incidentId}/escalations/trigger`, {
      ...payload,
      idempotency_key: newIdempotencyKey(),
    }),
  evaluateEscalations: (incidentId: string) =>
    api.post<{ triggered?: IncidentEscalation[]; escalations?: IncidentEscalation[] }>(
      `/command/incidents/${incidentId}/escalations/evaluate`,
      {},
    ),
  acknowledgeEscalation: (incidentId: string, escalationId: string, note = '') =>
    api.post<IncidentEscalation>(`/command/incidents/${incidentId}/escalations/${escalationId}/acknowledge`, {
      note,
    }),
  advanceEscalation: (incidentId: string, escalationId: string, reason = '') =>
    api.post<IncidentEscalation>(`/command/incidents/${incidentId}/escalations/${escalationId}/advance`, {
      reason,
    }),
  resolveEscalation: (incidentId: string, escalationId: string, reason = '') =>
    api.post<IncidentEscalation>(`/command/incidents/${incidentId}/escalations/${escalationId}/resolve`, {
      reason,
    }),
  cancelEscalation: (incidentId: string, escalationId: string, reason = '') =>
    api.post<IncidentEscalation>(`/command/incidents/${incidentId}/escalations/${escalationId}/cancel`, {
      reason,
    }),

  commsTemplates: (signal?: AbortSignal) =>
    api.get<CommunicationTemplate[]>('/command/comms/templates', undefined, signal),
  createCommsTemplate: (payload: {
    code: string;
    name: string;
    description?: string;
    category: CommunicationTemplate['category'];
    channel: CommunicationTemplate['channel'];
    subject_template: string;
    body_template: string;
    enabled?: boolean;
  }) => api.post<CommunicationTemplate>('/command/comms/templates', payload),
  updateCommsTemplate: (
    templateId: string,
    payload: Partial<
      Pick<
        CommunicationTemplate,
        'code' | 'name' | 'description' | 'category' | 'channel' | 'subject_template' | 'body_template' | 'enabled'
      >
    >,
  ) => api.patch<CommunicationTemplate>(`/command/comms/templates/${templateId}`, payload),
  deleteCommsTemplate: (templateId: string) => api.delete<void>(`/command/comms/templates/${templateId}`),
  communications: (incidentId: string, signal?: AbortSignal) =>
    api.get<IncidentCommunication[]>(`/command/incidents/${incidentId}/comms`, undefined, signal),
  createCommunication: (incidentId: string, payload: CommunicationCreatePayload) =>
    api.post<IncidentCommunication>(`/command/incidents/${incidentId}/comms`, {
      ...payload,
      idempotency_key: payload.idempotency_key ?? newIdempotencyKey(),
    }),
  updateCommunication: (
    commId: string,
    payload: { subject?: string; body?: string; audience?: string; category?: string; channel?: string },
  ) => api.patch<IncidentCommunication>(`/command/comms/${commId}`, payload),
  submitCommunication: (commId: string) =>
    api.post<IncidentCommunication>(`/command/comms/${commId}/submit`, {}),
  approveCommunication: (commId: string, note = '') =>
    api.post<IncidentCommunication>(`/command/comms/${commId}/approve`, { note }),
  rejectCommunication: (commId: string, reason: string) =>
    api.post<IncidentCommunication>(`/command/comms/${commId}/reject`, { reason }),
  sendCommunication: (commId: string, confirmExternal: boolean, note = '') =>
    api.post<IncidentCommunication>(`/command/comms/${commId}/send`, {
      confirm_external: confirmExternal,
      note,
    }),
  cancelCommunication: (commId: string) =>
    api.post<IncidentCommunication>(`/command/comms/${commId}/cancel`, {}),

  decisions: (incidentId: string, signal?: AbortSignal) =>
    api.get<CommandDecision[]>(`/command/incidents/${incidentId}/decisions`, undefined, signal),
  createDecision: (
    incidentId: string,
    payload: {
      title: string;
      rationale: string;
      impact?: string;
      alternatives?: unknown[];
      participants?: string[];
      review_at?: string | null;
    },
  ) =>
    api.post<CommandDecision>(`/command/incidents/${incidentId}/decisions`, {
      ...payload,
      idempotency_key: newIdempotencyKey(),
    }),
  updateDecisionStatus: (decisionId: string, status: 'accepted' | 'rejected', note = '') =>
    api.post<CommandDecision>(`/command/decisions/${decisionId}/status`, { status, note }),

  handovers: (incidentId: string, signal?: AbortSignal) =>
    api.get<IncidentHandover[]>(`/command/incidents/${incidentId}/handovers`, undefined, signal),
  createHandover: (
    incidentId: string,
    payload: {
      to_user_id: string;
      shift_summary: string;
      current_status?: string | null;
      outstanding_items?: string[] | null;
      next_actions?: string[] | null;
      risks?: string[] | null;
      notes?: string | null;
    },
  ) =>
    api.post<IncidentHandover>(`/command/incidents/${incidentId}/handovers`, {
      ...payload,
      idempotency_key: newIdempotencyKey(),
    }),
  acceptHandover: (handoverId: string) => api.post<IncidentHandover>(`/command/handovers/${handoverId}/accept`, {}),
  rejectHandover: (handoverId: string, reason: string) =>
    api.post<IncidentHandover>(`/command/handovers/${handoverId}/reject`, { reason }),
  cancelHandover: (handoverId: string) => api.post<IncidentHandover>(`/command/handovers/${handoverId}/cancel`, {}),

  postmortem: (incidentId: string, signal?: AbortSignal) =>
    api.get<IncidentPostmortem | null>(`/command/incidents/${incidentId}/postmortem`, undefined, signal),
  createPostmortem: (
    incidentId: string,
    payload: {
      generate?: boolean;
      title?: string;
      summary?: string;
      impact?: string;
      root_cause?: string;
      what_went_well?: string[];
      what_to_improve?: string[];
      blameless?: boolean;
    } = {},
  ) => api.post<IncidentPostmortem>(`/command/incidents/${incidentId}/postmortem`, payload),
  updatePostmortem: (
    postmortemId: string,
    payload: {
      title?: string;
      summary?: string;
      impact?: string;
      root_cause?: string;
      contributing_factors?: string[];
      detection_notes?: string;
      what_went_well?: string[];
      what_to_improve?: string[];
      blameless?: boolean;
      review_notes?: string;
    },
  ) => api.patch<IncidentPostmortem>(`/command/postmortems/${postmortemId}`, payload),
  submitPostmortem: (postmortemId: string) =>
    api.post<IncidentPostmortem>(`/command/postmortems/${postmortemId}/submit`, {}),
  approvePostmortem: (postmortemId: string, reviewNotes = '') =>
    api.post<IncidentPostmortem>(`/command/postmortems/${postmortemId}/approve`, { review_notes: reviewNotes }),
  rejectPostmortem: (postmortemId: string, reason: string) =>
    api.post<IncidentPostmortem>(`/command/postmortems/${postmortemId}/reject`, { reason }),
  publishPostmortem: (postmortemId: string) =>
    api.post<IncidentPostmortem>(`/command/postmortems/${postmortemId}/publish`, {}),
  addActionItem: (
    postmortemId: string,
    payload: {
      title: string;
      description?: string;
      owner_name?: string;
      due_date?: string | null;
      priority?: ActionItemPriority;
    },
  ) => api.post<PostmortemActionItem>(`/command/postmortems/${postmortemId}/action-items`, payload),
  updateActionItem: (
    itemId: string,
    payload: {
      title?: string;
      description?: string;
      owner_name?: string;
      due_date?: string | null;
      priority?: ActionItemPriority;
      status?: ActionItemStatus;
    },
  ) => api.patch<PostmortemActionItem>(`/command/action-items/${itemId}`, payload),

  audit: (params: { action?: string; limit?: number; offset?: number } = {}, signal?: AbortSignal) =>
    api.get<CommandAuditEvent[] | { items: CommandAuditEvent[]; total?: number }>('/command/audit', params, signal),
};
