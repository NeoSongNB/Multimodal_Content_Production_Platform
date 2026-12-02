import pytest

from app.content import runtime
from test_asset_integration import account, advance_to_article, env, wait_status


async def post(client, owner, path, key, body):
    return await client.post(path, headers={**owner, "Idempotency-Key": key}, json=body)


async def approve(client, owner, url, article):
    result = await post(client, owner, url + "/resume", "approve", {
        "stage": "article_review", "action": "approve", "data": {"article_version": article["article_version"]},
    })
    assert result.status_code == 202, result.text
    await wait_status(client, owner, url, "completed")


async def read_plans(client, owner, url):
    return (await client.get(url + "/outputs", headers=owner)).json()["image_generation_items"]


@pytest.mark.asyncio
async def test_visual_review_generates_only_the_selected_plan(env, monkeypatch):
    client, sessions, _ = env
    owner, _ = await account(client, sessions, "canvas-owner")
    stranger, _ = await account(client, sessions, "canvas-stranger")
    url, original = await advance_to_article(client, owner, {"topic_direction": "旧稿"})
    real_generate = runtime.MockContentProvider.generate
    generated = []

    async def count_image(self, point):
        generated.append(point)
        return await real_generate(self, point)

    monkeypatch.setattr(runtime.MockContentProvider, "generate", count_image)
    await approve(client, owner, url, original)
    assert not await read_plans(client, owner, url)
    assert (await client.get(url + "/canvas", headers=stranger)).status_code == 404

    fork = await post(client, owner, url + "/fork-article", "revise", {
        "article_id": original["article_id"], "feedback": "增加一个例子",
    })
    assert fork.status_code == 202
    run_url = url.rsplit("/", 1)[0] + "/" + fork.json()["run_id"]
    await wait_status(client, owner, run_url, "article_review_pending")
    new = (await client.get(run_url + "/article", headers=owner)).json()
    assert new["display_version"] == 2 and "增加一个例子" in new["content"]
    await approve(client, owner, run_url, new)

    plan_url = url + "/image-plans"
    plan = {"article_id": new["article_id"], "image_count": 2}
    assert (await post(client, owner, plan_url, "too-many", {**plan, "image_count": 3})).status_code == 422
    assert (await post(client, owner, plan_url, "old-contract", {**plan, "slots": [None]})).status_code == 422
    first = await post(client, owner, plan_url, "extract", plan)
    replay = await post(client, owner, plan_url, "extract", plan)
    assert first.status_code == replay.status_code == 202 and first.json() == replay.json()
    assert (await post(client, owner, plan_url, "extract", {**plan, "image_count": 1})).status_code == 409
    node_id = first.json()["node_id"]
    image_url = url.rsplit("/", 1)[0] + "/" + node_id.split(":")[1]
    await wait_status(client, owner, image_url, "visual_review_pending")
    first_plan, second_plan = await read_plans(client, owner, image_url)
    assert not generated and all(item["status"] == "planned" for item in (first_plan, second_plan))

    submit = image_url + "/generate-image"
    chosen = {"image_item_id": second_plan["id"]}
    assert (await post(client, stranger, submit, "generate", chosen)).status_code == 404
    assert (await post(client, owner, submit, "generate", chosen)).status_code == 202
    await wait_status(client, owner, image_url, "visual_review_pending")
    assert (await post(client, owner, submit, "generate", chosen)).status_code == 202
    assert (await post(client, owner, submit, "duplicate", chosen)).status_code == 409
    unselected, selected = await read_plans(client, owner, image_url)
    assert unselected == first_plan and selected["asset_id"]
    assert generated == [second_plan["visual_point"]]

    canvas = (await client.get(url + "/canvas", headers=owner)).json()
    nodes = {node["id"]: node for node in canvas["nodes"]}
    assert canvas["running"] is False and nodes[node_id]["status"] == "visual_review_pending"
    assert nodes["article:" + new["article_id"]]["parent_id"] == "article:" + original["article_id"]
    assert nodes[node_id]["parent_id"] == "article:" + new["article_id"]
    assert (await client.get(url + "/article", headers=owner)).json() == original


