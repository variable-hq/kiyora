from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import subprocess
import sys
import threading
import uuid
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from app import cli, config, model_downloads, stack
from app.comfy_runtime import (
    MACOS_MPS_RUNTIME_SPEC,
    RuntimeDetection,
    RuntimeOperation,
)
from app.llm_runtime import (
    MACOS_QWEN_LLM_SPEC,
    LlmOperation,
    LlmPlan,
    LlmRuntimeCancelled,
    LlmRuntimeProvisionError,
    LlmStatus,
    RuntimeReason,
)
from app.model_catalog import Catalog, load_catalog
from app.model_downloads import TransferResponse
from app.model_setup import ModelSetupCoordinator, SetupModelError
from app.workflows import ProfileRegistry, WorkflowError

ROOT = Path(__file__).parents[1]
T030B_FIXTURE = ROOT / "tests" / "fixtures" / "mac_setup_renderer_contract.json"
T029_FIXTURE = ROOT / "tests" / "fixtures" / "comfy_runtime_mps_contract.json"
CATALOG_PATH = ROOT / "models" / "catalog.json"
MAC_VARIANT = "starter-image-sdxl-4step-mac"
MAC_PROFILE = "sdxl_lightning_mac"


class _Payload:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload

    def as_dict(self) -> dict[str, Any]:
        return dict(self.payload)


class FakeMacRuntime:
    def __init__(
        self,
        root: Path,
        *,
        action: str | None,
        installed: bool,
        running: bool,
        external: bool = False,
    ) -> None:
        self.spec = MACOS_MPS_RUNTIME_SPEC
        self.models_root = root / "models"
        self.data_dir = root / "data"
        self.managed_root = self.data_dir / "comfyui"
        self.authorized_adopted_roots = ()
        self.action = action
        self.installed = installed
        self.running = running
        self.external = external
        self.install_calls = 0
        self.start_calls = 0
        self.stop_after_verified = False
        self.plan_calls = 0
        self.status_calls = 0
        self.detect_calls = 0
        self.url = "http://127.0.0.1:8188"

    def preflight(self):
        raise AssertionError("MPS setup must use the T029 plan/status seam")

    async def plan(self, *, managed_process_owned: bool = False):
        self.plan_calls += 1
        fixture = json.loads(T029_FIXTURE.read_text(encoding="utf-8"))
        if self.action == "install_managed":
            subset = fixture["serialized_subsets"]["plan_provisionable"]
            existing = None
        else:
            subset = {
                **fixture["serialized_subsets"]["plan_reuse_managed"],
                "actions": [self.action] if self.action else [],
                "existing_runtime": {
                    "kind": "managed",
                    "reachable": self.running,
                    "installed": self.installed,
                    "url": self.url,
                },
            }
            existing = subset["existing_runtime"]
        if self.external:
            subset = {
                **subset,
                "state": "blocked",
                "actions": [],
                "reasons": [{
                    "code": "mps_external_runtime_unverified",
                    "blocking": True,
                    "message": "A reachable renderer is not the verified managed MPS runtime.",
                    "detected": self.url,
                    "required": "verified managed MPS runtime",
                }],
            }
            existing = {
                "kind": "adopted",
                "reachable": True,
                "installed": False,
                "url": self.url,
            }
        return _Payload({
            **subset,
            "preflight": {"ok": not self.external, "available_bytes": 1_000_000, "required_bytes": 1, "reasons": []},
            "platform": {
                "system": "darwin",
                "machine": "arm64",
                "macos_version": "14.0",
            },
            "spec": MACOS_MPS_RUNTIME_SPEC.as_dict(),
            "existing_runtime": existing,
            "reasons": subset.get("reasons", []),
        })

    async def runtime_status(self, *, managed_process_owned: bool = False):
        self.status_calls += 1
        fixture = json.loads(T029_FIXTURE.read_text(encoding="utf-8"))
        if self.external:
            status = {
                **fixture["serialized_subsets"]["status_blocked_renderer_cpu"],
                "kind": "adopted",
                "endpoint": {"url": self.url, "ready": True},
                "reasons": [{
                    "code": "mps_external_runtime_unverified",
                    "blocking": True,
                    "message": "External renderer ownership is not verified.",
                }],
            }
        elif self.running and managed_process_owned:
            status = {
                **fixture["serialized_subsets"]["status_verified_mps"],
                "endpoint": {"url": self.url, "ready": True},
            }
            if self.stop_after_verified:
                self.running = False
        else:
            status = {
                "contract": "kiyora-comfy-runtime-plan-v1",
                "runtime_id": "macos-arm64-mps",
                "state": "provisionable",
                "kind": "managed",
                "endpoint": {"url": self.url, "ready": False},
                "mps": {
                    "probe": "not_run",
                    "available": False,
                    "built": False,
                    "native_arm64": False,
                    "device": None,
                },
                "completion_ready": False,
                "reasons": [],
            }
        return _Payload(status)

    async def detect(self, *, managed_process_owned: bool = False):
        self.detect_calls += 1
        (self.models_root / "checkpoints").mkdir(parents=True, exist_ok=True)
        return RuntimeDetection(
            kind=(
                "adopted"
                if self.external or (self.installed and not self.running)
                else "managed"
            ),
            reachable=self.running,
            installed=self.installed,
            url=self.url,
            managed_root=str(self.managed_root) if self.installed and not self.external else None,
            comfy_revision=MACOS_MPS_RUNTIME_SPEC.comfyui.revision
            if self.installed and not self.external
            else None,
            custom_nodes=(),
            model_folders={},
            renderer_devices=(
                ({"type": "mps", "name": "Apple MPS"},)
                if self.running and not self.external
                else ()
            ),
            filesystem_authority=(
                "verified_local"
                if not self.external and (self.running or not self.installed)
                else "unknown"
            ),
        )

    async def install(self):
        self.install_calls += 1
        self.installed = True
        operation = RuntimeOperation("install")
        operation.status = "ready"
        return operation


class PayloadTransfer:
    def __init__(
        self,
        payload: bytes,
        *,
        failures_remaining: int = 0,
        chunk_size: int | None = None,
    ) -> None:
        self.payload = payload
        self.opens = 0
        self.failures_remaining = failures_remaining
        self.chunk_size = chunk_size

    def _chunks(self, start: int) -> Iterator[bytes]:
        size = self.chunk_size or len(self.payload)
        for offset in range(start, len(self.payload), size):
            yield self.payload[offset:offset + size]

    def open(self, request):
        self.opens += 1
        if self.failures_remaining:
            self.failures_remaining -= 1
            raise OSError("synthetic transfer failure")
        if request.range_start:
            return TransferResponse(
                status=206,
                identity="mac-checkpoint",
                chunks=self._chunks(request.range_start),
                expected_size=len(self.payload),
                range_start=request.range_start,
                range_end=len(self.payload) - 1,
                range_total=len(self.payload),
            )
        return TransferResponse(
            status=200,
            identity="mac-checkpoint",
            chunks=self._chunks(0),
            expected_size=len(self.payload),
            range_start=None,
            range_end=None,
            range_total=len(self.payload),
        )


