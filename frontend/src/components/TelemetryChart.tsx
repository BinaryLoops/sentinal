import type { MetricSeries } from '../api/types';
import { formatDateTime } from '../lib/format';
import {
  buildAreaPath,
  buildLinePath,
  formatMetricValue,
  metricBounds,
} from '../lib/telemetry';

export function UsageBar({
  label,
  value,
  warnAt,
  critAt,
}: {
  label: string;
  value: number | null | undefined;
  warnAt?: number;
  critAt?: number;
}) {
  const hasValue = value !== null && value !== undefined && !Number.isNaN(value);
  const clamped = hasValue ? Math.max(0, Math.min(100, value)) : 0;
  const fill = !hasValue
    ? 'bg-ink-600'
    : critAt !== undefined && value >= critAt
      ? 'bg-rose-400'
      : warnAt !== undefined && value >= warnAt
        ? 'bg-amber-400'
        : 'bg-sky-400';
  return (
    <div>
      <div className="flex items-center justify-between gap-2 text-xs">
        <span className="text-slate-400">{label}</span>
        <span className="font-medium tabular-nums text-slate-200">
          {formatMetricValue('value_percent', value)}
        </span>
      </div>
      <div
        className="mt-1 h-1.5 overflow-hidden rounded-full bg-ink-700"
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={hasValue ? Math.round(value) : undefined}
      >
        <div className={`h-full rounded-full ${fill}`} style={{ width: `${clamped}%` }} />
      </div>
    </div>
  );
}

const CHART_WIDTH = 640;
const CHART_HEIGHT = 200;

export function MetricChart({ series }: { series: MetricSeries }) {
  const points = series.points;
  if (points.length === 0) {
    return (
      <div
        role="status"
        className="rounded-lg border border-dashed border-ink-600 px-4 py-10 text-center text-xs text-slate-400"
      >
        No samples for {series.label.toLowerCase()} in this window yet.
      </div>
    );
  }

  const bounds = metricBounds(series.metric, points);
  const line = buildLinePath(points, CHART_WIDTH, CHART_HEIGHT, bounds);
  const area = buildAreaPath(points, CHART_WIDTH, CHART_HEIGHT, bounds);
  const first = points[0];
  const last = points[points.length - 1];
  const mid = (bounds.min + bounds.max) / 2;
  const description = `${series.label} over the last ${series.minutes} minutes: ${points.length} points, latest ${formatMetricValue(series.metric, last.value)}`;

  return (
    <figure>
      <div className="flex gap-2">
        <div className="flex w-16 shrink-0 flex-col justify-between py-0.5 text-right text-[11px] tabular-nums text-slate-400">
          <span>{formatMetricValue(series.metric, bounds.max)}</span>
          <span>{formatMetricValue(series.metric, mid)}</span>
          <span>{formatMetricValue(series.metric, bounds.min)}</span>
        </div>
        <div className="min-w-0 flex-1">
          <svg
            viewBox={`0 0 ${CHART_WIDTH} ${CHART_HEIGHT}`}
            preserveAspectRatio="none"
            className="h-44 w-full sm:h-52"
            role="img"
            aria-label={description}
          >
            <defs>
              <linearGradient id="metric-area" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="rgb(56 189 248)" stopOpacity="0.28" />
                <stop offset="100%" stopColor="rgb(56 189 248)" stopOpacity="0" />
              </linearGradient>
            </defs>
            {[0.25, 0.5, 0.75].map((fraction) => (
              <line
                key={fraction}
                x1="0"
                x2={CHART_WIDTH}
                y1={CHART_HEIGHT * fraction}
                y2={CHART_HEIGHT * fraction}
                stroke="rgb(51 65 85)"
                strokeWidth="1"
                strokeDasharray="4 6"
                vectorEffect="non-scaling-stroke"
              />
            ))}
            <path d={area} fill="url(#metric-area)" />
            <path
              d={line}
              fill="none"
              stroke="rgb(56 189 248)"
              strokeWidth="2"
              strokeLinejoin="round"
              strokeLinecap="round"
              vectorEffect="non-scaling-stroke"
            />
          </svg>
          <div className="mt-1 flex justify-between text-[11px] tabular-nums text-slate-400">
            <span>{formatDateTime(first.ts)}</span>
            <span>{formatDateTime(last.ts)}</span>
          </div>
        </div>
      </div>
      <figcaption className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-400">
        <span>
          Latest: <span className="font-medium text-slate-200">{formatMetricValue(series.metric, last.value)}</span>
        </span>
        <span>
          {points.length === 1 ? '1 sample' : `${points.length} samples`} in the last {series.minutes} min
        </span>
      </figcaption>
    </figure>
  );
}
