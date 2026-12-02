import asyncio
from datetime import datetime
from uuid import uuid4

import pytest
from test_asset_integration import MP4, PNG, account, finish, put, start_upload
from test_asset_integration import env as asset_test_env

from app.content.asset_output import ImageOutput
from app.content.models import ContentArticle, ContentRun, GeneratedImage
from app.models.database import AudioUpload, Clip, Task

env = asset_test_env


@pytest.mark.asyncio
async def test_video_saves_share_original_source_folder_and_separate_same_name_tasks(env):
    client, sessions, postgres = env
    headers, owner = await account(client, sessions, "folder-video")
    created = datetime(2026, 11, 30, 16, 5, 59)
    audio_id = uuid4()
    task_ids = [uuid4(), uuid4()]
    clip_ids = [uuid4() for _ in range(4)]
    async with sessions() as db:
        db.add(AudioUpload(id=audio_id, owner_id=owner, filename="原始视频.mp3", mime_type="audio/mpeg",
                           size_bytes=1, storage_path="", created_at=created, expires_at=created))
        await db.flush()
        db.add_all([
            Task(id=task_ids[0], owner_id=owner, audio_upload_id=audio_id, status="completed",
                 video_filename="改过的任务名.mp4", source_path="", created_at=created),
            Task(id=task_ids[1], owner_id=owner, status="completed",
                 video_filename="原始视频.mp4", source_path="", created_at=created),
        ])
        await db.flush()
        for task_id, clips in zip(task_ids, (clip_ids[:3], clip_ids[3:])):
            db.add_all(
                Clip(id=clip, task_id=task_id, clip_index=index, title="片段", summary="测试",
                     clip_type="summary", start_time=0, end_time=1, duration=1, virality_score=80)
                for index, clip in enumerate(clips)
            )
        await db.commit()

    async def prepare(clip_id):
        response = await start_upload(client, headers, {
            "filename": "片段.mp4", "mime_type": "video/mp4", "size_bytes": len(MP4),
            "media_type": "video", "category": "video_clip", "source_clip_id": str(clip_id),
        })
        assert response.status_code == 200, response.text
        signed = response.json()
        assert (await put(client, signed, MP4)).status_code == 204
        return signed

    first, second = [await prepare(clip) for clip in clip_ids[:2]]
    assert (await client.get("/api/v1/folders", headers=headers)).json() == []
    if postgres:
        results = await asyncio.gather(*(finish(client, headers, signed) for signed in (first, second)))
    else:
        results = [await finish(client, headers, signed) for signed in (first, second)]
    assert all(result.status_code == 200 for result in results), [result.text for result in results]
    folder = results[0].json()["folder_id"]
    assert results[1].json()["folder_id"] == folder
    other = await finish(client, headers, await prepare(clip_ids[3]))
    assert other.status_code == 200, other.text
    other_folder = other.json()["folder_id"]
    assert other_folder != folder
    folders = (await client.get("/api/v1/folders", headers=headers)).json()
    assert {item["id"]: item["name"] for item in folders} == {
        folder: "原始视频剪裁",
        other_folder: "原始视频剪裁（2）",
    }
    renamed = await client.patch(f"/api/v1/folders/{folder}", headers=headers, json={"name": "我改过的归档名"})
    assert renamed.status_code == 200
    later = await finish(client, headers, await prepare(clip_ids[2]))
    assert later.status_code == 200 and later.json()["folder_id"] == folder
    results = await client.get("/api/v1/assets", headers=headers, params={"folder_id": folder})
    assert results.json()["total"] == 3
    references = await client.get("/api/v1/assets", headers=headers, params={
        "folder_id": folder, "include_clip_source": True,
    })
    assert {item["source_clip_id"] for item in references.json()["items"]} == set(map(str, clip_ids[:3]))


@pytest.mark.asyncio
async def test_article_cover_and_illustration_share_selected_topic_folder(env):
    client, sessions, postgres = env
    headers, owner = await account(client, sessions, "folder-article")
    workflow_id, execution_id, article_id = uuid4(), uuid4(), uuid4()
    topic = "已选选题" * 30
    async with sessions() as db:
        db.add(ContentRun(id=workflow_id, owner_id=owner, request={"topic_direction": "初始方向"},
                          state={"selected_topic": topic}, status="generating_images",
                          execution_id=execution_id, create_key="folder-article", create_fingerprint="fixture",
                          created_at=datetime(2026, 12, 1, 1, 2, 3)))
        await db.flush()
        db.add(ContentArticle(id=article_id, workflow_id=workflow_id, version=1, body="文章正文"))
        await db.flush()
        db.add_all(GeneratedImage(id=uuid4(), workflow_id=workflow_id, article_id=article_id,
                                  execution_id=execution_id, image_index=index, visual_point="配图")
                   for index in range(2))
        await db.commit()

    output = ImageOutput(workflow_id, execution_id)
    if postgres:
        assets = await asyncio.gather(*(output.store_image(str(workflow_id), index, PNG) for index in range(2)))
    else:
        assets = [await output.store_image(str(workflow_id), index, PNG) for index in range(2)]
    assert await output.store_image(str(workflow_id), 0, PNG) == assets[0]
    folders = (await client.get("/api/v1/folders", headers=headers)).json()
    assert len(folders) == 1
    assert folders[0]["name"] == topic[:100]
    results = await client.get("/api/v1/assets", headers=headers, params={"folder_id": folders[0]["id"]})
    assert {(item["id"], item["category"]) for item in results.json()["items"]} == {
        (assets[0], "cover"), (assets[1], "illustration"),
    }

@pytest.mark.asyncio
async def test_reference_folder_listing_includes_owned_descendants(env):
    client, sessions, _ = env
    headers, _ = await account(client, sessions, "reference-folders")
    other, _ = await account(client, sessions, "reference-folders-other")

    async def create_folder(name, parent_id=None):
        result = await client.post("/api/v1/folders", headers=headers, json={"name": name, "parent_id": parent_id})
        assert result.status_code == 201
        return result.json()["id"]

    parent = await create_folder("课程")
    child = await create_folder("例图", parent)
    outside = await create_folder("其他")
    files = {}
    for folder_id, title in [(parent, "封面"), (child, "细节"), (outside, "无关")]:
        prepared = await start_upload(client, headers, {
            "filename": title + ".png", "mime_type": "image/png", "size_bytes": len(PNG),
            "media_type": "image", "title": title, "folder_id": folder_id,
        })
        assert prepared.status_code == 200
        signed = prepared.json()
        assert (await put(client, signed, PNG)).status_code == 204
        asset = await finish(client, headers, signed)
        assert asset.status_code == 200
        files[title] = asset.json()["id"]

    direct = await client.get("/api/v1/assets", headers=headers, params={"folder_id": parent})
    assert [item["id"] for item in direct.json()["items"]] == [files["封面"]]
    filters = {"folder_id": parent, "include_subfolders": True, "include_clip_source": True}
    recursive = await client.get("/api/v1/assets", headers=headers, params=filters)
    assert {item["id"] for item in recursive.json()["items"]} == {files["封面"], files["细节"]}
    filtered = await client.get("/api/v1/assets", headers=headers, params={**filters, "keyword": "细节"})
    assert [item["id"] for item in filtered.json()["items"]] == [files["细节"]]
    denied = await client.get("/api/v1/assets", headers=other, params=filters)
    assert denied.status_code == 404
