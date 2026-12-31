# Studio Extract to Cast Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> Planning asset. Removed by the final task, right before merge.

**Goal:** Extract a prompted object from a marked area of a Studio image item as a transparent PNG, saved as a Cast member.

**Architecture:**
- A new Studio route builds an extraction job through the existing `_studio_job` helper, with no `item_id`.
- Both output writers send the generated crop straight to the cut-out (rembg plus an optional shape gate), skipping area paste-back and palette grading, and save a trimmed RGBA PNG.
- The existing assets route files the finished job as a `prop` Cast member, atomically and idempotently. The UI files unfiled successes whenever a project loads or refreshes, project detail lists every unfiled success, and the Kira tool files when its wait covers the job.
- Extract is Local only: the route refuses a paid-tier backend before anything is reserved or queued.

**Tech Stack:** Python 3.12, FastAPI, Pillow, optional `rembg` (`postprocess` extra), vanilla JS/CSS.

**Spec:** `docs/superpowers/specs/2026-12-31-studio-extract-design.md`. Mock: `docs/superpowers/mocks/2026-12-31-studio-extract.html`.

## Global Constraints

- Branch `feat/studio-extract` off `develop`. If PR 3 (`feat/studio-freedraw-area`) has merged, branch from the updated `develop`. PR targets `develop` (`gh pr create --base develop`).
- No new dependencies. `rembg` stays optional. Before queueing, the route makes sure background removal is actually ready (runtime importable and a session created, which downloads the model on first use). Package discovery alone is not enough.
- Local only (user decision): the route resolves the backend the way `_studio_job` does and refuses `backend.tier == "paid"` with 400 before `_studio_job` runs, so no reservation, confirmation or settlement path exists for Extract.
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
  - not ready: `Background removal could not start: {reason}. Check the postprocess extra and try again.`
  - paid backend: `Extract runs on local backends only.`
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
6. **Kira or MCP caller without Studio open.** A finished extraction is still filed into Cast by the tool itself (Task 7 `test_studio_extract_tool_files_finished_extraction`). After a timeout it returns the job id with pending status (Task 7).
7. **Offset area smaller than the source.** The cut-out comes from the generated crop at the area box, with no paste-back, the subject where the model put it, and no file left on failure (Tasks 2–3).
8. **Unfiled success older than the newest 20 jobs, or Studio hidden when it finished.** Reopening the project files it (Task 4 `test_project_detail_lists_every_unfiled_extraction`, Task 6).
9. **Kira and the UI file the same job at once.** Exactly one asset (Task 5 `test_concurrent_filing_creates_one_asset`).
10. **Batch pause, resume and cancel** hold, release and cancel extraction jobs like any other project job (Task 4).
11. **A standard (unmetered) remote backend.** Refused like a paid one: Local only means the job runs on a local backend, not just that nothing is billed (Task 4 `test_extract_refuses_non_local_targets`).
12. **The user removes a filed Cast member.** It stays removed after refresh and reopen (Task 5 `test_removed_cast_member_is_not_refiled`).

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
- Produces: `postprocess.cut_out_image(image: Image.Image) -> Image.Image` (RGBA), `postprocess.ensure_background_removal() -> None` (raises `postprocess.PostprocessError(reason)`). It imports `rembg` and `onnxruntime` and creates the cached session (`_session()`), which downloads the U²-Net weights on first use. Called with `asyncio.to_thread` by the route before queueing.
- `remove_background(src, dst)` keeps its signature and return value and delegates to `cut_out_image`.

- [ ] **Step 1: Write failing tests**

```python
def test_cut_out_image_returns_rgba_from_rembg(monkeypatch):
    fake = types.SimpleNamespace(remove=lambda image, session=None: image.convert("RGBA"))
    monkeypatch.setitem(sys.modules, "rembg", fake)
    monkeypatch.setattr(postprocess, "_session", lambda: "offline")
    out = postprocess.cut_out_image(Image.new("RGB", (8, 6), (1, 2, 3)))
    assert out.mode == "RGBA" and out.size == (8, 6)

def test_ensure_background_removal_reports_missing_runtime(monkeypatch):
    monkeypatch.setitem(sys.modules, "onnxruntime", None)   # import fails
    with pytest.raises(postprocess.PostprocessError, match="onnxruntime"):
        postprocess.ensure_background_removal()

def test_ensure_background_removal_reports_unavailable_weights(monkeypatch):
    monkeypatch.setitem(sys.modules, "rembg", types.SimpleNamespace(remove=lambda *a, **k: None))
    monkeypatch.setattr(postprocess, "_session", lambda: (_ for _ in ()).throw(OSError("download failed")))
    with pytest.raises(postprocess.PostprocessError, match="download failed"):
        postprocess.ensure_background_removal()
```

