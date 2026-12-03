from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.assets.models import now
from app.db import Base
from app.models.database import Task, User
from app.workers import delivery
from app.workers.jobs import WorkerJob, enqueue_video


@pytest.mark.asyncio
async def test_video_delivery_backs_off_and_deduplicates(tmp_path, monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///" + (tmp_path / "queue.db").as_posix())
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setattr(delivery, "async_session", sessions)
        async with sessions.begin() as db:
            user = User(username="queue-fixture", password_hash="fixture")
            db.add(user)
            await db.flush()
            task = Task(owner_id=user.id, video_filename="fixture.mp4")
            db.add(task)
            await db.flush()
            enqueue_video(db, task)
        async with sessions() as db:
            job_id = await db.scalar(select(WorkerJob.id))
        executions = 0

        async def pipeline(task_id, *, recovered):
            nonlocal executions
            executions += 1
            assert task_id == str(task.id)
            if not recovered:
                raise ConnectionError("fixture DB outage")
            async with sessions.begin() as db:
                row = await db.get(Task, task.id)
                row.status = "completed"

        monkeypatch.setattr(delivery, "run_video_pipeline", pipeline)
        await delivery.run_claimed(await delivery.claim_job(job_id))
        assert await delivery.claim_job(job_id) is None  # a duplicate can't bypass backoff
        async with sessions.begin() as db:
            queued = await db.get(WorkerJob, job_id)
            assert queued.state == "queued" and queued.attempts == 1 and queued.retry_at > now()
            queued.retry_at = queued.publish_after = now() - timedelta(seconds=1)

        await delivery.run_claimed(await delivery.claim_job(job_id))
        assert await delivery.claim_job(job_id) is None
        async with sessions() as db:
            finished = await db.get(WorkerJob, job_id)
            task_row = await db.get(Task, task.id)
            assert (finished.state, finished.attempts, task_row.attempt_count) == ("done", 2, 1)
            assert executions == 2
    finally:
        await engine.dispose()
