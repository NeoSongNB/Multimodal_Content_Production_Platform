"""Owner-scoped video tasks and progress streaming."""

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.api.auth import current_owner
from app.api.upload import owned_upload, utcnow
from app.assets.models import Asset, AssetRelation
from app.db import async_session, get_db
from app.models.database import AudioUpload, Clip, Task
from app.models.schemas import ClipResponse, TaskListItem, TaskResponse
from app.services.supplemental_clips import is_cuttable_clip, supplemental_clips, supplemental_ranges

router = APIRouter(prefix="/api/v1/video-tasks", tags=["video-tasks"])
ACTIVE = {"pending", "processing", "transcribing", "analyzing", "saving_results"}
TERMINAL = {"completed", "failed"}
STATUS_ALIASES = {"downloading": "processing", "uploading": "saving_results", "done": "completed", "clipping": "processing"}


class VideoTaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    audio_upload_id: UUID
    video_filename: str = Field(min_length=1, max_length=500)
    video_duration: float = Field(gt=0, allow_inf_nan=False)
    video_start_offset: float = Field(default=0, allow_inf_nan=False)


class VideoTaskRename(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    video_filename: str = Field(min_length=1, max_length=500)


def task_query(task_id: UUID, owner: UUID):
    return select(Task).where(Task.id == task_id, Task.owner_id == owner, Task.deleted_at.is_(None))


async def owned_task(db, task_id: UUID, owner: UUID, *, lock=False, clips=False):
    query = task_query(task_id, owner)
    if clips:
        query = query.options(selectinload(Task.clips))
    task = await db.scalar(query.with_for_update() if lock else query)
    if task is None:
        raise HTTPException(404, "任务不存在")
    return task


def public_status(status: str) -> str:
    return STATUS_ALIASES.get(status, status)


def task_detail(task):
    response = TaskResponse.model_validate(task)
    response.status = public_status(response.status)
    if response.status == "completed":
        candidates = [clip for clip in task.clips if not clip.is_supplemental]
        response.skipped_supplemental_count = sum(not text for _, _, text in supplemental_ranges(task, candidates))
    response.clips = [clip for clip in response.clips if is_cuttable_clip(clip)]
    return response


def task_created(task):
    return {
        "task_id": task.id, "status": public_status(task.status),
        "progress": task.progress, "progress_message": task.progress_message,
    }


@router.post("", status_code=201)
async def create_task(data: VideoTaskCreate, owner: UUID = Depends(current_owner), db=Depends(get_db)):
    upload = await owned_upload(db, data.audio_upload_id, owner, lock=True)
    existing = await db.scalar(
        select(Task).where(Task.audio_upload_id == upload.id, Task.deleted_at.is_(None))
    )
    supplied = data.model_dump(exclude={"audio_upload_id"})
    if existing is not None:
        if any(getattr(existing, field) != value for field, value in supplied.items()):
            raise HTTPException(409, "音频已关联任务，请重新上传以创建新任务")
        return task_created(existing)
    if upload.expires_at <= utcnow() or not Path(upload.storage_path).is_file():
        raise HTTPException(409, "音频已过期或不可用，请重新上传")
    task = Task(owner_id=owner, audio_upload_id=upload.id, source_path=upload.storage_path, **supplied)
    db.add(task)
    await db.commit()
    return task_created(task)


@router.get("")
async def list_tasks(
    page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
    owner: UUID = Depends(current_owner), db=Depends(get_db),
):
    scope = (Task.owner_id == owner, Task.deleted_at.is_(None))
    total = await db.scalar(select(func.count()).select_from(Task).where(*scope))
    rows = await db.scalars(
        select(Task).where(*scope).order_by(Task.created_at.desc(), Task.id.desc())
        .offset((page - 1) * page_size).limit(page_size)
    )
    items = [TaskListItem.model_validate(row) for row in rows]
    for item in items:
        item.status = public_status(item.status)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/{task_id}", response_model=TaskResponse)
async def get_task(task_id: UUID, owner: UUID = Depends(current_owner), db=Depends(get_db)):
    return task_detail(await owned_task(db, task_id, owner, clips=True))


@router.get("/{task_id}/clip-assets", response_model=dict[UUID, UUID])
async def clip_assets(task_id: UUID, owner: UUID = Depends(current_owner), db=Depends(get_db)):
    await owned_task(db, task_id, owner)
    rows = await db.execute(
        select(Clip.id, Asset.id)
        .select_from(Clip)
        .join(AssetRelation, AssetRelation.related_id == Clip.id)
        .join(Asset, Asset.id == AssetRelation.asset_id)
        .where(
            Clip.task_id == task_id,
            AssetRelation.owner_id == owner,
            AssetRelation.related_type == "clip",
            AssetRelation.relation_type == "derived_from",
            Asset.owner_id == owner,
            Asset.status == "active",
            Asset.category == "video_clip",
        )
        .order_by(Asset.created_at.desc(), Asset.id.desc())
    )
    latest = {}
    for clip_id, asset_id in rows:
        latest.setdefault(clip_id, asset_id)
    return latest


@router.get("/{task_id}/transcript")
async def get_transcript(task_id: UUID, owner: UUID = Depends(current_owner), db=Depends(get_db)):
    task = await owned_task(db, task_id, owner)
    return {"task_id": task.id, "segments": task.transcript_json or []}


@router.post("/{task_id}/clips/supplemental", response_model=list[ClipResponse])
async def ensure_supplemental_clips(task_id: UUID, owner: UUID = Depends(current_owner), db=Depends(get_db)):
    task = await owned_task(db, task_id, owner, lock=True, clips=True)
    if public_status(task.status) != "completed":
        raise HTTPException(409, "任务尚未完成")
    existing = [clip for clip in task.clips if clip.is_supplemental]
    if existing:
        return [clip for clip in existing if is_cuttable_clip(clip)]
    extra_clips = supplemental_clips(task, task.clips)
    if extra_clips:
        db.add_all(extra_clips)
        await db.commit()
    return extra_clips


@router.patch("/{task_id}", response_model=TaskResponse)
async def rename_task(task_id: UUID, data: VideoTaskRename, owner: UUID = Depends(current_owner), db=Depends(get_db)):
    task = await owned_task(db, task_id, owner, lock=True, clips=True)
    task.video_filename = data.video_filename
    await db.commit()
    return task_detail(task)


@router.post("/{task_id}/retry", response_model=TaskResponse)
async def retry_task(task_id: UUID, owner: UUID = Depends(current_owner), db=Depends(get_db)):
    from app.services.task_lifecycle import reset_task_for_retry

    task = await owned_task(db, task_id, owner, lock=True, clips=True)
    if public_status(task.status) != "failed":
        raise HTTPException(409, "只能重试失败的任务")
    if not task.transcript_json:
        upload = await db.get(AudioUpload, task.audio_upload_id) if task.audio_upload_id else None
        if upload is None or not Path(upload.storage_path).is_file():
            raise HTTPException(409, "音频不可用，请重新上传并创建任务")
    reset_task_for_retry(task)
    await db.commit()
    return task_detail(task)


@router.delete("/{task_id}")
async def delete_task(task_id: UUID, owner: UUID = Depends(current_owner), db=Depends(get_db)):
    task = await owned_task(db, task_id, owner, lock=True)
    task.deleted_at = utcnow()
    await db.commit()
    return {"message": "任务删除成功", "id": str(task.id)}


@router.get("/{task_id}/events")
async def task_progress_sse(task_id: UUID, request: Request, owner: UUID = Depends(current_owner)):
    async with async_session() as db:
        await owned_task(db, task_id, owner)

    async def event_stream():
        previous = None
        heartbeat = asyncio.get_running_loop().time()
        while not await request.is_disconnected():
            async with async_session() as db:
                task = await db.scalar(task_query(task_id, owner))
                if task is None:
                    return
                status = public_status(task.status)
                queue_position = None
                if status == "pending":
                    queue_position = await db.scalar(select(func.count()).select_from(Task).where(
                        Task.status == "pending", Task.owner_id == owner, Task.deleted_at.is_(None),
                        Task.created_at < task.created_at,
                    ))
                snapshot = {
                    "task_id": str(task.id), "status": status, "progress": task.progress,
                    "message": task.progress_message, "queue_position": queue_position,
                    "updated_at": task.updated_at.replace(tzinfo=timezone.utc).isoformat(),
                }
            if snapshot != previous:
                event = status if status in TERMINAL else "progress"
                yield f"event: {event}\ndata: {json.dumps(snapshot, ensure_ascii=False)}\n\n"
                previous = snapshot
                heartbeat = asyncio.get_running_loop().time()
            if status in TERMINAL:
                return
            if asyncio.get_running_loop().time() - heartbeat >= 15:
                updated = datetime.now(timezone.utc).isoformat()
                yield f'event: heartbeat\ndata: {{"updated_at":"{updated}"}}\n\n'
                heartbeat = asyncio.get_running_loop().time()
            await asyncio.sleep(1)

    return StreamingResponse(event_stream(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache", "X-Accel-Buffering": "no",
    })
