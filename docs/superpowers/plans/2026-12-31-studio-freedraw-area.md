# Studio Free-Draw Area Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> Planning asset. Remove before merge (final task).

**Goal:** Let a Studio area edit use a free-drawn (lasso) outline, so only the pixels inside the drawn shape change, and make area edits paste back on stable-diffusion.cpp as they do on ComfyUI.

**Architecture:** The lasso is stored as normalised polygon points plus a server-derived bounding box on `item.params.region`. Cropping is unchanged: it uses the bbox. Only the paste-back mask changes, drawn as a feathered polygon when points are present. The Area modal gains a mode toggle and an SVG overlay. The inspector preview draws the same outline.

**Tech Stack:** Python 3.12, FastAPI, Pillow, vanilla JS, pytest, node fixtures.

**Spec:** `docs/superpowers/specs/2026-12-31-studio-freedraw-area-design.md`

**Mock:** `docs/superpowers/mocks/2026-12-31-studio-freedraw-area.html`

## Global Constraints

- Branch `feat/studio-freedraw-area` from `develop`; PR into `develop` (`gh pr create --base develop`).
- No new dependencies; no frontend build step; `from __future__ import annotations`, type hints.
- Rectangle regions keep today's shape (`shape: "rect"`) and decode to the same composite pixels as today.
- Lasso region: `{"shape": "lasso", "points": [[x, y], ...], "x", "y", "w", "h", "source"}`. All values are fractions in 0–1, rounded to 4 dp.
- Server accepts 3–256 points. The client thins points closer than 0.005, caps at 200, and needs a bbox ≥ 0.02 on both sides (`MIN`).
- Server rejects a polygon area below 0.0001 (shoelace, in fraction units) or a bbox side below 0.01. This matches the rectangle rule.
- Commit format `<type>(studio): <imperative summary>`, impersonal voice, ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Checks before done: `.venv/bin/ruff check .`, `.venv/bin/pytest -q -n auto -m critical`, `.venv/bin/pytest -q -n auto tests/test_studio.py tests/test_t006_studio_frontend.py tests/test_sdcpp_engine.py`.
- No internal process references or planning names in code, comments, commits or PR text.

## Review Focus

1. **Self-intersecting lasso** (a figure-8) must save and composite without error. Pinned in Task 1 (`test_normalize_region_accepts_self_intersecting_lasso`) and Task 2 (`test_region_edit_lasso_self_intersecting_does_not_crash`).
2. **Accidental click or tiny scribble** must save nothing, and any previous shape is cleared only by an explicit Clear. Pinned in Task 5 fixture (`lassoResult` returns `null`).
3. **Shape touching the image edge** must reach the edge at full strength, with no fade at the border. Pinned in Task 2 (`test_region_edit_lasso_touching_edge_reaches_border`).
4. **Source image changed after drawing** must show the stale warning and keep the "select it again" 400, the same as a rectangle. Pinned in Task 3 (`test_studio_job_with_stale_lasso_source_is_rejected`).
5. **Oversized or malformed point lists from API or agent callers** must return a fast 400, never a slow composite. Pinned in Task 1 (`test_normalize_region_rejects_bad_lasso`, 257 points case).
6. **Pixels just outside the drawn outline** must decode identical to the source; the feather runs inward only. A symmetric blur leaks outward (a radius-4 blur gave mask value 116 one pixel outside a bow-tie edge on Pillow 13). Pinned in Task 2 (`test_region_edit_lasso_feather_stays_inside_outline`, including a thin shape and border contact).
7. **Output dimensions** equal the source on both engines. Pinned in Task 2 (ComfyUI writer) and Task 4 (stable-diffusion.cpp writer).
8. **A single vertex on the image border** must not move the sloping edges beside it. Moving the vertex before drawing the clip mask gave 158 at a pixel that should stay 0 (Pillow 13, 160×200). Pinned in Task 2 (`test_region_edit_lasso_border_vertex_does_not_move_sloping_edges`).

---

### Task 0: Branch and planning assets

**Files:** the spec, this plan and the mock under `docs/superpowers/`.

- [ ] **Step 1:** `git switch develop && git pull --ff-only upstream develop && git switch -c feat/studio-freedraw-area`
- [ ] **Step 2:** Commit the planning assets:

