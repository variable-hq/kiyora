from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient


def test_free_memory_reports_deltas(monkeypatch):
    from app import stack

    calls = {"vram": 0, "post": None}

    async def vram_free(url):
        calls["vram"] += 1
        return 1000 if calls["vram"] == 1 else 4000

    async def post_free(url, *, timeout=10.0):
        calls["post"] = url

    snapshots = iter([
        {"gpu": {"vram_used_mb": 6000}, "ram": {"available_mb": 2000}},
        {"gpu": {"vram_used_mb": 2000}, "ram": {"available_mb": 9000}},
    ])

    monkeypatch.setattr(stack, "_comfy_vram_free_mb", vram_free)
    monkeypatch.setattr(stack, "_post_comfy_free", post_free)
    monkeypatch.setattr(stack, "_read_pid", lambda service: None)
    monkeypatch.setattr(stack, "_find_pids", lambda service: [])
    monkeypatch.setattr(stack.sysmon, "snapshot", lambda ttl=0: next(snapshots))

    result = asyncio.run(stack.StackManager().free_memory())

    assert calls["post"] == stack.SERVICES["comfy"].url
    assert result["unloaded"] is True
    assert result["vram_freed_mb"] == 3000
    assert result["ram_freed_mb"] == 7000
    assert result["vram_used_after_mb"] == 2000
    assert result["llm_stopped"] is False


def test_free_memory_can_stop_the_llm(monkeypatch):
    from app import stack

    stopped = []
    calls = {"vram": 0}

    async def vram_free(url):
        calls["vram"] += 1
        return 1000 if calls["vram"] == 1 else 4000

    async def post_free(url, *, timeout=10.0):
        return None

    async def stop(service_id):
        stopped.append(service_id)
        return {"id": service_id, "state": "stopped", "managed_stopped": True}

    snapshot = {"gpu": {"vram_used_mb": 1000}, "ram": {"available_mb": 5000}}
    monkeypatch.setattr(stack, "_comfy_vram_free_mb", vram_free)
    monkeypatch.setattr(stack, "_post_comfy_free", post_free)
    monkeypatch.setattr(stack, "_read_pid", lambda service: None)
    monkeypatch.setattr(stack, "_find_pids", lambda service: [])
    monkeypatch.setattr(stack, "_rss_mb", lambda pid: None)
    monkeypatch.setattr(stack.sysmon, "snapshot", lambda ttl=0: snapshot)

    manager = stack.StackManager()
    monkeypatch.setattr(manager, "stop", stop)
    result = asyncio.run(manager.free_memory(include_llm=True))

    assert stopped == ["llm"]
    assert result["llm_stopped"] is True


def test_api_free_action(temp_db_for_api, monkeypatch):
    import app.main as main

    seen = []

    async def free_memory(*, include_llm=False):
        seen.append(include_llm)
        return {"ok": True, "unloaded": True, "llm_stopped": include_llm}

    monkeypatch.setattr(main.stack_manager, "free_memory", free_memory)

    with TestClient(main.app) as client:
        body = client.post("/api/stack", json={"action": "free"}).json()
        assert body["ok"] is True
        assert seen == [False]

        client.post("/api/stack", json={"action": "free", "llm": True})
        assert seen == [False, True]

        assert client.post("/api/stack", json={"action": "free", "service": "comfy"}).status_code == 400


def test_api_free_is_blocked_while_a_job_is_active(temp_db_for_api, monkeypatch):
    import app.main as main
    from app import db

    called = {"free": False}

    async def free_memory(*, include_llm=False):
        called["free"] = True
        return {"ok": True}

    monkeypatch.setattr(main.stack_manager, "free_memory", free_memory)

    with TestClient(main.app) as client:
        db.create_job({
            "id": "activejob", "profile": "sdxl_fast", "prompt": "still rendering",
            "status": "running", "created_at": db.now_iso(),
        })
        blocked = client.post("/api/stack", json={"action": "free"})
        assert blocked.status_code == 409
        assert "queued or running" in blocked.json()["detail"]
        assert called["free"] is False

        forced = client.post("/api/stack", json={"action": "free", "force": True})
        assert forced.status_code == 200
        assert forced.json()["deferred"] is True
        assert called["free"] is True


def test_stack_owns_service_requires_an_owned_pid(
    tmp_path,
    monkeypatch,
):
    from app import stack

    service = stack.SERVICES["comfy"]
    monkeypatch.setattr(stack, "_read_pid", lambda _service: 42)
    monkeypatch.setattr(stack, "_owned", lambda _service, pid: pid == 42)
    manager = stack.StackManager()

    assert manager.owns_service("comfy") is True
    assert manager.owns_service("comfy", url=service.url + "/") is True
    assert manager.owns_service("comfy", url="http://127.0.0.1:9999") is False
    assert manager.owns_service("unknown") is False

    monkeypatch.setattr(stack, "_owned", lambda _service, pid: False)
    assert manager.owns_service("comfy") is False


def test_stack_wait_ready_reports_starting_then_ready(monkeypatch):
    from app import stack

    manager = stack.StackManager()
    states = iter(
        [
            {"state": "starting"},
            {"state": "running"},
        ]
    )

    async def status(service_id):
        return next(states)

    monkeypatch.setattr(manager, "status", status)
    assert asyncio.run(manager.wait_ready("comfy", timeout_s=0.5))["state"] == "running"


def test_stack_wait_ready_fails_clearly_when_stopped(monkeypatch):
    from app import stack

    manager = stack.StackManager()

    async def status(service_id):
        return {"state": "stopped", "detail": None}

    monkeypatch.setattr(manager, "status", status)
    try:
        asyncio.run(manager.wait_ready("comfy", timeout_s=0.5))
    except stack.StackError as exc:
        assert "did not become ready" in str(exc)
    else:
        raise AssertionError("wait_ready should have failed")


def test_stack_restart_stops_then_starts(monkeypatch):
    from app import stack

    manager = stack.StackManager()
    calls = []

    async def stop(service_id):
        calls.append(("stop", service_id))
        return {"state": "stopped"}

    async def start(service_id):
        calls.append(("start", service_id))
        return {"state": "running"}

    monkeypatch.setattr(manager, "stop", stop)
    monkeypatch.setattr(manager, "start", start)

    result = asyncio.run(manager.restart("comfy"))

    assert result["state"] == "running"
    assert calls == [("stop", "comfy"), ("start", "comfy")]
