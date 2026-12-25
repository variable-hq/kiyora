from __future__ import annotations

import asyncio
import contextlib
import errno
import hashlib
import importlib.util
import json
import os
import platform
import posixpath
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager, asynccontextmanager
from dataclasses import dataclass, field, replace
from ipaddress import ip_address
from pathlib import Path
from typing import Any, ClassVar, Literal
from urllib.parse import urlparse

import httpx

from . import config, hardware
from .logging_setup import event

WINDOWS = os.name == "nt"
RuntimeKind = Literal["managed", "adopted"]
OperationStatus = Literal["pending", "running", "ready", "cancelled", "failed"]

RUNTIME_SCHEMA_VERSION = 1
MINIMUM_INSTALL_FREE_BYTES = 4 * 1024 * 1024 * 1024
# PyPI's default Linux torch wheels need a CUDA 13 driver; CUDA 12 drivers get cu126.
CUDA12_TORCH_REQUIREMENTS = ("torch==2.14.1", "torchvision==0.29.1")
CUDA12_TORCH_INDEX = "https://download.pytorch.org/whl/cu126"
MPS_PROBE_TIMEOUT_SECONDS = 120
# Runs a kernel: is_available() also passes on GPUs the build has no kernels for.
TORCH_CUDA_PROBE = (
    "import sys, torch; x = torch.ones(2, device='cuda'); "
    "sys.exit(0 if (x + x).sum().item() == 4 else 1)"
)
MANAGED_MODEL_FOLDERS = (
    "audio_encoders",
    "checkpoints",
    "clip",
    "clip_vision",
    "configs",
    "controlnet",
    "diffusion_models",
    "embeddings",
    "hypernetworks",
    "loras",
    "model_patches",
    "photomaker",
    "style_models",
    "text_encoders",
    "unet",
    "upscale_models",
    "vae",
)


class ComfyRuntimeError(RuntimeError):
    """A ComfyUI runtime operation could not be completed."""


class ComfyRuntimeOwnershipError(ComfyRuntimeError):
    """An operation was attempted outside Kiyora's managed runtime."""


class ComfyRuntimePreflightError(ComfyRuntimeError):
    """Managed runtime preflight failed."""


class ComfyRuntimeCancelled(ComfyRuntimeError):
    """A managed runtime operation was cancelled."""


class ComfyRuntimeCommandError(ComfyRuntimeError):
    """A managed runtime command failed."""


class ComfyRuntimeProcessTreeError(ComfyRuntimeError):
    """A managed command could not prove its child process tree stopped."""


class ComfyRuntimeLeaseError(ComfyRuntimeError):
    """Another manager or process owns the managed destination."""


class ComfyRuntimeLeaseContended(ComfyRuntimeLeaseError):
    """A managed destination is temporarily owned by another operation."""


@dataclass(frozen=True)
class RepositoryPin:
    name: str
    repository: str
    revision: str

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[0-9a-f]{40}", self.revision):
            raise ValueError(f"{self.name} must be pinned to a full git commit")

    def as_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "repository": self.repository,
            "revision": self.revision,
        }


@dataclass(frozen=True)
class PythonWheelPin:
    name: str
    version: str
    python: str
    platform: str
    url: str
    sha256: str

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[0-9a-f]{64}", self.sha256):
            raise ValueError(f"{self.name} wheel must have a full SHA-256")
        if not self.url.startswith("https://"):
            raise ValueError(f"{self.name} wheel URL must use HTTPS")

    def as_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "version": self.version,
            "python": self.python,
            "platform": self.platform,
            "url": self.url,
            "sha256": self.sha256,
        }


@dataclass(frozen=True)
class ManagedRuntimeSpec:
    comfyui: RepositoryPin
    custom_nodes: tuple[RepositoryPin, ...]
    minimum_free_bytes: int = MINIMUM_INSTALL_FREE_BYTES
    runtime_id: str = "portable-managed"
    native_wheels: tuple[PythonWheelPin, ...] = ()
    platform_id: str | None = None
    python_version: tuple[int, int] | None = None
    minimum_macos_version: tuple[int, int] | None = None
    source_documents: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "runtime_id": self.runtime_id,
            "platform_id": self.platform_id,
            "python_version": (
                f"{self.python_version[0]}.{self.python_version[1]}"
                if self.python_version
                else None
            ),
            "minimum_macos_version": (
                ".".join(str(value) for value in self.minimum_macos_version)
                if self.minimum_macos_version
                else None
            ),
            "comfyui": self.comfyui.as_dict(),
            "custom_nodes": [pin.as_dict() for pin in self.custom_nodes],
            "native_wheels": [pin.as_dict() for pin in self.native_wheels],
            "source_documents": list(self.source_documents),
            "assumptions": list(self.assumptions),
            "minimum_free_bytes": self.minimum_free_bytes,
        }


DEFAULT_RUNTIME_SPEC = ManagedRuntimeSpec(
    comfyui=RepositoryPin(
        name="ComfyUI",
        repository="https://github.com/comfyanonymous/ComfyUI.git",
        revision="d01a94788a03b30ee1772a764e438686dcdc0408",
    ),
    custom_nodes=(
        RepositoryPin(
            name="ComfyUI-GGUF",
            repository="https://github.com/city96/ComfyUI-GGUF.git",
            revision="6ea2651e7df66d7585f6ffee804b20e92fb38b8a",
        ),
        RepositoryPin(
            name="ComfyUI-VideoHelperSuite",
            repository="https://github.com/Kosinkadink/ComfyUI-VideoHelperSuite.git",
            revision="775ae691ecbab6a6d09a2c186f95d130cf8a10d3",
        ),
    ),
)

MACOS_MPS_RUNTIME_ID = "macos-arm64-mps"
MACOS_MPS_RUNTIME_SPEC = ManagedRuntimeSpec(
    runtime_id=MACOS_MPS_RUNTIME_ID,
    platform_id="darwin-arm64",
    python_version=(3, 12),
    minimum_macos_version=(14, 0),
    comfyui=DEFAULT_RUNTIME_SPEC.comfyui,
    custom_nodes=(),
    native_wheels=(
        PythonWheelPin(
            name="torch",
            version="2.11.0",
            python="cp312",
            platform="macosx_11_0_arm64",
            url=(
                "https://files.pythonhosted.org/packages/6f/8b/"
                "69e3008d78e5cee2b30183340cc425081b78afc5eff3d080daab0adda9aa/"
                "torch-2.11.0-cp312-cp312-macosx_11_0_arm64.whl"
            ),
            sha256="4b5866312ee6e52ea625cd211dcb97d6a2cdc1131a5f15cc0d87eec948f6dd34",
        ),
        PythonWheelPin(
            name="torchvision",
            version="0.26.0",
            python="cp312",
            platform="macosx_11_0_arm64",
            url=(
                "https://files.pythonhosted.org/packages/ae/e7/"
                "56b47cc3b132aea90ccce22bcb8975dec688b002150012acc842846039d0/"
                "torchvision-0.26.0-cp312-cp312-macosx_11_0_arm64.whl"
            ),
            sha256="c409e1c3fdebec7a3834465086dbda8bf7680eff79abf7fd2f10c6b59520a7a4",
        ),
        PythonWheelPin(
            name="torchaudio",
            version="2.11.0",
            python="cp312",
            platform="macosx_11_0_arm64",
            url=(
                "https://files.pythonhosted.org/packages/f1/b1/"
                "77658817acacd01a72b714440c62f419efc4d90170e704e8e7a2c0918988/"
                "torchaudio-2.11.0-cp312-cp312-macosx_11_0_arm64.whl"
            ),
            sha256="a1cf1acc883bee9cb906a933572fed6a8a933f86ef34e9ea7d803f72317e8c1b",
        ),
    ),
    source_documents=(
        "https://developer.apple.com/metal/pytorch/",
        "https://docs.comfy.org/installation/manual_install",
        (
            "https://raw.githubusercontent.com/comfyanonymous/ComfyUI/"
            "d01a94788a03b30ee1772a764e438686dcdc0408/requirements.txt"
        ),
    ),
    assumptions=(
        "CPython 3.12 native arm64 provides compatible pinned PyTorch wheels.",
        "Stable PyTorch 2.11.0 MPS is the reviewed Apple guidance baseline.",
        "No custom nodes are needed for the native managed runtime lane.",
        "Actual MPS availability and endpoint readiness require runtime probes.",
        "Live image generation and memory fit remain UNRUN in this offline slice.",
    ),
)


@dataclass(frozen=True)
class RuntimePlan:
    contract: str
    runtime_id: str
    state: Literal["provisionable", "blocked"]
    platform: dict[str, Any]
    spec: dict[str, Any]
    preflight: dict[str, Any]
    actions: tuple[str, ...]
    existing_runtime: dict[str, Any] | None
    reasons: tuple[PreflightReason, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "contract": self.contract,
            "runtime_id": self.runtime_id,
            "state": self.state,
            "platform": self.platform,
            "spec": self.spec,
            "preflight": self.preflight,
            "actions": list(self.actions),
            "existing_runtime": self.existing_runtime,
            "reasons": [reason.as_dict() for reason in self.reasons],
        }


def mps_renderer_devices_verified(
    devices: Sequence[Mapping[str, Any]],
) -> bool:
    if not devices or not all(isinstance(device, dict) for device in devices):
        return False
    types = {
        str(device.get("type") or "").strip().lower()
        for device in devices
    }
    return "mps" in types and "cpu" not in types


@dataclass(frozen=True)
class RuntimeStatus:
    contract: str
    runtime_id: str
    state: Literal["provisionable", "verified_mps", "blocked"]
    kind: RuntimeKind | None
    endpoint: dict[str, Any]
    mps: dict[str, Any]
    completion_ready: bool
    reasons: tuple[PreflightReason, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "contract": self.contract,
            "runtime_id": self.runtime_id,
            "state": self.state,
            "kind": self.kind,
            "endpoint": self.endpoint,
            "mps": self.mps,
            "completion_ready": self.completion_ready,
            "reasons": [reason.as_dict() for reason in self.reasons],
        }


@dataclass(frozen=True)
class RuntimeDescriptor:
    kind: RuntimeKind
    url: str
    managed_root: Path | None = None
    models_root: Path | None = None
    filesystem_authority: Literal["verified_local", "unknown"] = "unknown"
    authorized_roots: tuple[Path, ...] = ()

    @property
    def local_host(self) -> bool:
        hostname = urlparse(self.url).hostname
        if hostname in {"localhost", "localhost.localdomain"}:
            return True
        if hostname is None:
            return False
        try:
            return ip_address(hostname).is_loopback
        except ValueError:
            return False


@dataclass(frozen=True)
class FolderCandidate:
    path: str
    exists: bool
    writable: bool | None
    usable: bool
    reason_code: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "exists": self.exists,
            "writable": self.writable,
            "usable": self.usable,
            "reason_code": self.reason_code,
        }


@dataclass(frozen=True)
class FolderResolution:
    runtime_kind: RuntimeKind
    folder: str
    local_host: bool
    filesystem_authority: str
    installable: bool
    selected_path: str | None
    candidates: tuple[FolderCandidate, ...]
    reason_code: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "runtime_kind": self.runtime_kind,
            "folder": self.folder,
            "local_host": self.local_host,
            "filesystem_authority": self.filesystem_authority,
            "installable": self.installable,
            "selected_path": self.selected_path,
            "candidates": [candidate.as_dict() for candidate in self.candidates],
            "reason_code": self.reason_code,
        }


@dataclass(frozen=True)
class PreflightReason:
    code: str
    blocking: bool
    message: str
    detected: Any = None
    required: Any = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "blocking": self.blocking,
            "message": self.message,
            "detected": self.detected,
            "required": self.required,
        }


@dataclass(frozen=True)
class RuntimePreflight:
    ok: bool
    available_bytes: int | None
    required_bytes: int
    reasons: tuple[PreflightReason, ...]
    python_probe: dict[str, Any] | None = field(default=None, repr=False)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "available_bytes": self.available_bytes,
            "required_bytes": self.required_bytes,
            "reasons": [reason.as_dict() for reason in self.reasons],
        }


@dataclass
class OperationStep:
    id: str
    status: OperationStatus = "pending"
    detail: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "status": self.status,
            "detail": self.detail,
        }


@dataclass
class RuntimeOperation:
    action: Literal["install", "repair", "update"]
    steps: list[OperationStep] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)
    status: OperationStatus = "pending"
    error: str | None = None
    cancel_requested: bool = False

    def cancel(self) -> None:
        self.cancel_requested = True

    def log(self, message: str) -> None:
        value = message.rstrip("\n")
        if value:
            self.logs.append(value)

    def as_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "status": self.status,
            "cancel_requested": self.cancel_requested,
            "steps": [step.as_dict() for step in self.steps],
            "logs": list(self.logs),
            "error": self.error,
        }


