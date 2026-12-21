from __future__ import annotations

import asyncio
import json
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient


def _model_record(
    model_id: str,
    *,
    provider: str = "acme",
    name: str | None = None,
    context: int = 200_000,
    input_limit: int | None = None,
    tools: bool = True,
    inputs: list[str] | None = None,
    input_price: float = 0,
    output_price: float = 0,
    cache_read: float = 0,
    cache_write: float = 0,
    enabled: bool = True,
    kind: str = "chat",
) -> dict:
    limit = {"context": context, "output": 32_000}
    if input_limit is not None:
        limit["input"] = input_limit
    return {
        "id": model_id,
        "providerID": provider,
        "name": name or model_id.replace("-", " ").title(),
        "type": kind,
        "enabled": enabled,
        "status": "active",
        "cost": [{
            "input": input_price,
            "output": output_price,
            "cache": {"read": cache_read, "write": cache_write},
        }],
        "limit": limit,
        "capabilities": {
            "tools": tools,
            "input": inputs if inputs is not None else ["text"],
        },
    }


def _payload(*records: dict) -> str:
    return json.dumps({"location": {"directory": "/tmp/project"}, "data": list(records)})


def _refresh(chat, *, force=False):
    return asyncio.run(chat.refresh_models(force=force))


def _mock_api(monkeypatch, chat, response):
    calls = []

    async def fake_api(method, path, *, body=None, timeout=15.0):
        calls.append((method, path, body, timeout))
        if callable(response):
            return response(method, path)
        return response

    monkeypatch.setattr(chat, "_opencode_api", fake_api)
    return calls


def test_discovery_parses_open_code_models_and_location(monkeypatch):
    from app import chat, config

    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    calls = _mock_api(monkeypatch, chat, _payload(
        _model_record(
            "tool-model",
            name="Tool Model",
            context=200_000,
            tools=True,
            inputs=["text", "image"],
        ),
        _model_record(
            "text-model",
            provider="other",
            name="Text Model",
            context=625_000,
            input_limit=500_000,
            tools=False,
            inputs=["text"],
            input_price=1.5,
            output_price=3,
        ),
        _model_record("disabled-model", enabled=False),
        _model_record("embed-model", kind="embedding"),
        _model_record("tool-model", provider="acme"),
    ))

    models = _refresh(chat, force=True)

    assert [item["id"] for item in models] == [
        "acme/tool-model",
        "other/text-model",
    ]
    first, second = models
    assert first == {
        "id": "acme/tool-model",
        "name": "Tool Model",
        "provider": "acme",
        "free": True,
        "context": 200_000,
        "image": True,
        "tools": True,
    }
    assert second["provider"] == "other"
    assert second["free"] is False
    assert second["context"] == 500_000
    assert second["image"] is False
    assert second["tools"] is False
    assert chat.model_catalog_source() == "opencode"
    assert chat.model_catalog_error() is None

    method, path, body, timeout = calls[0]
    assert method == "get"
    assert body is None
    assert timeout == chat.MODEL_DISCOVERY_TIMEOUT_S
    parsed = urlsplit(path)
    assert parsed.path == "/api/model"
    assert parse_qs(parsed.query)["location[directory]"] == [str(config.ASSETS_DIR)]


def test_discovery_caches_and_force_refreshes(monkeypatch):
    from app import chat

    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    calls = _mock_api(monkeypatch, chat, _payload(_model_record("one")))

    first = _refresh(chat)
    second = _refresh(chat)
    forced = _refresh(chat, force=True)

    assert [item["id"] for item in first] == ["acme/one"]
    assert second == first
    assert forced == first
    assert len(calls) == 2


