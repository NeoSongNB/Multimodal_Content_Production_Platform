"""Regression tests for analysis input, source time and resumable video stages."""

import asyncio
import hashlib
import io
import json
from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
from PIL import Image
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import video_inputs
from app.api.auth import current_owner
from app.api.upload import utcnow
from app.config import settings
from app.db import Base, get_db
from app.main import app
from app.models.database import Task, User, VideoAnalysisUnit
from app.services.video_config import get_video_settings
from app.services.video_context import evidence_batches, fuse_video_context, source_transcript, validate_plans
from app.services.video_providers import StageError, decode_observations, image_payload, observation_format
from app.workers import delivery, multimodal
from app.workers.jobs import WorkerJob


def test_source_clock_and_cross_window_evidence():
    speech = source_transcript([
        {"text": "cross window", "start": 59.5, "end": 60.75},
        {"text": "", "start": 92.3, "end": 95.2},
        {"text": "too long", "start": 99.5, "end": 102.0},
        {"text": "outside", "start": 104.0, "end": 105.0},
    ], 500, 101_000, "fixture")
    visual = {"id": "f1", "modality": "vlm", "start_ms": 61_005, "end_ms": 68_000, "description": "滑板"}
    assert [(item["start_ms"], item["end_ms"]) for item in speech] == [(60_000, 61_250), (100_000, 101_000)]
    windows = fuse_video_context([*speech, visual], 500, 101_000, 60_000)
    assert windows[0]["transcript"] == [speech[0]]
    assert windows[1]["transcript"] == speech
    assert windows[1]["visual_evidence"] == [visual]
    assert [item["id"] for item in list(evidence_batches(windows))[0]] == ["asr:0", "f1", "asr:2"]


def test_visual_clip_cites_observed_time_and_rejects_fabricated_ids():
    evidence = [{"id": "vlm:f1", "modality": "vlm", "start_ms": 520, "end_ms": 2000, "sample_reason": "first"}]
    plan = {
        "start_time": 0.52, "end_time": 1.2, "type": "演示", "title": "滑板", "summary": "滑板画面",
        "virality_score": 5, "tags": ["滑板"], "recommendation_reason": "物体可见",
        "evidence_ids": ["vlm:f1"], "modalities": ["vlm"],
    }
    assert validate_plans([plan], evidence, 500, 2000)[0]["start_time"] == .52
    assert not validate_plans([
        {**plan, "evidence_ids": ["foreign"]}, {**plan, "start_time": .499},
        {**plan, "start_time": .521}, {**plan, "end_time": 2.01},
        {**plan, "virality_score": True}, {**plan, "modalities": ["ocr"]},
        {**plan, "start_time": 2.0, "end_time": 1e308},
    ], evidence, 500, 2000)


@pytest.fixture
def frame_image():
    output = io.BytesIO()
    Image.new("RGB", (64, 32), (20, 30, 210)).save(output, "JPEG")
    return output.getvalue()


def manifest(raw, *, key="f1", stamp=520, end=3900):
    return {
        "frame_key": key, "timestamp_ms": stamp, "coverage_end_ms": end,
        "width": 64, "height": 32, "size_bytes": len(raw), "digest": hashlib.sha256(raw).hexdigest(),
        "dhash": "0" * 16, "sample_reason": "first",
    }


