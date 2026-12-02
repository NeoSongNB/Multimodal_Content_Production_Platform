"""Private frame inputs and resumable multimodal video evidence."""

import sqlalchemy as sa
from alembic import op

revision = "79d1c2ab620e"
down_revision = "c96d83048dd1"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "video_analysis_inputs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("video_filename", sa.String(500), nullable=False),
        sa.Column("mode", sa.String(20), nullable=False),
        sa.Column("source_duration_ms", sa.BigInteger(), nullable=False),
        sa.Column("range_start_ms", sa.BigInteger(), nullable=False),
        sa.Column("range_duration_ms", sa.BigInteger(), nullable=False),
        sa.Column("expected_frames", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("audio_upload_id", sa.Uuid(), sa.ForeignKey("audio_uploads.id", ondelete="SET NULL")),
        sa.Column("manifest_digest", sa.String(64)),
        sa.Column("coverage", sa.JSON(), nullable=False),
        sa.Column("audio_state", sa.String(24), nullable=False),
    )
    op.create_index("ix_video_input_expiry", "video_analysis_inputs", ["status", "expires_at"])
    op.create_table(
        "video_input_batches",
        sa.Column("input_id", sa.Uuid(), sa.ForeignKey("video_analysis_inputs.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("batch_key", sa.String(64), primary_key=True),
        sa.Column("digest", sa.String(64), nullable=False),
    )
    op.create_table(
        "video_frames",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("input_id", sa.Uuid(), sa.ForeignKey("video_analysis_inputs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("frame_key", sa.String(64), nullable=False),
        sa.Column("timestamp_ms", sa.BigInteger(), nullable=False),
        sa.Column("coverage_end_ms", sa.BigInteger(), nullable=False),
        sa.Column("object_key", sa.String(64), nullable=False),
        sa.Column("mime_type", sa.String(16), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("dhash", sa.String(16), nullable=False),
        sa.Column("sample_reason", sa.String(20), nullable=False),
        sa.UniqueConstraint("input_id", "frame_key", name="uq_video_frame_key"),
        sa.UniqueConstraint("input_id", "timestamp_ms", name="uq_video_frame_timestamp"),
    )
    op.create_index("ix_video_frame_timeline", "video_frames", ["input_id", "timestamp_ms"])
    op.alter_column("tasks", "source_path", existing_type=sa.String(500), nullable=True)
    op.add_column("tasks", sa.Column("video_input_id", sa.Uuid()))
    op.create_foreign_key("fk_task_video_input", "tasks", "video_analysis_inputs", ["video_input_id"], ["id"])
    op.create_unique_constraint("uq_task_video_input", "tasks", ["video_input_id"])
    op.add_column("tasks", sa.Column("analysis_mode", sa.String(20), nullable=False, server_default="audio_only"))
    op.add_column("tasks", sa.Column("branch_status", sa.JSON(), nullable=False, server_default="{}"))
    op.add_column("tasks", sa.Column("video_context", sa.JSON()))
    op.add_column("tasks", sa.Column("analysis_metrics", sa.JSON(), nullable=False, server_default="{}"))
    op.add_column("clips", sa.Column("evidence_ids", sa.JSON(), nullable=False, server_default="[]"))
    op.add_column("clips", sa.Column("modalities", sa.JSON(), nullable=False, server_default="[]"))
    op.add_column("clips", sa.Column("recommendation_reason", sa.Text()))
    op.create_table(
        "video_analysis_units",
        sa.Column("task_id", sa.Uuid(), sa.ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("stage", sa.String(16), primary_key=True),
        sa.Column("unit_key", sa.String(64), primary_key=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("result", sa.JSON()),
        sa.Column("usage", sa.JSON(), nullable=False),
        sa.Column("provider", sa.String(150), nullable=False),
        sa.Column("error_code", sa.String(64)),
    )


def downgrade():
    tasks = sa.table("tasks", sa.column("source_path"))
    if op.get_bind().scalar(sa.select(sa.func.count()).select_from(tasks).where(tasks.c.source_path.is_(None))):
        raise RuntimeError("Visual-only tasks exist. Preserve or migrate them before downgrading.")
    op.drop_table("video_analysis_units")
    for column in ("recommendation_reason", "modalities", "evidence_ids"):
        op.drop_column("clips", column)
    for column in ("analysis_metrics", "video_context", "branch_status", "analysis_mode"):
        op.drop_column("tasks", column)
    op.drop_constraint("uq_task_video_input", "tasks", type_="unique")
    op.drop_constraint("fk_task_video_input", "tasks", type_="foreignkey")
    op.drop_column("tasks", "video_input_id")
    op.alter_column("tasks", "source_path", existing_type=sa.String(500), nullable=False)
    op.drop_table("video_frames")
    op.drop_table("video_input_batches")
    op.drop_table("video_analysis_inputs")
