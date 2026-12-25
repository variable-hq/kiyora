# Custom models

Bring your own model files without a terminal. Kiyora's model onboarding is
read-only: it shows where models belong, discovers existing model folders outside
Kiyora's own directory, reports whether each profile has its required files, and
lists the complete model inventory after approval. It never moves, links or
rewrites existing weights.

Open **Settings → Models → Custom models** to see the resolved writable models
root, approved read-only model folders, folders reported by the active local
engine, warnings, missing profile requirements and the complete list of model
files under approved sources. The Local engine card above it selects ComfyUI or
stable-diffusion.cpp and shows each engine's requirements and probe controls.

## Key facts

- **One writable root, extra read-only sources.** `KIYORA_MODELS_DIR` is the only
  model destination for downloads, installs, verification and repair. Existing
  folders elsewhere on the machine can be approved as read-only sources for
  discovery, inventory and profile availability (also configurable with
  `KIYORA_MODEL_PATHS` / `[models].paths`). Read-only sources are never write
  targets, even when an adopted ComfyUI root overlaps them or through a symlink
  alias.
- **Auto-detect existing models.** **Find existing models** asks the active local
  engine for its model folder paths and checks a small fixed list of common local
  install locations. ComfyUI reports folders through `/internal/folder_paths`;
  stable-diffusion.cpp uses its owned launch roots or a verified
  `/sdcpp/v1/model-files` response. Reported categories whose
  folders do not exist, and non-model folders such as `custom_nodes` and
  `datasets`, are ignored. Detected folders are shown as candidates with
  category hints and are not recursively scanned until approved. A fresh Kiyora
  instance with an empty primary models root uses the same machine/runtime
  signals; it does not need another Kiyora's saved state.
- **Manual fallback is always available.** **Add model folder manually** accepts
  a `~` or absolute path, for a models root with standard subfolders or a single
  category folder. Preview validates the path, category mapping and overlaps
  without enumerating files. If auto-detect fails or finds nothing, the manual
  form opens and focuses automatically. On slow Windows mounts
  (`/mnt/c`, `/mnt/d`, `/mnt/e`), confirmation is required before any filesystem
  probe.
- **Renderer visibility and search order.** An extra source satisfies a profile
  only when the active local engine renderer for that job proves the source's
  category folder and the required file is the effective match in its folder
  search order. Duplicate filenames are reported as shadowed. An earlier
  unapproved folder blocks resolution only when it contains the requested file
  or cannot be checked; missing files in earlier folders are skipped, and
  unapproved folders that contain the file or cannot be checked are reported as
  unresolved shadow risk. When the active engine is offline, unverified or does
  not expose folder paths, existing primary-root checks keep working but extra
  sources do not count as available. Remote renderers never trigger local
  filesystem detection. An adopted stable-diffusion.cpp tree is never edited or
  auto-approved; its folders are offered as read-only candidates like any other
  detected folder.
- **Complete inventory listing.** Approved sources and the models root are
  listed in full through bounded pages and a cancellable read-only scan; the
  legacy 2000-file single-shot cap applies only to bounded chat/context
  snapshots. A cancelled or incomplete scan is never presented as a full list.
  **Rescan** starts a fresh scan; **Cancel scan** stops scheduling further work.
- **Matching subfolders and exact filenames.** `checkpoints/foo.safetensors`
  means the file must be at `<folder>/checkpoints/foo.safetensors` in a folder
  visible to the active engine. Folder and filename case matter, and
  stable-diffusion.cpp profiles may require different files or component slots
  than the ComfyUI manifest (for example quantized GGUF checkpoints). Configured primary-root
  folders may use intentional symlinks to external ext4 model storage; extra
  source category symlinks escaping their source root are rejected.
- **Reload after changing files.** Add or remove a file, then choose **Reload
  profiles** in the Custom models card or the missing-model warning. Availability
  and the inventory update without restarting Kiyora. `kiyora restart` also
  reloads them.