- [ ] **Step 2:** `.venv/bin/pytest -q tests/test_postprocess.py`. Expected: FAIL (`cut_out_image` not defined).
- [ ] **Step 3:** Implement both functions in `app/postprocess.py`. Make `remove_background` call `cut_out_image`.

> Measured in review (clean Python 3.12, rembg 2.0.100, CPU, synthetic 1024² input): U²-Net download plus session setup took 2.72 s after import; removal then took 1.48 s and 0.44 s. The route-time readiness check therefore costs about 3 s once, then nothing.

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
  - `cut_out(generated: bytes, plan: dict[str, Any], *, remove: Callable[[Image.Image], Image.Image] = postprocess.cut_out_image) -> bytes`. Input is the **generated crop** (at `plan["crop_size"]`), never a pasted-back full image. `plan` is what `region_edit.prepare` returns, which has no `region` key; read `plan.get("region") or {}`.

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

def test_cut_out_offset_box_smaller_than_source_keeps_subject_location():
    # Source 400x300, box (120, 60, 280, 180) -> box size 160x120; crop_size 320x240 (scaled up).
    # remove() puts an opaque blue 20x10 block at (100, 70) of the box-sized image.
    # Output: size (20+8, 10+8); centre pixel blue; all four corners alpha 0;
    # no `region` key in the plan (rectangle path).
    ...

def test_cut_out_lasso_gate_only_when_points_present():
    # Same plan plus region.points (a triangle covering the left half of the box), when
    # PR 3's `_polygon_mask` exists; a subject outside the dilated triangle is removed.
    # Skip with pytest.importorskip-style guard if `region_edit._polygon_mask` is absent.
    ...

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
  4. If `(plan.get("region") or {}).get("points")` is present and `region_edit` has `_polygon_mask` (PR 3), build the shape mask with it, dilate with `ImageFilter.MaxFilter` to the padding width and multiply alpha by it. Otherwise skip the gate. The rectangle path never depends on PR 3.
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

> ⚠️ RECHECK (live run, in the PR): instruction wording and isolation quality on flux3_edit. Run the five cases (solid object, person with hair, glass, object touching another, small object). For each, record the input, the observed result, extraction misses and visible edge damage, and pass/fail or "not run". Tune thresholds only from those records.
>
> The names in step 4 follow PR 3's plan (`_polygon_mask`, `region["points"]`). If PR 3 has merged, confirm them; if not, the gate stays off and the rectangle path ships alone.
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
  - `test_sdcpp_writer_applies_extraction_cut_out`: monkeypatch `jobs.decode_media_result` to return one crop-sized PNG. Assert the saved file is RGBA, smaller than the source, and that `region_edit.composite` was not called.
  - `test_extraction_skips_paste_back_and_grade`: on both writers, with `params.region_edit`, `params.extract` and (if PR 2 has merged) `params.palette_grade`, `composite` and the grade are never called. Without `params.extract`, the same area job composites exactly once.
  - Failure-path variants on both writers: no file remains in the job output dir.

> Ordering in both writers: if `params.extract` is set, the generated crop goes straight to `_extract_output` and the area paste-back is skipped (an extraction is not an edit of the source). Otherwise the paste-back runs as today (and, if PR 3 has merged, through its shared `_composite_region_edit`). If PR 2 has merged, `_grade_outputs` also returns early for `params.extract`. For the sd.cpp writer test, follow `test_sdcpp_job_lifecycle_uses_native_adapter_and_saves_media` in `tests/test_sdcpp_engine.py` (~line 577).