def test_discovery_falls_back_and_preserves_last_live_catalog(monkeypatch):
    from app import chat

    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    _mock_api(monkeypatch, chat, None)

    failed = _refresh(chat, force=True)
    assert [item["id"] for item in failed] == [
        item["id"] for item in chat.CURATED_MODELS
    ]
    assert chat.model_catalog_source() == "builtin"
    assert chat.model_catalog_error() == "could not read OpenCode models"

    _mock_api(monkeypatch, chat, _payload(_model_record("live-model")))
    live = _refresh(chat, force=True)
    assert [item["id"] for item in live] == ["acme/live-model"]
    assert chat.model_catalog_source() == "opencode"

    _mock_api(monkeypatch, chat, None)
    kept = _refresh(chat, force=True)
    assert [item["id"] for item in kept] == ["acme/live-model"]
    assert chat.model_catalog_source() == "opencode"
    assert chat.model_catalog_error() == "could not read OpenCode models"

    _mock_api(monkeypatch, chat, json.dumps({"data": None}))
    invalid = _refresh(chat, force=True)
    assert [item["id"] for item in invalid] == ["acme/live-model"]
    assert chat.model_catalog_source() == "opencode"
    assert chat.model_catalog_error() == "OpenCode returned an invalid model list"

    _mock_api(monkeypatch, chat, json.dumps({"data": [None]}))
    invalid_record = _refresh(chat, force=True)
    assert [item["id"] for item in invalid_record] == ["acme/live-model"]
    assert chat.model_catalog_source() == "opencode"
    assert chat.model_catalog_error() == "OpenCode returned an invalid model list"

    malformed = _model_record("live-model")
    malformed.pop("providerID")
    _mock_api(monkeypatch, chat, _payload(malformed))
    malformed_live = _refresh(chat, force=True)
    assert [item["id"] for item in malformed_live] == ["acme/live-model"]
    assert chat.model_catalog_source() == "opencode"
    assert chat.model_catalog_error() == "OpenCode returned an invalid model list"

    disabled_malformed = _model_record("disabled-malformed", enabled=False)
    disabled_malformed.pop("providerID")
    embed_malformed = _model_record("embed-malformed", kind="embedding")
    embed_malformed.pop("id")
    _mock_api(monkeypatch, chat, _payload(disabled_malformed, embed_malformed))
    empty = _refresh(chat, force=True)
    assert [item["id"] for item in empty] == [
        item["id"] for item in chat.CURATED_MODELS
    ]
    assert chat.model_catalog_source() == "builtin"
    assert chat.model_catalog_error() == "OpenCode reported no available models"


def test_discovery_invalid_payload_uses_fallback(monkeypatch):
    from app import chat

    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    _mock_api(monkeypatch, chat, "not json")

    models = _refresh(chat, force=True)

    assert [item["id"] for item in models] == [
        item["id"] for item in chat.CURATED_MODELS
    ]
    assert chat.model_catalog_source() == "builtin"
    assert "invalid model list" in (chat.model_catalog_error() or "")


def test_defaults_choose_live_models_and_respect_configured_overrides(monkeypatch):
    from app import chat

    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    monkeypatch.setattr(chat.config, "CHAT_MODEL_GUIDE", "missing/guide")
    monkeypatch.setattr(chat.config, "CHAT_MODEL_ADMIN", "missing/admin")
    _mock_api(monkeypatch, chat, _payload(
        _model_record("paid-first", context=400_000, input_price=1),
        _model_record("free-tool", context=200_000, inputs=["text", "image"]),
        _model_record("free-text", context=100_000, tools=False, input_price=0),
    ))
    _refresh(chat, force=True)

    assert chat.default_model(False) == "acme/free-tool"
    assert chat.default_model(True) == "acme/paid-first"
    assert chat.resolve_model(None, admin=False, has_image=False) == "acme/free-tool"
    assert chat.resolve_model("acme/free-text", admin=False, has_image=False) == (
        "acme/free-text"
    )

    with pytest.raises(chat.ChatError, match="unknown model"):
        chat.resolve_model("acme/missing", admin=False, has_image=False)

    monkeypatch.setattr(chat.config, "CHAT_MODEL_GUIDE", "acme/free-text")
    assert chat.default_model(False) == "acme/free-text"


def test_image_fallback_uses_vision_model_or_errors(monkeypatch):
    from app import chat

    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    monkeypatch.setattr(chat.config, "CHAT_VISION_MODEL", "")
    _mock_api(monkeypatch, chat, _payload(
        _model_record("plain", tools=True, inputs=["text"]),
        _model_record("vision", tools=True, inputs=["text", "image"]),
    ))
    _refresh(chat, force=True)

    assert chat.resolve_model("acme/plain", admin=False, has_image=True) == (
        "acme/vision"
    )

    _mock_api(monkeypatch, chat, _payload(_model_record("plain", inputs=["text"])))
    _refresh(chat, force=True)
    with pytest.raises(chat.ChatError, match="supports images"):
        chat.resolve_model("acme/plain", admin=False, has_image=True)


