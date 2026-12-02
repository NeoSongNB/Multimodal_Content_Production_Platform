"""Millisecond source coordinates and evidence-backed clip validation."""

import math
from collections import defaultdict
from typing import Literal

from pydantic import BaseModel, Field, ValidationError


def source_transcript(segments, start_ms, end_ms, provider):
    evidence = []
    for index, segment in enumerate(segments):
        if not isinstance(segment, dict):
            continue
        start, end, text = segment.get("start"), segment.get("end"), segment.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in (start, end)):
            continue
        duration = (end_ms - start_ms) / 1000
        if not 0 <= start < min(end, duration):
            continue
        start = start_ms + round(start * 1000)
        end = start_ms + round(min(end, duration) * 1000)
        if start < end:
            evidence.append({
                "id": f"asr:{index}", "modality": "asr", "start_ms": start, "end_ms": end,
                "text": text.strip(), "provider": provider,
            })
    return sorted(evidence, key=lambda item: item["start_ms"])


def fuse_video_context(evidence, start_ms, end_ms, window_ms):
    windows = defaultdict(lambda: {"transcript": [], "visual_evidence": []})
    for item in evidence:
        start = item["start_ms"]
        if not start_ms <= start < end_ms:
            continue
        end = item["end_ms"] if item["modality"] == "asr" else start + 1
        first = (start - start_ms) // window_ms
        last = (min(end, end_ms) - 1 - start_ms) // window_ms
        for index in range(first, last + 1):
            key = "transcript" if item["modality"] == "asr" else "visual_evidence"
            windows[index][key].append(item)

    timeline = []
    for index, items in sorted(windows.items()):
        start = start_ms + index * window_ms
        modalities = sorted({item["modality"] for group in items.values() for item in group})
        timeline.append({
            "start_ms": start, "end_ms": min(start + window_ms, end_ms), **items,
            "modalities": modalities, "coverage": "sampled" if items["visual_evidence"] else "transcript",
        })
    return timeline


def evidence_batches(timeline, char_budget=7500):
    seen = set()
    batch = []
    chars = 0
    for window in timeline:
        members = sorted(window["transcript"] + window["visual_evidence"], key=lambda item: item["start_ms"])
        for member in members:
            if member["id"] in seen:
                continue
            seen.add(member["id"])
            evidence = {**member}
            for field in ("text", "description"):
                if field in evidence:
                    evidence[field] = evidence[field][:1200]
            for field in ("objects", "actions"):
                if field in evidence:
                    evidence[field] = [value[:100] for value in evidence[field][:10]]
            cost = len(str(evidence))
            if batch and (chars + cost > char_budget or len(batch) >= 40):
                yield batch
                batch = batch[-2:]
                chars = sum(len(str(item)) for item in batch)
            batch.append(evidence)
            chars += cost
    if batch:
        yield batch


class ProposedClip(BaseModel):
    start_time: float = Field(ge=0, allow_inf_nan=False, strict=True)
    end_time: float = Field(gt=0, allow_inf_nan=False, strict=True)
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(min_length=1, max_length=2200)
    type: str = Field(min_length=1, max_length=50)
    virality_score: int = Field(ge=0, le=10, strict=True)
    tags: list[str] = Field(max_length=30)
    recommendation_reason: str = Field(min_length=1, max_length=1000)
    evidence_ids: list[str] = Field(min_length=1, max_length=40)
    modalities: list[Literal["asr", "ocr", "vlm"]] = Field(min_length=1, max_length=3)


def validate_plans(plans, evidence, start_ms, end_ms):
    by_id = {item["id"]: item for item in evidence}
    accepted = []
    for raw in plans:
        try:
            plan = ProposedClip.model_validate(raw)
        except ValidationError:
            continue
        if not start_ms / 1000 <= plan.start_time < plan.end_time <= end_ms / 1000:
            continue
        start, end = round(plan.start_time * 1000), round(plan.end_time * 1000)
        ids = list(dict.fromkeys(plan.evidence_ids))
        if not start_ms <= start < end <= end_ms or not set(ids) <= by_id.keys():
            continue
        if any(not getattr(plan, field).strip() for field in ("title", "summary", "type", "recommendation_reason")):
            continue
        cited = [by_id[key] for key in ids]
        modalities = sorted({item["modality"] for item in cited})
        if sorted(set(plan.modalities)) != modalities:
            continue
        # Visual evidence is a point; coverage limits describe sampling, not the exact end of an action.
        if any(
            not (item["start_ms"] < end and item["end_ms"] > start)
            if item["modality"] == "asr" else not (start <= item["start_ms"] < end)
            for item in cited
        ):
            continue
        if all(item["modality"] == "asr" for item in cited):
            # Align only to cited utterances. Visual-only plans keep the model's validated source time.
            start = min(item["start_ms"] for item in cited)
            end = max(item["end_ms"] for item in cited)
        else:
            # A nearby sampled scene boundary can refine the cut without dropping cited evidence.
            nearby = [item["start_ms"] for item in evidence if item.get("sample_reason") == "scene"]
            left = [point for point in nearby if start - 350 <= point <= start]
            right = [point for point in nearby if end <= point <= end + 350]
            start = max(left, default=start)
            end = min(right, default=end)
        accepted.append({
            **plan.model_dump(), "start_time": start / 1000, "end_time": end / 1000,
            "evidence_ids": ids, "modalities": modalities,
            "tags": list(dict.fromkeys(tag.strip()[:60] for tag in plan.tags if tag.strip())),
        })
    return accepted
