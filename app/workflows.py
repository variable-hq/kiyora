from __future__ import annotations

import copy
import json
import random
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import config, model_sources, overlays, rating_policy
from . import presets as preset_engine
from .logging_setup import log
from .loras import apply_to_workflow


class WorkflowError(ValueError):
    pass


_ENGINE_CONTEXT: ContextVar[str] = ContextVar("kiyora_workflow_engine", default="comfyui")
SUPPORTED_ENGINES = ("comfyui", "stable_diffusion_cpp")


@contextmanager
def engine_context(engine_id: str | None):
    selected = str(engine_id or "comfyui").strip().lower()
    token = _ENGINE_CONTEXT.set(selected if selected in SUPPORTED_ENGINES else "comfyui")
    try:
        yield
    finally:
        _ENGINE_CONTEXT.reset(token)


def current_engine() -> str:
    return _ENGINE_CONTEXT.get()


def _category(manifest: dict[str, Any], utility: str | None, kind: str) -> str:
    """Which picker group a profile belongs to, explicit or inferred.

    The picker groups by category; keep the inference in sync with the UI so a
    manifest without ``category`` still lands somewhere sensible.
    """
    explicit = str(manifest.get("category") or "").strip()
    if explicit:
        return explicit
    if utility:
        return "Utility"
    if manifest.get("input") or manifest.get("inputs"):
        return "Edit"
    if kind == "video":
        return "Video"
    return "Image"


@dataclass
class Profile:
    id: str
    name: str
    description: str
    kind: str
    category: str
    workflow: dict[str, Any]
    params: dict[str, dict[str, str]]
    defaults: dict[str, Any]
    fields: list[dict[str, Any]]
    derived: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    input: dict[str, str] | None = None
    inputs: dict[str, Any] | None = None
    lora_base: dict[str, Any] | list[dict[str, Any]] | None = None
    presets: dict[str, Any] = field(default_factory=dict)
    requires_models: list[str] = field(default_factory=list)
    enabled: bool = True
    notes: str = ""
    order: int = 100
    path: Path | None = None
    utility: str | None = None
    prompt_optional: bool = False
    tier: str = "standard"
    default_backend: str | None = None
    estimate_usd: float | None = None
    max_usd: float | None = None
    nsfw_allowed: bool = True
    modes: list[str] = field(default_factory=lambda: ["local"])
    rating: str = "public"
    origin: str = "core"
    runtime: dict[str, Any] = field(default_factory=dict)
    sdcpp: dict[str, Any] = field(default_factory=dict)
    declared_engines: tuple[str, ...] = field(default_factory=tuple)

    def supported_engines(self) -> list[str]:
        if self.declared_engines:
            return list(self.declared_engines)
        engines = ["comfyui"]
        if self.sdcpp or self.utility == "remove_bg":
            engines.append("stable_diffusion_cpp")
        return engines

    def supports_engine(self, engine_id: str | None = None) -> bool:
        engine = str(engine_id or current_engine()).strip().lower()
        return engine in self.supported_engines()

    def requirements_for_engine(self, engine_id: str | None = None) -> list[str]:
        engine = str(engine_id or current_engine()).strip().lower()
        if engine == "stable_diffusion_cpp" and self.sdcpp:
            sidecar_requirements = self.sdcpp.get("requires_models")
            if isinstance(sidecar_requirements, list):
                return [str(item) for item in sidecar_requirements]
        return list(self.requires_models)

    def missing_models(
        self,
        engine_id: str | None = None,
        *,
        evidence=None,
    ) -> list[str]:
        engine = str(engine_id or current_engine()).strip().lower()
        if not self.supports_engine(engine):
            return []
        requirements = self.requirements_for_engine(engine)
        if not requirements:
            return []
        return model_sources.missing_for_requirements(
            requirements,
            evidence=evidence,
        )

    def available(self, engine_id: str | None = None) -> bool:
        engine = str(engine_id or current_engine()).strip().lower()
        missing = self.missing_models(engine) if engine_id is not None else self.missing_models()
        return self.enabled and self.supports_engine(engine) and not missing

    def input_kind(self) -> str | None:
        """The media kind a profile consumes, single or multi reference."""
        spec = self.inputs or self.input
        kind = (spec or {}).get("kind")
        return str(kind) if kind else None

    def max_inputs(self) -> int:
        """How many reference files the profile accepts (0 means none)."""
        if self.inputs:
            return max(0, int(self.inputs.get("max") or 1))
        return max(0, int((self.input or {}).get("max") or 1)) if self.input else 0

    def checkpoint_choices(self) -> list[str]:
        """Installed checkpoints usable as a swappable base model."""
        if "checkpoint" not in self.params:
            return []
        directory = config.MODELS_DIR / "checkpoints"
        if not directory.is_dir():
            return []
        return sorted(p.name for p in directory.glob("*.safetensors"))

    def public_fields(self) -> list[dict[str, Any]]:
        """Declared fields are the only caller-selectable profile parameters."""
        return list(self.fields)

    def public(self, engine_id: str | None = None) -> dict[str, Any]:
        engine = str(engine_id or current_engine()).strip().lower()
        engines = self.supported_engines()
        availability: dict[str, Any] = {}
        for candidate in engines:
            with engine_context(candidate):
                availability[candidate] = {
                    "supported": True,
                    "available": self.available(),
                    "missing_models": self.missing_models(),
                    "requires_models": self.requirements_for_engine(candidate),
                }
        with engine_context(engine):
            active_available = self.available()
            active_missing = self.missing_models()
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "kind": self.kind,
            "category": self.category,
            "requires_input": self.input_kind(),
            "max_inputs": self.max_inputs(),
            "supports_loras": bool(self.lora_base),
            "presets": preset_engine.options_for(self),
            "available": active_available,
            "enabled": self.enabled,
            "missing_models": active_missing,
            "engines": engines,
            "supported": self.supports_engine(engine),
            "supports_engine": self.supports_engine(engine),
            "requires_comfyui": not self.supports_engine("stable_diffusion_cpp")
            and self.utility != "remove_bg",
            "engine": engine,
            "engine_availability": availability,
            "notes": self.notes,
            "utility": self.utility,
            "prompt_optional": self.prompt_optional,
            "tier": self.tier,
            "default_backend": self.default_backend,
            "estimate_usd": self.estimate_usd,
            "max_usd": self.max_usd,
            "nsfw_allowed": self.nsfw_allowed,
            "rating": self.rating,
            "modes": self.modes,
            "fields": self.public_fields(),
            "defaults": self.defaults,
            "runtime": dict(self.runtime),
        }


