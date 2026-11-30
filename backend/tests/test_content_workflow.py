import asyncio

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.content.providers import ModelResult
from app.content.state import ProductionInput
from app.content.workflow import build_content_graph, validate_review


class MockModels:
    def __init__(self, bad_node="", bad_images=()):
        self.calls = []
        self.bad_node = bad_node
        self.bad_images = bad_images
        self.running_images = 0
        self.max_parallel = 0

    async def plan_topics(self, request, feedback):
        self.calls.append(("planner", request.context, feedback))
        titles = (
            []
            if self.bad_node == "planner"
            else [
                f"{feedback or request.topic_direction} {index}"
                for index in range(request.topic_count)
            ]
        )
        return ModelResult(titles, "mock", 12, 8)

    async def write_article(self, request, topic, feedback, previous_draft, on_chunk):
        self.calls.append(("writer", topic, feedback, previous_draft, request.context))
        if self.bad_node == "writer":
            return ModelResult("", "mock")
        on_chunk("# 草稿")
        on_chunk(feedback or "初稿")
        return ModelResult("# 草稿" + (feedback or "初稿"), "mock", 16, 9)

    async def extract_visuals(self, article, image_count):
        self.calls.append(("visualizer", article))
        points = (
            []
            if self.bad_node == "visualizer"
            else [f"图片{index}" for index in range(image_count)]
        )
        return ModelResult(points, "mock")

    async def generate(self, point):
        self.running_images += 1
        self.max_parallel = max(self.max_parallel, self.running_images)
        await asyncio.sleep(0)
        self.running_images -= 1
        if point in self.bad_images:
            raise OSError("mock image failure")
        return point.encode()


def setup_graph(models, fail_storage=()):
    assets = {}

    async def store(workflow_id, index, content):
        if index in fail_storage:
            raise OSError("mock storage failure")
        asset_id = f"{workflow_id}:{index}"
        assets[asset_id] = content
        return asset_id

    graph = build_content_graph(models, models, store, InMemorySaver())
    return graph, assets, {"configurable": {"thread_id": "test-thread"}}


def review(stage, action, **data):
    return {"stage": stage, "action": action, "data": data}


async def start(graph, config, **params):
    request = ProductionInput(topic_direction="图文工作流", **params)
    return await graph.ainvoke(
        {"workflow_id": "wf", "request": request.model_dump()}, config
    )


def pause(result):
    return result["__interrupt__"][0].value


def select_topic(result):
    target = pause(result)
    return review(
        "topic_review",
        "approve",
        topic_round=target["topic_round"],
        selected_topic_id=target["topic_candidates"][0]["id"],
    )


@pytest.mark.asyncio
async def test_both_review_loops_streaming_and_parallel_images():
    models = MockModels()
    graph, assets, config = setup_graph(models)
    first = await start(graph, config)
    assert pause(first)["stage"] == "topic_review"
    assert len(pause(first)["topic_candidates"]) == 5
    old_approval = select_topic(first)

    second = await graph.ainvoke(
        Command(
            resume=review("topic_review", "reject", topic_round=1, feedback="聚焦复用")
        ),
        config,
    )
    assert pause(second)["topic_round"] == 2
    assert len(models.calls) == 2
    assert models.calls[1][-1] == "聚焦复用"
    with pytest.raises(ValueError):
        validate_review(old_approval, pause(second))

    tokens = [
        event["data"]["content"]
        async for event in graph.astream(
            Command(resume=select_topic(second)), config, stream_mode="custom"
        )
    ]
    assert tokens == ["# 草稿", "初稿"]
    state = await graph.aget_state(config)
    assert state.values["article_version"] == 1
    selected = state.values["selected_topic"]

    revised = await graph.ainvoke(
        Command(
            resume=review(
                "article_review", "reject", article_version=1, feedback="补充示例"
            )
        ),
        config,
    )
    assert pause(revised)["article_version"] == 2
    assert revised["selected_topic"] == selected
    assert models.calls[-1] == ("writer", selected, "补充示例", "# 草稿初稿", [])
    assert not assets
    result = await graph.ainvoke(
        Command(resume=review("article_review", "approve", article_version=2)), config
    )
    assert models.calls[-1] == ("visualizer", "# 草稿补充示例")
    assert result["approved_article_version"] == 2
    assert result["status"] == "completed"
    assert result["topic_revision_count"] == result["article_revision_count"] == 1
    assert set(assets) == {"wf:0", "wf:1", "wf:2"}
    assert models.max_parallel == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("bad_node", "failed_node"),
    [
        ("planner", "plan_topics"),
        ("writer", "write_article"),
        ("visualizer", "extract_visuals"),
    ],
)
async def test_failure_stops_downstream_nodes(bad_node, failed_node):
    models = MockModels(bad_node=bad_node)
    graph, assets, config = setup_graph(models)
    result = await start(graph, config)
    if bad_node != "planner":
        result = await graph.ainvoke(Command(resume=select_topic(result)), config)
    if bad_node == "visualizer":
        result = await graph.ainvoke(
            Command(resume=review("article_review", "approve", article_version=1)),
            config,
        )
    assert not result.get("__interrupt__")
    assert not assets
    assert result["status"] == "failed"
    assert result["failed_node"] == failed_node
    assert models.calls[-1][0] == bad_node


