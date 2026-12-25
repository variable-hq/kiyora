from __future__ import annotations

import asyncio
import contextlib
import errno
import json
import os
import py_compile
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app import config
from app.comfy_runtime import (
    DEFAULT_RUNTIME_SPEC,
    MACOS_MPS_RUNTIME_SPEC,
    MPS_PROBE_TIMEOUT_SECONDS,
    ComfyRuntimeCancelled,
    ComfyRuntimeManager,
    ComfyRuntimeOwnershipError,
    ComfyRuntimePreflightError,
    ComfyRuntimeProcessTreeError,
    PreflightReason,
    RuntimeDescriptor,
    RuntimeDetection,
    RuntimeOperation,
    RuntimePreflight,
    SubprocessRunner,
    endpoint_identity,
    resolve_model_folder,
)

FIXTURE = Path(__file__).parent / "fixtures" / "comfy_runtime_folder_contract.json"


def test_folder_resolution_contract_for_managed_and_adopted(tmp_path, monkeypatch):
    contract = json.loads(FIXTURE.read_text(encoding="utf-8"))

    for case in contract["cases"]:
        runtime = case["runtime"]
        authorized_roots = tuple(
            tmp_path / value for value in runtime.get("authorized_subdirs", ())
        )
        models_root = (
            tmp_path / case["models_subdir"]
            if case.get("models_subdir")
            else None
        )
        reported_values = []
        for value in case.get("reported_subdirs", case.get("reported_paths", [])):
            if value.startswith("external/"):
                reported_values.append(tmp_path / value)
            else:
                reported_values.append(value)
        reported_folders = {case["folder"]: reported_values}
        monkeypatch.setattr(
            "app.comfy_runtime.os.access",
            lambda _path, _mode: True,
        )
        resolution = resolve_model_folder(
            RuntimeDescriptor(
                kind=runtime["kind"],
                url=runtime["url"],
                models_root=models_root,
                filesystem_authority=runtime.get(
                    "filesystem_authority",
                    "unknown",
                ),
                authorized_roots=authorized_roots,
            ),
            case["folder"],
            reported_folders=reported_folders,
        ).as_dict()

        assert resolution["installable"] is case["installable"], case["id"]
        assert resolution["reason_code"] == case["reason_code"], case["id"]
        assert (
            resolution["selected_path"] is not None
        ) is case["installable"], case["id"]
        if resolution["local_host"] is False:
            assert resolution["candidates"] == [], case["id"]


def test_mps_contract_pins_native_wheels_and_stock_nodes():
    contract = json.loads(
        (
            Path(__file__).parent
            / "fixtures"
            / "comfy_runtime_mps_contract.json"
        ).read_text(encoding="utf-8")
    )
    spec = MACOS_MPS_RUNTIME_SPEC.as_dict()

    assert spec["runtime_id"] == contract["runtime_id"]
    assert spec["platform_id"] == "darwin-arm64"
    assert spec["python_version"] == "3.12"
    assert spec["minimum_macos_version"] == "14.0"
    assert spec["comfyui"]["revision"] == (
        contract["pins"]["comfyui"]["revision"]
    )
    assert spec["custom_nodes"] == []
    assert spec["source_documents"] == contract["pins"]["source_documents"]
    assert spec["assumptions"] == contract["assumptions"]
    assert [
        (pin["name"], pin["version"], pin["platform"], pin["url"], pin["sha256"])
        for pin in spec["native_wheels"]
    ] == [
        (pin["name"], pin["version"], pin["platform"], pin["url"], pin["sha256"])
        for pin in contract["pins"]["native_wheels"]
    ]
    assert all(len(pin["sha256"]) == 64 for pin in spec["native_wheels"])


def test_mps_contract_fixture_freezes_public_plan_status_shape():
    fixture_path = (
        Path(__file__).parent
        / "fixtures"
        / "comfy_runtime_mps_contract.json"
    )
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))

    assert fixture["contract"] == "kiyora-comfy-runtime-plan-v1"
    assert set(fixture["states"]) == {
        "provisionable",
        "verified_mps",
        "blocked",
    }
    assert fixture["handoff"]["contract"].startswith("plan() performs no writes")
    assert fixture["handoff"]["fixture_scope"].startswith(
        "tested serialization subsets"
    )
    assert set(fixture["serialized_subsets"]) == {
        "plan_provisionable",
        "plan_reuse_managed",
        "plan_start_managed",
        "status_verified_mps",
        "status_blocked_renderer_cpu",
    }


