import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { MemoryRouter } from 'react-router-dom';

import { tokenStore } from '../api/client';
import type { ExecutionRun, RemediationPlan } from '../api/types';
import { AuthProvider } from '../auth/AuthContext';
import ExecutionWorkspace from './ExecutionWorkspace';
import RemediationPanel from './RemediationPanel';
import RemediationPage from '../pages/RemediationPage';

function renderWithProviders(ui: React.ReactNode) {
  return render(
    <AuthProvider>
      <MemoryRouter>{ui}</MemoryRouter>
    </AuthProvider>,
  );
}

function fakeResponse(status: number, body?: unknown): Response {
  const text = body === undefined ? '' : JSON.stringify(body);
  return { ok: status >= 200 && status < 300, status, text: async () => text } as Response;
}

type Handler = (init?: RequestInit, url?: URL) => { status?: number; body?: unknown };

function mockApi(routes: Record<string, Handler | { status?: number; body?: unknown }>) {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost');
    const method = (init?.method ?? 'GET').toUpperCase();
    const path = url.pathname.replace(/^\/api\/v1/, '');
    const route = routes[`${method} ${path}`];
    if (!route) {
      return fakeResponse(404, { error: { code: 'not_found', message: `No mock for ${method} ${path}` } });
    }
    const result = typeof route === 'function' ? route(init, url) : route;
    return fakeResponse(result.status ?? 200, result.body);
  });
}

const adminUser = {
  id: 'user-1',
  email: 'admin@sentinel.local',
  full_name: 'Ada Admin',
  role: 'admin',
  is_active: true,
  created_at: '2026-12-01T00:00:00Z',
};

function makeRun(overrides: Partial<ExecutionRun> = {}): ExecutionRun {
  const now = '2026-12-23T10:10:00Z';
  return {
    id: 'run-1',
    number: 1,
    reference: 'EXE-0001',
    plan_id: 'plan-1',
    plan_reference: 'REM-0001',
    incident_id: 'inc-1',
    idempotency_key: 'exec-1',
    requested_by: 'user-1',
    requested_by_email: 'admin@sentinel.local',
    status: 'succeeded',
    stage_message: 'Recovery executed and verified.',
    timeout_at: '2026-12-23T10:15:00Z',
    started_at: now,
    finished_at: now,
    lease_owner: 'api',
    lease_expires_at: now,
    cancel_requested: false,
    recovery_verified: true,
    authorization: { actor_email: 'admin@sentinel.local' },
    validation: { valid: true },
    pre_state: { targets: { 'service:svc-1': { state: { restart_generation: 1 } } } },
    post_state: { targets: { 'service:svc-1': { state: { restart_generation: 2 } } } },
    verification_result: { status: 'passed' },
    rollback_contract: {
      contract_version: 1,
      defined_before_execution: true,
      defined_at: now,
      materialized: true,
      available_steps: 1,
      steps: [
        {
          sequence: 1,
          action_type: 'restart_service',
          target: { kind: 'service', id: 'svc-1', name: 'checkout-api' },
          rollback_operation: 'restart',
          rollback_available: true,
          rollback_parameters: {},
          parameters_source: 'fixed',
          reason: 'Re-running the same restart is idempotent.',
          idempotency_key: 'rb:plan-1:1',
        },
      ],
    },
    rollback_status: 'available',
    rollback_result: null,
    rollback_requested_by_email: null,
    rollback_started_at: null,
    rollback_finished_at: null,
    plan_digest: 'abc123',
    error_message: null,
    steps: [
      {
        id: 'step-1',
        run_id: 'run-1',
        sequence: 1,
        action_id: 'action-1',
        action_type: 'restart_service',
        adapter: 'http_service',
        operation: 'restart',
        target: { kind: 'service', id: 'svc-1', name: 'checkout-api' },
        parameters: { graceful: true, drain_seconds: 10 },
        binding_id: 'bind-1',
        status: 'succeeded',
        attempts: 1,
        idempotency_key: 'exec:plan-1:1',
        timeout_at: now,
        started_at: now,
        finished_at: now,
        result: { ok: true, message: 'restarted' },
        error_message: null,
        rollback_operation: 'restart',
        rollback_parameters: {},
        rollback_available: true,
        rollback_reason: 'Re-running the same restart is idempotent.',
        rollback_status: 'pending',
        rollback_idempotency_key: 'rb:plan-1:1',
        rollback_attempts: 0,
        rollback_result: null,
        rollback_finished_at: null,
      },
    ],
    logs: [
      {
        id: 'log-1',
        run_id: 'run-1',
        level: 'info',
        stage: 'executing',
        message: 'Step #1 (restart_service) succeeded: restarted',
        details: {},
        created_at: now,
      },
    ],
    verification: {
      id: 'ver-1',
      run_id: 'run-1',
      status: 'passed',
      criteria: [
        { name: 'service_available', description: 'Every target is healthy after the action.', passed: true, detail: 'health check passed' },
        { name: 'expected_outcome', description: 'Post-action state matches the expected outcome.', passed: true, detail: 'restart_generation 1 -> 2' },
      ],
      pre_state: { targets: { 'service:svc-1': { state: { restart_generation: 1 } } } },
      post_state: { targets: { 'service:svc-1': { state: { restart_generation: 2 } } } },
      telemetry: {},
      alerts: {},
      availability: { ok: true },
      outcome_confirmed: true,
      regression_detected: false,
      evidence: {},
      summary: 'Verification passed.',
      duration_ms: 1200,
      created_at: now,
      updated_at: now,
    },
    created_at: now,
    updated_at: now,
    ...overrides,
  };
}

