# Local engines

Kiyora can drive two local engines. A job records which engine ran it (`comfyui`
or `stable_diffusion_cpp`); Local/Paid still follows the backend, and remote
Paid backends remain ComfyUI-only.

| | ComfyUI | stable-diffusion.cpp |
|---|---|---|
| Contract | ComfyUI HTTP + WebSocket API | pinned `/sdcpp/v1` native API |
| Runtime | Python and PyTorch, managed or adopted | single native binary, managed or adopted |
| Profiles | all shipped profiles | curated profiles with a `stable_diffusion_cpp.json` sidecar or the engine-independent `remove_bg` utility |
| ComfyUI features | node graphs, custom nodes, workflow import, `sdxl_inpaint`, `upscale` | not supported |
| Paid/remote backends | yes | no, local only |
| Acceleration | CUDA, Apple MPS | CPU, hardware Vulkan, Apple Metal, or an adopted CUDA build |
| Managed service | `http://127.0.0.1:8188` | `http://127.0.0.1:8368` (`/sdcpp/v1/capabilities`) |

Kiyora implements only these two engine contracts. Automatic1111, SD.Next,
Fooocus, Draw Things, InvokeAI and other frontends are not adopted. DGL scripts
and the embedded stable-diffusion.cpp Web UI are not exposed; Kiyora is the
frontend and sends declarative profile requests.

## Selection and warnings

The setup policy evaluates engine requirements and starter-model requirements
separately, then suggests one engine:

1. If ComfyUI qualifies and has a usable starter, ComfyUI is suggested and
   stable-diffusion.cpp remains selectable.
2. If ComfyUI does not qualify and stable-diffusion.cpp qualifies, stable-diffusion.cpp
   is suggested. ComfyUI is still shown with its reasons and requires the
   over-spec acknowledgment to select.
3. If both qualify, ComfyUI is suggested.
4. If neither qualifies or detection is unreliable, no engine or starter is
   preselected and an explicit warning appears. Over-spec or unverified choices
   require an acknowledgment; genuinely unsupported OS, architecture, runtime or
   disk states stay blocked.

**Settings → Models → Local engine** shows a card for each engine with an
accessible hover/focus tooltip, verdict (`Recommended`, `Runs slower`, `Exceeds
detected specs`, `Unsupported` or `Unknown`), detected values, reasons,
requirement rows and an override checkbox when needed. The card radio selects
the engine. The same policy is used
by `kiyora setup --plan`, setup preview/confirm and setup repair.

Engine requirements are separate from model requirements:

- **ComfyUI:** Linux x86_64 with a CUDA 12 driver or macOS 14+ arm64 with MPS.
  On Apple Silicon, ComfyUI requires 16 GiB unified memory (32 GiB recommended);
  this is an engine rule, not a catalog variant field. The 12 GiB figure applies
  to the CUDA image starter, not to ComfyUI as a whole.
- **stable-diffusion.cpp:** Linux x86_64 (Ubuntu 24.04-compatible asset) or macOS
  arm64 at or above the pinned asset's 26.0 minimum. The engine floor is 4 GiB
  RAM; the quantized SDXL Lightning starter requires 7,680 MiB RAM, so a host
  reporting 7,792 MiB qualifies. Apple Silicon requires 8 GiB unified memory for
  Metal and the starter (16 GiB comfortable; 32 GiB for full SDXL/video
  profiles). Software Vulkan renderers such as `llvmpipe` count as CPU, and WSL2
  with NVIDIA uses an adopted CUDA build or CPU because no managed Linux CUDA
  asset is pinned.

On an 8 GiB Mac, ComfyUI is below its unified-memory minimum and
stable-diffusion.cpp is suggested when its starter qualifies and macOS meets
26.0. On macOS 14/15 no managed stable-diffusion.cpp asset is allowed, so no
default is selected; an existing ComfyUI install remains detected and
selectable with the over-spec acknowledgment. On 16 GiB and 32 GiB Macs both
engines qualify and ComfyUI is suggested.

### Live test coverage

