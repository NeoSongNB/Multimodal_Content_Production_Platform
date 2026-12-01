"""Queue searchable text for existing and newly registered assets."""

import sqlalchemy as sa
from alembic import op

revision = "c902f187d2a4"
down_revision = "da7c205de7a4"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "asset_search_records",
        sa.Column("asset_id", sa.Uuid(), sa.ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("searchable_text", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_asset_search_pending", "asset_search_records", ["status", "next_attempt_at", "asset_id"])
    records = sa.table("asset_search_records", sa.column("asset_id"), sa.column("status"),
                       sa.column("searchable_text"), sa.column("attempts"), sa.column("next_attempt_at"))
    assets = sa.table("assets", sa.column("id"), sa.column("created_at"))
    op.execute(records.insert().from_select(
        ["asset_id", "status", "searchable_text", "attempts", "next_attempt_at"],
        sa.select(assets.c.id, sa.literal("pending"), sa.literal(""), sa.literal(0), assets.c.created_at),
    ))


def downgrade():
    op.drop_table("asset_search_records")
