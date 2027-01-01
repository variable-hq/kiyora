from __future__ import annotations

import asyncio
import contextlib
import json
import os
import time
import traceback
import uuid
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import websockets

from . import (
    color_palette,
    config,
    db,
    editor_inpaint,
    engine_setup,
    media,
    model_sources,
    naming,
    notifiers,
    paid,
    postprocess,
    rating_policy,
    region_edit,
    studio_extract,
    sysmon,
    webhooks,
)
from .backends import Backend, BackendRegistry
from .comfy import ComfyError, ComfyFreeResult, ComfyTargetedInterruptUnsupported
from .engines.base import (
    EngineContractError,
    EngineError,
    EngineUnavailable,
)
from .engines.stable_diffusion_cpp import (
    StableDiffusionCppAdapter,
    confirm_cancellation,
    data_url_for_file,
    decode_media_result,
    request_for_job,
)
from .engines.stable_diffusion_cpp import renderer_evidence as sdcpp_renderer_evidence
from .logging_setup import event, log, save_error_artifact
from .workflows import (
    Profile,
    ProfileRegistry,
    WorkflowError,
    build_workflow,
    engine_context,
)


def _ms_between(start: str | None, end: str | None) -> int | None:
    if not start or not end:
        return None
    try:
        a = datetime.fromisoformat(start)
        b = datetime.fromisoformat(end)
        return max(0, int((b - a).total_seconds() * 1000))
    except ValueError:
        return None


@dataclass
class JobRuntimeState:
    assistant_unload_attempted: bool = False
    assistant_runtime_suspended: bool = False
    assistant_provider: Any = None
    local_gpu_lease: bool = False
    metrics: dict[str, Any] = field(default_factory=dict)


@dataclass
class ProgressWatch:
    started_at: float = field(default_factory=time.monotonic)
    last_progress_at: float = field(default_factory=time.monotonic)
    last_progress_iso: str = field(default_factory=db.now_iso)
    phase: str = "queued"
    progress_seen: bool = False
    sampling_done: bool = False
    last_progress_value: int | None = None
    last_progress_max: int | None = None

    def mark_event(self, now: float, *, phase: str | None = None) -> None:
        self.last_progress_at = now
        self.last_progress_iso = db.now_iso()
        if phase is not None:
            self.phase = phase

    def mark_progress(self, now: float, value: int, maximum: int) -> None:
        changed = (
            not self.progress_seen
            or value != self.last_progress_value
            or maximum != self.last_progress_max
        )
        if changed:
            self.last_progress_at = now
            self.last_progress_iso = db.now_iso()
        self.progress_seen = True
        self.last_progress_value = value
        self.last_progress_max = maximum
        if maximum > 0 and value >= maximum:
            self.sampling_done = True
            self.phase = "decoding"
        else:
            self.phase = "sampling"


@dataclass
class RuntimeRecovery:
    job_id: str
    client: Any
    prompt_id: str
    runtime: JobRuntimeState
    attempts: int = 0
    last_result: dict[str, Any] = field(default_factory=dict)
    backend: Any = None
    exhausted: bool = False
    last_logged_attempt: int = 0
    last_logged_reason: str | None = None
    engine: str = engine_setup.COMFYUI
    owned_server: bool = False
    unknown_submit: bool = False


class OutputCleanupError(RuntimeError):
    pass


class ComfyStall(ComfyError):
    def __init__(
        self,
        message: str,
        *,
        stall: dict[str, Any] | None = None,
        recovery: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            detail=json.dumps(
                {"stall": stall or {}, "recovery": recovery or {}},
                ensure_ascii=False,
            )[:4000],
        )
        self.stall = stall or {}
        self.recovery = recovery or {}


