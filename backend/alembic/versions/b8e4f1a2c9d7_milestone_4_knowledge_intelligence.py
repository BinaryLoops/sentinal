"""milestone 4 knowledge intelligence

Revision ID: b8e4f1a2c9d7
Revises: 3f7a35f59228
Create Date: 2026-12-24 17:40:00.000000+00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'b8e4f1a2c9d7'
down_revision: Union[str, None] = '3f7a35f59228'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        'knowledge_documents',
        sa.Column('title', sa.String(length=300), nullable=False),
        sa.Column('source_type', sa.String(length=32), nullable=False),
        sa.Column('source_ref', sa.String(length=500), nullable=True),
        sa.Column('summary', sa.Text(), nullable=True),
        sa.Column('tags', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('access_level', sa.String(length=32), nullable=False),
        sa.Column('allowed_roles', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('status', sa.String(length=32), nullable=False),
        sa.Column('ingestion_status', sa.String(length=32), nullable=False),
        sa.Column('current_version', sa.Integer(), nullable=False),
        sa.Column('content_checksum', sa.String(length=64), nullable=False),
        sa.Column('language', sa.String(length=16), nullable=True),
        sa.Column('last_reviewed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('review_flagged_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_by', sa.Uuid(), nullable=True),
        sa.Column('updated_by', sa.Uuid(), nullable=True),
        sa.Column('id', sa.Uuid(), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_knowledge_documents_created_by_users'), ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['updated_by'], ['users.id'], name=op.f('fk_knowledge_documents_updated_by_users'), ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_knowledge_documents')),
    )

    op.create_table(
        'knowledge_document_services',
        sa.Column('document_id', sa.Uuid(), nullable=False),
        sa.Column('service_id', sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(['document_id'], ['knowledge_documents.id'], name=op.f('fk_knowledge_document_services_document_id_knowledge_documents'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['service_id'], ['services.id'], name=op.f('fk_knowledge_document_services_service_id_services'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('document_id', 'service_id', name=op.f('pk_knowledge_document_services')),
    )
    op.create_index(op.f('ix_knowledge_document_services_service_id'), 'knowledge_document_services', ['service_id'], unique=False)

    op.create_table(
        'knowledge_document_versions',
        sa.Column('document_id', sa.Uuid(), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('checksum', sa.String(length=64), nullable=False),
        sa.Column('source_filename', sa.String(length=255), nullable=True),
        sa.Column('mime_type', sa.String(length=128), nullable=False),
        sa.Column('size_bytes', sa.Integer(), nullable=False),
        sa.Column('raw_text', sa.Text(), nullable=False),
        sa.Column('language', sa.String(length=16), nullable=True),
        sa.Column('page_count', sa.Integer(), nullable=True),
        sa.Column('pages', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('ingestion_status', sa.String(length=32), nullable=False),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('chunk_count', sa.Integer(), nullable=False),
        sa.Column('embedding_provider', sa.String(length=64), nullable=True),
        sa.Column('embedding_model', sa.String(length=128), nullable=True),
        sa.Column('embedding_dimension', sa.Integer(), nullable=True),
        sa.Column('is_current', sa.Boolean(), nullable=False),
        sa.Column('created_by', sa.Uuid(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('processed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(['document_id'], ['knowledge_documents.id'], name=op.f('fk_knowledge_document_versions_document_id_knowledge_documents'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_knowledge_document_versions_created_by_users'), ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_knowledge_document_versions')),
        sa.UniqueConstraint('document_id', 'version', name='uq_knowledge_version'),
    )
    op.create_index(op.f('ix_knowledge_document_versions_document_id'), 'knowledge_document_versions', ['document_id'], unique=False)

    op.create_table(
        'knowledge_chunks',
        sa.Column('document_id', sa.Uuid(), nullable=False),
        sa.Column('version_id', sa.Uuid(), nullable=False),
        sa.Column('chunk_index', sa.Integer(), nullable=False),
        sa.Column('heading_path', sa.String(length=1000), nullable=False),
        sa.Column('section_title', sa.String(length=300), nullable=True),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('char_start', sa.Integer(), nullable=False),
        sa.Column('char_end', sa.Integer(), nullable=False),
        sa.Column('page_number', sa.Integer(), nullable=True),
        sa.Column('token_count', sa.Integer(), nullable=False),
        sa.Column('checksum', sa.String(length=64), nullable=False),
        sa.Column('chunk_metadata', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('lexical_vector', postgresql.TSVECTOR(), nullable=True),
        sa.Column('embedding', sa.LargeBinary(), nullable=True),
        sa.Column('embedding_provider', sa.String(length=64), nullable=True),
        sa.Column('embedding_model', sa.String(length=128), nullable=True),
        sa.Column('embedding_dimension', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(['document_id'], ['knowledge_documents.id'], name=op.f('fk_knowledge_chunks_document_id_knowledge_documents'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['version_id'], ['knowledge_document_versions.id'], name=op.f('fk_knowledge_chunks_version_id_knowledge_document_versions'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_knowledge_chunks')),
        sa.UniqueConstraint('version_id', 'chunk_index', name='uq_knowledge_chunk_index'),
    )
    op.create_index('ix_knowledge_chunks_lexical_vector', 'knowledge_chunks', ['lexical_vector'], unique=False, postgresql_using='gin')
    op.create_index('ix_knowledge_chunks_document_version', 'knowledge_chunks', ['document_id', 'version_id'], unique=False)
    op.create_index(op.f('ix_knowledge_chunks_version_id'), 'knowledge_chunks', ['version_id'], unique=False)

    op.create_table(
        'knowledge_queries',
        sa.Column('query_text', sa.Text(), nullable=False),
        sa.Column('normalized_query', sa.String(length=1000), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=True),
        sa.Column('incident_id', sa.Uuid(), nullable=True),
        sa.Column('investigation_id', sa.Uuid(), nullable=True),
        sa.Column('filters', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('weights', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('top_k', sa.Integer(), nullable=False),
        sa.Column('min_score', sa.Float(), nullable=False),
        sa.Column('mode', sa.String(length=32), nullable=False),
        sa.Column('results', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('result_count', sa.Integer(), nullable=False),
        sa.Column('latency_ms', sa.Integer(), nullable=False),
        sa.Column('degraded', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('used_in_report', sa.Boolean(), nullable=False),
        sa.Column('cited_reference_ids', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_knowledge_queries_user_id_users'), ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['incident_id'], ['incidents.id'], name=op.f('fk_knowledge_queries_incident_id_incidents'), ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['investigation_id'], ['investigations.id'], name=op.f('fk_knowledge_queries_investigation_id_investigations'), ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_knowledge_queries')),
    )
    op.create_index(op.f('ix_knowledge_queries_normalized_query'), 'knowledge_queries', ['normalized_query'], unique=False)
    op.create_index(op.f('ix_knowledge_queries_incident_id'), 'knowledge_queries', ['incident_id'], unique=False)
    op.create_index(op.f('ix_knowledge_queries_created_at'), 'knowledge_queries', ['created_at'], unique=False)

    op.create_table(
        'knowledge_feedback',
        sa.Column('query_id', sa.Uuid(), nullable=True),
        sa.Column('document_id', sa.Uuid(), nullable=True),
        sa.Column('chunk_id', sa.Uuid(), nullable=True),
        sa.Column('incident_id', sa.Uuid(), nullable=True),
        sa.Column('user_id', sa.Uuid(), nullable=True),
        sa.Column('kind', sa.String(length=32), nullable=False),
        sa.Column('comment', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(['query_id'], ['knowledge_queries.id'], name=op.f('fk_knowledge_feedback_query_id_knowledge_queries'), ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['document_id'], ['knowledge_documents.id'], name=op.f('fk_knowledge_feedback_document_id_knowledge_documents'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['chunk_id'], ['knowledge_chunks.id'], name=op.f('fk_knowledge_feedback_chunk_id_knowledge_chunks'), ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['incident_id'], ['incidents.id'], name=op.f('fk_knowledge_feedback_incident_id_incidents'), ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_knowledge_feedback_user_id_users'), ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_knowledge_feedback')),
    )
    op.create_index(op.f('ix_knowledge_feedback_query_id'), 'knowledge_feedback', ['query_id'], unique=False)
    op.create_index(op.f('ix_knowledge_feedback_document_id'), 'knowledge_feedback', ['document_id'], unique=False)
    op.create_index(op.f('ix_knowledge_feedback_created_at'), 'knowledge_feedback', ['created_at'], unique=False)

    op.create_table(
        'knowledge_gaps',
        sa.Column('gap_key', sa.String(length=200), nullable=False),
        sa.Column('gap_type', sa.String(length=32), nullable=False),
        sa.Column('service_id', sa.Uuid(), nullable=True),
        sa.Column('title', sa.String(length=300), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('topic', sa.String(length=300), nullable=True),
        sa.Column('evidence', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('priority', sa.String(length=32), nullable=False),
        sa.Column('status', sa.String(length=32), nullable=False),
        sa.Column('occurrences', sa.Integer(), nullable=False),
        sa.Column('first_detected_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('last_detected_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('reviewed_by', sa.Uuid(), nullable=True),
        sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('resolution_note', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(['service_id'], ['services.id'], name=op.f('fk_knowledge_gaps_service_id_services'), ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['reviewed_by'], ['users.id'], name=op.f('fk_knowledge_gaps_reviewed_by_users'), ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_knowledge_gaps')),
        sa.UniqueConstraint('gap_key', name=op.f('uq_knowledge_gaps_gap_key')),
    )
    op.create_index(op.f('ix_knowledge_gaps_service_id'), 'knowledge_gaps', ['service_id'], unique=False)

    op.create_table(
        'knowledge_audit_log',
        sa.Column('actor_id', sa.Uuid(), nullable=True),
        sa.Column('actor_email', sa.String(length=320), nullable=True),
        sa.Column('action', sa.String(length=64), nullable=False),
        sa.Column('entity_type', sa.String(length=32), nullable=False),
        sa.Column('entity_id', sa.Uuid(), nullable=True),
        sa.Column('document_id', sa.Uuid(), nullable=True),
        sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(['actor_id'], ['users.id'], name=op.f('fk_knowledge_audit_log_actor_id_users'), ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['document_id'], ['knowledge_documents.id'], name=op.f('fk_knowledge_audit_log_document_id_knowledge_documents'), ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_knowledge_audit_log')),
    )
    op.create_index(op.f('ix_knowledge_audit_log_action'), 'knowledge_audit_log', ['action'], unique=False)
    op.create_index(op.f('ix_knowledge_audit_log_document_id'), 'knowledge_audit_log', ['document_id'], unique=False)
    op.create_index(op.f('ix_knowledge_audit_log_created_at'), 'knowledge_audit_log', ['created_at'], unique=False)

    op.add_column('investigations', sa.Column('knowledge_references', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False))
    op.add_column('investigations', sa.Column('knowledge_used', sa.Boolean(), server_default=sa.text('false'), nullable=False))


def downgrade() -> None:
    op.drop_column('investigations', 'knowledge_used')
    op.drop_column('investigations', 'knowledge_references')
    op.drop_index(op.f('ix_knowledge_audit_log_created_at'), table_name='knowledge_audit_log')
    op.drop_index(op.f('ix_knowledge_audit_log_document_id'), table_name='knowledge_audit_log')
    op.drop_index(op.f('ix_knowledge_audit_log_action'), table_name='knowledge_audit_log')
    op.drop_table('knowledge_audit_log')
    op.drop_index(op.f('ix_knowledge_gaps_service_id'), table_name='knowledge_gaps')
    op.drop_table('knowledge_gaps')
    op.drop_index(op.f('ix_knowledge_feedback_created_at'), table_name='knowledge_feedback')
    op.drop_index(op.f('ix_knowledge_feedback_document_id'), table_name='knowledge_feedback')
    op.drop_index(op.f('ix_knowledge_feedback_query_id'), table_name='knowledge_feedback')
    op.drop_table('knowledge_feedback')
    op.drop_index(op.f('ix_knowledge_queries_created_at'), table_name='knowledge_queries')
    op.drop_index(op.f('ix_knowledge_queries_incident_id'), table_name='knowledge_queries')
    op.drop_index(op.f('ix_knowledge_queries_normalized_query'), table_name='knowledge_queries')
    op.drop_table('knowledge_queries')
    op.drop_index(op.f('ix_knowledge_chunks_version_id'), table_name='knowledge_chunks')
    op.drop_index('ix_knowledge_chunks_document_version', table_name='knowledge_chunks')
    op.drop_index('ix_knowledge_chunks_lexical_vector', table_name='knowledge_chunks')
    op.drop_table('knowledge_chunks')
    op.drop_index(op.f('ix_knowledge_document_versions_document_id'), table_name='knowledge_document_versions')
    op.drop_table('knowledge_document_versions')
    op.drop_index(op.f('ix_knowledge_document_services_service_id'), table_name='knowledge_document_services')
    op.drop_table('knowledge_document_services')
    op.drop_table('knowledge_documents')
