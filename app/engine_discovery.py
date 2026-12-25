"""Bounded engine discovery and explicit user-initiated probing.

Automatic discovery only reads filesystem metadata and configuration.  It
never executes a discovered binary.  Executing a binary happens only through
``probe_engine`` after an explicit confirmed user action, with a bounded
timeout, loopback binding and guaranteed process cleanup.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import socket
import subprocess
import tempfile
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import httpx

from . import config, engine_setup
from .engines import stable_diffusion_cpp_runtime as sdcpp_runtime
from .engines.stable_diffusion_cpp import capability_summary, validate_capabilities
from .logging_setup import event

SLOW_MOUNT_PREFIXES = ("/mnt/c", "/mnt/d", "/mnt/e")
_SUPPORTED_FRONTEND_REJECT_NAMES = {
    "stable-diffusion-webui",
    "sd-webui",
    "automatic1111",
    "forge",
    "fooocus",
    "sd.next",
    "invokeai",
    "draw-things",
    "drawthings",
}
_SDCPP_FIXED_DIRS = (
    Path.home() / ".local" / "bin",
    Path("/usr/local/bin"),
    Path("/opt"),
)
_SDCPP_FIXED_ROOTS = (
    Path.home() / "stable-diffusion.cpp",
    Path("/opt/stable-diffusion.cpp"),
)
_COMFY_FIXED_ROOTS = (
    Path.home() / "ComfyUI",
    Path.home() / "comfyui",
    Path("/opt/ComfyUI"),
)


class DiscoveryError(ValueError):
    def __init__(self, code: str, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _is_slow(value: str | Path) -> bool:
    text = str(value).replace("\\", "/").lower()
    return any(text == prefix or text.startswith(prefix + "/") for prefix in SLOW_MOUNT_PREFIXES)


def _safe_resolve(path: str | Path) -> Path | None:
    try:
        return Path(path).expanduser().resolve()
    except (OSError, ValueError, TypeError):
        return None


def _file_candidate(
    engine_id: str,
    binary: str | Path,
    *,
    origin: str,
    kind: str = "discovered",
    ownership: str = "external",
    root: str | Path | None = None,
) -> dict[str, Any] | None:
    if _is_slow(binary):
        return None
    try:
        path = Path(binary).expanduser()
    except (TypeError, ValueError):
        return None
    if not path.is_absolute():
        return None
    try:
        if not path.is_file():
            return None
    except OSError:
        return None
    if os.name != "nt" and not os.access(path, os.X_OK):
        return None
    resolved = _safe_resolve(path)
    if resolved is None:
        return None
    return {
        "engine": engine_id,
        "path": str(resolved),
        "binary": str(resolved),
        "root": str(_safe_resolve(root)) if root is not None else str(resolved.parent),
        "origin": origin,
        "kind": kind,
        "ownership": ownership,
        "executable": True,
        "verified": False,
        "requires_check": True,
        "version": None,
        "sha256": None,
        "backend": None,
    }


def _bounded_binary_paths(root: Path, name: str) -> list[Path]:
    return [
        root / name,
        root / "bin" / name,
        root / "build" / "bin" / name,
        root / "build" / "bin" / "Release" / name,
        root / "build" / "Release" / name,
        root / "Release" / name,
    ]


def _path_entries(path_value: str | None = None) -> list[Path]:
    raw = path_value if path_value is not None else os.getenv("PATH", "")
    entries: list[Path] = []
    for item in str(raw or "").split(os.pathsep):
        text = item.strip()
        if not text or _is_slow(text):
            continue
        try:
            path = Path(text).expanduser()
        except (TypeError, ValueError):
            continue
        if path.is_absolute() and path not in entries:
            entries.append(path)
    return entries


def discover_stable_diffusion_cpp(
    *,
    path_env: str | None = None,
    home: Path | None = None,
    fixed_roots: Sequence[Path] | None = None,
) -> dict[str, Any]:
    """File-only discovery of stable-diffusion.cpp installations."""
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(candidate: dict[str, Any] | None) -> None:
        if candidate is None:
            return
        path = candidate.get("binary") or candidate.get("path")
        if not path or path in seen:
            return
        seen.add(str(path))
        candidates.append(candidate)

    configured = config.SDCPP_COMMAND
    configured_endpoint = config.SDCPP_URL
    if configured:
        raw = configured[0]
        binary = Path(raw).expanduser()
        if not binary.is_absolute():
            found = shutil.which(raw)
            if found:
                binary = Path(found)
        candidate = _file_candidate(
            engine_setup.STABLE_DIFFUSION_CPP,
            binary,
            origin="configured",
            kind="configured",
        )
        if candidate:
            candidate["command"] = list(configured)
            add(candidate)

    managed = sdcpp_runtime.installed_runtime()
    if managed is not None and managed.get("verified"):
        add({
            "engine": engine_setup.STABLE_DIFFUSION_CPP,
            "path": str(managed["binary"]),
            "binary": str(managed["binary"]),
            "root": str(managed["release_dir"]),
            "origin": "managed runtime",
            "kind": "managed",
            "ownership": "managed",
            "executable": True,
            "verified": True,
            "requires_check": False,
            "version": None,
            "sha256": None,
            "backend": managed["asset"].backend,
        })

    names = ("sd-server", "sd-server.exe")
    for directory in _path_entries(path_env):
        for name in names:
            add(_file_candidate(
                engine_setup.STABLE_DIFFUSION_CPP,
                directory / name,
                origin="PATH",
            ))
    for directory in (*_SDCPP_FIXED_DIRS, *(_SDCPP_FIXED_ROOTS if fixed_roots is None else fixed_roots)):
        if _is_slow(directory):
            continue
        for name in names:
            for path in _bounded_binary_paths(directory, name):
                add(_file_candidate(
                    engine_setup.STABLE_DIFFUSION_CPP,
                    path,
                    origin="known location",
                    root=directory,
                ))
    effective_home = home or Path.home()
    if fixed_roots is None:
        for directory in (
            effective_home / "stable-diffusion.cpp",
            effective_home / "sd.cpp",
            effective_home / ".local" / "bin",
        ):
            for name in names:
                for path in _bounded_binary_paths(directory, name):
                    add(_file_candidate(
                        engine_setup.STABLE_DIFFUSION_CPP,
                        path,
                        origin="known location",
                        root=directory,
                    ))
    return {
        "engine": engine_setup.STABLE_DIFFUSION_CPP,
        "label": engine_setup.ENGINE_LABELS[engine_setup.STABLE_DIFFUSION_CPP],
        "configured_endpoint": configured_endpoint,
        "configured_command": list(configured) if configured else None,
        "managed": bool(managed and managed.get("verified")),
        "candidates": candidates,
        "executed": False,
        "automatic": True,
    }


def discover_comfyui(
    *,
    path_env: str | None = None,
    home: Path | None = None,
) -> dict[str, Any]:
    """File-only discovery of ComfyUI directories and configured runtime."""
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add_dir(raw: Path | None, *, origin: str, kind: str = "discovered") -> None:
        if raw is None or _is_slow(raw):
            return
        try:
            directory = raw.expanduser()
            if not directory.is_absolute() or not directory.is_dir():
                return
            main = directory / "main.py"
            if not main.is_file():
                return
            resolved = directory.resolve()
        except OSError:
            return
        key = str(resolved)
        if key in seen:
            return
        seen.add(key)
        candidates.append({
            "engine": engine_setup.COMFYUI,
            "path": key,
            "binary": None,
            "root": key,
            "main": str(main.resolve()),
            "origin": origin,
            "kind": kind,
            "ownership": "managed" if kind == "managed" else "external",
            "executable": False,
            "verified": False,
            "requires_check": True,
            "version": None,
            "sha256": None,
            "backend": "mps" if os_name_macos() else None,
        })

    configured = config.COMFY_COMMAND
    if configured:
        command = list(configured)
        raw = Path(command[0]).expanduser()
        directory = raw if raw.is_dir() else Path(shutil.which(command[0]) or command[0]).parent
        add_dir(directory, origin="configured", kind="configured")
    managed_root = config.DATA_DIR / "comfyui"
    if (managed_root / ".kiyora-comfy-runtime.json").is_file():
        add_dir(managed_root, origin="managed runtime", kind="managed")
    effective_home = home or Path.home()
    for directory in (*_COMFY_FIXED_ROOTS, effective_home / "ComfyUI", effective_home / "comfyui"):
        add_dir(directory, origin="known location")
    for entry in _path_entries(path_env):
        add_dir(entry / "ComfyUI", origin="PATH")
    return {
        "engine": engine_setup.COMFYUI,
        "label": engine_setup.ENGINE_LABELS[engine_setup.COMFYUI],
        "configured_url": config.COMFY_URL,
        "configured_command": list(configured) if configured else None,
        "managed": (managed_root / ".kiyora-comfy-runtime.json").is_file(),
        "candidates": candidates,
        "executed": False,
        "automatic": True,
    }


def os_name_macos() -> bool:
    import platform

    return platform.system().lower() == "darwin"


def discover_engines() -> dict[str, Any]:
    """Run bounded automatic discovery for both engines without executing anything."""
    return {
        "automatic": True,
        "executed": False,
        "engines": {
            engine_setup.COMFYUI: discover_comfyui(),
            engine_setup.STABLE_DIFFUSION_CPP: discover_stable_diffusion_cpp(),
        },
    }


def _resolve_comfyui_dir(raw_path: str | Path) -> Path:
    path = Path(str(raw_path or "").strip()).expanduser()
    if not path.is_absolute():
        path = (Path.cwd() / path).absolute()
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise DiscoveryError("PATH_MISSING", "The selected path does not exist.") from exc
    if not resolved.is_dir():
        raise DiscoveryError("PATH_INVALID", "Select a ComfyUI install directory.")
    lowered = {part.lower() for part in resolved.parts}
    if lowered & _SUPPORTED_FRONTEND_REJECT_NAMES:
        raise DiscoveryError(
            "UNSUPPORTED_FRONTEND",
            "Only ComfyUI installs are supported; other diffusion frontends are rejected.",
            status_code=400,
        )
    if not (resolved / "main.py").is_file():
        raise DiscoveryError(
            "BINARY_NOT_FOUND",
            "The selected directory does not look like a ComfyUI install (main.py is missing).",
        )
    return resolved


def _free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _terminate_process_group(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    try:
        if os.name != "nt":
            try:
                os.killpg(os.getpgid(process.pid), signal.SIGTERM)
            except OSError:
                process.terminate()
            try:
                process.wait(timeout=2.0)
                return
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(process.pid), signal.SIGKILL)
                except OSError:
                    process.kill()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=1.0)
        else:
            process.terminate()
            try:
                process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                process.kill()
    except OSError:
        pass


def _run_version(binary: Path, timeout: float) -> tuple[str | None, str | None]:
    try:
        completed = subprocess.run(
            [str(binary), "--version"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None, "version_timeout"
    except OSError as exc:
        return None, f"version_failed: {exc.__class__.__name__}"
    output = (completed.stdout or completed.stderr or "").strip()
    if completed.returncode != 0:
        return None, output[:300] or f"version_exit_{completed.returncode}"
    version = output.splitlines()[0].strip()[:200] if output else ""
    return version or None, None


def _probe_sdcpp_server(
    binary: Path,
    *,
    timeout: float,
) -> tuple[dict[str, Any], dict[str, Any] | None, str | None]:
    port = _free_loopback_port()
    tempdir = tempfile.TemporaryDirectory(prefix="kiyora-sdcpp-probe-")
    process: subprocess.Popen | None = None
    result: dict[str, Any] = {
        "contract_compatible": None,
        "capabilities": None,
        "port": port,
        "error": None,
    }
    try:
        command = [
            str(binary),
            "--listen-ip",
            "127.0.0.1",
            "--listen-port",
            str(port),
            "--model-dir",
            tempdir.name,
            "--no-media-view",
        ]
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        deadline = time.monotonic() + max(0.2, float(timeout))
        last_error: str | None = None
        while time.monotonic() < deadline:
            if process.poll() is not None:
                result["error"] = f"probe_server_exited_{process.returncode}"
                break
            try:
                response = httpx.get(
                    f"http://127.0.0.1:{port}/sdcpp/v1/capabilities",
                    timeout=min(0.5, max(0.05, deadline - time.monotonic())),
                )
                if response.is_success:
                    payload = response.json()
                    validate_capabilities(payload)
                    result["contract_compatible"] = True
                    result["capabilities"] = capability_summary(payload)
                    result["error"] = None
                    return result, payload, None
                last_error = f"capabilities_http_{response.status_code}"
            except Exception as exc:
                last_error = exc.__class__.__name__
            time.sleep(0.08)
        result["contract_compatible"] = False
        result["error"] = result["error"] or last_error or "probe_timeout"
        return result, None, result["error"]
    except OSError as exc:
        result["contract_compatible"] = False
        result["error"] = f"probe_spawn_failed: {exc.__class__.__name__}"
        return result, None, result["error"]
    finally:
        if process is not None:
            _terminate_process_group(process)
        tempdir.cleanup()


def probe_engine(
    engine_id: str,
    path: str | Path,
    *,
    confirmed: bool = False,
    timeout: float = 3.0,
    slow_mount_confirmed: bool = False,
    probe_server: bool = True,
) -> dict[str, Any]:
    """User-initiated bounded validation of one explicit engine path."""
    if engine_id not in engine_setup.ENGINE_IDS:
        raise DiscoveryError("UNKNOWN_ENGINE", "Unknown engine.", status_code=404)
    if confirmed is not True:
        raise DiscoveryError(
            "CONFIRMATION_REQUIRED",
            "Confirm before running an engine probe.",
            status_code=409,
        )
    raw = str(path or "").strip()
    if not raw:
        raise DiscoveryError("PATH_REQUIRED", "Enter a binary or install directory path.")
    candidate_path = Path(raw).expanduser()
    if not candidate_path.is_absolute():
        candidate_path = (Path.cwd() / candidate_path).absolute()
    if _is_slow(candidate_path) and not slow_mount_confirmed:
        raise DiscoveryError(
            "SLOW_MOUNT_CONFIRM_REQUIRED",
            "This path is on a slow Windows mount; confirm before probing it.",
            status_code=409,
        )
    bounded_timeout = max(0.2, min(float(timeout or 3.0), 15.0))
    if engine_id == engine_setup.COMFYUI:
        directory = _resolve_comfyui_dir(candidate_path)
        python_candidates = []
        for candidate in (
            directory / ".venv" / "bin" / "python",
            directory / "venv" / "bin" / "python",
            directory / ".venv" / "Scripts" / "python.exe",
            directory / "venv" / "Scripts" / "python.exe",
        ):
            if candidate.is_file():
                python_candidates.append(str(candidate))
        return {
            "ok": True,
            "engine": engine_setup.COMFYUI,
            "path": str(directory),
            "root": str(directory),
            "binary": None,
            "ownership": "adopted",
            "kind": "directory",
            "ran_binary": False,
            "version": None,
            "command": [python_candidates[0] if python_candidates else "python", "main.py"],
            "backend": "mps" if os_name_macos() else None,
            "api_contract": "comfyui-http",
            "contract_compatible": True,
            "capabilities": None,
            "model_folders": sorted(
                child.name
                for child in (directory / "models").iterdir()
                if child.is_dir()
            ) if (directory / "models").is_dir() else [],
            "errors": [],
        }

    try:
        adopted = sdcpp_runtime.resolve_adopted_path(
            candidate_path,
            slow_mount_confirmed=slow_mount_confirmed,
        )
    except sdcpp_runtime.RuntimeError_ as exc:
        raise DiscoveryError(exc.code, exc.message) from exc
    binary = adopted.binary
    result: dict[str, Any] = {
        "ok": False,
        "engine": engine_setup.STABLE_DIFFUSION_CPP,
        "path": str(adopted.path),
        "root": str(adopted.root),
        "binary": str(binary),
        "ownership": "adopted",
        "kind": adopted.kind,
        "ran_binary": True,
        "version": None,
        "sha256": None,
        "api_contract": sdcpp_runtime.API_CONTRACT,
        "contract_compatible": False,
        "capabilities": None,
        "backend": None,
        "errors": [],
    }
    try:
        result["sha256"] = sdcpp_runtime.sha256_file(binary)
    except OSError:
        result["sha256"] = None
    if any(token in str(binary).lower() for token in ("vulkan", "cuda", "metal", "cpu")):
        lowered = str(binary).lower()
        for token in ("cuda", "vulkan", "metal", "cpu"):
            if token in lowered:
                result["backend"] = token
                break
    version, version_error = _run_version(binary, bounded_timeout)
    result["version"] = version
    if version_error:
        result["errors"].append({"code": "version_check_failed", "message": version_error})
        result["error"] = version_error
        event(
            "engine_probe",
            engine=engine_setup.STABLE_DIFFUSION_CPP,
            ok=False,
            code="version_check_failed",
        )
        return result
    if probe_server:
        probe, _payload, error = _probe_sdcpp_server(binary, timeout=bounded_timeout)
        result["server_probe"] = probe
        result["contract_compatible"] = probe.get("contract_compatible") is True
        result["capabilities"] = probe.get("capabilities")
        result["api_contract"] = probe.get("api_contract") or sdcpp_runtime.API_CONTRACT
        if error:
            result["errors"].append({"code": "capability_probe_failed", "message": error})
            result["error"] = error
        result["ok"] = bool(version and result["contract_compatible"])
    else:
        result["ok"] = bool(version)
        result["contract_compatible"] = None
    event(
        "engine_probe",
        engine=engine_setup.STABLE_DIFFUSION_CPP,
        ok=result["ok"],
        path=str(adopted.path),
        version=result["version"],
        contract_compatible=result["contract_compatible"],
    )
    return result


def validate_manual_path(
    engine_id: str,
    path: str | Path,
    *,
    slow_mount_confirmed: bool = False,
) -> dict[str, Any]:
    """Read-only manual path check that never executes a binary."""
    if engine_id not in engine_setup.ENGINE_IDS:
        raise DiscoveryError("UNKNOWN_ENGINE", "Unknown engine.", status_code=404)
    raw = str(path or "").strip()
    if not raw:
        raise DiscoveryError("PATH_REQUIRED", "Enter a binary or install directory path.")
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = (Path.cwd() / candidate).absolute()
    if _is_slow(candidate) and not slow_mount_confirmed:
        raise DiscoveryError(
            "SLOW_MOUNT_CONFIRM_REQUIRED",
            "This path is on a slow Windows mount; confirm before using it.",
            status_code=409,
        )
    if engine_id == engine_setup.COMFYUI:
        directory = _resolve_comfyui_dir(candidate)
        return {
            "ok": True,
            "engine": engine_id,
            "path": str(directory),
            "requires_check": True,
            "executed": False,
        }
    try:
        adopted = sdcpp_runtime.resolve_adopted_path(
            candidate,
            slow_mount_confirmed=slow_mount_confirmed,
        )
    except sdcpp_runtime.RuntimeError_ as exc:
        raise DiscoveryError(exc.code, exc.message) from exc
    return {
        "ok": True,
        "engine": engine_id,
        "path": str(adopted.path),
        "binary": str(adopted.binary),
        "requires_check": True,
        "executed": False,
    }


def public_adopted_paths(settings: Mapping[str, str] | None = None) -> dict[str, str]:
    return engine_setup.stored_adopted_paths(dict(settings) if settings else None)


__all__ = [
    "SLOW_MOUNT_PREFIXES",
    "DiscoveryError",
    "discover_comfyui",
    "discover_engines",
    "discover_stable_diffusion_cpp",
    "probe_engine",
    "public_adopted_paths",
    "validate_manual_path",
]
