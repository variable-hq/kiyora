# Kiyora configuration contract

Kiyora reads one optional TOML file plus process environment variables. Precedence,
from lowest to highest, is:

1. built-in defaults
2. `kiyora.toml`
3. `KIYORA_*` environment variables
4. runtime database settings where an existing API already reads them

The default config file is `$XDG_CONFIG_HOME/kiyora/kiyora.toml`, or
`~/.config/kiyora/kiyora.toml` when `XDG_CONFIG_HOME` is unset. Set
`KIYORA_CONFIG` to choose another file. Relative paths in TOML resolve from the
TOML file's directory; relative environment paths resolve from the process
working directory. Invalid TOML, booleans, or integer values fail startup rather
than falling back. A repository `.env` is not loaded implicitly; export `KIYORA_*`
variables in the service environment.

## Roots

| Root | Default | Override |
| --- | --- | --- |
| config | `$XDG_CONFIG_HOME/kiyora/kiyora.toml` | `KIYORA_CONFIG` |
| mutable data | `$XDG_DATA_HOME/kiyora` | `KIYORA_DATA_DIR` / `[paths].data_dir` |
| mutable state | `$XDG_STATE_HOME/kiyora` | `KIYORA_STATE_DIR` / `[paths].state_dir` |
| cache | `$XDG_CACHE_HOME/kiyora` | `KIYORA_CACHE_DIR` / `[paths].cache_dir` |
| bundled assets | package checkout/install root | `KIYORA_ASSETS_DIR` / `[paths].assets_dir` |

The bundled asset root contains `workflows/`, `templates/`, `static/`,
`studio/templates/`, `studio/samples/`, `loras/`, and the default
`backends.json`. Packaging and hardware tooling must derive packaged-file
lookups from this root. They must not assume the current checkout.

Derived defaults:

- inputs: `<data>/inputs`
- outputs: `<data>/outputs`
- models (writable primary root): `<data>/models`
- extra read-only model sources: `KIYORA_MODEL_PATHS` / `[models].paths`; UI-approved sources are stored in `<data>/model_sources.json`
- ComfyUI inputs: `~/.local/share/ai/inputs` until the T005 service handoff
- managed stable-diffusion.cpp runtime: `<data>/stable-diffusion-cpp/`
- stable-diffusion.cpp API key file: `<state>/stable-diffusion-cpp/api-key`
- recipes: `<data>/recipes.json`
- database: `<state>/kiyora.db`
- logs and error artifacts: `<state>/logs`
- assistant state: `<state>/chat`
- assistant workspaces: `<state>/workspaces`
- staged Guide runtimes: `<state>/guide`

Every derived path has an explicit `KIYORA_*` and `[paths]` or feature-section
override documented by `app.config`.

Portable service commands are opt-in. If `KIYORA_COMFY_COMMAND` /
`KIYORA_LLM_COMMAND` or the matching TOML array is absent, `kiyora start` can
still serve the UI and adopt already-running endpoints, while `kiyora up`
reports that the start command is not configured instead of relying on a
personal script.

## Example

```toml
[paths]
data_dir = "data"
state_dir = "state"
assets_dir = "/opt/kiyora/share"

[server]
host = "127.0.0.1"
port = 7860

[engine]
# auto uses the stored Settings selection, falling back to ComfyUI.
# comfyui and stable_diffusion_cpp win over the stored selection.
id = "auto"

[comfyui]
url = "http://127.0.0.1:8188"
command = ["/opt/ComfyUI/.venv/bin/python", "main.py", "--listen", "127.0.0.1"]

[stable_diffusion_cpp]
url = "http://127.0.0.1:8368"
# Optional adopted command or binary. Leave unset to use the Kiyora-managed runtime.
# command = ["/opt/stable-diffusion.cpp/sd-server", "--model-dir", "/var/lib/kiyora/models"]
# binary = "/opt/stable-diffusion.cpp/sd-server"

[llm]
url = "http://127.0.0.1:8080"
command = ["/opt/llama.cpp/llama-server", "-m", "/models/prompt.gguf"]

[models]
directory = "/var/lib/kiyora/models"
# Extra folders are read-only discovery sources; they are never install targets.
paths = ["/opt/ComfyUI/models", "/mnt/ai/shared-models"]

[assistant]
model_guide = "opencode/deepseek-v4.1-flash-free"
admin = true

[security]
webhook_secret = "replace-me"
allow_private_callbacks = false
allow_overlay_plugins = false   # true runs overlay Python in this process
```

## Settings reference

