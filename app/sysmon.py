"""Lightweight host resource sampling for the UI.

Reads the GPU through ``nvidia-smi`` and memory through ``/proc/meminfo``
(``vm_stat`` and ``sysctl`` on macOS).
Values are cached for a couple of seconds so the UI can poll without spawning
a process on every request.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

GPU_FIELDS = (
    "name,utilization.gpu,memory.used,memory.total,"
    "temperature.gpu,power.draw,clocks.sm"
)

CACHE_TTL = 2.0
_lock = threading.Lock()
_cache: dict[str, Any] = {"at": 0.0, "data": None}


def _number(raw: Any) -> float | None:
    """nvidia-smi emits units ('29 %', '1581 MiB', '840 MHz') or '[N/A]'."""
    match = re.match(r"^\s*(-?\d+(?:\.\d+)?)", str(raw))
    return float(match.group(1)) if match else None


def parse_gpu_line(line: str) -> dict[str, Any] | None:
    """Parse one ``nvidia-smi --format=csv,noheader`` row."""
    parts = [part.strip() for part in line.strip().split(",")]
    if len(parts) < 5:
        return None
    util = _number(parts[1])
    used = _number(parts[2])
    total = _number(parts[3])
    if used is None or total is None:
        return None

    def as_int(value: float | None) -> int | None:
        return round(value) if value is not None else None

    return {
        "name": parts[0],
        "util_pct": as_int(util),
        "vram_used_mb": as_int(used),
        "vram_total_mb": as_int(total),
        "temp_c": as_int(_number(parts[4])) if len(parts) > 4 else None,
        "power_w": _number(parts[5]) if len(parts) > 5 else None,
        "clock_mhz": as_int(_number(parts[6])) if len(parts) > 6 else None,
    }


def gpu_snapshot() -> dict[str, Any] | None:
    if not shutil.which("nvidia-smi"):
        return None
    try:
        result = subprocess.run(
            ["nvidia-smi", f"--query-gpu={GPU_FIELDS}", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    if not lines:
        return None
    return parse_gpu_line(lines[0])


def nvidia_gpu_expected() -> bool:
    """Whether this host has NVIDIA tooling or a driver, so a failed read matters."""
    return bool(shutil.which("nvidia-smi")) or any(
        os.path.exists(path)
        for path in ("/proc/driver/nvidia/version", "/usr/lib/wsl/lib/nvidia-smi")
    )


def _command_output(*command: str) -> str:
    # The C locale keeps decimal separators parseable.
    env = {**os.environ, "LC_ALL": "C"}
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=3, env=env
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout if result.returncode == 0 else ""


def _macos_meminfo() -> dict[str, int]:
    """Express ``vm_stat`` and ``sysctl`` readings as ``/proc/meminfo`` keys (kB).

    Used memory is counted as Activity Monitor does: app, wired and compressed.
    """
    total = _command_output("sysctl", "-n", "hw.memsize").strip()
    vm_stat = _command_output("vm_stat")
    page_size = re.search(r"page size of (\d+) bytes", vm_stat)
    pages = {
        key.strip('"'): int(value)
        for key, value in re.findall(r"^(.+?):\s+(\d+)\.$", vm_stat, re.MULTILINE)
    }
    counted = (
        "Anonymous pages",
        "Pages purgeable",
        "Pages wired down",
        "Pages occupied by compressor",
    )
    if not total.isdigit() or not page_size or not all(key in pages for key in counted):
        return {}
    anonymous, purgeable, wired, compressed = (pages[key] for key in counted)
    used = (anonymous - purgeable + wired + compressed) * int(page_size.group(1))
    info = {
        "MemTotal": int(total) // 1024,
        "MemAvailable": max(0, int(total) - used) // 1024,
    }
    swap = re.search(
        r"total = ([\d.]+)M\s+used = ([\d.]+)M",
        _command_output("sysctl", "-n", "vm.swapusage"),
    )
    if swap:
        swap_total, swap_used = (float(value) * 1024 for value in swap.groups())
        info["SwapTotal"] = round(swap_total)
        info["SwapFree"] = round(swap_total - swap_used)
    return info


def _linux_meminfo(path: str | Path) -> dict[str, int]:
    info: dict[str, int] = {}
    try:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            key, _, rest = line.partition(":")
            bits = rest.strip().split()
            if bits and bits[0].isdigit():
                info[key] = int(bits[0])
    except OSError:
        return {}
    return info


def memory_snapshot(path: str | Path | None = None) -> dict[str, Any]:
    """Return RAM and swap totals in MiB, treating MemAvailable as free."""
    if path is None and sys.platform == "darwin":
        info = _macos_meminfo()
    else:
        info = _linux_meminfo(path or "/proc/meminfo")

    total = info.get("MemTotal", 0) / 1024
    available = info.get("MemAvailable", info.get("MemFree", 0)) / 1024
    used = max(0.0, total - available)
    swap_total = info.get("SwapTotal", 0) / 1024
    swap_used = max(0.0, swap_total - info.get("SwapFree", 0) / 1024)
    return {
        "total_mb": round(total),
        "used_mb": round(used),
        "available_mb": round(available),
        "used_pct": round(100 * used / total, 1) if total else 0.0,
        "swap_total_mb": round(swap_total),
        "swap_used_mb": round(swap_used),
    }


def disk_snapshot(path: str | Path) -> dict[str, int] | None:
    """Return byte capacity for a writable or nearest existing destination."""
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return {
        "total_bytes": usage.total,
        "used_bytes": usage.used,
        "free_bytes": usage.free,
    }


def _cpu_snapshot() -> dict[str, Any]:
    try:
        load1, load5, load15 = os.getloadavg()
    except OSError:
        load1 = load5 = load15 = None
    return {
        "cores": os.cpu_count() or 1,
        "load_1m": round(load1, 2) if load1 is not None else None,
        "load_5m": round(load5, 2) if load5 is not None else None,
        "load_15m": round(load15, 2) if load15 is not None else None,
    }


def snapshot(*, ttl: float = CACHE_TTL) -> dict[str, Any]:
    now = time.monotonic()
    with _lock:
        cached = _cache["data"]
        if cached is not None and now - _cache["at"] < ttl:
            return cached
        gpu = gpu_snapshot()
        data = {
            "gpu": gpu,
            # "absent" is normal (no NVIDIA GPU); "error" is a GPU that should read.
            "gpu_status": (
                "ok" if gpu else "error" if nvidia_gpu_expected() else "absent"
            ),
            "ram": memory_snapshot(),
            "cpu": _cpu_snapshot(),
            "sampled_at": time.time(),
        }
        _cache["at"] = now
        _cache["data"] = data
        return data
