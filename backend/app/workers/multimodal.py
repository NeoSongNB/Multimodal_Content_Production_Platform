"""Resumable multimodal stages for tasks with a private video input."""

import asyncio
from collections import Counter
from time import perf_counter
from uuid import UUID

from sqlalchemy import delete, select

from app.api.video_inputs import fingerprint
from app.config import settings
from app.db import async_session
from app.models.database import AudioUpload, Clip, Task, TaskStatus, VideoAnalysisInput, VideoAnalysisUnit, VideoFrame
from app.services.analyzer import ClipAnalyzer
from app.services.task_progress import update_task_progress
from app.services.transcriber import get_transcriber
from app.workers.jobs import retryable_storage_error
from app.services.video_config import get_video_settings
from app.services.video_context import evidence_batches, fuse_video_context, source_transcript
from app.services.video_providers import StageError, read_frame_text, understand_frames

VERSION = 1
REUSABLE = {"succeeded", "no_evidence"}
GATES = {}


class AttemptEnded(Exception):
    """The task was deleted or moved to a newer attempt."""


def gate(stage, count):
    # The worker has a process-local event loop and shares the same provider limits.
    return GATES.setdefault((asyncio.get_running_loop(), stage, count), asyncio.Semaphore(count))


def milliseconds(start):
    return round((perf_counter() - start) * 1000)


