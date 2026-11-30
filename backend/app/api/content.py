import asyncio
import hashlib
import json
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import Field
from sqlalchemy import func, select

from app.api.assets import Assets
from app.assets.models import Asset, now
from app.assets.storage import get_storage
from app.content.asset_output import stored_image
from app.content.context import load_clip_context
from app.content.models import ContentAction, ContentArticle, ContentRun, GeneratedImage
from app.content.runtime import ACTIVE_STATUSES, expire_interrupted, launch, validate_provider_config
from app.content.state import ArticleLength, Review
from app.content.workflow import validate_review
from app.assets.schemas import Input

router = APIRouter(prefix="/api/v1/content-workflows", tags=["content-workflows"])
IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]


class CreateContent(Input):
    topic_direction: str = Field(min_length=1, max_length=300)
    topic_count: int = Field(default=5, ge=1, le=12)
    article_length: ArticleLength = Field(default_factory=ArticleLength)
    image_count: int = Field(default=3, ge=1, le=6)
    target_platform: str = Field(default="小红书", max_length=50)
    article_tone: str = Field(default="", max_length=200)
    video_task_id: UUID | None = None
    clip_ids: list[UUID] = Field(default_factory=list, max_length=20)
    reference_asset_ids: list[UUID] = Field(default_factory=list, max_length=12)


class RetryItems(Input):
    image_item_ids: list[UUID] = Field(default_factory=list, max_length=6)


async def owned_run(assets, run_id, *, lock=False):
    query = select(ContentRun).where(ContentRun.id == run_id, ContentRun.owner_id == assets.owner)
    if lock:
        query = query.with_for_update()
    run = await assets.db.scalar(query)
    if run is None:
        raise HTTPException(404, "图文工作流不存在")
    return run


def view(run):
    return {
        "workflow_id": run.id, "topic_direction": run.request["topic_direction"], "status": run.status,
        "created_at": run.created_at,
        **{key: run.state[key] for key in ("topic_round", "article_version", "selected_topic", "failed_node", "error")
           if key in run.state},
    }


@router.post("", status_code=202)
async def create_content(data: CreateContent, assets: Assets, key: IdempotencyKey):
    fingerprint = hashlib.sha256(data.model_dump_json().encode()).hexdigest()
    await assets.lock_owner()
    existing = await assets.db.scalar(select(ContentRun).where(
        ContentRun.owner_id == assets.owner, ContentRun.create_key == key,
    ))
    if existing:
        if existing.create_fingerprint != fingerprint:
            raise HTTPException(409, "该幂等键已用于另一条创作请求")
        return view(existing)

    try:
        context = await load_clip_context(assets.db, assets.owner, data.video_task_id, data.clip_ids)
    except LookupError:
        raise HTTPException(404, "视频片段不存在或不可访问") from None
    reference_assets = await assets.references(data.reference_asset_ids)
    validate_provider_config()
    request = data.model_dump(exclude={"video_task_id", "clip_ids", "reference_asset_ids"})
    request.update(context=[{**clip, "summary": clip["summary"][:700]} for clip in context], reference_assets=reference_assets)
    if request["article_length"]["max_words"] > 4000:
        raise HTTPException(422, "文章长度上限为 4000 字")
    run = ContentRun(
        id=uuid4(), owner_id=assets.owner, create_key=key, create_fingerprint=fingerprint,
        request=request, state={}, status="generating_topics", execution_id=uuid4(), execution_started_at=now(),
    )
    assets.db.add(run)
    await assets.db.commit()
    launch(run.id, run.execution_id, "create", request)
    return view(run)


@router.get("")
async def list_content(assets: Assets, page: Annotated[int, Query(ge=1, le=10000)] = 1,
                       page_size: Annotated[int, Query(ge=1, le=100)] = 20):
    query = select(ContentRun).where(ContentRun.owner_id == assets.owner)
    total = await assets.db.scalar(select(func.count()).select_from(query.subquery()))
    runs = await assets.db.scalars(
        query.order_by(ContentRun.created_at.desc(), ContentRun.id.desc()).limit(page_size).offset((page - 1) * page_size)
    )
    return {"items": [view(run) for run in runs], "total": total, "page_size": page_size}


@router.get("/{workflow_id}")
async def content_detail(workflow_id: UUID, assets: Assets):
    run = await owned_run(assets, workflow_id)
    await expire_interrupted(assets.db, run)
    return view(run)


@router.get("/{workflow_id}/topics")
async def topics(workflow_id: UUID, assets: Assets):
    run = await owned_run(assets, workflow_id)
    return {"topic_round": run.state.get("topic_round", 0), "topic_candidates": run.state.get("topic_candidates", [])}


@router.get("/{workflow_id}/article")
async def article(workflow_id: UUID, assets: Assets, version: Annotated[int | None, Query(ge=1)] = None):
    run = await owned_run(assets, workflow_id)
    wanted = version or run.state.get("article_version")
    row = await assets.db.scalar(select(ContentArticle).where(
        ContentArticle.workflow_id == workflow_id, ContentArticle.version == wanted,
    ))
    if row is None:
        raise HTTPException(404, "文章版本不存在")
    return {"article_version": row.version, "content": row.body}


