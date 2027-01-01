# Kira (assistant)

Reference for the in-app assistant: agents, sandbox, tools, landing, context and
response style. `AGENTS.md` points here.

The **Assistant** tab (`/api/chat`) opens **Kira**, Kiyora's studio assistant.
Kira wraps the local `opencode` CLI with two agents:

- `kira-guide` — live UI and stack only; no repository, no shell, no logs, web
  fetch limited to an allowlist of documentation sites. Prefers the configured
  free-compatible model (`opencode/deepseek-v4.1-flash-free` by default, 200k
  context, $0) when OpenCode offers it.
- `kira-admin` — read-only repository inspection, or a writable clone in
  Workspace; selected only when the UI's Admin toggle is on. Prefers the configured
  paid model (`opencode-go/deepseek-v4.1-flash` by default, 500k window, compacts
  at 400k) when available.
- `kira-prompt` — tool-free prompt rewriter, used for Enhance when OpenCode is the
  selected assistant provider; one-shot, no chat state.

Kiyora reads available models from OpenCode (`GET /api/model` through
`opencode api`, scoped to the Kiyora assets directory) and offers them in the
drawer selector, with the built-in Flash pair as fallback if discovery fails.
Provider connections and sign-in stay in OpenCode: add providers with
`opencode auth login`, `/connect` in OpenCode, or the provider's environment key,
then refresh the model list (Settings → Assistant → Save and test connection).
Kiyora stores no OpenCode credentials. Model metadata supplies context limits,
vision support and tool support per model; models without tool support stay
selectable but disable Admin/Workspace.

Model billing for these agents is separate from GPU spend. Kira's typed tools
cannot enqueue paid GPU jobs; paid generation stays a UI decision behind its
confirmation (`paid_confirm`, on by default).

**Modes and sandbox.** When bubblewrap is available and `KIYORA_CHAT_SANDBOX` is
`auto` (default) or `strict`, `app/sandbox.py` wraps each interactive Chat run in
`bubblewrap` and adds `--standalone`, because the default CLI delegates tool
execution to OpenCode's shared service, which would sit outside the namespace.
The one-shot Enhance rewrite (`ChatManager.rewrite_prompt`, ephemeral) skips policy
resolution, so it is neither wrapped nor subject to the `strict` check; its
`kira-prompt` agent denies every action instead. Three layouts apply to Chat under
bubblewrap:

- **Guide** (Admin off) runs from a staged runtime under
  `~/.local/share/kiyora/guide/<session>` containing only `kira-guide`, the
  skills, the action plugin and the live `data/chat` snapshot. The repository,
  `.git`, the database, the models and every shell/interpreter binary are
  absent or masked, so Guide can answer from the UI state and catalogue but
  cannot read code.
- **Admin** (Admin on, Workspace off) mounts the real repository (including
  `.git`), `data/` and the models read-only. Shell is available for inspection,
  but every write fails with `EROFS`, and the prompt asks for a patch instead.
- **Workspace** (Admin + Workspace) clones the repo per chat with
  `git clone --dissociate` under `~/.local/share/kiyora/workspaces/<session>`,
  removes `origin`, checks out `kira/<session>`, and mounts only the clone
  writable; `data/` is mirrored read-only. The clone starts at `HEAD`, so
  uncommitted changes in the real tree are not visible.

OpenCode's `worktree/`, `repos/`, `snapshot/` and `shell/` stores are masked in
every mode; only the session database is writable. Under bubblewrap, `~/.ssh`,
`~/.aws`, `~/.gnupg`, `~/.config/gh`, `~/.docker`, `~/.kube`, `~/.netrc` and
`/mnt/c|d|e` are masked, and PID/IPC/UTS are unshared. The mask covers credential
directories only: Admin can still read repo files such as `.env`.
`KIYORA_CHAT_SANDBOX` is `auto` (default), `strict` (refuse to run without
bubblewrap) or `off`; `KIYORA_CHAT_GUIDE_DIR` moves the staged root. The namespace
confines the filesystem, not the network: Kira can still call Kiyora's own HTTP API
and ComfyUI on localhost, and the model API needs egress.

**Without bubblewrap.** With `off`, or `auto` when bubblewrap is missing, no
filesystem policy applies. Guide runs from its staged directory, which is a working
directory rather than a boundary. Admin runs with the Kiyora process's own
permissions, and its tool calls are auto-approved (`--auto`). `strict` refuses to
run in this state.

**Actions.** `.opencode/plugins/kiyora` registers typed tools: `kiyora_status`,
`kiyora_doctor`, `kiyora_logs`, `kiyora_start`, `kiyora_free`, `kiyora_retry`. They call
`POST /api/chat/action` with a per-turn token injected into the child
environment, so Kira repairs services itself without a shell. `stop` and
`restart` stay in Settings → Services because they kill in-flight work.
`stack.start()` runs `ensure-models.sh` when the model disk is missing, so a
detached VHDX is re-attached before the health check.

