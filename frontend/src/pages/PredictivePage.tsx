import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { Activity, Play } from 'lucide-react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { predictiveApi } from '../api/endpoints';
import type {
  CapacityForecast,
  ForecastPoint,
  PredictiveOverview,
  PredictiveRisk,
  PredictiveSeverity,
} from '../api/types';
import { useAuth } from '../auth/AuthContext';
import {
  Badge,
  Button,
  EmptyState,
  ErrorNotice,
  Field,
  LoadingState,
  Notice,
  PageHeader,
  Panel,
  RefreshButton,
  Select,
} from '../components/ui';
import type { Tone } from '../components/ui';
import { useResource } from '../hooks/useResource';
import { formatDateTime, formatRelative, titleCase } from '../lib/format';

const SEVERITY_TONE: Record<PredictiveSeverity, Tone> = {
  critical: 'danger',
  high: 'orange',
  medium: 'warning',
  low: 'info',
};

const DRIFT_TONE: Record<string, Tone> = { stable: 'success', watch: 'warning', drift: 'danger', no_data: 'neutral' };

function formatPercent(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—';
  return `${Math.round(value * 100)}%`;
}

function formatHours(minutes: number | null): string {
  if (minutes === null) return 'No ETA within 7 days';
  if (minutes < 60) return `${Math.round(minutes)} min`;
  if (minutes < 1440) return `${(minutes / 60).toFixed(1)} h`;
  return `${(minutes / 1440).toFixed(1)} d`;
}

function formatValue(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—';
  return Math.abs(value) >= 100 ? value.toFixed(1) : value.toFixed(2);
}

function ForecastChart({ points, threshold }: { points: ForecastPoint[]; threshold: number | null }) {
  const width = 640;
  const height = 180;
  const pad = 8;
  if (points.length < 2) return <p className="text-xs text-slate-400">Not enough forecast points to plot.</p>;
  const values = points.flatMap((p) => [p.lower, p.upper, p.value]);
  if (threshold !== null) values.push(threshold);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const x = (i: number) => pad + (i / (points.length - 1)) * (width - pad * 2);
  const y = (v: number) => height - pad - ((v - min) / span) * (height - pad * 2);
  const line = points.map((p, i) => `${x(i).toFixed(1)},${y(p.value).toFixed(1)}`).join(' ');
  const band = [
    ...points.map((p, i) => `${x(i).toFixed(1)},${y(p.upper).toFixed(1)}`),
    ...[...points].reverse().map((p, i) => `${x(points.length - 1 - i).toFixed(1)},${y(p.lower).toFixed(1)}`),
  ].join(' ');
  return (
    <svg viewBox={`0 0 ${width} ${height}`} className="h-44 w-full" role="img" aria-label="Predicted values with confidence interval">
      <polygon points={band} className="fill-sky-500/15" />
      <polyline points={line} fill="none" className="stroke-sky-400" strokeWidth="2" />
      {threshold !== null && (
        <line x1={pad} x2={width - pad} y1={y(threshold)} y2={y(threshold)} className="stroke-rose-400" strokeDasharray="5 4" strokeWidth="1.5" />
      )}
      <text x={pad} y={14} className="fill-slate-400 text-[10px]">
        {formatValue(max)}
      </text>
      <text x={pad} y={height - 2} className="fill-slate-400 text-[10px]">
        {formatValue(min)}
      </text>
    </svg>
  );
}

