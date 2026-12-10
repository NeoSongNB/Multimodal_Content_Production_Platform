import base64
import json
from uuid import UUID

import httpx
import pytest
from openai import AsyncOpenAI

from app.config import Settings, settings
from app.content.providers import ContentLLM, ImageDownloadError, ImageService
from app.content.state import ProductionInput
from app.services import text_client, transcriber

# These dummy inputs are intercepted by an in-process HTTP transport.
FIXTURE_KEY = "test-fixture-key"


def test_ark_shared_config_and_precedence(tmp_path):
    shared = tmp_path / "shared.env"
    shared.write_text("LLM_API_KEY=fixture-text\nIMAGE_API_KEY=fixture-image\n", encoding="utf-8")
    config = Settings(_env_file=None, model_provider="ark", ark_shared_env_file=str(shared),
                      ark_api_key="explicit-fixture-key")
    assert config.text_api_key == "explicit-fixture-key"
    assert config.image_api_key == "fixture-image"
    assert config.speech_provider == "volcengine" and config.text_model.startswith("doubao")
    assert Settings(_env_file=None, model_provider="ark", ark_api_key=FIXTURE_KEY).image_api_key == FIXTURE_KEY


@pytest.mark.asyncio
async def test_qwen_overrides_text_without_using_ark_credentials(monkeypatch):
    config = Settings(
        _env_file=None, model_provider="ark", text_provider="qwen",
        ark_api_key="fixture-ark", dashscope_api_key=FIXTURE_KEY,
    )
    assert config.image_api_key == "fixture-ark"
    assert config.speech_provider == "volcengine"
    monkeypatch.setattr(text_client, "settings", config)

    def reply(request):
        assert str(request.url) == "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
        assert request.headers["Authorization"] == f"Bearer {FIXTURE_KEY}"
        payload = json.loads(request.content)
        assert payload["model"] == "qwen-plus"
        assert payload["enable_thinking"] is False
        assert payload["response_format"] == {"type": "json_object"}
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"topics":[{"title":"示例"}]}'}}]})

    monkeypatch.setattr(
        text_client, "AsyncOpenAI",
        lambda **options: AsyncOpenAI(http_client=httpx.AsyncClient(transport=httpx.MockTransport(reply)), **options),
    )
    async with text_client.open_text_client() as client:
        assert client.max_retries == 0
        provider = ContentLLM(client, config.text_model, options=config.text_options)
        result = await provider.plan_topics(ProductionInput(topic_direction="测试", topic_count=1), "")
        assert result.value == ["示例"]


