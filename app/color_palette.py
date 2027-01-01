"""Studio color palettes: validation, prompt fragments, LUT grading and measurement."""
from __future__ import annotations

import asyncio
import math
import re
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image, ImageFilter, ImageOps

if TYPE_CHECKING:
    from .workflows import Profile

MAX_INCLUDE = 5
MAX_AVOID = 3
DEFAULT_STRENGTH = 35
LUT_SIZE = 17
FFMPEG = "ffmpeg"

SIGMA = 0.08
NEUTRAL_C = 0.04
AVOID_R = 0.12
NEAREST_MAX = 0.12

# Built-in starter presets. Include order is dominance order (first is main).
PRESETS: dict[str, dict[str, Any]] = {
    "nordic": {
        "label": "Nordic",
        "include": ["#F4F6F8", "#C9D1D9", "#A7C4D9", "#5B7083", "#2E3440"],
        "avoid": ["#E8772E", "#D7263D"],
    },
    "rustic": {
        "label": "Rustic",
        "include": ["#F2E6D0", "#C66B3D", "#D98E32", "#6B4226", "#7A7A3A"],
        "avoid": ["#00C2D1", "#39FF14"],
    },
    "neon": {
        "label": "Neon",
        "include": ["#FF2E88", "#00E5FF", "#7B2FF7", "#2F6BFF", "#0B0B1A"],
        "avoid": ["#8B5A2B", "#D8C3A5"],
    },
    "pastel": {
        "label": "Pastel",
        "include": ["#F7C6D0", "#BDE7D2", "#D6C8F0", "#F8E7A1", "#BFDDF5"],
        "avoid": ["#000000", "#5A0F2E"],
    },
}

# A compact name table for prompt fragments. All preset colors are named exactly.
NAMES: tuple[tuple[str, str], ...] = (
    ("snow white", "#F4F6F8"),
    ("fog grey", "#C9D1D9"),
    ("glacier blue", "#A7C4D9"),
    ("slate blue", "#5B7083"),
    ("charcoal", "#2E3440"),
    ("orange", "#E8772E"),
    ("crimson red", "#D7263D"),
    ("sand cream", "#F2E6D0"),
    ("terracotta", "#C66B3D"),
    ("amber", "#D98E32"),
    ("walnut brown", "#6B4226"),
    ("olive", "#7A7A3A"),
    ("cyan", "#00C2D1"),
    ("neon green", "#39FF14"),
    ("hot pink", "#FF2E88"),
    ("electric cyan", "#00E5FF"),
    ("electric purple", "#7B2FF7"),
    ("cobalt blue", "#2F6BFF"),
    ("ink black", "#0B0B1A"),
    ("brown", "#8B5A2B"),
    ("beige", "#D8C3A5"),
    ("blush pink", "#F7C6D0"),
    ("mint", "#BDE7D2"),
    ("lavender", "#D6C8F0"),
    ("butter yellow", "#F8E7A1"),
    ("sky blue", "#BFDDF5"),
    ("black", "#000000"),
    ("deep wine", "#5A0F2E"),
    ("white", "#FFFFFF"),
    ("grey", "#808080"),
    ("red", "#FF0000"),
    ("green", "#00FF00"),
    ("blue", "#0000FF"),
    ("yellow", "#FFFF00"),
    ("magenta", "#FF00FF"),
    ("purple", "#800080"),
    ("teal", "#008080"),
    ("navy", "#000080"),
    ("maroon", "#800000"),
    ("gold", "#FFD700"),
    ("silver", "#C0C0C0"),
)

_PRESET_KEYS = ("nordic", "rustic", "neon", "pastel")
_APPLY_VALUES = frozenset({"prompt", "grade", "both"})
_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_RGB_RE = re.compile(
    r"^rgb\(\s*([0-9]+)\s*,\s*([0-9]+)\s*,\s*([0-9]+)\s*\)$",
    re.IGNORECASE,
)
_COLOR_TOKEN_RE = re.compile(r"rgb\s*\([^)]*\)|[^,\s]+", re.IGNORECASE)


class PaletteError(ValueError):
    """A palette request that cannot be honoured."""


def parse_color(value: Any) -> str:
    """Normalize one color input to uppercase ``#RRGGBB``."""
    if not isinstance(value, str):
        raise PaletteError(f"Not a color: {value!r}")
    text = value.strip()
    hex_match = _HEX_RE.fullmatch(text)
    if hex_match:
        digits = hex_match.group(1).upper()
        if len(digits) == 3:
            digits = "".join(ch * 2 for ch in digits)
        return f"#{digits}"
    rgb_match = _RGB_RE.fullmatch(text)
    if rgb_match:
        channels = [int(part) for part in rgb_match.groups()]
        if all(0 <= channel <= 255 for channel in channels):
            return "#" + "".join(f"{channel:02X}" for channel in channels)
    raise PaletteError(f"Not a color: {value!r}")


