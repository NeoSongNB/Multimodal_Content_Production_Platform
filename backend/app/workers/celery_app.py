"""Celery messages carry only a durable job ID."""

import asyncio
import logging
from threading import Lock, Thread

from celery import Celery

from app.config import settings

logger = logging.getLogger(__name__)
TASK_NAME = "project_a.execute_job"
celery_app = Celery("project_a", broker=settings.celery_broker_url)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    task_ignore_result=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    broker_connection_timeout=3,
    broker_transport_options={
        "visibility_timeout": 7200,
        "socket_connect_timeout": 3,
        "socket_timeout": 3,
        "global_keyprefix": "project_a:",
    },
)

_loop = None
_loop_guard = Lock()


def worker_loop():
    # Each Celery process owns one loop for SQLAlchemy and provider concurrency limits.
    global _loop
    with _loop_guard:
        if _loop is None:
            _loop = asyncio.new_event_loop()
            Thread(target=_loop.run_forever, daemon=True, name="project-a-asyncio").start()
        return _loop


@celery_app.task(name=TASK_NAME, ignore_result=True)
def execute_job(job_id):
    from app.workers.delivery import run_job

    try:
        asyncio.run_coroutine_threadsafe(run_job(job_id), worker_loop()).result()
    except Exception as error:
        # The relay republishes expired deliveries, including DB connection failures.
        logger.warning("Job %s could not record its state (%s)", job_id, type(error).__name__)
