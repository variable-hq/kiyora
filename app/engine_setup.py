"""Engine requirements, fit verdicts and setup selection policy.

ComfyUI and the optional stable-diffusion.cpp runtime are evaluated separately
from model variants.  Engine requirements and model requirements must both pass
before an engine receives a setup default.  The thresholds here are the pinned
values from the qualification contract and are kept in one module so the CLI,
API, setup repair and UI cannot drift apart.
"""

from __future__ import annotations

import contextlib
import copy
import re
from pathlib import Path
from typing import Any

from . import config, db, hardware
from .model_catalog import Catalog, Variant, load_catalog

COMFYUI = "comfyui"
STABLE_DIFFUSION_CPP = "stable_diffusion_cpp"
ENGINE_IDS = (COMFYUI, STABLE_DIFFUSION_CPP)
ENGINE_LABELS = {
    COMFYUI: "ComfyUI",
    STABLE_DIFFUSION_CPP: "stable-diffusion.cpp",
}
ENGINE_TOOLTIPS = {
    COMFYUI: (
        "The full node-graph engine. Runs all shipped profiles, ComfyUI custom "
        "nodes, workflow imports and remote Paid backends. Needs Python and "
        "PyTorch and a supported GPU; memory depends on the platform and starter "
        "model, for example about 12 GB RAM minimum for the CUDA image starter."
    ),
    STABLE_DIFFUSION_CPP: (
        "A lightweight native engine for lower-end and Mac machines. Runs a "
        "curated set of standard image, edit and video profiles from a single "
        "binary with much lower RAM/disk use, including CPU, hardware Vulkan and "
        "Apple Metal. Does not run ComfyUI graphs, custom nodes or workflow "
        "imports, and not every profile is available."
    ),
}

# ComfyUI's macOS minimum is an engine rule, not a catalogue variant change.
COMFYUI_MACOS_UNIFIED_MEMORY_MIN_MIB = 16 * 1024
COMFYUI_MACOS_UNIFIED_MEMORY_RECOMMENDED_MIB = 32 * 1024

# stable-diffusion.cpp engine and starter thresholds.
SDCPP_RAM_FLOOR_MIB = 4 * 1024
SDCPP_STARTER_RAM_MIN_MIB = 7_680
SDCPP_RAM_RECOMMENDED_MIB = 16 * 1024
SDCPP_MACOS_MIN_VERSION = "26.0"
SDCPP_MACOS_UNIFIED_MEMORY_MIN_MIB = 8 * 1024
SDCPP_MACOS_UNIFIED_MEMORY_COMFORTABLE_MIB = 16 * 1024
SDCPP_MACOS_UNIFIED_MEMORY_FULL_MIB = 32 * 1024
SDCPP_ENGINE_DISK_BYTES = 250 * 1024 * 1024
SDCPP_STARTER_VARIANT_IDS = ("starter-image-sdxl-4step-sdcpp",)

NO_DEFAULT_WARNING = (
    "Kiyora could not confirm that this machine meets either engine's "
    "requirements. No engine or starter model has been selected. Choose an "
    "engine and review its requirements."
)
NO_DEFAULT_LLM_WARNING = (
    "No default engine is selected; choose an engine and review its requirements."
)

_UNKNOWN_REASON_CODES = {
    "os_unknown",
    "os_version_unknown",
    "architecture_unknown",
    "runtime_unknown",
    "runtime_provisionable",
    "runtime_unverified",
    "ram_unknown",
    "vram_unknown",
    "unified_memory_unknown",
    "destination_disk_unknown",
    "staging_disk_unknown",
    "destination_writable_unknown",
    "staging_writable_unknown",
    "engine_requirements_unknown",
    "hardware_unknown",
}
_CAPACITY_CODES = {
    "primary_below_minimum_ram",
    "primary_below_minimum_vram",
    "primary_below_minimum_unified_memory",
    "sdcpp_below_minimum_ram",
    "sdcpp_starter_below_minimum_ram",
    "sdcpp_below_minimum_unified_memory",
    "comfyui_below_minimum_unified_memory",
    "insufficient_destination_disk",
    "insufficient_staging_disk",
}


def _reason(
    code: str,
    detected: Any,
    required: Any,
    blocking: bool,
    message: str,
) -> dict[str, Any]:
    return {
        "code": code,
        "detected": detected,
        "required": required,
        "blocking": blocking,
        "message": message,
    }


def _version_tuple(value: Any) -> tuple[int, ...] | None:
    if not isinstance(value, str) or not re.fullmatch(r"\d+(?:\.\d+){1,3}", value):
        return None
    return tuple(int(part) for part in value.split("."))


