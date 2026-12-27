import type { SweepResult } from '../api/types';
import { pluralize } from './format';

export function sweepSummary(result: SweepResult): string {
  if (result.skipped) {
    return `Sweep skipped${result.reason ? `: ${result.reason}` : '.'}`;
  }
  return `Sweep checked ${pluralize(result.services_checked, 'service')}: ${result.status_changes} status changes, ${pluralize(
    result.alerts_created,
    'alert',
  )} created, ${pluralize(result.alerts_resolved, 'alert')} resolved, ${pluralize(
    result.incidents_created,
    'incident',
  )} created.`;
}
