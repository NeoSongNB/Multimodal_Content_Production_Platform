"""Periodic cleanup for temporary video inputs and uploads."""

import asyncio
import logging

from app.api.upload import cleanup_expired_uploads
from app.api.video_inputs import cleanup_video_inputs

logger = logging.getLogger(__name__)


async def clean_uploads_loop():
    while True:
        for cleanup in (cleanup_video_inputs, cleanup_expired_uploads):
            try:
                await cleanup()
            except Exception:
                logger.exception("Temporary upload cleanup failed: %s", cleanup.__name__)
        await asyncio.sleep(300)
