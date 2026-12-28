import { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { ArrowLeft, Play } from 'lucide-react';

import { sreApi } from '../api/endpoints';
import type { BudgetSnapshot, SLODetail as SLODetailData, SLOVersion } from '../api/types';
import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { formatDateTime, titleCase } from '../lib/format';
import {
  Badge,
  Button,
  EmptyState,
  ErrorNotice,
  LoadingState,
  Notice,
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

function SnapshotCard({ snapshot }: { snapshot: BudgetSnapshot | null }) {
  if (!snapshot)
    return <EmptyState title="No budget snapshot yet" description="Evaluate the SLO to compute its first budget." />;
  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      <div className="rounded-lg border border-ink-700/70 bg-ink-900/60 px-3 py-2">
        <p className="text-[11px] text-slate-400">SLI (window)</p>
        <p className="text-lg font-semibold text-slate-50">
          {snapshot.sli_percent == null ? '—' : `${snapshot.sli_percent.toFixed(3)}%`}
        </p>
      </div>
      <div className="rounded-lg border border-ink-700/70 bg-ink-900/60 px-3 py-2">
        <p className="text-[11px] text-slate-400">Budget left</p>
        <p className={`text-lg font-semibold ${statusColor(snapshot.status)}`}>
          {snapshot.budget_remaining_percent == null ? '—' : `${snapshot.budget_remaining_percent.toFixed(1)}%`}
        </p>
      </div>
      <div className="rounded-lg border border-ink-700/70 bg-ink-900/60 px-3 py-2">
        <p className="text-[11px] text-slate-400">Burn rate</p>
        <p className="text-lg font-semibold text-slate-50">
          {snapshot.burn_rate == null ? '—' : `${snapshot.burn_rate.toFixed(2)}x`}
        </p>
      </div>
      <div className="rounded-lg border border-ink-700/70 bg-ink-900/60 px-3 py-2">
        <p className="text-[11px] text-slate-400">Events (good/bad)</p>
        <p className="text-lg font-semibold text-slate-50">
          {snapshot.total_events === 0 ? '—' : `${snapshot.good_events}/${snapshot.bad_events}`}
        </p>
      </div>
      <div className="col-span-2 flex flex-wrap items-center gap-2 sm:col-span-4">
        <Badge tone="neutral">{statusLabel(snapshot.status)}</Badge>
        <Badge tone="neutral">{titleCase(snapshot.burn_classification)}</Badge>
        <Badge tone="neutral">Data: {titleCase(snapshot.data_quality_status)}</Badge>
        <span className="text-[11px] text-slate-500">
          Window {formatDateTime(snapshot.window_start)} → {formatDateTime(snapshot.window_end)} ·{' '}
          {snapshot.budget_consumed_minutes.toFixed(1)} of {snapshot.budget_total_minutes.toFixed(0)} min consumed
          {snapshot.time_to_exhaustion_minutes != null &&
            ` · exhausts in ~${snapshot.time_to_exhaustion_minutes.toFixed(0)} min`}
        </span>
      </div>
    </div>
  );
}

export default function SLODetailPage() {
  const { id = '' } = useParams();
  const [detail, setDetail] = useState<SLODetailData | null>(null);
  const [history, setHistory] = useState<BudgetSnapshot[]>([]);
  const [versions, setVersions] = useState<SLOVersion[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ApiError | null>(null);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const [evaluating, setEvaluating] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!id) return;
    setError(null);
    try {
      const data = await sreApi.getSLO(id);
      setDetail(data);
      setHistory((await sreApi.history(id, { limit: 20 })).slice().reverse());
      setVersions(await sreApi.versions(id, 10));
    } catch (err) {
      setError(toApiError(err));
    } finally {
      setLoading(false);
    }
  }, [id]);

  useEffect(() => {
    void load();
  }, [load]);

  const evaluate = useCallback(async () => {
    setEvaluating(true);
    setActionError(null);
    setMessage(null);
    try {
      const result = await sreApi.evaluate(id);
      setMessage(
        `Evaluated as of ${formatDateTime(result.as_of)}: SLI ${
          result.computation.sli_percent == null ? 'n/a' : `${result.computation.sli_percent.toFixed(3)}%`
        }, status ${statusLabel(result.computation.status)}.`,
      );
      await load();
    } catch (err) {
      setActionError(toApiError(err));
    } finally {
      setEvaluating(false);
    }
  }, [id, load]);

  if (loading) return <LoadingState label="Loading SLO…" />;
  if (error || !detail)
    return (
      <div className="space-y-4">
        <PageHeaderBack />
        <ErrorNotice error={error} onRetry={() => void load()} />
      </div>
    );

  const { slo, service_name, latest_snapshot, recommendations, alerts, incidents } = detail;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <Link to="/sre" className="inline-flex items-center gap-1 text-xs text-sky-300 hover:text-sky-200">
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            Back to SRE
          </Link>
          <h1 className="mt-1 text-xl font-semibold tracking-tight text-slate-50 sm:text-2xl">{slo.name}</h1>
          <p className="text-sm text-slate-400">
            {service_name ?? '—'} · {titleCase(slo.sli_type)} SLI · target {slo.target_percent}% ·{' '}
            {slo.window_days}-day window · every {slo.evaluation_interval_seconds}s · v{slo.version}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <RefreshButton onClick={() => void load()} busy={loading} />
          <Button variant="primary" size="sm" loading={evaluating} onClick={() => void evaluate()}>
            <Play className="h-3.5 w-3.5" aria-hidden="true" />
            Evaluate now
          </Button>
        </div>
      </div>

      {message && <Notice tone="success">{message}</Notice>}
      <ErrorNotice error={actionError} title="Evaluation failed" />

      <Panel title="Error budget" description="Latest snapshot from stored service checks or telemetry.">
        <SnapshotCard snapshot={latest_snapshot} />
        {recommendations.length > 0 && (
          <ul className="mt-4 space-y-2">
            {recommendations.map((rec) => (
              <li
                key={rec.code}
                className="rounded-lg border border-ink-700/70 bg-ink-900/50 px-3 py-2 text-xs text-slate-200"
              >
                <span className={`font-semibold ${rec.severity === 'critical' ? 'text-rose-300' : 'text-amber-300'}`}>
                  {titleCase(rec.code.replace(/_/g, ' '))}
                </span>{' '}
                — {rec.message}
              </li>
            ))}
          </ul>
        )}
      </Panel>

      <div className="grid gap-5 lg:grid-cols-2">
        <Panel title="Burn-rate rules" description="Evaluated per evaluation run; alerts fire when a rule exceeds its threshold.">
          {alerts.length === 0 ? (
            <EmptyState title="No alerts" description="No burn rule has triggered for this SLO." />
          ) : (
            <ul className="space-y-2">
              {alerts.map((alert) => (
                <li key={alert.id} className="rounded-lg border border-ink-700/70 bg-ink-900/50 px-3 py-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <Badge tone={alert.status === 'firing' ? 'danger' : alert.status === 'pending' ? 'warning' : 'neutral'}>
                      {titleCase(alert.rule.replace('_burn', ' burn'))} · {titleCase(alert.status)}
                    </Badge>
                    <span className="text-xs text-slate-300">
                      {alert.max_burn_rate == null ? '—' : `${alert.max_burn_rate.toFixed(2)}x`} /{' '}
                      {alert.threshold.toFixed(1)}x
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-slate-300">{alert.message}</p>
                  {alert.linked_incident_id && (
                    <p className="mt-1 text-[11px] text-slate-500">Linked to incident {alert.linked_incident_id.slice(0, 8)}…</p>
                  )}
                </li>
              ))}
            </ul>
          )}
        </Panel>

        <Panel title="Linked incidents" description="Incident impact estimated from overlapping service checks.">
          {incidents.length === 0 ? (
            <EmptyState title="No linked incidents" description="No incident has been linked to this SLO." />
          ) : (
            <ul className="space-y-2">
              {incidents.map((link) => (
                <li key={link.id} className="rounded-lg border border-ink-700/70 bg-ink-900/50 px-3 py-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-xs font-medium text-slate-100">
                      {link.incident_reference ?? '—'} {link.incident_title ? `· ${link.incident_title}` : ''}
                    </span>
                    <Badge tone={link.threatens_objective ? 'danger' : 'neutral'}>
                      {link.budget_impact_percent == null ? '—' : `${link.budget_impact_percent.toFixed(1)}%`}
                    </Badge>
                  </div>
                  <p className="mt-1 text-[11px] text-slate-400">
                    {titleCase(link.status)} · {link.impact_minutes.toFixed(0)} min · basis: {link.link_basis}
                  </p>
                  {link.causal_claim && <p className="mt-1 text-[11px] text-slate-300">{link.causal_claim}</p>}
                </li>
              ))}
            </ul>
          )}
        </Panel>
      </div>

      <Panel title="Budget history" description="Most recent snapshots, oldest first.">
        {history.length === 0 ? (
          <EmptyState title="No history" description="Snapshots appear after the first evaluations." />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[560px] text-left text-xs">
              <thead className="text-slate-400">
                <tr>
                  <th scope="col" className="py-1.5 pr-3 font-medium">As of</th>
                  <th scope="col" className="py-1.5 pr-3 font-medium">SLI</th>
                  <th scope="col" className="py-1.5 pr-3 font-medium">Budget left</th>
                  <th scope="col" className="py-1.5 pr-3 font-medium">Burn</th>
                  <th scope="col" className="py-1.5 pr-3 font-medium">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-ink-700/60">
                {history.map((snap) => (
                  <tr key={snap.id}>
                    <td className="py-1.5 pr-3 text-slate-300">{formatDateTime(snap.as_of)}</td>
                    <td className="py-1.5 pr-3 text-slate-100">
                      {snap.sli_percent == null ? '—' : `${snap.sli_percent.toFixed(3)}%`}
                    </td>
                    <td className={`py-1.5 pr-3 ${statusColor(snap.status)}`}>
                      {snap.budget_remaining_percent == null ? '—' : `${snap.budget_remaining_percent.toFixed(1)}%`}
                    </td>
                    <td className="py-1.5 pr-3 text-slate-100">
                      {snap.burn_rate == null ? '—' : `${snap.burn_rate.toFixed(2)}x`}
                    </td>
                    <td className="py-1.5 pr-3">{statusLabel(snap.status)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>

      <Panel title="Configuration history" description="Versioned snapshots of SLO changes.">
        {versions.length === 0 ? (
          <EmptyState title="No versions" description="SLO changes create versioned snapshots." />
        ) : (
          <ul className="space-y-1.5">
            {versions.map((v) => (
              <li key={v.id} className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-300">
                <span>
                  <span className="font-medium text-slate-100">v{v.version}</span> · {titleCase(v.change_type)} —{' '}
                  {v.change_summary}
                </span>
                <span className="text-[11px] text-slate-500">{formatDateTime(v.created_at)}</span>
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </div>
  );
}

function PageHeaderBack() {
  return (
    <Link to="/sre" className="inline-flex items-center gap-1 text-xs text-sky-300 hover:text-sky-200">
      <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
      Back to SRE
    </Link>
  );
}
