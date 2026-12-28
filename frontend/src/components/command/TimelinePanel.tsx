import { useCallback, useEffect, useMemo, useState } from 'react';
import { Download, Pin, PinOff, Plus } from 'lucide-react';

import { toApiError } from '../../api/client';
import type { ApiError } from '../../api/client';
import { commandApi } from '../../api/endpoints';
import type { TimelineEvent, TimelineListResponse, TimelineVisibility } from '../../api/types';
import { eventTypeLabel, MANUAL_TIMELINE_TYPES, TIMELINE_FILTER_TYPES, visibilityLabel, VISIBILITIES } from '../../lib/command';
import { formatDateTime } from '../../lib/format';
import { Badge, Button, EmptyState, ErrorNotice, Field, Input, LoadingState, Panel, Select, Textarea } from '../ui';
import { ActionFeedback, useAction } from './shared';
import type { CommandPanelProps } from './shared';

const PAGE_SIZE = 25;

export default function TimelinePanel({ workspace, onChanged }: CommandPanelProps) {
  const incidentId = workspace.incident.id;
  const { capabilities } = workspace;
  const { busy, error, notice, run, clear } = useAction();

  const [eventType, setEventType] = useState('');
  const [visibility, setVisibility] = useState('');
  const [pinnedOnly, setPinnedOnly] = useState(false);
  const [order, setOrder] = useState<'desc' | 'asc'>('desc');

  const [list, setList] = useState<TimelineListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<ApiError | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);

  const [entryType, setEntryType] = useState('note');
  const [entryVisibility, setEntryVisibility] = useState('responders');
  const [entryTitle, setEntryTitle] = useState('');
  const [entryBody, setEntryBody] = useState('');

  const [editingId, setEditingId] = useState<string | null>(null);
  const [editTitle, setEditTitle] = useState('');
  const [editBody, setEditBody] = useState('');

  const timelineSignature = `${workspace.timeline.length}:${workspace.timeline[0]?.id ?? ''}`;

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const result = await commandApi.timeline(incidentId, {
        event_type: eventType || undefined,
        visibility: visibility || undefined,
        pinned: pinnedOnly ? true : undefined,
        order,
        limit: PAGE_SIZE,
      });
      setList(result);
    } catch (err) {
      setLoadError(toApiError(err));
    } finally {
      setLoading(false);
    }
  }, [incidentId, eventType, visibility, pinnedOnly, order]);

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [load, timelineSignature]);

  const loadMore = async () => {
    if (!list?.next_cursor) return;
    setLoadingMore(true);
    try {
      const next = await commandApi.timeline(incidentId, {
        event_type: eventType || undefined,
        visibility: visibility || undefined,
        pinned: pinnedOnly ? true : undefined,
        order,
        limit: PAGE_SIZE,
        cursor: list.next_cursor,
      });
      setList({ ...next, items: [...list.items, ...next.items] });
    } catch (err) {
      setLoadError(toApiError(err));
    } finally {
      setLoadingMore(false);
    }
  };

  const items = useMemo(() => list?.items ?? [], [list]);

  const createEntry = () => {
    if (!entryTitle.trim() && !entryBody.trim()) return;
    void run(
      'create',
      async () => {
        await commandApi.createTimelineEntry(incidentId, {
          event_type: entryType,
          title: entryTitle.trim(),
          body: entryBody.trim(),
          visibility: entryVisibility as TimelineVisibility,
        });
        setEntryTitle('');
        setEntryBody('');
        await onChanged();
        await load();
      },
      'Timeline entry added',
    );
  };

  const togglePin = (event: TimelineEvent) => {
    void run(
      `pin-${event.id}`,
      async () => {
        await commandApi.pinTimelineEntry(incidentId, event.id, !event.pinned);
        await onChanged();
        await load();
      },
      event.pinned ? 'Entry unpinned' : 'Entry pinned',
    );
  };

  const saveCorrection = (event: TimelineEvent) => {
    if (!editBody.trim()) return;
    void run(
      `correct-${event.id}`,
      async () => {
        await commandApi.correctTimelineEntry(incidentId, event.id, {
          title: editTitle.trim(),
          body: editBody.trim(),
          visibility: event.visibility,
        });
        setEditingId(null);
        await onChanged();
        await load();
      },
      'Correction recorded on the timeline',
    );
  };

  const exportMarkdown = () => {
    void run('export', async () => {
      const result = await commandApi.exportTimeline(incidentId, { format: 'markdown', audience: 'internal' });
      const blob = new Blob([result.markdown ?? ''], { type: 'text/markdown;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `${workspace.incident.reference.toLowerCase()}-timeline.md`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
      setList(null);
      await load();
    }, 'Timeline exported');
  };

  return (
    <div className="space-y-4">
      {capabilities.can_operate && (
        <Panel title="Record a timeline entry" description="Append an immutable, timestamped note to the incident timeline.">
          <div className="grid gap-3 sm:grid-cols-3">
            <Field label="Type" htmlFor="timeline-type">
              <Select id="timeline-type" value={entryType} onChange={(e) => setEntryType(e.target.value)}>
                {MANUAL_TIMELINE_TYPES.map((t) => (
                  <option key={t} value={t}>
                    {eventTypeLabel(t)}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Visibility" htmlFor="timeline-visibility">
              <Select
                id="timeline-visibility"
                value={entryVisibility}
                onChange={(e) => setEntryVisibility(e.target.value)}
              >
                {VISIBILITIES.map((v) => (
                  <option key={v} value={v}>
                    {visibilityLabel(v)}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Title" htmlFor="timeline-title">
              <Input
                id="timeline-title"
                value={entryTitle}
                maxLength={240}
                placeholder="Short headline"
                onChange={(e) => setEntryTitle(e.target.value)}
              />
            </Field>
          </div>
          <Field label="Details" htmlFor="timeline-body" className="mt-3">
            <Textarea
              id="timeline-body"
              rows={3}
              maxLength={20000}
              placeholder="What happened, decided or observed?"
              value={entryBody}
              onChange={(e) => setEntryBody(e.target.value)}
            />
          </Field>
          <div className="mt-3 flex justify-end">
            <Button
              variant="primary"
              loading={busy === 'create'}
              disabled={busy !== null || (!entryTitle.trim() && !entryBody.trim())}
              onClick={createEntry}
            >
              <Plus className="h-4 w-4" aria-hidden="true" />
              Add timeline entry
            </Button>
          </div>
        </Panel>
      )}

      <Panel
        title="Chronological timeline"
        description="Append-only record of incident events. Corrections are appended, never overwritten."
        actions={
          <Button variant="secondary" size="sm" loading={busy === 'export'} onClick={exportMarkdown}>
            <Download className="h-3.5 w-3.5" aria-hidden="true" />
            Export markdown
          </Button>
        }
      >
        <ActionFeedback error={error} notice={notice} onDismiss={clear} />
        <div className="mb-3 mt-3 grid gap-2 sm:grid-cols-4">
          <div>
            <label htmlFor="filter-event-type" className="sr-only">
              Event type
            </label>
            <Select id="filter-event-type" value={eventType} onChange={(e) => setEventType(e.target.value)}>
              <option value="">All event types</option>
              {TIMELINE_FILTER_TYPES.map((t) => (
                <option key={t} value={t}>
                  {eventTypeLabel(t)}
                </option>
              ))}
            </Select>
          </div>
          <div>
            <label htmlFor="filter-visibility" className="sr-only">
              Visibility
            </label>
            <Select id="filter-visibility" value={visibility} onChange={(e) => setVisibility(e.target.value)}>
              <option value="">All visibilities</option>
              {VISIBILITIES.map((v) => (
                <option key={v} value={v}>
                  {visibilityLabel(v)}
                </option>
              ))}
            </Select>
          </div>
          <div>
            <label htmlFor="filter-order" className="sr-only">
              Order
            </label>
            <Select id="filter-order" value={order} onChange={(e) => setOrder(e.target.value as 'desc' | 'asc')}>
              <option value="desc">Newest first</option>
              <option value="asc">Chronological (oldest first)</option>
            </Select>
          </div>
          <label className="inline-flex items-center gap-2 text-xs text-slate-300">
            <input
              type="checkbox"
              className="h-4 w-4 rounded border-ink-600 bg-ink-900"
              checked={pinnedOnly}
              onChange={(e) => setPinnedOnly(e.target.checked)}
            />
            Pinned only
          </label>
        </div>

        {loading && !list ? (
          <LoadingState label="Loading timeline…" />
        ) : loadError && !list ? (
          <ErrorNotice error={loadError} title="Could not load the incident timeline" onRetry={() => void load()} />
        ) : items.length === 0 ? (
          <EmptyState
            title="No timeline entries match"
            description="Adjust the filters or add the first entry for this incident."
          />
        ) : (
          <>
            {loadError && <p className="mb-2 text-xs text-rose-300">{loadError.message}</p>}
            <ol className="space-y-0">
              {items.map((event) => (
                <li key={event.id} className="relative border-l border-ink-700 pl-4 pb-4 last:pb-0">
                  <span
                    className="absolute -left-1.5 top-1.5 h-3 w-3 rounded-full border-2 border-ink-950 bg-sky-400"
                    aria-hidden="true"
                  />
                  <div className="rounded-lg border border-ink-700/70 bg-ink-850/60 px-3 py-2.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-[11px] font-mono text-slate-500">#{event.seq}</span>
                      <Badge tone="neutral">{eventTypeLabel(event.event_type)}</Badge>
                      <Badge tone={event.visibility === 'public' ? 'info' : 'neutral'}>
                        {visibilityLabel(event.visibility)}
                      </Badge>
                      {event.pinned && (
                        <Badge tone="accent">
                          <Pin className="mr-1 h-3 w-3" aria-hidden="true" />
                          Pinned
                        </Badge>
                      )}
                      {event.source !== 'human' && <Badge tone="info">{event.source}</Badge>}
                      <span className="ml-auto text-[11px] text-slate-400">{formatDateTime(event.created_at)}</span>
                    </div>
                    {event.title && <p className="mt-1.5 text-sm font-medium text-slate-100">{event.title}</p>}
                    {event.body && (
                      <p className="mt-1 whitespace-pre-wrap break-words text-xs text-slate-300">{event.body}</p>
                    )}
                    <p className="mt-1.5 text-[11px] text-slate-500">
                      {event.actor_name ?? 'System'}
                      {event.pinned_by_name ? ` · pinned by ${event.pinned_by_name}` : ''}
                    </p>

                    {editingId === event.id ? (
                      <div className="mt-2 space-y-2 rounded-lg border border-ink-700 p-2">
                        <Field label="Corrected title" htmlFor={`correct-title-${event.id}`}>
                          <Input
                            id={`correct-title-${event.id}`}
                            value={editTitle}
                            maxLength={240}
                            onChange={(e) => setEditTitle(e.target.value)}
                          />
                        </Field>
                        <Field label="Correction" htmlFor={`correct-body-${event.id}`}>
                          <Textarea
                            id={`correct-body-${event.id}`}
                            rows={2}
                            value={editBody}
                            onChange={(e) => setEditBody(e.target.value)}
                          />
                        </Field>
                        <div className="flex justify-end gap-2">
                          <Button variant="ghost" size="sm" onClick={() => setEditingId(null)}>
                            Cancel
                          </Button>
                          <Button
                            variant="primary"
                            size="sm"
                            loading={busy === `correct-${event.id}`}
                            disabled={!editBody.trim() || busy !== null}
                            onClick={() => saveCorrection(event)}
                          >
                            Save correction
                          </Button>
                        </div>
                      </div>
                    ) : (
                      capabilities.can_operate && (
                        <div className="mt-2 flex flex-wrap gap-2">
                          <Button
                            variant="ghost"
                            size="sm"
                            loading={busy === `pin-${event.id}`}
                            disabled={busy !== null}
                            onClick={() => togglePin(event)}
                          >
                            {event.pinned ? (
                              <PinOff className="h-3.5 w-3.5" aria-hidden="true" />
                            ) : (
                              <Pin className="h-3.5 w-3.5" aria-hidden="true" />
                            )}
                            {event.pinned ? 'Unpin' : 'Pin'}
                          </Button>
                          {event.source === 'human' && (
                            <Button
                              variant="ghost"
                              size="sm"
                              onClick={() => {
                                setEditingId(event.id);
                                setEditTitle(event.title);
                                setEditBody('');
                              }}
                            >
                              Add correction
                            </Button>
                          )}
                        </div>
                      )
                    )}
                  </div>
                </li>
              ))}
            </ol>
            {list?.has_more && (
              <div className="mt-3 flex justify-center">
                <Button variant="secondary" size="sm" loading={loadingMore} onClick={() => void loadMore()}>
                  Load older entries
                </Button>
              </div>
            )}
          </>
        )}
      </Panel>
    </div>
  );
}
