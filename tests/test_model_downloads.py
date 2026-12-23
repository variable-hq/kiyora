from __future__ import annotations

import hashlib
import json
import os
import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app import model_downloads
from app.model_catalog import Artifact, Bundle, Catalog, License, Requirements, Variant
from app.model_downloads import (
    CapacityStatus,
    ModelDownloadError,
    ModelDownloadService,
    ResolvedModelFolder,
    TransferResponse,
)


class Clock:
    def __init__(self) -> None:
        self.value = datetime(2026, 12, 16, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.value

    def tick(self, seconds: float = 1) -> None:
        self.value += timedelta(seconds=seconds)


class Resolver:
    def __init__(self, root: Path, **overrides):
        self.root = root
        self.overrides = overrides

    def resolve(self, folder: str) -> ResolvedModelFolder:
        if folder in self.overrides:
            return self.overrides[folder]
        return ResolvedModelFolder(
            folder,
            self.root / folder,
            self.root,
            "verified_local",
        )


class Transfer:
    def __init__(self, content: bytes, clock: Clock) -> None:
        self.content = content
        self.clock = clock
        self.requests = []

    def open(self, request):
        self.requests.append(request)
        status = 206 if request.range_start else 200
        remaining = self.content[request.range_start:]

        def chunks():
            for offset in range(0, len(remaining), 3):
                self.clock.tick()
                yield remaining[offset:offset + 3]

        return TransferResponse(
            status=status,
            identity="source-v1",
            expected_size=len(self.content),
            chunks=chunks(),
            range_start=request.range_start if status == 206 else None,
            range_end=(len(self.content) - 1) if status == 206 else None,
            range_total=len(self.content) if status == 206 else None,
        )


def _catalog(content: bytes, *, rating: str = "public") -> Catalog:
    artifact = Artifact(
        id="checkpoint",
        role="checkpoint",
        repository="owner/model",
        revision="a" * 40,
        source="model.safetensors",
        destination="checkpoints/model.safetensors",
        url="https://secret.example/model.safetensors?token=private",
        source_bytes=len(content),
        disk_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        auth="none",
    )
    variant = Variant(
        id="model-v1",
        name="Model",
        default=True,
        repository="owner/model",
        revision="a" * 40,
        auth="none",
        gated=False,
        license=License("apache-2.0", "Apache", "https://example.test"),
        source_bytes_total=len(content),
        disk_bytes_total=len(content),
        requirements=Requirements(1, 1, 1, 1, ("cpu",), ("linux",), ("x86_64",)),
        artifacts=(artifact,),
        profiles=(),
        fallback_variant_ids=(),
        notes=None,
        rating=rating,
    )
    return Catalog(
        schema_version=1,
        generated_at="2026-12-16T00:00:00Z",
        bundles=(Bundle("starter", "Starter", "image", True, "Starter", (variant,)),),
    )


def _shared_catalog(content: bytes) -> Catalog:
    base = _catalog(content)
    bundle = base.bundles[0]
    template = bundle.variants[0]
    shared = replace(
        template.artifacts[0],
        id="shared-encoder",
        role="text_encoder",
        destination="text_encoders/shared.safetensors",
        source="shared.safetensors",
    )

    def unique(identifier: str, folder: str) -> Artifact:
        return replace(
            template.artifacts[0],
            id=identifier,
            destination=f"{folder}/unique.safetensors",
            source=f"{identifier}.safetensors",
        )

    def variant(identifier: str, unique_artifact: Artifact) -> Variant:
        return replace(
            template,
            id=identifier,
            name=identifier,
            default=identifier == "model-a",
            artifacts=(unique_artifact, shared),
            source_bytes_total=len(content) * 2,
            disk_bytes_total=len(content) * 2,
        )

    variants = (
        variant("model-a", unique("a-checkpoint", "a")),
        variant("model-b", unique("b-checkpoint", "b")),
    )
    return replace(base, bundles=(replace(bundle, variants=variants),))


@pytest.fixture()
def service(tmp_path):
    content = b"verified-model-content"
    clock = Clock()
    resolver = Resolver(tmp_path / "models")
    transfer = Transfer(content, clock)
    instance = ModelDownloadService(
        _catalog(content),
        resolver,
        transfer,
        capacity_probe=lambda path, required: CapacityStatus(required + 10_000, True),
        clock=clock,
        operation_ids=lambda: "op-1",
    )
    return instance, resolver, transfer, clock, content


def test_install_publishes_only_after_exact_verification(service):
    manager, resolver, transfer, _, content = service
    pending = manager.install("starter", "model-v1")

    assert pending["state"] == "pending"
    assert pending["attempt"] == 1
    ready = manager.advance("op-1")

    assert ready["state"] == "ready"
    assert ready["bytes_done"] == len(content)
    assert ready["bytes_rate"] is None
    assert ready["eta_seconds"] is None
    assert (resolver.root / "checkpoints" / "model.safetensors").read_bytes() == content
    assert transfer.requests[0].range_start == 0


def test_public_snapshot_never_exposes_transfer_secrets_or_paths(service):
    manager, _, _, _, _ = service
    snapshot = manager.install("starter", "model-v1")
    raw = json.dumps(snapshot)

    assert "secret.example" not in raw
    assert "token=private" not in raw
    assert "/models/" not in raw
    assert "source-v1" not in raw
    assert "if-range" not in raw


def test_pause_and_resume_reuse_partial_with_source_identity(service):
    manager, _, transfer, _, content = service
    manager.install("starter", "model-v1")
    paused = manager.advance("op-1", max_chunks=2)

    assert paused["state"] == "downloading"
    pause_revision = manager.pause("op-1")
    assert pause_revision["state"] == "paused"
    assert pause_revision["attempt"] == 1
    assert pause_revision["can_resume"] is True
    assert pause_revision["files"][0]["state"] == "paused"
    assert pause_revision["bytes_rate"] is None
    assert pause_revision["eta_seconds"] is None

    resumed = manager.resume("op-1")
    assert resumed["revision"] > pause_revision["revision"]
    assert resumed["attempt"] == 1
    ready = manager.advance("op-1")

    assert ready["state"] == "ready"
    assert transfer.requests[-1].range_start == 6
    assert transfer.requests[-1].identity == "source-v1"
    assert ready["files"][0]["partial_reused"] is True
    assert ready["bytes_done"] == len(content)


def _record_connections(transfer, *, drop_after: int | None = None):
    """Record closes; optionally drop the first connection after some chunks."""
    open_original = transfer.open
    closed = []

    def open_recording(request):
        response = open_original(request)
        index = len(transfer.requests)

        def dropping(chunks):
            for count, chunk in enumerate(chunks):
                if count == drop_after:
                    raise ModelDownloadError("TRANSFER_INTERRUPTED", "dropped")
                yield chunk

        return replace(
            response,
            chunks=(
                dropping(response.chunks)
                if drop_after is not None and index == 1
                else response.chunks
            ),
            _close=lambda: closed.append(index),
        )

    transfer.open = open_recording
    return closed


def test_bounded_advances_share_one_connection_until_pause(service):
    manager, _, transfer, _, content = service
    closed = _record_connections(transfer)
    manager.install("starter", "model-v1")

    manager.advance("op-1", max_chunks=2)
    second = manager.advance("op-1", max_chunks=2)

    assert second["bytes_done"] == 12
    assert len(transfer.requests) == 1
    assert closed == []

    manager.pause("op-1")
    assert closed == [1]

    manager.resume("op-1")
    assert manager.advance("op-1")["bytes_done"] == len(content)
    assert [request.range_start for request in transfer.requests] == [0, 12]
    assert closed == [1, 2]


@pytest.mark.parametrize("max_chunks", [None, 2])
def test_dropped_connection_resumes_from_written_bytes(service, max_chunks):
    manager, _, transfer, _, content = service
    closed = _record_connections(transfer, drop_after=3)
    manager.install("starter", "model-v1")

    snapshot = manager.advance("op-1", max_chunks=max_chunks)
    while snapshot["state"] == "downloading":
        snapshot = manager.advance("op-1", max_chunks=max_chunks)

    assert snapshot["state"] == "ready"
    assert snapshot["bytes_done"] == len(content)
    assert [request.range_start for request in transfer.requests] == [0, 9]
    assert closed == [1, 2]


def test_connection_that_delivers_nothing_fails_without_reconnecting(service):
    manager, _, transfer, _, _ = service
    closed = _record_connections(transfer, drop_after=0)
    manager.install("starter", "model-v1")

    failed = manager.advance("op-1")

    assert failed["error"]["code"] == "TRANSFER_INTERRUPTED"
    assert len(transfer.requests) == 1
    assert closed == [1]


def test_resume_rejects_changed_source_without_overwriting_partial(service):
    manager, resolver, transfer, _, _ = service
    manager.install("starter", "model-v1")
    manager.advance("op-1", max_chunks=1)
    manager.pause("op-1")
    manager.resume("op-1")
    transfer.open = lambda request: TransferResponse(
        status=206,
        identity="source-v2",
        chunks=iter(()),
    )

    failed = manager.advance("op-1")
    partial = (
        resolver.root
        / "checkpoints"
        / ".kiyora-downloads"
        / "op-1"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )

    assert failed["state"] == "failed"
    assert failed["error"]["code"] == "RESUME_IDENTITY_MISMATCH"
    assert partial.exists()
    assert not (resolver.root / "checkpoints" / "model.safetensors").exists()


def test_resume_rejects_wrong_content_range_without_appending(service):
    manager, resolver, transfer, _, _ = service
    manager.install("starter", "model-v1")
    manager.advance("op-1", max_chunks=1)
    manager.pause("op-1")
    manager.resume("op-1")
    partial = (
        resolver.root
        / "checkpoints"
        / ".kiyora-downloads"
        / "op-1"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )
    before = partial.read_bytes()
    transfer.open = lambda request: TransferResponse(
        status=206,
        identity="source-v1",
        chunks=iter((b"wrong",)),
        expected_size=22,
        range_start=0,
        range_end=21,
        range_total=22,
    )

    failed = manager.advance("op-1")

    assert failed["error"]["code"] == "CONTENT_RANGE_MISMATCH"
    assert partial.read_bytes() == before


def test_checksum_mismatch_never_publishes_partial(tmp_path):
    content = b"expected"
    clock = Clock()
    catalog = _catalog(content)
    transfer = Transfer(b"tampered", clock)
    manager = ModelDownloadService(
        catalog,
        Resolver(tmp_path),
        transfer,
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        clock=clock,
        operation_ids=lambda: "bad",
    )
    manager.install("starter", "model-v1")

    failed = manager.advance("bad")

    assert failed["state"] == "failed"
    assert failed["error"]["code"] in {
        "TRANSFER_SIZE_MISMATCH",
        "CHECKSUM_MISMATCH",
    }
    assert not (tmp_path / "checkpoints" / "model.safetensors").exists()


def test_truncated_transfer_fails_instead_of_reopening_forever(service):
    manager, resolver, transfer, _, _ = service
    manager.install("starter", "model-v1")
    opens = 0

    def truncated(request):
        nonlocal opens
        opens += 1
        return TransferResponse(
            status=200,
            identity="source-v1",
            expected_size=22,
            chunks=iter((b"short",)),
        )

    transfer.open = truncated

    failed = manager.advance("op-1")

    assert failed["state"] == "failed"
    assert failed["error"]["code"] == "TRANSFER_INCOMPLETE"
    assert opens == 1
    assert (
        resolver.root
        / "checkpoints"
        / ".kiyora-downloads"
        / "op-1"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    ).exists()


def test_cancel_requested_during_transfer_does_not_write_later_chunks(tmp_path):
    content = b"abc"
    manager: ModelDownloadService

    class CancelingTransfer:
        def open(self, request):
            def chunks():
                yield b"a"
                manager.cancel("cancel-during")
                yield b"bc"

            return TransferResponse(
                status=200,
                identity="source-v1",
                expected_size=len(content),
                chunks=chunks(),
            )

    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        CancelingTransfer(),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "cancel-during",
    )
    manager.install("starter", "model-v1")

    cancelled = manager.advance("cancel-during")
    partial = (
        tmp_path
        / "checkpoints"
        / ".kiyora-downloads"
        / "cancel-during"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )

    assert cancelled["state"] == "cancelled"
    assert cancelled["bytes_done"] == 1
    assert partial.read_bytes() == b"a"


