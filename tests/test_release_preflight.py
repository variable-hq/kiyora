from __future__ import annotations

import gzip
import json
import posixpath
import re
import subprocess
import tarfile
import tomllib
import zipfile
from pathlib import Path

import pytest

from app.release_preflight import (
    ReleasePreflightError,
    ReleasePreflightPolicy,
    run_release_preflight,
)


def test_invalid_history_ref_cli_does_not_echo_sentinel(tmp_path, capsys):
    from app.release_preflight import main

    root = _repo(tmp_path, {"app/core.py": "pass\n"})
    sentinel = "private-ref-owner-marker"

    result = main([
        "--root",
        str(root),
        "--history-ref",
        sentinel,
    ])
    output = capsys.readouterr().out

    assert result == 1
    assert sentinel not in output
    assert '"history_ref": null' in output


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise AssertionError(result.stderr)
    return result.stdout


def _repo(tmp_path: Path, files: dict[str, str | bytes]) -> Path:
    root = tmp_path / "candidate"
    root.mkdir()
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "fixture@example.invalid")
    _git(root, "config", "user.name", "Fixture")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "fixture")
    return root


def _zip(path: Path, names: list[str]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name in names:
            archive.writestr(name, b"x")
    return path


def _tar(path: Path, names: list[str]) -> Path:
    with tarfile.open(path, "w:gz") as archive:
        for name in names:
            data = b"x"
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, fileobj=_BytesIO(data))
    return path


def _qualified_archives(tmp_path: Path) -> tuple[Path, Path]:
    wheel = _zip(tmp_path / "candidate.whl", [
        "app/core.py",
        "kiyora-0.1.0.dist-info/METADATA",
        "kiyora-0.1.0.dist-info/WHEEL",
    ])
    sdist = _tar(tmp_path / "candidate.tar.gz", [
        "kiyora-0.1.0/app/core.py",
        "kiyora-0.1.0/PKG-INFO",
    ])
    return wheel, sdist


class _BytesIO:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self._offset = 0

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            size = len(self._data) - self._offset
        value = self._data[self._offset:self._offset + size]
        self._offset += len(value)
        return value


def test_preflight_reports_runtime_model_and_unapproved_sample(
    tmp_path,
):
    root = _repo(tmp_path, {
        "app/core.py": "pass\n",
        "data/kiyora.db": b"private",
        "weights/example.safetensors": b"model",
        "studio/samples/example.png": b"sample",
    })

    report = run_release_preflight(root)

    assert report.ok is False
    assert {item.code for item in report.blockers} == {
        "RUNTIME_OR_PRIVATE_FILE",
        "MODEL_ARTIFACT_PRESENT",
        "UNAPPROVED_SAMPLE_ASSET",
    }
    assert "ARTIFACT_NOT_SUPPLIED" in {
        item.code for item in report.warnings
    }
    assert report.qualified is False


def test_preflight_accepts_exactly_approved_sample_and_model_paths(
    tmp_path,
):
    root = _repo(tmp_path, {
        "app/core.py": "pass\n",
        "studio/samples/approved.png": b"sample",
        "models/approved.safetensors": b"model",
    })
    policy = ReleasePreflightPolicy(
        approved_samples=frozenset({"studio/samples/approved.png"}),
        approved_model_artifacts=frozenset({
            "models/approved.safetensors",
        }),
    )
    wheel = _zip(tmp_path / "candidate.whl", [
        "app/core.py",
        "app/resources/studio/samples/approved.png",
        "app/resources/models/approved.safetensors",
        "kiyora-0.1.0.dist-info/METADATA",
        "kiyora-0.1.0.dist-info/WHEEL",
    ])
    sdist = _tar(tmp_path / "candidate.tar.gz", [
        "kiyora-0.1.0/app/core.py",
        "kiyora-0.1.0/studio/samples/approved.png",
        "kiyora-0.1.0/models/approved.safetensors",
        "kiyora-0.1.0/PKG-INFO",
    ])

    report = run_release_preflight(
        root,
        wheel=wheel,
        sdist=sdist,
        policy=policy,
    )

    assert report.ok is True
    assert report.blockers == ()
    assert report.evidence["tracked_files"] == 3
    assert report.evidence["wheel_files"] == 5
    assert report.evidence["sdist_files"] == 4
    assert report.qualified is False


