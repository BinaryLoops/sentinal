import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';

import { toApiError } from '../../api/client';
import { incidentsApi, remediationApi, sreApi } from '../../api/endpoints';
import type {
  IncidentImpactItem,
  IncidentIntelligence,
  Investigation,
  RemediationPlan,
} from '../../api/types';
import { formatDateTime, formatPercent } from '../../lib/format';
import { Badge, EmptyState, ErrorNotice, LoadingState, Panel } from '../ui';
import type { CommandPanelProps } from './shared';

interface ContextData {
  intelligence: IncidentIntelligence | null;
  investigations: Investigation[];
  plans: RemediationPlan[];
  impacts: IncidentImpactItem[];
}

export default function ContextPanel({ workspace }: CommandPanelProps) {
  const incidentId = workspace.incident.id;
  const [data, setData] = useState<ContextData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ReturnType<typeof toApiError> | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [intel, inv, plans, impacts] = await Promise.all([
        incidentsApi.intelligence(incidentId).catch(() => null),
        incidentsApi.investigations(incidentId).catch(() => [] as Investigation[]),
        remediationApi
          .incidentPlans(incidentId)
          .then((page) => page.items)
          .catch(() => [] as RemediationPlan[]),
        sreApi.incidentImpacts(200).catch(() => [] as IncidentImpactItem[]),
      ]);
      setData({
        intelligence: intel,
        investigations: inv,
        plans,
        impacts: impacts.filter((i) => i.incident_id === incidentId),
      });
    } catch (err) {
      setError(toApiError(err));
    } finally {
      setLoading(false);
    }
  }, [incidentId]);

  useEffect(() => {
    void load();
  }, [load]);

  if (loading && !data) return <LoadingState label="Loading investigation, remediation and SLO context…" />;
  if (error && !data) {
    return <ErrorNotice error={error} title="Could not load incident context" onRetry={() => void load()} />;
  }
  if (!data) return null;

  const latest = data.investigations[0] ?? null;
  const intelligence = data.intelligence;

  return (
    <div className="space-y-4">
      <Panel
        title="Investigation and RCA context"
        description="Latest investigation findings and ranked root-cause candidates for this incident."
        actions={
          <Link to={`/incidents/${incidentId}`} className="text-xs font-medium text-sky-300 hover:text-sky-200">
            Open incident detail
          </Link>
        }
      >
        {!intelligence && !latest ? (
          <EmptyState
            title="No investigation context yet"
            description="Root-cause candidates appear here once an investigation has run for this incident."
          />
        ) : (
          <div className="space-y-3">
            {intelligence && (
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <Badge tone="info">Investigation: {intelligence.investigation_status}</Badge>
                {intelligence.confidence !== null && (
                  <Badge tone="neutral">Confidence: {formatPercent(intelligence.confidence, 1)}</Badge>
                )}
                <span className="text-[11px] text-slate-400">
                  {intelligence.investigation_count} investigation{intelligence.investigation_count === 1 ? '' : 's'} ·
                  generated {formatDateTime(intelligence.generated_at)}
                </span>
              </div>
            )}
            {latest && (
              <div className="rounded-lg border border-ink-700/70 bg-ink-850/60 p-3">
                <p className="text-xs text-slate-200">{latest.summary}</p>
                {latest.likely_root_cause && (
                  <p className="mt-1 text-xs text-slate-300">
                    <span className="text-slate-400">Likely root cause:</span> {latest.likely_root_cause}
                  </p>
                )}
                <p className="mt-1 text-[11px] text-slate-500">
                  Trigger: {latest.trigger} · provider {latest.provider}
                  {latest.model ? ` / ${latest.model}` : ''} · {formatDateTime(latest.created_at)}
                </p>
              </div>
            )}
            {intelligence && intelligence.root_causes.length > 0 && (
              <ul className="space-y-2">
                {intelligence.root_causes.slice(0, 5).map((candidate) => (
                  <li key={candidate.id} className="rounded-lg border border-ink-700/70 px-3 py-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge tone="accent">{candidate.category}</Badge>
                      <span className="text-xs font-medium text-slate-100">{candidate.hypothesis}</span>
                      <span className="ml-auto text-[11px] text-slate-400">
                        confidence {formatPercent(candidate.confidence, 1)}
                      </span>
                    </div>
                    <p className="mt-1 text-[11px] text-slate-400">{candidate.rationale}</p>
                  </li>
                ))}
              </ul>
            )}
            {intelligence && intelligence.missing_information.length > 0 && (
              <p className="text-[11px] text-amber-200">
                Missing information: {intelligence.missing_information.join('; ')}
              </p>
            )}
          </div>
        )}
      </Panel>

      <Panel
        title="Remediation, approval and recovery status"
        description="Plans linked to this incident with their approval decisions and execution results."
        actions={
          <Link to="/remediation" className="text-xs font-medium text-sky-300 hover:text-sky-200">
            Open remediation
          </Link>
        }
      >
        <div className="mb-3 rounded-lg border border-ink-700/70 px-3 py-2 text-xs">
          <span className="text-slate-400">Incident recovery:</span>{' '}
          <span className="text-slate-200">{workspace.incident.status.replace('_', ' ')}</span>
          {workspace.incident.resolved_at ? ` · resolved ${formatDateTime(workspace.incident.resolved_at)}` : ''}
          {workspace.incident.resolution_summary ? ` · ${workspace.incident.resolution_summary}` : ''}
        </div>
        {data.plans.length === 0 ? (
          <p className="text-xs text-slate-400">No remediation plans are linked to this incident.</p>
        ) : (
          <ul className="space-y-2">
            {data.plans.map((plan) => (
              <li key={plan.id} className="rounded-lg border border-ink-700/70 bg-ink-850/60 p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-[11px] text-slate-400">{plan.reference}</span>
                  <Badge tone={planStatusTone(plan.status)}>{plan.status.replace(/_/g, ' ')}</Badge>
                  <Badge tone={plan.risk_level === 'critical' || plan.risk_level === 'high' ? 'danger' : 'info'}>
                    risk: {plan.risk_level}
                  </Badge>
                  <span className="text-sm font-medium text-slate-100">{plan.title}</span>
                </div>
                <p className="mt-1 text-[11px] text-slate-400">
                  Approval:{' '}
                  {plan.approval
                    ? `${plan.approval.status.replace(/_/g, ' ')}${plan.approval.decided_at ? ` ${formatDateTime(plan.approval.decided_at)}` : ''}`
                    : 'not requested'}
                  {plan.approved_at ? ` · approved ${formatDateTime(plan.approved_at)}` : ''}
                  {plan.rejected_at ? ` · rejected ${formatDateTime(plan.rejected_at)}` : ''}
                  {plan.decision_note ? ` · ${plan.decision_note}` : ''}
                </p>
                {plan.executions.length > 0 && (
                  <ul className="mt-1.5 space-y-1">
                    {plan.executions.map((exec) => (
                      <li key={exec.id} className="text-[11px] text-slate-400">
                        <Badge tone={exec.status === 'succeeded' ? 'success' : 'danger'}>{exec.status}</Badge>{' '}
                        {exec.adapter}
                        {exec.simulated ? ' (simulated)' : ''} · started {formatDateTime(exec.started_at)}
                        {exec.finished_at ? ` · finished ${formatDateTime(exec.finished_at)}` : ''}
                        {exec.error_message ? ` · ${exec.error_message}` : ''}
                      </li>
                    ))}
                  </ul>
                )}
              </li>
            ))}
          </ul>
        )}
      </Panel>

      <Panel
        title="SLO impact"
        description="Service level objectives linked to this incident and their recorded impact."
      >
        {data.impacts.length === 0 ? (
          <p className="text-xs text-slate-400">
            {workspace.slo_link_count > 0
              ? `${workspace.slo_link_count} SLO link(s) recorded for this incident; impact details are not available.`
              : 'No SLOs are linked to this incident.'}
          </p>
        ) : (
          <ul className="space-y-2">
            {data.impacts.map((impact) => (
              <li key={impact.link.id} className="rounded-lg border border-ink-700/70 px-3 py-2">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={impact.link.threatens_objective ? 'danger' : 'info'}>
                    {impact.link.status.replace(/_/g, ' ')}
                  </Badge>
                  <span className="text-xs font-medium text-slate-100">{impact.slo_name}</span>
                  {impact.link.threatens_objective && (
                    <span className="text-[11px] text-rose-300">{impact.link.threat_reason}</span>
                  )}
                </div>
                <p className="mt-1 text-[11px] text-slate-400">
                  Impact {impact.link.impact_minutes} min ({formatDateTime(impact.link.impact_started_at)}
                  {impact.link.impact_ended_at ? ` → ${formatDateTime(impact.link.impact_ended_at)}` : ', ongoing'})
                  {' · '}estimated budget impact {impact.link.estimated_budget_minutes} min
                  {impact.link.budget_impact_percent !== null
                    ? ` (${impact.link.budget_impact_percent.toFixed(1)}%)`
                    : ''}
                  {impact.link.sli_percent !== null ? ` · SLI ${impact.link.sli_percent.toFixed(2)}%` : ''}
                  {impact.link.peak_burn_rate !== null ? ` · peak burn ${impact.link.peak_burn_rate.toFixed(2)}x` : ''}
                </p>
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </div>
  );
}

function planStatusTone(status: string) {
  if (status === 'completed' || status === 'executed' || status === 'succeeded') return 'success';
  if (status === 'rejected' || status === 'failed' || status === 'cancelled') return 'danger';
  if (status === 'pending_approval' || status === 'approved') return 'warning';
  return 'neutral';
}
