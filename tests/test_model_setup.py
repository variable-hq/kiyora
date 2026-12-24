from __future__ import annotations

import asyncio
import dataclasses
import json
import subprocess
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.comfy_runtime import (
    RuntimeDetection,
    RuntimeOperation,
    RuntimePreflight,
)
from app.model_catalog import (
    Artifact,
    Bundle,
    Catalog,
    License,
    Requirements,
    Variant,
)
from app.model_downloads import CapacityStatus, ModelDownloadError, TransferRequest
from app.model_setup import (
    HttpModelTransfer,
    ModelSetupCoordinator,
    RuntimeModelFolderResolver,
    SetupModelError,
)


def _variant(
    variant_id: str,
    *,
    default: bool = False,
    rating: str = "public",
    origin: str = "core",
    fallback_variant_ids: tuple[str, ...] = (),
) -> Variant:
    return Variant(
        id=variant_id,
        name=variant_id,
        default=default,
        repository="owner/model",
        revision="a" * 40,
        auth="none",
        gated=False,
        license=License("mit", "MIT", "https://example.test/mit"),
        source_bytes_total=10,
        disk_bytes_total=10,
        requirements=Requirements(
            vram_min_mib=1024,
            vram_recommended_mib=2048,
            ram_min_mib=1024,
            ram_recommended_mib=2048,
            backends=("cuda",),
            os=("linux",),
            architectures=("x86_64",),
        ),
        artifacts=(
            Artifact(
                id=f"{variant_id}-file",
                role="checkpoint",
                repository="owner/model",
                revision="a" * 40,
                source="model.safetensors",
                destination=f"checkpoints/{variant_id}.safetensors",
                url="https://example.test/model.safetensors",
                source_bytes=10,
                disk_bytes=10,
                sha256="0" * 64,
                auth="none",
            ),
        ),
        profiles=(),
        fallback_variant_ids=fallback_variant_ids,
        notes=None,
        rating=rating,
        origin=origin,
    )


def _catalog() -> Catalog:
    public = _variant("starter-image", default=True)
    rated = _variant(
        "private-rated",
        rating="nsfw",
        origin="overlay",
    )
    return Catalog(
        schema_version=1,
        generated_at="2026-01-01T00:00:00Z",
        bundles=(
            Bundle(
                id="starter",
                name="Starter",
                kind="image",
                default=True,
                description="Starter models",
                variants=(public, rated),
            ),
        ),
    )


class FakeRuntime:
    def __init__(
        self,
        root: Path,
        *,
        installed: bool = True,
        reachable: bool | None = None,
        kind: str = "managed",
        filesystem_authority: str = "verified_local",
        model_folders: dict | None = None,
    ) -> None:
        self.models_root = root / "models"
        self.data_dir = root / "data"
        self.managed_root = self.data_dir / "comfyui"
        self.installed = installed
        self.install_calls = 0
        self.url = "http://127.0.0.1:8188"
        self.authorized_adopted_roots = ()
        self.reachable = installed if reachable is None else reachable
        self.kind = kind
        self.filesystem_authority = filesystem_authority
        self.model_folders = model_folders or {}

    async def detect(self, *, managed_process_owned=False):
        return RuntimeDetection(
            kind=(
                "managed"
                if managed_process_owned and self.kind == "managed"
                else self.kind
            ),
            reachable=self.reachable,
            installed=self.installed,
            url=self.url,
            managed_root=str(self.managed_root) if self.installed else None,
            comfy_revision="a" * 40 if self.installed else None,
            custom_nodes=(),
            model_folders=self.model_folders,
            renderer_devices=(),
            filesystem_authority=self.filesystem_authority,
            detail=None if self.reachable else "not installed",
        )

    def preflight(self, *, required_bytes=None):
        return RuntimePreflight(
            ok=True,
            available_bytes=10_000,
            required_bytes=required_bytes or 100,
            reasons=(),
        )

    async def install(self):
        self.install_calls += 1
        self.installed = True
        return RuntimeOperation("install", status="ready")


class FakeTransfer:
    def open(self, request):
        raise AssertionError("checkpoint 1 does not perform a real transfer")


def _hardware(**_kwargs):
    return {
        "os": "linux",
        "arch": "x86_64",
        "runtime": {"cuda": {"state": "compatible"}},
        "ram_total_mib": 32_768,
        "ram_available_mib": 24_000,
        "disk": {
            "destination_free_bytes": 1_000_000,
            "destination_writable": True,
            "staging_free_bytes": 1_000_000,
            "staging_writable": True,
        },
        "models_root": "/tmp/models",
    }


class FakeRenderer:
    """Start/status fake that reports ``states`` in order, repeating the last."""

    def __init__(self, *states: str) -> None:
        self.states = list(states or ["stopped", "starting", "running"])
        self.start_calls = 0

    def _next(self):
        state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        return {"id": "comfy", "state": state}

    async def status(self):
        return self._next()

    async def start(self):
        self.start_calls += 1
        return self._next()


def _coordinator(
    tmp_path,
    monkeypatch,
    *,
    installed=True,
    reachable=None,
    renderer=None,
    **options,
):
    runtime = FakeRuntime(tmp_path, installed=installed, reachable=reachable)
    renderer = renderer or FakeRenderer()
    coordinator = ModelSetupCoordinator(
        catalog=_catalog(),
        runtime_manager=runtime,
        transfer=FakeTransfer(),
        hardware_probe=_hardware,
        renderer_starter=renderer.start,
        renderer_status=renderer.status,
        **options,
    )
    coordinator.downloads.capacity_probe = (
        lambda path, required: CapacityStatus(required + 100, True)
    )
    monkeypatch.setattr(coordinator, "_schedule", lambda operation_id: None)
    monkeypatch.setattr(
        coordinator,
        "_fit",
        lambda facts, variant: {
            "verdict": "recommended",
            "selected_variant_id": variant.id,
            "fallback_variant_ids": [],
            "reasons": [],
            "metrics": {},
            "evaluated_variant_id": variant.id,
        },
    )
    return coordinator, runtime


