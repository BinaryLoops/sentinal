import { useState } from 'react';
import { CheckCircle2, Clock, RotateCcw, ShieldAlert, ShieldCheck, XCircle } from 'lucide-react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { executionApi } from '../api/endpoints';
import type { ExecutionRun, ExecutionStep, RollbackContract } from '../api/types';
import { useAuth } from '../auth/AuthContext';
import { useResource } from '../hooks/useResource';
import {
  RUN_STATUS_TONE,
  ROLLBACK_STATUS_TONE,
  STEP_STATUS_TONE,
  VERIFICATION_TONE,
  EXECUTION_STAGES,
  isActiveRun,
  statusLabel,
} from '../lib/execution';
import { formatDateTime, titleCase } from '../lib/format';
import { Badge, Button, EmptyState, ErrorNotice, LoadingState, Panel, RefreshButton } from './ui';

function LifecycleTrail({ run }: { run: ExecutionRun }) {
  const terminal = !isActiveRun(run.status);
  const reachedIndex = EXECUTION_STAGES.indexOf(run.status);
  return (
    <ol className="mt-3 flex flex-wrap items-center gap-1.5 text-[11px]" aria-label="Execution lifecycle">
      {EXECUTION_STAGES.map((stage, index) => {
        const reached = terminal || reachedIndex >= index;
        return (
          <li key={stage} className="flex items-center gap-1.5">
            <span
              className={
                'rounded-full px-2 py-0.5 font-medium ring-1 ring-inset ' +
                (reached
                  ? 'bg-sky-500/15 text-sky-200 ring-sky-400/40'
                  : 'bg-ink-900 text-slate-500 ring-ink-700')
              }
            >
              {statusLabel(stage)}
            </span>
            {index < EXECUTION_STAGES.length - 1 && <span className="text-slate-600">→</span>}
          </li>
        );
      })}
      <li className="flex items-center gap-1.5">
        <span className="text-slate-600">→</span>
        <span
          className={
            'rounded-full px-2 py-0.5 font-semibold ring-1 ring-inset ' +
            (run.status === 'succeeded'
              ? 'bg-emerald-500/15 text-emerald-200 ring-emerald-400/40'
              : terminal
                ? 'bg-rose-500/15 text-rose-200 ring-rose-400/40'
                : 'bg-ink-900 text-slate-500 ring-ink-700')
          }
        >
          {run.status === 'succeeded'
            ? 'Succeeded'
            : run.status === 'rolled_back'
              ? 'Rolled back'
              : terminal
                ? titleCase(run.status)
                : 'Outcome'}
        </span>
      </li>
    </ol>
  );
}

function StepRow({ step }: { step: ExecutionStep }) {
  const result = step.result ?? {};
  const message = typeof result.message === 'string' ? result.message : typeof result.error === 'string' ? result.error : null;
  const targetName = String(step.target?.name ?? step.target?.id ?? '');
  return (
    <li className="rounded-lg border border-ink-700 bg-ink-950/40 p-2.5 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-slate-400">#{step.sequence}</span>
        <span className="font-semibold text-slate-100">{titleCase(step.action_type)}</span>
        <span className="font-mono text-accent-400">{targetName}</span>
        <Badge tone={STEP_STATUS_TONE[step.status]}>{statusLabel(step.status)}</Badge>
        <Badge tone={step.adapter === 'simulated' ? 'warning' : 'info'}>{step.adapter === 'simulated' ? 'Simulated adapter' : step.adapter}</Badge>
        <span className="font-mono text-[11px] text-slate-400">{step.operation}</span>
        {step.attempts > 0 && <span className="text-[11px] text-slate-400">attempts: {step.attempts}</span>}
      </div>
      {message && <p className="mt-1 text-slate-300">{message}</p>}
      {step.error_message && <p className="mt-1 text-rose-200">{step.error_message}</p>}
      <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-slate-400">
        <span className="font-mono">idempotency: {step.idempotency_key}</span>
        {step.finished_at && <span>finished {formatDateTime(step.finished_at)}</span>}
      </div>
      <p className="mt-1 text-[11px] text-slate-400">
        Rollback:{' '}
        {step.rollback_available ? (
          <span className="text-amber-200">
            {step.rollback_operation} ({step.rollback_status}
            {step.rollback_attempts > 0 ? `, attempts ${step.rollback_attempts}` : ''})
          </span>
        ) : (
          <span>not available — {step.rollback_reason}</span>
        )}
      </p>
    </li>
  );
}