class FakeLlmRuntime:
    def __init__(
        self,
        *,
        action: str | None,
        installed: bool,
        running: bool,
        externally_configured: bool = False,
        provision_failures: int = 0,
    ) -> None:
        self.spec = MACOS_QWEN_LLM_SPEC
        self.action = action
        self.installed = installed
        self.running = running
        self.externally_configured = externally_configured
        self.provision_failures = provision_failures
        self.plan_calls = 0
        self.status_calls = 0
        self.integrity_modes: list[str] = []
        self.provision_calls = 0
        self.start_calls = 0
        self.stop_calls = 0
        self.provision_gate: asyncio.Event | None = None

    async def plan(
        self,
        *,
        integrity_mode="fresh",
    ) -> LlmPlan:
        self.plan_calls += 1
        self.integrity_modes.append(integrity_mode)
        if self.running:
            action = (
                "reuse_external"
                if self.externally_configured
                else "reuse_managed"
            )
            state = "ready"
        elif self.installed:
            action = "start_managed"
            state = "ready"
        else:
            action = self.action or "provision_managed"
            state = (
                "blocked"
                if self.externally_configured
                else "provisionable"
            )
        reasons = (
            (
                RuntimeReason(
                    code="llm_external_endpoint_unavailable",
                    message="The configured local Qwen endpoint is unavailable.",
                    detected={"reachable": False},
                ),
            )
            if state == "blocked"
            else ()
        )
        return LlmPlan(
            contract="kiyora-llm-runtime-v1",
            runtime_id="macos-arm64-metal-qwen",
            state=state,
            platform={
                "system": "darwin",
                "machine": "arm64",
                "macos_version": "14.0",
            },
            spec=self.spec.as_dict(),
            actions=(action,) if not reasons else (),
            existing_runtime=(
                {
                    "installed": self.installed,
                    "reachable": self.running,
                }
                if self.installed or self.running
                else None
            ),
            launch=None,
            reasons=reasons,
        )

    async def status(
        self,
        *,
        integrity_mode="fresh",
    ) -> LlmStatus:
        self.status_calls += 1
        self.integrity_modes.append(integrity_mode)
        ready = self.running
        endpoint = {
            "url": "http://127.0.0.1:8080",
            "reachable": ready,
            "models": ["qwen3"] if ready else [],
            "expected_model_id": "qwen3",
            "model_ready": ready,
            "http_status": 200 if ready else None,
            "error": None if ready else "ConnectError",
        }
        return LlmStatus(
            contract="kiyora-llm-runtime-v1",
            runtime_id="macos-arm64-metal-qwen",
            state=(
                "ready"
                if ready
                else "blocked"
                if self.externally_configured
                else "unavailable"
            ),
            kind=(
                "external"
                if self.externally_configured
                else "managed"
            ),
            endpoint=endpoint,
            completion_ready=ready,
            renderer_impact="none",
            reasons=()
            if ready
            else (
                RuntimeReason(
                    code=(
                        "llm_external_endpoint_unavailable"
                        if self.externally_configured
                        else "llm_endpoint_unavailable"
                    ),
                    message="The local Qwen endpoint is unavailable.",
                ),
            ),
        )

    @staticmethod
    def new_operation() -> LlmOperation:
        return LlmOperation(id=f"llm-{uuid.uuid4().hex}")

    async def provision(self, operation: LlmOperation) -> LlmOperation:
        self.provision_calls += 1
        operation.status = "running"
        if self.provision_gate is not None:
            await self.provision_gate.wait()
        if operation.cancel_requested:
            operation.status = "cancelled"
            raise LlmRuntimeCancelled("cancelled")
        if self.provision_failures:
            self.provision_failures -= 1
            operation.status = "failed"
            raise LlmRuntimeProvisionError("synthetic local Qwen failure")
        self.installed = True
        operation.status = "ready"
        return operation

    async def start(self) -> LlmStatus:
        self.start_calls += 1
        if not self.installed and not self.externally_configured:
            raise LlmRuntimeProvisionError(
                "verified local Qwen install required"
            )
        self.running = True
        return await self.status()

    async def stop(self) -> dict[str, Any]:
        self.stop_calls += 1
        self.running = False
        return {"managed_stopped": True, "pid": 42}


def _fixture() -> dict[str, Any]:
    return json.loads(T030B_FIXTURE.read_text(encoding="utf-8"))


def _catalog() -> Catalog:
    catalog = load_catalog(CATALOG_PATH)
    mac = catalog.variant(MAC_VARIANT)
    assert mac is not None
    image_bundle, variant = mac
    payload = b"verified-mac-checkpoint"
    artifact = replace(
        variant.artifacts[0],
        source_bytes=len(payload),
        disk_bytes=len(payload),
        sha256=hashlib.sha256(payload).hexdigest(),
    )
    mac_variant = replace(
        variant,
        source_bytes_total=len(payload),
        disk_bytes_total=len(payload),
        artifacts=(artifact,),
    )
    variants = tuple(
        mac_variant if item.id == MAC_VARIANT else item
        for item in image_bundle.variants
    )
    bundle = replace(image_bundle, variants=variants)
    return Catalog(
        catalog.schema_version,
        catalog.generated_at,
        tuple(bundle if item.id == bundle.id else item for item in catalog.bundles),
    )


def _hardware(**_kwargs) -> dict[str, Any]:
    return {
        "os": "macos",
        "os_version": "14.0",
        "arch": "arm64",
        "runtime": {
            "mps": {
                "runtime_id": "macos-arm64-mps",
                "state": "unknown",
                "completion_ready": False,
                "endpoint": {"ready": False},
            },
            "cuda": {"state": "missing"},
        },
        "ram_total_mib": 32768,
        "ram_available_mib": None,
        "unified_memory_total_mib": 32768,
        "unified_memory_available_mib": None,
        "disk": {
            "destination_free_bytes": 1_000_000,
            "destination_writable": True,
            "staging_free_bytes": 1_000_000,
            "staging_writable": True,
        },
        "models_root": "models",
    }


def _coordinator(
    tmp_path: Path,
    *,
    action: str | None,
    installed: bool,
    running: bool,
    external: bool = False,
    llm_runtime: FakeLlmRuntime | None = None,
    llm_ready=None,
):
    runtime = FakeMacRuntime(
        tmp_path,
        action=action,
        installed=installed,
        running=running,
        external=external,
    )
    profile_updates: list[tuple[str, bool]] = []

    async def start():
        runtime.start_calls += 1
        runtime.running = True
        return {"state": "starting", "id": "comfy"}

    transfer = PayloadTransfer(b"verified-mac-checkpoint")
    coordinator = ModelSetupCoordinator(
        catalog=_catalog(),
        runtime_manager=runtime,
        transfer=transfer,
        hardware_probe=_hardware,
        managed_process=lambda: runtime.running and not runtime.external,
        renderer_starter=start,
        renderer_start_timeout=0.2,
        profile_gate=lambda profile_id, ready: profile_updates.append(
            (profile_id, ready)
        ),
        llm_runtime_manager=llm_runtime,
        llm_ready=llm_ready,
    )
    return coordinator, runtime, transfer, profile_updates


