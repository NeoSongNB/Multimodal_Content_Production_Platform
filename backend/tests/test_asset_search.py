from uuid import uuid4

import pytest
from sqlalchemy import select
from test_asset_integration import account
from test_asset_integration import env as asset_test_env

from app.assets.models import AssetSearchRecord
from app.assets.search import index_batch
from app.assets.service import AssetService
from app.content.models import ContentArticle, ContentRun, GeneratedImage
from app.models.database import Clip, Task

env = asset_test_env


@pytest.mark.asyncio
async def test_media_search_indexes_owned_workflow_text_without_fetching_files(env):
    client, sessions, _ = env
    owner_headers, owner = await account(client, sessions, "search-owner")
    other_headers, _ = await account(client, sessions, "search-other")
    task_id, clip_id, run_id, article_id = (uuid4() for _ in range(4))
    async with sessions() as db:
        db.add(Task(id=task_id, owner_id=owner, video_filename="source.mp4", source_path="", status="completed",
                    transcript_json=[{"start": 1, "end": 2, "text": "片段外文字"},
                                     {"start": 2.5, "end": 3.5, "text": "修理灯塔"}]))
        db.add(ContentRun(id=run_id, owner_id=owner, create_key="search", create_fingerprint="search",
                          request={"topic_direction": "方向"}, status="completed"))
        await db.flush()
        db.add(Clip(id=clip_id, task_id=task_id, clip_index=0, title="旧港", summary="片段摘要",
                    clip_type="summary", start_time=2, end_time=4, duration=2, virality_score=50, tags=["旧渔村"]))
        db.add(ContentArticle(id=article_id, workflow_id=run_id, version=1, body="有文字"))
        await db.flush()
        service = AssetService(db, owner)
        video = service.register(key="fixture.mp4", filename="fixture.mp4", mime="video/mp4", size=1,
                                 category="video_clip", title="测试视频", sources=[("clip", clip_id, "derived_from")])
        image = service.register(key="fixture.jpg", filename="fixture.jpg", mime="image/jpeg", size=1,
                                 category="illustration", title="测试图片", sources=[])
        await db.flush()
        db.add(GeneratedImage(workflow_id=run_id, article_id=article_id, image_index=0,
                              visual_point="橙色雨伞", asset_id=image.id))
        await db.commit()

    async def find(headers, word):
        response = await client.get("/api/v1/assets", headers=headers, params={"keyword": word})
        assert response.status_code == 200, response.text
        return [item["id"] for item in response.json()["items"]]

    assert await find(owner_headers, "修理灯塔") == []
    await index_batch(sessions)
    assert await find(owner_headers, "修理灯塔") == [str(video.id)]
    assert await find(owner_headers, "旧渔村") == [str(video.id)]
    assert await find(owner_headers, "橙色雨伞") == [str(image.id)]
    assert await find(owner_headers, "片段外文字") == []
    assert await find(other_headers, "修理灯塔") == []
    assert (await client.delete(f"/api/v1/assets/{video.id}", headers=owner_headers)).status_code == 204
    assert await find(owner_headers, "修理灯塔") == []
    async with sessions() as db:
        assert set(await db.scalars(select(AssetSearchRecord.status))) == {"indexed"}


@pytest.mark.asyncio
async def test_article_search_uses_latest_saved_body_and_keeps_owner_isolation(env):
    client, sessions, _ = env
    owner_headers, owner = await account(client, sessions, "article-owner")
    other_headers, other = await account(client, sessions, "article-other")
    async with sessions() as db:
        first = ContentRun(id=uuid4(), owner_id=owner, create_key="own", create_fingerprint="test",
                           request={"topic_direction": "方向"}, state={"selected_topic": "港口故事"})
        second = ContentRun(id=uuid4(), owner_id=other, create_key="other", create_fingerprint="test",
                            request={"topic_direction": "私有选题"})
        db.add_all((first, second))
        await db.flush()
        db.add_all((
            ContentArticle(workflow_id=first.id, version=1, body="已替换的版本"),
            ContentArticle(workflow_id=first.id, version=2, body="最新正文说到渔船"),
            ContentArticle(workflow_id=second.id, version=1, body="另一位用户的渔船"),
        ))
        await db.commit()

    async def find(headers, word):
        response = await client.get("/api/v1/asset-articles", headers=headers, params={"keyword": word})
        assert response.status_code == 200, response.text
        return response.json()

    assert await find(owner_headers, "港口故事") == [
        {"workflow_id": str(first.id), "title": "港口故事", "version": 2, "excerpt": "最新正文说到渔船"},
    ]
    assert [item["workflow_id"] for item in await find(owner_headers, "渔船")] == [str(first.id)]
    assert [item["workflow_id"] for item in await find(other_headers, "渔船")] == [str(second.id)]
    assert await find(owner_headers, "已替换的版本") == []
