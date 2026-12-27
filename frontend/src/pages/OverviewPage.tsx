import { Link } from 'react-router-dom';
import { Activity, BellRing, Boxes, ChevronRight, Radio, Server, Siren } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';

import { dashboardApi, telemetryApi } from '../api/endpoints';
import type { ActivityBucket } from '../api/types';
import {
  EmptyState,
  ErrorNotice,
  LoadingState,
  Notice,
  PageHeader,
  Panel,
  RefreshButton,
  SeverityBadge,
  StatusBadge,
} from '../components/ui';
import { useResource } from '../hooks/useResource';
import { cx, formatDateTime, formatRelative, pluralize, titleCase } from '../lib/format';
import { collectionSummaryText } from '../lib/telemetry';

const HOUR_FORMAT = new Intl.DateTimeFormat('en-US', {
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
});

function MetricTile({
  label,
  value,
  hint,
  icon: Icon,
  to,
  iconClass,
}: {
  label: string;
  value: string;
  hint: string;
  icon: LucideIcon;
  to: string;
  iconClass: string;
}) {
  return (
    <Link
      to={to}
      className="group rounded-xl border border-ink-700/80 bg-ink-850/80 p-4 transition-colors hover:border-ink-600 hover:bg-ink-800/70"
    >
      <div className="flex items-start justify-between gap-3">
        <p className="text-xs font-medium text-slate-400">{label}</p>
        <span className={cx('flex h-8 w-8 items-center justify-center rounded-lg ring-1 ring-inset', iconClass)}>
          <Icon className="h-4 w-4" aria-hidden="true" />
        </span>
      </div>
      <p className="mt-2 text-2xl font-semibold tracking-tight text-slate-50">{value}</p>
      <p className="mt-1 text-[11px] leading-relaxed text-slate-400">{hint}</p>
      <span className="mt-2 hidden items-center gap-0.5 text-[11px] font-medium text-slate-400 group-hover:text-accent-400 lg:inline-flex">
        Open
        <ChevronRight className="h-3 w-3" aria-hidden="true" />
      </span>
    </Link>
  );
}

function ActivityChart({ buckets, windowHours }: { buckets: ActivityBucket[]; windowHours: number }) {
  const width = 640;
  const height = 160;
  const padLeft = 30;
  const padRight = 6;
  const padTop = 8;
  const padBottom = 22;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;
  const max = Math.max(1, ...buckets.map((bucket) => Math.max(bucket.alerts_created, bucket.incidents_created)));
  const slot = plotW / Math.max(1, buckets.length);
  const barW = Math.max(2, Math.min(9, slot * 0.3));
  const totalAlerts = buckets.reduce((sum, bucket) => sum + bucket.alerts_created, 0);
  const totalIncidents = buckets.reduce((sum, bucket) => sum + bucket.incidents_created, 0);
  const labelEvery = Math.max(1, Math.ceil(buckets.length / 6));
  const tickValues = Array.from(new Set(max <= 2 ? [0, max] : [0, Math.round(max / 2), max]));

  return (
    <figure>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="h-40 w-full"
        role="img"
        aria-label={`Activity over the last ${windowHours} hours: ${pluralize(totalAlerts, 'alert')} and ${pluralize(
          totalIncidents,
          'incident',
        )} created.`}
      >
        {tickValues.map((tick) => {
          const y = padTop + plotH - (tick / max) * plotH;
          return (
            <g key={tick}>
              <line
                x1={padLeft}
                x2={width - padRight}
                y1={y}
                y2={y}
                stroke="currentColor"
                className="text-ink-700"
                strokeDasharray={tick === 0 ? undefined : '3 4'}
              />
              <text x={padLeft - 6} y={y + 3} textAnchor="end" className="fill-slate-400 text-[9px]">
                {tick}
              </text>
            </g>
          );
        })}
        {buckets.map((bucket, index) => {
          const center = padLeft + index * slot + slot / 2;
          const alertHeight = (bucket.alerts_created / max) * plotH;
          const incidentHeight = (bucket.incidents_created / max) * plotH;
          const showLabel = index % labelEvery === 0 || index === buckets.length - 1;
          return (
            <g key={bucket.bucket_start}>
              <title>
                {`${formatDateTime(bucket.bucket_start)} — ${pluralize(bucket.alerts_created, 'alert')}, ${pluralize(
                  bucket.incidents_created,
                  'incident',
                )}`}
              </title>
              {bucket.alerts_created > 0 && (
                <rect
                  x={center - barW - 1}
                  y={padTop + plotH - alertHeight}
                  width={barW}
                  height={alertHeight}
                  rx={1.5}
                  className="fill-sky-400"
                />
              )}
              {bucket.incidents_created > 0 && (
                <rect
                  x={center + 1}
                  y={padTop + plotH - incidentHeight}
                  width={barW}
                  height={incidentHeight}
                  rx={1.5}
                  className="fill-rose-400"
                />
              )}
              {showLabel && (
                <text x={center} y={height - 6} textAnchor="middle" className="fill-slate-400 text-[9px]">
                  {HOUR_FORMAT.format(new Date(bucket.bucket_start))}
                </text>
              )}
            </g>
          );
        })}
      </svg>
      <figcaption className="mt-2 flex flex-wrap items-center gap-4 text-[11px] text-slate-400">
        <span className="inline-flex items-center gap-1.5">
          <span className="h-2 w-2 rounded-sm bg-sky-400" aria-hidden="true" />
          Alerts created ({totalAlerts})
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="h-2 w-2 rounded-sm bg-rose-400" aria-hidden="true" />
          Incidents created ({totalIncidents})
        </span>
      </figcaption>
    </figure>
  );
}

