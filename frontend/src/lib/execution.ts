import type {
  ExecutionRunStatus,
  ExecutionStepStatus,
  RollbackStatus,
  VerificationStatus,
} from '../api/types';
import type { Tone } from '../components/ui';

export const EXECUTION_STAGES: ExecutionRunStatus[] = [
  'pending',
  'validating',
  'authorized',
  'executing',
  'verifying',
];

export const EXECUTION_STATUSES: ExecutionRunStatus[] = [
  'pending',
  'validating',
  'authorized',
  'executing',
  'verifying',
  'succeeded',
  'failed',
  'rolled_back',
  'cancelled',
  'timed_out',
  'rolling_back',
];

export const ACTIVE_RUN_STATUSES: ExecutionRunStatus[] = [
  'pending',
  'validating',
  'authorized',
  'executing',
  'verifying',
  'rolling_back',
];

export function isActiveRun(status: ExecutionRunStatus): boolean {
  return ACTIVE_RUN_STATUSES.includes(status);
}

export const RUN_STATUS_TONE: Record<ExecutionRunStatus, Tone> = {
  pending: 'neutral',
  validating: 'info',
  authorized: 'info',
  executing: 'accent',
  verifying: 'warning',
  succeeded: 'success',
  failed: 'danger',
  rolled_back: 'warning',
  cancelled: 'neutral',
  timed_out: 'danger',
  rolling_back: 'warning',
};

export const STEP_STATUS_TONE: Record<ExecutionStepStatus, Tone> = {
  pending: 'neutral',
  executing: 'accent',
  succeeded: 'success',
  failed: 'danger',
  timed_out: 'danger',
  skipped: 'neutral',
  rolled_back: 'warning',
};

export const ROLLBACK_STATUS_TONE: Record<RollbackStatus, Tone> = {
  not_available: 'neutral',
  available: 'warning',
  running: 'accent',
  completed: 'success',
  failed: 'danger',
};

export const VERIFICATION_TONE: Record<VerificationStatus, Tone> = {
  pending: 'neutral',
  passed: 'success',
  failed: 'danger',
  regressed: 'danger',
  inconclusive: 'warning',
};

export function statusLabel(value: string): string {
  return value
    .split('_')
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(' ');
}