```bash
git add docs/superpowers/specs/2026-12-31-studio-freedraw-area-design.md \
        docs/superpowers/plans/2026-12-31-studio-freedraw-area.md \
        docs/superpowers/mocks/2026-12-31-studio-freedraw-area.html
git commit -m "docs(studio): add free-draw area planning notes" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 1: Validate and store lasso regions

**Files:**
- Modify: `app/studio.py` (`normalize_region`, ~line 474)
- Test: `tests/test_studio.py`

**Interfaces:**
- Produces: `normalize_region(raw: Any) -> dict[str, Any]`. It accepts `shape` `"rect"` (unchanged output) or `"lasso"`. For lasso it returns `{"shape": "lasso", "points": list[list[float]], "x", "y", "w", "h", "source"}`, with the bbox derived from the points (any client-sent `x/y/w/h` is ignored). Also produces module constants `LASSO_MIN_POINTS = 3`, `LASSO_MAX_POINTS = 256`, `LASSO_MIN_AREA = 0.0001`.

- [ ] **Step 1: Write the failing tests**

```python
def test_normalize_region_accepts_lasso_and_derives_bbox():
    region = studio.normalize_region({
        "shape": "lasso", "source": "job:abc", "x": 0.9, "w": 0.9,
        "points": [[0.1, 0.2], [0.5, 0.2], [0.30004, 0.6]],
    })
    assert region == {
        "shape": "lasso", "points": [[0.1, 0.2], [0.5, 0.2], [0.3, 0.6]],
        "x": 0.1, "y": 0.2, "w": 0.4, "h": 0.4, "source": "job:abc",
    }

def test_normalize_region_accepts_self_intersecting_lasso():
    figure8 = [[0.1, 0.1], [0.5, 0.5], [0.1, 0.5], [0.5, 0.1]]
    assert studio.normalize_region({"shape": "lasso", "points": figure8})["w"] == 0.4

@pytest.mark.parametrize("points", [
    [[0.1, 0.1], [0.2, 0.2]],                      # fewer than 3
    [[0.1, 0.1], [0.2, 0.2], [1.2, 0.3]],          # out of range
    [[0.1, 0.1], [0.2, "a"], [0.3, 0.3]],          # non-numeric
    [[0.1, 0.1], [0.2, 0.2], [0.3, 0.3]],          # collinear, zero area
    [[0.1, 0.1], [0.105, 0.1], [0.1, 0.105]],      # bbox under 1%
    [[0.5, 0.5]] * 257,                            # too many points
    "nope",
])
def test_normalize_region_rejects_bad_lasso(points):
    with pytest.raises(studio.StudioError):
        studio.normalize_region({"shape": "lasso", "points": points})

def test_normalize_region_rejects_unknown_shape():
    with pytest.raises(studio.StudioError, match="rectangle or a free-drawn"):
        studio.normalize_region({"shape": "circle", "x": 0, "y": 0, "w": 0.5, "h": 0.5})
```

Also extend `test_item_region_is_validated_stored_and_kept_out_of_generation`: POST a lasso region to the item, assert 200, assert `params.region.shape == "lasso"`, and assert `resolve_generation` drops it.

- [ ] **Step 2:** Run `.venv/bin/pytest -q tests/test_studio.py -k "normalize_region or item_region"`. Expected: the new tests FAIL with "region must be a rectangle".

- [ ] **Step 3: Implement.** In `normalize_region`, branch on `shape`. Leave the rect branch as is. Unknown shapes raise `StudioError("region must be a rectangle or a free-drawn shape")`. For the lasso branch:
  - Validate the list length (3–256), then each point (a 2-item list of finite numbers in 0–1).
  - Round points to 4 dp.
  - Compute the shoelace area and require ≥ `LASSO_MIN_AREA`.
  - Derive the bbox and require each side ≥ 0.01.
  - Keep `source[:120]`.

- [ ] **Step 4:** Run the Step 2 command. Expected: PASS. Then run `.venv/bin/pytest -q tests/test_studio.py`. Expected: PASS.

- [ ] **Step 5: Commit** `feat(studio): accept free-drawn area outlines`.

---

### Task 2: Paste back through a polygon mask

**Files:**
- Modify: `app/region_edit.py` (`composite`)
- Test: `tests/test_studio.py`

**Interfaces:**
- Consumes: a plan whose `region` may include `"points"` (fractions of the full source).
- Produces: `composite(source_path, plan, generated) -> bytes`, signature unchanged. When `plan["region"].get("points")` is present, the mask is the polygon. Otherwise the rectangle path runs untouched. New private helper `_polygon_mask(plan: dict[str, Any], box_size: tuple[int, int], feather: float, reach: int) -> Image.Image`.

- [ ] **Step 1: Characterise the rectangle output first.** This test must pass on the current code before any change:

```python
def test_region_edit_rect_composite_bytes_are_unchanged(tmp_path):
    # Deterministic source and generated images; hash recorded from the pre-change code.
    ...
    assert hashlib.sha256(out_bytes).hexdigest() == RECT_COMPOSITE_SHA256
