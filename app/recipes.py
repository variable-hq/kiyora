"""Recipes: saved output configurations (the 'custom presets' feature).

A recipe is the whole decision set: prompt, profile, preset picks, advanced
params, LoRA selection and mode, negative prompt, style template and style
negative. Storing the LoRA list is what lets a recipe carry your own trained
adapters into a repeatable one-click configuration.

References are stored as an ordered set of kinds, original names and, when
available, the upload id pointer. The image itself is never copied into the
recipe; applying the recipe reuses the upload while it still exists and falls
back to matching attached files by kind and name.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import config, db, prompt_style
from .logging_setup import log

MAX_RECIPES = 200


def _path() -> Path:
    return config.RECIPES_FILE


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "recipe"


def _normalize_style(entry: dict[str, Any]) -> dict[str, Any]:
    item = dict(entry)
    if item.get("style") is None and "prompt_suffix" in item:
        item["style"] = item.get("prompt_suffix") or ""
    item.pop("prompt_suffix", None)
    item.setdefault("style", "")
    item.setdefault("style_negative", "")
    return item


def public_recipe(recipe: dict[str, Any]) -> dict[str, Any]:
    """Return a response copy with the deprecated prompt_suffix alias.

    The stored recipe stays canonical. Styles containing the template
    placeholder cannot be represented as a legacy suffix, so the alias is
    omitted instead of returning an incompatible value.
    """
    item = dict(recipe)
    style = str(item.get("style") or "")
    if prompt_style.PLACEHOLDER in style:
        item.pop("prompt_suffix", None)
    else:
        item["prompt_suffix"] = style
    return item


def load() -> list[dict[str, Any]]:
    path = _path()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        log.exception("recipes_invalid path=%s error=%s", path, exc)
        return []
    entries = data.get("recipes", [])
    return [_normalize_style(entry) for entry in entries if isinstance(entry, dict)]


def save(recipes: list[dict[str, Any]]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"recipes": recipes[:MAX_RECIPES]}, indent=2) + "\n",
                    encoding="utf-8")


def _clean(payload: dict[str, Any]) -> dict[str, Any]:
    presets = payload.get("presets") or {}
    params = payload.get("params") or {}
    loras = payload.get("loras") or []
    references = payload.get("references") or []
    if not isinstance(references, list):
        references = []
    style = payload.get("style")
    if style is None:
        style = payload.get("prompt_suffix")
    return {
        "name": str(payload.get("name") or "Untitled").strip()[:80],
        "description": str(payload.get("description") or "").strip()[:300],
        "profile": str(payload.get("profile") or "").strip(),
        "presets": {str(k): str(v) for k, v in presets.items()},
        "params": {k: v for k, v in params.items()
                   if k not in {"loras", "lora_mode", "presets", "trigger_injected", "style", "prompt_suffix"}},
        "loras": [
            {"id": str(item.get("id")), "weight": float(item.get("weight") or 0.8)}
            for item in loras if isinstance(item, dict) and item.get("id")
        ],
        "references": [
            {
                "kind": str(item.get("kind") or "image")[:16],
                "name": str(item.get("name") or "")[:120],
                **(
                    {"upload_id": str(item.get("upload_id") or "").strip()[:64]}
                    if str(item.get("upload_id") or "").strip()
                    else {}
                ),
            }
            for item in references if isinstance(item, dict)
        ][:16],
        "lora_mode": str(payload.get("lora_mode") or "off"),
        "negative": str(payload.get("negative") or "")[:2000],
        "prompt": str(payload.get("prompt") or "")[:8000],
        "style": str(style or "").strip()[:prompt_style.STYLE_MAX],
        "style_negative": str(payload.get("style_negative") or "").strip()[:prompt_style.STYLE_NEGATIVE_MAX],
    }


def upsert(payload: dict[str, Any]) -> dict[str, Any]:
    if not payload.get("profile"):
        raise ValueError("A recipe needs a profile")
    recipes = load()
    recipe_id = str(payload.get("id") or "").strip()
    cleaned = _clean(payload)
    existing = next((r for r in recipes if r["id"] == recipe_id), None)
    if existing:
        existing.update(cleaned)
        existing["updated_at"] = _now()
        entry = existing
    else:
        entry = {
            "id": recipe_id or f"{_slug(cleaned['name'])}-{uuid.uuid4().hex[:6]}",
            **cleaned,
            "created_at": _now(),
            "updated_at": _now(),
        }
        recipes.append(entry)
    save(recipes)
    return entry


def delete(recipe_id: str) -> bool:
    recipes = load()
    remaining = [r for r in recipes if r["id"] != recipe_id]
    if len(remaining) == len(recipes):
        return False
    save(remaining)
    return True


def from_job(
    job: dict[str, Any],
    name: str | None = None,
    *,
    recipe_id: str | None = None,
    prompt: str | None = None,
) -> dict[str, Any]:
    existing = None
    if recipe_id:
        existing = next((item for item in load() if item.get("id") == recipe_id), None)
    params = dict(job.get("params") or {})
    params.pop("style", None)
    style_parts = prompt_style.job_style(job)
    saved_prompt, saved_negative = prompt_style.user_parts(job)
    if prompt is not None:
        saved_prompt = prompt
    if style_parts is not None:
        saved_style = style_parts["text"]
        saved_style_negative = style_parts["negative"]
    else:
        saved_style = (existing or {}).get("style", "")
        saved_style_negative = (existing or {}).get("style_negative", "")
    input_ids = list(job.get("inputs") or [])
    if not input_ids and job.get("input_id"):
        input_ids = [job["input_id"]]
    references = []
    for upload_id in input_ids:
        record = db.get_upload(upload_id) or {}
        references.append({
            "kind": record.get("kind") or "unknown",
            "name": record.get("original_name") or "",
            "upload_id": str(upload_id),
        })
    payload: dict[str, Any] = {
        "name": name or (existing or {}).get("name") or f"Recipe {job['id'][:6]}",
        "profile": job["profile"],
        "presets": params.pop("presets", {}),
        "params": params,
        "loras": params.pop("loras", []) or job.get("loras", []),
        "lora_mode": params.pop("lora_mode", job.get("lora_mode", "off")),
        "negative": saved_negative,
        "references": references,
        "description": (existing or {}).get("description") or f"Saved from job {job['id'][:8]}",
        "prompt": saved_prompt,
        "style": saved_style,
        "style_negative": saved_style_negative,
    }
    if recipe_id:
        payload["id"] = recipe_id
    return upsert(payload)
