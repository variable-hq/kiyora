from __future__ import annotations

import asyncio
import json
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app.comfy import ComfyClient, ComfyError, ComfyFreeResult
from app.jobs import JobManager


class FakeAssistantProvider:
    provider_id = "qwen-local"

    def __init__(
        self,
        calls: list[str],
        *,
        unload_error: str | None = None,
        reload_error: str | None = None,
    ) -> None:
        self.calls = calls
        self.unload_error = unload_error
        self.reload_error = reload_error
        self.capabilities = SimpleNamespace(local_lifecycle=True)

    async def unload(self) -> None:
        self.calls.append("assistant:unload")
        if self.unload_error:
            raise RuntimeError(self.unload_error)

    async def reload(self) -> None:
        self.calls.append("assistant:reload")
        if self.reload_error:
            raise RuntimeError(self.reload_error)


class FakeComfyClient:
    def __init__(
        self,
        calls: list[str],
        *,
        free_error: str | None = None,
        submit_error: str | None = None,
    ) -> None:
        self.calls = calls
        self.free_error = free_error
        self.submit_error = submit_error
        self.queue_pending: list[list] = []
        self.queue_running: list[list] = []

    async def free_models(self, *, cancelled=None) -> ComfyFreeResult:
        self.calls.append("comfy:free")
        if self.free_error:
            raise RuntimeError(self.free_error)
        return ComfyFreeResult(
            outcome="released",
            accepted=True,
            vram_free_before=0,
            vram_free_after=200 * 1024 * 1024,
            freed_bytes=200 * 1024 * 1024,
        )

    async def submit(self, workflow, client_id):
        self.calls.append("comfy:submit")
        if self.submit_error:
            raise RuntimeError(self.submit_error)
        self.queue_pending = [[1, "prompt-1", {}, {}, []]]
        return "prompt-1"

    async def upload_image(self, path, name):
        self.calls.append("comfy:upload")
        return name

    async def view(self, filename, subfolder="", type_="output"):
        self.calls.append("comfy:view")
        return b"output"

    async def interrupt(self) -> None:
        self.calls.append("comfy:interrupt")
        self.queue_running = []

    async def interrupt_prompt(self, prompt_id: str) -> None:
        self.calls.append(f"comfy:interrupt-prompt:{prompt_id}")
        self.queue_running = [
            row for row in self.queue_running if row[1] != prompt_id
        ]

    async def remove_from_queue(
        self,
        prompt_ids: list[str],
        *,
        checked: bool = False,
    ) -> None:
        self.calls.append("comfy:remove")
        self.queue_pending = [
            row for row in self.queue_pending if row[1] not in prompt_ids
        ]

    async def queue(self, *, checked: bool = False):
        return {
            "queue_running": list(self.queue_running),
            "queue_pending": list(self.queue_pending),
        }

    async def history(self, prompt_id):
        return {}


class FakeBackend:
    id = "local"
    url = "http://local"
    token = ""
    tier = "local"
    check_models = False
    enabled = True
    rating = "public"
    origin = "core"
    hourly_usd = 0.0

    def __init__(self, client: FakeComfyClient, *, local: bool = True) -> None:
        self._client = client
        self._local = local

    @property
    def is_local(self) -> bool:
        return self._local

    def client(self):
        return self._client


class FakeBackends:
    def __init__(self, backend: FakeBackend) -> None:
        self.backend = backend
        self.default_id = backend.id

    def get(self, backend_id: str):
        return self.backend if backend_id == self.backend.id else None

    def resolve(self, backend_id: str):
        backend = self.get(backend_id)
        if backend is None:
            raise KeyError(backend_id)
        return backend


class FakeStackManager:
    def __init__(
        self,
        *,
        state: str = "running",
        owned: bool = True,
        stop_stopped: bool = True,
        restart_error: str | None = None,
    ) -> None:
        self.state = state
        self._service_states: dict[str, str] = {}
        self.owned = owned
        self.stop_stopped = stop_stopped
        self.restart_error = restart_error
        self.calls: list[tuple] = []
        self.on_restart = None

    def _state_for(self, service_id: str) -> str:
        return self._service_states.get(service_id, self.state)

    async def status(self, service_id: str):
        self.calls.append(("status", service_id))
        return {"id": service_id, "state": self._state_for(service_id)}

    async def stop(self, service_id: str):
        self.calls.append(("stop", service_id))
        if self.stop_stopped:
            self._service_states[service_id] = "stopped"
        state = self._state_for(service_id)
        return {
            "id": service_id,
            "state": state,
            "managed_stopped": bool(self.stop_stopped and state == "stopped"),
        }

    async def start(self, service_id: str):
        self.calls.append(("start", service_id))
        self._service_states[service_id] = "running"
        return {"id": service_id, "state": "running"}

    def owns_service(self, service_id: str, *, url: str | None = None) -> bool:
        self.calls.append(("owns", service_id))
        return self.owned

    async def restart(self, service_id: str):
        self.calls.append(("restart", service_id))
        if self.restart_error:
            raise RuntimeError(self.restart_error)
        self._service_states[service_id] = "running"
        if callable(self.on_restart):
            self.on_restart()
        return {"id": service_id, "state": "running"}

    async def wait_ready(self, service_id: str, *, timeout_s=None):
        self.calls.append(("wait_ready", service_id))
        return {"id": service_id, "state": "running"}


def _job(temp_db, job_id: str, *, profile: str = "sdxl_fast"):
    return temp_db.create_job({
        "id": job_id,
        "profile": profile,
        "prompt": "test",
        "backend": "local",
        "mode": "local",
        "status": "running",
        "policy_rating": "public",
        "policy_origin": "core",
        "started_at": temp_db.now_iso(),
    })


def _manager(
    monkeypatch,
    main,
    backend: FakeBackend,
    provider: FakeAssistantProvider,
) -> JobManager:
    main.registry.reload()
    main.lora_registry.load()
    worker = JobManager(
        main.registry,
        FakeBackends(backend),
        main.lora_registry,
        assistant_provider=provider,
    )

    async def monitor(*args, **kwargs):
        return {"outputs": {}}, {}

    async def save_outputs(*args, **kwargs):
        return ["output.png"]

    async def no_delivery(*args, **kwargs):
        return None

    monkeypatch.setattr(worker, "_monitor", monitor)
    monkeypatch.setattr(worker, "_save_outputs", save_outputs)
    monkeypatch.setattr("app.jobs.notifiers.deliver", no_delivery)
    monkeypatch.setattr("app.jobs.webhooks.deliver", no_delivery)
    return worker


@pytest.mark.asyncio
async def test_local_job_unloads_freezes_runs_and_reloads(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, "runtime-success")

    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "succeeded"
    assert saved["metrics"]["comfy_unload"]["outcome"] == "released"
    assert calls == [
        "assistant:unload",
        "comfy:free",
        "comfy:submit",
        "assistant:reload",
    ]


@pytest.mark.asyncio
async def test_unverifiable_unload_is_recorded_without_blocking_job(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, "runtime-unverifiable")

    async def unavailable_free(*, cancelled=None):
        calls.append("comfy:free")
        return ComfyFreeResult(
            outcome="unavailable",
            accepted=True,
            vram_free_before=None,
            vram_free_after=None,
            freed_bytes=None,
            warning="VRAM telemetry unavailable",
        )

    monkeypatch.setattr(client, "free_models", unavailable_free)

    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "succeeded"
    assert saved["metrics"]["comfy_unload"] == {
        "outcome": "unavailable",
        "accepted": True,
        "vram_free_before": None,
        "vram_free_after": None,
        "freed_bytes": None,
        "warning": "VRAM telemetry unavailable",
    }


@pytest.mark.asyncio
async def test_unknown_unload_outcome_fails_without_submit(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, "runtime-unknown-outcome")

    async def unknown_free(*, cancelled=None):
        calls.append("comfy:free")
        return None

    monkeypatch.setattr(client, "free_models", unknown_free)

    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "failed"
    assert saved["error_type"] == "ComfyError"
    assert "unknown outcome" in saved["error"]
    assert "comfy:submit" not in calls
    assert calls[-1] == "assistant:reload"


@pytest.mark.asyncio
async def test_local_lifecycle_provider_requires_both_hooks(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []
    provider = SimpleNamespace(
        provider_id="bad-local",
        capabilities=SimpleNamespace(local_lifecycle=True),
        unload=FakeAssistantProvider(calls).unload,
    )
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, "runtime-provider-hooks")

    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "failed"
    assert "missing unload/reload hooks" in saved["error"]
    assert calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("phase", "expected_calls"),
    [
        ("unload", ["assistant:unload", "assistant:reload"]),
        ("free", ["assistant:unload", "comfy:free", "assistant:reload"]),
        (
            "submit",
            [
                "assistant:unload",
                "comfy:free",
                "comfy:submit",
                "assistant:reload",
            ],
        ),
    ],
)
async def test_runtime_failures_reload_assistant_before_failing_job(
    temp_db_for_api,
    monkeypatch,
    phase,
    expected_calls,
):
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(
        calls,
        unload_error="unload failed" if phase == "unload" else None,
    )
    client = FakeComfyClient(
        calls,
        free_error="free failed" if phase == "free" else None,
        submit_error="submit failed" if phase == "submit" else None,
    )
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, f"runtime-failure-{phase}")

    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "failed"
    assert calls == expected_calls
    assert saved["policy_rating"] == "public"


@pytest.mark.asyncio
async def test_reload_failure_preserves_completed_output_and_records_recovery_error(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls, reload_error="reload failed")
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, "runtime-reload-failure")

    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "succeeded"
    assert saved["outputs"] == ["output.png"]
    assert "reload failed" in saved["metrics"]["runtime_recovery_error"]
    assert calls[-1] == "assistant:reload"


@pytest.mark.asyncio
async def test_already_stopped_local_qwen_does_not_block_or_restart_renderer(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []

    class AlreadyStoppedProvider(FakeAssistantProvider):
        async def unload(self) -> bool:
            self.calls.append("assistant:unload")
            return False

    provider = AlreadyStoppedProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, "runtime-llm-already-stopped")

    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "succeeded"
    assert calls == ["assistant:unload", "comfy:free", "comfy:submit"]


@pytest.mark.asyncio
async def test_remote_job_does_not_touch_local_gpu_runtime(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(
        monkeypatch,
        main,
        FakeBackend(client, local=False),
        provider,
    )
    job = _job(temp_db_for_api, "runtime-remote")

    await worker._run(job)

    assert temp_db_for_api.get_job(job["id"])["status"] == "succeeded"
    assert calls == ["comfy:submit"]


@pytest.mark.asyncio
async def test_cancel_during_runtime_still_reloads_assistant(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, "runtime-cancel")

    async def cancelling_monitor(*args, **kwargs):
        await worker.cancel(job["id"])
        return {"outputs": {}}, {}

    monkeypatch.setattr(worker, "_monitor", cancelling_monitor)

    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "cancelled"
    assert calls == [
        "assistant:unload",
        "comfy:free",
        "comfy:submit",
        "comfy:remove",
        "assistant:reload",
    ]


@pytest.mark.asyncio
async def test_cancel_during_free_does_not_interrupt_or_fail_job(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, "runtime-cancel-free")
    submitted_to_cancel = False

    async def blocking_free(*, cancelled=None):
        nonlocal submitted_to_cancel
        calls.append("comfy:free:start")
        submitted_to_cancel = True
        await asyncio.sleep(0.01)
        calls.append("comfy:free:end")
        raise RuntimeError("late preflight failure")

    monkeypatch.setattr(client, "free_models", blocking_free)

    run = asyncio.create_task(worker._run(job))
    while not submitted_to_cancel:
        await asyncio.sleep(0)
    cancelled = await worker.cancel(job["id"])
    await run

    assert cancelled["status"] == "cancelled"
    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "cancelled"
    assert saved["error_type"] == "cancelled"
    assert "comfy:interrupt" not in calls
    assert "comfy:submit" not in calls
    assert calls[-1] == "assistant:reload"


@pytest.mark.asyncio
async def test_cancel_during_submit_uses_owned_prompt_when_submit_returns(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, "runtime-cancel-submit")
    submitting = asyncio.Event()
    release = asyncio.Event()

    async def blocking_submit(workflow, client_id):
        calls.append("comfy:submit:start")
        submitting.set()
        await release.wait()
        calls.append("comfy:submit:end")
        client.queue_pending = [[1, "late-prompt", {}, {}, []]]
        return "late-prompt"

    monkeypatch.setattr(client, "submit", blocking_submit)
    monkeypatch.setattr(main, "manager", worker)
    run = asyncio.create_task(worker._run(job))
    await submitting.wait()
    response = await main.job_events(job["id"])
    events = response.body_iterator
    running = json.loads(
        (await anext(events)).removeprefix("data: ").strip()
    )
    assert running["status"] == "running"

    cancelled = await worker.cancel(job["id"])
    assert cancelled["status"] == "cancelled"
    assert "comfy:interrupt" not in calls
    pending = asyncio.create_task(anext(events))
    cancelled_snapshot = json.loads(
        (await asyncio.wait_for(pending, timeout=2))
        .removeprefix("data: ")
        .strip()
    )
    assert cancelled_snapshot["status"] == "cancelled"
    assert cancelled_snapshot["cancellation"]["state"] == "recovering"
    assert cancelled_snapshot["cancellation"]["can_retry"] is False
    assert not run.done()

    release.set()
    await run
    confirmed = json.loads(
        (await asyncio.wait_for(anext(events), timeout=2))
        .removeprefix("data: ")
        .strip()
    )
    assert confirmed["cancellation"]["state"] == "confirmed"
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(anext(events), timeout=1)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "cancelled"
    assert saved["comfy_prompt_id"] == "late-prompt"
    assert calls[-3:] == [
        "comfy:submit:end",
        "comfy:remove",
        "assistant:reload",
    ]


@pytest.mark.asyncio
async def test_cancel_waits_for_blocked_backend_cancellation_before_reload(
    temp_db_for_api,
    monkeypatch,
):
    import app.jobs as jobs
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, "runtime-cancel-blocked")
    queue_started = asyncio.Event()
    release_queue = asyncio.Event()

    async def monitor(*args, **kwargs):
        await worker._save_ws_preview(
            job["id"],
            b"\x00\x00\x00\x01\x00\x00\x00\x02preview",
        )
        return {"outputs": {}}, {}

    async def blocked_queue(*, checked=False):
        nonlocal queue_calls
        queue_calls += 1
        queue_started.set()
        await release_queue.wait()
        if client.calls.count("comfy:remove"):
            return {"queue_running": [], "queue_pending": []}
        return {
            "queue_running": [],
            "queue_pending": [[1, "prompt-1", {}, {}, []]],
        }

    queue_calls = 0
    monkeypatch.setattr(worker, "_monitor", monitor)
    monkeypatch.setattr(client, "queue", blocked_queue)
    run = asyncio.create_task(worker._run(job))
    async with asyncio.timeout(10):
        while not temp_db_for_api.get_job(job["id"]).get("comfy_prompt_id"):
            await asyncio.sleep(0.005)
    cancel = asyncio.create_task(worker.cancel(job["id"]))
    async with asyncio.timeout(10):
        await queue_started.wait()
    await asyncio.sleep(0)

    assert temp_db_for_api.get_job(job["id"])["status"] == "cancelled"
    assert worker._local_job_owner == job["id"]
    assert "assistant:reload" not in calls
    assert not run.done()

    release_queue.set()
    cancelled = await cancel
    await run
    saved = temp_db_for_api.get_job(job["id"])
    assert cancelled["status"] == "cancelled"
    assert saved["metrics"]["prompt_cancellation"]["confirmed"] is True
    assert jobs.snapshot(saved)["preview"] is None
    assert list(
        (Path(temp_db_for_api.config.OUTPUT_DIR) / job["id"]).glob(
            "kiyora-preview-*"
        )
    ) == []
    assert "assistant:reload" in calls
    assert worker._local_job_owner is None


