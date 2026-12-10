"""Archive generated images without re-running successful provider work."""

import asyncio
import logging
import time
from datetime import timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID

from sqlalchemy import select

from app.assets.models import now
from app.assets.service import AssetService, object_key, sniff_mime
from app.assets.storage import MIME_EXTENSIONS, get_storage, storage_call
from app.config import settings
from app.db import async_session
from app.workers.jobs import retryable_storage_error
from .models import ContentArticle, ContentRun, GeneratedImage
from .providers import ImageService

logger = logging.getLogger(__name__)
image_limit = asyncio.Semaphore(6)
ARK_LINK_REUSE_SECONDS = 23 * 60 * 60


class ExecutionEnded(Exception):
    pass


def durable_file(path: Path, data: bytes):
    import os

    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            temp.replace(path)
        finally:
            stream.close()
            temp.unlink(missing_ok=True)


async def get_run(db, run_id, lock=False):
    query = select(ContentRun).where(ContentRun.id == run_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return await db.scalar(query)


async def active_run(db, run_id, execution_id, lock=True):
    run = await get_run(db, run_id, lock)
    if run is None or run.status == "cancelled" or run.execution_id != execution_id:
        raise ExecutionEnded
    return run


def spool_path(item_id):
    return Path(settings.storage_dir) / "asset-spool" / item_id.hex


def fresh_ark_link(path: Path) -> str | None:
    try:
        if time.time() - path.stat().st_mtime < ARK_LINK_REUSE_SECONDS:
            return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        pass
    return None


def clear_spool(path: Path):
    path.unlink(missing_ok=True)
    path.with_suffix(".ark-url").unlink(missing_ok=True)


def stored_image(item):
    return {
        "id": str(item.id), "index": item.image_index, "visual_point": item.visual_point,
        "status": item.status, "error_stage": item.error_stage,
        **({"asset_id": str(item.asset_id)} if item.asset_id else {}),
    }


def historical_reused_images(run):
    # Before visual review, reused assets were stored in the branch metadata.
    return {index: UUID(asset_id) for index, asset_id in enumerate((run.origin or {}).get("slots", [])) if asset_id}


class ImageOutput:
    def __init__(self, run_id, execution_id):
        self.run_id = run_id
        self.execution_id = execution_id
        self.parallel = asyncio.Semaphore(3)

    async def process(self, items, provider, store_image):
        results = await asyncio.gather(
            *(self.process_one(item, provider, store_image) for item in items), return_exceptions=True,
        )
        for result in results:
            if isinstance(result, BaseException):
                raise result
        return results

    async def process_one(self, previous, provider, store_image):
        if previous.asset_id:
            return stored_image(previous)
        stage = "generation"
        try:
            async with self.parallel, image_limit:
                async with async_session() as db:
                    await active_run(db, self.run_id, self.execution_id)
                    item = await db.get(GeneratedImage, previous.id)
                    item.status, item.execution_id, item.error_stage = "generating", self.execution_id, None
                    await db.commit()
                path = spool_path(item.id)
                data = b""
                if path.exists() or item.object_key:
                    stage = "storage"
                    if not item.object_key:
                        data = await asyncio.to_thread(path.read_bytes)
                else:
                    if isinstance(provider, ImageService) and provider.ark_download_limit is not None:
                        link_path = path.with_suffix(".ark-url")
                        url = await asyncio.to_thread(fresh_ark_link, link_path)
                        if not url:
                            url = await provider.request_ark_image(item.visual_point)
                            await asyncio.to_thread(durable_file, link_path, url.encode("utf-8"))
                        stage = "download"
                        data = await provider.download_ark_image(url, provider.ark_download_limit)
                    else:
                        data = await provider.generate(item.visual_point)
                    mime = sniff_mime(data[:128]) if data else None
                    if not mime or not mime.startswith("image/") or len(data) > settings.asset_image_max_bytes:
                        raise ValueError("无效的配图产物")
                stage = "storage"
                asset_id = await store_image(str(self.run_id), item.image_index, data)
                return {**stored_image(item), "status": "completed", "asset_id": asset_id}
        except ExecutionEnded:
            return {**stored_image(previous), "status": "failed"}
        except Exception as error:
            if retryable_storage_error(error):
                raise
            logger.warning("Content %s image %s %s failed (%s)", self.run_id, previous.id, stage, type(error).__name__)
            async with async_session() as db:
                try:
                    await active_run(db, self.run_id, self.execution_id)
                except ExecutionEnded:
                    return {**stored_image(previous), "status": "failed"}
                failure = await db.get(GeneratedImage, previous.id)
                if not failure.asset_id:
                    failure.status, failure.error_stage = "failed", stage
                    await db.commit()
                return stored_image(failure)

    async def store_image(self, workflow_id: str, index: int, data: bytes) -> str:
        if UUID(workflow_id) != self.run_id:
            raise ExecutionEnded
        async with async_session() as db:
            run = await active_run(db, self.run_id, self.execution_id)
            item = await db.scalar(select(GeneratedImage).where(
                GeneratedImage.workflow_id == self.run_id, GeneratedImage.image_index == index,
            ))
            if not item or item.execution_id != self.execution_id:
                raise ExecutionEnded
            if item.asset_id:
                return str(item.asset_id)
            path = spool_path(item.id)
            if not item.object_key:
                mime = sniff_mime(data[:128])
                if not mime or not mime.startswith("image/") or len(data) > settings.asset_image_max_bytes:
                    raise ValueError("无效的配图产物")
                if not path.exists():
                    await asyncio.to_thread(durable_file, path, data)
                item.mime_type, item.size_bytes = mime, len(data)
                item.object_key = object_key("objects", run.owner_id, mime)
            key, mime, size, item_id = item.object_key, item.mime_type, item.size_bytes, item.id
            run.status = "persisting_assets"
            await db.commit()

        store = get_storage()
        if await storage_call(store.head, key) is None:
            if not path.exists():
                # The durable copy and TOS copy are both missing. Clear this
                # attempt so a later explicit retry may regenerate the item.
                async with async_session() as db:
                    await active_run(db, self.run_id, self.execution_id)
                    current = await db.get(GeneratedImage, item_id)
                    current.object_key = current.mime_type = current.size_bytes = None
                    await db.commit()
                raise FileNotFoundError
            await storage_call(store.put, key, path, mime)
        await AssetService.verify_object(store, key, mime, size)

        async with async_session() as db:
            run = await active_run(db, self.run_id, self.execution_id)
            item = await db.get(GeneratedImage, item_id)
            if item.asset_id:
                return str(item.asset_id)
            article = await db.get(ContentArticle, item.article_id)
            topic = run.state.get("selected_topic") or run.request["topic_direction"]
            assets = AssetService(db, run.owner_id)
            root = await db.get(ContentRun, run.root_id) if run.root_id else run
            folder_title = root.state.get("selected_topic") or root.request["topic_direction"]
            folder_id = await assets.workflow_folder("content_workflow", root.id, folder_title)
            version = article.display_version or article.version
            asset = assets.register(
                key=key, filename=f"article-{version}-{index + 1}.{MIME_EXTENSIONS[mime]}",
                mime=mime, size=size, category="cover" if index == 0 else "illustration",
                title=f"{topic[:170]} 配图 {index + 1}",
                folder_id=folder_id,
                sources=[("content_workflow", root.id, "generated_by"),
                         ("content_article", article.id, "illustrates"),
                         ("image_item", item.id, "generated_from")],
            )
            await db.flush()
            item.asset_id, item.status, item.error_stage = asset.id, "completed", None
            await db.commit()

        try:
            await asyncio.to_thread(clear_spool, path)
        except OSError:
            logger.warning("Could not clear archived image spool %s", item_id)
        return str(asset.id)


async def cleanup_cancelled_images():
    async with async_session() as db:
        items = (await db.scalars(select(GeneratedImage).join(ContentRun).where(
            ContentRun.status == "cancelled", ContentRun.execution_started_at < now() - timedelta(minutes=10),
            GeneratedImage.asset_id.is_(None), GeneratedImage.status != "cancelled",
        ).limit(20).with_for_update(skip_locked=True, of=GeneratedImage))).all()
        for item in items:
            try:
                if item.object_key:
                    await storage_call(get_storage().delete, item.object_key)
                await asyncio.to_thread(clear_spool, spool_path(item.id))
            except Exception as error:
                logger.warning("Cancelled image cleanup %s failed (%s)", item.id, type(error).__name__)
                continue
            item.status = "cancelled"
        await db.commit()
