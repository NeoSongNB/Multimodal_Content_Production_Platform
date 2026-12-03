"""Claim one delivery across workers and reconcile interrupted executions."""

import asyncio
import hashlib
import logging
from contextlib import asynccontextmanager, suppress
from datetime import timedelta
from uuid import UUID

from sqlalchemy import select, text, update

from app.assets.models import now
from app.config import settings
from app.content.asset_output import ExecutionEnded
from app.content.models import ContentRun
from app.content.runtime import emit_failure, execute
from app.db import async_session, engine
from app.models.database import Task, VideoAnalysisUnit
from app.workers.dispatcher import DELIVERY_TIMEOUT
from app.workers.jobs import QUEUED, RUNNING, TERMINAL, WorkerJob, retryable_storage_error
from app.workers.pipeline import run_video_pipeline

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
VIDEO_ACTIVE = {"processing", "transcribing", "analyzing", "saving_results"}
INTERRUPTED = "执行中断，请查看已保存的结果并确认后重试"


@asynccontextmanager
async def execution_lock(queue, target_id):
    digest = hashlib.blake2b(f"{queue}:{target_id}".encode(), digest_size=8).digest()
    key = int.from_bytes(digest, "big", signed=True)
    async with engine.connect() as connection:
        acquired = await connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key})
        try:
            await connection.commit()
            yield connection if acquired else None
        finally:
            if acquired:
                try:
                    await connection.rollback()
                    await connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
                    await connection.commit()
                except BaseException:
                    await connection.invalidate()
                    raise


async def claim_job(job_id):
    async with async_session() as db:
        job = await db.get(WorkerJob, job_id, with_for_update=True)
        if job is None or job.state in TERMINAL or (job.retry_at and job.retry_at > now()):
            return None
        if job.queue == "video":
            task = await db.get(Task, job.target_id, with_for_update=True)
            expected = job.payload["attempt"]
            if task is None or task.deleted_at or (
                (job.attempts == 0 and (task.status != "pending" or task.attempt_count != expected - 1))
                or (job.attempts > 0 and (task.attempt_count != expected or task.status not in VIDEO_ACTIVE))
            ):
                job.state = "done" if task and task.status in {"completed", "done"} else "cancelled"
                if task and task.status == "failed" and task.attempt_count == expected:
                    job.state, job.error = "failed", task.error_message
                await db.commit()
                return None
            if job.attempts == 0:
                task.status, task.attempt_count = "processing", expected
                task.progress, task.progress_message = 0, "正在准备处理..."
        else:
            run = await db.get(ContentRun, job.target_id, with_for_update=True)
            if run is None or run.execution_id != job.id:
                job.state = "cancelled" if run is None or run.status == "cancelled" else "done"
                if run is not None and run.status == "failed" and run.execution_id is None:
                    job.state, job.error = "failed", (run.state or {}).get("error")
                await db.commit()
                return None
            run.execution_started_at = now()
        job.attempts += 1
        job.state, job.publish_after, job.retry_at = RUNNING, now() + DELIVERY_TIMEOUT, None
        await db.commit()
        return job


async def heartbeat(connection, job_id):
    while True:
        await asyncio.sleep(10)
        await connection.execute(update(WorkerJob).where(
            WorkerJob.id == job_id, WorkerJob.state == RUNNING,
        ).values(publish_after=now() + DELIVERY_TIMEOUT))
        await connection.commit()


async def record(job_id, state, error=None, retry_delay=0):
    async with async_session() as db:
        job = await db.get(WorkerJob, job_id, with_for_update=True)
        job.state, job.error = state, error[:200] if error else None
        if retry_delay:
            job.retry_at = job.publish_after = now() + timedelta(seconds=retry_delay)
        await db.commit()


async def fail_execution(job):
    if job.queue == "content":
        with suppress(ExecutionEnded):
            await emit_failure(job.target_id, job.id)
    else:
        async with async_session() as db:
            task = await db.get(Task, job.target_id, with_for_update=True)
            if task and not task.deleted_at and task.status in VIDEO_ACTIVE:
                task.status, task.error_message, task.progress_message = "failed", INTERRUPTED, INTERRUPTED
                await db.commit()


async def video_result(job):
    if job.attempts > 1:
        async with async_session() as db:
            task = await db.get(Task, job.target_id)
            if task.video_input_id:
                uncertain = await db.scalar(select(VideoAnalysisUnit.unit_key).where(
                    VideoAnalysisUnit.task_id == task.id,
                    VideoAnalysisUnit.status == "running", VideoAnalysisUnit.provider.not_in(("mock", "tesseract")),
                ).limit(1))
                safe = uncertain is None
            else:
                # A legacy audio task has no per-provider journal.
                safe = task.status == "processing"
        if not safe:
            await fail_execution(job)
            return "failed", INTERRUPTED

    async with asyncio.timeout(settings.video_job_timeout_seconds):
        await run_video_pipeline(str(job.target_id), recovered=job.attempts > 1)
    async with async_session() as db:
        task = await db.get(Task, job.target_id)
        if task is None or task.deleted_at:
            return "cancelled", None
        if task.status == "failed":
            return "failed", task.error_message
        if task.status in {"completed", "done"}:
            return "done", None
        raise RuntimeError("Video pipeline returned without a terminal state")


async def run_claimed(job):
    try:
        if job.attempts > MAX_ATTEMPTS:
            await fail_execution(job)
            state, error = "failed", INTERRUPTED
        elif job.queue == "video":
            state, error = await video_result(job)
        else:
            state, error = await execute(job.target_id, job.id, job.operation, job.payload, recovered=job.attempts > 1)
    except ExecutionEnded:
        state, error = "cancelled", "工作流已取消"
    except Exception as exc:
        logger.warning("Job %s failed on attempt %d (%s)", job.id, job.attempts, type(exc).__name__)
        if (retryable_storage_error(exc) or isinstance(exc, TimeoutError)) and job.attempts < MAX_ATTEMPTS:
            await record(job.id, QUEUED, retry_delay=2 ** job.attempts)
            return
        await fail_execution(job)
        state, error = "failed", INTERRUPTED
    await record(job.id, state, error)


async def run_job(raw_id):
    job_id = UUID(raw_id)
    async with async_session() as db:
        job = await db.get(WorkerJob, job_id)
        if job is None or job.state in TERMINAL:
            return
        queue, target_id = job.queue, job.target_id
    async with execution_lock(queue, target_id) as connection:
        if connection is None:
            return
        job = await claim_job(job_id)
        if job is None:
            return
        work = asyncio.create_task(run_claimed(job))
        pulse = asyncio.create_task(heartbeat(connection, job_id))
        try:
            done, _ = await asyncio.wait((work, pulse), return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in (work, pulse):
                if not task.done():
                    task.cancel()
            await asyncio.gather(work, pulse, return_exceptions=True)
