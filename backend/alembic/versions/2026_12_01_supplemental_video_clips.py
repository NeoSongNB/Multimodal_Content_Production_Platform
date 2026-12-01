"""Record which video clips come from gaps in candidate coverage."""

import sqlalchemy as sa
from alembic import op

revision = "2ae5f61dc93b"
down_revision = "293bf65a04d9"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("clips", sa.Column("is_supplemental", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    op.drop_column("clips", "is_supplemental")
