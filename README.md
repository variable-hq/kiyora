# Kiyora

A local prompt-to-media studio for ComfyUI and the optional stable-diffusion.cpp
engine. Write a prompt, drop in an image or a video, pick a profile and get a
result, with no node graphs. Kiyora runs on your machine, keeps everything on
disk and works with the GPU you already have. **Kira**, the built-in assistant,
helps with prompts, projects and fixing the stack.

- **Create** — one prompt, one result, with history, metrics and saved recipes.
- **Studio** — projects that go *draft → lock → produce*, so a character, a series
  or a clip stays consistent across many images.
- **Kira** — an assistant that knows your screen, your models and your projects.
- **Local first** — localhost only, no account, no cloud key. Remote GPUs are optional.
- **Light to run** — one Python package and SQLite, with a browser UI that needs no
  build step. One GPU job runs at a time, by design.

Release notes and the changelog for each version are on
[GitHub Releases](https://github.com/variable-hq/kiyora/releases).

```
┌──────────────┐   HTTP/SSE   ┌──────────┐   REST + WS   ┌─────────┐
│  Browser UI  │ ───────────► │ Kiyora   │ ────────────► │ ComfyUI │
└──────────────┘              │  :7860   │               │  :8188  │
                              └────┬─────┘               └─────────┘
                                   ├──► prompt LLM :8080 (Kira, Enhance)
                                   └──► Discord / Telegram / webhooks
```

## Contents

- [Quick start](#quick-start)
- [Running Kiyora](#running-kiyora)
- [The interface](#the-interface)
- [Local and Paid](#local-and-paid)
- [Key features](#key-features)
- [Kira](#kira)
- [Configuration](#configuration)
- [Security](#security)
- [Troubleshooting](#troubleshooting)
- [Known limits](#known-limits)
- [More documentation](#more-documentation)
- [License](#license)

---

## Quick start

**Install** (Linux, macOS or WSL; per user, no sudo):

```bash
curl --proto '=https' --tlsv1.2 -LsSf \
  https://raw.githubusercontent.com/variable-hq/kiyora/main/install.sh | sh
```

The installer creates an isolated environment under
`${XDG_DATA_HOME:-~/.local/share}/kiyora` and links `kiyora` into `~/.local/bin`. Add
`-s -- --start` after `sh` to launch the UI straight away.

**First run**

1. `kiyora start` opens <http://127.0.0.1:7860> when a desktop is detected
   (macOS, Windows/WSL or Linux with `xdg-open`); headless sessions skip it and a
   broken opener cannot block startup. Set `KIYORA_NO_BROWSER=1` to skip the browser.
2. `kiyora setup --plan` evaluates ComfyUI and stable-diffusion.cpp, suggests an
   engine and shows the starter models that fit your hardware, plus blocking
   requirements, detected/required values and how to fix them. Confirm with
   `kiyora setup --variant <variant-id>` (add `--engine` / `--engine-path` to choose
   explicitly), or use **Settings → Models**. On Linux and WSL, confirming ComfyUI
   setup also starts a local ComfyUI that is not running and waits up to three
   minutes for it to answer. The ComfyUI starter downloads there do not yet enable
   a shipped profile; generating needs the model files a profile lists (step 4).
   The quantized stable-diffusion.cpp starter fits lower-RAM hosts and `sdxl_fast`.
3. Point Kiyora at ComfyUI and the prompt LLM, either running already or started by
   Kiyora. Set `KIYORA_COMFY_URL` / `KIYORA_LLM_URL`, or the `KIYORA_COMFY_COMMAND` /
   `KIYORA_LLM_COMMAND` start commands, in `kiyora.toml` or the environment. To use
   stable-diffusion.cpp instead, select it in **Settings → Models → Local engine** or
   set `KIYORA_ENGINE=stable_diffusion_cpp`; see
   [docs/reference/local-engines.md](docs/reference/local-engines.md).
4. Choose a profile, type a prompt and press **Generate** (`Ctrl/Cmd+Enter`). A profile
   whose models are missing tells you which files it needs.

`kiyora start` starts the UI only. `kiyora up` also starts the active local engine and
the LLM commands you configured. Run `kiyora status` and `kiyora doctor` any time to
check readiness and both engine evaluations.
When Kiyora detects incomplete setup or a fixable issue, a **Setup** / **Repair**
button appears in the header; it lists the issues and exact steps and runs nothing
until you confirm. When a repair starts services, the dialog shows each service's
progress and closes once they report ready.

---

## Running Kiyora

| Command | What it does |
|---|---|
| `kiyora start [-p PORT]` | Start the UI and open the detected desktop browser (`--no-browser` or `KIYORA_NO_BROWSER=1` keeps it headless) |
| `kiyora up [-p PORT]` | Start the UI, then the active engine and LLM commands |
| `kiyora status [--json]` | Readiness of the UI, active engine, both engine verdicts and the LLM |
| `kiyora stop [--force]` / `restart` | Stop or restart the UI; external services keep running |
| `kiyora logs [ui\|comfy\|stable_diffusion_cpp\|llm]` | Show a log; add `--follow` to tail it |
| `kiyora doctor` | Resolved paths, assets, engines and service diagnostics (`--overlay` checks overlays) |
| `kiyora setup [--yes] [--engine ID] [--engine-path PATH]` | Propose an engine and starter that fit this machine and install after one confirmation |
| `kiyora models …` | List fit choices; install, verify or repair models |
| `kiyora free [--llm]` | Ask the active engine to release cached models; `--llm` also stops an owned LLM |
| `kiyora ask [--admin] "…"` | Talk to Kira from the terminal |
| `kiyora mcp` | Serve Kiyora to external agents over MCP (`kiyora[mcp]`) |

Bare `kiyora` prints help. Setup uses the same fit and content-policy checks as the
Model Manager. Choosing something beyond your detected specs needs an explicit
override, while impossible states (not enough disk, no runtime) always block.

**Services.** ComfyUI, stable-diffusion.cpp and the LLM run as detached processes, so
restarting Kiyora does not stop them. Start, stop or restart them from **Settings →
Services**; stopping services is refused while a job is queued or running unless you
force it. **Stop Kiyora** and **Restart Kiyora** leave the services up but interrupt any
queued or running job. An adopted stable-diffusion.cpp process is never stopped unless
Kiyora owns it.

**Freeing GPU and RAM.** ComfyUI keeps the last job's models in memory and the prompt LLM
holds several GB while idle. On a small card, run `kiyora free` (or **Free memory** in
the status bar) before switching model families. It is refused while a job runs.
stable-diffusion.cpp has no unload endpoint; owned servers use weight-residency TTL or a
managed restart.

**Where things live.** Data follows XDG roots (`~/.local/share/kiyora` for inputs,
outputs and recipes, `~/.local/state/kiyora` for the database, logs and Kira's
workspaces), and models live under `KIYORA_MODELS_DIR`. **Settings** and the **Docs → Paths**
tab show the resolved paths. Keep models on a native disk. On WSL, never put them on
`/mnt/c` or `/mnt/e`, where loads are about 100× slower.

More: [docs/guides/operations.md](docs/guides/operations.md) (services, WSL and macOS notes),
[docs/reference/storage-and-metrics.md](docs/reference/storage-and-metrics.md) (data, metrics and logs).

---

## The interface

One page with a slim header and two workspaces, **Create** and **Studio**. On a phone
the header keeps the mark, status and icons, and a bottom bar switches between Create,
Studio, History and Kira.

**Header.** The Kiyora mark, the **⌘K / Ctrl+K command bar** (search, run a command or
ask Kira), the **Create │ Studio** switch, one status pill, and icons for Kira, the theme,
Docs and Settings. The pill reads **Ready**, **Starting**, **Partial**, **Offline** or
**Error**, and **Generating** while the queue is busy.

**Create** has three panes:

| Pane | What is in it |
|---|---|
| **Composer** | Profile, saved recipe, prompt with **Enhance prompt**, reference drop zone, quality / aspect / creativity presets, **Advanced** (negative prompt, LoRAs, steps, CFG, size, seed, notifications) and **Generate** |
| **Result** | The output with live progress and a transport bar (previous / next, download, open folder, re-run, delete), then **Use as input**, **Upscale ×2**, **Save as recipe**, compare, **Stop**, and folded **Details** and **Revise** |
| **History · Metrics · Recipes** | Recent jobs with thumbnails, run statistics, and your saved configurations |

A status bar across the bottom of Create shows GPU, VRAM and RAM meters, job
figures and **Free memory**.

**Studio** has three columns:

| Column | What is in it |
|---|---|
| **Projects rail** | Projects grouped by Image and Video, each with a scene tree, and starter templates |
| **Board** | The locked direction, the brief and pins, batch add, scene-numbered cards with state flags, and exports |
| **Inspector** | The selected item's prompt, cast, parameters and references, a **Generate next take** button, and its takes |

**Kira** opens as a panel on the right. **Settings** has four tabs: **Services**
(power, memory, notifications, workflows, policy), **Models** (local engine cards,
tooltips and requirements, custom models, fit labels, downloads, verify and repair),
**Assistant** (provider, endpoint, model) and **Paid** (backends, budget, ledger).
**Docs** shows this handbook with a **Paths** tab. The theme follows your system, or
you can choose Tide (dark) or Mist (light).

More: [docs/guides/interface-details.md](docs/guides/interface-details.md) covers results, history, compare, metrics and
revising in full.

---

## Local and Paid

A job runs either on **Local**, this machine's GPU, or on **Paid**, a remote ComfyUI
backend that you configure. Mode follows the backend a job actually ran on.

- There is no scope switch. The profile picker lists Local profiles first and Paid
  profiles beneath them. A Paid profile carries a gold coin chip, and **Generate**
  shows the cost estimate. Gold is used for nothing else.
- Paid stays disabled until an enabled remote backend exists. Add one to
  `backends.json`, restart Kiyora, then manage it in **Settings → Paid** (health test,
  budget, recent ledger).
- Paid generation asks for confirmation by default (**Ask before each paid run**); you
  can turn that off. History and Metrics list every job.
- Kira's tools cannot start paid jobs, and inbound Telegram captions stay on Local
  profiles.

More: [docs/guides/paid-backend.md](docs/guides/paid-backend.md).

---

## Key features

**Profiles.** A profile is a curated workflow with a simple form. ComfyUI profiles use
`manifest.json` + `workflow.json`; profiles that also run on stable-diffusion.cpp add a
`stable_diffusion_cpp.json` sidecar. The picker is grouped **Image / Edit / Video /
Utility**.

| Group | Profiles |
|---|---|
| Image | SDXL (Fast, Juggernaut), Flux 3 Klein |
| Edit | SDXL (Edit), Flux 3 Klein (Ref, up to two references), Wan VACE (video edit) |
| Video | Wan 2.2 text-to-video and image-to-video, plus 14B variants on Paid |
| Utility | Remove BG, Upscale ×2 / ×4 |

A profile is available when every model it requires is present. Adding a ComfyUI
profile needs only two JSON files. See [docs/guides/profiles.md](docs/guides/profiles.md)
and [docs/reference/local-engines.md](docs/reference/local-engines.md).

**Models and setup.** `kiyora setup` and **Settings → Models** evaluate both local
engines and label each choice **Recommended**, **Runs slower**, **Exceeds detected
specs**, **Unsupported** or **Unknown**. ComfyUI remains the full engine for node graphs,
custom nodes, workflow import, `sdxl_inpaint`, `upscale` and Paid backends.
stable-diffusion.cpp is an optional lightweight native engine for lower-end and Mac
machines with a curated set of profiles, experimental; if ComfyUI does not qualify and
stable-diffusion.cpp does, setup suggests stable-diffusion.cpp. When neither qualifies
or detection is unreliable, nothing is preselected and an explicit warning appears.
The setup flow installs multi-file bundles with exact sizes and checksums, and can
pause, resume, verify and repair. When a model needs more VRAM than you have, Kiyora
suggests a lighter fallback and estimates the RAM a CPU-offload run would need.

**Create tools.**

- **Enhance prompt** rewrites a short prompt with the assistant provider you chose
  (local Qwen by default). A failure keeps your prompt; nothing falls back silently.
- **Presets and Advanced** cover quality, aspect, creativity, steps, CFG, size and seed.
- **LoRAs** can be picked, weighted and suggested per profile ([docs/guides/generation.md](docs/guides/generation.md)).
- **Revise** re-runs a result with an added direction, or edits it through an edit profile.
- **Compare** shows two results as an overlay, side by side or as a difference blend.
- **Recipes** save a configuration without the prompt, so a look is repeatable.
- **Workflow import** turns a ComfyUI workflow into a profile candidate and reports
  missing nodes before you run it.
- **Live preview** shows the sampler's in-progress frame while a job runs.

**Studio projects.** Draft up to eight cheap takes to find a direction, **lock** one as
the reference, then **produce** items against it. The accepted take of each item becomes
the continuity reference for the next. Video projects animate or restyle a locked clip and
**Stitch clips** joins them. Batch add turns a list of prompts into board items, and Batch
Edit applies one instruction to many images. Projects export as bundles. See
[docs/guides/recipes-and-studio.md](docs/guides/recipes-and-studio.md).

**Connections.** Discord and Telegram notifications, signed webhooks, HTTP and Telegram
intake, and an MCP server so other agents can drive Kiyora ([docs/guides/integrations.md](docs/guides/integrations.md),
[docs/guides/mcp.md](docs/guides/mcp.md)).

---

## Kira

Kira is the assistant in the header. She can read the live UI state, your profiles, LoRAs
and recipes, and the open Studio project, so she answers about what is on screen. She can
check and repair the stack, queue jobs and run Studio steps with typed tools. She cannot
delete, change settings or start paid jobs.

| Mode | What it can do |
|---|---|
| **Guide** (default) | Answer from the UI snapshot and catalogue. No repository, no shell |
| **Admin** | Also read the repository, `data/` and models, and run read-only shell inspection |
| **Workspace** | Edit, test and commit in a throwaway clone; land it with `kiyora kira land <session>` |

**Provider.** Chat and Enhance share one provider, chosen in
**Settings → Assistant → Provider**. The default is **Qwen Local**, a keyless local model. You can use any
**OpenAI-compatible endpoint**, or **OpenCode** for agentic Admin and Workspace work.
Admin and Workspace need OpenCode. For OpenCode, Kira reads the models available
from your OpenCode providers (connect them with `opencode auth login` or `/connect`)
and keeps the built-in DeepSeek Flash pair as fallback; if the selected provider is
unavailable, Kira reports the error and does not switch providers.

**Confinement.** With bubblewrap and `KIYORA_CHAT_SANDBOX` at `auto` (default) or
`strict`, interactive OpenCode chat runs in a filesystem sandbox. Without bubblewrap,
`auto` applies no filesystem boundary and `strict` refuses to run. One-shot Enhance is a
tool-free call outside the sandbox. Details and limits are in [docs/guides/kira.md](docs/guides/kira.md).

---

## Configuration

Defaults work as they are. Set values in a TOML file (`KIYORA_CONFIG`) or with `KIYORA_*`
environment variables; a repository `.env` is not loaded implicitly. The most common:

| Variable | Default | Purpose |
|---|---|---|
| `KIYORA_HOST` / `KIYORA_PORT` | `127.0.0.1` / `7860` | Where the UI listens |
| `KIYORA_ENGINE` | `auto` | Local engine: `auto`, `comfyui` or `stable_diffusion_cpp` |
| `KIYORA_COMFY_URL` / `KIYORA_COMFY_COMMAND` | — | The ComfyUI endpoint, and how to start it |
| `KIYORA_SDCPP_URL` / `KIYORA_SDCPP_BINARY` | `http://127.0.0.1:8368` / — | stable-diffusion.cpp endpoint and adopted binary |
| `KIYORA_LLM_URL` / `KIYORA_LLM_COMMAND` | — | The prompt LLM endpoint, and how to start it |
| `KIYORA_MODELS_DIR` | `~/.local/share/kiyora/models` | Where model weights live |
| `KIYORA_OVERLAYS` | — | Private overlay directories (workflows, models, backends) |
| `KIYORA_UI_TOKEN` | — | Require a token for `/api/*` (set it if you bind beyond localhost) |

The full list, the TOML layout and precedence are in [docs/guides/configuration.md](docs/guides/configuration.md).

---

## Security

Kiyora is a **single-user, localhost tool** with no accounts or roles.

- If you bind to `0.0.0.0`, set `KIYORA_UI_TOKEN` and open the UI once with
  `http://host:7860/?token=<token>`. Prefer a tunnel with its own authentication.
- Intake and webhooks use separate secrets (`KIYORA_INTAKE_TOKEN`, `KIYORA_WEBHOOK_SECRET`).
- Uploads are validated by type and size and cannot escape the input directory.
- Admin and Workspace modes can read files and run commands. Turn them on only when
  needed, and remember the filesystem sandbox needs bubblewrap.
- **Content policy.** The shipped catalog is standard content only. Rated entries can come
  only from your own overlay, behind an explicit advanced opt-in that the server enforces
  on every route. It gates entries, not generated pixels. Use Kiyora lawfully.

More: [docs/guides/security.md](docs/guides/security.md).

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| Status pill red or **Offline** | Open **Settings → Services**, or run `kiyora up` and `kiyora status` |
| Service stuck on **Starting** | The first ComfyUI start is slow; check `kiyora logs comfy` |
| Stop or delete is refused (`409`) | A job is queued or running. Finish or stop it, or force the stop |
| Jobs stay `queued` | ComfyUI is down, or another job is running (one at a time) |
| Profile shows `unavailable` | Models are missing; use **Settings → Models** or `kiyora setup` |
| Profile says it requires ComfyUI | Switch to ComfyUI in **Settings → Models → Local engine** |
| No engine is preselected | Review both engine cards and requirements; over-spec choices need the acknowledgment |
| Engine probe refused | Confirm the action, use the local UI origin, or set `KIYORA_UI_TOKEN` before binding beyond loopback |
| `ComfyUI rejected the workflow` | Open the job's error log; usually a wrong filename or missing node |
| Enhance prompt returns `503` | Start the LLM in **Settings → Services**, or choose another provider |
| Kira only explains, never acts | You are in **Guide** mode; enable **Admin** in the Kira panel |
| Uploads rejected | Check `KIYORA_MAX_UPLOAD_MB` |
| Port 7860 in use | Stop the old process, or start with `kiyora start -p PORT` |
| Video is very slow | Normal on 8 GB. Use the 480p draft, fewer frames and steps |

More symptoms and fixes: [docs/guides/troubleshooting.md](docs/guides/troubleshooting.md).

---

## Known limits

- **One job at a time.** Restarting Kiyora marks in-flight jobs `interrupted`.
- **Curated stable-diffusion.cpp support.** ComfyUI graphs, custom nodes, workflow
  import, `sdxl_inpaint`, `upscale` and Paid/remote backends stay ComfyUI-only. Native
  profiles require a `stable_diffusion_cpp.json` mapping; adopted servers are not
  edited or automatically given new model roots.
- **Small GPUs.** On 8 GB, video is slow and long clips need chunking. VAE decode, not
  sampling, is the long pole and has no progress events.
- **Draft first.** Render small, then upscale or stitch.
- **No output moderation.** The rating policy gates catalog entries, not generated pixels.
- **Services do not autostart.** Run `kiyora start` or `kiyora up` once per session.
- **Admin and Workspace need OpenCode** and a configured model.

---

## More documentation

This handbook is the quick path. The detail is in `docs/`:

| Need | Read |
|---|---|
| Commands, services, host notes | [docs/guides/operations.md](docs/guides/operations.md) |
| Config, paths, every setting | [docs/guides/configuration.md](docs/guides/configuration.md) |
| Profiles, LoRAs, presets, post-processing | [docs/guides/profiles.md](docs/guides/profiles.md), [docs/guides/generation.md](docs/guides/generation.md) |
| Recipes and Studio | [docs/guides/recipes-and-studio.md](docs/guides/recipes-and-studio.md) |
| Kira, MCP, integrations | [docs/guides/kira.md](docs/guides/kira.md), [docs/guides/mcp.md](docs/guides/mcp.md), [docs/guides/integrations.md](docs/guides/integrations.md) |
| Engines and requirements | [docs/reference/local-engines.md](docs/reference/local-engines.md) |
| Paid backends, security, overlays | [docs/guides/paid-backend.md](docs/guides/paid-backend.md), [docs/guides/security.md](docs/guides/security.md), [docs/guides/overlays.md](docs/guides/overlays.md) |
| API, data, job lifecycle | [docs/reference/api.md](docs/reference/api.md), [docs/reference/storage-and-metrics.md](docs/reference/storage-and-metrics.md), [docs/reference/job-lifecycle.md](docs/reference/job-lifecycle.md) |
| Everything else | [docs/README.md](docs/README.md) |

Contributing, tests and CI are in `CONTRIBUTING.md`; the visual and verbal identity is in
`BRANDS.md`.

---

## License

Kiyora's code is released under the [Apache License 2.0](LICENSE); see
[NOTICE](NOTICE) for the copyright line. Contributions are accepted under the same
licence (see [CONTRIBUTING.md](CONTRIBUTING.md)).

- **Models and assets are separate.** The licence covers this repository's code only.
  Model weights, LoRAs and other downloads keep their own terms, and you must follow them.
- **Generated content is your responsibility.** Kiyora applies no output moderation.
- **Names and logo.** "Kiyora", "Kira" and the Kiyora emblem are not licensed for
  use as the branding of another product. Apache-2.0 grants no trademark rights.
  The emblem's source artwork was generated with AI and is adopted for Kiyora's
  use going forward.
- **No warranty.** The software is provided "as is", as the licence states.
