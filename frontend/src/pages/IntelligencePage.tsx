import { useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight, Play } from 'lucide-react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { intelligenceApi } from '../api/endpoints';
import type {
  AlertGroup,
  DetectionEvent,
  DetectionEventStatus,
  DetectionKind,
  DetectionRunResult,
  Topology,
} from '../api/types';
import {
  Badge,
  Button,
  EmptyState,
  ErrorNotice,
  LoadingState,
  Notice,
  PageHeader,
  Panel,
  RefreshButton,
  Select,
  SeverityBadge,
} from '../components/ui';
import type { Tone } from '../components/ui';
import { useResource } from '../hooks/useResource';
import { formatDateTime, formatRelative, pluralize, titleCase } from '../lib/format';

const KIND_LABELS: Record<DetectionKind, string> = {
  threshold: 'Threshold',
  statistical: 'Statistical anomaly',
  rate_of_change: 'Rate of change',
  forecast: 'Forecast',
  missing_telemetry: 'Missing telemetry',
};

const KIND_TONES: Record<DetectionKind, Tone> = {
  threshold: 'danger',
  statistical: 'accent',
  rate_of_change: 'warning',
  forecast: 'amber',
  missing_telemetry: 'orange',
};

const KINDS: DetectionKind[] = ['threshold', 'statistical', 'rate_of_change', 'forecast', 'missing_telemetry'];

function formatNumber(value: number | null): string {
  if (value === null) return '—';
  return Math.abs(value) >= 100 ? value.toFixed(1) : value.toFixed(2);
}

function confidenceTone(value: number): Tone {
  if (value >= 0.8) return 'success';
  if (value >= 0.5) return 'warning';
  return 'neutral';
}

function DetectionEventRow({ event }: { event: DetectionEvent }) {
  const details = Object.entries(event.evidence ?? {}).filter(
    ([, value]) => value !== null && value !== undefined && value !== '',
  );
  return (
    <li className="rounded-xl border border-ink-700/70 bg-ink-900/40 px-3 py-2.5 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={event.status === 'active' ? 'danger' : 'success'}>{titleCase(event.status)}</Badge>
        <Badge tone={KIND_TONES[event.kind]}>{KIND_LABELS[event.kind]}</Badge>
        <SeverityBadge severity={event.severity} />
        <span className="min-w-0 break-words font-medium text-slate-100">{event.title}</span>
        <span className="ml-auto text-slate-400" title={formatDateTime(event.last_seen_at)}>
          {formatRelative(event.last_seen_at)}
        </span>
      </div>
      <p className="mt-1.5 break-words leading-relaxed text-slate-300">{event.message}</p>
      <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-400">
        <span className="font-mono text-slate-300">{event.metric}</span>
        {event.target_name && <span>target: {event.target_name}</span>}
        {event.service_id && event.service_name && (
          <Link to={`/services/${event.service_id}`} className="text-accent-400 hover:text-accent-300">
            {event.service_name}
          </Link>
        )}
        {(event.service_name || event.target_name) && (
          <span className="text-slate-500">·</span>
        )}
        <span>
          value <span className="font-mono text-slate-200">{formatNumber(event.value)}</span> vs baseline{' '}
          <span className="font-mono text-slate-200">{formatNumber(event.baseline)}</span>
        </span>
        <span>
          score <span className="font-mono text-slate-200">{event.score.toFixed(2)}</span>
        </span>
        <span title={event.fingerprint}>
          fingerprint <span className="font-mono text-slate-300">{event.fingerprint.slice(0, 10)}…</span>
        </span>
      </div>
      {details.length > 0 && (
        <details className="mt-1.5">
          <summary className="cursor-pointer text-[11px] font-medium text-slate-400 hover:text-slate-200">
            Detection evidence ({details.length})
          </summary>
          <dl className="mt-1.5 grid grid-cols-1 gap-x-4 gap-y-1 sm:grid-cols-2">
            {details.map(([key, value]) => (
              <div key={key} className="min-w-0">
                <dt className="inline text-[11px] text-slate-400">{key}: </dt>
                <dd className="inline break-words font-mono text-[11px] text-slate-200">
                  {typeof value === 'object' ? JSON.stringify(value) : String(value)}
                </dd>
              </div>
            ))}
          </dl>
        </details>
      )}
    </li>
  );
}

