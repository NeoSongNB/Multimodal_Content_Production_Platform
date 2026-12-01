"""Ownership, immutable upload publication and shared asset registration."""

import asyncio
import hashlib
import logging
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path, PureWindowsPath
from typing import Literal
from uuid import UUID, uuid4, uuid5
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as insert_postgres
from sqlalchemy.dialects.sqlite import insert as insert_sqlite

from app.config import settings
from app.db import async_session
from app.models.database import AudioUpload, Clip, Task, User
from .models import Asset, AssetFolder, AssetRelation, AssetUpload, now
from .schemas import AssetDetail, AssetView, RelationView, UploadCompleted, UploadInput, UploadPending
from .storage import MIME_EXTENSIONS, get_storage, storage_call

logger = logging.getLogger(__name__)
SHANGHAI = ZoneInfo("Asia/Shanghai")


def object_key(prefix, owner, mime):
    return f"{prefix}/{owner.hex}/{uuid4().hex}.{MIME_EXTENSIONS[mime]}"


def sniff_mime(header):
    if len(header) >= 16 and header[4:8] == b"ftyp" and header[8:12] not in {b"qt  ", b"avif", b"heic", b"mif1"}:
        return "video/mp4"
    if header.startswith(b"\x89PNG\r\n\x1a\n") and header[12:16] == b"IHDR":
        return "image/png"
    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if header[:4] == b"RIFF" and header[8:16] in {b"WEBPVP8 ", b"WEBPVP8L", b"WEBPVP8X"}:
        return "image/webp"
    return None


def validate_upload(data):
    limit = settings.asset_video_max_bytes if data.media_type == "video" else settings.asset_image_max_bytes
    if data.size_bytes > limit:
        raise HTTPException(413, "文件超出大小限制")
    if data.mime_type not in MIME_EXTENSIONS or not data.mime_type.startswith(f"{data.media_type}/"):
        raise HTTPException(415, "仅支持 MP4、PNG、JPEG 和 WebP")
    if data.category == "video_clip" or data.source_clip_id:
        if not data.source_clip_id or data.category != "video_clip" or data.mime_type != "video/mp4":
            raise HTTPException(422, "视频片段归档需要 MP4 及 source_clip_id")
    if data.category in {"cover", "illustration"} and data.media_type != "image":
        raise HTTPException(422, "该分类仅适用于图片")