@pytest.mark.asyncio
async def test_upload_retry_evidence_reuse_and_soft_delete(tmp_path, monkeypatch, frame_image):
    user, stranger = uuid4(), uuid4()
    engine = create_async_engine("sqlite+aiosqlite:///" + (tmp_path / "test.db").as_posix())
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with sessions.begin() as db:
        db.add_all([User(id=user, username="owner", password_hash="x"), User(id=stranger, username="other", password_hash="x")])

    async def override_db():
        async with sessions() as db:
            yield db

    monkeypatch.setattr(settings, "storage_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(multimodal, "async_session", sessions)
    monkeypatch.setattr(video_inputs, "async_session", sessions)
    monkeypatch.setattr(delivery, "async_session", sessions)

    async def claim_video(task_id):
        async with sessions() as db:
            ids = (await db.scalars(select(WorkerJob.id).where(
                WorkerJob.target_id == UUID(task_id), WorkerJob.state == "queued",
            ))).all()
        assert len(ids) == 1
        job = await delivery.claim_job(ids[0])
        assert str(job.target_id) == task_id
        return job
    monkeypatch.setenv("VIDEO_VLM_PROVIDER", "mock")
    monkeypatch.setenv("VIDEO_OCR_PROVIDER", "mock")
    monkeypatch.setenv("VIDEO_RECOMMEND_PROVIDER", "mock")
    get_video_settings.cache_clear()
    transport = httpx.ASGITransport(app)
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[current_owner] = lambda: user
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test/api/v1") as client:
            collection = "/uploads/video-inputs"
            parameters = {
                "video_filename": "silent.mp4", "analysis_mode": "visual_only",
                "source_duration_ms": 4100, "range_start_ms": 500, "range_duration_ms": 3600, "expected_frames": 1,
            }
            assert (await client.post(collection, json={**parameters, "range_duration_ms": 3601})).status_code == 422
            response = await client.post(collection, json=parameters)
            assert response.status_code == 201
            session = response.json()["input_id"]
            base = f"{collection}/{session}"
            create_data = {"video_input_id": session, "analysis_mode": "visual_only"}
            assert (await client.post("/video-tasks", json=create_data)).status_code == 409
            assert (await client.post(base + "/complete", json={"frame_keys": ["f1"]})).status_code == 422

            async def upload(meta, raw=frame_image, kind="image/jpeg", batch="batch"):
                return await client.post(base + "/frames", data={"batch_key": batch, "manifest": json.dumps([meta])},
                                         files=[("files", ("frame.jpg", raw, kind))])

            good = manifest(frame_image)
            assert (await upload({**good, "width": 65})).status_code == 422
            assert (await upload({**good, "timestamp_ms": 499})).status_code == 422
            assert (await upload(good, kind="image/gif")).status_code == 415
            assert (await upload(good, b"x" * 1_000_001)).status_code == 413
            assert (await upload(manifest(b"fake"), b"fake")).status_code == 415
            app.dependency_overrides[current_owner] = lambda: stranger
            assert (await upload(good)).status_code == 404
            app.dependency_overrides[current_owner] = lambda: user
            response = await upload(good)
            assert response.status_code == 201
            frame_id = response.json()["frames"][0]["frame_id"]
            assert (await upload(good)).json() == response.json()
            assert (await upload({**good, "coverage_end_ms": 3950})).status_code == 409
            assert (await upload(manifest(frame_image, key="f2", stamp=3999, end=4050), batch="extra")).status_code == 413
            complete = {"frame_keys": ["f1"], "audio_state": "not_requested"}
            assert (await client.post(base + "/complete", json=complete)).status_code == 200
            assert (await client.post(base + "/complete", json=complete)).status_code == 200
            response = await client.post("/video-tasks", json=create_data)
            assert response.status_code == 201
            task_id = response.json()["task_id"]
            assert (await client.post("/video-tasks", json=create_data)).json()["task_id"] == task_id
            assert (await client.get(f"/video-tasks/{task_id}/frames/{frame_id}")).content == frame_image

            originals = multimodal.understand_frames
            frame_calls = 0

            async def measured(frames, ocr):
                nonlocal frame_calls
                frame_calls += 1
                payload = image_payload(frames, ocr)
                assert payload[-1]["image_url"]["url"].startswith("data:image/jpeg;base64,/9j/")
                return await originals(frames, ocr)

            monkeypatch.setattr(multimodal, "understand_frames", measured)
            original_recommend = multimodal.ClipAnalyzer.analyze_context

            async def fail_recommend(*_):
                raise StageError("recommend_timeout")

            monkeypatch.setattr(multimodal.ClipAnalyzer, "analyze_context", fail_recommend)
            await claim_video(task_id)
            await multimodal.run_multimodal_pipeline(UUID(task_id))
            detail = (await client.get(f"/video-tasks/{task_id}")).json()
            assert detail["status"] == "failed" and detail["progress"] < 100
            assert (await client.post(f"/video-tasks/{task_id}/retry")).status_code == 200
            monkeypatch.setattr(multimodal.ClipAnalyzer, "analyze_context", original_recommend)
            await claim_video(task_id)
            await multimodal.run_multimodal_pipeline(UUID(task_id))
            detail = (await client.get(f"/video-tasks/{task_id}")).json()
            assert detail["status"] == "completed" and detail["branch_status"]["asr"]["status"] == "skipped"
            assert detail["clips"][0]["start_time"] == .52
            assert detail["clips"][0]["evidence_ids"] == [f"vlm:{frame_id}"]
            assert frame_calls == 1
            page = (await client.get(f"/video-tasks/{task_id}/context?page_size=1")).json()
            assert page["items"][0]["visual_evidence"][0]["frame_id"] == frame_id
            assert page["metrics"]["units"]["recommend"]["attempts"] == 2
            clip_id = detail["clips"][0]["id"]
            assert (await client.get(f"/video-tasks/{task_id}/context?clip_id={clip_id}")).json()["total"] == 1
            assert (await client.get(f"/video-tasks/{task_id}/context?clip_id={uuid4()}")).status_code == 404
            app.dependency_overrides[current_owner] = lambda: stranger
            for endpoint in ("", "/context", f"/frames/{frame_id}"):
                assert (await client.get(f"/video-tasks/{task_id}" + endpoint)).status_code == 404
            app.dependency_overrides[current_owner] = lambda: user
            session_id = UUID(session)
            await video_inputs.cleanup_video_inputs()
            assert video_inputs.input_folder(session_id).is_dir()
            assert (await client.delete(f"/video-tasks/{task_id}")).status_code == 200
            assert (await client.get(f"/video-tasks/{task_id}/frames/{frame_id}")).status_code == 404
            async with sessions.begin() as db:
                await db.execute(update(Task).where(Task.video_input_id == session_id)
                                 .values(deleted_at=utcnow() - timedelta(days=2)))
            await video_inputs.cleanup_video_inputs()
            assert not video_inputs.input_folder(session_id).exists()
            assert (await client.post("/video-tasks", json=create_data)).status_code == 409
            async with sessions() as db:
                stage_rows = list(await db.scalars(select(VideoAnalysisUnit)))
                assert len(stage_rows) == 3

            async def create_another_task():
                nonlocal base
                response = await client.post(collection, json=parameters)
                new_input = response.json()["input_id"]
                base = f"{collection}/{new_input}"
                assert (await upload(good)).status_code == 201
                assert (await client.post(base + "/complete", json=complete)).status_code == 200
                response = await client.post("/video-tasks", json={**create_data, "video_input_id": new_input})
                assert response.status_code == 201
                new_task = response.json()["task_id"]
                await claim_video(new_task)
                return new_task

            no_evidence_task = await create_another_task()

            async def empty_frames(_frames, _ocr):
                return {"frames": []}, {"calls": 0}

            monkeypatch.setattr(multimodal, "understand_frames", empty_frames)
            await multimodal.run_multimodal_pipeline(UUID(no_evidence_task))
            empty_detail = (await client.get(f"/video-tasks/{no_evidence_task}")).json()
            assert empty_detail["status"] == "failed" and empty_detail["progress"] < 100
            assert empty_detail["branch_status"]["visual"]["status"] == "no_evidence"
            assert not empty_detail["clips"]

            deleted_task = await create_another_task()
            started, release = asyncio.Event(), asyncio.Event()

            async def delayed_frames(frames, ocr):
                started.set()
                await release.wait()
                return await originals(frames, ocr)

            monkeypatch.setattr(multimodal, "understand_frames", delayed_frames)
            in_progress = asyncio.create_task(multimodal.run_multimodal_pipeline(UUID(deleted_task)))
            try:
                await asyncio.wait_for(started.wait(), timeout=3)
                assert (await client.delete(f"/video-tasks/{deleted_task}")).status_code == 200
            finally:
                release.set()
                await asyncio.wait_for(in_progress, timeout=3)
            async with sessions() as db:
                deleted = await db.get(Task, UUID(deleted_task))
                assert deleted.deleted_at is not None and deleted.status != "completed"
                stage = await db.scalar(select(VideoAnalysisUnit).where(
                    VideoAnalysisUnit.task_id == deleted.id, VideoAnalysisUnit.stage == "vlm",
                ))
                assert stage.status == "running" and stage.result is None
    finally:
        app.dependency_overrides.clear()
        get_video_settings.cache_clear()
        await engine.dispose()


def test_structured_vision_counts_provider_usage_on_bad_response():
    frame_ids = [uuid4(), uuid4()]
    frames = [SimpleNamespace(id=frame_id) for frame_id in frame_ids]
    schema = observation_format(frames)
    assert schema["json_schema"]["strict"]
    response_usage = SimpleNamespace(model_dump=lambda: {"prompt_tokens": 762, "completion_tokens": 31})
    response = SimpleNamespace(usage=response_usage, choices=[SimpleNamespace(
        finish_reason="length", message=SimpleNamespace(content='{"frames": [')
    )])
    with pytest.raises(StageError, match="vlm_output_truncated") as error:
        decode_observations(response, frames)
    assert error.value.usage == {"calls": 1, "images": 2, "tokens": {"prompt_tokens": 762, "completion_tokens": 31}}
    response.choices[0].finish_reason = "stop"
    response.choices[0].message.content = json.dumps({"frames": [
        {"frame_id": str(frame_id), "description": "滑板特写", "objects": ["滑板"], "certainty": "observed"}
        for frame_id in frame_ids
    ]})
    decoded, usage = decode_observations(response, frames)
    assert [row["frame_id"] for row in decoded["frames"]] == [str(frame_id) for frame_id in frame_ids]
    assert usage["images"] == 2
    response.choices[0].message.content = json.dumps({"frames": [decoded["frames"][0]]})
    with pytest.raises(StageError, match="vlm_invalid_frame_reference"):
        decode_observations(response, frames)
