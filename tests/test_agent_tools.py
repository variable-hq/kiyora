"""The tool serialization and client behaviour, exercised without the MCP SDK.

`tests/test_mcp_server.py` covers the SDK boundary and `tests/test_agent_policy.py` the
server-enforced scope and queue limits; the client headers, wait budget and result
shape are checked here.
"""
from __future__ import annotations

import time
from typing import Any

import pytest
from fake_kiyora import FakeKiyora, client
from pydantic import ValidationError

from app import agent_tools
from app.agent_tools import AgentAPI, AgentToolError, Settings


@pytest.fixture
async def fake():
    return FakeKiyora()


@pytest.fixture
async def make_api(fake):
    clients = []

    def make(**settings: Any) -> AgentAPI:
        http = client(fake)
        clients.append(http)
        return AgentAPI(Settings(url="http://kiyora.test", **settings), http)

    yield make
    for http in clients:
        await http.aclose()


async def run(api: AgentAPI, tool_name: str, **arguments: Any) -> Any:
    return await agent_tools.get_tool(tool_name).invoke(api, arguments)


async def test_status_reports_readiness_and_queue(fake, make_api):
    fake.queue = {"queue_depth": 2, "running": 1}
    data = await run(make_api(), "kiyora_status")
    assert data["comfy"] == {"state": "ready", "ok": True}
    assert data["queued"] == 2 and data["running"] == 1
    assert data["paid_enabled_for_agents"] is False


def test_registry_leaves_out_destructive_actions_and_honours_read_only():
    everything = {t.name for t in agent_tools.tools(Settings(url=""))}
    forbidden = ("delete", "stop", "restart", "settings", "upload", "stack")
    assert not [n for n in everything if any(word in n for word in forbidden)]
    read_only = {t.name for t in agent_tools.tools(Settings(url="", read_only=True))}
    assert "kiyora_status" in read_only and "kiyora_studio_get_project" in read_only
    assert not read_only & {"kiyora_generate", "kiyora_cancel_job", "kiyora_studio_lock"}
    kira = {t.name for t in agent_tools.tools(Settings(url=""), kira=True)}
    assert "kiyora_status" not in kira and "kiyora_generate" in kira
    assert "kiyora_models_status" in read_only
    assert "kiyora_model_requirements" in read_only
    assert "kiyora_find_model_file" in read_only
    assert "kiyora_list_recipes" in read_only
    assert "kiyora_reload_profiles" not in read_only
    assert not read_only & {
        "kiyora_save_recipe", "kiyora_studio_apply_recipe",
        "kiyora_studio_set_palette",
    }
    assert "kiyora_image_palette" in read_only
    assert "kiyora_studio_set_palette" in everything
    assert {"kiyora_image_palette", "kiyora_studio_set_palette"} <= kira
    assert "kiyora_reload_profiles" in everything and "kiyora_reload_profiles" in kira
    assert {"kiyora_save_recipe", "kiyora_studio_apply_recipe"} <= everything
    assert {"kiyora_list_recipes", "kiyora_save_recipe", "kiyora_studio_apply_recipe"} <= kira
    assert "kiyora_studio_extract" in kira
    assert "kiyora_studio_extract" in everything and "kiyora_studio_extract" not in read_only


async def test_invoke_validates_arguments_and_fills_defaults(make_api):
    with pytest.raises(ValidationError):
        await run(make_api(), "kiyora_generate", profile="sdxl_fast")
    with pytest.raises(ValidationError):
        await run(make_api(), "kiyora_generate", profile="sdxl_fast", prompt="x", extra=1)
    schema = agent_tools.get_tool("kiyora_generate").input_schema
    assert schema["required"] == ["profile", "prompt"]
    assert "api" not in schema["properties"]


