# Kiyora — V1 plan and what is left

> **Status:** working reference. The V1 core is built. What remains is operator
> work (qualification, public history, release) and post-V1 features. Delete this
> file once the release gate below is met.

## Goals

Kiyora is a lightweight, portable, configuration-driven prompt-to-media studio:

1. Named **Kiyora** (product) and **Kira** (assistant) everywhere.
2. Shareable as a public core, with private workflows, models and backends kept in
   a separate overlay.
3. **SFW by default.** Rated content comes only from a user-supplied overlay with
   an explicit, server-enforced policy.
4. A zero-decision start: free, no-login local models, detected hardware,
   pre-ticked compatible choices, and honest warnings when a choice exceeds specs.
5. Local Qwen as the default Kira provider; other providers are configurable.

Principles: localhost only by default; one Python package, SQLite, vanilla JS and
no build step; managed or external ComfyUI; optional capabilities degrade
gracefully; hardware detection advises and only impossible states block.

## Built (V1 core)

| Area | State | Where to read |
|---|---|---|
| Naming, brand and UI | Done. Obsidian Tide / Mist, SVG marks, self-hosted Geist, Create and Studio layouts, command palette, phone tab bar | [BRANDS.md](../../BRANDS.md) |
| Self-contained core | Done. `kiyora` CLI (start, up, stop, status, doctor, setup, models, logs, free, ask, mcp), TOML config, XDG paths, packaged assets, CI and lock files | [operations](../guides/operations.md), [configuration](../guides/configuration.md) |
| SFW baseline and catalog | Done. Public starter catalog with exact bytes and SHA-256, multi-file bundles, rating gate enforced server-side | [model-catalog](../reference/model-catalog.md) |
| Download manager | Done. Resume, cancel, retry, verify, repair, safe destinations | [model-downloads](../reference/model-downloads.md) |
| Setup and fit | Done. Hardware detection, fit verdicts (Recommended, Runs slower, Exceeds specs, Unsupported), fallback variants, CPU-offload RAM estimate, Model Manager, managed or external ComfyUI | [operations](../guides/operations.md) |
| Assistant providers | Done. Qwen Local default, OpenAI-compatible endpoint, OpenCode CLI, capability-aware modes, Enhance on the shared provider | [assistant-providers](../reference/assistant-providers.md), [kira](../guides/kira.md) |
| Runtime reliability | Done. GPU orchestration, live VRAM/RAM meters, OOM guidance, step progress, cancel, live preview, ComfyUI API and UI workflow import with missing-node reports | [reference](../reference/reference.md) |
| Overlays | Done. Data overlays (workflows, LoRAs, Studio templates, models, backends) plus opt-in code plugins, validated by `kiyora doctor --overlay` | [overlays](../guides/overlays.md) |
| Studio, MCP, Kira tools | Done. Draft, lock, produce; exports; MCP server; server-enforced agent scope | [studio](../guides/studio.md), [mcp](../guides/mcp.md) |

## Pending before release

These are the V1 cutoff items that code cannot close:

1. **Live qualification.** Run [v1-qualification](v1-qualification.md) on a real
   renderer with an approved candidate and overlay, and record the evidence.
2. **Public history.** Audit the history for personal paths and rated references,
   then publish from a scrubbed snapshot rather than a direct push.
3. **Release.** Tag the first version, publish the wheel and sdist, and run the
   fresh-install smoke check from the published artifacts.
4. **macOS qualification.** Apple Silicon (MPS) setup is provisioned and verified
   through model setup; confirm it on real hardware as part of item 1.
5. **Social preview.** `docs/brand/social-preview-1280x640.png` is not made yet.

## Post-V1 (not blockers)

- **V1.1, editing and daily polish:** mask and canvas inpainting beyond the current
  region edit, erase and expand, transparent PNG, highres presets; LoRA stack
  search, ordering and family-fit warnings; gallery folders, tags, trash and
  restore, multi-select.
- **V1.2, video and continuity:** end-frame and reference-driven animation,
  extend with overlap, per-family clip lengths, long-video planning with one
  stitched result.
- **V2, optional packs:** Kira-to-Create confirmation handoff; motion control,
  lipsync, music, 3D or LoRA training only as opt-in packs; remote or mobile
  access; benchmarking tools.
- **Never in core:** an all-in-one chat, coding-agent or computer-control scope;
  uncensored or rated defaults; a cloud marketplace; AGPL code copied from
  reference projects.

## Private overlay topology

```text
Public core: kiyora            Private repo: kiyora-private
app, CLI, wizard, SFW  ◄────── overlay (workflows, models, LoRAs,
catalog, docs                  samples, backends), config, wrapper
        pinned tag or package
```

The public repo carries no secrets, personal paths, rated assets, or weights. The
private repo pins a public tag and launches it with `KIYORA_OVERLAYS` and
`KIYORA_CONFIG`; see the [wrapper example](../guides/overlay-wrapper-example.md).
Precedence is defaults, then user config, then overlay directories, then
`KIYORA_*` environment, then runtime settings.

## Release gate

V1 ships when:

- `kiyora` boots on a clean machine with no personal scripts and a fresh install
  can detect hardware, propose and install a fitting starter, and open the UI
  after one confirmation;
- over-spec choices warn with numbers and need an explicit override, while
  impossible disk or runtime states block clearly;
- Kira works on local Qwen with no cloud account and another OpenAI-compatible
  endpoint can be configured and tested;
- the public repo contains no rated assets, personal config or personal naming;
- the private overlay runs against a pinned public tag and validates with doctor;
- tests, lint, JS syntax checks and the fresh-install smoke check pass, and the
  live qualification above is recorded.
