from __future__ import annotations

import asyncio
import base64
import dataclasses
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.llm_runtime import LlmStatus, RuntimeReason


def _stack_payload(on: bool = True, ready: bool = True, summary: str = "ready", comfy: str = "running") -> dict:
    return {
        "services": {
            "comfy": {
                "id": "comfy", "label": "ComfyUI", "state": comfy, "ok": comfy == "running",
                "pid": 11, "url": "http://127.0.0.1:8188", "uptime_s": 5,
                "detail": None, "start_timeout_s": 180,
            },
            "llm": {
                "id": "llm", "label": "LLM", "state": "running", "ok": True,
                "pid": 22, "url": "http://127.0.0.1:8080", "uptime_s": 6,
                "detail": None, "start_timeout_s": 120,
            },
        },
        "on": on,
        "ready": ready,
        "summary": summary,
    }


def test_managed_llm_stack_uses_runtime_status_start_stop(monkeypatch):
    from app import stack

    service = dataclasses.replace(stack.SERVICES["llm"], command=None)
    monkeypatch.setitem(stack.SERVICES, "llm", service)
    runtime = _StackLlmRuntime(ready=False)
    manager = stack.StackManager(llm_runtime_manager=runtime)

    stopped = asyncio.run(manager.status("llm"))
    started = asyncio.run(manager.start("llm"))
    ended = asyncio.run(manager.stop("llm"))

    assert stopped["state"] == "stopped"
    assert started["state"] == "running"
    assert ended["managed_stopped"] is True
    assert runtime.start_calls == 1
    assert runtime.stop_calls == 1


def test_managed_llm_free_path_uses_runtime_stop(monkeypatch):
    from app import stack

    runtime = _StackLlmRuntime(ready=True)
    manager = stack.StackManager(llm_runtime_manager=runtime)
    service = dataclasses.replace(stack.SERVICES["llm"], command=None)
    monkeypatch.setitem(stack.SERVICES, "llm", service)

    monkeypatch.setattr(stack.sysmon, "snapshot", lambda ttl=0: {
        "gpu": {"vram_used_mb": 1},
        "ram": {"available_mb": 2},
    })

    async def vram(_url):
        return None

    async def free(_url):
        return None

    monkeypatch.setattr(stack, "_comfy_vram_free_mb", vram)
    monkeypatch.setattr(stack, "_post_comfy_free", free)
    monkeypatch.setattr(stack, "_read_pid", lambda _service: None)
    monkeypatch.setattr(stack, "_rss_mb", lambda _pid: None)
    result = asyncio.run(manager.free_memory(include_llm=True))

    assert result["llm_stopped"] is True
    assert runtime.stop_calls == 1


def test_external_and_legacy_llm_paths_never_use_managed_runtime(monkeypatch):
    from app import stack

    runtime = _StackLlmRuntime(ready=True, external=True)
    manager = stack.StackManager(llm_runtime_manager=runtime)
    no_command = dataclasses.replace(stack.SERVICES["llm"], command=None)
    monkeypatch.setitem(stack.SERVICES, "llm", no_command)

    monkeypatch.setattr(stack, "_read_pid", lambda _service: None)

    async def probe(_service):
        return True, None

    monkeypatch.setattr(manager, "_probe", probe)
    external = asyncio.run(manager.status("llm"))
    stopped_external = asyncio.run(manager.stop("llm"))

    assert external["state"] == "running"
    assert stopped_external["managed_stopped"] is False
    assert runtime.status_calls == 0
    assert runtime.stop_calls == 0

    legacy = dataclasses.replace(
        stack.SERVICES["llm"],
        command=("legacy-llm",),
    )
    monkeypatch.setitem(stack.SERVICES, "llm", legacy)
    legacy_manager = stack.StackManager(llm_runtime_manager=runtime)
    monkeypatch.setattr(legacy_manager, "_probe", probe)
    legacy_status = asyncio.run(legacy_manager.status("llm"))

    assert legacy_status["state"] == "running"
    assert runtime.status_calls == 0


