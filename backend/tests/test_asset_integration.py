import asyncio
from base64 import b64decode
from contextlib import asynccontextmanager
from datetime import timedelta
from os import getenv
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from openai import APITimeoutError
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import content as content_api
from app.assets import service
from app.assets.models import Asset, AssetUpload, now
from app.assets.storage import get_storage
from app.config import settings
from app.content import asset_output, runtime
from app.content.models import ContentRun
from app.content.providers import ImageService
from app.db import Base, get_db
from app.main import app
from app.models.database import Clip, Task, User
from app.workers import delivery
from app.workers.jobs import WorkerJob

PNG = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAFElEQVR4nGMMcj3AgA0wYRUdtBIAD/MBZzwhYEcAAAAASUVORK5CYII=")
MP4 = bytes.fromhex("00000018667479706d703432000000006d7034326d703431")


@pytest_asyncio.fixture
async def env(tmp_path, monkeypatch):
    url = getenv("ASSET_TEST_DATABASE_URL") or "sqlite+aiosqlite:///" + (tmp_path / "case.db").as_posix()
    schema = "case_" + uuid4().hex
    postgres = url.startswith("postgresql")
    admin = None
    if postgres:
        admin = create_async_engine(url)
        async with admin.begin() as conn:
            await conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}} if postgres else {})
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def db():
        async with sessions() as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_db, db)
    for module in (service, runtime, asset_output, content_api, delivery):
        monkeypatch.setattr(module, "async_session", sessions)
    monkeypatch.setattr(settings, "database_url", url)
    monkeypatch.setattr(settings, "auth_secret", uuid4().hex)
    monkeypatch.setattr(settings, "asset_storage", "local")
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    monkeypatch.setattr(settings, "content_mock", True)
    get_storage.cache_clear()
    stop_worker = asyncio.Event()

    async def consume_test_jobs():
        while not stop_worker.is_set():
            async with sessions() as db:
                ids = (await db.scalars(select(WorkerJob.id).where(WorkerJob.state == "queued"))).all()
            for job_id in ids:
                if claimed := await delivery.claim_job(job_id):
                    await delivery.run_claimed(claimed)
            await asyncio.sleep(0.01)

    worker = asyncio.create_task(consume_test_jobs())
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            yield client, sessions, postgres
    finally:
        stop_worker.set()
        await asyncio.wait_for(worker, timeout=4)
    get_storage.cache_clear()
    await engine.dispose()
    if admin:
        async with admin.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        await admin.dispose()


async def account(client, sessions, name):
    response = await client.post("/api/v1/auth/register", json={"username": name, "password": "local-fixture-pass"})
    assert response.status_code in {200, 201}, response.text
    async with sessions() as db:
        owner = await db.scalar(select(User.id).where(User.username == name))
    return {"Authorization": f"Bearer {response.json()['access_token']}"}, owner


async def clip_for(sessions, owner, status="completed"):
    async with sessions() as db:
        task = Task(id=uuid4(), owner_id=owner, status=status, video_filename="demo.mp4", source_path="")
        clip = Clip(id=uuid4(), task_id=task.id, clip_index=1, title="示例片段", summary="讲解可信来源",
                    clip_type="summary", start_time=2, end_time=6, duration=4, virality_score=80)
        db.add_all([task, clip])
        await db.commit()
        return str(task.id), str(clip.id)


async def start_upload(client, headers, data, key=None):
    return await client.post("/api/v1/assets/uploads", json=data,
                             headers={**headers, "Idempotency-Key": key or str(uuid4())})


def png_payload(**changes):
    return {"filename": "配图.png", "mime_type": "image/png", "size_bytes": len(PNG), "media_type": "image", **changes}


async def put(client, signed, data):
    return await client.put(signed["upload_url"], headers=signed["required_headers"], content=data)


async def finish(client, headers, signed):
    return await client.post(f"/api/v1/assets/uploads/{signed['upload_id']}/complete", headers=headers)


