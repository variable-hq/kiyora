from __future__ import annotations

import dataclasses
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import setup_repair
from app.model_catalog import load_catalog
from app.setup_repair import SetupRepairError, SetupRepairService

ROOT = Path(__file__).parents[1]
CATALOG_PATH = ROOT / "models" / "catalog.json"


class FakeRuntimeManager:
    def __init__(self, models_root: Path) -> None:
        self.models_root = models_root


class FakeModelSetup:
    def __init__(
        self,
        tmp_path: Path,
        plan: dict,
        *,
        preview_result: dict | None = None,
        confirm_result: dict | None = None,
        llm_result: dict | None = None,
    ) -> None:
        self.catalog = load_catalog(CATALOG_PATH)
        self.runtime_manager = FakeRuntimeManager(tmp_path / "models")
        self._plan = plan
        self.preview_result = preview_result or {}
        self.confirm_result = confirm_result or {}
        self.llm_result = llm_result or {}
        self.preview_calls: list[dict] = []
        self.confirm_calls: list[dict] = []
        self.llm_calls = 0

    async def plan(self):
        return self._plan

    async def preview(self, **kwargs):
        self.preview_calls.append(kwargs)
        return self.preview_result

    async def confirm(self, **kwargs):
        self.confirm_calls.append(kwargs)
        return self.confirm_result

    async def confirm_llm_setup(self, *, expected_action=None):
        self.llm_calls += 1
        self.llm_expected_actions = getattr(self, "llm_expected_actions", [])
        self.llm_expected_actions.append(expected_action)
        return self.llm_result


class FakeStackManager:
    def __init__(self, *, comfy: str = "running", llm: str = "running") -> None:
        self._status = {
            "services": {
                "comfy": {"id": "comfy", "state": comfy},
                "llm": {"id": "llm", "state": llm},
            },
            "on": comfy in {"running", "starting"} or llm in {"running", "starting"},
            "ready": comfy == "running" and llm == "running",
            "summary": "ready" if comfy == "running" and llm == "running" else "partial",
        }
        self.start_calls: list[str] = []

    async def all_status(self):
        return self._status

    async def start(self, service_id: str):
        self.start_calls.append(service_id)
        self._status["services"][service_id]["state"] = "starting"
        return {"id": service_id, "state": "starting"}


def _plan(
    *,
    runtime: dict | None = None,
    llm: dict | None = None,
    recommended: list[str] | None = None,
    blocked: bool = False,
) -> dict:
    return {
        "hardware": {"os": "macos", "arch": "arm64"},
        "blocked": blocked,
        "runtime": runtime
        if runtime is not None
        else {
            "ready": False,
            "blocked": False,
            "install": True,
            "state": "provisionable",
            "action": "install_managed",
            "actions": ["install_managed"],
            "reasons": [],
        },
        "llm": llm
        if llm is not None
        else {
            "ready": False,
            "blocked": False,
            "state": "unavailable",
            "action": "provision_managed",
            "actions": ["provision_managed"],
            "reasons": [],
            "source_bytes": 123,
            "disk_bytes": 456,
        },
        "recommended": recommended or [],
        "variants": [],
    }


def _service(tmp_path: Path, plan: dict, *, registry=None, **kwargs):
    model_setup = FakeModelSetup(tmp_path, plan, **kwargs)
    stack_manager = FakeStackManager()
    service = SetupRepairService(
        model_setup=model_setup,  # type: ignore[arg-type]
        stack_manager=stack_manager,  # type: ignore[arg-type]
        registry=registry,
    )
    return service, model_setup, stack_manager


def _ready_runtime() -> dict:
    return {
        "ready": True,
        "blocked": False,
        "install": False,
        "completion_ready": True,
        "reasons": [],
    }


def _ready_llm() -> dict:
    return {
        "ready": True,
        "blocked": False,
        "state": "ready",
        "actions": [],
        "reasons": [],
    }


def _registry_at(monkeypatch, models_root: Path):
    from app.workflows import ProfileRegistry

    monkeypatch.setattr(setup_repair.config, "MODELS_DIR", models_root)
    monkeypatch.setattr(setup_repair.config, "MODEL_PATHS", ())
    registry = ProfileRegistry()
    registry.reload()
    return registry


def _write_model(models_root: Path, relative: str, size: int = 5) -> Path:
    path = models_root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


@pytest.mark.asyncio
async def test_plan_offers_setup_for_incomplete_runtime_llm_and_models(tmp_path):
    service, model_setup, _stack = _service(
        tmp_path,
        _plan(recommended=["starter-image-sdxl-4step"]),
    )

    plan = await service.plan()

    assert plan["needed"] is True
    assert plan["label"] == "Setup"
    assert plan["confirm_label"] == "Run setup"
    assert plan["token"]
    codes = {issue["code"] for issue in plan["issues"]}
    assert {"runtime_setup_needed", "llm_setup_needed", "model_missing"} <= codes
    action = next(item for item in plan["actions"] if item["id"] == "run_setup")
    assert any("ComfyUI runtime" in step for step in action["steps"])
    assert any("SDXL" in step for step in action["steps"])
    assert any("Local Qwen" in step for step in action["steps"])
    assert model_setup.preview_calls == []
    assert model_setup.confirm_calls == []
    assert model_setup.llm_calls == 0