class _StackLlmRuntime:
    def __init__(self, *, ready=True, external=False):
        self.ready = ready
        self.externally_configured = external
        self.start_calls = 0
        self.stop_calls = 0
        self.status_calls = 0

    async def status(self, *, integrity_mode="fresh"):
        self.status_calls += 1
        return LlmStatus(
            contract="kiyora-llm-runtime-v1",
            runtime_id="macos-arm64-metal-qwen",
            state="ready" if self.ready else "unavailable",
            kind="external" if self.externally_configured else "managed",
            endpoint={
                "url": "http://127.0.0.1:8080",
                "reachable": self.ready,
                "models": ["qwen3"] if self.ready else [],
                "expected_model_id": "qwen3",
                "model_ready": self.ready,
                "http_status": 200 if self.ready else None,
                "error": None if self.ready else "offline",
            },
            completion_ready=self.ready,
            renderer_impact="none",
            reasons=()
            if self.ready
            else (
                RuntimeReason(
                    code="llm_endpoint_unavailable",
                    message="local Qwen unavailable",
                ),
            ),
        )

    async def start(self):
        self.start_calls += 1
        self.ready = True
        return await self.status()

    async def stop(self):
        self.stop_calls += 1
        self.ready = False
        return {"managed_stopped": True, "pid": 42}


def test_stack_status_and_actions(temp_db_for_api, monkeypatch):
    import app.main as main

    calls = []

    async def all_status():
        return _stack_payload()

    async def start_all():
        calls.append("start_all")
        return _stack_payload(summary="starting", ready=False, comfy="starting")

    async def stop_all():
        calls.append("stop_all")
        return _stack_payload(on=False, ready=False, summary="off", comfy="stopped")

    async def start_one(name):
        calls.append(("start", name))
        return _stack_payload()["services"][name]

    async def stop_one(name):
        calls.append(("stop", name))
        return _stack_payload()["services"][name]

    async def restart_all():
        calls.append("restart_all")
        return _stack_payload()

    monkeypatch.setattr(main.stack_manager, "all_status", all_status)
    monkeypatch.setattr(main.stack_manager, "start_all", start_all)
    monkeypatch.setattr(main.stack_manager, "stop_all", stop_all)
    monkeypatch.setattr(main.stack_manager, "start", start_one)
    monkeypatch.setattr(main.stack_manager, "stop", stop_one)
    monkeypatch.setattr(main.stack_manager, "restart_all", restart_all)

    with TestClient(main.app) as client:
        body = client.get("/api/stack").json()
        assert body["ready"] is True
        assert body["services"]["comfy"]["state"] == "running"

        assert client.post("/api/stack", json={"action": "start"}).status_code == 200
        assert client.post("/api/stack", json={"action": "stop"}).json()["on"] is False
        assert client.post("/api/stack", json={"action": "restart"}).status_code == 200
        assert client.post("/api/stack", json={"action": "start", "service": "llm"}).status_code == 200
        assert client.post("/api/stack", json={"action": "stop", "service": "comfy"}).status_code == 200
        assert client.post("/api/stack", json={"action": "launch"}).status_code == 400
        assert client.post("/api/stack", json={"action": "start", "service": "nope"}).status_code == 400
    assert "start_all" in calls and "stop_all" in calls and "restart_all" in calls


def test_stack_stop_is_blocked_while_a_job_is_active(temp_db_for_api, monkeypatch):
    import app.main as main
    from app import db

    stopped = {"called": False}

    async def stop_all():
        stopped["called"] = True
        return _stack_payload(on=False, ready=False, summary="off", comfy="stopped")

    monkeypatch.setattr(main.stack_manager, "stop_all", stop_all)

    with TestClient(main.app) as client:
        db.create_job({
            "id": "activejob", "profile": "sdxl_fast", "prompt": "still rendering",
            "status": "running", "created_at": db.now_iso(),
        })
        blocked = client.post("/api/stack", json={"action": "stop"})
        assert blocked.status_code == 409
        assert "queued or running" in blocked.json()["detail"]
        assert stopped["called"] is False

        forced = client.post("/api/stack", json={"action": "stop", "force": True})
        assert forced.status_code == 200
        assert stopped["called"] is True


def test_health_reports_stack_state(temp_db_for_api, monkeypatch):
    import app.main as main

    async def all_status():
        return _stack_payload()

    monkeypatch.setattr(main.stack_manager, "all_status", all_status)

    class FakeClient:
        async def system_stats(self):
            return {"system": {"comfyui_version": "0.48.0", "ram_total": 123}}

    class FakeBackend:
        id = "local"
        is_local = True
        _client = None

        def client(self):
            return FakeClient()

    with TestClient(main.app) as client:
        # Patch after startup: the lifespan reloads backends from disk.
        monkeypatch.setattr(main.backends, "default", lambda: FakeBackend())
        monkeypatch.setattr(
            main.backends, "backends", {"local": FakeBackend()}, raising=False
        )
        monkeypatch.setattr(main.backends, "public_list", lambda: [])
        data = client.get("/api/health").json()
        assert data["comfy"]["ok"] is True
        assert data["llm"]["ok"] is True
        assert data["stack"]["ready"] is True