@pytest.mark.asyncio
@pytest.mark.parametrize("task_status", ["completed", "done"])
async def test_video_archive_is_private_immutable_and_idempotent(env, task_status):
    client, sessions, postgres = env
    owner, pk = await account(client, sessions, "video-owner")
    outsider, _ = await account(client, sessions, "video-outsider")
    task, clip = await clip_for(sessions, pk, status=task_status)
    data = {"filename": "片段.mp4", "mime_type": "video/mp4", "size_bytes": len(MP4),
            "media_type": "video", "category": "video_clip", "source_clip_id": clip, "tags": ["教程"]}
    assert (await start_upload(client, {}, data)).status_code == 401
    assert (await start_upload(client, outsider, data)).status_code == 404
    response = await start_upload(client, owner, data, "video-retry")
    assert response.status_code == 200, response.text
    signed = response.json()
    assert (await finish(client, owner, signed)).status_code == 409
    assert (await finish(client, outsider, signed)).status_code == 404
    assert (await start_upload(client, owner, {**data, "title": "another"}, "video-retry")).status_code == 409
    assert (await put(client, signed, MP4)).status_code == 204
    if postgres:
        completed = await asyncio.gather(finish(client, owner, signed), finish(client, owner, signed))
    else:
        completed = [await finish(client, owner, signed), await finish(client, owner, signed)]
    assert all(response.status_code == 200 for response in completed), [response.text for response in completed]
    detail = completed[0].json()
    aid = detail["id"]
    assert completed[1].json()["id"] == aid
    assert {(r["related_type"], r["related_id"]) for r in detail["relations"]} == {("clip", clip), ("video_task", task)}
    assert (await start_upload(client, owner, data, "video-retry")).json()["asset_id"] == aid
    assert (await put(client, signed, b"replaced" * 3)).status_code == 204
    assert (await client.get(f"/api/v1/assets/{aid}/preview", headers=outsider)).status_code == 404
    assert (await client.get(f"/api/v1/assets/{aid}/relations", headers=outsider)).status_code == 404
    preview = (await client.get(f"/api/v1/assets/{aid}/preview", headers=owner)).json()
    partial = await client.get(preview["url"], headers={"Range": "bytes=0-7"})
    assert partial.status_code == 206 and partial.content == MP4[:8]
    suffix = await client.get(preview["url"], headers={"Range": "Bytes=-4"})
    assert suffix.status_code == 206 and suffix.content == MP4[-4:]
    assert suffix.headers["content-range"] == f"bytes {len(MP4) - 4}-{len(MP4) - 1}/{len(MP4)}"
    invalid = await client.get(preview["url"], headers={"Range": f"bytes={len(MP4)}-"})
    assert invalid.status_code == 416 and invalid.headers["content-range"] == f"bytes */{len(MP4)}"
    assert invalid.headers["cache-control"] == "private, no-store"
    malformed = await client.get(preview["url"], headers={"Range": "bytes=-"})
    assert malformed.status_code == 416 and malformed.headers["cache-control"] == "private, no-store"
    resumed = await client.get(preview["url"], headers={"Range": "bytes=4-", "If-Range": '"stale"'})
    assert resumed.status_code == 200 and resumed.content == MP4
    assert "content-range" not in resumed.headers
    metadata = await client.head(preview["url"], headers={"Range": "bytes=0-7"})
    assert metadata.status_code == 200 and metadata.content == b""
    assert metadata.headers["content-length"] == str(len(MP4)) and "content-range" not in metadata.headers
    download = (await client.get(f"/api/v1/assets/{aid}/download", headers=owner)).json()
    read = await client.get(download["url"])
    assert read.content == MP4 and read.headers["content-disposition"].startswith("attachment;")
    filtered = await client.get("/api/v1/assets", headers=owner, params={"tags": "教程", "source_type": "clip", "source_id": clip})
    assert [item["id"] for item in filtered.json()["items"]] == [aid]


