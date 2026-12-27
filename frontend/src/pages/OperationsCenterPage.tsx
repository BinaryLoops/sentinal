import { useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Clock,
  Cpu,
  Gauge,
  GitBranch,
  Layers,
  Play,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Siren,
  XCircle,
} from 'lucide-react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { orchestrationApi } from '../api/endpoints';
import type { OrchestrationSettings, WorkflowRun } from '../api/types';
import { useAuth } from '../auth/AuthContext';
import {
  Badge,
  Button,
  ErrorNotice,
  Field,
  Input,
  LoadingState,
  Notice,
  PageHeader,
  Panel,
  RefreshButton,
  checkboxClass,
} from '../components/ui';
import { useResource } from '../hooks/useResource';
import { formatDateTime, formatRelative } from '../lib/format';
import {
  WORKFLOW_STATE_LABELS,
  WORKFLOW_STATE_TONES,
  WORKFLOW_STATUS_TONES,
  decisionReasons,
  formatAction,
  formatRate,
  formatSeconds,
  humanizeReason,
} from '../lib/orchestration';

function Kpi({
  label,
  value,
  hint,
  icon,
}: {
  label: string;
  value: string | number;
  hint?: string;
  icon?: React.ReactNode;
}) {
  return (
    <div className="min-w-0 rounded-xl border border-ink-700/80 bg-ink-850/80 p-3">
      <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
        {icon}
        <span className="truncate">{label}</span>
      </div>
      <p className="mt-1.5 text-xl font-semibold text-slate-50">{value}</p>
      {hint && <p className="mt-0.5 truncate text-[11px] text-slate-500">{hint}</p>}
    </div>
  );
}

function WorkflowRow({
  run,
  canOperate,
  busy,
  onRetry,
  onCancel,
}: {
  run: WorkflowRun;
  canOperate: boolean;
  busy: string | null;
  onRetry: (run: WorkflowRun) => void;
  onCancel: (run: WorkflowRun) => void;
}) {
  const reasons = decisionReasons(run.decision);
  const active = run.status === 'active';
  return (
    <li className="rounded-lg border border-ink-700/70 bg-ink-900/50 p-3">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={WORKFLOW_STATE_TONES[run.state]}>{run.state_label || WORKFLOW_STATE_LABELS[run.state]}</Badge>
        <Badge tone={WORKFLOW_STATUS_TONES[run.status]}>{run.status}</Badge>
        <span className="font-mono text-xs text-slate-400">{run.reference}</span>
        <Link
          to={`/incidents/${run.incident_id}`}
          className="min-w-0 truncate text-sm font-medium text-sky-300 hover:text-sky-200"
        >
          #{run.incident_number} {run.incident_title}
        </Link>
        {run.incident_severity && <Badge tone="neutral">{run.incident_severity.toUpperCase()}</Badge>}
        <span className="ml-auto text-[11px] text-slate-500" title={formatDateTime(run.created_at)}>
          priority {run.priority} · {formatRelative(run.created_at)}
        </span>
      </div>
      <p className="mt-1.5 text-xs text-slate-400">
        {run.service_name ?? 'No service'} · autonomy L{run.autonomy_level} ({run.autonomy_label}) · worst-case{' '}
        {run.attempts}/{run.max_attempts} attempts
      </p>
      {run.decision?.action && (
        <p className="mt-1 break-words text-xs text-slate-300">
          <span className="font-medium text-slate-200">{formatAction(String(run.decision.action))}:</span>{' '}
          {reasons[0] ?? 'No explanation recorded.'}
        </p>
      )}
      {reasons.length > 1 && (
        <ul className="mt-1 list-disc space-y-0.5 pl-5 text-[11px] leading-relaxed text-slate-400">
          {reasons.slice(1, 4).map((reason, index) => (
            <li key={index} className="break-words">
              {reason}
            </li>
          ))}
        </ul>
      )}
      {run.dead_letter_reason && (
        <p className="mt-1.5 inline-flex items-center gap-1 rounded-md border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-[11px] text-amber-100">
          <AlertTriangle className="h-3 w-3" aria-hidden="true" />
          {humanizeReason(run.dead_letter_reason)}
        </p>
      )}
      {canOperate && (active || run.dead_letter_reason) && (
        <div className="mt-2 flex flex-wrap gap-2">
          {run.dead_letter_reason && run.status !== 'active' && (
            <Button size="sm" variant="primary" onClick={() => onRetry(run)} loading={busy === `retry:${run.id}`}>
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              Retry
            </Button>
          )}
          {active && (
            <Button size="sm" variant="danger" onClick={() => onCancel(run)} loading={busy === `cancel:${run.id}`}>
              <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
              Cancel
            </Button>
          )}
        </div>
      )}
    </li>
  );
}

