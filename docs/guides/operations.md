# Operations

Commands, services and host nuances. `AGENTS.md` points here for anything beyond
the everyday commands.

## Commands

```bash
kiyora start [-p PORT]  # start the portable UI (default 7860)
                        # opens the detected desktop browser; detaches the
                        # opener; headless skips it (KIYORA_NO_BROWSER=1 opt out)
kiyora up              # start the UI plus explicitly configured services
kiyora status          # Kiyora / active engine / LLM readiness + engine verdicts
kiyora stop [--force]  # stop the UI, keep services
kiyora restart [-p PORT]
kiyora free [--llm]    # ask the active engine to free memory (+ stop the LLM)
kiyora-wsl comfy            # start ComfyUI
kiyora-wsl llm              # start the local standard Qwen3-8B prompt enhancer
kiyora doctor           # GPU, RAM, mount, model, engine and service checks
kiyora logs [ui|comfy|stable_diffusion_cpp|llm]  # tail a log (default: app log)
kiyora ask [--admin] "…"  # assistant from the terminal
kiyora mcp            # MCP server for external agents (kiyora[mcp] extra)
kiyora lora ...         # search/add/add-local/verify/remove/convert LoRAs
kiyora kira list        # list Kira workspace clones and branches
kiyora kira land <ref>  # fetch a Kira branch into the repo and show the diff
.venv/bin/pytest -q   # full test suite
.venv/bin/pytest -q -n auto -m critical  # CI Validate tier (fast, parallel)
.venv/bin/pytest -q -m "not critical"  # CI Operations suite (install, launch, packaging)
.venv/bin/ruff check . # lint
```

One-port URLs through nginx on `127.0.0.1:80`: `/` → Kiyora, `/llm/` → prompt
LLM, `/comfy/` → ComfyUI (config: `/etc/nginx/sites-available/kiyora`). The
custom `-p` port is direct-only; the proxy target stays `7860`.

The header shows the ⌘K command bar, the **Create │ Studio** view switch, and one
read-only Ready/Starting/Partial/Offline/Error pill, which becomes Generating while
the queue is busy. Kira, theme, Docs and Settings are icon buttons.
**Settings → Services** holds inline service pills (Stack, active local engine,
LLM); the first toggles the active engine and LLM, and the others toggle one
service. The engine pill is labelled **ComfyUI** or **stable-diffusion.cpp** for
the active engine. The header and service summary follow the active engine:
ComfyUI with the LLM, or stable-diffusion.cpp with the LLM. Starting is
asynchronous: the pills and header settle only after each health probe succeeds.
The service-status row has amber **Restart Kiyora** and red **Stop Kiyora** buttons;
stopping keeps services up and shows a full-page "Kiyora stopped" notice telling
the user they can close the tab (`#kiyora-stopped`; the page also raises it when
health checks fail outside the restart flow).

## Local engines and services

- **ComfyUI** runs at `KIYORA_COMFY_URL` (default `http://127.0.0.1:8188`) and
  handles every shipped profile, custom nodes, workflow import and remote Paid
  backends.
- **stable-diffusion.cpp** is the optional lightweight native engine at
  `KIYORA_SDCPP_URL` (default `http://127.0.0.1:8368`, health
  `/sdcpp/v1/capabilities`). It runs a curated set of profiles with a sidecar.
  Configure it with `KIYORA_SDCPP_BINARY` / `KIYORA_SDCPP_COMMAND`, select an
  existing path through **Settings → Models → Local engine**, or let
  `kiyora setup` install the pinned managed runtime under
  `<data>/stable-diffusion-cpp/`. Kiyora-managed starts bind loopback and pass a
  private API key file; an adopted process is never modified or stopped unless
  Kiyora owns it.
- **Active engine.** Config/env `KIYORA_ENGINE` (or `[engine].id`) wins when set
  to `comfyui` or `stable_diffusion_cpp`; otherwise the stored Settings choice
  is used, falling back to ComfyUI. `kiyora up`, `/api/stack` and the Services
  pills start and summarize the active engine, not the inactive one.
- **Requirement checks.** `kiyora status` and `kiyora doctor` include both
  engine verdicts, reasons and requirement rows. Setup selection, default
  warnings, detection and probe safety are documented in
  [local-engines.md](../reference/local-engines.md). Shipped
  stable-diffusion.cpp profiles are marked experimental, and
  switching local engines releases the other engine before a job (owned
  stable-diffusion.cpp is stopped before ComfyUI; ComfyUI models are freed before
  stable-diffusion.cpp).
- **Logs.** `kiyora logs stable_diffusion_cpp` (also `sdcpp` or `sd`) tails
  `<state>/services/stable-diffusion.log`. ComfyUI and the LLM use
  `<state>/services/comfyui.log` and `<state>/services/llm.log`.