@router.get("/{workflow_id}/outputs")
async def outputs(workflow_id: UUID, assets: Assets):
    run = await owned_run(assets, workflow_id)
    rows = (await assets.db.execute(
        select(GeneratedImage, Asset.status).outerjoin(Asset, GeneratedImage.asset_id == Asset.id)
        .where(GeneratedImage.workflow_id == workflow_id).order_by(GeneratedImage.image_index)
    )).all()
    images = []
    for item, asset_status in rows:
        data = stored_image(item)
        if asset_status != "active":
            data.pop("asset_id", None)
        if run.status == "cancelled" and item.asset_id is None:
            data["status"] = "cancelled"
        images.append(data)
    return {"image_generation_items": images}


@router.get("/{workflow_id}/history")
async def history(workflow_id: UUID, assets: Assets):
    await owned_run(assets, workflow_id)
    actions = await assets.db.scalars(select(ContentAction).where(
        ContentAction.workflow_id == workflow_id, ContentAction.kind == "review",
    ).order_by(ContentAction.created_at, ContentAction.id))
    return [{"id": act.id, "created_at": act.created_at, **act.data} for act in actions]


async def existing_action(assets, run_id, key, kind, payload):
    old = await assets.db.scalar(select(ContentAction).where(
        ContentAction.workflow_id == run_id, ContentAction.action_key == key,
    ))
    if old and (old.kind != kind or old.data != payload):
        raise HTTPException(409, "该幂等键已用于其他工作流操作")
    return old


async def begin_action(assets, run, key, kind, payload, status):
    action = ContentAction(id=uuid4(), workflow_id=run.id, action_key=key, kind=kind, data=payload)
    assets.db.add(action)
    run.status, run.execution_id, run.execution_started_at = status, action.id, now()
    await assets.db.commit()
    return action


async def submit_review(assets, workflow_id, data: Review, key, events=None):
    run = await owned_run(assets, workflow_id, lock=True)
    review = data.model_dump()
    if await existing_action(assets, run.id, key, "review", review):
        if events is not None:
            events.put_nowait({"type": "done"})
        return view(run)
    if run.status != data.stage + "_pending":
        raise HTTPException(409, "当前工作流不在该审核阶段")
    try:
        validate_review(review, {**run.state, "stage": data.stage})
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    validate_provider_config()
    if data.stage == "topic_review":
        status = "writing_article" if data.action == "approve" else "regenerating_topics"
    else:
        if data.action == "approve":
            get_storage()
        status = "extracting_visuals" if data.action == "approve" else "rewriting_article"
    action = await begin_action(assets, run, key, "review", review, status)
    launch(run.id, action.id, "review", review, events)
    return view(run)


@router.post("/{workflow_id}/resume", status_code=202)
async def resume(workflow_id: UUID, data: Review, assets: Assets, key: IdempotencyKey):
    return await submit_review(assets, workflow_id, data, key)


@router.post("/{workflow_id}/resume/stream")
async def resume_stream(workflow_id: UUID, data: Review, assets: Assets, key: IdempotencyKey, request: Request):
    if not ((data.stage == "topic_review" and data.action == "approve")
            or (data.stage == "article_review" and data.action == "reject")):
        raise HTTPException(422, "该审核动作使用普通恢复接口")
    events = asyncio.Queue(maxsize=1024)
    await submit_review(assets, workflow_id, data, key, events)
    await assets.db.commit()

    async def stream():
        while not await request.is_disconnected():
            try:
                event = await asyncio.wait_for(events.get(), timeout=10)
            except TimeoutError:
                yield ": heartbeat\n\n"
                continue
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            if event["type"] in {"done", "error"}:
                return

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/{workflow_id}/retry", status_code=202)
async def retry(workflow_id: UUID, data: RetryItems, assets: Assets, key: IdempotencyKey):
    run = await owned_run(assets, workflow_id, lock=True)
    wanted = sorted(set(map(str, data.image_item_ids)))
    if await existing_action(assets, run.id, key, "retry", {"image_item_ids": wanted}):
        return view(run)
    if run.status not in {"partial_failed", "failed"} or run.state.get("failed_node") != "generate_images":
        raise HTTPException(409, "当前没有需要重试的配图")
    items = (await assets.db.scalars(select(GeneratedImage).where(
        GeneratedImage.workflow_id == run.id, GeneratedImage.asset_id.is_(None),
    ))).all()
    if not items or (wanted and not set(wanted).issubset({str(item.id) for item in items})):
        raise HTTPException(404, "待重试的配图不存在")
    validate_provider_config()
    get_storage()
    action = await begin_action(assets, run, key, "retry", {"image_item_ids": wanted}, "generating_images")
    launch(run.id, action.id, "retry", data.image_item_ids)
    return view(run)


@router.delete("/{workflow_id}")
async def cancel(workflow_id: UUID, assets: Assets):
    run = await owned_run(assets, workflow_id, lock=True)
    if run.status == "cancelled":
        return view(run)
    if run.status not in ACTIVE_STATUSES | {"topic_review_pending", "article_review_pending", "partial_failed", "failed"}:
        raise HTTPException(409, "工作流已完成")
    run.status, run.execution_id, run.execution_started_at = "cancelled", None, now()
    await assets.db.commit()
    return view(run)