def parse_color_list(text: str, limit: int) -> tuple[list[str], list[str]]:
    """Parse a typed or pasted list into unique colors capped at ``limit``."""
    if not isinstance(text, str):
        raise PaletteError("Color list must be text")
    colors: list[str] = []
    rejected: list[str] = []
    seen: set[str] = set()
    for match in _COLOR_TOKEN_RE.finditer(text):
        token = match.group(0).strip()
        if not token:
            continue
        try:
            color = parse_color(token)
        except PaletteError:
            rejected.append(token)
            continue
        if color in seen:
            continue
        seen.add(color)
        if len(colors) < limit:
            colors.append(color)
        else:
            rejected.append(token)
    return colors, rejected


def _clean_colors(values: Any, *, limit: int, label: str, minimum: int = 0) -> list[str]:
    if values is None:
        raw: list[Any] = []
    elif isinstance(values, (list, tuple)):
        raw = list(values)
    else:
        raise PaletteError(f"{label} must be a list of colors")
    colors: list[str] = []
    seen: set[str] = set()
    for entry in raw:
        color = parse_color(entry)
        if color in seen:
            continue
        seen.add(color)
        colors.append(color)
    if len(colors) < minimum:
        raise PaletteError(f"{label} needs at least {minimum} color")
    if len(colors) > limit:
        raise PaletteError(f"{label} holds at most {limit} colors")
    return colors


def normalize(raw: Any) -> dict[str, Any] | None:
    """Validate a palette object into its stored shape."""
    if raw is None or raw == {}:
        return None
    if not isinstance(raw, dict):
        raise PaletteError("palette must be an object")
    preset = raw.get("preset", "custom")
    if not isinstance(preset, str) or preset not in {*_PRESET_KEYS, "custom"}:
        raise PaletteError(f"Unknown palette preset: {preset!r}")

    source = PRESETS.get(preset)
    include_raw = raw.get("include")
    if source is not None and (include_raw is None or include_raw == []):
        include_raw = list(source["include"])
    if include_raw is None:
        include_raw = []
    include = _clean_colors(include_raw, limit=MAX_INCLUDE, label="include", minimum=1)

    if "avoid" in raw and raw["avoid"] is not None:
        avoid_raw = raw["avoid"]
    elif source is not None:
        avoid_raw = list(source["avoid"])
    else:
        avoid_raw = []
    avoid = _clean_colors(avoid_raw, limit=MAX_AVOID, label="avoid")

    strength = raw.get("strength", DEFAULT_STRENGTH)
    if isinstance(strength, bool) or not isinstance(strength, int):
        raise PaletteError("strength must be an integer from 0 to 100")
    if not 0 <= strength <= 100:
        raise PaletteError("strength must be an integer from 0 to 100")

    apply_value = raw.get("apply", "both")
    if not isinstance(apply_value, str) or apply_value not in _APPLY_VALUES:
        raise PaletteError("apply must be prompt, grade or both")

    return {
        "preset": preset,
        "include": include,
        "avoid": avoid,
        "strength": strength,
        "apply": apply_value,
    }


def normalize_override(raw: Any) -> dict[str, Any] | bool | None:
    """Normalize a per-scene override: None inherits, False disables, dict customizes."""
    if raw is None:
        return None
    if raw is False:
        return False
    if isinstance(raw, dict):
        return normalize(raw)
    raise PaletteError("palette override must be an object, false or null")


def presets_public() -> list[dict[str, Any]]:
    """Preset rows for the API, in fixed display order."""
    return [
        {
            "id": key,
            "label": PRESETS[key]["label"],
            "include": list(PRESETS[key]["include"]),
            "avoid": list(PRESETS[key]["avoid"]),
        }
        for key in _PRESET_KEYS
    ]


def _srgb_to_linear(channel: float) -> float:
    return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4


def _linear_to_srgb(channel: float) -> float:
    clamped = max(0.0, min(1.0, channel))
    if clamped <= 0.0031308:
        return 12.92 * clamped
    return 1.055 * (clamped ** (1.0 / 2.4)) - 0.055


def _cbrt(value: float) -> float:
    return math.copysign(abs(value) ** (1.0 / 3.0), value)


