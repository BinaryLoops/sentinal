import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Activity, ArrowRight, GitBranch, Play, RotateCcw, XCircle } from 'lucide-react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { orchestrationApi } from '../api/endpoints';
import type { WorkflowRun } from '../api/types';
import { useAuth } from '../auth/AuthContext';
import { useResource } from '../hooks/useResource';
import { formatDateTime, formatRelative } from '../lib/format';
import {
  ACTIVE_PIPELINE,
  WORKFLOW_STATE_LABELS,
  WORKFLOW_STATE_TONES,
  WORKFLOW_STATUS_TONES,
  decisionReasons,
  formatAction,
  formatSeconds,
  humanizeReason,
  visitedStates,
} from '../lib/orchestration';
import { Badge, Button, ErrorNotice, LoadingState, Notice, Panel, RefreshButton } from './ui';

function Pipeline({ run }: { run: WorkflowRun }) {
  const seen = visitedStates(run);
  const terminalNegative = run.state === 'failed' || run.state === 'escalated' || run.state === 'cancelled';
  const steps = terminalNegative ? [...ACTIVE_PIPELINE.slice(0, Math.max(1, ACTIVE_PIPELINE.indexOf(seen[seen.length - 1]) + 1)), run.state] : ACTIVE_PIPELINE;
  const uniqueSteps = steps.filter((step, index) => steps.indexOf(step) === index);
  return (
    <ol className="flex flex-wrap gap-1.5" aria-label="Workflow progress">
      {uniqueSteps.map((step) => {
        const visited = seen.includes(step);
        const current = run.state === step;
        return (
          <li key={step} className="min-w-0">
            <span
              className={
                current
                  ? 'inline-flex items-center rounded-full border border-sky-400/60 bg-sky-500/15 px-2 py-0.5 text-[11px] font-medium text-sky-100'
                  : visited
                    ? 'inline-flex items-center rounded-full border border-ink-600 bg-ink-800 px-2 py-0.5 text-[11px] text-slate-300'
                    : 'inline-flex items-center rounded-full border border-ink-700/70 px-2 py-0.5 text-[11px] text-slate-500'
              }
            >
              {WORKFLOW_STATE_LABELS[step]}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

function RunSummary({ run }: { run: WorkflowRun }) {
  const reasons = decisionReasons(run.decision);
  const report = run.report;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={WORKFLOW_STATE_TONES[run.state]}>{run.state_label || WORKFLOW_STATE_LABELS[run.state]}</Badge>
        <Badge tone={WORKFLOW_STATUS_TONES[run.status]}>{run.status}</Badge>
        <span className="text-xs text-slate-400">
          {run.reference} · autonomy L{run.autonomy_level} ({run.autonomy_label})
        </span>
      </div>
      <Pipeline run={run} />
      {run.decision?.action && (
        <div className="rounded-lg border border-ink-700/80 bg-ink-900/60 p-3">
          <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">Latest decision</p>
          <p className="mt-1 text-sm font-medium text-slate-100">{formatAction(String(run.decision.action))}</p>
          {reasons.length > 0 && (
            <ul className="mt-2 list-disc space-y-1 pl-5 text-xs leading-relaxed text-slate-300">
              {reasons.map((reason, index) => (
                <li key={index} className="break-words">
                  {reason}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {run.last_error && (
        <p className="break-words rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
          Last error: {run.last_error}
        </p>
      )}
      {report && (
        <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3 text-xs text-emerald-100">
          <p className="font-semibold">Post-incident report available</p>
          <p className="mt-1 text-emerald-100/85">
            {report.automation && (report.automation as { autonomous?: boolean }).autonomous
              ? 'Completed without human decisions.'
              : 'Completed with recorded human decisions.'}{' '}
            Workflow duration: {formatSeconds((report.workflow as { duration_seconds?: number } | undefined)?.duration_seconds)}.
          </p>
        </div>
      )}
    </div>
  );
}

export default function WorkflowPanel({
  incidentId,
  onChanged,
}: {
  incidentId: string;
  onChanged?: () => void;
}) {
  const { user } = useAuth();
  const workflow = useResource(() => orchestrationApi.incidentWorkflow(incidentId), [incidentId], {
    refreshMs: 20000,
  });
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const canOperate = user?.role === 'admin' || user?.role === 'operator';
  const run = workflow.data?.workflow ?? null;

  async function act(kind: 'start' | 'advance' | 'retry' | 'cancel') {
    setBusy(kind);
    setError(null);
    setNotice(null);
    try {
      if (kind === 'start') await orchestrationApi.startForIncident(incidentId);
      else if (kind === 'advance' && run) await orchestrationApi.advance(run.id);
      else if (kind === 'retry' && run) await orchestrationApi.retry(run.id);
      else if (kind === 'cancel' && run) await orchestrationApi.cancel(run.id, 'Cancelled from incident workspace');
      setNotice(
        kind === 'start'
          ? 'Workflow started and advanced as far as the current autonomy level allows.'
          : kind === 'advance'
            ? 'Workflow advanced.'
            : kind === 'retry'
              ? 'Workflow resumed from its dead letter.'
              : 'Workflow cancelled.',
      );
      await workflow.reload({ silent: true });
      onChanged?.();
    } catch (caught) {
      setError(toApiError(caught));
    } finally {
      setBusy(null);
    }
  }

  const active = run?.status === 'active';
  const canRetry = run !== null && (run.state === 'escalated' || run.state === 'failed') && run.dead_letter_reason !== null;

  return (
    <Panel
      title={
        <span className="inline-flex items-center gap-1.5">
          <GitBranch className="h-4 w-4 text-accent-400" aria-hidden="true" />
          Autonomous operations workflow
        </span>
      }
      description="Durable state machine driven by the deterministic orchestrator; every transition is recorded."
      actions={
        <>
          {run && <Link to="/operations" className="text-xs font-medium text-sky-300 hover:text-sky-200">Operations Center</Link>}
          <RefreshButton onClick={() => void workflow.reload({ silent: true })} busy={workflow.refreshing} />
        </>
      }
    >
      {workflow.loading && !workflow.data && <LoadingState label="Loading workflow…" />}
      {workflow.error && !workflow.data && (
        <ErrorNotice error={workflow.error} title="Could not load workflow" onRetry={() => void workflow.reload()} />
      )}
      {workflow.data && (
        <div className="space-y-4">
          {error && <ErrorNotice error={error} />}
          {notice && <Notice tone="success">{notice}</Notice>}

          {!run && (
            <div className="space-y-3">
              <p className="text-sm text-slate-400">
                No workflow has been started for this incident yet. The orchestrator also picks up active incidents
                automatically on its next pass.
              </p>
              {canOperate && (
                <Button variant="primary" size="sm" onClick={() => void act('start')} loading={busy === 'start'}>
                  <Play className="h-3.5 w-3.5" aria-hidden="true" />
                  Start workflow
                </Button>
              )}
            </div>
          )}

          {run && (
            <>
              <RunSummary run={run} />

              {canOperate && (
                <div className="flex flex-wrap gap-2">
                  {active && (
                    <Button size="sm" variant="secondary" onClick={() => void act('advance')} loading={busy === 'advance'}>
                      <Activity className="h-3.5 w-3.5" aria-hidden="true" />
                      Advance now
                    </Button>
                  )}
                  {canRetry && (
                    <Button size="sm" variant="primary" onClick={() => void act('retry')} loading={busy === 'retry'}>
                      <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                      Retry from dead letter
                    </Button>
                  )}
                  {active && (
                    <Button size="sm" variant="danger" onClick={() => void act('cancel')} loading={busy === 'cancel'}>
                      <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
                      Cancel workflow
                    </Button>
                  )}
                </div>
              )}

              {run.dead_letters && run.dead_letters.length > 0 && (
                <div className="space-y-2">
                  <h3 className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">Dead letters</h3>
                  {run.dead_letters.map((item) => (
                    <div
                      key={item.id}
                      className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-100"
                    >
                      <p className="font-medium">
                        {humanizeReason(item.reason)} in {WORKFLOW_STATE_LABELS[item.state] ?? item.state} · attempts {item.attempts}
                      </p>
                      <p className="mt-0.5 text-amber-100/80">
                        {item.resolved_at
                          ? `Resolved ${formatDateTime(item.resolved_at)}${item.resolved_by ? ` by ${item.resolved_by}` : ''}`
                          : `Waiting since ${formatDateTime(item.created_at)}`}
                      </p>
                    </div>
                  ))}
                </div>
              )}

              <div>
                <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  Transition timeline ({run.timeline?.length ?? 0})
                </h3>
                <ol className="space-y-2">
                  {(run.timeline ?? []).map((transition) => {
                    const reasons = Array.isArray(transition.detail?.reasons) ? transition.detail.reasons : [];
                    return (
                      <li key={transition.id} className="rounded-lg border border-ink-700/70 bg-ink-900/50 px-3 py-2">
                        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
                          <span className="font-mono text-[11px] text-slate-500">#{transition.sequence}</span>
                          <span className="text-slate-300">
                            {transition.from_state ? WORKFLOW_STATE_LABELS[transition.from_state] : 'New'}
                            <ArrowRight className="mx-1 inline h-3 w-3 text-slate-500" aria-hidden="true" />
                            {WORKFLOW_STATE_LABELS[transition.to_state]}
                          </span>
                          <Badge tone="neutral">{formatAction(transition.action)}</Badge>
                          <span className="ml-auto text-slate-500" title={formatDateTime(transition.created_at)}>
                            {formatRelative(transition.created_at)}
                          </span>
                        </div>
                        <p className="mt-1 text-[11px] text-slate-500">
                          {transition.actor_email}
                          {transition.duration_ms !== null ? ` · spent ${formatSeconds(transition.duration_ms / 1000)} in previous stage` : ''}
                        </p>
                        {reasons.length > 0 && (
                          <ul className="mt-1 list-disc space-y-0.5 pl-5 text-[11px] leading-relaxed text-slate-400">
                            {reasons.slice(0, 4).map((reason, index) => (
                              <li key={index} className="break-words">
                                {reason}
                              </li>
                            ))}
                          </ul>
                        )}
                      </li>
                    );
                  })}
                </ol>
              </div>
            </>
          )}
        </div>
      )}
    </Panel>
  );
}
