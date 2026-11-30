"""Timestamped speech transcription for Doubao Voice and Groq Whisper."""

import asyncio
import base64
import logging
import os
import subprocess
from abc import ABC, abstractmethod
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx

from app.config import settings
from app.services.ffmpeg_tools import require_command

logger = logging.getLogger(__name__)

def _get_audio_duration(audio_path: str) -> float:
    """Read audio duration in seconds via ffprobe."""
    ffprobe_bin = require_command("ffprobe", "detect audio duration")
    cmd = [
        ffprobe_bin,
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        audio_path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe failed to read audio duration: {result.stderr}")
    return float(result.stdout.strip())


def _split_audio(
    audio_path: str,
    chunk_seconds: int,
    known_duration: float | None = None,
    chunk_dir: str | None = None,
) -> list[tuple[str, float]]:
    """
    Split long audio into multiple chunks.

    Returns:
        [(chunk_path, offset_seconds), ...]
    """
    duration = known_duration if known_duration and known_duration > 0 else _get_audio_duration(audio_path)
    if duration <= chunk_seconds:
        return [(audio_path, 0.0)]

    ffmpeg_bin = require_command(
        "ffmpeg",
        "split audio for cloud ASR",
    )

    base, ext = os.path.splitext(audio_path)
    if chunk_dir:
        base = os.path.join(chunk_dir, os.path.basename(base))
    chunks: list[tuple[str, float]] = []
    start = 0.0

    while start < duration:
        chunk_idx = len(chunks)
        chunk_path = f"{base}_chunk{chunk_idx:03d}{ext}"
        end = min(start + chunk_seconds, duration)

        cmd = [
            ffmpeg_bin,
            "-y",
            "-ss",
            str(start),
            "-to",
            str(end),
            "-i",
            audio_path,
            "-c",
            "copy",
            chunk_path,
        ]
        subprocess.run(cmd, check=True, capture_output=True)
        chunks.append((chunk_path, start))
        logger.info("Audio chunk %s: %.0fs -> %.0fs -> %s", chunk_idx, start, end, chunk_path)
        start = end

    logger.info("Split audio into %s chunks (total %.0fs)", len(chunks), duration)
    return chunks


class BaseTranscriber(ABC):
    """Base transcriber."""

    @abstractmethod
    async def transcribe(
        self,
        audio_path: str,
        audio_duration: float | None = None,
    ) -> list[dict]:
        """Return timestamped transcript segments."""


class GroqASRTranscriber(BaseTranscriber):
    """Use Groq Whisper transcription with segment timestamps."""

    TRANSCRIPTION_URL = "https://api.groq.com/openai/v1/audio/transcriptions"

    def __init__(self):
        self.model = settings.groq_asr_model
        logger.info("GroqASRTranscriber initialized: model=%s", self.model)

    def _get_api_key(self) -> str:
        api_key = settings.groq_api_key.strip()
        if not api_key:
            raise RuntimeError("未配置 Groq API Key。请在 .env 中设置 GROQ_API_KEY。")
        return api_key

    async def _transcribe_single(self, audio_path: str) -> list[dict]:
        api_key = self._get_api_key()

        file_size_mb = os.path.getsize(audio_path) / 1024 / 1024
        logger.info(
            "Groq ASR uploading %.1f MB audio: %s, model=%s",
            file_size_mb,
            os.path.basename(audio_path),
            self.model,
        )

        with open(audio_path, "rb") as file_obj:
            audio_data = file_obj.read()

        data = {
            "model": self.model,
            "response_format": "verbose_json",
            "timestamp_granularities[]": "segment",
        }
        headers = {"Authorization": f"Bearer {api_key}"}

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(60.0, read=600.0, write=600.0)
        ) as client:
            response = await client.post(
                self.TRANSCRIPTION_URL,
                data=data,
                files={"file": (os.path.basename(audio_path), audio_data, "audio/mpeg")},
                headers=headers,
            )

        if response.status_code != 200:
            error_detail = response.text[:500]
            logger.error(
                "Groq ASR HTTP error: status_code=%s, body=%s",
                response.status_code,
                error_detail,
            )
            raise RuntimeError(f"Groq ASR request failed (HTTP {response.status_code}): {error_detail}")

        payload = response.json()
        segments = payload.get("segments") or []
        result = []
        for segment in segments:
            text = segment.get("text", "").strip()
            if not text:
                continue
            result.append(
                {
                    "start": float(segment.get("start", 0.0)),
                    "end": float(segment.get("end", 0.0)),
                    "text": text,
                }
            )

        logger.info("Groq ASR chunk transcribed: %s segments", len(result))
        return result

    async def transcribe(
        self,
        audio_path: str,
        audio_duration: float | None = None,
    ) -> list[dict]:
        chunk_minutes = max(1, settings.groq_asr_chunk_minutes)
        chunk_seconds = chunk_minutes * 60
        if audio_duration:
            logger.info("Groq ASR using known audio duration from task metadata: %.1fs", audio_duration)

        all_segments = []
        with TemporaryDirectory(prefix="slice-asr-") as chunk_dir:
            chunks = await asyncio.to_thread(_split_audio, audio_path, chunk_seconds, audio_duration, chunk_dir)
            logger.info("Audio split into %s chunk(s) for Groq ASR", len(chunks))
            for index, (chunk_path, offset) in enumerate(chunks, start=1):
                logger.info("Groq transcribing chunk %s/%s (offset=%.0fs)", index, len(chunks), offset)
                for attempt in range(3):
                    try:
                        segments = await self._transcribe_single(chunk_path)
                        break
                    except (httpx.TimeoutException, httpx.NetworkError):
                        if attempt == 2:
                            raise
                        await asyncio.sleep(2 ** attempt)

                for seg in segments:
                    seg["start"] += offset
                    seg["end"] += offset
                all_segments.extend(segments)

        all_segments.sort(key=lambda item: item["start"])
        logger.info("Groq ASR total: %s segments from %s", len(all_segments), audio_path)
        return all_segments