Defaults work as-is. Use `KIYORA_CONFIG` to select a TOML file or export the
variables below; a repository `.env` is not loaded implicitly.

### App and HTTP

| Variable | Default | Purpose |
|---|---|---|
| `KIYORA_HOST` / `KIYORA_PORT` | `127.0.0.1` / `7860` | bind address |
| `KIYORA_MAX_UPLOAD_MB` | `500` | upload limit |
| `KIYORA_UI_TOKEN` | *(empty)* | optional bearer for UI + `/api/*` |
| `KIYORA_INTAKE_TOKEN` | *(empty = no check)* | `/api/intake` shared secret |

### Local engines

| Variable | Default | Purpose |
|---|---|---|
| `KIYORA_ENGINE` | `auto` | local engine: `auto`, `comfyui` or `stable_diffusion_cpp` (`[engine].id` or `[engine].engine`); an explicit value wins over the stored UI selection, while `auto` falls back to ComfyUI when none is stored |
| `KIYORA_SDCPP_URL` | `http://127.0.0.1:8368` | stable-diffusion.cpp endpoint (`[stable_diffusion_cpp].url`); must be loopback for a Kiyora-managed start |
| `KIYORA_SDCPP_COMMAND` | *(empty)* | explicit start command array for stable-diffusion.cpp (`[stable_diffusion_cpp].command`) |
| `KIYORA_SDCPP_BINARY` | *(empty)* | adopted single binary or command string (`[stable_diffusion_cpp].binary`, string or array); supports `~` |
| `KIYORA_SDCPP_WORKDIR` | `<data>` | working directory for a configured or managed start (`[stable_diffusion_cpp].working_dir`) |
| `KIYORA_SDCPP_API_KEY_FILE` | `<state>/stable-diffusion-cpp/api-key` | private API key file passed to managed starts (`[stable_diffusion_cpp].api_key_file`) |

The UI stores the selected engine, adopted path and optional backend in SQLite
settings (`engine`, `engine_path_<engine>`, `engine_backend_<engine>`). A
confirmed `/api/engines/probe` also records verification metadata (path, binary,
version, SHA-256, contract and backend); changing the stored path or backend
clears it, and an adopted binary launches only when that exact path and hash pass
the probe. Configuration env/TOML previews the same engine names (`comfyui`,
`stable_diffusion_cpp`). Requirements, selection policy, discovery and probe
security are in [local-engines.md](../reference/local-engines.md).

### ComfyUI and models

| Variable | Default | Purpose |
|---|---|---|
| `KIYORA_COMFY_URL` | `http://127.0.0.1:8188` | ComfyUI endpoint |
| `KIYORA_COMFY_COMMAND` | *(empty)* | explicit ComfyUI start command array (`[comfyui].command`) |
| `KIYORA_COMFY_INPUT_DIR` | `~/.local/share/ai/inputs` | where the current local ComfyUI reads inputs |
| `KIYORA_MODELS_DIR` | `<data>/models` | writable primary models root shared by both engines |
| `KIYORA_MODEL_PATHS` | *(empty)* | path-separated extra **read-only** model source roots; `[models].paths` is the TOML equivalent |
| `KIYORA_LLM_URL` | `http://127.0.0.1:8080` | llama.cpp server |
| `KIYORA_BACKENDS_FILE` | `<assets>/backends.json` | optional multi-backend config |

### Jobs

| Variable | Default | Purpose |
|---|---|---|
| `KIYORA_JOB_STALL_TIMEOUT_S` | `180` | max seconds without progress while sampling an image job |
| `KIYORA_JOB_STALL_VIDEO_TIMEOUT_S` | `600` | max seconds without progress while sampling a video job |
| `KIYORA_JOB_LOAD_TIMEOUT_S` | `900` | max seconds waiting for cold load / first progress |
| `KIYORA_JOB_QUEUE_TIMEOUT_S` | `300` | max seconds waiting for ComfyUI to start a queued prompt |
| `KIYORA_JOB_DECODE_TIMEOUT_S` | `1800` | max seconds for VAE decode without progress events |
| `KIYORA_JOB_FETCH_TIMEOUT_S` | `120` | max seconds waiting for a completed prompt's history result |
| `KIYORA_JOB_CANCEL_RECOVERY_TIMEOUT_S` | `60` | bounded deadline before cancellation cleanup escalates |
| `KIYORA_JOB_INTERRUPT_TIMEOUT_S` | `3` | timeout for prompt-scoped interrupt and recovery checks |
| `KIYORA_JOB_RAM_MIN_AVAILABLE_MB` | `4096` | preflight available-RAM guard; `0` disables |
| `KIYORA_JOB_MAX_SWAP_USED_MB` | `1024` | preflight swap guard; `0` disables |
| `KIYORA_JOB_AUTO_RESTART_ENABLED` | `1` | allow automatic restart of Kiyora-owned ComfyUI |
| `KIYORA_JOB_AUTO_RESTART_LIMIT` | `2` | automatic ComfyUI restarts allowed per window |
| `KIYORA_JOB_AUTO_RESTART_WINDOW_S` | `600` | circuit-breaker window in seconds |
| `KIYORA_JOB_COMFY_RESTART_TIMEOUT_S` | `240` | seconds to wait for restarted ComfyUI readiness |

