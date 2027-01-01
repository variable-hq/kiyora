# Kiyora for agents (MCP)

`kiyora mcp` exposes a running Kiyora to external agents (VS Code, Claude
Desktop, Copilot and others) through the [Model Context Protocol](https://modelcontextprotocol.io).
It is a thin adapter: every tool calls Kiyora's own HTTP API, so validation, the
single-GPU queue, the paid budget ledger and the rating policy are enforced in
one place. The adapter never touches the database or ComfyUI directly. The tool
definitions live in `app/agent_tools.py` and are shared with Kira, which gets the
same tools (minus image fetching) through her own per-turn-token action path
instead of this server.

## Install and run

```bash
pip install 'kiyora[mcp]'   # the MCP SDK is an optional extra
kiyora start                # Kiyora itself must be running
kiyora mcp                  # serve over stdio (what desktop clients launch)
```

`kiyora mcp --transport streamable-http [--port 7861]` serves HTTP at
`http://127.0.0.1:7861/mcp`. It has no authentication of its own, so it refuses
to bind anywhere except loopback.

### Client configuration

VS Code (`.vscode/mcp.json`):

```json
{ "servers": { "kiyora": { "type": "stdio", "command": "kiyora", "args": ["mcp"] } } }
```

Claude Desktop and most other clients:

```json
{ "mcpServers": { "kiyora": { "command": "kiyora", "args": ["mcp"] } } }
```

Add `"env": { "KIYORA_MCP_TOKEN": "…" }` when `KIYORA_UI_TOKEN` is set.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `KIYORA_MCP_URL` | the running UI (`kiyora start -p` is followed) | Where Kiyora listens |
| `KIYORA_MCP_TOKEN` | `KIYORA_UI_TOKEN` | Sent as `X-API-Token` |
| `KIYORA_MCP_ALLOW_PAID` | off | Allow profiles that run on a paid backend |
| `KIYORA_MCP_READ_ONLY` | off | Register only the read tools |
| `KIYORA_MCP_MAX_QUEUE` | `8` | Refuse new work when the queue already holds this many jobs |

## Tools

Read: `kiyora_status`, `kiyora_list_profiles`, `kiyora_models_status`,
`kiyora_model_requirements`, `kiyora_find_model_file`, `kiyora_list_jobs`,
`kiyora_get_job`, `kiyora_wait_for_job`, `kiyora_get_output` (an image,
downscaled), `kiyora_studio_templates`, `kiyora_studio_list_projects`,
`kiyora_studio_get_project` (includes recent `extractions`),
`kiyora_image_palette` (measures dominant colors and the closest preset from
`job:<id>` or `upload:<id>`).

Reload profiles: `kiyora_reload_profiles` (marked as a write so read-only mode
hides it; it only refreshes in-memory profile state and reports availability
changes against the last observed snapshot plus currently available profiles).

Generate: `kiyora_generate`, `kiyora_revise_job`, `kiyora_use_output_as_input`,
`kiyora_cancel_job`.

Studio (draft → lock → produce): `kiyora_studio_create_project`,
`kiyora_studio_add_items`, `kiyora_studio_draft`, `kiyora_studio_lock`,
`kiyora_studio_generate_item`, `kiyora_studio_accept`, `kiyora_studio_extract`.
`kiyora_studio_extract` cuts an object from an item's marked area into Cast
(Local only; wait capped at 120 s). When the wait ends first or filing fails it
returns the job id with `filing: "pending"` or `"failed"`; a call with `job_id`
finishes filing without generating again.

Recipes: `kiyora_list_recipes`, `kiyora_save_recipe` (writes; an update keeps
fields not passed) and `kiyora_studio_apply_recipe` (writes; sets an item's
profile and look without queueing a job).

Palette: `kiyora_studio_set_palette` (writes; sets a project palette or one
scene's override with a palette object, `null` to inherit or `false` for none).
`chat:latest` is unsupported over MCP because there is no chat; it returns an
error saying it is only available in Kira chat.

Generating tools accept `wait_seconds` (up to 600) to return the finished
result in one call. Results carry output URLs and, on the same machine, the
absolute file path.

## Safety model

- **Not exposed:** deleting jobs or projects, stopping or restarting services,
  settings, tokens, and arbitrary file uploads. Those stay in the UI.
- **Model files stay read-only.** `kiyora_models_status`,
  `kiyora_model_requirements` and `kiyora_find_model_file` report the configured
  models root, missing paths and near-misses; they never download, move, link,
  delete or write files or profiles. `kiyora_reload_profiles` only reloads
  profiles and is hidden in read-only mode.
- **Paid is off for agents.** Unless `KIYORA_MCP_ALLOW_PAID=1`, the server refuses any
  request whose resolved profile or backend is not local, including defaults (a revise
  of a paid video, a Studio project's own profiles). When allowed, Kiyora's own budget
  caps still apply.
- **Bounded queue.** Work is refused once the shared queue (every scope) reaches
  `KIYORA_MCP_MAX_QUEUE`; a Studio draft counts every take it would queue, and the
  check and enqueue are atomic across overlapping agent requests.
- **Server-enforced, version-checked.** The adapter sends these limits as headers and
  the server enforces them. Writes are refused against a server that does not report
  support (`GET /api/queue` with `agent_policy`), so an older `KIYORA_MCP_URL` cannot
  silently ignore them.
- **Partial results keep their handles.** A call that queued a job but could not watch
  it, or a draft that queued only some takes, returns the ids and a warning; do not
  resubmit the whole request.
- **Same policy as the UI.** The rating policy, NSFW gate and profile checks run
  server-side; the adapter cannot bypass them.
- **Local by default.** Nothing leaves the machine; stdio has no network surface.
