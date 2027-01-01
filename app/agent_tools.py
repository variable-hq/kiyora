"""Tools that let an agent drive Kiyora, independent of how they are served.

Both the MCP server (`kiyora mcp`) and Kira's typed actions use this one
definition. Every tool calls the Kiyora HTTP API, so validation, the single-GPU
queue, the paid budget ledger and the rating policy stay in one place; nothing
here touches the database or ComfyUI directly. Destructive and service-level
actions (delete, stop, restart, settings, uploads) are deliberately absent.
"""
from __future__ import annotations

import asyncio
import difflib
import inspect
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import PurePosixPath
from typing import Any

import httpx
from pydantic import TypeAdapter, validate_call

from . import color_palette, config

TERMINAL = frozenset({"succeeded", "failed", "cancelled", "interrupted"})
MAX_WAIT_S = 600
POLL_S = 2.0
FIRST_READ_S = 5.0
MIN_AGENT_POLICY = 1
TAKE_LIMIT = 8
ANCHOR_KEYS = (
    "prompt", "negative", "seed", "media", "job_id", "upload_id", "continue_from", "profile",
)


class AgentToolError(Exception):
    """A tool call that cannot be honoured; the message is safe to show the agent.

    `data` is the server's JSON error body when it sent one (for example the committed
    items and jobs of a partially queued request).
    """

    def __init__(self, message: str, data: Any = None, status: int | None = None) -> None:
        super().__init__(message)
        self.data = data
        self.status = status


@dataclass(frozen=True)
class Settings:
    url: str
    token: str = ""
    allow_paid: bool = False
    read_only: bool = False
    max_queue: int = 8
    max_wait_s: int = MAX_WAIT_S
    source: str = "mcp"
    # Prefix for output URLs in results; None follows `url`, "" keeps them relative.
    link_base: str | None = None
    # Per-client observation memory (shared across Kira turns via dataclasses.replace).
    observations: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)


def slim_job(job: dict[str, Any], base_url: str = "") -> dict[str, Any]:
    """The fields an agent needs from a job snapshot, with absolute output URLs and file paths."""
    outputs = []
    for output in job.get("outputs") or []:
        rel = str(output.get("path") or "")
        path = config.OUTPUT_DIR / rel if rel else None
        outputs.append({
            "kind": output.get("kind"),
            "url": f"{base_url}{output.get('url') or ''}",
            "file": str(path) if path is not None and path.is_file() else None,
            "download_name": output.get("download_name"),
        })
    maximum = int(job.get("progress_max") or 0)
    value = int(job.get("progress_value") or 0)
    return {
        "id": job.get("id"),
        "status": job.get("status"),
        "profile": job.get("profile"),
        "prompt": job.get("prompt"),
        "title": job.get("title"),
        "error": job.get("error"),
        "progress": round(value / maximum, 3) if maximum else None,
        "eta_s": job.get("eta_s"),
        "project_id": job.get("project_id"),
        "item_id": job.get("item_id"),
        "outputs": outputs,
    }


def slim_profile(profile: dict[str, Any]) -> dict[str, Any]:
    presets = {
        axis: {
            "default": spec.get("default"),
            "options": [o.get("value") for o in spec.get("options") or []],
        }
        for axis, spec in (profile.get("presets") or {}).items()
        if isinstance(spec, dict)
    }
    fields = [
        {"key": f.get("key"), "type": f.get("type"), "default": f.get("default")}
        for f in profile.get("fields") or []
        if isinstance(f, dict)
    ]
    return {
        "id": profile.get("id"),
        "name": profile.get("name"),
        "description": profile.get("description"),
        "kind": profile.get("kind"),
        "available": bool(profile.get("available")) and bool(profile.get("enabled", True)),
        "engines": list(profile.get("engines") or []),
        "requires_comfyui": bool(profile.get("requires_comfyui")),
        "requires_input": profile.get("requires_input"),
        "max_inputs": profile.get("max_inputs"),
        "supports_loras": profile.get("supports_loras"),
        "prompt_optional": profile.get("prompt_optional"),
        "paid": "local" not in (profile.get("modes") or ["local"]),
        "estimate_usd": profile.get("estimate_usd"),
        "presets": presets,
        "fields": fields,
    }


def slim_recipe(recipe: dict[str, Any]) -> dict[str, Any]:
    """A saved recipe's style fields, with long text bounded for agent prompts."""
    return {
        "id": recipe.get("id"),
        "name": recipe.get("name"),
        "description": recipe.get("description") or "",
        "profile": recipe.get("profile"),
        "style": str(recipe.get("style") or "")[:400],
        "style_negative": str(recipe.get("style_negative") or "")[:200],
        "has_starter_prompt": bool(str(recipe.get("prompt") or "").strip()),
    }


def slim_project(project: dict[str, Any], base_url: str = "") -> dict[str, Any]:
    settings = project.get("settings") or {}
    items = []
    for item in project.get("items") or []:
        takes = [slim_job(job, base_url) for job in (item.get("jobs") or [])[:TAKE_LIMIT]]
        items.append({
            "id": item.get("id"),
            "label": item.get("label"),
            "kind": item.get("kind"),
            "prompt": item.get("prompt"),
            "state": item.get("state"),
            "chosen_job_id": item.get("chosen_job_id"),
            "active_job_id": item.get("active_job_id"),
            "takes": takes,
        })
    anchor = project.get("anchor") or {}
    return {
        "id": project.get("id"),
        "name": project.get("name"),
        "kind": project.get("kind"),
        "template": project.get("template"),
        "stage": project.get("stage"),
        "anchor": {key: anchor[key] for key in ANCHOR_KEYS if key in anchor},
        "settings": {
            key: settings.get(key)
            for key in (
                "draft_profile", "produce_profile", "animate_profile",
                "continue_from", "description",
            )
        },
        "items": items,
    }


