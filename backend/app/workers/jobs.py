"""Durable delivery records. The domain write and the job share one transaction."""

from datetime import datetime
from uuid import UUID, uuid4

from psycopg import OperationalError as PostgresConnectionError
from sqlalchemy import DateTime, ForeignKey, Index, Integer, JSON, String
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.orm import Mapped, mapped_column

from app.assets.models import now
from app.db import Base

QUEUED = "queued"
RUNNING = "running"
TERMINAL = {"done", "failed", "cancelled"}


class WorkerJob(Base):
    __tablename__ = "worker_jobs"
    __table_args__ = (Index("ix_worker_jobs_delivery", "state", "publish_after"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    queue: Mapped[str] = mapped_column(String(16))
    target_id: Mapped[UUID]
    operation: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    state: Mapped[str] = mapped_column(String(16), default=QUEUED)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    publish_after: Mapped[datetime] = mapped_column(DateTime, default=now)
    retry_at: Mapped[datetime | None] = mapped_column(DateTime)
    error: Mapped[str | None] = mapped_column(String(200))


class WorkerEvent(Base):
    __tablename__ = "worker_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[UUID] = mapped_column(ForeignKey("worker_jobs.id", ondelete="CASCADE"), index=True)
    event: Mapped[dict] = mapped_column(JSON)


def enqueue_video(db, task):
    db.add(WorkerJob(queue="video", target_id=task.id, operation="analyze",
                     payload={"attempt": task.attempt_count + 1}))


def retryable_storage_error(error):
    return isinstance(error, (ConnectionError, OperationalError, PostgresConnectionError)) or (
        isinstance(error, DBAPIError) and error.connection_invalidated
    )


def enqueue_content(db, run, operation, payload):
    db.add(WorkerJob(id=run.execution_id, queue="content", target_id=run.id, operation=operation, payload=payload))
