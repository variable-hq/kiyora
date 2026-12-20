# Paid backend setup

Kiyora's Paid scope can address a ComfyUI-compatible backend supplied by the
operator. The core ships no enabled paid host, credentials, private model files,
or provider-specific account data.

## Configure a backend

1. Copy `backends.example.json` to the configured backend file.
2. Keep the Local entry and add a remote ComfyUI URL.
3. Store any bearer token in the environment variable named by `token_env`;
   do not put credentials in tracked JSON.
4. Use the standard workflow set from `workflows/`. Model filenames in custom
   workflows must be compatible with the target ComfyUI installation.
5. Restart Kiyora and use **Settings → Paid → Test** before queuing work.

Paid routing is a location choice, not a content-policy exception. The backend
and selected workflow must remain allowed by the server-side rating policy.
Rated user extensions are never selected by setup and require an explicit
advanced opt-in plus a caller-supplied overlay entry.

## Cost controls

The local ledger estimates cost from the backend's `estimate_usd`, `hourly_usd`
and `max_usd` values. It is not a provider invoice. Start with `paid_confirm`
enabled and verify the backend's own billing and shutdown controls.

## Acceptable use

Use models according to their licences and the backend provider's acceptable-use
policy. Configure only lawful content and respect third-party rights.

## Remote backends

Local is the default and stays self-contained. You can also point Kiyora at **any
remote ComfyUI instance** — an HF Inference Endpoint, HF Space, RunPod, or
another machine — while Kiyora keeps the queue, history, metrics and notifications.

Copy `backends.example.json` to `backends.json` (gitignored). It ships the local
backend plus the **disabled Vast.ai Paid stub**; the Paid section below covers
that entry. Any other remote ComfyUI is one object in the top-level `backends`
array:

```json
{
  "default": "local",
  "backends": [
    { "id": "local", "kind": "local", "url": "http://127.0.0.1:8188" },
    {
      "id": "remote",
      "label": "Remote ComfyUI",
      "kind": "remote",
      "url": "https://YOUR-COMFY.example",
      "check_models": false,
      "enabled": true
    }
  ]
}
```

The file is always a wrapper object; a bare backend entry is ignored.

With more than one enabled backend the composer shows a **Run on** selector, and
each job records which backend produced it.

| Field | Meaning |
|---|---|
| `id` | stable name stored on jobs |
| `label` | what the UI shows |
| `kind` | `local` gets the startup hint; `remote` does not |
| `url` | ComfyUI base URL |
| `token` / `token_env` | bearer token sent as `Authorization`; prefer `token_env` |
| `check_models` | verify `requires_models` locally. Set **`false`** for remote |
| `enabled` | hide a backend without deleting it |

### What a remote ComfyUI can and cannot do

- **Works:** a GPU-backed VM/pod (Vast.ai, RunPod) or an HF Endpoint/Space
  running ComfyUI. Kiyora uses `/prompt`, `/ws`, `/history`, `/view` and, for
  reference inputs, `/upload/image`, so the remote side must be ComfyUI with the
  same custom nodes and models.
- **Does not work:** task-specific serverless APIs (HF Inference Providers,
  fal, Replicate). They do not speak ComfyUI's graph API and cannot run the
  configured workflow graphs.
- **Inputs:** remote jobs upload each reference through `/upload/image`; local
  jobs copy into `KIYORA_COMFY_INPUT_DIR`.
- **Costs:** remote GPU time is billed by the provider, and endpoints cold-start
  (often 1–5 min).

You can test routing by pointing a second backend at your local ComfyUI URL.

## Paid (remote GPU)

Paid routing is for a **remote ComfyUI running on a GPU you rent** or a
self-hosted server. You keep control of the model files and graph stack. The
host's acceptable-use policy still applies; rating policy is enforced in Kiyora
before any remote job is queued.

### Configure

The shipped example entry is a **disabled remote stub**. Replace it with the
address of your compatible ComfyUI host:

```json
{
  "id": "paid-gpu",
  "label": "Paid · Remote GPU",
  "kind": "remote",
  "url": "http://127.0.0.1:8189",
  "check_models": false,
  "enabled": false,
  "tier": "paid",
  "estimate_usd": 0.60,
  "hourly_usd": 0.50,
  "max_usd": 1.0,
  "nsfw_allowed": false
}
```

