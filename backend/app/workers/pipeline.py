"""Produce Clip Plans from an owned audio upload."""

import logging
from pathlib import Path
from uuid import UUID

from sqlalchemy import delete, select

from app.db import async_session
from app.models.database import AudioUpload, Clip, Task, TaskStatus
from app.services.analyzer import ClipAnalysisError, ClipAnalyzer
from app.services.supplemental_clips import supplemental_clips
from app.services.task_progress import update_task_progress
from app.services.transcriber import TranscriptionError, get_transcriber
from app.workers.jobs import retryable_storage_error
from app.workers.multimodal import run_multimodal_pipeline

logger = logging.getLogger(__name__)


async def run_video_pipeline(task_id: str, *, recovered=False):
    task_uuid = UUID(task_id)
    visible_task = select(Task).where(Task.id == task_uuid, Task.deleted_at.is_(None))
    async with async_session() as db:
        task = await db.scalar(visible_task)
        if task is None:
            return
        video_input_id = task.video_input_id
    if video_input_id:
        await run_multimodal_pipeline(task_uuid, recovered=recovered)
        return

    async with async_session() as db:
        task = await db.scalar(visible_task)
        if task is None:
            return
        attempt = task.attempt_count
        visible_task = visible_task.where(Task.attempt_count == attempt)
        failure = "语音转录失败，请检查音频与 ASR 配置"
        try:
            transcript = task.transcript_json
            if not transcript:
                upload = await db.get(AudioUpload, task.audio_upload_id) if task.audio_upload_id else None
                if upload is None or not Path(upload.storage_path).is_file():
                    failure = "音频文件不可用，请重新上传"
                    raise ValueError(failure)
                audio_path = upload.storage_path
                await update_task_progress(db, task, 15, "正在准备转录音频", TaskStatus.transcribing.value)

                async def report_transcription(message: str) -> None:
                    if message != task.progress_message:
                        await update_task_progress(db, task, task.progress, message)

                transcript = await get_transcriber().transcribe(
                    audio_path, audio_duration=task.video_duration, on_progress=report_transcription,
                )
                if not transcript:
                    failure = "未识别到语音内容"
                    raise ValueError(failure)

                start_offset = task.video_start_offset or 0.0
                if start_offset > 1:
                    for segment in transcript:
                        segment["start"] += start_offset
                        segment["end"] += start_offset
                transcript = [
                    segment for segment in transcript
                    if segment["end"] > segment["start"] and (
                        task.video_duration is None or segment["start"] < task.video_duration + max(0, start_offset)
                    )
                ]
                if not transcript:
                    failure = "未识别到有效时间范围内的语音"
                    raise ValueError(failure)
                if task.video_duration is not None:
                    for segment in transcript:
                        segment["end"] = min(segment["end"], task.video_duration + max(0, start_offset))

                task.transcript_json = transcript
            await update_task_progress(db, task, 60, "正在分析候选片段", TaskStatus.analyzing.value)
            failure = "片段分析失败，请检查模型配置或重试"
            plans = await ClipAnalyzer().analyze(transcript)
            failure = "保存片段结果失败，请重试"
            await update_task_progress(db, task, 95, "正在保存片段", TaskStatus.saving_results.value)
            task = await db.scalar(visible_task.with_for_update().execution_options(populate_existing=True))
            if task is None:
                return
            await db.execute(delete(Clip).where(Clip.task_id == task_uuid))
            candidates = [
                Clip(
                    task_id=task_uuid, clip_index=plan["clip_id"],
                    title=plan.get("title", f"切片 {index + 1}"),
                    summary=plan.get("summary", ""), clip_type=plan.get("type", "未分类"),
                    start_time=plan["start_time"], end_time=plan["end_time"],
                    duration=plan["end_time"] - plan["start_time"],
                    virality_score=plan.get("virality_score", 5),
                    tags=plan.get("tags", []),
                )
                for index, plan in enumerate(plans)
            ]
            extra_clips = supplemental_clips(task, candidates)
            if not candidates:
                failure = "语音转录已完成，未生成可用的片段。"
                raise ValueError(failure)
            db.add_all([*candidates, *extra_clips])
            task.error_message = None
            await update_task_progress(
                db, task, 100, f"已准备 {len(candidates) + len(extra_clips)} 个片段", TaskStatus.completed.value
            )
        except Exception as error:
            if retryable_storage_error(error):
                raise
            if isinstance(error, (TranscriptionError, ClipAnalysisError)):
                failure = str(error)
            logger.exception("Video task failed for %s", task_id)
            await db.rollback()
            task = await db.scalar(visible_task.with_for_update().execution_options(populate_existing=True))
            if task is not None:
                task.error_message = failure
                await update_task_progress(db, task, task.progress, failure, TaskStatus.failed.value)
            raise