@pytest.mark.parametrize("rating", ["nsfw", "private"])
def test_unavailable_ratings_are_rejected(tmp_path, rating):
    manager = ModelDownloadService(
        _catalog(b"model", rating=rating),
        Resolver(tmp_path),
        Transfer(b"model", Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
    )

    with pytest.raises(ModelDownloadError, match="unavailable"):
        manager.install("starter", "model-v1")


def test_overlay_model_rating_requires_opt_in_and_rejects_core_rating(
    tmp_path,
):
    from dataclasses import replace

    from app.rating_policy import RatingPolicy

    catalog = _catalog(b"model", rating="nsfw")
    bundle = catalog.bundles[0]
    variant = replace(bundle.variants[0], origin="overlay")
    overlay = replace(
        catalog,
        bundles=(replace(bundle, variants=(variant,)),),
    )
    allowed = ModelDownloadService(
        overlay,
        Resolver(tmp_path),
        Transfer(b"model", Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        policy=RatingPolicy(True),
    )
    assert allowed.install("starter", "model-v1")["state"] == "pending"

    denied = ModelDownloadService(
        catalog,
        Resolver(tmp_path / "core"),
        Transfer(b"model", Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        policy=RatingPolicy(True),
    )
    with pytest.raises(ModelDownloadError, match="cannot be enabled"):
        denied.install("starter", "model-v1")


@pytest.mark.parametrize(
    "resolved",
    [
        lambda root: ResolvedModelFolder(
            "checkpoints",
            root / "outside" / "checkpoints",
            root / "authorized",
            "verified_local",
        ),
        lambda root: ResolvedModelFolder(
            "checkpoints",
            root / "checkpoints",
            root,
            "filesystem_authority_unknown",
        ),
        lambda root: ResolvedModelFolder(
            "checkpoints",
            root / "checkpoints",
            root,
            "verified_local",
            remote=True,
        ),
        lambda root: ResolvedModelFolder(
            "checkpoints",
            Path("relative/checkpoints"),
            Path("relative/models"),
            "verified_local",
        ),
    ],
)
def test_resolver_must_select_verified_local_in_root_destination(tmp_path, resolved):
    manager = ModelDownloadService(
        _catalog(b"model"),
        Resolver(tmp_path, checkpoints=resolved(tmp_path)),
        Transfer(b"model", Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
    )

    with pytest.raises(ModelDownloadError, match="resolver"):
        manager.install("starter", "model-v1")


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (CapacityStatus(1000, False), "DESTINATION_NOT_WRITABLE"),
        (CapacityStatus(0, True), "INSUFFICIENT_DISK"),
    ],
)
def test_disk_and_writability_are_rechecked_at_operation_time(tmp_path, status, code):
    manager = ModelDownloadService(
        _catalog(b"model"),
        Resolver(tmp_path),
        Transfer(b"model", Clock()),
        capacity_probe=lambda path, required: status,
    )
    pending = manager.install("starter", "model-v1")

    failed = manager.advance(pending["operation_id"])

    assert failed["state"] == "failed"
    assert failed["error"]["code"] == code


def test_capacity_probe_uses_actual_staging_volume_for_nested_destination(tmp_path):
    content = b"nested"
    base = _catalog(content)
    bundle = base.bundles[0]
    variant = bundle.variants[0]
    variant = replace(
        variant,
        artifacts=(
            replace(
                variant.artifacts[0],
                destination="checkpoints/nested/model.safetensors",
            ),
        ),
    )
    catalog = replace(base, bundles=(replace(bundle, variants=(variant,)),))
    probes = []

    def capacity(path, required):
        probes.append((path, required))
        return CapacityStatus(1000, True)

    manager = ModelDownloadService(
        catalog,
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=capacity,
        operation_ids=lambda: "capacity-staging",
    )
    manager.install("starter", "model-v1")

    manager.advance("capacity-staging")

    assert probes
    assert all(".kiyora-downloads" in str(path) for path, _required in probes)
    assert any(required == len(content) for _path, required in probes)


def test_verify_is_read_only_and_never_calls_transfer(tmp_path):
    content = b"already-installed"
    catalog = _catalog(content)
    resolver = Resolver(tmp_path)
    target = tmp_path / "checkpoints" / "model.safetensors"
    target.parent.mkdir(parents=True)
    target.write_bytes(content)

    class Forbidden:
        def open(self, request):
            pytest.fail("verify must not call the transfer transport")

    manager = ModelDownloadService(
        catalog,
        resolver,
        Forbidden(),
        capacity_probe=lambda path, required: pytest.fail(
            "verify must not probe write capacity"
        ),
        operation_ids=lambda: "verify-1",
    )
    pending = manager.verify("starter", "model-v1")

    ready = manager.advance(pending["operation_id"])

    assert ready["action"] == "verify"
    assert ready["state"] == "ready"
    assert target.read_bytes() == content
    assert ready["allowed_actions"] == []
    assert not (target.parent / ".kiyora-downloads").exists()


def test_verify_reports_missing_and_checksum_failures_without_mutation(tmp_path):
    content = b"expected"
    catalog = _catalog(content)
    target = tmp_path / "checkpoints" / "model.safetensors"
    manager = ModelDownloadService(
        catalog,
        Resolver(tmp_path),
        Transfer(content, Clock()),
        operation_ids=lambda: "verify-missing",
    )
    pending = manager.verify("starter", "model-v1")

    missing = manager.advance(pending["operation_id"])
    assert missing["error"]["code"] == "FILE_MISSING"
    assert not target.exists()

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"corrupt")
    before = target.read_bytes()
    manager = ModelDownloadService(
        catalog,
        Resolver(tmp_path),
        Transfer(content, Clock()),
        operation_ids=lambda: "verify-corrupt",
    )
    corrupt = manager.advance(
        manager.verify("starter", "model-v1")["operation_id"]
    )
    assert corrupt["error"]["code"] == "CHECKSUM_MISMATCH"
    assert target.read_bytes() == before
    assert not (target.parent / ".kiyora-downloads").exists()


def test_install_refuses_mismatch_but_explicit_repair_replaces_it(tmp_path):
    content = b"expected"
    target = tmp_path / "checkpoints" / "model.safetensors"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"broken")
    clock = Clock()
    transfer = Transfer(content, clock)
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        transfer,
        capacity_probe=lambda path, required: CapacityStatus(10_000, True),
        clock=clock,
    )
    operation = manager.install("starter", "model-v1", operation_id="install")

    refused = manager.advance(operation["operation_id"])
    assert refused["error"]["code"] == "DESTINATION_CONFLICT"
    assert target.read_bytes() == b"broken"
    assert transfer.requests == []

    repair = manager.repair("starter", "model-v1", operation_id="repair")
    ready = manager.advance(repair["operation_id"])
    assert ready["state"] == "ready"
    assert target.read_bytes() == content
    assert len(transfer.requests) == 1


