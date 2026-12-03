"""Owner-scoped video tasks and progress streaming."""

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.api.auth import current_owner
from app.api.upload import owned_upload, utcnow
from app.api.video_inputs import AnalysisMode, owned_input, private_frame_response
from app.assets.models import Asset, AssetRelation
from app.db import async_session, get_db
from app.models.database import AudioUpload, Clip, Task, VideoAnalysisInput, VideoFrame
from app.models.schemas import ClipResponse, TaskListItem, TaskResponse
from app.services.supplemental_clips import is_cuttable_clip, supplemental_clips, supplemental_ranges
from app.workers.jobs import enqueue_video

router = APIRouter(prefix="/api/v1/video-tasks", tags=["video-tasks"])
ACTIVE = {"pending", "processing", "transcribing", "analyzing", "saving_results"}
TERMINAL = {"completed", "failed"}
STATUS_ALIASES = {"downloading": "processing", "uploading": "saving_results", "done": "completed", "clipping": "processing"}


class VideoTaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    audio_upload_id: UUID | None = None
    video_input_id: UUID | None = None
    analysis_mode: AnalysisMode | None = None
    video_filename: str | None = Field(default=None, min_length=1, max_length=500)
    video_duration: float | None = Field(default=None, gt=0, allow_inf_nan=False)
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
    context = task.video_context or {}
    response.coverage = context.get("coverage")
    response.warnings = context.get("warnings", [])
    response.degraded = context.get("degraded", False)
    if response.status == "completed" and task.analysis_mode == "audio_only":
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
    if data.video_input_id:
        if data.audio_upload_id or data.video_filename or data.video_duration or data.video_start_offset:
            raise HTTPException(422, "视频输入会话已指定源视频与分析范围")
        video_input = await owned_input(db, data.video_input_id, owner, lock=True)
        if data.analysis_mode and data.analysis_mode != video_input.mode:
            raise HTTPException(422, "任务模式与输入会话不一致")
        existing = await db.scalar(select(Task).where(Task.video_input_id == video_input.id))
        if existing is not None:
            if existing.deleted_at is not None:
                raise HTTPException(409, "会话已用于已删除的任务")
            return task_created(existing)
        if video_input.status != "ready" or video_input.expires_at <= utcnow():
            raise HTTPException(409, "视频输入尚未确认或已过期")
        upload = None
        if video_input.audio_upload_id:
            upload = await owned_upload(db, video_input.audio_upload_id, owner, lock=True)
            if not Path(upload.storage_path).is_file():
                raise HTTPException(409, "音频不可用，请重新上传")
        task = Task(
            owner_id=owner, video_input_id=video_input.id, analysis_mode=video_input.mode,
            audio_upload_id=video_input.audio_upload_id, source_path=upload.storage_path if upload else None,
            video_filename=video_input.video_filename, video_duration=video_input.range_duration_ms / 1000,
            video_start_offset=0,  # New clip times use the original video's playback clock.
            branch_status={
                "asr": {"status": "pending"} if upload else {
                    "status": "no_evidence" if video_input.audio_state == "no_audio_track" else "skipped",
                    "reason": video_input.audio_state,
                },
                "visual": {"status": "pending"},
            },
            video_context={"schema_version": 1, "coverage": video_input.coverage, "timeline_segments": []},
        )
        db.add(task)
        await db.flush()
        enqueue_video(db, task)
        await db.commit()
        return task_created(task)

    if not data.audio_upload_id or not data.video_filename or not data.video_duration or data.analysis_mode not in (None, "audio_only"):
        raise HTTPException(422, "仅语音模式需要音频 ID、视频名和时长")
    upload = await owned_upload(db, data.audio_upload_id, owner, lock=True)
    existing = await db.scalar(
        select(Task).where(Task.audio_upload_id == upload.id, Task.deleted_at.is_(None))
    )
    supplied = data.model_dump(include={"video_filename", "video_duration", "video_start_offset"})
    if existing is None and await db.scalar(select(VideoAnalysisInput.id).where(
        VideoAnalysisInput.audio_upload_id == upload.id, VideoAnalysisInput.status == "ready",
    )):
        raise HTTPException(409, "音频已预留给视频分析会话")
    if existing is not None:
        if existing.video_input_id or any(getattr(existing, field) != value for field, value in supplied.items()):
            raise HTTPException(409, "音频已关联任务，请重新上传以创建新任务")
        return task_created(existing)
    if upload.expires_at <= utcnow() or not Path(upload.storage_path).is_file():
        raise HTTPException(409, "音频已过期或不可用，请重新上传")
    task = Task(owner_id=owner, audio_upload_id=upload.id, source_path=upload.storage_path, **supplied)
    db.add(task)
    await db.flush()
    enqueue_video(db, task)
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


