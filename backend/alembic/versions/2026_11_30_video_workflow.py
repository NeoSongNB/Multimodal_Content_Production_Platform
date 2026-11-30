"""Add authenticated video workflow resources."""

from alembic import op
import sqlalchemy as sa

revision = "a614c19d823e"
down_revision = "35b02da1a336"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("username", sa.String(64), unique=True, nullable=False),
        sa.Column("password_hash", sa.String(250), nullable=False),
    )
    op.create_table(
        "audio_uploads",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("mime_type", sa.String(100), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("storage_path", sa.String(500), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
    )
    op.add_column("tasks", sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id")))
    op.add_column("tasks", sa.Column("audio_upload_id", sa.Uuid(), sa.ForeignKey("audio_uploads.id", ondelete="SET NULL")))
    op.add_column("tasks", sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False))
    op.add_column("tasks", sa.Column("deleted_at", sa.DateTime()))
    op.add_column("clips", sa.Column("tags", sa.JSON(), server_default="[]", nullable=False))
    op.add_column("clips", sa.Column("is_selected", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.create_index("ix_audio_uploads_expires_at", "audio_uploads", ["expires_at"])
    op.create_index("ix_tasks_owner_created", "tasks", ["owner_id", "created_at"])
    op.create_index("ix_tasks_status_created", "tasks", ["status", "created_at"])
    op.create_index("ix_tasks_audio_upload_id", "tasks", ["audio_upload_id"])
    op.create_index("ix_clips_task_index", "clips", ["task_id", "clip_index"])


def downgrade():
    op.drop_index("ix_clips_task_index", table_name="clips")
    op.drop_index("ix_tasks_audio_upload_id", table_name="tasks")
    op.drop_index("ix_tasks_status_created", table_name="tasks")
    op.drop_index("ix_tasks_owner_created", table_name="tasks")
    op.drop_column("clips", "is_selected")
    op.drop_column("clips", "tags")
    op.drop_column("tasks", "deleted_at")
    op.drop_column("tasks", "attempt_count")
    op.drop_column("tasks", "audio_upload_id")
    op.drop_column("tasks", "owner_id")
    op.drop_table("audio_uploads")
    op.drop_table("users")