function AlertGroupCard({ group }: { group: AlertGroup }) {
  const services = Array.from(new Set(group.members.map((member) => member.service_name).filter(Boolean)));
  return (
    <li className="rounded-xl border border-ink-700/70 bg-ink-900/40 p-3 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={confidenceTone(group.confidence)}>{Math.round(group.confidence * 100)}% confidence</Badge>
        <Badge tone="neutral">score {group.score.toFixed(2)}</Badge>
        <span className="text-slate-400">
          {pluralize(group.members.length, 'alert')} across {pluralize(services.length, 'service')}
        </span>
      </div>
      <p className="mt-1.5 leading-relaxed text-slate-300">{group.summary}</p>
      <ul className="mt-2 space-y-1.5">
        {group.members.map((member) => (
          <li key={member.alert_id} className="rounded-lg bg-ink-900/60 px-3 py-2">
            <div className="flex flex-wrap items-center gap-2">
              {member.severity && <SeverityBadge severity={member.severity} />}
              <span className="min-w-0 break-words font-medium text-slate-200">{member.title ?? 'Alert'}</span>
              {member.status && <Badge tone="neutral">{titleCase(member.status)}</Badge>}
              <span className="ml-auto text-slate-400" title={formatDateTime(member.last_seen_at)}>
                {formatRelative(member.last_seen_at)}
              </span>
            </div>
            <p className="mt-1 text-[11px] text-slate-400">
              {member.rule ? titleCase(member.rule.replace(/_/g, ' ')) : 'Rule not recorded'}
              {member.service_name ? ` · ${member.service_name}` : ''}
              {member.instance ? ` · ${member.instance}` : ''}
              {member.metric ? ` · ${member.metric}` : ''}
            </p>
          </li>
        ))}
      </ul>
      {group.edges.length > 0 && (
        <details className="mt-2">
          <summary className="cursor-pointer text-[11px] font-medium text-slate-400 hover:text-slate-200">
            Correlation explanation ({group.edges.length} {group.edges.length === 1 ? 'pair' : 'pairs'})
          </summary>
          <ul className="mt-1.5 space-y-2">
            {group.edges.map((edge, index) => (
              <li key={`${edge.from}-${edge.to}-${index}`} className="rounded-lg bg-ink-900/60 px-3 py-2">
                <p className="flex flex-wrap items-center gap-1.5 font-mono text-[11px] text-accent-400">
                  {edge.from.slice(0, 8)} <ArrowRight className="h-3 w-3 text-slate-400" aria-hidden="true" />{' '}
                  {edge.to.slice(0, 8)}
                </p>
                <p className="mt-1 leading-relaxed text-slate-400">{edge.correlation.summary}</p>
                <ul className="mt-1 space-y-0.5 text-[11px] text-slate-400">
                  {edge.correlation.factors.map((factor) => (
                    <li key={factor.name}>
                      {titleCase(factor.name.replace(/_/g, ' '))}: {factor.detail || factor.score.toFixed(2)}
                    </li>
                  ))}
                </ul>
              </li>
            ))}
          </ul>
        </details>
      )}
    </li>
  );
}