@pytest.mark.asyncio
async def test_cancel_queue_failure_is_unconfirmed_and_keeps_gpu_lease(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, "runtime-cancel-unconfirmed")

    monitoring = asyncio.Event()
    release_monitor = asyncio.Event()

    async def monitor(*args, **kwargs):
        monitoring.set()
        await release_monitor.wait()
        return {"outputs": {}}, {}

    async def queue_failure(*, checked=False):
        raise RuntimeError("queue unavailable")

    monkeypatch.setattr(worker, "_monitor", monitor)
    monkeypatch.setattr(client, "queue", queue_failure)
    run = asyncio.create_task(worker._run(job))
    await monitoring.wait()
    cancelled = await worker.cancel(job["id"])
    release_monitor.set()
    await run

    saved = temp_db_for_api.get_job(job["id"])
    assert cancelled["status"] == "cancelled"
    assert saved["metrics"]["prompt_cancellation"]["confirmed"] is False
    assert "queue unavailable" in saved["metrics"]["prompt_cancellation"]["reason"]
    assert "assistant:reload" not in calls
    assert worker._local_job_owner == job["id"]


@pytest.mark.asyncio
async def test_cancel_during_output_fetch_cleans_owned_partial_and_reloads(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, "runtime-cancel-output")
    fetching = asyncio.Event()
    release = asyncio.Event()

    async def monitor(*args, **kwargs):
        return {
            "outputs": {
                "save": {
                    "images": [{"filename": "one.png", "type": "output"}]
                }
            }
        }, {}

    async def view(*args, **kwargs):
        fetching.set()
        calls.append("comfy:view")
        await release.wait()
        return b"partial"

    monkeypatch.setattr(worker, "_monitor", monitor)
    monkeypatch.setattr(
        worker,
        "_save_outputs",
        JobManager._save_outputs.__get__(worker, JobManager),
    )
    monkeypatch.setattr(client, "view", view)
    run = asyncio.create_task(worker._run(job))
    await fetching.wait()
    cancelled = await worker.cancel(job["id"])
    release.set()
    await run

    assert cancelled["status"] == "cancelled"
    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "cancelled"
    assert saved["outputs"] == []
    output_dir = Path(temp_db_for_api.config.OUTPUT_DIR) / job["id"]
    assert not (output_dir / "one.png").exists()
    assert calls[-1] == "assistant:reload"


@pytest.mark.asyncio
async def test_partial_output_fetch_failure_cleans_all_owned_files(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, "runtime-partial-output")
    output_dir = Path(temp_db_for_api.config.OUTPUT_DIR) / job["id"]
    original_reload = provider.reload

    async def reload_after_cleanup():
        assert not (output_dir / "one.png").exists()
        assert list(output_dir.glob("kiyora-preview-*")) == []
        await original_reload()

    monkeypatch.setattr(provider, "reload", reload_after_cleanup)

    async def monitor(*args, **kwargs):
        await worker._save_ws_preview(
            job["id"],
            b"\x00\x00\x00\x01\x00\x00\x00\x02preview",
        )
        return {
            "outputs": {
                "save": {
                    "images": [
                        {"filename": "one.png", "type": "output"},
                        {"filename": "two.png", "type": "output"},
                    ]
                }
            }
        }, {}

    async def view(filename, *args, **kwargs):
        if filename == "one.png":
            return b"one"
        raise RuntimeError("fetch failed")

    monkeypatch.setattr(worker, "_monitor", monitor)
    monkeypatch.setattr(
        worker,
        "_save_outputs",
        JobManager._save_outputs.__get__(worker, JobManager),
    )
    monkeypatch.setattr(client, "view", view)

    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "failed"
    assert "could not save all outputs" in saved["error"]
    assert saved["outputs"] == []
    assert not (output_dir / "one.png").exists()
    assert not (output_dir / "two.png").exists()
    assert list(output_dir.glob("kiyora-preview-*")) == []


@pytest.mark.asyncio
async def test_websocket_progress_and_preview_match_sse_contract(
    temp_db_for_api,
    monkeypatch,
):
    import app.jobs as jobs
    import app.main as main

    calls: list[str] = []
    worker = JobManager(
        main.registry,
        FakeBackends(FakeBackend(FakeComfyClient(calls))),
        main.lora_registry,
    )
    job = _job(temp_db_for_api, "runtime-sse")
    messages = iter([
        json.dumps({"type": "execution_start", "data": {"prompt_id": "p"}}),
        json.dumps({
            "type": "executing",
            "data": {"prompt_id": "p", "node": "12"},
        }),
        json.dumps({
            "type": "progress",
            "data": {"prompt_id": "p", "value": 4, "max": 8},
        }),
        b"\x00\x00\x00\x01\x00\x00\x00\x02preview-bytes",
    ])

    class Socket:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return False

        def __aiter__(self):
            return self

        async def __anext__(self):
            try:
                return next(messages)
            except StopIteration:
                raise StopAsyncIteration from None

    monkeypatch.setattr(jobs.websockets, "connect", lambda *args, **kwargs: Socket())
    monkeypatch.setattr(
        jobs.uuid,
        "uuid4",
        lambda: SimpleNamespace(hex="0" * 32),
    )
    await worker._ws_monitor(job["id"], "client", "p", worker.backends.backend, {})

    payload = jobs.snapshot(temp_db_for_api.get_job(job["id"]))
    expected = json.loads(
        (
            Path(__file__).parent
            / "fixtures"
            / "job_runtime_sse.json"
        ).read_text(encoding="utf-8")
    )["sampling_with_preview"]
    assert {
        key: payload[key]
        for key in (
            "status",
            "progress_value",
            "progress_max",
            "progress_pct",
            "stage",
            "runtime",
            "preview",
        )
    } == expected


@pytest.mark.asyncio
async def test_preview_snapshot_url_is_routable_and_frames_are_versioned(
    temp_db_for_api,
    monkeypatch,
):
    from fastapi.testclient import TestClient

    import app.jobs as jobs
    import app.main as main

    worker = JobManager(
        main.registry,
        FakeBackends(FakeBackend(FakeComfyClient([]))),
        main.lora_registry,
    )
    job = _job(temp_db_for_api, "runtime-preview-url")
    tokens = iter(["1" * 32, "2" * 32])
    monkeypatch.setattr(
        jobs.uuid,
        "uuid4",
        lambda: SimpleNamespace(hex=next(tokens)),
    )

    await worker._save_ws_preview(
        job["id"],
        b"\x00\x00\x00\x01\x00\x00\x00\x01frame-one",
    )
    first = jobs.snapshot(temp_db_for_api.get_job(job["id"]))["preview"]
    output_dir = Path(temp_db_for_api.config.OUTPUT_DIR) / job["id"]
    assert (output_dir / first["path"].split("/")[-1]).is_file()

    with TestClient(main.app) as client:
        response = client.get(first["url"])
    assert response.status_code == 200
    assert response.content == b"frame-one"

    await worker._save_ws_preview(
        job["id"],
        b"\x00\x00\x00\x01\x00\x00\x00\x01frame-two",
    )
    second = jobs.snapshot(temp_db_for_api.get_job(job["id"]))["preview"]
    assert second["url"] != first["url"]
    assert not (output_dir / first["path"].split("/")[-1]).exists()

    with TestClient(main.app) as client:
        response = client.get(second["url"])
    assert response.status_code == 200
    assert response.content == b"frame-two"


@pytest.mark.asyncio
async def test_cancelled_preview_is_removed_and_snapshot_reference_cleared(
    temp_db_for_api,
):
    import app.jobs as jobs
    import app.main as main

    worker = JobManager(
        main.registry,
        FakeBackends(FakeBackend(FakeComfyClient([]))),
        main.lora_registry,
    )
    job = _job(temp_db_for_api, "runtime-preview-cancel")
    await worker._save_ws_preview(
        job["id"],
        b"\x00\x00\x00\x01\x00\x00\x00\x02preview",
    )
    temp_db_for_api.update_job(job["id"], status="cancelled")
    worker._cleanup_outputs(list(worker._owned_outputs[job["id"]]))
    worker._clear_preview_reference(job["id"])

    saved = jobs.snapshot(temp_db_for_api.get_job(job["id"]))
    assert saved["preview"] is None
    assert "preview_path" not in saved["runtime"]
    output_dir = Path(temp_db_for_api.config.OUTPUT_DIR) / job["id"]
    assert list(output_dir.glob("kiyora-preview-*")) == []


@pytest.mark.asyncio
async def test_partial_write_failure_leaves_no_file_or_staging_entry(
    temp_db_for_api,
    monkeypatch,
):
    import app.jobs as jobs
    import app.main as main

    worker = JobManager(
        main.registry,
        FakeBackends(FakeBackend(FakeComfyClient([]))),
        main.lora_registry,
    )
    job = _job(temp_db_for_api, "runtime-partial-write")
    output_dir = Path(temp_db_for_api.config.OUTPUT_DIR) / job["id"]
    destination = output_dir / "output.png"
    original_write = jobs.os.write
    calls = 0

    def fail_after_partial(descriptor, payload):
        nonlocal calls
        calls += 1
        if calls == 1:
            return original_write(descriptor, payload[:2])
        raise OSError("injected write failure")

    monkeypatch.setattr(jobs.os, "write", fail_after_partial)
    with pytest.raises(jobs.OutputCleanupError, match="write failure"):
        await worker._write_owned_file_async(job["id"], destination, b"payload")

    assert not destination.exists()
    assert list(output_dir.iterdir()) == []


@pytest.mark.asyncio
async def test_post_link_unlink_failure_tracks_and_removes_destination(
    temp_db_for_api,
    monkeypatch,
):
    import app.jobs as jobs
    import app.main as main

    worker = JobManager(
        main.registry,
        FakeBackends(FakeBackend(FakeComfyClient([]))),
        main.lora_registry,
    )
    job = _job(temp_db_for_api, "runtime-post-link-failure")
    output_dir = Path(temp_db_for_api.config.OUTPUT_DIR) / job["id"]
    destination = output_dir / "output.png"
    original_unlink = jobs.Path.unlink
    failed = False

    def fail_staging_unlink(path, *args, **kwargs):
        nonlocal failed
        if path.suffix == ".tmp" and not failed:
            failed = True
            raise OSError("staging unlink failed")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(jobs.Path, "unlink", fail_staging_unlink)
    with pytest.raises(jobs.OutputCleanupError, match="staging file"):
        await worker._write_owned_file_async(
            job["id"],
            destination,
            b"published",
        )

    assert not destination.exists()
    assert list(output_dir.iterdir()) == []


@pytest.mark.asyncio
async def test_existing_output_is_never_overwritten(
    temp_db_for_api,
):
    import app.jobs as jobs
    import app.main as main

    worker = JobManager(
        main.registry,
        FakeBackends(FakeBackend(FakeComfyClient([]))),
        main.lora_registry,
    )
    job = _job(temp_db_for_api, "runtime-existing-output")
    output_dir = Path(temp_db_for_api.config.OUTPUT_DIR) / job["id"]
    destination = output_dir / "output.png"
    output_dir.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(b"original")

    with pytest.raises(jobs.OutputCleanupError, match="overwrite"):
        await worker._write_owned_file_async(
            job["id"],
            destination,
            b"replacement",
        )
    assert destination.read_bytes() == b"original"


@pytest.mark.asyncio
async def test_cancel_during_preview_write_waits_for_writer_then_cleans(
    temp_db_for_api,
    monkeypatch,
):
    import app.jobs as jobs
    import app.main as main

    worker = JobManager(
        main.registry,
        FakeBackends(FakeBackend(FakeComfyClient([]))),
        main.lora_registry,
    )
    job = _job(temp_db_for_api, "runtime-preview-write-cancel")
    started = threading.Event()
    release = threading.Event()
    original = worker._write_owned_file

    def delayed_write(job_id, destination, payload):
        started.set()
        release.wait(timeout=2)
        original(job_id, destination, payload)

    monkeypatch.setattr(worker, "_write_owned_file", delayed_write)
    task = asyncio.create_task(
        worker._save_ws_preview(
            job["id"],
            b"\x00\x00\x00\x01\x00\x00\x00\x02late-preview",
        )
    )
    while not started.is_set():
        await asyncio.sleep(0)
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task

    output_dir = Path(temp_db_for_api.config.OUTPUT_DIR) / job["id"]
    assert list(output_dir.iterdir()) == []
    assert jobs.snapshot(
        temp_db_for_api.get_job(job["id"])
    )["preview"] is None


@pytest.mark.asyncio
async def test_owned_output_cleanup_failure_is_reported(
    temp_db_for_api,
    monkeypatch,
):
    import app.jobs as jobs
    import app.main as main

    worker = JobManager(
        main.registry,
        FakeBackends(FakeBackend(FakeComfyClient([]))),
        main.lora_registry,
    )
    job = _job(temp_db_for_api, "runtime-cleanup-error")
    output_dir = Path(temp_db_for_api.config.OUTPUT_DIR) / job["id"]
    output_dir.mkdir(parents=True, exist_ok=True)
    owned = output_dir / "owned.png"
    owned.write_bytes(b"owned")

    monkeypatch.setattr(
        jobs.Path,
        "unlink",
        lambda self, *args, **kwargs: (_ for _ in ()).throw(
            OSError("cleanup denied")
        ),
    )
    error = worker._cleanup_outputs([owned])
    assert isinstance(error, jobs.OutputCleanupError)
    assert "cleanup denied" in str(error)


