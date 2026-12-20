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
offers them. Invalid JSON, IDs, versions, paths,
explicit ratings, missing files and repository shape fail
`kiyora doctor --overlay`. Omitted ratings default to `public`.

## Plugins (opt-in)

A manifest may add an optional `"plugin": "plugin.py"`, a safe relative path to a
Python file inside the overlay root. Plugins are off by default. They load only when
`allow_overlay_plugins = true` under `[security]` in `kiyora.toml`, or
`KIYORA_ALLOW_OVERLAY_PLUGINS=1`, is set.

**Enabling plugins runs the overlay's Python code inside the Kiyora process with its
full permissions.** It is not inside Kira's chat sandbox. Enable it only for overlays
you wrote or fully trust.

The contract has one version:

```python
API_VERSION = 1            # must be the integer literal 1


def register(api):         # synchronous, exactly one argument
    @api.router.get("/ping")
    async def ping():
        return {"overlay": api.overlay_id}
```

- `api.router` serves under `/api/plugins/<overlay-id>/` behind the same UI token as
  the rest of the API. Plugins register routes directly on `api.router`. Lifecycle hooks
  (`on_startup`, `on_shutdown`, a custom lifespan), nested routers (`include_router`),
  an `async def register` and a generator are rejected.
- A plugin that fails to import or register, or exits (`SystemExit`), is logged
  (`overlay_plugin_failed`) and skipped. It never stops Kiyora or the other overlays, and a bad `plugin` declaration
  (unsafe, unreadable or malformed path) only affects that overlay's plugin, not its data.
- `kiyora doctor --overlay` does not import the plugin. It parses the source and
  checks the path, a literal integer `API_VERSION = 1` and a synchronous, non-generator
  `register(api)` with one positional argument and no required keyword-only arguments,
  and lists each plugin with whether it is enabled. Startup applies the same source
  check before importing, then re-checks what decorators or import-time code can change
  and what only a running plugin shows, such as lifecycle hooks.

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
