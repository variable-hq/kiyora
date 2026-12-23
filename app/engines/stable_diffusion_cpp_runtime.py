"""Pinned stable-diffusion.cpp runtime specification, install and preflight.

Only the pinned upstream release assets are managed. Adopted binaries and
install directories are inspected read-only and never edited.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import uuid
import zipfile
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from .. import config
from ..logging_setup import event

CONTRACT = "kiyora-sdcpp-runtime-v1"
API_CONTRACT = "sdcpp-v1"
PINNED_RELEASE = "master-1288-addada6"
PINNED_REPOSITORY = "leejet/stable-diffusion.cpp"
PINNED_LICENSE = "MIT"
SUPPORTED_BACKENDS = ("metal", "vulkan", "cpu", "cuda")
SUPPORTED_MODEL_CATEGORIES = (
    "checkpoints",
    "diffusion_models",
    "text_encoders",
    "vae",
    "loras",
    "controlnet",
    "clip_vision",
    "embeddings",
    "vae_approx",
    "tokenizers",
    "upscalers",
)
_RELEASE_BASE = (
    "https://github.com/leejet/stable-diffusion.cpp/releases/download/"
    f"{PINNED_RELEASE}"
)
_SLOW_PREFIXES = ("/mnt/c", "/mnt/d", "/mnt/e")


@dataclass(frozen=True)
class PinnedAsset:
    id: str
    platform: str
    arch: str
    backend: str
    filename: str
    url: str
    sha256: str
    size_bytes: int
    binary_name: str = "sd-server"
    min_os_version: str | None = None

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "platform": self.platform,
            "arch": self.arch,
            "backend": self.backend,
            "filename": self.filename,
            "url": self.url,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "binary_name": self.binary_name,
            "min_os_version": self.min_os_version,
        }


PINNED_ASSETS: tuple[PinnedAsset, ...] = (
    PinnedAsset(
        id="linux-x86_64-cpu",
        platform="linux",
        arch="x86_64",
        backend="cpu",
        filename="sd-master-addada6-bin-Linux-Ubuntu-24.04-x86_64.zip",
        url=(
            f"{_RELEASE_BASE}/"
            "sd-master-addada6-bin-Linux-Ubuntu-24.04-x86_64.zip"
        ),
        sha256="919569945b991605dd33465ed0fad4223017cf2f2eed53d2ee2895b97a9981cd",
        size_bytes=35515699,
    ),
    PinnedAsset(
        id="linux-x86_64-vulkan",
        platform="linux",
        arch="x86_64",
        backend="vulkan",
        filename="sd-master-addada6-bin-Linux-Ubuntu-24.04-x86_64-vulkan.zip",
        url=(
            f"{_RELEASE_BASE}/"
            "sd-master-addada6-bin-Linux-Ubuntu-24.04-x86_64-vulkan.zip"
        ),
        sha256="c2eec01e4a797e1c1d07d6cf14f020d012c68f7ecfa1211835f2eb4050bae503",
        size_bytes=48734206,
    ),
    PinnedAsset(
        id="macos-arm64-metal",
        platform="macos",
        arch="arm64",
        backend="metal",
        filename="sd-master-addada6-bin-Darwin-macOS-26.7.3-arm64.zip",
        url=(
            f"{_RELEASE_BASE}/"
            "sd-master-addada6-bin-Darwin-macOS-26.7.3-arm64.zip"
        ),
        sha256="5c29133fd825abe38eb6056925bf39303934089e600e82925a3e6732915a03cf",
        size_bytes=48825507,
        min_os_version="26.0",
    ),
)


@dataclass(frozen=True)
class AdoptedRuntime:
    path: Path
    root: Path
    binary: Path
    kind: str
    backend: str | None = None
    version: str | None = None
    sha256: str | None = None

    def public(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "root": str(self.root),
            "binary": str(self.binary),
            "kind": self.kind,
            "backend": self.backend,
            "version": self.version,
            "sha256": self.sha256,
            "ownership": "adopted",
        }


class RuntimeError_(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def runtime_root() -> Path:
    return config.DATA_DIR / "stable-diffusion-cpp"


def releases_dir() -> Path:
    return runtime_root() / "releases"


def current_marker_path() -> Path:
    return runtime_root() / "current.json"


def is_slow_path(value: str | Path) -> bool:
    text = str(value).replace("\\", "/").lower()
    return any(text == prefix or text.startswith(prefix + "/") for prefix in _SLOW_PREFIXES)


def asset_with_id(asset_id: str) -> PinnedAsset | None:
    return next((asset for asset in PINNED_ASSETS if asset.id == asset_id), None)


def asset_for_host(
    hardware_facts: Mapping[str, Any] | None,
    *,
    allow_wsl_vulkan: bool = False,
) -> tuple[PinnedAsset | None, dict[str, Any]]:
    facts = dict(hardware_facts or {})
    os_name = facts.get("os")
    arch = facts.get("arch")
    os_version = facts.get("os_version")
    runtime = facts.get("runtime") or {}
    if os_name == "macos" and arch == "arm64":
        asset = next(a for a in PINNED_ASSETS if a.id == "macos-arm64-metal")
        parsed = _version_tuple(os_version)
        if parsed is None:
            return asset, {
                "ok": False,
                "reason": "os_version_unknown",
                "message": (
                    "macOS version is unknown; the pinned stable-diffusion.cpp "
                    f"asset requires macOS {asset.min_os_version} or newer."
                ),
            }
        if parsed < _version_tuple(asset.min_os_version):
            return asset, {
                "ok": False,
                "reason": "unsupported_os_version",
                "message": (
                    "The pinned stable-diffusion.cpp asset requires macOS "
                    f"{asset.min_os_version} or newer."
                ),
            }
        return asset, {"ok": True, "backend": "metal"}
    if os_name == "linux" and arch == "x86_64":
        vulkan = (runtime.get("vulkan") or {}).get("state")
        if (
            vulkan == "compatible"
            and not (facts.get("wsl") and not allow_wsl_vulkan)
        ):
            asset = next(a for a in PINNED_ASSETS if a.id == "linux-x86_64-vulkan")
            return asset, {"ok": True, "backend": "vulkan"}
        asset = next(a for a in PINNED_ASSETS if a.id == "linux-x86_64-cpu")
        reason = (
            "software_vulkan_or_wsl_uses_cpu"
            if facts.get("wsl") or vulkan == "cpu_only"
            else "no_hardware_vulkan"
        )
        message = (
            "A WSL2 or software-Vulkan host uses the pinned CPU asset; use an "
            "adopted CUDA build for GPU acceleration."
            if facts.get("wsl")
            else "Only a CPU asset is selected; hardware Vulkan was not verified."
        )
        return asset, {"ok": True, "backend": "cpu", "reason": reason, "message": message}
    return None, {
        "ok": False,
        "reason": "unsupported_platform",
        "message": (
            "Kiyora manages stable-diffusion.cpp on Linux x86_64 and macOS arm64. "
            "Point to an existing install to adopt it."
        ),
    }


def _version_tuple(value: Any) -> tuple[int, ...] | None:
    import re

    if not isinstance(value, str) or not re.fullmatch(r"\d+(?:\.\d+){1,3}", value):
        return None
    return tuple(int(part) for part in value.split("."))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_archive(archive_path: str | Path, asset: PinnedAsset) -> Path:
    path = Path(archive_path).expanduser().resolve()
    if not path.is_file():
        raise RuntimeError_("ARCHIVE_MISSING", "The runtime archive is missing.")
    if path.stat().st_size != asset.size_bytes:
        raise RuntimeError_(
            "ARCHIVE_SIZE_MISMATCH",
            "The runtime archive size does not match the pinned asset.",
        )
    if sha256_file(path) != asset.sha256:
        raise RuntimeError_(
            "ARCHIVE_CHECKSUM_MISMATCH",
            "The runtime archive checksum does not match the pinned asset.",
        )
    return path


def _archive_binary_name(asset: PinnedAsset) -> str:
    return asset.binary_name + (".exe" if asset.platform == "windows" else "")


def _safe_archive_member(name: str) -> Path:
    candidate = Path(name)
    if (
        candidate.is_absolute()
        or ".." in candidate.parts
        or "\\" in name
        or any(part in {"", ".", ".."} for part in name.split("/"))
    ):
        raise RuntimeError_(
            "ARCHIVE_UNSAFE_PATH",
            "The runtime archive contains an unsafe path.",
        )
    return candidate


def extract_archive(archive_path: str | Path, destination: str | Path) -> Path:
    archive = Path(archive_path)
    target = Path(destination)
    target.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(archive) as bundle:
            infos = bundle.infolist()
            if len(infos) > 10_000:
                raise RuntimeError_(
                    "ARCHIVE_TOO_MANY_FILES",
                    "The runtime archive contains too many entries.",
                )
            total = 0
            for info in infos:
                relative = _safe_archive_member(info.filename)
                mode = (info.external_attr >> 16) & 0xFFFF
                if stat.S_ISLNK(mode):
                    raise RuntimeError_(
                        "ARCHIVE_SYMLINK_REJECTED",
                        "The runtime archive contains a symlink.",
                    )
                if info.is_dir():
                    (target / relative).mkdir(parents=True, exist_ok=True)
                    continue
                total += info.file_size
                if total > 512 * 1024 * 1024:
                    raise RuntimeError_(
                        "ARCHIVE_TOO_LARGE",
                        "The runtime archive expands beyond the safe limit.",
                    )
                destination_file = target / relative
                destination_file.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(info) as source, destination_file.open("wb") as output:
                    shutil.copyfileobj(source, output)
                if mode & 0o111:
                    destination_file.chmod(destination_file.stat().st_mode | stat.S_IXUSR)
            if infos:
                top = _safe_archive_member(infos[0].filename.split("/", 1)[0])
                extract_root = target / top if len(infos) > 1 and (
                    all(
                        info.filename == top.as_posix()
                        or info.filename.startswith(top.as_posix() + "/")
                        for info in infos
                    )
                ) else target
            else:
                extract_root = target
    except RuntimeError_:
        raise
    except (OSError, zipfile.BadZipFile) as exc:
        raise RuntimeError_(
            "ARCHIVE_UNREADABLE",
            "The runtime archive could not be read.",
        ) from exc
    return extract_root


def find_binary(root: str | Path, binary_name: str = "sd-server") -> Path | None:
    base = Path(root)
    names = (binary_name, f"{binary_name}.exe") if "." not in binary_name else (binary_name,)
    candidates: list[Path] = []
    for name in names:
        candidates.extend(
            (
                base / name,
                base / "bin" / name,
                base / "build" / "bin" / name,
                base / "build" / "bin" / "Release" / name,
                base / "Release" / name,
                base / "build" / "Release" / name,
            )
        )
    seen: set[Path] = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        if resolved.is_file():
            return resolved
    return None


def resolve_adopted_path(
    raw_path: str | Path,
    *,
    slow_mount_confirmed: bool = False,
) -> AdoptedRuntime:
    """Resolve and validate an existing binary or install directory read-only."""
    raw = str(raw_path or "").strip()
    if not raw:
        raise RuntimeError_("PATH_REQUIRED", "Point to an sd-server binary or install directory.")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = (Path.cwd() / path).absolute()
    if is_slow_path(path) and not slow_mount_confirmed:
        raise RuntimeError_(
            "SLOW_MOUNT_CONFIRM_REQUIRED",
            "This path is on a slow Windows mount; confirm before probing it.",
        )
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise RuntimeError_("PATH_MISSING", "The selected path does not exist.") from exc
    if resolved.is_dir():
        binary = find_binary(resolved)
        if binary is None:
            raise RuntimeError_(
                "BINARY_NOT_FOUND",
                "No sd-server binary was found in the selected directory.",
            )
        root = resolved
    elif resolved.is_file():
        if resolved.name not in {"sd-server", "sd-server.exe"}:
            raise RuntimeError_(
                "UNSUPPORTED_FRONTEND",
                "Only an sd-server binary or its install directory can be adopted.",
            )
        binary = resolved
        root = resolved.parent
    else:
        raise RuntimeError_("PATH_INVALID", "The selected path must be a file or directory.")
    if os.name != "nt" and not os.access(binary, os.X_OK):
        raise RuntimeError_(
            "BINARY_NOT_EXECUTABLE",
            "The selected sd-server file is not executable.",
        )
    parent = binary.parent
    if parent.name in {"bin", "Release"} and parent.parent:
        candidate_root = parent.parent
        if (candidate_root / "models").is_dir() or (candidate_root / "share").is_dir():
            root = candidate_root
    return AdoptedRuntime(path=resolved, root=root, binary=binary, kind="adopted")


def ensure_api_key(path: str | Path | None = None) -> Path:
    """Create or reuse a private API key file for an owned sd-server."""
    target = Path(path) if path is not None else config.SDCPP_API_KEY_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file():
        try:
            if target.read_text(encoding="utf-8").strip():
                with _private_file_mode(target):
                    return target
        except OSError:
            pass
    key = uuid.uuid4().hex + uuid.uuid4().hex
    temporary = target.with_suffix(target.suffix + ".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(key + "\n")
        temporary.replace(target)
        os.chmod(target, 0o600)
    finally:
        with suppress(OSError):
            temporary.unlink()
    return target


class _private_file_mode:
    def __init__(self, path: Path) -> None:
        self.path = path

    def __enter__(self):
        with suppress(OSError):
            os.chmod(self.path, 0o600)
        return self.path

    def __exit__(self, *args):
        return False


def api_key_value(path: str | Path | None = None) -> str | None:
    target = Path(path) if path is not None else config.SDCPP_API_KEY_FILE
    try:
        value = target.read_text(encoding="utf-8").strip().splitlines()[0].strip()
    except (OSError, IndexError):
        return None
    return value or None


def download_asset(
    asset: PinnedAsset,
    *,
    destination: str | Path | None = None,
    timeout: float = 60.0,
    transport: httpx.BaseTransport | None = None,
) -> Path:
    """Download one pinned runtime asset to a private staging file and verify it.

    The transfer is bounded by the pinned asset size; redirects to HTTPS are
    followed, but the file is never extracted or executed here.
    """
    base = runtime_root()
    downloads = base / "downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    target = (
        Path(destination)
        if destination is not None
        else downloads / asset.filename
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.part")
    written = 0
    try:
        with httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            transport=transport,
        ) as client, client.stream("GET", asset.url) as response:
            if not response.is_success:
                raise RuntimeError_(
                    "ASSET_UNAVAILABLE",
                    f"The pinned runtime asset is unavailable (HTTP {response.status_code}).",
                )
            with temporary.open("wb") as handle:
                for chunk in response.iter_bytes(64 * 1024):
                    if not chunk:
                        continue
                    written += len(chunk)
                    if written > asset.size_bytes:
                        raise RuntimeError_(
                            "ARCHIVE_SIZE_MISMATCH",
                            "The runtime archive is larger than the pinned asset.",
                        )
                    handle.write(chunk)
        if written != asset.size_bytes:
            raise RuntimeError_(
                "ARCHIVE_SIZE_MISMATCH",
                "The runtime archive size does not match the pinned asset.",
            )
        temporary.replace(target)
    except RuntimeError_:
        with suppress(OSError):
            temporary.unlink()
        raise
    except httpx.HTTPError as exc:
        with suppress(OSError):
            temporary.unlink()
        raise RuntimeError_(
            "ASSET_UNAVAILABLE",
            "The pinned runtime asset could not be downloaded.",
        ) from exc
    except OSError as exc:
        with suppress(OSError):
            temporary.unlink()
        raise RuntimeError_(
            "ASSET_WRITE_FAILED",
            "The runtime archive could not be written safely.",
        ) from exc
    verify_archive(target, asset)
    return target


def install_managed(
    asset: PinnedAsset,
    *,
    root: str | Path | None = None,
    timeout: float = 60.0,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    archive = download_asset(
        asset,
        timeout=timeout,
        transport=transport,
    )
    return install_from_archive(archive, asset, root=root)


def install_from_archive(
    archive_path: str | Path,
    asset: PinnedAsset,
    *,
    root: str | Path | None = None,
) -> dict[str, Any]:
    """Verify, safely extract and atomically install a pinned runtime asset."""
    verified = verify_archive(archive_path, asset)
    base = Path(root) if root is not None else runtime_root()
    releases = base / "releases"
    releases.mkdir(parents=True, exist_ok=True)
    staging = base / f".staging-{asset.id}-{uuid.uuid4().hex}"
    target = releases / asset.id
    try:
        extract_root = extract_archive(verified, staging)
        binary = find_binary(extract_root, _archive_binary_name(asset).removesuffix(".exe"))
        if binary is None:
            raise RuntimeError_(
                "BINARY_NOT_FOUND",
                "The runtime archive did not contain sd-server.",
            )
        with suppress(OSError):
            binary.chmod(
                binary.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
            )
        binary_rel = binary.relative_to(staging).as_posix()
        marker = {
            "contract": CONTRACT,
            "release": PINNED_RELEASE,
            "asset_id": asset.id,
            "backend": asset.backend,
            "platform": asset.platform,
            "arch": asset.arch,
            "archive_sha256": asset.sha256,
            "binary_relative": binary_rel,
            "binary_sha256": sha256_file(binary),
            "installed_at": _now(),
        }
        (staging / ".kiyora-runtime.json").write_text(
            json.dumps(marker, indent=2) + "\n",
            encoding="utf-8",
        )
        if target.exists():
            old = base / f".old-{asset.id}-{uuid.uuid4().hex}"
            os.replace(target, old)
            try:
                os.replace(staging, target)
            except Exception:
                if not target.exists():
                    os.replace(old, target)
                raise
            shutil.rmtree(old, ignore_errors=True)
        else:
            os.replace(staging, target)
        marker["binary_relative"] = str(
            Path(binary_rel)
        )
        current = {
            "contract": CONTRACT,
            "asset_id": asset.id,
            "path": str(target),
            "marker": str(target / ".kiyora-runtime.json"),
        }
        temp_current = base / f".current-{uuid.uuid4().hex}.json"
        temp_current.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
        os.replace(temp_current, current_marker_path_for(base))
        event("sdcpp_runtime_installed", asset=asset.id, release=PINNED_RELEASE)
        return {
            **current,
            "marker_data": marker,
            "binary": str(target / binary_rel),
        }
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def current_marker_path_for(base: Path) -> Path:
    return Path(base) / "current.json"


def _now() -> str:
    import time

    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def installed_runtime(base: str | Path | None = None) -> dict[str, Any] | None:
    root = Path(base) if base is not None else runtime_root()
    marker_file = current_marker_path_for(root)
    try:
        current = json.loads(marker_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(current, dict) or current.get("contract") != CONTRACT:
        return None
    asset_id = str(current.get("asset_id") or "")
    asset = asset_with_id(asset_id)
    release_dir = Path(str(current.get("path") or ""))
    if asset is None or not release_dir.is_dir():
        return None
    try:
        marker = json.loads((release_dir / ".kiyora-runtime.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if (
        not isinstance(marker, dict)
        or marker.get("contract") != CONTRACT
        or marker.get("asset_id") != asset_id
        or marker.get("release") != PINNED_RELEASE
    ):
        return None
    binary = (release_dir / str(marker.get("binary_relative") or "")).resolve()
    try:
        binary.relative_to(release_dir.resolve())
    except ValueError:
        return None
    if not binary.is_file():
        return None
    verified = True
    expected_binary_sha = str(marker.get("binary_sha256") or "")
    if expected_binary_sha:
        try:
            verified = sha256_file(binary) == expected_binary_sha
        except OSError:
            verified = False
    return {
        "asset": asset,
        "release_dir": release_dir,
        "binary": binary,
        "marker": marker,
        "contract": CONTRACT,
        "verified": verified,
        "version": None,
    }


def clear_probe_settings(engine_id: str = "stable_diffusion_cpp") -> dict[str, str]:
    """Settings keys that invalidate a recorded manual engine probe."""
    return {
        f"engine_probe_verified_{engine_id}": "",
        "engine_probe_path": "",
        "engine_probe_binary": "",
        f"engine_probe_version_{engine_id}": "",
        f"engine_probe_sha256_{engine_id}": "",
        f"engine_probe_contract_{engine_id}": "",
        f"engine_probe_backend_{engine_id}": "",
    }


def _same_target_path(left: str | Path, right: str | Path) -> bool:
    left_text = str(left or "").strip()
    right_text = str(right or "").strip()
    if not left_text or not right_text:
        return False
    try:
        if (
            Path(left_text).expanduser().resolve()
            == Path(right_text).expanduser().resolve()
        ):
            return True
    except OSError:
        pass
    return os.path.normpath(
        os.path.abspath(os.path.expanduser(left_text))
    ) == os.path.normpath(os.path.abspath(os.path.expanduser(right_text)))


def probe_covers_path(
    raw_path: str | Path,
    settings: Mapping[str, str] | None = None,
    *,
    engine_id: str = "stable_diffusion_cpp",
) -> bool:
    stored = settings or {}
    if str(stored.get(f"engine_probe_verified_{engine_id}") or "").strip() != "1":
        return False
    probe_path = str(stored.get("engine_probe_path") or "").strip()
    probe_binary = str(stored.get("engine_probe_binary") or "").strip()
    return bool(
        (probe_path and _same_target_path(raw_path, probe_path))
        or (probe_binary and _same_target_path(raw_path, probe_binary))
    )


def _probe_verified(
    adopted: Mapping[str, Any],
    stored: Mapping[str, str],
    *,
    engine_id: str = "stable_diffusion_cpp",
) -> bool:
    if str(stored.get(f"engine_probe_verified_{engine_id}") or "").strip() != "1":
        return False
    probe_path = str(stored.get("engine_probe_path") or "").strip()
    probe_binary = str(stored.get("engine_probe_binary") or "").strip()
    binary = str(adopted.get("binary") or "")
    resolved_path = str(adopted.get("path") or "")
    path_matches = (
        probe_binary and _same_target_path(probe_binary, binary)
    ) or (
        probe_path
        and (
            _same_target_path(probe_path, resolved_path)
            or _same_target_path(probe_path, binary)
        )
    )
    if not path_matches:
        return False
    expected_sha = str(
        stored.get(f"engine_probe_sha256_{engine_id}") or ""
    ).strip().lower()
    if expected_sha:
        try:
            if sha256_file(Path(binary)) != expected_sha:
                return False
        except OSError:
            return False
    expected_backend = str(
        stored.get(f"engine_probe_backend_{engine_id}") or ""
    ).strip().lower()
    selected_backend = str(adopted.get("backend") or "").strip().lower()
    if expected_backend and selected_backend and selected_backend != expected_backend:
        return False
    contract = str(
        stored.get(f"engine_probe_contract_{engine_id}") or ""
    ).strip()
    return not (contract and contract != API_CONTRACT)


def status(
    hardware_facts: Mapping[str, Any] | None = None,
    *,
    adopted_path: str | Path | None = None,
    adopted_backend: str | None = None,
    settings: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    facts = dict(hardware_facts or {})
    stored = settings or {}
    adopted_raw = adopted_path or str(
        stored.get("engine_path_stable_diffusion_cpp") or ""
    ).strip() or None
    backend_hint = adopted_backend or str(
        stored.get("engine_backend_stable_diffusion_cpp") or ""
    ).strip().lower() or None
    asset, selection = asset_for_host(facts)
    managed = installed_runtime()
    adopted = None
    adopted_error = None
    if adopted_raw:
        try:
            adopted = resolve_adopted_path(
                adopted_raw,
                slow_mount_confirmed=True,
            ).public()
            adopted["backend"] = backend_hint
            probe_verified = _probe_verified(adopted, stored)
            adopted["contract_verified"] = probe_verified
            adopted["verified"] = probe_verified
        except RuntimeError_ as exc:
            adopted_error = {"code": exc.code, "message": exc.message}
    endpoint = config.SDCPP_URL
    ownership = "none"
    selected_binary = None
    selected_backend = backend_hint or selection.get("backend")
    if adopted is not None:
        ownership = "adopted"
        selected_binary = adopted["binary"]
        selected_backend = adopted.get("backend") or selected_backend
    elif managed is not None and managed["verified"]:
        ownership = "managed"
        selected_binary = str(managed["binary"])
        selected_backend = managed["asset"].backend
    selected_verified = (
        bool(adopted.get("verified"))
        if ownership == "adopted"
        else bool(managed and managed["verified"])
        if ownership == "managed"
        else False
    )
    reasons: list[dict[str, Any]] = []
    if not selection.get("ok"):
        reasons.append({
            "code": str(selection.get("reason") or "unsupported_platform"),
            "blocking": not bool(adopted),
            "message": str(selection.get("message") or "Host is not supported."),
        })
    elif selection.get("message"):
        reasons.append({
            "code": str(selection.get("reason") or "selection_note"),
            "blocking": False,
            "message": str(selection.get("message")),
        })
    if adopted_error:
        reasons.append({
            "code": adopted_error["code"],
            "blocking": False,
            "message": adopted_error["message"],
        })
    return {
        "engine": "stable_diffusion_cpp",
        "label": "stable-diffusion.cpp",
        "contract": CONTRACT,
        "api_contract": API_CONTRACT,
        "release": PINNED_RELEASE,
        "repository": PINNED_REPOSITORY,
        "license": PINNED_LICENSE,
        "endpoint": endpoint,
        "runtime_root": str(runtime_root()),
        "ownership": ownership,
        "binary": selected_binary,
        "backend": selected_backend,
        "version": None,
        "verified": selected_verified,
        "capabilities": {
            "img_gen": True,
            "vid_gen": True,
            "lora": True,
            "img2img": True,
            "ref_images": True,
            "workflow_import": False,
            "custom_nodes": False,
            "paid_backends": False,
        },
        "managed": {
            "installed": managed is not None,
            "verified": bool(managed and managed["verified"]),
            "asset": managed["asset"].public() if managed else None,
            "binary": str(managed["binary"]) if managed else None,
            "release_dir": str(managed["release_dir"]) if managed else None,
        },
        "adopted": adopted,
        "adopted_error": adopted_error,
        "asset": asset.public() if asset else None,
        "selection": selection,
        "reasons": reasons,
        "pinned_assets": [item.public() for item in PINNED_ASSETS],
    }


def run_plan(
    hardware_facts: Mapping[str, Any] | None = None,
    *,
    adopted_path: str | Path | None = None,
    adopted_backend: str | None = None,
    settings: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    current = status(
        hardware_facts,
        adopted_path=adopted_path,
        adopted_backend=adopted_backend,
        settings=settings,
    )
    asset_info = current.get("asset")
    if current["ownership"] == "adopted" and current.get("verified"):
        state, action = "ready", "reuse_adopted"
        install_bytes = 0
    elif current["ownership"] == "adopted":
        state, action = "blocked", "none"
        install_bytes = 0
    elif current["ownership"] == "managed" and current["managed"]["verified"]:
        state, action = "ready", "reuse_managed"
        install_bytes = 0
    elif asset_info is not None and current["selection"].get("ok"):
        state, action = "installable", "install_managed"
        install_bytes = int(asset_info["size_bytes"])
    else:
        state, action = "blocked", "none"
        install_bytes = 0
    reasons = list(current.get("reasons") or [])
    if current["ownership"] == "adopted" and not current.get("verified"):
        reasons.append({
            "code": "adopted_contract_unverified",
            "blocking": True,
            "message": (
                "The adopted stable-diffusion.cpp binary has not passed a "
                "confirmed probe for this exact path and hash; use Check in "
                "Settings → Models before relying on it."
            ),
        })
    if current["ownership"] == "managed" and not current["managed"]["verified"]:
        reasons.append({
            "code": "managed_runtime_unverified",
            "blocking": True,
            "message": "The installed stable-diffusion.cpp marker or binary is stale.",
        })
        state, action = "blocked", "none"
    return {
        **current,
        "state": state,
        "action": action,
        "plan_state": state,
        "install_bytes": install_bytes,
        "reasons": reasons,
        "blocked": state == "blocked",
    }


def launch_command(
    binary: str | Path,
    model_roots: Sequence[str | Path],
    *,
    host: str = "127.0.0.1",
    port: int = 8368,
    api_key_file: str | Path | None = None,
    weight_ttl_seconds: int | None = None,
    extra_args: Sequence[str] = (),
) -> list[str]:
    if host not in {"127.0.0.1", "::1", "localhost"}:
        raise RuntimeError_(
            "LOOPBACK_ONLY",
            "The stable-diffusion.cpp listener must stay on loopback.",
        )
    command = [
        str(binary),
        "--listen-ip",
        host,
        "--listen-port",
        str(port),
    ]
    if api_key_file is not None:
        command.extend(["--api-key-file", str(api_key_file)])
    if weight_ttl_seconds is not None:
        command.extend(["--weight-residency-ttl", str(int(weight_ttl_seconds))])
    seen: set[str] = set()
    resolved_roots: list[str] = []
    for raw in model_roots:
        try:
            resolved = str(Path(raw).expanduser().resolve())
        except (OSError, TypeError, ValueError):
            resolved = str(raw)
        if resolved and resolved not in seen:
            seen.add(resolved)
            resolved_roots.append(resolved)
    for root in resolved_roots:
        command.extend(["--model-dir", root])
    if not resolved_roots:
        command.extend(["--model-dir", str(config.MODELS_DIR.resolve())])
    command.extend(extra_args)
    return command


def model_root_preflight(
    roots: Sequence[str | Path],
    *,
    extra_sources: Sequence[str | Path] = (),
) -> dict[str, Any]:
    """Check model roots for escaping symlinks before launching sd-server.

    The primary root may contain intentional symlinks to other disks; they are
    permitted only when the target is itself an approved resolved root, because
    stable-diffusion.cpp rejects symlinks resolving outside its model roots.
    """
    issues: list[dict[str, Any]] = []
    approved: list[Path] = []
    for raw in roots:
        try:
            root = Path(raw).expanduser().resolve(strict=True)
        except OSError:
            issues.append({
                "code": "model_root_missing",
                "path": str(raw),
                "message": "A configured model root does not exist.",
            })
            continue
        if root not in approved:
            approved.append(root)
    extra_resolved: list[Path] = []
    for raw in extra_sources:
        try:
            resolved = Path(raw).expanduser().resolve(strict=True)
        except OSError:
            continue
        if resolved.is_dir() and resolved not in extra_resolved:
            extra_resolved.append(resolved)
    allowed_roots = [*approved, *extra_resolved]
    for root in approved:
        for category in SUPPORTED_MODEL_CATEGORIES:
            candidate = root / category
            try:
                if not candidate.is_symlink():
                    continue
                target = candidate.resolve(strict=True)
            except OSError:
                continue
            if target in allowed_roots:
                continue
            if any(
                target == allowed or allowed in target.parents
                for allowed in allowed_roots
            ):
                continue
            issues.append({
                "code": "symlink_outside_source",
                "path": str(candidate),
                "target": str(target),
                "message": (
                    "stable-diffusion.cpp rejects symlinks resolving outside its "
                    "model roots; add the target as an approved read-only source "
                    "or use a resolved root."
                ),
            })
    return {
        "ok": not issues,
        "roots": [str(root) for root in approved],
        "extra_roots": [str(root) for root in extra_resolved],
        "launch_roots": [str(root) for root in (*approved, *extra_resolved)],
        "issues": issues,
    }


def parse_endpoint(url: str) -> tuple[str, int]:
    parsed = urlsplit(url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 8368
    return host, port


def public_asset(asset: PinnedAsset) -> dict[str, Any]:
    return asset.public()


__all__ = [
    "API_CONTRACT",
    "CONTRACT",
    "PINNED_ASSETS",
    "PINNED_LICENSE",
    "PINNED_RELEASE",
    "PINNED_REPOSITORY",
    "AdoptedRuntime",
    "PinnedAsset",
    "RuntimeError_",
    "asset_for_host",
    "asset_with_id",
    "clear_probe_settings",
    "download_asset",
    "ensure_api_key",
    "extract_archive",
    "find_binary",
    "install_from_archive",
    "install_managed",
    "installed_runtime",
    "is_slow_path",
    "launch_command",
    "model_root_preflight",
    "parse_endpoint",
    "probe_covers_path",
    "resolve_adopted_path",
    "run_plan",
    "runtime_root",
    "sha256_file",
    "status",
    "verify_archive",
]
