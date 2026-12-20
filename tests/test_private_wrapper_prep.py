from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from app import config
from app.release_preflight import run_release_preflight


def _repo() -> Path:
    return config.BASE_DIR


def _overlay(root: Path) -> Path:
    root.mkdir(parents=True)
    for directory in (
        "workflows",
        "loras",
        "studio/templates",
        "models",
        "backends",
    ):
        (root / directory).mkdir(parents=True, exist_ok=True)
    (root / "overlay.json").write_text(
        json.dumps({
            "schema_version": 1,
            "id": "synthetic",
            "name": "Synthetic",
            "version": "1.0.0",
            "requires_core": "0.1.0",
            "workflows": "workflows",
            "loras": "loras",
            "studio": "studio",
            "models": "models/catalog.json",
            "backends": "backends",
        }),
        encoding="utf-8",
    )
    (root / "loras" / "registry.json").write_text(
        '{"loras":[]}',
        encoding="utf-8",
    )
    (root / "models" / "catalog.json").write_bytes(
        config.MODEL_CATALOG.read_bytes()
    )
    (root / "backends" / "backends.json").write_text(
        '{"backends":[]}',
        encoding="utf-8",
    )
    (root / "workflows" / "synthetic").mkdir()
    (root / "workflows" / "synthetic" / "manifest.json").write_text(
        json.dumps({
            "id": "synthetic-profile",
            "name": "Synthetic",
            "kind": "image",
            "utility": "probe",
            "rating": "public",
            "enabled": True,
        }),
        encoding="utf-8",
    )
    (root / "studio" / "templates" / "synthetic.json").write_text(
        json.dumps({
            "id": "synthetic-template",
            "name": "Synthetic",
            "items": [],
            "rating": "public",
        }),
        encoding="utf-8",
    )
    return root