@router.get("/{task_id}/context")
async def get_context(
    task_id: UUID, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
    clip_id: UUID | None = None, owner: UUID = Depends(current_owner), db=Depends(get_db),
):
    task = await owned_task(db, task_id, owner)
    context = task.video_context or {}
    segments = context.get("timeline_segments", [])
    if clip_id is not None:
        clip = await db.scalar(select(Clip).where(Clip.id == clip_id, Clip.task_id == task_id))
        if clip is None:
            raise HTTPException(404, "片段不存在")
        cited = set(clip.evidence_ids)
        related_segments = []
        for segment in segments:
            speech = [item for item in segment["transcript"] if item["id"] in cited]
            visual = [item for item in segment["visual_evidence"] if item["id"] in cited]
            if speech or visual:
                related_segments.append({**segment, "transcript": speech, "visual_evidence": visual})
        segments = related_segments
    offset = (page - 1) * page_size
    return {
        "schema_version": context.get("schema_version"), "task_id": task.id,
        "items": segments[offset:offset + page_size], "page": page, "page_size": page_size, "total": len(segments),
        "coverage": context.get("coverage"), "branch_status": task.branch_status,
        "warnings": context.get("warnings", []), "degraded": context.get("degraded", False),
        "metrics": task.analysis_metrics,
    }


@router.get("/{task_id}/frames/{frame_id}", response_class=FileResponse, responses={
    200: {"content": {"image/jpeg": {}, "image/png": {}}},
})
async def get_frame(task_id: UUID, frame_id: UUID, owner: UUID = Depends(current_owner), db=Depends(get_db)):
    task = await owned_task(db, task_id, owner)
    frame = await db.scalar(select(VideoFrame).where(
        VideoFrame.id == frame_id, VideoFrame.input_id == task.video_input_id,
    ))
    if frame is None:
        raise HTTPException(404, "关键帧不存在")
    return private_frame_response(frame)


@router.get("/{task_id}/transcript")
async def get_transcript(task_id: UUID, owner: UUID = Depends(current_owner), db=Depends(get_db)):
    task = await owned_task(db, task_id, owner)
    return {"task_id": task.id, "segments": task.transcript_json or []}


@router.post("/{task_id}/clips/supplemental", response_model=list[ClipResponse])
async def ensure_supplemental_clips(task_id: UUID, owner: UUID = Depends(current_owner), db=Depends(get_db)):
    task = await owned_task(db, task_id, owner, lock=True, clips=True)
    if public_status(task.status) != "completed":
        raise HTTPException(409, "任务尚未完成")
    if task.video_input_id:
        return []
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
    if task.video_input_id:
        video_input = await db.get(VideoAnalysisInput, task.video_input_id)
        if video_input is None or video_input.status != "ready":
            raise HTTPException(409, "分析输入不可用，请重新创建任务")
    elif not task.transcript_json:
        upload = await db.get(AudioUpload, task.audio_upload_id) if task.audio_upload_id else None
        if upload is None or not Path(upload.storage_path).is_file():
            raise HTTPException(409, "音频不可用，请重新上传并创建任务")
    reset_task_for_retry(task)
    enqueue_video(db, task)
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
                    "branch_status": task.branch_status,
                    "degraded": (task.video_context or {}).get("degraded", False),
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