- **Read-only inventory.** The card shows folders reported by ComfyUI for
  context; a folder that is not an approved source and is marked
  `reported · unverified` is shown by path only (status unknown, not scanned) and
  is never a write target. Reported folders are only inspected when their
  resolved path is inside an authorized local models root, and symlinks inside a
  reported folder are only followed when their targets resolve inside those
  roots; unresolved or outside targets are skipped with a warning. Approved
  extra sources are always read-only and scanned only within their own folders.
  Kiyora's own `.kiyora-downloads` and `.kiyora-trash` folders and ComfyUI's
  `custom_nodes` and `datasets` are left out. Warnings such as `.part` files,
  broken symlinks, slow mounts, shadowing or unreadable entries are
  informational.
- **Repair wizard stays out of the way when another profile works.** Once the
  configured ComfyUI runtime and Local Qwen are ready and at least one Local
  generation profile already has its models installed, a missing optional
  starter-pack download (such as SDXL Lightning 4-step) is not treated as an
  active setup issue; use Settings → Models only if you want to install it.
  Utility-category profiles such as Upscale do not count as a generation
  profile. Incomplete or mismatched starter files are still reported with the
  repair action, and with no usable Local profile a missing starter still appears.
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
2. If models already exist elsewhere, choose **Find existing models**. Select
   the folders you trust (for example a local ComfyUI `models` tree), choose
   **Add selected**, and wait for the read-only scan to complete. Or choose
   **Add model folder manually**, enter the path and optionally a single
   category, preview it, and choose **Add source**.
3. Pick a profile in Create. If its files are missing, the composer shows a
   **Missing models** warning listing the exact required filenames for the active
   engine. Use **Copy required filenames**, **Open models folder**, **Reload
   profiles** or **Ask Kira**. A source not visible to the active engine must
   first be added to that engine's folder configuration: ComfyUI uses
   `extra_model_paths.yaml`; an owned stable-diffusion.cpp server receives
   resolved roots on launch, while an adopted server must be reconfigured by the
   user. Kiyora never edits an external or adopted engine automatically.
4. Put any missing required file in the matching subfolder under a visible
   source (usually the models root), for example `checkpoints/`,
   `diffusion_models/`, `text_encoders/`, `vae/` or `loras/`. A file in the
   wrong folder or with a case difference appears under **Near misses** with a
   suggestion.
5. Choose **Reload profiles**. The missing-model warning disappears when the
   profile becomes available on the selected renderer.

The inventory and warning also refresh when you reopen **Settings → Models** or
return focus to the Kiyora window, without resetting an unchanged Create draft
(manual size, presets or selected LoRAs).

## Path 2 — add a custom profile

A profile is two files under `workflows/<id>/`: `manifest.json` and an
API-format `workflow.json`. No Python changes are needed. List every model the
workflow uses in `requires_models`, relative to a visible model source:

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
   required model files under a visible source, and reload profiles.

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
  path and filename from the warning, confirm the source is marked visible to the
  active engine's renderer, then choose **Reload profiles**. Open the Custom
  models card and look under **Near misses**, and check whether another folder
  earlier in the engine's search order shadows the filename.
- **Detected folder is not visible to the active engine:** add the folder to that
  engine's folder configuration (ComfyUI's `extra_model_paths.yaml`, or reconfigure
  an adopted stable-diffusion.cpp server), restart/reload the service, and choose
  **Rescan** or reopen Settings. Kiyora never edits an external/adopted engine
  configuration.
- **Auto-detect finds nothing:** the manual form opens automatically; enter the
  folder path and category there. Automatic discovery never crawls the home
  directory or whole disks.
- **`.part`, `.tmp`, `.download` or `.incomplete` warnings:** remove the
  unfinished download or finish it, then reload profiles.
- **Models root missing or not writable:** check `KIYORA_MODELS_DIR` in
  `kiyora.toml` or the environment (see [configuration.md](configuration.md)).
  On WSL, confirm the ext4 VHDX/model disk is mounted before starting Kiyora (see
  [operations.md](operations.md)).
- **Need Kira's help:** choose **Ask Kira** beside a warning, missing profile or
  failed operation. Kira can read the live model inventory through her typed
  tools but will not download or move files. Reloading through
  `kiyora_reload_profiles` compares against the last observed availability
  snapshot and also reports which profiles are currently available.
