from app.models.enums import AutonomyLevel, WorkflowRunStatus, WorkflowState as S

ALLOWED_TRANSITIONS: dict[S, set[S]] = {
    S.detected: {S.triaging, S.escalated, S.cancelled},
    S.triaging: {S.investigating, S.escalated, S.failed, S.cancelled, S.closed},
    S.investigating: {S.root_cause_identified, S.investigating, S.escalated, S.failed, S.cancelled},
    S.root_cause_identified: {S.planning, S.resolved, S.escalated, S.failed, S.cancelled},
    S.planning: {S.awaiting_approval, S.approved, S.escalated, S.failed, S.cancelled},
    S.awaiting_approval: {S.approved, S.failed, S.escalated, S.cancelled},
    S.approved: {S.executing, S.failed, S.escalated, S.cancelled},
    S.executing: {S.verifying, S.failed, S.escalated, S.cancelled},
    S.verifying: {S.resolved, S.verifying, S.investigating, S.escalated, S.failed, S.cancelled},
    S.resolved: {S.closed},
    S.closed: set(),
    S.failed: set(),
    S.escalated: set(),
    S.cancelled: set(),
}

TERMINAL_STATES = {S.closed, S.failed, S.escalated, S.cancelled}
TERMINAL_STATUS_BY_STATE: dict[S, WorkflowRunStatus] = {
    S.closed: WorkflowRunStatus.completed,
    S.failed: WorkflowRunStatus.failed,
    S.escalated: WorkflowRunStatus.escalated,
    S.cancelled: WorkflowRunStatus.cancelled,
}
STAGE_TIMEOUT_STATES = {S.triaging, S.investigating, S.planning, S.approved, S.executing, S.verifying}

STATE_LABELS: dict[str, str] = {
    S.detected.value: "Detected",
    S.triaging.value: "Triaging",
    S.investigating.value: "Investigating",
    S.root_cause_identified.value: "Root cause identified",
    S.planning.value: "Planning remediation",
    S.awaiting_approval.value: "Awaiting approval",
    S.approved.value: "Approved",
    S.executing.value: "Executing",
    S.verifying.value: "Verifying recovery",
    S.resolved.value: "Resolved",
    S.closed.value: "Closed",
    S.failed.value: "Failed",
    S.escalated.value: "Escalated",
    S.cancelled.value: "Cancelled",
}

# Autonomy level meaning (deterministic gates in the engine):
# 0 Observe — display incidents and decisions, never advance.
# 1 Investigate — triage and run investigation / RCA only.
# 2 Recommend — generate remediation plans and risk explanations; never execute.
# 3 Approve-to-execute — execute only after a human approved the plan.
# 4 Policy-bounded autonomy — execute plans the policy engine already approved
#   (low risk / pre-authorized); high, critical, destructive or irreversible
#   actions still require human approval.
AUTONOMY_LABELS: dict[int, str] = {
    AutonomyLevel.observe.value: "Observe",
    AutonomyLevel.investigate.value: "Investigate",
    AutonomyLevel.recommend.value: "Recommend",
    AutonomyLevel.approve_to_execute.value: "Approve-to-execute",
    AutonomyLevel.policy_bounded.value: "Policy-bounded autonomy",
}

AUTONOMY_DESCRIPTIONS: dict[int, str] = {
    0: "Monitor and display incidents; the orchestrator never advances a workflow.",
    1: "Triage incidents and run AI investigation, root-cause analysis and evidence collection.",
    2: "Everything in Investigate, plus remediation plans with explained risks. Nothing is executed.",
    3: "Execute a remediation plan only after a human approves it.",
    4: "Execute plans the policy engine already approved. Policy-denied or high-risk plans still need a human.",
}

VALID_AUTONOMY_LEVELS = tuple(AUTONOMY_LABELS.keys())


def transition_allowed(from_state: S, to_state: S) -> bool:
    return to_state in ALLOWED_TRANSITIONS.get(from_state, set())