class AgentAPI:
    """Calls the Kiyora HTTP API and turns failures into tool errors."""

    def __init__(self, settings: Settings, http: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        headers = {"X-API-Token": settings.token} if settings.token else {}
        self.http = http or httpx.AsyncClient(
            base_url=settings.url, headers=headers, timeout=httpx.Timeout(30.0),
        )

    @property
    def base(self) -> str:
        link_base = self.settings.link_base
        return self.settings.url if link_base is None else link_base

    async def _require_policy_support(self) -> None:
        """Writes rely on the server to enforce this client's scope and queue limits, so
        refuse them against a server (an older KIYORA_MCP_URL) that would ignore the headers.

        Checked before every write, never cached: the configured URL can be restarted or
        rolled back under a long-lived client. Only an absent route or a lower version means
        "too old"; a rejected token or an unreachable server is reported as that, and any
        other failure as an inability to verify. All of them refuse the write."""
        try:
            queue = await self.call("GET", "/api/queue")
        except AgentToolError as exc:
            if exc.status != 404:
                if exc.status is None or exc.status == 401:
                    raise
                raise AgentToolError(
                    f"Could not verify that Kiyora enforces agent limits, so changes are "
                    f"refused: {exc}",
                    status=exc.status,
                ) from exc
            queue = None
        version = queue.get("agent_policy") if isinstance(queue, dict) else None
        if not isinstance(version, int) or version < MIN_AGENT_POLICY:
            raise AgentToolError(
                f"The Kiyora server at {self.settings.url} is too old to enforce agent limits "
                "(paid scope and queue size), so changes are refused. Update it or point "
                "KIYORA_MCP_URL at a current server."
            )

    async def call(self, method: str, path: str, *, json: Any = None, params: Any = None) -> Any:
        if method.upper() != "GET":
            await self._require_policy_support()
        try:
            response = await self.http.request(
                method, path, json=json, params=params, headers=self._policy_headers(),
            )
        except httpx.ConnectError as exc:
            raise AgentToolError(
                f"Kiyora is not reachable at {self.settings.url}. Start it with `kiyora start`."
            ) from exc
        except httpx.HTTPError as exc:
            raise AgentToolError(f"Kiyora request failed: {exc}") from exc
        if response.status_code == 401:
            raise AgentToolError(
                "Kiyora rejected the token. Set KIYORA_MCP_TOKEN to the UI token.", status=401,
            )
        if response.status_code >= 400:
            try:
                body = response.json()
                detail = body.get("detail", response.text)
            except (ValueError, AttributeError):
                body, detail = None, response.text
            raise AgentToolError(
                f"Kiyora refused the request ({response.status_code}): {detail}",
                data=body, status=response.status_code,
            )
        return response.json()

    def _policy_headers(self) -> dict[str, str]:
        """The limits the server enforces on the real execution target and queue, so they
        hold for every path (revise defaults, Studio profiles) rather than only for the
        profile a tool was asked for."""
        headers = {"X-Kiyora-Agent-Queue-Limit": str(self.settings.max_queue)}
        if not self.settings.allow_paid:
            headers["X-Kiyora-Agent-Scope"] = "local"
        return headers

    async def job(self, job_id: str) -> dict[str, Any]:
        return await self.call("GET", f"/api/jobs/{job_id}")

    def deadline(self, wait_seconds: float) -> float:
        """A wall-clock deadline for one tool call's whole wait budget."""
        return time.monotonic() + min(max(wait_seconds, 0), self.settings.max_wait_s)

    async def wait(
        self,
        job_id: str,
        timeout_s: float,
        *,
        deadline: float | None = None,
        known: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Poll until the job is terminal or the deadline passes, then return the last known
        state. Status reads count against the deadline too, not just the sleeps. With no
        known state, the first read gets the whole remaining budget; a zero budget means
        "one snapshot" and is bounded by FIRST_READ_S."""
        deadline = self.deadline(timeout_s) if deadline is None else deadline
        job = known
        while True:
            remaining = deadline - time.monotonic()
            if job is not None and (job.get("status") in TERMINAL or remaining <= 0):
                return job
            budget = remaining if remaining > 0 else FIRST_READ_S
            try:
                job = await asyncio.wait_for(self.job(job_id), timeout=budget)
            except TimeoutError:
                if job is None:
                    raise AgentToolError(
                        f"Job {job_id}: reading its status timed out after {budget:g}s, "
                        "so no state was read."
                    ) from None
                return job
            if job.get("status") in TERMINAL:
                return job
            await asyncio.sleep(min(POLL_S, max(deadline - time.monotonic(), 0)))

    async def finish(
        self, job: dict[str, Any], wait_seconds: int, *, deadline: float | None = None,
    ) -> dict[str, Any]:
        """The accepted job, optionally watched. A failure to watch is reported on the result,
        never as a failed enqueue, so the caller keeps the id and does not resubmit."""
        accepted = slim_job(job, self.base)
        if wait_seconds <= 0 or job.get("status") in TERMINAL:
            return accepted
        try:
            latest = await self.wait(str(job["id"]), wait_seconds, deadline=deadline, known=job)
        except AgentToolError as exc:
            return {
                **accepted,
                "warning": (
                    f"Job {accepted['id']} was accepted, but its status could not be read "
                    f"({exc}). Do not resubmit; check it with kiyora_get_job."
                ),
            }
        return slim_job(latest, self.base)

    async def output_bytes(self, job: dict[str, Any], index: int) -> tuple[bytes, str]:
        outputs = job.get("outputs") or []
        if not 0 <= index < len(outputs):
            raise AgentToolError(f"Job has {len(outputs)} output(s); index {index} is out of range.")
        output = outputs[index]
        if output.get("kind") != "image":
            raise AgentToolError(
                f"Output {index} is a {output.get('kind')}; open its file or URL instead."
            )
        response = await self.http.get(output["url"])
        if response.status_code >= 400:
            raise AgentToolError(f"Could not read the output ({response.status_code}).")
        return response.content, str(output.get("path") or "")


@dataclass(frozen=True)
class AgentTool:
    """One tool's immutable definition.

    `run` takes the `AgentAPI` it should use as its first argument. The public
    signature (and so the schema and validation) leaves that argument out, so the
    same definition serves discovery, MCP and Kira without a live client.
    """

    name: str
    description: str
    run: Callable[..., Awaitable[Any]]
    writes: bool
    kira: bool

    @cached_property
    def signature(self) -> inspect.Signature:
        # Resolved once here: a host reading `__signature__` does not evaluate strings.
        sig = inspect.signature(self.run, eval_str=True)
        return sig.replace(parameters=list(sig.parameters.values())[1:])

    @cached_property
    def annotations(self) -> dict[str, Any]:
        sig = self.signature
        hints = {
            name: p.annotation for name, p in sig.parameters.items()
            if p.annotation is not inspect.Parameter.empty
        }
        return {**hints, "return": sig.return_annotation}

    def _public(self, func: Callable[..., Any]) -> Callable[..., Any]:
        func.__signature__ = self.signature  # type: ignore[attr-defined]
        func.__annotations__ = self.annotations
        return func

    @cached_property
    def input_schema(self) -> dict[str, Any]:
        return TypeAdapter(self._public(lambda: None)).json_schema()

    @cached_property
    def _validated(self) -> Callable[..., Awaitable[tuple[tuple[Any, ...], dict[str, Any]]]]:
        async def arguments(*args: Any, **kwargs: Any) -> tuple[tuple[Any, ...], dict[str, Any]]:
            return args, kwargs

        return validate_call(self._public(arguments))

    def bind(self, api: AgentAPI) -> Callable[..., Awaitable[Any]]:
        """The tool as a plain async callable over one client, for a host that validates itself."""

        async def call(*args: Any, **kwargs: Any) -> Any:
            return await self.run(api, *args, **kwargs)

        call.__name__ = self.name
        call.__doc__ = self.description
        return self._public(call)

    async def invoke(self, api: AgentAPI, arguments: dict[str, Any]) -> Any:
        """Validate `arguments` (raises pydantic's ValidationError) and run the tool."""
        args, kwargs = await self._validated(**arguments)
        return await self.run(api, *args, **kwargs)


_REGISTRY: dict[str, AgentTool] = {}


def _tool(*, writes: bool = False, kira: bool = True):
    """Register a module-level tool. `kira` marks the tools offered to Kira, whose
    stack tools already cover status."""

    def register(func: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
        _REGISTRY[func.__name__] = AgentTool(
            func.__name__, inspect.getdoc(func) or "", func, writes, kira,
        )
        return func

    return register


def tools(settings: Settings, *, kira: bool = False) -> list[AgentTool]:
    """The tool definitions a host exposes; writing tools are left out in read-only mode."""
    return [
        t for t in _REGISTRY.values()
        if not (t.writes and settings.read_only) and (t.kira or not kira)
    ]


def get_tool(name: str) -> AgentTool:
    try:
        return _REGISTRY[name]
    except KeyError:
        raise AgentToolError(f"Unknown tool: {name}") from None


@_tool(kira=False)
async def kiyora_status(api: AgentAPI) -> dict[str, Any]:
    """Report whether Kiyora, ComfyUI and the prompt LLM are ready, and the queue depth."""
    health = await api.call("GET", "/api/health")
    queue = await api.call("GET", "/api/queue")
    return {
        "app": health.get("app"),
        "version": health.get("version"),
        "engine": health.get("engine"),
        "engines": health.get("engines") or {},
        "comfy": {k: (health.get("comfy") or {}).get(k) for k in ("state", "ok")},
        "stable_diffusion_cpp": {
            k: (health.get("stable_diffusion_cpp") or {}).get(k)
            for k in ("state", "ok", "contract", "capabilities")
        },
        "llm": {k: (health.get("llm") or {}).get(k) for k in ("state", "ok")},
        "queued": queue.get("queued"),
        "running": queue.get("running"),
        "queue_limit_for_agents": api.settings.max_queue,
        "paid_enabled_for_agents": api.settings.allow_paid,
        "read_only": api.settings.read_only,
    }


@_tool()
async def kiyora_list_profiles(
    api: AgentAPI, kind: str | None = None, include_unavailable: bool = False,
) -> dict[str, Any]:
    """List workflow profiles (models) with their presets, fields and input limits.

    kind filters by image, video or utility. Profiles whose models are missing are
    hidden unless include_unavailable is true.
    """
    data = await api.call("GET", "/api/profiles")
    profiles = [slim_profile(p) for p in data.get("profiles", [])]
    if api.settings.allow_paid:
        paid = await api.call("GET", "/api/profiles", params={"mode": "paid"})
        known = {p["id"] for p in profiles}
        profiles += [
            slim_profile(p) for p in paid.get("profiles", []) if p.get("id") not in known
        ]
    if kind:
        profiles = [p for p in profiles if p["kind"] == kind]
    if not include_unavailable:
        profiles = [p for p in profiles if p["available"]]
    return {"profiles": profiles}


def _normalize_model_path(value: str) -> str:
    text = value.strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text


def _validate_model_filename(value: str) -> str:
    normalized = _normalize_model_path(value)
    parts = normalized.split("/")
    if (
        not normalized
        or normalized.startswith("/")
        or any(part in {"", ".", ".."} for part in parts)
    ):
        raise AgentToolError("filename must be a plain relative filename.")
    return normalized


def _availability_from_inventory(inventory: dict[str, Any]) -> dict[str, dict[str, Any]]:
    snapshot: dict[str, dict[str, Any]] = {}
    for item in inventory.get("profiles") or []:
        if not isinstance(item, dict):
            continue
        profile_id = str(item.get("id") or "")
        if not profile_id:
            continue
        snapshot[profile_id] = {
            "name": item.get("name"),
            "available": bool(item.get("available")),
        }
    return snapshot


def _observe_availability(api: AgentAPI, inventory: dict[str, Any]) -> dict[str, dict[str, Any]]:
    snapshot = _availability_from_inventory(inventory)
    api.settings.observations["profile_availability"] = snapshot
    return snapshot


async def _fetch_inventory(api: AgentAPI, *, observe: bool = True) -> dict[str, Any]:
    data = await api.call("GET", "/api/models/inventory")
    if observe:
        _observe_availability(api, data)
    return data


@_tool()
async def kiyora_models_status(api: AgentAPI) -> dict[str, Any]:
    """Show the configured models folder, reported folders, missing profile models, warnings, bounded inventory and recent failed model operations. Read-only."""
    data = await _fetch_inventory(api)
    root = data.get("models_root") or {}
    folders = data.get("folders") or []
    profiles = data.get("profiles") or []
    files = data.get("files") or []
    near_misses = data.get("near_misses") or []
    warnings = data.get("warnings") or []
    operations = data.get("operations") or []
    limits = data.get("limits") or {}
    shown_files = files[:100]
    shown_near_misses = near_misses[:20]
    shown_warnings = warnings[:50]
    return {
        "models_root": {
            key: root.get(key) for key in ("path", "exists", "writable", "source")
        },
        "folders": [
            {
                key: folder.get(key)
                for key in (
                    "name",
                    "path",
                    "sources",
                    "authority",
                    "exists",
                    "writable",
                    "file_count",
                    "truncated",
                )
            }
            for folder in folders
        ],
        "missing_profiles": [
            {
                "profile_id": profile.get("id"),
                "paths": list(profile.get("missing_models") or []),
            }
            for profile in profiles
            if profile.get("missing_models")
        ],
        "warnings": [
            {key: warning.get(key) for key in ("code", "message", "path")}
            for warning in shown_warnings
        ],
        "inventory": {
            "file_count": len(files),
            "files": [
                {
                    key: item.get(key)
                    for key in (
                        "relative_path",
                        "size_bytes",
                        "referenced_by",
                        "orphan",
                        "partial",
                        "broken_symlink",
                    )
                }
                for item in shown_files
            ],
            "near_misses": [dict(item) for item in shown_near_misses],
            "truncated": bool(limits.get("truncated"))
            or len(files) > len(shown_files)
            or len(near_misses) > len(shown_near_misses)
            or len(warnings) > len(shown_warnings),
        },
        "operations": [
            {
                key: operation.get(key)
                for key in (
                    "operation_id",
                    "kind",
                    "variant_id",
                    "state",
                    "action",
                    "error_code",
                    "error_message",
                )
            }
            for operation in operations[:10]
        ],
    }


@_tool()
async def kiyora_model_requirements(
    api: AgentAPI,
    profile: str | None = None,
    filename: str | None = None,
) -> dict[str, Any]:
    """Report a profile's required and missing model paths, or the profiles that reference a filename. Provide at least one of profile or filename. Read-only."""
    profile_name = (profile or "").strip() or None
    filename_value = (filename or "").strip() or None
    if profile_name is None and filename_value is None:
        raise AgentToolError("Provide profile or filename.")
    if filename_value is not None:
        filename_value = _validate_model_filename(filename_value)
    data = await _fetch_inventory(api)
    profiles = [
        item for item in data.get("profiles") or [] if isinstance(item, dict)
    ]
    result: dict[str, Any] = {}
    if profile_name is not None:
        found = next(
            (item for item in profiles if item.get("id") == profile_name),
            None,
        )
        if found is None:
            raise AgentToolError(f"Unknown profile: {profile_name}")
        result["profile"] = {
            "id": found.get("id"),
            "name": found.get("name"),
            "kind": found.get("kind"),
            "available": bool(found.get("available")),
            "requires_models": list(found.get("requires_models") or []),
            "missing_models": list(found.get("missing_models") or []),
        }
        result["requires_models"] = list(found.get("requires_models") or [])
        result["missing_models"] = list(found.get("missing_models") or [])
    if filename_value is not None:
        wanted_name = PurePosixPath(filename_value).name.lower()
        files = [
            item
            for item in data.get("files") or []
            if isinstance(item, dict)
            and (
                _normalize_model_path(str(item.get("relative_path") or ""))
                == filename_value
                or str(item.get("name") or "").lower() == wanted_name
            )
        ]
        matching_profiles = []
        missing_paths: list[str] = []
        for item in profiles:
            requires = [
                str(requirement) for requirement in item.get("requires_models") or []
            ]
            hits = [
                requirement
                for requirement in requires
                if _normalize_model_path(requirement) == filename_value
                or PurePosixPath(_normalize_model_path(requirement)).name.lower()
                == wanted_name
            ]
            if not hits:
                continue
            missing = [
                path for path in item.get("missing_models") or [] if path in hits
            ]
            matching_profiles.append({
                "profile_id": item.get("id"),
                "name": item.get("name"),
                "available": bool(item.get("available")),
                "requires_models": requires,
                "missing_models": list(item.get("missing_models") or []),
            })
            missing_paths.extend(missing)
        result["filename"] = filename_value
        result["files"] = [
            {
                key: item.get(key)
                for key in (
                    "relative_path",
                    "folder",
                    "name",
                    "size_bytes",
                    "referenced_by",
                    "orphan",
                    "partial",
                    "broken_symlink",
                )
            }
            for item in files[:20]
        ]
        result["profiles"] = matching_profiles[:20]
        result["missing_paths"] = sorted(set(missing_paths))
    return result


@_tool()
async def kiyora_find_model_file(api: AgentAPI, query: str) -> dict[str, Any]:
    """Fuzzy-match model files and near-misses by filename or relative path; returns up to 20 candidates with references and a move/rename/symlink suggestion when relevant. Read-only."""
    text = query.strip()
    if not text:
        raise AgentToolError("query must not be empty.")
    if len(text) > 300:
        raise AgentToolError("query is too long.")
    data = await _fetch_inventory(api)
    files = [item for item in data.get("files") or [] if isinstance(item, dict)]
    near_misses = [
        item for item in data.get("near_misses") or [] if isinstance(item, dict)
    ]
    suggestions_by_found: dict[str, str] = {}
    for item in near_misses:
        found = str(item.get("found") or "")
        suggestion = str(item.get("suggestion") or "")
        if found and suggestion and found not in suggestions_by_found:
            suggestions_by_found[found] = suggestion
    lowered = text.lower()
    candidates: list[tuple[float, int, str, dict[str, Any]]] = []
    for item in files:
        name = str(item.get("name") or "").lower()
        relative = str(item.get("relative_path") or "").lower()
        if not name and not relative:
            continue
        ratio = max(
            difflib.SequenceMatcher(None, lowered, name).ratio(),
            difflib.SequenceMatcher(None, lowered, relative).ratio(),
        )
        if lowered in name or lowered in relative or name in lowered:
            ratio = max(ratio, 0.9)
        if ratio < 0.35:
            continue
        suggestion = suggestions_by_found.get(str(item.get("relative_path") or ""))
        if suggestion is None:
            if item.get("broken_symlink"):
                suggestion = "Broken symlink; replace or remove it."
            elif item.get("partial"):
                suggestion = "Partial download file; do not use it."
            elif item.get("orphan"):
                suggestion = (
                    "Not referenced by a profile; check the expected filename and folder."
                )
        candidate = {
            "kind": "file",
            "relative_path": item.get("relative_path"),
            "folder": item.get("folder"),
            "name": item.get("name"),
            "size_bytes": item.get("size_bytes"),
            "referenced_by": list(item.get("referenced_by") or [])[:20],
            "orphan": bool(item.get("orphan")),
            "partial": bool(item.get("partial")),
            "broken_symlink": bool(item.get("broken_symlink")),
        }
        if suggestion:
            candidate["suggestion"] = suggestion
        candidates.append((ratio, 0, str(item.get("relative_path") or ""), candidate))
    for item in near_misses:
        expected = str(item.get("expected") or "")
        found = str(item.get("found") or "")
        haystack = f"{expected} {found}".lower()
        ratio = max(
            difflib.SequenceMatcher(None, lowered, expected.lower()).ratio(),
            difflib.SequenceMatcher(None, lowered, found.lower()).ratio(),
        )
        if (
            lowered in haystack
            or expected.lower() in lowered
            or found.lower() in lowered
        ):
            ratio = max(ratio, 0.9)
        if ratio < 0.35:
            continue
        candidate = {
            "kind": "near_miss",
            "relative_path": found,
            "expected": expected,
            "found": found,
            "reason": item.get("reason"),
            "suggestion": item.get("suggestion"),
        }
        match = next(
            (file for file in files if file.get("relative_path") == found),
            None,
        )
        candidate["referenced_by"] = (
            list(match.get("referenced_by") or [])[:20] if match else []
        )
        candidates.append((ratio, 1, found, candidate))
    candidates.sort(key=lambda entry: (-entry[0], entry[1], entry[2]))
    selected = [entry[3] for entry in candidates[:20]]
    return {
        "query": text,
        "candidates": selected,
        "truncated": len(candidates) > len(selected),
    }


@_tool(writes=True)
async def kiyora_reload_profiles(api: AgentAPI) -> dict[str, Any]:
    """Reload workflow profiles and compare model availability with the last observed snapshot; also reports currently available profiles. Only refreshes in-memory profile state; it does not download, move or write model files."""
    before = await _fetch_inventory(api, observe=False)
    previous_snapshot = api.settings.observations.get("profile_availability")
    baseline = (
        dict(previous_snapshot)
        if isinstance(previous_snapshot, dict) and previous_snapshot
        else _availability_from_inventory(before)
    )
    await api.call("POST", "/api/profiles/reload")
    after = await _fetch_inventory(api)
    after_profiles = [
        item
        for item in after.get("profiles") or []
        if isinstance(item, dict) and item.get("id")
    ]
    newly_available = []
    available_profiles = []
    remaining_missing = []
    for item in after_profiles:
        profile_id = str(item.get("id"))
        previous = baseline.get(profile_id) or {}
        if item.get("available"):
            entry = {"profile_id": profile_id, "name": item.get("name")}
            available_profiles.append(entry)
            if not previous.get("available"):
                newly_available.append(entry)
        missing = list(item.get("missing_models") or [])
        if missing:
            remaining_missing.append({
                "profile_id": profile_id,
                "paths": missing,
            })
    return {
        "reloaded": True,
        "newly_available": newly_available,
        "available_profiles": available_profiles,
        "remaining_missing": remaining_missing,
    }


@_tool()
async def kiyora_list_jobs(
    api: AgentAPI, status: str | None = None, limit: int = 20,
) -> dict[str, Any]:
    """List recent jobs, newest first. status may be queued, running, succeeded, failed or cancelled."""
    params: dict[str, Any] = {"limit": min(max(limit, 1), 50)}
    if status:
        params["status"] = status
    data = await api.call("GET", "/api/jobs", params=params)
    return {
        "total": data.get("total"),
        "jobs": [slim_job(job, api.base) for job in data.get("jobs", [])],
    }


@_tool()
async def kiyora_get_job(api: AgentAPI, job_id: str) -> dict[str, Any]:
    """Get one job's status, progress, error and output paths."""
    return slim_job(await api.job(job_id), api.base)


@_tool()
async def kiyora_wait_for_job(
    api: AgentAPI, job_id: str, timeout_seconds: int = 120,
) -> dict[str, Any]:
    """Wait until a job finishes or the timeout (capped by the server) passes, then return its state."""
    return slim_job(await api.wait(job_id, timeout_seconds), api.base)


@_tool()
async def kiyora_studio_templates(api: AgentAPI) -> dict[str, Any]:
    """List Studio starter templates (id, name, media kind, item labels)."""
    data = await api.call("GET", "/api/studio/templates")
    return {"templates": [
        {
            "id": t.get("id"),
            "name": t.get("name"),
            "kind": t.get("kind"),
            "description": t.get("description"),
            "items": [i.get("label") for i in t.get("items") or []],
            "draft_prompt": t.get("draft_prompt"),
        }
        for t in data.get("templates", [])
    ]}


@_tool()
async def kiyora_studio_list_projects(api: AgentAPI) -> dict[str, Any]:
    """List Studio projects with their stage (draft, locked, producing) and media kind."""
    data = await api.call("GET", "/api/studio/projects")
    projects = data.get("projects", data) if isinstance(data, dict) else data
    return {"projects": [
        {key: p.get(key) for key in ("id", "name", "kind", "template", "stage", "updated_at")}
        for p in projects
    ]}


@_tool()
async def kiyora_studio_get_project(api: AgentAPI, project_id: str) -> dict[str, Any]:
    """Get a Studio project: locked direction, settings, board items and their takes."""
    return slim_project(await api.call("GET", f"/api/studio/projects/{project_id}"), api.base)


@_tool(writes=True)
async def kiyora_generate(
    api: AgentAPI,
    profile: str,
    prompt: str,
    negative: str = "",
    presets: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    input_ids: list[str] | None = None,
    wait_seconds: int = 0,
) -> dict[str, Any]:
    """Queue one generation job.

    presets picks values from the profile's preset axes (for example
    {"quality": "draft", "aspect": "16:9"}); params sets profile fields such as seed.
    input_ids are upload ids for edit profiles (see kiyora_use_output_as_input).
    With wait_seconds > 0 the call waits that long for the result (capped by the server).
    """
    job = await api.call("POST", "/api/jobs", json={
        "profile": profile,
        "prompt": prompt,
        "negative": negative,
        "presets": presets or {},
        "params": params or {},
        "inputs": input_ids or [],
        "input_id": (input_ids or [None])[0],
        "source": api.settings.source,
    })
    return await api.finish(job, wait_seconds)


@_tool(writes=True)
async def kiyora_revise_job(
    api: AgentAPI, job_id: str, revision: str, profile: str | None = None, wait_seconds: int = 0,
) -> dict[str, Any]:
    """Use a finished output as the reference and apply a text revision to it."""
    payload: dict[str, Any] = {"revision": revision}
    if profile:
        payload["profile"] = profile
    job = await api.call("POST", f"/api/jobs/{job_id}/revise", json=payload)
    return await api.finish(job, wait_seconds)


@_tool(writes=True)
async def kiyora_use_output_as_input(api: AgentAPI, job_id: str) -> dict[str, Any]:
    """Register a job's first output as a reference upload and return its id for input_ids."""
    upload = await api.call("POST", f"/api/jobs/{job_id}/use-as-input")
    return {key: upload.get(key) for key in ("id", "kind", "original_name")}


@_tool(writes=True)
async def kiyora_cancel_job(api: AgentAPI, job_id: str) -> dict[str, Any]:
    """Cancel a queued or running job."""
    return slim_job(await api.call("POST", f"/api/jobs/{job_id}/cancel"), api.base)


@_tool(writes=True)
async def kiyora_studio_create_project(
    api: AgentAPI, name: str, template: str = "single",
    settings_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create a Studio project from a template (see kiyora_studio_templates)."""
    project = await api.call("POST", "/api/studio/projects", json={
        "name": name, "template": template, "settings": settings_override or {},
    })
    return slim_project(project, api.base)


@_tool(writes=True)
async def kiyora_studio_add_items(
    api: AgentAPI, project_id: str, items: list[dict[str, Any]],
) -> dict[str, Any]:
    """Add board items. Each item is an object like {"label": "Front", "prompt": "..."}."""
    project = await api.call(
        "POST", f"/api/studio/projects/{project_id}/items", json={"items": items},
    )
    return slim_project(project, api.base)


@_tool(writes=True)
async def kiyora_studio_draft(
    api: AgentAPI, project_id: str, prompt: str, count: int = 4, profile: str | None = None,
    wait_seconds: int = 0,
) -> dict[str, Any]:
    """Draft cheap takes (1-8, random seeds) of a prompt so a direction can be chosen."""
    count = min(max(count, 1), 8)
    warning = None
    try:
        data = await api.call("POST", f"/api/studio/projects/{project_id}/draft", json={
            "prompt": prompt, "count": count, "profile": profile,
        })
    except AgentToolError as exc:
        data = exc.data
        if not (isinstance(data, dict) and data.get("partial")):
            raise
        # Some takes are already queued: hand back their ids and say what is left.
        queued = len(data.get("jobs") or [])
        warning = (
            f"Only {queued} of {count} takes were queued ({exc}). The draft item and those "
            f"takes exist; if you want the rest, draft with count={count - queued} rather "
            "than repeating the whole draft."
        )
    # One wait budget for the whole draft, not one per take.
    deadline = api.deadline(wait_seconds)
    jobs = [
        await api.finish(job, wait_seconds, deadline=deadline) for job in data.get("jobs", [])
    ]
    result = {"item_id": (data.get("item") or {}).get("id"), "takes": jobs}
    if warning:
        result["warning"] = warning
    return result


@_tool(writes=True)
async def kiyora_studio_lock(
    api: AgentAPI, project_id: str, job_id: str, continue_from: str | None = None,
) -> dict[str, Any]:
    """Lock a finished take as the project's direction. continue_from is edit, seed or animate."""
    project = await api.call("POST", f"/api/studio/projects/{project_id}/lock", json={
        "job_id": job_id, "continue_from": continue_from,
    })
    return slim_project(project, api.base)


@_tool(writes=True)
async def kiyora_studio_generate_item(
    api: AgentAPI, project_id: str, item_id: str, prompt_revision: str = "",
    params: dict[str, Any] | None = None, wait_seconds: int = 0,
) -> dict[str, Any]:
    """Produce a take for a board item from the locked direction.

    prompt_revision adds extra direction to the item's prompt; params overrides item params.
    """
    payload: dict[str, Any] = {"params": params or {}}
    if prompt_revision.strip():
        payload["revision"] = prompt_revision.strip()
    job = await api.call(
        "POST", f"/api/studio/projects/{project_id}/items/{item_id}/generate", json=payload,
    )
    return await api.finish(job, wait_seconds)


@_tool(writes=True)
async def kiyora_studio_accept(
    api: AgentAPI, project_id: str, item_id: str, job_id: str,
) -> dict[str, Any]:
    """Accept a finished take as the item's chosen result; it becomes the continuity reference."""
    project = await api.call(
        "POST", f"/api/studio/projects/{project_id}/items/{item_id}/accept",
        json={"job_id": job_id},
    )
    return slim_project(project, api.base)

@_tool()
async def kiyora_list_recipes(api: AgentAPI) -> dict[str, Any]:
    """List saved recipes with profile, Style template, style negative and starter prompt flag."""
    data = await api.call("GET", "/api/recipes")
    recipes = data.get("recipes", []) if isinstance(data, dict) else data or []
    return {
        "recipes": [
            slim_recipe(recipe)
            for recipe in recipes
            if isinstance(recipe, dict)
        ]
    }


@_tool(writes=True)
async def kiyora_save_recipe(
    api: AgentAPI,
    name: str | None = None,
    profile: str | None = None,
    style: str | None = None,
    style_negative: str | None = None,
    description: str | None = None,
    recipe_id: str | None = None,
) -> dict[str, Any]:
    """Save a recipe with a Style template; use {prompt} where the user's text goes. Pass recipe_id to update one, keeping fields not passed; empty strings clear optional text fields."""
    if recipe_id:
        data = await api.call("GET", "/api/recipes")
        recipes = data.get("recipes", []) if isinstance(data, dict) else data or []
        existing = next(
            (
                recipe for recipe in recipes
                if isinstance(recipe, dict) and recipe.get("id") == recipe_id
            ),
            None,
        )
        if existing is None:
            raise AgentToolError("Recipe not found")
        payload = {
            key: value for key, value in existing.items()
            if key not in {"created_at", "updated_at"}
        }
        updates = {
            "name": name,
            "profile": profile,
            "style": style,
            "style_negative": style_negative,
            "description": description,
        }
        for key, value in updates.items():
            if value is not None:
                payload[key] = value
    else:
        if not (name and name.strip()) or not (profile and profile.strip()) or not (
            style and style.strip()
        ):
            raise AgentToolError("name, profile and style are required to create a recipe")
        payload = {
            "name": name.strip(),
            "profile": profile.strip(),
            "style": style,
        }
        if style_negative is not None:
            payload["style_negative"] = style_negative
        if description is not None:
            payload["description"] = description
    entry = await api.call("POST", "/api/recipes", json=payload)
    return slim_recipe(entry if isinstance(entry, dict) else payload)


@_tool(writes=True)
async def kiyora_studio_apply_recipe(
    api: AgentAPI, project_id: str, item_id: str, recipe_id: str,
) -> dict[str, Any]:
    """Apply a saved recipe's profile, Style and look to one Studio item without queueing a job."""
    project = await api.call(
        "POST",
        f"/api/studio/projects/{project_id}/items/{item_id}/recipe",
        json={"recipe_id": recipe_id},
    )
    return slim_project(project, api.base)


@_tool()
async def kiyora_image_palette(api: AgentAPI, source: str, count: int = 5) -> dict[str, Any]:
    """Measure an image's main colors. source: 'chat:latest' (image in this message), 'job:<id>' or 'upload:<id>'. Returns hex codes, how much of the image each covers, a color name and the closest preset."""
    if source == "chat:latest":
        raise AgentToolError("chat:latest is only available in Kira chat")
    return await api.call(
        "GET",
        "/api/studio/palettes/measure",
        params={"source": source, "count": count},
    )


@_tool(writes=True)
async def kiyora_studio_set_palette(
    api: AgentAPI,
    project_id: str,
    palette: dict[str, Any] | bool | None,
    item_id: str | None = None,
) -> dict[str, Any]:
    """Set the color palette for a Studio project, or for one scene with item_id. palette: {preset, include, avoid, strength, apply}, or null to follow the project, or false for no palette. Colors accept #RRGGBB or rgb(r,g,b)."""
    project = await api.call("GET", f"/api/studio/projects/{project_id}")
    if item_id is None:
        settings = dict(project.get("settings") or {})
        if palette is None or palette is False:
            settings.pop("palette", None)
        else:
            try:
                normalized = color_palette.normalize(palette)
            except color_palette.PaletteError as exc:
                raise AgentToolError(str(exc)) from exc
            if normalized is None:
                settings.pop("palette", None)
            else:
                settings["palette"] = normalized
        updated = await api.call(
            "PATCH",
            f"/api/studio/projects/{project_id}",
            json={"settings": settings},
        )
        return slim_project(updated, api.base)
    item = next(
        (
            entry
            for entry in project.get("items") or []
            if isinstance(entry, dict) and entry.get("id") == item_id
        ),
        None,
    )
    if item is None:
        raise AgentToolError("Project item not found")
    params = dict(item.get("params") or {})
    if palette is None:
        params.pop("palette", None)
    elif palette is False:
        params["palette"] = False
    else:
        try:
            override = color_palette.normalize_override(palette)
        except color_palette.PaletteError as exc:
            raise AgentToolError(str(exc)) from exc
        if override is None:
            params.pop("palette", None)
        else:
            params["palette"] = override
    await api.call(
        "POST",
        f"/api/studio/projects/{project_id}/items/{item_id}",
        json={"params": params},
    )
    refreshed = await api.call("GET", f"/api/studio/projects/{project_id}")
    return slim_project(refreshed, api.base)

def _extract_filed_marker(job: Any) -> str:
    """The durable filing marker on an extraction job snapshot, if any."""
    if not isinstance(job, dict):
        return ""
    params = job.get("params")
    if not isinstance(params, dict):
        return ""
    extract = params.get("extract")
    if not isinstance(extract, dict):
        return ""
    return str(extract.get("filed_asset_id") or "")


@_tool(writes=True)
async def kiyora_studio_extract(
    api: AgentAPI,
    project_id: str,
    item_id: str = "",
    target: str = "",
    name: str = "",
    job_id: str = "",
    wait_seconds: int = 0,
) -> dict[str, Any]:
    """Cut an object out of a board item's marked area as a transparent Cast member. The user marks the area first; there is no whole-image fallback. To finish an earlier extraction that returned filing 'pending' or 'failed', pass its job_id instead of item_id and target; that never generates again."""
    budget = min(max(wait_seconds, 0), 120)
    job_id = job_id.strip()
    item_id = item_id.strip()
    target = target.strip()
    name = name.strip()
    if job_id:
        reference = await api.job(job_id)
        if (
            reference.get("source") != "studio-extract"
            or reference.get("project_id") != project_id
        ):
            raise AgentToolError(
                "That job is not a Studio extraction of this project."
            )
    else:
        if not item_id or not target:
            raise AgentToolError(
                "Provide item_id and target, or job_id to finish an extraction."
            )
        payload: dict[str, Any] = {"target": target}
        if name:
            payload["name"] = name
        reference = await api.call(
            "POST",
            f"/api/studio/projects/{project_id}/items/{item_id}/extract",
            json=payload,
        )
    finished = await api.finish(reference, budget)
    status = finished.get("status")
    if status in {"queued", "running"}:
        return {
            **finished,
            "filing": "pending",
            "note": "Call kiyora_studio_extract again with job_id to file it when done.",
        }
    if status != "succeeded":
        return {**finished, "filing": "skipped"}
    try:
        detail = await api.call(
            "POST",
            f"/api/studio/projects/{project_id}/assets",
            json={"job_id": finished["id"]},
        )
    except AgentToolError as exc:
        return {
            **finished,
            "filing": "failed",
            "error": str(exc),
            "note": "Call kiyora_studio_extract again with job_id to retry filing.",
        }
    assets = detail.get("assets") if isinstance(detail, dict) else []
    asset = next(
        (
            item for item in assets or []
            if item.get("source_job_id") == finished["id"]
        ),
        None,
    )
    if asset:
        return {
            **finished,
            "asset": {"id": asset.get("id"), "name": asset.get("name")},
        }
    extractions = detail.get("extractions") if isinstance(detail, dict) else []
    entry = next(
        (
            item for item in extractions or []
            if item.get("job_id") == finished["id"]
        ),
        None,
    )
    if entry and entry.get("filed"):
        return {**finished, "filing": "done"}
    if _extract_filed_marker(reference):
        return {**finished, "filing": "done"}
    try:
        latest = await api.job(finished["id"])
    except AgentToolError:
        latest = None
    if _extract_filed_marker(latest):
        return {**finished, "filing": "done"}
    return {
        **finished,
        "filing": "failed",
        "error": "The cut-out was not filed.",
        "note": "Call kiyora_studio_extract again with job_id to retry filing.",
    }
