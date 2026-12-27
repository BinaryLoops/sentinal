import { useState } from 'react';
import { Sparkles, Wrench } from 'lucide-react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { executionApi, remediationApi } from '../api/endpoints';
import type { RemediationPlan } from '../api/types';
import { useAuth } from '../auth/AuthContext';
import { useResource } from '../hooks/useResource';
import { newIdempotencyKey } from '../lib/remediation';
import RemediationPlanCard from './RemediationPlanCard';
import { Button, EmptyState, ErrorNotice, LoadingState, Notice, Panel, RefreshButton } from './ui';

export default function RemediationPanel({
  incidentId,
  closed = false,
  onChanged,
}: {
  incidentId: string;
  closed?: boolean;
  onChanged?: () => void;
}) {
  const { user } = useAuth();
  const plans = useResource(() => remediationApi.incidentPlans(incidentId), [incidentId]);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [generating, setGenerating] = useState<'deterministic' | 'ai' | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const canOperate = user?.role === 'admin' || user?.role === 'operator';

  async function reloadAll() {
    await plans.reload({ silent: true });
    onChanged?.();
  }

  async function generate(source: 'deterministic' | 'ai') {
    setGenerating(source);
    setError(null);
    setNotice(null);
    try {
      await remediationApi.generatePlan(incidentId, { source, idempotency_key: newIdempotencyKey('plan') });
      await reloadAll();
      setNotice(source === 'ai' ? 'AI-assisted proposal evaluated through the same policy checks.' : 'Deterministic remediation plan generated.');
    } catch (caught) {
      setError(toApiError(caught));
    } finally {
      setGenerating(null);
    }
  }

  async function decide(plan: RemediationPlan, kind: 'approve' | 'reject' | 'cancel', note = '') {
    setBusyAction(`${plan.id}:${kind}`);
    setError(null);
    setNotice(null);
    try {
      const key = newIdempotencyKey(kind);
      if (kind === 'approve') await remediationApi.approve(plan.id, { idempotency_key: key, note: note || undefined });
      else if (kind === 'reject') await remediationApi.reject(plan.id, { idempotency_key: key, note: note || undefined });
      else await remediationApi.cancel(plan.id, { idempotency_key: key, note: note || undefined });
      await reloadAll();
    } catch (caught) {
      setError(toApiError(caught));
    } finally {
      setBusyAction(null);
    }
  }

  async function execute(plan: RemediationPlan) {
    setBusyAction(`${plan.id}:execute`);
    setError(null);
    setNotice(null);
    try {
      const run = await executionApi.createRun(plan.id, { idempotency_key: newIdempotencyKey('exec'), timeout_seconds: 300 });
      setNotice(
        run.status === 'succeeded'
          ? `Execution ${run.reference} succeeded and recovery was verified.`
          : `Execution ${run.reference} finished with status "${run.status.replace('_', ' ')}". See the execution workspace for verification evidence and rollback options.`,
      );
      await reloadAll();
    } catch (caught) {
      setError(toApiError(caught));
    } finally {
      setBusyAction(null);
    }
  }

  return (
    <Panel
      title={
        <span className="inline-flex items-center gap-1.5">
          <Wrench className="h-4 w-4 text-accent-400" aria-hidden="true" /> Remediation
        </span>
      }
      description="Plans are validated against policy, risk-scored and require approval before any controlled execution."
      actions={<RefreshButton onClick={() => void plans.reload({ silent: true })} busy={plans.refreshing} />}
    >
      {canOperate && !closed && (
        <div className="mb-4 flex flex-wrap gap-2">
          <Button variant="primary" size="sm" loading={generating === 'deterministic'} disabled={Boolean(generating)} onClick={() => void generate('deterministic')}>
            Generate remediation plan
          </Button>
          <Button variant="secondary" size="sm" loading={generating === 'ai'} disabled={Boolean(generating)} onClick={() => void generate('ai')}>
            <Sparkles className="h-3.5 w-3.5" aria-hidden="true" /> Generate with AI
          </Button>
        </div>
      )}
      {notice && <div className="mb-3"><Notice tone="success">{notice}</Notice></div>}
      {error && <div className="mb-3"><ErrorNotice error={error} title="Remediation action failed" /></div>}
      {plans.loading ? (
        <LoadingState label="Loading remediation plans…" />
      ) : plans.error ? (
        <ErrorNotice error={plans.error} title="Could not load remediation plans" />
      ) : !plans.data || plans.data.items.length === 0 ? (
        <EmptyState title="No remediation plans" description="Generate a plan to see policy evaluation, risk scoring and approval requirements." />
      ) : (
        <div className="space-y-4">
          {plans.data.items.map((plan) => (
            <RemediationPlanCard
              key={plan.id}
              plan={plan}
              busyAction={busyAction && busyAction.startsWith(`${plan.id}:`) ? busyAction.split(':')[1] : null}
              onApprove={canOperate && !closed ? (p, note) => void decide(p, 'approve', note) : undefined}
              onReject={canOperate && !closed ? (p, note) => void decide(p, 'reject', note) : undefined}
              onCancel={canOperate ? (p) => void decide(p, 'cancel') : undefined}
              onExecute={canOperate && !closed ? (p) => void execute(p) : undefined}
            />
          ))}
        </div>
      )}
    </Panel>
  );
}
