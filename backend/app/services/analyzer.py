"""使用配置的文本模型从转录内容生成切片。"""

import asyncio
import bisect
import json
import logging
import re
from math import isfinite

from openai import RateLimitError

from app.config import settings
from app.services.text_client import open_text_client

logger = logging.getLogger(__name__)

_CLIP_PROMPT = """根据下面带时间轴的视频转录，推荐可以独立观看的片段。

## 转录（时间单位：秒）
{transcript}

## 选段原则
- 依据转录实际内容选择完整的主题、讲解、演示、问答或叙事段落。按表达自然开始和结束的位置切分，保留理解所需的上下文。
- 时长由内容决定。简短但完整的内容也值得保留，较长内容可以在自然的主题边界分段。
- 从转录中选择真实的分句开始及结束时间。片段尽量不重叠，标题、摘要、类型、标签和文案必须与转录相符。
- 只有没有任何足以独立理解的内容时才输出空数组。

## 输出
只输出 JSON 数组。下方时间仅用于说明格式，实际输出必须使用转录中的时间。
[
  {{
    "title": "概括片段内容的标题",
    "start_time": 12.4,
    "end_time": 46.8,
    "tags": ["片段主题"],
    "type": "片段内容类型",
    "summary": "根据转录概括片段内容",
    "virality_score": 7,
    "suggested_caption": "可用于发布的文案"
  }}
]"""


class ClipAnalysisError(RuntimeError):
    """片段分析请求失败，可将消息展示给用户。"""