@pytest.mark.asyncio
async def test_asset_validation_compensation_and_management(env, monkeypatch):
    client, sessions, postgres = env
    owner, _ = await account(client, sessions, "asset-owner")
    outsider, _ = await account(client, sessions, "asset-outsider")
    mkdir = await client.post("/api/v1/folders", headers=owner, json={"name": "根目录"})
    assert mkdir.status_code == 201, mkdir.text
    folder = mkdir.json()["id"]
    child = (await client.post("/api/v1/folders", headers=owner, json={"name": "子目录", "parent_id": folder})).json()["id"]
    assert (await client.patch(f"/api/v1/folders/{folder}", headers=outsider, json={"name": "非法改名"})).status_code == 404
    assert (await client.patch(f"/api/v1/folders/{folder}", headers=owner, json={"parent_id": child})).status_code == 409
    assert (await client.delete(f"/api/v1/folders/{folder}", headers=owner)).status_code == 409
    assert (await start_upload(client, owner, png_payload(size_bytes=settings.asset_image_max_bytes + 1))).status_code == 413

    invalid = (await start_upload(client, owner, png_payload())).json()
    assert (await put(client, invalid, bytes(len(PNG)))).status_code == 204
    assert (await finish(client, owner, invalid)).status_code == 415
    assert (await put(client, invalid, PNG + b"!")).status_code == 204
    assert (await finish(client, owner, invalid)).status_code == 422
    assert (await client.delete(f"/api/v1/assets/uploads/{invalid['upload_id']}", headers=owner)).status_code == 204
    assert (await finish(client, owner, invalid)).status_code == 409

    signed = (await start_upload(client, owner, png_payload(folder_id=folder))).json()
    assert (await put(client, signed, b"")).status_code == 422
    assert (await finish(client, owner, signed)).status_code == 409
    assert (await put(client, signed, PNG)).status_code == 204
    assert (await put(client, signed, b"")).status_code == 422
    register = service.AssetService.register
    def fail_first(self, **data):
        monkeypatch.setattr(service.AssetService, "register", register)
        raise RuntimeError("simulated DB commit failure after publish")
    monkeypatch.setattr(service.AssetService, "register", fail_first)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test") as quiet:
        assert (await finish(quiet, owner, signed)).status_code == 500
    done = await finish(client, owner, signed)
    assert done.status_code == 200, done.text
    aid = done.json()["id"]
    tags = {"asset_ids": [aid], "add_tags": ["参考", "参考"]}
    assert (await client.post("/api/v1/assets/batch-tags", headers=outsider, json=tags)).status_code == 404
    assert (await client.post("/api/v1/assets/batch-tags", headers=owner, json=tags)).status_code == 204
    assert (await client.get("/api/v1/tags", headers=owner)).json() == [{"name": "参考", "count": 1}]
    assert (await client.delete(f"/api/v1/assets/{aid}", headers=owner)).status_code == 204
    assert (await client.get(f"/api/v1/assets/{aid}/preview", headers=owner)).status_code == 404
    assert (await client.get("/api/v1/assets/trash", headers=owner)).json()["total"] == 1
    assert (await client.post(f"/api/v1/assets/{aid}/restore", headers=owner)).status_code == 200

    async with sessions() as db:
        upload = await db.get(AssetUpload, UUID(invalid["upload_id"]))
        upload.cleanup_after = now() - timedelta(seconds=10)
        await db.commit()
        key = upload.object_key
    store = get_storage()
    original_delete = store.delete
    def fail_delete_once(object_key):
        monkeypatch.setattr(store, "delete", original_delete)
        raise OSError("fixture storage cleanup failure")
    monkeypatch.setattr(store, "delete", fail_delete_once)
    await service.cleanup_uploads()
    assert store.head(key) is not None
    async with sessions() as db:
        upload = await db.get(AssetUpload, UUID(invalid["upload_id"]))
        assert upload.cleanup_after > now()
        upload.cleanup_after = now() - timedelta(seconds=10)
        await db.commit()
    await service.cleanup_uploads()
    assert store.head(key) is None

    expired = (await start_upload(client, owner, png_payload())).json()
    async with sessions() as db:
        upload = await db.get(AssetUpload, UUID(expired["upload_id"]))
        upload.expires_at = now() - timedelta(seconds=10)
        await db.commit()
    result = await finish(client, owner, expired)
    assert result.status_code == 409 and "过期" in result.json()["detail"]


