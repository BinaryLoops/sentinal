import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Gauge, Play, ShieldAlert } from 'lucide-react';

import { sreApi } from '../api/endpoints';
import type { SREOverview } from '../api/types';
import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { formatDateTime, titleCase } from '../lib/format';
import {
  Button,
  EmptyState,
  ErrorNotice,
  LoadingState,
  Notice,
  PageHeader,
  Panel,
  RefreshButton,
} from '../components/ui';

const STATUS_TONE: Record<string, string> = {
  healthy: 'text-emerald-300',
  warning: 'text-amber-300',
  critical: 'text-orange-300',
  exhausted: 'text-rose-300',
  insufficient_data: 'text-slate-400',
};

const STATUS_SHORT: Record<string, string> = {
  healthy: 'Healthy',
  warning: 'Warning',
  critical: 'Critical',
  exhausted: 'Exhausted',
  insufficient_data: 'No data',
};

function statusLabel(status: string | null | undefined): string {
  return status ? (STATUS_SHORT[status] ?? titleCase(status)) : '—';
}

function statusColor(status: string | null | undefined): string {
  return status ? (STATUS_TONE[status] ?? 'text-slate-300') : 'text-slate-400';
}

function StatCard({ label, value, hint }: { label: string; value: React.ReactNode; hint?: string }) {
  return (
    <div className="rounded-xl border border-ink-700/80 bg-ink-850/80 px-4 py-3">
      <p className="text-[11px] font-medium uppercase tracking-wide text-slate-400">{label}</p>
      <p className="mt-1 text-2xl font-semibold text-slate-50">{value}</p>
      {hint && <p className="mt-0.5 text-[11px] text-slate-400">{hint}</p>}
    </div>
  );
}

