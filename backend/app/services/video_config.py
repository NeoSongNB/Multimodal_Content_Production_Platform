"""Settings for the video analysis pipeline and its private inputs."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class VideoSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VIDEO_", env_file=".env.video.local", env_file_encoding="utf-8", extra="ignore")

    input_ttl_hours: int = Field(24, ge=1)
    deleted_keep_hours: int = Field(24, ge=1)
    max_frames: int = Field(300, ge=2, le=300)
    upload_batch_frames: int = Field(20, ge=1, le=20)
    frame_bytes: int = Field(1_000_000, ge=32_000, le=2_000_000)
    upload_bytes: int = Field(90_000_000, ge=64_000)
    max_edge: int = Field(768, ge=128, le=1536)
    scene_threshold: float = Field(0.35, gt=0, lt=1)
    interval_seconds: int = Field(30, ge=2, le=120)
    jpeg_quality: int = Field(5, ge=2, le=31)
    dhash_distance: int = Field(5, ge=0, le=64)

    window_seconds: int = Field(60, ge=15, le=300)
    vlm_provider: str = "ark"
    vlm_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    vlm_api_key: str = ""
    vlm_model: str = ""
    vlm_batch_frames: int = Field(5, ge=1, le=10)
    vlm_concurrency: int = Field(2, ge=1, le=8)
    vlm_calls_per_task: int = Field(60, ge=1, le=300)
    vlm_timeout: float = Field(60, gt=0)
    ocr_provider: str = "tesseract"
    ocr_binary: str = "tesseract"
    ocr_languages: str = "chi_sim+eng"
    ocr_concurrency: int = Field(2, ge=1, le=8)
    ocr_timeout: float = Field(12, gt=0)
    asr_mock: bool = False
    asr_concurrency: int = Field(2, ge=1, le=8)
    asr_timeout: float = Field(1200, gt=0)
    recommend_provider: str = "configured"
    recommend_calls_per_task: int = Field(120, ge=1, le=300)
    recommend_timeout: float = Field(90, gt=0)

    def upload_limits(self) -> dict:
        return self.model_dump(include={
            "max_frames", "upload_batch_frames", "frame_bytes", "upload_bytes", "max_edge",
            "scene_threshold", "interval_seconds", "jpeg_quality", "dhash_distance",
        })


@lru_cache
def get_video_settings() -> VideoSettings:
    return VideoSettings()
