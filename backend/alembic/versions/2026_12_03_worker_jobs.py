"""Store video and content deliveries in the same transaction as domain changes."""

import sqlalchemy as sa
from alembic import op

revision = "5fc9125fcb4e"
down_revision = "79d1c2ab620e"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "worker_jobs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("queue", sa.String(16), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("operation", sa.String(32), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("publish_after", sa.DateTime(), nullable=False),
        sa.Column("retry_at", sa.DateTime()),
        sa.Column("error", sa.String(200)),
    )
    op.create_index("ix_worker_jobs_delivery", "worker_jobs", ["state", "publish_after"])
    op.create_table(
        "worker_events",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("job_id", sa.Uuid(), sa.ForeignKey("worker_jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event", sa.JSON(), nullable=False),
    )
    op.create_index("ix_worker_events_job_id", "worker_events", ["job_id"])
    jobs = sa.table("worker_jobs", *[
        sa.column(name) for name in ("id", "queue", "target_id", "operation", "payload", "state", "attempts", "publish_after")
    ])
    tasks = sa.table(
        "tasks", sa.column("id", sa.Uuid()), sa.column("status", sa.String()), sa.column("owner_id", sa.Uuid()),
        sa.column("deleted_at", sa.DateTime()), sa.column("attempt_count", sa.Integer()),
        sa.column("progress_message", sa.String()), sa.column("error_message", sa.Text()),
    )
    visible = tasks.c.owner_id.is_not(None) & tasks.c.deleted_at.is_(None)
    op.execute(jobs.insert().from_select(list(jobs.c.keys()), sa.select(
        tasks.c.id, sa.literal("video"), tasks.c.id, sa.literal("analyze"),
        sa.func.json_build_object("attempt", tasks.c.attempt_count + 1),
        sa.literal("queued"), sa.literal(0), sa.text("CURRENT_TIMESTAMP AT TIME ZONE 'UTC'"),
    ).where(visible, tasks.c.status == "pending")))
    # Older API processes had no durable execution ID. Leave uncertain provider calls for manual retry.
    message = "任务因队列升级中断，请确认后手动重试"
    op.execute(tasks.update().where(visible, tasks.c.status.in_((
        "processing", "downloading", "transcribing", "analyzing", "saving_results", "clipping", "uploading",
    ))).values(status="failed", progress_message=message, error_message=message))


def downgrade():
    op.drop_table("worker_events")
    op.drop_table("worker_jobs")
