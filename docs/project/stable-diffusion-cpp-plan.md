# stable-diffusion.cpp local engine — evaluation and implementation plan

Status: **draft for review; nothing implemented.** This document evaluates
stable-diffusion.cpp as a lighter local rendering engine for Kiyora and defines
the implementation plan. It does not change the current ComfyUI-only runtime.

Last updated: 2026-12-23

## Recommendation

**Adopt stable-diffusion.cpp as an optional local engine alongside ComfyUI.**

It is a good fit for the lower-spec gap found during the 1.0.1 live smoke test:
that host had about 7.8 GiB RAM, below ComfyUI's 12 GiB minimum, and SDXL
generation was killed by the OOM killer after the Python process reached about
7.2 GB anonymous RSS. The CUDA 12 wheel issue was fixed separately; the memory
baseline is a different problem. ComfyUI still carries Python and PyTorch before
a model is loaded, while stable-diffusion.cpp is a small native binary with
quantization, CPU/Metal/Vulkan backends and explicit weight offload controls.

The recommendation is conditional on a short qualification spike (Phase 0)
because stable-diffusion.cpp is not a drop-in ComfyUI replacement:

- Kiyora must add an **engine adapter**; ComfyUI graphs and custom nodes do not
  run on stable-diffusion.cpp.
- Upstream publishes rolling `master-*` binaries and says its CLI/API can
  change. Kiyora must pin an exact commit and asset checksums and verify its
  capability contract.
- Model files, sampling and output are not automatically identical to the
  ComfyUI profiles. Parity must be proven profile by profile.
- Do not accept arbitrary diffusion frontends or arbitrary scripts. Support
  only engines whose contracts Kiyora implements and tests.

When ComfyUI qualifies, ComfyUI remains the default suggestion and the user may
choose stable-diffusion.cpp instead. When ComfyUI does not qualify and
stable-diffusion.cpp does, stable-diffusion.cpp is the default suggestion at
setup. When neither qualifies or hardware detection is unreliable, no option is
pre-selected and an explicit warning is shown.

## Evaluation

Upstream facts below were checked on 2026-12-23 against the stable-diffusion.cpp
repository and its latest rolling release. They are inputs to the plan, not
Kiyora qualification results; no live generation was run for this document.

### What it provides

| Area | stable-diffusion.cpp | Relevance to Kiyora |
|---|---|---|
| Runtime | Pure C/C++ on ggml, one small `sd-server`/`sd-cli` binary; MIT licensed | Tiny install footprint compared with a Python + PyTorch runtime; no Python venv or CUDA wheel matrix |
| Backends | CPU, CUDA, Vulkan, Metal, ROCm, OpenCL, SYCL | CPU fallback for low-end hosts; Vulkan on Linux/Windows GPUs; Metal on Apple Silicon |
| Model families | SD 1.x/2.x, SDXL, SD3/3.5, FLUX.1/2/3 Klein, Wan 2.1/2.2 and VACE, Qwen Image/Edit, LoRAs, embeddings, upscalers | Covers Kiyora's main image, edit and local video profile families in principle |
| Formats | Safetensors, ckpt/pth/pt, GGUF; load-time or offline conversion/quantization | Can reuse some ComfyUI-layout files; GGUF quantized checkpoints lower RAM/VRAM |
| Generation modes | Text-to-image, img2img/mask, reference-image editing, video, LoRA lists, structured params | Maps to Kiyora's image, edit, video and LoRA features |
| Memory controls | `--offload-to-cpu`, `--params-backend` CPU/disk, auto-fit/segmented compute, `--max-vram`, `--max-ram`, VAE tiling, flash attention, idle weight TTL | Directly addresses low RAM and low VRAM hosts |
| Server API | Native async `/sdcpp/v1` (`img_gen`, `vid_gen`, jobs, cancel, capabilities, recipes, model files), plus A1111/OpenAI compatibility APIs | Use the native async API; it exposes progress, cancellation, structured LoRAs and model selection |
| Platforms | Prebuilt archives currently published for Linux x86_64 (CPU, Vulkan, ROCm), Windows x64 (CPU, CUDA 12, Vulkan, ROCm) and macOS arm64; source builds elsewhere | Adds a practical Apple Silicon path and a Linux/WSL low-spec path without PyTorch |

At the checked release, archive sizes were roughly 20–49 MB for the Linux CPU,
Linux Vulkan and macOS arm64 builds (about 450 MB for the Windows CUDA archive).
That is a qualitative difference from ComfyUI's multi-GB Python/torch runtime.