async def test_profiles_hide_paid_unless_enabled(make_api):
    local = await run(make_api(), "kiyora_list_profiles")
    assert [p["id"] for p in local["profiles"]] == ["sdxl_fast"]
    both = await run(make_api(allow_paid=True), "kiyora_list_profiles")
    by_id = {p["id"]: p for p in both["profiles"]}
    assert by_id["qwen_image_paid"]["paid"] is True and by_id["sdxl_fast"]["paid"] is False
    assert by_id["sdxl_fast"]["presets"]["quality"]["options"] == ["draft"]


async def test_models_status_reports_missing_profiles_and_operations(make_api):
    data = await run(make_api(), "kiyora_models_status")
    assert data["models_root"]["path"] == "/mnt/ai/models"
    assert data["missing_profiles"] == [{
        "profile_id": "sdxl_photo",
        "paths": ["checkpoints/juggernaut.safetensors"],
    }]
    assert data["inventory"]["files"][0]["relative_path"] == (
        "checkpoints/sdxl_fast.safetensors"
    )
    assert data["operations"][0]["operation_id"] == "op-1"


async def test_models_status_returns_every_inventory_folder(fake, make_api):
    fake.inventory = {
        **fake.inventory,
        "folders": [{"name": f"folder_{index}"} for index in range(49)],
    }
    data = await run(make_api(), "kiyora_models_status")
    assert len(data["folders"]) == 49


async def test_model_requirements_validates_and_reports_profiles(make_api):
    with pytest.raises(AgentToolError, match="Provide profile or filename"):
        await run(make_api(), "kiyora_model_requirements")
    with pytest.raises(AgentToolError, match="plain relative filename"):
        await run(make_api(), "kiyora_model_requirements", filename="../secret")
    with pytest.raises(AgentToolError, match="Unknown profile"):
        await run(make_api(), "kiyora_model_requirements", profile="missing")
    profile = await run(make_api(), "kiyora_model_requirements", profile="sdxl_photo")
    assert profile["requires_models"] == ["checkpoints/juggernaut.safetensors"]
    assert profile["missing_models"] == ["checkpoints/juggernaut.safetensors"]
    by_name = await run(
        make_api(), "kiyora_model_requirements", filename="juggernaut.safetensors",
    )
    assert by_name["profiles"][0]["profile_id"] == "sdxl_photo"
    assert by_name["missing_paths"] == ["checkpoints/juggernaut.safetensors"]
    assert by_name["files"][0]["relative_path"] == (
        "diffusion_models/juggernaut.safetensors"
    )


async def test_find_model_file_matches_files_and_near_misses(make_api):
    result = await run(make_api(), "kiyora_find_model_file", query="juggernaut")
    assert len(result["candidates"]) <= 20
    near = next(
        item for item in result["candidates"] if item["kind"] == "near_miss"
    )
    assert near["reason"] == "wrong_folder"
    assert "Move or symlink" in near["suggestion"]
    file = next(
        item
        for item in result["candidates"]
        if item["relative_path"] == "diffusion_models/juggernaut.safetensors"
    )
    assert file["suggestion"]
    with pytest.raises(AgentToolError, match="must not be empty"):
        await run(make_api(), "kiyora_find_model_file", query=" ")


async def test_reload_profiles_compares_availability(fake, make_api):
    import copy

    after = copy.deepcopy(fake.inventory)
    after["profiles"][1]["available"] = True
    after["profiles"][1]["missing_models"] = []
    fake.reload_inventory = after
    result = await run(make_api(), "kiyora_reload_profiles")
    assert result == {
        "reloaded": True,
        "newly_available": [{
            "profile_id": "sdxl_photo",
            "name": "SDXL (Juggernaut)",
        }],
        "available_profiles": [
            {"profile_id": "sdxl_fast", "name": "SDXL (Fast)"},
            {"profile_id": "sdxl_photo", "name": "SDXL (Juggernaut)"},
        ],
        "remaining_missing": [],
    }
    assert [call[:2] for call in fake.calls if call[1] == "/api/profiles/reload"] == [
        ("POST", "/api/profiles/reload")
    ]


