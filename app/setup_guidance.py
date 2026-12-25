"""Actionable guidance for blocked Kiyora setup plans."""

from __future__ import annotations

import json
import platform
import re
from collections.abc import Iterable, Mapping
from typing import Any


def format_value(value: Any) -> str:
    """Render a reason's detected/required value for terminal output."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if (
        isinstance(value, (list, tuple))
        and len(value) == 2
        and all(
            isinstance(item, int) and not isinstance(item, bool)
            for item in value
        )
    ):
        return f"{value[0]}.{value[1]}"
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, sort_keys=True)
    return str(value)


def _python_version(reason: Mapping[str, Any]) -> str | None:
    required = reason.get("required")
    if (
        isinstance(required, (list, tuple))
        and len(required) == 2
        and all(
            isinstance(item, int) and not isinstance(item, bool)
            for item in required
        )
    ):
        return f"{required[0]}.{required[1]}"
    detected = str(reason.get("detected") or "")
    match = re.search(r"python(\d+\.\d+)", detected)
    return match.group(1) if match else None


def _python_install_hint(
    reason: Mapping[str, Any],
    *,
    interpreter: str | None = None,
    qualifier: str | None = None,
) -> str:
    version = _python_version(reason)
    executable = interpreter or (f"python{version}" if version else "python3")
    name = f"Python {version}" if version else "Python"
    target = f"a {qualifier} {name} interpreter" if qualifier else name
    base = f"Install {target} and make sure `{executable}` is on PATH"
    system = platform.system().lower()
    if system == "darwin":
        package = f"python@{version}" if version else "python"
        return f"{base} (on macOS with Homebrew: `brew install {package}`)."
    if system == "linux":
        return (
            f"{base} with your system package manager, "
            "then rerun `kiyora setup --plan`."
        )
    if system == "windows":
        return (
            f"{base} (for example from python.org), "
            "then rerun `kiyora setup --plan`."
        )
    return f"{base}, then rerun `kiyora setup --plan`."


def _macos_managed_python_hint(reason: Mapping[str, Any]) -> str:
    version = _python_version(reason) or "3.12"
    return (
        f"Kiyora can keep running on the current Python. Managed ComfyUI on "
        f"macOS needs native arm64 Python {version} alongside it; nothing needs "
        f"to be replaced. Install it with `brew install python@{version}`, or "
        "install uv and run setup again."
    )


def remediation_for_reason(reason: Mapping[str, Any]) -> str | None:
    """Return a concrete next step for a blocking setup reason."""
    code = str(reason.get("code") or "")
    detected = reason.get("detected")
    required = reason.get("required")

    managed_mps_python = code in {
        "mps_python_unverified",
        "mps_python_version_unsupported",
    } or (
        code == "python_unavailable"
        and isinstance(required, (list, tuple))
        and len(required) == 2
        and all(isinstance(item, int) for item in required)
    )
    if (
        platform.system().lower() == "darwin"
        and code in {
            "python_unavailable",
            "mps_python_unverified",
            "mps_python_version_unsupported",
        }
    ) or managed_mps_python:
        return _macos_managed_python_hint(reason)
    if code == "python_unavailable":
        detected_value = str(detected or "").replace("\\", "/")
        executable = detected_value.rsplit("/", 1)[-1] or None
        return _python_install_hint(reason, interpreter=executable)
    if code in {"mps_python_unverified", "mps_python_version_unsupported"}:
        return _python_install_hint(reason, qualifier="native arm64")
    if code in {
        "mps_architecture_unsupported",
        "mps_python_architecture_unsupported",
    }:
        return (
            "Run managed MPS setup on native arm64 Apple Silicon (not Rosetta or "
            "x86_64), or configure an external ComfyUI endpoint."
        )
    if code == "mps_host_unsupported":
        return (
            "Run managed MPS setup on macOS with Apple Silicon, or configure an "
            "external ComfyUI endpoint."
        )
    if code == "mps_macos_version_unsupported":
        version = format_value(required) if required else "14.0"
        return f"Upgrade macOS to {version} or newer."
    if code == "git_unavailable":
        return "Install git and make sure it is on PATH."
    if code == "nvidia_driver_unsupported":
        return (
            "Update the NVIDIA driver to one that supports CUDA 12 or newer (on WSL, "
            "update the Windows driver), then rerun `kiyora setup --plan`."
        )
    if code == "nvidia_driver_unknown":
        return (
            "Make `nvidia-smi` run cleanly (repair the NVIDIA driver, or remove "
            "leftover NVIDIA tools on a host without an NVIDIA GPU), then rerun "
            "`kiyora setup --plan`."
        )
    if code == "insufficient_runtime_disk":
        available = format_value(detected) if detected is not None else "unknown"
        needed = format_value(required) if required is not None else "required"
        return (
            "Free space at the managed ComfyUI runtime destination: "
            f"{available} bytes available, at least {needed} bytes required."
        )
    if code == "insufficient_destination_disk":
        target = (
            reason.get("location")
            or reason.get("path")
            or "the selected model destination"
        )
        available = format_value(detected) if detected is not None else "unknown"
        needed = format_value(required) if required is not None else "required"
        return (
            f"Free space at {target}: {available} bytes available, "
            f"at least {needed} bytes required."
        )
    if code == "insufficient_staging_disk":
        target = reason.get("location") or "the model download staging directory"
        available = format_value(detected) if detected is not None else "unknown"
        needed = format_value(required) if required is not None else "required"
        return (
            f"Free space at {target}: {available} bytes available, "
            f"at least {needed} bytes required."
        )
    if code == "destination_not_writable":
        target = reason.get("location") or "the selected model destination"
        return f"Make {target} writable, then rerun `kiyora setup --plan`."
    if code == "staging_not_writable":
        target = reason.get("location") or "the model download staging directory"
        return f"Make {target} writable, then rerun `kiyora setup --plan`."
    if code in {"runtime_destination_unavailable", "runtime_destination_not_writable"}:
        target = format_value(detected) if detected is not None else "the managed runtime directory"
        return f"Ensure the parent directory of {target} exists and is writable."
    if code == "runtime_disk_unknown":
        target = format_value(detected) if detected is not None else "the runtime destination"
        return f"Check that the filesystem holding {target} is mounted and readable."
    if code == "unmanaged_runtime_path":
        target = format_value(detected) if detected is not None else "the managed runtime path"
        return (
            f"Move or remove the existing non-Kiyora directory at {target}, "
            "or choose another Kiyora data directory."
        )
    if code == "managed_staging_unresolved":
        return (
            "Inspect and remove the stale Kiyora staging paths listed under "
            "detected, then rerun `kiyora setup --plan`."
        )
    if code == "managed_path_overlaps_adopted":
        return (
            "Use a managed runtime location that does not overlap the adopted "
            "ComfyUI filesystem root."
        )
    if code == "runtime_root_outside_data":
        return "Keep the managed runtime root beneath the Kiyora data directory."
    if code == "managed_endpoint_unsupported":
        return (
            "Configure the ComfyUI URL as a direct loopback address with no base "
            "path for the managed runtime."
        )
    if code == "external_renderer_command_configured":
        return (
            "Unset the configured external ComfyUI command to let setup install "
            "managed ComfyUI, or keep using that external renderer directly."
        )
    if code in {
        "mps_managed_process_unverified",
        "mps_external_runtime_unverified",
    }:
        return (
            "Stop the unverified renderer on that port or use the managed Kiyora "
            "runtime and rerun `kiyora setup --plan`."
        )
    if code == "mps_managed_runtime_unowned":
        return (
            "Move or remove the unowned managed runtime directory, then rerun "
            "`kiyora setup --plan`."
        )
    if code == "mps_managed_runtime_repair_required":
        return (
            "Repair or remove the managed runtime directory, then rerun "
            "`kiyora setup --plan`."
        )
    if code == "runtime_filesystem_unavailable":
        return (
            "Use a local ComfyUI runtime with verified filesystem authority, or "
            "configure an external endpoint explicitly."
        )
    if reason.get("blocking"):
        return "Resolve this requirement and rerun `kiyora setup --plan`."
    return None


def with_remediation(reason: Mapping[str, Any]) -> dict[str, Any]:
    """Copy a reason and attach actionable remediation for blocking items."""
    item = dict(reason)
    if item.get("blocking") is False:
        return item
    if not item.get("remediation"):
        remediation = remediation_for_reason(item)
        if remediation:
            item["remediation"] = remediation
    return item


def blocking_reasons(reasons: Iterable[Any]) -> list[dict[str, Any]]:
    """Return blocking reason mappings with remediation attached."""
    return [
        with_remediation(reason)
        for reason in reasons
        if isinstance(reason, Mapping) and reason.get("blocking")
    ]


def runtime_blockers(plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    # The runtime payload describes ComfyUI, which other engines do not need.
    if plan.get("selected_engine") == "stable_diffusion_cpp":
        return []
    runtime = plan.get("runtime")
    if not isinstance(runtime, Mapping) or not runtime.get("blocked"):
        return []
    return blocking_reasons(runtime.get("reasons") or [])


def llm_blockers(plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    llm = plan.get("llm")
    if not isinstance(llm, Mapping) or not llm.get("blocked"):
        return []
    return blocking_reasons(llm.get("reasons") or [])


def variant_blockers(plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    selected = {
        str(item)
        for item in (
            plan.get("requested_variant_ids")
            or plan.get("recommended")
            or []
        )
    }
    if not selected:
        return []
    hardware = plan.get("hardware")
    hardware = hardware if isinstance(hardware, Mapping) else {}
    fallback_models_root = hardware.get("models_root")
    blockers: list[dict[str, Any]] = []
    for item in plan.get("variants") or []:
        if not isinstance(item, Mapping):
            continue
        variant_id = str(item.get("variant_id") or "")
        if variant_id not in selected:
            continue
        fit = item.get("fit")
        if not isinstance(fit, Mapping):
            continue
        measured_root = item.get("models_root") or fallback_models_root
        for reason in fit.get("reasons") or []:
            if not isinstance(reason, Mapping) or not reason.get("blocking"):
                continue
            enriched = dict(reason)
            if (
                measured_root
                and reason.get("code")
                in {
                    "insufficient_destination_disk",
                    "destination_not_writable",
                }
                and not enriched.get("location")
            ):
                enriched["location"] = str(measured_root)
            enriched = with_remediation(enriched)
            enriched["variant_id"] = variant_id
            enriched["variant_name"] = item.get("name")
            blockers.append(enriched)
    return blockers


def plan_blockers(plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    return runtime_blockers(plan) + llm_blockers(plan) + variant_blockers(plan)
