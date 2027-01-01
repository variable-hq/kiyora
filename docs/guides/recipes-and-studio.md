# Recipes and Studio

Saved configurations and the Studio project workflow (draft, lock, produce). The agent-facing reference is [studio.md](studio.md).


## Recipes and Studio

**Recipes** are saved configurations: optional starter prompt, profile, Style
template and style negative, preset picks, Advanced values, LoRA selection/mode
and negative prompt. Because the LoRA list is stored, a recipe carries your own adapters
into a repeatable preset. Reference inputs are saved in order with their kind,
original file name and, when available, an `upload_id` pointer to the existing
upload; the image bytes are never copied into the recipe. Applying a recipe
restores every usable pointer upload in its saved slot, reuses a matching
attached file for a name-only reference when possible, and marks unavailable or
missing-file slots as **Needs replacement** with the expected Ref name. Replace
them in place at the chosen Ref slot or remove the recipe; a stale file record
is never silently reused. A slower recipe apply finishes only while it still
owns the composer, so a later recipe, an unselect or a manual reference edit is
not overwritten. A delayed upload that resolves after a recipe change, profile
change or profile reload is likewise discarded instead of filling a newer slot
or trimming its references.

### Recipe Style

A recipe's **Style** is a reusable template plus an optional **Style negative**.
When a job is queued the server composes the Style with the user's prompt:
`{prompt}` is replaced by the user's text at every occurrence. Without
`{prompt}`, the Style is appended after the user's text, separated by a comma,
and skipped when it already appears there case-insensitively. A blank user
prompt uses the Style alone; empty `{prompt}` substitutions drop dangling
separators. `style_negative` merges into the job negative prompt with the same
case-insensitive dedupe. `style` is capped at 2000 characters, `style_negative`
at 1000 and the composed prompt at 8000. A style that composes to nothing
(`{prompt}` alone with no user text, or only separators) is rejected for
profiles that require a prompt; a meaningful Style-only input queues. The job
stores `params.style` with `text`, `negative`, `user_prompt` and `user_negative`,
so retry and stale-job recall compose the Style once from the user part.

The optional `prompt` field is a **Starter prompt**: applying the recipe fills
the prompt box with it when present, and the box edits only the user's text.

`style` and `style_negative` are the canonical recipe fields, both in storage
and on recipe responses. `prompt_suffix` remains a deprecated compatibility
alias for older API consumers: existing recipe files with `prompt_suffix` load
into `style` without rewriting the file, and `POST /api/recipes` (and recipe
import, which uses the same body) accepts `prompt_suffix` when `style` is
absent. Recipe responses from `GET /api/recipes`, `POST /api/recipes` and
`POST /api/recipes/from-job/{id}` include `prompt_suffix` with the current
`style` value for suffix-compatible recipes, while stored recipes contain only
`style` and `style_negative`. When a request provides both fields, the explicit
`style` wins; an explicitly empty `style` clears the Style even if
`prompt_suffix` is present. `prompt_suffix`-only payloads still create and
update recipes, and legacy recipes keep their original suffix value, except for
a legacy suffix containing the literal text `{prompt}` (see below).

A Style containing `{prompt}` is a template, not an appended suffix, so legacy
suffix-only consumers cannot reproduce its substitution semantics. Responses
for such recipes omit `prompt_suffix` instead of returning the template text as
an equivalent suffix; consumers should read `style` for those recipes. There is
no automatic migration or rewrite of recipe data.

A v1.1.0 recipe whose saved `prompt_suffix` contained the literal text
`{prompt}` is now interpreted as a template after loading; for example,
`literal {prompt}` with the prompt `cat` composes as `literal cat` and the
recipe response omits `prompt_suffix`. Older clients appended that text
literally. Check recipes whose saved `prompt_suffix` contains `{prompt}` before
upgrading.