```

Build a 400×300 source with a horizontal gradient (`Image.linear_gradient("L").resize(...)` merged to RGB), and a solid generated crop. Run once on unmodified code and record the digest of the **decoded pixels** (`hashlib.sha256(Image.open(io.BytesIO(out_bytes)).tobytes())`), not the PNG bytes, which depend on the zlib build. Paste it into `RECT_COMPOSITE_SHA256` and commit it with this task. The rectangle path keeps its existing symmetric feather unchanged.

- [ ] **Step 2: Write the failing lasso tests**

```python
def test_region_edit_lasso_composites_only_inside_polygon(tmp_path):
    # 400x300 solid source; triangle (0.25,0.25) (0.75,0.25) (0.25,0.75)
    # plan = prepare(bbox) + {"region": {..bbox.., "points": triangle}}
    assert out.getpixel((130, 100)) == (250, 10, 10)     # deep inside triangle
    assert out.getpixel((280, 200)) == (20, 90, 160)     # inside bbox, outside triangle
    assert out.getpixel((5, 5)) == (20, 90, 160)         # outside bbox

def test_region_edit_lasso_touching_edge_reaches_border(tmp_path):
    # triangle (0,0.2) (0.5,0.5) (0,0.8): left edge on the image border
    assert out.getpixel((0, 150)) == (250, 10, 10)

def test_region_edit_lasso_self_intersecting_does_not_crash(tmp_path):
    # bow-tie points; assert composite returns a PNG of the source size,
    # both lobes and the crossing changed, the side gaps unchanged

def test_region_edit_lasso_feather_stays_inside_outline(tmp_path):
    # Decoded pixels, solid source vs solid generated crop:
    # - 1 px outside each polygon edge == source (a pentagon, and a thin 16 px-wide bar)
    # - deep inside the pentagon == generated
    # - centre line of the 16 px bar == generated (the inward feather does not wash it out)
    # - a shape on the image border: the border pixel inside the shape == generated

def test_region_edit_lasso_border_vertex_does_not_move_sloping_edges(tmp_path):
    # 160x200 source, box = whole image, triangle [(0,100),(100,50),(100,150)] in pixels
    # (only the first vertex is on the border), feather 4:
    # - (10, 90) and other pixels just outside both sloping edges == source exactly
    # - (80, 100) well inside == generated exactly
    # A second shape with a whole edge on the border, [(0,40),(60,40),(60,160),(0,160)]:
    # - every x = 0 pixel for y in 50..150 == generated (no fade along the border segment)

def test_save_outputs_area_edit_returns_source_dimensions(tmp_path):
    # ComfyUI writer: rect and lasso plans on a 64x48 source; saved file is 64x48
