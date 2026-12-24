from __future__ import annotations

import asyncio
import hashlib
import json
import os
import signal
import tarfile
import threading
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from app.llm_runtime import (
    MACOS_QWEN_LLM_SPEC,
    ArtifactPin,
    LlmRuntimeCancelled,
    LlmRuntimeManager,
    LlmRuntimeOwnershipError,
    LlmRuntimeProvisionError,
    LlmRuntimeStartupError,
    LlmStatus,
)

FIXTURE = Path(__file__).parent / "fixtures" / "llm_runtime_contract.json"


class FakeTransfer:
    def __init__(
        self,
        payloads: dict[str, bytes],
        *,
        fail: set[str] | None = None,
    ) -> None:
        self.payloads = payloads
        self.fail = fail or set()
        self.calls: list[str] = []

    async def fetch(self, artifact: ArtifactPin, destination: Path, operation):
        self.calls.append(artifact.id)
        if artifact.id in self.fail:
            raise OSError(f"{artifact.id} transfer failed")
        destination.write_bytes(self.payloads[artifact.id])
        if operation.cancel_requested:
            raise asyncio.CancelledError


class FakeIdentity:
    def __init__(self) -> None:
        self.values: dict[int, dict | None] = {}

    def __call__(self, pid: int):
        return self.values.get(pid)


def server_archive() -> bytes:
    import io

    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as archive:
        executable = b"#!/bin/sh\nexit 0\n"
        info = tarfile.TarInfo("llama-b13368/llama-server")
        info.size = len(executable)
        info.mode = 0o755
        archive.addfile(info, io.BytesIO(executable))
    return output.getvalue()


def linked_server_archive(*extra: tuple[str, bytes, str]) -> bytes:
    """Shaped like the pinned macOS release: one root, versioned library links."""
    import io

    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as archive:

        def add(name, kind, target="", data=b""):
            info = tarfile.TarInfo(name)
            info.type = kind
            info.linkname = target
            info.size = len(data)
            info.mode = 0o755
            archive.addfile(info, io.BytesIO(data))

        add("llama-b13368", tarfile.DIRTYPE)
        add("llama-b13368/libllama.dylib", tarfile.SYMTYPE, "libllama.0.dylib")
        add("llama-b13368/libllama.0.dylib", tarfile.SYMTYPE, "libllama.0.0.1.dylib")
        add("llama-b13368/libllama.0.0.1.dylib", tarfile.REGTYPE, data=b"library")
        if not any(name == "llama-b13368/llama-server" for name, _, _ in extra):
            add("llama-b13368/llama-server", tarfile.REGTYPE, data=b"#!/bin/sh\n")
        for name, kind, target in extra:
            add(name, kind, target)
    return output.getvalue()


def model_bytes() -> bytes:
    return b"synthetic-gguf"


def unsafe_server_archive() -> bytes:
    import io

    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as archive:
        executable = b"unsafe"
        info = tarfile.TarInfo("../../llama-server")
        info.size = len(executable)
        info.mode = 0o755
        archive.addfile(info, io.BytesIO(executable))
    return output.getvalue()


def fixture_spec(tmp_path: Path, payloads: dict[str, bytes]):
    server = payloads["server"]
    model = payloads["model"]
    return MACOS_QWEN_LLM_SPEC.with_artifacts(
        server=MACOS_QWEN_LLM_SPEC.server.replace(
            sha256=hashlib.sha256(server).hexdigest(),
            size_bytes=len(server),
        ),
        model=MACOS_QWEN_LLM_SPEC.model.replace(
            sha256=hashlib.sha256(model).hexdigest(),
            size_bytes=len(model),
        ),
    )


def manager_for(tmp_path, monkeypatch, **kwargs):
    identity = kwargs.pop("identity", FakeIdentity())
    state_dir = kwargs.pop("state_dir", tmp_path / "state")
    manager = LlmRuntimeManager(
        data_dir=tmp_path / "data",
        state_dir=state_dir,
        identity_probe=identity,
        **kwargs,
    )
    monkeypatch.setattr(
        manager,
        "_host_platform_probe",
        lambda: {
            "system": "darwin",
            "machine": "arm64",
            "macos_version": (14, 0, 0),
        },
    )
    async def listener_owned(_pid):
        return True

    monkeypatch.setattr(manager, "_managed_listener_owned", listener_owned)
    return manager


def set_probe(monkeypatch, manager, payload):
    async def probe(path):
        if isinstance(payload, Exception):
            raise payload
        return payload

    monkeypatch.setattr(manager, "_http_json", probe)


