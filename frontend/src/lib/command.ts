import type {
  ActionItemPriority,
  ActionItemStatus,
  CommandRole,
  CommunicationCategory,
  CommunicationChannel,
  CommunicationStatus,
  DecisionStatus,
  EscalationStatus,
  HandoverStatus,
  PostmortemStatus,
  TimelineEventType,
  TimelineVisibility,
} from '../api/types';
import type { Tone } from '../components/ui';
import { titleCase } from './format';

export const ROLE_LABELS: Record<CommandRole, string> = {
  incident_commander: 'Incident Commander',
  deputy_commander: 'Deputy Commander',
  communications_lead: 'Communications Lead',
  technical_lead: 'Technical Lead',
  scribe: 'Scribe',
  liaison: 'Liaison',
  observer: 'Observer',
};

export const COMMAND_ROLES: CommandRole[] = [
  'incident_commander',
  'deputy_commander',
  'technical_lead',
  'communications_lead',
  'scribe',
  'liaison',
  'observer',
];

export const CRITICAL_ROLES: CommandRole[] = [
  'incident_commander',
  'deputy_commander',
  'technical_lead',
  'communications_lead',
  'scribe',
];

export const MANUAL_TIMELINE_TYPES: TimelineEventType[] = [
  'note',
  'decision',
  'link',
  'evidence',
  'communication',
  'external_update',
  'handover',
  'postmortem',
];

export const TIMELINE_FILTER_TYPES: TimelineEventType[] = [
  'incident_created',
  'status_changed',
  'severity_changed',
  'assignment_changed',
  'role_change',
  'note',
  'comment',
  'decision',
  'escalation',
  'communication',
  'external_update',
  'handover',
  'postmortem',
  'link',
  'evidence',
  'investigation',
  'rca',
  'remediation',
  'execution',
  'recovery',
  'system',
];

export const VISIBILITIES: TimelineVisibility[] = ['internal', 'responders', 'stakeholders', 'public'];

export const CHANNELS: CommunicationChannel[] = ['email', 'status_page', 'slack', 'sms', 'webhook', 'internal'];
export const CATEGORIES: CommunicationCategory[] = [
  'initial_notice',
  'status_update',
  'stakeholder_update',
  'technical_update',
  'resolution',
  'post_incident',
];

export function roleLabel(role: string): string {
  return ROLE_LABELS[role as CommandRole] ?? titleCase(role);
}

export function eventTypeLabel(type: string): string {
  return titleCase(type);
}

export function visibilityLabel(visibility: string): string {
  return titleCase(visibility);
}

const ESCALATION_TONE: Record<EscalationStatus, Tone> = {
  open: 'danger',
  acknowledged: 'warning',
  resolved: 'success',
  exhausted: 'orange',
  cancelled: 'neutral',
};

export function escalationTone(status: string): Tone {
  return ESCALATION_TONE[status as EscalationStatus] ?? 'neutral';
}

const COMM_TONE: Record<CommunicationStatus, Tone> = {
  draft: 'neutral',
  pending_approval: 'warning',
  approved: 'info',
  rejected: 'danger',
  sent: 'success',
  cancelled: 'neutral',
};

export function commTone(status: string): Tone {
  return COMM_TONE[status as CommunicationStatus] ?? 'neutral';
}

const DECISION_TONE: Record<DecisionStatus, Tone> = {
  proposed: 'warning',
  accepted: 'success',
  rejected: 'danger',
  superseded: 'neutral',
};

export function decisionTone(status: string): Tone {
  return DECISION_TONE[status as DecisionStatus] ?? 'neutral';
}

const HANDOVER_TONE: Record<HandoverStatus, Tone> = {
  pending: 'warning',
  accepted: 'success',
  rejected: 'danger',
  cancelled: 'neutral',
};

export function handoverTone(status: string): Tone {
  return HANDOVER_TONE[status as HandoverStatus] ?? 'neutral';
}

const POSTMORTEM_TONE: Record<PostmortemStatus, Tone> = {
  draft: 'neutral',
  in_review: 'warning',
  approved: 'info',
  published: 'success',
};

export function postmortemTone(status: string): Tone {
  return POSTMORTEM_TONE[status as PostmortemStatus] ?? 'neutral';
}

const ACTION_TONE: Record<ActionItemStatus, Tone> = {
  open: 'warning',
  in_progress: 'info',
  completed: 'success',
  cancelled: 'neutral',
};

export function actionTone(status: string): Tone {
  return ACTION_TONE[status as ActionItemStatus] ?? 'neutral';
}

const PRIORITY_TONE: Record<ActionItemPriority, Tone> = {
  low: 'info',
  medium: 'amber',
  high: 'orange',
  critical: 'danger',
};

export function priorityTone(priority: string): Tone {
  return PRIORITY_TONE[priority as ActionItemPriority] ?? 'neutral';
}

export function formatAge(createdAt: string, now: number): string {
  const started = new Date(createdAt).getTime();
  if (Number.isNaN(started)) return '—';
  const minutes = Math.max(0, Math.floor((now - started) / 60000));
  if (minutes < 60) return `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (hours < 24) return `${hours}h ${rest}m`;
  return `${Math.floor(hours / 24)}d ${hours % 24}h`;
}

export function errorMessage(error: unknown): string {
  if (!error) return '';
  if (error instanceof Error) return error.message;
  return String(error);
}