def test_fully_qualified_candidate_has_matching_tree_and_real_artifacts(
    tmp_path,
):
    root = _repo(tmp_path, {"app/core.py": "pass\n"})
    wheel, sdist = _qualified_archives(tmp_path)

    report = run_release_preflight(
        root,
        wheel=wheel,
        sdist=sdist,
        history_ref="HEAD",
    )

    assert report.ok is True
    assert report.qualified is True
    assert report.evidence["history"]["qualified"] is True
    assert report.evidence["history"]["tree_match"] is True
    assert report.evidence["history"]["tracked_clean"] is True


def test_preflight_rejects_repository_subdirectory_root(tmp_path):
    root = _repo(tmp_path, {
        "app/core.py": "pass\n",
        "backends.json": '{"url":"fixture"}',
    })

    with pytest.raises(
        ReleasePreflightError,
        match="repository top-level",
    ):
        run_release_preflight(root / "app")


def test_history_enumerates_every_commit_tree_path_after_rename(tmp_path):
    root = _repo(tmp_path, {
        "app/core.py": "pass\n",
        "backends.json": '{"url":"fixture"}',
        "studio/samples/old.png": b"same-content",
    })
    (root / "app" / "renamed.json").write_text(
        '{"url":"fixture"}',
        encoding="utf-8",
    )
    (root / "docs").mkdir()
    (root / "docs" / "innocent.png").write_bytes(b"same-content")
    (root / "backends.json").unlink()
    (root / "studio" / "samples" / "old.png").unlink()
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "rename sensitive surfaces")

    report = run_release_preflight(root, history_ref="HEAD")
    history_codes = {
        item.code for item in report.blockers
        if item.scope == "history"
    }

    assert "RUNTIME_OR_PRIVATE_FILE" in history_codes
    assert "UNAPPROVED_SAMPLE_ASSET" in history_codes
    assert all(
        item.path == "[redacted]"
        for item in report.blockers
        if item.scope == "history"
        and item.code == "RUNTIME_OR_PRIVATE_FILE"
    )


def test_history_ref_must_resolve_to_commit(tmp_path):
    root = _repo(tmp_path, {"app/core.py": "pass\n"})
    blob = _git(
        root,
        "rev-parse",
        "HEAD:app/core.py",
    ).strip()

    report = run_release_preflight(root, history_ref=blob)
    assert report.ok is False
    assert report.qualified is False
    assert "HISTORY_INVALID" in {
        item.code for item in report.blockers
    }
    serialized = json.dumps(report.as_dict())
    assert blob not in serialized
    assert report.history_ref is None
    assert report.evidence["history"]["ref"] is None


