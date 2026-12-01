from uuid import uuid4

import pytest

from app.models.database import Clip, Task
from app.services.supplemental_clips import supplemental_clips

from test_asset_integration import account, env


def bounds(clips):
    return [(clip.start_time, clip.end_time) for clip in clips]


def test_supplemental_clips_keep_transcribed_gaps_without_changing_candidates():
    task = Task(id=uuid4(), video_duration=20, video_start_offset=100, transcript_json=[
        {"start": 100, "end": 102, "text": "开头"},
        {"start": 115, "end": 116, "text": "候选之间"},
        {"start": 119, "end": 120, "text": "  \t "},
    ])
    candidates = [
        Clip(clip_index=9, start_time=117, end_time=119, is_selected=True),
        Clip(clip_index=4, start_time=103, end_time=110, is_selected=True),
        Clip(clip_index=7, start_time=108, end_time=114, is_selected=False),
    ]

    extras = supplemental_clips(task, candidates)

    assert bounds(extras) == [(100, 103), (114, 117)]
    assert [clip.clip_index for clip in extras] == [10, 11]
    assert [clip.summary for clip in extras] == ["开头", "候选之间"]
    assert all(clip.is_supplemental and not clip.is_selected and clip.task_id == task.id for clip in extras)
    assert [clip.is_selected for clip in candidates] == [True, True, False]


def test_empty_candidates_keep_full_video_and_short_pts_offsets_keep_zero_start():
    task = Task(id=uuid4(), video_duration=12, video_start_offset=0.4, transcript_json=[
        {"start": 5, "end": 5.4, "text": "有转录"},
    ])

    assert bounds(supplemental_clips(task, [])) == [(0, 12)]
    assert supplemental_clips(task, [Clip(clip_index=1, start_time=-1, end_time=13)]) == []


def test_legacy_task_uses_latest_known_time_if_duration_is_missing():
    task = Task(id=uuid4(), video_start_offset=0, transcript_json=[
        {"start": 8, "end": 11, "text": "结尾"},
    ])
    candidate = Clip(clip_index=1, start_time=0, end_time=7)

    assert bounds(supplemental_clips(task, [candidate])) == [(7, 11)]


@pytest.mark.asyncio
async def test_task_hides_legacy_empty_supplements_and_rejects_selecting_them(env):
    client, sessions, _ = env
    headers, owner = await account(client, sessions, "supplemental-owner")
    task_id, candidate_id, spoken_id, empty_id = (uuid4() for _ in range(4))
    async with sessions() as db:
        task = Task(id=task_id, owner_id=owner, status="completed", video_filename="demo.mp4",
                    source_path="", video_duration=8, transcript_json=[{"start": 0, "end": 1, "text": "开头"}])
        db.add_all([
            task,
            Clip(id=candidate_id, task_id=task_id, clip_index=1, title="推荐片段", summary="",
                 clip_type="推荐", start_time=2, end_time=6, duration=4, virality_score=80),
            Clip(id=spoken_id, task_id=task_id, clip_index=2, title="有文字片段", summary="开头",
                 clip_type="候选外片段", start_time=0, end_time=2, duration=2, virality_score=0, is_supplemental=True),
            Clip(id=empty_id, task_id=task_id, clip_index=3, title="空白片段", summary="  ",
                 clip_type="候选外片段", start_time=6, end_time=8, duration=2, virality_score=0,
                 is_supplemental=True, is_selected=True),
        ])
        await db.commit()

    url = f"/api/v1/video-tasks/{task_id}"
    visible = [str(candidate_id), str(spoken_id)]
    detail = (await client.get(url, headers=headers)).json()
    assert detail["skipped_supplemental_count"] == 1
    assert [clip["id"] for clip in detail["clips"]] == visible
    assert [clip["id"] for clip in (await client.get(url + "/clips", headers=headers)).json()] == visible
    extras = await client.post(url + "/clips/supplemental", headers=headers)
    assert [clip["id"] for clip in extras.json()] == [str(spoken_id)]
    selection = await client.patch(url + "/clips/selection", headers=headers, json={
        "clip_ids": [str(candidate_id), str(empty_id)], "selected": True,
    })
    assert selection.status_code == 409
    individual = await client.patch(f"/api/v1/clips/{empty_id}", headers=headers, json={"is_selected": True})
    assert individual.status_code == 409
    detail = (await client.get(url, headers=headers)).json()
    assert not any(clip["is_selected"] for clip in detail["clips"])