def test_install_never_clobbers_destination_created_during_transfer(tmp_path):
    content = b"expected"
    target = tmp_path / "checkpoints" / "model.safetensors"
    target.parent.mkdir(parents=True)

    class Racing:
        def open(self, request):
            def chunks():
                yield content
                target.write_bytes(b"racer")

            return TransferResponse(
                status=200,
                identity="source-v1",
                expected_size=len(content),
                chunks=chunks(),
            )

    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Racing(),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "race",
    )
    manager.install("starter", "model-v1")

    failed = manager.advance("race")

    assert failed["state"] == "failed"
    assert failed["error"]["code"] == "DESTINATION_CONFLICT"
    assert target.read_bytes() == b"racer"


def test_group_ready_reverifies_formerly_ready_members(tmp_path):
    content = b"grouped"
    base = _catalog(content)
    bundle = base.bundles[0]
    variant = bundle.variants[0]
    second = replace(
        variant.artifacts[0],
        id="vae",
        role="vae",
        destination="vae/model.vae.safetensors",
        source="model.vae.safetensors",
    )
    variant = replace(
        variant,
        artifacts=(variant.artifacts[0], second),
        source_bytes_total=len(content) * 2,
        disk_bytes_total=len(content) * 2,
    )
    catalog = replace(base, bundles=(replace(bundle, variants=(variant,)),))
    manager = ModelDownloadService(
        catalog,
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "group-ready",
    )
    manager.install("starter", "model-v1")

    bounded = manager.advance("group-ready", max_chunks=3)
    first_target = tmp_path / "checkpoints" / "model.safetensors"
    assert bounded["files"][0]["state"] == "ready"
    first_target.unlink()
    failed = manager.advance("group-ready")

    assert failed["state"] == "failed"
    assert failed["error"]["code"] == "FILE_MISSING"
    assert not first_target.exists()


def test_trash_is_rejected_while_model_operation_is_active(service):
    manager, _, _, _, content = service
    manager.install("starter", "model-v1")

    with pytest.raises(ModelDownloadError, match="active operation"):
        manager.trash("starter", "model-v1", operation_id="trash-active")

    assert len(content) > 0


def test_cancel_preserves_owned_partial_and_prevents_retry(service):
    manager, resolver, _, _, _ = service
    manager.install("starter", "model-v1")
    manager.advance("op-1", max_chunks=1)
    manager.pause("op-1")
    old_revision = manager.snapshot("op-1")["revision"]

    manager.resume("op-1")
    operation = manager.snapshot("op-1")
    manager.cancel(operation["operation_id"])
    with pytest.raises(ModelDownloadError, match="failed"):
        manager.retry("op-1")

    partial = (
        resolver.root
        / "checkpoints"
        / ".kiyora-downloads"
        / "op-1"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )
    assert partial.exists()
    assert manager.snapshot("op-1")["state"] == "cancelled"
    assert old_revision < manager.snapshot("op-1")["revision"]


def test_failed_retry_increments_attempt_revision_and_operation_identity(service):
    manager, resolver, transfer, _, _ = service
    manager.install("starter", "model-v1")
    failed_request = manager.snapshot("op-1")
    manager.advance("op-1", max_chunks=1)
    manager.pause("op-1")
    manager.resume("op-1")
    transfer.open = lambda request: TransferResponse(
        status=500,
        identity=None,
        chunks=iter(()),
    )
    failed = manager.advance("op-1")
    assert failed["state"] == "failed"
    failed_revision = failed["revision"]

    retried = manager.retry("op-1")

    assert retried["operation_id"] == failed_request["operation_id"]
    assert retried["attempt"] == 2
    assert retried["revision"] > failed_revision
    assert retried["state"] == "pending"
    assert retried["bytes_done"] == 0
    assert retried["error"] is None
    assert (
        resolver.root
        / "checkpoints"
        / ".kiyora-trash"
        / "partials"
        / "op-1"
        / "attempt-1"
    ).exists()


def test_retry_prepares_authority_before_changing_attempt_or_partial(tmp_path):
    content = b"retry-authority"
    resolver = Resolver(tmp_path)
    manager = ModelDownloadService(
        _catalog(content),
        resolver,
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "retry-auth",
    )
    manager.install("starter", "model-v1")
    manager.advance("retry-auth", max_chunks=1)
    manager.pause("retry-auth")
    manager.resume("retry-auth")
    manager.cancel("retry-auth")
    operation = manager._operations["retry-auth"]
    operation.state = "failed"
    partial = (
        tmp_path
        / "checkpoints"
        / ".kiyora-downloads"
        / "retry-auth"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )
    before = partial.read_bytes()
    resolver.overrides["checkpoints"] = ResolvedModelFolder(
        "checkpoints",
        tmp_path / "outside",
        tmp_path,
        "filesystem_authority_unknown",
    )

    with pytest.raises(ModelDownloadError):
        manager.retry("retry-auth")

    assert manager.snapshot("retry-auth")["attempt"] == 1
    assert manager.snapshot("retry-auth")["state"] == "failed"
    assert partial.read_bytes() == before
    assert not (
        tmp_path / "checkpoints" / ".kiyora-trash" / "partials" / "retry-auth"
    ).exists()


def test_grouped_progress_waits_for_every_required_file(tmp_path):
    content = b"multi-file"
    clock = Clock()
    base = _catalog(content)
    bundle = base.bundles[0]
    variant = bundle.variants[0]
    first = variant.artifacts[0]
    second = replace(
        first,
        id="vae",
        role="vae",
        destination="vae/model.vae.safetensors",
        source="model.vae.safetensors",
    )
    variant = replace(
        variant,
        artifacts=(first, second),
        source_bytes_total=first.source_bytes + second.source_bytes,
        disk_bytes_total=first.disk_bytes + second.disk_bytes,
    )
    catalog = replace(base, bundles=(replace(bundle, variants=(variant,)),))
    manager = ModelDownloadService(
        catalog,
        Resolver(tmp_path),
        Transfer(content, clock),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        clock=clock,
        operation_ids=lambda: "grouped",
    )
    manager.install("starter", "model-v1")

    partial = manager.advance("grouped", max_chunks=1)
    assert partial["state"] == "downloading"
    assert len(partial["files"]) == 2
    assert partial["bytes_total"] == len(content) * 2
    assert partial["bytes_done"] == 3
    assert partial["files"][1]["state"] == "pending"
    assert partial["files"][1]["bytes_rate"] is None

    ready = manager.advance("grouped")
    assert ready["state"] == "ready"
    assert all(item["state"] == "ready" for item in ready["files"])
    assert ready["bytes_done"] == len(content) * 2
    assert (tmp_path / "checkpoints" / "model.safetensors").read_bytes() == content
    assert (tmp_path / "vae" / "model.vae.safetensors").read_bytes() == content


def test_group_retry_reuses_published_file_and_downloads_failed_later_file(
    tmp_path,
):
    content = b"group-retry"
    base = _catalog(content)
    bundle = base.bundles[0]
    variant = bundle.variants[0]
    first = variant.artifacts[0]
    second = replace(
        first,
        id="vae",
        role="vae",
        source="model.vae.safetensors",
        destination="vae/model.vae.safetensors",
        url="https://secret.example/model.vae.safetensors?token=private",
    )
    variant = replace(
        variant,
        artifacts=(first, second),
        source_bytes_total=len(content) * 2,
        disk_bytes_total=len(content) * 2,
    )
    catalog = replace(base, bundles=(replace(bundle, variants=(variant,)),))

    class LaterFailsOnce:
        failed = False

        def open(self, request):
            if request.url.endswith("model.vae.safetensors?token=private") and not self.failed:
                self.failed = True
                return TransferResponse(status=503, identity=None, chunks=iter(()))
            return Transfer(content, Clock()).open(request)

    manager = ModelDownloadService(
        catalog,
        Resolver(tmp_path),
        LaterFailsOnce(),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "group-retry",
    )
    manager.install("starter", "model-v1")
    failed = manager.advance("group-retry")
    first_target = tmp_path / "checkpoints" / "model.safetensors"
    first_inode = first_target.stat().st_ino

    assert failed["state"] == "failed"
    assert failed["files"][0]["state"] == "ready"
    retried = manager.retry("group-retry")
    assert retried["attempt"] == 2
    assert retried["revision"] > failed["revision"]

    ready = manager.advance("group-retry")

    assert ready["state"] == "ready"
    assert first_target.read_bytes() == content
    assert first_target.stat().st_ino == first_inode
    assert (tmp_path / "vae" / "model.vae.safetensors").read_bytes() == content
    assert all(item["state"] == "ready" for item in ready["files"])


def test_nested_destination_alias_is_rejected_before_publication(tmp_path):
    content = b"nested"
    base = _catalog(content)
    bundle = base.bundles[0]
    variant = bundle.variants[0]
    variant = replace(
        variant,
        artifacts=(
            replace(
                variant.artifacts[0],
                destination="checkpoints/nested/model.safetensors",
            ),
        ),
    )
    catalog = replace(base, bundles=(replace(bundle, variants=(variant,)),))
    outside = tmp_path / "outside"
    outside.mkdir()

    class AliasingTransfer:
        def open(self, request):
            def chunks():
                yield content
                nested = tmp_path / "checkpoints" / "nested"
                nested.symlink_to(outside, target_is_directory=True)

            return TransferResponse(
                status=200,
                identity="source-v1",
                expected_size=len(content),
                chunks=chunks(),
            )

    manager = ModelDownloadService(
        catalog,
        Resolver(tmp_path),
        AliasingTransfer(),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "alias",
    )
    manager.install("starter", "model-v1")

    failed = manager.advance("alias")

    assert failed["state"] == "failed"
    assert failed["error"]["code"] == "DESTINATION_ALIAS"
    assert not (outside / "model.safetensors").exists()


