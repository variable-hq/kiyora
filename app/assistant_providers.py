from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlsplit, urlunsplit

import httpx


class AssistantProviderError(RuntimeError):
    """The selected assistant provider could not satisfy a request."""


class AssistantProviderUnavailable(AssistantProviderError):
    """The provider is missing, unreachable, or not configured."""


class AssistantProviderUnsupported(AssistantProviderError):
    """The provider does not support the requested operation or capability."""


class AssistantProviderCancelled(AssistantProviderError):
    """The provider request was cancelled."""


@dataclass(frozen=True)
class ProviderCapabilities:
    chat_stream: bool = True
    rewrite: bool = True
    vision: bool = False
    tool_calls: bool = False
    repository_tools: bool = False
    session_context: bool = False
    local_lifecycle: bool = False

    def as_dict(self) -> dict[str, bool]:
        return {
            "chat_stream": self.chat_stream,
            "rewrite": self.rewrite,
            "vision": self.vision,
            "tool_calls": self.tool_calls,
            "repository_tools": self.repository_tools,
            "session_context": self.session_context,
            "local_lifecycle": self.local_lifecycle,
        }


@dataclass(frozen=True)
class ProviderModel:
    id: str
    name: str
    provider: str
    context_limit: int | None
    compact_at: int | None = None
    capabilities: ProviderCapabilities = field(default_factory=ProviderCapabilities)
    free: bool | None = None

    def __post_init__(self) -> None:
        if not self.id.strip() or not self.name.strip():
            raise ValueError("provider model id and name are required")
        if self.context_limit is not None and self.context_limit <= 0:
            raise ValueError("provider model context limit must be positive")
        if self.compact_at is not None and self.compact_at <= 0:
            raise ValueError("provider model compaction threshold must be positive")
        if (
            self.context_limit is not None
            and self.compact_at is not None
            and self.compact_at > self.context_limit
        ):
            raise ValueError("provider model compaction threshold exceeds context limit")

    def context(self, tokens: int | None = None) -> dict[str, int | str | None]:
        return {
            "model": self.id,
            "tokens": None if tokens is None else max(0, int(tokens)),
            "limit": self.context_limit,
            "compact_at": self.compact_at,
        }

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "provider": self.provider,
            "context": self.context_limit,
            "compact_at": self.compact_at,
            "capabilities": self.capabilities.as_dict(),
        }
        if self.free is not None:
            payload["free"] = self.free
        return payload


@dataclass(frozen=True)
class ProviderMessage:
    role: str
    content: str

    def __post_init__(self) -> None:
        if self.role not in {"system", "user", "assistant", "tool"}:
            raise ValueError(f"unsupported provider message role: {self.role}")


@dataclass(frozen=True, kw_only=True)
class ProviderRequest:
    prompt: str
    model: str
    request_id: str | None = None
    session_id: str | None = None
    history: tuple[ProviderMessage, ...] = ()
    system_prompt: str | None = None
    style: str | None = None
    image_payload: dict[str, Any] | None = None
    ui_state: dict[str, Any] = field(default_factory=dict)
    admin: bool = False
    workspace: bool = False
    agent: str | None = None
    ephemeral: bool = False

    def __post_init__(self) -> None:
        if not self.prompt.strip():
            raise ValueError("provider request prompt is required")
        if not self.model.strip():
            raise ValueError("provider request model is required")


@dataclass(frozen=True)
class ProviderStatus:
    available: bool
    reason: str | None = None
    model: str | None = None

    def as_dict(self) -> dict[str, bool | str | None]:
        return {
            "available": self.available,
            "reason": self.reason,
            "model": self.model,
        }


ProviderUse = Literal["chat", "enhance"]
DEFAULT_PROVIDER_ID = "qwen-local"