def test_older_ref_same_history_is_only_partial_audit(tmp_path):
    root = _repo(tmp_path, {"app/core.py": "first\n"})
    old = _git(root, "rev-parse", "HEAD").strip()
    (root / "app" / "core.py").write_text("second\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "second")
    wheel, sdist = _qualified_archives(tmp_path)

    report = run_release_preflight(
        root,
        wheel=wheel,
        sdist=sdist,
        history_ref=old,
    )

    assert report.ok is False
    assert report.qualified is False
    assert report.evidence["history"]["qualified"] is False
    assert report.evidence["history"]["tree_match"] is False
    assert "HISTORY_TREE_MISMATCH" in {
        item.code for item in report.blockers
    }


def test_isolated_ref_with_identical_tree_is_qualifying(tmp_path):
    root = _repo(tmp_path, {"app/core.py": "pass\n"})
    wheel, sdist = _qualified_archives(tmp_path)
    isolated = tmp_path / "isolated"
    isolated.mkdir()
    _git(isolated, "init", "-q")
    _git(isolated, "config", "user.email", "fixture@example.invalid")
    _git(isolated, "config", "user.name", "Fixture")
    (isolated / "app").mkdir()
    (isolated / "app" / "core.py").write_text("pass\n", encoding="utf-8")
    _git(isolated, "add", ".")
    _git(isolated, "commit", "-qm", "isolated identical tree")
    _git(root, "fetch", "-q", str(isolated), "HEAD:refs/heads/isolated")
    ref = _git(root, "rev-parse", "refs/heads/isolated").strip()

    report = run_release_preflight(
        root,
        wheel=wheel,
        sdist=sdist,
        history_ref=ref,
    )

    assert report.ok is True
    assert report.qualified is True
    assert report.evidence["history"]["tree_match"] is True


def test_shallow_checkout_is_unqualified_even_with_matching_tree(tmp_path):
    source = _repo(tmp_path, {"app/core.py": "pass\n"})
    shallow = tmp_path / "shallow"
    _git(tmp_path, "clone", "-q", "--depth", "1", f"file://{source}", str(shallow))
    wheel, sdist = _qualified_archives(tmp_path)

    report = run_release_preflight(
        shallow,
        wheel=wheel,
        sdist=sdist,
        history_ref="HEAD",
    )

    assert report.qualified is False
    assert report.evidence["history"]["qualified"] is False
    assert report.evidence["history"]["shallow"] is True
    assert "HISTORY_SHALLOW" in {
        item.code for item in report.blockers
    }


def test_archive_scanning_normalizes_package_resource_paths(tmp_path):
    root = _repo(tmp_path, {"app/core.py": "pass\n"})
    wheel = _zip(tmp_path / "candidate.whl", [
        "app/core.py",
        "app/resources/studio/samples/unapproved.png",
        "app/resources/private-overlay/manifest.json",
        "app/resources/models/private.gguf",
        "kiyora-0.1.0.dist-info/METADATA",
        "kiyora-0.1.0.dist-info/WHEEL",
    ])
    sdist = _tar(tmp_path / "candidate.tar.gz", [
        "kiyora-0.1.0/app/core.py",
        "kiyora-0.1.0/studio/samples/unapproved.png",
        "kiyora-0.1.0/private-overlay/manifest.json",
        "kiyora-0.1.0/models/private.gguf",
        "kiyora-0.1.0/PKG-INFO",
    ])

    report = run_release_preflight(root, wheel=wheel, sdist=sdist)

    assert report.ok is False
    assert {
        (item.scope, item.code)
        for item in report.blockers
    } >= {
        ("wheel", "UNAPPROVED_SAMPLE_ASSET"),
        ("wheel", "MODEL_ARTIFACT_PRESENT"),
        ("wheel", "RUNTIME_OR_PRIVATE_FILE"),
        ("sdist", "UNAPPROVED_SAMPLE_ASSET"),
        ("sdist", "MODEL_ARTIFACT_PRESENT"),
        ("sdist", "RUNTIME_OR_PRIVATE_FILE"),
    }


def test_history_privacy_findings_redact_private_names(tmp_path):
    secret_name = "private-owner-redaction-marker/config.json"
    root = _repo(tmp_path, {
        "app/core.py": "pass\n",
        secret_name: '{"token":"fixture-only"}',
    })
    (root / secret_name.split("/", 1)[0] / "config.json").unlink()
    (root / secret_name.split("/", 1)[0]).rmdir()
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "remove private fixture")

    report = run_release_preflight(root, history_ref="HEAD")
    serialized = json.dumps(report.as_dict())

    history_findings = [
        item for item in report.blockers
        if item.scope == "history"
    ]
    assert history_findings
    assert history_findings[0].path == "[redacted]"
    assert secret_name not in serialized


def test_private_names_are_redacted_in_every_surface(tmp_path):
    root = _repo(tmp_path, {
        "app/core.py": "pass\n",
        "backends.json": '{"url":"fixture"}',
        "kiyora.toml": "[assistant]\\nprovider='fixture'\\n",
    })
    wheel = _zip(tmp_path / "candidate.whl", [
        "app/core.py",
        "backends.json",
        "kiyora.toml",
    ])
    sdist = _tar(tmp_path / "candidate.tar.gz", [
        "kiyora-0.1.0/app/core.py",
        "kiyora-0.1.0/backends.json",
        "kiyora-0.1.0/kiyora.toml",
    ])

    report = run_release_preflight(
        root,
        wheel=wheel,
        sdist=sdist,
    )
    serialized = json.dumps(report.as_dict())

    private = [
        item for item in report.blockers
        if item.code == "RUNTIME_OR_PRIVATE_FILE"
    ]
    assert private
    assert all(item.path == "[redacted]" for item in private)
    assert "backends.json" not in serialized
    assert "kiyora.toml" not in serialized


def test_metadata_gaps_are_warnings_not_release_findings(tmp_path):
    root = _repo(tmp_path, {
        "app/core.py": "pass\n",
        "loras/registry.json": json.dumps({
            "loras": [
                {"id": "fixture", "revision": "", "sha256": ""},
            ]
        }),
    })

    report = run_release_preflight(root)

    warning_codes = {item.code for item in report.warnings}
    assert "OPTIONAL_LORA_REVISION_UNRESOLVED" in warning_codes
    assert "OPTIONAL_LORA_SHA_UNRESOLVED" in warning_codes
    assert not any(
        "LORA" in item.code for item in report.blockers
    )


