from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from openai import RateLimitError

from app.services import analyzer


@pytest.fixture
def model(monkeypatch):
    complete = AsyncMock()
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=complete)))
    monkeypatch.setattr(analyzer, "open_text_client", lambda: client)
    monkeypatch.setattr(analyzer.settings, "text_provider", "freellmapi")
    return complete


@pytest.mark.asyncio
async def test_short_teaching_segment_can_be_selected(model):
    model.return_value = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content='[{"title":"如何洗净米粒","start_time":0,"end_time":4.2,"summary":"淘洗后沥掉浑浊的水。"}]',
    ))])

    clips = await analyzer.ClipAnalyzer().analyze([
        {"start": 0, "end": 4.2, "text": "先用清水淘米，再把浑浊的水沥掉。"},
    ])

    assert len(clips) == 1
    assert clips[0]["duration"] == 4.2
    assert clips[0]["summary"] == "淘洗后沥掉浑浊的水。"
    model.assert_awaited_once()


@pytest.mark.asyncio
async def test_empty_clip_candidates_are_a_valid_response(model):
    model.return_value = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="[]"))])

    assert await analyzer.ClipAnalyzer().analyze([{"start": 0, "end": 2, "text": "嗯。"}]) == []
    model.assert_awaited_once()


@pytest.mark.asyncio
async def test_rate_limited_model_does_not_look_like_empty_candidates(model):
    model.side_effect = RateLimitError(
        "Fixture rate limit", response=httpx.Response(429, request=httpx.Request("POST", "https://example.test")),
        body=None,
    )

    with pytest.raises(analyzer.ClipAnalysisError, match="HTTP 429"):
        await analyzer.ClipAnalyzer().analyze([{"start": 0, "end": 4, "text": "今天介绍如何整理实验记录。"}])
    model.assert_awaited_once()
