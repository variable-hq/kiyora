# Studio Extract to Cast — design

> Planning asset. Remove before merging the PR that implements it (see the plan's final task).

## Intent

Let a Studio user lift one object out of an image as a transparent piece they can reuse.
They mark an area on an image item, type what to extract ("the red chair"), and get a
transparent PNG saved as a **Cast** member they can attach to other items as a reference.
Driven by a prompt, with no layer editor.

## Goals

- **Extract** on any image item in any image Studio project (Canvas, Image Series, Batch Edit) that has an Area.
- One edit job, then background removal on the CPU, then a trim, then a Cast member (role `prop`) named after the target.
- Validation, LoRA and spend rules don't fork: the job is built by the existing Studio job helper (`_studio_job` → `_make_runtime_job` → `_make_job`).
- Works with the rectangle area today. When PR 3 (free-draw area) is merged, it also works with the lasso shape (see Dependency).

## Non-goals

- A "Remove object" action. That is an ordinary area edit with a removal prompt.
- A layer editor, a compose stack or a flatten step. Pieces are combined through existing references plus a prompt. flux3_edit takes at most 2 references, so three or more pieces are combined step by step.
- Extract in the Create panel or on video.
- Segmentation models (SAM, GroundingDINO) or native transparent-layer models.

## Anti-goals

- An extraction must never change the source item: not its takes, its accepted take, its pending state, or its Area.
- A missing or unusable `rembg` must never cost a GPU run. Make sure it is ready (session created) before queueing.
- Extract is Local only (user decision): it runs only on a local backend, with neither profile nor backend paid-tier. A standard remote backend is refused too. The route refuses before anything is reserved, pins the backend it validated, and `_make_job` checks again at final resolution.

## Constraints

- `rembg` is in the optional `postprocess` extra (`pyproject.toml`). Without it, Extract is refused with a clear message.
- Area edits require an image-edit profile (`_studio_region_inputs` already enforces this).
- No new dependencies. Pillow plus the existing `rembg` only.
- Known quality limit: weak on hair, glass, semi-transparent and overlapping objects.

## Approaches considered

| | How | Trade-off |
|---|---|---|
| **A. Cut out inside the job; the UI files the Cast member (chosen)** | `POST …/items/{item_id}/extract` builds the job through `_studio_job(extract=…)` with no `item_id`. The job's output writer runs the cut-out, so the job output *is* the RGBA PNG. When the job succeeds, the existing `POST …/assets {job_id}` registers it as a Cast member. The UI calls that automatically, and the project detail lists unfiled extractions so a reload finishes the job. | The take in History is the real result, and Retry reproduces it. `jobs.py` stays Studio-agnostic. Upload provenance (`_register_output_as_upload`, which needs the registry) stays in `main.py`. Downside: filing happens client-side. Mitigated by the `extractions` list in project detail and an idempotent assets route. |
| B. Normal take on the item, then "Save to Cast" runs the cut-out in the request | Reuse generate, then a second endpoint runs rembg. | Two steps for the user. The take pollutes the item (it could be accepted as the item's image, and it changes pending state). rembg runs inside a request. |
| C. JobManager runs the cut-out and creates the asset on success | Fully server-side. | Couples `jobs.py` to Studio tables and to `main.py`'s upload provenance. Needs hooks in two success paths (ComfyUI ~`jobs.py:782`, sd.cpp ~`jobs.py:2671`). |

Option A was chosen because it keeps the source item untouched, keeps the one job helper, and needs no Studio knowledge in the job manager.

## Design (as decided)

- **Route:** `POST /api/studio/projects/{project_id}/items/{item_id}/extract`, body `{target: str, name?: str, profile?: str}`.
  - 400 if `target` is empty or longer than 200 characters.
  - 400 if the item has no `params.region`.
  - 400 unless the resolved backend is local and neither it nor the profile is paid-tier.
  - 400 if background removal is not ready (checked before queueing).
  - Profile, backend and spend rules come from `_studio_job`.
- **Job:**
  - Prompt: `studio_extract.instruction(target)`, then the area hint for extraction. The item prompt, cast snippets and revision are not used.
  - LoRAs off. Look negative kept. Fresh random seed even if the item has a fixed one. The item's style and palette are not applied, and no grade runs.
  - `params.region_edit` comes from the region prep. `params.extract = {target, name, item_id}`.
  - `project_id` set, `item_id = None`, `parent_id` = the item's accepted take, `source = "studio-extract"`.
  - Item status is not touched.
- **Cut-out** (`app/studio_extract.cut_out`):
  1. Resize the generated crop (not a pasted-back image) to the area box.
  2. Run rembg.
  3. If PR 3's shape mask is present, gate the alpha with the shape dilated by the padding.
  4. Refuse if fewer than 0.5 % of pixels are visible.
  5. Fill fully transparent pixels with neutral grey (`128,128,128`), so a consumer that drops alpha sees the object on grey, not black.
  6. Trim to the visible bounding box plus a 4 px margin.
  7. Return RGBA PNG bytes.
- **Writers:** the ComfyUI output writer (`_save_outputs`) and the sd.cpp writer (`_write_sdcpp_outputs`) both call `JobManager._extract_output(job, payload)` on the generated crop when `params.extract` is set, and skip the area paste-back and palette grading. Ordinary area edits composite once, as today.
- **Filing:** `POST …/assets` with `job_id` of an extraction job:
  - `name` defaults to `params.extract.name`, made unique.
  - `role` defaults to `prop`. `prompt` defaults to the target.
  - Allowed with `item_id = None`.
  - Atomic: check and insert run in one transaction, so concurrent Kira and UI calls create one asset. If an asset already has `source_job_id == job_id`, the call is a no-op and returns the detail.
  - Filing is recorded on the job (`params.extract.filed_asset_id`) in the same transaction as the asset insert. A Cast member the user removes stays removed: refresh, reopen and Kira never file that job again.
  - A failed filing leaves the job succeeded and unfiled; filing can be retried without regenerating, from Studio's **Retry** or the Kira tool with `job_id`.
- **Project detail:** gains `extractions`, the last 20 `studio-extract` jobs plus every older unfiled success: `{job_id, item_id, target, name, status, error, output_url, filed, asset_id}`.
- **Queue:** extraction jobs are project jobs: batch pause holds them, resume releases them, batch cancel cancels them, and active counts include them.
- **UI:**
  - The Area section gets an Extract row: target input and **Extract to cast** button, with a per-item status line.
  - The Cast row shows a 32 px thumbnail on a checkerboard when the asset has a reference.
  - When a project opens and on each refresh, succeeded unfiled extractions are filed. A filing that fails shows **Retry**.

## Kira

- New write tool `kiyora_studio_extract(project_id, item_id, target, name?, wait_seconds?)`, shared with MCP and hidden in read-only mode.
- It uses the item's saved area (rectangle or lasso). With no area it gets the same 400 as the UI, and Kira gives the user the area steps.
- If the job finishes within the wait (capped at 120 s), the tool files it into Cast itself. Otherwise it returns the job id with `filing: "pending"`, and the next Studio load files it.
- Non-local backends are refused by the route for everyone, Kira included.
- Kira's Studio snapshot lists the 5 newest extractions as `{target, name, status}`.

## Dependency on PR 3

PR 3 adds `region.shape = "lasso"` and the matching mask in `region_edit`. PR 4 must work on `develop` without it, rectangle only. If PR 3 has merged, rebase first. `cut_out` then gates with PR 3's shape mask helper. Use whatever name and signature PR 3's plan defines (`docs/superpowers/plans/2026-12-31-studio-freedraw-area.md`).

## Left to the builder

- Copy wording in the UI, within the mock (`docs/superpowers/mocks/2026-12-31-studio-extract.html`).
- Exact thumbnail CSS and the status line layout.
