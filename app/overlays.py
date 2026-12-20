from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import config

MANIFEST_VERSION = 1
# The one plugin contract: a module-level `API_VERSION = 1` and a synchronous
# `register(api)` that adds routes to `api.router`.
PLUGIN_API_VERSION = 1
_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_MANIFEST_KEYS = {
    "schema_version",
    "id",
    "name",
    "version",
    "requires_core",
    "workflows",
    "loras",
    "studio",
    "models",
    "backends",
}
_OPTIONAL_KEYS = {"plugin"}
_RESOURCE_KEYS = ("workflows", "loras", "studio", "models", "backends")
_RATINGS = {"public", "sfw", "nsfw"}


class OverlayError(RuntimeError):
    pass


@dataclass(frozen=True)
class Overlay:
    id: str
    name: str
    version: str
    requires_core: str | None
    root: Path
    workflows: Path | None
    loras: Path | None
    studio: Path | None
    models: Path | None
    backends: Path | None
    plugin: Path | None = None
    # Declaration problems are reported by the doctor and the plugin loader per
    # overlay; they must not stop data overlays from loading.
    plugin_error: str | None = None


@dataclass(frozen=True)
class OverlayPlan:
    overlays: tuple[Overlay, ...]

    def roots(self, resource: str) -> tuple[Path, ...]:
        roots: list[Path] = []
        for overlay in self.overlays:
            path = getattr(overlay, resource)
            if path is not None:
                roots.append(path)
        return tuple(roots)


def _fail(path: Path | str, message: str) -> OverlayError:
    return OverlayError(f"{path}: {message}")


def _safe_relative(root: Path, raw: Any, field: str) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise _fail(root / "overlay.json", f"{field} must be a non-empty relative path")
    text = raw.strip()
    path = Path(text)
    if path.is_absolute() or ".." in path.parts or "\\" in text or ":" in text:
        raise _fail(root / "overlay.json", f"{field} is not a safe relative path")
    resolved = (root / path).resolve()
    try:
        resolved.relative_to(root.resolve())
    except ValueError as exc:
        raise _fail(root / "overlay.json", f"{field} escapes the overlay root") from exc
    return resolved


def _required_text(data: dict[str, Any], field: str, manifest: Path) -> str:
    value = data[field]
    if not isinstance(value, str) or not value.strip():
        raise _fail(manifest, f"{field} must be a non-empty string")
    return value.strip()


def _version_tuple(value: str, *, field: str) -> tuple[int, int, int]:
    parts = value.split(".")
    if len(parts) != 3 or any(not item.isdigit() for item in parts):
        raise _fail(field, "must be a semantic version x.y.z")
    return tuple(int(item) for item in parts)  # type: ignore[return-value]


def configured_roots() -> tuple[Path, ...]:
    return config.OVERLAY_ROOTS