def test_chat_streams_and_enforces_guide_mode(temp_db_for_api, monkeypatch):
    import app.main as main

    seen = {}

    async def all_status():
        return _stack_payload()

    async def fake_stream(**kwargs):
        seen.update(kwargs)
        yield {"type": "session", "session_id": "ses_test"}
        yield {"type": "delta", "text": "hello"}
        yield {"type": "done", "session_id": "ses_test"}

    monkeypatch.setattr(main.stack_manager, "all_status", all_status)
    monkeypatch.setattr(main.chat, "available", lambda: True)
    monkeypatch.setattr(main.chat_manager, "stream", fake_stream)
    monkeypatch.setattr(main.config, "CHAT_ADMIN_ENABLED", False)
    temp_db_for_api.set_setting("assistant_provider", "opencode")

    with TestClient(main.app) as client:
        response = client.post("/api/chat", json={
            "message": "hi", "admin": True, "ui": {"open_panel": "assistant"},
        })
        assert response.status_code == 200
        assert "hello" in response.text
        assert "ses_test" in response.text

    assert seen["admin"] is False
    assert seen["message"] == "hi"
    assert seen["ui_state"]["browser"]["open_panel"] == "assistant"


def test_chat_unavailable_returns_503(temp_db_for_api, monkeypatch):
    import app.main as main

    monkeypatch.setattr(main.chat, "available", lambda: False)
    with TestClient(main.app) as client:
        response = client.post("/api/chat", json={"message": "hi"})
        assert response.status_code == 503


def test_chat_status_and_agents_exist(temp_db_for_api):
    import app.main as main
    from app import config

    assert (config.BASE_DIR / ".opencode/agents/kira-guide.md").is_file()
    assert (config.BASE_DIR / ".opencode/agents/kira-admin.md").is_file()

    with TestClient(main.app) as client:
        body = client.get("/api/chat/status").json()
        assert body["agents"]["guide"] == "kira-guide"
        assert "admin_enabled" in body


def test_decode_image_accepts_png_and_rejects_junk(tmp_path, monkeypatch):
    from app import chat, config

    monkeypatch.setattr(config, "CHAT_DIR", tmp_path)
    monkeypatch.setattr(config, "CHAT_MAX_IMAGE_BYTES", 1024 * 1024)
    (tmp_path / "screens").mkdir()

    png = b"\x89PNG\r\n\x1a\n" + b"0" * 64
    encoded = base64.b64encode(png).decode()
    path = chat._decode_image({"data": "data:image/png;base64," + encoded})
    assert path.is_file()
    assert path.read_bytes() == png

    with pytest.raises(chat.ChatError):
        chat._decode_image({"data": "data:image/png;base64," + base64.b64encode(b"junk").decode()})
    with pytest.raises(chat.ChatError):
        chat._decode_image({"data": ""})


def test_ui_state_file_is_written(tmp_path, monkeypatch):
    from app import chat, config

    monkeypatch.setattr(config, "CHAT_DIR", tmp_path)
    path = chat.write_ui_state({"services": {"comfy": {"state": "running"}}})
    assert path == tmp_path / "ui-state.json"
    text = path.read_text()
    assert "live snapshot" in text.lower()
    assert "running" in text


def test_stack_requires_an_explicit_start_command(monkeypatch):
    import asyncio

    from app import stack

    manager = stack.StackManager()
    manager.llm_runtime = None

    async def stopped(_service_id):
        return {"id": _service_id, "state": "stopped", "ok": False}

    monkeypatch.setattr(manager, "status", stopped)
    service = dataclasses.replace(stack.SERVICES["llm"], command=None)
    monkeypatch.setitem(stack.SERVICES, "llm", service)

    with pytest.raises(stack.StackError) as exc:
        asyncio.run(manager.start("llm"))
    assert "not configured" in str(exc.value)

    with pytest.raises(stack.StackError):
        asyncio.run(manager.start_all())


