from pathlib import Path
from typing import Literal

from dotenv import dotenv_values
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """应用配置，从环境变量或 .env 文件加载"""

    auth_secret: str = ""
    audio_upload_max_bytes: int = 250 * 1024 * 1024
    audio_upload_ttl_hours: int = 24

    # 素材存储设为 local 时启用开发用文件存储。默认使用私有 TOS。
    asset_storage: str = "tos"
    tos_access_key: str = ""
    tos_secret_key: str = ""
    tos_endpoint: str = ""
    tos_region: str = ""
    tos_bucket: str = ""
    asset_upload_url_seconds: int = 900
    asset_download_url_seconds: int = 300
    asset_video_max_bytes: int = 512 * 1024 * 1024
    asset_image_max_bytes: int = 20 * 1024 * 1024
    content_mock: bool = False
    content_image_api_key: str = ""
    content_image_base_url: str = ""
    content_image_model: str = ""

    # Database
    database_url: str = "postgresql+asyncpg://slice:slice_dev@localhost:5432/ai_slice"

    # Ark can supply all text and image generation in the production profile.
    model_provider: Literal["deepseek", "ark"] = "deepseek"
    ark_shared_env_file: str = ""
    ark_api_key: str = ""
    ark_image_api_key: str = ""
    ark_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    ark_text_model: str = "doubao-seed-2-1-lite-260915"
    ark_image_model: str = "doubao-seedream-5-0-flash-260915"
    ark_image_size: str = "2K"

    # DeepSeek
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"

    # Select a text backend independently of image generation and transcription.
    text_provider: Literal["deepseek", "ark", "freellmapi"] | None = None
    freellmapi_api_key: str = ""
    freellmapi_base_url: str = "http://127.0.0.1:31415/v1"
    freellmapi_model: str = "glm-4.7-flash"

    # Video transcription follows the model provider unless explicitly overridden.
    asr_provider: Literal["groq", "volcengine"] | None = None
    volc_asr_api_key: str = ""
    volc_asr_mode: Literal["flash", "standard"] = "flash"
    volc_asr_chunk_minutes: int = 25

    # Groq ASR
    groq_api_key: str = ""
    groq_asr_model: str = "whisper-large-v3-turbo"
    groq_asr_chunk_minutes: int = 25

    # 本地文件存储
    storage_dir: str = "./storage"

    # Pipeline
    temp_dir: str = "/tmp/ai-slice"

    # 服务端 FFmpeg 路径（可选，仅历史任务的时长补救需要）
    # 纯前端 FFmpeg 架构下，服务端不再切视频，留空即可
    ffmpeg_bin_dir: str = ""

    # Worker 后台协程池大小：同一时刻最多并行处理的任务数
    # 纯前端 FFmpeg 架构下服务端只做 ASR + LLM（纯网络 I/O），无 CPU 抢核
    # 真正瓶颈是 Groq / DeepSeek 的 RPM 限制，可放心调高
    celery_broker_url: str = "redis://127.0.0.1:6379/0"
    video_job_timeout_seconds: int = Field(default=3600, gt=0)

    model_config = {
        "env_file": ".env", "env_file_encoding": "utf-8", "hide_input_in_errors": True,
        "protected_namespaces": ("model_validate", "model_dump"),
    }

    @model_validator(mode="after")
    def read_shared_ark_credentials(self):
        if "ark" not in (self.model_provider, self.active_text_provider) or not self.ark_shared_env_file:
            return self
        path = Path(self.ark_shared_env_file).expanduser()
        if not path.is_file():
            raise ValueError("ARK_SHARED_ENV_FILE 指向的共享凭据文件不存在")
        values = dotenv_values(path, encoding="utf-8-sig", interpolate=False)
        self.ark_api_key = self.ark_api_key or values.get("ARK_API_KEY") or values.get("LLM_API_KEY") or ""
        self.ark_image_api_key = self.ark_image_api_key or values.get("ARK_IMAGE_API_KEY") or values.get("IMAGE_API_KEY") or ""
        self.volc_asr_api_key = self.volc_asr_api_key or values.get("VOLC_ASR_API_KEY") or ""
        return self

    @property
    def speech_provider(self):
        return self.asr_provider or ("volcengine" if self.model_provider == "ark" else "groq")

    @property
    def uses_standard_asr(self) -> bool:
        return self.speech_provider == "volcengine" and self.volc_asr_mode == "standard"

    @property
    def active_text_provider(self):
        return self.text_provider or self.model_provider

    @property
    def text_api_key(self):
        if self.active_text_provider == "freellmapi":
            return self.freellmapi_api_key
        return self.ark_api_key if self.active_text_provider == "ark" else self.deepseek_api_key

    @property
    def text_base_url(self):
        if self.active_text_provider == "freellmapi":
            return self.freellmapi_base_url
        return self.ark_base_url if self.active_text_provider == "ark" else self.deepseek_base_url

    @property
    def text_model(self):
        if self.active_text_provider == "freellmapi":
            return self.freellmapi_model
        return self.ark_text_model if self.active_text_provider == "ark" else self.deepseek_model

    @property
    def text_options(self):
        if self.active_text_provider == "freellmapi":
            return {"extra_headers": {"X-FreeLLM-Cache": "off", "X-FreeLLM-Compress": "off"}}
        return {"extra_body": {"thinking": {"type": "disabled"}}} if self.active_text_provider == "ark" else {}

    @property
    def image_api_key(self):
        if self.model_provider == "ark":
            return self.ark_image_api_key or self.ark_api_key
        return self.content_image_api_key

    @property
    def image_base_url(self):
        return self.ark_base_url if self.model_provider == "ark" else self.content_image_base_url

    @property
    def image_model(self):
        return self.ark_image_model if self.model_provider == "ark" else self.content_image_model


settings = Settings()
