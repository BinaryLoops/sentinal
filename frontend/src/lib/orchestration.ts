import type { Tone } from '../components/ui';
import type { WorkflowDecision, WorkflowRun, WorkflowRunStatus, WorkflowState } from '../api/types';

export const WORKFLOW_STATE_LABELS: Record<WorkflowState, string> = {
  detected: 'Detected',
  triaging: 'Triaging',
  investigating: 'Investigating',
  root_cause_identified: 'Root cause identified',
  planning: 'Planning',
  awaiting_approval: 'Awaiting approval',
  approved: 'Approved',
  executing: 'Executing',
  verifying: 'Verifying',
  resolved: 'Resolved',
  closed: 'Closed',
  failed: 'Failed',
  escalated: 'Escalated',
  cancelled: 'Cancelled',
};

export const WORKFLOW_STATE_TONES: Record<WorkflowState, Tone> = {
  detected: 'neutral',
  triaging: 'info',
  investigating: 'info',
  root_cause_identified: 'accent',
  planning: 'info',
  awaiting_approval: 'amber',
  approved: 'accent',
  executing: 'info',
  verifying: 'info',
  resolved: 'success',
  closed: 'success',
  failed: 'danger',
  escalated: 'orange',
  cancelled: 'neutral',
};

export const WORKFLOW_STATUS_LABELS: Record<WorkflowRunStatus, string> = {
  active: 'Active',
  completed: 'Completed',
  failed: 'Failed',
  escalated: 'Escalated',
  cancelled: 'Cancelled',
};

export const WORKFLOW_STATUS_TONES: Record<WorkflowRunStatus, Tone> = {
  active: 'info',
  completed: 'success',
  failed: 'danger',
  escalated: 'orange',
  cancelled: 'neutral',
};

export const ACTIVE_PIPELINE: WorkflowState[] = [
  'detected',
  'triaging',
  'investigating',
  'root_cause_identified',
  'planning',
  'awaiting_approval',
  'approved',
  'executing',
  'verifying',
  'resolved',
  'closed',
];

export function isTerminalState(state: WorkflowState): boolean {
  return state === 'closed' || state === 'failed' || state === 'escalated' || state === 'cancelled';
}

export function decisionReasons(decision: WorkflowDecision | null | undefined): string[] {
  if (!decision || !Array.isArray(decision.reasons)) return [];
  return decision.reasons.filter((reason): reason is string => typeof reason === 'string' && reason.length > 0);
}

export function visitedStates(run: WorkflowRun): WorkflowState[] {
  const states: WorkflowState[] = [];
  for (const transition of run.timeline ?? []) {
    if (transition.from_state && !states.includes(transition.from_state)) states.push(transition.from_state);
    if (!states.includes(transition.to_state)) states.push(transition.to_state);
  }
  if (states.length === 0) states.push(run.state);
  return states;
}

export function formatSeconds(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return '—';
  if (seconds < 1) return `${Math.round(seconds * 1000)} ms`;
  if (seconds < 60) return `${seconds.toFixed(seconds < 10 ? 1 : 0)} s`;
  const minutes = Math.floor(seconds / 60);
  const rest = Math.round(seconds % 60);
  if (minutes < 60) return `${minutes}m ${rest}s`;
  const hours = Math.floor(minutes / 60);
  return `${hours}h ${minutes % 60}m`;
}

export function formatRate(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—';
  return `${Math.round(value * 100)}%`;
}

export function formatAction(action: string): string {
  return action
    .split('_')
    .map((part) => (part.length ? part.charAt(0).toUpperCase() + part.slice(1) : part))
    .join(' ');
}

export function humanizeReason(token: string | null | undefined): string {
  if (!token) return '';
  return formatAction(token);
}