def test_landed_t029_fixture_has_required_renderer_actions():
    fixture = json.loads(T029_FIXTURE.read_text(encoding="utf-8"))
    subsets = fixture["serialized_subsets"]
    required = _fixture()["required_plan_actions"]

    assert fixture["contract"] == "kiyora-comfy-runtime-plan-v1"
    assert fixture["runtime_id"] == "macos-arm64-mps"
    assert {
        subsets["plan_provisionable"]["actions"][0],
        subsets["plan_start_managed"]["actions"][0],
        subsets["plan_reuse_managed"]["actions"][0],
    } == set(required)
    assert subsets["status_verified_mps"]["completion_ready"] is True
    assert subsets["status_verified_mps"]["endpoint"]["ready"] is True
    assert subsets["status_blocked_renderer_cpu"]["completion_ready"] is False


@pytest.mark.asyncio
async def test_combined_preview_is_read_only_and_binds_llm_plan(tmp_path):
    llm = FakeLlmRuntime(
        action="provision_managed",
        installed=False,
        running=False,
    )
    coordinator, _runtime, transfer, updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
        llm_runtime=llm,
    )

    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])

    assert preview["llm"]["action"] == "provision_managed"
    assert preview["llm"]["provider_id"] == "qwen-local"
    assert preview["llm"]["wire_model_id"] == "qwen3"
    assert preview["llm"]["source_bytes"] > 0
    assert preview["llm"]["disk_bytes"] >= preview["llm"]["source_bytes"]
    assert llm.provision_calls == 0
    assert llm.start_calls == 0
    assert transfer.opens == 0
    assert updates == [(MAC_PROFILE, False)]

    llm.installed = True
    with pytest.raises(SetupModelError, match="selection changed") as exc:
        await coordinator.confirm(
            variant_ids=[MAC_VARIANT],
            preview_token=preview["token"],
        )
    assert exc.value.code == "SETUP_PREVIEW_CHANGED"
    assert llm.provision_calls == 0
    assert transfer.opens == 0


@pytest.mark.asyncio
async def test_combined_confirmation_provisions_llm_without_blocking_renderer(
    tmp_path,
):
    llm_ready_calls: list[bool] = []
    llm = FakeLlmRuntime(
        action="provision_managed",
        installed=False,
        running=False,
    )
    coordinator, runtime, transfer, updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
        llm_runtime=llm,
        llm_ready=lambda: llm_ready_calls.append(True),
    )
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])

    result = await coordinator.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=preview["token"],
    )
    model = await coordinator.wait(result["operations"][0]["operation_id"])
    llm_result = await coordinator.wait_llm_operation(
        result["llm"]["operation"]["operation_id"],
    )

    assert model["state"] == "ready"
    assert llm_result["state"] == "ready"
    assert llm_result["status"]["completion_ready"] is True
    assert llm.provision_calls == 1
    assert llm.start_calls == 1
    assert runtime.running is True
    assert transfer.opens == 1
    assert updates[-1] == (MAC_PROFILE, True)
    assert llm_ready_calls == [True]


@pytest.mark.asyncio
async def test_partial_llm_failure_preserves_verified_renderer_and_checkpoint(
    tmp_path,
):
    llm = FakeLlmRuntime(
        action="provision_managed",
        installed=False,
        running=False,
        provision_failures=1,
    )
    coordinator, runtime, transfer, updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
        llm_runtime=llm,
    )
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])
    result = await coordinator.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=preview["token"],
    )

    model = await coordinator.wait(result["operations"][0]["operation_id"])
    llm_result = await coordinator.wait_llm_operation(
        result["llm"]["operation"]["operation_id"],
    )

    assert model["state"] == "ready"
    assert updates[-1] == (MAC_PROFILE, True)
    assert runtime.running is True
    assert transfer.opens == 1
    assert llm_result["state"] == "failed"
    assert llm_result["error"]["retryable"] is True
    assert llm_result["allowed_actions"] == ["retry"]
    assert llm.stop_calls == 0


@pytest.mark.asyncio
async def test_combined_rerun_reuses_installs_without_redownload(tmp_path):
    llm = FakeLlmRuntime(
        action="provision_managed",
        installed=False,
        running=False,
    )
    first, _runtime, transfer, _updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
        llm_runtime=llm,
    )
    preview = await first.preview(variant_ids=[MAC_VARIANT])
    result = await first.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=preview["token"],
    )
    await first.wait(result["operations"][0]["operation_id"])
    await first.wait_llm_operation(
        result["llm"]["operation"]["operation_id"],
    )

    reopened_llm = FakeLlmRuntime(
        action="reuse_managed",
        installed=True,
        running=True,
    )
    reopened, _new_runtime, reopened_transfer, _new_updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
        llm_runtime=reopened_llm,
    )
    second_preview = await reopened.preview(variant_ids=[MAC_VARIANT])
    assert second_preview["llm"]["source_bytes"] == 0
    assert second_preview["llm"]["transfer_bytes"] == 0
    assert second_preview["llm"]["disk_bytes"] == 0
    assert (
        second_preview["llm"]["total_source_bytes"]
        == MACOS_QWEN_LLM_SPEC.server.size_bytes
        + MACOS_QWEN_LLM_SPEC.model.size_bytes
    )
    second = await reopened.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=second_preview["token"],
    )
    await reopened.wait(second["operations"][0]["operation_id"])

    assert second["llm"]["action"] == "reuse_managed"
    assert second["llm"]["operation"] is None
    assert transfer.opens == 1
    assert reopened_transfer.opens == 0
    assert reopened_llm.provision_calls == 0
    assert reopened_llm.start_calls == 0


@pytest.mark.asyncio
async def test_combined_confirm_freshly_verifies_owned_reuse(tmp_path):
    llm = FakeLlmRuntime(
        action="reuse_managed",
        installed=True,
        running=True,
    )
    coordinator, _runtime, _transfer, _updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
        llm_runtime=llm,
    )
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])
    result = await coordinator.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=preview["token"],
    )
    fresh_after_preview = llm.integrity_modes[-1:]

    assert result["llm"]["action"] == "reuse_managed"
    assert result["llm"]["operation"] is None
    assert fresh_after_preview == ["fresh"]


@pytest.mark.asyncio
async def test_renderer_loss_during_fresh_llm_confirmation_creates_nothing(
    tmp_path,
):
    llm = FakeLlmRuntime(
        action="provision_managed",
        installed=False,
        running=False,
    )
    coordinator, runtime, transfer, _updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
        llm_runtime=llm,
    )
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])
    original = coordinator._fresh_llm_confirmation

    async def stop_renderer_during_llm(selected):
        result = await original(selected)
        runtime.running = False
        return result

    coordinator._fresh_llm_confirmation = stop_renderer_during_llm
    with pytest.raises(SetupModelError) as exc:
        await coordinator.confirm(
            variant_ids=[MAC_VARIANT],
            preview_token=preview["token"],
        )

    assert exc.value.code == "RENDERER_AUTHORITY_UNVERIFIED"
    assert coordinator.downloads._operations == {}
    assert transfer.opens == 0
    assert llm.provision_calls == 0
    assert llm.start_calls == 0


