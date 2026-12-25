# Profiles and models

What each profile does, which models it needs, how long it takes, and how to add your own. Timings were measured on an 8 GB RTX 4060.


## Profiles

| ID | Name | Input | Model | Typical time |
|---|---|---|---|---|
| `sdxl_fast` | SDXL (Fast) | — | SDXL + Lightning, 1024² | **1 s warm / ~12 s cold** |
| `sdxl_photo` | SDXL (Juggernaut) | — | Juggernaut Ragnarok, 1024² | **~15–30 s** (30 steps) |
| `sdxl_edit` | SDXL (Edit) | image | SDXL + Lightning img2img | **~5–10 s** (5 steps) |
| `flux3_klein` | Flux 3 Klein | — | FLUX 3 Image Klein int8, 16-step | **~75 s** |
| `flux3_edit` | Flux 3 Klein (Ref) | image ×1–2 | same weights, reference edit | **~2–3 min** |
| `wan_t2v_paid` | Wan 2.2 14B | — | Wan 2.2 A14B high/low-noise fp8 on a paid host | provider-dependent |
| `wan_i2v_paid` | Wan 2.2 14B (I2V) | image | same A14B pair, image-to-video on a paid host | provider-dependent |
| `wan_t2v_paid_fast` | Wan 2.2 14B (Fast) | — | same A14B pair with the 4-step LightX2V LoRA pair baked in | provider-dependent |
| `wan_i2v_paid_fast` | Wan 2.2 14B (I2V Fast) | image | 4-step LightX2V image-to-video on a paid host | provider-dependent |
| `wan_t2v` | Wan 2.2 (T2V) | — | Wan 2.2 TI2V-5B Q8 GGUF | **~3–5 min** draft (480p, 25f, 8 steps) |
| `wan_i2v` | Wan 2.2 (I2V) | image | Wan 2.2 TI2V-5B Q8 GGUF I2V | **~1 min** draft (480p, 25f, 8 steps); **~1 h** at 720p/121f on 8 GB |
| `vace_edit` | Wan VACE (Edit) | video | Wan 2.1 VACE 1.3B | **~13.6 min** (512², 33f, 12 steps) |
| `vace_edit_paid` | Wan VACE 14B | video | Wan 2.1 VACE 14B restyle/edit on a paid host | provider-dependent |
| `remove_bg` | Remove BG | image | rembg u2net (CPU) | **~1–5 s** |
| `upscale` | Upscale | image | Real-ESRGAN 2×/4× | **~3 s** |

The Paid video profiles use a high-noise
and a low-noise model in series, 16 fps, with the step count split between the
two samplers; the `_fast` pair bakes the 4-step LightX2V LoRA into both and
locks CFG at 1.0 for cheap drafts. LoRAs selected in the picker chain into both
A14B models. `vace_edit_paid` is the 14B counterpart to `vace_edit` and is what
Paid-scope video revise uses. See the same guide for sizes and disk headroom.

`flux3_edit` takes up to two references.
Drop or pick them in order — **Ref 1** sets the composition and canvas — and
use the arrows to reorder. Requests above the cap are rejected before queueing.
On the 8 GB card a two-reference FLUX 3 edit takes about 3 minutes; three
references OOM at 16 steps.
Run `kiyora free` before switching model families or after another GPU job.

`sdxl_photo` uses the standard **Juggernaut Ragnarok** checkpoint without the
Lightning LoRA, so it uses ~30 steps.

`sdxl_edit` is img2img on the uploaded image: composition and size come from the
source, and **Edit strength** (denoise) sets how far it moves — about 0.35 for a
retouch, 0.55 for a restyle, 0.75 for a bigger reinterpretation. Crop to roughly
1024² before uploading for the best speed. The Advanced checkpoint picker swaps
in the standard Juggernaut checkpoint.

Lineup notes:

- `sdxl_fast` stays as the 4-step speed draft; `sdxl_photo` is the standard
  photoreal still profile.
- The old `qwen_image`, `flux_schnell` and `kontext_edit` profiles have been
  removed, along with their model files. `flux3_klein` + `flux3_edit` cover the
  current standard FLUX roles.
- The profile menu is grouped **Image / Edit / Video / Utility**; within each
  group it follows the manifest `order`.
- Video stays on Wan 5B Q8 + VACE 1.3B. The larger video models do not fit this
  GPU/RAM pair; see the video section.

"Warm" means the model is already resident. The first job after ComfyUI starts,
or after it evicts a model, also pays disk-load time.

Wan is the slow path on 8 GB. Both `wan_t2v` and `wan_i2v` now **default to a
480p draft** (848×480, 25 frames, 8 steps) and offer **Standard** and **Final**
720p presets. On this GPU a 720p / 121-frame clip is roughly an hour, and most
of that is VAE decode — not sampling. For quick tests use the draft. For
keepers, choose **Final**, start it, and let the decode run; the UI warns after
five minutes of post-sampling.

All three video profiles now decode with **VAEDecodeTiled** (256 px tiles,
64 px overlap, 64-frame temporal chunks) instead of a full-frame VAE decode.
That is the single biggest stability win on 8 GB: the VAE is where VRAM spikes,
not the sampler. Sampling still uses `uni_pc`; the draft presets keep frames
and steps low.

