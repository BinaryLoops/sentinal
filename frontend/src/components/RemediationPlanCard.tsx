import { useState } from 'react';
import { Link } from 'react-router-dom';
import {
  CheckCircle2,
  CircleAlert,
  History,
  Play,
  ShieldCheck,
  Wrench,
  XCircle,
} from 'lucide-react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { remediationApi } from '../api/endpoints';
import type { RemediationAuditEntry, RemediationPlan } from '../api/types';
import {
  approvalStatusTone,
  formatParameterValue,
  planStatusTone,
  policyDecisionTone,
  RISK_TONE,
} from '../lib/remediation';
import { formatDateTime, titleCase } from '../lib/format';
import { Badge, Button, ErrorNotice, Textarea } from './ui';

interface RemediationPlanCardProps {
  plan: RemediationPlan;
  busyAction?: string | null;
  error?: ApiError | null;
  onApprove?: (plan: RemediationPlan, note: string) => void;
  onReject?: (plan: RemediationPlan, note: string) => void;
  onCancel?: (plan: RemediationPlan) => void;
  onExecute?: (plan: RemediationPlan) => void;
  executeLabel?: string;
  showIncidentLink?: boolean;
  incidentReference?: string | null;
}

function AiProposalBlock({ plan }: { plan: RemediationPlan }) {
  const proposal = plan.ai_proposal;
  if (!proposal) return null;
  const status = String(proposal.status ?? 'unknown');
  const errors = Array.isArray(proposal.errors) ? (proposal.errors as { message?: string; field?: string }[]) : [];
  return (
    <div className="rounded-lg border border-ink-600 bg-ink-950/50 p-3 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold text-slate-200">AI proposal</span>
        <Badge tone={status === 'accepted' ? 'success' : status === 'rejected' ? 'danger' : 'warning'}>
          {status}
        </Badge>
      </div>
      {status === 'accepted' && (
        <p className="mt-1.5 text-slate-400">
          The proposal passed catalog, target scope, parameter and evidence validation, then went through the
          same risk scoring and policy evaluation as a deterministic plan.
        </p>
      )}
      {typeof proposal.error === 'string' && <p className="mt-1.5 text-slate-400">{proposal.error}</p>}
      {status === 'rejected' && (
        <div className="mt-1.5 text-slate-400">
          <p className="text-rose-200">
            The AI proposal was rejected and the deterministic planner was used instead.
          </p>
          {errors.length > 0 && (
            <ul className="mt-1 list-disc space-y-0.5 pl-4 text-rose-200">
              {errors.map((err, index) => (
                <li key={index}>
                  {err.field ? <span className="font-mono text-[11px]">{err.field}</span> : null}{' '}
                  {err.message}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

export default function RemediationPlanCard({
  plan,
  busyAction = null,
  error = null,
  onApprove,
  onReject,
  onCancel,
  onExecute,
  executeLabel = 'Run controlled execution',
  showIncidentLink = false,
  incidentReference = null,
}: RemediationPlanCardProps) {
  const [note, setNote] = useState('');
  const [auditOpen, setAuditOpen] = useState(false);
  const [auditLoading, setAuditLoading] = useState(false);
  const [auditError, setAuditError] = useState<ApiError | null>(null);
  const [auditEntries, setAuditEntries] = useState<RemediationAuditEntry[] | null>(null);
  const busy = Boolean(busyAction);
  const pending = plan.status === 'pending_approval' && plan.approval?.status === 'pending';
  const canExecute = plan.status === 'approved';
  const canCancel = plan.status === 'pending_approval' || plan.status === 'approved';

  async function toggleAudit() {
    if (auditOpen) {
      setAuditOpen(false);
      return;
    }
    setAuditOpen(true);
    if (auditEntries) return;
    setAuditLoading(true);
    setAuditError(null);
    try {
      const entries = await remediationApi.planAudit(plan.id);
      setAuditEntries(entries);
    } catch (caught) {
      setAuditError(toApiError(caught));
    } finally {
      setAuditLoading(false);
    }
  }

  const reasons = plan.policy_decision?.reasons ?? [];
  const decision = plan.policy_decision?.decision ?? 'deny';
  const executions = plan.executions ?? [];

  return (
    <article className="rounded-xl border border-ink-600 bg-ink-900/60 p-4" aria-label={`Plan ${plan.reference}`}>
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-xs text-accent-400">{plan.reference}</span>
            <Badge tone={planStatusTone(plan.status)}>{titleCase(plan.status)}</Badge>
            <Badge tone={RISK_TONE[plan.risk_level]}>
              {plan.risk_level.toUpperCase()} risk · {Math.round(plan.risk_score)}/100
            </Badge>
            <Badge tone={plan.source === 'ai' ? 'accent' : 'neutral'}>
              {plan.source === 'ai' ? 'AI proposal' : 'Deterministic'}
            </Badge>
            {plan.approval && (
              <Badge tone={approvalStatusTone(plan.approval.status)}>
                Approval {plan.approval.status}
              </Badge>
            )}
          </div>
          <h3 className="mt-2 text-sm font-semibold text-slate-100">{plan.title}</h3>
          <p className="mt-1 text-xs leading-relaxed text-slate-400">{plan.summary}</p>
        </div>
        {showIncidentLink && (
          <Link
            to={`/incidents/${plan.incident_id}`}
            className="shrink-0 rounded-lg border border-ink-600 px-2.5 py-1.5 text-xs text-slate-200 hover:bg-ink-800"
          >
            {incidentReference ?? 'Open incident'}
          </Link>
        )}
      </header>

      <dl className="mt-3 grid gap-2 text-xs sm:grid-cols-2 lg:grid-cols-3">
        <div>
          <dt className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">Hypothesis</dt>
          <dd className="mt-0.5 text-slate-200">
            {plan.root_cause_hypothesis ?? 'No leading hypothesis'}
            {plan.hypothesis_confidence !== null && (
              <span className="text-slate-400"> · confidence {Math.round(plan.hypothesis_confidence * 100)}%</span>
            )}
          </dd>
        </div>
        <div>
          <dt className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">Targets</dt>
          <dd className="mt-0.5 flex flex-wrap gap-1">
            {plan.target_resources.length === 0 && <span className="text-slate-400">None</span>}
            {plan.target_resources.map((target) => (
              <span
                key={`${target.kind}-${target.id}`}
                className="rounded bg-ink-800 px-1.5 py-0.5 font-mono text-[11px] text-slate-200"
              >
                {target.kind}:{target.name}
                {target.environment ? ` (${target.environment})` : ''}
              </span>
            ))}
          </dd>
        </div>
        <div>
          <dt className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">Expires</dt>
          <dd className="mt-0.5 text-slate-200">{formatDateTime(plan.expires_at)}</dd>
        </div>
      </dl>

      {error && <div className="mt-3"><ErrorNotice error={error} title="Action failed" /></div>}

      {plan.validation_errors.length > 0 && (
        <div className="mt-3 rounded-lg border border-rose-500/30 bg-rose-500/[0.06] p-3 text-xs text-rose-200">
          <p className="font-semibold">Validation issues</p>
          <ul className="mt-1 list-disc space-y-0.5 pl-4">
            {plan.validation_errors.map((item, index) => (
              <li key={index}>{String((item as { message?: string }).message ?? JSON.stringify(item))}</li>
            ))}
          </ul>
        </div>
      )}

      <AiProposalBlock plan={plan} />

      <section className="mt-4" aria-label="Actions">
        <h4 className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
          <Wrench className="h-3.5 w-3.5" aria-hidden="true" /> Actions ({plan.actions.length})
        </h4>
        {plan.actions.length === 0 ? (
          <p className="mt-1.5 text-xs text-slate-400">
            No safe action was derived from the available evidence. A human investigation is required.
          </p>
        ) : (
          <ol className="mt-2 space-y-2.5">
            {plan.actions.map((action) => (
              <li key={action.id} className="rounded-lg border border-ink-700 bg-ink-950/40 p-3 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-slate-400">#{action.sequence}</span>
                  <span className="font-semibold text-slate-100">{titleCase(action.action_type)}</span>
                  <span className="font-mono text-accent-400">{action.target_name}</span>
                  <Badge tone={RISK_TONE[action.risk_level]}>
                    {action.risk_level} · {Math.round(action.risk_score)}
                  </Badge>
                  <Badge tone={action.reversible ? 'success' : 'warning'}>
                    {action.reversible ? 'Reversible' : 'Irreversible'}
                  </Badge>
                  <Badge tone={action.data_loss_potential === 'none' ? 'neutral' : 'warning'}>
                    Data loss: {action.data_loss_potential}
                  </Badge>
                  <Badge tone="neutral">Availability: {action.availability_impact}</Badge>
                  {action.maintenance_required && <Badge tone="amber">Maintenance</Badge>}
                  <Badge tone={action.status === 'executed' ? 'success' : action.status === 'failed' ? 'danger' : 'neutral'}>
                    {titleCase(action.status)}
                  </Badge>
                </div>
                <p className="mt-1.5 text-slate-300">{action.rationale}</p>
                <dl className="mt-1.5 flex flex-wrap gap-x-3 gap-y-1">
                  {Object.entries(action.parameters).map(([key, value]) => (
                    <div key={key} className="flex items-center gap-1">
                      <dt className="text-slate-400">{key}:</dt>
                      <dd className="font-mono text-slate-200">{formatParameterValue(value)}</dd>
                    </div>
                  ))}
                </dl>
                {(action.risk_explanation?.factors?.length ?? 0) > 0 && (
                  <details className="mt-1.5">
                    <summary className="cursor-pointer text-[11px] font-medium text-slate-400 hover:text-slate-200">
                      Risk explanation ({action.risk_explanation?.factors?.length ?? 0} factors)
                    </summary>
                    <ul className="mt-1 space-y-0.5 text-[11px] text-slate-400">
                      {(action.risk_explanation?.factors ?? []).map((factor, index) => (
                        <li key={index}>
                          <span className="font-mono text-slate-300">
                            {factor.factor} +{factor.points}
                          </span>{' '}
                          — {factor.explanation}
                        </li>
                      ))}
                    </ul>
                  </details>
                )}
                {action.result && (
                  <p className="mt-1.5 text-slate-300">
                    Result: {String(action.result.message ?? action.result.error ?? 'completed')}
                  </p>
                )}
              </li>
            ))}
          </ol>
        )}
      </section>

      <section className="mt-4 rounded-lg border border-ink-700 bg-ink-950/40 p-3 text-xs" aria-label="Policy decision">
        <div className="flex flex-wrap items-center gap-2">
          <ShieldCheck className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
          <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">Policy decision</span>
          <Badge tone={policyDecisionTone(decision)}>{titleCase(decision)}</Badge>
          {plan.policy_decision?.policy_name && (
            <span className="text-slate-400">by {plan.policy_decision.policy_name}</span>
          )}
        </div>
        {reasons.length > 0 ? (
          <ul className="mt-1.5 list-disc space-y-0.5 pl-4 text-slate-300">
            {reasons.map((reason, index) => (
              <li key={index}>{reason.message}</li>
            ))}
          </ul>
        ) : (
          <p className="mt-1.5 text-slate-400">Allowed by policy; no approval requirement was triggered.</p>
        )}
        {plan.policy_decision?.approver_roles?.length > 0 && pending && (
          <p className="mt-1.5 text-slate-400">
            Approver roles: <span className="text-slate-200">{plan.policy_decision.approver_roles.join(', ')}</span>
            {' · '}self-approval {plan.policy_decision.allow_self_approval ? 'allowed' : 'not allowed'}
          </p>
        )}
        {plan.policy_decision?.checks?.length > 0 && (
          <details className="mt-1.5">
            <summary className="cursor-pointer text-[11px] font-medium text-slate-400 hover:text-slate-200">
              All policy checks ({plan.policy_decision.checks.length})
            </summary>
            <ul className="mt-1 space-y-0.5 text-[11px] text-slate-400">
              {plan.policy_decision.checks.map((check, index) => (
                <li key={index}>
                  <span className="font-mono text-slate-300">{check.rule}</span> [{check.outcome}] — {check.message}
                </li>
              ))}
            </ul>
          </details>
        )}
      </section>

      {plan.approval && (
        <section className="mt-3 rounded-lg border border-ink-700 bg-ink-950/40 p-3 text-xs" aria-label="Approval">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">Approval</span>
            <Badge tone={approvalStatusTone(plan.approval.status)}>{titleCase(plan.approval.status)}</Badge>
          </div>
          <p className="mt-1.5 text-slate-400">
            Requested by {plan.approval.requested_by_email || 'system'} · {formatDateTime(plan.approval.requested_at)}
            {plan.approval.approver_email && (
              <>
                {' '}· decided by {plan.approval.approver_email} {formatDateTime(plan.approval.decided_at)}
              </>
            )}
          </p>
          {plan.approval.decision_note && (
            <p className="mt-1 text-slate-300">Note: {plan.approval.decision_note}</p>
          )}
          <details className="mt-1.5">
            <summary className="cursor-pointer text-[11px] font-medium text-slate-400 hover:text-slate-200">
              Expected impact and rollback plan
            </summary>
            <div className="mt-1 space-y-2 text-slate-300">
              {plan.expected_outcomes.length > 0 && (
                <ul className="list-disc space-y-0.5 pl-4">
                  {plan.expected_outcomes.map((outcome, index) => <li key={index}>{outcome}</li>)}
                </ul>
              )}
              <p className="text-slate-400">
                Rollback: {(plan.rollback_strategy?.steps ?? []).length} step(s),{' '}
                {plan.rollback_strategy?.fully_reversible ? 'fully reversible' : 'manual review required'}
              </p>
            </div>
          </details>
          {pending && (onApprove || onReject) && (
            <div className="mt-3 space-y-2">
              <label htmlFor={`decision-note-${plan.id}`} className="block text-[11px] font-medium text-slate-400">
                Decision note
              </label>
              <Textarea
                id={`decision-note-${plan.id}`}
                value={note}
                onChange={(event) => setNote(event.target.value)}
                maxLength={1000}
                placeholder="Optional note recorded in the approval audit trail"
                className="min-h-[60px]"
              />
              <div className="flex flex-wrap gap-2">
                {onApprove && (
                  <Button
                    variant="primary"
                    size="sm"
                    loading={busyAction === 'approve'}
                    disabled={busy}
                    onClick={() => onApprove(plan, note)}
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" /> Approve plan
                  </Button>
                )}
                {onReject && (
                  <Button
                    variant="danger"
                    size="sm"
                    loading={busyAction === 'reject'}
                    disabled={busy}
                    onClick={() => onReject(plan, note)}
                  >
                    <XCircle className="h-3.5 w-3.5" aria-hidden="true" /> Reject plan
                  </Button>
                )}
              </div>
            </div>
          )}
        </section>
      )}

      {plan.status === 'approved' && !plan.approval && plan.decision_note && (
        <p className="mt-3 text-xs text-slate-400">{plan.decision_note}</p>
      )}

      {(canExecute && onExecute) || canCancel ? (
        <div className="mt-3 flex flex-wrap gap-2">
          {canExecute && onExecute && (
            <Button
              variant="primary"
              size="sm"
              loading={busyAction === 'execute'}
              disabled={busy}
              onClick={() => onExecute(plan)}
            >
              <Play className="h-3.5 w-3.5" aria-hidden="true" /> {executeLabel}
            </Button>
          )}
          {canCancel && onCancel && (
            <Button
              variant="secondary"
              size="sm"
              loading={busyAction === 'cancel'}
              disabled={busy}
              onClick={() => onCancel(plan)}
            >
              Cancel plan
            </Button>
          )}
        </div>
      ) : null}

      {executions.length > 0 && (
        <section className="mt-3 text-xs" aria-label="Execution results">
          <h4 className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            Execution results ({executions.length})
          </h4>
          <ul className="mt-1.5 space-y-1">
            {executions.map((execution) => (
              <li
                key={execution.id}
                className="flex flex-wrap items-center gap-2 rounded-lg border border-ink-700 bg-ink-950/40 px-2.5 py-1.5"
              >
                <Badge tone={execution.status === 'succeeded' ? 'success' : 'danger'}>
                  {execution.status}
                </Badge>
                <span className="font-mono text-slate-300">{execution.adapter}</span>
                {execution.simulated && <Badge tone="info">Simulated</Badge>}
                <span className="text-slate-400">{formatDateTime(execution.finished_at ?? execution.started_at)}</span>
                {execution.error_message && <span className="text-rose-200">{execution.error_message}</span>}
                {typeof execution.output?.message === 'string' && (
                  <span className="text-slate-300">{execution.output.message as string}</span>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      <div className="mt-3 grid gap-3 text-xs sm:grid-cols-2">
        {plan.expected_outcomes.length > 0 && (
          <div>
            <h4 className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">Expected outcomes</h4>
            <ul className="mt-1 list-disc space-y-0.5 pl-4 text-slate-300">
              {plan.expected_outcomes.map((outcome, index) => <li key={index}>{outcome}</li>)}
            </ul>
          </div>
        )}
        {plan.preconditions.length > 0 && (
          <div>
            <h4 className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">Preconditions</h4>
            <ul className="mt-1 space-y-0.5 text-slate-300">
              {plan.preconditions.map((precondition, index) => (
                <li key={index} className="flex items-start gap-1.5">
                  {precondition.verified ? (
                    <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-300" aria-label="verified" />
                  ) : (
                    <CircleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-300" aria-label="verify manually" />
                  )}
                  <span>{precondition.description}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>

      {plan.evidence_refs.length > 0 && (
        <details className="mt-3 text-xs">
          <summary className="cursor-pointer text-[11px] font-medium text-slate-400 hover:text-slate-200">
            Evidence and knowledge references ({plan.evidence_refs.length})
          </summary>
          <ul className="mt-1.5 space-y-1 text-slate-400">
            {plan.evidence_refs.map((ref, index) => (
              <li key={`${ref.type}-${ref.id}-${index}`} className="rounded border border-ink-700 px-2 py-1">
                <span className="font-mono text-[11px] text-accent-400">{ref.type}</span>{' '}
                <span className="font-mono text-[11px]">{ref.id}</span>
                {(ref.title || ref.summary || ref.snippet) && (
                  <span> — {ref.title || ref.summary || ref.snippet}</span>
                )}
              </li>
            ))}
          </ul>
        </details>
      )}

      <div className="mt-3">
        <Button size="sm" variant="ghost" onClick={() => void toggleAudit()} aria-expanded={auditOpen}>
          <History className="h-3.5 w-3.5" aria-hidden="true" /> {auditOpen ? 'Hide audit trail' : 'View audit trail'}
        </Button>
        {auditOpen && (
          <div className="mt-2 text-xs">
            {auditLoading && <p className="text-slate-400">Loading audit trail…</p>}
            {auditError && <ErrorNotice error={auditError} title="Could not load audit trail" />}
            {auditEntries && (
              <ul className="space-y-1">
                {auditEntries.map((entry) => (
                  <li key={entry.id} className="rounded border border-ink-700 bg-ink-950/40 px-2.5 py-1.5">
                    <span className="font-mono text-slate-300">{entry.action}</span>
                    <span className="text-slate-400">
                      {' '}by {entry.actor_email} · {formatDateTime(entry.created_at)}
                    </span>
                    {typeof entry.details.note === 'string' && entry.details.note && (
                      <span className="block text-slate-400">Note: {entry.details.note}</span>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>
    </article>
  );
}
