# Studio colour palette — design

> Planning asset. Remove with the plan and mock right before the PR merges.

## Intent

A Studio project (or a single scene) can set a **colour direction**: up to 5
colours the output should follow and up to 3 it should avoid. Prompt wording
alone steers colour weakly and cannot enforce "avoid" on profiles that ignore
the negative prompt (FLUX 3 at CFG 1), so a deterministic colour grade backs
the prompt up. It applies to Studio image and video takes, on Local and Paid
backends.

## Goals

- Project-level palette in the Project brief, per-scene override in the
  inspector (Project / None / Custom), same precedence as `prompt_suffix`:
  item params win over project settings.
- Four starter presets plus Custom; swatch order is dominance (first = main).
- Prompt layer: colour names into the positive prompt (with hex codes for
  profiles whose manifest declares `prompt_hex_colors`); avoid colours into the
  negative prompt only for profiles that actually use one.
- Grade layer: palette → 3D LUT; images via Pillow `ImageFilter.Color3DLUT`,
  videos via the same LUT written as `.cube` and ffmpeg `lut3d`. Strength
  0–100, default 35. The ungraded original is kept and viewable.
- Palette travels with the project look (copy/import and bundles).
- Colours can be typed or pasted, not only picked.
- Kira can measure an image's colours and set a palette.

## Non-goals

- Create panel palette (later PR).
- Colour-initialised latents, swatch images as references, ControlNet-style
  colour conditioning.
- A general "Tools" framework. The palette lives in its own module so a later
  framework can wrap it; nothing generic is built now.
- Re-grading an existing take at a new strength (retake instead).
- Accepting the ungraded original as the take (view-only toggle).

## Anti-goals

- A grade that changes pixels outside a Studio **Area** edit. Area edits keep
  the prompt layer and skip the grade.
- A grade failure that fails a finished (possibly paid) job. Grade errors keep
  the ungraded output and record why.
- New runtime dependencies (numpy is not a core dependency).

## Approaches considered

| Approach | Trade-off | Verdict |
|---|---|---|
| Prompt only | Cheapest; weak adherence; "avoid" is a no-op on CFG-1 profiles | Rejected alone |
| Grade only | Deterministic; can't introduce colours the model never drew (e.g. neon accents in a beige scene) | Rejected alone |
| **Prompt + grade (layered)** | Prompt gets the model close, grade enforces; costs a CPU pass per output | **Chosen** |
| Colour-init latent / swatch reference | Strongest steering; needs per-workflow graph changes and img2img or reference slots | Deferred |

## Data shape

```json
"palette": {
  "preset": "nordic",            // nordic | rustic | neon | pastel | custom
  "include": ["#F4F6F8", "..."], // 1–5 "#RRGGBB", order = dominance
  "avoid": ["#E8772E"],          // 0–3 "#RRGGBB"
  "strength": 35,                // 0–100 grade strength
  "apply": "both"                // prompt | grade | both
}
```

Project: `settings.palette` (object or absent). Item: `params.palette` absent =
inherit, `false` = off for this scene, object = custom for this scene.

## Presets

| Preset | Include (dominance order) | Avoid |
|---|---|---|
| Nordic | `#F4F6F8` `#C9D1D9` `#A7C4D9` `#5B7083` `#2E3440` | `#E8772E` orange, `#D7263D` saturated red |
| Rustic | `#F2E6D0` `#C66B3D` `#D98E32` `#6B4226` `#7A7A3A` | `#00C2D1` cyan, `#39FF14` neon green |
| Neon | `#FF2E88` `#00E5FF` `#7B2FF7` `#2F6BFF` `#0B0B1A` | `#8B5A2B` brown, `#D8C3A5` beige |
| Pastel | `#F7C6D0` `#BDE7D2` `#D6C8F0` `#F8E7A1` `#BFDDF5` | `#000000` black, `#5A0F2E` deep wine |

5 include / 3 avoid and the preset sets are Kiyora's own choices, not an
external standard. For comparison, Ideogram allows up to eight custom hex
codes (docs.ideogram.ai, image settings).

## Colour input

- Each swatch: colour tile (native picker) plus a text field.
- Accepted forms: `#A7C4D9`, `A7C4D9`, `#abc`, `rgb(167,196,217)`. Stored as `#RRGGBB`.
- Invalid input shows "Not a color" and keeps the old value.
- **Paste** field per list (Use / Avoid): a comma, space or newline separated list fills swatches in order up to 5 / 3. Skipped entries are listed.
- One parser on the server (`parse_color`, `parse_color_list`), mirrored in the frontend.
- Why: native colour-picker UI varies by browser (MDN, `<input type="color">`), so input never depends on the picker. Check Chrome, Safari and Firefox once in the manual run.

## Kira

- `kiyora_image_palette(source, count=5)`, read. Pillow median-cut on a downscaled copy; returns `[{hex, share, name}]` and `suggested_preset`. Exact values rather than visual guesses.
  - `source`: `job:<id>`, `upload:<id>`, or `chat:latest` (the image in the current Kira message).
  - Chat images are saved as plain files, not uploads (`_decode_image`, `app/chat.py:443`). The server resolves `chat:latest` from the action token's turn; no path travels in the request. MCP has no chat, so it gets a clear error.
  - `chat:latest` is bound server-side to the current turn's attachment only. A pruned file (the newest 20 are kept) returns a clear error; another turn's image is never substituted.
- `kiyora_studio_set_palette(project_id, palette, item_id=None)`, write. Project, or one scene (`null` = follow project, `false` = None).
- Kira's Studio snapshot gains the project palette and the selected scene's palette setting.
- Guidance (`.opencode/skills/style-and-palette/SKILL.md`): measure, name the closest preset, give hexes as one line in a code block ready for Paste, offer to apply, else give the Paste steps.

## Constraints

- Python 3.12, FastAPI, vanilla JS, no build step, no new dependencies.
- One GPU job at a time; the grade is CPU work inside the job's save phase.
- On a Paid backend the grade runs locally after download. The billed interval is the existing one (job start to completion) minus the local grade time, which is recorded in `metrics.palette_grade.ms` and never billed (user decision). With no grade, settlement is unchanged.
- Hex codes are off for every profile by default. A profile enables `prompt_hex_colors` only with its own matched-seed results: 4 presets × 3 seeds, names vs names-plus-hex, scoring the mean OKLab distance from each palette colour to the nearest of the output's 5 dominant colours. Hex is enabled when it scores lower in at least 10 of 12 pairs and lower on average by at least 0.02. Untested or inconclusive profiles stay on names.
- A grade failure on any output keeps every original and removes partial grades. Trash, restore and delete treat the graded file and the original together.
- `static/palette.js` already exists (command palette), so the new frontend
  file is `static/studio-color-palette.js` and the module `app/color_palette.py`.
- Update `docs/guides/studio.md`, `docs/assistant-map.md`, `docs/guides/kira.md`, `docs/guides/mcp.md`.
- New tool names must be listed in `.opencode/agents/kira-guide.md` permissions (enforced by a test).

## Left to the builder

- Exact OKLab maths constants and neutral protection (tune in a spike).
- Colour-name table contents beyond the preset colours.
- Styling details within the existing Studio tokens.
