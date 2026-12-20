# Assistant improvements — implementation plan

Status: **Phase 1 implemented; Phases 2–3 pending.** Temporary reference; delete
this file when all phases are complete. Keep it updated as phases land.

Last updated: 2026-12-13

## Progress

- [x] Phase 1 — curated map, model switching, boot reset, stop/interrupt.
- [x] Phase 2 — structured UI snapshot and deep links (generated repo map
  deferred; the curated map is sufficient).
- [x] Phase 3 — context meter, manual compact, pre-flight enforcement.


## Goals

1. Give the assistant enough pre-loaded repo/UI context to answer without
   rediscovering the project every message.
2. Let the UI interrupt an in-flight prompt so the assistant is immediately free
   for the next one.
3. Enforce compaction at a sane threshold.
4. Guarantee a fresh assistant session after a Kiyora restart.
5. Allow model switching; guide mode defaults to DeepSeek V4.1 Flash Free.
6. Let the assistant point at, and link to, UI locations quickly.

## Current behaviour (verified)

- OpenCode auto-loads `AGENTS.md`; the guide agent can `read`, `glob` and `grep`.
- Every message writes `data/chat/ui-state.json` with services, profiles, recent
  jobs, active job, settings and 4k chars of visible UI text.
- The guide mode banner currently says *“no file paths, code, endpoints or repo
  internals”*, which works against repo-grounded answers.
- Session ID and the last 40 messages persist in `localStorage`; OpenCode keeps
  the session server-side. **A Kiyora restart does not start a fresh session.**
- `ChatManager` runs `opencode run --format json --agent … --model …` per
  message, kills the process group in `finally`, but exposes no cancel route.
- OpenCode auto-compaction is on by default but Kiyora configures nothing and
  shows nothing.
- Model catalog (local): free `opencode/deepseek-v4.1-flash-free` — 200k context,
  text+image input, tools, $0 — and paid `opencode-go/deepseek-v4.1-flash` —
  1M catalog window, capped to 500k in config. A paid `--model` is already
  passed per run.

## Locked decisions

- **Compaction:** fire at **160k tokens (free)** and **400k (paid)**, with the
  last **12k tokens** kept beside the summary. `.opencode/opencode.json` gives
  the paid model a 500k window and sets `buffer: "20%"`, so OpenCode compacts
  both tiers at 80% of their window (160k of 200k, 400k of 500k). Kiyora's
  pre-flight enforces the same triggers, leaving 100k of paid reserve for the
  in-flight prompt and the summary request.
- **Un-send = interrupt only.** No session revert, no context rewind. Stop the
  run, keep the partial reply marked as stopped, and free the assistant
  immediately for the next prompt.
- **Repo context:** static curated map first; generated repo index is optional.
- **Models:** curated selector (free + paid Flash) even if the API returns the
  full catalog.
- **Guide model:** `opencode/deepseek-v4.1-flash-free`.
- **Admin model:** `opencode-go/deepseek-v4.1-flash`.
- **Sessions:** new session whenever Kiyora’s server restarts.

---

## Phase 1 — context, models, sessions, stop

### 1.1 Curated repo/UI map

