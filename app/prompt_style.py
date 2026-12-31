"""Compose a recipe Style template and style negative with a user's prompt."""

from __future__ import annotations

import re
from typing import Any

PLACEHOLDER = "{prompt}"
STYLE_MAX = 2000
STYLE_NEGATIVE_MAX = 1000


def is_blank(text: str) -> bool:
    """Return True when text has no letter or digit of its own."""
    return not any(ch.isalnum() for ch in text)


def _clean_composed(text: str) -> str:
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+,", ",", text)
    text = re.sub(r",(?:\s*,)+", ",", text)
    return text.strip().strip(",").strip()


def compose_prompt(user_prompt: str, style: str) -> str:
    user = (user_prompt or "").strip()
    template = (style or "").strip()
    if not template:
        return user
    if PLACEHOLDER in template:
        if not user:
            return _clean_composed(template.replace(PLACEHOLDER, ""))
        return template.replace(PLACEHOLDER, user).strip()
    if not user:
        return template
    if template.lower() in user.lower():
        return user
    return f"{user.rstrip().rstrip(',')}, {template}"


def merge_negative(negative: str, style_negative: str) -> str:
    base = (negative or "").strip()
    extra = (style_negative or "").strip()
    if not extra:
        return base
    if not base:
        return extra
    if extra.lower() in base.lower():
        return base
    return f"{base.rstrip().rstrip(',')}, {extra}"


def job_style(job: dict[str, Any]) -> dict[str, str] | None:
    """Return a stored style record when it is intact."""
    params = job.get("params")
    parts = params.get("style") if isinstance(params, dict) else None
    if not isinstance(parts, dict):
        return None
    user_prompt = parts.get("user_prompt")
    user_negative = parts.get("user_negative")
    if not isinstance(user_prompt, str) or not isinstance(user_negative, str):
        return None
    return {
        "text": str(parts.get("text") or ""),
        "negative": str(parts.get("negative") or ""),
        "user_prompt": user_prompt,
        "user_negative": user_negative,
    }


def user_parts(job: dict[str, Any]) -> tuple[str, str]:
    """Return a job's own prompt and negative, without any style."""
    parts = job_style(job)
    if parts is not None:
        return parts["user_prompt"], parts["user_negative"]
    return str(job.get("prompt") or ""), str(job.get("negative") or "")


def style_record(
    user_prompt: str,
    user_negative: str,
    style: str,
    style_negative: str,
) -> dict[str, str] | None:
    text = (style or "").strip()
    negative = (style_negative or "").strip()
    if not text and not negative:
        return None
    return {
        "text": text,
        "negative": negative,
        "user_prompt": (user_prompt or "").strip(),
        "user_negative": (user_negative or "").strip(),
    }
