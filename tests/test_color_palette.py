from __future__ import annotations

import pytest
from PIL import Image, ImageFilter

from app import color_palette as cp


def test_normalize_fills_preset_and_defaults():
    p = cp.normalize({"preset": "nordic"})
    assert p == {
        "preset": "nordic",
        "include": cp.PRESETS["nordic"]["include"],
        "avoid": cp.PRESETS["nordic"]["avoid"],
        "strength": 35,
        "apply": "both",
    }


def test_normalize_cleans_hex_and_dedupes():
    p = cp.normalize({"preset": "custom", "include": ["fff", "#ffffff", "#0b0b1a"]})
    assert p["include"] == ["#FFFFFF", "#0B0B1A"]


@pytest.mark.parametrize("bad", [
    {"preset": "custom", "include": []},
    {"preset": "custom", "include": [f"#00000{i}" for i in range(6)]},
    {"preset": "custom", "include": ["#111111"], "avoid": [f"#22222{i}" for i in range(4)]},
    {"preset": "custom", "include": ["#zzzzzz"]},
    {"preset": "custom", "include": ["#111111"], "strength": 101},
    {"preset": "custom", "include": ["#111111"], "apply": "lut"},
    {"preset": "sepia"},
])
def test_normalize_rejects_invalid(bad):
    with pytest.raises(cp.PaletteError):
        cp.normalize(bad)


def test_override_sentinels():
    assert cp.normalize_override(None) is None
    assert cp.normalize_override(False) is False
    assert cp.normalize_override({"preset": "neon"})["preset"] == "neon"


def test_prompt_fragment_names_and_hex():
    p = cp.normalize({"preset": "nordic"})
    assert cp.prompt_fragment(p, hex_codes=False) == (
        "color palette: snow white, fog grey, glacier blue, slate blue, charcoal; mostly snow white"
    )
    assert "snow white (#F4F6F8)" in cp.prompt_fragment(p, hex_codes=True)


def test_negative_fragment_lists_avoid_names():
    assert cp.negative_fragment(cp.normalize({"preset": "nordic"})) == "orange, crimson red"


def test_strength_zero_is_identity(tmp_path):
    src = tmp_path / "a.png"
    Image.new("RGB", (8, 8), (200, 60, 20)).save(src)
    cp.grade_image(src, tmp_path / "b.png", cp.normalize({"preset": "nordic", "strength": 0}))
    assert Image.open(tmp_path / "b.png").getpixel((0, 0))[:3] == (200, 60, 20)


def test_grade_pulls_toward_palette_and_away_from_avoid(tmp_path):
    src = tmp_path / "a.png"
    Image.new("RGB", (8, 8), (232, 119, 46)).save(src)  # Nordic avoid orange
    cp.grade_image(src, tmp_path / "b.png", cp.normalize({"preset": "nordic", "strength": 100}))
    r, _g, b = Image.open(tmp_path / "b.png").convert("RGB").getpixel((0, 0))
    assert b > 46 and r < 232  # cooler, less orange


@pytest.mark.parametrize("mode", ["RGBA", "LA", "L", "P"])
def test_grade_keeps_alpha_and_accepts_modes(tmp_path, mode):
    src = tmp_path / "a.png"
    Image.new(mode, (4, 4)).save(src)
    cp.grade_image(src, tmp_path / "b.png", cp.normalize({"preset": "neon"}))
    out = Image.open(tmp_path / "b.png")
    assert ("A" in out.getbands()) == ("A" in Image.open(src).getbands())


def test_grade_preserves_alpha_exactly(tmp_path):
    src = tmp_path / "rgba.png"
    image = Image.new("RGBA", (8, 8))
    pixels = image.load()
    for x in range(8):
        for y in range(8):
            pixels[x, y] = (x * 30, y * 30, 120, x * 8 + y * 4)
    image.save(src)
    cp.grade_image(src, tmp_path / "out.png", cp.normalize({"preset": "pastel"}))
    source = Image.open(src).convert("RGBA")
    graded = Image.open(tmp_path / "out.png").convert("RGBA")
    assert list(source.getchannel("A").get_flattened_data()) == list(
        graded.getchannel("A").get_flattened_data()
    )

    indexed = tmp_path / "indexed.png"
    pal = Image.new("P", (4, 4))
    pal.putpalette([0, 255, 0, 255, 0, 0] + [0, 0, 0] * 254)
    pal.putdata([0 if i % 2 else 1 for i in range(16)])
    pal.save(indexed, transparency=0)
    cp.grade_image(indexed, tmp_path / "indexed-out.png", cp.normalize({"preset": "pastel"}))
    before = Image.open(indexed).convert("RGBA").getchannel("A")
    after = Image.open(tmp_path / "indexed-out.png").convert("RGBA").getchannel("A")
    assert list(before.get_flattened_data()) == list(after.get_flattened_data())


