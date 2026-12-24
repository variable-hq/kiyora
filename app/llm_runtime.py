"""Pinned, owned local LLM provisioning for Apple Silicon.

This module intentionally has no route, stack, catalog or renderer coupling.
Setup orchestration can use its plan/status/launch seam without making a preview
download files or start a process.
"""
from __future__ import annotations

import asyncio
import contextlib
import ctypes
import hashlib
import json
import os
import platform
import posixpath
import re
import shutil
import signal
import stat
import subprocess
import tarfile
import tempfile
import uuid
from dataclasses import dataclass, field, replace
from ipaddress import ip_address
from pathlib import Path
from typing import Any, ClassVar, Literal, Protocol
from urllib.parse import urlparse, urlunsplit

import httpx

from . import config

try:
    import fcntl
except ImportError:  # pragma: no cover - the managed native lane is macOS-only.
    fcntl = None

CONTRACT = "kiyora-llm-runtime-v1"
MANIFEST_NAME = ".kiyora-llm-runtime.json"
MANIFEST_SCHEMA = 1
MINIMUM_INSTALL_FREE_BYTES = 4 * 1024 * 1024 * 1024
EXPECTED_MODEL_ID = "qwen3"
START_TIMEOUT_SECONDS = 120.0
POLL_INTERVAL_SECONDS = 0.25
DEFAULT_LLM_URL = "http://127.0.0.1:8080"


class LlmRuntimeError(RuntimeError):
    """A safe local LLM runtime failure."""


class LlmRuntimeProvisionError(LlmRuntimeError):
    """The pinned local LLM could not be provisioned."""


class LlmRuntimeOwnershipError(LlmRuntimeError):
    """The operation would affect a process or endpoint Kiyora does not own."""


class LlmRuntimeStartupError(LlmRuntimeError):
    """The managed local LLM did not become ready in time."""


class LlmRuntimeCancelled(LlmRuntimeError):
    """A local LLM operation was cancelled."""


@dataclass(frozen=True)
class ArtifactPin:
    id: Literal["server", "model"]
    name: str
    url: str
    sha256: str
    size_bytes: int
    revision: str
    filename: str
    release: str | None = None
    archive_root: str | None = None
    executable: str | None = None
    repository: str | None = None
    expected_model_id: str | None = None

    def __post_init__(self) -> None:
        if not self.url.startswith("https://"):
            raise ValueError(f"{self.id} URL must use HTTPS")
        if not re.fullmatch(r"[0-9a-f]{64}", self.sha256):
            raise ValueError(f"{self.id} SHA-256 must contain 64 lowercase hex digits")
        if not re.fullmatch(r"[0-9a-f]{40}", self.revision):
            raise ValueError(f"{self.id} revision must be a full git commit")
        if self.size_bytes <= 0:
            raise ValueError(f"{self.id} size must be positive")
        if self.id == "server" and not all(
            (self.release, self.archive_root, self.executable)
        ):
            raise ValueError("server pin requires release, archive root and executable")
        if self.id == "model" and not all(
            (self.repository, self.expected_model_id)
        ):
            raise ValueError("model pin requires repository and expected model id")

    def replace(self, **changes: Any) -> ArtifactPin:
        return replace(self, **changes)

    def as_dict(self) -> dict[str, Any]:
        if self.id == "server":
            return {
                "name": self.name,
                "release": self.release,
                "revision": self.revision,
                "filename": self.filename,
                "url": self.url,
                "sha256": self.sha256,
                "size_bytes": self.size_bytes,
                "archive_root": self.archive_root,
                "executable": self.executable,
            }
        return {
            "name": self.name,
            "repository": self.repository,
            "revision": self.revision,
            "filename": self.filename,
            "url": self.url,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "expected_model_id": self.expected_model_id,
        }


@dataclass(frozen=True)
class ManagedLlmSpec:
    runtime_id: str
    platform_id: str
    minimum_macos_version: tuple[int, int]
    server: ArtifactPin
    model: ArtifactPin
    minimum_free_bytes: int = MINIMUM_INSTALL_FREE_BYTES
    source_documents: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.server.id != "server" or self.model.id != "model":
            raise ValueError("managed LLM spec has invalid artifacts")
        if self.minimum_free_bytes < self.server.size_bytes + self.model.size_bytes:
            raise ValueError("managed LLM spec needs space for both pinned artifacts")

    def with_artifacts(
        self,
        *,
        server: ArtifactPin | None = None,
        model: ArtifactPin | None = None,
    ) -> ManagedLlmSpec:
        return replace(
            self,
            server=server or self.server,
            model=model or self.model,
            minimum_free_bytes=max(
                MINIMUM_INSTALL_FREE_BYTES,
                (server or self.server).size_bytes
                + (model or self.model).size_bytes
                + 512 * 1024 * 1024,
            ),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "runtime_id": self.runtime_id,
            "platform_id": self.platform_id,
            "minimum_macos_version": ".".join(
                str(value) for value in self.minimum_macos_version
            ),
            "server": self.server.as_dict(),
            "model": self.model.as_dict(),
            "minimum_free_bytes": self.minimum_free_bytes,
            "source_documents": list(self.source_documents),
            "assumptions": list(self.assumptions),
        }


MACOS_QWEN_LLM_SPEC = ManagedLlmSpec(
    runtime_id="macos-arm64-metal-qwen",
    platform_id="darwin-arm64",
    minimum_macos_version=(13, 3),
    server=ArtifactPin(
        id="server",
        name="llama.cpp",
        release="b13368",
        revision="7b923e60af99239b876f33c192b736623ab573cf",
        filename="llama-b13368-bin-macos-arm64.tar.gz",
        url=(
            "https://github.com/ggml-org/llama.cpp/releases/download/b13368/"
            "llama-b13368-bin-macos-arm64.tar.gz"
        ),
        sha256="615d610946ca893197d29d6fe4fced29db4a65aafc06c6883617902cdf8b066c",
        size_bytes=17_629_551,
        archive_root="llama-b13368",
        executable="llama-b13368/llama-server",
    ),
    model=ArtifactPin(
        id="model",
        name="Qwen2.5-3B-Instruct-Q4_K_M",
        repository="Qwen/Qwen2.5-3B-Instruct-GGUF",
        revision="7dabda4d13d513e3e842b20f0d435c732f172cbe",
        filename="qwen2.5-3b-instruct-q4_k_m.gguf",
        url=(
            "https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/"
            "7dabda4d13d513e3e842b20f0d435c732f172cbe/"
            "qwen2.5-3b-instruct-q4_k_m.gguf"
        ),
        sha256="626b4a6678b86442240e33df819e00132d3ba7dddfe1cdc4fbb18e0a9615c62d",
        size_bytes=2_104_932_768,
        expected_model_id=EXPECTED_MODEL_ID,
    ),
    source_documents=(
        "https://github.com/ggml-org/llama.cpp/releases/tag/b13368",
        (
            "https://github.com/ggml-org/llama.cpp/blob/"
            "7b923e60af99239b876f33c192b736623ab573cf/tools/server/README.md"
        ),
        (
            "https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/tree/"
            "7dabda4d13d513e3e842b20f0d435c732f172cbe"
        ),
    ),
    assumptions=(
        "The pinned official macOS arm64 release embeds the Metal backend.",
        "The public Q4_K_M GGUF is intended for llama.cpp and supports Instruct chat.",
        "The managed server is launched with --offline so it cannot fetch a model.",
        "The exact archive and model bytes are verified before publication.",
        "Live Metal inference, memory fit and prompt quality remain UNRUN.",
    ),
)


@dataclass(frozen=True)
class RuntimeReason:
    code: str
    message: str
    blocking: bool = True
    detected: Any = None
    required: Any = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "blocking": self.blocking,
            "detected": self.detected,
            "required": self.required,
        }


@dataclass(frozen=True)
class LlmLaunch:
    mode: Literal["managed"]
    command: tuple[str, ...] | None
    working_dir: Path
    expected_model_id: str
    host: str
    port: int
    executable: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "command": list(self.command) if self.command is not None else None,
            "working_dir": str(self.working_dir),
            "expected_model_id": self.expected_model_id,
            "host": self.host,
            "port": self.port,
            "executable": self.executable,
        }


@dataclass(frozen=True)
class LlmPlan:
    contract: str
    runtime_id: str
    state: Literal["provisionable", "ready", "blocked"]
    platform: dict[str, Any]
    spec: dict[str, Any]
    actions: tuple[str, ...]
    existing_runtime: dict[str, Any] | None
    launch: LlmLaunch | None
    reasons: tuple[RuntimeReason, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "contract": self.contract,
            "runtime_id": self.runtime_id,
            "state": self.state,
            "platform": self.platform,
            "spec": self.spec,
            "actions": list(self.actions),
            "existing_runtime": self.existing_runtime,
            "launch": self.launch.as_dict() if self.launch else None,
            "reasons": [reason.as_dict() for reason in self.reasons],
        }


@dataclass(frozen=True)
class LlmStatus:
    contract: str
    runtime_id: str
    state: Literal["ready", "unavailable", "blocked"]
    kind: Literal["managed", "external"] | None
    endpoint: dict[str, Any]
    completion_ready: bool
    renderer_impact: Literal["none"]
    reasons: tuple[RuntimeReason, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "contract": self.contract,
            "runtime_id": self.runtime_id,
            "state": self.state,
            "kind": self.kind,
            "endpoint": self.endpoint,
            "completion_ready": self.completion_ready,
            "renderer_impact": self.renderer_impact,
            "reasons": [reason.as_dict() for reason in self.reasons],
        }


