import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import CommandCenterPage from './CommandCenterPage';
import IncidentCommandPage from './IncidentCommandPage';

const USER_ID = '11111111-1111-4111-8111-111111111111';

vi.mock('../auth/AuthContext', () => ({
  useAuth: () => ({
    user: {
      id: USER_ID,
      email: 'cmdr@sentinel.local',
      full_name: 'Casey Commander',
      role: 'admin',
      is_active: true,
      created_at: '2026-12-01T00:00:00Z',
    },
    loading: false,
    initializing: false,
    login: vi.fn(),
    logout: vi.fn(),
  }),
}));

function fakeResponse(status: number, body?: unknown): Response {
  const text = body === undefined ? '' : JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => text,
  } as Response;
}

interface RouteMock {
  status?: number;
  body?: unknown;
}

function mockApi(routes: Record<string, RouteMock | RouteMock[]>) {
  const counters = new Map<string, number>();
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost');
    const method = (init?.method ?? 'GET').toUpperCase();
    const path = url.pathname.replace(/^\/api\/v1/, '');
    const key = `${method} ${path}`;
    const entry = routes[key];
    if (entry === undefined) {
      return fakeResponse(404, { error: { code: 'not_found', message: `No mock for ${key}` } });
    }
    const route = Array.isArray(entry)
      ? entry[Math.min(counters.get(key) ?? 0, entry.length - 1)]
      : entry;
    counters.set(key, (counters.get(key) ?? 0) + 1);
    return fakeResponse(route.status ?? 200, route.body);
  });
}

const assignment = {
  id: 'asg-1',
  incident_id: 'inc-1',
  user_id: 'user-1',
  user_name: 'Casey Commander',
  role: 'incident_commander',
  status: 'active',
  scope: 'payments path',
  notes: null,
  assignment_reason: 'Initial command',
  assigned_by: 'user-1',
  assigned_by_name: 'Casey Commander',
  assigned_at: '2026-12-28T03:00:00Z',
  ended_at: null,
  ended_by: null,
  ended_by_name: null,
  ended_reason: null,
};

const timelineEvent = {
  id: 'ev-1',
  incident_id: 'inc-1',
  seq: 3,
  event_type: 'note',
  visibility: 'responders',
  source: 'human',
  actor_id: 'user-2',
  actor_name: 'Riley Responder',
  title: 'Database failover completed',
  body: 'Replica promoted and traffic shifted.',
  metadata: {},
  references: [],
  pinned: true,
  pinned_by: 'user-2',
  pinned_by_name: 'Riley Responder',
  pinned_at: '2026-12-28T03:10:00Z',
  idempotency_key: null,
  created_at: '2026-12-28T03:05:00Z',
};

const escalation = {
  id: 'esc-1',
  incident_id: 'inc-1',
  policy_id: 'pol-1',
  policy_name: 'Critical unacknowledged',
  status: 'open',
  trigger_type: 'severity',
  trigger_reason: 'critical severity detected',
  triggered_by: null,
  triggered_by_name: null,
  current_level: 1,
  next_due_at: '2026-12-28T03:20:00Z',
  started_at: '2026-12-28T03:00:00Z',
  acknowledged_at: null,
  acknowledged_by: null,
  acknowledged_by_name: null,
  resolved_at: null,
  resolved_by: null,
  resolved_by_name: null,
  resolve_reason: null,
  exhausted_at: null,
  dedupe_key: null,
  condition_snapshot: {},
  levels: [
    {
      id: 'lvl-1',
      escalation_id: 'esc-1',
      level: 1,
      target_role: 'incident_commander',
      target_user_id: null,
      target_user_name: null,
      channel: 'in_app',
      timeout_minutes: 10,
      status: 'notified',
      due_at: '2026-12-28T03:10:00Z',
      notified_at: '2026-12-28T03:00:00Z',
      note: null,
    },
  ],
  created_at: '2026-12-28T03:00:00Z',
  updated_at: '2026-12-28T03:00:00Z',
};

const communication = {
  id: 'comm-1',
  incident_id: 'inc-1',
  template_id: null,
  category: 'status_update',
  channel: 'email',
  audience: 'stakeholders',
  subject: 'Checkout incident update',
  body: 'We are investigating elevated checkout errors.',
  status: 'pending_approval',
  generated_from_template: false,
  generation_context: {},
  edit_history: [],
  created_by: 'user-1',
  created_by_name: 'Casey Commander',
  submitted_by: 'user-1',
  submitted_at: '2026-12-28T03:06:00Z',
  approved_by: null,
  approved_by_name: null,
  approved_at: null,
  rejected_by: null,
  rejected_at: null,
  rejection_reason: null,
  sent_by: null,
  sent_by_name: null,
  sent_at: null,
  cancelled_by: null,
  cancelled_at: null,
  delivery_status: 'not_sent',
  delivery_note: null,
  idempotency_key: null,
  created_at: '2026-12-28T03:05:00Z',
  updated_at: '2026-12-28T03:06:00Z',
};

