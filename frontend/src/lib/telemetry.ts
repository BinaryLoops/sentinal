import type {
  AlertSource,
  CollectionResult,
  MetricPoint,
  MonitoringSource,
  TargetKind,
  TargetStatus,
} from '../api/types';
import { pluralize, titleCase } from './format';

type BadgeTone = 'neutral' | 'info' | 'accent' | 'success' | 'warning' | 'amber' | 'orange' | 'danger';

export const TARGET_KINDS: TargetKind[] = ['host', 'container'];
export const TARGET_STATUSES: TargetStatus[] = ['healthy', 'degraded', 'down', 'unknown'];

export const TARGET_STATUS_TONES: Record<TargetStatus, BadgeTone> = {
  healthy: 'success',
  degraded: 'warning',
  down: 'danger',
  unknown: 'neutral',
};

export const MONITORING_SOURCES: MonitoringSource[] = ['none', 'prometheus', 'http_probe', 'simulated'];

export const MONITORING_SOURCE_LABELS: Record<MonitoringSource, string> = {
  none: 'No telemetry source',
  prometheus: 'Prometheus',
  http_probe: 'HTTP probe',
  simulated: 'Legacy simulator',
};

export const MONITORING_SOURCE_TONES: Record<MonitoringSource, BadgeTone> = {
  none: 'neutral',
  prometheus: 'info',
  http_probe: 'accent',
  simulated: 'warning',
};

export const MONITORING_SOURCE_HINTS: Record<MonitoringSource, string> = {
  none: 'No automatic checks. The service stays unknown until a source is chosen.',
  prometheus:
    'Service health mirrors a linked infrastructure target collected from Prometheus. Choose the target below.',
  http_probe:
    'SENTINEL calls the service endpoint over HTTP on each collection. Requires an endpoint URL.',
  simulated:
    'Legacy demo simulator: synthetic results from a profile. Use it only for demos and local testing.',
};

export const ALERT_SOURCES: AlertSource[] = ['telemetry', 'alertmanager', 'monitoring_simulator', 'manual'];

export const ALERT_SOURCE_LABELS: Record<AlertSource, string> = {
  telemetry: 'Prometheus rule',
  alertmanager: 'Alertmanager',
  monitoring_simulator: 'Demo simulator',
  manual: 'Manual',
};

export const ALERT_SOURCE_TONES: Record<AlertSource, BadgeTone> = {
  telemetry: 'info',
  alertmanager: 'accent',
  monitoring_simulator: 'warning',
  manual: 'neutral',
};

export function alertSourceLabel(source: string): string {
  return (ALERT_SOURCE_LABELS as Record<string, string>)[source] ?? titleCase(source);
}

export function alertSourceTone(source: string): BadgeTone {
  return (ALERT_SOURCE_TONES as Record<string, BadgeTone>)[source] ?? 'neutral';
}

export interface MetricOption {
  key: string;
  label: string;
}

export const TARGET_METRICS: MetricOption[] = [
  { key: 'cpu_usage_percent', label: 'CPU usage' },
  { key: 'memory_usage_percent', label: 'Memory usage' },
  { key: 'disk_usage_percent', label: 'Disk usage' },
  { key: 'network_receive_bps', label: 'Network receive' },
  { key: 'network_transmit_bps', label: 'Network transmit' },
];

export const CHART_WINDOWS = [
  { minutes: 15, label: '15 min' },
  { minutes: 60, label: '1 hour' },
  { minutes: 360, label: '6 hours' },
  { minutes: 1440, label: '24 hours' },
];

export function formatThroughput(bps: number | null | undefined): string {
  if (bps === null || bps === undefined || Number.isNaN(bps)) return '—';
  const units = ['B/s', 'KB/s', 'MB/s', 'GB/s'];
  let value = Math.abs(bps);
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  const digits = index === 0 || value >= 100 ? 0 : value >= 10 ? 1 : 2;
  return `${bps < 0 ? '-' : ''}${value.toFixed(digits)} ${units[index]}`;
}

export function formatMetricValue(metric: string, value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  if (metric.endsWith('_bps')) return formatThroughput(value);
  if (metric.endsWith('_percent')) return `${value.toFixed(1)}%`;
  return value.toFixed(1);
}

export function collectionSummaryText(result: CollectionResult | null | undefined): string {
  if (!result) return 'No collection has run yet.';
  if (result.skipped) {
    return `Collection skipped${result.reason ? `: ${result.reason}` : '.'}`;
  }
  if (result.prometheus_reachable === false) {
    const reason = result.errors[0] ? `: ${result.errors[0]}` : '.';
    return `Prometheus unreachable${reason}`;
  }
  const parts = [
    `${pluralize(result.targets_checked, 'target')} checked`,
    `${pluralize(result.samples_written, 'sample')} written`,
    `${pluralize(result.services_checked, 'service check')}`,
    `${pluralize(result.status_changes, 'status change')}`,
    `${pluralize(result.alerts_created, 'alert')} raised`,
    `${pluralize(result.alerts_resolved, 'alert')} resolved`,
  ];
  return `${parts.join(', ')} in ${(Math.round(result.duration_ms / 100) / 10).toFixed(1)} s.`;
}

export interface AxisBounds {
  min: number;
  max: number;
}

export function metricBounds(metric: string, points: MetricPoint[]): AxisBounds {
  if (metric.endsWith('_percent')) return { min: 0, max: 100 };
  if (points.length === 0) return { min: 0, max: 1 };
  const highest = Math.max(...points.map((point) => point.value));
  return { min: 0, max: highest > 0 ? Number((highest * 1.1).toPrecision(12)) : 1 };
}

export function buildLinePath(
  points: MetricPoint[],
  width: number,
  height: number,
  bounds: AxisBounds,
): string {
  if (points.length === 0) return '';
  const span = bounds.max - bounds.min || 1;
  return points
    .map((point, index) => {
      const x = points.length === 1 ? width / 2 : (index / (points.length - 1)) * width;
      const y = height - ((point.value - bounds.min) / span) * height;
      return `${index === 0 ? 'M' : 'L'}${x.toFixed(2)},${Math.max(0, Math.min(height, y)).toFixed(2)}`;
    })
    .join(' ');
}

export function buildAreaPath(
  points: MetricPoint[],
  width: number,
  height: number,
  bounds: AxisBounds,
): string {
  const line = buildLinePath(points, width, height, bounds);
  if (!line) return '';
  const firstX = points.length === 1 ? width / 2 : 0;
  const lastX = points.length === 1 ? width / 2 : width;
  return `${line} L${lastX.toFixed(2)},${height} L${firstX.toFixed(2)},${height} Z`;
}