@pytest.mark.parametrize(
    ("engine", "expected"),
    [
        ("comfyui", {"comfy", "llm"}),
        ("stable_diffusion_cpp", {"stable_diffusion_cpp", "llm"}),
    ],
)
def test_start_all_starts_only_the_active_engine_and_llm(
    monkeypatch, engine, expected
):
    from app import stack

    manager = stack.StackManager()
    calls = []

    async def start(service_id):
        calls.append(service_id)
        return {"id": service_id}

    async def all_status():
        return {"ready": True}

    monkeypatch.setattr(stack, "active_local_engine", lambda: engine)
    monkeypatch.setattr(manager, "start", start)
    monkeypatch.setattr(manager, "all_status", all_status)
    if engine == "stable_diffusion_cpp":
        service = dataclasses.replace(stack.SERVICES["comfy"], command=None)
        monkeypatch.setitem(stack.SERVICES, "comfy", service)

    result = asyncio.run(manager.start_all())

    assert set(calls) == expected
    assert result == {"ready": True}


@pytest.mark.parametrize("failing_service", ["stable_diffusion_cpp", "llm"])
def test_start_all_raises_active_service_errors(monkeypatch, failing_service):
    from app import stack

    manager = stack.StackManager()

    async def start(service_id):
        if service_id == failing_service:
            raise stack.StackError(f"{service_id} failed")
        return {"id": service_id}

    monkeypatch.setattr(
        stack,
        "active_local_engine",
        lambda: "stable_diffusion_cpp",
    )
    monkeypatch.setattr(manager, "start", start)

    with pytest.raises(stack.StackError, match=f"{failing_service} failed"):
        asyncio.run(manager.start_all())


def test_mode_banner_carries_mode_and_nsfw():
    from app import chat, sandbox

    guide = chat.compose_prompt("hi", "guide", False)
    assert guide.startswith("[mode: guide")
    assert "no repository" in guide
    assert "nsfw: off" in guide
    assert "sandbox: off" in guide
    assert guide.endswith("\n\nhi")

    admin = chat.compose_prompt("hi", "admin", True)
    assert admin.startswith("[mode: admin")
    assert "nsfw: on" in admin

    policy = sandbox.Policy(
        mode="workspace",
        root=Path("/tmp/ws"),
        repo=Path("/tmp/repo"),
        data=Path("/tmp/repo/data"),
        chat=Path("/tmp/state/chat"),
        models=Path("/tmp/models"),
        workspace=Path("/tmp/ws"),
    )
    scoped = chat.compose_prompt("hi", "admin", False, policy)
    assert "throwaway clone at /tmp/ws" in scoped

    readonly = sandbox.Policy(
        mode="readonly",
        root=Path("/tmp/repo"),
        repo=Path("/tmp/repo"),
        data=Path("/tmp/repo/data"),
        chat=Path("/tmp/state/chat"),
        models=Path("/tmp/models"),
    )
    bounded = chat.compose_prompt("hi", "admin", False, readonly)
    assert "repository read-only" in bounded
    assert "do not write the repo" in bounded


def test_chat_mode_round_trip(temp_db_for_api, monkeypatch):
    import app.main as main

    temp_db_for_api.set_setting("assistant_provider", "opencode")
    monkeypatch.setattr(main.chat, "available", lambda: True)
    with TestClient(main.app) as client:
        body = client.post("/api/chat/mode", json={"admin": True}).json()
        assert body["admin"] is True
        assert body["mode"] == "admin"
        status = client.get("/api/chat/status").json()
        assert status["admin"] is True
        assert status["mode"] == "admin"

        body = client.post("/api/chat/mode", json={"admin": False}).json()
        assert body["mode"] == "guide"
        assert client.get("/api/chat/status").json()["admin"] is False


def test_chat_message_passes_mode_into_ui_state(temp_db_for_api, monkeypatch):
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
        client.post("/api/chat", json={"message": "hi", "admin": False})

    assert seen["ui_state"]["assistant"]["mode"] == "guide"
    assert seen["ui_state"]["assistant"]["admin"] is False
    assert "nsfw_enabled" in seen["ui_state"]["settings"]


def test_probe_uses_readable_network_detail(monkeypatch):
    import asyncio

    from app import stack

    class FailingClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, _url, **_kwargs):
            raise stack.httpx.ConnectError("connection refused")

    monkeypatch.setattr(
        stack.httpx,
        "AsyncClient",
        lambda **_kwargs: FailingClient(),
    )

    ok, detail = asyncio.run(stack.StackManager()._probe(stack.SERVICES["llm"]))

    assert ok is False
    assert detail == "not accepting connections yet"
    assert "ConnectError" not in detail


