import { useState } from 'react';

import { commandApi } from '../../api/endpoints';
import { decisionTone } from '../../lib/command';
import { formatDateTime } from '../../lib/format';
import { Badge, Button, EmptyState, Field, Input, Panel, Textarea } from '../ui';
import { ActionFeedback, useAction } from './shared';
import type { CommandPanelProps } from './shared';

export default function DecisionsPanel({ workspace, onChanged }: CommandPanelProps) {
  const { capabilities, decisions } = workspace;
  const { busy, error, notice, run, clear } = useAction();

  const [title, setTitle] = useState('');
  const [rationale, setRationale] = useState('');
  const [impact, setImpact] = useState('');
  const [participants, setParticipants] = useState('');
  const [decisionNotes, setDecisionNotes] = useState<Record<string, string>>({});

  const createDecision = () => {
    if (title.trim().length < 3 || !rationale.trim()) return;
    void run(
      'create',
      async () => {
        await commandApi.createDecision(workspace.incident.id, {
          title: title.trim(),
          rationale: rationale.trim(),
          impact: impact.trim(),
          participants: participants
            .split(',')
            .map((p) => p.trim())
            .filter(Boolean),
        });
        setTitle('');
        setRationale('');
        setImpact('');
        setParticipants('');
        await onChanged();
      },
      'Decision recorded',
    );
  };

  const setStatus = (id: string, status: 'accepted' | 'rejected', label: string) => {
    void run(
      `${status}-${id}`,
      async () => {
        await commandApi.updateDecisionStatus(id, status, decisionNotes[id]?.trim() ?? '');
        setDecisionNotes((prev) => ({ ...prev, [id]: '' }));
        await onChanged();
      },
      label,
    );
  };

  return (
    <div className="space-y-4">
      {capabilities.can_operate && (
        <Panel title="Record a decision" description="Capture what was decided, why, and who was involved.">
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Title" htmlFor="decision-title">
              <Input
                id="decision-title"
                value={title}
                maxLength={240}
                placeholder="e.g. Roll back release 4.2"
                onChange={(e) => setTitle(e.target.value)}
              />
            </Field>
            <Field label="Participants" htmlFor="decision-participants" hint="Comma-separated names">
              <Input
                id="decision-participants"
                value={participants}
                onChange={(e) => setParticipants(e.target.value)}
              />
            </Field>
          </div>
          <Field label="Rationale" htmlFor="decision-rationale" className="mt-3">
            <Textarea
              id="decision-rationale"
              rows={2}
              value={rationale}
              onChange={(e) => setRationale(e.target.value)}
            />
          </Field>
          <Field label="Impact" htmlFor="decision-impact" className="mt-3">
            <Textarea
              id="decision-impact"
              rows={2}
              value={impact}
              onChange={(e) => setImpact(e.target.value)}
            />
          </Field>
          <div className="mt-3 flex justify-end">
            <Button
              variant="primary"
              loading={busy === 'create'}
              disabled={busy !== null || title.trim().length < 3 || !rationale.trim()}
              onClick={createDecision}
            >
              Record decision
            </Button>
          </div>
        </Panel>
      )}

      <Panel title={`Decision log (${decisions.length})`}>
        <ActionFeedback error={error} notice={notice} onDismiss={clear} />
        {decisions.length === 0 ? (
          <EmptyState
            title="No decisions recorded"
            description="Decisions are proposed, then accepted or rejected, and can be superseded by later decisions."
          />
        ) : (
          <ul className="mt-2 space-y-3">
            {decisions.map((d) => (
              <li key={d.id} className="rounded-lg border border-ink-700/70 bg-ink-850/60 p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={decisionTone(d.status)}>{d.status}</Badge>
                  <span className="text-sm font-medium text-slate-100">{d.title}</span>
                  <span className="ml-auto text-[11px] text-slate-500">{formatDateTime(d.created_at)}</span>
                </div>
                <p className="mt-1 whitespace-pre-wrap break-words text-xs text-slate-300">{d.rationale}</p>
                {d.impact && <p className="mt-1 text-xs text-slate-400">Impact: {d.impact}</p>}
                {d.participants.length > 0 && (
                  <p className="mt-1 text-[11px] text-slate-400">Participants: {d.participants.join(', ')}</p>
                )}
                <p className="mt-1 text-[11px] text-slate-500">
                  {d.proposed_by_name ? `Proposed by ${d.proposed_by_name}` : 'Proposed'}
                  {d.decided_by_name
                    ? ` · ${d.status} by ${d.decided_by_name} ${formatDateTime(d.decided_at)}`
                    : ''}
                </p>

                {d.status === 'proposed' && capabilities.can_operate && (
                  <div className="mt-2 flex flex-wrap items-center gap-2">
                    <label htmlFor={`decision-note-${d.id}`} className="sr-only">
                      Decision note
                    </label>
                    <Input
                      id={`decision-note-${d.id}`}
                      className="flex-1"
                      placeholder="Optional note"
                      value={decisionNotes[d.id] ?? ''}
                      onChange={(e) => setDecisionNotes((prev) => ({ ...prev, [d.id]: e.target.value }))}
                    />
                    <Button
                      variant="primary"
                      size="sm"
                      loading={busy === `accepted-${d.id}`}
                      disabled={busy !== null}
                      onClick={() => setStatus(d.id, 'accepted', 'Decision accepted')}
                    >
                      Accept
                    </Button>
                    <Button
                      variant="danger"
                      size="sm"
                      loading={busy === `rejected-${d.id}`}
                      disabled={busy !== null}
                      onClick={() => setStatus(d.id, 'rejected', 'Decision rejected')}
                    >
                      Reject
                    </Button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </div>
  );
}