@pytest.mark.asyncio
async def test_saved_article_can_create_its_own_plan_after_newer_version_has_images(env, monkeypatch):
    client, sessions, _ = env
    owner, _ = await account(client, sessions, "canvas-historical-article")
    url, original = await advance_to_article(client, owner, {"topic_direction": "滑板入门"})
    plan_url = url + "/image-plans"
    old_plan = {"article_id": original["article_id"], "image_count": 1}
    assert (await post(client, owner, plan_url, "draft-plan", old_plan)).status_code == 409

    rewrite = await post(client, owner, url + "/resume/stream", "rewrite", {
        "stage": "article_review", "action": "reject",
        "data": {"article_version": original["article_version"], "feedback": "补充护具细节"},
    })
    assert rewrite.status_code == 200 and '"done"' in rewrite.text
    await wait_status(client, owner, url, "article_review_pending")
    revised = (await client.get(url + "/article", headers=owner)).json()
    assert revised["content"] != original["content"]
    original_node = "article:" + original["article_id"]
    revised_node = "article:" + revised["article_id"]
    pending_canvas = (await client.get(url + "/canvas", headers=owner)).json()
    nodes = {node["id"]: node for node in pending_canvas["nodes"]}
    assert nodes[original_node]["status"] == "saved" and nodes[original_node]["can_plan_images"]
    assert nodes[revised_node]["status"] == "article_review_pending" and not nodes[revised_node]["can_plan_images"]
    await approve(client, owner, url, revised)

    extracted = []
    extract = runtime.MockContentProvider.extract_visuals

    async def capture_source(self, article, count):
        extracted.append((article, count))
        return await extract(self, article, count)

    monkeypatch.setattr(runtime.MockContentProvider, "extract_visuals", capture_source)

    async def image_plan(key, body):
        response = await post(client, owner, plan_url, key, body)
        assert response.status_code == 202, response.text
        node_id = response.json()["node_id"]
        run_url = url.rsplit("/", 1)[0] + "/" + node_id.split(":")[1]
        await wait_status(client, owner, run_url, "visual_review_pending")
        (visual,) = await read_plans(client, owner, run_url)
        generated = await post(client, owner, run_url + "/generate-image", "generate", {"image_item_id": visual["id"]})
        assert generated.status_code == 202
        await wait_status(client, owner, run_url, "completed")
        (image,) = await read_plans(client, owner, run_url)
        assert image["status"] == "completed" and image["asset_id"]
        return node_id, run_url, image["asset_id"]

    new_plan_id, new_plan_url, new_asset = await image_plan("newer-images", {
        "article_id": revised["article_id"], "image_count": 1,
    })
    old_plan_id, _, old_asset = await image_plan("older-images", old_plan)
    replay = await post(client, owner, plan_url, "older-images", old_plan)
    assert replay.status_code == 202 and replay.json()["node_id"] == old_plan_id
    assert extracted == [(revised["content"], 1), (original["content"], 1)]
    assert old_asset != new_asset
    (new_image,) = (await client.get(new_plan_url + "/outputs", headers=owner)).json()["image_generation_items"]
    assert new_image["asset_id"] == new_asset

    canvas = (await client.get(url + "/canvas", headers=owner)).json()
    nodes = {node["id"]: node for node in canvas["nodes"]}
    assert nodes[original_node]["status"] == "saved" and nodes[original_node]["can_plan_images"]
    assert nodes[revised_node]["status"] == "approved" and nodes[revised_node]["can_plan_images"]
    assert nodes[old_plan_id]["parent_id"] == original_node
    assert nodes[new_plan_id]["parent_id"] == revised_node
    assert (await client.get(url + "/article?version=1", headers=owner)).json() == original
    assert (await client.get(url + "/article", headers=owner)).json() == revised
    history = (await client.get(url + "/history", headers=owner)).json()
    assert [(item["action"], item["data"]["article_version"]) for item in history
            if item["stage"] == "article_review"] == [("reject", 1), ("approve", 2)]


