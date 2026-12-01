"""Exercise standard ASR with in-process storage and HTTP fixtures."""

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest

from app.models.database import TaskStatus
from app.services import task_runner, transcriber


class MemoryAudioStorage:
    def __init__(self):
        self.objects = {}
        self.deleted = []

    def put(self, key, audio, mime):
        assert key.startswith("asr-staging/") and key.endswith(".mp3")
        assert mime == "audio/mpeg"
        self.objects[key] = audio.read_bytes()

    def sign_get(self, key, seconds):
        assert self.objects[key] == b"MP3 fixture"
        assert seconds > 0
        return f"https://fixtures.example/{key}?signature=fixture"

    def delete(self, key):
        self.objects.pop(key)
        self.deleted.append(key)


@pytest.fixture
def standard_mode(monkeypatch):
    monkeypatch.setattr(transcriber.settings, "asr_provider", "volcengine")
    monkeypatch.setattr(transcriber.settings, "volc_asr_mode", "standard")
    monkeypatch.setattr(transcriber.settings, "volc_asr_api_key", "fixture")
    monkeypatch.setattr(transcriber.settings, "asset_storage", "local")
    monkeypatch.setattr(transcriber.DoubaoStandardTranscriber, "QUERY_INTERVAL_SECONDS", 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("accepted", [True, False])
async def test_standard_submits_url_and_cleans_up_after_success_or_rejection(
    standard_mode, tmp_path, monkeypatch, accepted,
):
    audio = tmp_path / "source.mp3"
    audio.write_bytes(b"MP3 fixture")
    storage = MemoryAudioStorage()
    monkeypatch.setattr(transcriber, "get_tos_storage", lambda: storage)
    steps = []
    progress = []

    async def report(message):
        progress.append(message)

    def reply(request):
        assert request.headers["X-Api-Key"] == "fixture"
        assert request.headers["X-Api-Resource-Id"] == "volc.seedasr.auc"
        payload = json.loads(request.content)
        action = request.url.path.rsplit("/", 1)[1]
        steps.append(action)
        if action == "submit":
            assert request.headers["X-Api-Sequence"] == "-1"
            assert set(payload["audio"]) == {"url", "format"}
            assert payload["audio"]["url"].startswith("https://fixtures.example/asr-staging/")
            assert payload["request"]["show_utterances"] is True
            if not accepted:
                return httpx.Response(403, headers={"X-Api-Status-Code": "45000030"})
            return httpx.Response(200, headers={
                "X-Api-Status-Code": "20000000", "X-Api-Request-Id": "response-id",
            })

        assert request.headers["X-Api-Request-Id"] == "response-id"
        assert payload == {} and len(storage.objects) == 1
        if len(steps) in (2, 3):
            return httpx.Response(200, headers={"X-Api-Status-Code": "20000002"})
        if len(steps) == 4:
            return httpx.Response(200, headers={"X-Api-Status-Code": "20000001"})
        return httpx.Response(200, headers={"X-Api-Status-Code": "20000000"}, json={
            "result": {"utterances": [{"text": " 示例 ", "start_time": 120, "end_time": 1430}]},
        })

    make_client = httpx.AsyncClient
    monkeypatch.setattr(
        transcriber.httpx, "AsyncClient",
        lambda **options: make_client(transport=httpx.MockTransport(reply), **options),
    )
    instance = transcriber.get_transcriber()
    assert isinstance(instance, transcriber.DoubaoStandardTranscriber)
    if accepted:
        result = await instance.transcribe(str(audio), audio_duration=5, on_progress=report)
        assert result == [{"start": 0.12, "end": 1.43, "text": "示例"}]
        assert steps == ["submit", "query", "query", "query", "query"]
        assert progress == [
            "正在上传待转录音频", "正在提交豆包转录任务", "豆包已接收任务，正在等待识别状态",
            "豆包语音服务正在排队", "豆包正在识别音频",
        ]
    else:
        with pytest.raises(transcriber.TranscriptionError, match="45000030"):
            await instance.transcribe(str(audio), audio_duration=5, on_progress=report)
        assert steps == ["submit"]
        assert progress == ["正在上传待转录音频", "正在提交豆包转录任务"]
    assert not storage.objects and len(storage.deleted) == 1


@pytest.mark.asyncio
async def test_standard_query_timeout_does_not_resubmit(standard_mode, monkeypatch):
    instance = transcriber.get_transcriber()
    monkeypatch.setattr(instance, "QUERY_TIMEOUT_SECONDS", 0)
    seen = []

    def reply(request):
        seen.append(request.url.path.rsplit("/", 1)[1])
        return httpx.Response(200, headers={"X-Api-Status-Code": "20000000"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        with pytest.raises(transcriber.TranscriptionError, match="查询超时"):
            await instance._recognize(client, "fixture", "https://fixtures.example/a.mp3", "mp3")
    assert seen == ["submit"]


@pytest.mark.asyncio
async def test_standard_recovery_keeps_transcript_and_stops_incomplete_recognition(standard_mode, monkeypatch):
    partial = SimpleNamespace(status=TaskStatus.transcribing.value, transcript_json=None, progress=15)
    transcript = [{"start": 0.1, "end": 1.5, "text": "示例"}]
    analyzed = SimpleNamespace(status=TaskStatus.analyzing.value, transcript_json=transcript, progress=60)
    commits = []

    async def execute(_query):
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [partial, analyzed]))

    async def commit():
        commits.append(True)

    @asynccontextmanager
    async def session():
        yield SimpleNamespace(execute=execute, commit=commit)

    monkeypatch.setattr(task_runner, "async_session", session)
    await task_runner._reset_interrupted_tasks()
    assert partial.status == TaskStatus.failed.value and "手动重试" in partial.error_message
    assert analyzed.status == TaskStatus.pending.value and analyzed.transcript_json == transcript
    assert commits == [True]
