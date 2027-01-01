# HTTP API

The main HTTP routes, grouped by area.


## API

All paths are relative to `http://127.0.0.1:7860`. If `KIYORA_UI_TOKEN` is
set, send it as `X-API-Token`.

### System and stack

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | app + active engine + LLM + stack status (`engine`, `engines`, `comfy`, `stable_diffusion_cpp`, `llm`) |
| GET | `/api/engines` | both local engine evaluations, tooltips, requirements, detected hardware, discovery, runtime status and services |
| POST | `/api/engines/probe` | confirmed `{engine, path, confirmed:true, timeout?, slow_mount_confirmed?}` probe; cross-origin rejected, and non-loopback binds require `KIYORA_UI_TOKEN`; never exposed to Kira/MCP |
| GET | `/api/stack` | service states, active-engine readiness and summary (`comfy`, `stable_diffusion_cpp`, `llm`) |
| POST | `/api/stack` | `{"action":"start\|stop\|restart\|free","service":"comfy\|stable_diffusion_cpp\|llm","force":false}` |
| GET | `/api/backends` | backends; `?probe=true` to ping each |
| GET | `/api/metrics` | aggregate stats |
| GET | `/api/system` | live GPU utilization/VRAM/temperature and RAM/swap; `gpu_status` is `ok`, `error` or `absent` |
| POST | `/api/profiles/{id}/resolve` | preview preset → width/height/steps for the UI |
| GET | `/api/paid` | monthly pool, spend, remaining, ledger, paid backends |