def _is_macos_arm64(hardware_facts: dict[str, Any]) -> bool:
    return (
        hardware_facts.get("os") == "macos"
        and hardware_facts.get("arch") == "arm64"
    )


def _unified_memory_total(hardware_facts: dict[str, Any]) -> int | None:
    total = hardware_facts.get("unified_memory_total_mib")
    if isinstance(total, int) and total > 0:
        return total
    return None


def _ram_total(hardware_facts: dict[str, Any]) -> int | None:
    total = hardware_facts.get("ram_total_mib")
    if isinstance(total, int) and total > 0:
        return total
    return None


def _format_mib(value: Any) -> str:
    if not isinstance(value, int):
        return "unknown"
    if value % 1024 == 0:
        return f"{value // 1024} GiB"
    return f"{value} MiB"


def requirements_table(engine_id: str, hardware_facts: dict[str, Any] | None = None) -> dict[str, Any]:
    """Public requirement rows with detected values for cards and CLI output."""
    facts = hardware_facts or {}
    if engine_id == COMFYUI:
        return {
            "engine": COMFYUI,
            "label": ENGINE_LABELS[COMFYUI],
            "tooltip": ENGINE_TOOLTIPS[COMFYUI],
            "rows": [
                {
                    "id": "os",
                    "label": "OS / architecture",
                    "minimum": "Linux x86_64 (CUDA 12), macOS 14+ arm64 (MPS)",
                    "detected": f"{facts.get('os') or 'unknown'} / {facts.get('arch') or 'unknown'}",
                },
                {
                    "id": "memory",
                    "label": "Memory",
                    "minimum": (
                        "Model-specific; about 12 GiB RAM for the CUDA image starter"
                    ),
                    "comfortable": "16 GiB+ or a matching starter",
                    "detected": (
                        f"{_format_mib(_unified_memory_total(facts))} unified memory"
                        if _is_macos_arm64(facts)
                        else f"{_format_mib(_ram_total(facts))} RAM"
                    ),
                },
                {
                    "id": "apple_silicon",
                    "label": "Apple Silicon unified memory",
                    "minimum": f"{COMFYUI_MACOS_UNIFIED_MEMORY_MIN_MIB // 1024} GiB",
                    "comfortable": f"{COMFYUI_MACOS_UNIFIED_MEMORY_RECOMMENDED_MIB // 1024} GiB",
                    "detected": _format_mib(_unified_memory_total(facts)),
                },
                {
                    "id": "runtime",
                    "label": "Runtime",
                    "minimum": "Python and PyTorch; managed or adopted ComfyUI runtime",
                    "detected": "available" if facts else "unknown",
                },
            ],
        }
    return {
        "engine": STABLE_DIFFUSION_CPP,
        "label": ENGINE_LABELS[STABLE_DIFFUSION_CPP],
        "tooltip": ENGINE_TOOLTIPS[STABLE_DIFFUSION_CPP],
        "rows": [
            {
                "id": "os",
                "label": "OS / architecture",
                "minimum": (
                    "Linux x86_64 (Ubuntu 24.04-compatible asset), "
                    f"macOS arm64 at or above {SDCPP_MACOS_MIN_VERSION}"
                ),
                "detected": (
                    f"{facts.get('os') or 'unknown'} "
                    f"{facts.get('os_version') or ''} / {facts.get('arch') or 'unknown'}"
                ).strip(),
            },
            {
                "id": "backend",
                "label": "Backend",
                "minimum": "CPU fallback, hardware Vulkan, or Apple Metal",
                "comfortable": "Hardware Vulkan/Metal or an adopted CUDA build",
                "detected": _describe_backend(facts),
            },
            {
                "id": "memory",
                "label": "Memory",
                "minimum": (
                    f"{SDCPP_RAM_FLOOR_MIB // 1024} GiB engine floor; "
                    f"{SDCPP_STARTER_RAM_MIN_MIB} MiB for the quantized image starter"
                ),
                "comfortable": f"{SDCPP_RAM_RECOMMENDED_MIB // 1024} GiB RAM and 4–8 GiB VRAM",
                "detected": (
                    f"{_format_mib(_unified_memory_total(facts))} unified memory"
                    if _is_macos_arm64(facts)
                    else f"{_format_mib(_ram_total(facts))} RAM"
                ),
            },
            {
                "id": "apple_silicon",
                "label": "Apple Silicon unified memory",
                "minimum": f"{SDCPP_MACOS_UNIFIED_MEMORY_MIN_MIB // 1024} GiB",
                "comfortable": f"{SDCPP_MACOS_UNIFIED_MEMORY_COMFORTABLE_MIB // 1024} GiB",
                "full_profiles": f"{SDCPP_MACOS_UNIFIED_MEMORY_FULL_MIB // 1024} GiB",
                "detected": _format_mib(_unified_memory_total(facts)),
            },
            {
                "id": "disk",
                "label": "Disk",
                "minimum": "About 250 MiB for the engine plus model bytes",
                "detected": _format_bytes((facts.get("disk") or {}).get("destination_free_bytes")),
            },
            {
                "id": "runtime",
                "label": "Runtime",
                "minimum": "Single native binary; no Python, PyTorch or CUDA toolkit",
                "detected": "available" if facts else "unknown",
            },
        ],
    }


