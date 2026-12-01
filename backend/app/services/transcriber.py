"""Timestamped speech transcription for Doubao Voice and Groq Whisper."""

import asyncio
import base64
import logging
import os
import subprocess
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app.assets.storage import get_tos_storage, storage_call
from app.config import settings
from app.services.ffmpeg_tools import require_command

logger = logging.getLogger(__name__)
TranscriptionProgress = Callable[[str], Awaitable[None]]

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
        *,
        on_progress: TranscriptionProgress | None = None,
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
        *,
        on_progress: TranscriptionProgress | None = None,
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
                if on_progress:
                    await on_progress(f"正在转录音频（第 {index}/{len(chunks)} 段）")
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


class TranscriptionError(RuntimeError):
    """A safe, user-facing transcription failure."""


def _doubao_segments(response: httpx.Response) -> list[dict]:
    segments = []
    result = response.json().get("result") or {}
    for utterance in result.get("utterances") or []:
        text = utterance["text"].strip()
        if text:
            segments.append({
                "start": utterance["start_time"] / 1000,
                "end": utterance["end_time"] / 1000,
                "text": text,
            })
    return segments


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
        return _doubao_segments(response)

    async def transcribe(
        self, audio_path: str, audio_duration: float | None = None, *,
        on_progress: TranscriptionProgress | None = None,
    ) -> list[dict]:
        key = settings.volc_asr_api_key.strip()
        if not key:
            raise RuntimeError("请配置豆包语音 VOLC_ASR_API_KEY")
        chunk_seconds = min(110, max(1, settings.volc_asr_chunk_minutes)) * 60
        segments = []
        with TemporaryDirectory(prefix="slice-asr-") as chunk_dir:
            chunks = await asyncio.to_thread(_split_audio, audio_path, chunk_seconds, audio_duration, chunk_dir)
            async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=15)) as client:
                for index, (filename, offset) in enumerate(chunks, start=1):
                    if on_progress:
                        await on_progress(f"正在转录音频（第 {index}/{len(chunks)} 段）")
                    for segment in await self._transcribe_chunk(client, filename, key):
                        segments.append({
                            **segment, "start": segment["start"] + offset, "end": segment["end"] + offset,
                        })
        return sorted(segments, key=lambda item: item["start"])


