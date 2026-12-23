from __future__ import annotations

import errno
from pathlib import Path
from types import SimpleNamespace

from app import model_inventory


def _profile(
    profile_id: str,
    requires: list[str] | None = None,
    *,
    name: str | None = None,
    kind: str = "image",
    enabled: bool = True,
):
    return SimpleNamespace(
        id=profile_id,
        name=name or profile_id,
        kind=kind,
        requires_models=list(requires or []),
        enabled=enabled,
    )


def _snapshot_tree(root: Path) -> list[tuple[str, int]]:
    if not root.exists():
        return []
    return sorted(
        (str(path.relative_to(root)), path.stat().st_mtime_ns) for path in root.rglob("*")
    )


def test_inventory_reports_configured_root_files_and_references_without_writing(tmp_path):
    root = tmp_path / "models"
    checkpoints = root / "checkpoints"
    checkpoints.mkdir(parents=True)
    (checkpoints / "sdxl_fast.safetensors").write_bytes(b"fast")
    (checkpoints / "foo.safetensors").write_bytes(b"orphan")
    (root / "diffusion_models").mkdir()
    (root / "diffusion_models" / "other.safetensors").write_bytes(b"other")
    (root / "custom_folder").mkdir()
    (root / "custom_folder" / "extra.safetensors").write_bytes(b"extra")

    before = _snapshot_tree(root)
    profiles = [
        _profile("sdxl_fast", ["checkpoints/sdxl_fast.safetensors"]),
        _profile(
            "sdxl_photo",
            ["checkpoints/juggernaut.safetensors"],
            name="SDXL (Juggernaut)",
        ),
    ]
    inventory = model_inventory.build_inventory(
        profiles=profiles,
        models_root=root,
        generated_at="2026-12-21T12:00:00Z",
    )

    assert _snapshot_tree(root) == before
    assert inventory["schema_version"] == 1
    assert inventory["generated_at"] == "2026-12-21T12:00:00Z"
    assert inventory["models_root"] == {
        "path": str(root),
        "exists": True,
        "writable": True,
        "source": "configured",
    }
    folders = {item["name"]: item for item in inventory["folders"]}
    for name in model_inventory.KNOWN_FOLDERS:
        assert name in folders
    assert folders["checkpoints"]["exists"] is True
    assert folders["checkpoints"]["file_count"] == 2
    assert folders["checkpoints"]["authority"] == "verified_local"
    assert folders["checkpoints"]["sources"] == ["configured"]
    assert folders["custom_folder"]["exists"] is True
    assert folders["custom_folder"]["file_count"] == 1
    assert folders["vae"]["exists"] is False

    profiles_by_id = {item["id"]: item for item in inventory["profiles"]}
    assert profiles_by_id["sdxl_fast"]["available"] is True
    assert profiles_by_id["sdxl_fast"]["missing_models"] == []
    assert profiles_by_id["sdxl_photo"]["available"] is False
    assert profiles_by_id["sdxl_photo"]["missing_models"] == ["checkpoints/juggernaut.safetensors"]

    files = {item["relative_path"]: item for item in inventory["files"]}
    fast = files["checkpoints/sdxl_fast.safetensors"]
    assert fast["referenced_by"] == ["sdxl_fast"]
    assert fast["orphan"] is False
    assert fast["partial"] is False
    assert fast["broken_symlink"] is False
    assert fast["size_bytes"] == 4
    assert isinstance(fast["mtime"], int)
    assert fast["source"] == "configured"
    assert files["checkpoints/foo.safetensors"]["orphan"] is True
    assert files["custom_folder/extra.safetensors"]["folder"] == "custom_folder"

    assert inventory["limits"] == {
        "max_files": 2000,
        "max_folders": 128,
        "max_entries": 10000,
        "truncated": False,
    }
    assert inventory["warnings"] == []
    assert inventory["operations"] == []