```

- [ ] **Step 3:** Run `.venv/bin/pytest -q tests/test_studio.py -k region_edit`. Expected: the lasso tests FAIL (the rectangle is filled), and the bytes test PASSES.

- [ ] **Step 4: Implement `_polygon_mask`.**
  - Convert fraction points to box-local pixels: `px = x * source_w - left`, `py = y * source_h - top`.
  - Draw the hard mask from the **unmodified** points: `ImageDraw.Draw(hard).polygon(pts, fill=255)`.
  - Draw a second mask `ext` for the blur input only, from a copy of the points with those on the image border pushed outward by `reach` (x ≤ 0.001 → `-reach`, x ≥ 0.999 → `box_w + reach`, the same for y). This keeps the blur from fading along a selected border segment.
  - Feather inward only and clip to the original outline: `mask = ImageChops.darker(ext.filter(ImageFilter.GaussianBlur(lasso_feather)), hard)`. Moving a border vertex changes the sloping edges next to it, so the extended shape never decides the final clip. Everything outside the original outline stays 0, so those pixels are the source's.
  - `lasso_feather = min(feather, LASSO_FEATHER_MAX)` with `LASSO_FEATHER_MAX = 4`, so a 16 px-wide shape is still fully replaced along its centre line.
  - In `composite`, compute `feather` and `reach` exactly as today. Choose the polygon or the rectangle mask based on `points`.
  - Fill rule: on Pillow 13 a self-intersecting bow-tie fills both lobes and the crossing, and leaves the side gaps empty. Document that in `docs/guides/studio.md`.

> ⚠️ RECHECK: `LASSO_FEATHER_MAX = 4` against a visible seam on a real edit. With the feather inside the outline, a hard edge can show where the model shifted colour. If a manual run shows a seam, raise the cap and widen the thin-shape fixture to match, never feather outward.

- [ ] **Step 5:** Run the Step 3 command. Expected: all PASS.

- [ ] **Step 6: Commit** `feat(studio): paste area edits back through the drawn outline`.

---

### Task 3: Carry lasso points into the job plan

**Files:**
- Modify: `app/main.py` (`_studio_region_inputs`, ~line 7056; the `plan["region"]` dict ~line 7108)
- Test: `tests/test_studio.py`

**Interfaces:**
- Consumes: the Task 1 region and the Task 2 `plan["region"]["points"]`.
- Produces: `plan["region"] = {x, y, w, h}` for a rectangle (unchanged), or `{x, y, w, h, "points": [...]}` for a lasso.

- [ ] **Step 1: Write the failing tests.**
  - `test_studio_job_with_lasso_area_keeps_points_in_plan` is modelled on `test_studio_job_with_area_sends_crop_and_full_image_and_needs_an_edit_profile`. Save a lasso region with `source: "upload:area-src"`, generate with `flux3_edit`, then assert:
    - `job["params"]["region_edit"]["region"]["points"]` equals the saved points;
    - `job["params"]["region_edit"]["inner"]` matches the bbox in pixels;
    - `"region" not in job["params"]`.
  - `test_studio_job_with_stale_lasso_source_is_rejected` saves a lasso with `source: "upload:missing"`, generates, and asserts status 400 with "select it again" in the body.

- [ ] **Step 2:** Run `.venv/bin/pytest -q tests/test_studio.py -k lasso`. Expected: the points assertion FAILS (KeyError).

- [ ] **Step 3: Implement.** Build `plan["region"]` from `x/y/w/h`, and add `"points"` when `region.get("shape") == "lasso"`. Leave the prompt hint unchanged.

> ⚠️ RECHECK: the edit model sees only the bbox crop and full-image context, never the outline. If a manual run shows it editing the wrong object, append one sentence to the hint for lasso regions only, for example "Change only the subject the prompt names." Verify with a manual flux3_edit run ("remove the tree in the background") on a scene where the bbox holds two objects.

- [ ] **Step 4:** Run the Step 2 command, then `.venv/bin/pytest -q tests/test_studio.py`. Expected: PASS.

- [ ] **Step 5: Commit** `feat(studio): send free-drawn outlines with area edits`.

---

### Task 4: Paste area edits back on stable-diffusion.cpp

`_write_sdcpp_outputs` (`app/jobs.py` ~2349) writes decoded files as-is and never runs `region_edit.composite`. Only the ComfyUI writer `_save_outputs` (~3219) does. `flux3_edit` and `sdxl_edit` both ship a `stable_diffusion_cpp.json` sidecar, so an area edit (rectangle today, lasso after Task 2) rendered on stable-diffusion.cpp saves the bare crop instead of the full image. Both writers must share one paste-back step so rectangle and lasso behave the same on either engine.

**Files:**
- Modify: `app/jobs.py`: extract the region-edit block from `_save_outputs` into a shared method and call it from both writers.
- Test: `tests/test_sdcpp_engine.py` (model on `test_sdcpp_job_lifecycle_uses_native_adapter_and_saves_media`, ~line 577), `tests/test_studio.py` or the existing ComfyUI region-edit test for the regression guard.

**Interfaces:**
- Consumes: `region_edit.composite(source_path, plan, generated) -> bytes` (Task 2, signature unchanged).
- Produces: `JobManager._composite_region_edit(self, job: dict[str, Any], filename: str, payload: bytes) -> tuple[str, bytes]`. It returns `(filename, payload)` unchanged when `job["params"].get("region_edit")` is absent. Otherwise it returns `(f"{stem}.png", composited_bytes)`. A missing source upload raises `ComfyError("Area edit source upload disappeared during execution")`, and a `RegionEditError` raises `ComfyError(f"Area edit could not be composited: {exc}")`. Both are the current messages. Cancellation checks stay in each caller. Later PRs that add per-output steps to both writers (palette grade, extract cut-out) follow this same shared-method pattern.

- [ ] **Step 1: Write the failing tests.**
  - `test_sdcpp_writer_composites_area_edit`: a job whose `params.region_edit` is the plan from `region_edit.prepare()` on a 64×48 source upload, with `decode_media_result` monkeypatched to return one crop-sized PNG. Assert the saved file has the source's full size (64×48), and that decoded pixels outside the feathered rectangle equal the source (same comparison as the Task 2 baseline).
  - `test_sdcpp_writer_composites_lasso_area_edit`: same, with `plan["region"]["points"]` set to a triangle. Assert a pixel inside the bbox but outside the triangle equals the source.
  - `test_sdcpp_writer_area_edit_missing_source_fails_job`: delete the source upload before writing. Assert the job fails with "Area edit source upload disappeared".
- [ ] **Step 2:** Run `.venv/bin/pytest -q tests/test_sdcpp_engine.py -k area_edit`. Expected: FAIL (the saved file is crop-sized).
- [ ] **Step 3: Implement `_composite_region_edit`.** Move the block from `_save_outputs` into it unchanged. In `_save_outputs`, call it, then keep the existing cancellation check. In `_write_sdcpp_outputs`, call it on each `payload` before `_write_owned_file_async`, rebuild `destination` from the returned filename, and add the same cancellation check (clean up `created`, return `[]`).
- [ ] **Step 4:** Run `.venv/bin/pytest -q tests/test_sdcpp_engine.py tests/test_studio.py`. Expected: PASS, with the existing ComfyUI area-edit tests unchanged.
- [ ] **Step 5:** State the fix in the PR description: "Area edits rendered by stable-diffusion.cpp now paste back into the full image, as on ComfyUI."
- [ ] **Step 6: Commit** `fix(jobs): paste area edits back on stable-diffusion.cpp outputs`.

> ⚠️ RECHECK: confirm with one manual area edit on `flux3_edit` via stable-diffusion.cpp that the bare-crop behaviour reproduces before the fix and is gone after. The tests prove the writer path; the manual run proves real engine output dimensions match the plan's `box`.

---

### Task 5: Area modal free-draw mode

**Files:**
- Modify: `static/studio-region.js`, `templates/index.html` (`#studio-region-modal`), `static/app.css` (area selection block, ~line 3419)
- Create: `tests/studio-region-lasso-fixture.js`
- Test: `tests/test_t006_studio_frontend.py`

