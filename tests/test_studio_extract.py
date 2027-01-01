from __future__ import annotations

import io
import types

import pytest
from PIL import Image

from app import postprocess, studio_extract


def _png(size, color=(200, 200, 200)):
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, "PNG")
    return buffer.getvalue()


def test_clean_target_trims_and_rejects_empty():
    assert studio_extract.clean_target("  the   red chair ") == "the red chair"
    with pytest.raises(studio_extract.ExtractError):
        studio_extract.clean_target("   ")
    with pytest.raises(studio_extract.ExtractError, match="under 200"):
        studio_extract.clean_target("x" * 201)


def test_cast_name_drops_article_and_dedupes():
    assert studio_extract.cast_name("the red chair", []) == "Red chair"
    assert studio_extract.cast_name("the red chair", ["red chair"]) == "Red chair 2"
    assert studio_extract.cast_name("a lamp", ["Lamp", "Lamp 2"]) == "Lamp 3"


def test_instruction_names_the_target_and_plain_background():
    text = studio_extract.instruction("the red chair")
    assert "the red chair" in text and "plain" in text and "background" in text


def test_cut_out_trims_to_visible_pixels_and_mattes_transparency():
    plan = {
        "box": [0, 0, 100, 80],
        "inner": [10, 10, 90, 70],
        "crop_size": [200, 160],
        "source_size": [100, 80],
    }

    def remove(image):
        out = Image.new("RGBA", image.size, (0, 0, 0, 0))
        out.paste((200, 0, 0, 255), (40, 30, 60, 50))
        return out

    png = studio_extract.cut_out(_png((200, 160)), plan, remove=remove)
    out = Image.open(io.BytesIO(png))
    assert out.mode == "RGBA" and out.size == (28, 28)
    assert out.getpixel((0, 0)) == (128, 128, 128, 0)
    assert out.getpixel((14, 14)) == (200, 0, 0, 255)


def test_cut_out_offset_box_smaller_than_source_keeps_subject_location():
    plan = {
        "box": [120, 60, 280, 180],
        "inner": [140, 80, 260, 160],
        "crop_size": [320, 240],
        "source_size": [400, 300],
    }

    def remove(image):
        assert image.size == (160, 120)
        out = Image.new("RGBA", image.size, (0, 0, 0, 0))
        out.paste((0, 0, 255, 255), (100, 70, 120, 80))
        return out

    png = studio_extract.cut_out(_png((320, 240)), plan, remove=remove)
    out = Image.open(io.BytesIO(png))
    assert out.size == (28, 18)
    assert out.getpixel((14, 9)) == (0, 0, 255, 255)
    for corner in ((0, 0), (27, 0), (0, 17), (27, 17)):
        assert out.getpixel(corner)[3] == 0


def test_cut_out_lasso_gate_only_when_points_present():
    plan = {
        "box": [0, 0, 100, 80],
        "inner": [10, 10, 90, 70],
        "crop_size": [200, 160],
        "source_size": [100, 80],
        "region": {
            "shape": "lasso",
            "points": [[0.25, 0.25], [0.5, 0.25], [0.25, 0.75]],
            "x": 0.25,
            "y": 0.25,
            "w": 0.25,
            "h": 0.5,
        },
    }

    def remove(image):
        out = Image.new("RGBA", image.size, (0, 0, 0, 0))
        # One square inside the triangle and one far outside it.
        out.paste((200, 0, 0, 255), (35, 30, 45, 45))
        out.paste((0, 200, 0, 255), (70, 50, 85, 70))
        return out

    png = studio_extract.cut_out(_png((200, 160)), plan, remove=remove)
    out = Image.open(io.BytesIO(png))
    pixels = list(out.convert("RGBA").get_flattened_data())
    assert any(pixel[0] > 150 and pixel[3] > 0 for pixel in pixels)
    assert not any(pixel[1] > 150 and pixel[3] > 0 for pixel in pixels)


def test_cut_out_rejects_near_empty_alpha():
    plan = {
        "box": [0, 0, 100, 80],
        "inner": [10, 10, 90, 70],
        "crop_size": [100, 80],
        "source_size": [100, 80],
    }
    with pytest.raises(studio_extract.ExtractError, match="Nothing was isolated"):
        studio_extract.cut_out(
            _png((100, 80)),
            plan,
            remove=lambda image: Image.new("RGBA", image.size, (0, 0, 0, 0)),
        )


def test_ensure_background_removal_raises_missing_or_unready(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "onnxruntime", None)
    with pytest.raises(postprocess.BackgroundRemovalMissing):
        postprocess.ensure_background_removal()
    monkeypatch.setitem(sys.modules, "onnxruntime", types.SimpleNamespace())
    monkeypatch.setitem(sys.modules, "rembg", types.SimpleNamespace(remove=lambda *a, **k: None))
    monkeypatch.setattr(
        postprocess, "_session",
        lambda: (_ for _ in ()).throw(OSError("download failed")),
    )
    with pytest.raises(postprocess.PostprocessError, match="download failed"):
        postprocess.ensure_background_removal()
