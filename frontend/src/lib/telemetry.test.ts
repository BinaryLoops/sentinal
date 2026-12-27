import { describe, expect, it } from 'vitest';

import type { CollectionResult } from '../api/types';
import {
  alertSourceLabel,
  alertSourceTone,
  buildAreaPath,
  buildLinePath,
  collectionSummaryText,
  formatMetricValue,
  formatThroughput,
  metricBounds,
} from './telemetry';

const baseResult: CollectionResult = {
  collected_at: '2026-12-24T10:00:00Z',
  prometheus_reachable: true,
  skipped: false,
  reason: null,
  targets_checked: 2,
  targets_unreachable: 0,
  samples_written: 12,
  services_checked: 3,
  status_changes: 1,
  alerts_created: 1,
  alerts_resolved: 0,
  incidents_created: 0,
  errors: [],
  duration_ms: 850,
};

describe('telemetry formatters', () => {
  it('formats throughput across byte units', () => {
    expect(formatThroughput(null)).toBe('—');
    expect(formatThroughput(0)).toBe('0 B/s');
    expect(formatThroughput(512)).toBe('512 B/s');
    expect(formatThroughput(1536)).toBe('1.50 KB/s');
    expect(formatThroughput(12 * 1024 * 1024)).toBe('12.0 MB/s');
    expect(formatThroughput(250 * 1024 * 1024)).toBe('250 MB/s');
  });

  it('formats metric values by unit suffix', () => {
    expect(formatMetricValue('cpu_usage_percent', 42.25)).toBe('42.3%');
    expect(formatMetricValue('cpu_usage_percent', null)).toBe('—');
    expect(formatMetricValue('network_receive_bps', 2048)).toBe('2.00 KB/s');
  });

  it('summarises a collection result', () => {
    expect(collectionSummaryText(null)).toBe('No collection has run yet.');
    expect(collectionSummaryText({ ...baseResult, skipped: true, reason: 'Telemetry collection is disabled' })).toBe(
      'Collection skipped: Telemetry collection is disabled',
    );
    expect(
      collectionSummaryText({ ...baseResult, prometheus_reachable: false, errors: ['connection refused'] }),
    ).toBe('Prometheus unreachable: connection refused');
    expect(collectionSummaryText(baseResult)).toBe(
      '2 targets checked, 12 samples written, 3 service checks, 1 status change, 1 alert raised, 0 alerts resolved in 0.9 s.',
    );
  });

  it('labels alert sources with a fallback for unknown values', () => {
    expect(alertSourceLabel('telemetry')).toBe('Prometheus rule');
    expect(alertSourceLabel('monitoring')).toBe('Monitoring');
    expect(alertSourceTone('alertmanager')).toBe('accent');
    expect(alertSourceTone('mystery')).toBe('neutral');
  });
});

describe('metric chart geometry', () => {
  const points = [
    { ts: '2026-12-24T09:00:00Z', value: 20 },
    { ts: '2026-12-24T09:05:00Z', value: 50 },
    { ts: '2026-12-24T09:10:00Z', value: 100 },
  ];

  it('uses a fixed 0-100 axis for percentage metrics', () => {
    expect(metricBounds('cpu_usage_percent', points)).toEqual({ min: 0, max: 100 });
    expect(metricBounds('network_receive_bps', points)).toEqual({ min: 0, max: 110 });
    expect(metricBounds('network_receive_bps', [])).toEqual({ min: 0, max: 1 });
  });

  it('maps a single point to the centre of the chart', () => {
    expect(buildLinePath([points[0]], 100, 50, { min: 0, max: 100 })).toBe('M50.00,40.00');
    expect(buildAreaPath([points[0]], 100, 50, { min: 0, max: 100 })).toBe(
      'M50.00,40.00 L50.00,50 L50.00,50 Z',
    );
  });

  it('builds a polyline that spans the width and inverts the y axis', () => {
    expect(buildLinePath(points, 100, 50, { min: 0, max: 100 })).toBe(
      'M0.00,40.00 L50.00,25.00 L100.00,0.00',
    );
    expect(buildAreaPath(points, 100, 50, { min: 0, max: 100 })).toBe(
      'M0.00,40.00 L50.00,25.00 L100.00,0.00 L100.00,50 L0.00,50 Z',
    );
  });

  it('returns an empty path without points', () => {
    expect(buildLinePath([], 100, 50, { min: 0, max: 100 })).toBe('');
    expect(buildAreaPath([], 100, 50, { min: 0, max: 100 })).toBe('');
  });
});
