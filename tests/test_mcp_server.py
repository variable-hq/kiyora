"""The MCP SDK boundary: tool registration, one invocation and error translation.

Tool policy lives in `tests/test_agent_tools.py`. CI installs the `mcp` extra
(requirements-mcp.lock), so a missing SDK there is a failure, not a skip.
"""
from __future__ import annotations

import os
from typing import Any

import pytest
from fake_kiyora import FakeKiyora, client

if os.environ.get("CI"):
    from mcp import Client
else:
    Client = pytest.importorskip("mcp").Client

from app import mcp_server


@pytest.fixture
async def fake():
    return FakeKiyora()


@pytest.fixture
async def make_server(fake):
    clients = []

    def make(**settings: Any):
        http = client(fake)
        clients.append(http)
        return mcp_server.build_server(mcp_server.Settings(url="http://kiyora.test", **settings), http)

    yield make
    for http in clients:
        await http.aclose()


async def test_tools_are_registered_with_schemas_and_read_only_hints(make_server):
    async with Client(make_server()) as sdk:
        tools = {t.name: t for t in (await sdk.list_tools()).tools}
    generate = tools["kiyora_generate"]
    assert generate.input_schema["required"] == ["profile", "prompt"]
    assert "api" not in generate.input_schema["properties"]
    assert generate.annotations.read_only_hint is False
    assert tools["kiyora_get_job"].annotations.read_only_hint is True
    assert tools["kiyora_models_status"].annotations.read_only_hint is True
    assert tools["kiyora_reload_profiles"].annotations.read_only_hint is False
    assert tools["kiyora_image_palette"].annotations.read_only_hint is True
    assert tools["kiyora_studio_set_palette"].annotations.read_only_hint is False
    assert "kiyora_get_output" in tools


async def test_read_only_mode_hides_every_write_tool(make_server):
    async with Client(make_server(read_only=True)) as sdk:
        names = {t.name for t in (await sdk.list_tools()).tools}
    assert "kiyora_status" in names and "kiyora_get_output" in names
    assert "kiyora_models_status" in names
    assert "kiyora_reload_profiles" not in names
    assert "kiyora_list_recipes" in names
    assert "kiyora_image_palette" in names
    assert not names & {
        "kiyora_generate", "kiyora_cancel_job", "kiyora_studio_draft",
        "kiyora_save_recipe", "kiyora_studio_apply_recipe",
        "kiyora_studio_set_palette",
    }


async def test_model_status_tool_runs_through_mcp(make_server):
    async with Client(make_server()) as sdk:
        result = await sdk.call_tool("kiyora_models_status", {})
    assert not result.is_error
    assert result.structured_content["models_root"]["path"] == "/mnt/ai/models"
    assert result.structured_content["missing_profiles"][0]["profile_id"] == (
        "sdxl_photo"
    )


async def test_a_call_runs_the_tool_and_returns_structured_content(fake, make_server):
    async with Client(make_server()) as sdk:
        result = await sdk.call_tool("kiyora_generate", {"profile": "sdxl_fast", "prompt": "a teapot"})
    assert not result.is_error and result.structured_content["id"] == "j1"
    assert fake.posts[0]["source"] == "mcp"


async def test_tool_failures_become_tool_errors(make_server):
    async with Client(make_server()) as sdk:
        missing = await sdk.call_tool("kiyora_get_job", {"job_id": "missing"})
    assert missing.is_error and "Job not found" in missing.content[0].text


def test_http_transport_refuses_a_non_loopback_host():
    with pytest.raises(SystemExit, match=r"127\.0\.0\.1"):
        mcp_server.run("streamable-http", host="0.0.0.0")
