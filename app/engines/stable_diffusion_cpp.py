"""HTTP client and declarative request mapper for stable-diffusion.cpp.

Only the native pinned ``/sdcpp/v1`` contract is implemented.  Compatibility
APIs (OpenAI / A1111), DGL scripts and the embedded Web UI are intentionally
not exposed through this adapter.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import httpx

from .. import config, db, model_sources
from .base import (
    ENGINE_STABLE_DIFFUSION_CPP,
    EngineContractError,
    EngineError,
    EngineOutput,
    EngineUnavailable,
)
from .stable_diffusion_cpp_runtime import API_CONTRACT, api_key_value
from .stable_diffusion_cpp_runtime import status as runtime_status

CLIENT_CONTRACT = "kiyora-sdcpp-client-v1"
TERMINAL_STATES = {"completed", "failed", "cancelled"}
_MIME_BY_FORMAT = {
    "png": "image/png",
    "jpeg": "image/jpeg",
    "jpg": "image/jpeg",
    "webp": "image/webp",
    "gif": "image/gif",
    "webm": "video/webm",
    "avi": "video/x-msvideo",
    "mp4": "video/mp4",
}


def validate_capabilities(payload: Any) -> dict[str, Any]:
    """Reject responses that do not match the pinned native API contract."""
    if not isinstance(payload, Mapping):
        raise EngineContractError(
            "The stable-diffusion.cpp capabilities response is not a JSON object.",
            code="capabilities_invalid",
        )
    modes = payload.get("supported_modes")
    if not isinstance(modes, list) or not all(isinstance(item, str) for item in modes):
        raise EngineContractError(
            "The stable-diffusion.cpp server did not advertise native supported_modes.",
            code="capabilities_invalid",
            detail={"missing": "supported_modes"},
        )
    defaults = payload.get("defaults_by_mode")
    if not isinstance(defaults, Mapping):
        raise EngineContractError(
            "The stable-diffusion.cpp server did not advertise defaults_by_mode.",
            code="capabilities_invalid",
            detail={"missing": "defaults_by_mode"},
        )
    features = payload.get("features_by_mode")
    if not isinstance(features, Mapping):
        raise EngineContractError(
            "The stable-diffusion.cpp server did not advertise features_by_mode.",
            code="capabilities_invalid",
            detail={"missing": "features_by_mode"},
        )
    for key in ("samplers", "schedulers"):
        if key in payload and not isinstance(payload[key], list):
            raise EngineContractError(
                f"The stable-diffusion.cpp server returned an invalid {key} field.",
                code="capabilities_invalid",
                detail={"invalid": key},
            )
    return dict(payload)


def capability_summary(payload: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "contract": API_CONTRACT,
        "current_mode": payload.get("current_mode"),
        "supported_modes": list(payload.get("supported_modes") or []),
        "output_formats_by_mode": payload.get("output_formats_by_mode") or {},
        "features_by_mode": payload.get("features_by_mode") or {},
        "samplers": list(payload.get("samplers") or []),
        "schedulers": list(payload.get("schedulers") or []),
        "preview_modes": list(payload.get("preview_modes") or []),
        "version": payload.get("version"),
        "server_has_version": isinstance(payload.get("version"), str)
        and bool(str(payload.get("version")).strip()),
    }


class StableDiffusionCppClient:
    """Minimal async client for the native `/sdcpp/v1` endpoints."""

    def __init__(
        self,
        base_url: str | None = None,
        *,
        timeout: float = 30.0,
        api_key: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = (base_url or config.SDCPP_URL).rstrip("/")
        self._timeout = float(timeout)
        key = api_key if api_key is not None else api_key_value()
        headers = {"X-Api-Key": key} if key else {}
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=self._timeout,
            headers=headers,
            transport=transport,
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_payload: Any = None,
        timeout: float | None = None,
        allow_statuses: Sequence[int] = (),
    ) -> Any:
        # Passing timeout=None to httpx disables timeouts entirely; use the
        # client default unless a caller asks for a specific bound.
        request_timeout = self._timeout if timeout is None else timeout
        try:
            response = await self._client.request(
                method,
                path,
                json=json_payload,
                timeout=request_timeout,
            )
        except httpx.ConnectError as exc:
            error = EngineUnavailable(
                f"stable-diffusion.cpp is not reachable at {self.base_url}.",
                code="unavailable",
            )
            error.connect_failed = True
            raise error from exc
        except httpx.TimeoutException as exc:
            raise EngineUnavailable(
                "stable-diffusion.cpp did not respond in time.",
                code="timeout",
            ) from exc
        except httpx.HTTPError as exc:
            raise EngineUnavailable(
                f"stable-diffusion.cpp is not reachable at {self.base_url}.",
                code="unavailable",
            ) from exc
        if response.status_code in allow_statuses:
            try:
                return response.json()
            except ValueError:
                return {}
        if not response.is_success:
            detail: Any
            try:
                detail = response.json()
            except ValueError:
                detail = response.text[:500]
            code = "request_failed"
            if isinstance(detail, Mapping):
                error = detail.get("error")
                if isinstance(error, Mapping):
                    code = str(error.get("code") or code)
                elif (isinstance(error, str) and detail.get("code")) or detail.get("code"):
                    code = str(detail.get("code"))
            raise EngineError(
                f"stable-diffusion.cpp rejected {method} {path} ({response.status_code}).",
                code=code,
                status_code=response.status_code,
                detail=detail,
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise EngineContractError(
                f"stable-diffusion.cpp returned invalid JSON for {path}.",
                code="invalid_json",
            ) from exc
        return payload

    async def capabilities(self, *, timeout: float | None = None) -> dict[str, Any]:
        payload = await self._request(
            "GET", "/sdcpp/v1/capabilities", timeout=timeout
        )
        return validate_capabilities(payload)

    async def recipes(self, *, timeout: float | None = None) -> dict[str, Any]:
        payload = await self._request("GET", "/sdcpp/v1/recipes", timeout=timeout)
        if not isinstance(payload, Mapping):
            raise EngineContractError(
                "The recipes response is not a JSON object.",
                code="recipes_invalid",
            )
        return dict(payload)

    async def model_files(self, *, timeout: float | None = None) -> dict[str, Any]:
        payload = await self._request(
            "GET", "/sdcpp/v1/model-files", timeout=timeout
        )
        if not isinstance(payload, Mapping) or not isinstance(
            payload.get("files"), list
        ):
            raise EngineContractError(
                "The model-files response is not a native file listing.",
                code="model_files_invalid",
            )
        return dict(payload)

    async def models_status(self, *, timeout: float | None = None) -> dict[str, Any]:
        payload = await self._request(
            "GET", "/sdcpp/v1/models/status", timeout=timeout
        )
        if not isinstance(payload, Mapping):
            raise EngineContractError(
                "The models/status response is not a JSON object.",
                code="models_status_invalid",
            )
        return dict(payload)

    async def refresh_models(self, *, timeout: float | None = None) -> dict[str, Any]:
        payload = await self._request(
            "POST", "/sdcpp/v1/models/refresh", timeout=timeout
        )
        return dict(payload) if isinstance(payload, Mapping) else {}

    async def submit(
        self,
        payload: Mapping[str, Any],
        kind: str = "img_gen",
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        if kind not in {"img_gen", "vid_gen"}:
            raise EngineError(
                f"Unsupported stable-diffusion.cpp mode: {kind}",
                code="unsupported_mode",
            )
        result = await self._request(
            "POST",
            f"/sdcpp/v1/{kind}",
            json_payload=dict(payload),
            timeout=timeout,
            allow_statuses=(202,),
        )
        if not isinstance(result, Mapping):
            raise EngineContractError(
                "The generation submission response is invalid.",
                code="submission_invalid",
            )
        if not result.get("id"):
            raise EngineContractError(
                "The generation submission did not return a job id.",
                code="submission_invalid",
            )
        return dict(result)

    async def img_gen(
        self, payload: Mapping[str, Any], *, timeout: float | None = None
    ) -> dict[str, Any]:
        return await self.submit(payload, "img_gen", timeout=timeout)

    async def vid_gen(
        self, payload: Mapping[str, Any], *, timeout: float | None = None
    ) -> dict[str, Any]:
        return await self.submit(payload, "vid_gen", timeout=timeout)

    async def job(self, job_id: str, *, timeout: float | None = None) -> dict[str, Any]:
        payload = await self._request(
            "GET", f"/sdcpp/v1/jobs/{job_id}", timeout=timeout
        )
        if not isinstance(payload, Mapping) or not payload.get("status"):
            raise EngineContractError(
                "The job status response is invalid.",
                code="job_invalid",
            )
        return dict(payload)

    async def cancel(self, job_id: str, *, timeout: float | None = None) -> dict[str, Any]:
        payload = await self._request(
            "POST",
            f"/sdcpp/v1/jobs/{job_id}/cancel",
            timeout=timeout,
            allow_statuses=(200, 404, 409, 410),
        )
        return dict(payload) if isinstance(payload, Mapping) else {}

    async def wait(
        self,
        job_id: str,
        *,
        poll_interval: float = 0.5,
        timeout: float | None = None,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
        cancelled: Callable[[], bool] | None = None,
        cancel_timeout: float = 5.0,
        poll_retries: int = 3,
    ) -> dict[str, Any]:
        deadline = None if timeout is None else time.monotonic() + max(0.0, timeout)
        poll = max(0.05, float(poll_interval))
        cancel_sent = False
        cancel_deadline: float | None = None
        while True:
            if cancelled is not None and cancelled() and not cancel_sent:
                cancel_sent = True
                cancel_deadline = time.monotonic() + max(0.1, cancel_timeout)
                with contextlib.suppress(EngineError):
                    await self.cancel(job_id, timeout=min(3.0, cancel_timeout))
            poll_timeout = min(max(0.05, self._timeout), 3.0)
            if cancel_deadline is not None:
                poll_timeout = min(
                    poll_timeout,
                    max(0.05, cancel_deadline - time.monotonic()),
                )
            status = await _job_with_retries(
                self,
                job_id,
                attempts=max(1, int(poll_retries)),
                retry_delay=poll,
                timeout=poll_timeout,
            )
            if on_progress is not None:
                with contextlib.suppress(Exception):
                    on_progress(status)
            if str(status.get("status")) in TERMINAL_STATES:
                return status
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                raise EngineUnavailable(
                    "stable-diffusion.cpp job did not finish before the deadline.",
                    code="job_timeout",
                    detail={"job_id": job_id, "status": status.get("status")},
                )
            if cancel_deadline is not None and now >= cancel_deadline:
                raise EngineError(
                    "stable-diffusion.cpp did not confirm job cancellation in time.",
                    code="cancel_timeout",
                    detail={"job_id": job_id},
                )
            await asyncio.sleep(poll)

    async def free_memory(self) -> dict[str, Any]:
        """stable-diffusion.cpp has no /free endpoint; report residency status."""
        try:
            capabilities = await self.capabilities(timeout=3.0)
        except EngineError as exc:
            return {
                "ok": False,
                "released": False,
                "backend": ENGINE_STABLE_DIFFUSION_CPP,
                "reason": exc.code,
                "message": str(exc),
            }
        return {
            "ok": True,
            "released": False,
            "backend": ENGINE_STABLE_DIFFUSION_CPP,
            "reason": "weight_residency_ttl",
            "message": (
                "stable-diffusion.cpp has no free endpoint; owned servers use "
                "weight residency TTL or a managed restart."
            ),
            "capabilities": capability_summary(capabilities),
        }


async def _job_with_retries(
    client: StableDiffusionCppClient,
    job_id: str,
    *,
    attempts: int = 3,
    retry_delay: float = 0.1,
    timeout: float | None = None,
) -> dict[str, Any]:
    last_error: EngineError | None = None
    for index in range(max(1, attempts)):
        try:
            return await client.job(job_id, timeout=timeout)
        except EngineError as exc:
            if isinstance(exc, EngineContractError):
                raise
            if not isinstance(exc, EngineUnavailable) and (
                exc.status_code is None or exc.status_code < 500
            ):
                raise
            last_error = exc
        if index + 1 < attempts:
            await asyncio.sleep(min(max(0.01, retry_delay) * (index + 1), 0.5))
    assert last_error is not None
    raise last_error


async def confirm_cancellation(
    client: StableDiffusionCppClient,
    job_id: str,
    *,
    timeout: float = 5.0,
    poll_interval: float = 0.2,
    request_timeout: float = 3.0,
) -> dict[str, Any]:
    """Request cancellation and confirm it only from a terminal job status."""
    engine_job_id = str(job_id or "").strip()
    if not engine_job_id:
        return {
            "confirmed": True,
            "pending_removed": False,
            "running_interrupted": False,
            "verified": True,
            "reason": "No job was submitted.",
            "state": None,
        }
    duration = max(0.05, float(timeout))
    poll = max(0.05, float(poll_interval))
    request_cap = max(0.05, float(request_timeout))
    cancel_error: str | None = None
    try:
        await client.cancel(
            engine_job_id,
            timeout=min(request_cap, duration),
        )
    except Exception as exc:
        cancel_error = str(exc)[:500]
    deadline = time.monotonic() + duration
    last_error = cancel_error
    last_state: str | None = None
    while True:
        remaining = max(0.05, deadline - time.monotonic())
        status: Mapping[str, Any] | None = None
        try:
            payload = await client.job(
                engine_job_id,
                timeout=min(request_cap, remaining),
            )
            status = payload if isinstance(payload, Mapping) else None
        except EngineError as exc:
            if exc.status_code in {404, 410}:
                return {
                    "confirmed": True,
                    "pending_removed": False,
                    "running_interrupted": False,
                    "verified": True,
                    "reason": (
                        f"Job is no longer known to the server (HTTP {exc.status_code}); "
                        "no work remains."
                    ),
                    "state": "gone",
                }
            last_error = str(exc)[:500]
        except Exception as exc:
            last_error = str(exc)[:500]
        if status is not None:
            state = str(status.get("status") or "").strip()
            last_state = state or last_state
            if state in TERMINAL_STATES:
                if state == "cancelled":
                    return {
                        "confirmed": True,
                        "pending_removed": True,
                        "running_interrupted": True,
                        "verified": True,
                        "reason": "Cancellation confirmed by the terminal cancelled status.",
                        "state": state,
                    }
                return {
                    "confirmed": True,
                    "pending_removed": False,
                    "running_interrupted": False,
                    "verified": True,
                    "reason": f"Job already reached terminal status: {state}.",
                    "state": state,
                }
            last_error = None
        if time.monotonic() >= deadline:
            break
        await asyncio.sleep(min(poll, max(0.0, deadline - time.monotonic())))
    reason = (
        "stable-diffusion.cpp did not reach a terminal status before the "
        "cancellation deadline."
    )
    if last_error:
        reason = f"{reason} {last_error}"
    return {
        "confirmed": False,
        "pending_removed": False,
        "running_interrupted": False,
        "verified": False,
        "reason": reason[:500],
        "state": last_state,
    }


def decode_media_result(
    job: Mapping[str, Any],
    output_dir: Path,
) -> tuple[list[Path], dict[str, Any]]:
    """Decode a completed native job into files under output_dir."""
    if str(job.get("status")) != "completed":
        return [], {}
    result = job.get("result")
    if not isinstance(result, Mapping):
        raise EngineContractError(
            "The completed job did not include a result object.",
            code="result_invalid",
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    kind = str(job.get("kind") or "img_gen")
    written: list[Path] = []
    metadata: dict[str, Any] = {"kind": kind}
    if kind == "img_gen":
        images = result.get("images")
        if not isinstance(images, list) or not images:
            raise EngineContractError(
                "The image job completed without images.",
                code="result_empty",
            )
        fmt = str(result.get("output_format") or "png").lower()
        if fmt == "jpg":
            fmt = "jpeg"
        suffix = ".jpg" if fmt == "jpeg" else f".{fmt}"
        for index, image in enumerate(images):
            if not isinstance(image, Mapping) or not isinstance(
                image.get("b64_json"), str
            ):
                raise EngineContractError(
                    "An image entry is missing b64_json.",
                    code="result_invalid",
                )
            data = _decode_base64(image["b64_json"])
            path = output_dir / f"image_{index}{suffix}"
            path.write_bytes(data)
            written.append(path)
        metadata["output_format"] = fmt
    else:
        encoded = result.get("b64_json")
        if not isinstance(encoded, str) or not encoded.strip():
            raise EngineContractError(
                "The video job completed without b64_json.",
                code="result_empty",
            )
        fmt = str(result.get("output_format") or "webm").lower()
        suffix = f".{fmt}"
        data = _decode_base64(encoded)
        path = output_dir / f"video{suffix}"
        path.write_bytes(data)
        written.append(path)
        metadata.update({
            "output_format": fmt,
            "mime_type": result.get("mime_type"),
            "fps": result.get("fps"),
            "frame_count": result.get("frame_count"),
        })
    if isinstance(job.get("started"), int) and isinstance(job.get("completed"), int):
        metadata["server_duration_ms"] = max(0, job["completed"] - job["started"])
    return written, metadata


def _decode_base64(value: str) -> bytes:
    text = value.strip()
    if text.startswith("data:") and "," in text:
        text = text.split(",", 1)[1]
    try:
        return base64.b64decode(text, validate=True)
    except Exception as exc:
        raise EngineContractError(
            "The engine returned invalid base64 media.",
            code="result_invalid",
        ) from exc


def _set_dotted(target: dict[str, Any], path: str, value: Any) -> None:
    parts = [part for part in str(path).split(".") if part]
    if not parts:
        return
    node = target
    for part in parts[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = child
    node[parts[-1]] = value


def _get_dotted(source: Mapping[str, Any], path: str, default: Any = None) -> Any:
    node: Any = source
    for part in str(path).split("."):
        if not isinstance(node, Mapping) or part not in node:
            return default
        node = node[part]
    return node


def _lora_path(entry: Mapping[str, Any]) -> str:
    return (
        str(
            entry.get("file")
            or entry.get("filename")
            or entry.get("path")
            or entry.get("name")
            or entry.get("id")
            or ""
        )
        .strip()
        .replace("\\", "/")
    )


def _deep_merge(
    base: Mapping[str, Any],
    override: Mapping[str, Any],
) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def resolve_lora_path(
    raw_path: str,
    capabilities: Mapping[str, Any] | None,
) -> str:
    """Map a model relative LoRA path to the pinned server's opaque path ID."""
    raw = str(raw_path or "").strip().replace("\\", "/")
    if not raw:
        raise EngineError(
            "A selected LoRA has no file path.",
            code="lora_unavailable",
        )
    relative = raw
    for prefix in ("loras/", "lora/"):
        if relative.lower().startswith(prefix):
            relative = relative[len(prefix):]
            break
    relative = relative.lstrip("/")
    if not isinstance(capabilities, Mapping) or "loras" not in capabilities:
        return relative
    raw_entries = capabilities.get("loras")
    entries = [
        item for item in raw_entries or [] if isinstance(item, Mapping)
    ] if isinstance(raw_entries, list) else []
    if raw.startswith("@"):
        for entry in entries:
            if str(entry.get("path") or "") == raw:
                return raw
        raise EngineError(
            f"LoRA {raw} is not available on the stable-diffusion.cpp server.",
            code="lora_unavailable",
            detail={"path": raw},
        )
    for entry in entries:
        if str(entry.get("path") or "") == raw:
            return raw
    for entry in entries:
        if str(entry.get("path") or "") == relative:
            return relative
    display_matches = [
        entry for entry in entries
        if str(entry.get("display_path") or "") == relative
    ]
    if len(display_matches) == 1:
        path = str(display_matches[0].get("path") or "")
        if path:
            return path
    suffix_paths = list(dict.fromkeys(
        str(entry.get("path") or "")
        for entry in entries
        if str(entry.get("path") or "")
        and (
            str(entry.get("path") or "") == relative
            or str(entry.get("path") or "").endswith("/" + relative)
        )
    ))
    if len(suffix_paths) == 1:
        return suffix_paths[0]
    raise EngineError(
        f"LoRA {raw} is not available on the stable-diffusion.cpp server.",
        code="lora_unavailable",
        detail={
            "path": raw,
            "available": [
                str(entry.get("path") or "") for entry in entries
            ][:40],
        },
    )