def test_stack_runs_the_configured_start_command(tmp_path, monkeypatch):
    import asyncio
    import time

    from app import stack

    script = tmp_path / "start-service.sh"
    marker = tmp_path / "started"
    stop = tmp_path / "stop"
    script.write_text(f"#!/bin/sh\ntouch {marker}\nwhile [ ! -f {stop} ]; do sleep 0.05; done\n")
    script.chmod(0o755)
    service = dataclasses.replace(
        stack.SERVICES["llm"],
        command=(str(script),),
        working_dir=tmp_path,
    )
    monkeypatch.setitem(stack.SERVICES, "llm", service)
    monkeypatch.setattr(stack, "STATE_DIR", tmp_path / "state")
    manager = stack.StackManager()
    calls = 0

    async def status(_service_id):
        nonlocal calls
        calls += 1
        return {
            "id": "llm",
            "state": "stopped" if calls == 1 else "starting",
            "ok": False,
        }

    monkeypatch.setattr(manager, "status", status)
    monkeypatch.setattr(
        stack,
        "_process_identity",
        lambda pid: {
            "pid": pid,
            "argv": list(service.command or ()),
            "executable": str(service.command[0]) if service.command else "",
            "start_id": "s",
            "working_dir": str(tmp_path),
        },
    )
    try:
        result = asyncio.run(manager.start("llm"))

        assert result["state"] == "starting"
        for _ in range(20):
            if marker.is_file():
                break
            time.sleep(0.05)
        assert marker.is_file()
    finally:
        stop.write_text("stop", encoding="utf-8")
        pid = stack._read_pid(service)
        for _ in range(100):
            if pid is None or not stack._alive(pid):
                break
            time.sleep(0.02)


def test_owned_pid_identity_matches_configured_nondefault_command(
    tmp_path, monkeypatch
):
    from app import stack

    service = dataclasses.replace(
        stack.SERVICES["llm"],
        command=("python", "-m", "comfy", "--port", "9125"),
        working_dir=tmp_path,
    )
    monkeypatch.setattr(stack, "STATE_DIR", tmp_path)
    (tmp_path / "llm.pid").write_text("4242\n")
    identity = {
        "pid": 4242,
        "argv": list(service.command),
        "executable": "python",
        "start_id": "start-a",
        "working_dir": str(tmp_path),
    }
    (tmp_path / "llm.json").write_text(json.dumps(identity))
    monkeypatch.setattr(stack, "_alive", lambda pid: True)
    monkeypatch.setattr(
        stack,
        "_process_identity",
        lambda pid: identity,
    )

    assert stack._owned(service, 4242) is True

    reused = {**identity, "start_id": "start-b"}
    monkeypatch.setattr(stack, "_process_identity", lambda pid: reused)
    assert stack._owned(service, 4242) is False

    wrong_executable = {**identity, "executable": "other-python"}
    monkeypatch.setattr(
        stack,
        "_process_identity",
        lambda pid: wrong_executable,
    )
    assert stack._owned(service, 4242) is False


def test_owned_allows_wrapper_script_exec_transition(tmp_path, monkeypatch):
    from app import stack

    service = dataclasses.replace(
        stack.SERVICES["llm"],
        command=("/tmp/start-llm.sh",),
        working_dir=tmp_path,
    )
    monkeypatch.setattr(stack, "STATE_DIR", tmp_path)
    (tmp_path / "llm.pid").write_text("4242\n")
    identity = {
        "pid": 4242,
        "argv": ["/bin/bash", "/tmp/start-llm.sh"],
        "executable": "/usr/bin/bash",
        "start_id": "start-a",
        "working_dir": str(tmp_path),
        "session_id": 4242,
    }
    (tmp_path / "llm.json").write_text(json.dumps(identity))
    monkeypatch.setattr(stack, "_alive", lambda pid: True)

    after_exec = {
        **identity,
        "argv": ["/opt/llama-server", "--port", "8080"],
        "executable": "/opt/llama-server",
        "working_dir": "/opt/models",
    }
    monkeypatch.setattr(stack, "_process_identity", lambda pid: after_exec)
    assert stack._owned(service, 4242) is True

    wrong_session = {**after_exec, "session_id": 9999}
    monkeypatch.setattr(stack, "_process_identity", lambda pid: wrong_session)
    assert stack._owned(service, 4242) is False

    reused_pid = {**after_exec, "start_id": "start-b"}
    monkeypatch.setattr(stack, "_process_identity", lambda pid: reused_pid)
    assert stack._owned(service, 4242) is False


