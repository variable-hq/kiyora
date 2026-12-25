from __future__ import annotations

import copy
import io

from app import cli, setup_guidance
from app.model_setup import SetupModelError


def _blocked_plan() -> dict:
    return {
        "hardware": {"os": "macos", "arch": "arm64"},
        "runtime": {
            "ready": False,
            "install": False,
            "blocked": True,
            "reasons": [
                {
                    "code": "python_unavailable",
                    "blocking": True,
                    "message": (
                        "Python is required to create the managed runtime "
                        "environment."
                    ),
                    "detected": "python3.12",
                    "required": [3, 12],
                },
                {
                    "code": "mps_python_unverified",
                    "blocking": True,
                    "message": (
                        "The selected interpreter could not prove a native "
                        "compatible Python runtime."
                    ),
                    "detected": "FileNotFoundError",
                    "required": [3, 12],
                },
            ],
        },
        "llm": {
            "ready": False,
            "action": "provision_managed",
            "source_bytes": 123,
            "disk_bytes": 456,
            "blocked": False,
            "reasons": [],
        },
        "recommended": [],
        "requested_variant_ids": [],
        "variants": [{
            "bundle_id": "starter-image-sdxl",
            "variant_id": "starter-image-sdxl-4step-mac",
            "fit_label": "Unsupported",
        }],
        "blocked": True,
    }


def test_remediation_explains_missing_prerequisites(monkeypatch):
    monkeypatch.setattr(setup_guidance.platform, "system", lambda: "Darwin")
    python = {
        "code": "python_unavailable",
        "blocking": True,
        "detected": "python3.12",
    }
    remediation = setup_guidance.remediation_for_reason(python)
    assert remediation is not None
    assert "Install native arm64 Python 3.12 alongside" in remediation
    assert "nothing needs to be replaced" not in remediation
    assert "brew install python@3.12" in remediation
    assert "install uv and run setup again" in remediation

    version = setup_guidance.remediation_for_reason({
        "code": "mps_python_unverified",
        "blocking": True,
        "required": [3, 12],
    })
    assert version is not None
    assert "Python 3.12" in version
    assert "brew install python@3.12" in version
    assert "nothing needs to be replaced" not in version

    git = setup_guidance.remediation_for_reason({
        "code": "git_unavailable",
        "blocking": True,
    })
    assert git is not None
    assert "git" in git

    disk = setup_guidance.remediation_for_reason({
        "code": "insufficient_runtime_disk",
        "blocking": True,
        "detected": 1024,
        "required": 4096,
    })
    assert disk is not None
    assert "1024 bytes available" in disk
    assert "4096 bytes required" in disk
    assert "managed ComfyUI runtime destination" in disk
    assert "Free space at 1024" not in disk


def test_remediation_adapts_to_platform_and_requested_version(monkeypatch):
    monkeypatch.setattr(setup_guidance.platform, "system", lambda: "Linux")
    linux = setup_guidance.remediation_for_reason({
        "code": "python_unavailable",
        "blocking": True,
        "detected": "python3.12",
        "required": "python",
    })
    assert linux is not None
    assert "`python3.12`" in linux
    assert "system package manager" in linux
    assert "brew install" not in linux

    monkeypatch.setattr(setup_guidance.platform, "system", lambda: "Darwin")
    mac = setup_guidance.remediation_for_reason({
        "code": "mps_python_unverified",
        "blocking": True,
        "required": [3, 13],
    })
    assert mac is not None
    assert "Python 3.13" in mac
    assert "brew install python@3.13" in mac


def test_with_remediation_skips_non_blocking_reasons():
    non_blocking = {
        "code": "mps_managed_runtime_reuse",
        "blocking": False,
        "message": "Reuse is available.",
    }
    assert setup_guidance.with_remediation(non_blocking) == non_blocking


def test_cli_setup_plan_prints_blocking_reasons_and_fixes():
    stream = io.StringIO()
    cli._print_setup_plan(_blocked_plan(), stream=stream)

    output = stream.getvalue()
    assert "ComfyUI: blocked" in output
    assert "Blocking issues:" in output
    assert "python_unavailable: Python is required" in output
    assert "detected python3.12; required 3.12" in output
    assert "fix: Install native arm64 Python 3.12 alongside" in output
    assert "mps_python_unverified:" in output
    assert "required 3.12" in output
    assert "nothing needs to be replaced" not in output


def test_cli_setup_plan_prints_planned_uv_python_download():
    plan = _blocked_plan()
    plan["blocked"] = False
    plan["runtime"].update({
        "blocked": False,
        "install": True,
        "action": "install_managed",
        "actions": ["install_managed"],
        "reasons": [{
            "code": "mps_python_uv_download_planned",
            "blocking": False,
            "message": (
                "Setup will download it with uv for ComfyUI only; "
                "Kiyora's current Python is unchanged."
            ),
        }],
    })
    stream = io.StringIO()

    cli._print_setup_plan(plan, stream=stream)

    assert "Setup note: Setup will download it with uv" in stream.getvalue()