### Gaps and risks

| Gap or risk | Impact | Mitigation in this plan |
|---|---|---|
| No ComfyUI node-graph API, custom nodes or workflow import | ComfyUI-only profiles cannot run; imported Comfy workflows stay Comfy-only | Curated declarative profile mappings only; retain ComfyUI for workflows, `sdxl_inpaint` and Paid remote backends |
| Rolling releases and explicitly unstable API/options | A future build or upstream rename can break requests | Pin exact revision and every archive/model digest; add capability negotiation and contract fixtures; upgrade deliberately |
| Different sampling/precision/weights from ComfyUI | Similar, not identical, results; LoRA and checkpoint files may not match Comfy-specific variants | Per-profile engine files and model requirements; compare live outputs; prefer `--rng cpu` where Comfy-compatible RNG is wanted; document differences |
| Model component expectations differ (for example FLUX.3 Klein's text encoder and VAE files, Wan UMT5, int8/FP8 variants) | Existing `requires_models` may not prove stable-diffusion.cpp compatibility | Add engine-specific model lists/artifacts and validate every shipped mapping before enabling it |
| Linux CUDA archive was not published in the checked release; Linux builds are named for Ubuntu 24.04 | CUDA toolkit is not required for Vulkan, but glibc may matter on older distros; no managed Linux CUDA asset today | Managed Linux uses Vulkan when usable, otherwise CPU; adopt an existing CUDA binary where supplied; check glibc/asset compatibility in Phase 0 and add CUDA only when a pinned asset exists |
| No live preview WebSocket parity and no ComfyUI-style `/free` endpoint | Lower preview fidelity; freeing memory has a different mechanism | Poll native progress/stages; optional preview requests later; use `--weight-residency-ttl` and stop/restart for owned services |
| Upstream project is moving quickly | Long-term maintenance risk | Treat the adapter as a small, versioned contract; keep all upstream-specific mapping in one module; pin and test updates |
| Not a remote backend | Remote/Paid parallelism does not apply | Local only in this plan; Paid and remote backends stay ComfyUI |

### Alternatives considered

- **Keep ComfyUI with more low-VRAM options:** useful in general, but it does
  not remove Python/PyTorch's RAM floor, the CUDA-wheel/runtime matrix or the
  Apple Silicon unified-memory barrier.
- **Automatic1111, Forge, Fooocus, SD.Next:** larger Python stacks, different
  APIs and more UI/workflow assumptions; worse for low-end hardware and no
  simpler integration contract.
- **Other single-binary engines:** stable-diffusion.cpp has the broadest overlap
  with Kiyora's current SDXL/FLUX/Wan profile families, has quantized GGUF
  support, an async HTTP API, and prebuilt CPU/Vulkan/Metal paths. It is the
  right first non-ComfyUI engine.

## Architecture

### Relationship to PR #16 (read-only model sources)

PR #16 (`feat/model-sources`, merge commit `d2e15a5`) is merged into `develop`
and is included in this branch. It implements the model-source layer earlier
drafts of this plan left as separate scope, including the follow-up
stabilization and full-listing fixes (`c22520a`, `f277d16`). The engine work
builds on the merged code rather than duplicating or forking it; the main
overlap hotspots are `app/model_sources.py`, `app/model_inventory.py`,
`app/workflows.py`, `app/jobs.py`, `app/main.py`, `static/app.js` and
`templates/index.html`.

What PR #16 already provides to reuse:

- **One writable root, read-only sources:** `KIYORA_MODEL_PATHS` /
  `[models].paths` and UI-managed `<data>/model_sources.json` through
  `app/model_sources.py`. `KIYORA_MODELS_DIR` remains the only write target;
  extra sources are read-only, overlap-checked by resolved path and never
  modified.
- **Renderer evidence and requirement resolution:** bounded `/internal/folder_paths`
  evidence, effective search-order matching, duplicate shadowing and unresolved
  shadow risk, plus `ok` / `unavailable` / `unsupported` states. Extra sources
  count for profile availability only when the actual job renderer reports the
  category folder and the requirement is the effective match. An earlier
  unapproved folder is checked point-wise with `contains_model_file` and only
  causes unresolved shadow risk when it contains the requested file or cannot
  be checked; missing files are skipped. Unknown, unavailable or unsupported
  renderers fall back to primary-root checks, and `check_models: false` keeps
  its bypass.
- **Admission wiring:** renderer-scoped checks in `/api/profiles` (`?backend=`),
  profile reload, editor preflight, Studio job/preflight, the `JobManager`
  worker and Telegram intake, plus `Profile.missing_models` delegating to
  `model_sources.missing_for_requirements`. Chat catalogue and live UI snapshots
  also carry renderer context (`_renderer_evidence_sync`, `_chat_models_block`,
  `_write_chat_catalog`, `_live_ui_state`).
- **Detection and inventory patterns:** bounded candidate detection from the
  active local renderer and fixed common paths (ignoring non-model categories
  and missing reported folders), manual source preview with slow-mount
  confirmation, and complete paginated/cancellable inventory scans with bounded
  scan retention, source/shadow/visibility metadata, folder metadata merged
  into full listings, and a Settings → Models source UI and scan pager. Full
  listings omit the bounded-snapshot truncation warning.
- **Write guards:** `comfy_runtime` rejects write destinations that overlap a
  read-only source, including adopted roots and symlink aliases.

What the engine plan must add or account for:

- **Engine-neutral evidence:** PR #16 fetches evidence through the ComfyUI
  `Backend` client. stable-diffusion.cpp is not a ComfyUI backend, so the
  engine adapter must supply equivalent evidence for the active job engine.
  For an owned process, Kiyora knows the resolved `--model-dir` paths and
  launch order; for a running or adopted `sd-server`, use only what a verified
  `/sdcpp/v1` capability/model-files contract proves. If the server cannot
  prove its search roots or effective match, report `unavailable`/`unsupported`
  and let extra sources not count, exactly as PR #16 does for ComfyUI. Keep
  the same resolution reasons and `renderer_context` semantics instead of
  adding a second availability path.
- **Admission seams:** route engine evidence through the same call sites PR #16
  wired (profiles, reload, editor, Studio, worker, Telegram, chat catalogue and
  live UI snapshots) and through `JobManager` dispatch. Add the selected engine
  to the context without breaking `?backend=` or the existing response fields;
  preserve `check_models: false` and primary-root behavior. Chat snapshot sync
  helpers must not fall back to ComfyUI evidence when stable-diffusion.cpp is
  active.
- **Model categories and requirements:** PR #16's standard folder categories
  and root probing are ComfyUI-shaped. Phase 0 must map stable-diffusion.cpp
  component slots and file layouts (including extra slots such as an `--llm`
  text encoder) to the shared source categories or document engine-specific
  mappings. `requires_models`, missing-filename messages and near misses stay
  engine-specific and feed the same resolver pipeline.
- **Detection stays separate but shares safety rules:** `/api/models/detect`
  finds model folders; `/api/engines/probe` and engine discovery find
  binaries/install trees. They should share resolved-path checks, the
  slow-mount policy (`/mnt/c`, `/mnt/d`, `/mnt/e`: never automatic, explicit
  confirmation before manual probing) and bounded candidate lists, but not
  overload one endpoint or merge one UI section. Reuse existing ComfyUI
  runtime detection/adoption rather than adding a second ComfyUI detector.
- **Adopted engines do not auto-approve or edit model folders:** an adopted
  stable-diffusion.cpp installation and its model directories remain external.
  Offer its model folders as detection candidates for explicit read-only
  approval unless they are inside `KIYORA_MODELS_DIR`; never write to or edit
  the adopted tree. For a Kiyora-owned `sd-server`, pass the primary root plus
  approved sources that should be visible and restart/record the plan; an
  external server must be reconfigured by the user.
- **Writes and symlinks:** model downloads, starter installs and repair target
  only `KIYORA_MODELS_DIR`; reuse PR #16's overlap guard for engine model
  destinations and never register Kiyora state/runtime directories as model
  sources. Keep PR #16's symlink policy (primary root may use intentional
  symlinks; extra sources may not escape their root) and add the
  stable-diffusion.cpp preflight for its own escaping-symlink rejection,
  passing resolved roots or blocking with a clear explanation.