@pytest.mark.asyncio
async def test_visual_extraction_streams_content_with_its_own_timeout():
    def reply(request):
        payload = json.loads(request.content)
        assert payload["stream"] is True and payload["stream_options"] == {"include_usage": True}
        assert request.extensions["timeout"]["read"] == 120
        parts = [
            {"choices": [{"delta": {"reasoning_content": "不计入配图描述"}}]},
            {"choices": [{"delta": {"content": "1. 封面"}}]},
            {"choices": [{"delta": {"content": "画面\n2. 正文配图"}}]},
            {"choices": [], "usage": {"prompt_tokens": 20, "completion_tokens": 30, "total_tokens": 50}},
        ]
        events = "".join(f"data: {json.dumps(part)}\n\n" for part in parts)
        return httpx.Response(200, text=events + "data: [DONE]\n\n", headers={"Content-Type": "text/event-stream"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as http:
        async with AsyncOpenAI(api_key=FIXTURE_KEY, base_url="http://test/v1", http_client=http, timeout=60) as client:
            result = await ContentLLM(client, "fixture").extract_visuals("已审核的正文", 2)
    assert result.value == ["封面画面", "正文配图"]
    assert (result.input_tokens, result.output_tokens) == (20, 30)


@pytest.mark.asyncio
async def test_ark_request_contracts_work_without_network():
    config = Settings(_env_file=None, model_provider="ark", ark_api_key=FIXTURE_KEY)
    requests = []

    def reply(request):
        assert request.headers["authorization"] == f"Bearer {FIXTURE_KEY}"
        payload = json.loads(request.content)
        requests.append(payload)
        if request.url.path.endswith("/chat/completions"):
            assert payload["model"] == config.ark_text_model
            assert payload["thinking"] == {"type": "disabled"}
            assert payload["response_format"] == {"type": "json_object"}
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"topics":[{"title":"示例"}]}'}}]})
        assert request.url.path.endswith("/images/generations")
        assert payload["model"] == config.ark_image_model and payload["size"] == "2K"
        assert payload["response_format"] == "b64_json"
        return httpx.Response(200, json={"data": [{"b64_json": "Zml4dHVyZQ=="}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as http:
        async with AsyncOpenAI(api_key=config.text_api_key, base_url=config.text_base_url, http_client=http) as client:
            provider = ContentLLM(client, config.text_model, options=config.text_options)
            result = await provider.plan_topics(ProductionInput(topic_direction="测试", topic_count=1), "")
            assert result.value == ["示例"]
            image = ImageService(http, config.image_api_key, config.image_model, config.image_base_url, size=config.ark_image_size)
            assert await image.generate("图片示例") == b"fixture"
    assert len(requests) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["ok", "large", "untrusted", "redirect"])
async def test_ark_downloads_generated_image_without_forwarding_credentials(outcome):
    calls = []
    host = "ark-content-generation-v2-cn-beijing.tos-cn-beijing.volces.com"
    download_url = f"https://{host}/image.png?download=fixture"
    if outcome == "untrusted":
        download_url = "https://untrusted.test/image.png"

    def reply(request):
        calls.append(request.method)
        if request.method == "POST":
            assert request.headers["Authorization"] == f"Bearer {FIXTURE_KEY}"
            assert json.loads(request.content)["response_format"] == "url"
            return httpx.Response(200, json={"data": [{"url": download_url}]})
        assert str(request.url) == download_url
        assert "Authorization" not in request.headers
        if outcome == "redirect":
            return httpx.Response(302, headers={"Location": "https://untrusted.test/image.png"})
        return httpx.Response(200, content=b"image bytes")

    limit = 5 if outcome == "large" else 1024
    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as http:
        image = ImageService(http, FIXTURE_KEY, "fixture", "https://api.test/v3", ark_download_limit=limit)
        if outcome == "ok":
            assert await image.generate("配图") == b"image bytes"
        else:
            with pytest.raises(ImageDownloadError):
                await image.generate("配图")
    assert calls == (["POST"] if outcome == "untrusted" else ["POST", "GET"])


@pytest.mark.asyncio
async def test_doubao_audio_sends_bytes_and_resolves_timestamps(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "model_provider", "ark")
    monkeypatch.setattr(settings, "asr_provider", None)
    monkeypatch.setattr(settings, "volc_asr_mode", "flash")
    audio = tmp_path / "sample.mp3"
    audio.write_bytes(b"test audio bytes")
    assert isinstance(transcriber.get_transcriber(), transcriber.DoubaoASRTranscriber)

    def reply(request):
        assert request.url.path.endswith("/recognize/flash")
        assert request.headers["X-Api-Key"] == FIXTURE_KEY
        assert request.headers["X-Api-Resource-Id"] == "volc.bigasr.auc_turbo"
        assert request.headers["X-Api-Sequence"] == "-1"
        assert UUID(request.headers["X-Api-Request-Id"]).version == 4
        payload = json.loads(request.content)
        assert "url" not in payload["audio"]
        assert base64.b64decode(payload["audio"]["data"]) == b"test audio bytes"
        assert payload["audio"]["format"] == "mp3"
        assert payload["request"]["show_utterances"]
        return httpx.Response(200, headers={"X-Api-Status-Code": "20000000"}, json={
            "result": {"utterances": [{"text": " 示例 ", "start_time": 120, "end_time": 1430}]},
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        data = await transcriber.get_transcriber()._transcribe_chunk(client, audio, FIXTURE_KEY)
        assert data == [{"start": 0.12, "end": 1.43, "text": "示例"}]