def test_inventory_missing_root_and_unwritable_root(tmp_path, monkeypatch):
    missing = tmp_path / "missing_models"
    inventory = model_inventory.build_inventory(
        profiles=[_profile("sdxl_fast", ["checkpoints/a.safetensors"])],
        models_root=missing,
    )
    assert not missing.exists()
    assert inventory["models_root"]["exists"] is False
    assert inventory["models_root"]["writable"] is False
    assert any(
        warning["code"] == "models_root_missing" and warning["path"] == str(missing)
        for warning in inventory["warnings"]
    )
    assert inventory["files"] == []
    assert all(folder["exists"] is False for folder in inventory["folders"])
    assert inventory["profiles"][0]["available"] is False

    root = tmp_path / "models"
    root.mkdir()
    monkeypatch.setattr(model_inventory.os, "access", lambda path, mode: False)
    inventory = model_inventory.build_inventory(
        profiles=[],
        models_root=root,
    )
    assert inventory["models_root"]["exists"] is True
    assert inventory["models_root"]["writable"] is False
    assert any(warning["code"] == "models_root_not_writable" for warning in inventory["warnings"])


def test_inventory_reported_external_folder_is_display_only_until_authorized(tmp_path):
    root = tmp_path / "models"
    root.mkdir()
    external_root = tmp_path / "external_models"
    external = external_root / "checkpoints"
    external.mkdir(parents=True)
    (external / "external.safetensors").write_bytes(b"external")

    inventory = model_inventory.build_inventory(
        profiles=[],
        models_root=root,
        reported_folders={"checkpoints": (str(external),)},
        reported_authority="unknown",
    )
    folder = next(item for item in inventory["folders"] if item["path"] == str(external))
    assert folder["name"] == "checkpoints"
    assert folder["sources"] == ["reported"]
    assert folder["authority"] == "unknown"
    assert folder["exists"] is None
    assert folder["writable"] is None
    assert folder["file_count"] is None
    assert not any(item["folder"] == "checkpoints" and item["source"] == "reported" for item in inventory["files"])
    assert any(
        warning["code"] == "reported_folder_unverified" and warning["path"] == str(external)
        for warning in inventory["warnings"]
    )

    # The renderer-wide authority flag alone does not authorize the path.
    flagged = model_inventory.build_inventory(
        profiles=[],
        models_root=root,
        reported_folders={"checkpoints": (str(external),)},
        reported_authority="verified_local",
    )
    flagged_folder = next(item for item in flagged["folders"] if item["path"] == str(external))
    assert flagged_folder["authority"] == "unknown"
    assert flagged_folder["exists"] is None

    verified = model_inventory.build_inventory(
        profiles=[],
        models_root=root,
        reported_folders={"checkpoints": (str(external),)},
        reported_authority="verified_local",
        authorized_roots=(external_root,),
    )
    verified_folder = next(item for item in verified["folders"] if item["path"] == str(external))
    assert verified_folder["authority"] == "verified_local"
    assert verified_folder["exists"] is True
    assert verified_folder["file_count"] == 1
    file = next(
        item
        for item in verified["files"]
        if item["relative_path"] == "checkpoints/external.safetensors"
    )
    assert file["source"] == "reported"
    assert file["path"] == str(external / "external.safetensors")
    assert not any(
        warning["code"] == "reported_folder_unverified" for warning in verified["warnings"]
    )

    # A reported symlink inside an authorized root that resolves outside is
    # still display-only.
    authorized_root = tmp_path / "authorized"
    authorized_root.mkdir()
    escaped = tmp_path / "escaped_target"
    escaped.mkdir()
    (escaped / "secret.safetensors").write_bytes(b"secret")
    link = authorized_root / "loras"
    link.symlink_to(escaped, target_is_directory=True)
    escaped_reported = model_inventory.build_inventory(
        profiles=[],
        models_root=root,
        reported_folders={"loras": (str(link),)},
        authorized_roots=(authorized_root,),
    )
    escaped_folder = next(
        item for item in escaped_reported["folders"] if item["path"] == str(link)
    )
    assert escaped_folder["authority"] == "unknown"
    assert escaped_folder["exists"] is None
    assert not any(
        item["relative_path"] == "loras/secret.safetensors"
        for item in escaped_reported["files"]
    )

    merged = model_inventory.build_inventory(
        profiles=[],
        models_root=root,
        reported_folders={"checkpoints": (str(root / "checkpoints"),)},
    )
    configured = next(
        item for item in merged["folders"] if item["path"] == str(root / "checkpoints")
    )
    assert configured["sources"] == ["configured", "reported"]
    assert configured["authority"] == "verified_local"


