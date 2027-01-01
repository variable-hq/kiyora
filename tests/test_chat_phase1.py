from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


def _stack_payload() -> dict:
    return {
        "services": {
            "comfy": {"id": "comfy", "state": "running", "ok": True},
            "llm": {"id": "llm", "state": "running", "ok": True},
        },
        "on": True,
        "ready": True,
        "summary": "ready",
    }


def test_models_endpoint_returns_the_local_default(temp_db_for_api, monkeypatch):
    import app.main as main
    from app import config

    monkeypatch.setattr(config, "LLM_URL", "http://127.0.0.1:9")
    with TestClient(main.app) as client:
        body = client.get("/api/chat/models").json()

    ids = [item["id"] for item in body["models"]]
    assert ids == ["qwen3"]
    assert body["defaults"] == {
        "guide": "qwen3",
        "admin": "qwen3",
    }
    assert body["provider"]["id"] == "qwen-local"
    assert body["available"] is False


def test_resolve_model_defaults_by_mode_and_validates():
    from app import chat

    assert chat.resolve_model(None, admin=False, has_image=False) == (
        "opencode/deepseek-v4.1-flash-free"
    )
    assert chat.resolve_model(None, admin=True, has_image=False) == (
        "opencode-go/deepseek-v4.1-flash"
    )
    assert chat.resolve_model(
        "opencode-go/deepseek-v4.1-flash", admin=False, has_image=False
    ) == "opencode-go/deepseek-v4.1-flash"

    with pytest.raises(chat.ChatError):
        chat.resolve_model("openai/gpt-nope", admin=False, has_image=False)


def test_chat_status_carries_a_boot_id(temp_db_for_api):
    import app.main as main

    with TestClient(main.app) as client:
        first = client.get("/api/chat/status").json()
        second = client.get("/api/chat/status").json()

    assert first["boot_id"] == main.BOOT_ID
    assert len(first["boot_id"]) >= 16
    assert second["boot_id"] == first["boot_id"]
    assert first["defaults"]["guide"] == "qwen3"
    assert first["sandbox"]["backend"] in {None, "bubblewrap"}
    assert "workspace" in first


def test_chat_request_forwards_workspace_in_admin_mode(temp_db_for_api, monkeypatch):
    import app.main as main

    seen = {}

    async def all_status():
        return _stack_payload()

    async def fake_stream(**kwargs):
        seen.update(kwargs)
        yield {"type": "done", "session_id": "ses_test"}

    monkeypatch.setattr(main.stack_manager, "all_status", all_status)
    monkeypatch.setattr(main.chat, "available", lambda: True)
    monkeypatch.setattr(main.chat_manager, "stream", fake_stream)
    temp_db_for_api.set_setting("assistant_provider", "opencode")

    with TestClient(main.app) as client:
        client.post("/api/chat", json={
            "message": "hi", "admin": True, "workspace": True,
            "model": "opencode/deepseek-v4.1-flash-free",
        })
        status = client.get("/api/chat/status").json()

    assert seen["workspace"] is True
    assert seen["admin"] is True
    assert status["workspace"] is True


def test_workspace_is_ignored_in_guide_mode(temp_db_for_api, monkeypatch):
    import app.main as main

    seen = {}

    async def all_status():
        return _stack_payload()

    async def fake_stream(**kwargs):
        seen.update(kwargs)
        yield {"type": "done", "session_id": "ses_test"}

    monkeypatch.setattr(main.stack_manager, "all_status", all_status)
    monkeypatch.setattr(main.chat, "available", lambda: True)
    monkeypatch.setattr(main.chat_manager, "stream", fake_stream)
    temp_db_for_api.set_setting("assistant_provider", "opencode")

    with TestClient(main.app) as client:
        client.post("/api/chat", json={
            "message": "hi", "admin": False, "workspace": True,
            "model": "opencode/deepseek-v4.1-flash-free",
        })

    assert seen["workspace"] is False


