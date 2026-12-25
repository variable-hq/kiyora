"""Read-only inventory of the configured model folders.

The inventory is best-effort context for the Settings → Models panel and Kira.
It never creates, writes, downloads, moves, deletes or checksums user files.
Every filesystem probe is contained per entry so permission errors, broken
symlinks and loops become warnings instead of request failures.
"""

from __future__ import annotations

import difflib
import os
import stat
import threading
import time
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from . import model_sources

SCHEMA_VERSION = 1
KNOWN_FOLDERS = (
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
PARTIAL_SUFFIXES = (".part", ".tmp", ".download", ".incomplete")
MAX_FILES = 2000
# ComfyUI reports about 35 folders of its own on top of the configured ones.
MAX_FOLDERS = 128
# Kiyora's download staging and deleted files are not installed models.
INTERNAL_DIRS = (".kiyora-downloads", ".kiyora-trash")
# ComfyUI folder keys that hold code or training data, not models.
NON_MODEL_FOLDERS = ("custom_nodes", "datasets")
MAX_ENTRIES = 10000
MAX_DEPTH = 8
MAX_NEAR_MISSES = 50
MAX_OPERATIONS = 10
CHAT_CATALOG_MAX_FILES = 500
CHAT_UI_MAX_FILES = 200
SLOW_MOUNT_PREFIXES = ("/mnt/c", "/mnt/d", "/mnt/e")
_STAT_ERRORS = (OSError, RuntimeError, ValueError)


class _EnumerationBudget:
    """Shared cap on directory entries visited during one inventory build."""

    def __init__(self, limit: int) -> None:
        self.limit = max(0, int(limit))
        self.used = 0
        self.truncated = False

    def take(self) -> bool:
        if self.used >= self.limit:
            self.truncated = True
            return False
        self.used += 1
        return True


def _safe_lstat(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except _STAT_ERRORS:
        return None


def _safe_stat(path: Path) -> os.stat_result | None:
    try:
        return path.stat()
    except _STAT_ERRORS:
        return None


def safe_exists(path: Path) -> bool:
    return _safe_stat(path) is not None


def safe_is_dir(path: Path) -> bool:
    result = _safe_stat(path)
    return bool(result and stat.S_ISDIR(result.st_mode))


def safe_writable(path: Path) -> bool:
    try:
        return os.access(path, os.W_OK)
    except _STAT_ERRORS:
        return False


def _safe_resolve(path: Path) -> Path | None:
    try:
        return path.resolve()
    except _STAT_ERRORS:
        return None


def _contained(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _resolve_roots(
    root: Path,
    extra: Iterable[str | Path] | None = None,
) -> tuple[Path, ...]:
    roots: list[Path] = []
    for raw in (root, *(extra or ())):
        try:
            candidate = Path(raw)
        except (TypeError, ValueError):
            continue
        resolved = _safe_resolve(candidate)
        if resolved is not None and resolved not in roots:
            roots.append(resolved)
    return tuple(roots)


def _is_authorized(path: Path, roots: Sequence[Path]) -> bool:
    resolved = _safe_resolve(path)
    if resolved is None:
        return False
    return any(_contained(resolved, root) for root in roots)


def is_known_folder(value: Any) -> bool:
    return isinstance(value, str) and value in KNOWN_FOLDERS


def validate_folder_name(value: Any) -> str | None:
    """Return a canonical known model-folder component, or None for the root."""
    if value is None:
        return None
    if not is_known_folder(value):
        raise ValueError("folder must be one of: " + ", ".join(KNOWN_FOLDERS))
    return value


def _normalize_relative(value: Any) -> str:
    text = str(value).strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text


def _is_partial(name: str) -> bool:
    return name.lower().endswith(PARTIAL_SUFFIXES)


def _is_slow_path(path: Path) -> bool:
    text = str(path).replace("\\", "/").lower()
    return any(text == prefix or text.startswith(prefix + "/") for prefix in SLOW_MOUNT_PREFIXES)


def _profile_fields(profile: Any) -> dict[str, Any]:
    if isinstance(profile, Mapping):
        profile_id = str(profile.get("id") or "")
        name = str(profile.get("name") or profile_id)
        kind = str(profile.get("kind") or "image")
        requires = [
            str(item) for item in (profile.get("requires_models") or []) if isinstance(item, str)
        ]
        enabled = bool(profile.get("enabled", True))
    else:
        profile_id = str(getattr(profile, "id", "") or "")
        name = str(getattr(profile, "name", "") or profile_id)
        kind = str(getattr(profile, "kind", "") or "image")
        requires: list[str] = []
        requirements_fn = getattr(profile, "requirements_for_engine", None)
        if callable(requirements_fn):
            try:
                requirements = list(requirements_fn() or ())
            except Exception:
                requirements = []
            requires = [
                str(item) for item in requirements if isinstance(item, str)
            ]
        options_fn = getattr(profile, "model_options_for_engine", None)
        if callable(options_fn):
            try:
                for option in options_fn() or ():
                    if isinstance(option, Mapping):
                        for item in option.get("requires_models") or ():
                            text = str(item)
                            if text and text not in requires:
                                requires.append(text)
            except Exception:
                pass
        if not requires:
            requires = [
                str(item)
                for item in (getattr(profile, "requires_models", ()) or ())
                if isinstance(item, str)
            ]
        enabled = bool(getattr(profile, "enabled", True))
    return {
        "id": profile_id,
        "name": name,
        "kind": kind,
        "requires_models": requires,
        "enabled": enabled,
    }


def _configured_folder_names(
    root: Path,
    warnings: list[dict[str, Any]],
    budget: _EnumerationBudget,
) -> list[str]:
    names = list(KNOWN_FOLDERS)
    if not safe_is_dir(root):
        return names
    discovered: list[str] = []
    try:
        with os.scandir(root) as iterator:
            for entry in iterator:
                if not budget.take():
                    break
                if entry.name in names or entry.name in discovered or entry.name in INTERNAL_DIRS:
                    continue
                if safe_is_dir(Path(entry.path)):
                    discovered.append(entry.name)
    except _STAT_ERRORS:
        warnings.append(
            {
                "code": "folder_unavailable",
                "message": "The models folder could not be read.",
                "path": str(root),
            }
        )
        return names
    names.extend(sorted(discovered))
    return names


def _add_folder(
    records: list[dict[str, Any]],
    index: dict[str, dict[str, Any]],
    *,
    name: str,
    path: Path,
    source: str,
    authority: str,
) -> dict[str, Any]:
    key = os.path.normpath(str(path))
    existing = index.get(key)
    if existing is not None:
        if source not in existing["sources"]:
            existing["sources"].append(source)
        if authority == "verified_local":
            existing["authority"] = "verified_local"
        return existing
    entry = {
        "name": name,
        "path": str(path),
        "sources": [source],
        "authority": authority,
        "exists": False,
        "writable": False,
        "file_count": 0,
        "truncated": False,
    }
    index[key] = entry
    records.append(entry)
    return entry


def _source_metadata(entry: Mapping[str, Any]) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    if entry.get("source_id"):
        metadata["source_id"] = entry["source_id"]
    if entry.get("origin"):
        metadata["origin"] = entry["origin"]
    if entry.get("mode"):
        metadata["mode"] = entry["mode"]
    return metadata


def _scan_folder(
    entry: dict[str, Any],
    *,
    referenced_by: Mapping[str, Sequence[str]],
    files: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
    max_files: int,
    budget: _EnumerationBudget,
    max_depth: int,
    authorized_roots: Sequence[Path],
) -> bool:
    """Scan one verified folder recursively. Return True when a global limit stopped it."""
    path = Path(entry["path"])
    source = (
        str(entry.get("_record_source"))
        if entry.get("_record_source")
        else ("configured" if "configured" in entry["sources"] else "reported")
    )
    strict_descendants = "configured" not in entry["sources"]
    allowed_roots = tuple(entry.get("_allowed_roots") or authorized_roots)
    if not path.is_absolute() and source == "reported":
        warnings.append(
            {
                "code": "folder_unavailable",
                "message": "The reported folder is not an absolute local path.",
                "path": entry["path"],
            }
        )
        entry["exists"] = None
        entry["writable"] = None
        entry["file_count"] = None
        entry["truncated"] = False
        return False
    if entry.get("authority") != "verified_local":
        # Reported folders outside authorized roots stay display-only: never
        # stat, list or follow them.
        entry["exists"] = None
        entry["writable"] = None
        entry["file_count"] = None
        entry["truncated"] = False
        return False
    entry["exists"] = safe_is_dir(path)
    entry["writable"] = (
        False
        if entry.get("read_only")
        else (safe_writable(path) if entry["exists"] else False)
    )
    if not entry["exists"]:
        info = _safe_lstat(path)
        if info is not None and stat.S_ISLNK(info.st_mode):
            warnings.append(
                {
                    "code": "broken_symlink",
                    "message": "A symlink is broken or loops.",
                    "path": entry["path"],
                }
            )
        entry["file_count"] = 0
        entry["truncated"] = False
        return False

    folder_truncated = False
    stop_inventory = False
    count = 0
    visited_dirs: set[tuple[int, int]] = set()
    stack: list[tuple[Path, str, int]] = [(path, entry["name"], 0)]

    while stack and not stop_inventory:
        dir_path, rel_prefix, depth = stack.pop()
        if strict_descendants:
            resolved_dir = _safe_resolve(dir_path)
            if resolved_dir is None:
                warnings.append(
                    {
                        "code": "folder_unavailable",
                        "message": "A reported folder target could not be resolved; it was not followed.",
                        "path": str(dir_path) if depth == 0 else rel_prefix,
                    }
                )
                continue
            if not any(_contained(resolved_dir, root) for root in allowed_roots):
                warnings.append(
                    {
                        "code": "symlink_outside_authority",
                        "message": "A symlink inside a reported folder points outside the authorized roots; it was not followed.",
                        "path": rel_prefix,
                    }
                )
                continue
        dir_stat = _safe_stat(dir_path)
        if dir_stat is None:
            warnings.append(
                {
                    "code": "folder_unavailable",
                    "message": "The folder could not be read.",
                    "path": str(dir_path) if depth == 0 else rel_prefix,
                }
            )
            continue
        if not stat.S_ISDIR(dir_stat.st_mode):
            continue
        identity = (int(dir_stat.st_dev), int(dir_stat.st_ino))
        if identity in visited_dirs:
            warnings.append(
                {
                    "code": "symlink_loop",
                    "message": "A directory symlink loops or repeats an already scanned folder.",
                    "path": rel_prefix,
                }
            )
            continue
        visited_dirs.add(identity)
        try:
            with os.scandir(dir_path) as iterator:
                for dirent in iterator:
                    if not budget.take():
                        folder_truncated = True
                        stop_inventory = True
                        break
                    if len(files) >= max_files:
                        folder_truncated = True
                        stop_inventory = True
                        break
                    relative_path = _normalize_relative(f"{rel_prefix}/{dirent.name}")
                    file_path = Path(dirent.path)
                    info = _safe_lstat(file_path)
                    if info is None:
                        warnings.append(
                            {
                                "code": "folder_unavailable",
                                "message": "An entry could not be read.",
                                "path": relative_path,
                            }
                        )
                        continue
                    is_link = stat.S_ISLNK(info.st_mode)
                    if is_link and strict_descendants:
                        resolved_target = _safe_resolve(file_path)
                        if resolved_target is None:
                            warnings.append(
                                {
                                    "code": "folder_unavailable",
                                    "message": "A reported target could not be resolved; it was not followed.",
                                    "path": relative_path,
                                }
                            )
                            continue
                        if not any(_contained(resolved_target, root) for root in allowed_roots):
                            warnings.append(
                                {
                                    "code": "symlink_outside_authority",
                                    "message": "A symlink inside a reported folder points outside the authorized roots; it was not followed.",
                                    "path": relative_path,
                                }
                            )
                            continue
                    target = _safe_stat(file_path) if is_link else info
                    partial = _is_partial(dirent.name)
                    refs = sorted(set(referenced_by.get(relative_path, ())))
                    if target is None:
                        if is_link:
                            files.append(
                                {
                                    "folder": entry["name"],
                                    "name": dirent.name,
                                    "relative_path": relative_path,
                                    "path": str(file_path),
                                    "source": source,
                                    "size_bytes": 0,
                                    "mtime": int(info.st_mtime),
                                    "referenced_by": refs,
                                    "orphan": not refs,
                                    "partial": partial,
                                    "broken_symlink": True,
                                    **_source_metadata(entry),
                                    "_folder_path": os.path.normpath(entry["path"]),
                                }
                            )
                            count += 1
                            warnings.append(
                                {
                                    "code": "broken_symlink",
                                    "message": "A symlink is broken or loops.",
                                    "path": relative_path,
                                }
                            )
                        else:
                            warnings.append(
                                {
                                    "code": "folder_unavailable",
                                    "message": "An entry could not be read.",
                                    "path": relative_path,
                                }
                            )
                        continue
                    if stat.S_ISDIR(target.st_mode):
                        if dirent.name in INTERNAL_DIRS:
                            continue
                        if depth + 1 > max_depth:
                            folder_truncated = True
                            continue
                        stack.append((file_path, relative_path, depth + 1))
                        continue
                    if not stat.S_ISREG(target.st_mode):
                        continue
                    files.append(
                        {
                            "folder": entry["name"],
                            "name": dirent.name,
                            "relative_path": relative_path,
                            "path": str(file_path),
                            "source": source,
                            "size_bytes": int(target.st_size),
                            "mtime": int(target.st_mtime),
                            "referenced_by": refs,
                            "orphan": not refs,
                            "partial": partial,
                            "broken_symlink": False,
                            **_source_metadata(entry),
                            "_folder_path": os.path.normpath(entry["path"]),
                        }
                    )
                    count += 1
                    if partial:
                        warnings.append(
                            {
                                "code": "partial_file",
                                "message": "A partial download file is present.",
                                "path": relative_path,
                            }
                        )
        except _STAT_ERRORS:
            warnings.append(
                {
                    "code": "folder_unavailable",
                    "message": "The folder could not be read.",
                    "path": str(dir_path) if depth == 0 else rel_prefix,
                }
            )
            continue
    entry["file_count"] = count
    entry["truncated"] = folder_truncated
    return stop_inventory


def _near_miss_suggestion(expected: str, reason: str) -> str:
    if reason == "wrong_folder":
        return f"Move or symlink it to models/{expected}."
    if reason == "case_mismatch":
        return f"Rename it to match models/{expected}."
    if reason == "extension_mismatch":
        return f"Check the file extension; the profile expects models/{expected}."
    return f"Check whether this is the file for models/{expected}."


def _near_misses(
    missing_requirements: Iterable[str],
    files: Sequence[Mapping[str, Any]],
    *,
    limit: int = MAX_NEAR_MISSES,
) -> list[dict[str, Any]]:
    unmatched = [
        item
        for item in files
        if item.get("orphan") and not item.get("partial") and not item.get("broken_symlink")
    ]
    results: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for expected in sorted(set(missing_requirements)):
        expected_path = PurePosixPath(expected)
        expected_folder = str(expected_path.parent) if str(expected_path.parent) != "." else ""
        expected_name = expected_path.name
        expected_stem = expected_path.stem.lower()
        expected_suffix = expected_path.suffix.lower()
        candidates: list[tuple[int, str, str, str]] = []
        for item in unmatched:
            found = str(item.get("relative_path") or "")
            if not found or found == expected:
                continue
            found_relative = str(item.get("relative_path") or "")
            found_parent = (
                PurePosixPath(found_relative).parent
                if found_relative
                else PurePosixPath(str(item.get("folder") or ""))
            )
            found_folder = "" if str(found_parent) == "." else str(found_parent)
            found_name = str(item.get("name") or "")
            found_stem = PurePosixPath(found_name).stem.lower()
            found_suffix = PurePosixPath(found_name).suffix.lower()
            reason = None
            if found_name == expected_name and found_folder != expected_folder:
                reason = "wrong_folder"
            elif found_name.lower() == expected_name.lower() and found_name != expected_name:
                reason = "wrong_folder" if found_folder != expected_folder else "case_mismatch"
            elif (
                found_folder == expected_folder
                and found_stem == expected_stem
                and found_suffix != expected_suffix
            ):
                reason = "extension_mismatch"
            else:
                name_ratio = difflib.SequenceMatcher(
                    None,
                    expected_name.lower(),
                    found_name.lower(),
                ).ratio()
                stem_ratio = difflib.SequenceMatcher(
                    None,
                    expected_stem,
                    found_stem,
                ).ratio()
                if max(name_ratio, stem_ratio) >= 0.78:
                    reason = "similar_name"
            if reason is None:
                continue
            priority = {
                "wrong_folder": 0,
                "case_mismatch": 1,
                "extension_mismatch": 2,
                "similar_name": 3,
            }[reason]
            candidates.append((priority, found, reason, str(item.get("name") or "")))
        for _priority, found, reason, _name in sorted(candidates)[:3]:
            key = (expected, found, reason)
            if key in seen:
                continue
            seen.add(key)
            results.append(
                {
                    "expected": expected,
                    "found": found,
                    "reason": reason,
                    "suggestion": _near_miss_suggestion(expected, reason),
                }
            )
            if len(results) >= limit:
                return results
    return results


def _dedupe_warnings(warnings: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    unique: dict[tuple[str, str, str], dict[str, Any]] = {}
    for warning in warnings:
        code = str(warning.get("code") or "")
        message = str(warning.get("message") or "")
        path = str(warning.get("path") or "")
        unique[(code, path, message)] = {
            "code": code,
            "message": message,
            "path": path,
        }
    return [unique[key] for key in sorted(unique)]


def _operations_summary(operations: Iterable[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for operation in list(operations or [])[:MAX_OPERATIONS]:
        if not isinstance(operation, Mapping):
            continue
        result.append(
            {
                key: operation.get(key)
                for key in (
                    "operation_id",
                    "kind",
                    "variant_id",
                    "state",
                    "action",
                    "error_code",
                    "error_message",
                )
            }
        )
    return result


def build_inventory(
    *,
    profiles: Iterable[Any],
    models_root: Path,
    reported_folders: Mapping[str, Sequence[str | Path]] | None = None,
    reported_authority: str = "unknown",
    authorized_roots: Iterable[str | Path] | None = None,
    extra_sources: Sequence[Mapping[str, Any]] = (),
    profile_missing: Mapping[str, Sequence[str]] | None = None,
    operations: Iterable[Mapping[str, Any]] | None = None,
    max_files: int = MAX_FILES,
    max_folders: int = MAX_FOLDERS,
    max_entries: int = MAX_ENTRIES,
    max_depth: int = MAX_DEPTH,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Build the bounded, read-only model inventory snapshot."""
    del reported_authority  # per-folder authorization is checked against resolved roots
    root = Path(models_root)
    file_cap = max(1, int(max_files))
    folder_cap = max(1, int(max_folders))
    entry_cap = max(1, int(max_entries))
    depth_cap = max(0, int(max_depth))
    budget = _EnumerationBudget(entry_cap)
    authorized = _resolve_roots(root, authorized_roots)
    warnings: list[dict[str, Any]] = []

    root_exists = safe_is_dir(root)
    root_writable = safe_writable(root) if root_exists else False
    if not root_exists:
        warnings.append(
            {
                "code": "models_root_missing",
                "message": "The configured models folder does not exist.",
                "path": str(root),
            }
        )
    elif not root_writable:
        warnings.append(
            {
                "code": "models_root_not_writable",
                "message": "The configured models folder is not writable.",
                "path": str(root),
            }
        )
    if _is_slow_path(root):
        warnings.append(
            {
                "code": "slow_mount",
                "message": "The models folder is on a slow Windows mount; keep models on the ext4 model disk.",
                "path": str(root),
            }
        )

    profiles_out: list[dict[str, Any]] = []
    referenced_by: dict[str, list[str]] = {}
    missing_requirements: list[str] = []
    for profile in profiles:
        fields = _profile_fields(profile)
        profile_id = fields["id"]
        if not profile_id:
            continue
        requires = fields["requires_models"]
        if profile_missing is not None and profile_id in profile_missing:
            missing = list(profile_missing.get(profile_id) or ())
        else:
            missing = [
                requirement
                for requirement in requires
                if not safe_exists(root / requirement)
            ]
        available = fields["enabled"] and not missing
        profiles_out.append(
            {
                "id": profile_id,
                "name": fields["name"],
                "kind": fields["kind"],
                "available": available,
                "requires_models": list(requires),
                "missing_models": missing,
            }
        )
        for requirement in requires:
            normalized = _normalize_relative(requirement)
            referenced_by.setdefault(normalized, []).append(profile_id)
        missing_requirements.extend(_normalize_relative(item) for item in missing)

    records: list[dict[str, Any]] = []
    index: dict[str, dict[str, Any]] = {}
    for name in _configured_folder_names(root, warnings, budget):
        _add_folder(
            records,
            index,
            name=name,
            path=root / name,
            source="configured",
            authority="verified_local",
        )

    sources_summary: list[dict[str, Any]] = []
    for raw_source in extra_sources:
        if not isinstance(raw_source, Mapping):
            continue
        source_id = str(raw_source.get("id") or "")
        source_path = str(raw_source.get("path") or "")
        if not source_id or not source_path:
            continue
        source_categories = raw_source.get("categories")
        source_root = _safe_resolve(Path(source_path))
        sources_summary.append(
            {
                "id": source_id,
                "path": source_path,
                "mode": "read_only",
                **{
                    key: raw_source.get(key)
                    for key in (
                        "origin",
                        "status",
                        "visibility",
                        "visible",
                        "visible_categories",
                        "read_only",
                        "created_at",
                        "warnings",
                    )
                    if key in raw_source
                },
            }
        )
        if source_root is None or not isinstance(source_categories, Mapping):
            continue
        for category_name, category_value in source_categories.items():
            if not isinstance(category_name, str) or not isinstance(category_value, str):
                continue
            category_path = Path(category_value)
            entry = _add_folder(
                records,
                index,
                name=category_name,
                path=category_path,
                source="source",
                authority="verified_local",
            )
            entry.update(
                {
                    "source_id": source_id,
                    "origin": str(raw_source.get("origin") or "manual"),
                    "mode": "read_only",
                    "read_only": True,
                    "_record_source": "source",
                    "_allowed_roots": (source_root,),
                }
            )

    warned_reported: set[str] = set()
    for name in sorted(reported_folders or {}):
        if name in NON_MODEL_FOLDERS:
            continue
        values = reported_folders.get(name) or ()
        if isinstance(values, (str, Path)):
            values = [values]
        for raw in values:
            if not isinstance(raw, (str, Path)) or not str(raw).strip():
                continue
            path = Path(str(raw))
            verified = path.is_absolute() and _is_authorized(path, authorized)
            entry = _add_folder(
                records,
                index,
                name=str(name),
                path=path,
                source="reported",
                authority="verified_local" if verified else "unknown",
            )
            key = os.path.normpath(str(path))
            if entry["authority"] != "verified_local" and key not in warned_reported:
                warned_reported.add(key)
                warnings.append(
                    {
                        "code": "reported_folder_unverified",
                        "message": "ComfyUI reported a folder Kiyora cannot verify as local; it is shown for context only.",
                        "path": str(path),
                    }
                )
            if _is_slow_path(path):
                warnings.append(
                    {
                        "code": "slow_mount",
                        "message": "The models folder is on a slow Windows mount; keep models on the ext4 model disk.",
                        "path": str(path),
                    }
                )

    truncated = budget.truncated
    if len(records) > folder_cap:
        records = records[:folder_cap]
        truncated = True

    files: list[dict[str, Any]] = []
    for entry in records:
        if len(files) >= file_cap:
            truncated = True
            break
        stop_inventory = _scan_folder(
            entry,
            referenced_by=referenced_by,
            files=files,
            warnings=warnings,
            max_files=file_cap,
            budget=budget,
            max_depth=depth_cap,
            authorized_roots=authorized,
        )
        if entry["truncated"]:
            truncated = True
        if stop_inventory:
            truncated = True
            break
    if budget.truncated:
        truncated = True

    # Exact manifest requirements under the configured root are always visible
    # even if bounded traversal could not reach them (deep nesting, symlink
    # loop or a tight cap). Operator-configured folders may intentionally
    # symlink to external model storage, so the manifest path is validated
    # lexically rather than resolving inside the configured root. When
    # discovery filled the cap, distinct configured requirement files replace
    # reported, duplicate or unreferenced entries so they stay prioritized
    # within the cap.
    configured_requirement_paths: set[str] = set()
    requirement_targets: dict[str, tuple[Path, os.stat_result]] = {}
    for requirement in sorted(referenced_by):
        if not requirement:
            continue
        requirement_path = PurePosixPath(requirement)
        if (
            requirement_path.is_absolute()
            or not requirement_path.parts
            or ".." in requirement_path.parts
        ):
            continue
        candidate = root / requirement
        target = _safe_stat(candidate)
        if target is None or not stat.S_ISREG(target.st_mode):
            continue
        configured_requirement_paths.add(os.path.normpath(str(candidate)))
        requirement_targets[requirement] = (candidate, target)

    def _is_configured_requirement(item: Mapping[str, Any]) -> bool:
        return (
            item.get("source") == "configured"
            and os.path.normpath(str(item.get("path") or "")) in configured_requirement_paths
        )

    for requirement in sorted(requirement_targets):
        if "/" not in requirement:
            continue
        candidate, target = requirement_targets[requirement]
        candidate_key = os.path.normpath(str(candidate))
        if any(
            item.get("source") == "configured"
            and os.path.normpath(str(item.get("path") or "")) == candidate_key
            for item in files
        ):
            continue
        if len(files) >= file_cap:
            replace_index = next(
                (
                    index
                    for index in range(len(files) - 1, -1, -1)
                    if not _is_configured_requirement(files[index])
                ),
                None,
            )
            if replace_index is None:
                truncated = True
                break
            files.pop(replace_index)
            truncated = True
        partial = _is_partial(candidate.name)
        refs = sorted(set(referenced_by.get(requirement, ())))
        files.append(
            {
                "folder": requirement.split("/", 1)[0],
                "name": candidate.name,
                "relative_path": requirement,
                "path": str(candidate),
                "source": "configured",
                "size_bytes": int(target.st_size),
                "mtime": int(target.st_mtime),
                "referenced_by": refs,
                "orphan": not refs,
                "partial": partial,
                "broken_symlink": False,
                "_folder_path": os.path.normpath(str(root / requirement.split("/", 1)[0])),
            }
        )
        if partial:
            warnings.append(
                {
                    "code": "partial_file",
                    "message": "A partial download file is present.",
                    "path": requirement,
                }
            )

    folder_counts: dict[str, int] = {}
    for item in files:
        folder_path = item.pop("_folder_path", None)
        if folder_path is None:
            folder_path = str(item.get("folder") or "")
        folder_counts[folder_path] = folder_counts.get(folder_path, 0) + 1
    for entry in records:
        if entry.get("authority") == "verified_local" and entry.get("exists") is not False:
            entry_key = os.path.normpath(str(entry.get("path") or ""))
            entry["file_count"] = folder_counts.get(entry_key, 0)

    folder_order = {entry["name"]: position for position, entry in enumerate(records)}
    files.sort(
        key=lambda item: (
            folder_order.get(str(item.get("folder") or ""), len(records)),
            str(item.get("relative_path") or ""),
            str(item.get("path") or ""),
        )
    )
    near_misses = _near_misses(missing_requirements, files)
    if truncated:
        warnings.append(
            {
                "code": "inventory_truncated",
                "message": "The model inventory was truncated at the configured search limits.",
                "path": str(root),
            }
        )

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "models_root": {
            "path": str(root),
            "exists": root_exists,
            "writable": root_writable,
            "source": "configured",
        },
        "folders": records,
        "sources": sources_summary,
        "profiles": profiles_out,
        "files": files,
        "near_misses": near_misses,
        "warnings": _dedupe_warnings(warnings),
        "operations": _operations_summary(operations),
        "limits": {
            "max_files": file_cap,
            "max_folders": folder_cap,
            "max_entries": entry_cap,
            "truncated": truncated,
        },
    }


def chat_models_snapshot(
    inventory: Mapping[str, Any],
    *,
    max_files: int | None = None,
    max_warnings: int = 50,
    max_near_misses: int = 20,
) -> dict[str, Any]:
    """Compact the inventory for the per-turn chat snapshots."""
    root = inventory.get("models_root") or {}
    folders = inventory.get("folders") or []
    profiles = inventory.get("profiles") or []
    all_files = list(inventory.get("files") or [])
    all_near_misses = list(inventory.get("near_misses") or [])
    all_warnings = list(inventory.get("warnings") or [])
    files = all_files if max_files is None else all_files[: max(0, max_files)]
    near_misses = all_near_misses[: max(0, max_near_misses)]
    warnings = all_warnings[: max(0, max_warnings)]
    limits = inventory.get("limits") or {}
    truncated = (
        bool(limits.get("truncated"))
        or len(files) < len(all_files)
        or (len(near_misses) < len(all_near_misses))
        or len(warnings) < len(all_warnings)
    )
    return {
        "models_root": {key: root.get(key) for key in ("path", "exists", "writable")},
        "folders": [
            {key: folder.get(key) for key in ("name", "path", "sources", "authority", "file_count")}
            for folder in folders[:MAX_FOLDERS]
        ],
        "missing": [
            {
                "profile_id": profile.get("id"),
                "paths": list(profile.get("missing_models") or []),
            }
            for profile in profiles
            if profile.get("missing_models")
        ],
        "warnings": [
            {key: warning.get(key) for key in ("code", "message", "path")} for warning in warnings
        ],
        "inventory": {
            "files": [
                {
                    key: item.get(key)
                    for key in (
                        "relative_path",
                        "size_bytes",
                        "referenced_by",
                        "orphan",
                        "partial",
                    )
                }
                for item in files
            ],
            "near_misses": [dict(item) for item in near_misses],
            "truncated": truncated,
        },
        "operations": [dict(item) for item in (inventory.get("operations") or [])[:MAX_OPERATIONS]],
    }


def empty_chat_models_snapshot(models_root: Path) -> dict[str, Any]:
    root = Path(models_root)
    exists = safe_is_dir(root)
    return {
        "models_root": {
            "path": str(root),
            "exists": exists,
            "writable": safe_writable(root) if exists else False,
        },
        "folders": [],
        "missing": [],
        "warnings": [],
        "inventory": {
            "files": [],
            "near_misses": [],
            "truncated": False,
        },
        "operations": [],
    }


FULL_SCAN_PAGE_SIZE = 500
MAX_RETAINED_SCANS = 2


@dataclass
class InventoryScanState:
    id: str
    state: str = "running"
    started_at: str = ""
    finished_at: str | None = None
    total_files: int = 0
    scanned_entries: int = 0
    error: str | None = None
    files: list[dict[str, Any]] = field(default_factory=list)
    folders: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    near_misses: list[dict[str, Any]] = field(default_factory=list)
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)
    thread: threading.Thread | None = field(default=None, repr=False)

    def public(self) -> dict[str, Any]:
        return {
            "scan_id": self.id,
            "state": self.state,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "total_files": self.total_files,
            "scanned_entries": self.scanned_entries,
            "error": self.error,
            "complete": self.state == "complete",
            "cancelled": self.state == "cancelled",
        }


_SCANS_LOCK = threading.RLock()
_SCANS: dict[str, InventoryScanState] = {}
_LATEST_SCAN_ID: str | None = None


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _full_scan_entries(
    root: Path,
    extra_sources: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    entries: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    if safe_is_dir(root):
        try:
            with os.scandir(root) as iterator:
                names = sorted(
                    dirent.name
                    for dirent in iterator
                    if dirent.name not in INTERNAL_DIRS and safe_is_dir(Path(dirent.path))
                )
        except _STAT_ERRORS:
            names = []
            warnings.append(
                {
                    "code": "folder_unavailable",
                    "message": "The models folder could not be read.",
                    "path": str(root),
                }
            )
        for name in names:
            entries.append(
                {
                    "name": name,
                    "path": root / name,
                    "root": root,
                    "strict": False,
                    "source": "configured",
                    "record_source": "configured",
                    "read_only": False,
                }
            )
    for raw_source in extra_sources:
        if not isinstance(raw_source, Mapping):
            continue
        source_id = str(raw_source.get("id") or "")
        source_path = str(raw_source.get("path") or "")
        source_root = _safe_resolve(Path(source_path)) if source_path else None
        categories = raw_source.get("categories")
        if source_root is None or not isinstance(categories, Mapping):
            continue
        for name in sorted(categories):
            category_value = categories.get(name)
            if not isinstance(name, str) or not isinstance(category_value, str):
                continue
            if Path(category_value).name in INTERNAL_DIRS:
                continue
            entries.append(
                {
                    "name": name,
                    "path": Path(category_value),
                    "root": source_root,
                    "strict": True,
                    "source": "source",
                    "record_source": "source",
                    "read_only": True,
                    "source_id": source_id,
                    "origin": str(raw_source.get("origin") or "manual"),
                    "mode": "read_only",
                }
            )
    return entries, warnings


def _scan_full_entry(
    entry: dict[str, Any],
    *,
    referenced_by: Mapping[str, Sequence[str]],
    warnings: list[dict[str, Any]],
    cancel_event: threading.Event,
    progress: Any | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any], bool, int]:
    """Scan one approved folder recursively without a global file/depth cap.

    Returns (files, folder_record, cancelled, visited_entries).
    """
    path = Path(entry["path"])
    metadata = _source_metadata(entry)
    exists = safe_is_dir(path)
    folder = {
        "name": entry["name"],
        "path": str(path),
        "sources": [entry["source"]],
        "authority": "verified_local",
        "exists": exists,
        "writable": bool(exists and not entry.get("read_only") and safe_writable(path)),
        "file_count": 0,
        "truncated": False,
        **metadata,
    }
    if not folder["exists"]:
        if _safe_lstat(path) is not None and path.is_symlink():
            warnings.append(
                {
                    "code": "broken_symlink",
                    "message": "A symlink is broken or loops.",
                    "path": str(path),
                }
            )
        return [], folder, False, 0
    strict = bool(entry.get("strict"))
    allowed_root = Path(entry["root"])
    source = str(entry["source"])
    files: list[dict[str, Any]] = []
    visited_dirs: set[tuple[int, int]] = set()
    stack: list[tuple[Path, str]] = [(path, str(entry["name"]))]
    visited = 0
    cancelled = False
    while stack and not cancelled:
        if cancel_event.is_set():
            cancelled = True
            break
        dir_path, rel_prefix = stack.pop()
        if strict:
            resolved_dir = _safe_resolve(dir_path)
            if resolved_dir is None or not _contained(resolved_dir, allowed_root):
                warnings.append(
                    {
                        "code": "symlink_outside_authority",
                        "message": "A symlink inside a read-only source points outside the source root; it was not followed.",
                        "path": rel_prefix,
                    }
                )
                continue
        info = _safe_stat(dir_path)
        if info is None or not stat.S_ISDIR(info.st_mode):
            warnings.append(
                {
                    "code": "folder_unavailable",
                    "message": "The folder could not be read.",
                    "path": rel_prefix,
                }
            )
            continue
        identity = (int(info.st_dev), int(info.st_ino))
        if identity in visited_dirs:
            warnings.append(
                {
                    "code": "symlink_loop",
                    "message": "A directory symlink loops or repeats an already scanned folder.",
                    "path": rel_prefix,
                }
            )
            continue
        visited_dirs.add(identity)
        try:
            with os.scandir(dir_path) as iterator:
                for dirent in iterator:
                    if cancel_event.is_set():
                        cancelled = True
                        break
                    visited += 1
                    if progress is not None:
                        progress(visited)
                    relative_path = _normalize_relative(f"{rel_prefix}/{dirent.name}")
                    file_path = Path(dirent.path)
                    local_info = _safe_lstat(file_path)
                    if local_info is None:
                        warnings.append(
                            {
                                "code": "folder_unavailable",
                                "message": "An entry could not be read.",
                                "path": relative_path,
                            }
                        )
                        continue
                    is_link = stat.S_ISLNK(local_info.st_mode)
                    if is_link and strict:
                        resolved_target = _safe_resolve(file_path)
                        if resolved_target is None or not _contained(resolved_target, allowed_root):
                            warnings.append(
                                {
                                    "code": "symlink_outside_authority",
                                    "message": "A symlink inside a read-only source points outside the source root; it was not followed.",
                                    "path": relative_path,
                                }
                            )
                            continue
                    target = _safe_stat(file_path) if is_link else local_info
                    partial = _is_partial(dirent.name)
                    refs = sorted(set(referenced_by.get(relative_path, ())))
                    if target is None:
                        if is_link:
                            files.append(
                                {
                                    "folder": entry["name"],
                                    "name": dirent.name,
                                    "relative_path": relative_path,
                                    "path": str(file_path),
                                    "source": source,
                                    "size_bytes": 0,
                                    "mtime": int(local_info.st_mtime),
                                    "referenced_by": refs,
                                    "orphan": not refs,
                                    "partial": partial,
                                    "broken_symlink": True,
                                    **metadata,
                                    "_folder_path": os.path.normpath(str(path)),
                                }
                            )
                            folder["file_count"] += 1
                            warnings.append(
                                {
                                    "code": "broken_symlink",
                                    "message": "A symlink is broken or loops.",
                                    "path": relative_path,
                                }
                            )
                        else:
                            warnings.append(
                                {
                                    "code": "folder_unavailable",
                                    "message": "An entry could not be read.",
                                    "path": relative_path,
                                }
                            )
                        continue
                    if stat.S_ISDIR(target.st_mode):
                        if dirent.name in INTERNAL_DIRS:
                            continue
                        stack.append((file_path, relative_path))
                        continue
                    if not stat.S_ISREG(target.st_mode):
                        continue
                    files.append(
                        {
                            "folder": entry["name"],
                            "name": dirent.name,
                            "relative_path": relative_path,
                            "path": str(file_path),
                            "source": source,
                            "size_bytes": int(target.st_size),
                            "mtime": int(target.st_mtime),
                            "referenced_by": refs,
                            "orphan": not refs,
                            "partial": partial,
                            "broken_symlink": False,
                            **metadata,
                            "_folder_path": os.path.normpath(str(path)),
                        }
                    )
                    folder["file_count"] += 1
                    if partial:
                        warnings.append(
                            {
                                "code": "partial_file",
                                "message": "A partial download file is present.",
                                "path": relative_path,
                            }
                        )
        except _STAT_ERRORS:
            warnings.append(
                {
                    "code": "folder_unavailable",
                    "message": "The folder could not be read.",
                    "path": rel_prefix,
                }
            )
    return files, folder, cancelled, visited


def _annotate_file_visibility(
    files: list[dict[str, Any]],
    *,
    models_root: Path,
    extra_sources: Sequence[Mapping[str, Any]],
    evidence: Any | None,
) -> None:
    """Mark full-listing files effective, shadowed or unknown per renderer order."""
    if evidence is None or getattr(evidence, "state", None) != "ok":
        for item in files:
            item["visibility"] = "unknown"
            item["effective"] = None
            item["shadowed"] = False
        return
    folders = getattr(evidence, "folders", {}) or {}
    approved_dirs: dict[str, dict[str, str]] = {}
    for category in folders:
        primary = _safe_resolve(Path(models_root) / str(category))
        if primary is not None:
            approved_dirs.setdefault(str(category), {})[str(primary)] = str(
                Path(models_root) / str(category)
            )
    for raw_source in extra_sources:
        if not isinstance(raw_source, Mapping):
            continue
        categories = raw_source.get("categories")
        if not isinstance(categories, Mapping):
            continue
        for category, raw_path in categories.items():
            if not isinstance(category, str) or not isinstance(raw_path, str):
                continue
            resolved = _safe_resolve(Path(raw_path))
            if resolved is not None:
                approved_dirs.setdefault(category, {})[str(resolved)] = raw_path
    file_lookup: dict[tuple[str, str], bool] = {}
    for item in files:
        if item.get("broken_symlink"):
            continue
        folder_path = os.path.normpath(str(item.get("_folder_path") or ""))
        relative = str(item.get("relative_path") or "")
        file_lookup[(folder_path, relative)] = True

    order_cache: dict[str, list[tuple[str | None, str | None]]] = {}
    for category, raw_dirs in folders.items():
        ordered: list[tuple[str | None, str | None]] = []
        for raw_dir in raw_dirs:
            if _is_slow_path(Path(str(raw_dir))):
                ordered.append((None, None))
                continue
            resolved = _safe_resolve(Path(str(raw_dir)))
            if resolved is None:
                ordered.append((None, None))
                continue
            approved = approved_dirs.get(str(category), {}).get(str(resolved))
            ordered.append((str(resolved), approved))
        order_cache[str(category)] = ordered

    for item in files:
        category = str(item.get("folder") or "")
        folder_path = os.path.normpath(str(item.get("_folder_path") or ""))
        ordered = order_cache.get(category, [])
        index = next(
            (
                position
                for position, (_resolved, approved) in enumerate(ordered)
                if approved is not None and os.path.normpath(approved) == folder_path
            ),
            None,
        )
        if index is None:
            item["visibility"] = "not_visible"
            item["effective"] = False
            item["shadowed"] = False
            continue
        state = "effective"
        shadowed = False
        effective = True
        relative = str(item.get("relative_path") or "")
        folder_prefix = category + "/"
        relative_inside = (
            relative[len(folder_prefix):]
            if category and relative.startswith(folder_prefix)
            else relative
        )
        for resolved_dir, approved in ordered[:index]:
            if approved is None:
                if resolved_dir is None:
                    state = "unresolved_shadow_risk"
                    effective = False
                    break
                contains = model_sources.contains_model_file(
                    Path(resolved_dir),
                    relative_inside,
                )
                if contains is None or contains:
                    state = "unresolved_shadow_risk"
                    effective = False
                    break
                continue
            if file_lookup.get((os.path.normpath(approved), relative)):
                state = "shadowed"
                shadowed = True
                effective = False
                break
        item["visibility"] = state
        item["effective"] = effective
        item["shadowed"] = shadowed


def _run_inventory_scan(
    scan: InventoryScanState,
    *,
    models_root: Path,
    extra_sources: Sequence[Mapping[str, Any]],
    profiles: Iterable[Any],
    evidence: Any | None,
    missing_requirements: Sequence[str],
) -> None:
    try:
        profile_list = list(profiles)
        referenced_by: dict[str, list[str]] = {}
        for profile in profile_list:
            fields = _profile_fields(profile)
            profile_id = fields["id"]
            if not profile_id:
                continue
            for requirement in fields["requires_models"]:
                normalized = _normalize_relative(requirement)
                referenced_by.setdefault(normalized, []).append(profile_id)
        entries, warnings = _full_scan_entries(Path(models_root), extra_sources)
        all_files: list[dict[str, Any]] = []
        folders: list[dict[str, Any]] = []
        scanned = 0
        cancelled = False
        for entry in entries:
            if scan.cancel_event.is_set():
                cancelled = True
                break
            files, folder, stopped, visited = _scan_full_entry(
                entry,
                referenced_by=referenced_by,
                warnings=warnings,
                cancel_event=scan.cancel_event,
                progress=None,
            )
            scanned += visited
            with _SCANS_LOCK:
                scan.scanned_entries = scanned
                scan.total_files = len(all_files) + len(files)
            if stopped:
                cancelled = True
                break
            all_files.extend(files)
            folders.append(folder)
        if cancelled or scan.cancel_event.is_set():
            return
        _annotate_file_visibility(
            all_files,
            models_root=Path(models_root),
            extra_sources=extra_sources,
            evidence=evidence,
        )
        folder_counts: dict[str, int] = {}
        for item in all_files:
            folder_path = os.path.normpath(str(item.get("_folder_path") or ""))
            folder_counts[folder_path] = folder_counts.get(folder_path, 0) + 1
        for folder in folders:
            folder_key = os.path.normpath(str(folder.get("path") or ""))
            folder["file_count"] = folder_counts.get(folder_key, folder.get("file_count", 0))
        for item in all_files:
            item.pop("_folder_path", None)
        folder_order = {folder["name"]: position for position, folder in enumerate(folders)}
        all_files.sort(
            key=lambda item: (
                folder_order.get(str(item.get("folder") or ""), len(folders)),
                str(item.get("relative_path") or ""),
                str(item.get("path") or ""),
            )
        )
        near_misses = _near_misses(
            (_normalize_relative(item) for item in missing_requirements),
            all_files,
        )
        with _SCANS_LOCK:
            if scan.cancel_event.is_set() or scan.state == "cancelled":
                return
            scan.files = all_files
            scan.folders = folders
            scan.warnings = _dedupe_warnings(warnings)
            scan.near_misses = near_misses
            scan.total_files = len(all_files)
            scan.scanned_entries = scanned
            scan.state = "complete"
            scan.finished_at = _now_iso()
    except Exception as exc:
        with _SCANS_LOCK:
            if scan.cancel_event.is_set() or scan.state == "cancelled":
                return
            scan.state = "failed"
            scan.error = str(exc)[:500]
            scan.finished_at = _now_iso()


def start_inventory_scan(
    *,
    models_root: Path,
    extra_sources: Sequence[Mapping[str, Any]],
    profiles: Iterable[Any],
    evidence: Any | None = None,
    missing_requirements: Sequence[str] = (),
) -> dict[str, Any]:
    scan = InventoryScanState(
        id=f"scan-{uuid.uuid4().hex[:12]}",
        started_at=_now_iso(),
    )
    with _SCANS_LOCK:
        for existing in _SCANS.values():
            if existing.state == "running":
                existing.cancel_event.set()
                existing.state = "cancelled"
                existing.finished_at = _now_iso()
                existing.files = []
                existing.folders = []
                existing.near_misses = []
                existing.total_files = 0
        _SCANS[scan.id] = scan
        global _LATEST_SCAN_ID
        _LATEST_SCAN_ID = scan.id
        while len(_SCANS) > MAX_RETAINED_SCANS:
            oldest = next(iter(_SCANS))
            if oldest == scan.id:
                break
            _SCANS.pop(oldest, None)
    thread = threading.Thread(
        target=_run_inventory_scan,
        kwargs={
            "scan": scan,
            "models_root": Path(models_root),
            "extra_sources": list(extra_sources),
            "profiles": list(profiles),
            "evidence": evidence,
            "missing_requirements": list(missing_requirements),
        },
        name=f"kiyora-model-scan-{scan.id}",
        daemon=True,
    )
    scan.thread = thread
    thread.start()
    return scan.public()


def get_inventory_scan(scan_id: str) -> dict[str, Any] | None:
    with _SCANS_LOCK:
        scan = _SCANS.get(scan_id)
        return scan.public() if scan is not None else None


def latest_inventory_scan() -> InventoryScanState | None:
    with _SCANS_LOCK:
        if _LATEST_SCAN_ID is None:
            return None
        return _SCANS.get(_LATEST_SCAN_ID)


def cancel_inventory_scan(scan_id: str) -> dict[str, Any] | None:
    with _SCANS_LOCK:
        scan = _SCANS.get(scan_id)
        if scan is None:
            return None
        if scan.state == "running":
            scan.cancel_event.set()
            scan.state = "cancelled"
            scan.finished_at = _now_iso()
            scan.files = []
            scan.folders = []
            scan.near_misses = []
            scan.total_files = 0
        return scan.public()


def invalidate_inventory_scans(*, cancel_running: bool = True) -> None:
    global _LATEST_SCAN_ID
    with _SCANS_LOCK:
        if cancel_running:
            for scan in _SCANS.values():
                if scan.state == "running":
                    scan.cancel_event.set()
                    scan.state = "cancelled"
                    scan.finished_at = _now_iso()
                    scan.files = []
                    scan.folders = []
                    scan.near_misses = []
                    scan.total_files = 0
        _LATEST_SCAN_ID = None
        _SCANS.clear()


def page_inventory_scan(
    scan_id: str,
    *,
    cursor: str | None = None,
    page_size: int = FULL_SCAN_PAGE_SIZE,
) -> dict[str, Any] | None:
    with _SCANS_LOCK:
        scan = _SCANS.get(scan_id)
        if scan is None or scan.state != "complete":
            return None
        try:
            offset = int(cursor) if cursor not in (None, "") else 0
        except (TypeError, ValueError) as exc:
            raise ValueError("Invalid inventory cursor") from exc
        if offset < 0:
            raise ValueError("Invalid inventory cursor")
        limit = max(1, int(page_size))
        page = [dict(item) for item in scan.files[offset : offset + limit]]
        next_offset = offset + len(page)
        next_cursor = str(next_offset) if next_offset < len(scan.files) else None
        return {
            "files": page,
            "next_cursor": next_cursor,
            "complete": next_cursor is None,
            "offset": offset,
            "page_size": limit,
            "total_files": len(scan.files),
            "scan": scan.public(),
            "folders": [dict(item) for item in scan.folders],
            "warnings": [dict(item) for item in scan.warnings],
            "near_misses": [dict(item) for item in scan.near_misses],
        }