class JobManager:
    def __init__(
        self,
        registry: ProfileRegistry,
        backends: BackendRegistry,
        loras: Any = None,
        assistant_provider: Any = None,
        *,
        stack_manager: Any = None,
    ) -> None:
        self.registry = registry
        self.backends = backends
        self.loras = loras
        self.assistant_provider = assistant_provider
        self.stack_manager = stack_manager
        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._cancelled: set[str] = set()
        self._owned_outputs: dict[str, set[Path]] = {}
        self._cancel_operations: dict[str, asyncio.Task[dict[str, Any]]] = {}
        self._runtime_condition = asyncio.Condition()
        self._local_job_owner: str | None = None
        self._local_assistant_owners: set[str] = set()
        self._runtime_recoveries: dict[str, RuntimeRecovery] = {}
        self._runtime_recovery_tasks: dict[str, asyncio.Task[None]] = {}
        self._llm_stopped_by_memory_guard = False
        self._comfy_restart_times: list[float] = []
        self._last_local_engine: str | None = None

    def set_assistant_provider(self, provider: Any = None) -> None:
        self.assistant_provider = provider

    async def acquire_local_assistant(self, owner_id: str) -> None:
        """Hold an assistant GPU lease for local Chat or Enhance.

        T014 owns deciding when a request uses a local assistant runtime. Jobs
        wait for these leases before unloading the assistant and acquiring the
        local GPU.
        """
        owner = str(owner_id).strip()
        if not owner:
            raise ValueError("local assistant lease owner is required")
        async with self._runtime_condition:
            if owner in self._local_assistant_owners:
                return
            recovering_owner = self._local_job_owner
            if recovering_owner:
                self._start_runtime_recovery(recovering_owner)
            await self._runtime_condition.wait_for(
                lambda: self._local_job_owner is None
            )
            self._local_assistant_owners.add(owner)

    async def retry_runtime_recovery(self, job_id: str) -> bool:
        """Retry cancellation reconciliation for a retained local job owner."""
        if not self.runtime_recovery_retry_eligible(job_id):
            return False
        recovery = self._runtime_recoveries.get(job_id)
        if recovery is None:
            return False
        recovery.exhausted = False
        self._record_runtime_recovery(
            job_id,
            {
                **recovery.last_result,
                "confirmed": False,
                "recovering": True,
                "attempts": recovery.attempts,
                "reason": "Cancellation reconciliation requested.",
            },
        )
        return self._start_runtime_recovery(job_id)

    def runtime_recovery_live(self, job_id: str) -> bool:
        recovery = self._runtime_recoveries.get(job_id)
        return (
            (recovery is not None and not recovery.exhausted)
            or job_id in self._runtime_recovery_tasks
        )

    def runtime_recovery_stream_live(self, job_id: str) -> bool:
        return (
            self.runtime_recovery_live(job_id)
            or job_id in self._cancel_operations
            or job_id in self._cancelled
        )

    def runtime_recovery_retry_eligible(self, job_id: str) -> bool:
        if (
            job_id not in self._runtime_recoveries
            or job_id in self._runtime_recovery_tasks
        ):
            return False
        job = db.get_job(job_id)
        if job is None or job.get("status") not in {"cancelled", "failed"}:
            return False
        cancellation = dict(
            (job.get("metrics") or {}).get("prompt_cancellation") or {}
        )
        return bool(cancellation and not cancellation.get("confirmed"))

    async def abandon_runtime_recovery(
        self,
        job_id: str,
        *,
        confirmed: bool = False,
    ) -> bool:
        """Operator escape hatch for an unconfirmable native cancellation.

        The server may be external and permanently unreachable. Releasing the
        local lease is explicit and never inferred from a refused connection or
        timeout alone.
        """
        if not confirmed:
            return False
        recovery = self._runtime_recoveries.get(job_id)
        if recovery is None or recovery.engine != engine_setup.STABLE_DIFFUSION_CPP:
            return False
        task = self._runtime_recovery_tasks.get(job_id)
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self._runtime_recovery_tasks.pop(job_id, None)
        self._runtime_recoveries.pop(job_id, None)
        result = {
            **recovery.last_result,
            "confirmed": False,
            "pending_removed": False,
            "running_interrupted": False,
            "verified": False,
            "recovering": False,
            "attempts": recovery.attempts,
            "reason": (
                "Operator freed the queue while the server may still be rendering."
            ),
        }
        self._record_runtime_recovery(job_id, result)
        await self._recover_runtime(job_id, recovery.runtime)
        if recovery.runtime.local_gpu_lease:
            await self._release_local_job(job_id)
        event(
            "job_runtime_recovery_released",
            job_id=job_id,
            engine=recovery.engine,
            attempts=recovery.attempts,
        )
        return True

    def _sdcpp_service_recorded_owned(self) -> bool:
        if self.stack_manager is None:
            return False
        checker = getattr(self.stack_manager, "managed_process_recorded", None)
        if not callable(checker):
            return False
        try:
            return bool(checker(engine_setup.STABLE_DIFFUSION_CPP))
        except Exception:
            return False

    async def _sdcpp_owned_server_exited(self, recovery: RuntimeRecovery) -> bool:
        if not recovery.owned_server or self.stack_manager is None:
            return False
        checker = getattr(self.stack_manager, "owned_service_exited", None)
        if not callable(checker):
            return False
        try:
            return bool(
                checker(
                    engine_setup.STABLE_DIFFUSION_CPP,
                    previously_owned=True,
                )
            )
        except TypeError:
            try:
                return bool(checker(engine_setup.STABLE_DIFFUSION_CPP))
            except Exception:
                return False
        except Exception:
            return False

    async def release_local_assistant(self, owner_id: str) -> None:
        owner = str(owner_id).strip()
        async with self._runtime_condition:
            self._local_assistant_owners.discard(owner)
            self._runtime_condition.notify_all()

    @asynccontextmanager
    async def local_assistant_lease(self, owner_id: str):
        await self.acquire_local_assistant(owner_id)
        try:
            yield
        finally:
            await self.release_local_assistant(owner_id)

    async def start(self) -> None:
        self._task = asyncio.create_task(self._worker(), name="kiyora-worker")
        log.info("worker_started")

    async def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        recovery_tasks = list(self._runtime_recovery_tasks.values())
        for task in recovery_tasks:
            task.cancel()
        if recovery_tasks:
            await asyncio.gather(*recovery_tasks, return_exceptions=True)
        async with self._runtime_condition:
            self._runtime_condition.notify_all()
        log.info("worker_stopped")

    def wake(self) -> None:
        self._wake.set()

    async def cancel(self, job_id: str) -> dict:
        job = db.get_job(job_id)
        if not job:
            raise KeyError(job_id)
        if job["status"] == "queued":
            db.update_job(job_id, status="cancelled", completed_at=db.now_iso())
            paid.release(job_id)
            return db.get_job(job_id)  # type: ignore[return-value]
        if job["status"] == "running":
            self._cancelled.add(job_id)
            finished_iso = db.now_iso()
            db.update_job(job_id, status="cancelled", completed_at=finished_iso,
                          error="Cancelled by user.", error_type="cancelled")
            self._set_runtime(job_id, phase="cancelled", completed=True)
            prompt_id = str(job.get("comfy_prompt_id") or "").strip()
            cancellation: dict[str, Any] | None = None
            job_engine = str(job.get("engine") or "comfyui").strip().lower()
            if prompt_id and job_engine == engine_setup.STABLE_DIFFUSION_CPP:
                task = self._cancel_operations.get(job_id)
                if task is None:
                    task = asyncio.create_task(
                        self._cancel_sdcpp_job(prompt_id),
                        name=f"kiyora-sdcpp-cancel-{job_id}",
                    )
                    self._cancel_operations[job_id] = task
                try:
                    cancellation = await asyncio.shield(task)
                except Exception as exc:
                    cancellation = {
                        "confirmed": False,
                        "reason": str(exc)[:500],
                    }
            elif prompt_id:
                try:
                    backend = self.backends.resolve(job.get("backend"))
                    cancellation = await self._ensure_cancel_operation(
                        job_id,
                        backend.client(),
                        prompt_id,
                    )
                except Exception as exc:
                    log.warning(
                        "owned_prompt_cancel_failed job=%s prompt=%s error=%s",
                        job_id,
                        prompt_id,
                        exc,
                    )
                    cancellation = {
                        "confirmed": False,
                        "reason": str(exc)[:500],
                    }
            if cancellation is not None:
                runtime_metrics = self._cancellation_metrics(cancellation)
                current = db.get_job(job_id) or {}
                metrics = dict(current.get("metrics") or {})
                metrics.update(runtime_metrics)
                db.update_job(job_id, metrics=metrics)
            elapsed = _ms_between(job.get("started_at"), finished_iso)
            try:
                hourly = getattr(self.backends.resolve(job.get("backend")), "hourly_usd", 0.0)
            except KeyError:
                hourly = 0.0
            paid.settle(job_id, elapsed_ms=elapsed, hourly_usd=hourly)
            event("job_cancelled", job_id=job_id)
            await self._notify_runtime_waiters()
            return db.get_job(job_id)  # type: ignore[return-value]
        return job

    async def _worker(self) -> None:
        while not self._stop.is_set():
            job = db.claim_next_job()
            if job is None:
                self._wake.clear()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), timeout=2.0)
                continue
            await self._run(job)

    async def _run(self, job: dict) -> None:
        job_id = job["id"]
        engine_id = str(job.get("engine") or "comfyui").strip().lower()
        if engine_id == engine_setup.STABLE_DIFFUSION_CPP:
            await self._run_sdcpp(job)
            return
        started = time.monotonic()
        started_iso = db.now_iso()
        backend: Backend | None = None
        event("job_started", job_id=job_id, profile=job["profile"],
              source=job["source"], backend=job.get("backend"),
              mode=job.get("mode"), engine=engine_id)
        metrics: dict[str, Any] = {
            "profile": job["profile"],
            "source": job["source"],
            "backend": job.get("backend", "local"),
            "engine": "comfyui",
            "loras": [item.get("id") for item in (job.get("params") or {}).get("loras", [])],
            "queue_wait_ms": _ms_between(job["created_at"], started_iso),
        }
        runtime = JobRuntimeState()
        prepared_editor_dir: Path | None = None
        grade_meta: dict[str, Any] | None = None
        self._owned_outputs[job_id] = set()
        try:
            provenance = rating_policy.job_execution_provenance(
                job,
                self.registry,
                self.backends,
                self.loras,
            )
            if provenance is None:
                raise rating_policy.RatingPolicyError(
                    "Job is unavailable under the active content policy"
                )
            if (
                job.get("policy_rating") is None
                and job.get("policy_origin") is None
            ):
                db.update_job(
                    job_id,
                    policy_rating=provenance[0],
                    policy_origin=provenance[1],
                )
                job = {**job, "policy_rating": provenance[0], "policy_origin": provenance[1]}
            backend = self.backends.resolve(job.get("backend"))
            client = backend.client()
            if backend.check_models and model_sources.has_extra_sources():
                evidence = await model_sources.get_renderer_evidence(
                    backend,
                    fresh=True,
                )
                with model_sources.renderer_context(evidence):
                    profile = self.registry.get(
                        job["profile"],
                        check_models=True,
                    )
            else:
                profile = self.registry.get(
                    job["profile"],
                    check_models=backend.check_models,
                )
            if profile.id == editor_inpaint.CANDIDATE_PROFILE:
                if not backend.is_local:
                    raise WorkflowError("Profile sdxl_inpaint is local-only")
                definitions = await client.object_info(timeout=5.0)
                editor_inpaint.require_runtime_nodes(definitions)
                editor = editor_inpaint.editor_from_params(job.get("params") or {})
                if editor is None:
                    raise WorkflowError(
                        "Inpaint job is missing its validated editor request"
                    )
                upload_ids = editor_inpaint.editor_upload_ids(editor)
                upload_records: dict[str, dict[str, Any]] = {}
                for upload_id in upload_ids:
                    upload_record = db.get_upload(upload_id)
                    if upload_record is None:
                        raise WorkflowError(
                            "Inpaint source or mask upload disappeared"
                        )
                    upload_records[upload_id] = upload_record
                editor_inpaint.validate_request_inputs(
                    editor_inpaint.job_request(
                        contract=(job.get("params") or {}).get("editor", {}).get(
                            "contract"
                        ),
                        prompt=job["prompt"],
                        profile_id=profile.id,
                        editor=editor,
                    ),
                    upload_records,
                )
            self._set_runtime(job_id, phase="preparing")
            await self._prepare_runtime(job_id, backend, client, profile, runtime)
            if self._job_cancelled(job_id):
                return
            if rating_policy.job_execution_provenance(
                job,
                self.registry,
                self.backends,
                self.loras,
            ) is None:
                raise rating_policy.RatingPolicyError(
                    "Job became unavailable under the active content policy"
                )
            if profile.utility == "remove_bg":
                outputs = await self._run_remove_bg(job)
                for output in outputs:
                    self._owned_outputs[job_id].add(
                        (config.OUTPUT_DIR / output).resolve()
                    )
                if job_id in self._cancelled:
                    return
            elif profile.utility:
                raise WorkflowError(f"Unsupported utility profile: {profile.utility}")
            else:
                input_filenames: list[str] = []
                if profile.input or profile.inputs:
                    upload_ids = list(job.get("inputs") or [])
                    if not upload_ids and job.get("input_id"):
                        upload_ids = [job["input_id"]]
                    if not upload_ids:
                        raise WorkflowError(
                            f"Profile {profile.id} needs an uploaded {profile.input_kind()}"
                        )
                    transfer_paths: dict[str, Path] = {}
                    for upload_id in upload_ids:
                        if self._job_cancelled(job_id):
                            return
                        if rating_policy.job_execution_provenance(
                            job,
                            self.registry,
                            self.backends,
                            self.loras,
                        ) is None:
                            raise rating_policy.RatingPolicyError(
                                "Job became unavailable under the active content policy"
                            )
                        upload = db.get_upload(upload_id)
                        if not upload:
                            raise WorkflowError("Input upload not found")
                        transfer_path = upload["path"]
                        if (
                            profile.id == editor_inpaint.CANDIDATE_PROFILE
                            and len(upload_ids) == 2
                            and upload_id == upload_ids[0]
                        ):
                            source_upload = upload
                            mask_upload = db.get_upload(upload_ids[1])
                            if mask_upload is None:
                                raise WorkflowError("Inpaint mask upload not found")
                            prepared_source, prepared_mask = await asyncio.to_thread(
                                editor_inpaint.prepare_uploads,
                                job_id,
                                source_path=source_upload["path"],
                                mask_path=mask_upload["path"],
                            )
                            prepared_editor_dir = prepared_source.parent
                            transfer_paths = {
                                upload_ids[0]: prepared_source,
                                upload_ids[1]: prepared_mask,
                            }
                        prepared = transfer_paths.get(upload_id)
                        transfer_path = str(prepared) if prepared else upload["path"]
                        if backend.is_local:
                            self._set_runtime(
                                job_id,
                                phase="transferring_inputs",
                                completed_inputs=len(input_filenames),
                                total_inputs=len(upload_ids),
                            )
                            input_filenames.append(
                                media.copy_to_comfy_input(transfer_path, upload_id)
                            )
                        else:
                            self._set_runtime(
                                job_id,
                                phase="uploading_inputs",
                                completed_inputs=len(input_filenames),
                                total_inputs=len(upload_ids),
                            )
                            suffix = Path(transfer_path).suffix.lower()
                            name = f"{upload['id']}{suffix}"
                            try:
                                stored = await client.upload_image(transfer_path, name)
                            except Exception as exc:
                                event(
                                    "remote_upload_failed", job_id=job_id,
                                    backend=backend.id, upload_id=upload_id,
                                    error=str(exc)[:300],
                                )
                                raise
                            input_filenames.append(stored)
                        if self._job_cancelled(job_id):
                            return
                        if rating_policy.job_execution_provenance(
                            job,
                            self.registry,
                            self.backends,
                            self.loras,
                        ) is None:
                            raise rating_policy.RatingPolicyError(
                                "Job became unavailable under the active content policy"
                            )
                    if self._job_cancelled(job_id):
                        return
                    if rating_policy.job_execution_provenance(
                        job,
                        self.registry,
                        self.backends,
                        self.loras,
                    ) is None:
                        raise rating_policy.RatingPolicyError(
                            "Job became unavailable under the active content policy"
                        )
                    if not backend.is_local:
                        event(
                            "remote_inputs_uploaded", job_id=job_id,
                            backend=backend.id, tier=backend.tier,
                            files=len(input_filenames),
                        )

                if profile.id == editor_inpaint.CANDIDATE_PROFILE:
                    if len(input_filenames) != 2:
                        raise WorkflowError(
                            "Inpaint requires prepared source and mask inputs"
                        )
                    workflow, _values = editor_inpaint.build_workflow(
                        profile,
                        job_id=job_id,
                        prompt=job["prompt"],
                        negative=job.get("negative", ""),
                        params=job.get("params", {}),
                        source_filename=input_filenames[0],
                        mask_filename=input_filenames[1],
                    )
                else:
                    workflow, _values = build_workflow(
                        profile, job_id, job["prompt"], job.get("negative", ""),
                        job.get("params", {}), input_filenames or None,
                    )
                if job_id in self._cancelled:
                    # Cancel landed after upload/build but before submit.
                    return
                if rating_policy.job_execution_provenance(
                    job,
                    self.registry,
                    self.backends,
                    self.loras,
                ) is None:
                    raise rating_policy.RatingPolicyError(
                        "Job became unavailable under the active content policy"
                    )
                self._set_runtime(job_id, phase="submitting")
                client_id = uuid.uuid4().hex
                submit_started = time.monotonic()
                prompt_id = await client.submit(workflow, client_id)
                submitted_iso = db.now_iso()
                db.update_job(job_id, comfy_prompt_id=prompt_id, submitted_at=submitted_iso)
                metrics["submit_ms"] = int((time.monotonic() - submit_started) * 1000)
                event(
                    "job_submitted", job_id=job_id, prompt_id=prompt_id,
                    backend=backend.id, tier=backend.tier,
                    remote=not backend.is_local,
                )

                if job_id in self._cancelled:
                    # Cancel landed while the prompt was being submitted. The
                    # cancel handler may not have known the prompt id yet.
                    await self._ensure_cancel_operation(
                        job_id, client, prompt_id
                    )
                    return
                if rating_policy.job_execution_provenance(
                    job,
                    self.registry,
                    self.backends,
                    self.loras,
                ) is None:
                    await self._ensure_cancel_operation(
                        job_id, client, prompt_id
                    )
                    raise rating_policy.RatingPolicyError(
                        "Job became unavailable under the active content policy"
                    )

                self._set_runtime(job_id, phase="queued", prompt_id=prompt_id)
                try:
                    entry, timings = await self._monitor(
                        job_id, client_id, prompt_id, backend
                    )
                except rating_policy.RatingPolicyError:
                    await self._ensure_cancel_operation(
                        job_id, client, prompt_id
                    )
                    raise
                if job_id in self._cancelled:
                    return
                if not self._execution_allowed(job_id):
                    await self._ensure_cancel_operation(
                        job_id, client, prompt_id
                    )
                    raise rating_policy.RatingPolicyError(
                        "Job became unavailable under the active content policy"
                    )
                metrics.update(stage_metrics(timings))
                self._set_runtime(job_id, phase="saving_outputs", prompt_id=prompt_id)
                outputs = await self._save_outputs(job_id, entry, backend)
                if not self._execution_allowed(job_id):
                    cleanup_error = self._cleanup_outputs(
                        list(self._owned_outputs.get(job_id, ()))
                    )
                    if cleanup_error:
                        raise cleanup_error
                    raise rating_policy.RatingPolicyError(
                        "Job became unavailable under the active content policy"
                    )
                outputs, grade_meta = await self._grade_outputs(job_id, outputs)
                if grade_meta is not None:
                    metrics["palette_grade"] = grade_meta
            if self._job_cancelled(job_id):
                return
            if not outputs:
                raise ComfyError("ComfyUI finished but produced no output files")

            finished_iso = db.now_iso()
            metrics.update({
                "total_ms": int((time.monotonic() - started) * 1000),
                "run_ms": _ms_between(started_iso, finished_iso),
                "outputs": len(outputs),
            })
            metrics = self._merge_metrics(job_id, metrics, runtime.metrics)
            db.update_job(
                job_id, status="succeeded", outputs=outputs, completed_at=finished_iso,
                metrics=metrics, queue_position=0,
            )
            self._set_runtime(job_id, phase="complete", completed=True)
            grade_ms = int((grade_meta or {}).get("ms", 0) or 0)
            paid.settle(
                job_id,
                elapsed_ms=int(metrics.get("total_ms") or 0) - grade_ms,
                hourly_usd=getattr(backend, "hourly_usd", 0.0),
            )
            event("job_succeeded", job_id=job_id, **metrics)
            final_job = db.get_job(job_id)
            if final_job:
                final_job["duration_label"] = f"{(metrics['total_ms'] / 1000):.1f}s"
                await notifiers.deliver(final_job, db.all_settings())
                await webhooks.deliver(final_job, "succeeded")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            terminal = db.get_job(job_id)
            if terminal is not None and terminal.get("status") in {
                "cancelled",
                "succeeded",
            }:
                if terminal.get("status") == "succeeded":
                    log.warning(
                        "job_post_success_failed job=%s error=%s",
                        job_id,
                        exc,
                    )
                return
            finished_iso = db.now_iso()
            tb = traceback.format_exc()
            error_type = exc.__class__.__name__
            error_message = str(exc)[:2000] or error_type
            if isinstance(exc, httpx.ConnectError):
                where = backend.url if backend else config.COMFY_URL
                hint = "kiyora up" if (backend is None or backend.is_local) else "check the backend URL/token"
                error_message = (
                    f"ComfyUI is not reachable at {where}. Start it with '{hint}' and retry."
                    if backend is None or backend.is_local
                    else f"Backend '{backend.id}' is not reachable at {where}. {hint}."
                )
                error_type = "ComfyUnavailable"
            oom_type, oom_message = self._oom_failure(exc, backend)
            if oom_type:
                error_type = oom_type
                error_message = oom_message
            if isinstance(exc, ComfyStall):
                error_type = "ComfyStall"
                error_message = str(exc)[:2000] or error_type
                metrics["stall"] = dict(exc.stall)
                metrics["stall_recovery"] = dict(exc.recovery)
            metrics.update({
                "total_ms": int((time.monotonic() - started) * 1000),
                "run_ms": _ms_between(started_iso, finished_iso),
            })
            metrics = self._merge_metrics(job_id, metrics, runtime.metrics)
            save_error_artifact(job_id, f"job: {job_id}\nprofile: {job['profile']}\n"
                                        f"time: {finished_iso}\n\n{error_message}\n\n{tb}")
            db.update_job(
                job_id, status="failed", error=error_message, error_type=error_type,
                completed_at=finished_iso, metrics=metrics, queue_position=0,
            )
            paid.settle(
                job_id,
                elapsed_ms=metrics.get("total_ms"),
                hourly_usd=getattr(backend, "hourly_usd", 0.0) if backend else 0.0,
            )
            event(
                "job_failed", job_id=job_id, error_type=error_type,
                error=error_message, backend=backend.id if backend else job.get("backend"),
                mode=job.get("mode"),
            )
            self._set_runtime(job_id, phase="failed", completed=True)
            log.exception("job_failed job=%s", job_id)
            final_job = db.get_job(job_id)
            if final_job:
                final_job["duration_label"] = f"{(metrics.get('total_ms', 0) / 1000):.1f}s"
                final_job["error"] = error_message
                if not isinstance(exc, rating_policy.RatingPolicyError):
                    await notifiers.deliver(final_job, db.all_settings())
                    await webhooks.deliver(final_job, "failed")
        finally:
            current = db.get_job(job_id)
            if current is not None and current.get("status") in {
                "cancelled",
                "failed",
            }:
                cleanup_error = self._cleanup_outputs(
                    list(self._owned_outputs.get(job_id, ()))
                )
                self._clear_preview_reference(job_id)
            else:
                cleanup_error = None
            cancellation = await self._wait_cancel_operation(job_id)
            cancellation_unresolved = (
                current is not None
                and current.get("status") == "cancelled"
                and cancellation is not None
                and not cancellation.get("confirmed")
            )
            if current is not None and (
                current.get("status") in {"cancelled", "failed"}
                and cancellation is not None
                and not cancellation.get("confirmed")
            ):
                self._runtime_recoveries[job_id] = RuntimeRecovery(
                    job_id=job_id,
                    client=(
                        backend.client()
                        if backend is not None and cancellation
                        else None
                    ),
                    prompt_id=str(current.get("comfy_prompt_id") or ""),
                    runtime=runtime,
                    last_result=cancellation,
                    backend=backend,
                )
                cancellation_unresolved = True
            recovery_error = None
            if cancellation_unresolved:
                self._start_runtime_recovery(job_id)
            else:
                recovery_error = await self._recover_runtime(job_id, runtime)
                if runtime.local_gpu_lease:
                    await self._release_local_job(job_id)
            if not cancellation_unresolved:
                await self._restore_llm_if_idle()
            current = db.get_job(job_id)
            if current is not None and (
                runtime.metrics
                or recovery_error
                or cleanup_error
                or cancellation is not None
            ):
                current_metrics = dict(current.get("metrics") or {})
                current_metrics.update(runtime.metrics)
                if cancellation is not None:
                    current_metrics.update(
                        self._cancellation_metrics(cancellation)
                    )
                if recovery_error:
                    current_metrics["runtime_recovery_error"] = recovery_error
                if cleanup_error:
                    current_metrics["output_cleanup_error"] = str(cleanup_error)
                    log.error(
                        "output_cleanup_failed job=%s error=%s",
                        job_id,
                        cleanup_error,
                    )
                    event(
                        "output_cleanup_failed",
                        job_id=job_id,
                        error=str(cleanup_error),
                    )
                db.update_job(job_id, metrics=current_metrics)
            self._owned_outputs.pop(job_id, None)
            self._cancelled.discard(job_id)
            self._cancel_operations.pop(job_id, None)
            if prepared_editor_dir is not None:
                try:
                    editor_inpaint.remove_prepared(prepared_editor_dir)
                except Exception as exc:
                    message = (
                        "Prepared input cleanup failed: "
                        f"{exc}"
                    )
                    log.error(
                        "prepared_input_cleanup_failed job=%s error=%s",
                        job_id,
                        exc,
                    )
                    event(
                        "prepared_input_cleanup_failed",
                        job_id=job_id,
                        error=message,
                    )
                    current = db.get_job(job_id)
                    if current is not None:
                        cleanup_metrics = dict(current.get("metrics") or {})
                        cleanup_metrics["prepared_input_cleanup_error"] = message
                        db.update_job(job_id, metrics=cleanup_metrics)

    @staticmethod
    def _merge_metrics(
        job_id: str,
        metrics: dict[str, Any],
        runtime_metrics: dict[str, Any],
    ) -> dict[str, Any]:
        current = db.get_job(job_id) or {}
        merged = dict(current.get("metrics") or {})
        merged.update(metrics)
        merged.update(runtime_metrics)
        return merged

    def _job_cancelled(self, job_id: str) -> bool:
        if job_id in self._cancelled:
            return True
        job = db.get_job(job_id)
        return job is not None and job.get("status") == "cancelled"

    async def _ensure_cancel_operation(
        self,
        job_id: str,
        client: Any,
        prompt_id: str,
    ) -> dict[str, Any]:
        task = self._cancel_operations.get(job_id)
        if task is None:
            task = asyncio.create_task(
                self._cancel_owned_prompt(client, prompt_id),
                name=f"kiyora-cancel-{job_id}",
            )
            self._cancel_operations[job_id] = task
        return await asyncio.shield(task)

    def _start_runtime_recovery(self, job_id: str) -> bool:
        recovery = self._runtime_recoveries.get(job_id)
        if recovery is None or recovery.exhausted:
            return False
        if job_id in self._runtime_recovery_tasks:
            return False
        task = asyncio.create_task(
            self._reconcile_runtime_recovery(job_id),
            name=f"kiyora-runtime-recovery-{job_id}",
        )
        self._runtime_recovery_tasks[job_id] = task
        task.add_done_callback(
            lambda completed, identifier=job_id: (
                self._runtime_recovery_tasks.pop(identifier, None)
                if self._runtime_recovery_tasks.get(identifier) is completed
                else None
            )
        )
        return True

    async def _reconcile_runtime_recovery(self, job_id: str) -> None:
        recovery = self._runtime_recoveries.get(job_id)
        if recovery is None:
            return
        client = recovery.client
        if client is None:
            recovery.exhausted = True
            recovery_error = await self._recover_runtime(
                job_id,
                recovery.runtime,
            )
            if recovery.runtime.local_gpu_lease:
                await self._release_local_job(job_id)
            reason = "Cancellation backend is unavailable."
            if recovery_error:
                reason = f"{reason} Assistant runtime reload failed: {recovery_error}"
            self._record_runtime_recovery(
                job_id,
                {
                    **recovery.last_result,
                    "confirmed": False,
                    "recovering": False,
                    "exhausted": True,
                    "reason": reason,
                },
            )
            await self._restore_llm_if_idle()
            return
        deadline = (
            None
            if recovery.engine == engine_setup.STABLE_DIFFUSION_CPP
            else time.monotonic()
            + max(0.05, float(config.JOB_CANCEL_RECOVERY_TIMEOUT_S))
        )
        while not self._stop.is_set():
            if deadline is not None and time.monotonic() >= deadline:
                await self._escalate_runtime_recovery(job_id, recovery)
                return
            recovery.attempts += 1
            self._record_runtime_recovery(
                job_id,
                {
                    **recovery.last_result,
                    "confirmed": False,
                    "recovering": True,
                    "attempts": recovery.attempts,
                },
            )
            delay = 0.05 if recovery.attempts <= 6 else 0.5
            if deadline is None:
                await asyncio.sleep(delay)
            else:
                remaining = deadline - time.monotonic()
                await asyncio.sleep(min(delay, max(0.0, remaining)))
            if self._stop.is_set():
                return
            if deadline is not None and time.monotonic() >= deadline:
                continue
            if (
                recovery.engine == engine_setup.STABLE_DIFFUSION_CPP
                and await self._sdcpp_owned_server_exited(recovery)
            ):
                result = {
                    "confirmed": True,
                    "pending_removed": False,
                    "running_interrupted": True,
                    "verified": True,
                    "reason": (
                        "The owned stable-diffusion.cpp process exited; "
                        "no work remains."
                    ),
                    "state": "exited",
                }
            elif recovery.engine == engine_setup.STABLE_DIFFUSION_CPP:
                if recovery.prompt_id:
                    result = await self._cancel_sdcpp_job(
                        recovery.prompt_id,
                        client=client,
                        timeout=0.5,
                    )
                elif recovery.unknown_submit:
                    result = {
                        "confirmed": False,
                        "pending_removed": False,
                        "running_interrupted": False,
                        "verified": False,
                        "reason": (
                            "Submission outcome is unknown; the server may still "
                            "be rendering."
                        ),
                        "state": "unknown_submit",
                    }
                else:
                    result = {
                        "confirmed": True,
                        "pending_removed": False,
                        "running_interrupted": False,
                        "verified": True,
                        "reason": "No job was submitted.",
                    }
            else:
                result = await self._cancel_owned_prompt(
                    client,
                    recovery.prompt_id,
                    timeout_s=0.5,
                )
            recovery.last_result = result
            self._record_runtime_recovery(
                job_id,
                {
                    **result,
                    "recovering": not result.get("confirmed"),
                    "attempts": recovery.attempts,
                },
            )
            if result.get("confirmed"):
                recovery_error = await self._recover_runtime(
                    job_id,
                    recovery.runtime,
                )
                if recovery.runtime.local_gpu_lease:
                    await self._release_local_job(job_id)
                if recovery_error:
                    self._record_runtime_recovery(
                        job_id,
                        {
                            **result,
                            "recovering": False,
                            "attempts": recovery.attempts,
                            "reason": recovery_error,
                        },
                    )
                self._runtime_recoveries.pop(job_id, None)
                await self._restore_llm_if_idle()
                return
            if recovery.attempts == 6:
                self._record_runtime_recovery(
                    job_id,
                    {
                        **recovery.last_result,
                        "confirmed": False,
                        "recovering": True,
                        "attempts": recovery.attempts,
                        "reason": (
                            f"{recovery.last_result.get('reason') or 'Stop remains unconfirmed'} "
                            "Continuing bounded background reconciliation."
                        ),
                    },
                )

    async def _escalate_runtime_recovery(
        self,
        job_id: str,
        recovery: RuntimeRecovery,
    ) -> None:
        result = await self._resolve_stuck_prompt(
            job_id,
            recovery.client,
            recovery.prompt_id,
            recovery.backend,
            include_targeted=False,
            timeout_s=float(config.JOB_INTERRUPT_TIMEOUT_S),
        )
        recovery.last_result = result
        if result.get("confirmed"):
            self._record_runtime_recovery(
                job_id,
                {
                    **result,
                    "recovering": False,
                    "attempts": recovery.attempts,
                },
            )
            recovery_error = await self._recover_runtime(
                job_id,
                recovery.runtime,
            )
            if recovery.runtime.local_gpu_lease:
                await self._release_local_job(job_id)
            if recovery_error:
                self._record_runtime_recovery(
                    job_id,
                    {
                        **result,
                        "recovering": False,
                        "attempts": recovery.attempts,
                        "reason": recovery_error,
                    },
                )
            self._runtime_recoveries.pop(job_id, None)
            await self._restore_llm_if_idle()
            return
        final = {
            **result,
            "confirmed": False,
            "recovering": False,
            "attempts": recovery.attempts,
            "exhausted": True,
        }
        recovery_error = await self._recover_runtime(job_id, recovery.runtime)
        if recovery.runtime.local_gpu_lease:
            await self._release_local_job(job_id)
        if recovery_error:
            final["reason"] = (
                f"{final.get('reason') or 'Cancellation recovery exhausted.'} "
                f"Assistant runtime reload failed: {recovery_error}"
            )
        recovery.exhausted = True
        self._record_runtime_recovery(job_id, final)
        event(
            "job_runtime_recovery_exhausted",
            job_id=job_id,
            prompt_id=recovery.prompt_id,
            action=result.get("action"),
            reason=final.get("reason"),
        )
        await self._restore_llm_if_idle()

    def _record_runtime_recovery(
        self,
        job_id: str,
        result: dict[str, Any],
    ) -> None:
        current = db.get_job(job_id)
        if current is None:
            return
        metrics = dict(current.get("metrics") or {})
        metrics.update(self._cancellation_metrics(result))
        db.update_job(job_id, metrics=metrics)
        recovery = self._runtime_recoveries.get(job_id)
        log_event = True
        if recovery is not None:
            attempts = int(result.get("attempts") or recovery.attempts or 0)
            reason = result.get("reason")
            if (
                attempts > 0
                and attempts not in {1, 6}
                and attempts % 10 != 0
                and reason == recovery.last_logged_reason
                and not result.get("confirmed")
            ):
                log_event = False
            if log_event:
                recovery.last_logged_attempt = attempts
                recovery.last_logged_reason = reason
        if log_event:
            event(
                "job_runtime_recovery",
                job_id=job_id,
                **metrics["prompt_cancellation"],
            )

    async def _wait_cancel_operation(
        self,
        job_id: str,
    ) -> dict[str, Any] | None:
        task = self._cancel_operations.get(job_id)
        if task is None:
            return None
        try:
            return await asyncio.shield(task)
        except Exception as exc:
            return {
                "confirmed": False,
                "reason": str(exc)[:500],
                "pending_removed": False,
                "running_interrupted": False,
                "verified": False,
            }

    @staticmethod
    def _cancellation_metrics(result: dict[str, Any]) -> dict[str, Any]:
        return {
            "prompt_cancellation": {
                "confirmed": bool(result.get("confirmed")),
                "pending_removed": bool(result.get("pending_removed")),
                "running_interrupted": bool(result.get("running_interrupted")),
                "verified": bool(result.get("verified")),
                "reason": result.get("reason"),
                "recovering": bool(result.get("recovering")),
                "attempts": int(result.get("attempts") or 0),
                "global_interrupted": bool(result.get("global_interrupted")),
                "comfy_restarted": bool(result.get("comfy_restarted")),
                "action": result.get("action"),
            }
        }

    async def _cancel_owned_prompt(
        self,
        client: Any,
        prompt_id: str,
        *,
        timeout_s: float = 3.0,
    ) -> dict:
        prompt_id = str(prompt_id or "").strip()
        if not prompt_id:
            return {
                "confirmed": True,
                "pending_removed": False,
                "running_interrupted": False,
                "verified": True,
                "reason": "No prompt was submitted.",
            }
        try:
            async with asyncio.timeout(timeout_s):
                queue = await client.queue(checked=True)
        except Exception as exc:
            log.warning(
                "prompt_cancel_queue_failed prompt=%s error=%s",
                prompt_id,
                exc,
            )
            return {
                "confirmed": False,
                "pending_removed": False,
                "running_interrupted": False,
                "verified": False,
                "reason": f"Queue lookup failed: {exc}",
            }
        pending = self._queue_prompt_ids(queue.get("queue_pending"))
        running = self._queue_prompt_ids(queue.get("queue_running"))
        result = {
            "pending_removed": False,
            "running_interrupted": False,
            "verified": True,
            "confirmed": False,
        }
        if prompt_id in pending:
            try:
                async with asyncio.timeout(timeout_s):
                    await client.remove_from_queue(
                        [prompt_id],
                        checked=True,
                    )
            except Exception as exc:
                result["reason"] = f"Prompt removal failed: {exc}"
                return result
            state = await self._queue_after_timeout(client, timeout_s)
            if state is None:
                result["reason"] = "Prompt removal could not be verified."
                return result
            result["pending_removed"] = True
            pending_after = self._queue_prompt_ids(state.get("queue_pending"))
            running_after = self._queue_prompt_ids(state.get("queue_running"))
            if prompt_id not in (pending_after | running_after):
                result["confirmed"] = True
                return result
            if prompt_id in pending_after:
                result["reason"] = "Owned prompt was still pending after removal."
                return result
            running = running_after
        if prompt_id not in running:
            result["confirmed"] = True
            result["reason"] = "Owned prompt was no longer queued."
            return result
        try:
            async with asyncio.timeout(timeout_s):
                await client.interrupt_prompt(prompt_id)
        except ComfyTargetedInterruptUnsupported:
            result["reason"] = (
                "Owned prompt was still running; this ComfyUI predates "
                "prompt-scoped interrupt (0.3.57), so shared execution was not "
                "interrupted."
            )
            return result
        except Exception as exc:
            result["reason"] = f"Prompt interrupt failed: {exc}"
            return result
        deadline = time.monotonic() + max(0.05, timeout_s)
        while time.monotonic() < deadline:
            await asyncio.sleep(0.05)
            state = await self._queue_after_timeout(
                client,
                max(0.05, deadline - time.monotonic()),
            )
            if state is None:
                result["reason"] = "Running prompt state could not be verified."
                return result
            if prompt_id not in (
                self._queue_prompt_ids(state.get("queue_pending"))
                | self._queue_prompt_ids(state.get("queue_running"))
            ):
                result["running_interrupted"] = True
                result["confirmed"] = True
                return result
        result["reason"] = (
            "Owned running prompt interrupt was sent, but it was still in "
            "the queue."
        )
        return result

    def _owns_local_comfy_renderer(self, backend: Any) -> bool:
        if not bool(getattr(backend, "is_local", False)):
            return False
        owns = (
            getattr(self.stack_manager, "owns_service", None)
            if self.stack_manager is not None
            else None
        )
        if not callable(owns):
            return False
        try:
            try:
                return bool(owns("comfy", url=getattr(backend, "url", None)))
            except TypeError:
                return bool(owns("comfy"))
        except Exception:
            return False

    async def _resolve_stuck_prompt(
        self,
        job_id: str,
        client: Any,
        prompt_id: str,
        backend: Any = None,
        *,
        include_targeted: bool = True,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        prompt_id = str(prompt_id or "").strip()
        timeout = max(
            0.05,
            float(timeout_s if timeout_s is not None else config.JOB_INTERRUPT_TIMEOUT_S),
        )
        result: dict[str, Any] = {
            "confirmed": False,
            "pending_removed": False,
            "running_interrupted": False,
            "verified": False,
            "global_interrupted": False,
            "comfy_restarted": False,
            "action": "none",
            "reason": None,
        }
        if not prompt_id:
            result.update(
                confirmed=True,
                verified=True,
                action="none",
                reason="No prompt was submitted.",
            )
            return result

        def apply_targeted(targeted: dict[str, Any], *, action: str) -> bool:
            for key in ("pending_removed", "running_interrupted", "verified"):
                if key in targeted:
                    result[key] = bool(targeted[key])
            if targeted.get("reason"):
                result["reason"] = targeted["reason"]
            if targeted.get("confirmed"):
                result["confirmed"] = True
                if targeted.get("pending_removed"):
                    result["action"] = "pending_removed"
                elif targeted.get("running_interrupted"):
                    result["action"] = action
                else:
                    result["action"] = "already_stopped"
            return bool(targeted.get("confirmed"))

        if include_targeted:
            targeted = await self._cancel_owned_prompt(
                client,
                prompt_id,
                timeout_s=timeout,
            )
            if apply_targeted(targeted, action="targeted_interrupt"):
                return result

        sets = await self._queue_sets(client, timeout)
        if sets is None:
            result["action"] = "queue_unavailable"
            result["reason"] = (
                result.get("reason")
                or "Owned prompt queue state could not be verified during recovery."
            )
            return result
        pending, running = sets
        if prompt_id not in pending and prompt_id not in running:
            result.update(
                confirmed=True,
                verified=True,
                action="already_stopped",
            )
            result["reason"] = "Owned prompt was no longer queued."
            return result
        if not include_targeted and prompt_id in pending:
            targeted = await self._cancel_owned_prompt(
                client,
                prompt_id,
                timeout_s=timeout,
            )
            if apply_targeted(targeted, action="pending_removed"):
                return result
            sets = await self._queue_sets(client, timeout)
            if sets is None:
                result["action"] = "queue_unavailable"
                result["reason"] = (
                    result.get("reason") or "Owned prompt queue state could not be verified."
                )
                return result
            pending, running = sets
            if prompt_id not in pending and prompt_id not in running:
                result.update(confirmed=True, verified=True, action="already_stopped")
                result["reason"] = "Owned prompt was no longer queued."
                return result

        if prompt_id in running:
            other_running = running - {prompt_id}
            if other_running:
                result["action"] = "blocked_by_other_prompt"
                result["reason"] = (
                    "Owned prompt remained stuck while "
                    f"{len(other_running)} other prompt(s) were running; "
                    "Kiyora did not interrupt global execution or restart ComfyUI."
                )
                return result
            owned = self._owns_local_comfy_renderer(backend)
            if not owned:
                where = getattr(backend, "url", None) or "unknown backend"
                detail = result.get("reason")
                prefix = f"{detail} " if detail else ""
                result["action"] = "external_unresolved"
                result["reason"] = (
                    f"{prefix}Owned prompt remained stuck on an external or "
                    f"remote ComfyUI ({where}); Kiyora did not restart it or "
                    "send a global interrupt. Restart ComfyUI or clear prompt "
                    f"{prompt_id} manually, then retry."
                )
                return result
            # An unscoped global interrupt is never safe: another client can
            # submit or take the running slot between the queue probe and
            # /interrupt. Fall through to prompt-scoped/restart recovery only.
            if not bool(config.JOB_AUTO_RESTART_ENABLED):
                result["action"] = "auto_recovery_disabled"
                result["reason"] = (
                    "Owned prompt remained stuck and automatic ComfyUI restart is disabled."
                )
                return result
            now = time.monotonic()
            window_s = max(0.0, float(config.JOB_AUTO_RESTART_WINDOW_S))
            self._comfy_restart_times = [
                started
                for started in self._comfy_restart_times
                if window_s <= 0 or now - started < window_s
            ]
            limit = max(0, int(config.JOB_AUTO_RESTART_LIMIT))
            if limit and len(self._comfy_restart_times) >= limit:
                event(
                    "job_auto_recovery_paused",
                    job_id=job_id,
                    prompt_id=prompt_id,
                    restarts=len(self._comfy_restart_times),
                    window_s=window_s,
                )
                current_job = db.get_job(job_id) or {}
                if current_job.get("status") == "running":
                    self._set_runtime(
                        job_id,
                        phase="stalled",
                        auto_recovery_paused=True,
                        stalled_prompt_id=prompt_id,
                    )
                result["action"] = "auto_recovery_paused"
                result["reason"] = (
                    f"Automatic ComfyUI restart paused after "
                    f"{len(self._comfy_restart_times)} restart(s) within "
                    f"{window_s:g}s. Restart ComfyUI manually or retry after "
                    "the window."
                )
                return result

            # Recheck pending and running work immediately before restart.
            sets = await self._queue_sets(client, timeout)
            if sets is None:
                result["action"] = "restart_skipped_queue_unavailable"
                result["reason"] = (
                    "Owned prompt remained stuck and the queue could not be "
                    "read before restarting ComfyUI, so Kiyora did not restart "
                    f"it. Clear prompt {prompt_id} manually, then retry."
                )
                event(
                    "job_stall_recovery_skipped",
                    job_id=job_id,
                    prompt_id=prompt_id,
                    action="restart_comfyui",
                    reason=result["reason"],
                )
                return result
            pending_now, running_now = sets
            if prompt_id not in pending_now and prompt_id not in running_now:
                result.update(
                    confirmed=True,
                    running_interrupted=False,
                    verified=True,
                    action="already_stopped",
                )
                result["reason"] = "Owned prompt left the queue before restart."
                return result
            other_running_now = running_now - {prompt_id}
            if other_running_now:
                result["action"] = "blocked_by_other_prompt"
                result["reason"] = (
                    "Owned prompt remained stuck while "
                    f"{len(other_running_now)} other prompt(s) were running; "
                    "Kiyora did not restart ComfyUI."
                )
                event(
                    "job_stall_recovery_skipped",
                    job_id=job_id,
                    prompt_id=prompt_id,
                    action="restart_comfyui",
                    reason=result["reason"],
                )
                return result
            other_pending_now = pending_now - {prompt_id}
            if other_pending_now:
                result["action"] = "blocked_by_pending_prompt"
                result["reason"] = (
                    "Owned prompt remained stuck while "
                    f"{len(other_pending_now)} other prompt(s) were pending; "
                    "Kiyora did not restart ComfyUI and preserved the queued "
                    "work."
                )
                event(
                    "job_stall_recovery_skipped",
                    job_id=job_id,
                    prompt_id=prompt_id,
                    action="restart_comfyui",
                    reason=result["reason"],
                )
                return result

            self._comfy_restart_times.append(now)
            event(
                "job_stall_recovery",
                job_id=job_id,
                prompt_id=prompt_id,
                action="restarting_comfyui",
            )
            current_job = db.get_job(job_id) or {}
            if current_job.get("status") == "running":
                self._set_runtime(
                    job_id,
                    phase="restarting_comfyui",
                    stalled_prompt_id=prompt_id,
                    stall_recovery="restarting_comfyui",
                )
            try:
                restart = getattr(self.stack_manager, "restart", None)
                if callable(restart):
                    await restart("comfy")
                else:
                    await self.stack_manager.stop("comfy")
                    await self.stack_manager.start("comfy")
                wait_ready = getattr(self.stack_manager, "wait_ready", None)
                if callable(wait_ready):
                    try:
                        await wait_ready(
                            "comfy",
                            timeout_s=float(config.JOB_COMFY_RESTART_TIMEOUT_S),
                        )
                    except TypeError:
                        await wait_ready("comfy")
            except Exception as exc:
                event(
                    "job_stall_recovery_failed",
                    job_id=job_id,
                    prompt_id=prompt_id,
                    action="restart_comfyui",
                    error=str(exc)[:500],
                )
                result["action"] = "restart_failed"
                result["reason"] = f"Restarting Kiyora-managed ComfyUI failed: {exc}"
                return result
            result["comfy_restarted"] = True
            result["action"] = "restart_comfyui"
            sets = await self._queue_sets(client, timeout)
            if sets is None:
                result["confirmed"] = False
                result["verified"] = False
                result["running_interrupted"] = False
                result["reason"] = (
                    "Kiyora restarted its managed local ComfyUI, but the "
                    "prompt queue could not be read to confirm prompt "
                    f"{prompt_id} was cleared. Check ComfyUI and retry."
                )
                return result
            pending_after, running_after = sets
            if prompt_id in (pending_after | running_after):
                result["confirmed"] = False
                result["verified"] = True
                result["running_interrupted"] = False
                result["reason"] = (
                    "Kiyora restarted its managed local ComfyUI, but prompt "
                    f"{prompt_id} is still present in the queue. Clear it "
                    "manually before retrying."
                )
                return result
            result["confirmed"] = True
            result["verified"] = True
            result["running_interrupted"] = True
            result["reason"] = (
                "Kiyora restarted its managed local ComfyUI and confirmed "
                "the stuck prompt was cleared."
            )
            return result

        result["action"] = "pending_stuck"
        result["reason"] = (
            result.get("reason") or "Owned prompt remained pending after removal attempts."
        )
        return result

    @staticmethod
    async def _queue_sets(
        client: Any,
        timeout_s: float,
    ) -> tuple[set[str], set[str]] | None:
        state = await JobManager._queue_after_timeout(client, timeout_s)
        if state is None:
            return None
        return (
            JobManager._queue_prompt_ids(state.get("queue_pending")),
            JobManager._queue_prompt_ids(state.get("queue_running")),
        )

    @staticmethod
    async def _queue_after_timeout(
        client: Any,
        timeout_s: float,
    ) -> dict[str, Any] | None:
        try:
            async with asyncio.timeout(max(0.01, timeout_s)):
                state = await client.queue(checked=True)
                return state if isinstance(state, dict) else None
        except Exception:
            return None

    @staticmethod
    def _queue_prompt_ids(rows: Any) -> set[str]:
        result: set[str] = set()
        if not isinstance(rows, list):
            return result
        for row in rows:
            if isinstance(row, (list, tuple)) and len(row) >= 2:
                value = row[1]
            elif isinstance(row, dict):
                value = row.get("prompt_id") or row.get("id")
            else:
                continue
            if isinstance(value, str) and value:
                result.add(value)
        return result

    def _execution_allowed(self, job_id: str) -> bool:
        job = db.get_job(job_id)
        return job is not None and rating_policy.job_execution_provenance(
            job,
            self.registry,
            self.backends,
            self.loras,
        ) is not None

    def _set_runtime(
        self,
        job_id: str,
        *,
        phase: str,
        **fields: Any,
    ) -> None:
        job = db.get_job(job_id)
        if job is None:
            return
        metrics = dict(job.get("metrics") or {})
        runtime = dict(metrics.get("runtime") or {})
        runtime.update({"phase": phase, **fields})
        metrics["runtime"] = runtime
        db.update_job(job_id, metrics=metrics)
        event("job_runtime", job_id=job_id, **runtime)

    def _clear_preview_reference(self, job_id: str) -> None:
        job = db.get_job(job_id)
        if job is None:
            return
        metrics = dict(job.get("metrics") or {})
        runtime = dict(metrics.get("runtime") or {})
        runtime.pop("preview_path", None)
        runtime.pop("preview_kind", None)
        metrics["runtime"] = runtime
        db.update_job(job_id, metrics=metrics)

    @staticmethod
    def _oom_failure(
        exc: Exception,
        backend: Backend | None,
    ) -> tuple[str | None, str]:
        detail = str(getattr(exc, "detail", "") or "")
        text = f"{exc}\n{detail}".lower()
        markers = (
            "out of memory",
            "cuda oom",
            "cuda out of memory",
            "allocation on device",
            "not enough vram",
        )
        if not any(marker in text for marker in markers):
            return None, ""
        message = (
            "ComfyUI ran out of GPU memory. Try a smaller profile or lower "
            "resolution/steps, free cached models, then retry."
        )
        if backend is not None and backend.is_local:
            message += (
                " On supported local runtimes, CPU mode can be started with "
                "--cpu, but it is much slower."
            )
        else:
            message += (
                " For a rented backend, move to a GPU with more VRAM or enable "
                "the backend's supported offload mode."
            )
        return "ComfyOutOfMemory", message

    async def _stop_sdcpp_before_comfy(
        self,
        job_id: str,
        runtime: JobRuntimeState,
    ) -> None:
        if self.stack_manager is None:
            return
        self._set_runtime(job_id, phase="stopping_sdcpp")
        try:
            outcome = await self.stack_manager.stop("stable_diffusion_cpp")
            runtime.metrics["sdcpp_stop"] = {
                "managed_stopped": bool(outcome.get("managed_stopped")),
                "state": outcome.get("state"),
            }
            event(
                "sdcpp_stopped_before_comfy",
                job_id=job_id,
                managed_stopped=bool(outcome.get("managed_stopped")),
                state=outcome.get("state"),
            )
        except Exception as exc:
            runtime.metrics["sdcpp_stop"] = {
                "managed_stopped": False,
                "error": str(exc)[:300],
            }
            log.warning(
                "sdcpp_stop_before_comfy_failed job=%s error=%s",
                job_id,
                exc,
            )

    async def _prepare_runtime(
        self,
        job_id: str,
        backend: Backend,
        client: Any,
        profile: Profile,
        runtime: JobRuntimeState,
    ) -> None:
        if not backend.is_local or profile.utility:
            return
        acquired = await self._acquire_local_job(job_id)
        if not acquired:
            return
        runtime.local_gpu_lease = True
        await self._stop_sdcpp_before_comfy(job_id, runtime)
        await self._preflight_memory_guard(job_id, profile, runtime)
        if self._job_cancelled(job_id):
            return
        self._set_runtime(job_id, phase="unloading_assistant")
        provider = self.assistant_provider
        capabilities = getattr(provider, "capabilities", None)
        if provider is not None and getattr(capabilities, "local_lifecycle", False):
            if not callable(getattr(provider, "unload", None)) or not callable(
                getattr(provider, "reload", None)
            ):
                raise ComfyError(
                    "Local assistant provider is missing unload/reload hooks"
                )
            runtime.assistant_provider = provider
            runtime.assistant_unload_attempted = True
            runtime.assistant_runtime_suspended = True
            unload_result = await provider.unload()
            runtime.assistant_runtime_suspended = unload_result is not False
            event(
                "assistant_runtime_unloaded",
                job_id=job_id,
                provider=getattr(provider, "provider_id", "unknown"),
            )
            if self._job_cancelled(job_id):
                return
        free_models = getattr(client, "free_models", None)
        if callable(free_models):
            self._set_runtime(job_id, phase="freeing_comfy")
            outcome = await free_models(
                cancelled=lambda: self._job_cancelled(job_id)
            )
            if not isinstance(outcome, ComfyFreeResult):
                raise ComfyError(
                    "ComfyUI model unload returned an unknown outcome"
                )
            outcome_data = asdict(outcome)
            runtime.metrics["comfy_unload"] = outcome_data
            event(
                "comfy_models_free",
                job_id=job_id,
                outcome=outcome_data["outcome"],
                warning=outcome_data.get("warning"),
            )
            if outcome_data.get("warning"):
                log.warning(
                    "comfy_models_free_unverified job=%s outcome=%s warning=%s",
                    job_id,
                    outcome_data["outcome"],
                    outcome_data["warning"],
                )
        self._last_local_engine = engine_setup.COMFYUI

    async def _preflight_memory_guard(
        self,
        job_id: str,
        profile: Profile,
        runtime: JobRuntimeState,
    ) -> None:
        stack_manager = self.stack_manager
        if stack_manager is None:
            return
        threshold = max(0, int(config.JOB_RAM_MIN_AVAILABLE_MB))
        max_swap = max(0, int(config.JOB_MAX_SWAP_USED_MB))
        if threshold <= 0 and max_swap <= 0:
            return
        profile_id = str(getattr(profile, "id", None) or "unknown")

        def pressure(snapshot: dict[str, Any]) -> tuple[bool, Any, Any]:
            ram = snapshot.get("ram") or {}
            available = ram.get("available_mb")
            swap_used = ram.get("swap_used_mb")
            low_ram = (
                threshold > 0 and isinstance(available, (int, float)) and available < threshold
            )
            high_swap = (
                max_swap > 0 and isinstance(swap_used, (int, float)) and swap_used >= max_swap
            )
            return bool(low_ram or high_swap), available, swap_used

        before = sysmon.snapshot(ttl=0)
        constrained, available_before, swap_before = pressure(before)
        if not constrained:
            return
        llm_stopped = False
        llm_state = "unknown"
        warning: str | None = None
        try:
            status = await stack_manager.status("llm")
            if isinstance(status, dict):
                llm_state = str(status.get("state") or "unknown")
        except Exception as exc:
            llm_state = "error"
            warning = f"Could not inspect the local LLM before the job: {exc}"
        if llm_state in {"running", "starting"}:
            owns = getattr(stack_manager, "owns_service", None)
            managed = False
            if callable(owns):
                try:
                    managed = bool(owns("llm"))
                except Exception:
                    managed = False
            if not managed:
                warning = (
                    "Available RAM is low, and the local LLM is running "
                    "outside Kiyora so it was not stopped. Stop it "
                    "manually or free memory before large local jobs."
                )
            else:
                try:
                    stopped = await stack_manager.stop("llm")
                    llm_stopped = bool(isinstance(stopped, dict) and stopped.get("managed_stopped"))
                    if llm_stopped:
                        self._llm_stopped_by_memory_guard = True
                        event(
                            "job_preflight_stopped_llm",
                            job_id=job_id,
                            profile=profile_id,
                            available_mb=available_before,
                            swap_used_mb=swap_before,
                        )
                    else:
                        warning = (
                            "Low memory, but Kiyora could not verify that it stopped the local LLM."
                        )
                except Exception as exc:
                    warning = f"Low memory, but stopping the local LLM failed: {exc}"

        after = sysmon.snapshot(ttl=0) if llm_stopped else before
        still_constrained, available_after, swap_after = pressure(after)
        if still_constrained:
            low_message = (
                f"Available RAM is {available_after} MiB (threshold "
                f"{threshold} MiB; swap used {swap_after} MiB)."
            )
            warning = f"{warning} {low_message}" if warning else low_message
            event(
                "job_preflight_low_memory",
                job_id=job_id,
                profile=profile_id,
                available_mb=available_after,
                swap_used_mb=swap_after,
                threshold_mb=threshold,
                max_swap_used_mb=max_swap,
                llm_stopped=llm_stopped,
                warning=warning,
            )
            log.warning(
                "job_preflight_low_memory job=%s profile=%s warning=%s",
                job_id,
                profile_id,
                warning,
            )
            runtime.metrics["memory_warning"] = warning
        record: dict[str, Any] = {
            "available_before_mb": available_before,
            "swap_used_before_mb": swap_before,
            "available_after_mb": available_after,
            "swap_used_after_mb": swap_after,
            "threshold_mb": threshold,
            "max_swap_used_mb": max_swap,
            "llm_state": llm_state,
            "llm_stopped": llm_stopped,
        }
        if warning:
            record["warning"] = warning
        runtime.metrics["preflight_memory"] = record

    async def _restore_llm_if_idle(self) -> None:
        if (
            not self._llm_stopped_by_memory_guard
            or self.stack_manager is None
            or self._stop.is_set()
        ):
            return
        counts = db.active_counts_by_mode().get("local") or {}
        if int(counts.get("queued") or 0) + int(counts.get("running") or 0) > 0:
            return
        self._llm_stopped_by_memory_guard = False
        try:
            result = await self.stack_manager.start("llm")
        except Exception as exc:
            log.warning("job_preflight_llm_restore_failed error=%s", exc)
            event(
                "job_preflight_llm_restore_failed",
                error=str(exc)[:500],
            )
            return
        event(
            "job_preflight_llm_restored",
            state=result.get("state") if isinstance(result, dict) else None,
        )

    async def _acquire_local_job(self, job_id: str) -> bool:
        async with self._runtime_condition:
            if self._local_job_owner == job_id:
                return True
            await self._runtime_condition.wait_for(
                lambda: (
                    self._local_job_owner is None
                    and not self._local_assistant_owners
                )
                or self._job_cancelled(job_id)
            )
            if self._job_cancelled(job_id):
                return False
            self._local_job_owner = job_id
            event("local_gpu_job_acquired", job_id=job_id)
            return True

    async def _release_local_job(self, job_id: str) -> None:
        async with self._runtime_condition:
            if self._local_job_owner == job_id:
                self._local_job_owner = None
                event("local_gpu_job_released", job_id=job_id)
            self._runtime_condition.notify_all()

    async def _notify_runtime_waiters(self) -> None:
        async with self._runtime_condition:
            self._runtime_condition.notify_all()

    async def _recover_runtime(
        self,
        job_id: str,
        runtime: JobRuntimeState,
    ) -> str | None:
        if (
            not runtime.assistant_unload_attempted
            or not runtime.assistant_runtime_suspended
        ):
            return None
        provider = runtime.assistant_provider
        try:
            await provider.reload()
        except Exception as exc:
            message = f"Assistant runtime reload failed: {str(exc)[:500]}"
            log.warning(
                "assistant_runtime_reload_failed job=%s provider=%s error=%s",
                job_id,
                getattr(provider, "provider_id", "unknown"),
                exc,
            )
            event(
                "assistant_runtime_reload_failed",
                job_id=job_id,
                provider=getattr(provider, "provider_id", "unknown"),
                error=str(exc)[:500],
            )
            return message
        event(
            "assistant_runtime_reloaded",
            job_id=job_id,
            provider=getattr(provider, "provider_id", "unknown"),
        )
        return None

    async def _run_remove_bg(self, job: dict) -> list[str]:
        job_id = job["id"]
        if not job.get("input_id"):
            raise WorkflowError("Remove BG needs an uploaded image")
        upload = db.get_upload(job["input_id"])
        if not upload:
            raise WorkflowError("Input upload not found")
        source = Path(upload["path"])
        if not source.is_file():
            raise WorkflowError("Input upload file is missing")
        destination = media.output_dir(
            job_id, job.get("output_subdir")
        ) / f"{media.safe_name(source.stem)}_rgba.png"
        await asyncio.to_thread(postprocess.remove_background, source, destination)
        return [str(destination.relative_to(config.OUTPUT_DIR))]

    def _profile_is_video(self, job_id: str) -> bool:
        job = db.get_job(job_id) or {}
        registry = getattr(self, "registry", None)
        profile = (
            getattr(registry, "profiles", {}).get(job.get("profile"))
            if registry is not None
            else None
        )
        return getattr(profile, "kind", None) == "video"

    @staticmethod
    def _watch_timeout_s(watch: ProgressWatch, *, video: bool) -> float | None:
        phase = watch.phase
        if phase == "queued":
            seconds = config.JOB_QUEUE_TIMEOUT_S
        elif phase == "loading":
            seconds = config.JOB_LOAD_TIMEOUT_S
        elif phase == "sampling":
            seconds = config.JOB_STALL_VIDEO_TIMEOUT_S if video else config.JOB_STALL_TIMEOUT_S
        elif phase == "decoding":
            seconds = config.JOB_DECODE_TIMEOUT_S
        elif phase == "fetching_outputs":
            seconds = config.JOB_FETCH_TIMEOUT_S
        else:
            return None
        value = float(seconds)
        return value if value > 0 else None

    @staticmethod
    def _stall_info(
        watch: ProgressWatch,
        now: float,
        timeout_s: float,
        job: dict[str, Any],
        *,
        history_error: str | None = None,
    ) -> dict[str, Any]:
        value = (
            watch.last_progress_value
            if watch.last_progress_value is not None
            else job.get("progress_value")
        )
        maximum = (
            watch.last_progress_max
            if watch.last_progress_max is not None
            else job.get("progress_max")
        )
        info = {
            "phase": watch.phase,
            "stalled_for_s": round(max(0.0, now - watch.last_progress_at), 3),
            "timeout_s": round(timeout_s, 3),
            "last_progress_at": watch.last_progress_iso,
            "progress_value": int(value) if isinstance(value, int) else None,
            "progress_max": int(maximum) if isinstance(maximum, int) else None,
        }
        if history_error:
            info["history_error"] = history_error[:300]
        return info

    @staticmethod
    def _stall_message(
        stall: dict[str, Any],
        recovery: dict[str, Any],
    ) -> str:
        progress = ""
        value = stall.get("progress_value")
        maximum = stall.get("progress_max")
        if isinstance(value, int) and isinstance(maximum, int) and maximum > 0:
            progress = f" at step {value}/{maximum}"
        message = (
            f"ComfyUI stopped making progress during {stall.get('phase')}"
            f"{progress} for {stall.get('stalled_for_s', 0):.1f}s "
            f"(timeout {stall.get('timeout_s', 0):.1f}s)."
        )
        history_error = stall.get("history_error")
        if history_error:
            message += f" History polling failed: {history_error}."
        if recovery.get("confirmed"):
            if recovery.get("comfy_restarted"):
                action = (
                    "Kiyora restarted its managed local ComfyUI and confirmed "
                    "the stuck prompt was cleared."
                )
            elif recovery.get("running_interrupted"):
                action = "Kiyora interrupted the owned prompt and confirmed it left the queue."
            else:
                action = "Kiyora confirmed the owned prompt left the queue."
            return f"{message} {action} Retry the job."
        reason = recovery.get("reason") or (
            "Kiyora could not confirm that the stuck prompt stopped."
        )
        return f"{message} {reason}"

    async def _cancel_sdcpp_job(
        self,
        engine_job_id: str,
        *,
        client: Any = None,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        owned_client = client is None
        if client is None:
            client = StableDiffusionCppAdapter().client()
        try:
            result = await confirm_cancellation(
                client,
                engine_job_id,
                timeout=timeout,
                poll_interval=0.2,
            )
        except Exception as exc:
            log.warning(
                "sdcpp_cancel_failed job=%s error=%s",
                engine_job_id,
                exc,
            )
            result = {
                "confirmed": False,
                "pending_removed": False,
                "running_interrupted": False,
                "verified": False,
                "reason": str(exc)[:500],
            }
        finally:
            if owned_client:
                with contextlib.suppress(Exception):
                    await client.close()
        return {
            **result,
            "recovering": False,
            "attempts": 0,
        }

    async def _sdcpp_evidence(self):
        return await sdcpp_renderer_evidence(settings=db.all_settings())

    async def _prepare_sdcpp_runtime(
        self,
        job_id: str,
        profile: Profile,
        runtime: JobRuntimeState,
    ) -> None:
        if profile.utility == "remove_bg":
            return
        acquired = await self._acquire_local_job(job_id)
        if not acquired:
            return
        runtime.local_gpu_lease = True
        # Switching local engines frees ComfyUI's resident weights best-effort
        # before the new engine runs.
        self._set_runtime(job_id, phase="freeing_comfy")
        try:
            local_backends = [
                item for item in self.backends.backends.values()
                if item.is_local and item.enabled
            ]
            if local_backends:
                outcome = await local_backends[0].client().free_models(
                    deadline_s=1.5,
                    cancelled=lambda: self._job_cancelled(job_id),
                )
                runtime.metrics["comfy_unload"] = asdict(outcome)
        except Exception as exc:
            log.warning(
                "comfy_unload_before_sdcpp_failed job=%s error=%s",
                job_id,
                exc,
            )
        self._set_runtime(job_id, phase="unloading_assistant")
        provider = self.assistant_provider
        capabilities = getattr(provider, "capabilities", None)
        if provider is not None and getattr(capabilities, "local_lifecycle", False):
            if not callable(getattr(provider, "unload", None)) or not callable(
                getattr(provider, "reload", None)
            ):
                raise EngineError(
                    "Local assistant provider is missing unload/reload hooks",
                    code="assistant_unavailable",
                )
            runtime.assistant_provider = provider
            runtime.assistant_unload_attempted = True
            runtime.assistant_runtime_suspended = True
            unload_result = await provider.unload()
            runtime.assistant_runtime_suspended = unload_result is not False
            event(
                "assistant_runtime_unloaded",
                job_id=job_id,
                provider=getattr(provider, "provider_id", "unknown"),
            )
        self._last_local_engine = engine_setup.STABLE_DIFFUSION_CPP

    async def _write_sdcpp_outputs(
        self,
        job_id: str,
        completed_job: dict[str, Any],
    ) -> list[str]:
        job = db.get_job(job_id) or {}
        target_dir = media.output_dir(job_id, job.get("output_subdir"))
        import tempfile

        with tempfile.TemporaryDirectory(prefix="kiyora-sdcpp-") as tempdir:
            files, metadata = await asyncio.to_thread(
                decode_media_result,
                completed_job,
                Path(tempdir),
            )
            saved: list[str] = []
            created: list[Path] = []
            try:
                for index, source_path in enumerate(files):
                    payload = await asyncio.to_thread(source_path.read_bytes)
                    filename = source_path.name
                    if (job.get("params") or {}).get("extract"):
                        payload = await self._extract_output(job, payload)
                        filename = f"{Path(filename).stem}.png"
                    else:
                        filename, payload = await asyncio.to_thread(
                            self._composite_region_edit, job, filename, payload
                        )
                    if self._job_cancelled(job_id):
                        cleanup_error = self._cleanup_outputs(created)
                        if cleanup_error:
                            raise cleanup_error
                        return []
                    destination = target_dir / filename
                    if destination.exists():
                        destination = target_dir / (
                            f"{destination.stem}_{index}{destination.suffix}"
                        )
                    await self._write_owned_file_async(job_id, destination, payload)
                    created.append(destination)
                    saved.append(str(destination.relative_to(config.OUTPUT_DIR)))
            except Exception:
                self._cleanup_outputs(created)
                raise
        if metadata:
            current = db.get_job(job_id) or {}
            metrics = dict(current.get("metrics") or {})
            metrics["engine_media"] = metadata
            db.update_job(job_id, metrics=metrics)
        return saved

    async def _run_sdcpp(self, job: dict) -> None:
        with engine_context(engine_setup.STABLE_DIFFUSION_CPP):
            await self._run_sdcpp_job(job)

    async def _run_sdcpp_job(self, job: dict) -> None:
        job_id = job["id"]
        started = time.monotonic()
        started_iso = db.now_iso()
        metrics: dict[str, Any] = {
            "profile": job["profile"],
            "source": job["source"],
            "backend": job.get("backend", "local"),
            "engine": engine_setup.STABLE_DIFFUSION_CPP,
            "loras": [item.get("id") for item in (job.get("params") or {}).get("loras", [])],
            "queue_wait_ms": _ms_between(job["created_at"], started_iso),
        }
        event(
            "job_started",
            job_id=job_id,
            profile=job["profile"],
            source=job["source"],
            backend=job.get("backend"),
            mode=job.get("mode"),
            engine=engine_setup.STABLE_DIFFUSION_CPP,
        )
        runtime = JobRuntimeState()
        backend: Backend | None = None
        engine_job_id: str | None = None
        terminal_observed = False
        owned_server_recorded = False
        submit_outcome_unknown = False
        submit_owned_server = False
        self._owned_outputs[job_id] = set()
        adapter = StableDiffusionCppAdapter()
        try:
            provenance = rating_policy.job_execution_provenance(
                job,
                self.registry,
                self.backends,
                self.loras,
            )
            if provenance is None:
                raise rating_policy.RatingPolicyError(
                    "Job is unavailable under the active content policy"
                )
            if job.get("policy_rating") is None and job.get("policy_origin") is None:
                db.update_job(
                    job_id,
                    policy_rating=provenance[0],
                    policy_origin=provenance[1],
                )
                job = {**job, "policy_rating": provenance[0], "policy_origin": provenance[1]}
            backend = self.backends.resolve(job.get("backend"))
            if not backend.is_local:
                raise WorkflowError(
                    "stable-diffusion.cpp is local-only; Paid remote backends require ComfyUI."
                )
            evidence = await self._sdcpp_evidence()
            with engine_context(engine_setup.STABLE_DIFFUSION_CPP), model_sources.renderer_context(evidence):
                profile = self.registry.get(
                    job["profile"],
                    check_models=backend.check_models,
                )
            if profile.utility == "remove_bg":
                outputs = await self._run_remove_bg(job)
                for output in outputs:
                    self._owned_outputs[job_id].add(
                        (config.OUTPUT_DIR / output).resolve()
                    )
                if job_id in self._cancelled:
                    return
            elif profile.utility:
                raise WorkflowError(f"Unsupported utility profile: {profile.utility}")
            else:
                await self._prepare_sdcpp_runtime(job_id, profile, runtime)
                if self._job_cancelled(job_id):
                    return
                if rating_policy.job_execution_provenance(
                    job,
                    self.registry,
                    self.backends,
                    self.loras,
                ) is None:
                    raise rating_policy.RatingPolicyError(
                        "Job became unavailable under the active content policy"
                    )
                upload_ids = list(job.get("inputs") or [])
                if not upload_ids and job.get("input_id"):
                    upload_ids = [job["input_id"]]
                input_urls: list[str] = []
                for upload_id in upload_ids:
                    if self._job_cancelled(job_id):
                        return
                    upload = db.get_upload(upload_id)
                    if not upload:
                        raise WorkflowError("Input upload not found")
                    source_path = Path(upload["path"])
                    if not source_path.is_file():
                        raise WorkflowError("Input upload file is missing")
                    input_urls.append(
                        await asyncio.to_thread(data_url_for_file, source_path, upload.get("mime"))
                    )
                    if rating_policy.job_execution_provenance(
                        job,
                        self.registry,
                        self.backends,
                        self.loras,
                    ) is None:
                        raise rating_policy.RatingPolicyError(
                            "Job became unavailable under the active content policy"
                        )
                if self._job_cancelled(job_id):
                    return
                capabilities = await adapter.client().capabilities(timeout=3.0)
                with model_sources.renderer_context(evidence):
                    kind, payload = request_for_job(
                        profile,
                        job,
                        input_urls,
                        capabilities=capabilities,
                    )
                supported_modes = capabilities.get("supported_modes") or []
                if supported_modes and kind not in supported_modes:
                    raise EngineContractError(
                        f"stable-diffusion.cpp does not support the {kind} mode.",
                        code="unsupported_mode",
                        detail={"mode": kind, "supported_modes": supported_modes},
                    )
                self._set_runtime(job_id, phase="submitting", engine=adapter.id)
                submit_started = time.monotonic()
                submit_owned_server = self._sdcpp_service_recorded_owned()
                try:
                    submission = await adapter.client().submit(payload, kind)
                except EngineUnavailable as exc:
                    # A refused connection never delivered the request; a
                    # timeout or transport error after connecting has an unknown
                    # outcome and may still have started rendering server-side.
                    if not getattr(exc, "connect_failed", False):
                        submit_outcome_unknown = True
                    raise
                except httpx.ConnectError:
                    raise
                except (httpx.TimeoutException, httpx.HTTPError):
                    submit_outcome_unknown = True
                    raise
                except EngineContractError:
                    submit_outcome_unknown = True
                    raise
                engine_job_id = str(submission["id"])
                owned_server_recorded = (
                    submit_owned_server or self._sdcpp_service_recorded_owned()
                )
                submitted_iso = db.now_iso()
                db.update_job(
                    job_id,
                    comfy_prompt_id=engine_job_id,
                    submitted_at=submitted_iso,
                )
                metrics["submit_ms"] = int((time.monotonic() - submit_started) * 1000)
                metrics["engine_job_id"] = engine_job_id
                metrics["engine_kind"] = kind
                payload_model = payload.get("model")
                if isinstance(payload_model, dict):
                    payload_models = payload_model.get("models")
                    if isinstance(payload_models, dict):
                        used_model = payload_models.get("model")
                        if isinstance(used_model, str) and used_model.strip():
                            metrics["engine_model"] = used_model
                event(
                    "job_submitted",
                    job_id=job_id,
                    prompt_id=engine_job_id,
                    backend=backend.id,
                    tier=backend.tier,
                    remote=False,
                    engine=adapter.id,
                    kind=kind,
                )
                if self._job_cancelled(job_id):
                    await self._cancel_operations.setdefault(
                        job_id,
                        asyncio.create_task(self._cancel_sdcpp_job(engine_job_id)),
                    )
                    return
                self._set_runtime(
                    job_id,
                    phase="queued",
                    prompt_id=engine_job_id,
                    engine_job_id=engine_job_id,
                )

                def on_progress(status_payload: dict[str, Any]) -> None:
                    if self._job_cancelled(job_id):
                        return
                    progress = status_payload.get("progress") or {}
                    stage = str(progress.get("stage") or status_payload.get("status") or "sampling")
                    completed = progress.get("completed")
                    total = progress.get("total")
                    fields: dict[str, Any] = {"phase": stage}
                    if isinstance(completed, int) and isinstance(total, int) and total > 0:
                        fields["progress_value"] = completed
                        fields["progress_max"] = total
                        fields["completed_steps"] = completed
                        fields["total_steps"] = total
                    self._set_runtime(job_id, **fields)
                    if isinstance(completed, int) and isinstance(total, int) and total > 0:
                        current = db.get_job(job_id) or {}
                        live_metrics = dict(current.get("metrics") or {})
                        update: dict[str, Any] = {
                            "progress_value": completed,
                            "progress_max": total,
                        }
                        if "first_progress_ms" not in live_metrics and current.get("started_at"):
                            live_metrics["first_progress_ms"] = _ms_between(
                                current["started_at"], db.now_iso()
                            )
                            update["metrics"] = live_metrics
                        if completed >= total and not live_metrics.get("sampling_done_at"):
                            live_metrics["sampling_done_at"] = db.now_iso()
                            update["metrics"] = live_metrics
                        db.update_job(job_id, **update)

                final_status = await adapter.client().wait(
                    engine_job_id,
                    poll_interval=0.25,
                    on_progress=on_progress,
                    cancelled=lambda: self._job_cancelled(job_id),
                )
                terminal_observed = (
                    str(final_status.get("status") or "")
                    in {"completed", "failed", "cancelled"}
                )
                if job_id in self._cancelled or final_status.get("status") == "cancelled":
                    return
                if final_status.get("status") == "failed":
                    error = final_status.get("error") or {}
                    message = (
                        error.get("message") if isinstance(error, dict) else str(error)
                    ) or "stable-diffusion.cpp generation failed."
                    code = (
                        str(error.get("code")) if isinstance(error, dict) and error.get("code")
                        else "generation_failed"
                    )
                    raise EngineError(
                        str(message)[:2000],
                        code=code,
                        detail=final_status,
                    )
                if final_status.get("status") != "completed":
                    raise EngineContractError(
                        "stable-diffusion.cpp returned an unexpected job status.",
                        code="job_status_invalid",
                        detail=final_status,
                    )
                if not self._execution_allowed(job_id):
                    raise rating_policy.RatingPolicyError(
                        "Job became unavailable under the active content policy"
                    )
                self._set_runtime(
                    job_id,
                    phase="saving_outputs",
                    prompt_id=engine_job_id,
                    engine_job_id=engine_job_id,
                )
                outputs = await self._write_sdcpp_outputs(job_id, final_status)
                media_meta = (db.get_job(job_id) or {}).get("metrics", {}).get("engine_media") or {}
                if isinstance(media_meta.get("server_duration_ms"), int):
                    metrics["server_duration_ms"] = media_meta["server_duration_ms"]
                outputs, grade_meta = await self._grade_outputs(job_id, outputs)
                if grade_meta is not None:
                    metrics["palette_grade"] = grade_meta
            if self._job_cancelled(job_id):
                return
            if not outputs:
                raise EngineError(
                    "stable-diffusion.cpp finished but produced no output files.",
                    code="result_empty",
                )
            finished_iso = db.now_iso()
            metrics.update({
                "total_ms": int((time.monotonic() - started) * 1000),
                "run_ms": _ms_between(started_iso, finished_iso),
                "outputs": len(outputs),
            })
            metrics = self._merge_metrics(job_id, metrics, runtime.metrics)
            db.update_job(
                job_id,
                status="succeeded",
                outputs=outputs,
                completed_at=finished_iso,
                metrics=metrics,
                queue_position=0,
            )
            self._set_runtime(job_id, phase="complete", completed=True)
            self._last_local_engine = engine_setup.STABLE_DIFFUSION_CPP
            event("job_succeeded", job_id=job_id, **metrics)
            final_job = db.get_job(job_id)
            if final_job:
                final_job["duration_label"] = f"{(metrics['total_ms'] / 1000):.1f}s"
                await notifiers.deliver(final_job, db.all_settings())
                await webhooks.deliver(final_job, "succeeded")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            terminal = db.get_job(job_id)
            if terminal is not None and terminal.get("status") in {"cancelled", "succeeded"}:
                return
            finished_iso = db.now_iso()
            tb = traceback.format_exc()
            error_type = exc.__class__.__name__
            error_message = str(exc)[:2000] or error_type
            if isinstance(exc, (EngineUnavailable, EngineError, EngineContractError)):
                error_type = exc.__class__.__name__
            if isinstance(exc, httpx.ConnectError):
                error_message = (
                    f"stable-diffusion.cpp is not reachable at {config.SDCPP_URL}. "
                    "Start it or check KIYORA_SDCPP_URL and retry."
                )
                error_type = "EngineUnavailable"
            metrics.update({
                "total_ms": int((time.monotonic() - started) * 1000),
                "run_ms": _ms_between(started_iso, finished_iso),
            })
            metrics = self._merge_metrics(job_id, metrics, runtime.metrics)
            save_error_artifact(
                job_id,
                f"job: {job_id}\nprofile: {job['profile']}\nengine: stable_diffusion_cpp\n"
                f"time: {finished_iso}\n\n{error_message}\n\n{tb}",
            )
            db.update_job(
                job_id,
                status="failed",
                error=error_message,
                error_type=error_type,
                completed_at=finished_iso,
                metrics=metrics,
                queue_position=0,
            )
            event(
                "job_failed",
                job_id=job_id,
                error_type=error_type,
                error=error_message,
                backend=backend.id if backend else job.get("backend"),
                mode=job.get("mode"),
                engine=engine_setup.STABLE_DIFFUSION_CPP,
            )
            self._set_runtime(job_id, phase="failed", completed=True)
            log.exception("job_failed job=%s", job_id)
            final_job = db.get_job(job_id)
            if final_job:
                final_job["duration_label"] = f"{(metrics.get('total_ms', 0) / 1000):.1f}s"
                final_job["error"] = error_message
                if not isinstance(exc, rating_policy.RatingPolicyError):
                    await notifiers.deliver(final_job, db.all_settings())
                    await webhooks.deliver(final_job, "failed")
        finally:
            current = db.get_job(job_id)
            if current is not None and current.get("status") in {"cancelled", "failed"}:
                cleanup_error = self._cleanup_outputs(
                    list(self._owned_outputs.get(job_id, ()))
                )
                self._clear_preview_reference(job_id)
            else:
                cleanup_error = None
            cancellation = await self._wait_cancel_operation(job_id)
            prompt_id = str(
                (current or {}).get("comfy_prompt_id") or engine_job_id or ""
            ).strip()
            unknown_submit = bool(submit_outcome_unknown and not engine_job_id)
            if (
                current is not None
                and current.get("status") in {"cancelled", "failed"}
                and unknown_submit
                and cancellation is None
            ):
                cancellation = {
                    "confirmed": False,
                    "pending_removed": False,
                    "running_interrupted": False,
                    "verified": False,
                    "reason": (
                        "Submission outcome is unknown; the server may still be "
                        "rendering."
                    ),
                    "state": "unknown_submit",
                }
            if (
                current is not None
                and current.get("status") in {"cancelled", "failed"}
                and prompt_id
                and not terminal_observed
                and cancellation is None
            ):
                cancellation = await self._cancel_sdcpp_job(
                    prompt_id,
                    client=adapter.client(),
                )
            owned_for_recovery = bool(
                submit_owned_server
                or owned_server_recorded
                or self._sdcpp_service_recorded_owned()
            )
            if (
                unknown_submit
                and cancellation is not None
                and not cancellation.get("confirmed")
                and owned_for_recovery
                and self.stack_manager is not None
            ):
                try:
                    outcome = await self.stack_manager.stop(
                        engine_setup.STABLE_DIFFUSION_CPP
                    )
                except Exception as exc:
                    log.warning(
                        "sdcpp_unknown_submit_stop_failed job=%s error=%s",
                        job_id,
                        exc,
                    )
                else:
                    cancelled_probe = RuntimeRecovery(
                        job_id=job_id,
                        client=adapter.client(),
                        prompt_id="",
                        runtime=runtime,
                        engine=engine_setup.STABLE_DIFFUSION_CPP,
                        owned_server=True,
                        unknown_submit=True,
                    )
                    exited = await self._sdcpp_owned_server_exited(
                        cancelled_probe
                    )
                    if bool(outcome.get("managed_stopped")) or exited:
                        cancellation = {
                            **cancellation,
                            "confirmed": True,
                            "pending_removed": False,
                            "running_interrupted": True,
                            "verified": True,
                            "reason": (
                                "The owned stable-diffusion.cpp process stopped; "
                                "no work remains."
                            ),
                            "state": "exited",
                        }
            if (
                current is not None
                and current.get("status") in {"cancelled", "failed"}
                and cancellation is not None
                and not cancellation.get("confirmed")
                and (prompt_id or unknown_submit)
            ):
                self._runtime_recoveries[job_id] = RuntimeRecovery(
                    job_id=job_id,
                    client=adapter.client(),
                    prompt_id=prompt_id,
                    runtime=runtime,
                    last_result=cancellation,
                    engine=engine_setup.STABLE_DIFFUSION_CPP,
                    owned_server=owned_for_recovery,
                    unknown_submit=unknown_submit,
                )
            recovery_error = None
            if job_id in self._runtime_recoveries:
                self._start_runtime_recovery(job_id)
            else:
                recovery_error = await self._recover_runtime(job_id, runtime)
                if runtime.local_gpu_lease:
                    await self._release_local_job(job_id)
            current = db.get_job(job_id)
            if current is not None and (
                runtime.metrics or recovery_error or cleanup_error or cancellation is not None
            ):
                current_metrics = dict(current.get("metrics") or {})
                current_metrics.update(runtime.metrics)
                if cancellation is not None:
                    current_metrics.update(self._cancellation_metrics(cancellation))
                if recovery_error:
                    current_metrics["runtime_recovery_error"] = recovery_error
                if cleanup_error:
                    current_metrics["output_cleanup_error"] = str(cleanup_error)
                db.update_job(job_id, metrics=current_metrics)
            self._owned_outputs.pop(job_id, None)
            self._cancelled.discard(job_id)
            self._cancel_operations.pop(job_id, None)

    async def _monitor(
        self, job_id: str, client_id: str, prompt_id: str, backend: Backend
    ) -> tuple[dict, dict[str, float]]:
        timings: dict[str, float] = {}
        watch = ProgressWatch()
        ws_task = asyncio.create_task(
            self._ws_monitor(
                job_id,
                client_id,
                prompt_id,
                backend,
                timings,
                watch=watch,
            )
        )
        try:
            while True:
                current = db.get_job(job_id)
                if current is None or current["status"] == "cancelled":
                    return {}, timings
                if (
                    rating_policy.job_execution_provenance(
                        current,
                        self.registry,
                        self.backends,
                        self.loras,
                    )
                    is None
                ):
                    raise rating_policy.RatingPolicyError(
                        "Job became unavailable under the active content policy"
                    )
                video = self._profile_is_video(job_id)
                timeout_s = self._watch_timeout_s(watch, video=video)
                now = time.monotonic()
                if timeout_s is not None:
                    remaining = max(
                        0.0, timeout_s - (now - watch.last_progress_at)
                    )
                    history_timeout = max(0.05, min(5.0, remaining))
                else:
                    history_timeout = 5.0
                history: dict[str, Any] | None = None
                history_error: str | None = None
                try:
                    async with asyncio.timeout(history_timeout):
                        history = await backend.client().history(prompt_id)
                except TimeoutError:
                    history_error = (
                        "history request timed out after "
                        f"{history_timeout:.1f}s"
                    )
                except Exception as exc:
                    history_error = f"history request failed: {exc}"
                if isinstance(history, dict) and prompt_id in history:
                    entry = history[prompt_id]
                    status = entry.get("status", {})
                    if status.get("status_str") == "error":
                        messages = status.get("messages", [])
                        raise ComfyError(
                            "ComfyUI execution error",
                            detail=json.dumps(messages, ensure_ascii=False)[:4000],
                        )
                    return entry, timings
                now = time.monotonic()
                timeout_s = self._watch_timeout_s(watch, video=video)
                if timeout_s is not None and now - watch.last_progress_at >= timeout_s:
                    latest = db.get_job(job_id)
                    if latest is None or latest.get("status") == "cancelled":
                        return {}, timings
                    stall = self._stall_info(
                        watch,
                        now,
                        timeout_s,
                        latest,
                        history_error=history_error,
                    )
                    event("job_stalled", job_id=job_id, **stall)
                    self._set_runtime(
                        job_id,
                        phase="stalled",
                        last_progress_at=stall["last_progress_at"],
                        stalled_for_s=stall["stalled_for_s"],
                        stall_phase=stall["phase"],
                    )
                    recovery = await self._resolve_stuck_prompt(
                        job_id,
                        backend.client(),
                        prompt_id,
                        backend,
                    )
                    raise ComfyStall(
                        self._stall_message(stall, recovery),
                        stall=stall,
                        recovery=recovery,
                    )
                poll_s = 1.0 if timeout_s is None else max(0.01, min(1.0, timeout_s / 4))
                await asyncio.sleep(poll_s)
        finally:
            ws_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await ws_task

    async def _ws_monitor(
        self,
        job_id: str,
        client_id: str,
        prompt_id: str,
        backend: Backend,
        timings: dict[str, float] | None = None,
        *,
        watch: ProgressWatch | None = None,
    ) -> None:
        timings = timings if timings is not None else {}
        watch = watch if watch is not None else ProgressWatch()
        scheme = "wss" if backend.url.startswith("https") else "ws"
        host_path = backend.url.split("://", 1)[-1].rstrip("/")
        uri = f"{scheme}://{host_path}/ws?clientId={client_id}"
        headers = {"Authorization": f"Bearer {backend.token}"} if backend.token else {}
        row = db.get_job(job_id) or {}
        started_at = row.get("started_at")
        live_metrics = dict(row.get("metrics") or {})
        first_logged = "first_progress_ms" in live_metrics
        try:
            async with websockets.connect(
                uri, max_size=None, ping_interval=20, additional_headers=headers
            ) as socket:
                async for raw in socket:
                    if isinstance(raw, bytes):
                        await self._save_ws_preview(job_id, raw)
                        continue
                    try:
                        message = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    msg_type = message.get("type")
                    data = message.get("data") or {}
                    if data.get("prompt_id") not in (None, prompt_id):
                        continue
                    now = time.monotonic()
                    if msg_type == "execution_start":
                        timings.setdefault("start", now)
                        watch.mark_event(
                            now,
                            phase="sampling" if watch.progress_seen else "loading",
                        )
                        self._set_runtime(job_id, phase="sampling")
                    elif msg_type == "executing":
                        node = data.get("node") or data.get("display_node")
                        if not node and watch.phase == "fetching_outputs":
                            # ComfyUI sends executing with a null node after
                            # execution_success. Keep the fetch deadline and
                            # its timer instead of reverting to decode/loading.
                            self._set_runtime(
                                job_id,
                                phase="fetching_outputs",
                                node=None,
                            )
                        else:
                            watch.mark_event(
                                now,
                                phase=(
                                    "decoding"
                                    if watch.sampling_done
                                    else (
                                        "sampling"
                                        if watch.progress_seen
                                        else "loading"
                                    )
                                ),
                            )
                            self._set_runtime(
                                job_id,
                                phase="sampling",
                                node=str(node) if node else None,
                            )
                    elif msg_type == "progress":
                        value, maximum = data.get("value"), data.get("max")
                        if isinstance(value, int) and isinstance(maximum, int) and maximum > 0:
                            watch.mark_progress(now, value, maximum)
                            if "first" not in timings:
                                timings["first"] = now
                                timings["first_value"] = value
                            timings["last"] = now
                            timings["last_value"] = value
                            fields: dict = {
                                "progress_value": value,
                                "progress_max": maximum,
                            }
                            current = db.get_job(job_id) or {}
                            live_metrics = dict(current.get("metrics") or {})
                            if not first_logged and started_at:
                                live_metrics["first_progress_ms"] = _ms_between(
                                    started_at, db.now_iso()
                                )
                                fields["metrics"] = live_metrics
                                first_logged = True
                            # Sampling is done; anything after this is VAE decode
                            # and save, which has no progress events of its own.
                            if value >= maximum and not live_metrics.get("sampling_done_at"):
                                live_metrics["sampling_done_at"] = db.now_iso()
                                fields["metrics"] = live_metrics
                            db.update_job(job_id, **fields)
                            self._set_runtime(
                                job_id,
                                phase="decoding" if value >= maximum else "sampling",
                                completed_steps=value,
                                total_steps=maximum,
                            )
                    elif msg_type == "execution_success":
                        timings["end"] = now
                        watch.mark_event(now, phase="fetching_outputs")
                        self._set_runtime(job_id, phase="fetching_outputs")
                    elif msg_type in {"execution_error", "execution_interrupted"}:
                        event("comfy_execution_error", job_id=job_id,
                              type=msg_type, detail=data)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("ws_monitor_failed job=%s error=%s", job_id, exc)

    async def _save_ws_preview(self, job_id: str, raw: bytes) -> None:
        if len(raw) < 9 or self._job_cancelled(job_id):
            return
        event_type = int.from_bytes(raw[:4], "big")
        image_type = int.from_bytes(raw[4:8], "big")
        if event_type != 1:
            return
        extension = {1: ".jpg", 2: ".png"}.get(image_type)
        if extension is None:
            return
        job = db.get_job(job_id)
        if job is None or not self._execution_allowed(job_id):
            return
        target_dir = media.output_dir(job_id, job.get("output_subdir"))
        token = uuid.uuid4().hex
        destination = target_dir / f"kiyora-preview-{token}{extension}"
        payload = raw[8:]
        self._owned_outputs.setdefault(job_id, set())
        try:
            await self._write_owned_file_async(job_id, destination, payload)
        except Exception as exc:
            raise OutputCleanupError(
                f"Could not publish preview {destination.name}: {exc}"
            ) from exc
        if self._job_cancelled(job_id) or not self._execution_allowed(job_id):
            cleanup_error = self._cleanup_outputs([destination])
            if cleanup_error:
                raise cleanup_error
            return
        previous = db.get_job(job_id) or {}
        previous_path = str(
            ((previous.get("metrics") or {}).get("runtime") or {}).get(
                "preview_path"
            ) or ""
        ).strip()
        relative = str(destination.relative_to(config.OUTPUT_DIR))
        self._set_runtime(
            job_id,
            phase="preview",
            preview_path=relative,
            preview_kind="image",
        )
        if previous_path:
            previous_file = (config.OUTPUT_DIR / previous_path).resolve()
            if previous_file != destination.resolve():
                cleanup_error = self._cleanup_outputs([previous_file])
                if cleanup_error:
                    raise cleanup_error

    def _composite_region_edit(
        self, job: dict[str, Any], filename: str, payload: bytes
    ) -> tuple[str, bytes]:
        plan = (job.get("params") or {}).get("region_edit")
        if not plan:
            return filename, payload
        source = db.get_upload(str(plan.get("source_upload_id") or ""))
        if source is None:
            raise ComfyError("Area edit source upload disappeared during execution")
        try:
            payload = region_edit.composite(source["path"], plan, payload)
        except region_edit.RegionEditError as exc:
            raise ComfyError(f"Area edit could not be composited: {exc}") from exc
        return f"{Path(filename).stem}.png", payload

    async def _extract_output(self, job: dict[str, Any], payload: bytes) -> bytes:
        plan = (job.get("params") or {}).get("region_edit")
        if not isinstance(plan, dict) or not plan:
            raise studio_extract.ExtractError("Extraction lost its area plan")
        return await asyncio.to_thread(studio_extract.cut_out, payload, plan)

    async def _save_outputs(
        self, job_id: str, entry: dict, backend: Backend
    ) -> list[str]:
        items: list[dict] = []
        for node_output in (entry.get("outputs") or {}).values():
            for key in ("images", "gifs", "videos", "audio", "files"):
                for item in node_output.get(key, []) or []:
                    if isinstance(item, dict) and item.get("filename"):
                        items.append(item)
        seen: set[tuple[str, str]] = set()
        unique_items: list[dict] = []
        for item in items:
            key = (str(item.get("subfolder") or ""), media.safe_name(item["filename"]))
            if key not in seen:
                seen.add(key)
                unique_items.append(item)
        saved: list[str] = []
        job = db.get_job(job_id) or {}
        target_dir = media.output_dir(job_id, job.get("output_subdir"))
        client = backend.client()
        failures: list[str] = []
        created: list[Path] = []
        for index, item in enumerate(unique_items):
            if self._job_cancelled(job_id):
                cleanup_error = self._cleanup_outputs(created)
                if cleanup_error:
                    raise cleanup_error
                return []
            self._set_runtime(
                job_id,
                phase="saving_outputs",
                completed_outputs=len(saved),
                total_outputs=len(unique_items),
                output_index=index,
            )
            filename = media.safe_name(item["filename"])
            subfolder = item.get("subfolder", "")
            type_ = item.get("type", "output")
            try:
                payload = await client.view(filename, subfolder, type_)
            except Exception as exc:
                log.warning(
                    "output_fetch_failed job=%s backend=%s file=%s error=%s",
                    job_id, backend.id, filename, exc,
                )
                failures.append(filename)
                continue
            if self._job_cancelled(job_id):
                cleanup_error = self._cleanup_outputs(created)
                if cleanup_error:
                    raise cleanup_error
                return []
            if job.get("profile") == editor_inpaint.CANDIDATE_PROFILE:
                editor = (job.get("params") or {}).get("editor") or {}
                source_id = editor.get("source_upload_id")
                mask_id = editor.get("mask_upload_id")
                source = db.get_upload(str(source_id)) if source_id else None
                mask = db.get_upload(str(mask_id)) if mask_id else None
                if source is None or mask is None:
                    raise ComfyError(
                        "Inpaint source or mask upload disappeared during execution"
                    )
                try:
                    payload = await asyncio.to_thread(
                        editor_inpaint.composite_output,
                        source_path=source["path"],
                        mask_path=mask["path"],
                        generated=payload,
                    )
                except Exception as exc:
                    raise ComfyError(
                        f"Inpaint output could not be composited: {exc}"
                    ) from exc
                if self._job_cancelled(job_id):
                    cleanup_error = self._cleanup_outputs(created)
                    if cleanup_error:
                        raise cleanup_error
                    return []
            if (job.get("params") or {}).get("extract"):
                payload = await self._extract_output(job, payload)
                filename = f"{Path(filename).stem}.png"
            else:
                filename, payload = await asyncio.to_thread(
                    self._composite_region_edit, job, filename, payload
                )
            if self._job_cancelled(job_id):
                cleanup_error = self._cleanup_outputs(created)
                if cleanup_error:
                    raise cleanup_error
                return []
            destination = target_dir / filename
            if destination.exists():
                stem, suffix = destination.stem, destination.suffix
                destination = target_dir / f"{stem}_{len(saved)}{suffix}"
            try:
                await self._write_owned_file_async(
                    job_id, destination, payload
                )
            except OutputCleanupError as exc:
                failures.append(filename)
                log.warning(
                    "output_save_failed job=%s file=%s error=%s",
                    job_id, filename, exc,
                )
                continue
            created.append(destination)
            saved.append(str(destination.relative_to(config.OUTPUT_DIR)))
        if failures:
            cleanup_error = self._cleanup_outputs(created)
            detail = ""
            if cleanup_error:
                detail = f"; cleanup failed: {cleanup_error}"
            raise ComfyError(
                "ComfyUI completed, but Kiyora could not save all outputs "
                f"({len(failures)} of {len(seen)} failed): "
                + ", ".join(failures[:4])
                + detail
            )
        if items and not backend.is_local:
            event(
                "remote_outputs_fetched", job_id=job_id, backend=backend.id,
                tier=backend.tier, files=len(saved), expected=len(seen),
            )
        return saved

    async def _grade_outputs(
        self,
        job_id: str,
        outputs: list[str],
    ) -> tuple[list[str], dict[str, Any] | None]:
        job = db.get_job(job_id) or {}
        params = job.get("params") or {}
        plan = params.get("palette_grade")
        if not isinstance(plan, dict) or not plan or params.get("region_edit"):
            return outputs, None
        try:
            palette = color_palette.normalize({
                "preset": "custom",
                "include": plan.get("include"),
                "avoid": plan.get("avoid") or [],
                "strength": plan.get("strength", color_palette.DEFAULT_STRENGTH),
                "apply": "grade",
            })
        except color_palette.PaletteError as exc:
            event(
                "palette_grade_failed",
                job_id=job_id,
                error=str(exc)[:300],
            )
            return outputs, {"error": str(exc)[:300], "ms": 0}
        if palette is None:
            return outputs, None
        started = time.monotonic()
        created: list[Path] = []
        graded_outputs: list[str] = []
        originals = {(config.OUTPUT_DIR / relative).resolve() for relative in outputs}
        reserved: set[Path] = set()
        tasks: list[tuple[str, Path | None, Path | None]] = []
        for relative in outputs:
            kind = media.classify(None, relative)
            if kind not in {"image", "video"}:
                tasks.append((relative, None, None))
                continue
            source = config.OUTPUT_DIR / relative
            suffix = ".png" if kind == "image" else ".mp4"
            attempt = 1
            destination: Path | None = None
            while destination is None:
                stem = f"{source.stem}_graded" + ("" if attempt == 1 else f"_{attempt}")
                candidate = source.with_name(f"{stem}{suffix}")
                resolved = candidate.resolve()
                if (
                    resolved not in originals
                    and resolved not in reserved
                    and not candidate.exists()
                ):
                    reserved.add(resolved)
                    destination = candidate
                else:
                    attempt += 1
            tasks.append((relative, source, destination))
        try:
            for relative, source, destination in tasks:
                if self._job_cancelled(job_id):
                    self._cleanup_outputs(created)
                    owned = self._owned_outputs.get(job_id)
                    if owned:
                        owned.difference_update(created)
                    return [], None
                if source is None or destination is None:
                    graded_outputs.append(relative)
                    continue
                if destination.exists():
                    raise color_palette.PaletteError(
                        f"Refusing to overwrite {destination.name}"
                    )
                created.append(destination)
                self._owned_outputs.setdefault(job_id, set()).add(destination)
                if media.classify(None, relative) == "image":
                    await asyncio.to_thread(
                        color_palette.grade_image,
                        source,
                        destination,
                        palette,
                    )
                else:
                    await color_palette.grade_video(source, destination, palette)
                graded_outputs.append(str(destination.relative_to(config.OUTPUT_DIR)))
            elapsed = int((time.monotonic() - started) * 1000)
            return graded_outputs, {
                "originals": list(outputs),
                "strength": int(palette["strength"]),
                "ms": elapsed,
            }
        except Exception as exc:
            elapsed = int((time.monotonic() - started) * 1000)
            cleanup_error = self._cleanup_outputs(created)
            owned = self._owned_outputs.get(job_id)
            if owned:
                owned.difference_update(created)
            if cleanup_error:
                log.warning(
                    "palette_grade_cleanup_failed job=%s error=%s",
                    job_id,
                    cleanup_error,
                )
            event(
                "palette_grade_failed",
                job_id=job_id,
                error=str(exc)[:300],
            )
            return list(outputs), {"error": str(exc)[:300], "ms": elapsed}

    def _write_owned_file(
        self,
        job_id: str,
        destination: Path,
        payload: bytes,
    ) -> None:
        if destination.exists():
            raise OutputCleanupError(
                f"Refusing to overwrite existing file {destination}"
            )
        destination.parent.mkdir(parents=True, exist_ok=True)
        temp = destination.with_name(
            f"{destination.name}.{os.urandom(16).hex()}.tmp"
        )
        descriptor: int | None = None
        try:
            descriptor = os.open(
                temp,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
            self._owned_outputs.setdefault(job_id, set()).add(temp)
            view = memoryview(payload)
            written = 0
            while written < len(view):
                count = os.write(descriptor, view[written:])
                if count <= 0:
                    raise OSError("short write")
                written += count
            os.fsync(descriptor)
        except Exception as exc:
            if descriptor is not None:
                with contextlib.suppress(OSError):
                    os.close(descriptor)
                descriptor = None
            cleanup_error = self._cleanup_outputs([temp])
            if cleanup_error:
                raise OutputCleanupError(
                    f"{exc}; cleanup failed: {cleanup_error}"
                ) from exc
            raise OutputCleanupError(str(exc)) from exc
        finally:
            if descriptor is not None:
                os.close(descriptor)
        try:
            os.link(temp, destination)
        except Exception as exc:
            cleanup_error = self._cleanup_outputs([temp])
            if cleanup_error:
                raise OutputCleanupError(
                    f"{exc}; cleanup failed: {cleanup_error}"
                ) from exc
            raise OutputCleanupError(str(exc)) from exc
        self._owned_outputs.setdefault(job_id, set()).add(destination)
        try:
            temp.unlink()
        except OSError as exc:
            cleanup_error = self._cleanup_outputs([destination, temp])
            if cleanup_error:
                raise OutputCleanupError(
                    f"Published {destination.name} but cleanup failed: "
                    f"{exc}; {cleanup_error}"
                ) from exc
            self._owned_outputs.setdefault(job_id, set()).difference_update(
                {destination, temp}
            )
            raise OutputCleanupError(
                f"Published {destination.name} but could not remove staging "
                f"file: {exc}"
            ) from exc
        self._owned_outputs.setdefault(job_id, set()).discard(temp)

    async def _write_owned_file_async(
        self,
        job_id: str,
        destination: Path,
        payload: bytes,
    ) -> None:
        task = asyncio.create_task(
            asyncio.to_thread(
                self._write_owned_file,
                job_id,
                destination,
                payload,
            )
        )
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as exc:
            with contextlib.suppress(Exception):
                await task
            cleanup_error = self._cleanup_outputs(
                list(self._owned_outputs.get(job_id, ()))
            )
            if cleanup_error:
                raise cleanup_error from exc
            raise

    @staticmethod
    def _cleanup_outputs(paths: list[Path]) -> OutputCleanupError | None:
        failures: list[str] = []
        for path in paths:
            try:
                path.unlink()
            except FileNotFoundError:
                continue
            except OSError as exc:
                failures.append(f"{path}: {exc}")
        if failures:
            return OutputCleanupError(
                "Could not remove owned output files: " + "; ".join(failures)
            )
        return None


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


_PRIORS: dict[tuple[str, str | None], tuple[float, dict[str, float]]] = {}
_PRIORS_TTL_S = 60.0


def _profile_priors(profile: str, mode: str | None = None) -> dict[str, float]:
    """Median stage timings from recent runs of this profile, cached briefly.

    Timings are scoped by Local/Paid: a rented GPU and the local card can be
    an order of magnitude apart on the same profile id.
    """
    key = (profile, mode)
    cached = _PRIORS.get(key)
    if cached and time.monotonic() - cached[0] < _PRIORS_TTL_S:
        return cached[1]
    samples = db.recent_stage_metrics(profile, mode=mode)
    priors: dict[str, float] = {}
    for key_name in ("setup_ms", "step_ms", "tail_ms"):
        values = [
            float(item[key_name])
            for item in samples
            if isinstance(item.get(key_name), (int, float))
        ]
        if values:
            priors[key_name] = _median(values)
    _PRIORS[key] = (time.monotonic(), priors)
    return priors


def estimate_eta(
    *,
    value: int,
    maximum: int,
    first_progress_ms: float | None,
    elapsed_ms: float | None,
    prior: dict[str, float],
) -> tuple[int | None, str | None]:
    """Seconds left, and whether it came from this run or the profile's history.

    Setup (load, encode, first step) is excluded from the rate so a cold start
    does not inflate the estimate; the decode tail is added back as a constant.
    """
    if not maximum or value <= 0:
        return None, None
    tail_s = float(prior.get("tail_ms") or 0) / 1000
    rate: float | None = None
    source: str | None = None
    if first_progress_ms is not None and elapsed_ms is not None and value > 1:
        measured = (float(elapsed_ms) - float(first_progress_ms)) / (value - 1) / 1000
        if measured > 0:
            rate, source = measured, "measured"
    if rate is None and prior.get("step_ms"):
        rate, source = float(prior["step_ms"]) / 1000, "prior"
    if rate is None:
        return None, None
    remaining = max(0, maximum - value)
    return max(0, round(remaining * rate + tail_s)), source


def stage_metrics(timings: dict[str, float]) -> dict[str, float]:
    """Turn raw stage marks into setup / per-step / tail milliseconds."""
    start, first = timings.get("start"), timings.get("first")
    last, end = timings.get("last"), timings.get("end")
    out: dict[str, float] = {}
    if start and first and first >= start:
        out["setup_ms"] = round((first - start) * 1000)
    first_value, last_value = timings.get("first_value"), timings.get("last_value")
    if (
        first and last
        and isinstance(first_value, int) and isinstance(last_value, int)
        and last_value > first_value
    ):
        out["step_ms"] = round((last - first) * 1000 / (last_value - first_value), 1)
    if last and end and end >= last:
        out["tail_ms"] = round((end - last) * 1000)
    return out


def validate_request(
    profile: Profile,
    prompt: str,
    negative: str,
    params: dict[str, Any],
    input_ids: str | list[str] | None,
) -> None:
    """Fail fast at submit time with a 400 instead of queueing a doomed job."""
    ids = [input_ids] if isinstance(input_ids, str) else list(input_ids or [])
    kind = profile.input_kind()
    if kind and not ids:
        raise WorkflowError(f"Profile {profile.id} requires an uploaded {kind}")
    if profile.id == editor_inpaint.CANDIDATE_PROFILE:
        if len(ids) != 2:
            raise WorkflowError(
                "Profile sdxl_inpaint requires source and mask image uploads"
            )
        editor_inpaint.build_workflow(
            profile,
            job_id="validation",
            prompt=prompt,
            negative=negative,
            params=params,
            source_filename=ids[0],
            mask_filename=ids[1],
        )
        return
    if profile.inputs:
        maximum = profile.max_inputs()
        if len(ids) > maximum:
            raise WorkflowError(
                f"Profile {profile.id} accepts up to {maximum} {kind} inputs"
            )
    elif len(ids) > 1:
        raise WorkflowError(f"Profile {profile.id} accepts one input")
    if profile.utility:
        return
    placeholders = ["__validation__"] * len(ids) if kind else None
    build_workflow(profile, "validation", prompt, negative, params, placeholders)


def _snapshot_inputs(job: dict) -> list[dict]:
    """Ordered references for a job, with the media URL the UI will show."""
    ids = list(job.get("inputs") or [])
    if not ids and job.get("input_id"):
        ids = [job["input_id"]]
    inputs = []
    for upload_id in ids:
        record = db.get_upload(upload_id)
        inputs.append({
            "id": upload_id,
            "kind": (record or {}).get("kind") or "unknown",
            "original_name": (record or {}).get("original_name"),
            "url": f"/media/inputs/{upload_id}",
        })
    return inputs


def snapshot(
    job: dict,
    *,
    runtime_recovery_live: bool | None = None,
    runtime_recovery_retry_eligible: bool | None = None,
) -> dict:
    outputs = []
    raw_outputs = job.get("outputs", []) or []
    for index, rel in enumerate(raw_outputs):
        outputs.append({
            "path": rel,
            "url": f"/media/outputs/{rel}",
            "kind": media.classify(None, rel),
            "download_name": naming.download_name(
                job, rel, index=index, total=len(raw_outputs)
            ),
        })
    palette_meta = (job.get("metrics") or {}).get("palette_grade")
    if not isinstance(palette_meta, dict):
        palette_meta = {}
    raw_originals = palette_meta.get("originals") or []
    original_outputs = []
    for index, rel in enumerate(raw_originals):
        original_outputs.append({
            "path": rel,
            "url": f"/media/outputs/{rel}",
            "kind": media.classify(None, rel),
            "download_name": naming.download_name(
                job, rel, index=index, total=len(raw_originals)
            ),
        })
    elapsed = None
    if job.get("started_at"):
        end = job.get("completed_at") or db.now_iso()
        elapsed = _ms_between(job["started_at"], end)
    eta = None
    eta_source = None
    if job["status"] == "running":
        eta, eta_source = estimate_eta(
            value=int(job.get("progress_value") or 0),
            maximum=int(job.get("progress_max") or 0),
            first_progress_ms=(job.get("metrics") or {}).get("first_progress_ms"),
            elapsed_ms=elapsed,
            prior=_profile_priors(job["profile"], job.get("mode")),
        )
    post_sampling_ms = None
    if (
        job["status"] == "running"
        and job.get("progress_max")
        and int(job.get("progress_value") or 0) >= int(job["progress_max"])
    ):
        done_at = (job.get("metrics") or {}).get("sampling_done_at")
        if done_at:
            post_sampling_ms = _ms_between(done_at, db.now_iso())
    metrics = dict(job.get("metrics") or {})
    runtime = dict(metrics.get("runtime") or {})
    cancellation = dict(metrics.get("prompt_cancellation") or {})
    recovery_reconciling = bool(
        cancellation.get("recovering")
        and runtime_recovery_live is not False
        and runtime_recovery_retry_eligible is not True
    )
    if cancellation.get("recovering") and not recovery_reconciling:
        metrics["prompt_cancellation"] = {
            **cancellation,
            "recovering": False,
        }
    terminal_recovery_live = bool(
        runtime_recovery_live
        and job.get("status") in {"cancelled", "failed"}
        and runtime_recovery_retry_eligible is not True
        and not cancellation.get("confirmed")
    )
    if cancellation.get("confirmed"):
        cancellation_state = "confirmed"
    elif recovery_reconciling or terminal_recovery_live:
        cancellation_state = "recovering"
    elif cancellation:
        cancellation_state = "unconfirmed"
    else:
        cancellation_state = None
    preview_path = str(runtime.get("preview_path") or "").strip()
    preview = (
        {
            "path": preview_path,
            "url": f"/media/outputs/{preview_path}",
            "kind": runtime.get("preview_kind") or "image",
        }
        if preview_path
        else None
    )
    can_retry = (
        runtime_recovery_retry_eligible
        if runtime_recovery_retry_eligible is not None
        else bool(
            cancellation
            and not cancellation.get("confirmed")
            and not cancellation.get("recovering")
            and runtime_recovery_live is not False
        )
    )
    return {
        "runtime_contract": "kiyora-job-runtime-v1",
        "id": job["id"],
        "profile": job["profile"],
        "title": job.get("title") or None,
        "backend": job.get("backend", "local"),
        "engine": job.get("engine") or "comfyui",
        "mode": job.get("mode") or "local",
        "prompt": job["prompt"],
        "negative": job.get("negative", ""),
        "params": job.get("params", {}),
        "loras": (job.get("params") or {}).get("loras", []),
        "lora_mode": (job.get("params") or {}).get("lora_mode", "off"),
        "input_id": job.get("input_id"),
        "inputs": _snapshot_inputs(job),
        "parent_id": job.get("parent_id"),
        "rerun_streak": int(job.get("rerun_streak") or 0),
        "session": job.get("session"),
        "recipe_id": job.get("recipe_id"),
        "recipe_name": job.get("recipe_name"),
        "status": job["status"],
        "progress_value": job.get("progress_value", 0),
        "progress_max": job.get("progress_max", 0),
        "progress_pct": round(100 * job.get("progress_value", 0) / job["progress_max"], 1)
        if job.get("progress_max") else None,
        "queue_position": db.queue_position(job),
        "outputs": outputs,
        "original_outputs": original_outputs,
        "palette_grade_error": palette_meta.get("error") or None,
        "error": job.get("error"),
        "error_type": job.get("error_type"),
        "metrics": metrics,
        "runtime": runtime,
        "cancellation": {
            "state": cancellation_state,
            "confirmed": bool(cancellation.get("confirmed")),
            "recovering": bool(recovery_reconciling or terminal_recovery_live),
            "attempts": int(cancellation.get("attempts") or 0),
            "reason": cancellation.get("reason"),
            "can_retry": bool(can_retry),
        },
        "preview": preview,
        "created_at": job["created_at"],
        "started_at": job.get("started_at"),
        "completed_at": job.get("completed_at"),
        "elapsed_ms": elapsed,
        "post_sampling_ms": post_sampling_ms,
        "stage": "decoding" if post_sampling_ms is not None else None,
        "eta_s": eta,
        "eta_source": eta_source,
        "notify_discord": bool(job.get("notify_discord")),
        "notify_telegram": bool(job.get("notify_telegram")),
        "source": job.get("source", "ui"),
        "project_id": job.get("project_id"),
        "item_id": job.get("item_id"),
        "favorite": bool(job.get("favorite")),
        "paid": db.paid_for_job(job["id"]),
    }
