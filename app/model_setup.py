from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import os
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from . import (
    config,
    db,
    engine_discovery,
    engine_setup,
    hardware,
    rating_policy,
    setup_guidance,
)
from .comfy_runtime import (
    MACOS_MPS_RUNTIME_ID,
    ComfyRuntimeError,
    ComfyRuntimeManager,
    RuntimeDescriptor,
    RuntimeDetection,
    mps_renderer_devices_verified,
    resolve_model_folder,
)
from .engines import stable_diffusion_cpp_runtime as sdcpp_runtime
from .llm_runtime import (
    LlmOperation,
    LlmRuntimeCancelled,
    LlmRuntimeError,
    LlmRuntimeManager,
)
from .logging_setup import log
from .model_catalog import Catalog, Variant, load_catalog
from .model_downloads import (
    ModelDownloadError,
    ModelDownloadService,
    ModelTransfer,
    ResolvedModelFolder,
    TransferRequest,
    TransferResponse,
    verified_artifact_identity,
)

MODEL_CREATE_ACTIONS = {"install", "verify", "repair"}
MODEL_CONTROL_ACTIONS = {"pause", "resume", "cancel", "retry", "advance"}


class SetupModelError(RuntimeError):
    def __init__(self, code: str, message: str, *, status_code: int = 409):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code

    def public(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


class HttpModelTransfer:
    def __init__(
        self,
        *,
        timeout: float = 60.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.timeout = timeout
        self.transport = transport

    def open(self, request: TransferRequest) -> TransferResponse:
        client = httpx.Client(
            timeout=self.timeout,
            follow_redirects=True,
            transport=self.transport,
        )
        headers = {"Range": f"bytes={request.range_start}-"}
        if request.identity:
            headers["If-Range"] = request.identity
        hostname = (urlsplit(request.url).hostname or "").lower()
        token = os.getenv("HF_TOKEN", "").strip() or os.getenv(
            "HUGGING_FACE_HUB_TOKEN",
            "",
        ).strip()
        if token and (
            hostname == "huggingface.co"
            or hostname.endswith(".huggingface.co")
        ):
            headers["Authorization"] = f"Bearer {token}"
        try:
            response = client.send(
                client.build_request("GET", request.url, headers=headers),
                stream=True,
            )
        except httpx.HTTPError as exc:
            client.close()
            raise ModelDownloadError(
                "TRANSFER_UNAVAILABLE",
                "The model source could not be opened safely; retry when it is available.",
            ) from exc
        content_range = response.headers.get("Content-Range", "")
        range_start = None
        range_end = None
        range_total = None
        if content_range.startswith("bytes "):
            span, _, total = content_range.removeprefix("bytes ").partition("/")
            start, separator, end = span.partition("-")
            if separator and start.isdigit() and end.isdigit():
                range_start = int(start)
                range_end = int(end)
            if total.isdigit():
                range_total = int(total)
        expected_size = range_total
        if expected_size is None:
            content_length = response.headers.get("Content-Length", "")
            if content_length.isdigit():
                expected_size = int(content_length)
        def safe_chunks():
            try:
                yield from response.iter_bytes(64 * 1024)
            except httpx.HTTPError as exc:
                raise ModelDownloadError(
                    "TRANSFER_INTERRUPTED",
                    "The model source interrupted the transfer; retry can resume safely.",
                ) from exc

        return TransferResponse(
            status=response.status_code,
            identity=response.headers.get("etag"),
            chunks=safe_chunks(),
            expected_size=expected_size,
            range_start=range_start,
            range_end=range_end,
            range_total=range_total,
            _close=lambda: (response.close(), client.close()),
        )


class NativeModelFolderResolver:
    """Folders under Kiyora's models root, which sd-server reads directly.

    Writing there does not depend on any ComfyUI runtime check.
    """

    def __init__(self, models_root: Path) -> None:
        self.models_root = models_root

    def resolve(self, folder: str) -> ResolvedModelFolder:
        resolved = resolve_model_folder(
            RuntimeDescriptor(
                kind="managed",
                url=config.SDCPP_URL,
                models_root=self.models_root,
                filesystem_authority="verified_local",
            ),
            folder,
        )
        if not resolved.installable or not resolved.selected_path:
            raise ModelDownloadError(
                f"FOLDER_{resolved.reason_code.upper()}",
                "The stable-diffusion.cpp model folder is not safely writable.",
            )
        return ResolvedModelFolder(
            folder=resolved.folder,
            path=Path(resolved.selected_path),
            authorized_root=self.models_root,
            filesystem_authority=resolved.filesystem_authority,
            remote=False,
        )

    resolve_for_sizing = resolve


class RuntimeModelFolderResolver:
    def __init__(
        self,
        runtime_manager: ComfyRuntimeManager,
    ) -> None:
        self.runtime_manager = runtime_manager
        self._detection: RuntimeDetection | None = None
        self._descriptor = None
        self._planned_models_root: Path | None = None

    def update(
        self,
        detection: RuntimeDetection,
        *,
        managed_process_owned: bool,
        allow_planned_managed: bool = False,
        planned_sizing_only: bool = False,
    ) -> None:
        self._detection = detection
        planned = allow_planned_managed and not detection.reachable
        if planned_sizing_only and planned:
            write_detection = replace(
                detection,
                filesystem_authority="unknown",
            )
            self._descriptor = write_detection.descriptor(self.runtime_manager)
            self._planned_models_root = self.runtime_manager.models_root
        elif planned:
            self._descriptor = RuntimeDescriptor(
                kind="managed",
                url=detection.url,
                managed_root=(
                    Path(detection.managed_root)
                    if detection.managed_root
                    else self.runtime_manager.managed_root
                ),
                models_root=self.runtime_manager.models_root,
                filesystem_authority="verified_local",
                authorized_roots=(),
            )
            self._planned_models_root = None
        else:
            self._descriptor = detection.descriptor(self.runtime_manager)
            self._planned_models_root = None

    def for_variant(
        self, variant: Variant,
    ) -> RuntimeModelFolderResolver | NativeModelFolderResolver:
        if engine_setup.COMFYUI in engine_setup.variant_engines(variant):
            return self
        return NativeModelFolderResolver(self.runtime_manager.models_root)

    def resolve(self, folder: str) -> ResolvedModelFolder:
        if self._detection is None or self._descriptor is None:
            raise ModelDownloadError(
                "RUNTIME_NOT_PREPARED",
                "Refresh the ComfyUI runtime status before starting a model operation.",
            )
        resolved = resolve_model_folder(
            self._descriptor,
            folder,
            reported_folders=self._detection.model_folders,
        )
        if not resolved.installable or not resolved.selected_path:
            raise ModelDownloadError(
                f"FOLDER_{resolved.reason_code.upper()}",
                "The selected ComfyUI model folder is not safely writable.",
            )
        path = Path(resolved.selected_path)
        authorized = (
            self.runtime_manager.models_root
            if resolved.runtime_kind == "managed"
            else next(
                (
                    root
                    for root in self._descriptor.authorized_roots
                    if path == root or root in path.parents
                ),
                path,
            )
        )
        return ResolvedModelFolder(
            folder=resolved.folder,
            path=path,
            authorized_root=authorized,
            filesystem_authority=resolved.filesystem_authority,
            remote=not self._descriptor.local_host,
        )

    def resolve_for_sizing(self, folder: str) -> ResolvedModelFolder:
        planned_root = self._planned_models_root
        if planned_root is None:
            return self.resolve(folder)
        if (
            not folder
            or folder in {".", ".."}
            or Path(folder).name != folder
            or "/" in folder
            or "\\" in folder
        ):
            raise ModelDownloadError(
                "DESTINATION_INVALID",
                "The catalog destination must use one ComfyUI model folder.",
            )
        root = planned_root.expanduser().resolve()
        path = (root / folder).resolve()
        try:
            path.relative_to(root)
        except ValueError as exc:
            raise ModelDownloadError(
                "DESTINATION_OUTSIDE_ROOT",
                "The planned model folder escapes the managed model root.",
            ) from exc
        return ResolvedModelFolder(
            folder=folder,
            path=path,
            authorized_root=root,
            filesystem_authority="planned_local",
            remote=False,
        )


@dataclass(frozen=True)
class SetupInputs:
    hardware: dict[str, Any]
    detection: RuntimeDetection
    managed_process_owned: bool
    runtime_preflight: dict[str, Any]
    runtime_plan: dict[str, Any] | None = None
    runtime_status: dict[str, Any] | None = None
    llm_plan: dict[str, Any] | None = None
    llm_status: dict[str, Any] | None = None
    llm_error: dict[str, str] | None = None


@dataclass
class _LlmSetupOperation:
    operation: LlmOperation
    action: str
    state: str = "pending"
    error: dict[str, Any] | None = None
    status: dict[str, Any] | None = None
    task: asyncio.Task[None] | None = field(
        default=None,
        repr=False,
    )


class ModelSetupCoordinator:
    def __init__(
        self,
        *,
        catalog: Catalog | None = None,
        runtime_manager: ComfyRuntimeManager | None = None,
        transfer: ModelTransfer | None = None,
        hardware_probe: Callable[..., dict[str, Any]] = hardware.probe_hardware,
        managed_process: Callable[[], bool] | None = None,
        renderer_starter: Callable[[], Awaitable[dict[str, Any]]] | None = None,
        renderer_start_timeout: float = 180.0,
        renderer_status: Callable[[], Awaitable[dict[str, Any]]] | None = None,
        profile_gate: Callable[[str, bool], None] | None = None,
        external_renderer_configured: bool | None = None,
        llm_runtime_manager: LlmRuntimeManager | None = None,
        llm_ready: Callable[[], Awaitable[None] | None] | None = None,
    ) -> None:
        self.catalog = catalog or load_catalog()
        if runtime_manager is None:
            from .stack import managed_runtime_spec_for_host

            runtime_manager = ComfyRuntimeManager(
                spec=managed_runtime_spec_for_host(),
            )
        self.runtime_manager = runtime_manager
        self.resolver = RuntimeModelFolderResolver(self.runtime_manager)
        self.downloads = ModelDownloadService(
            self.catalog,
            self.resolver,
            transfer or HttpModelTransfer(),
        )
        self.hardware_probe = hardware_probe
        self.managed_process = managed_process or self._default_managed_process
        self.renderer_starter = renderer_starter
        self.renderer_status = renderer_status
        self.renderer_start_timeout = max(0.01, float(renderer_start_timeout))
        self.profile_gate = profile_gate
        self.llm_runtime = llm_runtime_manager
        self.llm_ready = llm_ready
        self.external_renderer_configured = (
            config.COMFY_COMMAND is not None
            if external_renderer_configured is None
            else bool(external_renderer_configured)
        )
        self._operation_tasks: dict[str, asyncio.Task[dict[str, Any]]] = {}
        self._llm_operations: dict[str, _LlmSetupOperation] = {}
        self._runtime_plan: dict[str, Any] | None = None
        self._runtime_status: dict[str, Any] | None = None
        self._verified_artifact_signatures: dict[
            str,
            dict[str, dict[str, int]],
        ] = {}
        state_dir = getattr(
            self.runtime_manager,
            "state_dir",
            self.runtime_manager.data_dir / "state",
        )
        self._verification_path = (
            state_dir
            / "models"
            / "verified-mac-renderer-artifacts.json"
        )

    @staticmethod
    def _default_managed_process() -> bool:
        from . import stack

        service = stack.SERVICES["comfy"]
        return stack._owned(service, stack._read_pid(service))

    def _is_mps_runtime(self) -> bool:
        return (
            getattr(getattr(self.runtime_manager, "spec", None), "runtime_id", None)
            == MACOS_MPS_RUNTIME_ID
        )

    @staticmethod
    def _serialized(value: Any) -> dict[str, Any]:
        if hasattr(value, "as_dict"):
            value = value.as_dict()
        if not isinstance(value, dict):
            raise SetupModelError(
                "RUNTIME_PLAN_UNAVAILABLE",
                "The ComfyUI runtime did not return a serializable plan.",
                status_code=409,
            )
        return value

    def _sync_runtime_profile_gate(self) -> None:
        if self.profile_gate is None:
            return
        status = self._runtime_status
        ready = bool(
            status
            and status.get("contract") == "kiyora-comfy-runtime-plan-v1"
            and status.get("runtime_id") == MACOS_MPS_RUNTIME_ID
            and status.get("state") == "verified_mps"
            and status.get("completion_ready") is True
            and (status.get("endpoint") or {}).get("ready") is True
        )
        selected = self.catalog.variant("starter-image-sdxl-4step-mac")
        if selected is None:
            return
        _bundle, variant = selected
        signatures = self._verified_artifact_signatures.get(variant.id) or {}
        model_ready = len(signatures) == len(variant.artifacts)
        for artifact in variant.artifacts:
            path = self.runtime_manager.models_root / artifact.destination
            signature = signatures.get(artifact.destination)
            try:
                identity = self._artifact_identity(path)
            except OSError:
                model_ready = False
                continue
            if signature != identity:
                model_ready = False
        for profile_id in variant.profiles:
            self.profile_gate(profile_id, ready and model_ready)

    async def _refresh_verified_artifact_proof(self) -> None:
        if self._runtime_status is None:
            return
        runtime_ready = (
            self._runtime_status.get("contract")
            == "kiyora-comfy-runtime-plan-v1"
            and self._runtime_status.get("runtime_id") == MACOS_MPS_RUNTIME_ID
            and self._runtime_status.get("state") == "verified_mps"
            and self._runtime_status.get("completion_ready") is True
            and (self._runtime_status.get("endpoint") or {}).get("ready") is True
        )
        selected = self.catalog.variant("starter-image-sdxl-4step-mac")
        if not runtime_ready or selected is None:
            return
        _bundle, variant = selected
        receipt = self._load_verification_receipt()
        artifacts = (
            receipt.get("artifacts")
            if receipt
            and receipt.get("schema_version") == 1
            and receipt.get("variant_id") == variant.id
            else None
        )
        verified: dict[str, dict[str, int]] = {}
        if isinstance(artifacts, dict):
            for artifact in variant.artifacts:
                entry = artifacts.get(artifact.destination)
                identity = (
                    entry.get("identity")
                    if isinstance(entry, dict)
                    else None
                )
                path = self.runtime_manager.models_root / artifact.destination
                if (
                    isinstance(identity, dict)
                    and entry.get("sha256") == artifact.sha256
                    and identity.get("size") == artifact.source_bytes
                    and self._identity_matches(path, identity)
                ):
                    verified[artifact.destination] = dict(identity)
        if len(verified) != len(variant.artifacts):
            verified = await asyncio.to_thread(
                self._verify_installed_artifacts,
                variant,
            )
            if len(verified) != len(variant.artifacts):
                self._verified_artifact_signatures.pop(variant.id, None)
                try:
                    self._verification_path.unlink()
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    log.warning(
                        "model_verification_receipt_cleanup_failed path=%s error=%s",
                        self._verification_path,
                        exc.__class__.__name__,
                    )
                return
            self._write_verification_receipt({
                "schema_version": 1,
                "variant_id": variant.id,
                "artifacts": {
                    destination: {
                        "sha256": artifact.sha256,
                        "identity": verified[destination],
                    }
                    for artifact in variant.artifacts
                    for destination in (artifact.destination,)
                },
            })
        self._verified_artifact_signatures[variant.id] = verified

    def _verify_installed_artifacts(
        self,
        variant: Variant,
    ) -> dict[str, dict[str, int]]:
        verified: dict[str, dict[str, int]] = {}
        for artifact in variant.artifacts:
            path = self.runtime_manager.models_root / artifact.destination
            identity = verified_artifact_identity(path, artifact)
            if identity is None:
                return {}
            verified[artifact.destination] = identity
        return verified

    @staticmethod
    def _artifact_identity(path: Path) -> dict[str, int]:
        stat = path.stat()
        return {
            "size": stat.st_size,
            "device": stat.st_dev,
            "inode": stat.st_ino,
            "mtime_ns": stat.st_mtime_ns,
            "ctime_ns": stat.st_ctime_ns,
        }

    @staticmethod
    def _identity_matches(
        path: Path,
        expected: dict[str, int],
    ) -> bool:
        try:
            return ModelSetupCoordinator._artifact_identity(path) == expected
        except OSError:
            return False

    def _record_verified_operation(self, operation: dict[str, Any]) -> None:
        if operation.get("state") != "ready":
            return
        variant_id = str(operation.get("variant_id") or "")
        found = self.catalog.variant(variant_id)
        if found is None:
            return
        _bundle, variant = found
        operation_id = str(operation.get("operation_id") or "")
        try:
            identities = self.downloads.verified_file_identities(operation_id)
        except (AttributeError, ModelDownloadError):
            identities = {}
        if len(identities) != len(variant.artifacts):
            return
        verified: dict[str, dict[str, int]] = {}
        receipt = {
            "schema_version": 1,
            "variant_id": variant.id,
            "artifacts": {},
        }
        for artifact in variant.artifacts:
            identity = identities.get(artifact.destination)
            path = self.runtime_manager.models_root / artifact.destination
            if (
                not isinstance(identity, dict)
                or not self._identity_matches(path, identity)
                or identity.get("size") != artifact.source_bytes
            ):
                return
            verified[artifact.destination] = dict(identity)
            receipt["artifacts"][artifact.destination] = {
                "sha256": artifact.sha256,
                "identity": identity,
            }
        self._write_verification_receipt(receipt)
        self._verified_artifact_signatures[variant.id] = verified
        self._sync_runtime_profile_gate()

    def _write_verification_receipt(self, receipt: dict[str, Any]) -> None:
        self._verification_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._verification_path.with_name(
            f".{self._verification_path.name}.tmp"
        )
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(receipt, handle, sort_keys=True)
            handle.write("\n")
        temporary.replace(self._verification_path)

    def _load_verification_receipt(self) -> dict[str, Any] | None:
        try:
            payload = json.loads(
                self._verification_path.read_text(encoding="utf-8")
            )
        except (OSError, json.JSONDecodeError):
            return None
        return payload if isinstance(payload, dict) else None

    async def renderer_inputs(self) -> SetupInputs:
        managed = await self._managed_process_owned()
        runtime_plan: dict[str, Any] | None = None
        runtime_status: dict[str, Any] | None = None
        preflight_ok: bool
        if self._is_mps_runtime():
            try:
                runtime_plan = self._serialized(
                    await self.runtime_manager.plan(
                        managed_process_owned=managed,
                    )
                )
                runtime_status = self._serialized(
                    await self.runtime_manager.runtime_status(
                        managed_process_owned=managed,
                    )
                )
            except ComfyRuntimeError as exc:
                raise SetupModelError(
                    "RUNTIME_PLAN_UNAVAILABLE",
                    str(exc)[:500],
                    status_code=409,
                ) from exc
            if (
                self.external_renderer_configured
                and runtime_plan["state"] != "blocked"
            ):
                reasons = [
                    reason
                    for reason in runtime_plan.get("reasons") or []
                    if reason.get("code") != "mps_python_uv_download_planned"
                ]
                reasons.append({
                    "code": "external_renderer_command_configured",
                    "blocking": True,
                    "message": (
                        "An external ComfyUI command is configured; managed MPS "
                        "setup will not replace or take ownership of it."
                    ),
                    "detected": True,
                    "required": "unconfigured external renderer",
                })
                runtime_plan = {
                    **runtime_plan,
                    "state": "blocked",
                    "actions": [],
                    "reasons": reasons,
                    "preflight": {
                        **runtime_plan.get("preflight", {}),
                        "reasons": [
                            reason
                            for reason in (
                                runtime_plan.get("preflight", {}).get("reasons")
                                or []
                            )
                            if reason.get("code")
                            != "mps_python_uv_download_planned"
                        ],
                    },
                }
                runtime_status = {
                    **runtime_status,
                    "state": "blocked",
                    "completion_ready": False,
                    "reasons": reasons,
                }
            preflight = runtime_plan["preflight"]
            preflight_ok = preflight.get("ok") is True
        else:
            runtime_preflight = await asyncio.to_thread(self.runtime_manager.preflight)
            preflight = runtime_preflight.as_dict()
            preflight_ok = runtime_preflight.ok
        detection = await self.runtime_manager.detect(
            managed_process_owned=managed,
        )
        self.resolver.update(
            detection,
            managed_process_owned=managed,
            allow_planned_managed=(
                not detection.reachable
                and preflight_ok
                if not self._is_mps_runtime()
                else (
                    runtime_plan is not None
                    and runtime_plan["state"] == "provisionable"
                    and any(
                        action in runtime_plan["actions"]
                        for action in ("install_managed", "start_managed")
                    )
                )
            ),
            planned_sizing_only=self._is_mps_runtime(),
        )
        facts = await asyncio.to_thread(
            self.hardware_probe,
            models_root=self.runtime_manager.models_root,
            staging_root=self.runtime_manager.data_dir,
        )
        if runtime_status is not None:
            mps = copy.deepcopy(runtime_status.get("mps") or {})
            facts = {
                **facts,
                "runtime": {
                    **(facts.get("runtime") or {}),
                    "mps": {
                        **mps,
                        "runtime_id": runtime_status["runtime_id"],
                        "state": runtime_status["state"],
                        "endpoint": runtime_status.get("endpoint") or {},
                        "completion_ready": (
                            runtime_status.get("completion_ready") is True
                        ),
                        "profile_ready": False,
                    },
                },
            }
        self._runtime_plan = runtime_plan
        self._runtime_status = runtime_status
        self._sync_runtime_profile_gate()
        return SetupInputs(
            hardware=facts,
            detection=detection,
            managed_process_owned=managed,
            runtime_preflight=preflight,
            runtime_plan=runtime_plan,
            runtime_status=runtime_status,
        )

    async def inputs(self) -> SetupInputs:
        renderer = await self.renderer_inputs()
        llm_plan = None
        llm_status = None
        llm_error = None
        if self.llm_runtime is not None:
            try:
                llm_plan = self._serialized(
                    await self.llm_runtime.plan(integrity_mode="cached"),
                )
                llm_status = self._serialized(
                    await self.llm_runtime.status(integrity_mode="cached"),
                )
            except Exception as exc:
                llm_error = {
                    "code": "LLM_RUNTIME_PLAN_UNAVAILABLE",
                    "message": str(exc)[:500] or exc.__class__.__name__,
                }
        return replace(
            renderer,
            llm_plan=llm_plan,
            llm_status=llm_status,
            llm_error=llm_error,
        )

    def _public_variants(self) -> list[tuple[str, Variant]]:
        policy = rating_policy.current()
        return [
            (bundle.id, variant)
            for bundle in self.catalog.bundles
            for variant in bundle.variants
            if policy.allows(
                variant.rating,
                variant.origin,
                setup=True,
            )
        ]

    def _fit(
        self,
        facts: dict[str, Any],
        variant: Variant,
    ) -> dict[str, Any]:
        try:
            return hardware.evaluate_fit(
                facts,
                variant,
                catalog=self.catalog,
            )
        except (ValueError, TypeError) as exc:
            raise SetupModelError(
                "FIT_UNAVAILABLE",
                "Model fit could not be evaluated.",
                status_code=422,
            ) from exc

    def _fit_for_use(
        self,
        facts: dict[str, Any],
        variant: Variant,
        *,
        allow_provisionable: bool,
    ) -> dict[str, Any]:
        fit_facts = facts
        if (
            self._runtime_plan
            and allow_provisionable
            and "mps" in variant.requirements.backends
            and self._runtime_plan.get("state") == "provisionable"
            and self._runtime_plan.get("actions")
        ):
            fit_facts = copy.deepcopy(facts)
            runtime = dict(fit_facts.get("runtime") or {})
            mps = dict(runtime.get("mps") or {})
            mps["setup_provisionable"] = True
            runtime["mps"] = mps
            fit_facts["runtime"] = runtime
        return self._fit(fit_facts, variant)

    def _fit_label(self, verdict: str) -> str:
        return {
            "recommended": "Recommended",
            "runs_slower": "Runs slower",
            "exceeds_specs": "Exceeds detected specs",
            "unsupported": "Unsupported",
        }.get(verdict, verdict)

    def _allowed_variant_ids(self) -> set[str]:
        return {
            variant.id
            for _bundle_id, variant in self._public_variants()
        }

    def _sanitize_fit(
        self,
        fit: dict[str, Any],
        *,
        fallback_allowed: bool,
    ) -> dict[str, Any]:
        allowed_ids = self._allowed_variant_ids()
        denied_ids = {
            variant.id
            for bundle in self.catalog.bundles
            for variant in bundle.variants
            if variant.id not in allowed_ids
        }
        clean = {
            **fit,
            "fallback_variant_ids": [
                variant_id
                for variant_id in fit.get("fallback_variant_ids") or []
                if variant_id in allowed_ids
            ],
            "reasons": [
                reason
                for reason in fit.get("reasons") or []
                if not any(
                    denied_id in repr(reason)
                    for denied_id in denied_ids
                )
            ],
        }
        selected = clean.get("selected_variant_id")
        if selected not in allowed_ids:
            clean["selected_variant_id"] = None
        if not fallback_allowed:
            clean["fallback_variant_ids"] = []
        return clean

    def _variant_artifact_presence(self, variant: Variant) -> tuple[int, int]:
        total = len(variant.artifacts)
        present = 0
        resolver = self.resolver.for_variant(variant)
        for artifact in variant.artifacts:
            parts = Path(artifact.destination).parts
            if len(parts) < 2:
                continue
            try:
                resolved = resolver.resolve(parts[0])
            except (ModelDownloadError, ValueError):
                continue
            if resolved.path.joinpath(*parts[1:]).is_file():
                present += 1
        return present, total

    def _variant_installed(self, variant: Variant) -> bool:
        present, total = self._variant_artifact_presence(variant)
        return total > 0 and present == total

    def _hardware_for_variant(
        self,
        variant: Variant,
        base: dict[str, Any],
    ) -> dict[str, Any]:
        roots = []
        resolver = self.resolver.for_variant(variant)
        for artifact in variant.artifacts:
            parts = Path(artifact.destination).parts
            if len(parts) < 2:
                continue
            try:
                resolved = resolver.resolve_for_sizing(parts[0])
            except ModelDownloadError as exc:
                raise SetupModelError(
                    exc.code,
                    "The selected model folder is not safely available for setup.",
                    status_code=409,
                ) from exc
            roots.append(resolved.path)
        if not roots:
            return base
        snapshots = [
            self.hardware_probe(
                models_root=root,
                staging_root=self.runtime_manager.data_dir,
            )
            for root in dict.fromkeys(roots)
        ]
        selected = min(
            snapshots,
            key=lambda item: (
                item.get("disk") or {}
            ).get("destination_free_bytes") or 0,
        )
        return {
            **base,
            "disk": selected["disk"],
            "models_root": selected.get("models_root")
            or base.get("models_root"),
        }

    async def plan(self, *, engine: str | None = None) -> dict[str, Any]:
        """Build the setup plan; ``engine`` is a one-off choice that is not saved."""
        inputs = await self.inputs()
        variants = []
        for bundle_id, variant in self._public_variants():
            try:
                variant_hardware = self._hardware_for_variant(
                    variant,
                    inputs.hardware,
                )
            except (ModelDownloadError, SetupModelError):
                variant_hardware = inputs.hardware
            fit = self._sanitize_fit(
                self._fit_for_use(
                    variant_hardware,
                    variant,
                    allow_provisionable=True,
                ),
                fallback_allowed=True,
            )
            present, total = self._variant_artifact_presence(variant)
            variants.append({
                "bundle_id": bundle_id,
                "variant_id": variant.id,
                "name": variant.name,
                "default": variant.default,
                "verdict": fit["verdict"],
                "fit_label": self._fit_label(fit["verdict"]),
                "selected_variant_id": fit["selected_variant_id"],
                "fallback_variant_ids": fit["fallback_variant_ids"],
                "source_bytes": variant.source_bytes_total,
                "disk_bytes": variant.disk_bytes_total,
                "requires_override": fit["verdict"] == "exceeds_specs",
                "selectable": fit["verdict"] != "unsupported",
                "models_root": variant_hardware.get("models_root"),
                "engines": list(variant.engines) or [engine_setup.COMFYUI],
                "installed": total > 0 and present == total,
                "partially_installed": 0 < present < total,
                "fit": fit,
            })
        allowed_variant_ids = self._allowed_variant_ids()
        filtered_bundles = []
        for bundle in self.catalog.bundles:
            visible = tuple(
                variant
                for variant in bundle.variants
                if variant.id in allowed_variant_ids
            )
            if visible:
                filtered_bundles.append(replace(bundle, variants=visible))
        engine_catalog = Catalog(
            self.catalog.schema_version,
            self.catalog.generated_at,
            tuple(filtered_bundles),
        )
        engine_plan = engine_setup.engine_plan(
            inputs.hardware,
            catalog=engine_catalog,
            adopted_paths=engine_setup.stored_adopted_paths(),
            adopted_backends=engine_setup.stored_adopted_backends(),
        )
        denied_variant_ids = {
            variant.id
            for bundle in self.catalog.bundles
            for variant in bundle.variants
            if variant.id not in allowed_variant_ids
        }

        def _scrub_denied(value: Any) -> Any:
            if isinstance(value, dict):
                return {
                    key: cleaned
                    for key, item in value.items()
                    if (cleaned := _scrub_denied(item)) is not None
                }
            if isinstance(value, list):
                cleaned_items = []
                for item in value:
                    cleaned = _scrub_denied(item)
                    if cleaned is not None:
                        cleaned_items.append(cleaned)
                return cleaned_items
            if isinstance(value, str):
                if value in denied_variant_ids:
                    return None
                for denied in denied_variant_ids:
                    if denied in value:
                        value = value.replace(denied, "unavailable variant")
                return value
            return value

        if denied_variant_ids:
            engine_plan = _scrub_denied(engine_plan)
        has_engine_metadata = any(
            bool(getattr(variant, "engines", ()))
            for bundle in engine_catalog.bundles
            for variant in bundle.variants
        )
        strict_engine_policy = (
            engine_setup.config_engine_override() or has_engine_metadata
        )
        defaults = [
            item
            for item in variants
            if item["default"]
            and item["verdict"] == "recommended"
        ]
        chosen_engine = (
            engine
            or engine_setup.explicit_engine_selection()
            or engine_plan.get("suggested")
        )
        if strict_engine_policy:
            if chosen_engine == engine_setup.STABLE_DIFFUSION_CPP:
                starter_id = (
                    (engine_plan.get("engines") or {})
                    .get(engine_setup.STABLE_DIFFUSION_CPP, {})
                    .get("starter_variant_id")
                )
                defaults = [
                    item
                    for item in variants
                    if item["variant_id"] == starter_id
                    and item["verdict"] in {"recommended", "runs_slower"}
                ]
            elif chosen_engine == engine_setup.COMFYUI:
                defaults = [
                    item
                    for item in defaults
                    if engine_setup.COMFYUI in (item.get("engines") or [engine_setup.COMFYUI])
                ]
            else:
                defaults = []
        if (
            inputs.runtime_plan is not None
            and inputs.runtime_status is not None
            and inputs.runtime_plan.get("state") == "provisionable"
        ):
            mac_defaults = [
                item
                for item in variants
                if item["verdict"] == "recommended"
                and self._variant_uses_backend(item["variant_id"], "mps")
                and (
                    not strict_engine_policy
                    or chosen_engine == engine_setup.COMFYUI
                )
            ]
            if mac_defaults:
                defaults = mac_defaults
        if inputs.runtime_plan is not None and inputs.runtime_status is not None:
            actions = list(inputs.runtime_plan.get("actions") or [])
            runtime_ready = inputs.runtime_status.get("completion_ready") is True
            runtime_install = "install_managed" in actions
            runtime_blocked = (
                inputs.runtime_plan.get("state") == "blocked"
                or not actions
            ) and not runtime_ready
            runtime_reasons = list(inputs.runtime_plan.get("reasons") or [])
            runtime_payload = {
                **inputs.detection.as_dict(),
                "contract": inputs.runtime_plan["contract"],
                "runtime_id": inputs.runtime_plan["runtime_id"],
                "state": inputs.runtime_status["state"],
                "actions": actions,
                "action": actions[0] if len(actions) == 1 else None,
                "completion_ready": runtime_ready,
                "endpoint": inputs.runtime_status.get("endpoint") or {},
                "mps": inputs.runtime_status.get("mps") or {},
                "preflight": inputs.runtime_preflight,
                "reasons": runtime_reasons,
            }
        else:
            reachable_safe = (
                inputs.detection.reachable
                and inputs.detection.filesystem_authority == "verified_local"
            )
            offline_managed = (
                not inputs.detection.reachable
                and inputs.detection.installed
                and inputs.runtime_preflight["ok"]
            )
            runtime_ready = (
                reachable_safe
                or offline_managed
            )
            runtime_install = (
                not inputs.detection.reachable
                and not inputs.detection.installed
                and inputs.runtime_preflight["ok"]
            )
            runtime_blocked = bool(
                not runtime_ready
                and (
                    not runtime_install
                    or not inputs.runtime_preflight["ok"]
                )
            )
            if (
                inputs.detection.reachable
                and (
                    inputs.detection.kind != "managed"
                    or inputs.detection.filesystem_authority != "verified_local"
                )
                and inputs.detection.filesystem_authority != "verified_local"
            ):
                runtime_blocked = True
            runtime_reasons = list(inputs.runtime_preflight["reasons"])
            if (
                inputs.detection.reachable
                and inputs.detection.filesystem_authority != "verified_local"
            ):
                runtime_reasons.append({
                    "code": "runtime_filesystem_unavailable",
                    "blocking": True,
                    "message": (
                        "The running ComfyUI filesystem is not an authorized local runtime."
                    ),
                    "detected": inputs.detection.filesystem_authority,
                    "required": "verified_local",
                })
            runtime_payload = {
                **inputs.detection.as_dict(),
                "preflight": inputs.runtime_preflight,
                "reasons": runtime_reasons,
                # Whether confirming setup starts ComfyUI. A running or
                # remote renderer is left alone.
                "start": bool(
                    not inputs.detection.reachable
                    and not runtime_blocked
                    and (
                        runtime_install
                        or inputs.detection.installed
                        or self.external_renderer_configured
                    )
                    and RuntimeDescriptor(
                        kind="adopted",
                        url=inputs.detection.url,
                    ).local_host
                ),
            }
        runtime_payload["reasons"] = [
            setup_guidance.with_remediation(reason)
            for reason in runtime_payload.get("reasons") or []
            if isinstance(reason, dict)
        ]
        runtime_payload["reasons"] = self._python_reasons_for_engine(
            runtime_payload["reasons"],
            selected_engine=chosen_engine,
            engine_plan=engine_plan,
        )
        if chosen_engine == engine_setup.STABLE_DIFFUSION_CPP:
            preflight = runtime_payload.get("preflight")
            if isinstance(preflight, dict) and isinstance(
                preflight.get("reasons"),
                list,
            ):
                runtime_payload["preflight"] = {
                    **preflight,
                    "reasons": self._python_reasons_for_engine(
                        preflight["reasons"],
                        selected_engine=chosen_engine,
                        engine_plan=engine_plan,
                    ),
                }
        if chosen_engine == engine_setup.STABLE_DIFFUSION_CPP:
            # ComfyUI runtime checks stay in the payload but do not apply here.
            setup_blocked = not any(
                item["selectable"] and chosen_engine in item["engines"]
                for item in variants
            )
        else:
            setup_blocked = runtime_blocked or (
                not defaults
                and not any(
                    item["selectable"]
                    and self._variant_uses_backend(
                        item["variant_id"],
                        "mps",
                    )
                    for item in variants
                )
                and any(
                    item["default"] and item["verdict"] == "unsupported"
                    for item in variants
                )
            )
        body: dict[str, Any] = {
            "hardware": inputs.hardware,
            "runtime": {
                **runtime_payload,
                "ready": runtime_ready,
                "install": runtime_install,
                "blocked": runtime_blocked,
            },
            "recommended": [
                item["selected_variant_id"] or item["variant_id"]
                for item in defaults
            ],
            "variants": variants,
            "blocked": setup_blocked,
            "engine": engine_plan.get("active_engine"),
            "active_engine": engine_plan.get("active_engine"),
            "suggested_engine": engine_plan.get("suggested"),
            "default_engine": engine_plan.get("default_engine"),
            "selected_engine": engine or engine_plan.get("selected_engine"),
            "compatible_engines": engine_plan.get("compatible_engines") or [],
            "no_default_warning": engine_plan.get("no_default_warning"),
            "warning": engine_plan.get("warning"),
            "detection_reliable": engine_plan.get("detection_reliable"),
            "engines": engine_plan.get("engines") or {},
            "engine_plan": engine_plan,
        }
        llm = self._llm_payload(inputs)
        if llm is not None:
            llm["reasons"] = [
                setup_guidance.with_remediation(reason)
                for reason in llm.get("reasons") or []
                if isinstance(reason, dict)
            ]
            body["llm"] = llm
        return body

    @staticmethod
    def _python_reasons_for_engine(
        reasons: list[dict[str, Any]],
        *,
        selected_engine: str | None,
        engine_plan: Mapping[str, Any],
    ) -> list[dict[str, Any]]:
        python_codes = {
            "python_unavailable",
            "mps_python_unverified",
            "mps_python_version_unsupported",
            "mps_python_architecture_unsupported",
            "mps_python_uv_download_planned",
        }
        if selected_engine == engine_setup.STABLE_DIFFUSION_CPP:
            return [
                reason
                for reason in reasons
                if reason.get("code") not in python_codes
            ]
        if selected_engine != engine_setup.COMFYUI:
            return reasons

        evaluation = (engine_plan.get("engines") or {}).get(
            engine_setup.STABLE_DIFFUSION_CPP
        )
        if not isinstance(evaluation, Mapping):
            return reasons
        starter_fit = evaluation.get("starter_fit")
        if not isinstance(starter_fit, Mapping):
            return reasons
        viable_verdicts = {"recommended", "runs_slower"}
        if (
            evaluation.get("verdict") not in viable_verdicts
            or starter_fit.get("verdict") not in viable_verdicts
            or not evaluation.get("starter_variant_id")
        ):
            return reasons

        missing_python_codes = python_codes - {
            "mps_python_architecture_unsupported"
        }
        suggestion = (
            "Or choose stable-diffusion.cpp, which does not need Python 3.12 "
            "(`kiyora setup --engine stable_diffusion_cpp`; "
            "Settings → Models → Local engine)."
        )
        decorated: list[dict[str, Any]] = []
        suggestion_added = False
        for reason in reasons:
            item = dict(reason)
            if (
                not suggestion_added
                and item.get("code") in missing_python_codes
            ):
                item["message"] = (
                    f"{str(item.get('message') or '').rstrip()} {suggestion}"
                ).strip()
                suggestion_added = True
            decorated.append(item)
        return decorated

    @staticmethod
    def _llm_payload(inputs: SetupInputs) -> dict[str, Any] | None:
        if inputs.llm_error is not None:
            return {
                "contract": "kiyora-llm-runtime-v1",
                "runtime_id": "macos-arm64-metal-qwen",
                "state": "unavailable",
                "plan_state": "blocked",
                "actions": [],
                "action": None,
                "ready": False,
                "blocked": True,
                "partial": True,
                "completion_ready": False,
                "kind": None,
                "endpoint": {},
                "provider_id": "qwen-local",
                "wire_model_id": "qwen3",
                "renderer_impact": "none",
                "source_bytes": 0,
                "disk_bytes": 0,
                "total_source_bytes": 0,
                "transfer_bytes": 0,
                "required_disk_bytes": 0,
                "artifacts": [],
                "existing_runtime": None,
                "reasons": [{
                    "code": inputs.llm_error["code"],
                    "message": inputs.llm_error["message"],
                    "blocking": False,
                }],
            }
        plan = inputs.llm_plan
        status = inputs.llm_status
        if plan is None or status is None:
            return None
        actions = list(plan.get("actions") or [])
        spec = plan.get("spec") or {}
        server = spec.get("server") or {}
        model = spec.get("model") or {}
        server_bytes = (
            server.get("size_bytes")
            if isinstance(server.get("size_bytes"), int)
            else 0
        )
        model_bytes = (
            model.get("size_bytes")
            if isinstance(model.get("size_bytes"), int)
            else 0
        )
        ready = (
            status.get("completion_ready") is True
            and status.get("state") == "ready"
            and status.get("renderer_impact") == "none"
        )
        endpoint = status.get("endpoint") or {}
        total_source_bytes = server_bytes + model_bytes
        provision = "provision_managed" in actions
        transfer_bytes = total_source_bytes if provision else 0
        required_disk_bytes = (
            int(spec.get("minimum_free_bytes") or total_source_bytes)
            if provision
            else 0
        )
        return {
            "contract": plan.get("contract"),
            "runtime_id": plan.get("runtime_id"),
            "state": status.get("state") or plan.get("state"),
            "plan_state": plan.get("state"),
            "actions": actions,
            "action": actions[0] if len(actions) == 1 else None,
            "ready": ready,
            "blocked": plan.get("state") == "blocked" and not ready,
            "completion_ready": status.get("completion_ready") is True,
            "kind": status.get("kind"),
            "endpoint": endpoint,
            "provider_id": "qwen-local",
            "wire_model_id": (
                endpoint.get("expected_model_id")
                or model.get("expected_model_id")
            ),
            "renderer_impact": status.get("renderer_impact") or "none",
            "source_bytes": transfer_bytes,
            "disk_bytes": required_disk_bytes,
            "transfer_bytes": transfer_bytes,
            "required_disk_bytes": required_disk_bytes,
            "total_source_bytes": total_source_bytes,
            "artifacts": [
                {
                    "id": "server",
                    "name": server.get("name"),
                    "size_bytes": server_bytes,
                    "sha256": server.get("sha256"),
                },
                {
                    "id": "model",
                    "name": model.get("name"),
                    "size_bytes": model_bytes,
                    "sha256": model.get("sha256"),
                },
            ],
            "existing_runtime": plan.get("existing_runtime"),
            "reasons": (
                list(status.get("reasons") or [])
                or list(plan.get("reasons") or [])
            ),
            "partial": not ready and not actions,
        }

    def _variant_uses_backend(self, variant_id: str, backend: str) -> bool:
        found = self.catalog.variant(variant_id)
        return bool(found and backend in found[1].requirements.backends)

    def _require_mac_write_authority(
        self,
        inputs: SetupInputs,
    ) -> None:
        status = inputs.runtime_status or {}
        endpoint = status.get("endpoint") or {}
        detection = inputs.detection
        if not (
            status.get("contract") == "kiyora-comfy-runtime-plan-v1"
            and status.get("runtime_id") == MACOS_MPS_RUNTIME_ID
            and status.get("state") == "verified_mps"
            and status.get("completion_ready") is True
            and endpoint.get("ready") is True
            and inputs.managed_process_owned is True
            and detection.kind == "managed"
            and detection.reachable
            and detection.filesystem_authority == "verified_local"
            and mps_renderer_devices_verified(detection.renderer_devices)
        ):
            raise SetupModelError(
                "RENDERER_AUTHORITY_UNVERIFIED",
                "The managed MPS renderer lost verified ownership or endpoint "
                "readiness; model files were not changed.",
                status_code=409,
            )

    def _selection(
        self,
        variant_id: str,
        *,
        facts: dict[str, Any],
        override_exceeds_specs: bool,
        allow_provisionable: bool = False,
        allow_fallback: bool = True,
    ) -> tuple[str, Variant, dict[str, Any]]:
        found = self.catalog.variant(variant_id)
        if found is None:
            raise SetupModelError(
                "VARIANT_NOT_FOUND",
                "The model variant is unknown.",
                status_code=404,
            )
        bundle, variant = found
        if (
            "mps" in variant.requirements.backends
            and self._runtime_plan
            and self._runtime_plan.get("state") == "blocked"
        ):
            raise SetupModelError(
                "RENDERER_BLOCKED",
                "The selected model cannot use the blocked Apple Silicon renderer.",
                status_code=409,
            )
        policy = rating_policy.current()
        try:
            policy.require(
                variant,
                label=f"Model variant {variant.id}",
                setup=True,
            )
        except rating_policy.RatingPolicyError as exc:
            raise SetupModelError(
                "MODEL_NOT_ALLOWED",
                str(exc),
                status_code=404,
            ) from exc
        variant_facts = self._hardware_for_variant(variant, facts)
        fit = self._sanitize_fit(
            self._fit_for_use(
                variant_facts,
                variant,
                allow_provisionable=allow_provisionable,
            ),
            fallback_allowed=True,
        )
        if any(reason["blocking"] for reason in fit["reasons"]):
            raise SetupModelError(
                "MODEL_BLOCKED",
                "The selected model cannot be installed on this machine.",
                status_code=409,
            )
        selected_id = fit["selected_variant_id"] or variant.id
        if fit["verdict"] == "exceeds_specs" and not override_exceeds_specs:
            raise SetupModelError(
                "FIT_OVERRIDE_REQUIRED",
                "This model exceeds detected specs; explicit override is required.",
                status_code=409,
            )
        if selected_id != variant.id:
            selected = self.catalog.variant(selected_id)
            if selected is None:
                raise SetupModelError(
                    "FALLBACK_NOT_FOUND",
                    "The declared fallback model is unavailable.",
                    status_code=409,
                )
            if not allow_fallback:
                raise SetupModelError(
                    "SETUP_REVIEW_REQUIRED",
                    f"This model resolves to {selected[1].name} on this machine. "
                    "Review setup and confirm the resolved selection.",
                    status_code=409,
                )
            _, variant = selected
            try:
                policy.require(
                    variant,
                    label=f"Fallback model variant {variant.id}",
                    setup=True,
                )
            except rating_policy.RatingPolicyError as exc:
                raise SetupModelError(
                    "MODEL_NOT_ALLOWED",
                    "The selected fallback is unavailable for setup.",
                    status_code=404,
                ) from exc
            fit = self._sanitize_fit(
                self._fit_for_use(
                    self._hardware_for_variant(variant, facts),
                    variant,
                    allow_provisionable=allow_provisionable,
                ),
                fallback_allowed=True,
            )
        return bundle.id, variant, fit

    async def _start_managed_renderer(self) -> dict[str, Any]:
        if self.renderer_starter is not None:
            return await self.renderer_starter()
        from .stack import StackManager

        starter = StackManager(runtime_manager=self.runtime_manager)
        return await starter.start("comfy")

    async def _managed_renderer_status(self) -> dict[str, Any]:
        if self.renderer_status is not None:
            return await self.renderer_status()
        from .stack import StackManager

        manager = StackManager(runtime_manager=self.runtime_manager)
        return await manager.status("comfy")

    async def _start_renderer_and_wait(self) -> dict[str, Any]:
        next_step = (
            "Check `kiyora logs comfy`, fix the problem and run setup again."
        )
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.renderer_start_timeout
        try:
            status = await self._managed_renderer_status()
            # "error" is a live process that stopped answering; starting
            # again would add a second one.
            if status.get("state") not in {"running", "starting", "error"}:
                status = await self._start_managed_renderer()
            while status.get("state") == "starting" and loop.time() < deadline:
                await asyncio.sleep(min(1.0, self.renderer_start_timeout))
                status = await self._managed_renderer_status()
        except Exception as exc:
            detail = str(exc)[:500].rstrip(".") or exc.__class__.__name__
            raise SetupModelError(
                "RENDERER_START_FAILED",
                f"ComfyUI did not start: {detail}. {next_step}",
                status_code=409,
            ) from exc
        state = status.get("state")
        if state == "running":
            return status
        if state in {"starting", "error"}:
            raise SetupModelError(
                "RENDERER_START_TIMEOUT",
                "ComfyUI is not answering yet. Check `kiyora logs comfy`. If it "
                "is still loading, wait and run setup again; otherwise stop it "
                "in Settings → Services first.",
                status_code=409,
            )
        raise SetupModelError(
            "RENDERER_START_FAILED",
            f"ComfyUI stopped before it answered. {next_step}",
            status_code=409,
        )

    async def _wait_for_verified_mps(self) -> dict[str, Any]:
        deadline = asyncio.get_running_loop().time() + self.renderer_start_timeout
        while True:
            status = self._serialized(
                await self.runtime_manager.runtime_status(
                    managed_process_owned=await self._managed_process_owned(),
                )
            )
            if (
                status.get("state") == "verified_mps"
                and status.get("completion_ready") is True
                and (status.get("endpoint") or {}).get("ready") is True
            ):
                return status
            if status.get("state") == "blocked":
                reasons = status.get("reasons") or []
                detail = (
                    reasons[0].get("message")
                    if reasons and isinstance(reasons[0], dict)
                    else "The managed renderer could not verify MPS readiness."
                )
                raise SetupModelError(
                    "RENDERER_VERIFICATION_FAILED",
                    str(detail),
                    status_code=409,
                )
            if asyncio.get_running_loop().time() >= deadline:
                raise SetupModelError(
                    "RENDERER_START_TIMEOUT",
                    "The managed MPS renderer did not become ready before the bounded wait ended.",
                    status_code=409,
                )
            await asyncio.sleep(min(0.25, self.renderer_start_timeout))

    async def _execute_renderer_plan(
        self,
        runtime: dict[str, Any],
    ) -> dict[str, Any] | None:
        if runtime.get("runtime_id") != MACOS_MPS_RUNTIME_ID:
            return None
        actions = list(runtime.get("actions") or [])
        if runtime.get("state") == "blocked" or not actions:
            if runtime.get("completion_ready") is not True:
                raise SetupModelError(
                    "RENDERER_BLOCKED",
                    "The managed MPS renderer is blocked; setup cannot continue.",
                    status_code=409,
                )
            actions = ["reuse_managed"]
        if len(actions) != 1 or actions[0] not in {
            "install_managed",
            "start_managed",
            "reuse_managed",
        }:
            raise SetupModelError(
                "RENDERER_ACTION_UNSUPPORTED",
                "The managed MPS renderer returned an unsupported action plan.",
                status_code=409,
            )
        action = actions[0]
        operation: dict[str, Any] | None = None
        start_result: dict[str, Any] | None = None
        try:
            if action == "install_managed":
                operation = (await self.runtime_manager.install()).as_dict()
            if action in {"install_managed", "start_managed"}:
                start_result = await self._start_managed_renderer()
        except ComfyRuntimeError as exc:
            raise SetupModelError(
                "RENDERER_INSTALL_FAILED"
                if action == "install_managed"
                else "RENDERER_START_FAILED",
                str(exc)[:500],
                status_code=409,
            ) from exc
        except Exception as exc:
            if isinstance(exc, SetupModelError):
                raise
            raise SetupModelError(
                "RENDERER_START_FAILED",
                f"The managed renderer could not be started: {exc.__class__.__name__}.",
                status_code=409,
            ) from exc
        status = await self._wait_for_verified_mps()
        self._runtime_status = status
        self._sync_runtime_profile_gate()
        return {
            "action": action,
            "operation": operation,
            "start": start_result,
            "status": status,
        }

    async def confirm(
        self,
        *,
        variant_ids: list[str] | None = None,
        override_exceeds_specs: bool = False,
        preview_token: str | None = None,
        engine: str | None = None,
        engine_path: str | None = None,
        engine_backend: str | None = None,
    ) -> dict[str, Any]:
        plan, selections, token, _input_ids = await self._resolve_preview(
            variant_ids=variant_ids,
            override_exceeds_specs=override_exceeds_specs,
            engine=engine,
            engine_path=engine_path,
            engine_backend=engine_backend,
        )
        requested_engine, path, backend_hint, effective_engine = (
            self._normalize_engine_request(
                plan,
                engine=engine,
                engine_path=engine_path,
                engine_backend=engine_backend,
            )
        )
        selected_engine = (
            requested_engine
            or effective_engine
            or plan.get("active_engine")
            or engine_setup.COMFYUI
        )
        selected_ids = list(
            plan["recommended"]
            if variant_ids is None
            else variant_ids
        )
        if not selected_ids:
            raise SetupModelError(
                "NO_FIT_SELECTION",
                "No model in the public starter pack fits this machine.",
                status_code=409,
            )
        if plan["blocked"]:
            raise SetupModelError(
                "SETUP_BLOCKED",
                "Setup cannot continue with the detected runtime or disk state.",
                status_code=409,
            )
        if not preview_token or preview_token != token:
            raise SetupModelError(
                "SETUP_PREVIEW_CHANGED",
                "The setup selection changed after preview; review and confirm again.",
                status_code=409,
            )
        if len(set(selected_ids)) != len(selected_ids):
            raise SetupModelError(
                "DUPLICATE_SELECTION",
                "A model can be selected only once per setup.",
                status_code=422,
            )
        self._capacity_preflight(
            [variant for _bundle_id, variant, _fit in selections]
        )
        renderer = None
        runtime = None
        start = None
        engine_runtime: dict[str, Any] | None = None
        if selected_engine == engine_setup.STABLE_DIFFUSION_CPP:
            engine_runtime = await self._prepare_sdcpp_runtime(
                plan,
                path=path,
                backend=backend_hint,
            )
        else:
            renderer = await self._execute_renderer_plan(plan["runtime"])
            if renderer is None:
                if plan["runtime"]["install"]:
                    try:
                        runtime = (await self.runtime_manager.install()).as_dict()
                    except ComfyRuntimeError as exc:
                        raise SetupModelError(
                            "RUNTIME_INSTALL_FAILED",
                            str(exc)[:500],
                            status_code=409,
                        ) from exc
                    await self.renderer_inputs()
                if plan["runtime"].get("start"):
                    start = await self._start_renderer_and_wait()
        mac_selected = any(
            self._variant_uses_backend(variant.id, "mps")
            for _bundle_id, variant, _fit in selections
        )
        llm = await self._fresh_llm_confirmation(plan.get("llm"))
        post_runtime_inputs: SetupInputs | None = None
        if mac_selected and selected_engine == engine_setup.COMFYUI:
            post_runtime_inputs = await self.renderer_inputs()
            self._require_mac_write_authority(post_runtime_inputs)
        operations = []
        for bundle_id, variant, fit in selections:
            operation = await asyncio.to_thread(
                self.downloads.install,
                bundle_id,
                variant.id,
            )
            self._schedule(operation["operation_id"])
            operations.append({**operation, "fit": fit})
        llm = self._confirm_llm(llm)
        if selected_engine in engine_setup.ENGINE_IDS:
            engine_setup.set_engine_selection(
                selected_engine,
                path=path,
                backend=backend_hint,
            )
        return {
            "confirmed": True,
            "engine": selected_engine,
            "engine_runtime": engine_runtime,
            "runtime": renderer or runtime,
            "renderer": renderer,
            "start": start,
            "operations": operations,
            "llm": llm,
        }

    async def _prepare_sdcpp_runtime(
        self,
        plan: dict[str, Any],
        *,
        path: str | None,
        backend: str | None,
    ) -> dict[str, Any]:
        if path:
            try:
                validated = engine_discovery.validate_manual_path(
                    engine_setup.STABLE_DIFFUSION_CPP,
                    path,
                )
            except engine_discovery.DiscoveryError as exc:
                raise SetupModelError(
                    exc.code,
                    exc.message,
                    status_code=exc.status_code,
                ) from exc
            status = sdcpp_runtime.status(
                plan.get("hardware") or {},
                adopted_path=validated.get("path"),
                adopted_backend=backend,
                settings=db.all_settings(),
            )
            if status.get("verified") is not True:
                raise SetupModelError(
                    "ENGINE_PROBE_REQUIRED",
                    "Check this stable-diffusion.cpp path in Settings → Models "
                    "so its binary hash and /sdcpp/v1 contract pass a confirmed "
                    "probe before setup adopts it.",
                    status_code=409,
                )
            return {
                "engine": engine_setup.STABLE_DIFFUSION_CPP,
                "state": "ready",
                "action": "reuse_adopted",
                "path": validated.get("path"),
                "binary": validated.get("binary"),
                "backend": backend,
                "verified": True,
                "requires_probe": False,
            }
        runtime_status = sdcpp_runtime.run_plan(
            plan.get("hardware") or {},
            adopted_path=engine_setup.stored_engine_path(
                engine_setup.STABLE_DIFFUSION_CPP
            ),
            adopted_backend=backend,
            settings=db.all_settings(),
        )
        if runtime_status.get("ownership") == "adopted":
            if runtime_status.get("verified") is not True:
                raise SetupModelError(
                    "ENGINE_PROBE_REQUIRED",
                    "The stored stable-diffusion.cpp path has not passed a "
                    "confirmed probe for this exact path and hash. Use Check in "
                    "Settings → Models before continuing setup.",
                    status_code=409,
                )
            return {
                "engine": engine_setup.STABLE_DIFFUSION_CPP,
                "state": "ready",
                "action": "reuse_adopted",
                "binary": runtime_status.get("binary"),
                "backend": runtime_status.get("backend"),
                "verified": True,
            }
        if (
            runtime_status.get("ownership") == "managed"
            and runtime_status.get("managed", {}).get("verified")
        ):
            return {
                "engine": engine_setup.STABLE_DIFFUSION_CPP,
                "state": "ready",
                "action": "reuse_managed",
                "binary": runtime_status.get("binary"),
                "backend": runtime_status.get("backend"),
                "verified": True,
            }
        asset = sdcpp_runtime.asset_for_host(plan.get("hardware") or {})
        selected_asset, selection = asset
        if selected_asset is None or not selection.get("ok"):
            raise SetupModelError(
                "RENDERER_BLOCKED",
                str(selection.get("message") or "stable-diffusion.cpp is unsupported on this host."),
                status_code=409,
            )
        try:
            installed = await asyncio.to_thread(
                sdcpp_runtime.install_managed,
                selected_asset,
            )
        except sdcpp_runtime.RuntimeError_ as exc:
            raise SetupModelError(
                exc.code,
                exc.message,
                status_code=409,
            ) from exc
        return {
            "engine": engine_setup.STABLE_DIFFUSION_CPP,
            "state": "ready",
            "action": "install_managed",
            "asset": selected_asset.id,
            "binary": installed.get("binary"),
            "backend": selected_asset.backend,
            "verified": True,
        }

    async def preview(
        self,
        *,
        variant_ids: list[str] | None = None,
        override_exceeds_specs: bool = False,
        engine: str | None = None,
        engine_path: str | None = None,
        engine_backend: str | None = None,
    ) -> dict[str, Any]:
        plan, selections, token, input_ids = await self._resolve_preview(
            variant_ids=variant_ids,
            override_exceeds_specs=override_exceeds_specs,
            engine=engine,
            engine_path=engine_path,
            engine_backend=engine_backend,
        )
        requested_engine, path, backend_hint, effective_engine = (
            self._normalize_engine_request(
                plan,
                engine=engine,
                engine_path=engine_path,
                engine_backend=engine_backend,
            )
        )
        public = self._public_preview(
            plan,
            selections,
            override_exceeds_specs,
            token,
            input_ids,
        )
        public["selected_engine"] = effective_engine
        public["engine_path"] = path
        public["engine_backend"] = backend_hint
        if requested_engine is not None:
            public["selected_engine"] = requested_engine
        return public

    def _normalize_engine_request(
        self,
        plan: dict[str, Any],
        *,
        engine: str | None,
        engine_path: str | None,
        engine_backend: str | None,
    ) -> tuple[str | None, str | None, str | None, str | None]:
        requested = str(engine or "").strip().lower() or None
        if requested is not None and requested not in engine_setup.ENGINE_IDS:
            raise SetupModelError(
                "UNKNOWN_ENGINE",
                f"Unknown engine: {requested}",
                status_code=422,
            )
        path = str(engine_path or "").strip() or None
        explicit = engine_setup.explicit_engine_selection()
        target = requested or explicit
        if path and target is None:
            target = (
                plan.get("suggested_engine")
                or plan.get("active_engine")
                or engine_setup.COMFYUI
            )
        if path:
            try:
                engine_discovery.validate_manual_path(str(target), path)
            except engine_discovery.DiscoveryError as exc:
                raise SetupModelError(
                    exc.code,
                    exc.message,
                    status_code=exc.status_code,
                ) from exc
        backend = str(engine_backend or "").strip().lower() or None
        effective = (
            requested
            or explicit
            or plan.get("suggested_engine")
            or plan.get("active_engine")
        )
        return requested, path, backend, effective

    async def _resolve_preview(
        self,
        *,
        variant_ids: list[str] | None,
        override_exceeds_specs: bool,
        engine: str | None = None,
        engine_path: str | None = None,
        engine_backend: str | None = None,
    ) -> tuple[
        dict[str, Any],
        list[tuple[str, Variant, dict[str, Any]]],
        str,
        list[str],
    ]:
        one_off = str(engine or "").strip().lower()
        plan = await (
            self.plan(engine=one_off)
            if one_off in engine_setup.ENGINE_IDS
            else self.plan()
        )
        requested_engine, path, backend_hint, effective_engine = (
            self._normalize_engine_request(
                plan,
                engine=engine,
                engine_path=engine_path,
                engine_backend=engine_backend,
            )
        )
        selected_ids = list(
            plan["recommended"]
            if variant_ids is None
            else variant_ids
        )
        target = effective_engine or engine_setup.COMFYUI
        for variant_id in selected_ids:
            found = self.catalog.variant(variant_id)
            if found and target not in engine_setup.variant_engines(found[1]):
                raise SetupModelError(
                    "VARIANT_ENGINE_UNSUPPORTED",
                    f"{found[1].name} is not available on "
                    f"{engine_setup.ENGINE_LABELS.get(target, target)}.",
                    status_code=409,
                )
        selections = [
            self._selection(
                variant_id,
                facts=plan["hardware"],
                override_exceeds_specs=override_exceeds_specs,
                allow_provisionable=True,
            )
            for variant_id in selected_ids
        ]
        self._capacity_preflight(
            [variant for _bundle_id, variant, _fit in selections]
        )
        token_payload = {
            "requested_variant_ids": [
                variant.id
                for _bundle_id, variant, _fit in selections
            ],
            "runtime": {
                "ready": plan["runtime"]["ready"],
                "install": plan["runtime"]["install"],
                "blocked": plan["runtime"]["blocked"],
                "contract": plan["runtime"].get("contract"),
                "runtime_id": plan["runtime"].get("runtime_id"),
                "state": plan["runtime"].get("state"),
                "actions": list(plan["runtime"].get("actions") or []),
                "completion_ready": plan["runtime"].get("completion_ready"),
                "endpoint": plan["runtime"].get("url"),
                "kind": plan["runtime"].get("kind"),
                "filesystem_authority": plan["runtime"].get(
                    "filesystem_authority"
                ),
            },
            "override_exceeds_specs": override_exceeds_specs,
            "engine": {
                "requested": requested_engine,
                "effective": effective_engine,
                "path": path,
                "backend": backend_hint,
                "suggested": plan.get("suggested_engine"),
                "active": plan.get("active_engine"),
                "verdicts": {
                    engine_id: (evaluation or {}).get("verdict")
                    for engine_id, evaluation in (
                        plan.get("engines") or {}
                    ).items()
                },
            },
            "llm": {
                "contract": (plan.get("llm") or {}).get("contract"),
                "runtime_id": (plan.get("llm") or {}).get("runtime_id"),
                "plan_state": (plan.get("llm") or {}).get("plan_state"),
                "state": (plan.get("llm") or {}).get("state"),
                "actions": list((plan.get("llm") or {}).get("actions") or []),
                "completion_ready": (
                    (plan.get("llm") or {}).get("completion_ready") is True
                ),
                "kind": (plan.get("llm") or {}).get("kind"),
                "wire_model_id": (plan.get("llm") or {}).get("wire_model_id"),
                "source_bytes": (plan.get("llm") or {}).get("source_bytes"),
                "disk_bytes": (plan.get("llm") or {}).get("disk_bytes"),
                "existing_runtime": (
                    (plan.get("llm") or {}).get("existing_runtime")
                ),
            },
            "fit": [
                {
                    "bundle_id": bundle_id,
                    "variant_id": variant.id,
                    "verdict": fit["verdict"],
                    "source_bytes": variant.source_bytes_total,
                    "disk_bytes": variant.disk_bytes_total,
                }
                for bundle_id, variant, fit in selections
            ],
        }
        token = hashlib.sha256(
            json.dumps(
                token_payload,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        return plan, selections, token, selected_ids

    def _public_preview(
        self,
        plan: dict[str, Any],
        selections: list[tuple[str, Variant, dict[str, Any]]],
        override_exceeds_specs: bool,
        token: str,
        input_ids: list[str],
    ) -> dict[str, Any]:
        public = {
            **plan,
            "input_variant_ids": input_ids,
            "requested_variant_ids": [
                variant.id
                for _bundle_id, variant, _fit in selections
            ],
            "requested": [
                {
                    "bundle_id": bundle_id,
                    "variant_id": variant.id,
                    "name": variant.name,
                    "fit": fit,
                }
                for bundle_id, variant, fit in selections
            ],
            "override_exceeds_specs": override_exceeds_specs,
        }
        public["token"] = token
        return public

    async def confirm_llm_setup(
        self,
        *,
        expected_action: str | None = None,
    ) -> dict[str, Any]:
        """Start only the managed Local Qwen setup when ComfyUI is blocked."""
        plan = await self.plan()
        llm = plan.get("llm")
        if llm is None:
            raise SetupModelError(
                "LLM_RUNTIME_UNAVAILABLE",
                "The local Qwen runtime is not available on this host.",
                status_code=409,
            )
        if llm.get("ready") is True:
            return {**llm, "operation": None}
        action = llm.get("action")
        if expected_action is not None and action != expected_action:
            raise SetupModelError(
                "SETUP_PREVIEW_CHANGED",
                "The Local Qwen setup state changed after preview; review the "
                "repair plan again.",
                status_code=409,
            )
        if action not in {"provision_managed", "start_managed"}:
            reason = next(
                iter(llm.get("reasons") or []),
                {"message": "The local Qwen runtime cannot be set up right now."},
            )
            message = (
                reason.get("message")
                if isinstance(reason, dict)
                else str(reason)
            )
            raise SetupModelError(
                "LLM_SETUP_BLOCKED",
                str(message or "The local Qwen runtime cannot be set up right now."),
                status_code=409,
            )
        return self._confirm_llm(llm) or {**llm, "operation": None}

    def _confirm_llm(
        self,
        llm: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        if llm is None:
            return None
        action = llm.get("action")
        if llm.get("ready") is True or action in {
            "reuse_managed",
            "reuse_external",
        }:
            return {**llm, "operation": None}
        if action not in {"provision_managed", "start_managed"}:
            return {
                **llm,
                "operation": None,
                "partial": True,
            }
        if self.llm_runtime is None:
            raise SetupModelError(
                "LLM_RUNTIME_UNAVAILABLE",
                "The selected local Qwen runtime is not configured.",
                status_code=409,
            )
        operation = self.llm_runtime.new_operation()
        record = _LlmSetupOperation(
            operation=operation,
            action=action,
        )
        self._llm_operations[operation.id] = record
        self._start_llm_operation(record)
        return {
            **llm,
            "operation": self._llm_operation_snapshot(record),
        }

    async def _fresh_llm_confirmation(
        self,
        selected: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        if selected is None or self.llm_runtime is None:
            return selected
        selected_action = selected.get("action")
        try:
            if selected_action in {"reuse_managed", "reuse_external"}:
                status = self._serialized(
                    await self.llm_runtime.status(integrity_mode="fresh"),
                )
                expected_kind = (
                    "managed"
                    if selected_action == "reuse_managed"
                    else "external"
                )
                if not (
                    status.get("state") == "ready"
                    and status.get("completion_ready") is True
                    and status.get("kind") == expected_kind
                    and status.get("renderer_impact") == "none"
                ):
                    raise LlmRuntimeError(
                        "The selected local Qwen reuse is no longer verified."
                    )
                return {
                    **selected,
                    "ready": True,
                    "completion_ready": True,
                    "partial": False,
                    "state": "ready",
                    "kind": expected_kind,
                    "endpoint": status.get("endpoint") or {},
                    "reasons": list(status.get("reasons") or []),
                }
            plan = self._serialized(
                await self.llm_runtime.plan(integrity_mode="fresh"),
            )
        except Exception as exc:
            return {
                **selected,
                "ready": False,
                "completion_ready": False,
                "partial": True,
                "actions": [],
                "action": None,
                "reasons": [{
                    "code": "LLM_RUNTIME_CONFIRM_UNAVAILABLE",
                    "message": str(exc)[:500] or exc.__class__.__name__,
                    "blocking": False,
                }],
                "transfer_bytes": 0,
                "source_bytes": 0,
                "required_disk_bytes": 0,
                "disk_bytes": 0,
            }
        actions = list(plan.get("actions") or [])
        fresh = {
            **selected,
            "contract": plan.get("contract"),
            "runtime_id": plan.get("runtime_id"),
            "plan_state": plan.get("state"),
            "state": plan.get("state"),
            "actions": actions,
            "action": actions[0] if len(actions) == 1 else None,
            "completion_ready": False,
            "ready": False,
            "existing_runtime": plan.get("existing_runtime"),
            "reasons": list(plan.get("reasons") or []),
            "partial": plan.get("state") == "blocked",
        }
        if (
            fresh.get("runtime_id") != selected.get("runtime_id")
            or fresh.get("contract") != selected.get("contract")
            or fresh.get("action") != selected.get("action")
            or fresh.get("wire_model_id") != selected.get("wire_model_id")
        ):
            return {
                **fresh,
                "partial": True,
                "actions": [],
                "action": None,
                "transfer_bytes": 0,
                "source_bytes": 0,
                "required_disk_bytes": 0,
                "disk_bytes": 0,
                "reasons": [
                    {
                        "code": "LLM_SETUP_PLAN_CHANGED",
                        "message": (
                            "The local Qwen plan changed after preview; "
                            "review and confirm it again."
                        ),
                        "blocking": False,
                    },
                    *list(fresh.get("reasons") or []),
                ],
            }
        return fresh

    def _start_llm_operation(self, record: _LlmSetupOperation) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(
            self._drive_llm(record),
            name=f"llm-setup-operation-{record.operation.id}",
        )
        record.task = task

    async def _drive_llm(self, record: _LlmSetupOperation) -> None:
        assert self.llm_runtime is not None
        record.state = "running"
        record.operation.status = "running"
        record.error = None
        try:
            if record.action == "provision_managed":
                await self.llm_runtime.provision(record.operation)
            status = self._serialized(await self.llm_runtime.start())
            if not (
                status.get("contract") == "kiyora-llm-runtime-v1"
                and status.get("runtime_id") == "macos-arm64-metal-qwen"
                and status.get("state") == "ready"
                and status.get("completion_ready") is True
                and status.get("renderer_impact") == "none"
                and (status.get("endpoint") or {}).get("model_ready") is True
            ):
                reason = next(
                    iter(status.get("reasons") or []),
                    {
                        "message": (
                            "The local Qwen endpoint did not become verified."
                        )
                    },
                )
                raise LlmRuntimeError(
                    str(
                        reason.get("message")
                        if isinstance(reason, dict)
                        else reason
                    )
                )
            record.status = status
            record.state = "ready"
            record.operation.status = "ready"
            if self.llm_ready is not None:
                try:
                    result = self.llm_ready()
                    if isinstance(result, Awaitable):
                        await result
                except Exception as exc:
                    log.warning(
                        "llm_setup_provider_refresh_failed error=%s",
                        exc.__class__.__name__,
                    )
        except asyncio.CancelledError:
            record.operation.cancel()
            record.state = "cancelled"
            record.operation.status = "cancelled"
        except LlmRuntimeCancelled:
            record.state = "cancelled"
            record.operation.status = "cancelled"
        except Exception as exc:
            record.state = "failed"
            record.operation.status = "failed"
            record.error = {
                "code": (
                    "LLM_RUNTIME_UNAVAILABLE"
                    if isinstance(exc, LlmRuntimeError)
                    else "LLM_SETUP_FAILED"
                ),
                "message": str(exc)[:500],
                "retryable": True,
                "file_id": None,
            }

    def _llm_operation_snapshot(
        self,
        record: _LlmSetupOperation,
    ) -> dict[str, Any]:
        state = record.state
        allowed = (
            ["cancel"]
            if state in {"pending", "running"}
            else ["retry"]
            if state in {"failed", "cancelled"}
            else []
        )
        return {
            "kind": "llm_setup",
            "operation_id": record.operation.id,
            "action": record.action,
            "provider_id": "qwen-local",
            "wire_model_id": "qwen3",
            "state": state,
            "status": record.status,
            "logs": list(record.operation.logs),
            "error": dict(record.error) if record.error else None,
            "allowed_actions": allowed,
            "cancel_requested": record.operation.cancel_requested,
        }

    async def llm_operation(
        self,
        operation_id: str,
    ) -> dict[str, Any]:
        record = self._llm_operations.get(operation_id)
        if record is None:
            raise SetupModelError(
                "OPERATION_NOT_FOUND",
                "The local Qwen setup operation is unknown.",
                status_code=404,
            )
        return self._llm_operation_snapshot(record)

    async def wait_llm_operation(
        self,
        operation_id: str,
    ) -> dict[str, Any]:
        record = self._llm_operations.get(operation_id)
        if record is None:
            raise SetupModelError(
                "OPERATION_NOT_FOUND",
                "The local Qwen setup operation is unknown.",
                status_code=404,
            )
        if record.task is not None:
            try:
                await record.task
            except asyncio.CancelledError:
                if record.state != "cancelled":
                    record.state = "cancelled"
                    record.operation.status = "cancelled"
        return self._llm_operation_snapshot(record)

    async def control_llm_operation(
        self,
        operation_id: str,
        action: str,
    ) -> dict[str, Any]:
        record = self._llm_operations.get(operation_id)
        if record is None:
            raise SetupModelError(
                "OPERATION_NOT_FOUND",
                "The local Qwen setup operation is unknown.",
                status_code=404,
            )
        if action == "cancel":
            if record.state not in {"pending", "running"}:
                raise SetupModelError(
                    "ACTION_NOT_ALLOWED",
                    "Cancel is not allowed in the current state.",
                )
            record.operation.cancel()
            if record.task is not None and not record.task.done():
                record.task.cancel()
                await asyncio.gather(record.task, return_exceptions=True)
            if record.state not in {"cancelled", "failed"}:
                record.state = "cancelled"
                record.operation.status = "cancelled"
            return self._llm_operation_snapshot(record)
        if action == "retry":
            if record.state not in {"failed", "cancelled"}:
                raise SetupModelError(
                    "ACTION_NOT_ALLOWED",
                    "Retry is only allowed for a failed or cancelled operation.",
                )
            operation = self.llm_runtime.new_operation() if self.llm_runtime else None
            if operation is None:
                raise SetupModelError(
                    "LLM_RUNTIME_UNAVAILABLE",
                    "The local Qwen runtime is not configured.",
                )
            operation.id = record.operation.id
            replacement = _LlmSetupOperation(
                operation=operation,
                action=record.action,
            )
            self._llm_operations[operation_id] = replacement
            self._start_llm_operation(replacement)
            return self._llm_operation_snapshot(replacement)
        raise SetupModelError(
            "ACTION_NOT_ALLOWED",
            "The local Qwen action is not supported.",
            status_code=422,
        )

    def _capacity_preflight(self, variants: list[Variant]) -> None:
        artifacts: dict[str, Any] = {}
        roots: list[tuple[Path, int]] = []
        source_bytes = 0
        for variant in variants:
            for artifact in variant.artifacts:
                if artifact.destination not in artifacts:
                    artifacts[artifact.destination] = artifact
                    source_bytes += artifact.source_bytes
                    parts = Path(artifact.destination).parts
                    if len(parts) < 2:
                        raise SetupModelError(
                            "DESTINATION_INVALID",
                            "The selected model has an invalid destination.",
                            status_code=422,
                        )
                    try:
                        resolved = self.resolver.for_variant(
                            variant,
                        ).resolve_for_sizing(parts[0])
                    except ModelDownloadError as exc:
                        raise SetupModelError(
                            exc.code,
                            "The selected model folder is not safely available for setup.",
                            status_code=409,
                        ) from exc
                    roots.append((resolved.path, artifact.disk_bytes))
        reservations: dict[tuple[Any, ...], dict[str, Any]] = {}
        for root, required in roots:
            facts = self.hardware_probe(
                models_root=root,
                staging_root=self.runtime_manager.data_dir,
            )
            disk = facts.get("disk") or {}
            available = disk.get("destination_free_bytes")
            writable = disk.get("destination_writable")
            if writable is False:
                raise SetupModelError(
                    "DESTINATION_NOT_WRITABLE",
                    "The selected model destination is not writable.",
                    status_code=409,
                )
            try:
                stat = root.stat()
                volume = (
                    "device",
                    getattr(stat, "st_dev", None),
                )
            except OSError:
                anchor = root
                while not anchor.exists() and anchor != anchor.parent:
                    anchor = anchor.parent
                volume = ("path", str(anchor.resolve()))
            reservation = reservations.setdefault(
                volume,
                {
                    "available": available,
                    "required": 0,
                    "paths": set(),
                },
            )
            reservation["required"] += required
            reservation["paths"].add(str(root))
            if reservation["available"] is None and available is not None:
                reservation["available"] = available
        for reservation in reservations.values():
            available = reservation["available"]
            required = reservation["required"]
            if isinstance(available, int) and available < required:
                raise SetupModelError(
                    "INSUFFICIENT_DISK",
                    "The complete selected model set does not fit on the destination.",
                    status_code=409,
                )
        staging = self.hardware_probe(
            models_root=self.runtime_manager.models_root,
            staging_root=self.runtime_manager.data_dir,
        ).get("disk") or {}
        staging_free = staging.get("staging_free_bytes")
        if isinstance(staging_free, int) and staging_free < source_bytes:
            raise SetupModelError(
                "INSUFFICIENT_STAGING_DISK",
                "The complete selected model set does not fit in staging space.",
                status_code=409,
            )

    async def operation(
        self,
        action: str,
        bundle_id: str,
        variant_id: str,
        *,
        override_exceeds_specs: bool = False,
    ) -> dict[str, Any]:
        inputs = await self.renderer_inputs()
        direct_variant = self.catalog.variant(variant_id)
        comfy_variant = not direct_variant or (
            engine_setup.COMFYUI in engine_setup.variant_engines(direct_variant[1])
        )
        if direct_variant and self._variant_uses_backend(variant_id, "mps"):
            try:
                self._require_mac_write_authority(inputs)
            except SetupModelError as exc:
                raise SetupModelError(
                    "RENDERER_NOT_READY",
                    "Use the confirmed setup flow for this Mac model until "
                    "the managed renderer and model-folder authority are verified.",
                    status_code=409,
                ) from exc
        if (
            action == "install"
            and comfy_variant
            and (
                inputs.runtime_preflight["ok"] is False
                or (
                    inputs.runtime_plan is not None
                    and inputs.runtime_plan.get("state") == "blocked"
                )
            )
        ):
            raise SetupModelError(
                "RUNTIME_BLOCKED",
                "The ComfyUI runtime cannot safely install models.",
                status_code=409,
            )

        fit = None
        if action == "install":
            selected_bundle, selected_variant, fit = self._selection(
                variant_id,
                facts=inputs.hardware,
                override_exceeds_specs=override_exceeds_specs,
                allow_fallback=False,
            )
        else:
            try:
                selected_bundle, selected_variant = self._exact_variant(
                    variant_id,
                    require_capacity=action == "repair",
                )
            except ModelDownloadError as exc:
                raise SetupModelError(
                    exc.code,
                    "The selected model folder is not safely available for setup.",
                    status_code=409,
                ) from exc
        if action == "repair":
            repair_facts = self._hardware_for_variant(
                selected_variant,
                inputs.hardware,
            )
            repair_fit = self._sanitize_fit(
                self._fit_for_use(
                    repair_facts,
                    selected_variant,
                    allow_provisionable=False,
                ),
                fallback_allowed=True,
            )
            if repair_fit["verdict"] == "unsupported":
                raise SetupModelError(
                    "MODEL_UNSUPPORTED",
                    "This model is unsupported on this machine and cannot be repaired.",
                    status_code=409,
                )
        if selected_bundle != bundle_id:
            raise SetupModelError(
                "VARIANT_NOT_IN_BUNDLE",
                "The model variant does not belong to the requested bundle.",
                status_code=422,
            )
        if action not in MODEL_CREATE_ACTIONS:
            raise SetupModelError(
                "ACTION_NOT_ALLOWED",
                "The model action is not supported.",
                status_code=422,
            )
        method = getattr(self.downloads, action)
        try:
            result = await asyncio.to_thread(
                method,
                bundle_id,
                selected_variant.id,
            )
        except ModelDownloadError as exc:
            raise SetupModelError(exc.code, str(exc)) from exc
        self._schedule(result["operation_id"])
        return {
            **result,
            "fit": fit,
            "maintenance": action in {"verify", "repair"},
        }

    def _exact_variant(
        self,
        variant_id: str,
        *,
        require_capacity: bool,
    ) -> tuple[str, Variant]:
        selected = self.catalog.variant(variant_id)
        if selected is None:
            raise SetupModelError(
                "VARIANT_NOT_FOUND",
                "The model variant is unknown.",
                status_code=404,
            )
        bundle, variant = selected
        try:
            (rating_policy.current()).require(
                variant,
                label=f"Model variant {variant.id}",
                setup=True,
            )
        except rating_policy.RatingPolicyError as exc:
            raise SetupModelError(
                "MODEL_NOT_ALLOWED",
                str(exc),
                status_code=404,
            ) from exc
        if require_capacity:
            self._capacity_preflight([variant])
        return bundle.id, variant

    def _schedule(self, operation_id: str) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if operation_id in self._operation_tasks:
            return
        task = loop.create_task(
            self._drive(operation_id),
            name=f"model-operation-{operation_id}",
        )
        self._operation_tasks[operation_id] = task
        def observe(done: asyncio.Task[dict[str, Any]]) -> None:
            self._operation_tasks.pop(operation_id, None)
            if done.cancelled():
                return
            try:
                result = done.exception()
            except asyncio.CancelledError:
                return
            if result is not None:
                log.error(
                    "model_operation_driver_failed operation=%s error=%s",
                    operation_id,
                    result.__class__.__name__,
                )

        task.add_done_callback(observe)

    async def _drive(self, operation_id: str) -> dict[str, Any]:
        full_authority_check = True
        while True:
            current = await asyncio.to_thread(
                self.downloads.snapshot,
                operation_id,
            )
            if current["state"] in {"ready", "failed", "paused", "cancelled"}:
                return current
            try:
                await self._require_operation_write_authority(
                    current,
                    lightweight=not full_authority_check,
                )
            except SetupModelError as exc:
                return await asyncio.to_thread(
                    self.downloads.fail_recoverably,
                    operation_id,
                    code=exc.code,
                    message=exc.message,
                )
            full_authority_check = False
            snapshot = await asyncio.to_thread(
                self.downloads.advance,
                operation_id,
                max_chunks=16,
            )
            if snapshot["state"] in {"ready", "failed", "paused", "cancelled"}:
                self._record_verified_operation(snapshot)
                return snapshot
            await asyncio.sleep(0)

    async def control(
        self,
        operation_id: str,
        action: str,
    ) -> dict[str, Any]:
        if action not in MODEL_CONTROL_ACTIONS:
            raise SetupModelError(
                "ACTION_NOT_ALLOWED",
                "The model action is not supported.",
                status_code=422,
            )
        try:
            current = await asyncio.to_thread(
                self.downloads.snapshot,
                operation_id,
            )
            if action in {"advance", "resume", "retry"}:
                await self._require_operation_write_authority(current)
            if action == "advance":
                result = await asyncio.to_thread(
                    self.downloads.advance,
                    operation_id,
                )
            else:
                method = getattr(self.downloads, action)
                result = await asyncio.to_thread(method, operation_id)
        except ModelDownloadError as exc:
            raise SetupModelError(
                exc.code,
                str(exc),
                status_code=(
                    404
                    if exc.code in {"OPERATION_NOT_FOUND", "UNKNOWN_OPERATION"}
                    else 409
                ),
            ) from exc
        if action == "resume" or action == "retry":
            self._schedule(operation_id)
        return result

    async def _require_operation_write_authority(
        self,
        operation: dict[str, Any],
        *,
        lightweight: bool = False,
    ) -> None:
        variant_id = operation.get("variant_id")
        if not isinstance(variant_id, str) or not self._variant_uses_backend(
            variant_id,
            "mps",
        ):
            return
        if lightweight:
            await self._require_live_mac_write_authority()
            return
        self._require_mac_write_authority(
            await self.renderer_inputs(),
        )

    async def _require_live_mac_write_authority(self) -> None:
        managed = await self._managed_process_owned()
        try:
            detection = await self.runtime_manager.detect(
                managed_process_owned=managed,
            )
        except ComfyRuntimeError as exc:
            self._invalidate_live_runtime_authority()
            raise SetupModelError(
                "RENDERER_AUTHORITY_UNVERIFIED",
                "The managed MPS renderer lost verified ownership or endpoint "
                "readiness; model files were not changed.",
                status_code=409,
            ) from exc
        self.resolver.update(
            detection,
            managed_process_owned=managed,
            allow_planned_managed=False,
            planned_sizing_only=True,
        )
        if not (
            managed
            and detection.kind == "managed"
            and detection.reachable
            and detection.filesystem_authority == "verified_local"
            and mps_renderer_devices_verified(detection.renderer_devices)
        ):
            self._invalidate_live_runtime_authority()
            raise SetupModelError(
                "RENDERER_AUTHORITY_UNVERIFIED",
                "The managed MPS renderer lost verified ownership or endpoint "
                "readiness; model files were not changed.",
                status_code=409,
            )

    async def _managed_process_owned(self) -> bool:
        return bool(await asyncio.to_thread(self.managed_process))

    def _invalidate_live_runtime_authority(self) -> None:
        if self._runtime_status is not None:
            self._runtime_status = {
                **self._runtime_status,
                "state": "provisionable",
                "completion_ready": False,
                "endpoint": {
                    **(self._runtime_status.get("endpoint") or {}),
                    "ready": False,
                },
            }
        self._sync_runtime_profile_gate()

    async def snapshot(self, operation_id: str) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(
                self.downloads.snapshot,
                operation_id,
            )
        except ModelDownloadError as exc:
            raise SetupModelError(exc.code, str(exc), status_code=404) from exc

    def recent_operations(self, limit: int = 10) -> list[dict[str, Any]]:
        return self.downloads.recent_operations(limit=limit)

    async def wait(self, operation_id: str) -> dict[str, Any]:
        task = self._operation_tasks.get(operation_id)
        if task is not None:
            return await task
        snapshot = await self.snapshot(operation_id)
        if snapshot["state"] in {"pending", "downloading", "verifying"}:
            return await self._drive(operation_id)
        return snapshot

    async def catalog_public(
        self,
        *,
        operation_id: str | None = None,
    ) -> dict[str, Any]:
        plan = await self.plan()
        variants = plan["variants"]
        body: dict[str, Any] = {
            "runtime": plan["runtime"],
            "hardware": plan["hardware"],
            "recommended": plan["recommended"],
            "variants": variants,
            "blocked": plan["blocked"],
            "engine": plan.get("engine"),
            "active_engine": plan.get("active_engine"),
            "suggested_engine": plan.get("suggested_engine"),
            "default_engine": plan.get("default_engine"),
            "selected_engine": plan.get("selected_engine"),
            "compatible_engines": plan.get("compatible_engines") or [],
            "no_default_warning": plan.get("no_default_warning"),
            "engines": plan.get("engines") or {},
        }
        if "llm" in plan:
            body["llm"] = plan["llm"]
        if operation_id:
            body["operation"] = await self.snapshot(operation_id)
        return body

    async def refresh_profile_gate(self) -> None:
        await self.renderer_inputs()
        await self._refresh_verified_artifact_proof()
        self._sync_runtime_profile_gate()

    async def close(self) -> None:
        tasks = list(self._operation_tasks.values())
        llm_records = [
            record
            for record in self._llm_operations.values()
            if record.task is not None
            and not record.task.done()
        ]
        for record in llm_records:
            record.operation.cancel()
            if record.task is not None:
                record.task.cancel()
        tasks.extend(
            record.task
            for record in llm_records
            if record.task is not None
        )
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        for record in llm_records:
            if record.state not in {"ready", "failed", "cancelled"}:
                record.state = "cancelled"
                record.operation.status = "cancelled"
