from __future__ import annotations

import asyncio
import json
import mimetypes
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import httpx

from . import config


class ComfyError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None, detail: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.detail = detail


class ComfyFolderPathsUnsupported(ComfyError):
    """The renderer does not expose its internal model folder paths."""


class ComfyTargetedInterruptUnsupported(ComfyError):
    """The renderer predates prompt-scoped `/interrupt` support."""


#: ComfyUI added the optional `prompt_id` body to `/interrupt` in v0.3.57.
#: Older servers ignore the body and would interrupt whatever is running, so
#: stop falls back to not interrupting shared execution on those versions.
COMFY_TARGETED_INTERRUPT_MIN_VERSION = (0, 3, 57)


def _version_tuple(value: Any) -> tuple[int, ...]:
    parts: list[int] = []
    for piece in str(value or "").strip().lstrip("vV").split("."):
        match = re.match(r"\d+", piece)
        if not match:
            break
        parts.append(int(match.group()))
    return tuple(parts)


@dataclass(frozen=True)
class ComfyFreeResult:
    outcome: Literal["released", "unchanged", "unavailable"]
    accepted: bool
    vram_free_before: int | None
    vram_free_after: int | None
    freed_bytes: int | None
    warning: str | None = None


class ComfyClient:
    def __init__(
        self,
        base_url: str | None = None,
        timeout: float = 60.0,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.base_url = (base_url or config.COMFY_URL).rstrip("/")
        self._client = httpx.AsyncClient(
            base_url=self.base_url, timeout=timeout, headers=headers or {}
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def system_stats(self, *, timeout: float | None = None) -> dict[str, Any]:
        if timeout is None:
            response = await self._client.get("/system_stats")
        else:
            response = await self._client.get("/system_stats", timeout=timeout)
        if not response.is_success:
            raise ComfyError("ComfyUI is not responding", status_code=response.status_code)
        return response.json()

    async def object_info(self, *, timeout: float | None = None) -> dict[str, Any]:
        try:
            response = await (
                self._client.get("/object_info")
                if timeout is None
                else self._client.get("/object_info", timeout=timeout)
            )
        except httpx.HTTPError as exc:
            raise ComfyError(
                "ComfyUI node definitions are unavailable"
            ) from exc
        if not response.is_success:
            raise ComfyError(
                "ComfyUI node definitions are unavailable",
                status_code=response.status_code,
            )
        try:
            payload = response.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
            raise ComfyError(
                "ComfyUI returned invalid node definitions"
            ) from exc
        if not isinstance(payload, dict):
            raise ComfyError("ComfyUI returned invalid node definitions")
        return payload

    async def folder_paths(self, *, timeout: float | None = None) -> dict[str, Any]:
        """Return ComfyUI's internal model folder paths without touching the local FS."""
        try:
            response = await (
                self._client.get("/internal/folder_paths")
                if timeout is None
                else self._client.get("/internal/folder_paths", timeout=timeout)
            )
        except httpx.HTTPError as exc:
            raise ComfyError("ComfyUI folder paths are unavailable") from exc
        if response.status_code in {404, 405, 501}:
            raise ComfyFolderPathsUnsupported(
                "ComfyUI does not expose internal folder paths",
                status_code=response.status_code,
            )
        if not response.is_success:
            raise ComfyError(
                "ComfyUI folder paths are unavailable",
                status_code=response.status_code,
            )
        try:
            payload = response.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
            raise ComfyError("ComfyUI returned invalid folder paths") from exc
        if not isinstance(payload, dict):
            raise ComfyError("ComfyUI returned invalid folder paths")
        return payload

    async def upload_image(self, path: str | Path, name: str) -> str:
        """Put an input file in ComfyUI's input folder and return its name.

        Used for remote backends; local jobs copy into COMFY_INPUT_DIR instead.
        ComfyUI returns the stored name and an optional subfolder.
        """
        source = Path(path)
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        with source.open("rb") as handle:
            response = await self._client.post(
                "/upload/image",
                files={"image": (name, handle, mime)},
                data={"overwrite": "true", "type": "input"},
            )
        if not response.is_success:
            raise ComfyError(
                f"Could not upload input to ComfyUI ({response.status_code})",
                status_code=response.status_code,
                detail=response.text[:500],
            )
        data = response.json()
        stored = str(data.get("name") or name).strip()
        subfolder = str(data.get("subfolder") or "").strip()
        return f"{subfolder}/{stored}" if subfolder else stored

    async def submit(self, workflow: dict[str, Any], client_id: str) -> str:
        response = await self._client.post(
            "/prompt", json={"prompt": workflow, "client_id": client_id}
        )
        if not response.is_success:
            detail: Any
            try:
                detail = response.json()
            except Exception:
                detail = response.text
            raise ComfyError(
                f"ComfyUI rejected the workflow ({response.status_code})",
                status_code=response.status_code,
                detail=detail,
            )
        data = response.json()
        if data.get("node_errors"):
            raise ComfyError("ComfyUI reported node errors", detail=data["node_errors"])
        prompt_id = data.get("prompt_id")
        if not prompt_id:
            raise ComfyError("ComfyUI did not return a prompt_id", detail=data)
        return str(prompt_id)

    async def history(self, prompt_id: str) -> dict[str, Any]:
        response = await self._client.get(f"/history/{prompt_id}")
        if not response.is_success:
            return {}
        return response.json()

    async def queue(self, *, checked: bool = False) -> dict[str, Any]:
        response = await self._client.get("/queue")
        if not response.is_success and checked:
            raise ComfyError(
                "ComfyUI queue lookup failed",
                status_code=response.status_code,
                detail=response.text[:500],
            )
        if not response.is_success:
            return {}
        data = response.json()
        if checked and (
            not isinstance(data, dict)
            or not isinstance(data.get("queue_running"), list)
            or not isinstance(data.get("queue_pending"), list)
        ):
            raise ComfyError(
                "ComfyUI queue response was malformed",
                detail=data,
            )
        return data

    async def interrupt(self) -> None:
        await self._client.post("/interrupt")

    async def supports_targeted_interrupt(self) -> bool:
        """Whether ComfyUI is new enough to scope `/interrupt` to a prompt id."""
        try:
            stats = await self.system_stats(timeout=3.0)
        except Exception:
            return False
        system = stats.get("system") if isinstance(stats, dict) else None
        version = system.get("comfyui_version") if isinstance(system, dict) else None
        parsed = _version_tuple(version)
        if not parsed:
            return False
        padded = parsed + (0,) * max(0, 3 - len(parsed))
        return padded >= COMFY_TARGETED_INTERRUPT_MIN_VERSION

    async def interrupt_prompt(self, prompt_id: str) -> None:
        """Ask ComfyUI to interrupt one specific running prompt."""
        prompt_id = str(prompt_id or "").strip()
        if not prompt_id:
            raise ComfyError("A prompt id is required to interrupt a prompt")
        if not await self.supports_targeted_interrupt():
            raise ComfyTargetedInterruptUnsupported(
                "ComfyUI 0.3.57 or newer is required for prompt-scoped interrupt"
            )
        response = await self._client.post(
            "/interrupt", json={"prompt_id": prompt_id}
        )
        if not response.is_success:
            raise ComfyError(
                "ComfyUI did not accept the prompt interrupt",
                status_code=response.status_code,
                detail=response.text[:500],
            )

    async def free_models(
        self,
        *,
        deadline_s: float = 4.0,
        request_timeout_s: float = 1.0,
        poll_interval_s: float = 0.2,
        release_threshold_bytes: int = 128 * 1024 * 1024,
        cancelled: Callable[[], bool] | None = None,
    ) -> ComfyFreeResult:
        deadline = time.monotonic() + max(0.05, deadline_s)
        before = await self._vram_free(
            timeout_s=min(request_timeout_s, max(0.001, deadline - time.monotonic()))
        )
        if cancelled and cancelled():
            return ComfyFreeResult(
                outcome="unavailable",
                accepted=False,
                vram_free_before=before,
                vram_free_after=None,
                freed_bytes=None,
                warning="The job was cancelled before ComfyUI was asked to unload models.",
            )
        request_timeout = max(0.001, deadline - time.monotonic())
        try:
            async with asyncio.timeout(request_timeout):
                response = await self._client.post(
                    "/free",
                    json={"unload_models": True, "free_memory": True},
                    timeout=request_timeout,
                )
        except TimeoutError as exc:
            raise ComfyError("ComfyUI unload request timed out") from exc
        if not response.is_success:
            raise ComfyError(
                "ComfyUI did not accept the model unload request",
                status_code=response.status_code,
                detail=response.text[:500],
            )
        if before is None:
            return ComfyFreeResult(
                outcome="unavailable",
                accepted=True,
                vram_free_before=None,
                vram_free_after=None,
                freed_bytes=None,
                warning=(
                    "ComfyUI accepted the unload request, but VRAM telemetry "
                    "was unavailable; release could not be verified."
                ),
            )
        after: int | None = None
        after_at = 0.0
        while time.monotonic() < deadline:
            if cancelled and cancelled():
                return ComfyFreeResult(
                    outcome="unavailable",
                    accepted=True,
                    vram_free_before=before,
                    vram_free_after=None,
                    freed_bytes=None,
                    warning=(
                        "ComfyUI accepted the unload request; job cancellation "
                        "stopped release verification."
                    ),
                )
            remaining = deadline - time.monotonic()
            await asyncio.sleep(min(poll_interval_s, max(0.0, remaining)))
            reading = await self._vram_free(
                timeout_s=min(
                    request_timeout_s,
                    max(0.001, deadline - time.monotonic()),
                )
            )
            if reading is None:
                # ComfyUI may be busy unloading, and the last poll has almost
                # no time left; neither discards an earlier reading.
                continue
            after = reading
            after_at = time.monotonic()
            freed = max(0, after - before)
            if freed >= release_threshold_bytes:
                return ComfyFreeResult(
                    outcome="released",
                    accepted=True,
                    vram_free_before=before,
                    vram_free_after=after,
                    freed_bytes=freed,
                )
        # "Unchanged" needs a reading from the last poll cycle, not an early one
        # followed by failures.
        if after is None or deadline - after_at > request_timeout_s + poll_interval_s:
            return ComfyFreeResult(
                outcome="unavailable",
                accepted=True,
                vram_free_before=before,
                vram_free_after=None,
                freed_bytes=None,
                warning=(
                    "ComfyUI accepted the unload request, but VRAM release "
                    "could not be verified."
                ),
            )
        return ComfyFreeResult(
            outcome="unchanged",
            accepted=True,
            vram_free_before=before,
            vram_free_after=after,
            freed_bytes=max(0, after - before),
            warning=(
                "ComfyUI accepted the unload request, but no measurable VRAM "
                "release was observed; the runtime may already be cold or idle."
            ),
        )

    async def _vram_free(self, *, timeout_s: float) -> int | None:
        try:
            async with asyncio.timeout(timeout_s):
                stats = await self.system_stats(timeout=timeout_s)
            devices = stats.get("devices") or []
            if not devices:
                return None
            return int(devices[0]["vram_free"])
        except (
            ComfyError,
            httpx.HTTPError,
            KeyError,
            TimeoutError,
            TypeError,
            ValueError,
        ):
            return None

    async def remove_from_queue(
        self,
        prompt_ids: list[str],
        *,
        checked: bool = False,
    ) -> None:
        if not prompt_ids:
            return
        response = await self._client.post("/queue", json={"delete": prompt_ids})
        if checked and not response.is_success:
            raise ComfyError(
                "ComfyUI prompt removal failed",
                status_code=response.status_code,
                detail=response.text[:500],
            )

    async def view(self, filename: str, subfolder: str = "", type_: str = "output") -> bytes:
        response = await self._client.get(
            "/view", params={"filename": filename, "subfolder": subfolder, "type": type_}
        )
        if not response.is_success:
            raise ComfyError(
                f"Could not fetch output {filename}", status_code=response.status_code
            )
        return response.content
