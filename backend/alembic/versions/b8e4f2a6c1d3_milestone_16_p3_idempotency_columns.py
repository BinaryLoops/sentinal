"""milestone 16 p3 idempotency columns

Revision ID: b8e4f2a6c1d3
Revises: a7d3e91c5b42
Create Date: 2027-01-01 00:00:00.000000+00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'b8e4f2a6c1d3'
down_revision: Union[str, None] = 'a7d3e91c5b42'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('service_reliability_profiles', sa.Column('idempotency_key', sa.String(length=160), nullable=True))
    op.add_column('service_reliability_profiles', sa.Column('idempotency_fingerprint', sa.String(length=64), nullable=True))
    op.create_index(
        'uq_service_reliability_profiles_org_idempotency',
        'service_reliability_profiles',
        ['organization_id', 'idempotency_key'],
        unique=True,
        postgresql_where=sa.text('idempotency_key IS NOT NULL'),
    )

    op.add_column('reliability_analyses', sa.Column('idempotency_fingerprint', sa.String(length=64), nullable=True))

    op.add_column('reliability_findings', sa.Column('idempotency_key', sa.String(length=160), nullable=True))
    op.add_column('reliability_findings', sa.Column('idempotency_fingerprint', sa.String(length=64), nullable=True))
    op.add_column('reliability_findings', sa.Column('last_idempotency_key', sa.String(length=160), nullable=True))
    op.add_column('reliability_findings', sa.Column('last_idempotency_fingerprint', sa.String(length=64), nullable=True))
    op.create_index(
        'uq_reliability_findings_org_idempotency',
        'reliability_findings',
        ['organization_id', 'idempotency_key'],
        unique=True,
        postgresql_where=sa.text('idempotency_key IS NOT NULL'),
    )
    op.create_index(
        'uq_reliability_findings_org_last_idempotency',
        'reliability_findings',
        ['organization_id', 'last_idempotency_key'],
        unique=True,
        postgresql_where=sa.text('last_idempotency_key IS NOT NULL'),
    )

    op.add_column('resilience_score_snapshots', sa.Column('idempotency_key', sa.String(length=160), nullable=True))
    op.add_column('resilience_score_snapshots', sa.Column('idempotency_fingerprint', sa.String(length=64), nullable=True))
    op.create_index(
        'uq_resilience_score_snapshots_org_service_idempotency',
        'resilience_score_snapshots',
        ['organization_id', 'service_id', 'idempotency_key'],
        unique=True,
        postgresql_where=sa.text('idempotency_key IS NOT NULL'),
    )

    op.add_column('service_resilience_controls', sa.Column('last_idempotency_key', sa.String(length=160), nullable=True))
    op.add_column('service_resilience_controls', sa.Column('last_idempotency_fingerprint', sa.String(length=64), nullable=True))
    op.create_index(
        'uq_service_resilience_controls_org_last_idempotency',
        'service_resilience_controls',
        ['organization_id', 'last_idempotency_key'],
        unique=True,
        postgresql_where=sa.text('last_idempotency_key IS NOT NULL'),
    )


def downgrade() -> None:
    op.drop_index('uq_service_resilience_controls_org_last_idempotency', table_name='service_resilience_controls')
    op.drop_column('service_resilience_controls', 'last_idempotency_fingerprint')
    op.drop_column('service_resilience_controls', 'last_idempotency_key')

    op.drop_index('uq_resilience_score_snapshots_org_service_idempotency', table_name='resilience_score_snapshots')
    op.drop_column('resilience_score_snapshots', 'idempotency_fingerprint')
    op.drop_column('resilience_score_snapshots', 'idempotency_key')

    op.drop_index('uq_reliability_findings_org_last_idempotency', table_name='reliability_findings')
    op.drop_index('uq_reliability_findings_org_idempotency', table_name='reliability_findings')
    op.drop_column('reliability_findings', 'last_idempotency_fingerprint')
    op.drop_column('reliability_findings', 'last_idempotency_key')
    op.drop_column('reliability_findings', 'idempotency_fingerprint')
    op.drop_column('reliability_findings', 'idempotency_key')

    op.drop_column('reliability_analyses', 'idempotency_fingerprint')

    op.drop_index('uq_service_reliability_profiles_org_idempotency', table_name='service_reliability_profiles')
    op.drop_column('service_reliability_profiles', 'idempotency_fingerprint')
    op.drop_column('service_reliability_profiles', 'idempotency_key')
