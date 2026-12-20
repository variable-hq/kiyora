# Error signatures

Match the phrase, then check the cause. Logs are in `data/logs/`; full job
errors are in `data/logs/errors/`.

## Startup and services

- `Address already in use` — another ComfyUI/Kiyora process owns the port. Check
  `kiyora status`; stop the duplicate before starting.
- `Connection refused` to `:8188` — ComfyUI is down. Start it with `kiyora-wsl comfy`
  or the Services power toggle.
- `Connection refused` to `:8080` — the prompt LLM is down. Start it with
  `kiyora-wsl llm`; Enhance errors until it is up.
- `CUDA driver version is insufficient` — driver/CUDA mismatch. The FLUX 3
  INT8 attention patch exists for the 561.09/CUDA 12.6 driver; remove it after
  a CUDA 13+ upgrade.

## Models and graphs

- `Value not in list` / `model not found` — a checkpoint, VAE, text encoder or
  LoRA path in the manifest is missing under `/mnt/ai`. Check `requires_models`
  and the profile's `missing_models` list.
- `Prompt outputs failed validation` — a node input does not match the graph.
  Compare the manifest field with the workflow node.
- `Cannot execute because a node is missing` — a custom node is not installed.
  Check the ComfyUI custom_nodes folder and the node's pack.
- `mat1 and mat2 shapes cannot be multiplied` — architecture mismatch, often a
  LoRA or text encoder built for a different model family.

## Memory

- `CUDA out of memory` — unload cached models with `kiyora free`, lower
  resolution/frames, reduce reference images, or use a smaller profile.
- `Allocation on device` with a small free block — another process holds VRAM.
  Check `nvidia-smi`; stop stray ComfyUI/LLM processes.
- System RAM pressure with mmap reads — models must stay on the ext4 VHDX
  `/mnt/ai`; never `/mnt/c` or `/mnt/e`.

## LoRA

- `lora key not loaded` — key format mismatch (`kiyora lora convert`) or an
  architecture/block-count mismatch. A converted Qwen 1.0 LoRA on 2.1 silently
  drops blocks.
- `N patches attached` — expected positive count; zero means the LoRA did not
  apply.
- Trigger words missing — check the catalogue's `triggers` and whether
  `append_triggers` is enabled.

## Jobs and queue

- `interrupted` — Kiyora restarted while the job was running. Re-run it; the
  output is not resumable.
- `cancelled` — user stop. Not an error.
- Queue position never moves — ComfyUI is not accepting prompts; check its
  `/queue` and logs.
- `timed out waiting for ComfyUI` — service died or the graph is stalled; check
  the ComfyUI log for the last node.

## Output

- Green/black frames — VAE or decode issue; try another profile or fewer
  frames. Check the VAE path.
- Washed-out or flat FLUX 3 — the INT8 attention patch may be missing/misapplied
  on the current driver; check the FLUX 3 patch note in `docs/guides/operations.md`.
- Garbled text — use Qwen Omni or FLUX 3, keep text short, increase its area.
- Wrong aspect — preset fields override width/height; check `POST
  /api/profiles/<id>/resolve` and the job settings.
