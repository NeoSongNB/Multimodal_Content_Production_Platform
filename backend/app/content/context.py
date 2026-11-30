"""Resolve optional Clip Plans through Project A's user-owned video query."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.tasks import owned_task
from app.models.database import Clip, Task

from .state import ClipContext


async def load_clip_context(
    db: AsyncSession,
    owner: UUID,
    task_id: UUID | None,
    clip_ids: list[UUID],
) -> list[ClipContext]:
    if task_id is not None:
        await owned_task(db, task_id, owner)
    if not clip_ids:
        return []
    ids = list(dict.fromkeys(clip_ids))
    query = (
        select(Clip)
        .join(Task)
        .where(Clip.id.in_(ids), Task.owner_id == owner, Task.deleted_at.is_(None))
    )
    if task_id is not None:
        query = query.where(Clip.task_id == task_id)
    clips = {clip.id: clip for clip in (await db.execute(query)).scalars()}
    if any(clip_id not in clips for clip_id in ids):
        raise LookupError("Clip 不存在或当前用户无法访问")
    return [
        {
            "task_id": str(clips[clip_id].task_id),
            "clip_id": str(clip_id),
            "title": clips[clip_id].title,
            "summary": clips[clip_id].summary,
            "start_time": clips[clip_id].start_time,
            "end_time": clips[clip_id].end_time,
        }
        for clip_id in ids
    ]
