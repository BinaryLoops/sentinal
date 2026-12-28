import { Link } from 'react-router-dom';
import { AlertTriangle, ArrowRight, MessageSquare, ShieldAlert, Siren, UserCheck } from 'lucide-react';

import { commandApi } from '../api/endpoints';
import type { AlertSeverity } from '../api/types';
import {
  Badge,
  EmptyState,
  ErrorNotice,
  LoadingState,
  PageHeader,
  Panel,
  RefreshButton,
  SeverityBadge,
  StatusBadge,
} from '../components/ui';
import { useResource } from '../hooks/useResource';
import {
  commTone,
  escalationTone,
  eventTypeLabel,
  formatAge,
  postmortemTone,
  roleLabel,
} from '../lib/command';
import { formatDateTime, formatPercent, formatRelative } from '../lib/format';

const SEVERITIES: AlertSeverity[] = ['critical', 'high', 'medium', 'low'];
const SEVERITY_BAR: Record<AlertSeverity, string> = {
  critical: 'bg-rose-500',
  high: 'bg-orange-500',
  medium: 'bg-amber-400',
  low: 'bg-sky-400',
};

function Metric({
  label,
  value,
  hint,
  tone,
}: {
  label: string;
  value: string | number;
  hint?: string;
  tone?: 'danger' | 'warning';
}) {
  return (
    <div className="rounded-xl border border-ink-700/80 bg-ink-850/80 px-4 py-3">
      <p className="text-[11px] font-medium uppercase tracking-wide text-slate-400">{label}</p>
      <p
        className={
          tone === 'danger'
            ? 'mt-1 text-2xl font-semibold text-rose-300'
            : tone === 'warning'
              ? 'mt-1 text-2xl font-semibold text-amber-200'
              : 'mt-1 text-2xl font-semibold text-slate-50'
        }
      >
        {value}
      </p>
      {hint && <p className="mt-0.5 text-[11px] text-slate-400">{hint}</p>}
    </div>
  );
}