@pytest.mark.asyncio
async def test_llm_observation_failure_does_not_block_renderer_controls(
    tmp_path,
):
    llm = FakeLlmRuntime(
        action="reuse_managed",
        installed=True,
        running=True,
    )
    coordinator, _runtime, transfer, _updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
        llm_runtime=llm,
    )
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])
    result = await coordinator.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=preview["token"],
    )
    operation_id = result["operations"][0]["operation_id"]
    await coordinator.wait(operation_id)

    async def unavailable(**_kwargs):
        raise TimeoutError("synthetic observation timeout")

    llm.plan = unavailable
    llm.status = unavailable
    await coordinator.refresh_profile_gate()
    verified = await coordinator.operation(
        "verify",
        "starter-image-sdxl",
        MAC_VARIANT,
    )
    completed = await coordinator.wait(verified["operation_id"])
    partial = await coordinator.plan()

    assert completed["state"] == "ready"
    assert transfer.opens == 1
    assert partial["runtime"]["ready"] is True
    assert partial["llm"]["partial"] is True
    assert partial["llm"]["source_bytes"] == 0
    assert partial["llm"]["reasons"][0]["code"] == (
        "LLM_RUNTIME_PLAN_UNAVAILABLE"
    )


@pytest.mark.asyncio
async def test_combined_llm_cancel_and_retry_are_recoverable(tmp_path):
    llm = FakeLlmRuntime(
        action="provision_managed",
        installed=False,
        running=False,
    )
    llm.provision_gate = asyncio.Event()
    coordinator, _runtime, _transfer, _updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
        llm_runtime=llm,
    )
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])
    result = await coordinator.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=preview["token"],
    )
    operation_id = result["llm"]["operation"]["operation_id"]

    cancelled = await coordinator.control_llm_operation(operation_id, "cancel")
    completed_cancel = await coordinator.wait_llm_operation(operation_id)
    llm.provision_gate.set()
    retried = await coordinator.control_llm_operation(operation_id, "retry")
    completed_retry = await coordinator.wait_llm_operation(operation_id)

    assert cancelled["cancel_requested"] is True
    assert completed_cancel["state"] == "cancelled"
    assert retried["state"] == "pending"
    assert completed_retry["state"] == "ready"
    assert llm.provision_calls == 1
    assert llm.start_calls == 1


@pytest.mark.asyncio
async def test_close_settles_running_llm_operation(tmp_path):
    llm = FakeLlmRuntime(
        action="provision_managed",
        installed=False,
        running=False,
    )
    llm.provision_gate = asyncio.Event()
    coordinator, _runtime, _transfer, _updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
        llm_runtime=llm,
    )
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])
    result = await coordinator.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=preview["token"],
    )
    operation_id = result["llm"]["operation"]["operation_id"]
    await asyncio.sleep(0)

    await coordinator.close()
    settled = await coordinator.llm_operation(operation_id)

    assert settled["state"] == "cancelled"
    assert settled["allowed_actions"] == ["retry"]
    assert llm.start_calls == 0


@pytest.mark.asyncio
async def test_external_llm_is_reused_or_partial_without_managed_takeover(
    tmp_path,
):
    llm = FakeLlmRuntime(
        action=None,
        installed=False,
        running=True,
        externally_configured=True,
    )
    coordinator, _runtime, transfer, updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
        llm_runtime=llm,
    )
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])
    result = await coordinator.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=preview["token"],
    )
    await coordinator.wait(result["operations"][0]["operation_id"])

    assert result["llm"]["action"] == "reuse_external"
    assert result["llm"]["operation"] is None
    assert llm.provision_calls == 0
    assert llm.start_calls == 0
    assert llm.stop_calls == 0
    assert transfer.opens == 1
    assert updates[-1] == (MAC_PROFILE, True)

    blocked_llm = FakeLlmRuntime(
        action=None,
        installed=False,
        running=False,
        externally_configured=True,
    )
    blocked, _blocked_runtime, blocked_transfer, blocked_updates = _coordinator(
        tmp_path / "blocked",
        action="reuse_managed",
        installed=True,
        running=True,
        llm_runtime=blocked_llm,
    )
    blocked_preview = await blocked.preview(variant_ids=[MAC_VARIANT])
    blocked_result = await blocked.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=blocked_preview["token"],
    )
    blocked_model = await blocked.wait(
        blocked_result["operations"][0]["operation_id"],
    )

    assert blocked_preview["llm"]["blocked"] is True
    assert blocked_result["llm"]["partial"] is True
    assert blocked_model["state"] == "ready"
    assert blocked_llm.provision_calls == 0
    assert blocked_llm.start_calls == 0
    assert blocked_llm.stop_calls == 0
    assert blocked_transfer.opens == 1
    assert blocked_updates[-1] == (MAC_PROFILE, True)


@pytest.mark.parametrize(
    ("action", "installed", "running", "install_calls", "start_calls"),
    [
        ("install_managed", False, False, 1, 1),
        ("start_managed", True, False, 0, 1),
        ("reuse_managed", True, True, 0, 0),
    ],
)
@pytest.mark.asyncio
async def test_one_confirmation_executes_exact_renderer_action(
    tmp_path,
    action,
    installed,
    running,
    install_calls,
    start_calls,
):
    coordinator, runtime, transfer, updates = _coordinator(
        tmp_path,
        action=action,
        installed=installed,
        running=running,
    )
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])

    assert preview["runtime"]["action"] == action
    assert preview["runtime"]["state"] in {"provisionable", "verified_mps"}
    assert preview["requested_variant_ids"] == [MAC_VARIANT]

    result = await coordinator.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=preview["token"],
    )
    completed = await coordinator.wait(result["operations"][0]["operation_id"])

    assert result["confirmed"] is True
    assert result["renderer"]["action"] == action
    assert result["renderer"]["status"]["completion_ready"] is True
    assert runtime.install_calls == install_calls
    assert runtime.start_calls == start_calls
    assert completed["state"] == "ready"
    assert transfer.opens == 1
    assert updates[-1] == (MAC_PROFILE, True)


@pytest.mark.asyncio
async def test_external_renderer_is_blocked_even_with_override(tmp_path):
    coordinator, runtime, transfer, updates = _coordinator(
        tmp_path,
        action=None,
        installed=False,
        running=True,
        external=True,
    )

    plan = await coordinator.plan()
    mac = next(
        item for item in plan["variants"]
        if item["variant_id"] == MAC_VARIANT
    )

    assert plan["blocked"] is True
    assert plan["runtime"]["state"] == "blocked"
    assert plan["runtime"]["actions"] == []
    reason = plan["runtime"]["reasons"][0]
    assert reason["code"] == "mps_external_runtime_unverified"
    assert "Stop the unverified renderer" in reason["remediation"]
    assert mac["selectable"] is False
    assert mac["fit"]["selected_variant_id"] is None
    assert updates == [(MAC_PROFILE, False)]
    with pytest.raises(SetupModelError, match="blocked Apple Silicon renderer"):
        await coordinator.preview(
            variant_ids=[MAC_VARIANT],
            override_exceeds_specs=True,
        )
    assert runtime.install_calls == 0
    assert runtime.start_calls == 0
    assert transfer.opens == 0