def _linear_to_oklab(r: float, g: float, b: float) -> tuple[float, float, float]:
    l_lin = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m_lin = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s_lin = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    l_ = _cbrt(l_lin)
    m_ = _cbrt(m_lin)
    s_ = _cbrt(s_lin)
    return (
        0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_,
        1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_,
        0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_,
    )


def _oklab_to_linear(L: float, a: float, b: float) -> tuple[float, float, float]:
    l_ = L + 0.3963377774 * a + 0.2158037573 * b
    m_ = L - 0.1055613458 * a - 0.0638541728 * b
    s_ = L - 0.0894841775 * a - 1.2914855480 * b
    l_lin = l_ * l_ * l_
    m_lin = m_ * m_ * m_
    s_lin = s_ * s_ * s_
    return (
        4.0767416621 * l_lin - 3.3077115913 * m_lin + 0.2309699292 * s_lin,
        -1.2684380046 * l_lin + 2.6097574011 * m_lin - 0.3413193965 * s_lin,
        -0.0041960863 * l_lin - 0.7034186147 * m_lin + 1.7076147010 * s_lin,
    )


def _oklab(hex_code: str) -> tuple[float, float, float]:
    """Convert a ``#RRGGBB`` color to OKLab."""
    color = parse_color(hex_code)
    r = int(color[1:3], 16) / 255.0
    g = int(color[3:5], 16) / 255.0
    b = int(color[5:7], 16) / 255.0
    return _linear_to_oklab(
        _srgb_to_linear(r),
        _srgb_to_linear(g),
        _srgb_to_linear(b),
    )


def _rgb01_to_oklab(r: float, g: float, b: float) -> tuple[float, float, float]:
    return _linear_to_oklab(
        _srgb_to_linear(max(0.0, min(1.0, r))),
        _srgb_to_linear(max(0.0, min(1.0, g))),
        _srgb_to_linear(max(0.0, min(1.0, b))),
    )


def _oklab_to_rgb01(L: float, a: float, b: float) -> tuple[float, float, float]:
    r, g, bl = _oklab_to_linear(L, a, b)
    return (
        _linear_to_srgb(r),
        _linear_to_srgb(g),
        _linear_to_srgb(bl),
    )


_NAMED_LAB = tuple((name, _oklab(code)) for name, code in NAMES)


def color_name(hex_code: str) -> str:
    """The nearest built-in color name for a ``#RRGGBB`` value, by OKLab distance."""
    target = _oklab(hex_code)
    best_name = NAMES[0][0]
    best_distance = math.inf
    for name, lab in _NAMED_LAB:
        dL = target[0] - lab[0]
        da = target[1] - lab[1]
        db = target[2] - lab[2]
        distance = dL * dL + da * da + db * db
        if distance < best_distance:
            best_distance = distance
            best_name = name
    return best_name


def prompt_fragment(palette: dict[str, Any], *, hex_codes: bool) -> str:
    """The positive prompt phrase describing the palette."""
    names: list[str] = []
    for color in palette.get("include") or []:
        name = color_name(color)
        names.append(f"{name} ({color})" if hex_codes else name)
    if not names:
        return ""
    return "color palette: " + ", ".join(names) + "; mostly " + names[0]


def negative_fragment(palette: dict[str, Any]) -> str:
    """The negative prompt phrase naming colors to avoid."""
    avoid = palette.get("avoid") or []
    return ", ".join(color_name(color) for color in avoid)


