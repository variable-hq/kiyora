# Studio Colour Palette Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> Planning asset. Removed in the final task, right before merge.

**Goal:** Let a Studio project or scene set up to 5 colours to follow and 3 to avoid. The palette steers the prompt and deterministically grades image and video takes.

**Architecture:** A new `app/color_palette.py` holds presets, validation, the prompt and negative fragments, the 3D LUT builder and the image/video graders. `studio.resolve_generation()` resolves the effective palette (item over project). `_studio_job()` applies the prompt layer and stamps `params["palette_grade"]`. `JobManager` grades the saved outputs before marking the job succeeded, keeps the originals and records them in `metrics["palette_grade"]`. The Studio UI adds a palette editor in the Project brief, an inspector override and a Graded/Original toggle on takes.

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
- Checks: `.venv/bin/ruff check .`, `.venv/bin/pytest -q -n auto -m critical`, plus the touched test files.

## Review Focus

1. **Inspector save drops the palette:** `collectStudioParams` deletes keys outside the profile's fields unless they are in `preserved` (`static/studio.js` ~1928). Saving any scene field must keep `params.palette`. Covered in Task 7's fixture.
2. **Area edits:** pixels outside the marked area must stay identical, so a job with `region_edit` gets no grade even when the palette says `grade`/`both`. Covered in Tasks 5 and 6.
3. **ffmpeg missing or failing on a video take:** the job still succeeds with the ungraded file, and the take shows "Grade skipped". Covered in Task 6.
4. **Transparent and greyscale outputs** (Remove background PNGs, `L`/`LA`/`P` modes): the grade keeps the alpha channel and never crashes on mode. Covered in Task 2.
5. **Retry of a graded take:** retrying copies `params`, including `palette_grade`, so the retry grades the same way. A Create-side "rerun with these settings" carrying `palette_grade` must not break job validation. Covered in Task 6.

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

