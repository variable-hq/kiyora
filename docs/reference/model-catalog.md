# Model catalog contract

`models/catalog.json` is the public, no-login starter metadata. T007 owns
discovery, strict validation and packaging only. It does not download files,
expose setup/model commands, or change browser/API payloads.

The default loader path is `config.MODEL_CATALOG`, normally the packaged
`models/catalog.json`. `KIYORA_MODEL_CATALOG` or `[models].catalog` can select
another strict catalog for an offline/private installation.

Catalog entries are intentionally revision-pinned. Every artifact includes:

- the source repository/revision and exact HTTPS resolve URL
- exact source and fresh-installed byte counts
- lowercase SHA-256
- safe relative ComfyUI destination
- no-login auth state and source license

| Bundle/variant | Official source | Revision | Files / exact bytes | License |
| --- | --- | --- | --- | --- |
| SDXL Lightning 4-step | ByteDance/SDXL-Lightning | `c9a24f48e1c025556787b0c58dd67a091ece2e44` | one 6,938,040,682-byte checkpoint | CreativeML Open RAIL++-M |
| Wan 2.2 T2V 14B FP8 | Comfy-Org/Wan-2.2 | `5df3a4a3ed0628002308022198249dbbbd045d09` | two 14,293,923,632-byte denoisers, 6,735,906,897-byte text encoder and 253,815,318-byte Wan 2.1 VAE | Apache-2.0 |
| Wan 2.2 TI2V 5B | Comfy-Org/Wan-2.2 | `5df3a4a3ed0628002308022198249dbbbd045d09` | 9,999,658,848-byte denoiser, 6,735,906,897-byte text encoder and 1,409,400,960-byte VAE | Apache-2.0 |
| Segmind SSD-1B | segmind/SSD-1B | `60987f37e94cd59c36b1cba832b9f97b57395a10` | one 4,465,671,322-byte checkpoint | Apache-2.0 |
| SDXL Lightning 4-step (quantized GGUF) | mzwing/SDXL-Lightning-GGUF | `4fe21f71b298e088be341bb6545f6a2df950b5ff` | one 2,584,858,432-byte `checkpoints/sdxl_lightning_4step.q4_0.gguf` (`engines: ["stable_diffusion_cpp"]`) | OpenRAIL++-M (SDXL Lightning derivative) |

The Wan 2.2 14B variant intentionally uses the `wan_2.1_vae.safetensors`
companion (253,815,318 bytes, SHA
`2fc39d31359a4b0a64f55876d8ff7fa8d780956ae2cb13463b0223e15148976b`), while the
TI2V 5B variant uses `wan2.2_vae.safetensors`.

The repository API LFS `size` and `sha256` fields are the source of the exact
artifact metadata. `gated: false` and `auth: none` were verified for each
repository. Hardware VRAM/RAM thresholds are Kiyora fit estimates for T008,
not claims made by the artifact publishers. Variants may carry an optional
`engines` array (`comfyui`, `stable_diffusion_cpp`); when absent, a variant is
ComfyUI-compatible. The quantized SDXL Lightning starter is
stable-diffusion.cpp-only and requires 7,680 MiB RAM, an estimate that has not
been tested live. Requirement objects may
also declare optional `os_min_version`, `unified_memory_min_mib` and
`unified_memory_recommended_mib`; managed backends include `metal`.

The shipped catalog's current defaults are one image bundle and one video
bundle. Variants may declare ordered fallbacks, but the loader rejects unknown,
cross-bundle, self-referential or cyclic fallback IDs. Engine-specific variants
list the profiles whose request mapping they target (the quantized stable-diffusion.cpp
starter lists `sdxl_fast`); runtime gating and live model availability remain
separate checks. See [local-engines.md](local-engines.md).

Hardware fit is defined by the fixture
`tests/fixtures/model_fit_contract.json`. Capacity values are MiB and nullable
when a probe is unknown. `source_bytes_total` is download size;
`disk_bytes_total` is the fresh installed footprint. Free disk, free VRAM and
available RAM remain measured facts, but only confirmed missing runtime or a
known inaccessible/insufficient install destination is a hard block. T008 owns
the evaluator and must recheck actual destination headroom immediately before
download work.

The fixture is keyed by catalog variant id. `requirement` mirrors the loaded
variant's `source_bytes_total`, `disk_bytes_total` and `requirements` fields;
each case names `evaluated_variant_id` and any `selected_variant_id`. A
consumer adapter should therefore read:

- `bytes_total` from `variant.source_bytes_total`
- `bytes_disk` from `variant.disk_bytes_total`
- fit thresholds/backends from `variant.requirements`
- fallback order from `variant.fallback_variant_ids`

## T011/T016 operation handoff

`tests/fixtures/model_operation_contract.json` is a wire-contract preview, not
a downloader implementation. A model operation carries an action, attempt,
monotonic revision, state, grouped/per-file progress, allowed actions, safe
relative destinations and a structured error. Transitions are action-specific:

- `install`: pending → downloading → verifying → ready, with pause/cancel/failure
- `verify`: pending → verifying → ready/failure; verification never repairs
- `repair`: may fetch replacements, then always finish through verification

Pause/resume stays in the same attempt. Retry starts a new attempt and records
whether partial files were reused. A missing/idle rate or ETA is `null`, and
`ready` means every required file has been verified. UI payloads must contain
neither credentials, download URLs, absolute filesystem paths nor opaque resume
tokens.