class ProfileRegistry:
    def __init__(self) -> None:
        self.profiles: dict[str, Profile] = {}

    def reload(self) -> dict[str, Profile]:
        profiles: dict[str, Profile] = {}
        policy = rating_policy.current()
        plan = overlays.load_plan()
        overlays.validate_resource(plan, "workflows")
        manifest_paths = overlays.manifest_files(config.WORKFLOWS_DIR)
        overlay_manifests: set[Path] = set()
        for root in plan.roots("workflows"):
            current = overlays.manifest_files(root)
            overlay_manifests.update(path.resolve() for path in current)
            manifest_paths.extend(current)
        for manifest_path in manifest_paths:
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                workflow_path = manifest_path.parent / "workflow.json"
                utility = manifest.get("utility")
                if workflow_path.exists():
                    workflow = json.loads(workflow_path.read_text(encoding="utf-8"))
                elif utility:
                    workflow = {}
                else:
                    raise WorkflowError(f"Missing workflow.json for {manifest_path.parent.name}")
                sidecar_path = manifest_path.parent / "stable_diffusion_cpp.json"
                sidecar: dict[str, Any] = {}
                if sidecar_path.exists():
                    loaded_sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
                    if not isinstance(loaded_sidecar, dict):
                        raise WorkflowError(f"{sidecar_path.name} must be a JSON object")
                    sidecar = loaded_sidecar
                profile_id = manifest.get("id") or manifest_path.parent.name
                fields = manifest.get("fields", [])
                defaults = {
                    field["key"]: field.get("default") for field in fields if "key" in field
                }
                defaults.update(manifest.get("defaults", {}))
                kind = manifest.get("kind", "image")
                tier = str(manifest.get("tier") or "standard").strip().lower()
                if tier == "premium":  # legacy name for the paid tier
                    tier = "paid"
                declared_modes = manifest.get("modes")
                if isinstance(declared_modes, list):
                    modes = [
                        item
                        for item in (str(entry).strip().lower() for entry in declared_modes)
                        if item in {"local", "paid"}
                    ]
                else:
                    modes = []
                if not modes:
                    modes = ["paid"] if tier == "paid" else ["local"]
                profiles[profile_id] = Profile(
                    id=profile_id,
                    name=manifest.get("name", profile_id),
                    description=manifest.get("description", ""),
                    kind=kind,
                    category=_category(manifest, utility, kind),
                    workflow=workflow,
                    params=manifest.get("params", {}),
                    defaults=defaults,
                    fields=fields,
                    derived=manifest.get("derived", {}),
                    input=manifest.get("input"),
                    inputs=manifest.get("inputs"),
                    lora_base=manifest.get("lora_base"),
                    presets=manifest.get("presets", {}),
                    requires_models=manifest.get("requires_models", []),
                    enabled=(
                        bool(manifest.get("enabled", True))
                        and policy.allows(
                            str(manifest.get("rating") or "public"),
                            ("overlay" if manifest_path.resolve() in overlay_manifests else "core"),
                        )
                    ),
                    rating=str(manifest.get("rating") or "public"),
                    origin=("overlay" if manifest_path.resolve() in overlay_manifests else "core"),
                    notes=manifest.get("notes", ""),
                    order=int(manifest.get("order", 100)),
                    path=manifest_path.parent,
                    utility=utility,
                    prompt_optional=bool(manifest.get("prompt_optional", False)),
                    tier=tier,
                    modes=modes,
                    default_backend=(str(manifest.get("default_backend")).strip() or None)
                    if manifest.get("default_backend")
                    else None,
                    estimate_usd=float(manifest["estimate_usd"])
                    if manifest.get("estimate_usd") is not None
                    else None,
                    max_usd=float(manifest["max_usd"])
                    if manifest.get("max_usd") is not None
                    else None,
                    nsfw_allowed=bool(manifest.get("nsfw_allowed", True)),
                    runtime=(
                        dict(manifest["runtime"])
                        if isinstance(manifest.get("runtime"), dict)
                        else {}
                    ),
                    sdcpp=sidecar,
                    declared_engines=tuple(
                        str(item).strip().lower()
                        for item in (manifest.get("engines") or [])
                        if str(item).strip().lower() in SUPPORTED_ENGINES
                    ),
                )
            except Exception as exc:
                if manifest_path.resolve() in overlay_manifests:
                    raise overlays.OverlayError(
                        f"{manifest_path}: invalid workflow profile: {exc}"
                    ) from exc
                log.exception("profile_load_failed path=%s error=%s", manifest_path, exc)
        self.profiles = profiles
        log.info("profiles_loaded count=%s ids=%s", len(profiles), sorted(profiles))
        return profiles

    def get(
        self,
        profile_id: str,
        *,
        check_models: bool = True,
        policy: rating_policy.RatingPolicy | None = None,
    ) -> Profile:
        profile = self.profiles.get(profile_id)
        if profile is None:
            raise WorkflowError(f"Unknown profile: {profile_id}")
        if not profile.enabled:
            raise WorkflowError(f"Profile is disabled: {profile_id}")
        try:
            (policy or rating_policy.current()).require(
                profile,
                label=f"Profile {profile_id}",
            )
        except rating_policy.RatingPolicyError as exc:
            raise WorkflowError(str(exc)) from exc
        engine = current_engine()
        if not profile.supports_engine(engine):
            raise WorkflowError(
                f"Profile {profile_id} requires ComfyUI and is not available on {engine}."
            )
        if check_models:
            missing = profile.missing_models(engine)
            if missing:
                raise WorkflowError(
                    f"Profile {profile_id} is missing model files: {', '.join(missing)}"
                )
        return profile

    def public_list(
        self,
        mode: str | None = None,
        *,
        engine_id: str | None = None,
    ) -> list[dict[str, Any]]:
        engine = str(engine_id or current_engine()).strip().lower()
        items = list(self.profiles.values())
        if mode:
            items = [profile for profile in items if mode in profile.modes]
        if mode == "paid":
            # Cheapest (usually fastest) first inside each picker group; the UI
            # keeps this order when it buckets profiles by category.
            items.sort(
                key=lambda p: (
                    p.estimate_usd if p.estimate_usd is not None else float("inf"),
                    p.order,
                    p.name,
                )
            )
        else:
            items.sort(key=lambda p: (p.order, p.name))
        policy = rating_policy.current()
        return [
            profile.public(engine)
            for profile in items
            if profile.enabled and policy.allows(profile.rating, profile.origin)
        ]

    def set_runtime_profile_ready(self, profile_id: str, ready: bool) -> None:
        profile = self.profiles.get(profile_id)
        if profile is None or not profile.runtime:
            return
        profile.enabled = bool(ready)