@pytest.mark.asyncio
async def test_pending_prompt_cancel_never_interrupts_unrelated_running_prompt():
    client = FakeComfyClient([])
    client.queue_pending = [[1, "owned", {}, {}, []]]
    client.queue_running = [[2, "other", {}, {}, []]]
    worker = JobManager(None, None)  # type: ignore[arg-type]

    result = await worker._cancel_owned_prompt(client, "owned")

    assert result == {
        "confirmed": True,
        "pending_removed": True,
        "running_interrupted": False,
        "verified": True,
    }
    assert client.calls == ["comfy:remove"]


@pytest.mark.asyncio
async def test_finished_or_unknown_prompt_is_not_interrupted():
    client = FakeComfyClient([])
    client.queue_running = [[2, "other", {}, {}, []]]
    worker = JobManager(None, None)  # type: ignore[arg-type]

    result = await worker._cancel_owned_prompt(client, "finished")

    assert result["verified"] is True
    assert result["pending_removed"] is False
    assert result["running_interrupted"] is False
    assert client.calls == []


@pytest.mark.asyncio
async def test_running_owned_prompt_is_interrupted_without_a_global_interrupt():
    client = FakeComfyClient([])
    client.queue_running = [
        [1, "owned", {}, {}, []],
        [2, "other", {}, {}, []],
    ]
    worker = JobManager(None, None)  # type: ignore[arg-type]

    result = await worker._cancel_owned_prompt(
        client, "owned", timeout_s=0.2
    )

    assert result["confirmed"] is True
    assert result["running_interrupted"] is True
    assert client.calls == ["comfy:interrupt-prompt:owned"]
    assert [row[1] for row in client.queue_running] == ["other"]


@pytest.mark.asyncio
async def test_pending_prompt_that_becomes_running_is_interrupted():
    client = FakeComfyClient([])
    removed = False
    interrupted = False

    async def moving_queue(*, checked=False):
        return {
            "queue_pending": [] if removed else [[1, "owned", {}, {}, []]],
            "queue_running": (
                [] if interrupted or not removed else [[1, "owned", {}, {}, []]]
            ),
        }

    async def remove(prompt_ids, *, checked=False):
        nonlocal removed
        client.calls.append("comfy:remove")
        removed = True

    async def interrupt_prompt(prompt_id):
        nonlocal interrupted
        client.calls.append(f"comfy:interrupt-prompt:{prompt_id}")
        interrupted = True

    client.queue = moving_queue
    client.remove_from_queue = remove
    client.interrupt_prompt = interrupt_prompt
    worker = JobManager(None, None)  # type: ignore[arg-type]

    result = await worker._cancel_owned_prompt(
        client, "owned", timeout_s=0.2
    )

    assert result["pending_removed"] is True
    assert result["running_interrupted"] is True
    assert result["confirmed"] is True
    assert client.calls == ["comfy:remove", "comfy:interrupt-prompt:owned"]


@pytest.mark.asyncio
async def test_older_comfyui_falls_back_to_not_interrupting_running_prompt():
    from app.comfy import ComfyTargetedInterruptUnsupported

    client = FakeComfyClient([])
    client.queue_running = [[1, "owned", {}, {}, []]]

    async def unsupported(prompt_id):
        client.calls.append(f"comfy:unsupported:{prompt_id}")
        raise ComfyTargetedInterruptUnsupported(
            "ComfyUI 0.3.57 or newer is required"
        )

    client.interrupt_prompt = unsupported
    worker = JobManager(None, None)  # type: ignore[arg-type]

    result = await worker._cancel_owned_prompt(client, "owned", timeout_s=0.2)

    assert result["running_interrupted"] is False
    assert result["confirmed"] is False
    assert "0.3.57" in result["reason"]
    assert client.calls == ["comfy:unsupported:owned"]


@pytest.mark.parametrize(
    ("status", "error_type", "phase"),
    [
        ("cancelled", "cancelled", "cancelled"),
        ("failed", "ComfyOutOfMemory", "failed"),
        ("succeeded", None, "complete"),
    ],
)
def test_terminal_snapshots_match_sse_contract(
    temp_db_for_api,
    status,
    error_type,
    phase,
):
    from app.jobs import snapshot

    job = _job(temp_db_for_api, f"runtime-terminal-{status}")
    temp_db_for_api.update_job(
        job["id"],
        status=status,
        error_type=error_type,
        metrics={"runtime": {"phase": phase, "completed": True}},
        completed_at=temp_db_for_api.now_iso(),
    )
    payload = snapshot(temp_db_for_api.get_job(job["id"]))
    expected = json.loads(
        (
            Path(__file__).parent
            / "fixtures"
            / "job_runtime_sse.json"
        ).read_text(encoding="utf-8")
    )["terminal"][status]

    assert {
        key: payload[key]
        for key in ("status", "error_type", "runtime")
    } == expected


