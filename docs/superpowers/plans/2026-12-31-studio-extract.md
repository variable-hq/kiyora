# Studio Extract to Cast Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> Planning asset. Removed by the final task, right before merge.

**Goal:** Extract a prompted object from a marked area of a Studio image item as a transparent PNG, saved as a Cast member.

**Architecture:**
- A new Studio route builds an extraction job through the existing `_studio_job` helper, with no `item_id`.
- Both output writers turn the edited crop into a trimmed RGBA cut-out (rembg plus an alpha gate).
- The existing assets route files the finished job as a `prop` Cast member. The UI triggers filing on success, and project detail lists unfiled extractions.

**Tech Stack:** Python 3.12, FastAPI, Pillow, optional `rembg` (`postprocess` extra), vanilla JS/CSS.

**Spec:** `docs/superpowers/specs/2026-12-31-studio-extract-design.md`. Mock: `docs/superpowers/mocks/2026-12-31-studio-extract.html`.

## Global Constraints

- Branch `feat/studio-extract` off `develop`. If PR 3 (`feat/studio-freedraw-area`) has merged, branch from the updated `develop`. PR targets `develop` (`gh pr create --base develop`).
- No new dependencies. `rembg` stays optional. Check `importlib.util.find_spec("rembg")` before queueing.
- Every Studio job goes through `_studio_job` → `_make_runtime_job`. No second job builder.
- An extraction job has `project_id` set, `item_id = None`, `source = "studio-extract"`, `params.extract = {"target", "name", "item_id"}`, LoRAs `[]`, `lora_mode = "off"`.
- Constants in `app/studio_extract.py`:
  - `TARGET_MAX = 200`
  - `NAME_MAX = 60`
  - `MIN_COVERAGE = 0.005`
  - `ALPHA_FLOOR = 8`
  - `TRIM_MARGIN = 4`
  - `MATTE = (128, 128, 128)`
- Cast role for extractions: `"prop"` (already in `studio.ASSET_ROLES`).
- Copy (exact):
  - target missing: `Name what to extract, for example "the red chair".`
  - no area: `Mark an area around what to extract first.`
  - rembg missing: `Extract needs background removal. Install the optional postprocess extra (rembg), then restart Kiyora.`
  - nothing isolated: `Nothing was isolated. Draw a tighter area or name the target more precisely.`
- `from __future__ import annotations`, type hints, `event()` logging for new actions (`studio_extract_queued`, `studio_extract_filed`).
- Code comments describe current behaviour only. No internal process names in code or PR text (AGENTS.md).
- Commits: impersonal imperative, `feat(studio): …`, ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Checks: `.venv/bin/ruff check .`, nearest tests, then `.venv/bin/pytest -q -n auto -m critical`.

## Review Focus

1. **rembg not installed.** The route returns 400 with the exact copy, and no job is queued (Task 4 test `test_extract_refuses_without_background_removal`).
2. **Model returns the whole crop or nothing.** A near-empty alpha fails the job with the "Nothing was isolated" copy. It does not produce a blank Cast member (Task 2 `test_cut_out_rejects_near_empty_alpha`, Task 3 failure-path test).
3. **Source item stays untouched.** After extracting, the item's takes, `status`, `chosen_job_id` and `params.region` are unchanged (Task 4 `test_extract_job_leaves_the_item_untouched`).
4. **Filing twice / duplicate names.** A second `POST …/assets {job_id}` for the same extraction creates nothing. A second extraction of "the red chair" files as `Red chair 2` (Task 5 tests).
5. **Project deleted while extracting.** Filing a finished extraction whose project is gone returns 404, and the job record is intact (Task 5 `test_filing_extraction_of_deleted_project_is_404`).
6. **Kira or MCP caller without Studio open.** A finished extraction is still filed into Cast by the tool itself (Task 7 `test_studio_extract_tool_files_finished_extraction`).

---

### Task 0: Branch and planning assets

- [ ] **Step 1:** `git switch develop && git pull --ff-only upstream develop && git switch -c feat/studio-extract`
- [ ] **Step 2:** Commit only this PR's planning assets:

```bash
git add -- docs/superpowers/specs/2026-12-31-studio-extract-design.md docs/superpowers/plans/2026-12-31-studio-extract.md docs/superpowers/mocks/2026-12-31-studio-extract.html
git commit -m "docs(studio): add extract planning notes" -- docs/superpowers/specs/2026-12-31-studio-extract-design.md docs/superpowers/plans/2026-12-31-studio-extract.md docs/superpowers/mocks/2026-12-31-studio-extract.html
```

---

### Task 1: In-memory background removal and availability check

**Files:**
- Modify: `app/postprocess.py`
- Test: `tests/test_postprocess.py`

**Interfaces:**
- Produces: `postprocess.cut_out_image(image: Image.Image) -> Image.Image` (RGBA), `postprocess.background_removal_available() -> bool`
- `remove_background(src, dst)` keeps its signature and return value and delegates to `cut_out_image`.

- [ ] **Step 1: Write failing tests**

```python
def test_cut_out_image_returns_rgba_from_rembg(monkeypatch):
    fake = types.SimpleNamespace(remove=lambda image, session=None: image.convert("RGBA"))
    monkeypatch.setitem(sys.modules, "rembg", fake)
    monkeypatch.setattr(postprocess, "_session", lambda: "offline")
    out = postprocess.cut_out_image(Image.new("RGB", (8, 6), (1, 2, 3)))
    assert out.mode == "RGBA" and out.size == (8, 6)

def test_background_removal_available_follows_rembg_presence(monkeypatch):
    monkeypatch.setattr(postprocess.importlib.util, "find_spec", lambda name: None)
    assert postprocess.background_removal_available() is False
    monkeypatch.setattr(postprocess.importlib.util, "find_spec", lambda name: object())
    assert postprocess.background_removal_available() is True
```

- [ ] **Step 2:** `.venv/bin/pytest -q tests/test_postprocess.py`. Expected: FAIL (`cut_out_image` not defined).
- [ ] **Step 3:** Implement both functions in `app/postprocess.py` (`import importlib.util`). Make `remove_background` call `cut_out_image`.

> ⚠️ RECHECK: `find_spec("rembg")` does not prove `onnxruntime` or the U2Net weights are usable. The first real run may download the model (`U2NET_HOME` under `data/models/u2net`). Verify on a clean venv with the extra installed, and time the first and second runs on CPU (the docs claim ~1–5 s, `docs/guides/generation.md:160`).

- [ ] **Step 4:** Rerun Task 1 tests plus `tests/test_output_capabilities.py tests/test_utility_profiles.py`. Expected: PASS (`remove_background` behaviour unchanged).
- [ ] **Step 5:** Commit `feat(studio): add in-memory background removal helper`.

---

### Task 2: Extraction module

**Files:**
- Create: `app/studio_extract.py`
- Create: `tests/test_studio_extract.py`
- Modify: `tests/critical_modules.py` (add `"test_studio_extract"`)

**Interfaces:**
- Produces:
  - `class ExtractError(ValueError)`
  - `clean_target(raw: object) -> str`: strips and collapses whitespace. Raises `ExtractError` with the target-missing copy when empty, or `"Keep the target under 200 characters."` when longer than `TARGET_MAX`.
  - `instruction(target: str) -> str`
  - `cast_name(target: str, existing: Iterable[str]) -> str`: drops a leading `the/a/an`, capitalises the first letter, truncates to `NAME_MAX`, and appends ` 2`, ` 3`… while the name collides case-insensitively with `existing`.
  - `cut_out(generated: bytes, plan: dict[str, Any], *, remove: Callable[[Image.Image], Image.Image] = postprocess.cut_out_image) -> bytes`

- [ ] **Step 1: Write failing tests**