def test_inventory_handles_broken_symlinks_and_loops_without_failing(tmp_path):
    root = tmp_path / "models"
    checkpoints = root / "checkpoints"
    checkpoints.mkdir(parents=True)
    (checkpoints / "good.safetensors").write_bytes(b"good")
    (checkpoints / "broken.safetensors").symlink_to("missing-target")
    (checkpoints / "loop.safetensors").symlink_to("loop.safetensors")

    inventory = model_inventory.build_inventory(profiles=[], models_root=root)
    files = {item["relative_path"]: item for item in inventory["files"]}
    assert files["checkpoints/good.safetensors"]["broken_symlink"] is False
    assert files["checkpoints/broken.safetensors"]["broken_symlink"] is True
    assert files["checkpoints/loop.safetensors"]["broken_symlink"] is True
    warning_paths = {
        warning["path"] for warning in inventory["warnings"] if warning["code"] == "broken_symlink"
    }
    assert "checkpoints/broken.safetensors" in warning_paths
    assert "checkpoints/loop.safetensors" in warning_paths


def test_inventory_contains_permission_errors_per_entry(tmp_path, monkeypatch):
    root = tmp_path / "models"
    checkpoints = root / "checkpoints"
    loras = root / "loras"
    checkpoints.mkdir(parents=True)
    loras.mkdir()
    (checkpoints / "denied.safetensors").write_bytes(b"denied")
    (loras / "visible.safetensors").write_bytes(b"visible")

    real_scandir = model_inventory.os.scandir

    def guarded_scandir(path):
        if Path(path) == checkpoints:
            raise PermissionError("denied")
        return real_scandir(path)

    monkeypatch.setattr(model_inventory.os, "scandir", guarded_scandir)
    inventory = model_inventory.build_inventory(profiles=[], models_root=root)
    assert any(
        warning["code"] == "folder_unavailable" and warning["path"] == str(checkpoints)
        for warning in inventory["warnings"]
    )
    assert any(item["relative_path"] == "loras/visible.safetensors" for item in inventory["files"])

    monkeypatch.setattr(model_inventory.os, "scandir", real_scandir)
    real_lstat = model_inventory._safe_lstat

    def guarded_lstat(path):
        if Path(path).name == "denied.safetensors":
            return None
        return real_lstat(path)

    monkeypatch.setattr(model_inventory, "_safe_lstat", guarded_lstat)
    inventory = model_inventory.build_inventory(profiles=[], models_root=root)
    assert any(
        warning["code"] == "folder_unavailable"
        and warning["path"] == "checkpoints/denied.safetensors"
        for warning in inventory["warnings"]
    )
    assert any(item["relative_path"] == "loras/visible.safetensors" for item in inventory["files"])


def test_inventory_partial_and_slow_mount_warnings(tmp_path):
    root = tmp_path / "models"
    checkpoints = root / "checkpoints"
    checkpoints.mkdir(parents=True)
    (checkpoints / "foo.safetensors.part").write_bytes(b"partial")

    inventory = model_inventory.build_inventory(profiles=[], models_root=root)
    partial = next(
        item
        for item in inventory["files"]
        if item["relative_path"] == "checkpoints/foo.safetensors.part"
    )
    assert partial["partial"] is True
    assert partial["orphan"] is True
    assert any(
        warning["code"] == "partial_file" and warning["path"] == "checkpoints/foo.safetensors.part"
        for warning in inventory["warnings"]
    )

    slow_root = Path("/mnt/c/kiyora/models")
    slow = model_inventory.build_inventory(profiles=[], models_root=slow_root)
    assert any(
        warning["code"] == "slow_mount" and warning["path"] == str(slow_root)
        for warning in slow["warnings"]
    )