def load_overlay(root: str | Path) -> Overlay:
    overlay_root = Path(root).expanduser().resolve()
    manifest = overlay_root / "overlay.json"
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise _fail(manifest, "manifest not found") from exc
    except json.JSONDecodeError as exc:
        raise _fail(manifest, f"invalid JSON: {exc.msg}") from exc
    if not isinstance(data, dict):
        raise _fail(manifest, "manifest must be an object")
    missing = (_MANIFEST_KEYS - _OPTIONAL_KEYS) - data.keys()
    unknown = data.keys() - _MANIFEST_KEYS - _OPTIONAL_KEYS
    if missing:
        raise _fail(manifest, f"missing fields: {', '.join(sorted(missing))}")
    if unknown:
        raise _fail(manifest, f"unknown fields: {', '.join(sorted(unknown))}")
    if type(data["schema_version"]) is not int or data["schema_version"] != MANIFEST_VERSION:
        raise _fail(manifest, f"schema_version must be integer {MANIFEST_VERSION}")
    overlay_id = _required_text(data, "id", manifest)
    if not _ID.fullmatch(overlay_id):
        raise _fail(manifest, "id must use lowercase letters, digits, '.', '_' or '-'")
    name = _required_text(data, "name", manifest)
    version = _required_text(data, "version", manifest)
    _version_tuple(version, field=str(manifest))
    required = data["requires_core"]
    if required is not None:
        required_text = _required_text(data, "requires_core", manifest)
        _version_tuple(required_text, field=str(manifest))
        if tuple(int(item) for item in config.VERSION.split(".")) < _version_tuple(
            required_text, field=str(manifest)
        ):
            raise _fail(
                manifest,
                f"requires Kiyora {required_text}, running {config.VERSION}",
            )
    paths: dict[str, Path | None] = {}
    for resource in _RESOURCE_KEYS:
        raw_path = data[resource]
        if raw_path is None:
            paths[resource] = None
            continue
        path = _safe_relative(overlay_root, raw_path, resource)
        if not path.exists():
            raise _fail(manifest, f"{resource} path does not exist: {path}")
        if resource == "models":
            expected_file = path.is_file() or (path.is_dir() and (path / "catalog.json").is_file())
            if not expected_file:
                raise _fail(manifest, f"{resource} path must be a catalog file or catalog directory")
        elif resource == "backends":
            if not (path.is_file() or path.is_dir()):
                raise _fail(manifest, f"{resource} path must be a file or directory")
        elif not path.is_dir():
            raise _fail(manifest, f"{resource} path must be a directory")
        paths[resource] = path
    plugin: Path | None = None
    plugin_error: str | None = None
    if data.get("plugin") is not None:
        try:
            plugin = _safe_relative(overlay_root, data["plugin"], "plugin")
        except OverlayError as exc:
            plugin_error = str(exc)
        except (OSError, RuntimeError) as exc:
            plugin_error = f"{manifest}: plugin path cannot be resolved: {exc}"
        else:
            if plugin.suffix != ".py" or not plugin.is_file():
                plugin_error = f"{manifest}: plugin must name an existing .py file"
    return Overlay(
        id=overlay_id,
        name=name,
        version=version,
        requires_core=None if required is None else str(required).strip(),
        root=overlay_root,
        plugin=plugin,
        plugin_error=plugin_error,
        **paths,
    )


def load_plan(roots: tuple[Path, ...] | list[Path] | None = None) -> OverlayPlan:
    selected = tuple(Path(item).expanduser().resolve() for item in roots) if roots is not None else configured_roots()
    overlays: list[Overlay] = []
    seen: set[str] = set()
    for root in selected:
        overlay = load_overlay(root)
        if overlay.id in seen:
            raise _fail(root, f"duplicate overlay id: {overlay.id}")
        seen.add(overlay.id)
        overlays.append(overlay)
    return OverlayPlan(tuple(overlays))


def merge_by_id(
    defaults: dict[str, Any],
    additions: list[tuple[Path, str, Any]],
) -> dict[str, Any]:
    result = dict(defaults)
    for _source, identifier, value in additions:
        result[identifier] = value
    return result


def json_files(directory: Path) -> list[Path]:
    return sorted(directory.glob("*.json")) if directory.is_dir() else []


def manifest_files(directory: Path) -> list[Path]:
    return sorted(directory.glob("*/manifest.json")) if directory.is_dir() else []


def _contained(path: Path, root: Path, label: str) -> Path:
    resolved = path.resolve()
    try:
        resolved.relative_to(root.resolve())
    except ValueError as exc:
        raise _fail(path, f"{label} escapes its overlay resource") from exc
    return resolved


def _json_object(path: Path, root: Path) -> dict[str, Any]:
    path = _contained(path, root, "file")
    if not path.is_file():
        raise _fail(path, "must be a regular file")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise _fail(path, f"invalid JSON: {exc.msg}") from exc
    if not isinstance(value, dict):
        raise _fail(path, "must contain a JSON object")
    return value


def _typed_id(raw: Any, path: Path, field: str = "id") -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise _fail(path, f"{field} must be a non-empty string")
    return raw.strip()


def _validate_rating(
    data: dict[str, Any],
    path: Path,
    *,
    label: str = "rating",
) -> None:
    if "rating" not in data:
        return
    value = data["rating"]
    if not isinstance(value, str):
        raise _fail(path, f"{label} must be a string")
    if value not in _RATINGS:
        raise _fail(path, f"{label} is invalid")


def _unique_layer_ids(ids: list[str], path: Path, kind: str) -> None:
    if len(ids) != len(set(ids)):
        raise _fail(path, f"{kind} ids must be unique within one resource")