def _clean_snapshot(tmp_path: Path) -> tuple[Path, str]:
    source = _repo()
    clean = tmp_path / "clean"
    clean.mkdir()
    subprocess.run(
        ["git", "-C", str(clean), "init", "-q"],
        check=True,
    )
    source_tree = subprocess.run(
        ["git", "-C", str(source), "rev-parse", "HEAD^{tree}"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    archive = subprocess.Popen(
        ["git", "-C", str(source), "archive", "HEAD"],
        stdout=subprocess.PIPE,
    )
    assert archive.stdout is not None
    extract = subprocess.run(
        ["tar", "-x", "-C", str(clean)],
        stdin=archive.stdout,
        check=False,
    )
    archive.stdout.close()
    assert archive.wait() == 0
    assert extract.returncode == 0
    subprocess.run(
        ["git", "-C", str(clean), "config", "user.email", "fixture@example.invalid"],
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(clean), "config", "user.name", "Fixture"],
        check=True,
    )
    subprocess.run(["git", "-C", str(clean), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(clean), "commit", "-qm", "clean rehearsal"],
        check=True,
    )
    imported_tree = subprocess.run(
        ["git", "-C", str(clean), "rev-parse", "HEAD^{tree}"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert imported_tree == source_tree
    return clean, source_tree


def _build_install_from_tree(
    clean: Path,
    tmp_path: Path,
) -> tuple[Path, Path, Path]:
    dist = tmp_path / "dist"
    subprocess.run(
        [sys.executable, "-m", "build", "--wheel", "--sdist", "--outdir", str(dist)],
        cwd=clean,
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    )
    wheel = next(dist.glob("*.whl"))
    sdist = next(dist.glob("*.tar.gz"))
    venv = tmp_path / "venv"
    subprocess.run(
        [sys.executable, "-m", "venv", str(venv)],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        [str(venv / "bin" / "pip"), "install", str(wheel)],
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    )
    return wheel, sdist, venv


def _write_wrapper(root: Path, source: Path) -> Path:
    document = (
        source / "docs" / "guides" / "overlay-wrapper-example.md"
    ).read_text(encoding="utf-8")
    marker = "<!-- wrapper:start -->\n```sh\n"
    start = document.index(marker) + len(marker)
    end = document.index("\n```\n<!-- wrapper:end -->", start)
    wrapper = root / "kiyo.sh"
    wrapper.write_text(document[start:end] + "\n", encoding="utf-8")
    wrapper.chmod(0o700)
    return wrapper


def test_installed_wheel_wrapper_doctor_preserves_overlay_and_rating(
    tmp_path,
):
    clean, _source_tree = _clean_snapshot(tmp_path)
    _wheel, _sdist, venv = _build_install_from_tree(clean, tmp_path)
    runtime = tmp_path / "outside-checkout"
    runtime.mkdir()
    overlay = _overlay(tmp_path / "overlays" / "synthetic")
    config_path = runtime / "kiyora.toml"
    config_path.write_text(
        """
[paths]
data_dir = "state/data"
state_dir = "state/state"
cache_dir = "state/cache"

[server]
host = "127.0.0.1"
port = 7860

[security]
allow_private_callbacks = false
""".strip()
        + "\n",
        encoding="utf-8",
    )
    env = os.environ | {
        "HOME": str(tmp_path / "home"),
        "XDG_CONFIG_HOME": str(tmp_path / "xdg-config"),
        "XDG_DATA_HOME": str(tmp_path / "xdg-data"),
        "XDG_STATE_HOME": str(tmp_path / "xdg-state"),
        "XDG_CACHE_HOME": str(tmp_path / "xdg-cache"),
        "KIYORA_CONFIG": str(config_path),
        "KIYORA_OVERLAYS": str(overlay),
        "KIYORA_EXECUTABLE": str(venv / "bin" / "kiyora"),
        "PYTHONPATH": "",
    }
    wrapper = _write_wrapper(runtime, clean)
    result = subprocess.run(
        [str(wrapper), "doctor", "--overlay"],
        cwd=runtime,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stdout
    report = json.loads(result.stdout)
    assert "site-packages" in report["assets_dir"]
    assert report["config"] == str(config_path)
    assert report["data_dir"].endswith("/outside-checkout/state/data")
    assert report["overlays"]["count"] == 1
    assert report["overlays"]["overlays"][0]["id"] == "synthetic"

    probe = subprocess.run(
        [
            str(venv / "bin" / "python"),
            "-c",
            (
                "import json; from app import studio, workflows; "
                "print(json.dumps({"
                "'profiles': sorted(workflows.ProfileRegistry().reload()), "
                "'templates': [x['id'] for x in studio.load_templates()]"
                "}))"
            ),
        ],
        cwd=runtime,
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    selected = json.loads(probe.stdout)
    assert "synthetic-profile" in selected["profiles"]
    assert "synthetic-template" in selected["templates"]



def test_wrapper_example_documents_only_safe_operator_inputs():
    document = (
        _repo() / "docs" / "guides" / "overlay-wrapper-example.md"
    ).read_text(encoding="utf-8")

    assert "KIYORA_CONFIG" in document
    assert "KIYORA_OVERLAYS" in document
    assert "KIYORA_EXECUTABLE" in document
    assert "exec \"$KIYORA_EXECUTABLE\"" in document
    assert "exec kiyora" not in document
    assert "doctor --overlay" in document
    assert "https://" not in document
    assert "token=" not in document
    assert "/Users/" not in document


def test_built_artifacts_support_release_preflight_clean_rehearsal(
    tmp_path,
):
    clean, source_tree = _clean_snapshot(tmp_path)
    wheel, sdist, _venv = _build_install_from_tree(clean, tmp_path)

    report = run_release_preflight(
        clean,
        wheel=wheel,
        sdist=sdist,
        history_ref="HEAD",
    )

    assert report.evidence["history"]["qualified"] is True
    assert report.ok is True
    assert report.qualified is True
    assert tuple(report.blockers) == ()
    imported_tree = subprocess.run(
        ["git", "-C", str(clean), "rev-parse", "HEAD^{tree}"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert imported_tree == source_tree
    assert report.evidence["wheel_files"] > 0
    assert report.evidence["sdist_files"] > 0