@pytest.mark.asyncio
async def test_below_recommendation_remains_explicitly_selectable(tmp_path, monkeypatch):
    def probe(**kwargs):
        facts = _hardware(**kwargs)
        facts["ram_total_mib"] = 16384
        facts["unified_memory_total_mib"] = 16384
        return facts

    coordinator, _runtime, _transfer, _updates = _coordinator(
        tmp_path,
        action="install_managed",
        installed=False,
        running=False,
    )
    monkeypatch.setattr(coordinator, "hardware_probe", probe)

    plan = await coordinator.plan()
    mac = next(
        item for item in plan["variants"]
        if item["variant_id"] == MAC_VARIANT
    )

    assert plan["blocked"] is False
    assert plan["recommended"] == []
    assert mac["verdict"] == "runs_slower"
    assert mac["selectable"] is True
    assert mac["requires_override"] is False
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])
    assert preview["requested_variant_ids"] == [MAC_VARIANT]


@pytest.mark.asyncio
async def test_renderer_failure_does_not_start_model_download(tmp_path):
    coordinator, runtime, transfer, updates = _coordinator(
        tmp_path,
        action="start_managed",
        installed=True,
        running=False,
    )

    async def fail_start():
        runtime.start_calls += 1
        raise RuntimeError("start failed")

    coordinator.renderer_starter = fail_start
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])

    with pytest.raises(SetupModelError, match="could not be started") as exc:
        await coordinator.confirm(
            variant_ids=[MAC_VARIANT],
            preview_token=preview["token"],
        )

    assert exc.value.code == "RENDERER_START_FAILED"
    assert transfer.opens == 0
    assert coordinator.downloads._operations == {}
    assert updates[-1] == (MAC_PROFILE, False)


@pytest.mark.asyncio
async def test_model_transfer_failure_is_retryable_after_renderer_is_ready(
    tmp_path,
):
    coordinator, _runtime, transfer, updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
    )
    transfer.failures_remaining = 1
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])
    result = await coordinator.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=preview["token"],
    )
    operation_id = result["operations"][0]["operation_id"]
    failed = await coordinator.wait(operation_id)

    assert failed["state"] == "failed"
    assert updates[-1] == (MAC_PROFILE, False)
    retried = await coordinator.control(operation_id, "retry")
    completed = await coordinator.wait(retried["operation_id"])

    assert completed["state"] == "ready"
    assert transfer.opens == 2
    assert updates[-1] == (MAC_PROFILE, True)


@pytest.mark.asyncio
async def test_scheduled_driver_settles_authority_loss_and_recovers(tmp_path):
    coordinator, runtime, transfer, updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
    )
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])
    result = await coordinator.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=preview["token"],
    )
    operation_id = result["operations"][0]["operation_id"]
    runtime.running = False

    failed = await coordinator.wait(operation_id)
    assert failed["state"] == "failed"
    assert failed["error"] == {
        "code": "RENDERER_AUTHORITY_UNVERIFIED",
        "file_id": None,
        "message": (
            "The managed MPS renderer lost verified ownership or endpoint "
            "readiness; model files were not changed."
        ),
        "retryable": True,
    }
    assert "retry" in failed["allowed_actions"]
    assert transfer.opens == 0
    assert updates[-1] == (MAC_PROFILE, False)

    runtime.running = True
    retried = await coordinator.control(operation_id, "retry")
    completed = await coordinator.wait(retried["operation_id"])

    assert completed["state"] == "ready"
    assert transfer.opens == 1
    assert updates[-1] == (MAC_PROFILE, True)


@pytest.mark.asyncio
async def test_driver_uses_full_readiness_once_across_multiple_batches(
    tmp_path,
    monkeypatch,
):
    coordinator, runtime, transfer, _updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
    )
    transfer.chunk_size = 1
    monkeypatch.setattr(coordinator, "_schedule", lambda _operation_id: None)
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])
    result = await coordinator.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=preview["token"],
    )
    operation_id = result["operations"][0]["operation_id"]
    runtime.plan_calls = 0
    runtime.status_calls = 0
    runtime.detect_calls = 0
    loop_thread = threading.get_ident()
    ownership_threads: list[int] = []

    def owned():
        ownership_threads.append(threading.get_ident())
        return runtime.running

    coordinator.managed_process = owned
    advance = coordinator.downloads.advance
    batches: list[int] = []

    def counted(*args, **kwargs):
        batches.append(1)
        return advance(*args, **kwargs)

    monkeypatch.setattr(coordinator.downloads, "advance", counted)

    completed = await coordinator._drive(operation_id)

    assert completed["state"] == "ready"
    assert runtime.plan_calls == 1
    assert runtime.status_calls == 1
    assert runtime.detect_calls == 2
    assert len(batches) > 1
    assert transfer.opens == 1
    assert ownership_threads
    assert all(thread_id != loop_thread for thread_id in ownership_threads)


@pytest.mark.asyncio
async def test_driver_rejects_cpu_only_continuation_without_new_transfer(
    tmp_path,
    monkeypatch,
):
    coordinator, runtime, transfer, updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
    )
    transfer.chunk_size = 1
    monkeypatch.setattr(coordinator, "_schedule", lambda _operation_id: None)
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])
    result = await coordinator.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=preview["token"],
    )
    operation_id = result["operations"][0]["operation_id"]
    original_detect = runtime.detect
    calls = 0

    async def cpu_after_first_batch(*, managed_process_owned=False):
        nonlocal calls
        calls += 1
        detection = await original_detect(
            managed_process_owned=managed_process_owned,
        )
        if calls == 2:
            return replace(
                detection,
                renderer_devices=(
                    {"type": "cpu", "name": "CPU fallback"},
                ),
            )
        return detection

    monkeypatch.setattr(runtime, "detect", cpu_after_first_batch)
    failed = await coordinator._drive(operation_id)

    assert failed["state"] == "failed"
    assert failed["error"]["code"] == "RENDERER_AUTHORITY_UNVERIFIED"
    assert "retry" in failed["allowed_actions"]
    assert transfer.opens == 1
    assert updates[-1] == (MAC_PROFILE, False)


@pytest.mark.asyncio
async def test_driver_lightweight_check_settles_mid_transfer_authority_loss(
    tmp_path,
    monkeypatch,
):
    coordinator, runtime, transfer, updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
    )
    transfer.chunk_size = 1
    monkeypatch.setattr(coordinator, "_schedule", lambda _operation_id: None)
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])
    result = await coordinator.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=preview["token"],
    )
    operation_id = result["operations"][0]["operation_id"]
    original_detect = runtime.detect
    calls = 0

    async def stop_before_second_detection(*, managed_process_owned=False):
        nonlocal calls
        calls += 1
        if calls == 2:
            runtime.running = False
        return await original_detect(
            managed_process_owned=managed_process_owned,
        )

    monkeypatch.setattr(runtime, "detect", stop_before_second_detection)
    failed = await coordinator._drive(operation_id)

    assert failed["state"] == "failed"
    assert failed["error"]["code"] == "RENDERER_AUTHORITY_UNVERIFIED"
    assert "retry" in failed["allowed_actions"]
    assert transfer.opens == 1
    assert updates[-1] == (MAC_PROFILE, False)