def test_sidecar_alias_cannot_be_reused_after_pause(service):
    manager, resolver, _, _, _ = service
    manager.install("starter", "model-v1")
    manager.advance("op-1", max_chunks=1)
    manager.pause("op-1")
    sidecar = (
        resolver.root
        / "checkpoints"
        / ".kiyora-downloads"
        / "op-1"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part.json"
    )
    outside = resolver.root.parent / "outside-sidecar.json"
    outside.write_text("{}", encoding="utf-8")
    sidecar.unlink()
    sidecar.symlink_to(outside)
    manager.resume("op-1")

    failed = manager.advance("op-1")

    assert failed["error"]["code"] == "DESTINATION_ALIAS"
    assert outside.read_text(encoding="utf-8") == "{}"


def test_trash_moves_verified_files_without_hard_deletion(tmp_path):
    content = b"installed"
    catalog = _catalog(content)
    target = tmp_path / "checkpoints" / "model.safetensors"
    target.parent.mkdir(parents=True)
    target.write_bytes(content)
    manager = ModelDownloadService(
        catalog,
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "trash-1",
    )

    result = manager.trash("starter", "model-v1")
    trashed = (
        tmp_path
        / "checkpoints"
        / ".kiyora-trash"
        / "installed"
        / "trash-1"
        / "checkpoint"
        / "model.safetensors"
    )

    assert not target.exists()
    assert trashed.read_bytes() == content
    assert result["files"][0]["destination"] == "checkpoints/model.safetensors"
    assert result["operation_id"] == "trash-1"
    assert (
        tmp_path
        / "checkpoints"
        / ".kiyora-trash"
        / "installed"
        / "trash-1"
        / "receipt.json"
    ).is_file()


def test_trash_receipt_id_cannot_overwrite_previous_data(tmp_path):
    content = b"installed"
    target = tmp_path / "checkpoints" / "model.safetensors"
    target.parent.mkdir(parents=True)
    target.write_bytes(content)
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
    )
    manager.trash("starter", "model-v1", operation_id="same")
    target.write_bytes(content)
    trashed = (
        tmp_path
        / "checkpoints"
        / ".kiyora-trash"
        / "installed"
        / "same"
        / "checkpoint"
        / "model.safetensors"
    )
    before = trashed.read_bytes()

    with pytest.raises(ModelDownloadError, match="receipt"):
        manager.trash("starter", "model-v1", operation_id="same")

    assert target.read_bytes() == content
    assert trashed.read_bytes() == before


def test_trash_refuses_receipt_symlink_before_mutation(tmp_path):
    content = b"installed"
    target = tmp_path / "checkpoints" / "model.safetensors"
    target.parent.mkdir(parents=True)
    target.write_bytes(content)
    receipt = (
        tmp_path
        / "checkpoints"
        / ".kiyora-trash"
        / "installed"
        / "alias"
        / "receipt.json"
    )
    receipt.parent.mkdir(parents=True)
    outside = tmp_path / "outside-receipt.json"
    outside.write_text("unchanged", encoding="utf-8")
    receipt.symlink_to(outside)
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
    )

    with pytest.raises(ModelDownloadError):
        manager.trash("starter", "model-v1", operation_id="alias")

    assert target.read_bytes() == content
    assert outside.read_text(encoding="utf-8") == "unchanged"


def test_trash_rolls_back_prior_moves_if_later_move_fails(tmp_path, monkeypatch):
    content = b"installed"
    base = _catalog(content)
    bundle = base.bundles[0]
    variant = bundle.variants[0]
    second = replace(
        variant.artifacts[0],
        id="vae",
        role="vae",
        destination="vae/model.vae.safetensors",
        source="model.vae.safetensors",
    )
    variant = replace(
        variant,
        artifacts=(variant.artifacts[0], second),
        source_bytes_total=len(content) * 2,
        disk_bytes_total=len(content) * 2,
    )
    catalog = replace(base, bundles=(replace(bundle, variants=(variant,)),))
    first = tmp_path / "checkpoints" / "model.safetensors"
    second_target = tmp_path / "vae" / "model.vae.safetensors"
    first.parent.mkdir(parents=True)
    second_target.parent.mkdir(parents=True)
    first.write_bytes(content)
    second_target.write_bytes(content)
    real_link = model_downloads.os.link
    calls = 0

    def fail_second(source, target):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("injected")
        real_link(source, target)

    monkeypatch.setattr(model_downloads.os, "link", fail_second)
    manager = ModelDownloadService(
        catalog,
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
    )

    with pytest.raises(ModelDownloadError, match="restored"):
        manager.trash("starter", "model-v1", operation_id="rollback")

    assert first.read_bytes() == content
    assert second_target.read_bytes() == content
    assert not (
        tmp_path
        / "vae"
        / ".kiyora-trash"
        / "installed"
        / "rollback"
    ).exists()


def test_cancel_from_other_thread_is_prompt_and_prevents_publish(tmp_path):
    content = b"threaded"
    entered = threading.Event()
    release = threading.Event()
    target = tmp_path / "checkpoints" / "model.safetensors"

    class BlockingTransfer:
        def open(self, request):
            def chunks():
                entered.set()
                assert release.wait(2)
                yield content

            return TransferResponse(
                status=200,
                identity="source-v1",
                expected_size=len(content),
                chunks=chunks(),
            )

    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        BlockingTransfer(),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "thread-cancel",
    )
    manager.install("starter", "model-v1")
    result = {}
    worker = threading.Thread(
        target=lambda: result.setdefault("value", manager.advance("thread-cancel"))
    )
    worker.start()
    assert entered.wait(2)

    snapshot = manager.snapshot("thread-cancel")
    assert snapshot["state"] == "downloading"
    cancelled = manager.cancel("thread-cancel")
    assert cancelled["state"] == "cancelled"
    release.set()
    worker.join(2)

    assert not worker.is_alive()
    assert result["value"]["state"] == "cancelled"
    assert not target.exists()


def test_cancelled_operation_is_not_overwritten_by_close_failure(tmp_path):
    content = b"threaded-close"
    entered = threading.Event()
    release = threading.Event()

    class FailingClose:
        def open(self, request):
            def chunks():
                entered.set()
                assert release.wait(2)
                yield content

            def close():
                raise OSError("close failed")

            return TransferResponse(
                status=200,
                identity="source-v1",
                expected_size=len(content),
                chunks=chunks(),
                _close=close,
            )

    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        FailingClose(),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "cancel-close",
    )
    manager.install("starter", "model-v1")
    result = {}
    worker = threading.Thread(
        target=lambda: result.setdefault("value", manager.advance("cancel-close"))
    )
    worker.start()
    assert entered.wait(2)
    manager.cancel("cancel-close")
    release.set()
    worker.join(2)

    assert result["value"]["state"] == "cancelled"
    assert result["value"]["error"] is None
    assert not (tmp_path / "checkpoints" / "model.safetensors").exists()


@pytest.mark.parametrize("control", ["pause", "cancel"])
def test_control_at_precommit_boundary_prevents_publication(
    tmp_path,
    monkeypatch,
    control,
):
    content = b"precommit"
    entered = threading.Event()
    release = threading.Event()
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: f"precommit-{control}",
    )
    manager.install("starter", "model-v1")
    original_same_device = manager._same_device

    def block_last_same_device(target, staging):
        if staging.exists() and staging.stat().st_size == len(content):
            entered.set()
            assert release.wait(2)
        return original_same_device(target, staging)

    monkeypatch.setattr(manager, "_same_device", block_last_same_device)
    result = {}
    worker = threading.Thread(
        target=lambda: result.setdefault(
            "value",
            manager.advance(f"precommit-{control}"),
        )
    )
    worker.start()
    assert entered.wait(2)

    controlled = getattr(manager, control)(f"precommit-{control}")
    assert controlled["state"] == ("paused" if control == "pause" else "cancelled")
    release.set()
    worker.join(2)

    assert not worker.is_alive()
    assert result["value"]["state"] == controlled["state"]
    assert not (tmp_path / "checkpoints" / "model.safetensors").exists()


@pytest.mark.parametrize("active", [False, True])
def test_trash_preserves_artifacts_shared_with_another_variant(tmp_path, active):
    content = b"shared"
    catalog = _shared_catalog(content)
    for folder in ("a", "b", "text_encoders"):
        target = tmp_path / folder / (
            "unique.safetensors" if folder != "text_encoders" else "shared.safetensors"
        )
        target.parent.mkdir(parents=True)
        target.write_bytes(content)
    manager = ModelDownloadService(
        catalog,
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "other-active",
    )
    if active:
        manager.install("starter", "model-b")
        (tmp_path / "b" / "unique.safetensors").unlink()

    with pytest.raises(ModelDownloadError, match=r"shared|active"):
        manager.trash("starter", "model-a", operation_id="trash-shared")

    assert (tmp_path / "a" / "unique.safetensors").exists()
    assert (tmp_path / "text_encoders" / "shared.safetensors").exists()
    assert not (tmp_path / ".kiyora-trash").exists()
    assert not (tmp_path / "a" / ".kiyora-trash").exists()


