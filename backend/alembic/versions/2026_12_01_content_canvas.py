"""Persist content workflow branches and historical topic rounds."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "14a458cbee30"
down_revision = "da7c205de7a4"
branch_labels = None
depends_on = None


def upgrade():
    json_type = sa.JSON().with_variant(JSONB(), "postgresql")
    op.add_column("content_workflows", sa.Column("root_id", sa.Uuid(), nullable=True))
    op.add_column("content_workflows", sa.Column("origin", json_type, nullable=True))
    op.create_foreign_key("fk_content_workflow_root", "content_workflows", "content_workflows", ["root_id"], ["id"])
    op.create_index("ix_content_workflows_root_id", "content_workflows", ["root_id"])
    op.add_column("content_articles", sa.Column("display_version", sa.Integer(), nullable=True))
    op.create_table(
        "content_topic_rounds",
        sa.Column("workflow_id", sa.Uuid(), sa.ForeignKey("content_workflows.id"), primary_key=True),
        sa.Column("number", sa.Integer(), primary_key=True),
        sa.Column("candidates", json_type, nullable=False),
    )


def downgrade():
    op.drop_table("content_topic_rounds")
    op.drop_column("content_articles", "display_version")
    op.drop_index("ix_content_workflows_root_id", table_name="content_workflows")
    op.drop_constraint("fk_content_workflow_root", "content_workflows", type_="foreignkey")
    op.drop_column("content_workflows", "origin")
    op.drop_column("content_workflows", "root_id")