- **UI reuse:** extend the existing Settings → Models source list, visibility
  badges, missing-model reasons and paged inventory with engine-specific
  availability and artifact labels instead of adding a parallel source panel.
  Engine selection cards and engine discovery remain separate setup controls.
- **Merged follow-up details:** use the merged bounded scan behavior (at most
  two retained scans, cancellation of a superseded running scan, merged
  full-listing folders/warnings, and point-wise shadow checks) and extend it for
  engine metadata rather than reintroducing the earlier unbounded or unmerged
  behavior.

### Engine abstraction

Keep `app/backends.py` for ComfyUI endpoints, including remote/Paid backends.
Add a separate **local engine** layer so a job selects both an engine and a
backend, while Paid jobs remain ComfyUI-only.

Proposed modules:

- `app/engines/base.py` — `Engine` protocol and shared result/request types:
  capabilities, health/status, plan/install/adopt, profile availability,
  request building, submit, progress/stream, cancel, fetch outputs and free
  memory.
- `app/engines/comfyui.py` — wraps the existing ComfyUI submit/monitor/save
  path; behavior and API compatibility are preserved.
- `app/engines/stable_diffusion_cpp.py` — client for the native
  `/sdcpp/v1` API, request mapper for manifests/fields/presets/LoRAs, polling
  and cancellation, base64 media decoding and output writing.