class AnalysisRun:
    def __init__(self, task, frames, audio_path, video_input, *, recovered=False):
        self.task_id = task.id
        self.attempt = task.attempt_count
        self.created_at = task.created_at
        self.claimed_at = task.updated_at
        self.frames = frames
        self.audio_path = audio_path
        self.video_input = video_input
        self.recovered = recovered
        self.cfg = get_video_settings()
        self.progress_lock = asyncio.Lock()
        self.work = {"asr": 0.0, "visual": 0.0}
        self.progress = 10
        self.started = perf_counter()

    async def active_task(self, db):
        task = await db.scalar(select(Task).where(
            Task.id == self.task_id, Task.deleted_at.is_(None), Task.attempt_count == self.attempt,
            Task.status.in_(["processing", "transcribing", "analyzing", "saving_results"]),
        ).with_for_update())
        if task is None:
            raise AttemptEnded
        return task

    async def progress_update(self, progress, message, status=None, branch=None, branch_value=None):
        async with self.progress_lock, async_session() as db:
            task = await self.active_task(db)
            if branch:
                task.branch_status = {**task.branch_status, branch: branch_value}
            await update_task_progress(db, task, max(task.progress, progress), message, status)

    async def branch_progress(self, branch, fraction):
        # State and total progress are serialized independently of the provider sessions.
        async with self.progress_lock:
            self.work[branch] = fraction
            total = 10 + int(25 * sum(self.work.values()))
            if total <= self.progress:
                return
            async with async_session() as db:
                task = await self.active_task(db)
                await update_task_progress(db, task, max(task.progress, total), "正在处理语音与画面证据")
            self.progress = total

    async def unit(self, stage, key, source, provider, operation, has_evidence, *, enabled=True):
        digest = fingerprint([VERSION, self.video_input.manifest_digest, source, provider])
        primary = (self.task_id, stage, key)
        async with async_session() as db:
            await self.active_task(db)
            row = await db.get(VideoAnalysisUnit, primary)
            if row and row.fingerprint == digest and (
                row.status in REUSABLE or (self.recovered and row.status == "failed")
            ):
                return row.status, row.result or {}, row.usage, row.error_code
            if row is None:
                row = VideoAnalysisUnit(task_id=self.task_id, stage=stage, unit_key=key, attempts=0)
                db.add(row)
            if row.fingerprint != digest:
                row.attempts = 0
                row.usage = {}
            row.fingerprint = digest
            row.version = VERSION
            row.provider = provider
            row.status = "running"
            row.attempts += 1
            row.error_code = None
            request_attempt = 1 if enabled else 0
            row.usage = {**(row.usage or {}), "request_attempts": (row.usage or {}).get("request_attempts", 0) + request_attempt}
            await db.commit()

        started = perf_counter()
        result, usage, reason = {}, {}, None
        try:
            if not enabled:
                raise StageError(f"{stage}_unconfigured")
            result, usage = await operation()
            status = "succeeded" if has_evidence(result) else "no_evidence"
        except StageError as error:
            status, reason, usage = "failed", error.code, error.usage
        except TimeoutError:
            status, reason = "failed", f"{stage}_timeout"
        except Exception as error:
            # Provider exceptions may include request data, URLs, or headers.
            status, reason = "failed", f"{stage}_{type(error).__name__}"[:64]

        async with async_session() as db:
            await self.active_task(db)
            row = await db.get(VideoAnalysisUnit, primary)
            total_ms = row.usage.get("total_ms", 0) + milliseconds(started)
            row.status, row.result, row.error_code = status, result, reason
            tokens = row.usage.get("tokens", {}).copy()
            for key, value in usage.get("tokens", {}).items():
                if type(value) is int:
                    tokens[key] = tokens.get(key, 0) + value
            row.usage = {
                **row.usage, "total_ms": total_ms, "last_ms": milliseconds(started), "tokens": tokens,
                "calls": row.usage.get("calls", 0) + usage.get("calls", 0),
                "images": row.usage.get("images", 0) + usage.get("images", 0),
            }
            await db.commit()
            return status, result, row.usage, reason

    async def transcribe(self):
        if not self.audio_path:
            state = self.video_input.audio_state
            status = "no_evidence" if state == "no_audio_track" else "skipped"
            await self.branch_progress("asr", 1)
            return [], {"status": status, "reason": state}, 0

        await self.progress_update(10, "正在准备音频转录", branch="asr", branch_value={"status": "running"})
        provider = "mock" if self.cfg.asr_mock else (
            f"{settings.speech_provider}-{settings.volc_asr_mode}" if settings.speech_provider == "volcengine"
            else settings.speech_provider
        )

        async def request():
            if self.cfg.asr_mock:
                return {"segments": []}, {"calls": 0}
            async with gate("asr", self.cfg.asr_concurrency), asyncio.timeout(self.cfg.asr_timeout):
                segments = await get_transcriber().transcribe(
                    self.audio_path, audio_duration=self.video_input.range_duration_ms / 1000,
                )
            return {"segments": source_transcript(
                segments or [], self.video_input.range_start_ms, self.video_input.range_end_ms, provider,
            )}, {"calls": 1}

        status, result, usage, reason = await self.unit(
            "asr", "audio", str(self.video_input.audio_upload_id), provider, request, lambda result: result["segments"],
        )
        branch = {"status": status, "provider": provider, "reason": reason or ("no_speech" if status == "no_evidence" else None)}
        await self.progress_update(10, "已记录音频证据", branch="asr", branch_value=branch)
        await self.branch_progress("asr", 1)
        return result.get("segments", []), branch, usage.get("total_ms", 0)

    async def analyze_visual(self):
        await self.progress_update(10, "正在分析关键帧", branch="visual", branch_value={"status": "running"})
        cfg = self.cfg
        frames = self.frames
        evidence = []
        missing = []
        texts = {}
        ocr_statuses = Counter()
        vlm_statuses = Counter()
        reasons = set()
        elapsed_ocr = perf_counter()
        processed = 0

        def visual_evidence(frame, kind, provider, **values):
            return {
                **values, "id": f"{kind}:{frame.id}", "modality": kind, "frame_id": str(frame.id),
                "provider": provider, "start_ms": frame.timestamp_ms, "end_ms": frame.coverage_end_ms,
                "sample_reason": frame.sample_reason,
            }

        async def ocr(frame):
            nonlocal processed
            async with gate("ocr", cfg.ocr_concurrency):
                status, result, _, reason = await self.unit(
                    "ocr", str(frame.id), frame.digest, f"{cfg.ocr_provider}:{cfg.ocr_languages}",
                    lambda: read_frame_text(frame), lambda result: result["text"],
                )
            processed += 1
            await self.branch_progress("visual", 0.4 * processed / len(frames))
            return status, result, reason

        for frame, (status, result, reason) in zip(frames, await asyncio.gather(*(ocr(f) for f in frames)), strict=True):
            ocr_statuses[status] += 1
            if reason:
                reasons.add(reason)
                missing.append({"stage": "ocr", "start_ms": frame.timestamp_ms, "end_ms": frame.coverage_end_ms})
            if result.get("text"):
                texts[str(frame.id)] = result["text"]
                evidence.append(visual_evidence(frame, "ocr", cfg.ocr_provider, text=result["text"]))
        ocr_ms = milliseconds(elapsed_ocr)
        elapsed_vlm = perf_counter()
        batches = [frames[i:i + cfg.vlm_batch_frames] for i in range(0, len(frames), cfg.vlm_batch_frames)]
        provider = cfg.vlm_model if cfg.vlm_provider == "ark" else cfg.vlm_provider
        provider = provider or "ark"
        processed = 0

        async def vlm(batch):
            nonlocal processed
            async with gate("vlm", cfg.vlm_concurrency):
                response = await self.unit(
                    "vlm", fingerprint([str(frame.id) for frame in batch]),
                    [[frame.digest, texts.get(str(frame.id), "")] for frame in batch],
                    provider, lambda: understand_frames(batch, texts),
                    lambda result: any(item["description"].strip() and item["certainty"] != "unknown" for item in result["frames"]),
                    enabled=cfg.vlm_provider == "mock" or bool(cfg.vlm_model and (cfg.vlm_api_key or settings.ark_api_key)),
                )
            processed += 1
            await self.branch_progress("visual", 0.4 + 0.6 * processed / len(batches))
            return response

        to_run = batches[:cfg.vlm_calls_per_task]
        results = await asyncio.gather(*(vlm(batch) for batch in to_run))
        for index, batch in enumerate(batches):
            status, result, _, reason = results[index] if index < len(results) else ("failed", {}, {}, "vlm_budget")
            vlm_statuses[status] += 1
            if reason:
                reasons.add(reason)
                missing.append({"stage": "vlm", "start_ms": batch[0].timestamp_ms, "end_ms": batch[-1].coverage_end_ms})
            by_id = {item["frame_id"]: item for item in result.get("frames", [])}
            for frame in batch:
                item = by_id.get(str(frame.id))
                if item and item["description"].strip() and item["certainty"] != "unknown":
                    evidence.append(visual_evidence(frame, "vlm", provider, **item))
        statuses = {
            "status": "succeeded" if evidence else "failed" if reasons or not frames else "no_evidence",
            "ocr": dict(ocr_statuses), "vlm": dict(vlm_statuses),
            "reasons": sorted(reasons or ({"frames_missing"} if not frames else set())),
            "semantic_frames": sum(item["modality"] == "vlm" for item in evidence),
        }
        await self.progress_update(10, "已记录画面证据", branch="visual", branch_value=statuses)
        await self.branch_progress("visual", 1)
        return evidence, statuses, missing, {"ocr": ocr_ms, "vlm": milliseconds(elapsed_vlm)}

    async def recommend(self, timeline):
        cfg = self.cfg
        batches = list(evidence_batches(timeline))
        provider = "mock" if cfg.recommend_provider == "mock" else settings.text_model
        combined = []
        warnings = []
        analyzer = ClipAnalyzer()
        try:
            for index, batch in enumerate(batches):
                if index >= cfg.recommend_calls_per_task:
                    warnings.append("片段推荐预算已用完，部分时间范围未提交模型。")
                    break

                async def request():
                    async with gate("recommend", cfg.vlm_concurrency):
                        return await analyzer.analyze_context(
                            batch, self.video_input.range_start_ms, self.video_input.range_end_ms,
                        )

                status, result, _, reason = await self.unit(
                    "recommend", fingerprint([item["id"] for item in batch]), batch, provider, request,
                    lambda result: result["plans"],
                )
                if reason:
                    warnings.append(f"推荐批次 {index + 1} 未完成（{reason}）。")
                if status == "succeeded":
                    combined.extend(result["plans"])
                await self.progress_update(60 + int(30 * (index + 1) / len(batches)), "正在合并候选片段")
        finally:
            await analyzer.client.close()
        combined.sort(key=lambda clip: (-clip["virality_score"], clip["start_time"]))
        return analyzer._deduplicate(combined), warnings

    async def execute(self):
        await self.progress_update(10, "分析输入已就绪", TaskStatus.transcribing.value)
        asr_task = asyncio.create_task(self.transcribe())
        visual_task = asyncio.create_task(self.analyze_visual())
        try:
            (speech, asr, asr_ms), (visual, visual_status, missing, visual_times) = await asyncio.gather(asr_task, visual_task)
        finally:
            for branch in (asr_task, visual_task):
                if not branch.done():
                    branch.cancel()
            await asyncio.gather(asr_task, visual_task, return_exceptions=True)

        start, end = self.video_input.range_start_ms, self.video_input.range_end_ms
        fusion_start = perf_counter()
        timeline = fuse_video_context([*speech, *visual], start, end, self.cfg.window_seconds * 1000)
        coverage = {**self.video_input.coverage, "missing": missing, "effective_windows": len(timeline)}
        warnings = []
        if asr["status"] == "failed":
            warnings.append(f"语音转录未完成（{asr['reason']}）。")
        if visual_status["reasons"]:
            warnings.append("部分画面分析未完成（" + "、".join(visual_status["reasons"]) + "）。")
        if visual and not visual_status["semantic_frames"]:
            warnings.append("视觉分支只有画面文字，缺少对无文字画面的语义描述。")
        if visual_status["status"] == "no_evidence":
            warnings.append("关键帧没有生成可用的画面证据。")
        degraded = bool(warnings)
        if coverage.get("limited"):
            warnings.append("达到关键帧或上传限制，采样覆盖已降低。")
        if coverage.get("sampling_fallback_segments"):
            warnings.append("部分范围使用浏览器定时采样，可能遗漏场景切换。")
        context = {
            "schema_version": VERSION, "timeline_segments": timeline, "coverage": coverage,
            "degraded": degraded, "warnings": warnings,
        }
        transcript = [{"start": item["start_ms"] / 1000, "end": item["end_ms"] / 1000, "text": item["text"]} for item in speech]
        queue_ms = max(0, round((self.claimed_at - self.created_at).total_seconds() * 1000))
        stage_ms = {"queue": queue_ms, "asr": asr_ms, **visual_times, "fusion": milliseconds(fusion_start)}

        async with async_session() as db:
            task = await self.active_task(db)
            task.video_context = context
            task.transcript_json = transcript
            task.analysis_metrics = {"stages_ms": stage_ms}
            if timeline:
                await update_task_progress(db, task, 60, "正在分析时间轴证据", TaskStatus.analyzing.value)
            else:
                task.error_message = "在所选范围内未获取有效语音、文字或画面证据。"
                units = list(await db.scalars(select(VideoAnalysisUnit).where(VideoAnalysisUnit.task_id == self.task_id)))
                task.analysis_metrics = {**task.analysis_metrics, "units": summarize_units(units), "worker_ms": milliseconds(self.started)}
                await update_task_progress(db, task, task.progress, task.error_message, TaskStatus.failed.value)
                return

        recommendation_start = perf_counter()
        plans, recommendation_warnings = await self.recommend(timeline)
        stage_ms["recommend"] = milliseconds(recommendation_start)
        context["warnings"] = [*warnings, *recommendation_warnings]
        context["degraded"] = degraded or bool(recommendation_warnings)
        await self.progress_update(95, "正在保存片段", TaskStatus.saving_results.value)
        save_start = perf_counter()
        async with async_session() as db:
            task = await self.active_task(db)
            units = list(await db.scalars(select(VideoAnalysisUnit).where(VideoAnalysisUnit.task_id == self.task_id)))
            task.video_context = context
            task.analysis_metrics = {
                "stages_ms": {**stage_ms, "save": milliseconds(save_start)},
                "worker_ms": milliseconds(self.started),
                "units": summarize_units(units),
            }
            if not plans:
                task.error_message = "有分析证据，但没有通过校验的推荐片段。"
                await update_task_progress(db, task, task.progress, task.error_message, TaskStatus.failed.value)
                return
            await db.execute(delete(Clip).where(Clip.task_id == self.task_id))
            clips = [Clip(
                task_id=self.task_id, clip_index=index, title=plan["title"], summary=plan["summary"],
                clip_type=plan["type"], start_time=plan["start_time"], end_time=plan["end_time"],
                duration=plan["end_time"] - plan["start_time"], virality_score=plan["virality_score"],
                tags=plan["tags"], evidence_ids=plan["evidence_ids"], modalities=plan["modalities"],
                recommendation_reason=plan["recommendation_reason"],
            ) for index, plan in enumerate(plans, 1)]
            db.add_all(clips)
            task.error_message = None
            await update_task_progress(db, task, 100, f"已准备 {len(clips)} 个证据推荐片段", TaskStatus.completed.value)


