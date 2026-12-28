import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowLeft, Plus, Trash2 } from 'lucide-react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { commandApi } from '../api/endpoints';
import type {
  CommandRole,
  CommunicationCategory,
  CommunicationChannel,
  CommunicationTemplate,
  EscalationPolicy,
  EscalationPolicyPayload,
} from '../api/types';
import { ActionFeedback, useAction } from '../components/command/shared';
import {
  Badge,
  Button,
  EmptyState,
  ErrorNotice,
  Field,
  Input,
  LoadingState,
  Notice,
  PageHeader,
  Panel,
  Select,
  Textarea,
} from '../components/ui';
import { CATEGORIES, CHANNELS, COMMAND_ROLES, roleLabel } from '../lib/command';
import { formatDateTime } from '../lib/format';

const ESCALATION_CHANNELS = ['in_app', 'email', 'slack', 'sms', 'pager', 'status_page', 'webhook'];

interface LevelDraft {
  target_role: string;
  target_user_id: string;
  channel: string;
  timeout_minutes: string;
  description: string;
}

interface PolicyDraft {
  name: string;
  description: string;
  enabled: boolean;
  priority: string;
  match_mode: string;
  severities: string;
  unassigned: boolean;
  noAckMinutes: string;
  unresolvedMinutes: string;
  sloAtRisk: boolean;
  failedRemediation: boolean;
  repeatedFailures: string;
  levels: LevelDraft[];
}

const EMPTY_LEVEL: LevelDraft = {
  target_role: 'incident_commander',
  target_user_id: '',
  channel: 'in_app',
  timeout_minutes: '15',
  description: '',
};

function emptyPolicy(): PolicyDraft {
  return {
    name: '',
    description: '',
    enabled: true,
    priority: '100',
    match_mode: 'all',
    severities: '',
    unassigned: false,
    noAckMinutes: '',
    unresolvedMinutes: '',
    sloAtRisk: false,
    failedRemediation: false,
    repeatedFailures: '',
    levels: [{ ...EMPTY_LEVEL }],
  };
}

function draftFromPolicy(policy: EscalationPolicy): PolicyDraft {
  const c = policy.conditions ?? {};
  const severities = Array.isArray(c.severities) ? (c.severities as string[]).join(',') : '';
  return {
    name: policy.name,
    description: policy.description ?? '',
    enabled: policy.enabled,
    priority: String(policy.priority),
    match_mode: policy.match_mode ?? 'all',
    severities,
    unassigned: Boolean(c.unassigned),
    noAckMinutes: c.no_acknowledgement_minutes ? String(c.no_acknowledgement_minutes) : '',
    unresolvedMinutes: c.unresolved_time_minutes ? String(c.unresolved_time_minutes) : '',
    sloAtRisk: Boolean(c.slo_at_risk),
    failedRemediation: Boolean(c.failed_remediation),
    repeatedFailures: c.repeated_failures ? String(c.repeated_failures) : '',
    levels: policy.levels.map((l) => ({
      target_role: l.target_role ?? '',
      target_user_id: l.target_user_id ?? '',
      channel: l.channel ?? 'in_app',
      timeout_minutes: l.timeout_minutes ? String(l.timeout_minutes) : '',
      description: l.description ?? '',
    })),
  };
}