def test_chat_request_forwards_model_and_request_id(temp_db_for_api, monkeypatch):
    import app.main as main

    seen = {}

    async def all_status():
        return _stack_payload()

    async def fake_stream(**kwargs):
        seen.update(kwargs)
        yield {"type": "start", "request_id": kwargs.get("request_id")}
        yield {"type": "done", "session_id": "ses_test"}

    monkeypatch.setattr(main.stack_manager, "all_status", all_status)
    monkeypatch.setattr(main.chat, "available", lambda: True)
    monkeypatch.setattr(main.chat_manager, "stream", fake_stream)
    temp_db_for_api.set_setting("assistant_provider", "opencode")

    with TestClient(main.app) as client:
        response = client.post("/api/chat", json={
            "message": "hi",
            "model": "opencode/deepseek-v4.1-flash-free",
            "request_id": "req_12345678",
        })

    assert response.status_code == 200
    assert seen["model"] == "opencode/deepseek-v4.1-flash-free"
    assert seen["request_id"] == "req_12345678"


def test_chat_rejects_an_unknown_model(temp_db_for_api, monkeypatch):
    import app.main as main

    async def all_status():
        return _stack_payload()

    monkeypatch.setattr(main.stack_manager, "all_status", all_status)
    monkeypatch.setattr(main.chat, "available", lambda: True)
    temp_db_for_api.set_setting("assistant_provider", "opencode")

    with TestClient(main.app) as client:
        response = client.post("/api/chat", json={
            "message": "hi", "model": "nope/not-a-model",
        })

    assert response.status_code == 503
    assert "unavailable" in response.text


def test_cancel_unknown_request_returns_404(temp_db_for_api):
    import app.main as main

    with TestClient(main.app) as client:
        response = client.post("/api/chat/cancel", json={"request_id": "missing1"})
    assert response.status_code == 404


def test_cancel_route_forwards_the_request_id(temp_db_for_api, monkeypatch):
    import app.main as main

    seen = []

    async def fake_cancel(request_id):
        seen.append(request_id)
        return True

    monkeypatch.setattr(main.chat_manager, "cancel", fake_cancel)
    provider = main.chat_manager.as_provider()
    monkeypatch.setitem(
        main._assistant_active,
        "req_12345678",
        main._AssistantTurn("req_12345678", provider=provider),
    )

    with TestClient(main.app) as client:
        response = client.post("/api/chat/cancel", json={"request_id": "req_12345678"})
        main._assistant_active.pop("req_12345678", None)

    assert response.status_code == 200
    assert response.json() == {"cancelled": True, "request_id": "req_12345678"}
    assert seen == ["req_12345678"]


def test_chat_manager_cancel_stops_the_process(monkeypatch):
    from app import chat

    killed = []
    interrupted = []

    async def fake_interrupt(session_id):
        interrupted.append(session_id)

    monkeypatch.setattr(chat, "_interrupt_session", fake_interrupt)
    monkeypatch.setattr(chat.os, "killpg", lambda pid, sig: killed.append((pid, sig)))

    class FakeProcess:
        pid = 4242
        returncode = None

    manager = chat.ChatManager()
    manager._inflight["req-abcdef"] = {
        "process": FakeProcess(),
        "session_id": "ses_abc",
        "cancelled": False,
    }

    async def run():
        assert await manager.cancel("req-abcdef") is True
        await asyncio.sleep(0)
        await asyncio.sleep(0)

    asyncio.run(run())

    assert manager._inflight["req-abcdef"]["cancelled"] is True
    assert killed == [(4242, 15)]
    assert interrupted == ["ses_abc"]
    assert asyncio.run(manager.cancel("nope")) is False


def test_request_id_sanitises_client_values():
    from app import chat

    assert chat._request_id("req_12345678") == "req_12345678"
    generated = chat._request_id("bad value")
    assert generated != "bad value"
    assert len(generated) == 32


def test_assistant_map_is_registered_as_instructions():
    import json

    from app import config

    root = config.BASE_DIR
    index = root / "docs" / "assistant-map.md"
    assert index.is_file()
    assert "app/chat.py" in index.read_text()

    settings = json.loads((root / ".opencode" / "opencode.json").read_text())
    assert "docs/assistant-map.md" in settings["instructions"]


