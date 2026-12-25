# Profiles, Local/Paid, data and API

Reference for what Kiyora can generate, how the Local and Paid scopes behave, where
runtime data lives and the main HTTP routes. `AGENTS.md` points here.

## Profiles

| ID | Kind | Description |
|---|---|---|
| `sdxl_fast` | image | **SDXL (Fast)**; SDXL + Lightning, 1024², fastest |
| `sdxl_edit` | image edit | **SDXL (Edit)**; SDXL + Lightning img2img, Edit strength dial |
| `sdxl_photo` | image | **SDXL (Juggernaut)**; standard Juggernaut Ragnarok checkpoint |
| `flux3_klein` | image | **Flux 3 Klein**; FLUX 3 Klein int8, 16-step T2I |
| `flux3_edit` | image edit | **Flux 3 Klein (Ref)**; FLUX 3 Klein reference edit |
| `wan_t2v` | video | **Wan 2.2 (T2V)**; Wan 2.2 TI2V-5B text-to-video |
| `wan_i2v` | video | **Wan 2.2 (I2V)**; Wan 2.2 TI2V-5B image-to-video |
| `wan_t2v_paid` | video | **Wan 2.2 14B**; Wan 2.2 A14B high/low-noise text-to-video on a paid backend |
| `wan_i2v_paid` | video | **Wan 2.2 14B (I2V)**; same A14B pair, image-to-video on a paid backend |
| `wan_t2v_paid_fast` | video | **Wan 2.2 14B (Fast)**; same A14B pair with 4-step LightX2V LoRA pair baked in, CFG 1.0 |
| `wan_i2v_paid_fast` | video | **Wan 2.2 14B (I2V Fast)**; 4-step LightX2V image-to-video on a paid backend |
| `vace_edit` | video edit | **Wan VACE (Edit)**; Wan 2.1 VACE restyle/edit |
| `vace_edit_paid` | video edit | **Wan VACE 14B**; Wan 2.1 VACE 14B restyle/edit on a paid backend; Paid video revise default |
| `remove_bg` | utility | **Remove BG**; rembg on CPU, image → RGBA PNG |
| `upscale` | utility | **Upscale**; Real-ESRGAN 2×/4× |

A profile becomes available when every path in `requires_models` exists under
`KIYORA_MODELS_DIR` or an approved read-only source visible to the active local
engine's renderer evidence. Adding a ComfyUI profile requires only the two JSON
files; a profile can also run on stable-diffusion.cpp when it has an optional
`stable_diffusion_cpp.json` sidecar (or is the engine-independent `remove_bg`
utility). Shipped sidecars cover `sdxl_fast`, `sdxl_photo`, `sdxl_edit`,
`flux3_klein`, `flux3_edit`, `wan_t2v`, `wan_i2v` and `vace_edit`; all eight are
marked `experimental` (`GET
/api/profiles` reports `experimental` and `qualification`). `sdxl_inpaint`,
`upscale` and all Paid profiles remain ComfyUI-only. See
[local-engines.md](local-engines.md).

**Local vs Paid.** The profile picker lists Local profiles first and Paid profiles
beneath them; a Paid profile carries a gold coin chip and Generate shows its cost
estimate. There is no scope switch. A job's mode follows the backend it actually
ran on: `local`
is this machine, `paid` is any remote backend including the unmetered
`standard` tier. `GET /api/jobs`, `/api/metrics`, `/api/profiles`,
`/api/sessions`, `/outputs` and `/metrics` accept `?mode=local|paid`; absent
means `local` on the API, while the UI lists every job (`mode=all`). The session stitch, rename and clear actions take the same
scope. `GET /api/modes` reports whether an enabled remote backend
exists; with none, Paid profiles are disabled and point to **Settings → Paid**. The shipped
`paid-gpu` entry is a disabled Vast.ai stub; adding/enabling a backend in
`backends.json` requires a Kiyora restart. **Settings → Paid** lists the paid
backends with a **Test** probe, the last five ledger rows and the
confirm-to-spend toggle; `GET /api/backends/{id}/probe` returns ComfyUI version,
GPU, VRAM and latency. The paid ledger still follows `tier: paid`, independently
of the mode a job is listed under.
Telegram's profile picker stays on Local profiles so an inbound caption cannot
spend without confirmation; explicit API callers can still name a Paid profile.
The Paid Wan profiles use
the A14B high/low-noise pair and split the step count across two samplers via
the manifest's `derived` block; the local 5B profiles are untouched.

