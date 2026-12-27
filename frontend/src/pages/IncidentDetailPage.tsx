import { useState } from 'react';
import type { FormEvent } from 'react';
import { Link, useParams } from 'react-router-dom';
import { ArrowLeft, ArrowRight, Pencil } from 'lucide-react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { incidentsApi } from '../api/endpoints';
import type {
  IncidentDetail,
  IncidentEventType,
  IncidentStatus,
  AlertSeverity,
} from '../api/types';
import IncidentIntelligencePanels from '../components/IncidentIntelligence';
import ExecutionWorkspace from '../components/ExecutionWorkspace';
import RemediationPanel from '../components/RemediationPanel';
import WorkflowPanel from '../components/WorkflowPanel';
import {
  Badge,
  Button,
  EmptyState,
  ErrorNotice,
  Field,
  LoadingState,
  Modal,
  Notice,
  Panel,
  RefreshButton,
  Select,
  SeverityBadge,
  StatusBadge,
  Textarea,
} from '../components/ui';
import type { Tone } from '../components/ui';
import { useResource } from '../hooks/useResource';
import {
  ALERT_SEVERITIES,
  formatDateTime,
  formatRelative,
  pluralize,
  titleCase,
} from '../lib/format';

const TRANSITION_LABEL: Record<IncidentStatus, string> = {
  open: 'Reopen incident',
  investigating: 'Start investigating',
  identified: 'Mark identified',
  monitoring: 'Move to monitoring',
  resolved: 'Resolve incident',
  closed: 'Close incident',
};

function eventTone(eventType: IncidentEventType): Tone {
  if (eventType.includes('status')) return 'accent';
  if (eventType.includes('alert')) return 'warning';
  if (eventType.includes('investigation')) return 'info';
  if (eventType.includes('resolved') || eventType.includes('closed')) return 'success';
  if (eventType.includes('created')) return 'danger';
  return 'neutral';
}