**Interfaces:**
- Produces, as pure top-level functions inside the IIFE that the fixture slices out by name:
  - `thinLassoPoints(points: {x,y}[], minGap = 0.005, cap = 200) -> {x,y}[]`. Keeps the first point, drops points closer than `minGap` to the last kept point, then evenly subsamples down to `cap`.
  - `lassoBounds(points: {x,y}[]) -> {x, y, w, h}`.
  - `lassoResult(points: {x,y}[], source: string) -> object | null`. Returns `null` when there are fewer than 3 points or either bbox side is under `MIN`. Otherwise returns `{shape: "lasso", points: [[x, y], ...] rounded, x, y, w, h, source}`.
  - `describe(region, natural)` also handles lasso: prefixes `"Free-drawn · "` before the existing size text.
- New DOM: a `.seg` toggle with `#btn-region-mode-rect` and `#btn-region-mode-lasso` (`aria-pressed`), and an `<svg id="region-lasso" class="region-lasso hidden" viewBox="0 0 1 1" preserveAspectRatio="none">` inside `#region-frame` holding a dim path (even-odd: full frame minus polygon) and an outline polygon.
- `window.StudioRegion` adds `mark(region, stale) -> HTMLElement`. It returns the existing `.region-mark` span for a rectangle, or an SVG outline for a lasso.

- [ ] **Step 1: Write the failing fixture** `tests/studio-region-lasso-fixture.js`. Use the same slice-and-`new Function` approach as `tests/studio-recipes-profile-fixture.js`. Assert:
  - points 0.001 apart thin to one point per 0.005;
  - 1,000 spread points cap to exactly 200 and keep the first;
  - `lassoResult` of 1 or 2 points is `null`, and of a 0.01-wide scribble is `null`;
  - `lassoResult` of a triangle returns the bbox and `shape: "lasso"`;
  - `describe` of a lasso starts with `"Free-drawn · "`.

  Print `Studio area lasso fixture: PASS`.