const comment = {
  id: 'cmt-1',
  incident_id: 'inc-1',
  parent_id: null,
  author_id: 'user-2',
  author_name: 'Riley Responder',
  author_type: 'human',
  body: 'Connection pool is saturated on checkout-api.',
  is_internal_note: false,
  visibility: 'responders',
  idempotency_key: null,
  created_at: '2026-12-28T03:04:00Z',
};

const incident = {
  id: 'inc-1',
  number: 12,
  reference: 'INC-012',
  title: 'Checkout API error spike',
  summary: '5xx errors on checkout-api.',
  severity: 'critical',
  status: 'investigating',
  service_id: 'svc-1',
  assigned_to: null,
  root_cause: null,
  resolution_summary: null,
  acknowledged_at: null,
  resolved_at: null,
  created_at: '2026-12-28T03:00:00Z',
  updated_at: '2026-12-28T03:05:00Z',
};

const workspace = {
  incident,
  capabilities: {
    can_operate: true,
    is_observer_only: false,
    active_roles: ['incident_commander'],
    is_commander: true,
    is_deputy: false,
    can_manage_escalations: false,
    can_approve_comms: true,
    can_send_comms: true,
    can_manage_postmortems: true,
  },
  roles: {
    incident_id: 'inc-1',
    active: [assignment],
    history: [],
    filled_roles: ['incident_commander'],
    missing_roles: ['deputy_commander', 'technical_lead', 'communications_lead', 'scribe'],
    coverage: 0.2,
  },
  timeline: [timelineEvent],
  comments: [comment],
  escalations: [escalation],
  communications: [communication],
  decisions: [],
  handovers: [],
  postmortem: null,
  slo_link_count: 0,
  recent_audit: [],
};

const overview = {
  generated_at: '2026-12-28T03:15:00Z',
  metrics: {
    active_incidents: 1,
    incidents_with_commander: 1,
    unassigned_incidents: 0,
    commander_coverage: 1,
    active_escalations: 1,
    overdue_escalations: 0,
    unacknowledged_escalations: 1,
    pending_comms: 1,
    pending_handovers: 0,
    postmortems_in_progress: 0,
    open_action_items: 0,
    overdue_action_items: 0,
    timeline_events_24h: 4,
    enabled_policies: 1,
  },
  active_incidents: [
    {
      incident_id: 'inc-1',
      reference: 'INC-012',
      number: 12,
      title: 'Checkout API error spike',
      severity: 'critical',
      status: 'investigating',
      created_at: '2026-12-28T03:00:00Z',
      acknowledged_at: null,
      assigned_to: null,
      commander: { user_id: 'user-1', user_name: 'Casey Commander' },
      roles: [{ role: 'incident_commander', user_id: 'user-1', user_name: 'Casey Commander' }],
      missing_roles: ['technical_lead'],
      open_escalations: 1,
      overdue_escalations: 0,
      pending_comms: 1,
      pending_handover: null,
      postmortem_status: null,
      last_timeline_at: '2026-12-28T03:05:00Z',
      my_roles: ['incident_commander'],
    },
  ],
  unassigned_incidents: [],
  my_assignments: [
    {
      assignment_id: 'asg-1',
      incident_id: 'inc-1',
      reference: 'INC-012',
      incident_title: 'Checkout API error spike',
      role: 'incident_commander',
      assigned_at: '2026-12-28T03:00:00Z',
      scope: 'payments path',
    },
  ],
  active_escalations: [{ ...escalation, incident_reference: 'INC-012', overdue: false }],
  pending_comms: [{ ...communication, incident_reference: 'INC-012' }],
  pending_handovers: [],
  postmortems: [],
  recent_timeline: [timelineEvent],
};