@pytest.mark.asyncio
async def test_cached_integrity_bounds_repeated_plan_status_hashes(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()
    digest_calls = []
    original = manager._stable_file_digest

    def counted(path):
        digest_calls.append(path)
        return original(path)

    monkeypatch.setattr(manager, "_stable_file_digest", counted)

    await asyncio.gather(*(
        manager.status(integrity_mode="cached")
        for _ in range(3)
    ))
    assert len(digest_calls) == 2

    await manager.plan(integrity_mode="cached")
    await manager.status(integrity_mode="cached")
    assert len(digest_calls) == 2

    await manager.status()
    assert len(digest_calls) == 4


@pytest.mark.asyncio
async def test_cached_integrity_cold_manager_rechecks_without_stale_proof(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    spec = fixture_spec(tmp_path, payloads)
    first = manager_for(
        tmp_path,
        monkeypatch,
        spec=spec,
        transfer=FakeTransfer(payloads),
    )
    set_probe(monkeypatch, first, ConnectionError("offline"))
    await first.provision()
    await first._verify_installed(integrity_mode="cached")

    second = manager_for(
        tmp_path,
        monkeypatch,
        spec=spec,
        transfer=FakeTransfer(payloads),
    )
    set_probe(monkeypatch, second, ConnectionError("offline"))
    digest_calls = 0
    original = second._stable_file_digest

    def counted(path):
        nonlocal digest_calls
        digest_calls += 1
        return original(path)

    monkeypatch.setattr(second, "_stable_file_digest", counted)
    status = await second.status(integrity_mode="cached")

    assert status.state == "unavailable"
    assert digest_calls == 2


@pytest.mark.asyncio
async def test_cached_integrity_rejects_swap_during_digest(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
    )
    await manager.provision()
    original = manager._stable_file_digest
    swapped = False

    def swap_model_after_digest(path):
        nonlocal swapped
        result = original(path)
        if path == manager.model_path and not swapped:
            swapped = True
            replacement = path.with_name(".replacement")
            replacement.write_bytes(b"x" * path.stat().st_size)
            replacement.replace(path)
        return result

    monkeypatch.setattr(
        manager,
        "_stable_file_digest",
        swap_model_after_digest,
    )
    verified, _detail = await manager._verify_installed(
        integrity_mode="cached",
    )

    assert verified is False
    assert manager._integrity_proof is None


@pytest.mark.asyncio
async def test_fresh_integrity_rejects_manifest_swap_after_installed_preflight(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
    )
    await manager.provision()
    original = manager._installed_runtime
    swapped = False

    def installed_then_swap():
        nonlocal swapped
        result = original()
        if result and not swapped:
            swapped = True
            replacement = manager.manifest_path.with_name(
                ".unsupported-manifest",
            )
            payload = json.loads(manager.manifest_path.read_text())
            payload["schema"] = 999
            replacement.write_text(json.dumps(payload), encoding="utf-8")
            replacement.replace(manager.manifest_path)
        return result

    monkeypatch.setattr(manager, "_installed_runtime", installed_then_swap)
    verified, detail = await manager._verify_installed("fresh")

    assert verified is False
    assert "manifest" in detail.lower()
    assert manager._integrity_proof is None


@pytest.mark.asyncio
async def test_cancelled_integrity_waiter_does_not_release_shared_worker(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
    )
    await manager.provision()
    release = threading.Event()
    entered = threading.Event()
    original = manager._fresh_integrity_verification
    calls = 0

    def blocked():
        nonlocal calls
        calls += 1
        entered.set()
        release.wait(2)
        return original()

    monkeypatch.setattr(manager, "_fresh_integrity_verification", blocked)
    first = asyncio.create_task(manager._verify_installed("fresh"))
    await asyncio.to_thread(entered.wait, 1)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first

    second = asyncio.create_task(manager._verify_installed("fresh"))
    await asyncio.sleep(0)
    assert calls == 1
    release.set()
    assert (await second)[0] is True
    assert manager._integrity_proof is not None
    assert calls == 1


@pytest.mark.asyncio
async def test_cached_integrity_invalidates_file_and_manifest_changes(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()
    assert (await manager._verify_installed("cached"))[0] is True

    manager.model_path.write_bytes(b"x" * manager.model_path.stat().st_size)
    assert (await manager._verify_installed("cached"))[0] is False
    assert manager._integrity_proof is None

    manager.model_path.write_bytes(model_bytes())
    assert (await manager._verify_installed("fresh"))[0] is True
    manifest = json.loads(manager.manifest_path.read_text())
    manifest["files"]["model_sha256"] = "0" * 64
    manager.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    assert (await manager._verify_installed("cached"))[0] is False
    assert manager._integrity_proof is None


@pytest.mark.asyncio
async def test_cached_integrity_rejects_fifo_without_blocking(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch)
    fifo = tmp_path / "model-fifo"
    os.mkfifo(fifo)

    result = await asyncio.wait_for(
        asyncio.to_thread(manager._stable_file_digest, fifo),
        timeout=1,
    )
    assert result is None


@pytest.mark.asyncio
async def test_cached_proof_rejects_artifact_replaced_with_fifo(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
    )
    await manager.provision()
    assert (await manager._verify_installed("cached"))[0] is True
    manager.model_path.unlink()
    os.mkfifo(manager.model_path)

    verified = await asyncio.wait_for(
        manager._verify_installed("cached"),
        timeout=1,
    )
    assert verified[0] is False
    assert manager._integrity_proof is None


@pytest.mark.asyncio
async def test_cached_integrity_still_rechecks_endpoint_and_ownership(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()
    set_probe(monkeypatch, manager, {"data": [{"id": "qwen3"}]})
    owned = 42

    async def owned_pid():
        return owned

    monkeypatch.setattr(manager, "_owned_pid_async", owned_pid)
    digest_calls = 0
    original = manager._stable_file_digest

    def counted(path):
        nonlocal digest_calls
        digest_calls += 1
        return original(path)

    monkeypatch.setattr(manager, "_stable_file_digest", counted)
    ready = await manager.status(integrity_mode="cached")
    assert ready.state == "ready"
    assert digest_calls == 2

    set_probe(monkeypatch, manager, ConnectionError("offline"))
    unavailable = await manager.status(integrity_mode="cached")
    assert unavailable.state == "unavailable"
    assert digest_calls == 2

    set_probe(monkeypatch, manager, {"data": [{"id": "qwen3"}]})
    owned = None
    blocked = await manager.status(integrity_mode="cached")
    assert blocked.state == "blocked"
    assert any(reason.code == "llm_endpoint_not_owned" for reason in blocked.reasons)
    assert digest_calls == 2


@pytest.mark.asyncio
async def test_status_rechecks_owner_after_interleaved_fresh_digest(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()
    set_probe(monkeypatch, manager, {"data": [{"id": "qwen3"}]})
    owned = 42

    async def owned_pid():
        return owned

    monkeypatch.setattr(manager, "_owned_pid_async", owned_pid)
    original = manager._stable_file_digest

    def lose_owner_during_hash(path):
        nonlocal owned
        result = original(path)
        if path == manager.model_path:
            owned = None
        return result

    monkeypatch.setattr(
        manager,
        "_stable_file_digest",
        lose_owner_during_hash,
    )
    status = await manager.status(integrity_mode="fresh")

    assert status.state == "blocked"
    assert status.completion_ready is False
    assert any(
        reason.code == "llm_endpoint_not_owned"
        for reason in status.reasons
    )


@pytest.mark.asyncio
async def test_managed_readiness_binds_listener_to_exact_owned_process(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity = FakeIdentity()
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
        identity=identity,
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()
    launch = manager._managed_launch()
    assert launch.command is not None
    pid = 7711
    process_identity = {
        "pid": pid,
        "argv": list(launch.command),
        "executable": str(manager.server_executable),
        "start_id": "owned-7711",
        "working_dir": str(launch.working_dir.resolve()),
    }
    manager._write_process_state(pid, process_identity)
    identity.values[pid] = process_identity
    set_probe(monkeypatch, manager, {"data": [{"id": "qwen3"}]})

    async def foreign_listener(_pid):
        return False

    monkeypatch.setattr(
        manager,
        "_managed_listener_owned",
        foreign_listener,
    )
    plan = await manager.plan(integrity_mode="fresh")
    status = await manager.status(integrity_mode="fresh")
    spawned = []
    monkeypatch.setattr(
        manager,
        "_process_factory",
        lambda *args, **kwargs: spawned.append((args, kwargs)),
    )
    signals = []
    monkeypatch.setattr(
        "os.killpg",
        lambda signaled_pid, sig: signals.append((signaled_pid, sig)),
    )

    with pytest.raises(LlmRuntimeOwnershipError):
        await manager.start()

    assert plan.state == "blocked"
    assert plan.actions == ()
    assert status.state == "blocked"
    assert status.completion_ready is False
    assert spawned == []
    assert signals == []
    assert manager._owned_pid() == pid
    from app import main, stack
    from app.assistant_providers import (
        AssistantProviderUnavailable,
        ProviderSelection,
    )

    service = replace(stack.SERVICES["llm"], command=None)
    monkeypatch.setitem(stack.SERVICES, "llm", service)
    monkeypatch.setattr(
        main,
        "stack_manager",
        stack.StackManager(llm_runtime_manager=manager),
    )
    prompt_calls = 0

    with pytest.raises(AssistantProviderUnavailable):
        await main._qwen_provider(
            ProviderSelection(use="chat", model="qwen3"),
            reuse_binding=False,
        )
    assert prompt_calls == 0

    async def owned_listener(expected_pid):
        return expected_pid == pid

    monkeypatch.setattr(
        manager,
        "_managed_listener_owned",
        owned_listener,
    )
    ready_plan = await manager.plan(integrity_mode="cached")
    ready_status = await manager.status(integrity_mode="cached")

    assert ready_plan.actions == ("reuse_managed",)
    assert ready_status.state == "ready"
    assert ready_status.completion_ready is True


def test_listener_probe_requires_exact_single_owner(monkeypatch):
    from app.llm_runtime import LlmRuntimeManager

    class Result:
        returncode = 0

        def __init__(self, stdout):
            self.stdout = stdout
            self.stderr = ""

    outputs = iter((Result("7711\n"), Result("7711\n7722\n"), Result("")))
    monkeypatch.setattr(
        "app.llm_runtime.subprocess.run",
        lambda *args, **kwargs: next(outputs),
    )

    assert LlmRuntimeManager._listener_owner_pids("127.0.0.1", 8080) == {7711}
    assert LlmRuntimeManager._listener_owner_pids(
        "127.0.0.1",
        8080,
    ) == {7711, 7722}
    assert LlmRuntimeManager._listener_owner_pids("127.0.0.1", 8080) == set()


@pytest.mark.asyncio
async def test_plan_rechecks_same_alias_listener_after_fresh_digest(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()
    endpoint = {"data": [{"id": "qwen3"}]}
    set_probe(monkeypatch, manager, endpoint)
    owned = 42

    async def owned_pid():
        return owned

    monkeypatch.setattr(manager, "_owned_pid_async", owned_pid)
    original = manager._stable_file_digest

    def replace_listener_during_hash(path):
        nonlocal owned
        result = original(path)
        if path == manager.server_executable:
            owned = None
        return result

    monkeypatch.setattr(
        manager,
        "_stable_file_digest",
        replace_listener_during_hash,
    )
    plan = await manager.plan(integrity_mode="fresh")

    assert plan.state == "blocked"
    assert plan.actions == ()
    assert any(
        reason.code == "llm_endpoint_not_owned"
        for reason in plan.reasons
    )


def test_contract_pins_and_fixture_match_public_spec():
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    spec = MACOS_QWEN_LLM_SPEC.as_dict()

    assert fixture["contract"] == "kiyora-llm-runtime-v1"
    assert spec["runtime_id"] == fixture["runtime_id"]
    assert spec["server"] == fixture["pins"]["server"]
    assert spec["model"] == fixture["pins"]["model"]
    assert spec["source_documents"] == fixture["pins"]["source_documents"]


def test_darwin_process_argv_preserves_argument_boundaries(monkeypatch):
    argv = [
        "/tmp/Kiyora Test/llama-server",
        "--model",
        "/tmp/Kiyora Test/models/model.gguf",
    ]
    raw = (
        len(argv).to_bytes(4, "little", signed=True)
        + b"/tmp/Kiyora Test/llama-server\0\0\0\0"
        + b"\0".join(os.fsencode(item) for item in argv)
        + b"\0"
    )
    monkeypatch.setattr(
        "app.llm_runtime.platform.system",
        lambda: "Darwin",
    )
    monkeypatch.setattr(
        LlmRuntimeManager,
        "_darwin_process_argv",
        classmethod(lambda cls, pid: cls._parse_darwin_process_argv(raw)),
    )

    assert LlmRuntimeManager._process_argv(42) == argv
    assert LlmRuntimeManager._process_argv(42)[2].endswith(
        "Kiyora Test/models/model.gguf"
    )

    empty_argv = [
        "/tmp/Kiyora Test/llama-server",
        "--label",
        "",
        "--model",
        "/tmp/Kiyora Test/models/model.gguf",
    ]
    raw = (
        len(empty_argv).to_bytes(4, "little", signed=True)
        + b"/tmp/Kiyora Test/llama-server\0\0\0\0"
        + b"\0".join(os.fsencode(item) for item in empty_argv)
        + b"\0"
    )
    monkeypatch.setattr(
        LlmRuntimeManager,
        "_darwin_process_argv",
        classmethod(lambda cls, pid: cls._parse_darwin_process_argv(raw)),
    )

    assert LlmRuntimeManager._process_argv(42) == empty_argv


@pytest.mark.asyncio
async def test_plan_is_read_only_and_provisionable_without_endpoint(tmp_path, monkeypatch):
    manager = manager_for(tmp_path, monkeypatch)
    set_probe(monkeypatch, manager, ConnectionError("offline"))

    plan = await manager.plan()
    data = plan.as_dict()

    assert data["state"] == "provisionable"
    assert data["actions"] == ["provision_managed"]
    assert data["existing_runtime"] is None
    assert data["launch"] is None
    expected = json.loads(FIXTURE.read_text())["serialized_subsets"][
        "plan_provisionable"
    ]
    for key in expected:
        assert data[key] == expected[key]
    assert not (tmp_path / "data").exists()
    assert not (tmp_path / "state").exists()


@pytest.mark.asyncio
async def test_plan_blocks_unsupported_host_without_transfer(tmp_path, monkeypatch):
    manager = manager_for(tmp_path, monkeypatch)
    monkeypatch.setattr(
        manager,
        "_host_platform_probe",
        lambda: {
            "system": "linux",
            "machine": "x86_64",
            "macos_version": None,
        },
    )
    plan = await manager.plan()

    assert plan.state == "blocked"
    assert plan.actions == ()
    assert {reason.code for reason in plan.reasons} >= {
        "llm_platform_unsupported",
        "llm_architecture_unsupported",
    }


@pytest.mark.asyncio
async def test_plan_reuses_explicit_external_expected_model_only(tmp_path, monkeypatch):
    manager = manager_for(
        tmp_path,
        monkeypatch,
        url="http://127.0.0.1:9090",
        externally_configured=True,
    )
    set_probe(
        monkeypatch,
        manager,
        {"data": [{"id": "qwen3"}, {"id": "other"}]},
    )

    plan = await manager.plan()
    assert plan.state == "ready"
    assert plan.actions == ("reuse_external",)
    assert plan.launch is None
    assert manager.transfer.calls == [] if hasattr(manager.transfer, "calls") else True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        lambda request: httpx.Response(401),
        lambda request: httpx.Response(
            200,
            content=b"not-json",
            headers={"content-type": "application/json"},
        ),
    ],
)
async def test_responding_incompatible_listener_blocks_managed_provision(
    tmp_path,
    monkeypatch,
    response,
):
    manager = manager_for(
        tmp_path,
        monkeypatch,
        http_transport=httpx.MockTransport(response),
    )

    plan = await manager.plan()
    status = await manager.status()

    assert plan.state == "blocked"
    assert plan.actions == ()
    assert status.state == "blocked"
    assert "llm_endpoint_incompatible" in {
        reason.code for reason in plan.reasons
    }
    assert "llm_endpoint_incompatible" in {
        reason.code for reason in status.reasons
    }
    assert not (tmp_path / "data").exists()


@pytest.mark.asyncio
async def test_external_http_error_is_blocked_without_local_fallback(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(
        tmp_path,
        monkeypatch,
        url="http://127.0.0.1:9090",
        externally_configured=True,
        http_transport=httpx.MockTransport(
            lambda request: httpx.Response(401)
        ),
    )

    plan = await manager.plan()

    assert plan.state == "blocked"
    assert plan.actions == ()
    assert "llm_external_endpoint_incompatible" in {
        reason.code for reason in plan.reasons
    }


@pytest.mark.asyncio
async def test_default_manager_respects_nondefault_configured_endpoint(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, url="http://127.0.0.1:9090")
    set_probe(monkeypatch, manager, {"data": [{"id": "qwen3"}]})

    plan = await manager.plan()

    assert manager.externally_configured is True
    assert plan.actions == ("reuse_external",)
    assert plan.launch is None


@pytest.mark.asyncio
async def test_external_unready_endpoint_does_not_fall_back_to_local(tmp_path, monkeypatch):
    manager = manager_for(
        tmp_path,
        monkeypatch,
        url="http://127.0.0.1:9090",
        externally_configured=True,
    )
    set_probe(monkeypatch, manager, {"data": [{"id": "wrong-model"}]})

    plan = await manager.plan()
    assert plan.state == "blocked"
    assert plan.actions == ()
    assert "llm_external_model_mismatch" in {
        reason.code for reason in plan.reasons
    }


@pytest.mark.asyncio
async def test_malformed_endpoint_response_blocks_external_without_local_fallback(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(
        tmp_path,
        monkeypatch,
        url="http://127.0.0.1:9090",
        externally_configured=True,
    )
    set_probe(monkeypatch, manager, {"models": [{"id": "qwen3"}]})

    plan = await manager.plan()
    status = await manager.status()

    assert plan.state == "blocked"
    assert status.state == "blocked"
    assert plan.actions == ()
    assert {reason.code for reason in plan.reasons} == {
        "llm_external_endpoint_incompatible"
    }
    assert not (tmp_path / "data").exists()


@pytest.mark.asyncio
async def test_provision_is_integrity_checked_staged_and_idempotent(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    transfer = FakeTransfer(payloads)
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=transfer,
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))

    result = await manager.provision()
    second = await manager.provision()

    assert result.status == "ready"
    assert second.status == "ready"
    assert transfer.calls == ["server", "model"]
    assert manager.server_executable.is_file()
    assert os.access(manager.server_executable, os.X_OK)
    assert manager.model_path.read_bytes() == payloads["model"]
    assert not list(manager.managed_root.parent.glob(".staging-*"))


@pytest.mark.asyncio
async def test_provision_rejects_bad_digest_without_publishing(tmp_path, monkeypatch):
    payloads = {"server": server_archive(), "model": model_bytes()}
    transfer = FakeTransfer(
        {**payloads, "model": bytes(len(payloads["model"]))}
    )
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=transfer,
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))

    with pytest.raises(LlmRuntimeProvisionError, match="SHA-256"):
        await manager.provision()

    assert not manager.managed_root.exists()
    assert transfer.calls == ["server", "model"]


@pytest.mark.asyncio
async def test_provision_rejects_unsafe_archive_without_publishing(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": unsafe_server_archive(), "model": model_bytes()}
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))

    with pytest.raises(LlmRuntimeProvisionError, match="unsafe"):
        await manager.provision()

    assert not manager.managed_root.exists()


@pytest.mark.asyncio
async def test_provision_keeps_contained_library_links(tmp_path, monkeypatch):
    payloads = {"server": linked_server_archive(), "model": model_bytes()}
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))

    assert (await manager.provision()).status == "ready"

    root = manager.managed_root / "llama-b13368"
    link = root / "libllama.dylib"
    assert os.readlink(link) == "libllama.0.dylib"
    assert os.readlink(root / "libllama.0.dylib") == "libllama.0.0.1.dylib"
    assert link.read_bytes() == b"library"
    assert (await manager._verify_installed())[0]


SERVER = "llama-b13368/llama-server"
LINK = "llama-b13368/link"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "extra",
    [
        [(LINK, tarfile.SYMTYPE, "/etc/hosts")],
        [(LINK, tarfile.SYMTYPE, "../outside")],
        [(LINK, tarfile.SYMTYPE, "../../llama-b13368/llama-server")],
        [
            (LINK, tarfile.SYMTYPE, "."),
            ("llama-b13368/escape", tarfile.SYMTYPE, "LINK/../llama-server"),
        ],
        [
            (LINK, tarfile.SYMTYPE, "a/b"),
            ("llama-b13368/escape", tarfile.SYMTYPE, "link/../../llama-server"),
        ],
        [(LINK, tarfile.SYMTYPE, "link")],
        [("elsewhere", tarfile.SYMTYPE, "llama-b13368/llama-server")],
        [
            (LINK, tarfile.SYMTYPE, "."),
            (f"{LINK}/file", tarfile.REGTYPE, ""),
        ],
        [
            (LINK, tarfile.SYMTYPE, "llama-server"),
            ("llama-b13368/LINK", tarfile.REGTYPE, ""),
        ],
        [("llama-b13368/hard", tarfile.LNKTYPE, SERVER)],
        [("llama-b13368/device", tarfile.CHRTYPE, "")],
        [("llama-b13368/fifo", tarfile.FIFOTYPE, "")],
    ],
)
async def test_provision_rejects_unsafe_links_before_extracting(
    tmp_path,
    monkeypatch,
    extra,
):
    payloads = {"server": linked_server_archive(*extra), "model": model_bytes()}
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    extracted = []
    monkeypatch.setattr(
        tarfile.TarFile,
        "extract",
        lambda _self, member, *args, **kwargs: extracted.append(member.name),
    )

    with pytest.raises(LlmRuntimeProvisionError, match="unsafe"):
        await manager.provision()

    assert not extracted
    assert not manager.managed_root.exists()
    assert not list(manager.managed_root.parent.glob(".llm-staging-*"))