stable-diffusion.cpp support is experimental. On an Apple M4 with 16 GiB running
macOS 26.6, setup, `sdxl_fast` generation, cancellation and restart passed, with
3722 MB peak engine memory. Only `sdxl_fast` with the quantized GGUF starter was
tested. Linux x86_64, 8 GB machines and all other profiles have had no live run.
The 8 GB unified memory and 7,680 MiB RAM minimums for the quantized starter are
estimates, not measured limits.

## Discovery and manual paths

Automatic discovery only reads configuration, known runtime markers and a
bounded set of filesystem locations (`PATH`, `~/.local/bin`, `/usr/local/bin`,
`/opt`, and short common install roots). It never recursively scans the home
directory or whole disks, never inspects `/mnt/c`, `/mnt/d` or `/mnt/e`
automatically, and never executes a discovered binary.

To execute a candidate, open **Settings → Models → Local engine → Point to an
existing install**, choose the engine, enter a binary or install directory and
choose **Check path**. `POST /api/engines/probe` is the only probe route:

- it requires `confirmed: true`;
- it rejects cross-origin `Origin`/`Referer` requests;
- it is refused when Kiyora binds beyond loopback without `KIYORA_UI_TOKEN`;
- it runs a bounded loopback probe with process-group cleanup;
- it writes nothing to the selected path;
- it is not available to Kira or MCP.

For stable-diffusion.cpp, the probe runs `--version` and, when possible, checks
the short-lived server's `/sdcpp/v1/capabilities` response for the pinned
contract. For ComfyUI it validates the existing directory/endpoint flow. Slow
Windows mounts require separate confirmation. A manual path is accepted only for
one of the two supported engines; model folders from other tools go through
read-only model sources, not a hidden frontend adapter.

Probe verification is bound to the selected binary: Kiyora records the resolved
path and binary path, SHA-256, contract and backend. An adopted binary launches
or enters setup only when that exact path/hash passed the confirmed probe.
Saving or changing `engine_path` or `engine_backend`, or a probe failure for the
stored path, clears the old verification; the UI hides **Use checked path** after
a failed probe. Setup preview/confirm and setup repair reject an unverified
adopted path with `ENGINE_PROBE_REQUIRED`, and the Services start path refuses to
launch it.

## Managed runtime

A Kiyora-managed stable-diffusion.cpp runtime is installed under
`<data>/stable-diffusion-cpp/` from the pinned upstream release
`leejet/stable-diffusion.cpp` `master-1288-addada6`. Archives are verified by
exact SHA-256 before extraction; extraction rejects unsafe paths and symlinks,
preserves executable bits, and uses staging plus an atomic `current.json`
marker. Assets are selected by host and backend:

| Asset | Host | Backend | Minimum OS |
|---|---|---|---|
| `linux-x86_64-cpu` | Linux x86_64 | CPU | Ubuntu 24.04-compatible |
| `linux-x86_64-vulkan` | Linux x86_64, non-WSL hardware Vulkan | Vulkan | Ubuntu 24.04-compatible |
| `macos-arm64-metal` | macOS arm64 | Metal | macOS 26.0 |

Managed starts bind loopback, pass an API key through a private file
(`KIYORA_SDCPP_API_KEY_FILE`) and pass resolved model roots with matching
preflight checks. Adopted installs are read-only: Kiyora records the path and
never installs into, updates or edits the external tree. Because
`/sdcpp/v1/capabilities` has no server version field, a running or adopted server
must have a recorded version/hash or explicit probe verification; otherwise it
is reported as unverified.

`kiyora setup` (or **Settings → Models**) installs the managed runtime when
stable-diffusion.cpp is selected and no verified runtime is present. The pinned
release is a rolling upstream binary; upgrades require a new pinned release and
checksum set.

