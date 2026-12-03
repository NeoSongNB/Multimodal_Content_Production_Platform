"""Relay committed jobs to Redis and republish deliveries whose worker disappeared."""

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import select

from app.assets.models import now
from app.db import async_session
from app.workers.celery_app import TASK_NAME, celery_app
from app.workers.jobs import QUEUED, RUNNING, WorkerJob

logger = logging.getLogger(__name__)
DELIVERY_TIMEOUT = timedelta(seconds=45)
QUEUED_REDELIVERY = timedelta(minutes=2)


def publish(job_id, queue):
    # The database owns retry scheduling, including Redis outages and data loss.
    celery_app.send_task(TASK_NAME, args=(str(job_id),), task_id=str(job_id), queue=queue, retry=False)


async def dispatch_one():
    async with async_session() as db:
        job = await db.scalar(select(WorkerJob).where(
            WorkerJob.state.in_((QUEUED, RUNNING)), WorkerJob.publish_after <= now(),
        ).order_by(WorkerJob.publish_after, WorkerJob.id).limit(1).with_for_update(skip_locked=True))
        if job is None:
            return False
        await asyncio.to_thread(publish, job.id, job.queue)
        job.publish_after = now() + (DELIVERY_TIMEOUT if job.state == RUNNING else QUEUED_REDELIVERY)
        await db.commit()
        return True


async def dispatch_loop():
    delay = 1
    while True:
        try:
            while await dispatch_one():
                pass
            delay = 1
        except Exception as error:
            delay = min(delay * 2, 30)
            logger.warning("Queue delivery delayed (%s). Retrying in %ss", type(error).__name__, delay)
        await asyncio.sleep(delay)
