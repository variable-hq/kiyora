"""Offline model transfer and maintenance primitives.

The service deliberately has no runtime, API or UI coupling. Callers inject
catalogue data, a verified folder resolver and a transfer transport.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import threading
from collections.abc import Callable, Iterable, Iterator
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from . import rating_policy
from .model_catalog import Artifact, Bundle, Catalog, Variant

_FILE_STATES = {"pending", "downloading", "verifying", "paused", "failed"}
_OPERATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class ModelDownloadError(RuntimeError):
    """A safe model-operation failure."""

    def __init__(self, code: str, message: str, *, file_id: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.file_id = file_id


@dataclass(frozen=True)
class ResolvedModelFolder:
    folder: str
    path: Path
    authorized_root: Path
    filesystem_authority: str
    remote: bool = False


class ModelFolderResolver(Protocol):
    def resolve(self, folder: str) -> ResolvedModelFolder:
        """Resolve one catalog folder to a verified local destination."""


@dataclass(frozen=True)
class CapacityStatus:
    free_bytes: int
    writable: bool


class CapacityProbe(Protocol):
    def __call__(self, destination: Path, required_bytes: int) -> CapacityStatus:
        """Recheck destination writability and remaining capacity."""


@dataclass(frozen=True)
class TransferRequest:
    url: str
    range_start: int
    expected_size: int
    identity: str | None


@dataclass
class TransferResponse:
    status: int
    identity: str | None
    chunks: Iterable[bytes]
    expected_size: int | None = None
    range_start: int | None = None
    range_end: int | None = None
    range_total: int | None = None
    _close: Callable[[], None] | None = None

    def close(self) -> None:
        if self._close is not None:
            self._close()


@dataclass
class _OpenTransfer:
    response: TransferResponse
    chunks: Iterator[bytes]
    start: int


@dataclass(frozen=True)
class _FileInstance:
    device: int
    inode: int

    @classmethod
    def from_stat(cls, stat: os.stat_result) -> _FileInstance:
        if stat.st_ino == 0:
            raise ModelDownloadError(
                "PARTIAL_IDENTITY_UNAVAILABLE",
                "The platform cannot provide a stable identity for an acquired partial file.",
            )
        return cls(stat.st_dev, stat.st_ino)

    def matches(self, stat: os.stat_result) -> bool:
        return self.device == stat.st_dev and self.inode == stat.st_ino

    @classmethod
    def regular_at(cls, path: Path) -> _FileInstance | None:
        try:
            value = path.lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(value.st_mode):
            return None
        return cls.from_stat(value)


class ModelTransfer(Protocol):
    def open(self, request: TransferRequest) -> TransferResponse:
        """Open one transfer; no URL or identity may enter public snapshots."""


@dataclass(frozen=True)
class OperationError:
    code: str
    message: str
    retryable: bool
    file_id: str | None = None

    def public(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
            "file_id": self.file_id,
        }


@dataclass
class _FileOperation:
    artifact: Artifact
    target: Path
    authorized_root: Path
    selected_folder: Path
    partial: Path
    sidecar: Path
    state: str = "pending"
    bytes_done: int = 0
    bytes_rate: int | None = None
    eta_seconds: int | None = None
    partial_reused: bool = False
    error: OperationError | None = None
    transfer_started_at: float | None = None
    transfer_started_bytes: int = 0
    partial_file: _FileInstance | None = None
    sidecar_file: _FileInstance | None = None
    published: bool = False
    staging_consumed: bool = False
    verified_identity: dict[str, int] | None = None
    # Kept open between bounded `advance` calls so a file uses one connection.
    stream: _OpenTransfer | None = None
    resolver: ModelFolderResolver | None = None

    def close_stream(self) -> None:
        stream, self.stream = self.stream, None
        if stream is not None:
            stream.response.close()

    def public(self) -> dict[str, Any]:
        return {
            "id": self.artifact.id,
            "destination": self.artifact.destination,
            "bytes_total": self.artifact.source_bytes,
            "bytes_done": self.bytes_done,
            "bytes_rate": self.bytes_rate,
            "eta_seconds": self.eta_seconds,
            "sha256": self.artifact.sha256,
            "state": self.state,
            "error": self.error.public() if self.error else None,
            "partial_reused": self.partial_reused,
        }


@dataclass
class _Operation:
    operation_id: str
    action: str
    bundle_id: str
    variant: Variant
    attempt: int
    revision: int
    state: str
    files: list[_FileOperation]
    started_at: datetime
    updated_at: datetime
    error: OperationError | None = None
    pause_requested: bool = False
    cancel_requested: bool = False
    io_active: bool = False

    @property
    def bytes_total(self) -> int:
        return sum(item.artifact.source_bytes for item in self.files)

    @property
    def bytes_done(self) -> int:
        return sum(item.bytes_done for item in self.files)


def _utc_text(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _system_capacity(destination: Path, required_bytes: int) -> CapacityStatus:
    existing = destination
    while not existing.exists() and existing != existing.parent:
        existing = existing.parent
    usage = shutil.disk_usage(existing)
    return CapacityStatus(
        free_bytes=usage.free,
        writable=os.access(existing, os.W_OK),
    )

def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stream_sha256(handle: Any) -> str:
    digest = hashlib.sha256()
    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def _stat_identity(stat: os.stat_result) -> dict[str, int]:
    return {
        "size": stat.st_size,
        "device": stat.st_dev,
        "inode": stat.st_ino,
        "mtime_ns": stat.st_mtime_ns,
        "ctime_ns": stat.st_ctime_ns,
    }


def verified_artifact_identity(
    path: Path,
    artifact: Artifact,
) -> dict[str, int] | None:
    fd: int | None = None
    try:
        flags = (
            os.O_RDONLY
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_CLOEXEC", 0)
        )
        fd = os.open(path, flags)
        opened_stat = os.fstat(fd)
        if not stat.S_ISREG(opened_stat.st_mode):
            return None
        with os.fdopen(fd, "rb") as handle:
            fd = None
            before = _stat_identity(opened_stat)
            if before["size"] != artifact.source_bytes:
                return None
            digest = _stream_sha256(handle)
            after = _stat_identity(os.fstat(handle.fileno()))
        current = _stat_identity(path.stat())
    except OSError:
        return None
    finally:
        if fd is not None:
            with suppress(OSError):
                os.close(fd)
    if (
        digest != artifact.sha256
        or before != after
        or after != current
    ):
        return None
    return current


def _safe_sidecar(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ModelDownloadError(
            "PARTIAL_METADATA_INVALID",
            "The partial file metadata cannot be trusted; retry or repair is required.",
        ) from exc
    if not isinstance(value, dict):
        raise ModelDownloadError(
            "PARTIAL_METADATA_INVALID",
            "The partial file metadata cannot be trusted; retry or repair is required.",
        )
    return value


class ModelDownloadService:
    """Actionable model operations without runtime, route or UI wiring."""

    def __init__(
        self,
        catalog: Catalog,
        resolver: ModelFolderResolver,
        transfer: ModelTransfer,
        *,
        capacity_probe: CapacityProbe = _system_capacity,
        clock: Callable[[], datetime] | None = None,
        operation_ids: Callable[[], str] | None = None,
        policy: rating_policy.RatingPolicy | None = None,
    ) -> None:
        import uuid

        self.catalog = catalog
        self.resolver = resolver
        self.transfer = transfer
        self.capacity_probe = capacity_probe
        self.clock = clock or (lambda: datetime.now(UTC))
        self.operation_ids = operation_ids or (lambda: uuid.uuid4().hex)
        self.policy = policy
        self._operations: dict[str, _Operation] = {}
        self._lock = threading.RLock()
        self._io_lock = threading.Lock()

    def install(
        self,
        bundle_id: str,
        variant_id: str,
        *,
        operation_id: str | None = None,
    ) -> dict[str, Any]:
        return self._create("install", bundle_id, variant_id, operation_id)

    def verify(
        self,
        bundle_id: str,
        variant_id: str,
        *,
        operation_id: str | None = None,
    ) -> dict[str, Any]:
        return self._create("verify", bundle_id, variant_id, operation_id)

    def repair(
        self,
        bundle_id: str,
        variant_id: str,
        *,
        operation_id: str | None = None,
    ) -> dict[str, Any]:
        return self._create("repair", bundle_id, variant_id, operation_id)

    def advance(
        self,
        operation_id: str,
        *,
        max_chunks: int | None = None,
    ) -> dict[str, Any]:
        if max_chunks is not None and max_chunks <= 0:
            raise ValueError("max_chunks must be positive")
        with self._io_lock:
            with self._lock:
                operation = self._get(operation_id)
                if operation.state in {"paused", "cancelled", "ready", "failed"}:
                    return self._snapshot(operation)
                if operation.io_active:
                    raise ModelDownloadError(
                        "OPERATION_BUSY",
                        "This operation is already performing filesystem I/O.",
                    )
                operation.io_active = True
            try:
                with self._lock:
                    if operation.state == "pending":
                        if operation.action == "verify":
                            self._enter(operation, "verifying")
                        else:
                            self._enter(operation, "downloading")
                if operation.action == "verify":
                    self._verify_operation(operation)
                else:
                    self._download_operation(operation, max_chunks=max_chunks)
            except ModelDownloadError as exc:
                with self._lock:
                    if not operation.cancel_requested and not operation.pause_requested:
                        self._fail(
                            operation,
                            OperationError(
                                exc.code,
                                exc.message,
                                retryable=True,
                                file_id=exc.file_id,
                            ),
                        )
            except (OSError, ValueError) as exc:
                with self._lock:
                    if not operation.cancel_requested and not operation.pause_requested:
                        self._fail(
                            operation,
                            OperationError(
                                "TRANSFER_FAILED",
                                f"Model transfer failed safely ({exc.__class__.__name__}).",
                                retryable=True,
                            ),
                        )
            finally:
                with self._lock:
                    operation.io_active = False
                    if operation.state != "downloading":
                        self._close_streams(operation)
                    if operation.state == "cancelled":
                        for item in operation.files:
                            item.bytes_rate = None
                            item.eta_seconds = None
            with self._lock:
                return self._snapshot(operation)

    def pause(self, operation_id: str) -> dict[str, Any]:
        with self._lock:
            operation = self._get(operation_id)
            if operation.state != "downloading":
                raise ModelDownloadError(
                    "ACTION_NOT_ALLOWED",
                    "Pause is only allowed while downloading.",
                )
            operation.pause_requested = True
            for item in operation.files:
                if item.state in {"downloading", "verifying"}:
                    item.state = "paused"
                    item.bytes_rate = None
                    item.eta_seconds = None
            self._enter(operation, "paused")
            if not operation.io_active:
                self._close_streams(operation)
            return self._snapshot(operation)

    def fail_recoverably(
        self,
        operation_id: str,
        *,
        code: str,
        message: str,
    ) -> dict[str, Any]:
        with self._io_lock, self._lock:
            operation = self._get(operation_id)
            if operation.state in {
                "ready",
                "failed",
                "paused",
                "cancelled",
            }:
                return self._snapshot(operation)
            if operation.cancel_requested or operation.pause_requested:
                return self._snapshot(operation)
            self._fail(
                operation,
                OperationError(
                    code,
                    message,
                    retryable=True,
                ),
            )
            self._close_streams(operation)
            return self._snapshot(operation)

    def resume(self, operation_id: str) -> dict[str, Any]:
        with self._lock:
            operation = self._get(operation_id)
            if operation.state != "paused":
                raise ModelDownloadError(
                    "ACTION_NOT_ALLOWED",
                    "Resume is only allowed from a paused operation.",
                )
            operation.pause_requested = False
            for item in operation.files:
                if item.state == "paused":
                    item.state = "downloading"
            self._enter(operation, "downloading")
            return self._snapshot(operation)

    def cancel(self, operation_id: str) -> dict[str, Any]:
        with self._lock:
            operation = self._get(operation_id)
            if operation.state not in {"pending", "downloading", "paused"}:
                raise ModelDownloadError(
                    "ACTION_NOT_ALLOWED",
                    "Cancel is not allowed in the current state.",
                )
            operation.cancel_requested = True
            for item in operation.files:
                if item.state in {"pending", "downloading", "verifying", "paused"}:
                    item.state = "cancelled"
                    item.bytes_rate = None
                    item.eta_seconds = None
            self._enter(operation, "cancelled")
            if not operation.io_active:
                self._close_streams(operation)
            return self._snapshot(operation)

    def retry(self, operation_id: str) -> dict[str, Any]:
        with self._lock:
            operation = self._get(operation_id)
            if operation.state != "failed":
                raise ModelDownloadError(
                    "ACTION_NOT_ALLOWED",
                    "Retry is only allowed for a failed operation.",
                )
            next_attempt = operation.attempt + 1
            resolver = self._resolver_for(operation.variant)
            prepared = [
                self._prepare_file(
                    artifact,
                    operation.operation_id,
                    next_attempt,
                    resolver,
                )
                for artifact in operation.variant.artifacts
            ]
        with self._io_lock:
            if operation.action != "verify":
                self._trash_partials(operation)
            with self._lock:
                operation = self._get(operation_id)
                if operation.state != "failed":
                    raise ModelDownloadError(
                        "OPERATION_CHANGED",
                        "The operation changed while retry destinations were being checked.",
                    )
                operation.attempt = next_attempt
                operation.revision += 1
                operation.state = "pending"
                operation.error = None
                operation.pause_requested = False
                operation.cancel_requested = False
                operation.updated_at = self.clock()
                operation.files = prepared
                return self._snapshot(operation)

    def trash(
        self,
        bundle_id: str,
        variant_id: str,
        *,
        operation_id: str | None = None,
    ) -> dict[str, Any]:
        selected = self.catalog.variant(variant_id)
        if selected is None:
            raise ModelDownloadError("VARIANT_NOT_FOUND", "The model variant is unknown.")
        bundle, variant = selected
        if bundle.id != bundle_id:
            raise ModelDownloadError(
                "VARIANT_NOT_IN_BUNDLE",
                "The model variant does not belong to the requested bundle.",
            )
        self._require_variant(variant)
        trash_id = self.operation_ids() if operation_id is None else operation_id
        self._validate_operation_id(trash_id)
        with self._io_lock:
            resolver = self._resolver_for(variant)
            files = [
                self._prepare_file(artifact, trash_id, 1, resolver)
                for artifact in variant.artifacts
            ]
            self._protect_shared_trash_artifacts(bundle, variant, files)
            with self._lock:
                if any(
                    operation.state in {"pending", "downloading", "verifying", "paused"}
                    and any(
                        other.target in {item.target for item in files}
                        for other in operation.files
                    )
                    for operation in self._operations.values()
                ):
                    raise ModelDownloadError(
                        "MODEL_OPERATION_ACTIVE",
                        "A required model artifact has an active operation and cannot be trashed.",
                    )
            plans: list[tuple[_FileOperation, Path]] = []
            for item in files:
                self._revalidate_file(item)
                verified_identity = verified_artifact_identity(
                    item.target,
                    item.artifact,
                )
                if verified_identity is None:
                    raise ModelDownloadError(
                        "TRASH_VERIFICATION_FAILED",
                        "Every required file must be present and verified before trashing.",
                        file_id=item.artifact.id,
                    )
                trash_target = (
                    item.target.parent
                    / ".kiyora-trash"
                    / "installed"
                    / trash_id
                    / item.artifact.id
                    / item.target.name
                )
                self._validate_managed_path(trash_target, item.selected_folder, item.artifact.id)
                self._same_device(item.target, trash_target)
                if trash_target.exists() or trash_target.is_symlink():
                    raise ModelDownloadError(
                        "TRASH_RECEIPT_EXISTS",
                        "The requested trash receipt is already in use.",
                        file_id=item.artifact.id,
                    )
                plans.append((item, trash_target))
            receipt_path = (
                files[0].target.parent
                / ".kiyora-trash"
                / "installed"
                / trash_id
                / "receipt.json"
            )
            self._validate_managed_path(
                receipt_path,
                files[0].selected_folder,
                files[0].artifact.id,
            )
            if receipt_path.exists() or receipt_path.is_symlink():
                raise ModelDownloadError(
                    "TRASH_RECEIPT_EXISTS",
                    "The requested trash receipt is already in use.",
                )
            for item, _target in plans:
                self._capacity(item.target.parent, 0)
            moved: list[tuple[_FileOperation, Path]] = []
            receipt_owned = False
            try:
                for item, target in plans:
                    self._revalidate_file(item)
                    verified_identity = verified_artifact_identity(
                        item.target,
                        item.artifact,
                    )
                    if verified_identity is None:
                        raise ModelDownloadError(
                            "TRASH_VERIFICATION_FAILED",
                            "A model file changed after trash preflight.",
                            file_id=item.artifact.id,
                        )
                    target.parent.mkdir(parents=True, exist_ok=True)
                    self._validate_managed_path(target, item.selected_folder, item.artifact.id)
                    os.link(item.target, target)
                    moved.append((item, target))
                    item.target.unlink()
                receipt = {
                    "variant_id": variant.id,
                    "bundle_id": bundle.id,
                    "operation_id": trash_id,
                    "files": [
                        {
                            "id": item.artifact.id,
                            "destination": item.artifact.destination,
                            "state": "trashed",
                        }
                        for item, _target in plans
                    ],
                }
                receipt_path.parent.mkdir(parents=True, exist_ok=True)
                self._validate_managed_path(
                    receipt_path,
                    files[0].selected_folder,
                    files[0].artifact.id,
                )
                with receipt_path.open("x", encoding="utf-8") as handle:
                    receipt_owned = True
                    json.dump(receipt, handle, sort_keys=True)
                    handle.write("\n")
            except Exception as exc:
                rollback_errors: list[str] = []
                for item, target in reversed(moved):
                    try:
                        self._validate_managed_path(
                            item.target,
                            item.selected_folder,
                            item.artifact.id,
                        )
                        self._validate_managed_path(
                            target,
                            item.selected_folder,
                            item.artifact.id,
                        )
                        if not item.target.exists():
                            if not target.exists():
                                raise OSError("owned trash copy disappeared")
                            os.link(target, item.target)
                        verified_identity = verified_artifact_identity(
                            item.target,
                            item.artifact,
                        )
                        if verified_identity is None:
                            raise OSError("restored destination is not verified")
                        if target.exists():
                            target.unlink()
                        self._remove_empty_receipt_parents(target.parent)
                    except Exception as rollback_exc:
                        rollback_errors.append(
                            f"{item.artifact.id}: {rollback_exc.__class__.__name__}"
                        )
                for _item, target in plans:
                    self._remove_empty_receipt_parents(target.parent)
                if receipt_owned and receipt_path.exists():
                    try:
                        receipt_path.unlink()
                    except OSError as rollback_exc:
                        rollback_errors.append(
                            f"receipt: {rollback_exc.__class__.__name__}"
                        )
                self._remove_empty_receipt_parents(receipt_path.parent)
                if rollback_errors:
                    raise ModelDownloadError(
                        "TRASH_ROLLBACK_FAILED",
                        "Trash failed and automatic rollback was incomplete.",
                    ) from exc
                if isinstance(exc, ModelDownloadError):
                    raise
                raise ModelDownloadError(
                    "TRASH_FAILED",
                    "The model could not be trashed atomically and was restored.",
                ) from exc
            return receipt

    def snapshot(self, operation_id: str) -> dict[str, Any]:
        with self._lock:
            return self._snapshot(self._get(operation_id))

    def recent_operations(self, limit: int = 10) -> list[dict[str, Any]]:
        """Bounded read-only summary of active and recently failed model operations."""
        maximum = max(1, min(int(limit), 10))
        with self._lock:
            operations = [
                operation
                for operation in self._operations.values()
                if operation.state
                in {"pending", "downloading", "verifying", "paused", "failed"}
            ]
            operations.sort(
                key=lambda operation: (
                    operation.updated_at,
                    operation.operation_id,
                ),
                reverse=True,
            )
            result: list[dict[str, Any]] = []
            for operation in operations[:maximum]:
                error = operation.error
                result.append({
                    "operation_id": operation.operation_id,
                    "kind": "model",
                    "variant_id": operation.variant.id,
                    "state": operation.state,
                    "action": operation.action,
                    "error_code": error.code if error else None,
                    "error_message": error.message[:300] if error else None,
                })
            return result

    def verified_file_identities(
        self,
        operation_id: str,
    ) -> dict[str, dict[str, int]]:
        with self._lock:
            operation = self._get(operation_id)
            if operation.state != "ready":
                return {}
            return {
                item.artifact.destination: dict(item.verified_identity)
                for item in operation.files
                if item.verified_identity is not None
            }

    def _create(
        self,
        action: str,
        bundle_id: str,
        variant_id: str,
        operation_id: str | None,
    ) -> dict[str, Any]:
        selected = self.catalog.variant(variant_id)
        if selected is None:
            raise ModelDownloadError("VARIANT_NOT_FOUND", "The model variant is unknown.")
        bundle, variant = selected
        if bundle.id != bundle_id:
            raise ModelDownloadError(
                "VARIANT_NOT_IN_BUNDLE",
                "The model variant does not belong to the requested bundle.",
            )
        self._require_variant(variant)
        operation_key = self.operation_ids() if operation_id is None else operation_id
        self._validate_operation_id(operation_key)
        with self._io_lock:
            resolver = self._resolver_for(variant)
            files = [
                self._prepare_file(artifact, operation_key, 1, resolver)
                for artifact in variant.artifacts
            ]
            with self._lock:
                if operation_key in self._operations:
                    raise ModelDownloadError(
                        "OPERATION_EXISTS",
                        "The operation identifier is already in use.",
                    )
                now = self.clock()
                operation = _Operation(
                    operation_key,
                    action,
                    bundle_id,
                    variant,
                    1,
                    1,
                    "pending",
                    files,
                    now,
                    now,
                )
                self._operations[operation_key] = operation
                return self._snapshot(operation)

    @staticmethod
    def _validate_operation_id(operation_key: Any) -> None:
        if (
            not isinstance(operation_key, str)
            or not _OPERATION_ID.fullmatch(operation_key)
        ):
            raise ModelDownloadError(
                "INVALID_OPERATION_ID",
                "The operation identifier must be a safe canonical identifier.",
            )

    def _require_variant(self, variant: Variant) -> None:
        selected = self.policy or rating_policy.current()
        try:
            selected.require(variant, label=f"Model variant {variant.id}")
        except rating_policy.RatingPolicyError as exc:
            raise ModelDownloadError("VARIANT_UNAVAILABLE", str(exc)) from exc

    def _resolver_for(self, variant: Variant) -> ModelFolderResolver:
        """The resolver for a variant; some engines use their own model folders."""
        select = getattr(self.resolver, "for_variant", None)
        return select(variant) if select else self.resolver

    def _prepare_file(
        self,
        artifact: Artifact,
        operation_id: str,
        attempt: int,
        resolver: ModelFolderResolver,
    ) -> _FileOperation:
        parts = Path(artifact.destination).parts
        if len(parts) < 2:
            raise ModelDownloadError(
                "DESTINATION_INVALID",
                "The catalog destination must include a folder and file name.",
                file_id=artifact.id,
            )
        resolved = resolver.resolve(parts[0])
        if (
            not resolved.authorized_root.is_absolute()
            or not resolved.path.is_absolute()
        ):
            raise ModelDownloadError(
                "DESTINATION_UNVERIFIED",
                "The resolver must return absolute verified local model paths.",
                file_id=artifact.id,
            )
        root = resolved.authorized_root.expanduser().resolve()
        folder = resolved.path.expanduser().resolve()
        try:
            folder.relative_to(root)
        except ValueError as exc:
            raise ModelDownloadError(
                "DESTINATION_OUTSIDE_ROOT",
                "The resolver selected a destination outside its authorized root.",
                file_id=artifact.id,
            ) from exc
        if (
            resolved.remote
            or resolved.filesystem_authority != "verified_local"
            or resolved.folder != parts[0]
        ):
            raise ModelDownloadError(
                "DESTINATION_UNVERIFIED",
                "The resolver did not verify a local writable model folder.",
                file_id=artifact.id,
            )
        if (
            resolved.authorized_root.expanduser().absolute()
            != resolved.authorized_root.expanduser().resolve()
            or resolved.path.expanduser().absolute()
            != resolved.path.expanduser().resolve()
        ):
            raise ModelDownloadError(
                "DESTINATION_ALIAS",
                "The resolver may not return symbolic-link aliases.",
                file_id=artifact.id,
            )
        target_lexical = folder.joinpath(*parts[1:])
        self._validate_no_alias(target_lexical, folder, artifact.id)
        target = target_lexical.resolve()
        try:
            target.relative_to(folder)
        except ValueError as exc:
            raise ModelDownloadError(
                "DESTINATION_OUTSIDE_ROOT",
                "The catalog destination escapes the verified model root.",
                file_id=artifact.id,
            ) from exc
        partial_root = folder / ".kiyora-downloads" / operation_id / f"attempt-{attempt}"
        partial_lexical = partial_root / artifact.id / (Path(parts[-1]).name + ".part")
        self._validate_no_alias(partial_lexical, folder, artifact.id)
        partial = partial_lexical.resolve()
        item = _FileOperation(
            artifact=artifact,
            target=target,
            authorized_root=root,
            selected_folder=folder,
            partial=partial,
            sidecar=partial.with_suffix(partial.suffix + ".json"),
            resolver=resolver,
        )
        self._validate_managed_path(item.target, folder, artifact.id)
        self._validate_managed_path(item.partial, folder, artifact.id)
        self._validate_managed_path(item.sidecar, folder, artifact.id)
        return item

    def _download_operation(
        self,
        operation: _Operation,
        *,
        max_chunks: int | None,
    ) -> None:
        consumed = 0
        for item in operation.files:
            if self._control_stopped(operation):
                break
            with self._lock:
                if item.state == "ready":
                    continue
            while item.state != "ready":
                remaining_chunks = (
                    None if max_chunks is None else max(0, max_chunks - consumed)
                )
                if remaining_chunks == 0:
                    return
                consumed += self._advance_file(
                    operation,
                    item,
                    max_chunks=remaining_chunks,
                )
                if (
                    self._control_stopped(operation)
                    or item.state == "ready"
                    or (max_chunks is not None and consumed >= max_chunks)
                ):
                    break
            if max_chunks is not None and consumed >= max_chunks:
                return
        if (
            all(item.state == "ready" for item in operation.files)
            and not self._control_stopped(operation)
        ):
            self._verify_operation(operation)

    def _verify_operation(self, operation: _Operation) -> None:
        with self._lock:
            if self._control_stopped(operation):
                return
            operation.state = "verifying"
            self._touch(operation)
        for item in operation.files:
            item = self._revalidate_file(item)
            with self._lock:
                if self._control_stopped(operation):
                    return
                item.state = "verifying"
                self._touch(operation)
            if not item.target.exists():
                raise ModelDownloadError(
                    "FILE_MISSING",
                    "A required model file is missing.",
                    file_id=item.artifact.id,
                )
            if not self._verify_path(item.target, item.artifact):
                raise ModelDownloadError(
                    "CHECKSUM_MISMATCH",
                    "A required model file does not match the catalog size or SHA-256.",
                    file_id=item.artifact.id,
                )
            verified_identity = verified_artifact_identity(
                item.target,
                item.artifact,
            )
            if verified_identity is None:
                raise ModelDownloadError(
                    "CHECKSUM_MISMATCH",
                    "A required model file does not match the catalog size or SHA-256.",
                    file_id=item.artifact.id,
                )
            item.verified_identity = verified_identity
            with self._lock:
                item.bytes_done = item.artifact.source_bytes
                item.state = "ready"
                item.bytes_rate = None
                item.eta_seconds = None
                self._touch(operation)
        with self._lock:
            self._enter(operation, "ready")

    def _advance_file(
        self,
        operation: _Operation,
        item: _FileOperation,
        *,
        max_chunks: int | None,
    ) -> int:
        item = self._revalidate_file(item)
        if item.target.exists():
            valid = self._verify_path(item.target, item.artifact)
            if valid:
                with self._lock:
                    item.bytes_done = item.artifact.source_bytes
                    item.state = "ready"
                    item.verified_identity = self._file_identity(item.target)
                    self._touch(operation)
                return 0
            if operation.action != "repair":
                raise ModelDownloadError(
                    "DESTINATION_CONFLICT",
                    "A different file already exists at the catalog destination.",
                    file_id=item.artifact.id,
                )

        existing, identity, owned = self._partial_identity(operation, item)
        if existing == item.artifact.source_bytes:
            if not self._verify_path(item.partial, item.artifact):
                raise ModelDownloadError(
                    "CHECKSUM_MISMATCH",
                    "The existing partial file did not match the catalog size or SHA-256.",
                    file_id=item.artifact.id,
                )
            with self._lock:
                item.bytes_done = existing
            self._publish(item, operation)
            return 0
        if owned and existing and identity is None:
            raise ModelDownloadError(
                "RESUME_IDENTITY_UNKNOWN",
                "The partial file has no verified source identity; retry or repair is required.",
                file_id=item.artifact.id,
            )
        item.partial_reused = owned
        self._capacity(item.partial.parent, item.artifact.source_bytes - existing)
        self._validate_managed_path(item.partial, item.selected_folder, item.artifact.id)
        self._validate_managed_path(item.sidecar, item.selected_folder, item.artifact.id)
        self._same_device(item.target, item.partial)
        item.partial.parent.mkdir(parents=True, exist_ok=True)
        self._same_device(item.target, item.partial)
        self._capacity(item.partial.parent, item.artifact.source_bytes - existing)
        if existing != item.bytes_done:
            item.close_stream()
        stream = item.stream
        response = (
            stream.response
            if stream is not None
            else self.transfer.open(
                TransferRequest(
                    url=item.artifact.url,
                    range_start=existing,
                    expected_size=item.artifact.source_bytes,
                    identity=identity,
                )
            )
        )
        keep_open = False
        interrupted = False
        try:
            if self._control_stopped(operation):
                return 0
            if stream is None:
                if existing and response.status != 206:
                    raise ModelDownloadError(
                        "RESUME_REJECTED",
                        "The transfer source rejected a safe resumable range.",
                        file_id=item.artifact.id,
                    )
                if owned and response.identity != identity:
                    raise ModelDownloadError(
                        "RESUME_IDENTITY_MISMATCH",
                        "The transfer source changed since the partial file was written.",
                        file_id=item.artifact.id,
                    )
                if not existing and response.status not in {200, 206}:
                    raise ModelDownloadError(
                        "TRANSFER_REJECTED",
                        "The transfer source rejected the model request.",
                        file_id=item.artifact.id,
                    )
                if response.expected_size is not None and response.expected_size != item.artifact.source_bytes:
                    raise ModelDownloadError(
                        "TRANSFER_SIZE_MISMATCH",
                        "The transfer source reported an unexpected total size.",
                        file_id=item.artifact.id,
                    )
                self._validate_range(response, existing, item.artifact)
            self._write_sidecar(operation, item, response.identity, existing, owned)
            with self._lock:
                item.state = "downloading"
                item.bytes_done = existing
            if item.transfer_started_at is None:
                item.transfer_started_at = self.clock().timestamp()
                item.transfer_started_bytes = existing
            count = 0
            if stream is None:
                stream = item.stream = _OpenTransfer(
                    response, iter(response.chunks), existing
                )
            mode = "r+b" if owned else "xb"
            with item.partial.open(mode) as handle:
                opened_file = _FileInstance.from_stat(os.fstat(handle.fileno()))
                if owned and item.partial_file is not None:
                    if opened_file != item.partial_file:
                        raise ModelDownloadError(
                            "PARTIAL_OWNERSHIP_MISMATCH",
                            "The owned partial file was replaced before append.",
                            file_id=item.artifact.id,
                        )
                else:
                    with self._lock:
                        item.partial_file = opened_file
                handle.seek(existing)
                try:
                    for chunk in stream.chunks:
                        if self._control_stopped(operation):
                            break
                        if not isinstance(chunk, bytes):
                            raise ModelDownloadError(
                                "TRANSFER_INVALID",
                                "The transfer produced a non-byte chunk.",
                                file_id=item.artifact.id,
                            )
                        if item.bytes_done + len(chunk) > item.artifact.source_bytes:
                            raise ModelDownloadError(
                                "TRANSFER_SIZE_MISMATCH",
                                "The transfer exceeded the catalog byte count.",
                                file_id=item.artifact.id,
                            )
                        handle.write(chunk)
                        with self._lock:
                            item.bytes_done += len(chunk)
                        count += 1
                        with self._lock:
                            self._update_rate(operation, item)
                            self._touch(operation)
                        if max_chunks is not None and count >= max_chunks:
                            break
                        if self._control_stopped(operation):
                            break
                except ModelDownloadError as exc:
                    # A connection that made progress is resumed with a new range
                    # request; one that delivered nothing fails the operation.
                    if (
                        exc.code != "TRANSFER_INTERRUPTED"
                        or item.bytes_done == stream.start
                        or not response.identity
                    ):
                        raise
                    interrupted = True
            keep_open = (
                not interrupted
                and max_chunks is not None
                and count >= max_chunks
                and item.bytes_done < item.artifact.source_bytes
                and not self._control_stopped(operation)
            )
        finally:
            if not keep_open:
                item.stream = None
                response.close()
        if self._control_stopped(operation):
            with self._lock:
                item.state = "paused" if operation.pause_requested else "cancelled"
            return count
        limited = max_chunks is not None and count >= max_chunks
        if item.bytes_done < item.artifact.source_bytes:
            if operation.pause_requested:
                return count
            if limited or interrupted:
                return count
            raise ModelDownloadError(
                "TRANSFER_INCOMPLETE",
                "The transfer ended before the catalog byte count was received.",
                file_id=item.artifact.id,
            )
        if not self._verify_path(item.partial, item.artifact):
            raise ModelDownloadError(
                "CHECKSUM_MISMATCH",
                "Downloaded file did not match the catalog size or SHA-256.",
                file_id=item.artifact.id,
            )
        self._publish(item, operation)
        return count

    def _publish(self, item: _FileOperation, operation: _Operation) -> None:
        item = self._revalidate_file(item)
        self._capacity(item.partial.parent, 0)
        if not self._verify_path(item.partial, item.artifact):
            raise ModelDownloadError(
                "CHECKSUM_MISMATCH",
                "Downloaded file did not match the catalog size or SHA-256.",
                file_id=item.artifact.id,
            )
        with self._lock:
            if self._control_stopped(operation):
                return
            item.state = "verifying"
            self._touch(operation)
        item.target.parent.mkdir(parents=True, exist_ok=True)
        self._validate_managed_path(item.target, item.selected_folder, item.artifact.id)
        self._same_device(item.target, item.partial)
        self._owned_partial(operation, item)
        assert item.partial_file is not None
        commit = item.partial.with_suffix(item.partial.suffix + ".commit")
        self._validate_managed_path(commit, item.selected_folder, item.artifact.id)
        backup: Path | None = None
        recovery: Path | None = None
        target_file: _FileInstance | None = None
        commit_acquired = False
        recovery_acquired = False
        with self._lock:
            if self._control_stopped(operation):
                item.state = (
                    "paused" if operation.pause_requested else "cancelled"
                )
                return
            if commit.exists() or commit.is_symlink():
                raise ModelDownloadError(
                    "PARTIAL_COMMIT_EXISTS",
                    "A partial commit path is already in use.",
                    file_id=item.artifact.id,
                )
            try:
                try:
                    os.link(item.partial, commit)
                except FileExistsError as exc:
                    raise ModelDownloadError(
                        "PARTIAL_COMMIT_EXISTS",
                        "A partial commit path appeared during publication.",
                        file_id=item.artifact.id,
                    ) from exc
                commit_acquired = True
                if _FileInstance.regular_at(commit) != item.partial_file:
                    raise ModelDownloadError(
                        "PARTIAL_OWNERSHIP_MISMATCH",
                        "The commit path did not capture the owned partial.",
                        file_id=item.artifact.id,
                    )
                if _FileInstance.regular_at(item.partial) != item.partial_file:
                    raise ModelDownloadError(
                        "PARTIAL_OWNERSHIP_MISMATCH",
                        "The owned partial was replaced before commit.",
                        file_id=item.artifact.id,
                    )
                if operation.action == "repair" and item.target.exists():
                    self._validate_no_alias(
                        item.target,
                        item.selected_folder,
                        item.artifact.id,
                    )
                    backup = item.partial.with_suffix(
                        item.partial.suffix + ".previous"
                    )
                    recovery = item.partial.with_suffix(
                        item.partial.suffix + ".commit-unknown"
                    )
                    self._validate_managed_path(
                        backup,
                        item.selected_folder,
                        item.artifact.id,
                    )
                    self._validate_managed_path(
                        recovery,
                        item.selected_folder,
                        item.artifact.id,
                    )
                    if backup.exists() or backup.is_symlink():
                        raise ModelDownloadError(
                            "PUBLISH_BACKUP_EXISTS",
                            "A repair backup path is already in use.",
                            file_id=item.artifact.id,
                        )
                    if recovery.exists() or recovery.is_symlink():
                        raise ModelDownloadError(
                            "PUBLISH_RECOVERY_EXISTS",
                            "A repair recovery path is already in use.",
                            file_id=item.artifact.id,
                        )
                    target_file = _FileInstance.regular_at(item.target)
                    if target_file is None:
                        raise ModelDownloadError(
                            "DESTINATION_CONFLICT",
                            "The repair destination is not a regular file.",
                            file_id=item.artifact.id,
                        )
                    try:
                        recovery.mkdir()
                        recovery_acquired = True
                    except FileExistsError as exc:
                        raise ModelDownloadError(
                            "PUBLISH_RECOVERY_EXISTS",
                            "A repair recovery path appeared during publication.",
                            file_id=item.artifact.id,
                        ) from exc
                    try:
                        os.link(item.target, backup)
                    except FileExistsError as exc:
                        raise ModelDownloadError(
                            "PUBLISH_BACKUP_EXISTS",
                            "A repair backup path appeared during publication.",
                            file_id=item.artifact.id,
                        ) from exc
                    if _FileInstance.regular_at(backup) != target_file:
                        raise ModelDownloadError(
                            "PUBLISH_BACKUP_FAILED",
                            "The repair backup did not capture the installed file.",
                            file_id=item.artifact.id,
                        )
                    if _FileInstance.regular_at(commit) != item.partial_file:
                        raise ModelDownloadError(
                            "PARTIAL_OWNERSHIP_MISMATCH",
                            "The repair commit changed while recovery was acquired.",
                            file_id=item.artifact.id,
                        )
                    try:
                        os.replace(commit, item.target)
                        if _FileInstance.regular_at(item.target) != item.partial_file:
                            unknown = recovery / "entry"
                            self._validate_managed_path(
                                unknown,
                                item.selected_folder,
                                item.artifact.id,
                            )
                            try:
                                os.link(
                                    item.target,
                                    unknown,
                                    follow_symlinks=False,
                                )
                            except FileExistsError as exc:
                                raise ModelDownloadError(
                                    "PUBLISH_ROLLBACK_FAILED",
                                    "The private repair recovery entry is occupied.",
                                    file_id=item.artifact.id,
                                ) from exc
                            item.target.unlink()
                            os.link(backup, item.target)
                            raise ModelDownloadError(
                                "PARTIAL_OWNERSHIP_MISMATCH",
                                "The repair commit changed to an unknown entry.",
                                file_id=item.artifact.id,
                            )
                    except Exception:
                        if (
                            _FileInstance.regular_at(item.target) != target_file
                            and _FileInstance.regular_at(backup) == target_file
                            and not item.target.exists()
                            and not item.target.is_symlink()
                        ):
                            os.link(backup, item.target)
                        if (
                            _FileInstance.regular_at(item.target) == target_file
                            and _FileInstance.regular_at(backup) == target_file
                        ):
                            pass
                        raise
                else:
                    try:
                        os.link(commit, item.target)
                    except FileExistsError as exc:
                        raise ModelDownloadError(
                            "DESTINATION_CONFLICT",
                            "A file appeared at the destination before atomic publication.",
                            file_id=item.artifact.id,
                        ) from exc
                    commit.unlink()
            except Exception as exc:
                if not commit_acquired:
                    raise
                rollback_errors: list[OSError] = []
                if backup is not None and target_file is not None:
                    try:
                        target_is_original = (
                            _FileInstance.regular_at(item.target) == target_file
                        )
                        backup_is_original = (
                            _FileInstance.regular_at(backup) == target_file
                        )
                        if not target_is_original and backup_is_original:
                            if item.target.exists() or item.target.is_symlink():
                                raise OSError("public target remains operation-owned")
                            os.link(backup, item.target)
                        if (
                            _FileInstance.regular_at(item.target) == target_file
                            and _FileInstance.regular_at(backup) == target_file
                        ):
                            backup.unlink()
                    except OSError as rollback_exc:
                        rollback_errors.append(rollback_exc)
                commit_owned = (
                    commit_acquired
                    and _FileInstance.regular_at(commit) == item.partial_file
                )
                if commit_owned:
                    if item.partial.exists() or item.partial.is_symlink():
                        if _FileInstance.regular_at(item.partial) != item.partial_file:
                            rollback_errors.append(
                                OSError("staging path was reoccupied")
                            )
                    else:
                        try:
                            os.link(commit, item.partial)
                        except OSError as rollback_exc:
                            rollback_errors.append(rollback_exc)
                if rollback_errors:
                    raise ModelDownloadError(
                        "PUBLISH_ROLLBACK_FAILED",
                        "Publication failed and the owned verified commit could not be restored.",
                        file_id=item.artifact.id,
                    ) from exc
                if commit_owned and commit.exists():
                    try:
                        commit.unlink()
                    except OSError as rollback_exc:
                        raise ModelDownloadError(
                            "PUBLISH_ROLLBACK_FAILED",
                            "Publication failed and owned commit cleanup could not complete.",
                            file_id=item.artifact.id,
                        ) from rollback_exc
                elif commit.exists():
                    raise ModelDownloadError(
                        "PUBLISH_ROLLBACK_FAILED",
                        "The owned publication commit changed before rollback.",
                        file_id=item.artifact.id,
                    ) from exc
                if recovery_acquired and recovery is not None:
                    with suppress(OSError):
                        recovery.rmdir()
                raise
            if _FileInstance.regular_at(item.target) != item.partial_file:
                raise ModelDownloadError(
                    "PARTIAL_OWNERSHIP_MISMATCH",
                    "The published file did not come from the owned partial.",
                    file_id=item.artifact.id,
                )
        try:
            self._revalidate_file(item)
            verified = self._verify_path(item.target, item.artifact)
        except Exception as exc:
            self._restore_repair_target(
                item,
                backup,
                target_file,
                recovery if recovery_acquired else None,
                exc,
            )
            raise
        if not verified:
            verification_error = ModelDownloadError(
                "PUBLISH_VERIFY_FAILED",
                "The published file could not be reverified.",
                file_id=item.artifact.id,
            )
            self._restore_repair_target(
                item,
                backup,
                target_file,
                recovery if recovery_acquired else None,
                verification_error,
            )
            raise verification_error
        if backup is not None:
            if _FileInstance.regular_at(backup) == target_file:
                backup.unlink()
            else:
                raise ModelDownloadError(
                    "PUBLISH_ROLLBACK_FAILED",
                    "The repair backup changed before release.",
                    file_id=item.artifact.id,
                )
        if recovery_acquired and recovery is not None:
            try:
                recovery.rmdir()
            except OSError as exc:
                raise ModelDownloadError(
                    "PUBLISH_RECOVERY_FAILED",
                    "The private repair recovery path could not be released.",
                    file_id=item.artifact.id,
                ) from exc
        with self._lock:
                item.published = True
        self._trash_sidecar(item, operation)
        if _FileInstance.regular_at(item.partial) != item.partial_file:
            raise ModelDownloadError(
                "PARTIAL_OWNERSHIP_MISMATCH",
                "The verified partial changed before publication cleanup completed.",
                file_id=item.artifact.id,
            )
        item.partial.unlink()
        with self._lock:
            item.staging_consumed = True
            item.state = "ready"
            item.bytes_rate = None
            item.eta_seconds = None
            self._touch(operation)

    def _restore_repair_target(
        self,
        item: _FileOperation,
        backup: Path | None,
        target_file: _FileInstance | None,
        recovery: Path | None,
        cause: Exception,
    ) -> None:
        if (
            backup is None
            or target_file is None
            or _FileInstance.regular_at(backup) != target_file
            or _FileInstance.regular_at(item.target) != item.partial_file
        ):
            if recovery is not None:
                with suppress(OSError):
                    recovery.rmdir()
            raise ModelDownloadError(
                "PUBLISH_ROLLBACK_FAILED",
                "The verified repair target could not be restored safely.",
                file_id=item.artifact.id,
            ) from cause
        try:
            os.replace(backup, item.target)
        except OSError as exc:
            raise ModelDownloadError(
                "PUBLISH_ROLLBACK_FAILED",
                "The verified repair target could not be restored.",
                file_id=item.artifact.id,
            ) from exc
        if recovery is not None:
            with suppress(OSError):
                recovery.rmdir()

    def _partial_identity(
        self,
        operation: _Operation,
        item: _FileOperation,
    ) -> tuple[int, str | None, bool]:
        size, identity, owned = self._owned_partial(operation, item)
        if (
            item.partial.exists()
            and (
                size > item.artifact.source_bytes
                or not isinstance(identity, str)
                or not identity
            )
        ):
            raise ModelDownloadError(
                "PARTIAL_METADATA_INVALID",
                "The partial file has no trusted resume identity.",
                file_id=item.artifact.id,
            )
        if not item.partial.exists() and item.sidecar.exists():
            raise ModelDownloadError(
                "PARTIAL_METADATA_INVALID",
                "The partial metadata is missing its owned file.",
                file_id=item.artifact.id,
            )
        return size, identity, owned

    def _owned_partial(
        self,
        operation: _Operation,
        item: _FileOperation,
    ) -> tuple[int, Any, bool]:
        item = self._revalidate_file(item)
        self._validate_no_alias(item.partial, item.selected_folder, item.artifact.id)
        self._validate_no_alias(item.sidecar, item.selected_folder, item.artifact.id)
        partial_exists = item.partial.exists()
        sidecar_exists = item.sidecar.exists()
        if (
            partial_exists
            and _FileInstance.regular_at(item.partial) is None
        ):
            raise ModelDownloadError(
                "PARTIAL_PATH_TYPE",
                "The partial path is not a regular file owned by this attempt.",
                file_id=item.artifact.id,
            )
        if (
            sidecar_exists
            and _FileInstance.regular_at(item.sidecar) is None
        ):
            raise ModelDownloadError(
                "PARTIAL_METADATA_INVALID",
                "The partial metadata path is not a regular file.",
                file_id=item.artifact.id,
            )
        if not partial_exists and not sidecar_exists:
            if item.staging_consumed:
                if self._verify_path(item.target, item.artifact):
                    return item.artifact.source_bytes, None, False
                raise ModelDownloadError(
                    "PUBLISHED_ARTIFACT_MISSING",
                    "A previously published artifact is no longer verified.",
                    file_id=item.artifact.id,
                )
            if item.partial_file is not None or item.sidecar_file is not None:
                raise ModelDownloadError(
                    "PARTIAL_OWNERSHIP_MISMATCH",
                    "Previously acquired partial entries disappeared.",
                    file_id=item.artifact.id,
                )
            return 0, None, False
        if partial_exists and (
            not sidecar_exists or item.partial_file is None
        ):
            raise ModelDownloadError(
                "PARTIAL_OWNERSHIP_MISMATCH",
                "The partial file has no owned metadata proving operation ownership.",
                file_id=item.artifact.id,
            )
        sidecar_file = item.sidecar_file
        if sidecar_file is None:
            raise ModelDownloadError(
                "PARTIAL_OWNERSHIP_MISMATCH",
                "The partial metadata was not acquired by this operation.",
                file_id=item.artifact.id,
            )
        if sidecar_file != _FileInstance.regular_at(item.sidecar):
            raise ModelDownloadError(
                "PARTIAL_OWNERSHIP_MISMATCH",
                "The partial metadata file was replaced.",
                file_id=item.artifact.id,
            )
        if partial_exists:
            assert item.partial_file is not None
            if item.partial_file != _FileInstance.regular_at(item.partial):
                raise ModelDownloadError(
                    "PARTIAL_OWNERSHIP_MISMATCH",
                    "The acquired partial file was replaced.",
                    file_id=item.artifact.id,
                )
        elif item.partial_file is not None:
            raise ModelDownloadError(
                "PARTIAL_OWNERSHIP_MISMATCH",
                "The acquired partial file disappeared.",
                file_id=item.artifact.id,
            )
        data = _safe_sidecar(item.sidecar)
        expected = {
            "operation_id": operation.operation_id,
            "attempt": operation.attempt,
            "artifact_id": item.artifact.id,
            "sha256": item.artifact.sha256,
            "size": item.artifact.source_bytes,
        }
        if any(data.get(key) != value for key, value in expected.items()):
            raise ModelDownloadError(
                "PARTIAL_OWNERSHIP_MISMATCH",
                "The partial file is not owned by this operation attempt.",
                file_id=item.artifact.id,
            )
        size = item.partial.lstat().st_size if partial_exists else 0
        partial_bytes = data.get("partial_bytes")
        if not isinstance(partial_bytes, int) or partial_bytes < 0:
            raise ModelDownloadError(
                "PARTIAL_METADATA_INVALID",
                "The partial metadata has an invalid initial byte count.",
                file_id=item.artifact.id,
            )
        if size > item.artifact.source_bytes:
            raise ModelDownloadError(
                "PARTIAL_METADATA_INVALID",
                "The owned partial exceeds the catalog byte count.",
                file_id=item.artifact.id,
            )
        return size, data.get("identity"), True

    def _write_sidecar(
        self,
        operation: _Operation,
        item: _FileOperation,
        identity: str | None,
        existing: int,
        owned: bool,
    ) -> None:
        payload = {
            "operation_id": operation.operation_id,
            "attempt": operation.attempt,
            "artifact_id": item.artifact.id,
            "sha256": item.artifact.sha256,
            "size": item.artifact.source_bytes,
            "partial_bytes": existing,
            "identity": identity,
        }
        self._revalidate_file(item)
        item.sidecar.parent.mkdir(parents=True, exist_ok=True)
        self._validate_managed_path(item.sidecar, item.selected_folder, item.artifact.id)
        if owned:
            if not item.sidecar.is_file():
                raise ModelDownloadError(
                    "PARTIAL_METADATA_INVALID",
                    "The resumable partial metadata is missing.",
                    file_id=item.artifact.id,
                )
            current = _safe_sidecar(item.sidecar)
            expected = payload | {"partial_bytes": current.get("partial_bytes")}
            if (
                current != expected
                or not isinstance(current.get("partial_bytes"), int)
                or current["partial_bytes"] > existing
            ):
                raise ModelDownloadError(
                    "PARTIAL_METADATA_INVALID",
                    "The owned partial metadata changed before resume.",
                    file_id=item.artifact.id,
                )
            return
        try:
            with item.sidecar.open("x", encoding="utf-8") as handle:
                json.dump(payload, handle, sort_keys=True)
                handle.write("\n")
                handle.flush()
                with self._lock:
                    item.sidecar_file = _FileInstance.from_stat(
                        os.fstat(handle.fileno())
                    )
        except FileExistsError as exc:
            raise ModelDownloadError(
                "PARTIAL_OWNERSHIP_MISMATCH",
                "Partial metadata already exists for a new transfer.",
                file_id=item.artifact.id,
            ) from exc

    def _capacity(self, destination: Path, required_bytes: int) -> None:
        status = self.capacity_probe(destination, required_bytes)
        if not isinstance(status, CapacityStatus):
            raise ModelDownloadError(
                "CAPACITY_UNKNOWN",
                "The selected destination capacity could not be verified.",
            )
        if not status.writable:
            raise ModelDownloadError(
                "DESTINATION_NOT_WRITABLE",
                "The selected model destination is not writable.",
            )
        if status.free_bytes < required_bytes:
            raise ModelDownloadError(
                "INSUFFICIENT_DISK",
                "The selected model destination does not have enough free space.",
            )

    def _control_stopped(self, operation: _Operation) -> bool:
        with self._lock:
            return operation.pause_requested or operation.cancel_requested

    def _protect_shared_trash_artifacts(
        self,
        bundle: Bundle,
        variant: Variant,
        files: list[_FileOperation],
    ) -> None:
        selected_targets = {item.target for item in files}
        selected_destinations = {
            item.artifact.destination: item for item in files
        }
        for other_bundle in self.catalog.bundles:
            for other_variant in other_bundle.variants:
                if other_bundle.id == bundle.id and other_variant.id == variant.id:
                    continue
                shared_artifacts = [
                    artifact
                    for artifact in other_variant.artifacts
                    if artifact.destination in selected_destinations
                ]
                if not shared_artifacts:
                    continue
                try:
                    other_resolver = self._resolver_for(other_variant)
                    shared_files = [
                        (
                            artifact,
                            self._prepare_file(
                                artifact,
                                "trash-reference-check",
                                1,
                                other_resolver,
                            ),
                        )
                        for artifact in shared_artifacts
                    ]
                except ModelDownloadError as exc:
                    raise ModelDownloadError(
                        "TRASH_REFERENCE_UNKNOWN",
                        "A potentially shared catalog artifact could not be resolved safely.",
                        file_id=shared_artifacts[0].id,
                    ) from exc
                unique_artifacts = [
                    artifact
                    for artifact in other_variant.artifacts
                    if artifact.destination not in selected_destinations
                ]
                try:
                    unique_files = [
                        self._prepare_file(
                            artifact,
                            "trash-reference-check",
                            1,
                            other_resolver,
                        )
                        for artifact in unique_artifacts
                    ]
                except ModelDownloadError as exc:
                    raise ModelDownloadError(
                        "TRASH_REFERENCE_UNKNOWN",
                        "A peer variant with a shared artifact could not be resolved safely.",
                        file_id=shared_artifacts[0].id,
                    ) from exc
                if any(not item.target.is_file() for item in unique_files):
                    continue
                if not all(
                    self._verify_path(item.target, item.artifact)
                    for item in unique_files
                ):
                    continue
                for artifact, other_item in shared_files:
                    selected = selected_destinations[artifact.destination]
                    if (
                        other_item.target in selected_targets
                        and self._verify_path(other_item.target, artifact)
                    ):
                        raise ModelDownloadError(
                            "SHARED_ARTIFACT_INSTALLED",
                            "A required model artifact is shared with another installed variant.",
                            file_id=selected.artifact.id,
                        )

    def _revalidate_file(self, item: _FileOperation) -> _FileOperation:
        operation_id = item.partial.parents[2].name
        attempt_text = item.partial.parents[1].name
        if not attempt_text.startswith("attempt-"):
            raise ModelDownloadError(
                "PARTIAL_PATH_INVALID",
                "The partial path no longer has a trusted attempt layout.",
                file_id=item.artifact.id,
            )
        try:
            attempt = int(attempt_text.removeprefix("attempt-"))
        except ValueError as exc:
            raise ModelDownloadError(
                "PARTIAL_PATH_INVALID",
                "The partial path has an invalid attempt.",
                file_id=item.artifact.id,
            ) from exc
        current = self._prepare_file(
            item.artifact,
            operation_id,
            attempt,
            item.resolver or self.resolver,
        )
        if (
            current.target != item.target
            or current.authorized_root != item.authorized_root
            or current.selected_folder != item.selected_folder
            or current.partial != item.partial
            or current.sidecar != item.sidecar
        ):
            raise ModelDownloadError(
                "DESTINATION_AUTHORITY_CHANGED",
                "The verified model folder changed during the operation.",
                file_id=item.artifact.id,
            )
        self._validate_managed_path(item.target, item.selected_folder, item.artifact.id)
        self._validate_managed_path(item.partial, item.selected_folder, item.artifact.id)
        self._validate_managed_path(item.sidecar, item.selected_folder, item.artifact.id)
        return item

    def _validate_managed_path(self, path: Path, folder: Path, file_id: str) -> None:
        self._validate_no_alias(path, folder, file_id)
        self._within(path, folder, file_id)

    @staticmethod
    def _validate_no_alias(path: Path, folder: Path, file_id: str) -> None:
        lexical = path.absolute()
        selected = folder.absolute()
        try:
            relative = lexical.relative_to(selected)
        except ValueError as exc:
            raise ModelDownloadError(
                "DESTINATION_OUTSIDE_FOLDER",
                "A managed path escaped its selected model folder.",
                file_id=file_id,
            ) from exc
        cursor = selected
        for part in relative.parts:
            cursor = cursor / part
            if cursor.is_symlink():
                raise ModelDownloadError(
                    "DESTINATION_ALIAS",
                    "Managed model paths may not use symbolic-link aliases.",
                    file_id=file_id,
                )
        if lexical.resolve(strict=False) != lexical:
            raise ModelDownloadError(
                "DESTINATION_ALIAS",
                "A managed model path changed through filesystem aliasing.",
                file_id=file_id,
            )

    @staticmethod
    def _same_device(target: Path, staging: Path) -> None:
        def existing_ancestor(path: Path) -> Path:
            current = path
            while not current.exists() and current != current.parent:
                current = current.parent
            return current

        if existing_ancestor(target).stat().st_dev != existing_ancestor(staging).stat().st_dev:
            raise ModelDownloadError(
                "STAGING_DEVICE_MISMATCH",
                "The transfer staging area must be on the destination filesystem.",
            )

    @staticmethod
    def _remove_empty_receipt_parents(path: Path) -> None:
        cursor = path
        while cursor.name != "installed":
            try:
                cursor.rmdir()
            except OSError:
                break
            cursor = cursor.parent

    @staticmethod
    def _validate_range(
        response: TransferResponse,
        requested_start: int,
        artifact: Artifact,
    ) -> None:
        if response.status == 206:
            if (
                response.range_start != requested_start
                or response.range_end != artifact.source_bytes - 1
                or response.range_total != artifact.source_bytes
            ):
                raise ModelDownloadError(
                    "CONTENT_RANGE_MISMATCH",
                    "The transfer source returned an unexpected content range.",
                    file_id=artifact.id,
                )
        elif (
            response.range_start not in {None, 0}
            or response.range_total not in {None, artifact.source_bytes}
        ):
            raise ModelDownloadError(
                "CONTENT_RANGE_MISMATCH",
                "The transfer source returned an unexpected full-response range.",
                file_id=artifact.id,
            )

    @staticmethod
    def _within(path: Path, root: Path, file_id: str) -> None:
        try:
            path.resolve().relative_to(root.resolve())
        except ValueError as exc:
            raise ModelDownloadError(
                "DESTINATION_OUTSIDE_ROOT",
                "A temporary or destination path escaped the verified model root.",
                file_id=file_id,
            ) from exc

    def _verify_path(self, path: Path, artifact: Artifact) -> bool:
        return verified_artifact_identity(path, artifact) is not None

    @staticmethod
    def _file_identity(path: Path) -> dict[str, int]:
        stat = path.stat()
        return _stat_identity(stat)

    def _update_rate(self, operation: _Operation, item: _FileOperation) -> None:
        assert item.transfer_started_at is not None
        elapsed = max(0.0, self.clock().timestamp() - item.transfer_started_at)
        transferred = item.bytes_done - item.transfer_started_bytes
        if elapsed <= 0 or transferred <= 0:
            item.bytes_rate = None
            item.eta_seconds = None
            return
        rate = int(transferred / elapsed)
        remaining = max(0, item.artifact.source_bytes - item.bytes_done)
        item.bytes_rate = rate or None
        item.eta_seconds = int((remaining + rate - 1) / rate) if rate else None
        if operation.state != "downloading":
            item.bytes_rate = None
            item.eta_seconds = None

    def _get(self, operation_id: str) -> _Operation:
        try:
            return self._operations[operation_id]
        except KeyError as exc:
            raise ModelDownloadError("OPERATION_NOT_FOUND", "The operation is unknown.") from exc

    def _enter(self, operation: _Operation, state: str) -> None:
        operation.state = state
        self._touch(operation)

    def _touch(self, operation: _Operation) -> None:
        operation.revision += 1
        operation.updated_at = self.clock()

    def _fail(self, operation: _Operation, error: OperationError) -> None:
        operation.error = error
        operation.state = "failed"
        for item in operation.files:
            if item.state in _FILE_STATES and error.file_id in {None, item.artifact.id}:
                item.state = "failed"
                item.error = error
            item.bytes_rate = None
            item.eta_seconds = None
        self._touch(operation)

    @staticmethod
    def _close_streams(operation: _Operation) -> None:
        for item in operation.files:
            item.close_stream()

    def _trash_partials(self, operation: _Operation) -> None:
        moved: list[tuple[Path, Path, _FileOperation, bool]] = []
        try:
            for item in operation.files:
                item = self._revalidate_file(item)
                if item.published:
                    if not self._verify_path(item.target, item.artifact):
                        raise ModelDownloadError(
                            "PUBLISHED_ARTIFACT_MISSING",
                            "A previously published artifact is no longer verified.",
                            file_id=item.artifact.id,
                        )
                    if self._reconcile_published_staging(item):
                        continue
                else:
                    _size, _identity, owned = self._owned_partial(operation, item)
                    if not owned:
                        continue
                for source in (item.partial, item.sidecar):
                    expected_file = (
                        item.partial_file
                        if source == item.partial
                        else item.sidecar_file
                    )
                    if source.exists() or source.is_symlink():
                        if (
                            expected_file is None
                            or _FileInstance.regular_at(source) != expected_file
                        ):
                            raise ModelDownloadError(
                                "PARTIAL_OWNERSHIP_MISMATCH",
                                "A staging entry was replaced during publication cleanup.",
                                file_id=item.artifact.id,
                            )
                    else:
                        continue
                    target = (
                        item.target.parent
                        / ".kiyora-trash"
                        / "partials"
                        / operation.operation_id
                        / f"attempt-{operation.attempt}"
                        / item.artifact.id
                        / source.name
                    )
                    self._validate_managed_path(
                        source,
                        item.selected_folder,
                        item.artifact.id,
                    )
                    self._validate_managed_path(
                        target,
                        item.selected_folder,
                        item.artifact.id,
                    )
                    if target.exists() or target.is_symlink():
                        raise ModelDownloadError(
                            "TRASH_DESTINATION_EXISTS",
                            "The retry trash destination already exists.",
                            file_id=item.artifact.id,
                        )
                    target.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        os.link(source, target)
                    except FileExistsError as exc:
                        raise ModelDownloadError(
                            "TRASH_DESTINATION_EXISTS",
                            "The retry trash destination appeared during cleanup.",
                            file_id=item.artifact.id,
                        ) from exc
                    assert expected_file is not None
                    if (
                        not expected_file.matches(target.stat())
                        or not expected_file.matches(source.stat())
                    ):
                        if target.exists():
                            target.unlink()
                        self._remove_empty_partial_parents(target.parent)
                        raise ModelDownloadError(
                            "PARTIAL_OWNERSHIP_MISMATCH",
                            "An owned partial entry was replaced during retry cleanup.",
                            file_id=item.artifact.id,
                        )
                    moved.append((source, target, item, False))
                    try:
                        source.unlink()
                    except OSError:
                        raise
                    moved[-1] = (source, target, item, True)
        except Exception as exc:
            rollback_errors = []
            for source, target, item, source_removed in reversed(moved):
                try:
                    self._validate_managed_path(
                        source,
                        item.selected_folder,
                        item.artifact.id,
                    )
                    self._validate_managed_path(
                        target,
                        item.selected_folder,
                        item.artifact.id,
                    )
                    if source_removed:
                        if source.exists() or source.is_symlink():
                            raise OSError("retry staging source was reoccupied")
                        os.link(target, source)
                    if target.exists():
                        target.unlink()
                    self._remove_empty_partial_parents(target.parent)
                except Exception:
                    rollback_errors.append(item.artifact.id)
            if rollback_errors:
                raise ModelDownloadError(
                    "PARTIAL_ROLLBACK_FAILED",
                    "Owned partial cleanup failed and could not be fully restored.",
                ) from exc
            raise

    @staticmethod
    def _remove_empty_partial_parents(path: Path) -> None:
        cursor = path
        while cursor.name != "partials":
            try:
                cursor.rmdir()
            except OSError:
                break
            cursor = cursor.parent

    @staticmethod
    def _reconcile_published_staging(item: _FileOperation) -> bool:
        partial_present = item.partial.exists() or item.partial.is_symlink()
        sidecar_present = item.sidecar.exists() or item.sidecar.is_symlink()
        if (
            partial_present
            and _FileInstance.regular_at(item.partial) != item.partial_file
        ):
            raise ModelDownloadError(
                "PARTIAL_OWNERSHIP_MISMATCH",
                "The published partial staging entry was replaced.",
                file_id=item.artifact.id,
            )
        if (
            sidecar_present
            and _FileInstance.regular_at(item.sidecar) != item.sidecar_file
        ):
            raise ModelDownloadError(
                "PARTIAL_OWNERSHIP_MISMATCH",
                "The published metadata staging entry was replaced.",
                file_id=item.artifact.id,
            )
        return not partial_present and not sidecar_present

    def _trash_sidecar(self, item: _FileOperation, operation: _Operation) -> None:
        if not item.sidecar.exists():
            return
        self._revalidate_file(item)
        target = (
            item.target.parent
            / ".kiyora-trash"
            / "metadata"
            / operation.operation_id
            / f"attempt-{operation.attempt}"
            / item.sidecar.name
        )
        self._validate_managed_path(target, item.selected_folder, item.artifact.id)
        if target.exists() or target.is_symlink():
            raise ModelDownloadError(
                "TRASH_DESTINATION_EXISTS",
                "The metadata trash destination already exists.",
                file_id=item.artifact.id,
            )
        target.parent.mkdir(parents=True, exist_ok=True)
        self._validate_managed_path(target, item.selected_folder, item.artifact.id)
        try:
            os.link(item.sidecar, target)
        except FileExistsError as exc:
            raise ModelDownloadError(
                "TRASH_DESTINATION_EXISTS",
                "The metadata trash destination appeared during cleanup.",
                file_id=item.artifact.id,
            ) from exc
        try:
            item.sidecar.unlink()
        except OSError:
            target.unlink()
            raise

    def _snapshot(self, operation: _Operation) -> dict[str, Any]:
        rates = [
            item.bytes_rate
            for item in operation.files
            if item.state == "downloading" and item.bytes_rate is not None
        ]
        rate = sum(rates) if rates else None
        remaining = max(0, operation.bytes_total - operation.bytes_done)
        eta = int((remaining + rate - 1) / rate) if rate else None
        actions: list[str] = []
        if operation.state == "downloading":
            actions = ["pause", "cancel"]
        elif operation.state == "paused":
            actions = ["resume", "cancel"]
        elif operation.state in {"pending"}:
            actions = ["cancel"]
        elif operation.state == "failed":
            actions = ["retry"]
        return {
            "operation_id": operation.operation_id,
            "action": operation.action,
            "bundle_id": operation.bundle_id,
            "variant_id": operation.variant.id,
            "attempt": operation.attempt,
            "revision": operation.revision,
            "state": operation.state,
            "bytes_total": operation.bytes_total,
            "bytes_done": operation.bytes_done,
            "bytes_rate": rate,
            "eta_seconds": eta,
            "files": [item.public() for item in operation.files],
            "allowed_actions": actions,
            "can_pause": "pause" in actions,
            "can_cancel": "cancel" in actions,
            "can_retry": "retry" in actions,
            "can_resume": "resume" in actions,
            "started_at": _utc_text(operation.started_at),
            "updated_at": _utc_text(operation.updated_at),
            "error": operation.error.public() if operation.error else None,
        }