function RiskCard({
  risk,
  canFeedback,
  onFeedback,
}: {
  risk: PredictiveRisk;
  canFeedback: boolean;
  onFeedback: (id: string, label: string) => void;
}) {
  return (
    <article className="rounded-lg border border-ink-700/70 bg-ink-900/60 p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone={SEVERITY_TONE[risk.severity] ?? 'neutral'}>{risk.severity.toUpperCase()}</Badge>
            <span className="text-sm font-medium text-slate-100">{risk.label}</span>
          </div>
          <p className="mt-1 text-xs text-slate-400">
            {risk.target_name ? (
              <Link to={`/infrastructure/${risk.target_id}`} className="text-sky-400 hover:underline">
                {risk.target_name}
              </Link>
            ) : (
              risk.service_name ?? 'Service'
            )}{' '}
            · {risk.metric} · horizon {risk.horizon_hours}h
          </p>
        </div>
        <Badge tone="accent">Advisory</Badge>
      </div>
      <p className="mt-2 text-sm text-slate-200">{risk.statement}</p>
      <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 text-xs text-slate-400 sm:grid-cols-4">
        <div>
          <dt>Probability</dt>
          <dd className="text-slate-200">{formatPercent(risk.probability)}</dd>
        </div>
        <div>
          <dt>Confidence</dt>
          <dd className="text-slate-200">{formatPercent(risk.confidence)}</dd>
        </div>
        <div>
          <dt>Predicted / threshold</dt>
          <dd className="text-slate-200">
            {formatValue(risk.predicted_value)} / {formatValue(risk.threshold)}
          </dd>
        </div>
        <div>
          <dt>Model</dt>
          <dd className="text-slate-200">{risk.model_version}</dd>
        </div>
      </dl>
      {canFeedback && (
        <div className="mt-2 flex flex-wrap gap-2">
          <Button size="sm" variant="secondary" onClick={() => onFeedback(risk.id, 'true_positive')}>
            Confirm risk
          </Button>
          <Button size="sm" variant="ghost" onClick={() => onFeedback(risk.id, 'false_positive')}>
            Mark false positive
          </Button>
        </div>
      )}
    </article>
  );
}