- [ ] **Step 2: Add the Python wrappers** in `tests/test_t006_studio_frontend.py`:
  - `test_studio_region_lasso_fixture` runs `node` and asserts the PASS line, mirroring `test_studio_recipe_params_and_profile_choice_fixture`.
  - `test_studio_region_modal_has_mode_toggle` asserts that `btn-region-mode-rect`, `btn-region-mode-lasso` and `id="region-lasso"` are in `templates/index.html`.

- [ ] **Step 3:** Run `.venv/bin/pytest -q tests/test_t006_studio_frontend.py -k region`. Expected: FAIL.

- [ ] **Step 4: Implement.**
  - Add state `mode` (`"rect"` | `"lasso"`) and `lasso` (array of `{x,y}` or `null`).
  - `open()` sets `mode = region?.shape === "lasso" ? "lasso" : "rect"` and loads the points.
  - In lasso mode, `onDown` starts a new point list, `onMove` appends `point(event)` and repaints the SVG, and `onUp` calls `thinLassoPoints` then `lassoResult`, storing `null` for a stray click.
  - Switching mode clears both shapes.
  - Arrow keys act only in rectangle mode.
  - The apply button returns `lassoResult(...)` in lasso mode, otherwise today's rectangle object.
  - Labels: apply reads "Use this area" when a shape exists.
  - Help copy: "Drag a box, or switch to Free draw and trace around the part this prompt should change. Arrow keys move and resize the box. The whole image still goes along as context."
  - CSS: `.region-lasso { position:absolute; inset:0; width:100%; height:100%; pointer-events:none; }`. The dim path fill is `rgba(5, 8, 12, 0.58)` with even-odd fill. The outline stroke is `var(--signal)` with `vector-effect: non-scaling-stroke` at 2px.

> ⚠️ RECHECK: the thinning threshold (0.005) and touch input on phones. `touch-action: none` is already on `.region-frame`, but a fast finger drag may produce sparse points, and a palm may fire `pointercancel`. Verify on a phone-width browser with touch emulation and on one real touch device. Treat `pointercancel` mid-lasso as a stray click (`null`).

- [ ] **Step 5:** Run the Step 3 command. Expected: PASS.

- [ ] **Step 6: Commit** `feat(studio): add free-draw mode to area selection`.

---

### Task 6: Inspector preview, docs

**Files:**
- Modify: `static/studio.js` (`renderStudioRegion`, ~line 1733), `docs/guides/studio.md` (Area selection), `docs/assistant-map.md` (the `studio-region.js` row, line 57)
- Test: `tests/test_t006_studio_frontend.py`

**Interfaces:**
- Consumes: `StudioRegion.mark(region, stale)` and `StudioRegion.describe(region)` from Task 5.

- [ ] **Step 1: Write the failing test.** `test_studio_region_preview_uses_shared_mark` asserts that `static/studio.js` contains `StudioRegion.mark(region, stale)` and no longer contains `mark.className = "region-mark"`.
- [ ] **Step 2:** Run `.venv/bin/pytest -q tests/test_t006_studio_frontend.py -k preview`. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - Replace the inline `region-mark` span with `preview.appendChild(StudioRegion.mark(region, stale))`.
  - Note copy: "Only the marked shape changes."
  - Update the docs:
    - Area selection in `docs/guides/studio.md` gains the `lasso` shape, the bbox derivation, the polygon mask and the Task 2 fill-rule outcome.
    - The assistant-map row reads "Studio area selector, rectangle or free-drawn (`#studio-region-modal`)".
- [ ] **Step 4:** Run `.venv/bin/ruff check .`, then `.venv/bin/pytest -q -n auto -m critical`, then `.venv/bin/pytest -q -n auto tests/test_studio.py tests/test_t006_studio_frontend.py`. Expected: all PASS. Report the outputs as run; never report an unrun check.
- [ ] **Step 5: Manual check.** `kiyora start`, open a Batch Edit project, draw a lasso around one object, and generate with Flux 3 (Ref) and "remove the tree in the background". Confirm that pixels outside the outline are unchanged and the seam is not visible. Record this and the Task 2–4 RECHECK results in the PR description.
- [ ] **Step 6: Commit** `feat(studio): show free-drawn areas in the inspector`.

