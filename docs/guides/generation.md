# LoRAs, presets and post-processing

Style adapters, output quality presets and post-processing for finished results.


## LoRAs

A LoRA must match the **exact base architecture** it was trained on. Kiyora keeps
a reviewed catalogue in `loras/registry.json` rather than pulling whatever is
popular.

### Catalogue

All SDXL style/detail entries target **`sdxl_photo`**; the SDXL realism and
pixel-art entries also target `sdxl_fast`.

| Group | IDs | What they do |
|---|---|---|
| Photoreal / anatomy | `anatomy-slider`, `detail-slider`, `raw-photo`, `studio-lighting`, `cinematic-lighting`, `product-photo` | Body definition, skin/texture, raw camera look, studio or cinematic light, commercial product shots |
| Illustration | `anime-style`, `ghibli-style`, `comic-portrait`, `heavy-inking`, `watercolor`, `oil-painting`, `3d-render`, `pixar-style`, `fantasy-style` | Anime, Ghibli, comic/ink, watercolour, oil, 3D/Pixar and fantasy looks |
| Logo | `logo-redmond` | Logo/icon generation; trigger `LogoRedmAF, Icons` is appended automatically |
| Existing style | `sdxl-realism`, `pixel-art-xl` | Photoreal SDXL and pixel art |
| Speed | `sdxl-lightning-4step` | Built into `sdxl_fast`; never offered as an adapter |

Most of the new SDXL entries are NTC **slider** LoRAs (MIT): positive weights
increase the effect, negative weights reverse it. Kiyora appends their trigger
words automatically. `watercolor`, `3d-render` and `logo-redmond` are full
concept LoRAs. At most **2** adapters are applied per job.

The new profiles declare `lora_base`, so the LoRA panel appears for **SDXL
Photo**, **Qwen Omni/Edit**, **FLUX 2/3**, **Wan** and **VACE**. Speed LoRAs stay
bound to the profile whose graph already embeds them.

Three modes in the composer:

| Mode | Behaviour |
|---|---|
| `Off` | no adapter LoRAs |
| `Auto` | picks up to 2 matching catalogue entries, deterministically |
| `Suggest` | shows matches with reason and weight, pre-checked |
| `Manual` | tick entries and set weights yourself |

Speed LoRAs (SDXL Lightning, Qwen 8-step) are **built into their workflows** and
are never offered as adapters, so they cannot be stacked twice. At most **2**
adapter LoRAs apply per job — on an 8 GB card each one adds weights and pushes
layers back to CPU.

### Managing the catalogue

```bash
kiyora lora search --base sdxl                 # licensed candidates
kiyora lora search --base flux --any-license   # include other/none licences
kiyora lora add nerijs/pixel-art-xl \
  --profiles sdxl_fast \
  --tags pixel-art,retro --triggers "pixel art" \
  --append-triggers --weight 0.8
kiyora lora verify        # files, hashes, key format
kiyora lora list
kiyora lora remove pixel-art-xl
```

- **Discovery is interactive; generation never downloads.** A mid-queue fetch
  would block the worker and cannot be validated.
- **Licence allow-list** (`apache-2.0`, `mit`, `openrail++`,
  `creativeml-openrail-m`, …). Others need `--any-license`.
- **safetensors only.** `.pt`/`.bin`/`.ckpt` are pickles that execute code.
- Entries pin the repo `revision` and record `sha256`; `kiyora lora verify` re-checks.
- Search filters out ControlNets, diffusers components and files over 1.5 GB.

### Converting a diffusers-format LoRA

Many Hub LoRAs ship diffusers naming:

```
transformer.transformer_blocks.0.attn.to_k.lora.down.weight
```

ComfyUI wants:

```
diffusion_model.transformer_blocks.0.attn.to_k.lora_down.weight
```

Convert in place:

```bash
kiyora lora convert path/to/lora.safetensors --out models/loras/name.safetensors
```

It rewrites only the safetensors **header** and copies the tensor bytes
untouched, so bfloat16 and every other dtype stay bit-exact. Handles
`.lora.down/.lora.up`, `.lora_A/.lora_B`, and the PEFT
`.lora_A.default.weight` variant.

**Format is not the only compatibility axis.** A LoRA must also match the base
model's *architecture*:

| Qwen-Image generation | Transformer blocks |
|---|---|
| 1.0 | 60 |
| 2.1 (this install) | 32 |

A 60-block LoRA on a 32-block model loads the first 32 blocks and silently drops
the rest. `kiyora lora verify` checks key format, not block count. After adding a
LoRA, generate once and confirm the ComfyUI log shows `N patches attached` with
no `lora key not loaded` lines.

### Trigger words

Many style LoRAs only activate when their trigger phrase is present.
`--append-triggers` adds missing triggers at submit time and records them in
`params.trigger_injected`. Example: the same seed produced 39,574 unique colours
without the trigger and 26,071 with `"pixel art"` appended.

### What is recorded

`job.params.loras` (id, weight, sha256) and `job.metrics.loras` are stored, so
**Re-run reproduces the image exactly** and slow jobs explain themselves.

## Output presets

Three axes, declared per profile because the levers differ:

| Axis | Where it applies | Maps to |
|---|---|---|
| **Quality / Effort** | all | resolution (image, Wan T2V/I2V), steps/frames |
| **Aspect** | image profiles, Wan T2V/I2V | width × height, snapped to 64 px (16 px for Wan) and clamped |
| **Creativity** | Wan, VACE | guidance / CFG |

Distilled / few-step profiles (SDXL Lightning and FLUX 3 Klein) are locked to
CFG 1.0 and a small step count, so **Creativity
is not offered there**.

### What the quality presets mean

| Profile | Draft | Standard | High / Final |
|---|---|---|---|
| `sdxl_fast` | 768² | 1024² | 1280² |
| `sdxl_photo` | 768² · 20 steps | 1024² · 30 steps | 1216² · 35 steps |
| `flux3_klein` | 768² · 12 steps | 1024² · 16 steps | 1216² · 20 steps |
| `vace_edit` | 12 steps | 20 steps | 28 steps |
| `wan_t2v` | 480p · 1 s · 8 steps | 720p · 2 s · 12 steps | 720p · 5 s · 20 steps |
| `wan_i2v` | 480p · 1 s · 8 steps | 720p · 2 s · 12 steps | 720p · 5 s · 20 steps |

Precedence is **manifest defaults → preset values → explicit Advanced fields**,
so anything you type yourself always wins.

The UI keeps the two views consistent: changing **Aspect** or **Quality**
rewrites the **width/height** fields to the values the server will actually use.
Editing width or height directly switches the affected pickers to **Custom**, so
the preset labels never claim a size you have overridden. Non-square aspect
ratios are honored for every profile with an Aspect picker.

## Post-processing

Utility profiles cover the CPU/GPU finishing steps:

| Action | Where | Notes |
|---|---|---|
| **Remove BG** | **Remove BG** profile | CPU (`rembg`, u2net), ~1–5 s, writes RGBA PNG; takes an image input |
| **Upscale ×2 / ×4** | **Upscale** profile | GPU (`RealESRGAN_x2`/`x4`); the Results pane keeps a ×2 shortcut |
| **Denoise** | API (`POST /api/jobs/{id}/enhance`) | CPU (`cv2.fastNlMeans`), strength 0–15 |

Utility jobs use the normal queue, so they get progress, metrics, history,
notifications and the same prompt/settings record. Background removal is also
still available through the `enhance` API for scripting.

This makes **draft-then-upscale** practical: render at 512², then upscale, rather
than diffusing at final resolution.