@pytest.mark.asyncio
async def test_provision_rejects_linked_server_executable(tmp_path, monkeypatch):
    payloads = {
        "server": linked_server_archive(
            (SERVER, tarfile.SYMTYPE, "libllama.0.0.1.dylib")
        ),
        "model": model_bytes(),
    }
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))

    with pytest.raises(LlmRuntimeProvisionError, match="did not contain llama-server"):
        await manager.provision()

    assert not manager.managed_root.exists()


@pytest.mark.asyncio
async def test_provision_failure_and_cancel_leave_no_published_runtime(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    transfer = FakeTransfer(payloads, fail={"model"})
    renderer_marker = tmp_path / "renderer" / "working.marker"
    renderer_marker.parent.mkdir(parents=True)
    renderer_marker.write_bytes(b"renderer-ready")
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=transfer,
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))

    with pytest.raises(LlmRuntimeProvisionError, match="transfer failed"):
        await manager.provision()
    assert not manager.managed_root.exists()
    assert renderer_marker.read_bytes() == b"renderer-ready"

    operation = manager.new_operation()
    operation.cancel()
    transfer = FakeTransfer(payloads)
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=transfer,
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    with pytest.raises(LlmRuntimeCancelled):
        await manager.provision(operation)
    assert not manager.managed_root.exists()