def _coerce_value(field: dict[str, Any], value: Any) -> Any:
    key = field.get("key")
    kind = field.get("type", "text")
    if kind == "int":
        try:
            value = int(value)
        except (TypeError, ValueError):
            raise WorkflowError(f"{key} must be an integer") from None
        if "min" in field and value < field["min"]:
            raise WorkflowError(f"{key} must be >= {field['min']}")
        if "max" in field and value > field["max"]:
            raise WorkflowError(f"{key} must be <= {field['max']}")
    elif kind == "float":
        try:
            value = float(value)
        except (TypeError, ValueError):
            raise WorkflowError(f"{key} must be a number") from None
        if "min" in field and value < field["min"]:
            raise WorkflowError(f"{key} must be >= {field['min']}")
        if "max" in field and value > field["max"]:
            raise WorkflowError(f"{key} must be <= {field['max']}")
    elif kind == "bool":
        value = bool(value)
    elif kind == "select":
        options = [str(o) for o in field.get("options", [])]
        if options and str(value) not in options:
            raise WorkflowError(f"{key} must be one of {options}")
    elif kind == "text":
        value = str(value)
        # A cleared filename field must keep the graph's baked value, not send
        # "" to ComfyUI and fail after the paid estimate is reserved.
        if not value and field.get("allow_empty") is False:
            value = str(field.get("default") or "")
    return value


