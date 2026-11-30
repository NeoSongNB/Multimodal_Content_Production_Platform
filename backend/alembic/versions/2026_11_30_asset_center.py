"""Add private storage metadata, upload sessions, folders and provenance."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "f03a7b1cd286"
down_revision = "a614c19d823e"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('asset_folders',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('owner_id', sa.UUID(), nullable=False),
        sa.Column('parent_id', sa.Uuid(), nullable=True),
        sa.Column('parent_key', sa.String(length=36), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ),
        sa.ForeignKeyConstraint(['parent_id'], ['asset_folders.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('owner_id', 'parent_key', 'name', name='uq_asset_folder_name')
    )
    op.create_table('assets',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('owner_id', sa.UUID(), nullable=False),
        sa.Column('folder_id', sa.Uuid(), nullable=True),
        sa.Column('object_key', sa.String(length=250), nullable=False),
        sa.Column('filename', sa.String(length=255), nullable=False),
        sa.Column('mime_type', sa.String(length=30), nullable=False),
        sa.Column('size_bytes', sa.BigInteger(), nullable=False),
        sa.Column('media_type', sa.String(length=12), nullable=False),
        sa.Column('category', sa.String(length=32), nullable=False),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('tags', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
        sa.Column('status', sa.String(length=12), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['folder_id'], ['asset_folders.id'], ),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('object_key')
    )
    op.create_index(op.f('ix_assets_folder_id'), 'assets', ['folder_id'], unique=False)
    op.create_index('ix_assets_owner_status_created', 'assets', ['owner_id', 'status', 'created_at'], unique=False)
    op.create_index('ix_assets_tags', 'assets', ['tags'], unique=False, postgresql_using='gin')
    op.create_table('asset_relations',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('owner_id', sa.UUID(), nullable=False),
        sa.Column('asset_id', sa.Uuid(), nullable=False),
        sa.Column('related_type', sa.String(length=24), nullable=False),
        sa.Column('related_id', sa.Uuid(), nullable=False),
        sa.Column('relation_type', sa.String(length=24), nullable=False),
        sa.ForeignKeyConstraint(['asset_id'], ['assets.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('asset_id', 'related_type', 'related_id', 'relation_type', name='uq_asset_relation')
    )
    op.create_index('ix_asset_relations_source', 'asset_relations', ['owner_id', 'related_type', 'related_id'], unique=False)
    op.create_table('asset_upload_sessions',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('owner_id', sa.UUID(), nullable=False),
        sa.Column('idempotency_key', sa.String(length=128), nullable=False),
        sa.Column('payload', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
        sa.Column('fingerprint', sa.String(length=64), nullable=False),
        sa.Column('object_key', sa.String(length=250), nullable=False),
        sa.Column('candidate_key', sa.String(length=250), nullable=True),
        sa.Column('source_etag', sa.String(length=128), nullable=True),
        sa.Column('asset_id', sa.Uuid(), nullable=True),
        sa.Column('status', sa.String(length=12), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        sa.Column('cleanup_after', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['asset_id'], ['assets.id'], ),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('asset_id'),
        sa.UniqueConstraint('candidate_key'),
        sa.UniqueConstraint('object_key'),
        sa.UniqueConstraint('owner_id', 'idempotency_key', name='uq_asset_upload_owner_key')
    )
    op.create_index(op.f('ix_asset_upload_sessions_cleanup_after'), 'asset_upload_sessions', ['cleanup_after'], unique=False)
    op.create_index(op.f('ix_asset_upload_sessions_expires_at'), 'asset_upload_sessions', ['expires_at'], unique=False)


def downgrade():
    op.drop_table("asset_upload_sessions")
    op.drop_table("asset_relations")
    op.drop_table("assets")
    op.drop_table("asset_folders")
