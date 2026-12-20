# Private overlay contract

T009 loads data-only overlay roots from `KIYORA_OVERLAYS`, separated by the
platform path separator (`:` on POSIX, `;` on Windows). Roots apply in listed
order after file/TOML defaults, so a later overlay
overrides a stable ID from an earlier overlay or the core. A directly supplied
registry environment override (`KIYORA_MODEL_CATALOG`,
`KIYORA_LORA_REGISTRY`, or `KIYORA_BACKENDS_FILE`) is applied last and wins
collisions. When no overlay declares that resource, the environment selection
retains its legacy replacement behavior instead of merging lower defaults. The
launcher preserves that distinction instead of converting a resolved
TOML/default path into an environment override. No overlay means the existing
registries behave exactly as before.

Each root contains `overlay.json`:

```json
{
  "schema_version": 1,
  "id": "private",
  "name": "Private overlay",
  "version": "1.0.0",
  "requires_core": "0.1.0",
  "workflows": "workflows",
  "loras": "loras",
  "studio": "studio",
  "models": "models/catalog.json",
  "backends": "backends"
}
```

Every resource key must be `null` or a safe relative path inside the root.
`workflows` contains profile directories with `manifest.json`; `loras`
contains `registry.json`; `studio` contains `templates/`; overlay sample media
is intentionally suppressed from public template previews;
`models` names a strict catalog (or a directory with `catalog.json`); and
`backends` contains `backends.json` or is a direct JSON file. Overlay Studio
sample files are accepted as data but their preview records are suppressed
until the sample mount can serve overlay roots.

Merge units are stable IDs:

- workflows, LoRAs, Studio templates and backends: ID replaces the previous
  value
- model catalogs: bundle ID merges at variant ID, preserving base variants the
  overlay does not name

Entries marked `rating: nsfw` remain disabled by default. An explicit advanced
server-side opt-in can admit only caller-supplied overlay entries; core and
environment-selected entries never become rated by that switch, and setup never
offers them. T009 never executes plugins; a plugin field
is rejected as an unknown manifest key. Invalid JSON, IDs, versions, paths,
explicit ratings, missing files and repository shape fail
`kiyora doctor --overlay`. Omitted ratings default to `public`.

`kiyora doctor` alone continues to report package health. Add `--overlay` to
validate all configured overlay roots and their content. The command performs no
network requests, model downloads or service starts.

LoRA mutation commands treat overlay-owned registry paths (including symlink
aliases) as read-only. If a backend file is absent, overlays still start from
the implicit Local backend; a disabled effective default falls back to the
first enabled backend without enabling rated entries.

An overlay's later position in `KIYORA_OVERLAYS` gives it higher precedence.
Ratings are optional on catalog variants and default to `public` when omitted.
Ratings are enforced server-side across direct IDs, jobs, retries, recipes,
Studio, models/downloads, backends and assistant context. Without opt-in, rated
workflows/LoRAs/backends remain disabled, rated catalog variants unavailable,
and rated Studio templates omitted.