```python
def test_clean_target_trims_and_rejects_empty():
    assert studio_extract.clean_target("  the   red chair ") == "the red chair"
    with pytest.raises(studio_extract.ExtractError):
        studio_extract.clean_target("   ")

def test_cast_name_drops_article_and_dedupes():
    assert studio_extract.cast_name("the red chair", []) == "Red chair"
    assert studio_extract.cast_name("the red chair", ["red chair"]) == "Red chair 2"
    assert studio_extract.cast_name("a lamp", ["Lamp", "Lamp 2"]) == "Lamp 3"

def test_instruction_names_the_target_and_plain_background():
    text = studio_extract.instruction("the red chair")
    assert "the red chair" in text and "plain" in text and "background" in text

def test_cut_out_trims_to_visible_pixels_and_mattes_transparency():
    plan = {"box": [0, 0, 100, 80], "inner": [10, 10, 90, 70], "crop_size": [200, 160], "source_size": [100, 80]}
    def remove(image):  # opaque 20x20 square at (40,30) in box coordinates
        out = Image.new("RGBA", image.size, (0, 0, 0, 0))
        out.paste((200, 0, 0, 255), (40, 30, 60, 50))
        return out
    png = studio_extract.cut_out(_png((200, 160)), plan, remove=remove)
    out = Image.open(io.BytesIO(png))
    assert out.mode == "RGBA" and out.size == (28, 28)          # 20 + 2*TRIM_MARGIN
    assert out.getpixel((0, 0)) == (128, 128, 128, 0)            # matte in transparent area
    assert out.getpixel((14, 14)) == (200, 0, 0, 255)

def test_cut_out_rejects_near_empty_alpha():
    plan = {"box": [0, 0, 100, 80], "inner": [10, 10, 90, 70], "crop_size": [100, 80], "source_size": [100, 80]}
    with pytest.raises(studio_extract.ExtractError, match="Nothing was isolated"):
        studio_extract.cut_out(_png((100, 80)), plan, remove=lambda im: Image.new("RGBA", im.size, (0, 0, 0, 0)))
```

(`_png(size)` is a local helper writing an RGB PNG to bytes.)

