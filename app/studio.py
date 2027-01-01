"""Studio projects: draft a direction, lock it, then produce related items.

A project is the editorial layer above jobs. Jobs stay the unit of execution;
`projects` holds the anchor (the locked direction) and `project_items` holds the
board of things to make. Generation still flows through the one job path in
`app/main.py`, so validation, LoRA resolution, premium accounting and webhooks
never fork.
"""
from __future__ import annotations

import json
import math
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import color_palette, config, db, overlays, prompt_style, rating_policy

MAX_ITEMS = 200

LASSO_MIN_POINTS = 3
LASSO_MAX_POINTS = 256
LASSO_MIN_AREA = 0.0001
#: Points round to four decimals, so a straight stroke wanders a fraction of a
#: step; allow that much deviation around the fitted line before rejecting it.
LASSO_COLLINEAR_TOLERANCE = 0.0002
LASSO_MIN_SIDE = 0.01

VIDEO_SUFFIXES = {"mp4", "webm", "mov", "gif"}

#: Values `continue_from` may take. `edit` keeps the medium of the anchor,
#: `seed` re-rolls the same prompt and seed, and `animate` turns a locked still
#: into a clip (image project → video item).
CONTINUATIONS = {"edit", "seed", "animate"}

#: Named cast roles. The role is editorial: hints reach the prompt the same way.
ASSET_ROLES = {"character", "style", "location", "prop"}

DEFAULT_SETTINGS: dict[str, Any] = {
    "draft_profile": "sdxl_fast",
    "produce_profile": "flux3_edit",
    "animate_profile": "wan_i2v",
    "continue_from": "edit",
    "output_media": "image",
    "seed_mode": "anchor",
    "reference_order": "anchor-first",
    "presets": {},
    "params": {},
    "loras": [],
    "lora_mode": "",
    "negative": "",
    "prompt_suffix": "",
    "batch_paused": False,
    "description": "",
    "palette": None,
    "pins": [],
}


DEFAULT_TEMPLATE = "single"

# Ids of the earlier, subject-specific starters, so existing projects keep resolving.
LEGACY_TEMPLATE_IDS = {
    "free": "single",
    "hero": "single",
    "character": "series",
    "comic": "series",
    "character_sheet": "series",
    "environment": "series",
    "storyboard": "series",
    "video_free": "clip",
    "video": "clip_series",
    "animation": "clip_series",
    "shot_sequence": "clip_series",
    "motion_cycle": "clip_series",
}


class StudioError(ValueError):
    """A studio request that cannot be honoured."""


def _templates_dir() -> Path:
    return config.STUDIO_TEMPLATES_DIR


def load_templates(
    *,
    policy: rating_policy.RatingPolicy | None = None,
) -> list[dict[str, Any]]:
    plan = overlays.load_plan()
    overlays.validate_resource(plan, "studio")
    paths = [(path, False) for path in overlays.json_files(_templates_dir())]
    for root in plan.roots("studio"):
        paths.extend((path, True) for path in overlays.json_files(root / "templates"))
    templates: dict[str, dict[str, Any]] = {}
    for path, from_overlay in paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict) or not data.get("id"):
            continue
        if not (policy or rating_policy.current()).allows(
            str(data.get("rating") or "public"),
            "overlay" if from_overlay else "core",
        ):
            continue
        data.setdefault("name", data["id"].replace("-", " ").title())
        data.setdefault("kind", "image")
        data.setdefault("template", data["id"])
        data.setdefault("settings", {})
        data.setdefault("items", [])
        if not isinstance(data["items"], list):
            data["items"] = []
        if not isinstance(data["settings"], dict):
            data["settings"] = {}
        data.setdefault("description", "")
        data.setdefault("layout", "grid")
        data["rating"] = str(data.get("rating") or "public")
        data["origin"] = "overlay" if from_overlay else "core"
        data["export"] = data.get("export") or "image"
        data["samples"] = [] if from_overlay else _normalize_samples(data.get("samples"))
        templates[str(data["id"])] = data
    return list(templates.values())