### Jobs and media

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/jobs` | create a job (`prompt` may be empty when `style` has its own text; optional `style` ≤ 2000 and `style_negative` ≤ 1000 compose with it on the server) |
| GET | `/api/jobs` | list full history (`limit`, `offset`, `status`; returns accurate `total` and `complete: true`) |
| GET | `/api/jobs/{id}` | one job |
| GET | `/api/jobs/{id}/neighbors` | adjacent full-history results (`newer`, `older`, 1-based `position`, `total`; `?mode=all`), policy-filtered off the request loop |
| GET | `/api/jobs/{id}/events` | SSE live progress |
| POST | `/api/jobs/{id}/cancel` | stop a running job (interrupts its ComfyUI prompt; queued jobs are marked cancelled) |
| POST | `/api/jobs/{id}/runtime/recovery` | retry unconfirmed runtime cancellation cleanup while this server owns it |
| POST | `/api/jobs/{id}/runtime/release` | confirmed `{"confirmed": true}` **Free the queue** action for a retained native stable-diffusion.cpp recovery; the server may still be rendering |
| POST | `/api/jobs/{id}/retry` | re-queue; optional `{"revision":"…"}` adds a direction |
| DELETE | `/api/jobs/{id}` | delete a queued/finished job; outputs too unless `?keep_files=true` |
| GET | `/api/jobs/{id}/error` | error artifact |
| POST | `/api/jobs/{id}/upscale` | queue an upscale |
| POST | `/api/jobs/{id}/revise` | use the output as Ref 1; `{"revision":"…","profile":"flux3_edit","reference_ids":["…"]}` (image→FLUX 3 edit, video→VACE) |
| POST | `/api/jobs/{id}/enhance` | remove BG / denoise |
| POST | `/api/jobs/{id}/use-as-input` | feed output back in |
| POST | `/api/uploads` | upload media |
| GET | `/api/uploads` | recent uploads |
| GET | `/api/uploads/{upload_id}` | one policy-visible upload record whose file still exists, used to restore recipe pointers (`404` when the file is missing) |
| GET | `/media/outputs/{job}/{file}` | output file |
| GET | `/media/inputs/{upload_id}` | input file |
| GET | `/media/thumbnails/{job}.jpg` | thumbnail |

### Studio

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/studio/templates` | project templates |
| GET | `/api/studio/palettes` | palette presets, include/avoid limits and default strength |
| GET | `/api/studio/palettes/measure` | `?source=job:<id>\|upload:<id>&count=5` measure dominant image colors and the closest preset; 404 for an unknown id, 400 for non-image media or a bad source |
| GET | `/api/studio/projects` | list with item/job counts |
| POST | `/api/studio/projects` | create `{name, template, settings?}` |
| GET | `/api/studio/projects/{id}` | project, items, take snapshots, cast and `extractions` |
| PATCH | `/api/studio/projects/{id}` | rename, change stage/settings (including `palette`; null clears it) |
| DELETE | `/api/studio/projects/{id}` | delete; jobs kept unless `?keep_jobs=false`; held queued takes are cancelled when a paused project is deleted |
| POST | `/api/studio/projects/{id}/draft` | `{prompt, count, profile?}` creates one item with N takes |
| POST | `/api/studio/projects/{id}/lock` | `{job_id, continue_from?}` sets the anchor |
| POST | `/api/studio/projects/{id}/unlock` | clear the anchor |
| POST | `/api/studio/projects/{id}/batch` | `{prompts, generate?}` add items from lines and optionally queue takes |
| POST | `/api/studio/projects/{id}/run-pending` | `{profile?, params?, item_ids?}` queue pending items; an item's stored profile takes precedence over the request `profile` and the response reports `requested_profile`, `profiles` and `profile_notice` |
| POST | `/api/studio/projects/{id}/batch-pause` | `{paused: true\|false}` hold or release queued Batch Edit takes without stopping the active one; held takes are excluded from queue positions and agent queue limits |
| POST | `/api/studio/projects/{id}/stitch` | join the accepted clips in board order |
| POST | `/api/studio/projects/{id}/export` | `{format: "sheet"\|"zip"\|"mp4"}` accepted takes |
| POST | `/api/studio/projects/{id}/items` | `{items:[…]}` add board items |
| POST | `/api/studio/projects/{id}/items/{item_id}` | update prompt/label/params/refs/cast/profile |
| DELETE | `/api/studio/projects/{id}/items/{item_id}` | remove an item |
| POST | `/api/studio/projects/{id}/items/{item_id}/recipe` | `{recipe_id}` apply a saved recipe's profile and look to the item |
| POST | `/api/studio/projects/{id}/items/{item_id}/generate` | produce a take |
| POST | `/api/studio/projects/{id}/items/{item_id}/accept` | `{job_id}` keep a take |
| POST | `/api/studio/projects/{id}/items/{item_id}/retry` | re-queue |
| POST | `/api/studio/projects/{id}/items/{item_id}/revise` | `{revision}` revise the accepted take |
| POST | `/api/studio/projects/{id}/items/{item_id}/extract` | `{target, name?, profile?}` queue a Local-only cut-out job from the item's marked area; needs the `postprocess` extra |
| POST | `/api/studio/projects/{id}/assets` | `{name, role, prompt?, job_id?\|upload_id?}` add cast; an extraction `job_id` defaults `role` to `prop`, `name` to the extraction name made unique and `prompt` to the target, and repeat filing is idempotent |
| POST | `/api/studio/projects/{id}/assets/{asset_id}` | edit name/role/prompt/negative |
| DELETE | `/api/studio/projects/{id}/assets/{asset_id}` | remove a cast member and detach it |
| POST | `/api/studio/import-sessions` | turn legacy session tags into projects |

`GET /api/studio/projects/{id}` returns `extractions`: the newest 20
`studio-extract` jobs plus every older unfiled success, each
`{job_id, item_id, target, name, status, error, output_url, filed, asset_id}`.

