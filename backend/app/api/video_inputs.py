"""Private, bounded image uploads for video analysis."""

import hashlib
import io
import json
import logging
import shutil
from datetime import timedelta, timezone
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator
from sqlalchemy import exists, select, update
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import ClientDisconnect

from app.api.auth import current_owner
from app.api.upload import owned_upload, utcnow
from app.config import settings
from app.db import async_session, get_db
from app.models.database import Task, VideoAnalysisInput, VideoFrame, VideoInputBatch
from app.services.video_config import get_video_settings

AnalysisMode = Literal["audio_only", "visual_only", "multimodal"]
FrameKey = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
ImageReason = Literal["first", "scene", "interval", "tail", "segment"]
router = APIRouter(prefix="/api/v1/uploads/video-inputs", tags=["video-inputs"])


class InputCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    video_filename: str = Field(min_length=1, max_length=500)
    analysis_mode: Literal["visual_only", "multimodal"]
    source_duration_ms: int = Field(gt=0, le=2_147_483_647, strict=True)
    range_start_ms: int = Field(ge=0, strict=True)
    range_duration_ms: int = Field(gt=0, strict=True)
    expected_frames: int = Field(gt=0, le=300, strict=True)

    @model_validator(mode="after")
    def validate_bounds(self):
        if self.range_start_ms + self.range_duration_ms > self.source_duration_ms:
            raise ValueError("所选时间范围超出源视频")
        return self


class FrameManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    frame_key: FrameKey
    timestamp_ms: int = Field(ge=0, strict=True)
    coverage_end_ms: int = Field(gt=0, strict=True)
    width: int = Field(gt=0, strict=True)
    height: int = Field(gt=0, strict=True)
    size_bytes: int = Field(gt=0, strict=True)
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    dhash: str = Field(pattern=r"^[a-f0-9]{16}$")
    sample_reason: ImageReason


class InputComplete(BaseModel):
    model_config = ConfigDict(extra="forbid")
    frame_keys: list[FrameKey] = Field(min_length=1, max_length=300)
    audio_upload_id: UUID | None = None
    audio_state: Literal["uploaded", "no_audio_track", "not_requested"] | None = None
    candidate_frames: int | None = Field(default=None, ge=1, le=2_147_483_647, strict=True)
    coverage_limited: bool = False
    sampling_fallback_segments: int = Field(default=0, ge=0, le=301, strict=True)


logger = logging.getLogger(__name__)
frame_adapter = TypeAdapter(list[FrameManifest])
key_adapter = TypeAdapter(FrameKey)


def fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def input_folder(input_id: UUID) -> Path:
    return Path(settings.storage_dir).resolve() / "video-inputs" / str(input_id)


def frame_path(frame: VideoFrame) -> Path:
    return input_folder(frame.input_id) / frame.object_key


def prune_folder(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)


async def owned_input(db, input_id: UUID, owner: UUID, *, lock=False) -> VideoAnalysisInput:
    query = select(VideoAnalysisInput).where(VideoAnalysisInput.id == input_id, VideoAnalysisInput.owner_id == owner)
    input_row = await db.scalar(query.with_for_update() if lock else query)
    if input_row is None:
        raise HTTPException(404, "视频输入会话不存在")
    return input_row


def require_uploading(input_row):
    if input_row.status != "uploading" or input_row.expires_at <= utcnow():
        raise HTTPException(409, "视频输入会话已确认或失效")


@router.post("", status_code=201)
async def create_video_input(data: InputCreate, owner: UUID = Depends(current_owner), db=Depends(get_db)):
    cfg = get_video_settings()
    if data.expected_frames > cfg.max_frames:
        raise HTTPException(413, "关键帧数超过任务上限")
    input_row = VideoAnalysisInput(
        owner_id=owner, mode=data.analysis_mode,
        expires_at=utcnow() + timedelta(hours=cfg.input_ttl_hours),
        **data.model_dump(exclude={"analysis_mode"}),
    )
    db.add(input_row)
    await db.commit()
    return {"input_id": input_row.id, "expires_at": input_row.expires_at, "limits": cfg.upload_limits()}


