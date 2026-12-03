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
from app.content.asset_output import historical_reused_images, stored_image
from app.content.canvas import article_can_plan_images, article_node, image_node, read_canvas, stored_topics, topic_node
from app.content.context import load_clip_context
from app.content.models import ContentAction, ContentArticle, ContentRun, ContentTopicRound, GeneratedImage
from app.content.runtime import ACTIVE_STATUSES, expire_interrupted, validate_provider_config
from app.content.state import ArticleLength, Review
from app.content.workflow import validate_review
from app.assets.schemas import Input
from app.db import async_session
from app.workers.jobs import TERMINAL, WorkerEvent, WorkerJob, enqueue_content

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


class TopicFork(Input):
    source_run_id: UUID
    topic_round: int = Field(ge=1)


class ArticleFork(Input):
    article_id: UUID
    feedback: str = Field(min_length=1, max_length=2000)


class ImagePlan(Input):
    article_id: UUID
    image_count: int = Field(strict=True, ge=1, le=2)


class GenerateImage(Input):
    image_item_id: UUID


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
        "workflow_id": run.id, "task_id": run.id, "topic_direction": run.request["topic_direction"], "status": run.status,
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
    enqueue_content(assets.db, run, "create", request)
    await assets.db.commit()
    return view(run)


@router.get("")
async def list_content(assets: Assets, page: Annotated[int, Query(ge=1, le=10000)] = 1,
                       page_size: Annotated[int, Query(ge=1, le=100)] = 20):
    query = select(ContentRun).where(ContentRun.owner_id == assets.owner, ContentRun.root_id.is_(None))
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
async def topics(workflow_id: UUID, assets: Assets, round: Annotated[int | None, Query(ge=1)] = None):
    run = await owned_run(assets, workflow_id)
    number = round or run.state.get("topic_round", 0)
    candidates = await stored_topics(assets.db, run, number) if number else []
    if round and not candidates:
        raise HTTPException(404, "该轮候选选题未保存")
    return {"topic_round": number, "topic_candidates": candidates}


@router.get("/{workflow_id}/article")
async def article(workflow_id: UUID, assets: Assets, version: Annotated[int | None, Query(ge=1)] = None):
    run = await owned_run(assets, workflow_id)
    wanted = version or run.state.get("article_version")
    row = await assets.db.scalar(select(ContentArticle).where(
        ContentArticle.workflow_id == workflow_id, ContentArticle.version == wanted,
    ))
    if row is None:
        raise HTTPException(404, "文章版本不存在")
    return {"article_id": row.id, "article_version": row.version,
            "display_version": row.display_version or row.version, "content": row.body}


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
    historical = historical_reused_images(run)
    available = dict((await assets.db.execute(select(Asset.id, Asset.title).where(
        Asset.owner_id == assets.owner, Asset.status == "active", Asset.id.in_(historical.values()),
    ))).all()) if historical else {}
    for index, asset_id in historical.items():
        title = available.get(asset_id)
        images.append({"index": index, "status": "completed", "reused": True,
                       **({"asset_id": asset_id, "visual_point": title} if title is not None else {})})
    return {"image_generation_items": sorted(images, key=lambda item: item["index"])}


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
    if old:
        previous = {key: value for key, value in old.data.items() if key != "defer_images"} if old.kind == "review" else old.data
        if old.kind != kind or previous != payload:
            raise HTTPException(409, "该幂等键已用于其他工作流操作")
    return old


def begin_action(assets, run, key, kind, payload, status):
    action = ContentAction(id=uuid4(), workflow_id=run.id, action_key=key, kind=kind, data=payload)
    assets.db.add(action)
    run.status, run.execution_id, run.execution_started_at = status, action.id, now()
    return action