Recipes live in the **Recipes** tray above Prompt in the Create panel. Save the
current configuration or apply a recipe with its check icon; the item's icon
menu holds **Update from current**, edit its name/description/Style/Starter
prompt, duplicate or delete. Recipe rows label each recipe by name, keep the
saved prompt out of the row text and show the active Style preview under the
recipe chip; their meta shows `ref: N` when references are saved and omits it
otherwise. Open **View** or **Edit** to read or change the Starter prompt, Style
and Style negative.
The actions menu floats above the pane and flips or scrolls near a viewport
edge, and the Recipes pane fits its cards up to the viewport and shrinks again
after a recipe is deleted. **Update from current** captures the composer prompt,
profile, presets, Advanced values, selected LoRAs, negative prompt and staged
reference pointers while keeping the recipe's Style and Style negative.
**Import** accepts one recipe object matching the `POST /api/recipes` body,
pasted or loaded from a `.json` file (the files in `samples/` work as-is).
Applying a recipe selects it; generating then stamps that recipe's name on the
result, and the result's action becomes **Update recipe** (replacing **Save as
recipe**) to capture that job's exact prompt, profile, seed, params, references
and LoRA weights back onto the selected recipe.

Studio's inspector also has a **Recipe** section for the selected scene. Applying
a recipe copies its saved starter prompt (when present), profile, presets,
parameters, LoRAs, negative prompt, Style and Style negative to that item, while
references stay managed by Studio's board, cast and locked direction. Generating
composes the item's Style with the item or anchor prompt and merges the Style
negative into the negative; the project-level `settings.prompt_suffix` (Look)
still applies when the item has no Style key, and legacy items with
`prompt_suffix` apply it as their Style. Re-applying another recipe replaces
that saved look; the item keeps any marked image area. Changing the item's
profile away from the recipe clears its recipe association. Generated takes
carry the recipe id and name, so the result badge can update or save the recipe.

**Studio** is a dedicated view for a workflow project, opened from the header's
**Create │ Studio** toggle. Projects and starters are grouped under **Image**
and **Video**, collapsed until they hold projects. It follows three phases:

- **Draft** — one board item gets up to eight cheap takes (SDXL Fast by
  default) with random seeds, so you can find the direction before committing.
- **Lock** — pick a finished take and lock it. Studio snapshots the prompt,
  negative, seed, params, LoRAs, presets and media kind, and registers the output
  as a reference. Choose **Edit reference** to continue through an edit profile
  with the lock as Ref 1, or **Prompt + seed** to stay on the same text-to-image
  model. Locking does not delete the other draft takes.
- **Produce** — add items (panels, frames, views, shots) and generate takes
  against the lock. Project defaults apply first, item overrides win, and the
  accepted take becomes the continuity reference for the next item. **Accept**
  marks the take you keep; **Unlock** clears the anchor without touching jobs or
  outputs.

A **Video project** drafts with Wan 2.2 T2V, locks a clip, then restyles or
extends it with the VACE edit profile, or re-rolls the same prompt and seed.
Lock a still in a video project instead and Studio animates it with Wan I2V.
Once clips are accepted, **Stitch clips** joins them in board order and the
result downloads from the board footer.

**Batch add items** turns a list of prompts, one per line, into board items, with
an option to queue a take for each. Drafting, batch and item takes all share the
normal job queue, so the GPU still runs one job at a time.

**Batch Edit** projects bring in existing images: **Add images** stages the
sources, one instruction applies to all, and each image becomes a board item.
The panel's **Edit profile** selector defaults to **SDXL (Edit)** and is stored
on each new item, so changing the selection for a later batch is not pulled back
to Flux 3 Klein (Ref) by a previous run. **Add & edit all** queues them; **Run
pending** retries anything without a take.
**Pause pending** holds every queued Batch Edit take without interrupting the
active one, and becomes **Resume pending** once the queue is held. **Assets**
moves cast, pinned references and the look between projects, or through an
exported zip bundle.

The rail groups projects under **Image** and **Video**. Both start collapsed,
open on their own when they gain a project or hold the open one, and can be
folded by hand; the choice is remembered. In the inspector, **Area** opens a
rectangle selector on the item's source image. The area is saved with the item
and shown on its preview. Generating with an image-edit profile crops the area
(plus some surrounding context), sends it with the whole image as context, then
pastes the result back, so everything outside the box stays pixel-identical.
Text-only profiles refuse an item that has an area.