function payloadFromDraft(draft: PolicyDraft): EscalationPolicyPayload {
  const conditions: Record<string, unknown> = {};
  const severities = draft.severities
    .split(',')
    .map((s) => s.trim().toLowerCase())
    .filter(Boolean);
  if (severities.length > 0) conditions.severities = severities;
  if (draft.unassigned) conditions.unassigned = true;
  if (draft.noAckMinutes.trim()) conditions.no_acknowledgement_minutes = Number(draft.noAckMinutes);
  if (draft.unresolvedMinutes.trim()) conditions.unresolved_time_minutes = Number(draft.unresolvedMinutes);
  if (draft.sloAtRisk) conditions.slo_at_risk = true;
  if (draft.failedRemediation) conditions.failed_remediation = true;
  if (draft.repeatedFailures.trim()) conditions.repeated_failures = Number(draft.repeatedFailures);

  return {
    name: draft.name.trim(),
    description: draft.description.trim(),
    enabled: draft.enabled,
    priority: Number(draft.priority) || 0,
    match_mode: draft.match_mode,
    conditions,
    levels: draft.levels.map((l, index) => ({
      level: index + 1,
      target_role: (l.target_role || null) as CommandRole | null,
      target_user_id: l.target_user_id.trim() || null,
      channel: l.channel,
      timeout_minutes: l.timeout_minutes.trim() ? Number(l.timeout_minutes) : undefined,
      description: l.description.trim(),
    })),
  };
}