@pytest.mark.asyncio
async def test_clip_context_custom_parameters_and_partial_failure():
    models = MockModels(bad_images=("图片0",))
    graph, assets, config = setup_graph(models, fail_storage=(1,))
    source = [
        {
            "task_id": "video",
            "clip_id": "clip",
            "title": "案例",
            "summary": "字幕摘要",
            "start_time": 3.0,
            "end_time": 7.0,
        }
    ]
    result = await start(graph, config, topic_count=2, image_count=4, context=source)
    assert len(pause(result)["topic_candidates"]) == 2
    result = await graph.ainvoke(Command(resume=select_topic(result)), config)
    assert models.calls[0][1] == source
    assert models.calls[1][-1] == source
    result = await graph.ainvoke(
        Command(resume=review("article_review", "approve", article_version=1)), config
    )
    assert result["status"] == "partial_failed"
    assert [item.get("error_stage") for item in result["image_generation_items"]] == [
        "generation",
        "storage",
        None,
        None,
    ]
    assert set(assets) == {"wf:2", "wf:3"}


@pytest.mark.asyncio
async def test_stale_review_does_not_advance_graph():
    models = MockModels()
    graph, _, config = setup_graph(models)
    first = await start(graph, config)
    valid = select_topic(first)
    invalid = review(
        "topic_review", "approve", topic_round=2, selected_topic_id="foreign"
    )
    stalled = await graph.ainvoke(Command(resume=invalid), config)
    assert pause(stalled) == pause(first)
    assert [call[0] for call in models.calls] == ["planner"]
    resumed = await graph.ainvoke(Command(resume=valid), config)
    assert pause(resumed)["stage"] == "article_review"


@pytest.mark.asyncio
async def test_clip_lookup_uses_owner_and_task_without_mp4():
    from uuid import uuid4

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.content.context import load_clip_context
    from app.db import Base
    from app.models.database import Clip, Task, User

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        person = User(id=uuid4(), username="owner", password_hash="test")
        task = Task(
            id=uuid4(),
            owner_id=person.id,
            video_filename="live.mp4",
            source_path="audio.mp3",
        )
        clip = Clip(
            id=uuid4(),
            task_id=task.id,
            clip_index=0,
            title="案例",
            summary="具体上下文",
            clip_type="highlight",
            start_time=1.0,
            end_time=2.0,
            duration=1.0,
            virality_score=90,
            suggested_caption="文案",
        )
        session.add_all([person, task, clip])
        session.commit()

        class Database:
            async def execute(self, statement):
                return session.execute(statement)

            async def scalar(self, statement):
                return session.scalar(statement)

        source = await load_clip_context(Database(), person.id, task.id, [clip.id])
        assert source[0]["summary"] == "具体上下文"
        assert source == await load_clip_context(Database(), person.id, None, [clip.id])
        with pytest.raises(LookupError):
            await load_clip_context(Database(), uuid4(), None, [clip.id])