@pytest.mark.asyncio
async def test_stopped_preview_cannot_retry_failed_mac_transfer(tmp_path):
    coordinator, runtime, transfer, _updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
    )
    transfer.failures_remaining = 1
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])
    result = await coordinator.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=preview["token"],
    )
    operation_id = result["operations"][0]["operation_id"]
    assert (await coordinator.wait(operation_id))["state"] == "failed"

    runtime.running = False
    runtime.action = "start_managed"
    stopped_preview = await coordinator.preview(variant_ids=[MAC_VARIANT])
    assert (
        coordinator.resolver.resolve_for_sizing("checkpoints").filesystem_authority
        == "planned_local"
    )
    with pytest.raises(model_downloads.ModelDownloadError):
        coordinator.resolver.resolve("checkpoints")
    assert stopped_preview["runtime"]["action"] == "start_managed"

    with pytest.raises(SetupModelError) as exc:
        await coordinator.control(operation_id, "retry")

    assert exc.value.code == "RENDERER_AUTHORITY_UNVERIFIED"
    assert (await coordinator.snapshot(operation_id))["state"] == "failed"
    assert transfer.opens == 1


@pytest.mark.asyncio
async def test_stopped_preview_cannot_advance_queued_mac_transfer(
    tmp_path,
    monkeypatch,
):
    coordinator, runtime, transfer, _updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
    )
    monkeypatch.setattr(coordinator, "_schedule", lambda _operation_id: None)
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])
    result = await coordinator.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=preview["token"],
    )
    operation_id = result["operations"][0]["operation_id"]

    runtime.running = False
    runtime.action = "start_managed"
    await coordinator.preview(variant_ids=[MAC_VARIANT])

    with pytest.raises(SetupModelError) as exc:
        await coordinator.control(operation_id, "advance")

    assert exc.value.code == "RENDERER_AUTHORITY_UNVERIFIED"
    assert (await coordinator.snapshot(operation_id))["state"] == "pending"
    assert transfer.opens == 0


@pytest.mark.asyncio
async def test_stopped_preview_cannot_resume_paused_mac_transfer(
    tmp_path,
    monkeypatch,
):
    coordinator, runtime, transfer, _updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
    )
    monkeypatch.setattr(coordinator, "_schedule", lambda _operation_id: None)
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])
    result = await coordinator.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=preview["token"],
    )
    operation_id = result["operations"][0]["operation_id"]
    operation = coordinator.downloads._operations[operation_id]
    operation.state = "downloading"
    operation.files[0].state = "downloading"
    paused = await coordinator.control(operation_id, "pause")
    assert paused["state"] == "paused"

    runtime.running = False
    runtime.action = "start_managed"
    await coordinator.preview(variant_ids=[MAC_VARIANT])

    with pytest.raises(SetupModelError) as exc:
        await coordinator.control(operation_id, "resume")

    assert exc.value.code == "RENDERER_AUTHORITY_UNVERIFIED"
    assert (await coordinator.snapshot(operation_id))["state"] == "paused"
    assert transfer.opens == 0


@pytest.mark.asyncio
async def test_reopen_and_rerun_reuse_verified_file_without_redownload(
    tmp_path,
):
    first, _runtime, transfer, updates = _coordinator(
        tmp_path,
        action="install_managed",
        installed=False,
        running=False,
    )
    preview = await first.preview(variant_ids=[MAC_VARIANT])
    result = await first.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=preview["token"],
    )
    await first.wait(result["operations"][0]["operation_id"])
    assert transfer.opens == 1
    assert updates[-1] == (MAC_PROFILE, True)

    reopened, reopened_runtime, reopened_transfer, reopened_updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
    )
    second_preview = await reopened.preview(variant_ids=[MAC_VARIANT])
    second = await reopened.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=second_preview["token"],
    )
    completed = await reopened.wait(second["operations"][0]["operation_id"])

    assert completed["state"] == "ready"
    assert reopened_transfer.opens == 0
    assert reopened_runtime.install_calls == 0
    assert reopened_runtime.start_calls == 0
    assert reopened_updates[-1] == (MAC_PROFILE, True)


@pytest.mark.asyncio
async def test_profile_activation_rechecks_runtime_and_verified_checkpoint(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    registry = ProfileRegistry()
    registry.reload()
    coordinator, runtime, _transfer, _updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
    )
    coordinator.profile_gate = registry.set_runtime_profile_ready

    with pytest.raises(WorkflowError, match="disabled"):
        registry.get(MAC_PROFILE, check_models=False)
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])
    result = await coordinator.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=preview["token"],
    )
    await coordinator.wait(result["operations"][0]["operation_id"])
    assert registry.get(MAC_PROFILE).id == MAC_PROFILE

    checkpoint = runtime.models_root / (
        "checkpoints/sdxl_lightning_4step.safetensors"
    )
    checkpoint.unlink()
    await coordinator.refresh_profile_gate()
    with pytest.raises(WorkflowError, match="disabled"):
        registry.get(MAC_PROFILE, check_models=False)


@pytest.mark.asyncio
async def test_historical_ready_snapshot_cannot_refresh_changed_file_proof(
    tmp_path,
):
    coordinator, runtime, _transfer, updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
    )
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])
    result = await coordinator.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=preview["token"],
    )
    operation_id = result["operations"][0]["operation_id"]
    assert (await coordinator.wait(operation_id))["state"] == "ready"
    checkpoint = runtime.models_root / (
        "checkpoints/sdxl_lightning_4step.safetensors"
    )
    checkpoint.write_bytes(b"replacement-mac-checkpoint")
    await coordinator.refresh_profile_gate()
    assert updates[-1] == (MAC_PROFILE, False)

    historical = await coordinator.snapshot(operation_id)
    assert historical["state"] == "ready"
    assert updates[-1] == (MAC_PROFILE, False)


@pytest.mark.asyncio
async def test_fresh_coordinator_uses_durable_proof_and_rejects_changed_file(
    tmp_path,
):
    first, _runtime, transfer, updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
    )
    preview = await first.preview(variant_ids=[MAC_VARIANT])
    result = await first.confirm(
        variant_ids=[MAC_VARIANT],
        preview_token=preview["token"],
    )
    await first.wait(result["operations"][0]["operation_id"])
    assert updates[-1] == (MAC_PROFILE, True)

    reopened, runtime, reopened_transfer, reopened_updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
    )
    await reopened.refresh_profile_gate()
    assert reopened_updates[-1] == (MAC_PROFILE, True)
    assert reopened_transfer.opens == transfer.opens - 1 == 0

    checkpoint = runtime.models_root / (
        "checkpoints/sdxl_lightning_4step.safetensors"
    )
    checkpoint.write_bytes(b"changed-mac-checkpoint")
    await reopened.refresh_profile_gate()
    assert reopened_updates[-1] == (MAC_PROFILE, False)
    assert reopened_transfer.opens == 0


