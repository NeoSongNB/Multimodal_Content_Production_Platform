"""Managed, owner-scoped audio uploads."""

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy import exists, select
from starlette.concurrency import run_in_threadpool

from app.api.auth import current_owner
from app.config import settings
from app.db import async_session, get_db
from app.models.database import AudioUpload, Task, VideoAnalysisInput

router = APIRouter(prefix="/api/v1/uploads", tags=["uploads"])
logger = logging.getLogger(__name__)
MP3_TYPES = {"audio/mpeg", "audio/mp3", "audio/x-mp3", "application/octet-stream"}


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def upload_response(upload):
    return {
        "upload_id": upload.id, "filename": upload.filename, "mime_type": upload.mime_type,
        "size_bytes": upload.size_bytes, "status": "uploaded", "expires_at": upload.expires_at,
    }


async def owned_upload(db, upload_id: UUID, owner: UUID, lock: bool = False):
    query = select(AudioUpload).where(AudioUpload.id == upload_id, AudioUpload.owner_id == owner)
    upload = await db.scalar(query.with_for_update() if lock else query)
    if upload is None:
        raise HTTPException(404, "音频上传记录不存在")
    return upload


def is_referenced():
    return exists().where(Task.audio_upload_id == AudioUpload.id, Task.deleted_at.is_(None)) | exists().where(
        VideoAnalysisInput.audio_upload_id == AudioUpload.id, VideoAnalysisInput.status == "ready",
    )


def unlink_audio(path: str):
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        logger.warning("Could not remove managed audio file", exc_info=True)


@router.post("/audio", status_code=201)
async def upload_audio(
    file: UploadFile = File(...), owner: UUID = Depends(current_owner), db=Depends(get_db),
):
    name = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    if len(name) > 255 or not name.lower().endswith(".mp3") or file.content_type not in MP3_TYPES:
        raise HTTPException(415, "仅支持 MP3 文件")
    limit = settings.audio_upload_max_bytes
    if file.size is not None and file.size > limit:
        raise HTTPException(413, "音频超过上传大小限制")

    upload_id = uuid4()
    folder = Path(settings.storage_dir).resolve() / "uploads"
    path = folder / f"{upload_id}.mp3"
    size = 0
    saved = False
    try:
        await run_in_threadpool(folder.mkdir, parents=True, exist_ok=True)
        with path.open("xb") as output:
            while chunk := await file.read(1024 * 1024):
                if not size and not (chunk.startswith(b"ID3") or (len(chunk) >= 2 and chunk[0] == 255 and chunk[1] & 224 == 224)):
                    raise HTTPException(415, "音频内容不是 MP3")
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, "音频超过上传大小限制")
                await run_in_threadpool(output.write, chunk)
        if not size:
            raise HTTPException(422, "音频文件为空")
        now = utcnow()
        upload = AudioUpload(
            id=upload_id, owner_id=owner, filename=name, mime_type="audio/mpeg",
            size_bytes=size, storage_path=str(path), created_at=now,
            expires_at=now + timedelta(hours=settings.audio_upload_ttl_hours),
        )
        db.add(upload)
        await db.commit()
        saved = True
        return upload_response(upload)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Audio upload failed for %s", upload_id)
        raise HTTPException(500, "音频保存失败") from None
    finally:
        if not saved:
            unlink_audio(str(path))
        await file.close()


@router.get("/{upload_id}")
async def get_upload(upload_id: UUID, owner: UUID = Depends(current_owner), db=Depends(get_db)):
    return upload_response(await owned_upload(db, upload_id, owner))


@router.delete("/{upload_id}", status_code=204)
async def delete_upload(upload_id: UUID, owner: UUID = Depends(current_owner), db=Depends(get_db)):
    upload = await owned_upload(db, upload_id, owner, lock=True)
    if await db.scalar(select(is_referenced()).select_from(AudioUpload).where(AudioUpload.id == upload.id)):
        raise HTTPException(409, "音频已关联任务")
    await db.delete(upload)
    await db.commit()
    await run_in_threadpool(unlink_audio, upload.storage_path)


async def cleanup_expired_uploads():
    async with async_session() as db:
        expired = await db.scalars(
            select(AudioUpload).where(AudioUpload.expires_at <= utcnow(), ~is_referenced())
            .limit(100).with_for_update(skip_locked=True)
        )
        uploads = list(expired)
        for upload in uploads:
            await db.delete(upload)
        await db.commit()
    for upload in uploads:
        await run_in_threadpool(unlink_audio, upload.storage_path)