- [ ] **Step 2:** `.venv/bin/pytest -q tests/test_studio_extract.py`. Expected: FAIL (module missing).
- [ ] **Step 3:** Implement `app/studio_extract.py`. Steps for `cut_out`:
  1. Open the bytes (`ExtractError` on a decode failure).
  2. Resize to the box size `(box[2]-box[0], box[3]-box[1])`.
  3. Apply `remove`.
  4. If `plan["region"].get("points")` is present (PR 3's lasso key), build the shape mask with PR 3's `region_edit._polygon_mask(plan, box_size, feather, reach)`. Dilate it with `ImageFilter.MaxFilter` to the padding width and multiply alpha by it. Otherwise skip the gate.
  5. Coverage is the count of alpha > `ALPHA_FLOOR` divided by the pixel count. If it's below `MIN_COVERAGE`, raise.
  6. Set RGB to `MATTE` where alpha is 0.
  7. Crop to the alpha bounding box (threshold `ALPHA_FLOOR`) expanded by `TRIM_MARGIN`, clamped to the image.
  8. Save as PNG.

  Instruction text:

```python
INSTRUCTION = (
    "Isolate {target} from the first image. Show only {target}, unchanged in shape, "
    "colour, texture, size and position, on a plain flat light grey background. "
    "Remove everything else."
)
```

> ⚠️ RECHECK: instruction wording and isolation quality on flux3_edit are unproven. Run a manual trial on 5 or more varied images (solid object, person with hair, glass, object touching another, small object) and adjust the wording before review. Record results in the PR description.
>
> ⚠️ RECHECK: the names in step 4 follow PR 3's plan (`_polygon_mask`, `region["points"]`). Confirm them against PR 3 as merged, because a private helper may change during review. If PR 3 is not merged, ship without the gate and note it in the PR.
>
> ⚠️ RECHECK: thresholds (`MIN_COVERAGE` 0.5 %, `ALPHA_FLOOR` 8) are estimates. Tune them from the manual trial.

- [ ] **Step 4:** Rerun Task 2 tests. Expected: PASS.
- [ ] **Step 5:** Commit `feat(studio): add extraction cut-out module`.

---

### Task 3: Cut-out in both output writers

**Files:**
- Modify: `app/jobs.py` (`_save_outputs` ~3219, `_write_sdcpp_outputs` ~2349, new method)
- Test: `tests/test_studio.py`

**Interfaces:**
- Consumes: `studio_extract.cut_out` (Task 2)
- Produces: `JobManager._extract_output(self, job: dict, payload: bytes) -> bytes`. It runs `cut_out` in `asyncio.to_thread` with `job["params"]["region_edit"]`. If the plan is missing it raises `ExtractError("Extraction lost its area plan")`. `ExtractError` propagates, so the job fails with that message.

- [ ] **Step 1: Write failing tests**, modelled on `test_save_outputs_pastes_area_edit_back_into_the_source`:
  - `test_save_outputs_writes_extraction_cut_out`: a job with `params = {"region_edit": plan, "extract": {"target": "x", "name": "X", "item_id": "i"}}`. Monkeypatch `postprocess.cut_out_image` to return an opaque square. Assert the output ends with `.png`, has mode `RGBA`, and its size is smaller than `plan["source_size"]` (not pasted back).
  - `test_save_outputs_fails_extraction_when_nothing_isolated`: `cut_out_image` returns fully transparent. Assert `pytest.raises(studio_extract.ExtractError)` and that no file remains in the job output dir.
  - `test_sdcpp_writer_applies_extraction_cut_out`: monkeypatch `jobs.decode_media_result` to return one PNG path. Assert the saved file is RGBA.

> PR 3 fixes the missing stable-diffusion.cpp paste-back by adding `JobManager._composite_region_edit(job, filename, payload) -> tuple[str, bytes]`, called from both writers. Apply the cut-out right after that call in each writer, so an extraction over an area is cut from the pasted-back result on both engines. For the sd.cpp writer test, follow `test_sdcpp_job_lifecycle_uses_native_adapter_and_saves_media` in `tests/test_sdcpp_engine.py` (~line 577).
>
> ⚠️ RECHECK: confirm the helper's final name and signature against PR 3 as merged.

- [ ] **Step 2:** `.venv/bin/pytest -q tests/test_studio.py -k "extraction"`. Expected: FAIL.
- [ ] **Step 3:**
  - In `_save_outputs`, branch before the area paste-back: if `params.get("extract")`, set `payload = await self._extract_output(job, payload)` and `filename = f"{Path(filename).stem}.png"`, then skip `region_edit.composite`. Otherwise keep the current paste-back.
  - In `_write_sdcpp_outputs`, apply `_extract_output` to each payload when `params.extract` is set, and force the `.png` suffix.
  - Keep the existing cancel checks after the transform.
- [ ] **Step 4:** Rerun Task 3 tests plus `-k "area or region"`. Expected: PASS (the area paste-back is unchanged).
- [ ] **Step 5:** Commit `feat(studio): write extraction cut-outs from both engines`.

---

### Task 4: Extract route and job building

**Files:**
- Modify: `app/main.py` (`_studio_job` ~7126, `_studio_region_inputs` ~7056, `_studio_detail` ~6959, new route next to `/generate` ~7904)
- Modify: `app/db.py` (new query)
- Test: `tests/test_studio.py`

**Interfaces:**
- Produces:
  - `db.project_jobs_by_source(project_id: str, source: str, limit: int = 20) -> list[dict]`, newest first.
  - `_studio_job(project, item, payload, *, produce: bool, extract: dict | None = None) -> dict`
  - `_studio_region_inputs(profile, region, prompt, refs, *, extract: bool = False)`. When `extract` is true, the hint reads: `"The first image is a crop of the whole picture shown in the second image. Work only from the first image."` (single-image variant: `"This image is a crop of a larger picture."`).
  - Route `POST /api/studio/projects/{project_id}/items/{item_id}/extract`, body `{target, name?, profile?}`, returns the job dict.
  - `_studio_detail(...)["extractions"]`: a list of `{job_id, item_id, target, name, status, error, output_url, asset_id}`.
- With `extract` set, `_studio_job` must:
  - use `prompt = studio_extract.instruction(target)` and ignore `revision`;
  - return 400 with the "no area" copy if `region` is missing;
  - set `params["extract"] = {"target", "name", "item_id": item["id"]}`;
  - pass `loras=[]`, `lora_mode="off"`, `item_id=None`, `source="studio-extract"`;
  - skip `db.update_project_item(item["id"], status="queued")`.
- The route:
  1. Runs `_require_studio_project` and `_studio_require_item`.
  2. Runs `studio_extract.clean_target`; an `ExtractError` becomes a 400.
  3. Checks `postprocess.background_removal_available()`; if false, returns 400 with the exact copy.
  4. Sets `name = studio_extract.cast_name(payload.get("name") or target, [a["name"] for a in db.list_project_assets(project_id)])`.
  5. Runs `async with _agent_admission(): await _studio_job(project, item, {"profile": payload.get("profile")}, produce=True, extract={...})`.
  6. Emits `event("studio_extract_queued", ...)`.

- [ ] **Step 1: Write failing API tests** (reuse the setup of `test_area_generate…` near `tests/test_studio.py:2480`: `edit` template, `batch-edit` item on `flux3_edit`, region on `upload:area-src`, and monkeypatch `postprocess.background_removal_available` to return `True`):
  - `test_extract_queues_project_job_with_extract_params`: status 200. The job has `source == "studio-extract"`, `item_id is None`, `project_id` set, `params["extract"]["name"] == "Red chair"`, `params["region_edit"]` present, `loras == []`, `"Isolate the red chair" in job["prompt"]`, and the item prompt text is absent.
  - `test_extract_job_leaves_the_item_untouched`: the item's `status`, `chosen_job_id` and `params.region` are equal before and after, and `db.jobs_for_item(item_id)` is empty.
  - `test_extract_refuses_without_background_removal`: with the check returning `False`, status is 400, the detail matches the rembg copy, and the job count is unchanged.
  - `test_extract_needs_target_area_and_edit_profile`: a blank target returns 400 (target copy). No region returns 400 (area copy). `profile="sdxl_fast"` returns 400.
  - `test_project_detail_lists_extractions`: after queueing, `GET` detail has `extractions[0]` with `status == "queued"`, `target`, `name`, `item_id`, and `asset_id is None`.

> ⚠️ RECHECK: the spend rules when a Paid edit profile is picked. `_studio_job` resolves the backend and `_make_runtime_job` applies spend and the agent scope, but the Paid confirmation prompt is client-side (`static/studio.js` ~1653 labels Paid generate). Verify the Extract button goes through the same confirmation path as Studio Generate, and that the reservation is released if the job fails in the cut-out step (`paid.settle` runs before the post-success code). Test by hand against a Paid backend stub or by reading `paid.reserve/settle`.
>
> ⚠️ RECHECK: project-level jobs with `item_id = None`. Grep for consumers that assume Studio jobs have an item: `count_active_project_jobs`, the batch pause hold (`cancel_queued_project_jobs`), History grouping, Kira's Studio snapshot (`_studio_ui_snapshot`). Confirm a paused batch holding an extraction is acceptable, or exclude `source = "studio-extract"` from the hold.

- [ ] **Step 2:** `.venv/bin/pytest -q tests/test_studio.py -k extract`. Expected: FAIL.
- [ ] **Step 3:** Implement `db.project_jobs_by_source`, the `_studio_job` and `_studio_region_inputs` changes, the route and the `extractions` field. `asset_id` comes from the first project asset with `source_job_id == job_id`. `output_url` is built like the other job snapshots (`_job_snapshot`).
- [ ] **Step 4:** Rerun the `-k extract` tests and the full `tests/test_studio.py`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(studio): queue extraction jobs from an item's area`.

---

### Task 5: File extractions as Cast members

**Files:**
- Modify: `app/main.py` (`studio_create_asset` ~8048)
- Test: `tests/test_studio.py`

**Interfaces:**
- Consumes: `params.extract` (Task 4), `studio_extract.cast_name` (Task 2)
- Behaviour, when `job_id` refers to a job whose `params.extract` is set:
  - `name` is optional and defaults to `params.extract.name`, re-run through `cast_name` against current names.
  - `role` defaults to `"prop"`. `prompt` defaults to `params.extract.target`.
  - If an asset with `source_job_id == job_id` already exists, return `_studio_detail(project_id)` without creating a row.
  - Emit `event("studio_extract_filed", ...)`.
  - All other `job_id` and `upload_id` paths are unchanged.

- [ ] **Step 1: Write failing tests**
  - `test_filing_extraction_creates_prop_cast_member`: make an extraction job with `status = "succeeded"` and an RGBA output file under `config.OUTPUT_DIR`, then `POST …/assets {"job_id": id}`. Assert one asset with `role == "prop"`, `name == "Red chair"`, `prompt == "the red chair"`, `upload_id` set, and the upload file opens as `RGBA`.
  - `test_filing_extraction_twice_is_a_no_op`: a second POST leaves the asset count at 1.
  - `test_second_extraction_of_same_target_gets_unique_name`: the second job files as `"Red chair 2"`.
  - `test_filing_extraction_of_deleted_project_is_404`: after `DELETE /api/studio/projects/{id}`, the POST returns 404 and `db.get_job(id)` is still present.
  - `test_asset_saved_from_a_take_reuses_its_upload` still passes unchanged.

> ⚠️ RECHECK: confirm RGBA survives end to end. `_register_output_as_upload` copies bytes (good). Then check the Cast reference path into ComfyUI `LoadImage` and the sd.cpp sidecar: `LoadImage` drops alpha into a separate MASK, and the RGB under alpha is what the model sees. The `MATTE` grey fill is meant to make that a neutral grey, not black. Verify with one real flux3_edit run using the cut-out as Ref 2 ("place the chair from the second image…").

- [ ] **Step 2:** `.venv/bin/pytest -q tests/test_studio.py -k "filing or asset"`. Expected: the new tests FAIL.
- [ ] **Step 3:** Implement in `studio_create_asset`. Check for an extraction job before the existing `name` 400.
- [ ] **Step 4:** Rerun. Expected: PASS.
- [ ] **Step 5:** Commit `feat(studio): file finished extractions into the cast`.

---

### Task 6: Inspector Extract row, Cast thumbnails, auto-filing

**Files:**
- Modify: `static/studio.js` (`renderStudioRegion` ~1732, the Cast list render ~2041, the project refresh path)
- Modify: `static/app.css` (Studio section near `.studio-cast-row` ~2422 and `.region-preview` ~3448)
- Test: `tests/test_t006_studio_frontend.py`

**Interfaces:**
- Consumes: the route (Task 4), `extractions` (Task 4), the assets filing (Task 5)
- Produces (JS):
  - `renderStudioExtract(item, profile) -> HTMLElement`, appended inside `renderStudioRegion` only when a region and a source exist.
  - `runStudioExtract(item, target) -> Promise<void>`
  - `fileStudioExtractions(project) -> Promise<void>`, run once per job via `STUDIO.extractFiled: Set<string>`.
- DOM (exact hooks): wrapper `.studio-extract`; input `.studio-extract-target` (placeholder `the red chair`, maxlength 200); button `[data-studio-extract]` labelled `Extract to cast`; status list `.studio-extract-status`.
  - The button is disabled when the target is empty, there is no region, or the profile can't take an image (same test as `canEdit` in `renderStudioRegion`).
- Status lines per item (from `project.extractions` filtered by `item_id`):
  - queued or running: `Extracting {target}…`
  - succeeded and filed: `In cast · {name}`
  - failed: `Extract failed · {error}`
- The Cast row adds `<img class="studio-cast-thumb">` from `/media/inputs/{upload_id}` when `asset.upload_id` is set. `.studio-cast-thumb` is 32×32, `object-fit: contain`, on a checkerboard drawn with `conic-gradient` using `--line` and `--inset`.
- Paid: before posting, reuse the same Paid confirmation helper Studio Generate uses (see the Task 4 RECHECK).

- [ ] **Step 1: Write a failing contract test** in the style of the existing ones:

```python
def test_studio_extract_controls_are_wired():
    js = (ROOT / "static/studio.js").read_text()
    css = (ROOT / "static/app.css").read_text()
    for marker in ("function renderStudioExtract", "function runStudioExtract",
                   "function fileStudioExtractions", "studio-extract-target",
                   "data-studio-extract", "/extract", "studio-cast-thumb"):
        assert marker in js
    assert ".studio-cast-thumb" in css and ".studio-extract" in css
```

- [ ] **Step 2:** `.venv/bin/pytest -q tests/test_t006_studio_frontend.py`. Expected: FAIL.
- [ ] **Step 3:** Implement the JS and CSS to the mock. Toast on queue: `Extracting… it joins the cast when done.` Call `fileStudioExtractions` at the end of the Studio refresh, then refresh once more if anything was filed.

> ⚠️ RECHECK: confirm Studio refreshes when a project-level job finishes. SSE refresh may be keyed on item jobs. If it isn't triggered for `item_id = None`, add the extraction job ids to whatever the Studio poller watches.

- [ ] **Step 4:** Rerun the test, then check by hand: `kiyora start`, open an image project, mark an area, extract, and watch the status, then the Cast thumbnail. Light and dark themes. Phone width (the inspector sheet).
- [ ] **Step 5:** Commit `feat(studio): add extract controls and cast thumbnails`.

---

### Task 7: Kira and MCP tool, snapshot

The UI files finished extractions into Cast on refresh. A Kira or MCP caller may not have Studio open, so the tool files the result itself when the job finishes within its wait.

**Files:**
- Modify: `app/agent_tools.py` (new tool after `kiyora_studio_accept` ~1033)
- Modify: `.opencode/agents/kira-guide.md` (permissions list ~130 and the Studio tools line ~243)
- Modify: `app/main.py` (`_studio_ui_snapshot` ~3690)
- Test: `tests/test_agent_tools.py`, `tests/test_chat_actions.py`, `tests/test_studio.py`

**Interfaces:**
- Consumes: the Task 4 route, Task 4 `db.project_jobs_by_source`, and Task 5 idempotent filing.
- Produces:
  - `@_tool(writes=True) async def kiyora_studio_extract(api: AgentAPI, project_id: str, item_id: str, target: str, name: str = "", wait_seconds: int = 0) -> dict[str, Any]`. Docstring: "Cut an object out of a board item's marked area as a transparent Cast member. The user marks the area first; there is no whole-image fallback." It POSTs `…/items/{item_id}/extract` with `{target, name?}`, then calls `api.finish(job, wait_seconds)`. If the job succeeded, it POSTs `…/assets {job_id}` and returns `{**job, "asset": {"id", "name"}}`. Otherwise it returns the job, and the UI files it later.
  - `snapshot["extractions"]`: up to 5 newest `{target, name, status}` from `project_jobs_by_source(project_id, "studio-extract")`.
- No `profile` argument; the item's own profile is used. Paid is refused by the server: `_studio_job` runs under the agent scope header (`X-Kiyora-Agent-Scope: local`) set by `AgentAPI._policy_headers`.

- [ ] **Step 1: Write the failing tests.**
  - `test_studio_extract_tool_files_finished_extraction` (`tests/test_agent_tools.py`, using the existing fake API pattern): the extract POST returns a succeeded job. Assert the assets POST was called with `{"job_id": …}` and the result carries `asset.name == "Red chair"`.
  - `test_studio_extract_tool_returns_queued_job_without_filing`: with `wait_seconds=0` and a queued job, assert there is no assets POST.
  - Extend `test_registry_leaves_out_destructive_actions_and_honours_read_only`: `kiyora_studio_extract` is in the Kira set and absent from the read-only set.
  - `test_extract_refuses_paid_profile_under_agent_scope` (`tests/test_studio.py`): with the header `X-Kiyora-Agent-Scope: local` and the item on a Paid edit profile, assert status 4xx and that no job is created.
  - `test_studio_ui_snapshot_lists_recent_extractions`: assert `extractions[0] == {"target": "the red chair", "name": "Red chair", "status": "queued"}`.
  - `test_guide_permissions_and_plugin_cover_every_studio_tool` (`tests/test_chat_actions.py`) then fails until the guide lists the tool.
- [ ] **Step 2:** Run `.venv/bin/pytest -q tests/test_agent_tools.py tests/test_chat_actions.py tests/test_studio.py -k "extract or registry or guide_permissions"`. Expected: FAIL.
- [ ] **Step 3: Implement** the tool, the snapshot field and the guide entries: `- action: kiyora_studio_extract` with `resource: "*"` and `effect: allow`, plus the name in the Studio tools line. Add one guidance line: "Extract needs an area. If `selected_item.area` is null, give the user the area steps first."
- [ ] **Step 4:** Rerun the Step 2 command. Expected: PASS.
- [ ] **Step 5: Commit** `feat(studio): let the assistant extract to cast`.

> ⚠️ RECHECK: confirm the Paid refusal reaches the extract route. `_agent_admission()` and the scope header must apply to `/extract` the same way they apply to `/generate`. Pin this with the test above rather than assuming it.
>
> ⚠️ RECHECK: Kira's waits are capped at 120 s. A cold run (rembg's first model download) may exceed that, so the tool returns the queued job and filing falls to the UI. Confirm the snapshot's `extractions` status lets Kira report it as pending rather than lost.