- [ ] **Step 2:** `.venv/bin/pytest -q tests/test_studio.py -k "extraction"`. Expected: FAIL.
- [ ] **Step 3:**
  - In `_save_outputs`, branch before the area paste-back: if `params.get("extract")`, set `payload = await self._extract_output(job, payload)` and `filename = f"{Path(filename).stem}.png"`, and skip the paste-back. Otherwise keep the current paste-back.
  - In `_write_sdcpp_outputs`, apply the same branch to each payload, before any paste-back, and force the `.png` suffix.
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
  - `db.unfiled_extractions(project_id: str) -> list[dict]`: every succeeded `studio-extract` job of the project whose `json_extract(params, '$.extract.filed_asset_id') IS NULL`, with no limit. Filing state lives on the job (Task 5), not in whether an asset row exists, so a Cast member the user removed is not "unfiled".
  - `_studio_job(project, item, payload, *, produce: bool, extract: dict | None = None, backend_id: str | None = None) -> dict`. When `backend_id` is given it is passed as `JobCreate.backend`, so the job runs on exactly that backend.
  - `_studio_region_inputs(profile, region, prompt, refs, *, extract: bool = False)`. When `extract` is true, the hint reads: `"The first image is a crop of the whole picture shown in the second image. Work only from the first image."` (single-image variant: `"This image is a crop of a larger picture."`).
  - Route `POST /api/studio/projects/{project_id}/items/{item_id}/extract`, body `{target, name?, profile?}`, returns the job dict.
  - `_studio_detail(...)["extractions"]`: a list of `{job_id, item_id, target, name, status, error, output_url, filed, asset_id}`: the newest 20 `studio-extract` jobs, plus every older unfiled success from `db.unfiled_extractions`, de-duplicated. `filed` is `bool(params.extract.filed_asset_id)`. `asset_id` is that id while the asset still exists, else `None`.
  - `_make_job` final check: when `data.params.get("extract")` is set, after it resolves the backend it raises `WorkflowError("Extract runs on local backends only.")` unless `backend.is_local and backend.tier != "paid" and profile.tier != "paid"`. This runs at the resolution that actually enqueues, so a `backends.json` change during the readiness wait cannot slip through.
- With `extract` set, `_studio_job` must:
  - use `prompt = studio_extract.instruction(target)` plus the extract area hint, and ignore `revision`, the item prompt and cast snippets;
  - drop the item's style (`style`, `style_negative`, PR 1) and palette (`palette`, no `palette_grade`, PR 2) from the resolved generation, keeping only the look negative;
  - use a fresh random seed even when the item has a fixed seed;
  - return 400 with the "no area" copy if `region` is missing;
  - set `params["extract"] = {"target", "name", "item_id": item["id"]}`;
  - pass `loras=[]`, `lora_mode="off"`, `item_id=None`, `source="studio-extract"`;
  - skip `db.update_project_item(item["id"], status="queued")`.
- The route:
  1. Runs `_require_studio_project` and `_studio_require_item`.
  2. Runs `studio_extract.clean_target`; an `ExtractError` becomes a 400.
  3. Resolves the backend with `_resolve_job_backend(profile, None)` for the item's effective profile. Unless `backend.is_local`, `backend.tier != "paid"` and `profile.tier != "paid"` all hold, it returns 400 `Extract runs on local backends only.` before anything else is created. A standard remote backend is refused too: Kiyora treats any remote run as Paid mode (`mode = "local" if backend.is_local else "paid"` in `_make_job`).
  4. Runs `await asyncio.to_thread(postprocess.ensure_background_removal)`; a missing package returns 400 with the rembg copy, any other `PostprocessError` returns 400 with the not-ready copy.
  5. Sets `name = studio_extract.cast_name(payload.get("name") or target, [a["name"] for a in db.list_project_assets(project_id)])`.
  6. Runs `async with _agent_admission(): await _studio_job(project, item, {"profile": payload.get("profile")}, produce=True, extract={...}, backend_id=backend.id)`, pinning the backend validated in step 3. `_make_job` checks it again (above).
  7. Emits `event("studio_extract_queued", ...)`.