@dataclass
class LlmOperation:
    id: str
    status: Literal["pending", "running", "ready", "cancelled", "failed"] = (
        "pending"
    )
    cancel_requested: bool = False
    logs: list[str] = field(default_factory=list)

    def cancel(self) -> None:
        self.cancel_requested = True

    def log(self, message: str) -> None:
        value = message.strip()
        if value:
            self.logs.append(value)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "status": self.status,
            "cancel_requested": self.cancel_requested,
            "logs": list(self.logs),
        }


class ArtifactTransfer(Protocol):
    async def fetch(
        self,
        artifact: ArtifactPin,
        destination: Path,
        operation: LlmOperation,
    ) -> None:
        """Fetch one explicitly requested artifact into a private staging file."""


class HttpArtifactTransfer:
    def __init__(self, *, timeout: float = 120.0) -> None:
        self.timeout = timeout

    async def fetch(
        self,
        artifact: ArtifactPin,
        destination: Path,
        operation: LlmOperation,
    ) -> None:
        timeout = httpx.Timeout(self.timeout, read=None)
        try:
            async with httpx.AsyncClient(
                timeout=timeout,
                follow_redirects=True,
            ) as client, client.stream("GET", artifact.url) as response:
                response.raise_for_status()
                with destination.open("wb") as handle:
                    async for chunk in response.aiter_bytes():
                        if operation.cancel_requested:
                            raise asyncio.CancelledError
                        handle.write(chunk)
        except asyncio.CancelledError:
            raise
        except httpx.HTTPError as exc:
            raise LlmRuntimeProvisionError(
                f"Could not transfer pinned {artifact.id} artifact: "
                f"{exc.__class__.__name__}"
            ) from exc


@dataclass(frozen=True)
class _EndpointObservation:
    url: str
    reachable: bool
    model_ids: tuple[str, ...]
    http_status: int | None
    error: str | None

    def as_dict(self, expected_model_id: str) -> dict[str, Any]:
        return {
            "url": self.url,
            "reachable": self.reachable,
            "models": list(self.model_ids),
            "expected_model_id": expected_model_id,
            "model_ready": expected_model_id in self.model_ids,
            "http_status": self.http_status,
            "error": self.error,
        }


@dataclass(frozen=True)
class RetainedSpawn:
    process: Any
    state_dir: str
    phase: Literal["unregistered", "registered", "cleanup_pending"]
    identity: dict[str, Any] | None = None
    published: bool = False


@dataclass(frozen=True)
class _IntegrityProof:
    spec: dict[str, Any]
    manifest: dict[str, Any]
    manifest_identity: dict[str, int]
    model_identity: dict[str, int]
    server_identity: dict[str, int]