@pytest.mark.asyncio
async def test_mps_plan_is_provisionable_before_torch_without_writes(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    _mps_host(monkeypatch, manager)
    monkeypatch.setattr(
        manager,
        "_probe_mps",
        lambda root=None: (_ for _ in ()).throw(
            AssertionError("plan must not probe torch")
        ),
    )

    async def unreachable(path):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(manager, "_http_json", unreachable)
    before = manager.managed_root.exists()

    plan = await manager.plan()
    data = plan.as_dict()

    assert data["state"] == "provisionable"
    assert data["runtime_id"] == "macos-arm64-mps"
    assert data["actions"] == ["install_managed"]
    assert data["preflight"]["ok"] is True
    assert data["platform"]["python_version"] == "3.12"
    assert data["existing_runtime"] is None
    fixture = json.loads(
        (
            Path(__file__).parent
            / "fixtures"
            / "comfy_runtime_mps_contract.json"
        ).read_text(encoding="utf-8")
    )
    assert data["contract"] == fixture["contract"]
    expected = fixture["serialized_subsets"]["plan_provisionable"]
    for key in (
        "contract",
        "runtime_id",
        "state",
        "actions",
        "existing_runtime",
    ):
        assert data[key] == expected[key]
    assert data["preflight"]["ok"] == expected["preflight"]["ok"]
    assert manager.runner.calls == []
    assert manager.managed_root.exists() is before


def _mps_python_host(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.comfy_runtime.platform.machine",
        lambda: "arm64",
    )
    monkeypatch.setattr(
        "app.comfy_runtime.platform.mac_ver",
        lambda: ("14.0.0", ("", "", ""), ""),
    )
    monkeypatch.setattr(
        "app.comfy_runtime.sys.platform",
        "darwin",
    )


@pytest.mark.asyncio
async def test_mps_python_uses_running_kiyora_312_without_path(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=MACOS_MPS_RUNTIME_SPEC,
        python_executable=None,
    )
    initial_python = manager.python_executable
    _mps_python_host(monkeypatch)
    monkeypatch.setattr(manager, "_uv_executable", lambda: "/usr/bin/uv")
    monkeypatch.setattr(
        manager,
        "_uv_python_find",
        lambda _uv, _version: (_ for _ in ()).throw(
            AssertionError("a verified earlier candidate must win")
        ),
    )
    monkeypatch.setattr(
        manager,
        "_python_interpreter_probe",
        lambda candidate: {
            "version": (3, 12),
            "machine": "arm64",
            "executable": candidate,
        },
    )

    async def unreachable(_path):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(manager, "_http_json", unreachable)
    plan = await manager.plan()

    assert plan.state == "provisionable"
    assert plan.platform["python_executable"] == sys.executable
    assert manager.python_executable == initial_python
    assert manager.runner.calls == []


@pytest.mark.asyncio
async def test_mps_python_skips_wrong_version_broken_and_wrong_arch_candidates(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=MACOS_MPS_RUNTIME_SPEC,
        python_executable=None,
    )
    initial_python = manager.python_executable
    _mps_python_host(monkeypatch)
    monkeypatch.setattr("app.comfy_runtime.sys.executable", "/kiyora/python3.14")
    monkeypatch.setattr(
        "app.comfy_runtime.shutil.which",
        lambda command: (
            "/bad/python3.12"
            if command == "python3.12"
            else "/usr/bin/uv"
            if command == "uv"
            else "/usr/bin/git"
        ),
    )
    monkeypatch.setattr(
        manager,
        "_uv_python_find",
        lambda _uv, _version: "/managed/uv/python3.12",
    )
    probes = {
        "/kiyora/python3.14": {
            "version": (3, 14),
            "machine": "arm64",
            "executable": "/kiyora/python3.14",
        },
        "/bad/python3.12": {
            "version": (3, 12),
            "machine": "x86_64",
            "executable": "/bad/python3.12",
        },
        "/opt/homebrew/bin/python3.12": {"error": "python_probe_failed"},
        "/managed/uv/python3.12": {
            "version": (3, 12),
            "machine": "arm64",
            "executable": "/managed/uv/python3.12",
        },
    }
    seen: list[str] = []

    def probe(candidate):
        seen.append(candidate)
        return probes[candidate]

    monkeypatch.setattr(manager, "_python_interpreter_probe", probe)

    async def unreachable(_path):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(manager, "_http_json", unreachable)
    plan = await manager.plan()

    assert plan.state == "provisionable"
    assert seen == [
        "/kiyora/python3.14",
        "/bad/python3.12",
        "/opt/homebrew/bin/python3.12",
        "/managed/uv/python3.12",
    ]
    assert manager.python_executable == initial_python


@pytest.mark.asyncio
async def test_mps_python_missing_with_uv_plans_download_without_writes(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=MACOS_MPS_RUNTIME_SPEC,
        python_executable=None,
    )
    _mps_python_host(monkeypatch)
    monkeypatch.setattr(manager, "_uv_executable", lambda: "/usr/bin/uv")
    monkeypatch.setattr(manager, "_uv_python_find", lambda _uv, _version: None)
    monkeypatch.setattr(
        manager,
        "_python_interpreter_probe",
        lambda _candidate: {"error": "python_probe_failed"},
    )

    async def unreachable(_path):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(manager, "_http_json", unreachable)
    plan = await manager.plan()

    assert plan.state == "provisionable"
    assert plan.actions == ("install_managed",)
    assert any(
        reason.code == "mps_python_uv_download_planned"
        and reason.blocking is False
        and "download it with uv" in reason.message
        for reason in plan.reasons
    )
    assert manager.runner.calls == []
    assert not manager.managed_root.exists()


@pytest.mark.parametrize(
    ("scenario", "expected_actions"),
    [
        ("start", ("start_managed",)),
        ("reuse", ("reuse_managed",)),
        ("external", ()),
    ],
)
@pytest.mark.asyncio
async def test_mps_uv_download_reason_is_only_kept_for_install(
    tmp_path,
    monkeypatch,
    scenario,
    expected_actions,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    preflight = RuntimePreflight(
        ok=True,
        available_bytes=1_000,
        required_bytes=1,
        reasons=(
            PreflightReason(
                "mps_python_uv_download_planned",
                False,
                "Setup will download Python 3.12 with uv.",
            ),
        ),
        python_probe={"error": "FileNotFoundError"},
    )
    monkeypatch.setattr(manager, "preflight", lambda: preflight)
    marker = {"ready": True}
    monkeypatch.setattr(
        manager,
        "_runtime_marker",
        lambda: None if scenario == "external" else marker,
    )
    monkeypatch.setattr(manager, "_managed_start_only_error", lambda _marker: None)
    monkeypatch.setattr(
        manager,
        "detect",
        lambda **_kwargs: _detection_for_scenario(manager, scenario),
    )

    plan = await manager.plan(
        managed_process_owned=scenario == "reuse",
    )
    payload = plan.as_dict()

    assert plan.actions == expected_actions
    assert "mps_python_uv_download_planned" not in {
        reason.code for reason in plan.reasons
    }
    assert "mps_python_uv_download_planned" not in {
        reason["code"] for reason in payload["preflight"]["reasons"]
    }


async def _detection_for_scenario(
    manager: ComfyRuntimeManager,
    scenario: str,
) -> RuntimeDetection:
    return RuntimeDetection(
        kind="adopted" if scenario == "external" else "managed",
        reachable=scenario in {"reuse", "external"},
        installed=scenario in {"start", "reuse"},
        url=manager.url,
        managed_root=(
            None if scenario == "external" else str(manager.managed_root)
        ),
        comfy_revision=None,
        custom_nodes=(),
        model_folders={},
        filesystem_authority="verified_local",
        renderer_devices=(),
    )


@pytest.mark.asyncio
async def test_mps_python_missing_without_uv_is_blocked(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=MACOS_MPS_RUNTIME_SPEC,
        python_executable=None,
    )
    _mps_python_host(monkeypatch)
    monkeypatch.setattr(manager, "_uv_executable", lambda: None)
    monkeypatch.setattr(
        manager,
        "_python_interpreter_probe",
        lambda _candidate: {"error": "FileNotFoundError"},
    )

    async def unreachable(_path):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(manager, "_http_json", unreachable)
    plan = await manager.plan()

    assert plan.state == "blocked"
    reason = next(
        reason for reason in plan.reasons if reason.code == "python_unavailable"
    )
    assert reason.detected is None
    assert "Kiyora can run on the current Python" in reason.message
    assert "nothing needs to be replaced" in reason.message.lower()


@pytest.mark.asyncio
async def test_mps_python_installed_after_manager_creation_is_found_on_next_plan(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=MACOS_MPS_RUNTIME_SPEC,
        python_executable=None,
    )
    _mps_python_host(monkeypatch)
    monkeypatch.setattr(manager, "_uv_executable", lambda: None)
    installed = False

    def probe(candidate):
        if not installed:
            return {"error": "FileNotFoundError"}
        return {
            "version": (3, 12),
            "machine": "arm64",
            "executable": candidate,
        }

    monkeypatch.setattr(manager, "_python_interpreter_probe", probe)

    async def unreachable(_path):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(manager, "_http_json", unreachable)
    first = await manager.plan()
    installed = True
    second = await manager.plan()

    assert first.state == "blocked"
    assert second.state == "provisionable"
    assert second.platform["python_version"] == "3.12"


def test_non_mps_python_selection_stays_on_sys_executable(tmp_path, monkeypatch):
    manager = manager_for(
        tmp_path,
        monkeypatch,
        spec=DEFAULT_RUNTIME_SPEC,
        python_executable=None,
    )
    monkeypatch.setattr(
        manager,
        "_resolve_mps_python",
        lambda: (_ for _ in ()).throw(AssertionError("not an MPS runtime")),
    )

    assert manager.python_executable == sys.executable
    assert manager.preflight().ok is True


@pytest.mark.asyncio
async def test_mps_plan_blocks_unsupported_host_before_commands(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    monkeypatch.setattr(
        manager,
        "_host_platform_probe",
        lambda: {
            "system": "darwin",
            "machine": "x86_64",
            "macos_version": (14, 0, 0),
        },
    )
    monkeypatch.setattr(
        manager,
        "_python_interpreter_probe",
        lambda candidate: {
            "version": (3, 12),
            "machine": "x86_64",
            "executable": candidate,
        },
    )

    async def unreachable(path):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(manager, "_http_json", unreachable)
    plan = await manager.plan()

    assert plan.state == "blocked"
    assert plan.actions == ()
    assert {
        "mps_architecture_unsupported",
        "mps_python_architecture_unsupported",
    } <= {reason.code for reason in plan.reasons}
    assert manager.runner.calls == []


@pytest.mark.asyncio
async def test_mps_plan_blocks_external_without_claiming_adoption(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    _mps_host(monkeypatch, manager)

    async def reachable(path):
        return (
            {"system": {"comfyui_version": "external"}}
            if path == "/system_stats"
            else {"folder_paths": {}}
        )

    monkeypatch.setattr(manager, "_http_json", reachable)
    plan = await manager.plan()
    status = await manager.runtime_status()

    assert plan.state == "blocked"
    assert plan.actions == ()
    assert status.state == "blocked"
    assert status.completion_ready is False
    assert {reason.code for reason in status.reasons} == {
        "mps_external_runtime_unverified"
    }
    assert manager.runner.calls == []


@pytest.mark.asyncio
async def test_mps_plan_reuses_owned_managed_runtime(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    _mps_host(monkeypatch, manager)
    monkeypatch.setattr(manager, "_probe_mps", lambda root=None: _verified_mps_probe())
    await manager.install()

    async def endpoint(path):
        if path == "/system_stats":
            return {
                "system": {"comfyui_version": "managed"},
                "devices": [{"type": "mps", "name": "Apple MPS"}],
            }
        return {"folder_paths": {}}

    monkeypatch.setattr(manager, "_http_json", endpoint)
    plan = await manager.plan(managed_process_owned=True)

    assert plan.state == "provisionable"
    assert plan.actions == ("reuse_managed",)
    assert plan.existing_runtime["kind"] == "managed"
    assert plan.existing_runtime["renderer_devices"] == [
        {"type": "mps", "name": "Apple MPS"}
    ]
    fixture = json.loads(
        (
            Path(__file__).parent
            / "fixtures"
            / "comfy_runtime_mps_contract.json"
        ).read_text(encoding="utf-8")
    )
    expected = fixture["serialized_subsets"]["plan_reuse_managed"]
    actual = plan.as_dict()
    for key in ("contract", "runtime_id", "state", "actions"):
        assert actual[key] == expected[key]


@pytest.mark.parametrize(
    ("reachable", "expected_action"),
    [
        (True, "reuse_managed"),
        (False, "start_managed"),
    ],
)
@pytest.mark.asyncio
async def test_mps_plan_offloads_managed_launch_validation(
    tmp_path,
    monkeypatch,
    reachable,
    expected_action,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    _mps_host(monkeypatch, manager)
    monkeypatch.setattr(manager, "_probe_mps", lambda root=None: _verified_mps_probe())
    await manager.install()

    async def endpoint(path):
        if not reachable:
            raise httpx.ConnectError("stopped")
        if path == "/system_stats":
            return {
                "system": {"comfyui_version": "managed"},
                "devices": [{"type": "mps", "name": "Apple MPS"}],
            }
        return {"folder_paths": {}}

    monkeypatch.setattr(manager, "_http_json", endpoint)
    loop_thread = threading.get_ident()
    started = threading.Event()
    finished = threading.Event()
    validation_threads: list[int] = []
    ticker_observed_worker: list[bool] = []

    def validate(marker):
        validation_threads.append(threading.get_ident())
        started.set()
        time.sleep(0.05)
        finished.set()
        return None

    async def observe_event_loop():
        assert await asyncio.to_thread(started.wait, 1)
        ticker_observed_worker.append(not finished.is_set())

    monkeypatch.setattr(manager, "_managed_start_only_error", validate)
    plan, _ = await asyncio.gather(
        manager.plan(managed_process_owned=reachable),
        observe_event_loop(),
    )

    assert plan.actions == (expected_action,)
    assert validation_threads and validation_threads[0] != loop_thread
    assert ticker_observed_worker == [True]


@pytest.mark.asyncio
async def test_mps_install_stages_exact_hash_pins_and_stock_nodes(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    _mps_host(monkeypatch, manager)
    monkeypatch.setattr(manager, "_probe_mps", lambda root=None: _verified_mps_probe())

    operation = await manager.install()

    assert operation.status == "ready"
    native_command = next(
        command
        for command, _cwd in manager.runner.calls
        if "native_wheels" in " ".join(command)
        or (
            len(command) > 2
            and command[1:3] == ("-m", "pip")
            and "--require-hashes" in command
        )
    )
    assert native_command[-1].endswith(".kiyora-mps-wheels.txt")
    requirements = (
        manager.managed_root / ".kiyora-mps-wheels.txt"
    ).read_text(encoding="utf-8")
    for pin in MACOS_MPS_RUNTIME_SPEC.native_wheels:
        assert pin.url in requirements
        assert f"--hash=sha256:{pin.sha256}" in requirements
    marker = json.loads(manager.marker_path.read_text(encoding="utf-8"))
    assert marker["custom_nodes"] == []
    assert marker["runtime_spec"] == MACOS_MPS_RUNTIME_SPEC.as_dict()


@pytest.mark.asyncio
async def test_mps_install_downloads_python_with_uv_before_venv(
    tmp_path,
    monkeypatch,
):
    installed = False

    class InstallUvRunner(FakeRunner):
        async def run(self, argv, *, cwd, operation):
            nonlocal installed
            await super().run(argv, cwd=cwd, operation=operation)
            if tuple(str(item) for item in argv) == (
                "/usr/bin/uv",
                "python",
                "install",
                "3.12",
            ):
                installed = True

    manager = manager_for(
        tmp_path,
        monkeypatch,
        runner=InstallUvRunner(),
        spec=MACOS_MPS_RUNTIME_SPEC,
        python_executable=None,
    )
    _mps_host(monkeypatch, manager)
    monkeypatch.setattr(manager, "_uv_executable", lambda: "/usr/bin/uv")
    monkeypatch.setattr(
        manager,
        "_uv_python_find",
        lambda _uv, _version: "/managed/uv/python3.12" if installed else None,
    )

    def probe(candidate):
        if (
            not installed
            or candidate != "/managed/uv/python3.12"
        ):
            return {"error": "FileNotFoundError"}
        return {
            "version": (3, 12),
            "machine": "arm64",
            "executable": "/managed/uv/python3.12",
        }

    monkeypatch.setattr(manager, "_python_interpreter_probe", probe)
    monkeypatch.setattr(manager, "_probe_mps", lambda root=None: _verified_mps_probe())

    async def unreachable(_path):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(manager, "_http_json", unreachable)
    plan = await manager.plan()
    assert manager.runner.calls == []
    assert plan.state == "provisionable"

    operation = await manager.install()

    commands = [command for command, _cwd in manager.runner.calls]
    uv_index = commands.index(
        ("/usr/bin/uv", "python", "install", "3.12")
    )
    venv_index = next(
        index
        for index, command in enumerate(commands)
        if len(command) > 2 and command[1:3] == ("-m", "venv")
    )
    assert uv_index < venv_index
    assert commands[venv_index][0] == "/managed/uv/python3.12"
    assert operation.status == "ready"


@pytest.mark.asyncio
async def test_overlapping_preflight_cannot_change_installed_venv_python(
    tmp_path,
    monkeypatch,
):
    installed = False
    uv_started = asyncio.Event()
    release_uv = asyncio.Event()
    overlap_probe_started = threading.Event()
    release_overlap_probe = threading.Event()
    venv_started = asyncio.Event()
    release_venv = asyncio.Event()

    class OverlapRunner(FakeRunner):
        async def run(self, argv, *, cwd, operation):
            command = tuple(str(item) for item in argv)
            if command == ("/usr/bin/uv", "python", "install", "3.12"):
                self.calls.append((command, Path(cwd)))
                operation.log("fake runner: uv")
                uv_started.set()
                await release_uv.wait()
                return
            if len(command) > 2 and command[1:3] == ("-m", "venv"):
                self.calls.append((command, Path(cwd)))
                operation.log("fake runner: venv")
                venv_started.set()
                await release_venv.wait()
                await super().run(argv, cwd=cwd, operation=operation)
                self.calls.pop()
                return
            await super().run(argv, cwd=cwd, operation=operation)

    manager = manager_for(
        tmp_path,
        monkeypatch,
        runner=OverlapRunner(),
        spec=MACOS_MPS_RUNTIME_SPEC,
        python_executable=None,
    )
    _mps_host(monkeypatch, manager)
    monkeypatch.setattr(manager, "_uv_executable", lambda: "/usr/bin/uv")
    monkeypatch.setattr(
        manager,
        "_uv_python_find",
        lambda _uv, _version: "/managed/uv/python3.12" if installed else None,
    )

    def probe(candidate):
        if candidate == "/managed/uv/python3.12" and installed:
            return {
                "version": (3, 12),
                "machine": "arm64",
                "executable": candidate,
            }
        if uv_started.is_set() and candidate == sys.executable:
            overlap_probe_started.set()
            release_overlap_probe.wait(2)
            return {
                "version": (3, 12),
                "machine": "arm64",
                "executable": "/overlapping/python3.12",
            }
        return {"error": "FileNotFoundError"}

    monkeypatch.setattr(manager, "_python_interpreter_probe", probe)
    monkeypatch.setattr(manager, "_probe_mps", lambda root=None: _verified_mps_probe())

    async def unreachable(_path):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(manager, "_http_json", unreachable)
    install_task = asyncio.create_task(manager.install())
    await asyncio.wait_for(uv_started.wait(), 1)
    preflight_task = asyncio.create_task(asyncio.to_thread(manager.preflight))
    assert await asyncio.to_thread(overlap_probe_started.wait, 1)
    installed = True
    release_uv.set()
    await asyncio.wait_for(venv_started.wait(), 1)

    release_overlap_probe.set()
    await preflight_task
    release_venv.set()
    await install_task

    venv_command = next(
        command
        for command, _cwd in manager.runner.calls
        if len(command) > 2 and command[1:3] == ("-m", "venv")
    )
    assert venv_command[0] == "/managed/uv/python3.12"
    assert manager.python_executable == sys.executable


@pytest.mark.parametrize("cancelled", [False, True])
@pytest.mark.asyncio
async def test_mps_uv_python_download_failure_and_cancel_clean_staging(
    tmp_path,
    monkeypatch,
    cancelled,
):
    from app.comfy_runtime import ComfyRuntimeCommandError

    class UvFailureRunner(FakeRunner):
        async def run(self, argv, *, cwd, operation):
            if tuple(str(item) for item in argv)[:3] == (
                "/usr/bin/uv",
                "python",
                "install",
            ):
                self.calls.append((tuple(str(item) for item in argv), Path(cwd)))
                operation.log("uv failed")
                if cancelled:
                    operation.cancel()
                    raise ComfyRuntimeCancelled("cancelled")
                raise ComfyRuntimeCommandError("uv failed")
            await super().run(argv, cwd=cwd, operation=operation)

    manager = manager_for(
        tmp_path,
        monkeypatch,
        runner=UvFailureRunner(),
        spec=MACOS_MPS_RUNTIME_SPEC,
        python_executable=None,
    )
    _mps_host(monkeypatch, manager)
    monkeypatch.setattr(manager, "_uv_executable", lambda: "/usr/bin/uv")
    monkeypatch.setattr(manager, "_uv_python_find", lambda _uv, _version: None)
    monkeypatch.setattr(
        manager,
        "_python_interpreter_probe",
        lambda _candidate: {"error": "FileNotFoundError"},
    )

    expected = ComfyRuntimeCancelled if cancelled else ComfyRuntimeCommandError
    with pytest.raises(expected) as caught:
        await manager.install()

    if not cancelled:
        assert "uv could not download Python 3.12" in str(caught.value)
    assert not manager.managed_root.exists()
    assert not list(manager.data_dir.glob(".comfyui.installing-*"))


@pytest.mark.asyncio
async def test_mps_install_refuses_unverified_probe_before_publication(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    _mps_host(monkeypatch, manager)
    monkeypatch.setattr(
        manager,
        "_probe_mps",
        lambda root=None: {
            "probe": "failed",
            "available": False,
            "built": False,
            "native_arm64": True,
            "device": None,
            "error": "mps_unavailable",
        },
    )

    with pytest.raises(ComfyRuntimeOwnershipError, match="MPS probe failed"):
        await manager.install()

    assert manager.managed_root.exists() is False
    assert not list(manager.data_dir.glob(".comfyui.installing-*"))


@pytest.mark.asyncio
async def test_mps_install_reports_probe_timeout_and_removes_staging(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    _mps_host(monkeypatch, manager)
    timeouts = []

    def run(argv, **kwargs):
        timeouts.append(kwargs["timeout"])
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    monkeypatch.setattr("app.comfy_runtime.subprocess.run", run)

    with pytest.raises(
        ComfyRuntimeOwnershipError,
        match=(
            "the graphics check did not finish within 120 seconds; "
            "close other apps and run setup again"
        ),
    ):
        await manager.install()

    assert timeouts == [MPS_PROBE_TIMEOUT_SECONDS]
    assert manager.managed_root.exists() is False
    assert not list(manager.data_dir.glob(".comfyui.installing-*"))


@pytest.mark.asyncio
async def test_mps_install_probe_keeps_event_loop_responsive(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    _mps_host(monkeypatch, manager)
    loop_thread = threading.get_ident()
    started = threading.Event()
    release = threading.Event()
    probe_threads = []

    def probe(root=None):
        probe_threads.append(threading.get_ident())
        if len(probe_threads) == 1:
            started.set()
            assert release.wait(2)
        return _verified_mps_probe()

    monkeypatch.setattr(manager, "_probe_mps", probe)
    install_task = asyncio.create_task(manager.install())
    assert await asyncio.to_thread(started.wait, 1)

    tick_finished = False

    async def tick():
        nonlocal tick_finished
        await asyncio.sleep(0.01)
        tick_finished = True

    ticker = asyncio.create_task(tick())
    await asyncio.wait_for(ticker, 0.5)
    assert tick_finished is True
    assert release.is_set() is False

    release.set()
    operation = await install_task

    assert operation.status == "ready"
    assert len(probe_threads) == 2
    assert all(thread_id != loop_thread for thread_id in probe_threads)


@pytest.mark.asyncio
async def test_mps_install_refuses_reachable_unmanaged_listener(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    _mps_host(monkeypatch, manager)

    async def endpoint(path):
        return (
            {"system": {"comfyui_version": "external"}}
            if path == "/system_stats"
            else {"folder_paths": {}}
        )

    monkeypatch.setattr(manager, "_http_json", endpoint)
    with pytest.raises(ComfyRuntimeOwnershipError, match="Adopt it instead"):
        await manager.install()

    assert manager.runner.calls == []
    assert not manager.managed_root.exists()


@pytest.mark.asyncio
async def test_mps_install_refuses_external_listener_with_stale_marker(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    _mps_host(monkeypatch, manager)
    monkeypatch.setattr(manager, "_probe_mps", lambda root=None: _verified_mps_probe())
    await manager.install()
    before = len(manager.runner.calls)

    async def endpoint(path):
        return {"system": {"comfyui_version": "external"}}

    monkeypatch.setattr(manager, "_http_json", endpoint)
    monkeypatch.setattr(manager, "_owned_runtime_active", lambda: False)

    with pytest.raises(ComfyRuntimeOwnershipError, match="external process"):
        await manager.install()

    assert len(manager.runner.calls) == before


@pytest.mark.asyncio
async def test_mps_cancel_at_native_wheel_step_cleans_staging(
    tmp_path,
    monkeypatch,
):
    class CancelAfterNativeWheels(FakeRunner):
        async def run(self, argv, *, cwd, operation):
            await super().run(argv, cwd=cwd, operation=operation)
            if "--require-hashes" in tuple(str(item) for item in argv):
                operation.cancel()

    manager = manager_for(
        tmp_path,
        monkeypatch,
        runner=CancelAfterNativeWheels(),
        spec=MACOS_MPS_RUNTIME_SPEC,
    )
    _mps_host(monkeypatch, manager)
    operation = RuntimeOperation("install")

    with pytest.raises(ComfyRuntimeCancelled):
        await manager.install(operation=operation)

    assert operation.status == "cancelled"
    assert not manager.managed_root.exists()
    assert not list(manager.data_dir.glob(".comfyui.installing-*"))


@pytest.mark.asyncio
async def test_mps_repair_reuses_exact_wheels_and_preserves_contents(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    _mps_host(monkeypatch, manager)
    probe_calls = []

    def probe(root=None):
        probe_calls.append(Path(root) if root is not None else manager.managed_root)
        return _verified_mps_probe()

    monkeypatch.setattr(manager, "_probe_mps", probe)
    await manager.install()
    retained = manager.managed_root / "saved-result.png"
    retained.write_bytes(b"keep")

    operation = await manager.repair()

    assert operation.status == "ready"
    assert retained.read_bytes() == b"keep"
    assert sum(
        "--require-hashes" in command
        for command, _cwd in manager.runner.calls
    ) == 2
    assert len(probe_calls) == 4
    assert sum(path == manager.managed_root for path in probe_calls) == 2


@pytest.mark.asyncio
async def test_mps_plan_uses_stopped_owned_install_without_reinstall(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    _mps_host(monkeypatch, manager)
    monkeypatch.setattr(manager, "_probe_mps", lambda root=None: _verified_mps_probe())
    await manager.install()
    calls_before = len(manager.runner.calls)

    async def unreachable(path):
        raise httpx.ConnectError("stopped")

    monkeypatch.setattr(manager, "_http_json", unreachable)
    plan = await manager.plan(managed_process_owned=False)

    assert plan.state == "provisionable"
    assert plan.actions == ("start_managed",)
    assert plan.existing_runtime["installed"] is True
    assert plan.existing_runtime["reachable"] is False
    assert "mps_managed_runtime_reuse" in {
        reason.code for reason in plan.reasons
    }
    assert len(manager.runner.calls) == calls_before
    command = manager.start_command()
    assert command is not None
    assert command[0][0] == str(manager.python_path)
    assert len(manager.runner.calls) == calls_before


@pytest.mark.asyncio
async def test_mps_plan_blocks_spec_mismatch_instead_of_starting(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    _mps_host(monkeypatch, manager)
    monkeypatch.setattr(manager, "_probe_mps", lambda root=None: _verified_mps_probe())
    await manager.install()
    marker = json.loads(manager.marker_path.read_text(encoding="utf-8"))
    marker.pop("runtime_spec")
    manager.marker_path.write_text(json.dumps(marker), encoding="utf-8")

    async def unreachable(path):
        raise httpx.ConnectError("stopped")

    monkeypatch.setattr(manager, "_http_json", unreachable)
    plan = await manager.plan(managed_process_owned=False)

    assert plan.state == "blocked"
    assert plan.actions == ()
    assert {reason.code for reason in plan.reasons} >= {
        "mps_managed_runtime_repair_required"
    }
    with pytest.raises(ComfyRuntimeOwnershipError, match="pinned runtime"):
        manager.start_command()


@pytest.mark.asyncio
async def test_mps_plan_blocks_missing_interpreter_instead_of_starting(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    _mps_host(monkeypatch, manager)
    monkeypatch.setattr(manager, "_probe_mps", lambda root=None: _verified_mps_probe())
    await manager.install()
    manager.python_path.unlink()

    async def unreachable(path):
        raise httpx.ConnectError("stopped")

    monkeypatch.setattr(manager, "_http_json", unreachable)
    plan = await manager.plan(managed_process_owned=False)

    assert plan.state == "blocked"
    assert plan.actions == ()
    assert any(
        reason.code == "mps_managed_runtime_repair_required"
        for reason in plan.reasons
    )
    with pytest.raises(
        ComfyRuntimeOwnershipError,
        match=r"interpreter|environment",
    ):
        manager.start_command()


@pytest.mark.asyncio
async def test_mps_status_requires_probe_and_ready_endpoint(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    _mps_host(monkeypatch, manager)
    probe = _verified_mps_probe()
    monkeypatch.setattr(manager, "_probe_mps", lambda root=None: probe)
    await manager.install()

    async def endpoint(path):
        return (
            {
                "system": {"comfyui_version": "managed"},
                "devices": [{"type": "mps", "name": "Apple MPS"}],
            }
            if path == "/system_stats"
            else {"folder_paths": {}}
        )

    monkeypatch.setattr(manager, "_http_json", endpoint)
    status = await manager.runtime_status(managed_process_owned=True)

    assert status.state == "verified_mps"
    assert status.completion_ready is True
    assert status.endpoint == {
        "url": manager.url,
        "ready": True,
    }
    assert status.mps["device"] == "mps:0"
    assert status.mps["native_arm64"] is True
    fixture = json.loads(
        (
            Path(__file__).parent
            / "fixtures"
            / "comfy_runtime_mps_contract.json"
        ).read_text(encoding="utf-8")
    )
    expected = fixture["serialized_subsets"]["status_verified_mps"]
    actual = status.as_dict()
    for key in (
        "contract",
        "runtime_id",
        "state",
        "kind",
        "completion_ready",
        "reasons",
    ):
        assert actual[key] == expected[key]
    assert actual["endpoint"]["ready"] == expected["endpoint"]["ready"]
    for key, value in expected["mps"].items():
        assert actual["mps"][key] == value


@pytest.mark.asyncio
async def test_mps_status_does_not_claim_managed_endpoint_without_process_ownership(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    _mps_host(monkeypatch, manager)
    monkeypatch.setattr(manager, "_probe_mps", lambda root=None: _verified_mps_probe())
    await manager.install()

    async def endpoint(path):
        return (
            {
                "system": {"comfyui_version": "possibly-external"},
                "devices": [{"type": "mps", "name": "Apple MPS"}],
            }
            if path == "/system_stats"
            else {"folder_paths": {}}
        )

    monkeypatch.setattr(manager, "_http_json", endpoint)
    status = await manager.runtime_status(managed_process_owned=False)

    assert status.state == "blocked"
    assert status.completion_ready is False
    assert {reason.code for reason in status.reasons} == {
        "mps_managed_process_unverified"
    }


@pytest.mark.asyncio
async def test_mps_status_rejects_cpu_fallback_or_unready_endpoint(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    _mps_host(monkeypatch, manager)
    monkeypatch.setattr(manager, "_probe_mps", lambda root=None: _verified_mps_probe())
    await manager.install()

    async def unreachable(path):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(manager, "_http_json", unreachable)
    unready = await manager.runtime_status(managed_process_owned=True)
    assert unready.state == "provisionable", unready.reasons
    assert unready.completion_ready is False
    assert {reason.code for reason in unready.reasons} == {
        "mps_endpoint_unready"
    }

    fallback = {
        **_verified_mps_probe(),
        "probe": "verified",
        "available": True,
        "built": True,
        "device": "cpu",
        "error": None,
    }
    monkeypatch.setattr(manager, "_probe_mps", lambda root=None: fallback)
    async def endpoint(path):
        return (
            {
                "system": {"comfyui_version": "managed"},
                "devices": [{"type": "mps", "name": "Apple MPS"}],
            }
            if path == "/system_stats"
            else {"folder_paths": {}}
        )
    monkeypatch.setattr(manager, "_http_json", endpoint)
    blocked = await manager.runtime_status(managed_process_owned=True)
    assert blocked.state == "blocked"
    assert blocked.mps["device"] == "cpu"
    assert {reason.code for reason in blocked.reasons} == {
        "mps_probe_failed"
    }


@pytest.mark.asyncio
async def test_mps_status_rejects_comfy_cpu_renderer_evidence(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    _mps_host(monkeypatch, manager)
    monkeypatch.setattr(manager, "_probe_mps", lambda root=None: _verified_mps_probe())
    await manager.install()

    async def endpoint(path):
        if path == "/system_stats":
            return {
                "system": {"comfyui_version": "managed"},
                "devices": [{"type": "cpu", "name": "cpu"}],
            }
        return {"folder_paths": {}}

    monkeypatch.setattr(manager, "_http_json", endpoint)
    blocked = await manager.runtime_status(managed_process_owned=True)

    assert blocked.state == "blocked"
    assert blocked.completion_ready is False
    assert blocked.endpoint["ready"] is True
    assert {reason.code for reason in blocked.reasons} == {
        "mps_renderer_device_mismatch"
    }
    fixture = json.loads(
        (
            Path(__file__).parent
            / "fixtures"
            / "comfy_runtime_mps_contract.json"
        ).read_text(encoding="utf-8")
    )
    actual = blocked.as_dict()
    expected = fixture["serialized_subsets"]["status_blocked_renderer_cpu"]
    for key in (
        "contract",
        "runtime_id",
        "state",
        "kind",
        "completion_ready",
    ):
        assert actual[key] == expected[key]
    assert actual["endpoint"]["ready"] == expected["endpoint"]["ready"]
    assert [item["code"] for item in actual["reasons"]] == expected["reason_codes"]


@pytest.mark.asyncio
async def test_runtime_status_uses_plan_observation_once(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    _mps_host(monkeypatch, manager)
    monkeypatch.setattr(manager, "_probe_mps", lambda root=None: _verified_mps_probe())
    await manager.install()
    calls = 0

    async def endpoint(path):
        nonlocal calls
        if path == "/system_stats":
            calls += 1
            return {
                "system": {"comfyui_version": "managed"},
                "devices": [{"type": "mps", "name": "Apple MPS"}],
            }
        return {"folder_paths": {}}

    monkeypatch.setattr(manager, "_http_json", endpoint)
    status = await manager.runtime_status(managed_process_owned=True)

    assert status.state == "verified_mps"
    assert calls == 1


@pytest.mark.asyncio
async def test_mps_status_rejects_missing_comfy_device_evidence(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    _mps_host(monkeypatch, manager)
    monkeypatch.setattr(manager, "_probe_mps", lambda root=None: _verified_mps_probe())
    await manager.install()

    async def endpoint(path):
        return (
            {"system": {"comfyui_version": "managed"}}
            if path == "/system_stats"
            else {"folder_paths": {}}
        )

    monkeypatch.setattr(manager, "_http_json", endpoint)
    blocked = await manager.runtime_status(managed_process_owned=True)

    assert blocked.state == "blocked"
    assert {reason.code for reason in blocked.reasons} == {
        "mps_renderer_device_unverified"
    }


def test_native_mps_probe_requires_exact_package_pins_and_real_mps(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    executable = manager.managed_root / ".venv" / "bin" / "python"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"python")

    calls = []
    payload = {
        **_verified_mps_probe(),
        "torch_version": "2.10.0",
    }

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(payload),
            stderr="",
        )

    monkeypatch.setattr("app.comfy_runtime.subprocess.run", run)
    probe = manager._probe_mps()

    assert probe["probe"] == "failed"
    assert probe["expected_versions"]["torch"] == "2.11.0"
    assert probe["observed_versions"]["torch"] == "2.10.0"
    script = calls[0][0][3]
    assert "torch.device('mps')" in script
    assert "torch.ones(1" in script


@pytest.mark.asyncio
async def test_default_cuda_spec_commands_are_unchanged(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch)
    operation = await manager.install()

    assert operation.status == "ready"
    commands = [" ".join(command) for command, _cwd in manager.runner.calls]
    assert not any("--require-hashes" in command for command in commands)
    assert not (
        manager.managed_root / ".kiyora-mps-wheels.txt"
    ).exists()
    marker = json.loads(manager.marker_path.read_text(encoding="utf-8"))
    assert "runtime_spec" not in marker


def test_managed_and_adopted_writability_are_checked_without_probing(
    tmp_path,
    monkeypatch,
):
    models_root = tmp_path / "models"
    descriptor = RuntimeDescriptor(
        kind="managed",
        url="http://127.0.0.1:8188",
        models_root=models_root,
        filesystem_authority="verified_local",
    )
    checked = []
    monkeypatch.setattr(
        "app.comfy_runtime.os.access",
        lambda path, mode: checked.append((Path(path), mode)) or False,
    )

    resolution = resolve_model_folder(descriptor, "checkpoints")

    assert resolution.installable is False
    assert resolution.reason_code == "not_writable"
    assert len(checked) == 1


@pytest.mark.parametrize(
    "folder",
    ["", ".", "..", "models/checkpoints", r"models\checkpoints", "C:checkpoints", "bad\x00id"],
)
def test_folder_id_must_be_canonical_single_component(tmp_path, folder):
    descriptor = RuntimeDescriptor(
        kind="managed",
        url="http://127.0.0.1:8188",
        models_root=tmp_path / "models",
        filesystem_authority="verified_local",
    )

    with pytest.raises(ValueError, match="single ComfyUI model folder"):
        resolve_model_folder(descriptor, folder)


def test_managed_resolution_rejects_escaped_symlink(tmp_path, monkeypatch):
    models_root = tmp_path / "models"
    models_root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    escaped = models_root / "vae"
    escaped.symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr("app.comfy_runtime.os.access", lambda _path, _mode: True)
    descriptor = RuntimeDescriptor(
        kind="managed",
        url="http://127.0.0.1:8188",
        models_root=models_root,
        filesystem_authority="verified_local",
    )

    escaped_result = resolve_model_folder(descriptor, "vae")

    assert escaped_result.reason_code == "unsafe_path"
    assert escaped_result.candidates[0].reason_code == "outside_authority"


def test_adopted_rejects_file_path_inside_authority(tmp_path, monkeypatch):
    models_root = tmp_path / "models"
    models_root.mkdir()
    file_path = models_root / "clip"
    file_path.write_text("file", encoding="utf-8")
    monkeypatch.setattr("app.comfy_runtime.os.access", lambda _path, _mode: True)
    descriptor = RuntimeDescriptor(
        kind="adopted",
        url="http://127.0.0.1:8188",
        filesystem_authority="verified_local",
        authorized_roots=(models_root,),
    )

    result = resolve_model_folder(
        descriptor,
        "clip",
        reported_folders={"clip": [file_path]},
    )

    assert result.installable is False
    assert result.candidates[0].reason_code == "path_unavailable"


def test_adopted_resolution_skips_candidate_when_stat_fails(tmp_path, monkeypatch):
    models = tmp_path / "models"
    blocked = models / "blocked"
    blocked.mkdir(parents=True)
    checkpoints = models / "checkpoints"
    checkpoints.mkdir()
    unreadable = blocked / "checkpoints"
    descriptor = RuntimeDescriptor(
        kind="adopted",
        url="http://127.0.0.1:8188",
        filesystem_authority="verified_local",
        authorized_roots=(models,),
    )
    original_exists = Path.exists

    def exists(path):
        if path == unreadable:
            raise PermissionError(13, "Permission denied", str(path))
        return original_exists(path)

    monkeypatch.setattr(Path, "exists", exists)
    monkeypatch.setattr(
        "app.comfy_runtime.os.access",
        lambda path, _mode: Path(path) != blocked,
    )

    result = resolve_model_folder(
        descriptor,
        "checkpoints",
        reported_folders={"checkpoints": [unreadable, checkpoints]},
    )

    assert result.installable is True
    assert result.selected_path == str(checkpoints.resolve())
    assert result.candidates[0].reason_code == "path_unavailable"


def test_adopted_resolution_skips_candidate_when_directory_check_fails(
    tmp_path,
    monkeypatch,
):
    models = tmp_path / "models"
    blocked = models / "blocked"
    blocked.mkdir(parents=True)
    checkpoints = models / "checkpoints"
    checkpoints.mkdir()
    unreadable = blocked / "checkpoints"
    descriptor = RuntimeDescriptor(
        kind="adopted",
        url="http://127.0.0.1:8188",
        filesystem_authority="verified_local",
        authorized_roots=(models,),
    )
    original_is_dir = Path.is_dir

    def is_dir(path):
        if path == blocked:
            raise PermissionError(13, "Permission denied", str(path))
        return original_is_dir(path)

    monkeypatch.setattr(Path, "is_dir", is_dir)
    monkeypatch.setattr("app.comfy_runtime.os.access", lambda _path, _mode: True)

    result = resolve_model_folder(
        descriptor,
        "checkpoints",
        reported_folders={"checkpoints": [unreadable, checkpoints]},
    )

    assert result.installable is True
    assert result.selected_path == str(checkpoints.resolve())
    assert result.candidates[0].reason_code == "path_unavailable"


class FakeRunner:
    def __init__(self, *, cancel: bool = False, fail: bool = False):
        self.calls: list[tuple[tuple[str, ...], Path]] = []
        self.cancel = cancel
        self.fail = fail

    async def run(self, argv, *, cwd, operation):
        command = tuple(str(item) for item in argv)
        self.calls.append((command, Path(cwd)))
        operation.log("fake runner: " + Path(command[0]).name)
        if self.cancel:
            operation.cancel()
            raise ComfyRuntimeCancelled("cancelled")
        if self.fail:
            from app.comfy_runtime import ComfyRuntimeCommandError

            raise ComfyRuntimeCommandError("failed")
        if command[:2] == ("git", "init"):
            (Path(cwd) / ".git").mkdir()
        if command[:2] == ("git", "checkout"):
            (Path(cwd) / ".git" / "KIYORA_TEST_REVISION").write_text(
                command[-1],
                encoding="utf-8",
            )
            if Path(cwd).name.startswith(".comfyui.") or Path(cwd).name == "comfyui":
                (Path(cwd) / "main.py").write_text("", encoding="utf-8")
                (Path(cwd) / "requirements.txt").write_text("", encoding="utf-8")
        if len(command) > 3 and command[1:3] == ("-m", "venv"):
            environment = Path(command[3])
            python = (
                environment / "Scripts" / "python.exe"
                if sys.platform == "win32"
                else environment / "bin" / "python"
            )
            python.parent.mkdir(parents=True, exist_ok=True)
            python.write_text("", encoding="utf-8")
            (environment / "pyvenv.cfg").write_text("home = test\n", encoding="utf-8")
            site = (
                environment / "Lib" / "site-packages"
                if sys.platform == "win32"
                else environment / "lib" / "python3.14" / "site-packages"
            )
            site.mkdir(parents=True, exist_ok=True)


def manager_for(
    tmp_path,
    monkeypatch,
    *,
    runner: FakeRunner | None = None,
    url: str = "http://127.0.0.1:8188",
    models_root: Path | None = None,
    input_dir: Path | None = None,
    spec=DEFAULT_RUNTIME_SPEC,
    python_executable: str | None = sys.executable,
) -> ComfyRuntimeManager:
    from app import comfy_runtime

    monkeypatch.setattr(comfy_runtime.shutil, "which", lambda command: "/usr/bin/git")
    monkeypatch.setattr(
        comfy_runtime.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(free=10 * 1024 * 1024 * 1024),
    )
    data = tmp_path / "data"
    state = tmp_path / "state"
    manager = ComfyRuntimeManager(
        url=url,
        data_dir=data,
        state_dir=state,
        models_root=models_root or data / "models",
        input_dir=input_dir or data / "input",
        spec=spec,
        runner=runner or FakeRunner(),
        python_executable=python_executable,
    )
    monkeypatch.setattr(manager, "_driver_cuda_version", lambda: None)
    monkeypatch.setattr(
        manager,
        "_git_revision",
        lambda root: (
            (Path(root) / ".git" / "KIYORA_TEST_REVISION").read_text(encoding="utf-8")
            if (Path(root) / ".git" / "KIYORA_TEST_REVISION").is_file()
            else None
        ),
    )
    return manager


def _mps_host(monkeypatch, manager: ComfyRuntimeManager):
    monkeypatch.setattr(
        manager,
        "_host_platform_probe",
        lambda: {
            "system": "darwin",
            "machine": "arm64",
            "macos_version": (14, 0, 0),
        },
    )
    monkeypatch.setattr(
        manager,
        "_python_interpreter_probe",
        lambda candidate: {
            "version": (3, 12),
            "machine": "arm64",
            "executable": candidate,
        },
    )


def test_mps_venv_accepts_uv_python_through_symlinked_install_directory(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    actual = tmp_path / "uv" / "cpython-3.12.9" / "bin"
    actual.mkdir(parents=True)
    target = actual / "python3.12"
    target.write_text("", encoding="utf-8")
    linked = tmp_path / "uv" / "current"
    linked.symlink_to(actual.parent, target_is_directory=True)
    environment = manager.managed_root / ".venv"
    executable = environment / "bin" / "python"
    executable.parent.mkdir(parents=True)
    executable.symlink_to(linked / "bin" / "python3.12")
    (environment / "pyvenv.cfg").write_text(
        f"home = {linked / 'bin'}\n",
        encoding="utf-8",
    )
    site = environment / "lib" / "python3.12" / "site-packages"
    site.mkdir(parents=True)

    assert manager._venv_interpreter_valid() is True
    assert manager._venv_write_targets_valid() is True


def test_mps_venv_accepts_homebrew_framework_interpreter(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, spec=MACOS_MPS_RUNTIME_SPEC)
    cellar = (
        tmp_path
        / "Cellar"
        / "python@3.12"
        / "3.12.3"
        / "Frameworks"
        / "Python.framework"
        / "Versions"
        / "3.12"
        / "bin"
    )
    cellar.mkdir(parents=True)
    framework_python = cellar / "python3.12"
    framework_python.write_text("", encoding="utf-8")
    home = tmp_path / "opt" / "python@3.12" / "bin"
    home.mkdir(parents=True)
    (home / "python3.12").symlink_to(framework_python)
    environment = manager.managed_root / ".venv"
    executable = environment / "bin" / "python"
    executable.parent.mkdir(parents=True)
    executable.symlink_to(home / "python3.12")
    (environment / "pyvenv.cfg").write_text(
        f"home = {home}\n",
        encoding="utf-8",
    )
    site = environment / "lib" / "python3.12" / "site-packages"
    site.mkdir(parents=True)

    assert manager._venv_interpreter_valid() is True
    assert manager._venv_write_targets_valid() is True

    foreign = tmp_path / "foreign" / "python3.12"
    foreign.parent.mkdir()
    foreign.write_text("", encoding="utf-8")
    executable.unlink()
    executable.symlink_to(foreign)

    assert manager._venv_interpreter_valid() is False


def _verified_mps_probe() -> dict:
    return {
        "probe": "verified",
        "available": True,
        "built": True,
        "native_arm64": True,
        "device": "mps:0",
        "torch_version": "2.11.0",
        "vision_version": "0.26.0",
        "audio_version": "2.11.0",
        "python_version": "3.12",
        "error": None,
    }


@pytest.mark.asyncio
async def test_detect_and_adopt_external_runtime_without_claiming_it(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch)
    external = tmp_path / "external" / "models"
    external.mkdir(parents=True)
    (external / "sentinel").write_text("external", encoding="utf-8")

    async def http_json(path):
        if path == "/system_stats":
            return {"system": {"comfyui_version": "external"}}
        return {"folder_paths": {"checkpoints": [[str(external)], False]}}

    monkeypatch.setattr(manager, "_http_json", http_json)

    detection = await manager.detect()
    adopted = await manager.adopt(authorized_roots=(external,))

    assert detection.kind == "adopted"
    assert detection.reachable is True
    assert detection.filesystem_authority == "unknown"
    assert adopted.filesystem_authority == "verified_local"
    assert manager.marker_path.exists() is False
    assert (external / "sentinel").read_text(encoding="utf-8") == "external"
    assert not (external / ".kiyora-comfy-runtime.json").exists()


@pytest.mark.asyncio
async def test_detect_authorizes_configured_local_models_root_for_reported_folders(
    tmp_path,
    monkeypatch,
):
    models = tmp_path / "models"
    checkpoints = models / "checkpoints"
    checkpoints.mkdir(parents=True)
    manager = manager_for(tmp_path, monkeypatch, models_root=models)

    async def http_json(path):
        if path == "/system_stats":
            return {"system": {"comfyui_version": "external"}}
        return {"folder_paths": {"checkpoints": [[str(checkpoints)], False]}}

    monkeypatch.setattr(manager, "_http_json", http_json)

    detection = await manager.detect()

    assert detection.kind == "adopted"
    assert detection.filesystem_authority == "verified_local"
    assert manager.authorized_adopted_roots == (models.resolve(),)
    resolution = resolve_model_folder(
        detection.descriptor(manager),
        "checkpoints",
        reported_folders=detection.model_folders,
    )
    assert resolution.installable is True
    assert resolution.reason_code == "ready"


@pytest.mark.asyncio
async def test_detect_skips_stale_reported_symlink_loop_and_keeps_valid_folder(
    tmp_path,
    monkeypatch,
):
    models = tmp_path / "models"
    checkpoints = models / "checkpoints"
    checkpoints.mkdir(parents=True)
    stale = tmp_path / "stale-extra"
    os.symlink(stale, stale)
    manager = manager_for(tmp_path, monkeypatch, models_root=models)

    async def http_json(path):
        if path == "/system_stats":
            return {"system": {"comfyui_version": "external"}}
        return {
            "folder_paths": {
                "extra": [[str(stale)]],
                "checkpoints": [[str(checkpoints)]],
            }
        }

    monkeypatch.setattr(manager, "_http_json", http_json)

    detection = await manager.detect()

    assert detection.kind == "adopted"
    assert detection.filesystem_authority == "verified_local"
    assert manager.authorized_adopted_roots == (models.resolve(),)
    resolution = resolve_model_folder(
        detection.descriptor(manager),
        "checkpoints",
        reported_folders={
            "checkpoints": [stale, checkpoints],
        },
    )
    assert resolution.installable is True
    assert resolution.selected_path == str(checkpoints.resolve())


@pytest.mark.asyncio
async def test_detect_does_not_claim_managed_install_for_unowned_endpoint(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch)
    await manager.install()

    async def http_json(_path):
        return {}

    monkeypatch.setattr(manager, "_http_json", http_json)

    external_detection = await manager.detect(managed_process_owned=False)
    managed_detection = await manager.detect(managed_process_owned=True)

    assert external_detection.kind == "adopted"
    assert managed_detection.kind == "managed"
    assert managed_detection.filesystem_authority == "verified_local"


@pytest.mark.asyncio
async def test_remote_comfyui_cannot_receive_filesystem_authority(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch)
    manager.url = "https://gpu.example.test:8188"
    local = tmp_path / "local"
    local.mkdir()

    async def http_json(_path):
        return {}

    monkeypatch.setattr(manager, "_http_json", http_json)

    with pytest.raises(ComfyRuntimeOwnershipError):
        await manager.adopt(authorized_roots=(local,))


@pytest.mark.asyncio
async def test_adopted_authority_does_not_cross_endpoint_or_relative_state(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch)
    local = tmp_path / "external"
    local.mkdir()

    async def http_json(_path):
        return {}

    monkeypatch.setattr(manager, "_http_json", http_json)
    await manager.adopt(authorized_roots=(local,))
    manager.url = "http://127.0.0.1:8199"

    changed_endpoint = await manager.detect()

    assert changed_endpoint.kind == "adopted"
    assert changed_endpoint.filesystem_authority == "unknown"
    assert manager.authorized_adopted_roots == ()
    changed_descriptor = changed_endpoint.descriptor(manager)
    assert (
        resolve_model_folder(
            changed_descriptor,
            "checkpoints",
            reported_folders={"checkpoints": [local / "checkpoints"]},
        ).reason_code
        == "filesystem_authority_unknown"
    )

    state = json.loads(manager.state_path.read_text(encoding="utf-8"))
    state["endpoint"] = "http://127.0.0.1:8199"
    state["authorized_roots"] = ["relative/models"]
    manager.state_path.write_text(json.dumps(state), encoding="utf-8")
    relative_state = await manager.detect()
    assert relative_state.filesystem_authority == "unknown"
    assert manager.authorized_adopted_roots == ()


def test_endpoint_identity_preserves_proxy_prefix_and_normalizes_slash():
    assert endpoint_identity("http://Example.test:8188/comfy/") == (
        endpoint_identity("http://example.test:8188/comfy")
    )
    assert endpoint_identity("http://example.test:8188/comfy") != (
        endpoint_identity("http://example.test:8188/other")
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://user:secret@example.test:8188/comfy",
        "http://example.test:8188/comfy?token=secret",
        "http://example.test:8188/comfy#secret",
    ],
)
def test_endpoint_identity_rejects_credentials_and_url_suffix_data(url):
    with pytest.raises(Exception, match="must not contain"):
        endpoint_identity(url)


@pytest.mark.asyncio
async def test_adopted_authority_does_not_cross_proxy_base_path(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch)
    manager.url = "http://127.0.0.1:8188/comfy-a/"
    local = tmp_path / "external"
    local.mkdir()

    async def http_json(_path):
        return {}

    monkeypatch.setattr(manager, "_http_json", http_json)
    await manager.adopt(authorized_roots=(local,))
    assert "secret" not in manager.state_path.read_text(encoding="utf-8")
    manager.url = "http://127.0.0.1:8188/comfy-b"

    result = await manager.detect()

    assert result.filesystem_authority == "unknown"
    assert manager.authorized_adopted_roots == ()


def test_preflight_blocks_unmanaged_path_and_insufficient_disk(tmp_path, monkeypatch):
    manager = manager_for(tmp_path, monkeypatch)
    manager.managed_root.mkdir(parents=True)
    (manager.managed_root / "external.txt").write_text("owned elsewhere", encoding="utf-8")
    monkeypatch.setattr(
        "app.comfy_runtime.shutil.disk_usage",
        lambda _path: SimpleNamespace(free=1024),
    )

    preflight = manager.preflight(required_bytes=4096)

    assert preflight.ok is False
    assert {
        "unmanaged_runtime_path",
        "insufficient_runtime_disk",
    } <= {reason.code for reason in preflight.reasons}


@pytest.mark.asyncio
async def test_repair_preserves_retained_roots_inside_managed_tree(
    tmp_path,
    monkeypatch,
):
    runner = FakeRunner()
    manager = manager_for(tmp_path, monkeypatch, runner=runner)
    await manager.install()
    managed_models = manager.managed_root / "models"
    managed_input = manager.managed_root / "input"
    managed_models.mkdir()
    managed_input.mkdir()
    (managed_models / "sentinel").write_bytes(b"model")
    (managed_input / "sentinel").write_bytes(b"input")
    manager = manager_for(
        tmp_path,
        monkeypatch,
        runner=runner,
        models_root=managed_models,
        input_dir=managed_input,
    )

    operation = await manager.update()

    assert operation.status == "ready"
    assert (managed_models / "sentinel").read_bytes() == b"model"
    assert (managed_input / "sentinel").read_bytes() == b"input"


@pytest.mark.asyncio
async def test_repair_preserves_config_provenance_and_application_data(
    tmp_path,
    monkeypatch,
):
    original = manager_for(tmp_path, monkeypatch)
    await original.install()
    external_models = tmp_path / "external-models"
    external_models.mkdir()
    sentinel = external_models / "sentinel"
    sentinel.write_bytes(b"model")
    alias = original.managed_root / "models-alias"
    alias.symlink_to(external_models, target_is_directory=True)
    output_dir = original.managed_root / "saved-results"
    output_dir.mkdir()
    output_sentinel = output_dir / "job.png"
    output_sentinel.write_bytes(b"output")
    unclassified = original.managed_root / "user-notes"
    unclassified.mkdir()
    (unclassified / "keep.txt").write_bytes(b"notes")
    old_hook = original.managed_root / ".git" / "hooks"
    old_hook.mkdir()
    (old_hook / "pre-checkout").write_text("old hook", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(
        "KIYORA_MODELS_DIR",
        "data/comfyui/models-alias",
    )
    provenance_before = config._PATH_PROVENANCE["KIYORA_MODELS_DIR"]
    monkeypatch.setitem(
        config._PATH_PROVENANCE,
        "KIYORA_MODELS_DIR",
        provenance_before,
    )
    configured_models = config._path(
        "KIYORA_MODELS_DIR",
        ("models", "directory"),
        default=tmp_path / "unused-models",
    )
    monkeypatch.setattr(config, "OUTPUT_DIR", output_dir)

    aliased = manager_for(
        tmp_path,
        monkeypatch,
        runner=original.runner,
        models_root=configured_models,
    )
    assert ("kiyora_models_dir", alias) in aliased.retained_paths
    assert ("output_dir", output_dir) in aliased.retained_paths

    operation = await aliased.repair()

    assert operation.status == "ready"
    assert alias.is_symlink()
    assert sentinel.read_bytes() == b"model"
    assert output_sentinel.read_bytes() == b"output"
    assert (unclassified / "keep.txt").read_bytes() == b"notes"
    assert not (aliased.managed_root / ".git" / "hooks").exists()


class CollisionRunner(FakeRunner):
    collision = False

    async def run(self, argv, *, cwd, operation):
        await super().run(argv, cwd=cwd, operation=operation)
        command = tuple(str(item) for item in argv)
        if (
            self.collision
            and command[:2] == ("git", "checkout")
            and Path(cwd).name.startswith(".comfyui.repair-")
        ):
            (Path(cwd) / "recipes.json").write_text("[]", encoding="utf-8")


@pytest.mark.asyncio
async def test_repair_rejects_configured_file_collision_before_swap(
    tmp_path,
    monkeypatch,
):
    runner = CollisionRunner()
    recipes = tmp_path / "data" / "comfyui" / "recipes.json"
    monkeypatch.setattr(config, "RECIPES_FILE", recipes)
    manager = manager_for(tmp_path, monkeypatch, runner=runner)
    await manager.install()
    recipes.write_text('[{"name":"saved"}]', encoding="utf-8")
    marker_before = manager.marker_path.read_bytes()
    runner.collision = True

    with pytest.raises(ComfyRuntimeOwnershipError, match="collides"):
        await manager.repair()

    assert recipes.read_text(encoding="utf-8") == '[{"name":"saved"}]'
    assert manager.marker_path.read_bytes() == marker_before
    assert not list(manager.data_dir.glob(".comfyui.repair-*"))


class OmittedDirectoryRunner(FakeRunner):
    include_legacy = True

    async def run(self, argv, *, cwd, operation):
        await super().run(argv, cwd=cwd, operation=operation)
        command = tuple(str(item) for item in argv)
        if (
            self.include_legacy
            and command[:2] == ("git", "checkout")
            and Path(cwd).name.startswith(".comfyui.")
        ):
            legacy = Path(cwd) / "legacy-managed"
            legacy.mkdir()
            (legacy / "runtime.txt").write_text("managed", encoding="utf-8")


@pytest.mark.asyncio
async def test_repair_preserves_user_file_when_managed_directory_is_removed(
    tmp_path,
    monkeypatch,
):
    runner = OmittedDirectoryRunner()
    manager = manager_for(tmp_path, monkeypatch, runner=runner)
    await manager.install()
    user_file = manager.managed_root / "legacy-managed" / "user.txt"
    user_file.write_text("keep", encoding="utf-8")
    runner.include_legacy = False

    await manager.repair()

    assert user_file.read_text(encoding="utf-8") == "keep"
    assert not (manager.managed_root / "legacy-managed" / "runtime.txt").exists()


@pytest.mark.asyncio
async def test_repair_does_not_revive_removed_custom_node_pin(
    tmp_path,
    monkeypatch,
):
    runner = FakeRunner()
    manager = manager_for(tmp_path, monkeypatch, runner=runner)
    await manager.install()
    removed_pin = DEFAULT_RUNTIME_SPEC.custom_nodes[-1]
    reduced_spec = replace(
        DEFAULT_RUNTIME_SPEC,
        custom_nodes=DEFAULT_RUNTIME_SPEC.custom_nodes[:-1],
    )
    updated = manager_for(
        tmp_path,
        monkeypatch,
        runner=runner,
        spec=reduced_spec,
    )

    operation = await updated.update()

    assert operation.status == "ready"
    assert not (
        updated.managed_root / "custom_nodes" / removed_pin.name
    ).exists()


@pytest.mark.asyncio
async def test_repair_stops_for_user_data_in_removed_custom_node(
    tmp_path,
    monkeypatch,
):
    runner = FakeRunner()
    manager = manager_for(tmp_path, monkeypatch, runner=runner)
    await manager.install()
    removed_pin = DEFAULT_RUNTIME_SPEC.custom_nodes[-1]
    retained = (
        manager.managed_root / "custom_nodes" / removed_pin.name / "user-preset.json"
    )
    retained.write_text("saved", encoding="utf-8")
    reduced_spec = replace(
        DEFAULT_RUNTIME_SPEC,
        custom_nodes=DEFAULT_RUNTIME_SPEC.custom_nodes[:-1],
    )
    updated = manager_for(
        tmp_path,
        monkeypatch,
        runner=runner,
        spec=reduced_spec,
    )
    calls = len(runner.calls)

    with pytest.raises(ComfyRuntimeOwnershipError, match="custom-node content"):
        await updated.update()

    assert len(runner.calls) > calls
    assert retained.read_text(encoding="utf-8") == "saved"


class PythonCacheRunner(FakeRunner):
    async def run(self, argv, *, cwd, operation):
        await super().run(argv, cwd=cwd, operation=operation)
        command = tuple(str(item) for item in argv)
        if (
            command[:2] == ("git", "checkout")
            and Path(cwd).name == DEFAULT_RUNTIME_SPEC.custom_nodes[0].name
        ):
            (Path(cwd) / "node.py").write_text("VALUE = 1\n", encoding="utf-8")


@pytest.mark.asyncio
async def test_repair_ignores_verified_python_bytecode_cache(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, runner=PythonCacheRunner())
    await manager.install()
    source = (
        manager.managed_root
        / "custom_nodes"
        / DEFAULT_RUNTIME_SPEC.custom_nodes[0].name
        / "node.py"
    )
    compiled = py_compile.compile(str(source), doraise=True)
    assert Path(compiled).is_file()

    operation = await manager.repair()

    assert operation.status == "ready"
    assert not Path(
        source.parent / "__pycache__" / Path(compiled).name
    ).exists()


class ManagedAliasRunner(FakeRunner):
    alias = False

    async def run(self, argv, *, cwd, operation):
        await super().run(argv, cwd=cwd, operation=operation)
        command = tuple(str(item) for item in argv)
        root = Path(cwd)
        if (
            command[:2] == ("git", "checkout")
            and root.name.startswith(".comfyui.")
        ):
            retained = root / "retained-directory"
            if self.alias:
                alias_target = root / "staged-alias-target"
                alias_target.mkdir()
                retained.symlink_to(
                    alias_target,
                    target_is_directory=True,
                )
            else:
                retained.mkdir()
                (retained / "runtime.txt").write_text(
                    "managed",
                    encoding="utf-8",
                )


@pytest.mark.asyncio
async def test_repair_rejects_staged_same_tree_directory_alias(
    tmp_path,
    monkeypatch,
):
    runner = ManagedAliasRunner()
    manager = manager_for(tmp_path, monkeypatch, runner=runner)
    await manager.install()
    user_file = manager.managed_root / "retained-directory" / "user.txt"
    user_file.write_text("keep", encoding="utf-8")
    marker_before = manager.marker_path.read_bytes()
    runner.alias = True

    with pytest.raises(ComfyRuntimeOwnershipError, match="incompatible or aliased"):
        await manager.repair()

    assert user_file.read_text(encoding="utf-8") == "keep"
    assert manager.marker_path.read_bytes() == marker_before
    assert not list(manager.data_dir.glob(".comfyui.repair-*"))


@pytest.mark.asyncio
async def test_managed_install_and_launch_reject_non_direct_listener(
    tmp_path,
    monkeypatch,
):
    for endpoint in (
        "http://0.0.0.0:8188",
        "http://127.0.0.1:0",
        "http://localhost",
        "https://proxy.example.test/comfy/",
    ):
        manager = manager_for(
            tmp_path / str(len(endpoint)),
            monkeypatch,
            url=endpoint,
        )

        with pytest.raises(ComfyRuntimePreflightError, match="endpoint_unsupported"):
            await manager.install()

        assert manager.runner.calls == []
        marker_root = manager.managed_root
        marker_root.mkdir(parents=True)
        manager._write_json(marker_root / manager.marker_path.name, manager._managed_payload())
        with pytest.raises(ComfyRuntimeOwnershipError, match="direct loopback"):
            manager.start_command()


@pytest.mark.asyncio
async def test_managed_install_pins_comfy_and_custom_nodes_without_mutating_adopted(
    tmp_path,
    monkeypatch,
):
    runner = FakeRunner()
    manager = manager_for(tmp_path, monkeypatch, runner=runner)
    external = tmp_path / "external-runtime"
    external.mkdir()
    sentinel = external / "keep"
    sentinel.write_text("unchanged", encoding="utf-8")

    async def http_json(_path):
        return {"system": "ok"}

    monkeypatch.setattr(manager, "_http_json", http_json)
    await manager.adopt(authorized_roots=(external,))
    adopted_state = manager.state_path.read_text(encoding="utf-8")

    operation = await manager.install()

    assert operation.status == "ready"
    assert sentinel.read_text(encoding="utf-8") == "unchanged"
    assert manager.state_path.read_text(encoding="utf-8") == adopted_state
    assert not (external / manager.marker_path.name).exists()
    marker = json.loads(manager.marker_path.read_text(encoding="utf-8"))
    assert marker["comfyui"]["revision"] == DEFAULT_RUNTIME_SPEC.comfyui.revision
    assert {
        node["revision"] for node in marker["custom_nodes"]
    } == {
        node.revision for node in DEFAULT_RUNTIME_SPEC.custom_nodes
    }
    commands = [" ".join(command) for command, _cwd in runner.calls]
    assert any(DEFAULT_RUNTIME_SPEC.comfyui.revision in command for command in commands)
    assert all(
        any(pin.revision in command for command in commands)
        for pin in DEFAULT_RUNTIME_SPEC.custom_nodes
    )
    assert manager.start_command() is not None


@pytest.mark.asyncio
async def test_install_preflight_failure_runs_no_commands(tmp_path, monkeypatch):
    runner = FakeRunner()
    manager = manager_for(tmp_path, monkeypatch, runner=runner)
    monkeypatch.setattr(
        "app.comfy_runtime.shutil.disk_usage",
        lambda _path: SimpleNamespace(free=1),
    )

    with pytest.raises(ComfyRuntimePreflightError):
        await manager.install()

    assert runner.calls == []
    assert not manager.managed_root.exists()


class CancelOnLastCheckout(FakeRunner):
    async def run(self, argv, *, cwd, operation):
        await super().run(argv, cwd=cwd, operation=operation)
        if Path(cwd).name == DEFAULT_RUNTIME_SPEC.custom_nodes[-1].name:
            operation.cancel()


@pytest.mark.asyncio
async def test_cancel_requested_after_final_checkout_prevents_publication(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, runner=CancelOnLastCheckout())
    operation = RuntimeOperation("install")

    with pytest.raises(ComfyRuntimeCancelled):
        await manager.install(operation=operation)

    assert operation.status == "cancelled"
    assert not manager.managed_root.exists()


@pytest.mark.asyncio
async def test_install_to_managed_runtime_keeps_caller_operation_handle(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch)
    await manager.install()
    operation = RuntimeOperation("install")

    returned = await manager.install(operation=operation)

    assert returned is operation
    assert operation.action == "repair"
    assert operation.status == "ready"


@pytest.mark.asyncio
@pytest.mark.parametrize("cuda", [(12, 2), (13, 0)])
async def test_nvidia_install_picks_torch_for_driver_and_probes_gpu(
    tmp_path,
    monkeypatch,
    cuda,
):
    runner = FakeRunner()
    manager = manager_for(tmp_path, monkeypatch, runner=runner)
    monkeypatch.setattr(manager, "_driver_cuda_version", lambda: cuda)

    await manager.install()

    commands = [command for command, _ in runner.calls]
    pip_installs = [c for c in commands if c[1:4] == ("-m", "pip", "install")]
    if cuda < (13, 0):
        assert pip_installs[0][4:] == (
            "torch==2.14.1",
            "torchvision==0.29.1",
            "--index-url",
            "https://download.pytorch.org/whl/cu126",
        )
    else:
        assert all("--index-url" not in c for c in pip_installs)
    assert commands[-1][1] == "-c"


@pytest.mark.parametrize("kernel_works", [True, False])
def test_torch_probe_requires_a_working_kernel(tmp_path, kernel_works):
    from app.comfy_runtime import TORCH_CUDA_PROBE

    # A torch that reports an available GPU even when its kernels cannot run.
    (tmp_path / "torch.py").write_text(
        "class cuda:\n"
        "    is_available = staticmethod(lambda: True)\n"
        "class _Tensor:\n"
        "    def __add__(self, other): return self\n"
        "    def sum(self): return self\n"
        "    def item(self): return 4\n"
        "def ones(size, device):\n"
        f"    if not {kernel_works}: raise RuntimeError('no kernel image')\n"
        "    return _Tensor()\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        [sys.executable, "-c", TORCH_CUDA_PROBE],
        cwd=tmp_path,
        capture_output=True,
    )

    assert (result.returncode == 0) is kernel_works


@pytest.mark.asyncio
async def test_unreadable_nvidia_driver_blocks_install(tmp_path, monkeypatch):
    from app import hardware

    def unreadable():
        raise hardware.NvidiaDriverUnreadable("nvidia-smi timed out")

    manager = manager_for(tmp_path, monkeypatch)
    monkeypatch.setattr(manager, "_driver_cuda_version", unreadable)

    assert [r.code for r in manager.preflight().reasons] == ["nvidia_driver_unknown"]
    with pytest.raises(Exception, match="nvidia-smi timed out"):
        await manager.install()
    assert not manager.managed_root.exists()


@pytest.mark.asyncio
async def test_nvidia_install_fails_when_torch_cannot_use_gpu(tmp_path, monkeypatch):
    class NoCudaRunner(FakeRunner):
        async def run(self, argv, *, cwd, operation):
            if argv[1] == "-c":
                from app.comfy_runtime import ComfyRuntimeCommandError

                raise ComfyRuntimeCommandError("exit 1")
            await super().run(argv, cwd=cwd, operation=operation)

    manager = manager_for(tmp_path, monkeypatch, runner=NoCudaRunner())
    monkeypatch.setattr(manager, "_driver_cuda_version", lambda: (12, 2))

    with pytest.raises(Exception, match="cannot run on the NVIDIA GPU"):
        await manager.install()

    assert not manager.managed_root.exists()


def test_preflight_blocks_nvidia_driver_older_than_cuda_12(tmp_path, monkeypatch):
    manager = manager_for(tmp_path, monkeypatch)
    monkeypatch.setattr(manager, "_driver_cuda_version", lambda: (11, 8))

    preflight = manager.preflight()

    assert preflight.ok is False
    assert [r.code for r in preflight.reasons] == ["nvidia_driver_unsupported"]


@pytest.mark.asyncio
async def test_managed_install_refuses_to_overlap_adopted_root(tmp_path, monkeypatch):
    manager = manager_for(tmp_path, monkeypatch)
    adopted_root = manager.data_dir
    adopted_root.mkdir()

    async def http_json(_path):
        return {}

    monkeypatch.setattr(manager, "_http_json", http_json)
    await manager.adopt(authorized_roots=(adopted_root,))

    with pytest.raises(ComfyRuntimePreflightError):
        await manager.install()

    assert not manager.managed_root.exists()


@pytest.mark.asyncio
async def test_repair_requires_owned_marker_and_updates_pins(tmp_path, monkeypatch):
    runner = FakeRunner()
    manager = manager_for(tmp_path, monkeypatch, runner=runner)

    with pytest.raises(ComfyRuntimeOwnershipError):
        await manager.repair()
    assert runner.calls == []

    await manager.install()
    calls_after_install = len(runner.calls)
    operation = await manager.update()

    assert operation.action == "update"
    assert operation.status == "ready"
    update_commands = [command for command, _cwd in runner.calls[calls_after_install:]]
    assert any("fetch" in command for command in update_commands)
    assert all(
        any(pin.revision in command for command in update_commands)
        for pin in (DEFAULT_RUNTIME_SPEC.comfyui, *DEFAULT_RUNTIME_SPEC.custom_nodes)
    )


@pytest.mark.asyncio
async def test_repair_never_mutates_adopted_external_install(tmp_path, monkeypatch):
    runner = FakeRunner()
    manager = manager_for(tmp_path, monkeypatch, runner=runner)
    external = tmp_path / "external-runtime"
    external.mkdir()
    sentinel = external / "keep"
    sentinel.write_text("unchanged", encoding="utf-8")

    async def http_json(_path):
        return {}

    monkeypatch.setattr(manager, "_http_json", http_json)
    await manager.adopt(authorized_roots=(external,))

    with pytest.raises(ComfyRuntimeOwnershipError):
        await manager.repair()

    assert runner.calls == []
    assert sentinel.read_text(encoding="utf-8") == "unchanged"
    assert not (external / manager.marker_path.name).exists()


@pytest.mark.asyncio
async def test_repair_rejects_symlinked_venv_and_config_before_commands(
    tmp_path,
    monkeypatch,
):
    runner = FakeRunner()
    manager = manager_for(tmp_path, monkeypatch, runner=runner)
    await manager.install()
    external = tmp_path / "external"
    external.mkdir()
    sentinel = external / "sentinel"
    sentinel.write_bytes(b"unchanged")
    venv = manager.managed_root / ".venv"
    venv.rename(tmp_path / "owned-venv")
    venv.symlink_to(external, target_is_directory=True)
    calls = len(runner.calls)

    with pytest.raises(ComfyRuntimePreflightError):
        await manager.repair()

    assert len(runner.calls) == calls
    assert sentinel.read_bytes() == b"unchanged"

    venv.unlink()
    venv.mkdir()
    (manager.model_paths_file).unlink()
    manager.model_paths_file.symlink_to(sentinel)
    with pytest.raises(ComfyRuntimePreflightError):
        await manager.repair()

    assert len(runner.calls) == calls
    assert sentinel.read_bytes() == b"unchanged"


@pytest.mark.asyncio
async def test_repair_rejects_external_interpreter_before_pip(
    tmp_path,
    monkeypatch,
):
    runner = FakeRunner()
    manager = manager_for(tmp_path, monkeypatch, runner=runner)
    await manager.install()
    external_python = tmp_path / "external-python"
    external_python.write_bytes(b"unchanged")
    manager.python_path.unlink()
    manager.python_path.symlink_to(external_python)
    calls = len(runner.calls)

    with pytest.raises(ComfyRuntimePreflightError, match="interpreter"):
        await manager.repair()

    assert len(runner.calls) == calls
    assert external_python.read_bytes() == b"unchanged"


@pytest.mark.asyncio
async def test_repair_rejects_symlinked_venv_directory_alias_before_commands(
    tmp_path,
    monkeypatch,
):
    runner = FakeRunner()
    manager = manager_for(tmp_path, monkeypatch, runner=runner)
    await manager.install()
    bin_dir = manager.managed_root / ".venv" / "bin"
    external = tmp_path / "external-bin"
    bin_dir.rename(external)
    bin_dir.symlink_to(external, target_is_directory=True)
    calls = len(runner.calls)

    with pytest.raises(ComfyRuntimePreflightError):
        await manager.repair()

    assert len(runner.calls) == calls
    assert (external / "python").is_file()


@pytest.mark.asyncio
async def test_repair_rejects_symlinked_site_packages_before_commands(
    tmp_path,
    monkeypatch,
):
    runner = FakeRunner()
    manager = manager_for(tmp_path, monkeypatch, runner=runner)
    await manager.install()
    site = next((manager.managed_root / ".venv").glob("lib/python*/site-packages"))
    external = tmp_path / "external-site"
    site.rename(external)
    site.symlink_to(external, target_is_directory=True)
    calls = len(runner.calls)

    with pytest.raises(ComfyRuntimePreflightError):
        await manager.repair()

    assert len(runner.calls) == calls


@pytest.mark.asyncio
async def test_repair_rejects_symlinked_requirements_before_git_or_pip(
    tmp_path,
    monkeypatch,
):
    runner = FakeRunner()
    manager = manager_for(tmp_path, monkeypatch, runner=runner)
    await manager.install()
    external = tmp_path / "external-requirements.txt"
    external.write_text("external", encoding="utf-8")
    requirements = manager.managed_root / "requirements.txt"
    requirements.unlink()
    requirements.symlink_to(external)
    calls = len(runner.calls)

    with pytest.raises(ComfyRuntimePreflightError, match="requirements"):
        await manager.repair()

    assert len(runner.calls) == calls
    assert external.read_text(encoding="utf-8") == "external"


@pytest.mark.asyncio
async def test_repair_rejects_symlinked_custom_node(tmp_path, monkeypatch):
    manager = manager_for(tmp_path, monkeypatch)
    await manager.install()
    node = manager.managed_root / "custom_nodes" / DEFAULT_RUNTIME_SPEC.custom_nodes[0].name
    outside = tmp_path / "outside-node"
    outside.mkdir()
    (outside / ".git").mkdir()
    node.rename(tmp_path / "original-node")
    node.symlink_to(outside, target_is_directory=True)

    with pytest.raises(ComfyRuntimePreflightError, match="not an owned git checkout"):
        await manager.repair()

    assert (outside / ".git").is_dir()


@pytest.mark.asyncio
async def test_start_refuses_marker_outside_current_pin(tmp_path, monkeypatch):
    manager = manager_for(tmp_path, monkeypatch)
    await manager.install()
    marker = json.loads(manager.marker_path.read_text(encoding="utf-8"))
    marker["comfyui"]["revision"] = "0" * 40
    manager.marker_path.write_text(json.dumps(marker), encoding="utf-8")

    with pytest.raises(ComfyRuntimeOwnershipError, match="pinned runtime specification"):
        manager.start_command()


@pytest.mark.asyncio
async def test_partial_repair_invalidates_launch_until_success(tmp_path, monkeypatch):
    runner = FakeRunner()
    manager = manager_for(tmp_path, monkeypatch, runner=runner)
    await manager.install()
    runner.fail = True

    with pytest.raises(Exception, match="failed"):
        await manager.update()

    marker = json.loads(manager.marker_path.read_text(encoding="utf-8"))
    assert marker["ready"] is True
    assert manager.start_command() is not None

    runner.fail = False
    await manager.repair()
    assert manager.start_command() is not None


class IncompleteRunner(FakeRunner):
    async def run(self, argv, *, cwd, operation):
        await super().run(argv, cwd=cwd, operation=operation)
        if tuple(str(item) for item in argv)[1:2] == ("checkout",):
            (Path(cwd) / "main.py").unlink(missing_ok=True)


@pytest.mark.asyncio
async def test_staging_must_be_launch_ready_before_install_or_repair(
    tmp_path,
    monkeypatch,
):
    manager = manager_for(tmp_path, monkeypatch, runner=IncompleteRunner())

    with pytest.raises(ComfyRuntimeOwnershipError, match="launch files"):
        await manager.install()

    assert not manager.managed_root.exists()

    good = manager_for(tmp_path / "good", monkeypatch, runner=FakeRunner())
    await good.install()
    marker_before = good.marker_path.read_bytes()
    sentinel = good.managed_root / "sentinel"
    sentinel.write_bytes(b"old")
    good.runner = IncompleteRunner()

    with pytest.raises(ComfyRuntimeOwnershipError, match="launch files"):
        await good.repair()

    assert good.marker_path.read_bytes() == marker_before
    assert sentinel.read_bytes() == b"old"
    assert not list(good.data_dir.glob(".comfyui.repair-*"))


@pytest.mark.asyncio
async def test_active_managed_runtime_refuses_repair_without_commands(
    tmp_path,
    monkeypatch,
):
    runner = FakeRunner()
    manager = manager_for(tmp_path, monkeypatch, runner=runner)
    await manager.install()
    before = len(runner.calls)

    with pytest.raises(Exception, match="active managed"):
        await manager.repair(managed_runtime_active=True)

    assert len(runner.calls) == before
    assert json.loads(manager.marker_path.read_text(encoding="utf-8"))["ready"] is True


@pytest.mark.asyncio
async def test_repair_detects_owned_active_launcher_by_default(
    tmp_path,
    monkeypatch,
):
    runner = FakeRunner()
    manager = manager_for(tmp_path, monkeypatch, runner=runner)
    await manager.install()
    calls = len(runner.calls)
    monkeypatch.setattr(manager, "_owned_runtime_active", lambda: True)

    with pytest.raises(Exception, match="active managed"):
        await manager.repair()

    assert len(runner.calls) == calls


@pytest.mark.asyncio
async def test_repair_refuses_configured_command_running_managed_root(
    tmp_path,
    monkeypatch,
):
    import app.stack as stack

    runner = FakeRunner()
    manager = manager_for(tmp_path, monkeypatch, runner=runner)
    await manager.install()
    service = replace(stack.SERVICES["comfy"], command=("external",))
    monkeypatch.setitem(stack.SERVICES, "comfy", service)
    monkeypatch.setattr(stack, "_read_pid", lambda _service: 4242)
    monkeypatch.setattr(stack, "_owned", lambda _service, _pid: True)
    monkeypatch.setattr(
        stack,
        "_process_cwd",
        lambda _pid: str(manager.managed_root),
    )
    calls = len(runner.calls)

    with pytest.raises(Exception, match="active managed"):
        await manager.repair()

    assert len(runner.calls) == calls


@pytest.mark.asyncio
async def test_missing_launch_contents_are_not_launchable(tmp_path, monkeypatch):
    manager = manager_for(tmp_path, monkeypatch)
    await manager.install()
    (manager.managed_root / "main.py").unlink()

    with pytest.raises(ComfyRuntimeOwnershipError, match="launch files"):
        manager.start_command()


@pytest.mark.asyncio
async def test_cancelled_install_exposes_steps_logs_and_cleans_staging(
    tmp_path,
    monkeypatch,
):
    runner = FakeRunner(cancel=True)
    manager = manager_for(tmp_path, monkeypatch, runner=runner)
    operation = RuntimeOperation("install")

    with pytest.raises(ComfyRuntimeCancelled):
        await manager.install(operation=operation)

    assert operation.status == "cancelled"
    assert operation.cancel_requested is True
    assert operation.steps[0].status == "cancelled"
    assert operation.logs
    assert not manager.managed_root.exists()
    assert not manager.managed_root.with_name(".comfyui.installing").exists()


class FakeStream:
    def __init__(self):
        self.wait_forever = asyncio.Event()

    async def readline(self):
        await self.wait_forever.wait()
        return b""


class FakeProcess:
    def __init__(self):
        self.pid = 4242
        self.returncode = None
        self.stdout = FakeStream()
        self.terminated = False
        self.killed = False

    async def wait(self):
        if self.returncode is None:
            await asyncio.sleep(0.01)
        return self.returncode or 0

    def terminate(self):
        self.terminated = True
        self.returncode = 0

    def kill(self):
        self.killed = True
        self.returncode = -9


@pytest.mark.asyncio
async def test_real_runner_task_cancellation_terminates_and_cleans(
    tmp_path,
    monkeypatch,
):
    import app.comfy_runtime as comfy_runtime

    process = FakeProcess()

    async def spawn(*_args, **_kwargs):
        return process

    monkeypatch.setattr(comfy_runtime.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(
        comfy_runtime.os,
        "killpg",
        lambda _pid, _signal: process.terminate(),
        raising=False,
    )
    monkeypatch.setattr(
        comfy_runtime.SubprocessRunner,
        "_wait_posix_group",
        classmethod(lambda cls, process, timeout: asyncio.sleep(0, result=True)),
    )
    operation = RuntimeOperation("install")
    task = asyncio.create_task(
        comfy_runtime.SubprocessRunner().run(
            ("fake", "command"),
            cwd=tmp_path,
            operation=operation,
        )
    )
    await asyncio.sleep(0)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert operation.cancel_requested is True
    assert process.terminated is True


@pytest.mark.asyncio
async def test_real_runner_windows_cancel_waits_for_owned_process(
    tmp_path,
    monkeypatch,
):
    import app.comfy_runtime as comfy_runtime

    process = FakeProcess()

    async def spawn(*_args, **_kwargs):
        return process

    monkeypatch.setattr(comfy_runtime.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(comfy_runtime, "WINDOWS", True)
    def taskkill(*_args, **_kwargs):
        process.terminate()
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(
        comfy_runtime.subprocess,
        "run",
        taskkill,
    )
    operation = RuntimeOperation("install")
    operation.cancel()

    with pytest.raises(ComfyRuntimeCancelled):
        await comfy_runtime.SubprocessRunner().run(
            ("fake", "command"),
            cwd=tmp_path,
            operation=operation,
        )

    assert process.terminated is True


@pytest.mark.asyncio
async def test_repeat_cancellation_waits_for_tree_before_cleanup(
    tmp_path,
    monkeypatch,
):
    import app.comfy_runtime as comfy_runtime

    process = FakeProcess()
    terminated = asyncio.Event()
    release_termination = asyncio.Event()

    async def spawn(*_args, **_kwargs):
        return process

    async def terminate_pending(_process):
        terminated.set()
        await release_termination.wait()
        process.terminate()

    monkeypatch.setattr(comfy_runtime.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(
        comfy_runtime.SubprocessRunner,
        "_terminate",
        staticmethod(terminate_pending),
    )
    manager = manager_for(tmp_path, monkeypatch, runner=SubprocessRunner())
    operation = RuntimeOperation("install")
    task = asyncio.create_task(manager.install(operation=operation))
    await asyncio.sleep(0)
    task.cancel()
    await terminated.wait()
    task.cancel()
    await asyncio.sleep(0)

    assert list(manager.data_dir.glob(".comfyui.installing-*"))

    release_termination.set()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert operation.status == "cancelled"
    assert not list(manager.data_dir.glob(".comfyui.installing-*"))


def test_lease_permanent_error_is_not_retried(tmp_path, monkeypatch):
    manager = manager_for(tmp_path, monkeypatch)
    calls = 0

    def no_space(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        raise OSError(errno.ENOSPC, "no space")

    monkeypatch.setattr("app.comfy_runtime.os.ftruncate", no_space)

    with pytest.raises(Exception, match="lease"):
        asyncio.run(manager.install())

    assert calls == 1


@pytest.mark.asyncio
async def test_queued_lease_wait_observes_operation_cancel(tmp_path, monkeypatch):
    manager = manager_for(tmp_path, monkeypatch)
    operation = RuntimeOperation("install")

    with manager.launch_reservation():
        task = asyncio.create_task(manager.install(operation=operation))
        await asyncio.sleep(0.05)
        operation.cancel()
        with pytest.raises(ComfyRuntimeCancelled):
            await task

    assert operation.status == "cancelled"


@pytest.mark.asyncio
async def test_install_task_cancellation_cleans_only_its_staging(
    tmp_path,
    monkeypatch,
):
    import app.comfy_runtime as comfy_runtime

    process = FakeProcess()

    async def spawn(*_args, **_kwargs):
        return process

    monkeypatch.setattr(comfy_runtime.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(
        comfy_runtime.os,
        "killpg",
        lambda _pid, _signal: process.terminate(),
        raising=False,
    )
    monkeypatch.setattr(
        comfy_runtime.SubprocessRunner,
        "_wait_posix_group",
        classmethod(lambda cls, process, timeout: asyncio.sleep(0, result=True)),
    )
    manager = manager_for(tmp_path, monkeypatch, runner=SubprocessRunner())
    operation = RuntimeOperation("install")
    task = asyncio.create_task(manager.install(operation=operation))
    await asyncio.sleep(0)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert operation.status == "cancelled"
    assert operation.steps[0].status == "cancelled"
    assert not list(manager.data_dir.glob(".comfyui.installing-*"))


@pytest.mark.asyncio
async def test_managed_operations_are_serialized(tmp_path, monkeypatch):
    entered = asyncio.Event()
    release = asyncio.Event()

    class SerialRunner(FakeRunner):
        def __init__(self):
            super().__init__()
            self.active = 0
            self.overlapped = False

        async def run(self, argv, *, cwd, operation):
            self.active += 1
            self.overlapped = self.overlapped or self.active > 1
            entered.set()
            try:
                await release.wait()
                await super().run(argv, cwd=cwd, operation=operation)
            finally:
                self.active -= 1

    runner = SerialRunner()
    manager = manager_for(tmp_path, monkeypatch, runner=runner)
    first = asyncio.create_task(manager.install())
    await entered.wait()
    second = asyncio.create_task(manager.install())
    await asyncio.sleep(0)

    assert len([task for task in (first, second) if not task.done()]) == 2
    release.set()
    await asyncio.gather(first, second)

    assert runner.overlapped is False
    assert json.loads(manager.marker_path.read_text(encoding="utf-8"))["ready"] is True


@pytest.mark.asyncio
async def test_managers_sharing_destination_are_serialized(tmp_path, monkeypatch):
    entered = asyncio.Event()
    release = asyncio.Event()

    class SerialRunner(FakeRunner):
        def __init__(self):
            super().__init__()
            self.active = 0
            self.overlapped = False

        async def run(self, argv, *, cwd, operation):
            self.active += 1
            self.overlapped = self.overlapped or self.active > 1
            entered.set()
            try:
                await release.wait()
                await super().run(argv, cwd=cwd, operation=operation)
            finally:
                self.active -= 1

    runner = SerialRunner()
    first = manager_for(tmp_path, monkeypatch, runner=runner)
    second = ComfyRuntimeManager(
        url=first.url,
        data_dir=first.data_dir,
        state_dir=tmp_path / "different-state",
        models_root=first.models_root,
        input_dir=first.input_dir,
        runner=runner,
        python_executable=first.python_executable,
    )
    monkeypatch.setattr(second, "_git_revision", first._git_revision)
    monkeypatch.setattr(second, "_driver_cuda_version", lambda: None)
    first_task = asyncio.create_task(first.install())
    await entered.wait()
    second_task = asyncio.create_task(second.install())
    await asyncio.sleep(0.05)

    assert second_task.done() is False
    release.set()
    await asyncio.gather(first_task, second_task)

    assert runner.overlapped is False


@pytest.mark.asyncio
async def test_launch_reservation_refuses_same_destination_other_manager(
    tmp_path,
    monkeypatch,
):
    first = manager_for(tmp_path, monkeypatch)
    second = manager_for(tmp_path, monkeypatch)

    with (
        first.launch_reservation(),
        pytest.raises(Exception, match=r"busy|owns the managed runtime"),
        second.launch_reservation(),
    ):
        pass


@pytest.mark.asyncio
async def test_uncertain_process_group_survival_preserves_staging(
    tmp_path,
    monkeypatch,
):
    import app.comfy_runtime as comfy_runtime

    process = FakeProcess()

    async def spawn(*_args, **_kwargs):
        return process

    monkeypatch.setattr(comfy_runtime.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(
        comfy_runtime.os,
        "killpg",
        lambda _pid, _signal: process.terminate(),
        raising=False,
    )
    waits = iter([False, False])

    async def group_never_quiesces(_process, _timeout):
        return next(waits)

    monkeypatch.setattr(
        comfy_runtime.SubprocessRunner,
        "_wait_posix_group",
        classmethod(lambda cls, process, timeout: group_never_quiesces(process, timeout)),
    )
    manager = manager_for(tmp_path, monkeypatch, runner=SubprocessRunner())
    operation = RuntimeOperation("install")
    task = asyncio.create_task(manager.install(operation=operation))
    await asyncio.sleep(0)
    task.cancel()

    with pytest.raises(ComfyRuntimeProcessTreeError):
        await task

    assert operation.status == "failed"
    assert list(manager.data_dir.glob(".comfyui.installing-*"))
    assert manager.preflight().ok is False
    assert "managed_staging_unresolved" in {
        reason.code for reason in manager.preflight().reasons
    }


def test_managed_launch_and_staged_references_share_input_directory(
    tmp_path,
    monkeypatch,
):
    from app import media

    manager = manager_for(tmp_path, monkeypatch)
    manager = asyncio.run(_installed_manager(manager))
    input_dir = tmp_path / "references"
    manager.input_dir = input_dir.resolve()
    monkeypatch.setattr(media.config, "COMFY_INPUT_DIR", manager.input_dir)
    source = tmp_path / "source.png"
    source.write_bytes(b"png")

    stored_name = media.copy_to_comfy_input(source, "upload-id")

    command, _cwd = manager.start_command()

    index = command.index("--input-directory")
    assert command[index + 1] == str(manager.input_dir)
    assert (manager.input_dir / stored_name).read_bytes() == b"png"


async def _installed_manager(manager):
    await manager.install()
    return manager


@pytest.mark.asyncio
async def test_stack_uses_managed_start_only_when_command_is_unconfigured(
    tmp_path,
    monkeypatch,
):
    import app.stack as stack

    managed_cwd = tmp_path / "managed"
    managed_cwd.mkdir()
    command = ("managed-python", "main.py", "--listen", "127.0.0.1")
    calls = {}

    class Runtime:
        @staticmethod
        def launch_reservation():
            return contextlib.nullcontext()

        @staticmethod
        def start_command(*, reservation_held=False):
            calls["runtime"] = True
            return command, managed_cwd

    class Process:
        pid = 4242

        def terminate(self):
            return None

    def popen(argv, **kwargs):
        calls["argv"] = tuple(argv)
        calls["cwd"] = Path(kwargs["cwd"])
        return Process()

    service = replace(stack.SERVICES["comfy"], command=None)
    monkeypatch.setitem(stack.SERVICES, "comfy", service)
    monkeypatch.setattr(stack, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(stack.subprocess, "Popen", popen)
    monkeypatch.setattr(
        stack,
        "_process_identity",
        lambda pid: {
            "pid": pid,
            "argv": list(command),
            "executable": command[0],
            "start_id": "start",
            "working_dir": str(managed_cwd),
        },
    )
    manager = stack.StackManager(runtime_manager=Runtime())
    statuses = iter([
        {"state": "stopped"},
        {"state": "starting"},
    ])

    async def status(_service_id):
        return next(statuses)

    monkeypatch.setattr(manager, "status", status)

    result = await manager.start("comfy")

    assert result["state"] == "starting"
    assert calls["runtime"] is True
    assert calls["argv"] == command
    assert calls["cwd"] == managed_cwd


@pytest.mark.asyncio
async def test_stack_preserves_external_running_service_without_managed_start(
    monkeypatch,
):
    import app.stack as stack

    class Runtime:
        @staticmethod
        def start_command():
            raise AssertionError("managed start must not be consulted")

    manager = stack.StackManager(runtime_manager=Runtime())

    async def running(_service_id):
        return {"state": "running", "ok": True}

    monkeypatch.setattr(manager, "status", running)

    assert await manager.start("comfy") == {"state": "running", "ok": True}


@pytest.mark.asyncio
async def test_stack_does_not_classify_configured_process_as_managed(
    tmp_path,
    monkeypatch,
):
    import app.stack as stack

    runtime_calls = []

    class Runtime:
        async def detect(self, *, managed_process_owned):
            runtime_calls.append(managed_process_owned)
            return SimpleNamespace(as_dict=lambda: {"kind": "adopted"})

    service = replace(
        stack.SERVICES["comfy"],
        command=("configured-comfy",),
    )
    monkeypatch.setitem(stack.SERVICES, "comfy", service)
    monkeypatch.setattr(stack, "_read_pid", lambda _service: 4242)
    monkeypatch.setattr(stack, "_owned", lambda _service, _pid: True)
    manager = stack.StackManager(runtime_manager=Runtime())

    assert await manager.comfy_runtime_status() == {"kind": "adopted"}
    assert runtime_calls == [False]


@pytest.mark.asyncio
async def test_stack_translates_managed_start_error(monkeypatch):
    import app.comfy_runtime as comfy_runtime
    import app.stack as stack

    class Runtime:
        @staticmethod
        def launch_reservation():
            return contextlib.nullcontext()

        @staticmethod
        def start_command(*, reservation_held=False):
            raise comfy_runtime.ComfyRuntimeOwnershipError("repair first")

    service = replace(stack.SERVICES["comfy"], command=None)
    monkeypatch.setitem(stack.SERVICES, "comfy", service)
    manager = stack.StackManager(runtime_manager=Runtime())

    async def stopped(_service_id):
        return {"state": "stopped", "ok": False}

    monkeypatch.setattr(manager, "status", stopped)

    with pytest.raises(stack.StackError, match="repair first"):
        await manager.start("comfy")


@pytest.mark.asyncio
async def test_managed_launch_preserves_explicit_external_command(
    tmp_path,
    monkeypatch,
):
    import app.stack as stack

    external = ("python", "external-comfy.py")
    service = replace(stack.SERVICES["comfy"], command=external)
    monkeypatch.setitem(stack.SERVICES, "comfy", service)

    class Runtime:
        @staticmethod
        def start_command():
            raise AssertionError("configured external command must win")

    manager = stack.StackManager(runtime_manager=Runtime())

    async def stopped(_service_id):
        return {"state": "stopped"}

    monkeypatch.setattr(manager, "status", stopped)
    service_dir = tmp_path / "external"
    service_dir.mkdir()
    configured = replace(service, working_dir=service_dir)
    monkeypatch.setitem(stack.SERVICES, "comfy", configured)
    monkeypatch.setattr(stack, "STATE_DIR", tmp_path / "state")
    calls = {}

    class Process:
        pid = 4242

        def terminate(self):
            return None

    monkeypatch.setattr(
        stack.subprocess,
        "Popen",
        lambda argv, **kwargs: calls.update(argv=tuple(argv), cwd=kwargs["cwd"]) or Process(),
    )
    monkeypatch.setattr(
        stack,
        "_process_identity",
        lambda _pid: {
            "pid": 4242,
            "argv": list(external),
            "executable": external[0],
            "start_id": "start",
            "working_dir": str(service_dir),
        },
    )

    result = {"state": "starting"}
    statuses = iter([{"state": "stopped"}, result])

    async def sequence(_service_id):
        return next(statuses)

    monkeypatch.setattr(manager, "status", sequence)

    assert await manager.start("comfy") == result
    assert calls == {"argv": external, "cwd": str(service_dir)}
