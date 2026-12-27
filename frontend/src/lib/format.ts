import type {
  AlertSeverity,
  AlertStatus,
  IncidentStatus,
  ServiceEnvironment,
  ServiceStatus,
  ServiceTier,
  SimulationProfile,
} from '../api/types';

export function cx(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(' ');
}

const DATE_TIME = new Intl.DateTimeFormat('en-US', {
  month: 'short',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
});

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '—';
  return DATE_TIME.format(date);
}

export function formatRelative(value: string | null | undefined, now: number = Date.now()): string {
  if (!value) return 'never';
  const time = new Date(value).getTime();
  if (Number.isNaN(time)) return 'unknown';
  const seconds = Math.round((now - time) / 1000);
  if (seconds < 45) return 'just now';
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${Math.max(1, minutes)} min ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.floor(hours / 24);
  return `${days} d ago`;
}

export function formatResponseTime(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return '—';
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)} s`;
  return `${ms} ms`;
}

export function titleCase(value: string): string {
  const spaced = value.replace(/_/g, ' ');
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

export function pluralize(count: number, singular: string, plural: string = `${singular}s`): string {
  return `${count} ${count === 1 ? singular : plural}`;
}

export function formatPercent(part: number, total: number): string {
  if (!total) return '0%';
  return `${Math.round((part / total) * 100)}%`;
}

export const SERVICE_ENVIRONMENTS: ServiceEnvironment[] = ['production', 'staging', 'development', 'demo'];
export const SERVICE_TIERS: ServiceTier[] = ['critical', 'high', 'standard'];
export const SERVICE_STATUSES: ServiceStatus[] = ['healthy', 'degraded', 'down', 'unknown'];
export const SIMULATION_PROFILES: SimulationProfile[] = ['stable', 'degraded', 'flapping', 'outage', 'random'];
export const ALERT_SEVERITIES: AlertSeverity[] = ['critical', 'high', 'medium', 'low'];
export const ALERT_STATUSES: AlertStatus[] = ['open', 'acknowledged', 'resolved'];
export const INCIDENT_STATUSES: IncidentStatus[] = [
  'open',
  'investigating',
  'identified',
  'monitoring',
  'resolved',
  'closed',
];

export const SIMULATION_PROFILE_HINTS: Record<SimulationProfile, string> = {
  stable: 'Always reports healthy',
  degraded: 'Reports degraded but stays reachable',
  flapping: 'Alternates between healthy and degraded',
  outage: 'Reports down until switched back',
  random: 'Weighted mix of all outcomes',
};