def build_workflow(
    profile: Profile,
    job_id: str,
    prompt: str,
    negative: str,
    params: dict[str, Any],
    input_filename: str | list[str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    values: dict[str, Any] = dict(profile.defaults)
    values.update(params or {})
    values["prompt"] = prompt
    values["negative"] = negative

    for spec in profile.public_fields():
        key = spec.get("key")
        if not key:
            continue
        if key == "seed" and values.get(key) in (-1, "-1", None):
            values[key] = random.randint(0, 2**63 - 1)
        if key not in values:
            continue
        # An unset picker must fall back to the graph's baked value, not send "".
        if spec.get("type") == "select" and values[key] in ("", None):
            values.pop(key)
            continue
        values[key] = _coerce_value(spec, values[key])

    if "filename_prefix" in profile.params:
        values["filename_prefix"] = f"{config.OUTPUT_PREFIX}/{job_id}"

    workflow = copy.deepcopy(profile.workflow)
    for key, target in profile.params.items():
        if key not in values or values[key] is None:
            continue
        # A param may target several nodes (e.g. width must drive both the
        # latent sampler and the video loader).
        targets = target if isinstance(target, list) else [target]
        for item in targets:
            node_id = str(item["node"])
            if node_id not in workflow:
                raise WorkflowError(f"{key}: target node {node_id} is missing")
            node = workflow[node_id]
            node.setdefault("inputs", {})[item["input"]] = values[key]

    # Derived targets share one source value across a graph that needs it in
    # several places, optionally divided. A dual-sampler video graph uses this
    # to split N steps into two halves.
    derived = profile.derived if isinstance(profile.derived, dict) else {}
    for key, targets in derived.items():
        value = values.get(key)
        if value is None or not isinstance(targets, list):
            continue
        try:
            base = int(value)
        except (TypeError, ValueError):
            raise WorkflowError(f"{key}: derived value must be an integer") from None
        for item in targets:
            number = base
            if "div" in item:
                divisor = int(item["div"])
                if divisor <= 0:
                    raise WorkflowError(f"{key}: div must be positive")
                number //= divisor
            node_id = str(item["node"])
            if node_id not in workflow:
                raise WorkflowError(f"{key}: derived target node {node_id} is missing")
            node = workflow[node_id]
            node.setdefault("inputs", {})[item["input"]] = number

    filenames = [input_filename] if isinstance(input_filename, str) else list(input_filename or [])
    if profile.inputs:
        spec = profile.inputs
        kind = str(spec.get("kind") or "input")
        maximum = max(1, int(spec.get("max") or 1))
        if not filenames:
            if bool(spec.get("required", True)):
                raise WorkflowError(f"Profile {profile.id} requires an uploaded {kind}")
        elif len(filenames) > maximum:
            raise WorkflowError(f"Profile {profile.id} accepts up to {maximum} {kind} inputs")
        else:
            target = str(spec["node"])
            pattern = str(spec["pattern"])
            offset = int(spec.get("offset") or 0)
            base = int(spec.get("node_id_base") or 900)
            template = spec.get("load_image") or {"class_type": "LoadImage"}
            if target not in workflow:
                raise WorkflowError(
                    f"Profile {profile.id} wires references to missing node {target}"
                )
            if "{n}" not in pattern:
                raise WorkflowError(f"Profile {profile.id} has an invalid reference pattern")
            for index, filename in enumerate(filenames):
                loader_id = str(base + index)
                loader = copy.deepcopy(template)
                loader.setdefault("class_type", "LoadImage")
                loader.setdefault("inputs", {})["image"] = filename
                workflow[loader_id] = loader
                key = pattern.replace("{n}", str(index + offset))
                workflow.setdefault(target, {}).setdefault("inputs", {})[key] = [
                    loader_id,
                    0,
                ]
    elif profile.input:
        if not filenames:
            raise WorkflowError(
                f"Profile {profile.id} requires an input {profile.input.get('kind')}"
            )
        node_id, input_name = profile.input["node"], profile.input["input"]
        workflow[str(node_id)]["inputs"][input_name] = filenames[0]

    chosen = values.pop("loras", None) or []
    applied = apply_to_workflow(workflow, profile.lora_base, chosen)
    values["loras"] = applied

    return workflow, values