class AssetService:
    def __init__(self, db, owner: UUID):
        self.db = db
        self.owner = owner

    async def lock_owner(self):
        await self.db.execute(select(User.id).where(User.id == self.owner).with_for_update(key_share=True))

    async def asset(self, asset_id, *, status="active", lock=False):
        query = select(Asset).where(Asset.id == asset_id, Asset.owner_id == self.owner)
        if status:
            query = query.where(Asset.status == status)
        if lock:
            query = query.with_for_update()
        asset = await self.db.scalar(query)
        if asset is None:
            raise HTTPException(404, "素材不存在")
        return asset

    async def folder(self, folder_id, *, lock=False):
        if folder_id is None:
            return None
        query = select(AssetFolder).where(AssetFolder.id == folder_id, AssetFolder.owner_id == self.owner)
        if lock:
            query = query.with_for_update()
        folder = await self.db.scalar(query)
        if folder is None:
            raise HTTPException(404, "文件夹不存在")
        return folder

    async def relations(self, asset_id):
        return list(await self.db.scalars(select(AssetRelation).where(
            AssetRelation.asset_id == asset_id, AssetRelation.owner_id == self.owner,
        ).order_by(AssetRelation.related_type)))

    async def detail(self, asset):
        data = AssetView.model_validate(asset).model_dump()
        data["relations"] = [RelationView.model_validate(row) for row in await self.relations(asset.id)]
        return AssetDetail(**data)

    async def references(self, ids):
        wanted = list(dict.fromkeys(ids))
        if not wanted:
            return []
        rows = await self.db.scalars(select(Asset).where(
            Asset.owner_id == self.owner, Asset.status == "active", Asset.id.in_(wanted),
        ))
        by_id = {row.id: row for row in rows}
        if len(wanted) != len(by_id):
            raise HTTPException(404, "参考素材不存在或已移入回收站")
        return [
            {"asset_id": str(pk), "title": by_id[pk].title,
             "description": by_id[pk].description[:600], "tags": by_id[pk].tags[:8]}
            for pk in wanted
        ]

    async def video_clip_task(self, clip_id: UUID | None, *, lock=False) -> Task | None:
        if clip_id is None:
            return None
        query = (
            select(Task).join(Clip, Clip.task_id == Task.id)
            .where(Clip.id == clip_id, Task.owner_id == self.owner, Task.deleted_at.is_(None), Task.status == "completed")
        )
        if lock:
            query = query.with_for_update()
        task = await self.db.scalar(query)
        if task is None:
            raise HTTPException(404, "可归档的视频片段不存在")
        return task

    async def video_folder(self, task: Task) -> UUID:
        filename = task.video_filename
        if task.audio_upload_id:
            # The browser keeps the original video basename in the audio upload.
            original = await self.db.scalar(select(AudioUpload.filename).where(
                AudioUpload.id == task.audio_upload_id, AudioUpload.owner_id == self.owner,
            ))
            if original and original != ".mp3":
                filename = original
        title = PureWindowsPath(filename).stem
        return await self.workflow_folder("video_task", task.id, title, task.created_at)

    async def workflow_folder(
        self, source: Literal["video_task", "content_workflow"], source_id: UUID,
        title: str, created_at: datetime,
    ) -> UUID:
        # The workflow identity survives folder rename and move operations.
        folder_id = uuid5(self.owner, f"asset-folder:{source}:{source_id}")
        stamp = created_at.replace(tzinfo=UTC) if created_at.tzinfo is None else created_at
        timestamp = stamp.astimezone(SHANGHAI).strftime("%Y/%m/%d/%H/%M")
        base = " ".join(title.split()) or ("视频" if source == "video_task" else "图文选题")
        label_suffix = "剪裁" if source == "video_task" else ""
        existing = select(AssetFolder.id).where(
            AssetFolder.id == folder_id, AssetFolder.owner_id == self.owner,
        ).with_for_update()
        insert_folder = insert_sqlite if self.db.get_bind().dialect.name == "sqlite" else insert_postgres
        for number in count(1):
            if await self.db.scalar(existing):
                return folder_id
            copy_suffix = f"（{number}）" if number > 1 else ""
            suffix = f"{label_suffix}{copy_suffix} · {timestamp}"
            name = base[:100 - len(suffix)].rstrip() + suffix
            # Either the workflow ID or the root folder name can conflict.
            created = await self.db.scalar(insert_folder(AssetFolder).values(
                id=folder_id, owner_id=self.owner, parent_key="", name=name,
            ).on_conflict_do_nothing().returning(AssetFolder.id))
            if created:
                return folder_id

    def register(self, *, key, filename, mime, size, category, title, sources, description="", tags=None, folder_id=None):
        asset = Asset(
            id=uuid4(), owner_id=self.owner, object_key=key, filename=filename, mime_type=mime,
            size_bytes=size, media_type=mime.split("/")[0], category=category, title=title or Path(filename).stem[:200],
            description=description, tags=tags or [], folder_id=folder_id, status="active", created_at=now(),
        )
        self.db.add(asset)
        for kind, pk, action in sources:
            self.db.add(AssetRelation(
                owner_id=self.owner, asset_id=asset.id, related_type=kind, related_id=pk, relation_type=action,
            ))
        return asset

    @staticmethod
    async def verify_object(store, key, mime, size):
        info = await storage_call(store.head, key)
        if info is None:
            raise HTTPException(409, "对象尚未上传")
        if info.size != size:
            raise HTTPException(422, "文件大小与上传声明不符")
        if info.mime != mime:
            raise HTTPException(415, "存储对象 MIME 与上传声明不符")
        if not info.etag:
            raise HTTPException(503, "存储对象缺少可校验的版本信息")
        header = await storage_call(store.probe, key, info.etag, size)
        if sniff_mime(header) != mime:
            raise HTTPException(415, "文件内容与声明的格式不符")
        return info

    async def start_upload(self, data: UploadInput, idem):
        validate_upload(data)
        fingerprint = hashlib.sha256(data.model_dump_json().encode()).hexdigest()
        await self.lock_owner()
        session = await self.db.scalar(select(AssetUpload).where(
            AssetUpload.owner_id == self.owner, AssetUpload.idempotency_key == idem,
        ).with_for_update())
        if session is None:
            await self.video_clip_task(data.source_clip_id)
            await self.folder(data.folder_id)
            session = AssetUpload(
                owner_id=self.owner, idempotency_key=idem, fingerprint=fingerprint, payload=data.model_dump(mode="json"),
                object_key=object_key("staging", self.owner, data.mime_type), status="pending",
                expires_at=now() + timedelta(hours=24),
            )
            self.db.add(session)
            await self.db.flush()
        if session.fingerprint != fingerprint:
            raise HTTPException(409, "该幂等键已用于不同的文件资料")
        if session.status == "completed":
            return UploadCompleted(upload_id=session.id, asset_id=session.asset_id)
        self.ensure_pending(session)
        seconds = min(settings.asset_upload_url_seconds, int((session.expires_at - now()).total_seconds()))
        if seconds <= 0:
            raise HTTPException(409, "上传会话已过期")
        store = get_storage()
        url, headers = await storage_call(store.sign_put, session.object_key, data.mime_type, seconds)
        # A signed PUT can remain usable after completion or cancellation.
        session.cleanup_after = now() + timedelta(seconds=seconds, minutes=15)
        await self.db.commit()
        return UploadPending(upload_id=session.id, upload_url=url, required_headers=headers, expires_in=seconds)

    async def upload(self, upload_id):
        session = await self.db.scalar(select(AssetUpload).where(
            AssetUpload.id == upload_id, AssetUpload.owner_id == self.owner,
        ).with_for_update().execution_options(populate_existing=True))
        if session is None:
            raise HTTPException(404, "上传会话不存在")
        return session

    @staticmethod
    def ensure_pending(session):
        if session.status != "pending":
            raise HTTPException(409, "上传会话已取消或已过期")
        if session.expires_at <= now():
            raise HTTPException(409, "上传会话已过期")

    async def complete_upload(self, upload_id):
        session = await self.upload(upload_id)
        if session.status == "completed":
            return await self.detail(await self.asset(session.asset_id, status=None))
        self.ensure_pending(session)
        data = UploadInput.model_validate(session.payload)
        store = get_storage()
        if not session.source_etag:
            await self.video_clip_task(data.source_clip_id)
            info = await self.verify_object(store, session.object_key, data.mime_type, data.size_bytes)
            session.source_etag = info.etag
            session.candidate_key = object_key("objects", self.owner, data.mime_type)
            # Persist the immutable copy inputs before any external write.
            await self.db.commit()
            session = await self.upload(upload_id)
            if session.status == "completed":
                return await self.detail(await self.asset(session.asset_id, status=None))
            self.ensure_pending(session)
        task = await self.video_clip_task(data.source_clip_id, lock=True)
        await self.folder(data.folder_id, lock=True)
        if await storage_call(store.head, session.candidate_key) is None:
            await storage_call(store.copy, session.object_key, session.candidate_key, session.source_etag)
        await self.verify_object(store, session.candidate_key, data.mime_type, data.size_bytes)
        folder_id = data.folder_id
        sources = []
        if task is not None:
            sources = [("clip", data.source_clip_id, "derived_from"), ("video_task", task.id, "generated_from")]
            if folder_id is None:
                folder_id = await self.video_folder(task)
        asset = self.register(
            key=session.candidate_key, filename=data.filename, mime=data.mime_type, size=data.size_bytes,
            category=data.category, title=data.title, sources=sources, description=data.description,
            tags=data.tags, folder_id=folder_id,
        )
        await self.db.flush()
        session.asset_id = asset.id
        session.status = "completed"
        await self.db.commit()
        return await self.detail(asset)

    async def cancel_upload(self, upload_id):
        session = await self.upload(upload_id)
        if session.status == "completed":
            raise HTTPException(409, "该会话已完成，请到素材中心管理成品")
        session.status = "cancelled"
        session.cleanup_after = session.cleanup_after or now()
        await self.db.commit()


async def cleanup_uploads():
    store = get_storage()
    async with async_session() as db:
        sessions = (await db.scalars(
            select(AssetUpload).where(
                AssetUpload.cleanup_after <= now(),
                (AssetUpload.status != "pending") | (AssetUpload.expires_at <= now()),
            ).order_by(AssetUpload.cleanup_after).limit(20).with_for_update(skip_locked=True)
        )).all()
        for session in sessions:
            try:
                await storage_call(store.delete, session.object_key)
                if session.status != "completed" and session.candidate_key:
                    await storage_call(store.delete, session.candidate_key)
            except HTTPException:
                session.cleanup_after = now() + timedelta(minutes=5)
                continue
            if session.status == "pending":
                session.status = "expired"
            session.cleanup_after = None
        await db.commit()


async def cleanup_loop():
    from app.content.asset_output import cleanup_cancelled_images

    while True:
        await asyncio.sleep(60)
        try:
            await cleanup_uploads()
            await cleanup_cancelled_images()
        except HTTPException:
            continue
        except Exception as error:
            logger.warning("Asset cleanup failed (%s)", type(error).__name__)