@pytest.mark.asyncio
async def test_reachable_adopted_marker_does_not_grant_managed_authority(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    coordinator, runtime = _coordinator(
        tmp_path,
        monkeypatch,
        installed=True,
    )
    runtime.kind = "adopted"
    runtime.reachable = True
    runtime.filesystem_authority = "unknown"
    monkeypatch.setattr(
        coordinator,
        "_fit",
        lambda facts, variant: {
            "verdict": "recommended",
            "selected_variant_id": variant.id,
            "fallback_variant_ids": [],
            "reasons": [],
            "metrics": {},
            "evaluated_variant_id": variant.id,
        },
    )

    plan = await coordinator.plan()

    assert plan["runtime"]["blocked"] is True
    assert plan["runtime"]["kind"] == "adopted"
    with pytest.raises(ModelDownloadError):
        coordinator.resolver.resolve("checkpoints")


@pytest.mark.asyncio
@pytest.mark.parametrize("runtime_kind", ["managed", "adopted"])
async def test_verified_managed_and_authorized_adopted_destinations_resolve(
    temp_db_for_api,
    tmp_path,
    runtime_kind,
):
    models = tmp_path / "models"
    checkpoints = models / "checkpoints"
    checkpoints.mkdir(parents=True)
    runtime = FakeRuntime(
        tmp_path,
        installed=True,
        reachable=True,
        kind=runtime_kind,
        filesystem_authority="verified_local",
        model_folders={
            "checkpoints": [str(checkpoints)],
        },
    )
    runtime.models_root = models
    runtime.authorized_adopted_roots = (models,)
    detection = await runtime.detect(
        managed_process_owned=runtime_kind == "managed",
    )
    resolver = RuntimeModelFolderResolver(runtime)
    resolver.update(
        detection,
        managed_process_owned=runtime_kind == "managed",
    )

    resolved = resolver.resolve("checkpoints")

    assert resolved.path == checkpoints
    assert resolved.filesystem_authority == "verified_local"
    assert resolved.authorized_root == models


@pytest.mark.asyncio
async def test_adopted_fit_uses_authorized_model_destination(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    authorized = tmp_path / "external-models"
    checkpoints = authorized / "checkpoints"
    checkpoints.mkdir(parents=True)
    runtime = FakeRuntime(
        tmp_path,
        installed=True,
        reachable=True,
        kind="adopted",
        filesystem_authority="verified_local",
        model_folders={"checkpoints": [str(checkpoints)]},
    )
    runtime.authorized_adopted_roots = (authorized,)
    seen_roots = []

    def probe(**kwargs):
        seen_roots.append(Path(kwargs["models_root"]))
        return _hardware(**kwargs)

    coordinator = ModelSetupCoordinator(
        catalog=_catalog(),
        runtime_manager=runtime,
        transfer=FakeTransfer(),
        hardware_probe=probe,
    )
    monkeypatch.setattr(
        coordinator,
        "_fit",
        lambda facts, variant: {
            "verdict": "recommended",
            "selected_variant_id": variant.id,
            "fallback_variant_ids": [],
            "reasons": [],
            "metrics": {},
            "evaluated_variant_id": variant.id,
        },
    )

    plan = await coordinator.plan()

    assert plan["runtime"]["blocked"] is False
    assert checkpoints in seen_roots


@pytest.mark.asyncio
async def test_adopted_missing_folder_is_structured_and_has_no_side_effects(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main

    runtime = FakeRuntime(
        tmp_path,
        installed=True,
        reachable=True,
        kind="adopted",
        filesystem_authority="verified_local",
        model_folders={},
    )
    coordinator = ModelSetupCoordinator(
        catalog=_catalog(),
        runtime_manager=runtime,
        transfer=FakeTransfer(),
        hardware_probe=_hardware,
    )
    monkeypatch.setattr(main, "model_setup", coordinator)
    with TestClient(main.app) as client:
        preview = client.post(
            "/api/setup/preview",
            json={"variant_ids": ["starter-image"]},
        )
        confirmed = client.post(
            "/api/setup",
            json={
                "variant_ids": ["starter-image"],
                "preview_token": "stale",
            },
        )

    assert preview.status_code == 409
    assert preview.json()["detail"]["code"] == "FOLDER_FOLDER_NOT_REPORTED"
    assert confirmed.status_code == 409
    assert confirmed.json()["detail"]["code"] == "FOLDER_FOLDER_NOT_REPORTED"
    assert coordinator.downloads._operations == {}
    assert runtime.install_calls == 0


@pytest.mark.asyncio
async def test_plan_uses_shared_fit_labels_and_omits_rated_setup_entries(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    coordinator, _ = _coordinator(tmp_path, monkeypatch)
    monkeypatch.setattr(
        coordinator,
        "_fit",
        lambda facts, variant: {
            "verdict": "recommended",
            "selected_variant_id": variant.id,
            "fallback_variant_ids": [],
            "reasons": [],
            "metrics": {},
            "evaluated_variant_id": variant.id,
        },
    )

    plan = await coordinator.plan()

    assert [item["variant_id"] for item in plan["variants"]] == [
        "starter-image"
    ]
    assert plan["variants"][0]["fit_label"] == "Recommended"
    assert plan["recommended"] == ["starter-image"]
    assert plan["blocked"] is False
    assert "llm" not in plan
    assert "private-rated" not in json.dumps(plan)


@pytest.mark.asyncio
async def test_setup_confirmation_installs_runtime_and_models_once(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    renderer = FakeRenderer()
    coordinator, runtime = _coordinator(
        tmp_path,
        monkeypatch,
        installed=False,
        renderer=renderer,
    )
    monkeypatch.setattr(
        coordinator,
        "_fit",
        lambda facts, variant: {
            "verdict": "recommended",
            "selected_variant_id": variant.id,
            "fallback_variant_ids": [],
            "reasons": [],
            "metrics": {},
            "evaluated_variant_id": variant.id,
        },
    )

    preview = await coordinator.preview()
    result = await coordinator.confirm(
        preview_token=preview["token"],
    )

    assert result["confirmed"] is True
    assert result["llm"] is None
    assert runtime.install_calls == 1
    assert renderer.start_calls == 1
    assert result["start"]["state"] == "running"
    assert len(result["operations"]) == 1
    operation = result["operations"][0]
    assert operation["action"] == "install"
    assert operation["variant_id"] == "starter-image"
    assert operation["state"] == "pending"


@pytest.mark.parametrize(
    ("reachable", "states", "starts"),
    [
        (False, (), 1),
        (True, (), 0),
        # Already starting, or answering since the preview: no second process.
        (False, ("starting", "running"), 0),
        (False, ("running",), 0),
    ],
    ids=["stopped", "running", "starting", "answers-late"],
)
@pytest.mark.asyncio
async def test_setup_starts_only_a_stopped_renderer(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
    reachable,
    states,
    starts,
):
    renderer = FakeRenderer(*states)
    coordinator, runtime = _coordinator(
        tmp_path,
        monkeypatch,
        reachable=reachable,
        renderer=renderer,
    )

    preview = await coordinator.preview()
    await coordinator.confirm(preview_token=preview["token"])

    assert renderer.start_calls == starts
    assert runtime.install_calls == 0


@pytest.mark.asyncio
async def test_setup_plan_does_not_start_a_remote_renderer(tmp_path, monkeypatch):
    coordinator, runtime = _coordinator(tmp_path, monkeypatch, reachable=False)
    runtime.url = "http://192.0.2.10:8188"

    plan = await coordinator.plan()

    assert plan["runtime"]["start"] is False


@pytest.mark.parametrize(
    ("states", "code", "starts"),
    [
        (("stopped", "stopped"), "RENDERER_START_FAILED", 1),
        (("stopped", "starting"), "RENDERER_START_TIMEOUT", 1),
        (("error",), "RENDERER_START_TIMEOUT", 0),
    ],
    ids=["exited", "timeout", "hung"],
)
@pytest.mark.asyncio
async def test_setup_fails_until_the_renderer_answers_then_recovers(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
    states,
    code,
    starts,
):
    renderer = FakeRenderer(*states)
    coordinator, runtime = _coordinator(
        tmp_path,
        monkeypatch,
        installed=False,
        renderer=renderer,
        renderer_start_timeout=0.05,
    )
    preview = await coordinator.preview()

    with pytest.raises(SetupModelError, match=r"run setup again|Settings") as exc:
        await coordinator.confirm(preview_token=preview["token"])

    assert exc.value.code == code
    assert renderer.start_calls == starts

    renderer.states = ["stopped", "running"]
    preview = await coordinator.preview()
    result = await coordinator.confirm(preview_token=preview["token"])

    assert result["confirmed"] is True
    assert runtime.install_calls == 1


@pytest.mark.asyncio
async def test_exceeds_specs_requires_explicit_override(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    coordinator, _ = _coordinator(tmp_path, monkeypatch)
    monkeypatch.setattr(
        coordinator,
        "_fit",
        lambda facts, variant: {
            "verdict": "exceeds_specs",
            "selected_variant_id": None,
            "fallback_variant_ids": [],
            "reasons": [{
                "code": "primary_below_minimum_vram",
                "blocking": False,
                "message": "Below minimum VRAM.",
            }],
            "metrics": {},
            "evaluated_variant_id": variant.id,
        },
    )

    with pytest.raises(SetupModelError, match="override") as exc:
        no_override = await coordinator.preview(
            variant_ids=["starter-image"],
        )
        await coordinator.confirm(
            variant_ids=["starter-image"],
            preview_token=no_override["token"],
        )
    assert exc.value.code == "FIT_OVERRIDE_REQUIRED"

    preview = await coordinator.preview(
        variant_ids=["starter-image"],
        override_exceeds_specs=True,
    )
    result = await coordinator.confirm(
        variant_ids=["starter-image"],
        override_exceeds_specs=True,
        preview_token=preview["token"],
    )
    assert result["operations"][0]["variant_id"] == "starter-image"


@pytest.mark.asyncio
async def test_hard_disk_or_runtime_blocks_cannot_be_overridden(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    coordinator, _ = _coordinator(tmp_path, monkeypatch)
    monkeypatch.setattr(
        coordinator,
        "_fit",
        lambda facts, variant: {
            "verdict": "unsupported",
            "selected_variant_id": None,
            "fallback_variant_ids": [],
            "reasons": [{
                "code": "insufficient_destination_disk",
                "blocking": True,
                "message": "Not enough disk.",
            }],
            "metrics": {},
            "evaluated_variant_id": variant.id,
        },
    )

    with pytest.raises(SetupModelError) as exc:
        preview = await coordinator.preview(
            variant_ids=["starter-image"],
            override_exceeds_specs=True,
        )
        await coordinator.confirm(
            variant_ids=["starter-image"],
            override_exceeds_specs=True,
            preview_token=preview["token"],
        )

    assert exc.value.code == "MODEL_BLOCKED"


@pytest.mark.asyncio
async def test_offline_failed_runtime_preflight_is_blocked_without_side_effects(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    coordinator, runtime = _coordinator(
        tmp_path,
        monkeypatch,
        installed=False,
    )
    runtime.reachable = False
    monkeypatch.setattr(
        runtime,
        "preflight",
        lambda required_bytes=None: RuntimePreflight(
            ok=False,
            available_bytes=1,
            required_bytes=100,
            reasons=(),
        ),
    )

    plan = await coordinator.plan()

    assert plan["runtime"]["ready"] is False
    assert plan["runtime"]["install"] is False
    assert plan["runtime"]["blocked"] is True
    with pytest.raises(SetupModelError, match="cannot continue") as exc:
        await coordinator.confirm(
            variant_ids=["starter-image"],
            override_exceeds_specs=True,
            preview_token="stale",
        )
    assert exc.value.code == "SETUP_BLOCKED"
    assert runtime.install_calls == 0
    assert coordinator.downloads._operations == {}


@pytest.mark.asyncio
async def test_complete_selection_capacity_is_preflighted_before_runtime_io(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    public = _variant("starter-image-a", default=True)
    second = _variant("starter-image-b")
    catalog = Catalog(
        schema_version=1,
        generated_at="2026-01-01T00:00:00Z",
        bundles=(
            Bundle(
                id="starter",
                name="Starter",
                kind="image",
                default=True,
                description="Starter models",
                variants=(public, second),
            ),
        ),
    )
    runtime = FakeRuntime(tmp_path, installed=False)
    coordinator = ModelSetupCoordinator(
        catalog=catalog,
        runtime_manager=runtime,
        transfer=FakeTransfer(),
        hardware_probe=lambda **kwargs: {
            **_hardware(**kwargs),
            "disk": {
                "destination_free_bytes": 15,
                "destination_writable": True,
                "staging_free_bytes": 15,
                "staging_writable": True,
            },
        },
    )
    monkeypatch.setattr(
        coordinator,
        "_fit",
        lambda facts, variant: {
            "verdict": "recommended",
            "selected_variant_id": variant.id,
            "fallback_variant_ids": [],
            "reasons": [],
            "metrics": {},
            "evaluated_variant_id": variant.id,
        },
    )
    monkeypatch.setattr(coordinator, "_schedule", lambda operation_id: None)

    with pytest.raises(SetupModelError, match="complete selected") as exc:
        preview = await coordinator.preview(
            variant_ids=["starter-image-a", "starter-image-b"],
        )
        await coordinator.confirm(
            variant_ids=["starter-image-a", "starter-image-b"],
            preview_token=preview["token"],
        )

    assert exc.value.code == "INSUFFICIENT_DISK"
    assert runtime.install_calls == 0
    assert coordinator.downloads._operations == {}


@pytest.mark.asyncio
async def test_sibling_folders_share_volume_capacity_reservation(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    first = _variant("starter-image-a", default=True)
    second = _variant("starter-image-b")
    second = dataclasses.replace(
        second,
        artifacts=(
            dataclasses.replace(
                second.artifacts[0],
                destination="vae/starter-image-b.safetensors",
                id="starter-image-b-vae",
                role="vae",
            ),
        ),
    )
    catalog = Catalog(
        schema_version=1,
        generated_at="2026-01-01T00:00:00Z",
        bundles=(
            Bundle(
                id="starter",
                name="Starter",
                kind="image",
                default=True,
                description="Starter models",
                variants=(first, second),
            ),
        ),
    )
    models = tmp_path / "models"
    (models / "checkpoints").mkdir(parents=True)
    (models / "vae").mkdir()
    runtime = FakeRuntime(tmp_path, installed=True)
    runtime.models_root = models
    runtime.model_folders = {
        "checkpoints": [str(models / "checkpoints")],
        "vae": [str(models / "vae")],
    }

    def probe(**kwargs):
        result = _hardware(**kwargs)
        result["disk"] = {
            **result["disk"],
            "destination_free_bytes": 15,
            "destination_writable": True,
        }
        return result

    coordinator = ModelSetupCoordinator(
        catalog=catalog,
        runtime_manager=runtime,
        transfer=FakeTransfer(),
        hardware_probe=probe,
    )
    monkeypatch.setattr(coordinator, "_schedule", lambda operation_id: None)
    monkeypatch.setattr(
        coordinator,
        "_fit",
        lambda facts, variant: {
            "verdict": "recommended",
            "selected_variant_id": variant.id,
            "fallback_variant_ids": [],
            "reasons": [],
            "metrics": {},
            "evaluated_variant_id": variant.id,
        },
    )

    with pytest.raises(SetupModelError, match="complete selected") as exc:
        preview = await coordinator.preview(
            variant_ids=["starter-image-a", "starter-image-b"],
        )
        await coordinator.confirm(
            variant_ids=["starter-image-a", "starter-image-b"],
            preview_token=preview["token"],
        )

    assert exc.value.code == "INSUFFICIENT_DISK"
    assert runtime.install_calls == 0


@pytest.mark.asyncio
async def test_denied_fallback_ids_are_removed_from_public_fit(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    public = _variant(
        "starter-image",
        default=True,
        fallback_variant_ids=("private-rated",),
    )
    rated = _variant(
        "private-rated",
        rating="nsfw",
        origin="overlay",
    )
    catalog = Catalog(
        schema_version=1,
        generated_at="2026-01-01T00:00:00Z",
        bundles=(
            Bundle(
                id="starter",
                name="Starter",
                kind="image",
                default=True,
                description="Starter models",
                variants=(public, rated),
            ),
        ),
    )
    coordinator = ModelSetupCoordinator(
        catalog=catalog,
        runtime_manager=FakeRuntime(tmp_path),
        transfer=FakeTransfer(),
        hardware_probe=_hardware,
    )
    monkeypatch.setattr(
        coordinator,
        "_fit",
        lambda facts, variant: {
            "verdict": "recommended",
            "selected_variant_id": variant.id,
            "fallback_variant_ids": ["private-rated"],
            "reasons": [{
                "code": "fallback_selected",
                "blocking": False,
                "message": "Fallback private-rated.",
            }],
            "metrics": {},
            "evaluated_variant_id": variant.id,
        },
    )

    plan = await coordinator.plan()

    assert "private-rated" not in json.dumps(plan)


@pytest.mark.asyncio
async def test_confirm_rejects_resolved_selection_drift(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    primary = dataclasses.replace(
        _variant("starter-image"),
        default=True,
        fallback_variant_ids=("starter-small",),
        requirements=Requirements(
            vram_min_mib=8_192,
            vram_recommended_mib=10_240,
            ram_min_mib=1_024,
            ram_recommended_mib=2_048,
            backends=("cuda",),
            os=("linux",),
            architectures=("x86_64",),
        ),
    )
    small = dataclasses.replace(
        _variant("starter-small"),
        requirements=Requirements(
            vram_min_mib=1_024,
            vram_recommended_mib=2_048,
            ram_min_mib=1_024,
            ram_recommended_mib=2_048,
            backends=("cuda",),
            os=("linux",),
            architectures=("x86_64",),
        ),
    )
    catalog = Catalog(
        schema_version=1,
        generated_at="2026-01-01T00:00:00Z",
        bundles=(
            Bundle(
                id="starter",
                name="Starter",
                kind="image",
                default=True,
                description="Starter models",
                variants=(primary, small),
            ),
        ),
    )
    vram = 8_192

    def probe(**kwargs):
        result = _hardware(**kwargs)
        result["runtime"] = {
            **result["runtime"],
            "cuda": {
                "state": "compatible",
                "vram_total_mib": vram,
                "vram_free_mib": vram,
            },
        }
        return result

    coordinator = ModelSetupCoordinator(
        catalog=catalog,
        runtime_manager=FakeRuntime(tmp_path),
        transfer=FakeTransfer(),
        hardware_probe=probe,
    )
    monkeypatch.setattr(coordinator, "_schedule", lambda operation_id: None)
    preview = await coordinator.preview(
        variant_ids=["starter-image"],
    )
    assert preview["requested_variant_ids"] == ["starter-image"]

    vram = 2_048
    with pytest.raises(SetupModelError, match="changed") as exc:
        await coordinator.confirm(
            variant_ids=["starter-image"],
            preview_token=preview["token"],
        )

    assert exc.value.code == "SETUP_PREVIEW_CHANGED"
    assert coordinator.downloads._operations == {}


@pytest.mark.asyncio
async def test_preview_explicit_empty_selection_stays_empty(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    coordinator, _ = _coordinator(tmp_path, monkeypatch)
    monkeypatch.setattr(
        coordinator,
        "_fit",
        lambda facts, variant: {
            "verdict": "recommended",
            "selected_variant_id": variant.id,
            "fallback_variant_ids": [],
            "reasons": [],
            "metrics": {},
            "evaluated_variant_id": variant.id,
        },
    )

    recommended = await coordinator.preview()
    empty = await coordinator.preview(variant_ids=[])

    assert recommended["requested_variant_ids"] == ["starter-image"]
    assert empty["input_variant_ids"] == []
    assert empty["requested_variant_ids"] == []
    assert empty["requested"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["verify", "repair"])
async def test_maintenance_uses_exact_variant_without_generation_fallback(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
    action,
):
    coordinator, _ = _coordinator(tmp_path, monkeypatch)
    monkeypatch.setattr(
        coordinator,
        "_fit",
        lambda facts, variant: {
            "verdict": (
                "exceeds_specs"
                if variant.id == "starter-image"
                else "recommended"
            ),
            "selected_variant_id": (
                "starter-small"
                if variant.id == "starter-image"
                else variant.id
            ),
            "fallback_variant_ids": (
                ["starter-small"]
                if variant.id == "starter-image"
                else []
            ),
            "reasons": [],
            "metrics": {},
            "evaluated_variant_id": variant.id,
        },
    )
    primary = dataclasses.replace(
        coordinator.catalog.bundles[0].variants[0],
        fallback_variant_ids=("starter-small",),
    )
    small = _variant("starter-small")
    coordinator.catalog = Catalog(
        schema_version=1,
        generated_at="2026-01-01T00:00:00Z",
        bundles=(
            Bundle(
                id="starter",
                name="Starter",
                kind="image",
                default=True,
                description="Starter models",
                variants=(primary, small),
            ),
        ),
    )
    coordinator.downloads.catalog = coordinator.catalog

    operation = await coordinator.operation(
        action,
        "starter",
        "starter-image",
    )

    assert operation["variant_id"] == "starter-image"
    assert operation["maintenance"] is True
    assert operation["fit"] is None


@pytest.mark.asyncio
async def test_standalone_install_rejects_fallback_substitution(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    coordinator, _ = _coordinator(tmp_path, monkeypatch)
    primary = dataclasses.replace(
        coordinator.catalog.bundles[0].variants[0],
        fallback_variant_ids=("starter-small",),
    )
    small = _variant("starter-small")
    coordinator.catalog = Catalog(
        schema_version=1,
        generated_at="2026-01-01T00:00:00Z",
        bundles=(
            Bundle(
                id="starter",
                name="Starter",
                kind="image",
                default=True,
                description="Starter models",
                variants=(primary, small),
            ),
        ),
    )
    coordinator.downloads.catalog = coordinator.catalog
    monkeypatch.setattr(
        coordinator,
        "_fit",
        lambda facts, variant: {
            "verdict": "recommended",
            "selected_variant_id": "starter-small",
            "fallback_variant_ids": ["starter-small"],
            "reasons": [],
            "metrics": {},
            "evaluated_variant_id": variant.id,
        },
    )

    with pytest.raises(SetupModelError) as exc:
        await coordinator.operation(
            "install",
            "starter",
            "starter-image",
        )

    assert exc.value.code == "SETUP_REVIEW_REQUIRED"
    assert "starter-small" in exc.value.message
    assert coordinator.downloads._operations == {}

    preview = await coordinator.preview(variant_ids=["starter-image"])
    assert preview["requested"][0]["variant_id"] == "starter-small"


@pytest.mark.asyncio
async def test_catalog_reports_partially_installed_variants(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    coordinator, runtime = _coordinator(tmp_path, monkeypatch)
    variant = coordinator.catalog.bundles[0].variants[0]
    second = dataclasses.replace(
        variant.artifacts[0],
        id="starter-image-vae",
        role="vae",
        destination="vae/starter-image-vae.safetensors",
    )
    variant = dataclasses.replace(
        variant,
        artifacts=(variant.artifacts[0], second),
        source_bytes_total=20,
        disk_bytes_total=20,
    )
    coordinator.catalog = Catalog(
        schema_version=1,
        generated_at="2026-01-01T00:00:00Z",
        bundles=(
            Bundle(
                id="starter",
                name="Starter",
                kind="image",
                default=True,
                description="Starter models",
                variants=(variant,),
            ),
        ),
    )
    coordinator.downloads.catalog = coordinator.catalog
    checkpoints = runtime.models_root / "checkpoints"
    checkpoints.mkdir(parents=True)
    (checkpoints / "starter-image.safetensors").write_bytes(b"present")

    plan = await coordinator.plan()

    listed = plan["variants"][0]
    assert listed["installed"] is False
    assert listed["partially_installed"] is True


@pytest.mark.asyncio
async def test_repair_fit_uses_adopted_destination_facts(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    authorized = tmp_path / "external-models"
    checkpoints = authorized / "checkpoints"
    checkpoints.mkdir(parents=True)
    runtime = FakeRuntime(
        tmp_path,
        installed=True,
        reachable=True,
        kind="adopted",
        filesystem_authority="verified_local",
        model_folders={"checkpoints": [str(checkpoints)]},
    )
    runtime.authorized_adopted_roots = (authorized,)
    seen_roots = []

    def probe(**kwargs):
        seen_roots.append(Path(kwargs["models_root"]))
        return {
            **_hardware(**kwargs),
            "models_root": str(kwargs["models_root"]),
        }

    coordinator = ModelSetupCoordinator(
        catalog=_catalog(),
        runtime_manager=runtime,
        transfer=FakeTransfer(),
        hardware_probe=probe,
    )
    coordinator.downloads.capacity_probe = (
        lambda path, required: CapacityStatus(required + 100, True)
    )
    monkeypatch.setattr(coordinator, "_schedule", lambda operation_id: None)
    monkeypatch.setattr(
        coordinator,
        "_fit",
        lambda facts, variant: {
            "verdict": (
                "recommended"
                if Path(facts.get("models_root") or "") == checkpoints
                else "unsupported"
            ),
            "selected_variant_id": variant.id,
            "fallback_variant_ids": [],
            "reasons": [],
            "metrics": {},
            "evaluated_variant_id": variant.id,
        },
    )

    operation = await coordinator.operation(
        "repair",
        "starter",
        "starter-image",
    )

    assert operation["variant_id"] == "starter-image"
    assert operation["maintenance"] is True
    assert checkpoints in seen_roots


@pytest.mark.asyncio
async def test_standalone_install_still_requires_fit_or_explicit_override(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    coordinator, _ = _coordinator(tmp_path, monkeypatch)
    monkeypatch.setattr(
        coordinator,
        "_fit",
        lambda facts, variant: {
            "verdict": "exceeds_specs",
            "selected_variant_id": None,
            "fallback_variant_ids": [],
            "reasons": [],
            "metrics": {},
            "evaluated_variant_id": variant.id,
        },
    )

    with pytest.raises(SetupModelError) as exc:
        await coordinator.operation(
            "install",
            "starter",
            "starter-image",
        )
    assert exc.value.code == "FIT_OVERRIDE_REQUIRED"
    assert coordinator.downloads._operations == {}

    allowed = await coordinator.operation(
        "install",
        "starter",
        "starter-image",
        override_exceeds_specs=True,
    )
    assert allowed["fit"]["verdict"] == "exceeds_specs"
    assert allowed["maintenance"] is False


@pytest.mark.asyncio
async def test_standalone_install_hard_block_never_creates_operation(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    coordinator, _ = _coordinator(tmp_path, monkeypatch)
    monkeypatch.setattr(
        coordinator,
        "_fit",
        lambda facts, variant: {
            "verdict": "unsupported",
            "selected_variant_id": None,
            "fallback_variant_ids": [],
            "reasons": [{
                "code": "insufficient_destination_disk",
                "blocking": True,
                "message": "No disk.",
            }],
            "metrics": {},
            "evaluated_variant_id": variant.id,
        },
    )

    with pytest.raises(SetupModelError) as exc:
        await coordinator.operation(
            "install",
            "starter",
            "starter-image",
            override_exceeds_specs=True,
        )
    assert exc.value.code == "MODEL_BLOCKED"
    assert coordinator.downloads._operations == {}


@pytest.mark.asyncio
async def test_exact_maintenance_api_never_returns_fallback_variant(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main

    coordinator, _ = _coordinator(tmp_path, monkeypatch)
    primary = dataclasses.replace(
        coordinator.catalog.bundles[0].variants[0],
        fallback_variant_ids=("starter-small",),
    )
    small = _variant("starter-small")
    coordinator.catalog = Catalog(
        schema_version=1,
        generated_at="2026-01-01T00:00:00Z",
        bundles=(
            Bundle(
                id="starter",
                name="Starter",
                kind="image",
                default=True,
                description="Starter models",
                variants=(primary, small),
            ),
        ),
    )
    coordinator.downloads.catalog = coordinator.catalog
    monkeypatch.setattr(
        coordinator,
        "_fit",
        lambda facts, variant: {
            "verdict": "exceeds_specs",
            "selected_variant_id": "starter-small",
            "fallback_variant_ids": ["starter-small"],
            "reasons": [],
            "metrics": {},
            "evaluated_variant_id": variant.id,
        },
    )
    monkeypatch.setattr(main, "model_setup", coordinator)
    with TestClient(main.app) as client:
        verify = client.post(
            "/api/models/operations",
            json={
                "bundle_id": "starter",
                "variant_id": "starter-image",
                "action": "verify",
            },
        )
        repair = client.post(
            "/api/models/operations",
            json={
                "bundle_id": "starter",
                "variant_id": "starter-image",
                "action": "repair",
            },
        )

    assert verify.status_code == 200
    assert verify.json()["variant_id"] == "starter-image"
    assert repair.status_code == 200
    assert repair.json()["variant_id"] == "starter-image"


@pytest.mark.asyncio
async def test_repair_rejects_unsupported_variant_while_verify_remains_allowed(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    coordinator, _ = _coordinator(tmp_path, monkeypatch)
    monkeypatch.setattr(
        coordinator,
        "_fit",
        lambda facts, variant: {
            "verdict": "unsupported",
            "selected_variant_id": None,
            "fallback_variant_ids": [],
            "reasons": [{
                "code": "platform_unsupported",
                "blocking": True,
                "message": "Unsupported platform.",
            }],
            "metrics": {},
            "evaluated_variant_id": variant.id,
        },
    )

    verify = await coordinator.operation(
        "verify",
        "starter",
        "starter-image",
    )
    assert verify["action"] == "verify"
    with pytest.raises(SetupModelError) as exc:
        await coordinator.operation(
            "repair",
            "starter",
            "starter-image",
        )
    assert exc.value.code == "MODEL_UNSUPPORTED"


def test_standalone_install_api_respects_override_and_hard_block(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main

    coordinator, _ = _coordinator(tmp_path, monkeypatch)
    state = {"verdict": "exceeds_specs"}

    def fit(facts, variant):
        return {
            "verdict": state["verdict"],
            "selected_variant_id": None,
            "fallback_variant_ids": [],
            "reasons": (
                [{
                    "code": "insufficient_destination_disk",
                    "blocking": True,
                    "message": "No disk.",
                }]
                if state["verdict"] == "unsupported"
                else []
            ),
            "metrics": {},
            "evaluated_variant_id": variant.id,
        }

    monkeypatch.setattr(coordinator, "_fit", fit)
    monkeypatch.setattr(main, "model_setup", coordinator)
    with TestClient(main.app) as client:
        denied = client.post(
            "/api/models/operations",
            json={
                "bundle_id": "starter",
                "variant_id": "starter-image",
                "action": "install",
            },
        )
        allowed = client.post(
            "/api/models/operations",
            json={
                "bundle_id": "starter",
                "variant_id": "starter-image",
                "action": "install",
                "override_exceeds_specs": True,
            },
        )
        state["verdict"] = "unsupported"
        blocked = client.post(
            "/api/models/operations",
            json={
                "bundle_id": "starter",
                "variant_id": "starter-image",
                "action": "install",
                "override_exceeds_specs": True,
            },
        )

    assert denied.status_code == 409
    assert denied.json()["detail"]["code"] == "FIT_OVERRIDE_REQUIRED"
    assert allowed.status_code == 200
    assert allowed.json()["fit"]["verdict"] == "exceeds_specs"
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["code"] == "MODEL_BLOCKED"


@pytest.mark.asyncio
async def test_confirm_does_not_rerun_fallback_after_capacity_change(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    primary = dataclasses.replace(
        _variant("starter-image"),
        default=True,
        fallback_variant_ids=("starter-small",),
    )
    small = _variant("starter-small")
    catalog = Catalog(
        schema_version=1,
        generated_at="2026-01-01T00:00:00Z",
        bundles=(
            Bundle(
                id="starter",
                name="Starter",
                kind="image",
                default=True,
                description="Starter models",
                variants=(primary, small),
            ),
        ),
    )
    coordinator = ModelSetupCoordinator(
        catalog=catalog,
        runtime_manager=FakeRuntime(tmp_path),
        transfer=FakeTransfer(),
        hardware_probe=_hardware,
    )
    selections = 0

    original_selection = coordinator._selection

    def selection_once(*args, **kwargs):
        nonlocal selections
        selections += 1
        return original_selection(*args, **kwargs)

    monkeypatch.setattr(coordinator, "_selection", selection_once)
    monkeypatch.setattr(coordinator, "_schedule", lambda operation_id: None)
    monkeypatch.setattr(
        coordinator,
        "_fit",
        lambda facts, variant: {
            "verdict": "recommended",
            "selected_variant_id": variant.id,
            "fallback_variant_ids": [],
            "reasons": [],
            "metrics": {},
            "evaluated_variant_id": variant.id,
        },
    )
    preview = await coordinator.preview(
        variant_ids=["starter-image"],
    )
    selection_count = selections
    original_capacity = coordinator._capacity_preflight
    capacity_calls = 0

    def changed_capacity(variants):
        nonlocal capacity_calls
        capacity_calls += 1
        if capacity_calls == 1:
            return original_capacity(variants)
        raise SetupModelError(
            "INSUFFICIENT_DISK",
            "The selected capacity changed.",
        )

    monkeypatch.setattr(
        coordinator,
        "_capacity_preflight",
        changed_capacity,
    )
    with pytest.raises(SetupModelError, match="capacity changed") as exc:
        await coordinator.confirm(
            variant_ids=["starter-image"],
            preview_token=preview["token"],
        )

    assert exc.value.code == "INSUFFICIENT_DISK"
    assert selections == selection_count + 1
    assert coordinator.downloads._operations == {}


@pytest.mark.asyncio
async def test_model_operation_controls_are_wired(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    coordinator, _ = _coordinator(tmp_path, monkeypatch)
    monkeypatch.setattr(
        coordinator,
        "_fit",
        lambda facts, variant: {
            "verdict": "recommended",
            "selected_variant_id": variant.id,
            "fallback_variant_ids": [],
            "reasons": [],
            "metrics": {},
            "evaluated_variant_id": variant.id,
        },
    )
    operation = await coordinator.operation(
        "install",
        "starter",
        "starter-image",
    )

    snapshot = await coordinator.snapshot(operation["operation_id"])
    cancelled = await coordinator.control(
        operation["operation_id"],
        "cancel",
    )

    assert snapshot["state"] == "pending"
    assert cancelled["state"] == "cancelled"


class FakeCoordinator:
    async def close(self):
        return None

    async def plan(self):
        return {
            "hardware": {},
            "runtime": {"ready": True, "blocked": False},
            "recommended": [],
            "variants": [],
            "blocked": False,
        }

    async def preview(self, **kwargs):
        plan = await self.plan()
        return {
            **plan,
            "requested_variant_ids": [
                "starter-image",
            ],
            "requested": [{
                "bundle_id": "starter",
                "variant_id": "starter-image",
                "fit": {"verdict": "recommended"},
            }],
            "override_exceeds_specs": bool(
                kwargs.get("override_exceeds_specs")
            ),
            "token": "preview-token",
        }

    async def confirm(self, **kwargs):
        return {
            "confirmed": True,
            "operations": [],
            **kwargs,
        }

    async def catalog_public(self, *, operation_id=None):
        return {"variants": [], "operation_id": operation_id}

    async def operation(self, action, bundle_id, variant_id, **kwargs):
        return {
            "operation_id": "operation-1",
            "action": action,
            "bundle_id": bundle_id,
            "variant_id": variant_id,
        }

    async def snapshot(self, operation_id):
        return {"operation_id": operation_id, "state": "ready"}

    async def wait(self, operation_id):
        return {
            "operation_id": operation_id,
            "state": "ready",
            "variant_id": "starter-image",
        }

    async def control(self, operation_id, action):
        return {"operation_id": operation_id, "state": action}


def test_setup_and_model_api_surfaces_are_safe(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    monkeypatch.setattr(main, "model_setup", FakeCoordinator())
    with TestClient(main.app) as client:
        plan = client.get("/api/setup")
        confirm = client.post(
            "/api/setup",
            json={
                "variant_ids": ["starter-image"],
                "preview_token": "token",
            },
        )
        preview = client.post("/api/setup/preview", json={})
        models = client.get("/api/models")
        operation = client.post(
            "/api/models/operations",
            json={
                "bundle_id": "starter",
                "variant_id": "starter-image",
                "action": "repair",
            },
        )
        snapshot = client.get("/api/models/operations/operation-1")
        control = client.post(
            "/api/models/operations/operation-1/retry"
        )

    assert plan.status_code == 200
    assert confirm.status_code == 200
    assert confirm.json()["confirmed"] is True
    assert preview.status_code == 200
    assert models.status_code == 200
    assert operation.json()["action"] == "repair"
    assert snapshot.json()["state"] == "ready"
    assert control.json()["state"] == "retry"
    assert "url" not in json.dumps(operation.json()).lower()


@pytest.mark.parametrize(
    ("url", "has_auth"),
    [
        ("https://huggingface.co/owner/model/resolve/main/file", True),
        ("https://example.test/model", False),
    ],
)
def test_http_transfer_limits_credential_scope_and_parses_ranges(
    monkeypatch,
    url,
    has_auth,
):
    monkeypatch.setenv("HF_TOKEN", "server-only-secret")
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            206,
            request=request,
            content=b"abc",
            headers={
                "Content-Range": "bytes 4-6/7",
                "ETag": "etag-1",
            },
        )

    transfer = HttpModelTransfer(
        transport=httpx.MockTransport(handler),
    )
    response = transfer.open(TransferRequest(
        url=url,
        range_start=4,
        expected_size=7,
        identity="etag-1",
    ))
    try:
        assert response.range_start == 4
        assert response.range_end == 6
        assert response.range_total == 7
        assert response.expected_size == 7
        assert list(response.chunks) == [b"abc"]
        assert ("Authorization" in seen[0].headers) is has_auth
        if has_auth:
            assert seen[0].headers["Authorization"] == "Bearer server-only-secret"
    finally:
        response.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure_point", ["open", "read"])
async def test_real_transfer_http_failures_become_retryable_operations(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
    failure_point,
):
    coordinator, runtime = _coordinator(
        tmp_path,
        monkeypatch,
    )
    runtime.models_root.mkdir(parents=True)
    (runtime.models_root / "checkpoints").mkdir()

    class FailingStream(httpx.SyncByteStream):
        def __iter__(self):
            yield b"abc"
            raise httpx.ReadError(
                "read failed",
                request=httpx.Request(
                    "GET",
                    "https://example.test/model",
                ),
            )

    def handler(request):
        if failure_point == "open":
            raise httpx.ConnectError(
                "open failed",
                request=request,
            )
        return httpx.Response(
            200,
            request=request,
            headers={
                "Content-Length": "10",
                "ETag": "etag",
            },
            stream=FailingStream(),
        )

    coordinator.downloads.transfer = HttpModelTransfer(
        transport=httpx.MockTransport(handler),
    )
    monkeypatch.setattr(
        coordinator,
        "_fit",
        lambda facts, variant: {
            "verdict": "recommended",
            "selected_variant_id": variant.id,
            "fallback_variant_ids": [],
            "reasons": [],
            "metrics": {},
            "evaluated_variant_id": variant.id,
        },
    )
    operation = await coordinator.operation(
        "install",
        "starter",
        "starter-image",
    )
    failed = await coordinator.control(
        operation["operation_id"],
        "advance",
    )

    assert failed["state"] == "failed"
    assert failed["error"]["code"] in {
        "TRANSFER_UNAVAILABLE",
        "TRANSFER_INTERRUPTED",
    }
    assert "https://" not in json.dumps(failed["error"])
    assert failed["can_retry"] is True
    retried = await coordinator.control(
        operation["operation_id"],
        "retry",
    )
    assert retried["state"] == "pending"


@pytest.mark.asyncio
async def test_unknown_model_operation_and_action_have_structured_errors(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    coordinator = FakeCoordinator()
    monkeypatch.setattr(main, "model_setup", coordinator)
    with TestClient(main.app) as client:
        missing = client.get("/api/models/operations/missing")
        action = client.post(
            "/api/models/operations/operation-1/not-an-action"
        )

    assert missing.status_code == 200
    assert action.status_code == 200


class ErrorCoordinator(FakeCoordinator):
    async def snapshot(self, operation_id):
        raise SetupModelError(
            "OPERATION_NOT_FOUND",
            "The operation is unknown.",
            status_code=404,
        )

    async def control(self, operation_id, action):
        raise SetupModelError(
            "ACTION_NOT_ALLOWED",
            "The model action is not supported.",
            status_code=422,
        )


def test_unknown_model_operation_api_errors_are_structured(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    monkeypatch.setattr(main, "model_setup", ErrorCoordinator())
    with TestClient(main.app) as client:
        missing = client.get("/api/models/operations/missing")
        action = client.post(
            "/api/models/operations/operation-1/not-an-action"
        )

    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "OPERATION_NOT_FOUND"
    assert action.status_code == 422
    assert action.json()["detail"]["code"] == "ACTION_NOT_ALLOWED"


def test_cli_setup_and_model_commands_are_exposed(
    monkeypatch,
    capsys,
):
    from app import cli

    coordinator = FakeCoordinator()
    monkeypatch.setattr(cli, "_model_coordinator", lambda: coordinator)
    monkeypatch.setattr(
        coordinator,
        "confirm",
        lambda **kwargs: asyncio.sleep(
            0,
            result={
                "confirmed": True,
                "operations": [],
                "completed_operations": [],
            },
        ),
    )

    assert cli.main(["setup", "--plan", "--json"]) == 0
    assert cli.main(["models", "list", "--json"]) == 0
    assert cli.main([
        "models",
        "install",
        "starter",
        "starter-image",
        "--json",
    ]) == 0

    output = capsys.readouterr().out
    assert '"variants": []' in output
    assert '"operation_id": "operation-1"' in output


def test_cli_install_waits_in_each_new_coordinator(
    monkeypatch,
):
    from app import cli

    calls = []

    class Invocation:
        async def operation(self, *args, **kwargs):
            calls.append("operation")
            return {"operation_id": f"op-{len(calls)}", "state": "pending"}

        async def wait(self, operation_id):
            calls.append(f"wait:{operation_id}")
            return {
                "operation_id": operation_id,
                "variant_id": "starter-image",
                "state": "ready",
            }

    monkeypatch.setattr(cli, "_model_coordinator", lambda: Invocation())

    assert cli.main([
        "models",
        "install",
        "starter",
        "starter-image",
        "--json",
    ]) == 0
    assert cli.main([
        "models",
        "verify",
        "starter",
        "starter-image",
        "--json",
    ]) == 0
    assert calls == [
        "operation",
        "wait:op-1",
        "operation",
        "wait:op-3",
    ]


def test_cli_failed_operation_returns_nonzero(monkeypatch):
    from app import cli

    class FailedInvocation:
        async def operation(self, *args, **kwargs):
            return {"operation_id": "failed-op", "state": "pending"}

        async def wait(self, operation_id):
            return {
                "operation_id": operation_id,
                "variant_id": "starter-image",
                "state": "failed",
                "error": {"code": "TRANSFER_UNAVAILABLE"},
            }

    monkeypatch.setattr(cli, "_model_coordinator", lambda: FailedInvocation())
    result = cli.main([
        "models",
        "install",
        "starter",
        "starter-image",
        "--json",
    ])

    assert result == 1


def test_cli_setup_asks_for_one_confirmation(
    monkeypatch,
    capsys,
):
    from app import cli

    coordinator = FakeCoordinator()
    confirmations = []
    monkeypatch.setattr(cli, "_model_coordinator", lambda: coordinator)
    monkeypatch.setattr(
        coordinator,
        "preview",
        lambda **kwargs: asyncio.sleep(0, result={
            "hardware": {},
            "runtime": {"ready": True, "blocked": False},
            "recommended": ["starter-image"],
            "requested_variant_ids": ["starter-image"],
            "override_exceeds_specs": bool(
                kwargs.get("override_exceeds_specs")
            ),
            "variants": [{
                "bundle_id": "starter",
                "variant_id": "starter-image",
                "fit_label": "Recommended",
            }],
            "token": "preview-token",
            "blocked": False,
        }),
    )
    monkeypatch.setattr(
        coordinator,
        "confirm",
        lambda **kwargs: asyncio.sleep(0, result={
            "confirmed": True,
            "operations": [],
        }),
    )
    monkeypatch.setattr(
        "builtins.input",
        lambda prompt="": confirmations.append(prompt) or "yes",
    )
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)

    assert cli.main(["setup"]) == 0
    assert len(confirmations) == 1
    output = capsys.readouterr().out
    assert "starter-image: Recommended" in output
    assert "Kiyora setup complete" in output


def test_cli_explicit_override_previews_exact_requested_set(
    monkeypatch,
    capsys,
):
    from app import cli

    coordinator = FakeCoordinator()
    confirmations = []
    confirmed = {}
    monkeypatch.setattr(cli, "_model_coordinator", lambda: coordinator)
    monkeypatch.setattr(
        coordinator,
        "preview",
        lambda **kwargs: asyncio.sleep(0, result={
            "hardware": {},
            "runtime": {"ready": True, "blocked": False},
            "recommended": ["recommended-image"],
            "requested_variant_ids": ["explicit-heavy"],
            "override_exceeds_specs": True,
            "token": "preview-token",
            "variants": [
                {
                    "bundle_id": "starter",
                    "variant_id": "recommended-image",
                    "fit_label": "Recommended",
                },
                {
                    "bundle_id": "starter",
                    "variant_id": "explicit-heavy",
                    "fit_label": "Exceeds detected specs",
                },
            ],
            "blocked": False,
        }),
    )

    async def confirm(**kwargs):
        confirmed.update(kwargs)
        return {
            "confirmed": True,
            "operations": [],
        }

    monkeypatch.setattr(coordinator, "confirm", confirm)
    monkeypatch.setattr(
        "builtins.input",
        lambda prompt: confirmations.append(prompt) or "yes",
    )
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)

    assert cli.main([
        "setup",
        "--variant",
        "explicit-heavy",
        "--override-exceeds-specs",
    ]) == 0

    output = capsys.readouterr().out
    assert "* starter/explicit-heavy: Exceeds detected specs" in output
    assert "Over-spec override: enabled" in output
    assert confirmed["variant_ids"] == ["explicit-heavy"]
    assert confirmed["override_exceeds_specs"] is True
    assert len(confirmations) == 1


@pytest.mark.parametrize("failure", [None, "VARIANT_NOT_FOUND", "INSUFFICIENT_DISK"])
def test_cli_plan_previews_models_that_need_an_override(monkeypatch, capsys, failure):
    from app import cli

    class OverrideCoordinator(FakeCoordinator):
        async def plan(self):
            return {
                **await super().plan(),
                "variants": [{
                    "bundle_id": "starter",
                    "variant_id": "heavy",
                    "fit_label": "Exceeds detected specs",
                    "requires_override": True,
                }],
            }

        async def preview(self, **kwargs):
            if not kwargs.get("override_exceeds_specs"):
                raise SetupModelError(
                    "FIT_OVERRIDE_REQUIRED",
                    "This model exceeds detected specs; explicit override is required.",
                    status_code=409,
                )
            if failure:
                raise SetupModelError(failure, failure, status_code=409)
            return await super().preview(**kwargs)

    monkeypatch.setattr(cli, "_model_coordinator", OverrideCoordinator)

    if failure:
        assert cli.main(["setup", "--variant", "heavy", "--plan"]) != 0
        assert failure in capsys.readouterr().err
        return

    assert cli.main(["setup", "--variant", "heavy", "--plan"]) == 0

    output = capsys.readouterr().out
    assert "* starter/heavy: Exceeds detected specs" in output
    assert "requires --override-exceeds-specs" in output
    assert "Over-spec override: enabled" not in output
    assert cli.main(["setup", "--variant", "heavy", "--yes"]) != 0


def test_cli_json_preview_is_written_before_confirmation(monkeypatch, capsys):
    from app import cli

    coordinator = FakeCoordinator()
    monkeypatch.setattr(cli, "_model_coordinator", lambda: coordinator)
    monkeypatch.setattr(
        coordinator,
        "confirm",
        lambda **kwargs: asyncio.sleep(0, result={
            "confirmed": True,
            "operations": [],
        }),
    )
    monkeypatch.setattr("builtins.input", lambda prompt="": "yes")
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)

    assert cli.main([
        "setup",
        "--variant",
        "explicit-heavy",
        "--override-exceeds-specs",
        "--json",
    ]) == 0

    captured = capsys.readouterr()
    assert "Selected: starter-image" in captured.err
    assert "Over-spec override: enabled" in captured.err
    assert "Install the selected Kiyora setup?" in captured.err
    assert "Install the selected Kiyora setup?" not in captured.out
    assert '"confirmed": true' in captured.out


def test_model_manager_markup_and_browser_contracts():
    from app import config

    source = (config.STATIC_DIR / "app.js").read_text(encoding="utf-8")
    html = (config.TEMPLATES_DIR / "index.html").read_text(encoding="utf-8")

    for element_id in (
        "model-manager",
        "model-runtime",
        "model-manager-list",
        "btn-review-model-setup",
        "btn-confirm-model-setup",
        "model-over-spec-wrap",
        "model-over-spec",
        "model-operation-list",
    ):
        assert f'id="{element_id}"' in html
    assert 'aria-describedby="model-selection-summary"' in html
    assert '"/api/setup/preview"' in source
    assert "preview_token: preview.token" in source
    assert "SETUP_PREVIEW_CHANGED" in source
    assert "MODEL_OPERATIONS_STORAGE" in source
    assert 'button.type = "button"' in source
    assert "MODEL_OPERATIONS_STORAGE" in source


def test_model_manager_real_browser_caller_harness():
    from app import config

    fixture = config.BASE_DIR / "tests" / "fixtures" / (
        "model-manager-harness.js"
    )
    result = subprocess.run(
        [
            "node",
            str(fixture),
            str(config.STATIC_DIR / "app.js"),
        ],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert "model manager harness passed" in result.stdout
