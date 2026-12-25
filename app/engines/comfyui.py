"""Behavior-preserving ComfyUI wrapper for the local engine layer."""

from __future__ import annotations

from typing import Any

from .. import config
from .base import ENGINE_COMFYUI, EngineError


class ComfyUIAdapter:
    """Thin adapter over the existing ComfyUI Backend/ComfyClient path."""

    id = ENGINE_COMFYUI
    label = "ComfyUI"

    def __init__(self, backend: Any = None) -> None:
        self.backend = backend

    def profile_supported(self, profile: Any) -> bool:
        engines = getattr(profile, "engines", None)
        if engines:
            return ENGINE_COMFYUI in engines
        # Manifests without an explicit engine list stay ComfyUI profiles.
        return getattr(profile, "sdcpp", None) is None or bool(
            getattr(profile, "workflow", None)
        )

    async def capabilities(self) -> dict[str, Any]:
        client = self.backend.client() if self.backend is not None else None
        if client is None:
            return {"engine": ENGINE_COMFYUI, "url": config.COMFY_URL}
        stats = await client.system_stats(timeout=3.0)
        return {
            "engine": ENGINE_COMFYUI,
            "url": getattr(self.backend, "url", config.COMFY_URL),
            "version": (stats.get("system") or {}).get("comfyui_version"),
            "devices": list(stats.get("devices") or []),
        }

    async def health_status(self) -> dict[str, Any]:
        try:
            payload = await self.capabilities()
        except Exception as exc:
            return {"ok": False, "state": "error", "error": str(exc)}
        return {"ok": True, "state": "running", **payload}

    async def cancel(self, job_id: str) -> dict[str, Any]:
        client = self.backend.client() if self.backend is not None else None
        if client is None:
            raise EngineError("ComfyUI is not configured.", code="unavailable")
        await client.interrupt()
        return {"confirmed": True, "job_id": job_id}

    async def free_memory(self) -> dict[str, Any]:
        client = self.backend.client() if self.backend is not None else None
        if client is None:
            raise EngineError("ComfyUI is not configured.", code="unavailable")
        outcome = await client.free_models()
        return {"ok": True, "outcome": outcome.outcome, "backend": ENGINE_COMFYUI}

    async def renderer_evidence(self) -> Any:
        return None


__all__ = ["ComfyUIAdapter"]