def _dist_ab(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return math.hypot(a[1] - b[1], a[2] - b[2])


def build_lut(palette: dict[str, Any]) -> ImageFilter.Color3DLUT:
    """Build a 3D LUT with the palette's strength baked in."""
    s = max(0.0, min(1.0, float(palette.get("strength", DEFAULT_STRENGTH)) / 100.0))
    includes = tuple(_oklab(code) for code in palette.get("include") or [])
    avoids = tuple(_oklab(code) for code in palette.get("avoid") or [])
    if not includes:
        includes = (_oklab("#FFFFFF"),)
    weights = tuple(1.0 - 0.1 * index for index in range(len(includes)))
    sigma_sq = SIGMA * SIGMA

    def mapped(r: float, g: float, b: float) -> tuple[float, float, float]:
        L, a, bl = _rgb01_to_oklab(r, g, b)
        lab = (L, a, bl)
        total = 0.0
        sum_a = 0.0
        sum_b = 0.0
        nearest = includes[0]
        nearest_distance = math.inf
        for include_lab, weight in zip(includes, weights, strict=True):
            da = a - include_lab[1]
            db = bl - include_lab[2]
            distance = math.hypot(da, db)
            if distance < nearest_distance:
                nearest_distance = distance
                nearest = include_lab
            term = weight * math.exp(-(distance * distance) / sigma_sq)
            sum_a += term * include_lab[1]
            sum_b += term * include_lab[2]
            total += term
        if total < 1e-6:
            target_a, target_b = nearest[1], nearest[2]
        else:
            target_a, target_b = sum_a / total, sum_b / total
        chroma = math.hypot(a, bl)
        keep = max(0.25, min(1.0, chroma / NEUTRAL_C))
        avoid_k = 0.0
        for avoid_lab in avoids:
            distance = _dist_ab(lab, avoid_lab)
            avoid_k = max(avoid_k, max(0.0, 1.0 - distance / AVOID_R))
        t = min(1.0, s * keep + avoid_k * s)
        push = 1.0 - 0.5 * avoid_k * s
        new_a = (a + (target_a - a) * t) * push
        new_b = (bl + (target_b - bl) * t) * push
        new_L = L + (nearest[0] - L) * 0.2 * s
        return _oklab_to_rgb01(new_L, new_a, new_b)

    return ImageFilter.Color3DLUT.generate(LUT_SIZE, mapped)


def write_cube(lut: ImageFilter.Color3DLUT, path: Path) -> None:
    """Write a Pillow Color3DLUT as an Iridas ``.cube`` file."""
    table = list(lut.table)
    lines = [
        'TITLE "Kiyora palette"',
        f"LUT_3D_SIZE {LUT_SIZE}",
        "DOMAIN_MIN 0 0 0",
        "DOMAIN_MAX 1 1 1",
    ]
    for index in range(0, len(table), 3):
        r, g, b = table[index], table[index + 1], table[index + 2]
        lines.append(f"{r:.6f} {g:.6f} {b:.6f}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def grade_image(src: Path, dst: Path, palette: dict[str, Any]) -> None:
    """Grade an image with the palette LUT, keeping alpha untouched and writing PNG."""
    lut = build_lut(palette)
    with Image.open(src) as raw:
        image = ImageOps.exif_transpose(raw)
        has_transparency = (
            "transparency" in image.info
            or image.mode in {"RGBA", "LA", "PA"}
            or "A" in image.getbands()
        )
        if has_transparency:
            rgba = image.convert("RGBA")
            alpha = rgba.getchannel("A")
            filtered = rgba.convert("RGB").filter(lut)
            filtered.putalpha(alpha)
            output = filtered
        else:
            output = image.convert("RGB").filter(lut)
        dst.parent.mkdir(parents=True, exist_ok=True)
        output.save(dst, format="PNG")


async def grade_video(src: Path, dst: Path, palette: dict[str, Any]) -> None:
    """Grade a video with ffmpeg's lut3d filter; raise PaletteError on any failure."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    cube = dst.parent / "palette.cube"
    try:
        write_cube(build_lut(palette), cube)
        command = [
            FFMPEG,
            "-y",
            "-i",
            str(src),
            "-vf",
            "lut3d=palette.cube:interp=tetrahedral",
            "-map",
            "0:v",
            "-map",
            "0:a?",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            str(dst),
        ]
        try:
            process = await asyncio.create_subprocess_exec(
                *command,
                cwd=str(dst.parent),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            dst.unlink(missing_ok=True)
            raise PaletteError("ffmpeg failed: executable not found") from exc
        _stdout, stderr = await process.communicate()
        if process.returncode != 0 or not dst.is_file():
            dst.unlink(missing_ok=True)
            text = stderr.decode("utf-8", errors="replace") if stderr else ""
            raise PaletteError(f"ffmpeg failed: {text[-400:]}")
    finally:
        cube.unlink(missing_ok=True)


def uses_negative(profile: Profile, params: dict[str, Any]) -> bool:
    """Whether this profile and parameter set actually use the negative prompt."""
    if "negative" not in (profile.params or {}):
        return False
    cfg: float | None = None
    if "cfg" in (profile.params or {}):
        raw = params.get("cfg")
        if raw not in (None, ""):
            try:
                cfg = float(raw)
            except (TypeError, ValueError):
                cfg = None
        if cfg is None:
            raw_default = (profile.defaults or {}).get("cfg")
            if raw_default not in (None, ""):
                cfg = float(raw_default)
    else:
        raw_default = (profile.defaults or {}).get("cfg")
        if raw_default not in (None, ""):
            cfg = float(raw_default)
    if cfg is None:
        workflow = profile.workflow or {}
        graph_values: list[float] = []
        for node in workflow.values():
            if not isinstance(node, dict):
                continue
            class_type = str(node.get("class_type") or "")
            if "Sampler" not in class_type:
                continue
            inputs = node.get("inputs") or {}
            if isinstance(inputs, dict) and isinstance(inputs.get("cfg"), (int, float)):
                graph_values.append(float(inputs["cfg"]))
        if graph_values:
            cfg = graph_values[0]
    if cfg is None:
        return True
    return cfg > 1.0


def apply_to_generation(
    palette: dict[str, Any] | None,
    *,
    prompt: str,
    negative: str,
    profile: Profile,
    params: dict[str, Any],
    area_edit: bool,
) -> tuple[str, str, dict[str, Any] | None]:
    """Apply palette prompt/negative layers and build the grade plan for a take."""
    if not palette:
        return prompt, negative, None
    positive = prompt
    negative_text = negative
    apply_value = str(palette.get("apply") or "both")
    if apply_value in {"prompt", "both"}:
        from .studio import _merge_snippet

        positive = _merge_snippet(
            positive,
            prompt_fragment(palette, hex_codes=bool(getattr(profile, "prompt_hex_colors", False))),
        )
        if uses_negative(profile, params):
            negative_text = _merge_snippet(negative_text, negative_fragment(palette))
    grade_plan: dict[str, Any] | None = None
    if (
        apply_value in {"grade", "both"}
        and int(palette.get("strength", DEFAULT_STRENGTH)) > 0
        and not area_edit
    ):
        grade_plan = {
            "include": list(palette.get("include") or []),
            "avoid": list(palette.get("avoid") or []),
            "strength": int(palette.get("strength", DEFAULT_STRENGTH)),
        }
    return positive, negative_text, grade_plan


def _dominant_pixels(image: Image.Image, count: int) -> list[dict[str, Any]]:
    rgba = image.convert("RGBA")
    raw = (
        rgba.get_flattened_data()
        if hasattr(rgba, "get_flattened_data")
        else rgba.getdata()
    )
    pixels = [
        (r, g, b)
        for (r, g, b, alpha) in raw
        if alpha >= 128
    ]
    if not pixels:
        raise PaletteError("Image has no visible pixels")
    palette_image = Image.new("RGB", (len(pixels), 1))
    palette_image.putdata(pixels)
    quantized = palette_image.quantize(
        colors=count,
        method=Image.Quantize.MEDIANCUT,
    )
    used = quantized.getcolors(maxcolors=count * 4) or []
    palette_colors = quantized.getpalette() or []
    merged: Counter[str] = Counter()
    for amount, index in used:
        offset = index * 3
        if offset + 3 > len(palette_colors):
            continue
        r, g, b = palette_colors[offset:offset + 3]
        merged[f"#{r:02X}{g:02X}{b:02X}"] += int(amount)
    total = sum(merged.values())
    if not total:
        raise PaletteError("Image has no visible pixels")
    rows = [
        {
            "hex": hex_code,
            "share": round(amount / total, 3),
            "name": color_name(hex_code),
        }
        for hex_code, amount in merged.items()
    ]
    rows.sort(key=lambda row: (-row["share"], row["hex"]))
    return rows


def dominant_colors(image: Image.Image, count: int = 5) -> list[dict[str, Any]]:
    """Measure up to ``count`` dominant visible colors in an image."""
    limit = max(1, min(8, int(count)))
    rgba = ImageOps.exif_transpose(image).copy()
    rgba.thumbnail((256, 256))
    return _dominant_pixels(rgba, limit)


def nearest_preset(colors: list[dict[str, Any]]) -> str | None:
    """Name the closest starter preset, or None when no preset is close enough."""
    if not colors:
        return None
    measured = [(float(row.get("share") or 0.0), _oklab(str(row.get("hex") or "#000000"))) for row in colors]
    total = sum(share for share, _lab in measured)
    if total <= 0:
        return None
    best_id: str | None = None
    best_score = math.inf
    for preset_id in _PRESET_KEYS:
        preset_labs = tuple(_oklab(code) for code in PRESETS[preset_id]["include"])
        score = 0.0
        for share, lab in measured:
            nearest = min(_dist_ab(lab, target) for target in preset_labs)
            score += share * nearest
        score /= total
        if score < best_score:
            best_score = score
            best_id = preset_id
    if best_score < NEAREST_MAX:
        return best_id
    return None


def measure(path: str | Path, count: int = 5) -> dict[str, Any]:
    """Measure an image file's dominant colors and suggested preset."""
    with Image.open(path) as image:
        colors = dominant_colors(image, count)
    return {"colors": colors, "suggested_preset": nearest_preset(colors)}
