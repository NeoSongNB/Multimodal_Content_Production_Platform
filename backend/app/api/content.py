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
from app.content.canvas import article_can_plan_images, article_node, image_node, read_canvas, stored_topics, topic_node
from app.content.context import load_clip_context
from app.content.models import ContentAction, ContentArticle, ContentRun, ContentTopicRound, GeneratedImage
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


class TopicFork(Input):
    source_run_id: UUID
    topic_round: int = Field(ge=1)


class ArticleFork(Input):
    article_id: UUID
    feedback: str = Field(min_length=1, max_length=2000)


class ImagePlan(Input):
    article_id: UUID
    # A null slot requests a new image. An empty plan saves the article without images.
    slots: list[UUID | None] = Field(default_factory=list, max_length=6)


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
    slots = (run.origin or {}).get("slots", [])
    reused_ids = [UUID(asset_id) for asset_id in slots if asset_id]
    available = dict((await assets.db.execute(select(Asset.id, Asset.title).where(
        Asset.owner_id == assets.owner, Asset.status == "active", Asset.id.in_(reused_ids),
    ))).all()) if reused_ids else {}
    actual = {item["index"]: item for item in images}
    for index, asset_id in enumerate(slots):
        if asset_id:
            title = available.get(UUID(asset_id))
            actual[index] = {"index": index, "status": "completed", "reused": True,
                             **({"asset_id": asset_id, "visual_point": title} if title is not None else {})}
        elif index not in actual:
            status = run.status if run.status in {"failed", "cancelled"} else "pending"
            actual[index] = {"index": index, "status": status, "error_stage": "visuals"}
    return {"image_generation_items": [actual[index] for index in sorted(actual)]}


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


async def submit_review(assets, workflow_id, data: Review, key, events=None, defer_images=False):
    run = await owned_run(assets, workflow_id, lock=True)
    review = data.model_dump()
    if defer_images:
        review["defer_images"] = True
    if await existing_action(assets, run.id, key, "review", review):
        if events is not None:
            events.put_nowait({"type": "done"})
        return view(run)
    if run.status != data.stage + "_pending":
        raise HTTPException(409, "当前工作流不在该审核阶段")
    try:
        validate_review(data.model_dump(), {**run.state, "stage": data.stage})
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    if defer_images:
        if data.stage != "article_review" or data.action != "approve":
            raise HTTPException(422, "仅文章审核通过可以暂缓配图")
        assets.db.add(ContentAction(workflow_id=run.id, action_key=key, kind="review", data=review))
        run.status = "completed"
        run.state = {**run.state, "status": "completed", "approved_article_version": data.data.article_version}
        await assets.db.commit()
        return view(run)

    validate_provider_config()
    seed = run.state.get("topic_seed")
    if data.stage == "topic_review":
        round_key = (run.id, data.data.topic_round)
        if await assets.db.get(ContentTopicRound, round_key) is None:
            assets.db.add(ContentTopicRound(workflow_id=run.id, number=data.data.topic_round,
                                           candidates=run.state["topic_candidates"]))
        status = "writing_article" if data.action == "approve" else "regenerating_topics"
    else:
        if data.action == "approve":
            get_storage()
        status = "extracting_visuals" if data.action == "approve" else "rewriting_article"
    action = await begin_action(assets, run, key, "review", review, status)
    if seed:
        launch(run.id, action.id, "seed_topic_review", {"seed": seed, "review": review}, events)
    else:
        launch(run.id, action.id, "review", review, events)
    return view(run)


@router.post("/{workflow_id}/resume", status_code=202)
async def resume(workflow_id: UUID, data: Review, assets: Assets, key: IdempotencyKey, defer_images: bool = False):
    return await submit_review(assets, workflow_id, data, key, defer_images=defer_images)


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
    await assets.db.commit()
    if seed is not None:
        launch(run.id, run.execution_id, "fork", {"workflow_id": str(run.id), "request": run.request, **seed})


@router.get("/{workflow_id}/canvas")
async def canvas(workflow_id: UUID, assets: Assets):
    root = await canvas_root(assets, workflow_id)
    return await read_canvas(assets.db, root)


@router.get("/{workflow_id}/reusable-images")
async def reusable_images(workflow_id: UUID, assets: Assets):
    root = await canvas_root(assets, workflow_id)
    rows = await assets.db.execute(select(Asset.id, Asset.title, GeneratedImage.image_index)
        .join(GeneratedImage, GeneratedImage.asset_id == Asset.id)
        .join(ContentRun, ContentRun.id == GeneratedImage.workflow_id)
        .where(Asset.owner_id == root.owner_id, Asset.status == "active", ContentRun.owner_id == root.owner_id,
               (ContentRun.id == root.id) | (ContentRun.root_id == root.id))
        .order_by(Asset.created_at.desc(), GeneratedImage.image_index))
    return [{"id": asset_id, "title": title, "index": index} for asset_id, title, index in rows]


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
    requested = {asset_id for asset_id in data.slots if asset_id}
    if len(requested) != sum(asset_id is not None for asset_id in data.slots):
        raise HTTPException(422, "同一张旧图片只能选一次")
    if requested:
        allowed = set(await assets.db.scalars(select(Asset.id)
            .join(GeneratedImage, GeneratedImage.asset_id == Asset.id)
            .join(ContentRun, ContentRun.id == GeneratedImage.workflow_id)
            .where(Asset.id.in_(requested), Asset.owner_id == assets.owner, Asset.status == "active",
                   ContentRun.owner_id == assets.owner, (ContentRun.id == root.id) | (ContentRun.root_id == root.id))))
        if allowed != requested:
            raise HTTPException(404, "部分图片已不可用")
    new_count = data.slots.count(None)
    if new_count:
        validate_provider_config()
        get_storage()
    earlier = await assets.db.scalars(select(ContentRun.origin).where(ContentRun.root_id == root.id))
    number = 1 + sum((origin or {}).get("kind") == "images" for origin in earlier)
    origin = {"kind": "images", "parent_node": article_node(article.id), "article_id": str(article.id),
              "slots": [str(asset_id) if asset_id else None for asset_id in data.slots], "title": f"配图方案 {number}"}
    state = {"entry": "images", "status": "extracting_visuals" if new_count else "completed",
             "selected_topic": source.state.get("selected_topic") or source.request["topic_direction"]}
    request = {**source.request, "image_count": new_count} if new_count else source.request
    branch = make_branch(root, proposed, fingerprint, origin, request, state, state["status"])
    await save_branch(assets, branch, {**state, "article_content": article.body} if new_count else None)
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
        raise HTTPException(409, "已审核的文章版本不存在")
    validate_provider_config()
    get_storage()
    run.state = {**run.state, "entry": "images", "status": "extracting_visuals", "failed_node": "", "error": ""}
    payload = {**run.state, "workflow_id": str(run.id), "request": run.request, "article_content": article.body}
    action = await begin_action(assets, run, key, "retry_visuals", {}, "extracting_visuals")
    launch(run.id, action.id, "retry_visuals", payload)
    return view(run)
