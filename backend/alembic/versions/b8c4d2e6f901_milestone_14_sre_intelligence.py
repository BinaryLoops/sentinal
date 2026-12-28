"""milestone 14 sre intelligence, slo management and error budget engine

Revision ID: b8c4d2e6f901
Revises: 7c3b27a37a89
Create Date: 2026-12-27 00:00:00.000000+00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'b8c4d2e6f901'
down_revision: Union[str, None] = '7c3b27a37a89'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _org_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ['organization_id'],
        ['organizations.id'],
        name=op.f(f'fk_{table}_organization_id_organizations'),
        ondelete='RESTRICT',
    )


def upgrade() -> None:
    op.create_table(
        'slos',
        sa.Column('service_id', sa.Uuid(), nullable=False),
        sa.Column('telemetry_target_id', sa.Uuid(), nullable=True),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('description', sa.String(length=1000), nullable=False),
        sa.Column(
            'sli_type',
            sa.Enum(
                'availability', 'latency', 'error_rate', 'throughput', 'processing', 'custom',
                name='slitype', native_enum=False, length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            'data_source',
            sa.Enum(
                'service_checks', 'telemetry_metric',
                name='slodatasource', native_enum=False, length=32,
            ),
            nullable=False,
        ),
        sa.Column('metric_name', sa.String(length=64), nullable=True),
        sa.Column(
            'metric_comparator',
            sa.Enum('>=', '>', '<=', '<', '==', name='metriccomparator', native_enum=False, length=32),
            nullable=True,
        ),
        sa.Column('threshold_value', sa.Float(), nullable=True),
        sa.Column('threshold_unit', sa.String(length=32), nullable=True),
        sa.Column('target_percent', sa.Float(), nullable=False),
        sa.Column('window_days', sa.Integer(), nullable=False),
        sa.Column('evaluation_interval_seconds', sa.Integer(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('owner', sa.String(length=120), nullable=False),
        sa.Column('labels', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
        sa.Column('good_event_definition', sa.String(length=500), nullable=False),
        sa.Column('bad_event_definition', sa.String(length=500), nullable=False),
        sa.Column('burn_policy', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('created_by', sa.Uuid(), nullable=True),
        sa.Column('updated_by', sa.Uuid(), nullable=True),
        sa.Column('last_evaluated_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            'last_status',
            sa.Enum(
                'healthy', 'warning', 'critical', 'exhausted', 'insufficient_data',
                name='errorbudgetstatus', native_enum=False, length=32,
            ),
            nullable=True,
        ),
        sa.Column('last_sli_percent', sa.Float(), nullable=True),
        sa.Column('last_budget_remaining_percent', sa.Float(), nullable=True),
        sa.Column('last_burn_rate', sa.Float(), nullable=True),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column(
            'organization_id',
            sa.Uuid(),
            server_default='00000000-0000-0000-0000-000000000001',
            nullable=False,
        ),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint(
            'target_percent > 0 AND target_percent < 100', name=op.f('ck_slos_slos_target_percent_range')
        ),
        sa.CheckConstraint(
            'window_days >= 1 AND window_days <= 365', name=op.f('ck_slos_slos_window_days_range')
        ),
        sa.CheckConstraint(
            'evaluation_interval_seconds >= 30 AND evaluation_interval_seconds <= 86400',
            name=op.f('ck_slos_slos_evaluation_interval_range'),
        ),
        sa.ForeignKeyConstraint(
            ['created_by'], ['users.id'], name=op.f('fk_slos_created_by_users'), ondelete='SET NULL'
        ),
        _org_fk('slos'),
        sa.ForeignKeyConstraint(
            ['service_id'], ['services.id'], name=op.f('fk_slos_service_id_services'), ondelete='CASCADE'
        ),
        sa.ForeignKeyConstraint(
            ['telemetry_target_id'],
            ['infra_targets.id'],
            name=op.f('fk_slos_telemetry_target_id_infra_targets'),
            ondelete='SET NULL',
        ),
        sa.ForeignKeyConstraint(
            ['updated_by'], ['users.id'], name=op.f('fk_slos_updated_by_users'), ondelete='SET NULL'
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_slos')),
        sa.UniqueConstraint('organization_id', 'service_id', 'name', name='uq_slos_org_service_name'),
    )
    op.create_index(op.f('ix_slos_organization_id'), 'slos', ['organization_id'], unique=False)
    op.create_index(op.f('ix_slos_service_id'), 'slos', ['service_id'], unique=False)
    op.create_index(op.f('ix_slos_telemetry_target_id'), 'slos', ['telemetry_target_id'], unique=False)
    op.create_index(op.f('ix_slos_sli_type'), 'slos', ['sli_type'], unique=False)
    op.create_index(op.f('ix_slos_data_source'), 'slos', ['data_source'], unique=False)
    op.create_index(op.f('ix_slos_is_active'), 'slos', ['is_active'], unique=False)
    op.create_index(op.f('ix_slos_last_status'), 'slos', ['last_status'], unique=False)

    op.create_table(
        'slo_versions',
        sa.Column('slo_id', sa.Uuid(), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('change_type', sa.String(length=16), nullable=False),
        sa.Column('change_summary', sa.String(length=500), nullable=False),
        sa.Column('changed_fields', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False),
        sa.Column('snapshot', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
        sa.Column('changed_by', sa.Uuid(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ['changed_by'], ['users.id'], name=op.f('fk_slo_versions_changed_by_users'), ondelete='SET NULL'
        ),
        sa.ForeignKeyConstraint(
            ['slo_id'], ['slos.id'], name=op.f('fk_slo_versions_slo_id_slos'), ondelete='CASCADE'
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_slo_versions')),
        sa.UniqueConstraint('slo_id', 'version', name='uq_slo_versions_slo_version'),
    )
    op.create_index(op.f('ix_slo_versions_slo_id'), 'slo_versions', ['slo_id'], unique=False)

    op.create_table(
        'slo_budget_snapshots',
        sa.Column('slo_id', sa.Uuid(), nullable=False),
        sa.Column('as_of', sa.DateTime(timezone=True), nullable=False),
        sa.Column('window_start', sa.DateTime(timezone=True), nullable=False),
        sa.Column('window_end', sa.DateTime(timezone=True), nullable=False),
        sa.Column('window_minutes', sa.Integer(), nullable=False),
        sa.Column('target_percent', sa.Float(), nullable=False),
        sa.Column('total_events', sa.Integer(), nullable=False),
        sa.Column('good_events', sa.Integer(), nullable=False),
        sa.Column('bad_events', sa.Integer(), nullable=False),
        sa.Column('excluded_events', sa.Integer(), nullable=False),
        sa.Column('sli_percent', sa.Float(), nullable=True),
        sa.Column('allowed_bad_ratio', sa.Float(), nullable=False),
        sa.Column('budget_total_minutes', sa.Float(), nullable=False),
        sa.Column('budget_consumed_minutes', sa.Float(), nullable=False),
        sa.Column('budget_remaining_minutes', sa.Float(), nullable=False),
        sa.Column('budget_remaining_percent', sa.Float(), nullable=True),
        sa.Column('burn_rate', sa.Float(), nullable=True),
        sa.Column('burn_classification', sa.String(length=16), nullable=False),
        sa.Column('time_to_exhaustion_minutes', sa.Float(), nullable=True),
        sa.Column(
            'status',
            sa.Enum(
                'healthy', 'warning', 'critical', 'exhausted', 'insufficient_data',
                name='errorbudgetstatus', native_enum=False, length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            'data_quality_status',
            sa.Enum(
                'ok', 'partial', 'stale', 'missing', 'invalid',
                name='dataqualitystatus', native_enum=False, length=32,
            ),
            nullable=False,
        ),
        sa.Column('data_quality', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
        sa.Column('computed_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column(
            'organization_id',
            sa.Uuid(),
            server_default='00000000-0000-0000-0000-000000000001',
            nullable=False,
        ),
        _org_fk('slo_budget_snapshots'),
        sa.ForeignKeyConstraint(
            ['slo_id'], ['slos.id'], name=op.f('fk_slo_budget_snapshots_slo_id_slos'), ondelete='CASCADE'
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_slo_budget_snapshots')),
        sa.UniqueConstraint('slo_id', 'as_of', name='uq_slo_budget_snapshots_slo_as_of'),
    )
    op.create_index(
        op.f('ix_slo_budget_snapshots_organization_id'),
        'slo_budget_snapshots',
        ['organization_id'],
        unique=False,
    )
    op.create_index(op.f('ix_slo_budget_snapshots_slo_id'), 'slo_budget_snapshots', ['slo_id'], unique=False)
    op.create_index(op.f('ix_slo_budget_snapshots_as_of'), 'slo_budget_snapshots', ['as_of'], unique=False)

    op.create_table(
        'slo_burn_rate_samples',
        sa.Column('slo_id', sa.Uuid(), nullable=False),
        sa.Column('observed_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('rule', sa.String(length=32), nullable=False),
        sa.Column('window_seconds', sa.Integer(), nullable=False),
        sa.Column('good_events', sa.Integer(), nullable=False),
        sa.Column('bad_events', sa.Integer(), nullable=False),
        sa.Column('total_events', sa.Integer(), nullable=False),
        sa.Column('sli_percent', sa.Float(), nullable=True),
        sa.Column('burn_rate', sa.Float(), nullable=True),
        sa.Column('threshold', sa.Float(), nullable=True),
        sa.Column('exceeded', sa.Boolean(), nullable=False),
        sa.Column(
            'status',
            sa.Enum(
                'healthy', 'warning', 'critical', 'exhausted', 'insufficient_data',
                name='errorbudgetstatus', native_enum=False, length=32,
            ),
            nullable=False,
        ),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column(
            'organization_id',
            sa.Uuid(),
            server_default='00000000-0000-0000-0000-000000000001',
            nullable=False,
        ),
        _org_fk('slo_burn_rate_samples'),
        sa.ForeignKeyConstraint(
            ['slo_id'], ['slos.id'], name=op.f('fk_slo_burn_rate_samples_slo_id_slos'), ondelete='CASCADE'
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_slo_burn_rate_samples')),
        sa.UniqueConstraint(
            'slo_id', 'observed_at', 'rule', 'window_seconds',
            name='uq_slo_burn_rate_samples_slo_observed_rule_window',
        ),
    )
    op.create_index(
        op.f('ix_slo_burn_rate_samples_organization_id'),
        'slo_burn_rate_samples',
        ['organization_id'],
        unique=False,
    )
    op.create_index(op.f('ix_slo_burn_rate_samples_slo_id'), 'slo_burn_rate_samples', ['slo_id'], unique=False)
    op.create_index(
        op.f('ix_slo_burn_rate_samples_observed_at'), 'slo_burn_rate_samples', ['observed_at'], unique=False
    )

    op.create_table(
        'slo_alerts',
        sa.Column('slo_id', sa.Uuid(), nullable=False),
        sa.Column(
            'rule',
            sa.Enum(
                'fast_burn', 'slow_burn', 'ticket_burn', 'budget_exhausted',
                name='sloalertrule', native_enum=False, length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            'severity',
            sa.Enum('critical', 'high', 'medium', 'low', name='alertseverity', native_enum=False, length=32),
            nullable=False,
        ),
        sa.Column(
            'status',
            sa.Enum(
                'ok', 'pending', 'firing', 'suppressed', 'resolved',
                name='sloalertstatus', native_enum=False, length=32,
            ),
            nullable=False,
        ),
        sa.Column('threshold', sa.Float(), nullable=False),
        sa.Column('short_window_seconds', sa.Integer(), nullable=True),
        sa.Column('long_window_seconds', sa.Integer(), nullable=True),
        sa.Column('short_burn_rate', sa.Float(), nullable=True),
        sa.Column('long_burn_rate', sa.Float(), nullable=True),
        sa.Column('max_burn_rate', sa.Float(), nullable=True),
        sa.Column('message', sa.String(length=500), nullable=False),
        sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
        sa.Column('first_triggered_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_evaluated_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('linked_alert_id', sa.Uuid(), nullable=True),
        sa.Column('linked_incident_id', sa.Uuid(), nullable=True),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column(
            'organization_id',
            sa.Uuid(),
            server_default='00000000-0000-0000-0000-000000000001',
            nullable=False,
        ),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(
            ['linked_alert_id'], ['alerts.id'], name=op.f('fk_slo_alerts_linked_alert_id_alerts'), ondelete='SET NULL'
        ),
        sa.ForeignKeyConstraint(
            ['linked_incident_id'],
            ['incidents.id'],
            name=op.f('fk_slo_alerts_linked_incident_id_incidents'),
            ondelete='SET NULL',
        ),
        _org_fk('slo_alerts'),
        sa.ForeignKeyConstraint(
            ['slo_id'], ['slos.id'], name=op.f('fk_slo_alerts_slo_id_slos'), ondelete='CASCADE'
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_slo_alerts')),
        sa.UniqueConstraint('slo_id', 'rule', name='uq_slo_alerts_slo_rule'),
    )
    op.create_index(op.f('ix_slo_alerts_organization_id'), 'slo_alerts', ['organization_id'], unique=False)
    op.create_index(op.f('ix_slo_alerts_slo_id'), 'slo_alerts', ['slo_id'], unique=False)
    op.create_index(op.f('ix_slo_alerts_status'), 'slo_alerts', ['status'], unique=False)
    op.create_index(op.f('ix_slo_alerts_linked_alert_id'), 'slo_alerts', ['linked_alert_id'], unique=False)
    op.create_index(op.f('ix_slo_alerts_linked_incident_id'), 'slo_alerts', ['linked_incident_id'], unique=False)

    op.create_table(
        'slo_alert_transitions',
        sa.Column('alert_id', sa.Uuid(), nullable=False),
        sa.Column('slo_id', sa.Uuid(), nullable=False),
        sa.Column('from_status', sa.String(length=16), nullable=True),
        sa.Column('to_status', sa.String(length=16), nullable=False),
        sa.Column('reason', sa.String(length=255), nullable=False),
        sa.Column('burn_rate', sa.Float(), nullable=True),
        sa.Column('observed_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column(
            'organization_id',
            sa.Uuid(),
            server_default='00000000-0000-0000-0000-000000000001',
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ['alert_id'],
            ['slo_alerts.id'],
            name=op.f('fk_slo_alert_transitions_alert_id_slo_alerts'),
            ondelete='CASCADE',
        ),
        _org_fk('slo_alert_transitions'),
        sa.ForeignKeyConstraint(
            ['slo_id'], ['slos.id'], name=op.f('fk_slo_alert_transitions_slo_id_slos'), ondelete='CASCADE'
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_slo_alert_transitions')),
    )
    op.create_index(
        op.f('ix_slo_alert_transitions_organization_id'),
        'slo_alert_transitions',
        ['organization_id'],
        unique=False,
    )
    op.create_index(
        op.f('ix_slo_alert_transitions_alert_id'), 'slo_alert_transitions', ['alert_id'], unique=False
    )
    op.create_index(op.f('ix_slo_alert_transitions_slo_id'), 'slo_alert_transitions', ['slo_id'], unique=False)

    op.create_table(
        'slo_incident_links',
        sa.Column('slo_id', sa.Uuid(), nullable=False),
        sa.Column('incident_id', sa.Uuid(), nullable=False),
        sa.Column(
            'status',
            sa.Enum('open', 'resolved', name='incidentsloimpactstatus', native_enum=False, length=32),
            nullable=False,
        ),
        sa.Column('evidence_sufficient', sa.Boolean(), nullable=False),
        sa.Column('link_basis', sa.String(length=64), nullable=False),
        sa.Column('causal_claim', sa.String(length=64), nullable=False),
        sa.Column('impact_started_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('impact_ended_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('impact_minutes', sa.Float(), nullable=False),
        sa.Column('total_events', sa.Integer(), nullable=False),
        sa.Column('good_events', sa.Integer(), nullable=False),
        sa.Column('bad_events', sa.Integer(), nullable=False),
        sa.Column('sli_percent', sa.Float(), nullable=True),
        sa.Column('estimated_budget_minutes', sa.Float(), nullable=False),
        sa.Column('potential_budget_minutes', sa.Float(), nullable=True),
        sa.Column('actual_budget_minutes', sa.Float(), nullable=True),
        sa.Column('budget_impact_percent', sa.Float(), nullable=True),
        sa.Column('peak_burn_rate', sa.Float(), nullable=True),
        sa.Column('threatens_objective', sa.Boolean(), nullable=False),
        sa.Column('threat_reason', sa.String(length=255), nullable=False),
        sa.Column('actual_impact_recorded_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('notes', sa.String(length=500), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column(
            'organization_id',
            sa.Uuid(),
            server_default='00000000-0000-0000-0000-000000000001',
            nullable=False,
        ),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(
            ['incident_id'],
            ['incidents.id'],
            name=op.f('fk_slo_incident_links_incident_id_incidents'),
            ondelete='CASCADE',
        ),
        _org_fk('slo_incident_links'),
        sa.ForeignKeyConstraint(
            ['slo_id'], ['slos.id'], name=op.f('fk_slo_incident_links_slo_id_slos'), ondelete='CASCADE'
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_slo_incident_links')),
        sa.UniqueConstraint('slo_id', 'incident_id', name='uq_slo_incident_links_slo_incident'),
    )
    op.create_index(
        op.f('ix_slo_incident_links_organization_id'), 'slo_incident_links', ['organization_id'], unique=False
    )
    op.create_index(op.f('ix_slo_incident_links_slo_id'), 'slo_incident_links', ['slo_id'], unique=False)
    op.create_index(
        op.f('ix_slo_incident_links_incident_id'), 'slo_incident_links', ['incident_id'], unique=False
    )
    op.create_index(op.f('ix_slo_incident_links_status'), 'slo_incident_links', ['status'], unique=False)

    op.create_table(
        'reliability_reports',
        sa.Column('title', sa.String(length=160), nullable=False),
        sa.Column(
            'report_type',
            sa.Enum(
                'weekly', 'monthly', 'budget_consumption', 'service_comparison',
                'incident_impact', 'reliability_trend',
                name='reliabilityreporttype', native_enum=False, length=32,
            ),
            nullable=False,
        ),
        sa.Column('period_start', sa.DateTime(timezone=True), nullable=False),
        sa.Column('period_end', sa.DateTime(timezone=True), nullable=False),
        sa.Column('service_id', sa.Uuid(), nullable=True),
        sa.Column('parameters', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
        sa.Column('summary', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
        sa.Column('content', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
        sa.Column('generated_by', sa.Uuid(), nullable=True),
        sa.Column('generated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column(
            'organization_id',
            sa.Uuid(),
            server_default='00000000-0000-0000-0000-000000000001',
            nullable=False,
        ),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(
            ['generated_by'],
            ['users.id'],
            name=op.f('fk_reliability_reports_generated_by_users'),
            ondelete='SET NULL',
        ),
        _org_fk('reliability_reports'),
        sa.ForeignKeyConstraint(
            ['service_id'],
            ['services.id'],
            name=op.f('fk_reliability_reports_service_id_services'),
            ondelete='SET NULL',
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_reliability_reports')),
    )
    op.create_index(
        op.f('ix_reliability_reports_organization_id'),
        'reliability_reports',
        ['organization_id'],
        unique=False,
    )
    op.create_index(
        op.f('ix_reliability_reports_report_type'), 'reliability_reports', ['report_type'], unique=False
    )
    op.create_index(
        op.f('ix_reliability_reports_service_id'), 'reliability_reports', ['service_id'], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f('ix_reliability_reports_service_id'), table_name='reliability_reports')
    op.drop_index(op.f('ix_reliability_reports_report_type'), table_name='reliability_reports')
    op.drop_index(op.f('ix_reliability_reports_organization_id'), table_name='reliability_reports')
    op.drop_table('reliability_reports')

    op.drop_index(op.f('ix_slo_incident_links_status'), table_name='slo_incident_links')
    op.drop_index(op.f('ix_slo_incident_links_incident_id'), table_name='slo_incident_links')
    op.drop_index(op.f('ix_slo_incident_links_slo_id'), table_name='slo_incident_links')
    op.drop_index(op.f('ix_slo_incident_links_organization_id'), table_name='slo_incident_links')
    op.drop_table('slo_incident_links')

    op.drop_index(op.f('ix_slo_alert_transitions_slo_id'), table_name='slo_alert_transitions')
    op.drop_index(op.f('ix_slo_alert_transitions_alert_id'), table_name='slo_alert_transitions')
    op.drop_index(op.f('ix_slo_alert_transitions_organization_id'), table_name='slo_alert_transitions')
    op.drop_table('slo_alert_transitions')

    op.drop_index(op.f('ix_slo_alerts_linked_incident_id'), table_name='slo_alerts')
    op.drop_index(op.f('ix_slo_alerts_linked_alert_id'), table_name='slo_alerts')
    op.drop_index(op.f('ix_slo_alerts_status'), table_name='slo_alerts')
    op.drop_index(op.f('ix_slo_alerts_slo_id'), table_name='slo_alerts')
    op.drop_index(op.f('ix_slo_alerts_organization_id'), table_name='slo_alerts')
    op.drop_table('slo_alerts')

    op.drop_index(op.f('ix_slo_burn_rate_samples_observed_at'), table_name='slo_burn_rate_samples')
    op.drop_index(op.f('ix_slo_burn_rate_samples_slo_id'), table_name='slo_burn_rate_samples')
    op.drop_index(op.f('ix_slo_burn_rate_samples_organization_id'), table_name='slo_burn_rate_samples')
    op.drop_table('slo_burn_rate_samples')

    op.drop_index(op.f('ix_slo_budget_snapshots_as_of'), table_name='slo_budget_snapshots')
    op.drop_index(op.f('ix_slo_budget_snapshots_slo_id'), table_name='slo_budget_snapshots')
    op.drop_index(op.f('ix_slo_budget_snapshots_organization_id'), table_name='slo_budget_snapshots')
    op.drop_table('slo_budget_snapshots')

    op.drop_index(op.f('ix_slo_versions_slo_id'), table_name='slo_versions')
    op.drop_table('slo_versions')

    op.drop_index(op.f('ix_slos_last_status'), table_name='slos')
    op.drop_index(op.f('ix_slos_is_active'), table_name='slos')
    op.drop_index(op.f('ix_slos_data_source'), table_name='slos')
    op.drop_index(op.f('ix_slos_sli_type'), table_name='slos')
    op.drop_index(op.f('ix_slos_telemetry_target_id'), table_name='slos')
    op.drop_index(op.f('ix_slos_service_id'), table_name='slos')
    op.drop_index(op.f('ix_slos_organization_id'), table_name='slos')
    op.drop_table('slos')
