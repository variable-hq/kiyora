# Studio projects

Reference for the Studio view. `AGENTS.md` points here; the module index is in
[assistant-map.md](../assistant-map.md).

**Studio** is a dedicated view (`/?view=studio`), not a modal. It holds
workflow projects that move through **draft → lock → produce**:

- **Draft** creates one board item with N low-cost takes; seeds are random.
- **Lock** registers the chosen take through `_register_output_as_upload()` and
  snapshots the prompt, negative, seed, params, LoRAs, presets and media kind
  into `projects.anchor`. Continuation is `edit` (use the anchor as Ref 1 on an
  edit profile) or `seed` (same prompt + seed); a still anchor in a video project
  becomes `animate`, which picks `wan_i2v`.
- **Produce** generates item takes from the anchor. Resolution order is
  `item.params` → `project.settings` → `anchor.params` → profile defaults;
  references follow `reference_order` (`anchor-first` or `previous-first`),
  respect `profile.max_inputs()` and are filtered by the profile's input kind,
  so a clip never lands in an image edit and a still never lands in VACE.
  Anchor params and preset picks the target profile cannot express (a 1328px
  still, an SDXL `high` quality) are dropped so its own presets re-derive
  geometry. Accepted takes become the continuity reference for later items.
  The inspector's Generate keeps the Studio gradient in both scopes; only the
  label changes, appending the paid estimate (`Generate · ≈$0.05`).
- **Video projects** (`template: "video"`) draft with `wan_t2v`, lock a clip and
  produce with `vace_edit` (restyle/extend) or `wan_t2v` (prompt + seed). A
  video project may lock a still instead: `_studio_profile_id` then picks
  `wan_i2v` and animates it. `POST /api/studio/projects/{id}/stitch` joins the
  accepted clips in board order through `app/stitch.py` and stores the result in
  `settings.last_stitch`. Image projects still refuse video anchors.
- **Batch** (`POST /api/studio/projects/{id}/batch`) turns one prompt per line
  into board items and optionally queues a take for each; it is the same
  `_studio_job()` path, so the queue stays serial.
- **Batch Edit** (`edit` template, `settings.workflow = "edit"`) skips draft and
  lock: `POST /api/studio/projects/{id}/batch-edit` makes one board item per
  uploaded source image (its `reference_ids`) with one shared edit instruction,
  and `POST .../run-pending` queues every item with no take in flight or
  accepted. Batch Edit defaults to **SDXL (Edit)** (`sdxl_edit`), not Flux 3
  Klein (Ref). The panel's **Edit profile** selector sends `profile` (must be a
  profile that accepts the project's media kind), and every created item stores
  that profile so later runs and resumes keep the chosen profile instead of
  following a changed default. The produce profile runs without an anchor in
  this workflow. `POST .../batch-pause` with `{"paused": true|false}` holds or
  releases queued takes: the active take finishes while the worker skips held
  jobs, resume wakes the queue, and held takes do not count in queue positions
  or against agent queue limits. Deleting a paused project cancels its held
  queued takes instead of releasing them. The inspector's **Pause pending** /
  **Resume pending** CTA drives it, and progress labels queued work as paused.
  An explicit `profile` on `run-pending` applies only to items without a stored
  profile; per-item profiles win, and the response reports `requested_profile`,
  `profiles` and a `profile_notice` when they differ.
- **Recipes in Studio** (`POST /api/studio/projects/{id}/items/{item_id}/recipe`)
  copy a saved recipe's starter prompt (when present), profile, presets, params,
  LoRAs, negative, style and style negative to the item; the item stores
  `profile`, `recipe_id` and `recipe_name`, applies the recipe profile when
  generating, composes the style with the item prompt server-side, and keeps its
  marked area. Changing
  the item's profile clears the recipe id/name so **Update recipe** cannot
  overwrite the recipe from a different setup. Studio references stay managed by
  the item, cast, pins and lock. Jobs created from that item stamp the recipe
  id/name on history results.