@pytest.mark.parametrize("mode", ["guide", "readonly", "workspace"])
def test_external_chat_attachment_uses_agent_visible_path(tmp_path, monkeypatch, mode):
    from app import chat, sandbox

    chat_dir = tmp_path / "state" / "chat"
    root = tmp_path / mode
    monkeypatch.setattr(chat.config, "CHAT_DIR", chat_dir)
    monkeypatch.setattr(chat.config, "BASE_DIR", tmp_path / "repo")
    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    policy = sandbox.Policy(
        mode=mode,
        root=root,
        repo=chat.config.BASE_DIR,
        data=tmp_path / "data",
        chat=chat_dir,
        models=tmp_path / "models",
        workspace=root if mode == "workspace" else None,
    )
    monkeypatch.setattr(sandbox, "resolve_policy", lambda **kwargs: policy)
    monkeypatch.setattr(sandbox, "wrap", lambda command, selected: command)
    monkeypatch.setattr(sandbox, "child_env", lambda: {"PATH": "/bin"})
    issued = {}

    def fake_issue(**kwargs):
        issued.update(kwargs)
        return "token"

    monkeypatch.setattr(chat.actions, "issue", fake_issue)
    monkeypatch.setattr(chat.actions, "revoke", lambda token: None)
    written = {}
    monkeypatch.setattr(chat, "write_ui_state", lambda state: written.update(state))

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
                }).encode() + b"\n"
            ])
            self.stderr = Reader([])
            self.returncode = 0
            self.pid = 123

        async def wait(self):
            return self.returncode

    captured = {}

    async def create_process(*command, **kwargs):
        captured["command"] = command
        captured["cwd"] = kwargs["cwd"]
        return Process()

    monkeypatch.setattr(chat.asyncio, "create_subprocess_exec", create_process)
    image = base64.b64encode(b"\x89PNG\r\n\x1a\npayload").decode()

    async def run():
        manager = chat.ChatManager()
        manager.remember_usage("ses_external", 0)
        return [
            item
            async for item in manager.stream(
                message="describe this",
                session_id="ses_external",
                admin=mode != "guide",
                workspace=mode == "workspace",
                image_payload={"data": f"data:image/png;base64,{image}"},
                ui_state={},
            )
        ]

    asyncio.run(run())

    command = list(captured["command"])
    attachment = Path(command[command.index("--file") + 1])
    visible_chat = sandbox.chat_mount(policy)
    assert attachment.parent == visible_chat / "screens"
    assert (chat_dir / "screens" / attachment.name).read_bytes().startswith(b"\x89PNG")
    assert written["assistant"]["attachments"] == [
        str(visible_chat / "screens" / attachment.name)
    ]
    assert written["catalog"] == str(visible_chat / "catalog.json")
    assert issued["attachments"] == (str(chat_dir / "screens" / attachment.name),)


def test_unsandboxed_admin_prompt_uses_external_chat_path(tmp_path, monkeypatch):
    from app import chat

    external = tmp_path / "state" / "chat"
    monkeypatch.setattr(chat.config, "CHAT_DIR", external)
    prompt = chat.compose_prompt("hello", "admin", False)
    assert f"live chat state: {external}" in prompt
    assert "live chat state: data/chat" not in prompt


def test_stock_guide_fallback_stages_only_permitted_chat_state(tmp_path, monkeypatch):
    from app import chat, sandbox

    chat_dir = tmp_path / "state" / "chat"
    guide_dir = tmp_path / "guide"
    (chat_dir / "screens").mkdir(parents=True)
    (chat_dir / "catalog.json").write_text("{}\n")
    (chat_dir / "screens" / "older.png").write_bytes(b"older")
    (chat_dir / "unrelated.txt").write_text("do not copy")
    monkeypatch.setattr(chat.config, "CHAT_DIR", chat_dir)
    monkeypatch.setattr(chat.config, "CHAT_GUIDE_DIR", guide_dir)
    monkeypatch.setattr(chat.config, "CHAT_AGENT_GUIDE", "kira-guide")
    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    monkeypatch.setattr(sandbox, "resolve_policy", lambda **kwargs: None)
    monkeypatch.setattr(chat.actions, "issue", lambda **kwargs: "token")
    monkeypatch.setattr(chat.actions, "revoke", lambda token: None)
    image = base64.b64encode(b"\x89PNG\r\n\x1a\npayload").decode()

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
                }).encode() + b"\n"
            ])
            self.stderr = Reader([])
            self.returncode = 0
            self.pid = 123

        async def wait(self):
            return self.returncode

    captured = {}

    async def create_process(*command, **kwargs):
        captured["command"] = command
        captured["cwd"] = kwargs["cwd"]
        return Process()

    monkeypatch.setattr(chat.asyncio, "create_subprocess_exec", create_process)

    async def run():
        manager = chat.ChatManager()
        manager.remember_usage("ses_fallback", 0)
        return [
            item
            async for item in manager.stream(
                message="describe this",
                session_id="ses_fallback",
                admin=False,
                image_payload={"data": f"data:image/png;base64,{image}"},
                ui_state={},
            )
        ]

    asyncio.run(run())

    root = Path(captured["cwd"])
    visible_chat = root / "data" / "chat"
    command = list(captured["command"])
    message = command[-1]
    attachment = Path(command[command.index("--file") + 1])
    assert attachment.is_relative_to(visible_chat)
    assert attachment.is_file()
    assert (visible_chat / "catalog.json").is_file()
    assert (visible_chat / "ui-state.json").is_file()
    assert not (visible_chat / "screens" / "older.png").exists()
    assert not (visible_chat / "unrelated.txt").exists()
    staged_state = json.loads((visible_chat / "ui-state.json").read_text())
    assert staged_state["catalog"] == str(visible_chat / "catalog.json")
    assert staged_state["assistant"]["attachments"] == [str(attachment)]
    assert f"Read {visible_chat}/ui-state.json" in message
    assert str(chat_dir) not in message
    assert (root / ".opencode/agents/kira-guide.md").is_file()
    agent = (root / ".opencode/agents/kira-guide.md").read_text()
    assert 'resource: "data/chat/*"' in agent
    assert 'resource: "data/chat/**"' in agent
    assert str(chat_dir) not in agent