async def test_reload_profiles_uses_previously_observed_availability(fake, make_api):
    import copy

    api = make_api()
    await run(api, "kiyora_models_status")
    # The file was copied before the reload, so even the first live inventory
    # already sees it; the delta must still come from the earlier observation.
    copied = copy.deepcopy(fake.inventory)
    copied["profiles"][1]["available"] = True
    copied["profiles"][1]["missing_models"] = []
    fake.inventory = copied
    result = await run(api, "kiyora_reload_profiles")
    assert result["newly_available"] == [{
        "profile_id": "sdxl_photo",
        "name": "SDXL (Juggernaut)",
    }]
    assert result["available_profiles"] == [
        {"profile_id": "sdxl_fast", "name": "SDXL (Fast)"},
        {"profile_id": "sdxl_photo", "name": "SDXL (Juggernaut)"},
    ]


async def test_reload_profiles_reports_current_availability_without_a_prior_snapshot(
    fake, make_api,
):
    import copy

    copied = copy.deepcopy(fake.inventory)
    copied["profiles"][1]["available"] = True
    copied["profiles"][1]["missing_models"] = []
    fake.inventory = copied
    result = await run(make_api(), "kiyora_reload_profiles")
    assert result["newly_available"] == []
    assert result["available_profiles"] == [
        {"profile_id": "sdxl_fast", "name": "SDXL (Fast)"},
        {"profile_id": "sdxl_photo", "name": "SDXL (Juggernaut)"},
    ]


async def test_list_recipes_tool_returns_slim_style_fields(fake, make_api):
    fake.recipes = [{
        "id": "r1",
        "name": "Anime",
        "description": "A look",
        "profile": "flux3_edit",
        "prompt": "",
        "style": "x" * 900,
        "style_negative": "y" * 300,
        "presets": {"quality": "high"},
        "params": {"steps": 8},
        "loras": [],
    }]
    result = await run(make_api(), "kiyora_list_recipes")
    recipe = result["recipes"][0]
    assert recipe["id"] == "r1"
    assert recipe["name"] == "Anime"
    assert recipe["description"] == "A look"
    assert recipe["profile"] == "flux3_edit"
    assert len(recipe["style"]) == 400
    assert len(recipe["style_negative"]) == 200
    assert recipe["has_starter_prompt"] is False
    assert "prompt" not in recipe


async def test_save_recipe_tool_creates_with_style(fake, make_api):
    fake.recipes = []
    result = await run(
        make_api(), "kiyora_save_recipe",
        name="Anime", profile="flux3_edit",
        style="anime {prompt}", style_negative="photo",
    )
    body = fake.posts[-1]
    assert body["style"] == "anime {prompt}"
    assert body["style_negative"] == "photo"
    assert body["profile"] == "flux3_edit"
    assert "prompt_suffix" not in body
    assert result["style"] == "anime {prompt}"


async def test_save_recipe_tool_update_keeps_unpassed_fields(fake, make_api):
    fake.recipes = [{
        "id": "r1",
        "name": "Anime",
        "description": "A look",
        "profile": "flux3_edit",
        "prompt": "a fox",
        "style": "old style",
        "style_negative": "photo",
        "presets": {"quality": "high"},
        "params": {"steps": 8},
        "loras": [{"id": "anime-style", "weight": 0.8}],
        "references": [{"kind": "image", "name": "pose.png"}],
    }]
    await run(
        make_api(), "kiyora_save_recipe",
        recipe_id="r1", style="new {prompt}",
    )
    body = fake.posts[-1]
    assert body["style"] == "new {prompt}"
    assert body["loras"] == [{"id": "anime-style", "weight": 0.8}]
    assert body["presets"] == {"quality": "high"}
    assert body["params"] == {"steps": 8}
    assert body["prompt"] == "a fox"
    assert body["description"] == "A look"
    assert body["style_negative"] == "photo"
    assert body["references"] == [{"kind": "image", "name": "pose.png"}]


