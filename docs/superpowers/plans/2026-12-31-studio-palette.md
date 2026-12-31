# Studio Colour Palette Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> Planning asset. Removed in the final task, right before merge.

**Goal:** Let a Studio project or scene set up to 5 colours to follow and 3 to avoid. The palette steers the prompt and deterministically grades image and video takes. Colours can be typed or pasted, and Kira can measure an image's colours and set a palette.

**Architecture:** A new `app/color_palette.py` holds presets, validation, the prompt and negative fragments, the 3D LUT builder and the image/video graders. `studio.resolve_generation()` resolves the effective palette (item over project). `_studio_job()` applies the prompt layer and stamps `params["palette_grade"]`. `JobManager` grades the saved outputs before marking the job succeeded, keeps the originals and records them in `metrics["palette_grade"]`. The Studio UI adds a palette editor in the Project brief, an inspector override and a Graded/Original toggle on takes. Two agent tools (`kiyora_image_palette`, `kiyora_studio_set_palette`) in `app/agent_tools.py` serve Kira and MCP.

**Tech Stack:** Python 3.12, FastAPI, Pillow (`ImageFilter.Color3DLUT`), ffmpeg (`lut3d`), vanilla JS, pytest, node fixtures.

**Spec:** `docs/superpowers/specs/2026-12-31-studio-palette-design.md`

**Mock:** `docs/superpowers/mocks/2026-12-31-studio-palette.html`

## Global Constraints

- No new dependencies; numpy is not a core dependency (Pillow + stdlib `math` only).
- Vanilla JS/CSS, no build step. New frontend file name: `static/studio-color-palette.js` (`static/palette.js` is the command palette).
- `include`: 1–5 `#RRGGBB`; `avoid`: 0–3 `#RRGGBB`; `strength`: integer 0–100, default 35; `apply`: `prompt` | `grade` | `both`, default `both`; `preset`: `nordic` | `rustic` | `neon` | `pastel` | `custom`.
- Item override: `params.palette` absent = inherit project, `false` = off, object = custom.
- Area edits (`params.region_edit`) never get the grade; the prompt layer still applies.
- A grade failure never fails the job: keep ungraded outputs and record `metrics["palette_grade"]["error"]`.
- US spelling everywhere: prompts say "color" and UI copy says **"Color palette"**, matching `templates/index.html` (which uses "Color" today).
- Commit messages: impersonal imperative, `feat(studio): …`, ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- No planning or process references in code, comments or the PR body (AGENTS.md).
- Colour input forms: `#A7C4D9`, `A7C4D9`, `#abc`, `rgb(167,196,217)`; case-insensitive, whitespace-tolerant; stored as `#RRGGBB`. One parser on the server (`color_palette.parse_color`), mirrored in `static/studio-color-palette.js`.
- Agent tools: `kiyora_image_palette` (read) and `kiyora_studio_set_palette` (write). Both names go in `.opencode/agents/kira-guide.md` permissions (`test_guide_permissions_and_plugin_cover_every_studio_tool` enforces it). `chat:latest` works only inside Kira chat; MCP gets a clear error.
- Checks: `.venv/bin/ruff check .`, `.venv/bin/pytest -q -n auto -m critical`, plus the touched test files.

## Review Focus

1. **Inspector save drops the palette:** `collectStudioParams` deletes keys outside the profile's fields unless they are in `preserved` (`static/studio.js` ~1928). Saving any scene field must keep `params.palette`. Covered in Task 7's fixture.
2. **Area edits:** pixels outside the marked area must stay identical, so a job with `region_edit` gets no grade even when the palette says `grade`/`both`. Covered in Tasks 5 and 6.
3. **ffmpeg missing or failing on a video take:** the job still succeeds with the ungraded file, and the take shows "Grade skipped". Covered in Task 6.
4. **Transparent, greyscale and tiny images** (Remove background PNGs, `L`/`LA`/`P` modes, 1×1): the grade keeps alpha and never crashes on mode; `dominant_colors` ignores transparent pixels and returns fewer colours rather than failing. Covered in Tasks 2 and 9.
5. **Pasted lists with junk or too many entries** (`#fff, banana, rgb(300,0,0), #000, …`): valid entries fill in order up to the limit, invalid ones are listed in a short note, and nothing already set is lost. Covered in Task 8. (Retry of a graded take stays covered in Task 6.)
6. **Hidden RGB under transparent pixels** must not leak into measured colours. Quantizing first and filtering by alpha afterwards returned `#817F7F` for 10×10 opaque red over transparent grey (Pillow 13). Covered in Task 9 (`test_dominant_colors_ignores_hidden_rgb_under_alpha`).
7. **A grade that fails on the second of several outputs** leaves every original in place and no partial `_graded` file. Covered in Task 6.
8. **Paid video takes** settle on the existing interval minus the local grade time; a skipped grade leaves settlement unchanged. Covered in Task 6 (`test_paid_settle_elapsed_with_and_without_grade`).
9. **Hex codes on a profile without evidence.** Every profile defaults to names; tests use fixture manifests for both flag values. Covered in Tasks 3 and 5.

---

### Task 0: Branch and planning assets

**Files:**
- Add: `docs/superpowers/specs/2026-12-31-studio-palette-design.md`, `docs/superpowers/plans/2026-12-31-studio-palette.md`, `docs/superpowers/mocks/2026-12-31-studio-palette.html`

- [ ] **Step 1:** `git switch develop && git pull --ff-only upstream develop && git switch -c feat/studio-palette`
- [ ] **Step 2:** Commit only these three paths:

```bash
git add -- docs/superpowers/specs/2026-12-31-studio-palette-design.md \
  docs/superpowers/plans/2026-12-31-studio-palette.md \
  docs/superpowers/mocks/2026-12-31-studio-palette.html
git commit -m "docs: add colour palette planning notes" -- docs/superpowers
```

---

### Task 1: Palette model, presets and prompt fragments

**Files:**
- Create: `app/color_palette.py`
- Create: `tests/test_color_palette.py`
- Modify: `tests/critical_modules.py` (add `"test_color_palette"`)

