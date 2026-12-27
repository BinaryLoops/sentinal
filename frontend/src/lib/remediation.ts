import type {
  RemediationApprovalStatus,
  RemediationPlanStatus,
  RemediationPolicyDecision,
  RemediationRiskLevel,
} from '../api/types';
import type { Tone } from '../components/ui';

export const RISK_TONE: Record<RemediationRiskLevel, Tone> = {
  low: 'success',
  medium: 'warning',
  high: 'orange',
  critical: 'danger',
};

const PLAN_STATUS_TONE: Record<RemediationPlanStatus, Tone> = {
  pending_approval: 'amber',
  approved: 'info',
  rejected: 'danger',
  expired: 'neutral',
  cancelled: 'neutral',
  superseded: 'neutral',
  executing: 'accent',
  executed: 'success',
  failed: 'danger',
  blocked: 'danger',
};

export function planStatusTone(status: RemediationPlanStatus): Tone {
  return PLAN_STATUS_TONE[status] ?? 'neutral';
}

const APPROVAL_STATUS_TONE: Record<RemediationApprovalStatus, Tone> = {
  pending: 'amber',
  approved: 'success',
  rejected: 'danger',
  expired: 'neutral',
  cancelled: 'neutral',
  superseded: 'neutral',
};

export function approvalStatusTone(status: RemediationApprovalStatus): Tone {
  return APPROVAL_STATUS_TONE[status] ?? 'neutral';
}

export function policyDecisionTone(decision: RemediationPolicyDecision['decision']): Tone {
  if (decision === 'deny') return 'danger';
  if (decision === 'require_approval') return 'amber';
  return 'success';
}

export function newIdempotencyKey(prefix: string): string {
  const random =
    typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  return `${prefix}-${random}`;
}

export function formatParameterValue(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'boolean') return value ? 'true' : 'false';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

export const REMEDIATION_STATUSES: RemediationPlanStatus[] = [
  'pending_approval',
  'approved',
  'executing',
  'executed',
  'failed',
  'blocked',
  'rejected',
  'cancelled',
  'expired',
  'superseded',
];

export const REMEDIATION_RISK_LEVELS: RemediationRiskLevel[] = ['low', 'medium', 'high', 'critical'];
