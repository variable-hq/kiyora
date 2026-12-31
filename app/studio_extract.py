"""Prompt-driven transparent cut-outs for Studio Cast members."""
from __future__ import annotations

import io
import re
from collections.abc import Callable, Iterable
from typing import Any

from PIL import Image, ImageChops, ImageDraw

from . import postprocess, region_edit

TARGET_MAX = 200
NAME_MAX = 60
MIN_COVERAGE = 0.005
ALPHA_FLOOR = 8
TRIM_MARGIN = 4
MATTE = (128, 128, 128)

TARGET_MISSING = 'Name what to extract, for example "the red chair".'
NO_AREA = "Mark an area around what to extract first."
TARGET_TOO_LONG = "Keep the target under 200 characters."
REMBG_MISSING = (
    "Extract needs background removal. Install the optional postprocess extra "
    "(rembg), then restart Kiyora."
)
NOTHING_ISOLATED = (
    "Nothing was isolated. Draw a tighter area or name the target more precisely."
)
NOT_READY = (
    "Background removal could not start: {reason}. "
    "Check the postprocess extra and try again."
)
LOCAL_ONLY = "Extract runs on local backends only."

INSTRUCTION = (
    "Isolate {target} from the first image. Show only {target}, unchanged in shape, "
    "colour, texture, size and position, on a plain flat light grey background. "
    "Remove everything else."
)
EXTRACT_AREA_HINT = (
    "The first image is a crop of the whole picture shown in the second image. "
    "Work only from the first image."
)
EXTRACT_SINGLE_HINT = "This image is a crop of a larger picture."


class ExtractError(ValueError):
    """An extraction request or output that cannot be used."""


def clean_target(raw: object) -> str:
    target = " ".join(str(raw or "").split())
    if not target:
        raise ExtractError(TARGET_MISSING)
    if len(target) > TARGET_MAX:
        raise ExtractError(TARGET_TOO_LONG)
    return target


def instruction(target: str) -> str:
    return INSTRUCTION.format(target=target)


def cast_name(target: str, existing: Iterable[str]) -> str:
    name = re.sub(r"^(?:the|a|an)\s+", "", str(target).strip(), count=1, flags=re.IGNORECASE)
    if not name:
        name = str(target).strip()
    name = name[:1].upper() + name[1:]
    name = name[:NAME_MAX].rstrip()
    taken = {str(value).strip().lower() for value in existing if str(value).strip()}
    if name.lower() not in taken:
        return name
    suffix_number = 2
    while True:
        suffix = f" {suffix_number}"
        stem = name[: NAME_MAX - len(suffix)].rstrip()
        candidate = f"{stem}{suffix}"
        if candidate.lower() not in taken:
            return candidate
        suffix_number += 1


def _padding_px(plan: dict[str, Any]) -> int:
    box = plan.get("box") or [0, 0, 0, 0]
    inner = plan.get("inner") or box
    if len(box) != 4 or len(inner) != 4:
        return 0
    gaps = (
        inner[0] - box[0],
        inner[1] - box[1],
        box[2] - inner[2],
        box[3] - inner[3],
    )
    return max(0, *(round(gap) for gap in gaps))


def _expanded_polygon(
    points: list[list[float]],
    source_size: tuple[int, int],
    box: list[int],
    box_size: tuple[int, int],
    radius: int,
) -> Image.Image:
    source_w, source_h = source_size
    left, top = box[:2]
    local = [
        (float(point[0]) * source_w - left, float(point[1]) * source_h - top)
        for point in points
    ]
    mask = Image.new("L", box_size, 0)
    draw = ImageDraw.Draw(mask)
    draw.polygon(local, fill=255)
    if radius > 0 and local:
        draw.line([*local, local[0]], fill=255, width=max(1, radius * 2), joint="curve")
    return mask


def _shape_gate(
    plan: dict[str, Any],
    box_size: tuple[int, int],
) -> Image.Image | None:
    region = plan.get("region") or {}
    points = region.get("points")
    if not points:
        return None
    polygon_mask = getattr(region_edit, "_polygon_mask", None)
    if polygon_mask is None:
        return None
    base = polygon_mask(plan, box_size, 1.5, 6)
    padding = _padding_px(plan)
    if padding <= 0:
        return base
    source_size = tuple(plan.get("source_size") or (0, 0))
    box = list(plan.get("box") or [0, 0, 0, 0])
    expanded = _expanded_polygon(points, source_size, box, box_size, padding)
    # Blend the soft base with a round-jointed stroke around the outline; a
    # large MaxFilter kernel becomes very slow at full crop size.
    return ImageChops.lighter(base, expanded)


def cut_out(
    generated: bytes,
    plan: dict[str, Any],
    *,
    remove: Callable[[Image.Image], Image.Image] | None = None,
) -> bytes:
    if remove is None:
        remove = postprocess.cut_out_image
    box = plan.get("box") or [0, 0, 0, 0]
    box_size = (max(1, int(box[2]) - int(box[0])), max(1, int(box[3]) - int(box[1])))
    try:
        image = Image.open(io.BytesIO(generated))
        image.load()
    except Exception as exc:
        raise ExtractError(f"Could not read the generated image: {exc}") from exc
    image = image.convert("RGB").resize(box_size, Image.Resampling.LANCZOS)
    try:
        removed = remove(image)
    except postprocess.PostprocessError:
        raise
    except Exception as exc:
        raise ExtractError(f"Background removal failed: {exc}") from exc
    rgba = removed.convert("RGBA")
    if rgba.size != box_size:
        raise ExtractError("Background removal returned an unexpected image size")

    gate = _shape_gate(plan, box_size)
    if gate is not None:
        alpha = ImageChops.multiply(rgba.getchannel("A"), gate)
        rgba.putalpha(alpha)

    alpha = rgba.getchannel("A")
    histogram = alpha.histogram()
    visible = sum(histogram[ALPHA_FLOOR + 1:])
    if visible / (box_size[0] * box_size[1]) < MIN_COVERAGE:
        raise ExtractError(NOTHING_ISOLATED)

    nonzero = alpha.point(lambda value: 255 if value > 0 else 0)
    rgb = Image.new("RGB", box_size, MATTE)
    rgb.paste(rgba.convert("RGB"), (0, 0), nonzero)
    matted = Image.merge("RGBA", (*rgb.split(), alpha))

    threshold = alpha.point(lambda value: 255 if value > ALPHA_FLOOR else 0)
    bbox = threshold.getbbox()
    if bbox is None:
        raise ExtractError(NOTHING_ISOLATED)
    trim = (
        max(0, bbox[0] - TRIM_MARGIN),
        max(0, bbox[1] - TRIM_MARGIN),
        min(box_size[0], bbox[2] + TRIM_MARGIN),
        min(box_size[1], bbox[3] + TRIM_MARGIN),
    )
    result = matted.crop(trim)
    buffer = io.BytesIO()
    result.save(buffer, "PNG", optimize=True)
    return buffer.getvalue()
