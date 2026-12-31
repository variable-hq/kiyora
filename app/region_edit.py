from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

PAD_RATIO = 0.15
PAD_MIN_PX = 16
TARGET_LONG_SIDE = (768, 1536)
SNAP = 16
LASSO_FEATHER_MAX = 4


class RegionEditError(ValueError):
    pass


@dataclass(frozen=True)
class Prepared:
    crop_png: bytes
    plan: dict[str, Any]


def _open(path: str | Path) -> Image.Image:
    try:
        image = ImageOps.exif_transpose(Image.open(path))
        image.load()
    except Exception as exc:
        raise RegionEditError(f"Could not read the source image: {exc}") from exc
    return image


def _snap(value: float) -> int:
    return max(SNAP, round(value / SNAP) * SNAP)


def prepare(source_path: str | Path, region: dict[str, Any]) -> Prepared:
    """Crop the marked area, with some surrounding context, for the edit model.

    `region` holds x/y/w/h as fractions of the source. The plan records the
    pixel boxes needed to paste the result back later.
    """
    image = _open(source_path)
    width, height = image.size
    left = round(region["x"] * width)
    top = round(region["y"] * height)
    right = min(width, round((region["x"] + region["w"]) * width))
    bottom = min(height, round((region["y"] + region["h"]) * height))
    if right - left < 4 or bottom - top < 4:
        raise RegionEditError("The selected area is too small")
    pad_x = max(PAD_MIN_PX, round((right - left) * PAD_RATIO))
    pad_y = max(PAD_MIN_PX, round((bottom - top) * PAD_RATIO))
    box = (
        max(0, left - pad_x),
        max(0, top - pad_y),
        min(width, right + pad_x),
        min(height, bottom + pad_y),
    )
    crop = image.crop(box).convert("RGB")
    # Models do poorly on tiny or huge crops: scale into a workable range.
    long_side = max(crop.size)
    low, high = TARGET_LONG_SIDE
    scale = low / long_side if long_side < low else high / long_side if long_side > high else 1.0
    size = (_snap(crop.width * scale), _snap(crop.height * scale))
    if size != crop.size:
        crop = crop.resize(size, Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    crop.save(buffer, "PNG")
    return Prepared(
        crop_png=buffer.getvalue(),
        plan={
            "source_size": [width, height],
            "box": list(box),
            "inner": [left, top, right, bottom],
            "crop_size": list(crop.size),
        },
    )


def _polygon_mask(
    plan: dict[str, Any],
    box_size: tuple[int, int],
    feather: float,
    reach: int,
) -> Image.Image:
    """Mask a free-drawn outline, feathering inward only and clipping to it."""
    source_w, source_h = plan["source_size"]
    left, top = plan["box"][:2]
    box_w, box_h = box_size
    points = plan["region"]["points"]
    local = [
        (float(point[0]) * source_w - left, float(point[1]) * source_h - top)
        for point in points
    ]
    hard = Image.new("L", box_size, 0)
    ImageDraw.Draw(hard).polygon(local, fill=255)
    extended = []
    for point, (px, py) in zip(points, local, strict=True):
        x, y = float(point[0]), float(point[1])
        if x <= 0.001:
            px = -reach
        elif x >= 0.999:
            px = box_w + reach
        if y <= 0.001:
            py = -reach
        elif y >= 0.999:
            py = box_h + reach
        extended.append((px, py))
    edge = Image.new("L", box_size, 0)
    ImageDraw.Draw(edge).polygon(extended, fill=255)
    lasso_feather = min(feather, LASSO_FEATHER_MAX)
    return ImageChops.darker(edge.filter(ImageFilter.GaussianBlur(lasso_feather)), hard)


def composite(source_path: str | Path, plan: dict[str, Any], generated: bytes) -> bytes:
    """Paste the edited crop back so only the marked area changes.

    Pixels outside the selected rectangle stay identical to the source; the
    rectangle's edge is feathered into the original so the seam is not visible.
    """
    source = _open(source_path)
    if list(source.size) != list(plan["source_size"]):
        raise RegionEditError("The source image changed after the area was prepared")
    try:
        edited = Image.open(io.BytesIO(generated))
        edited.load()
    except Exception as exc:
        raise RegionEditError(f"Could not read the generated image: {exc}") from exc
    left, top, right, bottom = plan["box"]
    box_size = (right - left, bottom - top)
    edited = edited.convert(source.mode if source.mode in {"RGB", "RGBA"} else "RGB")
    edited = edited.resize(box_size, Image.Resampling.LANCZOS)

    ix0, iy0, ix1, iy1 = plan["inner"]
    gaps = [gap for gap in (ix0 - left, iy0 - top, right - ix1, bottom - iy1) if gap > 0]
    # Keep the fade inside the padding, or the paste edge would show as a seam.
    feather = max(1.5, min(24, min(ix1 - ix0, iy1 - iy0) * 0.04, min(gaps, default=24) / 3))
    # A side that touches the image border must not fade out there.
    reach = round(feather * 4)
    if (plan.get("region") or {}).get("points"):
        mask = _polygon_mask(plan, box_size, feather, reach)
    else:
        mask = Image.new("L", box_size, 0)
        ImageDraw.Draw(mask).rectangle(
            (
                ix0 - left - (reach if ix0 == left else 0),
                iy0 - top - (reach if iy0 == top else 0),
                ix1 - left - 1 + (reach if ix1 == right else 0),
                iy1 - top - 1 + (reach if iy1 == bottom else 0),
            ),
            fill=255,
        )
        mask = mask.filter(ImageFilter.GaussianBlur(feather))

    base = source.convert(edited.mode)
    region = base.crop((left, top, right, bottom))
    base.paste(Image.composite(edited, region, mask), (left, top))
    if source.mode == "RGBA":
        base = base.convert("RGBA")
    buffer = io.BytesIO()
    base.save(buffer, "PNG")
    return buffer.getvalue()