- `app/engines/stable_diffusion_cpp_runtime.py` — pinned runtime specification,
  archive download/checksum/install, staging/atomic replace, ownership marker,
  adopted binary/directory handling, launch arguments, preflight and repair.
- `app/engine_setup.py` — engine requirements, fit verdicts and default-engine
  policy used by CLI, API, setup repair and UI.
- `app/engine_discovery.py` — bounded auto-detection and manual path validation.

Engine identifiers are `comfyui` and `stable_diffusion_cpp`. Profiles, jobs,
metrics, API payloads and logs record the engine explicitly. A job's `mode`
continues to follow the backend it ran on; local engine jobs are `local`.

Supporting changes:

- **Stack and health:** add a `stable_diffusion_cpp` service using loopback
  `http://127.0.0.1:8368` (overridable) with health
  `/sdcpp/v1/capabilities`, a log file such as `stable-diffusion.log`, and the
  same ownership/PID rules as other services. Start the active local engine
  from `kiyora up`, Settings, or setup repair. `/api/stack` and `/api/health`
  gain engine-aware fields without breaking existing consumers. Header status
  and service labels follow the active engine.
- **Config:** add engine selection and endpoint/binary overrides, for example
  `KIYORA_ENGINE=auto|comfyui|stable_diffusion_cpp`, `KIYORA_SDCPP_URL`,
  `KIYORA_SDCPP_COMMAND`/`KIYORA_SDCPP_BINARY`, with matching TOML sections.
  Preserve all existing `KIYORA_COMFY_*` settings. Store the user's selected
  engine and adopted path in SQLite settings without secrets; config/env
  overrides win. Keep PR #16's `KIYORA_MODEL_PATHS` / `[models].paths` and
  source store unchanged.
- **Queue and jobs:** add an `engine` column to jobs (defaulting old rows to
  `comfyui`, with a migration). `JobManager` keeps one global GPU job at a
  time and dispatches after provenance/preparation to the engine adapter.
  Shared behavior stays in `JobManager`: queue limits, cancellation, restart
  recovery (`interrupted`), uploads, Studio, notifications, webhooks, errors,
  metrics, history and output naming. Switching local engines frees the previous
  engine's resident weights best-effort before the next job. Route the
  pre-admission engine/model evidence through PR #16's renderer-context seams
  rather than duplicating profile checks.
- **Smoke/readiness:** `kiyora status` and `kiyora doctor` report both engines
  and which is active; `kiyora free` asks the active engine to release memory.
  For stable-diffusion.cpp, use its idle TTL when available and document the
  restart fallback for owned services; never stop an external process that
  Kiyora does not own.
- **Security:** keep the sd-server listener on loopback only, pass an API key
  via a private file in Kiyora state to owned servers when supported, never
  expose the embedded sd-server Web UI as a Kiyora feature, and treat the
  binary as a user-supplied executable only after explicit path validation.
  Do not add remote sd-server support in this plan.

### Profiles and model contract

A profile stays one logical entry in the picker (same id, name, fields,
presets and prompt behavior where the capability matches). Engine support is
explicit; it is never inferred from a Comfy graph.

- Keep `workflows/<id>/manifest.json` and `workflow.json` for ComfyUI.
- Add an optional declarative sidecar, for example
  `workflows/<id>/stable_diffusion_cpp.json`, with:
  - the supported recipe/model slots and per-engine `requires_models`;
  - parameter mappings from shared field keys to native request paths and
    sampling/scheduler defaults (not node ids);
  - input mapping (`init_image`, reference images, video frames) and LoRA
    handling;
  - declared features/capabilities, plus explicit unsupported flags.
- Manifests without a sidecar are ComfyUI-only. Profiles with a sidecar can be
  listed for both engines when both implementations exist. `Profile.missing_models`
  and availability become engine-aware while still resolving through PR #16's
  `model_sources` requirement resolver and engine evidence; `/api/profiles`
  reports `engines` and per-engine availability (preserving the existing
  `?backend=` and renderer payload). The picker shows only profiles supported
  by the active local engine, with a clear note where a profile needs ComfyUI.
