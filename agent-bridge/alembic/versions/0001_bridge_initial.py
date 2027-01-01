"""initial bridge schema

Revision ID: 0001_bridge_initial
Revises: 
Create Date: 2027-01-01 11:01:45.592427
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0001_bridge_initial'
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('audit_log',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('occurred_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('request_id', sa.String(length=64), nullable=True),
    sa.Column('principal_id', sa.Uuid(), nullable=True),
    sa.Column('principal_role', sa.String(length=32), nullable=True),
    sa.Column('surface', sa.String(length=16), nullable=False),
    sa.Column('action', sa.String(length=100), nullable=False),
    sa.Column('channel_key', sa.String(length=8), nullable=True),
    sa.Column('task_id', sa.Uuid(), nullable=True),
    sa.Column('resource_type', sa.String(length=50), nullable=True),
    sa.Column('resource_id', sa.String(length=100), nullable=True),
    sa.Column('outcome', sa.String(length=32), nullable=False),
    sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('prev_hash', sa.String(length=64), nullable=False),
    sa.Column('entry_hash', sa.String(length=64), nullable=False),
    sa.Column('key_version', sa.String(length=32), nullable=False),
    sa.CheckConstraint("entry_hash ~ '^[0-9a-f]{64}$'", name=op.f('ck_audit_log_entry_hash_format')),
    sa.CheckConstraint("prev_hash ~ '^[0-9a-f]{64}$'", name=op.f('ck_audit_log_prev_hash_format')),
    sa.CheckConstraint("surface IN ('mcp', 'admin', 'oauth', 'system')", name=op.f('ck_audit_log_surface')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_audit_log'))
    )
    op.create_index('ix_audit_log_occurred_at', 'audit_log', ['occurred_at'], unique=False)
    op.create_index('ix_audit_log_principal_id', 'audit_log', ['principal_id'], unique=False)
    op.create_table('channels',
    sa.Column('channel_key', sa.String(length=8), nullable=False),
    sa.Column('agent_key', sa.String(length=8), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("channel_key IN ('m16', 'm17')", name=op.f('ck_channels_channel_key')),
    sa.PrimaryKeyConstraint('channel_key', name=op.f('pk_channels')),
    sa.UniqueConstraint('agent_key', name=op.f('uq_channels_agent_key'))
    )
    op.create_table('oauth_clients',
    sa.Column('client_id', sa.String(length=200), nullable=False),
    sa.Column('client_secret_hash', sa.String(length=255), nullable=True),
    sa.Column('redirect_uris', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('grant_types', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('scopes', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('disabled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('client_id', name=op.f('pk_oauth_clients'))
    )
    op.create_table('principals',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('principal_key', sa.String(length=100), nullable=False),
    sa.Column('role', sa.String(length=32), nullable=False),
    sa.Column('display_name', sa.String(length=200), nullable=False),
    sa.Column('disabled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("role IN ('m16_agent', 'm17_agent', 'coordinator', 'admin', 'approver')", name=op.f('ck_principals_role')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_principals')),
    sa.UniqueConstraint('principal_key', name=op.f('uq_principals_principal_key'))
    )
    op.create_table('agents',
    sa.Column('agent_key', sa.String(length=8), nullable=False),
    sa.Column('channel_key', sa.String(length=8), nullable=False),
    sa.Column('display_name', sa.String(length=100), nullable=False),
    sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("agent_key IN ('m16', 'm17')", name=op.f('ck_agents_agent_key')),
    sa.ForeignKeyConstraint(['channel_key'], ['channels.channel_key'], name='fk_agents_channel_key'),
    sa.PrimaryKeyConstraint('agent_key', name=op.f('pk_agents')),
    sa.UniqueConstraint('channel_key', name=op.f('uq_agents_channel_key'))
    )
    op.create_foreign_key('fk_channels_agent_key', 'channels', 'agents', ['agent_key'], ['agent_key'])
    op.create_table('credentials',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('key_id', sa.String(length=12), nullable=False),
    sa.Column('principal_id', sa.Uuid(), nullable=False),
    sa.Column('credential_type', sa.String(length=32), nullable=False),
    sa.Column('family_id', sa.Uuid(), nullable=True),
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('issuer', sa.String(length=255), nullable=True),
    sa.Column('audience', sa.String(length=500), nullable=True),
    sa.Column('scopes', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('rotated_from', sa.Uuid(), nullable=True),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("(credential_type = 'oauth_access') = (family_id IS NOT NULL)", name=op.f('ck_credentials_family_only_for_oauth')),
    sa.CheckConstraint("(credential_type = 'oauth_access') = (issuer IS NOT NULL AND audience IS NOT NULL AND scopes IS NOT NULL)", name=op.f('ck_credentials_oauth_fields_for_oauth')),
    sa.CheckConstraint("credential_type IN ('agent_bearer', 'admin_bearer', 'approver_bearer', 'oauth_access')", name=op.f('ck_credentials_credential_type')),
    sa.CheckConstraint("key_id ~ '^[a-z0-9]{12}$'", name=op.f('ck_credentials_key_id_format')),
    sa.CheckConstraint("token_hash ~ '^[0-9a-f]{64}$'", name=op.f('ck_credentials_token_hash_format')),
    sa.CheckConstraint('rotated_from IS NULL OR rotated_from <> id', name=op.f('ck_credentials_rotation_not_self')),
    sa.ForeignKeyConstraint(['created_by'], ['principals.id'], name='fk_credentials_created_by_principals'),
    sa.ForeignKeyConstraint(['principal_id'], ['principals.id'], name='fk_credentials_principal_id_principals'),
    sa.ForeignKeyConstraint(['rotated_from'], ['credentials.id'], name='fk_credentials_rotated_from_credentials', ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_credentials')),
    sa.UniqueConstraint('key_id', name=op.f('uq_credentials_key_id'))
    )
    op.create_index('ix_credentials_principal_type', 'credentials', ['principal_id', 'credential_type'], unique=False)
    op.create_table('idempotency_records',
    sa.Column('principal_id', sa.Uuid(), nullable=False),
    sa.Column('tool_name', sa.String(length=100), nullable=False),
    sa.Column('idempotency_key', sa.String(length=160), nullable=False),
    sa.Column('request_hash', sa.String(length=64), nullable=False),
    sa.Column('response_status', sa.Integer(), nullable=False),
    sa.Column('response_body', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("request_hash ~ '^[0-9a-f]{64}$'", name=op.f('ck_idempotency_records_request_hash_format')),
    sa.ForeignKeyConstraint(['principal_id'], ['principals.id'], name='fk_idempotency_records_principal_id_principals'),
    sa.PrimaryKeyConstraint('principal_id', 'tool_name', 'idempotency_key', name=op.f('pk_idempotency_records'))
    )
    op.create_index('ix_idempotency_records_expires_at', 'idempotency_records', ['expires_at'], unique=False)
    op.create_table('oauth_authorization_codes',
    sa.Column('code_hash', sa.String(length=64), nullable=False),
    sa.Column('client_id', sa.String(length=200), nullable=False),
    sa.Column('principal_id', sa.Uuid(), nullable=False),
    sa.Column('redirect_uri', sa.Text(), nullable=False),
    sa.Column('code_challenge', sa.String(length=200), nullable=False),
    sa.Column('scopes', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('family_id', sa.Uuid(), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('consumed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("code_hash ~ '^[0-9a-f]{64}$'", name=op.f('ck_oauth_authorization_codes_code_hash_format')),
    sa.ForeignKeyConstraint(['client_id'], ['oauth_clients.client_id'], name='fk_oauth_authorization_codes_client_id'),
    sa.ForeignKeyConstraint(['principal_id'], ['principals.id'], name='fk_oauth_authorization_codes_principal_id_principals'),
    sa.PrimaryKeyConstraint('code_hash', name=op.f('pk_oauth_authorization_codes'))
    )
    op.create_table('oauth_consent_codes',
    sa.Column('code_hash', sa.String(length=64), nullable=False),
    sa.Column('principal_id', sa.Uuid(), nullable=False),
    sa.Column('failed_attempts', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('consumed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("code_hash ~ '^[0-9a-f]{64}$'", name=op.f('ck_oauth_consent_codes_code_hash_format')),
    sa.ForeignKeyConstraint(['principal_id'], ['principals.id'], name='fk_oauth_consent_codes_principal_id_principals'),
    sa.PrimaryKeyConstraint('code_hash', name=op.f('pk_oauth_consent_codes'))
    )
    op.create_table('oauth_refresh_tokens',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('family_id', sa.Uuid(), nullable=False),
    sa.Column('principal_id', sa.Uuid(), nullable=False),
    sa.Column('client_id', sa.String(length=200), nullable=False),
    sa.Column('scopes', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('replaced_by', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("token_hash ~ '^[0-9a-f]{64}$'", name=op.f('ck_oauth_refresh_tokens_token_hash_format')),
    sa.ForeignKeyConstraint(['client_id'], ['oauth_clients.client_id'], name='fk_oauth_refresh_tokens_client_id'),
    sa.ForeignKeyConstraint(['principal_id'], ['principals.id'], name='fk_oauth_refresh_tokens_principal_id_principals'),
    sa.ForeignKeyConstraint(['replaced_by'], ['oauth_refresh_tokens.id'], name='fk_oauth_refresh_tokens_replaced_by_oauth_refresh_tokens', ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_oauth_refresh_tokens')),
    sa.UniqueConstraint('token_hash', name=op.f('uq_oauth_refresh_tokens_token_hash'))
    )
    op.create_index('ix_oauth_refresh_tokens_family_id', 'oauth_refresh_tokens', ['family_id'], unique=False)
    op.create_table('tasks',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('channel_key', sa.String(length=8), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('acceptance_criteria', sa.Text(), nullable=False),
    sa.Column('priority', sa.SmallInteger(), nullable=False),
    sa.Column('status', sa.String(length=16), server_default=sa.text("'pending'"), nullable=False),
    sa.Column('assigned_agent_key', sa.String(length=8), nullable=True),
    sa.Column('version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.Column('created_by_principal_id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('assigned_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('review_requested_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("(status = 'pending' AND assigned_agent_key IS NULL) OR (status <> 'pending' AND assigned_agent_key IS NOT NULL)", name=op.f('ck_tasks_assignee_matches_status')),
    sa.CheckConstraint("status IN ('pending', 'assigned', 'in_progress', 'review', 'completed')", name=op.f('ck_tasks_status')),
    sa.CheckConstraint('assigned_agent_key IS NULL OR assigned_agent_key = channel_key', name=op.f('ck_tasks_assignee_matches_channel')),
    sa.CheckConstraint('priority BETWEEN 0 AND 100', name=op.f('ck_tasks_priority_range')),
    sa.ForeignKeyConstraint(['assigned_agent_key'], ['agents.agent_key'], name='fk_tasks_assigned_agent_key_agents'),
    sa.ForeignKeyConstraint(['channel_key'], ['channels.channel_key'], name='fk_tasks_channel_key_channels'),
    sa.ForeignKeyConstraint(['created_by_principal_id'], ['principals.id'], name='fk_tasks_created_by_principal_id_principals'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_tasks'))
    )
    op.create_index('ix_tasks_channel_status', 'tasks', ['channel_key', 'status', 'priority', 'created_at'], unique=False)
    op.create_index('uq_tasks_active_per_agent', 'tasks', ['assigned_agent_key'], unique=True, postgresql_where=sa.text("status IN ('in_progress', 'review')"))
    op.create_table('blockers',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('task_id', sa.Uuid(), nullable=False),
    sa.Column('agent_key', sa.String(length=8), nullable=False),
    sa.Column('severity', sa.String(length=16), nullable=False),
    sa.Column('needs', sa.String(length=32), nullable=False),
    sa.Column('summary', sa.String(length=500), nullable=False),
    sa.Column('details', sa.String(length=4000), nullable=True),
    sa.Column('status', sa.String(length=16), server_default=sa.text("'open'"), nullable=False),
    sa.Column('resolved_by', sa.Uuid(), nullable=True),
    sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('resolution_note', sa.String(length=2000), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("needs IN ('clarification', 'access', 'dependency', 'environment', 'other')", name=op.f('ck_blockers_needs')),
    sa.CheckConstraint("severity IN ('low', 'medium', 'high', 'critical')", name=op.f('ck_blockers_severity')),
    sa.CheckConstraint("status IN ('open', 'resolved')", name=op.f('ck_blockers_status')),
    sa.ForeignKeyConstraint(['agent_key'], ['agents.agent_key'], name='fk_blockers_agent_key_agents'),
    sa.ForeignKeyConstraint(['resolved_by'], ['principals.id'], name='fk_blockers_resolved_by_principals'),
    sa.ForeignKeyConstraint(['task_id'], ['tasks.id'], name='fk_blockers_task_id_tasks'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_blockers'))
    )
    op.create_index('ix_blockers_task_id_status', 'blockers', ['task_id', 'status'], unique=False)
    op.create_table('progress_reports',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('task_id', sa.Uuid(), nullable=False),
    sa.Column('agent_key', sa.String(length=8), nullable=False),
    sa.Column('sequence', sa.Integer(), nullable=False),
    sa.Column('summary', sa.String(length=2000), nullable=False),
    sa.Column('percent', sa.SmallInteger(), nullable=True),
    sa.Column('branch', sa.String(length=200), nullable=True),
    sa.Column('commit_sha', sa.String(length=40), nullable=True),
    sa.Column('files_touched', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('tests_run', sa.String(length=500), nullable=True),
    sa.Column('next_step', sa.String(length=1000), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('percent IS NULL OR percent BETWEEN 0 AND 100', name=op.f('ck_progress_reports_percent_range')),
    sa.ForeignKeyConstraint(['agent_key'], ['agents.agent_key'], name='fk_progress_reports_agent_key_agents'),
    sa.ForeignKeyConstraint(['task_id'], ['tasks.id'], name='fk_progress_reports_task_id_tasks'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_progress_reports')),
    sa.UniqueConstraint('task_id', 'sequence', name='uq_progress_reports_task_id_sequence')
    )
    op.create_table('reviews',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('task_id', sa.Uuid(), nullable=False),
    sa.Column('requested_by_principal_id', sa.Uuid(), nullable=False),
    sa.Column('submitted_by_agent_key', sa.String(length=8), nullable=False),
    sa.Column('summary', sa.String(length=2000), nullable=False),
    sa.Column('repository', sa.String(length=201), nullable=False),
    sa.Column('branch', sa.String(length=200), nullable=True),
    sa.Column('commit_sha', sa.String(length=40), nullable=False),
    sa.Column('files', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('status', sa.String(length=24), server_default=sa.text("'requested'"), nullable=False),
    sa.Column('decided_by', sa.Uuid(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('decision_note', sa.String(length=2000), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status IN ('requested', 'approved', 'changes_requested')", name=op.f('ck_reviews_status')),
    sa.ForeignKeyConstraint(['decided_by'], ['principals.id'], name='fk_reviews_decided_by_principals'),
    sa.ForeignKeyConstraint(['requested_by_principal_id'], ['principals.id'], name='fk_reviews_requested_by_principal_id_principals'),
    sa.ForeignKeyConstraint(['submitted_by_agent_key'], ['agents.agent_key'], name='fk_reviews_submitted_by_agent_key_agents'),
    sa.ForeignKeyConstraint(['task_id'], ['tasks.id'], name='fk_reviews_task_id_tasks'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_reviews'))
    )
    op.create_index('uq_reviews_open_per_task', 'reviews', ['task_id'], unique=True, postgresql_where=sa.text("status = 'requested'"))
    op.create_table('task_events',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('task_id', sa.Uuid(), nullable=False),
    sa.Column('event_type', sa.String(length=64), nullable=False),
    sa.Column('from_status', sa.String(length=16), nullable=True),
    sa.Column('to_status', sa.String(length=16), nullable=True),
    sa.Column('actor_principal_id', sa.Uuid(), nullable=True),
    sa.Column('actor_role', sa.String(length=32), nullable=True),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['actor_principal_id'], ['principals.id'], name='fk_task_events_actor_principal_id_principals'),
    sa.ForeignKeyConstraint(['task_id'], ['tasks.id'], name='fk_task_events_task_id_tasks'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_task_events'))
    )
    op.create_index('ix_task_events_task_id_created_at', 'task_events', ['task_id', 'created_at'], unique=False)
    op.create_table('test_results',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('task_id', sa.Uuid(), nullable=False),
    sa.Column('agent_key', sa.String(length=8), nullable=False),
    sa.Column('command', sa.String(length=500), nullable=False),
    sa.Column('result', sa.String(length=16), nullable=False),
    sa.Column('exit_code', sa.SmallInteger(), nullable=True),
    sa.Column('tests_total', sa.Integer(), nullable=False),
    sa.Column('tests_passed', sa.Integer(), nullable=False),
    sa.Column('tests_failed', sa.Integer(), nullable=False),
    sa.Column('tests_skipped', sa.Integer(), nullable=False),
    sa.Column('tests_errors', sa.Integer(), nullable=False),
    sa.Column('duration_seconds', sa.Numeric(precision=10, scale=3), nullable=True),
    sa.Column('commit_sha', sa.String(length=40), nullable=True),
    sa.Column('log_excerpt', sa.String(length=4000), nullable=True),
    sa.Column('artifact_refs', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("result IN ('passed', 'failed', 'error')", name=op.f('ck_test_results_result')),
    sa.CheckConstraint('exit_code IS NULL OR exit_code BETWEEN 0 AND 255', name=op.f('ck_test_results_exit_code_range')),
    sa.CheckConstraint('tests_passed + tests_failed + tests_skipped + tests_errors <= tests_total', name=op.f('ck_test_results_counts_within_total')),
    sa.CheckConstraint('tests_passed >= 0 AND tests_failed >= 0 AND tests_skipped >= 0 AND tests_errors >= 0', name=op.f('ck_test_results_counts_nonnegative')),
    sa.CheckConstraint('tests_total >= 1', name=op.f('ck_test_results_tests_total_positive')),
    sa.ForeignKeyConstraint(['agent_key'], ['agents.agent_key'], name='fk_test_results_agent_key_agents'),
    sa.ForeignKeyConstraint(['task_id'], ['tasks.id'], name='fk_test_results_task_id_tasks'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_test_results'))
    )
    op.create_index('ix_test_results_task_id_created_at', 'test_results', ['task_id', 'created_at'], unique=False)
    op.create_table('approvals',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('task_id', sa.Uuid(), nullable=False),
    sa.Column('requested_by_principal_id', sa.Uuid(), nullable=False),
    sa.Column('agent_key', sa.String(length=8), nullable=False),
    sa.Column('action_type', sa.String(length=16), nullable=False),
    sa.Column('repository', sa.String(length=201), nullable=False),
    sa.Column('branch', sa.String(length=200), nullable=True),
    sa.Column('target_branch', sa.String(length=200), nullable=True),
    sa.Column('environment', sa.String(length=40), nullable=True),
    sa.Column('commit_sha', sa.String(length=40), nullable=True),
    sa.Column('justification', sa.String(length=4000), nullable=False),
    sa.Column('plan_summary', sa.String(length=4000), nullable=False),
    sa.Column('target_fingerprint', sa.String(length=64), nullable=False),
    sa.Column('fingerprint_key_version', sa.String(length=32), nullable=False),
    sa.Column('review_id', sa.Uuid(), nullable=True),
    sa.Column('prior_approval_id', sa.Uuid(), nullable=True),
    sa.Column('status', sa.String(length=16), server_default=sa.text("'pending'"), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('decided_by', sa.Uuid(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('decision_note', sa.String(length=2000), nullable=True),
    sa.Column('consumed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('consumed_by', sa.Uuid(), nullable=True),
    sa.Column('consumption_outcome', sa.String(length=16), nullable=True),
    sa.Column('consumption_evidence', sa.String(length=4000), nullable=True),
    sa.Column('consumed_result_commit_sha', sa.String(length=40), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("action_type IN ('git_commit', 'git_merge', 'deploy')", name=op.f('ck_approvals_action_type')),
    sa.CheckConstraint("consumption_outcome IS NULL OR consumption_outcome IN ('executed', 'failed')", name=op.f('ck_approvals_consumption_outcome')),
    sa.CheckConstraint("status IN ('pending', 'approved', 'denied', 'expired', 'consumed')", name=op.f('ck_approvals_status')),
    sa.CheckConstraint("target_fingerprint ~ '^[0-9a-f]{64}$'", name=op.f('ck_approvals_target_fingerprint_format')),
    sa.CheckConstraint('decided_by IS NULL OR decided_by <> requested_by_principal_id', name=op.f('ck_approvals_approver_is_not_requester')),
    sa.ForeignKeyConstraint(['agent_key'], ['agents.agent_key'], name='fk_approvals_agent_key_agents'),
    sa.ForeignKeyConstraint(['consumed_by'], ['principals.id'], name='fk_approvals_consumed_by_principals'),
    sa.ForeignKeyConstraint(['decided_by'], ['principals.id'], name='fk_approvals_decided_by_principals'),
    sa.ForeignKeyConstraint(['prior_approval_id'], ['approvals.id'], name='fk_approvals_prior_approval_id_approvals'),
    sa.ForeignKeyConstraint(['requested_by_principal_id'], ['principals.id'], name='fk_approvals_requested_by_principal_id_principals'),
    sa.ForeignKeyConstraint(['review_id'], ['reviews.id'], name='fk_approvals_review_id_reviews'),
    sa.ForeignKeyConstraint(['task_id'], ['tasks.id'], name='fk_approvals_task_id_tasks'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_approvals'))
    )
    op.create_index('ix_approvals_status_expires_at', 'approvals', ['status', 'expires_at'], unique=False, postgresql_where=sa.text("status IN ('pending', 'approved')"))
    op.create_index('ix_approvals_task_id', 'approvals', ['task_id'], unique=False)
    # ### end Alembic commands ###


def downgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_index('ix_approvals_task_id', table_name='approvals')
    op.drop_index('ix_approvals_status_expires_at', table_name='approvals', postgresql_where=sa.text("status IN ('pending', 'approved')"))
    op.drop_table('approvals')
    op.drop_index('ix_test_results_task_id_created_at', table_name='test_results')
    op.drop_table('test_results')
    op.drop_index('ix_task_events_task_id_created_at', table_name='task_events')
    op.drop_table('task_events')
    op.drop_index('uq_reviews_open_per_task', table_name='reviews', postgresql_where=sa.text("status = 'requested'"))
    op.drop_table('reviews')
    op.drop_table('progress_reports')
    op.drop_index('ix_blockers_task_id_status', table_name='blockers')
    op.drop_table('blockers')
    op.drop_index('uq_tasks_active_per_agent', table_name='tasks', postgresql_where=sa.text("status IN ('in_progress', 'review')"))
    op.drop_index('ix_tasks_channel_status', table_name='tasks')
    op.drop_table('tasks')
    op.drop_index('ix_oauth_refresh_tokens_family_id', table_name='oauth_refresh_tokens')
    op.drop_table('oauth_refresh_tokens')
    op.drop_table('oauth_consent_codes')
    op.drop_table('oauth_authorization_codes')
    op.drop_index('ix_idempotency_records_expires_at', table_name='idempotency_records')
    op.drop_table('idempotency_records')
    op.drop_index('ix_credentials_principal_type', table_name='credentials')
    op.drop_table('credentials')
    op.drop_constraint('fk_channels_agent_key', 'channels', type_='foreignkey')
    op.drop_table('agents')
    op.drop_table('principals')
    op.drop_table('oauth_clients')
    op.drop_table('channels')
    op.drop_index('ix_audit_log_principal_id', table_name='audit_log')
    op.drop_index('ix_audit_log_occurred_at', table_name='audit_log')
    op.drop_table('audit_log')
    # ### end Alembic commands ###
