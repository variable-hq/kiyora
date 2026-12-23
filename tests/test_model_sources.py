from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import config, model_inventory, model_sources
from app.comfy_runtime import RuntimeDescriptor, resolve_model_folder


def _evidence(folders: dict[str, tuple[str, ...]], *, state: str = "ok"):
    return model_sources.RendererEvidence(
        backend_id="local",
        endpoint="http://127.0.0.1:8188",
        state=state,
        folders=folders,
        detail=None if state == "ok" else f"renderer_{state}",
        fetched_at=time.time(),
    )


def _detection(model_folders: dict[str, tuple[str, ...]] | None = None):
    return SimpleNamespace(
        reachable=True,
        model_folders=model_folders or {},
        filesystem_authority="unknown",
        descriptor=lambda _manager: SimpleNamespace(
            models_root=config.MODELS_DIR,
            authorized_roots=(),
        ),
    )


def _wait_scan(client: TestClient, scan_id: str) -> dict:
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        response = client.get(f"/api/models/scans/{scan_id}")
        assert response.status_code == 200
        scan = response.json()
        if scan["state"] != "running":
            return scan
        time.sleep(0.01)
    raise AssertionError("model inventory scan did not finish")


def _full_inventory(client: TestClient) -> dict:
    files: list[dict] = []
    cursor: str | None = None
    for _ in range(100):
        url = "/api/models/inventory?full=1"
        if cursor:
            url += f"&cursor={cursor}"
        response = client.get(url)
        assert response.status_code == 200, response.text
        page = response.json()
        if (page.get("scan") or {}).get("state") == "running":
            _wait_scan(client, page["scan"]["scan_id"])
            cursor = None
            continue
        files.extend(page.get("files") or [])
        cursor = (page.get("pagination") or {}).get("next_cursor")
        if not cursor:
            page["files"] = files
            return page
    raise AssertionError("full inventory did not finish paging")


def test_preview_validates_without_recursive_enumeration_and_add_remove(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "primary")
    monkeypatch.setattr(config, "MODEL_PATHS", ())
    external = tmp_path / "external"
    (external / "checkpoints").mkdir(parents=True)
    (external / "loras").mkdir()
    (external / "checkpoints" / "a.safetensors").write_bytes(b"a")
    (external / "loras" / "b.safetensors").write_bytes(b"b")
    real_scandir = model_sources.os.scandir

    def no_scandir(*args, **kwargs):
        raise AssertionError("preview must not enumerate files")

    monkeypatch.setattr(model_sources.os, "scandir", no_scandir)
    preview = model_sources.preview_source(external)
    monkeypatch.setattr(model_sources.os, "scandir", real_scandir)
    assert preview["mode"] == "read_only"
    assert preview["path"] == str(external.resolve())
    assert preview["categories"] == {
        "checkpoints": str((external / "checkpoints").resolve()),
        "loras": str((external / "loras").resolve()),
    }

    source = model_sources.add_source(external, origin="detected")
    assert source.origin == "detected"
    assert source.mode == "read_only"
    assert any(item.id == source.id for item in model_sources.list_sources())

    with pytest.raises(model_sources.SourceError) as duplicate:
        model_sources.preview_source(external)
    assert duplicate.value.code == "SOURCE_DUPLICATE"

    model_sources.remove_source(source.id)
    assert not any(item.id == source.id for item in model_sources.list_sources())