- [ ] **Step 1: Write failing API tests** (reuse the setup of `test_area_generate…` near `tests/test_studio.py:2480`: `edit` template, `batch-edit` item on `flux3_edit`, region on `upload:area-src`, and monkeypatch `postprocess.ensure_background_removal` to a no-op):
  - `test_extract_queues_project_job_with_extract_params`: status 200. The job has `source == "studio-extract"`, `item_id is None`, `project_id` set, `params["extract"]["name"] == "Red chair"`, `params["region_edit"]` present, `loras == []`, `"Isolate the red chair" in job["prompt"]`, and the item prompt text is absent.
  - `test_extract_job_leaves_the_item_untouched`: the item's `status`, `chosen_job_id` and `params.region` are equal before and after, and `db.jobs_for_item(item_id)` is empty.
  - `test_extract_refuses_without_background_removal`: with `ensure_background_removal` raising for a missing runtime, and separately for unavailable weights, status is 400 with the matching copy and the job count is unchanged.
  - `test_extract_job_ignores_item_style_seed_and_palette`: an item with a fixed seed, `style`, `style_negative`, `palette` and LoRAs (include whichever of PR 1 / PR 2 has merged). The job prompt is the instruction plus the area hint, the seed differs from the item's, the negative is the look negative only, there is no `params.style`, `palette_grade` or LoRA, and the item is unchanged.
  - `test_extract_refuses_non_local_targets`, parametrised over: (a) a fake paid-tier edit profile, (b) a local edit profile with the `backends.json` default set to an enabled paid-tier remote, (c) the same with a standard-tier (unmetered) remote, and (d) a local control on the local backend. (a)–(c) return 400 `Extract runs on local backends only.`, the job count is unchanged and the paid ledger has no rows. (d) queues one job whose `backend` is the local id and `mode == "local"`. Run every case once through the UI request and once with `X-Kiyora-Agent-Scope: local`.
  - `test_extract_backend_is_pinned_after_readiness_wait`: `ensure_background_removal` is patched to switch the `backends.json` default to a standard remote while it runs. The job is still created on the local backend validated before the wait. Then call `_make_job` directly with `params.extract` and a remote `backend`: it raises `Extract runs on local backends only.` and creates no job.
  - `test_extraction_follows_batch_pause_and_cancel`: with the project's batch paused, a queued extraction is not claimed (`db.claim_next_job` skips it) and resumes when unpaused; `cancel_queued_project_jobs` cancels it; `count_active_project_jobs` counts it. Document this in `docs/guides/studio.md`.
  - `test_project_detail_lists_every_unfiled_extraction`: 25 newer finished jobs plus one older unfiled extraction success; `extractions` still contains the older one with `filed is False`. An older success whose job carries `filed_asset_id` is not added.
  - `test_extract_needs_target_area_and_edit_profile`: a blank target returns 400 (target copy). No region returns 400 (area copy). `profile="sdxl_fast"` returns 400.
  - `test_project_detail_lists_extractions`: after queueing, `GET` detail has `extractions[0]` with `status == "queued"`, `target`, `name`, `item_id`, and `asset_id is None`.

> ⚠️ RECHECK: other consumers that may assume Studio jobs have an item (History grouping, `_studio_ui_snapshot`). Grep `item_id` reads on project jobs and add a test for any that would break on `None`.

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
  - Filing is recorded on the job, independently of whether the asset still exists. `db.file_extraction_once(project_id: str, job_id: str, **fields) -> dict | None` runs one `BEGIN IMMEDIATE` transaction: it reads the job's `params`; if `params.extract.filed_asset_id` is already set it returns `None` and inserts nothing; otherwise it inserts the asset (with `source_job_id = job_id`), writes `params.extract.filed_asset_id` and `filed_at` on the job, and returns the asset. When it returns `None` the route discards the upload it registered for this call and returns `_studio_detail(project_id)`.
  - Removing the Cast member (`DELETE …/assets/{id}`) leaves `filed_asset_id` on the job, so neither auto-filing nor Kira files it again. Re-adding a removed extraction is out of scope.
  - A filing failure (for example the output file is missing, or upload registration raises) happens before the transaction commits, so `filed_asset_id` stays unset and a later call retries without regenerating.
  - Emit `event("studio_extract_filed", ...)`.
  - All other `job_id` and `upload_id` paths are unchanged.