def test_inventory_near_misses_cover_wrong_folder_case_extension_and_similar_name(
    tmp_path,
):
    root = tmp_path / "models"
    checkpoints = root / "checkpoints"
    diffusion = root / "diffusion_models"
    checkpoints.mkdir(parents=True)
    diffusion.mkdir()
    (diffusion / "juggernaut.safetensors").write_bytes(b"wrong folder")
    (checkpoints / "casemodel.safetensors").write_bytes(b"case")
    (checkpoints / "ext.ckpt").write_bytes(b"extension")
    (checkpoints / "similar_model_v2.safetensors").write_bytes(b"similar")
    (checkpoints / "used.safetensors").write_bytes(b"used")

    profiles = [
        _profile("wrong_folder", ["checkpoints/juggernaut.safetensors"]),
        _profile("case", ["checkpoints/CaseModel.safetensors"]),
        _profile("extension", ["checkpoints/ext.safetensors"]),
        _profile("similar", ["checkpoints/similar_model.safetensors"]),
        _profile("referenced", ["checkpoints/used.safetensors"]),
    ]
    inventory = model_inventory.build_inventory(profiles=profiles, models_root=root)
    near = {(item["expected"], item["found"]): item for item in inventory["near_misses"]}
    wrong = near[
        (
            "checkpoints/juggernaut.safetensors",
            "diffusion_models/juggernaut.safetensors",
        )
    ]
    assert wrong["reason"] == "wrong_folder"
    assert "models/checkpoints/juggernaut.safetensors" in wrong["suggestion"]
    case = near[
        (
            "checkpoints/CaseModel.safetensors",
            "checkpoints/casemodel.safetensors",
        )
    ]
    assert case["reason"] == "case_mismatch"
    extension = near[("checkpoints/ext.safetensors", "checkpoints/ext.ckpt")]
    assert extension["reason"] == "extension_mismatch"
    similar = near[
        (
            "checkpoints/similar_model.safetensors",
            "checkpoints/similar_model_v2.safetensors",
        )
    ]
    assert similar["reason"] == "similar_name"
    assert all(item["found"] != "checkpoints/used.safetensors" for item in inventory["near_misses"])


def test_inventory_skips_kiyora_internals_and_code_folders(tmp_path):
    root = tmp_path / "models"
    for relative in (
        "checkpoints/model.safetensors",
        "checkpoints/.kiyora-downloads/op/model.safetensors.part",
        ".kiyora-trash/op/model.part.json",
    ):
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        (root / relative).write_bytes(b"x")

    inventory = model_inventory.build_inventory(
        profiles=[],
        models_root=root,
        reported_folders={"custom_nodes": [str(tmp_path / "custom_nodes")]},
    )

    assert [item["relative_path"] for item in inventory["files"]] == [
        "checkpoints/model.safetensors"
    ]
    assert not any(folder["name"].startswith(".") for folder in inventory["folders"])
    assert inventory["warnings"] == []


def test_inventory_bounds_files_folders_and_near_misses(tmp_path):
    root = tmp_path / "models"
    checkpoints = root / "checkpoints"
    checkpoints.mkdir(parents=True)
    for index in range(5):
        (checkpoints / f"model_{index}.safetensors").write_bytes(b"x")

    inventory = model_inventory.build_inventory(
        profiles=[],
        models_root=root,
        max_files=2,
        max_folders=2,
    )
    assert len(inventory["files"]) == 2
    assert len(inventory["folders"]) == 2
    assert inventory["limits"]["max_files"] == 2
    assert inventory["limits"]["max_folders"] == 2
    assert inventory["limits"]["truncated"] is True
    assert any(warning["code"] == "inventory_truncated" for warning in inventory["warnings"])
    assert any(folder["truncated"] for folder in inventory["folders"])

    expected = [f"checkpoints/missing_{index}.safetensors" for index in range(20)]
    files = [
        {
            "folder": f"folder_{index}",
            "name": f"missing_{index % 20}.safetensors",
            "relative_path": f"folder_{index}/missing_{index % 20}.safetensors",
            "orphan": True,
            "partial": False,
            "broken_symlink": False,
        }
        for index in range(60)
    ]
    near = model_inventory._near_misses(expected, files, limit=50)
    assert len(near) <= 50