async def wait_status(client, auth, url, *states):
    for _ in range(100):
        response = await client.get(url, headers=auth)
        assert response.status_code == 200, response.text
        data = response.json()
        if data["status"] in states:
            return data
        await asyncio.sleep(.05)
    pytest.fail(f"Workflow state did not reach {states}: {data}")


async def advance_to_article(client, owner, payload):
    created = await client.post("/api/v1/content-workflows", headers={**owner, "Idempotency-Key": str(uuid4())}, json=payload)
    assert created.status_code == 202, created.text
    url = "/api/v1/content-workflows/" + created.json()["workflow_id"]
    await wait_status(client, owner, url, "topic_review_pending")
    topics = (await client.get(url + "/topics", headers=owner)).json()
    response = await client.post(url + "/resume/stream", headers={**owner, "Idempotency-Key": "topics-1"}, json={
        "stage": "topic_review", "action": "approve",
        "data": {"topic_round": topics["topic_round"], "selected_topic_id": topics["topic_candidates"][0]["id"]},
    })
    assert response.status_code == 200 and '"llm_token"' in response.text and '"done"' in response.text, response.text
    await wait_status(client, owner, url, "article_review_pending")
    return url, (await client.get(url + "/article", headers=owner)).json()


async def start_visual_plan(client, owner, url, article, count):
    approval = {"stage": "article_review", "action": "approve", "data": {"article_version": article["article_version"]}}
    assert (await client.post(url + "/resume", headers={**owner, "Idempotency-Key": "approve"}, json=approval)).status_code == 202
    await wait_status(client, owner, url, "completed")
    response = await client.post(url + "/image-plans", headers={**owner, "Idempotency-Key": "extract"},
                                 json={"article_id": article["article_id"], "image_count": count})
    assert response.status_code == 202, response.text
    return url.rsplit("/", 1)[0] + "/" + response.json()["node_id"].split(":")[1]


async def planned_images(client, owner, url):
    await wait_status(client, owner, url, "visual_review_pending")
    return (await client.get(url + "/outputs", headers=owner)).json()["image_generation_items"]


async def render_visual_plan(client, owner, url, item):
    response = await client.post(url + "/generate-image", headers={**owner, "Idempotency-Key": "render-" + item["id"]},
                                 json={"image_item_id": item["id"]})
    assert response.status_code == 202, response.text