def _safe_nested_file(raw: Any, path: Path) -> str:
    text = _typed_id(raw, path, "file")
    candidate = Path(text)
    if (
        candidate.is_absolute()
        or "\\" in text
        or ":" in text
        or ".." in candidate.parts
        or text in {"", ".", ".."}
        or candidate.name == ""
    ):
        raise _fail(path, "file must be a safe relative file name")
    return text


def _validate_workflows(overlay: Overlay) -> None:
    assert overlay.workflows is not None
    ids: list[str] = []
    for manifest in manifest_files(overlay.workflows):
        data = _json_object(manifest, overlay.workflows)
        ids.append(_typed_id(data.get("id"), manifest))
        _validate_rating(data, manifest)
        workflow = manifest.parent / "workflow.json"
        if workflow.exists():
            if not workflow.is_file():
                raise _fail(workflow, "workflow resource must be a regular file")
            _json_object(workflow, overlay.workflows)
        elif not data.get("utility"):
            raise _fail(manifest, "workflow.json is required for non-utility profiles")
    _unique_layer_ids(ids, overlay.workflows, "workflow")


def _validate_loras(overlay: Overlay) -> None:
    assert overlay.loras is not None
    path = overlay.loras / "registry.json"
    data = _json_object(path, overlay.loras)
    entries = data.get("loras")
    if not isinstance(entries, list):
        raise _fail(path, "loras must be an array")
    ids: list[str] = []
    for index, raw in enumerate(entries):
        if not isinstance(raw, dict):
            raise _fail(path, f"loras[{index}] must be an object")
        ids.append(_typed_id(raw.get("id"), path, f"loras[{index}].id"))
        _safe_nested_file(raw.get("file"), path)
        for field in ("profiles", "triggers", "tags"):
            value = raw.get(field, [])
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                raise _fail(path, f"loras[{index}].{field} must be an array of strings")
        _validate_rating(raw, path, label=f"loras[{index}].rating")
        for field in ("needs_clip", "append_triggers", "builtin", "enabled"):
            if field in raw and not isinstance(raw[field], bool):
                raise _fail(path, f"loras[{index}].{field} must be a boolean")
    _unique_layer_ids(ids, path, "LoRA")


def _validate_studio(overlay: Overlay) -> None:
    assert overlay.studio is not None
    directory = overlay.studio / "templates"
    if not directory.is_dir():
        raise _fail(directory, "studio templates directory not found")
    ids: list[str] = []
    for path in json_files(directory):
        data = _json_object(path, overlay.studio)
        ids.append(_typed_id(data.get("id"), path))
        _validate_rating(data, path)
        for field in ("items", "samples"):
            if field in data and not isinstance(data[field], list):
                raise _fail(path, f"{field} must be an array")
        if "settings" in data and not isinstance(data["settings"], dict):
            raise _fail(path, "settings must be an object")
        samples = data.get("samples", [])
        for index, sample in enumerate(samples):
            if not isinstance(sample, dict):
                raise _fail(path, f"samples[{index}] must be an object")
            for field in ("file", "poster"):
                if field in sample and sample[field] is not None:
                    _safe_nested_file(sample[field], path)
    _unique_layer_ids(ids, directory, "Studio template")


def _validate_backends(overlay: Overlay) -> None:
    assert overlay.backends is not None
    source = (
        overlay.backends
        if overlay.backends.is_file()
        else overlay.backends / "backends.json"
    )
    data = _json_object(source, overlay.backends)
    if "default" in data and not isinstance(data["default"], str):
        raise _fail(source, "default must be a string")
    entries = data.get("backends")
    if not isinstance(entries, list):
        raise _fail(source, "backends must be an array")
    ids: list[str] = []
    for index, raw in enumerate(entries):
        if not isinstance(raw, dict):
            raise _fail(source, f"backends[{index}] must be an object")
        ids.append(_typed_id(raw.get("id"), source, f"backends[{index}].id"))
        url = _typed_id(raw.get("url"), source, f"backends[{index}].url")
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise _fail(source, f"backends[{index}].url must be an HTTP(S) URL")
        _validate_rating(raw, source, label=f"backends[{index}].rating")
    _unique_layer_ids(ids, source, "backend")


