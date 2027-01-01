# Kira map — Kiyora

Kira is Kiyora's studio assistant: a creative director who also knows the
machinery. Kiyora is the product; Kira is the assistant. The full voice rules live
in `.opencode/agents/kira-guide.md` and `kira-admin.md`.

Curated orientation for Kira. Read this first, then only the files a question
actually needs. `AGENTS.md` is the short project guide; the detail is in
[operations.md](guides/operations.md), [reference.md](reference/reference.md), [studio.md](guides/studio.md)
and [kira.md](guides/kira.md).

## Read-first order

1. This map.
2. `data/chat/ui-state.json` for live services, jobs, settings and browser state.
3. The one module or workflow named below that owns the behaviour.
4. `docs/` for plans, `tests/` for expected behaviour.

## Modules

| Path | Responsibility |
|---|---|
| `app/main.py` | FastAPI app, lifespan, all `/api/*` routes, SSE, media serving |
| `app/jobs.py` | job queue, ComfyUI polling, outputs, metrics, validation |
| `app/comfy.py` | minimal ComfyUI HTTP/WebSocket client, including remote input uploads |
| `app/backends.py` | backend registry: `backends.json`, Local/Paid routing, probes |
| `app/workflows.py` | profile registry; `manifest.json` + `workflow.json` templating, optional `stable_diffusion_cpp.json` sidecars and engine-aware availability |
| `app/engine_setup.py` | local engine requirements, threshold constants, tooltips, selection policy and stored engine selection |
| `app/engine_discovery.py` | read-only engine/install discovery and explicit bounded loopback probe |
| `app/engines/base.py` | shared engine adapters, errors and request/result contracts |
| `app/engines/comfyui.py` | ComfyUI engine adapter boundary over the existing HTTP/WebSocket client |
| `app/engines/stable_diffusion_cpp.py` | pinned `/sdcpp/v1` client, declarative request mapping, cancellation and media decode |
| `app/engines/stable_diffusion_cpp_runtime.py` | pinned release assets/checksums, archive safety, managed install, adopted paths, launch args and preflight |
| `app/model_inventory.py` | read-only model folder inventory, near-miss matching, warnings, bounded chat snapshot, paged complete scans |
| `app/model_sources.py` | read-only extra model source registry, auto-detect candidates, engine-aware renderer evidence and exact requirement resolution |
| `app/presets.py` | quality / aspect / creativity → concrete params |
| `app/loras.py`, `app/lora_cli.py` | LoRA catalogue, selection, graph insertion, `kiyora lora` |
| `app/color_palette.py` | Studio palette presets/validation, prompt fragments, LUT grading and image measurement |
| `app/media.py` | uploads, thumbnails, path safety |
| `app/db.py` | SQLite schema and queries (`data/kiyora.db`) |
| `app/stack.py` | start/stop/status for ComfyUI, stable-diffusion.cpp, prompt LLM; active-engine readiness and free-memory |
| `app/sysmon.py` | nvidia-smi + `/proc/meminfo` (macOS: `vm_stat`) snapshot |
| `app/setup_repair.py` | Read-only setup/repair detection and confirmed repair actions using existing setup flows |
| `app/assistant_providers.py` | Inactive provider/capability contract, Qwen Local, OpenAI-compatible and OpenCode adapters |
| `app/chat.py` | Kira identity, OpenCode model discovery/cache, streaming, modes, prompt rewrite |
| `app/sandbox.py` | bubblewrap mount policy: staged Guide runtime, read-only Admin, workspace clones |
| `app/actions.py` | per-turn tokens for Kira's typed stack tools |
| `app/kira_cli.py` | `kiyora kira list` / `kiyora kira land` workspace landing |
| `app/agent_tools.py` | Agent tool definitions (generation, Studio, model onboarding), shared by `kiyora mcp` and Kira |
| `app/mcp_server.py` | `kiyora mcp`: MCP server for external agents, see `docs/guides/mcp.md` |
| `app/paid.py` | paid GPU budget ledger and NSFW gate |
| `app/studio.py` | Studio projects, items, cast, templates, anchor resolution |
| `app/studio_extract.py` | Extract-to-cast: target/name helpers, shape gate and rembg cut-out |
| `app/studio_transfer.py` | Cross-project cast/pin/look import and zip bundles |
| `app/exports.py` | Studio exports: contact sheet, zip, slideshow |
| `app/config.py` | env-driven paths and settings (`KIYORA_*`) |
| `static/app.js` | core frontend logic (vanilla JS, no framework) |
| `static/studio.js` | Studio view: collapsible Image/Video rail, board, brief, inspector |
| `static/studio-region.js` | Studio area selector, rectangle or free-drawn (`#studio-region-modal`) |
| `static/studio-color-palette.js` | Studio color palette editor, presets, swatches and paste line |
| `static/tab-icon.js` | Browser-tab icon mirroring the emblem's run progress, sweep, glint and failure colour while the queue is busy |
| `static/app.css` | styles |
| `templates/index.html` | the single page |
| `workflows/<id>/` | `manifest.json` metadata/field mapping + `workflow.json` graph |
| `tests/` | pytest suite; run `.venv/bin/pytest -q` |

