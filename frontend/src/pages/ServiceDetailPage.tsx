import { useState } from 'react';
import type { ReactNode } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, Pencil, Play, Trash2 } from 'lucide-react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { servicesApi, telemetryApi } from '../api/endpoints';
import ServiceFormModal from '../components/ServiceFormModal';
import {
  ServiceDependenciesPanel,
  ServiceDetectionConfigPanel,
} from '../components/ServiceIntelligence';
import { MetricChart, UsageBar } from '../components/TelemetryChart';
import {
  Badge,
  Button,
  EmptyState,
  ErrorNotice,
  LoadingState,
  Modal,
  Notice,
  Panel,
  RefreshButton,
  Select,
  StatusBadge,
} from '../components/ui';
import { useResource } from '../hooks/useResource';
import {
  formatDateTime,
  formatRelative,
  formatResponseTime,
  pluralize,
  titleCase,
} from '../lib/format';
import {
  CHART_WINDOWS,
  formatThroughput,
  MONITORING_SOURCE_LABELS,
  MONITORING_SOURCE_TONES,
  TARGET_METRICS,
  TARGET_STATUS_TONES,
} from '../lib/telemetry';

function MetaItem({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="rounded-lg bg-ink-900/60 px-3 py-2">
      <dt className="text-[11px] text-slate-400">{label}</dt>
      <dd className="mt-0.5 break-words text-slate-200">{value}</dd>
    </div>
  );
}

