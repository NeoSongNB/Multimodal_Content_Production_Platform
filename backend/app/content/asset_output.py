"""Archive generated images without re-running successful provider work."""

import asyncio
import logging
from datetime import timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID, uuid4

from sqlalchemy import select

from app.assets.models import now
from app.assets.service import AssetService, object_key, sniff_mime
from app.assets.storage import MIME_EXTENSIONS, get_storage, storage_call
from app.config import settings
from app.db import async_session
from .models import ContentArticle, ContentRun, GeneratedImage

logger = logging.getLogger(__name__)
image_slots = asyncio.Semaphore(6)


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


def stored_image(item):
    return {
        "id": str(item.id), "index": item.image_index, "visual_point": item.visual_point,
        "status": item.status, "error_stage": item.error_stage,
        **({"asset_id": str(item.asset_id)} if item.asset_id else {}),
    }


class ImageOutput:
    def __init__(self, run_id, execution_id):
        self.run_id = run_id
        self.execution_id = execution_id
        self.parallel = asyncio.Semaphore(3)

    async def prepare(self, state):
        async with async_session() as db:
            run = await active_run(db, self.run_id, self.execution_id)
            origin = run.origin or {}
            if origin.get("kind") == "images":
                article = await db.get(ContentArticle, UUID(origin["article_id"]))
                positions = [index for index, asset_id in enumerate(origin["slots"]) if asset_id is None]
            else:
                article = await db.scalar(select(ContentArticle).where(
                    ContentArticle.workflow_id == run.id,
                    ContentArticle.version == state["approved_article_version"],
                ))
                positions = range(len(state["visual_points"]))
            if article is None:
                raise RuntimeError("approved article version missing")
            existing = (await db.scalars(select(GeneratedImage).where(GeneratedImage.workflow_id == run.id))).all()
            if not existing:
                existing = [
                    GeneratedImage(id=uuid4(), workflow_id=run.id, article_id=article.id,
                                   image_index=index, visual_point=point, status="pending")
                    for index, point in zip(positions, state["visual_points"], strict=True)
                ]
                db.add_all(existing)
            if any(item.article_id != article.id for item in existing):
                raise ExecutionEnded
            run.status = "generating_images"
            await db.commit()
            return existing

    async def __call__(self, state, provider, store_image):
        items = await self.prepare(state)
        results = await self.process(items, provider, store_image)
        async with async_session() as db:
            run = await active_run(db, self.run_id, self.execution_id, lock=False)
            for index, asset_id in enumerate((run.origin or {}).get("slots", [])):
                if asset_id:
                    results.append({"index": index, "status": "completed", "asset_id": asset_id})
        return sorted(results, key=lambda result: result["index"])

    async def process(self, items, provider, store_image):
        return await asyncio.gather(*(self.process_one(item, provider, store_image) for item in items))

    async def process_one(self, previous, provider, store_image):
        if previous.asset_id:
            return stored_image(previous)
        stage = "generation"
        try:
            async with self.parallel, image_slots:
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
            await asyncio.to_thread(path.unlink, missing_ok=True)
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
                await asyncio.to_thread(spool_path(item.id).unlink, missing_ok=True)
            except Exception as error:
                logger.warning("Cancelled image cleanup %s failed (%s)", item.id, type(error).__name__)
                continue
            item.status = "cancelled"
        await db.commit()