def _format_bytes(value: Any) -> str:
    if not isinstance(value, int):
        return "unknown"
    if value >= 1024**3:
        return f"{value / (1024**3):.1f} GiB"
    if value >= 1024**2:
        return f"{value / (1024**2):.0f} MiB"
    return f"{value} bytes"


def _describe_backend(facts: dict[str, Any]) -> str:
    runtime = facts.get("runtime") or {}
    if _is_macos_arm64(facts):
        return "Apple Metal (arm64)"
    vulkan = (runtime.get("vulkan") or {}).get("state")
    cuda = (runtime.get("cuda") or {}).get("state")
    if facts.get("os") == "linux":
        if vulkan == "compatible":
            return "Hardware Vulkan"
        if facts.get("wsl") and cuda == "compatible":
            return "WSL2 + NVIDIA: adopted CUDA build or CPU"
        if vulkan in {"cpu_only", "missing"}:
            return "CPU (software Vulkan is not GPU acceleration)"
        return "CPU fallback"
    return "unknown"


def _comfyui_candidates(
    *,
    hardware_facts: dict[str, Any],
    catalog: Catalog,
) -> list[Variant]:
    candidates: list[Variant] = []
    for bundle in catalog.bundles:
        for variant in bundle.variants:
            engines = getattr(variant, "engines", None)
            if engines and COMFYUI not in engines:
                continue
            requirements = variant.requirements
            if _is_macos_arm64(hardware_facts):
                if "mps" not in requirements.backends and "metal" not in requirements.backends:
                    continue
            elif "mps" in requirements.backends:
                continue
            candidates.append(variant)
    return candidates


def _pick_variant_fit(
    hardware_facts: dict[str, Any],
    variants: list[Variant],
) -> tuple[Variant | None, dict[str, Any] | None]:
    if not variants:
        return None, None
    # Prefer catalog defaults, then declared platform-specific variants.
    ordered = sorted(
        variants,
        key=lambda item: (not item.default, item.fallback_variant_ids == (), item.id),
    )
    results: list[tuple[Variant, dict[str, Any]]] = []
    for variant in ordered:
        try:
            fit = hardware.evaluate_fit(hardware_facts, variant)
        except Exception:
            continue
        results.append((variant, fit))
        if fit.get("verdict") in {"recommended", "runs_slower"} and fit.get(
            "selected_variant_id"
        ):
            return variant, fit
    if not results:
        return None, None
    # Report the closest result: supported/exceeds_specs first.
    rank = {"exceeds_specs": 0, "unsupported": 1}
    results.sort(key=lambda item: rank.get(item[1].get("verdict"), 2))
    return results[0]