## Host nuances

- **Do not put models on `/mnt/c` or `/mnt/e`.** 9p mmap reads are ~100× slower.
  Models live on an ext4 VHDX mounted at `/mnt/ai`, with
  `~/.local/share/ai/models` as a symlink. I/O must stay on ext4.
- **FLUX 3 attention patch:** `/home/dev/.local/opt/ComfyUI/custom_nodes/comfyui_disable_ck_int8_attention`
  disables the checkpoint's INT8 attention kernel, which cannot launch on the
  561.09/CUDA 12.6 driver. Remove it after upgrading to a CUDA 13+ driver.
- **Managed ComfyUI and NVIDIA drivers (Linux x86_64):** PyPI's default PyTorch
  needs a CUDA 13 driver, so setup installs the cu126 build on a CUDA 12 driver
  and refuses drivers older than CUDA 12. Setup is also blocked while
  `nvidia-smi` cannot report the driver version. The install fails unless a test
  operation runs on the GPU: RTX 50 series and newer need a CUDA 13 driver, and
  GPUs older than Turing are not supported on a CUDA 13 driver. To fix an earlier
  managed install where `torch.cuda.is_available()` is false, move
  `data/comfyui` aside and rerun `kiyora setup`.
- **Setup starts ComfyUI (Linux and WSL):** confirming `kiyora setup`, or **Setup**
  / **Repair**, starts a local ComfyUI that is not running (the managed runtime, or
  `KIYORA_COMFY_COMMAND`) and waits up to three minutes for it to answer. A
  running or remote ComfyUI is left alone. If it exits or does not answer, setup
  fails; check `kiyora logs comfy` and run setup again. A runtime that is already
  installed is not reinstalled.
- **Managed ComfyUI on macOS:** Kiyora can run on Python 3.12 or newer. Its
  managed ComfyUI keeps a separate Python 3.12 environment because the pinned
  native MPS wheels require it; setup finds an installed 3.12 or downloads it
  with `uv` without changing the system or Kiyora Python. A qualifying
  stable-diffusion.cpp starter is an alternative that does not need Python 3.12.
- **Windows/WSL:** portable `kiyora` does not assume a model disk or personal
  attach script. Configure service commands explicitly or start external
  services separately; managed setup remains a later checkpoint.
- **Restarting the app kills in-flight jobs** and marks them `interrupted`.
- **UI token:** if `KIYORA_UI_TOKEN` is set, every `/api/*` call needs
  `X-API-Token` (the frontend stores `?token=` in localStorage).
- **Remote inputs:** a remote job uploads each reference through ComfyUI's
  `/upload/image` and fetches outputs through `/view`; only local jobs copy
  into `COMFY_INPUT_DIR`. Paid image-edit profiles depend on this.
- **LoRA compatibility has two axes:** key format (fix with `kiyora lora convert`)
  and architecture (block count). Qwen-Image 1.0 has 60 transformer blocks,
  2.1 has 32. A converted 1.0 LoRA on a 2.1 model silently drops blocks. Always
  confirm `N patches attached` with zero `lora key not loaded` warnings.

## Stack lifecycle

### Normal use

- `kiyora start` starts the UI and opens the browser when a desktop is detected:
  WSL uses `wslview`, PowerShell, `cmd.exe` or Explorer; macOS uses `open`;
  Linux desktops use `xdg-open` then `gio` (skipped on WSL where it can hang).
  With no display, or with `--no-browser` / `KIYORA_NO_BROWSER=1`, it only prints
  the URL. The opener runs detached, so a slow opener never blocks startup.
  Each opener candidate gets one 3.5 s monotonic deadline. Exit 0 observed before
  the deadline acknowledges dispatch and stops the chain; a spawn error or
  nonzero exit before the deadline tries the next candidate once (the worker
  exits `1` if all candidates definitively fail). If no status is observed
  before the deadline—including a candidate still running then or a wait that
  reports a status at or after the deadline—the attempt is inconclusive: the
  worker exits `2` without sending a signal, launching fallback, or revisiting
  the decision if that process exits later, and relies on the printed URL.
  Process tree inspection is not used to guess whether a browser opened.
  Use **Settings → Services** (or `kiyora up`) for services.
- ComfyUI and the LLM are detached process groups: restarting the Kiyora UI does
  **not** stop them.
- `kiyora-wsl down` stops services and the UI; `kiyora-wsl services stop` stops only the
  services and leaves the control surface up.
- Stopping while a job is queued or running is refused. Finish/cancel the job,
  or pass `--force` / `{"force": true}`.
- Logs: `~/.local/state/ai/comfyui.log`, `~/.local/state/ai/llm.log`,
  `~/.local/state/ai/kiyora.log`.

