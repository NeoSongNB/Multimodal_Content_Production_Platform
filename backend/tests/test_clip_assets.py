import pytest

from test_asset_integration import MP4, account, clip_for, env, finish, put, start_upload


@pytest.mark.asyncio
async def test_clip_assets_restore_latest_active_archive_by_task_and_owner(env):
    client, sessions, _ = env
    owner, owner_id = await account(client, sessions, "clip-archive-owner")
    outsider, _ = await account(client, sessions, "clip-archive-outsider")
    task_id, clip_id = await clip_for(sessions, owner_id)
    other_task_id, _ = await clip_for(sessions, owner_id)
    url = f"/api/v1/video-tasks/{task_id}/clip-assets"
    assert (await client.get(url, headers=outsider)).status_code == 404
    assert (await client.get(url, headers=owner)).json() == {}

    assets = []
    for name in ("初次裁切.mp4", "重新裁切.mp4"):
        payload = {"filename": name, "mime_type": "video/mp4", "size_bytes": len(MP4),
                   "media_type": "video", "category": "video_clip", "source_clip_id": clip_id}
        signed = (await start_upload(client, owner, payload)).json()
        assert (await put(client, signed, MP4)).status_code == 204
        response = await finish(client, owner, signed)
        assert response.status_code == 200, response.text
        assets.append(response.json()["id"])

    assert (await client.get(url, headers=owner)).json() == {clip_id: assets[-1]}
    other_url = f"/api/v1/video-tasks/{other_task_id}/clip-assets"
    assert (await client.get(other_url, headers=owner)).json() == {}
    assert (await client.delete(f"/api/v1/assets/{assets[-1]}", headers=owner)).status_code == 204
    assert (await client.get(url, headers=owner)).json() == {clip_id: assets[0]}
