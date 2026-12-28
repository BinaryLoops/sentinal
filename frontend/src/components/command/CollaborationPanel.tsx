import { useState } from 'react';

import { commandApi } from '../../api/endpoints';
import { visibilityLabel, VISIBILITIES } from '../../lib/command';
import { formatDateTime } from '../../lib/format';
import { Badge, Button, EmptyState, Field, Panel, Select, Textarea } from '../ui';
import { ActionFeedback, useAction } from './shared';
import type { CommandPanelProps } from './shared';

export default function CollaborationPanel({ workspace, user, onChanged }: CommandPanelProps) {
  const { capabilities, comments } = workspace;
  const { busy, error, notice, run, clear } = useAction();

  const [body, setBody] = useState('');
  const [isInternalNote, setIsInternalNote] = useState(false);
  const [visibility, setVisibility] = useState('responders');
  const [replyTo, setReplyTo] = useState<string | null>(null);
  const [replyBody, setReplyBody] = useState('');

  const roots = comments.filter((c) => !c.parent_id);
  const replies = new Map<string, typeof comments>();
  for (const c of comments) {
    if (c.parent_id) {
      const list = replies.get(c.parent_id) ?? [];
      list.push(c);
      replies.set(c.parent_id, list);
    }
  }

  const submit = () => {
    if (!body.trim()) return;
    void run(
      'comment',
      async () => {
        await commandApi.createComment(workspace.incident.id, {
          body: body.trim(),
          is_internal_note: isInternalNote,
          visibility,
        });
        setBody('');
        await onChanged();
      },
      'Comment posted',
    );
  };

  const submitReply = (parentId: string) => {
    if (!replyBody.trim()) return;
    void run(
      `reply-${parentId}`,
      async () => {
        await commandApi.createComment(workspace.incident.id, {
          body: replyBody.trim(),
          parent_id: parentId,
          is_internal_note: isInternalNote,
          visibility,
        });
        setReplyBody('');
        setReplyTo(null);
        await onChanged();
      },
      'Reply posted',
    );
  };

  return (
    <div className="space-y-4">
      {capabilities.can_operate ? (
        <Panel title="Responder collaboration" description="Discuss investigation findings, hypotheses and next steps.">
          <Field label="Comment" htmlFor="comment-body">
            <Textarea
              id="comment-body"
              rows={3}
              maxLength={20000}
              placeholder="Share an observation, question or finding…"
              value={body}
              onChange={(e) => setBody(e.target.value)}
            />
          </Field>
          <div className="mt-3 flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
            <div className="flex flex-wrap items-end gap-3">
              <label className="inline-flex items-center gap-2 text-xs text-slate-300">
                <input
                  type="checkbox"
                  className="h-4 w-4 rounded border-ink-600 bg-ink-900"
                  checked={isInternalNote}
                  onChange={(e) => setIsInternalNote(e.target.checked)}
                />
                Internal note
              </label>
              <div className="w-44">
                <label htmlFor="comment-visibility" className="mb-1 block text-[11px] text-slate-400">
                  Visibility
                </label>
                <Select
                  id="comment-visibility"
                  value={visibility}
                  onChange={(e) => setVisibility(e.target.value)}
                >
                  {VISIBILITIES.map((v) => (
                    <option key={v} value={v}>
                      {visibilityLabel(v)}
                    </option>
                  ))}
                </Select>
              </div>
            </div>
            <Button
              variant="primary"
              loading={busy === 'comment'}
              disabled={busy !== null || !body.trim()}
              onClick={submit}
            >
              Post comment
            </Button>
          </div>
        </Panel>
      ) : (
        <p className="text-xs text-slate-400">
          You can read the collaboration thread. Active responders can post new comments.
        </p>
      )}

      <Panel title={`Collaboration thread (${comments.length})`}>
        <ActionFeedback error={error} notice={notice} onDismiss={clear} />
        {roots.length === 0 ? (
          <EmptyState
            title="No comments yet"
            description="Responders can use this thread alongside the append-only timeline for discussion."
          />
        ) : (
          <ul className="mt-2 space-y-3">
            {roots.map((c) => (
              <li key={c.id} className="rounded-lg border border-ink-700/70 bg-ink-850/60 p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-xs font-semibold text-slate-100">{c.author_name}</span>
                  {c.author_id === user.id && <Badge tone="info">You</Badge>}
                  {c.is_internal_note && <Badge tone="warning">Internal note</Badge>}
                  <Badge tone="neutral">{visibilityLabel(c.visibility)}</Badge>
                  {c.author_type !== 'human' && <Badge tone="info">{c.author_type}</Badge>}
                  <span className="ml-auto text-[11px] text-slate-400">{formatDateTime(c.created_at)}</span>
                </div>
                <p className="mt-1.5 whitespace-pre-wrap break-words text-xs text-slate-200">{c.body}</p>

                {(replies.get(c.id) ?? []).length > 0 && (
                  <ul className="mt-2 space-y-2 border-l-2 border-ink-700 pl-3">
                    {(replies.get(c.id) ?? []).map((r) => (
                      <li key={r.id}>
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-xs font-medium text-slate-200">{r.author_name}</span>
                          {r.is_internal_note && <Badge tone="warning">Internal note</Badge>}
                          <span className="ml-auto text-[11px] text-slate-500">{formatDateTime(r.created_at)}</span>
                        </div>
                        <p className="mt-1 whitespace-pre-wrap break-words text-xs text-slate-300">{r.body}</p>
                      </li>
                    ))}
                  </ul>
                )}

                {capabilities.can_operate && (
                  <div className="mt-2">
                    {replyTo === c.id ? (
                      <div className="space-y-2">
                        <label htmlFor={`reply-${c.id}`} className="sr-only">
                          Reply
                        </label>
                        <Textarea
                          id={`reply-${c.id}`}
                          rows={2}
                          value={replyBody}
                          placeholder="Reply to this comment…"
                          onChange={(e) => setReplyBody(e.target.value)}
                        />
                        <div className="flex justify-end gap-2">
                          <Button variant="ghost" size="sm" onClick={() => setReplyTo(null)}>
                            Cancel
                          </Button>
                          <Button
                            variant="secondary"
                            size="sm"
                            loading={busy === `reply-${c.id}`}
                            disabled={!replyBody.trim() || busy !== null}
                            onClick={() => submitReply(c.id)}
                          >
                            Post reply
                          </Button>
                        </div>
                      </div>
                    ) : (
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => {
                          setReplyTo(c.id);
                          setReplyBody('');
                        }}
                      >
                        Reply
                      </Button>
                    )}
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