### FLUX 3 Klein weights

FLUX 3 Klein ships from a gated Hugging Face repo. The one-time setup is:

1. accept the FLUX Kommunity license on
   `black-forest-labs/flux-3-image-klein-comfy`;
2. create a **read** token and run `hf auth login`;
3. download `flux3-image-klein-int8-convrot.safetensors` (5.8 GB),
   `qwen3vl_4b_int8_convrot.safetensors` (4.9 GB) and `flux2-vae.safetensors`
   (0.34 GB) into `models/diffusion_models`, `models/text_encoders` and
   `models/vae`.

The token is only a download credential; inference is local. The optional Qwen3.5
9B prompt upsampler is not installed. Kiyora's **Enhance prompt** does the same job
with the local LLM. Both profiles run the distilled model at **16 steps, CFG 1**;
the edit profile resizes each of up to two references to about 1 MP and
samples from their latents.

### Which video models fit this box

| Model | Local on 8 GB / 19 GB? | Notes |
|---|---|---|
| **Wan 2.2 TI2V-5B Q8** | **Yes** | The 8 GB sweet spot. The Q8_0 GGUF is ~5.4 GB, and both Wan profiles use it. 480p drafts are the practical loop. |
| Wan 2.2 14B + LightX2V | No | Two 14B experts (high/low noise) plus the UMT5 encoder; even Q4 exceeds 19 GB of RAM. The official path asks for 80 GB. |
| LTX-2.3 22B | No | 29.5 GB FP8 + 9.5 GB Gemma encoder; ~60 GB RAM with a 16 GB card. Only realistic on a rented 24 GB+/64 GB GPU. |
| HunyuanVideo 1.5 | Marginal | 8.3B, 14 GB minimum with offload, ~25 GB RAM at 480p; slower than Wan 5B here. |

The realistic local split is **Wan 5B for T2V/I2V**, **VACE 1.3B for video
edit**, and **nothing larger until the paid GPU is configured**. LTX-2.3's
synchronized audio is attractive, but it belongs on the paid path, not this
GPU.

### stable-diffusion.cpp support

Profiles default to ComfyUI. To make a profile available on the optional
stable-diffusion.cpp engine, add `workflows/<id>/stable_diffusion_cpp.json` next
to the manifest and workflow. It declares:

- `mode` (`img_gen` or `vid_gen`);
- `model` / `models` / `recipe` and optional `model_fields` for native model
  selection;
- engine-specific `requires_models` (these replace the manifest list on that
  engine);
- `params` mapping shared field keys to native request paths (with sampling and
  output defaults);
- `input` / `inputs`, `supports_loras`, `features` and `unsupported` flags.

Shipped sidecars cover `sdxl_fast`, `sdxl_photo`, `sdxl_edit`, `flux3_klein`,
`flux3_edit`, `wan_t2v`, `wan_i2v` and `vace_edit`; `remove_bg` is
engine-independent. `sdxl_inpaint`, `upscale` and Paid profiles stay
ComfyUI-only. See [local-engines.md](../reference/local-engines.md) for the
engine contract, requirements and selection policy.

### Adding a profile

Create `workflows/<id>/` with two files — no Python changes needed:

```
workflows/my_profile/
├── manifest.json     # metadata, field definitions, param → node mapping
├── workflow.json     # ComfyUI API-format graph
└── stable_diffusion_cpp.json  # optional native sidecar for the second engine
```

`manifest.json`:

```json
{
  "id": "my_profile",
  "name": "My Profile",
  "description": "what it does",
  "kind": "image",
  "order": 50,
  "requires_models": ["checkpoints/foo.safetensors"],
  "input": {"node": "10", "input": "image", "kind": "image"},
  "params": {
    "prompt":   {"node": "2", "input": "text"},
    "negative": {"node": "3", "input": "text"},
    "seed":     {"node": "5", "input": "seed"},
    "filename_prefix": {"node": "9", "input": "filename_prefix"}
  },
  "defaults": {"steps": 20},
  "fields": [
    {"key": "steps", "label": "Steps", "type": "int", "default": 20,
     "min": 1, "max": 50, "advanced": true}
  ]
}
```

Rules:

- `workflow.json` must be **API format**
  (`{"node_id": {"class_type": ..., "inputs": {...}}}`).
- `params` maps a manifest key to `{"node": "<id>", "input": "<input name>"}`.
- `prompt` and `negative` are injected automatically.
- `input` wires an uploaded file into the graph (edit / I2V).
- `filename_prefix` is always namespaced to `kiyora/<job_id>`.
- `requires_models` paths are relative to `KIYORA_MODELS_DIR`.

After adding a profile, choose **Reload profiles** in **Settings → Models** or
reload via:

```bash
curl -X POST http://127.0.0.1:7860/api/profiles/reload
```

For the read-only onboarding UI — models root, reported folders, missing-model
warnings, exact filenames and the **Copy path**, **Open folder**, **Reload
profiles**, **Read model guide** and **Review workflow import** actions — see
[custom-models.md](custom-models.md). The same guide covers using an existing
profile with your own files, adding a custom profile, Hugging Face download
examples, gated repositories and the ext4 warning.