---

### Task 7: Kira sees the area and gives drawing steps

Kira can't draw, so drawing stays with the user. Kira needs to know whether the selected scene has an area, and to give short steps when it doesn't.

`slim_project` (`app/agent_tools.py` ~127) does not expose item params, so Kira and MCP tools never receive lasso points. No trimming is needed there. Task 1's 256-point cap already bounds `params.region` passed through `kiyora_studio_generate_item(params=…)`.

**Files:**
- Modify: `app/main.py` (`_studio_ui_snapshot` ~3690, the `selected_item` block)
- Modify: `.opencode/agents/kira-guide.md` (the **Studio** bullet under "What you know about the UI", ~line 262)
- Modify: `docs/guides/kira.md` (the `studio` block description, ~line 145)
- Test: `tests/test_studio.py` (next to `test_studio_ui_snapshot_describes_the_open_project`, ~line 1663)

**Interfaces:**
- Consumes: the Task 1 region (`shape`, `w`, `h`, `source`).
- Produces: `snapshot["selected_item"]["area"]` is `{"shape": "rect" | "lasso", "w": float, "h": float, "stale": bool}` when the item has `params.region`, or `None` when it doesn't. Points are never included.

- [ ] **Step 1: Write the failing tests.**
  - `test_studio_ui_snapshot_reports_selected_area_without_points`: a selected item with a lasso region. Assert `area == {"shape": "lasso", "w": …, "h": …, "stale": False}` and that `"points"` appears nowhere in `json.dumps(snapshot)`.
  - `test_studio_ui_snapshot_area_is_none_without_region`: assert `selected_item["area"] is None`.
  - `test_studio_ui_snapshot_flags_stale_area`: the region's `source` names an upload that is no longer the item's source. Assert `stale is True`.
- [ ] **Step 2:** Run `.venv/bin/pytest -q tests/test_studio.py -k ui_snapshot`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** Add `area` in `_studio_ui_snapshot`. Compute `stale` by comparing `region["source"]` with the item's current source, using the same resolution the generate path uses for its "select it again" 400.
- [ ] **Step 4: Kira guidance.** Append one line to the **Studio** bullet in `kira-guide.md`: "Area: you can't draw. Tell the user: open **Area** → **Free draw** → trace the target → **Use this area**. `studio.selected_item.area` shows whether one is set." Add the `area` field to the `studio` block description in `docs/guides/kira.md`.
- [ ] **Step 5:** Run `.venv/bin/pytest -q tests/test_studio.py -k ui_snapshot tests/test_chat_phase1.py`. Expected: PASS.
- [ ] **Step 6: Commit** `feat(studio): show the selected area to the assistant`.

> ⚠️ RECHECK: the item-source resolution used for `stale`. Find the helper behind the "select it again" check in `_studio_region_inputs` (`app/main.py` ~7056) and reuse it. If it needs a profile or does I/O, report `stale` only when `region["source"]` names an upload that no longer exists.
>
> ⚠️ RECHECK: this guidance line lives in `kira-guide.md` because PR 3 may merge before the PR that adds `.opencode/skills/style-and-palette/SKILL.md`. Move it into that skill if it has merged by then. Check `tests/test_chat_phase1.py` (~566, ~614) for guide-text assertions before editing.

---

### Task 8: Remove planning assets — run only after review passes, immediately before merge

- [ ] **Step 1:** Confirm review has passed and CI is green on the current head.
- [ ] **Step 2:** Remove the assets:

```bash
git rm docs/superpowers/specs/2026-12-31-studio-freedraw-area-design.md \
       docs/superpowers/plans/2026-12-31-studio-freedraw-area.md \
       docs/superpowers/mocks/2026-12-31-studio-freedraw-area.html
git commit -m "chore(studio): remove free-draw area planning notes" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

- [ ] **Step 3:** `git ls-files docs/superpowers | grep freedraw-area`. Expected: no output.
- [ ] **Step 4:** Grep the diff against `develop` (`git diff develop...HEAD`) and the PR text for planning names (`superpowers`, `RECHECK`, "plan", task numbers). Expected: none in code, comments or the PR title and description. The squash merge uses the PR title, so earlier commit messages do not reach `develop`.
- [ ] **Step 5:** Push and let CI rerun on the new head before merge.