- **Color palette** (`app/color_palette.py`): a project stores
  `settings.palette`; an item overrides it through `params.palette` (absent
  inherits the project, `false` disables it, a dict is custom). A palette holds
  up to 5 include colors, up to 3 avoid colors, `strength` 0–100 and `apply`
  (`prompt`, `grade` or `both`). Colors accept `#RRGGBB`, `#RGB` and
  `rgb(r,g,b)`; the editor supports typing, the color picker and a pasted
  comma/space/newline list on the **Color palette** line. Presets are Nordic,
  Rustic, Neon and Pastel (`GET /api/studio/palettes`). Prompt layers append
  named colors to the prompt (hex values when the profile sets
  `prompt_hex_colors`) and join the negative only when the profile uses one;
  grading runs a 3D LUT after generation to `<stem>_graded.png` or `.mp4` and
  keeps the ungraded original in `job.original_outputs`, with a Graded/Original
  toggle on the take. Area edits (`region_edit`) skip grading. Grade failures
  never fail the job: the ungraded output stays and `palette_grade_error`
  records why. The brief holds the project editor; the inspector's **Color
  palette** section chooses Project, None or Custom for one scene. The palette
  travels with **Import look**.
- **Asset transfer** (`app/studio_transfer.py`): `POST .../import` copies cast,
  pins and optionally the look (negative, suffix, presets, params, LoRAs) from
  another project by reference to the same uploads; `GET .../bundle` and
  `POST .../import-bundle` move the same material as a zip with a manifest.
- **Area selection** (`static/studio-region.js`): the inspector's **Area**
  section opens a modal where a rectangle or free-drawn (lasso) outline is
  drawn on the item's source image (chosen take, edit source, anchor, else
  newest take). It is stored as `item.params.region` and validated by
  `studio.normalize_region()`. A rectangle keeps `x, y, w, h`; a lasso stores
  `shape: "lasso"`, its `points`, and the bounding box `x, y, w, h` derived by
  the server from those points (all 0–1 fractions plus a `source` key).
  `_studio_job()` applies it as **crop → edit → composite**
  (`app/region_edit.py`): the bounding box plus ~15 % context is cropped and
  scaled to a model-friendly size and registered as Ref 1, the whole source
  image is Ref 2 (context), and the prompt gains a short hint. The job keeps the
  plan in `params.region_edit`; both output writers
  (`JobManager._save_outputs()` for ComfyUI and `_write_sdcpp_outputs()` for
  stable-diffusion.cpp) share `_composite_region_edit()`, which pastes the
  edited crop back and stores a full-size PNG. A rectangle keeps its feathered
  edge; a lasso uses a polygon mask from the outline, feathered inward only
  (capped at 4 px) and clipped to the original outline, so pixels outside stay
  identical. A self-intersecting outline follows Pillow's even-odd polygon
  fill: both lobes and the crossing fill, while the side gaps stay empty. It
  needs an image-edit profile (a text-only or inpaint-candidate profile gets a
  400, never a silent drop), and `resolve_generation()` drops the raw `region`
  param.
- **Extract to cast** (`app/studio_extract.py`): the inspector's **Area**
  section gains an **Extract to cast** row on image items with a marked area.
  Type what to lift ("the red chair") and
  `POST /api/studio/projects/{id}/items/{item_id}/extract` queues an image-edit
  job through `_studio_job()`. It needs an area, an image-edit profile and a
  working `rembg` runtime from the optional `postprocess` extra
  (`pip install 'kiyora[postprocess]'`); a missing runtime is reported before
  anything queues. The prompt describes only the target; the item's prompt,
  cast, style, palette, LoRAs and grade are ignored and the job uses a fresh
  seed. Extractions are project jobs, not item takes: the source item keeps its
  takes, status and area. Both output writers run `studio_extract.cut_out()` on
  the generated crop (not a pasted-back image), gate the alpha to the marked
  shape, trim with a small margin and save an RGBA PNG whose transparent pixels
  carry neutral grey. On success the cut-out is filed into **Cast** as a `prop`
  member named after the target (made unique) with the target as its prompt;
  Studio files finished extractions on project open and refresh, and shows
  **Retry** when filing fails. Filing is idempotent and recorded on the job, so
  a removed member is never refiled and project detail lists the newest
  `extractions` (last 20 plus older unfiled successes). Retrying or revising an
  extraction keeps the marked plan and Local-only checks; the new job starts
  without the old filing marker and is filed under its own id. Extract is Local
  only: paid-tier profiles, paid backends and standard remote backends are
  refused before queueing. Quality is weak on hair, glass, semi-transparent and
  overlapping objects; `flux3_edit` takes at most two references, so combine
  three or more pieces step by step.
