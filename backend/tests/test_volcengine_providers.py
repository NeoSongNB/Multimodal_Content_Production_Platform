import base64
import json
from uuid import UUID

import httpx
import pytest
from openai import AsyncOpenAI

from app.config import Settings, settings
from app.content.providers import ContentLLM, ImageService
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
async def test_gateway_overrides_text_without_using_ark_credentials(monkeypatch):
    config = Settings(
        _env_file=None, model_provider="ark", text_provider="freellmapi",
        ark_api_key="fixture-ark", freellmapi_api_key=FIXTURE_KEY,
    )
    assert config.image_api_key == "fixture-ark"
    assert config.speech_provider == "volcengine"
    monkeypatch.setattr(text_client, "settings", config)

    def reply(request):
        assert str(request.url) == "http://127.0.0.1:31415/v1/chat/completions"
        assert request.headers["Authorization"] == f"Bearer {FIXTURE_KEY}"
        assert request.headers["X-FreeLLM-Cache"] == "off"
        payload = json.loads(request.content)
        assert payload["model"] == "glm-4.7-flash"
        assert "thinking" not in payload
        assert payload["response_format"] == {"type": "json_object"}
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"topics":[{"title":"示例"}]}'}}]})

    monkeypatch.setattr(
        text_client, "DefaultAsyncHttpxClient",
        lambda **options: httpx.AsyncClient(transport=httpx.MockTransport(reply), **options),
    )
    async with text_client.open_text_client() as client:
        assert client.max_retries == 0
        provider = ContentLLM(client, config.text_model, options=config.text_options)
        result = await provider.plan_topics(ProductionInput(topic_direction="测试", topic_count=1), "")
        assert result.value == ["示例"]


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