function baseRoutes(extra: Record<string, Handler | { status?: number; body?: unknown }> = {}) {
  return {
    'GET /auth/me': { body: adminUser },
    ...extra,
  };
}

describe('execution workspace', () => {
  beforeEach(() => {
    tokenStore.set('valid-token');
    window.history.pushState({}, '', '/incidents/inc-1');
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('shows a verified execution with lifecycle, steps, verification evidence and rollback contract', async () => {
    vi.stubGlobal('fetch', mockApi(baseRoutes({ 'GET /execution/incidents/inc-1/runs': { body: [makeRun()] } })));
    renderWithProviders(<ExecutionWorkspace incidentId="inc-1" />);
    const card = await screen.findByRole('article', { name: 'Execution EXE-0001' });
    expect(within(card).getAllByText('Succeeded').length).toBeGreaterThan(0);
    expect(within(card).getByText('Recovery verified')).toBeInTheDocument();
    expect(within(card).getAllByText('Restart service').length).toBeGreaterThan(0);
    expect(within(card).getByText('http_service')).toBeInTheDocument();
    expect(within(card).getByText(/Service available/i)).toBeInTheDocument();
    expect(within(card).getByText('Outcome confirmed')).toBeInTheDocument();
    expect(within(card).getByText('health check passed')).toBeInTheDocument();
    expect(within(card).getByText(/Rollback contract \(1\/1 reversible/)).toBeInTheDocument();
    expect(within(card).getByRole('button', { name: /Roll back/ })).toBeInTheDocument();
    expect(within(card).getByText('Execution log (1)')).toBeInTheDocument();
  });

  it('rolls back a failed execution and shows the independently verified result', async () => {
    const failed = makeRun({
      id: 'run-2',
      reference: 'EXE-0002',
      status: 'failed',
      recovery_verified: false,
      stage_message: 'Executed, but recovery verification failed.',
      error_message: 'Recovery verification failed: outcome not confirmed',
      verification: { ...makeRun().verification!, status: 'failed', outcome_confirmed: false, regression_detected: true, summary: 'Verification failed.' },
      verification_result: { status: 'failed', rollback_recommended: true, recommendation: 'Rollback recommended: regression detected after execution.' },
    });
    const rolledBack = {
      ...failed,
      status: 'rolled_back',
      rollback_status: 'completed',
      rollback_result: {
        verified: true,
        summary: 'Rollback completed and independently verified.',
        verification: { passed: true, checks: [{ target: 'service:svc-1', passed: true, detail: 'state matches pre-action state' }] },
      },
    };
    let rollbackCalls = 0;
    const fetchMock = mockApi(
      baseRoutes({
        'GET /execution/incidents/inc-1/runs': () => ({ body: [rollbackCalls ? rolledBack : failed] }),
        'POST /execution/runs/run-2/rollback': () => {
          rollbackCalls += 1;
          return { body: rolledBack };
        },
      }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const browser = userEvent.setup();
    renderWithProviders(<ExecutionWorkspace incidentId="inc-1" />);
    const card = await screen.findByRole('article', { name: 'Execution EXE-0002' });
    expect(within(card).getByText('Not verified')).toBeInTheDocument();
    expect(within(card).getByText('Regression detected')).toBeInTheDocument();
    expect(within(card).getByText('Rollback recommended: regression detected after execution.')).toBeInTheDocument();

    await browser.click(within(card).getByRole('button', { name: /Roll back/ }));
    await waitFor(async () => {
      const updated = await screen.findByRole('article', { name: 'Execution EXE-0002' });
      expect(within(updated).getAllByText('Rolled back').length).toBeGreaterThan(0);
      expect(within(updated).getByText('Independently verified')).toBeInTheDocument();
      expect(within(updated).getByText(/state matches pre-action state/)).toBeInTheDocument();
    });
    expect(rollbackCalls).toBe(1);
    const call = fetchMock.mock.calls.find(([input]) => String(input).endsWith('/execution/runs/run-2/rollback'));
    expect(call).toBeDefined();
  });

  it('cancels an active execution', async () => {
    const active = makeRun({ id: 'run-3', reference: 'EXE-0003', status: 'executing', recovery_verified: false, stage_message: 'Executing step #1.', verification: null });
    const cancelled = { ...active, status: 'cancelled', stage_message: 'Execution cancelled.', cancel_requested: true };
    let cancelCalls = 0;
    const fetchMock = mockApi(
      baseRoutes({
        'GET /execution/incidents/inc-1/runs': () => ({ body: [cancelCalls ? cancelled : active] }),
        'POST /execution/runs/run-3/cancel': () => {
          cancelCalls += 1;
          return { body: cancelled };
        },
      }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const browser = userEvent.setup();
    renderWithProviders(<ExecutionWorkspace incidentId="inc-1" />);
    const card = await screen.findByRole('article', { name: 'Execution EXE-0003' });
    await browser.click(within(card).getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(cancelCalls).toBe(1));
    const updated = await screen.findByRole('article', { name: 'Execution EXE-0003' });
    expect(within(updated).getAllByText('Cancelled').length).toBeGreaterThan(0);
  });
});

function makePlan(overrides: Partial<RemediationPlan> = {}): RemediationPlan {
  const now = '2026-12-23T10:07:00Z';
  return {
    id: 'plan-1',
    reference: 'REM-0001',
    number: 1,
    incident_id: 'inc-1',
    investigation_id: null,
    policy_id: 'pol-1',
    title: 'Restart checkout-api',
    summary: 'Restart the down service',
    root_cause_hypothesis: 'Service process stopped',
    hypothesis_category: 'availability',
    hypothesis_confidence: 0.8,
    source: 'deterministic',
    status: 'pending_approval',
    risk_level: 'low',
    risk_score: 10,
    risk_explanation: { score: 10, level: 'low', summary: 'Low risk', factors: [], actions: [] },
    diagnosis_confidence: 0.8,
    target_resources: [{ kind: 'service', id: 'svc-1', name: 'checkout-api', environment: 'production', tier: 'critical' }],
    preconditions: [{ key: 'incident_active', description: 'Incident is active', verified: true }],
    expected_outcomes: ['Service healthy'],
    required_permissions: ['admin'],
    dependencies: [],
    rollback_strategy: { fully_reversible: true, steps: [], notes: 'Restart is idempotent' },
    verification_strategy: [{ description: 'Service available' }],
    evidence_refs: [],
    policy_decision: {
      decision: 'require_approval',
      approval_required: true,
      policy_id: 'pol-1',
      policy_name: 'Default policy',
      approver_roles: ['admin'],
      allow_self_approval: true,
      reasons: [
        {
          code: 'approval.required',
          rule: 'approval_requirement',
          outcome: 'require_approval',
          message: 'Medium or higher risk requires approval',
          policy_id: 'pol-1',
          policy_name: 'Default policy',
        },
      ],
      checks: [
        { policy_id: 'pol-1', policy_name: 'Default policy', rule: 'approval_requirement', outcome: 'require_approval', message: 'Approval required' },
      ],
      evaluated_at: now,
      risk_level: 'low',
      risk_score: 10,
    },
    validation_errors: [],
    incident_status_at_plan: 'identified',
    expires_at: '2026-12-23T11:07:00Z',
    ai_proposal: null,
    created_by: 'user-1',
    approved_by: null,
    approved_at: null,
    rejected_by: null,
    rejected_at: null,
    decision_note: null,
    executing_started_at: null,
    executed_at: null,
    created_at: now,
    updated_at: now,
    actions: [
      {
        id: 'action-1',
        plan_id: 'plan-1',
        sequence: 1,
        action_type: 'restart_service',
        target_kind: 'service',
        target_id: 'svc-1',
        target_name: 'checkout-api',
        target_environment: 'production',
        target_tier: 'critical',
        parameters: { graceful: true, drain_seconds: 10 },
        description: 'Restart the service',
        rationale: 'Service is down',
        reversible: true,
        data_loss_potential: 'none',
        availability_impact: 'brief interruption',
        maintenance_required: false,
        estimated_duration_seconds: 30,
        required_permissions: ['admin'],
        dependencies: [],
        risk_level: 'low',
        risk_score: 10,
        risk_explanation: { score: 10, level: 'low', summary: 'Low risk', factors: [] },
        validation_status: 'valid',
        validation_errors: [],
        status: 'proposed',
        result: null,
        executed_at: null,
      },
    ],
    approval: {
      id: 'approval-1',
      plan_id: 'plan-1',
      status: 'pending',
      requested_by: 'user-1',
      requested_by_email: 'admin@sentinel.local',
      requested_at: now,
      approver_id: null,
      approver_email: null,
      decided_at: null,
      expires_at: '2026-12-23T11:07:00Z',
      decision_note: null,
      requested_action: {},
      risk_explanation: { score: 10, level: 'low', summary: 'Low risk', factors: [], actions: [] },
      expected_impact: {},
      rollback_plan: {},
      audit_ref: 'audit-1',
    },
    executions: [],
    ...overrides,
  };
}

describe('remediation panel', () => {
  beforeEach(() => {
    tokenStore.set('valid-token');
    window.history.pushState({}, '', '/incidents/inc-1');
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('approves a plan and starts a controlled execution run', async () => {
    const pending = makePlan();
    const approved = makePlan({ status: 'approved', approved_by: 'user-1', approved_at: '2026-12-23T10:08:00Z' });
    let approvedNow = false;
    const fetchMock = mockApi(
      baseRoutes({
        'GET /remediation/incidents/inc-1/plans': () => ({ body: { items: [approvedNow ? approved : pending], total: 1, limit: 50, offset: 0 } }),
        'POST /remediation/plans/plan-1/approve': () => {
          approvedNow = true;
          return { body: approved };
        },
        'POST /execution/plans/plan-1/runs': { status: 201, body: makeRun({ id: 'run-9', reference: 'EXE-0009' }) },
      }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const browser = userEvent.setup();
    renderWithProviders(<RemediationPanel incidentId="inc-1" />);
    await screen.findByText('Restart checkout-api');
    await browser.click(await screen.findByRole('button', { name: /Approve plan/ }));
    await waitFor(() => expect(approvedNow).toBe(true));
    const executeButton = await screen.findByRole('button', { name: /Run controlled execution/ });
    await browser.click(executeButton);
    expect(await screen.findByText(/Execution EXE-0009 succeeded and recovery was verified/i)).toBeInTheDocument();
    const runCall = fetchMock.mock.calls.find(([input, init]) => String(input).endsWith('/execution/plans/plan-1/runs') && (init?.method ?? 'GET') === 'POST');
    expect(runCall).toBeDefined();
    const body = JSON.parse(String(runCall?.[1]?.body));
    expect(body.timeout_seconds).toBe(300);
    expect(typeof body.idempotency_key).toBe('string');
  });

  it('surfaces a rejected execution with the API reason', async () => {
    const approved = makePlan({ status: 'approved', approved_by: 'user-1', approved_at: '2026-12-23T10:08:00Z' });
    vi.stubGlobal(
      'fetch',
      mockApi(
        baseRoutes({
          'GET /remediation/incidents/inc-1/plans': { body: { items: [approved], total: 1, limit: 50, offset: 0 } },
          'POST /execution/plans/plan-1/runs': {
            status: 409,
            body: { error: { code: 'conflict', message: 'Plan REM-0001 approval has expired; generate and approve a new plan.', details: { reason: 'plan_expired' } } },
          },
        }),
      ),
    );
    const browser = userEvent.setup();
    renderWithProviders(<RemediationPanel incidentId="inc-1" />);
    const button = await screen.findByRole('button', { name: /Run controlled execution/ });
    await browser.click(button);
    expect(await screen.findByText(/approval has expired/)).toBeInTheDocument();
  });
});

describe('remediation page', () => {
  beforeEach(() => {
    tokenStore.set('valid-token');
    window.history.pushState({}, '', '/remediation');
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('lists plans and lets an admin disable a policy', async () => {
    const plan = makePlan({ status: 'approved', approved_by: 'user-1', approved_at: '2026-12-23T10:08:00Z' });
    const policy = {
      id: 'pol-1',
      name: 'Default remediation policy',
      description: 'Default guardrails',
      enabled: true,
      priority: 10,
      permitted_actions: ['restart_service', 'scale_service'],
      restricted_resources: [],
      allowed_environments: ['production', 'staging'],
      max_risk_level: 'high',
      approval_risk_threshold: 'medium',
      approver_roles: ['admin'],
      requester_roles: ['admin', 'operator'],
      allow_self_approval: true,
      max_operations_per_incident: 3,
      max_operations_per_hour: 10,
      maintenance_risk_level: 'high',
      maintenance_windows: [],
      action_expiration_minutes: 60,
      max_scale_replicas: 10,
      is_default: true,
      created_by: null,
      updated_by: null,
      created_at: '2026-12-01T00:00:00Z',
      updated_at: '2026-12-01T00:00:00Z',
    };
    let disabled = false;
    const fetchMock = mockApi({
      'GET /auth/me': { body: adminUser },
      'GET /remediation/plans': { body: { items: [plan], total: 1, limit: 50, offset: 0 } },
      'GET /remediation/policies': () => ({ body: [{ ...policy, enabled: !disabled }] }),
      'PATCH /remediation/policies/pol-1': () => {
        disabled = true;
        return { body: { ...policy, enabled: false } };
      },
    });
    vi.stubGlobal('fetch', fetchMock);
    const browser = userEvent.setup();
    renderWithProviders(<RemediationPage />);
    expect(await screen.findByRole('heading', { name: 'Remediation', level: 1 })).toBeInTheDocument();
    expect(await screen.findByText('Default remediation policy')).toBeInTheDocument();
    expect(await screen.findByText('Restart checkout-api')).toBeInTheDocument();
    await browser.click(screen.getByRole('button', { name: 'Disable' }));
    expect(await screen.findByText(/Policy "Default remediation policy" disabled/)).toBeInTheDocument();
    const patch = fetchMock.mock.calls.find(([input, init]) => String(input).endsWith('/remediation/policies/pol-1') && (init?.method ?? 'GET') === 'PATCH');
    expect(JSON.parse(String(patch?.[1]?.body))).toEqual({ enabled: false });
  });
});