- Shared presets and field definitions remain single-sourced. Only the engine
  request builder differs.
- LoRAs use the existing registry and selected weights, converted to structured
  `lora[]` entries for stable-diffusion.cpp. Validate key/architecture
  compatibility per family as with ComfyUI.
- Jobs use `/sdcpp/v1/img_gen` and `/sdcpp/v1/vid_gen` with `model` selection
  from `model-files`/recipes. Images are sent as data URLs or uploaded media;
  results are decoded to normal Kiyora outputs and thumbnails. Video uses the
  server's supported container format and existing stitching/export paths.
- Model directory layout can largely be shared through `KIYORA_MODELS_DIR`
  (`checkpoints/`, `diffusion_models/`, `text_encoders/`, `vae/`, `loras/`)
  and PR #16's approved read-only sources (`KIYORA_MODEL_PATHS`,
  `[models].paths`, `data/model_sources.json`). Use those sources and their
  visibility evidence for stable-diffusion.cpp instead of adding a second
  model-source registry. stable-diffusion.cpp rejects symlinks escaping its
  model roots, while Kiyora permits symlinked model folders in the primary root
  and rejects escaping symlinks in extra sources; launch it with the resolved
  root(s) and add a preflight test. Extra sources satisfy a profile only when
  the active engine's evidence proves the effective search-order match; adopted
  installations and their model folders are never auto-approved or edited.

Initial profile support matrix (to be confirmed live in Phase 0/2):

| Profile | Engine support in this plan |
|---|---|
| `sdxl_fast`, `sdxl_photo`, `sdxl_edit` | Both engines, after validating checkpoints/LoRA and img2img/strength mapping |
| `flux3_klein`, `flux3_edit` | Both engines only if stable-diffusion.cpp accepts the exact model components; otherwise add engine-specific GGUF/safetensors catalog variants or leave ComfyUI-only |
| `wan_t2v`, `wan_i2v`, `vace_edit` | Both engines after validating Wan/VACE recipes, component files and memory profile |
| `remove_bg` | Engine-independent local utility; unchanged |
| `upscale` | ComfyUI-only initially; stable-diffusion.cpp upscaler mapping is a follow-up |
| `sdxl_inpaint` | ComfyUI-only (custom editor graph/nodes) |
| `sdxl_lightning_mac` | Remains the ComfyUI MPS candidate; stable-diffusion.cpp Metal enables normal profiles on Apple Silicon instead |
| Paid video profiles | ComfyUI remote backends only |

**Lower-end starter model.** Add one lighter starter bundle usable by
stable-diffusion.cpp for low-spec hosts, with a pre-quantized GGUF artifact where
licensing and public availability allow. Prefer an SDXL-family quantized
checkpoint so `sdxl_fast`/similar profile semantics stay close, or an SD 1.5
quantized checkpoint as the very-low-memory fallback. Target: no more than about
2–4 GiB download and a comfortable image run on an 8 GiB RAM host; the exact
artifact, license, SHA-256 and profile id are Phase 0 decisions. Extend the
strict catalog schema with optional engine applicability/backend `metal` and
engine+model requirements; existing ComfyUI variants remain unchanged. Model
operations and custom-model inventory become engine-aware on top of PR #16's
source registry, complete paged scans and read-only overlap guards, keeping the
same primary-root-only destination rule.

### Requirements, selection and warnings

Engine requirements are separate from model-variant requirements; both must be
shown and both must pass for a default. ComfyUI keeps the requirements already
computed by `hardware.py` and `comfy_runtime.py` (Linux x86_64 with a supported
CUDA 12 driver; macOS arm64 14+ with MPS; model-specific RAM/VRAM; existing
runtime disk minimum). Do not restate a looser ComfyUI minimum than preflight
already enforces.

Proposed initial stable-diffusion.cpp requirements (provisional; Phase 0
measures and finalizes them before exposing a default):

| Requirement | Proposed minimum | Proposed comfortable target |
|---|---|---|
| OS/architecture | Linux x86_64 (Ubuntu 24.04-compatible asset or verified adopted binary), macOS arm64; native Windows managed install out of scope while Kiyora's managed setup is Linux/macOS | Same |
| GPU/backend | CPU fallback works; Metal on macOS arm64; Vulkan on Linux x86_64 when the Vulkan runtime/ICD is verified | GPU acceleration via Vulkan/Metal or an adopted CUDA build |
| Memory | 4 GiB RAM engine floor; 8 GiB RAM for the quantized image starter | 16 GiB RAM and 4–8 GiB VRAM for full SDXL/video profiles |
| Disk | About 250 MiB for the engine plus model bytes (target lighter starter) | Space for chosen models |
| Other | No Python, PyTorch or CUDA toolkit required; model files must be readable | — |