export default function ServiceDetailPage() {
  const { id } = useParams<{ id: string }>();
  const serviceId = id ?? '';
  const navigate = useNavigate();
  const detail = useResource(() => servicesApi.get(serviceId), [serviceId], { refreshMs: 15000 });
  const service = detail.data;
  const linkedTargetId =
    service?.monitoring_source === 'prometheus' ? service.telemetry_target_id ?? '' : '';
  const linkedTarget = useResource(
    () => (linkedTargetId ? telemetryApi.getTarget(linkedTargetId) : Promise.resolve(null)),
    [linkedTargetId],
    { refreshMs: 15000 },
  );
  const [metric, setMetric] = useState('cpu_usage_percent');
  const [minutes, setMinutes] = useState(60);
  const linkedSeries = useResource(
    () =>
      linkedTargetId ? telemetryApi.metrics(linkedTargetId, { metric, minutes }) : Promise.resolve(null),
    [linkedTargetId, metric, minutes],
    { refreshMs: 15000 },
  );

  const [busy, setBusy] = useState<'check' | 'toggle' | null>(null);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [editOpen, setEditOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [deleteError, setDeleteError] = useState<ApiError | null>(null);

  const handleCheck = async () => {
    setBusy('check');
    setActionError(null);
    setMessage(null);
    try {
      const result = await servicesApi.runCheck(serviceId);
      setMessage(
        `${titleCase(result.check.source)} check: ${titleCase(result.check.status)} in ${formatResponseTime(
          result.check.response_time_ms,
        )}${result.status_changed ? ' — status changed' : ''}${
          result.alerts_created ? `, ${pluralize(result.alerts_created, 'alert')} created` : ''
        }${result.alerts_resolved ? `, ${pluralize(result.alerts_resolved, 'alert')} resolved` : ''}${
          result.incidents_created ? `, ${pluralize(result.incidents_created, 'incident')} opened` : ''
        }.`,
      );
      await detail.reload({ silent: true });
    } catch (caught) {
      setActionError(toApiError(caught));
    } finally {
      setBusy(null);
    }
  };

  const handleToggle = async () => {
    if (!service) return;
    setBusy('toggle');
    setActionError(null);
    setMessage(null);
    try {
      const updated = await servicesApi.update(serviceId, {
        monitoring_enabled: !service.monitoring_enabled,
      });
      setMessage(
        updated.monitoring_enabled
          ? 'Monitoring enabled for this service.'
          : 'Monitoring paused for this service.',
      );
      await detail.reload({ silent: true });
    } catch (caught) {
      setActionError(toApiError(caught));
    } finally {
      setBusy(null);
    }
  };

  const handleDelete = async () => {
    if (!service) return;
    setDeleteBusy(true);
    setDeleteError(null);
    try {
      await servicesApi.remove(serviceId);
      navigate('/services', { replace: true });
    } catch (caught) {
      setDeleteError(toApiError(caught));
    } finally {
      setDeleteBusy(false);
    }
  };

  return (
    <div className="space-y-5">
      <div>
        <Link
          to="/services"
          className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-400 hover:text-slate-200"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          All services
        </Link>
      </div>

      {detail.error && (
        <ErrorNotice
          error={detail.error}
          title="Could not load service"
          onRetry={() => void detail.reload()}
        />
      )}

      {detail.loading && !service && <LoadingState label="Loading service…" />}

      {!detail.loading && !service && !detail.error && (
        <EmptyState
          title="Service not found"
          description="It may have been removed or the link is wrong."
          action={
            <Link to="/services" className="text-xs font-medium text-accent-400 hover:text-accent-300">
              Back to the service registry
            </Link>
          }
        />
      )}

      {service && (
        <>
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <StatusBadge kind="service" status={service.status} />
                <Badge tone="neutral">{titleCase(service.environment)}</Badge>
                <Badge tone="accent">{titleCase(service.tier)} tier</Badge>
                <Badge tone={service.monitoring_enabled ? 'success' : 'neutral'}>
                  {service.monitoring_enabled ? 'Monitoring on' : 'Monitoring paused'}
                </Badge>
                <Badge tone={MONITORING_SOURCE_TONES[service.monitoring_source]}>
                  {MONITORING_SOURCE_LABELS[service.monitoring_source]}
                </Badge>
                {service.monitoring_source === 'simulated' && (
                  <Badge tone="warning">Profile · {titleCase(service.simulation_profile)}</Badge>
                )}
              </div>
              <h1 className="mt-2 break-words text-xl font-semibold tracking-tight text-slate-50 sm:text-2xl">
                {service.name}
              </h1>
              <p className="mt-1.5 text-sm leading-relaxed text-slate-300">{service.description}</p>
            </div>
            <RefreshButton
              onClick={() => void detail.reload({ silent: true })}
              busy={detail.refreshing}
            />
          </div>

          {message && <Notice tone="success">{message}</Notice>}
          {actionError && <ErrorNotice error={actionError} />}

          <Panel title="Monitoring actions" bodyClassName="p-3 sm:p-4">
            <div className="flex flex-wrap gap-2">
              <Button
                variant="primary"
                size="sm"
                loading={busy === 'check'}
                onClick={() => void handleCheck()}
              >
                <Play className="h-3 w-3" aria-hidden="true" />
                Run check now
              </Button>
              <Button size="sm" loading={busy === 'toggle'} onClick={() => void handleToggle()}>
                {service.monitoring_enabled ? 'Pause monitoring' : 'Enable monitoring'}
              </Button>
              <Button size="sm" onClick={() => setEditOpen(true)}>
                <Pencil className="h-3 w-3" aria-hidden="true" />
                Edit service
              </Button>
              <Button
                size="sm"
                variant="danger"
                onClick={() => {
                  setDeleteError(null);
                  setDeleting(true);
                }}
              >
                <Trash2 className="h-3 w-3" aria-hidden="true" />
                Delete
              </Button>
            </div>
          </Panel>

          <Panel title="Service record">
            <dl className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-3">
              <MetaItem label="Owner" value={service.owner} />
              <MetaItem
                label="Last checked"
                value={service.last_checked_at ? formatDateTime(service.last_checked_at) : 'Never'}
              />
              <MetaItem label="Response time" value={formatResponseTime(service.last_response_time_ms)} />
              <MetaItem label="Open alerts" value={`${service.open_alert_count}`} />
              <MetaItem label="Active incidents" value={`${service.active_incident_count}`} />
              <MetaItem
                label="Monitoring source"
                value={MONITORING_SOURCE_LABELS[service.monitoring_source]}
              />
              <MetaItem
                label="Telemetry target"
                value={
                  service.telemetry_target_id ? (
                    <Link
                      to={`/infrastructure/targets/${service.telemetry_target_id}`}
                      className="font-medium text-accent-400 hover:text-accent-300"
                    >
                      {service.telemetry_target_name ?? 'View target'}
                    </Link>
                  ) : (
                    'Not linked'
                  )
                }
              />
              <MetaItem label="Endpoint" value={service.endpoint_url ?? 'Not set'} />
              <MetaItem label="Created" value={formatDateTime(service.created_at)} />
              <MetaItem label="Updated" value={formatDateTime(service.updated_at)} />
            </dl>
            {service.last_status_message && (
              <p className="mt-3 rounded-lg border border-ink-700 bg-ink-900/60 px-3 py-2 text-xs text-slate-300">
                Last check message: <span className="text-slate-100">{service.last_status_message}</span>
              </p>
            )}
          </Panel>

          {linkedTargetId && (
            <Panel
              title="Linked target telemetry"
              description="Live resource usage and metric history from the Prometheus target that drives this service."
              actions={
                <div className="flex flex-wrap items-center gap-2">
                  <Select
                    aria-label="Metric"
                    value={metric}
                    onChange={(event) => setMetric(event.target.value)}
                    className="w-36"
                  >
                    {TARGET_METRICS.map((option) => (
                      <option key={option.key} value={option.key}>
                        {option.label}
                      </option>
                    ))}
                  </Select>
                  <Select
                    aria-label="Time window"
                    value={String(minutes)}
                    onChange={(event) => setMinutes(Number(event.target.value))}
                    className="w-24"
                  >
                    {CHART_WINDOWS.map((window) => (
                      <option key={window.minutes} value={window.minutes}>
                        {window.label}
                      </option>
                    ))}
                  </Select>
                </div>
              }
            >
              {linkedTarget.error && (
                <ErrorNotice
                  error={linkedTarget.error}
                  title="Could not load the linked target"
                  onRetry={() => void linkedTarget.reload()}
                />
              )}
              {linkedTarget.loading && !linkedTarget.data && !linkedTarget.error && (
                <LoadingState label="Loading target metrics…" />
              )}
              {linkedTarget.data && (
                <div className="space-y-4">
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    <Badge tone={TARGET_STATUS_TONES[linkedTarget.data.status]}>
                      {titleCase(linkedTarget.data.status)}
                    </Badge>
                    <Link
                      to={`/infrastructure/targets/${linkedTarget.data.id}`}
                      className="font-medium text-accent-400 hover:text-accent-300"
                    >
                      {linkedTarget.data.name}
                    </Link>
                    <span className="text-slate-400">
                      Last collected {formatRelative(linkedTarget.data.last_collected_at)}
                    </span>
                  </div>
                  {linkedTarget.data.last_status_message && (
                    <p className="text-xs text-slate-400">{linkedTarget.data.last_status_message}</p>
                  )}
                  <div className="space-y-3">
                    <UsageBar
                      label="CPU"
                      value={linkedTarget.data.latest_metrics.cpu_usage_percent}
                      warnAt={85}
                      critAt={100}
                    />
                    <UsageBar
                      label="Memory"
                      value={linkedTarget.data.latest_metrics.memory_usage_percent}
                      warnAt={90}
                      critAt={100}
                    />
                    {linkedTarget.data.kind === 'host' && (
                      <UsageBar
                        label="Disk"
                        value={linkedTarget.data.latest_metrics.disk_usage_percent}
                        warnAt={90}
                        critAt={100}
                      />
                    )}
                  </div>
                  <div className="grid grid-cols-2 gap-3 text-xs">
                    <div className="rounded-lg bg-ink-900/60 px-3 py-2">
                      <p className="text-[11px] text-slate-400">Network receive</p>
                      <p className="mt-0.5 font-medium tabular-nums text-slate-200">
                        {formatThroughput(linkedTarget.data.latest_metrics.network_receive_bps)}
                      </p>
                    </div>
                    <div className="rounded-lg bg-ink-900/60 px-3 py-2">
                      <p className="text-[11px] text-slate-400">Network transmit</p>
                      <p className="mt-0.5 font-medium tabular-nums text-slate-200">
                        {formatThroughput(linkedTarget.data.latest_metrics.network_transmit_bps)}
                      </p>
                    </div>
                  </div>
                  {linkedSeries.error && (
                    <ErrorNotice
                      error={linkedSeries.error}
                      title="Could not load metric history"
                      onRetry={() => void linkedSeries.reload()}
                    />
                  )}
                  {linkedSeries.loading && !linkedSeries.data && !linkedSeries.error && (
                    <LoadingState label="Loading metric history…" />
                  )}
                  {linkedSeries.data && !linkedSeries.error && <MetricChart series={linkedSeries.data} />}
                </div>
              )}
            </Panel>
          )}

          <ServiceDependenciesPanel serviceId={serviceId} />

          <ServiceDetectionConfigPanel serviceId={serviceId} />

          <Panel
            title="Recent checks"
            description={`Health checks recorded from ${MONITORING_SOURCE_LABELS[service.monitoring_source].toLowerCase()}.`}
          >
            {service.recent_checks.length === 0 ? (
              <p className="text-xs text-slate-400">
                No checks recorded yet. Run a check or wait for the next collection sweep.
              </p>
            ) : (
              <ul className="divide-y divide-ink-700/60 rounded-lg border border-ink-700/70 bg-ink-900/40">
                {service.recent_checks.map((check) => (
                  <li key={check.id} className="flex flex-wrap items-center gap-2 px-3 py-2 text-xs">
                    <StatusBadge kind="service" status={check.status} />
                    <Badge tone="neutral">{check.source}</Badge>
                    <span className="min-w-0 flex-1 truncate text-slate-400">{check.message}</span>
                    <span className="text-slate-400">{formatResponseTime(check.response_time_ms)}</span>
                    <span className="text-slate-400" title={formatDateTime(check.checked_at)}>
                      {formatRelative(check.checked_at)}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          <ServiceFormModal
            key={`${service.id}-${editOpen ? 'open' : 'closed'}`}
            open={editOpen}
            service={service}
            onClose={() => setEditOpen(false)}
            onSaved={() => {
              setEditOpen(false);
              setMessage(`Saved changes to ${service.name}.`);
              void detail.reload({ silent: true });
            }}
          />

          <Modal
            open={deleting}
            title={`Delete ${service.name}?`}
            description="This permanently removes the service from the registry."
            width="sm"
            onClose={() => !deleteBusy && setDeleting(false)}
            footer={
              <>
                <Button variant="ghost" onClick={() => setDeleting(false)} disabled={deleteBusy}>
                  Cancel
                </Button>
                <Button variant="danger" onClick={() => void handleDelete()} loading={deleteBusy}>
                  Delete service
                </Button>
              </>
            }
          >
            <div className="space-y-3 text-sm text-slate-300">
              <p>
                Alerts and incidents that already reference this service are kept for history with their
                service link cleared. The service's check history is deleted.
              </p>
              {deleteError && <ErrorNotice error={deleteError} title="Could not delete service" />}
            </div>
          </Modal>
        </>
      )}
    </div>
  );
}
