"""Execute the existing two-review graph and persist its business state."""

import asyncio
import base64
import logging
from contextlib import asynccontextmanager
from datetime import timedelta
from uuid import UUID

import httpx
from fastapi import HTTPException
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from sqlalchemy import func, select
from sqlalchemy.engine import make_url

from app.assets.models import now
from app.config import settings
from app.db import async_session
from app.services.text_client import open_text_client
from .asset_output import ExecutionEnded, ImageOutput, active_run, historical_reused_images
from .checkpoints import postgres_saver, setup_saver
from .models import ContentArticle, ContentRun, ContentTopicRound, GeneratedImage
from .providers import ContentLLM, ImageService, ModelResult
from .workflow import build_content_graph

logger = logging.getLogger(__name__)
jobs = {}
memory_checkpointer = InMemorySaver()
setup_lock = asyncio.Lock()
checkpoints_ready = False
RUN_TIMEOUT = 300
ACTIVE_STATUSES = {
    "pending", "generating_topics", "regenerating_topics", "writing_article", "rewriting_article",
    "extracting_visuals", "generating_images", "persisting_assets",
}


class MockContentProvider:
    async def plan_topics(self, request, feedback):
        expression = feedback or request.topic_direction
        return ModelResult([f"{expression[:100]}（选题 {i + 1}）" for i in range(request.topic_count)], "mock")

    async def write_article(self, request, topic, feedback, previous, on_chunk):
        lines = [f"# {topic}\n\n", f"围绕「{request.topic_direction}」整理的本地演示草稿。\n"]
        if request.context:
            lines.append("\n片段参考：" + "、".join(item["title"] for item in request.context) + "。\n")
        if request.reference_assets:
            lines.append("\n素材参考：" + "、".join(item["title"] for item in request.reference_assets) + "。\n")
        if feedback:
            lines.append("\n已按反馈调整：" + feedback + "。\n")
        for line in lines:
            await asyncio.sleep(0.03)
            on_chunk(line)
        return ModelResult("".join(lines), "mock")

    async def extract_visuals(self, article, count):
        return ModelResult([f"工作台参考图 {i + 1}" for i in range(count)], "mock")

    async def generate(self, _visual_point):
        return base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAFElEQVR4nGMMcj3AgA0wYRUdtBIAD/MBZzwhYEcAAAAASUVORK5CYII=")


def validate_provider_config(*, image=False):
    if settings.content_mock:
        return
    if image:
        if not all((settings.image_api_key, settings.image_base_url, settings.image_model)):
            raise HTTPException(503, "生图模型尚未配置。本地演示可启用 CONTENT_MOCK")
    elif not all((settings.text_api_key, settings.text_base_url, settings.text_model)):
        raise HTTPException(503, "图文文字模型尚未配置。本地演示可启用 CONTENT_MOCK")


@asynccontextmanager
async def open_content_text():
    if settings.content_mock:
        yield MockContentProvider()
    else:
        validate_provider_config()
        async with open_text_client(max_retries=0, timeout=60) as llm:
            yield ContentLLM(llm, settings.text_model, options=settings.text_options)


@asynccontextmanager
async def open_content_image():
    if settings.content_mock:
        yield MockContentProvider()
    else:
        validate_provider_config(image=True)
        async with httpx.AsyncClient(timeout=100) as image_client:
            yield ImageService(
                image_client, settings.image_api_key, settings.image_model, settings.image_base_url,
                size=settings.ark_image_size if settings.model_provider == "ark" else "1728x2304",
            )


@asynccontextmanager
async def open_checkpointer():
    global checkpoints_ready
    url = make_url(settings.database_url)
    if url.get_backend_name() == "sqlite" and settings.content_mock:
        yield memory_checkpointer
        return
    connection = url.set(drivername="postgresql").render_as_string(hide_password=False)
    async with postgres_saver(connection) as saver:
        if not checkpoints_ready:
            async with setup_lock:
                if not checkpoints_ready:
                    await asyncio.to_thread(setup_saver, saver)
                    checkpoints_ready = True
        yield saver


async def save_state(run_id, execution_id, values):
    async with async_session() as db:
        current = await active_run(db, run_id, execution_id, lock=False)
        root_id = current.root_id or current.id
        # Serialize display-version allocation across branches of one canvas.
        await db.execute(select(ContentRun.id).where(ContentRun.id == root_id).with_for_update())
        run = await active_run(db, run_id, execution_id)
        if values.get("topic_round") and values.get("topic_candidates"):
            key = (run.id, values["topic_round"])
            if await db.get(ContentTopicRound, key) is None:
                db.add(ContentTopicRound(workflow_id=key[0], number=key[1], candidates=values["topic_candidates"]))
        if (run.origin or {}).get("kind") != "images" and values.get("article_content") is not None and values.get("article_version"):
            article = await db.scalar(select(ContentArticle.id).where(
                ContentArticle.workflow_id == run_id, ContentArticle.version == values["article_version"],
            ))
            if article is None:
                latest = await db.scalar(select(func.max(func.coalesce(ContentArticle.display_version, ContentArticle.version)))
                    .join(ContentRun, ContentRun.id == ContentArticle.workflow_id)
                    .where((ContentRun.id == root_id) | (ContentRun.root_id == root_id)))
                db.add(ContentArticle(
                    workflow_id=run_id, version=values["article_version"], body=values["article_content"],
                    display_version=(latest or 0) + 1,
                ))
        if run.status == "extracting_visuals" and values["status"] == "visual_review_pending":
            origin = run.origin or {}
            article_id = UUID(origin["article_id"]) if origin.get("kind") == "images" else await db.scalar(
                select(ContentArticle.id).where(ContentArticle.workflow_id == run.id,
                                               ContentArticle.version == values["approved_article_version"]))
            if article_id is None:
                raise RuntimeError("source article version missing")
            db.add_all(GeneratedImage(workflow_id=run.id, article_id=article_id,
                                      image_index=index, visual_point=point, status="planned")
                       for index, point in enumerate(values["visual_points"]))
        run.state = values
        run.status = values["status"]
        run.execution_id = None
        run.execution_started_at = None
        await db.commit()