## API route groups

- Health/state: `GET /api/health`, `GET /api/system`, `GET /api/metrics`,
  `GET|PUT /api/settings`, `GET /api/paid`, `GET /api/backends`,
  `GET /api/backends/{id}/probe`,
  `GET /api/modes` (Local/Paid availability).
- Scoped reads take `?mode=local|paid` (absent = Local): `/api/jobs`,
  `/api/metrics`, `/api/profiles`, `/api/sessions`, `/outputs`, `/metrics`.
  The session stitch, rename and clear actions take the same scope.
- Docs/paths: `GET /api/docs` (README text + `paths`), `GET /outputs`
  (browser gallery), `GET /metrics` (detailed metrics), `POST /api/outputs/open`
  and `POST /api/outputs/{job_id}/open` (reveal on the Kiyora machine).
- Engines: `GET /api/engines` (plan, tooltips, requirements, hardware,
  discovery, runtime, services), `POST /api/engines/probe` (confirmed executing
  probe; rejects cross-origin, refuses non-loopback binds without
  `KIYORA_UI_TOKEN`, never a Kira/MCP tool). `/api/settings` accepts `engine`,
  `engine_path` and `engine_backend`.
- Profiles/workflows: `GET /api/profiles`, `POST /api/profiles/reload`,
  `POST /api/profiles/{id}/resolve`. `/api/profiles` accepts `?engine=` and
  returns `engine`, `engines`, `supported`, `requires_comfyui` and per-engine
  availability/missing files.
- Setup/models: `GET /api/setup`, `POST /api/setup/preview`, `POST /api/setup`,
  `GET /api/setup/repair` (read-only detection), `POST /api/setup/repair`
  (requires `confirmed: true` and the current `plan_token`), `GET /api/models`,
  `GET /api/models/inventory` (read-only model folder inventory; `?full=1&cursor=`
  pages the complete listing), `/api/models/sources`,
  `/api/models/sources/preview`, `/api/models/detect`,
  `/api/models/sources/{id}/rescan`, `/api/models/scans/{id}` and
  `/api/models/scans/{id}/cancel` (read-only extra-source management and scans),
  `POST /api/models/open` (reveal the configured models root or a known model
  folder), `POST /api/models/operations`, and the setup/model operation status
  and control routes under `/api/setup/llm/operations` and
  `/api/models/operations`.
- Jobs: `POST /api/jobs`, `GET /api/jobs`, `GET /api/jobs/{id}/neighbors`
  (full-history adjacent results for the Result view),
  `GET /api/jobs/{id}/events` (SSE),
  `POST /api/jobs/{id}/{cancel|retry|revise|upscale}`, `DELETE /api/jobs/{id}`,
  `POST /api/jobs/{id}/favorite` (`{"favorite": true|false}` for the job-level
  favorite shared with the gallery). `GET /api/gallery?favorites=true` filters
  the gallery and `POST /api/gallery/bulk` accepts `favorite`/`unfavorite`.