async def submit_review(assets, workflow_id, data: Review, key):
    run = await owned_run(assets, workflow_id, lock=True)
    review = data.model_dump()
    existing = await existing_action(assets, run.id, key, "review", review)
    if existing:
        return view(run), existing.id
    if run.status != data.stage + "_pending":
        raise HTTPException(409, "当前工作流不在该审核阶段")
    try:
        validate_review(data.model_dump(), {**run.state, "stage": data.stage})
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    if data.stage == "article_review" and data.action == "approve":
        action = begin_action(assets, run, key, "review", review, "approving_article")
        enqueue_content(assets.db, run, "approve_article", review)
        await assets.db.commit()
        return view(run), action.id

    validate_provider_config()
    seed = run.state.get("topic_seed")
    if data.stage == "topic_review":
        round_key = (run.id, data.data.topic_round)
        if await assets.db.get(ContentTopicRound, round_key) is None:
            assets.db.add(ContentTopicRound(workflow_id=run.id, number=data.data.topic_round,
                                           candidates=run.state["topic_candidates"]))
        status = "writing_article" if data.action == "approve" else "regenerating_topics"
    else:
        status = "rewriting_article"
    action = begin_action(assets, run, key, "review", review, status)
    if seed:
        enqueue_content(assets.db, run, "seed_topic_review", {"seed": seed, "review": review})
    else:
        enqueue_content(assets.db, run, "review", review)
    await assets.db.commit()
    return view(run), action.id


@router.post("/{workflow_id}/resume", status_code=202)
async def resume(workflow_id: UUID, data: Review, assets: Assets, key: IdempotencyKey):
    result, _ = await submit_review(assets, workflow_id, data, key)
    return result


@router.post("/{workflow_id}/resume/stream")
async def resume_stream(workflow_id: UUID, data: Review, assets: Assets, key: IdempotencyKey, request: Request):
    if not ((data.stage == "topic_review" and data.action == "approve")
            or (data.stage == "article_review" and data.action == "reject")):
        raise HTTPException(422, "该审核动作使用普通恢复接口")
    _, job_id = await submit_review(assets, workflow_id, data, key)
    await assets.db.commit()  # Release the idempotency row lock before streaming.

    async def stream():
        cursor = 0
        loop = asyncio.get_running_loop()
        heartbeat = loop.time()
        while not await request.is_disconnected():
            async with async_session() as db:
                job = await db.get(WorkerJob, job_id)
                rows = (await db.scalars(select(WorkerEvent).where(
                    WorkerEvent.job_id == job_id, WorkerEvent.id > cursor,
                ).order_by(WorkerEvent.id).limit(200))).all()
            for row in rows:
                cursor = row.id
                yield f"data: {json.dumps(row.event, ensure_ascii=False)}\n\n"
            if rows:
                heartbeat = loop.time()
                continue
            if job is None or job.state in TERMINAL:
                event = {"type": "done"}
                if job and job.state != "done":
                    event = {"type": "error", "data": {"message": job.error or "工作流已结束"}}
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
                return
            if loop.time() - heartbeat >= 10:
                yield ": heartbeat\n\n"
                heartbeat = loop.time()
            await asyncio.sleep(0.25)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/{workflow_id}/retry", status_code=202)
async def retry(workflow_id: UUID, data: RetryItems, assets: Assets, key: IdempotencyKey):
    run = await owned_run(assets, workflow_id, lock=True)
    wanted = sorted(set(map(str, data.image_item_ids)))
    if await existing_action(assets, run.id, key, "retry", {"image_item_ids": wanted}):
        return view(run)
    if run.status not in {"visual_review_pending", "partial_failed", "failed"} or run.state.get("failed_node") != "generate_images":
        raise HTTPException(409, "当前没有需要重试的配图")
    items = (await assets.db.scalars(select(GeneratedImage).where(
        GeneratedImage.workflow_id == run.id, GeneratedImage.asset_id.is_(None), GeneratedImage.status == "failed",
    ))).all()
    if not items or (wanted and not set(wanted).issubset({str(item.id) for item in items})):
        raise HTTPException(404, "待重试的配图不存在")
    return await start_image_render(assets, run, [item for item in items if not wanted or str(item.id) in wanted],
                                    key, "retry", {"image_item_ids": wanted})


async def start_image_render(assets, run, items, key, kind, payload):
    validate_provider_config(image=True)
    get_storage()
    for item in items:
        item.status = "pending"
    begin_action(assets, run, key, kind, payload, "generating_images")
    enqueue_content(assets.db, run, "render_images", {"ids": [str(item.id) for item in items]})
    await assets.db.commit()
    return view(run)


