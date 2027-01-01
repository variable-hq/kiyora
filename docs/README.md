# Kiyora documentation

The top-level `README.md` is the handbook: setup, operation, the interface and the
main features. These folders hold the detail behind it.

## Guides

How to use, run and configure Kiyora.

| Guide | Covers |
|---|---|
| [operations.md](guides/operations.md) | Commands, services, stack lifecycle, host and WSL notes |
| [configuration.md](guides/configuration.md) | `kiyora.toml`, `KIYORA_*` variables, paths, settings reference |
| [interface-details.md](guides/interface-details.md) | Create view, result viewer, history, compare and metrics in full |
| [profiles.md](guides/profiles.md) | Every profile, its models and timings, and adding your own |
| [generation.md](guides/generation.md) | LoRAs, output presets and post-processing |
| [recipes-and-studio.md](guides/recipes-and-studio.md) | Recipes and the Studio workflow (draft, lock, produce) |
| [studio.md](guides/studio.md) | Studio projects: templates, cast, batch, exports (agent-facing detail) |
| [kira.md](guides/kira.md) | The assistant: agents, sandbox, tools, context and configuration |
| [mcp.md](guides/mcp.md) | Serving Kiyora to external agents over MCP |
| [paid-backend.md](guides/paid-backend.md) | Remote ComfyUI backends, the Paid scope, budget and cost control |
| [integrations.md](guides/integrations.md) | Webhooks, Discord and Telegram, sending media in |
| [security.md](guides/security.md) | Exposure, tokens and the content rating policy |
| [overlays.md](guides/overlays.md) | Private overlays and opt-in plugins |
| [overlay-wrapper-example.md](guides/overlay-wrapper-example.md) | A pinned private wrapper around an installed `kiyora` |
| [troubleshooting.md](guides/troubleshooting.md) | Symptoms, fixes and known limits |

## Reference

Facts and contracts you look things up in.

| Reference | Covers |
|---|---|
| [reference.md](reference/reference.md) | Profiles, Local vs Paid, data layout and the main routes |
| [local-engines.md](reference/local-engines.md) | ComfyUI and stable-diffusion.cpp: requirements, selection, probing, runtime and models |
| [api.md](reference/api.md) | HTTP routes by area |
| [storage-and-metrics.md](reference/storage-and-metrics.md) | Data directories, metrics and logs |
| [job-lifecycle.md](reference/job-lifecycle.md) | How a job runs, start to finish |
| [model-catalog.md](reference/model-catalog.md) | The starter model catalog contract |
| [model-downloads.md](reference/model-downloads.md) | The download, verify and repair service |
| [assistant-providers.md](reference/assistant-providers.md) | The assistant provider contract |

`assistant-map.md` stays at this level because Kira loads it as her module, API and
UI index.

## Project

Contributor and release material. Not shipped in the installed package.

| Document | Covers |
|---|---|
| `docs/project/kiyora-shared-core-plan.md` | What V1 built, what is left, and the release gate |
| `docs/project/v1-qualification.md` | The operator runbook for live V1 qualification |
| `docs/project/assistant-plan.md` | The assistant improvement plan and its phases |
| `docs/project/development.md` | Local setup and source layout |
| `docs/project/releasing.md` | Release notes, release and hotfix commands |

## Brand

`BRANDS.md` at the repository root is the single source for visual and verbal
conventions. `docs/brand/` holds the master marks,
`current-state.html` and the
design candidates in `brand/candidates/`. Product screenshots are in
`docs/screenshots/`.