@pytest.mark.asyncio
async def test_plan_lists_every_selected_variant_confirmation_may_fetch(
    tmp_path,
):
    present = tmp_path / "models" / "checkpoints" / "b.safetensors"
    present.parent.mkdir(parents=True)
    present.write_bytes(b"12345")
    bundle = SimpleNamespace(id="starter")
    artifact_a = SimpleNamespace(
        destination="checkpoints/a.safetensors",
        source_bytes=5,
    )
    artifact_b = SimpleNamespace(
        destination="checkpoints/b.safetensors",
        source_bytes=5,
    )
    variant_a = SimpleNamespace(
        id="variant-a",
        name="Model A",
        artifacts=(artifact_a,),
    )
    variant_b = SimpleNamespace(
        id="variant-b",
        name="Model B",
        artifacts=(artifact_b,),
    )
    variants = {
        "variant-a": (bundle, variant_a),
        "variant-b": (bundle, variant_b),
    }
    catalog = SimpleNamespace(variant=lambda variant_id: variants.get(variant_id))
    model_setup = FakeModelSetup(
        tmp_path,
        _plan(recommended=["variant-a", "variant-b"]),
    )
    service = SetupRepairService(
        model_setup=model_setup,  # type: ignore[arg-type]
        stack_manager=FakeStackManager(),  # type: ignore[arg-type]
        catalog=catalog,
    )

    plan = await service.plan()

    action = next(
        item for item in plan["actions"] if item["id"] == "run_setup"
    )
    assert "Download or verify Model A" in action["steps"]
    assert "Download or verify Model B" in action["steps"]