The engine card and tooltip must state these values and detected values on
every platform, not only when they fail. Reuse the existing verdict labels
(`Recommended`, `Runs slower`, `Exceeds detected specs`, `Unsupported`) and
add an explicit `Unknown` state for unreliable detection. Selection policy:

1. **ComfyUI qualifies and has a usable default starter** (engine preflight
   not blocked; a starter variant meets at least its minimum, taken from
   existing fit/fallback rules): ComfyUI is the suggested default; the user can
   pick stable-diffusion.cpp.
2. **ComfyUI does not qualify; stable-diffusion.cpp qualifies and has a usable
   starter:** stable-diffusion.cpp is the suggested default at setup; ComfyUI
   is still shown with its reasons and is selectable only with the existing
   over-spec override, never silently.
3. **Both qualify:** rule 1 applies.
4. **Neither qualifies, or detection is unreliable:** no default is selected.
   Show an explicit inline warning: “Kiyora could not confirm that this machine
   meets either engine's requirements. No engine or starter model has been
   selected. Choose an engine and review its requirements.” Detection failure
   never counts as passing. Over-spec engines/models require the override
   acknowledgment; genuinely unsupported states (unsupported OS/architecture,
   unwritable/too-small disk, unavailable asset) stay blocked. If no option is
   selectable, setup is blocked with both engines' blockers listed.
5. **No engine/model default due to no fitting model:** preserve the existing
   blocked/override rules and explain whether the engine or the model failed.

The same policy applies in `kiyora setup`, Settings → Models and the Setup &
Repair modal. `kiyora setup --plan` prints both engine verdicts, reasons and
requirements; add `--engine <id>` and `--engine-path <path>` for explicit
selection. Preview tokens and setup-repair digests include the active engine,
selected path and engine plan.

### Tooltip copy

Each setup option gets an accessible info tooltip (hover/focus, keyboard
accessible, not only `title`):

- **ComfyUI** — “The full node-graph engine. Runs all shipped profiles,
  ComfyUI custom nodes, workflow imports and remote Paid backends. Needs Python
  and PyTorch, a supported GPU, and about 12 GB RAM minimum (16 GB+
  comfortable).”
- **stable-diffusion.cpp** — “A lightweight native engine for lower-end and
  Mac machines. Runs a curated set of standard image, edit and video profiles
  from a single binary with much lower RAM/disk use, including CPU, Vulkan and
  Apple Metal. Does not run ComfyUI graphs, custom nodes or workflow imports,
  and not every profile is available.”

Show the fuller requirement list and the support differences on the card or in
a details panel; the tooltip is the concise comparison.

### Auto-detection and manual install paths

Detection must work in the setup UI, the Setup & Repair modal and the CLI. The
order is:

1. Probe already configured/running endpoints (`KIYORA_COMFY_URL`,
   `KIYORA_SDCPP_URL`, managed service identities).
2. Check Kiyora-managed runtime markers under its data directory.
3. Run bounded local discovery: `PATH` for `sd-server`/`sd-server.exe`; known
   bounded locations such as `~/.local/bin`, `/usr/local/bin`, `/opt`, and a
   fixed short list of common install roots (for example `~/ComfyUI` and
   `~/stable-diffusion.cpp`); never recursively scan the home directory or
   whole disks, never probe `/mnt/c`, `/mnt/d` or `/mnt/e` automatically, and
   skip unreadable paths without failing the plan.
4. Validate each candidate before offering it:
   - stable-diffusion.cpp: executable name and `--version` result, then a
     short-lived loopback probe of `/sdcpp/v1/capabilities` on a temporary port
     when safe; record path, version, API contract compatibility and backend.
   - ComfyUI: existing reachable/adopted endpoint flow; for a stopped local
     directory, read-only checks for `main.py`, its Python environment/command
     and model folders, then offer to use it as an external/adopted command
     without modifying that directory.
5. Keep an always-available **Point to an existing install** action with a path
   field and **Check** button. Accept a binary file or install directory for
   stable-diffusion.cpp (searching its known `bin`/`build/bin` locations) and a
   ComfyUI directory for ComfyUI. `POST /api/engines/probe` validates
   read-only and returns detected version, backend, ownership mode and errors;
   no scan or check writes to the path. Persisting the choice records an
   adopted path and command, never installs into or edits the external tree.