def test_chat_models_snapshot_is_bounded_and_compact(tmp_path):
    root = tmp_path / "models"
    checkpoints = root / "checkpoints"
    checkpoints.mkdir(parents=True)
    for index in range(4):
        (checkpoints / f"m{index}.safetensors").write_bytes(b"x")
    inventory = model_inventory.build_inventory(
        profiles=[_profile("missing", ["checkpoints/nope.safetensors"])],
        models_root=root,
        operations=[
            {
                "operation_id": "op-1",
                "kind": "model",
                "variant_id": "starter-image",
                "state": "failed",
                "action": "install",
                "error_code": "DESTINATION_CONFLICT",
                "error_message": "conflict",
                "hidden": "secret",
            }
        ],
    )
    snapshot = model_inventory.chat_models_snapshot(
        inventory,
        max_files=2,
        max_warnings=1,
        max_near_misses=1,
    )
    assert snapshot["models_root"] == {
        "path": str(root),
        "exists": True,
        "writable": True,
    }
    assert snapshot["missing"] == [
        {
            "profile_id": "missing",
            "paths": ["checkpoints/nope.safetensors"],
        }
    ]
    assert len(snapshot["inventory"]["files"]) == 2
    assert set(snapshot["inventory"]["files"][0]) == {
        "relative_path",
        "size_bytes",
        "referenced_by",
        "orphan",
        "partial",
    }
    assert snapshot["inventory"]["truncated"] is True
    assert snapshot["operations"][0]["operation_id"] == "op-1"
    assert "hidden" not in snapshot["operations"][0]
    assert len(snapshot["folders"]) <= 32


def test_inventory_discovers_nested_model_paths_and_handles_directory_loops(tmp_path):
    root = tmp_path / "models"
    nested = root / "checkpoints" / "family" / "v1"
    nested.mkdir(parents=True)
    (nested / "model.safetensors").write_bytes(b"nested")
    loop = root / "checkpoints" / "loop"
    loop.symlink_to(root / "checkpoints", target_is_directory=True)

    profiles = [_profile("nested", ["checkpoints/family/v1/model.safetensors"])]
    inventory = model_inventory.build_inventory(profiles=profiles, models_root=root)
    files = {item["relative_path"]: item for item in inventory["files"]}
    nested_file = files["checkpoints/family/v1/model.safetensors"]
    assert nested_file["folder"] == "checkpoints"
    assert nested_file["name"] == "model.safetensors"
    assert nested_file["referenced_by"] == ["nested"]
    assert nested_file["orphan"] is False
    assert inventory["profiles"][0]["available"] is True
    assert any(
        warning["code"] == "symlink_loop" and warning["path"] == "checkpoints/loop"
        for warning in inventory["warnings"]
    )

    # Exact nested requirements are still included when traversal is depth-limited.
    shallow = model_inventory.build_inventory(
        profiles=profiles,
        models_root=root,
        max_depth=0,
    )
    shallow_files = {item["relative_path"]: item for item in shallow["files"]}
    assert "checkpoints/family/v1/model.safetensors" in shallow_files
    assert shallow_files["checkpoints/family/v1/model.safetensors"]["referenced_by"] == ["nested"]
    assert shallow["limits"]["truncated"] is True


