"""Studio asset transfer: reuse cast and references across projects.

Uploads are global rows, so copying between projects in this install only
re-points new cast rows and pins at the same files. A zip bundle carries the
same material to another install: a manifest plus the referenced media.
"""
from __future__ import annotations

import io
import json
import uuid
import zipfile
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import config, db, media

BUNDLE_FORMAT = "kiyora-studio-assets"
BUNDLE_VERSION = 1
MANIFEST = "manifest.json"
MAX_ENTRIES = 400
MAX_MANIFEST_BYTES = 1024 * 1024
LOOK_KEYS = ("negative", "prompt_suffix", "presets", "params", "loras", "lora_mode", "palette")
# Failures that mean the zip's own data is bad (zlib.error covers corrupt deflate streams).
ARCHIVE_DATA_ERRORS = (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError)

Allow = Callable[[dict[str, Any]], bool]


class TransferError(ValueError):
    pass


def _pins(project: dict[str, Any]) -> list[str]:
    settings = project.get("settings") or {}
    return [str(pin) for pin in (settings.get("pins") or []) if str(pin).strip()]


def _asset_row(project_id: str, fields: dict[str, Any], upload_id: str | None) -> dict[str, Any] | None:
    """A cast row for `project_id`, or None when the member has no name."""
    name = str(fields.get("name") or "").strip()[:60]
    if not name:
        return None
    return {
        "id": uuid.uuid4().hex,
        "project_id": project_id,
        "name": name,
        "role": str(fields.get("role") or "character"),
        "prompt": str(fields.get("prompt") or "")[:2000],
        "negative": str(fields.get("negative") or "")[:1000],
        "upload_id": upload_id,
    }


def _settings_merger(
    pin_ids: list[str], look_patch: dict[str, Any],
) -> tuple[Callable[[dict[str, Any]], dict[str, Any]], list[str]]:
    """A settings merge for `db.import_project_bundle` and the pins it actually added."""
    added: list[str] = []

    def merge(settings: dict[str, Any]) -> dict[str, Any]:
        merged = dict(settings)
        known = _pins({"settings": merged})
        added[:] = [pin for pin in dict.fromkeys(pin_ids) if pin not in known]
        if added:
            merged["pins"] = [*known, *added]
        merged.update(look_patch)
        return merged

    return merge, added


def look_of(project: dict[str, Any]) -> dict[str, Any]:
    settings = project.get("settings") or {}
    return {key: settings[key] for key in LOOK_KEYS if settings.get(key) not in (None, "", [], {})}


def copy_between(
    source_id: str,
    target_id: str,
    *,
    asset_ids: list[str] | None = None,
    pins: bool = True,
    look: bool = False,
    allow: Allow,
) -> dict[str, int]:
    """Copy cast members, pinned references and optionally the look between projects."""
    if source_id == target_id:
        raise TransferError("Pick a different project to import from")
    source = db.get_project(source_id)
    target = db.get_project(target_id)
    if not source or not target:
        raise TransferError("Project not found")
    wanted = set(asset_ids) if asset_ids is not None else None
    skipped = 0
    rows = []
    for asset in db.list_project_assets(source_id):
        if wanted is not None and asset["id"] not in wanted:
            continue
        upload_id = asset.get("upload_id")
        if upload_id:
            upload = db.get_upload(upload_id)
            if not upload or not allow(upload):
                skipped += 1
                continue
        row = _asset_row(target_id, asset, upload_id)
        if row is None:
            skipped += 1
        else:
            rows.append(row)
    usable = []
    if pins:
        for upload_id in _pins(source):
            upload = db.get_upload(upload_id)
            if upload and allow(upload):
                usable.append(upload_id)
    look_patch = look_of(source) if look else {}
    merge, added_pins = _settings_merger(usable, look_patch)
    # Cast, pins and look land in one transaction: a failure leaves the target as it was.
    try:
        result = db.import_project_bundle(
            target_id, uploads=[], assets=rows, merge_settings=merge,
        )
    except LookupError as exc:
        raise TransferError("Project not found") from exc
    return {
        "assets": result["assets"],
        "pins": len(added_pins),
        "look": 1 if look_patch else 0,
        "skipped": skipped + result["skipped"],
    }


def _arc_name(index: int, upload: dict[str, Any]) -> str:
    return f"media/{index:03d}_{media.safe_name(upload.get('original_name') or 'file')}"