def test_unsandboxed_custom_guide_uses_checkout_agent(tmp_path, monkeypatch):
    from app import chat, sandbox

    repo = tmp_path / "repo"
    agents = repo / ".opencode" / "agents"
    agents.mkdir(parents=True)
    (agents / "review-guide.md").write_text("custom guide")
    monkeypatch.setattr(chat.config, "BASE_DIR", repo)
    monkeypatch.setattr(chat.config, "ASSETS_DIR", repo)
    monkeypatch.setattr(chat.config, "CHAT_AGENT_GUIDE", "review-guide")
    custom_chat = tmp_path / "state" / "chat"
    custom_chat.mkdir(parents=True)
    (custom_chat / "catalog.json").write_text("{}\n")
    monkeypatch.setattr(chat.config, "CHAT_DIR", custom_chat)
    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    monkeypatch.setattr(sandbox, "resolve_policy", lambda **kwargs: None)
    monkeypatch.setattr(
        sandbox,
        "ensure_guide_root",
        lambda session_id: (_ for _ in ()).throw(
            AssertionError("custom Guide must launch from the checkout")
        ),
    )
    monkeypatch.setattr(chat.actions, "issue", lambda **kwargs: "token")
    monkeypatch.setattr(chat.actions, "revoke", lambda token: None)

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
                }).encode() + b"\n"
            ])
            self.stderr = Reader([])
            self.returncode = 0
            self.pid = 123

        async def wait(self):
            return self.returncode

    captured = {}

    async def create_process(*command, **kwargs):
        captured["command"] = command
        captured["cwd"] = kwargs["cwd"]
        return Process()

    monkeypatch.setattr(chat.asyncio, "create_subprocess_exec", create_process)

    async def run():
        manager = chat.ChatManager()
        manager.remember_usage("ses_custom", 0)
        async for _ in manager.stream(
            message="review",
            session_id="ses_custom",
            admin=False,
            image_payload=None,
            ui_state={},
        ):
            pass

    asyncio.run(run())

    command = list(captured["command"])
    cwd = Path(captured["cwd"])
    assert cwd == repo
    assert command[command.index("--agent") + 1] == "review-guide"
    assert (cwd / ".opencode/agents/review-guide.md").is_file()
    assert f"Read {custom_chat}/ui-state.json" in command[-1]
    assert f"{custom_chat}/catalog.json" in command[-1]
    assert (custom_chat / "ui-state.json").is_file()
    assert (custom_chat / "catalog.json").is_file()


