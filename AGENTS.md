# Kiyora — repository guide

Kiyora is a local, single-user prompt-to-media studio in front of ComfyUI. A browser
talks to a FastAPI app, the app queues jobs and drives ComfyUI over its HTTP/WebSocket
API, and results are stored under `data/` (gitignored).

- **Stack:** Python 3.12, FastAPI, Jinja2, vanilla JS, SQLite (WAL), no build step.
- **Ports:** UI `127.0.0.1:7860`, ComfyUI `127.0.0.1:8188`, prompt LLM `127.0.0.1:8080`.
- **One GPU job at a time**, by design. Localhost only by default.

The product is **Kiyora** and the assistant is **Kira**. Use those names everywhere
(code, `KIYORA_*` variables, `kiyora.db`, `X-Kiyora-*` headers, docs).

## Where to look

Read this file first, then only what the task needs.

| Need | Read |
|---|---|
| Module, API and UI index; where to change what | [docs/assistant-map.md](docs/assistant-map.md) |
| Commands, services, host and WSL nuances, FLUX 3 patch | [docs/guides/operations.md](docs/guides/operations.md) |
| Profiles, Local vs Paid, data layout, API routes | [docs/reference/reference.md](docs/reference/reference.md) |
| Studio projects (draft → lock → produce, cast, batch, exports) | [docs/guides/studio.md](docs/guides/studio.md) |
| Kira: agents, sandbox, tools, landing, context | [docs/guides/kira.md](docs/guides/kira.md) |
| Config and paths | [docs/guides/configuration.md](docs/guides/configuration.md) |
| MCP server | [docs/guides/mcp.md](docs/guides/mcp.md) |
| Everything else (guides, reference, user handbook) | [docs/README.md](docs/README.md) |
| Visual and verbal identity | `BRANDS.md` (repo root, checkout only) |
| Tests, CI and contribution workflow | `CONTRIBUTING.md` (repo root, checkout only) |

## Everyday commands

```bash
kiyora start [-p PORT]   # start the UI (KIYORA_NO_BROWSER=1 skips opening)
kiyora status            # Kiyora / ComfyUI / LLM readiness
kiyora doctor            # GPU, RAM, model and service checks
.venv/bin/ruff check .
.venv/bin/pytest -q -n auto -m critical   # the fast tier CI requires
```

The full command list (stop, restart, free, logs, ask, mcp, lora, kira, services) is
in [docs/guides/operations.md](docs/guides/operations.md).

Open pull requests against `develop`: `gh pr create --base develop`. Only releases
and hotfixes target `main`.

## Layout

```
app/                 FastAPI app, job queue, local engines (ComfyUI/stable-diffusion.cpp), Studio, Kira, CLI
workflows/<id>/      manifest.json + workflow.json (ComfyUI graph); optional stable_diffusion_cpp.json sidecar
studio/templates/    Studio project templates (JSON)
templates/, static/  single page, CSS and vanilla JS (app.js, studio.js, compare.js)
.opencode/           Kira agents, skills and the typed-tool plugin
docs/, tests/        documentation, pytest suite
data/                runtime state: inputs, outputs, logs, SQLite (gitignored)
```

A profile is available when every path in its manifest's `requires_models` exists
under `KIYORA_MODELS_DIR` or an approved read-only source visible to the active
local ComfyUI renderer. Adding a profile needs only the two JSON files.

## Invariants

- **One job at a time.** Restarting the app kills in-flight jobs and marks them
  `interrupted`.
- **Local engines:** ComfyUI is the full engine; stable-diffusion.cpp is an optional
  native engine for curated profiles with a sidecar. ComfyUI-only features (node
  graphs, custom nodes, workflow import, `sdxl_inpaint`, Paid backends) stay on
  ComfyUI. Engine/requirements/probe details: `docs/reference/local-engines.md`.
- **Local vs Paid:** a job's mode follows the backend it actually ran on, never a
  UI setting. Paid generation asks for confirmation unless the operator turns
  `paid_confirm` off. External agent tools are Local-only unless the operator opts
  in; Kira's typed tools cannot enqueue paid GPU jobs, and assistant model billing is
  separate.
- **Studio takes are jobs.** One helper builds every Studio job and calls
  `_make_job()`, so validation, LoRA and spend rules never fork.
- **Content policy:** shipped workflows and samples are standard/SFW. Rated content
  comes only from an explicit overlay with an enabled advanced policy.
- **Kira's filesystem isolation needs bubblewrap and covers interactive Chat.**
  With bubblewrap available and
  `KIYORA_CHAT_SANDBOX` at `auto` or `strict`, Guide sees only its staged runtime,
  Admin reads the repo read-only and Workspace writes only its own clone. Without it
  (`off`, or `auto` with no bubblewrap) no filesystem policy applies. The mask covers
  credential directories only, not repo files such as `.env`. Details:
  [docs/guides/kira.md](docs/guides/kira.md).
- **Never put models on `/mnt/c` or `/mnt/e`** (9p reads are ~100× slower).
- **Never commit `data/`.** It is runtime state.

## Conventions

- No frameworks or build step: keep the frontend vanilla JS/CSS.
- Small modules, type hints, `from __future__ import annotations`, explicit errors,
  structured `event()` logging.
- Tests should be proportionate to the change; see `CONTRIBUTING.md` (repo root).
- Follow the branch, commit, PR, validation and review conventions in
  `CONTRIBUTING.md` (repo root).
- Write commit messages, PR descriptions and review reports in an impersonal,
  imperative voice, with no personal pronouns.
- Run and report the checks the change needs; never present an unrun check as
  passing. The same session does not independently review work it authored.
- Do not put internal conventions, process references, historical artefacts, or
  internal names or subjects in code or PRs. They belong only in the docs meant
  for them or where an explicit requirement calls for them.
- When behaviour changes, update the matching doc. Keep this file short: put detail in
  `docs/` and link to it.