function renderWorkspace() {
  return render(
    <MemoryRouter initialEntries={['/incidents/inc-1/command']}>
      <Routes>
        <Route path="/incidents/:incidentId/command" element={<IncidentCommandPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe('CommandCenterPage', () => {
  it('shows a loading state and then renders the overview from the API', async () => {
    vi.stubGlobal('fetch', mockApi({ 'GET /command/overview': { body: overview } }));
    render(
      <MemoryRouter>
        <Routes>
          <Route path="/" element={<CommandCenterPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(screen.getByText(/Loading command overview/i)).toBeInTheDocument();
    expect(await screen.findByRole('heading', { name: 'Incident Command Center' })).toBeInTheDocument();
    const card = screen.getByRole('link', { name: 'Open command workspace' });
    expect(card).toHaveAttribute('href', '/incidents/inc-1/command');
    expect(screen.getAllByText('Checkout API error spike').length).toBeGreaterThan(0);
    expect(screen.getByText('My command assignments')).toBeInTheDocument();
    expect(screen.getAllByText('Checkout incident update').length).toBeGreaterThan(0);
  });

  it('shows an error state with retry when the overview request fails', async () => {
    vi.stubGlobal(
      'fetch',
      mockApi({ 'GET /command/overview': { status: 500, body: { error: { code: 'boom', message: 'Database unavailable' } } } }),
    );
    render(
      <MemoryRouter>
        <Routes>
          <Route path="/" element={<CommandCenterPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText(/Could not load the Incident Command Center/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /retry/i })).toBeInTheDocument();
  });
});

describe('IncidentCommandPage', () => {
  it('renders the workspace and assigns a role to the current user', async () => {
    const fetchMock = mockApi({
      'GET /command/incidents/inc-1/workspace': { body: workspace },
      'POST /command/incidents/inc-1/roles': { status: 201, body: assignment },
    });
    const browser = userEvent.setup();
    vi.stubGlobal('fetch', fetchMock);
    renderWorkspace();

    expect(await screen.findByRole('heading', { name: 'Checkout API error spike' })).toBeInTheDocument();
    expect(screen.getByText('INC-012')).toBeInTheDocument();

    await browser.click(screen.getByRole('button', { name: /assign role/i }));
    await screen.findByText('Incident Commander assigned');

    const post = fetchMock.mock.calls.find(
      ([input, init]) =>
        String(input).endsWith('/command/incidents/inc-1/roles') && (init?.method ?? 'GET') === 'POST',
    );
    expect(post).toBeTruthy();
    const payload = JSON.parse(String(post?.[1]?.body));
    expect(payload).toMatchObject({ role: 'incident_commander', user_id: USER_ID, scope: '' });
  });

  it('releases an active role assignment', async () => {
    const fetchMock = mockApi({
      'GET /command/incidents/inc-1/workspace': { body: workspace },
      'POST /command/incidents/inc-1/roles/asg-1/release': { body: { ...assignment, status: 'released' } },
    });
    const browser = userEvent.setup();
    vi.stubGlobal('fetch', fetchMock);
    renderWorkspace();

    await browser.click(await screen.findByRole('button', { name: /release role/i }));
    await screen.findByText('Incident Commander released');
    expect(
      fetchMock.mock.calls.some(
        ([input, init]) =>
          String(input).endsWith('/roles/asg-1/release') && (init?.method ?? 'GET') === 'POST',
      ),
    ).toBe(true);
  });

  it('shows API errors from mutation requests', async () => {
    vi.stubGlobal(
      'fetch',
      mockApi({
        'GET /command/incidents/inc-1/workspace': { body: workspace },
        'POST /command/incidents/inc-1/roles': {
          status: 403,
          body: { error: { code: 'forbidden', message: 'Requires an active incident responder' } },
        },
      }),
    );
    const browser = userEvent.setup();
    renderWorkspace();

    await browser.click(await screen.findByRole('button', { name: /assign role/i }));
    expect(await screen.findByText(/Requires an active incident responder/i)).toBeInTheDocument();
  });

  it('renders the timeline and adds a new entry', async () => {
    const fetchMock = mockApi({
      'GET /command/incidents/inc-1/workspace': { body: workspace },
      'GET /command/incidents/inc-1/timeline': {
        body: { items: [timelineEvent], next_cursor: null, has_more: false },
      },
      'POST /command/incidents/inc-1/timeline': { status: 201, body: { ...timelineEvent, id: 'ev-2', seq: 4 } },
    });
    const browser = userEvent.setup();
    vi.stubGlobal('fetch', fetchMock);
    renderWorkspace();

    await browser.click(await screen.findByRole('tab', { name: 'Timeline' }));
    expect(await screen.findByText('Database failover completed')).toBeInTheDocument();
    expect(screen.getByText('Pinned')).toBeInTheDocument();

    await browser.type(screen.getByLabelText('Title'), 'Traffic shifted');
    await browser.type(screen.getByLabelText('Details'), 'All traffic now on primary.');
    await browser.click(screen.getByRole('button', { name: /add timeline entry/i }));
    await screen.findByText('Timeline entry added');

    const post = fetchMock.mock.calls.find(
      ([input, init]) =>
        String(input).endsWith('/command/incidents/inc-1/timeline') && (init?.method ?? 'GET') === 'POST',
    );
    expect(post).toBeTruthy();
    expect(JSON.parse(String(post?.[1]?.body))).toMatchObject({
      event_type: 'note',
      title: 'Traffic shifted',
      body: 'All traffic now on primary.',
    });
  });

  it('renders collaboration comments and posts a new comment', async () => {
    const fetchMock = mockApi({
      'GET /command/incidents/inc-1/workspace': { body: workspace },
      'POST /command/incidents/inc-1/comments': { status: 201, body: { ...comment, id: 'cmt-2' } },
    });
    const browser = userEvent.setup();
    vi.stubGlobal('fetch', fetchMock);
    renderWorkspace();

    await browser.click(await screen.findByRole('tab', { name: 'Collaboration' }));
    expect(screen.getByText('Connection pool is saturated on checkout-api.')).toBeInTheDocument();

    await browser.type(screen.getByLabelText('Comment'), 'Rolling back release 4.2 next.');
    await browser.click(screen.getByRole('button', { name: /post comment/i }));
    await screen.findByText('Comment posted');

    const post = fetchMock.mock.calls.find(
      ([input, init]) =>
        String(input).endsWith('/command/incidents/inc-1/comments') && (init?.method ?? 'GET') === 'POST',
    );
    expect(JSON.parse(String(post?.[1]?.body))).toMatchObject({
      body: 'Rolling back release 4.2 next.',
      is_internal_note: false,
    });
  });

  it('shows the escalation history and acknowledges an escalation', async () => {
    const fetchMock = mockApi({
      'GET /command/incidents/inc-1/workspace': { body: workspace },
      'POST /command/incidents/inc-1/escalations/esc-1/acknowledge': {
        body: { ...escalation, status: 'acknowledged' },
      },
    });
    const browser = userEvent.setup();
    vi.stubGlobal('fetch', fetchMock);
    renderWorkspace();

    await browser.click(await screen.findByRole('tab', { name: 'Escalation' }));
    expect(screen.getByText('Critical unacknowledged')).toBeInTheDocument();
    expect(screen.getByText(/L1/)).toBeInTheDocument();

    await browser.click(screen.getByRole('button', { name: 'Acknowledge' }));
    await screen.findByText('Escalation acknowledged');
    expect(
      fetchMock.mock.calls.some(
        ([input, init]) =>
          String(input).endsWith('/escalations/esc-1/acknowledge') && (init?.method ?? 'GET') === 'POST',
      ),
    ).toBe(true);
  });

  it('approves a pending communication draft', async () => {
    const fetchMock = mockApi({
      'GET /command/incidents/inc-1/workspace': { body: workspace },
      'GET /command/comms/templates': { body: [] },
      'POST /command/comms/comm-1/approve': { body: { ...communication, status: 'approved' } },
    });
    const browser = userEvent.setup();
    vi.stubGlobal('fetch', fetchMock);
    renderWorkspace();

    await browser.click(await screen.findByRole('tab', { name: 'Communications' }));
    expect(screen.getByText('Checkout incident update')).toBeInTheDocument();
    await browser.click(screen.getByRole('button', { name: 'Approve' }));
    await screen.findByText('Communication approved');
    expect(
      fetchMock.mock.calls.some(
        ([input, init]) =>
          String(input).endsWith('/command/comms/comm-1/approve') && (init?.method ?? 'GET') === 'POST',
      ),
    ).toBe(true);
  });

  it('creates a blank communication draft', async () => {
    const fetchMock = mockApi({
      'GET /command/incidents/inc-1/workspace': { body: workspace },
      'GET /command/comms/templates': { body: [] },
      'POST /command/incidents/inc-1/comms': { status: 201, body: communication },
    });
    const browser = userEvent.setup();
    vi.stubGlobal('fetch', fetchMock);
    renderWorkspace();

    await browser.click(await screen.findByRole('tab', { name: 'Communications' }));
    await browser.type(screen.getByLabelText('Subject'), 'Resolution notice');
    await browser.type(screen.getByLabelText('Body'), 'Checkout is healthy again.');
    await browser.click(screen.getByRole('button', { name: /create draft/i }));
    await screen.findByText('Communication draft created');

    const post = fetchMock.mock.calls.find(
      ([input, init]) =>
        String(input).endsWith('/command/incidents/inc-1/comms') && (init?.method ?? 'GET') === 'POST',
    );
    expect(JSON.parse(String(post?.[1]?.body))).toMatchObject({
      subject: 'Resolution notice',
      body: 'Checkout is healthy again.',
      audience: 'stakeholders',
    });
  });

  it('shows an error state when the workspace cannot be loaded', async () => {
    vi.stubGlobal(
      'fetch',
      mockApi({
        'GET /command/incidents/inc-1/workspace': {
          status: 404,
          body: { error: { code: 'not_found', message: 'Incident not found' } },
        },
      }),
    );
    renderWorkspace();
    expect((await screen.findAllByText('Incident not found')).length).toBeGreaterThan(0);
    expect(screen.getByRole('link', { name: /back to command center/i })).toHaveAttribute('href', '/command');
  });
});
