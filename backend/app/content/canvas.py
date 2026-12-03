"""Read the workflow history as canvas nodes."""

from collections import defaultdict

from sqlalchemy import select

from .models import ContentAction, ContentArticle, ContentRun, ContentTopicRound, GeneratedImage
from .runtime import ACTIVE_STATUSES, expire_interrupted

IMAGE_STAGES = {"extracting_visuals", "visual_review_pending", "generating_images", "persisting_assets"}
WRITING_STAGES = {"writing_article", "rewriting_article"}
TOPIC_STAGES = {"pending", "generating_topics", "regenerating_topics"}


def topic_node(run_id, number):
    return f"topics:{run_id}:{number}"


def article_node(article_id):
    return f"article:{article_id}"


def image_node(run_id):
    return f"images:{run_id}"


def article_review_pending(run, version):
    return run.status == "article_review_pending" and version == run.state.get("article_version")


def article_can_plan_images(run, version, reviewed=False):
    awaiting_approval = version == run.state.get("article_version") and run.status == "approving_article"
    return not (article_review_pending(run, version) or awaiting_approval) and (
        reviewed or version == run.state.get("approved_article_version")
        or version < (run.state.get("article_version") or 0)
    )


async def stored_topics(db, run, number):
    snapshot = await db.get(ContentTopicRound, (run.id, number))
    if snapshot:
        return snapshot.candidates
    if run.state.get("topic_round") == number:
        return run.state.get("topic_candidates", [])
    return []


async def read_canvas(db, root):
    runs = (await db.scalars(select(ContentRun).where(
        ContentRun.owner_id == root.owner_id,
        (ContentRun.id == root.id) | (ContentRun.root_id == root.id),
    ).order_by(ContentRun.created_at, ContentRun.id))).all()
    for run in runs:
        await expire_interrupted(db, run)
    run_ids = [run.id for run in runs]
    approved = defaultdict(lambda: {"topic_review": set(), "article_review": set()})
    reviewed_articles = defaultdict(set)
    rounds, articles, images = defaultdict(dict), defaultdict(list), {}
    for row in await db.scalars(select(ContentTopicRound).where(ContentTopicRound.workflow_id.in_(run_ids))):
        rounds[row.workflow_id][row.number] = row.candidates
    for row in await db.scalars(select(ContentArticle).where(ContentArticle.workflow_id.in_(run_ids))
                                .order_by(ContentArticle.version)):
        articles[row.workflow_id].append(row)
    for run_id, article_id in await db.execute(select(GeneratedImage.workflow_id, GeneratedImage.article_id)
                                              .where(GeneratedImage.workflow_id.in_(run_ids)).distinct()):
        images[run_id] = article_id
    for action in await db.scalars(select(ContentAction).where(
        ContentAction.workflow_id.in_(run_ids), ContentAction.kind == "review",
    )):
        stage = action.data.get("stage")
        decision = action.data.get("action")
        if stage == "article_review" and decision in {"approve", "reject"}:
            reviewed_articles[action.workflow_id].add(action.data["data"]["article_version"])
        if stage in {"topic_review", "article_review"} and decision == "approve":
            target = "topic_round" if stage == "topic_review" else "article_version"
            approved[action.workflow_id][stage].add(action.data["data"][target])

    nodes, default_id = [], None
    for run in runs:
        origin, state = run.origin or {}, run.state
        kind = origin.get("kind")
        parent = origin.get("parent_node")
        latest_round = state.get("topic_round")
        if latest_round and state.get("topic_candidates"):
            rounds[run.id].setdefault(latest_round, state["topic_candidates"])
        for number, candidates in sorted(rounds[run.id].items()):
            current = run.status == "topic_review_pending" and number == latest_round
            accepted = number in approved[run.id]["topic_review"] or (number == latest_round and state.get("selected_topic"))
            node_id = topic_node(run.id, number)
            nodes.append(dict(id=node_id, kind="topics", run_id=run.id, parent_id=parent, number=number,
                              status="topic_review_pending" if current else "approved" if accepted else "saved",
                              active=current, title=f"选题 · 第 {number} 轮",
                              subtitle=state.get("selected_topic") if accepted and number == latest_round else f"{len(candidates)} 个候选"))
            parent = node_id

        if run.status in TOPIC_STAGES or (not parent and not articles[run.id] and kind != "images"):
            node_id = f"working:{run.id}"
            nodes.append(dict(id=node_id, kind="topics", run_id=run.id, parent_id=parent,
                              status=run.status, active=True, title="选题", subtitle=state.get("error")))
            parent = node_id

        for article in articles[run.id]:
            current = article_review_pending(run, article.version)
            approving = run.status == "approving_article" and article.version == state.get("article_version")
            accepted = (article.version in approved[run.id]["article_review"]
                        or article.version == state.get("approved_article_version"))
            number = article.display_version or article.version
            node_id = article_node(article.id)
            status = run.status if current or approving else "approved" if accepted else "saved"
            nodes.append(dict(id=node_id, kind="article", run_id=run.id, parent_id=parent,
                              article_id=article.id, number=article.version, version=number,
                              status=status,
                              can_plan_images=article_can_plan_images(
                                  run, article.version, article.version in reviewed_articles[run.id]),
                              active=current or approving, title=f"文章 V{number}", subtitle=state.get("selected_topic"),
                              feedback=origin.get("feedback") if article.version == 1 else None))
            parent = node_id

        is_image_stage = (kind == "images" or run.status in IMAGE_STAGES
                          or state.get("failed_node") in {"extract_visuals", "generate_images"})
        if (run.status in WRITING_STAGES or
                (run.status in {"failed", "cancelled"} and not is_image_stage and not articles[run.id]
                 and (kind == "article" or state.get("selected_topic") or state.get("failed_node") == "write_article"))):
            node_id = f"working:{run.id}"
            nodes.append(dict(id=node_id, kind="article", run_id=run.id, parent_id=parent,
                              status=run.status, active=True, title="文章生成", subtitle=state.get("error")))
            parent = node_id

        if is_image_stage or run.id in images:
            source = images.get(run.id) or origin.get("article_id")
            if not source:
                source = next((row.id for row in articles[run.id] if row.version == state.get("approved_article_version")), None)
            plan_id = image_node(run.id)
            nodes.append(dict(id=plan_id, kind="images", run_id=run.id, parent_id=article_node(source) if source else parent,
                              status=run.status, active=True, title=origin.get("title", "原配图"),
                              subtitle=state.get("selected_topic"), article_id=source))
            parent = plan_id
        default_id = parent or default_id

    actionable = [node for node in nodes if node["status"] in ACTIVE_STATUSES | {
        "topic_review_pending", "article_review_pending", "visual_review_pending", "partial_failed", "failed",
    }]
    return {"nodes": nodes, "default_node": actionable[-1]["id"] if actionable else default_id,
            "running": any(run.status in ACTIVE_STATUSES for run in runs),
            "title": root.request["topic_direction"], "selected_topic": root.state.get("selected_topic")}