6. If auto-detect finds nothing or fails, open the manual path section with a
   concise error and still offer **Install Kiyora-managed** for the selected
   supported engine.

**Compatible frontends only.** Accept only the two engine contracts Kiyora
implements and tests: the ComfyUI HTTP API and the pinned stable-diffusion.cpp
`/sdcpp/v1` native API contract. Do not adopt or drive Automatic1111,
SD.Next, Fooocus, Draw Things, InvokeAI or other frontends, and do not treat
their directories as supported engines just because they contain models. Do
not expose stable-diffusion.cpp DGL scripts or its embedded Web UI; Kiyora is
the frontend and uses only the declarative profile mapping. ComfyUI workflow
import remains ComfyUI-only. A manual path is accepted only when it contains a
verified supported engine binary/install; model-folder reuse from other tools
goes through PR #16's explicit read-only sources and is not a hidden frontend
adapter.

### Managed install for stable-diffusion.cpp

- Pin a runtime spec with exact upstream repository revision/tag and per
  platform/backend archive URL and SHA-256. Use the existing transfer,
  resume and verification patterns where practical; extract archives with
  zip-slip/path validation, symlink rejection and executable-bit preservation.
- Install under Kiyora's data directory in a revisioned directory with an
  ownership marker, staging and atomic replace, operation lease and bounded
  preflight, mirroring `comfy_runtime.py`'s safety rules. Never modify an
  adopted external install.
- Select the asset by host and verified backend: macOS arm64 Metal; Linux
  x86_64 Vulkan when Vulkan is usable, otherwise CPU; Windows native remains
  out of scope for managed install; Linux CUDA only when a pinned asset exists
  or an adopted binary is supplied. Record the chosen backend and launch
  arguments (`--model-dir`, loopback address/port, API key file, memory/Vulkan
  controls) in logs and job metrics.
- Verify the pinned API version/capabilities after start and fail with a clear
  repair message if the server does not match the adapter contract.

## Other enhancements needed for both engines

- **Setup repair:** engine issues/actions (not installed, not running, stale
  marker, path missing, unsupported protocol), selected-engine changes in the
  plan token, service labels and step text that name the actual engine.
- **Services UI and header:** active engine name/status; start/stop/free
  actions are engine-aware; `kiyora logs` includes an engine log selector;
  `kiyora doctor` checks binary, version, backend, model folders and paths.
- **Profiles and missing-model UX:** engine-specific missing filenames, engine
  badge and “Requires ComfyUI” explanation, model inventory reload and Kira’s
  “Ask Kira” context include the active engine. Reuse PR #16's source list,
  visibility/shadow reasons, paged scan inventory and read-only guards; surface
  engine-specific availability in those existing controls.
- **Setup/models/detection:** keep engine cards and engine path probing separate
  from PR #16's model-folder detection, while sharing bounded-path, slow-mount
  and read-only validation helpers.
- **Studio, history, metrics and notifications:** all jobs record engine and
  backend in metrics/history; Studio batch, takes, anchors, retry/revise,
  exports and notifications use the same engine adapter and output layout.
- **Kira and MCP:** include engine status/requirements in snapshots and tools;
  `kiyora_status`/`kiyora_doctor` report engines, generation tools honor the
  active engine, and Kira does not switch engines outside Settings. Update
  `docs/assistant-map.md` and agent context.
- **Docs:** update README, `AGENTS.md`, operations/configuration/profiles/
  troubleshooting/model-catalog/custom-models/API/job-lifecycle, and add an
  engine reference page with requirements, support matrix, flags and limits.
- **Tests and CI:** fast unit tests for selection policy, requirement
  boundaries, discovery validation, archive/install safety, request mapping and
  capability-contract rejection; extend PR #16's model-source, renderer
  evidence, scan and custom-models frontend tests for engine evidence and
  read-only behavior; frontend harness tests for tooltips, the no-default
  warning and override gating; no network, real binaries or models in CI. Live
  qualification remains a manual gate.

## Delivery plan

### Phase 0 — qualification spike and pinned contract

- Pin upstream revision and verify available archives/checksums and minimum OS
  compatibility. Confirm the native API schema/capabilities/version response
  and record a contract fixture. In particular, determine whether `sd-server`
  can report model search roots and effective file matches, or whether
  visibility must come from Kiyora-owned launch arguments; verify component
  folder categories and symlink behavior against PR #16's source policy.
