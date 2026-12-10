"""Create the OpenAI-compatible client shared by the text workflows."""

from openai import AsyncOpenAI

from app.config import settings


def open_text_client(**options) -> AsyncOpenAI:
    options.setdefault("max_retries", 2 if settings.active_text_provider == "deepseek" else 0)
    return AsyncOpenAI(
        api_key=settings.text_api_key,
        base_url=settings.text_base_url,
        **options,
    )