def _fit_from_reasons(
    *,
    engine: str,
    reasons: list[dict[str, Any]],
    detected: dict[str, Any],
    selected_backend: str | None,
    accelerated: bool,
    starter_variant_id: str | None = None,
    starter_fit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if any(reason.get("blocking") for reason in reasons):
        verdict = "unsupported"
    else:
        codes = {reason.get("code") for reason in reasons}
        if codes & _CAPACITY_CODES:
            verdict = "exceeds_specs"
        elif codes & _UNKNOWN_REASON_CODES:
            verdict = "unknown"
        elif reasons:
            verdict = "runs_slower"
        else:
            verdict = "recommended"
    blocked = verdict == "unsupported"
    requires_override = verdict in {"exceeds_specs", "unknown"}
    qualified = (
        verdict in {"recommended", "runs_slower"}
        and starter_variant_id is not None
        and not blocked
    )
    return {
        "id": engine,
        "label": ENGINE_LABELS[engine],
        "tooltip": ENGINE_TOOLTIPS[engine],
        "verdict": verdict,
        "fit_label": fit_label(verdict),
        "qualified": qualified,
        "selectable": not blocked,
        "blocked": blocked,
        "requires_override": requires_override,
        "has_usable_starter": starter_variant_id is not None,
        "selected_backend": selected_backend,
        "accelerated": accelerated,
        "starter_variant_id": starter_variant_id,
        "starter_fit": starter_fit,
        "reasons": reasons,
        "detected": detected,
        "requirements": requirements_table(engine),
        "override_acknowledgment": (
            "I understand this selection exceeds or could not be verified against detected specs"
            if requires_override
            else None
        ),
    }


def fit_label(verdict: str) -> str:
    return {
        "recommended": "Recommended",
        "runs_slower": "Runs slower",
        "exceeds_specs": "Exceeds detected specs",
        "unsupported": "Unsupported",
        "unknown": "Unknown",
    }.get(verdict, "Unknown")


def _evaluate_comfyui(
    hardware_facts: dict[str, Any],
    *,
    catalog: Catalog,
) -> dict[str, Any]:
    reasons: list[dict[str, Any]] = []
    os_name = hardware_facts.get("os")
    arch = hardware_facts.get("arch")
    if os_name is None:
        reasons.append(_reason(
            "os_unknown", None, ["linux", "macos"],
            False, "Operating system detection is unavailable.",
        ))
    if arch is None:
        reasons.append(_reason(
            "architecture_unknown", None, ["x86_64", "arm64"],
            False, "Architecture detection is unavailable.",
        ))
    unified = _unified_memory_total(hardware_facts)
    apple = _is_macos_arm64(hardware_facts) or (
        os_name == "macos" and arch == "arm64"
    )
    if apple:
        if unified is None:
            reasons.append(_reason(
                "unified_memory_unknown", None,
                COMFYUI_MACOS_UNIFIED_MEMORY_MIN_MIB, False,
                "Unified memory capacity is unknown; ComfyUI is not preselected.",
            ))
        elif unified < COMFYUI_MACOS_UNIFIED_MEMORY_MIN_MIB:
            reasons.append(_reason(
                "comfyui_below_minimum_unified_memory", unified,
                COMFYUI_MACOS_UNIFIED_MEMORY_MIN_MIB, False,
                "ComfyUI is below its unified-memory minimum on Apple Silicon.",
            ))
        elif unified < COMFYUI_MACOS_UNIFIED_MEMORY_RECOMMENDED_MIB:
            reasons.append(_reason(
                "unified_memory_below_recommended", unified,
                COMFYUI_MACOS_UNIFIED_MEMORY_RECOMMENDED_MIB, False,
                "Unified memory is below the recommended amount.",
            ))
    elif _ram_total(hardware_facts) is None:
        reasons.append(_reason(
            "ram_unknown", None, None, False,
            "Total RAM is unknown; ComfyUI is not preselected.",
        ))
    fit_facts = hardware_facts
    if apple:
        fit_facts = copy.deepcopy(hardware_facts)
        runtime = dict(fit_facts.get("runtime") or {})
        mps = dict(runtime.get("mps") or {})
        mps.update({
            "runtime_id": "macos-arm64-mps",
            "state": "verified_mps",
            "quality": mps.get("quality"),
            "completion_ready": True,
            "endpoint": {**(mps.get("endpoint") or {}), "ready": True},
            "profile_ready": True,
        })
        runtime["mps"] = mps
        fit_facts["runtime"] = runtime
    candidates = _comfyui_candidates(hardware_facts=fit_facts, catalog=catalog)
    variant, fit = _pick_variant_fit(fit_facts, candidates)
    selected_variant_id = None
    if fit is not None:
        variant_reasons = list(fit.get("reasons") or [])
        # Avoid duplicating unknown/engine reasons already recorded.
        existing = {reason["code"] for reason in reasons}
        reasons.extend(
            reason for reason in variant_reasons
            if reason.get("code") not in existing
            and reason.get("code") != "profile_gate_pending"
        )
        if fit.get("verdict") in {"recommended", "runs_slower"}:
            selected_variant_id = str(
                fit.get("selected_variant_id") or (variant.id if variant else "")
            ) or None
    else:
        reasons.append(_reason(
            "no_starter_variant", None, "ComfyUI starter model", False,
            "No compatible ComfyUI starter model was found in the catalog.",
        ))
    # Unknown detection must never count as passing. ComfyUI's existing fit
    # returns exceeds_specs for unknown runtime/RAM; surface it as a blocker to
    # preselection here without turning it into a hard unsupported state.
    if selected_variant_id is not None:
        critical_unknown = any(
            reason.get("code") in {"os_unknown", "architecture_unknown", "ram_unknown",
                                   "unified_memory_unknown"}
            for reason in reasons
        )
        if critical_unknown:
            # The variant may have passed because it ignored a missing engine
            # fact; do not preselect on unreliable detection.
            selected_variant_id = None
    backend = None
    if selected_variant_id:
        found = catalog.variant(selected_variant_id)
        if found and fit:
            req_backends = found[1].requirements.backends
            if apple and ("mps" in req_backends or "metal" in req_backends):
                backend = "mps"
            elif "cuda" in req_backends:
                backend = "cuda"
            elif "rocm" in req_backends:
                backend = "rocm"
            elif "vulkan" in req_backends:
                backend = "vulkan"
            else:
                backend = "cpu"
    result = _fit_from_reasons(
        engine=COMFYUI,
        reasons=reasons,
        detected={
            "os": os_name,
            "os_version": hardware_facts.get("os_version"),
            "arch": arch,
            "ram_total_mib": _ram_total(hardware_facts),
            "unified_memory_total_mib": unified,
            "runtime": _describe_backend(hardware_facts),
        },
        selected_backend=backend,
        accelerated=backend not in {None, "cpu"},
        starter_variant_id=selected_variant_id,
        starter_fit=fit,
    )
    result["requirements"] = requirements_table(COMFYUI, hardware_facts)
    return result


def _evaluate_sdcpp(
    hardware_facts: dict[str, Any],
    *,
    catalog: Catalog,
    adopted_path: str | Path | None = None,
    adopted_backend: str | None = None,
) -> dict[str, Any]:
    reasons: list[dict[str, Any]] = []
    os_name = hardware_facts.get("os")
    arch = hardware_facts.get("arch")
    os_version = hardware_facts.get("os_version")
    apple = _is_macos_arm64(hardware_facts)
    adopted = bool(str(adopted_path or "").strip())
    selected_backend: str | None = None
    accelerated = False

    if os_name is None:
        reasons.append(_reason(
            "os_unknown", None, ["linux", "macos"],
            False, "Operating system detection is unavailable.",
        ))
    elif os_name not in {"linux", "macos"}:
        reasons.append(_reason(
            "unsupported_os", os_name, ["linux", "macos"], True,
            "stable-diffusion.cpp managed install supports Linux and macOS.",
        ))
    if arch is None:
        reasons.append(_reason(
            "architecture_unknown", None, ["x86_64", "arm64"],
            False, "Architecture detection is unavailable.",
        ))
    elif (os_name == "linux" and arch != "x86_64") or (
        os_name == "macos" and arch != "arm64"
    ):
        reasons.append(_reason(
            "unsupported_architecture", arch,
            ["x86_64"] if os_name == "linux" else ["arm64"], True,
            "This architecture is not supported by the managed asset.",
        ))

    if apple:
        parsed = _version_tuple(os_version)
        if parsed is None:
            if not adopted:
                reasons.append(_reason(
                    "os_version_unknown", os_version, SDCPP_MACOS_MIN_VERSION,
                    False, "macOS version is unknown; the pinned asset cannot be verified.",
                ))
        elif parsed < _version_tuple(SDCPP_MACOS_MIN_VERSION):
            if not adopted:
                reasons.append(_reason(
                    "unsupported_os_version", os_version, SDCPP_MACOS_MIN_VERSION,
                    True,
                    "The pinned stable-diffusion.cpp asset requires macOS "
                    f"{SDCPP_MACOS_MIN_VERSION} or newer.",
                ))
            else:
                reasons.append(_reason(
                    "adopted_build_unverified_os", os_version, SDCPP_MACOS_MIN_VERSION,
                    False,
                    "The adopted build is below the pinned asset's macOS floor; "
                    "compatibility must be verified.",
                ))
        selected_backend = "metal" if not any(r["blocking"] for r in reasons) else None
        accelerated = selected_backend == "metal"
        if adopted and adopted_backend:
            selected_backend = adopted_backend
            accelerated = adopted_backend in {"metal", "vulkan", "cuda", "rocm"}
    elif os_name == "linux" and arch == "x86_64":
        runtime = hardware_facts.get("runtime") or {}
        vulkan_state = (runtime.get("vulkan") or {}).get("state")
        cuda_state = (runtime.get("cuda") or {}).get("state")
        if adopted and adopted_backend in {"cuda", "vulkan", "cpu", "rocm"}:
            selected_backend = adopted_backend
            accelerated = adopted_backend in {"cuda", "vulkan", "rocm"}
        elif vulkan_state == "compatible":
            selected_backend = "vulkan"
            accelerated = True
        else:
            selected_backend = "cpu"
            if vulkan_state == "cpu_only":
                reasons.append(_reason(
                    "software_vulkan_as_cpu", "llvmpipe/software Vulkan", "hardware Vulkan",
                    False,
                    "Only a software Vulkan renderer was detected; stable-diffusion.cpp "
                    "will run on CPU, not GPU acceleration.",
                ))
            if cuda_state == "compatible":
                reasons.append(_reason(
                    "cuda_requires_adopted_build", "NVIDIA GPU", "adopted CUDA build",
                    False,
                    "No managed Linux CUDA asset is pinned; use an adopted CUDA "
                    "build for GPU acceleration or run on CPU.",
                ))

    unified = _unified_memory_total(hardware_facts)
    ram = _ram_total(hardware_facts)
    if apple:
        if unified is None:
            reasons.append(_reason(
                "unified_memory_unknown", None,
                SDCPP_MACOS_UNIFIED_MEMORY_MIN_MIB, False,
                "Unified memory capacity is unknown; stable-diffusion.cpp is not preselected.",
            ))
        elif unified < SDCPP_MACOS_UNIFIED_MEMORY_MIN_MIB:
            reasons.append(_reason(
                "sdcpp_below_minimum_unified_memory", unified,
                SDCPP_MACOS_UNIFIED_MEMORY_MIN_MIB, False,
                "stable-diffusion.cpp is below minimum unified memory for Metal.",
            ))
        elif unified < SDCPP_MACOS_UNIFIED_MEMORY_COMFORTABLE_MIB:
            reasons.append(_reason(
                "unified_memory_below_comfortable", unified,
                SDCPP_MACOS_UNIFIED_MEMORY_COMFORTABLE_MIB, False,
                "Unified memory meets the minimum but not the comfortable image target.",
            ))
    else:
        if ram is None:
            reasons.append(_reason(
                "ram_unknown", None, SDCPP_STARTER_RAM_MIN_MIB, False,
                "Total RAM is unknown; stable-diffusion.cpp is not preselected.",
            ))
        elif ram < SDCPP_RAM_FLOOR_MIB:
            reasons.append(_reason(
                "sdcpp_below_minimum_ram", ram, SDCPP_RAM_FLOOR_MIB, False,
                "Memory is below the stable-diffusion.cpp engine floor.",
            ))
        elif ram < SDCPP_STARTER_RAM_MIN_MIB:
            reasons.append(_reason(
                "sdcpp_starter_below_minimum_ram", ram, SDCPP_STARTER_RAM_MIN_MIB, False,
                "Memory is below the quantized image starter minimum.",
            ))
        elif ram < SDCPP_RAM_RECOMMENDED_MIB:
            reasons.append(_reason(
                "sdcpp_ram_below_comfortable", ram, SDCPP_RAM_RECOMMENDED_MIB, False,
                "Memory meets the starter minimum but not the comfortable target.",
            ))

    disk = hardware_facts.get("disk")
    if isinstance(disk, dict):
        writable = disk.get("destination_writable")
        free = disk.get("destination_free_bytes")
        if writable is False:
            reasons.append(_reason(
                "destination_not_writable", False, True, True,
                "The destination cannot be written.",
            ))
        if isinstance(free, int) and free < SDCPP_ENGINE_DISK_BYTES:
            reasons.append(_reason(
                "insufficient_destination_disk", free, SDCPP_ENGINE_DISK_BYTES, True,
                "The stable-diffusion.cpp runtime does not fit on the destination.",
            ))
        elif free is None:
            reasons.append(_reason(
                "destination_disk_unknown", None, SDCPP_ENGINE_DISK_BYTES, False,
                "Destination free space is unknown; recheck before installation.",
            ))

    # Evaluate the engine-specific starter variant when present.
    starter_variant = None
    for variant_id in SDCPP_STARTER_VARIANT_IDS:
        found = catalog.variant(variant_id)
        if found is not None:
            starter_variant = found[1]
            break
    if starter_variant is None:
        for bundle in catalog.bundles:
            for variant in bundle.variants:
                engines = getattr(variant, "engines", None)
                if engines and STABLE_DIFFUSION_CPP in engines:
                    starter_variant = variant
                    break
            if starter_variant is not None:
                break
    starter_fit: dict[str, Any] | None = None
    starter_id: str | None = None
    if starter_variant is not None:
        starter_hardware = dict(hardware_facts)
        starter_runtime = dict(starter_hardware.get("runtime") or {})
        if apple:
            if _ram_total(starter_hardware) is None and unified is not None:
                starter_hardware["ram_total_mib"] = unified
            if _unified_memory_total(starter_hardware) is None:
                starter_hardware["unified_memory_total_mib"] = ram
            starter_runtime["metal"] = {
                **(starter_runtime.get("metal") or {}),
                "state": "compatible",
            }
        else:
            starter_runtime.setdefault("cpu", {"state": "compatible"})
        starter_hardware["runtime"] = starter_runtime
        try:
            starter_fit = hardware.evaluate_fit(starter_hardware, starter_variant)
        except Exception:
            starter_fit = None
        existing = {reason["code"] for reason in reasons}
        if starter_fit is not None:
            for reason in starter_fit.get("reasons") or []:
                if reason.get("code") not in existing:
                    reasons.append(reason)
                    existing.add(reason.get("code"))
            if starter_fit.get("verdict") in {"recommended", "runs_slower"} and starter_fit.get(
                "selected_variant_id"
            ):
                starter_id = str(starter_fit.get("selected_variant_id"))
    else:
        reasons.append(_reason(
            "no_starter_variant", None, "stable-diffusion.cpp starter model", False,
            "No stable-diffusion.cpp starter model was found in the catalog.",
        ))

    # Unsupported OS versions and architectures also make the engine unusable,
    # even if a variant's fit only looked at model memory.
    engine_unknown = any(
        reason.get("code") in _UNKNOWN_REASON_CODES for reason in reasons
    )
    result = _fit_from_reasons(
        engine=STABLE_DIFFUSION_CPP,
        reasons=reasons,
        detected={
            "os": os_name,
            "os_version": os_version,
            "arch": arch,
            "ram_total_mib": ram,
            "unified_memory_total_mib": unified,
            "runtime": _describe_backend(hardware_facts),
            "wsl": bool(hardware_facts.get("wsl")),
        },
        selected_backend=selected_backend,
        accelerated=accelerated,
        starter_variant_id=starter_id,
        starter_fit=starter_fit,
    )
    if engine_unknown and result["verdict"] not in {"unsupported", "exceeds_specs"}:
        result["verdict"] = "unknown"
        result["fit_label"] = fit_label("unknown")
        result["requires_override"] = True
        result["qualified"] = False
        result["override_acknowledgment"] = (
            "I understand this selection exceeds or could not be verified against detected specs"
        )
    result["requirements"] = requirements_table(STABLE_DIFFUSION_CPP, hardware_facts)
    return result


def evaluate_engines(
    hardware_facts: dict[str, Any],
    *,
    catalog: Catalog | None = None,
    adopted_paths: dict[str, str | Path] | None = None,
    adopted_backends: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Evaluate both local engines and apply the setup selection policy."""
    loaded = catalog or load_catalog()
    adopted = adopted_paths or {}
    backends = adopted_backends or {}
    comfy = _evaluate_comfyui(hardware_facts, catalog=loaded)
    sdcpp = _evaluate_sdcpp(
        hardware_facts,
        catalog=loaded,
        adopted_path=adopted.get(STABLE_DIFFUSION_CPP),
        adopted_backend=backends.get(STABLE_DIFFUSION_CPP),
    )

    suggested: str | None
    if comfy["qualified"]:
        suggested = COMFYUI
    elif sdcpp["qualified"]:
        suggested = STABLE_DIFFUSION_CPP
    else:
        suggested = None
    warning = NO_DEFAULT_WARNING if suggested is None else None
    compatible = [
        engine_id for engine_id, fit in ((COMFYUI, comfy), (STABLE_DIFFUSION_CPP, sdcpp))
        if fit["selectable"]
    ]
    return {
        "engines": {
            COMFYUI: comfy,
            STABLE_DIFFUSION_CPP: sdcpp,
        },
        "suggested": suggested,
        "default_engine": suggested,
        "compatible_engines": compatible,
        "no_default_warning": warning,
        "warning": warning,
        "detection_reliable": all(
            fit["verdict"] != "unknown"
            for fit in (comfy, sdcpp)
        ),
        "selected_engine": None,
        "engine_path": None,
    }


def engine_plan(
    hardware_facts: dict[str, Any],
    *,
    catalog: Catalog | None = None,
    adopted_paths: dict[str, str | Path] | None = None,
    adopted_backends: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Full public plan used by setup, setup repair, API and CLI."""
    plan = evaluate_engines(
        hardware_facts,
        catalog=catalog,
        adopted_paths=adopted_paths,
        adopted_backends=adopted_backends,
    )
    active = active_engine()
    explicit = explicit_engine_selection()
    plan["active_engine"] = active
    plan["selected_engine"] = explicit or plan.get("suggested")
    plan["config_engine"] = config.ENGINE
    return plan


def variant_engines(variant: Variant) -> tuple[str, ...]:
    """Engines a model variant supports; an undeclared variant is ComfyUI only."""
    return tuple(variant.engines) or (COMFYUI,)


def explicit_engine_selection(
    settings: dict[str, str] | None = None,
) -> str | None:
    """Return an explicitly configured or stored engine, if any."""
    configured = str(getattr(config, "ENGINE", "auto") or "auto").strip().lower()
    if configured in ENGINE_IDS:
        return configured
    values = settings if settings is not None else _safe_settings()
    stored = str(values.get("engine") or "").strip().lower()
    if stored in ENGINE_IDS:
        return stored
    return None


def active_engine(settings: dict[str, str] | None = None) -> str:
    """The local engine jobs should use.

    Explicit configuration wins, then the stored user selection.  When no
    selection has been stored, ComfyUI is kept as the backward-compatible local
    engine; setup still suggests stable-diffusion.cpp on hosts where ComfyUI
    does not qualify and the user confirms it there.
    """
    return explicit_engine_selection(settings) or COMFYUI


def _safe_settings() -> dict[str, str]:
    try:
        return db.all_settings()
    except Exception:
        return {}


def stored_engine_path(engine_id: str, settings: dict[str, str] | None = None) -> str | None:
    values = settings if settings is not None else _safe_settings()
    key = f"engine_path_{engine_id}"
    value = str(values.get(key) or "").strip()
    return value or None


def stored_adopted_paths(settings: dict[str, str] | None = None) -> dict[str, str]:
    values = settings if settings is not None else _safe_settings()
    result: dict[str, str] = {}
    for engine_id in ENGINE_IDS:
        value = stored_engine_path(engine_id, values)
        if value:
            result[engine_id] = value
    return result


def stored_adopted_backends(settings: dict[str, str] | None = None) -> dict[str, str]:
    values = settings if settings is not None else _safe_settings()
    result: dict[str, str] = {}
    for engine_id in ENGINE_IDS:
        value = str(values.get(f"engine_backend_{engine_id}") or "").strip().lower()
        if value:
            result[engine_id] = value
    return result


def set_engine_selection(
    engine_id: str,
    *,
    path: str | None = None,
    backend: str | None = None,
    settings: dict[str, str] | None = None,
) -> dict[str, Any]:
    if engine_id not in ENGINE_IDS:
        raise ValueError(f"Unknown engine: {engine_id}")
    updates: dict[str, str] = {"engine": engine_id}
    if path is not None:
        updates[f"engine_path_{engine_id}"] = str(path).strip()
    if backend is not None:
        updates[f"engine_backend_{engine_id}"] = str(backend).strip().lower()
    if settings is not None:
        settings.update(updates)
    else:
        # Setup planning also runs in read-only or pre-database contexts.
        with contextlib.suppress(Exception):
            db.set_settings(updates)
    return {"engine": engine_id, "path": path, "backend": backend}


def config_engine_override() -> bool:
    return str(getattr(config, "ENGINE", "auto") or "auto").strip().lower() in ENGINE_IDS


__all__ = [
    "COMFYUI",
    "COMFYUI_MACOS_UNIFIED_MEMORY_MIN_MIB",
    "COMFYUI_MACOS_UNIFIED_MEMORY_RECOMMENDED_MIB",
    "ENGINE_IDS",
    "ENGINE_LABELS",
    "ENGINE_TOOLTIPS",
    "NO_DEFAULT_WARNING",
    "SDCPP_ENGINE_DISK_BYTES",
    "SDCPP_MACOS_MIN_VERSION",
    "SDCPP_MACOS_UNIFIED_MEMORY_COMFORTABLE_MIB",
    "SDCPP_MACOS_UNIFIED_MEMORY_FULL_MIB",
    "SDCPP_MACOS_UNIFIED_MEMORY_MIN_MIB",
    "SDCPP_RAM_FLOOR_MIB",
    "SDCPP_RAM_RECOMMENDED_MIB",
    "SDCPP_STARTER_RAM_MIN_MIB",
    "SDCPP_STARTER_VARIANT_IDS",
    "STABLE_DIFFUSION_CPP",
    "active_engine",
    "config_engine_override",
    "engine_plan",
    "evaluate_engines",
    "explicit_engine_selection",
    "fit_label",
    "requirements_table",
    "set_engine_selection",
    "stored_adopted_backends",
    "stored_adopted_paths",
    "stored_engine_path",
]