- Run live smoke tests on: the below-spec Linux/WSL host class (about 8 GiB RAM,
  8 GiB NVIDIA VRAM, older CUDA 12-capable driver), a CPU-only Linux host and
  an Apple Silicon Mac. Measure RAM/VRAM, time, output and stability for the
  lighter starter model and representative SDXL/image/video profiles.
- Confirm the lighter starter artifact’s source, license, size, checksum and
  model family; decide whether it maps to an existing profile id or needs a
  new profile.
- Fix the provisional requirement thresholds from measurements. Exit only if
  the low-spec target can generate without OOM and the API contract is stable
  under its pin.

### Phase 1 — engine core, runtime and jobs

- Add engine protocol, ComfyUI wrapper (behavior-preserving), stable-diffusion.cpp
  HTTP client and pinned runtime spec/install/adopt/preflight/detection.
- Add an engine-neutral model evidence provider that plugs into PR #16's
  `model_sources` context and admission seams, reusing its source registry,
  overlap guards and scan inventory; add no parallel model-source store.
- Add config/env/settings, stack/health/status/doctor/log/free integration,
  DB engine field, job dispatch and output handling, base API endpoints
  (`/api/engines`, `/api/engines/probe`, engine status) and CLI support.
- Tests: engine selection/runtime safety, engine evidence/resolution and
  read-only guards, API client contract with a fake server, job
  lifecycle/cancel/retry/recovery, and unchanged ComfyUI/PR #16 tests.

### Phase 2 — profiles, catalog and parity

- Add the declarative engine sidecar schema and request builder; map image,
  img2img, reference-edit, video, LoRA and preset fields; make profile
  availability engine-aware through PR #16's requirement resolver and renderer
  context.
- Add the lower-end starter catalog variant and engine-aware catalog/model
  inventory handling on top of PR #16's paged scans; validate shared model
  directories, engine-reported search order and symlink behavior.
- Enable profiles only after live parity checks; keep ComfyUI-only entries
  explicit.
- Tests: request mapping, missing-model/engine gating, PR #16 source visibility
  and shadowing for both engines, catalog validation and Studio/job behavior
  per engine.

### Phase 3 — setup selection, warnings, detection and UI

- Implement engine requirement evaluation and default/no-default policy in
  setup, preview/confirm, setup repair and CLI.
- Add engine cards, accessible tooltips, requirement tables, verdict badges,
  override/unknown acknowledgments, no-default warning, service labels and the
  detect/manual-path flow in Settings → Models and Setup & Repair. Extend PR
  #16's existing model-source and inventory controls for engine visibility and
  artifact requirements rather than adding duplicate model-folder UI.
- Add `/api/setup`/`/api/setup/repair` engine fields, preview-token/digest
  coverage and frontend harness tests for every selection case, including
  existing PR #16 source detection and scan states.

### Phase 4 — polish, documentation and release qualification

- Update all documentation, Kira map/tools/context, sample commands and
  troubleshooting; run lint, critical/operations tests and manual live
  qualification on the target hosts; record results before release.

## Acceptance criteria

- On the below-spec host class, setup detects that ComfyUI does not qualify,
  suggests and installs stable-diffusion.cpp plus its lighter starter by
  default, and completes a real image generation without OOM; ComfyUI remains
  visible with its reasons and requires the over-spec override.
- On a ComfyUI-capable host, ComfyUI is still the suggested default,
  stable-diffusion.cpp is selectable, and both tooltips and requirement lists
  explain the trade-offs.
- When both fail or detection is unreliable, no default is selected and the
  explicit warning appears; unsupported states stay blocked and over-spec
  choices require explicit acknowledgment.
- Existing running/managed ComfyUI installs and stopped installs can be
  auto-detected or pointed to manually; existing stable-diffusion.cpp binaries
  can be pointed to and adopted read-only. Unsupported frontends are rejected
  with a clear message.
- ComfyUI profiles, Comfy workflow import, Paid remote backends and existing
  job data remain unchanged; enabled stable-diffusion.cpp profiles work through
  Create/Studio/history/metrics; macOS arm64 Metal generation works.
- PR #16's read-only model sources work for both engines: configured and
  approved sources appear through the shared source/inventory controls, extra
  sources satisfy profiles only when the active engine proves visibility and
  search-order match, writes stay under `KIYORA_MODELS_DIR`, adopted engine
  trees are never edited or auto-approved, and PR #16's tests remain green.
- CI is green and live qualification evidence (low-spec host and Apple
  Silicon) is recorded.
