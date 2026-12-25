"""Read-only model sources, renderer evidence and requirement resolution.

The primary models root (``KIYORA_MODELS_DIR``) remains the only writable model
destination. Extra folders are approved read-only sources used for discovery,
inventory and profile availability. Nothing in this module moves, copies or
deletes model files.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import stat
import threading
import time
import uuid
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from ipaddress import ip_address
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlparse

from . import config
from .comfy import ComfyError, ComfyFolderPathsUnsupported
from .logging_setup import log

SOURCE_SCHEMA_VERSION = 1
STANDARD_CATEGORIES = (
    "checkpoints",
    "diffusion_models",
    "text_encoders",
    "vae",
    "loras",
    "upscale_models",
    "controlnet",
    "clip_vision",
    "embeddings",
)
ROOT_CATEGORIES = (
    *STANDARD_CATEGORIES,
    "clip",
    "unet",
    "model_patches",
)
SLOW_MOUNT_PREFIXES = ("/mnt/c", "/mnt/d", "/mnt/e")
NON_MODEL_CATEGORIES = frozenset(
    {"custom_nodes", "datasets", "output", "temp", "input", "previews"}
)
FIXED_DETECT_PATHS = (
    Path.home() / "ComfyUI" / "models",
    Path.home() / "comfyui" / "models",
    Path("/opt/ComfyUI/models"),
)
EVIDENCE_TTL_SECONDS = 5.0
_CATEGORY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_STAT_ERRORS = (OSError, RuntimeError, ValueError)


class SourceError(ValueError):
    def __init__(self, code: str, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class ModelSource:
    id: str
    path: Path
    mode: str
    origin: str
    categories: dict[str, Path]
    created_at: str | None = None

    def category_map(self) -> dict[str, str]:
        return {name: str(path) for name, path in self.categories.items()}


@dataclass(frozen=True)
class RendererEvidence:
    backend_id: str
    endpoint: str
    state: str
    folders: dict[str, tuple[str, ...]] = field(default_factory=dict)
    detail: str | None = None
    fetched_at: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "backend_id": self.backend_id,
            "endpoint": self.endpoint,
            "state": self.state,
            "detail": self.detail,
            "folders": {key: list(values) for key, values in self.folders.items()},
            "fetched_at": self.fetched_at,
        }

    def visibility_for_categories(self, categories: Mapping[str, Path]) -> dict[str, Any]:
        if self.state != "ok":
            return {
                "visibility": "unknown",
                "visible": None,
                "visible_categories": [],
                "reason": self.detail or f"renderer_{self.state}",
            }
        visible: list[str] = []
        missing: list[str] = []
        for name, path in categories.items():
            target = _safe_resolve(path)
            matched = False
            for raw in self.folders.get(name, ()):
                if _is_slow_raw(raw):
                    continue
                resolved = _safe_resolve(Path(str(raw)).expanduser())
                if resolved is not None and target is not None and resolved == target:
                    matched = True
                    break
            (visible if matched else missing).append(name)
        if categories and not missing:
            visibility = "visible"
        elif visible:
            visibility = "partial"
        else:
            visibility = "not_visible"
        return {
            "visibility": visibility,
            "visible": bool(categories) and not missing,
            "visible_categories": visible,
            "reason": None,
        }


@dataclass(frozen=True)
class RequirementResolution:
    requirement: str
    status: str
    source_id: str | None = None
    source_origin: str | None = None
    path: str | None = None
    reason: str | None = None

    @property
    def resolved(self) -> bool:
        return self.status == "resolved"

    def as_dict(self) -> dict[str, Any]:
        return {
            "requirement": self.requirement,
            "status": self.status,
            "source_id": self.source_id,
            "source_origin": self.source_origin,
            "path": self.path,
            "reason": self.reason,
            "resolved": self.resolved,
        }


_EVIDENCE_CONTEXT: ContextVar[RendererEvidence | None] = ContextVar(
    "model_sources_renderer_evidence",
    default=None,
)
_EVIDENCE_CACHE: dict[tuple[str, str], RendererEvidence] = {}
_STORE_LOCK = threading.RLock()


def _safe_resolve(path: Path) -> Path | None:
    try:
        return path.resolve()
    except _STAT_ERRORS:
        return None


def _safe_stat(path: Path) -> os.stat_result | None:
    try:
        return path.stat()
    except _STAT_ERRORS:
        return None


def _is_slow_raw(value: str | Path) -> bool:
    text = str(value).replace("\\", "/").lower()
    return any(text == prefix or text.startswith(prefix + "/") for prefix in SLOW_MOUNT_PREFIXES)


def _contained(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _overlaps(path: Path, other: Path) -> bool:
    return _contained(path, other) or _contained(other, path)


def _norm_endpoint(url: str) -> str:
    return str(url or "").strip().rstrip("/")


def _is_local_url(url: str) -> bool:
    hostname = urlparse(url).hostname
    if hostname in {"localhost", "localhost.localdomain"}:
        return True
    if hostname is None:
        return False
    try:
        return ip_address(hostname).is_loopback
    except ValueError:
        return False


def _valid_category(name: Any) -> str:
    value = str(name or "").strip()
    if not value or not _CATEGORY_RE.fullmatch(value):
        raise SourceError(
            "INVALID_CATEGORY",
            "Category names must be one safe folder name.",
        )
    return value


def _relative_requirement(value: str) -> tuple[str, PurePosixPath] | None:
    text = str(value or "").strip().replace("\\", "/")
    if not text:
        return None
    path = PurePosixPath(text)
    if path.is_absolute() or not path.parts or ".." in path.parts:
        return None
    if len(path.parts) < 2:
        return None
    return path.parts[0], PurePosixPath(*path.parts[1:])


def _store_path() -> Path:
    return config.DATA_DIR / "model_sources.json"


def _configured_sources() -> list[ModelSource]:
    sources: list[ModelSource] = []
    seen: set[Path] = set()
    primary_root = _safe_resolve(config.MODELS_DIR)
    for raw in getattr(config, "MODEL_PATHS", ()) or ():
        if _is_slow_raw(raw):
            log.warning(
                "model_source_config_skipped path=%s reason=slow_mount",
                raw,
            )
            continue
        try:
            path = Path(raw).expanduser()
            resolved = _safe_resolve(path)
        except (TypeError, ValueError):
            resolved = None
        if resolved is None or resolved in seen:
            continue
        if primary_root is not None and _overlaps(resolved, primary_root):
            log.warning(
                "model_source_config_skipped path=%s reason=overlaps_primary_root",
                resolved,
            )
            continue
        if not resolved.is_dir():
            log.warning(
                "model_source_config_skipped path=%s reason=missing",
                resolved,
            )
            continue
        categories = {
            name: resolved / name
            for name in ROOT_CATEGORIES
            if (resolved / name).is_dir()
        }
        if not categories:
            log.warning(
                "model_source_config_skipped path=%s reason=no_recognized_categories",
                resolved,
            )
            continue
        seen.add(resolved)
        digest = hashlib.sha1(str(resolved).encode("utf-8")).hexdigest()[:12]
        sources.append(
            ModelSource(
                id=f"config-{digest}",
                path=resolved,
                mode="read_only",
                origin="config",
                categories=categories,
                created_at=None,
            )
        )
    return sources


def _source_from_record(raw: Any) -> ModelSource | None:
    if not isinstance(raw, Mapping):
        return None
    source_id = str(raw.get("id") or "").strip()
    raw_path = str(raw.get("path") or "").strip()
    if not source_id or not raw_path:
        return None
    path = Path(raw_path).expanduser()
    if not path.is_absolute():
        return None
    resolved = _safe_resolve(path)
    if resolved is None:
        return None
    categories_raw = raw.get("categories")
    if not isinstance(categories_raw, Mapping):
        return None
    categories: dict[str, Path] = {}
    for key, value in categories_raw.items():
        if not isinstance(key, str) or not _CATEGORY_RE.fullmatch(key):
            continue
        if not isinstance(value, str) or not value.strip():
            continue
        category_path = Path(value).expanduser()
        if not category_path.is_absolute():
            continue
        category_resolved = _safe_resolve(category_path)
        if category_resolved is None:
            continue
        if not _contained(category_resolved, resolved):
            continue
        categories[key] = category_resolved
    return ModelSource(
        id=source_id,
        path=resolved,
        mode="read_only",
        origin=str(raw.get("origin") or "manual"),
        categories=categories,
        created_at=str(raw.get("created_at")) if raw.get("created_at") else None,
    )


def _load_store_records() -> list[dict[str, Any]]:
    path = _store_path()
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.warning("model_sources_store_unreadable path=%s error=%s", path, exc)
        return []
    if not isinstance(payload, dict) or payload.get("schema_version") != SOURCE_SCHEMA_VERSION:
        log.warning("model_sources_store_invalid path=%s", path)
        return []
    raw_sources = payload.get("sources")
    if not isinstance(raw_sources, list):
        return []
    return [item for item in raw_sources if isinstance(item, dict)]


def _write_store_records(records: list[dict[str, Any]]) -> None:
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"schema_version": SOURCE_SCHEMA_VERSION, "sources": records}
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _ui_sources() -> list[ModelSource]:
    result: list[ModelSource] = []
    for record in _load_store_records():
        source = _source_from_record(record)
        if source is not None and source.id.startswith("src-"):
            result.append(source)
    return result


def list_sources() -> list[ModelSource]:
    """Return configured and UI-approved read-only sources."""
    sources = _configured_sources()
    seen = {source.path for source in sources}
    for source in _ui_sources():
        if source.path in seen:
            continue
        seen.add(source.path)
        sources.append(source)
    return sources


def has_extra_sources() -> bool:
    return bool(list_sources())


def path_overlaps_read_only_source(path: str | Path) -> bool:
    """Whether a destination overlaps any configured/UI read-only source."""
    try:
        candidate = Path(path).expanduser()
        resolved = _safe_resolve(candidate)
    except (TypeError, ValueError):
        return False
    if resolved is None:
        return False
    return any(_overlaps(resolved, source.path) for source in list_sources())


def _write_roots(write_roots: Sequence[str | Path] | None) -> list[Path]:
    roots: list[Path] = []
    for raw in (config.MODELS_DIR, *(write_roots or ())):
        try:
            resolved = _safe_resolve(Path(raw))
        except (TypeError, ValueError):
            resolved = None
        if resolved is not None and resolved not in roots:
            roots.append(resolved)
    return roots


def _check_overlap(
    root: Path,
    categories: Mapping[str, Path],
    write_roots: Sequence[str | Path] | None,
) -> None:
    roots = _write_roots(write_roots)
    for writable in roots:
        if _overlaps(root, writable):
            raise SourceError(
                "OVERLAPS_WRITABLE_ROOT",
                "Extra model sources must not overlap the configured writable models root or an authorized adopted root.",
                status_code=409,
            )
        for category_path in categories.values():
            if _overlaps(category_path, writable):
                raise SourceError(
                    "OVERLAPS_WRITABLE_ROOT",
                    "Extra model sources must not overlap the configured writable models root or an authorized adopted root.",
                    status_code=409,
                )


def _is_duplicate(root: Path) -> bool:
    return any(source.path == root for source in list_sources())


def preview_source(
    path: str | Path,
    *,
    categories: Mapping[str, Any] | None = None,
    category: str | None = None,
    write_roots: Sequence[str | Path] | None = None,
    confirm_slow_mount: bool = False,
) -> dict[str, Any]:
    """Validate a proposed read-only source without recursive enumeration.

    Slow-mount paths are rejected before any filesystem probe unless the caller
    explicitly confirms. Category discovery performs only fixed shallow checks.
    """
    raw_text = str(path or "").strip()
    if not raw_text:
        raise SourceError("PATH_REQUIRED", "Enter a model folder path.")
    try:
        raw_path = Path(raw_text).expanduser()
    except (TypeError, ValueError) as exc:
        raise SourceError("INVALID_PATH", "The model folder path is invalid.") from exc
    if not raw_path.is_absolute():
        raise SourceError(
            "PATH_NOT_ABSOLUTE",
            "Enter an absolute model folder path (for example /mnt/ai/models).",
        )
    raw_slow = _is_slow_raw(raw_path)
    if raw_slow and not confirm_slow_mount:
        raise SourceError(
            "SLOW_MOUNT_CONFIRM_REQUIRED",
            "This folder is on a slow Windows mount (/mnt/c, /mnt/d or /mnt/e). Confirm before reading it.",
            status_code=409,
        )
    resolved = _safe_resolve(raw_path)
    if resolved is None:
        raise SourceError("PATH_UNAVAILABLE", "The model folder path could not be resolved.")
    if _is_slow_raw(resolved) and not confirm_slow_mount:
        raise SourceError(
            "SLOW_MOUNT_CONFIRM_REQUIRED",
            "This folder resolves onto a slow Windows mount. Confirm before reading it.",
            status_code=409,
        )
    info = _safe_stat(resolved)
    if info is None or not os.path.isdir(resolved):
        raise SourceError(
            "PATH_NOT_FOUND", "The model folder does not exist or is not a directory."
        )
    if not os.access(resolved, os.R_OK | os.X_OK):
        raise SourceError("PATH_UNREADABLE", "The model folder is not readable.")

    if _is_duplicate(resolved):
        raise SourceError(
            "SOURCE_DUPLICATE",
            "That model folder is already configured or added.",
            status_code=409,
        )
    _check_overlap(resolved, {}, write_roots)

    mapping: dict[str, Path] = {}
    if categories is not None:
        if not isinstance(categories, Mapping) or not categories:
            raise SourceError(
                "INVALID_CATEGORIES",
                "categories must be an object mapping category names to folders.",
            )
        for key, value in categories.items():
            name = _valid_category(key)
            if not isinstance(value, (str, Path)) or not str(value).strip():
                raise SourceError("INVALID_CATEGORY_PATH", "Category paths must be strings.")
            if _is_slow_raw(value) and not confirm_slow_mount:
                raise SourceError(
                    "SLOW_MOUNT_CONFIRM_REQUIRED",
                    "A category folder is on a slow Windows mount. Confirm before reading it.",
                    status_code=409,
                )
            category_raw = Path(str(value)).expanduser()
            if not category_raw.is_absolute():
                raise SourceError(
                    "PATH_NOT_ABSOLUTE",
                    "Category folders must be absolute paths.",
                )
            category_resolved = _safe_resolve(category_raw)
            if category_resolved is None or not _contained(category_resolved, resolved):
                raise SourceError(
                    "SYMLINK_ESCAPE",
                    "A category folder resolves outside the approved source folder.",
                )
            category_info = _safe_stat(category_resolved)
            if category_info is None or not os.path.isdir(category_resolved):
                raise SourceError(
                    "CATEGORY_NOT_FOUND",
                    f"The {name} category folder does not exist or is not a directory.",
                )
            if not os.access(category_resolved, os.R_OK | os.X_OK):
                raise SourceError(
                    "CATEGORY_UNREADABLE",
                    f"The {name} category folder is not readable.",
                )
            mapping[name] = category_resolved
    elif category is not None and str(category).strip():
        name = _valid_category(category)
        mapping[name] = resolved
    else:
        for name in STANDARD_CATEGORIES:
            candidate_raw = resolved / name
            if _is_slow_raw(candidate_raw) and not confirm_slow_mount:
                continue
            candidate = _safe_resolve(candidate_raw)
            if candidate is None:
                continue
            if not _contained(candidate, resolved):
                raise SourceError(
                    "SYMLINK_ESCAPE",
                    "A category folder resolves outside the approved source folder.",
                )
            candidate_info = _safe_stat(candidate)
            if (
                candidate_info is not None
                and os.path.isdir(candidate)
                and os.access(candidate, os.R_OK | os.X_OK)
            ):
                mapping[name] = candidate
        if not mapping:
            raise SourceError(
                "NO_RECOGNIZED_CATEGORIES",
                "No recognized model category folders were found. Choose a single category or add a models root with standard subfolders.",
            )

    _check_overlap(resolved, mapping, write_roots)
    warnings: list[dict[str, Any]] = []
    if raw_slow or _is_slow_raw(resolved):
        warnings.append(
            {
                "code": "slow_mount",
                "message": "This folder is on a slow Windows mount; keep models on ext4 storage.",
                "path": str(resolved),
            }
        )
    return {
        "path": str(resolved),
        "mode": "read_only",
        "origin": "manual",
        "categories": {name: str(value) for name, value in mapping.items()},
        "warnings": warnings,
    }


def add_source(
    path: str | Path,
    *,
    categories: Mapping[str, Any] | None = None,
    category: str | None = None,
    write_roots: Sequence[str | Path] | None = None,
    confirm_slow_mount: bool = False,
    origin: str = "manual",
) -> ModelSource:
    origin = origin if origin in {"manual", "detected"} else "manual"
    with _STORE_LOCK:
        preview = preview_source(
            path,
            categories=categories,
            category=category,
            write_roots=write_roots,
            confirm_slow_mount=confirm_slow_mount,
        )
        resolved = Path(preview["path"])
        if _is_duplicate(resolved):
            raise SourceError(
                "SOURCE_DUPLICATE",
                "That model folder is already configured or added.",
                status_code=409,
            )
        record = {
            "id": f"src-{uuid.uuid4().hex[:12]}",
            "path": str(resolved),
            "mode": "read_only",
            "origin": origin,
            "categories": dict(preview["categories"]),
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        records = _load_store_records()
        records.append(record)
        _write_store_records(records)
        invalidate_evidence_cache()
        return ModelSource(
            id=record["id"],
            path=resolved,
            mode="read_only",
            origin=origin,
            categories={name: Path(value) for name, value in preview["categories"].items()},
            created_at=record["created_at"],
        )


def remove_source(source_id: str) -> None:
    with _STORE_LOCK:
        if str(source_id).startswith("config-"):
            raise SourceError(
                "CONFIG_SOURCE_READ_ONLY",
                "Configured sources cannot be removed from the UI.",
                status_code=409,
            )
        records = _load_store_records()
        remaining = [item for item in records if str(item.get("id")) != source_id]
        if len(remaining) == len(records):
            raise SourceError("SOURCE_NOT_FOUND", "Model folder source not found.", status_code=404)
        _write_store_records(remaining)
        invalidate_evidence_cache()


def normalize_folders(payload: Mapping[str, Any]) -> dict[str, tuple[str, ...]]:
    raw = payload.get("folder_paths", payload)
    if not isinstance(raw, Mapping):
        return {}
    folders: dict[str, tuple[str, ...]] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not key.strip():
            continue
        values = value
        if isinstance(values, list) and values and isinstance(values[0], list):
            values = values[0]
        if isinstance(values, (str, Path)):
            values = [values]
        if not isinstance(values, list):
            continue
        paths = tuple(str(item) for item in values if isinstance(item, (str, Path)))
        if paths:
            folders[key] = paths
    return folders


def _evidence_cache_key(backend: Any) -> tuple[str, str]:
    backend_id = str(getattr(backend, "id", "") or "local")
    endpoint = _norm_endpoint(str(getattr(backend, "url", "") or ""))
    return backend_id, endpoint


async def fetch_renderer_evidence(backend: Any, *, timeout: float = 2.0) -> RendererEvidence:
    backend_id, endpoint = _evidence_cache_key(backend)
    fetched_at = time.time()
    if not _is_local_url(endpoint):
        return RendererEvidence(
            backend_id=backend_id,
            endpoint=endpoint,
            state="unsupported",
            folders={},
            detail="remote_renderer",
            fetched_at=fetched_at,
        )
    try:
        async with asyncio.timeout(timeout):
            payload = await backend.client().folder_paths(timeout=timeout)
    except ComfyFolderPathsUnsupported:
        return RendererEvidence(
            backend_id=backend_id,
            endpoint=endpoint,
            state="unsupported",
            folders={},
            detail="folder_paths_unsupported",
            fetched_at=fetched_at,
        )
    except (ComfyError, OSError, TimeoutError) as exc:
        return RendererEvidence(
            backend_id=backend_id,
            endpoint=endpoint,
            state="unavailable",
            folders={},
            detail=exc.__class__.__name__,
            fetched_at=fetched_at,
        )
    except Exception as exc:  # Transport implementations are replaceable in tests.
        return RendererEvidence(
            backend_id=backend_id,
            endpoint=endpoint,
            state="unavailable",
            folders={},
            detail=exc.__class__.__name__,
            fetched_at=fetched_at,
        )
    return RendererEvidence(
        backend_id=backend_id,
        endpoint=endpoint,
        state="ok",
        folders=normalize_folders(payload) if isinstance(payload, Mapping) else {},
        detail=None,
        fetched_at=fetched_at,
    )


def invalidate_evidence_cache() -> None:
    _EVIDENCE_CACHE.clear()


async def get_renderer_evidence(
    backend: Any,
    *,
    fresh: bool = False,
) -> RendererEvidence:
    key = _evidence_cache_key(backend)
    if not fresh:
        cached = _EVIDENCE_CACHE.get(key)
        if cached is not None and (time.time() - cached.fetched_at) < EVIDENCE_TTL_SECONDS:
            return cached
    evidence = await fetch_renderer_evidence(backend)
    _EVIDENCE_CACHE[key] = evidence
    return evidence


@contextmanager
def renderer_context(evidence: RendererEvidence | None):
    token = _EVIDENCE_CONTEXT.set(evidence)
    try:
        yield evidence
    finally:
        _EVIDENCE_CONTEXT.reset(token)


def current_renderer_evidence() -> RendererEvidence | None:
    return _EVIDENCE_CONTEXT.get()


@dataclass(frozen=True)
class _ApprovedDirectory:
    kind: str
    source_id: str | None
    source_origin: str | None
    directory: Path
    root: Path
    strict: bool


def _approved_directory_for(
    resolved_dir: Path,
    category: str,
    sources: Sequence[ModelSource],
) -> _ApprovedDirectory | None:
    try:
        primary_root = _safe_resolve(config.MODELS_DIR)
    except (TypeError, ValueError):
        primary_root = None
    if primary_root is not None:
        primary_category = _safe_resolve(config.MODELS_DIR / category)
        if primary_category is not None and resolved_dir == primary_category:
            return _ApprovedDirectory(
                kind="primary",
                source_id=None,
                source_origin="configured",
                directory=resolved_dir,
                root=primary_root,
                strict=False,
            )
    for source in sources:
        category_path = source.categories.get(category)
        if category_path is None:
            continue
        resolved_category = _safe_resolve(category_path)
        if resolved_category is not None and resolved_dir == resolved_category:
            return _ApprovedDirectory(
                kind="source",
                source_id=source.id,
                source_origin=source.origin,
                directory=resolved_dir,
                root=source.path,
                strict=True,
            )
    return None


def _resolve_requirement(
    requirement: str,
    evidence: RendererEvidence | None,
    sources: Sequence[ModelSource],
) -> RequirementResolution:
    raw_text = str(requirement or "").strip()
    relative = _relative_requirement(raw_text)
    if relative is None:
        return RequirementResolution(raw_text, "missing", reason="invalid_requirement")
    category, rel_path = relative
    legacy_candidate = config.MODELS_DIR / raw_text
    legacy_exists = False
    try:
        legacy_exists = legacy_candidate.exists()
    except _STAT_ERRORS:
        legacy_exists = False

    # With no approved extra sources, preserve the original primary-root check
    # exactly; this keeps offline and existing local behaviour unchanged.
    if not sources:
        if legacy_exists:
            return RequirementResolution(
                raw_text,
                "resolved",
                source_origin="configured",
                path=str(legacy_candidate),
            )
        return RequirementResolution(raw_text, "missing", reason="not_found")

    if evidence is None or evidence.state != "ok":
        if legacy_exists:
            return RequirementResolution(
                raw_text,
                "resolved",
                source_origin="configured",
                path=str(legacy_candidate),
            )
        return RequirementResolution(
            raw_text,
            "missing",
            reason="renderer_unknown" if evidence is None else f"renderer_{evidence.state}",
        )

    ordered = list(evidence.folders.get(category, ()))
    if not ordered:
        return RequirementResolution(raw_text, "missing", reason="not_visible")
    reason: str | None = None
    for raw_dir in ordered:
        if _is_slow_raw(raw_dir):
            reason = "unresolved_shadow_risk"
            break
        try:
            evidence_dir = Path(str(raw_dir)).expanduser()
        except (TypeError, ValueError):
            reason = "unresolved_shadow_risk"
            break
        if not evidence_dir.is_absolute():
            reason = "unresolved_shadow_risk"
            break
        resolved_dir = _safe_resolve(evidence_dir)
        if resolved_dir is None:
            reason = "unresolved_shadow_risk"
            break
        approved = _approved_directory_for(resolved_dir, category, sources)
        if approved is None:
            contains = contains_model_file(resolved_dir, rel_path)
            if contains is None:
                reason = "unresolved_shadow_risk"
                break
            if contains:
                reason = "unresolved_shadow_risk"
                break
            continue
        candidate = resolved_dir.joinpath(*rel_path.parts)
        resolved_candidate = _safe_resolve(candidate)
        if resolved_candidate is None:
            reason = "unreadable"
            break
        if approved.strict and not _contained(resolved_candidate, approved.root):
            reason = "symlink_outside_source"
            break
        try:
            info = candidate.stat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        except _STAT_ERRORS:
            reason = "unreadable"
            break
        if not os.path.isfile(candidate):
            continue
        try:
            if not os.access(candidate, os.R_OK):
                reason = "unreadable"
                break
        except OSError:
            reason = "unreadable"
            break
        if not _is_regular(info.st_mode):
            continue
        return RequirementResolution(
            raw_text,
            "resolved",
            source_id=approved.source_id,
            source_origin=approved.source_origin,
            path=str(candidate),
            reason=None,
        )
    return RequirementResolution(raw_text, "missing", reason=reason or "not_found")


def _is_regular(mode: int) -> bool:
    return stat.S_ISREG(mode)


def contains_model_file(directory: Path, relative: PurePosixPath | str) -> bool | None:
    """Check one candidate path in a folder without enumerating the folder.

    Returns True when a regular file exists at the relative path, False when it
    does not, and None when the check itself failed or was unreadable.
    """
    rel = PurePosixPath(str(relative).replace("\\", "/"))
    if rel.is_absolute() or not rel.parts or ".." in rel.parts:
        return None
    candidate = Path(directory).joinpath(*rel.parts)
    try:
        info = candidate.stat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    except _STAT_ERRORS:
        return None
    return _is_regular(info.st_mode)


def resolve_requirements(
    requirements: Sequence[str],
    *,
    evidence: RendererEvidence | None = None,
    sources: Sequence[ModelSource] | None = None,
    use_context: bool = True,
) -> dict[str, RequirementResolution]:
    if evidence is None and use_context:
        evidence = _EVIDENCE_CONTEXT.get()
    source_list = list(sources) if sources is not None else list_sources()
    return {
        str(requirement): _resolve_requirement(
            str(requirement),
            evidence,
            source_list,
        )
        for requirement in requirements
    }


def missing_for_requirements(
    requirements: Sequence[str],
    *,
    evidence: RendererEvidence | None = None,
    sources: Sequence[ModelSource] | None = None,
) -> list[str]:
    resolutions = resolve_requirements(
        requirements,
        evidence=evidence,
        sources=sources,
    )
    return [
        requirement for requirement in requirements if not resolutions[str(requirement)].resolved
    ]


async def evidence_for_backend(backend: Any, *, fresh: bool = False) -> RendererEvidence:
    if not has_extra_sources():
        return RendererEvidence(
            backend_id=str(getattr(backend, "id", "") or "local"),
            endpoint=_norm_endpoint(str(getattr(backend, "url", "") or "")),
            state="ok",
            folders={},
            detail=None,
            fetched_at=time.time(),
        )
    return await get_renderer_evidence(backend, fresh=fresh)


def public_source(
    source: ModelSource,
    *,
    write_roots: Sequence[str | Path] | None = None,
    evidence: RendererEvidence | None = None,
) -> dict[str, Any]:
    status = "ready"
    warnings: list[dict[str, Any]] = []
    info = _safe_stat(source.path)
    if info is None or not os.path.isdir(source.path):
        status = "missing"
        warnings.append(
            {
                "code": "source_missing",
                "message": "The model source folder is missing or is not a directory.",
                "path": str(source.path),
            }
        )
    elif not os.access(source.path, os.R_OK | os.X_OK):
        status = "unreadable"
        warnings.append(
            {
                "code": "source_unreadable",
                "message": "The model source folder is not readable.",
                "path": str(source.path),
            }
        )
    primary_root = _safe_resolve(config.MODELS_DIR)
    if primary_root is not None and _overlaps(source.path, primary_root):
        status = "overlaps_writable_root"
        warnings.append(
            {
                "code": "overlaps_writable_root",
                "message": "The source overlaps the writable primary models root and is disabled for detection.",
                "path": str(source.path),
            }
        )
    if not source.categories:
        status = "no_recognized_categories"
    if _is_slow_raw(source.path):
        warnings.append(
            {
                "code": "slow_mount",
                "message": "This source is on a slow Windows mount; keep models on ext4 storage.",
                "path": str(source.path),
            }
        )
    visibility = (
        evidence.visibility_for_categories(source.categories)
        if evidence is not None
        else {
            "visibility": "unknown",
            "visible": None,
            "visible_categories": [],
            "reason": "renderer_evidence_unavailable",
        }
    )
    return {
        "id": source.id,
        "path": str(source.path),
        "mode": source.mode,
        "origin": source.origin,
        "read_only": True,
        "created_at": source.created_at,
        "categories": source.category_map(),
        "status": status,
        "warnings": warnings,
        **visibility,
    }


def detect_candidates(
    evidence: RendererEvidence,
    *,
    write_roots: Sequence[str | Path] | None = None,
    checked_paths: Sequence[str | Path] | None = None,
) -> dict[str, Any]:
    """Build bounded candidate model folders from renderer folders and fixed paths."""
    candidates: dict[str, dict[str, Any]] = {}
    skipped: list[dict[str, Any]] = []

    def add_raw(candidate_path: str, category: str, raw_dir: str, origin: str) -> None:
        if _is_slow_raw(raw_dir):
            skipped.append(
                {
                    "path": raw_dir,
                    "origin": origin,
                    "category": category,
                    "status": "skipped",
                    "reason": "slow_mount",
                }
            )
            return
        try:
            raw = Path(raw_dir).expanduser()
        except (TypeError, ValueError):
            return
        if not raw.is_absolute():
            skipped.append(
                {
                    "path": str(raw_dir),
                    "origin": origin,
                    "category": category,
                    "status": "rejected",
                    "reason": "non_absolute_path",
                }
            )
            return
        if raw.name == category and raw.parent != raw:
            group_path = str(raw.parent)
            group_categories = candidates.setdefault(
                group_path,
                {
                    "path": group_path,
                    "origin": origin,
                    "categories": {},
                    "_raw_categories": {},
                },
            )
            group_categories["categories"][category] = raw_dir
            group_categories["_raw_categories"][category] = raw_dir
        else:
            group_path = str(raw)
            group_categories = candidates.setdefault(
                group_path,
                {
                    "path": group_path,
                    "origin": origin,
                    "categories": {},
                    "_raw_categories": {},
                },
            )
            group_categories["categories"][category] = raw_dir
            group_categories["_raw_categories"][category] = raw_dir

    if evidence.state == "ok":
        origin_label = (
            "stable-diffusion.cpp runtime"
            if getattr(evidence, "backend_id", "") == "stable_diffusion_cpp"
            else "ComfyUI runtime"
        )
        for category, dirs in evidence.folders.items():
            if str(category) in NON_MODEL_CATEGORIES:
                continue
            for raw_dir in dirs:
                if _is_slow_raw(raw_dir):
                    add_raw(str(raw_dir), str(category), str(raw_dir), origin_label)
                    continue
                try:
                    candidate_path = Path(str(raw_dir)).expanduser()
                except (TypeError, ValueError):
                    add_raw(str(raw_dir), str(category), str(raw_dir), origin_label)
                    continue
                if candidate_path.is_absolute():
                    info = _safe_stat(candidate_path)
                    if info is None or not stat.S_ISDIR(info.st_mode):
                        continue
                add_raw(str(raw_dir), str(category), str(raw_dir), origin_label)

    # Fixed candidate roots are a secondary signal and remain strictly bounded.
    checked: list[str] = []
    for raw_path in (*FIXED_DETECT_PATHS, *(checked_paths or ())):
        text = str(raw_path)
        checked.append(text)
        if _is_slow_raw(text):
            skipped.append(
                {
                    "path": text,
                    "origin": "detected default path",
                    "status": "skipped",
                    "reason": "slow_mount",
                }
            )
            continue
        try:
            path = Path(text).expanduser()
        except (TypeError, ValueError):
            continue
        if not path.is_absolute() or str(path) in candidates:
            continue
        info = _safe_stat(path)
        if info is None or not path.is_dir():
            continue
        categories: dict[str, str] = {}
        for name in STANDARD_CATEGORIES:
            candidate_dir = path / name
            if _is_slow_raw(candidate_dir):
                continue
            category_info = _safe_stat(candidate_dir)
            if category_info is not None and candidate_dir.is_dir():
                categories[name] = str(candidate_dir)
        if categories:
            candidates[str(path)] = {
                "path": str(path),
                "origin": "detected default path",
                "categories": categories,
                "_raw_categories": categories,
            }
        else:
            skipped.append(
                {
                    "path": str(path),
                    "origin": "detected default path",
                    "status": "rejected",
                    "reason": "no_recognized_categories",
                }
            )

    result: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    for candidate in candidates.values():
        try:
            preview = preview_source(
                candidate["path"],
                categories=candidate["categories"],
                write_roots=write_roots,
            )
            status = "available"
            reason = None
            message = None
            resolved = preview["path"]
            categories = preview["categories"]
            warnings = preview["warnings"]
            usable = True
        except SourceError as exc:
            resolved = candidate["path"]
            categories = candidate["categories"]
            warnings = []
            usable = False
            if exc.code == "SOURCE_DUPLICATE":
                status, reason = "already_added", exc.code
            elif exc.code == "OVERLAPS_WRITABLE_ROOT":
                status, reason = "overlaps_writable_root", exc.code
            elif exc.code == "SLOW_MOUNT_CONFIRM_REQUIRED":
                status, reason = "skipped", exc.code
            else:
                status, reason = "rejected", exc.code
            message = exc.message
        if resolved in seen_paths:
            continue
        seen_paths.add(resolved)
        result.append(
            {
                "path": resolved,
                "origin": candidate["origin"],
                "status": status,
                "reason": reason,
                "message": message,
                "categories": categories,
                "warnings": warnings,
                "usable": usable,
            }
        )
    result.sort(key=lambda item: (not item["usable"], item["path"]))
    reason = None
    if not result:
        if evidence.state == "unavailable":
            reason = "renderer_unavailable"
        elif evidence.state == "unsupported":
            reason = "renderer_unsupported"
        else:
            reason = "no_candidates"
    return {
        "state": evidence.state,
        "detail": evidence.detail,
        "backend_id": evidence.backend_id,
        "endpoint": evidence.endpoint,
        "candidates": result,
        "skipped": skipped,
        "checked_paths": checked,
        "reason": reason,
    }
