from uuid import uuid4

from app.models.database import Clip, Task
from app.services.supplemental_clips import supplemental_clips


def bounds(clips):
    return [(clip.start_time, clip.end_time) for clip in clips]


def test_supplemental_clips_fill_start_gaps_and_end_without_changing_candidates():
    task = Task(id=uuid4(), video_duration=20, video_start_offset=100, transcript_json=[
        {"start": 100, "end": 102, "text": "开头"},
        {"start": 115, "end": 116, "text": "候选之间"},
    ])
    candidates = [
        Clip(clip_index=9, start_time=117, end_time=119, is_selected=True),
        Clip(clip_index=4, start_time=103, end_time=110, is_selected=True),
        Clip(clip_index=7, start_time=108, end_time=114, is_selected=False),
    ]

    extras = supplemental_clips(task, candidates)

    assert bounds(extras) == [(100, 103), (114, 117), (119, 120)]
    assert [clip.clip_index for clip in extras] == [10, 11, 12]
    assert [clip.summary for clip in extras] == ["开头", "候选之间", ""]
    assert all(clip.is_supplemental and not clip.is_selected and clip.task_id == task.id for clip in extras)
    assert [clip.is_selected for clip in candidates] == [True, True, False]


def test_empty_candidates_keep_full_video_and_short_pts_offsets_keep_zero_start():
    task = Task(id=uuid4(), video_duration=12, video_start_offset=0.4)

    assert bounds(supplemental_clips(task, [])) == [(0, 12)]
    assert supplemental_clips(task, [Clip(clip_index=1, start_time=-1, end_time=13)]) == []


def test_legacy_task_uses_latest_known_time_if_duration_is_missing():
    task = Task(id=uuid4(), video_start_offset=0, transcript_json=[
        {"start": 8, "end": 11, "text": "结尾"},
    ])
    candidate = Clip(clip_index=1, start_time=0, end_time=7)

    assert bounds(supplemental_clips(task, [candidate])) == [(7, 11)]