def test_trash_single_installed_variant_removes_its_shared_artifact(tmp_path):
    content = b"shared"
    catalog = _shared_catalog(content)
    for folder in ("a", "text_encoders"):
        target = tmp_path / folder / (
            "unique.safetensors" if folder == "a" else "shared.safetensors"
        )
        target.parent.mkdir(parents=True)
        target.write_bytes(content)
    manager = ModelDownloadService(
        catalog,
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
    )

    manager.trash("starter", "model-a", operation_id="single-installed")

    assert not (tmp_path / "a" / "unique.safetensors").exists()
    assert not (tmp_path / "text_encoders" / "shared.safetensors").exists()


def test_trash_does_not_delete_receipt_created_by_a_competing_writer(
    tmp_path,
    monkeypatch,
):
    content = b"installed"
    target = tmp_path / "checkpoints" / "model.safetensors"
    target.parent.mkdir(parents=True)
    target.write_bytes(content)
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
    )
    original_open = Path.open
    collided = False

    def racing_open(path, mode="r", *args, **kwargs):
        nonlocal collided
        if path.name == "receipt.json" and "x" in mode and not collided:
            collided = True
            original_open(path, "w", encoding="utf-8").write("foreign receipt\n")
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", racing_open)

    with pytest.raises(ModelDownloadError, match="restored"):
        manager.trash("starter", "model-v1", operation_id="receipt-race")

    receipt = (
        target.parent
        / ".kiyora-trash"
        / "installed"
        / "receipt-race"
        / "receipt.json"
    )
    assert target.read_bytes() == content
    assert receipt.read_text(encoding="utf-8") == "foreign receipt\n"


def test_trash_rolls_back_link_when_source_unlink_fails(tmp_path, monkeypatch):
    content = b"installed"
    target = tmp_path / "checkpoints" / "model.safetensors"
    target.parent.mkdir(parents=True)
    target.write_bytes(content)
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
    )
    original_unlink = Path.unlink
    failed = False

    def fail_source_unlink(path, *args, **kwargs):
        nonlocal failed
        if path == target and not failed:
            failed = True
            raise OSError("injected unlink failure")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_source_unlink)

    with pytest.raises(ModelDownloadError, match="restored"):
        manager.trash("starter", "model-v1", operation_id="unlink-race")

    trash_file = (
        target.parent
        / ".kiyora-trash"
        / "installed"
        / "unlink-race"
        / "checkpoint"
        / target.name
    )
    assert target.read_bytes() == content
    assert not trash_file.exists()


def test_trash_reports_incomplete_rollback_truthfully(tmp_path, monkeypatch):
    content = b"installed"
    target = tmp_path / "checkpoints" / "model.safetensors"
    target.parent.mkdir(parents=True)
    target.write_bytes(content)
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
    )
    original_link = model_downloads.os.link
    calls = 0

    def fail_restore(source, destination):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("injected restore failure")
        return original_link(source, destination)

    monkeypatch.setattr(model_downloads.os, "link", fail_restore)
    original_open = Path.open
    raced = False

    def race_receipt(path, mode="r", *args, **kwargs):
        nonlocal raced
        if path.name == "receipt.json" and "x" in mode and not raced:
            raced = True
            original_open(path, "w", encoding="utf-8").write("foreign\n")
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", race_receipt)

    with pytest.raises(ModelDownloadError) as exc_info:
        manager.trash("starter", "model-v1", operation_id="rollback-incomplete")

    assert exc_info.value.code == "TRASH_ROLLBACK_FAILED"
    assert not target.exists()
    assert (
        target.parent
        / ".kiyora-trash"
        / "installed"
        / "rollback-incomplete"
        / "checkpoint"
        / target.name
    ).exists()


@pytest.mark.parametrize("sidecar_only", [False, True])
def test_retry_quarantines_owned_nonresumable_partial(
    tmp_path,
    monkeypatch,
    sidecar_only,
):
    content = b"retry-fresh"
    first = Transfer(content, Clock())
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        first,
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "retry-owned",
    )
    manager.install("starter", "model-v1")
    if sidecar_only:
        original_open = Path.open

        def fail_partial_open(path, mode="r", *args, **kwargs):
            if path.name.endswith(".part") and mode == "xb":
                raise OSError("injected partial open failure")
            return original_open(path, mode, *args, **kwargs)

        monkeypatch.setattr(Path, "open", fail_partial_open)
    else:
        first.open = lambda request: TransferResponse(
            status=200,
            identity=None,
            expected_size=len(content),
            chunks=iter((content[:3],)),
        )

    failed = manager.advance("retry-owned")
    assert failed["state"] == "failed"
    assert failed["can_retry"] is True
    monkeypatch.undo()
    manager.transfer = Transfer(content, Clock())

    retried = manager.retry("retry-owned")
    assert retried["state"] == "pending"
    assert retried["attempt"] == 2
    ready = manager.advance("retry-owned")

    assert ready["state"] == "ready"
    assert (tmp_path / "checkpoints" / "model.safetensors").read_bytes() == content
    assert (
        tmp_path
        / "checkpoints"
        / ".kiyora-trash"
        / "partials"
        / "retry-owned"
        / "attempt-1"
        / "checkpoint"
    ).exists()


def test_verify_retry_never_moves_staging_entries(tmp_path):
    manager = ModelDownloadService(
        _catalog(b"verify"),
        Resolver(tmp_path),
        Transfer(b"verify", Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "verify-retry",
    )
    manager.verify("starter", "model-v1")
    failed = manager.advance("verify-retry")
    assert failed["error"]["code"] == "FILE_MISSING"
    staging = (
        tmp_path
        / "checkpoints"
        / ".kiyora-downloads"
        / "verify-retry"
        / "attempt-1"
        / "checkpoint"
    )
    staging.mkdir(parents=True)
    unrelated = staging / "operator-note.txt"
    unrelated.write_text("keep", encoding="utf-8")

    retried = manager.retry("verify-retry")

    assert retried["state"] == "pending"
    assert unrelated.read_text(encoding="utf-8") == "keep"
    assert not (
        tmp_path
        / "checkpoints"
        / ".kiyora-trash"
        / "partials"
        / "verify-retry"
    ).exists()


def test_retry_moves_only_owned_entries_from_mixed_staging_directory(tmp_path):
    content = b"owned-partial"

    class IncompleteTransfer:
        def open(self, request):
            return TransferResponse(
                status=200,
                identity=None,
                expected_size=len(content),
                chunks=iter((b"owned",)),
            )

    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        IncompleteTransfer(),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "mixed-retry",
    )
    manager.install("starter", "model-v1")
    failed = manager.advance("mixed-retry")
    assert failed["error"]["code"] == "TRANSFER_INCOMPLETE"
    staging = (
        tmp_path
        / "checkpoints"
        / ".kiyora-downloads"
        / "mixed-retry"
        / "attempt-1"
        / "checkpoint"
    )
    unrelated = staging / "operator-note.txt"
    unrelated.write_text("keep", encoding="utf-8")

    manager.transfer = Transfer(content, Clock())
    retried = manager.retry("mixed-retry")
    assert retried["state"] == "pending"
    assert unrelated.read_text(encoding="utf-8") == "keep"
    trashed = (
        tmp_path
        / "checkpoints"
        / ".kiyora-trash"
        / "partials"
        / "mixed-retry"
        / "attempt-1"
        / "checkpoint"
    )
    assert (trashed / "model.safetensors.part").read_bytes() == b"owned"
    assert (trashed / "model.safetensors.part.json").is_file()

    ready = manager.advance("mixed-retry")
    assert ready["state"] == "ready"
    assert unrelated.read_text(encoding="utf-8") == "keep"


def test_retry_rejects_directory_occupying_owned_partial_path(
    tmp_path,
    monkeypatch,
):
    content = b"retry-fresh"
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "occupied-partial",
    )
    manager.install("starter", "model-v1")
    original_open = Path.open

    def fail_partial_open(path, mode="r", *args, **kwargs):
        if path.name.endswith(".part") and mode == "xb":
            raise OSError("injected open failure")
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_partial_open)
    failed = manager.advance("occupied-partial")
    assert failed["state"] == "failed"
    monkeypatch.undo()
    partial = (
        tmp_path
        / "checkpoints"
        / ".kiyora-downloads"
        / "occupied-partial"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )
    sidecar = partial.with_suffix(".part.json")
    partial.mkdir()
    note = partial / "operator-note.txt"
    note.write_text("keep", encoding="utf-8")

    with pytest.raises(ModelDownloadError, match="regular file"):
        manager.retry("occupied-partial")

    assert manager.snapshot("occupied-partial")["state"] == "failed"
    assert note.read_text(encoding="utf-8") == "keep"
    assert sidecar.is_file()


def test_retry_rejects_unacquired_zero_byte_partial_file(tmp_path, monkeypatch):
    content = b"retry-fresh"
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "occupied-empty",
    )
    manager.install("starter", "model-v1")
    original_open = Path.open

    def fail_partial_open(path, mode="r", *args, **kwargs):
        if path.name.endswith(".part") and mode == "xb":
            raise OSError("injected open failure")
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_partial_open)
    assert manager.advance("occupied-empty")["state"] == "failed"
    monkeypatch.undo()
    partial = (
        tmp_path
        / "checkpoints"
        / ".kiyora-downloads"
        / "occupied-empty"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )
    partial.write_bytes(b"")

    with pytest.raises(ModelDownloadError, match="owned metadata"):
        manager.retry("occupied-empty")

    assert partial.is_file()
    assert partial.stat().st_size == 0
    assert manager.snapshot("occupied-empty")["state"] == "failed"