@pytest.mark.asyncio
async def test_explicit_verify_rejects_same_size_replacement_after_digest(
    tmp_path,
    monkeypatch,
):
    coordinator, runtime, _transfer, updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
    )
    checkpoint = runtime.models_root / (
        "checkpoints/sdxl_lightning_4step.safetensors"
    )
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    payload = b"verified-mac-checkpoint"
    checkpoint.write_bytes(payload)
    original = model_downloads._stream_sha256
    swapped = False

    def swap_after_digest(handle):
        nonlocal swapped
        digest = original(handle)
        if not swapped:
            swapped = True
            replacement = checkpoint.with_name(".checkpoint-replacement")
            replacement.write_bytes(b"x" * len(payload))
            replacement.replace(checkpoint)
        return digest

    monkeypatch.setattr(model_downloads, "_stream_sha256", swap_after_digest)
    operation = await coordinator.operation(
        "verify",
        "starter-image-sdxl",
        MAC_VARIANT,
    )
    completed = await coordinator.wait(operation["operation_id"])

    assert completed["state"] == "failed"
    assert updates[-1] == (MAC_PROFILE, False)
    assert not coordinator._verification_path.exists()


@pytest.mark.asyncio
async def test_receipt_recovery_rejects_same_size_replacement_after_digest(
    tmp_path,
    monkeypatch,
):
    coordinator, runtime, _transfer, updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
    )
    checkpoint = runtime.models_root / (
        "checkpoints/sdxl_lightning_4step.safetensors"
    )
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    payload = b"verified-mac-checkpoint"
    checkpoint.write_bytes(payload)
    original = model_downloads._stream_sha256
    swapped = False

    def swap_after_digest(handle):
        nonlocal swapped
        digest = original(handle)
        if not swapped:
            swapped = True
            replacement = checkpoint.with_name(".checkpoint-replacement")
            replacement.write_bytes(b"x" * len(payload))
            replacement.replace(checkpoint)
        return digest

    monkeypatch.setattr(model_downloads, "_stream_sha256", swap_after_digest)
    await coordinator.refresh_profile_gate()

    assert updates[-1] == (MAC_PROFILE, False)
    assert not coordinator._verification_path.exists()
    assert checkpoint.read_bytes() == b"x" * len(payload)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX FIFO unavailable")
def test_verified_artifact_rejects_fifo_without_blocking(tmp_path):
    fifo = tmp_path / "checkpoint-fifo"
    os.mkfifo(fifo)
    script = """
import hashlib
import sys
from pathlib import Path
from app.model_catalog import Artifact
from app.model_downloads import verified_artifact_identity

artifact = Artifact(
    id="fifo",
    role="checkpoint",
    repository="local",
    revision="test",
    source="fixture",
    destination="checkpoints/fifo",
    url="https://example.invalid/fifo",
    source_bytes=0,
    disk_bytes=0,
    sha256=hashlib.sha256(b"").hexdigest(),
    auth="none",
)
assert verified_artifact_identity(Path(sys.argv[1]), artifact) is None
"""
    completed = subprocess.run(
        [sys.executable, "-c", script, str(fifo)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert completed.returncode == 0, completed.stderr


@pytest.mark.asyncio
async def test_confirm_rechecks_write_authority_after_verified_wait(tmp_path):
    coordinator, runtime, transfer, _updates = _coordinator(
        tmp_path,
        action="start_managed",
        installed=True,
        running=False,
    )
    runtime.stop_after_verified = True
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])

    with pytest.raises(SetupModelError) as exc:
        await coordinator.confirm(
            variant_ids=[MAC_VARIANT],
            preview_token=preview["token"],
        )

    assert exc.value.code == "RENDERER_AUTHORITY_UNVERIFIED"
    assert transfer.opens == 0
    assert coordinator.downloads._operations == {}
    assert runtime.start_calls == 1


@pytest.mark.asyncio
async def test_stopped_managed_plan_uses_planned_roots_before_start(
    tmp_path,
    monkeypatch,
):
    coordinator, runtime, transfer, _updates = _coordinator(
        tmp_path,
        action="start_managed",
        installed=True,
        running=False,
    )

    async def stopped_detection(*, managed_process_owned=False):
        (runtime.models_root / "checkpoints").mkdir(parents=True, exist_ok=True)
        return RuntimeDetection(
            kind="adopted",
            reachable=False,
            installed=True,
            url=runtime.url,
            managed_root=str(runtime.managed_root),
            comfy_revision=MACOS_MPS_RUNTIME_SPEC.comfyui.revision,
            custom_nodes=(),
            model_folders={},
            renderer_devices=(),
            filesystem_authority="unknown",
        )

    monkeypatch.setattr(runtime, "detect", stopped_detection)
    preview = await coordinator.preview(variant_ids=[MAC_VARIANT])
    assert preview["runtime"]["action"] == "start_managed"

    async def fail_start():
        runtime.start_calls += 1
        raise RuntimeError("start failed")

    coordinator.renderer_starter = fail_start
    with pytest.raises(SetupModelError) as exc:
        await coordinator.confirm(
            variant_ids=[MAC_VARIANT],
            preview_token=preview["token"],
        )
    assert exc.value.code == "RENDERER_START_FAILED"
    assert transfer.opens == 0


@pytest.mark.parametrize("action", ["install", "verify", "repair"])
@pytest.mark.asyncio
async def test_direct_mac_operation_requires_verified_renderer(
    tmp_path,
    action,
):
    coordinator, runtime, transfer, _updates = _coordinator(
        tmp_path,
        action="install_managed",
        installed=False,
        running=False,
    )

    with pytest.raises(SetupModelError) as exc:
        await coordinator.operation(
            action,
            "starter-image-sdxl",
            MAC_VARIANT,
            override_exceeds_specs=True,
        )

    assert exc.value.code == "RENDERER_NOT_READY"
    assert runtime.install_calls == 0
    assert runtime.start_calls == 0
    assert transfer.opens == 0


