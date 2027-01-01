import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import App from './App';
import { tokenStore } from './api/client';

function fakeResponse(status: number, body?: unknown): Response {
  const text = body === undefined ? '' : JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => text,
  } as Response;
}

interface MockRoute {
  status?: number;
  body?: unknown;
}

function mockApi(routes: Record<string, MockRoute>) {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost');
    const method = (init?.method ?? 'GET').toUpperCase();
    const path = url.pathname.replace(/^\/api\/v1/, '');
    const route = routes[`${method} ${path}`];
    if (!route) {
      return fakeResponse(404, { error: { code: 'not_found', message: `No mock for ${method} ${path}` } });
    }
    return fakeResponse(route.status ?? 200, route.body);
  });
}

const demoUser = {
  id: 'user-1',
  email: 'admin@sentinel.local',
  full_name: 'Ada Admin',
  role: 'admin',
  is_active: true,
  created_at: '2026-12-01T00:00:00Z',
};

const dashboardSummary = {
  generated_at: '2026-12-23T12:00:00Z',
  window_hours: 24,
  services: {
    total: 2,
    monitored: 2,
    by_status: { healthy: 1, degraded: 1, down: 0, unknown: 0 },
  },
  alerts: {
    open: 1,
    acknowledged: 0,
    resolved: 3,
    open_by_severity: { critical: 0, high: 1, medium: 0, low: 0 },
  },
  incidents: {
    active: 1,
    by_status: { open: 1, investigating: 0, identified: 0, monitoring: 0, resolved: 2, closed: 0 },
    active_by_severity: { critical: 0, high: 1, medium: 0, low: 0 },
  },
  activity: [],
  recent_alerts: [],
  recent_incidents: [],
  monitoring: {
    simulated: true,
    source: 'simulated',
    interval_seconds: 15,
    last_sweep_at: '2026-12-23T11:59:30Z',
  },
};

describe('App', () => {
  it('shows the sign-in screen when there is no session', () => {
    window.history.pushState({}, '', '/incidents');
    render(<App />);

    expect(screen.getByRole('heading', { name: 'Sign in to SENTINEL' })).toBeInTheDocument();
    expect(screen.getByLabelText('Email')).toBeInTheDocument();
    expect(screen.getByLabelText('Password')).toBeInTheDocument();
  });

  it('signs in with the demo account and renders the operations overview', async () => {
    const fetchMock = mockApi({
      'POST /auth/login': {
        body: {
          access_token: 'token-abc',
          token_type: 'bearer',
          expires_in: 28800,
          user: demoUser,
        },
      },
      'GET /dashboard/summary': { body: dashboardSummary },
    });
    vi.stubGlobal('fetch', fetchMock);
    window.history.pushState({}, '', '/login');
    const browser = userEvent.setup();
    render(<App />);

    await browser.click(screen.getByRole('button', { name: 'Use demo credentials' }));
    await browser.click(screen.getByRole('button', { name: 'Sign in' }));

    expect(await screen.findByRole('heading', { name: 'Operations overview' })).toBeInTheDocument();
    expect(await screen.findByText('Monitored services')).toBeInTheDocument();
    expect(screen.getByText(/Demo simulator active/i)).toBeInTheDocument();
    expect(screen.getByText('Open alerts')).toBeInTheDocument();
    expect(screen.getByText('Active incidents')).toBeInTheDocument();
    expect(tokenStore.get()).toBe('token-abc');

    const loginCall = fetchMock.mock.calls.find(([input]) => String(input).endsWith('/auth/login'));
    expect(loginCall).toBeDefined();
    expect(JSON.parse(String(loginCall?.[1]?.body))).toEqual({
      email: 'admin@sentinel.local',
      password: 'sentinel-demo',
    });
  });

  it('shows the API error message when sign-in fails', async () => {
    vi.stubGlobal(
      'fetch',
      mockApi({
        'POST /auth/login': {
          status: 401,
          body: { error: { code: 'invalid_credentials', message: 'Invalid email or password' } },
        },
      }),
    );
    window.history.pushState({}, '', '/login');
    const browser = userEvent.setup();
    render(<App />);

    await browser.type(screen.getByLabelText('Email'), 'ada@example.com');
    await browser.type(screen.getByLabelText('Password'), 'wrong-password');
    await browser.click(screen.getByRole('button', { name: 'Sign in' }));

    expect(await screen.findByText('Invalid email or password')).toBeInTheDocument();
    expect(tokenStore.get()).toBeNull();
  });

  it('lists alerts for a signed-in session and exposes triage actions', async () => {
    tokenStore.set('valid-token');
    vi.stubGlobal(
      'fetch',
      mockApi({
        'GET /auth/me': { body: demoUser },
        'GET /alerts': {
          body: {
            items: [
              {
                id: 'alert-1',
                title: 'Database connection pool exhausted',
                description: 'Checkout API could not acquire a database connection.',
                severity: 'high',
                status: 'open',
                source: 'monitoring',
                service_id: 'svc-1',
                service_name: 'checkout-api',
                incident_id: null,
                incident_reference: null,
                first_seen_at: '2026-12-23T11:50:00Z',
                last_seen_at: '2026-12-23T11:59:30Z',
                acknowledged_at: null,
                acknowledged_by_name: null,
                resolved_at: null,
                resolved_by_name: null,
                resolution_note: null,
                created_at: '2026-12-23T11:50:00Z',
                updated_at: '2026-12-23T11:59:30Z',
              },
            ],
            total: 1,
            limit: 100,
            offset: 0,
          },
        },
      }),
    );
    window.history.pushState({}, '', '/alerts');
    render(<App />);

    expect(await screen.findByRole('heading', { name: 'Alerts' })).toBeInTheDocument();
    expect(await screen.findByText('Database connection pool exhausted')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /acknowledge/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /resolve/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /create incident/i })).toBeInTheDocument();
  });

  it('returns to the requested page after signing in from a deep link', async () => {
    vi.stubGlobal(
      'fetch',
      mockApi({
        'POST /auth/login': {
          body: {
            access_token: 'token-abc',
            token_type: 'bearer',
            expires_in: 28800,
            user: demoUser,
          },
        },
        'GET /alerts': { body: { items: [], total: 0, limit: 100, offset: 0 } },
      }),
    );
    window.history.pushState({}, '', '/alerts');
    const browser = userEvent.setup();
    render(<App />);

    expect(await screen.findByRole('heading', { name: 'Sign in to SENTINEL' })).toBeInTheDocument();
    await browser.click(screen.getByRole('button', { name: 'Use demo credentials' }));
    await browser.click(screen.getByRole('button', { name: 'Sign in' }));

    expect(await screen.findByRole('heading', { name: 'Alerts' })).toBeInTheDocument();
    expect(window.location.pathname).toBe('/alerts');
  });
});