def test_pause_at_zero_bytes_resumes_owned_file_on_same_attempt(tmp_path):
    content = b"zero-byte-resume"
    entered = threading.Event()
    release = threading.Event()
    normal = Transfer(content, Clock())

    class BlockingFirstTransfer:
        calls = 0

        def open(self, request):
            self.calls += 1
            if self.calls > 1:
                return normal.open(request)

            def chunks():
                entered.set()
                assert release.wait(2)
                yield content

            return TransferResponse(
                status=200,
                identity="source-v1",
                expected_size=len(content),
                chunks=chunks(),
                _close=lambda: None,
            )

    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        BlockingFirstTransfer(),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "zero-pause",
    )
    manager.install("starter", "model-v1")
    result = {}
    worker = threading.Thread(
        target=lambda: result.setdefault("value", manager.advance("zero-pause"))
    )
    worker.start()
    assert entered.wait(2)

    paused = manager.pause("zero-pause")
    assert paused["bytes_done"] == 0
    assert paused["state"] == "paused"
    release.set()
    worker.join(2)
    assert not worker.is_alive()
    assert result["value"]["state"] == "paused"

    resumed = manager.resume("zero-pause")
    assert resumed["attempt"] == 1
    ready = manager.advance("zero-pause")

    assert ready["state"] == "ready"
    assert ready["attempt"] == 1
    assert ready["files"][0]["partial_reused"] is True
    assert (tmp_path / "checkpoints" / "model.safetensors").read_bytes() == content


def _replace_file(path, data):
    # Create the replacement before releasing the original so the inode differs.
    swap = path.with_name(path.name + ".swap")
    swap.write_bytes(data)
    os.replace(swap, path)


def test_resume_rejects_replaced_acquired_partial_before_append(service):
    manager, resolver, _, _, _ = service
    manager.install("starter", "model-v1")
    paused = manager.advance("op-1", max_chunks=1)
    assert paused["state"] == "downloading"
    manager.pause("op-1")
    manager.resume("op-1")
    partial = (
        resolver.root
        / "checkpoints"
        / ".kiyora-downloads"
        / "op-1"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )
    replacement = b"replacement"
    _replace_file(partial, replacement)

    failed = manager.advance("op-1")

    assert failed["state"] == "failed"
    assert failed["error"]["code"] == "PARTIAL_OWNERSHIP_MISMATCH"
    assert partial.read_bytes() == replacement


def test_publication_rejects_replaced_acquired_partial(tmp_path, monkeypatch):
    content = b"publish-owned"
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "publish-owned",
    )
    manager.install("starter", "model-v1")
    original_same_device = manager._same_device
    replaced = False

    def replace_at_publish(target, staging):
        nonlocal replaced
        if (
            not replaced
            and staging.exists()
            and staging.stat().st_size == len(content)
        ):
            replaced = True
            _replace_file(staging, b"replacement!!")
        return original_same_device(target, staging)

    monkeypatch.setattr(manager, "_same_device", replace_at_publish)
    failed = manager.advance("publish-owned")
    partial = (
        tmp_path
        / "checkpoints"
        / ".kiyora-downloads"
        / "publish-owned"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )

    assert failed["state"] == "failed"
    assert failed["error"]["code"] == "PARTIAL_OWNERSHIP_MISMATCH"
    assert partial.read_bytes() == b"replacement!!"
    assert not (tmp_path / "checkpoints" / "model.safetensors").exists()


def test_publication_commit_rejects_replacement_during_link(tmp_path, monkeypatch):
    content = b"publish-commit"
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "publish-link",
    )
    manager.install("starter", "model-v1")
    partial = (
        tmp_path
        / "checkpoints"
        / ".kiyora-downloads"
        / "publish-link"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )
    original_link = model_downloads.os.link
    replaced = False

    def replace_before_commit_link(source, target):
        nonlocal replaced
        if target.name.endswith(".commit") and not replaced:
            replaced = True
            _replace_file(source, b"foreign")
        return original_link(source, target)

    monkeypatch.setattr(model_downloads.os, "link", replace_before_commit_link)
    failed = manager.advance("publish-link")

    assert failed["state"] == "failed"
    assert failed["error"]["code"] == "PUBLISH_ROLLBACK_FAILED"
    assert partial.read_bytes() == b"foreign"
    assert partial.with_suffix(".part.commit").read_bytes() == b"foreign"
    assert not (tmp_path / "checkpoints" / "model.safetensors").exists()


def test_publication_preserves_replacement_after_successful_commit_link(
    tmp_path,
    monkeypatch,
):
    content = b"publish-after-link"
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "publish-after-link",
    )
    manager.install("starter", "model-v1")
    partial = (
        tmp_path
        / "checkpoints"
        / ".kiyora-downloads"
        / "publish-after-link"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )
    commit = partial.with_suffix(".part.commit")
    original_link = model_downloads.os.link
    replaced = False

    def replace_after_commit_link(source, target):
        nonlocal replaced
        result = original_link(source, target)
        if target == commit and not replaced:
            replaced = True
            _replace_file(target, b"foreign-commit")
        return result

    monkeypatch.setattr(model_downloads.os, "link", replace_after_commit_link)
    failed = manager.advance("publish-after-link")

    assert failed["state"] == "failed"
    assert failed["error"]["code"] in {
        "PARTIAL_OWNERSHIP_MISMATCH",
        "PUBLISH_ROLLBACK_FAILED",
    }
    assert partial.read_bytes() == content
    assert commit.read_bytes() == b"foreign-commit"
    assert not (tmp_path / "checkpoints" / "model.safetensors").exists()


def test_repair_preserves_destination_when_commit_becomes_symlink(
    tmp_path,
    monkeypatch,
):
    content = b"verified-repair"
    original = b"installed-original"
    target = tmp_path / "checkpoints" / "model.safetensors"
    target.parent.mkdir(parents=True)
    target.write_bytes(original)
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "repair-symlink",
    )
    manager.repair("starter", "model-v1")
    partial = (
        tmp_path
        / "checkpoints"
        / ".kiyora-downloads"
        / "repair-symlink"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )
    commit = partial.with_suffix(".part.commit")
    original_link = model_downloads.os.link
    substituted = False

    def substitute_commit_symlink(source, destination):
        nonlocal substituted
        result = original_link(source, destination)
        if destination == commit and not substituted:
            substituted = True
            destination.unlink()
            destination.symlink_to(source)
        return result

    monkeypatch.setattr(model_downloads.os, "link", substitute_commit_symlink)
    failed = manager.advance("repair-symlink")

    assert failed["state"] == "failed"
    assert failed["error"]["code"] in {
        "PARTIAL_OWNERSHIP_MISMATCH",
        "PUBLISH_ROLLBACK_FAILED",
    }
    assert target.read_bytes() == original
    assert partial.read_bytes() == content
    assert commit.is_symlink()
    assert commit.resolve() == partial.resolve()
    assert not partial.with_suffix(".part.previous").exists()


def test_repair_preserves_destination_with_occupied_private_recovery(
    tmp_path,
    monkeypatch,
):
    content = b"verified-repair"
    original = b"installed-original"
    target = tmp_path / "checkpoints" / "model.safetensors"
    target.parent.mkdir(parents=True)
    target.write_bytes(original)
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "repair-occupied-recovery",
    )
    manager.repair("starter", "model-v1")
    partial = (
        tmp_path
        / "checkpoints"
        / ".kiyora-downloads"
        / "repair-occupied-recovery"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )
    commit = partial.with_suffix(".part.commit")
    backup = partial.with_suffix(".part.previous")
    recovery = partial.with_suffix(".part.commit-unknown")
    original_link = model_downloads.os.link
    sabotaged = False

    def sabotage_during_backup(source, destination):
        result = original_link(source, destination)
        nonlocal sabotaged
        if destination == backup and not sabotaged:
            sabotaged = True
            (recovery / "entry").write_bytes(b"foreign-entry")
            commit.unlink()
            commit.symlink_to(partial)
        return result

    monkeypatch.setattr(model_downloads.os, "link", sabotage_during_backup)
    failed = manager.advance("repair-occupied-recovery")

    assert failed["state"] == "failed"
    assert failed["error"]["code"] in {
        "PARTIAL_OWNERSHIP_MISMATCH",
        "PUBLISH_ROLLBACK_FAILED",
    }
    assert target.read_bytes() == original
    assert partial.read_bytes() == content
    assert commit.is_symlink()
    assert (recovery / "entry").read_bytes() == b"foreign-entry"
    assert not backup.exists()


def test_repair_preserves_preexisting_empty_recovery_directory(
    tmp_path,
):
    content = b"verified-repair"
    original = b"installed-original"
    target = tmp_path / "checkpoints" / "model.safetensors"
    target.parent.mkdir(parents=True)
    target.write_bytes(original)
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "repair-existing-recovery",
    )
    manager.repair("starter", "model-v1")
    partial = (
        tmp_path
        / "checkpoints"
        / ".kiyora-downloads"
        / "repair-existing-recovery"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )
    recovery = partial.with_suffix(".part.commit-unknown")
    recovery.mkdir(parents=True)
    inode = recovery.stat().st_ino

    failed = manager.advance("repair-existing-recovery")

    assert failed["state"] == "failed"
    assert failed["error"]["code"] == "PUBLISH_RECOVERY_EXISTS"
    assert recovery.is_dir()
    assert recovery.stat().st_ino == inode
    assert target.read_bytes() == original