@dataclass(frozen=True)
class RuntimeDetection:
    kind: RuntimeKind
    reachable: bool
    installed: bool
    url: str
    managed_root: str | None
    comfy_revision: str | None
    custom_nodes: tuple[dict[str, str], ...]
    model_folders: dict[str, tuple[str, ...]]
    filesystem_authority: Literal["verified_local", "unknown"]
    renderer_devices: tuple[dict[str, Any], ...] = ()
    detail: str | None = None
    folder_paths_state: Literal["ok", "unavailable", "unsupported"] = "unavailable"

    def descriptor(self, runtime: ComfyRuntimeManager) -> RuntimeDescriptor:
        return RuntimeDescriptor(
            kind=self.kind,
            url=self.url,
            managed_root=Path(self.managed_root) if self.managed_root else None,
            models_root=runtime.models_root if self.kind == "managed" else None,
            filesystem_authority=self.filesystem_authority,
            authorized_roots=runtime.authorized_adopted_roots
            if self.kind == "adopted"
            else (),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "reachable": self.reachable,
            "installed": self.installed,
            "url": self.url,
            "managed_root": self.managed_root,
            "comfy_revision": self.comfy_revision,
            "custom_nodes": list(self.custom_nodes),
            "model_folders": {
                key: list(values) for key, values in self.model_folders.items()
            },
            "renderer_devices": list(self.renderer_devices),
            "filesystem_authority": self.filesystem_authority,
            "detail": self.detail,
            "folder_paths_state": self.folder_paths_state,
        }


def _safe_resolve(path: Path) -> Path | None:
    try:
        return path.resolve()
    except (OSError, RuntimeError, ValueError):
        return None


_SLOW_MOUNT_PREFIXES = ("/mnt/c", "/mnt/d", "/mnt/e")


def _is_slow_mount_path(value: str | Path) -> bool:
    text = str(value).replace("\\", "/").lower()
    return any(
        text == prefix or text.startswith(prefix + "/")
        for prefix in _SLOW_MOUNT_PREFIXES
    )


_STAT_ERRORS = (OSError, RuntimeError, ValueError)


def _safe_exists(path: Path) -> bool:
    try:
        return path.exists()
    except _STAT_ERRORS:
        return False


def _safe_is_dir(path: Path) -> bool:
    try:
        return path.is_dir()
    except _STAT_ERRORS:
        return False


def _nearest_existing(path: Path) -> Path | None:
    candidate = path
    while True:
        try:
            if candidate.exists():
                return candidate
        except _STAT_ERRORS:
            return None
        if candidate == candidate.parent:
            return None
        candidate = candidate.parent


def endpoint_identity(url: str) -> str:
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    hostname = parsed.hostname
    if scheme not in {"http", "https"} or hostname is None:
        raise ComfyRuntimeError(f"Invalid ComfyUI endpoint: {url}")
    if parsed.username is not None or parsed.password is not None:
        raise ComfyRuntimeError("ComfyUI endpoint must not contain userinfo.")
    if parsed.query or parsed.fragment:
        raise ComfyRuntimeError("ComfyUI endpoint must not contain query or fragment data.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ComfyRuntimeError(f"Invalid ComfyUI endpoint port: {url}") from exc
    if port is None:
        port = 443 if scheme == "https" else 80
    host = hostname.lower()
    rendered_host = f"[{host}]" if ":" in host else host
    path = posixpath.normpath(parsed.path or "/")
    if not path.startswith("/"):
        path = "/" + path
    if path != "/":
        path = path.rstrip("/")
    return f"{scheme}://{rendered_host}:{port}{'' if path == '/' else path}"


def _native_reported_absolute(path_value: str | Path) -> Path | None:
    raw = str(path_value)
    if raw.startswith("~") or "\x00" in raw:
        return None
    path = Path(raw)
    if os.name == "nt":
        return path if path.is_absolute() else None
    if path.is_absolute() and not re.match(r"^[A-Za-z]:[\\/]", raw):
        return path
    return None


def _native_absolute(path_value: str | Path) -> Path | None:
    return _native_reported_absolute(path_value)


def _contained(path: Path, root: Path) -> bool:
    resolved_root = _safe_resolve(root)
    if resolved_root is None:
        return False
    try:
        path.relative_to(resolved_root)
    except ValueError:
        return False
    return True


def _lexically_contained(path: Path, root: Path) -> bool:
    try:
        path.absolute().relative_to(root.absolute())
    except ValueError:
        return False
    return True


def _candidate(path_value: str | Path, authorized_roots: tuple[Path, ...]) -> FolderCandidate:
    raw = _native_absolute(path_value)
    if raw is None:
        return FolderCandidate(
            path=str(path_value),
            exists=False,
            writable=None,
            usable=False,
            reason_code="non_native_absolute_path",
        )
    path = _safe_resolve(raw)
    if path is None:
        return FolderCandidate(
            path=str(raw),
            exists=False,
            writable=None,
            usable=False,
            reason_code="path_unavailable",
        )
    try:
        from . import model_sources

        overlaps_read_only = model_sources.path_overlaps_read_only_source(path)
    except Exception:
        overlaps_read_only = True
    if overlaps_read_only:
        return FolderCandidate(
            path=str(path),
            exists=_safe_exists(path),
            writable=False,
            usable=False,
            reason_code="read_only_source",
        )
    if not any(_contained(path, root) for root in authorized_roots):
        return FolderCandidate(
            path=str(path),
            exists=_safe_exists(path),
            writable=None,
            usable=False,
            reason_code="outside_authority",
        )
    nearest = _nearest_existing(path)
    exists = _safe_exists(path)
    if nearest is None or not _safe_is_dir(nearest):
        return FolderCandidate(
            path=str(path),
            exists=exists,
            writable=False if nearest is not None else None,
            usable=False,
            reason_code="path_unavailable",
        )
    try:
        writable = os.access(nearest, os.W_OK | os.X_OK)
    except OSError:
        writable = False
    return FolderCandidate(
        path=str(path),
        exists=exists,
        writable=writable,
        usable=writable,
        reason_code="ready" if writable else "not_writable",
    )


def resolve_model_folder(
    runtime: RuntimeDescriptor,
    folder: str,
    *,
    reported_folders: Mapping[str, Sequence[str | Path]] | None = None,
) -> FolderResolution:
    """Resolve a model destination without guessing a remote server's filesystem.

    Managed runtimes use their explicit models root. Adopted runtimes use only
    paths reported by ComfyUI. Neither case writes a probe file.
    """
    if (
        not folder
        or folder in {".", ".."}
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", folder)
    ):
        raise ValueError("folder must be a single ComfyUI model folder name")
    if not runtime.local_host:
        return FolderResolution(
            runtime_kind=runtime.kind,
            folder=folder,
            local_host=False,
            filesystem_authority="unknown",
            installable=False,
            selected_path=None,
            candidates=(),
            reason_code="remote_filesystem_unknown",
        )
    if runtime.filesystem_authority != "verified_local":
        return FolderResolution(
            runtime_kind=runtime.kind,
            folder=folder,
            local_host=True,
            filesystem_authority="unknown",
            installable=False,
            selected_path=None,
            candidates=(),
            reason_code="filesystem_authority_unknown",
        )

    if runtime.kind == "managed":
        if runtime.models_root is None:
            return FolderResolution(
                runtime_kind=runtime.kind,
                folder=folder,
                local_host=True,
                filesystem_authority="verified_local",
                installable=False,
                selected_path=None,
                candidates=(),
                reason_code="managed_models_root_unknown",
            )
        values: Sequence[str | Path] = (runtime.models_root / folder,)
        authorized_roots = (runtime.models_root,)
    else:
        values = (reported_folders or {}).get(folder, ())
        authorized_roots = runtime.authorized_roots

    candidates = tuple(_candidate(value, authorized_roots) for value in values)
    selected = next((candidate for candidate in candidates if candidate.usable), None)
    if selected is not None:
        reason_code = "ready"
    elif not candidates:
        reason_code = "folder_not_reported"
    elif any(candidate.reason_code == "read_only_source" for candidate in candidates):
        reason_code = "read_only_source"
    elif any(candidate.reason_code == "not_writable" for candidate in candidates):
        reason_code = "not_writable"
    elif any(candidate.reason_code == "path_unavailable" for candidate in candidates):
        reason_code = "path_unavailable"
    else:
        reason_code = "unsafe_path"
    return FolderResolution(
        runtime_kind=runtime.kind,
        folder=folder,
        local_host=True,
        filesystem_authority="verified_local",
        installable=selected is not None,
        selected_path=selected.path if selected else None,
        candidates=candidates,
        reason_code=reason_code,
    )


class SubprocessRunner:
    @staticmethod
    def _posix_group_alive(process: Any) -> bool:
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True

    @classmethod
    async def _wait_posix_group(cls, process: Any, timeout: float) -> bool:
        deadline = asyncio.get_running_loop().time() + timeout
        while cls._posix_group_alive(process):
            if asyncio.get_running_loop().time() >= deadline:
                return False
            await asyncio.sleep(0.05)
        return True

    @staticmethod
    async def _terminate(process: Any) -> None:
        if WINDOWS:
            try:
                result = await asyncio.to_thread(
                    subprocess.run,
                    ("taskkill", "/PID", str(process.pid), "/T", "/F"),
                    capture_output=True,
                    check=False,
                    timeout=10,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise ComfyRuntimeProcessTreeError(
                    "Windows process tree could not be terminated safely."
                ) from exc
            if result.returncode != 0:
                raise ComfyRuntimeProcessTreeError(
                    "Windows process tree did not terminate completely."
                )
            try:
                await asyncio.wait_for(process.wait(), timeout=5)
            except TimeoutError as exc:
                raise ComfyRuntimeProcessTreeError(
                    "Windows child did not exit after process-tree termination."
                ) from exc
            return
        else:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGTERM)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(process.wait(), timeout=5)
        if await SubprocessRunner._wait_posix_group(process, 1):
            return
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(process.wait(), timeout=5)
        if not await SubprocessRunner._wait_posix_group(process, 5):
            raise ComfyRuntimeProcessTreeError(
                "Managed subprocess group did not terminate completely."
            )

    @classmethod
    async def _terminate_uninterruptibly(cls, process: Any) -> None:
        termination = asyncio.create_task(cls._terminate(process))
        while not termination.done():
            try:
                await asyncio.shield(termination)
            except asyncio.CancelledError:
                continue
        await termination

    async def run(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        operation: RuntimeOperation,
    ) -> None:
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("GIT_", "PIP_", "PYTHON"))
        }
        env.setdefault("GIT_TERMINAL_PROMPT", "0")
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        env["GIT_CONFIG_GLOBAL"] = os.devnull
        env.setdefault("PIP_DISABLE_PIP_VERSION_CHECK", "1")
        command = list(argv)
        if Path(command[0]).name == "git":
            command[1:1] = ("-c", f"core.hooksPath={os.devnull}")
        kwargs: dict[str, Any] = {
            "cwd": cwd,
            "env": env,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
        }
        if not WINDOWS:
            kwargs["start_new_session"] = True
        process = await asyncio.create_subprocess_exec(*command, **kwargs)

        async def read_output() -> None:
            assert process.stdout is not None
            while line := await process.stdout.readline():
                operation.log(line.decode("utf-8", "replace"))

        reader = asyncio.create_task(read_output())
        cancelled = False
        try:
            while process.returncode is None:
                if operation.cancel_requested:
                    cancelled = True
                    await self._terminate(process)
                    raise ComfyRuntimeCancelled("ComfyUI runtime operation was cancelled.")
                try:
                    await asyncio.wait_for(process.wait(), timeout=0.1)
                except TimeoutError:
                    continue
        except asyncio.CancelledError:
            cancelled = True
            operation.cancel()
            await self._terminate_uninterruptibly(process)
            raise
        finally:
            if cancelled:
                reader.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await reader
            else:
                try:
                    await asyncio.wait_for(reader, timeout=2)
                except TimeoutError:
                    reader.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await reader

        if process.returncode:
            operation.log(f"command exited with status {process.returncode}")
            raise ComfyRuntimeCommandError(
                f"Managed runtime command failed with status {process.returncode}: "
                f"{Path(argv[0]).name}"
            )


