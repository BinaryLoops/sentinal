import { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { ArrowLeft, RefreshCw } from 'lucide-react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { commandApi } from '../api/endpoints';
import type { CommandWorkspace } from '../api/types';
import { useAuth } from '../auth/AuthContext';
import CollaborationPanel from '../components/command/CollaborationPanel';
import CommunicationsPanel from '../components/command/CommunicationsPanel';
import ContextPanel from '../components/command/ContextPanel';
import DecisionsPanel from '../components/command/DecisionsPanel';
import EscalationPanel from '../components/command/EscalationPanel';
import HandoverPanel from '../components/command/HandoverPanel';
import PostmortemPanel from '../components/command/PostmortemPanel';
import RolesPanel from '../components/command/RolesPanel';
import TimelinePanel from '../components/command/TimelinePanel';
import {
  Badge,
  Button,
  ErrorNotice,
  LoadingState,
  Notice,
  Panel,
  SeverityBadge,
  StatusBadge,
} from '../components/ui';
import { formatAge, postmortemTone, roleLabel } from '../lib/command';
import { formatDateTime } from '../lib/format';

const TABS = [
  { key: 'overview', label: 'Overview & roles' },
  { key: 'timeline', label: 'Timeline' },
  { key: 'collaboration', label: 'Collaboration' },
  { key: 'escalation', label: 'Escalation' },
  { key: 'communications', label: 'Communications' },
  { key: 'decisions', label: 'Decisions' },
  { key: 'handovers', label: 'Handovers' },
  { key: 'postmortem', label: 'Postmortem' },
  { key: 'context', label: 'Investigation & SLOs' },
  { key: 'audit', label: 'Audit' },
] as const;

type TabKey = (typeof TABS)[number]['key'];

export default function IncidentCommandPage() {
  const { incidentId = '' } = useParams<{ incidentId: string }>();
  const { user } = useAuth();

  const [workspace, setWorkspace] = useState<CommandWorkspace | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [tab, setTab] = useState<TabKey>('overview');

  const load = useCallback(
    async (silent = false) => {
      if (!incidentId) return;
      if (silent) setRefreshing(true);
      else setLoading(true);
      try {
        const result = await commandApi.workspace(incidentId);
        setWorkspace(result);
        setError(null);
      } catch (err) {
        setError(toApiError(err));
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [incidentId],
  );

  useEffect(() => {
    void load();
  }, [load]);

  if (loading && !workspace) return <LoadingState label="Loading incident command workspace…" />;
  if (error && !workspace) {
    return (
      <div className="space-y-3">
        <ErrorNotice
          error={error}
          title={error.status === 404 ? 'Incident not found' : 'Could not load the incident command workspace'}
          onRetry={() => void load()}
        />
        <Link to="/command" className="inline-flex items-center gap-1 text-xs text-sky-300 hover:text-sky-200">
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          Back to Command Center
        </Link>
      </div>
    );
  }
  if (!workspace || !user) return null;

  const { incident, capabilities, roles } = workspace;
  const onChanged = () => load(true);
  const now = Date.now();

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <Link to="/command" className="inline-flex items-center gap-1 text-sky-300 hover:text-sky-200">
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          Command Center
        </Link>
        <span className="text-slate-600">/</span>
        <Link to={`/incidents/${incident.id}`} className="text-sky-300 hover:text-sky-200">
          Incident detail
        </Link>
      </div>

      <header className="rounded-xl border border-ink-700/80 bg-ink-850/70 p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <SeverityBadge severity={incident.severity} />
              <StatusBadge kind="incident" status={incident.status} />
              <span className="text-[11px] font-mono text-slate-400">{incident.reference}</span>
              <span className="text-[11px] text-slate-400">age {formatAge(incident.created_at, now)}</span>
            </div>
            <h1 className="mt-1.5 text-lg font-semibold text-slate-50">{incident.title}</h1>
            {incident.summary && <p className="mt-1 text-xs text-slate-300">{incident.summary}</p>}
            <p className="mt-1.5 text-[11px] text-slate-400">
              Opened {formatDateTime(incident.created_at)}
              {incident.acknowledged_at ? ` · acknowledged ${formatDateTime(incident.acknowledged_at)}` : ''}
              {incident.resolved_at ? ` · resolved ${formatDateTime(incident.resolved_at)}` : ''}
              {roles.coverage !== undefined && roles.filled_roles.length > 0
                ? ` · command: ${roles.filled_roles.map(roleLabel).join(', ')}`
                : ' · no command roles assigned'}
            </p>
          </div>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => void load(true)}
            disabled={refreshing}
            aria-label="Refresh command workspace"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? 'animate-spin' : ''}`} aria-hidden="true" />
            {refreshing ? 'Refreshing…' : 'Refresh'}
          </Button>
        </div>
        <div className="mt-3 flex flex-wrap gap-1.5">
          <Badge tone={roles.missing_roles.length === 0 ? 'success' : 'warning'}>
            {roles.missing_roles.length === 0
              ? 'All critical command roles filled'
              : `Missing: ${roles.missing_roles.map(roleLabel).join(', ')}`}
          </Badge>
          <Badge tone={workspace.escalations.some((e) => e.status === 'open' || e.status === 'acknowledged') ? 'orange' : 'neutral'}>
            {workspace.escalations.length} escalation{workspace.escalations.length === 1 ? '' : 's'}
          </Badge>
          <Badge tone={workspace.communications.some((c) => c.status === 'pending_approval') ? 'warning' : 'neutral'}>
            {workspace.communications.length} communication{workspace.communications.length === 1 ? '' : 's'}
          </Badge>
          <Badge tone={workspace.postmortem ? postmortemTone(workspace.postmortem.status) : 'neutral'}>
            {workspace.postmortem ? `Postmortem: ${workspace.postmortem.status.replace('_', ' ')}` : 'No postmortem'}
          </Badge>
          <Badge tone={workspace.slo_link_count > 0 ? 'info' : 'neutral'}>
            {workspace.slo_link_count} linked SLO{workspace.slo_link_count === 1 ? '' : 's'}
          </Badge>
        </div>
      </header>

      {error && workspace && (
        <Notice tone="warning">
          Refresh failed: {error.message}. Showing the last loaded state.
        </Notice>
      )}

      {capabilities.is_observer_only && (
        <Notice tone="info">
          You are assigned as an observer on this incident. You can follow command activity; actions that change the
          incident are disabled or rejected.
        </Notice>
      )}

      <div className="overflow-x-auto border-b border-ink-700/70">
        <div role="tablist" aria-label="Command workspace sections" className="flex min-w-max gap-1">
          {TABS.map((t) => (
            <button
              key={t.key}
              type="button"
              role="tab"
              id={`command-tab-${t.key}`}
              aria-selected={tab === t.key}
              aria-controls={`command-panel-${t.key}`}
              onClick={() => setTab(t.key)}
              className={
                tab === t.key
                  ? 'border-b-2 border-sky-400 px-3 py-2 text-xs font-semibold text-sky-200'
                  : 'border-b-2 border-transparent px-3 py-2 text-xs font-medium text-slate-400 hover:text-slate-200'
              }
            >
              {t.label}
            </button>
          ))}
        </div>
      </div>

      <section
        role="tabpanel"
        id={`command-panel-${tab}`}
        aria-labelledby={`command-tab-${tab}`}
        className="space-y-4"
      >
        {tab === 'overview' && (
          <>
            <Panel title="Incident summary">
              <dl className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
                <div>
                  <dt className="text-slate-400">Commander</dt>
                  <dd className="mt-0.5 text-slate-100">
                    {roles.active.find((a) => a.role === 'incident_commander')?.user_name ?? 'Unassigned'}
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-400">Active roles</dt>
                  <dd className="mt-0.5 text-slate-100">{roles.active.length}</dd>
                </div>
                <div>
                  <dt className="text-slate-400">Decisions</dt>
                  <dd className="mt-0.5 text-slate-100">{workspace.decisions.length}</dd>
                </div>
                <div>
                  <dt className="text-slate-400">Comments</dt>
                  <dd className="mt-0.5 text-slate-100">{workspace.comments.length}</dd>
                </div>
                <div>
                  <dt className="text-slate-400">Pending handovers</dt>
                  <dd className="mt-0.5 text-slate-100">
                    {workspace.handovers.filter((h) => h.status === 'pending').length}
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-400">Open action items</dt>
                  <dd className="mt-0.5 text-slate-100">
                    {(workspace.postmortem?.action_items ?? []).filter(
                      (i) => i.status === 'open' || i.status === 'in_progress',
                    ).length}
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-400">Root cause</dt>
                  <dd className="mt-0.5 text-slate-100">{incident.root_cause ?? 'Not recorded'}</dd>
                </div>
                <div>
                  <dt className="text-slate-400">Resolution</dt>
                  <dd className="mt-0.5 text-slate-100">{incident.resolution_summary ?? 'Not resolved yet'}</dd>
                </div>
              </dl>
            </Panel>
            <RolesPanel workspace={workspace} user={user} onChanged={onChanged} />
          </>
        )}
        {tab === 'timeline' && <TimelinePanel workspace={workspace} user={user} onChanged={onChanged} />}
        {tab === 'collaboration' && (
          <CollaborationPanel workspace={workspace} user={user} onChanged={onChanged} />
        )}
        {tab === 'escalation' && <EscalationPanel workspace={workspace} user={user} onChanged={onChanged} />}
        {tab === 'communications' && (
          <CommunicationsPanel workspace={workspace} user={user} onChanged={onChanged} />
        )}
        {tab === 'decisions' && <DecisionsPanel workspace={workspace} user={user} onChanged={onChanged} />}
        {tab === 'handovers' && <HandoverPanel workspace={workspace} user={user} onChanged={onChanged} />}
        {tab === 'postmortem' && <PostmortemPanel workspace={workspace} user={user} onChanged={onChanged} />}
        {tab === 'context' && <ContextPanel workspace={workspace} user={user} onChanged={onChanged} />}
        {tab === 'audit' && (
          <Panel
            title="Command audit trail"
            description="Most recent command-center actions recorded for this incident."
          >
            {workspace.recent_audit.length === 0 ? (
              <p className="text-xs text-slate-400">No audit events recorded yet.</p>
            ) : (
              <ul className="divide-y divide-ink-700/60">
                {workspace.recent_audit.map((event) => (
                  <li key={event.id} className="py-2 first:pt-0 last:pb-0">
                    <div className="flex flex-wrap items-center gap-2 text-xs">
                      <span className="font-mono text-[11px] text-slate-500">#{event.seq}</span>
                      <Badge tone="neutral">{event.action}</Badge>
                      <span className="text-slate-200">{event.summary}</span>
                      <span className="ml-auto text-[11px] text-slate-500">
                        {event.actor_name ?? 'System'} · {formatDateTime(event.created_at)}
                      </span>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Panel>
        )}
      </section>
    </div>
  );
}