function RollbackContractView({ contract }: { contract: RollbackContract | undefined }) {
  if (!contract || !contract.steps?.length) return null;
  return (
    <details className="mt-3 text-xs">
      <summary className="cursor-pointer text-[11px] font-semibold uppercase tracking-wider text-slate-400 hover:text-slate-200">
        Rollback contract ({contract.available_steps}/{contract.steps.length} reversible, defined before execution)
      </summary>
      <ul className="mt-2 space-y-1.5">
        {contract.steps.map((step) => (
          <li key={step.sequence} className="rounded border border-ink-700 bg-ink-950/40 px-2.5 py-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono text-slate-400">#{step.sequence}</span>
              <span className="text-slate-200">{titleCase(step.action_type)}</span>
              <Badge tone={step.rollback_available ? 'warning' : 'neutral'}>
                {step.rollback_available ? step.rollback_operation ?? 'rollback' : 'manual rollback'}
              </Badge>
            </div>
            <p className="mt-0.5 text-slate-400">{step.reason}</p>
            {step.rollback_parameters && Object.keys(step.rollback_parameters).length > 0 && (
              <p className="mt-0.5 font-mono text-[11px] text-slate-400">
                parameters: {JSON.stringify(step.rollback_parameters)}
              </p>
            )}
          </li>
        ))}
      </ul>
    </details>
  );
}