@dataclass(frozen=True, kw_only=True)
class ProviderSelection:
    use: ProviderUse
    provider: str | None = None
    model: str | None = None
    vision: bool = False
    admin: bool = False
    workspace: bool = False
    legacy_engine: str | None = None
    legacy_session_provider: str | None = None
    endpoint: str | None = None
    api_key_env: str | None = None

    def __post_init__(self) -> None:
        if self.use not in {"chat", "enhance"}:
            raise ValueError("provider selection use must be chat or enhance")
        if self.provider is not None and not self.provider.strip():
            raise ValueError("explicit provider id must not be blank")
        if self.model is not None and not self.model.strip():
            raise ValueError("explicit model id must not be blank")

    @property
    def provider_id(self) -> str:
        return self.provider or DEFAULT_PROVIDER_ID

    @property
    def is_explicit(self) -> bool:
        return self.provider is not None

    def public_info(self) -> dict[str, Any]:
        return {
            "use": self.use,
            "provider": self.provider_id,
            "model": self.model,
            "explicit": self.is_explicit,
            "vision": self.vision,
            "admin": self.admin,
            "workspace": self.workspace,
        }


@dataclass(frozen=True)
class ResolvedAssistantProvider:
    provider: AssistantProvider
    selection: ProviderSelection
    model: ProviderModel
    capabilities: ProviderCapabilities

    def public_info(self) -> dict[str, Any]:
        model_info = self.model.as_dict()
        model_info["capabilities"] = self.capabilities.as_dict()
        return {
            "selection": self.selection.public_info(),
            "provider": self.provider.provider_id,
            "model": model_info,
            "capabilities": self.capabilities.as_dict(),
        }


ProviderFactory = Callable[
    [ProviderSelection],
    "AssistantProvider | Awaitable[AssistantProvider]",
]


class ProviderResolver:
    """Resolve one already-parsed provider choice without fallback or persistence."""

    def __init__(
        self,
        factories: Mapping[str, ProviderFactory],
    ) -> None:
        self._factories = dict(factories)

    async def resolve(
        self,
        selection: ProviderSelection,
    ) -> ResolvedAssistantProvider:
        provider_id = (
            selection.provider
            if selection.is_explicit
            else DEFAULT_PROVIDER_ID
        )
        factory = self._factories.get(provider_id)
        if factory is None:
            raise AssistantProviderUnsupported(
                "selected assistant provider is not registered"
            )
        try:
            candidate = factory(selection)
            provider = await candidate if inspect.isawaitable(candidate) else candidate
        except Exception:
            raise AssistantProviderUnavailable(
                "selected assistant provider is unavailable"
            ) from None
        if not isinstance(provider, AssistantProvider):
            raise AssistantProviderUnavailable(
                "selected assistant provider is unavailable"
            )
        if provider.provider_id != provider_id:
            raise AssistantProviderUnavailable(
                "selected assistant provider returned an unexpected adapter"
            )
        model = self._select_model(provider, selection.model)
        capabilities = self._effective_capabilities(provider, model)
        self._check_capabilities(capabilities, selection)
        try:
            status = await provider.probe(model.id)
        except Exception:
            raise AssistantProviderUnavailable(
                "selected assistant provider is unavailable"
            ) from None
        if (
            not isinstance(status, ProviderStatus)
            or not status.available
            or status.model != model.id
        ):
            raise AssistantProviderUnavailable(
                "selected assistant provider is unavailable"
            )
        return ResolvedAssistantProvider(
            provider,
            selection,
            model,
            capabilities,
        )

    @staticmethod
    def _effective_capabilities(
        provider: AssistantProvider,
        model: ProviderModel,
    ) -> ProviderCapabilities:
        provider_caps = provider.capabilities
        model_caps = model.capabilities
        return ProviderCapabilities(
            chat_stream=provider_caps.chat_stream and model_caps.chat_stream,
            rewrite=provider_caps.rewrite and model_caps.rewrite,
            vision=provider_caps.vision and model_caps.vision,
            tool_calls=provider_caps.tool_calls and model_caps.tool_calls,
            repository_tools=(
                provider_caps.repository_tools and model_caps.repository_tools
            ),
            session_context=(
                provider_caps.session_context and model_caps.session_context
            ),
            local_lifecycle=(
                provider_caps.local_lifecycle and model_caps.local_lifecycle
            ),
        )

    @staticmethod
    def _select_model(
        provider: AssistantProvider,
        requested: str | None,
    ) -> ProviderModel:
        try:
            if requested is None:
                return provider.models[0]
            return provider.model_info(requested)
        except Exception:
            raise AssistantProviderUnavailable(
                "selected assistant model is unavailable"
            ) from None

    @staticmethod
    def _check_capabilities(
        capabilities: ProviderCapabilities,
        selection: ProviderSelection,
    ) -> None:
        if selection.use == "chat" and not capabilities.chat_stream:
            raise AssistantProviderUnsupported(
                "selected assistant provider does not support streamed chat"
            )
        if selection.use == "enhance" and not capabilities.rewrite:
            raise AssistantProviderUnsupported(
                "selected assistant provider does not support prompt rewrite"
            )
        if selection.vision and not capabilities.vision:
            raise AssistantProviderUnsupported(
                "selected assistant model does not support vision"
            )
        if (
            selection.admin or selection.workspace
        ) and not capabilities.repository_tools:
            raise AssistantProviderUnsupported(
                "selected assistant provider does not support this assistant mode"
            )