def test_mac_profile_stays_disabled_without_runtime_and_checkpoint_gate(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    registry = ProfileRegistry()
    registry.reload()

    with pytest.raises(WorkflowError, match="disabled"):
        registry.get(MAC_PROFILE, check_models=False)
    registry.set_runtime_profile_ready(MAC_PROFILE, True)
    assert registry.get(MAC_PROFILE, check_models=False).runtime == {
        "id": "macos-arm64-mps",
        "backend": "mps",
    }
    registry.set_runtime_profile_ready(MAC_PROFILE, False)
    with pytest.raises(WorkflowError, match="disabled"):
        registry.get(MAC_PROFILE, check_models=False)


def test_stack_selects_only_native_arm64_macos_runtime(monkeypatch):
    monkeypatch.setattr(stack.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(stack.platform, "machine", lambda: "arm64")
    assert stack.managed_runtime_spec_for_host() is MACOS_MPS_RUNTIME_SPEC

    monkeypatch.setattr(stack.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(stack.platform, "machine", lambda: "x86_64")
    assert (
        stack.managed_runtime_spec_for_host()
        is not MACOS_MPS_RUNTIME_SPEC
    )

    monkeypatch.setattr(stack.platform, "system", lambda: "Linux")
    monkeypatch.setattr(stack.platform, "machine", lambda: "arm64")
    assert (
        stack.managed_runtime_spec_for_host()
        is not MACOS_MPS_RUNTIME_SPEC
    )


@pytest.mark.asyncio
async def test_confirm_llm_setup_starts_local_qwen_without_renderer(tmp_path):
    llm = FakeLlmRuntime(
        action="provision_managed",
        installed=False,
        running=False,
    )
    coordinator, _runtime, _transfer, _updates = _coordinator(
        tmp_path,
        action=None,
        installed=False,
        running=True,
        external=True,
        llm_runtime=llm,
    )

    result = await coordinator.confirm_llm_setup()

    assert result["operation"]["kind"] == "llm_setup"
    operation_id = result["operation"]["operation_id"]
    completed = await coordinator.wait_llm_operation(operation_id)
    assert completed["state"] == "ready"
    assert llm.installed is True
    assert llm.running is True


def test_cli_setup_plan_names_exact_managed_action():
    from app.cli import _print_setup_plan

    stream = io.StringIO()
    _print_setup_plan(
        {
            "hardware": {"os": "macos", "arch": "arm64"},
            "runtime": {
                "ready": False,
                "install": True,
                "blocked": False,
                "action": "install_managed",
            },
            "llm": {
                "ready": False,
                "kind": "managed",
                "action": "provision_managed",
                "source_bytes": 123,
                "disk_bytes": 456,
            },
            "recommended": [MAC_VARIANT],
            "variants": [{
                "bundle_id": "starter-image-sdxl",
                "variant_id": MAC_VARIANT,
                "fit_label": "Recommended",
            }],
        },
        stream=stream,
    )

    text = stream.getvalue()
    assert "ComfyUI: managed install + start" in text
    assert "Local Qwen: managed provision + start" in text
    assert "Local Qwen transfer: 123 bytes; disk: 456 bytes" in text
    assert f"Selected: {MAC_VARIANT}" in text


def test_cli_setup_preserves_selected_renderer_blocker_guidance(
    tmp_path,
    monkeypatch,
    capsys,
):
    coordinator, _runtime, _transfer, _updates = _coordinator(
        tmp_path,
        action=None,
        installed=False,
        running=True,
        external=True,
    )
    monkeypatch.setattr(cli, "_model_coordinator", lambda: coordinator)

    assert cli.main(["setup", "--variant", MAC_VARIANT, "--plan"]) == 0
    planned = capsys.readouterr()
    assert "mps_external_runtime_unverified" in planned.out
    assert "Stop the unverified renderer" in planned.out
    assert f"Selected: {MAC_VARIANT}" in planned.out

    assert cli.main(["setup", "--variant", MAC_VARIANT, "--yes"]) == 1
    blocked = capsys.readouterr()
    assert "mps_external_runtime_unverified" in blocked.err
    assert "Stop the unverified renderer" in blocked.err
    assert "Setup is blocked:" in blocked.err


@pytest.mark.asyncio
async def test_setup_api_serializes_renderer_action_and_requires_preview_token(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    from fastapi.testclient import TestClient

    from app import main

    coordinator, _runtime, _transfer, _updates = _coordinator(
        tmp_path,
        action="start_managed",
        installed=True,
        running=False,
    )
    monkeypatch.setattr(main, "model_setup", coordinator)
    with TestClient(main.app) as client:
        plan = client.get("/api/setup")
        preview = client.post(
            "/api/setup/preview",
            json={"variant_ids": [MAC_VARIANT]},
        )
        missing_token = client.post(
            "/api/setup",
            json={"variant_ids": [MAC_VARIANT]},
        )

    assert plan.status_code == 200
    assert plan.json()["runtime"]["action"] == "start_managed"
    assert preview.status_code == 200
    assert preview.json()["runtime"]["contract"] == "kiyora-comfy-runtime-plan-v1"
    assert preview.json()["runtime"]["actions"] == ["start_managed"]
    assert missing_token.status_code == 409
    assert missing_token.json()["detail"]["code"] == "SETUP_PREVIEW_CHANGED"


@pytest.mark.asyncio
async def test_setup_api_exposes_llm_plan_and_operation(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    from fastapi.testclient import TestClient

    from app import main

    llm = FakeLlmRuntime(
        action="provision_managed",
        installed=False,
        running=False,
    )
    coordinator, _runtime, _transfer, _updates = _coordinator(
        tmp_path,
        action="reuse_managed",
        installed=True,
        running=True,
        llm_runtime=llm,
    )
    monkeypatch.setattr(main, "model_setup", coordinator)
    with TestClient(main.app) as client:
        preview = client.post(
            "/api/setup/preview",
            json={"variant_ids": [MAC_VARIANT]},
        ).json()
        catalog = client.get("/api/models").json()
        result = client.post(
            "/api/setup",
            json={
                "variant_ids": [MAC_VARIANT],
                "preview_token": preview["token"],
            },
        ).json()
        operation_id = result["llm"]["operation"]["operation_id"]
        operation = client.get(
            f"/api/setup/llm/operations/{operation_id}",
        )

    assert preview["llm"]["provider_id"] == "qwen-local"
    assert preview["llm"]["wire_model_id"] == "qwen3"
    assert catalog["llm"]["runtime_id"] == "macos-arm64-metal-qwen"
    assert operation.status_code == 200
    assert operation.json()["kind"] == "llm_setup"


def test_cli_reports_reuse_transfer_and_partial_setup(
    tmp_path,
    monkeypatch,
    capsys,
):
    from app import cli

    stream = io.StringIO()
    cli._print_setup_plan(
        {
            "hardware": {"os": "macos", "arch": "arm64"},
            "runtime": {
                "ready": True,
                "install": False,
                "blocked": False,
            },
            "llm": {
                "ready": True,
                "kind": "managed",
                "action": "reuse_managed",
                "source_bytes": 0,
                "disk_bytes": 0,
            },
            "recommended": [MAC_VARIANT],
            "variants": [],
        },
        stream=stream,
    )
    assert "Local Qwen: ready (managed)" in stream.getvalue()
    assert "Local Qwen transfer: 0 bytes; disk: 0 bytes" in stream.getvalue()

    class PartialCoordinator:
        async def preview(self, **_kwargs):
            return {
                "token": "token",
                "blocked": False,
                "requested_variant_ids": [],
            }

        async def confirm(self, **_kwargs):
            return {
                "confirmed": True,
                "operations": [],
                "llm": {
                    "partial": True,
                    "operation": None,
                    "reasons": [{
                        "message": "Configured external Qwen is unavailable.",
                    }],
                },
            }

    monkeypatch.setattr(cli, "_model_coordinator", PartialCoordinator)
    assert cli.main(["setup", "--yes"]) == 0
    assert "Setup partial: Configured external Qwen is unavailable." in (
        capsys.readouterr().out
    )


def test_runbook_pins_exact_wheel_renderer_only_acceptance():
    document = (ROOT / "docs" / "project" / "v1-qualification.md").read_text(
        encoding="utf-8"
    )

    assert 'MAC_VARIANT="starter-image-sdxl-4step-mac"' in document
    assert '["install_managed"],' in document
    assert '["start_managed"],' in document
    assert '["reuse_managed"],' in document
    assert "APPROVED_WHEEL_SHA256" in document
    assert "local Qwen/Metal provisioning, Kira and Enhance remain `UNRUN`" in document
    assert "kiyora free --llm" in document
    assert 'llm["wire_model_id"] == "qwen3"' in document