@pytest.mark.asyncio
async def test_blocked_runtime_still_offers_local_qwen_setup(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(
        setup_repair.setup_guidance.platform,
        "system",
        lambda: "Darwin",
    )
    runtime = {
        "ready": False,
        "blocked": True,
        "state": "blocked",
        "actions": [],
        "reasons": [{
            "code": "python_unavailable",
            "blocking": True,
            "message": "Python is required to create the managed runtime environment.",
            "detected": "python3.12",
            "required": "python",
        }],
    }
    service, _model_setup, _stack = _service(
        tmp_path,
        _plan(runtime=runtime, blocked=True),
    )

    plan = await service.plan()

    assert plan["needed"] is True
    assert plan["label"] == "Setup"
    assert [action["id"] for action in plan["actions"]] == ["llm_setup"]
    issue = next(
        item for item in plan["issues"]
        if item["code"] == "python_unavailable"
    )
    assert issue["fixable"] is False
    assert "brew install python@3.12" in issue["remediation"]
    llm_issue = next(
        item for item in plan["issues"]
        if item["code"] == "llm_setup_needed"
    )
    assert llm_issue["fixable"] is True


@pytest.mark.asyncio
async def test_plan_recognizes_models_in_reported_external_folders(tmp_path):
    external = tmp_path / "external-comfy"
    checkpoint = external / "checkpoints" / "model.safetensors"
    checkpoint.parent.mkdir(parents=True)
    checkpoint.write_bytes(b"12345")
    artifact = type(
        "Artifact",
        (),
        {"destination": "checkpoints/model.safetensors", "source_bytes": 5},
    )()
    variant = type(
        "Variant",
        (),
        {"id": "starter-image-sdxl-4step", "name": "External model", "artifacts": (artifact,)},
    )()
    bundle = type("Bundle", (), {"id": "starter-image-sdxl"})()
    catalog = type(
        "Catalog",
        (),
        {"variant": lambda self, variant_id: (bundle, variant)},
    )()
    runtime = {
        "ready": True,
        "blocked": False,
        "install": False,
        "completion_ready": True,
        "model_folders": {"checkpoints": [str(checkpoint.parent)]},
        "reasons": [],
    }
    llm = {
        "ready": True,
        "blocked": False,
        "state": "ready",
        "actions": [],
        "reasons": [],
    }
    model_setup = FakeModelSetup(
        tmp_path,
        _plan(
            runtime=runtime,
            llm=llm,
            recommended=["starter-image-sdxl-4step"],
        ),
    )
    service = SetupRepairService(
        model_setup=model_setup,  # type: ignore[arg-type]
        stack_manager=FakeStackManager(),  # type: ignore[arg-type]
        catalog=catalog,
    )

    plan = await service.plan()

    assert plan["needed"] is False
    assert not any(
        issue["code"] in {"model_missing", "model_incomplete"}
        for issue in plan["issues"]
    )


@pytest.mark.asyncio
async def test_missing_starter_reported_when_no_local_profile_is_usable(
    tmp_path,
    monkeypatch,
):
    models_root = tmp_path / "models"
    registry = _registry_at(monkeypatch, models_root)
    service, _model_setup, _stack = _service(
        tmp_path,
        _plan(
            runtime=_ready_runtime(),
            llm=_ready_llm(),
            recommended=["starter-image-sdxl-4step"],
        ),
        registry=registry,
    )

    plan = await service.plan()

    assert plan["needed"] is True
    issue = next(
        item for item in plan["issues"]
        if item["code"] == "model_missing"
    )
    assert issue["fixable"] is True
    action = next(item for item in plan["actions"] if item["id"] == "run_setup")
    assert action["kind"] == "repair"
    assert any("SDXL Lightning 4-step" in step for step in action["steps"])


@pytest.mark.asyncio
async def test_upscaler_only_does_not_count_as_a_usable_local_profile(
    tmp_path,
    monkeypatch,
):
    models_root = tmp_path / "models"
    _write_model(models_root, "upscale_models/RealESRGAN_x4.pth")
    registry = _registry_at(monkeypatch, models_root)
    upscale = registry.profiles["upscale"]
    assert upscale.category == "Utility"
    assert upscale.utility is None
    service, _model_setup, _stack = _service(
        tmp_path,
        _plan(
            runtime=_ready_runtime(),
            llm=_ready_llm(),
            recommended=["starter-image-sdxl-4step"],
        ),
        registry=registry,
    )

    plan = await service.plan()

    assert plan["needed"] is True
    issue = next(
        item for item in plan["issues"]
        if item["code"] == "model_missing"
    )
    assert issue["fixable"] is True
    action = next(item for item in plan["actions"] if item["id"] == "run_setup")
    assert action["kind"] == "repair"


@pytest.mark.asyncio
async def test_missing_starter_ignored_when_another_local_profile_is_usable(
    tmp_path,
    monkeypatch,
):
    models_root = tmp_path / "models"
    _write_model(models_root, "checkpoints/sd_xl_base_1.0.safetensors")
    _write_model(models_root, "loras/sdxl_lightning_4step_lora.safetensors")
    registry = _registry_at(monkeypatch, models_root)
    service, _model_setup, _stack = _service(
        tmp_path,
        _plan(
            runtime=_ready_runtime(),
            llm=_ready_llm(),
            recommended=["starter-image-sdxl-4step"],
        ),
        registry=registry,
    )

    plan = await service.plan()

    assert plan["needed"] is False
    assert plan["issues"] == []
    assert plan["actions"] == []


@pytest.mark.asyncio
async def test_truncated_starter_is_reported_with_usable_profile(
    tmp_path,
    monkeypatch,
):
    models_root = tmp_path / "models"
    _write_model(models_root, "checkpoints/sd_xl_base_1.0.safetensors")
    _write_model(models_root, "loras/sdxl_lightning_4step_lora.safetensors")
    _write_model(
        models_root,
        "checkpoints/sdxl_lightning_4step.safetensors",
        size=5,
    )
    registry = _registry_at(monkeypatch, models_root)
    service, _model_setup, _stack = _service(
        tmp_path,
        _plan(
            runtime=_ready_runtime(),
            llm=_ready_llm(),
            recommended=["starter-image-sdxl-4step"],
        ),
        registry=registry,
    )

    plan = await service.plan()

    assert plan["needed"] is True
    issue = next(
        item for item in plan["issues"]
        if item["code"] == "model_incomplete"
    )
    assert issue["fixable"] is True
    assert issue["details"] == ["checkpoints/sdxl_lightning_4step.safetensors"]
    action = next(item for item in plan["actions"] if item["id"] == "run_setup")
    assert action["kind"] == "repair"


@pytest.mark.asyncio
async def test_plan_is_clear_when_setup_is_complete(tmp_path):
    runtime = {
        "ready": True,
        "blocked": False,
        "install": False,
        "completion_ready": True,
        "reasons": [],
    }
    llm = {
        "ready": True,
        "blocked": False,
        "state": "ready",
        "actions": [],
        "reasons": [],
    }
    service, _model_setup, _stack = _service(
        tmp_path,
        _plan(runtime=runtime, llm=llm),
    )

    plan = await service.plan()

    assert plan["needed"] is False
    assert plan["issues"] == []
    assert plan["actions"] == []


@pytest.mark.asyncio
async def test_execute_requires_confirmation_and_matching_plan(tmp_path):
    runtime = {
        "ready": False,
        "blocked": True,
        "state": "blocked",
        "actions": [],
        "reasons": [{
            "code": "python_unavailable",
            "blocking": True,
            "message": "Python is required.",
            "detected": "python3.12",
            "required": "python",
        }],
    }
    service, _model_setup, _stack = _service(
        tmp_path,
        _plan(runtime=runtime, blocked=True),
    )
    plan = await service.plan()

    with pytest.raises(SetupRepairError, match="confirm"):
        await service.execute(confirmed=False, plan_token=plan["token"])
    with pytest.raises(SetupRepairError, match="changed"):
        await service.execute(confirmed=True, plan_token="stale-token")


@pytest.mark.asyncio
async def test_execute_runs_confirmed_run_setup_actions(tmp_path):
    runtime = {
        "ready": False,
        "blocked": False,
        "install": True,
        "state": "provisionable",
        "action": "install_managed",
        "actions": ["install_managed"],
        "reasons": [],
    }
    llm = {
        "ready": False,
        "blocked": False,
        "state": "unavailable",
        "action": "provision_managed",
        "actions": ["provision_managed"],
        "reasons": [],
    }
    preview_result = {
        "token": "preview-token",
        "input_variant_ids": ["starter-image-sdxl-4step"],
        "requested_variant_ids": ["starter-image-sdxl-4step"],
        "override_exceeds_specs": False,
    }
    confirm_result = {
        "confirmed": True,
        "renderer": {"action": "install_managed"},
        "operations": [{
            "operation_id": "model-op-1",
            "variant_id": "starter-image-sdxl-4step",
        }],
        "llm": {"operation": {"operation_id": "llm-op-1"}},
    }
    service, model_setup, _stack = _service(
        tmp_path,
        _plan(
            runtime=runtime,
            llm=llm,
            recommended=["starter-image-sdxl-4step"],
        ),
        preview_result=preview_result,
        confirm_result=confirm_result,
    )
    plan = await service.plan()
    action = plan["actions"][0]
    assert action["id"] == "run_setup"

    result = await service.execute(confirmed=True, plan_token=plan["token"])

    assert model_setup.preview_calls == [{
        "variant_ids": ["starter-image-sdxl-4step"],
        "override_exceeds_specs": False,
    }]
    assert model_setup.confirm_calls == [{
        "variant_ids": ["starter-image-sdxl-4step"],
        "override_exceeds_specs": False,
        "preview_token": "preview-token",
    }]
    assert result["ok"] is True
    assert "Settings → Models" in result["summary"]
    operations = result["results"][0]["operations"]
    assert [item["operation_id"] for item in operations] == [
        "model-op-1",
        "llm-op-1",
    ]


@pytest.mark.asyncio
async def test_execute_rejects_changed_variant_selection_with_same_issue_codes(
    tmp_path,
):
    service, model_setup, _stack = _service(
        tmp_path,
        _plan(recommended=["starter-image-sdxl-4step"]),
    )
    plan = await service.plan()

    model_setup._plan["recommended"] = ["starter-video-wan22-t2v-14b"]
    changed = await service.plan()

    assert [action["id"] for action in changed["actions"]] == [
        action["id"] for action in plan["actions"]
    ]
    assert [issue["code"] for issue in changed["issues"]] == [
        issue["code"] for issue in plan["issues"]
    ]
    assert changed["token"] != plan["token"]
    with pytest.raises(SetupRepairError, match="changed") as exc:
        await service.execute(confirmed=True, plan_token=plan["token"])
    assert exc.value.code == "SETUP_REPAIR_PLAN_CHANGED"
    assert model_setup.preview_calls == []
    assert model_setup.confirm_calls == []


@pytest.mark.asyncio
async def test_execute_runs_confirmed_llm_setup(tmp_path):
    runtime = {
        "ready": False,
        "blocked": True,
        "state": "blocked",
        "actions": [],
        "reasons": [{
            "code": "python_unavailable",
            "blocking": True,
            "message": "Python is required.",
        }],
    }
    service, model_setup, _stack = _service(
        tmp_path,
        _plan(runtime=runtime, blocked=True),
        llm_result={
            "operation": {
                "kind": "llm_setup",
                "operation_id": "llm-op-2",
                "state": "pending",
            },
        },
    )
    plan = await service.plan()

    result = await service.execute(confirmed=True, plan_token=plan["token"])

    assert model_setup.llm_calls == 1
    assert model_setup.llm_expected_actions == ["provision_managed"]
    assert result["ok"] is True
    assert result["results"][0]["id"] == "llm_setup"
    assert result["results"][0]["operations"] == [{
        "kind": "llm_setup",
        "operation_id": "llm-op-2",
    }]
    assert "Local Qwen setup started" in result["summary"]


@pytest.mark.asyncio
async def test_execute_starts_non_mps_runtime_after_install(tmp_path):
    runtime = {
        "ready": False,
        "blocked": False,
        "install": True,
        "start": True,
        "state": "provisionable",
        "actions": ["install_managed"],
        "reasons": [],
    }
    service, model_setup, stack_manager = _service(
        tmp_path,
        _plan(
            runtime=runtime,
            recommended=["starter-image-sdxl-4step"],
        ),
        preview_result={
            "token": "preview-token",
            "input_variant_ids": ["starter-image-sdxl-4step"],
            "requested_variant_ids": ["starter-image-sdxl-4step"],
            "override_exceeds_specs": False,
        },
        confirm_result={
            "confirmed": True,
            "runtime": {"action": "install", "status": "ready"},
            "renderer": None,
            "start": {"state": "running"},
            "operations": [],
            "llm": {"ready": True, "operation": None},
        },
    )
    stack_manager._status = {
        "services": {
            "comfy": {"id": "comfy", "state": "stopped"},
            "llm": {"id": "llm", "state": "running"},
        },
        "on": True,
        "ready": False,
        "summary": "partial",
    }
    plan = await service.plan()
    action = plan["actions"][0]
    assert action["id"] == "run_setup"
    assert any("Install and start" in step for step in action["steps"])

    result = await service.execute(confirmed=True, plan_token=plan["token"])

    assert model_setup.preview_calls == [{
        "variant_ids": ["starter-image-sdxl-4step"],
        "override_exceeds_specs": False,
    }]
    # Model setup starts ComfyUI and waits for it; repair must not start it again.
    assert stack_manager.start_calls == []
    assert result["ok"] is True
    assert "ComfyUI running" in result["summary"]


@pytest.mark.asyncio
async def test_run_setup_covers_starting_an_installed_stopped_runtime(tmp_path):
    runtime = {
        "ready": True,
        "blocked": False,
        "install": False,
        "installed": True,
        "start": True,
        "reasons": [],
    }
    service, _model_setup, _stack_manager = _service(
        tmp_path,
        _plan(runtime=runtime, recommended=["starter-image-sdxl-4step"]),
    )
    _stack_manager._status["services"]["comfy"]["state"] = "stopped"

    plan = await service.plan()

    run_setup = next(a for a in plan["actions"] if a["id"] == "run_setup")
    assert "Start ComfyUI (managed runtime)" in run_setup["steps"]
    assert "start_comfy" not in {action["id"] for action in plan["actions"]}
    issue = next(i for i in plan["issues"] if i["code"] == "comfy_not_running")
    assert issue["fixable"] is True


@pytest.mark.asyncio
async def test_runtime_only_plan_does_not_offer_run_setup(tmp_path):
    runtime = {
        "ready": False,
        "blocked": False,
        "install": True,
        "state": "provisionable",
        "actions": ["install_managed"],
        "reasons": [],
    }
    runtime_llm = {
        "ready": True,
        "blocked": False,
        "state": "ready",
        "actions": [],
        "reasons": [],
    }
    service, model_setup, _stack = _service(
        tmp_path,
        _plan(runtime=runtime, llm=runtime_llm, recommended=[]),
    )

    plan = await service.plan()

    assert not any(action["id"] == "run_setup" for action in plan["actions"])
    issue = next(
        issue for issue in plan["issues"]
        if issue["code"] == "runtime_setup_needed"
    )
    assert issue["fixable"] is False
    assert "Select a starter model" in issue["remediation"]
    assert model_setup.preview_calls == []
    assert model_setup.confirm_calls == []


@pytest.mark.asyncio
async def test_execute_rejects_preview_runtime_change_before_confirm(tmp_path):
    runtime = {
        "ready": False,
        "blocked": False,
        "install": True,
        "state": "provisionable",
        "action": "install_managed",
        "actions": ["install_managed"],
        "reasons": [],
    }
    llm = {
        "ready": True,
        "blocked": False,
        "state": "ready",
        "actions": [],
        "reasons": [],
    }
    changed_runtime = {
        "ready": True,
        "blocked": False,
        "install": False,
        "completion_ready": True,
        "actions": [],
        "reasons": [],
    }
    service, model_setup, _stack = _service(
        tmp_path,
        _plan(
            runtime=runtime,
            llm=llm,
            recommended=["starter-image-sdxl-4step"],
        ),
        preview_result={
            "token": "preview-token",
            "input_variant_ids": ["starter-image-sdxl-4step"],
            "requested_variant_ids": ["starter-image-sdxl-4step"],
            "override_exceeds_specs": False,
            "runtime": changed_runtime,
            "llm": llm,
        },
    )
    plan = await service.plan()

    result = await service.execute(confirmed=True, plan_token=plan["token"])

    assert result["ok"] is False
    assert "ComfyUI runtime steps changed" in result["results"][0]["message"]
    assert model_setup.confirm_calls == []


@pytest.mark.asyncio
async def test_execute_reports_a_renderer_that_did_not_start(tmp_path):
    runtime = {
        "ready": False,
        "blocked": False,
        "install": True,
        "start": True,
        "reasons": [],
    }
    service, model_setup, stack_manager = _service(
        tmp_path,
        _plan(
            runtime=runtime,
            recommended=["starter-image-sdxl-4step"],
        ),
        preview_result={
            "token": "preview-token",
            "input_variant_ids": ["starter-image-sdxl-4step"],
            "requested_variant_ids": ["starter-image-sdxl-4step"],
            "override_exceeds_specs": False,
        },
    )

    async def failed_confirm(**_kwargs):
        raise setup_repair.SetupModelError(
            "RENDERER_START_FAILED",
            "ComfyUI stopped before it answered.",
            status_code=409,
        )

    model_setup.confirm = failed_confirm  # type: ignore[method-assign]
    plan = await service.plan()

    result = await service.execute(confirmed=True, plan_token=plan["token"])

    assert result["ok"] is False
    assert "stopped before it answered" in result["summary"]
    assert stack_manager.start_calls == []


@pytest.mark.asyncio
async def test_non_mps_install_with_configured_command_starts_once(
    tmp_path,
    monkeypatch,
):
    runtime = {
        "ready": False,
        "blocked": False,
        "install": True,
        "start": True,
        "state": "provisionable",
        "actions": ["install_managed"],
        "reasons": [],
    }
    llm = {
        "ready": True,
        "blocked": False,
        "state": "ready",
        "actions": [],
        "reasons": [],
    }
    service, _model_setup, stack_manager = _service(
        tmp_path,
        _plan(
            runtime=runtime,
            llm=llm,
            recommended=["starter-image-sdxl-4step"],
        ),
        preview_result={
            "token": "preview-token",
            "input_variant_ids": ["starter-image-sdxl-4step"],
            "requested_variant_ids": ["starter-image-sdxl-4step"],
            "override_exceeds_specs": False,
        },
        confirm_result={
            "confirmed": True,
            "runtime": {"action": "install", "status": "ready"},
            "renderer": None,
            "operations": [],
            "llm": {"ready": True, "operation": None},
        },
    )
    stack_manager._status = {
        "services": {
            "comfy": {"id": "comfy", "state": "stopped"},
            "llm": {"id": "llm", "state": "running"},
        },
        "on": True,
        "ready": False,
        "summary": "partial",
    }
    monkeypatch.setitem(
        setup_repair.stack.SERVICES,
        "comfy",
        dataclasses.replace(
            setup_repair.stack.SERVICES["comfy"],
            command=("comfy-start",),
        ),
    )
    plan = await service.plan()

    assert [action["id"] for action in plan["actions"]] == ["run_setup"]
    steps = plan["actions"][0]["steps"]
    assert "Install the managed ComfyUI runtime" in steps
    assert "Start ComfyUI (configured command)" in steps
    assert not any(
        action["id"] == "start_comfy" for action in plan["actions"]
    )

    result = await service.execute(confirmed=True, plan_token=plan["token"])

    assert stack_manager.start_calls == []
    assert result["ok"] is True


@pytest.mark.asyncio
async def test_execute_starts_configured_service(tmp_path, monkeypatch):
    runtime = {
        "ready": True,
        "blocked": False,
        "install": False,
        "completion_ready": True,
        "action": "reuse_managed",
        "actions": ["reuse_managed"],
        "reasons": [],
    }
    llm = {
        "ready": True,
        "blocked": False,
        "state": "ready",
        "actions": [],
        "reasons": [],
    }
    service, _model_setup, stack_manager = _service(
        tmp_path,
        _plan(runtime=runtime, llm=llm),
        )
    stack_manager._status = {
        "services": {
            "comfy": {"id": "comfy", "state": "stopped"},
            "llm": {"id": "llm", "state": "running"},
        },
        "on": True,
        "ready": False,
        "summary": "partial",
    }
    monkeypatch.setitem(
        setup_repair.stack.SERVICES,
        "comfy",
        dataclasses.replace(
            setup_repair.stack.SERVICES["comfy"],
            command=("comfy-start",),
        ),
    )
    plan = await service.plan()
    assert plan["label"] == "Repair"
    assert [action["id"] for action in plan["actions"]] == ["start_comfy"]
    assert any(issue["fixable"] for issue in plan["issues"])

    result = await service.execute(confirmed=True, plan_token=plan["token"])

    assert stack_manager.start_calls == ["comfy"]
    assert result["ok"] is True
    assert result["results"][0]["message"] == "ComfyUI is starting."
    assert result["plan"]["needed"] is False


@pytest.mark.asyncio
async def test_execute_retries_service_start_while_peer_is_starting(
    tmp_path,
    monkeypatch,
):
    runtime = {
        "ready": True,
        "blocked": False,
        "install": False,
        "completion_ready": True,
        "action": "reuse_managed",
        "actions": ["reuse_managed"],
        "reasons": [],
    }
    llm = {
        "ready": True,
        "blocked": False,
        "state": "ready",
        "actions": [],
        "reasons": [],
    }
    service, _model_setup, stack_manager = _service(
        tmp_path,
        _plan(runtime=runtime, llm=llm),
    )
    service.service_start_retry_interval = 0
    service.service_start_retry_timeout = 1.0
    stack_manager._status = {
        "services": {
            "comfy": {"id": "comfy", "state": "stopped"},
            "llm": {"id": "llm", "state": "stopped"},
        },
        "on": False,
        "ready": False,
        "summary": "off",
    }
    monkeypatch.setitem(
        setup_repair.stack.SERVICES,
        "comfy",
        dataclasses.replace(
            setup_repair.stack.SERVICES["comfy"],
            command=("comfy-start",),
        ),
    )
    monkeypatch.setitem(
        setup_repair.stack.SERVICES,
        "llm",
        dataclasses.replace(
            setup_repair.stack.SERVICES["llm"],
            command=("llm-start",),
        ),
    )
    llm_attempts = 0

    async def start(service_id):
        nonlocal llm_attempts
        stack_manager.start_calls.append(service_id)
        if service_id == "llm":
            llm_attempts += 1
            if llm_attempts == 1:
                stack_manager._status["services"]["llm"]["state"] = "stopped"
                return {
                    "id": "llm",
                    "state": "stopped",
                    "detail": "not accepting connections yet",
                }
        stack_manager._status["services"][service_id]["state"] = "starting"
        return {"id": service_id, "state": "starting"}

    stack_manager.start = start  # type: ignore[method-assign]
    plan = await service.plan()
    assert [action["id"] for action in plan["actions"]] == [
        "start_comfy",
        "start_llm",
    ]

    result = await service.execute(confirmed=True, plan_token=plan["token"])

    assert result["ok"] is True
    assert stack_manager.start_calls == ["comfy", "llm", "llm"]
    assert result["results"][1]["message"] == "LLM is starting."


@pytest.mark.asyncio
async def test_execute_does_not_retry_after_service_cleanup_failure(
    tmp_path,
    monkeypatch,
):
    runtime = {
        "ready": True,
        "blocked": False,
        "install": False,
        "completion_ready": True,
        "action": "reuse_managed",
        "actions": ["reuse_managed"],
        "reasons": [],
    }
    llm = {
        "ready": True,
        "blocked": False,
        "state": "ready",
        "actions": [],
        "reasons": [],
    }
    service, _model_setup, stack_manager = _service(
        tmp_path,
        _plan(runtime=runtime, llm=llm),
    )
    service.service_start_retry_interval = 0
    service.service_start_retry_timeout = 1.0
    stack_manager._status = {
        "services": {
            "comfy": {"id": "comfy", "state": "stopped"},
            "llm": {"id": "llm", "state": "stopped"},
        },
        "on": False,
        "ready": False,
        "summary": "off",
    }
    monkeypatch.setitem(
        setup_repair.stack.SERVICES,
        "comfy",
        dataclasses.replace(
            setup_repair.stack.SERVICES["comfy"],
            command=("comfy-start",),
        ),
    )
    monkeypatch.setitem(
        setup_repair.stack.SERVICES,
        "llm",
        dataclasses.replace(
            setup_repair.stack.SERVICES["llm"],
            command=("llm-start",),
        ),
    )

    async def start(service_id):
        stack_manager.start_calls.append(service_id)
        if service_id == "llm":
            stack_manager._status["services"]["llm"]["state"] = "stopped"
            raise setup_repair.stack.StackCleanupError(
                "could not stop the failed LLM startup process group (pid 4242)"
            )
        stack_manager._status["services"][service_id]["state"] = "starting"
        return {"id": service_id, "state": "starting"}

    stack_manager.start = start  # type: ignore[method-assign]
    plan = await service.plan()

    result = await service.execute(confirmed=True, plan_token=plan["token"])

    assert result["ok"] is False
    assert stack_manager.start_calls == ["comfy", "llm"]
    assert result["results"][1]["ok"] is False
    assert "process group could not be stopped" in result["results"][1]["message"]
    assert "pid 4242" in result["results"][1]["message"]


@pytest.mark.asyncio
async def test_execute_stops_service_retry_at_deadline_without_relaunch(
    tmp_path,
    monkeypatch,
):
    runtime = {
        "ready": True,
        "blocked": False,
        "install": False,
        "completion_ready": True,
        "action": "reuse_managed",
        "actions": ["reuse_managed"],
        "reasons": [],
    }
    llm = {
        "ready": True,
        "blocked": False,
        "state": "ready",
        "actions": [],
        "reasons": [],
    }
    service, _model_setup, stack_manager = _service(
        tmp_path,
        _plan(runtime=runtime, llm=llm),
    )
    service.service_start_retry_interval = 1.0
    service.service_start_retry_timeout = 0.05
    stack_manager._status = {
        "services": {
            "comfy": {"id": "comfy", "state": "stopped"},
            "llm": {"id": "llm", "state": "stopped"},
        },
        "on": False,
        "ready": False,
        "summary": "off",
    }
    monkeypatch.setitem(
        setup_repair.stack.SERVICES,
        "comfy",
        dataclasses.replace(
            setup_repair.stack.SERVICES["comfy"],
            command=("comfy-start",),
        ),
    )
    monkeypatch.setitem(
        setup_repair.stack.SERVICES,
        "llm",
        dataclasses.replace(
            setup_repair.stack.SERVICES["llm"],
            command=("llm-start",),
        ),
    )

    async def start(service_id):
        stack_manager.start_calls.append(service_id)
        if service_id == "llm":
            stack_manager._status["services"]["llm"]["state"] = "stopped"
            return {
                "id": "llm",
                "state": "stopped",
                "detail": "not accepting connections yet",
            }
        stack_manager._status["services"][service_id]["state"] = "starting"
        return {"id": service_id, "state": "starting"}

    stack_manager.start = start  # type: ignore[method-assign]
    plan = await service.plan()

    result = await service.execute(confirmed=True, plan_token=plan["token"])

    assert result["ok"] is False
    assert stack_manager.start_calls == ["comfy", "llm"]


@pytest.mark.asyncio
async def test_execute_reports_action_failure_and_continues(tmp_path):
    runtime = {
        "ready": True,
        "blocked": False,
        "install": False,
        "completion_ready": True,
        "action": "reuse_managed",
        "actions": ["reuse_managed"],
        "reasons": [],
    }
    llm = {
        "ready": True,
        "blocked": False,
        "state": "ready",
        "actions": [],
        "reasons": [],
    }
    service, _model_setup, stack_manager = _service(
        tmp_path,
        _plan(runtime=runtime, llm=llm),
    )
    stack_manager._status = {
        "services": {
            "comfy": {"id": "comfy", "state": "stopped"},
            "llm": {"id": "llm", "state": "stopped"},
        },
        "on": False,
        "ready": False,
        "summary": "off",
    }

    async def fail_start(service_id):
        raise setup_repair.stack.StackError(f"cannot start {service_id}")

    stack_manager.start = fail_start  # type: ignore[method-assign]
    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setitem(
            setup_repair.stack.SERVICES,
            "comfy",
            dataclasses.replace(
                setup_repair.stack.SERVICES["comfy"],
                command=("comfy-start",),
            ),
        )
        plan = await service.plan()
        assert len(plan["actions"]) == 1
        result = await service.execute(confirmed=True, plan_token=plan["token"])
    finally:
        monkeypatch.undo()

    assert result["ok"] is False
    assert "cannot start comfy" in result["summary"]
    assert result["results"][0]["ok"] is False


@pytest.mark.asyncio
async def test_execute_reports_service_returned_failure_status(
    tmp_path,
    monkeypatch,
):
    runtime = {
        "ready": True,
        "blocked": False,
        "install": False,
        "completion_ready": True,
        "action": "reuse_managed",
        "actions": ["reuse_managed"],
        "reasons": [],
    }
    llm = {
        "ready": True,
        "blocked": False,
        "state": "ready",
        "actions": [],
        "reasons": [],
    }
    service, _model_setup, stack_manager = _service(
        tmp_path,
        _plan(runtime=runtime, llm=llm),
    )
    stack_manager._status = {
        "services": {
            "comfy": {"id": "comfy", "state": "stopped"},
            "llm": {"id": "llm", "state": "running"},
        },
        "on": True,
        "ready": False,
        "summary": "partial",
    }
    monkeypatch.setitem(
        setup_repair.stack.SERVICES,
        "comfy",
        dataclasses.replace(
            setup_repair.stack.SERVICES["comfy"],
            command=("comfy-start",),
        ),
    )
    async def failed_start(service_id):
        stack_manager.start_calls.append(service_id)
        return {
            "id": service_id,
            "state": "error",
            "detail": "process exited with code 1",
        }

    stack_manager.start = failed_start  # type: ignore[method-assign]
    plan = await service.plan()
    assert [action["id"] for action in plan["actions"]] == ["start_comfy"]

    result = await service.execute(confirmed=True, plan_token=plan["token"])

    assert result["ok"] is False
    assert result["results"][0]["ok"] is False
    assert "state: error" in result["results"][0]["message"]
    assert "process exited with code 1" in result["results"][0]["message"]
    assert "process exited with code 1" in result["summary"]


def test_setup_repair_api_endpoints(temp_db_for_api, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import main

    runtime = {
        "ready": True,
        "blocked": False,
        "install": False,
        "completion_ready": True,
        "reasons": [],
    }
    llm = {
        "ready": True,
        "blocked": False,
        "state": "ready",
        "actions": [],
        "reasons": [],
    }
    service, _model_setup, stack_manager = _service(
        tmp_path,
        _plan(runtime=runtime, llm=llm),
    )
    stack_manager._status = {
        "services": {
            "comfy": {"id": "comfy", "state": "stopped"},
            "llm": {"id": "llm", "state": "running"},
        },
        "on": True,
        "ready": False,
        "summary": "partial",
    }
    monkeypatch.setitem(
        setup_repair.stack.SERVICES,
        "comfy",
        dataclasses.replace(
            setup_repair.stack.SERVICES["comfy"],
            command=("comfy-start",),
        ),
    )
    monkeypatch.setattr(main, "setup_repair", service)
    with TestClient(main.app) as client:
        plan_response = client.get("/api/setup/repair")
        rejected = client.post(
            "/api/setup/repair",
            json={"confirmed": False, "plan_token": plan_response.json()["token"]},
        )
        invalid_confirmations = [
            client.post(
                "/api/setup/repair",
                json={
                    "confirmed": value,
                    "plan_token": plan_response.json()["token"],
                },
            )
            for value in ("false", "true", 1, None, {}, [])
        ]
        assert stack_manager.start_calls == []
        stale = client.post(
            "/api/setup/repair",
            json={"confirmed": True, "plan_token": "stale"},
        )
        accepted = client.post(
            "/api/setup/repair",
            json={
                "confirmed": True,
                "plan_token": plan_response.json()["token"],
            },
        )

    assert plan_response.status_code == 200
    assert plan_response.json()["actions"][0]["id"] == "start_comfy"
    assert rejected.status_code == 409
    assert rejected.json()["detail"]["code"] == "CONFIRMATION_REQUIRED"
    for response in invalid_confirmations:
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "CONFIRMATION_REQUIRED"
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "SETUP_REPAIR_PLAN_CHANGED"
    assert accepted.status_code == 200
    assert accepted.json()["ok"] is True
    assert stack_manager.start_calls == ["comfy"]