@dataclass
class _ActiveRequest:
    request_id: str
    cancelled: asyncio.Event = field(default_factory=asyncio.Event)
    response: httpx.Response | None = None
    task: asyncio.Task[None] | None = None
    terminal_committed: bool = False


class AssistantProvider(ABC):
    provider_id: str
    name: str

    def __init__(
        self,
        *,
        models: Sequence[ProviderModel],
        capabilities: ProviderCapabilities,
    ) -> None:
        self.capabilities = capabilities
        self._models = tuple(models)
        if not self._models:
            raise ValueError("provider models are required")
        if any(model.provider != self.provider_id for model in self._models):
            raise ValueError("all provider models must use the provider id")

    @property
    def models(self) -> tuple[ProviderModel, ...]:
        return self._models

    def model_info(self, model_id: str) -> ProviderModel:
        model = next((item for item in self._models if item.id == model_id), None)
        if model is None:
            raise AssistantProviderUnsupported(
                f"model is not available from {self.name}"
            )
        return model

    def public_info(self) -> dict[str, Any]:
        return {
            "id": self.provider_id,
            "name": self.name,
            "capabilities": self.capabilities.as_dict(),
            "models": [model.as_dict() for model in self._models],
        }

    @abstractmethod
    async def probe(self, model_id: str | None = None) -> ProviderStatus:
        pass

    @abstractmethod
    async def stream(self, request: ProviderRequest) -> AsyncIterator[dict[str, Any]]:
        pass

    @abstractmethod
    async def rewrite(self, request: ProviderRequest) -> str:
        pass

    @abstractmethod
    async def cancel(self, request_id: str) -> bool:
        pass

    async def unload(self) -> None:
        raise AssistantProviderUnsupported(
            f"{self.name} does not manage a local runtime"
        )

    async def reload(self) -> None:
        raise AssistantProviderUnsupported(
            f"{self.name} does not manage a local runtime"
        )

    async def aclose(self) -> None:
        return None


def _normalized_base_url(value: str) -> str:
    raw = (value or "").strip()
    if not raw:
        raise AssistantProviderUnavailable("assistant endpoint is not configured")
    parsed = urlsplit(raw)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise AssistantProviderUnavailable("assistant endpoint is invalid")
    try:
        port = parsed.port
    except ValueError as exc:
        raise AssistantProviderUnavailable("assistant endpoint is invalid") from exc
    host = parsed.hostname
    rendered_host = f"[{host}]" if ":" in host else host
    netloc = f"{rendered_host}:{port}" if port is not None else host
    path = parsed.path.rstrip("/")
    return urlunsplit((parsed.scheme, netloc, path, "", ""))


def _http_error_status(status_code: int) -> AssistantProviderError:
    if status_code in {401, 403}:
        return AssistantProviderUnavailable(
            "assistant provider authentication failed"
        )
    if status_code in {404, 405, 415, 422}:
        return AssistantProviderUnsupported(
            "assistant provider does not support this operation"
        )
    if status_code == 429:
        return AssistantProviderUnavailable(
            "assistant provider rate limit was reached"
        )
    if status_code >= 500:
        return AssistantProviderUnavailable(
            "assistant provider service is unavailable"
        )
    return AssistantProviderError(
        f"assistant provider rejected the request (HTTP {status_code})"
    )


def _safe_transport_error(exc: BaseException) -> AssistantProviderUnavailable:
    if isinstance(exc, httpx.TimeoutException):
        message = "assistant provider timed out"
    elif isinstance(exc, httpx.HTTPError):
        message = "assistant provider endpoint is unavailable"
    else:
        message = "assistant provider request failed"
    return AssistantProviderUnavailable(message)