- **Exports** (`POST /api/studio/projects/{id}/export`) build a contact sheet,
  a zip of the accepted takes, or a slideshow mp4 from the accepted stills under
  `data/outputs/exports/`. They are artefacts, not jobs: no queue, no premium.
  One file per format per project is kept in `settings.exports`; re-exporting
  replaces it and deleting the project removes it.
- **Project brief** sits above the board: a description plus pinned references
  (`settings.description`, `settings.pins`). A pin is an upload or a finished
  take, shown as a thumbnail and removed from the pane. Pins fill free reference
  slots after the item's own continuity and cast, filtered by the profile's
  input kind, and a template's `description` seeds the field at creation.
- **Item control** lives in `project_items.params`: the inspector writes the
  chosen profile's own fields and preset axes there (blank inherits). The
  inspector stores a profile override only when you deliberately change it (or
  apply a recipe or create a Batch Edit item); an unchanged draft default is not
  persisted, so locking the direction still switches produce to its chosen
  profile. `reference_ids` overrides the automatic reference order with checked
  board takes or the anchor. Empty references follow the project order: this
  item's accepted take, the previous accepted item, then the lock.
- **Inspector** leads with the item label and prompt, then collapsible **Draft**,
  **Cast**, **Parameters**, **References** and **Takes** sections. Draft holds
  the cheap-take controls (moved off the board), Cast holds the project's
  members plus the item's cast picks, and Takes lists every output with Accept
  (a filled accent CTA), To cast, Compare, Lock this and Pin. Save and Delete are
  icons on the active take.
- **Cast** (`project_assets`) names reusable references: a character, style,
  location or prop with an optional prompt snippet, negative and registered
  reference media. An item's ordered `asset_ids` append those snippets to its
  prompt and fill free reference slots after the item's own continuity, filtered
  by the profile's input kind and capped by `max_inputs()`. Cast members can be
  saved from a finished take, the locked direction, an upload, or prompt-only;
  one project cannot cast another project's member. Extractions join as `prop`
  members; the cast list shows a 32 px checkerboard thumbnail for members with
  reference media.
- **Compare** opens the shared A/B modal from two takes of the current studio
  item, and the modal gains **Accept A** / **Accept B** buttons for studio
  takes, so the winner can branch the item without leaving the comparison.
- **Rail and board** group projects and starters under Image and Video:
  Canvas, Image Series and Batch Edit for stills; Motion and Clip Series for
  clips. Rename, refresh and delete live on each project
  tile as icons, and the board ends with a dashed add-item tile. Clicking a card's label renames it in place (Enter or blur saves, Esc cancels). New Project
  asks Image or Video, then lists the templates for that media in a flat
  dropdown (no category headings). Each template carries a `draft_prompt` that
  fills the draft field; starters ship no sample media. The legacy-session tray is gone from Studio, but
  `POST /api/studio/import-sessions` remains for old tags.

Projects and items live in `kiyora.db` (`projects`, `project_items`,
`project_assets`); a take is a job with `project_id` + `item_id`, so SSE,
retry/revise, upscale, metrics and the premium ledger keep working. One helper
builds every studio job and calls `_make_job()`, so validation/LoRA/premium rules
never fork. Templates are `studio/templates/*.json` (`single`, `series`, `edit`,
`clip`, `clip_series`); a
template's `items` become labeled board items at creation and its `layout`
(`grid`, `strip`, `shots`) sets the board columns. The earlier ids
(`free`, `hero`, `character`, `comic`, `character_sheet`, `environment`,
`storyboard`, `video`, `video_free`, `animation`, `shot_sequence`, `motion_cycle`)
resolve through `studio.LEGACY_TEMPLATE_IDS`. Recipes moved to a tray inside **Create**.