def test_empty_avoid_changes_nothing_extra(tmp_path):
    src = tmp_path / "a.png"
    Image.new("RGB", (8, 8), (180, 120, 80)).save(src)
    include = cp.PRESETS["nordic"]["include"]
    first = cp.normalize({"preset": "custom", "include": include, "avoid": []})
    second = cp.normalize({"preset": "custom", "include": include})
    cp.grade_image(src, tmp_path / "first.png", first)
    cp.grade_image(src, tmp_path / "second.png", second)
    assert (
        Image.open(tmp_path / "first.png").tobytes()
        == Image.open(tmp_path / "second.png").tobytes()
    )


def test_write_cube_header_and_rows(tmp_path):
    lut = cp.build_lut(cp.normalize({"preset": "rustic"}))
    cp.write_cube(lut, tmp_path / "p.cube")
    lines = (tmp_path / "p.cube").read_text().splitlines()
    assert "LUT_3D_SIZE 17" in lines
    assert len([line for line in lines if line and line[0].isdigit()]) == 17 ** 3


def test_write_cube_matches_pillow_order(tmp_path):
    size = cp.LUT_SIZE
    lut = ImageFilter.Color3DLUT.generate(size, lambda r, g, b: (g, b, r))
    path = tmp_path / "perm.cube"
    cp.write_cube(lut, path)
    rows = [
        [float(part) for part in line.split()]
        for line in path.read_text().splitlines()
        if line and line[0].isdigit()
    ]
    step = 1 / (size - 1)
    for index, values in enumerate(rows):
        r_index = index % size
        g_index = (index // size) % size
        b_index = index // (size * size)
        assert values == pytest.approx(
            [g_index * step, b_index * step, r_index * step],
            abs=1e-5,
        )


async def test_grade_video_raises_without_ffmpeg(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "FFMPEG", str(tmp_path / "missing-ffmpeg"))
    with pytest.raises(cp.PaletteError):
        await cp.grade_video(
            tmp_path / "a.mp4",
            tmp_path / "b.mp4",
            cp.normalize({"preset": "neon"}),
        )


async def test_grade_video_command(tmp_path, monkeypatch):
    captured: list[list[str]] = []

    class FakeProcess:
        returncode = 0

        async def communicate(self):
            dst.write_bytes(b"graded")
            return b"", b""

    async def fake_exec(*args, **kwargs):
        captured.append(list(args))
        assert kwargs["cwd"] == str(tmp_path)
        return FakeProcess()

    dst = tmp_path / "b.mp4"
    monkeypatch.setattr(cp.asyncio, "create_subprocess_exec", fake_exec)
    await cp.grade_video(
        tmp_path / "a.mp4",
        dst,
        cp.normalize({"preset": "neon"}),
    )
    args = captured[0]
    assert "lut3d=palette.cube:interp=tetrahedral" in args
    assert args[args.index("0:v") + 1: args.index("0:v") + 3] == ["-map", "0:a?"]
    assert dst.is_file()
    assert not (tmp_path / "palette.cube").exists()


def test_presets_public_order_and_shape():
    presets = cp.presets_public()
    assert [preset["id"] for preset in presets] == ["nordic", "rustic", "neon", "pastel"]
    assert presets[0]["label"] == "Nordic"
    assert presets[0]["include"] == cp.PRESETS["nordic"]["include"]


def test_uses_negative_follows_cfg_and_mapping():
    from app.workflows import ProfileRegistry

    registry = ProfileRegistry()
    registry.reload()
    profiles = registry.profiles
    assert cp.uses_negative(profiles["sdxl_photo"], {}) is True
    assert cp.uses_negative(profiles["flux3_klein"], {}) is False
    assert cp.uses_negative(profiles["flux3_edit"], {}) is False
    assert cp.uses_negative(profiles["sdxl_fast"], {}) is False
    assert cp.uses_negative(profiles["sdxl_lightning_mac"], {}) is False
    assert cp.uses_negative(profiles["wan_t2v"], {}) is True
    assert cp.uses_negative(profiles["wan_t2v_paid_fast"], {}) is False
    assert cp.uses_negative(profiles["flux3_klein"], {"cfg": 3.5}) is True


@pytest.mark.parametrize(
    "raw",
    ["#A7C4D9", "a7c4d9", " #a7c4d9 ", "rgb(167,196,217)", "RGB( 167, 196, 217 )"],
)
def test_parse_color_forms(raw):
    assert cp.parse_color(raw) == "#A7C4D9"


def test_parse_color_short_hex():
    assert cp.parse_color("#abc") == "#AABBCC"


@pytest.mark.parametrize("raw", ["", "banana", "#12345", "rgb(300,0,0)", "rgb(1,2)"])
def test_parse_color_rejects(raw):
    with pytest.raises(cp.PaletteError):
        cp.parse_color(raw)


def test_parse_color_list_fills_in_order_and_reports_rest():
    colors, rejected = cp.parse_color_list(
        "#fff, banana\nrgb(0, 0, 0) #fff #111 #222 #333 #444",
        5,
    )
    assert colors == ["#FFFFFF", "#000000", "#111111", "#222222", "#333333"]
    assert rejected == ["banana", "#444"]


def test_dominant_colors_two_block_image():
    image = Image.new("RGB", (100, 100), "#2E3440")
    for x in range(70, 100):
        for y in range(100):
            image.putpixel((x, y), (0xF4, 0xF6, 0xF8))
    colors = cp.dominant_colors(image, 2)
    assert len(colors) == 2
    assert colors[0]["hex"] == "#2E3440"
    assert colors[0]["share"] == pytest.approx(0.7, abs=0.02)
    assert colors[1]["hex"] == "#F4F6F8"


def test_dominant_colors_ignores_transparent_and_handles_modes():
    rgba = Image.new("RGBA", (20, 20), (0, 0, 0, 0))
    for x in range(10):
        for y in range(20):
            rgba.putpixel((x, y), (240, 120, 30, 255))
    assert [row["hex"] for row in cp.dominant_colors(rgba, 5)] == ["#F0781E"]

    for mode in ("L", "P"):
        image = Image.new(mode, (8, 8))
        assert cp.dominant_colors(image, 5)
    one = Image.new("RGB", (1, 1), (10, 20, 30))
    assert cp.dominant_colors(one, 5)[0]["hex"] == "#0A141E"

    empty = Image.new("RGBA", (4, 4), (0, 0, 0, 0))
    with pytest.raises(cp.PaletteError):
        cp.dominant_colors(empty, 5)


@pytest.mark.parametrize("hidden", [(128, 128, 128), (255, 255, 255), (0, 0, 0)])
def test_dominant_colors_ignores_hidden_rgb_under_alpha(hidden):
    image = Image.new("RGBA", (100, 100), (*hidden, 0))
    for x in range(90, 100):
        for y in range(90, 100):
            image.putpixel((x, y), (255, 0, 0, 255))
    colors = cp.dominant_colors(image, 5)
    assert len(colors) == 1
    assert colors[0]["hex"] == "#FF0000"
    assert colors[0]["share"] == 1.0


def test_dominant_colors_reads_indexed_png_transparency(tmp_path):
    image = Image.new("P", (20, 20))
    image.putpalette([0, 255, 0, 255, 0, 0] + [0, 0, 0] * 254)
    image.putdata([0] * 350 + [1] * 50)
    path = tmp_path / "indexed.png"
    image.save(path, transparency=0)
    colors = cp.dominant_colors(Image.open(path), 5)
    assert [row["hex"] for row in colors] == ["#FF0000"]


def test_nearest_preset_finds_nordic_and_none_for_far():
    nordic = [
        {"hex": code, "share": 1 / 5, "name": cp.color_name(code)}
        for code in cp.PRESETS["nordic"]["include"]
    ]
    assert cp.nearest_preset(nordic) == "nordic"
    assert cp.nearest_preset([{"hex": "#00FF00", "share": 1.0, "name": "green"}]) is None


def test_measure_endpoint_job_and_upload(temp_db_for_api):
    from fastapi.testclient import TestClient

    import app.main as main
    from app import config, db

    output_dir = config.OUTPUT_DIR / "measure-job"
    output_dir.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (100, 100), (0x2E, 0x34, 0x40))
    image.save(output_dir / "frame.png")
    db.create_job({
        "id": "measure-job",
        "profile": "sdxl_fast",
        "prompt": "harbour",
        "status": "succeeded",
    })
    db.update_job("measure-job", outputs=["measure-job/frame.png"])

    video_dir = config.OUTPUT_DIR / "measure-video"
    video_dir.mkdir(parents=True, exist_ok=True)
    (video_dir / "clip.mp4").write_bytes(b"mp4")
    db.create_job({
        "id": "measure-video",
        "profile": "wan_t2v",
        "prompt": "harbour",
        "status": "succeeded",
    })
    db.update_job("measure-video", outputs=["measure-video/clip.mp4"])

    upload_path = config.INPUT_DIR / "measure-upload.png"
    Image.new("RGB", (20, 20), (0xF4, 0xF6, 0xF8)).save(upload_path)
    db.create_upload({
        "id": "measure-upload-id",
        "original_name": "measure-upload.png",
        "stored_name": upload_path.name,
        "path": str(upload_path),
        "mime": "image/png",
        "size": upload_path.stat().st_size,
        "kind": "image",
        "created_at": db.now_iso(),
    })

    with TestClient(main.app) as client:
        job_response = client.get(
            "/api/studio/palettes/measure",
            params={"source": "job:measure-job"},
        )
        upload_response = client.get(
            "/api/studio/palettes/measure",
            params={"source": "upload:measure-upload-id"},
        )
        video_response = client.get(
            "/api/studio/palettes/measure",
            params={"source": "job:measure-video"},
        )
        bad_response = client.get(
            "/api/studio/palettes/measure",
            params={"source": "bad"},
        )
        missing_response = client.get(
            "/api/studio/palettes/measure",
            params={"source": "job:missing"},
        )

    assert job_response.status_code == 200, job_response.text
    assert job_response.json()["colors"][0]["hex"] == "#2E3440"
    assert upload_response.status_code == 200, upload_response.text
    assert upload_response.json()["colors"][0]["hex"] == "#F4F6F8"
    assert video_response.status_code == 400
    assert bad_response.status_code == 400
    assert missing_response.status_code == 404