class LlmRuntimeManager:
    """Plan, provision and run one pinned local Qwen runtime."""

    _active_destinations: ClassVar[set[str]] = set()
    _spawn_handles: ClassVar[dict[tuple[str, int], RetainedSpawn]] = {}
    _fallback_locks: ClassVar[dict[tuple[int, str], asyncio.Lock]] = {}

    def __init__(
        self,
        *,
        url: str = config.LLM_URL,
        data_dir: Path = config.DATA_DIR,
        state_dir: Path = config.STATE_DIR,
        spec: ManagedLlmSpec = MACOS_QWEN_LLM_SPEC,
        externally_configured: bool | None = None,
        transfer: ArtifactTransfer | None = None,
        identity_probe: Any | None = None,
        process_factory: Any = subprocess.Popen,
        http_transport: httpx.AsyncBaseTransport | None = None,
        startup_timeout: float = START_TIMEOUT_SECONDS,
        poll_interval: float = POLL_INTERVAL_SECONDS,
        termination_grace_timeout: float = 5.0,
        termination_kill_timeout: float = 2.0,
    ) -> None:
        self.url = url.rstrip("/")
        self.data_dir_supplied = Path(data_dir).expanduser().absolute()
        self.state_dir_supplied = Path(state_dir).expanduser().absolute()
        self.managed_root = (
            self.data_dir_supplied / "llm-runtime" / spec.runtime_id
        )
        self.state_dir = self.state_dir_supplied / "llm-runtime" / spec.runtime_id
        self.pid_path = self.state_dir / "server.pid"
        self.identity_path = self.state_dir / "server.identity.json"
        self.log_path = self.state_dir / "server.log"
        self.manifest_path = self.managed_root / MANIFEST_NAME
        self.server_executable = self.managed_root / str(spec.server.executable)
        self.model_path = self.managed_root / "models" / spec.model.filename
        self.spec = spec
        self.externally_configured = (
            externally_configured
            if externally_configured is not None
            else (
                self.url != DEFAULT_LLM_URL
                or config.LLM_COMMAND is not None
                or config.path_from_environment("KIYORA_LLM_URL")
                or config.path_from_environment("KIYORA_LLM_COMMAND")
            )
        )
        self.transfer = transfer or HttpArtifactTransfer()
        self.identity_probe = identity_probe or self._process_identity
        self._process_factory = process_factory
        self.http_transport = http_transport
        self.startup_timeout = max(0.05, startup_timeout)
        self.poll_interval = max(0.01, poll_interval)
        self.termination_grace_timeout = max(0.0, termination_grace_timeout)
        self.termination_kill_timeout = max(0.0, termination_kill_timeout)
        self._integrity_lock = asyncio.Lock()
        self._integrity_proof: _IntegrityProof | None = None
        self._integrity_task: asyncio.Task[
            tuple[bool, str | None, _IntegrityProof | None]
        ] | None = None

    @staticmethod
    def _host_platform_probe() -> dict[str, Any]:
        system = platform.system().lower()
        machine = platform.machine().lower()
        macos_version: tuple[int, int, int] | None = None
        if system == "darwin":
            raw = platform.mac_ver()[0]
            try:
                parts = tuple(int(value) for value in raw.split("."))
                macos_version = (
                    (*parts, 0, 0)[:3]
                    if parts
                    else None
                )
            except ValueError:
                macos_version = None
        return {
            "system": system,
            "machine": machine,
            "macos_version": macos_version,
        }

    async def _http_json(self, path: str) -> Any:
        async with httpx.AsyncClient(
            timeout=2.0,
            transport=self.http_transport,
        ) as client:
            response = await client.get(self.url + path)
            response.raise_for_status()
            return response.json()

    async def _observe_endpoint(self) -> _EndpointObservation:
        public_url = self._public_url()
        try:
            payload = await self._http_json("/v1/models")
        except httpx.HTTPStatusError as exc:
            return _EndpointObservation(
                url=public_url,
                reachable=True,
                model_ids=(),
                http_status=exc.response.status_code,
                error=f"http_{exc.response.status_code}",
            )
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            return _EndpointObservation(
                url=public_url,
                reachable=True,
                model_ids=(),
                http_status=None,
                error=exc.__class__.__name__,
            )
        except (httpx.RequestError, OSError, TimeoutError) as exc:
            return _EndpointObservation(
                url=public_url,
                reachable=False,
                model_ids=(),
                http_status=None,
                error=exc.__class__.__name__,
            )
        except ValueError as exc:
            return _EndpointObservation(
                url=public_url,
                reachable=True,
                model_ids=(),
                http_status=None,
                error=exc.__class__.__name__,
            )
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            return _EndpointObservation(
                url=public_url,
                reachable=True,
                model_ids=(),
                http_status=None,
                error="malformed_models_response",
            )
        model_ids = tuple(
            item["id"]
            for item in payload["data"]
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        )
        return _EndpointObservation(
            url=public_url,
            reachable=True,
            model_ids=model_ids,
            http_status=200,
            error=None,
        )

    def _public_url(self) -> str:
        parsed = urlparse(self.url)
        if parsed.username is None and parsed.password is None:
            return self.url
        host = parsed.hostname or "<redacted-host>"
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        try:
            port = parsed.port
        except ValueError:
            port = None
        netloc = f"{host}:{port}" if port is not None else host
        return urlunsplit(
            (
                parsed.scheme,
                netloc,
                parsed.path,
                parsed.query,
                parsed.fragment,
            )
        )

    @staticmethod
    def _url_host_port(url: str) -> tuple[str, int] | None:
        parsed = urlparse(url)
        if (
            parsed.scheme != "http"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.params
            or parsed.query
            or parsed.fragment
        ):
            return None
        try:
            port = parsed.port or 80
        except ValueError:
            return None
        return parsed.hostname, port

    @staticmethod
    def _is_loopback(host: str) -> bool:
        if host in {"localhost", "localhost.localdomain"}:
            return True
        try:
            return ip_address(host).is_loopback
        except ValueError:
            return False

    def _platform_reasons(
        self,
        observed: dict[str, Any],
    ) -> tuple[RuntimeReason, ...]:
        reasons: list[RuntimeReason] = []
        if observed.get("system") != "darwin":
            reasons.append(
                RuntimeReason(
                    code="llm_platform_unsupported",
                    message="The pinned native LLM binary supports macOS only.",
                    detected=observed.get("system"),
                    required="darwin",
                )
            )
        if observed.get("machine") != "arm64":
            reasons.append(
                RuntimeReason(
                    code="llm_architecture_unsupported",
                    message="The pinned native LLM binary supports arm64 only.",
                    detected=observed.get("machine"),
                    required="arm64",
                )
            )
        version = observed.get("macos_version")
        if (
            observed.get("system") == "darwin"
            and (
                not isinstance(version, tuple)
                or version[:2] < self.spec.minimum_macos_version
            )
        ):
            reasons.append(
                RuntimeReason(
                    code="llm_macos_version_unsupported",
                    message="The pinned native LLM binary needs a newer macOS.",
                    detected=".".join(str(value) for value in version)
                    if isinstance(version, tuple)
                    else None,
                    required=".".join(
                        str(value) for value in self.spec.minimum_macos_version
                    ),
                )
            )
        return tuple(reasons)

    def _available_bytes(self) -> int | None:
        current = self.managed_root
        while not current.exists() and current != current.parent:
            current = current.parent
        try:
            return shutil.disk_usage(current).free
        except OSError:
            return None

    def _capacity_reason(self) -> RuntimeReason | None:
        available = self._available_bytes()
        if available is None:
            return RuntimeReason(
                code="llm_disk_capacity_unknown",
                message="Available space for the managed LLM could not be determined.",
                required=self.spec.minimum_free_bytes,
            )
        if available < self.spec.minimum_free_bytes:
            return RuntimeReason(
                code="llm_disk_capacity_insufficient",
                message="The managed LLM needs more free local disk space.",
                detected=available,
                required=self.spec.minimum_free_bytes,
            )
        return None

    @staticmethod
    def _sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def _read_manifest(self) -> dict[str, Any] | None:
        snapshot = self._manifest_snapshot()
        return snapshot[0] if snapshot is not None else None

    def _installed_runtime(self) -> dict[str, Any] | None:
        if not self.managed_root.exists():
            return None
        manifest = self._read_manifest()
        files = manifest.get("files") if manifest is not None else None
        server_digest = (
            files.get("server_executable_sha256")
            if isinstance(files, dict)
            else None
        )
        try:
            server_ready = (
                self.server_executable.is_file()
                and self.server_executable.stat().st_size > 0
                and os.access(self.server_executable, os.X_OK)
            )
            model_ready = (
                self.model_path.is_file()
                and self.model_path.stat().st_size == self.spec.model.size_bytes
            )
        except OSError:
            server_ready = False
            model_ready = False
        complete = bool(
            manifest is not None
            and manifest.get("schema") == MANIFEST_SCHEMA
            and manifest.get("spec") == self.spec.as_dict()
            and isinstance(files, dict)
            and isinstance(server_digest, str)
            and re.fullmatch(r"[0-9a-f]{64}", server_digest)
            and files.get("server_archive_sha256") == self.spec.server.sha256
            and files.get("model_sha256") == self.spec.model.sha256
            and server_ready
            and model_ready
        )
        return {
            "root": str(self.managed_root),
            "installed": complete,
            "manifest_present": manifest is not None,
            "integrity": "pinned_metadata" if complete else "invalid",
            "server_executable": str(self.server_executable),
            "model_path": str(self.model_path),
        }

    @staticmethod
    def _stat_identity(value: os.stat_result) -> dict[str, int]:
        return {
            "size": value.st_size,
            "device": value.st_dev,
            "inode": value.st_ino,
            "mtime_ns": value.st_mtime_ns,
            "ctime_ns": value.st_ctime_ns,
        }

    @staticmethod
    def _open_nonblocking_regular(path: Path) -> tuple[int, os.stat_result]:
        flags = (
            os.O_RDONLY
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0)
        )
        fd = os.open(path, flags)
        try:
            opened = os.fstat(fd)
            if not stat.S_ISREG(opened.st_mode):
                raise OSError("path is not a regular file")
            return fd, opened
        except BaseException:
            os.close(fd)
            raise

    def _manifest_snapshot(self) -> tuple[dict[str, Any], dict[str, int]] | None:
        try:
            fd, opened = self._open_nonblocking_regular(self.manifest_path)
            with os.fdopen(fd, "rb") as handle:
                raw = handle.read(1024 * 1024 + 1)
                after = os.fstat(handle.fileno())
            current = self.manifest_path.stat()
            if len(raw) > 1024 * 1024:
                return None
            before_identity = self._stat_identity(opened)
            after_identity = self._stat_identity(after)
            if (
                before_identity != after_identity
                or after_identity != self._stat_identity(current)
            ):
                return None
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict):
                return None
            return payload, after_identity
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None

    def _stable_file_digest(
        self,
        path: Path,
    ) -> tuple[str, dict[str, int]] | None:
        try:
            fd, opened = self._open_nonblocking_regular(path)
            digest = hashlib.sha256()
            with os.fdopen(fd, "rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
                after = os.fstat(handle.fileno())
            before_identity = self._stat_identity(opened)
            after_identity = self._stat_identity(after)
            fd_current, current = self._open_nonblocking_regular(path)
            os.close(fd_current)
            if (
                before_identity != after_identity
                or after_identity != self._stat_identity(current)
            ):
                return None
            return digest.hexdigest(), after_identity
        except OSError:
            return None

    def _proof_matches_current_files(
        self,
        proof: _IntegrityProof,
    ) -> bool:
        manifest = self._manifest_snapshot()
        if (
            manifest is None
            or proof.spec != self.spec.as_dict()
            or manifest[0] != proof.manifest
            or manifest[1] != proof.manifest_identity
        ):
            return False
        try:
            model_fd, model = self._open_nonblocking_regular(self.model_path)
            os.close(model_fd)
            server_fd, server = self._open_nonblocking_regular(
                self.server_executable,
            )
            os.close(server_fd)
        except OSError:
            return False
        return (
            self._stat_identity(model) == proof.model_identity
            and self._stat_identity(server) == proof.server_identity
        )

    def _manifest_matches_spec(self, manifest: dict[str, Any]) -> bool:
        files = manifest.get("files")
        return bool(
            manifest.get("schema") == MANIFEST_SCHEMA
            and manifest.get("spec") == self.spec.as_dict()
            and isinstance(files, dict)
            and files.get("server_archive_sha256") == self.spec.server.sha256
            and files.get("model_sha256") == self.spec.model.sha256
            and isinstance(files.get("server_executable_sha256"), str)
            and re.fullmatch(
                r"[0-9a-f]{64}",
                files.get("server_executable_sha256"),
            )
        )

    def _fresh_integrity_verification(
        self,
    ) -> tuple[bool, str | None, _IntegrityProof | None]:
        existing = self._installed_runtime()
        if existing is None:
            return False, "The managed LLM is not installed.", None
        if not existing["installed"]:
            return (
                False,
                "The managed LLM installation is incomplete or mismatched.",
                None,
            )
        before = self._manifest_snapshot()
        if before is None:
            return False, "The managed LLM integrity manifest is invalid.", None
        manifest, manifest_identity = before
        if not self._manifest_matches_spec(manifest):
            return (
                False,
                "The managed LLM integrity manifest does not match the pinned spec.",
                None,
            )
        files = manifest.get("files")
        assert isinstance(files, dict)
        model = self._stable_file_digest(self.model_path)
        server = self._stable_file_digest(self.server_executable)
        if self._manifest_snapshot() != before:
            return (
                False,
                "The managed LLM manifest changed while files were verified.",
                None,
            )
        if model is None or server is None:
            return (
                False,
                "The managed LLM files changed while they were verified.",
                None,
            )
        try:
            model_fd, current_model_stat = self._open_nonblocking_regular(
                self.model_path,
            )
            os.close(model_fd)
            server_fd, current_server_stat = self._open_nonblocking_regular(
                self.server_executable,
            )
            os.close(server_fd)
            current_model = self._stat_identity(current_model_stat)
            current_server = self._stat_identity(current_server_stat)
        except OSError:
            return (
                False,
                "The managed LLM files could not be revalidated.",
                None,
            )
        if current_model != model[1] or current_server != server[1]:
            return (
                False,
                "The managed LLM files changed while they were verified.",
                None,
            )
        if model[0] != self.spec.model.sha256:
            return (
                False,
                "The managed Qwen model failed its pinned SHA-256 check.",
                None,
            )
        if server[0] != files.get("server_executable_sha256"):
            return (
                False,
                "The managed llama-server executable failed integrity checks.",
                None,
            )
        proof = _IntegrityProof(
            spec=self.spec.as_dict(),
            manifest=manifest,
            manifest_identity=manifest_identity,
            model_identity=model[1],
            server_identity=server[1],
        )
        return True, None, proof

    async def _run_integrity_verification(
        self,
    ) -> tuple[bool, str | None, _IntegrityProof | None]:
        task = asyncio.current_task()
        try:
            result = await asyncio.to_thread(
                self._fresh_integrity_verification,
            )
            async with self._integrity_lock:
                if self._integrity_task is task:
                    self._integrity_proof = result[2] if result[0] else None
            return result
        finally:
            async with self._integrity_lock:
                if self._integrity_task is task:
                    self._integrity_task = None

    async def _verify_installed(
        self,
        integrity_mode: Literal["fresh", "cached"] = "fresh",
    ) -> tuple[bool, str | None]:
        if integrity_mode not in {"fresh", "cached"}:
            raise ValueError("integrity_mode must be 'fresh' or 'cached'")
        async with self._integrity_lock:
            if (
                integrity_mode == "cached"
                and self._integrity_proof is not None
                and await asyncio.to_thread(
                    self._proof_matches_current_files,
                    self._integrity_proof,
                )
            ):
                return True, None
            task = self._integrity_task
            if task is None:
                task = asyncio.create_task(
                    self._run_integrity_verification(),
                )
                self._integrity_task = task
        verified, detail, _proof = await asyncio.shield(task)
        return verified, detail

    @staticmethod
    def _parse_darwin_process_argv(raw: bytes) -> list[str] | None:
        if len(raw) < 4:
            return None
        argc = int.from_bytes(raw[:4], byteorder="little", signed=True)
        if argc <= 0 or argc > 4096:
            return None
        executable_end = raw.find(b"\0", 4)
        if executable_end < 4:
            return None
        cursor = executable_end
        while cursor < len(raw) and raw[cursor] == 0:
            cursor += 1
        argv: list[str] = []
        for _ in range(argc):
            end = raw.find(b"\0", cursor)
            if end < 0:
                return None
            argv.append(os.fsdecode(raw[cursor:end]))
            cursor = end + 1
        return argv or None

    @classmethod
    def _darwin_process_argv(cls, pid: int) -> list[str] | None:
        try:
            libc = ctypes.CDLL(None, use_errno=True)
            sysctl = libc.sysctl
            sysctl.argtypes = [
                ctypes.POINTER(ctypes.c_int),
                ctypes.c_uint,
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_size_t),
                ctypes.c_void_p,
                ctypes.c_size_t,
            ]
            mib = (ctypes.c_int * 3)(1, 49, pid)
            size = ctypes.c_size_t()
            if sysctl(mib, 3, None, ctypes.byref(size), None, 0) != 0:
                return None
            if size.value <= 4 or size.value > 1024 * 1024:
                return None
            buffer = ctypes.create_string_buffer(size.value)
            actual = ctypes.c_size_t(size.value)
            if sysctl(
                mib,
                3,
                buffer,
                ctypes.byref(actual),
                None,
                0,
            ) != 0:
                return None
            return cls._parse_darwin_process_argv(buffer.raw[:actual.value])
        except (AttributeError, OSError, ValueError):
            return None

    @classmethod
    def _process_argv(cls, pid: int) -> list[str] | None:
        if platform.system().lower() == "darwin":
            return cls._darwin_process_argv(pid)
        try:
            raw = Path(f"/proc/{pid}/cmdline").read_bytes()
            if raw:
                return [
                    part.decode("utf-8", "replace")
                    for part in raw.split(b"\x00")
                    if part
                ]
        except OSError:
            pass
        return None

    @staticmethod
    def _process_start_id(pid: int) -> str | None:
        stat_path = Path(f"/proc/{pid}/stat")
        try:
            fields = stat_path.read_text().split()
            return fields[21] if len(fields) > 21 else None
        except OSError:
            pass
        try:
            result = subprocess.run(
                ["ps", "-p", str(pid), "-o", "lstart="],
                capture_output=True,
                text=True,
                check=False,
                timeout=2,
            )
            value = result.stdout.strip()
            return value if result.returncode == 0 and value else None
        except (OSError, subprocess.SubprocessError):
            return None

    @staticmethod
    def _process_cwd(pid: int) -> str | None:
        try:
            return str(Path(f"/proc/{pid}/cwd").resolve(strict=True))
        except OSError:
            pass
        try:
            result = subprocess.run(
                ["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"],
                capture_output=True,
                text=True,
                check=False,
                timeout=2,
            )
            if result.returncode == 0:
                for line in result.stdout.splitlines():
                    if line.startswith("n"):
                        return line[1:]
        except (OSError, subprocess.SubprocessError):
            pass
        return None

    @classmethod
    def _process_identity(cls, pid: int) -> dict[str, Any] | None:
        argv = cls._process_argv(pid)
        start_id = cls._process_start_id(pid)
        cwd = cls._process_cwd(pid)
        if not argv or start_id is None or cwd is None:
            return None
        executable = Path(argv[0]).resolve() if Path(argv[0]).is_absolute() else argv[0]
        return {
            "pid": pid,
            "argv": argv,
            "executable": str(executable),
            "start_id": start_id,
            "working_dir": cwd,
        }

    def _read_identity(self) -> dict[str, Any] | None:
        try:
            payload = json.loads(self.identity_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return payload if isinstance(payload, dict) else None

    def _read_pid(self) -> int | None:
        try:
            pid = int(self.pid_path.read_text().strip())
        except (OSError, ValueError):
            return None
        return pid if pid > 0 else None

    def _owned_pid(self) -> int | None:
        pid = self._read_pid()
        identity = self._read_identity()
        if pid is None or identity is None:
            return None
        actual = self.identity_probe(pid)
        if actual is None:
            return None
        expected_argv = identity.get("argv")
        if (
            identity.get("pid") != pid
            or not isinstance(expected_argv, list)
            or actual.get("argv") != expected_argv
            or actual.get("executable") != identity.get("executable")
            or actual.get("start_id") != identity.get("start_id")
            or actual.get("working_dir") != identity.get("working_dir")
        ):
            return None
        try:
            expected_launch = self._managed_launch()
        except LlmRuntimeOwnershipError:
            return None
        expected_command = expected_launch.command
        if expected_command is None:
            return None
        if (
            expected_argv != list(expected_command)
            or actual.get("argv") != list(expected_command)
            or actual.get("working_dir") != str(
                expected_launch.working_dir.resolve()
            )
            or identity.get("working_dir") != str(
                expected_launch.working_dir.resolve()
            )
        ):
            return None
        return pid

    async def _owned_pid_async(self) -> int | None:
        return await asyncio.to_thread(self._owned_pid)

    @staticmethod
    def _listener_owner_pids(
        host: str,
        port: int,
    ) -> set[int] | None:
        try:
            result = subprocess.run(
                [
                    "lsof",
                    "-nP",
                    f"-iTCP@{host}:{port}",
                    "-sTCP:LISTEN",
                    "-t",
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=2,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if result.returncode not in {0, 1}:
            return None
        try:
            return {
                int(line)
                for line in result.stdout.splitlines()
                if line.strip().isdigit() and int(line) > 0
            }
        except ValueError:
            return None

    async def _managed_listener_owned(self, pid: int) -> bool:
        address = self._url_host_port(self.url)
        if address is None or not self._is_loopback(address[0]):
            return False
        owners = await asyncio.to_thread(
            self._listener_owner_pids,
            address[0],
            address[1],
        )
        return owners == {pid}

    def _public_platform(self, observed: dict[str, Any]) -> dict[str, Any]:
        version = observed.get("macos_version")
        return {
            "system": observed.get("system"),
            "machine": observed.get("machine"),
            "macos_version": (
                ".".join(str(value) for value in version)
                if isinstance(version, tuple)
                else None
            ),
            "required": self.spec.platform_id,
            "minimum_macos_version": ".".join(
                str(value) for value in self.spec.minimum_macos_version
            ),
        }

    def _managed_launch(self) -> LlmLaunch:
        return self._launch_descriptor(executable=True)

    def _launch_descriptor(self, *, executable: bool) -> LlmLaunch:
        address = self._url_host_port(self.url)
        if address is None or not self._is_loopback(address[0]):
            raise LlmRuntimeOwnershipError(
                "Managed llama-server launch requires an explicit loopback URL."
            )
        host, port = address
        command = (
            str(self.server_executable),
            "--model",
            str(self.model_path),
            "--alias",
            self.spec.model.expected_model_id or EXPECTED_MODEL_ID,
            "--host",
            host,
            "--port",
            str(port),
            "--offline",
            "--no-webui",
            "--n-gpu-layers",
            "all",
        )
        return LlmLaunch(
            mode="managed",
            command=command if executable else None,
            working_dir=self.managed_root,
            expected_model_id=(
                self.spec.model.expected_model_id or EXPECTED_MODEL_ID
            ),
            host=host,
            port=port,
            executable=executable,
        )

    def _credential_reason(self) -> RuntimeReason | None:
        parsed = urlparse(self.url)
        if parsed.username is None and parsed.password is None:
            return None
        return RuntimeReason(
            code="llm_endpoint_embedded_credentials",
            message=(
                "The local LLM endpoint URL must not contain embedded credentials."
            ),
            detected={"url_has_credentials": True},
        )

    def launch(self) -> LlmLaunch:
        if self.externally_configured:
            raise LlmRuntimeOwnershipError(
                "Kiyora does not own an explicitly configured LLM command."
            )
        existing = self._installed_runtime()
        if existing is None or not existing["installed"]:
            raise LlmRuntimeProvisionError(
                "A managed install must exist before a launch preview can be created."
            )
        return self._launch_descriptor(executable=False)

    def _planned_launch(self) -> LlmLaunch | None:
        existing = self._installed_runtime()
        if self.externally_configured or existing is None or not existing["installed"]:
            return None
        try:
            return self._launch_descriptor(executable=False)
        except LlmRuntimeOwnershipError:
            return None

    async def plan(
        self,
        *,
        integrity_mode: Literal["fresh", "cached"] = "fresh",
    ) -> LlmPlan:
        observed_platform = self._host_platform_probe()
        platform_reasons = self._platform_reasons(observed_platform)
        credential_reason = self._credential_reason()
        if credential_reason is not None:
            return LlmPlan(
                contract=CONTRACT,
                runtime_id=self.spec.runtime_id,
                state="blocked",
                platform=self._public_platform(observed_platform),
                spec=self.spec.as_dict(),
                actions=(),
                existing_runtime=self._installed_runtime(),
                launch=None,
                reasons=(credential_reason,),
            )
        endpoint = await self._observe_endpoint()
        expected = self.spec.model.expected_model_id or EXPECTED_MODEL_ID
        model_ready = expected in endpoint.model_ids

        if self.externally_configured:
            if endpoint.reachable and model_ready:
                return LlmPlan(
                    contract=CONTRACT,
                    runtime_id=self.spec.runtime_id,
                    state="ready",
                    platform=self._public_platform(observed_platform),
                    spec=self.spec.as_dict(),
                    actions=("reuse_external",),
                    existing_runtime=None,
                    launch=None,
                    reasons=(),
                )
            reason = RuntimeReason(
                code=(
                    (
                        "llm_external_endpoint_incompatible"
                        if endpoint.error
                        else "llm_external_model_mismatch"
                    )
                    if endpoint.reachable
                    else "llm_external_endpoint_unavailable"
                ),
                message=(
                    (
                        f"The configured LLM endpoint responded incompatibly: "
                        f"{endpoint.error}."
                        if endpoint.error
                        else (
                            "The explicitly configured LLM endpoint does not "
                            f"expose {expected}."
                        )
                    )
                    if endpoint.reachable
                    else "The explicitly configured LLM endpoint is unavailable."
                ),
                detected=endpoint.as_dict(expected),
                required=expected,
            )
            return LlmPlan(
                contract=CONTRACT,
                runtime_id=self.spec.runtime_id,
                state="blocked",
                platform=self._public_platform(observed_platform),
                spec=self.spec.as_dict(),
                actions=(),
                existing_runtime=None,
                launch=None,
                reasons=(reason,),
            )

        existing = self._installed_runtime()
        if existing is not None and existing["installed"]:
            verified, detail = await self._verify_installed(integrity_mode)
            existing = {
                **existing,
                "integrity": "verified" if verified else "invalid",
                "integrity_detail": detail,
            }
            endpoint = await self._observe_endpoint()
            model_ready = expected in endpoint.model_ids
        local_address = self._url_host_port(self.url)
        if local_address is None or not self._is_loopback(local_address[0]):
            platform_reasons += (
                RuntimeReason(
                    code="llm_managed_endpoint_non_loopback",
                    message="A managed LLM must bind to an explicit loopback URL.",
                    detected=self.url,
                    required="http loopback host and port",
                ),
            )
        if endpoint.reachable:
            owned_pid = await self._owned_pid_async()
            owned = (
                owned_pid is not None
                and await self._managed_listener_owned(owned_pid)
            )
            if not model_ready:
                return LlmPlan(
                    contract=CONTRACT,
                    runtime_id=self.spec.runtime_id,
                    state="blocked",
                    platform=self._public_platform(observed_platform),
                    spec=self.spec.as_dict(),
                    actions=(),
                    existing_runtime=existing,
                    launch=None,
                    reasons=(
                        RuntimeReason(
                            code=(
                                "llm_endpoint_incompatible"
                                if endpoint.error
                                else "llm_endpoint_model_mismatch"
                            ),
                            message=(
                                (
                                    "The listener at the managed LLM endpoint "
                                    f"responded incompatibly: {endpoint.error}."
                                )
                                if endpoint.error
                                else (
                                    "The listener at the managed LLM endpoint does "
                                    f"not expose {expected}."
                                )
                            ),
                            detected=endpoint.as_dict(expected),
                            required=expected,
                        ),
                    ),
                )
            if not owned:
                return LlmPlan(
                    contract=CONTRACT,
                    runtime_id=self.spec.runtime_id,
                    state="blocked",
                    platform=self._public_platform(observed_platform),
                    spec=self.spec.as_dict(),
                    actions=(),
                    existing_runtime=existing,
                    launch=None,
                    reasons=(
                        RuntimeReason(
                            code="llm_endpoint_not_owned",
                            message=(
                                "Kiyora refuses to reuse or stop an unverifiable listener "
                                "at the managed LLM endpoint."
                            ),
                            detected=endpoint.as_dict(expected),
                        ),
                    ),
                )
            if (
                existing is None
                or not existing["installed"]
                or existing.get("integrity") != "verified"
            ):
                return LlmPlan(
                    contract=CONTRACT,
                    runtime_id=self.spec.runtime_id,
                    state="blocked",
                    platform=self._public_platform(observed_platform),
                    spec=self.spec.as_dict(),
                    actions=(),
                    existing_runtime=existing,
                    launch=None,
                    reasons=(
                        RuntimeReason(
                            code="llm_managed_runtime_unverified",
                            message=(
                                "The owned listener no longer has a matching verified "
                                "managed install."
                            ),
                            detected=existing,
                        ),
                    ),
                )
            return LlmPlan(
                contract=CONTRACT,
                runtime_id=self.spec.runtime_id,
                state="ready",
                platform=self._public_platform(observed_platform),
                spec=self.spec.as_dict(),
                actions=("reuse_managed",),
                existing_runtime=existing,
                launch=self._planned_launch(),
                reasons=(),
            )

        capacity_reason = self._capacity_reason()
        reasons = platform_reasons
        if capacity_reason is not None:
            reasons += (capacity_reason,)
        if reasons:
            return LlmPlan(
                contract=CONTRACT,
                runtime_id=self.spec.runtime_id,
                state="blocked",
                platform=self._public_platform(observed_platform),
                spec=self.spec.as_dict(),
                actions=(),
                existing_runtime=existing,
                launch=None,
                reasons=reasons,
            )
        if existing is not None:
            if (
                not existing["installed"]
                or existing.get("integrity") != "verified"
            ):
                return LlmPlan(
                    contract=CONTRACT,
                    runtime_id=self.spec.runtime_id,
                    state="blocked",
                    platform=self._public_platform(observed_platform),
                    spec=self.spec.as_dict(),
                    actions=(),
                    existing_runtime=existing,
                    launch=None,
                    reasons=(
                        RuntimeReason(
                            code="llm_managed_runtime_repair_required",
                            message=(
                                "The managed LLM directory is incomplete or does not "
                                "match the reviewed runtime spec."
                            ),
                            detected=existing,
                        ),
                    ),
                )
            return LlmPlan(
                contract=CONTRACT,
                runtime_id=self.spec.runtime_id,
                state="ready",
                platform=self._public_platform(observed_platform),
                spec=self.spec.as_dict(),
                actions=("start_managed",),
                existing_runtime=existing,
                launch=self._planned_launch(),
                reasons=(),
            )
        return LlmPlan(
            contract=CONTRACT,
            runtime_id=self.spec.runtime_id,
            state="provisionable",
            platform=self._public_platform(observed_platform),
            spec=self.spec.as_dict(),
            actions=("provision_managed",),
            existing_runtime=None,
            launch=None,
            reasons=(),
        )

    async def status(
        self,
        *,
        integrity_mode: Literal["fresh", "cached"] = "fresh",
    ) -> LlmStatus:
        credential_reason = self._credential_reason()
        if credential_reason is not None:
            return LlmStatus(
                contract=CONTRACT,
                runtime_id=self.spec.runtime_id,
                state="blocked",
                kind="external" if self.externally_configured else None,
                endpoint={
                    "url": self._public_url(),
                    "reachable": False,
                    "models": [],
                    "expected_model_id": (
                        self.spec.model.expected_model_id or EXPECTED_MODEL_ID
                    ),
                    "model_ready": False,
                    "http_status": None,
                    "error": "embedded_credentials_refused",
                },
                completion_ready=False,
                renderer_impact="none",
                reasons=(credential_reason,),
            )
        endpoint = await self._observe_endpoint()
        expected = self.spec.model.expected_model_id or EXPECTED_MODEL_ID
        model_ready = expected in endpoint.model_ids
        endpoint_public = endpoint.as_dict(expected)

        if self.externally_configured:
            if endpoint.reachable and model_ready:
                return LlmStatus(
                    contract=CONTRACT,
                    runtime_id=self.spec.runtime_id,
                    state="ready",
                    kind="external",
                    endpoint=endpoint_public,
                    completion_ready=True,
                    renderer_impact="none",
                    reasons=(),
                )
            reason = RuntimeReason(
                code=(
                    (
                        "llm_external_endpoint_incompatible"
                        if endpoint.error
                        else "llm_external_model_mismatch"
                    )
                    if endpoint.reachable
                    else "llm_external_endpoint_unavailable"
                ),
                message=(
                    (
                        f"The configured LLM endpoint responded incompatibly: "
                        f"{endpoint.error}."
                        if endpoint.error
                        else f"The configured external LLM does not expose {expected}."
                    )
                    if endpoint.reachable
                    else "The configured external LLM endpoint is unavailable."
                ),
                detected=endpoint_public,
                required=expected,
            )
            return LlmStatus(
                contract=CONTRACT,
                runtime_id=self.spec.runtime_id,
                state="blocked",
                kind="external",
                endpoint=endpoint_public,
                completion_ready=False,
                renderer_impact="none",
                reasons=(reason,),
            )

        platform_reasons = self._platform_reasons(self._host_platform_probe())
        if platform_reasons:
            return LlmStatus(
                contract=CONTRACT,
                runtime_id=self.spec.runtime_id,
                state="blocked",
                kind=None,
                endpoint=endpoint_public,
                completion_ready=False,
                renderer_impact="none",
                reasons=platform_reasons,
            )
        existing = self._installed_runtime()
        if existing is not None and existing["installed"]:
            verified, detail = await self._verify_installed(integrity_mode)
            existing = {
                **existing,
                "integrity": "verified" if verified else "invalid",
                "integrity_detail": detail,
            }
            endpoint = await self._observe_endpoint()
            model_ready = expected in endpoint.model_ids
            endpoint_public = endpoint.as_dict(expected)
        owned_pid = await self._owned_pid_async()
        if endpoint.reachable and model_ready:
            listener_owned = (
                owned_pid is not None
                and await self._managed_listener_owned(owned_pid)
            )
            if owned_pid is None or not listener_owned:
                return LlmStatus(
                    contract=CONTRACT,
                    runtime_id=self.spec.runtime_id,
                    state="blocked",
                    kind=None,
                    endpoint=endpoint_public,
                    completion_ready=False,
                    renderer_impact="none",
                    reasons=(
                        RuntimeReason(
                            code="llm_endpoint_not_owned",
                            message=(
                                "The expected model is served by a listener Kiyora "
                                "does not own."
                            ),
                            detected={
                                **endpoint_public,
                                "owned_pid": owned_pid,
                                "listener_owned": listener_owned,
                            },
                        ),
                    ),
                )
            if (
                existing is None
                or not existing["installed"]
                or existing.get("integrity") != "verified"
            ):
                return LlmStatus(
                    contract=CONTRACT,
                    runtime_id=self.spec.runtime_id,
                    state="blocked",
                    kind=None,
                    endpoint=endpoint_public,
                    completion_ready=False,
                    renderer_impact="none",
                    reasons=(
                        RuntimeReason(
                            code="llm_managed_runtime_unverified",
                            message=(
                                "The owned listener no longer has a matching verified "
                                "managed install."
                            ),
                            detected=existing,
                        ),
                    ),
                )
            return LlmStatus(
                contract=CONTRACT,
                runtime_id=self.spec.runtime_id,
                state="ready",
                kind="managed",
                endpoint=endpoint_public,
                completion_ready=True,
                renderer_impact="none",
                reasons=(),
            )
        if endpoint.reachable:
            return LlmStatus(
                contract=CONTRACT,
                runtime_id=self.spec.runtime_id,
                state="blocked",
                kind="managed" if owned_pid is not None else None,
                endpoint=endpoint_public,
                completion_ready=False,
                renderer_impact="none",
                reasons=(
                    RuntimeReason(
                        code=(
                            "llm_endpoint_incompatible"
                            if endpoint.error
                            else "llm_endpoint_model_mismatch"
                        ),
                        message=(
                            (
                                "The local LLM endpoint responded incompatibly: "
                                f"{endpoint.error}."
                            )
                            if endpoint.error
                            else f"The local LLM endpoint does not expose {expected}."
                        ),
                        detected=endpoint_public,
                        required=expected,
                    ),
                ),
            )
        if existing is not None and (
            not existing["installed"]
            or existing.get("integrity") != "verified"
        ):
            return LlmStatus(
                contract=CONTRACT,
                runtime_id=self.spec.runtime_id,
                state="blocked",
                kind=None,
                endpoint=endpoint_public,
                completion_ready=False,
                renderer_impact="none",
                reasons=(
                    RuntimeReason(
                        code="llm_managed_runtime_repair_required",
                        message="The managed LLM installation needs explicit repair.",
                        detected=existing,
                    ),
                ),
            )
        reason = RuntimeReason(
            code=(
                "llm_endpoint_unready"
                if owned_pid is not None
                else "llm_endpoint_unavailable"
            ),
            message=(
                "The owned llama-server process has not exposed the expected model."
                if owned_pid is not None
                else "The local LLM endpoint is not ready."
            ),
            detected=endpoint_public,
            required=expected,
        )
        return LlmStatus(
            contract=CONTRACT,
            runtime_id=self.spec.runtime_id,
            state="unavailable",
            kind="managed" if owned_pid is not None or existing else None,
            endpoint=endpoint_public,
            completion_ready=False,
            renderer_impact="none",
            reasons=(reason,),
        )

    @staticmethod
    def new_operation() -> LlmOperation:
        return LlmOperation(id=uuid.uuid4().hex)

    @staticmethod
    def _check_cancelled(operation: LlmOperation) -> None:
        if operation.cancel_requested:
            raise LlmRuntimeCancelled("Local LLM provisioning was cancelled.")

    @staticmethod
    def _safe_member(member: tarfile.TarInfo) -> bool:
        path = Path(member.name)
        return (
            not path.is_absolute()
            and ".." not in path.parts
            and (member.isdir() or member.isreg() or member.issym())
        )

    @staticmethod
    def _safe_link(
        root: str,
        name: tuple[str, ...],
        links: dict[tuple[str, ...], str],
    ) -> bool:
        target = links[name]
        if len(name) < 2 or name[0] != root or not target or target.startswith("/"):
            return False
        # The text must stay inside on its own (tarfile may normalize it) and
        # also after following any other links in the archive.
        lexical = posixpath.normpath(posixpath.join(*name[:-1], target))
        if lexical.casefold().split("/")[0] != root:
            return False
        current = list(name[:-1])
        pending = target.split("/")
        followed = 0
        while pending:
            part = pending.pop(0)
            if part in ("", "."):
                continue
            if part == "..":
                if len(current) == 1:
                    return False
                current.pop()
                continue
            current.append(part.casefold())
            nested = links.get(tuple(current))
            if nested is None:
                continue
            followed += 1
            if followed > 32 or nested.startswith("/"):
                return False
            current.pop()
            pending[:0] = nested.split("/")
        return True

    def _safe_archive(self, members: list[tarfile.TarInfo]) -> bool:
        if not members or not all(self._safe_member(item) for item in members):
            return False
        # Names are casefolded because the default macOS volume ignores case.
        names: set[tuple[str, ...]] = set()
        links: dict[tuple[str, ...], str] = {}
        for member in members:
            name = tuple(part.casefold() for part in Path(member.name).parts)
            if name in names:
                return False
            names.add(name)
            if member.issym():
                links[name] = member.linkname
        if any(
            name[:end] in links for name in names for end in range(1, len(name))
        ):
            return False
        root = self.spec.server.archive_root.casefold()
        return all(self._safe_link(root, name, links) for name in links)

    def _extract_server(self, archive_path: Path, destination: Path) -> None:
        try:
            with tarfile.open(archive_path, mode="r:gz") as archive:
                members = archive.getmembers()
                if not self._safe_archive(members):
                    raise LlmRuntimeProvisionError(
                        "The llama.cpp archive contains unsafe or unsupported members."
                    )
                for member in members:
                    archive.extract(member, destination, filter="data")
        except (tarfile.TarError, OSError) as exc:
            if isinstance(exc, LlmRuntimeProvisionError):
                raise
            raise LlmRuntimeProvisionError(
                "The pinned llama.cpp archive could not be extracted safely."
            ) from exc

        executable = destination / str(self.spec.server.executable)
        if executable.is_symlink() or not executable.is_file():
            raise LlmRuntimeProvisionError(
                "The pinned llama.cpp archive did not contain llama-server."
            )
        executable.chmod(
            executable.stat().st_mode | stat.S_IXUSR
        )

    async def provision(
        self,
        operation: LlmOperation | None = None,
    ) -> LlmOperation:
        async with await self._lifecycle_lock():
            return await self._provision_unlocked(operation)

    async def _provision_unlocked(
        self,
        operation: LlmOperation | None = None,
    ) -> LlmOperation:
        operation = operation or self.new_operation()
        self._check_cancelled(operation)
        if self.externally_configured:
            raise LlmRuntimeProvisionError(
                "Kiyora will not provision a managed LLM while an endpoint is "
                "explicitly configured."
            )
        existing = await self._verify_installed()
        if existing[0]:
            operation.status = "ready"
            operation.log("Pinned managed LLM runtime is already verified.")
            return operation

        plan = await self.plan()
        if plan.state != "provisionable":
            reason = (
                plan.reasons[0].message
                if plan.reasons
                else "The managed LLM is not currently provisionable."
            )
            raise LlmRuntimeProvisionError(reason)

        destination_key = str(self.managed_root.resolve(strict=False))
        if destination_key in self._active_destinations:
            raise LlmRuntimeProvisionError(
                "Another operation owns this managed LLM destination."
            )
        self._active_destinations.add(destination_key)
        operation.status = "running"
        staging: Path | None = None
        try:
            self.managed_root.parent.mkdir(parents=True, exist_ok=True)
            staging = Path(
                tempfile.mkdtemp(
                    prefix=".llm-staging-",
                    dir=self.managed_root.parent,
                )
            )
            server_download = staging / self.spec.server.filename
            model_download = staging / "models" / self.spec.model.filename
            model_download.parent.mkdir(parents=True)

            operation.log("Downloading pinned llama.cpp release.")
            await self.transfer.fetch(self.spec.server, server_download, operation)
            self._check_cancelled(operation)
            server_size = server_download.stat().st_size
            if server_size != self.spec.server.size_bytes:
                raise LlmRuntimeProvisionError(
                    "Pinned llama.cpp artifact failed its byte-size check."
                )
            server_digest = await asyncio.to_thread(
                self._sha256,
                server_download,
            )
            if server_digest != self.spec.server.sha256:
                raise LlmRuntimeProvisionError(
                    "Pinned llama.cpp artifact failed its SHA-256 check."
                )

            operation.log("Downloading pinned Qwen GGUF.")
            await self.transfer.fetch(self.spec.model, model_download, operation)
            self._check_cancelled(operation)
            model_size = model_download.stat().st_size
            if model_size != self.spec.model.size_bytes:
                raise LlmRuntimeProvisionError(
                    "Pinned Qwen model failed its byte-size check."
                )
            model_digest = await asyncio.to_thread(
                self._sha256,
                model_download,
            )
            if model_digest != self.spec.model.sha256:
                raise LlmRuntimeProvisionError(
                    "Pinned Qwen model failed its SHA-256 check."
                )

            operation.log("Extracting verified llama.cpp server.")
            self._extract_server(server_download, staging)
            server_download.unlink()
            executable = staging / str(self.spec.server.executable)
            executable_digest = await asyncio.to_thread(self._sha256, executable)
            manifest = {
                "schema": MANIFEST_SCHEMA,
                "spec": self.spec.as_dict(),
                "files": {
                    "server_archive_sha256": self.spec.server.sha256,
                    "server_executable_sha256": executable_digest,
                    "model_sha256": self.spec.model.sha256,
                },
            }
            (staging / MANIFEST_NAME).write_text(
                json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            self._check_cancelled(operation)
            if self.managed_root.exists():
                raise LlmRuntimeProvisionError(
                    "The managed LLM destination changed during provisioning."
                )
            os.replace(staging, self.managed_root)
            staging = None
            operation.status = "ready"
            operation.log("Pinned managed LLM runtime is ready to start.")
            return operation
        except LlmRuntimeCancelled:
            operation.status = "cancelled"
            raise
        except asyncio.CancelledError as exc:
            operation.status = "cancelled"
            raise LlmRuntimeCancelled("Local LLM provisioning was cancelled.") from exc
        except LlmRuntimeProvisionError:
            operation.status = "failed"
            raise
        except (OSError, AttributeError) as exc:
            operation.status = "failed"
            raise LlmRuntimeProvisionError(
                f"Local LLM provisioning failed: {exc}"
            ) from exc
        finally:
            self._active_destinations.discard(destination_key)
            if staging is not None:
                shutil.rmtree(staging, ignore_errors=True)

    @staticmethod
    def _alive(pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True

    @staticmethod
    def _process_zombie(pid: int) -> bool:
        try:
            fields = Path(f"/proc/{pid}/stat").read_text().split()
            return len(fields) > 2 and fields[2] == "Z"
        except OSError:
            pass
        try:
            result = subprocess.run(
                ["ps", "-p", str(pid), "-o", "stat="],
                capture_output=True,
                text=True,
                check=False,
                timeout=2,
            )
            value = result.stdout.strip()
            return result.returncode == 0 and value.startswith("Z")
        except (OSError, subprocess.SubprocessError):
            return False

    def _destination_key(self) -> str:
        return str(self.managed_root.resolve(strict=False))

    async def _lifecycle_lock(self):
        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def locked():
            destination = self._destination_key()
            self.managed_root.parent.mkdir(parents=True, exist_ok=True)
            lock_path = self.managed_root.parent / (
                f".{self.managed_root.name}.lifecycle.lock"
            )
            if fcntl is None:
                key = (id(asyncio.get_running_loop()), destination)
                lock = self._fallback_locks.setdefault(key, asyncio.Lock())
                async with lock:
                    yield
                return
            handle = lock_path.open("a+b")
            try:
                while True:
                    try:
                        fcntl.flock(
                            handle.fileno(),
                            fcntl.LOCK_EX | fcntl.LOCK_NB,
                        )
                        break
                    except BlockingIOError:
                        await asyncio.sleep(0.05)
                yield
            finally:
                with contextlib.suppress(OSError):
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                handle.close()

        return locked()

    def _remember_spawn(
        self,
        pid: int,
        process: Any,
        *,
        phase: Literal["unregistered", "registered", "cleanup_pending"] = (
            "unregistered"
        ),
        identity: dict[str, Any] | None = None,
        published: bool = False,
    ) -> None:
        self._spawn_handles[(self._destination_key(), pid)] = RetainedSpawn(
            process=process,
            state_dir=str(self.state_dir.resolve()),
            phase=phase,
            identity=identity,
            published=published,
        )

    def _retained_spawn(self, pid: int) -> Any | None:
        retained = self._spawn_handles.get((self._destination_key(), pid))
        return retained.process if retained is not None else None

    def _update_spawn(
        self,
        pid: int,
        *,
        phase: Literal["unregistered", "registered", "cleanup_pending"],
        identity: dict[str, Any] | None = None,
        published: bool | None = None,
    ) -> None:
        retained = self._spawn_handles[(self._destination_key(), pid)]
        self._spawn_handles[(self._destination_key(), pid)] = replace(
            retained,
            phase=phase,
            identity=identity if identity is not None else retained.identity,
            published=retained.published if published is None else published,
        )

    def _forget_spawn(self, pid: int) -> None:
        self._spawn_handles.pop((self._destination_key(), pid), None)

    def _destination_spawns(self) -> list[tuple[int, RetainedSpawn]]:
        destination = self._destination_key()
        return [
            (pid, retained)
            for (root, pid), retained in self._spawn_handles.items()
            if root == destination
        ]

    async def _reconcile_retained_spawn(self) -> int | None:
        persisted_pid = self._read_pid()
        persisted_identity = self._read_identity()
        state_scope = str(self.state_dir.resolve())
        foreign = [
            (pid, retained)
            for pid, retained in self._destination_spawns()
            if retained.state_dir != state_scope
        ]
        if foreign:
            raise LlmRuntimeOwnershipError(
                "The managed LLM destination is reserved by another state scope."
            )
        candidates = [
            (pid, retained)
            for pid, retained in self._destination_spawns()
            if (
                retained.phase in {"unregistered", "cleanup_pending"}
                or retained.process.poll() is not None
                or not (
                    pid == persisted_pid
                    and isinstance(persisted_identity, dict)
                    and persisted_identity.get("pid") == pid
                )
            )
        ]
        if not candidates:
            return None
        if len(candidates) > 1:
            raise LlmRuntimeOwnershipError(
                "Multiple exact LLM transitions require manual recovery."
            )
        pid, retained = candidates[0]
        await self._settle_start_cleanup(
            process=retained.process,
            pid=pid,
            published=retained.published,
            identity=retained.identity,
            propagate_cancellation=True,
        )
        return pid

    @staticmethod
    async def _await_uninterruptibly(awaitable: Any) -> Any:
        task = asyncio.ensure_future(awaitable)
        cancelled = False
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                cancelled = True
        result = task.result()
        if cancelled:
            raise asyncio.CancelledError
        return result

    async def _terminate_pid(self, pid: int) -> None:
        await self._await_uninterruptibly(self._terminate_pid_once(pid))

    async def _terminate_pid_once(self, pid: int) -> None:
        identity = self._read_identity()
        if await self._owned_pid_async() != pid or identity is None:
            raise LlmRuntimeOwnershipError(
                f"Kiyora refuses to terminate unverifiable LLM PID {pid}."
            )
        retained = self._retained_spawn(pid)
        if retained is not None:
            self._update_spawn(pid, phase="cleanup_pending")
            try:
                await self._terminate_spawn_handle_once(retained)
            except Exception:
                raise
            else:
                return
        try:
            if os.getpgid(pid) == pid:
                os.killpg(pid, signal.SIGTERM)
            else:
                os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        deadline = (
            asyncio.get_running_loop().time()
            + self.termination_grace_timeout
        )
        while await asyncio.to_thread(self._alive, pid):
            if await asyncio.to_thread(self._process_zombie, pid):
                return
            if asyncio.get_running_loop().time() >= deadline:
                break
            await asyncio.sleep(0.05)
        if await asyncio.to_thread(self._alive, pid):
            if await asyncio.to_thread(self._process_zombie, pid):
                return
            if await self._owned_pid_async() != pid:
                raise LlmRuntimeOwnershipError(
                    "The LLM process identity changed before forced termination."
                )
            try:
                if os.getpgid(pid) == pid:
                    os.killpg(pid, signal.SIGKILL)
                else:
                    os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                return
            deadline = (
                asyncio.get_running_loop().time()
                + self.termination_kill_timeout
            )
            while await asyncio.to_thread(self._alive, pid):
                if await asyncio.to_thread(self._process_zombie, pid):
                    return
                if asyncio.get_running_loop().time() >= deadline:
                    raise LlmRuntimeStartupError(
                        "The owned LLM process did not stop after SIGKILL."
                    )
                await asyncio.sleep(0.05)

    async def _terminate_spawn_handle(self, process: Any) -> None:
        await self._await_uninterruptibly(
            self._terminate_spawn_handle_once(process)
        )

    async def _terminate_spawn_handle_once(self, process: Any) -> None:
        try:
            if process.poll() is not None:
                await asyncio.to_thread(process.wait, timeout=2)
                return
            process.terminate()
            try:
                await asyncio.to_thread(process.wait, timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                await asyncio.to_thread(process.wait, timeout=2)
        except (OSError, subprocess.SubprocessError) as exc:
            raise LlmRuntimeStartupError(
                "The retained llama-server child could not be stopped cleanly."
            ) from exc

    @staticmethod
    def _unlink_exact(path: Path, expected: str) -> None:
        try:
            current = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return
        if current != expected:
            raise LlmRuntimeOwnershipError(
                f"Refusing to remove changed LLM ownership file: {path.name}"
            )
        path.unlink()

    def _write_process_state(self, pid: int, identity: dict[str, Any]) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        if self.pid_path.exists() or self.identity_path.exists():
            raise LlmRuntimeOwnershipError(
                "Refusing to replace an existing LLM ownership record."
            )
        pid_text = f"{pid}\n"
        identity_text = json.dumps(identity, sort_keys=True) + "\n"
        pid_published = False
        identity_published = False
        try:
            self.pid_path.write_text(pid_text, encoding="utf-8")
            pid_published = True
            self.identity_path.write_text(identity_text, encoding="utf-8")
            identity_published = True
        except Exception as exc:
            rollback_error: Exception | None = None
            if identity_published:
                try:
                    self._unlink_exact(self.identity_path, identity_text)
                except Exception as rollback_exc:
                    rollback_error = rollback_exc
            elif self.identity_path.exists():
                try:
                    self.identity_path.unlink()
                except OSError as rollback_exc:
                    rollback_error = rollback_exc
            if pid_published and rollback_error is None:
                try:
                    self._unlink_exact(self.pid_path, pid_text)
                except Exception as rollback_exc:
                    rollback_error = rollback_exc
            if rollback_error is not None:
                raise LlmRuntimeOwnershipError(
                    "LLM ownership publication failed and could not be rolled back."
                ) from rollback_error
            raise LlmRuntimeOwnershipError(
                "LLM ownership publication failed before registration committed."
            ) from exc

    def _clear_process_state(
        self,
        *,
        pid: int | None = None,
        identity: dict[str, Any] | None = None,
        allow_partial: bool = False,
    ) -> bool:
        current_pid = self._read_pid()
        current_identity = self._read_identity()
        if (
            pid is not None
            and current_pid != pid
            and not (
                allow_partial
                and current_pid is None
                and not self.pid_path.exists()
            )
        ):
            return False
        if (
            identity is not None
            and current_identity != identity
            and not (
                allow_partial
                and current_identity is None
                and not self.identity_path.exists()
            )
        ):
            return False
        try:
            self.pid_path.unlink(missing_ok=True)
            self.identity_path.unlink(missing_ok=True)
        except OSError as exc:
            raise LlmRuntimeOwnershipError(
                "The matching LLM ownership record could not be cleared."
            ) from exc
        return True

    async def _settle_start_cleanup(
        self,
        *,
        process: Any,
        pid: int,
        published: bool,
        identity: dict[str, Any] | None,
        propagate_cancellation: bool,
    ) -> None:
        cleanup_cancelled = False
        retained = self._spawn_handles.get((self._destination_key(), pid))
        if retained is not None:
            self._spawn_handles[(self._destination_key(), pid)] = replace(
                retained,
                phase="cleanup_pending",
                identity=retained.identity or identity,
                published=retained.published or published,
            )
        try:
            await self._terminate_spawn_handle(process)
        except asyncio.CancelledError:
            cleanup_cancelled = True
        except Exception:
            raise
        if published and not self._clear_process_state(
            pid=pid,
            identity=identity,
            allow_partial=True,
        ):
            raise LlmRuntimeOwnershipError(
                "The managed LLM process record changed during startup cleanup."
            )
        if not published:
            persisted_pid = self._read_pid()
            persisted_identity = self._read_identity()
            if persisted_pid is not None or persisted_identity is not None:
                raise LlmRuntimeOwnershipError(
                    "Refusing to clear LLM ownership not published by this child."
                )
        self._forget_spawn(pid)
        if cleanup_cancelled and propagate_cancellation:
            raise asyncio.CancelledError

    @staticmethod
    def _safe_launch_environment() -> dict[str, str]:
        return {
            key: value
            for key, value in os.environ.items()
            if not any(
                marker in key.upper()
                for marker in ("TOKEN", "CREDENTIAL", "API_KEY", "SECRET")
            )
        }

    async def start(self) -> LlmStatus:
        if self.externally_configured:
            status = await self.status()
            if status.state != "ready":
                raise LlmRuntimeOwnershipError(
                    "The explicitly configured LLM endpoint is unavailable; "
                    "Kiyora will not replace it."
                )
            return status
        async with await self._lifecycle_lock():
            return await self._start_unlocked()

    async def _start_unlocked(self) -> LlmStatus:
        await self._reconcile_retained_spawn()
        current = await self.status()
        if current.state == "ready":
            return current
        if current.state == "blocked":
            reason = current.reasons[0].message if current.reasons else "LLM is blocked."
            if any(
                item.code
                in {
                    "llm_managed_runtime_repair_required",
                    "llm_managed_runtime_unverified",
                }
                for item in current.reasons
            ):
                details = current.reasons[0].detected if current.reasons else None
                integrity_detail = (
                    details.get("integrity_detail")
                    if isinstance(details, dict)
                    else None
                )
                raise LlmRuntimeProvisionError(
                    f"{reason}"
                    + (f" {integrity_detail}" if integrity_detail else "")
                    + " Explicit repair is required; start never downloads."
                )
            raise LlmRuntimeOwnershipError(reason)
        existing_pid = self._read_pid()
        if existing_pid is not None:
            raise LlmRuntimeOwnershipError(
                "A stale managed LLM process record must be resolved before start."
            )
        verified, detail = await self._verify_installed()
        if not verified:
            raise LlmRuntimeProvisionError(
                f"{detail} A verified managed install is required; "
                "start never downloads."
            )
        launch = self._managed_launch()
        assert launch.command is not None
        self.state_dir.mkdir(parents=True, exist_ok=True)
        process: Any | None = None
        spawned_pid: int | None = None
        registered = False
        try:
            with self.log_path.open("ab") as log_file:
                process = self._process_factory(
                    list(launch.command),
                    cwd=launch.working_dir,
                    env=self._safe_launch_environment(),
                    stdin=subprocess.DEVNULL,
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            spawned_pid = int(process.pid)
            self._remember_spawn(spawned_pid, process)
            spawn_identity: dict[str, Any] | None = None
            identity_task = asyncio.create_task(
                asyncio.to_thread(
                    self.identity_probe,
                    spawned_pid,
                )
            )
            try:
                identity = await asyncio.shield(identity_task)
            except asyncio.CancelledError:
                identity_task.cancel()
                raise
            if identity is None:
                raise LlmRuntimeOwnershipError(
                    "The spawned llama-server process identity could not be verified."
                )
            self._write_process_state(spawned_pid, identity)
            spawn_identity = identity
            registered = True
            self._update_spawn(
                spawned_pid,
                phase="registered",
                identity=identity,
                published=True,
            )

            deadline = asyncio.get_running_loop().time() + self.startup_timeout
            while asyncio.get_running_loop().time() < deadline:
                observed = await self._observe_endpoint()
                if (
                    observed.reachable
                    and launch.expected_model_id in observed.model_ids
                ):
                    ready = await self.status()
                    if ready.state == "ready":
                        return ready
                    reason = (
                        ready.reasons[0].message
                        if ready.reasons
                        else "llama-server readiness could not be verified."
                    )
                    raise LlmRuntimeStartupError(reason)
                if process.poll() is not None:
                    raise LlmRuntimeStartupError(
                        f"llama-server exited before readiness with status "
                        f"{process.returncode}."
                    )
                await asyncio.sleep(self.poll_interval)
            raise LlmRuntimeStartupError(
                "llama-server did not expose the expected model before the "
                f"{self.startup_timeout:g}s startup bound."
            )
        except asyncio.CancelledError:
            if process is not None and spawned_pid is not None:
                await self._settle_start_cleanup(
                    process=process,
                    pid=spawned_pid,
                    published=registered,
                    identity=spawn_identity,
                    propagate_cancellation=True,
                )
            raise
        except Exception:
            if process is not None and spawned_pid is not None:
                await self._settle_start_cleanup(
                    process=process,
                    pid=spawned_pid,
                    published=registered,
                    identity=spawn_identity,
                    propagate_cancellation=False,
                )
            raise

    async def stop(self) -> dict[str, Any]:
        if self.externally_configured:
            raise LlmRuntimeOwnershipError(
                "Kiyora refuses to stop an explicitly configured external LLM."
            )
        async with await self._lifecycle_lock():
            recovered_pid = await self._reconcile_retained_spawn()
            pid = await self._owned_pid_async()
            identity = self._read_identity()
            if pid is None or identity is None:
                if self.pid_path.exists() or self.identity_path.exists():
                    raise LlmRuntimeOwnershipError(
                        "The managed LLM process identity is stale or unverifiable."
                    )
                return {"managed_stopped": recovered_pid is not None, "pid": recovered_pid}
            try:
                await self._terminate_pid(pid)
            except asyncio.CancelledError:
                cleared = self._clear_process_state(pid=pid, identity=identity)
                if not cleared:
                    raise LlmRuntimeOwnershipError(
                        "The managed LLM process record changed during stop."
                    ) from None
                self._forget_spawn(pid)
                raise
            cleared = self._clear_process_state(pid=pid, identity=identity)
            if not cleared:
                raise LlmRuntimeOwnershipError(
                    "The managed LLM process record changed during stop."
                )
            self._forget_spawn(pid)
            return {"managed_stopped": True, "pid": pid}