function TopologyPanel({ topology }: { topology: Topology }) {
  const names = new Map(topology.nodes.map((node) => [node.id, node]));
  return (
    <Panel
      title="Service topology"
      description={`${pluralize(topology.nodes.length, 'service')} and ${pluralize(topology.edges.length, 'dependency edge')}.`}
    >
      {topology.nodes.length === 0 ? (
        <p className="text-xs text-slate-400">No services registered yet.</p>
      ) : (
        <div className="space-y-4 text-xs">
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">Services</p>
            <ul className="mt-2 flex flex-wrap gap-2">
              {topology.nodes.map((node) => (
                <li key={node.id}>
                  <Link
                    to={`/services/${node.id}`}
                    className="inline-flex items-center gap-2 rounded-lg border border-ink-700/70 bg-ink-900/40 px-2.5 py-1.5 text-slate-200 hover:border-accent-400/50"
                  >
                    <span className="font-medium">{node.name}</span>
                    <Badge
                      tone={
                        node.status === 'healthy'
                          ? 'success'
                          : node.status === 'degraded'
                            ? 'warning'
                            : node.status === 'down'
                              ? 'danger'
                              : 'neutral'
                      }
                    >
                      {titleCase(node.status)}
                    </Badge>
                  </Link>
                </li>
              ))}
            </ul>
          </div>
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">Dependency edges</p>
            {topology.edges.length === 0 ? (
              <p className="mt-1.5 text-slate-400">
                No dependency edges yet. Add them from a service page to improve correlation and root cause ranking.
              </p>
            ) : (
              <ul className="mt-2 space-y-1.5">
                {topology.edges.map((edge, index) => (
                  <li
                    key={`${edge.service_id}-${edge.depends_on_service_id}-${index}`}
                    className="flex flex-wrap items-center gap-2 rounded-lg bg-ink-900/50 px-3 py-2"
                  >
                    <Link to={`/services/${edge.service_id}`} className="font-medium text-accent-400 hover:text-accent-300">
                      {names.get(edge.service_id)?.name ?? edge.service_id}
                    </Link>
                    <ArrowRight className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
                    <Link
                      to={`/services/${edge.depends_on_service_id}`}
                      className="font-medium text-accent-400 hover:text-accent-300"
                    >
                      {names.get(edge.depends_on_service_id)?.name ?? edge.depends_on_service_id}
                    </Link>
                    {edge.description && <span className="text-slate-400">· {edge.description}</span>}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
    </Panel>
  );
}

function runSummary(result: DetectionRunResult): string {
  if (!result.enabled) return 'Detection is currently disabled in server configuration.';
  return `Evaluated ${pluralize(result.evaluated_targets, 'target')} and analysed ${pluralize(
    result.metrics_analyzed,
    'metric sample series',
  )}: ${pluralize(result.findings, 'finding')}, ${result.created} new, ${result.updated} updated, ${result.resolved} resolved; alerts ${result.alerts_created} created, ${result.alerts_updated} updated, ${result.alerts_resolved} resolved.`;
}

export default function IntelligencePage() {
  const [statusFilter, setStatusFilter] = useState<DetectionEventStatus | ''>('active');
  const [kindFilter, setKindFilter] = useState<DetectionKind | ''>('');
  const events = useResource(
    () =>
      intelligenceApi.detectionEvents({
        status: statusFilter || undefined,
        kind: kindFilter || undefined,
        limit: 50,
      }),
    [statusFilter, kindFilter],
    { refreshMs: 20000 },
  );
  const groups = useResource(() => intelligenceApi.alertGroups(), [], { refreshMs: 20000 });
  const topology = useResource(() => intelligenceApi.topology(), [], { refreshMs: 60000 });
  const [running, setRunning] = useState(false);
  const [runResult, setRunResult] = useState<DetectionRunResult | null>(null);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const refreshAll = () => {
    void events.reload({ silent: true });
    void groups.reload({ silent: true });
    void topology.reload({ silent: true });
  };

  const handleRun = async () => {
    setRunning(true);
    setActionError(null);
    setMessage(null);
    try {
      const result = await intelligenceApi.runDetection();
      setRunResult(result);
      setMessage('Detection run completed.');
      refreshAll();
    } catch (caught) {
      setActionError(toApiError(caught));
    } finally {
      setRunning(false);
    }
  };

  const eventItems = events.data?.items ?? [];

  return (
    <div className="space-y-5">
      <PageHeader
        title="Intelligence"
        description="Detection events, normalized alert correlation and the service dependency topology."
        actions={
          <>
            <RefreshButton
              onClick={refreshAll}
              busy={events.refreshing || groups.refreshing || topology.refreshing}
            />
            <Button variant="primary" size="sm" onClick={() => void handleRun()} loading={running}>
              <Play className="h-3.5 w-3.5" aria-hidden="true" />
              Run detection
            </Button>
          </>
        }
      />

      {message && (
        <Notice tone="success">
          {message}
          {runResult ? ` ${runSummary(runResult)}` : ''}
        </Notice>
      )}
      {actionError && (
        <ErrorNotice error={actionError} title="Could not run detection" onRetry={() => void handleRun()} />
      )}

      <Panel
        title="Detection event history"
        description="Threshold, statistical anomaly, rate-of-change, forecast and missing-telemetry findings."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <label className="sr-only" htmlFor="detection-status-filter">
              Filter by status
            </label>
            <Select
              id="detection-status-filter"
              value={statusFilter}
              onChange={(event) => setStatusFilter(event.target.value as DetectionEventStatus | '')}
              className="w-32"
            >
              <option value="active">Active</option>
              <option value="resolved">Resolved</option>
              <option value="">All statuses</option>
            </Select>
            <label className="sr-only" htmlFor="detection-kind-filter">
              Filter by detection kind
            </label>
            <Select
              id="detection-kind-filter"
              value={kindFilter}
              onChange={(event) => setKindFilter(event.target.value as DetectionKind | '')}
              className="w-44"
            >
              <option value="">All kinds</option>
              {KINDS.map((kind) => (
                <option key={kind} value={kind}>
                  {KIND_LABELS[kind]}
                </option>
              ))}
            </Select>
          </div>
        }
      >
        {events.error && (
          <ErrorNotice
            error={events.error}
            title="Could not load detection events"
            onRetry={() => void events.reload()}
          />
        )}
        {events.loading && !events.data && <LoadingState label="Loading detection events…" />}
        {events.data && eventItems.length === 0 && (
          <EmptyState
            title="No detection events"
            description="Run detection or wait for the next telemetry collection; findings will appear here."
          />
        )}
        {eventItems.length > 0 && (
          <ul className="space-y-2">
            {eventItems.map((event) => (
              <DetectionEventRow key={event.id} event={event} />
            ))}
          </ul>
        )}
        {events.data && events.data.total > eventItems.length && (
          <p className="mt-3 text-[11px] text-slate-400">
            Showing the latest {eventItems.length} of {events.data.total} events.
          </p>
        )}
      </Panel>

      <Panel
        title="Correlated alert groups"
        description="Open alerts grouped by time proximity, service dependencies, shared resources and symptoms."
      >
        {groups.error && (
          <ErrorNotice
            error={groups.error}
            title="Could not load alert groups"
            onRetry={() => void groups.reload()}
          />
        )}
        {groups.loading && !groups.data && <LoadingState label="Loading alert groups…" />}
        {groups.data && groups.data.length === 0 && (
          <p className="text-xs text-slate-400">
            No correlated alert groups right now. Groups appear when two or more open alerts are linked.
          </p>
        )}
        {groups.data && groups.data.length > 0 && (
          <ul className="space-y-3">
            {groups.data.map((group) => (
              <AlertGroupCard key={group.alert_ids.join('-')} group={group} />
            ))}
          </ul>
        )}
      </Panel>

      {topology.error && (
        <ErrorNotice
          error={topology.error}
          title="Could not load topology"
          onRetry={() => void topology.reload()}
        />
      )}
      {topology.loading && !topology.data && (
        <Panel title="Service topology">
          <LoadingState label="Loading topology…" />
        </Panel>
      )}
      {topology.data && <TopologyPanel topology={topology.data} />}
    </div>
  );
}
