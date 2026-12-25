"""Shared local-engine protocol and result types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

ENGINE_COMFYUI = "comfyui"
ENGINE_STABLE_DIFFUSION_CPP = "stable_diffusion_cpp"


class EngineError(RuntimeError):
    """An engine request failed with a safe, structured error."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "engine_error",
        status_code: int | None = None,
        detail: Any = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.detail = detail


class EngineUnavailable(EngineError):
    pass


class EngineContractError(EngineError):
    """The server does not match the pinned API contract."""


@dataclass(frozen=True)
class EngineOutput:
    relative_path: str
    kind: str
    mime_type: str | None = None


@dataclass
class EngineJobResult:
    status: str
    job_id: str | None = None
    outputs: list[EngineOutput] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    result: dict[str, Any] | None = None


@runtime_checkable
class EngineAdapter(Protocol):
    id: str
    label: str

    async def capabilities(self) -> dict[str, Any]: ...

    async def health_status(self) -> dict[str, Any]: ...

    def profile_supported(self, profile: Any) -> bool: ...

    async def cancel(self, job_id: str) -> dict[str, Any]: ...

    async def free_memory(self) -> dict[str, Any]: ...

    async def renderer_evidence(self) -> Any: ...


__all__ = [
    "ENGINE_COMFYUI",
    "ENGINE_STABLE_DIFFUSION_CPP",
    "EngineAdapter",
    "EngineContractError",
    "EngineError",
    "EngineJobResult",
    "EngineOutput",
    "EngineUnavailable",
]