class DoubaoStandardTranscriber(BaseTranscriber):
    BASE_URL = "https://openspeech.bytedance.com/api/v3/auc/bigmodel"
    RESOURCE_ID = "volc.seedasr.auc"
    QUERY_TIMEOUT_SECONDS = 900
    QUERY_INTERVAL_SECONDS = 10
    AUDIO_TYPES = {"mp3": "audio/mpeg", "wav": "audio/wav", "ogg": "audio/ogg"}

    @staticmethod
    def _check_response(response: httpx.Response, phase: str, accepted: set[str]) -> str:
        code = response.headers.get("X-Api-Status-Code", "")
        if response.is_success and code in accepted:
            return code
        code = code if code.isascii() and code.isdigit() and len(code) == 8 else "unknown"
        raise TranscriptionError(f"豆包标准版{phase}失败（HTTP {response.status_code}，服务码 {code}）")

    async def _recognize(
        self, client, key: str, url: str, audio_format: str, on_progress: TranscriptionProgress | None = None,
    ) -> list[dict]:
        headers = {
            "X-Api-Key": key, "X-Api-Resource-Id": self.RESOURCE_ID,
            "X-Api-Request-Id": str(uuid4()),
        }
        response = await client.post(
            f"{self.BASE_URL}/submit",
            headers={**headers, "X-Api-Sequence": "-1"},
            json={
                "user": {"uid": "project-a"},
                "audio": {"url": url, "format": audio_format},
                "request": {"model_name": "bigmodel", "show_utterances": True},
            },
        )
        self._check_response(response, "提交", {"20000000"})
        headers["X-Api-Request-Id"] = response.headers.get("X-Api-Request-Id") or headers["X-Api-Request-Id"]
        if on_progress:
            await on_progress("豆包已接收任务，正在等待识别状态")
        pending_status = {
            "20000001": "豆包正在识别音频",
            "20000002": "豆包语音服务正在排队",
        }
        previous_code = None
        try:
            async with asyncio.timeout(self.QUERY_TIMEOUT_SECONDS):
                while True:
                    await asyncio.sleep(self.QUERY_INTERVAL_SECONDS)
                    response = await client.post(f"{self.BASE_URL}/query", headers=headers, json={})
                    code = self._check_response(response, "查询", {"20000000", "20000003", *pending_status})
                    if code == "20000000":
                        return _doubao_segments(response)
                    if code == "20000003":
                        return []
                    if on_progress and code != previous_code:
                        await on_progress(pending_status[code])
                    previous_code = code
        except TimeoutError:
            raise TranscriptionError("豆包标准版查询超时，请检查任务后手动重试") from None

    async def _transcribe_chunk(
        self, client, storage, audio: Path, key: str, on_progress: TranscriptionProgress | None = None,
    ) -> list[dict]:
        audio_format = audio.suffix.lower().lstrip(".")
        if audio_format not in self.AUDIO_TYPES:
            raise TranscriptionError("豆包标准版仅支持 MP3、WAV 和 OGG 音频")
        if not 0 < audio.stat().st_size <= 512 * 1024 * 1024:
            raise TranscriptionError("豆包标准版单段音频必须非空且不超过 512 MB")

        if on_progress:
            await on_progress("正在上传待转录音频")
        object_key = f"asr-staging/{uuid4().hex}.{audio_format}"
        upload = asyncio.create_task(storage_call(storage.put, object_key, audio, self.AUDIO_TYPES[audio_format]))
        try:
            await asyncio.shield(upload)
            url = await storage_call(storage.sign_get, object_key, self.QUERY_TIMEOUT_SECONDS + 120)
            endpoint = urlsplit(url)
            if endpoint.scheme != "https" or not endpoint.hostname:
                raise TranscriptionError("豆包标准版需要公网 HTTPS TOS 地址")
            if on_progress:
                await on_progress("正在提交豆包转录任务")
            return await self._recognize(client, key, url, audio_format, on_progress)
        except asyncio.CancelledError:
            await asyncio.gather(upload, return_exceptions=True)
            raise
        except HTTPException:
            raise TranscriptionError("豆包标准版临时音频存储不可用，请检查 TOS 配置") from None
        except httpx.RequestError:
            raise TranscriptionError("豆包标准版请求失败，请检查网络和服务状态") from None
        finally:
            try:
                await storage_call(storage.delete, object_key)
            except HTTPException:
                logger.warning("TOS ASR staging cleanup failed for %s", object_key)

    async def transcribe(
        self, audio_path: str, audio_duration: float | None = None, *,
        on_progress: TranscriptionProgress | None = None,
    ) -> list[dict]:
        key = settings.volc_asr_api_key.strip()
        if not key:
            raise TranscriptionError("请配置豆包语音 VOLC_ASR_API_KEY")
        try:
            storage = get_tos_storage()
        except HTTPException:
            raise TranscriptionError("豆包标准版需要在 .env 配置私有 TOS 的 TOS_* 参数") from None
        chunk_seconds = min(299, max(1, settings.volc_asr_chunk_minutes)) * 60
        segments = []
        with TemporaryDirectory(prefix="slice-asr-") as chunk_dir:
            chunks = await asyncio.to_thread(_split_audio, audio_path, chunk_seconds, audio_duration, chunk_dir)
            async with httpx.AsyncClient(timeout=httpx.Timeout(30, connect=10), follow_redirects=False) as client:
                for index, (filename, offset) in enumerate(chunks, start=1):
                    async def report(message: str, chunk_index: int = index) -> None:
                        if on_progress:
                            label = f"第 {chunk_index}/{len(chunks)} 段 · {message}" if len(chunks) > 1 else message
                            await on_progress(label)

                    for entry in await self._transcribe_chunk(client, storage, Path(filename), key, report):
                        segments.append({
                            **entry, "start": entry["start"] + offset, "end": entry["end"] + offset,
                        })
        return sorted(segments, key=lambda item: item["start"])


def get_transcriber() -> BaseTranscriber:
    if settings.uses_standard_asr:
        return DoubaoStandardTranscriber()
    if settings.speech_provider == "volcengine":
        return DoubaoASRTranscriber()
    return GroqASRTranscriber()