def build_bundle(project_id: str, *, allow: Allow) -> bytes:
    project = db.get_project(project_id)
    if not project:
        raise TransferError("Project not found")
    files: dict[str, str] = {}
    members: list[tuple[str, dict[str, Any]]] = []

    def register(upload_id: str | None) -> str | None:
        if not upload_id:
            return None
        if upload_id in files:
            return files[upload_id]
        upload = db.get_upload(upload_id)
        if not upload or not allow(upload) or not Path(str(upload.get("path") or "")).is_file():
            return None
        arc = _arc_name(len(files), upload)
        files[upload_id] = arc
        members.append((arc, upload))
        return arc

    assets = [
        {
            "name": asset["name"],
            "role": asset["role"],
            "prompt": asset.get("prompt") or "",
            "negative": asset.get("negative") or "",
            "file": register(asset.get("upload_id")),
            "original_name": (db.get_upload(asset.get("upload_id") or "") or {}).get(
                "original_name"
            ) or "",
        }
        for asset in db.list_project_assets(project_id)
    ]
    pins = [
        {"file": arc, "original_name": (db.get_upload(upload_id) or {}).get("original_name") or ""}
        for upload_id in _pins(project)
        if (arc := register(upload_id))
    ]
    manifest = {
        "format": BUNDLE_FORMAT,
        "version": BUNDLE_VERSION,
        "project": {
            "name": project["name"],
            "template": project.get("template"),
            "kind": project.get("kind"),
            "description": (project.get("settings") or {}).get("description", ""),
            "look": look_of(project),
        },
        "assets": assets,
        "pins": pins,
    }
    manifest_json = json.dumps(manifest, indent=2)
    _check_exportable(
        [(arc, Path(upload["path"]).stat().st_size) for arc, upload in members],
        len(manifest_json.encode()),
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr(MANIFEST, manifest_json)
        for arc, upload in members:
            # Images and video are already compressed; storing them keeps the size predictable.
            bundle.write(upload["path"], arc, compress_type=zipfile.ZIP_STORED)
    if buffer.tell() > max_bundle_bytes():
        raise TransferError("These assets are too large to share as one bundle")
    return buffer.getvalue()


def max_bundle_bytes() -> int:
    """The largest bundle the import route accepts."""
    return config.MAX_UPLOAD_BYTES * 4


def _check_exportable(files: list[tuple[str, int]], manifest_bytes: int) -> None:
    """Refuse to export what `read_bundle` or the import route would reject, before
    reading or buffering any media."""
    if len(files) + 1 > MAX_ENTRIES:
        raise TransferError(
            f"Too many files to bundle ({len(files)}); a bundle holds at most {MAX_ENTRIES - 1}"
        )
    if manifest_bytes > MAX_MANIFEST_BYTES:
        raise TransferError("The cast descriptions are too large to bundle")
    for arc, size in files:
        if size > config.MAX_UPLOAD_BYTES:
            raise TransferError(f"{arc} exceeds the upload size limit, so it could not be imported")
    total = manifest_bytes + sum(size + 2 * len(arc) + 120 for arc, size in files)
    if total > max_bundle_bytes():
        raise TransferError(
            f"These assets total {total // 1024} KiB; a bundle can hold at most "
            f"{max_bundle_bytes() // 1024} KiB"
        )


def _manifest(bundle: zipfile.ZipFile) -> dict[str, Any]:
    if len(bundle.namelist()) > MAX_ENTRIES:
        raise TransferError("Bundle holds too many files")
    try:
        info = bundle.getinfo(MANIFEST)
    except KeyError as exc:
        raise TransferError("Bundle has no manifest") from exc
    if info.file_size > MAX_MANIFEST_BYTES:
        raise TransferError("Bundle manifest is too large")
    try:
        manifest = json.loads(bundle.read(info))
    except ARCHIVE_DATA_ERRORS as exc:
        raise TransferError("Bundle manifest is damaged") from exc
    except ValueError as exc:
        raise TransferError("Bundle manifest is not valid JSON") from exc
    if not isinstance(manifest, dict) or manifest.get("format") != BUNDLE_FORMAT:
        raise TransferError("That file is not a Kiyora asset bundle")
    version = manifest.get("version")
    if type(version) is not int or version < 1:
        raise TransferError("Bundle manifest is malformed")
    if version > BUNDLE_VERSION:
        raise TransferError("Bundle was made by a newer Kiyora")
    return manifest


def _entries(manifest: dict[str, Any], key: str) -> list[dict[str, Any]]:
    entries = manifest.get(key) or []
    if not isinstance(entries, list) or not all(
        isinstance(entry, dict) and isinstance(entry.get("file") or "", str) for entry in entries
    ):
        raise TransferError("Bundle manifest is malformed")
    return entries


def _plan_upload(bundle: zipfile.ZipFile, arc: str, original_name: str) -> dict[str, Any]:
    """Check one referenced file and describe the upload row it will become; writes nothing."""
    try:
        info = bundle.getinfo(arc)
    except KeyError as exc:
        raise TransferError(f"Bundle is missing {arc}") from exc
    if info.file_size > config.MAX_UPLOAD_BYTES:
        raise TransferError(f"{arc} exceeds the upload size limit")
    upload_id = uuid.uuid4().hex
    original = media.safe_name(original_name or Path(arc).name)
    if not Path(original).suffix:
        original += Path(arc).suffix
    mime = media.guess_mime(original)
    kind = media.classify(mime, original)
    if kind == "file":
        raise TransferError(f"{arc} is not an image or video")
    stored = f"{upload_id}_{original}"
    return {
        "id": upload_id,
        "original_name": original,
        "stored_name": stored,
        "path": str(config.INPUT_DIR / stored),
        "mime": mime,
        "size": 0,
        "kind": kind,
        "created_at": db.now_iso(),
    }


def _stage_file(bundle: zipfile.ZipFile, arc: str, upload: dict[str, Any]) -> None:
    target = Path(upload["path"])
    written = 0
    try:
        with bundle.open(arc) as source, target.open("wb") as handle:
            while chunk := source.read(1024 * 1024):
                written += len(chunk)
                if written > config.MAX_UPLOAD_BYTES:
                    raise TransferError(f"{arc} exceeds the upload size limit")
                handle.write(chunk)
    except ARCHIVE_DATA_ERRORS as exc:
        # The archive itself is bad (CRC, truncated stream, unsupported or encrypted
        # member); disk and database faults are not caught here and stay distinct.
        raise TransferError(f"{arc} is damaged or cannot be read from the bundle") from exc
    upload["size"] = written


def read_bundle(project_id: str, data: bytes, *, look: bool = False) -> dict[str, int]:
    """Import a bundle all at once: validate everything, write the files, commit once.

    Any failure leaves the project, the uploads table and the input directory as they were.
    """
    if not db.get_project(project_id):
        raise TransferError("Project not found")
    try:
        bundle = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise TransferError("That file is not a Kiyora asset bundle") from exc
    with bundle:
        manifest = _manifest(bundle)
        skipped = 0
        cast = []
        for asset in _entries(manifest, "assets"):
            name = str(asset.get("name") or "").strip()[:60]
            if not name:
                skipped += 1
                continue
            cast.append((asset, name))
        pins = _entries(manifest, "pins")

        uploads: dict[str, dict[str, Any]] = {}

        def plan(entry: dict[str, Any]) -> str | None:
            arc = entry.get("file")
            if not arc:
                return None
            if arc not in uploads:
                uploads[arc] = _plan_upload(bundle, arc, str(entry.get("original_name") or ""))
            return uploads[arc]["id"]

        assets = [
            {
                "id": uuid.uuid4().hex,
                "project_id": project_id,
                "name": name,
                "role": str(asset.get("role") or "character"),
                "prompt": str(asset.get("prompt") or "")[:2000],
                "negative": str(asset.get("negative") or "")[:1000],
                "upload_id": plan(asset),
            }
            for asset, name in cast
        ]
        pin_ids = list(dict.fromkeys(upload_id for pin in pins if (upload_id := plan(pin))))
        project_info = manifest.get("project")
        bundled_look = project_info.get("look") if isinstance(project_info, dict) else None
        look_patch = {
            key: bundled_look[key]
            for key in LOOK_KEYS
            if look and isinstance(bundled_look, dict)
            and bundled_look.get(key) not in (None, "", [], {})
        }

        merge, added_pins = _settings_merger(pin_ids, look_patch)

        written: list[Path] = []
        try:
            for arc, upload in uploads.items():
                written.append(Path(upload["path"]))
                _stage_file(bundle, arc, upload)
            result = db.import_project_bundle(
                project_id, uploads=list(uploads.values()), assets=assets, merge_settings=merge,
            )
        except LookupError as exc:
            _discard(written)
            raise TransferError("Project not found") from exc
        except BaseException:
            _discard(written)
            raise
    return {
        "assets": result["assets"],
        "pins": len(added_pins),
        "look": 1 if look_patch else 0,
        "skipped": skipped + result["skipped"],
    }


def _discard(paths: list[Path]) -> None:
    for path in paths:
        path.unlink(missing_ok=True)