def test_start_service_raises_when_process_exits_or_identity_fails(
    tmp_path,
    monkeypatch,
):
    from app import stack

    service = dataclasses.replace(
        stack.SERVICES["llm"],
        command=("/tmp/start-llm.sh",),
        working_dir=tmp_path,
    )
    monkeypatch.setattr(stack, "STATE_DIR", tmp_path)
    identity = {
        "pid": 4242,
        "argv": ["/bin/bash", "/tmp/start-llm.sh"],
        "executable": "/usr/bin/bash",
        "start_id": "start-a",
        "working_dir": str(tmp_path),
        "session_id": 4242,
    }

    class ExitedProcess:
        pid = 4242

        def poll(self):
            return 3

    async def cleanup(process):
        assert process.pid == 4242
        return True

    monkeypatch.setattr(stack, "_process_identity", lambda pid: identity)
    monkeypatch.setattr(
        stack.StackManager,
        "_cleanup_spawned_process",
        classmethod(lambda cls, process: cleanup(process)),
    )
    monkeypatch.setattr(
        stack.subprocess,
        "Popen",
        lambda *args, **kwargs: ExitedProcess(),
    )
    manager = stack.StackManager()

    with pytest.raises(stack.StackError, match="exited during startup with code 3"):
        asyncio.run(manager._start_service("llm", service))

    assert not (tmp_path / "llm.pid").exists()
    assert not (tmp_path / "llm.json").exists()


def test_start_service_cleans_up_spawned_group_after_identity_failure(
    tmp_path,
    monkeypatch,
):
    import os
    import time

    from app import stack

    child_pid_file = tmp_path / "child.pid"
    shell_pid_file = tmp_path / "shell.pid"
    script = f"sleep 30 & echo $! > {child_pid_file}; echo $$ > {shell_pid_file}; wait"
    service = dataclasses.replace(
        stack.SERVICES["llm"],
        command=("/bin/sh", "-c", script),
        working_dir=tmp_path,
    )
    monkeypatch.setattr(stack, "STATE_DIR", tmp_path)

    def missing_identity(_pid):
        deadline = time.monotonic() + 5
        while not child_pid_file.is_file() and time.monotonic() < deadline:
            time.sleep(0.02)
        return None

    monkeypatch.setattr(stack, "_process_identity", missing_identity)
    manager = stack.StackManager()

    with pytest.raises(stack.StackError, match="could not verify"):
        asyncio.run(manager._start_service("llm", service))

    assert child_pid_file.is_file()
    assert shell_pid_file.is_file()
    child_pid = int(child_pid_file.read_text().strip())
    shell_pid = int(shell_pid_file.read_text().strip())
    assert not stack._alive(child_pid)
    with pytest.raises(ProcessLookupError):
        os.killpg(shell_pid, 0)
    assert not (tmp_path / "llm.pid").exists()
    assert not (tmp_path / "llm.json").exists()


def test_start_service_refuses_relaunch_until_failed_cleanup_group_gone(
    tmp_path,
    monkeypatch,
):
    from app import stack

    service = dataclasses.replace(
        stack.SERVICES["llm"],
        command=("/tmp/start-llm.sh",),
        working_dir=tmp_path,
    )
    monkeypatch.setattr(stack, "STATE_DIR", tmp_path)

    class FakeProcess:
        pid = 4242

        def poll(self):
            return None

    spawns = 0

    def popen(*args, **kwargs):
        nonlocal spawns
        spawns += 1
        return FakeProcess()

    cleanup_ok = False
    identity_ok = False
    group_gone = False
    identity = {
        "pid": 4242,
        "argv": ["/bin/bash", "/tmp/start-llm.sh"],
        "executable": "/usr/bin/bash",
        "start_id": "start-a",
        "working_dir": str(tmp_path),
        "session_id": 4242,
    }

    async def cleanup(process):
        assert process.pid == 4242
        return cleanup_ok

    def process_identity(_pid):
        return identity if identity_ok else None

    monkeypatch.setattr(stack.subprocess, "Popen", popen)
    monkeypatch.setattr(stack, "_process_identity", process_identity)
    monkeypatch.setattr(
        stack.StackManager,
        "_cleanup_spawned_process",
        classmethod(lambda cls, process: cleanup(process)),
    )
    monkeypatch.setattr(
        stack.StackManager,
        "_group_gone",
        staticmethod(lambda _pid: group_gone),
    )
    manager = stack.StackManager()

    with pytest.raises(stack.StackCleanupError, match="process group"):
        asyncio.run(manager._start_service("llm", service))

    assert spawns == 1
    assert (tmp_path / "llm.cleanup.json").is_file()

    with pytest.raises(stack.StackCleanupError, match="could not be stopped"):
        asyncio.run(manager._start_service("llm", service))

    assert spawns == 1
    assert (tmp_path / "llm.cleanup.json").is_file()

    async def status(_service_id):
        return {
            "id": "llm",
            "label": "LLM",
            "state": "starting",
            "ok": False,
        }

    monkeypatch.setattr(manager, "status", status)
    cleanup_ok = True
    identity_ok = True
    group_gone = True

    result = asyncio.run(manager._start_service("llm", service))

    assert result["state"] == "starting"
    assert spawns == 2
    assert not (tmp_path / "llm.cleanup.json").exists()
    assert (tmp_path / "llm.pid").read_text().strip() == "4242"


