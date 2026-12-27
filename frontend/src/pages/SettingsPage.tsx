import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { Play, Save } from 'lucide-react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { dashboardApi, healthApi, monitoringApi, telemetryApi } from '../api/endpoints';
import { useAuth } from '../auth/AuthContext';
import {
  Badge,
  Button,
  checkboxClass,
  ErrorNotice,
  Field,
  Input,
  LoadingState,
  Notice,
  PageHeader,
  Panel,
  RefreshButton,
} from '../components/ui';
import { useResource } from '../hooks/useResource';
import { formatDateTime, formatRelative, titleCase } from '../lib/format';
import { sweepSummary } from '../lib/sweep';
import { collectionSummaryText } from '../lib/telemetry';

const RESERVED_INTEGRATIONS = [
  {
    name: 'RAG knowledge base',
    detail: 'A retrieval interface is reserved for runbooks and past incidents. Nothing is indexed or queried yet.',
  },
  {
    name: 'MCP tool gateway',
    detail: 'A tool provider interface is reserved for external tools. No MCP tools are exposed yet.',
  },
  {
    name: 'Approval-gated remediation',
    detail: 'A remediation interface is reserved. SENTINEL never changes infrastructure today.',
  },
];

export default function SettingsPage() {
  const { user } = useAuth();
  const settings = useResource(() => monitoringApi.getSettings(), [], { refreshMs: 15000 });
  const status = useResource(() => monitoringApi.status(), [], { refreshMs: 10000 });
  const health = useResource(() => healthApi.live(), [], { refreshMs: 30000 });
  const telSettings = useResource(() => telemetryApi.getSettings(), [], { refreshMs: 15000 });
  const telStatus = useResource(() => telemetryApi.status(), [], { refreshMs: 10000 });
  const telOverview = useResource(() => telemetryApi.overview(), [], { refreshMs: 15000 });
  const infraOverview = useResource(() => dashboardApi.infrastructure(), [], { refreshMs: 15000 });

  const [enabled, setEnabled] = useState(true);
  const [interval, setIntervalValue] = useState('15');
  const [synced, setSynced] = useState(false);
  const [saveBusy, setSaveBusy] = useState(false);
  const [sweepBusy, setSweepBusy] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [apiError, setApiError] = useState<ApiError | null>(null);
  const [banner, setBanner] = useState<string | null>(null);

  const [telEnabled, setTelEnabled] = useState(true);
  const [telInterval, setTelIntervalValue] = useState('30');
  const [telSynced, setTelSynced] = useState(false);
  const [telSaveBusy, setTelSaveBusy] = useState(false);
  const [telCollectBusy, setTelCollectBusy] = useState(false);
  const [telFormError, setTelFormError] = useState<string | null>(null);
  const [telApiError, setTelApiError] = useState<ApiError | null>(null);
  const [telBanner, setTelBanner] = useState<string | null>(null);

  useEffect(() => {
    if (settings.data && !synced) {
      setEnabled(settings.data.enabled);
      setIntervalValue(String(settings.data.interval_seconds));
      setSynced(true);
    }
  }, [settings.data, synced]);

  useEffect(() => {
    if (telSettings.data && !telSynced) {
      setTelEnabled(telSettings.data.enabled);
      setTelIntervalValue(String(telSettings.data.interval_seconds));
      setTelSynced(true);
    }
  }, [telSettings.data, telSynced]);

  const handleSave = async (event: FormEvent) => {
    event.preventDefault();
    const seconds = Number(interval);
    if (!Number.isInteger(seconds) || seconds < 5 || seconds > 3600) {
      setFormError('Interval must be a whole number of seconds between 5 and 3600.');
      return;
    }
    setSaveBusy(true);
    setFormError(null);
    setApiError(null);
    setBanner(null);
    try {
      const updated = await monitoringApi.updateSettings({ enabled, interval_seconds: seconds });
      setEnabled(updated.enabled);
      setIntervalValue(String(updated.interval_seconds));
      setBanner('Simulator settings saved.');
      void settings.reload({ silent: true });
      void status.reload({ silent: true });
    } catch (caught) {
      setApiError(toApiError(caught));
    } finally {
      setSaveBusy(false);
    }
  };

  const handleSweep = async () => {
    setSweepBusy(true);
    setApiError(null);
    setBanner(null);
    try {
      const result = await monitoringApi.runSweep();
      setBanner(sweepSummary(result));
      void settings.reload({ silent: true });
      void status.reload({ silent: true });
    } catch (caught) {
      setApiError(toApiError(caught));
    } finally {
      setSweepBusy(false);
    }
  };

  const handleTelemetrySave = async (event: FormEvent) => {
    event.preventDefault();
    const min = telSettings.data?.min_interval_seconds ?? 5;
    const max = telSettings.data?.max_interval_seconds ?? 3600;
    const seconds = Number(telInterval);
    if (!Number.isInteger(seconds) || seconds < min || seconds > max) {
      setTelFormError(`Interval must be a whole number of seconds between ${min} and ${max}.`);
      return;
    }
    setTelSaveBusy(true);
    setTelFormError(null);
    setTelApiError(null);
    setTelBanner(null);
    try {
      const updated = await telemetryApi.updateSettings({ enabled: telEnabled, interval_seconds: seconds });
      setTelEnabled(updated.enabled);
      setTelIntervalValue(String(updated.interval_seconds));
      setTelBanner('Telemetry collector settings saved.');
      void telSettings.reload({ silent: true });
      void telStatus.reload({ silent: true });
    } catch (caught) {
      setTelApiError(toApiError(caught));
    } finally {
      setTelSaveBusy(false);
    }
  };

  const handleCollect = async () => {
    setTelCollectBusy(true);
    setTelApiError(null);
    setTelBanner(null);
    try {
      const result = await telemetryApi.collect();
      setTelBanner(collectionSummaryText(result));
      void telSettings.reload({ silent: true });
      void telStatus.reload({ silent: true });
      void telOverview.reload({ silent: true });
    } catch (caught) {
      setTelApiError(toApiError(caught));
    } finally {
      setTelCollectBusy(false);
    }
  };

  const runtime = status.data;
  const healthData = health.data;
  const telRuntime = telStatus.data;
  const telInfo = telOverview.data;

  return (
    <div className="space-y-5">
      <PageHeader
        title="Settings"
        description="Account, telemetry collector, legacy simulator, system health and reserved integration points."
      />

      {banner && <Notice tone="success">{banner}</Notice>}
      {apiError && <ErrorNotice error={apiError} />}

      <div className="grid gap-4 lg:grid-cols-2">
        <Panel title="Account">
          {user ? (
            <dl className="grid grid-cols-2 gap-3 text-xs">
              <div className="rounded-lg bg-ink-900/60 px-3 py-2">
                <dt className="text-[11px] text-slate-400">Name</dt>
                <dd className="mt-0.5 text-slate-200">{user.full_name}</dd>
              </div>
              <div className="rounded-lg bg-ink-900/60 px-3 py-2">
                <dt className="text-[11px] text-slate-400">Email</dt>
                <dd className="mt-0.5 break-all text-slate-200">{user.email}</dd>
              </div>
              <div className="rounded-lg bg-ink-900/60 px-3 py-2">
                <dt className="text-[11px] text-slate-400">Role</dt>
                <dd className="mt-0.5">
                  <Badge tone="accent">{titleCase(user.role)}</Badge>
                </dd>
              </div>
              <div className="rounded-lg bg-ink-900/60 px-3 py-2">
                <dt className="text-[11px] text-slate-400">Session</dt>
                <dd className="mt-0.5 text-slate-200">Signed in with a bearer token</dd>
              </div>
            </dl>
          ) : (
            <p className="text-xs text-slate-400">Not signed in.</p>
          )}
        </Panel>

        <Panel
          title="API health"
          actions={
            <RefreshButton
              onClick={() => void health.reload({ silent: true })}
              busy={health.refreshing}
            />
          }
        >
          {health.error && (
            <ErrorNotice
              error={health.error}
              title="API health check failed"
              onRetry={() => void health.reload()}
            />
          )}
          {health.loading && !healthData && <LoadingState label="Checking API…" />}
          {healthData && (
            <dl className="grid grid-cols-2 gap-3 text-xs">
              <div className="rounded-lg bg-ink-900/60 px-3 py-2">
                <dt className="text-[11px] text-slate-400">Status</dt>
                <dd className="mt-0.5">
                  <Badge tone={healthData.status === 'ok' ? 'success' : 'danger'}>
                    {titleCase(healthData.status)}
                  </Badge>
                </dd>
              </div>
              <div className="rounded-lg bg-ink-900/60 px-3 py-2">
                <dt className="text-[11px] text-slate-400">Service</dt>
                <dd className="mt-0.5 text-slate-200">
                  {healthData.service} v{healthData.version}
                </dd>
              </div>
              <div className="rounded-lg bg-ink-900/60 px-3 py-2">
                <dt className="text-[11px] text-slate-400">Environment</dt>
                <dd className="mt-0.5 text-slate-200">{titleCase(healthData.environment)}</dd>
              </div>
              <div className="rounded-lg bg-ink-900/60 px-3 py-2">
                <dt className="text-[11px] text-slate-400">Checked</dt>
                <dd className="mt-0.5 text-slate-200">{formatDateTime(healthData.timestamp)}</dd>
              </div>
            </dl>
          )}
        </Panel>
      </div>

      <Panel
        title="Demo monitoring simulator (legacy)"
        description="The simulator generates labelled health checks for services explicitly assigned to it."
        actions={
          <Button size="sm" onClick={() => void handleSweep()} loading={sweepBusy}>
            <Play className="h-3 w-3" aria-hidden="true" />
            Run sweep now
          </Button>
        }
      >
        {runtime?.notice && (
          <div className="mb-4">
            <Notice tone="warning">{runtime.notice}</Notice>
          </div>
        )}

        <div className="grid gap-5 lg:grid-cols-2">
          <form onSubmit={handleSave} className="space-y-4" noValidate>
            {settings.loading && !settings.data && <LoadingState label="Loading settings…" />}
            {settings.error && (
              <ErrorNotice
                error={settings.error}
                title="Could not load simulator settings"
                onRetry={() => void settings.reload()}
              />
            )}
            <label className="flex items-start gap-3 rounded-lg border border-ink-700 bg-ink-900/60 px-3 py-2.5 text-sm text-slate-200">
              <input
                type="checkbox"
                className={`${checkboxClass} mt-0.5`}
                checked={enabled}
                onChange={(event) => setEnabled(event.target.checked)}
              />
              <span>
                Background simulator enabled
                <span className="block text-[11px] text-slate-400">
                  When on, a simulated monitoring sweep runs at the interval below.
                </span>
              </span>
            </label>
            <Field
              label="Interval (seconds)"
              htmlFor="simulator-interval"
              hint="Whole number between 5 and 3600. Applies to the background loop."
              error={formError ?? undefined}
            >
              <Input
                id="simulator-interval"
                type="number"
                inputMode="numeric"
                min={5}
                max={3600}
                step={1}
                value={interval}
                onChange={(event) => setIntervalValue(event.target.value)}
              />
            </Field>
            <div className="flex flex-wrap items-center gap-2">
              <Button type="submit" variant="primary" loading={saveBusy} disabled={!settings.data}>
                <Save className="h-3.5 w-3.5" aria-hidden="true" />
                Save settings
              </Button>
              {settings.data && (
                <span className="text-[11px] text-slate-400">
                  Last changed {formatRelative(settings.data.updated_at)}
                </span>
              )}
            </div>
          </form>

          <div className="space-y-3 rounded-xl border border-ink-700/70 bg-ink-900/40 p-4">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">Runtime status</h3>
            {status.loading && !runtime && <LoadingState label="Loading simulator status…" />}
            {status.error && (
              <ErrorNotice
                error={status.error}
                title="Could not load simulator status"
                onRetry={() => void status.reload()}
              />
            )}
            {runtime && (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={runtime.simulated ? 'warning' : 'success'}>
                    {runtime.simulated ? 'Simulated source' : 'Live source'}
                  </Badge>
                  <Badge tone={runtime.simulator_enabled ? 'success' : 'neutral'}>
                    {runtime.simulator_enabled ? 'Simulator enabled' : 'Simulator disabled'}
                  </Badge>
                  <Badge tone={runtime.background_loop_running ? 'accent' : 'neutral'}>
                    {runtime.background_loop_running ? 'Background loop running' : 'Background loop stopped'}
                  </Badge>
                </div>
                <dl className="grid grid-cols-2 gap-3 text-xs">
                  <div className="rounded-lg bg-ink-850/80 px-3 py-2">
                    <dt className="text-[11px] text-slate-400">Interval</dt>
                    <dd className="mt-0.5 text-slate-200">Every {runtime.interval_seconds}s</dd>
                  </div>
                  <div className="rounded-lg bg-ink-850/80 px-3 py-2">
                    <dt className="text-[11px] text-slate-400">Last sweep</dt>
                    <dd className="mt-0.5 text-slate-200">
                      {runtime.last_sweep_at ? formatRelative(runtime.last_sweep_at) : 'Not yet'}
                    </dd>
                  </div>
                </dl>
                {runtime.last_sweep_summary ? (
                  <p className="text-[11px] leading-relaxed text-slate-400">
                    Last sweep: {sweepSummary(runtime.last_sweep_summary)}
                  </p>
                ) : (
                  <p className="text-[11px] text-slate-400">No sweep has run yet.</p>
                )}
              </>
            )}
          </div>
        </div>
      </Panel>

      <Panel
        title="Telemetry observability"
        description="Prometheus collection, target health evaluation and Alertmanager webhook ingestion."
        actions={
          <Button size="sm" onClick={() => void handleCollect()} loading={telCollectBusy}>
            <Play className="h-3 w-3" aria-hidden="true" />
            Collect now
          </Button>
        }
      >
        {telApiError && <ErrorNotice error={telApiError} />}
        {telBanner && (
          <div className="mb-4">
            <Notice tone="success">{telBanner}</Notice>
          </div>
        )}
        <div className="grid gap-5 lg:grid-cols-2">
          <form onSubmit={handleTelemetrySave} className="space-y-4" noValidate>
            {telSettings.loading && !telSettings.data && <LoadingState label="Loading telemetry settings…" />}
            {telSettings.error && (
              <ErrorNotice
                error={telSettings.error}
                title="Could not load telemetry settings"
                onRetry={() => void telSettings.reload()}
              />
            )}
            <label className="flex items-start gap-3 rounded-lg border border-ink-700 bg-ink-900/60 px-3 py-2.5 text-sm text-slate-200">
              <input
                type="checkbox"
                className={`${checkboxClass} mt-0.5`}
                checked={telEnabled}
                onChange={(event) => setTelEnabled(event.target.checked)}
              />
              <span>
                Background telemetry collector enabled
                <span className="block text-[11px] text-slate-400">
                  When on, SENTINEL collects target metrics and evaluates rules at the interval below.
                </span>
              </span>
            </label>
            <Field
              label="Collection interval (seconds)"
              htmlFor="telemetry-interval"
              hint={`Whole number between ${telSettings.data?.min_interval_seconds ?? 5} and ${telSettings.data?.max_interval_seconds ?? 3600}.`}
              error={telFormError ?? undefined}
            >
              <Input
                id="telemetry-interval"
                type="number"
                inputMode="numeric"
                min={telSettings.data?.min_interval_seconds ?? 5}
                max={telSettings.data?.max_interval_seconds ?? 3600}
                step={1}
                value={telInterval}
                onChange={(event) => setTelIntervalValue(event.target.value)}
              />
            </Field>
            <div className="flex flex-wrap items-center gap-2">
              <Button type="submit" variant="primary" loading={telSaveBusy} disabled={!telSettings.data}>
                <Save className="h-3.5 w-3.5" aria-hidden="true" />
                Save telemetry settings
              </Button>
              {telSettings.data && (
                <span className="text-[11px] text-slate-400">
                  Last changed {formatRelative(telSettings.data.updated_at)}
                </span>
              )}
            </div>
          </form>

          <div className="space-y-3 rounded-xl border border-ink-700/70 bg-ink-900/40 p-4">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">Collector status</h3>
              <RefreshButton
                onClick={() => {
                  void telStatus.reload({ silent: true });
                  void telOverview.reload({ silent: true });
                }}
                busy={telStatus.refreshing}
              />
            </div>
            {telStatus.loading && !telRuntime && <LoadingState label="Checking telemetry status…" />}
            {telStatus.error && (
              <ErrorNotice
                error={telStatus.error}
                title="Could not load telemetry status"
                onRetry={() => void telStatus.reload()}
              />
            )}
            {telRuntime && (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <Badge
                    tone={
                      telRuntime.prometheus_reachable === true
                        ? 'success'
                        : telRuntime.prometheus_reachable === false
                          ? 'danger'
                          : telRuntime.prometheus_configured
                            ? 'warning'
                            : 'neutral'
                    }
                  >
                    {telRuntime.prometheus_reachable === true
                      ? 'Prometheus reachable'
                      : telRuntime.prometheus_reachable === false
                        ? 'Prometheus unreachable'
                        : telRuntime.prometheus_configured
                          ? 'Prometheus not checked'
                          : 'Prometheus not configured'}
                  </Badge>
                  <Badge tone={telRuntime.collector_running ? 'accent' : 'neutral'}>
                    {telRuntime.collector_running ? 'Collector running' : 'Collector stopped'}
                  </Badge>
                  <Badge tone={telRuntime.enabled ? 'success' : 'neutral'}>
                    {telRuntime.enabled ? 'Collection enabled' : 'Collection disabled'}
                  </Badge>
                </div>
                <dl className="grid grid-cols-2 gap-3 text-xs">
                  <div className="rounded-lg bg-ink-850/80 px-3 py-2">
                    <dt className="text-[11px] text-slate-400">Prometheus URL</dt>
                    <dd className="mt-0.5 break-all text-slate-200">
                      {telRuntime.prometheus_configured ? telRuntime.prometheus_url : 'Not configured'}
                    </dd>
                  </div>
                  <div className="rounded-lg bg-ink-850/80 px-3 py-2">
                    <dt className="text-[11px] text-slate-400">Interval</dt>
                    <dd className="mt-0.5 text-slate-200">Every {telRuntime.interval_seconds}s</dd>
                  </div>
                  <div className="rounded-lg bg-ink-850/80 px-3 py-2">
                    <dt className="text-[11px] text-slate-400">Last collection</dt>
                    <dd className="mt-0.5 text-slate-200">
                      {telRuntime.last_collection_at
                        ? formatDateTime(telRuntime.last_collection_at)
                        : 'Not yet'}
                    </dd>
                  </div>
                  <div className="rounded-lg bg-ink-850/80 px-3 py-2">
                    <dt className="text-[11px] text-slate-400">Targets</dt>
                    <dd className="mt-0.5 text-slate-200">
                      {telInfo
                        ? `${telInfo.targets.healthy} healthy · ${telInfo.targets.degraded} degraded · ${telInfo.targets.down} down`
                        : 'Not available'}
                    </dd>
                  </div>
                </dl>
                {telRuntime.prometheus_error && (
                  <p className="text-[11px] leading-relaxed text-rose-300">{telRuntime.prometheus_error}</p>
                )}
                <p className="text-[11px] leading-relaxed text-slate-400">
                  Last collection:{' '}
                  {collectionSummaryText(telSettings.data?.last_collection_summary ?? telRuntime.last_collection_summary)}
                </p>
                <p className="text-[11px] leading-relaxed text-slate-400">
                  Thresholds: CPU ≥ {telRuntime.thresholds.cpu_degraded_percent}% (containers ≥{' '}
                  {telRuntime.thresholds.container_cpu_degraded_percent}%), memory ≥{' '}
                  {telRuntime.thresholds.memory_degraded_percent}%, disk ≥{' '}
                  {telRuntime.thresholds.disk_degraded_percent}%, slow probe ≥{' '}
                  {telRuntime.thresholds.service_probe_slow_ms} ms.
                </p>
              </>
            )}
          </div>
        </div>
        {infraOverview.data && (
          <div className="mt-5 border-t border-ink-700/70 pt-4">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Active monitoring sources
            </h3>
            <ul className="mt-2 space-y-2">
              {infraOverview.data.sources
                .filter((source) => source.kind !== 'planned')
                .map((source) => (
                  <li
                    key={source.key}
                    className="flex flex-wrap items-center gap-2 rounded-lg border border-ink-700/70 bg-ink-900/40 px-3 py-2 text-xs"
                  >
                    <Badge tone={source.status === 'connected' || source.status === 'active' || source.status === 'configured' ? 'success' : source.status === 'unavailable' ? 'danger' : 'neutral'}>
                      {titleCase(source.status.replace('_', ' '))}
                    </Badge>
                    <span className="min-w-0 break-words font-medium text-slate-100">{source.name}</span>
                    {source.simulated && <Badge tone="warning">Demo</Badge>}
                    <span className="w-full break-words text-[11px] text-slate-400 sm:min-w-0 sm:w-auto sm:flex-1">
                      {source.detail}
                    </span>
                  </li>
                ))}
            </ul>
          </div>
        )}
      </Panel>

      <Panel
        title="Future integration hooks"
        description="Interfaces reserved for later phases. None of these are active in this build."
      >
        <ul className="grid gap-3 md:grid-cols-2">
          {RESERVED_INTEGRATIONS.map((item) => (
            <li key={item.name} className="rounded-xl border border-ink-700/70 bg-ink-900/40 px-4 py-3">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-sm font-medium text-slate-100">{item.name}</h3>
                <Badge tone="neutral">Reserved</Badge>
              </div>
              <p className="mt-1 text-xs leading-relaxed text-slate-400">{item.detail}</p>
            </li>
          ))}
        </ul>
      </Panel>
    </div>
  );
}