def test_cli_setup_blocked_shows_reasons_and_actionable_error(monkeypatch, capsys):
    plan = _blocked_plan()

    class BlockedCoordinator:
        async def preview(self, **_kwargs):
            return plan

    monkeypatch.setattr(cli, "_model_coordinator", BlockedCoordinator)

    assert cli.main(["setup"]) == 1
    captured = capsys.readouterr()
    assert "ComfyUI: blocked" in captured.err
    assert "Blocking issues:" in captured.err
    assert (
        "fix: Install native arm64 Python 3.12 alongside"
        in captured.err
    )
    assert (
        "kiyora: Setup is blocked: Python is required to create the managed "
        "runtime environment. (+1 more; see above)"
    ) in captured.err
    assert captured.out == ""


def test_cli_setup_blocked_without_reasons_explains_model_selection(
    monkeypatch,
    capsys,
):
    plan = _blocked_plan()
    plan["runtime"] = {"ready": True, "install": False, "blocked": False}
    plan["runtime"]["reasons"] = []

    class BlockedCoordinator:
        async def preview(self, **_kwargs):
            return plan

    monkeypatch.setattr(cli, "_model_coordinator", BlockedCoordinator)

    assert cli.main(["setup", "--yes"]) == 1
    captured = capsys.readouterr()
    assert "Blocked: no compatible starter model was selected." in captured.err
    assert (
        "kiyora: Setup is blocked: no compatible starter model was selected"
    ) in captured.err


def _disk_blocked_plan() -> dict:
    return {
        "hardware": {
            "os": "linux",
            "arch": "x86_64",
            "models_root": "/mnt/models",
        },
        "runtime": {
            "ready": True,
            "install": False,
            "blocked": False,
            "reasons": [],
        },
        "llm": {
            "ready": True,
            "blocked": False,
            "state": "ready",
            "actions": [],
            "reasons": [],
        },
        "recommended": [],
        "requested_variant_ids": [],
        "variants": [{
            "bundle_id": "starter-image-sdxl",
            "variant_id": "starter-image-sdxl-4step",
            "name": "SDXL 4-step",
            "fit_label": "Unsupported",
            "fit": {
                "verdict": "unsupported",
                "reasons": [{
                    "code": "insufficient_destination_disk",
                    "blocking": True,
                    "detected": 1024,
                    "required": 4096,
                    "message": "Fresh installed files do not fit.",
                }],
            },
        }],
        "blocked": False,
    }


def test_variant_blockers_use_measured_destination():
    plan = _disk_blocked_plan()
    plan["hardware"]["models_root"] = "/default/models"
    plan["variants"][0]["models_root"] = "/external/checkpoints"
    plan["requested_variant_ids"] = ["starter-image-sdxl-4step"]

    blockers = setup_guidance.variant_blockers(plan)

    assert len(blockers) == 1
    remediation = blockers[0]["remediation"]
    assert "/external/checkpoints" in remediation
    assert "/default/models" not in remediation


def test_cli_surfaces_selected_model_fit_blockers(monkeypatch, capsys):
    plan = _disk_blocked_plan()

    class ModelBlockedCoordinator:
        async def preview(self, **_kwargs):
            raise SetupModelError(
                "MODEL_BLOCKED",
                "The selected model cannot be installed on this machine.",
                status_code=409,
            )

        async def plan(self):
            return copy.deepcopy(plan)

    monkeypatch.setattr(cli, "_model_coordinator", ModelBlockedCoordinator)

    assert cli.main([
        "setup",
        "--variant",
        "starter-image-sdxl-4step",
        "--plan",
    ]) == 0
    planned = capsys.readouterr().out
    assert "Selected model blocking issues:" in planned
    assert "insufficient_destination_disk: Fresh installed files do not fit." in planned
    assert "detected 1024; required 4096" in planned
    assert "Free space at /mnt/models:" in planned
    assert "1024 bytes available" in planned
    assert "4096 bytes required" in planned

    assert cli.main([
        "setup",
        "--variant",
        "starter-image-sdxl-4step",
        "--yes",
    ]) == 1
    blocked = capsys.readouterr()
    assert "Selected model blocking issues:" in blocked.err
    assert "insufficient_destination_disk" in blocked.err
    assert "1024 bytes available" in blocked.err
    assert "4096 bytes required" in blocked.err
    assert "Setup is blocked: Fresh installed files do not fit." in blocked.err
    assert blocked.out == ""
