"""Index information already produced by workflows using only the local database."""

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import and_, or_, select

from app.content.models import ContentRun, GeneratedImage
from app.db import async_session
from app.models.database import Clip, Task

from .models import Asset, AssetRelation, AssetSearchRecord, now

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 3


def transcript_excerpt(segments, start, end):
    for segment in segments or ():
        if not isinstance(segment, dict):
            continue
        left, right, words = segment.get("start"), segment.get("end"), segment.get("text")
        if isinstance(left, (int, float)) and isinstance(right, (int, float)) and isinstance(words, str):
            if left < end and right > start:
                yield words


async def workflow_text(db, asset):
    if asset.category == "video_clip":
        row = (await db.execute(
            select(Clip.title, Clip.summary, Clip.tags, Clip.start_time, Clip.end_time, Task.transcript_json)
            .join(Task, Task.id == Clip.task_id)
            .join(AssetRelation, AssetRelation.related_id == Clip.id)
            .where(AssetRelation.asset_id == asset.id, AssetRelation.owner_id == asset.owner_id,
                   AssetRelation.related_type == "clip", AssetRelation.relation_type == "derived_from",
                   Task.owner_id == asset.owner_id)
        )).first()
        if row:
            title, summary, tags, start, end, transcript = row
            return "\n".join([title, summary, *(tags or []), *transcript_excerpt(transcript, start, end)])[:24000]
    if asset.category in {"cover", "illustration"}:
        point = await db.scalar(select(GeneratedImage.visual_point).join(
            ContentRun, ContentRun.id == GeneratedImage.workflow_id,
        ).where(GeneratedImage.asset_id == asset.id, ContentRun.owner_id == asset.owner_id))
        return (point or "")[:24000]
    return ""


async def index_batch(sessions=async_session, limit=24):
    for _ in range(limit):
        async with sessions() as db:
            record = await db.scalar(select(AssetSearchRecord).where(
                AssetSearchRecord.next_attempt_at <= now(),
                or_(AssetSearchRecord.status == "pending", and_(
                    AssetSearchRecord.status == "failed", AssetSearchRecord.attempts < MAX_ATTEMPTS,
                )),
            ).order_by(AssetSearchRecord.next_attempt_at, AssetSearchRecord.asset_id)
                .limit(1).with_for_update(skip_locked=True))
            if record is None:
                break
            record.attempts += 1
            try:
                async with db.begin_nested():
                    asset = await db.get(Asset, record.asset_id)
                    record.searchable_text = await workflow_text(db, asset) if asset else ""
            except Exception as exc:
                logger.warning("Asset text indexing failed (%s)", type(exc).__name__)
                record.status = "failed"
                record.next_attempt_at = now() + timedelta(seconds=30 * record.attempts)
            else:
                record.status = "indexed"
            await db.commit()


async def search_index_loop():
    while True:
        try:
            await index_batch()
        except Exception as exc:
            logger.warning("Asset search index worker failed (%s)", type(exc).__name__)
        await asyncio.sleep(3)