export default function OverviewPage() {
  const summary = useResource(() => dashboardApi.summary(), [], { refreshMs: 15000 });
  const telemetry = useResource(() => telemetryApi.overview(), [], { refreshMs: 15000 });
  const data = summary.data;
  const tel = telemetry.data;

  return (
    <div className="space-y-5">
      <PageHeader
        title="Operations overview"
        description="Live counts from your SENTINEL database: services, alerts and incidents."
        actions={
          <>
            {data && (
              <span className="hidden text-[11px] text-slate-400 sm:inline">
                Updated {formatRelative(data.generated_at)}
              </span>
            )}
            <RefreshButton
              onClick={() => {
                void summary.reload({ silent: true });
                void telemetry.reload({ silent: true });
              }}
              busy={summary.refreshing || telemetry.refreshing}
            />
          </>
        }
      />

      {summary.error && (
        <ErrorNotice
          error={summary.error}
          title="Could not load the overview"
          onRetry={() => void summary.reload()}
        />
      )}

      {summary.loading && !data && <LoadingState label="Loading overview…" />}

      {data && (
        <>
          {tel && !tel.prometheus_configured && (
            <Notice
              tone="info"
              action={
                <Link
                  to="/settings"
                  className="inline-flex items-center gap-1 rounded-md border border-sky-400/40 px-2.5 py-1 text-[11px] font-medium text-sky-100 hover:bg-sky-400/10"
                >
                  Telemetry settings
                  <ChevronRight className="h-3 w-3" aria-hidden="true" />
                </Link>
              }
            >
              <span className="font-medium">Prometheus is not configured.</span> Real host and container metrics
              start once PROMETHEUS_URL is set on the backend. Register targets under Infrastructure to begin
              collecting.
            </Notice>
          )}
          {tel && tel.prometheus_configured && tel.prometheus_reachable === false && (
            <Notice
              tone="warning"
              action={
                <Link
                  to="/settings"
                  className="inline-flex items-center gap-1 rounded-md border border-amber-400/40 px-2.5 py-1 text-[11px] font-medium text-amber-100 hover:bg-amber-400/10"
                >
                  Telemetry settings
                  <ChevronRight className="h-3 w-3" aria-hidden="true" />
                </Link>
              }
            >
              <span className="font-medium">Prometheus is unreachable.</span>{' '}
              {tel.prometheus_error ?? 'Collection is degraded until the connection recovers.'}
            </Notice>
          )}
          {data.monitoring.simulated && (
            <Notice
              tone="warning"
              action={
                <Link
                  to="/settings"
                  className="inline-flex items-center gap-1 rounded-md border border-amber-400/40 px-2.5 py-1 text-[11px] font-medium text-amber-100 hover:bg-amber-400/10"
                >
                  Simulator settings
                  <ChevronRight className="h-3 w-3" aria-hidden="true" />
                </Link>
              }
            >
              <span className="font-medium">Legacy demo simulator active.</span> Some services are still checked
              by the labelled simulator every {data.monitoring.interval_seconds}s. Last sweep{' '}
              {formatRelative(data.monitoring.last_sweep_at)}.
            </Notice>
          )}

          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            <MetricTile
              label="Monitored services"
              value={`${data.services.monitored}`}
              hint={`${data.services.total} registered · ${data.services.by_status.degraded ?? 0} degraded · ${
                data.services.by_status.down ?? 0
              } down`}
              icon={Boxes}
              to="/services"
              iconClass="bg-sky-500/10 text-sky-300 ring-sky-500/30"
            />
            <MetricTile
              label="Open alerts"
              value={`${data.alerts.open}`}
              hint={`${data.alerts.open_by_severity.critical ?? 0} critical · ${data.alerts.open_by_severity.high ?? 0} high · ${
                data.alerts.acknowledged
              } acknowledged in total`}
              icon={BellRing}
              to="/alerts"
              iconClass="bg-rose-500/10 text-rose-300 ring-rose-500/30"
            />
            <MetricTile
              label="Active incidents"
              value={`${data.incidents.active}`}
              hint={`${data.incidents.active_by_severity.critical ?? 0} critical · ${data.incidents.active_by_severity.high ?? 0} high · ${
                data.incidents.by_status.resolved ?? 0
              } resolved`}
              icon={Siren}
              to="/incidents"
              iconClass="bg-amber-500/10 text-amber-300 ring-amber-500/30"
            />
            <MetricTile
              label={
                data.monitoring.source === 'simulated' ? 'Last simulator sweep' : 'Legacy simulator sweep'
              }
              value={
                data.monitoring.source === 'simulated'
                  ? formatRelative(data.monitoring.last_sweep_at)
                  : 'Not active'
              }
              hint={`Every ${data.monitoring.interval_seconds}s · ${titleCase(data.monitoring.source)}`}
              icon={Activity}
              to="/settings"
              iconClass="bg-emerald-500/10 text-emerald-300 ring-emerald-500/30"
            />
            <MetricTile
              label="Infrastructure targets"
              value={tel ? `${tel.targets.total}` : '—'}
              hint={
                tel
                  ? `${tel.targets.healthy} healthy · ${tel.targets.degraded} degraded · ${tel.targets.down} down`
                  : 'Telemetry overview unavailable'
              }
              icon={Server}
              to="/infrastructure"
              iconClass="bg-cyan-500/10 text-cyan-300 ring-cyan-500/30"
            />
            <MetricTile
              label="Telemetry collector"
              value={tel ? (tel.enabled ? 'Enabled' : 'Disabled') : '—'}
              hint={
                tel
                  ? tel.last_collection_at
                    ? `Last collection ${formatRelative(tel.last_collection_at)} · ${collectionSummaryText(
                        tel.last_collection_summary,
                      )}`
                    : `Every ${tel.interval_seconds}s · no collection yet`
                  : 'Telemetry overview unavailable'
              }
              icon={Radio}
              to="/settings"
              iconClass="bg-violet-500/10 text-violet-300 ring-violet-500/30"
            />
          </div>

          <div className="grid gap-4 xl:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
            <Panel
              title="Activity"
              description={`Alerts and incidents created in the last ${data.window_hours} hours`}
            >
              {data.activity.length === 0 ? (
                <EmptyState
                  title="No activity recorded yet"
                  description="Alerts and incidents you create or that the simulator raises will appear here."
                />
              ) : (
                <ActivityChart buckets={data.activity} windowHours={data.window_hours} />
              )}
            </Panel>

            <Panel
              title="Recent incidents"
              actions={
                <Link to="/incidents" className="text-xs font-medium text-accent-400 hover:text-accent-300">
                  View all
                </Link>
              }
              bodyClassName="p-2"
            >
              {data.recent_incidents.length === 0 ? (
                <div className="p-2">
                  <EmptyState
                    title="No incidents yet"
                    description="Create an incident from a service outage or raise one manually."
                  />
                </div>
              ) : (
                <ul className="divide-y divide-ink-700/60">
                  {data.recent_incidents.map((incident) => (
                    <li key={incident.id}>
                      <Link
                        to={`/incidents/${incident.id}`}
                        className="flex flex-col gap-1.5 rounded-lg px-3 py-2.5 transition-colors hover:bg-ink-800/60"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-mono text-[11px] text-accent-400">{incident.reference}</span>
                          <StatusBadge kind="incident" status={incident.status} />
                        </div>
                        <p className="truncate text-sm text-slate-100">{incident.title}</p>
                        <div className="flex flex-wrap items-center gap-2">
                          <SeverityBadge severity={incident.severity} />
                          <span className="text-[11px] text-slate-400">
                            {incident.service_name ?? 'No service'} · updated {formatRelative(incident.updated_at)}
                          </span>
                        </div>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </Panel>
          </div>

          <Panel
            title="Recent alerts"
            actions={
              <Link to="/alerts" className="text-xs font-medium text-accent-400 hover:text-accent-300">
                View all
              </Link>
            }
            bodyClassName="p-2"
          >
            {data.recent_alerts.length === 0 ? (
              <div className="p-2">
                <EmptyState
                  title="No alerts yet"
                  description="Alerts appear when a monitored service degrades or goes down, or when one is raised manually."
                />
              </div>
            ) : (
              <ul className="divide-y divide-ink-700/60">
                {data.recent_alerts.map((alert) => (
                  <li key={alert.id}>
                    <Link
                      to="/alerts"
                      className="flex flex-wrap items-center gap-2 rounded-lg px-3 py-2.5 transition-colors hover:bg-ink-800/60 sm:flex-nowrap"
                    >
                      <SeverityBadge severity={alert.severity} />
                      <span className="min-w-0 flex-1 truncate text-sm text-slate-100">{alert.title}</span>
                      <span className="text-[11px] text-slate-400">
                        {alert.service_name ?? alert.target_name ?? 'No service'} ·{' '}
                        {formatRelative(alert.last_seen_at)}
                      </span>
                      <StatusBadge kind="alert" status={alert.status} />
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </Panel>
        </>
      )}
    </div>
  );
}
