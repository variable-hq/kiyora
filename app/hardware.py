from __future__ import annotations

import ctypes
import os
import platform
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from . import config, rating_policy, sysmon
from .model_catalog import Catalog, Variant, load_catalog

HardwareFacts = dict[str, Any]
FitResult = dict[str, Any]

# 16-bit weights can occupy about twice their file size in RAM when run on the CPU.
CPU_WEIGHT_RAM_FACTOR = 2
CPU_RAM_HEADROOM_MIB = 4096
# Drivers report slightly less than a card's nominal size (8 GB shows as 8188 MiB).
VRAM_REPORTING_TOLERANCE_MIB = 256


def _nearest_existing(path: Path) -> Path | None:
    candidate = path.expanduser().resolve()
    while not candidate.exists():
        if candidate == candidate.parent:
            return None
        candidate = candidate.parent
    return candidate


def _path_facts(path: Path) -> dict[str, Any]:
    destination = path.expanduser().resolve()
    existing = _nearest_existing(destination)
    directory = bool(existing and existing.is_dir())
    usage = sysmon.disk_snapshot(existing) if directory else None
    writable = (
        os.access(existing, os.W_OK | os.X_OK)
        if directory
        else False
        if existing is not None
        else None
    )
    return {
        "destination_free_bytes": usage["free_bytes"] if usage else None,
        "destination_writable": writable,
    }


def _windows_memory_snapshot() -> dict[str, int] | None:
    if os.name != "nt":
        return None

    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("length", ctypes.c_ulong),
            ("memory_load", ctypes.c_ulong),
            ("total_physical", ctypes.c_ulonglong),
            ("available_physical", ctypes.c_ulonglong),
            ("total_page_file", ctypes.c_ulonglong),
            ("available_page_file", ctypes.c_ulonglong),
            ("total_virtual", ctypes.c_ulonglong),
            ("available_virtual", ctypes.c_ulonglong),
            ("available_extended_virtual", ctypes.c_ulonglong),
        ]

    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    try:
        kernel32 = ctypes.WinDLL("kernel32")  # type: ignore[attr-defined]
        if not kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None
    except (AttributeError, OSError):
        return None
    return {
        "total_mb": status.total_physical // (1024 * 1024),
        "available_mb": status.available_physical // (1024 * 1024),
    }


def _memory_probe() -> dict[str, int | None]:
    if os.name == "nt":
        windows = _windows_memory_snapshot()
        if windows is not None:
            return windows
    if platform.system().lower() == "darwin":
        native = _macos_memory_snapshot()
        return {
            "total_mb": native,
            "available_mb": None,
        }
    sampled = sysmon.memory_snapshot()
    total = sampled.get("total_mb")
    available = sampled.get("available_mb")
    observed_total = total if isinstance(total, int) and total > 0 else None
    return {
        "total_mb": observed_total,
        "available_mb": (
            available
            if observed_total is not None and isinstance(available, int)
            else None
        ),
    }