The plugin also registers the Studio/generation and model-onboarding tools,
fetched per turn from
`GET /api/chat/action/tools` (token-gated). They are defined once in
`app/agent_tools.py`, shared with `kiyora mcp`, and run as `POST /api/chat/action`
with `{op: "kiyora_<tool>", args: {...}}`, in-process over `httpx.ASGITransport`
so they hit the same public API. Kira's limits (`actions.KIRA_TOOL_SETTINGS`): no
paid profiles, queue cap 8, waits capped at 120 s, `source="kira"`. Guide and Admin
both get them; delete, settings, uploads and stack stop/restart are not tools. When
adding a tool, add its name to `kira-guide.md` permissions (a test enforces it).

Model onboarding is read-only and uses `kiyora_models_status`,
`kiyora_model_requirements`, `kiyora_find_model_file` and
`kiyora_reload_profiles`. They report the configured models root, reported
folders, missing profile paths, near-misses and reload results; they never
download weights, move or link files, write profiles or accept arbitrary paths.
`kiyora_reload_profiles` compares against the last observed availability
snapshot, reports currently available profiles, and is marked as a write so MCP
read-only mode hides it. Recipe tools are `kiyora_list_recipes`,
`kiyora_save_recipe` (an update keeps fields not passed; empty strings clear
optional text) and `kiyora_studio_apply_recipe` (sets one item's profile and look
without queueing a job). Palette tools are `kiyora_image_palette` (read; measures
dominant colors and the closest preset from `chat:latest`, the image in the
current message, or from `job:<id>` or `upload:<id>`) and
`kiyora_studio_set_palette` (write; sets a project's palette, or one scene's
override, using an object, `null` to follow the project or `false` for none).
`chat:latest` is bound to the current turn's attachment token, never an earlier
turn; without an attachment it returns 400, and a pruned file returns 410. MCP
has no chat, so `chat:latest` is refused there.

`kiyora_studio_extract` cuts an object out of an image item's marked area into a
Cast member. It uses the item's saved area (no whole-image fallback), waits up to
120 s, and files the result itself when the job finishes; otherwise it returns the
job id with `filing: "pending"` and a later call with `job_id` finishes the filing
without generating again. Extract is Local only for every caller.

`kiyora ask` uses the same Guide agent and is therefore UI-only; `kiyora ask --admin`
is the terminal path that can read the repo.

**Landing.** `kiyora kira list` shows the clones; `kiyora kira land <session>`
fetches the `kira/<session>` branch into the real repo and prints the diffstat.
The clone has no remote; never run its hooks on the host.

Kira's name and role live in `ASSISTANT_IDENTITY` (`app/chat.py`) and are
exposed by `GET /api/chat/status`, so the drawer and both prompts agree. The
voice is a Creative Director who also knows the machinery: warm and idea-forward
for prompts and style questions, precise for operations. Guide and Admin share
the personality; only capability and caution change.

Four project skills load on demand: `prompt-craft` (styles, lighting, lens,
profile patterns, Studio sequences and cast), `comfy-troubleshooting` (failures,
OOM, LoRA mismatches), `model-selection` (profiles, LoRAs, presets, recipes,
missing/custom model files) and `style-and-palette` (turns an image or
description into a recipe Style or Color palette, then offers to save or apply
it).
`data/chat/catalog.json` is regenerated before each message with the full
profile fields/defaults, a bounded `models` inventory block (configured root,
reported folders, missing profiles, warnings, files/near-misses and recent failed
operations), LoRA catalogue, saved recipes (including style and style
negative), and the Studio templates plus a bounded summary of recent projects
(stage, anchor, board counts, cast); `settings.studio_notes` is the owner's
stable preference list. The browser snapshot carries `recipe` (`id`, `name` and
`style` for the active Create recipe), `studio.palette` for the project and
`studio.selected_item.style` and `studio.selected_item.palette` (`project`,
`none` or the custom palette) for the selected scene.

`docs/assistant-map.md` is a curated module/API/UI index loaded through
`instructions` in `.opencode/opencode.json`, on top of `AGENTS.md`. The drawer's
model selector and the Assistant settings datalist are server-validated by
`GET /api/chat/models`; `models_source` reports whether the catalog came from
OpenCode or from the built-in fallback.

**Enhance prompt** uses the same assistant provider as Chat
(`Settings → Assistant → Provider`): Qwen Local by default, or OpenCode or an
OpenAI-compatible endpoint when selected. A provider failure returns an error and
keeps the original prompt; there is no automatic fallback to another provider. The
stored `prompt_enhance_engine` value is metadata only and does not choose a
provider.