def test_start_service_refuses_relaunch_when_cleanup_record_cannot_be_written(
    tmp_path,
    monkeypatch,
):
    from pathlib import Path as PathCls

    from app import stack

    service = dataclasses.replace(
        stack.SERVICES["llm"],
        command=("/tmp/start-llm.sh",),
        working_dir=tmp_path,
    )
    monkeypatch.setattr(stack, "STATE_DIR", tmp_path)

    class FakeProcess:
        pid = 4242

        def poll(self):
            return None

    spawns = 0

    def popen(*args, **kwargs):
        nonlocal spawns
        spawns += 1
        return FakeProcess()

    cleanup_ok = False
    identity_ok = False
    group_gone = False
    write_fails = True
    original_write_text = PathCls.write_text

    def maybe_failing_write(self, *args, **kwargs):
        if write_fails and self.name == "llm.cleanup.json":
            raise OSError("No space left on device")
        return original_write_text(self, *args, **kwargs)

    identity = {
        "pid": 4242,
        "argv": ["/bin/bash", "/tmp/start-llm.sh"],
        "executable": "/usr/bin/bash",
        "start_id": "start-a",
        "working_dir": str(tmp_path),
        "session_id": 4242,
    }

    async def cleanup(process):
        assert process.pid == 4242
        return cleanup_ok

    def process_identity(_pid):
        return identity if identity_ok else None

    monkeypatch.setattr(stack.subprocess, "Popen", popen)
    monkeypatch.setattr(stack, "_process_identity", process_identity)
    monkeypatch.setattr(PathCls, "write_text", maybe_failing_write)
    monkeypatch.setattr(
        stack.StackManager,
        "_cleanup_spawned_process",
        classmethod(lambda cls, process: cleanup(process)),
    )
    monkeypatch.setattr(
        stack.StackManager,
        "_group_gone",
        staticmethod(lambda _pid: group_gone),
    )
    manager = stack.StackManager()

    with pytest.raises(stack.StackCleanupError, match="could not record"):
        asyncio.run(manager._start_service("llm", service))

    assert spawns == 1
    assert not (tmp_path / "llm.cleanup.json").exists()
    assert not (tmp_path / "llm.pid").exists()

    with pytest.raises(stack.StackCleanupError, match="could not be stopped"):
        asyncio.run(manager._start_service("llm", service))

    assert spawns == 1
    assert not (tmp_path / "llm.pid").exists()

    async def status(_service_id):
        return {
            "id": "llm",
            "label": "LLM",
            "state": "starting",
            "ok": False,
        }

    monkeypatch.setattr(manager, "status", status)
    cleanup_ok = True
    identity_ok = True
    group_gone = True
    write_fails = False

    result = asyncio.run(manager._start_service("llm", service))

    assert result["state"] == "starting"
    assert spawns == 2
    assert (tmp_path / "llm.pid").read_text().strip() == "4242"