def validate_resource(plan: OverlayPlan, resource: str) -> None:
    if resource not in _RESOURCE_KEYS:
        raise ValueError(f"Unknown overlay resource: {resource}")
    for overlay in plan.overlays:
        path = getattr(overlay, resource)
        if path is None:
            continue
        if resource == "workflows":
            _validate_workflows(overlay)
        elif resource == "loras":
            _validate_loras(overlay)
        elif resource == "studio":
            _validate_studio(overlay)
        elif resource == "backends":
            _validate_backends(overlay)
        elif resource == "models":
            source = path if path.is_file() else path / "catalog.json"
            _json_object(source, path if path.is_dir() else overlay.root)


def _has_yield(node: ast.AST) -> bool:
    """True when a function body yields, ignoring nested functions and classes."""
    stack = list(ast.iter_child_nodes(node))
    while stack:
        child = stack.pop()
        if isinstance(child, ast.Yield | ast.YieldFrom):
            return True
        if not isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef):
            stack.extend(ast.iter_child_nodes(child))
    return False


def check_plugin_source(plugin: Path) -> None:
    """Check a plugin against the V1 contract from its source, without importing it.

    The contract: a literal integer `API_VERSION` equal to PLUGIN_API_VERSION and a
    synchronous, non-generator top-level `register(api)` taking one positional argument
    and no required keyword-only arguments. The doctor and the startup loader both run
    this check; the loader repeats the checks that decorators or import-time code can
    change.
    """
    try:
        tree = ast.parse(plugin.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError) as exc:
        raise _fail(plugin, f"plugin cannot be parsed: {exc}") from exc
    versions = [
        node.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "API_VERSION" for t in node.targets)
    ]
    if not versions:
        raise _fail(plugin, "plugin must set API_VERSION")
    last = versions[-1]
    if not (
        isinstance(last, ast.Constant)
        and type(last.value) is int
        and last.value == PLUGIN_API_VERSION
    ):
        raise _fail(plugin, f"plugin API_VERSION must be the integer literal {PLUGIN_API_VERSION}")
    register = [
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == "register"
    ]
    if not register:
        raise _fail(plugin, "plugin must define register(api)")
    node = register[-1]
    if isinstance(node, ast.AsyncFunctionDef):
        raise _fail(plugin, "plugin register(api) must be a synchronous function")
    if _has_yield(node):
        raise _fail(plugin, "plugin register(api) must be a plain function, not a generator")
    args = node.args
    if len(args.posonlyargs) + len(args.args) != 1:
        raise _fail(plugin, "plugin register must take exactly one argument, api")
    if any(default is None for default in args.kw_defaults):
        raise _fail(plugin, "plugin register must not require keyword-only arguments")


def validate_plugin(overlay: Overlay) -> None:
    """Doctor check: the declaration is well formed and the source meets the contract."""
    if overlay.plugin_error:
        raise OverlayError(overlay.plugin_error)
    if overlay.plugin is not None:
        check_plugin_source(overlay.plugin)


def validate_plan(plan: OverlayPlan | None = None) -> dict[str, Any]:
    selected = plan or load_plan()
    return {
        "ok": True,
        "count": len(selected.overlays),
        "overlays": [
            {
                "id": overlay.id,
                "name": overlay.name,
                "version": overlay.version,
                "root": str(overlay.root),
            }
            for overlay in selected.overlays
        ],
    }


def validate_content() -> dict[str, Any]:
    selected = load_plan()
    for resource in _RESOURCE_KEYS:
        validate_resource(selected, resource)

    from . import backends, loras, studio, workflows
    from .model_catalog import load_catalog

    workflows.ProfileRegistry().reload()
    loras.LoraRegistry().load()
    studio.load_templates()
    backends.BackendRegistry().load()
    load_catalog()
    for overlay in selected.overlays:
        validate_plugin(overlay)
    report = validate_plan(selected)
    report["plugins"] = [
        {
            "overlay": overlay.id,
            "path": str(overlay.plugin),
            "enabled": config.ALLOW_OVERLAY_PLUGINS,
        }
        for overlay in selected.overlays
        if overlay.plugin is not None
    ]
    return report