def _effective_sidecar(
    profile: Any,
    sidecar: Mapping[str, Any],
) -> dict[str, Any]:
    effective = dict(sidecar)
    from ..workflows import sidecar_model_options

    options = sidecar_model_options(sidecar)
    if not options or (
        len(options) == 1 and options[0].get("id") == "default"
    ):
        return effective
    selected: Mapping[str, Any] | None = None
    missing: list[str] = []
    selector = getattr(profile, "selected_model_option", None)
    if callable(selector):
        option, missing = selector("stable_diffusion_cpp")
        selected = option if isinstance(option, Mapping) else None
    else:
        best: tuple[Mapping[str, Any], list[str]] | None = None
        for option in options:
            requirements = [
                str(item) for item in option.get("requires_models") or []
            ]
            absent = model_sources.missing_for_requirements(requirements)
            if not absent:
                selected, missing = option, []
                break
            if best is None or len(absent) < len(best[1]):
                best = (option, absent)
        if selected is None and best is not None:
            selected, missing = best
    if selected is None:
        raise EngineError(
            f"No installed model option satisfies {getattr(profile, 'id', 'profile')}.",
            code="missing_models",
            detail={"missing": missing},
        )
    if missing:
        raise EngineError(
            f"Profile {getattr(profile, 'id', 'profile')} is missing model files: "
            + ", ".join(missing),
            code="missing_models",
            detail={"missing": missing},
        )
    defaults = dict(sidecar.get("defaults") or {})
    option_defaults = selected.get("defaults")
    if isinstance(option_defaults, Mapping):
        defaults = _deep_merge(defaults, option_defaults)
    if "lora" in selected:
        defaults["lora"] = selected.get("lora") or []
    effective["defaults"] = defaults
    base_model = sidecar.get("model")
    if not isinstance(base_model, Mapping):
        base_model = defaults.get("model")
    base_model = {} if not isinstance(base_model, Mapping) else dict(base_model)
    option_model = selected.get("model")
    if isinstance(option_model, Mapping):
        merged_model = _deep_merge(base_model, option_model)
        defaults["model"] = merged_model
        effective["model"] = merged_model
        pinned_slots = option_model.get("models")
        if isinstance(pinned_slots, Mapping) and pinned_slots:
            model_fields = dict(sidecar.get("model_fields") or {})
            effective["model_fields"] = {
                key: slot
                for key, slot in model_fields.items()
                if str(slot) not in pinned_slots
            }
    elif option_model is not None:
        effective["model"] = option_model
    for key in ("recipe", "models"):
        if key in selected:
            effective[key] = selected.get(key)
    return effective


