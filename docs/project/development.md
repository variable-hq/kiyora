# Development

Local setup and the source layout.


## Development

```bash
cd ~/projects/kiyora
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -e '.[dev]'
.venv/bin/pytest -q            # 160 tests
.venv/bin/ruff check .         # lint
.venv/bin/uvicorn app.main:app --reload --port 7860
```

Layout:

```
app/
├── main.py             FastAPI routes, lifespan, SSE, media serving
├── jobs.py             queue worker, ComfyUI polling, outputs, metrics
├── comfy.py            ComfyUI HTTP/WebSocket client
├── workflows.py        profile registry + graph templating
├── presets.py          quality/aspect/creativity resolution
├── loras.py            catalogue, deterministic selection, graph insertion
├── lora_cli.py         `kiyora lora` commands + safetensors conversion
├── backends.py         local/remote backend registry
├── db.py               SQLite schema and queries
├── media.py            uploads, thumbnails, path safety
├── notifiers.py        Discord / Telegram outbound
├── telegram_inbound.py optional long-polling intake
├── webhooks.py         signed callbacks with retries
├── recipes.py          saved configurations
├── studio.py           Studio projects, items, cast, templates, anchor resolution
├── postprocess.py      rembg background removal + cv2 denoise
├── stitch.py           ffmpeg clip stitching
├── stack.py            start/stop/status for ComfyUI + LLM
├── chat.py             OpenCode wrapper, UI state, screenshots
├── titles.py           short history titles via the prompt LLM
├── naming.py           readable download filenames
├── schemas.py          request models
├── logging_setup.py    rotating log + JSONL events
└── config.py           env-driven configuration

workflows/<id>/         manifest.json + workflow.json per profile
studio/templates/       project templates (single, series, …)
templates/index.html    single-page UI
static/app.js           core frontend logic (vanilla JS)
static/studio.js        Studio view: projects, board, inspector
static/app.css          styles
tests/                  pytest suite
data/                   runtime state (gitignored)
```