@router.get("/limits")
async def limits(_owner: UUID = Depends(current_owner)):
    return get_video_settings().upload_limits()


async def read_batch(request: Request, cfg):
    size = 0

    async def bounded_stream():
        nonlocal size
        try:
            async for chunk in request.stream():
                size += len(chunk)
                if size > min(cfg.upload_bytes, cfg.frame_bytes * cfg.upload_batch_frames) + 128_000:
                    raise MultiPartException("关键帧批次超过上传大小限制")
                yield chunk
        except ClientDisconnect:
            raise MultiPartException("关键帧上传连接已中断") from None

    parser = MultiPartParser(request.headers, bounded_stream(), max_files=cfg.upload_batch_frames, max_fields=2)
    try:
        return await parser.parse()
    except MultiPartException as exc:
        status = 413 if "超过" in exc.message or "Too many files" in exc.message else 422
        raise HTTPException(status, exc.message) from None


def verify_frame(raw: bytes, manifest: FrameManifest, content_type: str | None, max_edge: int) -> None:
    if manifest.size_bytes != len(raw) or hashlib.sha256(raw).hexdigest() != manifest.digest:
        raise HTTPException(422, "关键帧字节数或摘要不匹配")
    expected = {"image/jpeg": "JPEG", "image/png": "PNG"}.get(content_type)
    if expected is None:
        raise HTTPException(415, "仅支持 JPEG 或 PNG 关键帧")
    try:
        with Image.open(io.BytesIO(raw), formats=[expected]) as image:
            if image.size != (manifest.width, manifest.height) or max(image.size) > max_edge:
                raise HTTPException(422, "关键帧尺寸不匹配或超限")
            if getattr(image, "is_animated", False):
                raise HTTPException(415, "关键帧应为静态图片")
            image.verify()
        with Image.open(io.BytesIO(raw), formats=[expected]) as image:
            image.load()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise HTTPException(415, "关键帧内容无法解码") from None


async def batch_frames(db, input_id, keys):
    rows = await db.scalars(select(VideoFrame).where(VideoFrame.input_id == input_id, VideoFrame.frame_key.in_(keys)))
    return sorted(rows, key=lambda frame: frame.timestamp_ms)


def frame_ack(rows):
    return {"count": len(rows), "frames": [{"frame_key": row.frame_key, "frame_id": row.id} for row in rows]}


