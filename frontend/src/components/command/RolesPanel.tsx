import { useState } from 'react';

import { commandApi } from '../../api/endpoints';
import type { CommandRole } from '../../api/types';
import { COMMAND_ROLES, CRITICAL_ROLES, roleLabel } from '../../lib/command';
import { formatDateTime, formatPercent } from '../../lib/format';
import { Badge, Button, EmptyState, Field, Input, Panel, Select, Textarea } from '../ui';
import { ActionFeedback, isUuid, knownUsers, useAction } from './shared';
import type { CommandPanelProps } from './shared';

type AssigneeMode = 'me' | 'known' | 'other';

function AssigneePicker({
  idPrefix,
  workspace,
  user,
  value,
  onChange,
}: {
  idPrefix: string;
  workspace: CommandPanelProps['workspace'];
  user: CommandPanelProps['user'];
  value: { mode: AssigneeMode; userId: string };
  onChange: (next: { mode: AssigneeMode; userId: string }) => void;
}) {
  const users = knownUsers(workspace, user);
  return (
    <div className="grid gap-2 sm:grid-cols-2">
      <div>
        <label htmlFor={`${idPrefix}-mode`} className="sr-only">
          Assignee
        </label>
        <Select
          id={`${idPrefix}-mode`}
          value={value.mode}
          onChange={(e) => {
            const mode = e.target.value as AssigneeMode;
            if (mode === 'me') onChange({ mode, userId: user.id });
            else if (mode === 'known') onChange({ mode, userId: users.find((u) => u.id !== user.id)?.id ?? '' });
            else onChange({ mode, userId: '' });
          }}
        >
          <option value="me">Assign to me ({user.full_name})</option>
          <option value="known">Assign to another responder</option>
          <option value="other">Enter a user ID (UUID)</option>
        </Select>
      </div>
      {value.mode === 'known' && (
        <div>
          <label htmlFor={`${idPrefix}-user`} className="sr-only">
            Responder
          </label>
          <Select
            id={`${idPrefix}-user`}
            value={value.userId}
            onChange={(e) => onChange({ mode: 'known', userId: e.target.value })}
          >
            <option value="">Select a responder…</option>
            {users
              .filter((u) => u.id !== user.id)
              .map((u) => (
                <option key={u.id} value={u.id}>
                  {u.name}
                </option>
              ))}
          </Select>
        </div>
      )}
      {value.mode === 'other' && (
        <div>
          <label htmlFor={`${idPrefix}-uuid`} className="sr-only">
            User ID
          </label>
          <Input
            id={`${idPrefix}-uuid`}
            placeholder="User ID (UUID)"
            value={value.userId}
            onChange={(e) => onChange({ mode: 'other', userId: e.target.value.trim() })}
          />
        </div>
      )}
    </div>
  );
}