Both agents receive live UI state from `data/chat/ui-state.json` (including
`settings.nsfw_enabled` and a smaller bounded `models` inventory block) and
optional user-shared images: a screen capture, a
pasted image, or an attached JPEG/PNG/WebP file. Reusable prompts and commands
are emitted in fenced code blocks; the drawer adds a **Copy** button that writes
the exact text, preserving spacing and newlines. The snapshot also carries a
bounded `elements` list of visible controls (id, label, value, disabled, panel),
the open panel/tab, and a `studio` block for the open project (stage, anchor,
board items, selected item with its `area` as `{shape, w, h, stale}` and never
its outline points, cast, the 5 newest `extractions` as `{target, name, status}`,
last export), so Kira can answer sequence and continuity questions without
reading the page. Each message carries a one-line
`[mode: guide|admin · nsfw: … · sandbox: …]` banner, so the assistant never has
to read the file to know its mode; the UI shows the mode the server applied, and
the Admin and Workspace toggles are stored in settings (`chat_admin`,
`chat_workspace`) so they survive reloads and restarts.
Answers may deep-link to `/?panel=settings&tab=services`,
`/?view=studio&project=<id>`, `/?panel=studio&tab=recipes` (opens the Create
recipes tray), `/?job=<id>`, `/?chat=1` and `/?chat=1&ask=<text>` (prefills the
drawer without sending); the UI applies these
on load and keeps the address bar in sync.

The drawer shows measured context usage and a **Compact** action. OpenCode's
`compaction` config uses a 20% buffer, so the built-in free model fires at 160k of
its 200k window and the paid model at 400k of its 500k window (100k reserve for
the prompt and the summary request). Discovered models use their reported input
or context limit with the same 20% buffer. Kiyora's pre-flight queues a steered
compaction at the same thresholds before sending, keeping the last 12k tokens.
`GET /api/chat/context` reads usage and `POST /api/chat/compact` compacts now.

Each app process exposes a `boot_id` from `/api/chat/status`; a change makes the
drawer discard its stored session and transcript, so **every Kiyora restart starts
a fresh assistant session**. **Stop** calls `POST /api/chat/cancel` with the
request id, kills the `opencode run` process group and interrupts the OpenCode
session. It only stops processing: the partial reply stays marked as stopped and
the composer is immediately free for the next prompt. App-spawned sessions use
`--archived`, so they stay out of the terminal session list. Keep `AGENTS.md`
and `docs/assistant-map.md` accurate: they are the assistant's primary map.

Response style for both: answer first; default to 1–3 short paragraphs or up to
5 bullets (under ~150 words); one recommendation; give the exact next step; no
filler, recap, closing pleasantries, or closing offers; do not narrate checks.
For creative asks, Kira may use 2–3 named directions with starter prompts, then
pick one and ask a single narrowing question. Errors and destructive actions
stay terse and warm-free. Go longer only when the user asks or safety requires
it.

## Configuration

```ini
KIYORA_CHAT_MODEL_GUIDE=opencode/deepseek-v4.1-flash-free
KIYORA_CHAT_MODEL_ADMIN=opencode-go/deepseek-v4.1-flash
KIYORA_CHAT_VISION_MODEL=    # optional image fallback; empty = selected model
KIYORA_CHAT_AGENT_GUIDE=kira-guide
KIYORA_CHAT_AGENT_ADMIN=kira-admin
KIYORA_CHAT_ADMIN=1          # 0 forces guide mode server-side
KIYORA_CHAT_TIMEOUT_S=300
KIYORA_CHAT_MAX_IMAGE_MB=10
KIYORA_OPENCODE_BIN=~/.opencode/bin/opencode
```

The wrapper shells out to `opencode run --format json` per message, streams text
and tool events over SSE, and keeps the session id so follow-ups have context.
Chat history also lives in `localStorage`; **Clear** drops both, and a Kiyora
restart starts a new session. The server validates the requested model against
OpenCode's effective catalog (live, or the built-in Flash pair when discovery is
unavailable); a valid empty catalog replaces stale live models but failed reads
keep the last known live list. The guide and admin defaults apply only when
OpenCode offers them; otherwise Guide prefers a free tool-capable model and
Admin uses the first tool-capable model. The operator Admin policy stays
separate from a selected model's tool capability: switching models reconciles
the Admin/Workspace controls immediately, and models with paid cache pricing
are not marked free.

The assistant reads the effective `settings.nsfw_enabled` value from the live
UI state. With it off, it keeps answers non-explicit. With an explicit advanced
opt-in, lawful adult content is allowed; it still refuses sexual content
involving minors, non-consensual imagery and illegal content.
