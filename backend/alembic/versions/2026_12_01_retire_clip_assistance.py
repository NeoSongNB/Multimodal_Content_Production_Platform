"""Allow new clips to omit the retired caption column while preserving old values."""

import sqlalchemy as sa
from alembic import op

revision = "da7c205de7a4"
down_revision = "2ae5f61dc93b"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column("clips", "suggested_caption", existing_type=sa.Text(), server_default="")


def downgrade():
    op.alter_column("clips", "suggested_caption", existing_type=sa.Text(), server_default=None)
