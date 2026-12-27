import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { ChevronRight, Cpu, Database, Play, Plus, Radio, Search } from 'lucide-react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { dashboardApi, telemetryApi } from '../api/endpoints';
import type {
  CollectionResult,
  EnvironmentGroup,
  InfraTarget,
  MonitoringSourceInfo,
  TargetKind,
  TargetStatus,
} from '../api/types';
import TargetFormModal from '../components/TargetFormModal';
import { UsageBar } from '../components/TelemetryChart';
import {
  Badge,
  Button,
  EmptyState,
  ErrorNotice,
  Input,
  LoadingState,
  Notice,
  PageHeader,
  Panel,
  RefreshButton,
  Select,
} from '../components/ui';
import { useResource } from '../hooks/useResource';
import { cx, formatPercent, formatRelative, pluralize, titleCase } from '../lib/format';
import {
  collectionSummaryText,
  formatMetricValue,
  formatThroughput,
  TARGET_KINDS,
  TARGET_STATUSES,
  TARGET_STATUS_TONES,
} from '../lib/telemetry';

function SourceIcon({ kind }: { kind: string }) {
  const Icon = kind.includes('telemetry') || kind.includes('metric') ? Radio : kind.includes('log') ? Database : Cpu;
  return (
    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-ink-800 text-accent-400 ring-1 ring-inset ring-ink-600">
      <Icon className="h-4 w-4" aria-hidden="true" />
    </span>
  );
}

function SourceCard({ source }: { source: MonitoringSourceInfo }) {
  return (
    <Panel
      title={
        <span className="flex items-center gap-2.5">
          <SourceIcon kind={source.kind} />
          <span>
            {source.name}
            <span className="mt-0.5 block text-[11px] font-normal text-slate-400">{titleCase(source.kind)}</span>
          </span>
        </span>
      }
      actions={
        <Badge tone={source.simulated ? 'warning' : source.status === 'configured' || source.status === 'connected' ? 'success' : 'neutral'}>
          {source.simulated ? 'Simulated' : titleCase(source.status)}
        </Badge>
      }
    >
      <p className="text-xs leading-relaxed text-slate-300">{source.detail}</p>
      <dl className="mt-4 grid grid-cols-2 gap-3 text-xs">
        <div className="rounded-lg bg-ink-900/60 px-3 py-2">
          <dt className="text-[11px] text-slate-400">Interval</dt>
          <dd className="mt-0.5 font-medium text-slate-200">
            {source.interval_seconds ? `Every ${source.interval_seconds}s` : 'Not running'}
          </dd>
        </div>
        <div className="rounded-lg bg-ink-900/60 px-3 py-2">
          <dt className="text-[11px] text-slate-400">Last sweep</dt>
          <dd className="mt-0.5 font-medium text-slate-200">{formatRelative(source.last_sweep_at)}</dd>
        </div>
      </dl>
    </Panel>
  );
}