With stable-diffusion.cpp suggested, saved or requested, ComfyUI-only checks
(such as a missing `git`, an old NVIDIA driver or ComfyUI's own disk need) do not
block setup, model install or Setup & repair. Its models go to Kiyora's models
folder. That folder's write checks and the model disk checks still apply, and a
model made for the other engine is rejected with `VARIANT_ENGINE_UNSUPPORTED`.

## Profiles and models

Manifests stay ComfyUI's `manifest.json` plus `workflow.json`. A profile opts into
stable-diffusion.cpp with `stable_diffusion_cpp.json`, which declares the native
mode (`img_gen` or `vid_gen`), model slots, engine-specific `requires_models`,
parameter mappings, inputs, LoRA support and defaults. Without a sidecar the
profile is ComfyUI-only (except the engine-independent `remove_bg` utility).
Shipped sidecars cover `sdxl_fast`, `sdxl_photo`, `sdxl_edit`, `flux3_klein`,
`flux3_edit`, `wan_t2v`, `wan_i2v` and `vace_edit`. `sdxl_inpaint`, `upscale`
and Paid profiles stay ComfyUI-only. On stable-diffusion.cpp, `vace_edit` reads
WebM, AVI and WebP video directly; MP4 and other formats also need FFmpeg on the
system.

`GET /api/profiles` reports `engines`, `engine`, `supported`,
`requires_comfyui`, `experimental`, `qualification` and per-engine
availability/missing files. A profile is still one picker entry; engine support
is explicit and never inferred from a ComfyUI graph.

All eight shipped stable-diffusion.cpp sidecars are marked `experimental`
(`qualification: {status: "experimental", live: false}`).
The API exposes the fields, the picker labels
the profile **experimental**, and selecting it shows a warning that it is not yet
live-qualified; a sidecar must record `qualification: {status: "qualified",
live: true}` to clear the marker. `sdxl_fast` offers two model options: the
default SDXL base plus required Lightning LoRA, and the quantized
`sdxl-lightning-gguf` option that maps to
`checkpoints/sdxl_lightning_4step.q4_0.gguf` with no Lightning LoRA. The
quantized GGUF option is listed first, so a low-memory host that installs the
starter keeps using it even when the larger base option is also present. The
`starter-image-sdxl-4step-sdcpp` catalog variant installs only that GGUF file and
makes `sdxl_fast` available on stable-diffusion.cpp. `GET /api/profiles`
exposes `selected_option` and `selected_model`. On stable-diffusion.cpp the
Advanced **Checkpoint** field offers only the model actually selected, so the
advertised defaults work and unhonoured choices are not offered; a job records
`metrics.engine_model`. Reusing a job, applying a saved recipe or generating a
Studio item after switching local engines translates a checkpoint saved on the
other engine to the active engine's default, so a ComfyUI checkpoint runs with
the selected native model and a native-only filename keeps ComfyUI's compatible
checkpoint. A checkpoint neither engine recognises is still rejected.

Native requests resolve LoRA IDs against the server's `/sdcpp/v1/capabilities`
`loras` list, matching primary-root relative paths and `@<root-id>/...` IDs from
extra roots. Required sidecar LoRAs stay in place and user-selected LoRAs are
appended; an unknown LoRA fails with `lora_unavailable`.

Samplers and schedulers match the ComfyUI graphs where upstream supports them:
`sdxl_fast`/`sdxl_edit` use `euler`/`sgm_uniform`, `sdxl_photo` uses
`dpm++2m_sde`/`karras`, `flux3_klein` uses `er_sde`/`simple`, and `flux3_edit`
uses `euler`/`simple`. Wan and VACE use `euler`/`simple` intentionally because
upstream has no `uni_pc`; Wan profiles keep the ComfyUI 24 fps (25 frames) and
VACE keeps 16 fps (33 frames).

Model files reuse the existing read-only sources:

- `KIYORA_MODELS_DIR` remains the only writable root and installation target.
- Extra read-only sources come from `KIYORA_MODEL_PATHS`, `[models].paths` and
  `data/model_sources.json`; there is no separate stable-diffusion.cpp source
  store.
- Kiyora passes resolved roots to an owned `sd-server` after a symlink-escape
  preflight. An adopted server's model folders are never auto-approved or edited;
  its reported folders can be approved read-only like any other detected folder.
- Extra sources count only when the active engine's evidence proves the effective
  search-order match. For stable-diffusion.cpp, owned roots or a verified
  `/sdcpp/v1/model-files` response provide that evidence; unverified or
  unsupported evidence keeps extra sources from counting.
- The quantized starter variant `starter-image-sdxl-4step-sdcpp` is declared for
  `stable_diffusion_cpp` only: `sdxl_lightning_4step.q4_0.gguf` from
  `mzwing/SDXL-Lightning-GGUF`, revision
  `4fe21f71b298e088be341bb6545f6a2df950b5ff`, 2,584,858,432 bytes, SHA-256
  `33cc25b6f5dd121ecf3ad28e35eb38cb21427b7794c53527ceafe2dc3b109f4f`.

## Operations, API and config

`kiyora setup --plan` prints both engines' verdicts, reasons, requirements and
blockers. `kiyora setup --engine comfyui|stable_diffusion_cpp` selects explicitly
and `--engine-path <path>` records an adopted install. `kiyora status` and
`kiyora doctor` report both engines and the active one. `kiyora free` asks the
active engine to release memory; stable-diffusion.cpp has no free endpoint, so
owned servers use a configured weight-residency TTL or a managed restart.
`kiyora logs
stable_diffusion_cpp` (aliases `sdcpp`, `sd`) tails
`<state>/services/stable-diffusion.log`.

Routes: `GET /api/engines` returns the plan, tooltips, requirement rows,
detected hardware, discovery, runtime status and service state.
`POST /api/engines/probe` is the confirmed executing probe described above.
`/api/settings` accepts `engine`, `engine_path` and `engine_backend`.
`/api/health` and `/api/stack` include engine-aware readiness and a
`stable_diffusion_cpp` service. Before a stable-diffusion.cpp job starts,
ComfyUI's resident weights are freed best-effort; before a local ComfyUI job
starts, Kiyora stops an owned stable-diffusion.cpp service so both engines do not
hold memory at once. On restart, interrupted jobs are routed by engine and a
running native stable-diffusion.cpp job is cancelled through `/sdcpp/v1`; if
cancellation is unconfirmed, Kiyora stops an owned stable-diffusion.cpp server.
Every native request has a finite timeout by default, and status polls use a
bounded timeout so a stalled server fails into recovery instead of blocking the
queue. Cancellation is confirmed only from a terminal job status, with brief
status poll failures retried. A submitted job that fails without reaching a
terminal status goes through the same cancel-and-confirm path before the queue
can move on. If cancellation remains unconfirmed, runtime recovery holds the
local job slot until the job reaches a terminal status, HTTP 404/410 shows the
job is gone, or Kiyora proves its owned server process exited. When a submit
request has an unknown outcome (for example, a read timeout) and no job id is
known, the slot stays held while Kiyora stops an owned server; for an external
server it stays held until the operator confirms it stopped. A refused
connection proves the request was never delivered and may release the slot
immediately. During cancellation, however, a refusal or timeout alone is never
proof for an external server Kiyora does not own; the UI's confirmed **Free the
queue** action (`POST /api/jobs/{id}/runtime/release` with `{"confirmed": true}`)
is the explicit escape hatch, and it warns that the server may still be
rendering.

Settings: `KIYORA_ENGINE` / `[engine].id` (`auto`, `comfyui`,
`stable_diffusion_cpp`), `KIYORA_SDCPP_URL`, `KIYORA_SDCPP_COMMAND`,
`KIYORA_SDCPP_BINARY`, `KIYORA_SDCPP_WORKDIR` and
`KIYORA_SDCPP_API_KEY_FILE`, with matching `[stable_diffusion_cpp]` TOML keys.
An explicit config/env engine wins over the stored UI selection; with `auto`,
the stored selection is used, falling back to ComfyUI for backward
compatibility. See [configuration.md](../guides/configuration.md).

Kira, diagnostics and MCP include engine status/requirements, and generation
tools honor the active engine, but engine switching stays in Settings/CLI and
the probe route is never exposed as a Kira or MCP tool.