### Freeing GPU and RAM between runs

ComfyUI keeps the models from the last job pinned in VRAM and system RAM, and
the prompt LLM holds roughly 4-5 GB of RAM while idle. On an 8 GB card that is
often the difference between the next run fitting and hitting an OOM.

- `kiyora free` asks the active engine to release memory. For ComfyUI it unloads
  cached models and empties the CUDA cache; the next job reloads them from
  `/mnt/ai` (ext4), usually in seconds. For stable-diffusion.cpp it checks the
  server because upstream has no free endpoint; owned servers rely on a
  configured weight-residency TTL or a managed restart. An external server is
  reported, not stopped.
- `kiyora free --llm` also stops the prompt LLM, returning its RAM. Enhance
  prompt fails with `503` and history titles fall back to the prompt text until
  the LLM is started again (`kiyora-wsl llm` or the **LLM** pill in Settings).
- The same action is **Free memory** in the Metrics pane. It is refused
  while a job is queued or running; the API accepts `force: true`.
- For long idle gaps, `kiyora-wsl services stop` returns everything, at the cost of
  a cold ComfyUI start (up to ~60 s).
- Optional ComfyUI tuning: `--cache-ram 2 6` caps how much idle model data
  stays cached in RAM (reloads cost disk time), and `--vram-headroom` keeps a
  little VRAM free for the Windows desktop. `--lowvram` is a no-op on
  ComfyUI 0.48 because dynamic VRAM is enabled by default.

### Job stall detection and recovery

Before a local job starts, Kiyora checks available RAM and swap. When pressure
is high and a Kiyora-owned local LLM is resident, Kiyora stops the LLM for the
job, keeps it stopped while local jobs remain queued, and starts it again when
the local queue drains. An external or unowned LLM is never stopped; Kiyora
records a warning with actionable detail instead.

While a job runs, Kiyora watches ComfyUI progress events with phase-aware
timeouts: loading and video sampling get longer windows, sampling waits are
bounded, VAE decode and the wait for a completed prompt's history result use
their own longer timeouts instead of the sampling window. History polling
failures stay under the watchdog rather than failing the job immediately, and
are recorded with the stall diagnostics. When a prompt stops making progress,
recovery escalates:

1. Interrupt or remove the owned prompt with prompt-scoped operations and
   verify it left the queue. Remote or unowned renderers use only prompt-scoped
   operations.
2. An unscoped global interrupt is never sent, even on a Kiyora-owned local
   renderer: another client can submit work or take the running slot between
   the queue lookup and `/interrupt`.
3. If the owned prompt still remains and Kiyora owns the local ComfyUI process,
   recheck pending and running work, restart ComfyUI, wait for it to become
   reachable, and fail the job with a `ComfyStall` error plus the Retry action.
   Unrelated pending or running prompts block the restart so they are
   preserved; external or remote ComfyUI is never restarted, and the job fails
   with the blocking prompt id and manual recovery advice instead.
4. Recovery is confirmed only after the queue shows the stuck prompt gone. An
   unreadable or still-occupied queue is reported as unconfirmed with action
   advice instead of claiming the prompt was cleared.
5. Automatic ComfyUI restarts are rate-limited. After the limit within the
   window, auto-recovery pauses and records why.

Cancellation cleanup uses the same escalation path after a bounded deadline and
with throttled recovery events, so a stuck prompt cannot loop forever or hold
the local GPU lease indefinitely. The failed job is not retried automatically.
Tune the thresholds with the `KIYORA_JOB_*` settings in
[configuration.md](configuration.md); `KIYORA_JOB_AUTO_RESTART_ENABLED=0`
disables automatic owned-ComfyUI restarts.

### Windows / WSL

- Services do **not** autostart with WSL. One `kiyora start` per session is enough.
- The model disk is an ext4 VHDX on `E:`. `kiyora start` checks
  `/mnt/ai` first. If it is missing or stale after a reboot or `wsl --shutdown`,
  it re-triggers the elevated `WSL-AI-ModelDisk` task and remounts the disk. The
  check is a no-op (~4 ms) when the mount is healthy.
- Manual fallback, from an **elevated** Windows PowerShell:
  ```powershell
  wsl --mount --vhd "E:\WSL\ai-models.vhdx" --bare
  ```
  Then in Ubuntu:
  ```bash
  wsl.exe -u root -- systemctl start mnt-ai.mount
  ```
- The same task attaches the disk at each Windows logon. Logging off/on is
  gentler than `wsl --shutdown`.
- If the model disk is missing, the UI toggle reports a clear `409` instead of
  starting a broken ComfyUI.
- Reclaiming space on `C:` is optional. Use `diskpart` compaction, never
  `--allow-unsafe` sparse VHD (WSL disables it for data-safety reasons).