The inspector leads with the item **Label**, then folds its controls into
collapsible **Draft**, **Cast**, **Parameters**, **References** and **Takes**
sections. Every finished take carries **Accept**, **To cast**, **Compare**,
**Lock this** and a **Pin** action, with **Save** and **Delete** icons on the
active take.

The board's project brief holds the **Description** and **Pinned references**:
attach files or pin a finished take and it fills a free reference slot after the
item's own continuity and cast. **Parameters** exposes the chosen profile's own
fields (frames, steps, CFG, strength) and its preset axes (quality, aspect,
creativity), with a blank value inheriting from the project. **References** lets
you pick exact takes instead of following the project order, and the selection
is capped by the profile. Both are saved with the item.

**Cast** names the reusable ingredients of a project: a character, style,
location or prop, each with an optional prompt snippet, negative and reference
media. Save one from a finished take, from the locked direction, or prompt-only;
then tick it in any item's **Cast** list. Its snippet joins that item's prompt,
and its reference fills a free slot after the item's own continuity.
**Compare** on two takes opens the A/B modal, and **Accept A** / **Accept B**
branch the item to the winner without leaving the comparison.

The board footer exports the accepted takes: a **sprite sheet** of every still,
a **ZIP** of the outputs (plus the last stitch), or a **slideshow MP4** of two or
more stills. One export per format is kept, so exporting again replaces it, and
deleting the project deletes its exports.

**New Project** asks for **Image** or **Video** first, then offers a flat
Template list. The starters are generic workflows, not subject-specific
examples: **Canvas**, **Image Series** and **Batch Edit** for stills, and
**Motion** and **Clip Series** for clips. **Canvas** and **Motion** start with
an empty board; the two series starters open with a filled
draft prompt and a board of four generic shots to rename or replace. Projects
made from the earlier starters (`free`, `hero`, `character`, `comic`,
`character_sheet`, `environment`, `storyboard`, `video`, `video_free`,
`animation`, `shot_sequence`, `motion_cycle`) keep working through an alias
table. The clean
source and package ship no starter preview takes. An operator-configured assets
root may supply core starter samples, and missing or outside-root files are
omitted; overlay-origin templates intentionally do not publish preview samples.
The Studio rail no longer offers legacy session tags;
`POST /api/studio/import-sessions` still imports them for older data. Studio
jobs write to `data/outputs/<project-slug>-<job-id>/`, so a project's outputs
stay together.

### Sample: minimal logo recipe

`samples/logo-recipe.json` is loaded as **Sample · Minimal Logo**. Apply it, then
start the prompt with the brand and motif:

```text
vector logo for "NORTHWIND", a geometric pine tree inside a circle
```

The recipe supplies `sdxl_photo`, the **LogoRedmond** LoRA, 1024² square,
30 steps, CFG 5, a fixed seed, the negative prompt, and this Style:

```text
minimal flat vector logo, two-color ink, centered, generous negative space,
crisp edges, white background, no gradients, no photorealism, no mockup
```

It is a reference, not a locked template: change the brand and motif, then
generate. This sample leaves `prompt` empty so applying it only sets the Style
and leaves the prompt box for your own text; recipes saved from the composer or
a result capture their Starter prompt too, and **Update recipe** replaces it
with that job's user prompt.

### Sample: fashion portrait

`samples/anatomy-recipe.json` is **Sample · Fashion Portrait**. It uses
`sdxl_photo`, **CFG 5** so the negative prompt is real, a fixed seed, and two
adapters: `anatomy-slider` at 1.5 and `detail-slider` at 0.8. Start the prompt
with a clothed subject and setting; the sliders supply anatomy and surface
detail.

Save the last job as a recipe from the API:

```bash
curl -X POST http://127.0.0.1:7860/api/recipes/from-job/<job_id> \
  -H 'Content-Type: application/json' -d '{"name":"Moody portrait"}'
```

Add `"id":"<recipe_id>"` to update an existing recipe from that job instead of
creating a new one; its name, description, Style and Style negative are kept,
while the saved user prompt, profile, params, references and LoRAs refresh from
the job. Pass `"prompt"` to override the captured user prompt.