Each can also be set under `[jobs]` in `kiyora.toml`.

### Storage

| Variable | Default | Purpose |
|---|---|---|
| `KIYORA_DATA_DIR` | `$XDG_DATA_HOME/kiyora` | mutable media/config data |
| `KIYORA_STATE_DIR` | `$XDG_STATE_HOME/kiyora` | database, logs and assistant state |
| `KIYORA_INPUT_DIR` | `<data>/inputs` | uploads |
| `KIYORA_OUTPUT_DIR` | `<data>/outputs` | generated files |
| `KIYORA_LOG_DIR` | `<state>/logs` | logs and error artifacts |
| `KIYORA_DB_PATH` | `<state>/kiyora.db` | SQLite database |
| `KIYORA_LORA_REGISTRY` | `<assets>/loras/registry.json` | LoRA catalogue |
| `KIYORA_RECIPES` | `<data>/recipes.json` | saved recipes |
| `KIYORA_CHAT_DIR` | `<state>/chat` | assistant snapshot + screenshots |

### Webhooks and Telegram

| Variable | Default | Purpose |
|---|---|---|
| `KIYORA_PUBLIC_URL` | *(empty)* | absolute media URLs for callbacks |
| `KIYORA_WEBHOOK_SECRET` | *(empty)* | HMAC signing secret |
| `KIYORA_ALLOW_PRIVATE_CALLBACKS` | `1` | allow private-address callbacks |
| `KIYORA_ALLOW_OVERLAY_PLUGINS` | `0` | run overlay plugins (`[security].allow_overlay_plugins`); trusted Python, outside the Kira sandbox |
| `TELEGRAM_BOT_TOKEN` | *(empty)* | bot token |
| `TELEGRAM_CHAT_ID` | *(empty)* | target chat |
| `KIYORA_TELEGRAM_INBOUND` | `0` | enable inbound polling |

### Assistant

| Variable | Default | Purpose |
|---|---|---|
| `KIYORA_OPENCODE_BIN` | `~/.opencode/bin/opencode` | OpenCode CLI path |
| `KIYORA_CHAT_MODEL_GUIDE` | `opencode/deepseek-v4.1-flash-free` | preferred guide model when OpenCode offers it |
| `KIYORA_CHAT_MODEL_ADMIN` | `opencode-go/deepseek-v4.1-flash` | preferred admin model when OpenCode offers it |
| `KIYORA_CHAT_VISION_MODEL` | empty | image fallback; empty uses the selected model or first image-capable model |
| `KIYORA_CHAT_AGENT_GUIDE` | `kira-guide` | guide agent id (`kiyora-guide` remains accepted) |
| `KIYORA_CHAT_AGENT_ADMIN` | `kira-admin` | admin agent id (`kiyora-admin` remains accepted) |
| `KIYORA_CHAT_ADMIN` | `1` | allow Admin mode; `0` forces guide |
| `KIYORA_CHAT_TIMEOUT_S` | `300` | per-message timeout |
| `KIYORA_CHAT_MAX_IMAGE_MB` | `10` | screenshot size limit |

The model list comes from OpenCode's available chat models (`opencode api get
/api/model`), cached briefly with the two built-in Flash models as fallback if
OpenCode is unavailable. Configure provider accounts/keys in OpenCode
(`opencode auth login`, `/connect`, or provider environment variables), then use
Settings → Assistant → Save and test connection to refresh. The preferred model
defaults apply only when present in that catalog; otherwise Guide chooses a free
tool-capable model and Admin chooses the first tool-capable model.

### History titles

| Variable | Default | Purpose |
|---|---|---|
| `KIYORA_TITLE_LLM` | `1` | use the local LLM for short history titles; `0` uses a trimmed prompt |