def _normalize_samples(raw: Any) -> list[dict[str, Any]]:
    """Template preview media, resolved to URLs under /studio-samples/."""
    if not isinstance(raw, list):
        return []
    samples: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        file = str(entry.get("file") or "").strip()
        served_file = _sample_url_path(file)
        if served_file is None:
            continue
        sample: dict[str, Any] = {
            "label": str(entry.get("label") or ""),
            "media": "video" if entry.get("media") == "video" else "image",
            "url": f"/studio-samples/{served_file}",
        }
        poster = str(entry.get("poster") or "").strip()
        served_poster = _sample_url_path(poster)
        if served_poster:
            sample["poster_url"] = f"/studio-samples/{served_poster}"
        samples.append(sample)
    return samples


def _sample_url_path(raw: str) -> str | None:
    if not raw or raw.startswith("/") or "\0" in raw:
        return None
    text = raw.replace("\\", "/")
    if "\\" in raw or text != raw:
        return None
    try:
        root = config.STUDIO_SAMPLES_DIR.resolve()
        source = (root / text).resolve()
        relative = source.relative_to(root)
        if not source.is_file():
            return None
    except (OSError, RuntimeError, ValueError):
        return None
    return "/".join(quote(part, safe="") for part in relative.parts)


def get_template(
    template_id: str,
    *,
    policy: rating_policy.RatingPolicy | None = None,
) -> dict[str, Any] | None:
    template_id = LEGACY_TEMPLATE_IDS.get(template_id, template_id)
    return next(
        (item for item in load_templates(policy=policy) if item["id"] == template_id),
        None,
    )


def _settings(template: dict[str, Any], overrides: dict[str, Any] | None) -> dict[str, Any]:
    merged = {**DEFAULT_SETTINGS, "presets": {}, "params": {}, "loras": [], "pins": []}
    for source in (template.get("settings") or {}, overrides or {}):
        if isinstance(source, dict):
            for key, value in source.items():
                if key in {"params", "presets"} and isinstance(value, dict):
                    merged[key] = {**(merged.get(key) or {}), **value}
                elif key == "loras" and isinstance(value, list):
                    merged[key] = value
                else:
                    merged[key] = value
    if "palette" in merged:
        try:
            palette = color_palette.normalize(merged["palette"])
        except color_palette.PaletteError as exc:
            raise StudioError(str(exc)) from exc
        if palette is None:
            merged.pop("palette", None)
        else:
            merged["palette"] = palette
    kind = str(template.get("kind") or "image")
    if kind in {"image", "video"} and not (overrides or {}).get("output_media"):
        merged["output_media"] = kind
    return merged


def output_media(project: dict[str, Any]) -> str:
    """The medium the board produces: video only for video (and mixed) projects."""
    if str(project.get("kind") or "image") in {"video", "mixed"}:
        return "video"
    settings = project.get("settings") or {}
    remember = str(settings.get("output_media") or "")
    return remember if remember in {"image", "video"} else "image"


def media_kind(path: str | None) -> str:
    suffix = str(path or "").rsplit(".", 1)[-1].lower()
    return "video" if suffix in VIDEO_SUFFIXES else "image"


def _locked_media(job: dict[str, Any], upload: dict[str, Any]) -> str:
    output = (job.get("outputs") or [""])[0]
    if output:
        return media_kind(output)
    return str(upload.get("kind") or "image")