function EnvironmentCard({ group }: { group: EnvironmentGroup }) {
  const total = Math.max(1, group.total_services);
  const segments = [
    { key: 'healthy', label: 'Healthy', count: group.healthy, bar: 'bg-emerald-400', text: 'text-emerald-300' },
    { key: 'degraded', label: 'Degraded', count: group.degraded, bar: 'bg-amber-400', text: 'text-amber-300' },
    { key: 'down', label: 'Down', count: group.down, bar: 'bg-rose-500', text: 'text-rose-300' },
    { key: 'unknown', label: 'Unknown', count: group.unknown, bar: 'bg-slate-500', text: 'text-slate-300' },
  ];
  return (
    <div className="rounded-xl border border-ink-700/70 bg-ink-900/50 p-4">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-slate-100">{titleCase(group.environment)}</h3>
        <Badge tone="neutral">{pluralize(group.total_services, 'service')}</Badge>
      </div>
      <div
        className="mt-3 flex h-2 w-full overflow-hidden rounded-full bg-ink-700"
        role="img"
        aria-label={`${group.environment}: ${group.healthy} healthy, ${group.degraded} degraded, ${group.down} down, ${group.unknown} unknown`}
      >
        {segments.map(
          (segment) =>
            segment.count > 0 && (
              <span
                key={segment.key}
                className={cx(segment.bar, 'h-full')}
                style={{ width: `${(segment.count / total) * 100}%` }}
              />
            ),
        )}
      </div>
      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1.5 text-xs sm:grid-cols-4">
        {segments.map((segment) => (
          <div key={segment.key}>
            <dt className="text-[11px] text-slate-400">{segment.label}</dt>
            <dd className={cx('mt-0.5 font-semibold', segment.count > 0 ? segment.text : 'text-slate-400')}>
              {segment.count}
              <span className="ml-1 text-[10px] font-normal text-slate-400">
                {formatPercent(segment.count, group.total_services)}
              </span>
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function StatTile({
  label,
  value,
  detail,
}: {
  label: string;
  value: string;
  detail?: string;
}) {
  return (
    <div className="rounded-xl border border-ink-700/70 bg-ink-900/50 px-4 py-3">
      <p className="text-[11px] font-medium uppercase tracking-wide text-slate-400">{label}</p>
      <p className="mt-1 text-lg font-semibold tabular-nums text-slate-50">{value}</p>
      {detail && <p className="mt-0.5 text-[11px] text-slate-400">{detail}</p>}
    </div>
  );
}

function TargetCard({
  target,
  thresholds,
}: {
  target: InfraTarget;
  thresholds?: {
    cpu_degraded_percent: number;
    memory_degraded_percent: number;
    disk_degraded_percent: number;
    container_cpu_degraded_percent: number;
  };
}) {
  const metrics = target.latest_metrics;
  const container = target.kind === 'container';
  const cpuWarn = container ? thresholds?.container_cpu_degraded_percent : thresholds?.cpu_degraded_percent;
  const crit = 100;
  return (
    <Panel
      title={
        <Link
          to={`/infrastructure/targets/${target.id}`}
          className="text-sm font-semibold text-slate-100 hover:text-sky-300"
        >
          {target.name}
        </Link>
      }
      description={
        <span className="block truncate font-mono text-[11px] text-slate-400">
          {titleCase(target.kind)} · {target.environment} · {target.job} · {target.instance}
        </span>
      }
      actions={
        <div className="flex flex-wrap items-center justify-end gap-1.5">
          {!target.enabled && <Badge tone="neutral">Paused</Badge>}
          <Badge tone={TARGET_STATUS_TONES[target.status]}>{titleCase(target.status)}</Badge>
        </div>
      }
    >
      <p className="min-h-[2rem] text-xs leading-relaxed text-slate-300">
        {target.last_status_message ?? 'No status message yet.'}
      </p>
      <div className="mt-4 space-y-3">
        <UsageBar label="CPU" value={metrics.cpu_usage_percent} warnAt={cpuWarn} critAt={crit} />
        <UsageBar
          label="Memory"
          value={metrics.memory_usage_percent}
          warnAt={thresholds?.memory_degraded_percent}
          critAt={crit}
        />
        <UsageBar
          label="Disk"
          value={metrics.disk_usage_percent}
          warnAt={thresholds?.disk_degraded_percent}
          critAt={crit}
        />
      </div>
      <div className="mt-4 grid grid-cols-2 gap-3 text-xs">
        <div className="rounded-lg bg-ink-900/60 px-3 py-2">
          <p className="text-[11px] text-slate-400">Network receive</p>
          <p className="mt-0.5 font-medium tabular-nums text-slate-200">
            {formatThroughput(metrics.network_receive_bps)}
          </p>
        </div>
        <div className="rounded-lg bg-ink-900/60 px-3 py-2">
          <p className="text-[11px] text-slate-400">Network transmit</p>
          <p className="mt-0.5 font-medium tabular-nums text-slate-200">
            {formatThroughput(metrics.network_transmit_bps)}
          </p>
        </div>
      </div>
      <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-ink-700/70 pt-3 text-[11px] text-slate-400">
        <span>Collected {formatRelative(target.last_collected_at)}</span>
        <Link
          to={`/infrastructure/targets/${target.id}`}
          className="inline-flex items-center gap-1 font-medium text-sky-300 hover:text-sky-200"
        >
          Details
          <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
        </Link>
      </div>
    </Panel>
  );
}

export default function InfrastructurePage() {
  const telemetry = useResource(() => telemetryApi.overview(), [], { refreshMs: 15000 });
  const status = useResource(() => telemetryApi.status(), [], { refreshMs: 30000 });
  const targets = useResource(() => telemetryApi.targets(), [], { refreshMs: 30000 });
  const overview = useResource(() => dashboardApi.infrastructure(), [], { refreshMs: 30000 });

  const [search, setSearch] = useState('');
  const [kindFilter, setKindFilter] = useState<TargetKind | ''>('');
  const [statusFilter, setStatusFilter] = useState<TargetStatus | ''>('');
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<InfraTarget | null>(null);
  const [collecting, setCollecting] = useState(false);
  const [collectResult, setCollectResult] = useState<CollectionResult | null>(null);
  const [collectError, setCollectError] = useState<ApiError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const info = telemetry.data;
  const collector = status.data;
  const infrastructure = overview.data;
  const allTargets = targets.data?.items ?? [];

  const filtered = useMemo(() => {
    const query = search.trim().toLowerCase();
    return allTargets.filter((target) => {
      if (kindFilter && target.kind !== kindFilter) return false;
      if (statusFilter && target.status !== statusFilter) return false;
      if (!query) return true;
      return [target.name, target.job, target.instance, target.container_name ?? '', target.environment, target.owner]
        .join(' ')
        .toLowerCase()
        .includes(query);
    });
  }, [allTargets, search, kindFilter, statusFilter]);

  const hasFilters = Boolean(search.trim() || kindFilter || statusFilter);

  const refreshAll = () => {
    void telemetry.reload({ silent: true });
    void status.reload({ silent: true });
    void targets.reload({ silent: true });
    void overview.reload({ silent: true });
  };

  const handleCollect = async () => {
    setCollecting(true);
    setCollectError(null);
    setCollectResult(null);
    setNotice(null);
    try {
      const result = await telemetryApi.collect();
      setCollectResult(result);
      refreshAll();
    } catch (caught) {
      setCollectError(toApiError(caught));
    } finally {
      setCollecting(false);
    }
  };

  const openCreate = () => {
    setEditing(null);
    setFormOpen(true);
  };

  const statusError = status.error ?? telemetry.error;
  const prometheusConfigured = collector?.prometheus_configured ?? info?.prometheus_configured ?? false;
  const prometheusReachable = collector?.prometheus_reachable ?? info?.prometheus_reachable ?? null;
  const prometheusError = collector?.prometheus_error ?? info?.prometheus_error ?? null;
  const telemetryEnabled = collector?.enabled ?? info?.enabled ?? true;
  const lastCollectedAt = info?.last_collection_at ?? collector?.last_collection_at ?? null;

  return (
    <div className="space-y-5">
      <PageHeader
        title="Infrastructure"
        description="Live host and container telemetry collected from Prometheus, plus monitoring sources and service health."
        actions={
          <>
            <RefreshButton onClick={refreshAll} busy={telemetry.refreshing || targets.refreshing || overview.refreshing} />
            <Button variant="secondary" size="sm" onClick={() => void handleCollect()} loading={collecting}>
              <Play className="h-3.5 w-3.5" aria-hidden="true" />
              Collect now
            </Button>
            <Button variant="primary" size="sm" onClick={openCreate}>
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              Register target
            </Button>
          </>
        }
      />

      {notice && <Notice tone="success">{notice}</Notice>}
      {statusError && (
        <ErrorNotice
          error={statusError}
          title="Could not load telemetry status"
          onRetry={() => void (collector ? telemetry.reload() : status.reload())}
        />
      )}
      {collectError && <ErrorNotice error={collectError} title="Collection failed" />}
      {collectResult && (
        <Notice tone={collectResult.skipped || collectResult.prometheus_reachable === false ? 'warning' : 'success'}>
          <span className="font-medium">
            {collectResult.skipped
              ? 'Collection did not run.'
              : collectResult.prometheus_reachable === false
                ? 'Prometheus is unreachable.'
                : 'Collection finished.'}
          </span>{' '}
          {collectionSummaryText(collectResult)}
        </Notice>
      )}

      {!statusError && !telemetryEnabled && (
        <Notice tone="warning">
          <span className="font-medium">Telemetry collection is turned off.</span> No new samples are collected
          and targets keep their last known status.{' '}
          <Link to="/settings" className="font-medium text-sky-300 hover:text-sky-200">
            Open telemetry settings
          </Link>
        </Notice>
      )}
      {!statusError && telemetryEnabled && !prometheusConfigured && (
        <Notice tone="info">
          <span className="font-medium">Prometheus is not connected.</span> Set PROMETHEUS_URL on the backend
          (docker compose starts Prometheus for you) and restart it to collect real host and container metrics.
          Until then targets stay unknown; HTTP-probed services and the optional legacy demo simulator still
          work.
        </Notice>
      )}
      {!statusError && telemetryEnabled && prometheusConfigured && prometheusReachable === false && (
        <Notice tone="warning">
          <span className="font-medium">Prometheus is unreachable.</span>{' '}
          {prometheusError ?? 'The last query failed.'} Targets keep their previous status and no new samples are
          written until Prometheus recovers.
        </Notice>
      )}
      {!statusError && telemetryEnabled && prometheusConfigured && prometheusReachable === true && (
        <Notice tone="success">
          <span className="font-medium">Prometheus connected</span> at{' '}
          <span className="font-mono">{collector?.prometheus_url ?? ''}</span>. Last collection{' '}
          {formatRelative(lastCollectedAt)}.
        </Notice>
      )}

      {info && (
        <section aria-label="Telemetry overview" className="space-y-3">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-6">
            <StatTile
              label="Targets"
              value={`${info.targets.healthy} / ${info.targets.enabled}`}
              detail={`healthy of ${pluralize(info.targets.enabled, 'enabled target')}${info.targets.down ? ` · ${info.targets.down} down` : ''}${info.targets.degraded ? ` · ${info.targets.degraded} degraded` : ''}`}
            />
            <StatTile label="Avg CPU" value={formatMetricValue('cpu_usage_percent', info.averages.cpu_usage_percent)} />
            <StatTile
              label="Avg memory"
              value={formatMetricValue('memory_usage_percent', info.averages.memory_usage_percent)}
            />
            <StatTile
              label="Avg disk"
              value={formatMetricValue('disk_usage_percent', info.averages.disk_usage_percent)}
            />
            <StatTile
              label="Network"
              value={`↓ ${formatThroughput(info.network.receive_bps)}`}
              detail={`↑ ${formatThroughput(info.network.transmit_bps)} transmit`}
            />
            <StatTile
              label="Firing alerts"
              value={String(info.firing_alerts)}
              detail={`Last collection ${formatRelative(lastCollectedAt)}`}
            />
          </div>
          {info.last_collection_summary && (
            <p className="text-[11px] text-slate-400">
              Last collection: {collectionSummaryText(info.last_collection_summary)}
            </p>
          )}
        </section>
      )}

      {telemetry.loading && !info && !statusError && <LoadingState label="Loading telemetry overview…" />}

      {targets.error && (
        <ErrorNotice
          error={targets.error}
          title="Could not load telemetry targets"
          onRetry={() => void targets.reload()}
        />
      )}

      <section aria-labelledby="targets-heading" className="space-y-3">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 id="targets-heading" className="text-sm font-semibold text-slate-100">
              Telemetry targets
            </h2>
            <p className="text-xs text-slate-400">
              Hosts and containers collected from Prometheus, with their latest readings.
            </p>
          </div>
          <span className="text-[11px] text-slate-400">
            {pluralize(filtered.length, 'target')}
            {hasFilters ? ` of ${allTargets.length}` : ''}
          </span>
        </div>

        <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_auto_auto]">
          <div className="relative">
            <Search
              className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400"
              aria-hidden="true"
            />
            <Input
              type="search"
              aria-label="Search targets"
              placeholder="Search name, job, instance or owner"
              className="pl-8"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
            />
          </div>
          <Select
            aria-label="Filter by kind"
            value={kindFilter}
            onChange={(event) => setKindFilter(event.target.value as TargetKind | '')}
            className="sm:w-40"
          >
            <option value="">All kinds</option>
            {TARGET_KINDS.map((kind) => (
              <option key={kind} value={kind}>
                {titleCase(kind)}
              </option>
            ))}
          </Select>
          <Select
            aria-label="Filter by status"
            value={statusFilter}
            onChange={(event) => setStatusFilter(event.target.value as TargetStatus | '')}
            className="sm:w-40"
          >
            <option value="">All statuses</option>
            {TARGET_STATUSES.map((value) => (
              <option key={value} value={value}>
                {titleCase(value)}
              </option>
            ))}
          </Select>
        </div>

        {targets.loading && !targets.data && <LoadingState label="Loading telemetry targets…" />}

        {targets.data && allTargets.length === 0 && (
          <EmptyState
            title="No telemetry targets yet"
            description="Register a host or container and match its Prometheus job and instance labels. Targets appear here once a collection runs."
            action={
              <Button variant="primary" size="sm" onClick={openCreate}>
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                Register target
              </Button>
            }
          />
        )}

        {targets.data && allTargets.length > 0 && filtered.length === 0 && (
          <EmptyState
            title="No targets match these filters"
            description="Try a different search term, kind or status."
            action={
              <Button
                size="sm"
                variant="secondary"
                onClick={() => {
                  setSearch('');
                  setKindFilter('');
                  setStatusFilter('');
                }}
              >
                Clear filters
              </Button>
            }
          />
        )}

        {filtered.length > 0 && (
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {filtered.map((target) => (
              <TargetCard key={target.id} target={target} thresholds={collector?.thresholds} />
            ))}
          </div>
        )}
      </section>

      {overview.error && (
        <ErrorNotice
          error={overview.error}
          title="Could not load infrastructure overview"
          onRetry={() => void overview.reload()}
        />
      )}

      {overview.loading && !infrastructure && !overview.error && (
        <LoadingState label="Loading monitoring sources…" />
      )}

      {infrastructure && (
        <>
          <section aria-labelledby="sources-heading" className="space-y-3">
            <div className="flex items-end justify-between gap-2">
              <div>
                <h2 id="sources-heading" className="text-sm font-semibold text-slate-100">
                  Monitoring sources
                </h2>
                <p className="text-xs text-slate-400">Where service health values come from.</p>
              </div>
              <span className="text-[11px] text-slate-400">Updated {formatRelative(infrastructure.generated_at)}</span>
            </div>
            <div className="grid gap-4 md:grid-cols-2">
              {infrastructure.sources.map((source) => (
                <SourceCard key={source.key} source={source} />
              ))}
            </div>
          </section>

          <Panel
            title="Health by environment"
            description="Service status counts from the service registry's latest checks."
          >
            {infrastructure.environments.length === 0 ? (
              <EmptyState
                title="No services registered yet"
                description="Register a service to track its health from Prometheus, an HTTP probe or the legacy simulator."
                action={
                  <Link
                    to="/services"
                    className="inline-flex items-center rounded-lg border border-sky-400/60 bg-sky-500 px-3.5 py-2 text-sm font-semibold text-ink-950 hover:bg-sky-400"
                  >
                    Go to service registry
                  </Link>
                }
              />
            ) : (
              <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
                {infrastructure.environments.map((group) => (
                  <EnvironmentCard key={group.environment} group={group} />
                ))}
              </div>
            )}
          </Panel>
        </>
      )}

      <TargetFormModal
        open={formOpen}
        target={editing}
        onClose={() => {
          setFormOpen(false);
          setEditing(null);
        }}
        onSaved={(saved, wasEditing) => {
          setFormOpen(false);
          setEditing(null);
          setNotice(wasEditing ? `Saved ${saved.name}.` : `Registered ${saved.name}.`);
          refreshAll();
        }}
      />
    </div>
  );
}