def test_inventory_bounds_directory_enumeration_not_only_results(tmp_path, monkeypatch):
    root = tmp_path / "models"
    checkpoints = root / "checkpoints"
    checkpoints.mkdir(parents=True)
    for index in range(500):
        (checkpoints / f"model_{index}.safetensors").write_bytes(b"x")

    real_scandir = model_inventory.os.scandir
    visited: dict[str, int] = {}

    class CountingIterator:
        def __init__(self, path, iterator):
            self.path = path
            self.iterator = iterator

        def __enter__(self):
            self.iterator.__enter__()
            return self

        def __exit__(self, *args):
            return self.iterator.__exit__(*args)

        def __iter__(self):
            return self

        def __next__(self):
            entry = next(self.iterator)
            key = str(self.path)
            visited[key] = visited.get(key, 0) + 1
            return entry

    def counting_scandir(path):
        return CountingIterator(Path(path), real_scandir(path))

    monkeypatch.setattr(model_inventory.os, "scandir", counting_scandir)
    inventory = model_inventory.build_inventory(
        profiles=[],
        models_root=root,
        max_files=1,
    )
    assert len(inventory["files"]) == 1
    assert inventory["limits"]["truncated"] is True
    assert visited[str(checkpoints)] <= 2

    monkeypatch.setattr(model_inventory.os, "scandir", real_scandir)
    tight = model_inventory.build_inventory(
        profiles=[],
        models_root=root,
        max_files=2000,
        max_entries=3,
    )
    assert tight["limits"]["max_entries"] == 3
    assert tight["limits"]["truncated"] is True
    assert any(warning["code"] == "inventory_truncated" for warning in tight["warnings"])


def test_inventory_reported_folder_stays_inside_authorized_roots_for_symlinks(tmp_path):
    root = tmp_path / "models"
    root.mkdir()
    authorized = tmp_path / "adopted"
    reported = authorized / "checkpoints"
    reported.mkdir(parents=True)
    (reported / "safe.safetensors").write_bytes(b"safe")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.safetensors").write_bytes(b"secret")
    (outside / "nested").mkdir()
    (outside / "nested" / "hidden.safetensors").write_bytes(b"hidden")
    (reported / "escape_file.safetensors").symlink_to(outside / "secret.safetensors")
    (reported / "escape_dir").symlink_to(outside, target_is_directory=True)

    inventory = model_inventory.build_inventory(
        profiles=[],
        models_root=root,
        reported_folders={"checkpoints": (str(reported),)},
        authorized_roots=(authorized,),
    )
    relative_paths = {item["relative_path"] for item in inventory["files"]}
    assert "checkpoints/safe.safetensors" in relative_paths
    assert "checkpoints/escape_file.safetensors" not in relative_paths
    assert not any("secret" in path or "hidden" in path for path in relative_paths)
    outside_warnings = {
        warning["path"]
        for warning in inventory["warnings"]
        if warning["code"] == "symlink_outside_authority"
    }
    assert "checkpoints/escape_file.safetensors" in outside_warnings
    assert "checkpoints/escape_dir" in outside_warnings


def test_inventory_configured_folder_still_follows_intentional_symlinks(tmp_path):
    root = tmp_path / "models"
    checkpoints = root / "checkpoints"
    checkpoints.mkdir(parents=True)
    outside = tmp_path / "linked_models"
    outside.mkdir()
    (outside / "linked.safetensors").write_bytes(b"linked")
    (checkpoints / "linked.safetensors").symlink_to(outside / "linked.safetensors")

    inventory = model_inventory.build_inventory(profiles=[], models_root=root)
    files = {item["relative_path"]: item for item in inventory["files"]}
    assert files["checkpoints/linked.safetensors"]["broken_symlink"] is False


def test_inventory_contains_directory_iterator_errors_and_keeps_other_results(
    tmp_path,
    monkeypatch,
):
    root = tmp_path / "models"
    checkpoints = root / "checkpoints"
    loras = root / "loras"
    checkpoints.mkdir(parents=True)
    loras.mkdir()
    (checkpoints / "a.safetensors").write_bytes(b"a")
    (checkpoints / "b.safetensors").write_bytes(b"b")
    (loras / "visible.safetensors").write_bytes(b"visible")

    real_scandir = model_inventory.os.scandir

    class FailingIterator:
        def __init__(self, path):
            self.path = Path(path)
            self.iterator = real_scandir(path)
            self.yielded = 0

        def __enter__(self):
            self.iterator.__enter__()
            return self

        def __exit__(self, *args):
            return self.iterator.__exit__(*args)

        def __iter__(self):
            return self

        def __next__(self):
            if self.path == checkpoints and self.yielded >= 1:
                raise OSError(errno.EIO, "I/O error")
            entry = next(self.iterator)
            self.yielded += 1
            return entry

    def guarded_scandir(path):
        if Path(path) == checkpoints:
            return FailingIterator(path)
        return real_scandir(path)

    monkeypatch.setattr(model_inventory.os, "scandir", guarded_scandir)
    inventory = model_inventory.build_inventory(profiles=[], models_root=root)
    assert any(
        warning["code"] == "folder_unavailable" and warning["path"] == str(checkpoints)
        for warning in inventory["warnings"]
    )
    assert any(
        item["relative_path"] == "loras/visible.safetensors"
        for item in inventory["files"]
    )