def build_sdcpp_request(
    profile: Any,
    sidecar: Mapping[str, Any],
    *,
    job_id: str,
    prompt: str,
    negative: str,
    params: Mapping[str, Any],
    input_data_urls: Sequence[str] = (),
    capabilities: Mapping[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Map a Kiyora profile/job to the pinned native request body."""
    raw_sidecar = sidecar
    sidecar = _effective_sidecar(profile, sidecar)
    kind = str(sidecar.get("mode") or ("vid_gen" if profile.kind == "video" else "img_gen"))
    if kind not in {"img_gen", "vid_gen"}:
        raise EngineError(
            f"Profile {profile.id} declares an unsupported native mode: {kind}",
            code="unsupported_mode",
        )
    request: dict[str, Any] = {
        "prompt": prompt,
        "negative_prompt": negative,
        "preview": "none",
        "preview_interval": 1,
        "output_format": "png" if kind == "img_gen" else "webm",
    }
    request.update(dict(sidecar.get("defaults") or {}))
    if kind == "img_gen":
        request.setdefault("batch_count", 1)
        request.setdefault("embed_image_metadata", True)
    request.setdefault("sample_params", {})
    if isinstance(request["sample_params"], Mapping):
        request["sample_params"] = dict(request["sample_params"])

    model: dict[str, Any] = {}
    if isinstance(request.get("model"), Mapping):
        for key, value in dict(request["model"]).items():
            if key == "models" and isinstance(value, Mapping):
                model["models"] = dict(value)
            else:
                model[key] = value
    if sidecar.get("model"):
        if isinstance(sidecar["model"], Mapping):
            for key, value in dict(sidecar["model"]).items():
                if key == "models" and isinstance(value, Mapping):
                    merged = dict(model.get("models") or {})
                    merged.update(value)
                    model["models"] = merged
                else:
                    model.setdefault(key, value)
        else:
            model.setdefault("recipe", str(sidecar["model"]))
    if sidecar.get("recipe") and "recipe" not in model:
        model["recipe"] = str(sidecar["recipe"])
    if sidecar.get("models") and not model.get("models"):
        model["models"] = dict(sidecar["models"])
    model_fields = sidecar.get("model_fields") or {}
    if not isinstance(model_fields, Mapping):
        model_fields = {}

    raw_model_fields = raw_sidecar.get("model_fields")
    effective_model_fields = sidecar.get("model_fields") or {}
    pinned_defaults: dict[str, str] = {}
    if isinstance(raw_model_fields, Mapping) and isinstance(
        effective_model_fields, Mapping
    ):
        effective_model = sidecar.get("model")
        effective_models = (
            effective_model.get("models")
            if isinstance(effective_model, Mapping)
            else None
        )
        if isinstance(effective_models, Mapping):
            for field_key, slot in raw_model_fields.items():
                if str(field_key) in effective_model_fields:
                    continue
                selected_value = effective_models.get(str(slot))
                if isinstance(selected_value, str) and selected_value.strip():
                    pinned_defaults[str(field_key)] = selected_value.rsplit("/", 1)[-1]

    values: dict[str, Any] = dict(profile.defaults)
    values.update(pinned_defaults)
    values.update(params or {})
    values["prompt"] = prompt
    values["negative"] = negative

    # Render the manifest's public fields so coercion/select rules still apply.
    from ..workflows import _coerce_value

    try:
        public_fields = profile.public_fields("stable_diffusion_cpp")
    except TypeError:
        public_fields = profile.public_fields()
    for spec in public_fields:
        key = spec.get("key")
        if not key or key not in values:
            continue
        if spec.get("type") == "select" and values[key] in ("", None):
            values.pop(key, None)
            continue
        values[key] = _coerce_value(spec, values[key])

    if "seed" in values and values["seed"] in (-1, "-1", None):
        import random

        values["seed"] = random.randint(0, 2**63 - 1)

    mapping = sidecar.get("params") or {}
    if not isinstance(mapping, Mapping):
        mapping = {}
    # Default mapping for shared field names when a sidecar omits explicit ones.
    default_mapping = {
        "prompt": "prompt",
        "negative": "negative_prompt",
        "width": "width",
        "height": "height",
        "seed": "seed",
        "steps": "sample_params.sample_steps",
        "cfg": "sample_params.guidance.txt_cfg",
        "denoise": "strength",
        "strength": "strength",
        "length": "video_frames",
        "fps": "fps",
        "sampler": "sample_params.sample_method",
        "scheduler": "sample_params.scheduler",
        "flow_shift": "sample_params.flow_shift",
        "shifted_timestep": "sample_params.shifted_timestep",
        "vace_strength": "vace_strength",
        "moe_boundary": "moe_boundary",
    }
    for key, value in values.items():
        if key in {"loras", "lora_mode", "presets", "trigger_injected", "editor"}:
            continue
        if key in model_fields:
            slot = str(model_fields[key])
            if value not in (None, ""):
                file_id = str(value)
                existing = (model.get("models") or {}).get(slot)
                if (
                    "/" not in file_id
                    and isinstance(existing, str)
                    and "/" in existing
                ):
                    prefix = existing.rsplit("/", 1)[0]
                    file_id = f"{prefix}/{file_id}"
                model.setdefault("models", {})[slot] = file_id
            continue
        target = mapping.get(key, default_mapping.get(key))
        if not target or value is None:
            continue
        _set_dotted(request, str(target), value)

    if model:
        if model.get("models"):
            model["models"] = {
                str(slot): str(file_id)
                for slot, file_id in dict(model["models"]).items()
                if str(file_id).strip()
            }
        request["model"] = model

    # Input media: data URLs are already base64 encoded strings.
    input_spec = sidecar.get("input") or sidecar.get("inputs")
    urls = [str(item) for item in input_data_urls if str(item).strip()]
    if input_spec and urls:
        spec = dict(input_spec)
        maximum = max(1, int(spec.get("max") or 1))
        if len(urls) > maximum:
            raise EngineError(
                f"Profile {profile.id} accepts up to {maximum} input(s).",
                code="too_many_inputs",
            )
        field = str(spec.get("field") or spec.get("input_field") or "")
        if not field:
            field = "ref_images" if maximum > 1 else "init_image"
        if field == "ref_images":
            request["ref_images"] = urls[:maximum]
        elif field == "control_frames":
            request["control_frames"] = urls[:maximum]
        else:
            request[field] = urls[0]
    elif input_spec:
        required = bool(dict(input_spec).get("required", True))
        if required:
            raise EngineError(
                f"Profile {profile.id} requires uploaded {profile.input_kind() or 'input'} media.",
                code="missing_input",
            )

    # LoRAs: structured native entries only, never prompt-embedded tags.
    # Required sidecar LoRAs stay in place; user picks are appended.
    entries: list[dict[str, Any]] = []
    raw_base_loras = request.get("lora")
    if isinstance(raw_base_loras, list):
        for item in raw_base_loras:
            if not isinstance(item, Mapping):
                continue
            raw_path = str(
                item.get("path") or item.get("file") or ""
            ).strip()
            if not raw_path:
                continue
            resolved = resolve_lora_path(raw_path, capabilities)
            entry = dict(item)
            entry["path"] = resolved
            try:
                entry["multiplier"] = float(entry.get("multiplier", 1.0))
            except (TypeError, ValueError):
                entry["multiplier"] = 1.0
            entries.append(entry)
    selected = list(params.get("loras") or []) if isinstance(params, Mapping) else []
    if selected:
        if not sidecar.get("supports_loras", bool(profile.lora_base)):
            raise EngineError(
                f"Profile {profile.id} does not support LoRAs on stable-diffusion.cpp.",
                code="lora_unsupported",
            )
        for item in selected:
            if not isinstance(item, Mapping):
                continue
            raw_path = _lora_path(item)
            if not raw_path:
                continue
            path = resolve_lora_path(raw_path, capabilities)
            multiplier = item.get("weight", item.get("strength", item.get("multiplier", 1.0)))
            try:
                multiplier = float(multiplier)
            except (TypeError, ValueError):
                multiplier = 1.0
            entry = {"path": path, "multiplier": multiplier}
            if item.get("is_high_noise"):
                entry["is_high_noise"] = True
            entries.append(entry)
    if entries:
        request["lora"] = entries
    elif kind == "img_gen":
        request["lora"] = []

    if kind == "vid_gen":
        request.setdefault("video_frames", int(sidecar.get("video_frames", 25)))
        request.setdefault("fps", int(sidecar.get("fps", 16)))
        request.setdefault("output_format", "webm")

    return kind, request


def request_for_job(
    profile: Any,
    job: Mapping[str, Any],
    input_data_urls: Sequence[str] = (),
    *,
    capabilities: Mapping[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    sidecar = getattr(profile, "sdcpp", None)
    if not isinstance(sidecar, Mapping):
        raise EngineError(
            f"Profile {profile.id} is not available on stable-diffusion.cpp.",
            code="profile_unsupported",
        )
    params = dict(job.get("params") or {})
    normalize = getattr(profile, "normalize_params_for_engine", None)
    if callable(normalize):
        params = normalize(params, "stable_diffusion_cpp")
    return build_sdcpp_request(
        profile,
        sidecar,
        job_id=str(job.get("id") or ""),
        prompt=str(job.get("prompt") or ""),
        negative=str(job.get("negative") or ""),
        params=params,
        input_data_urls=input_data_urls,
        capabilities=capabilities,
    )


def data_url_for_file(path: str | Path, mime: str | None = None) -> str:
    file_path = Path(path)
    import mimetypes

    guessed = (
        mime
        or mimetypes.guess_type(file_path.name)[0]
        or "application/octet-stream"
    )
    encoded = base64.b64encode(file_path.read_bytes()).decode("ascii")
    return f"data:{guessed};base64,{encoded}"


def evidence_from_model_files(
    payload: Mapping[str, Any] | None,
    *,
    endpoint: str,
    approved_roots: Sequence[str | Path] = (),
) -> model_sources.RendererEvidence:
    """Build renderer evidence from `/sdcpp/v1/model-files`.

    The API returns an opaque `root` identifier.  Unless every reported root
    maps to an absolute approved model root, search-order/effective-match
    proof is unavailable and extra sources must not count.
    """
    fetched_at = time.time()
    if not isinstance(payload, Mapping) or not isinstance(payload.get("files"), list):
        return model_sources.RendererEvidence(
            backend_id=ENGINE_STABLE_DIFFUSION_CPP,
            endpoint=str(endpoint),
            state="unavailable",
            detail="model_files_invalid",
            fetched_at=fetched_at,
        )
    files = payload.get("files") or []
    if not files:
        return model_sources.RendererEvidence(
            backend_id=ENGINE_STABLE_DIFFUSION_CPP,
            endpoint=str(endpoint),
            state="ok",
            folders={},
            fetched_at=fetched_at,
        )
    approved_by_resolved: dict[str, Path] = {}
    for raw in approved_roots:
        try:
            resolved = Path(raw).expanduser().resolve()
        except OSError:
            continue
        approved_by_resolved[str(resolved)] = resolved
    folders: dict[str, list[str]] = {}
    root_order: list[str] = []
    for entry in files:
        if not isinstance(entry, Mapping):
            return model_sources.RendererEvidence(
                backend_id=ENGINE_STABLE_DIFFUSION_CPP,
                endpoint=str(endpoint),
                state="unavailable",
                detail="model_files_invalid",
                fetched_at=fetched_at,
            )
        raw_path = str(entry.get("path") or "").strip()
        raw_root = str(entry.get("root") or "").strip()
        if not raw_path or not raw_root:
            return model_sources.RendererEvidence(
                backend_id=ENGINE_STABLE_DIFFUSION_CPP,
                endpoint=str(endpoint),
                state="unavailable",
                detail="model_files_missing_path_or_root",
                fetched_at=fetched_at,
            )
        root_path = Path(raw_root).expanduser()
        if not root_path.is_absolute():
            # Opaque root identifier: cannot prove which filesystem root is
            # visible, so extra sources never count.
            return model_sources.RendererEvidence(
                backend_id=ENGINE_STABLE_DIFFUSION_CPP,
                endpoint=str(endpoint),
                state="unsupported",
                detail="opaque_model_root",
                fetched_at=fetched_at,
            )
        try:
            resolved_root = root_path.resolve()
        except OSError:
            return model_sources.RendererEvidence(
                backend_id=ENGINE_STABLE_DIFFUSION_CPP,
                endpoint=str(endpoint),
                state="unavailable",
                detail="model_root_unreadable",
                fetched_at=fetched_at,
            )
        if (
            approved_by_resolved
            and str(resolved_root) not in approved_by_resolved
        ):
            return model_sources.RendererEvidence(
                backend_id=ENGINE_STABLE_DIFFUSION_CPP,
                endpoint=str(endpoint),
                state="unsupported",
                detail="unapproved_model_root",
                fetched_at=fetched_at,
            )
        root_key = str(resolved_root)
        if root_key not in root_order:
            root_order.append(root_key)
        category = str(entry.get("category") or "").strip()
        if not category:
            relative = str(entry.get("relative_path") or "").replace("\\", "/")
            if not relative:
                candidate = Path(raw_path).expanduser()
                try:
                    candidate.relative_to(resolved_root)
                except (ValueError, OSError):
                    relative = raw_path.replace("\\", "/")
                else:
                    relative = candidate.relative_to(resolved_root).as_posix()
            parts = [part for part in relative.split("/") if part]
            if raw_path.startswith("/") and Path(raw_path).expanduser().is_absolute():
                parts = parts[1:] if parts and parts[0] == "" else parts
            if len(parts) < 2:
                continue
            category = parts[0]
        folders.setdefault(category, [])
    # Build category folders per root in discovered order, only for existing
    # categories on disk so visibility checks match the approved roots.
    for category in list(folders):
        ordered: list[str] = []
        for root_key in root_order:
            candidate = Path(root_key) / category
            try:
                if candidate.is_dir():
                    ordered.append(str(candidate.resolve()))
            except OSError:
                continue
        if ordered:
            folders[category] = ordered
        else:
            folders.pop(category, None)
    return model_sources.RendererEvidence(
        backend_id=ENGINE_STABLE_DIFFUSION_CPP,
        endpoint=str(endpoint),
        state="ok",
        folders={key: tuple(value) for key, value in folders.items()},
        detail=None,
        fetched_at=fetched_at,
    )


def evidence_from_roots(
    roots: Sequence[str | Path],
    *,
    endpoint: str,
    verified: bool = True,
) -> model_sources.RendererEvidence:
    fetched_at = time.time()
    if not verified:
        return model_sources.RendererEvidence(
            backend_id=ENGINE_STABLE_DIFFUSION_CPP,
            endpoint=str(endpoint),
            state="unavailable",
            detail="contract_unverified",
            fetched_at=fetched_at,
        )
    folders: dict[str, tuple[str, ...]] = {}
    for raw in roots:
        try:
            root = Path(raw).expanduser().resolve()
        except OSError:
            continue
        for category in model_sources.ROOT_CATEGORIES:
            candidate = root / category
            try:
                if not candidate.is_dir():
                    continue
                resolved = candidate.resolve()
            except OSError:
                continue
            existing = list(folders.get(category, ()))
            path = str(resolved)
            if path not in existing:
                existing.append(path)
            folders[category] = tuple(existing)
    return model_sources.RendererEvidence(
        backend_id=ENGINE_STABLE_DIFFUSION_CPP,
        endpoint=str(endpoint),
        state="ok",
        folders=folders,
        detail=None,
        fetched_at=fetched_at,
    )


async def renderer_evidence(
    *,
    settings: Mapping[str, str] | None = None,
    fresh: bool = False,
    require_sources: bool = True,
) -> model_sources.RendererEvidence | None:
    """Engine-neutral renderer evidence for stable-diffusion.cpp.

    An owned, pinned runtime is proven from its launch arguments and approved
    model roots.  A running or adopted server has no version field in
    capabilities, so its native contract is probed and its opaque model roots
    never make extra sources count.
    """
    if require_sources and not model_sources.has_extra_sources():
        return None
    values = dict(settings) if settings is not None else db.all_settings()
    status = runtime_status(settings=values)
    if (
        status.get("ownership") == "managed"
        and status.get("managed", {}).get("verified")
    ):
        roots = [
            config.MODELS_DIR,
            *(source.path for source in model_sources.list_sources()),
        ]
        return evidence_from_roots(
            roots,
            endpoint=config.SDCPP_URL,
            verified=True,
        )
    roots = [
        config.MODELS_DIR,
        *(source.path for source in model_sources.list_sources()),
    ]
    client = StableDiffusionCppClient()
    try:
        await client.capabilities(timeout=3.0)
        payload = await client.model_files(timeout=3.0)
        return evidence_from_model_files(
            payload,
            endpoint=config.SDCPP_URL,
            approved_roots=roots,
        )
    except Exception as exc:
        code = getattr(exc, "code", None) or exc.__class__.__name__
        state = "unsupported" if isinstance(exc, EngineContractError) else "unavailable"
        return model_sources.RendererEvidence(
            backend_id=ENGINE_STABLE_DIFFUSION_CPP,
            endpoint=config.SDCPP_URL,
            state=state,
            detail=str(code),
            fetched_at=time.time(),
        )
    finally:
        with contextlib.suppress(Exception):
            await client.close()


class StableDiffusionCppAdapter:
    """Engine adapter surface used by stack/job integration."""

    id = ENGINE_STABLE_DIFFUSION_CPP
    label = "stable-diffusion.cpp"

    def __init__(
        self,
        client: StableDiffusionCppClient | None = None,
        *,
        base_url: str | None = None,
    ) -> None:
        self.base_url = (base_url or config.SDCPP_URL).rstrip("/")
        self._client = client

    def client(self) -> StableDiffusionCppClient:
        if self._client is None:
            self._client = StableDiffusionCppClient(self.base_url)
        return self._client

    def profile_supported(self, profile: Any) -> bool:
        sidecar = getattr(profile, "sdcpp", None)
        return isinstance(sidecar, Mapping)

    async def capabilities(self) -> dict[str, Any]:
        return await self.client().capabilities(timeout=3.0)

    async def health_status(self) -> dict[str, Any]:
        try:
            payload = await self.client().capabilities(timeout=1.5)
        except EngineError as exc:
            return {"ok": False, "state": "error", "error": str(exc), "code": exc.code}
        return {
            "ok": True,
            "state": "running",
            "contract": API_CONTRACT,
            "capabilities": capability_summary(payload),
        }

    async def cancel(self, job_id: str) -> dict[str, Any]:
        return await self.client().cancel(job_id)

    async def free_memory(self) -> dict[str, Any]:
        return await self.client().free_memory()

    async def submit_job(
        self,
        profile: Any,
        job: Mapping[str, Any],
        *,
        input_data_urls: Sequence[str] = (),
    ) -> dict[str, Any]:
        kind, payload = request_for_job(profile, job, input_data_urls)
        return await self.client().submit(payload, kind)

    async def wait_job(
        self,
        job_id: str,
        *,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        return await self.client().wait(
            job_id,
            on_progress=on_progress,
            cancelled=cancelled,
        )

    async def decode_result(
        self,
        job: Mapping[str, Any],
        output_dir: Path,
    ) -> tuple[list[Path], dict[str, Any]]:
        return decode_media_result(job, output_dir)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()


async def probe_capabilities(
    base_url: str,
    *,
    api_key: str | None = None,
    timeout: float = 3.0,
) -> dict[str, Any]:
    client = StableDiffusionCppClient(base_url, timeout=timeout, api_key=api_key)
    try:
        payload = await client.capabilities(timeout=timeout)
        return capability_summary(payload)
    finally:
        await client.close()


def result_outputs(job: Mapping[str, Any]) -> list[EngineOutput]:
    """Describe outputs from a completed job without writing files."""
    result = job.get("result")
    if not isinstance(result, Mapping):
        return []
    if job.get("kind") == "img_gen":
        images = result.get("images") or []
        fmt = str(result.get("output_format") or "png").lower()
        suffix = ".jpg" if fmt in {"jpg", "jpeg"} else f".{fmt}"
        return [
            EngineOutput(f"image_{index}{suffix}", "image", _MIME_BY_FORMAT.get(fmt))
            for index, _ in enumerate(images)
            if isinstance(_, Mapping)
        ]
    fmt = str(result.get("output_format") or "webm").lower()
    return [EngineOutput(f"video.{fmt}", "video", _MIME_BY_FORMAT.get(fmt))]


__all__ = [
    "CLIENT_CONTRACT",
    "StableDiffusionCppAdapter",
    "StableDiffusionCppClient",
    "build_sdcpp_request",
    "capability_summary",
    "confirm_cancellation",
    "data_url_for_file",
    "decode_media_result",
    "evidence_from_model_files",
    "evidence_from_roots",
    "probe_capabilities",
    "renderer_evidence",
    "request_for_job",
    "resolve_lora_path",
    "result_outputs",
    "validate_capabilities",
]