@pytest.mark.asyncio
async def test_policy_revocation_after_remote_upload_prevents_submit(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import db

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(
        monkeypatch,
        main,
        FakeBackend(client, local=False),
        provider,
    )
    job = _job(
        temp_db_for_api,
        "runtime-policy-upload",
        profile="sdxl_edit",
    )
    upload = db.create_upload({
        "id": "runtime-public-input",
        "original_name": "input.png",
        "stored_name": "input.png",
        "path": "/missing/input.png",
        "mime": "image/png",
        "size": 1,
        "kind": "image",
        "created_at": db.now_iso(),
    })
    db.update_job(job["id"], input_id=upload["id"], inputs=[upload["id"]])
    job = db.get_job(job["id"])

    async def upload_image(*args, **kwargs):
        calls.append("comfy:upload")
        profile = main.registry.profiles[job["profile"]]
        monkeypatch.setitem(
            main.registry.profiles,
            job["profile"],
            replace(profile, rating="nsfw", origin="overlay"),
        )
        db.set_setting("rated_overlay_consent", "1")
        return "input.png"

    monkeypatch.setattr(client, "upload_image", upload_image)

    await worker._run(job)

    saved = db.get_job(job["id"])
    assert saved["status"] == "failed"
    assert saved["error_type"] == "RatingPolicyError"
    assert calls == ["comfy:upload"]


@pytest.mark.asyncio
async def test_policy_revocation_during_monitor_cancels_owned_prompt(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import db

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, "runtime-policy-monitor")

    async def monitor(*args, **kwargs):
        profile = main.registry.profiles[job["profile"]]
        monkeypatch.setitem(
            main.registry.profiles,
            job["profile"],
            replace(profile, rating="nsfw", origin="overlay"),
        )
        db.set_setting("rated_overlay_consent", "1")
        return {"outputs": {}}, {}

    monkeypatch.setattr(worker, "_monitor", monitor)
    await worker._run(job)

    saved = db.get_job(job["id"])
    assert saved["status"] == "failed"
    assert saved["error_type"] == "RatingPolicyError"
    assert calls[-2:] == [
        "comfy:remove",
        "assistant:reload",
    ]


@pytest.mark.asyncio
async def test_policy_revocation_during_output_fetch_drops_saved_files(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import db

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, "runtime-policy-output")

    async def monitor(*args, **kwargs):
        return {
            "outputs": {
                "save": {
                    "images": [{"filename": "one.png", "type": "output"}]
                }
            }
        }, {}

    async def view(*args, **kwargs):
        profile = main.registry.profiles[job["profile"]]
        monkeypatch.setitem(
            main.registry.profiles,
            job["profile"],
            replace(profile, rating="nsfw", origin="overlay"),
        )
        db.set_setting("rated_overlay_consent", "1")
        return b"denied-output"

    monkeypatch.setattr(worker, "_monitor", monitor)
    monkeypatch.setattr(
        worker,
        "_save_outputs",
        JobManager._save_outputs.__get__(worker, JobManager),
    )
    monkeypatch.setattr(client, "view", view)

    await worker._run(job)

    saved = db.get_job(job["id"])
    assert saved["status"] == "failed"
    assert saved["error_type"] == "RatingPolicyError"
    assert saved["outputs"] == []
    assert not (
        Path(temp_db_for_api.config.OUTPUT_DIR) / job["id"] / "one.png"
    ).exists()


@pytest.mark.asyncio
async def test_oom_failure_is_actionable_with_local_cpu_guidance(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(
        calls,
        submit_error="CUDA out of memory: allocation on device failed",
    )
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, "runtime-oom")

    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "failed"
    assert saved["error_type"] == "ComfyOutOfMemory"
    assert "lower resolution/steps" in saved["error"]
    assert "--cpu" in saved["error"]


@pytest.mark.asyncio
async def test_post_success_notification_failure_keeps_terminal_success(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, "runtime-post-success")

    async def fail_notification(*args, **kwargs):
        raise RuntimeError("notification unavailable")

    monkeypatch.setattr("app.jobs.notifiers.deliver", fail_notification)

    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "succeeded"
    assert saved["outputs"] == ["output.png"]
    assert saved["error_type"] is None
    assert calls[-1] == "assistant:reload"


@pytest.mark.asyncio
async def test_unresolved_recovery_continues_without_explicit_retry(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, "runtime-explicit-recovery")
    monitoring = asyncio.Event()
    finish_monitor = asyncio.Event()
    available = False

    async def monitor(*args, **kwargs):
        monitoring.set()
        await finish_monitor.wait()
        return {"outputs": {}}, {}

    async def queue(*, checked=False):
        if not available:
            raise RuntimeError("still unavailable")
        return {"queue_running": [], "queue_pending": []}

    monkeypatch.setattr(worker, "_monitor", monitor)
    monkeypatch.setattr(client, "queue", queue)
    run = asyncio.create_task(worker._run(job))
    await monitoring.wait()
    await worker.cancel(job["id"])
    finish_monitor.set()
    await run
    saved = temp_db_for_api.get_job(job["id"])
    while saved["metrics"]["prompt_cancellation"].get("attempts", 0) < 6:
        await asyncio.sleep(0.05)
        saved = temp_db_for_api.get_job(job["id"])
    assert saved["metrics"]["prompt_cancellation"]["recovering"] is True
    assert worker._local_job_owner == job["id"]

    available = True
    for _ in range(100):
        if worker._local_job_owner is None:
            break
        await asyncio.sleep(0.01)

    assert worker._local_job_owner is None
    assert calls.count("assistant:reload") == 1


@pytest.mark.asyncio
async def test_recovery_slow_poll_wakes_waiter_after_fast_window(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, "runtime-slow-recovery")
    monitor_started = asyncio.Event()
    finish_monitor = asyncio.Event()
    queue_calls = 0
    available = False

    async def monitor(*args, **kwargs):
        monitor_started.set()
        await finish_monitor.wait()
        return {"outputs": {}}, {}

    async def queue(*, checked=False):
        nonlocal queue_calls
        queue_calls += 1
        if not available:
            raise RuntimeError("temporary outage")
        return {"queue_running": [], "queue_pending": []}

    monkeypatch.setattr(worker, "_monitor", monitor)
    monkeypatch.setattr(client, "queue", queue)
    run = asyncio.create_task(worker._run(job))
    await monitor_started.wait()
    acquired = asyncio.Event()
    release_lease = asyncio.Event()

    async def parked_chat():
        async with worker.local_assistant_lease("already-parked"):
            acquired.set()
            await release_lease.wait()

    waiting = asyncio.create_task(parked_chat())
    await worker.cancel(job["id"])
    finish_monitor.set()
    await run

    for _ in range(100):
        saved = temp_db_for_api.get_job(job["id"])
        if saved["metrics"]["prompt_cancellation"].get("attempts", 0) >= 7:
            break
        await asyncio.sleep(0.05)
    assert waiting.done() is False
    available = True
    await asyncio.wait_for(acquired.wait(), timeout=2)

    assert acquired.is_set()
    assert calls.count("assistant:reload") == 1
    assert worker._local_job_owner is None
    release_lease.set()
    await waiting


@pytest.mark.asyncio
async def test_manager_stop_awaits_and_stops_recovery_tasks(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, "runtime-shutdown-recovery")
    monitoring = asyncio.Event()
    finish_monitor = asyncio.Event()

    async def monitor(*args, **kwargs):
        monitoring.set()
        await finish_monitor.wait()
        return {"outputs": {}}, {}

    async def queue(*, checked=False):
        raise RuntimeError("outage")

    monkeypatch.setattr(worker, "_monitor", monitor)
    monkeypatch.setattr(client, "queue", queue)
    run = asyncio.create_task(worker._run(job))
    await monitoring.wait()
    await worker.cancel(job["id"])
    finish_monitor.set()
    await run
    for _ in range(100):
        if worker._runtime_recovery_tasks:
            break
        await asyncio.sleep(0)

    tasks = list(worker._runtime_recovery_tasks.values())
    await worker.stop()

    assert tasks
    assert all(task.done() for task in tasks)
    assert worker._runtime_recovery_tasks == {}
    assert calls.count("assistant:reload") == 0
    assert worker._local_job_owner == job["id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("entry_path", ["user", "policy"])
async def test_unconfirmed_stop_reconciles_then_reloads_once(
    temp_db_for_api,
    monkeypatch,
    entry_path,
):
    import app.main as main
    from app import db

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(
        temp_db_for_api,
        f"runtime-reconcile-{entry_path}",
    )
    monitor_started = asyncio.Event()
    finish_monitor = asyncio.Event()
    queue_calls = 0

    async def monitor(*args, **kwargs):
        monitor_started.set()
        if entry_path == "user":
            await finish_monitor.wait()
        else:
            profile = main.registry.profiles[job["profile"]]
            monkeypatch.setitem(
                main.registry.profiles,
                job["profile"],
                replace(profile, rating="nsfw", origin="overlay"),
            )
            db.set_setting("rated_overlay_consent", "1")
        return {"outputs": {}}, {}

    async def transient_queue(*, checked=False):
        nonlocal queue_calls
        queue_calls += 1
        if queue_calls == 1:
            raise RuntimeError("transient queue outage")
        return {"queue_running": [], "queue_pending": []}

    monkeypatch.setattr(worker, "_monitor", monitor)
    monkeypatch.setattr(client, "queue", transient_queue)
    run = asyncio.create_task(worker._run(job))
    await monitor_started.wait()
    if entry_path == "user":
        cancelled = await worker.cancel(job["id"])
        assert cancelled["status"] == "cancelled"
        finish_monitor.set()
    await run

    saved = db.get_job(job["id"])
    assert saved["status"] in {"cancelled", "failed"}
    assert saved["metrics"]["prompt_cancellation"]["confirmed"] is False
    assert worker._local_job_owner == job["id"]

    acquired = asyncio.Event()

    async def next_chat():
        async with worker.local_assistant_lease("next-chat"):
            acquired.set()

    waiting = asyncio.create_task(next_chat())
    for _ in range(100):
        if acquired.is_set():
            break
        await asyncio.sleep(0.01)
    await waiting

    final = db.get_job(job["id"])
    assert final["metrics"]["prompt_cancellation"]["confirmed"] is True
    assert final["metrics"]["prompt_cancellation"]["recovering"] is False
    assert calls.count("assistant:reload") == 1
    assert worker._local_job_owner is None


@pytest.mark.asyncio
async def test_local_job_waits_for_assistant_gpu_lease(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, "runtime-waits-for-assistant")
    await worker.acquire_local_assistant("chat-request")

    run = asyncio.create_task(worker._run(job))
    await asyncio.sleep(0.02)
    assert calls == []

    await worker.release_local_assistant("chat-request")
    await run

    assert calls[:2] == ["assistant:unload", "comfy:free"]
    assert temp_db_for_api.get_job(job["id"])["status"] == "succeeded"


@pytest.mark.asyncio
async def test_local_gpu_lease_stays_owned_through_assistant_reload(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job(temp_db_for_api, "runtime-owned-through-reload")
    reload_started = asyncio.Event()
    finish_reload = asyncio.Event()

    async def blocked_reload():
        calls.append("assistant:reload")
        reload_started.set()
        await finish_reload.wait()

    monkeypatch.setattr(provider, "reload", blocked_reload)
    run = asyncio.create_task(worker._run(job))
    await reload_started.wait()

    assistant_acquired = asyncio.Event()

    async def chat():
        async with worker.local_assistant_lease("chat-after-job"):
            assistant_acquired.set()

    chat_task = asyncio.create_task(chat())
    await asyncio.sleep(0.02)
    assert assistant_acquired.is_set() is False

    finish_reload.set()
    await run
    await chat_task
    assert assistant_acquired.is_set()
    assert calls[-1] == "assistant:reload"


@pytest.mark.asyncio
async def test_local_assistant_lease_acquire_and_release_are_idempotent(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    worker = JobManager(main.registry, FakeBackends(
        FakeBackend(FakeComfyClient([]))
    ))
    await worker.acquire_local_assistant("same-owner")
    await worker.acquire_local_assistant("same-owner")
    await worker.release_local_assistant("same-owner")
    await worker.release_local_assistant("missing")
    async with worker.local_assistant_lease("next-owner"):
        pass


@pytest.mark.asyncio
async def test_cancelled_job_stops_waiting_for_assistant_lease(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []
    worker = _manager(
        monkeypatch,
        main,
        FakeBackend(FakeComfyClient(calls)),
        FakeAssistantProvider(calls),
    )
    job = _job(temp_db_for_api, "runtime-cancel-wait")
    await worker.acquire_local_assistant("active-chat")

    run = asyncio.create_task(worker._run(job))
    await asyncio.sleep(0.02)
    cancelled = await worker.cancel(job["id"])
    await run
    assert cancelled["status"] == "cancelled"
    assert temp_db_for_api.get_job(job["id"])["status"] == "cancelled"
    assert "comfy:free" not in calls
    assert "assistant:unload" not in calls
    await worker.release_local_assistant("active-chat")


@pytest.mark.asyncio
async def test_policy_revocation_during_free_prevents_reference_copy(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import db

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    upload = db.create_upload({
        "id": "runtime-revoked-input",
        "original_name": "input.png",
        "stored_name": "input.png",
        "path": "/missing/input.png",
        "mime": "image/png",
        "size": 1,
        "kind": "image",
        "created_at": db.now_iso(),
    })
    rated = replace(
        main.registry.profiles["sdxl_edit"],
        id="runtime-rated-edit",
        rating="nsfw",
        origin="overlay",
        enabled=True,
        requires_models=[],
    )
    monkeypatch.setitem(main.registry.profiles, rated.id, rated)
    db.set_setting("rated_overlay_consent", "1")
    job = _job(
        temp_db_for_api,
        "runtime-policy-free",
        profile=rated.id,
    )
    db.update_job(
        job["id"],
        input_id=upload["id"],
        inputs=[upload["id"]],
        policy_rating="nsfw",
        policy_origin="overlay",
    )
    job = db.get_job(job["id"])
    copies = []
    monkeypatch.setattr(
        "app.jobs.media.copy_to_comfy_input",
        lambda *args: copies.append(args) or "copied.png",
    )

    async def revoking_free(*, cancelled=None):
        calls.append("comfy:free")
        db.set_setting("rated_overlay_consent", "0")
        return ComfyFreeResult(
            outcome="released",
            accepted=True,
            vram_free_before=0,
            vram_free_after=256 * 1024 * 1024,
            freed_bytes=256 * 1024 * 1024,
        )

    monkeypatch.setattr(client, "free_models", revoking_free)

    await worker._run(job)

    saved = db.get_job(job["id"])
    assert saved["status"] == "failed"
    assert saved["error_type"] == "RatingPolicyError"
    assert copies == []
    assert "comfy:submit" not in calls
    assert calls[-1] == "assistant:reload"


@pytest.mark.asyncio
async def test_worker_claims_jobs_serially(monkeypatch):
    worker = JobManager(None, None)  # type: ignore[arg-type]
    jobs = iter([{"id": "one"}, {"id": "two"}])
    active = 0
    maximum = 0

    async def run(job):
        nonlocal active, maximum
        active += 1
        maximum = max(maximum, active)
        await asyncio.sleep(0.01)
        active -= 1
        if job["id"] == "two":
            worker._stop.set()

    monkeypatch.setattr("app.jobs.db.claim_next_job", lambda: next(jobs))
    monkeypatch.setattr(worker, "_run", run)

    await worker._worker()

    assert maximum == 1
    assert active == 0


def test_comfy_client_posts_model_unload():
    seen = {"stats": 0}

    def handler(request):
        if request.url.path == "/system_stats":
            seen["stats"] += 1
            free = 0 if seen["stats"] == 1 else 200 * 1024 * 1024
            return httpx.Response(200, json={"devices": [{"vram_free": free}]})
        seen["path"] = request.url.path
        seen["body"] = request.read()
        return httpx.Response(200, json={"ok": True})

    async def run():
        client = ComfyClient(base_url="https://gpu.example")
        await client._client.aclose()
        client._client = httpx.AsyncClient(
            base_url="https://gpu.example",
            transport=httpx.MockTransport(handler),
        )
        try:
            return await client.free_models()
        finally:
            await client.close()

    result = asyncio.run(run())
    assert seen["path"] == "/free"
    assert b'"unload_models":true' in seen["body"]
    assert b'"free_memory":true' in seen["body"]
    assert seen["stats"] == 2
    assert result.outcome == "released"
    assert result.freed_bytes == 200 * 1024 * 1024


def _install_fake_comfy_clock(monkeypatch) -> dict[str, float]:
    import app.comfy as comfy

    clock = {"now": 100.0}

    async def fake_sleep(delay):
        clock["now"] += max(0.0, delay)

    monkeypatch.setattr(comfy, "time", SimpleNamespace(monotonic=lambda: clock["now"]))
    monkeypatch.setattr(
        comfy,
        "asyncio",
        SimpleNamespace(sleep=fake_sleep, timeout=asyncio.timeout),
    )
    return clock


def test_comfy_client_reports_unavailable_vram_telemetry_truthfully():
    def handler(request):
        if request.url.path == "/system_stats":
            return httpx.Response(503, text="no telemetry")
        return httpx.Response(200, json={"ok": True})

    async def run():
        client = ComfyClient(base_url="https://gpu.example")
        await client._client.aclose()
        client._client = httpx.AsyncClient(
            base_url="https://gpu.example",
            transport=httpx.MockTransport(handler),
        )
        try:
            return await client.free_models(
                deadline_s=0.5,
                request_timeout_s=0.5,
                poll_interval_s=0.01,
            )
        finally:
            await client.close()

    result = asyncio.run(run())
    assert result.accepted is True
    assert result.outcome == "unavailable"
    assert result.warning


def test_comfy_client_reports_unchanged_vram_truthfully(monkeypatch):
    _install_fake_comfy_clock(monkeypatch)
    calls: list[str] = []

    def handler(request):
        calls.append(request.url.path)
        # A slow unload response must not consume the polling deadline.
        time.sleep(0.075)
        return httpx.Response(200, json={"ok": True})

    async def vram_free(*, timeout_s):
        return 100

    async def run():
        client = ComfyClient(base_url="https://gpu.example")
        await client._client.aclose()
        client._client = httpx.AsyncClient(
            base_url="https://gpu.example",
            transport=httpx.MockTransport(handler),
        )
        client._vram_free = vram_free
        try:
            return await client.free_models(
                deadline_s=0.05,
                request_timeout_s=0.05,
                poll_interval_s=0.01,
            )
        finally:
            await client.close()

    result = asyncio.run(run())
    assert calls == ["/free"]
    assert result.accepted is True
    assert result.outcome == "unchanged"
    assert result.vram_free_before == 100
    assert result.vram_free_after == 100
    assert result.warning


@pytest.mark.parametrize(
    ("good_readings", "later", "expected"),
    [
        # Only the final, cut-short poll fails.
        (1000, None, "unchanged"),
        # An early reading followed by sustained failures proves nothing.
        (2, None, "unavailable"),
        # A failed poll is retried until the release shows up.
        (1, 200 * 1024 * 1024, "released"),
    ],
)
def test_comfy_client_tolerates_a_failed_unload_poll(
    good_readings,
    later,
    expected,
    monkeypatch,
):
    polls = {"count": 0}
    _install_fake_comfy_clock(monkeypatch)

    async def run():
        client = ComfyClient(base_url="https://gpu.example")
        await client._client.aclose()
        client._client = httpx.AsyncClient(
            base_url="https://gpu.example",
            transport=httpx.MockTransport(lambda _request: httpx.Response(200)),
        )

        async def vram_free(*, timeout_s):
            polls["count"] += 1
            if timeout_s < 0.005:
                return None
            if polls["count"] <= good_readings:
                return 100
            if polls["count"] == good_readings + 1:
                return None
            return later

        client._vram_free = vram_free
        try:
            return await client.free_models(
                deadline_s=0.3,
                request_timeout_s=0.05,
                poll_interval_s=0.01,
            )
        finally:
            await client.close()

    assert asyncio.run(run()).outcome == expected


def test_comfy_client_skips_unload_post_after_cancellation():
    state = {"cancelled": False, "posted": False}

    def handler(request):
        if request.url.path == "/system_stats":
            state["cancelled"] = True
            return httpx.Response(200, json={"devices": [{"vram_free": 100}]})
        state["posted"] = True
        return httpx.Response(200, json={"ok": True})

    async def run():
        client = ComfyClient(base_url="https://gpu.example")
        await client._client.aclose()
        client._client = httpx.AsyncClient(
            base_url="https://gpu.example",
            transport=httpx.MockTransport(handler),
        )
        try:
            return await client.free_models(cancelled=lambda: state["cancelled"])
        finally:
            await client.close()

    result = asyncio.run(run())
    assert result.accepted is False
    assert result.outcome == "unavailable"
    assert state["posted"] is False


def test_comfy_client_preflight_has_a_short_total_deadline():
    async def handler(request):
        await asyncio.sleep(0.2)
        payload = (
            {"devices": [{"vram_free": 100}]}
            if request.url.path == "/system_stats"
            else {"ok": True}
        )
        return httpx.Response(
            200,
            json=payload,
        )

    async def run():
        client = ComfyClient(base_url="https://gpu.example")
        await client._client.aclose()
        client._client = httpx.AsyncClient(
            base_url="https://gpu.example",
            transport=httpx.MockTransport(handler),
        )
        started = asyncio.get_running_loop().time()
        try:
            with pytest.raises(ComfyError, match="timed out"):
                await client.free_models(
                    deadline_s=0.1,
                    request_timeout_s=0.05,
                    poll_interval_s=0.01,
                )
        finally:
            elapsed = asyncio.get_running_loop().time() - started
            await client.close()
        return elapsed

    assert asyncio.run(run()) < 0.15


def test_comfy_client_surfaces_unload_failure():
    def handler(request):
        if request.url.path == "/system_stats":
            return httpx.Response(200, json={"devices": []})
        return httpx.Response(503, text="busy")

    async def run():
        client = ComfyClient(base_url="https://gpu.example")
        await client._client.aclose()
        client._client = httpx.AsyncClient(
            base_url="https://gpu.example",
            transport=httpx.MockTransport(handler),
        )
        try:
            with pytest.raises(ComfyError, match="unload request") as exc:
                await client.free_models()
            assert exc.value.status_code == 503
        finally:
            await client.close()

    asyncio.run(run())


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["queue", "remove", "interrupt"])
async def test_comfy_client_checked_cancel_rejects_http_failure(method):
    from app.comfy import ComfyClient, ComfyError

    def handler(request):
        if request.url.path == "/system_stats":
            return httpx.Response(
                200, json={"system": {"comfyui_version": "0.3.57"}},
            )
        return httpx.Response(503, text="unavailable")

    client = ComfyClient(base_url="https://gpu.example")
    await client._client.aclose()
    client._client = httpx.AsyncClient(
        base_url="https://gpu.example",
        transport=httpx.MockTransport(handler),
    )
    try:
        match = "interrupt" if method == "interrupt" else "failed"
        with pytest.raises(ComfyError, match=match):
            if method == "queue":
                await client.queue(checked=True)
            elif method == "remove":
                await client.remove_from_queue(["prompt"], checked=True)
            else:
                await client.interrupt_prompt("prompt")
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_comfy_client_interrupt_prompt_targets_one_prompt():
    from app.comfy import ComfyClient

    seen: dict[str, object] = {}

    def handler(request):
        if request.url.path == "/system_stats":
            return httpx.Response(
                200, json={"system": {"comfyui_version": "0.3.57"}},
            )
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(200)

    client = ComfyClient(base_url="https://gpu.example")
    await client._client.aclose()
    client._client = httpx.AsyncClient(
        base_url="https://gpu.example",
        transport=httpx.MockTransport(handler),
    )
    try:
        await client.interrupt_prompt("prompt-1")
    finally:
        await client.close()
    assert seen == {
        "path": "/interrupt",
        "body": {"prompt_id": "prompt-1"},
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("version", ["0.3.56", "", None])
async def test_comfy_client_skips_targeted_interrupt_on_older_or_unknown_version(
    version,
):
    from app.comfy import ComfyClient, ComfyTargetedInterruptUnsupported

    calls: list[str] = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path == "/system_stats":
            return httpx.Response(
                200, json={"system": {"comfyui_version": version}},
            )
        return httpx.Response(200)

    client = ComfyClient(base_url="https://gpu.example")
    await client._client.aclose()
    client._client = httpx.AsyncClient(
        base_url="https://gpu.example",
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(ComfyTargetedInterruptUnsupported):
            await client.interrupt_prompt("prompt-1")
    finally:
        await client.close()
    assert calls == ["/system_stats"]


@pytest.mark.asyncio
async def test_comfy_client_checked_cancel_accepts_valid_empty_queue():
    from app.comfy import ComfyClient

    def handler(request):
        return httpx.Response(
            200,
            json={"queue_running": [], "queue_pending": []},
        )

    client = ComfyClient(base_url="https://gpu.example")
    await client._client.aclose()
    client._client = httpx.AsyncClient(
        base_url="https://gpu.example",
        transport=httpx.MockTransport(handler),
    )
    try:
        assert await client.queue(checked=True) == {
            "queue_running": [],
            "queue_pending": [],
        }
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_comfy_client_checked_cancel_rejects_malformed_queue():
    from app.comfy import ComfyClient, ComfyError

    def handler(request):
        return httpx.Response(200, json={"queue_running": []})

    client = ComfyClient(base_url="https://gpu.example")
    await client._client.aclose()
    client._client = httpx.AsyncClient(
        base_url="https://gpu.example",
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(ComfyError, match="malformed"):
            await client.queue(checked=True)
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_preflight_memory_guard_stops_owned_llm_and_restores_when_idle(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    stack = FakeStackManager(state="running", owned=True)
    worker.stack_manager = stack
    snapshots = [
        {"ram": {"available_mb": 1000, "swap_used_mb": 0}},
        {"ram": {"available_mb": 9000, "swap_used_mb": 0}},
    ]
    monkeypatch.setattr(
        "app.jobs.sysmon.snapshot",
        lambda ttl=0: snapshots.pop(0) if snapshots else {
            "ram": {"available_mb": 9000, "swap_used_mb": 0}
        },
    )
    job = _job(temp_db_for_api, "runtime-preflight-owned")

    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "succeeded"
    assert ("stop", "llm") in stack.calls
    assert ("start", "llm") in stack.calls
    memory = saved["metrics"]["preflight_memory"]
    assert memory["llm_stopped"] is True
    assert memory["available_before_mb"] == 1000
    assert memory["available_after_mb"] == 9000
    assert "warning" not in memory
    assert worker._llm_stopped_by_memory_guard is False


@pytest.mark.asyncio
async def test_preflight_memory_guard_never_stops_unowned_llm(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    stack = FakeStackManager(state="running", owned=False)
    worker.stack_manager = stack
    snapshot = {"ram": {"available_mb": 500, "swap_used_mb": 0}}
    monkeypatch.setattr(
        "app.jobs.sysmon.snapshot",
        lambda ttl=0: snapshot,
    )
    job = _job(temp_db_for_api, "runtime-preflight-external")

    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "succeeded"
    assert ("stop", "llm") not in stack.calls
    assert ("start", "llm") not in stack.calls
    memory = saved["metrics"]["preflight_memory"]
    assert memory["llm_stopped"] is False
    assert "outside Kiyora" in memory["warning"]
    assert "outside Kiyora" in saved["metrics"]["memory_warning"]


@pytest.mark.asyncio
async def test_stall_watchdog_interrupts_owned_prompt_and_releases_queue(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import jobs

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    monkeypatch.setattr(worker, "_monitor", JobManager._monitor.__get__(worker, JobManager))
    monkeypatch.setattr(jobs.config, "JOB_STALL_TIMEOUT_S", 0.05)
    monkeypatch.setattr(jobs.config, "JOB_QUEUE_TIMEOUT_S", 5)
    monkeypatch.setattr(jobs.config, "JOB_INTERRUPT_TIMEOUT_S", 0.05)

    async def submit(workflow, client_id):
        calls.append("comfy:submit")
        client.queue_pending = []
        client.queue_running = [[1, "prompt-1", {}, {}, []]]
        return "prompt-1"

    async def frozen_ws(job_id, client_id, prompt_id, backend, timings, *, watch=None):
        assert watch is not None
        watch.phase = "sampling"
        watch.progress_seen = True
        watch.last_progress_value = 1
        watch.last_progress_max = 8
        watch.last_progress_at = time.monotonic()
        await asyncio.sleep(10)

    monkeypatch.setattr(client, "submit", submit)
    monkeypatch.setattr(worker, "_ws_monitor", frozen_ws)
    job = _job(temp_db_for_api, "runtime-stall-targeted")

    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "failed"
    assert saved["error_type"] == "ComfyStall"
    assert saved["metrics"]["stall"]["phase"] == "sampling"
    assert saved["metrics"]["stall_recovery"]["confirmed"] is True
    assert saved["metrics"]["stall_recovery"]["action"] == "targeted_interrupt"
    assert "comfy:interrupt-prompt:prompt-1" in calls
    assert "comfy:interrupt" not in calls
    assert worker._local_job_owner is None

    async def recovered_monitor(*args, **kwargs):
        return {"outputs": {}}, {}

    monkeypatch.setattr(worker, "_monitor", recovered_monitor)
    next_job = _job(temp_db_for_api, "runtime-stall-next")
    await worker._run(next_job)
    assert temp_db_for_api.get_job(next_job["id"])["status"] == "succeeded"


@pytest.mark.asyncio
async def test_stall_watchdog_ignores_slow_but_progressing_job(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import jobs

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    monkeypatch.setattr(worker, "_monitor", JobManager._monitor.__get__(worker, JobManager))
    monkeypatch.setattr(jobs.config, "JOB_STALL_TIMEOUT_S", 0.04)
    monkeypatch.setattr(jobs.config, "JOB_QUEUE_TIMEOUT_S", 0.04)
    monkeypatch.setattr(jobs.config, "JOB_INTERRUPT_TIMEOUT_S", 0.05)

    clock = {"now": 100.0}
    monkeypatch.setattr(
        jobs,
        "time",
        SimpleNamespace(monotonic=lambda: clock["now"]),
    )
    original_watch = jobs.ProgressWatch

    def watch_on_test_clock():
        return original_watch(
            started_at=clock["now"],
            last_progress_at=clock["now"],
        )

    monkeypatch.setattr(jobs, "ProgressWatch", watch_on_test_clock)
    tick = asyncio.Event()
    acked = asyncio.Event()
    history_calls = 0

    async def submit(workflow, client_id):
        calls.append("comfy:submit")
        client.queue_pending = []
        client.queue_running = [[1, "prompt-1", {}, {}, []]]
        return "prompt-1"

    async def history(prompt_id):
        nonlocal history_calls
        history_calls += 1
        if history_calls > 5:
            return {"prompt-1": {"outputs": {}}}
        clock["now"] += 0.02
        tick.set()
        await acked.wait()
        acked.clear()
        return {}

    async def progressing_ws(job_id, client_id, prompt_id, backend, timings, *, watch=None):
        assert watch is not None
        for step in range(5):
            await tick.wait()
            tick.clear()
            watch.mark_progress(clock["now"], 1 + (step % 4), 8)
            acked.set()

    monkeypatch.setattr(client, "submit", submit)
    monkeypatch.setattr(client, "history", history)
    monkeypatch.setattr(worker, "_ws_monitor", progressing_ws)
    job = _job(temp_db_for_api, "runtime-progressing")

    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "succeeded"
    assert history_calls == 6
    assert clock["now"] - 100.0 > jobs.config.JOB_STALL_TIMEOUT_S
    assert "stall" not in saved["metrics"]
    assert "comfy:interrupt-prompt:prompt-1" not in calls
    assert "comfy:interrupt" not in calls


@pytest.mark.asyncio
async def test_stall_watchdog_uses_longer_video_timeout(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import jobs

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    monkeypatch.setattr(worker, "_monitor", JobManager._monitor.__get__(worker, JobManager))
    monkeypatch.setattr(jobs.config, "JOB_STALL_TIMEOUT_S", 0.02)
    monkeypatch.setattr(jobs.config, "JOB_STALL_VIDEO_TIMEOUT_S", 5)
    monkeypatch.setattr(jobs.config, "JOB_QUEUE_TIMEOUT_S", 0.2)
    monkeypatch.setattr(jobs.config, "JOB_INTERRUPT_TIMEOUT_S", 0.05)
    started = time.monotonic()

    async def submit(workflow, client_id):
        calls.append("comfy:submit")
        client.queue_pending = []
        client.queue_running = [[1, "prompt-1", {}, {}, []]]
        return "prompt-1"

    async def history(prompt_id):
        if time.monotonic() - started >= 0.2:
            return {"prompt-1": {"outputs": {}}}
        return {}

    async def frozen_ws(job_id, client_id, prompt_id, backend, timings, *, watch=None):
        assert watch is not None
        watch.phase = "sampling"
        watch.progress_seen = True
        watch.last_progress_value = 1
        watch.last_progress_max = 8
        watch.last_progress_at = time.monotonic()
        await asyncio.sleep(10)

    monkeypatch.setattr(client, "submit", submit)
    monkeypatch.setattr(client, "history", history)
    monkeypatch.setattr(worker, "_ws_monitor", frozen_ws)
    job = _job(temp_db_for_api, "runtime-video-timing", profile="wan_t2v")

    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "succeeded"
    assert "stall" not in saved["metrics"]


@pytest.mark.asyncio
async def test_stuck_prompt_never_sends_global_interrupt_and_restarts_when_owned(
    temp_db_for_api,
):
    client = FakeComfyClient([])
    client.queue_pending = []
    client.queue_running = [
        [1, "owned", {}, {}, []],
        [2, "other", {}, {}, []],
    ]

    async def stuck_interrupt_prompt(prompt_id):
        client.calls.append(f"comfy:interrupt-prompt:{prompt_id}")

    client.interrupt_prompt = stuck_interrupt_prompt
    backend = FakeBackend(client)
    worker = JobManager(None, None)  # type: ignore[arg-type]
    worker.stack_manager = FakeStackManager(owned=True)

    blocked = await worker._resolve_stuck_prompt(
        "job-other",
        client,
        "owned",
        backend,
        timeout_s=0.05,
    )
    assert blocked["confirmed"] is False
    assert blocked["action"] == "blocked_by_other_prompt"
    assert "comfy:interrupt" not in client.calls
    assert client.queue_running

    stack = FakeStackManager(owned=True)
    stack.on_restart = lambda: setattr(client, "queue_running", [])
    worker.stack_manager = stack
    client.queue_running = [[1, "owned", {}, {}, []]]
    cleared = await worker._resolve_stuck_prompt(
        "job-sole",
        client,
        "owned",
        backend,
        timeout_s=0.05,
    )
    assert cleared["confirmed"] is True
    assert cleared["global_interrupted"] is False
    assert cleared["comfy_restarted"] is True
    assert cleared["action"] == "restart_comfyui"
    assert "comfy:interrupt" not in client.calls
    assert ("restart", "comfy") in stack.calls


@pytest.mark.asyncio
async def test_owned_renderer_keeps_other_prompt_when_running_slot_changes(
    temp_db_for_api,
    monkeypatch,
):
    from app import jobs
    from app.comfy import ComfyTargetedInterruptUnsupported

    monkeypatch.setattr(jobs.config, "JOB_INTERRUPT_TIMEOUT_S", 0.05)
    calls: list[str] = []
    client = FakeComfyClient(calls)
    client.queue_pending = []
    client.queue_running = [[1, "owned", {}, {}, []]]

    async def unsupported(prompt_id):
        calls.append(f"comfy:interrupt-prompt:{prompt_id}")
        raise ComfyTargetedInterruptUnsupported(
            "ComfyUI 0.3.57 or newer is required"
        )

    async def stuck_global_interrupt():
        calls.append("comfy:interrupt")

    client.interrupt_prompt = unsupported
    client.interrupt = stuck_global_interrupt
    queue_calls = 0

    async def changing_queue(*, checked=False):
        nonlocal queue_calls
        queue_calls += 1
        if queue_calls >= 3:
            client.queue_running = [[2, "other", {}, {}, []]]
        return {
            "queue_pending": list(client.queue_pending),
            "queue_running": list(client.queue_running),
        }

    client.queue = changing_queue
    stack = FakeStackManager(owned=True)
    worker = JobManager(None, None)  # type: ignore[arg-type]
    worker.stack_manager = stack

    result = await worker._resolve_stuck_prompt(
        "job-slot-change",
        client,
        "owned",
        FakeBackend(client),
        timeout_s=0.05,
    )

    assert result["confirmed"] is True
    assert result["action"] == "already_stopped"
    assert "comfy:interrupt" not in calls
    assert ("restart", "comfy") not in stack.calls
    assert [row[1] for row in client.queue_running] == ["other"]


@pytest.mark.asyncio
async def test_owned_comfyui_restart_clears_stalled_prompt_and_lease(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import jobs

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    stack = FakeStackManager(owned=True)
    worker.stack_manager = stack
    monkeypatch.setattr(worker, "_monitor", JobManager._monitor.__get__(worker, JobManager))
    monkeypatch.setattr(jobs.config, "JOB_STALL_TIMEOUT_S", 0.05)
    monkeypatch.setattr(jobs.config, "JOB_QUEUE_TIMEOUT_S", 5)
    monkeypatch.setattr(jobs.config, "JOB_INTERRUPT_TIMEOUT_S", 0.05)

    async def submit(workflow, client_id):
        calls.append("comfy:submit")
        client.queue_pending = []
        client.queue_running = [[1, "prompt-1", {}, {}, []]]
        return "prompt-1"

    async def stuck_interrupt_prompt(prompt_id):
        calls.append(f"comfy:interrupt-prompt:{prompt_id}")

    async def stuck_global_interrupt():
        calls.append("comfy:interrupt")

    async def frozen_ws(job_id, client_id, prompt_id, backend, timings, *, watch=None):
        assert watch is not None
        watch.phase = "sampling"
        watch.progress_seen = True
        watch.last_progress_value = 1
        watch.last_progress_max = 8
        watch.last_progress_at = time.monotonic()
        await asyncio.sleep(10)

    stack.on_restart = lambda: setattr(client, "queue_running", [])
    monkeypatch.setattr(client, "submit", submit)
    monkeypatch.setattr(client, "interrupt_prompt", stuck_interrupt_prompt)
    monkeypatch.setattr(client, "interrupt", stuck_global_interrupt)
    monkeypatch.setattr(worker, "_ws_monitor", frozen_ws)
    job = _job(temp_db_for_api, "runtime-stall-restart")

    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "failed"
    assert saved["error_type"] == "ComfyStall"
    assert saved["metrics"]["stall_recovery"]["comfy_restarted"] is True
    assert saved["metrics"]["stall_recovery"]["confirmed"] is True
    assert ("restart", "comfy") in stack.calls
    assert ("wait_ready", "comfy") in stack.calls
    assert worker._local_job_owner is None

    async def recovered_monitor(*args, **kwargs):
        return {"outputs": {}}, {}

    monkeypatch.setattr(worker, "_monitor", recovered_monitor)
    next_job = _job(temp_db_for_api, "runtime-stall-restart-next")
    await worker._run(next_job)
    assert temp_db_for_api.get_job(next_job["id"])["status"] == "succeeded"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("is_local", "stack_owned"),
    [(True, False), (False, True)],
)
async def test_external_or_remote_comfyui_is_never_restarted(
    temp_db_for_api,
    monkeypatch,
    is_local,
    stack_owned,
):
    import app.main as main
    from app import jobs

    monkeypatch.setattr(jobs.config, "JOB_INTERRUPT_TIMEOUT_S", 0.05)
    calls: list[str] = []
    client = FakeComfyClient(calls)
    client.queue_pending = []
    client.queue_running = [[1, "owned", {}, {}, []]]

    async def stuck_interrupt_prompt(prompt_id):
        calls.append(f"comfy:interrupt-prompt:{prompt_id}")

    async def stuck_global_interrupt():
        calls.append("comfy:interrupt")

    client.interrupt_prompt = stuck_interrupt_prompt
    client.interrupt = stuck_global_interrupt
    stack = FakeStackManager(owned=stack_owned)
    worker = JobManager(
        main.registry,
        FakeBackends(FakeBackend(client, local=is_local)),
        main.lora_registry,
        stack_manager=stack,
    )

    result = await worker._resolve_stuck_prompt(
        "job-external",
        client,
        "owned",
        FakeBackend(client, local=is_local),
        timeout_s=0.05,
    )

    assert result["confirmed"] is False
    assert result["action"] == "external_unresolved"
    assert "did not restart" in result["reason"]
    assert ("restart", "comfy") not in stack.calls


@pytest.mark.asyncio
async def test_stall_watchdog_recovers_from_transient_history_timeout(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import jobs

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    monkeypatch.setattr(
        worker,
        "_monitor",
        JobManager._monitor.__get__(worker, JobManager),
    )
    monkeypatch.setattr(jobs.config, "JOB_STALL_TIMEOUT_S", 0.3)
    monkeypatch.setattr(jobs.config, "JOB_QUEUE_TIMEOUT_S", 5)
    monkeypatch.setattr(jobs.config, "JOB_INTERRUPT_TIMEOUT_S", 0.05)
    history_calls = 0

    async def submit(workflow, client_id):
        calls.append("comfy:submit")
        client.queue_pending = []
        client.queue_running = [[1, "prompt-1", {}, {}, []]]
        return "prompt-1"

    async def history(prompt_id):
        nonlocal history_calls
        history_calls += 1
        if history_calls == 1:
            raise httpx.ReadTimeout("history read timed out")
        return {"prompt-1": {"outputs": {}}}

    async def frozen_ws(job_id, client_id, prompt_id, backend, timings, *, watch=None):
        assert watch is not None
        watch.phase = "sampling"
        watch.progress_seen = True
        watch.last_progress_value = 1
        watch.last_progress_max = 8
        watch.last_progress_at = time.monotonic()
        await asyncio.sleep(10)

    monkeypatch.setattr(client, "submit", submit)
    monkeypatch.setattr(client, "history", history)
    monkeypatch.setattr(worker, "_ws_monitor", frozen_ws)
    job = _job(temp_db_for_api, "runtime-transient-history-timeout")

    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "succeeded"
    assert history_calls >= 2
    assert "stall" not in saved["metrics"]
    assert "comfy:interrupt-prompt:prompt-1" not in calls


@pytest.mark.asyncio
async def test_stall_watchdog_reaches_recovery_after_history_failures(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import jobs

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    monkeypatch.setattr(
        worker,
        "_monitor",
        JobManager._monitor.__get__(worker, JobManager),
    )
    monkeypatch.setattr(jobs.config, "JOB_STALL_TIMEOUT_S", 0.08)
    monkeypatch.setattr(jobs.config, "JOB_QUEUE_TIMEOUT_S", 5)
    monkeypatch.setattr(jobs.config, "JOB_INTERRUPT_TIMEOUT_S", 0.05)

    async def submit(workflow, client_id):
        calls.append("comfy:submit")
        client.queue_pending = []
        client.queue_running = [[1, "prompt-1", {}, {}, []]]
        return "prompt-1"

    async def history(prompt_id):
        raise httpx.ReadTimeout("history read timed out")

    async def frozen_ws(job_id, client_id, prompt_id, backend, timings, *, watch=None):
        assert watch is not None
        watch.phase = "sampling"
        watch.progress_seen = True
        watch.last_progress_value = 1
        watch.last_progress_max = 8
        watch.last_progress_at = time.monotonic()
        await asyncio.sleep(10)

    monkeypatch.setattr(client, "submit", submit)
    monkeypatch.setattr(client, "history", history)
    monkeypatch.setattr(worker, "_ws_monitor", frozen_ws)
    job = _job(temp_db_for_api, "runtime-history-failure-stall")

    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "failed"
    assert saved["error_type"] == "ComfyStall"
    stall = saved["metrics"]["stall"]
    assert stall["phase"] == "sampling"
    assert "history request failed" in stall["history_error"]
    assert "History polling failed" in saved["error"]
    assert saved["metrics"]["stall_recovery"]["confirmed"] is True
    assert "comfy:interrupt-prompt:prompt-1" in calls


@pytest.mark.asyncio
async def test_websocket_terminal_executing_keeps_fetch_deadline(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import jobs

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    monkeypatch.setattr(
        worker,
        "_monitor",
        JobManager._monitor.__get__(worker, JobManager),
    )
    monkeypatch.setattr(jobs.config, "JOB_FETCH_TIMEOUT_S", 0.08)
    monkeypatch.setattr(jobs.config, "JOB_DECODE_TIMEOUT_S", 0)
    monkeypatch.setattr(jobs.config, "JOB_QUEUE_TIMEOUT_S", 5)
    monkeypatch.setattr(jobs.config, "JOB_INTERRUPT_TIMEOUT_S", 0.05)

    async def submit(workflow, client_id):
        calls.append("comfy:submit")
        client.queue_pending = []
        client.queue_running = []
        return "prompt-1"

    async def history(prompt_id):
        return {}

    messages = iter([
        json.dumps({
            "type": "execution_start",
            "data": {"prompt_id": "prompt-1"},
        }),
        json.dumps({
            "type": "progress",
            "data": {"prompt_id": "prompt-1", "value": 8, "max": 8},
        }),
        json.dumps({
            "type": "execution_success",
            "data": {"prompt_id": "prompt-1"},
        }),
        json.dumps({
            "type": "executing",
            "data": {"prompt_id": "prompt-1", "node": None},
        }),
    ])

    class Socket:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return False

        def __aiter__(self):
            return self

        async def __anext__(self):
            try:
                return next(messages)
            except StopIteration:
                raise StopAsyncIteration from None

    monkeypatch.setattr(jobs.websockets, "connect", lambda *args, **kwargs: Socket())
    monkeypatch.setattr(client, "submit", submit)
    monkeypatch.setattr(client, "history", history)
    job = _job(temp_db_for_api, "runtime-terminal-executing")

    await asyncio.wait_for(worker._run(job), timeout=2.0)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "failed"
    assert saved["error_type"] == "ComfyStall"
    stall = saved["metrics"]["stall"]
    assert stall["phase"] == "fetching_outputs"
    assert stall["timeout_s"] == pytest.approx(0.08)


@pytest.mark.asyncio
async def test_stall_watchdog_bounds_missing_result_after_execution_success(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import jobs

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    monkeypatch.setattr(
        worker,
        "_monitor",
        JobManager._monitor.__get__(worker, JobManager),
    )
    monkeypatch.setattr(jobs.config, "JOB_FETCH_TIMEOUT_S", 0.08)
    monkeypatch.setattr(jobs.config, "JOB_INTERRUPT_TIMEOUT_S", 0.05)

    async def submit(workflow, client_id):
        calls.append("comfy:submit")
        client.queue_pending = []
        client.queue_running = []
        return "prompt-1"

    async def history(prompt_id):
        return {}

    async def finished_ws(job_id, client_id, prompt_id, backend, timings, *, watch=None):
        assert watch is not None
        watch.mark_event(time.monotonic(), phase="fetching_outputs")
        await asyncio.sleep(10)

    monkeypatch.setattr(client, "submit", submit)
    monkeypatch.setattr(client, "history", history)
    monkeypatch.setattr(worker, "_ws_monitor", finished_ws)
    job = _job(temp_db_for_api, "runtime-missing-history-entry")

    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "failed"
    assert saved["error_type"] == "ComfyStall"
    stall = saved["metrics"]["stall"]
    assert stall["phase"] == "fetching_outputs"
    assert stall["timeout_s"] == pytest.approx(0.08)
    assert saved["metrics"]["stall_recovery"]["confirmed"] is True
    assert saved["metrics"]["stall_recovery"]["action"] == "already_stopped"


@pytest.mark.asyncio
async def test_external_or_remote_comfyui_never_sends_global_interrupt(
    temp_db_for_api,
    monkeypatch,
):
    from app import jobs

    monkeypatch.setattr(jobs.config, "JOB_INTERRUPT_TIMEOUT_S", 0.05)
    calls: list[str] = []
    client = FakeComfyClient(calls)
    client.queue_pending = []
    client.queue_running = [[1, "owned", {}, {}, []]]

    async def stuck_interrupt_prompt(prompt_id):
        calls.append(f"comfy:interrupt-prompt:{prompt_id}")

    async def stuck_global_interrupt():
        calls.append("comfy:interrupt")

    client.interrupt_prompt = stuck_interrupt_prompt
    client.interrupt = stuck_global_interrupt
    stack = FakeStackManager(owned=False)
    backend = FakeBackend(client, local=False)
    worker = JobManager(None, None)  # type: ignore[arg-type]
    worker.stack_manager = stack

    result = await worker._resolve_stuck_prompt(
        "job-remote",
        client,
        "owned",
        backend,
        timeout_s=0.05,
    )

    assert result["confirmed"] is False
    assert result["action"] == "external_unresolved"
    assert "comfy:interrupt" not in calls
    assert "did not restart" in result["reason"]
    assert ("restart", "comfy") not in stack.calls


@pytest.mark.asyncio
async def test_remote_unsupported_targeted_interrupt_keeps_new_running_prompt(
    temp_db_for_api,
    monkeypatch,
):
    from app import jobs
    from app.comfy import ComfyTargetedInterruptUnsupported

    monkeypatch.setattr(jobs.config, "JOB_INTERRUPT_TIMEOUT_S", 0.05)
    calls: list[str] = []
    client = FakeComfyClient(calls)
    client.queue_pending = []
    client.queue_running = [[1, "owned", {}, {}, []]]

    async def unsupported(prompt_id):
        calls.append(f"comfy:interrupt-prompt:{prompt_id}")
        client.queue_running = [[2, "other", {}, {}, []]]
        raise ComfyTargetedInterruptUnsupported("ComfyUI 0.3.57 or newer is required")

    async def stuck_global_interrupt():
        calls.append("comfy:interrupt")

    client.interrupt_prompt = unsupported
    client.interrupt = stuck_global_interrupt
    stack = FakeStackManager(owned=False)
    worker = JobManager(None, None)  # type: ignore[arg-type]
    worker.stack_manager = stack

    result = await worker._resolve_stuck_prompt(
        "job-remote-unsupported",
        client,
        "owned",
        FakeBackend(client, local=False),
        timeout_s=0.05,
    )

    assert result["confirmed"] is True
    assert result["action"] == "already_stopped"
    assert "comfy:interrupt" not in calls
    assert client.queue_running == [[2, "other", {}, {}, []]]
    assert ("restart", "comfy") not in stack.calls


@pytest.mark.asyncio
async def test_stuck_prompt_restart_preserves_unrelated_pending_prompt(
    temp_db_for_api,
    monkeypatch,
):
    from app import jobs

    monkeypatch.setattr(jobs.config, "JOB_INTERRUPT_TIMEOUT_S", 0.05)
    calls: list[str] = []
    client = FakeComfyClient(calls)
    client.queue_pending = [[2, "other", {}, {}, []]]
    client.queue_running = [[1, "owned", {}, {}, []]]

    async def stuck_interrupt_prompt(prompt_id):
        calls.append(f"comfy:interrupt-prompt:{prompt_id}")

    client.interrupt_prompt = stuck_interrupt_prompt
    stack = FakeStackManager(owned=True)
    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        "app.jobs.event",
        lambda name, **fields: events.append((name, fields)),
    )
    worker = JobManager(None, None)  # type: ignore[arg-type]
    worker.stack_manager = stack

    result = await worker._resolve_stuck_prompt(
        "job-pending",
        client,
        "owned",
        FakeBackend(client),
        timeout_s=0.05,
    )

    assert result["confirmed"] is False
    assert result["action"] == "blocked_by_pending_prompt"
    assert "pending" in result["reason"]
    assert "preserved" in result["reason"]
    assert ("restart", "comfy") not in stack.calls
    assert "comfy:interrupt" not in calls
    assert client.queue_pending == [[2, "other", {}, {}, []]]
    assert any(
        name == "job_stall_recovery_skipped" and fields.get("reason")
        for name, fields in events
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("queue_failure", [False, True])
async def test_restarted_comfyui_requires_verified_prompt_clearance(
    temp_db_for_api,
    monkeypatch,
    queue_failure,
):
    from app import jobs

    monkeypatch.setattr(jobs.config, "JOB_INTERRUPT_TIMEOUT_S", 0.05)
    calls: list[str] = []
    client = FakeComfyClient(calls)
    client.queue_pending = []
    client.queue_running = [[1, "owned", {}, {}, []]]

    async def stuck_interrupt_prompt(prompt_id):
        calls.append(f"comfy:interrupt-prompt:{prompt_id}")

    async def stuck_global_interrupt():
        calls.append("comfy:interrupt")

    client.interrupt_prompt = stuck_interrupt_prompt
    client.interrupt = stuck_global_interrupt
    original_queue = client.queue
    state = {"unavailable": False}

    async def queue(*, checked=False):
        if state["unavailable"]:
            raise RuntimeError("queue unavailable")
        return await original_queue(checked=checked)

    client.queue = queue
    stack = FakeStackManager(owned=True)
    if queue_failure:
        stack.on_restart = lambda: state.__setitem__("unavailable", True)
    worker = JobManager(None, None)  # type: ignore[arg-type]
    worker.stack_manager = stack

    result = await worker._resolve_stuck_prompt(
        "job-unconfirmed-restart",
        client,
        "owned",
        FakeBackend(client),
        timeout_s=0.05,
    )

    assert result["comfy_restarted"] is True
    assert result["confirmed"] is False
    assert result["action"] == "restart_comfyui"
    assert result["running_interrupted"] is False
    assert ("restart", "comfy") in stack.calls
    if queue_failure:
        assert result["verified"] is False
        assert "queue could not be read" in result["reason"]
    else:
        assert result["verified"] is True
        assert "still present" in result["reason"]
    message = JobManager._stall_message(
        {
            "phase": "sampling",
            "stalled_for_s": 10.0,
            "timeout_s": 5.0,
        },
        result,
    )
    assert "confirmed the stuck prompt was cleared" not in message
    assert "still present" in message or "queue could not be read" in message


@pytest.mark.asyncio
async def test_cancellation_recovery_remains_unconfirmed_after_restart(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import jobs
    from app.jobs import JobRuntimeState, RuntimeRecovery

    monkeypatch.setattr(jobs.config, "JOB_CANCEL_RECOVERY_TIMEOUT_S", 0.08)
    monkeypatch.setattr(jobs.config, "JOB_INTERRUPT_TIMEOUT_S", 0.05)
    job = temp_db_for_api.create_job({
        "id": "runtime-restart-unconfirmed",
        "profile": "sdxl_fast",
        "prompt": "test",
        "backend": "local",
        "status": "cancelled",
    })
    calls: list[str] = []
    client = FakeComfyClient(calls)
    client.queue_pending = []
    client.queue_running = [[1, "owned", {}, {}, []]]

    async def quick_unconfirmed(client_arg, prompt_id, *, timeout_s=3.0):
        return {
            "confirmed": False,
            "pending_removed": False,
            "running_interrupted": False,
            "verified": True,
            "reason": "Owned prompt interrupt was sent, but it was still in the queue.",
        }

    async def stuck_global_interrupt():
        calls.append("comfy:interrupt")

    client.interrupt = stuck_global_interrupt
    stack = FakeStackManager(owned=True)
    worker = JobManager(main.registry, main.backends, main.lora_registry)
    worker.stack_manager = stack
    worker._local_job_owner = job["id"]
    monkeypatch.setattr(worker, "_cancel_owned_prompt", quick_unconfirmed)
    runtime = JobRuntimeState(local_gpu_lease=True)
    recovery = RuntimeRecovery(
        job_id=job["id"],
        client=client,
        prompt_id="owned",
        runtime=runtime,
        backend=FakeBackend(client),
    )
    worker._runtime_recoveries[job["id"]] = recovery
    assert worker._start_runtime_recovery(job["id"]) is True
    task = worker._runtime_recovery_tasks[job["id"]]

    await asyncio.wait_for(task, timeout=2)

    saved = temp_db_for_api.get_job(job["id"])
    cancellation = saved["metrics"]["prompt_cancellation"]
    assert cancellation["confirmed"] is False
    assert cancellation["recovering"] is False
    assert cancellation["action"] == "restart_comfyui"
    assert "still present" in cancellation["reason"]
    assert recovery.exhausted is True
    assert worker._local_job_owner is None
    assert worker.runtime_recovery_live(job["id"]) is False
    assert worker.runtime_recovery_retry_eligible(job["id"]) is True


@pytest.mark.asyncio
async def test_comfyui_restart_circuit_breaker_pauses_auto_recovery(
    temp_db_for_api,
    monkeypatch,
):
    from app import jobs

    monkeypatch.setattr(jobs.config, "JOB_INTERRUPT_TIMEOUT_S", 0.05)
    monkeypatch.setattr(jobs.config, "JOB_AUTO_RESTART_LIMIT", 1)
    monkeypatch.setattr(jobs.config, "JOB_AUTO_RESTART_WINDOW_S", 600)
    client = FakeComfyClient([])
    client.queue_pending = []
    client.queue_running = [[1, "owned-1", {}, {}, []]]

    async def stuck_interrupt_prompt(prompt_id):
        client.calls.append(f"comfy:interrupt-prompt:{prompt_id}")

    async def stuck_global_interrupt():
        client.calls.append("comfy:interrupt")

    client.interrupt_prompt = stuck_interrupt_prompt
    client.interrupt = stuck_global_interrupt
    stack = FakeStackManager(owned=True)
    stack.on_restart = lambda: setattr(client, "queue_running", [])
    worker = JobManager(None, None)  # type: ignore[arg-type]
    worker.stack_manager = stack
    backend = FakeBackend(client)

    first = await worker._resolve_stuck_prompt(
        "job-restart-1",
        client,
        "owned-1",
        backend,
        timeout_s=0.05,
    )
    assert first["confirmed"] is True
    assert first["action"] == "restart_comfyui"
    assert stack.calls.count(("restart", "comfy")) == 1

    client.queue_running = [[2, "owned-2", {}, {}, []]]
    second = await worker._resolve_stuck_prompt(
        "job-restart-2",
        client,
        "owned-2",
        backend,
        timeout_s=0.05,
    )
    assert second["confirmed"] is False
    assert second["action"] == "auto_recovery_paused"
    assert "paused" in second["reason"]
    assert stack.calls.count(("restart", "comfy")) == 1


@pytest.mark.asyncio
async def test_cancellation_recovery_is_bounded_and_escalates(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import jobs
    from app.jobs import JobRuntimeState, RuntimeRecovery

    monkeypatch.setattr(jobs.config, "JOB_CANCEL_RECOVERY_TIMEOUT_S", 0.12)
    monkeypatch.setattr(jobs.config, "JOB_INTERRUPT_TIMEOUT_S", 0.05)
    job = temp_db_for_api.create_job({
        "id": "runtime-bounded-recovery",
        "profile": "sdxl_fast",
        "prompt": "test",
        "backend": "local",
        "status": "cancelled",
    })
    calls: list[str] = []
    client = FakeComfyClient(calls)
    client.queue_pending = []
    client.queue_running = [[1, "owned", {}, {}, []]]

    async def quick_unconfirmed(client_arg, prompt_id, *, timeout_s=3.0):
        return {
            "confirmed": False,
            "pending_removed": False,
            "running_interrupted": False,
            "verified": True,
            "reason": "Owned prompt interrupt was sent, but it was still in the queue.",
        }

    worker = JobManager(main.registry, main.backends, main.lora_registry)
    stack = FakeStackManager(owned=True)
    stack.on_restart = lambda: setattr(client, "queue_running", [])
    worker.stack_manager = stack
    worker._local_job_owner = job["id"]
    monkeypatch.setattr(worker, "_cancel_owned_prompt", quick_unconfirmed)
    runtime = JobRuntimeState(local_gpu_lease=True)
    worker._runtime_recoveries[job["id"]] = RuntimeRecovery(
        job_id=job["id"],
        client=client,
        prompt_id="owned",
        runtime=runtime,
        backend=FakeBackend(client),
    )
    assert worker._start_runtime_recovery(job["id"]) is True
    task = worker._runtime_recovery_tasks[job["id"]]

    await asyncio.wait_for(task, timeout=2)

    saved = temp_db_for_api.get_job(job["id"])
    cancellation = saved["metrics"]["prompt_cancellation"]
    assert cancellation["confirmed"] is True
    assert cancellation["global_interrupted"] is False
    assert cancellation["comfy_restarted"] is True
    assert cancellation["action"] == "restart_comfyui"
    assert cancellation["recovering"] is False
    assert "comfy:interrupt" not in calls
    assert worker._local_job_owner is None
    assert job["id"] not in worker._runtime_recoveries
    assert worker.runtime_recovery_live(job["id"]) is False


@pytest.mark.asyncio
async def test_cancellation_recovery_exhaustion_is_recorded_and_releases_lease(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import jobs
    from app.jobs import JobRuntimeState, RuntimeRecovery

    monkeypatch.setattr(jobs.config, "JOB_CANCEL_RECOVERY_TIMEOUT_S", 0.08)
    monkeypatch.setattr(jobs.config, "JOB_INTERRUPT_TIMEOUT_S", 0.05)
    job = temp_db_for_api.create_job({
        "id": "runtime-exhausted-recovery",
        "profile": "sdxl_fast",
        "prompt": "test",
        "backend": "local",
        "status": "cancelled",
    })
    calls: list[str] = []
    client = FakeComfyClient(calls)
    client.queue_pending = []
    client.queue_running = [[1, "owned", {}, {}, []]]

    async def stuck_interrupt_prompt(prompt_id):
        calls.append(f"comfy:interrupt-prompt:{prompt_id}")

    async def stuck_global_interrupt():
        calls.append("comfy:interrupt")

    client.interrupt_prompt = stuck_interrupt_prompt
    client.interrupt = stuck_global_interrupt

    async def quick_unconfirmed(client_arg, prompt_id, *, timeout_s=3.0):
        return {
            "confirmed": False,
            "pending_removed": False,
            "running_interrupted": False,
            "verified": True,
            "reason": "Still running.",
        }

    stack = FakeStackManager(owned=False)
    worker = JobManager(main.registry, main.backends, main.lora_registry)
    worker.stack_manager = stack
    worker._local_job_owner = job["id"]
    monkeypatch.setattr(worker, "_cancel_owned_prompt", quick_unconfirmed)
    runtime = JobRuntimeState(local_gpu_lease=True)
    recovery = RuntimeRecovery(
        job_id=job["id"],
        client=client,
        prompt_id="owned",
        runtime=runtime,
        backend=FakeBackend(client),
    )
    worker._runtime_recoveries[job["id"]] = recovery
    assert worker._start_runtime_recovery(job["id"]) is True
    task = worker._runtime_recovery_tasks[job["id"]]

    await asyncio.wait_for(task, timeout=2)
    await asyncio.sleep(0)

    saved = temp_db_for_api.get_job(job["id"])
    cancellation = saved["metrics"]["prompt_cancellation"]
    assert cancellation["confirmed"] is False
    assert cancellation["recovering"] is False
    assert cancellation["action"] == "external_unresolved"
    assert "did not restart" in cancellation["reason"]
    assert recovery.exhausted is True
    assert worker._local_job_owner is None
    assert ("restart", "comfy") not in stack.calls
    assert worker.runtime_recovery_live(job["id"]) is False
    assert worker.runtime_recovery_retry_eligible(job["id"]) is True


@pytest.mark.asyncio
async def test_runtime_recovery_events_are_throttled(temp_db_for_api, monkeypatch):
    from app import jobs
    from app.jobs import RuntimeRecovery

    job = _job(temp_db_for_api, "runtime-throttled-recovery")
    worker = JobManager(None, None)  # type: ignore[arg-type]
    worker._runtime_recoveries[job["id"]] = RuntimeRecovery(
        job_id=job["id"],
        client=object(),
        prompt_id="owned",
        runtime=jobs.JobRuntimeState(),
    )
    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        "app.jobs.event",
        lambda name, **fields: events.append((name, fields)),
    )
    worker._record_runtime_recovery(
        job["id"],
        {
            "confirmed": False,
            "recovering": True,
            "attempts": 2,
            "reason": "Still stuck.",
        },
    )
    worker._record_runtime_recovery(
        job["id"],
        {
            "confirmed": False,
            "recovering": True,
            "attempts": 3,
            "reason": "Still stuck.",
        },
    )
    worker._record_runtime_recovery(
        job["id"],
        {
            "confirmed": False,
            "recovering": True,
            "attempts": 10,
            "reason": "Still stuck.",
        },
    )
    worker._record_runtime_recovery(
        job["id"],
        {
            "confirmed": True,
            "recovering": False,
            "attempts": 11,
            "reason": "Confirmed.",
        },
    )

    recovery_events = [
        fields for name, fields in events if name == "job_runtime_recovery"
    ]
    assert len(recovery_events) == 3
    assert [item["attempts"] for item in recovery_events] == [2, 10, 11]


def _palette_plan(**overrides):
    plan = {
        "include": ["#F4F6F8", "#C9D1D9", "#A7C4D9", "#5B7083", "#2E3440"],
        "avoid": ["#E8772E", "#D7263D"],
        "strength": 35,
    }
    plan.update(overrides)
    return plan


def _job_with_palette_grade(
    temp_db,
    job_id,
    *,
    profile: str = "sdxl_fast",
    plan=None,
    extra_params=None,
):
    params = dict(extra_params or {})
    params["palette_grade"] = plan or _palette_plan()
    return temp_db.create_job({
        "id": job_id,
        "profile": profile,
        "prompt": "test",
        "backend": "local",
        "mode": "local",
        "status": "running",
        "policy_rating": "public",
        "policy_origin": "core",
        "params": params,
        "started_at": temp_db.now_iso(),
    })


@pytest.mark.asyncio
async def test_graded_outputs_replace_originals_and_keep_them(
    temp_db_for_api,
    monkeypatch,
):
    from PIL import Image

    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job_with_palette_grade(temp_db_for_api, "graded-keep")
    output_dir = temp_db_for_api.config.OUTPUT_DIR / job["id"]
    output_dir.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (4, 4), (200, 60, 20)).save(output_dir / "image.png")
    relative = f"{job['id']}/image.png"

    async def save_outputs(*args, **kwargs):
        return [relative]

    monkeypatch.setattr(worker, "_save_outputs", save_outputs)
    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "succeeded"
    assert saved["outputs"][0].endswith("_graded.png")
    assert (output_dir / "image.png").is_file()
    snap = __import__("app.jobs", fromlist=["snapshot"]).snapshot(saved)
    assert snap["original_outputs"][0]["path"] == relative
    assert saved["metrics"]["palette_grade"]["originals"] == [relative]
    assert saved["metrics"]["palette_grade"]["strength"] == 35


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("names", "expected_tail"),
    [
        (
            ("image.png", "image_graded.png"),
            ("image_graded_2.png", "image_graded_graded.png"),
        ),
        (("image.png", "image.jpg"), ("image_graded.png", "image_graded_2.png")),
    ],
)
async def test_graded_siblings_avoid_originals_and_each_other(
    temp_db_for_api, monkeypatch, names, expected_tail,
):
    from PIL import Image

    import app.main as main
    from app import config

    calls: list[str] = []
    worker = _manager(
        monkeypatch,
        main,
        FakeBackend(FakeComfyClient(calls)),
        FakeAssistantProvider(calls),
    )
    job = _job_with_palette_grade(
        temp_db_for_api,
        "graded-collision",
        plan=_palette_plan(strength=0),
    )
    output_dir = config.OUTPUT_DIR / job["id"]
    output_dir.mkdir(parents=True, exist_ok=True)
    originals = []
    original_bytes = {}
    for name, color in zip(names, [(220, 40, 40), (40, 80, 220)], strict=True):
        path = output_dir / name
        Image.new("RGB", (8, 8), color).save(path)
        original_bytes[name] = path.read_bytes()
        originals.append(f"{job['id']}/{name}")

    async def save_outputs(*args, **kwargs):
        return originals

    monkeypatch.setattr(worker, "_save_outputs", save_outputs)
    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "succeeded"
    assert saved["outputs"] == [f"{job['id']}/{name}" for name in expected_tail]
    assert len(set(saved["outputs"])) == 2
    assert not set(saved["outputs"]) & set(originals)
    for name, expected in zip(names, expected_tail, strict=True):
        assert (output_dir / name).read_bytes() == original_bytes[name]
        assert (output_dir / expected).is_file()
    expected_pixels = [
        Image.open(output_dir / name).convert("RGB").getpixel((0, 0))
        for name in names
    ]
    actual_pixels = [
        Image.open(config.OUTPUT_DIR / rel).convert("RGB").getpixel((0, 0))
        for rel in saved["outputs"]
    ]
    for actual, expected in zip(actual_pixels, expected_pixels, strict=True):
        assert all(abs(a - b) <= 2 for a, b in zip(actual, expected, strict=True))
    assert saved["metrics"]["palette_grade"]["originals"] == originals


@pytest.mark.asyncio
async def test_graded_sibling_skips_an_existing_file(
    temp_db_for_api, monkeypatch,
):
    from PIL import Image

    import app.main as main
    from app import config

    calls: list[str] = []
    worker = _manager(
        monkeypatch,
        main,
        FakeBackend(FakeComfyClient(calls)),
        FakeAssistantProvider(calls),
    )
    job = _job_with_palette_grade(temp_db_for_api, "grade-existing")
    output_dir = config.OUTPUT_DIR / job["id"]
    output_dir.mkdir(parents=True, exist_ok=True)
    original = output_dir / "image.png"
    Image.new("RGB", (8, 8), (200, 60, 20)).save(original)
    existing = output_dir / "image_graded.png"
    existing.write_bytes(b"existing")
    originals = [f"{job['id']}/image.png"]

    async def save_outputs(*args, **kwargs):
        return originals

    monkeypatch.setattr(worker, "_save_outputs", save_outputs)
    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "succeeded"
    assert saved["outputs"] == [f"{job['id']}/image_graded_2.png"]
    assert existing.read_bytes() == b"existing"
    assert original.is_file()


@pytest.mark.asyncio
async def test_grade_failure_preserves_colliding_original_and_removes_partials(
    temp_db_for_api, monkeypatch,
):
    import app.main as main
    from app import color_palette, config

    calls: list[str] = []
    worker = _manager(
        monkeypatch,
        main,
        FakeBackend(FakeComfyClient(calls)),
        FakeAssistantProvider(calls),
    )
    job = _job_with_palette_grade(temp_db_for_api, "grade-collision-fail")
    output_dir = config.OUTPUT_DIR / job["id"]
    output_dir.mkdir(parents=True, exist_ok=True)
    first = output_dir / "image.png"
    second = output_dir / "image_graded.png"
    first.write_bytes(b"first-original")
    second.write_bytes(b"second-original")
    originals = [f"{job['id']}/image.png", f"{job['id']}/image_graded.png"]

    async def save_outputs(*args, **kwargs):
        return originals

    graded: list[str] = []

    def failing_grade(src, dst, palette):
        graded.append(str(dst))
        if len(graded) == 2:
            Path(dst).write_bytes(b"partial")
            raise color_palette.PaletteError("second output failed")
        Path(dst).write_bytes(b"graded")

    monkeypatch.setattr(worker, "_save_outputs", save_outputs)
    monkeypatch.setattr(color_palette, "grade_image", failing_grade)
    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "succeeded"
    assert saved["outputs"] == originals
    assert first.read_bytes() == b"first-original"
    assert second.read_bytes() == b"second-original"
    assert sorted(path.name for path in output_dir.iterdir()) == [
        "image.png", "image_graded.png",
    ]
    assert "second output failed" in saved["metrics"]["palette_grade"]["error"]


@pytest.mark.asyncio
async def test_area_edit_jobs_are_not_graded(temp_db_for_api, monkeypatch):
    import app.main as main

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job_with_palette_grade(
        temp_db_for_api,
        "area-no-grade",
        extra_params={"region_edit": {"inner": [0, 0, 10, 10]}},
    )
    relative = f"{job['id']}/image.png"
    output_dir = temp_db_for_api.config.OUTPUT_DIR / job["id"]
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "image.png").write_bytes(b"png")

    async def save_outputs(*args, **kwargs):
        return [relative]

    monkeypatch.setattr(worker, "_save_outputs", save_outputs)
    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "succeeded"
    assert saved["outputs"] == [relative]
    assert "palette_grade" not in saved["metrics"]


@pytest.mark.asyncio
async def test_video_grade_failure_keeps_job_succeeded(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import color_palette

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job_with_palette_grade(
        temp_db_for_api,
        "video-grade-fail",
        profile="wan_t2v",
    )
    relative = f"{job['id']}/clip.mp4"
    output_dir = temp_db_for_api.config.OUTPUT_DIR / job["id"]
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "clip.mp4").write_bytes(b"mp4")

    async def save_outputs(*args, **kwargs):
        return [relative]

    async def fail_video(*args, **kwargs):
        raise color_palette.PaletteError("ffmpeg failed")

    monkeypatch.setattr(worker, "_save_outputs", save_outputs)
    monkeypatch.setattr(color_palette, "grade_video", fail_video)
    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "succeeded"
    assert saved["outputs"] == [relative]
    snap = __import__("app.jobs", fromlist=["snapshot"]).snapshot(saved)
    assert snap["palette_grade_error"].startswith("ffmpeg failed")


@pytest.mark.asyncio
async def test_cancel_during_grade_removes_graded_files(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import color_palette

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job_with_palette_grade(temp_db_for_api, "cancel-grade")
    output_dir = temp_db_for_api.config.OUTPUT_DIR / job["id"]
    output_dir.mkdir(parents=True, exist_ok=True)
    for name in ("one.png", "two.png"):
        (output_dir / name).write_bytes(b"png")
    originals = [f"{job['id']}/one.png", f"{job['id']}/two.png"]

    async def save_outputs(*args, **kwargs):
        return originals

    graded = {"count": 0}

    def grade(src, dst, palette):
        graded["count"] += 1
        Path(dst).write_bytes(b"graded")
        temp_db_for_api.update_job(job["id"], status="cancelled")

    monkeypatch.setattr(worker, "_save_outputs", save_outputs)
    monkeypatch.setattr(color_palette, "grade_image", grade)
    await worker._run(job)

    assert graded["count"] == 1
    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "cancelled"
    assert list(output_dir.glob("*_graded.png")) == []


@pytest.mark.asyncio
async def test_second_output_grade_failure_keeps_all_originals(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import color_palette

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    worker = _manager(monkeypatch, main, FakeBackend(client), provider)
    job = _job_with_palette_grade(temp_db_for_api, "second-grade-fail")
    output_dir = temp_db_for_api.config.OUTPUT_DIR / job["id"]
    output_dir.mkdir(parents=True, exist_ok=True)
    originals = []
    for name in ("first.png", "second.png"):
        (output_dir / name).write_bytes(b"png")
        originals.append(f"{job['id']}/{name}")

    async def save_outputs(*args, **kwargs):
        return originals

    graded = {"count": 0}

    def failing_grade(src, dst, palette):
        graded["count"] += 1
        if graded["count"] == 2:
            Path(dst).write_bytes(b"partial")
            raise color_palette.PaletteError("second output failed")
        Path(dst).write_bytes(b"graded")

    monkeypatch.setattr(worker, "_save_outputs", save_outputs)
    monkeypatch.setattr(color_palette, "grade_image", failing_grade)
    await worker._run(job)

    saved = temp_db_for_api.get_job(job["id"])
    assert saved["status"] == "succeeded"
    assert saved["outputs"] == originals
    assert list(output_dir.glob("*_graded.png")) == []
    assert saved["metrics"]["palette_grade"]["error"].startswith("second output failed")
    for name in ("first.png", "second.png"):
        assert (output_dir / name).is_file()


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["skipped", "success", "failure"])
async def test_paid_settle_elapsed_with_and_without_grade(
    temp_db_for_api,
    monkeypatch,
    case,
):
    import app.jobs as jobs
    import app.main as main
    from app import color_palette, paid

    calls: list[str] = []
    provider = FakeAssistantProvider(calls)
    client = FakeComfyClient(calls)
    backend = FakeBackend(client, local=False)
    backend.tier = "paid"
    backend.hourly_usd = 3.6
    worker = _manager(monkeypatch, main, backend, provider)
    job_id = f"paid-grade-{case}"
    if case == "skipped":
        job = _job(temp_db_for_api, job_id)
    else:
        job = _job_with_palette_grade(
            temp_db_for_api,
            job_id,
            plan=None if case == "success" else _palette_plan(),
        )
    clock = {"now": 100.0}
    monkeypatch.setattr(
        jobs,
        "time",
        SimpleNamespace(monotonic=lambda: clock["now"]),
    )

    async def prepare(*args, **kwargs):
        clock["now"] += 1.0

    async def save_outputs(*args, **kwargs):
        clock["now"] += 4.0
        return [f"{job_id}/out.png"]

    def grade_image(src, dst, palette):
        clock["now"] += 2.0
        if case == "failure":
            raise color_palette.PaletteError("grade failed")
        Path(dst).write_bytes(b"graded")

    settled: list[dict] = []

    def spy_settle(job_id_arg, **kwargs):
        settled.append({"job_id": job_id_arg, **kwargs})

    monkeypatch.setattr(worker, "_prepare_runtime", prepare)
    monkeypatch.setattr(worker, "_save_outputs", save_outputs)
    monkeypatch.setattr(color_palette, "grade_image", grade_image)
    monkeypatch.setattr(paid, "settle", spy_settle)
    await worker._run(job)

    saved = temp_db_for_api.get_job(job_id)
    assert saved["status"] == "succeeded"
    assert len(settled) == 1
    assert settled[0]["elapsed_ms"] == 5000
    if case == "skipped":
        assert "palette_grade" not in saved["metrics"]
    else:
        assert saved["metrics"]["palette_grade"]["ms"] == 2000


def test_trash_restore_and_delete_cover_graded_and_original(temp_db_for_api):
    from fastapi.testclient import TestClient

    import app.main as main
    from app import config, db

    job_id = "g" * 32
    output_dir = config.OUTPUT_DIR / job_id
    output_dir.mkdir(parents=True)
    original = output_dir / "image.png"
    graded = output_dir / "image_graded.png"
    original.write_bytes(b"original")
    graded.write_bytes(b"graded")
    db.create_job({
        "id": job_id,
        "profile": "sdxl_fast",
        "prompt": "x",
        "status": "succeeded",
        "mode": "local",
        "created_at": db.now_iso(),
    })
    db.update_job(
        job_id,
        outputs=[f"{job_id}/image_graded.png"],
        metrics={"palette_grade": {"originals": [f"{job_id}/image.png"]}},
    )
    with TestClient(main.app) as client:
        trashed = client.post(f"/api/gallery/{job_id}/trash?mode=local")
        assert trashed.status_code == 200
        assert trashed.json()["item"]["original_outputs"][0]["path"] == f"{job_id}/image.png"
        restored = client.post(f"/api/gallery/{job_id}/restore?mode=local")
        assert restored.status_code == 200
        assert original.is_file() and graded.is_file()

        kept = client.delete(f"/api/jobs/{job_id}?keep_files=true")
        assert kept.status_code == 200
        assert original.is_file() and graded.is_file()
        assert db.get_job(job_id) is None

        # Re-create the job for the permanent delete branch.
        db.create_job({
            "id": job_id,
            "profile": "sdxl_fast",
            "prompt": "x",
            "status": "succeeded",
            "mode": "local",
            "outputs": [f"{job_id}/image_graded.png"],
            "metrics": {"palette_grade": {"originals": [f"{job_id}/image.png"]}},
            "created_at": db.now_iso(),
        })
        deleted = client.delete(f"/api/jobs/{job_id}")
        assert deleted.status_code == 200
        assert not original.exists() and not graded.exists()


def test_retry_keeps_palette_grade_params(temp_db_for_api, monkeypatch):
    from fastapi.testclient import TestClient

    import app.main as main
    from app import db

    monkeypatch.setattr(main.manager, "wake", lambda: None)
    with TestClient(main.app) as client:
        job_id = "r" * 32
        plan = _palette_plan()
        db.create_job({
            "id": job_id,
            "profile": "sdxl_fast",
            "prompt": "a harbour",
            "status": "succeeded",
            "backend": "local",
            "mode": "local",
            "params": {"seed": 7, "palette_grade": plan},
            "created_at": db.now_iso(),
        })
        retried = client.post(f"/api/jobs/{job_id}/retry")
        assert retried.status_code == 200, retried.text
        stored = db.get_job(retried.json()["id"])
        assert stored["params"]["palette_grade"] == plan


def test_create_job_drops_palette_grade_param(temp_db_for_api, monkeypatch):
    from fastapi.testclient import TestClient

    import app.main as main
    from app import db

    monkeypatch.setattr(main.manager, "wake", lambda: None)
    original_get = main.registry.get
    monkeypatch.setattr(
        main.registry, "get",
        lambda profile_id, check_models=True: original_get(profile_id, check_models=False),
    )
    with TestClient(main.app) as client:
        response = client.post("/api/jobs", json={
            "profile": "sdxl_fast",
            "prompt": "a harbour",
            "params": {"seed": 3, "palette_grade": _palette_plan()},
        })
        assert response.status_code == 200, response.text
        stored = db.get_job(response.json()["id"])
        assert "palette_grade" not in stored["params"]
        assert stored["params"]["seed"] == 3
