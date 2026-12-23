from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import model_inventory


def _profile(profile_id: str, requires: list[str]):
    return SimpleNamespace(
        id=profile_id,
        name=profile_id,
        kind="image",
        requires_models=list(requires),
        enabled=True,
    )


def _detection(*, reachable: bool = True, model_folders=None, authority="unknown"):
    return SimpleNamespace(
        reachable=reachable,
        model_folders=model_folders or {},
        filesystem_authority=authority,
    )


def test_inventory_route_reports_configured_and_reported_folders(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main

    root = tmp_path / "models"
    checkpoints = root / "checkpoints"
    checkpoints.mkdir(parents=True)
    (checkpoints / "sdxl_fast.safetensors").write_bytes(b"fast")
    external = tmp_path / "external" / "loras"
    external.mkdir(parents=True)
    (external / "style.safetensors").write_bytes(b"style")
    monkeypatch.setattr(main.config, "MODELS_DIR", root)
    monkeypatch.setattr(
        main,
        "_inventory_profiles",
        lambda: [_profile("sdxl_fast", ["checkpoints/sdxl_fast.safetensors"])],
    )
    monkeypatch.setattr(
        main,
        "_recent_model_operations",
        lambda: [
            {
                "operation_id": "op-1",
                "kind": "model",
                "variant_id": "starter-image",
                "state": "failed",
                "action": "install",
                "error_code": "DESTINATION_CONFLICT",
                "error_message": "conflict",
            }
        ],
    )

    async def managed():
        return True

    async def detect(*, managed_process_owned=False):
        return _detection(
            model_folders={"loras": (str(external),)},
            authority="unknown",
        )

    monkeypatch.setattr(main.model_setup, "_managed_process_owned", managed)
    monkeypatch.setattr(main.model_setup.runtime_manager, "detect", detect)

    with TestClient(main.app) as client:
        response = client.get("/api/models/inventory")
    assert response.status_code == 200
    body = response.json()
    assert body["schema_version"] == 1
    assert body["models_root"]["path"] == str(root)
    assert body["models_root"]["exists"] is True
    assert body["profiles"][0]["available"] is True
    assert body["files"][0]["relative_path"] == "checkpoints/sdxl_fast.safetensors"
    assert body["operations"][0]["operation_id"] == "op-1"
    reported = next(folder for folder in body["folders"] if folder["path"] == str(external))
    assert reported["sources"] == ["reported"]
    assert reported["authority"] == "unknown"
    assert reported["exists"] is None
    assert reported["writable"] is None
    assert reported["file_count"] is None
    assert not any(item["source"] == "reported" for item in body["files"])
    assert any(
        warning["code"] == "reported_folder_unverified" and warning["path"] == str(external)
        for warning in body["warnings"]
    )
    assert body["limits"]["max_files"] == 2000
    assert body["limits"]["max_entries"] == 10000


def test_inventory_route_scans_reported_folders_only_inside_authorized_roots(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main

    root = tmp_path / "models"
    root.mkdir()
    authorized_root = tmp_path / "adopted"
    external = authorized_root / "loras"
    external.mkdir(parents=True)
    (external / "style.safetensors").write_bytes(b"style")
    monkeypatch.setattr(main.config, "MODELS_DIR", root)
    monkeypatch.setattr(main, "_inventory_profiles", lambda: [])

    async def managed():
        return False

    async def detect(*, managed_process_owned=False):
        detection = _detection(
            model_folders={"loras": (str(external),)},
            authority="verified_local",
        )
        detection.descriptor = lambda _manager: SimpleNamespace(
            models_root=None,
            authorized_roots=(authorized_root,),
        )
        return detection

    monkeypatch.setattr(main.model_setup, "_managed_process_owned", managed)
    monkeypatch.setattr(main.model_setup.runtime_manager, "detect", detect)

    with TestClient(main.app) as client:
        response = client.get("/api/models/inventory")
    assert response.status_code == 200
    body = response.json()
    reported = next(folder for folder in body["folders"] if folder["path"] == str(external))
    assert reported["authority"] == "verified_local"
    assert reported["exists"] is True
    assert reported["file_count"] == 1
    assert any(
        item["relative_path"] == "loras/style.safetensors"
        and item["source"] == "reported"
        for item in body["files"]
    )


def test_inventory_route_trusts_the_managed_base_directory_models_tree(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main

    root = tmp_path / "models"
    root.mkdir()
    data = tmp_path / "data"
    reported = data / "models" / "vae"
    reported.mkdir(parents=True)
    # Folders the pinned ComfyUI registers outside the models tree.
    outputs = {
        name: str(data / "output" / name)
        for name in ("checkpoints", "clip", "diffusion_models", "loras", "vae")
    }
    outside = data / "elsewhere"
    monkeypatch.setattr(main.config, "MODELS_DIR", root)
    monkeypatch.setattr(main, "_inventory_profiles", lambda: [])
    monkeypatch.setattr(main.model_setup.runtime_manager, "data_dir", tmp_path / "data")

    async def managed():
        return True

    async def detect(*, managed_process_owned=False):
        detection = _detection(
            model_folders={
                **{name: (path,) for name, path in outputs.items()},
                "vae": (str(reported), outputs["vae"]),
                "datasets": (str(data / "datasets"),),
                "other": (str(outside),),
            },
            authority="verified_local",
        )
        detection.descriptor = lambda _manager: SimpleNamespace(
            kind="managed",
            filesystem_authority="verified_local",
            models_root=root,
            authorized_roots=(),
        )
        return detection

    monkeypatch.setattr(main.model_setup, "_managed_process_owned", managed)
    monkeypatch.setattr(main.model_setup.runtime_manager, "detect", detect)

    with TestClient(main.app) as client:
        body = client.get("/api/models/inventory").json()
    folder = next(item for item in body["folders"] if item["path"] == str(reported))
    assert folder["authority"] == "verified_local"
    assert [(item["code"], item["path"]) for item in body["warnings"]] == [
        ("reported_folder_unverified", str(outside))
    ]


def test_inventory_route_degrades_when_comfyui_detection_fails(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main

    root = tmp_path / "models"
    root.mkdir()
    monkeypatch.setattr(main.config, "MODELS_DIR", root)
    monkeypatch.setattr(main, "_inventory_profiles", lambda: [])

    async def managed():
        return True

    async def detect(*, managed_process_owned=False):
        raise RuntimeError("comfy unreachable")

    monkeypatch.setattr(main.model_setup, "_managed_process_owned", managed)
    monkeypatch.setattr(main.model_setup.runtime_manager, "detect", detect)

    with TestClient(main.app) as client:
        response = client.get("/api/models/inventory")
    assert response.status_code == 200
    body = response.json()
    assert body["models_root"]["path"] == str(root)
    assert body["models_root"]["exists"] is True
    assert not any(folder["sources"] == ["reported"] for folder in body["folders"])


def test_open_models_folder_validates_and_opens_root_or_known_folder(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main

    root = tmp_path / "models"
    checkpoints = root / "checkpoints"
    checkpoints.mkdir(parents=True)
    monkeypatch.setattr(main.config, "MODELS_DIR", root)
    opened: list[Path] = []
    monkeypatch.setattr(main, "_spawn_folder", lambda path: opened.append(path))

    with TestClient(main.app) as client:
        root_response = client.post("/api/models/open", json={})
        folder_response = client.post(
            "/api/models/open",
            json={"folder": "checkpoints"},
        )
        missing_folder_response = client.post(
            "/api/models/open",
            json={"folder": "vae"},
        )
        invalid = [
            client.post("/api/models/open", json={"folder": "../etc"}),
            client.post("/api/models/open", json={"folder": "/tmp"}),
            client.post("/api/models/open", json={"folder": "unknown"}),
            client.post("/api/models/open", json={"folder": ""}),
        ]
        non_object = client.post("/api/models/open", json=["checkpoints"])

    assert root_response.status_code == 200
    assert root_response.json() == {
        "opened": True,
        "path": str(root),
        "requested_path": None,
    }
    assert folder_response.json() == {
        "opened": True,
        "path": str(checkpoints),
        "requested_path": str(checkpoints),
    }
    assert missing_folder_response.json() == {
        "opened": True,
        "path": str(root),
        "requested_path": str(root / "vae"),
    }
    assert opened == [root, checkpoints, root]
    for response in invalid:
        assert response.status_code == 400
        assert response.json()["detail"]["code"] == "INVALID_FOLDER"
    assert non_object.status_code == 422


def test_open_models_folder_never_creates_missing_root_and_handles_no_opener(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main

    missing = tmp_path / "missing-models"
    monkeypatch.setattr(main.config, "MODELS_DIR", missing)
    with TestClient(main.app) as client:
        response = client.post("/api/models/open", json={})
    assert response.status_code == 409
    assert response.json()["code"] == "MODELS_ROOT_MISSING"
    assert response.json()["path"] == str(missing)
    assert not missing.exists()

    root = tmp_path / "models"
    root.mkdir()
    monkeypatch.setattr(main.config, "MODELS_DIR", root)
    monkeypatch.setattr(main, "_folder_opener", lambda path: None)
    with TestClient(main.app) as client:
        response = client.post("/api/models/open", json={})
    assert response.status_code == 501


def test_chat_catalog_and_ui_state_include_bounded_models_blocks(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main

    root = tmp_path / "models"
    checkpoints = root / "checkpoints"
    checkpoints.mkdir(parents=True)
    for index in range(4):
        (checkpoints / f"model_{index}.safetensors").write_bytes(b"x")
    chat_dir = tmp_path / "chat"
    chat_dir.mkdir()
    monkeypatch.setattr(main.config, "MODELS_DIR", root)
    monkeypatch.setattr(main.config, "CHAT_DIR", chat_dir)
    monkeypatch.setattr(
        main,
        "_inventory_profiles",
        lambda: [_profile("sdxl_fast", ["checkpoints/sdxl_fast.safetensors"])],
    )
    monkeypatch.setattr(
        model_inventory,
        "CHAT_CATALOG_MAX_FILES",
        2,
    )
    monkeypatch.setattr(model_inventory, "CHAT_UI_MAX_FILES", 1)

    async def detect(*, managed_process_owned=False):
        raise RuntimeError("comfy unreachable")

    monkeypatch.setattr(main.model_setup.runtime_manager, "detect", detect)
    main._write_chat_catalog()
    catalog = json.loads((chat_dir / "catalog.json").read_text())
    assert catalog["models"]["models_root"]["path"] == str(root)
    assert len(catalog["models"]["inventory"]["files"]) == 2
    assert catalog["models"]["inventory"]["truncated"] is True
    assert catalog["models"]["missing"] == [
        {
            "profile_id": "sdxl_fast",
            "paths": ["checkpoints/sdxl_fast.safetensors"],
        }
    ]

    async def all_status():
        return {
            "services": {
                "comfy": {"id": "comfy", "state": "stopped", "ok": False},
                "llm": {"id": "llm", "state": "stopped", "ok": False},
            },
            "on": False,
            "ready": False,
            "summary": "stopped",
        }

    async def diagnostics(_stack_state):
        return {}

    monkeypatch.setattr(main.stack_manager, "all_status", all_status)
    monkeypatch.setattr(main, "_diagnostics", diagnostics)
    state = asyncio.run(main._live_ui_state({}, False))
    assert state["models"]["models_root"]["path"] == str(root)
    assert len(state["models"]["inventory"]["files"]) == 1
    assert state["models"]["inventory"]["truncated"] is True


def test_profile_reload_still_works_when_inventory_fails(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main

    chat_dir = tmp_path / "chat"
    chat_dir.mkdir()
    monkeypatch.setattr(main.config, "CHAT_DIR", chat_dir)

    def broken_inventory(**_kwargs):
        raise RuntimeError("inventory broke")

    monkeypatch.setattr(model_inventory, "build_inventory", broken_inventory)
    with TestClient(main.app) as client:
        response = client.post("/api/profiles/reload")
    assert response.status_code == 200
    assert response.json()["profiles"]
    catalog = json.loads((chat_dir / "catalog.json").read_text())
    assert catalog["models"]["inventory"]["files"] == []


def test_chat_catalog_writes_can_overlap_safely(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import os
    import threading

    import app.main as main

    root = tmp_path / "models"
    root.mkdir()
    chat_dir = tmp_path / "chat"
    chat_dir.mkdir()
    monkeypatch.setattr(main.config, "MODELS_DIR", root)
    monkeypatch.setattr(main.config, "CHAT_DIR", chat_dir)
    monkeypatch.setattr(main, "_inventory_profiles", lambda: [])

    barrier = threading.Barrier(2)
    real_replace = os.replace

    def synced_replace(source, target):
        if Path(target).name == "catalog.json":
            barrier.wait(timeout=5)
        return real_replace(source, target)

    monkeypatch.setattr(os, "replace", synced_replace)
    errors: list[BaseException] = []

    def write_catalog():
        try:
            main._write_chat_catalog()
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    threads = [threading.Thread(target=write_catalog) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert errors == []
    assert all(not thread.is_alive() for thread in threads)
    catalog = json.loads((chat_dir / "catalog.json").read_text())
    assert catalog["models"]["models_root"]["path"] == str(root)
    assert [path.name for path in chat_dir.iterdir()] == ["catalog.json"]