def test_dynamic_context_threshold_uses_live_limits(monkeypatch):
    from app import chat

    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    _mock_api(monkeypatch, chat, _payload(
        _model_record(
            "huge",
            context=1_000_000,
            input_limit=500_000,
            inputs=["text", "image"],
        ),
    ))
    _refresh(chat, force=True)

    info = chat.context_info("acme/huge", 12_345)
    assert info == {
        "model": "acme/huge",
        "tokens": 12_345,
        "limit": 500_000,
        "compact_at": 400_000,
    }
    assert chat.needs_compaction("acme/huge", 399_999) is False
    assert chat.needs_compaction("acme/huge", 400_000) is True


@pytest.mark.asyncio
async def test_stream_forwards_discovered_model_and_context(monkeypatch):
    from app import chat

    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    _mock_api(monkeypatch, chat, _payload(
        _model_record(
            "huge",
            context=1_000_000,
            input_limit=500_000,
            inputs=["text", "image"],
        ),
    ))
    await chat.refresh_models(force=True)

    class Reader:
        def __init__(self, lines):
            self.lines = list(lines)

        async def readline(self):
            return self.lines.pop(0) if self.lines else b""

    class Process:
        def __init__(self):
            self.stdout = Reader([
                json.dumps({
                    "type": "text",
                    "part": {"id": "p1", "text": "ok"},
                }).encode() + b"\n",
                json.dumps({
                    "type": "step_finish",
                    "part": {"tokens": {"input": 100, "cache": {"read": 20}}},
                }).encode() + b"\n",
            ])
            self.stderr = Reader([])
            self.returncode = 0
            self.pid = 123

        async def wait(self):
            return self.returncode

    captured = {}

    async def create_process(*command, **kwargs):
        captured["command"] = command
        return Process()

    monkeypatch.setattr(chat.asyncio, "create_subprocess_exec", create_process)

    events = [
        event
        async for event in chat.ChatManager().stream(
            message="hello",
            session_id=None,
            admin=False,
            image_payload=None,
            ui_state={},
            model="acme/huge",
            ephemeral=True,
        )
    ]

    command = list(captured["command"])
    assert command[command.index("--model") + 1] == "acme/huge"
    assert events[-1]["context"] == {
        "model": "acme/huge",
        "tokens": 120,
        "limit": 500_000,
        "compact_at": 400_000,
    }


@pytest.mark.asyncio
async def test_provider_carries_per_model_capabilities(monkeypatch):
    from app import chat

    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    _mock_api(monkeypatch, chat, _payload(
        _model_record("vision-tool", tools=True, inputs=["text", "image"]),
        _model_record("text-only", tools=False, inputs=["text"]),
    ))

    provider = await chat.ChatManager().load_provider()

    assert [item.id for item in provider.models] == [
        "acme/vision-tool",
        "acme/text-only",
    ]
    vision = provider.model_info("acme/vision-tool")
    assert vision.capabilities.vision is True
    assert vision.capabilities.repository_tools is True
    assert vision.compact_at == 160_000
    plain = provider.model_info("acme/text-only")
    assert plain.capabilities.vision is False
    assert plain.capabilities.tool_calls is False
    assert plain.capabilities.repository_tools is False