function SettingsPanel({
  settings,
  isAdmin,
  busy,
  onSave,
}: {
  settings: OrchestrationSettings;
  isAdmin: boolean;
  busy: boolean;
  onSave: (payload: {
    autonomy_level: number;
    enabled: boolean;
    max_concurrent_executions: number;
    min_rca_confidence: number;
    approval_wait_minutes: number;
  }) => void;
}) {
  const [autonomy, setAutonomy] = useState(settings.autonomy_level);
  const [enabled, setEnabled] = useState(settings.enabled);
  const [maxConcurrent, setMaxConcurrent] = useState(settings.max_concurrent_executions);
  const [minConfidence, setMinConfidence] = useState(settings.min_rca_confidence);
  const [approvalWait, setApprovalWait] = useState(settings.approval_wait_minutes);

  return (
    <Panel
      title={
        <span className="inline-flex items-center gap-1.5">
          <ShieldCheck className="h-4 w-4 text-accent-400" aria-hidden="true" />
          Autonomy and orchestration policy
        </span>
      }
      description="Deterministic gates: the orchestrator never exceeds the selected level and never bypasses the policy engine."
    >
      <div className="space-y-4">
        <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-5">
          {settings.autonomy_levels.map((level) => {
            const active = (isAdmin ? autonomy : settings.autonomy_level) === level.level;
            return (
              <label
                key={level.level}
                className={
                  active
                    ? 'cursor-pointer rounded-lg border border-sky-400/60 bg-sky-500/10 p-3 ring-1 ring-sky-400/30'
                    : 'cursor-pointer rounded-lg border border-ink-700/80 bg-ink-900/40 p-3 hover:border-ink-600'
                }
              >
                <input
                  type="radio"
                  name="autonomy-level"
                  className="sr-only"
                  checked={active}
                  disabled={!isAdmin}
                  onChange={() => setAutonomy(level.level)}
                />
                <p className="text-xs font-semibold text-slate-100">
                  L{level.level} · {level.label}
                </p>
                <p className="mt-1 text-[11px] leading-relaxed text-slate-400">{level.description}</p>
              </label>
            );
          })}
        </div>

        {isAdmin ? (
          <form
            className="space-y-3"
            onSubmit={(event) => {
              event.preventDefault();
              onSave({
                autonomy_level: autonomy,
                enabled,
                max_concurrent_executions: Math.max(1, maxConcurrent),
                min_rca_confidence: Math.min(1, Math.max(0, minConfidence)),
                approval_wait_minutes: Math.max(0, approvalWait),
              });
            }}
          >
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <Field label="Max concurrent executions" htmlFor="orch-max-concurrent">
                <Input
                  id="orch-max-concurrent"
                  type="number"
                  min={1}
                  max={50}
                  value={maxConcurrent}
                  onChange={(event) => setMaxConcurrent(Number(event.target.value))}
                />
              </Field>
              <Field label="Minimum RCA confidence" htmlFor="orch-min-confidence">
                <Input
                  id="orch-min-confidence"
                  type="number"
                  step="0.05"
                  min={0}
                  max={1}
                  value={minConfidence}
                  onChange={(event) => setMinConfidence(Number(event.target.value))}
                />
              </Field>
              <Field label="Approval wait (minutes)" htmlFor="orch-approval-wait">
                <Input
                  id="orch-approval-wait"
                  type="number"
                  min={0}
                  value={approvalWait}
                  onChange={(event) => setApprovalWait(Number(event.target.value))}
                />
              </Field>
              <div className="flex items-end pb-1">
                <label className="inline-flex items-center gap-2 text-sm text-slate-300">
                  <input
                    type="checkbox"
                    className={checkboxClass}
                    checked={enabled}
                    onChange={(event) => setEnabled(event.target.checked)}
                  />
                  Orchestrator enabled
                </label>
              </div>
            </div>
            <Button type="submit" variant="primary" size="sm" loading={busy}>
              Save autonomy settings
            </Button>
          </form>
        ) : (
          <p className="text-xs text-slate-400">
            Current autonomy: L{settings.autonomy_level} ({settings.autonomy_label}) · max {settings.max_concurrent_executions}{' '}
            concurrent execution(s) · minimum RCA confidence {settings.min_rca_confidence} · approval wait{' '}
            {settings.approval_wait_minutes} min. Only administrators can change these settings.
          </p>
        )}
      </div>
    </Panel>
  );
}