class DoubaoASRTranscriber(BaseTranscriber):
    TRANSCRIPTION_URL = "https://openspeech.bytedance.com/api/v3/auc/bigmodel/recognize/flash"
    RESOURCE_ID = "volc.bigasr.auc_turbo"

    async def _transcribe_chunk(self, client, path, api_key):
        audio = Path(path)
        if audio.stat().st_size >= 100_000_000:
            raise RuntimeError("豆包语音识别单段音频需要小于 100 MB")
        binary = await asyncio.to_thread(audio.read_bytes)
        audio_format = audio.suffix.lower().lstrip(".")
        if audio_format not in {"mp3", "wav", "m4a", "aac", "ogg", "opus"}:
            raise RuntimeError("不支持该音频文件格式")
        response = await client.post(
            self.TRANSCRIPTION_URL,
            headers={
                "X-Api-Key": api_key, "X-Api-Resource-Id": self.RESOURCE_ID,
                "X-Api-Request-Id": str(uuid4()), "X-Api-Sequence": "-1",
            },
            json={
                "audio": {
                    "data": base64.b64encode(binary).decode("ascii"),
                    "format": "ogg" if audio_format == "opus" else audio_format,
                },
                "request": {"model_name": "bigmodel", "show_utterances": True},
            },
        )
        status = response.headers.get("X-Api-Status-Code", "")
        if status == "20000003" and response.is_success:
            return []
        if not response.is_success or status != "20000000":
            code = status if status.isascii() and status.isdigit() and len(status) == 8 else "unknown"
            raise RuntimeError(f"豆包语音识别失败（HTTP {response.status_code}，服务码 {code}）")
        segments = []
        for utterance in response.json().get("result", {}).get("utterances", []):
            text = utterance["text"].strip()
            if text:
                segments.append({
                    "start": utterance["start_time"] / 1000,
                    "end": utterance["end_time"] / 1000,
                    "text": text,
                })
        return segments

    async def transcribe(self, audio_path: str, audio_duration: float | None = None) -> list[dict]:
        key = settings.volc_asr_api_key.strip()
        if not key:
            raise RuntimeError("请配置豆包语音 VOLC_ASR_API_KEY")
        chunk_seconds = min(110, max(1, settings.volc_asr_chunk_minutes)) * 60
        segments = []
        with TemporaryDirectory(prefix="slice-asr-") as chunk_dir:
            chunks = await asyncio.to_thread(_split_audio, audio_path, chunk_seconds, audio_duration, chunk_dir)
            async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=15)) as client:
                for filename, offset in chunks:
                    for segment in await self._transcribe_chunk(client, filename, key):
                        segments.append({
                            **segment, "start": segment["start"] + offset, "end": segment["end"] + offset,
                        })
        return sorted(segments, key=lambda item: item["start"])


def get_transcriber() -> BaseTranscriber:
    if settings.speech_provider == "volcengine":
        return DoubaoASRTranscriber()
    return GroqASRTranscriber()
