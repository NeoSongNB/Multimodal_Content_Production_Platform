from uuid import UUID, uuid4

import pytest
from test_asset_integration import account
from test_asset_integration import env as asset_test_env

from app.assets.models import Asset
from app.assets.service import AssetService

env = asset_test_env


@pytest.mark.asyncio
async def test_move_selected_assets_is_atomic_and_keeps_the_folder_tree(env):
    client, sessions, _ = env
    owner_headers, owner = await account(client, sessions, "move-owner")
    other_headers, other = await account(client, sessions, "move-other")

    async def folder(headers, name, parent_id=None):
        response = await client.post("/api/v1/folders", headers=headers, json={"name": name, "parent_id": parent_id})
        assert response.status_code == 201
        return response.json()["id"]

    source = await folder(owner_headers, "来源")
    destination = await folder(owner_headers, "目标", source)
    foreign_folder = await folder(other_headers, "其他账号")
    async with sessions() as db:
        assets = AssetService(db, owner)
        video = assets.register(key="sample.mp4", filename="片段.mp4", mime="video/mp4", size=4,
                                 category="video_clip", title="视频", sources=[], folder_id=UUID(source))
        image = assets.register(key="sample.jpg", filename="配图.jpg", mime="image/jpeg", size=5,
                                 category="upload", title="图片", sources=[], folder_id=UUID(source))
        foreign = AssetService(db, other).register(key="other.jpg", filename="other.jpg", mime="image/jpeg", size=1,
                                                  category="upload", title="其他账号", sources=[], folder_id=UUID(foreign_folder))
        await db.commit()

    async def move(ids, target, headers=owner_headers):
        return await client.post("/api/v1/assets/batch-move", headers=headers,
                                 json={"asset_ids": list(map(str, ids)), "folder_id": target})

    async def members(folder_id):
        params = {"folder_id": folder_id} if folder_id else {"root_only": True}
        result = (await client.get("/api/v1/assets", headers=owner_headers, params=params)).json()
        return {item["id"] for item in result["items"]}

    assert (await move([video.id, foreign.id], destination)).status_code == 404
    assert (await move([video.id, image.id], foreign_folder)).status_code == 404
    assert (await move([video.id, uuid4()], destination)).status_code == 404
    assert (await move([video.id], destination, other_headers)).status_code == 404
    assert await members(source) == {str(video.id), str(image.id)}
    assert await members(destination) == set()

    assert (await move([video.id, image.id, video.id], destination)).status_code == 204
    assert await members(source) == set()
    assert await members(destination) == {str(video.id), str(image.id)}
    assert (await move([video.id], None)).status_code == 204
    assert await members(None) == {str(video.id)}
    assert await members(destination) == {str(image.id)}

    async with sessions() as db:
        assert (await db.get(Asset, video.id)).object_key == "sample.mp4"
    tree = (await client.get("/api/v1/folders", headers=owner_headers)).json()
    assert {item["id"]: item["parent_id"] for item in tree} == {source: None, destination: source}