def create_project(
    name: str,
    template_id: str = DEFAULT_TEMPLATE,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    template = get_template(template_id)
    if template is None:
        raise StudioError(f"Unknown studio template: {template_id}")
    project_id = uuid.uuid4().hex
    merged = _settings(template, settings)
    if not merged.get("description"):
        merged["description"] = template.get("description", "")
    db.create_project({
        "id": project_id,
        "name": (name or "").strip()[:80] or "Untitled project",
        "kind": template.get("kind", "image"),
        "template": template["id"],
        "settings": merged,
    })
    specs = template.get("items") or []
    if specs:
        add_items(project_id, specs)
    return db.get_project(project_id)  # type: ignore[return-value]


def _merge_snippet(prompt: str, addition: str) -> str:
    """Append a snippet unless it is already there, trimming stray commas."""
    addition = str(addition or "").strip()
    if not addition or addition.lower() in prompt.lower():
        return prompt
    return f"{prompt.rstrip().rstrip(',')}, {addition}" if prompt.strip() else addition


def _selected_assets(project_id: str, asset_ids: list[str]) -> list[dict[str, Any]]:
    """Resolve item asset ids to live cast rows, keeping the chosen order."""
    if not asset_ids:
        return []
    by_id = {asset["id"]: asset for asset in db.list_project_assets(project_id)}
    return [by_id[asset_id] for asset_id in asset_ids if asset_id in by_id]


def add_items(project_id: str, specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    project = db.get_project(project_id)
    if not project:
        raise StudioError("Project not found")
    if not isinstance(specs, list) or not specs:
        raise StudioError("Add at least one item")
    if db.count_project_items(project_id) + len(specs) > MAX_ITEMS:
        raise StudioError(f"A project holds at most {MAX_ITEMS} items")
    position = db.next_item_position(project_id)
    created: list[dict[str, Any]] = []
    for spec in specs:
        if not isinstance(spec, dict):
            raise StudioError("Each item must be an object")
        references = spec.get("reference_ids") or []
        if not isinstance(references, list):
            raise StudioError("reference_ids must be a list")
        assets = spec.get("asset_ids") or []
        if not isinstance(assets, list):
            raise StudioError("asset_ids must be a list")
        params = spec.get("params") or {}
        if not isinstance(params, dict):
            raise StudioError("params must be an object")
        params = clean_item_params(params)
        created.append(db.create_project_item({
            "id": uuid.uuid4().hex,
            "project_id": project_id,
            "position": position,
            "kind": str(spec.get("kind") or "item")[:24],
            "label": str(spec.get("label") or "")[:80],
            "prompt": str(spec.get("prompt") or "")[:8000],
            "params": params,
            "reference_ids": [str(ref) for ref in references if str(ref).strip()],
            "asset_ids": [str(ref) for ref in assets if str(ref).strip()],
            "profile": str(spec.get("profile") or "").strip()[:100],
        }))
        position += 1
    db.touch_project(project_id)
    return created


def anchor_from_job(job: dict[str, Any], upload: dict[str, Any], continuation: str) -> dict[str, Any]:
    params = dict(job.get("params") or {})
    params.pop("style", None)
    prompt, negative = prompt_style.user_parts(job)
    presets = params.pop("presets", {}) or {}
    loras = params.pop("loras", []) or []
    params.pop("lora_mode", None)
    params.pop("trigger_injected", None)
    seed = params.get("seed")
    if seed in (-1, "-1"):
        seed = None
    output = (job.get("outputs") or [""])[0]
    return {
        "job_id": job["id"],
        "upload_id": upload["id"],
        "output": output,
        "media": _locked_media(job, upload),
        "prompt": prompt,
        "negative": negative,
        "seed": seed,
        "profile": job["profile"],
        "presets": presets,
        "params": params,
        "loras": loras,
        "lora_mode": "manual" if loras else "off",
        "continuation": continuation if continuation in CONTINUATIONS else "edit",
        "locked_at": db.now_iso(),
    }


def lock(project_id: str, job: dict[str, Any], upload: dict[str, Any],
         continuation: str | None = None) -> dict[str, Any]:
    project = db.get_project(project_id)
    if not project:
        raise StudioError("Project not found")
    settings = dict(project.get("settings") or {})
    chosen = str(continuation or settings.get("continue_from") or "edit").lower()
    if chosen not in CONTINUATIONS:
        raise StudioError("continue_from must be 'edit', 'seed' or 'animate'")
    anchor_media = _locked_media(job, upload)
    if str(project.get("kind") or "image") == "image" and anchor_media == "video":
        raise StudioError(
            "This is an image project, so its direction must be a still. "
            "Make a video project to lock a clip."
        )
    if chosen == "animate" and anchor_media != "image":
        # A previous still lock can leave "animate" in the settings; a clip
        # anchor simply continues as an edit instead of dead-ending the lock.
        chosen = "edit"
    settings["continue_from"] = chosen
    anchor = anchor_from_job(job, upload, chosen)
    return db.update_project(project_id, anchor=anchor, settings=settings, stage="locked")


def unlock(project_id: str) -> dict[str, Any]:
    project = db.get_project(project_id)
    if not project:
        raise StudioError("Project not found")
    return db.update_project(project_id, anchor={}, stage="draft")


def set_batch_paused(project_id: str, paused: bool) -> dict[str, Any]:
    """Hold or release queued Batch Edit takes without interrupting the active one."""
    project = db.get_project(project_id)
    if not project:
        raise StudioError("Project not found")
    settings = dict(project.get("settings") or {})
    if str(settings.get("workflow") or "") != "edit":
        raise StudioError("Batch pause is only available on Batch Edit projects")
    settings["batch_paused"] = bool(paused)
    updated = db.update_project(project_id, settings=settings)
    if updated is None:
        raise StudioError("Project not found")
    return updated


def recipe_look_params(item: dict[str, Any], recipe: dict[str, Any]) -> dict[str, Any]:
    """Copy a recipe's look into item params, keeping the item's area and palette."""
    existing = item.get("params") if isinstance(item.get("params"), dict) else {}
    params = dict(recipe.get("params") or {})
    for key in (
        "presets", "loras", "lora_mode", "negative", "prompt_suffix",
        "style", "style_negative", "region", "region_edit", "palette",
        "palette_grade",
    ):
        params.pop(key, None)
    params["presets"] = {
        str(key): str(value)
        for key, value in (recipe.get("presets") or {}).items()
    }
    params["loras"] = [
        {"id": str(entry.get("id")), "weight": float(entry.get("weight") or 0.8)}
        for entry in (recipe.get("loras") or [])
        if isinstance(entry, dict) and entry.get("id")
    ]
    params["lora_mode"] = str(recipe.get("lora_mode") or "off")
    params["negative"] = str(recipe.get("negative") or "")
    params["style"] = str(recipe.get("style") or "")
    params["style_negative"] = str(recipe.get("style_negative") or "")
    region = existing.get("region")
    if region:
        params["region"] = region
    if "palette" in existing:
        params["palette"] = existing["palette"]
    return clean_item_params(params)


def _upload_kind(upload_id: str | None) -> str | None:
    if not upload_id:
        return None
    record = db.get_upload(upload_id)
    return (record or {}).get("kind")


def _last_chosen_upload(project_id: str, position: int, kind: str | None = None) -> str | None:
    previous = [
        item for item in db.list_project_items(project_id)
        if item["position"] < position and item.get("chosen_upload_id")
    ]
    for item in reversed(previous):
        upload_id = item["chosen_upload_id"]
        if kind is None or _upload_kind(upload_id) == kind:
            return upload_id
    return None


def _profile_specs(profile: Any) -> dict[str, dict[str, Any]]:
    """Declared fields of the target profile, keyed by param name."""
    if not hasattr(profile, "public_fields"):
        return {}
    fields = profile.public_fields() or []
    return {
        str(field["key"]): field
        for field in fields
        if isinstance(field, dict) and field.get("key")
    }


def _fits_field(spec: dict[str, Any], value: Any) -> bool:
    try:
        if spec.get("type") == "int":
            number: float = int(value)
        elif spec.get("type") == "float":
            number = float(value)
        else:
            return True
    except (TypeError, ValueError):
        return False
    if "min" in spec and number < spec["min"]:
        return False
    return not ("max" in spec and number > spec["max"])


def _portable_anchor_params(anchor_params: dict[str, Any], profile: Any) -> dict[str, Any]:
    """Keep only anchor values the target profile declares and accepts.

    The anchor is a snapshot of another profile: a 1328px Qwen still or a
    960px clip cannot drive Wan I2V or VACE, which cap at 1280 and 832. Dropping
    the value lets the target's own presets and defaults derive geometry in its
    terms instead of failing the request with a range error.
    """
    specs = _profile_specs(profile)
    if not specs:
        return dict(anchor_params)
    return {
        key: value
        for key, value in anchor_params.items()
        if key in specs and _fits_field(specs[key], value)
    }


def _portable_presets(presets: dict[str, Any], profile: Any) -> dict[str, Any]:
    """Drop preset picks the target profile has no option for.

    Studio drafts use one profile and produce with another; an SDXL "high"
    quality has no Wan equivalent, and a stale pick would fail resolution
    instead of falling back to that axis's default.
    """
    axes = getattr(profile, "presets", None)
    if not isinstance(axes, dict) or not axes:
        return dict(presets)
    kept: dict[str, Any] = {}
    for axis, value in presets.items():
        spec = axes.get(axis)
        options = (spec.get("options") or {}) if isinstance(spec, dict) else {}
        if not options or value in options:
            kept[axis] = value
    return kept


def _lasso_points(raw: Any) -> list[list[float]]:
    if not isinstance(raw, list):
        raise StudioError("region points must be a list")
    if not LASSO_MIN_POINTS <= len(raw) <= LASSO_MAX_POINTS:
        raise StudioError(
            f"region needs between {LASSO_MIN_POINTS} and {LASSO_MAX_POINTS} points"
        )
    points: list[list[float]] = []
    for point in raw:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise StudioError("each region point needs an x and y value")
        values: list[float] = []
        for value in point:
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                raise StudioError("region points must be finite numbers")
            if not 0.0 <= value <= 1.0:
                raise StudioError("region points must be between 0 and 1")
            values.append(round(float(value), 4))
        points.append(values)
    return points


def _polygon_area(points: list[list[float]]) -> float:
    """Positive area measure that stays non-zero for a self-intersecting outline."""
    x0, y0 = points[0]
    total = 0.0
    for index in range(1, len(points) - 1):
        x1, y1 = points[index]
        x2, y2 = points[index + 1]
        total += abs((x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)) / 2
    return total


def _polygon_is_collinear(points: list[list[float]]) -> bool:
    """True when every point sits within rounding noise of one straight line."""
    count = len(points)
    if count < 3:
        return True
    cx = sum(point[0] for point in points) / count
    cy = sum(point[1] for point in points) / count
    sxx = sum((point[0] - cx) ** 2 for point in points)
    syy = sum((point[1] - cy) ** 2 for point in points)
    sxy = sum((point[0] - cx) * (point[1] - cy) for point in points)
    angle = 0.5 * math.atan2(2 * sxy, sxx - syy)
    nx, ny = -math.sin(angle), math.cos(angle)
    return all(
        abs((point[0] - cx) * nx + (point[1] - cy) * ny) <= LASSO_COLLINEAR_TOLERANCE
        for point in points
    )


def normalize_region(raw: Any) -> dict[str, Any]:
    """Validate an area stored as fractions of the source image.

    A rectangle stores x/y/w/h directly. A free-drawn outline stores its
    points; the bounding box is derived from those points.
    """
    if not isinstance(raw, dict):
        raise StudioError("region must be a rectangle or a free-drawn shape")
    shape = raw.get("shape", "rect")
    if shape == "rect":
        try:
            x, y, w, h = (float(raw[key]) for key in ("x", "y", "w", "h"))
        except (KeyError, TypeError, ValueError) as exc:
            raise StudioError("region needs numeric x, y, w and h") from exc
        if not all(0.0 <= value <= 1.0 for value in (x, y, w, h)):
            raise StudioError("region values must be between 0 and 1")
        if w < 0.01 or h < 0.01 or x + w > 1.0001 or y + h > 1.0001:
            raise StudioError("region must be at least 1% wide and tall and stay inside the image")
        return {
            "shape": "rect",
            "x": round(x, 4),
            "y": round(y, 4),
            "w": round(min(w, 1.0 - x), 4),
            "h": round(min(h, 1.0 - y), 4),
            "source": str(raw.get("source") or "")[:120],
        }
    if shape != "lasso":
        raise StudioError("region must be a rectangle or a free-drawn shape")
    points = _lasso_points(raw.get("points"))
    if _polygon_area(points) < LASSO_MIN_AREA or _polygon_is_collinear(points):
        raise StudioError("region must enclose an area")
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    x = round(min(xs), 4)
    y = round(min(ys), 4)
    w = round(max(xs) - min(xs), 4)
    h = round(max(ys) - min(ys), 4)
    if w < LASSO_MIN_SIDE or h < LASSO_MIN_SIDE:
        raise StudioError("region must be at least 1% wide and tall")
    return {
        "shape": "lasso",
        "points": points,
        "x": x,
        "y": y,
        "w": w,
        "h": h,
        "source": str(raw.get("source") or "")[:120],
    }


def clean_item_params(params: dict[str, Any]) -> dict[str, Any]:
    """Item params as stored: a `region` is validated, or dropped when empty."""
    cleaned = dict(params)
    if "region" in cleaned:
        if cleaned["region"] in (None, {}):
            del cleaned["region"]
        else:
            cleaned["region"] = normalize_region(cleaned["region"])
    if "palette" in cleaned:
        try:
            palette = color_palette.normalize_override(cleaned["palette"])
        except color_palette.PaletteError as exc:
            raise StudioError(str(exc)) from exc
        if palette is None:
            cleaned.pop("palette", None)
        else:
            cleaned["palette"] = palette
    return cleaned


def resolve_generation(
    project: dict[str, Any],
    item: dict[str, Any],
    profile: Any,
    reference_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Merge anchor → project defaults → item overrides for one generation."""
    anchor = project.get("anchor") or {}
    settings = project.get("settings") or {}
    item_params = dict(item.get("params") or {})
    explicit_seed = item_params.get("seed") if "seed" in item_params else None
    # The marked area is applied by the caller (crop, edit, composite), not by a workflow param.
    item_params.pop("region", None)

    has_item_palette = "palette" in item_params
    raw_item_palette = item_params.pop("palette", None)
    raw_project_palette = settings.get("palette")
    try:
        project_palette = (
            color_palette.normalize(raw_project_palette)
            if raw_project_palette not in (None, {})
            else None
        )
    except color_palette.PaletteError as exc:
        raise StudioError(str(exc)) from exc
    if has_item_palette:
        try:
            override = color_palette.normalize_override(raw_item_palette)
        except color_palette.PaletteError as exc:
            raise StudioError(str(exc)) from exc
        if override is False:
            palette = None
        elif override is None:
            palette = project_palette
        else:
            palette = override
    else:
        palette = project_palette

    presets = item_params.pop("presets", None)
    if not isinstance(presets, dict):
        preset_source = settings.get("presets")
        if not isinstance(preset_source, dict) or not preset_source:
            preset_source = anchor.get("presets")
        presets = dict(preset_source) if isinstance(preset_source, dict) else {}
    presets = _portable_presets(presets, profile)
    loras = item_params.pop("loras", None)
    if not isinstance(loras, list):
        loras = settings.get("loras") or anchor.get("loras") or []
    if not isinstance(loras, list):
        loras = []
    lora_mode = item_params.pop("lora_mode", None)
    if not lora_mode:
        lora_mode = settings.get("lora_mode") or anchor.get("lora_mode") or "off"
    lora_mode = str(lora_mode)
    negative = item_params.pop("negative", None)
    if negative is None:
        negative = settings.get("negative") or anchor.get("negative") or ""
    negative = str(negative)
    has_item_style = "style" in item_params or "prompt_suffix" in item_params
    if "style" in item_params:
        item_style = item_params.pop("style")
    else:
        item_style = item_params.pop("prompt_suffix", None)
    item_params.pop("prompt_suffix", None)
    item_style_negative = item_params.pop("style_negative", None)
    style = str(item_style or "").strip()
    style_negative = str(item_style_negative or "").strip()

    assets = _selected_assets(project["id"], list(item.get("asset_ids") or []))
    for asset in assets:
        if asset.get("negative"):
            negative = _merge_snippet(negative, asset["negative"])

    anchor_params = anchor.get("params")
    if not isinstance(anchor_params, dict):
        anchor_params = {}
    anchor_params = _portable_anchor_params(anchor_params, profile)
    anchor_params.pop("palette", None)
    settings_params = settings.get("params")
    if not isinstance(settings_params, dict):
        settings_params = {}
    settings_params = {key: value for key, value in settings_params.items() if key != "palette"}
    params = dict(anchor_params)
    params.update(settings_params)
    params.update(item_params)

    seed_mode = str(settings.get("seed_mode") or "anchor")
    if explicit_seed is not None:
        params["seed"] = explicit_seed
    elif seed_mode == "random":
        params["seed"] = -1
    elif seed_mode == "fixed":
        params["seed"] = settings.get("seed", anchor.get("seed", -1))
    elif anchor.get("seed") is not None:
        params["seed"] = anchor["seed"]

    item_prompt = str(item.get("prompt") or "").strip()
    if item_prompt:
        prompt = item_prompt
        if not has_item_style:
            suffix = str(settings.get("prompt_suffix") or "").strip()
            if suffix and suffix.lower() not in prompt.lower():
                prompt = f"{prompt.rstrip().rstrip(',')}, {suffix}"
    else:
        prompt = anchor.get("prompt") or ""
    for asset in assets:
        prompt = _merge_snippet(prompt, asset.get("prompt") or "")

    limit = profile.max_inputs() if hasattr(profile, "max_inputs") else 0
    input_kind = profile.input_kind() if hasattr(profile, "input_kind") else None
    refs: list[str] = []
    if limit:
        if reference_ids is not None:
            refs = [str(ref) for ref in reference_ids if str(ref).strip()]
            if input_kind:
                for ref in refs:
                    if _upload_kind(ref) != input_kind:
                        raise StudioError(
                            f"{profile.id} needs {input_kind} references, "
                            f"and {ref[:8]} is not one"
                        )
        else:
            own = item.get("chosen_upload_id")
            if own and input_kind and _upload_kind(own) != input_kind:
                own = None
            previous = own or _last_chosen_upload(
                project["id"], int(item.get("position") or 0), input_kind
            )
            anchor_ref = anchor.get("upload_id")
            if anchor_ref and input_kind and _upload_kind(anchor_ref) != input_kind:
                anchor_ref = None
            order = str(settings.get("reference_order") or "anchor-first")
            ordered = [previous, anchor_ref] if order == "previous-first" else [anchor_ref, previous]
            refs = [ref for ref in ordered if ref]
        for asset in assets:
            upload = asset.get("upload_id")
            if not upload:
                continue
            if input_kind and _upload_kind(upload) != input_kind:
                continue
            refs.append(upload)
        for pin in settings.get("pins") or []:
            pin = str(pin).strip()
            if not pin:
                continue
            if input_kind and _upload_kind(pin) != input_kind:
                continue
            refs.append(pin)
        seen: list[str] = []
        for ref in refs:
            if ref not in seen:
                seen.append(ref)
        refs = seen[:limit]
        if not refs and profile.max_inputs() and not getattr(profile, "prompt_optional", False):
            raise StudioError(
                f"Profile {profile.id} needs a reference; lock a direction or attach one"
            )

    return {
        "profile": profile.id,
        "prompt": prompt.strip(),
        "negative": negative,
        "style": style,
        "style_negative": style_negative,
        "params": params,
        "presets": presets,
        "loras": loras,
        "lora_mode": lora_mode,
        "reference_ids": refs,
        "seed_mode": seed_mode,
        "palette": palette,
    }


def item_pending(item: dict[str, Any], latest: dict[str, Any] | None, active: bool) -> bool:
    """Whether a board item still needs a take.

    An item waits when nothing is accepted, no take is queued or running (`active`,
    judged over all of the item's takes), and it has no take or its latest failed.
    This is the one decision behind Run pending and the board's pending count.
    """
    if item.get("chosen_job_id") or active:
        return False
    return latest is None or latest.get("status") in {"failed", "cancelled", "interrupted"}


def stitch_job_ids(project_id: str) -> list[str]:
    """Accepted takes in board order that produced a clip, ready to join."""
    return [job["id"] for job in accepted_jobs(project_id, "video")]


def accepted_jobs(project_id: str, kind: str | None = None) -> list[dict[str, Any]]:
    """The accepted take of every item, in board order, optionally by media."""
    jobs: list[dict[str, Any]] = []
    for item in db.list_project_items(project_id):
        job_id = item.get("chosen_job_id")
        if not job_id:
            continue
        job = db.get_job(job_id)
        if not job or job.get("status") != "succeeded":
            continue
        output = (job.get("outputs") or [""])[0]
        if not output:
            continue
        if kind and media_kind(output) != kind:
            continue
        jobs.append(job)
    return jobs


def project_kind(jobs: list[dict[str, Any]]) -> str:
    kinds = set()
    for job in jobs:
        for output in job.get("outputs") or []:
            kinds.add(media_kind(output))
    if kinds == {"image"}:
        return "image"
    if kinds == {"video"}:
        return "video"
    return "mixed" if kinds else "image"


def import_sessions() -> dict[str, Any]:
    """Turn legacy session tags into projects once. Idempotent by session name."""
    existing = {
        (project.get("settings") or {}).get("legacy_session")
        for project in db.list_projects(limit=500)
    }
    imported: list[dict[str, Any]] = []
    skipped: list[str] = []
    for session in db.list_sessions(limit=200):
        name = session["session"]
        if name in existing:
            skipped.append(name)
            continue
        jobs = session.get("items") or []
        project = create_project(
            name,
            template_id=DEFAULT_TEMPLATE,
            settings={"legacy_session": name},
        )
        db.update_project(project["id"], kind=project_kind(jobs))
        db.attach_session_jobs(name, project["id"])
        created = 0
        for job in jobs:
            if created >= MAX_ITEMS:
                break
            if job.get("status") != "succeeded":
                continue
            fresh = db.get_job(job["id"]) or {}
            if fresh.get("project_id") != project["id"]:
                continue
            item = db.create_project_item({
                "id": uuid.uuid4().hex,
                "project_id": project["id"],
                "position": db.next_item_position(project["id"]),
                "kind": "item",
                "label": (job.get("title") or "Imported take")[:80],
                "prompt": job.get("prompt", ""),
                "chosen_job_id": job["id"],
                "status": "succeeded",
            })
            db.update_job(job["id"], item_id=item["id"])
            created += 1
        imported.append({"id": project["id"], "name": name, "jobs": len(jobs)})
    return {"imported": imported, "skipped": skipped}