class ComfyRuntimeManager:
    """Discover, adopt, and maintain a Kiyora-owned ComfyUI installation."""

    _active_destinations: ClassVar[set[str]] = set()

    def __init__(
        self,
        *,
        url: str = config.COMFY_URL,
        data_dir: Path = config.DATA_DIR,
        state_dir: Path = config.STATE_DIR,
        models_root: Path = config.MODELS_DIR,
        input_dir: Path = config.COMFY_INPUT_DIR,
        spec: ManagedRuntimeSpec = DEFAULT_RUNTIME_SPEC,
        runner: Any | None = None,
        python_executable: str | None = None,
    ) -> None:
        self.url = url
        self.data_dir_supplied = Path(data_dir).expanduser().absolute()
        self.state_dir_supplied = Path(state_dir).expanduser().absolute()
        self.models_root_supplied = Path(models_root).expanduser().absolute()
        self.input_dir_supplied = Path(input_dir).expanduser().absolute()
        self.data_dir = self.data_dir_supplied.resolve()
        self.state_dir = self.state_dir_supplied.resolve()
        self.models_root = self.models_root_supplied.resolve()
        self.input_dir = self.input_dir_supplied.resolve()
        self.managed_root_supplied = self.data_dir_supplied / "comfyui"
        self.managed_root = self.managed_root_supplied.resolve()
        self.marker_path = self.managed_root / ".kiyora-comfy-runtime.json"
        self.state_path = self.state_dir / "services" / "comfy-runtime.json"
        self.spec = spec
        self.runner = runner or SubprocessRunner()
        self._explicit_python_executable = python_executable
        self._resolved_mps_python: tuple[str, dict[str, Any]] | None = None
        self.python_executable = python_executable or sys.executable
        self.authorized_adopted_roots: tuple[Path, ...] = ()
        self.retained_paths = (
            (
                "data",
                self.data_dir_supplied,
            ),
            (
                "state",
                self.state_dir_supplied,
            ),
            (
                "models",
                self.models_root_supplied,
            ),
            (
                "input",
                self.input_dir_supplied,
            ),
            *config.application_path_candidates(),
        )

    @property
    def url(self) -> str:
        return self._url

    @url.setter
    def url(self, value: str) -> None:
        parsed = urlparse(value)
        normalized = endpoint_identity(value)
        self._managed_port_explicit = parsed.port is not None
        self._url = normalized

    @property
    def python_path(self) -> Path:
        executable = "python.exe" if os.name == "nt" else "python"
        relative = (
            Path(".venv/Scripts") / executable
            if os.name == "nt"
            else Path(".venv/bin") / executable
        )
        return self.managed_root / relative

    @property
    def model_paths_file(self) -> Path:
        return self.managed_root / "kiyora-extra-model-paths.json"

    @property
    def _destination_key(self) -> str:
        return str(self.managed_root)

    def _managed_listener_error(self) -> str | None:
        parsed = urlparse(self.url)
        if (
            parsed.scheme == "http"
            and parsed.path in {"", "/"}
            and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
            and self._managed_port_explicit
            and parsed.port is not None
            and parsed.port > 0
        ):
            return None
        return (
            "Managed ComfyUI requires an explicit direct loopback HTTP endpoint "
            "with a non-zero port and no reverse-proxy base path."
        )

    @staticmethod
    def _check_operation_cancelled(operation: RuntimeOperation) -> None:
        if not operation.cancel_requested:
            return
        operation.status = "cancelled"
        operation.error = "cancelled"
        raise ComfyRuntimeCancelled("ComfyUI runtime operation was cancelled.")

    @property
    def _lease_path(self) -> Path:
        digest = hashlib.sha256(self._destination_key.encode("utf-8")).hexdigest()
        return (
            Path(tempfile.gettempdir())
            / f"kiyora-{os.getuid() if hasattr(os, 'getuid') else 'runtime'}"
            / "runtime-leases"
            / f"{digest}.lock"
        )

    def _acquire_file_lease(self) -> int:
        try:
            self._lease_path.parent.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(
                self._lease_path,
                os.O_CREAT | os.O_RDWR,
                0o600,
            )
        except OSError as exc:
            raise ComfyRuntimeLeaseError(
                f"Could not open the managed runtime lease: {exc}"
            ) from exc
        try:
            try:
                if WINDOWS:
                    import msvcrt

                    os.lseek(descriptor, 0, os.SEEK_SET)
                    if os.fstat(descriptor).st_size == 0:
                        os.write(descriptor, b"\0")
                    os.lseek(descriptor, 0, os.SEEK_SET)
                    msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK}:
                    raise ComfyRuntimeLeaseContended(
                        f"Another operation owns the managed runtime: {self.managed_root}"
                    ) from exc
                raise ComfyRuntimeLeaseError(
                    f"Could not lock the managed runtime lease: {exc}"
                ) from exc
            try:
                os.ftruncate(descriptor, 0)
                os.write(descriptor, f"{os.getpid()}\n".encode("ascii"))
            except OSError as exc:
                raise ComfyRuntimeLeaseError(
                    f"Could not record the managed runtime lease: {exc}"
                ) from exc
            return descriptor
        except BaseException:
            os.close(descriptor)
            raise

    @staticmethod
    def _release_file_lease(descriptor: int) -> None:
        if WINDOWS:
            import msvcrt

            os.lseek(descriptor, 0, os.SEEK_SET)
            with contextlib.suppress(OSError):
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            with contextlib.suppress(OSError):
                fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)

    @asynccontextmanager
    async def destination_lease(self, operation: RuntimeOperation | None = None):
        while True:
            if operation is not None and operation.cancel_requested:
                operation.status = "cancelled"
                operation.error = "cancelled"
                raise ComfyRuntimeCancelled("ComfyUI runtime operation was cancelled.")
            if self._destination_key in self._active_destinations:
                await asyncio.sleep(0.05)
                continue
            try:
                descriptor = self._acquire_file_lease()
            except ComfyRuntimeLeaseContended:
                await asyncio.sleep(0.05)
                continue
            self._active_destinations.add(self._destination_key)
            break
        try:
            yield
        finally:
            self._active_destinations.discard(self._destination_key)
            self._release_file_lease(descriptor)

    def launch_reservation(self) -> AbstractContextManager[None]:
        @contextlib.contextmanager
        def reserve():
            if self._destination_key in self._active_destinations:
                raise ComfyRuntimeLeaseError(
                    f"Managed runtime is busy: {self.managed_root}"
                )
            descriptor = self._acquire_file_lease()
            self._active_destinations.add(self._destination_key)
            try:
                yield
            finally:
                self._active_destinations.discard(self._destination_key)
                self._release_file_lease(descriptor)

        return reserve()

    def _runtime_marker(self) -> dict[str, Any] | None:
        if self.marker_path.is_symlink():
            raise ComfyRuntimeOwnershipError(
                f"Managed ComfyUI marker is a symlink: {self.marker_path}"
            )
        try:
            payload = json.loads(self.marker_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, json.JSONDecodeError) as exc:
            raise ComfyRuntimeOwnershipError(
                f"Managed ComfyUI marker is unreadable: {self.marker_path}"
            ) from exc
        if (
            not isinstance(payload, dict)
            or payload.get("schema_version") != RUNTIME_SCHEMA_VERSION
            or payload.get("kind") != "managed"
            or payload.get("managed_root") != str(self.managed_root)
        ):
            raise ComfyRuntimeOwnershipError(
                "Managed ComfyUI marker does not match the configured runtime root."
            )
        return payload

    def _state(self) -> dict[str, Any]:
        if self.state_path.is_symlink():
            raise ComfyRuntimeError(f"Runtime state is a symlink: {self.state_path}")
        try:
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, json.JSONDecodeError) as exc:
            raise ComfyRuntimeError(f"Runtime state is unreadable: {self.state_path}") from exc
        return payload if isinstance(payload, dict) else {}

    def _write_json(self, path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with temporary.open("x", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")
            os.replace(temporary, path)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise

    async def _http_json(self, path: str) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=3.0) as client:
            response = await client.get(self.url + path)
            response.raise_for_status()
        try:
            payload = response.json()
        except ValueError as exc:
            raise ComfyRuntimeError(
                f"ComfyUI returned invalid JSON from {path}."
            ) from exc
        if not isinstance(payload, dict):
            raise ComfyRuntimeError(f"ComfyUI returned an invalid object from {path}.")
        return payload

    @staticmethod
    def normalize_model_folders(payload: dict[str, Any]) -> dict[str, tuple[str, ...]]:
        """Normalize a folder-path payload without touching the local filesystem."""
        raw = payload.get("folder_paths", payload)
        if not isinstance(raw, dict):
            return {}
        folders: dict[str, tuple[str, ...]] = {}
        for key, value in raw.items():
            if not isinstance(key, str):
                continue
            values = value
            if (
                isinstance(values, list)
                and values
                and isinstance(values[0], list)
            ):
                values = values[0]
            if isinstance(values, (str, Path)):
                values = [values]
            if not isinstance(values, list):
                continue
            paths = tuple(
                str(item) for item in values if isinstance(item, (str, Path))
            )
            if paths:
                folders[key] = paths
        return folders

    async def detect(self, *, managed_process_owned: bool = False) -> RuntimeDetection:
        renderer_devices: tuple[dict[str, Any], ...] = ()
        try:
            stats = await self._http_json("/system_stats")
            raw_devices = stats.get("devices")
            if isinstance(raw_devices, list):
                renderer_devices = tuple(
                    dict(device)
                    for device in raw_devices
                    if isinstance(device, dict)
                )
            reachable = True
            detail = None
        except (httpx.HTTPError, ComfyRuntimeError, TimeoutError) as exc:
            reachable = False
            detail = exc.__class__.__name__

        folders: dict[str, tuple[str, ...]] = {}
        folder_paths_state: Literal["ok", "unavailable", "unsupported"] = "unavailable"
        if reachable:
            try:
                folders = self.normalize_model_folders(
                    await self._http_json("/internal/folder_paths")
                )
                folder_paths_state = "ok"
            except httpx.HTTPStatusError as exc:
                folders = {}
                folder_paths_state = (
                    "unsupported"
                    if exc.response.status_code in {404, 405, 501}
                    else "unavailable"
                )
            except (httpx.HTTPError, ComfyRuntimeError, TimeoutError):
                folders = {}
                folder_paths_state = "unavailable"

        marker = self._runtime_marker()
        marker_is_current_endpoint = (
            marker is not None
            and marker.get("endpoint") == endpoint_identity(self.url)
        )
        if marker_is_current_endpoint and managed_process_owned:
            kind: RuntimeKind = "managed"
            authority: Literal["verified_local", "unknown"] = "verified_local"
        else:
            kind = "adopted"
            authority = "unknown"

        state = self._state()
        self.authorized_adopted_roots = ()
        roots = state.get("authorized_roots") if isinstance(state, dict) else None
        saved_endpoint = state.get("endpoint") if isinstance(state, dict) else None
        if (
            kind == "adopted"
            and state.get("kind") == "adopted"
            and saved_endpoint == endpoint_identity(self.url)
            and isinstance(roots, list)
        ):
            valid_roots = []
            for value in roots:
                if _is_slow_mount_path(value):
                    continue
                path = _native_reported_absolute(value) if isinstance(value, str) else None
                if path is not None:
                    resolved = _safe_resolve(path)
                    if resolved is not None:
                        valid_roots.append(resolved)
            self.authorized_adopted_roots = tuple(valid_roots)
            if len(valid_roots) == len(roots) and valid_roots:
                authority = "verified_local"

        # A local ComfyUI that reports folders inside Kiyora's explicitly
        # configured models directory is using the directory Kiyora manages.
        # Authorize that root so verify/install/repair can target it without
        # requiring a separate adoption state file.
        if (
            kind == "adopted"
            and authority != "verified_local"
            and reachable
            and self.models_root.is_dir()
            and RuntimeDescriptor(kind="adopted", url=self.url).local_host
        ):
            configured_root = _safe_resolve(self.models_root)
            if configured_root is not None:
                for values in folders.values():
                    matched = False
                    for value in values:
                        if _is_slow_mount_path(value):
                            continue
                        path = _native_reported_absolute(value)
                        if path is None:
                            continue
                        resolved = _safe_resolve(path)
                        if resolved is None:
                            continue
                        if (
                            resolved == configured_root
                            or configured_root in resolved.parents
                        ):
                            matched = True
                            break
                    if matched:
                        self.authorized_adopted_roots = (configured_root,)
                        authority = "verified_local"
                        break

        return RuntimeDetection(
            kind=kind,
            reachable=reachable,
            installed=marker_is_current_endpoint,
            url=self.url,
            managed_root=str(self.managed_root) if marker_is_current_endpoint else None,
            comfy_revision=(
                marker.get("comfyui", {}).get("revision")
                if marker_is_current_endpoint and isinstance(marker, dict)
                else None
            ),
            custom_nodes=tuple(
                node
                for node in marker.get("custom_nodes", ())
                if isinstance(node, dict)
            ) if marker_is_current_endpoint and isinstance(marker, dict) else (),
            model_folders=folders,
            renderer_devices=renderer_devices,
            filesystem_authority=authority,
            detail=detail,
            folder_paths_state=folder_paths_state,
        )

    async def adopt(
        self,
        *,
        authorized_roots: Sequence[Path] = (),
    ) -> RuntimeDetection:
        detected = await self.detect()
        if not detected.reachable:
            raise ComfyRuntimeError(f"Cannot adopt unreachable ComfyUI at {self.url}.")
        descriptor = RuntimeDescriptor(kind="adopted", url=self.url)
        if authorized_roots and not descriptor.local_host:
            raise ComfyRuntimeOwnershipError(
                "Filesystem authority cannot be configured for a remote ComfyUI URL."
            )
        native_roots = tuple(_native_reported_absolute(path) for path in authorized_roots)
        if any(path is None for path in native_roots):
            raise ComfyRuntimeError(
                "Adopted filesystem authority must use native absolute paths."
            )
        roots = tuple(path.resolve() for path in native_roots if path is not None)
        if any(not path.is_dir() for path in roots):
            raise ComfyRuntimeError(
                "Adopted filesystem authority must contain existing directories."
            )
        self._write_json(
            self.state_path,
            {
                "schema_version": RUNTIME_SCHEMA_VERSION,
                "kind": "adopted",
                "url": endpoint_identity(self.url),
                "endpoint": endpoint_identity(self.url),
                "authorized_roots": [str(path) for path in roots],
            },
        )
        self.authorized_adopted_roots = roots
        return replace(
            detected,
            kind="adopted",
            filesystem_authority="verified_local" if roots else "unknown",
        )

    def preflight(self, *, required_bytes: int | None = None) -> RuntimePreflight:
        required = required_bytes or self.spec.minimum_free_bytes
        reasons: list[PreflightReason] = []
        listener_error = self._managed_listener_error()
        if listener_error is not None:
            reasons.append(PreflightReason(
                "managed_endpoint_unsupported",
                True,
                listener_error,
                self.url,
                "loopback HTTP URL with no base path",
            ))
        stale_staging = sorted(
            path
            for pattern in (
                f".{self.managed_root.name}.installing-*",
                f".{self.managed_root.name}.repair-*",
                f".{self.managed_root.name}.backup-*",
            )
            for path in self.managed_root.parent.glob(pattern)
            if path.exists() or path.is_symlink()
        )
        if stale_staging:
            reasons.append(PreflightReason(
                "managed_staging_unresolved",
                True,
                "A previous managed runtime operation left quarantined staging data.",
                [str(path) for path in stale_staging],
                "manual inspection or completed cleanup",
            ))
        repair_layout = self.marker_path.exists()
        if self.managed_root.exists() and self.marker_path.exists() is False:
            reasons.append(PreflightReason(
                "unmanaged_runtime_path",
                True,
                "The managed runtime path already exists without a Kiyora marker.",
                str(self.managed_root),
                "absent or managed",
            ))
        reasons.extend(self._validate_managed_write_layout(repair=repair_layout))
        state = self._state()
        roots = state.get("authorized_roots") if state.get("kind") == "adopted" else ()
        if isinstance(roots, list):
            for value in roots:
                if not isinstance(value, str):
                    continue
                root = Path(value).resolve()
                if self._paths_overlap(self.managed_root, root):
                    reasons.append(PreflightReason(
                        "managed_path_overlaps_adopted",
                        True,
                        "Managed runtime operations cannot overlap an adopted filesystem root.",
                        str(self.managed_root),
                        str(root),
                    ))
        try:
            self.managed_root.relative_to(self.data_dir)
        except ValueError:
            reasons.append(PreflightReason(
                "runtime_root_outside_data",
                True,
                "The managed runtime root must stay beneath the Kiyora data directory.",
                str(self.managed_root),
                str(self.data_dir),
            ))
        nearest = _nearest_existing(self.managed_root.parent)
        if nearest is None or not nearest.is_dir():
            available = None
            reasons.append(PreflightReason(
                "runtime_destination_unavailable",
                True,
                "No usable directory exists above the managed runtime path.",
                str(self.managed_root),
                "directory",
            ))
        else:
            try:
                available = shutil.disk_usage(nearest).free
            except OSError as exc:
                available = None
                reasons.append(PreflightReason(
                    "runtime_disk_unknown",
                    True,
                    f"Could not inspect runtime disk capacity: {exc.__class__.__name__}.",
                    str(nearest),
                    required,
                ))
        if nearest is not None and not os.access(nearest, os.W_OK | os.X_OK):
            reasons.append(PreflightReason(
                "runtime_destination_not_writable",
                True,
                "The managed runtime destination is not writable.",
                str(nearest),
                True,
            ))
        if available is not None and available < required:
            reasons.append(PreflightReason(
                "insufficient_runtime_disk",
                True,
                "The managed runtime does not fit in available disk space.",
                available,
                required,
            ))
        if shutil.which("git") is None:
            reasons.append(PreflightReason(
                "git_unavailable",
                True,
                "git is required for pinned managed ComfyUI installation.",
                None,
                "git",
            ))
        if (
            self.spec.runtime_id != MACOS_MPS_RUNTIME_ID
            and not Path(self.python_executable).exists()
        ):
            reasons.append(PreflightReason(
                "python_unavailable",
                True,
                "Python is required to create the managed runtime environment.",
                self.python_executable,
                "python",
            ))
        try:
            cuda = self._driver_cuda_version()
        except hardware.NvidiaDriverUnreadable as exc:
            cuda = None
            reasons.append(PreflightReason(
                "nvidia_driver_unknown",
                True,
                str(exc),
            ))
        if cuda is not None and cuda < (12,):
            reasons.append(PreflightReason(
                "nvidia_driver_unsupported",
                True,
                "The NVIDIA driver is too old for the managed runtime's PyTorch; "
                "CUDA 12 or newer is required.",
                ".".join(str(part) for part in cuda),
                "12.0",
            ))
        if self.spec.runtime_id == MACOS_MPS_RUNTIME_ID:
            platform_probe = self._host_platform_probe()
            if platform_probe["system"] != "darwin":
                reasons.append(PreflightReason(
                    "mps_host_unsupported",
                    True,
                    "Native arm64 Apple Silicon with macOS 14+ is required.",
                    platform_probe["system"],
                    "darwin",
                ))
            if platform_probe["machine"] != "arm64":
                reasons.append(PreflightReason(
                    "mps_architecture_unsupported",
                    True,
                    "The managed MPS runtime requires a native arm64 Python host.",
                    platform_probe["machine"],
                    "arm64",
                ))
            minimum = self.spec.minimum_macos_version
            if (
                minimum is not None
                and (
                    platform_probe["macos_version"] is None
                    or platform_probe["macos_version"] < minimum
                )
            ):
                reasons.append(PreflightReason(
                    "mps_macos_version_unsupported",
                    True,
                    "The managed MPS runtime requires macOS 14.0 or newer.",
                    (
                        ".".join(str(value) for value in platform_probe["macos_version"])
                        if platform_probe["macos_version"]
                        else None
                    ),
                    ".".join(str(value) for value in minimum),
                ))
            expected = self.spec.python_version
            _interpreter_path, interpreter = self._resolve_mps_python()
            if self._mps_python_verified(interpreter) is False:
                uv = self._uv_executable()
                if (
                    self._explicit_python_executable is None
                    and uv is not None
                ):
                    reasons.append(PreflightReason(
                        "mps_python_uv_download_planned",
                        False,
                        (
                            "Python 3.12 is not available for managed ComfyUI. "
                            "Setup will download it with uv for ComfyUI only; "
                            "Kiyora's current Python is unchanged."
                        ),
                        uv,
                        expected,
                    ))
                elif self._explicit_python_executable is None:
                    reasons.append(PreflightReason(
                        "python_unavailable",
                        True,
                        (
                            "Kiyora can run on the current Python, but managed "
                            "ComfyUI on macOS needs native arm64 Python 3.12 "
                            "alongside it. Nothing needs to be replaced."
                        ),
                        interpreter.get("candidate") or None,
                        expected,
                    ))
                elif interpreter.get("error"):
                    reasons.append(PreflightReason(
                        "mps_python_unverified",
                        True,
                        (
                            "The explicit interpreter could not prove a native "
                            "compatible Python runtime for managed ComfyUI."
                        ),
                        interpreter.get("error"),
                        expected,
                    ))
                elif (
                    expected is not None
                    and interpreter.get("version") != expected
                ):
                    reasons.append(PreflightReason(
                        "mps_python_version_unsupported",
                        True,
                        (
                            "The explicit interpreter does not match the pinned "
                            "Python minor version required by managed ComfyUI."
                        ),
                        interpreter.get("version"),
                        expected,
                    ))
                elif interpreter.get("machine") != "arm64":
                    reasons.append(PreflightReason(
                        "mps_python_architecture_unsupported",
                        True,
                        (
                            "The explicit managed MPS interpreter must be native "
                            "arm64, not Rosetta."
                        ),
                        interpreter.get("machine"),
                        "arm64",
                    ))
        return RuntimePreflight(
            ok=not any(reason.blocking for reason in reasons),
            available_bytes=available,
            required_bytes=required,
            reasons=tuple(reasons),
            python_probe=interpreter if self.spec.runtime_id == MACOS_MPS_RUNTIME_ID else None,
        )

    def _driver_cuda_version(self) -> tuple[int, ...] | None:
        """NVIDIA driver CUDA version on Linux x86_64, or None when not applicable."""
        if (
            self.spec.runtime_id == MACOS_MPS_RUNTIME_ID
            or sys.platform != "linux"
            or platform.machine().lower() != "x86_64"
        ):
            return None
        version = hardware.nvidia_driver_cuda_version()
        return tuple(int(part) for part in version.split(".")) if version else None

    @staticmethod
    def _macos_version() -> tuple[int, ...] | None:
        raw = platform.mac_ver()[0]
        if not raw:
            return None
        try:
            return tuple(int(part) for part in raw.split("."))
        except ValueError:
            return None

    def _host_platform_probe(self) -> dict[str, Any]:
        version = self._macos_version()
        return {
            "system": sys.platform,
            "machine": platform.machine().lower(),
            "macos_version": version,
        }

    def _python_interpreter_probe(self, candidate: str) -> dict[str, Any]:
        script = (
            "import json,platform,sys;"
            "print(json.dumps({'version':[sys.version_info.major,"
            "sys.version_info.minor],'machine':platform.machine().lower(),"
            "'executable':sys.executable}))"
        )
        try:
            result = subprocess.run(
                (candidate, "-IB", "-c", script),
                capture_output=True,
                text=True,
                check=False,
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return {"error": exc.__class__.__name__}
        if result.returncode != 0:
            return {"error": "python_probe_failed"}
        try:
            payload = json.loads(result.stdout.strip().splitlines()[-1])
        except (IndexError, json.JSONDecodeError):
            return {"error": "python_probe_invalid"}
        version = payload.get("version")
        payload["version"] = (
            tuple(version)
            if isinstance(version, list)
            and len(version) >= 2
            and all(isinstance(item, int) for item in version[:2])
            else None
        )
        return payload

    def _mps_python_verified(self, probe: Mapping[str, Any]) -> bool:
        return (
            not probe.get("error")
            and probe.get("version") == self.spec.python_version
            and probe.get("machine") == "arm64"
        )

    @staticmethod
    def _uv_executable() -> str | None:
        return shutil.which("uv")

    @staticmethod
    def _uv_python_find(uv: str, version: str) -> str | None:
        try:
            result = subprocess.run(
                (uv, "python", "find", "--system", "--no-python-downloads", version),
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if result.returncode != 0:
            return None
        candidate = result.stdout.strip()
        return candidate if candidate and "\n" not in candidate else None

    def _clear_mps_python_cache(self) -> None:
        self._resolved_mps_python = None

    def _resolve_mps_python(self) -> tuple[str | None, dict[str, Any]]:
        if self._resolved_mps_python is not None:
            executable, probe = self._resolved_mps_python
            return executable, dict(probe)

        if self._explicit_python_executable is not None:
            candidates = (self._explicit_python_executable,)
            deferred_uv: tuple[str, str] | None = None
        else:
            candidates = (
                sys.executable,
                shutil.which("python3.12"),
                "/opt/homebrew/bin/python3.12",
            )
            uv = self._uv_executable()
            deferred_uv = (
                (
                    uv,
                    ".".join(str(value) for value in self.spec.python_version or ()),
                )
                if uv
                else None
            )

        last_probe: dict[str, Any] = {
            "error": "python_unavailable",
            "candidate": candidates[0] if candidates else None,
        }
        for candidate in dict.fromkeys(
            value for value in candidates if isinstance(value, str) and value
        ):
            probe = dict(self._python_interpreter_probe(candidate))
            probe.setdefault("candidate", candidate)
            last_probe = probe
            if self._mps_python_verified(probe):
                self._resolved_mps_python = (candidate, probe)
                return candidate, probe
        if deferred_uv is not None:
            uv, version = deferred_uv
            candidate = self._uv_python_find(uv, version)
            if candidate and candidate not in candidates:
                probe = dict(self._python_interpreter_probe(candidate))
                probe.setdefault("candidate", candidate)
                last_probe = probe
                if self._mps_python_verified(probe):
                    self._resolved_mps_python = (candidate, probe)
                    return candidate, probe
        return None, last_probe

    async def _ensure_mps_install_python(
        self,
        root: Path,
        operation: RuntimeOperation,
        *,
        step_prefix: str,
    ) -> str:
        candidate, interpreter = await asyncio.to_thread(self._resolve_mps_python)
        if candidate is not None and self._mps_python_verified(interpreter):
            return candidate
        uv = self._uv_executable()
        if self._explicit_python_executable is not None or uv is None:
            raise ComfyRuntimePreflightError(
                "Managed ComfyUI requires a verified native arm64 Python 3.12."
            )
        try:
            await self._run_step(
                operation,
                f"{step_prefix}.python",
                (uv, "python", "install", "3.12"),
                root,
            )
        except ComfyRuntimeCancelled:
            raise
        except (ComfyRuntimeCommandError, OSError) as exc:
            raise ComfyRuntimeCommandError(
                "uv could not download Python 3.12 for managed ComfyUI on macOS; "
                "install Python 3.12 with Homebrew or repair uv, then run setup "
                "again."
            ) from exc
        self._clear_mps_python_cache()
        candidate = await asyncio.to_thread(
            self._uv_python_find,
            uv,
            "3.12",
        )
        interpreter = (
            dict(
                await asyncio.to_thread(
                    self._python_interpreter_probe,
                    candidate,
                )
            )
            if candidate
            else {"error": "python_unavailable"}
        )
        if candidate:
            interpreter.setdefault("candidate", candidate)
        if not self._mps_python_verified(interpreter) or candidate is None:
            raise ComfyRuntimeCommandError(
                "uv reported Python 3.12 installed, but Kiyora could not verify a "
                "native arm64 interpreter for managed ComfyUI."
            )
        self._resolved_mps_python = (candidate, interpreter)
        return candidate

    @staticmethod
    def _public_platform_probe(probe: Mapping[str, Any]) -> dict[str, Any]:
        version = probe.get("macos_version")
        return {
            "system": probe.get("system"),
            "machine": probe.get("machine"),
            "macos_version": (
                ".".join(str(item) for item in version)
                if isinstance(version, tuple)
                else None
            ),
        }

    async def plan(
        self,
        *,
        managed_process_owned: bool = False,
    ) -> RuntimePlan:
        if self.spec.runtime_id != MACOS_MPS_RUNTIME_ID:
            raise ComfyRuntimeError(
                "The T029 plan seam is only available for the macOS MPS runtime."
            )
        preflight = await asyncio.to_thread(self.preflight)
        detection = await self.detect(
            managed_process_owned=managed_process_owned,
        )
        host_codes = {
            "mps_host_unsupported",
            "mps_architecture_unsupported",
            "mps_macos_version_unsupported",
            "mps_python_unverified",
            "mps_python_version_unsupported",
            "mps_python_architecture_unsupported",
            "python_unavailable",
        }
        blocking = [
            reason
            for reason in preflight.reasons
            if reason.blocking and reason.code in host_codes
        ]
        reasons = tuple(preflight.reasons)
        marker = self._runtime_marker()
        if (
            detection.reachable
            and detection.kind == "managed"
            and managed_process_owned
            and not blocking
        ):
            reuse_error = await asyncio.to_thread(
                self._managed_start_only_error,
                marker,
            )
            if reuse_error is None:
                actions = ("reuse_managed",)
                state: Literal["provisionable", "blocked"] = "provisionable"
            else:
                actions = ()
                state = "blocked"
                reasons += (reuse_error,)
        elif detection.reachable and marker is not None and not managed_process_owned:
            actions = ()
            state = "blocked"
            reasons += (
                PreflightReason(
                    "mps_managed_process_unverified",
                    True,
                    "The reachable endpoint is not proven to be the managed Kiyora process.",
                    detection.url,
                    "managed process ownership",
                ),
            )
        elif detection.reachable:
            actions = ()
            state = "blocked"
            reasons += (
                PreflightReason(
                    "mps_external_runtime_unverified",
                    True,
                    (
                        "A reachable renderer is not proven to be this managed "
                        "MPS runtime; use an explicit managed endpoint or "
                        "adoption flow with independently verified filesystem "
                        "authority and runtime provenance."
                    ),
                    {
                        "kind": detection.kind,
                        "devices": list(detection.renderer_devices),
                        "url": detection.url,
                    },
                    "verified managed MPS runtime",
                ),
            )
        elif detection.installed and marker is not None:
            reuse_error = await asyncio.to_thread(
                self._managed_start_only_error,
                marker,
            )
            if reuse_error is None:
                actions = ("start_managed",)
                state = "provisionable"
                reasons += (
                    PreflightReason(
                        "mps_managed_runtime_reuse",
                        False,
                        (
                            "A matching owned managed runtime is installed and "
                            "only needs to be started; no reinstall is planned."
                        ),
                        detection.managed_root,
                        "managed endpoint start",
                    ),
                )
            else:
                actions = ()
                state = "blocked"
                reasons += (reuse_error,)
        elif preflight.ok:
            actions = ("install_managed",)
            state = "provisionable"
        else:
            actions = ()
            state = "blocked"
        if actions != ("install_managed",):
            reasons = tuple(
                reason
                for reason in reasons
                if reason.code != "mps_python_uv_download_planned"
            )
        preflight_payload = preflight.as_dict()
        if actions != ("install_managed",):
            preflight_payload["reasons"] = [
                reason
                for reason in preflight_payload["reasons"]
                if reason.get("code") != "mps_python_uv_download_planned"
            ]
        platform_probe = await asyncio.to_thread(self._host_platform_probe)
        interpreter = preflight.python_probe or {}
        if interpreter.get("version") is not None:
            platform_probe = {
                **platform_probe,
                "python_version": ".".join(
                    str(item) for item in interpreter["version"]
                ),
                "python_machine": interpreter.get("machine"),
                "python_executable": interpreter.get("executable"),
            }
        else:
            platform_probe = {**platform_probe, "python_version": None}
        return RuntimePlan(
            contract="kiyora-comfy-runtime-plan-v1",
            runtime_id=self.spec.runtime_id,
            state=state,
            platform=self._public_platform_probe(platform_probe)
            | {
                key: platform_probe[key]
                for key in (
                    "python_version",
                    "python_machine",
                    "python_executable",
                )
                if key in platform_probe
            },
            spec=self.spec.as_dict(),
            preflight=preflight_payload,
            actions=actions,
            existing_runtime=(
                detection.as_dict()
                if detection.reachable or detection.installed
                else None
            ),
            reasons=reasons,
        )

    def _managed_start_only_error(
        self,
        marker: dict[str, Any] | None,
    ) -> PreflightReason | None:
        if marker is None:
            return PreflightReason(
                "mps_managed_runtime_unowned",
                True,
                "A managed start requires a verified Kiyora runtime marker.",
                self.marker_path,
                "verified managed marker",
            )
        listener_error = self._managed_listener_error()
        if listener_error is not None:
            return PreflightReason(
                "mps_managed_runtime_repair_required",
                True,
                f"Managed runtime is not launchable: {listener_error}",
                self.url,
                "valid direct loopback endpoint",
            )
        layout_errors = self._validate_managed_write_layout(repair=True)
        if layout_errors:
            reason = layout_errors[0]
            return PreflightReason(
                "mps_managed_runtime_repair_required",
                True,
                f"Managed runtime is not launchable: {reason.message}",
                reason.detected,
                reason.required,
            )
        try:
            self._assert_launch_ready(self.managed_root, marker)
        except ComfyRuntimeOwnershipError as exc:
            return PreflightReason(
                "mps_managed_runtime_repair_required",
                True,
                f"Managed runtime is not launchable: {exc}",
                str(self.managed_root),
                "repair/update to the pinned runtime specification",
            )
        return None

    def _probe_mps(self, root: Path | None = None) -> dict[str, Any]:
        if self.spec.runtime_id != MACOS_MPS_RUNTIME_ID:
            raise ComfyRuntimeError("MPS probe requires the macOS MPS runtime spec.")
        started_at = time.monotonic()

        def finish(payload: dict[str, Any]) -> dict[str, Any]:
            event(
                "comfy_mps_probe",
                ok=payload.get("probe") == "verified",
                duration_ms=round((time.monotonic() - started_at) * 1000),
                error=payload.get("error"),
            )
            return payload

        runtime_root = root or self.managed_root
        executable = runtime_root / (
            self.python_path.relative_to(self.managed_root)
        )
        if not executable.is_file():
            return finish(
                {
                    "probe": "failed",
                    "available": False,
                    "built": False,
                    "native_arm64": False,
                    "device": None,
                    "error": "managed Python interpreter is missing",
                }
            )
        script = (
            "import json,platform,sys,torch;"
            "available=bool(torch.backends.mps.is_available());"
            "built=bool(torch.backends.mps.is_built());"
            "device=None;"
            "error=None;"
            "\n"
            "try:\n"
            " value=torch.ones(1,device=torch.device('mps'));\n"
            " torch.mps.synchronize();"
            " device=str(value.device)\n"
            "except Exception as exc:\n"
            " error=exc.__class__.__name__+': '+str(exc)\n"
            "print(json.dumps({'probe':'verified' if available and built "
            "and device else 'failed','available':available,'built':built,"
            "'native_arm64':platform.machine().lower()=='arm64',"
            "'device':device,'torch_version':torch.__version__,"
            "'vision_version':__import__('torchvision').__version__,"
            "'audio_version':__import__('torchaudio').__version__,"
            "'python_version':f'{sys.version_info.major}.{sys.version_info.minor}',"
            "'error':error}))"
        )
        try:
            result = subprocess.run(
                (str(executable), "-IB", "-c", script),
                capture_output=True,
                text=True,
                check=False,
                timeout=MPS_PROBE_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            return finish(
                {
                    "probe": "failed",
                    "available": False,
                    "built": False,
                    "native_arm64": False,
                    "device": None,
                    "error": (
                        "the graphics check did not finish within 120 seconds; "
                        "close other apps and run setup again"
                    ),
                }
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return finish(
                {
                    "probe": "failed",
                    "available": False,
                    "built": False,
                    "native_arm64": False,
                    "device": None,
                    "error": exc.__class__.__name__,
                }
            )
        try:
            payload = json.loads(result.stdout.strip().splitlines()[-1])
        except (IndexError, json.JSONDecodeError):
            payload = {
                "probe": "failed",
                "available": False,
                "built": False,
                "native_arm64": False,
                "device": None,
                "error": "mps_probe_invalid",
            }
        if result.returncode != 0:
            payload["probe"] = "failed"
            payload["error"] = payload.get("error") or "mps_probe_failed"
        expected = {pin.name: pin.version for pin in self.spec.native_wheels}
        observed = {
            "torch": payload.get("torch_version"),
            "torchvision": payload.get("vision_version"),
            "torchaudio": payload.get("audio_version"),
        }
        if observed != expected:
            payload["probe"] = "failed"
            payload["error"] = "native package pins do not match the managed spec"
            payload["expected_versions"] = expected
            payload["observed_versions"] = observed
        if payload.get("python_version") != "3.12":
            payload["probe"] = "failed"
            payload["error"] = payload.get("error") or "native Python is not 3.12"
        if payload.get("native_arm64") is not True:
            payload["probe"] = "failed"
            payload["error"] = payload.get("error") or "managed interpreter is not arm64"
        return finish(payload)

    async def runtime_status(
        self,
        *,
        managed_process_owned: bool = False,
    ) -> RuntimeStatus:
        plan = await self.plan(
            managed_process_owned=managed_process_owned,
        )
        existing = plan.existing_runtime
        detection = RuntimeDetection(
            kind=existing["kind"] if existing else "adopted",
            reachable=bool(existing and existing["reachable"]),
            installed=bool(existing and existing["installed"]),
            url=(
                str(existing["url"])
                if existing
                else self.url
            ),
            managed_root=existing["managed_root"] if existing else None,
            comfy_revision=existing["comfy_revision"] if existing else None,
            custom_nodes=tuple(existing["custom_nodes"]) if existing else (),
            model_folders={
                key: tuple(values)
                for key, values in (
                    existing["model_folders"] if existing else {}
                ).items()
            },
            renderer_devices=tuple(
                existing["renderer_devices"] if existing else ()
            ),
            filesystem_authority=(
                existing["filesystem_authority"] if existing else "unknown"
            ),
            detail=existing["detail"] if existing else None,
        )
        endpoint = {
            "url": detection.url,
            "ready": detection.reachable,
        }
        if plan.state == "blocked":
            mps = {
                "probe": "not_run",
                "available": False,
                "built": False,
                "native_arm64": False,
                "device": None,
            }
            return RuntimeStatus(
                contract=plan.contract,
                runtime_id=plan.runtime_id,
                state="blocked",
                kind=detection.kind,
                endpoint=endpoint,
                mps=mps,
                completion_ready=False,
                reasons=plan.reasons,
            )

        marker = self._runtime_marker()
        if marker is None:
            if detection.reachable:
                reason = PreflightReason(
                    "mps_adopted_runtime_unverified",
                    True,
                    "A reachable adopted renderer is preserved but its native MPS execution is unverified.",
                    detection.url,
                    "verified native MPS interpreter and endpoint",
                )
                return RuntimeStatus(
                    contract=plan.contract,
                    runtime_id=plan.runtime_id,
                    state="blocked",
                    kind=detection.kind,
                    endpoint=endpoint,
                    mps={
                        "probe": "not_run",
                        "available": False,
                        "built": False,
                        "native_arm64": False,
                        "device": None,
                    },
                    completion_ready=False,
                    reasons=(reason,),
                )
            return RuntimeStatus(
                contract=plan.contract,
                runtime_id=plan.runtime_id,
                state="provisionable",
                kind=detection.kind,
                endpoint=endpoint,
                mps={
                    "probe": "not_run",
                    "available": False,
                    "built": False,
                    "native_arm64": False,
                    "device": None,
                },
                completion_ready=False,
                reasons=plan.reasons,
            )
        if detection.reachable and not managed_process_owned:
            reason = PreflightReason(
                "mps_managed_process_unverified",
                True,
                "The reachable endpoint is not proven to be the managed Kiyora process.",
                detection.url,
                "managed process ownership",
            )
            return RuntimeStatus(
                contract=plan.contract,
                runtime_id=plan.runtime_id,
                state="blocked",
                kind=detection.kind,
                endpoint=endpoint,
                mps={
                    "probe": "not_run",
                    "available": False,
                    "built": False,
                    "native_arm64": False,
                    "device": None,
                },
                completion_ready=False,
                reasons=(reason,),
            )
        if not self._marker_matches_spec(marker):
            reason = PreflightReason(
                "mps_runtime_spec_mismatch",
                True,
                "The managed runtime marker does not match the pinned MPS specification.",
                marker.get("runtime_spec"),
                self.spec.as_dict(),
            )
            return RuntimeStatus(
                contract=plan.contract,
                runtime_id=plan.runtime_id,
                state="blocked",
                kind="managed",
                endpoint=endpoint,
                mps={
                    "probe": "not_run",
                    "available": False,
                    "built": False,
                    "native_arm64": False,
                    "device": None,
                },
                completion_ready=False,
                reasons=(reason,),
            )
        probe = await asyncio.to_thread(self._probe_mps)
        if not self._mps_probe_verified(probe):
            reason = PreflightReason(
                "mps_probe_failed",
                True,
                "The managed native interpreter failed its MPS tensor probe.",
                probe.get("error"),
                "native arm64 MPS tensor on mps:0",
            )
            return RuntimeStatus(
                contract=plan.contract,
                runtime_id=plan.runtime_id,
                state="blocked",
                kind="managed",
                endpoint=endpoint,
                mps=probe,
                completion_ready=False,
                reasons=(reason,),
            )
        if not detection.reachable:
            reason = PreflightReason(
                "mps_endpoint_unready",
                False,
                "The managed MPS runtime is verified but its endpoint is not ready.",
                None,
                detection.url,
            )
            return RuntimeStatus(
                contract=plan.contract,
                runtime_id=plan.runtime_id,
                state="provisionable",
                kind="managed",
                endpoint=endpoint,
                mps=probe,
                completion_ready=False,
                reasons=(reason,),
            )
        renderer_devices = list(detection.renderer_devices)
        if not mps_renderer_devices_verified(renderer_devices):
            reason = PreflightReason(
                (
                    "mps_renderer_device_unverified"
                    if not renderer_devices
                    or not all(isinstance(device, dict) for device in renderer_devices)
                    else "mps_renderer_device_mismatch"
                ),
                True,
                (
                    "The managed ComfyUI endpoint did not report valid device evidence."
                    if not renderer_devices
                    or not all(isinstance(device, dict) for device in renderer_devices)
                    else "The managed ComfyUI endpoint is not reporting the MPS backend."
                ),
                list(renderer_devices),
                "MPS renderer device without CPU fallback",
            )
            return RuntimeStatus(
                contract=plan.contract,
                runtime_id=plan.runtime_id,
                state="blocked",
                kind="managed",
                endpoint=endpoint,
                mps=probe,
                completion_ready=False,
                reasons=(reason,),
            )
        return RuntimeStatus(
            contract=plan.contract,
            runtime_id=plan.runtime_id,
            state="verified_mps",
            kind="managed",
            endpoint=endpoint,
            mps=probe,
            completion_ready=True,
            reasons=(),
        )

    def _mps_probe_verified(self, probe: Mapping[str, Any]) -> bool:
        versions = {
            "torch": probe.get("torch_version"),
            "torchvision": probe.get("vision_version"),
            "torchaudio": probe.get("audio_version"),
        }
        expected = {pin.name: pin.version for pin in self.spec.native_wheels}
        device = str(probe.get("device") or "")
        return (
            probe.get("probe") == "verified"
            and probe.get("available") is True
            and probe.get("built") is True
            and probe.get("native_arm64") is True
            and device.startswith("mps:")
            and probe.get("python_version") == "3.12"
            and versions == expected
        )

    @staticmethod
    def _paths_overlap(left: Path, right: Path) -> bool:
        try:
            left.resolve().relative_to(right.resolve())
            return True
        except ValueError:
            pass
        try:
            right.resolve().relative_to(left.resolve())
            return True
        except ValueError:
            return False

    def _marker_matches_spec(self, marker: dict[str, Any]) -> bool:
        if marker.get("endpoint") != endpoint_identity(self.url):
            return False
        if marker.get("models_root") != str(self.models_root):
            return False
        comfy = marker.get("comfyui")
        if (
            not isinstance(comfy, dict)
            or comfy.get("repository") != self.spec.comfyui.repository
            or comfy.get("revision") != self.spec.comfyui.revision
        ):
            return False
        if (
            self.spec.runtime_id == MACOS_MPS_RUNTIME_ID
            and marker.get("runtime_spec") != self.spec.as_dict()
        ):
            return False
        nodes = marker.get("custom_nodes")
        expected = {
            node.name: (node.repository, node.revision)
            for node in self.spec.custom_nodes
        }
        if not isinstance(nodes, list):
            return False
        actual = {
            node.get("name"): (node.get("repository"), node.get("revision"))
            for node in nodes
            if isinstance(node, dict)
        }
        return actual == expected

    @staticmethod
    def _is_real_directory(path: Path) -> bool:
        return path.is_dir() and not path.is_symlink()

    @staticmethod
    def _is_real_file(path: Path) -> bool:
        return path.is_file() and not path.is_symlink()

    @classmethod
    def _safe_git_checkout(cls, root: Path) -> bool:
        return cls._is_real_directory(root) and cls._is_real_directory(root / ".git")

    def _venv_interpreter_valid(self, root: Path | None = None) -> bool:
        runtime_root = root or self.managed_root
        environment = runtime_root / ".venv"
        config_path = environment / "pyvenv.cfg"
        executable = runtime_root / self.python_path.relative_to(self.managed_root)
        if not (
            self._is_real_directory(environment)
            and self._is_real_file(config_path)
            and executable.is_file()
        ):
            return False
        try:
            executable.parent.resolve().relative_to(environment.resolve())
        except ValueError:
            return False
        if not executable.is_symlink():
            try:
                executable.relative_to(environment.resolve())
            except ValueError:
                return False
            return True
        home = None
        try:
            for line in config_path.read_text(encoding="utf-8").splitlines():
                key, separator, value = line.partition("=")
                if separator and key.strip().lower() == "home":
                    home = Path(value.strip())
                    break
        except OSError:
            return False
        if home is None or not home.is_absolute():
            return False
        target = executable.resolve()
        return target.is_file() and (
            target.parent == home.resolve()
            or (home / target.name).resolve() == target
        )

    def _git_revision(self, root: Path) -> str | None:
        try:
            result = subprocess.run(
                ("git", "-C", str(root), "rev-parse", "HEAD"),
                capture_output=True,
                text=True,
                check=False,
                timeout=3,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        revision = result.stdout.strip()
        return revision if result.returncode == 0 and re.fullmatch(
            r"[0-9a-f]{40}", revision
        ) else None

    def _validate_managed_write_layout(
        self,
        *,
        repair: bool,
    ) -> tuple[PreflightReason, ...]:
        reasons: list[PreflightReason] = []
        root = self.managed_root
        if (root.exists() or root.is_symlink()) and not self._is_real_directory(root):
            reasons.append(PreflightReason(
                "managed_runtime_path_symlinked",
                True,
                "The managed runtime root must be a real directory.",
                str(root),
                "real directory",
            ))
        if repair and not self._safe_git_checkout(root):
            reasons.append(PreflightReason(
                "managed_checkout_unverified",
                True,
                "The managed ComfyUI checkout and .git directory must be owned paths.",
                str(root),
                "verified git checkout",
            ))
        path = root / ".venv"
        if path.exists() and not self._is_real_directory(path):
            reasons.append(PreflightReason(
                "managed_venv_unverified",
                True,
                "The managed virtual environment must be a real owned directory.",
                str(path),
                "real directory",
            ))
        if self.python_path.exists() and not self._venv_interpreter_valid():
            reasons.append(PreflightReason(
                "managed_venv_interpreter_unverified",
                True,
                "The managed virtual-environment interpreter does not belong to its venv.",
                str(self.python_path),
                "owned virtual environment interpreter",
            ))
        if path.is_dir() and not self._venv_write_targets_valid():
            reasons.append(PreflightReason(
                "managed_venv_write_target_unverified",
                True,
                "The managed virtual environment contains an aliased write target.",
                str(path),
                "canonical owned virtual environment",
            ))
        for path in (self.marker_path, self.model_paths_file):
            if (path.exists() or path.is_symlink()) and not self._is_real_file(path):
                reasons.append(PreflightReason(
                    "managed_file_path_symlinked",
                    True,
                    "Managed configuration files must not be symlinks.",
                    str(path),
                    "real regular file",
                ))
        requirements = root / "requirements.txt"
        if (requirements.exists() or requirements.is_symlink()) and not self._is_real_file(
            requirements
        ):
            reasons.append(PreflightReason(
                "managed_requirements_unverified",
                True,
                "Managed ComfyUI requirements must be a regular owned file.",
                str(requirements),
                "real regular file",
            ))
        custom_nodes = root / "custom_nodes"
        if custom_nodes.exists() and not self._is_real_directory(custom_nodes):
            reasons.append(PreflightReason(
                "managed_custom_nodes_unverified",
                True,
                "The managed custom-node root must be a real directory.",
                str(custom_nodes),
                "real directory",
            ))
        for pin in self.spec.custom_nodes:
            target = custom_nodes / pin.name
            if target.exists() and not self._safe_git_checkout(target):
                reasons.append(PreflightReason(
                    "managed_custom_node_unverified",
                    True,
                    f"Managed custom node {pin.name} is not an owned git checkout.",
                    str(target),
                    "verified git checkout",
                ))
            node_requirements = target / "requirements.txt"
            if (
                node_requirements.exists() or node_requirements.is_symlink()
            ) and not self._is_real_file(node_requirements):
                reasons.append(PreflightReason(
                    "managed_node_requirements_unverified",
                    True,
                    f"Managed custom node {pin.name} requirements are unverified.",
                    str(node_requirements),
                    "real regular file",
                ))
        return tuple(reasons)

    def _venv_write_targets_valid(self, root: Path | None = None) -> bool:
        root = root or self.managed_root
        environment = root / ".venv"
        if not self._venv_interpreter_valid(root):
            return False
        sites = list(environment.glob("lib/python*/site-packages"))
        sites.extend(environment.glob("Lib/site-packages"))
        if not sites:
            return False
        for site in sites:
            if not self._is_real_directory(site):
                return False
            try:
                site.resolve().relative_to(environment.resolve())
            except ValueError:
                return False
        return True

    def _assert_launch_ready(self, root: Path, marker: dict[str, Any] | None = None) -> None:
        marker_path = root / self.marker_path.name
        if marker is None:
            if marker_path.is_symlink() or not marker_path.is_file():
                raise ComfyRuntimeOwnershipError(
                    f"Managed ComfyUI marker is missing: {marker_path}"
                )
            try:
                marker = json.loads(marker_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ComfyRuntimeOwnershipError(
                    f"Managed ComfyUI marker is unreadable: {marker_path}"
                ) from exc
        if marker.get("ready") is not True:
            raise ComfyRuntimeOwnershipError("Managed ComfyUI is incomplete.")
        if not self._marker_matches_spec(marker):
            raise ComfyRuntimeOwnershipError(
                "Managed ComfyUI does not match the pinned runtime specification."
            )
        python_path = root / self.python_path.relative_to(self.managed_root)
        if not self._venv_write_targets_valid(root) or not python_path.is_file():
            raise ComfyRuntimeOwnershipError(
                "Managed ComfyUI virtual environment is incomplete."
            )
        model_paths = root / self.model_paths_file.name
        if (
            not self._is_real_file(model_paths)
            or not self._is_real_file(root / "main.py")
            or not self._is_real_file(root / "requirements.txt")
        ):
            raise ComfyRuntimeOwnershipError(
                "Managed ComfyUI launch files or model paths are incomplete."
            )
        if self._git_revision(root) != self.spec.comfyui.revision:
            raise ComfyRuntimeOwnershipError(
                "Managed ComfyUI checkout does not match its pinned revision."
            )
        for pin in self.spec.custom_nodes:
            node_path = root / "custom_nodes" / pin.name
            if (
                not self._safe_git_checkout(node_path)
                or self._git_revision(node_path) != pin.revision
            ):
                raise ComfyRuntimeOwnershipError(
                    f"Managed custom node is incomplete: {pin.name}"
                )
        if self.spec.runtime_id == MACOS_MPS_RUNTIME_ID:
            probe = self._probe_mps(root)
            if probe.get("probe") != "verified":
                raise ComfyRuntimeOwnershipError(
                    "Managed ComfyUI MPS probe failed: "
                    f"{probe.get('error') or 'unverified'}"
                )

    async def _assert_launch_ready_async(
        self,
        root: Path,
        marker: dict[str, Any] | None = None,
    ) -> None:
        task = asyncio.create_task(
            asyncio.to_thread(self._assert_launch_ready, root, marker)
        )
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            with contextlib.suppress(Exception):
                await task
            raise

    def start_command(
        self,
        *,
        reservation_held: bool = False,
    ) -> tuple[tuple[str, ...], Path] | None:
        if not reservation_held:
            if self._destination_key in self._active_destinations:
                raise ComfyRuntimeLeaseError(
                    f"Managed runtime is busy: {self.managed_root}"
                )
            descriptor = self._acquire_file_lease()
            self._release_file_lease(descriptor)
        marker = self._runtime_marker()
        if marker is None:
            return None
        listener_error = self._managed_listener_error()
        if listener_error is not None:
            raise ComfyRuntimeOwnershipError(listener_error)
        layout_errors = self._validate_managed_write_layout(repair=True)
        if layout_errors:
            raise ComfyRuntimeOwnershipError(
                f"Managed ComfyUI layout is unsafe: {layout_errors[0].message}"
            )
        self._assert_launch_ready(self.managed_root, marker)
        parsed = urlparse(self.url)
        host = parsed.hostname
        port = parsed.port
        if host is None or port is None:
            raise ComfyRuntimeError(f"Managed ComfyUI URL is invalid: {self.url}")
        command = (
            str(self.python_path),
            str(self.managed_root / "main.py"),
            "--listen",
            host,
            "--port",
            str(port),
            "--base-directory",
            str(self.data_dir),
            "--input-directory",
            str(self.input_dir),
            "--extra-model-paths-config",
            str(self.model_paths_file),
        )
        return command, self.managed_root

    def _owned_runtime_active(self) -> bool:
        try:
            from . import stack
        except ImportError:
            return False
        service = stack.SERVICES["comfy"]
        pid = stack._read_pid(service)
        if service.command is not None:
            if not stack._owned(service, pid):
                return False
            cwd = stack._process_cwd(pid) if pid else None
            return cwd == str(self.managed_root)
        return stack._owned(service, pid)

    async def _run_step(
        self,
        operation: RuntimeOperation,
        step_id: str,
        argv: Sequence[str],
        cwd: Path,
    ) -> None:
        step = OperationStep(step_id, status="running")
        operation.steps.append(step)
        operation.status = "running"
        operation.log(f"starting {step_id}")
        if operation.cancel_requested:
            step.status = "cancelled"
            raise ComfyRuntimeCancelled("ComfyUI runtime operation was cancelled.")
        try:
            await self.runner.run(argv, cwd=cwd, operation=operation)
        except ComfyRuntimeCancelled:
            step.status = "cancelled"
            raise
        except asyncio.CancelledError:
            step.status = "cancelled"
            raise
        except ComfyRuntimeProcessTreeError:
            step.status = "failed"
            raise
        except (ComfyRuntimeCommandError, OSError) as exc:
            step.status = "failed"
            step.detail = str(exc)
            raise
        step.status = "ready"
        operation.log(f"finished {step_id}")

    async def _checkout_pin(
        self,
        target: Path,
        pin: RepositoryPin,
        operation: RuntimeOperation,
        *,
        step_prefix: str,
        new: bool,
    ) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        if new:
            if not target.exists():
                target.mkdir(parents=False, exist_ok=False)
            elif any(target.iterdir()):
                raise ComfyRuntimeOwnershipError(
                    f"Managed checkout target is not empty: {target}"
                )
            await self._run_step(
                operation,
                f"{step_prefix}.init",
                ("git", "init"),
                target,
            )
            await self._run_step(
                operation,
                f"{step_prefix}.remote",
                ("git", "remote", "add", "origin", pin.repository),
                target,
            )
        await self._run_step(
            operation,
            f"{step_prefix}.fetch",
            ("git", "fetch", "--depth", "1", "origin", pin.revision),
            target,
        )
        await self._run_step(
            operation,
            f"{step_prefix}.checkout",
            ("git", "checkout", "--detach", pin.revision),
            target,
        )

    async def _prepare_environment(
        self,
        root: Path,
        operation: RuntimeOperation,
        *,
        step_prefix: str,
    ) -> Path:
        custom_marker = root / self.marker_path.name
        custom_model_paths = root / self.model_paths_file.name
        custom_nodes_root = root / "custom_nodes"
        for path in (root, root / ".venv", custom_nodes_root):
            if path.exists() and not self._is_real_directory(path):
                raise ComfyRuntimeOwnershipError(
                    f"Managed runtime write path is not a real directory: {path}"
                )
        for pin in self.spec.custom_nodes:
            target = custom_nodes_root / pin.name
            if target.exists() and (
                target.is_symlink() or not self._safe_git_checkout(target)
            ):
                raise ComfyRuntimeOwnershipError(
                    f"Managed custom-node path is not an owned checkout: {target}"
                )
        if root != self.managed_root and (
            custom_marker.exists() or custom_model_paths.exists()
        ):
            raise ComfyRuntimeOwnershipError(
                f"Managed staging checkout contains reserved configuration: {root}"
            )
        if not self._is_real_file(root / "requirements.txt"):
            raise ComfyRuntimeOwnershipError(
                f"Managed ComfyUI requirements file is invalid: {root / 'requirements.txt'}"
            )
        install_python = self.python_executable
        if self.spec.runtime_id == MACOS_MPS_RUNTIME_ID:
            install_python = await self._ensure_mps_install_python(
                root,
                operation,
                step_prefix=step_prefix,
            )
        executable = "python.exe" if os.name == "nt" else "python"
        environment_relative = (
            Path(".venv/Scripts") / executable
            if os.name == "nt"
            else Path(".venv/bin") / executable
        )
        environment_python = root / environment_relative
        if (
            not environment_python.exists()
            or not self._is_real_file(root / ".venv" / "pyvenv.cfg")
        ):
            try:
                await self._run_step(
                    operation,
                    f"{step_prefix}.venv",
                    (install_python, "-m", "venv", str(root / ".venv")),
                    root,
                )
            except (ComfyRuntimeCommandError, OSError):
                self._clear_mps_python_cache()
                raise
        if not self._venv_write_targets_valid(root):
            raise ComfyRuntimeOwnershipError(
                f"Managed virtual environment write targets are not owned: {environment_python}"
            )
        if self.spec.native_wheels:
            native_requirements = self._write_native_wheels(root)
            assert native_requirements is not None
            await self._run_step(
                operation,
                f"{step_prefix}.native_wheels",
                (
                    str(environment_python),
                    "-m",
                    "pip",
                    "install",
                    "--require-hashes",
                    "--only-binary=:all:",
                    "--no-deps",
                    "-r",
                    str(native_requirements),
                ),
                root,
            )
        try:
            cuda = self._driver_cuda_version()
        except hardware.NvidiaDriverUnreadable as exc:
            raise ComfyRuntimeCommandError(str(exc)) from exc
        if cuda is not None and cuda < (13,):
            # Installed first so the unpinned requirement below keeps this build.
            await self._run_step(
                operation,
                f"{step_prefix}.torch",
                (
                    str(environment_python),
                    "-m",
                    "pip",
                    "install",
                    *CUDA12_TORCH_REQUIREMENTS,
                    "--index-url",
                    CUDA12_TORCH_INDEX,
                ),
                root,
            )
        await self._run_step(
            operation,
            f"{step_prefix}.requirements",
            (
                str(environment_python),
                "-m",
                "pip",
                "install",
                "-r",
                str(root / "requirements.txt"),
            ),
            root,
        )
        custom_nodes_root.mkdir(parents=True, exist_ok=True)
        for pin in self.spec.custom_nodes:
            target = custom_nodes_root / pin.name
            if target.is_symlink() or not _contained(target.resolve(), root):
                raise ComfyRuntimeOwnershipError(
                    f"Managed custom-node path escapes the runtime: {target}"
                )
            if target.exists() and not (target / ".git").is_dir():
                raise ComfyRuntimeOwnershipError(
                    f"Managed custom-node path is not a git checkout: {target}"
                )
            await self._checkout_pin(
                target,
                pin,
                operation,
                step_prefix=f"{step_prefix}.{pin.name}",
                new=not target.exists(),
            )
            requirements = target / "requirements.txt"
            if requirements.is_file():
                if not self._is_real_file(requirements):
                    raise ComfyRuntimeOwnershipError(
                        f"Managed custom-node requirements file is invalid: {requirements}"
                    )
                await self._run_step(
                    operation,
                    f"{step_prefix}.{pin.name}.requirements",
                    (
                        str(environment_python),
                        "-m",
                        "pip",
                        "install",
                        "-r",
                        str(requirements),
                    ),
                    root,
                )
        if cuda is not None:
            try:
                await self._run_step(
                    operation,
                    f"{step_prefix}.torch_cuda",
                    (str(environment_python), "-c", TORCH_CUDA_PROBE),
                    root,
                )
            except ComfyRuntimeCommandError as exc:
                raise ComfyRuntimeCommandError(
                    "The installed PyTorch cannot run on the NVIDIA GPU (driver CUDA "
                    f"{'.'.join(str(part) for part in cuda)}). Either the driver is "
                    "too old, or this build does not support the GPU: RTX 50 series "
                    "and newer need a CUDA 13 driver, and GPUs older than Turing "
                    "cannot use a CUDA 13 driver's build (use your own ComfyUI)."
                ) from exc
        return environment_python

    def _write_model_paths(self, root: Path) -> None:
        base_path = self.models_root.parent
        model_name = self.models_root.name
        payload = {
            "kiyora": {
                "base_path": str(base_path),
                **{
                    folder: str(Path(model_name) / folder)
                    for folder in MANAGED_MODEL_FOLDERS
                },
            }
        }
        self._write_json(root / self.model_paths_file.name, payload)

    def _write_native_wheels(self, root: Path) -> Path | None:
        if not self.spec.native_wheels:
            return None
        requirements = root / ".kiyora-mps-wheels.txt"
        lines = [
            f"{pin.name} @ {pin.url} --hash=sha256:{pin.sha256}"
            for pin in self.spec.native_wheels
        ]
        requirements.write_text(
            "\n".join(lines) + "\n",
            encoding="utf-8",
        )
        return requirements

    @classmethod
    def _managed_manifest(cls, root: Path) -> dict[str, str]:
        manifest: dict[str, str] = {}

        def visit(directory: Path, prefix: Path) -> None:
            for child in sorted(directory.iterdir(), key=lambda item: item.name):
                relative = prefix / child.name
                if child.is_symlink():
                    manifest[relative.as_posix()] = "symlink"
                elif child.is_dir():
                    manifest[relative.as_posix()] = "directory"
                    visit(child, relative)
                elif child.is_file():
                    manifest[relative.as_posix()] = "file"
                else:
                    raise ComfyRuntimeOwnershipError(
                        f"Managed runtime contains unsupported content: {child}"
                    )

        visit(root, Path())
        return manifest

    @staticmethod
    def _saved_managed_manifest(marker: dict[str, Any]) -> dict[str, str]:
        manifest = marker.get("managed_manifest")
        valid_kinds = {"directory", "file", "symlink"}
        if not isinstance(manifest, dict):
            raise ComfyRuntimeOwnershipError(
                "Managed runtime ownership manifest is missing; repair was not "
                "attempted."
            )
        for path, kind in manifest.items():
            if (
                not isinstance(path, str)
                or not path
                or path.startswith("/")
                or any(part in {"", ".", ".."} for part in path.split("/"))
                or not isinstance(kind, str)
                or kind not in valid_kinds
            ):
                raise ComfyRuntimeOwnershipError(
                    "Managed runtime ownership manifest is invalid; repair was not "
                    "attempted."
                )
        return manifest

    def _managed_payload(
        self,
        *,
        ready: bool = True,
        managed_manifest: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        payload = {
            "schema_version": RUNTIME_SCHEMA_VERSION,
            "kind": "managed",
            "managed_root": str(self.managed_root),
            "models_root": str(self.models_root),
            "endpoint": endpoint_identity(self.url),
            "ready": ready,
            "comfyui": self.spec.comfyui.as_dict(),
            "custom_nodes": [
                pin.as_dict() for pin in self.spec.custom_nodes
            ],
            "managed_manifest": managed_manifest or {},
        }
        if self.spec.runtime_id == MACOS_MPS_RUNTIME_ID:
            payload["runtime_spec"] = self.spec.as_dict()
        return payload

    @staticmethod
    def _link_or_copy_file(source: Path, destination: Path) -> None:
        try:
            os.link(source, destination, follow_symlinks=False)
        except OSError:
            shutil.copy2(source, destination, follow_symlinks=False)

    @staticmethod
    def _filesystem_entries_equal(left: Path, right: Path) -> bool:
        if left.is_symlink() or right.is_symlink():
            return (
                left.is_symlink()
                and right.is_symlink()
                and os.readlink(left) == os.readlink(right)
            )
        if left.is_file() or right.is_file():
            if not left.is_file() or not right.is_file():
                return False
            if left.stat().st_size != right.stat().st_size:
                return False
            with left.open("rb") as left_handle, right.open("rb") as right_handle:
                while True:
                    left_chunk = left_handle.read(128 * 1024)
                    right_chunk = right_handle.read(128 * 1024)
                    if left_chunk != right_chunk:
                        return False
                    if not left_chunk:
                        return True
        if not left.is_dir() or not right.is_dir():
            return False
        left_names = sorted(path.name for path in left.iterdir())
        right_names = sorted(path.name for path in right.iterdir())
        return left_names == right_names and all(
            ComfyRuntimeManager._filesystem_entries_equal(left / name, right / name)
            for name in left_names
        )

    @staticmethod
    def _regenerable_python_cache(path: Path) -> bool:
        if (
            path.name != "__pycache__"
            or path.is_symlink()
            or not path.is_dir()
        ):
            return False
        saw_cache_file = False
        pending = [path]
        while pending:
            directory = pending.pop()
            for child in directory.iterdir():
                if child.is_symlink():
                    return False
                if child.is_dir():
                    pending.append(child)
                    continue
                saw_cache_file = True
                if (
                    not child.is_file()
                    or child.suffix != ".pyc"
                    or not re.fullmatch(
                        r".+\.(?:cpython-\d+(?:-opt-\d+)?|pypy\d+)\.pyc",
                        child.name,
                    )
                ):
                    return False
                try:
                    with child.open("rb") as handle:
                        if handle.read(4) != importlib.util.MAGIC_NUMBER:
                            return False
                except OSError:
                    return False
        return saw_cache_file

    @staticmethod
    def _validate_carry_destination(destination: Path, root: Path) -> None:
        try:
            relative = destination.absolute().relative_to(root.absolute())
        except ValueError as exc:
            raise ComfyRuntimeOwnershipError(
                f"Retained runtime write escapes staging: {destination}"
            ) from exc
        current = root
        for part in relative.parts:
            current = current / part
            if not (current.exists() or current.is_symlink()):
                return
            if current.is_symlink():
                raise ComfyRuntimeOwnershipError(
                    f"Retained runtime write crosses a staged symlink: {current}"
                )
            if not current.is_dir():
                raise ComfyRuntimeOwnershipError(
                    f"Retained runtime write ancestor is not a directory: {current}"
                )

    @classmethod
    def _copy_runtime_entry(
        cls,
        source: Path,
        destination: Path,
        *,
        staging_root: Path,
    ) -> None:
        cls._validate_carry_destination(destination.parent, staging_root)
        destination.parent.mkdir(parents=True, exist_ok=True)
        cls._validate_carry_destination(destination, staging_root)
        if destination.exists() or destination.is_symlink():
            raise ComfyRuntimeOwnershipError(
                f"Retained runtime destination unexpectedly exists: {destination}"
            )
        if source.is_symlink():
            destination.symlink_to(
                os.readlink(source),
                target_is_directory=source.is_dir(),
            )
        elif source.is_dir():
            shutil.copytree(
                source,
                destination,
                symlinks=True,
                copy_function=cls._link_or_copy_file,
            )
        elif source.is_file():
            cls._link_or_copy_file(source, destination)
        else:
            raise ComfyRuntimeOwnershipError(
                f"Managed runtime contains unsupported retained content: {source}"
            )

    def _preserve_unclassified_contents(
        self,
        source: Path,
        destination: Path,
        *,
        managed_manifest: dict[str, str],
        prefix: Path = Path(),
        staging_root: Path | None = None,
    ) -> None:
        staging_root = staging_root or destination
        self._validate_carry_destination(destination, staging_root)
        for child in sorted(source.iterdir(), key=lambda item: item.name):
            relative = prefix / child.name
            relative_key = relative.as_posix()
            if relative_key == self.marker_path.name:
                continue
            target = destination / child.name
            entry_kind = managed_manifest.get(relative_key)
            if entry_kind is not None:
                if child.is_dir() and not child.is_symlink():
                    if (
                        (target.exists() or target.is_symlink())
                        and (target.is_symlink() or not target.is_dir())
                    ):
                        raise ComfyRuntimeOwnershipError(
                            "Managed staged directory is incompatible or aliased: "
                            f"{target}"
                        )
                    self._preserve_unclassified_contents(
                        child,
                        target,
                        managed_manifest=managed_manifest,
                        prefix=relative,
                        staging_root=staging_root,
                    )
                continue
            if self._regenerable_python_cache(child):
                continue
            if relative.parts and relative.parts[0] in {".git", ".venv"}:
                continue
            if relative.parts and relative.parts[0] == "custom_nodes":
                raise ComfyRuntimeOwnershipError(
                    "Managed custom-node content is unclassified and cannot be "
                    f"carried into the active runtime: {child}"
                )
            target_exists = target.exists() or target.is_symlink()
            if target_exists:
                if (
                    child.is_dir()
                    and not child.is_symlink()
                    and target.is_dir()
                    and not target.is_symlink()
                ):
                    self._preserve_unclassified_contents(
                        child,
                        target,
                        managed_manifest=managed_manifest,
                        prefix=relative,
                        staging_root=staging_root,
                    )
                elif not self._filesystem_entries_equal(child, target):
                    raise ComfyRuntimeOwnershipError(
                        "Retained runtime content collides with newly staged "
                        f"content: {child}"
                    )
                continue
            self._copy_runtime_entry(
                child,
                target,
                staging_root=staging_root,
            )

    def _validate_retained_paths(self, destination: Path) -> None:
        roots = (self.managed_root_supplied, self.managed_root)
        for label, path in self.retained_paths:
            for root in roots:
                try:
                    relative = path.absolute().relative_to(root.absolute())
                except ValueError:
                    continue
                staged = destination / relative
                original = path
                if (
                    (original.exists() or original.is_symlink())
                    and (
                        not (staged.exists() or staged.is_symlink())
                        or not self._filesystem_entries_equal(original, staged)
                    )
                ):
                    raise ComfyRuntimeOwnershipError(
                        f"Configured {label} content changed during runtime staging: "
                        f"{path}"
                    )
                break

    async def install(
        self,
        *,
        operation: RuntimeOperation | None = None,
    ) -> RuntimeOperation:
        operation = operation or RuntimeOperation("install")
        async with self.destination_lease(operation):
            return await self._install_locked(operation=operation)

    async def _install_locked(
        self,
        *,
        operation: RuntimeOperation | None = None,
    ) -> RuntimeOperation:
        operation = operation or RuntimeOperation("install")
        preflight = (
            await asyncio.to_thread(self.preflight)
            if self.spec.runtime_id == MACOS_MPS_RUNTIME_ID
            else self.preflight()
        )
        if not preflight.ok:
            raise ComfyRuntimePreflightError(json.dumps(
                preflight.as_dict(),
                sort_keys=True,
            ))
        if self.spec.runtime_id == MACOS_MPS_RUNTIME_ID:
            marker = self._runtime_marker()
            detection = await self.detect(managed_process_owned=False)
            if marker is None and detection.reachable:
                raise ComfyRuntimeOwnershipError(
                    "Refusing to install a managed MPS runtime over a reachable "
                    f"unmanaged ComfyUI endpoint: {self.url}. Adopt it instead."
                )
            if (
                marker is not None
                and detection.reachable
                and not self._owned_runtime_active()
            ):
                raise ComfyRuntimeOwnershipError(
                    "Refusing to replace a managed MPS runtime while its endpoint "
                    f"is owned by an external process: {self.url}."
                )
        if self._runtime_marker() is not None:
            operation.action = "repair"
            return await self._repair_locked(operation=operation)
        staging = self.managed_root.with_name(
            f".{self.managed_root.name}.installing-{uuid.uuid4().hex}"
        )
        staging_owned = False
        promoted = False
        operation.status = "running"
        try:
            self.managed_root.parent.mkdir(parents=True, exist_ok=True)
            staging.mkdir(parents=False, exist_ok=False)
            staging_owned = True
            await self._checkout_pin(
                staging,
                self.spec.comfyui,
                operation,
                step_prefix="comfyui",
                new=True,
            )
            self._check_operation_cancelled(operation)
            await self._prepare_environment(
                staging,
                operation,
                step_prefix="environment",
            )
            self._check_operation_cancelled(operation)
            self._write_model_paths(staging)
            marker = staging / self.marker_path.name
            self._write_json(
                marker,
                self._managed_payload(
                    managed_manifest=self._managed_manifest(staging),
                ),
            )
            self._check_operation_cancelled(operation)
            await self._assert_launch_ready_async(staging)
            self._check_operation_cancelled(operation)
            staging.replace(self.managed_root)
            staging_owned = False
            promoted = True
            await self._assert_launch_ready_async(self.managed_root)
        except ComfyRuntimeCancelled:
            operation.status = "cancelled"
            operation.error = "cancelled"
            if staging_owned and staging.exists():
                shutil.rmtree(staging)
            raise
        except asyncio.CancelledError:
            operation.status = "cancelled"
            operation.error = "cancelled"
            operation.cancel()
            if staging_owned and staging.exists():
                shutil.rmtree(staging)
            raise
        except ComfyRuntimeProcessTreeError:
            operation.status = "failed"
            operation.error = "process tree did not stop"
            raise
        except (ComfyRuntimeError, OSError) as exc:
            operation.status = "failed"
            operation.error = str(exc)
            if staging_owned and staging.exists():
                shutil.rmtree(staging)
            if promoted and self.managed_root.exists():
                shutil.rmtree(self.managed_root)
            raise
        operation.status = "ready"
        operation.log("managed ComfyUI runtime is ready")
        return operation

    async def repair(
        self,
        *,
        operation: RuntimeOperation | None = None,
        action: Literal["repair", "update"] = "repair",
        managed_runtime_active: bool | None = None,
    ) -> RuntimeOperation:
        operation = operation or RuntimeOperation(action)
        async with self.destination_lease(operation):
            return await self._repair_locked(
                operation=operation,
                action=action,
                managed_runtime_active=managed_runtime_active,
            )

    async def _repair_locked(
        self,
        *,
        operation: RuntimeOperation | None = None,
        action: Literal["repair", "update"] = "repair",
        managed_runtime_active: bool | None = None,
    ) -> RuntimeOperation:
        operation = operation or RuntimeOperation(action)
        operation.action = action
        active = (
            self._owned_runtime_active()
            if managed_runtime_active is None
            else managed_runtime_active
        )
        if active:
            raise ComfyRuntimeError(
                "Refusing to repair or update an active managed ComfyUI runtime."
            )
        marker = self._runtime_marker()
        if marker is None:
            raise ComfyRuntimeOwnershipError(
                "Refusing to repair a ComfyUI path without a verified managed marker."
            )
        preflight = (
            await asyncio.to_thread(self.preflight)
            if self.spec.runtime_id == MACOS_MPS_RUNTIME_ID
            else self.preflight()
        )
        if not preflight.ok:
            raise ComfyRuntimePreflightError(json.dumps(
                preflight.as_dict(),
                sort_keys=True,
            ))
        saved_manifest = self._saved_managed_manifest(marker)
        staging = self.managed_root.with_name(
            f".{self.managed_root.name}.repair-{uuid.uuid4().hex}"
        )
        backup = self.managed_root.with_name(
            f".{self.managed_root.name}.backup-{uuid.uuid4().hex}"
        )
        staging_owned = False
        operation.status = "running"
        try:
            staging.mkdir(parents=False, exist_ok=False)
            staging_owned = True
            await self._checkout_pin(
                staging,
                self.spec.comfyui,
                operation,
                step_prefix="comfyui",
                new=True,
            )
            self._check_operation_cancelled(operation)
            await self._prepare_environment(
                staging,
                operation,
                step_prefix="environment",
            )
            self._check_operation_cancelled(operation)
            self._write_model_paths(staging)
            managed_manifest = self._managed_manifest(staging)
            self._write_json(
                staging / self.marker_path.name,
                self._managed_payload(managed_manifest=managed_manifest),
            )
            self._check_operation_cancelled(operation)
            self._preserve_unclassified_contents(
                self.managed_root,
                staging,
                managed_manifest=saved_manifest,
            )
            self._validate_retained_paths(staging)
            await self._assert_launch_ready_async(staging)
            self._check_operation_cancelled(operation)
            self.managed_root.replace(backup)
            try:
                self._check_operation_cancelled(operation)
                staging.replace(self.managed_root)
                staging_owned = False
                await self._assert_launch_ready_async(self.managed_root)
                self._check_operation_cancelled(operation)
            except BaseException:
                if self.managed_root.exists():
                    self.managed_root.replace(staging)
                    staging_owned = True
                backup.replace(self.managed_root)
                raise
            shutil.rmtree(backup)
        except ComfyRuntimeCancelled:
            operation.status = "cancelled"
            operation.error = "cancelled"
            if staging_owned and staging.exists():
                shutil.rmtree(staging)
            raise
        except asyncio.CancelledError:
            operation.status = "cancelled"
            operation.error = "cancelled"
            operation.cancel()
            if staging_owned and staging.exists():
                shutil.rmtree(staging)
            raise
        except ComfyRuntimeProcessTreeError:
            operation.status = "failed"
            operation.error = "process tree did not stop"
            raise
        except (ComfyRuntimeError, OSError) as exc:
            operation.status = "failed"
            operation.error = str(exc)
            if staging_owned and staging.exists():
                shutil.rmtree(staging)
            raise
        operation.status = "ready"
        operation.log(f"managed ComfyUI {action} is ready")
        return operation

    async def update(
        self,
        *,
        operation: RuntimeOperation | None = None,
        managed_runtime_active: bool | None = None,
    ) -> RuntimeOperation:
        return await self.repair(
            operation=operation,
            action="update",
            managed_runtime_active=managed_runtime_active,
        )