def test_inventory_exact_requirements_win_slots_when_file_cap_is_full(tmp_path):
    root = tmp_path / "models"
    nested = root / "checkpoints" / "family" / "v1"
    nested.mkdir(parents=True)
    (nested / "required.safetensors").write_bytes(b"required")
    (root / "checkpoints" / "aaa_loose.safetensors").write_bytes(b"loose")

    profiles = [_profile("nested", ["checkpoints/family/v1/required.safetensors"])]
    inventory = model_inventory.build_inventory(
        profiles=profiles,
        models_root=root,
        max_files=1,
    )
    assert [item["relative_path"] for item in inventory["files"]] == [
        "checkpoints/family/v1/required.safetensors"
    ]
    assert inventory["profiles"][0]["available"] is True
    assert inventory["limits"]["truncated"] is True
    checkpoints = next(item for item in inventory["folders"] if item["name"] == "checkpoints")
    assert checkpoints["file_count"] == 1


def test_inventory_reported_folder_skips_unresolved_targets(tmp_path, monkeypatch):
    root = tmp_path / "models"
    root.mkdir()
    authorized = tmp_path / "adopted"
    reported = authorized / "checkpoints"
    reported.mkdir(parents=True)
    (reported / "safe.safetensors").write_bytes(b"safe")
    (reported / "nested").mkdir()
    (reported / "nested" / "inside.safetensors").write_bytes(b"inside")
    target_dir = authorized / "target_dir"
    target_dir.mkdir()
    (target_dir / "hidden.safetensors").write_bytes(b"hidden")
    (reported / "alias_file.safetensors").symlink_to(reported / "safe.safetensors")
    (reported / "alias_dir").symlink_to(target_dir, target_is_directory=True)

    real_resolve = model_inventory._safe_resolve

    def unresolved_for_aliases(path):
        if Path(path).name in {"alias_file.safetensors", "alias_dir", "nested"}:
            return None
        return real_resolve(path)

    monkeypatch.setattr(model_inventory, "_safe_resolve", unresolved_for_aliases)
    inventory = model_inventory.build_inventory(
        profiles=[],
        models_root=root,
        reported_folders={"checkpoints": (str(reported),)},
        authorized_roots=(authorized,),
    )
    relative_paths = {item["relative_path"] for item in inventory["files"]}
    assert "checkpoints/safe.safetensors" in relative_paths
    assert "checkpoints/alias_file.safetensors" not in relative_paths
    assert not any("inside" in path or "hidden" in path for path in relative_paths)
    unavailable = {
        warning["path"]
        for warning in inventory["warnings"]
        if warning["code"] == "folder_unavailable"
    }
    assert "checkpoints/alias_file.safetensors" in unavailable
    assert "checkpoints/alias_dir" in unavailable
    assert "checkpoints/nested" in unavailable