async def emit_failure(run_id, execution_id):
    async with async_session() as db:
        run = await active_run(db, run_id, execution_id)
        had_images = run.status in {"generating_images", "persisting_assets"}
        if had_images:
            rows = await db.scalars(select(GeneratedImage).where(
                GeneratedImage.workflow_id == run_id, GeneratedImage.asset_id.is_(None),
                GeneratedImage.status.in_(("pending", "generating")),
            ))
            for row in rows:
                row.status, row.error_stage = "failed", ("storage" if row.object_key else "generation")
        status, has_failures = await image_run_result(db, run) if had_images else ("failed", False)
        failed_node = "generate_images" if has_failures else "extract_visuals" if run.status == "extracting_visuals" else ""
        run.status = status
        run.state = {**run.state, "status": status, "failed_node": failed_node,
                     "error": "本次执行中断，可查看已保存的产物"}
        run.execution_id = run.execution_started_at = None
        await db.commit()


async def expire_interrupted(db, run):
    if run.execution_started_at and run.status in ACTIVE_STATUSES and (
        run.execution_started_at < now() - timedelta(seconds=RUN_TIMEOUT + 60)
    ):
        try:
            await emit_failure(run.id, run.execution_id)
        except ExecutionEnded:
            pass
        await db.refresh(run)


async def execute(run_id, execution_id, kind, payload, events):
    result_error = None
    try:
        async with asyncio.timeout(RUN_TIMEOUT):
            if kind == "render_images":
                async with open_content_image() as images:
                    await render_images(run_id, execution_id, payload, images)
            else:
                async with open_content_text() as llm, open_checkpointer() as saver:
                    graph = build_content_graph(llm, saver)
                    config = {"configurable": {"thread_id": str(run_id)}}
                    if kind == "create":
                        graph_input = {"workflow_id": str(run_id), "request": payload}
                    elif kind in {"fork", "retry_visuals"}:
                        graph_input = payload
                    elif kind == "seed_topic_review":
                        await graph.ainvoke(payload["seed"], config)
                        graph_input = Command(resume=payload["review"])
                    else:
                        graph_input = Command(resume=payload)
                    async for event in graph.astream(graph_input, config, stream_mode="custom"):
                        if events is not None and not events.full():
                            events.put_nowait(event)
                    snapshot = await graph.aget_state(config, subgraphs=True)
                    values = dict(snapshot.values)
                    # At the first review the candidates still live inside the topic subgraph.
                    for task in snapshot.tasks:
                        if task.interrupts and hasattr(task.state, "values"):
                            values.update(task.state.values)
                    await save_state(run_id, execution_id, values)
    except ExecutionEnded:
        result_error = "工作流已取消"
    except Exception as error:
        logger.warning("Content execution %s stopped (%s)", run_id, type(error).__name__)
        result_error = "执行中断，请查看工作流详情"
        try:
            await emit_failure(run_id, execution_id)
        except ExecutionEnded:
            pass
    finally:
        if events is not None:
            if events.full():
                events.get_nowait()
            events.put_nowait({"type": "error", "data": {"message": result_error}} if result_error else {"type": "done"})


async def image_run_result(db, run):
    rows = (await db.scalars(select(GeneratedImage).where(GeneratedImage.workflow_id == run.id))).all()
    failed = any(item.status == "failed" for item in rows)
    if any(item.status == "planned" for item in rows):
        return "visual_review_pending", failed
    successes = sum(item.asset_id is not None for item in rows)
    if rows and successes == len(rows):
        return "completed", failed
    return ("partial_failed" if successes or historical_reused_images(run) else "failed"), failed


async def render_images(run_id, execution_id, ids, images):
    async with async_session() as db:
        run = await active_run(db, run_id, execution_id, lock=False)
        items = (await db.scalars(select(GeneratedImage).where(
            GeneratedImage.workflow_id == run_id, GeneratedImage.asset_id.is_(None),
            GeneratedImage.id.in_(ids), GeneratedImage.status == "pending",
        ))).all()
        previous = run.state
    output = ImageOutput(run_id, execution_id)
    await output.process(items, images, output.store_image)
    async with async_session() as db:
        run = await active_run(db, run_id, execution_id, lock=False)
        status, has_failures = await image_run_result(db, run)
    await save_state(run_id, execution_id, {
        **previous, "status": status, "failed_node": "generate_images" if has_failures else "",
        "error": "部分或全部配图未完成" if has_failures else "",
    })


def launch(run_id, execution_id, kind, payload, events=None):
    task = asyncio.create_task(execute(run_id, execution_id, kind, payload, events))
    jobs[execution_id] = task

    def finished(result):
        jobs.pop(execution_id, None)
        if not result.cancelled() and result.exception() is not None:
            logger.error("Content job %s failed to persist (%s)", run_id, type(result.exception()).__name__)

    task.add_done_callback(finished)


async def stop_jobs():
    active = list(jobs.values())
    for task in active:
        task.cancel()
    if active:
        await asyncio.gather(*active, return_exceptions=True)