def test_repair_quarantines_post_swap_commit_substitution(
    tmp_path,
    monkeypatch,
):
    content = b"verified-repair"
    original = b"installed-original"
    target = tmp_path / "checkpoints" / "model.safetensors"
    target.parent.mkdir(parents=True)
    target.write_bytes(original)
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "repair-post-swap",
    )
    manager.repair("starter", "model-v1")
    partial = (
        tmp_path
        / "checkpoints"
        / ".kiyora-downloads"
        / "repair-post-swap"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )
    recovery_entry = partial.with_suffix(".part.commit-unknown") / "entry"
    original_replace = model_downloads.os.replace
    substituted = False

    def substitute_at_swap(source, destination):
        nonlocal substituted
        if (
            source.name.endswith(".commit")
            and destination == target
            and not substituted
        ):
            substituted = True
            source.unlink()
            source.symlink_to(partial)
        return original_replace(source, destination)

    monkeypatch.setattr(model_downloads.os, "replace", substitute_at_swap)
    failed = manager.advance("repair-post-swap")

    assert failed["state"] == "failed"
    assert failed["error"]["code"] == "PARTIAL_OWNERSHIP_MISMATCH"
    assert target.read_bytes() == original
    assert partial.read_bytes() == content
    assert recovery_entry.is_symlink()
    assert not target.is_symlink()


def test_repair_final_hash_failure_restores_verified_previous_target(
    tmp_path,
    monkeypatch,
):
    content = b"verified-repair"
    original = b"installed-original"
    target = tmp_path / "checkpoints" / "model.safetensors"
    target.parent.mkdir(parents=True)
    target.write_bytes(original)
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "repair-final-hash",
    )
    manager.repair("starter", "model-v1")
    original_replace = model_downloads.os.replace
    corrupted = False

    def corrupt_after_swap(source, destination):
        nonlocal corrupted
        result = original_replace(source, destination)
        if (
            destination == target
            and source.name.endswith(".commit")
            and not corrupted
        ):
            corrupted = True
            destination.write_bytes(b"corrupt-after-swap")
        return result

    monkeypatch.setattr(model_downloads.os, "replace", corrupt_after_swap)
    failed = manager.advance("repair-final-hash")

    partial = (
        tmp_path
        / "checkpoints"
        / ".kiyora-downloads"
        / "repair-final-hash"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )
    assert failed["state"] == "failed"
    assert failed["error"]["code"] == "PUBLISH_VERIFY_FAILED"
    assert target.read_bytes() == original
    assert partial.read_bytes() == b"corrupt-after-swap"
    assert not partial.with_suffix(".part.previous").exists()


def test_repair_final_verification_exception_restores_previous_target(
    tmp_path,
    monkeypatch,
):
    content = b"verified-repair"
    original = b"installed-original"
    target = tmp_path / "checkpoints" / "model.safetensors"
    target.parent.mkdir(parents=True)
    target.write_bytes(original)
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "repair-final-exception",
    )
    manager.repair("starter", "model-v1")
    original_replace = model_downloads.os.replace
    original_verify = manager._verify_path
    swapped = False

    def mark_swap(source, destination):
        nonlocal swapped
        result = original_replace(source, destination)
        if source.name.endswith(".commit") and destination == target:
            swapped = True
        return result

    def fail_final_verify(path, artifact):
        if swapped and path == target:
            raise OSError("injected final verification failure")
        return original_verify(path, artifact)

    monkeypatch.setattr(model_downloads.os, "replace", mark_swap)
    monkeypatch.setattr(manager, "_verify_path", fail_final_verify)
    failed = manager.advance("repair-final-exception")

    assert failed["state"] == "failed"
    assert failed["error"]["code"] == "TRANSFER_FAILED"
    assert target.read_bytes() == original
    assert not target.is_symlink()


@pytest.mark.parametrize("action", ["install", "repair"])
def test_metadata_cleanup_failure_retry_preserves_published_result(
    tmp_path,
    action,
):
    content = b"metadata-retry"
    target = tmp_path / "checkpoints" / "model.safetensors"
    target.parent.mkdir(parents=True)
    if action == "repair":
        target.write_bytes(b"previous")
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: f"metadata-{action}",
    )
    getattr(manager, action)("starter", "model-v1")
    partial = (
        tmp_path
        / "checkpoints"
        / ".kiyora-downloads"
        / f"metadata-{action}"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )
    metadata_target = (
        target.parent
        / ".kiyora-trash"
        / "metadata"
        / f"metadata-{action}"
        / "attempt-1"
        / "model.safetensors.part.json"
    )
    metadata_target.parent.mkdir(parents=True)
    metadata_target.write_bytes(b"foreign-metadata")

    failed = manager.advance(f"metadata-{action}")

    assert failed["state"] == "failed"
    assert failed["error"]["code"] == "TRASH_DESTINATION_EXISTS"
    assert target.read_bytes() == content
    assert partial.read_bytes() == content
    assert metadata_target.read_bytes() == b"foreign-metadata"

    metadata_target.unlink()
    retried = manager.retry(f"metadata-{action}")
    assert retried["attempt"] == 2
    ready = manager.advance(f"metadata-{action}")

    assert ready["state"] == "ready"
    assert ready["files"][0]["state"] == "ready"
    assert target.read_bytes() == content


@pytest.mark.parametrize("action", ["install", "repair"])
def test_partial_cleanup_failure_retry_reconciles_published_result(
    tmp_path,
    monkeypatch,
    action,
):
    content = b"partial-cleanup-retry"
    target = tmp_path / "checkpoints" / "model.safetensors"
    target.parent.mkdir(parents=True)
    if action == "repair":
        target.write_bytes(b"previous")
    transfer = Transfer(content, Clock())
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        transfer,
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: f"partial-{action}",
    )
    getattr(manager, action)("starter", "model-v1")
    partial = (
        tmp_path
        / "checkpoints"
        / ".kiyora-downloads"
        / f"partial-{action}"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )
    sidecar = partial.with_suffix(".part.json")
    original_unlink = Path.unlink
    failed_once = False

    def fail_partial_unlink(path, *args, **kwargs):
        nonlocal failed_once
        if path == partial and not failed_once:
            failed_once = True
            raise PermissionError("injected partial cleanup failure")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_partial_unlink)
    failed = manager.advance(f"partial-{action}")

    assert failed["state"] == "failed"
    assert failed["error"]["code"] == "TRANSFER_FAILED"
    assert target.read_bytes() == content
    assert partial.read_bytes() == content
    assert not sidecar.exists()

    monkeypatch.undo()
    opens = len(transfer.requests)
    retried = manager.retry(f"partial-{action}")
    assert retried["attempt"] == 2
    ready = manager.advance(f"partial-{action}")

    assert ready["state"] == "ready"
    assert ready["files"][0]["state"] == "ready"
    assert target.read_bytes() == content
    assert len(transfer.requests) == opens
    assert not partial.exists()


def test_publication_preserves_competing_commit_path(tmp_path, monkeypatch):
    content = b"publish-collision"
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "publish-collision",
    )
    manager.install("starter", "model-v1")
    partial = (
        tmp_path
        / "checkpoints"
        / ".kiyora-downloads"
        / "publish-collision"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )
    commit = partial.with_suffix(".part.commit")
    original_link = model_downloads.os.link
    collided = False

    def collide_at_commit(source, target):
        nonlocal collided
        if target == commit and not collided:
            collided = True
            target.write_bytes(b"foreign-commit")
        return original_link(source, target)

    monkeypatch.setattr(model_downloads.os, "link", collide_at_commit)
    failed = manager.advance("publish-collision")

    assert failed["state"] == "failed"
    assert failed["error"]["code"] == "PARTIAL_COMMIT_EXISTS"
    assert partial.read_bytes() == content
    assert commit.read_bytes() == b"foreign-commit"
    assert not (tmp_path / "checkpoints" / "model.safetensors").exists()


def test_publication_preserves_owned_commit_when_rollback_cannot_restore(
    tmp_path,
    monkeypatch,
):
    content = b"publish-rollback"
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "publish-rollback",
    )
    manager.install("starter", "model-v1")
    partial = (
        tmp_path
        / "checkpoints"
        / ".kiyora-downloads"
        / "publish-rollback"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )
    commit = partial.with_suffix(".part.commit")
    original_link = model_downloads.os.link

    def fail_target_and_restore(source, target):
        if target.parent.name == "checkpoints" and target.name == "model.safetensors":
            _replace_file(partial, b"foreign-staging")
            raise OSError("injected target link failure")
        if source == commit and target == partial:
            raise OSError("injected restore failure")
        return original_link(source, target)

    monkeypatch.setattr(model_downloads.os, "link", fail_target_and_restore)
    failed = manager.advance("publish-rollback")

    assert failed["state"] == "failed"
    assert failed["error"]["code"] == "PUBLISH_ROLLBACK_FAILED"
    assert partial.read_bytes() == b"foreign-staging"
    assert commit.read_bytes() == content
    assert not (tmp_path / "checkpoints" / "model.safetensors").exists()


def test_retry_partial_trash_never_overwrites_existing_exact_entry(tmp_path):
    content = b"retry-no-clobber"

    class IncompleteTransfer:
        def open(self, request):
            return TransferResponse(
                status=200,
                identity=None,
                expected_size=len(content),
                chunks=iter((b"owned",)),
            )

    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        IncompleteTransfer(),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "retry-no-clobber",
    )
    manager.install("starter", "model-v1")
    assert manager.advance("retry-no-clobber")["state"] == "failed"
    partial = (
        tmp_path
        / "checkpoints"
        / ".kiyora-downloads"
        / "retry-no-clobber"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )
    sidecar = partial.with_suffix(".part.json")
    trash_file = (
        tmp_path
        / "checkpoints"
        / ".kiyora-trash"
        / "partials"
        / "retry-no-clobber"
        / "attempt-1"
        / "checkpoint"
        / partial.name
    )
    trash_file.parent.mkdir(parents=True)
    trash_file.write_bytes(b"foreign")

    with pytest.raises(ModelDownloadError, match="already exists"):
        manager.retry("retry-no-clobber")

    assert partial.read_bytes() == b"owned"
    assert sidecar.is_file()
    assert trash_file.read_bytes() == b"foreign"