- `kind: remote` puts it in the Paid scope.
- `enabled: false` keeps the switch off until the instance and tunnel are ready.
- `tier: paid` puts it in the paid budget path.
- `estimate_usd` reserves budget at submit. `hourly_usd` is used to settle the
  actual time-based cost after the job; set it to the rate you actually rent
  (a 24 GB card is cheaper than a 48 GB one).
- `max_usd` is an optional hard ceiling for one job. The effective limit is the
  lower of the profile's `max_usd`, the backend's `max_usd` and the Settings
  per-job cap.
- `nsfw_allowed: false` is the shipped backend default. Rated caller-supplied
  overlays still require both server-side opt-in and a compatible backend.
- `check_models: false` because the model files live on the remote host.
- `token_env` is only needed for a public URL behind a bearer proxy; the SSH
  tunnel needs no token.

The core ships the paid Wan profiles with standard, operator-managed model
filenames. Use `docs/guides/paid-backend.md` to configure and test a host; Kiyora does
not start, stop or bill that host. Reference images for paid edit are uploaded
to the instance's ComfyUI input folder; results are downloaded back into
`data/outputs`.

The Paid video profiles target **Wan 2.2 A14B**, which is the quality jump
over the local TI2V-5B: two fp8 models (high-noise then low-noise) per task, the
UMT5 text encoder and the Wan 2.1 VAE, at 16 fps. Open
**Advanced → Weights → Custom** to match the host's four filenames. 24 GB
handles 480–640p; 48 GB is the
comfortable 720p target, and a 5-second 720p clip at 20 steps takes roughly
10–25 minutes. The T2V pair is 28.6 GB and the I2V pair another 28.6 GB, so plan
on 60 GB of disk for one task and 100 GB for both. The `_fast` pair bakes the
4-step LightX2V high/low LoRA files into the graph and locks CFG at 1.0 for
cheap drafts; the filenames are editable in **Advanced**. Selected catalogue
LoRAs chain into both A14B models, so install the same file on the host first.
`vace_edit_paid` is the Paid video edit profile (Wan 2.1 VACE 14B, fp16 by
default — use a 48 GB card or point `unet_name` at an fp8 build on 24 GB) and
is also the default for revising a Paid video. Base Wan adds no refusal layer,
but the provider's acceptable-use policy still applies.

For development without a pod, `backends.json` may include a `paid-local`
entry: a `remote` backend pointed at this machine's ComfyUI with
`tier: standard`. It activates the Paid scope and exercises the remote upload
and `/view` download path at zero cost; disable it once `paid-gpu` is live. The
paid route logs `paid_reserved`, `paid_settled`, `paid_refused`,
`remote_*` and `backend_probe` events to the resolved state log directory.

Pick a Paid profile (gold coin chip) in the composer. **Run on** appears only
when more than one backend can serve the selected profile; choose the backend
there. Paid runs ask for confirmation with the estimate; turn that off with
**Ask before each paid run** in Settings → Paid.

### Budget

**Settings → Paid** is global. It defaults to a
**$10 monthly pool** and a **$1 per-job cap**, lists each paid backend with a
health dot and a **Test** button (ComfyUI version, GPU, VRAM, latency), shows
the last five ledger rows with links to their jobs, and holds the **Ask before
each paid run** toggle. The toggle is a UI preference: API callers are still bounded by the cap and pool,
but do not show a dialog. Kira's typed tools, including retry, run Local-only and
cannot enqueue Paid jobs.
The worker:

1. reserves the estimate before queueing,
2. blocks if the estimate exceeds the cap or the remaining pool,
3. settles the actual cost when the job finishes,
4. releases the reservation if a queued job is deleted.

The local ledger is a guard, not a billing system; the provider invoice is the
source of truth. A long-running job can settle above its estimate.

### Cost control

- Prefer **480p video drafts** on a 24 GB card. Native 720p is for keepers.
- **Do not upscale video frames** as a default; per-frame upscaling is slow and
  flickers. Use 480p as a draft, then generate the final at 720p.
- **Stills** at 768–1024 then local ×2 upscale are usually worth it.
- The default $1 cap comfortably fits 480p work and a 720p 5-second Wan clip.
  Longer clips on a premium 48–80 GB card can approach it, so raise the cap only
  when you mean to spend more.

### Status API

`GET /api/paid` returns the month, monthly pool, cap, spent, reserved,
remaining, recent ledger rows and configured paid backends.
`GET /api/backends/{id}/probe` checks one backend's ComfyUI and returns its
version, GPU, VRAM and latency.