**Interfaces:**
- Produces:
  - `PRESETS: dict[str, dict[str, Any]]`: keys `nordic`, `rustic`, `neon`, `pastel`, each `{"label": str, "include": list[str], "avoid": list[str]}` with the hex values from the spec's Presets table.
  - `MAX_INCLUDE = 5`, `MAX_AVOID = 3`, `DEFAULT_STRENGTH = 35`
  - `class PaletteError(ValueError)`
  - `normalize(raw: Any) -> dict[str, Any] | None`: `None`/`{}` → `None`; otherwise a dict with all five keys. Hex is upper-cased `#RRGGBB` (accepts `#rgb` and missing `#`), de-duplicated in order. A preset with empty `include` is filled from `PRESETS`. Raises `PaletteError` on: unknown preset, 0 or >5 include, >3 avoid, bad hex, strength outside 0–100 or non-integer, unknown `apply`.
  - `normalize_override(raw: Any) -> dict[str, Any] | bool | None`: `None` → `None` (inherit), `False` → `False` (off), dict → `normalize(raw)`.
  - `color_name(hex_code: str) -> str`: nearest entry in a built-in `NAMES: tuple[tuple[str, str], ...]` table (~40 `(name, hex)` pairs including every preset colour, e.g. `("snow white", "#F4F6F8")`), by OKLab distance.
  - `prompt_fragment(palette: dict, *, hex_codes: bool) -> str`
  - `negative_fragment(palette: dict) -> str`
  - `presets_public() -> list[dict]`: `[{"id", "label", "include", "avoid"}]` in preset order, for the API.

- [ ] **Step 1: Write failing tests**

```python
from app import color_palette as cp
import pytest

def test_normalize_fills_preset_and_defaults():
    p = cp.normalize({"preset": "nordic"})
    assert p == {"preset": "nordic", "include": cp.PRESETS["nordic"]["include"],
                 "avoid": cp.PRESETS["nordic"]["avoid"], "strength": 35, "apply": "both"}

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
        "color palette: snow white, fog grey, glacier blue, slate blue, charcoal; mostly snow white")
    assert "snow white (#F4F6F8)" in cp.prompt_fragment(p, hex_codes=True)

def test_negative_fragment_lists_avoid_names():
    assert cp.negative_fragment(cp.normalize({"preset": "nordic"})) == "orange, crimson red"
```

- [ ] **Step 2:** `.venv/bin/pytest -q tests/test_color_palette.py`. Expected: FAIL (module missing).
- [ ] **Step 3:** Implement the module. `prompt_fragment` format is fixed: `"color palette: " + ", ".join(names) + "; mostly " + names[0]`, where each name is `f"{name} ({hex})"` when `hex_codes`. `negative_fragment` is `", ".join(color_name(h) for h in avoid)`, or `""` when `avoid` is empty. Name the preset colours in `NAMES` so the expected strings above hold: `#E8772E` "orange", `#D7263D` "crimson red", `#C9D1D9` "fog grey", `#A7C4D9` "glacier blue", `#5B7083` "slate blue", `#2E3440` "charcoal". Use stdlib sRGB→OKLab conversion (`_oklab(hex) -> tuple[float, float, float]`), shared with Task 2.
- [ ] **Step 4:** Re-run. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(studio): add colour palette model and prompt fragments`

> ⚠️ RECHECK (live run, in the PR): whether FLUX-family encoders follow hex
> codes better than names, run per profile (each of `flux3_klein` and
> `flux3_edit` separately, and any other profile considered). For each: 4
> presets x 3 matched seeds, names vs names-plus-hex. Score each output by the
> mean OKLab distance from every palette colour to the nearest of its 5
> `dominant_colors`. Enable `prompt_hex_colors` on that profile only if hex
> scores lower in at least 10 of 12 pairs and lower on average by at least
> 0.02, and add it to `HEX_PROFILES_WITH_EVIDENCE` in the same commit.
> Untested or inconclusive profiles stay on names. Record inputs, scores and
> pass/fail, or "not run".

---

### Task 2: LUT, image grade and video grade

**Files:**
- Modify: `app/color_palette.py`
- Test: `tests/test_color_palette.py`

**Interfaces:**
- Consumes: `normalize()`, `_oklab()` from Task 1.
- Produces:
  - `LUT_SIZE = 17`
  - `build_lut(palette: dict) -> ImageFilter.Color3DLUT`, with strength baked in (identity at 0).
  - `write_cube(lut: ImageFilter.Color3DLUT, path: Path) -> None`
  - `grade_image(src: Path, dst: Path, palette: dict) -> None`: always writes PNG and preserves alpha.
  - `async grade_video(src: Path, dst: Path, palette: dict) -> None`: raises `PaletteError` when ffmpeg is missing or fails.
  - `FFMPEG = "ffmpeg"`

- [ ] **Step 1: Write failing tests**

```python
from PIL import Image

def test_strength_zero_is_identity(tmp_path):
    src = tmp_path / "a.png"; Image.new("RGB", (8, 8), (200, 60, 20)).save(src)
    cp.grade_image(src, tmp_path / "b.png", cp.normalize({"preset": "nordic", "strength": 0}))
    assert Image.open(tmp_path / "b.png").getpixel((0, 0))[:3] == (200, 60, 20)

def test_grade_pulls_toward_palette_and_away_from_avoid(tmp_path):
    src = tmp_path / "a.png"; Image.new("RGB", (8, 8), (232, 119, 46)).save(src)  # Nordic avoid orange
    cp.grade_image(src, tmp_path / "b.png", cp.normalize({"preset": "nordic", "strength": 100}))
    r, g, b = Image.open(tmp_path / "b.png").convert("RGB").getpixel((0, 0))
    assert b > 46 and r < 232  # cooler, less orange

@pytest.mark.parametrize("mode", ["RGBA", "LA", "L", "P"])
def test_grade_keeps_alpha_and_accepts_modes(tmp_path, mode):
    src = tmp_path / "a.png"; Image.new(mode, (4, 4)).save(src)
    cp.grade_image(src, tmp_path / "b.png", cp.normalize({"preset": "neon"}))
    out = Image.open(tmp_path / "b.png")
    assert ("A" in out.getbands()) == ("A" in Image.open(src).getbands())