function PolicyForm({
  initial,
  onCancel,
  onSubmit,
  saving,
}: {
  initial: PolicyDraft;
  onCancel: () => void;
  onSubmit: (draft: PolicyDraft) => void;
  saving: boolean;
}) {
  const [draft, setDraft] = useState<PolicyDraft>(initial);
  const set = <K extends keyof PolicyDraft>(key: K, value: PolicyDraft[K]) =>
    setDraft((prev) => ({ ...prev, [key]: value }));
  const setLevel = (index: number, patch: Partial<LevelDraft>) =>
    setDraft((prev) => ({
      ...prev,
      levels: prev.levels.map((l, i) => (i === index ? { ...l, ...patch } : l)),
    }));

  return (
    <div className="space-y-3 rounded-lg border border-ink-700 p-3">
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Name" htmlFor="policy-name">
          <Input id="policy-name" value={draft.name} onChange={(e) => set('name', e.target.value)} />
        </Field>
        <Field label="Priority" htmlFor="policy-priority" hint="Lower numbers are evaluated first">
          <Input
            id="policy-priority"
            type="number"
            min={0}
            value={draft.priority}
            onChange={(e) => set('priority', e.target.value)}
          />
        </Field>
        <Field label="Description" htmlFor="policy-description" className="sm:col-span-2">
          <Input
            id="policy-description"
            value={draft.description}
            onChange={(e) => set('description', e.target.value)}
          />
        </Field>
      </div>
      <div className="flex flex-wrap items-center gap-4">
        <label className="inline-flex items-center gap-2 text-xs text-slate-300">
          <input
            type="checkbox"
            className="h-4 w-4 rounded border-ink-600 bg-ink-900"
            checked={draft.enabled}
            onChange={(e) => set('enabled', e.target.checked)}
          />
          Enabled
        </label>
        <Field label="Condition match" htmlFor="policy-match" className="w-40">
          <Select id="policy-match" value={draft.match_mode} onChange={(e) => set('match_mode', e.target.value)}>
            <option value="all">All conditions must match</option>
            <option value="any">Any condition may match</option>
          </Select>
        </Field>
      </div>

      <fieldset className="rounded-lg border border-ink-700/70 p-3">
        <legend className="px-1 text-[11px] font-medium uppercase tracking-wide text-slate-400">Conditions</legend>
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Severities" htmlFor="policy-severities" hint="Comma-separated: critical, high, medium, low">
            <Input
              id="policy-severities"
              placeholder="critical, high"
              value={draft.severities}
              onChange={(e) => set('severities', e.target.value)}
            />
          </Field>
          <Field label="No acknowledgement after (min)" htmlFor="policy-noack">
            <Input
              id="policy-noack"
              type="number"
              min={1}
              value={draft.noAckMinutes}
              onChange={(e) => set('noAckMinutes', e.target.value)}
            />
          </Field>
          <Field label="Unresolved after (min)" htmlFor="policy-unresolved">
            <Input
              id="policy-unresolved"
              type="number"
              min={1}
              value={draft.unresolvedMinutes}
              onChange={(e) => set('unresolvedMinutes', e.target.value)}
            />
          </Field>
          <Field label="Repeated failures" htmlFor="policy-repeated" hint="2 to 100">
            <Input
              id="policy-repeated"
              type="number"
              min={2}
              value={draft.repeatedFailures}
              onChange={(e) => set('repeatedFailures', e.target.value)}
            />
          </Field>
          <div className="flex flex-wrap items-center gap-4 sm:col-span-2">
            <label className="inline-flex items-center gap-2 text-xs text-slate-300">
              <input
                type="checkbox"
                className="h-4 w-4 rounded border-ink-600 bg-ink-900"
                checked={draft.unassigned}
                onChange={(e) => set('unassigned', e.target.checked)}
              />
              Incident unassigned
            </label>
            <label className="inline-flex items-center gap-2 text-xs text-slate-300">
              <input
                type="checkbox"
                className="h-4 w-4 rounded border-ink-600 bg-ink-900"
                checked={draft.sloAtRisk}
                onChange={(e) => set('sloAtRisk', e.target.checked)}
              />
              SLO at risk
            </label>
            <label className="inline-flex items-center gap-2 text-xs text-slate-300">
              <input
                type="checkbox"
                className="h-4 w-4 rounded border-ink-600 bg-ink-900"
                checked={draft.failedRemediation}
                onChange={(e) => set('failedRemediation', e.target.checked)}
              />
              Failed remediation
            </label>
          </div>
        </div>
      </fieldset>

      <fieldset className="rounded-lg border border-ink-700/70 p-3">
        <legend className="px-1 text-[11px] font-medium uppercase tracking-wide text-slate-400">
          Escalation levels
        </legend>
        <ul className="space-y-2">
          {draft.levels.map((level, index) => (
            <li key={index} className="grid gap-2 rounded-lg border border-ink-700/60 p-2 sm:grid-cols-6">
              <span className="self-center text-[11px] font-mono text-slate-500">L{index + 1}</span>
              <div className="sm:col-span-2">
                <label htmlFor={`level-role-${index}`} className="sr-only">
                  Target role
                </label>
                <Select
                  id={`level-role-${index}`}
                  value={level.target_role}
                  onChange={(e) => setLevel(index, { target_role: e.target.value })}
                >
                  <option value="">No role (use user ID)</option>
                  {COMMAND_ROLES.map((r) => (
                    <option key={r} value={r}>
                      {roleLabel(r as CommandRole)}
                    </option>
                  ))}
                </Select>
              </div>
              <div className="sm:col-span-2">
                <label htmlFor={`level-user-${index}`} className="sr-only">
                  Target user ID
                </label>
                <Input
                  id={`level-user-${index}`}
                  placeholder="Target user UUID (optional)"
                  value={level.target_user_id}
                  disabled={Boolean(level.target_role)}
                  onChange={(e) => setLevel(index, { target_user_id: e.target.value })}
                />
              </div>
              <div>
                <label htmlFor={`level-channel-${index}`} className="sr-only">
                  Channel
                </label>
                <Select
                  id={`level-channel-${index}`}
                  value={level.channel}
                  onChange={(e) => setLevel(index, { channel: e.target.value })}
                >
                  {ESCALATION_CHANNELS.map((c) => (
                    <option key={c} value={c}>
                      {c.replace('_', ' ')}
                    </option>
                  ))}
                </Select>
              </div>
              <div className="flex items-center gap-2">
                <label htmlFor={`level-timeout-${index}`} className="sr-only">
                  Timeout minutes
                </label>
                <Input
                  id={`level-timeout-${index}`}
                  type="number"
                  min={1}
                  placeholder="min"
                  value={level.timeout_minutes}
                  onChange={(e) => setLevel(index, { timeout_minutes: e.target.value })}
                />
                <button
                  type="button"
                  className="rounded p-1 text-slate-400 hover:bg-ink-700 hover:text-rose-300"
                  aria-label={`Remove level ${index + 1}`}
                  disabled={draft.levels.length <= 1}
                  onClick={() =>
                    setDraft((prev) => ({ ...prev, levels: prev.levels.filter((_, i) => i !== index) }))
                  }
                >
                  <Trash2 className="h-4 w-4" aria-hidden="true" />
                </button>
              </div>
            </li>
          ))}
        </ul>
        <Button
          variant="ghost"
          size="sm"
          className="mt-2"
          onClick={() =>
            setDraft((prev) => ({
              ...prev,
              levels: [...prev.levels, { ...EMPTY_LEVEL, target_role: prev.levels.at(-1)?.target_role ?? '' }],
            }))
          }
        >
          <Plus className="h-3.5 w-3.5" aria-hidden="true" />
          Add level
        </Button>
      </fieldset>

      <div className="flex justify-end gap-2">
        <Button variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        <Button variant="primary" loading={saving} disabled={draft.name.trim().length < 2} onClick={() => onSubmit(draft)}>
          Save policy
        </Button>
      </div>
    </div>
  );
}

