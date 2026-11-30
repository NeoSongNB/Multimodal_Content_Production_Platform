"""Persist content executions, article versions and image archive jobs."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "293bf65a04d9"
down_revision = "f03a7b1cd286"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('content_workflows',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('owner_id', sa.UUID(), nullable=False),
        sa.Column('create_key', sa.String(length=128), nullable=False),
        sa.Column('create_fingerprint', sa.String(length=64), nullable=False),
        sa.Column('request', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
        sa.Column('state', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
        sa.Column('status', sa.String(length=32), nullable=False),
        sa.Column('execution_id', sa.Uuid(), nullable=True),
        sa.Column('execution_started_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('owner_id', 'create_key', name='uq_content_owner_create')
    )
    op.create_index(op.f('ix_content_workflows_owner_id'), 'content_workflows', ['owner_id'], unique=False)
    op.create_table('content_workflow_actions',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('workflow_id', sa.Uuid(), nullable=False),
        sa.Column('action_key', sa.String(length=128), nullable=False),
        sa.Column('kind', sa.String(length=20), nullable=False),
        sa.Column('data', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['workflow_id'], ['content_workflows.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('workflow_id', 'action_key', name='uq_content_run_action')
    )
    op.create_index(op.f('ix_content_workflow_actions_workflow_id'), 'content_workflow_actions', ['workflow_id'], unique=False)
    op.create_table('content_articles',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('workflow_id', sa.Uuid(), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(['workflow_id'], ['content_workflows.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('workflow_id', 'version', name='uq_content_article_version')
    )
    op.create_table('image_generation_items',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('workflow_id', sa.Uuid(), nullable=False),
        sa.Column('article_id', sa.Uuid(), nullable=False),
        sa.Column('image_index', sa.Integer(), nullable=False),
        sa.Column('visual_point', sa.Text(), nullable=False),
        sa.Column('status', sa.String(length=12), nullable=False),
        sa.Column('execution_id', sa.Uuid(), nullable=True),
        sa.Column('mime_type', sa.String(length=30), nullable=True),
        sa.Column('size_bytes', sa.BigInteger(), nullable=True),
        sa.Column('object_key', sa.String(length=250), nullable=True),
        sa.Column('asset_id', sa.Uuid(), nullable=True),
        sa.Column('error_stage', sa.String(length=15), nullable=True),
        sa.ForeignKeyConstraint(['article_id'], ['content_articles.id'], ),
        sa.ForeignKeyConstraint(['asset_id'], ['assets.id'], ),
        sa.ForeignKeyConstraint(['workflow_id'], ['content_workflows.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('asset_id'),
        sa.UniqueConstraint('object_key'),
        sa.UniqueConstraint('workflow_id', 'image_index', name='uq_content_image_index')
    )


def downgrade():
    op.drop_table("image_generation_items")
    op.drop_table("content_articles")
    op.drop_table("content_workflow_actions")
    op.drop_table("content_workflows")
