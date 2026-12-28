import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import SREPage from './SREPage';
import SLODetailPage from './SLODetailPage';

function fakeResponse(status: number, body?: unknown): Response {
  const text = body === undefined ? '' : JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => text,
  } as Response;
}

function mockApi(routes: Record<string, unknown>) {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost');
    const method = (init?.method ?? 'GET').toUpperCase();
    const path = url.pathname.replace(/^\/api\/v1/, '');
    const body = routes[`${method} ${path}`];
    if (body === undefined) {
      return fakeResponse(404, { error: { code: 'not_found', message: `No mock for ${method} ${path}` } });
    }
    return fakeResponse(200, body);
  });
}

const overview = {
  totals: {
    active_slos: 2,
    healthy: 1,
    warning: 1,
    critical: 0,
    exhausted: 0,
    insufficient_data: 0,
    firing_alerts: 1,
    pending_alerts: 0,
  },
  by_status: { healthy: 1, warning: 1 },
  slos_at_risk: [
    {
      slo: {
        id: 'slo-1',
        name: 'Checkout availability',
        service_id: 'svc-1',
        service_name: 'Checkout',
        sli_type: 'availability',
        data_source: 'service_checks',
        target_percent: 99.9,
        window_days: 30,
        last_status: 'warning',
        last_budget_remaining_percent: 20,
      },
      status: 'warning',
      sli_percent: 99.85,
      budget_remaining_percent: 20,
      burn_rate: 2.5,
      burn_classification: 'moderate',
      data_quality_status: 'ok',
      as_of: '2026-12-27T12:00:00Z',
    },
  ],
  alerts: [
    {
      id: 'alert-1',
      slo_id: 'slo-1',
      slo_name: 'Checkout availability',
      service_name: 'Checkout',
      rule: 'slow_burn',
      severity: 'warning',
      status: 'firing',
      threshold: 6,
      short_burn_rate: 7,
      long_burn_rate: 6.5,
      max_burn_rate: 7,
      message: 'Slow burn exceeded',
      first_triggered_at: '2026-12-27T11:00:00Z',
      last_evaluated_at: '2026-12-27T12:00:00Z',
      linked_alert_id: null,
      linked_incident_id: null,
    },
  ],
  incident_impacts: [],
};

const detail = {
  slo: {
    id: 'slo-1',
    organization_id: 'org-1',
    service_id: 'svc-1',
    telemetry_target_id: null,
    name: 'Checkout availability',
    description: '',
    sli_type: 'availability',
    data_source: 'service_checks',
    metric_name: null,
    metric_comparator: null,
    threshold_value: null,
    threshold_unit: null,
    target_percent: 99.9,
    window_days: 30,
    evaluation_interval_seconds: 300,
    is_active: true,
    owner: '',
    labels: {},
    good_event_definition: '',
    bad_event_definition: '',
    burn_policy: null,
    version: 1,
    last_evaluated_at: '2026-12-27T12:00:00Z',
    last_status: 'warning',
    last_sli_percent: 99.85,
    last_budget_remaining_percent: 20,
    last_burn_rate: 2.5,
    created_by: null,
    updated_by: null,
    created_at: '2026-12-26T00:00:00Z',
    updated_at: '2026-12-27T12:00:00Z',
  },
  service_name: 'Checkout',
  latest_snapshot: {
    id: 'snap-1',
    slo_id: 'slo-1',
    as_of: '2026-12-27T12:00:00Z',
    window_start: '2026-12-26T12:00:00Z',
    window_end: '2026-12-27T12:00:00Z',
    window_minutes: 1440,
    target_percent: 99.9,
    total_events: 1000,
    good_events: 998,
    bad_events: 2,
    excluded_events: 0,
    sli_percent: 99.8,
    allowed_bad_ratio: 0.001,
    budget_total_minutes: 43.2,
    budget_consumed_minutes: 8.6,
    budget_remaining_minutes: 34.6,
    budget_remaining_percent: 20,
    burn_rate: 2.5,
    burn_classification: 'moderate',
    time_to_exhaustion_minutes: null,
    status: 'warning',
    data_quality_status: 'ok',
    data_quality: {},
    computed_at: '2026-12-27T12:00:00Z',
  },
  recommendations: [],
  alerts: [],
  incidents: [],
};

describe('SREPage', () => {
  it('renders overview totals, at-risk SLOs and burn alerts', async () => {
    vi.stubGlobal('fetch', mockApi({ 'GET /sre/overview': overview }));
    render(
      <MemoryRouter initialEntries={['/sre']}>
        <Routes>
          <Route path="/sre" element={<SREPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findAllByText('Checkout availability').then(([first]) => first)).toBeInTheDocument();
    expect(screen.getByText('Active SLOs')).toBeInTheDocument();
    expect(screen.getByText('Slow burn exceeded')).toBeInTheDocument();
    expect(screen.getAllByText('20.0%').length).toBeGreaterThan(0);
  });

  it('surfaces API errors on the overview', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => fakeResponse(500, { error: { code: 'boom', message: 'Database unavailable' } })),
    );
    render(
      <MemoryRouter initialEntries={['/sre']}>
        <Routes>
          <Route path="/sre" element={<SREPage />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(await screen.findByRole('button', { name: /retry/i })).toBeInTheDocument();
  });
});

describe('SLODetailPage', () => {
  it('renders the budget snapshot and empty alert/incident panels', async () => {
    vi.stubGlobal(
      'fetch',
      mockApi({
        'GET /sre/slos/slo-1': detail,
        'GET /sre/slos/slo-1/snapshots': [],
        'GET /sre/slos/slo-1/versions': [],
      }),
    );
    render(
      <MemoryRouter initialEntries={['/sre/slo-1']}>
        <Routes>
          <Route path="/sre/:id" element={<SLODetailPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByRole('heading', { name: 'Checkout availability' })).toBeInTheDocument();
    expect(screen.getByText('99.800%')).toBeInTheDocument();
    expect(screen.getByText('No alerts')).toBeInTheDocument();
    expect(screen.getByText('No linked incidents')).toBeInTheDocument();
  });

  it('shows the evaluate action and posts to the API', async () => {
    const fetchMock = mockApi({
      'GET /sre/slos/slo-1': detail,
      'GET /sre/slos/slo-1/snapshots': [],
      'GET /sre/slos/slo-1/versions': [],
      'POST /sre/slos/slo-1/evaluate': {
        slo_id: 'slo-1',
        as_of: '2026-12-27T12:05:00Z',
        window_start: '2026-12-26T12:05:00Z',
        window_end: '2026-12-27T12:05:00Z',
        window_minutes: 1440,
        computation: detail.latest_snapshot,
        burn_rules: [],
        snapshot: detail.latest_snapshot,
        burn_samples: [],
      },
    });
    const browser = userEvent.setup();
    vi.stubGlobal('fetch', fetchMock);
    render(
      <MemoryRouter initialEntries={['/sre/slo-1']}>
        <Routes>
          <Route path="/sre/:id" element={<SLODetailPage />} />
        </Routes>
      </MemoryRouter>,
    );

    await browser.click(await screen.findByRole('button', { name: /evaluate now/i }));
    expect(await screen.findByText(/Evaluated as of/i)).toBeInTheDocument();
    expect(
      fetchMock.mock.calls.some(([input, init]) => String(input).includes('/sre/slos/slo-1/evaluate') && (init?.method ?? 'GET') === 'POST'),
    ).toBe(true);
  });
});