def test_manual_source_rejects_primary_overlap_symlink_escape_and_unconfirmed_slow_mount(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    primary = tmp_path / "primary"
    primary.mkdir()
    monkeypatch.setattr(config, "MODELS_DIR", primary)
    monkeypatch.setattr(config, "MODEL_PATHS", ())

    with pytest.raises(model_sources.SourceError) as overlap:
        model_sources.preview_source(primary / "checkpoints")
    assert overlap.value.code in {"OVERLAPS_WRITABLE_ROOT", "PATH_NOT_FOUND"}
    (primary / "checkpoints").mkdir()
    with pytest.raises(model_sources.SourceError) as overlap:
        model_sources.preview_source(primary / "checkpoints")
    assert overlap.value.code == "OVERLAPS_WRITABLE_ROOT"

    source = tmp_path / "source"
    source.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (source / "checkpoints").symlink_to(outside, target_is_directory=True)
    with pytest.raises(model_sources.SourceError) as escape:
        model_sources.preview_source(source)
    assert escape.value.code == "SYMLINK_ESCAPE"

    def fail_resolve(_path):
        raise AssertionError("slow mounts must be rejected before probes")

    monkeypatch.setattr(model_sources, "_safe_resolve", fail_resolve)
    with pytest.raises(model_sources.SourceError) as slow:
        model_sources.preview_source("/mnt/c/models")
    assert slow.value.code == "SLOW_MOUNT_CONFIRM_REQUIRED"


def test_read_only_source_precedence_blocks_write_resolution_even_for_adopted_alias(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "primary")
    monkeypatch.setattr(config, "MODEL_PATHS", ())
    adopted = tmp_path / "adopted"
    source = adopted / "existing-models"
    (source / "checkpoints").mkdir(parents=True)
    source_obj = model_sources.add_source(source)
    assert source_obj.mode == "read_only"

    descriptor = RuntimeDescriptor(
        kind="adopted",
        url="http://127.0.0.1:8188",
        filesystem_authority="verified_local",
        authorized_roots=(adopted,),
    )
    monkeypatch.setattr("app.comfy_runtime.os.access", lambda _path, _mode: True)
    direct = resolve_model_folder(
        descriptor,
        "checkpoints",
        reported_folders={"checkpoints": (source / "checkpoints",)},
    )
    assert direct.installable is False
    assert direct.reason_code == "read_only_source"
    assert direct.candidates[0].reason_code == "read_only_source"

    alias = tmp_path / "alias"
    alias.symlink_to(adopted, target_is_directory=True)
    aliased = RuntimeDescriptor(
        kind="adopted",
        url="http://127.0.0.1:8188",
        filesystem_authority="verified_local",
        authorized_roots=(alias,),
    )
    via_alias = resolve_model_folder(
        aliased,
        "checkpoints",
        reported_folders={"checkpoints": (alias / "existing-models" / "checkpoints",)},
    )
    assert via_alias.installable is False
    assert via_alias.reason_code == "read_only_source"


def test_requirement_resolution_uses_renderer_order_and_unknown_fallback(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    primary = tmp_path / "primary"
    primary.mkdir()
    monkeypatch.setattr(config, "MODELS_DIR", primary)
    monkeypatch.setattr(config, "MODEL_PATHS", ())
    first = tmp_path / "first"
    second = tmp_path / "second"
    for root in (first, second):
        (root / "checkpoints").mkdir(parents=True)
    (second / "checkpoints" / "model.safetensors").write_bytes(b"model")
    first_source = model_sources.add_source(first)
    second_source = model_sources.add_source(second)

    evidence = _evidence(
        {
            "checkpoints": (
                str(second / "checkpoints"),
                str(first / "checkpoints"),
            )
        }
    )
    result = model_sources.resolve_requirements(
        ["checkpoints/model.safetensors"],
        evidence=evidence,
    )["checkpoints/model.safetensors"]
    assert result.resolved is True
    assert result.source_id == second_source.id

    unapproved = tmp_path / "unapproved" / "checkpoints"
    unapproved.mkdir(parents=True)
    unshadowed = model_sources.resolve_requirements(
        [
            "checkpoints/model.safetensors",
        ],
        evidence=_evidence(
            {
                "checkpoints": (
                    str(unapproved),
                    str(second / "checkpoints"),
                )
            }
        ),
    )["checkpoints/model.safetensors"]
    assert unshadowed.resolved is True
    assert unshadowed.source_id == second_source.id

    (unapproved / "model.safetensors").write_bytes(b"shadow")
    shadowed = model_sources.resolve_requirements(
        [
            "checkpoints/model.safetensors",
        ],
        evidence=_evidence(
            {
                "checkpoints": (
                    str(unapproved),
                    str(second / "checkpoints"),
                )
            }
        ),
    )["checkpoints/model.safetensors"]
    assert shadowed.resolved is False
    assert shadowed.reason == "unresolved_shadow_risk"

    unavailable = model_sources.resolve_requirements(
        ["checkpoints/model.safetensors"],
        evidence=_evidence({}, state="unavailable"),
    )["checkpoints/model.safetensors"]
    assert unavailable.resolved is False
    assert unavailable.reason == "renderer_unavailable"

    primary_file = primary / "checkpoints" / "local.safetensors"
    primary_file.parent.mkdir(parents=True)
    primary_file.write_bytes(b"local")
    fallback = model_sources.resolve_requirements(
        ["checkpoints/local.safetensors"],
        evidence=None,
    )["checkpoints/local.safetensors"]
    assert fallback.resolved is True
    assert fallback.source_origin == "configured"

    assert first_source.id != second_source.id


def test_configured_sources_are_read_only_and_primary_overlaps_are_skipped(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    primary = tmp_path / "primary"
    (primary / "nested").mkdir(parents=True)
    external = tmp_path / "external"
    (external / "checkpoints").mkdir(parents=True)
    monkeypatch.setattr(config, "MODELS_DIR", primary)
    monkeypatch.setattr(config, "MODEL_PATHS", (external, primary / "nested"))
    sources = model_sources.list_sources()
    assert [source.path for source in sources] == [external.resolve()]
    assert sources[0].origin == "config"
    assert sources[0].mode == "read_only"
    with pytest.raises(model_sources.SourceError) as duplicate:
        model_sources.preview_source(external)
    assert duplicate.value.code == "SOURCE_DUPLICATE"
    with pytest.raises(model_sources.SourceError) as configured:
        model_sources.remove_source(sources[0].id)
    assert configured.value.code == "CONFIG_SOURCE_READ_ONLY"


def test_detect_candidates_skips_slow_mounts_before_probing(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(model_sources, "FIXED_DETECT_PATHS", ())
    called: list[Path] = []
    real_stat = model_sources._safe_stat

    def guarded_stat(path):
        called.append(Path(path))
        return real_stat(path)

    monkeypatch.setattr(model_sources, "_safe_stat", guarded_stat)
    evidence = _evidence({"checkpoints": ("/mnt/c/models/checkpoints",)})
    result = model_sources.detect_candidates(evidence)
    assert result["candidates"] == []
    assert result["skipped"][0]["reason"] == "slow_mount"
    assert not any("/mnt/c" in str(path) for path in called)


def test_fresh_instance_auto_detect_complete_inventory_and_manual_fallback(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main

    primary = tmp_path / "fresh-primary"
    primary.mkdir()
    monkeypatch.setattr(config, "MODELS_DIR", primary)
    monkeypatch.setattr(config, "MODEL_PATHS", ())
    monkeypatch.setattr(model_sources, "FIXED_DETECT_PATHS", ())
    model_inventory.invalidate_inventory_scans()

    existing = tmp_path / "existing ComfyUI" / "models"
    (existing / "checkpoints").mkdir(parents=True)
    (existing / "loras").mkdir()
    # More files than the legacy single-shot 2000-file cap.
    for index in range(2005):
        (existing / "checkpoints" / f"model-{index:04d}.safetensors").write_bytes(b"")
    duplicate = existing / "checkpoints" / "model-0000.safetensors"
    second = tmp_path / "second-models"
    (second / "checkpoints").mkdir(parents=True)
    (second / "checkpoints" / duplicate.name).write_bytes(b"duplicate")
    (existing / "loras" / "style.safetensors").write_bytes(b"style")

    folders = {
        "checkpoints": (
            str(second / "checkpoints"),
            str(existing / "checkpoints"),
        ),
        "loras": (str(existing / "loras"),),
    }
    evidence = _evidence(folders)

    async def detect_runtime():
        return _detection(folders)

    async def fetch_evidence(_backend, *, timeout=2.0):
        return evidence

    monkeypatch.setattr(main, "_detect_model_runtime", detect_runtime)
    monkeypatch.setattr(model_sources, "fetch_renderer_evidence", fetch_evidence)

    with TestClient(main.app) as client:
        detected = client.post("/api/models/detect", json={})
        assert detected.status_code == 200, detected.text
        body = detected.json()
        assert body["state"] == "ok"
        available = [item for item in body["candidates"] if item["status"] == "available"]
        assert {item["path"] for item in available} == {
            str(existing),
            str(second),
        }

        added = client.post(
            "/api/models/sources",
            json={
                "path": str(existing),
                "categories": {
                    "checkpoints": str(existing / "checkpoints"),
                    "loras": str(existing / "loras"),
                },
                "origin": "detected",
            },
        )
        assert added.status_code == 200, added.text
        scan = _wait_scan(client, added.json()["scan"]["scan_id"])
        assert scan["state"] == "complete"

        added_second = client.post(
            "/api/models/sources",
            json={
                "path": str(second),
                "categories": {"checkpoints": str(second / "checkpoints")},
                "origin": "detected",
            },
        )
        assert added_second.status_code == 200, added_second.text
        _wait_scan(client, added_second.json()["scan"]["scan_id"])

        full = _full_inventory(client)
        assert full["full_listing"] is True
        assert full["pagination"]["complete"] is True
        assert full["pagination"]["total_files"] == 2007
        assert len(full["files"]) == 2007
        assert not any(
            warning["code"] == "inventory_truncated"
            for warning in full["warnings"]
        )
        assert full["limits"]["truncated"] is False
        assert full["limits"]["complete"] is True
        assert all(item.get("source_id") for item in full["files"])
        assert all(item.get("mode") == "read_only" for item in full["files"])
        assert {source["visibility"] for source in full["sources"]} == {"visible"}
        relative_paths = [item["relative_path"] for item in full["files"]]
        assert "loras/style.safetensors" in relative_paths
        assert "checkpoints/model-0000.safetensors" in relative_paths
        duplicates = [
            item
            for item in full["files"]
            if item["relative_path"] == "checkpoints/model-0000.safetensors"
        ]
        assert len(duplicates) == 2
        # The earlier renderer folder wins; the later source is shadowed.
        assert any(item.get("visibility") == "effective" for item in duplicates)
        assert any(item.get("shadowed") is True for item in duplicates)

        # No file was moved, copied or rewritten by detection or scanning.
        assert sum(1 for _ in (existing / "checkpoints").iterdir()) == 2005
        assert duplicate.parent == existing / "checkpoints"
        assert duplicate.read_bytes() == b""

        # Manual fallback validates a pre-existing arbitrary folder.
        manual = client.post(
            "/api/models/sources/preview",
            json={"path": str(second), "category": "checkpoints"},
        )
        assert manual.status_code == 409
        assert manual.json()["detail"]["code"] == "SOURCE_DUPLICATE"

        removed = client.delete(f"/api/models/sources/{added.json()['source']['id']}")
        assert removed.status_code == 200
        after_remove = _full_inventory(client)
        assert after_remove["pagination"]["total_files"] == 1


def test_auto_detect_unavailable_reports_reason_for_manual_fallback(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main

    monkeypatch.setattr(model_sources, "FIXED_DETECT_PATHS", ())
    monkeypatch.setattr(main, "_detect_model_runtime", lambda: _async_value(_detection()))

    async def fetch_evidence(_backend, *, timeout=2.0):
        return _evidence({}, state="unavailable")

    monkeypatch.setattr(model_sources, "fetch_renderer_evidence", fetch_evidence)
    with TestClient(main.app) as client:
        response = client.post("/api/models/detect", json={})
    assert response.status_code == 200
    body = response.json()
    assert body["candidates"] == []
    assert body["reason"] == "renderer_unavailable"


async def _async_value(value):
    return value


def test_job_admission_is_scoped_to_actual_backend_and_keeps_check_models_bypass(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import json

    import app.main as main

    primary = tmp_path / "primary"
    primary.mkdir()
    monkeypatch.setattr(config, "MODELS_DIR", primary)
    monkeypatch.setattr(config, "MODEL_PATHS", ())
    external = tmp_path / "external-models"
    (external / "checkpoints").mkdir(parents=True)
    (external / "checkpoints" / "only-visible.safetensors").write_bytes(b"model")
    model_sources.add_source(external)
    backends_file = tmp_path / "backends-sources.json"
    backends_file.write_text(
        json.dumps(
            {
                "default": "a",
                "backends": [
                    {
                        "id": "a",
                        "label": "A",
                        "kind": "local",
                        "url": "http://127.0.0.1:8188",
                        "check_models": True,
                    },
                    {
                        "id": "b",
                        "label": "B",
                        "kind": "local",
                        "url": "http://127.0.0.1:8189",
                        "check_models": True,
                    },
                    {
                        "id": "noc",
                        "label": "No check",
                        "kind": "local",
                        "url": "http://127.0.0.1:8190",
                        "check_models": False,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(config, "BACKENDS_FILE", backends_file)
    monkeypatch.setattr(main.manager, "wake", lambda: None)
    calls: list[str] = []

    async def fetch_evidence(backend, *, timeout=2.0):
        calls.append(backend.id)
        if backend.id == "a":
            return _evidence({"checkpoints": (str(external / "checkpoints"),)})
        return _evidence({"checkpoints": ()})

    monkeypatch.setattr(model_sources, "fetch_renderer_evidence", fetch_evidence)
    model_sources.invalidate_evidence_cache()
    with TestClient(main.app) as client:
        monkeypatch.setattr(
            main.registry.profiles["sdxl_fast"],
            "requires_models",
            ["checkpoints/only-visible.safetensors"],
        )
        allowed = client.post(
            "/api/jobs",
            json={
                "profile": "sdxl_fast",
                "prompt": "a spice jar",
                "backend": "a",
            },
        )
        hidden = client.post(
            "/api/jobs",
            json={
                "profile": "sdxl_fast",
                "prompt": "a spice jar",
                "backend": "b",
            },
        )
        bypass = client.post(
            "/api/jobs",
            json={
                "profile": "sdxl_fast",
                "prompt": "a spice jar",
                "backend": "noc",
            },
        )
    assert allowed.status_code == 200, allowed.text
    assert hidden.status_code != 200
    assert "missing model" in hidden.text.lower()
    assert bypass.status_code == 200, bypass.text
    assert calls == ["a", "b"]


def test_worker_rechecks_requirements_with_fresh_renderer_evidence(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main
    from app.jobs import JobManager

    primary = tmp_path / "primary"
    primary.mkdir()
    monkeypatch.setattr(config, "MODELS_DIR", primary)
    monkeypatch.setattr(config, "MODEL_PATHS", ())
    external = tmp_path / "external-models"
    (external / "checkpoints").mkdir(parents=True)
    model_file = external / "checkpoints" / "needed.safetensors"
    model_file.write_bytes(b"model")
    model_sources.add_source(external)
    main.registry.reload()
    monkeypatch.setattr(
        main.registry.profiles["sdxl_fast"],
        "requires_models",
        ["checkpoints/needed.safetensors"],
    )

    class FakeBackends:
        def resolve(self, _backend_id):
            return SimpleNamespace(
                id="fresh",
                url="http://127.0.0.1:8188",
                token="",
                tier="local",
                check_models=True,
                enabled=True,
                rating="public",
                origin="core",
                hourly_usd=0.0,
                is_local=True,
                is_paid=False,
                client=lambda: None,
            )

    calls: list[bool] = []

    async def get_evidence(_backend, *, fresh=False):
        calls.append(fresh)
        return _evidence({"checkpoints": (str(external / "checkpoints"),)})

    monkeypatch.setattr(model_sources, "get_renderer_evidence", get_evidence)
    model_file.unlink()
    job_id = "w" * 32
    temp_db_for_api.create_job(
        {
            "id": job_id,
            "profile": "sdxl_fast",
            "prompt": "test",
            "backend": "fresh",
            "mode": "local",
            "status": "running",
            "policy_rating": "public",
            "policy_origin": "core",
            "started_at": temp_db_for_api.now_iso(),
        }
    )
    worker = JobManager(main.registry, FakeBackends(), main.lora_registry)
    import asyncio

    asyncio.run(worker._run(temp_db_for_api.get_job(job_id)))
    failed = temp_db_for_api.get_job(job_id)
    assert failed["status"] == "failed"
    assert "missing model" in (failed.get("error") or "").lower()
    assert calls == [True]


def test_inventory_scan_cancellation_stops_scheduling_and_discards_results(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import threading

    started = threading.Event()
    stopped = threading.Event()
    calls = {"count": 0}

    def fake_entries(root, extra_sources):
        return (
            [
                {"name": "checkpoints", "path": root / "checkpoints", "root": root},
                {"name": "loras", "path": root / "loras", "root": root},
            ],
            [],
        )

    def slow_scan(entry, *, referenced_by, warnings, cancel_event, progress=None):
        calls["count"] += 1
        if calls["count"] == 1:
            started.set()
            cancelled = cancel_event.wait(2.0)
            if cancelled:
                stopped.set()
                return [], {"name": entry["name"]}, cancelled, 0
        return [], {"name": entry["name"]}, False, 0

    monkeypatch.setattr(model_inventory, "_full_scan_entries", fake_entries)
    monkeypatch.setattr(model_inventory, "_scan_full_entry", slow_scan)
    model_inventory.invalidate_inventory_scans()
    scan = model_inventory.start_inventory_scan(
        models_root=tmp_path,
        extra_sources=[],
        profiles=[],
    )
    assert started.wait(1.0)
    cancelled = model_inventory.cancel_inventory_scan(scan["scan_id"])
    assert cancelled["state"] == "cancelled"
    assert stopped.wait(1.0)
    time.sleep(0.02)
    current = model_inventory.get_inventory_scan(scan["scan_id"])
    assert current["state"] == "cancelled"
    assert current["total_files"] == 0
    assert calls["count"] == 1


def test_config_model_paths_toml_and_env_precedence(tmp_path, monkeypatch):
    from tests.test_config_t003 import _config_snapshot

    values = _config_snapshot(
        tmp_path,
        monkeypatch,
        toml='[models]\npaths = ["extra-one", "extra-two"]\n',
    )
    assert values["model_paths"] == [
        str(tmp_path / "xdg-config" / "kiyora" / "extra-one"),
        str(tmp_path / "xdg-config" / "kiyora" / "extra-two"),
    ]
    env_values = _config_snapshot(
        tmp_path / "env",
        monkeypatch,
        toml='[models]\npaths = ["toml-path"]\n',
        extra={"KIYORA_MODEL_PATHS": f"env-one{__import__('os').pathsep}env-two"},
    )
    assert env_values["model_paths"] == [
        str((Path.cwd() / "env-one").resolve()),
        str((Path.cwd() / "env-two").resolve()),
    ]


def _pinned_folder_table(
    base_dir: Path,
    models_dir: Path,
    extra_roots: tuple[Path, ...] = (),
) -> dict[str, tuple[str, ...]]:
    """Mirror ComfyUI d01a947 folder_names_and_paths with optional extra paths."""

    def entry(root: Path, name: str) -> str:
        return str(root / name)

    table: dict[str, tuple[str, ...]] = {
        "checkpoints": (entry(models_dir, "checkpoints"),),
        "configs": (entry(models_dir, "configs"),),
        "loras": (entry(models_dir, "loras"),),
        "vae": (entry(models_dir, "vae"),),
        "text_encoders": (
            entry(models_dir, "text_encoders"),
            entry(models_dir, "clip"),
        ),
        "diffusion_models": (
            entry(models_dir, "unet"),
            entry(models_dir, "diffusion_models"),
        ),
        "clip_vision": (entry(models_dir, "clip_vision"),),
        "style_models": (entry(models_dir, "style_models"),),
        "embeddings": (entry(models_dir, "embeddings"),),
        "diffusers": (entry(models_dir, "diffusers"),),
        "vae_approx": (entry(models_dir, "vae_approx"),),
        "controlnet": (
            entry(models_dir, "controlnet"),
            entry(models_dir, "t2i_adapter"),
        ),
        "gligen": (entry(models_dir, "gligen"),),
        "upscale_models": (entry(models_dir, "upscale_models"),),
        "latent_upscale_models": (entry(models_dir, "latent_upscale_models"),),
        "custom_nodes": (entry(base_dir, "custom_nodes"),),
        "datasets": (entry(base_dir, "datasets"),),
        "hypernetworks": (entry(models_dir, "hypernetworks"),),
        "photomaker": (entry(models_dir, "photomaker"),),
        "classifiers": (entry(models_dir, "classifiers"),),
        "model_patches": (entry(models_dir, "model_patches"),),
        "audio_encoders": (entry(models_dir, "audio_encoders"),),
        "background_removal": (entry(models_dir, "background_removal"),),
        "frame_interpolation": (entry(models_dir, "frame_interpolation"),),
        "geometry_estimation": (entry(models_dir, "geometry_estimation"),),
        "optical_flow": (entry(models_dir, "optical_flow"),),
        "detection": (entry(models_dir, "detection"),),
    }
    for root in extra_roots:
        for category in tuple(table):
            if category in {"custom_nodes", "datasets"}:
                continue
            if category == "diffusion_models":
                additions = (
                    entry(root, "diffusion_models"),
                    entry(root, "unet"),
                )
            elif category == "text_encoders":
                additions = (
                    entry(root, "clip"),
                    entry(root, "text_encoders"),
                )
            elif category == "controlnet":
                additions = (
                    entry(root, "controlnet"),
                    entry(root, "t2i_adapter"),
                )
            else:
                additions = (entry(root, category),)
            table[category] = (*table[category], *additions)
    return table


def test_external_pinned_folder_table_resolves_primary_and_source_files(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    comfy = tmp_path / "ComfyUI"
    models_dir = comfy / "models"
    primary_files = {
        "checkpoints": "primary-ckpt.safetensors",
        "diffusion_models": "primary-diff.safetensors",
        "text_encoders": "primary-text.safetensors",
    }
    for category, name in primary_files.items():
        folder = models_dir / category
        folder.mkdir(parents=True)
        (folder / name).write_bytes(b"primary")
    source = tmp_path / "shared-models"
    source_files = {
        "loras": "style.safetensors",
        "diffusion_models": "shared-diff.safetensors",
        "text_encoders": "shared-text.safetensors",
    }
    for category, name in source_files.items():
        folder = source / category
        folder.mkdir(parents=True)
        (folder / name).write_bytes(b"source")
    monkeypatch.setattr(config, "MODELS_DIR", models_dir)
    monkeypatch.setattr(config, "MODEL_PATHS", ())
    source_obj = model_sources.add_source(source)
    # An unrelated extra source must not make working primary files unavailable.
    other = tmp_path / "unrelated"
    (other / "loras").mkdir(parents=True)
    model_sources.add_source(other)

    # Existing empty unapproved earlier folders are skipped, not treated as blockers.
    (models_dir / "unet").mkdir()
    (models_dir / "clip").mkdir()
    evidence = _evidence(
        _pinned_folder_table(comfy, models_dir, extra_roots=(source,))
    )
    requirements = [
        f"checkpoints/{primary_files['checkpoints']}",
        f"diffusion_models/{primary_files['diffusion_models']}",
        f"text_encoders/{primary_files['text_encoders']}",
        f"diffusion_models/{source_files['diffusion_models']}",
        f"text_encoders/{source_files['text_encoders']}",
    ]
    resolved = model_sources.resolve_requirements(requirements, evidence=evidence)
    assert all(item.resolved for item in resolved.values())
    assert resolved[requirements[0]].source_origin == "configured"
    assert resolved[requirements[1]].source_origin == "configured"
    assert resolved[requirements[2]].source_origin == "configured"
    assert resolved[requirements[3]].source_id == source_obj.id
    assert resolved[requirements[4]].source_id == source_obj.id

    # Inventory badges apply the same ordering rule: missing unapproved entries
    # do not block, while a real unapproved duplicate does.
    item = {
        "folder": "diffusion_models",
        "relative_path": f"diffusion_models/{source_files['diffusion_models']}",
        "_folder_path": str(source / "diffusion_models"),
        "broken_symlink": False,
    }
    model_inventory._annotate_file_visibility(
        [item],
        models_root=models_dir,
        extra_sources=[
            {
                "id": source_obj.id,
                "path": str(source),
                "categories": source_obj.category_map(),
            }
        ],
        evidence=evidence,
    )
    assert item["visibility"] == "effective"
    assert item["effective"] is True

    # A real earlier unapproved file shadows/blocks resolution and badge state.
    (models_dir / "unet" / primary_files["diffusion_models"]).write_bytes(b"shadow")
    shadowed = model_sources.resolve_requirements(
        [f"diffusion_models/{primary_files['diffusion_models']}"],
        evidence=evidence,
    )[f"diffusion_models/{primary_files['diffusion_models']}"]
    assert shadowed.resolved is False
    assert shadowed.reason == "unresolved_shadow_risk"
    primary_item = {
        "folder": "diffusion_models",
        "relative_path": f"diffusion_models/{primary_files['diffusion_models']}",
        "_folder_path": str(models_dir / "diffusion_models"),
        "broken_symlink": False,
    }
    model_inventory._annotate_file_visibility(
        [primary_item],
        models_root=models_dir,
        extra_sources=[],
        evidence=evidence,
    )
    assert primary_item["visibility"] == "unresolved_shadow_risk"
    assert primary_item["effective"] is False

    # Slow/uncheckable earlier folders fail closed.
    slow = model_sources.resolve_requirements(
        ["checkpoints/whatever.safetensors"],
        evidence=_evidence(
            {
                "checkpoints": (
                    "/mnt/c/ComfyUI/models/checkpoints",
                    str(models_dir / "checkpoints"),
                )
            }
        ),
    )["checkpoints/whatever.safetensors"]
    assert slow.resolved is False
    assert slow.reason == "unresolved_shadow_risk"


def test_managed_pinned_folder_table_resolves_primary_and_source_files(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    data_dir = tmp_path / "data"
    base_models = data_dir / "models"
    base_models.mkdir(parents=True)
    (base_models / "checkpoints").mkdir()
    primary = tmp_path / "ai-models"
    primary_files = {
        "checkpoints": "primary-ckpt.safetensors",
        "diffusion_models": "primary-diff.safetensors",
        "text_encoders": "primary-text.safetensors",
    }
    for category, name in primary_files.items():
        folder = primary / category
        folder.mkdir(parents=True)
        (folder / name).write_bytes(b"primary")
    source = tmp_path / "shared-models"
    source_files = {
        "diffusion_models": "shared-diff.safetensors",
        "text_encoders": "shared-text.safetensors",
    }
    for category, name in source_files.items():
        folder = source / category
        folder.mkdir(parents=True)
        (folder / name).write_bytes(b"source")
    monkeypatch.setattr(config, "MODELS_DIR", primary)
    monkeypatch.setattr(config, "MODEL_PATHS", ())
    source_obj = model_sources.add_source(source)
    evidence = _evidence(
        _pinned_folder_table(data_dir, base_models, extra_roots=(primary, source))
    )
    requirements = [
        f"checkpoints/{primary_files['checkpoints']}",
        f"diffusion_models/{primary_files['diffusion_models']}",
        f"text_encoders/{primary_files['text_encoders']}",
        f"diffusion_models/{source_files['diffusion_models']}",
        f"text_encoders/{source_files['text_encoders']}",
    ]
    resolved = model_sources.resolve_requirements(requirements, evidence=evidence)
    assert all(item.resolved for item in resolved.values())
    assert resolved[requirements[0]].source_origin == "configured"
    assert resolved[requirements[1]].source_origin == "configured"
    assert resolved[requirements[2]].source_origin == "configured"
    assert resolved[requirements[3]].source_id == source_obj.id
    assert resolved[requirements[4]].source_id == source_obj.id

    item = {
        "folder": "diffusion_models",
        "relative_path": f"diffusion_models/{primary_files['diffusion_models']}",
        "_folder_path": str(primary / "diffusion_models"),
        "broken_symlink": False,
    }
    model_inventory._annotate_file_visibility(
        [item],
        models_root=primary,
        extra_sources=[
            {
                "id": source_obj.id,
                "path": str(source),
                "categories": source_obj.category_map(),
            }
        ],
        evidence=evidence,
    )
    assert item["visibility"] == "effective"
    assert item["effective"] is True

    (base_models / "checkpoints" / primary_files["checkpoints"]).write_bytes(b"shadow")
    shadowed = model_sources.resolve_requirements(
        [f"checkpoints/{primary_files['checkpoints']}"],
        evidence=evidence,
    )[f"checkpoints/{primary_files['checkpoints']}"]
    assert shadowed.resolved is False
    assert shadowed.reason == "unresolved_shadow_risk"


def test_detect_stock_pinned_tree_ignores_missing_and_non_model_categories(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    comfy = tmp_path / "ComfyUI"
    models_dir = comfy / "models"
    checkpoints = models_dir / "checkpoints"
    checkpoints.mkdir(parents=True)
    (checkpoints / "stock.safetensors").write_bytes(b"x")
    (comfy / "custom_nodes").mkdir()
    (comfy / "datasets").mkdir()
    monkeypatch.setattr(model_sources, "FIXED_DETECT_PATHS", ())
    result = model_sources.detect_candidates(
        _evidence(_pinned_folder_table(comfy, models_dir))
    )
    available = [
        item for item in result["candidates"] if item["status"] == "available"
    ]
    assert [item["path"] for item in available] == [str(models_dir)]
    assert set(available[0]["categories"]) == {"checkpoints"}
    assert not any(
        item["path"] == str(comfy / "custom_nodes")
        or item["path"] == str(comfy / "datasets")
        for item in result["candidates"]
    )
    assert not any("classifiers" in (item.get("message") or "") for item in result["candidates"])
    assert result["reason"] is None


def test_full_inventory_omits_internal_dirs_and_keeps_base_warnings_and_folders(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main

    root = tmp_path / "models"
    checkpoints = root / "checkpoints"
    checkpoints.mkdir(parents=True)
    (checkpoints / "model.safetensors").write_bytes(b"x")
    for relative in (
        ".kiyora-downloads/op/model.safetensors.part",
        ".kiyora-trash/op/model.part.json",
        "checkpoints/.kiyora-trash/nested.part",
    ):
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x")
    reported = tmp_path / "unverified-loras"
    monkeypatch.setattr(config, "MODELS_DIR", root)
    monkeypatch.setattr(config, "MODEL_PATHS", ())
    monkeypatch.setattr(main, "_inventory_profiles", lambda: [])

    async def managed():
        return True

    async def detect(*, managed_process_owned=False):
        detection = _detection()
        detection.reachable = True
        detection.model_folders = {"loras": (str(reported),)}
        detection.descriptor = lambda _manager: SimpleNamespace(
            models_root=root,
            authorized_roots=(),
        )
        return detection

    monkeypatch.setattr(main.model_setup, "_managed_process_owned", managed)
    monkeypatch.setattr(main.model_setup.runtime_manager, "detect", detect)
    model_inventory.invalidate_inventory_scans()
    with TestClient(main.app) as client:
        full = _full_inventory(client)
        missing_root = tmp_path / "missing-root"
        monkeypatch.setattr(config, "MODELS_DIR", missing_root)
        model_inventory.invalidate_inventory_scans()
        missing = _full_inventory(client)

    assert full["pagination"]["complete"] is True
    assert [item["relative_path"] for item in full["files"]] == [
        "checkpoints/model.safetensors"
    ]
    assert any(
        warning["code"] == "reported_folder_unverified"
        and warning["path"] == str(reported)
        for warning in full["warnings"]
    )
    reported_folder = next(
        folder for folder in full["folders"] if folder["path"] == str(reported)
    )
    assert reported_folder["authority"] == "unknown"
    primary_folder = next(
        folder for folder in full["folders"] if folder["path"] == str(checkpoints)
    )
    assert primary_folder["writable"] is True

    assert any(
        warning["code"] == "models_root_missing" and warning["path"] == str(missing_root)
        for warning in missing["warnings"]
    )
    assert any(folder["path"] == str(reported) for folder in missing["folders"])


def test_completed_scans_retain_only_a_fixed_number(tmp_path):
    model_inventory.invalidate_inventory_scans()
    scan_ids: list[str] = []
    for _ in range(6):
        scan = model_inventory.start_inventory_scan(
            models_root=tmp_path,
            extra_sources=[],
            profiles=[],
        )
        scan_ids.append(scan["scan_id"])
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            current = model_inventory.get_inventory_scan(scan["scan_id"])
            assert current is not None
            if current["state"] != "running":
                break
            time.sleep(0.01)
        else:  # pragma: no cover - assertion guard
            raise AssertionError("scan did not finish")
    assert len(model_inventory._SCANS) <= model_inventory.MAX_RETAINED_SCANS
    assert model_inventory.latest_inventory_scan().id == scan_ids[-1]
    assert model_inventory.get_inventory_scan(scan_ids[-1])["state"] == "complete"
    assert model_inventory.get_inventory_scan(scan_ids[0]) is None
    model_inventory.invalidate_inventory_scans()
    assert model_inventory._SCANS == {}
    assert model_inventory.latest_inventory_scan() is None


def test_chat_catalog_and_models_snapshot_match_profile_availability_with_extra_source(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import json

    import app.main as main

    primary = tmp_path / "primary"
    primary.mkdir()
    external = tmp_path / "external-models"
    (external / "checkpoints").mkdir(parents=True)
    (external / "checkpoints" / "juggernautXL_ragnarok.safetensors").write_bytes(
        b"model"
    )
    chat_dir = tmp_path / "chat"
    chat_dir.mkdir()
    monkeypatch.setattr(config, "MODELS_DIR", primary)
    monkeypatch.setattr(config, "MODEL_PATHS", ())
    monkeypatch.setattr(config, "CHAT_DIR", chat_dir)
    model_sources.add_source(external)
    evidence = _evidence({"checkpoints": (str(external / "checkpoints"),)})

    async def fetch_evidence(_backend, *, timeout=2.0):
        return evidence

    monkeypatch.setattr(model_sources, "fetch_renderer_evidence", fetch_evidence)
    model_sources.invalidate_evidence_cache()
    with TestClient(main.app) as client:
        response = client.get("/api/profiles")
        assert response.status_code == 200
        profile = next(
            item for item in response.json()["profiles"] if item["id"] == "sdxl_photo"
        )
        assert profile["available"] is True
        assert profile["missing_models"] == []
        main._write_chat_catalog()
        catalog = json.loads((chat_dir / "catalog.json").read_text(encoding="utf-8"))
        catalog_profile = next(
            item for item in catalog["profiles"] if item["id"] == "sdxl_photo"
        )
        assert catalog_profile["available"] is True
        assert catalog_profile["missing_models"] == []
        assert not any(
            item["profile_id"] == "sdxl_photo"
            for item in catalog["models"]["missing"]
        )
        snapshot = main._chat_models_block(model_inventory.CHAT_CATALOG_MAX_FILES)
        assert not any(
            item["profile_id"] == "sdxl_photo"
            for item in snapshot["missing"]
        )
        assert any(
            item["relative_path"]
            == "checkpoints/juggernautXL_ragnarok.safetensors"
            for item in snapshot["inventory"]["files"]
        )


def test_read_only_source_check_failure_blocks_write_resolution(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    root = tmp_path / "adopted"
    (root / "checkpoints").mkdir(parents=True)
    descriptor = RuntimeDescriptor(
        kind="adopted",
        url="http://127.0.0.1:8188",
        filesystem_authority="verified_local",
        authorized_roots=(root,),
    )

    def fail_source_check(_path):
        raise RuntimeError("source registry unavailable")

    monkeypatch.setattr(
        model_sources,
        "path_overlaps_read_only_source",
        fail_source_check,
    )
    result = resolve_model_folder(
        descriptor,
        "checkpoints",
        reported_folders={"checkpoints": (str(root / "checkpoints"),)},
    )
    assert result.installable is False
    assert result.reason_code == "read_only_source"


def test_full_inventory_does_not_restart_a_cancelled_scan(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import threading

    import app.main as main

    root = tmp_path / "models"
    monkeypatch.setattr(config, "MODELS_DIR", root)
    monkeypatch.setattr(main, "_inventory_profiles", lambda: [])
    started = threading.Event()
    calls = {"count": 0}

    def fake_entries(_root, _extra_sources):
        return (
            [
                {
                    "name": "checkpoints",
                    "path": root / "checkpoints",
                    "root": root,
                    "strict": False,
                    "source": "configured",
                    "record_source": "configured",
                    "read_only": False,
                }
            ],
            [],
        )

    def slow_scan(entry, *, referenced_by, warnings, cancel_event, progress=None):
        calls["count"] += 1
        started.set()
        cancel_event.wait(2.0)
        return (
            [],
            {
                "name": entry["name"],
                "path": str(entry["path"]),
                "sources": ["configured"],
                "authority": "verified_local",
                "exists": False,
                "writable": False,
                "file_count": 0,
                "truncated": False,
            },
            cancel_event.is_set(),
            0,
        )

    async def managed():
        return True

    async def detect(*, managed_process_owned=False):
        raise RuntimeError("comfy offline")

    monkeypatch.setattr(model_inventory, "_full_scan_entries", fake_entries)
    monkeypatch.setattr(model_inventory, "_scan_full_entry", slow_scan)
    monkeypatch.setattr(main.model_setup, "_managed_process_owned", managed)
    monkeypatch.setattr(main.model_setup.runtime_manager, "detect", detect)
    model_inventory.invalidate_inventory_scans()

    with TestClient(main.app) as client:
        first = client.get("/api/models/inventory?full=1")
        assert first.status_code == 200
        scan_id = first.json()["scan"]["scan_id"]
        assert started.wait(1.0)
        cancelled = client.post(f"/api/models/scans/{scan_id}/cancel")
        assert cancelled.status_code == 200
        assert cancelled.json()["state"] == "cancelled"

        polled = client.get("/api/models/inventory?full=1")
        assert polled.status_code == 200
        assert polled.json()["scan"]["scan_id"] == scan_id
        assert polled.json()["scan"]["state"] == "cancelled"
        assert calls["count"] == 1

        rescanned = client.get("/api/models/inventory?full=1&rescan=1")
        assert rescanned.status_code == 200
        second_id = rescanned.json()["scan"]["scan_id"]
        assert second_id != scan_id
        assert calls["count"] == 2
        client.post(f"/api/models/scans/{second_id}/cancel")
