import { describe, expect, it } from 'vitest';

import {
  formatDateTime,
  formatPercent,
  formatRelative,
  formatResponseTime,
  pluralize,
  titleCase,
} from './format';

describe('formatRelative', () => {
  const now = Date.parse('2026-12-23T12:00:00Z');

  it('returns "never" when there is no timestamp', () => {
    expect(formatRelative(null, now)).toBe('never');
    expect(formatRelative(undefined, now)).toBe('never');
  });

  it('treats anything under 45 seconds as "just now"', () => {
    expect(formatRelative('2026-12-23T12:00:00Z', now)).toBe('just now');
    expect(formatRelative('2026-12-23T11:59:44Z', now)).toBe('just now');
  });

  it('switches to minutes at 45 seconds', () => {
    expect(formatRelative('2026-12-23T11:59:15Z', now)).toBe('1 min ago');
    expect(formatRelative('2026-12-23T11:01:00Z', now)).toBe('59 min ago');
  });

  it('switches to hours at 60 minutes and days at 24 hours', () => {
    expect(formatRelative('2026-12-23T11:00:00Z', now)).toBe('1 h ago');
    expect(formatRelative('2026-12-22T12:30:00Z', now)).toBe('23 h ago');
    expect(formatRelative('2026-12-22T12:00:00Z', now)).toBe('1 d ago');
    expect(formatRelative('2026-12-21T00:00:00Z', now)).toBe('2 d ago');
  });

  it('does not show negative ages for future timestamps', () => {
    expect(formatRelative('2026-12-23T12:05:00Z', now)).toBe('just now');
  });
});

describe('formatDateTime', () => {
  it('formats a timestamp with the month, day and 24-hour time', () => {
    expect(formatDateTime('2026-12-23T17:31:00Z')).toMatch(/^Dec 2[34], \d{2}:\d{2}$/);
  });

  it('returns an em dash for missing or invalid values', () => {
    expect(formatDateTime(null)).toBe('—');
    expect(formatDateTime('not-a-date')).toBe('—');
  });
});

describe('small formatting helpers', () => {
  it('formats response times in milliseconds and seconds', () => {
    expect(formatResponseTime(0)).toBe('0 ms');
    expect(formatResponseTime(850)).toBe('850 ms');
    expect(formatResponseTime(1000)).toBe('1.0 s');
    expect(formatResponseTime(1543)).toBe('1.5 s');
    expect(formatResponseTime(null)).toBe('—');
  });

  it('pluralizes counts at the 0 / 1 / many boundaries', () => {
    expect(pluralize(0, 'alert')).toBe('0 alerts');
    expect(pluralize(1, 'alert')).toBe('1 alert');
    expect(pluralize(2, 'alert')).toBe('2 alerts');
    expect(pluralize(2, 'service', 'services')).toBe('2 services');
  });

  it('calculates percentages and guards total zero', () => {
    expect(formatPercent(1, 4)).toBe('25%');
    expect(formatPercent(1, 3)).toBe('33%');
    expect(formatPercent(0, 0)).toBe('0%');
  });

  it('turns snake_case identifiers into readable labels', () => {
    expect(titleCase('placeholder_requested')).toBe('Placeholder requested');
    expect(titleCase('healthy')).toBe('Healthy');
  });
});