---

### Task 8: Docs

**Files:**
- Modify: `docs/guides/studio.md` (Area section and Cast section)
- Modify: `docs/reference/api.md` (new route, `extractions` field, asset filing defaults)
- Modify: `docs/assistant-map.md` (new module `app/studio_extract.py`, new DOM hooks)
- Modify: `docs/guides/kira.md` and `docs/guides/mcp.md` (add `kiyora_studio_extract` to the Studio tool lists, and `extractions` to the `studio` block)

- [ ] **Step 1:** Document:
  - what Extract does and needs (image-edit profile, the `postprocess` extra);
  - the known limits (hair, glass, overlaps; flux3_edit takes 2 references);
  - that extractions are project jobs, not item takes.
- [ ] **Step 2:** `.venv/bin/pytest -q tests/test_docs_panel.py`. Expected: PASS.
- [ ] **Step 3:** Commit `docs(studio): document extract to cast`.

---

### Task 9: Verify

- [ ] **Step 1:** `.venv/bin/ruff check .`. Expected: no errors.
- [ ] **Step 2:** `.venv/bin/pytest -q -n auto -m critical`. Expected: all pass.
- [ ] **Step 3:** Clear the RECHECK items in Tasks 1–7 (manual flux3_edit trials, Paid path, RGBA as a reference). Put the results in the PR description under "Manual checks". Mark anything not run as **not run**.
- [ ] **Step 4:** Open the PR to `develop`. The body ends with `🤖 Generated with [Claude Code](https://claude.com/claude-code)`. Request independent review (the authoring session does not review its own work).

---

### Task 10: Remove planning assets (only after review passes, immediately before merge)

- [ ] **Step 1:**

```bash
git rm -- docs/superpowers/specs/2026-12-31-studio-extract-design.md docs/superpowers/plans/2026-12-31-studio-extract.md docs/superpowers/mocks/2026-12-31-studio-extract.html
git commit -m "docs(studio): remove extract planning notes" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

- [ ] **Step 2:** `git ls-files docs/superpowers | grep studio-extract`. Expected: no output. If `docs/superpowers/` is now empty on the branch, it disappears with the last file.
- [ ] **Step 3:** Confirm the PR title, body and code comments carry no internal process or planning references (AGENTS.md). Push.
