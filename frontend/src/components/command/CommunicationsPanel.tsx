import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';

import { commandApi } from '../../api/endpoints';
import type { CommunicationTemplate, IncidentCommunication } from '../../api/types';
import { CATEGORIES, CHANNELS, commTone } from '../../lib/command';
import { formatDateTime } from '../../lib/format';
import { Badge, Button, EmptyState, Field, Input, Panel, Select, Textarea } from '../ui';
import { ActionFeedback, useAction } from './shared';
import type { CommandPanelProps } from './shared';

export default function CommunicationsPanel({ workspace, onChanged }: CommandPanelProps) {
  const incidentId = workspace.incident.id;
  const { capabilities, communications } = workspace;
  const { busy, error, notice, run, clear } = useAction();

  const [templates, setTemplates] = useState<CommunicationTemplate[]>([]);
  const [templateKey, setTemplateKey] = useState('');
  const [audience, setAudience] = useState('stakeholders');
  const [category, setCategory] = useState('status_update');
  const [channel, setChannel] = useState('email');
  const [subject, setSubject] = useState('');
  const [body, setBody] = useState('');

  const [editingId, setEditingId] = useState<string | null>(null);
  const [editSubject, setEditSubject] = useState('');
  const [editBody, setEditBody] = useState('');
  const [editAudience, setEditAudience] = useState('');
  const [rejectReason, setRejectReason] = useState<Record<string, string>>({});
  const [confirmExternal, setConfirmExternal] = useState<Record<string, boolean>>({});

  const loadTemplates = useCallback(async () => {
    try {
      const rows = await commandApi.commsTemplates();
      setTemplates(rows.filter((t) => t.enabled));
    } catch {
      setTemplates([]);
    }
  }, []);

  useEffect(() => {
    void loadTemplates();
  }, [loadTemplates]);

  const createDraft = () => {
    const template = templates.find((t) => t.code === templateKey);
    void run(
      'create',
      async () => {
        await commandApi.createCommunication(incidentId, {
          template_code: template ? template.code : undefined,
          category: template ? undefined : (category as IncidentCommunication['category']),
          channel: template ? undefined : (channel as IncidentCommunication['channel']),
          subject: template ? undefined : subject.trim() || undefined,
          body: template ? undefined : body.trim() || undefined,
          audience: audience.trim() || 'stakeholders',
        });
        setSubject('');
        setBody('');
        setTemplateKey('');
        await onChanged();
      },
      template ? 'Draft generated from template' : 'Communication draft created',
    );
  };

  const startEdit = (comm: IncidentCommunication) => {
    setEditingId(comm.id);
    setEditSubject(comm.subject);
    setEditBody(comm.body);
    setEditAudience(comm.audience);
  };

  const saveEdit = (comm: IncidentCommunication) => {
    void run(
      `edit-${comm.id}`,
      async () => {
        await commandApi.updateCommunication(comm.id, {
          subject: editSubject,
          body: editBody,
          audience: editAudience,
        });
        setEditingId(null);
        await onChanged();
      },
      'Draft updated',
    );
  };

  const isExternal = (comm: IncidentCommunication) => comm.channel !== 'internal';

  return (
    <div className="space-y-4">
      <Panel
        title="Draft a communication"
        description="Use an approved template or write a blank draft. Every external communication must be approved before it can be sent."
        actions={
          <Link to="/command/settings" className="text-xs font-medium text-sky-300 hover:text-sky-200">
            Manage templates
          </Link>
        }
      >
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Template" htmlFor="comm-template" hint="Templates fill subject and body from live incident data">
            <Select id="comm-template" value={templateKey} onChange={(e) => setTemplateKey(e.target.value)}>
              <option value="">Blank draft</option>
              {templates.map((t) => (
                <option key={t.id} value={t.code}>
                  {t.name} ({t.channel})
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Audience" htmlFor="comm-audience">
            <Input
              id="comm-audience"
              value={audience}
              maxLength={160}
              placeholder="stakeholders, customers, status page readers…"
              onChange={(e) => setAudience(e.target.value)}
            />
          </Field>
        </div>
        {!templateKey && (
          <>
            <div className="mt-3 grid gap-3 sm:grid-cols-2">
              <Field label="Category" htmlFor="comm-category">
                <Select id="comm-category" value={category} onChange={(e) => setCategory(e.target.value)}>
                  {CATEGORIES.map((c) => (
                    <option key={c} value={c}>
                      {c.replace(/_/g, ' ')}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Channel" htmlFor="comm-channel">
                <Select id="comm-channel" value={channel} onChange={(e) => setChannel(e.target.value)}>
                  {CHANNELS.map((c) => (
                    <option key={c} value={c}>
                      {c.replace(/_/g, ' ')}
                    </option>
                  ))}
                </Select>
              </Field>
            </div>
            <div className="mt-3 space-y-3">
              <Field label="Subject" htmlFor="comm-subject">
                <Input
                  id="comm-subject"
                  value={subject}
                  maxLength={300}
                  onChange={(e) => setSubject(e.target.value)}
                />
              </Field>
              <Field label="Body" htmlFor="comm-body">
                <Textarea
                  id="comm-body"
                  rows={4}
                  maxLength={20000}
                  value={body}
                  onChange={(e) => setBody(e.target.value)}
                />
              </Field>
            </div>
          </>
        )}
        <div className="mt-3 flex justify-end">
          <Button
            variant="primary"
            loading={busy === 'create'}
            disabled={busy !== null || (!templateKey && !subject.trim() && !body.trim())}
            onClick={createDraft}
          >
            {templateKey ? 'Generate draft' : 'Create draft'}
          </Button>
        </div>
      </Panel>

      <Panel title={`Communication drafts (${communications.length})`}>
        <ActionFeedback error={error} notice={notice} onDismiss={clear} />
        {communications.length === 0 ? (
          <EmptyState
            title="No communications yet"
            description="Drafts for internal updates and stakeholder notices will appear here with their approval trail."
          />
        ) : (
          <ul className="mt-2 space-y-3">
            {communications.map((comm) => {
              const editable = comm.status === 'draft' || comm.status === 'rejected';
              return (
                <li key={comm.id} className="rounded-lg border border-ink-700/70 bg-ink-850/60 p-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge tone={commTone(comm.status)}>{comm.status.replace('_', ' ')}</Badge>
                    <Badge tone="info">{comm.channel.replace(/_/g, ' ')}</Badge>
                    <Badge tone="neutral">{comm.category.replace(/_/g, ' ')}</Badge>
                    {comm.generated_from_template && <Badge tone="accent">from template</Badge>}
                    <span className="text-[11px] text-slate-400">audience: {comm.audience || '—'}</span>
                    <span className="ml-auto text-[11px] text-slate-500">{formatDateTime(comm.created_at)}</span>
                  </div>

                  {editingId === comm.id ? (
                    <div className="mt-2 space-y-2">
                      <Field label="Subject" htmlFor={`edit-subject-${comm.id}`}>
                        <Input
                          id={`edit-subject-${comm.id}`}
                          value={editSubject}
                          onChange={(e) => setEditSubject(e.target.value)}
                        />
                      </Field>
                      <Field label="Body" htmlFor={`edit-body-${comm.id}`}>
                        <Textarea
                          id={`edit-body-${comm.id}`}
                          rows={4}
                          value={editBody}
                          onChange={(e) => setEditBody(e.target.value)}
                        />
                      </Field>
                      <Field label="Audience" htmlFor={`edit-audience-${comm.id}`}>
                        <Input
                          id={`edit-audience-${comm.id}`}
                          value={editAudience}
                          onChange={(e) => setEditAudience(e.target.value)}
                        />
                      </Field>
                      <div className="flex justify-end gap-2">
                        <Button variant="ghost" size="sm" onClick={() => setEditingId(null)}>
                          Cancel
                        </Button>
                        <Button
                          variant="primary"
                          size="sm"
                          loading={busy === `edit-${comm.id}`}
                          disabled={busy !== null}
                          onClick={() => saveEdit(comm)}
                        >
                          Save draft
                        </Button>
                      </div>
                    </div>
                  ) : (
                    <>
                      <p className="mt-2 text-sm font-semibold text-slate-100">{comm.subject || '(no subject)'}</p>
                      <p className="mt-1 whitespace-pre-wrap break-words text-xs text-slate-300">{comm.body}</p>
                    </>
                  )}

                  <p className="mt-2 text-[11px] text-slate-500">
                    {comm.created_by_name ? `Created by ${comm.created_by_name}` : 'Created by system'}
                    {comm.submitted_at ? ` · submitted ${formatDateTime(comm.submitted_at)}` : ''}
                    {comm.approved_by_name ? ` · approved by ${comm.approved_by_name} ${formatDateTime(comm.approved_at)}` : ''}
                    {comm.sent_by_name ? ` · sent by ${comm.sent_by_name} ${formatDateTime(comm.sent_at)}` : ''}
                    {comm.delivery_status ? ` · delivery: ${comm.delivery_status}` : ''}
                  </p>
                  {comm.rejection_reason && comm.status === 'rejected' && (
                    <p className="mt-1 text-[11px] text-rose-300">Rejected: {comm.rejection_reason}</p>
                  )}
                  {comm.delivery_note && <p className="mt-0.5 text-[11px] text-slate-400">{comm.delivery_note}</p>}

                  {editingId !== comm.id && (
                    <div className="mt-3 space-y-2">
                      {editable && capabilities.can_operate && (
                        <div className="flex flex-wrap gap-2">
                          <Button variant="secondary" size="sm" onClick={() => startEdit(comm)}>
                            Edit draft
                          </Button>
                          <Button
                            variant="primary"
                            size="sm"
                            loading={busy === `submit-${comm.id}`}
                            disabled={busy !== null || !comm.subject.trim() || !comm.body.trim()}
                            onClick={() =>
                              void run(
                                `submit-${comm.id}`,
                                async () => {
                                  await commandApi.submitCommunication(comm.id);
                                  await onChanged();
                                },
                                'Submitted for approval',
                              )
                            }
                          >
                            Submit for approval
                          </Button>
                          <Button
                            variant="ghost"
                            size="sm"
                            loading={busy === `cancel-${comm.id}`}
                            disabled={busy !== null}
                            onClick={() =>
                              void run(
                                `cancel-${comm.id}`,
                                async () => {
                                  await commandApi.cancelCommunication(comm.id);
                                  await onChanged();
                                },
                                'Draft cancelled',
                              )
                            }
                          >
                            Cancel draft
                          </Button>
                        </div>
                      )}

                      {comm.status === 'pending_approval' && (
                        <div className="space-y-2 rounded-lg border border-ink-700 p-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <label htmlFor={`reject-${comm.id}`} className="sr-only">
                              Rejection reason
                            </label>
                            <Input
                              id={`reject-${comm.id}`}
                              className="flex-1"
                              placeholder="Reason if rejecting"
                              value={rejectReason[comm.id] ?? ''}
                              onChange={(e) => setRejectReason((prev) => ({ ...prev, [comm.id]: e.target.value }))}
                            />
                            {capabilities.can_approve_comms && (
                              <>
                                <Button
                                  variant="primary"
                                  size="sm"
                                  loading={busy === `approve-${comm.id}`}
                                  disabled={busy !== null}
                                  onClick={() =>
                                    void run(
                                      `approve-${comm.id}`,
                                      async () => {
                                        await commandApi.approveCommunication(comm.id);
                                        await onChanged();
                                      },
                                      'Communication approved',
                                    )
                                  }
                                >
                                  Approve
                                </Button>
                                <Button
                                  variant="danger"
                                  size="sm"
                                  loading={busy === `reject-${comm.id}`}
                                  disabled={busy !== null || !(rejectReason[comm.id] ?? '').trim()}
                                  onClick={() =>
                                    void run(
                                      `reject-${comm.id}`,
                                      async () => {
                                        await commandApi.rejectCommunication(comm.id, (rejectReason[comm.id] ?? '').trim());
                                        await onChanged();
                                      },
                                      'Communication rejected',
                                    )
                                  }
                                >
                                  Reject
                                </Button>
                              </>
                            )}
                          </div>
                          {!capabilities.can_approve_comms && (
                            <p className="text-[11px] text-slate-400">
                              Waiting for an approver (incident commander, communications lead, or org admin).
                            </p>
                          )}
                        </div>
                      )}

                      {comm.status === 'approved' && capabilities.can_send_comms && (
                        <div className="space-y-2 rounded-lg border border-ink-700 p-2">
                          {isExternal(comm) && (
                            <label className="inline-flex items-start gap-2 text-xs text-slate-300">
                              <input
                                type="checkbox"
                                className="mt-0.5 h-4 w-4 rounded border-ink-600 bg-ink-900"
                                checked={Boolean(confirmExternal[comm.id])}
                                onChange={(e) =>
                                  setConfirmExternal((prev) => ({ ...prev, [comm.id]: e.target.checked }))
                                }
                              />
                              I confirm this message is approved to send to {comm.audience || 'the audience'} via{' '}
                              {comm.channel}
                            </label>
                          )}
                          <Button
                            variant="primary"
                            size="sm"
                            loading={busy === `send-${comm.id}`}
                            disabled={busy !== null || (isExternal(comm) && !confirmExternal[comm.id])}
                            onClick={() =>
                              void run(
                                `send-${comm.id}`,
                                async () => {
                                  await commandApi.sendCommunication(comm.id, isExternal(comm));
                                  await onChanged();
                                },
                                'Communication sent',
                              )
                            }
                          >
                            Send communication
                          </Button>
                        </div>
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
