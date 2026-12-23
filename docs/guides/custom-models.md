# Custom models

Bring your own model files without a terminal. Kiyora's custom-model
onboarding is read-only: it shows where models belong, whether each profile has
its required files, and what is missing. It never downloads weights, moves or
links files, writes profiles, or runs a workflow for you.

Open **Settings → Models → Custom models** to see the resolved models root,
ComfyUI-reported folders, warnings, missing profile requirements and a bounded
list of the model files under the root. A model is available when every path in
the profile's `requires_models` exists under `KIYORA_MODELS_DIR`.

## Key facts

- **Matching subfolders and exact filenames.** `checkpoints/foo.safetensors`
  means the file must be at `<KIYORA_MODELS_DIR>/checkpoints/foo.safetensors`.
  Folder and filename case matter. Nested subfolders are discovered by a bounded
  recursive scan, and each distinct exact `requires_models` file under the
  configured root is checked directly and prioritized within the inventory cap,
  so a required nested checkpoint stays visible even when loose or duplicate
  reported files fill the scan limit. Configured folders may use intentional
  symlinks to external ext4 model storage; manifest paths must still be
  relative and stay within the configured layout.
- **Reload after changing files.** Add or remove a file, then choose **Reload
  profiles** in the Custom models card or the missing-model warning. Availability
  and the inventory update without restarting Kiyora. `kiyora restart` also
  reloads them.
- **Read-only inventory.** The card shows folders reported by ComfyUI for
  context; a folder marked `reported · unverified` is shown by path only (status
  unknown, not scanned) and is never a write target. Reported folders are only
  inspected when their resolved path is inside an authorized local models root,
  and symlinks inside a reported folder are only followed when their targets
  resolve inside those roots; unresolved or outside targets are skipped with a
  warning. Kiyora's own `.kiyora-downloads` and `.kiyora-trash` folders and
  ComfyUI's `custom_nodes` and `datasets` are left out. Warnings such as `.part`
  files, broken symlinks, search truncation or a slow `/mnt/c` mount are
  informational.
- **Ask Kira when unsure.** The Custom models card, missing-model warning and
  failed model-operation cards have **Ask Kira** buttons that open Kira with the
  profile id, missing filenames, models root or operation error prefilled. The
  deep link `/?chat=1&ask=<text>` opens and prefills the Kira drawer without
  sending the message.

> **Keep models on ext4 — never on `/mnt/c`, `/mnt/d` or `/mnt/e`.** Windows
> drives go through WSL's 9p layer, where random model reads are about 100×
> slower. On WSL, store weights on the Linux ext4 filesystem or a dedicated ext4
> VHDX (commonly `/mnt/ai`) and point `KIYORA_MODELS_DIR` at it. Symlinks into
> the models root are fine when they target files on ext4; avoid symlinks into
> Windows drives.

## Path 1 — use an existing profile

1. Open **Settings → Models → Custom models**. The resolved models root is shown
   at the top, with **Copy path**, **Open folder**, **Reload profiles** and
   **Read model guide** actions.
2. Pick a profile in Create. If its files are missing, the composer shows a
   **Missing models** warning listing the exact required filenames. Use **Copy
   required filenames**, **Open models folder**, **Reload profiles** or **Ask
   Kira**.
3. Put each required file in the matching subfolder under the models root, for
   example `checkpoints/`, `diffusion_models/`, `text_encoders/`, `vae/` or
   `loras/`. A file in the wrong folder or with a case difference appears under
   **Near misses** with a suggestion.
4. Choose **Reload profiles**. The missing-model warning disappears when the
   profile becomes available.

The inventory and warning also refresh when you reopen **Settings → Models** or
return focus to the Kiyora window, without resetting an unchanged Create draft
(manual size, presets or selected LoRAs).

## Path 2 — add a custom profile

A profile is two files under `workflows/<id>/`: `manifest.json` and an
API-format `workflow.json`. No Python changes are needed. List every model the
workflow uses in `requires_models`, relative to `KIYORA_MODELS_DIR`:

```json
{
  "id": "my_profile",
  "name": "My Profile",
  "description": "My own ComfyUI workflow",
  "kind": "image",
  "requires_models": [
    "checkpoints/my-checkpoint.safetensors",
    "vae/my-vae.safetensors"
  ]
}
```

Put the files under the matching model folders, choose **Reload profiles** in
**Settings → Models**, and check the Custom models card or the composer warning
for anything still missing. The complete manifest and field mapping reference is
in [profiles.md](profiles.md).

## Path 3 — review and import a workflow

1. Choose **Review workflow import** in the Custom models card (or **Settings →
   Services → Workflows → Review workflow import**).
2. Pick a configured renderer, paste a ComfyUI API or UI workflow, or choose a
   JSON file, then choose **Review with renderer**.
3. The review reports node availability and missing nodes before anything runs.
   It creates no profile, download, job or executable workflow.
4. If you want to keep the reviewed graph as a profile, add its
   `workflows/<id>/manifest.json` and `workflow.json` as in Path 2, place any
   required model files under the models root, and reload profiles.

## Downloading with Hugging Face (copyable example)

Kiyora does not download models for you. If you use the Hugging Face CLI, install
it once and copy this FLUX 3 Klein example (adjust the models root if yours is
not `/mnt/ai/models`):

```bash
python -m pip install -U "huggingface_hub[cli]"
export KIYORA_MODELS_DIR="${KIYORA_MODELS_DIR:-/mnt/ai/models}"
hf download black-forest-labs/flux-3-image-klein-comfy \
  flux3-image-klein-int8-convrot.safetensors \
  --local-dir "$KIYORA_MODELS_DIR/diffusion_models"
hf download black-forest-labs/flux-3-image-klein-comfy \
  qwen3vl_4b_int8_convrot.safetensors \
  --local-dir "$KIYORA_MODELS_DIR/text_encoders"
hf download black-forest-labs/flux-3-image-klein-comfy \
  flux2-vae.safetensors \
  --local-dir "$KIYORA_MODELS_DIR/vae"
```

After the files finish downloading, choose **Reload profiles** in **Settings →
Models**.

### Gated or private repositories

Some repositories, including FLUX 3 Klein, are gated. Accept the model licence
on the repository page, create a **read** access token on Hugging Face, and log
in before downloading:

```bash
hf auth login
```

You can also pass the token through the `HF_TOKEN` environment variable for a
single command. The token is only a download credential; it is not needed for
local inference and Kiyora never stores or asks for it. Never paste tokens into
Kira chat, profiles or workflow files.

## Troubleshooting

- **Profile stays unavailable after adding a file:** check the exact relative
  path and filename from the warning, then choose **Reload profiles**. Open the
  Custom models card and look under **Near misses** for a wrong folder, case
  mismatch or close name.
- **`.part`, `.tmp`, `.download` or `.incomplete` warnings:** remove the
  unfinished download or finish it, then reload profiles.
- **Models root missing or not writable:** check `KIYORA_MODELS_DIR` in `.env`
  or `kiyora.toml` (see [configuration.md](configuration.md)). On WSL, confirm
  the ext4 VHDX/model disk is mounted before starting Kiyora (see
  [operations.md](operations.md)).
- **Need Kira's help:** choose **Ask Kira** beside a warning, missing profile or
  failed operation. Kira can read the live model inventory through her typed
  tools but will not download or move files. Reloading through
  `kiyora_reload_profiles` compares against the last observed availability
  snapshot and also reports which profiles are currently available.