def test_inventory_prioritizes_distinct_configured_requirements_over_reported_duplicates(
    tmp_path,
):
    root = tmp_path / "models"
    checkpoints = root / "checkpoints"
    nested = checkpoints / "family" / "v1"
    nested.mkdir(parents=True)
    (checkpoints / "shared.safetensors").write_bytes(b"configured")
    (nested / "required.safetensors").write_bytes(b"required")

    adopted_root = tmp_path / "adopted"
    adopted = adopted_root / "checkpoints"
    adopted.mkdir(parents=True)
    (adopted / "shared.safetensors").write_bytes(b"adopted")

    profiles = [
        _profile(
            "both",
            [
                "checkpoints/shared.safetensors",
                "checkpoints/family/v1/required.safetensors",
            ],
        )
    ]
    inventory = model_inventory.build_inventory(
        profiles=profiles,
        models_root=root,
        reported_folders={"checkpoints": (str(adopted),)},
        authorized_roots=(adopted_root,),
        max_files=2,
        max_depth=0,
    )
    assert sorted(item["relative_path"] for item in inventory["files"]) == [
        "checkpoints/family/v1/required.safetensors",
        "checkpoints/shared.safetensors",
    ]
    shared = next(
        item
        for item in inventory["files"]
        if item["relative_path"] == "checkpoints/shared.safetensors"
    )
    assert shared["source"] == "configured"
    assert shared["path"] == str(checkpoints / "shared.safetensors")
    assert all(item["source"] == "configured" for item in inventory["files"])
    assert inventory["profiles"][0]["available"] is True
    configured_folder = next(
        item for item in inventory["folders"] if item["path"] == str(checkpoints)
    )
    adopted_folder = next(
        item for item in inventory["folders"] if item["path"] == str(adopted)
    )
    assert configured_folder["file_count"] == 2
    assert adopted_folder["file_count"] == 0


def test_inventory_counts_files_per_physical_folder_not_folder_name(tmp_path):
    root = tmp_path / "models"
    configured = root / "checkpoints"
    configured.mkdir(parents=True)
    (configured / "configured.safetensors").write_bytes(b"configured")

    adopted_root = tmp_path / "adopted"
    adopted = adopted_root / "checkpoints"
    adopted.mkdir(parents=True)
    (adopted / "adopted.safetensors").write_bytes(b"adopted")

    inventory = model_inventory.build_inventory(
        profiles=[],
        models_root=root,
        reported_folders={"checkpoints": (str(adopted),)},
        authorized_roots=(adopted_root,),
    )
    by_path = {
        item["path"]: item
        for item in inventory["folders"]
        if item["name"] == "checkpoints"
    }
    assert by_path[str(configured)]["file_count"] == 1
    assert by_path[str(adopted)]["file_count"] == 1


def test_inventory_prioritizes_required_models_behind_configured_symlinks(tmp_path):
    root = tmp_path / "models"
    checkpoints = root / "checkpoints"
    checkpoints.mkdir(parents=True)
    (checkpoints / "loose.safetensors").write_bytes(b"loose")

    vendor_storage = tmp_path / "vendor_storage"
    nested = vendor_storage / "v1"
    nested.mkdir(parents=True)
    (nested / "required.safetensors").write_bytes(b"required")
    (checkpoints / "vendor").symlink_to(vendor_storage, target_is_directory=True)

    profiles = [
        _profile("vendor", ["checkpoints/vendor/v1/required.safetensors"]),
    ]
    inventory = model_inventory.build_inventory(
        profiles=profiles,
        models_root=root,
        max_files=1,
    )
    assert [item["relative_path"] for item in inventory["files"]] == [
        "checkpoints/vendor/v1/required.safetensors"
    ]
    required = inventory["files"][0]
    assert required["source"] == "configured"
    assert required["referenced_by"] == ["vendor"]
    assert inventory["profiles"][0]["available"] is True
    assert inventory["limits"]["truncated"] is True
    folder = next(item for item in inventory["folders"] if item["path"] == str(checkpoints))
    assert folder["file_count"] == 1


def test_inventory_exact_requirements_reject_paths_outside_configured_layout(tmp_path):
    root = tmp_path / "models"
    checkpoints = root / "checkpoints"
    checkpoints.mkdir(parents=True)
    (tmp_path / "outside.safetensors").write_bytes(b"outside")
    (checkpoints / "loose.safetensors").write_bytes(b"loose")

    profiles = [
        _profile(
            "outside",
            ["../outside.safetensors", str(tmp_path / "outside.safetensors")],
        )
    ]
    inventory = model_inventory.build_inventory(
        profiles=profiles,
        models_root=root,
        max_files=1,
    )
    assert [item["relative_path"] for item in inventory["files"]] == [
        "checkpoints/loose.safetensors"
    ]
    assert all("outside" not in item["path"] for item in inventory["files"])
