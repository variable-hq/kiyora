from __future__ import annotations

import copy
import json
import random
from collections.abc import Mapping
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


def sidecar_qualification(sidecar: Mapping[str, Any] | None) -> dict[str, Any]:
    """Live-qualification state for an engine sidecar profile.

    Pinned-build profiles stay experimental until a recorded live run on the
    pinned release exists; an explicit ``qualification.status == "qualified"``
    with ``live: true`` is required to clear the experimental marker.
    """
    if not isinstance(sidecar, Mapping) or not sidecar:
        return {"status": "qualified", "experimental": False, "live": True, "note": None}
    raw = sidecar.get("qualification")
    data = raw if isinstance(raw, Mapping) else {}
    live = bool(data.get("live"))
    status = str(data.get("status") or "experimental").strip().lower()
    if status == "qualified" and live:
        experimental = False
    else:
        experimental = True
        if status == "qualified":
            status = "experimental"
    return {
        "status": status,
        "experimental": experimental,
        "live": live,
        "note": str(data.get("note") or "").strip() or None,
    }


def sidecar_model_options(sidecar: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Alternative model bundles that can each satisfy a sidecar profile."""
    if not isinstance(sidecar, Mapping) or not sidecar:
        return []
    raw_options = sidecar.get("model_options")
    options: list[dict[str, Any]] = []
    if isinstance(raw_options, list):
        for index, item in enumerate(raw_options):
            if not isinstance(item, Mapping):
                continue
            requirements = item.get("requires_models")
            if not isinstance(requirements, list):
                requirements = sidecar.get("requires_models")
            if not isinstance(requirements, list):
                requirements = []
            option = {
                "id": str(item.get("id") or f"option-{index}"),
                "requires_models": [str(value) for value in requirements],
            }
            for key in ("model", "recipe", "models", "defaults", "lora", "notes"):
                if key in item:
                    option[key] = item[key]
            options.append(option)
    if options:
        return options
    requirements = sidecar.get("requires_models")
    return [
        {
            "id": "default",
            "requires_models": (
                [str(item) for item in requirements] if isinstance(requirements, list) else []
            ),
        }
    ]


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
    prompt_hex_colors: bool = False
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

    def model_options_for_engine(
        self,
        engine_id: str | None = None,
    ) -> list[dict[str, Any]]:
        engine = str(engine_id or current_engine()).strip().lower()
        if engine == "stable_diffusion_cpp" and self.sdcpp:
            return sidecar_model_options(self.sdcpp)
        if engine == "stable_diffusion_cpp":
            return []
        return [
            {
                "id": "default",
                "requires_models": [str(item) for item in self.requires_models],
            }
        ]

    def selected_model_option(
        self,
        engine_id: str | None = None,
        *,
        evidence=None,
    ) -> tuple[dict[str, Any] | None, list[str]]:
        options = self.model_options_for_engine(engine_id)
        if not options:
            return None, []
        best: tuple[dict[str, Any], list[str]] | None = None
        for option in options:
            requirements = [str(item) for item in option.get("requires_models") or []]
            resolutions = model_sources.resolve_requirements(
                requirements,
                evidence=evidence,
            )
            missing = [
                requirement
                for requirement in requirements
                if not resolutions[str(requirement)].resolved
            ]
            if not missing:
                return option, []
            if best is None or len(missing) < len(best[1]):
                best = (option, missing)
        return best if best is not None else (None, [])

    def qualification_for_engine(
        self,
        engine_id: str | None = None,
    ) -> dict[str, Any]:
        engine = str(engine_id or current_engine()).strip().lower()
        if engine == "stable_diffusion_cpp" and self.sdcpp:
            return sidecar_qualification(self.sdcpp)
        return sidecar_qualification(None)

    def requirements_for_engine(self, engine_id: str | None = None) -> list[str]:
        engine = str(engine_id or current_engine()).strip().lower()
        if engine == "stable_diffusion_cpp" and self.sdcpp:
            sidecar_requirements = self.sdcpp.get("requires_models")
            if isinstance(sidecar_requirements, list):
                return [str(item) for item in sidecar_requirements]
            options = sidecar_model_options(self.sdcpp)
            if options:
                return [str(item) for item in options[0].get("requires_models") or []]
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
        if engine == "stable_diffusion_cpp" and self.utility == "remove_bg":
            return []
        _option, missing = self.selected_model_option(engine, evidence=evidence)
        return missing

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

    def public_fields(self, engine_id: str | None = None) -> list[dict[str, Any]]:
        """Declared fields are the only caller-selectable profile parameters.

        On stable-diffusion.cpp, a sidecar model option that pins a model field
        exposes that exact file as the field's only selectable choice so the UI
        defaults are accepted and unhonoured choices are not offered.
        """
        fields = copy.deepcopy(list(self.fields))
        engine = str(engine_id or current_engine()).strip().lower()
        if engine != "stable_diffusion_cpp" or not isinstance(self.sdcpp, Mapping):
            return fields
        model_fields = self.sdcpp.get("model_fields")
        if not isinstance(model_fields, Mapping):
            return fields
        option, _missing = self.selected_model_option(engine)
        if not isinstance(option, Mapping):
            return fields
        option_model = option.get("model")
        if not isinstance(option_model, Mapping):
            return fields
        option_models = option_model.get("models")
        if not isinstance(option_models, Mapping):
            return fields
        for field_key, slot in model_fields.items():
            value = option_models.get(str(slot))
            if not isinstance(value, str) or not value.strip():
                continue
            filename = value.rsplit("/", 1)[-1]
            for field_spec in fields:
                if field_spec.get("key") != field_key:
                    continue
                field_spec["default"] = filename
                if field_spec.get("type") == "select":
                    field_spec["options"] = [filename]
                field_spec["help"] = (
                    f"Using {value} selected by stable-diffusion.cpp "
                    "for this install."
                )
        return fields

    def native_model_names(self, field_key: str) -> set[str]:
        """Model filenames the sidecar may pin for a public model field."""
        sidecar = self.sdcpp
        if not isinstance(sidecar, Mapping):
            return set()
        model_fields = sidecar.get("model_fields")
        if not isinstance(model_fields, Mapping) or str(field_key) not in model_fields:
            return set()
        slot = str(model_fields[str(field_key)])
        names: set[str] = set()

        def collect(model: Any) -> None:
            if not isinstance(model, Mapping):
                return
            models = model.get("models")
            if not isinstance(models, Mapping):
                return
            value = models.get(slot)
            if isinstance(value, str) and value.strip():
                names.add(value)
                names.add(value.rsplit("/", 1)[-1])

        collect(sidecar.get("model"))
        defaults = sidecar.get("defaults")
        if isinstance(defaults, Mapping):
            collect(defaults.get("model"))
        for option in sidecar_model_options(sidecar):
            collect(option.get("model"))
        return names

    def normalize_params_for_engine(
        self,
        params: Mapping[str, Any],
        engine_id: str | None = None,
    ) -> dict[str, Any]:
        """Translate a stale model pick to the active engine's default.

        A saved job, recipe or Studio item can carry a checkpoint from the
        other local engine. When the value is a model choice known to either
        engine (or blank), use the active engine's default checkpoint instead
        of rejecting the job; an unrecognised value stays in place so
        validation still rejects it.
        """
        normalized = dict(params or {})
        engine = str(engine_id or current_engine()).strip().lower()
        with engine_context(engine):
            active_fields = {
                str(field.get("key")): field
                for field in self.public_fields(engine)
                if isinstance(field, Mapping) and field.get("key")
            }
        if not active_fields:
            return normalized
        other_select_values: dict[str, set[str]] = {}
        for candidate in self.supported_engines():
            if candidate == engine:
                continue
            with engine_context(candidate):
                candidate_fields = self.public_fields(candidate)
            for candidate_field in candidate_fields:
                if (
                    not isinstance(candidate_field, Mapping)
                    or candidate_field.get("type") != "select"
                ):
                    continue
                key = str(candidate_field.get("key") or "")
                options = candidate_field.get("options") or []
                if key and isinstance(options, (list, tuple)):
                    other_select_values.setdefault(key, set()).update(
                        str(option) for option in options
                    )
        for key, field_spec in active_fields.items():
            if field_spec.get("type") != "select" or key not in normalized:
                continue
            value = normalized[key]
            options = [str(option) for option in field_spec.get("options", [])]
            if value not in ("", None) and (not options or str(value) in options):
                continue
            recognized = self.native_model_names(key)
            recognized.update(other_select_values.get(key, set()))
            if value not in ("", None) and str(value) not in recognized:
                continue
            fallback = _select_field_default(field_spec, options)
            if fallback is None:
                normalized.pop(key, None)
            else:
                normalized[key] = fallback
        return normalized

    def public(self, engine_id: str | None = None) -> dict[str, Any]:
        engine = str(engine_id or current_engine()).strip().lower()
        engines = self.supported_engines()
        availability: dict[str, Any] = {}
        active_selected_option: dict[str, Any] | None = None
        for candidate in engines:
            with engine_context(candidate):
                selected_option, missing = self.selected_model_option(candidate)
                availability[candidate] = {
                    "supported": True,
                    "available": self.available(),
                    "missing_models": missing,
                    "requires_models": self.requirements_for_engine(candidate),
                    "selected_option": (selected_option.get("id") if selected_option else None),
                    "model_options": [
                        {
                            "id": option.get("id"),
                            "requires_models": list(option.get("requires_models") or []),
                        }
                        for option in self.model_options_for_engine(candidate)
                    ],
                    **self.qualification_for_engine(candidate),
                }
                if candidate == engine:
                    active_selected_option = selected_option
        with engine_context(engine):
            active_available = self.available()
            active_missing = self.missing_models()
        active_fields = self.public_fields(engine)
        active_defaults = copy.deepcopy(self.defaults)
        selected_model: str | None = None
        selected_option_id = (
            active_selected_option.get("id")
            if isinstance(active_selected_option, Mapping)
            else None
        )
        if (
            engine == "stable_diffusion_cpp"
            and isinstance(active_selected_option, Mapping)
        ):
            option_model = active_selected_option.get("model")
            if isinstance(option_model, Mapping):
                option_models = option_model.get("models")
                model_fields = (
                    self.sdcpp.get("model_fields")
                    if isinstance(self.sdcpp, Mapping)
                    else None
                )
                if isinstance(option_models, Mapping) and isinstance(
                    model_fields, Mapping
                ):
                    for field_key, slot in model_fields.items():
                        value = option_models.get(str(slot))
                        if not isinstance(value, str) or not value.strip():
                            continue
                        if selected_model is None:
                            selected_model = value
                        active_defaults[str(field_key)] = value.rsplit("/", 1)[-1]
        qualification = self.qualification_for_engine(engine)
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
            "experimental": qualification.get("experimental", False),
            "qualification": qualification,
            "selected_option": selected_option_id,
            "selected_model": selected_model,
            "notes": self.notes,
            "utility": self.utility,
            "prompt_optional": self.prompt_optional,
            "prompt_hex_colors": self.prompt_hex_colors,
            "tier": self.tier,
            "default_backend": self.default_backend,
            "estimate_usd": self.estimate_usd,
            "max_usd": self.max_usd,
            "nsfw_allowed": self.nsfw_allowed,
            "rating": self.rating,
            "modes": self.modes,
            "fields": active_fields,
            "defaults": active_defaults,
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
                    prompt_hex_colors=bool(manifest.get("prompt_hex_colors", False)),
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


def _select_field_default(
    field: dict[str, Any],
    options: list[str] | None = None,
) -> Any:
    choices = [
        str(item) for item in (options if options is not None else field.get("options", []))
    ]
    default = field.get("default")
    if (
        default is not None
        and str(default) != ""
        and (not choices or str(default) in choices)
    ):
        return default
    return choices[0] if choices else None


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
    engine = current_engine()
    fields = profile.public_fields(engine)
    values: dict[str, Any] = dict(profile.defaults)
    for spec in fields:
        key = spec.get("key")
        if key and spec.get("default") is not None:
            values[key] = spec["default"]
    values.update(params or {})
    values["prompt"] = prompt
    values["negative"] = negative

    for spec in fields:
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
        if spec.get("type") == "select":
            options = [str(option) for option in spec.get("options", [])]
            value = str(values[key])
            native_names = getattr(profile, "native_model_names", None)
            if (
                options
                and value not in options
                and engine == "comfyui"
                and callable(native_names)
                and value in native_names(str(key))
            ):
                # Native-only model choices are dropped on ComfyUI so a rerun
                # keeps the graph's compatible checkpoint instead of sending a
                # filename ComfyUI cannot load.
                values.pop(key, None)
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