async def test_save_recipe_tool_empty_string_clears(fake, make_api):
    fake.recipes = [{
        "id": "r1",
        "name": "Anime",
        "description": "A look",
        "profile": "flux3_edit",
        "style": "old style",
        "style_negative": "photo",
    }]
    await run(
        make_api(), "kiyora_save_recipe",
        recipe_id="r1", style_negative="",
    )
    body = fake.posts[-1]
    assert body["style_negative"] == ""
    assert body["description"] == "A look"


async def test_save_recipe_tool_unknown_id_errors(fake, make_api):
    fake.recipes = []
    with pytest.raises(AgentToolError, match="Recipe not found"):
        await run(
            make_api(), "kiyora_save_recipe",
            recipe_id="missing", style="anime",
        )


async def test_apply_recipe_tool_never_queues_a_job(fake, make_api):
    result = await run(
        make_api(), "kiyora_studio_apply_recipe",
        project_id="p1", item_id="i1", recipe_id="r1",
    )
    assert not any(path == "/api/jobs" for _, path, _ in fake.calls)
    recipe_calls = [
        (path, body) for method, path, body in fake.calls
        if method == "POST" and path.endswith("/items/i1/recipe")
    ]
    assert recipe_calls == [
        ("/api/studio/projects/p1/items/i1/recipe", {"recipe_id": "r1"})
    ]
    assert result["id"] == "p1"


async def test_generate_queues_a_job_tagged_with_its_source(fake, make_api):
    result = await run(
        make_api(), "kiyora_generate",
        profile="sdxl_fast", prompt="a teapot", presets={"quality": "draft"},
    )
    assert result["id"] == "j1"
    assert fake.posts[0]["source"] == "mcp" and fake.posts[0]["presets"] == {"quality": "draft"}


async def test_policy_headers_ask_the_server_to_enforce_scope_and_queue(fake, make_api):
    await run(make_api(max_queue=4), "kiyora_get_job", job_id="j1")
    await run(make_api(allow_paid=True, max_queue=6), "kiyora_get_job", job_id="j1")
    local, paid = fake.headers
    assert local["x-kiyora-agent-scope"] == "local" and local["x-kiyora-agent-queue-limit"] == "4"
    assert "x-kiyora-agent-scope" not in paid and paid["x-kiyora-agent-queue-limit"] == "6"


async def test_generate_can_wait_for_the_result(monkeypatch, make_api):
    monkeypatch.setattr(agent_tools, "POLL_S", 0.01)
    data = await run(
        make_api(), "kiyora_generate", profile="sdxl_fast", prompt="x", wait_seconds=5,
    )
    assert data["status"] == "succeeded"
    assert data["outputs"][0]["url"] == "http://kiyora.test/media/outputs/j1/a.png"
    assert data["outputs"][0]["download_name"] == "kiyora_v1.0_x.png"


async def test_api_errors_become_tool_errors(make_api):
    with pytest.raises(AgentToolError, match="Job not found"):
        await run(make_api(), "kiyora_get_job", job_id="missing")


async def test_image_palette_tool_rejects_chat_latest_outside_chat(fake, make_api):
    with pytest.raises(AgentToolError, match="only available in Kira chat"):
        await run(make_api(), "kiyora_image_palette", source="chat:latest")
    assert not fake.calls

    result = await run(
        make_api(), "kiyora_image_palette", source="job:j1", count=3,
    )
    assert result["colors"][0]["hex"] == "#2E3440"
    assert fake.calls[-1][0:2] == ("GET", "/api/studio/palettes/measure")