@pytest.mark.asyncio
@pytest.mark.parametrize("keep_checkpoint", [True, False])
async def test_retry_visual_extraction_reuses_approved_article(env, monkeypatch, keep_checkpoint):
    client, sessions, postgres = env
    owner, _ = await account(client, sessions, "visual-owner")
    stranger, _ = await account(client, sessions, "visual-stranger")
    url, article = await advance_to_article(client, owner, {"topic_direction": "独立选题", "image_count": 2})
    original_extract = runtime.MockContentProvider.extract_visuals
    attempted = []
    retry_started, continue_retry = asyncio.Event(), asyncio.Event()

    async def extract(self, body, count):
        attempted.append((body, count))
        if len(attempted) == 1:
            raise APITimeoutError(request=httpx.Request("POST", "http://fixture/chat/completions"))
        retry_started.set()
        await continue_retry.wait()
        return await original_extract(self, body, count)

    monkeypatch.setattr(runtime.MockContentProvider, "extract_visuals", extract)
    article_url = url
    url = await start_visual_plan(client, owner, article_url, article, 2)
    run_id = UUID(url.rsplit("/", 1)[-1])
    failure = await wait_status(client, owner, url, "failed")
    assert failure["failed_node"] == "extract_visuals" and "超时" in failure["error"]
    assert (await client.get(url + "/outputs", headers=owner)).json()["image_generation_items"] == []

    # A previously failed run has the legacy message and can resume from the saved article alone.
    async with sessions() as db:
        run = await db.get(ContentRun, run_id)
        run.state = {**run.state, "error": "extract_visuals 未能生成有效结果"}
        await db.commit()
    if not keep_checkpoint and not postgres:
        await runtime.memory_checkpointer.adelete_thread(str(run_id))

    retry = url + "/retry-visuals"
    headers = {**owner, "Idempotency-Key": "visual-retry"}
    assert (await client.post(retry, headers={**stranger, "Idempotency-Key": "visual-retry"})).status_code == 404
    try:
        response = await client.post(retry, headers=headers)
        assert response.status_code == 202 and response.json()["status"] == "extracting_visuals"
        await asyncio.wait_for(retry_started.wait(), timeout=4)
        assert (await client.post(retry, headers=headers)).status_code == 202
        assert (await client.post(retry, headers={**owner, "Idempotency-Key": "duplicate-click"})).status_code == 409
    finally:
        continue_retry.set()

    await wait_status(client, owner, url, "visual_review_pending")
    assert (await client.post(retry, headers=headers)).json()["status"] == "visual_review_pending"
    assert (await client.get(article_url + "/article", headers=owner)).json() == article
    assert len((await client.get(article_url + "/history", headers=owner)).json()) == 2
    images = (await client.get(url + "/outputs", headers=owner)).json()["image_generation_items"]
    assert len(images) == 2 and all(image["status"] == "planned" and not image.get("asset_id") for image in images)
    assert attempted == [(article["content"], 2)] * 2


@pytest.mark.asyncio
async def test_retry_ark_download_reuses_link_without_another_generation(env, monkeypatch):
    client, sessions, _ = env
    owner, _ = await account(client, sessions, "download-owner")
    url, article = await advance_to_article(client, owner, {"topic_direction": "离线下载验证", "image_count": 1})
    calls = []

    def reply(request):
        calls.append(request.method)
        if request.method == "POST":
            return httpx.Response(200, json={
                "data": [{"url": "https://ark-acg-cn-beijing.tos-cn-beijing.volces.com/fixture.png"}],
            })
        if calls.count("GET") == 1:
            raise httpx.ReadTimeout("fixture timeout", request=request)
        return httpx.Response(200, content=PNG)

    @asynccontextmanager
    async def fake_image_provider():
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as http:
            yield ImageService(
                http, "fixture", "fixture", "https://api.test/v3", ark_download_limit=1024,
            )

    monkeypatch.setattr(runtime, "open_content_image", fake_image_provider)
    url = await start_visual_plan(client, owner, url, article, 1)
    (plan,) = await planned_images(client, owner, url)
    await render_visual_plan(client, owner, url, plan)
    await wait_status(client, owner, url, "failed")
    item = (await client.get(url + "/outputs", headers=owner)).json()["image_generation_items"][0]
    assert item["error_stage"] == "download"
    link = asset_output.spool_path(UUID(item["id"])).with_suffix(".ark-url")
    assert link.is_file()

    response = await client.post(url + "/retry", headers={**owner, "Idempotency-Key": "download-retry"},
                                 json={"image_item_ids": [item["id"]]})
    assert response.status_code == 202
    await wait_status(client, owner, url, "completed")
    assert calls == ["POST", "GET", "GET"]
    assert not link.exists()