def test_grade_preserves_alpha_exactly(tmp_path):
    # RGBA gradient alpha (0..255), and an indexed PNG with tRNS transparency
    # (P mode, transparency=0). Graded alpha channel bytes equal the source's
    # (P is compared after convert("RGBA")).

def test_empty_avoid_changes_nothing_extra(tmp_path):
    # Same include list and strength with avoid=[] vs avoid absent: identical output.

def test_write_cube_header_and_rows(tmp_path):
    lut = cp.build_lut(cp.normalize({"preset": "rustic"}))
    cp.write_cube(lut, tmp_path / "p.cube")
    lines = (tmp_path / "p.cube").read_text().splitlines()
    assert "LUT_3D_SIZE 17" in lines
    assert len([l for l in lines if l and l[0].isdigit()]) == 17 ** 3

async def test_grade_video_raises_without_ffmpeg(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "FFMPEG", str(tmp_path / "missing-ffmpeg"))
    with pytest.raises(cp.PaletteError):
        await cp.grade_video(tmp_path / "a.mp4", tmp_path / "b.mp4", cp.normalize({"preset": "neon"}))

async def test_grade_video_command(tmp_path, monkeypatch):
    # Capture asyncio.create_subprocess_exec args with a fake process (returncode 0, writes dst).
    ...
    assert "lut3d=palette.cube:interp=tetrahedral" in args
    assert ["-map", "0:a?"] == args[args.index("0:v") + 1: args.index("0:v") + 3]
