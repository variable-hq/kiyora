from __future__ import annotations

import pytest
from PIL import Image

from app import postprocess


def _noisy_png(path):
    image = Image.new("RGB", (64, 64))
    pixels = image.load()
    for x in range(64):
        for y in range(64):
            value = 128 if (x + y) % 2 else 130
            pixels[x, y] = (value, value, value)
    image.save(path)
    return path


def test_denoise_preserves_size_and_mode(tmp_path):
    src = _noisy_png(tmp_path / "in.png")
    dst = tmp_path / "out.png"
    result = postprocess.denoise(src, dst, strength=5)
    assert dst.exists()
    with Image.open(dst) as image:
        assert image.size == (64, 64)
        assert image.mode == "RGB"
    assert result["strength"] == 5


def test_denoise_clamps_strength(tmp_path):
    src = _noisy_png(tmp_path / "in.png")
    result = postprocess.denoise(src, tmp_path / "out.png", strength=999)
    assert result["strength"] == 15
    result = postprocess.denoise(src, tmp_path / "out2.png", strength=-4)
    assert result["strength"] == 0


def test_cut_out_image_returns_rgba_from_rembg(monkeypatch):
    import sys
    import types

    fake = types.SimpleNamespace(remove=lambda image, session=None: image.convert("RGBA"))
    monkeypatch.setitem(sys.modules, "rembg", fake)
    monkeypatch.setattr(postprocess, "_session", lambda: "offline")
    out = postprocess.cut_out_image(Image.new("RGB", (8, 6), (1, 2, 3)))
    assert out.mode == "RGBA" and out.size == (8, 6)


def test_ensure_background_removal_reports_missing_runtime(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "onnxruntime", None)
    with pytest.raises(postprocess.PostprocessError, match="onnxruntime"):
        postprocess.ensure_background_removal()


def test_ensure_background_removal_reports_unavailable_weights(monkeypatch):
    import sys
    import types

    monkeypatch.setitem(sys.modules, "onnxruntime", types.ModuleType("onnxruntime"))
    monkeypatch.setitem(sys.modules, "rembg", types.SimpleNamespace(remove=lambda *a, **k: None))
    monkeypatch.setattr(
        postprocess, "_session",
        lambda: (_ for _ in ()).throw(OSError("download failed")),
    )
    with pytest.raises(postprocess.PostprocessError, match="download failed"):
        postprocess.ensure_background_removal()