def test_retry_partial_rollback_never_overwrites_reoccupied_source(
    tmp_path,
    monkeypatch,
):
    content = b"retry-rollback"

    class IncompleteTransfer:
        def open(self, request):
            return TransferResponse(
                status=200,
                identity=None,
                expected_size=len(content),
                chunks=iter((b"owned",)),
            )

    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        IncompleteTransfer(),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "retry-rollback",
    )
    manager.install("starter", "model-v1")
    assert manager.advance("retry-rollback")["state"] == "failed"
    partial = (
        tmp_path
        / "checkpoints"
        / ".kiyora-downloads"
        / "retry-rollback"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )
    sidecar = partial.with_suffix(".part.json")
    original_unlink = Path.unlink
    injected = False

    def reoccupy_before_sidecar_failure(path, *args, **kwargs):
        nonlocal injected
        if path == sidecar and not injected:
            injected = True
            partial.write_bytes(b"foreign")
            raise OSError("injected sidecar unlink failure")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", reoccupy_before_sidecar_failure)

    with pytest.raises(ModelDownloadError) as exc_info:
        manager.retry("retry-rollback")

    trashed_partial = (
        tmp_path
        / "checkpoints"
        / ".kiyora-trash"
        / "partials"
        / "retry-rollback"
        / "attempt-1"
        / "checkpoint"
        / partial.name
    )
    assert exc_info.value.code == "PARTIAL_ROLLBACK_FAILED"
    assert partial.read_bytes() == b"foreign"
    assert trashed_partial.read_bytes() == b"owned"
    assert sidecar.is_file()
    assert manager.snapshot("retry-rollback")["state"] == "failed"


def test_retry_rejects_replaced_acquired_regular_file(tmp_path):
    content = b"owned-before-replacement"

    class IncompleteTransfer:
        def open(self, request):
            return TransferResponse(
                status=200,
                identity=None,
                expected_size=len(content),
                chunks=iter((content[:5],)),
            )

    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        IncompleteTransfer(),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "retry-replaced",
    )
    manager.install("starter", "model-v1")
    assert manager.advance("retry-replaced")["state"] == "failed"
    partial = (
        tmp_path
        / "checkpoints"
        / ".kiyora-downloads"
        / "retry-replaced"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )
    replacement = b"foreign-regular-file"
    _replace_file(partial, replacement)

    with pytest.raises(ModelDownloadError, match="replaced"):
        manager.retry("retry-replaced")

    assert partial.read_bytes() == replacement
    assert manager.snapshot("retry-replaced")["state"] == "failed"
    assert not (
        tmp_path
        / "checkpoints"
        / ".kiyora-trash"
        / "partials"
        / "retry-replaced"
    ).exists()


def test_retry_trash_rejects_replacement_during_link(tmp_path, monkeypatch):
    content = b"retry-during-link"

    class IncompleteTransfer:
        def open(self, request):
            return TransferResponse(
                status=200,
                identity=None,
                expected_size=len(content),
                chunks=iter((b"owned",)),
            )

    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        IncompleteTransfer(),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "retry-link-race",
    )
    manager.install("starter", "model-v1")
    assert manager.advance("retry-link-race")["state"] == "failed"
    partial = (
        tmp_path
        / "checkpoints"
        / ".kiyora-downloads"
        / "retry-link-race"
        / "attempt-1"
        / "checkpoint"
        / "model.safetensors.part"
    )
    original_link = model_downloads.os.link
    replaced = False

    def replace_before_trash_link(source, target):
        nonlocal replaced
        if ".kiyora-trash" in target.parts and source == partial and not replaced:
            replaced = True
            _replace_file(source, b"foreign")
        return original_link(source, target)

    monkeypatch.setattr(model_downloads.os, "link", replace_before_trash_link)

    with pytest.raises(ModelDownloadError, match="replaced during retry cleanup"):
        manager.retry("retry-link-race")

    assert partial.read_bytes() == b"foreign"
    assert manager.snapshot("retry-link-race")["state"] == "failed"
    assert not (
        tmp_path
        / "checkpoints"
        / ".kiyora-trash"
        / "partials"
        / "retry-link-race"
    ).exists()


def test_trash_ignores_unresolvable_disjoint_variant(tmp_path):
    content = b"shared"
    catalog = _shared_catalog(content)
    bundle = catalog.bundles[0]
    selected, peer = bundle.variants
    peer = replace(peer, artifacts=(peer.artifacts[0],))
    catalog = replace(
        catalog,
        bundles=(replace(bundle, variants=(selected, peer)),),
    )
    unavailable = ResolvedModelFolder(
        "b",
        tmp_path / "outside" / "b",
        tmp_path / "authorized",
        "verified_local",
    )
    for folder in ("a", "text_encoders"):
        target = tmp_path / folder / (
            "unique.safetensors" if folder == "a" else "shared.safetensors"
        )
        target.parent.mkdir(parents=True)
        target.write_bytes(content)
    manager = ModelDownloadService(
        catalog,
        Resolver(tmp_path, b=unavailable),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
    )

    receipt = manager.trash("starter", "model-a", operation_id="disjoint")

    assert receipt["variant_id"] == "model-a"
    assert not (tmp_path / "a" / "unique.safetensors").exists()
    assert not (tmp_path / "text_encoders" / "shared.safetensors").exists()


def test_trash_fails_closed_for_unresolvable_shared_variant(tmp_path):
    content = b"shared"
    catalog = _shared_catalog(content)
    unavailable = ResolvedModelFolder(
        "text_encoders",
        tmp_path / "outside" / "text_encoders",
        tmp_path / "authorized",
        "verified_local",
    )

    class FailingSharedResolver(Resolver):
        shared_resolves = 0

        def resolve(self, folder):
            if folder == "text_encoders":
                self.shared_resolves += 1
                if self.shared_resolves > 1:
                    return unavailable
            return super().resolve(folder)

    for folder in ("a", "text_encoders"):
        target = tmp_path / folder / (
            "unique.safetensors" if folder == "a" else "shared.safetensors"
        )
        target.parent.mkdir(parents=True)
        target.write_bytes(content)
    manager = ModelDownloadService(
        catalog,
        FailingSharedResolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
    )

    with pytest.raises(ModelDownloadError, match="potentially shared"):
        manager.trash("starter", "model-a", operation_id="shared-unknown")

    assert (tmp_path / "a" / "unique.safetensors").read_bytes() == content
    assert (
        tmp_path / "text_encoders" / "shared.safetensors"
    ).read_bytes() == content


def test_snapshot_exposes_aggregate_verifying_state(tmp_path):
    content = b"verifying"
    manager: ModelDownloadService
    verifying = threading.Event()
    release = threading.Event()
    original = ModelDownloadService._verify_path

    def inspect_during_verify(self, path, artifact):
        with manager._lock:
            state = manager._operations["verify-state"].state
        if state == "verifying":
            verifying.set()
            assert release.wait(2)
        return original(self, path, artifact)

    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
        operation_ids=lambda: "verify-state",
    )
    manager._verify_path = inspect_during_verify.__get__(manager, ModelDownloadService)
    manager.install("starter", "model-v1")
    result = {}
    worker = threading.Thread(
        target=lambda: result.setdefault("value", manager.advance("verify-state"))
    )
    worker.start()
    assert verifying.wait(2)
    assert manager.snapshot("verify-state")["state"] == "verifying"
    release.set()
    worker.join(2)

    assert result["value"]["state"] == "ready"


def test_trash_refuses_any_unverified_file_before_mutating_group(tmp_path):
    content = b"installed"
    target = tmp_path / "checkpoints" / "model.safetensors"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"corrupt")
    manager = ModelDownloadService(
        _catalog(content),
        Resolver(tmp_path),
        Transfer(content, Clock()),
        capacity_probe=lambda path, required: CapacityStatus(1000, True),
    )

    with pytest.raises(ModelDownloadError, match="verified"):
        manager.trash("starter", "model-v1")

    assert target.read_bytes() == b"corrupt"
    assert not (target.parent / ".kiyora-trash").exists()


@pytest.mark.parametrize("operation_id", ["../escape", "/absolute", ""])
def test_operation_id_must_be_canonical(tmp_path, operation_id):
    manager = ModelDownloadService(
        _catalog(b"model"),
        Resolver(tmp_path),
        Transfer(b"model", Clock()),
        operation_ids=lambda: "generated",
    )

    with pytest.raises(ModelDownloadError, match="canonical"):
        manager.install("starter", "model-v1", operation_id=operation_id)


def test_recent_operations_summary_is_bounded_and_sanitized(service):
    manager, _, _, _, _ = service
    manager.install("starter", "model-v1")
    pending = manager.recent_operations(limit=10)
    assert pending == [{
        "operation_id": "op-1",
        "kind": "model",
        "variant_id": "model-v1",
        "state": "pending",
        "action": "install",
        "error_code": None,
        "error_message": None,
    }]
    raw = json.dumps(pending)
    assert "secret.example" not in raw and "/models/" not in raw
    manager.advance("op-1")
    assert manager.recent_operations(limit=10) == []