class OpenAICompatibleProvider(AssistantProvider):
    """Adapter for the OpenAI-compatible chat-completions surface."""

    provider_id = "openai-compatible"
    name = "OpenAI-compatible endpoint"

    def __init__(
        self,
        *,
        base_url: str,
        models: Sequence[ProviderModel],
        api_key: str | None = None,
        capabilities: ProviderCapabilities | None = None,
        timeout: float = 120.0,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
        provider_id: str | None = None,
        name: str | None = None,
    ) -> None:
        self.provider_id = provider_id or type(self).provider_id
        self.name = name or type(self).name
        normalized_models = tuple(
            ProviderModel(
                id=model.id,
                name=model.name,
                provider=self.provider_id,
                context_limit=model.context_limit,
                compact_at=model.compact_at,
                capabilities=model.capabilities,
                free=model.free,
            )
            for model in models
        )
        super().__init__(
            models=normalized_models,
            capabilities=capabilities
            or ProviderCapabilities(
                chat_stream=True,
                rewrite=True,
                vision=False,
                tool_calls=False,
            ),
        )
        self.base_url = _normalized_base_url(base_url)
        self._api_key = (api_key or "").strip()
        self._timeout = timeout
        self._transport = transport
        self._client = client
        self._owns_client = client is None
        self._active: dict[str, _ActiveRequest] = {}

    def __repr__(self) -> str:
        return (
            f"<{type(self).__name__} id={self.provider_id!r} "
            f"name={self.name!r} api_key={'configured' if self._api_key else 'absent'}>"
        )

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _new_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=self._timeout,
            transport=self._transport,
            headers=self._headers(),
        )

    async def _client_for_request(
        self,
    ) -> tuple[httpx.AsyncClient, Callable[[], Awaitable[None]]]:
        if self._client is not None:
            async def no_close() -> None:
                return None

            return self._client, no_close
        client = self._new_client()
        return client, client.aclose

    def _register_request(self, request_id: str) -> _ActiveRequest:
        if request_id in self._active:
            raise AssistantProviderError("assistant provider request id is already active")
        active = _ActiveRequest(request_id)
        self._active[request_id] = active
        return active

    def _messages(
        self,
        request: ProviderRequest,
        model: ProviderModel,
        *,
        rewrite: bool = False,
    ) -> list[dict[str, Any]]:
        if request.image_payload and not model.capabilities.vision:
            raise AssistantProviderUnsupported(
                "selected assistant model does not accept images"
            )
        messages: list[dict[str, Any]] = []
        system_prompt = request.system_prompt
        if rewrite and not system_prompt:
            system_prompt = (
                "Rewrite the user's idea as one production-ready prompt for an "
                "image or video model. Return only the rewritten prompt."
            )
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.extend(
            {"role": item.role, "content": item.content}
            for item in request.history
        )
        prompt = request.prompt
        if request.style and request.style.strip():
            prompt += "\n\nStyle direction: " + request.style.strip()
        if request.image_payload:
            messages.append({
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": request.image_payload.get("data")},
                    },
                ],
            })
        else:
            messages.append({"role": "user", "content": prompt})
        return messages

    @staticmethod
    def _sse_payload(line: str) -> tuple[dict[str, Any] | None, bool]:
        if not line.startswith("data:"):
            return None, False
        raw = line.removeprefix("data:").strip()
        if not raw:
            return None, False
        if raw == "[DONE]":
            return None, True
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise AssistantProviderError(
                "assistant provider returned invalid streaming data"
            ) from exc
        if not isinstance(payload, dict):
            raise AssistantProviderError(
                "assistant provider returned invalid streaming data"
            )
        return payload, False

    async def probe(self, model_id: str | None = None) -> ProviderStatus:
        selected_model = self.model_info(model_id) if model_id else self.models[0]
        client, close = await self._client_for_request()
        try:
            try:
                response = await client.get(
                    f"{self.base_url}/models",
                    headers=self._headers(),
                )
                if not response.is_success:
                    raise _http_error_status(response.status_code)
                try:
                    payload = response.json()
                except (json.JSONDecodeError, UnicodeDecodeError):
                    return ProviderStatus(
                        available=False,
                        reason="assistant provider returned invalid model metadata",
                        model=selected_model.id,
                    )
                models = payload.get("data") if isinstance(payload, dict) else None
                ids = {
                    item.get("id")
                    for item in models
                    if isinstance(item, dict)
                } if isinstance(models, list) else set()
                if selected_model.id not in ids:
                    return ProviderStatus(
                        available=False,
                        reason="assistant model is not available from this endpoint",
                        model=selected_model.id,
                    )
                return ProviderStatus(available=True, model=selected_model.id)
            except AssistantProviderError as exc:
                return ProviderStatus(
                    available=False,
                    reason=str(exc),
                    model=selected_model.id,
                )
            except Exception as exc:
                error = _safe_transport_error(exc)
                return ProviderStatus(
                    available=False,
                    reason=str(error),
                    model=selected_model.id,
                )
        finally:
            await close()

    async def stream(self, request: ProviderRequest) -> AsyncIterator[dict[str, Any]]:
        model = self.model_info(request.model)
        if not self.capabilities.chat_stream:
            raise AssistantProviderUnsupported(
                f"{self.name} does not support streamed chat"
            )
        if (request.admin or request.workspace) and not (
            model.capabilities.repository_tools
            and self.capabilities.repository_tools
        ):
            raise AssistantProviderUnsupported(
                f"{self.name} does not support repository or admin mode"
            )
        body = {
            "model": request.model,
            "messages": self._messages(request, model),
            "stream": True,
        }
        request_id = request.request_id or f"provider-{id(request):x}"
        client, close = await self._client_for_request()
        try:
            active = self._register_request(request_id)
        except Exception:
            await close()
            raise
        try:
            yield {"type": "start", "request_id": request_id}
            if active.cancelled.is_set():
                yield {
                    "type": "stopped",
                    "session_id": request.session_id,
                    "request_id": request_id,
                }
                return
            yield {
                "type": "mode",
                "mode": "admin" if request.admin else "guide",
                "admin": request.admin,
                "model": request.model,
                "sandbox": None,
            }
            if active.cancelled.is_set():
                yield {
                    "type": "stopped",
                    "session_id": request.session_id,
                    "request_id": request_id,
                }
                return

            results: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

            async def produce() -> None:
                async def emit_terminal(item: dict[str, Any]) -> None:
                    active.terminal_committed = True
                    await results.put(item)

                try:
                    terminal = False
                    text_parts: list[str] = []
                    usage: Mapping[str, Any] = {}
                    async with client.stream(
                        "POST",
                        f"{self.base_url}/chat/completions",
                        headers=self._headers(),
                        json=body,
                    ) as response:
                        active.response = response
                        if active.cancelled.is_set():
                            return
                        if not response.is_success:
                            raise _http_error_status(response.status_code)
                        async for line in response.aiter_lines():
                            if active.cancelled.is_set():
                                return
                            payload, stream_done = self._sse_payload(line)
                            if stream_done:
                                terminal = True
                                break
                            if payload is None:
                                continue
                            if "error" in payload:
                                raise AssistantProviderError(
                                    "assistant provider returned a request error"
                                )
                            chunk_usage = payload.get("usage")
                            if isinstance(chunk_usage, Mapping):
                                usage = chunk_usage
                            choices = payload.get("choices")
                            if not isinstance(choices, list):
                                continue
                            for choice in choices:
                                if not isinstance(choice, Mapping):
                                    continue
                                delta = choice.get("delta")
                                if isinstance(delta, Mapping):
                                    text = delta.get("content")
                                    if isinstance(text, str) and text:
                                        text_parts.append(text)
                                        await results.put({
                                            "type": "delta",
                                            "text": text,
                                        })
                                if choice.get("finish_reason") is not None:
                                    terminal = True
                    if active.cancelled.is_set():
                        return
                    if not terminal:
                        await emit_terminal({
                            "type": "error",
                            "error": (
                                "assistant provider stream ended before a "
                                "completion signal"
                            ),
                        })
                        return
                    if not text_parts:
                        await emit_terminal({
                            "type": "error",
                            "error": "assistant provider returned no text",
                        })
                        return
                    prompt_tokens = usage.get("prompt_tokens")
                    if not isinstance(prompt_tokens, int):
                        prompt_tokens = usage.get("input_tokens")
                    token_count = (
                        prompt_tokens if isinstance(prompt_tokens, int) else None
                    )
                    await emit_terminal({
                        "type": "done",
                        "session_id": request.session_id,
                        "tokens": dict(usage) if usage else None,
                        "cost": 0.0,
                        "context": model.context(token_count),
                    })
                except asyncio.CancelledError:
                    raise
                except AssistantProviderError as exc:
                    await emit_terminal({"type": "error", "error": str(exc)})
                except Exception as exc:
                    error = _safe_transport_error(exc)
                    await emit_terminal({"type": "error", "error": str(error)})
                finally:
                    active.response = None

            active.task = asyncio.create_task(produce())
            active.task.add_done_callback(
                lambda _task: results.put_nowait(None)
            )
            try:
                while True:
                    item = await results.get()
                    if item is None:
                        break
                    if (
                        active.cancelled.is_set()
                        and item.get("type") in {"done", "error"}
                    ):
                        continue
                    yield item
            finally:
                if active.task is not None and not active.task.done():
                    active.task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await active.task
            if active.cancelled.is_set():
                yield {
                    "type": "stopped",
                    "session_id": request.session_id,
                    "request_id": request_id,
                }
            return
        finally:
            self._active.pop(request_id, None)
            active.response = None
            await close()

    async def rewrite(self, request: ProviderRequest) -> str:
        if not self.capabilities.rewrite:
            raise AssistantProviderUnsupported(
                f"{self.name} does not support one-shot rewrite"
            )
        model = self.model_info(request.model)
        if (request.admin or request.workspace) and not (
            model.capabilities.repository_tools
            and self.capabilities.repository_tools
        ):
            raise AssistantProviderUnsupported(
                f"{self.name} does not support repository or admin rewrite"
            )
        body = {
            "model": request.model,
            "messages": self._messages(request, model, rewrite=True),
            "stream": False,
        }
        request_id = request.request_id or f"provider-{id(request):x}"
        client, close = await self._client_for_request()
        try:
            active = self._register_request(request_id)
        except Exception:
            await close()
            raise
        try:
            try:
                async def perform() -> bytes:
                    if active.cancelled.is_set():
                        raise asyncio.CancelledError
                    async with client.stream(
                        "POST",
                        f"{self.base_url}/chat/completions",
                        headers=self._headers(),
                        json=body,
                    ) as response:
                        active.response = response
                        if active.cancelled.is_set():
                            raise asyncio.CancelledError
                        if not response.is_success:
                            raise _http_error_status(response.status_code)
                        return await response.aread()

                active.task = asyncio.create_task(perform())
                raw = await active.task
                if active.cancelled.is_set():
                    raise AssistantProviderCancelled(
                        "assistant provider rewrite was cancelled"
                    )
                try:
                    payload = json.loads(raw)
                except json.JSONDecodeError as exc:
                    raise AssistantProviderError(
                        "assistant provider returned invalid rewrite data"
                    ) from exc
                choices = payload.get("choices") if isinstance(payload, dict) else None
                if not isinstance(choices, list) or not choices:
                    raise AssistantProviderError(
                        "assistant provider returned no rewrite choices"
                    )
                message = choices[0].get("message") if isinstance(choices[0], dict) else None
                content = message.get("content") if isinstance(message, dict) else None
                if not isinstance(content, str) or not content.strip():
                    raise AssistantProviderError(
                        "assistant provider returned an empty rewrite"
                    )
                return content.strip()
            except asyncio.CancelledError as exc:
                if active.cancelled.is_set():
                    raise AssistantProviderCancelled(
                        "assistant provider rewrite was cancelled"
                    ) from exc
                raise
            except AssistantProviderError:
                raise
            except Exception as exc:
                if active.cancelled.is_set():
                    raise AssistantProviderCancelled(
                        "assistant provider rewrite was cancelled"
                    ) from exc
                raise _safe_transport_error(exc) from exc
        finally:
            self._active.pop(request_id, None)
            active.response = None
            await close()

    async def cancel(self, request_id: str) -> bool:
        active = self._active.get(request_id)
        if active is None:
            return False
        if active.terminal_committed:
            return False
        active.cancelled.set()
        task = active.task
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        response = active.response
        if response is not None:
            with contextlib.suppress(Exception):
                await response.aclose()
        return True

    async def aclose(self) -> None:
        for request_id in list(self._active):
            await self.cancel(request_id)
        if self._owns_client and self._client is not None:
            await self._client.aclose()