### Profiles and LoRAs

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/profiles` | profiles with availability, `engines`, `engine`, `supported`, `requires_comfyui` and per-engine `engine_availability`; `engine=` may select the active evaluation (`?mode=`, optional `?backend=`) |
| POST | `/api/profiles/reload` | re-read `workflows/` and invalidate model scans |
| GET | `/api/models/inventory` | read-only configured/reported/approved source inventory; `?full=1&cursor=` pages the complete listing |
| GET | `/api/models/sources` | configured and UI-approved read-only sources with renderer visibility and scan state |
| POST | `/api/models/detect` | bounded discovery of candidate folders from the active local engine (ComfyUI or stable-diffusion.cpp evidence) and common locations |
| POST | `/api/models/sources/preview` | validate a proposed path/category mapping without scanning or persisting |
| POST | `/api/models/sources` | add a read-only source and start its complete inventory scan |
| DELETE | `/api/models/sources/{id}` | remove a UI-managed source (configured entries cannot be removed) |
| POST | `/api/models/sources/{id}/rescan` | start a fresh complete inventory scan |
| GET | `/api/models/scans/{scan_id}` | scan progress and completion state |
| POST | `/api/models/scans/{scan_id}/cancel` | cancel an in-flight scan and discard partial results |
| POST | `/api/models/open` | open the models root, a known folder or an approved source in the file manager |
| GET | `/api/loras` | catalogue (`?profile=`) |
| GET | `/api/loras/suggest` | suggestions (`?profile=&prompt=`) |

### Recipes and sessions

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/recipes` | list |
| POST | `/api/recipes` | create/update (`profile` required; optional `prompt` starter, `style` ≤ 2000, `style_negative` ≤ 1000, `negative`, presets, params, LoRAs, references; legacy `prompt_suffix` accepted as a deprecated alias for `style`) |
| DELETE | `/api/recipes/{id}` | delete |
| POST | `/api/recipes/from-job/{id}` | save a job as a recipe (uses the job's `params.style` user part when present) |
| GET | `/api/sessions` | grouped sessions |
| PATCH | `/api/sessions/{name}` | rename/move the tag: `{"name":"new"}` |
| DELETE | `/api/sessions/{name}` | remove the tag from its jobs (jobs are kept) |
| POST | `/api/sessions/{name}/stitch` | stitch a session's clips |
| POST | `/api/stitch` | stitch explicit `job_ids` |

Recipes store and return canonical `style` and `style_negative` fields.
`GET /api/recipes`, `POST /api/recipes` and `POST /api/recipes/from-job/{id}`
also return the deprecated `prompt_suffix` compatibility field with the current
`style` value when the Style has no `{prompt}` placeholder; responses for a
template Style omit `prompt_suffix` because a legacy suffix cannot represent
template substitution. Legacy `prompt_suffix`-only request payloads still
create and update recipes, and existing `prompt_suffix` recipe data loads as
`style` without being rewritten. When both `style` and `prompt_suffix` are sent,
`style` takes precedence, including an explicitly empty `style` clearing the
Style. Stored recipe records never contain the duplicate `prompt_suffix` field.

### Settings and notifications

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/settings` | public settings (including engine selection, adopted paths and probe verification metadata) |
| PUT | `/api/settings` | update; accepts `engine` (`comfyui` or `stable_diffusion_cpp`), `engine_path` and `engine_backend` |
| DELETE | `/api/settings/{key}` | clear a secret |
| POST | `/api/settings/test/discord` | test webhook |
| POST | `/api/settings/test/telegram` | test bot |
| POST | `/api/webhooks/test` | test a callback URL |

### Assistant and intake

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/chat/status` | availability, boot id, models, agents |
| GET | `/api/chat/models` | curated model selector |
| POST | `/api/chat` | streamed assistant reply (SSE) |
| POST | `/api/chat/cancel` | stop an in-flight reply |
| GET | `/api/chat/context` | measured context usage |
| GET | `/api/chat/suggestions` | job-derived prompt chips (latest failure, rerun streak) |
| POST | `/api/chat/compact` | summarise older context now |
| POST | `/api/prompt/enhance` | rewrite a prompt via the local LLM |
| POST | `/api/intake` | external media intake |

### Example

```bash
curl -X POST http://127.0.0.1:7860/api/jobs \
  -H 'Content-Type: application/json' \
  -d '{"profile":"sdxl_fast","prompt":"a red fox in snow","params":{"width":1024,"height":1024}}'
```