- Studio: `GET /api/studio/templates`, `GET /api/studio/palettes`,
  `GET /api/studio/palettes/measure`, `GET|POST /api/studio/projects`,
  `GET|PATCH|DELETE /api/studio/projects/{id}`,
  `POST /api/studio/projects/{id}/{draft|lock|unlock|items|batch|batch-pause|stitch|export}`,
  `POST /api/studio/projects/{id}/items/{item_id}/{generate|accept|retry|revise|recipe|extract}`,
  `POST /api/studio/projects/{id}/assets` (an extraction `job_id` files the cut-out
  into Cast and is idempotent),
  `POST|DELETE /api/studio/projects/{id}/assets/{asset_id}`,
  `POST /api/studio/projects/{id}/pins` and
  `DELETE /api/studio/projects/{id}/pins/{upload_id}`,
  `POST /api/studio/import-sessions`. `GET /studio-samples/<path>` exists only
  when optional runtime sample media is present. Legacy `GET /api/sessions` and
  `POST /api/sessions/{name}/stitch` still serve old tags.
- Inputs/prompts: `POST /api/uploads`, `POST /api/prompt/enhance` (uses the shared
  assistant provider; `engine` reports its provider id),
  `POST /api/intake`.
- Stack: `GET /api/stack`, `POST /api/stack` (`start|stop|restart|free`).
- App: `POST /api/restart` (restart Kiyora on the same port; `force` interrupts
  active jobs), `POST /api/stop` (stop Kiyora and show the stopped notice; `force`
  interrupts active jobs).
- Kira: `GET /api/chat/status` (includes `sandbox` and job suggestions),
  `GET /api/chat/suggestions`, `POST /api/chat` (accepts
  `admin` and `workspace`), `POST /api/chat/action` (typed stack and Studio tools; `GET /api/chat/action/tools`; token
  in `X-Kiyora-Chat-Token`), `POST /api/chat/mode`, `GET /api/chat/models`,
  `POST /api/chat/cancel`.

## UI map (`templates/index.html`, `static/app.js`)