export default function SREPage() {
  const [overview, setOverview] = useState<SREOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ApiError | null>(null);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const [evaluating, setEvaluating] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const data = await sreApi.overview();
      setOverview(data);
    } catch (err) {
      setError(toApiError(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const evaluateDue = useCallback(async () => {
    setEvaluating(true);
    setActionError(null);
    setMessage(null);
    try {
      const result = await sreApi.evaluateDue();
      setMessage(`Evaluated ${result.evaluated} due SLO${result.evaluated === 1 ? '' : 's'}.`);
      await load();
    } catch (err) {
      setActionError(toApiError(err));
    } finally {
      setEvaluating(false);
    }
  }, [load]);

  if (loading) return <LoadingState label="Loading reliability overview…" />;
  if (error)
    return (
      <div className="space-y-4">
        <PageHeader title="SRE" description="Service level objectives, error budgets and reliability alerts." />
        <ErrorNotice error={error} onRetry={() => void load()} />
      </div>
    );

  const totals = overview!.totals;
  const atRisk = overview!.slos_at_risk;
  const alerts = overview!.alerts;
  const impacts = overview!.incident_impacts;

  return (
    <div className="space-y-5">
      <PageHeader
        title="SRE"
        description="Service level objectives, error budgets and multi-window burn-rate alerts."
        actions={
          <>
            <RefreshButton onClick={() => void load()} busy={loading} />
            <Button variant="primary" size="sm" loading={evaluating} onClick={() => void evaluateDue()}>
              <Play className="h-3.5 w-3.5" aria-hidden="true" />
              Evaluate due SLOs
            </Button>
          </>
        }
      />

      {message && <Notice tone="success">{message}</Notice>}
      <ErrorNotice error={actionError} title="Evaluation failed" />

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
        <StatCard label="Active SLOs" value={totals.active_slos} />
        <StatCard
          label="Healthy"
          value={<span className={STATUS_TONE.healthy}>{totals.healthy}</span>}
          hint={`${totals.insufficient_data} without data`}
        />
        <StatCard
          label="Warning"
          value={<span className={STATUS_TONE.warning}>{totals.warning}</span>}
          hint={`${totals.critical} critical`}
        />
        <StatCard label="Exhausted" value={<span className={STATUS_TONE.exhausted}>{totals.exhausted}</span>} />
        <StatCard
          label="Burn alerts"
          value={
            <span className="inline-flex items-center gap-2">
              <ShieldAlert className="h-5 w-5 text-rose-300" aria-hidden="true" />
              {totals.firing_alerts}
            </span>
          }
          hint={`${totals.pending_alerts} pending`}
        />
        <div className="col-span-2 sm:col-span-3 lg:col-span-5 flex items-center gap-2 text-[11px] text-slate-400">
          <Gauge className="h-3.5 w-3.5" aria-hidden="true" />
          SLO status derives from remaining error budget: warning at 25%, critical at 10%, exhausted at 0%.
        </div>
      </div>

      <Panel title="SLOs at risk" description="Worst-first by remaining budget; refresh after evaluations.">
        {atRisk.length === 0 ? (
          <EmptyState title="No SLOs at risk" description="All objectives have sufficient remaining error budget." />
        ) : (
          <ul className="divide-y divide-ink-700/60">
            {atRisk.map((item) => (
              <li key={item.slo.id} className="flex flex-wrap items-center justify-between gap-3 py-3 first:pt-0 last:pb-0">
                <div className="min-w-0">
                  <Link to={`/sre/${item.slo.id}`} className="text-sm font-medium text-sky-300 hover:text-sky-200">
                    {item.slo.name}
                  </Link>
                  <p className="text-[11px] text-slate-400">
                    {item.slo.service_name ?? '—'} · target {item.slo.target_percent}% · {item.slo.window_days}d window
                  </p>
                </div>
                <div className="flex items-center gap-4 text-right">
                  <div>
                    <p className="text-[11px] text-slate-400">SLI</p>
                    <p className="text-sm text-slate-100">
                      {item.sli_percent == null ? '—' : `${item.sli_percent.toFixed(3)}%`}
                    </p>
                  </div>
                  <div>
                    <p className="text-[11px] text-slate-400">Budget left</p>
                    <p className={`text-sm font-medium ${statusColor(item.status)}`}>
                      {item.budget_remaining_percent == null ? '—' : `${item.budget_remaining_percent.toFixed(1)}%`}
                    </p>
                  </div>
                  <span className={`text-xs font-medium ${statusColor(item.status)}`}>{statusLabel(item.status)}</span>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Panel>

      <Panel title="Burn-rate alerts" description="Fast/slow/ticket burn rules evaluated against multi-window rates.">
        {alerts.length === 0 ? (
          <EmptyState title="No burn alerts" description="No rule has exceeded its threshold." />
        ) : (
          <ul className="divide-y divide-ink-700/60">
            {alerts.map((alert) => (
              <li key={alert.id} className="flex flex-wrap items-start justify-between gap-3 py-3 first:pt-0 last:pb-0">
                <div className="min-w-0">
                  <p className="text-sm text-slate-100">
                    <Link to={`/sre/${alert.slo_id}`} className="text-sky-300 hover:text-sky-200">
                      {alert.slo_name ?? alert.slo_id}
                    </Link>{' '}
                    <span className="text-slate-400">· {titleCase(alert.rule.replace('_burn', ' burn'))}</span>
                  </p>
                  <p className="mt-0.5 text-xs text-slate-300">{alert.message}</p>
                  {alert.last_evaluated_at && (
                    <p className="mt-0.5 text-[11px] text-slate-500">Last check {formatDateTime(alert.last_evaluated_at)}</p>
                  )}
                </div>
                <div className="text-right text-xs">
                  <p className="font-medium text-rose-300">
                    {alert.max_burn_rate == null ? '—' : `${alert.max_burn_rate.toFixed(2)}x`}
                  </p>
                  <p className="text-[11px] text-slate-500">threshold {alert.threshold.toFixed(1)}x</p>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Panel>

      <Panel title="Incident impact on SLOs" description="Linked incidents and their estimated budget impact.">
        {impacts.length === 0 ? (
          <EmptyState title="No incident impact" description="No incident is linked to an SLO right now." />
        ) : (
          <ul className="divide-y divide-ink-700/60">
            {impacts.map((impact) => (
              <li key={impact.link.id} className="flex flex-wrap items-center justify-between gap-3 py-3 first:pt-0 last:pb-0">
                <div className="min-w-0">
                  <p className="text-sm text-slate-100">
                    {impact.incident_reference} · {impact.incident_title}
                  </p>
                  <p className="text-[11px] text-slate-400">
                    {impact.slo_name} · {titleCase(impact.link.status)} · {impact.link.impact_minutes.toFixed(0)} min
                  </p>
                </div>
                <div className="text-right text-xs">
                  <p className={impact.link.threatens_objective ? 'text-rose-300' : 'text-slate-300'}>
                    {impact.link.budget_impact_percent == null
                      ? '—'
                      : `${impact.link.budget_impact_percent.toFixed(1)}% of budget`}
                  </p>
                  <p className="text-[11px] text-slate-500">{titleCase(impact.incident_status)}</p>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </div>
  );
}