function EditIncidentModal({
  incident,
  open,
  onClose,
  onSaved,
}: {
  incident: IncidentDetail;
  open: boolean;
  onClose: () => void;
  onSaved: (incident: IncidentDetail) => void;
}) {
  const [severity, setSeverity] = useState<AlertSeverity>(incident.severity);
  const [summary, setSummary] = useState(incident.summary);
  const [rootCause, setRootCause] = useState(incident.root_cause ?? '');
  const [resolutionSummary, setResolutionSummary] = useState(incident.resolution_summary ?? '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  const fieldErrors = error?.fieldErrors ?? {};

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const saved = await incidentsApi.update(incident.id, {
        severity,
        summary: summary.trim(),
        root_cause: rootCause.trim() || null,
        resolution_summary: resolutionSummary.trim() || null,
      });
      onSaved(saved);
    } catch (caught) {
      setError(toApiError(caught));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open={open}
      title={`Edit ${incident.reference}`}
      description="Root cause and resolution summary are your notes for the record; nothing is inferred automatically."
      onClose={() => !busy && onClose()}
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="primary" type="submit" form="edit-incident-form" loading={busy}>
            Save changes
          </Button>
        </>
      }
    >
      <form id="edit-incident-form" onSubmit={handleSubmit} className="space-y-4" noValidate>
        {error && <ErrorNotice error={error} title="Could not update incident" />}
        <Field label="Severity" htmlFor="edit-incident-severity" error={fieldErrors.severity}>
          <Select
            id="edit-incident-severity"
            value={severity}
            onChange={(event) => setSeverity(event.target.value as AlertSeverity)}
          >
            {ALERT_SEVERITIES.map((value) => (
              <option key={value} value={value}>
                {titleCase(value)}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Summary" htmlFor="edit-incident-summary" error={fieldErrors.summary}>
          <Textarea
            id="edit-incident-summary"
            value={summary}
            onChange={(event) => setSummary(event.target.value)}
          />
        </Field>
        <Field label="Root cause" htmlFor="edit-incident-root-cause" error={fieldErrors.root_cause}>
          <Textarea
            id="edit-incident-root-cause"
            value={rootCause}
            onChange={(event) => setRootCause(event.target.value)}
            placeholder="What caused the incident (recorded manually)"
          />
        </Field>
        <Field
          label="Resolution summary"
          htmlFor="edit-incident-resolution"
          error={fieldErrors.resolution_summary}
        >
          <Textarea
            id="edit-incident-resolution"
            value={resolutionSummary}
            onChange={(event) => setResolutionSummary(event.target.value)}
            placeholder="How it was fixed and what was verified"
          />
        </Field>
      </form>
    </Modal>
  );
}

export default function IncidentDetailPage() {
  const { id } = useParams<{ id: string }>();
  const incidentId = id ?? '';
  const incident = useResource(() => incidentsApi.get(incidentId), [incidentId], { refreshMs: 20000 });
  const data = incident.data;

  const [banner, setBanner] = useState<string | null>(null);
  const [actionError, setActionError] = useState<ApiError | null>(null);

  const [statusTarget, setStatusTarget] = useState<IncidentStatus | null>(null);
  const [statusMessage, setStatusMessage] = useState('');
  const [resolutionSummary, setResolutionSummary] = useState('');
  const [transitionBusy, setTransitionBusy] = useState(false);
  const [transitionError, setTransitionError] = useState<ApiError | null>(null);

  const [note, setNote] = useState('');
  const [noteBusy, setNoteBusy] = useState(false);

  const [editOpen, setEditOpen] = useState(false);

  const openTransition = (next: IncidentStatus) => {
    setStatusTarget(next);
    setStatusMessage('');
    setResolutionSummary(data?.resolution_summary ?? '');
    setTransitionError(null);
    setBanner(null);
    setActionError(null);
  };

  const handleTransition = async (event: FormEvent) => {
    event.preventDefault();
    if (!statusTarget) return;
    setTransitionBusy(true);
    setTransitionError(null);
    try {
      await incidentsApi.changeStatus(incidentId, {
        status: statusTarget,
        message: statusMessage.trim() || undefined,
        resolution_summary:
          statusTarget === 'resolved' || statusTarget === 'closed'
            ? resolutionSummary.trim() || undefined
            : undefined,
      });
      setBanner(`Status changed to ${titleCase(statusTarget)}.`);
      setStatusTarget(null);
      await incident.reload({ silent: true });
    } catch (caught) {
      setTransitionError(toApiError(caught));
    } finally {
      setTransitionBusy(false);
    }
  };

  const handleAddNote = async (event: FormEvent) => {
    event.preventDefault();
    if (!note.trim()) return;
    setNoteBusy(true);
    setActionError(null);
    setBanner(null);
    try {
      await incidentsApi.addNote(incidentId, note.trim());
      setNote('');
      setBanner('Note added to the incident history.');
      await incident.reload({ silent: true });
    } catch (caught) {
      setActionError(toApiError(caught));
    } finally {
      setNoteBusy(false);
    }
  };

  return (
    <div className="space-y-5">
      <div>
        <Link
          to="/incidents"
          className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-400 hover:text-slate-200"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          All incidents
        </Link>
      </div>

      {incident.error && (
        <ErrorNotice
          error={incident.error}
          title="Could not load incident"
          onRetry={() => void incident.reload()}
        />
      )}

      {incident.loading && !data && <LoadingState label="Loading incident…" />}

      {!incident.loading && !data && !incident.error && (
        <EmptyState title="Incident not found" description="It may have been removed or the link is wrong." />
      )}

      {data && (
        <>
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-xs text-accent-400">{data.reference}</span>
                <SeverityBadge severity={data.severity} />
                <StatusBadge kind="incident" status={data.status} />
                {data.investigation_status !== 'not_started' && (
                  <Badge tone="accent">Investigation {titleCase(data.investigation_status)}</Badge>
                )}
              </div>
              <h1 className="mt-2 text-xl font-semibold tracking-tight text-slate-50 sm:text-2xl">
                {data.title}
              </h1>
              <p className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-400">
                <span>Service: {data.service_name ?? 'None'}</span>
                <span>
                  Reported by {data.created_by_name ?? 'System'} · {formatDateTime(data.created_at)}
                </span>
                <span>Assigned to {data.assigned_to_name ?? 'Unassigned'}</span>
                <span>Updated {formatRelative(data.updated_at)}</span>
              </p>
            </div>
            <div className="flex items-center gap-2">
              <Button size="sm" onClick={() => setEditOpen(true)}>
                <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                Edit details
              </Button>
              <RefreshButton
                onClick={() => void incident.reload({ silent: true })}
                busy={incident.refreshing}
              />
            </div>
          </div>

          {banner && <Notice tone="success">{banner}</Notice>}
          {(actionError || incident.error) && <ErrorNotice error={actionError ?? incident.error} />}

          <Panel
            title="Lifecycle"
            description="Transitions follow the incident status rules; every step is recorded in the history."
          >
            {data.allowed_next_statuses.length === 0 ? (
              <p className="text-xs leading-relaxed text-slate-400">
                {data.status === 'closed'
                  ? 'This incident is closed. Its history is kept for reference.'
                  : 'No further status transitions are available.'}
              </p>
            ) : (
              <div className="flex flex-wrap items-center gap-2">
                {data.allowed_next_statuses.map((next) => (
                  <Button
                    key={next}
                    size="sm"
                    variant={next === 'resolved' ? 'primary' : 'secondary'}
                    onClick={() => openTransition(next)}
                  >
                    {TRANSITION_LABEL[next]}
                  </Button>
                ))}
              </div>
            )}
          </Panel>

          <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_320px]">
            <div className="space-y-4">
              <WorkflowPanel
                incidentId={incidentId}
                onChanged={() => void incident.reload({ silent: true })}
              />

              <IncidentIntelligencePanels
                incidentId={incidentId}
                closed={data.status === 'closed'}
                onChanged={() => void incident.reload({ silent: true })}
              />

              <RemediationPanel
                incidentId={incidentId}
                closed={data.status === 'closed'}
                onChanged={() => void incident.reload({ silent: true })}
              />

              <ExecutionWorkspace
                incidentId={incidentId}
                onChanged={() => void incident.reload({ silent: true })}
              />

              <Panel title="Details">
                <dl className="space-y-4 text-sm">
                  <div>
                    <dt className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                      Summary
                    </dt>
                    <dd className="mt-1 whitespace-pre-line leading-relaxed text-slate-200">
                      {data.summary || 'No summary provided.'}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                      Root cause
                    </dt>
                    <dd className="mt-1 whitespace-pre-line leading-relaxed text-slate-200">
                      {data.root_cause || <span className="text-slate-400">Not recorded yet.</span>}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                      Resolution summary
                    </dt>
                    <dd className="mt-1 whitespace-pre-line leading-relaxed text-slate-200">
                      {data.resolution_summary || <span className="text-slate-400">Not resolved yet.</span>}
                    </dd>
                  </div>
                </dl>
              </Panel>

              <Panel
                title="History"
                description={`${pluralize(data.events.length, 'event')} recorded`}
              >
                {data.events.length === 0 ? (
                  <p className="text-xs text-slate-400">No events recorded yet.</p>
                ) : (
                  <ol className="relative space-y-4 border-l border-ink-700 pl-5">
                    {data.events.map((event) => (
                      <li key={event.id} className="relative">
                        <span
                          className="absolute -left-[26px] top-1.5 h-3 w-3 rounded-full border-2 border-ink-900 bg-accent-400"
                          aria-hidden="true"
                        />
                        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
                          <Badge tone={eventTone(event.event_type)}>{titleCase(event.event_type)}</Badge>
                          <span className="text-slate-300">{event.actor_name}</span>
                          <span className="text-slate-400" title={formatDateTime(event.created_at)}>
                            {formatRelative(event.created_at)}
                          </span>
                          <span className="text-slate-400">· {formatDateTime(event.created_at)}</span>
                        </div>
                        {event.from_status && event.to_status && (
                          <p className="mt-1.5 flex flex-wrap items-center gap-1.5">
                            <StatusBadge kind="incident" status={event.from_status} />
                            <ArrowRight className="h-3 w-3 text-slate-400" aria-hidden="true" />
                            <StatusBadge kind="incident" status={event.to_status} />
                          </p>
                        )}
                        {event.message && (
                          <p className="mt-1 whitespace-pre-line text-sm leading-relaxed text-slate-300">
                            {event.message}
                          </p>
                        )}
                      </li>
                    ))}
                  </ol>
                )}

                <form onSubmit={handleAddNote} className="mt-5 space-y-2 border-t border-ink-700/70 pt-4">
                  <label htmlFor="incident-note" className="block text-xs font-medium text-slate-300">
                    Add a note
                  </label>
                  <Textarea
                    id="incident-note"
                    value={note}
                    onChange={(event) => setNote(event.target.value)}
                    placeholder="What did you check or find?"
                    maxLength={2000}
                  />
                  <div className="flex justify-end">
                    <Button
                      size="sm"
                      variant="primary"
                      type="submit"
                      loading={noteBusy}
                      disabled={!note.trim()}
                    >
                      Add note
                    </Button>
                  </div>
                </form>
              </Panel>
            </div>

            <aside aria-label="Incident record" className="space-y-4">
              <Panel title="Record">
                <dl className="grid grid-cols-2 gap-3 text-xs">
                  <div className="rounded-lg bg-ink-900/60 px-3 py-2">
                    <dt className="text-[11px] text-slate-400">Created</dt>
                    <dd className="mt-0.5 text-slate-200">{formatDateTime(data.created_at)}</dd>
                  </div>
                  <div className="rounded-lg bg-ink-900/60 px-3 py-2">
                    <dt className="text-[11px] text-slate-400">Updated</dt>
                    <dd className="mt-0.5 text-slate-200">{formatDateTime(data.updated_at)}</dd>
                  </div>
                  <div className="rounded-lg bg-ink-900/60 px-3 py-2">
                    <dt className="text-[11px] text-slate-400">Resolved</dt>
                    <dd className="mt-0.5 text-slate-200">{formatDateTime(data.resolved_at)}</dd>
                  </div>
                  <div className="rounded-lg bg-ink-900/60 px-3 py-2">
                    <dt className="text-[11px] text-slate-400">Closed</dt>
                    <dd className="mt-0.5 text-slate-200">{formatDateTime(data.closed_at)}</dd>
                  </div>
                </dl>
                <dl className="mt-3 space-y-2 text-xs">
                  <div>
                    <dt className="text-[11px] text-slate-400">Service</dt>
                    <dd className="mt-0.5 text-slate-200">{data.service_name ?? 'None'}</dd>
                  </div>
                  <div>
                    <dt className="text-[11px] text-slate-400">Source alert</dt>
                    <dd className="mt-0.5 text-slate-200">
                      {data.source_alert_title ? (
                        <span>
                          {data.source_alert_title}{' '}
                          <Link to="/alerts" className="text-accent-400 hover:text-accent-300">
                            (view alerts)
                          </Link>
                        </span>
                      ) : (
                        'Not linked to an alert'
                      )}
                    </dd>
                  </div>
                </dl>
              </Panel>
              <p className="px-1 text-[11px] leading-relaxed text-slate-400">
                Incident {data.reference} · created {formatDateTime(data.created_at)}. History is append-only.
              </p>
            </aside>
          </div>

          <Modal
            open={Boolean(statusTarget)}
            title={
              statusTarget
                ? `${TRANSITION_LABEL[statusTarget]} (${data.reference})`
                : 'Update status'
            }
            description="Every status change is written to the incident history with your name."
            onClose={() => !transitionBusy && setStatusTarget(null)}
            footer={
              <>
                <Button variant="ghost" onClick={() => setStatusTarget(null)} disabled={transitionBusy}>
                  Cancel
                </Button>
                <Button variant="primary" type="submit" form="transition-form" loading={transitionBusy}>
                  {statusTarget ? TRANSITION_LABEL[statusTarget] : 'Confirm'}
                </Button>
              </>
            }
          >
            <form id="transition-form" onSubmit={handleTransition} className="space-y-4" noValidate>
              {transitionError && <ErrorNotice error={transitionError} title="Could not change status" />}
              {(statusTarget === 'resolved' || statusTarget === 'closed') && (
                <Field
                  label="Resolution summary"
                  htmlFor="transition-resolution"
                  hint={
                    statusTarget === 'resolved'
                      ? 'Saved as the incident resolution summary.'
                      : 'Optional — the summary saved at resolution is kept unless you change it.'
                  }
                >
                  <Textarea
                    id="transition-resolution"
                    value={resolutionSummary}
                    onChange={(event) => setResolutionSummary(event.target.value)}
                    placeholder="How it was fixed and what was verified"
                  />
                </Field>
              )}
              <Field
                label="Timeline note (optional)"
                htmlFor="transition-message"
                hint="For example: investigating elevated latency on the payments database."
              >
                <Textarea
                  id="transition-message"
                  value={statusMessage}
                  onChange={(event) => setStatusMessage(event.target.value)}
                  placeholder="What changed?"
                />
              </Field>
            </form>
          </Modal>

          <EditIncidentModal
            key={`${data.id}-${data.updated_at}-${editOpen ? 'open' : 'closed'}`}
            incident={data}
            open={editOpen}
            onClose={() => setEditOpen(false)}
            onSaved={() => {
              setEditOpen(false);
              setBanner('Incident details saved.');
              void incident.reload({ silent: true });
            }}
          />
        </>
      )}
    </div>
  );
}