@router.post(
    "/{input_id}/frames", status_code=201,
    openapi_extra={"requestBody": {"required": True, "content": {"multipart/form-data": {"schema": {
        "type": "object", "required": ["batch_key", "manifest", "files"],
        "properties": {
            "batch_key": {"type": "string"}, "manifest": {"type": "string", "description": "JSON array of frame metadata in file order"},
            "files": {"type": "array", "items": {"type": "string", "format": "binary"}},
        },
    }}}}},
)
async def upload_frames(input_id: UUID, request: Request, owner: UUID = Depends(current_owner), db=Depends(get_db)):
    cfg = get_video_settings()
    input_row = await owned_input(db, input_id, owner)
    if input_row.status not in {"uploading", "ready"}:
        raise HTTPException(409, "视频输入会话已失效")
    await db.commit()  # Release the read transaction before receiving the request body.
    form = await read_batch(request, cfg)
    staging = input_folder(input_id).parent / "staging" / str(uuid4())
    written = []
    committed = False
    try:
        try:
            batch_key = key_adapter.validate_python(form.get("batch_key"))
            manifest = frame_adapter.validate_json(str(form.get("manifest")))
        except ValidationError:
            raise HTTPException(422, "批次键或关键帧清单无效") from None
        files = form.getlist("files")
        if not 1 <= len(manifest) == len(files) <= cfg.upload_batch_frames or not all(isinstance(f, UploadFile) for f in files):
            raise HTTPException(422, "关键帧文件与清单数量不一致")
        keys = [meta.frame_key for meta in manifest]
        times = [meta.timestamp_ms for meta in manifest]
        if len(set(keys)) != len(keys) or len(set(times)) != len(times):
            raise HTTPException(409, "批次内关键帧键或时间戳重复")
        await run_in_threadpool(staging.mkdir, parents=True)
        frames = []
        for meta, file in zip(manifest, files, strict=True):
            if not input_row.range_start_ms <= meta.timestamp_ms < meta.coverage_end_ms <= input_row.range_end_ms:
                raise HTTPException(422, "关键帧超出所选时间范围")
            data = await file.read(cfg.frame_bytes + 1)
            if len(data) > cfg.frame_bytes:
                raise HTTPException(413, "单帧超过大小限制")
            await run_in_threadpool(verify_frame, data, meta, file.content_type, cfg.max_edge)
            object_key = uuid4().hex + (".jpg" if file.content_type == "image/jpeg" else ".png")
            await run_in_threadpool((staging / object_key).write_bytes, data)
            frames.append(VideoFrame(input_id=input_id, object_key=object_key, mime_type=file.content_type, **meta.model_dump()))
        digest = fingerprint([frame.model_dump() for frame in manifest])
        input_row = await owned_input(db, input_id, owner, lock=True)
        existing_batch = await db.get(VideoInputBatch, (input_id, batch_key))
        if existing_batch and input_row.status in {"uploading", "ready"}:
            if existing_batch.digest != digest:
                raise HTTPException(409, "批次键已被其他内容使用")
            return frame_ack(await batch_frames(db, input_id, keys))
        require_uploading(input_row)
        existing = list(await db.scalars(select(VideoFrame).where(VideoFrame.input_id == input_id)))
        if any(row.frame_key in keys or row.timestamp_ms in times for row in existing):
            raise HTTPException(409, "关键帧键或时间戳已存在")
        if len(existing) + len(frames) > min(input_row.expected_frames, cfg.max_frames):
            raise HTTPException(413, "关键帧数超过会话上限")
        if sum(row.size_bytes for row in [*existing, *frames]) > cfg.upload_bytes:
            raise HTTPException(413, "关键帧总字节数超过限制")
        folder = input_folder(input_id)
        await run_in_threadpool(folder.mkdir, parents=True, exist_ok=True)
        for row in frames:
            path = frame_path(row)
            written.append(path)
            await run_in_threadpool((staging / row.object_key).rename, path)
        db.add_all([VideoInputBatch(input_id=input_id, batch_key=batch_key, digest=digest), *frames])
        await db.commit()
        committed = True
        return frame_ack(frames)
    finally:
        if not committed:
            for path in written:
                await run_in_threadpool(path.unlink, missing_ok=True)
        await run_in_threadpool(prune_folder, staging)
        await form.close()


def complete_response(row):
    return {"input_id": row.id, "status": row.status, "coverage": row.coverage}


