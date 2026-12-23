# Security and exposure

How Kiyora is meant to be exposed, and the content rating policy.


## Security and exposure

- Kiyora is a **single-user, localhost tool**. It has no accounts or roles.
- Guide mode is read-only by OpenCode permissions. Admin mode can edit files,
  run shell commands and control the stack; only enable it when needed, and note
  that without bubblewrap its filesystem access is not confined.
- If you bind to `0.0.0.0`, set `KIYORA_UI_TOKEN` and open the UI once with
  `http://host:7860/?token=<token>` (stored in `localStorage`). Prefer a tunnel
  with its own auth over direct exposure.
- Intake and webhooks have separate shared secrets (`KIYORA_INTAKE_TOKEN`,
  `KIYORA_WEBHOOK_SECRET`).
- `/api/intake` and `/api/uploads` validate file type and size, and uploaded
  filenames cannot escape the input directory.
- Automatic local-engine discovery only reads files. Executing a selected
  install through `POST /api/engines/probe` requires `confirmed: true`, rejects
  cross-origin requests, and is refused on non-loopback binds until
  `KIYORA_UI_TOKEN` is set; it is not exposed to Kira or MCP. Kiyora-managed
  stable-diffusion.cpp starts bind loopback and use a private API key file.
  Adopted engine trees are never modified or stopped unless Kiyora owns the
  process. See [local-engines.md](../reference/local-engines.md).

### Content rating policy

The shipped catalog is standard/SFW. Optional `rating: nsfw` entries can be
supplied only by a configured overlay. The advanced opt-in stored as
`rated_overlay_consent` (default off) is enforced server-side for every API,
saved recipe, retry, Studio action, LoRA/model selection and assistant
catalogue. The browser compatibility field remains `nsfw_enabled`, but a
pre-existing legacy value with that name does not grant consent after upgrade.
The policy cannot enable rated core or arbitrary environment-selected entries,
and setup never offers rated content.

This policy is an entry gate, not an output filter. Use only lawful content;
sexual content involving minors, non-consensual imagery and illegal content are
always disallowed.