class ClipAnalyzer:
    """从带时间戳的转录生成片段方案。"""

    MAX_TOKENS_PER_BATCH = 6000
    MAX_RETRIES = 3
    DEDUP_OVERLAP_RATIO = 0.3

    def __init__(self):
        self.client = open_text_client()
        self.model = settings.text_model

    async def analyze(self, transcript: list[dict]) -> list[dict]:
        """分段分析转录文本，返回切片方案"""
        batches = self._split_transcript(transcript)
        logger.info(f"Split transcript into {len(batches)} batches for analysis")

        all_clips = []
        clip_id_counter = 1
        failed_batches = []
        first_error = None

        for i, batch in enumerate(batches):
            try:
                batch_clips = await self._analyze_batch_with_retry(i, len(batches), batch)
            except ClipAnalysisError as error:
                failed_batches.append(i + 1)
                if first_error is None:
                    first_error = error
                continue

            # 更新 clip_id
            for clip in batch_clips:
                if not isinstance(clip, dict):
                    continue
                times = (clip.get("start_time"), clip.get("end_time"))
                if any(type(value) not in (int, float) or not isfinite(value) for value in times):
                    continue
                score = clip.get("virality_score")
                clip["virality_score"] = min(10, max(0, int(score))) if type(score) in (int, float) and isfinite(score) else 5
                for field, limit in (("title", 200), ("summary", 10000), ("type", 50), ("suggested_caption", 10000)):
                    value = clip.get(field)
                    clip[field] = value.strip()[:limit] if isinstance(value, str) else ""
                clip["title"] = clip["title"] or f"切片 {clip_id_counter}"
                tags = clip.get("tags")
                clip["tags"] = list(dict.fromkeys(
                    tag.strip()[:60] for tag in tags if isinstance(tag, str) and tag.strip()
                ))[:30] if isinstance(tags, list) else []
                clip["clip_id"] = clip_id_counter
                clip_id_counter += 1
                all_clips.append(clip)

        if failed_batches:
            logger.warning(
                f"Failed batches: {failed_batches} out of {len(batches)} total"
            )

        # 校验并对齐 LLM 返回的时间到转录 segment 边界
        before_align = len(all_clips)
        all_clips = self._align_to_transcript(all_clips, transcript)
        if len(all_clips) < before_align:
            logger.warning(
                f"Alignment dropped {before_align - len(all_clips)} invalid clips"
            )

        # 按 virality_score 降序排列
        all_clips.sort(key=lambda x: x.get("virality_score", 0), reverse=True)

        all_clips = self._deduplicate(all_clips)
        if not all_clips and first_error is not None:
            raise first_error

        logger.info(f"Total clips found: {len(all_clips)}")
        return all_clips

    async def _analyze_batch_with_retry(
        self, batch_idx: int, total_batches: int, batch: list[dict]
    ) -> list[dict]:
        """区分无候选片段与请求失败。"""
        prompt = _CLIP_PROMPT.format(transcript=self._format_transcript(batch))
        max_attempts = self.MAX_RETRIES if settings.active_text_provider == "deepseek" else 1
        last_error = None
        for attempt in range(1, max_attempts + 1):
            try:
                logger.info(
                    "Analyzing batch %d/%d (attempt %d/%d, segments=%d)",
                    batch_idx + 1, total_batches, attempt, max_attempts, len(batch),
                )
                response = await self.client.chat.completions.create(
                    model=self.model,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.3,
                    timeout=120,
                    **settings.text_options,
                )
                return self._parse_response(response.choices[0].message.content or "")
            except Exception as error:
                last_error = error
                logger.warning("Batch %d attempt %d failed: %s", batch_idx + 1, attempt, type(error).__name__)
                if attempt < max_attempts:
                    await asyncio.sleep(3 * attempt)

        if isinstance(last_error, RateLimitError):
            raise ClipAnalysisError("片段分析模型请求受限（HTTP 429），请稍后重试。") from None
        raise ClipAnalysisError("片段分析模型请求失败或返回格式异常，请检查模型配置后重试。") from None

    def _split_transcript(self, transcript: list[dict]) -> list[list[dict]]:
        """按 Token 预算分批"""
        batches, current_batch, current_tokens = [], [], 0

        for seg in transcript:
            # 中文约 1.5 字符 = 1 token
            seg_tokens = len(seg["text"]) / 1.5
            if current_tokens + seg_tokens > self.MAX_TOKENS_PER_BATCH and current_batch:
                batches.append(current_batch)
                current_batch, current_tokens = [], 0
            current_batch.append(seg)
            current_tokens += seg_tokens

        if current_batch:
            batches.append(current_batch)

        return batches

    def _format_transcript(self, segments: list[dict]) -> str:
        """格式化转录文本为带时间轴的字符串（直接使用秒数，避免 LLM 换算误差）"""
        lines = []
        for seg in segments:
            lines.append(f"[{seg['start']:.1f}s → {seg['end']:.1f}s] {seg['text']}")
        return "\n".join(lines)

    def _parse_response(self, content: str) -> list[dict]:
        """解析模型输出的候选片段数组，包括合法的空数组。"""
        content = content.strip()
        if content.startswith("```"):
            content = re.sub(r"^```(?:json)?\s*", "", content)
            content = re.sub(r"\s*```$", "", content)

        try:
            result = json.loads(content)
        except json.JSONDecodeError:
            match = re.search(r"\[.*\]", content, re.DOTALL)
            if match is None:
                raise ValueError("Expected a JSON array of clip candidates") from None
            result = json.loads(match.group())

        if not isinstance(result, list):
            raise ValueError("Expected a JSON array of clip candidates")
        return result

    def _deduplicate(self, clips: list[dict]) -> list[dict]:
        """去重：时间段重叠超过阈值的保留高分项（按两个片段的时长分别计算）"""
        if not clips:
            return clips

        threshold = self.DEDUP_OVERLAP_RATIO
        result = [clips[0]]
        for clip in clips[1:]:
            overlap = False
            clip_dur = clip["end_time"] - clip["start_time"]
            for existing in result:
                overlap_start = max(clip["start_time"], existing["start_time"])
                overlap_end = min(clip["end_time"], existing["end_time"])
                if overlap_end > overlap_start:
                    overlap_duration = overlap_end - overlap_start
                    existing_dur = existing["end_time"] - existing["start_time"]
                    # 双向：任一方重叠比例超阈值即视为重复
                    ratio = max(
                        overlap_duration / clip_dur if clip_dur > 0 else 0,
                        overlap_duration / existing_dur if existing_dur > 0 else 0,
                    )
                    if ratio > threshold:
                        overlap = True
                        break
            if not overlap:
                result.append(clip)

        return result

    def _align_to_transcript(
        self, clips: list[dict], transcript: list[dict]
    ) -> list[dict]:
        """将 LLM 返回的时间范围对齐到实际转录 segment 边界，过滤无效片段"""
        if not transcript or not clips:
            return clips

        seg_starts = sorted(s["start"] for s in transcript)
        seg_ends = sorted(s["end"] for s in transcript)
        min_time = seg_starts[0]
        max_time = seg_ends[-1]

        aligned = []
        for clip in clips:
            start = clip.get("start_time")
            end = clip.get("end_time")

            # 跳过缺失或明显异常的时间字段
            if start is None or end is None or end <= start:
                logger.warning(
                    f"Dropping clip '{clip.get('title', '?')}': "
                    f"invalid time range ({start} → {end})"
                )
                continue

            # 裁切到转录文本的合法时间范围
            start = max(min_time, start)
            end = min(max_time, end)

            if end <= start:
                logger.warning(
                    f"Dropping clip '{clip.get('title', '?')}': "
                    f"time range out of transcript bounds"
                )
                continue

            # 对齐 start_time 到最近的 segment 起始点
            idx = bisect.bisect_right(seg_starts, start) - 1
            idx = max(0, idx)
            clip["start_time"] = seg_starts[idx]

            # 对齐 end_time 到最近的 segment 结束点
            idx = bisect.bisect_left(seg_ends, end)
            idx = min(idx, len(seg_ends) - 1)
            clip["end_time"] = seg_ends[idx]

            # 重新计算时长
            clip["duration"] = clip["end_time"] - clip["start_time"]

            aligned.append(clip)

        return aligned