- [ ] **Step 1: Write failing tests**
  - `test_filing_extraction_creates_prop_cast_member`: make an extraction job with `status = "succeeded"` and an RGBA output file under `config.OUTPUT_DIR`, then `POST …/assets {"job_id": id}`. Assert one asset with `role == "prop"`, `name == "Red chair"`, `prompt == "the red chair"`, `upload_id` set, and the upload file opens as `RGBA`.
  - `test_filing_extraction_twice_is_a_no_op`: a second POST leaves the asset count at 1.
  - `test_concurrent_filing_creates_one_asset`: two `POST …/assets {job_id}` run concurrently (`asyncio.gather` on the ASGI client); exactly one asset exists and no orphan upload remains.
  - `test_removed_cast_member_is_not_refiled`: file an extraction that is within the newest 20, `DELETE` its asset, then `GET` detail twice (refresh, reopen) and `POST …/assets {job_id}` once more. The asset count stays 0, the entry shows `filed is True` and `asset_id is None`, and `db.unfiled_extractions` is empty. Repeat for an extraction older than the newest 20.
  - `test_old_unfiled_extraction_files_once`: an unfiled success older than the newest 20 is filed by one POST; a second POST and a detail refresh add nothing.
  - `test_failed_filing_can_retry`: the first POST fails with the upload registration monkeypatched to raise; the job stays succeeded, `filed_asset_id` is unset and it appears in `db.unfiled_extractions`; a second POST files it. The job count is unchanged throughout.
  - `test_second_extraction_of_same_target_gets_unique_name`: the second job files as `"Red chair 2"`.
  - `test_filing_extraction_of_deleted_project_is_404`: after `DELETE /api/studio/projects/{id}`, the POST returns 404 and `db.get_job(id)` is still present.
  - `test_asset_saved_from_a_take_reuses_its_upload` still passes unchanged.

  - `test_filed_cut_out_keeps_grey_under_zero_alpha`: the registered upload's transparent pixels read `(128, 128, 128, 0)`, and the bytes sent as a reference to the backend are the file's bytes unchanged. ComfyUI `LoadImage` separates RGB and alpha, so the model sees that grey.

> ⚠️ RECHECK (live run, in the PR): one real flux3_edit run using the cut-out as Ref 2 ("place the chair from the second image…"). Record input, result and pass/fail, or "not run".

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
  - `fileStudioExtractions(project) -> Promise<void>`: files every `extractions` entry with `status == "succeeded"` and `filed == false`. Runs when a project opens and after each refresh, not only from the poller (which stops while Studio is hidden). `STUDIO.extractFiling: Set<string>` only prevents overlapping calls; a failed call is removed from the set so the next load retries.
- DOM (exact hooks): wrapper `.studio-extract`; input `.studio-extract-target` (placeholder `the red chair`, maxlength 200); button `[data-studio-extract]` labelled `Extract to cast`; status list `.studio-extract-status`.
  - The button is disabled when the target is empty, there is no region, or the profile can't take an image (same test as `canEdit` in `renderStudioRegion`).
- Status lines per item (from `project.extractions` filtered by `item_id`):
  - queued or running: `Extracting {target}…`
  - succeeded and filed: `In cast · {name}`
  - filed, then removed from Cast (`filed` and `asset_id == null`): `Removed from cast`, no button
  - succeeded, not filed: `Not in cast yet` with a `Retry` button (`[data-studio-extract-file]`) that calls the assets route
  - failed: `Extract failed · {error}`
- The Cast row adds `<img class="studio-cast-thumb">` from `/media/inputs/{upload_id}` when `asset.upload_id` is set. `.studio-cast-thumb` is 32×32, `object-fit: contain`, on a checkerboard drawn with `conic-gradient` using `--line` and `--inset`.
- No Paid confirmation: the route refuses paid backends (Task 4). The button shows the route's 400 as a toast.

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

