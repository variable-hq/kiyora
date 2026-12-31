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
  inspector (inherit / off / custom), same precedence as `prompt_suffix`:
  item params win over project settings.
- Four starter presets plus Custom; swatch order is dominance (first = main).
- Prompt layer: colour names into the positive prompt (with hex codes for
  profiles whose manifest declares `prompt_hex_colors`); avoid colours into the
  negative prompt only for profiles that actually use one.
- Grade layer: palette → 3D LUT; images via Pillow `ImageFilter.Color3DLUT`,
  videos via the same LUT written as `.cube` and ffmpeg `lut3d`. Strength
  0–100, default 35. The ungraded original is kept and viewable.
- Palette travels with the project look (copy/import and bundles).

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

> ⚠️ RECHECK: 5 include / 3 avoid and the preset sets come from memory of
> Adobe Color / Coolors (5-swatch themes) and Ideogram / Recraft palette
> controls; web search was blocked during planning. Verify against those
> products' current docs before finalising copy.

## Constraints

- Python 3.12, FastAPI, vanilla JS, no build step, no new dependencies.
- One GPU job at a time; the grade is CPU work inside the job's save phase.
- `static/palette.js` already exists (command palette), so the new frontend
  file is `static/studio-color-palette.js` and the module `app/color_palette.py`.
- Update `docs/guides/studio.md` and `docs/assistant-map.md`.

## Left to the builder

- Exact OKLab maths constants and neutral protection (tune in a spike).
- Colour-name table contents beyond the preset colours.
- Styling details within the existing Studio tokens.