LifecycleHookResult = bool | None
LifecycleHook = Callable[
    [],
    Awaitable[LifecycleHookResult] | LifecycleHookResult,
]


@dataclass(frozen=True)
class LocalLLMLifecycle:
    unload: LifecycleHook | None = None
    reload: LifecycleHook | None = None

    @staticmethod
    async def _run(
        hook: LifecycleHook | None,
        operation: str,
    ) -> LifecycleHookResult:
        if hook is None:
            raise AssistantProviderUnsupported(
                f"local assistant {operation} hook is not configured"
            )
        result = hook()
        if inspect.isawaitable(result):
            return await result
        return result

    async def run_unload(self) -> LifecycleHookResult:
        return await self._run(self.unload, "unload")

    async def run_reload(self) -> LifecycleHookResult:
        return await self._run(self.reload, "reload")


class LocalQwenProvider(OpenAICompatibleProvider):
    provider_id = "qwen-local"
    name = "Qwen Local"

    def __init__(
        self,
        *,
        base_url: str,
        model: ProviderModel,
        lifecycle: LocalLLMLifecycle | None = None,
        **kwargs: Any,
    ) -> None:
        capabilities = model.capabilities
        local_lifecycle = lifecycle is not None and (
            lifecycle.unload is not None or lifecycle.reload is not None
        )
        capabilities = ProviderCapabilities(
            chat_stream=capabilities.chat_stream,
            rewrite=capabilities.rewrite,
            vision=capabilities.vision,
            tool_calls=capabilities.tool_calls,
            repository_tools=capabilities.repository_tools,
            session_context=capabilities.session_context,
            local_lifecycle=local_lifecycle,
        )
        normalized = ProviderModel(
            id=model.id,
            name=model.name,
            provider=self.provider_id,
            context_limit=model.context_limit,
            compact_at=model.compact_at,
            capabilities=capabilities,
            free=model.free,
        )
        super().__init__(
            base_url=base_url,
            models=(normalized,),
            capabilities=capabilities,
            provider_id=self.provider_id,
            name=self.name,
            **kwargs,
        )
        self.lifecycle = lifecycle or LocalLLMLifecycle()

    async def unload(self) -> bool | None:
        return await self.lifecycle.run_unload()

    async def reload(self) -> bool | None:
        return await self.lifecycle.run_reload()