function TemplateForm({
  initial,
  isNew,
  onCancel,
  onSubmit,
  saving,
}: {
  initial: {
    code: string;
    name: string;
    description: string;
    category: string;
    channel: string;
    subject_template: string;
    body_template: string;
    enabled: boolean;
  };
  isNew: boolean;
  onCancel: () => void;
  onSubmit: (draft: typeof initial) => void;
  saving: boolean;
}) {
  const [draft, setDraft] = useState(initial);
  const set = <K extends keyof typeof initial>(key: K, value: (typeof initial)[K]) =>
    setDraft((prev) => ({ ...prev, [key]: value }));
  return (
    <div className="mt-2 space-y-3 rounded-lg border border-ink-700 p-3">
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label="Code" htmlFor="tpl-code" hint="Used when generating drafts">
          <Input
            id="tpl-code"
            value={draft.code}
            disabled={!isNew}
            onChange={(e) => set('code', e.target.value)}
          />
        </Field>
        <Field label="Name" htmlFor="tpl-name" className="sm:col-span-2">
          <Input id="tpl-name" value={draft.name} onChange={(e) => set('name', e.target.value)} />
        </Field>
        <Field label="Category" htmlFor="tpl-category">
          <Select
            id="tpl-category"
            value={draft.category}
            onChange={(e) => set('category', e.target.value as CommunicationCategory)}
          >
            {CATEGORIES.map((c) => (
              <option key={c} value={c}>
                {c.replace(/_/g, ' ')}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Channel" htmlFor="tpl-channel">
          <Select
            id="tpl-channel"
            value={draft.channel}
            onChange={(e) => set('channel', e.target.value as CommunicationChannel)}
          >
            {CHANNELS.map((c) => (
              <option key={c} value={c}>
                {c.replace(/_/g, ' ')}
              </option>
            ))}
          </Select>
        </Field>
        <label className="inline-flex items-end gap-2 pb-2 text-xs text-slate-300">
          <input
            type="checkbox"
            className="h-4 w-4 rounded border-ink-600 bg-ink-900"
            checked={draft.enabled}
            onChange={(e) => set('enabled', e.target.checked)}
          />
          Enabled
        </label>
      </div>
      <Field label="Description" htmlFor="tpl-description">
        <Input
          id="tpl-description"
          value={draft.description}
          onChange={(e) => set('description', e.target.value)}
        />
      </Field>
      <Field label="Subject template" htmlFor="tpl-subject">
        <Input
          id="tpl-subject"
          value={draft.subject_template}
          onChange={(e) => set('subject_template', e.target.value)}
        />
      </Field>
      <Field label="Body template" htmlFor="tpl-body">
        <Textarea
          id="tpl-body"
          rows={5}
          value={draft.body_template}
          onChange={(e) => set('body_template', e.target.value)}
        />
      </Field>
      <div className="flex justify-end gap-2">
        <Button variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        <Button
          variant="primary"
          loading={saving}
          disabled={
            draft.code.trim().length < 2 ||
            draft.name.trim().length < 2 ||
            !draft.subject_template.trim() ||
            !draft.body_template.trim()
          }
          onClick={() => onSubmit(draft)}
        >
          Save template
        </Button>
      </div>
    </div>
  );
}

export default function CommandSettingsPage() {
  const { busy, error, notice, run, clear } = useAction();

  const [policies, setPolicies] = useState<EscalationPolicy[] | null>(null);
  const [templates, setTemplates] = useState<CommunicationTemplate[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<ApiError | null>(null);

  const [editingPolicyId, setEditingPolicyId] = useState<string | null>(null);
  const [creatingPolicy, setCreatingPolicy] = useState(false);
  const [editingTemplateId, setEditingTemplateId] = useState<string | null>(null);
  const [creatingTemplate, setCreatingTemplate] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const [p, t] = await Promise.all([commandApi.escalationPolicies(), commandApi.commsTemplates()]);
      setPolicies(p);
      setTemplates(t);
    } catch (err) {
      setLoadError(toApiError(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  if (loading && !policies && !templates) return <LoadingState label="Loading escalation policies and templates…" />;
  if (loadError && !policies && !templates) {
    return <ErrorNotice error={loadError} title="Could not load command settings" onRetry={() => void load()} />;
  }

  return (
    <div className="space-y-5">
      <PageHeader
        title="Escalation policies & communication templates"
        description="Policies decide when incidents escalate automatically. Templates draft consistent stakeholder communications from live incident data."
        actions={
          <Link to="/command" className="inline-flex items-center gap-1 text-xs text-sky-300 hover:text-sky-200">
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            Command Center
          </Link>
        }
      />

      <ActionFeedback error={error} notice={notice} onDismiss={clear} />

      <Panel
        title={`Escalation policies (${policies?.length ?? 0})`}
        description="Evaluated in priority order by the escalation scheduler and on demand from an incident workspace."
        actions={
          !creatingPolicy ? (
            <Button
              variant="secondary"
              size="sm"
              onClick={() => {
                setCreatingPolicy(true);
                setEditingPolicyId(null);
              }}
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              New policy
            </Button>
          ) : undefined
        }
      >
        {creatingPolicy && (
          <div className="mb-3">
            <PolicyForm
              initial={emptyPolicy()}
              saving={busy === 'create-policy'}
              onCancel={() => setCreatingPolicy(false)}
              onSubmit={(draft) =>
                void run(
                  'create-policy',
                  async () => {
                    await commandApi.createEscalationPolicy(payloadFromDraft(draft));
                    setCreatingPolicy(false);
                    await load();
                  },
                  'Escalation policy created',
                )
              }
            />
          </div>
        )}
        {!policies || policies.length === 0 ? (
          <EmptyState
            title="No escalation policies"
            description="Create a policy to escalate unacknowledged, unassigned or high-severity incidents automatically."
          />
        ) : (
          <ul className="space-y-2">
            {policies.map((policy) => (
              <li key={policy.id} className="rounded-lg border border-ink-700/70 bg-ink-850/60 p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={policy.enabled ? 'success' : 'neutral'}>{policy.enabled ? 'enabled' : 'disabled'}</Badge>
                  <span className="text-sm font-medium text-slate-100">{policy.name}</span>
                  <span className="text-[11px] text-slate-400">
                    priority {policy.priority} · match {policy.match_mode}
                  </span>
                  <div className="ml-auto flex flex-wrap gap-2">
                    {editingPolicyId !== policy.id && (
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => {
                          setEditingPolicyId(policy.id);
                          setCreatingPolicy(false);
                        }}
                      >
                        Edit
                      </Button>
                    )}
                    <Button
                      variant="ghost"
                      size="sm"
                      loading={busy === `toggle-policy-${policy.id}`}
                      disabled={busy !== null}
                      onClick={() =>
                        void run(
                          `toggle-policy-${policy.id}`,
                          async () => {
                            await commandApi.updateEscalationPolicy(policy.id, { enabled: !policy.enabled });
                            await load();
                          },
                          policy.enabled ? 'Policy disabled' : 'Policy enabled',
                        )
                      }
                    >
                      {policy.enabled ? 'Disable' : 'Enable'}
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      loading={busy === `delete-policy-${policy.id}`}
                      disabled={busy !== null}
                      onClick={() =>
                        void run(
                          `delete-policy-${policy.id}`,
                          async () => {
                            await commandApi.deleteEscalationPolicy(policy.id);
                            await load();
                          },
                          'Escalation policy deleted',
                        )
                      }
                    >
                      Delete
                    </Button>
                  </div>
                </div>
                {policy.description && <p className="mt-1 text-xs text-slate-300">{policy.description}</p>}
                <p className="mt-1 text-[11px] text-slate-400">
                  Conditions: {formatConditions(policy.conditions)} · updated {formatDateTime(policy.updated_at)}
                </p>
                <p className="mt-0.5 text-[11px] text-slate-400">
                  Levels:{' '}
                  {policy.levels
                    .map(
                      (l) =>
                        `L${l.level} ${l.target_role ? roleLabel(l.target_role) : l.target_user_id ?? '—'} via ${l.channel}${
                          l.timeout_minutes ? ` (${l.timeout_minutes}m)` : ''
                        }`,
                    )
                    .join(' → ') || 'none'}
                </p>
                {editingPolicyId === policy.id && (
                  <div className="mt-3">
                    <PolicyForm
                      initial={draftFromPolicy(policy)}
                      saving={busy === `save-policy-${policy.id}`}
                      onCancel={() => setEditingPolicyId(null)}
                      onSubmit={(draft) =>
                        void run(
                          `save-policy-${policy.id}`,
                          async () => {
                            await commandApi.updateEscalationPolicy(policy.id, payloadFromDraft(draft));
                            setEditingPolicyId(null);
                            await load();
                          },
                          'Escalation policy saved',
                        )
                      }
                    />
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </Panel>

      <Panel
        title={`Communication templates (${templates?.length ?? 0})`}
        description="Placeholders such as incident reference, title, severity and status are filled when a draft is generated."
        actions={
          !creatingTemplate ? (
            <Button
              variant="secondary"
              size="sm"
              onClick={() => {
                setCreatingTemplate(true);
                setEditingTemplateId(null);
              }}
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              New template
            </Button>
          ) : undefined
        }
      >
        <Notice tone="info">
          Templates on this deployment are managed here; system templates cannot be deleted, only edited or disabled.
        </Notice>
        {creatingTemplate && (
          <div className="mt-3">
            <TemplateForm
              isNew
              initial={{
                code: '',
                name: '',
                description: '',
                category: 'status_update',
                channel: 'email',
                subject_template: '',
                body_template: '',
                enabled: true,
              }}
              saving={busy === 'create-template'}
              onCancel={() => setCreatingTemplate(false)}
              onSubmit={(draft) =>
                void run(
                  'create-template',
                  async () => {
                    await commandApi.createCommsTemplate({
                      code: draft.code.trim(),
                      name: draft.name.trim(),
                      description: draft.description.trim(),
                      category: draft.category as CommunicationCategory,
                      channel: draft.channel as CommunicationChannel,
                      subject_template: draft.subject_template,
                      body_template: draft.body_template,
                      enabled: draft.enabled,
                    });
                    setCreatingTemplate(false);
                    await load();
                  },
                  'Communication template created',
                )
              }
            />
          </div>
        )}
        {!templates || templates.length === 0 ? (
          <div className="mt-3">
            <EmptyState
              title="No communication templates"
              description="Create a template so responders can generate consistent drafts in one click."
            />
          </div>
        ) : (
          <ul className="mt-3 space-y-2">
            {templates.map((tpl) => (
              <li key={tpl.id} className="rounded-lg border border-ink-700/70 bg-ink-850/60 p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={tpl.enabled ? 'success' : 'neutral'}>{tpl.enabled ? 'enabled' : 'disabled'}</Badge>
                  <Badge tone="info">{tpl.channel.replace(/_/g, ' ')}</Badge>
                  <Badge tone="neutral">{tpl.category.replace(/_/g, ' ')}</Badge>
                  {tpl.is_system && <Badge tone="accent">system</Badge>}
                  <span className="text-sm font-medium text-slate-100">{tpl.name}</span>
                  <span className="text-[11px] font-mono text-slate-500">{tpl.code}</span>
                  <div className="ml-auto flex flex-wrap gap-2">
                    {editingTemplateId !== tpl.id && (
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => {
                          setEditingTemplateId(tpl.id);
                          setCreatingTemplate(false);
                        }}
                      >
                        Edit
                      </Button>
                    )}
                    <Button
                      variant="ghost"
                      size="sm"
                      loading={busy === `toggle-template-${tpl.id}`}
                      disabled={busy !== null}
                      onClick={() =>
                        void run(
                          `toggle-template-${tpl.id}`,
                          async () => {
                            await commandApi.updateCommsTemplate(tpl.id, { enabled: !tpl.enabled });
                            await load();
                          },
                          tpl.enabled ? 'Template disabled' : 'Template enabled',
                        )
                      }
                    >
                      {tpl.enabled ? 'Disable' : 'Enable'}
                    </Button>
                    {!tpl.is_system && (
                      <Button
                        variant="ghost"
                        size="sm"
                        loading={busy === `delete-template-${tpl.id}`}
                        disabled={busy !== null}
                        onClick={() =>
                          void run(
                            `delete-template-${tpl.id}`,
                            async () => {
                              await commandApi.deleteCommsTemplate(tpl.id);
                              await load();
                            },
                            'Template deleted',
                          )
                        }
                      >
                        Delete
                      </Button>
                    )}
                  </div>
                </div>
                {tpl.description && <p className="mt-1 text-xs text-slate-300">{tpl.description}</p>}
                <p className="mt-1 text-[11px] text-slate-400">Subject: {tpl.subject_template}</p>
                {editingTemplateId === tpl.id && (
                  <TemplateForm
                    isNew={false}
                    initial={{
                      code: tpl.code,
                      name: tpl.name,
                      description: tpl.description,
                      category: tpl.category,
                      channel: tpl.channel,
                      subject_template: tpl.subject_template,
                      body_template: tpl.body_template,
                      enabled: tpl.enabled,
                    }}
                    saving={busy === `save-template-${tpl.id}`}
                    onCancel={() => setEditingTemplateId(null)}
                    onSubmit={(draft) =>
                      void run(
                        `save-template-${tpl.id}`,
                        async () => {
                          await commandApi.updateCommsTemplate(tpl.id, {
                            name: draft.name.trim(),
                            description: draft.description.trim(),
                            category: draft.category as CommunicationCategory,
                            channel: draft.channel as CommunicationChannel,
                            subject_template: draft.subject_template,
                            body_template: draft.body_template,
                            enabled: draft.enabled,
                          });
                          setEditingTemplateId(null);
                          await load();
                        },
                        'Communication template saved',
                      )
                    }
                  />
                )}
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </div>
  );
}

function formatConditions(conditions: Record<string, unknown>): string {
  const parts: string[] = [];
  if (Array.isArray(conditions.severities) && conditions.severities.length > 0) {
    parts.push(`severity in ${(conditions.severities as string[]).join(', ')}`);
  }
  if (conditions.unassigned) parts.push('unassigned');
  if (conditions.no_acknowledgement_minutes) parts.push(`no ack in ${conditions.no_acknowledgement_minutes}m`);
  if (conditions.unresolved_time_minutes) parts.push(`unresolved for ${conditions.unresolved_time_minutes}m`);
  if (conditions.slo_at_risk) parts.push('SLO at risk');
  if (conditions.failed_remediation) parts.push('failed remediation');
  if (conditions.repeated_failures) parts.push(`${conditions.repeated_failures} repeated failures`);
  return parts.length > 0 ? parts.join(', ') : 'none';
}
