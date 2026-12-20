from __future__ import annotations

import importlib.util
import inspect
import sys
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, FastAPI

from . import config, overlays
from .logging_setup import event

API_VERSION = overlays.PLUGIN_API_VERSION


@dataclass(frozen=True)
class PluginAPI:
    """What a plugin's register(api) receives.

    Routes added to `router` are served under /api/plugins/<overlay-id>/ and sit behind
    the same UI token as the rest of the API.
    """

    overlay_id: str
    api_version: int
    router: APIRouter


def mount(app: FastAPI) -> list[dict[str, Any]]:
    """Load opted-in overlay plugins. A broken plugin is logged and skipped."""
    try:
        plan = overlays.load_plan()
    except overlays.OverlayError as exc:
        event("overlay_plugins_skipped", error=str(exc))
        return []
    report: list[dict[str, Any]] = []
    for overlay in plan.overlays:
        if overlay.plugin is None and overlay.plugin_error is None:
            continue
        entry = {"overlay": overlay.id, "state": "disabled"}
        report.append(entry)
        if not config.ALLOW_OVERLAY_PLUGINS:
            event("overlay_plugin_disabled", overlay=overlay.id)
            continue
        try:
            if overlay.plugin_error:
                raise ImportError(overlay.plugin_error)
            _load(app, overlay)
            entry["state"] = "loaded"
            event("overlay_plugin_loaded", overlay=overlay.id)
        except (Exception, SystemExit) as exc:
            entry["state"] = "failed"
            event(
                "overlay_plugin_failed",
                overlay=overlay.id,
                error=f"{exc.__class__.__name__}: {exc}",
            )
    return report


def _load(app: FastAPI, overlay: overlays.Overlay) -> None:
    overlays.check_plugin_source(overlay.plugin)
    name = f"kiyora_overlay_plugin_{overlay.id.replace('.', '_').replace('-', '_')}"
    spec = importlib.util.spec_from_file_location(name, overlay.plugin)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {overlay.plugin}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
        declared = getattr(module, "API_VERSION", None)
        if type(declared) is not int or declared != API_VERSION:
            raise ValueError(f"plugin API_VERSION {declared!r} is not {API_VERSION}")
        register = getattr(module, "register", None)
        if (
            not callable(register)
            or inspect.iscoroutinefunction(register)
            or inspect.isasyncgenfunction(register)
            or inspect.isgeneratorfunction(register)
        ):
            raise ValueError("plugin must define a synchronous register(api)")
        try:
            inspect.signature(register).bind(None)
        except TypeError as exc:
            raise ValueError(f"register must accept exactly one argument, api: {exc}") from exc
        router = APIRouter(prefix=f"/api/plugins/{overlay.id}")
        outcome = register(PluginAPI(overlay.id, API_VERSION, router))
        if inspect.isawaitable(outcome) or inspect.isgenerator(outcome) or inspect.isasyncgen(outcome):
            if hasattr(outcome, "close"):
                outcome.close()
            raise ValueError("register(api) must run to completion, not return an awaitable or generator")
        # Including a router would also attach its lifespan to the app, where a
        # startup error would stop Kiyora. Nested routers also wrap that lifespan and
        # cannot be told apart from a custom one, so routes go directly on api.router.
        if (
            router.on_startup
            or router.on_shutdown
            or not isinstance(router.lifespan_context, type(APIRouter().lifespan_context))
        ):
            raise ValueError("plugins must register routes directly on api.router: no lifecycle hooks or nested routers")
        app.include_router(router)
    except (Exception, SystemExit):
        sys.modules.pop(name, None)
        raise
