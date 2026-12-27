import { useState } from 'react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { remediationApi } from '../api/endpoints';
import type { RemediationPlan, RemediationPlanStatus, RemediationPolicy, RemediationRiskLevel } from '../api/types';
import { useAuth } from '../auth/AuthContext';
import RemediationPlanCard from '../components/RemediationPlanCard';
import {
  Badge,
  Button,
  EmptyState,
  ErrorNotice,
  LoadingState,
  Notice,
  PageHeader,
  Panel,
  RefreshButton,
  Select,
} from '../components/ui';
import { useResource } from '../hooks/useResource';
import { formatDateTime } from '../lib/format';
import { REMEDIATION_RISK_LEVELS, REMEDIATION_STATUSES, RISK_TONE, newIdempotencyKey } from '../lib/remediation';

export default function RemediationPage() {
  const { user } = useAuth();
  const [status, setStatus] = useState<RemediationPlanStatus | ''>('');
  const [risk, setRisk] = useState<RemediationRiskLevel | ''>('');
  const plans = useResource(
    () => remediationApi.plans({ status, risk_level: risk, limit: 50 }),
    [status, risk],
  );
  const policies = useResource(() => remediationApi.policies(), []);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const isAdmin = user?.role === 'admin';
  const canOperate = user?.role === 'admin' || user?.role === 'operator';

  async function decide(plan: RemediationPlan, kind: 'approve' | 'reject' | 'cancel') {
    setBusyAction(`${plan.id}:${kind}`);
    setError(null);
    setNotice(null);
    try {
      const key = newIdempotencyKey(kind);
      if (kind === 'approve') await remediationApi.approve(plan.id, { idempotency_key: key });
      else if (kind === 'reject') await remediationApi.reject(plan.id, { idempotency_key: key });
      else await remediationApi.cancel(plan.id, { idempotency_key: key });
      await plans.reload({ silent: true });
    } catch (caught) {
      setError(toApiError(caught));
    } finally {
      setBusyAction(null);
    }
  }

  async function togglePolicy(policy: RemediationPolicy) {
    setBusyAction(`policy:${policy.id}`);
    setError(null);
    setNotice(null);
    try {
      await remediationApi.updatePolicy(policy.id, { enabled: !policy.enabled });
      await policies.reload({ silent: true });
      setNotice(`Policy "${policy.name}" ${policy.enabled ? 'disabled' : 'enabled'}.`);
    } catch (caught) {
      setError(toApiError(caught));
    } finally {
      setBusyAction(null);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Remediation"
        description="Approval-gated remediation plans. Controlled execution, verification and rollback run from each incident's execution workspace."
      />
      {notice && <Notice tone="success">{notice}</Notice>}
      {error && <ErrorNotice error={error} title="Action failed" />}

      <Panel
        title="Plans"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Select aria-label="Filter by status" value={status} onChange={(event) => setStatus(event.target.value as RemediationPlanStatus | '')}>
              <option value="">All statuses</option>
              {REMEDIATION_STATUSES.map((value) => (
                <option key={value} value={value}>
                  {value.replace(/_/g, ' ')}
                </option>
              ))}
            </Select>
            <Select aria-label="Filter by risk" value={risk} onChange={(event) => setRisk(event.target.value as RemediationRiskLevel | '')}>
              <option value="">All risk levels</option>
              {REMEDIATION_RISK_LEVELS.map((value) => (
                <option key={value} value={value}>
                  {value} risk
                </option>
              ))}
            </Select>
            <RefreshButton onClick={() => void plans.reload({ silent: true })} busy={plans.refreshing} />
          </div>
        }
      >
        {plans.loading ? (
          <LoadingState label="Loading remediation plans…" />
        ) : plans.error ? (
          <ErrorNotice error={plans.error} title="Could not load plans" />
        ) : !plans.data || plans.data.items.length === 0 ? (
          <EmptyState title="No remediation plans" description="Open an incident and generate a remediation plan from its Remediation section." />
        ) : (
          <div className="space-y-4">
            {plans.data.items.map((plan) => (
              <RemediationPlanCard
                key={plan.id}
                plan={plan}
                showIncidentLink
                busyAction={busyAction && busyAction.startsWith(`${plan.id}:`) ? busyAction.split(':')[1] : null}
                onApprove={canOperate ? (p) => void decide(p, 'approve') : undefined}
                onReject={canOperate ? (p) => void decide(p, 'reject') : undefined}
                onCancel={canOperate ? (p) => void decide(p, 'cancel') : undefined}
              />
            ))}
          </div>
        )}
      </Panel>

      <Panel
        title="Policies"
        description="Deny-wins policy evaluation: any enabled policy that denies an action blocks the plan."
        actions={<RefreshButton onClick={() => void policies.reload({ silent: true })} busy={policies.refreshing} />}
      >
        {policies.loading ? (
          <LoadingState label="Loading policies…" />
        ) : policies.error ? (
          <ErrorNotice error={policies.error} title="Could not load policies" />
        ) : !policies.data || policies.data.length === 0 ? (
          <EmptyState title="No policies" description="The default policy is created on first use." />
        ) : (
          <ul className="space-y-3">
            {policies.data.map((policy) => (
              <li key={policy.id} className="rounded-xl border border-ink-600 bg-ink-900/60 p-4 text-xs">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-semibold text-slate-100">{policy.name}</span>
                      <Badge tone={policy.enabled ? 'success' : 'neutral'}>{policy.enabled ? 'Enabled' : 'Disabled'}</Badge>
                      {policy.is_default && <Badge tone="info">Default</Badge>}
                    </div>
                    <p className="mt-1 text-slate-400">{policy.description}</p>
                  </div>
                  {isAdmin && (
                    <Button
                      variant="secondary"
                      size="sm"
                      loading={busyAction === `policy:${policy.id}`}
                      disabled={Boolean(busyAction)}
                      onClick={() => void togglePolicy(policy)}
                    >
                      {policy.enabled ? 'Disable' : 'Enable'}
                    </Button>
                  )}
                </div>
                <dl className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                  <div>
                    <dt className="text-[11px] uppercase tracking-wider text-slate-400">Max risk</dt>
                    <dd className="mt-0.5">
                      <Badge tone={RISK_TONE[policy.max_risk_level]}>{policy.max_risk_level}</Badge>
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[11px] uppercase tracking-wider text-slate-400">Approval required from</dt>
                    <dd className="mt-0.5">
                      <Badge tone={RISK_TONE[policy.approval_risk_threshold]}>{policy.approval_risk_threshold} risk</Badge>
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[11px] uppercase tracking-wider text-slate-400">Limits</dt>
                    <dd className="mt-0.5 text-slate-200">
                      {policy.max_operations_per_incident} per incident · {policy.max_operations_per_hour} per hour
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[11px] uppercase tracking-wider text-slate-400">Self-approval</dt>
                    <dd className="mt-0.5 text-slate-200">
                      {policy.allow_self_approval ? 'Allowed' : 'Blocked'}
                      <span className="text-slate-400"> · {policy.approver_roles.join(', ') || 'no roles'}</span>
                    </dd>
                  </div>
                </dl>
                <p className="mt-2 text-slate-400">
                  Permitted actions: <span className="font-mono text-slate-300">{policy.permitted_actions.join(', ') || 'none'}</span>
                </p>
                <p className="mt-1 text-[11px] text-slate-500">Updated {formatDateTime(policy.updated_at)}</p>
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </div>
  );
}
