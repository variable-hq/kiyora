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
import time
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any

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
    source = "configured" if "configured" in entry["sources"] else "reported"
    strict_descendants = "configured" not in entry["sources"]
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
    entry["writable"] = safe_writable(path) if entry["exists"] else False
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
            if not any(_contained(resolved_dir, root) for root in authorized_roots):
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
                        if not any(_contained(resolved_target, root) for root in authorized_roots):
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
        missing = [requirement for requirement in requires if not safe_exists(root / requirement)]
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