def _macos_memory_snapshot() -> int | None:
    command = "sysctl"
    if not shutil.which(command):
        return None
    try:
        result = subprocess.run(
            [command, "-n", "hw.memsize"],
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    raw = result.stdout.strip()
    if result.returncode != 0 or not raw.isdigit():
        return None
    byte_count = int(raw)
    if byte_count <= 0:
        return None
    return byte_count // (1024 * 1024)


def _mps_runtime() -> dict[str, Any]:
    """Report MPS as unverified; model setup verifies it through the runtime plan."""
    return {
        "runtime_id": "macos-arm64-mps",
        "state": "unknown",
        "version": None,
        "device": None,
        "endpoint": {"ready": False},
        "completion_ready": False,
        "profile_ready": False,
    }


def _cuda_runtime() -> dict[str, Any]:
    gpu = sysmon.gpu_snapshot()
    inventory = gpu or {}
    total = inventory.get("vram_total_mb")
    used = inventory.get("vram_used_mb")
    state = "unknown"
    version = None
    if shutil.which("nvidia-smi"):
        try:
            result = subprocess.run(
                ["nvidia-smi", "-q", "-x"],
                capture_output=True,
                text=True,
                timeout=3,
            )
        except (OSError, subprocess.SubprocessError):
            result = None
        if result is not None:
            output = f"{result.stdout}\n{result.stderr}".lower()
            count_match = re.search(
                r"<attached_gpus>\s*(\d+)\s*</attached_gpus>",
                output,
            )
            version_match = re.search(
                r"<cuda_version>\s*([^<\s]+)\s*</cuda_version>",
                output,
            )
            attached_count = int(count_match.group(1)) if count_match else None
            cuda_version = version_match.group(1) if version_match else None
            if (
                result.returncode == 0
                and attached_count is not None
                and attached_count > 0
                and cuda_version is not None
                and re.fullmatch(r"\d+(?:\.\d+)*", cuda_version)
            ):
                state = "compatible"
                version = cuda_version
            elif attached_count == 0 or any(
                marker in output for marker in (
                    "no devices were found",
                    "no supported devices",
                    "no attached gpus",
                )
            ):
                state = "missing"
    return {
        "state": state,
        "version": version,
        "gpu_name": inventory.get("name"),
        "vram_total_mib": total,
        "vram_free_mib": total - used if isinstance(total, int) and isinstance(used, int) else None,
    }


class NvidiaDriverUnreadable(RuntimeError):
    """nvidia-smi is installed but did not report the driver's CUDA version."""


def nvidia_driver_cuda_version() -> str | None:
    """CUDA version the NVIDIA driver supports, or None without an NVIDIA GPU."""
    if not shutil.which("nvidia-smi"):
        return None
    runtime = _cuda_runtime()
    if runtime["state"] == "unknown":
        raise NvidiaDriverUnreadable(
            "nvidia-smi did not report the driver's CUDA version. Check that "
            "`nvidia-smi` runs cleanly, then retry."
        )
    return runtime["version"]


def _rocm_runtime() -> dict[str, Any]:
    command = "rocm-smi"
    if not shutil.which(command):
        return {"state": "unknown", "version": None}
    try:
        result = subprocess.run(
            [command, "--showproductname", "--showdriverversion"],
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return {"state": "unknown", "version": None}
    output = f"{result.stdout}\n{result.stderr}"
    lowered = output.lower()
    if result.returncode != 0 or not any(
        marker in lowered for marker in ("gpu", "card", "device")
    ):
        return {"state": "unknown", "version": None}
    if "no device" in lowered or "no gpu" in lowered:
        return {"state": "missing", "version": None}
    match = re.search(r"(?:driver version|driver_version)\s*[:=]\s*([^\s,]+)", output, re.I)
    if not match:
        return {"state": "unknown", "version": None}
    return {
        "state": "compatible",
        "version": match.group(1),
        "gpu_name": next(
            (line.split(":", 1)[-1].strip() for line in output.splitlines()
             if "card series" in line.lower() or "gpu" in line.lower()),
            None,
        ),
        "vram_total_mib": None,
        "vram_free_mib": None,
    }


_SOFTWARE_VULKAN_MARKERS = (
    "llvmpipe",
    "lavapipe",
    "swiftshader",
    "software rasterizer",
    "physical_device_type_cpu",
)
_HARDWARE_VULKAN_MARKERS = (
    "physical_device_type_discrete_gpu",
    "physical_device_type_integrated_gpu",
    "physical_device_type_virtual_gpu",
)


def _vulkan_runtime() -> dict[str, Any]:
    command = "vulkaninfo"
    if not shutil.which(command):
        return {"state": "unknown", "version": None}
    try:
        result = subprocess.run(
            [command, "--summary"],
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return {"state": "unknown", "version": None}
    output = f"{result.stdout}\n{result.stderr}"
    lowered = output.lower()
    match = re.search(r"vulkan instance version:\s*([^\s]+)", output, re.I)
    version = match.group(1) if match else None
    software = any(marker in lowered for marker in _SOFTWARE_VULKAN_MARKERS)
    hardware = any(marker in lowered for marker in _HARDWARE_VULKAN_MARKERS)
    if software and not hardware:
        return {"state": "cpu_only", "version": version}
    if result.returncode == 0 and "devices:" in lowered and any(
        marker in lowered for marker in ("gpu", "device name")
    ):
        return {"state": "compatible", "version": version}
    if "no vulkan devices" in lowered or "failed to find a vulkan icd" in lowered:
        return {"state": "missing", "version": None}
    return {"state": "unknown", "version": None}


def _is_wsl() -> bool:
    if os.getenv("WSL_DISTRO_NAME") or os.getenv("WSL_INTEROP"):
        return True
    if platform.system().lower() != "linux":
        return False
    try:
        version = Path("/proc/version").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return "microsoft" in version.lower() or "wsl" in version.lower()


def probe_hardware(
    *,
    models_root: str | Path | None = None,
    staging_root: str | Path | None = None,
) -> HardwareFacts:
    """Collect host facts without changing model, service or installer state."""
    destination = Path(models_root) if models_root is not None else config.MODELS_DIR
    staging = Path(staging_root) if staging_root is not None else config.CACHE_DIR
    ram = _memory_probe()
    cuda = _cuda_runtime()
    rocm = _rocm_runtime()
    os_name = platform.system().lower()
    if os_name == "darwin":
        os_name = "macos"
    arch = platform.machine().lower()
    if arch in {"amd64"}:
        arch = "x86_64"
    elif arch in {"aarch64"}:
        arch = "arm64"
    destination_facts = _path_facts(destination)
    staging_facts = _path_facts(staging)
    os_version = platform.mac_ver()[0] or None if os_name == "macos" else None
    apple_unified_memory = os_name == "macos" and arch == "arm64"
    mps = _mps_runtime()
    metal = (
        {**mps, "runtime_id": "macos-arm64-metal"}
        if apple_unified_memory
        else {"state": "missing", "version": None}
    )
    return {
        "os": os_name,
        "os_version": os_version,
        "arch": arch,
        "wsl": _is_wsl(),
        "runtime": {
            "cuda": cuda,
            "rocm": rocm,
            "vulkan": _vulkan_runtime(),
            "mps": mps,
            "metal": metal,
            "cpu": {"state": "compatible"},
        },
        "ram_total_mib": ram.get("total_mb"),
        "ram_available_mib": ram.get("available_mb"),
        "unified_memory_total_mib": (
            ram.get("total_mb") if apple_unified_memory else None
        ),
        "unified_memory_available_mib": (
            ram.get("available_mb") if apple_unified_memory else None
        ),
        "disk": {
            **destination_facts,
            "staging_free_bytes": staging_facts["destination_free_bytes"],
            "staging_writable": staging_facts["destination_writable"],
        },
        "models_root": str(destination),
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


def _version_tuple(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in value.split("."))


def _variant_result(
    hardware: HardwareFacts,
    variant: Variant,
) -> dict[str, Any]:
    requirements = variant.requirements
    reasons: list[dict[str, Any]] = []
    os_name = hardware.get("os")
    os_version = hardware.get("os_version")
    arch = hardware.get("arch")
    runtime = hardware.get("runtime") or {}
    ram_total = hardware.get("ram_total_mib")
    ram_available = hardware.get("ram_available_mib")
    disk = hardware.get("disk") or {}
    backend_states = {
        backend: (runtime.get(backend) or {}).get("state", "unknown")
        for backend in requirements.backends
    }
    supported = []
    for name, state in backend_states.items():
        facts = runtime.get(name) or {}
        if name == "mps":
            endpoint = facts.get("endpoint") or {}
            if (
                (
                    state == "verified_mps"
                    and facts.get("runtime_id") == "macos-arm64-mps"
                    and facts.get("completion_ready") is True
                    and endpoint.get("ready") is True
                )
                or (
                    state == "provisionable"
                    and facts.get("setup_provisionable") is True
                )
            ):
                supported.append(name)
        elif state == "compatible":
            supported.append(name)
    missing = [
        name
        for name, state in backend_states.items()
        if state in {"missing", "incompatible", "blocked"}
    ]

    if os_name is not None and os_name not in requirements.os:
        reasons.append(_reason(
            "unsupported_os",
            os_name,
            list(requirements.os),
            True,
            "This operating system is not supported by the variant.",
        ))
    elif os_name is None:
        reasons.append(_reason(
            "os_unknown",
            None,
            list(requirements.os),
            False,
            "Operating system compatibility is unknown; the variant is not preselected.",
        ))
    if requirements.os_min_version is not None:
        if (
            isinstance(os_version, str)
            and re.fullmatch(r"\d+(?:\.\d+){1,3}", os_version)
            and _version_tuple(os_version) < _version_tuple(requirements.os_min_version)
        ):
            reasons.append(_reason(
                "unsupported_os_version",
                os_version,
                requirements.os_min_version,
                True,
                "This operating system version is not supported by the variant.",
            ))
        elif (
            os_version is None
            or not isinstance(os_version, str)
            or not re.fullmatch(r"\d+(?:\.\d+){1,3}", os_version)
        ):
            reasons.append(_reason(
                "os_version_unknown",
                None,
                requirements.os_min_version,
                False,
                "Operating system version compatibility is unknown; the variant is not preselected.",
            ))
    if arch is not None and arch not in requirements.architectures:
        reasons.append(_reason(
            "unsupported_architecture",
            arch,
            list(requirements.architectures),
            True,
            "This architecture is not supported by the variant.",
        ))
    elif arch is None:
        reasons.append(_reason(
            "architecture_unknown",
            None,
            list(requirements.architectures),
            False,
            "Architecture compatibility is unknown; the variant is not preselected.",
        ))
    provisionable = [
        name
        for name, state in backend_states.items()
        if state == "provisionable"
    ]
    incomplete_mps = [
        name
        for name, state in backend_states.items()
        if name == "mps" and state == "verified_mps" and name not in supported
    ]
    if (
        "mps" in requirements.backends
        and (runtime.get("mps") or {}).get("profile_ready") is not True
        and (runtime.get("mps") or {}).get("setup_provisionable") is not True
    ):
        reasons.append(_reason(
            "profile_gate_pending",
            False,
            True,
            True,
            "The Apple Silicon profile is staged until the integrated selection gate is ready.",
        ))
    if not supported and len(missing) == len(backend_states):
        reasons.append(_reason(
            "no_compatible_backend",
            "none",
            list(requirements.backends),
            True,
            "No compatible backend is available.",
        ))
    elif not supported and provisionable:
        required = (
            provisionable[0] if len(provisionable) == 1 else list(provisionable)
        )
        reasons.append(_reason(
            "runtime_provisionable",
            "provisionable",
            required,
            False,
            "The runtime can be provisioned but has not passed verification.",
        ))
    elif not supported and incomplete_mps:
        required = incomplete_mps[0] if len(incomplete_mps) == 1 else list(incomplete_mps)
        reasons.append(_reason(
            "runtime_unverified",
            "verified_mps",
            required,
            False,
            "MPS runtime verification is incomplete; endpoint completion is required.",
        ))
    elif not supported:
        reasons.append(_reason(
            "runtime_unknown",
            None,
            requirements.backends[0] if len(requirements.backends) == 1 else list(
                requirements.backends
            ),
            False,
            "Runtime compatibility is unknown; the variant is not preselected.",
        ))

    vram_total: int | None = None
    vram_free: int | None = None
    for backend in supported:
        facts = runtime.get(backend) or {}
        total = facts.get("vram_total_mib")
        free = facts.get("vram_free_mib")
        if isinstance(total, int):
            vram_total = max(vram_total or 0, total)
        if isinstance(free, int):
            vram_free = max(vram_free or 0, free)

    if requirements.vram_min_mib is not None and "cpu" not in supported:
        if vram_total is None:
            if not any(
                reason["code"] in {"runtime_unknown", "no_compatible_backend"}
                for reason in reasons
            ):
                reasons.append(_reason(
                    "vram_unknown",
                    None,
                    requirements.vram_min_mib,
                    False,
                    "VRAM capacity is unknown; the variant is not preselected.",
                ))
        elif vram_total < requirements.vram_min_mib - VRAM_REPORTING_TOLERANCE_MIB:
            reasons.append(_reason(
                "primary_below_minimum_vram",
                vram_total,
                requirements.vram_min_mib,
                False,
                "SDXL Lightning is below minimum VRAM."
                if variant.id == "starter-image-sdxl-4step"
                else f"{variant.name} is below minimum VRAM.",
            ))
        elif (
            requirements.vram_recommended_mib is not None
            and vram_total
            < requirements.vram_recommended_mib - VRAM_REPORTING_TOLERANCE_MIB
        ):
            reasons.append(_reason(
                "vram_below_recommended",
                vram_total,
                requirements.vram_recommended_mib,
                False,
                "VRAM is below the recommended amount.",
            ))
    unified_total = hardware.get("unified_memory_total_mib")
    unified_available = hardware.get("unified_memory_available_mib")
    if requirements.unified_memory_min_mib is not None:
        if unified_total is None:
            reasons.append(_reason(
                "unified_memory_unknown",
                None,
                requirements.unified_memory_min_mib,
                False,
                "Unified memory capacity is unknown; the variant is not preselected.",
            ))
        elif unified_total < requirements.unified_memory_min_mib:
            reasons.append(_reason(
                "primary_below_minimum_unified_memory",
                unified_total,
                requirements.unified_memory_min_mib,
                False,
                f"{variant.name} is below minimum unified memory.",
            ))
    if (
        requirements.unified_memory_recommended_mib is not None
        and isinstance(unified_total, int)
        and (
            requirements.unified_memory_min_mib is None
            or unified_total >= requirements.unified_memory_min_mib
        )
        and unified_total < requirements.unified_memory_recommended_mib
    ):
        reasons.append(_reason(
            "unified_memory_below_recommended",
            unified_total,
            requirements.unified_memory_recommended_mib,
            False,
            "Unified memory is below the provisional combined recommendation.",
        ))
    elif (
        requirements.unified_memory_recommended_mib is not None
        and unified_total is None
        and not any(
            reason["code"] == "unified_memory_unknown"
            for reason in reasons
        )
    ):
        reasons.append(_reason(
            "unified_memory_unknown",
            None,
            requirements.unified_memory_recommended_mib,
            False,
            "Unified memory capacity is unknown; the variant is not preselected.",
        ))
    if requirements.ram_min_mib is not None:
        if ram_total is None:
            reasons.append(_reason(
                "ram_unknown",
                None,
                requirements.ram_min_mib,
                False,
                "Total RAM is unknown; the variant is not preselected.",
            ))
        elif ram_total < requirements.ram_min_mib:
            reasons.append(_reason(
                "primary_below_minimum_ram",
                ram_total,
                requirements.ram_min_mib,
                False,
                "The primary variant is below minimum RAM.",
            ))
        elif (
            ram_total == requirements.ram_min_mib
            or (
                requirements.ram_recommended_mib is not None
                and ram_total < requirements.ram_recommended_mib
            )
        ):
            code = (
                "ram_at_minimum"
                if ram_total == requirements.ram_min_mib
                else "ram_below_recommended"
            )
            reasons.append(_reason(
                code,
                ram_total,
                requirements.ram_min_mib
                if code == "ram_at_minimum"
                else requirements.ram_recommended_mib,
                False,
                "RAM meets the minimum but not the comfortable target.",
            ))
    writable = disk.get("destination_writable")
    if writable is False:
        reasons.append(_reason(
            "destination_not_writable",
            False,
            True,
            True,
            "The destination cannot be written.",
        ))
    elif writable is None:
        reasons.append(_reason(
            "destination_writable_unknown",
            None,
            True,
            False,
            "Destination writability is unknown; recheck it before installation.",
        ))
    staging_writable = disk.get("staging_writable")
    if staging_writable is False:
        reasons.append(_reason(
            "staging_not_writable",
            False,
            True,
            True,
            "The staging destination cannot be written.",
        ))
    elif "staging_writable" in disk and staging_writable is None:
        reasons.append(_reason(
            "staging_writable_unknown",
            None,
            True,
            False,
            "Staging writability is unknown; recheck it before installation.",
        ))
    destination_free = disk.get("destination_free_bytes")
    if isinstance(destination_free, int) and destination_free < variant.disk_bytes_total:
        reasons.append(_reason(
            "insufficient_destination_disk",
            destination_free,
            variant.disk_bytes_total,
            True,
            "Fresh installed files do not fit on the destination.",
        ))
    elif destination_free is None:
        reasons.append(_reason(
            "destination_disk_unknown",
            None,
            variant.disk_bytes_total,
            False,
            "Destination free space is unknown; recheck it before installation.",
        ))

    staging_free = disk.get("staging_free_bytes")
    if (
        isinstance(staging_free, int)
        and staging_free < variant.source_bytes_total
        and not (
            isinstance(destination_free, int)
            and destination_free < variant.disk_bytes_total
        )
    ):
        reasons.append(_reason(
            "insufficient_staging_disk",
            staging_free,
            variant.source_bytes_total,
            True,
            "The download does not fit in staging space.",
        ))
    elif staging_free is None:
        reasons.append(_reason(
            "staging_disk_unknown",
            None,
            variant.source_bytes_total,
            False,
            "Staging free space is unknown; recheck it before installation.",
        ))

    blocking = any(reason["blocking"] for reason in reasons)
    if blocking:
        reasons = [reason for reason in reasons if reason["blocking"]]
    capacity_below = any(reason["code"] in {
        "primary_below_minimum_vram",
        "primary_below_minimum_ram",
        "primary_below_minimum_unified_memory",
    } for reason in reasons)
    uncertain = any(reason["code"] in {
        "runtime_unknown",
        "runtime_provisionable",
        "runtime_unverified",
        "vram_unknown",
        "ram_unknown",
        "destination_disk_unknown",
        "staging_disk_unknown",
        "staging_writable_unknown",
        "destination_writable_unknown",
        "os_unknown",
        "os_version_unknown",
        "architecture_unknown",
        "unified_memory_unknown",
    } for reason in reasons)
    if blocking:
        verdict = "unsupported"
    elif capacity_below or uncertain:
        verdict = "exceeds_specs"
    elif reasons:
        verdict = "runs_slower"
    else:
        verdict = "recommended"
    return {
        "verdict": verdict,
        "reasons": reasons,
        "metrics": {
            "ram_total_mib": ram_total,
            "ram_available_mib": ram_available,
            "unified_memory_total_mib": unified_total
            if isinstance(unified_total, int)
            else None,
            "unified_memory_available_mib": unified_available
            if isinstance(unified_available, int)
            else None,
            "vram_total_mib": vram_total,
            "vram_free_mib": vram_free,
            "destination_free_bytes": destination_free,
            "staging_free_bytes": staging_free,
        },
    }


def _cpu_offload_plan(
    hardware: HardwareFacts,
    variant: Variant,
    reasons: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Advisory estimate for a variant whose VRAM minimum is not met.

    ComfyUI can spill weights to system RAM (or run on the CPU) when the GPU is too
    small, so this reports whether RAM alone could carry the model, very slowly.
    """
    if not any(reason["code"] == "primary_below_minimum_vram" for reason in reasons):
        return None
    weights_mib = -(-variant.disk_bytes_total // (1024 * 1024))
    estimated = weights_mib * CPU_WEIGHT_RAM_FACTOR + CPU_RAM_HEADROOM_MIB
    ram_total = hardware.get("ram_total_mib")
    fits = ram_total >= estimated if isinstance(ram_total, int) else None
    if fits:
        message = (
            f"No GPU fit, but ComfyUI could offload to system RAM (about {estimated} MiB "
            "needed); expect very slow runs."
        )
    elif fits is None:
        message = f"CPU offload would need about {estimated} MiB of RAM; total RAM is unknown."
    else:
        message = f"CPU offload would need about {estimated} MiB of RAM; {ram_total} MiB detected."
    return {
        "mode": "cpu_offload",
        "weights_mib": weights_mib,
        "estimated_ram_mib": estimated,
        "ram_total_mib": ram_total if isinstance(ram_total, int) else None,
        "fits": fits,
        "message": message,
    }


def evaluate_fit(
    hardware: HardwareFacts,
    variant: str | Variant,
    *,
    catalog: Catalog | None = None,
) -> FitResult:
    """Evaluate one catalog variant, trying declared fallbacks in order."""
    loaded = catalog or load_catalog()
    if isinstance(variant, str):
        found = loaded.variant(variant)
        if found is None:
            raise ValueError(f"Unknown catalog variant: {variant}")
        _, primary = found
    else:
        primary = variant
    policy = rating_policy.current()
    try:
        policy.require(
            primary,
            label=f"Model variant {primary.id}",
            setup=True,
        )
    except rating_policy.RatingPolicyError as exc:
        raise ValueError(str(exc)) from exc

    primary_result = _variant_result(hardware, primary)
    fallback_ids = list(primary.fallback_variant_ids)
    selected = primary
    selected_result = primary_result
    reasons = list(primary_result["reasons"])
    shared_blocking = {
        "unsupported_os",
        "unsupported_os_version",
        "unsupported_architecture",
        "no_compatible_backend",
        "destination_not_writable",
        "staging_not_writable",
    }
    primary_codes = {reason["code"] for reason in reasons}
    primary_fallback_limited = bool(primary_codes & {
        "primary_below_minimum_vram",
        "primary_below_minimum_ram",
        "primary_below_minimum_unified_memory",
        "insufficient_destination_disk",
        "insufficient_staging_disk",
    })
    has_shared_blocker = any(
        reason["blocking"] and reason["code"] in shared_blocking
        for reason in reasons
    )

    if not has_shared_blocker and primary_fallback_limited:
        for fallback_id in fallback_ids:
            found = loaded.variant(fallback_id)
            if found is None:
                continue
            _, candidate = found
            if not policy.allows(candidate.rating, candidate.origin, setup=True):
                continue
            candidate_result = _variant_result(hardware, candidate)
            if candidate_result["verdict"] not in {"recommended", "runs_slower"}:
                continue
            selected = candidate
            selected_result = candidate_result
            reasons = [
                {**reason, "blocking": False}
                for reason in reasons
                if reason["code"] in {
                    "primary_below_minimum_vram",
                    "primary_below_minimum_ram",
                    "insufficient_destination_disk",
                    "insufficient_staging_disk",
                }
            ]
            if "insufficient_destination_disk" in primary_codes:
                detected = candidate_result["metrics"].get("destination_free_bytes")
                required = candidate.disk_bytes_total
                message = "The declared fallback fits the destination."
            elif "insufficient_staging_disk" in primary_codes:
                detected = candidate_result["metrics"].get("staging_free_bytes")
                required = candidate.source_bytes_total
                message = "The declared fallback fits staging space."
            elif any(
                reason["code"] == "primary_below_minimum_ram"
                for reason in reasons
            ):
                detected = hardware.get("ram_total_mib")
                required = candidate.requirements.ram_min_mib
                message = "The declared lite fallback fits."
            elif any(
                reason["code"] == "primary_below_minimum_unified_memory"
                for reason in reasons
            ):
                detected = hardware.get("unified_memory_total_mib")
                required = candidate.requirements.unified_memory_min_mib
                message = "The declared lite fallback fits unified memory."
            else:
                detected = candidate_result["metrics"].get("vram_total_mib")
                required = candidate.requirements.vram_min_mib
                message = (
                    "The declared SSD-1B fallback clears its minimum VRAM."
                    if candidate.id == "starter-image-ssd-1b"
                    else "The declared lite fallback fits."
                )
            reasons.append(_reason(
                "fallback_selected",
                detected,
                required,
                False,
                message,
            ))
            reasons.extend(candidate_result["reasons"])
            break

    return {
        "verdict": selected_result["verdict"],
        "cpu_offload": _cpu_offload_plan(hardware, primary, reasons)
        if selected is primary
        else None,
        "evaluated_variant_id": primary.id,
        "selected_variant_id": None
        if selected_result["verdict"] in {"unsupported", "exceeds_specs"}
        else selected.id,
        "fallback_variant_ids": fallback_ids,
        "reasons": reasons,
        "metrics": selected_result["metrics"],
    }