## Data and API

Runtime data: `data/inputs`, `data/outputs/<job_id>/` (Studio jobs use
`data/outputs/<project-slug>-<job-id>/`), `data/thumbnails`,
`data/logs` (rotating app log and JSONL events), `data/kiyora.db`,
`data/chat/ui-state.json`, `data/chat/catalog.json` and `data/chat/screens/`.
A managed stable-diffusion.cpp runtime lives under
`data/stable-diffusion-cpp/`; its API key file and service logs live under the
resolved state directory. Error artifacts live in `data/logs/errors/`.

Key API routes: `GET /api/health`, `GET /api/engines`,
`POST /api/engines/probe` (confirmed, local-only security rules),
`GET /api/profiles`, `POST /api/jobs`,
`GET /api/jobs/{id}/events` (SSE), `POST /api/uploads`, `GET /api/metrics`,
`GET|PUT /api/settings` (including engine selection), `GET /api/modes` (Local/Paid availability),
`POST /api/prompt/enhance`, `POST /api/intake`,
`POST /api/stack` (start/stop services), `POST /api/restart` (restart the app),
`POST /api/stop` (stop the app; `force` interrupts active jobs),
`GET /api/studio/templates`, `GET|POST /api/studio/projects`,
`GET|PATCH|DELETE /api/studio/projects/{id}`,
`POST /api/studio/projects/{id}/{draft|lock|unlock|items|batch|stitch|export}`,
`POST /api/studio/projects/{id}/items/{item_id}/{generate|accept|retry|revise}`,
`POST /api/studio/projects/{id}/assets`,
`POST|DELETE /api/studio/projects/{id}/assets/{asset_id}`,
`POST /api/studio/projects/{id}/pins` and
`DELETE /api/studio/projects/{id}/pins/{upload_id}`,
`POST /api/studio/import-sessions`,
`GET /studio-samples/<path>` (template preview media),
`POST /api/chat` (assistant stream),
`POST /api/chat/action` (typed stack and Studio actions), `GET /api/chat/action/tools`,
`GET /api/paid` (pool/spend/paid backends), `GET /api/backends/{id}/probe`
(one backend's ComfyUI health), `GET /api/system` (GPU/RAM),
`GET /api/docs` (README + paths), `GET /outputs` (browser gallery of results),
`GET /metrics` (detailed metrics page),
`POST /api/outputs/open` and `POST /api/outputs/{job_id}/open` (reveal a folder
in the machine's file manager),
`POST /api/profiles/{id}/resolve` (preset → dimensions preview).
Job actions: `POST /api/jobs/{id}/cancel` (stop; removes a queued prompt or
interrupts the owned running prompt), `POST /api/jobs/{id}/retry`
(optional `{"revision":"…"}`), `POST /api/jobs/{id}/revise` (use the output as
Ref 1; optional `profile` and `reference_ids`), `POST /api/jobs/{id}/upscale`,
`POST /api/jobs/{id}/favorite` (set the job-level favorite with
`{"favorite": true|false}`; `GET /outputs?favorites=1` and
`GET /api/gallery?favorites=true` filter by it, and `POST /api/gallery/bulk`
accepts `favorite`/`unfavorite`), `DELETE /api/jobs/{id}` (remove/delete).
Reference inputs are ordered upload ids in `jobs.inputs` (`input_id` mirrors index 0); `flux3_edit` caps at 2.
Recipes store reference kinds, names and optional `upload_id` pointers, not copied image bytes.
