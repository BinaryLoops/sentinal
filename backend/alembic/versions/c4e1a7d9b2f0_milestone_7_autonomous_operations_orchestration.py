"""milestone 7 autonomous operations orchestration

Revision ID: c4e1a7d9b2f0
Revises: 60a68c73f29d
Create Date: 2026-12-24 19:30:00.000000+00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'c4e1a7d9b2f0'
down_revision: Union[str, None] = '60a68c73f29d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'orchestration_settings',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('enabled', sa.Boolean(), server_default='true', nullable=False),
        sa.Column('autonomy_level', sa.Integer(), server_default='0', nullable=False),
        sa.Column('worker_interval_seconds', sa.Integer(), server_default='5', nullable=False),
        sa.Column('max_concurrent_executions', sa.Integer(), server_default='2', nullable=False),
        sa.Column('max_attempts', sa.Integer(), server_default='3', nullable=False),
        sa.Column('stage_timeout_seconds', sa.Integer(), server_default='300', nullable=False),
        sa.Column('retry_backoff_seconds', sa.Integer(), server_default='5', nullable=False),
        sa.Column('min_rca_confidence', sa.Float(), server_default='0.5', nullable=False),
        sa.Column('approval_wait_minutes', sa.Integer(), server_default='60', nullable=False),
        sa.Column('lease_seconds', sa.Integer(), server_default='60', nullable=False),
        sa.Column('updated_by', sa.Uuid(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['updated_by'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_table(
        'workflow_runs',
        sa.Column('number', sa.Integer(), sa.Identity(), nullable=False),
        sa.Column('incident_id', sa.Uuid(), nullable=False),
        sa.Column('state', sa.String(length=32), nullable=False),
        sa.Column('status', sa.String(length=32), nullable=False),
        sa.Column('autonomy_level', sa.Integer(), nullable=False),
        sa.Column('priority', sa.Integer(), nullable=False),
        sa.Column('group_key', sa.String(length=160), nullable=True),
        sa.Column('trigger', sa.String(length=32), nullable=False),
        sa.Column('investigation_id', sa.Uuid(), nullable=True),
        sa.Column('plan_id', sa.Uuid(), nullable=True),
        sa.Column('execution_run_id', sa.Uuid(), nullable=True),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('max_attempts', sa.Integer(), nullable=False),
        sa.Column('checkpoint', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
        sa.Column('decision', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
        sa.Column('report', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('last_error', sa.Text(), nullable=True),
        sa.Column('dead_letter_reason', sa.String(length=64), nullable=True),
        sa.Column('next_run_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('lease_owner', sa.String(length=120), nullable=True),
        sa.Column('lease_expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('cancel_requested', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('cancelled_by', sa.Uuid(), nullable=True),
        sa.Column('created_by', sa.Uuid(), nullable=True),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['incident_id'], ['incidents.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['investigation_id'], ['investigations.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['plan_id'], ['remediation_plans.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['execution_run_id'], ['execution_runs.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['cancelled_by'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('incident_id', name='uq_workflow_runs_incident'),
        sa.UniqueConstraint('number'),
    )
    op.create_index('ix_workflow_runs_state', 'workflow_runs', ['state'])
    op.create_index('ix_workflow_runs_status', 'workflow_runs', ['status'])
    op.create_index('ix_workflow_runs_priority', 'workflow_runs', ['priority'])
    op.create_index('ix_workflow_runs_next_run_at', 'workflow_runs', ['next_run_at'])
    op.create_index('ix_workflow_runs_incident_id', 'workflow_runs', ['incident_id'])
    op.create_index('ix_workflow_runs_group_key', 'workflow_runs', ['group_key'])
    op.create_table(
        'workflow_transitions',
        sa.Column('run_id', sa.Uuid(), nullable=False),
        sa.Column('sequence', sa.Integer(), nullable=False),
        sa.Column('from_state', sa.String(length=32), nullable=True),
        sa.Column('to_state', sa.String(length=32), nullable=False),
        sa.Column('action', sa.String(length=48), nullable=False),
        sa.Column('actor_id', sa.Uuid(), nullable=True),
        sa.Column('actor_email', sa.String(length=255), nullable=False),
        sa.Column('autonomy_level', sa.Integer(), nullable=False),
        sa.Column('detail', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
        sa.Column('duration_ms', sa.Integer(), nullable=True),
        sa.Column('idempotency_key', sa.String(length=160), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(['run_id'], ['workflow_runs.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['actor_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('run_id', 'sequence', name='uq_workflow_transition_seq'),
        sa.UniqueConstraint('idempotency_key'),
    )
    op.create_index('ix_workflow_transitions_run_id', 'workflow_transitions', ['run_id'])
    op.create_index('ix_workflow_transitions_created_at', 'workflow_transitions', ['created_at'])
    op.create_table(
        'workflow_dead_letters',
        sa.Column('run_id', sa.Uuid(), nullable=False),
        sa.Column('incident_id', sa.Uuid(), nullable=False),
        sa.Column('state', sa.String(length=32), nullable=False),
        sa.Column('reason', sa.String(length=64), nullable=False),
        sa.Column('detail', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('resolved_by', sa.Uuid(), nullable=True),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['run_id'], ['workflow_runs.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['incident_id'], ['incidents.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['resolved_by'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_workflow_dead_letters_run_id', 'workflow_dead_letters', ['run_id'])
    op.create_index('ix_workflow_dead_letters_incident_id', 'workflow_dead_letters', ['incident_id'])


def downgrade() -> None:
    op.drop_table('workflow_dead_letters')
    op.drop_table('workflow_transitions')
    op.drop_index('ix_workflow_runs_group_key', table_name='workflow_runs')
    op.drop_index('ix_workflow_runs_incident_id', table_name='workflow_runs')
    op.drop_index('ix_workflow_runs_next_run_at', table_name='workflow_runs')
    op.drop_index('ix_workflow_runs_priority', table_name='workflow_runs')
    op.drop_index('ix_workflow_runs_status', table_name='workflow_runs')
    op.drop_index('ix_workflow_runs_state', table_name='workflow_runs')
    op.drop_table('workflow_runs')
    op.drop_table('orchestration_settings')
