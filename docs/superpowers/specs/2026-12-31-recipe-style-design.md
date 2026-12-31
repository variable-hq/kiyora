# Recipe Style — design

> Planning asset for PR `feat/recipe-style`. Remove before merge (see the plan's final task).

## Intent

A recipe should carry a reusable **Style**: the base instructions that define the look
(for example "Anime-mize"), while the user still types their own prompt on top
("make the lights look more neon"). Today the closest thing, `prompt_suffix`, is pasted
into the Create prompt box as text (`static/app.js` `applyRecipe` ~8199). The user's words and the
recipe's text blend together, deselect has to string-match it back out
(`deselectRecipe` ~8038), and **Update recipe** saves the blended text. Studio already
composes the suffix server-side (`app/studio.py` `resolve_generation` ~569).

## Goals

- Recipes gain `style` (template) and `style_negative`.
- One server-side composer builds the final prompt and negative for every job (Create,
  Studio, API, Kira/MCP callers).
- Jobs keep the user's prompt and the style separately, so Retry, recall to composer,
  **Save as recipe** / **Update recipe** and Enhance act on the user part only.
- The Create prompt box holds only the user's text; the active recipe shows as a chip
  with a one-line Style preview.
- Existing recipes keep working: `prompt_suffix` becomes `style` on read, and
  `prompt_suffix` is still accepted on `POST /api/recipes`, import and
  `from-job`.

## Non-goals

- Studio's project-level `settings.prompt_suffix` (project Look, bundles via
  `app/studio_transfer.py` `LOOK_KEYS`) is unchanged. Bundles need no change because
  `LOOK_KEYS` covers project settings, not recipes.
- No style library or preset gallery. Recipes are the only container.
- No change to `/api/prompt/enhance`. It already receives only the prompt box text.
- No weighting syntax, multiple styles, or style stacking.

## Approaches considered

1. **Keep client-side text merging and only tidy the UI.** Cheapest, but the blended text
   problem stays and API/Kira callers still have to merge by hand. Rejected.
2. **Server looks up the recipe by `recipe_id` at job time.** No new job fields, but a
   job's result depends on the recipe's state when the job is queued, which breaks retry
   and reproducibility after the recipe is edited. API callers can't send a one-off style
   either. Rejected.
3. **Explicit `style` / `style_negative` on the job request, composed server-side, stored
   on the job (chosen).** Transparent for every caller, reproducible on retry, and Studio and
   Create share one composer.

## Template rule

Adopted from the Fooocus / SDXL Prompt Styler `{prompt}` convention.

- If `style` contains `{prompt}`, every occurrence is replaced with the user prompt.
- Otherwise the result is `user prompt + ", " + style`, as the suffix works today.
- Blank user prompt: the style alone, with separators left dangling by an empty
  `{prompt}` cleaned up.
- If the no-placeholder style text already appears in the user prompt
  (case-insensitive), it isn't appended again. This keeps today's dedupe and protects
  recalled old jobs whose prompt already contains the suffix.
- `style_negative` merges into the negative with the same dedupe, joined by `", "`.

> ⚠️ RECHECK: The `{prompt}` template convention is cited from memory (Fooocus `sdxl_styles`
> JSON / twri `sdxl_prompt_styler`, with `prompt` and `negative_prompt` keys). Web search
> was blocked by corporate restrictions. Verify against those repos' style JSON before
> finalising the placeholder token and copy.

> ⚠️ RECHECK: For SDXL, CLIP truncates at 77 tokens per chunk (ComfyUI chunks longer
> prompts), so a long style placed first can crowd out the user's subject. Default
> append order puts the user prompt first, and placement is otherwise the author's choice via
> `{prompt}`. Verify ComfyUI's chunking behaviour for `CLIPTextEncode` on SDXL before adding
> any guidance copy about length.

## Edit profiles

For image-edit profiles (`input_kind == "image"`, e.g. `flux3_edit`), the Style is an
instruction, e.g. `Restyle this image as a cel-shaded anime frame. {prompt}`. Nothing
in the composer is profile-specific. The form placeholder switches to the instruction
example when the current profile takes an image input, and one SFW sample recipe ships
(`samples/anime-restyle-recipe.json`).

> ⚠️ RECHECK: The flux3_edit instruction phrasing is not validated. Run the sample on a
> real flux3_edit install and adjust the copy.

## Recipe fields

| Field | Meaning | Limit |
|---|---|---|
| `style` | template, `{prompt}` optional | 2000 chars |
| `style_negative` | always merged into the job negative | 1000 chars |
| `prompt` | **Starter prompt**: optional, pre-fills the box on apply, editable | 8000 (unchanged) |
| `negative` | default negative: fills the Negative box on apply (unchanged) | 2000 (unchanged) |
| `prompt_suffix` | input alias only: mapped to `style` when `style` is absent; no longer written | — |

> Decided: the saved full `prompt` stays as an optional, editable **Starter prompt**.

> Decided: keep both. `negative` is the editable default that fills the Negative box; `style_negative` is always applied with the style.

## Job storage

- `job.prompt` / `job.negative` stay what actually ran (composed and merged), so history,
  titles, provenance and workflow building are unchanged.
- When a style was used, `job.params.style = {"text", "negative", "user_prompt",
  "user_negative"}` records the parts.

> ⚠️ RECHECK: Confirm an extra dict key in `params` is ignored by workflow building
> (`app/workflows.py` `build_workflow` merges `params` into `values` ~754), by the
> stable-diffusion.cpp engine and by paid backends' payload serialization. The fallback is
> new `jobs` columns.

## Kira

- Typed tools, shared with `kiyora mcp`: `kiyora_list_recipes` (read), `kiyora_save_recipe` (write a Style recipe; an update keeps fields not passed), `kiyora_studio_apply_recipe` (write; never queues a job).
- Kira's snapshot shows the active Create recipe (`browser.recipe = {id, name, style}`) and the selected Studio scene's style.
- A `style-and-palette` skill tells Kira to turn an image into a `{prompt}` template, then offer to save or apply it. If the user declines, Kira gives the template in a copyable block with short steps.

## Constraints

- No new dependencies. Vanilla JS. `from __future__ import annotations`.
- Studio takes still go through `_make_job()`, so composing happens there once.
- Shipped samples stay SFW.

## Left to the builder

- Exact CSS for the Style preview line (reuse `.tiny.muted` and the existing chip).
- Truncation length of the preview (about 80 chars, full text in `title`).
