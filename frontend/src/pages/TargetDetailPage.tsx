import { useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, Pencil, Trash2 } from 'lucide-react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { telemetryApi } from '../api/endpoints';
import type { InfraTarget } from '../api/types';
import TargetFormModal from '../components/TargetFormModal';
import { MetricChart, UsageBar } from '../components/TelemetryChart';
import {
  Badge,
  Button,
  ErrorNotice,
  Modal,
  Notice,
  PageHeader,
  Panel,
  RefreshButton,
  Select,
} from '../components/ui';
import { useResource } from '../hooks/useResource';
import { formatDateTime, formatRelative, titleCase } from '../lib/format';
import {
  CHART_WINDOWS,
  formatThroughput,
  TARGET_METRICS,
  TARGET_STATUS_TONES,
} from '../lib/telemetry';

export default function TargetDetailPage() {
  const { id } = useParams<{ id: string }>();
  const targetId = id ?? '';
  const navigate = useNavigate();

  const [metric, setMetric] = useState('cpu_usage_percent');
  const [minutes, setMinutes] = useState(60);
  const [editOpen, setEditOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<ApiError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const target = useResource(() => telemetryApi.getTarget(targetId), [targetId], { refreshMs: 15000 });
  const status = useResource(() => telemetryApi.status(), [], { refreshMs: 30000 });
  const series = useResource(
    () => telemetryApi.metrics(targetId, { metric, minutes }),
    [targetId, metric, minutes],
    { refreshMs: 15000 },
  );

  const item = target.data;
  const thresholds = status.data?.thresholds;

  const handleDelete = async () => {
    if (!item) return;
    setDeleting(true);
    setDeleteError(null);
    try {
      await telemetryApi.removeTarget(item.id);
      navigate('/infrastructure');
    } catch (caught) {
      setDeleteError(toApiError(caught));
    } finally {
      setDeleting(false);
    }
  };

  if (target.error) {
    return (
      <div className="space-y-5">
        <Link
          to="/infrastructure"
          className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-300 hover:text-slate-100"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          Back to infrastructure
        </Link>
        <ErrorNotice
          error={target.error}
          title="Could not load this target"
          onRetry={() => void target.reload()}
        />
      </div>
    );
  }

  if (!item) {
    return (
      <div className="space-y-5">
        <Link
          to="/infrastructure"
          className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-300 hover:text-slate-100"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          Back to infrastructure
        </Link>
        <p className="text-xs text-slate-400">Loading target…</p>
      </div>
    );
  }

  const metrics = item.latest_metrics;
  const isContainer = item.kind === 'container';
  const cpuWarn = isContainer ? thresholds?.container_cpu_degraded_percent : thresholds?.cpu_degraded_percent;

  return (
    <div className="space-y-5">
      <Link
        to="/infrastructure"
        className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-300 hover:text-slate-100"
      >
        <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
        Back to infrastructure
      </Link>

      <PageHeader
        title={item.name}
        description={`${titleCase(item.kind)} · ${item.environment} · ${item.job} · ${item.instance}`}
        actions={
          <>
            <RefreshButton
              onClick={() => {
                void target.reload({ silent: true });
                void series.reload({ silent: true });
                void status.reload({ silent: true });
              }}
              busy={target.refreshing || series.refreshing}
            />
            <Button variant="secondary" size="sm" onClick={() => setEditOpen(true)}>
              <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
              Edit target
            </Button>
            <Button
              variant="danger"
              size="sm"
              onClick={() => {
                setDeleteError(null);
                setDeleteOpen(true);
              }}
            >
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
              Delete
            </Button>
          </>
        }
      />

      {notice && <Notice tone="success">{notice}</Notice>}

      <div className="flex flex-wrap items-center gap-2">
        {!item.enabled && <Badge tone="neutral">Paused</Badge>}
        <Badge tone={TARGET_STATUS_TONES[item.status]}>{titleCase(item.status)}</Badge>
        <span className="text-[11px] text-slate-400">
          Last collected {formatRelative(item.last_collected_at)}
        </span>
      </div>

      {item.description && <p className="text-sm leading-relaxed text-slate-300">{item.description}</p>}

      <Panel title="Latest readings" description={item.last_status_message ?? 'No status message yet.'}>
        <div className="space-y-3">
          <UsageBar label="CPU" value={metrics.cpu_usage_percent} warnAt={cpuWarn} critAt={100} />
          <UsageBar
            label="Memory"
            value={metrics.memory_usage_percent}
            warnAt={thresholds?.memory_degraded_percent}
            critAt={100}
          />
          {!isContainer && (
            <UsageBar
              label="Disk"
              value={metrics.disk_usage_percent}
              warnAt={thresholds?.disk_degraded_percent}
              critAt={100}
            />
          )}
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
      </Panel>

      <Panel
        title="Metric history"
        description={`Collected samples over the last ${minutes >= 1440 ? '24 hours' : minutes >= 360 ? '6 hours' : minutes >= 60 ? 'hour' : `${minutes} minutes`}.`}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Select
              aria-label="Metric"
              value={metric}
              onChange={(event) => setMetric(event.target.value)}
              className="w-40"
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
              className="w-28"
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
        {series.error && (
          <ErrorNotice
            error={series.error}
            title="Could not load metric history"
            onRetry={() => void series.reload()}
          />
        )}
        {series.loading && !series.data && !series.error && (
          <p className="text-xs text-slate-400">Loading metric history…</p>
        )}
        {series.data && !series.error && <MetricChart series={series.data} />}
      </Panel>

      <Panel title="Target record">
        <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {[
            ['Name', item.name],
            ['Kind', titleCase(item.kind)],
            ['Environment', item.environment],
            ['Owner', item.owner],
            ['Job', item.job],
            ['Instance', item.instance],
            ['Container', item.container_name ?? 'Not set'],
            ['Monitoring', item.enabled ? 'Enabled' : 'Paused'],
            ['Last collected', formatDateTime(item.last_collected_at)],
            ['Created', formatDateTime(item.created_at)],
            ['Updated', formatDateTime(item.updated_at)],
          ].map(([label, value]) => (
            <div key={label} className="rounded-lg border border-ink-700/70 bg-ink-900/40 px-3 py-2">
              <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-400">{label}</dt>
              <dd className="mt-0.5 break-words text-sm text-slate-100">{value}</dd>
            </div>
          ))}
        </dl>
      </Panel>

      <TargetFormModal
        open={editOpen}
        target={item}
        onClose={() => setEditOpen(false)}
        onSaved={(saved: InfraTarget) => {
          setEditOpen(false);
          setNotice(`Saved ${saved.name}.`);
          void target.reload({ silent: true });
          void series.reload({ silent: true });
        }}
      />

      <Modal
        open={deleteOpen}
        title={`Delete “${item.name}”?`}
        description="The target and its stored metric history are removed. Services linked to it will need another monitoring source."
        onClose={() => setDeleteOpen(false)}
        footer={
          <>
            <Button variant="ghost" onClick={() => setDeleteOpen(false)} disabled={deleting}>
              Cancel
            </Button>
            <Button variant="danger" onClick={() => void handleDelete()} loading={deleting}>
              Delete target
            </Button>
          </>
        }
      >
        {deleteError && <ErrorNotice error={deleteError} title="Could not delete target" />}
      </Modal>
    </div>
  );
}
