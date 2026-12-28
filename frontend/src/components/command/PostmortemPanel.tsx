import { useEffect, useState } from 'react';

import { commandApi } from '../../api/endpoints';
import type { ActionItemPriority, ActionItemStatus, IncidentPostmortem } from '../../api/types';
import { actionTone, postmortemTone, priorityTone } from '../../lib/command';
import { formatDateTime } from '../../lib/format';
import { Badge, Button, EmptyState, Field, Input, Panel, Select, Textarea } from '../ui';
import { ActionFeedback, useAction } from './shared';
import type { CommandPanelProps } from './shared';

function lines(value: string): string[] {
  return value
    .split('\n')
    .map((v) => v.trim())
    .filter(Boolean);
}

export default function PostmortemPanel({ workspace, onChanged }: CommandPanelProps) {
  const incidentId = workspace.incident.id;
  const { capabilities, postmortem } = workspace;
  const { busy, error, notice, run, clear } = useAction();

  const [title, setTitle] = useState('');
  const [summary, setSummary] = useState('');
  const [impact, setImpact] = useState('');
  const [rootCause, setRootCause] = useState('');
  const [contributing, setContributing] = useState('');
  const [detection, setDetection] = useState('');
  const [wentWell, setWentWell] = useState('');
  const [toImprove, setToImprove] = useState('');
  const [blameless, setBlameless] = useState(true);
  const [reviewNotes, setReviewNotes] = useState('');
  const [rejectReason, setRejectReason] = useState('');

  const [itemTitle, setItemTitle] = useState('');
  const [itemOwner, setItemOwner] = useState('');
  const [itemDue, setItemDue] = useState('');
  const [itemPriority, setItemPriority] = useState<ActionItemPriority>('medium');

  const hydrate = (pm: IncidentPostmortem) => {
    setTitle(pm.title);
    setSummary(pm.summary);
    setImpact(pm.impact);
    setRootCause(pm.root_cause);
    setContributing(pm.contributing_factors.join('\n'));
    setDetection(pm.detection_notes);
    setWentWell(pm.what_went_well.join('\n'));
    setToImprove(pm.what_to_improve.join('\n'));
    setBlameless(pm.blameless);
    setReviewNotes(pm.review_notes ?? '');
  };

  useEffect(() => {
    if (postmortem) hydrate(postmortem);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [postmortem?.id]);

  const canManage = capabilities.can_manage_postmortems;

  if (!postmortem) {
    return (
      <Panel
        title="Post-incident review"
        description="Generate a blameless draft from the incident record, timeline, decisions, communications and escalations, then review and edit it."
      >
        <ActionFeedback error={error} notice={notice} onDismiss={clear} />
        <EmptyState
          title="No postmortem yet"
          description="The generator fills a structured draft from real incident data. It is marked as an AI-assisted draft until a reviewer edits and approves it."
          action={
            capabilities.can_operate ? (
              <div className="flex flex-wrap justify-center gap-2">
                <Button
                  variant="primary"
                  loading={busy === 'generate'}
                  disabled={busy !== null}
                  onClick={() =>
                    void run(
                      'generate',
                      async () => {
                        await commandApi.createPostmortem(incidentId, { generate: true });
                        await onChanged();
                      },
                      'Postmortem draft generated',
                    )
                  }
                >
                  Generate draft
                </Button>
                <Button
                  variant="secondary"
                  loading={busy === 'blank'}
                  disabled={busy !== null}
                  onClick={() =>
                    void run(
                      'blank',
                      async () => {
                        await commandApi.createPostmortem(incidentId, { generate: false, blameless: true });
                        await onChanged();
                      },
                      'Blank postmortem created',
                    )
                  }
                >
                  Create blank
                </Button>
              </div>
            ) : undefined
          }
        />
      </Panel>
    );
  }

  const editable = canManage && (postmortem.status === 'draft' || postmortem.status === 'in_review');

  const save = () => {
    void run(
      'save',
      async () => {
        await commandApi.updatePostmortem(postmortem.id, {
          title,
          summary,
          impact,
          root_cause: rootCause,
          contributing_factors: lines(contributing),
          detection_notes: detection,
          what_went_well: lines(wentWell),
          what_to_improve: lines(toImprove),
          blameless,
        });
        await onChanged();
      },
      'Postmortem saved',
    );
  };

  const transition = (key: string, task: () => Promise<unknown>, label: string) => {
    void run(key, async () => {
      await task();
      await onChanged();
    }, label);
  };

  const addItem = () => {
    if (itemTitle.trim().length < 3) return;
    void run(
      'add-item',
      async () => {
        await commandApi.addActionItem(postmortem.id, {
          title: itemTitle.trim(),
          owner_name: itemOwner.trim(),
          due_date: itemDue || null,
          priority: itemPriority,
        });
        setItemTitle('');
        setItemOwner('');
        setItemDue('');
        setItemPriority('medium');
        await onChanged();
      },
      'Action item added',
    );
  };

  return (
    <div className="space-y-4">
      <Panel
        title="Post-incident review"
        description={`Version ${postmortem.version} · last updated ${formatDateTime(postmortem.updated_at)}`}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone={postmortemTone(postmortem.status)}>{postmortem.status.replace('_', ' ')}</Badge>
            {postmortem.generated_draft && <Badge tone="accent">AI-assisted draft</Badge>}
          </div>
        }
      >
        <ActionFeedback error={error} notice={notice} onDismiss={clear} />
        {postmortem.generated_draft && (
          <p className="mb-3 text-[11px] text-slate-400">
            This draft was generated from the incident record. Review every section before submitting for approval.
          </p>
        )}
        <div className="mt-3 space-y-3">
          <Field label="Title" htmlFor="pm-title">
            <Input id="pm-title" value={title} disabled={!editable} onChange={(e) => setTitle(e.target.value)} />
          </Field>
          <Field label="Summary" htmlFor="pm-summary">
            <Textarea
              id="pm-summary"
              rows={3}
              value={summary}
              disabled={!editable}
              onChange={(e) => setSummary(e.target.value)}
            />
          </Field>
          <Field label="Impact" htmlFor="pm-impact">
            <Textarea
              id="pm-impact"
              rows={3}
              value={impact}
              disabled={!editable}
              onChange={(e) => setImpact(e.target.value)}
            />
          </Field>
          <Field label="Root cause" htmlFor="pm-root-cause">
            <Textarea
              id="pm-root-cause"
              rows={3}
              value={rootCause}
              disabled={!editable}
              onChange={(e) => setRootCause(e.target.value)}
            />
          </Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Contributing factors" htmlFor="pm-contributing" hint="One per line">
              <Textarea
                id="pm-contributing"
                rows={3}
                value={contributing}
                disabled={!editable}
                onChange={(e) => setContributing(e.target.value)}
              />
            </Field>
            <Field label="Detection notes" htmlFor="pm-detection">
              <Textarea
                id="pm-detection"
                rows={3}
                value={detection}
                disabled={!editable}
                onChange={(e) => setDetection(e.target.value)}
              />
            </Field>
            <Field label="What went well" htmlFor="pm-went-well" hint="One per line">
              <Textarea
                id="pm-went-well"
                rows={3}
                value={wentWell}
                disabled={!editable}
                onChange={(e) => setWentWell(e.target.value)}
              />
            </Field>
            <Field label="What to improve" htmlFor="pm-to-improve" hint="One per line">
              <Textarea
                id="pm-to-improve"
                rows={3}
                value={toImprove}
                disabled={!editable}
                onChange={(e) => setToImprove(e.target.value)}
              />
            </Field>
          </div>
          <label className="inline-flex items-center gap-2 text-xs text-slate-300">
            <input
              type="checkbox"
              className="h-4 w-4 rounded border-ink-600 bg-ink-900"
              checked={blameless}
              disabled={!editable}
              onChange={(e) => setBlameless(e.target.checked)}
            />
            Blameless review
          </label>
        </div>

        {editable && (
          <div className="mt-3 flex flex-wrap justify-end gap-2">
            <Button variant="secondary" loading={busy === 'save'} disabled={busy !== null} onClick={save}>
              Save changes
            </Button>
            {postmortem.status === 'draft' && (
              <Button
                variant="primary"
                loading={busy === 'submit'}
                disabled={busy !== null}
                onClick={() => transition('submit', () => commandApi.submitPostmortem(postmortem.id), 'Submitted for review')}
              >
                Submit for review
              </Button>
            )}
          </div>
        )}

        {postmortem.status === 'in_review' && (
          <div className="mt-3 space-y-2 rounded-lg border border-ink-700 p-3">
            <Field label="Review notes" htmlFor="pm-review-notes">
              <Textarea
                id="pm-review-notes"
                rows={2}
                value={reviewNotes}
                onChange={(e) => setReviewNotes(e.target.value)}
              />
            </Field>
            {canManage && (
              <div className="flex flex-wrap items-center gap-2">
                <Field label="Rejection reason" htmlFor="pm-reject-reason" className="flex-1">
                  <Input
                    id="pm-reject-reason"
                    value={rejectReason}
                    onChange={(e) => setRejectReason(e.target.value)}
                  />
                </Field>
                <Button
                  variant="primary"
                  loading={busy === 'approve'}
                  disabled={busy !== null}
                  onClick={() =>
                    transition(
                      'approve',
                      () => commandApi.approvePostmortem(postmortem.id, reviewNotes),
                      'Postmortem approved',
                    )
                  }
                >
                  Approve
                </Button>
                <Button
                  variant="danger"
                  loading={busy === 'reject'}
                  disabled={busy !== null || !rejectReason.trim()}
                  onClick={() =>
                    transition('reject', () => commandApi.rejectPostmortem(postmortem.id, rejectReason.trim()), 'Postmortem returned for revision')
                  }
                >
                  Return for revision
                </Button>
              </div>
            )}
          </div>
        )}

        {postmortem.status === 'approved' && canManage && (
          <div className="mt-3 flex justify-end">
            <Button
              variant="primary"
              loading={busy === 'publish'}
              disabled={busy !== null}
              onClick={() => transition('publish', () => commandApi.publishPostmortem(postmortem.id), 'Postmortem published')}
            >
              Publish postmortem
            </Button>
          </div>
        )}

        <p className="mt-3 text-[11px] text-slate-500">
          {postmortem.approved_by_name
            ? `Approved by ${postmortem.approved_by_name} ${formatDateTime(postmortem.approved_at)}`
            : postmortem.submitted_at
              ? `Submitted ${formatDateTime(postmortem.submitted_at)}`
              : 'Not submitted for review'}
          {postmortem.published_at ? ` · published ${formatDateTime(postmortem.published_at)}` : ''}
        </p>
      </Panel>

      <Panel title={`Postmortem action items (${postmortem.action_items.length})`}>
        {postmortem.action_items.length === 0 ? (
          <p className="text-xs text-slate-400">No follow-up actions recorded yet.</p>
        ) : (
          <ul className="space-y-2">
            {postmortem.action_items.map((item) => (
              <li key={item.id} className="rounded-lg border border-ink-700/70 px-3 py-2.5">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={actionTone(item.status)}>{item.status.replace('_', ' ')}</Badge>
                  <Badge tone={priorityTone(item.priority)}>{item.priority}</Badge>
                  <span className="text-sm font-medium text-slate-100">{item.title}</span>
                </div>
                <p className="mt-1 text-[11px] text-slate-400">
                  {item.owner_name ? `Owner: ${item.owner_name}` : 'No owner'}
                  {item.due_date ? ` · due ${item.due_date}` : ''}
                </p>
                {item.description && <p className="mt-1 text-xs text-slate-300">{item.description}</p>}
                {canManage && item.status !== 'completed' && item.status !== 'cancelled' && (
                  <div className="mt-2 flex flex-wrap gap-2">
                    {(['in_progress', 'completed', 'cancelled'] as ActionItemStatus[])
                      .filter((s) => s !== item.status)
                      .map((status) => (
                        <Button
                          key={status}
                          variant="ghost"
                          size="sm"
                          loading={busy === `item-${item.id}-${status}`}
                          disabled={busy !== null}
                          onClick={() =>
                            transition(
                              `item-${item.id}-${status}`,
                              () => commandApi.updateActionItem(item.id, { status }).then(() => undefined),
                              `Action item marked ${status.replace('_', ' ')}`,
                            )
                          }
                        >
                          Mark {status.replace('_', ' ')}
                        </Button>
                      ))}
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}

        {canManage && (
          <div className="mt-3 grid gap-3 rounded-lg border border-ink-700 p-3 sm:grid-cols-4">
            <Field label="Action item" htmlFor="item-title" className="sm:col-span-2">
              <Input id="item-title" value={itemTitle} onChange={(e) => setItemTitle(e.target.value)} />
            </Field>
            <Field label="Owner" htmlFor="item-owner">
              <Input id="item-owner" value={itemOwner} onChange={(e) => setItemOwner(e.target.value)} />
            </Field>
            <Field label="Due date" htmlFor="item-due">
              <Input id="item-due" type="date" value={itemDue} onChange={(e) => setItemDue(e.target.value)} />
            </Field>
            <Field label="Priority" htmlFor="item-priority">
              <Select
                id="item-priority"
                value={itemPriority}
                onChange={(e) => setItemPriority(e.target.value as ActionItemPriority)}
              >
                {(['low', 'medium', 'high', 'critical'] as ActionItemPriority[]).map((p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ))}
              </Select>
            </Field>
            <div className="flex items-end sm:col-span-3">
              <Button
                variant="primary"
                loading={busy === 'add-item'}
                disabled={busy !== null || itemTitle.trim().length < 3}
                onClick={addItem}
              >
                Add action item
              </Button>
            </div>
          </div>
        )}
      </Panel>
    </div>
  );
}