def test_stock_guide_fallback_refuses_missing_catalog(tmp_path, monkeypatch):
    from app import chat, sandbox

    chat_dir = tmp_path / "state" / "chat"
    chat_dir.mkdir(parents=True)
    monkeypatch.setattr(chat.config, "CHAT_DIR", chat_dir)
    monkeypatch.setattr(chat.config, "CHAT_GUIDE_DIR", tmp_path / "guide")
    monkeypatch.setattr(chat, "_opencode_bin", lambda: "/mock/opencode")
    monkeypatch.setattr(sandbox, "resolve_policy", lambda **kwargs: None)

    async def run():
        manager = chat.ChatManager()
        manager.remember_usage("ses_missing_catalog", 0)
        async for _ in manager.stream(
            message="hello",
            session_id="ses_missing_catalog",
            admin=False,
            image_payload=None,
            ui_state={},
        ):
            pass

    with pytest.raises(chat.ChatError, match="chat catalog is missing"):
        asyncio.run(run())


def test_agent_frontmatter_uses_the_free_and_paid_defaults():
    from app import config

    guide = (config.BASE_DIR / ".opencode/agents/kira-guide.md").read_text()
    admin = (config.BASE_DIR / ".opencode/agents/kira-admin.md").read_text()
    assert "model: opencode/deepseek-v4.1-flash-free" in guide
    assert "model: opencode-go/deepseek-v4.1-flash" in admin


def test_chat_status_exposes_the_kira_identity(temp_db_for_api):
    import app.main as main

    with TestClient(main.app) as client:
        body = client.get("/api/chat/status").json()

    assert body["max_image_bytes"] >= 1024 * 1024
    assert body["identity"] == {
        "name": "Kira",
        "role": "Kiyora's studio assistant",
        "tagline": "The thread through Kiyora.",
    }


def test_both_agent_prompts_carry_the_kira_identity():
    from app import config

    for name in ("kira-guide.md", "kira-admin.md"):
        text = (config.BASE_DIR / ".opencode/agents" / name).read_text()
        assert "You are **Kira**" in text
        assert "The thread through Kiyora." in text
        assert "fenced code block" in text


def test_prompt_writer_agent_is_tool_free():
    from app import config

    text = (config.BASE_DIR / ".opencode/agents/kira-prompt.md").read_text()
    assert "model: opencode/deepseek-v4.1-flash-free" in text
    assert "Return **only the rewritten prompt**" in text
    assert 'action: "*"' in text
    assert "effect: deny" in text


def test_project_skills_are_available():
    from app import config

    skills = (
        "prompt-craft", "comfy-troubleshooting", "model-selection",
        "style-and-palette",
    )
    for skill in skills:
        text = (config.BASE_DIR / ".opencode/skills" / skill / "SKILL.md").read_text()
        assert f"name: {skill}" in text
        assert "description:" in text
    guide = (config.BASE_DIR / ".opencode/agents/kira-guide.md").read_text()
    for skill in skills:
        assert f'resource: "{skill}"' in guide


def test_clean_prompt_text_strips_wrappers():
    from app import chat

    assert chat._clean_prompt_text("```\na b\n```") == "a b"
    assert chat._clean_prompt_text('"a b"') == "a b"
    assert chat._clean_prompt_text("Prompt: a b") == "a b"


def test_drawer_uses_the_identity_name():
    from app import config

    html = (config.BASE_DIR / "templates/index.html").read_text()
    assert 'id="chat-name">Kira<' in html
    assert "Ask Kira about Kiyora." in html


def test_job_suggestions_use_status_and_rerun_streak():
    import app.main as main

    assert main.chat.job_suggestions(None) == []
    failed = main.chat.job_suggestions({
        "id": "abcdef12345678", "status": "failed", "rerun_streak": 0,
    })
    assert [item["kind"] for item in failed] == ["job_failed"]
    assert "abcdef12" in failed[0]["q"]
    streak = main.chat.job_suggestions({
        "id": "x", "status": "succeeded", "rerun_streak": 3,
    })
    assert [item["kind"] for item in streak] == ["rerun_streak"]
    assert "3 runs" in streak[0]["q"]


def test_chat_status_and_suggestions_come_from_the_latest_job(temp_db_for_api):
    import app.main as main
    from app import db

    db.create_job({
        "id": "f" * 32,
        "profile": "sdxl_fast",
        "prompt": "a brass key",
        "status": "failed",
        "rerun_streak": 2,
        "created_at": "2099-01-01T00:00:00.000+00:00",
    })
    with TestClient(main.app) as client:
        status = client.get("/api/chat/status").json()
        fresh = client.get("/api/chat/suggestions").json()

    kinds = [item["kind"] for item in status["suggestions"]]
    assert kinds == ["job_failed", "rerun_streak"]
    assert fresh["suggestions"] == status["suggestions"]