export default function OperationsCenterPage() {
  const { user } = useAuth();
  const overview = useResource(() => orchestrationApi.overview(), [], { refreshMs: 10000 });
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const isAdmin = user?.role === 'admin';
  const canOperate = user?.role === 'admin' || user?.role === 'operator';
  const data = overview.data;

  async function reload(silent = true) {
    await overview.reload({ silent });
  }

  async function saveSettings(payload: {
    autonomy_level: number;
    enabled: boolean;
    max_concurrent_executions: number;
    min_rca_confidence: number;
    approval_wait_minutes: number;
  }) {
    setBusy('settings');
    setError(null);
    setNotice(null);
    try {
      const response = await orchestrationApi.updateSettings(payload);
      setNotice(`Autonomy saved: L${response.settings.autonomy_level} (${response.settings.autonomy_label}).`);
      await reload();
    } catch (caught) {
      setError(toApiError(caught));
    } finally {
      setBusy(null);
    }
  }

  async function act(kind: 'tick' | 'retry' | 'cancel', run?: WorkflowRun) {
    setBusy(run ? `${kind}:${run.id}` : kind);
    setError(null);
    setNotice(null);
    try {
      if (kind === 'tick') {
        const result = await orchestrationApi.tick();
        setNotice(
          result.disabled
            ? 'Orchestrator is disabled; nothing was processed.'
            : `Tick processed ${result.processed} workflow(s) and discovered ${result.discovered} new incident(s).`,
        );
      } else if (kind === 'retry' && run) {
        await orchestrationApi.retry(run.id);
        setNotice(`${run.reference} resumed from its dead letter and advanced.`);
      } else if (kind === 'cancel' && run) {
        await orchestrationApi.cancel(run.id, 'Cancelled from Operations Center');
        setNotice(`${run.reference} cancelled.`);
      }
      await reload();
    } catch (caught) {
      setError(toApiError(caught));
    } finally {
      setBusy(null);
    }
  }

  if (overview.loading && !data) return <LoadingState label="Loading operations center…" />;
  if (overview.error && !data) {
    return <ErrorNotice error={overview.error} title="Could not load operations center" onRetry={() => void reload(false)} />;
  }
  if (!data) return null;

  const { settings, overview: live, metrics, health } = data;
  const totals = metrics.totals;

  return (
    <div className="space-y-5">
      <PageHeader
        title="Operations Center"
        description="Autonomous incident operations: durable workflows, deterministic decisions, escalations, automation health and post-incident outcomes."
        actions={
          <>
            {isAdmin && (
              <Button size="sm" variant="secondary" onClick={() => void act('tick')} loading={busy === 'tick'}>
                <Play className="h-3.5 w-3.5" aria-hidden="true" />
                Run orchestrator pass
              </Button>
            )}
            <RefreshButton onClick={() => void reload()} busy={overview.refreshing} />
          </>
        }
      />

      {error && <ErrorNotice error={error} />}
      {notice && <Notice tone="success">{notice}</Notice>}

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-6">
        <Kpi
          label="Orchestrator health"
          value={health.status === 'healthy' ? 'Healthy' : 'Attention'}
          hint={health.issues[0] ?? (health.worker_running ? 'Worker running' : 'Worker idle (started with the API)')}
          icon={<CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />}
        />
        <Kpi
          label="Active workflows"
          value={totals.active}
          hint={`${metrics.queue.depth} in queue · ${metrics.queue.due_now} due now`}
          icon={<Activity className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />}
        />
        <Kpi
          label="Awaiting approval"
          value={live.awaiting_approval.length}
          hint="Human decision required by policy"
          icon={<Clock className="h-3.5 w-3.5 text-amber-400" aria-hidden="true" />}
        />
        <Kpi
          label="Escalations"
          value={totals.escalations}
          hint={`${totals.open_dead_letters} open dead letter(s)`}
          icon={<Siren className="h-3.5 w-3.5 text-orange-400" aria-hidden="true" />}
        />
        <Kpi
          label="Completion rate"
          value={formatRate(metrics.rates.completion_rate)}
          hint={`${totals.completed} completed of ${totals.finished} finished`}
          icon={<CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />}
        />
        <Kpi
          label="Last worker pass"
          value={health.last_tick_at ? formatRelative(health.last_tick_at) : 'Not yet'}
          hint={`${health.tick_count} pass(es) · ${health.overdue_workflows} overdue`}
          icon={<Cpu className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />}
        />
      </div>

      {settings && <SettingsPanel settings={settings} isAdmin={isAdmin} busy={busy === 'settings'} onSave={(payload) => void saveSettings(payload)} />}

      {health.issues.length > 0 && (
        <Notice tone="warning">
          <ul className="list-disc space-y-1 pl-4">
            {health.issues.map((issue, index) => (
              <li key={index}>{issue}</li>
            ))}
          </ul>
        </Notice>
      )}

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.45fr)_minmax(0,1fr)]">
        <div className="space-y-4">
          <Panel
            title={
              <span className="inline-flex items-center gap-1.5">
                <GitBranch className="h-4 w-4 text-accent-400" aria-hidden="true" />
                Active workflows ({live.active_workflows.length})
              </span>
            }
            description="Ordered by priority (severity, service tier, incident age)."
          >
            {live.active_workflows.length === 0 ? (
              <p className="text-sm text-slate-400">No active workflows. Active incidents are picked up automatically on the next pass.</p>
            ) : (
              <ul className="space-y-2">
                {live.active_workflows.map((run) => (
                  <WorkflowRow key={run.id} run={run} canOperate={canOperate} busy={busy} onRetry={(r) => void act('retry', r)} onCancel={(r) => void act('cancel', r)} />
                ))}
              </ul>
            )}
          </Panel>

          <Panel
            title={
              <span className="inline-flex items-center gap-1.5">
                <AlertTriangle className="h-4 w-4 text-orange-400" aria-hidden="true" />
                Requires attention ({live.requires_attention.length})
              </span>
            }
            description="Escalated or failed workflows with preserved evidence; resume from the dead letter after fixing the cause."
          >
            {live.requires_attention.length === 0 ? (
              <p className="text-sm text-slate-400">Nothing is waiting for a human operator right now.</p>
            ) : (
              <ul className="space-y-2">
                {live.requires_attention.map((run) => (
                  <WorkflowRow key={run.id} run={run} canOperate={canOperate} busy={busy} onRetry={(r) => void act('retry', r)} onCancel={(r) => void act('cancel', r)} />
                ))}
              </ul>
            )}
          </Panel>
        </div>

        <div className="space-y-4">
          <Panel
            title={
              <span className="inline-flex items-center gap-1.5">
                <Gauge className="h-4 w-4 text-accent-400" aria-hidden="true" />
                Automation performance
              </span>
            }
          >
            <dl className="grid grid-cols-2 gap-3 text-sm">
              <div>
                <dt className="text-[11px] uppercase tracking-wider text-slate-400">Automation rate</dt>
                <dd className="mt-0.5 font-semibold text-slate-100">{formatRate(metrics.rates.automation_rate)}</dd>
              </div>
              <div>
                <dt className="text-[11px] uppercase tracking-wider text-slate-400">Failure rate</dt>
                <dd className="mt-0.5 font-semibold text-slate-100">{formatRate(metrics.rates.failure_rate)}</dd>
              </div>
              <div>
                <dt className="text-[11px] uppercase tracking-wider text-slate-400">Escalation rate</dt>
                <dd className="mt-0.5 font-semibold text-slate-100">{formatRate(metrics.rates.escalation_rate)}</dd>
              </div>
              <div>
                <dt className="text-[11px] uppercase tracking-wider text-slate-400">Avg workflow</dt>
                <dd className="mt-0.5 font-semibold text-slate-100">{formatSeconds(metrics.durations.workflow_avg_seconds)}</dd>
              </div>
              <div>
                <dt className="text-[11px] uppercase tracking-wider text-slate-400">Retries</dt>
                <dd className="mt-0.5 font-semibold text-slate-100">{totals.retries}</dd>
              </div>
              <div>
                <dt className="text-[11px] uppercase tracking-wider text-slate-400">Rollbacks requested</dt>
                <dd className="mt-0.5 font-semibold text-slate-100">{totals.rollbacks_requested}</dd>
              </div>
            </dl>
            <div className="mt-4 border-t border-ink-700/70 pt-3">
              <p className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400">Stage latencies</p>
              <ul className="space-y-1 text-xs text-slate-300">
                <li className="flex justify-between gap-3"><span>Investigation</span><span>{formatSeconds(metrics.latencies.investigation_seconds)}</span></li>
                <li className="flex justify-between gap-3"><span>Planning</span><span>{formatSeconds(metrics.latencies.planning_seconds)}</span></li>
                <li className="flex justify-between gap-3"><span>Approval wait</span><span>{formatSeconds(metrics.latencies.approval_wait_seconds)}</span></li>
                <li className="flex justify-between gap-3"><span>Execution</span><span>{formatSeconds(metrics.latencies.execution_seconds)}</span></li>
                <li className="flex justify-between gap-3"><span>Verification</span><span>{formatSeconds(metrics.latencies.verification_seconds)}</span></li>
              </ul>
            </div>
            <div className="mt-3 border-t border-ink-700/70 pt-3 text-xs text-slate-400">
              <p className="inline-flex items-center gap-1.5">
                <Layers className="h-3.5 w-3.5" aria-hidden="true" />
                Coordination: {metrics.coordination.active_runs} active · {metrics.coordination.shared_root_cause_groups} shared-root-cause group(s) ·{' '}
                {metrics.coordination.execution_concurrency} executing
              </p>
            </div>
          </Panel>

          <Panel
            title={
              <span className="inline-flex items-center gap-1.5">
                <RefreshCw className="h-4 w-4 text-accent-400" aria-hidden="true" />
                Recent automation activity
              </span>
            }
            description={`${metrics.activity.transitions_24h} transition(s) in the last 24 hours.`}
          >
            {live.recent_activity.length === 0 ? (
              <p className="text-sm text-slate-400">No workflow transitions recorded yet.</p>
            ) : (
              <ol className="space-y-2">
                {live.recent_activity.slice(0, 14).map((transition) => (
                  <li key={transition.id} className="rounded-lg border border-ink-700/70 bg-ink-900/50 px-3 py-2 text-xs">
                    <div className="flex flex-wrap items-center gap-2">
                      <Link
                        to={`/incidents/${transition.incident_id}`}
                        className="min-w-0 truncate font-medium text-sky-300 hover:text-sky-200"
                      >
                        {transition.run_reference} · #{transition.incident_number} {transition.incident_title}
                      </Link>
                      <span className="ml-auto text-[11px] text-slate-500" title={formatDateTime(transition.created_at)}>
                        {formatRelative(transition.created_at)}
                      </span>
                    </div>
                    <p className="mt-1 text-slate-300">
                      {transition.from_state ? `${WORKFLOW_STATE_LABELS[transition.from_state]} → ` : 'Created · '}
                      <span className="font-medium">{WORKFLOW_STATE_LABELS[transition.to_state]}</span>{' '}
                      <Badge tone="neutral">{formatAction(transition.action)}</Badge>
                    </p>
                    <p className="mt-0.5 text-[11px] text-slate-500">{transition.actor_email}</p>
                  </li>
                ))}
              </ol>
            )}
          </Panel>
        </div>
      </div>
    </div>
  );
}