@pytest.mark.asyncio
async def test_content_reference_partial_archive_retry_and_cancellation(env, monkeypatch):
    client, sessions, _ = env
    owner, pk = await account(client, sessions, "content-owner")
    stranger, _ = await account(client, sessions, "content-stranger")
    task, clip = await clip_for(sessions, pk)
    signed = (await start_upload(client, owner, png_payload(title="品牌示意图"))).json()
    await put(client, signed, PNG)
    ref = (await finish(client, owner, signed)).json()["id"]
    inputs = {"topic_direction": "写作示例", "image_count": 2, "reference_asset_ids": [ref]}
    denied = await client.post("/api/v1/content-workflows", headers={**stranger, "Idempotency-Key": "denied"}, json=inputs)
    assert denied.status_code == 404
    assert "品牌示意图" in (await advance_to_article(client, owner, inputs))[1]["content"]
    url, article = await advance_to_article(client, owner, {**inputs, "video_task_id": task, "clip_ids": [clip]})
    assert "示例片段" in article["content"] and "品牌示意图" in article["content"]
    storage = get_storage()
    original_put = storage.put
    generated = runtime.MockContentProvider.generate
    failing = True
    calls = []

    async def count_image(self, point):
        calls.append(point)
        return await generated(self, point)

    def fail_upload_once(*args):
        nonlocal failing
        if failing:
            failing = False
            raise RuntimeError("fixture storage failure")
        return original_put(*args)
    monkeypatch.setattr(runtime.MockContentProvider, "generate", count_image)
    monkeypatch.setattr(storage, "put", fail_upload_once)
    image_url = await start_visual_plan(client, owner, url, article, 2)
    first, second = await planned_images(client, owner, image_url)
    assert not calls
    await render_visual_plan(client, owner, image_url, first)
    await wait_status(client, owner, image_url, "visual_review_pending")
    await render_visual_plan(client, owner, image_url, second)
    await wait_status(client, owner, image_url, "partial_failed")
    images = (await client.get(image_url + "/outputs", headers=owner)).json()["image_generation_items"]
    failed = next(item for item in images if item["status"] == "failed")
    initial = next(item["asset_id"] for item in images if item["status"] == "completed")
    assert failed["error_stage"] == "storage"
    assert (await client.post(image_url + "/retry", headers={**owner, "Idempotency-Key": "retry-1"},
                              json={"image_item_ids": [failed["id"]]})).status_code == 202
    await wait_status(client, owner, image_url, "completed")
    ids = [item["asset_id"] for item in (await client.get(image_url + "/outputs", headers=owner)).json()["image_generation_items"]]
    assert initial in ids and len(set(ids)) == 2 and len(calls) == 2
    detail = (await client.get("/api/v1/assets/" + ids[0], headers=owner)).json()
    assert {relation["related_type"] for relation in detail["relations"]} == {"content_workflow", "content_article", "image_item"}

    run, draft = await advance_to_article(client, owner, {"topic_direction": "独立选题", "image_count": 1})
    assert "独立选题" in draft["content"] and "品牌示意图" not in draft["content"]
    reached, continue_generation = asyncio.Event(), asyncio.Event()
    async def delayed(self, point):
        reached.set()
        await continue_generation.wait()
        return await generated(self, point)
    monkeypatch.setattr(runtime.MockContentProvider, "generate", delayed)
    image_url = await start_visual_plan(client, owner, run, draft, 1)
    (item,) = await planned_images(client, owner, image_url)
    await render_visual_plan(client, owner, image_url, item)
    await asyncio.wait_for(reached.wait(), timeout=4)
    assert (await client.delete(image_url, headers=owner)).json()["status"] == "cancelled"
    continue_generation.set()
    async with asyncio.timeout(4):
        while True:
            async with sessions() as db:
                job_state = await db.scalar(select(WorkerJob.state).where(
                    WorkerJob.target_id == UUID(image_url.rsplit("/", 1)[-1]),
                    WorkerJob.operation == "render_images",
                ))
            if job_state == "cancelled":
                break
            await asyncio.sleep(0.01)
    items = (await client.get(image_url + "/outputs", headers=owner)).json()["image_generation_items"]
    assert len(items) == 1 and items[0]["status"] == "cancelled" and "asset_id" not in items[0]
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(Asset)) == 3
