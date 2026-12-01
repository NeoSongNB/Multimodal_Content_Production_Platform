"""Build selectable Clip Plans for the parts of the original video outside AI candidates."""

from math import isfinite

from app.models.database import Clip, Task
from app.models.schemas import ClipResponse

# The browser passes millisecond-precision start and duration to FFmpeg.
MIN_DURATION = 0.001


def is_cuttable_clip(clip: Clip | ClipResponse) -> bool:
    # Supplemental summaries come from the transcript and cannot be edited.
    return not clip.is_supplemental or bool(clip.summary.strip())


def supplemental_ranges(task: Task, candidates: list[Clip]) -> list[tuple[float, float, str]]:
    offset = task.video_start_offset or 0.0
    start = offset if offset > 1 else 0.0
    transcript = task.transcript_json or []
    duration = task.video_duration
    if duration is not None and isfinite(duration) and duration > 0:
        end = start + duration
    else:
        # Older tasks may only have known boundaries from their clips and transcript.
        known_ends = [clip.end_time for clip in candidates] + [line["end"] for line in transcript]
        end = max((time for time in known_ends if isfinite(time)), default=start)

    covered = sorted(
        (max(start, clip.start_time), min(end, clip.end_time))
        for clip in candidates
        if isfinite(clip.start_time) and isfinite(clip.end_time)
    )
    gaps = []
    cursor = start
    for left, right in covered:
        if left >= right or right <= cursor:
            continue
        if left - cursor >= MIN_DURATION:
            gaps.append((cursor, left))
        cursor = right
    if end - cursor >= MIN_DURATION:
        gaps.append((cursor, end))

    return [
        (
            left,
            right,
            " ".join(
                line["text"].strip() for line in transcript
                if line["start"] < right and left < line["end"] and line["text"].strip()
            )[:180],
        )
        for left, right in gaps
    ]


def supplemental_clips(task: Task, candidates: list[Clip]) -> list[Clip]:
    transcribed = [(left, right, text) for left, right, text in supplemental_ranges(task, candidates) if text]
    last_index = max((clip.clip_index for clip in candidates), default=0)
    return [
        Clip(
            task_id=task.id,
            clip_index=last_index + position,
            title=f"候选外片段 {position}",
            summary=text,
            clip_type="候选外片段",
            start_time=left,
            end_time=right,
            duration=right - left,
            virality_score=0,
            is_supplemental=True,
            is_selected=False,
        )
        for position, (left, right, text) in enumerate(transcribed, start=1)
    ]
