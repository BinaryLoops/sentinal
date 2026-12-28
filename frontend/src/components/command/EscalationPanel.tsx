import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';

import { toApiError } from '../../api/client';
import type { ApiError } from '../../api/client';
import { commandApi } from '../../api/endpoints';
import type { EscalationPolicy, IncidentEscalation } from '../../api/types';
import { escalationTone, roleLabel } from '../../lib/command';
import { formatDateTime } from '../../lib/format';
import { Badge, Button, EmptyState, Field, Input, Panel, Select, Textarea } from '../ui';
import { ActionFeedback, useAction } from './shared';
import type { CommandPanelProps } from './shared';

export default function EscalationPanel({ workspace, onChanged }: CommandPanelProps) {
  const incidentId = workspace.incident.id;
  const { capabilities, escalations } = workspace;
  const { busy, error, notice, run, clear } = useAction();

  const [policies, setPolicies] = useState<EscalationPolicy[]>([]);
  const [policyError, setPolicyError] = useState<ApiError | null>(null);
  const [policyId, setPolicyId] = useState('');
  const [triggerReason, setTriggerReason] = useState('');
  const [notes, setNotes] = useState<Record<string, string>>({});

  const loadPolicies = useCallback(async () => {
    try {
      const rows = await commandApi.escalationPolicies();
      setPolicies(rows);
      setPolicyError(null);
      setPolicyId((current) => current || rows.find((p) => p.enabled)?.id || '');
    } catch (err) {
      setPolicyError(toApiError(err));
    }
  }, []);

  useEffect(() => {
    if (capabilities.can_manage_escalations) void loadPolicies();
  }, [capabilities.can_manage_escalations, loadPolicies]);

  const act = (esc: IncidentEscalation, action: 'acknowledge' | 'advance' | 'resolve' | 'cancel', label: string) => {
    const note = notes[esc.id]?.trim() ?? '';
    void run(
      `${action}-${esc.id}`,
      async () => {
        if (action === 'acknowledge') await commandApi.acknowledgeEscalation(incidentId, esc.id, note);
        if (action === 'advance') await commandApi.advanceEscalation(incidentId, esc.id, note);
        if (action === 'resolve') await commandApi.resolveEscalation(incidentId, esc.id, note);
        if (action === 'cancel') await commandApi.cancelEscalation(incidentId, esc.id, note);
        setNotes((prev) => ({ ...prev, [esc.id]: '' }));
        await onChanged();
      },
      label,
    );
  };

  return (
    <div className="space-y-4">
      {capabilities.can_manage_escalations && (
        <Panel
          title="Trigger an escalation"
          description="Start a manual escalation from an enabled policy, or evaluate every enabled policy against this incident."
          actions={
            <Link to="/command/settings" className="text-xs font-medium text-sky-300 hover:text-sky-200">
              Manage policies
            </Link>
          }
        >
          <ActionFeedback error={error} notice={notice} onDismiss={clear} />
          {policyError && (
            <p className="mb-2 text-xs text-rose-300">Could not load escalation policies: {policyError.message}</p>
          )}
          <div className="grid gap-3 sm:grid-cols-3">
            <Field label="Policy" htmlFor="trigger-policy">
              <Select id="trigger-policy" value={policyId} onChange={(e) => setPolicyId(e.target.value)}>
                <option value="">Select a policy…</option>
                {policies
                  .filter((p) => p.enabled)
                  .map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
              </Select>
            </Field>
            <Field label="Reason" htmlFor="trigger-reason" className="sm:col-span-2">
              <Input
                id="trigger-reason"
                value={triggerReason}
                placeholder="Why this escalation is being triggered"
                onChange={(e) => setTriggerReason(e.target.value)}
              />
            </Field>
          </div>
          <div className="mt-3 flex flex-wrap justify-end gap-2">
            <Button
              variant="secondary"
              loading={busy === 'evaluate'}
              disabled={busy !== null}
              onClick={() =>
                void run(
                  'evaluate',
                  async () => {
                    const result = await commandApi.evaluateEscalations(incidentId);
                    await onChanged();
                    const count = Array.isArray(result.triggered)
                      ? result.triggered.length
                      : Array.isArray(result.escalations)
                        ? result.escalations.length
                        : 0;
                    if (count === 0) {
                      setNotes((prev) => ({ ...prev, __eval: 'No enabled policy matched this incident.' }));
                    }
                  },
                  'Policies evaluated against this incident',
                )
              }
            >
              Evaluate policies
            </Button>
            <Button
              variant="primary"
              loading={busy === 'trigger'}
              disabled={busy !== null || !policyId}
              onClick={() =>
                void run(
                  'trigger',
                  async () => {
                    await commandApi.triggerEscalation(incidentId, {
                      policy_id: policyId,
                      reason: triggerReason.trim(),
                    });
                    setTriggerReason('');
                    await onChanged();
                  },
                  'Escalation triggered',
                )
              }
            >
              Trigger escalation
            </Button>
          </div>
          {notes.__eval && <p className="mt-2 text-xs text-slate-400">{notes.__eval}</p>}
        </Panel>
      )}

      <Panel title={`Escalation history (${escalations.length})`}>
        <ActionFeedback error={error} notice={notice} onDismiss={clear} />
        {escalations.length === 0 ? (
          <EmptyState
            title="No escalations recorded"
            description="Manual triggers and automatic policy matches for this incident appear here with their level-by-level history."
          />
        ) : (
          <ul className="mt-2 space-y-3">
            {escalations.map((esc) => {
              const active = esc.status === 'open' || esc.status === 'acknowledged';
              const overdue = esc.next_due_at ? new Date(esc.next_due_at).getTime() < Date.now() && active : false;
              return (
                <li key={esc.id} className="rounded-lg border border-ink-700/70 bg-ink-850/60 p-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge tone={escalationTone(esc.status)}>{esc.status}</Badge>
                    {overdue && <Badge tone="danger">overdue</Badge>}
                    <span className="text-sm font-medium text-slate-100">
                      {esc.policy_name ?? `Manual · ${esc.trigger_type}`}
                    </span>
                    <span className="text-[11px] text-slate-400">
                      level {esc.current_level} · started {formatDateTime(esc.started_at)}
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-slate-400">
                    Trigger: {esc.trigger_type}
                    {esc.trigger_reason ? ` — ${esc.trigger_reason}` : ''}
                    {esc.triggered_by_name ? ` · by ${esc.triggered_by_name}` : ''}
                    {esc.next_due_at && active ? ` · next due ${formatDateTime(esc.next_due_at)}` : ''}
                  </p>
                  {esc.acknowledged_at && (
                    <p className="mt-0.5 text-[11px] text-emerald-300">
                      Acknowledged {formatDateTime(esc.acknowledged_at)}
                      {esc.acknowledged_by_name ? ` by ${esc.acknowledged_by_name}` : ''}
                    </p>
                  )}
                  {esc.resolved_at && (
                    <p className="mt-0.5 text-[11px] text-emerald-300">
                      Resolved {formatDateTime(esc.resolved_at)}
                      {esc.resolved_by_name ? ` by ${esc.resolved_by_name}` : ''}
                      {esc.resolve_reason ? ` · ${esc.resolve_reason}` : ''}
                    </p>
                  )}
                  {esc.exhausted_at && (
                    <p className="mt-0.5 text-[11px] text-amber-300">
                      All levels exhausted {formatDateTime(esc.exhausted_at)}
                    </p>
                  )}

                  {esc.levels.length > 0 && (
                    <ol className="mt-2 space-y-1.5 border-l-2 border-ink-700 pl-3">
                      {esc.levels.map((level) => (
                        <li key={`${esc.id}-${level.level}`} className="text-xs">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-mono text-[11px] text-slate-500">L{level.level}</span>
                            <Badge tone={level.status === 'acknowledged' ? 'success' : level.status === 'timed_out' ? 'danger' : level.status === 'notified' ? 'warning' : 'neutral'}>
                              {level.status ?? 'pending'}
                            </Badge>
                            <span className="text-slate-200">
                              {level.target_user_name ?? (level.target_role ? roleLabel(level.target_role) : 'Unassigned')}
                            </span>
                            <span className="text-[11px] text-slate-400">
                              via {level.channel}
                              {level.timeout_minutes ? ` · ${level.timeout_minutes}m timeout` : ''}
                            </span>
                          </div>
                          <p className="mt-0.5 text-[11px] text-slate-500">
                            {level.notified_at ? `Notified ${formatDateTime(level.notified_at)}` : 'Not yet notified'}
                            {level.acknowledged_at
                              ? ` · acknowledged ${formatDateTime(level.acknowledged_at)}${level.acknowledged_by_name ? ` by ${level.acknowledged_by_name}` : ''}`
                              : ''}
                            {level.due_at ? ` · due ${formatDateTime(level.due_at)}` : ''}
                            {level.note ? ` · ${level.note}` : ''}
                          </p>
                        </li>
                      ))}
                    </ol>
                  )}

                  {active && capabilities.can_operate && (
                    <div className="mt-3 space-y-2">
                      <label htmlFor={`escalation-note-${esc.id}`} className="sr-only">
                        Note or reason
                      </label>
                      <Textarea
                        id={`escalation-note-${esc.id}`}
                        rows={2}
                        placeholder="Note or reason (used for acknowledge, advance, resolve or cancel)"
                        value={notes[esc.id] ?? ''}
                        onChange={(e) => setNotes((prev) => ({ ...prev, [esc.id]: e.target.value }))}
                      />
                      <div className="flex flex-wrap gap-2">
                        {esc.status === 'open' && (
                          <Button
                            variant="primary"
                            size="sm"
                            loading={busy === `acknowledge-${esc.id}`}
                            disabled={busy !== null}
                            onClick={() => act(esc, 'acknowledge', 'Escalation acknowledged')}
                          >
                            Acknowledge
                          </Button>
                        )}
                        {(esc.status === 'open' || esc.status === 'acknowledged') && (
                          <Button
                            variant="secondary"
                            size="sm"
                            loading={busy === `advance-${esc.id}`}
                            disabled={busy !== null}
                            onClick={() => act(esc, 'advance', 'Escalation advanced to the next level')}
                          >
                            Advance level
                          </Button>
                        )}
                        <Button
                          variant="secondary"
                          size="sm"
                          loading={busy === `resolve-${esc.id}`}
                          disabled={busy !== null}
                          onClick={() => act(esc, 'resolve', 'Escalation resolved')}
                        >
                          Resolve
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          loading={busy === `cancel-${esc.id}`}
                          disabled={busy !== null}
                          onClick={() => act(esc, 'cancel', 'Escalation cancelled')}
                        >
                          Cancel
                        </Button>
                      </div>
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