def test_chat_models_endpoint_serves_open_code_catalog(temp_db_for_api, monkeypatch):
    import app.main as main
    from app import chat

    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    calls = _mock_api(monkeypatch, chat, _payload(
        _model_record(
            "tool-model",
            name="Tool Model",
            context=200_000,
            inputs=["text", "image"],
        ),
        _model_record(
            "plain-model",
            name="Plain Model",
            context=300_000,
            tools=False,
            input_price=1,
        ),
    ))
    temp_db_for_api.set_setting("assistant_provider", "opencode")

    with TestClient(main.app) as client:
        body = client.get("/api/chat/models").json()
        status = client.get("/api/chat/status").json()
        selected = client.post("/api/chat/model", json={"model": "acme/plain-model"})
        rejected = client.post("/api/chat/model", json={"model": "acme/nope"})

    assert [item["id"] for item in body["models"]] == [
        "acme/tool-model",
        "acme/plain-model",
    ]
    assert body["models_source"] == "opencode"
    assert body["models_error"] is None
    assert body["available"] is True
    by_id = {item["id"]: item for item in body["models"]}
    assert by_id["acme/tool-model"]["free"] is True
    assert by_id["acme/plain-model"]["free"] is False
    assert by_id["acme/tool-model"]["capabilities"]["vision"] is True
    assert by_id["acme/tool-model"]["capabilities"]["repository_tools"] is True
    assert by_id["acme/plain-model"]["capabilities"]["vision"] is False
    assert by_id["acme/plain-model"]["capabilities"]["repository_tools"] is False
    assert status["models_source"] == "opencode"
    assert [item["id"] for item in status["models"]] == [
        "acme/tool-model",
        "acme/plain-model",
    ]
    assert selected.status_code == 200
    assert selected.json() == {"model": "acme/plain-model"}
    assert rejected.status_code == 409
    assert calls


