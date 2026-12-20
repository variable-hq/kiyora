# Troubleshooting and limits

Symptoms and fixes, and the known limits of an 8 GB single-GPU setup.


## Troubleshooting

| Symptom | Fix |
|---|---|
| Header dots red | Open **Settings → Services** and toggle, or run `kiyora up` |
| Toggle says `starting` for minutes | First ComfyUI cold start is slow; check `~/.local/state/ai/comfyui.log` |
| Toggle says `model disk is not attached` | Re-attach the E: VHDX on Windows, then `sudo systemctl start mnt-ai.mount` |
| Stop is refused / `409` | A job is queued or running. Finish/cancel it, or use `kiyora-wsl down --force` |
| Delete is refused / `409` | Stop a running job first; queued jobs can be removed directly |
| Revision did not apply | Type the change in **Revise**, then use **Re-run** in the header or **Submit** |
| Revise button is disabled | It enables only after you type a revision |
| `kiyora status` shows one service down | Click its dot in the header, or `kiyora-wsl comfy` / `kiyora-wsl llm` |
| Assistant unavailable | Install OpenCode or set `KIYORA_OPENCODE_BIN` |
| Assistant only explains, never acts | You are in **Guide** mode; enable **Admin** in the drawer |
| `opencode` seems stuck | `opencode service restart`, then retry; check `~/.local/share/opencode/log/` |
| Profile `unavailable` | Missing models; run `kiyora models <pack>` |
| `ComfyUI rejected the workflow` | Open the error log — usually a wrong filename or node |
| FLUX 3: `CUDA driver version is insufficient` | The int8 attention kernel baked into the checkpoint needs a newer driver than 561.09/CUDA 12.6. The `comfyui_disable_ck_int8_attention` custom node disables that kernel; restart ComfyUI. A CUDA 13+ NVIDIA driver also fixes it. |
| FLUX 3 edit: `missing: megapixels` | The dynamic input key is `resolution.megapixels`, not `megapixels`. |
| Jobs stuck `queued` | ComfyUI down, or another job is running (1 at a time) |
| Enhance prompt: 503 | Start the LLM: `kiyora-wsl llm` (or **Settings → Services**) |
| Discord 401/404 | Regenerate the webhook; re-paste it |
| Telegram `chat not found` | Message the bot first, then recheck the chat ID |
| Uploads rejected | Check `KIYORA_MAX_UPLOAD_MB` |
| Outputs missing after a crash | Re-run; interrupted jobs are marked failed |
| Port 7860 in use | Find it with `ss -ltnp \| grep 7860`; stop the old process |
| C: is full | The WSL VHDX only grows. Compact with `diskpart`; do not use sparse `--allow-unsafe` |
| Video very slow | Normal on 8 GB. Lower frames/resolution, use `steps: 8` for tests |

## Known limits

- **8 GB VRAM.** One job at a time; video is slow and long clips need chunking.
- **Video decode is the long pole.** On 8 GB, a 720p Wan clip spends more time
  in tiled VAE decode than in sampling; there are no progress events for it.
  Draft at 480p or shorter, and watch the post-sampling warning.
- **Draft-first is the practical path.** Render small, upscale, or stitch clips.
- **Multi-object scenes drift.** Wan video is weaker than still-image models at
  fine detail and long text/layout work.
- **No output moderation layer.** The rating policy gates entries, not
  generated pixels; lawful use remains your responsibility.
- **Services do not autostart.** `kiyora start` is one command per WSL session.
- **Assistant requires OpenCode** and a configured model/provider. Guide mode is
  read-only; Admin mode changes real files and can stop services.