async def test_set_palette_tool_project_and_item(temp_db_for_api):
    import httpx

    import app.main as main
    from app import db, studio

    project = studio.create_project(
        "Palette project", "single", {"description": "keep me"},
    )
    item = studio.add_items(project["id"], [{
        "prompt": "scene",
        "params": {"seed": 42, "negative": "soft light"},
    }])[0]
    async with main.app.router.lifespan_context(main.app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app),
        base_url="http://kiyora.test",
    ) as http:
        api = AgentAPI(Settings(url="http://kiyora.test"), http)
        saved = await run(
            api,
            "kiyora_studio_set_palette",
            project_id=project["id"],
            palette={"preset": "rustic"},
        )
        assert saved["id"] == project["id"]
        stored = db.get_project(project["id"])
        assert stored["settings"]["palette"]["preset"] == "rustic"
        assert stored["settings"]["description"] == "keep me"

        off = await run(
            api,
            "kiyora_studio_set_palette",
            project_id=project["id"],
            palette=False,
            item_id=item["id"],
        )
        assert off["id"] == project["id"]
        params = db.get_project_item(item["id"])["params"]
        assert params["palette"] is False
        assert params["seed"] == 42
        assert params["negative"] == "soft light"

        inherited = await run(
            api,
            "kiyora_studio_set_palette",
            project_id=project["id"],
            palette=None,
            item_id=item["id"],
        )
        assert inherited["id"] == project["id"]
        params = db.get_project_item(item["id"])["params"]
        assert "palette" not in params
        assert params["seed"] == 42


async def test_set_palette_tool_is_a_write():
    read_only = {
        tool.name for tool in agent_tools.tools(Settings(url="", read_only=True))
    }
    everything = {tool.name for tool in agent_tools.tools(Settings(url=""))}
    assert "kiyora_studio_set_palette" in everything
    assert "kiyora_studio_set_palette" not in read_only
    assert "kiyora_image_palette" in read_only


async def test_an_accepted_job_keeps_its_id_when_watching_it_fails(fake, make_api):
    fake.fail_reads = True
    data = await run(
        make_api(), "kiyora_generate", profile="sdxl_fast", prompt="x", wait_seconds=5,
    )
    assert data["id"] == "j1" and data["status"] == "queued"
    assert "accepted" in data["warning"] and "Do not resubmit" in data["warning"]
    assert len(fake.posts) == 1


async def test_a_slow_status_read_cannot_outlive_the_wait_budget(fake, make_api):
    fake.read_delay = 0.5
    started = time.monotonic()
    data = await run(
        make_api(max_wait_s=0.05), "kiyora_generate",
        profile="sdxl_fast", prompt="x", wait_seconds=30,
    )
    assert time.monotonic() - started < 0.3
    assert data["id"] == "j1" and data["status"] == "queued" and "warning" not in data


async def test_a_draft_shares_one_wait_budget_across_its_takes(monkeypatch, fake, make_api):
    monkeypatch.setattr(agent_tools, "POLL_S", 0.01)
    fake.read_delay = 0.15
    started = time.monotonic()
    data = await run(
        make_api(max_wait_s=0.2), "kiyora_studio_draft",
        project_id="p2", prompt="x", count=2, wait_seconds=30,
    )
    assert time.monotonic() - started < 0.6
    assert [t["id"] for t in data["takes"]] == ["j1", "j2"]
    assert "j2" not in fake.polled


async def test_a_standalone_wait_enforces_its_budget_on_the_first_read(fake, make_api):
    fake.read_delay = 0.5
    started = time.monotonic()
    with pytest.raises(AgentToolError, match=r"Job j1.*no state was read"):
        await run(make_api(max_wait_s=0.1), "kiyora_wait_for_job", job_id="j1", timeout_seconds=1)
    assert time.monotonic() - started < 0.4


async def test_a_zero_timeout_wait_is_one_snapshot(fake, make_api):
    fake.read_delay = 0.05
    data = await run(make_api(), "kiyora_wait_for_job", job_id="j1", timeout_seconds=0)
    assert data["id"] == "j1" and data["status"] == "running"