def test_stale_stored_opencode_default_falls_back_to_live_model(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import chat

    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    _mock_api(monkeypatch, chat, _payload(_model_record("live-model")))
    temp_db_for_api.set_setting("assistant_provider", "opencode")
    temp_db_for_api.set_setting("assistant_default_model", "opencode/removed")

    with TestClient(main.app) as client:
        status = client.get("/api/chat/status").json()

    assert status["available"] is True
    assert status["defaults"] == {
        "guide": "acme/live-model",
        "admin": "acme/live-model",
    }


def test_provider_probe_forces_open_code_catalog_refresh(temp_db_for_api, monkeypatch):
    import app.main as main
    from app import chat

    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    calls = _mock_api(monkeypatch, chat, _payload(_model_record("probe-model")))
    temp_db_for_api.set_setting("assistant_provider", "opencode")

    with TestClient(main.app) as client:
        first = client.get("/api/chat/models")
        probe = client.post("/api/chat/provider/probe", json={"use": "chat"})

    assert first.status_code == 200
    assert probe.status_code == 200
    assert probe.json()["available"] is True
    assert len(calls) == 2


def test_live_flash_record_derives_compaction_from_discovered_limit(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import chat

    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    _mock_api(monkeypatch, chat, _payload(
        _model_record(
            "deepseek-v4.1-flash-free",
            provider="opencode",
            context=100_000,
            input_limit=100_000,
            inputs=["text", "image"],
        ),
    ))
    temp_db_for_api.set_setting("assistant_provider", "opencode")

    with TestClient(main.app) as client:
        body = client.get("/api/chat/models").json()

    assert body["available"] is True
    model = next(
        item for item in body["models"]
        if item["id"] == "opencode/deepseek-v4.1-flash-free"
    )
    assert model["context"] == 100_000
    assert model["compact_at"] == 80_000
    assert model["free"] is True
    info = chat.context_info("opencode/deepseek-v4.1-flash-free", 0)
    assert info["limit"] == 100_000
    assert info["compact_at"] == 80_000


def test_configured_model_is_a_default_not_a_live_catalog_filter(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import chat

    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    _mock_api(monkeypatch, chat, _payload(
        _model_record("first-model", context=200_000),
        _model_record("second-model", context=300_000),
    ))
    temp_db_for_api.set_setting("assistant_provider", "opencode")
    temp_db_for_api.set_setting("assistant_model", "acme/first-model")

    with TestClient(main.app) as client:
        body = client.get("/api/chat/models").json()
        status = client.get("/api/chat/status").json()

    assert [item["id"] for item in body["models"]] == [
        "acme/first-model",
        "acme/second-model",
    ]
    assert body["defaults"] == {
        "guide": "acme/first-model",
        "admin": "acme/first-model",
    }
    assert [item["id"] for item in status["models"]] == [
        "acme/first-model",
        "acme/second-model",
    ]
    assert status["defaults"] == body["defaults"]


def test_live_opencode_catalog_ignores_tested_removed_models(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import chat

    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    _mock_api(monkeypatch, chat, _payload(
        _model_record("keep-model", context=200_000),
        _model_record("removed-model", context=300_000),
    ))
    temp_db_for_api.set_setting("assistant_provider", "opencode")
    temp_db_for_api.set_setting("assistant_model", "acme/removed-model")

    with TestClient(main.app) as client:
        first = client.post("/api/chat/provider/probe", json={"use": "chat"})
        assert first.status_code == 200
        assert first.json()["available"] is True
        assert any(
            item["id"] == "acme/removed-model"
            for item in main._assistant_tested_models(
                main._assistant_provider_config()
            )
        )

        _mock_api(monkeypatch, chat, _payload(
            _model_record("keep-model", context=200_000),
        ))
        second = client.post("/api/chat/provider/probe", json={"use": "chat"})
        assert second.status_code == 200
        assert second.json()["available"] is True
        body = client.get("/api/chat/models").json()
        status = client.get("/api/chat/status").json()
        rejected = client.post(
            "/api/chat/model",
            json={"model": "acme/removed-model"},
        )

    assert [item["id"] for item in body["models"]] == ["acme/keep-model"]
    assert [item["id"] for item in status["models"]] == ["acme/keep-model"]
    assert body["defaults"] == {
        "guide": "acme/keep-model",
        "admin": "acme/keep-model",
    }
    assert rejected.status_code == 409


def test_builtin_opencode_fallback_options_are_selectable(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import chat

    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    _mock_api(monkeypatch, chat, None)
    temp_db_for_api.set_setting("assistant_provider", "opencode")

    with TestClient(main.app) as client:
        models = client.get("/api/chat/models").json()
        selected = client.post(
            "/api/chat/model",
            json={"model": "opencode/deepseek-v4.1-flash-free"},
        )
        selected_paid = client.post(
            "/api/chat/model",
            json={"model": "opencode-go/deepseek-v4.1-flash"},
        )
        context = client.get(
            "/api/chat/context",
            params={"model": "opencode/deepseek-v4.1-flash-free"},
        )

    assert models["models_source"] == "builtin"
    assert [item["id"] for item in models["models"]] == [
        "opencode/deepseek-v4.1-flash-free",
        "opencode-go/deepseek-v4.1-flash",
    ]
    assert selected.status_code == 200
    assert selected.json() == {"model": "opencode/deepseek-v4.1-flash-free"}
    assert selected_paid.status_code == 200
    assert context.status_code == 200
    assert context.json()["context"]["compact_at"] == 160_000


def test_valid_empty_catalog_removes_the_last_live_model(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import chat

    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    _mock_api(monkeypatch, chat, _payload(_model_record("only-model")))
    temp_db_for_api.set_setting("assistant_provider", "opencode")

    with TestClient(main.app) as client:
        first = client.get("/api/chat/models").json()
        assert [item["id"] for item in first["models"]] == [
            "acme/only-model",
        ]
        _mock_api(monkeypatch, chat, _payload())
        probe = client.post("/api/chat/provider/probe", json={"use": "chat"})
        body = client.get("/api/chat/models").json()
        status = client.get("/api/chat/status").json()
        rejected = client.post(
            "/api/chat/model",
            json={"model": "acme/only-model"},
        )

    assert probe.status_code == 200
    assert body["models_source"] == "builtin"
    assert "acme/only-model" not in [item["id"] for item in body["models"]]
    assert "acme/only-model" not in [item["id"] for item in status["models"]]
    assert rejected.status_code == 409


def test_cache_priced_models_are_not_marked_free(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import chat

    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    _mock_api(monkeypatch, chat, _payload(
        _model_record("cache-priced", cache_read=0.5),
    ))
    temp_db_for_api.set_setting("assistant_provider", "opencode")

    with TestClient(main.app) as client:
        models = client.get("/api/chat/models").json()
        status = client.get("/api/chat/status").json()

    model = next(
        item for item in models["models"]
        if item["id"] == "acme/cache-priced"
    )
    status_model = next(
        item for item in status["models"]
        if item["id"] == "acme/cache-priced"
    )
    assert model["free"] is False
    assert status_model["free"] is False


def test_settings_and_drawer_expose_model_source_controls():
    from app import config

    html = (config.BASE_DIR / "templates" / "index.html").read_text()
    js = (config.BASE_DIR / "static" / "app.js").read_text()
    assert 'id="assistant-model-source"' in html
    assert 'id="assistant-model-options"' in html
    assert 'list="assistant-model-options"' in html
    assert "updateAssistantModelSource" in js
    assert "Models come from OpenCode" in js
