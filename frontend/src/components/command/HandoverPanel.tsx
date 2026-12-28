import { useState } from 'react';

import { commandApi } from '../../api/endpoints';
import { handoverTone } from '../../lib/command';
import { formatDateTime } from '../../lib/format';
import { Badge, Button, EmptyState, Field, Input, Panel, Select, Textarea } from '../ui';
import { ActionFeedback, isUuid, knownUsers, useAction } from './shared';
import type { CommandPanelProps } from './shared';

function toLines(value: string): string[] {
  return value
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);
}

export default function HandoverPanel({ workspace, user, onChanged }: CommandPanelProps) {
  const { capabilities, handovers } = workspace;
  const { busy, error, notice, run, clear } = useAction();
  const users = knownUsers(workspace, user);

  const [toUser, setToUser] = useState('');
  const [shiftSummary, setShiftSummary] = useState('');
  const [currentStatus, setCurrentStatus] = useState('');
  const [outstanding, setOutstanding] = useState('');
  const [nextActions, setNextActions] = useState('');
  const [risks, setRisks] = useState('');
  const [notes, setNotes] = useState('');
  const [rejectReasons, setRejectReasons] = useState<Record<string, string>>({});

  const createHandover = () => {
    if (!isUuid(toUser) || shiftSummary.trim().length < 3) return;
    void run(
      'create',
      async () => {
        await commandApi.createHandover(workspace.incident.id, {
          to_user_id: toUser,
          shift_summary: shiftSummary.trim(),
          current_status: currentStatus.trim() || null,
          outstanding_items: toLines(outstanding),
          next_actions: toLines(nextActions),
          risks: toLines(risks),
          notes: notes.trim() || null,
        });
        setShiftSummary('');
        setCurrentStatus('');
        setOutstanding('');
        setNextActions('');
        setRisks('');
        setNotes('');
        await onChanged();
      },
      'Handover sent for acceptance',
    );
  };

  return (
    <div className="space-y-4">
      <Panel
        title="Create a shift handover"
        description="The server snapshots current incident state — pending approvals, remediation, postmortem — with the handover."
      >
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Incoming responder" htmlFor="handover-to">
            <Select id="handover-to" value={toUser} onChange={(e) => setToUser(e.target.value)}>
              <option value="">Select a responder…</option>
              {users
                .filter((u) => u.id !== user.id)
                .map((u) => (
                  <option key={u.id} value={u.id}>
                    {u.name}
                  </option>
                ))}
            </Select>
          </Field>
          <Field label="Or enter a user ID (UUID)" htmlFor="handover-uuid">
            <Input
              id="handover-uuid"
              placeholder="Responder UUID"
              value={isUuid(toUser) && !users.some((u) => u.id === toUser) ? toUser : ''}
              onChange={(e) => setToUser(e.target.value.trim())}
            />
          </Field>
        </div>
        <Field label="Shift summary" htmlFor="handover-summary" className="mt-3">
          <Textarea
            id="handover-summary"
            rows={2}
            value={shiftSummary}
            placeholder="What happened this shift and where things stand"
            onChange={(e) => setShiftSummary(e.target.value)}
          />
        </Field>
        <Field label="Current status" htmlFor="handover-status" className="mt-3">
          <Input id="handover-status" value={currentStatus} onChange={(e) => setCurrentStatus(e.target.value)} />
        </Field>
        <div className="mt-3 grid gap-3 sm:grid-cols-3">
          <Field label="Outstanding items" htmlFor="handover-outstanding" hint="One per line">
            <Textarea
              id="handover-outstanding"
              rows={3}
              value={outstanding}
              onChange={(e) => setOutstanding(e.target.value)}
            />
          </Field>
          <Field label="Next actions" htmlFor="handover-next" hint="One per line">
            <Textarea id="handover-next" rows={3} value={nextActions} onChange={(e) => setNextActions(e.target.value)} />
          </Field>
          <Field label="Risks" htmlFor="handover-risks" hint="One per line">
            <Textarea id="handover-risks" rows={3} value={risks} onChange={(e) => setRisks(e.target.value)} />
          </Field>
        </div>
        <Field label="Notes" htmlFor="handover-notes" className="mt-3">
          <Textarea id="handover-notes" rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} />
        </Field>
        <div className="mt-3 flex justify-end">
          <Button
            variant="primary"
            loading={busy === 'create'}
            disabled={busy !== null || !isUuid(toUser) || shiftSummary.trim().length < 3}
            onClick={createHandover}
          >
            Send handover
          </Button>
        </div>
      </Panel>

      <Panel title={`Handovers (${handovers.length})`}>
        <ActionFeedback error={error} notice={notice} onDismiss={clear} />
        {handovers.length === 0 ? (
          <EmptyState
            title="No handovers recorded"
            description="Shift handovers capture state, outstanding work and risks when responsibility moves to another responder."
          />
        ) : (
          <ul className="mt-2 space-y-3">
            {handovers.map((h) => {
              const isRecipient = h.to_user_id === user.id;
              const isSender = h.from_user_id === user.id;
              return (
                <li key={h.id} className="rounded-lg border border-ink-700/70 bg-ink-850/60 p-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge tone={handoverTone(h.status)}>{h.status}</Badge>
                    <span className="text-sm font-medium text-slate-100">
                      {h.from_user_name ?? 'Previous owner'} → {h.to_user_name}
                    </span>
                    <span className="ml-auto text-[11px] text-slate-500">{formatDateTime(h.created_at)}</span>
                  </div>
                  <p className="mt-1.5 whitespace-pre-wrap break-words text-xs text-slate-200">{h.shift_summary}</p>
                  {h.current_status && <p className="mt-1 text-xs text-slate-400">Status: {h.current_status}</p>}
                  {h.outstanding_items && h.outstanding_items.length > 0 && (
                    <p className="mt-1 text-[11px] text-slate-400">
                      Outstanding: {h.outstanding_items.join('; ')}
                    </p>
                  )}
                  {h.next_actions && h.next_actions.length > 0 && (
                    <p className="mt-0.5 text-[11px] text-slate-400">Next: {h.next_actions.join('; ')}</p>
                  )}
                  {h.risks && h.risks.length > 0 && (
                    <p className="mt-0.5 text-[11px] text-amber-300">Risks: {h.risks.join('; ')}</p>
                  )}
                  {h.notes && <p className="mt-0.5 text-[11px] text-slate-400">Notes: {h.notes}</p>}
                  <p className="mt-1 text-[11px] text-slate-500">
                    Snapshot: {Array.isArray(h.pending_approvals) ? h.pending_approvals.length : 0} pending approvals ·{' '}
                    {Array.isArray(h.active_remediation) ? h.active_remediation.length : 0} active remediation items
                    {h.responded_at ? ` · responded ${formatDateTime(h.responded_at)}` : ''}
                    {h.rejection_reason ? ` · rejected: ${h.rejection_reason}` : ''}
                  </p>

                  {h.status === 'pending' && (
                    <div className="mt-2 space-y-2">
                      {(isRecipient || capabilities.can_operate) && (
                        <div className="flex flex-wrap items-center gap-2">
                          <label htmlFor={`handover-reject-${h.id}`} className="sr-only">
                            Rejection reason
                          </label>
                          <Input
                            id={`handover-reject-${h.id}`}
                            className="flex-1"
                            placeholder="Reason if rejecting"
                            value={rejectReasons[h.id] ?? ''}
                            onChange={(e) => setRejectReasons((prev) => ({ ...prev, [h.id]: e.target.value }))}
                          />
                          {isRecipient && (
                            <Button
                              variant="primary"
                              size="sm"
                              loading={busy === `accept-${h.id}`}
                              disabled={busy !== null}
                              onClick={() =>
                                void run(
                                  `accept-${h.id}`,
                                  async () => {
                                    await commandApi.acceptHandover(h.id);
                                    await onChanged();
                                  },
                                  'Handover accepted — you now own this incident',
                                )
                              }
                            >
                              Accept handover
                            </Button>
                          )}
                          <Button
                            variant="danger"
                            size="sm"
                            loading={busy === `reject-${h.id}`}
                            disabled={busy !== null || !(rejectReasons[h.id] ?? '').trim()}
                            onClick={() =>
                              void run(
                                `reject-${h.id}`,
                                async () => {
                                  await commandApi.rejectHandover(h.id, (rejectReasons[h.id] ?? '').trim());
                                  await onChanged();
                                },
                                'Handover rejected',
                              )
                            }
                          >
                            Reject
                          </Button>
                          {(isSender || capabilities.is_commander) && (
                            <Button
                              variant="ghost"
                              size="sm"
                              loading={busy === `cancel-${h.id}`}
                              disabled={busy !== null}
                              onClick={() =>
                                void run(
                                  `cancel-${h.id}`,
                                  async () => {
                                    await commandApi.cancelHandover(h.id);
                                    await onChanged();
                                  },
                                  'Handover cancelled',
                                )
                              }
                            >
                              Cancel
                            </Button>
                          )}
                        </div>
                      )}
                      {!isRecipient && (
                        <p className="text-[11px] text-slate-400">
                          Waiting for {h.to_user_name} to accept.
                        </p>
                      )}
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </Panel>
    </div>
  );
}
