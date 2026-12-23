# stable-diffusion.cpp local engine — evaluation and implementation plan

Status: **draft for review; nothing implemented.** This document evaluates
stable-diffusion.cpp as a lighter local rendering engine for Kiyora and defines
the implementation plan. It does not change the current ComfyUI-only runtime.

Last updated: 2026-12-23

## Recommendation

**Adopt stable-diffusion.cpp as an optional local engine alongside ComfyUI.**

It is a good fit for the lower-spec gap found during the 1.0.1 live smoke test:
that host reported 7,792 MiB (7.8 GiB) RAM, below the 12,288 MiB (12 GiB)
minimum of the CUDA image starter models in `models/catalog.json`, and SDXL
generation was killed by the OOM killer after the Python process reached about
7.2 GB anonymous RSS. The host was WSL2 with an NVIDIA GPU. The CUDA 12 wheel
issue was fixed separately; the memory baseline is a different problem. ComfyUI
still carries Python and PyTorch before a model is loaded, while
stable-diffusion.cpp is a small native binary with quantization,
CPU/Metal/Vulkan backends and explicit weight offload controls.

Requirements in this plan distinguish engine requirements from model
requirements: 12 GiB is a CUDA image starter model minimum, not a ComfyUI-wide
engine minimum.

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
| Server API | Native async `/sdcpp/v1` (`img_gen`, `vid_gen`, jobs, cancel, capabilities, recipes, model-files), plus A1111/OpenAI compatibility APIs; `model-files` returns each file's `path` and an opaque `root`, while `capabilities` has no server version field | Use the native async API; it exposes progress, cancellation, structured LoRAs and model selection, and `model-files` paths/roots help prove search-root visibility. A running server needs separate version/hash confirmation |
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
| Model component expectations differ (for example FLUX.3 Klein's text encoder and VAE files, Wan UMT5, int8/FP8 variants) | Existing `requires_models` may not prove stable-diffusion.cpp compatibility | Add engine-specific model lists/artifacts and validate every shipped mapping before enabling it. Upstream INT8 convrot support loads ComfyUI `int8_tensorwise` convrot files directly, so existing `flux3_klein` files are a candidate for reuse, but still require live validation |
| Linux CUDA archive was not published in the checked release; Linux builds are named for Ubuntu 24.04 and WSL2 with NVIDIA can expose only `llvmpipe` software Vulkan | Managed Vulkan would render on CPU while reporting GPU acceleration; current `_vulkan_runtime()` treats any reported Vulkan device as `compatible` | Treat Vulkan as usable only with a hardware device; software renderers count as CPU. For WSL2 + NVIDIA, offer an adopted CUDA build or CPU unless a pinned Kiyora-built CUDA asset is validated; never claim Vulkan acceleration on `llvmpipe`. Check glibc/asset compatibility in Phase 0 |
| Published macOS arm64 assets may require a newer macOS than ComfyUI (checked build `master-1288-addada6` declares minimum macOS 26.0) | Macs on macOS 14 or 15 would be offered a build that cannot run; the requirements table would omit the real floor | State the pinned asset's minimum macOS and block managed install below it, or build/pin an asset with a lower deployment target. Keep this separate from ComfyUI's macOS 14+ requirement |
| `/sdcpp/v1/capabilities` has no server version field | A running or adopted `sd-server` cannot prove it matches the pinned contract from capabilities alone | Verify owned binaries by pinned digest/version; for running or adopted servers require a recorded binary version/hash or explicit contract probe and fail clearly when unverified |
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

### Model sources foundation

Read-only model sources are implemented in `app/model_sources.py`,
`app/model_inventory.py` and `app/main.py`, with the user-facing behavior
documented in [custom-models.md](../guides/custom-models.md) and the Settings →
Models controls in `static/app.js` and `templates/index.html`. The engine work
builds on this code rather than duplicating or forking it; the main overlap
hotspots are `app/model_sources.py`, `app/model_inventory.py`,
`app/workflows.py`, `app/jobs.py`, `app/main.py`, `static/app.js` and
`templates/index.html`.

Existing model-source behavior to reuse:

- **One writable root, read-only sources:** `KIYORA_MODEL_PATHS` /
  `[models].paths` and UI-managed `<data>/model_sources.json` through
  `app/model_sources.py`. `KIYORA_MODELS_DIR` remains the only write target;
  extra sources are read-only, overlap-checked by resolved path and never
  modified.
- **Renderer evidence and requirement resolution:** bounded
  `/internal/folder_paths` evidence, effective search-order matching, duplicate
  shadowing and unresolved shadow risk, plus `ok` / `unavailable` /
  `unsupported` states. Extra sources count for profile availability only when
  the actual job renderer reports the category folder and the requirement is
  the effective match. An earlier unapproved folder is checked point-wise with
  `contains_model_file` and only causes unresolved shadow risk when it contains
  the requested file or cannot be checked; missing files are skipped. Unknown,
  unavailable or unsupported renderers fall back to primary-root checks, and
  `check_models: false` keeps its bypass.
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
  retention (at most two scans), cancellation of a superseded running scan,
  source/shadow/visibility metadata, folder metadata merged into full listings,
  and a Settings → Models source UI and scan pager. Full listings omit the
  bounded-snapshot truncation warning.
- **Write guards:** `comfy_runtime` rejects write destinations that overlap a
  read-only source, including adopted roots and symlink aliases.

What the engine plan must add or account for:

- **Engine-neutral evidence:** the current evidence provider fetches ComfyUI
  folder paths through the ComfyUI `Backend` client. stable-diffusion.cpp is
  not a ComfyUI backend, so the engine adapter must supply equivalent evidence
  for the active job engine. For an owned process, Kiyora knows the resolved
  `--model-dir` paths and launch order; for a running or adopted `sd-server`,
  use what a verified `/sdcpp/v1/model-files` contract proves (each file has a
  `path` and an opaque `root`) and record any uncertainty. If the server cannot
  prove its search roots or effective match, report
  `unavailable`/`unsupported` and let extra sources not count, matching the
  ComfyUI behavior. Keep the same resolution reasons and `renderer_context`
  semantics instead of adding a second availability path. Because
  `/sdcpp/v1/capabilities` has no server version field, running or adopted
  servers also need explicit binary version/hash or contract verification.
- **Admission seams:** route engine evidence through the same call sites the
  model-source layer wired (profiles, reload, editor, Studio, worker, Telegram,
  chat catalogue and live UI snapshots) and through `JobManager` dispatch. Add
  the selected engine to the context without breaking `?backend=` or the
  existing response fields; preserve `check_models: false` and primary-root
  behavior. Chat snapshot sync helpers must not fall back to ComfyUI evidence
  when stable-diffusion.cpp is active.
- **Model categories and requirements:** the existing standard folder
  categories and root probing are ComfyUI-shaped. Phase 0 must map
  stable-diffusion.cpp component slots and file layouts (including extra slots
  such as an `--llm` text encoder) to the shared source categories or document
  engine-specific mappings. `requires_models`, missing-filename messages and
  near misses stay engine-specific and feed the same resolver pipeline.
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
  only `KIYORA_MODELS_DIR`; reuse the existing overlap guard for engine model
  destinations and never register Kiyora state/runtime directories as model
  sources. Keep the existing symlink policy (primary root may use intentional
  symlinks; extra sources may not escape their root) and add the
  stable-diffusion.cpp preflight for its own escaping-symlink rejection,
  passing resolved roots or blocking with a clear explanation.
- **UI reuse:** extend the existing Settings → Models source list, visibility
  badges, missing-model reasons and paged inventory with engine-specific
  availability and artifact labels instead of adding a parallel source panel.
  Engine selection cards and engine discovery remain separate setup controls.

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
- `app/engine_discovery.py` — bounded file-only auto-detection and explicit
  manual path/probe validation.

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
  overrides win. Keep the existing `KIYORA_MODEL_PATHS` / `[models].paths` and
  source store unchanged.
- **Queue and jobs:** add an `engine` column to jobs (defaulting old rows to
  `comfyui`, with a migration). `JobManager` keeps one global GPU job at a
  time and dispatches after provenance/preparation to the engine adapter.
  Shared behavior stays in `JobManager`: queue limits, cancellation, restart
  recovery (`interrupted`), uploads, Studio, notifications, webhooks, errors,
  metrics, history and output naming. Switching local engines frees the previous
  engine's resident weights best-effort before the next job. Route the
  pre-admission engine/model evidence through the existing renderer-context
  seams rather than duplicating profile checks.
- **Smoke/readiness:** `kiyora status` and `kiyora doctor` report both engines
  and which is active; `kiyora free` asks the active engine to release memory.
  For stable-diffusion.cpp, use its idle TTL when available and document the
  restart fallback for owned services; never stop an external process that
  Kiyora does not own.
- **Security:** keep the sd-server listener on loopback only, pass an API key
  via a private file in Kiyora state to owned servers when supported, never
  expose the embedded sd-server Web UI as a Kiyora feature, and treat the
  binary as a user-supplied executable only after explicit path validation and
  user-initiated probe; automatic detection never executes found binaries.
  `POST /api/engines/probe` requires explicit confirmation, rejects cross-origin
  requests, is refused on non-loopback binds without `UI_TOKEN`, and is not
  exposed to Kira or MCP. Do not add remote sd-server support in this plan.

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
  and availability become engine-aware while still resolving through the
  existing `model_sources` requirement resolver and engine evidence; `/api/profiles`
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
  and the existing approved read-only sources (`KIYORA_MODEL_PATHS`,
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
| `flux3_klein`, `flux3_edit` | Both engines only if stable-diffusion.cpp accepts the exact model components; upstream INT8 convrot documents loading ComfyUI `int8_tensorwise` convrot files directly, so test the existing files first, then add engine-specific GGUF/safetensors variants or leave ComfyUI-only |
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
2–4 GiB download and a comfortable image run on a host reporting 7,792 MiB
(8 GiB nominal) RAM; the exact artifact, license, SHA-256 and profile id are
Phase 0 decisions. Extend the
strict catalog schema with optional engine applicability/backend `metal` and
engine+model requirements; existing ComfyUI catalog variants keep their existing
fields. The ComfyUI macOS unified-memory minimum below is an engine requirement
in `hardware.py`/ComfyUI preflight, not a change to catalogue variants, and it
does change existing 8 GiB macOS behavior as described below. Model
operations and custom-model inventory become engine-aware on top of the
existing source registry, complete paged scans and read-only overlap guards,
keeping the same primary-root-only destination rule.

### Requirements, selection and warnings

Engine requirements are separate from model-variant requirements; both must be
shown and both must pass for a default. ComfyUI keeps the requirements already
computed by `hardware.py` and `comfy_runtime.py` (Linux x86_64 with a supported
CUDA 12 driver; macOS arm64 14+ with MPS; model-specific RAM/VRAM/unified
memory; existing runtime disk minimum). The 12,288 MiB (12 GiB) figure belongs
to the CUDA starter image models in `models/catalog.json`, not to the ComfyUI
engine: the Mac starter has no RAM minimum and the Wan starters need more. Do
not restate a looser ComfyUI minimum than preflight already enforces.

Proposed initial stable-diffusion.cpp requirements (provisional; Phase 0
measures and finalizes them before exposing a default):

| Requirement | Proposed minimum | Proposed comfortable target |
|---|---|---|
| OS/architecture | Linux x86_64 (Ubuntu 24.04-compatible asset or verified adopted binary), macOS arm64 at or above the pinned asset's minimum macOS (26.0 for the checked release; block below it unless a lower-target build is pinned); native Windows managed install is out of scope while Kiyora's managed setup is Linux/macOS | Same |
| GPU/backend | CPU fallback works; Metal on macOS arm64; Vulkan on Linux x86_64 only with a hardware Vulkan device (software renderers such as `llvmpipe` count as CPU); WSL2 + NVIDIA offers an adopted CUDA build or CPU unless a pinned Kiyora-built CUDA asset is validated | GPU acceleration via a hardware Vulkan/Metal device or an adopted/validated CUDA build |
| Memory | 4 GiB RAM engine floor; 7,680 MiB (7.5 GiB) proposed minimum for the quantized image starter so a host reporting 7,792 MiB qualifies | 16 GiB RAM and 4–8 GiB VRAM for full SDXL/video profiles |
| Apple Silicon unified memory | 8 GiB minimum for stable-diffusion.cpp Metal and its quantized image starter; 16 GiB comfortable for the image starter; 32 GiB for full SDXL/video profiles | 32 GiB |
| Disk | About 250 MiB for the engine plus model bytes (target lighter starter) | Space for chosen models |
| Other | No Python, PyTorch or CUDA toolkit required; model files must be readable | — |

The low-spec target host reported 7,792 MiB RAM. `hardware.py` currently
compares `ram_min_mib` strictly and applies its 256 MiB tolerance only to VRAM;
the engine requirement evaluator must enforce the stated starter threshold (or
an explicitly documented RAM tolerance) and call for boundary tests at 7,680
and 7,792 MiB. If Phase 0 shows a host reporting 7,792 MiB cannot run the
starter without OOM or within its time budget, this threshold and the first
acceptance criterion change explicitly rather than leaving a target host that
fails both engines.

For ComfyUI on Apple Silicon, the current Mac starter declares no
`unified_memory_min_mib` and only a 32 GiB recommendation, so the existing fit
rules return `runs_slower` at both 8 and 16 GiB and would steer low-memory Macs
to ComfyUI. Set an explicit ComfyUI macOS unified-memory minimum (proposed
16 GiB, with 32 GiB recommended) as a ComfyUI engine requirement in
`hardware.py`, leaving the existing Mac starter variant's fields unchanged, and
validate it in Phase 0. Proposed defaults under the selection policy: **8 GiB
Mac** suggests stable-diffusion.cpp when its starter qualifies and ComfyUI's
16 GiB minimum fails; **16 GiB and 32 GiB Macs** qualify both engines, so rule
1 suggests ComfyUI with stable-diffusion.cpp selectable. If Phase 0 shows an
8 GiB Mac cannot run the stable-diffusion.cpp starter, rule 4 applies (no
default) and the threshold is revised.

This minimum changes existing behavior: today an 8 GiB Mac gets `runs_slower`
and can proceed with ComfyUI; under the plan ComfyUI reports below minimum and
needs the over-spec override. An **8 GiB Mac on macOS 14 or 15** (below the
pinned stable-diffusion.cpp asset's macOS 26.0 minimum) has ComfyUI below its
minimum and no allowed stable-diffusion.cpp managed install, so no default is
selected and the explicit no-default warning appears; ComfyUI remains
selectable only through the over-spec override, and stable-diffusion.cpp stays
unsupported until a lower-target asset is pinned. An **8 GiB Mac that already
has ComfyUI installed or running** keeps that installation detected and
selectable rather than losing it: it carries the below-minimum warning and
requires the explicit over-spec acknowledgment (never silently defaulted or
disabled), and existing jobs and outputs are preserved. Stable-diffusion.cpp
can be pointed to as an adopted build if it is compatible with the host.

Reuse the existing verdict labels (`Recommended`, `Runs slower`, `Exceeds
detected specs`, `Unsupported`) and add an explicit `Unknown` state for
unreliable detection. The engine card and tooltip must state these values and
detected values on every platform, not only when they fail. Selection policy:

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
  and PyTorch and a supported GPU; memory depends on the platform and starter
  model, for example about 12 GB RAM minimum for the CUDA image starter.”
- **stable-diffusion.cpp** — “A lightweight native engine for lower-end and
  Mac machines. Runs a curated set of standard image, edit and video profiles
  from a single binary with much lower RAM/disk use, including CPU, hardware
  Vulkan and Apple Metal. Does not run ComfyUI graphs, custom nodes or workflow
  imports, and not every profile is available.”

Render any numeric requirement from the detected platform and selected starter,
and omit the figure when no starter is selected; never present 12 GiB as a
ComfyUI-wide minimum. Show the fuller requirement list and the support
differences on the card or in a details panel; the tooltip is the concise
comparison.

### Auto-detection and manual install paths

Detection must work in the setup UI, the Setup & Repair modal and the CLI. The
order is:

1. Probe already configured/running endpoints (`KIYORA_COMFY_URL`,
   `KIYORA_SDCPP_URL`, managed service identities).
2. Check Kiyora-managed runtime markers under its data directory.
3. Run bounded file-only local discovery: inspect `PATH` entries for
   `sd-server`/`sd-server.exe`; known bounded locations such as
   `~/.local/bin`, `/usr/local/bin`, `/opt`, and a fixed short list of common
   install roots (for example `~/ComfyUI` and `~/stable-diffusion.cpp`); never
   recursively scan the home directory or whole disks, never inspect
   `/mnt/c`, `/mnt/d` or `/mnt/e` automatically, and skip unreadable paths
   without failing the plan. Automatic discovery only inspects files and
   metadata; it never executes a discovered binary or starts a temporary
   server.
4. Only after an explicit user action (selecting a candidate and choosing
   **Check**) validate the candidate:
   - stable-diffusion.cpp: execute the binary with a bounded timeout, loopback
     binding and guaranteed process cleanup; collect `--version` and, when
     safe, a short-lived `/sdcpp/v1/capabilities` probe on a temporary port;
     record path, version/hash, API contract compatibility and backend.
   - ComfyUI: existing reachable/adopted endpoint flow; for a stopped local
     directory, read-only file checks for `main.py`, its Python
     environment/command and model folders, then offer to use it as an
     external/adopted command without modifying that directory.
5. Keep an always-available **Point to an existing install** action with a path
   field and **Check** button. Accept a binary file or install directory for
   stable-diffusion.cpp (searching its known `bin`/`build/bin` locations) and a
   ComfyUI directory for ComfyUI. `POST /api/engines/probe` executes the
   selected binary/command with the bounded safeguards above and returns
   detected version, backend, API contract compatibility, ownership mode and
   errors; it is an executing probe, not a read-only filesystem check, and is
   separate from automatic detection. No scan or probe writes to the path.
   Persisting the choice records an adopted path and command, never installs
   into or edits the external tree.
   Server-side access rule for `POST /api/engines/probe` (enforced in `app/main.py`
   and covered by API tests, not just UI convention): the request must carry an
   explicit `confirmed: true` confirmation, as `/api/setup/repair` does; requests
   whose `Origin`/`Referer` is cross-origin are rejected; when Kiyora is
   reachable beyond loopback (`KIYORA_HOST` is not a loopback address) and
   `KIYORA_UI_TOKEN` is unset, the endpoint is refused with a clear error until a
   token is configured; and the endpoint is never exposed as a Kira typed tool or
   MCP tool. The probe runs with a bounded timeout, loopback-only server binding
   and guaranteed process-group cleanup on timeout, cancellation or error.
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
goes through the explicit read-only model sources and is not a hidden frontend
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
- Select the asset by host and verified backend: macOS arm64 Metal only when
  the host macOS meets the pinned asset minimum (block managed install below
  it, such as macOS 26.0 for the checked release, unless a lower-target build
  is pinned); Linux x86_64 Vulkan only with a hardware Vulkan device, otherwise
  CPU; on WSL2 + NVIDIA use an adopted CUDA build, a validated Kiyora-built
  pinned CUDA asset, or CPU, never `llvmpipe` as GPU acceleration; Windows
  native remains out of scope for managed install. Record the chosen backend,
  actual device used, and launch arguments (`--model-dir`, loopback
  address/port, API key file, memory/Vulkan controls) in logs and job metrics.
- Verify the pinned API version/capabilities after start and fail with a clear
  repair message if the server does not match the adapter contract. Because
  documented `/sdcpp/v1/capabilities` has no server version field, verify the
  launcher's pinned binary hash/version and the recorded contract fixture; for
  a running/adopted server require a recorded binary version/hash or explicit
  contract probe and mark it unverified otherwise.

## Other enhancements needed for both engines

- **Setup repair:** engine issues/actions (not installed, not running, stale
  marker, path missing, unsupported protocol), selected-engine changes in the
  plan token, service labels and step text that name the actual engine.
- **Services UI and header:** active engine name/status; start/stop/free
  actions are engine-aware; `kiyora logs` includes an engine log selector;
  `kiyora doctor` checks binary, version, backend, model folders and paths.
- **Profiles and missing-model UX:** engine-specific missing filenames, engine
  badge and “Requires ComfyUI” explanation, model inventory reload and Kira’s
  “Ask Kira” context include the active engine. Reuse the existing source list,
  visibility/shadow reasons, paged scan inventory and read-only guards; surface
  engine-specific availability in those existing controls.
- **Setup/models/detection:** keep engine cards and engine path probing separate
  from model-folder detection, while sharing bounded-path, slow-mount and
  read-only validation helpers.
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
  boundaries (including 7,792 MiB RAM, Apple Silicon 8/16/32 GiB unified memory
  and macOS minimum OS), discovery validation, probe endpoint access rules
  (confirmation required, cross-origin rejected, non-loopback bind without
  `UI_TOKEN` refused, absent from Kira/MCP tools), archive/install safety,
  request mapping and capability-contract rejection; extend the model-source, renderer evidence,
  scan and custom-models frontend tests for engine evidence and
  read-only behavior; frontend harness tests for tooltips, the no-default
  warning and override gating; no network, real binaries or models in CI. Live
  qualification remains a manual gate.

## Delivery plan

### Phase 0 — qualification spike and pinned contract

- Pin upstream revision and verify available archives/checksums and minimum OS
  compatibility, including the pinned asset's minimum macOS (26.0 for the
  checked build) and whether a lower-target asset is feasible. Confirm the
  native API schema/capabilities/recipes/model-files and record a contract
  fixture. `/sdcpp/v1/model-files` returns each file's `path` and an opaque
  `root`; test whether it proves search roots and effective matches or whether
  visibility must come from Kiyora-owned launch arguments. Because
  `/sdcpp/v1/capabilities` has no server version field, define binary
  version/hash or explicit contract verification for running/adopted servers.
  Verify component folder categories, INT8 convrot compatibility with existing
  `flux3_klein` files, symlink behavior against the model-source policy, and
  that hardware detection rejects `llvmpipe`/software Vulkan as non-GPU.
- Run live smoke tests on: the below-spec Linux/WSL host class reporting about
  7,792 MiB RAM with an NVIDIA GPU (older CUDA 12-capable driver), a CPU-only
  Linux host and an Apple Silicon Mac meeting the pinned macOS minimum. Record
  the actual backend/device used, RAM/VRAM, time, output and stability for the
  lighter starter model and representative SDXL/image/video profiles. Set a
  maximum acceptable generation time and the decision if the host misses it,
  and include boundary cases at 7,792 MiB RAM and 8/16/32 GiB Mac unified
  memory.
- Confirm the lighter starter artifact’s source, license, size, checksum and
  model family; decide whether it maps to an existing profile id or needs a
  new profile.
- Fix the provisional requirement thresholds from measurements, including the
  starter RAM boundary at 7,792 MiB, ComfyUI and stable-diffusion.cpp Apple
  Silicon unified-memory minimums, and the pinned asset macOS floor. Exit only
  if the low-spec target can generate without OOM on the recorded path within
  the time budget and the API contract is stable under its pin. If a host
  reporting 7,792 MiB cannot run the starter, explicitly revise the acceptance
  criteria and thresholds.

### Phase 1 — engine core, runtime and jobs

- Add engine protocol, ComfyUI wrapper (behavior-preserving), stable-diffusion.cpp
  HTTP client and pinned runtime spec/install/adopt/preflight/detection.
- Add an engine-neutral model evidence provider that plugs into the
  `model_sources` context and admission seams, reusing its source registry,
  overlap guards and scan inventory; add no parallel model-source store.
- Add config/env/settings, stack/health/status/doctor/log/free integration,
  DB engine field, job dispatch and output handling, base API endpoints
  (`/api/engines`, `/api/engines/probe`, engine status) and CLI support.
- Tests: engine selection/runtime safety, engine evidence/resolution and
  read-only guards, API client contract with a fake server, job
  lifecycle/cancel/retry/recovery, and unchanged ComfyUI and model-source tests.

### Phase 2 — profiles, catalog and parity

- Add the declarative engine sidecar schema and request builder; map image,
  img2img, reference-edit, video, LoRA and preset fields; make profile
  availability engine-aware through the existing requirement resolver and
  renderer context.
- Add the lower-end starter catalog variant and engine-aware catalog/model
  inventory handling on top of the existing paged scans; validate shared model
  directories, engine-reported search order and symlink behavior.
- Enable profiles only after live parity checks; keep ComfyUI-only entries
  explicit.
- Tests: request mapping, missing-model/engine gating, model-source visibility
  and shadowing for both engines, catalog validation and Studio/job behavior
  per engine.

### Phase 3 — setup selection, warnings, detection and UI

- Implement engine requirement evaluation and default/no-default policy in
  setup, preview/confirm, setup repair and CLI.
- Harden hardware/runtime detection so Vulkan counts as usable only with a
  hardware device (`llvmpipe`/software devices count as CPU), enforce the
  pinned macOS minimum and RAM unified-memory thresholds, and add boundary
  tests at 7,792 MiB and Apple Silicon 8/16/32 GiB.
- Add engine cards, accessible tooltips, requirement tables, verdict badges,
  override/unknown acknowledgments, no-default warning, service labels and the
  detect/manual-path flow in Settings → Models and Setup & Repair. Extend the
  existing model-source and inventory controls for engine visibility and
  artifact requirements rather than adding duplicate model-folder UI.
- Add `/api/setup`/`/api/setup/repair` engine fields, preview-token/digest
  coverage and frontend harness tests for every selection case, including
  existing source detection and scan states.

### Phase 4 — polish, documentation and release qualification

- Update all documentation, Kira map/tools/context, sample commands and
  troubleshooting; run lint, critical/operations tests and manual live
  qualification on the target hosts; record results before release.

## Acceptance criteria

- On the below-spec host class reporting about 7,792 MiB RAM on WSL2 with an
  NVIDIA GPU, setup detects that ComfyUI does not qualify, suggests and
  installs stable-diffusion.cpp plus its lighter starter by default, uses a
  real supported backend/device (adopted CUDA or CPU; never `llvmpipe` reported
  as GPU acceleration), and completes a real image generation within the Phase
  0 time budget without OOM. Boundary tests admit 7,792 MiB and reject below
  the starter threshold; ComfyUI remains visible with its reasons and requires
  the over-spec override. If Phase 0 proves the starter cannot run there, the
  acceptance criteria and thresholds are revised explicitly.
- On a ComfyUI-capable host, ComfyUI is still the suggested default,
  stable-diffusion.cpp is selectable, and both tooltips and requirement lists
  explain platform/starter-specific trade-offs. The 12 GiB figure is attributed
  to the CUDA image starter, not ComfyUI generally.
- On Apple Silicon, the pinned asset's minimum macOS is enforced and blocks
  managed install below it; 8 GiB unified memory suggests stable-diffusion.cpp
  when ComfyUI's minimum fails, while 16 GiB and 32 GiB qualify both and suggest
  ComfyUI under rule 1. Thresholds and boundary behavior are tested. The ComfyUI
  16 GiB minimum lives in the engine requirement, so an 8 GiB Mac reports
  below-minimum and needs the over-spec override, an 8 GiB Mac on macOS 14/15
  gets the no-default warning with ComfyUI override-only, and an existing
  ComfyUI install remains detected, selectable with the same warning, and intact.
- When both fail or detection is unreliable, no default is selected and the
  explicit warning appears; unsupported states stay blocked and over-spec
  choices require explicit acknowledgment.
- Existing running/managed ComfyUI installs and stopped installs can be
  auto-detected or pointed to manually; existing stable-diffusion.cpp binaries
  can be pointed to and adopted read-only. Automatic detection never executes
  unapproved binaries; explicit **Check** runs the bounded probe.
  `POST /api/engines/probe` rejects requests without explicit confirmation,
  rejects cross-origin requests, is refused on non-loopback binds without
  `UI_TOKEN`, and is not exposed as a Kira or MCP tool; tests cover each rule.
  Unsupported frontends are rejected with a clear message.
- ComfyUI profiles, Comfy workflow import, Paid remote backends and existing
  job data remain unchanged; enabled stable-diffusion.cpp profiles work through
  Create/Studio/history/metrics; macOS arm64 Metal generation works on a
  supported macOS version.
- Read-only model sources work for both engines: configured and approved
  sources appear through the shared source/inventory controls, extra sources
  satisfy profiles only when the active engine proves visibility and
  search-order match, writes stay under `KIYORA_MODELS_DIR`, adopted engine
  trees are never edited or auto-approved, and existing model-source tests
  remain green.
- CI is green and live qualification evidence (low-spec host and Apple
  Silicon) is recorded, including the backend/device actually used and
  generation timing.