@router.post("/{workflow_id}/generate-image", status_code=202)
async def generate_image(workflow_id: UUID, data: GenerateImage, assets: Assets, key: IdempotencyKey):
    run = await owned_run(assets, workflow_id, lock=True)
    payload = data.model_dump(mode="json")
    if await existing_action(assets, run.id, key, "generate_image", payload):
        return view(run)
    if run.status != "visual_review_pending":
        raise HTTPException(409, "当前没有可确认生图的视觉方案")
    item = await assets.db.get(GeneratedImage, data.image_item_id)
    if item is None or item.workflow_id != run.id:
        raise HTTPException(404, "视觉方案不存在")
    if item.status != "planned":
        raise HTTPException(409, "此视觉方案已提交")
    return await start_image_render(assets, run, [item], key, "generate_image", payload)


@router.delete("/{workflow_id}")
async def cancel(workflow_id: UUID, assets: Assets):
    run = await owned_run(assets, workflow_id, lock=True)
    if run.status == "cancelled":
        return view(run)
    if run.status not in ACTIVE_STATUSES | {"topic_review_pending", "article_review_pending", "visual_review_pending", "partial_failed", "failed"}:
        raise HTTPException(409, "工作流已完成")
    run.status, run.execution_id, run.execution_started_at = "cancelled", None, now()
    await assets.db.commit()
    return view(run)


async def canvas_root(assets, workflow_id, *, lock=False):
    run = await owned_run(assets, workflow_id, lock=lock)
    if run.root_id:
        raise HTTPException(404, "图文工作流不存在")
    return run


def belongs_to(root, run):
    if run.id != root.id and run.root_id != root.id:
        raise HTTPException(404, "该节点不在此工作流中")


async def branch_article(assets, root, article_id):
    row = await assets.db.get(ContentArticle, article_id)
    if row is None:
        raise HTTPException(404, "文章版本不存在")
    source = await owned_run(assets, row.workflow_id)
    belongs_to(root, source)
    return row, source


async def branch_request(assets, root, key, kind, data):
    full_key = "fork:" + hashlib.sha256(f"{root.id}:{key}".encode()).hexdigest()
    fingerprint = hashlib.sha256(f"{kind}:{data.model_dump_json()}".encode()).hexdigest()
    old = await assets.db.scalar(select(ContentRun).where(
        ContentRun.owner_id == assets.owner, ContentRun.create_key == full_key,
    ))
    if old and old.create_fingerprint != fingerprint:
        raise HTTPException(409, "该幂等键已用于其他分支参数")
    return full_key, fingerprint, old


def make_branch(root, key, fingerprint, origin, request, state, status):
    return ContentRun(
        id=uuid4(), owner_id=root.owner_id, root_id=root.id, origin=origin,
        create_key=key, create_fingerprint=fingerprint, request=request, state=state, status=status,
    )


async def save_branch(assets, run, seed=None):
    if seed is not None:
        run.execution_id, run.execution_started_at = uuid4(), now()
    assets.db.add(run)
    if seed is not None:
        enqueue_content(assets.db, run, "fork", {"workflow_id": str(run.id), "request": run.request, **seed})
    await assets.db.commit()


@router.get("/{workflow_id}/canvas")
async def canvas(workflow_id: UUID, assets: Assets):
    root = await canvas_root(assets, workflow_id)
    return await read_canvas(assets.db, root)


@router.post("/{workflow_id}/fork-topic", status_code=202)
async def fork_topic(workflow_id: UUID, data: TopicFork, assets: Assets, key: IdempotencyKey):
    root = await canvas_root(assets, workflow_id, lock=True)
    proposed, fingerprint, old = await branch_request(assets, root, key, "topics", data)
    if old:
        return {"node_id": topic_node(old.id, data.topic_round)}
    source = await owned_run(assets, data.source_run_id)
    belongs_to(root, source)
    candidates = await stored_topics(assets.db, source, data.topic_round)
    if not candidates:
        raise HTTPException(404, "该轮候选选题未保存")
    state = {"entry": "topic_review", "topic_round": data.topic_round,
             "topic_candidates": candidates, "status": "topic_review_pending"}
    branch = make_branch(root, proposed, fingerprint,
                         {"kind": "topics", "parent_node": topic_node(source.id, data.topic_round)},
                         source.request, state, state["status"])
    branch.state = {**state, "topic_seed": {**state, "workflow_id": str(branch.id), "request": branch.request}}
    assets.db.add(ContentTopicRound(workflow_id=branch.id, number=data.topic_round, candidates=candidates))
    await save_branch(assets, branch)
    return {"node_id": topic_node(branch.id, data.topic_round)}