@router.post("/{input_id}/complete")
async def complete_video_input(input_id: UUID, data: InputComplete, owner: UUID = Depends(current_owner), db=Depends(get_db)):
    input_row = await owned_input(db, input_id, owner, lock=True)
    digest = fingerprint({**data.model_dump(mode="json"), "frame_keys": sorted(data.frame_keys)})
    if input_row.status == "ready":
        if digest == input_row.manifest_digest:
            return complete_response(input_row)
        raise HTTPException(409, "已确认的会话不能修改")
    require_uploading(input_row)
    frames = await batch_frames(db, input_id, data.frame_keys)
    if len(frames) != len(data.frame_keys) or len(frames) != input_row.expected_frames or any(
        not frame_path(frame).is_file() for frame in frames
    ):
        raise HTTPException(422, "最终帧清单不完整或存在重复")
    if data.candidate_frames is not None and data.candidate_frames < len(frames):
        raise HTTPException(422, "候选帧数小于已确认帧数")
    if any(a.coverage_end_ms > b.timestamp_ms for a, b in zip(frames, frames[1:])):
        raise HTTPException(422, "关键帧覆盖区间发生重叠")
    audio_state = data.audio_state or ("uploaded" if data.audio_upload_id else "not_requested")
    if (audio_state == "uploaded") != bool(data.audio_upload_id):
        raise HTTPException(422, "音频上传状态与音频 ID 不匹配")
    audio_bytes = 0
    if data.audio_upload_id:
        if input_row.mode == "visual_only":
            raise HTTPException(422, "视觉模式不接受音频")
        audio = await owned_upload(db, data.audio_upload_id, owner, lock=True)
        if audio.expires_at <= utcnow() or not Path(audio.storage_path).is_file():
            raise HTTPException(409, "音频已过期或不可用")
        used = await db.scalar(select(exists().where(
            Task.audio_upload_id == audio.id, Task.deleted_at.is_(None),
        )))
        reserved = await db.scalar(select(exists().where(
            VideoAnalysisInput.audio_upload_id == audio.id, VideoAnalysisInput.status == "ready",
        )))
        if used or reserved:
            raise HTTPException(409, "音频已关联其他分析输入")
        input_row.audio_upload_id = audio.id
        audio_bytes = audio.size_bytes
    input_row.audio_state = audio_state
    input_row.coverage = {
        "range_start_ms": input_row.range_start_ms, "range_end_ms": input_row.range_end_ms,
        "source_duration_ms": input_row.source_duration_ms, "retained_frames": len(frames),
        "candidate_frames": data.candidate_frames, "limited": data.coverage_limited,
        "sampling_fallback_segments": data.sampling_fallback_segments,
        "frame_bytes": sum(row.size_bytes for row in frames), "audio_bytes": audio_bytes,
        "intervals_ms": [[row.timestamp_ms, row.coverage_end_ms] for row in frames],
    }
    await run_in_threadpool(discard_orphan_frames, input_folder(input_id), {frame.object_key for frame in frames})
    input_row.manifest_digest = digest
    input_row.status = "ready"
    await db.commit()
    return complete_response(input_row)


def discard_orphan_frames(folder: Path, registered: set[str]) -> None:
    for path in folder.iterdir():
        if path.is_file() and path.name not in registered:
            path.unlink(missing_ok=True)


def private_frame_response(frame):
    path = frame_path(frame)
    if not path.is_file():
        raise HTTPException(404, "关键帧文件已清理")
    return FileResponse(path, media_type=frame.mime_type, headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
    })


async def cleanup_video_inputs():
    cfg = get_video_settings()
    cutoff = utcnow() - timedelta(hours=cfg.deleted_keep_hours)
    async with async_session() as db:
        bound = exists().where(Task.video_input_id == VideoAnalysisInput.id)
        deleted = exists().where(Task.video_input_id == VideoAnalysisInput.id, Task.deleted_at <= cutoff)
        rows = list(await db.scalars(select(VideoAnalysisInput).where(
            (VideoAnalysisInput.status == "purging") | (
                (VideoAnalysisInput.status.in_(["uploading", "ready"])) &
                (((VideoAnalysisInput.expires_at <= utcnow()) & ~bound) | deleted)
            ),
        ).limit(100).with_for_update(skip_locked=True)))
        for row in rows:
            row.status = "purging"
            row.audio_upload_id = None
        await db.commit()
    purged = []
    for row in rows:
        try:
            await run_in_threadpool(prune_folder, input_folder(row.id))
        except OSError:
            logger.warning("Could not remove temporary frame directory for %s", row.id)
        else:
            purged.append(row.id)
    if purged:
        async with async_session() as db:
            await db.execute(update(VideoAnalysisInput).where(
                VideoAnalysisInput.id.in_(purged), VideoAnalysisInput.status == "purging",
            ).values(status="expired"))
            await db.commit()
    root = Path(settings.storage_dir).resolve() / "video-inputs" / "staging"
    abandoned = (cutoff - timedelta(hours=cfg.input_ttl_hours)).replace(tzinfo=timezone.utc)
    await run_in_threadpool(cleanup_staging, root, abandoned.timestamp())


def cleanup_staging(root: Path, cutoff: float) -> None:
    if root.is_dir():
        for path in root.iterdir():
            if path.is_dir() and path.stat().st_mtime < cutoff:
                prune_folder(path)