def test_synthetic_overlay_uses_existing_offline_validation(
    tmp_path,
):
    root = _repo(tmp_path, {"app/core.py": "pass\n"})
    overlay = tmp_path / "sanitized-overlay"
    overlay.mkdir()
    (overlay / "overlay.json").write_text(json.dumps({
        "schema_version": 1,
        "id": "synthetic",
        "name": "Synthetic",
        "version": "1.0.0",
        "requires_core": None,
        "workflows": "workflows",
        "loras": "loras",
        "studio": "studio",
        "models": "models",
        "backends": "backends",
    }), encoding="utf-8")
    for directory in ("workflows", "loras", "studio", "models", "backends"):
        (overlay / directory).mkdir()
    (overlay / "models" / "catalog.json").write_text(
        '{"schema_version":1,"bundles":[]}',
        encoding="utf-8",
    )

    report = run_release_preflight(root, overlay_root=overlay)

    assert report.evidence["overlay"] == {
        "ok": True,
        "id": "synthetic",
        "error": None,
    }
    assert not any(
        item.scope == "overlay" for item in report.blockers
    )


def test_overlay_error_does_not_echo_private_path(tmp_path):
    root = _repo(tmp_path, {"app/core.py": "pass\n"})
    overlay = tmp_path / "private-owner-redaction-marker"
    overlay.mkdir()
    (overlay / "overlay.json").write_text(
        "{",
        encoding="utf-8",
    )

    report = run_release_preflight(root, overlay_root=overlay)
    serialized = json.dumps(report.as_dict())

    assert report.evidence["overlay"]["ok"] is False
    assert report.evidence["overlay"]["error"] == (
        "Synthetic overlay validation failed."
    )
    assert "private-owner-redaction-marker" not in serialized


def test_invalid_repository_fails_explicitly(tmp_path):
    root = tmp_path / "not-a-repo"
    root.mkdir()

    with pytest.raises(ReleasePreflightError, match="git worktree"):
        run_release_preflight(root)


def test_unsafe_archive_path_is_blocked(tmp_path):
    root = _repo(tmp_path, {"app/core.py": "pass\n"})
    wheel = _zip(tmp_path / "candidate.whl", [
        "app/core.py",
        "../private-owner-marker",
        "kiyora-0.1.0.dist-info/METADATA",
        "kiyora-0.1.0.dist-info/WHEEL",
    ])

    report = run_release_preflight(root, wheel=wheel)

    assert any(
        item.code == "UNSAFE_ARCHIVE_PATH"
        for item in report.blockers
    )
    assert all(
        "private-owner-marker" not in json.dumps(item.as_dict())
        for item in report.blockers
    )


@pytest.mark.parametrize("surface", ["wheel", "sdist"])
def test_empty_or_metadata_only_archive_is_invalid(tmp_path, surface):
    root = _repo(tmp_path, {"app/core.py": "pass\n"})
    if surface == "wheel":
        archive = _zip(
            tmp_path / "empty.whl",
            ["kiyora-0.1.0.dist-info/METADATA"],
        )
        kwargs = {"wheel": archive}
    else:
        archive = _tar(
            tmp_path / "empty.tar.gz",
            ["kiyora-0.1.0/PKG-INFO"],
        )
        kwargs = {"sdist": archive}

    report = run_release_preflight(root, **kwargs)

    assert report.ok is False
    assert report.qualified is False
    assert f"{surface.upper()}_INVALID" in {
        item.code for item in report.blockers
    }


def test_same_file_cannot_qualify_both_archive_surfaces(tmp_path):
    root = _repo(tmp_path, {"app/core.py": "pass\n"})
    archive = _zip(tmp_path / "candidate.whl", [
        "app/core.py",
        "kiyora-0.1.0.dist-info/METADATA",
        "kiyora-0.1.0.dist-info/WHEEL",
    ])

    report = run_release_preflight(
        root,
        wheel=archive,
        sdist=archive,
    )

    assert report.qualified is False
    assert "ARCHIVE_SURFACES_NOT_DISTINCT" in {
        item.code for item in report.blockers
    }
    assert "SDIST_INVALID" in {
        item.code for item in report.blockers
    }