New `docs/assistant-map.md`, registered in `.opencode/opencode.json`:

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "instructions": ["docs/assistant-map.md"],
  "compaction": {
    "auto": true,
    "background": true,
    "keep": { "tokens": 12000 },
    "buffer": "20%"
  }
}
```

Map contents (keep under ~120 lines):

- module → responsibility table (`app/*.py`, `workflows/`, `static/`, `templates/`)
- API route groups with the few endpoints that matter for diagnosis
- UI element IDs and panel names (`#settings-modal`, `#view-studio`,
  `#chat-drawer`, `#profile`, `#prompt`, `#btn-generate`, history/result IDs)
- data layout (`data/inputs`, `outputs/<job_id>`, `logs/errors`, `chat/ui-state.json`)
- “where to change X” recipes (add a profile, change presets, add an endpoint,
  tune the assistant)
- explicit “read first” list (`AGENTS.md`, this map, the matching module)

Also revise the guide banner in `app/chat.py` to allow repo specifics:

> `[mode: guide — read-only. Cite real files, endpoints and UI labels; quote code only when asked. nsfw: …]`

### 1.2 Model switching

- Implemented as a curated constant (`CURATED_MODELS` in `app/chat.py`) rather
  than probing the live 23-model catalog at runtime. This keeps the selector
  deterministic and offline-safe; `GET /api/chat/models` returns the two tiers:
  ```json
  {"models": [{"id": "opencode/deepseek-v4.1-flash-free", "name": "DeepSeek V4.1 Flash Free",
               "provider": "opencode", "free": true, "context": 200000,
               "image": true}]}
  ```
- `ChatRequest.model: str | None`; validated against the curated ids. Unknown
  ids fail with an SSE error rather than reaching the CLI.
- Defaults: guide = free, admin = paid. Remember the user’s choice in
  `localStorage` (`kiyora_chat_model`), not the DB.
- Drawer header: compact `<select id="chat-model">`, populated from the endpoint;
  show `free`/context in the option label. Pass `--model` per run.
- Screenshots: use the selected model when it accepts images; otherwise fall back
  to a validated `KIYORA_CHAT_VISION_MODEL`, then the mode default.
- Update `kira-guide.md` frontmatter to the free model so terminal `kiyora ask`
  matches the in-app guide.

### 1.3 Fresh session after restart

- Generate `BOOT_ID = uuid4().hex` when the app process starts.
- `/api/chat/status` returns `boot_id`.
- Frontend stores it with the chat snapshot; on load **and before each send**,
  compare. On mismatch: clear `sessionId`, transcript and stopped markers.
- Add `--archived` to app-spawned `opencode run` so Kiyora chats stay out of TUI
  session lists.

### 1.4 Stop / interrupt

Server:

- `ChatManager.stream` emits `{"type": "start", "request_id": "..."}` first and
  tracks `request_id → {process, session_id}`.
- `POST /api/chat/cancel` with `{"request_id": "..."}`:
  1. `killpg(pid, 15)`, then 9 after a short grace period.
  2. `opencode api post /api/session/<session_id>/interrupt` (the CLI process
     alone may not stop the shared service).
  3. Return quickly; cleanup continues in the request task.
- Keep the existing client-disconnect cleanup.

Frontend:

- While busy, the send button becomes **Stop** (keep both buttons; disable Send).
- Use an `AbortController`; Stop calls `/api/chat/cancel` and aborts the reader.
- Mark the partial assistant bubble `stopped`; set `busy = false` immediately so
  the next prompt can be typed.
- No revert/re-send; the turn remains in OpenCode history and in the transcript.

Acceptance: pressing Stop during a long answer ends the stream within ~1s, frees
the composer, and the next message receives a normal response.

### Phase 1 files

`docs/assistant-map.md`, `.opencode/opencode.json`,
`.opencode/agents/kira-guide.md`, `app/chat.py`, `app/config.py`,
`app/schemas.py`, `app/main.py`, `static/app.js`, `static/app.css`,
`templates/index.html`, `tests/test_chat*.py`.

---

## Phase 2 — faster UI navigation

### 2.1 Structured UI snapshot — implemented

`chatUiElements()` in `static/app.js` collects up to 120 visible controls.
Text inputs omit their values (prompts are already summarised separately), and
password/secret-named fields never include a value. `chatUiSnapshot()` adds
`elements` and `open_tab` beside the existing `open_panel`.

Original shape:

Extend `chatUiSnapshot()` with a bounded list of visible controls:

```json
{"elements": [{"id": "btn-generate", "tag": "button", "label": "Generate",
               "value": null, "disabled": false, "panel": "main"}],
 "open_panel": "settings", "open_tab": "services"}
```

Limit to ~120 controls, skip hidden nodes, truncate labels. Keep the existing
`visible_text` fallback.

### 2.2 Deep links — implemented

`applyDeepLink()` runs after startup and opens the requested job/panel/chat.
`updateUrl()` keeps the address bar in sync with `replaceState` (no extra back
button entries): opening/closing a panel, opening a Studio project, selecting a
job, and opening/closing the drawer all update the query string.

Supported forms:

- `/?panel=settings` and `/?panel=settings&tab=services`
- `/?view=studio&project=<id>` (and the legacy `/?panel=studio&tab=recipes`)
- `/?job=<id>` — render that history item
- `/?chat=1` — open the drawer

Assistant answers can then include links such as
`[Open Services](/?panel=settings&tab=services)`. No new model tooling required.

### 2.3 Optional generated repo map — deferred

The curated map plus the structured control list has been sufficient; build this
only if answers still need repeated broad greps.

- `app/repomap.py` builds `data/chat/repo-map.md`: file tree, classes/functions
  with line numbers, FastAPI route table, workflow ids.
- Refresh when source mtimes change; reference it from the message banner.
- Keep `docs/assistant-map.md` as the reliable baseline.

---

## Phase 3 — context meter and compaction enforcement

### 3.1 Thresholds — implemented

OpenCode config lives in `.opencode/opencode.json`; the paid threshold lives
in `COMPACT_AT` in `app/chat.py`.

- Free (200k): compact at **160k**, leaving 40k of reserve.
- Paid (500k): compact at **400k**, leaving 100k of reserve.
- Keep **12k** recent tokens beside the summary; background summaries on.

`.opencode/opencode.json` gives the paid model a 500k window and sets
`buffer: "20%"`, so one percentage produces both triggers. Kiyora's pre-flight
repeats the same 400k threshold, so a paid prompt never waits for a larger
default. The remaining reserve absorbs the in-flight prompt and the summary
request.

### 3.2 Meter and manual compact — implemented

`GET /api/chat/context` returns measured usage; the drawer shows
`context 42k / 200k` and a **Compact** button that calls
`POST /api/chat/compact`.

- Track input tokens from `step_finish` (and optionally
  `/api/session/<id>/context/usage`).
- Show `context ~42k / 200k` in the drawer header/footer.
- **Compact now** calls `opencode api post /api/session/<id>/compact`.

### 3.3 Pre-flight guarantee — implemented

The pre-flight queues a steered compaction through the session API, so it
runs before the model call; a manual Compact waits briefly for the measured
context to drop.

Before sending a message with an existing session:

1. Read the last known usage (or the session usage endpoint).
2. If free ≥ 160k or paid ≥ 400k and the session is idle, request compaction and
   let the queued prompt run after it.
3. The prompt still sends; OpenCode serialises compaction before pending work.

Acceptance: a long session compacts around the thresholds, the meter resets, and
the conversation continues without a provider “too long” error.

---

## Phase 4 — persistent identity (implemented)

- **Name:** Kira — Kiyora's studio assistant. Tagline: “The thread through Kiyora.”
  Kiyora is the product; Kira is the assistant.
- **Voice:** Creative Director who also knows the machinery. Warm, alert and
  idea-forward for prompts and style; precise for operations. Creative asks use
  2–3 named directions with starter prompts, one pick, and one narrowing
  question. Guide and Admin share the personality.
- **Persistence:** the name/role/tagline live in `ASSISTANT_IDENTITY`
  (`app/chat.py`) and are exposed by `GET /api/chat/status`; both agent prompts
  repeat the identity and voice. A fresh session after a Kiyora restart still
  starts as Kira.
- **UI:** the drawer header, message role label, empty state, placeholder and
  status line use the name. The header button stays **Assistant** for
  discoverability.

---

## Phase 5 — image attachments and copy (implemented)

- **Attachments:** **Attach image** opens a file picker for JPEG/PNG/WebP;
  pasting an image into the composer or dropping one on the drawer also works.
  One image rides with the next message and reuses the existing `ChatRequest.image`
  path and `KIYORA_CHAT_MAX_IMAGE_MB` limit. Screen capture shares the same preview.
- **Copy:** fenced code blocks render a **Copy** button. It writes the exact
  `textContent`, preserving spacing and newlines, with a textarea fallback when
  the Clipboard API is unavailable. Kira is instructed to put reusable prompts
  and snippets in fenced blocks.

---

## Phase 6 — skills, catalog and Enhance provider (implemented)

- **Skills:** `prompt-craft`, `comfy-troubleshooting`, `model-selection` under
  `.opencode/skills/`; the guide allows all three.
- **Catalog:** `data/chat/catalog.json` is regenerated at startup, profile
  reload and before each message from the live profiles, LoRAs and recipes;
  `ui-state.json` also carries compact recipes, the catalog path and studio
  notes.
- **Studio notes:** `Settings → Content` stores up to 4k of stable preferences
  that Kira applies unless the request overrides them.
- **Enhance:** uses the shared assistant provider (Settings → Assistant → Provider),
  the same as Chat. The default is Qwen Local; a provider failure returns an error
  and keeps the prompt, with no automatic fallback. `prompt_enhance_engine` is stored
  metadata only.
- **Describe as prompt:** an image result can be attached to Kira with one
  click for a reusable prompt.

---

## Verification

- `pytest`: model parsing/validation, boot-id reset logic, cancel helper with a
  fake process, compaction threshold selection, existing chat tests.
- Manual: guide answers repo/UI questions in one or two tool calls; Stop frees
  the composer; restart Kiyora and confirm a new session; switch free ↔ paid;
  drive a session past the free threshold and confirm compaction.
- `ruff check .` stays clean.

## Out of scope

- Context rewind/revert for un-send.
- Assistant-initiated UI actions (clicking controls); links only.
- Per-tab independent sessions.