@pytest.mark.asyncio
async def test_foreign_listener_blocks_managed_plan_and_start(tmp_path, monkeypatch):
    payloads = {"server": server_archive(), "model": model_bytes()}
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
    )
    set_probe(monkeypatch, manager, {"data": [{"id": "qwen3"}]})

    plan = await manager.plan()
    assert plan.state == "blocked"
    assert "llm_endpoint_not_owned" in {reason.code for reason in plan.reasons}
    with pytest.raises(LlmRuntimeOwnershipError):
        await manager.start()


@pytest.mark.asyncio
async def test_owned_ready_listener_requires_exact_managed_launch(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity = FakeIdentity()
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
        identity=identity,
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()
    preview = manager.launch()
    assert preview.command is None
    assert preview.executable is False
    command = list(manager._managed_launch().command)
    identity.values[7711] = {
        "pid": 7711,
        "argv": ["foreign-wrapper", *command[1:]],
        "executable": "foreign-wrapper",
        "start_id": "start-7711",
        "working_dir": str(manager.managed_root.resolve()),
    }
    manager.state_dir.mkdir(parents=True, exist_ok=True)
    manager.pid_path.write_text("7711")
    manager.identity_path.write_text(
        json.dumps(identity.values[7711], sort_keys=True)
    )
    set_probe(monkeypatch, manager, {"data": [{"id": "qwen3"}]})

    plan = await manager.plan()
    status = await manager.status()

    assert plan.state == "blocked"
    assert status.state == "blocked"
    assert "llm_endpoint_not_owned" in {reason.code for reason in plan.reasons}
    assert "llm_endpoint_not_owned" in {
        reason.code for reason in status.reasons
    }


@pytest.mark.asyncio
async def test_damaged_manifest_blocks_start_and_reuse(tmp_path, monkeypatch):
    payloads = {"server": server_archive(), "model": model_bytes()}
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()
    manifest = json.loads(manager.manifest_path.read_text())
    manifest["files"].pop("server_executable_sha256")
    manager.manifest_path.write_text(json.dumps(manifest))

    plan = await manager.plan()
    status = await manager.status()

    assert plan.state == "blocked"
    assert status.state == "blocked"
    assert plan.actions == ()
    assert "llm_managed_runtime_repair_required" in {
        reason.code for reason in plan.reasons
    }


@pytest.mark.asyncio
async def test_same_size_model_corruption_blocks_plan_status_and_start(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()
    original = manager.model_path.read_bytes()
    manager.model_path.write_bytes(bytes(reversed(original)))

    plan = await manager.plan()
    status = await manager.status()
    preview = manager.launch()

    assert plan.state == "blocked"
    assert status.state == "blocked"
    assert plan.launch is None
    assert preview.command is None
    assert preview.executable is False
    assert "llm_managed_runtime_repair_required" in {
        reason.code for reason in plan.reasons
    }
    with pytest.raises(LlmRuntimeProvisionError, match="SHA-256"):
        await manager.start()


@pytest.mark.asyncio
async def test_start_reuses_verified_runtime_without_fetching(tmp_path, monkeypatch):
    payloads = {"server": server_archive(), "model": model_bytes()}
    transfer = FakeTransfer(payloads)
    identity = FakeIdentity()
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=transfer,
        identity=identity,
        startup_timeout=0.2,
        poll_interval=0.01,
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()
    plan = await manager.plan()
    expected_plan = json.loads(FIXTURE.read_text())["serialized_subsets"][
        "plan_ready_managed"
    ]
    assert plan.state == "ready"
    assert plan.actions == ("start_managed",)
    assert plan.as_dict()["contract"] == expected_plan["contract"]
    assert plan.as_dict()["runtime_id"] == expected_plan["runtime_id"]
    assert plan.as_dict()["state"] == expected_plan["state"]
    assert plan.as_dict()["actions"] == expected_plan["actions"]
    for key, value in expected_plan["launch"].items():
        assert plan.as_dict()["launch"][key] == value

    class Process:
        pid = 8123

        def poll(self):
            return None

        def wait(self, timeout=None):
            return 0

        def terminate(self):
            pass

        def kill(self):
            pass

    spawned = []
    spawned_pid = None

    def factory(command, **kwargs):
        nonlocal spawned_pid
        spawned_pid = 8123
        spawned.append((command, kwargs))
        identity.values[8123] = {
            "pid": 8123,
            "argv": list(command),
            "start_id": "start-8123",
            "working_dir": str(Path(kwargs["cwd"]).resolve()),
        }
        return Process()

    probes = 0

    async def ready(path):
        nonlocal probes
        probes += 1
        if spawned_pid is None:
            raise ConnectionError("starting")
        return {"data": [{"id": "qwen3"}]}

    monkeypatch.setattr(manager, "_http_json", ready)
    monkeypatch.setattr(manager, "_process_factory", factory)

    status = await manager.start()
    assert status.state == "ready"
    assert status.completion_ready is True
    assert transfer.calls == ["server", "model"]
    command, kwargs = spawned[0]
    expected_launch = manager._managed_launch()
    assert expected_launch.command is not None
    assert command == list(expected_launch.command)
    assert command[0] == str(manager.server_executable)
    assert "--offline" in command
    assert kwargs["start_new_session"] is True
    expected_status = json.loads(FIXTURE.read_text())["serialized_subsets"][
        "status_ready"
    ]
    for key, value in expected_status.items():
        assert status.as_dict()[key] == value


@pytest.mark.asyncio
async def test_start_never_provisions_and_only_accepts_loopback(tmp_path, monkeypatch):
    manager = manager_for(tmp_path, monkeypatch, transfer=FakeTransfer({}))
    set_probe(monkeypatch, manager, ConnectionError("offline"))

    with pytest.raises(LlmRuntimeProvisionError, match="verified managed install"):
        await manager.start()
    assert manager.transfer.calls == []

    manager = manager_for(
        tmp_path,
        monkeypatch,
        url="http://192.0.2.10:8080",
        externally_configured=False,
    )
    plan = await manager.plan()
    assert plan.state == "blocked"
    assert "llm_managed_endpoint_non_loopback" in {
        reason.code for reason in plan.reasons
    }

    manager = manager_for(
        tmp_path,
        monkeypatch,
        url="http://user:secret@127.0.0.1:8080",
        externally_configured=False,
    )
    plan = await manager.plan()
    assert plan.state == "blocked"
    assert "llm_endpoint_embedded_credentials" in {
        reason.code for reason in plan.reasons
    }
    status = await manager.status()
    serialized = json.dumps(status.as_dict())
    assert "secret" not in serialized
    assert "user:" not in serialized
    assert status.endpoint["url"].startswith("http://127.0.0.1:8080")

    manager = manager_for(
        tmp_path,
        monkeypatch,
        url="https://user:secret@example.invalid",
        externally_configured=True,
    )
    plan = await manager.plan()
    assert plan.state == "blocked"
    assert "llm_endpoint_embedded_credentials" in {
        reason.code for reason in plan.reasons
    }
    assert "secret" not in json.dumps(plan.as_dict())


@pytest.mark.asyncio
async def test_start_timeout_terminates_only_the_owned_spawn(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity = FakeIdentity()
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
        identity=identity,
        startup_timeout=0.04,
        poll_interval=0.01,
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()

    class Process:
        pid = 9912
        returncode = None

        def __init__(self):
            self.terminated = False
            self.killed = False
            self.waited = False

        def poll(self):
            return 0 if self.terminated or self.killed else None

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.killed = True

        def wait(self, timeout=None):
            self.waited = True
            return 0

    process = Process()
    def factory(command, **kwargs):
        identity.values[9912] = {
            "pid": 9912,
            "argv": list(command),
            "executable": next(iter(command)),
            "start_id": "start-9912",
            "working_dir": str(Path(kwargs["cwd"]).resolve()),
        }
        return process

    monkeypatch.setattr(manager, "_process_factory", factory)

    with pytest.raises(LlmRuntimeStartupError, match="startup bound"):
        await manager.start()

    assert process.terminated is True
    assert process.waited is True
    assert not manager.pid_path.exists()
    assert not manager.identity_path.exists()


@pytest.mark.asyncio
async def test_start_timeout_preserves_handle_and_record_when_cleanup_fails(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity = FakeIdentity()
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
        identity=identity,
        startup_timeout=0.04,
        poll_interval=0.01,
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()

    class Process:
        pid = 9913
        returncode = None

        def poll(self):
            return None

        def terminate(self):
            raise OSError("terminate failed")

        def kill(self):
            pass

        def wait(self, timeout=None):
            return 0

    process = Process()
    endpoint_ready = False

    def factory(command, **kwargs):
        nonlocal endpoint_ready
        identity.values[process.pid] = {
            "pid": process.pid,
            "argv": list(command),
            "executable": next(iter(command)),
            "start_id": "start-9913",
            "working_dir": str(Path(kwargs["cwd"]).resolve()),
        }
        return process

    monkeypatch.setattr(manager, "_process_factory", factory)

    with pytest.raises(LlmRuntimeStartupError, match="stopped cleanly"):
        await manager.start()

    assert manager._retained_spawn(process.pid) is process
    assert manager._read_pid() == process.pid
    assert manager._read_identity() == identity.values[process.pid]


@pytest.mark.asyncio
async def test_pre_registration_cleanup_failure_blocks_later_spawn_until_retry(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity = FakeIdentity()
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
        identity=identity,
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()

    class Process:
        pid = 9810
        returncode = None

        def __init__(self):
            self.terminate_error = True
            self.terminated = False
            self.waited = False

        def poll(self):
            return 0 if self.waited else None

        def terminate(self):
            if self.terminate_error:
                raise OSError("term failed")
            self.terminated = True

        def kill(self):
            self.terminated = True

        def wait(self, timeout=None):
            self.waited = True
            return 0

    process = Process()
    monkeypatch.setattr(manager, "_process_factory", lambda *args, **kwargs: process)
    manager.identity_probe = lambda pid: None

    with pytest.raises(LlmRuntimeStartupError, match="stopped cleanly"):
        await manager.start()
    assert manager._retained_spawn(process.pid) is process
    assert manager._read_pid() is None
    assert manager._read_identity() is None

    second = manager_for(
        tmp_path,
        monkeypatch,
        spec=manager.spec,
        transfer=FakeTransfer(payloads),
        identity=identity,
    )
    set_probe(monkeypatch, second, ConnectionError("offline"))
    second_spawned = []
    monkeypatch.setattr(
        second,
        "_process_factory",
        lambda *args, **kwargs: second_spawned.append(args[0]),
    )
    with pytest.raises(LlmRuntimeStartupError, match="stopped cleanly"):
        await second.start()
    assert second_spawned == []
    assert manager._retained_spawn(process.pid) is process

    process.terminate_error = False
    monkeypatch.setattr(
        second,
        "_process_factory",
        lambda *args, **kwargs: pytest.fail("stop-only recovery must be retried first"),
    )
    recovered = await second.stop()
    assert recovered == {"managed_stopped": True, "pid": process.pid}
    assert manager._retained_spawn(process.pid) is None
    assert await second.stop() == {"managed_stopped": False, "pid": None}


@pytest.mark.asyncio
async def test_registration_write_failure_rolls_back_for_next_start(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity = FakeIdentity()
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
        identity=identity,
        startup_timeout=0.2,
        poll_interval=0.01,
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()
    original_write = Path.write_text
    failures = {"remaining": 1}

    def fail_identity_once(path, data, *args, **kwargs):
        if path == manager.identity_path and failures["remaining"]:
            failures["remaining"] -= 1
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"partial")
            raise OSError("identity write failed")
        return original_write(path, data, *args, **kwargs)

    class Process:
        pid = 9820
        returncode = None

        def __init__(self):
            self.waited = False

        def poll(self):
            return 0 if self.waited else None

        def terminate(self):
            pass

        def kill(self):
            pass

        def wait(self, timeout=None):
            self.waited = True
            return 0

    process = Process()
    endpoint_ready = False

    def factory(command, **kwargs):
        nonlocal endpoint_ready
        identity.values[process.pid] = {
            "pid": process.pid,
            "argv": list(command),
            "executable": next(iter(command)),
            "start_id": "start-9820",
            "working_dir": str(Path(kwargs["cwd"]).resolve()),
        }
        return process

    monkeypatch.setattr(manager, "_process_factory", factory)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_text", fail_identity_once)
        with pytest.raises(LlmRuntimeOwnershipError, match="publication failed"):
            await manager.start()

    assert manager._retained_spawn(process.pid) is None
    assert not manager.pid_path.exists()
    assert not manager.identity_path.exists()

    second = manager_for(
        tmp_path,
        monkeypatch,
        spec=manager.spec,
        transfer=FakeTransfer(payloads),
        identity=identity,
        startup_timeout=0.2,
        poll_interval=0.01,
    )
    endpoint_ready = False

    class ReadyProcess(Process):
        pid = 9821
        returncode = None

    ready_process = ReadyProcess()

    def ready_factory(command, **kwargs):
        nonlocal endpoint_ready
        identity.values[ready_process.pid] = {
            "pid": ready_process.pid,
            "argv": list(command),
            "executable": next(iter(command)),
            "start_id": "start-9821",
            "working_dir": str(Path(kwargs["cwd"]).resolve()),
        }
        endpoint_ready = True
        return ready_process

    async def probe(path):
        if endpoint_ready:
            return {"data": [{"id": "qwen3"}]}
        raise ConnectionError("offline")

    monkeypatch.setattr(second, "_process_factory", ready_factory)
    monkeypatch.setattr(second, "_http_json", probe)
    status = await second.start()
    assert status.state == "ready"
    assert second._read_pid() == ready_process.pid


@pytest.mark.asyncio
async def test_start_cancellation_during_identity_registration_reaps_spawn(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity_started = threading.Event()
    release_identity = threading.Event()
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()

    class Process:
        pid = 7712
        returncode = None

        def __init__(self):
            self.terminated = False
            self.killed = False
            self.waited = False

        def poll(self):
            return 0 if self.terminated or self.killed else None

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.killed = True

        def wait(self, timeout=None):
            self.waited = True
            return 0

    process = Process()
    monkeypatch.setattr(manager, "_process_factory", lambda *args, **kwargs: process)

    def blocked_identity(pid):
        identity_started.set()
        release_identity.wait(2)
        return None

    manager.identity_probe = blocked_identity
    task = asyncio.create_task(manager.start())
    assert await asyncio.to_thread(identity_started.wait, 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    release_identity.set()

    assert process.terminated is True
    assert process.waited is True
    assert not manager.pid_path.exists()
    assert not manager.identity_path.exists()


@pytest.mark.asyncio
async def test_repeated_start_cancel_waits_for_registered_child_reap(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity = FakeIdentity()
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
        identity=identity,
        startup_timeout=1,
        poll_interval=0.01,
    )
    await manager.provision()
    waiting = threading.Event()
    release = threading.Event()

    class Process:
        pid = 7713
        returncode = None

        def __init__(self):
            self.terminated = False
            self.waited = False

        def poll(self):
            return 0 if self.waited else None

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.waited = True

        def wait(self, timeout=None):
            waiting.set()
            release.wait(2)
            self.waited = True
            return 0

    process = Process()
    endpoint_ready = False

    def factory(command, **kwargs):
        nonlocal endpoint_ready
        identity.values[process.pid] = {
            "pid": process.pid,
            "argv": list(command),
            "executable": next(iter(command)),
            "start_id": "start-7713",
            "working_dir": str(Path(kwargs["cwd"]).resolve()),
        }
        return process

    async def probe(path):
        raise ConnectionError("offline")

    monkeypatch.setattr(manager, "_process_factory", factory)
    monkeypatch.setattr(manager, "_http_json", probe)
    task = asyncio.create_task(manager.start())
    await asyncio.sleep(0.05)
    task.cancel()
    assert await asyncio.to_thread(waiting.wait, 1)
    task.cancel()
    await asyncio.sleep(0)
    assert task.done() is False
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert process.terminated is True
    assert process.waited is True
    assert manager._retained_spawn(process.pid) is None
    assert manager._read_pid() is None
    assert manager._read_identity() is None


@pytest.mark.asyncio
async def test_overlapping_starts_spawn_once_and_preserve_owned_record(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity = FakeIdentity()
    spec = fixture_spec(tmp_path, payloads)
    first = manager_for(
        tmp_path,
        monkeypatch,
        spec=spec,
        transfer=FakeTransfer(payloads),
        identity=identity,
        startup_timeout=0.2,
        poll_interval=0.01,
    )
    await first.provision()
    second = manager_for(
        tmp_path,
        monkeypatch,
        spec=spec,
        transfer=FakeTransfer(payloads),
        identity=identity,
        startup_timeout=0.2,
        poll_interval=0.01,
    )

    class Process:
        pid = 9120
        returncode = None

        def __init__(self):
            self.terminated = False

        def poll(self):
            return 0 if self.terminated else None

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.terminated = True

        def wait(self, timeout=None):
            return 0

    process = Process()
    spawned = []
    endpoint_ready = False

    def factory(command, **kwargs):
        nonlocal endpoint_ready
        spawned.append(command)
        identity.values[9120] = {
            "pid": 9120,
            "argv": list(command),
            "executable": next(iter(command)),
            "start_id": "start-9120",
            "working_dir": str(Path(kwargs["cwd"]).resolve()),
        }
        endpoint_ready = True
        return process

    async def probe(path):
        if not endpoint_ready:
            raise ConnectionError("offline")
        return {"data": [{"id": "qwen3"}]}

    monkeypatch.setattr(first, "_process_factory", factory)
    monkeypatch.setattr(second, "_process_factory", factory)
    monkeypatch.setattr(first, "_http_json", probe)
    monkeypatch.setattr(second, "_http_json", probe)
    first_result, second_result = await asyncio.gather(
        first.start(),
        second.start(),
    )

    assert first_result.completion_ready is True
    assert second_result.completion_ready is True
    assert len(spawned) == 1
    assert first._read_pid() == 9120
    assert json.loads(first.identity_path.read_text())["pid"] == 9120


@pytest.mark.asyncio
async def test_stop_reaps_retained_child_handle_instead_of_kill_zero_zombie(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity = FakeIdentity()
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
        identity=identity,
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()
    command = list(manager._managed_launch().command)
    process_identity = {
        "pid": 9300,
        "argv": command,
        "executable": command[0],
        "start_id": "start-9300",
        "working_dir": str(manager.managed_root.resolve()),
    }
    manager._write_process_state(9300, process_identity)
    identity.values[9300] = process_identity

    class Process:
        def __init__(self):
            self.terminated = False
            self.waited = False

        def poll(self):
            return 0 if self.terminated else None

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.terminated = True

        def wait(self, timeout=None):
            self.waited = True
            return -15

    process = Process()
    manager._remember_spawn(
        9300,
        process,
        phase="registered",
        identity=process_identity,
        published=True,
    )
    monkeypatch.setattr(
        manager,
        "_alive",
        lambda pid: True,
    )

    stopped = await manager.stop()

    assert stopped == {"managed_stopped": True, "pid": 9300}
    assert process.terminated is True
    assert process.waited is True
    assert not manager.pid_path.exists()
    assert manager._retained_spawn(9300) is None


@pytest.mark.asyncio
async def test_cancelled_stop_finishes_reap_before_releasing_record(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity = FakeIdentity()
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
        identity=identity,
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()
    command = list(manager._managed_launch().command)
    process_identity = {
        "pid": 9310,
        "argv": command,
        "executable": command[0],
        "start_id": "start-9310",
        "working_dir": str(manager.managed_root.resolve()),
    }
    manager._write_process_state(9310, process_identity)
    identity.values[9310] = process_identity
    waiting = threading.Event()
    release = threading.Event()

    class Process:
        def __init__(self):
            self.terminated = False
            self.waited = False

        def poll(self):
            return 0 if self.waited else None

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.terminated = True

        def wait(self, timeout=None):
            waiting.set()
            release.wait(2)
            self.waited = True
            return -15

    process = Process()
    manager._remember_spawn(
        9310,
        process,
        phase="registered",
        identity=process_identity,
        published=True,
    )
    task = asyncio.create_task(manager.stop())
    assert await asyncio.to_thread(waiting.wait, 1)
    task.cancel()
    await asyncio.sleep(0)
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert process.terminated is True
    assert process.waited is True
    assert not manager.pid_path.exists()
    assert not manager.identity_path.exists()
    assert manager._retained_spawn(9310) is None


@pytest.mark.asyncio
async def test_failed_stop_keeps_handle_and_ownership_for_retry(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity = FakeIdentity()
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
        identity=identity,
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()
    command = list(manager._managed_launch().command)
    process_identity = {
        "pid": 9311,
        "argv": command,
        "executable": command[0],
        "start_id": "start-9311",
        "working_dir": str(manager.managed_root.resolve()),
    }
    manager._write_process_state(9311, process_identity)
    identity.values[9311] = process_identity

    class Process:
        def poll(self):
            return None

        def terminate(self):
            pass

        def kill(self):
            pass

        def wait(self, timeout=None):
            raise OSError("wait failed")

    process = Process()
    manager._remember_spawn(
        9311,
        process,
        phase="registered",
        identity=process_identity,
        published=True,
    )

    with pytest.raises(LlmRuntimeStartupError, match="stopped cleanly"):
        await manager.stop()

    assert manager._retained_spawn(9311) is process
    assert manager._read_pid() == 9311
    assert manager._read_identity() == process_identity


@pytest.mark.asyncio
async def test_partial_record_clear_failure_preserves_handle_for_retry(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity = FakeIdentity()
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
        identity=identity,
        startup_timeout=0.2,
        poll_interval=0.01,
    )
    await manager.provision()

    class Process:
        pid = 9312
        returncode = None

        def __init__(self):
            self.waited = False

        def poll(self):
            return 0 if self.waited else None

        def terminate(self):
            pass

        def kill(self):
            pass

        def wait(self, timeout=None):
            self.waited = True
            return 0

    process = Process()
    endpoint_ready = False

    def factory(command, **kwargs):
        nonlocal endpoint_ready
        identity.values[process.pid] = {
            "pid": process.pid,
            "argv": list(command),
            "executable": next(iter(command)),
            "start_id": "start-9312",
            "working_dir": str(Path(kwargs["cwd"]).resolve()),
        }
        endpoint_ready = True
        return process

    async def probe(path):
        if endpoint_ready:
            return {"data": [{"id": "qwen3"}]}
        raise ConnectionError("offline")

    monkeypatch.setattr(manager, "_process_factory", factory)
    monkeypatch.setattr(manager, "_http_json", probe)
    started = await manager.start()
    assert started.state == "ready"
    process_identity = identity.values[process.pid]

    original_unlink = Path.unlink
    failures = {"remaining": 1}

    def fail_identity_once(path, *args, **kwargs):
        if path == manager.identity_path and failures["remaining"]:
            failures["remaining"] -= 1
            raise OSError("unlink failed")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_identity_once)
    with pytest.raises(LlmRuntimeOwnershipError, match="could not be cleared"):
        await manager.stop()

    assert manager._retained_spawn(process.pid) is process
    assert manager._read_pid() is None
    assert manager._read_identity() == process_identity

    monkeypatch.setattr(Path, "unlink", original_unlink)
    recovered = await manager.stop()
    assert recovered == {"managed_stopped": True, "pid": process.pid}
    assert manager._retained_spawn(process.pid) is None
    assert manager._read_pid() is None
    assert manager._read_identity() is None
    assert await manager.stop() == {"managed_stopped": False, "pid": None}


@pytest.mark.asyncio
async def test_reconstructed_manager_accepts_owned_zombie_after_term(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity = FakeIdentity()
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
        identity=identity,
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()
    command = list(manager._managed_launch().command)
    process_identity = {
        "pid": 9400,
        "argv": command,
        "executable": command[0],
        "start_id": "start-9400",
        "working_dir": str(manager.managed_root.resolve()),
    }
    manager._write_process_state(9400, process_identity)
    identity.values[9400] = process_identity
    monkeypatch.setattr("os.getpgid", lambda pid: pid)
    monkeypatch.setattr("os.killpg", lambda pid, sig: None)
    monkeypatch.setattr(manager, "_alive", lambda pid: True)
    monkeypatch.setattr(manager, "_process_zombie", lambda pid: True)

    await manager._terminate_pid(9400)

    assert manager._read_pid() == 9400


@pytest.mark.asyncio
async def test_reconstructed_stop_never_kills_after_ownership_loss(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity = FakeIdentity()
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
        identity=identity,
        termination_grace_timeout=0,
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()
    command = list(manager._managed_launch().command)
    process_identity = {
        "pid": 9410,
        "argv": command,
        "executable": command[0],
        "start_id": "same-coarse-lstart",
        "working_dir": str(manager.managed_root.resolve()),
    }
    manager._write_process_state(9410, process_identity)
    ownership = iter([9410, None])

    async def owned():
        return next(ownership)

    signals = []
    monkeypatch.setattr(manager, "_owned_pid_async", owned)
    monkeypatch.setattr("os.getpgid", lambda pid: pid)
    monkeypatch.setattr(
        "os.killpg",
        lambda pid, sig: signals.append((pid, sig)),
    )
    monkeypatch.setattr(manager, "_alive", lambda pid: True)
    monkeypatch.setattr(manager, "_process_zombie", lambda pid: False)
    monkeypatch.setattr(
        manager,
        "_process_start_id",
        lambda pid: "same-coarse-lstart",
    )

    with pytest.raises(LlmRuntimeOwnershipError, match="identity changed"):
        await manager._terminate_pid(9410)

    assert signals == [(9410, signal.SIGTERM)]


@pytest.mark.asyncio
async def test_split_state_roots_share_destination_lifecycle_lock(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity = FakeIdentity()
    spec = fixture_spec(tmp_path, payloads)
    first = manager_for(
        tmp_path,
        monkeypatch,
        spec=spec,
        transfer=FakeTransfer(payloads),
        identity=identity,
        startup_timeout=0.2,
        poll_interval=0.01,
        state_dir=tmp_path / "state-a",
    )
    await first.provision()
    second = manager_for(
        tmp_path,
        monkeypatch,
        spec=spec,
        transfer=FakeTransfer(payloads),
        identity=identity,
        startup_timeout=0.2,
        poll_interval=0.01,
        state_dir=tmp_path / "state-b",
    )
    endpoint_ready = False
    spawned = []

    class Process:
        pid = 9500
        returncode = None

        def poll(self):
            return None

        def terminate(self):
            pass

        def kill(self):
            pass

        def wait(self, timeout=None):
            return 0

    process = Process()

    def factory(command, **kwargs):
        nonlocal endpoint_ready
        nonlocal endpoint_ready
        spawned.append(command)
        identity.values[9500] = {
            "pid": 9500,
            "argv": list(command),
            "executable": next(iter(command)),
            "start_id": "start-9500",
            "working_dir": str(Path(kwargs["cwd"]).resolve()),
        }
        endpoint_ready = True
        endpoint_ready = True
        return process

    async def probe(path):
        if endpoint_ready:
            return {"data": [{"id": "qwen3"}]}
        raise ConnectionError("offline")

    monkeypatch.setattr(first, "_process_factory", factory)
    monkeypatch.setattr(second, "_process_factory", factory)
    monkeypatch.setattr(first, "_http_json", probe)
    monkeypatch.setattr(second, "_http_json", probe)

    results = await asyncio.gather(
        first.start(),
        second.start(),
        return_exceptions=True,
    )

    assert sum(isinstance(item, LlmStatus) for item in results) == 1
    assert sum(isinstance(item, LlmRuntimeOwnershipError) for item in results) == 1
    assert len(spawned) == 1
    assert first._read_pid() == 9500
    assert second._read_pid() is None


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["start", "stop"])
async def test_split_state_recovery_never_touches_other_scope_registered_child(
    tmp_path,
    monkeypatch,
    operation,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity = FakeIdentity()
    spec = fixture_spec(tmp_path, payloads)
    first = manager_for(
        tmp_path,
        monkeypatch,
        spec=spec,
        transfer=FakeTransfer(payloads),
        identity=identity,
        state_dir=tmp_path / "state-a",
    )
    second = manager_for(
        tmp_path,
        monkeypatch,
        spec=spec,
        transfer=FakeTransfer(payloads),
        identity=identity,
        state_dir=tmp_path / "state-b",
    )
    await first.provision()
    command = list(first._managed_launch().command)
    owner = {
        "pid": 9950,
        "argv": command,
        "executable": command[0],
        "start_id": "start-9950",
        "working_dir": str(first.managed_root.resolve()),
    }
    first._write_process_state(9950, owner)
    identity.values[9950] = owner

    class Process:
        def __init__(self):
            self.terminated = 0
            self.waited = 0

        def poll(self):
            return None

        def terminate(self):
            self.terminated += 1

        def kill(self):
            self.terminated += 1

        def wait(self, timeout=None):
            self.waited += 1
            return 0

    process = Process()
    first._remember_spawn(
        9950,
        process,
        phase="registered",
        identity=owner,
        published=True,
    )

    async def ready(path):
        return {"data": [{"id": "qwen3"}]}

    monkeypatch.setattr(first, "_http_json", ready)
    monkeypatch.setattr(second, "_http_json", ready)
    monkeypatch.setattr(
        second,
        "_process_factory",
        lambda *args, **kwargs: pytest.fail("foreign registered child was replaced"),
    )
    if operation == "start":
        with pytest.raises(LlmRuntimeOwnershipError):
            await second.start()
    else:
        with pytest.raises(LlmRuntimeOwnershipError):
            await second.stop()

    assert process.terminated == 0
    assert process.waited == 0
    assert first._read_pid() == 9950
    assert first._read_identity() == owner
    assert second._read_pid() is None
    assert second._read_identity() is None


@pytest.mark.asyncio
async def test_cancelled_unregistered_recovery_does_not_spawn_new_child(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity = FakeIdentity()
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
        identity=identity,
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()
    waiting = threading.Event()
    release = threading.Event()

    class Process:
        pid = 9960

        def __init__(self):
            self.terminated = False
            self.waited = False

        def poll(self):
            return 0 if self.waited else None

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.waited = True

        def wait(self, timeout=None):
            waiting.set()
            release.wait(2)
            self.waited = True
            return 0

    prior = Process()
    manager._remember_spawn(prior.pid, prior, phase="unregistered")
    spawned = []
    monkeypatch.setattr(
        manager,
        "_process_factory",
        lambda command, **kwargs: spawned.append(command),
    )
    task = asyncio.create_task(manager.start())
    assert await asyncio.to_thread(waiting.wait, 1)
    task.cancel()
    await asyncio.sleep(0)
    assert task.done() is False
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert prior.terminated is True
    assert prior.waited is True
    assert spawned == []
    assert manager._retained_spawn(prior.pid) is None
    assert manager._read_pid() is None
    assert manager._read_identity() is None


@pytest.mark.asyncio
async def test_unregistered_cleanup_never_clears_foreign_identity_record(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity = FakeIdentity()
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
        identity=identity,
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()

    class Process:
        pid = 9955
        returncode = None

        def __init__(self):
            self.terminate_error = True
            self.waited = False

        def poll(self):
            return 0 if self.waited else None

        def terminate(self):
            if self.terminate_error:
                raise OSError("term failed")

        def kill(self):
            self.waited = True

        def wait(self, timeout=None):
            self.waited = True
            return 0

    process = Process()
    monkeypatch.setattr(manager, "_process_factory", lambda *args, **kwargs: process)
    manager.identity_probe = lambda pid: None
    with pytest.raises(LlmRuntimeStartupError, match="stopped cleanly"):
        await manager.start()

    foreign = {"pid": 8991, "argv": ["foreign"], "start_id": "foreign"}
    manager.state_dir.mkdir(parents=True, exist_ok=True)
    manager.identity_path.write_text(json.dumps(foreign))
    process.terminate_error = False

    with pytest.raises(LlmRuntimeOwnershipError, match="not published"):
        await manager.stop()

    assert manager._retained_spawn(process.pid) is process
    assert manager._read_pid() is None
    assert manager._read_identity() == foreign


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["stop", "start"])
async def test_ready_same_scope_child_exit_reconciles_before_next_action(
    tmp_path,
    monkeypatch,
    operation,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity = FakeIdentity()
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
        identity=identity,
        startup_timeout=0.2,
        poll_interval=0.01,
    )
    await manager.provision()
    endpoint_ready = False
    spawned = []

    class Process:
        next_pid = 9970
        returncode = None

        def __init__(self):
            self.pid = type(self).next_pid
            type(self).next_pid += 1
            self.exited = False
            self.signals = 0
            self.waited = False

        def poll(self):
            return 0 if self.exited else None

        def terminate(self):
            self.signals += 1
            self.exited = True

        def kill(self):
            self.signals += 1
            self.exited = True

        def wait(self, timeout=None):
            self.waited = True
            return 0

    def factory(command, **kwargs):
        nonlocal endpoint_ready
        process = Process()
        spawned.append(process)
        identity.values[process.pid] = {
            "pid": process.pid,
            "argv": list(command),
            "executable": next(iter(command)),
            "start_id": f"start-{process.pid}",
            "working_dir": str(Path(kwargs["cwd"]).resolve()),
        }
        endpoint_ready = True
        return process

    async def probe(path):
        if endpoint_ready:
            return {"data": [{"id": "qwen3"}]}
        raise ConnectionError("offline")

    monkeypatch.setattr(manager, "_process_factory", factory)
    monkeypatch.setattr(manager, "_http_json", probe)
    started = await manager.start()
    assert started.state == "ready"
    first = spawned[0]
    committed = manager._read_identity()
    first.exited = True
    endpoint_ready = False
    identity.values.pop(first.pid)

    if operation == "stop":
        result = await manager.stop()
        assert result == {"managed_stopped": True, "pid": first.pid}
        assert len(spawned) == 1
    else:
        restarted = await manager.start()
        assert restarted.state == "ready"
        assert len(spawned) == 2
        assert manager._read_pid() == spawned[1].pid

    assert first.signals == 0
    assert first.waited is True
    assert committed is not None
    assert manager._retained_spawn(first.pid) is None
    if operation == "stop":
        assert manager._read_pid() is None
        assert manager._read_identity() is None


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["start", "stop"])
async def test_split_state_foreign_unregistered_child_reserves_destination(
    tmp_path,
    monkeypatch,
    operation,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity = FakeIdentity()
    spec = fixture_spec(tmp_path, payloads)
    first = manager_for(
        tmp_path,
        monkeypatch,
        spec=spec,
        transfer=FakeTransfer(payloads),
        identity=identity,
        state_dir=tmp_path / "state-a",
    )
    second = manager_for(
        tmp_path,
        monkeypatch,
        spec=spec,
        transfer=FakeTransfer(payloads),
        identity=identity,
        state_dir=tmp_path / "state-b",
    )
    await first.provision()

    class Process:
        pid = 9951

        def __init__(self):
            self.terminated = 0
            self.waited = 0

        def poll(self):
            return None

        def terminate(self):
            self.terminated += 1

        def kill(self):
            self.terminated += 1

        def wait(self, timeout=None):
            self.waited += 1
            return 0

    process = Process()
    first._remember_spawn(process.pid, process, phase="unregistered")
    spawned = []
    monkeypatch.setattr(
        second,
        "_process_factory",
        lambda command, **kwargs: spawned.append(command),
    )
    set_probe(monkeypatch, second, {"data": [{"id": "qwen3"}]})

    with pytest.raises(LlmRuntimeOwnershipError, match="another state scope"):
        await getattr(second, operation)()

    assert process.terminated == 0
    assert process.waited == 0
    assert spawned == []
    assert first._retained_spawn(process.pid) is process
    assert first._read_pid() is None
    assert first._read_identity() is None


@pytest.mark.asyncio
async def test_failed_transition_cannot_clear_different_process_record(
    tmp_path,
    monkeypatch,
):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity = FakeIdentity()
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
        identity=identity,
        startup_timeout=0.04,
        poll_interval=0.01,
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()
    other = {"pid": 9200, "argv": ["other"], "start_id": "other"}
    manager.state_dir.mkdir(parents=True, exist_ok=True)
    manager.pid_path.write_text("9200")
    manager.identity_path.write_text(json.dumps(other))

    assert manager._clear_process_state(pid=9100, identity={"pid": 9100}) is False
    assert manager._read_pid() == 9200
    assert manager._read_identity() == other


@pytest.mark.asyncio
async def test_status_requires_expected_model_and_owned_process(tmp_path, monkeypatch):
    payloads = {"server": server_archive(), "model": model_bytes()}
    identity = FakeIdentity()
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=fixture_spec(tmp_path, payloads),
        transfer=FakeTransfer(payloads),
        identity=identity,
    )
    set_probe(monkeypatch, manager, ConnectionError("offline"))
    await manager.provision()

    status = await manager.status()
    assert status.state == "unavailable"
    assert status.completion_ready is False
    expected = json.loads(FIXTURE.read_text())["serialized_subsets"][
        "status_unavailable"
    ]
    for key in expected:
        assert status.as_dict()[key] == expected[key]

    set_probe(monkeypatch, manager, {"data": [{"id": "qwen3"}]})
    status = await manager.status()
    assert status.state == "blocked"
    assert "llm_endpoint_not_owned" in {
        reason.code for reason in status.reasons
    }


@pytest.mark.asyncio
async def test_stop_refuses_unverifiable_pid(tmp_path, monkeypatch):
    manager = manager_for(tmp_path, monkeypatch)
    manager.state_dir.mkdir(parents=True)
    manager.pid_path.write_text("4242")
    manager.identity_path.write_text(
        json.dumps(
            {
                "pid": 4242,
                "argv": ["foreign"],
                "start_id": "old",
                "working_dir": str(manager.managed_root),
            }
        )
    )

    with pytest.raises(LlmRuntimeOwnershipError):
        await manager.stop()


@pytest.mark.asyncio
async def test_stop_never_controls_external_endpoint(tmp_path, monkeypatch):
    manager = manager_for(
        tmp_path,
        monkeypatch,
        url="http://127.0.0.1:9090",
        externally_configured=True,
    )

    with pytest.raises(LlmRuntimeOwnershipError, match="external"):
        await manager.stop()

    assert not manager.state_dir.exists()