```

The last test's `...` is the fake-process setup; follow the subprocess fakes already used for exports, if any (`grep -n create_subprocess_exec tests/`), otherwise a small `async def fake_exec(*args, **kw)` returning an object with `communicate()` and `returncode = 0`.

- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3: Implement.** Use `Color3DLUT.generate(LUT_SIZE, _map)`, where `_map(r, g, b)` is the one algorithm the tests don't pin down:

```text
lab = oklab(r,g,b); s = strength/100
P = include colours in OKLab; dom_i = 1 - 0.1*i
w_i = dom_i * exp(-dist_ab(lab, P_i)^2 / SIGMA^2)      SIGMA = 0.08
target_ab = Σ w_i·ab_i / Σ w_i   (nearest P_i if Σ w_i < 1e-6)
keep = clamp(chroma(lab) / NEUTRAL_C, 0.25, 1)           NEUTRAL_C = 0.04  (protects greys/whites)
k = max over avoid a of max(0, 1 - dist_ab(lab, a)/AVOID_R)   AVOID_R = 0.12; k = 0 when avoid is empty
t = min(1, s*keep + k*s)
ab' = lerp(lab.ab, target_ab, t) * (1 - 0.5*k*s)
L'  = lerp(lab.L, nearest_P.L, 0.2*s)
return srgb(clamp(L', ab'))
```

  - `write_cube`: `TITLE "Kiyora palette"`, `LUT_3D_SIZE 17`, `DOMAIN_MIN 0 0 0`, `DOMAIN_MAX 1 1 1`, then `f"{r:.6f} {g:.6f} {b:.6f}"` rows in Pillow table order (red fastest).
  - `grade_image`: `ImageOps.exif_transpose`; `P`/`PA` with transparency and `LA` convert to `RGBA` first; split alpha if present, `convert("RGB").filter(lut)`, re-attach the original alpha band untouched, save PNG.
  - `grade_video`: write `palette.cube` next to `dst`, then run with `cwd=dst.parent`: `[FFMPEG, "-y", "-i", str(src), "-vf", "lut3d=palette.cube:interp=tetrahedral", "-map", "0:v", "-map", "0:a?", "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(dst)]`. On `FileNotFoundError`, non-zero exit or missing `dst`: delete `dst` and raise `PaletteError(f"ffmpeg failed: {stderr[-400:]}")`. Always delete the `.cube` afterwards.
- [ ] **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(studio): grade images and videos with a palette LUT`

> The 35% default strength is decided.
>
> ⚠️ RECHECK: the LUT algorithm, the constants (SIGMA, NEUTRAL_C, AVOID_R) and
> how the 35% default looks. Run a throwaway visual spike on 3–4 real takes
> per preset at 20/35/60% before merging. Tune the constants only.

> Verified in review: Pillow `Color3DLUT` and FFmpeg `lut3d` both read
> red-fastest order. A 17³ channel-permutation LUT mapped RGB (32,96,192) to
> (192,32,96) in both. Add `test_write_cube_matches_pillow_order`: write a
> permutation LUT, parse the `.cube` rows back, and assert row
> `r + g*17 + b*17*17` holds the permuted value.

> ⚠️ RECHECK: ffmpeg `lut3d` availability in the ffmpeg shipped or expected on
> the target host (WSL/Linux). It wasn't checked: ffmpeg isn't installed on the
> planning machine. Run `ffmpeg -hide_banner -filters | grep lut3d` on the host,
> and add a line to `kiyora doctor` only if it is commonly missing.

> Measured in review: a prototype Nordic 35% LUT took 19–20 ms to build and
> 71–73 ms to filter 3840×2160 RGB (three local runs, excluding I/O). No
> further image timing is needed; video timing on the target host stays open
> (below).

> ⚠️ RECHECK: video grade time. A libx264 re-encode at CRF 18 for a typical
> Wan clip adds wall time inside the job. Measure on a real clip; if it
> exceeds ~20% of generation time, consider `-preset faster`.

---

### Task 3: Profile signals (hex support and negative use)

**Files:**
- Modify: `app/workflows.py` (`Profile`: add `prompt_hex_colors: bool = False`; load from `manifest.get("prompt_hex_colors", False)` beside `prompt_optional` ~line 583)
- No shipped manifest sets `prompt_hex_colors` in this task. Every profile defaults to names. A manifest gains `"prompt_hex_colors": true` only in a commit that includes that profile's matched-seed results (see the RECHECK in Task 1).
- Modify: `app/color_palette.py`
- Test: `tests/test_workflows.py`, `tests/test_color_palette.py`

**Interfaces:**
- Produces: `uses_negative(profile: Profile, params: dict[str, Any]) -> bool`. True when `"negative" in profile.params` and the effective cfg is > 1.0. Effective cfg is `params["cfg"]` when the profile maps `cfg`, else `profile.defaults["cfg"]`, else the KSampler `cfg` in the profile's workflow graph; when none is found, treat it as unknown → True.

- [ ] **Step 1: Failing tests**
  - `test_hex_palette_flag_defaults_off_and_loads`: a fixture manifest with `"prompt_hex_colors": true` loads as `True`; one without the key loads as `False`. Every shipped profile whose results are not recorded loads as `False` (assert the shipped set equals `HEX_PROFILES_WITH_EVIDENCE`, a tuple in the test that starts empty).
  - `test_uses_negative_follows_cfg_and_mapping`: parametrize over real manifests: `sdxl_photo` → True, `flux3_klein` → False (cfg 1.0), `flux3_edit` → False (no negative mapping), `sdxl_fast` → False and `sdxl_lightning_mac` → False (workflow CFG 1), `wan_t2v` → True, `wan_t2v_paid_fast` → False, and `flux3_klein` with `{"cfg": 3.5}` → True. A `cfg` override counts only where the profile maps `cfg` (`"cfg" in profile.params`); otherwise the default stands.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(workflows): add the hex colour prompting profile flag`

> Verified in review: both SDXL fast/lightning workflows set CFG 1, so the
> workflow-graph fallback above returns False for them.

---

### Task 4: Studio settings, item override, resolution and transfer

**Files:**
- Modify: `app/studio.py` (`DEFAULT_SETTINGS`, `clean_item_params`, `resolve_generation`)
- Modify: `app/studio_transfer.py` (`LOOK_KEYS` += `"palette"`)
- Modify: `app/main.py` (`studio_update_project` validation; new `GET /api/studio/palettes`)
- Test: `tests/test_studio.py`

**Interfaces:**
- Consumes: `color_palette.normalize`, `normalize_override`, `presets_public`, `PaletteError`.
- Produces:
  - `resolve_generation(...)` result gains `"palette": dict | None`. Item `params.palette` is popped (never reaches the workflow): `False` → `None`, dict → it, absent → `settings.get("palette")`.
  - `clean_item_params` normalizes `params["palette"]` with `normalize_override`. `None` deletes the key. `PaletteError` is re-raised as `StudioError`.
  - `PATCH /api/studio/projects/{id}`: when `settings` contains `palette`, it is normalized (400 on `PaletteError`, null/{} stored as absent).
  - `GET /api/studio/palettes` → `{"presets": presets_public(), "limits": {"include": 5, "avoid": 3}, "default_strength": 35}`.

- [ ] **Step 1: Failing tests** (extend the patterns around `test_item_region_is_validated_stored_and_kept_out_of_generation`):
  - `test_project_palette_is_validated_and_stored`: a PATCH with `{"preset": "rustic"}` stores the normalized dict; a PATCH with `include` of 6 colours → 400.
  - `test_item_palette_override_inherit_off_custom`: call `resolve_generation` three ways. With no item key it returns the project palette; with `False` it returns `None`; with a custom dict it returns the custom palette. In all three, `"palette"` is not in `result["params"]`.
  - `test_palette_travels_with_look`: `studio_transfer.look_of(project)` includes `palette`. Extend the existing look copy/bundle test if one exists (`grep -n look_of tests/`).
  - `test_palette_presets_endpoint`: `GET /api/studio/palettes` returns 4 presets in order nordic, rustic, neon, pastel.
- [ ] **Step 2:** Run `.venv/bin/pytest -q tests/test_studio.py -k palette`. Expected: FAIL.
- [ ] **Step 3:** Implement. Add `"palette": None` to `DEFAULT_SETTINGS`.
- [ ] **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(studio): store and resolve project and scene palettes`

---

### Task 5: Apply the palette when a Studio take is queued

**Files:**
- Modify: `app/color_palette.py`, `app/main.py` (`_studio_job`, ~7168–7195)
- Test: `tests/test_studio.py`

**Interfaces:**
- Consumes: `resolve_generation()["palette"]`, `uses_negative`, `prompt_fragment`, `negative_fragment`, `studio._merge_snippet`.
- Produces: `apply_to_generation(palette: dict | None, *, prompt: str, negative: str, profile: Profile, params: dict, area_edit: bool) -> tuple[str, str, dict | None]`, returning `(prompt, negative, grade_plan)`.
  - When `apply` is `prompt`/`both`, the positive fragment is merged into the prompt (hex only when `profile.prompt_hex_colors`), and the negative fragment is merged into the negative when `uses_negative(profile, params)`.
  - `grade_plan` is `{"include", "avoid", "strength"}` when `apply` is `grade`/`both`, `strength > 0` and not `area_edit`; else `None`.
  - In `_studio_job`, call it right after `resolve_generation` and before the revision/length checks. Pass `area_edit=bool(region)`. Set `params["palette_grade"] = grade_plan` when not `None`.

- [ ] **Step 1: Failing tests** (use the existing Studio generate-endpoint test pattern: `grep -n '/generate' tests/test_studio.py`, which captures the created job):
  - `test_studio_take_carries_palette_prompt_negative_and_grade`: a `sdxl_photo` project with the Nordic palette. The job prompt contains `"color palette: snow white"`, the negative contains `"orange"`, and `params["palette_grade"]["strength"] == 35`.
  - `test_palette_prompt_follows_hex_flag`: on a fixture copy of `flux3_klein` with `prompt_hex_colors` true, the prompt contains `"(#F4F6F8)"`; with it false, the prompt contains `"snow white"` and no `#`. In both, the negative has no `"orange"` (FLUX skips negatives).
  - `test_area_edit_take_gets_prompt_but_no_grade`: an item with `region` (reuse the area test setup) gets the fragment in its prompt and `"palette_grade"` not in params.
  - `test_apply_prompt_only_has_no_grade_plan`: unit test of `apply_to_generation` with `apply="prompt"`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(studio): apply palette to Studio prompts and plan the grade`

---

### Task 6: Grade outputs in the job runner

**Files:**
- Modify: `app/jobs.py` (new `JobManager._grade_outputs`; call it in the ComfyUI success path after `_save_outputs` ~line 759, and in the stable-diffusion.cpp path after `_write_sdcpp_outputs` ~line 2652; `snapshot()` ~3532)
- Test: `tests/test_job_runtime.py`

**Interfaces:**
- Consumes: `params["palette_grade"]`, `color_palette.grade_image`, `grade_video`, `PaletteError`, `media.classify`.
- Produces:
  - `async def _grade_outputs(self, job_id: str, outputs: list[str]) -> tuple[list[str], dict | None]`. It returns `(outputs, None)` when the job has no `palette_grade` or has `region_edit`. Otherwise each image/video output gets a graded sibling `<stem>_graded.png` / `<stem>_graded.mp4` in the same folder. The function returns the graded relative paths (in place of the originals) and `{"originals": [...], "strength": int, "ms": int}`. On `PaletteError` or any exception: every `_graded` file already written for this job is deleted, all originals are returned unchanged with `{"error": str(exc)[:300], "ms": int}`, plus `event("palette_grade_failed", job_id=…)`. Non-media outputs pass through ungraded.
  - The only change to settlement is excluding local grading. The billed interval stays what it is today (`total_ms`, from `_run`'s start to job completion, which includes preparation, download and output saving) minus the grade's own time:
    - `grade_ms = (meta or {}).get("ms", 0)`, measured with `time.monotonic()` around the grade loop only, on success and on failure.
    - `paid.settle(job_id, elapsed_ms=metrics["total_ms"] - grade_ms, …)`. When grading is skipped `meta` is `None`, `grade_ms` is 0 and settlement is unchanged.
    - The caller sets `metrics["palette_grade"] = meta` only when `meta` is not `None`, before `_merge_metrics`.
  - Graded files are registered in `self._owned_outputs[job_id]` so cancel/policy cleanup removes them. Check `_job_cancelled` between files, like `_save_outputs`.
  - `snapshot(job)` gains `"original_outputs"` (the same entry shape as `outputs`, built from `metrics.palette_grade.originals`) and `"palette_grade_error"` (`str | None`).

- [ ] **Step 1: Failing tests** (follow the `_save_outputs` monkeypatch pattern at `tests/test_job_runtime.py:251`):
  - `test_graded_outputs_replace_originals_and_keep_them`: the job has `params.palette_grade` and `_save_outputs` returns one PNG. After the run, `job["outputs"][0]` ends with `_graded.png`, the original file still exists, and `snapshot(job)["original_outputs"][0]["path"]` is the original.
  - `test_area_edit_jobs_are_not_graded`: with `region_edit` plus `palette_grade`, the outputs are unchanged and `metrics` has no `palette_grade`.
  - `test_video_grade_failure_keeps_job_succeeded`: monkeypatch `color_palette.grade_video` to raise `PaletteError("ffmpeg failed")`. The status is `succeeded`, outputs are the originals, and `snapshot(job)["palette_grade_error"]` starts with `"ffmpeg failed"`.
  - `test_cancel_during_grade_removes_graded_files`: cancel between files and confirm no `_graded` file remains.
  - `test_paid_settle_elapsed_with_and_without_grade`, parametrised over skipped, successful and failed grading. A fake `jobs.time.monotonic` advances 1 s for preparation, 4 s inside the faked download in `_save_outputs`, and 2 s inside `_grade_outputs` (when it runs). A paid-tier fake backend with `hourly_usd` set and a spy on `paid.settle` assert it is called exactly once, with `elapsed_ms` 5000 for every case. `metrics.palette_grade.ms` is 2000 for the success and failure cases and absent when skipped.
  - `test_second_output_grade_failure_keeps_all_originals`: two PNG outputs, `grade_image` raises on the second. Outputs are both originals, no `_graded` file exists, the error is recorded.
  - `test_trash_restore_and_delete_cover_graded_and_original`: gallery trash then restore keeps both files and both snapshot lists; `DELETE /api/jobs/{id}` removes both; `DELETE …?keep_files=true` keeps both.
  - `test_retry_keeps_palette_grade_params`: retry a graded take through the existing retry endpoint/helper (`grep -n "def .*retry" app/main.py`) and assert the new job's `params["palette_grade"]` equals the original's.
- [ ] **Step 2:** Run `.venv/bin/pytest -q tests/test_job_runtime.py -k "grade or graded"`. Expected: FAIL.
- [ ] **Step 3:** Implement. Images: `await asyncio.to_thread(color_palette.grade_image, …)`. Videos: `await color_palette.grade_video(…)`.
- [ ] **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(jobs): grade Studio outputs with the take's palette`

> Decision (planner's call): Create has no palette controls in this PR. Fresh
> Create jobs (`collectParams()` → `POST /api/jobs`) never carry a grade: the
> `POST /api/jobs` handler drops `params.palette_grade`, because only
> `_studio_job` may set it. Retry (`/api/jobs/{id}/retry`, `app/main.py`
> ~5163) copies the stored params, so retrying a graded Studio take keeps its
> grade. Test the two paths separately:
> `test_create_job_drops_palette_grade_param` (POST with
> `params.palette_grade` → stored job has none) and the existing
> `test_retry_keeps_palette_grade_params`.

---

### Task 7: Studio UI: brief palette, inspector override, take toggle

**Files:**
- Create: `static/studio-color-palette.js`
- Create: `tests/studio-color-palette-fixture.js`
- Modify: `templates/index.html` (brief block inside `.studio-brief-body`; script tag after `studio-region.js` ~line 1772)
- Modify: `static/studio.js` (`renderStudioPalette(item)` appended after the Recipe box in the inspector body ~1694; `"palette"` added to `preserved` in `collectStudioParams` ~1928; `hasLook` in transfer ~3381 includes `settings.palette`; `renderStudioTake` toggle ~2247; brief render/save beside `saveStudioDescription` ~1044; load `/api/studio/palettes` once into `STUDIO.palettes`)
- Modify: `static/app.css` (Studio section: `.palette-swatches`, `.palette-swatch`, `.palette-presets`)
- Modify: `app/main.py` (~1583: add `"studio-color-palette.js"` to the asset-version file list)
- Test: `tests/test_t006_studio_frontend.py`

**Interfaces:**
- Consumes: `GET /api/studio/palettes`, project `settings.palette`, item `params.palette`, take `original_outputs` / `palette_grade_error`.
- Produces: `window.KiyoraColorPalette` with:
  - `addSwatch(list: string[], hex: string, max: number) -> string[]` (no-op at max or on duplicate)
  - `removeSwatch(list: string[], index: number) -> string[]` (keeps at least one when it is the include list: `removeSwatch(list, i, {min: 1})`)
  - `fromPreset(presets, id) -> palette`
  - `summary(palette | null | false) -> string` (`"Nordic · 35%"`, `"Custom · 5 colors"`, `"None"`)
  - `render(container: HTMLElement, {value, presets, scope: "project" | "item", inherited, onChange}) -> void`

DOM ids (pinned for tests): `#studio-palette` (brief block), `#studio-item-palette` (inspector `details.studio-params`), `#studio-item-palette-mode` (select: `inherit` / `off` / `custom`), `.studio-take-grade` (take toggle seg).

Behaviour:
- The brief block shows preset chips (Nordic, Rustic, Neon, Pastel, Custom, and **None (Default)**, which clears `settings.palette`). Editing a preset's swatches switches the chip to Custom. Then come an **Use** row of up to 5 swatches (`<input type="color">` each, × to remove, **+ Add** while < 5), an **Avoid** row of up to 3, a **Strength** range 0–100 (step 5), and **Apply** as a `.seg` of Prompt / Grade / Both. Every change PATCHes `settings` (debounced 400 ms), like `saveStudioDescription`. The brief summary line appends `summary(palette)`. The project preset chips end with `None (Default)`; new projects start with no palette.
- The inspector section's mode select says `Project (Nordic · 35%)` / `None` / `Custom`; Custom renders the same editor with `scope: "item"` and saves through the item params POST.
- A take with `original_outputs` shows a `.seg.studio-take-grade` with Graded / Original that swaps the thumb `src`. A take with `palette_grade_error` shows a `.chip.warn` "Grade skipped" whose `title` is the error.
- Docs: `docs/guides/studio.md` (new "Color palette" bullet next to Area selection: precedence, layers, area-edit exception, originals kept), `docs/assistant-map.md` (new ids and file), `docs/reference/api.md` (`GET /api/studio/palettes`, `settings.palette`, `params.palette`).

- [ ] **Step 1: Failing tests**
  - Fixture `tests/studio-color-palette-fixture.js` loads `static/studio-color-palette.js` in a `vm` context with a stub `window`. It asserts: `addSwatch` stops at 5 and ignores duplicates; `removeSwatch(include, 0, {min: 1})` on one colour keeps it; `summary(false) === "None"`; `summary(fromPreset(presets, "nordic")) === "Nordic · 35%"`. It prints `Studio color palette fixture: PASS`.
  - Extend `tests/studio-recipes-profile-fixture.js` so an item with `params.palette = {preset: "neon", …}` keeps `palette` after `collectStudioParams`.
  - In `tests/test_t006_studio_frontend.py`: `test_studio_palette_controls_are_wired` asserts `id="studio-palette"` is in the HTML, `studio-color-palette.js` is in the HTML, `"studio-item-palette"`, `"studio-item-palette-mode"`, `"studio-take-grade"` and `"/api/studio/palettes"` are in `studio.js`, and `"studio-color-palette.js"` is in `app/main.py`. A second test runs the new fixture through `node`, like `test_studio_recipe_params_and_profile_choice_fixture`.
- [ ] **Step 2:** `.venv/bin/pytest -q tests/test_t006_studio_frontend.py`. Expected: FAIL.
- [ ] **Step 3:** Implement to match the mock.
- [ ] **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Manual check: `KIYORA_NO_BROWSER=1 kiyora start`, then open a Studio project. Set Nordic, generate one image and one clip take, toggle Graded/Original, and set one scene to None and regenerate. Report what was run; Live ComfyUI is not CI.
- [ ] **Step 6:** Commit: `feat(studio): add colour palette controls to Studio`

---

### Task 8: Typed colour input and Paste

**Files:**
- Modify: `app/color_palette.py` (parser; `normalize` uses it)
- Modify: `static/studio-color-palette.js`, `static/app.css`
- Test: `tests/test_color_palette.py`, `tests/studio-color-palette-fixture.js`

**Interfaces:**
- Produces:
  - `parse_color(value: str) -> str`: returns `#RRGGBB` for `#A7C4D9`, `a7c4d9`, `#abc`, ` rgb( 167 , 196 , 217 ) `. Raises `PaletteError(f"Not a color: {value!r}")` otherwise, including channels > 255.
  - `parse_color_list(text: str, limit: int) -> tuple[list[str], list[str]]`: splits on commas, whitespace and newlines (but keeps `rgb(...)` whole), returns `(colors, rejected)`. `colors` is de-duplicated and capped at `limit`. `rejected` holds the invalid tokens plus any valid ones dropped for the limit. Duplicates are dropped silently.
  - `normalize()` parses every hex through `parse_color` (so `rgb()` is accepted by the API too).
  - JS mirror on `window.KiyoraColorPalette`: `parseColor(value) -> string | null` and `parseColorList(text, limit) -> {colors, rejected}`, with the same rules.

- [ ] **Step 1: Failing tests**

```python
@pytest.mark.parametrize("raw", ["#A7C4D9", "a7c4d9", " #a7c4d9 ", "rgb(167,196,217)", "RGB( 167, 196, 217 )"])
def test_parse_color_forms(raw):
    assert cp.parse_color(raw) == "#A7C4D9"

def test_parse_color_short_hex():
    assert cp.parse_color("#abc") == "#AABBCC"

@pytest.mark.parametrize("raw", ["", "banana", "#12345", "rgb(300,0,0)", "rgb(1,2)"])
def test_parse_color_rejects(raw):
    with pytest.raises(cp.PaletteError):
        cp.parse_color(raw)

def test_parse_color_list_fills_in_order_and_reports_rest():
    colors, rejected = cp.parse_color_list("#fff, banana\nrgb(0, 0, 0) #fff #111 #222 #333 #444", 5)
    assert colors == ["#FFFFFF", "#000000", "#111111", "#222222", "#333333"]
    assert rejected == ["banana", "#444"]
```

  Fixture `tests/studio-color-palette-fixture.js` gains the same cases for `parseColor` / `parseColorList`.
- [ ] **Step 2:** `.venv/bin/pytest -q tests/test_color_palette.py -k parse` and the fixture test. Expected: FAIL.
- [ ] **Step 3: Implement.** Then in `render()`, give each swatch a text field (`.palette-hex`, `maxlength="24"`, value `#RRGGBB`) beside the colour tile; the tile and field stay in sync. Invalid input shows an inline error (`.palette-hex-error`, "Not a color") and keeps the old value. Each list (Use / Avoid) gets a **Paste** text field (`.palette-paste`, placeholder `#F4F6F8, #C9D1D9, …`). Applying it replaces the list with `colors`, and if anything was rejected shows "Skipped: banana, #444".
- [ ] **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(studio): type or paste palette colors`

> ⚠️ RECHECK: typing a value into the native colour picker varies by browser. Chrome and Edge have hex/RGB fields; Safari opens the macOS picker; Firefox is unverified. The text field exists so input never depends on the picker. Check the three browsers once in the manual run.

---

### Task 9: Measure an image's colours (`kiyora_image_palette`)

**Files:**
- Modify: `app/color_palette.py`
- Modify: `app/main.py` (new `GET /api/studio/palettes/measure`; `chat_action` handles `chat:latest`)
- Modify: `app/actions.py` (`ActionContext.attachments`), `app/chat.py` (pass attachments to `actions.issue`)
- Modify: `app/agent_tools.py`, `.opencode/agents/kira-guide.md`
- Test: `tests/test_color_palette.py`, `tests/test_agent_tools.py`, `tests/test_chat_actions.py`

**Interfaces:**
- Produces:
  - `dominant_colors(image: Image.Image, count: int = 5) -> list[dict]`: `[{"hex": "#RRGGBB", "share": float, "name": str}]` sorted by share (descending), share rounded to 3 dp over visible pixels. Method: `ImageOps.exif_transpose`, `thumbnail((256, 256))`, `convert("RGBA")` (this applies indexed-PNG `tRNS` transparency), then keep only pixels with alpha ≥ 128 **before** quantizing: put them in a new `1×N` RGB image and `quantize(colors=count, method=Image.Quantize.MEDIANCUT)` that. Hidden RGB under transparent pixels never enters the quantizer. Merge entries that map to the same hex. `count` is clamped to 1–8. Raises `PaletteError("Image has no visible pixels")` when nothing is opaque.
  - `nearest_preset(colors: list[dict]) -> str | None`: for each preset, a share-weighted mean of each measured colour's OKLab distance to the preset's nearest include colour. Returns the lowest preset id when that score is below `NEAREST_MAX = 0.12`, else `None`.
  - `measure(path: str | Path, count: int = 5) -> dict`: `{"colors": dominant_colors(...), "suggested_preset": nearest_preset(...)}`.
  - `GET /api/studio/palettes/measure?source=job:<id>|upload:<id>&count=5` → `measure(...)` on the job's first image output or the upload's file. 404 for an unknown id, 400 for non-image media or a bad `source`.
  - `@_tool() async def kiyora_image_palette(api, source: str, count: int = 5) -> dict`: calls the endpoint. For `source == "chat:latest"` it raises `AgentToolError("chat:latest is only available in Kira chat")`, because MCP has no chat.
  - `ActionContext.attachments: tuple[str, ...] = ()`. `actions.issue(..., attachments=...)` is called from `chat.py` with **this turn's** decoded image paths only (`_decode_image`, `app/chat.py:443`, called ~880, before `actions.issue` ~969). Each turn's token is bound server-side to its own attachments.
  - In `chat_action`, when `op == "kiyora_image_palette"` and `args.get("source") == "chat:latest"`: measure `context.attachments[-1]` directly (no public API, no path in the request). With no attachment in this turn: 400 "No image in this message". If the file is gone (`_prune_screens` keeps the newest 20, `SCREEN_KEEP`): 410 "That image is no longer available. Attach it again." Never fall back to another turn's image.
- Docstring (the model reads it): "Measure an image's main colors. source: 'chat:latest' (image in this message), 'job:<id>' or 'upload:<id>'. Returns hex codes, how much of the image each covers, a color name and the closest preset."

- [ ] **Step 1: Failing tests**
  - `test_dominant_colors_two_block_image`: a 100×100 image, left 70 px `#2E3440`, right 30 px `#F4F6F8`. Expect two entries; the first is `#2E3440` with share 0.7 (±0.02).
  - `test_dominant_colors_ignores_transparent_and_handles_modes`: RGBA with a transparent half reports only the opaque colour; `L`, `P` and a 1×1 image return at least one entry and do not raise; a fully transparent image raises `PaletteError`.
  - `test_dominant_colors_ignores_hidden_rgb_under_alpha`: 100×100, a 10×10 opaque `#FF0000` block over transparent `(128,128,128,0)`. Expect exactly `[{"hex": "#FF0000", "share": 1.0, …}]`. Repeat with the hidden RGB set to white and to black: same result.
  - `test_dominant_colors_reads_indexed_png_transparency`: a `P` image saved with `transparency=0`, where index 0 is green and covers most pixels. Green is absent from the result.
  - `test_nearest_preset_finds_nordic_and_none_for_far`: the Nordic include colours at equal share → `"nordic"`; pure `#00FF00` → `None`.
  - `test_measure_endpoint_job_and_upload`: a fake succeeded job with a PNG output and an upload → 200 with `colors`; `source=video` job → 400; `source=bad` → 400.
  - `test_image_palette_tool_rejects_chat_latest_outside_chat` in `tests/test_agent_tools.py`.
  - `test_chat_action_image_palette_reads_turn_attachment` in `tests/test_chat_actions.py`: issue a token with `attachments=(str(png),)`, POST `{op: "kiyora_image_palette", args: {source: "chat:latest"}}` → 200 with `colors`; a token without attachments → 400.
  - `test_chat_latest_is_bound_to_its_own_turn`: two overlapping turns with tokens A (red image) and B (blue image). A's call measures red, B's measures blue, regardless of issue order.
  - `test_chat_latest_pruned_file_is_410`: delete A's file, then A's call → 410, and it does not return B's colours.
  - `test_image_palette_tool_rejects_chat_latest_outside_chat` (above) covers the MCP refusal.
- [ ] **Step 2:** Run those tests. Expected: FAIL.
- [ ] **Step 3:** Implement. Add `- action: kiyora_image_palette` to `kira-guide.md` permissions.
- [ ] **Step 4:** Run, plus `tests/test_chat_actions.py::test_guide_permissions_and_plugin_cover_every_studio_tool`. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(kira): measure image colors for palettes`

> ⚠️ RECHECK: `NEAREST_MAX = 0.12` and the 256 px downscale are estimates. Tune them on 5–10 real images per preset.

---

### Task 10: Set a palette from Kira (`kiyora_studio_set_palette`) and show it in Kira's snapshot

**Files:**
- Modify: `app/agent_tools.py`, `.opencode/agents/kira-guide.md`
- Modify: `app/main.py` (`_studio_ui_snapshot`, ~3690)
- Test: `tests/test_agent_tools.py`, `tests/test_agent_policy.py`, `tests/test_studio.py`

**Interfaces:**
- Consumes: `PATCH /api/studio/projects/{id}` and `POST /api/studio/projects/{id}/items/{item_id}` (Task 4 validation), `color_palette.normalize` / `normalize_override`.
- Produces:
  - `@_tool(writes=True) async def kiyora_studio_set_palette(api, project_id: str, palette: dict | bool | None, item_id: str | None = None) -> dict`.
    - No `item_id`: PATCH `settings.palette` (`None` or `False` clears it).
    - With `item_id`: read the project, take the item's current `params`, set `params["palette"]` (`None` removes the key = follow project; `False` = None; dict = custom), then POST the full `params`. The item route replaces `params`, so never send a partial dict.
    - Returns `slim_project(...)`.
  - Docstring: "Set the color palette for a Studio project, or for one scene with item_id. palette: {preset, include, avoid, strength, apply}, or null to follow the project, or false for no palette. Colors accept #RRGGBB or rgb(r,g,b)."
  - `_studio_ui_snapshot` gains `"palette": summary-sized dict | None` (preset, include, avoid, strength, apply) for the project, and `selected_item["palette"]`: `"project"`, `"none"` or the custom dict.

- [ ] **Step 1: Failing tests**
  - `test_set_palette_tool_project_and_item`: with the in-process API, set Rustic on the project → project settings hold it; set `False` on an item → the item's params keep their other keys and hold `palette: false`; set `None` → the key is gone.
  - `test_set_palette_tool_is_a_write`: hidden when `Settings.read_only` is true (follow the read-only tests in `tests/test_agent_policy.py`).
  - `test_studio_snapshot_includes_palette` beside the existing `selected_item` snapshot test (`tests/test_studio.py` ~1686).
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. Add `- action: kiyora_studio_set_palette` to `kira-guide.md`.
- [ ] **Step 4:** Run, plus the guide permissions test. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(kira): set Studio palettes from Kira`

---

### Task 11: Kira guidance and docs

**Files:**
- Modify or create: `.opencode/skills/style-and-palette/SKILL.md` (PR 1 creates it; create it here if this PR lands first, with the same front matter style as `.opencode/skills/prompt-craft/SKILL.md`)
- Modify: `docs/guides/studio.md`, `docs/guides/kira.md`, `docs/guides/mcp.md`, `docs/reference/api.md`

- [ ] **Step 1:** Add a "Palette" section to the skill, five short rules:
  1. With an image, call `kiyora_image_palette` (`chat:latest` for an image in the message). If it is unavailable, estimate by eye and say so.
  2. Name the closest preset, or Custom.
  3. Give the colours as one comma-separated line in a fenced block (ready for **Paste**), e.g. `#F4F6F8, #C9D1D9, #A7C4D9, #5B7083, #2E3440`.
  4. Offer to apply with `kiyora_studio_set_palette` (project, or the selected scene).
  5. If the user declines: "Project brief → Color palette → Paste → Apply".
- [ ] **Step 2:** Docs: `studio.md` (typed and pasted colours), `kira.md` (the two tools and `chat:latest`), `mcp.md` (both tools; `chat:latest` unsupported), `api.md` (`GET /api/studio/palettes/measure`).
- [ ] **Step 3:** `.venv/bin/pytest -q tests/test_docs_panel.py tests/test_chat_actions.py`. Expected: PASS.
- [ ] **Step 4:** Commit: `docs(kira): describe palette tools and guidance`

---

### Task 12: Full verification

- [ ] **Step 1:** `.venv/bin/ruff check .`. Expected: no errors.
- [ ] **Step 2:** `.venv/bin/pytest -q -n auto -m critical`. Expected: all pass.
- [ ] **Step 3:** `.venv/bin/pytest -q tests/test_color_palette.py tests/test_studio.py tests/test_job_runtime.py tests/test_t006_studio_frontend.py tests/test_workflows.py tests/test_agent_tools.py tests/test_agent_policy.py tests/test_chat_actions.py`. Expected: all pass.
- [ ] **Step 4:** Resolve every ⚠️ RECHECK above or list the unresolved ones in the PR body, in impersonal voice with no planning references.
- [ ] **Step 5:** Open the PR: `gh pr create --base develop --title "feat(studio): add colour palette tool"`, with a body ending `🤖 Generated with [Claude Code](https://claude.com/claude-code)`.

---

### Task 13: Remove planning assets (run only after review passes, immediately before merge)

- [ ] **Step 1:** `git rm docs/superpowers/specs/2026-12-31-studio-palette-design.md docs/superpowers/plans/2026-12-31-studio-palette.md docs/superpowers/mocks/2026-12-31-studio-palette.html`
- [ ] **Step 2:** `git commit -m "docs: remove colour palette planning notes"` (with the Co-Authored-By line), then push.
- [ ] **Step 3:** `git ls-files docs/superpowers | grep studio-palette`. Expected: no output. Also `grep -rn "superpowers\|RECHECK" app static templates docs tests`. Expected: no hits from this PR.
- [ ] **Step 4:** Confirm the PR body and squash title contain no planning or process references (AGENTS.md).