> ⚠️ RECHECK: whether FLUX-family encoders follow hex codes better than names
> is unverified (web search was blocked). Verify with an A/B run on
> `flux3_klein`: the same seed with and without `(#hex)`. If hex adds nothing,
> drop the manifest flag in Task 3 and keep names only.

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
k = max over avoid a of max(0, 1 - dist_ab(lab, a)/AVOID_R)   AVOID_R = 0.12
t = min(1, s*keep + k*s)
ab' = lerp(lab.ab, target_ab, t) * (1 - 0.5*k*s)
L'  = lerp(lab.L, nearest_P.L, 0.2*s)
return srgb(clamp(L', ab'))
```

  - `write_cube`: `TITLE "Kiyora palette"`, `LUT_3D_SIZE 17`, `DOMAIN_MIN 0 0 0`, `DOMAIN_MAX 1 1 1`, then `f"{r:.6f} {g:.6f} {b:.6f}"` rows in Pillow table order (red fastest).
  - `grade_image`: `ImageOps.exif_transpose`, split alpha if present, `convert("RGB").filter(lut)`, re-attach alpha, save PNG.
  - `grade_video`: write `palette.cube` next to `dst`, then run with `cwd=dst.parent`: `[FFMPEG, "-y", "-i", str(src), "-vf", "lut3d=palette.cube:interp=tetrahedral", "-map", "0:v", "-map", "0:a?", "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(dst)]`. On `FileNotFoundError`, non-zero exit or missing `dst`: delete `dst` and raise `PaletteError(f"ffmpeg failed: {stderr[-400:]}")`. Always delete the `.cube` afterwards.
- [ ] **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(studio): grade images and videos with a palette LUT`

> The 35% default strength is decided.
>
> ⚠️ RECHECK: the LUT algorithm, the constants (SIGMA, NEUTRAL_C, AVOID_R) and
> how the 35% default looks. Run a throwaway visual spike on 3–4 real takes
> per preset at 20/35/60% before merging. Tune the constants only.

> ⚠️ RECHECK: Pillow `Color3DLUT` table order (red fastest) must match the
> `.cube` convention, or video and image grades will differ. Verify by grading
> one frame both ways and diffing.

> ⚠️ RECHECK: ffmpeg `lut3d` availability in the ffmpeg shipped or expected on
> the target host (WSL/Linux). It wasn't checked: ffmpeg isn't installed on the
> planning machine. Run `ffmpeg -hide_banner -filters | grep lut3d` on the host,
> and add a line to `kiyora doctor` only if it is commonly missing.

> ⚠️ RECHECK: Pillow LUT cost on large images. On the planning machine a
> 2048² image took about 45 ms with a trivial LUT. Measure 4K and a real
> palette LUT build (17³ Python callbacks), and record the numbers in the PR.

> ⚠️ RECHECK: video grade time. A libx264 re-encode at CRF 18 for a typical
> Wan clip adds wall time inside the job. Measure on a real clip; if it
> exceeds ~20% of generation time, consider `-preset faster`.

---

### Task 3: Profile signals (hex support and negative use)

**Files:**
- Modify: `app/workflows.py` (`Profile`: add `prompt_hex_colors: bool = False`; load from `manifest.get("prompt_hex_colors", False)` beside `prompt_optional` ~line 583)
- Modify: `workflows/flux3_klein/manifest.json`, `workflows/flux3_edit/manifest.json` (add `"prompt_hex_colors": true`)
- Modify: `app/color_palette.py`
- Test: `tests/test_workflows.py`, `tests/test_color_palette.py`

**Interfaces:**
- Produces: `uses_negative(profile: Profile, params: dict[str, Any]) -> bool`. True when `"negative" in profile.params` and the effective cfg is > 1.0. Effective cfg is `params["cfg"]`, else `profile.defaults["cfg"]`; when neither exists, treat it as unknown → True.

- [ ] **Step 1: Failing tests**
  - `test_flux3_profiles_declare_hex_palette_support`: the registry loads `flux3_klein` and `flux3_edit` with `prompt_hex_colors is True`, and `sdxl_photo` with `False`.
  - `test_uses_negative_follows_cfg_and_mapping`: parametrize over real manifests: `sdxl_photo` → True, `flux3_klein` → False (cfg 1.0), `flux3_edit` → False (no negative mapping), `wan_t2v` → True, `wan_t2v_paid_fast` → False, and `flux3_klein` with `{"cfg": 3.5}` → True.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(workflows): declare hex colour prompting for FLUX 3 profiles`

> ⚠️ RECHECK: `sdxl_fast` and `sdxl_lightning_mac` have no `defaults.cfg`, so
> they are treated as negative-capable. Read their workflow KSampler cfg; if
> it is ≤ 1.0, add `defaults.cfg` or accept a harmless no-op negative.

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
  - `test_flux_take_uses_hex_and_skips_negative`: on `flux3_klein`, the prompt contains `"(#F4F6F8)"` and the negative has no `"orange"`.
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
  - `async def _grade_outputs(self, job_id: str, outputs: list[str]) -> tuple[list[str], dict | None]`. It returns `(outputs, None)` when the job has no `palette_grade` or has `region_edit`. Otherwise each image/video output gets a graded sibling `<stem>_graded.png` / `<stem>_graded.mp4` in the same folder. The function returns the graded relative paths (in place of the originals) and `{"originals": [...], "strength": int, "ms": int}`. On `PaletteError` or any exception: originals are returned unchanged with `{"error": str(exc)[:300]}`, plus `event("palette_grade_failed", job_id=…)`. Non-media outputs pass through ungraded.
  - The caller sets `metrics["palette_grade"] = meta` before `_merge_metrics`.
  - Graded files are registered in `self._owned_outputs[job_id]` so cancel/policy cleanup removes them. Check `_job_cancelled` between files, like `_save_outputs`.
  - `snapshot(job)` gains `"original_outputs"` (the same entry shape as `outputs`, built from `metrics.palette_grade.originals`) and `"palette_grade_error"` (`str | None`).

- [ ] **Step 1: Failing tests** (follow the `_save_outputs` monkeypatch pattern at `tests/test_job_runtime.py:251`):
  - `test_graded_outputs_replace_originals_and_keep_them`: the job has `params.palette_grade` and `_save_outputs` returns one PNG. After the run, `job["outputs"][0]` ends with `_graded.png`, the original file still exists, and `snapshot(job)["original_outputs"][0]["path"]` is the original.
  - `test_area_edit_jobs_are_not_graded`: with `region_edit` plus `palette_grade`, the outputs are unchanged and `metrics` has no `palette_grade`.
  - `test_video_grade_failure_keeps_job_succeeded`: monkeypatch `color_palette.grade_video` to raise `PaletteError("ffmpeg failed")`. The status is `succeeded`, outputs are the originals, and `snapshot(job)["palette_grade_error"]` starts with `"ffmpeg failed"`.
  - `test_cancel_during_grade_removes_graded_files`: cancel between files and confirm no `_graded` file remains.
  - `test_retry_keeps_palette_grade_params`: retry a graded take through the existing retry endpoint/helper (`grep -n "def .*retry" app/main.py`) and assert the new job's `params["palette_grade"]` equals the original's.
- [ ] **Step 2:** Run `.venv/bin/pytest -q tests/test_job_runtime.py -k "grade or graded"`. Expected: FAIL.
- [ ] **Step 3:** Implement. Images: `await asyncio.to_thread(color_palette.grade_image, …)`. Videos: `await color_palette.grade_video(…)`.
- [ ] **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(jobs): grade Studio outputs with the take's palette`

> Decision (planner's call): Create has no palette controls in this PR, so the
> Create job builder strips `palette_grade` from carried-over params. Grading
> never runs on a Create job the user can't see a palette on. Add
> `test_create_rerun_strips_palette_grade` alongside this task's tests.
>
> ⚠️ RECHECK: confirm which Create path copies params on rerun ("rerun with
> these settings") and put the strip there.

> ⚠️ RECHECK: confirm job deletion and gallery trash remove the `_graded`
> siblings and originals. They share the job folder, so deleting the folder
> should cover both; verify `_job_output_dir` deletion in `app/main.py`.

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
  - `summary(palette | null | false) -> string` (`"Nordic · 35%"`, `"Custom · 5 colors"`, `"Off"`)
  - `render(container: HTMLElement, {value, presets, scope: "project" | "item", inherited, onChange}) -> void`

DOM ids (pinned for tests): `#studio-palette` (brief block), `#studio-item-palette` (inspector `details.studio-params`), `#studio-item-palette-mode` (select: `inherit` / `off` / `custom`), `.studio-take-grade` (take toggle seg).

Behaviour:
- The brief block shows preset chips (Nordic, Rustic, Neon, Pastel, Custom, and **None (Default)**, which clears `settings.palette`). Editing a preset's swatches switches the chip to Custom. Then come an **Use** row of up to 5 swatches (`<input type="color">` each, × to remove, **+ Add** while < 5), an **Avoid** row of up to 3, a **Strength** range 0–100 (step 5), and **Apply** as a `.seg` of Prompt / Grade / Both. Every change PATCHes `settings` (debounced 400 ms), like `saveStudioDescription`. The brief summary line appends `summary(palette)`. The project preset chips end with `None (Default)`; new projects start with no palette.
- The inspector section's mode select says `Project (Nordic · 35%)` / `None` / `Custom`; Custom renders the same editor with `scope: "item"` and saves through the item params POST.
- A take with `original_outputs` shows a `.seg.studio-take-grade` with Graded / Original that swaps the thumb `src`. A take with `palette_grade_error` shows a `.chip.warn` "Grade skipped" whose `title` is the error.
- Docs: `docs/guides/studio.md` (new "Color palette" bullet next to Area selection: precedence, layers, area-edit exception, originals kept), `docs/assistant-map.md` (new ids and file), `docs/reference/api.md` (`GET /api/studio/palettes`, `settings.palette`, `params.palette`).

- [ ] **Step 1: Failing tests**
  - Fixture `tests/studio-color-palette-fixture.js` loads `static/studio-color-palette.js` in a `vm` context with a stub `window`. It asserts: `addSwatch` stops at 5 and ignores duplicates; `removeSwatch(include, 0, {min: 1})` on one colour keeps it; `summary(false) === "Off"`; `summary(fromPreset(presets, "nordic")) === "Nordic · 35%"`. It prints `Studio color palette fixture: PASS`.
  - Extend `tests/studio-recipes-profile-fixture.js` so an item with `params.palette = {preset: "neon", …}` keeps `palette` after `collectStudioParams`.
  - In `tests/test_t006_studio_frontend.py`: `test_studio_palette_controls_are_wired` asserts `id="studio-palette"` is in the HTML, `studio-color-palette.js` is in the HTML, `"studio-item-palette"`, `"studio-item-palette-mode"`, `"studio-take-grade"` and `"/api/studio/palettes"` are in `studio.js`, and `"studio-color-palette.js"` is in `app/main.py`. A second test runs the new fixture through `node`, like `test_studio_recipe_params_and_profile_choice_fixture`.
- [ ] **Step 2:** `.venv/bin/pytest -q tests/test_t006_studio_frontend.py`. Expected: FAIL.
- [ ] **Step 3:** Implement to match the mock.
- [ ] **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Manual check: `KIYORA_NO_BROWSER=1 kiyora start`, then open a Studio project. Set Nordic, generate one image and one clip take, toggle Graded/Original, and set one scene to Off and regenerate. Report what was run; Live ComfyUI is not CI.
- [ ] **Step 6:** Commit: `feat(studio): add colour palette controls to Studio`

---

### Task 8: Full verification

- [ ] **Step 1:** `.venv/bin/ruff check .`. Expected: no errors.
- [ ] **Step 2:** `.venv/bin/pytest -q -n auto -m critical`. Expected: all pass.
- [ ] **Step 3:** `.venv/bin/pytest -q tests/test_color_palette.py tests/test_studio.py tests/test_job_runtime.py tests/test_t006_studio_frontend.py tests/test_workflows.py`. Expected: all pass.
- [ ] **Step 4:** Resolve every ⚠️ RECHECK above or list the unresolved ones in the PR body, in impersonal voice with no planning references.
- [ ] **Step 5:** Open the PR: `gh pr create --base develop --title "feat(studio): add colour palette tool"`, with a body ending `🤖 Generated with [Claude Code](https://claude.com/claude-code)`.

---

### Task 9: Remove planning assets (run only after review passes, immediately before merge)

- [ ] **Step 1:** `git rm docs/superpowers/specs/2026-12-31-studio-palette-design.md docs/superpowers/plans/2026-12-31-studio-palette.md docs/superpowers/mocks/2026-12-31-studio-palette.html`
- [ ] **Step 2:** `git commit -m "docs: remove colour palette planning notes"` (with the Co-Authored-By line), then push.
- [ ] **Step 3:** `git ls-files docs/superpowers | grep studio-palette`. Expected: no output. Also `grep -rn "superpowers\|RECHECK" app static templates docs tests`. Expected: no hits from this PR.
- [ ] **Step 4:** Confirm the PR body and squash title contain no planning or process references (AGENTS.md).