- Header: `#brand-home`, the `#btn-cmdk` command bar (opens `#cmdk`, with
  `#cmdk-input` and `#cmdk-list`; ⌘K / Ctrl+K), `#view-switch` with
  `#view-create-btn` / `#view-studio-btn` (follows `?view=`), the read-only
  `#kiyora-status` pill (`#kiyora-dot`, `#kiyora-label`; Ready / Generating /
  Starting / Partial / Offline / Error), and the icon buttons `#btn-chat` (Kira),
  `#btn-theme`, `#btn-docs` and `#btn-settings`, plus `#btn-setup-repair` (hidden
  until `/api/setup/repair` detects incomplete setup or fixable issues; opens
  `#setup-repair-modal` with `#setup-repair-issues`, `#setup-repair-actions`,
  `#setup-repair-result`, `#setup-repair-error`, `#btn-cancel-setup-repair`,
  `#btn-refresh-setup-repair` and `#btn-run-setup-repair`; service readiness
  polls `/api/stack` and the result box shows each started service as
  starting/ready, closing once the refreshed plan is complete. Failed plan
  refreshes hide stale actions and offer Retry refresh. There is no Local / Paid scope
  switch: a Paid profile shows a gold coin chip and Generate carries its
  estimate; `state.mode` and `?mode=` follow the selected profile. At 700 px and
  below the nav moves to the bottom bar `#phone-tabs` (Create, Studio, History,
  Kira).
- Create is three panes in `#view-create`. The **Composer** (left) holds
  `#profile` (local profiles are filtered to those supported by the active
  engine; `#engine-profile-note` explains why ComfyUI-only profiles are hidden),
  the recipe line (`#recipe-line`, `#recipe-active`, `#recipe-style-preview`,
  `#btn-recipes-tab`), `#prompt` with `#btn-enhance`, the reference dropzone,
  preset chips, the collapsible Advanced group (`#negative`, `#lora-mode`,
  `#param-<field>` inputs and notifiers) and `#btn-generate`. Paid profiles put
  model filenames behind `#weights-mode` (Default / Custom, built in
  `static/app.js`); `#weights-inputs` holds the inputs and Default sends no
  overrides. When the selected profile's models are missing, `#profile-warnings`
  renders a structured **Missing models** warning with exact filenames and
  **Copy required filenames**, **Open models folder**, **Reload profiles** and
  **Ask Kira** actions.
- Result (centre, `#monitor`): the state chip `#monitor-job-status`,
  `#monitor-profile`, `#result-recipe-badge`, `#result-empty`, `#result-media`,
  `#result-error`, `#result-count` (n / N), `#result-actions`,  `#btn-result-prev`/`#btn-result-next` (left/right arrows: left toward latest, right toward past across all results independently of History pagination; Left/Right keys work while the Result view is active) and the icon group
  `#result-icon-group` with `#btn-download`, `#btn-favorite`,
  `#btn-open-folder`, `#btn-delete` and `#btn-retry`, the `#result-zoom` controls (`#btn-result-zoom-out`,
  `#btn-result-zoom-reset`, `#btn-result-zoom-in`) and drag-to-pan on `#monitor`,
  plus `#btn-use-input`, `#btn-upscale-2`,
  `#btn-compare-parent`, `#btn-compare-reference`, `#btn-cancel`,
  `#btn-describe-prompt`, `#btn-save-result-recipe`, `#btn-stop-decode`
  (under the output). The status bar `#create-status-bar` spans the full width of
  Create below all three panes and holds
  `#metrics-resources` (GPU / VRAM / RAM meters), `#statusbar-stats` and
  `#btn-free-memory`.
  **Details** has `#btn-reuse`, the prompt box + `#btn-copy-prompt`, and
  `#result-negative-text` + `#btn-copy-negative`. **Revise** is the folded
  `#revise-block` with `#revise-profile`, `#revise-input`, `#revise-refs`,
  `#btn-add-revise-ref`, `#revise-compare` and `#btn-revise-submit`.
- Compare modal/tray: `#compare-modal`, overlay/side-by-side/difference modes,
  zoom icons/percentage (`#btn-compare-zoom-out`, `#btn-compare-zoom-in`,
  `#btn-compare-zoom-reset`) and drag-to-pan on the zoomed stage, slots A and B,
  metadata diff; compare items can be results or references.
- Right pane, tabs `#create-tab-history`, `#create-tab-metrics` and
  `#create-tab-recipes` with panels `#create-panel-history`,
  `#create-panel-metrics` and `#create-panel-recipes`.
  - History: **Up** / **Down** arrows browse results while focus is in
    `#create-panel-history`; `#history-list`, `#history-pager`, `#history-page`,
    `#history-page-size` (5, 10, 15 or 20 per page), `#btn-history-first`,
    `#btn-history-prev`, `#btn-history-next`, `#btn-refresh`,
    `#btn-see-all` (in `#history-bar`, opens `/outputs`).
    `#btn-history-select` starts select mode (`#history-select-bar`,
    `#history-select-all`: `#btn-history-download`, `#btn-history-compare`,
    `#btn-history-delete`, `#btn-history-select-done`). Row action icons
    download, compare and delete/stop each job.
  - Metrics: `#job-status` (clickable last-run chip: status + age / progress;
    failed opens the error log), `#metrics-cards` (today + success rate, avg,
    queue, then P95 in Local or the settled spend in Paid) and
    `#metrics-panel-resources` (live GPU / VRAM / RAM meters, rendered alongside
    `#metrics-resources` from `[data-resource-grid]`); `#btn-metrics-open`
    links to `/metrics`.
  - Recipes: `#recipe-list`, `#btn-save-recipe`, `#btn-import-recipe` and
    `#btn-refresh-recipes`.
- Settings modal `#settings-modal`, tabs `services`, `models`, `assistant` and
  `paid` (`data-settings-tab`; `#btn-save-settings` saves).
  - **Services** holds the inline `#stack-toggle`, `#comfy-svc` (active local
    engine pill, labelled ComfyUI or stable-diffusion.cpp) and `#llm-svc` pills,
    `#btn-restart-kiyora` and red `#btn-stop-kiyora` on the service-status row
    (`#kiyora-stopped` is the full-page stopped notice). `renderStack` and
    `renderKiyoraStatus` follow `state.engine` and the active engine service;
    setup repair's `#setup-repair-engine` shows active/setup/suggested engine and
    the no-default warning, then
    the **Generation** (`#default-enhance`, `#studio-notes`), **Notifications**,
    **Workflows** (`#btn-import-workflow`) and **Policy** (rated-overlay
    consent) sections.
  - **Models**: the local engine card `#engine-setup-card` (`#engine-suggested`,
    `#engine-no-default-warning`, `#engine-cards` with per-engine tooltips,
    verdicts, detected values, reasons, requirement rows and override
    checkboxes; `#engine-probe-select`, `#engine-path`, `#btn-engine-check`,
    `#btn-engine-use`, `#engine-probe-status`, `#engine-probe-error`,
    `#btn-engine-refresh`), then the **Custom models** read-only onboarding card
    (`#custom-models-card`, root `#custom-models-root`, folders
    `#custom-models-folders`, warnings `#custom-models-warnings`, missing
    profiles `#custom-models-missing`, inventory `#custom-models-inventory`,
    near misses `#custom-models-near-misses`, operations
    `#custom-models-operations`, extra source section `#custom-models-sources`
    (`#models-source-list`, `#btn-models-detect`, `#btn-models-source-manual`,
    `#models-detect-candidates`, `#models-source-manual-form`,
    `#models-source-path`, `#models-source-category`,
    `#models-source-preview`, `#models-source-error`,
    `#btn-models-source-preview`, `#btn-models-source-save`,
    `#models-source-scan-status`, `#btn-models-scan-cancel`) and full inventory
    progress/pager (`#models-inventory-progress`, `#models-inventory-pager`)
    with **Copy path**
    (`#btn-custom-models-copy`), **Open folder**
    (`#btn-custom-models-open`), **Reload profiles**
    (`#btn-custom-models-reload`), **Read model guide**
    (`#btn-custom-models-guide`), **Review workflow import**
    (`#btn-custom-models-import`) and **Refresh inventory**
    (`#btn-custom-models-refresh`); then the Model Manager with fit labels,
    downloads, verify and repair (`#btn-refresh-models`).
  - **Assistant**: `#assistant-provider`, `#assistant-model` (with
    `#assistant-model-options` datalist), `#assistant-endpoint`,
    `#assistant-api-key-env`, `#btn-test-assistant`, `#assistant-status`,
    `#assistant-capabilities`, `#assistant-model-source` (OpenCode catalog vs
    built-in fallback) and `#enhance-engine` (stored metadata only; the provider
    decides Enhance).
  - **Paid** (global) holds `#paid-backend-list` (per-backend dot, URL, flags and
    a **Test** button), `#paid-confirm` and `#paid-ledger` (last five rows).
  Paths and inbound intake live in the Docs modal.
- Docs modal: `#docs-modal`, tabs `guide` (README) and `paths`; `#btn-docs` in the
  header; `#btn-see-all` in History opens the `/outputs` gallery. The gallery has
  `#outputs-tab-all` / `#outputs-tab-favorites` tabs (the selected tab uses
  `?favorites=1`), a star inline with each card title (`data-favorite`), and
  `#outputs-bulk-favorite` / `#outputs-bulk-unfavorite` bulk actions.
- Studio view: `#view-studio` (the Create view is `#view-create`), with
  `#studio-project-name`, `#studio-project-list` (Image and Video groups; each
  project tile carries rename, refresh and delete icon buttons),
  `#studio-new-project` (New Project; the starter templates live only in its
  Template select), `#studio-project-modal` with
  `#studio-project-media` (Image/Video), the filtered flat
  `#studio-project-template` (the generic Image and Video starters) and its `#studio-template-samples` strip,
  `#studio-brief` (project `Description` and `Pinned references` with
  `#studio-add-pin` and `#studio-pin-list`, and `#studio-palette` for the
  project palette), `#studio-anchor`, `#studio-stage`,
  `#studio-board` (item cards plus the dashed `#studio-add-item` card),
  `#studio-inspector-body` (label first, then collapsible Draft, Cast,
  Parameters, References and Takes; every finished take has Accept, To cast,
  Compare, Lock this and Pin, with Save/Delete icons on the active take;
  `#studio-item-palette` / `#studio-item-palette-mode` set a scene override and
  graded takes offer a Graded/Original toggle),
  `#studio-draft` (`#studio-draft-prompt`, `#studio-draft-profile`,
  `#studio-draft-count`, `#studio-continue-mode`, `#btn-studio-draft`),
  `#studio-cast` / `#studio-cast-list` (project cast manager,
  `#studio-cast-new`, plus the item's `#studio-item-cast-slot`), `.studio-extract`
  in the Area section (`input.studio-extract-target`, `[data-studio-extract]`,
  `.studio-extract-status` with `[data-studio-extract-file]` for Retry; cast rows
  show `.studio-cast-thumb` and `fileStudioExtractions()` files finished cuts on
  open/refresh), `#studio-batch`
  (`#studio-batch-prompts`, `#btn-studio-batch-add`,
  `#btn-studio-batch-generate`), `#studio-item-params` (profile fields and preset
  axes), `#studio-item-recipe` (`#studio-item-recipe-select`,
  `#btn-studio-apply-recipe`), `#studio-item-refs` (reference checkboxes),
  `#studio-item-cast` (cast checkboxes), `#studio-edit-batch`
  (`#studio-edit-profile` stored on new items), `#btn-studio-batch-pause`
  (Pause/Resume pending Batch Edit takes), `#studio-strip`, `#studio-export` (`#studio-stitch`,
  `#studio-stitch-link`, `#studio-stitch-note`, `#studio-export-sheet`,
  `#studio-export-zip`, `#studio-export-mp4`, `#studio-export-link`) and
  `#studio-unlock`. The legacy-session tray and its import controls are gone.
- Cast modal: `#studio-cast-modal` (`#studio-cast-form`, `#studio-cast-name`,
  `#studio-cast-role`, `#studio-cast-prompt`, `#studio-cast-negative`,
  `#studio-cast-delete`) saves a take, the anchor or a prompt-only member and
  edits it later.
- Recipe modals: `#recipe-form-modal` (`#recipe-prompt`, `#recipe-style`,
  `#recipe-style-negative`), `#recipe-import-modal` and `#recipe-view-modal`,
  opened from the Create Recipes tab; recipe rows label by name without showing
  the saved Starter prompt, and `#recipe-style-preview` shows the active Style.
- Kira drawer: `#chat-drawer`, `#chat-log`, `#chat-input`, `#chat-admin`,
  `#chat-workspace`, `#chat-workspace-wrap`, `#chat-model` (populated from
  OpenCode's live catalog, built-in fallback on failure), `#chat-context`
  (amber at 60%, red at 85%) inside `#chat-context-view`, whose hover/focus
  reveals `#btn-chat-compact`; `#chat-suggest` is rendered context-aware (max 3,
  horizontal scroll) by `renderChatSuggestions` from
  `GET /api/chat/suggestions` (latest failure, persisted `rerun_streak`) plus
  live service health; `#btn-chat-send`,
  `#btn-chat-stop`, `#btn-chat-clear`, `#btn-chat-screen`, `#btn-chat-attach`,
  `#chat-file`, `#chat-attach-name`; fenced replies render `.chat-code` with a
  `.chat-copy` button that copies the exact text. Assistant replies sit in a
  `.chat-msg-row` with Kira's mark cloned from `#kira-mark-template`.
- Kira caution: `chatCaution()` (context at 85 % or more, or the stored model
  unavailable) makes `updateChatIndicator()` add `chat-caution` to `#btn-chat`,
  fill `#chat-caution-tip` (hover/focus tooltip) and show `#chat-caution` with
  `#btn-chat-caution-compact` at the top of the drawer. `selectChatModel()`
  clears the model caution; `closeChat()` records it in
  `state.chat.dismissedFallback` so status refreshes do not raise it again.
- Header emblem: `templates/_brand_mark.html`; `kickBrandProgress()` in
  `static/app.js` sets `mk-busy` / `mk-wait` / `mk-final` / `mk-fail` and
  `--mk-p` on `#brand-home .mk` and calls `KiyoraTabIcon.setProgress()`;
  `brandGlint()` also calls `KiyoraTabIcon.glint()`. `playBrandIntro()` runs the
  once-per-session intro. Spec: "Motion and effects" in `docs/brand/README.md`
  (checkout only).

Panels are toggled by adding/removing `hidden`; Create and Studio are full-page
views (`#view-create`, `#view-studio`), and `#settings-modal`,
`#docs-modal`, `#compare-modal`, `#setup-repair-modal`, `#recipe-form-modal`,
`#recipe-import-modal` and `#studio-project-modal` are the `.modal` elements.

### Deep links

All are plain URLs on the Kiyora root; they open the matching panel or result on
load and the address bar stays in sync as panels open:

- `/?mode=paid` — prefer Paid profiles when the page loads (Local is the default).
- `/?mode=paid&job=<job_id>` — open a job; its mode follows the backend it ran on.

- `/?panel=settings` — Settings; add `&tab=services|models|assistant|paid` (legacy `content`, `notifications`, `workflows` and `policy` map into Services)
  to scroll to that section.
- `/?view=studio&project=<id>` — open a Studio project (omit `project` to open
  the most recent one). `&item=<id>` selects an item.
- `/?panel=studio&tab=recipes` — opens the Create Recipes tab (legacy link).
- `/?job=<job_id>` — load that job in the Result panel and watch it if running.
- `/?chat=1` — open the Assistant drawer.
- `/?chat=1&ask=<text>` — open the Assistant drawer with the text prefilled in
  `#chat-input` without sending it.

Prefer these over describing a click path in answers.

## Data layout

- `data/inputs/` uploads; `data/outputs/<job_id>/` results, or
  `data/outputs/<project-slug>-<job-id>/` for Studio jobs.
- `data/thumbnails/`; `data/logs/app.log`, `data/logs/events.jsonl`.
- `data/chat/catalog.json` generated profile/LoRA/recipe catalogue plus Studio
  templates, recent projects and a bounded `models` inventory block;
  `data/chat/ui-state.json` live snapshot
  (browser open panel/tab, visible `elements`, the open project under
  `studio`, and a smaller `models` inventory block); `data/chat/screens/` images.
- `data/logs/errors/` error artifacts; `data/kiyora.db` SQLite (WAL).
- Managed stable-diffusion.cpp runtime under `<data>/stable-diffusion-cpp/`;
  API key at `KIYORA_SDCPP_API_KEY_FILE`; service log
  `<state>/services/stable-diffusion.log`.

## Profiles

Image: `sdxl_fast` (SDXL Fast), `sdxl_photo` (SDXL Juggernaut),
`flux3_klein`. Edit:
`sdxl_edit` (SDXL img2img), `flux3_edit`, `vace_edit_paid`. Video:
`wan_t2v`, `wan_i2v`,
`wan_t2v_paid`, `wan_i2v_paid`, `wan_t2v_paid_fast`, `wan_i2v_paid_fast`,
`vace_edit`. Utility:
`remove_bg`, `upscale`. Profiles opt into stable-diffusion.cpp with
`workflows/<id>/stable_diffusion_cpp.json` (mode, model slots, engine
`requires_models`, field mapping, input, LoRA support and defaults). Without a
sidecar a profile is ComfyUI-only except the engine-independent `remove_bg`
utility; shipped sidecars cover `sdxl_fast`, `sdxl_photo`, `sdxl_edit`,
`flux3_klein`, `flux3_edit`, `wan_t2v`, `wan_i2v` and `vace_edit`.
`sdxl_inpaint`, `upscale` and Paid profiles stay ComfyUI-only. A profile is
available when every path in its active engine's requirements exists under
`KIYORA_MODELS_DIR` (`/mnt/ai`) or an approved read-only source visible to the
active local renderer. The model
inventory is read-only: ComfyUI-reported folders are display context and never
become write targets, and near-misses only suggest file moves or symlinks. Paid
profiles omit `requires_models` because the remote host owns its model files. The Paid
Wan profiles run the A14B high/low-noise pair and split
steps across two samplers, with `lora_base` listed for both models so the LoRA
chain lands on each sampler; the `_fast` pair bakes the 4-step LightX2V LoRA
pair into the graph. `vace_edit_paid` is the 14B VACE edit profile and the
Paid video revise default. `backends.json` may carry a `paid-local` standard
stand-in for testing the Paid scope against this machine. `paid-gpu` is a
disabled remote stub and `docs/guides/paid-backend.md` is the setup guide.

## Where to change what

- **Add/alter a profile:** `workflows/<id>/manifest.json` + `workflow.json`;
  no Python change. Add `stable_diffusion_cpp.json` for stable-diffusion.cpp
  support. Reload with `POST /api/profiles/reload`.
- **Change engine requirements/selection:** `app/engine_setup.py`; discovery and
  probe safety in `app/engine_discovery.py`; runtime assets/install/preflight in
  `app/engines/stable_diffusion_cpp_runtime.py`; native client/mapping in
  `app/engines/stable_diffusion_cpp.py`; API/UI wiring in `app/main.py`,
  `static/app.js` and `templates/index.html` (engine card, Services engine pill).
- **Change presets:** `app/presets.py`; dimensions preview via
  `POST /api/profiles/{id}/resolve`.
- **Change model inventory/onboarding:** `app/model_inventory.py`,
  `app/model_sources.py`, the `/api/models/*` routes in `app/main.py`, the
  four model tools in `app/agent_tools.py`, and `docs/guides/custom-models.md`.
- **Change model-source detection or availability:** `app/model_sources.py`,
  `app/config.py` (`KIYORA_MODEL_PATHS`), renderer evidence calls in
  `app/main.py` / `app/jobs.py`, and read-only write precedence in
  `app/comfy_runtime.py`.
- **Add an API route:** `app/main.py`; reuse `event()` logging and the
  `HTTPException`/`WorkflowError` handlers.
- **Change job behaviour:** `app/jobs.py` (`JobManager` worker, ComfyUI polling).
- **Change Studio:** `app/studio.py` (projects, items, resolution),
  `app/exports.py` (sheet, zip, slideshow), `static/studio.js` (rail, board,
  inspector, batch, exports), `studio/templates/*.json`, and the
  `/api/studio/*` routes in `app/main.py`.
- **Change Kira:** `app/chat.py`, `app/sandbox.py`, `app/actions.py`,
  `.opencode/agents/kira-*.md`, `.opencode/skills/<id>/SKILL.md`,
  `.opencode/plugins/kiyora/`, `.opencode/opencode.json`, and this map.
- **Change the stack tools:** `.opencode/plugins/kiyora/index.ts` (tool schemas)
  and `POST /api/chat/action` in `app/main.py` (allowed ops and execution).
- **Change landing:** `app/kira_cli.py` and the `kiyora kira` case in the
  user-level `kiyora` script.
- **Change Enhance:** the shared provider path (`_assistant_selection` and
  `prompt_enhance` in `app/main.py`, `ProviderResolver` in
  `app/assistant_providers.py`); the OpenCode rewrite uses `kira-prompt` through
  `ChatManager.rewrite_prompt`. `prompt_enhance_engine` is stored metadata only.
- **Change UI behaviour:** `static/app.js` (`bind()` wires handlers) and
  `static/app.css`; markup in `templates/index.html`.

## Invariants to respect

- Single GPU job at a time (RTX 4060 8 GB). Never move models off `/mnt/ai`.
- **Local engines:** default suggestion follows `app/engine_setup.py`: ComfyUI
  when it qualifies, stable-diffusion.cpp when ComfyUI does not qualify and the
  native engine/starter does, otherwise no default plus the explicit warning.
  ComfyUI-only features stay on ComfyUI: node graphs, custom nodes, workflow
  import, `sdxl_inpaint`, `upscale` and Paid/remote backends. Automatic engine
  discovery is file-only; `POST /api/engines/probe` requires `confirmed: true`,
  rejects cross-origin requests, is refused on non-loopback binds without
  `KIYORA_UI_TOKEN`, and is never a Kira or MCP tool. Adopted engine trees and
  model roots are read-only; model sources still reuse `model_sources.py`.
- Restarting Kiyora kills in-flight jobs and marks them `interrupted`.
- No build step and no frontend frameworks; keep JS/CSS vanilla.
- `data/` is runtime state and is gitignored.
- `.env` and other real-repo files are readable in Admin; the agent is told
  not to print secrets, but that is an instruction, not enforcement.
- Assistant tool calls run under bubblewrap with `--standalone` when bubblewrap is
  available and `KIYORA_CHAT_SANDBOX` is `auto` or `strict`. Guide sees
  only its staged runtime and `data/chat/`; Admin sees the repo read-only;
  Workspace writes only its clone. Without bubblewrap (`auto`) or with `off`, no
  filesystem policy applies. Clones and staged runtimes live outside the
  repo. OpenCode's worktree/repo/snapshot/shell stores are masked under bubblewrap.
- Kira's stack actions are typed tools (`kiyora_status`, `kiyora_doctor`,
  operator-safe `kiyora_logs`, `kiyora_start`, `kiyora_free`, `kiyora_retry`); raw
  service logs remain available only through the host CLI, and `stop`/`restart` stay
  in Settings → Services. Studio/generation tools live in `app/agent_tools.py` (shared
  with `kiyora mcp`) and are listed per turn by `GET /api/chat/action/tools`.
- Model onboarding is read-only: `kiyora_models_status`,
  `kiyora_model_requirements`, `kiyora_find_model_file` and
  `kiyora_reload_profiles` never download, move, link, delete or write model
  files. `kiyora_reload_profiles` is marked as a write so MCP read-only mode
  hides it.