> The poller (`studioStartPolling`, `static/studio.js` ~198) refreshes the project every 1.5 s while Studio is visible and the project is active, and stops when Studio is hidden. Filing on project open covers anything that finished while hidden.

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
  - `@_tool(writes=True) async def kiyora_studio_extract(api: AgentAPI, project_id: str, item_id: str = "", target: str = "", name: str = "", job_id: str = "", wait_seconds: int = 0) -> dict[str, Any]`. Docstring: "Cut an object out of a board item's marked area as a transparent Cast member. The user marks the area first; there is no whole-image fallback. To finish an earlier extraction that returned filing 'pending' or 'failed', pass its job_id instead of item_id and target; that never generates again."
    - Without `job_id`: needs `item_id` and `target`. It POSTs `…/items/{item_id}/extract` with `{target, name?}`, then calls `api.finish(job, wait_seconds)` (waits are capped at 120 s).
    - With `job_id`: it makes no extract POST. It reads the job, checks it is a `studio-extract` job of `project_id`, and waits on it the same way.
    - Then, in both cases: if the job succeeded, it POSTs `…/assets {job_id}` and returns `{**job, "asset": {"id", "name"}}` (or `"filing": "done"` with no asset when it was already filed). If the job is still queued or running, it returns `{**job, "filing": "pending"}`. If filing fails, it returns `{**job, "filing": "failed", "error": …}`. Both the pending and failed results tell the caller to call again with `job_id`.
  - `snapshot["extractions"]`: up to 5 newest `{target, name, status}` from `project_jobs_by_source(project_id, "studio-extract")`.
- No `profile` argument; the item's own profile is used. Paid backends are refused by the route itself (Task 4), for the UI and agents alike.

- [ ] **Step 1: Write the failing tests.**
  - `test_studio_extract_tool_files_finished_extraction` (`tests/test_agent_tools.py`, using the existing fake API pattern): the extract POST returns a succeeded job. Assert the assets POST was called with `{"job_id": …}` and the result carries `asset.name == "Red chair"`.
  - `test_studio_extract_tool_returns_queued_job_without_filing`: with `wait_seconds=0` and a queued job, assert there is no assets POST and the result has the job id and `filing == "pending"`.
  - `test_studio_extract_tool_timeout_returns_pending`: `api.wait` times out at the cap; the result keeps the job id, `status` queued/running and `filing == "pending"`. A second call with `job_id` after the job succeeds files it. Across both calls the fake API saw exactly one extract POST.
  - `test_studio_extract_tool_retries_failed_filing_by_job_id`: the first assets POST raises, so the result has `filing == "failed"`; a call with `job_id` files it. Exactly one extract POST in total.
  - `test_studio_extract_tool_rejects_foreign_job_id`: a `job_id` from another project or a non-extract job returns an error and makes no POST.
  - Extend `test_registry_leaves_out_destructive_actions_and_honours_read_only`: `kiyora_studio_extract` is in the Kira set and absent from the read-only set.
  - The agent-scope Paid cases are in Task 4 (`test_extract_refuses_non_local_targets`).
  - `test_studio_ui_snapshot_lists_recent_extractions`: assert `extractions[0] == {"target": "the red chair", "name": "Red chair", "status": "queued"}`.
  - `test_guide_permissions_and_plugin_cover_every_studio_tool` (`tests/test_chat_actions.py`) then fails until the guide lists the tool.
- [ ] **Step 2:** Run `.venv/bin/pytest -q tests/test_agent_tools.py tests/test_chat_actions.py tests/test_studio.py -k "extract or registry or guide_permissions"`. Expected: FAIL.
- [ ] **Step 3: Implement** the tool, the snapshot field and the guide entries: `- action: kiyora_studio_extract` with `resource: "*"` and `effect: allow`, plus the name in the Studio tools line. Add one guidance line: "Extract needs an area. If `selected_item.area` is null, give the user the area steps first."
- [ ] **Step 4:** Rerun the Step 2 command. Expected: PASS.
- [ ] **Step 5: Commit** `feat(studio): let the assistant extract to cast`.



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
- [ ] **Step 3:** Clear the RECHECK items in Tasks 2–5 (the five flux3_edit cases, Ref 2 reuse). Put the results in the PR description under "Manual checks" with inputs, observed results and pass/fail. Mark anything not run as **not run**.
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