@router.post("/{workflow_id}/fork-article", status_code=202)
async def fork_article(workflow_id: UUID, data: ArticleFork, assets: Assets, key: IdempotencyKey):
    root = await canvas_root(assets, workflow_id, lock=True)
    proposed, fingerprint, old = await branch_request(assets, root, key, "article", data)
    if old:
        current = await assets.db.scalar(select(ContentArticle.id).where(
            ContentArticle.workflow_id == old.id, ContentArticle.version == old.state.get("article_version"),
        ))
        return {"node_id": article_node(current) if current else f"working:{old.id}", "run_id": old.id}
    article, source = await branch_article(assets, root, data.article_id)
    validate_provider_config()
    state = {"entry": "article", "status": "rewriting_article",
             "selected_topic": source.state.get("selected_topic") or source.request["topic_direction"],
             "article_content": article.body, "article_review_feedback": data.feedback}
    branch = make_branch(root, proposed, fingerprint,
                         {"kind": "article", "parent_node": article_node(article.id), "feedback": data.feedback},
                         source.request, state, state["status"])
    await save_branch(assets, branch, state)
    return {"node_id": f"working:{branch.id}", "run_id": branch.id}


@router.post("/{workflow_id}/image-plans", status_code=202)
async def image_plan(workflow_id: UUID, data: ImagePlan, assets: Assets, key: IdempotencyKey):
    root = await canvas_root(assets, workflow_id, lock=True)
    proposed, fingerprint, old = await branch_request(assets, root, key, "images", data)
    if old:
        return {"node_id": image_node(old.id)}
    article, source = await branch_article(assets, root, data.article_id)
    if not article_can_plan_images(source, article.version):
        review_id = await assets.db.scalar(select(ContentAction.id).where(
            ContentAction.workflow_id == source.id,
            ContentAction.kind == "review",
            ContentAction.data["stage"].as_string() == "article_review",
            ContentAction.data["action"].as_string().in_(("approve", "reject")),
            ContentAction.data["data"]["article_version"].as_integer() == article.version,
        ).limit(1))
        if not article_can_plan_images(source, article.version, reviewed=review_id is not None):
            raise HTTPException(409, "请先通过本版文章的审核")
    validate_provider_config()
    earlier = await assets.db.scalars(select(ContentRun.origin).where(ContentRun.root_id == root.id))
    number = 1 + sum((origin or {}).get("kind") == "images" for origin in earlier)
    origin = {"kind": "images", "parent_node": article_node(article.id), "article_id": str(article.id),
              "title": f"配图方案 {number}"}
    state = {"entry": "images", "status": "extracting_visuals",
             "selected_topic": source.state.get("selected_topic") or source.request["topic_direction"]}
    request = {**source.request, "image_count": data.image_count}
    branch = make_branch(root, proposed, fingerprint, origin, request, state, state["status"])
    await save_branch(assets, branch, {**state, "article_content": article.body})
    return {"node_id": image_node(branch.id)}


@router.post("/{workflow_id}/retry-visuals", status_code=202)
async def retry_visuals(workflow_id: UUID, assets: Assets, key: IdempotencyKey):
    run = await owned_run(assets, workflow_id, lock=True)
    if await existing_action(assets, run.id, key, "retry_visuals", {}):
        return view(run)
    if run.status != "failed" or run.state.get("failed_node") != "extract_visuals":
        raise HTTPException(409, "当前没有需要重试的配图描述")
    origin = run.origin or {}
    if origin.get("kind") == "images":
        article = await assets.db.get(ContentArticle, UUID(origin["article_id"]))
    else:
        article = await assets.db.scalar(select(ContentArticle).where(
            ContentArticle.workflow_id == run.id, ContentArticle.version == run.state.get("approved_article_version"),
        ))
    if article is None:
        raise HTTPException(409, "来源文章版本不存在")
    validate_provider_config()
    run.state = {**run.state, "entry": "images", "status": "extracting_visuals", "failed_node": "", "error": ""}
    request = {**run.request, "image_count": min(2, run.request.get("image_count", 1))}
    payload = {**run.state, "workflow_id": str(run.id), "request": request, "article_content": article.body}
    begin_action(assets, run, key, "retry_visuals", {}, "extracting_visuals")
    enqueue_content(assets.db, run, "retry_visuals", payload)
    await assets.db.commit()
    return view(run)