async def test_writes_are_refused_by_a_server_that_cannot_enforce_agent_limits(fake, make_api):
    fake.agent_policy = None
    api = make_api()
    with pytest.raises(AgentToolError, match="too old to enforce agent limits"):
        await run(api, "kiyora_generate", profile="sdxl_fast", prompt="x")
    assert not fake.posts
    assert (await run(api, "kiyora_get_job", job_id="j1"))["id"] == "j1"


async def test_support_is_rechecked_before_every_write_across_a_server_downgrade(fake, make_api):
    api = make_api()
    await run(api, "kiyora_generate", profile="sdxl_fast", prompt="x")
    assert len(fake.posts) == 1

    fake.agent_policy = None  # the same URL now answers from an older server
    with pytest.raises(AgentToolError, match="too old to enforce agent limits"):
        await run(api, "kiyora_generate", profile="sdxl_fast", prompt="y")
    assert len(fake.posts) == 1

    fake.agent_policy = 1  # and recovers when the current server is back
    await run(api, "kiyora_generate", profile="sdxl_fast", prompt="z")
    assert len(fake.posts) == 2


async def test_an_unverifiable_server_is_not_called_too_old(fake, make_api):
    api = make_api()
    fake.queue_status = 401
    with pytest.raises(AgentToolError, match="rejected the token") as rejected:
        await run(api, "kiyora_generate", profile="sdxl_fast", prompt="x")
    assert "too old" not in str(rejected.value)

    fake.queue_status = 500
    with pytest.raises(AgentToolError, match="Could not verify") as unverified:
        await run(api, "kiyora_generate", profile="sdxl_fast", prompt="x")
    assert "too old" not in str(unverified.value)

    fake.queue_status = None
    fake.queue_unreachable = True
    with pytest.raises(AgentToolError, match="not reachable") as unreachable:
        await run(api, "kiyora_generate", profile="sdxl_fast", prompt="x")
    assert "too old" not in str(unreachable.value)
    assert not fake.posts


async def test_a_partly_queued_draft_returns_its_takes_and_says_what_is_left(fake, make_api):
    fake.draft_partial = True
    data = await run(make_api(), "kiyora_studio_draft", project_id="p2", prompt="x", count=2)
    assert data["item_id"] == "i1" and [t["id"] for t in data["takes"]] == ["j1"]
    assert "Only 1 of 2" in data["warning"] and "count=1" in data["warning"]


def _extract_posts(fake: FakeKiyora) -> list[Any]:
    return [
        body for method, path, body in fake.calls
        if method == "POST" and path.endswith("/extract")
    ]


async def test_studio_extract_tool_files_finished_extraction(fake, make_api):
    data = await run(
        make_api(), "kiyora_studio_extract",
        project_id="p1", item_id="i1", target="the red chair",
    )
    assert data["status"] == "succeeded"
    assert data["asset"] == {"id": "asset-1", "name": "Red chair"}
    assert _extract_posts(fake) == [{"target": "the red chair"}]
    filing = [
        body for method, path, body in fake.calls
        if method == "POST" and path == "/api/studio/projects/p1/assets"
    ]
    assert filing == [{"job_id": data["id"]}]


async def test_studio_extract_tool_returns_queued_job_without_filing(fake, make_api):
    fake.extract_status = "queued"
    data = await run(
        make_api(), "kiyora_studio_extract",
        project_id="p1", item_id="i1", target="the red chair", wait_seconds=0,
    )
    assert data["id"] == "ext1" and data["status"] == "queued"
    assert data["filing"] == "pending"
    assert "job_id" in data["note"]
    assert not [
        path for method, path, _ in fake.calls
        if method == "POST" and path.endswith("/assets")
    ]