def test_start_service_keeps_pid_after_wrapper_exec(tmp_path, monkeypatch):
    from app import stack

    service = dataclasses.replace(
        stack.SERVICES["llm"],
        command=("/tmp/start-llm.sh",),
        working_dir=tmp_path,
    )
    monkeypatch.setattr(stack, "STATE_DIR", tmp_path)
    monkeypatch.setattr(stack, "_alive", lambda pid: True)

    class FakeProcess:
        pid = 4242

        def terminate(self):
            pass

    monkeypatch.setattr(
        stack.subprocess,
        "Popen",
        lambda *args, **kwargs: FakeProcess(),
    )
    identities = iter([
        {
            "pid": 4242,
            "argv": ["/bin/bash", "/tmp/start-llm.sh"],
            "executable": "/usr/bin/bash",
            "start_id": "start-a",
            "working_dir": str(tmp_path),
            "session_id": 4242,
        },
        {
            "pid": 4242,
            "argv": ["/opt/llama-server", "--port", "8080"],
            "executable": "/opt/llama-server",
            "start_id": "start-a",
            "working_dir": "/opt/models",
            "session_id": 4242,
        },
    ])
    monkeypatch.setattr(
        stack,
        "_process_identity",
        lambda pid: next(identities),
    )
    manager = stack.StackManager()

    async def status(_service_id):
        pid = stack._read_pid(service)
        owned = stack._owned(service, pid)
        return {
            "id": "llm",
            "label": "LLM",
            "state": "starting" if owned else "stopped",
            "ok": False,
            "pid": pid,
        }

    monkeypatch.setattr(manager, "status", status)

    result = asyncio.run(
        manager._start_service("llm", service),
    )

    assert result["state"] == "starting"
    assert (tmp_path / "llm.pid").read_text().strip() == "4242"
    assert json.loads((tmp_path / "llm.json").read_text())["session_id"] == 4242


def test_stale_unverifiable_pid_is_not_signalled(tmp_path, monkeypatch):
    import asyncio

    from app import stack

    service = dataclasses.replace(
        stack.SERVICES["llm"],
        command=("python", "-m", "comfy", "--port", "9125"),
    )
    monkeypatch.setitem(stack.SERVICES, "llm", service)
    monkeypatch.setattr(stack, "STATE_DIR", tmp_path)
    (tmp_path / "llm.pid").write_text("4242\n")
    monkeypatch.setattr(stack, "_owned", lambda current, pid: False)
    signalled = []
    monkeypatch.setattr(stack.StackManager, "_terminate", lambda self, svc, pid: signalled.append(pid))
    manager = stack.StackManager()

    async def status(_service_id):
        return {"id": "llm", "state": "stopped", "ok": False}

    monkeypatch.setattr(manager, "status", status)
    result = asyncio.run(manager.stop("llm"))

    assert result["managed_stopped"] is False
    assert signalled == []
    assert not (tmp_path / "llm.pid").exists()


def test_stop_reports_false_when_owned_process_survives(monkeypatch):
    import asyncio

    from app import stack

    service = stack.SERVICES["llm"]
    manager = stack.StackManager()
    monkeypatch.setattr(stack, "_owned", lambda current, pid: True)
    monkeypatch.setattr(stack, "_alive", lambda pid: True)
    monkeypatch.setattr(stack.StackManager, "_signal", staticmethod(lambda pid, sig: None))

    async def no_sleep(_delay):
        return None

    monkeypatch.setattr(stack.asyncio, "sleep", no_sleep)

    with pytest.raises(stack.StackError, match="did not stop"):
        asyncio.run(manager._terminate(service, 4242))


def test_stack_terminate_accepts_reaped_zombie(monkeypatch):
    import asyncio

    from app import stack

    service = stack.SERVICES["llm"]
    manager = stack.StackManager()
    states = iter([True, False])
    monkeypatch.setattr(stack, "_owned", lambda current, pid: True)
    monkeypatch.setattr(stack, "_alive", lambda pid: next(states))
    monkeypatch.setattr(stack.StackManager, "_signal", staticmethod(lambda pid, sig: None))

    asyncio.run(manager._terminate(service, 4242))


def test_free_reports_unmanaged_llm_not_stopped(monkeypatch):
    import asyncio

    from app import stack

    manager = stack.StackManager()
    monkeypatch.setattr(stack.sysmon, "snapshot", lambda ttl=0: {"gpu": {}, "ram": {}})
    monkeypatch.setattr(stack, "_comfy_vram_free_mb", lambda url: asyncio_value(100))
    monkeypatch.setattr(stack, "_post_comfy_free", lambda url: asyncio_value(None))
    monkeypatch.setattr(stack, "_read_pid", lambda service: None)
    monkeypatch.setattr(stack, "_owned", lambda service, pid: False)

    async def asyncio_value(value):
        return value

    async def stop(_service_id):
        return {"managed_stopped": False}

    monkeypatch.setattr(manager, "stop", stop)
    result = asyncio.run(manager.free_memory(include_llm=True))
    assert result["llm_stopped"] is False
