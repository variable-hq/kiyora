# Assistant provider contract

`app/assistant_providers.py` is the provider boundary used by Kiyora Chat and
Enhance. With no explicit persisted provider, both routes resolve to keyless
Qwen Local; a stored `kira` engine or OpenCode session metadata does not change that
default.

## Public contract

- `AssistantProvider` exposes streamed chat, one-shot rewrite, cancellation,
  availability probing, model metadata and optional local unload/reload hooks.
- `ProviderRequest` is provider-neutral and retains the OpenCode-only fields
  (`admin`, `workspace`, `agent`, image payload and UI state) for compatibility.
- `ProviderModel` is the context contract: model id, display name, positive
  context limit, optional compaction threshold and `ProviderCapabilities`.
- `ProviderCapabilities` declares stream, rewrite, vision, tool-call, repository
  tool, session-context and local-lifecycle support. Callers must test a
  capability before requesting unsupported work.

## Adapters

- `LocalQwenProvider` targets an OpenAI-compatible llama.cpp/llama-server base
  URL. The URL includes the API prefix (normally `/v1`). It accepts optional
  unload/reload callbacks without owning service configuration.
- `OpenAICompatibleProvider` supports endpoint APIs compatible with OpenAI
  `/chat/completions`, streamed SSE and `/models`; endpoint probes and request
  failures never include response bodies, keys or credentials.
- `OpenCodeProvider` wraps the existing `ChatManager` through
  `ChatManager.as_provider()`. It preserves subprocess, sandbox, agent, session,
  image and cancellation behavior. `ChatManager` caches OpenCode's available
  chat models from `GET /api/model` (location-scoped to the Kiyora assets
  directory), with the built-in Flash pair as fallback; per-model limits and
  vision/tool capabilities gate the selector.

## Lifecycle and safety

Cancellation closes the tracked HTTP stream and emits a `stopped` event. Local
Qwen lifecycle callbacks are hooks only; this checkpoint does not start, stop or
reload a real service. A provider with no hook reports the operation as
unsupported.

API keys remain private to the adapter. V1 settings persist only an
environment-variable name, and the server resolves the value at use time.
Settings, probes and diagnostics expose configured/missing state, never the
value. Bearer credentials require HTTPS or loopback HTTP. HTTP errors are
mapped to bounded, secret-safe availability, configuration or unsupported
errors.

## Selection and browser wiring

- `ProviderResolver` uses one selected provider for Chat and one-shot Enhance.
  Explicit provider failures never fall back to another provider.
- Effective capabilities are the intersection of adapter and selected-model
  support. The browser disables unsupported Vision, Admin/Workspace and context
  controls from that result.
- Chat sessions and replayed history are provider-scoped. A mismatch clears the
  client session; replay requires a matching explicit provider scope.
- The Settings test stores the candidate provider configuration atomically,
  then probes the selected model. Invalid transport/credential combinations do
  not partially update settings.
- T015 owns local GPU lifecycle coordination. Its paired `manager` lease is
  consumed only for Qwen Local Chat/Enhance; provider routes do not call
  unload/reload directly.