async def test_studio_extract_tool_timeout_returns_pending(monkeypatch, fake, make_api):
    fake.extract_status = "running"
    fake.read_delay = 0.5
    started = time.monotonic()
    data = await run(
        make_api(max_wait_s=0.05), "kiyora_studio_extract",
        project_id="p1", item_id="i1", target="the red chair", wait_seconds=30,
    )
    assert time.monotonic() - started < 0.4
    assert data["id"] == "ext1" and data["status"] == "running"
    assert data["filing"] == "pending"
    assert not [
        path for method, path, _ in fake.calls
        if method == "POST" and path.endswith("/assets")
    ]

    fake.read_delay = 0.0
    fake.extract_jobs["ext1"]["status"] = "succeeded"
    filed = await run(
        make_api(), "kiyora_studio_extract", project_id="p1", job_id="ext1",
    )
    assert filed["status"] == "succeeded"
    assert filed["asset"]["name"] == "Red chair"
    assert len(_extract_posts(fake)) == 1


async def test_studio_extract_tool_retries_failed_filing_by_job_id(fake, make_api):
    fake.asset_failures = 1
    failed = await run(
        make_api(), "kiyora_studio_extract",
        project_id="p1", item_id="i1", target="the red chair",
    )
    assert failed["status"] == "succeeded" and failed["filing"] == "failed"
    assert "filing failed" in failed["error"] and "job_id" in failed["note"]
    assert len(_extract_posts(fake)) == 1

    filed = await run(
        make_api(), "kiyora_studio_extract", project_id="p1", job_id="ext1",
    )
    assert filed["asset"]["name"] == "Red chair"
    assert len(_extract_posts(fake)) == 1


async def test_studio_extract_tool_reports_already_filed_job(fake, make_api):
    fake.already_filed = True
    data = await run(
        make_api(), "kiyora_studio_extract",
        project_id="p1", item_id="i1", target="the red chair",
    )
    assert data["filing"] == "done" and "asset" not in data


async def test_studio_extract_tool_rejects_foreign_job_id(fake, make_api):
    fake.extract_jobs["other-job"] = {
        "project_id": "other", "status": "succeeded",
        "name": "Blue cup", "target": "blue cup",
    }
    with pytest.raises(AgentToolError, match="not a Studio extraction"):
        await run(
            make_api(), "kiyora_studio_extract", project_id="p1", job_id="other-job",
        )
    with pytest.raises(AgentToolError, match="not a Studio extraction"):
        await run(make_api(), "kiyora_studio_extract", project_id="p1", job_id="j1")
    assert not fake.posts


async def test_studio_extract_tool_treats_removed_old_member_as_filed(fake, make_api):
    fake.extract_jobs["old-job"] = {
        "project_id": "p1",
        "status": "succeeded",
        "name": "Red chair",
        "target": "the red chair",
        "params": {"extract": {
            "target": "the red chair",
            "name": "Red chair",
            "item_id": "i1",
            "filed_asset_id": "removed-asset",
        }},
    }
    fake.empty_filing_detail = True
    data = await run(
        make_api(), "kiyora_studio_extract", project_id="p1", job_id="old-job",
    )
    assert data["filing"] == "done"
    assert "asset" not in data and data.get("error") is None and "note" not in data
    assert not _extract_posts(fake)
    assert fake.filed_assets == {}
    filing = [
        body for method, path, body in fake.calls
        if method == "POST" and path == "/api/studio/projects/p1/assets"
    ]
    assert filing == [{"job_id": "old-job"}]


async def test_studio_extract_tool_keeps_unmarked_missing_filing_retryable(fake, make_api):
    fake.extract_jobs["unfiled-job"] = {
        "project_id": "p1",
        "status": "succeeded",
        "name": "Red chair",
        "target": "the red chair",
        "params": {"extract": {
            "target": "the red chair",
            "name": "Red chair",
            "item_id": "i1",
        }},
    }
    fake.empty_filing_detail = True
    data = await run(
        make_api(), "kiyora_studio_extract", project_id="p1", job_id="unfiled-job",
    )
    assert data["filing"] == "failed"
    assert data["error"] == "The cut-out was not filed."
    assert "job_id" in data["note"]
    assert not _extract_posts(fake)