def summarize_units(units):
    summaries = {}
    for row in units:
        result = summaries.setdefault(row.stage, {"units": 0, "attempts": 0, "request_attempts": 0, "calls": 0, "images": 0, "tokens": {}})
        result["units"] += 1
        result["attempts"] += row.attempts
        for field in ("request_attempts", "calls", "images"):
            result[field] += row.usage.get(field, 0)
        for token_type, count in row.usage.get("tokens", {}).items():
            if type(count) is int:
                result["tokens"][token_type] = result["tokens"].get(token_type, 0) + count
    return summaries


async def run_multimodal_pipeline(task_id: UUID, *, recovered=False):
    async with async_session() as db:
        task = await db.get(Task, task_id)
        if task is None or task.deleted_at is not None:
            return
        data = await db.get(VideoAnalysisInput, task.video_input_id)
        audio = await db.get(AudioUpload, task.audio_upload_id) if task.audio_upload_id else None
        frames = list(await db.scalars(select(VideoFrame).where(
            VideoFrame.input_id == data.id,
        ).order_by(VideoFrame.timestamp_ms)))
        run = AnalysisRun(task, frames, audio.storage_path if audio else None, data, recovered=recovered)
    try:
        await run.execute()
    except AttemptEnded:
        return
    except Exception as error:
        if retryable_storage_error(error):
            raise
        async with async_session() as db:
            try:
                task = await run.active_task(db)
            except AttemptEnded:
                return
            task.error_message = "多模态分析中断，请检查配置或重试。"
            await update_task_progress(db, task, task.progress, task.error_message, TaskStatus.failed.value)
        raise