function RunCard({
  run,
  isAdmin,
  busyAction,
  error,
  onCancel,
  onRollback,
  onRecover,
}: {
  run: ExecutionRun;
  isAdmin: boolean;
  busyAction: string | null;
  error: ApiError | null;
  onCancel: (run: ExecutionRun) => void;
  onRollback: (run: ExecutionRun) => void;
  onRecover: (run: ExecutionRun) => void;
}) {
  const active = isActiveRun(run.status);
  const criteria = run.verification?.criteria ?? [];
  const verification = run.verification;
  const rollbackResult = (run.rollback_result ?? {}) as Record<string, unknown>;
  const rollbackVerification = (rollbackResult.verification ?? {}) as {
    passed?: boolean;
    checks?: { target: string; passed: boolean; detail: string }[];
    summary?: string;
  };
  const canRollback = run.rollback_status === 'available' && !active;
  const recoveryResult = run.verification_result ?? {};
  const recommendation = typeof recoveryResult.recommendation === 'string' ? recoveryResult.recommendation : null;
  return (
    <article className="rounded-xl border border-ink-600 bg-ink-900/60 p-4 text-xs" aria-label={`Execution ${run.reference}`}>
      <header className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-accent-400">{run.reference}</span>
            <Badge tone={RUN_STATUS_TONE[run.status]}>{statusLabel(run.status)}</Badge>
            {run.recovery_verified ? (
              <Badge tone="success">
                <ShieldCheck className="h-3 w-3" aria-hidden="true" /> Recovery verified
              </Badge>
            ) : run.status === 'succeeded' || run.status === 'failed' || run.status === 'rolled_back' ? (
              <Badge tone="danger">
                <ShieldAlert className="h-3 w-3" aria-hidden="true" /> Not verified
              </Badge>
            ) : null}
            <Badge tone={ROLLBACK_STATUS_TONE[run.rollback_status]}>
              Rollback {statusLabel(run.rollback_status)}
            </Badge>
          </div>
          <p className="mt-1 text-slate-300">{run.stage_message}</p>
          <p className="mt-0.5 text-[11px] text-slate-400">
            Plan {run.plan_reference ?? run.plan_id} · requested by {run.requested_by_email} · {formatDateTime(run.created_at)}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {active && (
            <Button variant="secondary" size="sm" loading={busyAction === `cancel:${run.id}`} disabled={Boolean(busyAction)} onClick={() => onCancel(run)}>
              Cancel
            </Button>
          )}
          {active && isAdmin && (
            <Button variant="secondary" size="sm" loading={busyAction === `recover:${run.id}`} disabled={Boolean(busyAction)} onClick={() => onRecover(run)}>
              Recover
            </Button>
          )}
          {canRollback && (
            <Button variant="danger" size="sm" loading={busyAction === `rollback:${run.id}`} disabled={Boolean(busyAction)} onClick={() => onRollback(run)}>
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" /> Roll back
            </Button>
          )}
        </div>
      </header>

      <LifecycleTrail run={run} />

      {error && <div className="mt-3"><ErrorNotice error={error} title="Execution action failed" /></div>}
      {run.error_message && (
        <div className="mt-3 rounded-lg border border-rose-500/30 bg-rose-500/[0.06] p-2.5 text-rose-200">
          {run.error_message}
          {recommendation && <p className="mt-1 font-medium text-amber-200">{recommendation}</p>}
        </div>
      )}

      <section className="mt-3" aria-label="Execution steps">
        <h4 className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">Steps ({run.steps.length})</h4>
        <ol className="mt-1.5 space-y-2">
          {run.steps.map((step) => (
            <StepRow key={step.id} step={step} />
          ))}
        </ol>
      </section>

      {verification && (
        <section className="mt-3" aria-label="Verification">
          <div className="flex flex-wrap items-center gap-2">
            <h4 className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">Recovery verification</h4>
            <Badge tone={VERIFICATION_TONE[verification.status]}>{statusLabel(verification.status)}</Badge>
            {verification.outcome_confirmed && <Badge tone="success">Outcome confirmed</Badge>}
            {verification.regression_detected && <Badge tone="danger">Regression detected</Badge>}
            {verification.duration_ms !== null && (
              <span className="inline-flex items-center gap-1 text-[11px] text-slate-400">
                <Clock className="h-3 w-3" aria-hidden="true" /> {Math.round(verification.duration_ms / 100) / 10}s
              </span>
            )}
          </div>
          <p className="mt-1 text-slate-300">{verification.summary}</p>
          <ul className="mt-2 space-y-1.5">
            {criteria.map((criterion) => (
              <li key={criterion.name} className="flex items-start gap-2 rounded border border-ink-700 bg-ink-950/40 px-2.5 py-1.5">
                {criterion.passed ? (
                  <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-300" aria-label="passed" />
                ) : (
                  <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-300" aria-label="failed" />
                )}
                <div className="min-w-0">
                  <p className="font-medium text-slate-100">{statusLabel(criterion.name)}</p>
                  <p className="text-slate-400">{criterion.description}</p>
                  <p className="mt-0.5 break-words text-slate-300">{criterion.detail}</p>
                </div>
              </li>
            ))}
          </ul>
          <details className="mt-2">
            <summary className="cursor-pointer text-[11px] font-semibold uppercase tracking-wider text-slate-400 hover:text-slate-200">
              Evidence: pre-action vs post-action state
            </summary>
            <div className="mt-2 grid gap-2 lg:grid-cols-2">
              <pre className="max-h-56 overflow-auto rounded border border-ink-700 bg-ink-950/60 p-2 text-[11px] text-slate-300">
                {JSON.stringify(verification.pre_state, null, 2)}
              </pre>
              <pre className="max-h-56 overflow-auto rounded border border-ink-700 bg-ink-950/60 p-2 text-[11px] text-slate-300">
                {JSON.stringify(verification.post_state, null, 2)}
              </pre>
            </div>
          </details>
        </section>
      )}

      <RollbackContractView contract={run.rollback_contract} />

      {run.rollback_result && (
        <section className="mt-3 rounded-lg border border-amber-500/30 bg-amber-500/[0.05] p-2.5" aria-label="Rollback result">
          <div className="flex flex-wrap items-center gap-2">
            <h4 className="text-[11px] font-semibold uppercase tracking-wider text-amber-200">Rollback result</h4>
            <Badge tone={rollbackResult.verified ? 'success' : 'danger'}>
              {rollbackResult.verified ? 'Independently verified' : 'Rollback not verified'}
            </Badge>
          </div>
          {typeof rollbackResult.summary === 'string' && <p className="mt-1 text-slate-200">{rollbackResult.summary}</p>}
          {Array.isArray(rollbackVerification.checks) && rollbackVerification.checks.length > 0 && (
            <ul className="mt-1.5 space-y-1">
              {rollbackVerification.checks.map((check) => (
                <li key={check.target} className="text-slate-300">
                  <span className="font-mono">{check.target}</span>: {check.detail}
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      {run.logs.length > 0 && (
        <details className="mt-3">
          <summary className="cursor-pointer text-[11px] font-semibold uppercase tracking-wider text-slate-400 hover:text-slate-200">
            Execution log ({run.logs.length})
          </summary>
          <ol className="mt-2 space-y-1">
            {run.logs.map((entry) => (
              <li key={entry.id} className="flex flex-wrap gap-x-2 text-[11px]">
                <span className="font-mono text-slate-500">{formatDateTime(entry.created_at)}</span>
                <span className="font-mono uppercase text-slate-400">{entry.level}</span>
                <span className="font-mono text-accent-400">{entry.stage}</span>
                <span className="text-slate-300">{entry.message}</span>
              </li>
            ))}
          </ol>
        </details>
      )}
    </article>
  );
}

export default function ExecutionWorkspace({ incidentId, onChanged }: { incidentId: string; onChanged?: () => void }) {
  const { user } = useAuth();
  const runs = useResource(() => executionApi.incidentRuns(incidentId), [incidentId], { refreshMs: 5000 });
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const isAdmin = user?.role === 'admin';
  const canOperate = user?.role === 'admin' || user?.role === 'operator';

  async function act(kind: 'cancel' | 'rollback' | 'recover', run: ExecutionRun) {
    setBusyAction(`${kind}:${run.id}`);
    setError(null);
    try {
      if (kind === 'cancel') await executionApi.cancelRun(run.id);
      else if (kind === 'rollback') await executionApi.rollbackRun(run.id);
      else await executionApi.recoverRun(run.id);
      await runs.reload({ silent: true });
      onChanged?.();
    } catch (caught) {
      setError(toApiError(caught));
    } finally {
      setBusyAction(null);
    }
  }

  return (
    <Panel
      title="Execution workspace"
      description="Controlled execution of approved plans: validation, authorization, typed adapters, verification and rollback."
      actions={<RefreshButton onClick={() => void runs.reload({ silent: true })} busy={runs.refreshing} />}
    >
      {runs.loading ? (
        <LoadingState label="Loading execution runs…" />
      ) : runs.error ? (
        <ErrorNotice error={runs.error} title="Could not load execution runs" />
      ) : !runs.data || runs.data.length === 0 ? (
        <EmptyState title="No executions yet" description="Approve a remediation plan and run it from the Remediation section to start a controlled execution." />
      ) : (
        <div className="space-y-4">
          {runs.data.map((run) => (
            <RunCard
              key={`${run.id}-${run.updated_at}`}
              run={run}
              isAdmin={isAdmin && canOperate}
              busyAction={busyAction}
              error={error}
              onCancel={(r) => void act('cancel', r)}
              onRollback={(r) => void act('rollback', r)}
              onRecover={(r) => void act('recover', r)}
            />
          ))}
        </div>
      )}
    </Panel>
  );
}
