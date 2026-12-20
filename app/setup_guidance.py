"""Actionable guidance for blocked Kiyora setup plans."""

from __future__ import annotations

import json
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


def remediation_for_reason(reason: Mapping[str, Any]) -> str | None:
    """Return a concrete next step for a blocking setup reason."""
    code = str(reason.get("code") or "")
    detected = reason.get("detected")
    required = reason.get("required")

    if code == "python_unavailable":
        executable = format_value(detected) if detected else "python"
        return (
            f"Install Python and make sure `{executable}` is on PATH "
            "(on macOS with Homebrew: `brew install python@3.12`)."
        )
    if code in {"mps_python_unverified", "mps_python_version_unsupported"}:
        version = format_value(required) if required else "required"
        return (
            f"Install a native arm64 Python {version} interpreter on PATH "
            "so the managed runtime can verify MPS support "
            "(on macOS with Homebrew: `brew install python@3.12`)."
        )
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
    if code == "insufficient_runtime_disk":
        target = format_value(detected) if detected is not None else "the managed runtime destination"
        needed = format_value(required) if required is not None else "the required"
        return f"Free space at {target} so at least {needed} bytes are available."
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
    runtime = plan.get("runtime")
    if not isinstance(runtime, Mapping) or not runtime.get("blocked"):
        return []
    return blocking_reasons(runtime.get("reasons") or [])


def llm_blockers(plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    llm = plan.get("llm")
    if not isinstance(llm, Mapping) or not llm.get("blocked"):
        return []
    return blocking_reasons(llm.get("reasons") or [])


def plan_blockers(plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    return runtime_blockers(plan) + llm_blockers(plan)