export default function RolesPanel({ workspace, user, onChanged }: CommandPanelProps) {
  const { capabilities, roles } = workspace;
  const { busy, error, notice, run, clear } = useAction();

  const [role, setRole] = useState<CommandRole>('incident_commander');
  const [assignee, setAssignee] = useState<{ mode: AssigneeMode; userId: string }>({
    mode: 'me',
    userId: user.id,
  });
  const [scope, setScope] = useState('');
  const [notes, setNotes] = useState('');
  const [reason, setReason] = useState('');

  const [transferTarget, setTransferTarget] = useState<{ mode: AssigneeMode; userId: string }>({
    mode: 'me',
    userId: user.id,
  });
  const [transferReason, setTransferReason] = useState('');
  const [releaseReasons, setReleaseReasons] = useState<Record<string, string>>({});
  const [takeoverReason, setTakeoverReason] = useState('');

  const canManage = capabilities.is_commander || capabilities.is_deputy || !roles.active.length;
  const canTransfer = capabilities.is_commander;
  const isDeputy = capabilities.is_deputy && !capabilities.is_commander;

  const submitAssign = () => {
    if (!isUuid(assignee.userId)) {
      void run('assign-fail', async () => {
        throw new Error('Choose a responder or enter a valid user UUID.');
      });
      return;
    }
    void run(
      'assign',
      async () => {
        await commandApi.assignRole(workspace.incident.id, {
          role,
          user_id: assignee.userId,
          scope: scope.trim(),
          notes: notes.trim() || undefined,
          reason: reason.trim() || undefined,
        });
        await onChanged();
        setScope('');
        setNotes('');
        setReason('');
      },
      `${roleLabel(role)} assigned`,
    );
  };

  return (
    <div className="space-y-4">
      <Panel
        title="Command coverage"
        description="Critical command roles should be filled during an active incident."
        actions={
          <Badge tone={roles.missing_roles.length === 0 ? 'success' : 'warning'}>
            {formatPercent(roles.filled_roles.length, CRITICAL_ROLES.length)} of critical roles filled
          </Badge>
        }
      >
        <div className="flex flex-wrap gap-1.5">
          {COMMAND_ROLES.map((r) => {
            const filled = roles.filled_roles.includes(r);
            const critical = CRITICAL_ROLES.includes(r);
            return (
              <Badge
                key={r}
                tone={filled ? 'success' : critical ? 'warning' : 'neutral'}
              >
                {roleLabel(r)}
                {filled ? ' · filled' : critical ? ' · missing' : ' · optional'}
              </Badge>
            );
          })}
        </div>
      </Panel>

      <Panel title="Active assignments">
        <ActionFeedback error={error} notice={notice} onDismiss={clear} />
        {roles.active.length === 0 ? (
          <EmptyState
            title="No command roles assigned"
            description="Assign an incident commander and supporting roles so responders know who is in charge."
          />
        ) : (
          <ul className="divide-y divide-ink-700/60">
            {roles.active.map((a) => (
              <li key={a.id} className="py-3 first:pt-0 last:pb-0">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge tone="accent">{roleLabel(a.role)}</Badge>
                      <span className="text-sm font-medium text-slate-100">{a.user_name}</span>
                      {a.user_id === user.id && <Badge tone="info">You</Badge>}
                    </div>
                    {a.scope && <p className="mt-1 text-xs text-slate-300">Scope: {a.scope}</p>}
                    {a.notes && <p className="mt-0.5 text-xs text-slate-400">{a.notes}</p>}
                    <p className="mt-1 text-[11px] text-slate-500">
                      Assigned {formatDateTime(a.assigned_at)}
                      {a.assigned_by_name ? ` by ${a.assigned_by_name}` : ''}
                      {a.assignment_reason ? ` · ${a.assignment_reason}` : ''}
                    </p>
                  </div>
                  {canManage && (
                    <div className="flex w-full flex-col gap-1.5 sm:w-64">
                      <label htmlFor={`release-reason-${a.id}`} className="sr-only">
                        Release reason
                      </label>
                      <Input
                        id={`release-reason-${a.id}`}
                        placeholder="Release reason (optional)"
                        value={releaseReasons[a.id] ?? ''}
                        onChange={(e) => setReleaseReasons((prev) => ({ ...prev, [a.id]: e.target.value }))}
                      />
                      <Button
                        variant="secondary"
                        size="sm"
                        loading={busy === `release-${a.id}`}
                        disabled={busy !== null}
                        onClick={() =>
                          void run(
                            `release-${a.id}`,
                            async () => {
                              await commandApi.releaseRole(
                                workspace.incident.id,
                                a.id,
                                releaseReasons[a.id]?.trim() || undefined,
                              );
                              await onChanged();
                            },
                            `${roleLabel(a.role)} released`,
                          )
                        }
                      >
                        Release role
                      </Button>
                    </div>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </Panel>

      {canManage && (
        <Panel
          title="Assign a command role"
          description="User names resolve from command activity on this incident; any other user can be assigned by UUID."
        >
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Role" htmlFor="assign-role">
              <Select id="assign-role" value={role} onChange={(e) => setRole(e.target.value as CommandRole)}>
                {COMMAND_ROLES.map((r) => (
                  <option key={r} value={r}>
                    {roleLabel(r)}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Assignee" htmlFor="assign-mode">
              <AssigneePicker
                idPrefix="assign"
                workspace={workspace}
                user={user}
                value={assignee}
                onChange={setAssignee}
              />
            </Field>
            <Field label="Scope" htmlFor="assign-scope" hint="Optional: part of the incident this role owns">
              <Input
                id="assign-scope"
                value={scope}
                maxLength={240}
                placeholder="e.g. payments path recovery"
                onChange={(e) => setScope(e.target.value)}
              />
            </Field>
            <Field label="Reason" htmlFor="assign-reason">
              <Input
                id="assign-reason"
                value={reason}
                placeholder="Why this assignment is needed"
                onChange={(e) => setReason(e.target.value)}
              />
            </Field>
            <Field label="Notes" htmlFor="assign-notes" className="sm:col-span-2">
              <Textarea
                id="assign-notes"
                rows={2}
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
              />
            </Field>
          </div>
          <div className="mt-3 flex justify-end">
            <Button variant="primary" loading={busy === 'assign'} disabled={busy !== null} onClick={submitAssign}>
              Assign role
            </Button>
          </div>
        </Panel>
      )}

      {canTransfer && (
        <Panel
          title="Transfer incident command"
          description="Hand command to another responder with a recorded reason."
        >
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="New incident commander" htmlFor="transfer-mode">
              <AssigneePicker
                idPrefix="transfer"
                workspace={workspace}
                user={user}
                value={transferTarget}
                onChange={setTransferTarget}
              />
            </Field>
            <Field label="Reason" htmlFor="transfer-reason">
              <Input
                id="transfer-reason"
                value={transferReason}
                placeholder="Shift change, escalation, etc."
                onChange={(e) => setTransferReason(e.target.value)}
              />
            </Field>
          </div>
          <div className="mt-3 flex justify-end">
            <Button
              variant="secondary"
              loading={busy === 'transfer'}
              disabled={busy !== null || !isUuid(transferTarget.userId) || transferReason.trim().length < 3}
              onClick={() =>
                void run(
                  'transfer',
                  async () => {
                    await commandApi.transferCommander(workspace.incident.id, {
                      to_user_id: transferTarget.userId,
                      reason: transferReason.trim(),
                    });
                    await onChanged();
                    setTransferReason('');
                  },
                  'Incident command transferred',
                )
              }
            >
              Transfer command
            </Button>
          </div>
        </Panel>
      )}

      {isDeputy && (
        <Panel title="Take over incident command" description="As deputy commander you can take over command with a reason.">
          <div className="flex flex-col gap-2 sm:flex-row sm:items-end">
            <Field label="Takeover reason" htmlFor="takeover-reason" className="flex-1">
              <Input
                id="takeover-reason"
                value={takeoverReason}
                onChange={(e) => setTakeoverReason(e.target.value)}
              />
            </Field>
            <Button
              variant="secondary"
              loading={busy === 'takeover'}
              disabled={busy !== null || takeoverReason.trim().length < 3}
              onClick={() =>
                void run(
                  'takeover',
                  async () => {
                    await commandApi.takeoverCommander(workspace.incident.id, takeoverReason.trim());
                    await onChanged();
                    setTakeoverReason('');
                  },
                  'You are now the incident commander',
                )
              }
            >
              Take over command
            </Button>
          </div>
        </Panel>
      )}

      {roles.history.length > 0 && (
        <Panel title="Assignment history">
          <ul className="divide-y divide-ink-700/60">
            {roles.history.map((a) => (
              <li key={a.id} className="py-2 first:pt-0 last:pb-0 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone="neutral">{roleLabel(a.role)}</Badge>
                  <span className="text-slate-200">{a.user_name}</span>
                  <Badge tone={a.status === 'transferred' ? 'info' : 'neutral'}>{a.status}</Badge>
                </div>
                <p className="mt-0.5 text-[11px] text-slate-400">
                  {formatDateTime(a.assigned_at)} → {formatDateTime(a.ended_at)}
                  {a.ended_reason ? ` · ${a.ended_reason}` : ''}
                  {a.ended_by_name ? ` · ended by ${a.ended_by_name}` : ''}
                </p>
              </li>
            ))}
          </ul>
        </Panel>
      )}
    </div>
  );
}