@pytest.mark.asyncio
async def test_failed_image_plan_opens_on_its_retryable_node_and_preserves_article(env, monkeypatch):
    client, sessions, _ = env
    owner, _ = await account(client, sessions, "canvas-image-retry")
    url, original = await advance_to_article(client, owner, {"topic_direction": "配图失败"})
    await approve(client, owner, url, original)

    async def fail_image(self, point):
        raise RuntimeError("simulated image failure")

    with monkeypatch.context() as failing:
        failing.setattr(runtime.MockContentProvider, "generate", fail_image)
        plan = await post(client, owner, url + "/image-plans", "generate", {
            "article_id": original["article_id"], "image_count": 1,
        })
        assert plan.status_code == 202, plan.text
        node_id = plan.json()["node_id"]
        run_id = node_id.split(":")[1]
        image_url = url.rsplit("/", 1)[0] + "/" + run_id
        await wait_status(client, owner, image_url, "visual_review_pending")
        (visual,) = await read_plans(client, owner, image_url)
        assert (await post(client, owner, image_url + "/generate-image", "generate", {
            "image_item_id": visual["id"],
        })).status_code == 202
        await wait_status(client, owner, image_url, "failed")

    canvas = (await client.get(url + "/canvas", headers=owner)).json()
    assert canvas["default_node"] == node_id
    (plan_node,) = (node for node in canvas["nodes"] if node["run_id"] == run_id)
    assert plan_node["id"] == node_id and plan_node["kind"] == "images" and plan_node["status"] == "failed"
    assert plan_node["parent_id"] == "article:" + original["article_id"]

    (failed,) = (await client.get(image_url + "/outputs", headers=owner)).json()["image_generation_items"]
    assert failed["status"] == "failed"
    retry = await post(client, owner, image_url + "/retry", "retry", {"image_item_ids": [failed["id"]]})
    assert retry.status_code == 202, retry.text
    await wait_status(client, owner, image_url, "completed")
    (result,) = (await client.get(image_url + "/outputs", headers=owner)).json()["image_generation_items"]
    assert result["id"] == failed["id"] and result["asset_id"]
    assert (await client.get(url + "/article", headers=owner)).json() == original


@pytest.mark.asyncio
async def test_fork_picks_saved_topic_without_regeneration_and_hides_branches_from_list(env, monkeypatch):
    client, sessions, _ = env
    owner, _ = await account(client, sessions, "canvas-topics")
    url, original = await advance_to_article(client, owner, {"topic_direction": "两个方向"})
    await approve(client, owner, url, original)
    topics = (await client.get(url + "/topics?round=1", headers=owner)).json()["topic_candidates"]

    async def unexpected_plan(*args):
        pytest.fail("forking an existing topic round should reuse its candidates")

    monkeypatch.setattr(runtime.MockContentProvider, "plan_topics", unexpected_plan)
    fork = await post(client, owner, url + "/fork-topic", "fork-topics", {
        "source_run_id": url.rsplit("/", 1)[1], "topic_round": 1,
    })
    assert fork.status_code == 202, fork.text
    branch_id = fork.json()["node_id"].split(":")[1]
    branch = url.rsplit("/", 1)[0] + "/" + branch_id
    assert (await client.get(branch + "/topics?round=1", headers=owner)).json()["topic_candidates"] == topics
    chosen = await post(client, owner, branch + "/resume/stream", "pick", {
        "stage": "topic_review", "action": "approve",
        "data": {"topic_round": 1, "selected_topic_id": topics[1]["id"]},
    })
    assert chosen.status_code == 200 and '"llm_token"' in chosen.text, chosen.text
    await wait_status(client, owner, branch, "article_review_pending")
    draft = (await client.get(branch + "/article", headers=owner)).json()
    assert topics[1]["title"] in draft["content"] and draft["display_version"] == 2
    listing = (await client.get(url.rsplit("/", 1)[0], headers=owner)).json()
    assert listing["total"] == 1 and listing["items"][0]["workflow_id"] != branch_id