def test_truncated_tar_raises_safe_invalid_surface(tmp_path, capsys):
    from app.release_preflight import main

    root = _repo(tmp_path, {"app/core.py": "pass\n"})
    archive_path = tmp_path / "private-truncated.tar.gz"
    raw = tmp_path / "candidate.tar"
    with tarfile.open(raw, "w") as archive:
        data = b"x"
        info = tarfile.TarInfo("kiyora-0.1.0/PKG-INFO")
        info.size = len(data)
        archive.addfile(info, fileobj=_BytesIO(data))
    compressed = gzip.compress(raw.read_bytes())
    archive_path.write_bytes(compressed[:len(compressed) // 2])

    result = main([
        "--root",
        str(root),
        "--sdist",
        str(archive_path),
    ])
    output = capsys.readouterr().out

    assert result == 1
    assert "SDIST_INVALID" in output
    assert "private-truncated.tar.gz" not in output


def test_archive_missing_file_is_safe_cli_error(tmp_path, capsys):
    from app.release_preflight import main

    root = _repo(tmp_path, {"app/core.py": "pass\n"})
    private_missing = tmp_path / "private-owner-marker.whl"

    result = main([
        "--root",
        str(root),
        "--wheel",
        str(private_missing),
    ])
    output = capsys.readouterr().out

    assert result == 1
    assert "WHEEL_INVALID" in output
    assert "private-owner-marker.whl" not in output


def test_tar_symlink_entry_is_rejected_without_extraction(tmp_path):
    root = _repo(tmp_path, {"app/core.py": "pass\n"})
    archive_path = tmp_path / "candidate.tar.gz"
    with tarfile.open(archive_path, "w:gz") as archive:
        member = tarfile.TarInfo("kiyora-0.1.0/private-overlay")
        member.type = tarfile.SYMTYPE
        member.linkname = "outside"
        archive.addfile(member)

    report = run_release_preflight(root, sdist=archive_path)
    assert "SDIST_INVALID" in {
        item.code for item in report.blockers
    }


def test_wheel_symlink_entry_is_rejected_without_extraction(tmp_path):
    root = _repo(tmp_path, {"app/core.py": "pass\n"})
    archive_path = tmp_path / "candidate.whl"
    with zipfile.ZipFile(archive_path, "w") as archive:
        info = zipfile.ZipInfo("app/resources/private-overlay-link")
        info.create_system = 3
        info.external_attr = (0o120777 & 0xFFFF) << 16
        archive.writestr(info, "outside")

    report = run_release_preflight(root, wheel=archive_path)
    assert "WHEEL_INVALID" in {
        item.code for item in report.blockers
    }


def test_report_with_missing_surfaces_is_explicitly_unqualified(tmp_path):
    root = _repo(tmp_path, {"app/core.py": "pass\n"})

    report = run_release_preflight(root)
    payload = report.as_dict()

    assert payload["ok"] is True
    assert payload["qualified"] is False
    warning_codes = {item.code for item in report.warnings}
    assert "HISTORY_REF_NOT_SUPPLIED" in warning_codes


def test_package_config_does_not_force_include_studio_sample_media():
    pyproject = (
        Path(__file__).parents[1] / "pyproject.toml"
    ).read_text(encoding="utf-8")

    assert '"studio/samples" =' not in pyproject
    assert '"/studio/samples"' not in pyproject


def test_packaged_guide_links_only_point_at_shipped_files():
    # AGENTS.md and the guide and reference docs ship in both distributions. A link
    # to a file outside that set reads as dead in an installed copy.
    repo = Path(__file__).resolve().parents[1]
    build = tomllib.loads((repo / "pyproject.toml").read_text(encoding="utf-8"))[
        "tool"
    ]["hatch"]["build"]
    sdist = {entry.lstrip("/") for entry in build["targets"]["sdist"]["include"]}
    wheel = build["targets"]["wheel"]["force-include"]

    def shipped(path: str, entries: set[str]) -> bool:
        return any(path == entry or path.startswith(entry + "/") for entry in entries)

    guide = [
        "AGENTS.md",
        "docs/README.md",
        "docs/assistant-map.md",
        *sorted(
            path.relative_to(repo).as_posix()
            for folder in ("docs/guides", "docs/reference")
            for path in (repo / folder).glob("*.md")
        ),
    ]
    link = re.compile(r"\]\(([^)\s#]+)")

    for doc in guide:
        assert shipped(doc, set(wheel)), f"{doc} is not force-included in the wheel"
        assert shipped(doc, sdist), f"{doc} is not in the sdist"
        for target in link.findall((repo / doc).read_text(encoding="utf-8")):
            if target.startswith(("http://", "https://")):
                continue
            resolved = posixpath.normpath(posixpath.join(Path(doc).parent.as_posix(), target))
            assert shipped(resolved, sdist), f"{doc} links to unpackaged {target}"

    # The README is what the in-app Docs panel opens; every guide it links must ship.
    readme = (repo / "README.md").read_text(encoding="utf-8")
    for target in link.findall(readme):
        if target.startswith("docs/"):
            assert shipped(target, sdist), f"README.md links to unpackaged {target}"
            assert (repo / target).is_file(), f"README.md links to a missing {target}"