export default function CommandCenterPage() {
  const { data, loading, refreshing, error, reload } = useResource(() => commandApi.overview(), []);

  if (loading && !data) return <LoadingState label="Loading command overview…" />;
  if (error && !data) {
    return (
      <ErrorNotice
        error={error}
        title="Could not load the Incident Command Center"
        onRetry={() => void reload()}
      />
    );
  }
  if (!data) return null;

  const { metrics } = data;
  const now = Date.now();
  const severityCounts: Record<AlertSeverity, number> = { critical: 0, high: 0, medium: 0, low: 0 };
  for (const card of data.active_incidents) severityCounts[card.severity] += 1;
  const maxSeverity = Math.max(1, ...SEVERITIES.map((s) => severityCounts[s]));

  return (
    <div className="space-y-5">
      <PageHeader
        title="Incident Command Center"
        description="Command ownership, escalations, stakeholder communications and post-incident reviews across active incidents."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Link
              to="/command/settings"
              className="inline-flex items-center gap-1.5 rounded-lg border border-ink-600 bg-ink-850 px-3 py-1.5 text-xs font-medium text-slate-200 transition-colors hover:bg-ink-800"
            >
              Escalation policies & templates
            </Link>
            <Link
              to="/incidents"
              className="inline-flex items-center gap-1.5 rounded-lg border border-ink-600 bg-ink-850 px-3 py-1.5 text-xs font-medium text-slate-200 transition-colors hover:bg-ink-800"
            >
              All incidents
            </Link>
            <RefreshButton onClick={() => void reload({ silent: true })} busy={refreshing} />
          </div>
        }
      />

      {refreshing && <p className="text-[11px] text-slate-400">Refreshing…</p>}

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4">
        <Metric
          label="Active incidents"
          value={metrics.active_incidents}
          hint={`${metrics.incidents_with_commander} with an incident commander`}
        />
        <Metric
          label="Commander coverage"
          value={formatPercent(metrics.incidents_with_commander, metrics.active_incidents)}
          hint={`${metrics.unassigned_incidents} without a commander`}
          tone={metrics.unassigned_incidents > 0 ? 'warning' : undefined}
        />
        <Metric
          label="Active escalations"
          value={metrics.active_escalations}
          hint={`${metrics.overdue_escalations} overdue · ${metrics.unacknowledged_escalations} unacknowledged`}
          tone={metrics.overdue_escalations > 0 ? 'danger' : undefined}
        />
        <Metric
          label="Pending comms approvers"
          value={metrics.pending_comms}
          hint="Drafts waiting for approval"
          tone={metrics.pending_comms > 0 ? 'warning' : undefined}
        />
        <Metric
          label="Pending handovers"
          value={metrics.pending_handovers}
          hint="Shift handovers awaiting acceptance"
        />
        <Metric
          label="Postmortems in progress"
          value={metrics.postmortems_in_progress}
          hint={`${metrics.enabled_policies} enabled escalation policies`}
        />
        <Metric
          label="Open action items"
          value={metrics.open_action_items}
          hint={`${metrics.overdue_action_items} overdue`}
          tone={metrics.overdue_action_items > 0 ? 'warning' : undefined}
        />
        <Metric
          label="Timeline events (24h)"
          value={metrics.timeline_events_24h}
          hint={`Updated ${formatRelative(data.generated_at, now)}`}
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <Panel title="Active incident command cards" className="lg:col-span-2">
          {data.active_incidents.length === 0 ? (
            <EmptyState
              title="No active incidents"
              description="Command cards appear here for incidents in open, investigating, identified or monitoring status."
            />
          ) : (
            <ul className="space-y-3">
              {data.active_incidents.map((card) => (
                <li
                  key={card.incident_id}
                  className="rounded-xl border border-ink-700/80 bg-ink-850/70 p-4"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <SeverityBadge severity={card.severity} />
                        <StatusBadge kind="incident" status={card.status} />
                        <span className="text-[11px] font-mono text-slate-400">{card.reference}</span>
                        <span className="text-[11px] text-slate-400">age {formatAge(card.created_at, now)}</span>
                      </div>
                      <Link
                        to={`/incidents/${card.incident_id}/command`}
                        className="mt-1.5 block text-sm font-semibold text-sky-300 hover:text-sky-200"
                      >
                        {card.title}
                      </Link>
                      <p className="mt-1 text-xs text-slate-400">
                        {card.commander ? (
                          <>
                            Commander: <span className="text-slate-200">{card.commander.user_name}</span>
                          </>
                        ) : (
                          <span className="text-amber-200">No incident commander assigned</span>
                        )}
                        {card.roles.length > 0 && (
                          <>
                            {' · '}
                            {card.roles.map((r) => `${roleLabel(r.role)}: ${r.user_name}`).join(' · ')}
                          </>
                        )}
                      </p>
                    </div>
                    <Link
                      to={`/incidents/${card.incident_id}/command`}
                      className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-sky-500/15 px-3 py-1.5 text-xs font-medium text-sky-200 ring-1 ring-inset ring-sky-400/30 hover:bg-sky-500/25"
                    >
                      Open command workspace
                      <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                    </Link>
                  </div>
                  <div className="mt-3 flex flex-wrap gap-1.5">
                    {card.missing_roles.map((role) => (
                      <Badge key={role} tone="warning">
                        Missing: {roleLabel(role)}
                      </Badge>
                    ))}
                    {card.open_escalations > 0 && (
                      <Badge tone={card.overdue_escalations > 0 ? 'danger' : 'orange'}>
                        {card.open_escalations} open escalation{card.open_escalations === 1 ? '' : 's'}
                        {card.overdue_escalations > 0 ? ` · ${card.overdue_escalations} overdue` : ''}
                      </Badge>
                    )}
                    {card.pending_comms > 0 && (
                      <Badge tone="warning">{card.pending_comms} comms pending</Badge>
                    )}
                    {card.pending_handover && (
                      <Badge tone="info">Handover pending → {card.pending_handover.to_user_name}</Badge>
                    )}
                    {card.postmortem_status && (
                      <Badge tone={postmortemTone(card.postmortem_status)}>
                        Postmortem: {card.postmortem_status.replace('_', ' ')}
                      </Badge>
                    )}
                    {card.my_roles.length > 0 && (
                      <Badge tone="accent">You: {card.my_roles.map(roleLabel).join(', ')}</Badge>
                    )}
                  </div>
                  <p className="mt-2 text-[11px] text-slate-500">
                    Last timeline activity: {formatRelative(card.last_timeline_at, now)}
                    {card.assigned_to ? ` · Incident assignee on record: ${card.assigned_to}` : ''}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </Panel>

        <div className="space-y-4">
          <Panel title="Severity distribution">
            {data.active_incidents.length === 0 ? (
              <p className="text-xs text-slate-400">No active incidents to chart.</p>
            ) : (
              <ul className="space-y-2.5">
                {SEVERITIES.map((severity) => (
                  <li key={severity}>
                    <div className="flex items-center justify-between text-xs">
                      <span className="text-slate-300">{severity.toUpperCase()}</span>
                      <span className="text-slate-400">{severityCounts[severity]}</span>
                    </div>
                    <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-ink-700">
                      <div
                        className={`h-full rounded-full ${SEVERITY_BAR[severity]}`}
                        style={{ width: `${(severityCounts[severity] / maxSeverity) * 100}%` }}
                      />
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          <Panel
            title="My command assignments"
            description="Roles you currently hold on active incidents."
          >
            {data.my_assignments.length === 0 ? (
              <p className="text-xs text-slate-400">You have no active command roles.</p>
            ) : (
              <ul className="space-y-2">
                {data.my_assignments.map((a) => (
                  <li key={a.assignment_id} className="rounded-lg border border-ink-700/70 px-3 py-2">
                    <div className="flex items-center justify-between gap-2">
                      <Badge tone="accent">{roleLabel(a.role)}</Badge>
                      <span className="text-[11px] text-slate-400">{a.reference}</span>
                    </div>
                    <Link
                      to={`/incidents/${a.incident_id}/command`}
                      className="mt-1 block text-xs font-medium text-sky-300 hover:text-sky-200"
                    >
                      {a.incident_title}
                    </Link>
                    {a.scope && <p className="mt-0.5 text-[11px] text-slate-400">Scope: {a.scope}</p>}
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          <Panel title="Unassigned incidents">
            {data.unassigned_incidents.length === 0 ? (
              <p className="text-xs text-slate-400">Every active incident has an incident commander.</p>
            ) : (
              <ul className="space-y-2">
                {data.unassigned_incidents.map((inc) => (
                  <li key={inc.incident_id} className="flex items-start gap-2 text-xs">
                    <UserCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-300" aria-hidden="true" />
                    <div className="min-w-0">
                      <Link
                        to={`/incidents/${inc.incident_id}/command`}
                        className="font-medium text-sky-300 hover:text-sky-200"
                      >
                        {inc.reference} · {inc.title}
                      </Link>
                      <p className="text-[11px] text-slate-400">
                        {inc.severity.toUpperCase()} · {inc.status.replace('_', ' ')} · age{' '}
                        {formatAge(inc.created_at, now)}
                      </p>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Panel>
        </div>
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <Panel title="Active escalations">
          {data.active_escalations.length === 0 ? (
            <p className="text-xs text-slate-400">No open or acknowledged escalations.</p>
          ) : (
            <ul className="divide-y divide-ink-700/60">
              {data.active_escalations.map((esc) => (
                <li key={esc.id} className="py-2.5 first:pt-0 last:pb-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge tone={escalationTone(esc.status)}>{esc.status}</Badge>
                    {esc.overdue && <Badge tone="danger">overdue</Badge>}
                    <Link
                      to={`/incidents/${esc.incident_id}/command`}
                      className="text-xs font-medium text-sky-300 hover:text-sky-200"
                    >
                      {esc.incident_reference ?? 'Incident'}
                    </Link>
                    <span className="text-[11px] text-slate-400">
                      {esc.policy_name ?? esc.trigger_type} · level {esc.current_level}
                    </span>
                  </div>
                  <p className="mt-1 text-[11px] text-slate-400">
                    Started {formatDateTime(esc.started_at)}
                    {esc.next_due_at ? ` · next due ${formatDateTime(esc.next_due_at)}` : ''}
                    {esc.trigger_reason ? ` · ${esc.trigger_reason}` : ''}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </Panel>

        <Panel title="Pending communications approval">
          {data.pending_comms.length === 0 ? (
            <p className="text-xs text-slate-400">No communication drafts are waiting for approval.</p>
          ) : (
            <ul className="divide-y divide-ink-700/60">
              {data.pending_comms.map((comm) => (
                <li key={comm.id} className="py-2.5 first:pt-0 last:pb-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge tone={commTone(comm.status)}>{comm.status.replace('_', ' ')}</Badge>
                    <Badge tone="info">{comm.channel}</Badge>
                    <Link
                      to={`/incidents/${comm.incident_id}/command`}
                      className="text-xs font-medium text-sky-300 hover:text-sky-200"
                    >
                      {comm.incident_reference ?? 'Incident'}
                    </Link>
                  </div>
                  <p className="mt-1 text-xs text-slate-200">{comm.subject || '(no subject)'}</p>
                  <p className="mt-0.5 text-[11px] text-slate-400">
                    {comm.category.replace(/_/g, ' ')} · audience {comm.audience || '—'}
                    {comm.created_by_name ? ` · drafted by ${comm.created_by_name}` : ''}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </Panel>

        <Panel title="Pending handovers">
          {data.pending_handovers.length === 0 ? (
            <p className="text-xs text-slate-400">No shift handovers are awaiting acceptance.</p>
          ) : (
            <ul className="divide-y divide-ink-700/60">
              {data.pending_handovers.map((h) => (
                <li key={h.id} className="py-2.5 first:pt-0 last:pb-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge tone={handoverBadgeTone(h.status)}>{h.status}</Badge>
                    <Link
                      to={`/incidents/${h.incident_id}/command`}
                      className="text-xs font-medium text-sky-300 hover:text-sky-200"
                    >
                      {h.incident_reference ?? 'Incident'}
                    </Link>
                    <span className="text-[11px] text-slate-400">
                      {h.from_user_name ?? 'Someone'} → {h.to_user_name}
                    </span>
                  </div>
                  <p className="mt-1 line-clamp-2 text-xs text-slate-300">{h.shift_summary}</p>
                  <p className="mt-0.5 text-[11px] text-slate-500">{formatDateTime(h.created_at)}</p>
                </li>
              ))}
            </ul>
          )}
        </Panel>

        <Panel title="Post-incident reviews">
          {data.postmortems.length === 0 ? (
            <p className="text-xs text-slate-400">No post-incident reviews in draft or review.</p>
          ) : (
            <ul className="divide-y divide-ink-700/60">
              {data.postmortems.map((pm) => (
                <li key={pm.id} className="py-2.5 first:pt-0 last:pb-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge tone={postmortemTone(pm.status)}>{pm.status.replace('_', ' ')}</Badge>
                    <Link
                      to={`/incidents/${pm.incident_id}/command`}
                      className="text-xs font-medium text-sky-300 hover:text-sky-200"
                    >
                      {pm.title}
                    </Link>
                  </div>
                  <p className="mt-1 text-[11px] text-slate-400">
                    {pm.action_items.length} action item{pm.action_items.length === 1 ? '' : 's'} · updated{' '}
                    {formatDateTime(pm.updated_at)}
                    {pm.generated_draft ? ' · AI-assisted draft' : ''}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </Panel>
      </div>

      <Panel
        title="Recent timeline activity"
        description="Latest entries recorded across incident command timelines."
      >
        {data.recent_timeline.length === 0 ? (
          <EmptyState
            title="No timeline activity yet"
            description="Entries appear here once responders record notes, decisions, escalations or communications."
          />
        ) : (
          <ul className="divide-y divide-ink-700/60">
            {data.recent_timeline.map((event) => (
              <li key={event.id} className="flex flex-wrap items-start gap-2 py-2.5 first:pt-0 last:pb-0">
                <Badge tone="neutral">{eventTypeLabel(event.event_type)}</Badge>
                <div className="min-w-0 flex-1">
                  <p className="text-xs text-slate-200">{event.title || event.body || event.event_type}</p>
                  <p className="mt-0.5 text-[11px] text-slate-400">
                    {event.actor_name ?? event.source} · {formatDateTime(event.created_at)}
                    {event.visibility !== 'internal' ? ` · ${event.visibility}` : ''}
                  </p>
                </div>
                <Link
                  to={`/incidents/${event.incident_id}/command`}
                  className="text-[11px] font-medium text-sky-300 hover:text-sky-200"
                >
                  Open workspace
                </Link>
              </li>
            ))}
          </ul>
        )}
      </Panel>

      <div className="flex flex-wrap gap-4 text-[11px] text-slate-500">
        <span className="inline-flex items-center gap-1">
          <Siren className="h-3.5 w-3.5" aria-hidden="true" /> Active statuses: open, investigating, identified, monitoring
        </span>
        <span className="inline-flex items-center gap-1">
          <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" /> Overdue escalations and action items are highlighted
        </span>
        <span className="inline-flex items-center gap-1">
          <MessageSquare className="h-3.5 w-3.5" aria-hidden="true" /> External communications always require approval before sending
        </span>
        <span className="inline-flex items-center gap-1">
          <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" /> Generated {formatDateTime(data.generated_at)}
        </span>
      </div>
    </div>
  );
}

function handoverBadgeTone(status: string) {
  return status === 'pending' ? 'warning' : status === 'accepted' ? 'success' : status === 'rejected' ? 'danger' : 'neutral';
}