class OpenCodeProvider(AssistantProvider):
    """Compatibility wrapper for the existing OpenCode ChatManager."""

    provider_id = "opencode"
    name = "OpenCode CLI"

    def __init__(
        self,
        manager: Any,
        *,
        models: Sequence[ProviderModel],
        available: Callable[[], bool],
    ) -> None:
        self._manager = manager
        self._available = available
        super().__init__(
            models=(
                ProviderModel(
                    id=model.id,
                    name=model.name,
                    provider=self.provider_id,
                    context_limit=model.context_limit,
                    compact_at=model.compact_at,
                    capabilities=model.capabilities,
                    free=model.free,
                )
                for model in models
            ),
            capabilities=ProviderCapabilities(
                chat_stream=True,
                rewrite=True,
                vision=True,
                tool_calls=True,
                repository_tools=True,
                session_context=True,
                local_lifecycle=False,
            ),
        )

    async def probe(self, model_id: str | None = None) -> ProviderStatus:
        model = self.model_info(model_id) if model_id else self.models[0]
        if not self._available():
            return ProviderStatus(
                available=False,
                reason="OpenCode CLI is not available",
            )
        return ProviderStatus(available=True, model=model.id)

    async def stream(self, request: ProviderRequest) -> AsyncIterator[dict[str, Any]]:
        self.model_info(request.model)
        async for event in self._manager.stream(
            message=request.prompt,
            session_id=request.session_id,
            admin=request.admin,
            image_payload=request.image_payload,
            ui_state=request.ui_state,
            model=request.model,
            request_id=request.request_id,
            agent=request.agent,
            ephemeral=request.ephemeral,
            workspace=request.workspace,
        ):
            yield event

    async def rewrite(self, request: ProviderRequest) -> str:
        self.model_info(request.model)
        return await self._manager.rewrite_prompt(
            request.prompt,
            request.style,
            model=request.model,
            request_id=request.request_id,
        )

    async def cancel(self, request_id: str) -> bool:
        return await self._manager.cancel(request_id)
