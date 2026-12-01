"""Project 2's two-review graph with Project A input and failure routing."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from time import perf_counter
from typing import Literal
from uuid import uuid4

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from .providers import ContentLLM, ImageService, ModelResult
from .state import ContentProductionState, ImageItem, ProductionInput, Review

logger = logging.getLogger(__name__)
StoreImage = Callable[[str, int, bytes], Awaitable[str]]


def validate_review(value: dict, pause: dict) -> Review:
    review = Review.model_validate(value)
    if review.stage != pause["stage"]:
        raise ValueError("审核阶段已变化")
    if review.stage == "topic_review":
        if review.data.topic_round != pause["topic_round"]:
            raise ValueError("选题轮次已变化")
        if review.action == "approve" and not any(
            item["id"] == review.data.selected_topic_id
            for item in pause["topic_candidates"]
        ):
            raise ValueError("请选择当前轮次的候选选题")
    elif review.data.article_version != pause["article_version"]:
        raise ValueError("文章版本已变化")
    return review


def await_review(pause: dict) -> Review:
    while True:
        value = interrupt(pause)
        try:
            return validate_review(value, pause)
        except ValueError:
            # Replay the same validation after an invalid command. No node side
            # effects occur until a decision matches the current review target.
            continue


def metrics(
    state: ContentProductionState,
    node: str,
    started: float,
    result: ModelResult | None = None,
):
    entry = {"node": node, "duration_ms": round((perf_counter() - started) * 1000, 2)}
    if result is not None:
        entry.update(
            model=result.model,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
        )
    return [*state.get("node_metrics", []), entry]


def failure(
    state: ContentProductionState, node: str, started: float, error: Exception
) -> dict:
    logger.warning(
        "Content workflow %s failed at %s (%s)",
        state["workflow_id"],
        node,
        type(error).__name__,
    )
    return {
        "status": "failed",
        "failed_node": node,
        "error": f"{node} 未能生成有效结果",
        "node_metrics": metrics(state, node, started),
    }


def valid_lines(value: str | list[str], expected_count: int) -> list[str]:
    if not isinstance(value, list) or len(value) != expected_count:
        raise ValueError("incorrect number of generated items")
    lines = [line.strip() for line in value]
    if not all(lines) or len(set(lines)) != len(lines):
        raise ValueError("empty or duplicate generated items")
    return lines


def build_content_graph(
    llm: ContentLLM, images: ImageService, store_image: StoreImage, checkpointer,
    *, process_images=None
):
    """Compile a graph using injected model and image storage adapters."""

    async def plan_topics(state: ContentProductionState) -> dict:
        started = perf_counter()
        try:
            request = ProductionInput.model_validate(state["request"])
            result = await llm.plan_topics(
                request, state.get("topic_review_feedback", "")
            )
            lines = valid_lines(result.value, request.topic_count)
        except Exception as error:
            return failure(state, "plan_topics", started, error)
        return {
            "topic_candidates": [
                {"id": str(uuid4()), "title": title} for title in lines
            ],
            "topic_round": state.get("topic_round", 0) + 1,
            "status": "topic_review_pending",
            "node_metrics": metrics(state, "plan_topics", started, result),
        }

    def topic_review(
        state: ContentProductionState,
    ) -> Command[Literal["plan_topics", "__end__"]]:
        review = await_review(
            {
                "stage": "topic_review",
                "topic_round": state["topic_round"],
                "topic_candidates": state["topic_candidates"],
            }
        )
        if review.action == "reject":
            return Command(
                goto="plan_topics",
                update={
                    "topic_review_feedback": review.data.feedback,
                    "topic_revision_count": state.get("topic_revision_count", 0) + 1,
                    "status": "regenerating_topics",
                },
            )
        candidate = next(
            item
            for item in state["topic_candidates"]
            if item["id"] == review.data.selected_topic_id
        )
        return Command(
            goto=END,
            update={
                "selected_topic_id": candidate["id"],
                "selected_topic": candidate["title"],
                "status": "writing_article",
            },
        )

    async def write_article(state: ContentProductionState) -> dict:
        started = perf_counter()
        version = state.get("article_version", 0) + 1
        emit = get_stream_writer()

        def on_chunk(content: str) -> None:
            emit(
                {
                    "type": "llm_token",
                    "data": {"content": content, "article_version": version},
                }
            )

        try:
            result = await llm.write_article(
                ProductionInput.model_validate(state["request"]),
                state["selected_topic"],
                state.get("article_review_feedback", ""),
                state.get("article_content", ""),
                on_chunk,
            )
            if not isinstance(result.value, str) or not result.value.strip():
                raise ValueError("empty article")
        except Exception as error:
            return failure(state, "write_article", started, error)
        return {
            "article_content": result.value,
            "article_version": version,
            "status": "article_review_pending",
            "node_metrics": metrics(state, "write_article", started, result),
        }

    def article_review(
        state: ContentProductionState,
    ) -> Command[Literal["write_article", "extract_visuals"]]:
        review = await_review(
            {
                "stage": "article_review",
                "article_version": state["article_version"],
            }
        )
        if review.action == "reject":
            return Command(
                goto="write_article",
                update={
                    "article_review_feedback": review.data.feedback,
                    "article_revision_count": state.get("article_revision_count", 0)
                    + 1,
                    "status": "rewriting_article",
                },
            )
        return Command(
            goto="extract_visuals",
            update={
                "approved_article_version": state["article_version"],
                "status": "extracting_visuals",
            },
        )

    async def extract_visuals(state: ContentProductionState) -> dict:
        started = perf_counter()
        try:
            request = ProductionInput.model_validate(state["request"])
            result = await llm.extract_visuals(
                state["article_content"], request.image_count
            )
            points = valid_lines(result.value, request.image_count)
        except Exception as error:
            return failure(state, "extract_visuals", started, error)
        return {
            "visual_points": points,
            "status": "generating_images",
            "node_metrics": metrics(state, "extract_visuals", started, result),
        }

    async def generate_images(state: ContentProductionState) -> dict:
        started = perf_counter()
        if process_images is not None:
            items = await process_images(state, images, store_image)
            return image_state(state, items, started)

        async def generate_item(index: int, point: str) -> ImageItem:
            item: ImageItem = {
                "index": index,
                "visual_point": point,
                "status": "failed",
            }
            try:
                content = await images.generate(point)
                if not content:
                    raise ValueError("empty image")
            except Exception as error:
                logger.warning(
                    "Content image %s/%d generation failed (%s)",
                    state["workflow_id"],
                    index,
                    type(error).__name__,
                )
                item["error_stage"] = "generation"
                return item
            try:
                item["asset_id"] = await store_image(
                    state["workflow_id"], index, content
                )
                item["status"] = "completed"
            except Exception as error:
                logger.warning(
                    "Content image %s/%d storage failed (%s)",
                    state["workflow_id"],
                    index,
                    type(error).__name__,
                )
                item["error_stage"] = "storage"
            return item

        items = await asyncio.gather(
            *(
                generate_item(index, point)
                for index, point in enumerate(state["visual_points"])
            )
        )
        return image_state(state, items, started)

    def image_state(state, items, started):
        successes = sum(item["status"] == "completed" for item in items)
        status = "failed"
        if successes:
            status = "completed" if successes == len(items) else "partial_failed"
        return {
            "image_generation_items": items,
            "status": status,
            "failed_node": "" if status == "completed" else "generate_images",
            "error": "" if status == "completed" else "部分或全部配图未完成",
            "node_metrics": metrics(state, "generate_images", started),
        }

    def route(state: ContentProductionState) -> Literal["failed", "advance"]:
        return "failed" if state["status"] == "failed" else "advance"

    topics = StateGraph(ContentProductionState)
    topics.add_node("plan_topics", plan_topics)
    topics.add_node("topic_review", topic_review)
    topics.add_conditional_edges(
        START, lambda state: "review" if state.get("entry") == "topic_review" else "plan",
        {"review": "topic_review", "plan": "plan_topics"},
    )
    topics.add_conditional_edges(
        "plan_topics", route, {"failed": END, "advance": "topic_review"}
    )

    graph = StateGraph(ContentProductionState)
    graph.add_node("topic_selection", topics.compile())
    graph.add_node("write_article", write_article)
    graph.add_node("article_review", article_review)
    graph.add_node("extract_visuals", extract_visuals)
    graph.add_node("generate_images", generate_images)
    graph.add_conditional_edges(
        START, lambda state: state.get("entry", "topics"),
        {"topics": "topic_selection", "topic_review": "topic_selection",
         "article": "write_article", "images": "extract_visuals"},
    )
    graph.add_conditional_edges(
        "topic_selection", route, {"failed": END, "advance": "write_article"}
    )
    graph.add_conditional_edges(
        "write_article", route, {"failed": END, "advance": "article_review"}
    )
    graph.add_conditional_edges(
        "extract_visuals", route, {"failed": END, "advance": "generate_images"}
    )
    graph.add_edge("generate_images", END)
    return graph.compile(checkpointer=checkpointer)