export default function PredictivePage() {
  const { user } = useAuth();
  const canOperate = ['admin', 'operator', 'org_admin', 'platform_admin', 'sre_lead', 'operations_engineer'].includes(user?.role ?? '');
  const overviewState = useResource<PredictiveOverview>(() => predictiveApi.overview(), []);
  const risksState = useResource<PredictiveRisk[]>(() => predictiveApi.risks({ status: 'open', limit: 50 }), []);
  const profilesState = useResource(() => predictiveApi.profiles(), []);
  const capacityState = useResource<CapacityForecast[]>(() => predictiveApi.capacity(), []);
  const anomaliesState = useResource(() => predictiveApi.anomalies({ limit: 15 }), []);
  const modelsState = useResource(() => predictiveApi.models(), []);
  const driftState = useResource(() => predictiveApi.drift(), []);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [feedbackSent, setFeedbackSent] = useState<string | null>(null);

  const [targetId, setTargetId] = useState('');
  const [metric, setMetric] = useState('cpu_usage_percent');
  const [horizon, setHorizon] = useState(168);
  const [forecastData, setForecastData] = useState<Awaited<ReturnType<typeof predictiveApi.forecast>> | null>(null);
  const [forecastError, setForecastError] = useState<ApiError | null>(null);

  const overview = overviewState.data;
  const profileTargets = useMemo(() => {
    const seen = new Map<string, string>();
    for (const p of profilesState.data ?? []) seen.set(p.target_id, p.target_name ?? p.target_id);
    return [...seen.entries()];
  }, [profilesState.data]);
  const profileMetrics = useMemo(
    () => [...new Set((profilesState.data ?? []).filter((p) => p.target_id === targetId).map((p) => p.metric))],
    [profilesState.data, targetId],
  );

  async function runAnalysis() {
    setBusy(true);
    setActionError(null);
    setMessage(null);
    try {
      const result = await predictiveApi.analyze(14);
      setMessage(
        `Analysis complete: ${result.risks_new} new, ${result.risks_updated} updated, ${result.risks_resolved} resolved risks across ${result.targets_analyzed ?? 0} targets.`,
      );
      await Promise.all([overviewState.reload({ silent: true }), risksState.reload({ silent: true }), capacityState.reload({ silent: true })]);
    } catch (caught) {
      setActionError(toApiError(caught));
    } finally {
      setBusy(false);
    }
  }

  async function sendFeedback(riskId: string, label: string) {
    setActionError(null);
    try {
      await predictiveApi.feedback({ risk_id: riskId, label });
      setFeedbackSent(riskId);
    } catch (caught) {
      setActionError(toApiError(caught));
    }
  }

  async function runForecast(e: React.FormEvent) {
    e.preventDefault();
    if (!targetId || !metric.trim()) return;
    setForecastError(null);
    try {
      setForecastData(await predictiveApi.forecast(targetId, metric.trim(), horizon));
    } catch (caught) {
      setForecastError(toApiError(caught));
      setForecastData(null);
    }
  }

  async function evaluate() {
    const name = overview?.model.name ?? 'failure-risk-forecaster';
    setBusy(true);
    setActionError(null);
    try {
      const result = await predictiveApi.evaluate(name);
      setMessage(`Evaluation finished (${result.passed_gate ? 'passed gate' : 'did not pass gate'}) for ${result.model_version}. Promotion still requires a human decision.`);
      await Promise.all([overviewState.reload({ silent: true }), modelsState.reload({ silent: true })]);
    } catch (caught) {
      setActionError(toApiError(caught));
    } finally {
      setBusy(false);
    }
  }

  if (overviewState.loading && !overview) return <LoadingState label="Loading predictive intelligence…" />;
  if (overviewState.error) return <ErrorNotice error={overviewState.error} title="Could not load predictive intelligence" />;
  if (!overview) return null;

  const openRisks = risksState.data ?? [];
  const drift = driftState.data?.summary ?? overview.drift;

  return (
    <div className="space-y-5">
      <PageHeader
        title="Predictive intelligence"
        description="Advisory forecasts, anomaly detection and drift indicators learned from telemetry history. Predictions never open incidents on their own."
        actions={
          <div className="flex gap-2">
            <RefreshButton onClick={() => void overviewState.reload({ silent: true })} busy={overviewState.refreshing} />
            {canOperate && (
              <Button size="sm" variant="primary" loading={busy} onClick={() => void runAnalysis()}>
                <Play className="h-3.5 w-3.5" aria-hidden="true" /> Run analysis
              </Button>
            )}
          </div>
        }
      />

      {actionError && <ErrorNotice error={actionError} title="Action failed" />}
      {message && <Notice tone="success">{message}</Notice>}

      <Notice tone="info">
        Observed telemetry and predicted values are shown separately. Last analysis:{' '}
        {overview.last_analysis_at ? formatDateTime(overview.last_analysis_at) : 'never'} · {overview.coverage.enabled_targets}{' '}
        enabled targets · {overview.coverage.profiled_series} profiled series
      </Notice>

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Panel title="Open risks">
          <p className="text-3xl font-semibold text-slate-50">{overview.open_risks}</p>
          <div className="mt-2 flex flex-wrap gap-1">
            {Object.entries(overview.by_severity).map(([sev, count]) =>
              count > 0 ? (
                <Badge key={sev} tone={SEVERITY_TONE[sev as PredictiveSeverity] ?? 'neutral'}>
                  {sev} {count}
                </Badge>
              ) : null,
            )}
          </div>
        </Panel>
        <Panel title="Model">
          <p className="text-sm text-slate-100">{overview.model.name}</p>
          <p className="text-xs text-slate-400">{overview.model.algorithm}</p>
          <Badge tone="accent" className="mt-2">
            Active {overview.model.active_version ?? 'none'}
          </Badge>
        </Panel>
        <Panel title="Data drift">
          <Badge tone={DRIFT_TONE[drift.status] ?? 'neutral'}>{drift.status.toUpperCase()}</Badge>
          <p className="mt-2 text-xs text-slate-400">
            {drift.tracked_series} series tracked · max PSI {formatValue(drift.max_psi)}
          </p>
        </Panel>
        <Panel title="Latest evaluation">
          {overview.latest_evaluation ? (
            <>
              <Badge tone={overview.latest_evaluation.passed_gate ? 'success' : 'danger'}>
                {overview.latest_evaluation.passed_gate ? 'PASSED GATE' : 'FAILED GATE'}
              </Badge>
              <p className="mt-1 text-xs text-slate-400">
                {overview.latest_evaluation.model_version} · {formatRelative(overview.latest_evaluation.created_at)}
              </p>
            </>
          ) : (
            <p className="text-xs text-slate-400">No evaluation recorded yet.</p>
          )}
        </Panel>
      </div>

      <Panel
        title="Predicted risks"
        description="Ranked failure and capacity risks from the active model. Mark outcomes to build labelled feedback."
        actions={<RefreshButton onClick={() => void risksState.reload({ silent: true })} busy={risksState.refreshing} />}
      >
        {risksState.error ? (
          <ErrorNotice error={risksState.error} title="Could not load risks" />
        ) : openRisks.length === 0 ? (
          <EmptyState title="No open predicted risks" description="Run analysis after telemetry has accumulated history." />
        ) : (
          <div className="space-y-3">
            {openRisks.map((risk) => (
              <RiskCard
                key={risk.id}
                risk={risk}
                canFeedback={feedbackSent !== risk.id}
                onFeedback={(id, label) => void sendFeedback(id, label)}
              />
            ))}
          </div>
        )}
      </Panel>

      <div className="grid gap-4 lg:grid-cols-2">
        <Panel title="Capacity exhaustion forecasts" description="Time until disk, memory or CPU reaches its risk threshold.">
          {capacityState.loading ? (
            <LoadingState />
          ) : capacityState.error ? (
            <ErrorNotice error={capacityState.error} title="Could not load capacity forecasts" />
          ) : (capacityState.data ?? []).length === 0 ? (
            <EmptyState title="No capacity forecasts yet" description="Forecasts need several days of telemetry per target." />
          ) : (
            <div className="space-y-2">
              {(capacityState.data ?? []).map((item) => (
                <div key={`${item.target_id}-${item.metric}`} className="rounded border border-ink-700/70 p-2 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-slate-100">
                      {item.target_name} · {item.label}
                    </span>
                    <Badge tone={item.eta_minutes !== null ? 'warning' : 'neutral'}>{formatHours(item.eta_minutes)}</Badge>
                  </div>
                  <p className="mt-1 text-slate-400">
                    Latest {formatValue(item.latest_value)} → threshold {formatValue(item.threshold)} · confidence {formatPercent(item.confidence)}
                  </p>
                  <ForecastChart points={item.points} threshold={item.threshold} />
                </div>
              ))}
            </div>
          )}
        </Panel>

        <Panel title="Forecast explorer" description="Predicted value with uncertainty interval and threshold (dashed).">
          <form className="grid gap-3 sm:grid-cols-2" onSubmit={(e) => void runForecast(e)}>
            <Field label="Target" htmlFor="pf-target">
              <Select
                id="pf-target"
                value={targetId}
                onChange={(e) => {
                  setTargetId(e.target.value);
                  const first = (profilesState.data ?? []).find((p) => p.target_id === e.target.value)?.metric;
                  if (first) setMetric(first);
                }}
              >
                <option value="">Select a target…</option>
                {profileTargets.map(([id, name]) => (
                  <option key={id} value={id}>
                    {name}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Metric" htmlFor="pf-metric">
              {profileMetrics.length > 0 ? (
                <Select id="pf-metric" value={metric} onChange={(e) => setMetric(e.target.value)}>
                  {profileMetrics.map((m) => (
                    <option key={m} value={m}>
                      {m}
                    </option>
                  ))}
                </Select>
              ) : (
                <input
                  id="pf-metric"
                  className="w-full rounded border border-ink-700 bg-ink-900 px-2 py-1.5 text-sm text-slate-100"
                  value={metric}
                  onChange={(e) => setMetric(e.target.value)}
                />
              )}
            </Field>
            <Field label="Horizon" htmlFor="pf-horizon">
              <Select id="pf-horizon" value={horizon} onChange={(e) => setHorizon(Number(e.target.value))}>
                <option value={24}>24 hours</option>
                <option value={72}>72 hours</option>
                <option value={168}>7 days</option>
                <option value={336}>14 days</option>
              </Select>
            </Field>
            <div className="flex items-end">
              <Button type="submit" size="sm" variant="secondary" disabled={!targetId}>
                Forecast
              </Button>
            </div>
          </form>
          {forecastError && <ErrorNotice error={forecastError} title="Could not build forecast" />}
          {forecastData && (
            <div className="mt-3">
              <p className="text-xs text-slate-400">
                Latest observed {formatValue(forecastData.latest_value)} · predicted {formatValue(forecastData.points.at(-1)?.value)} ·
                threshold {formatValue(forecastData.threshold)} · confidence {formatPercent(forecastData.confidence)} · {forecastData.method ?? 'no model'}
              </p>
              <ForecastChart points={forecastData.points} threshold={forecastData.threshold} />
            </div>
          )}
        </Panel>
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <Panel title="Behaviour profiles" description="Learned hourly baselines per target and metric.">
          {profilesState.loading ? (
            <LoadingState />
          ) : (profilesState.data ?? []).length === 0 ? (
            <EmptyState title="No profiles yet" description="Profiles are computed during analysis once enough history exists." />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="text-slate-400">
                  <tr>
                    <th className="py-1 pr-3">Target</th>
                    <th className="py-1 pr-3">Metric</th>
                    <th className="py-1 pr-3">Samples</th>
                    <th className="py-1">Computed</th>
                  </tr>
                </thead>
                <tbody>
                  {(profilesState.data ?? []).slice(0, 30).map((p) => (
                    <tr key={p.id} className="border-t border-ink-800">
                      <td className="py-1 pr-3 text-slate-200">{p.target_name ?? p.target_id}</td>
                      <td className="py-1 pr-3 text-slate-300">{p.metric}</td>
                      <td className="py-1 pr-3 text-slate-300">{p.sample_count}</td>
                      <td className="py-1 text-slate-400">{formatRelative(p.computed_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Panel>

        <Panel title="Anomaly history" description="Multivariate anomalies compared with each target's learned behaviour.">
          {anomaliesState.loading ? (
            <LoadingState />
          ) : (anomaliesState.data ?? []).length === 0 ? (
            <EmptyState title="No anomalies detected" />
          ) : (
            <div className="space-y-2">
              {(anomaliesState.data ?? []).map((a) => (
                <div key={a.id} className="flex flex-wrap items-center justify-between gap-2 rounded border border-ink-700/70 p-2 text-xs">
                  <div>
                    <span className="text-slate-100">{a.target_name ?? a.target_id}</span>
                    <span className="text-slate-400"> · {a.dominant_metric ?? 'multivariate'} · score {formatValue(a.score)}</span>
                  </div>
                  <div className="flex items-center gap-2">
                    {a.suppressed && <Badge tone="neutral">SUPPRESSED</Badge>}
                    <Badge tone={a.verdict === 'anomalous' ? 'danger' : a.verdict === 'suspicious' ? 'warning' : 'success'}>
                      {titleCase(a.verdict)}
                    </Badge>
                    <span className="text-slate-500">{formatRelative(a.evaluated_at)}</span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Panel>
      </div>

      <Panel
        title="Model performance and drift"
        description="Deterministic evaluation harness results and feature-distribution drift. Promotion is never automatic."
        actions={
          canOperate ? (
            <Button size="sm" variant="secondary" loading={busy} onClick={() => void evaluate()}>
              <Activity className="h-3.5 w-3.5" aria-hidden="true" /> Run evaluation
            </Button>
          ) : undefined
        }
      >
        <div className="grid gap-4 lg:grid-cols-2">
          <div>
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-400">Versions</h3>
            <ul className="mt-2 space-y-1 text-xs">
              {(modelsState.data ?? []).flatMap((m) =>
                m.versions.map((v) => (
                  <li key={v.id} className="flex flex-wrap items-center justify-between gap-2 rounded border border-ink-700/70 px-2 py-1.5">
                    <span className="text-slate-200">
                      {v.version} <span className="text-slate-500">({titleCase(v.status)})</span>
                    </span>
                    <span className="text-slate-400">
                      recall {formatValue(v.metrics?.recall)} · precision {formatValue(v.metrics?.precision)} · lead time{' '}
                      {formatValue(v.metrics?.mean_lead_time_hours)}h
                    </span>
                  </li>
                )),
              )}
            </ul>
            {overview.latest_evaluation && (
              <p className="mt-2 text-xs text-slate-400">
                Latest gate: {titleCase(overview.latest_evaluation.dataset_name)} seed {overview.latest_evaluation.seed},{' '}
                {overview.latest_evaluation.passed_gate ? 'all checks passed' : 'gate not passed'}.
              </p>
            )}
          </div>
          <div>
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-400">Drift (PSI)</h3>
            {drift.latest.length === 0 ? (
              <p className="mt-2 text-xs text-slate-400">No drift snapshots yet.</p>
            ) : (
              <table className="mt-2 w-full text-left text-xs">
                <thead className="text-slate-400">
                  <tr>
                    <th className="py-1 pr-2">Target</th>
                    <th className="py-1 pr-2">Metric</th>
                    <th className="py-1 pr-2">PSI</th>
                    <th className="py-1">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {drift.latest.map((row) => (
                    <tr key={`${row.target_id}-${row.metric}`} className="border-t border-ink-800">
                      <td className="py-1 pr-2 text-slate-200">
                        {driftState.data?.snapshots.find((s) => s.target_id === row.target_id)?.target_name ?? row.target_id.slice(0, 8)}
                      </td>
                      <td className="py-1 pr-2 text-slate-300">{row.metric}</td>
                      <td className="py-1 pr-2 text-slate-300">{formatValue(row.psi)}</td>
                      <td className="py-1">
                        <Badge tone={DRIFT_TONE[row.status] ?? 'neutral'}>{row.status.toUpperCase()}</Badge>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>
      </Panel>
    </div>
  );
}
