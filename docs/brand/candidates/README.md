# Kiyora design candidates

Six proposals in three sets, each with a dark and a light variant. They are
**proposals**: nothing in the app has been changed to match them. They are static
HTML pages that open directly in a browser (no server, no build, no network). Media
areas are drawn as placeholders because no sample images are committed.

Start with the [current-state baseline](../current-state.html) and the
[baseline section of `BRANDS.md`](../../../BRANDS.md#pre-tide-baseline-historical).
Every candidate uses the names **Kiyora** and **Kira**.

> **Decision (2026-12-16):** the project adopted **Set 2B: Obsidian Tide (dark) and
> Obsidian Mist (light)** as the formal brand direction. It is recorded in
> [`BRANDS.md`](../../../BRANDS.md#direction). The recommendation further down was
> written before this decision and is kept as the review record; it no longer
> reflects the chosen direction.

| Set | Brief | Dark | Light | Definition |
|---|---|---|---|---|
| 1 · Current palette, new expression | Keep mint / cyan / violet, gold = Paid, status colours | [Afterglow](set-1-current-palette/dark.html) | [Daybreak](set-1-current-palette/light.html) | [BRANDS.md](set-1-current-palette/BRANDS.md) |
| 2 · Sleek professional | Everything may change; focused, polished, not enterprise | [Obsidian](set-2-professional/dark.html) | [Porcelain](set-2-professional/light.html) | [BRANDS.md](set-2-professional/BRANDS.md) |
| 3 · Free exploration | "Print Room": the studio as a darkroom and proof desk | [Safelight](set-3-exploration/dark.html) | [Contact Sheet](set-3-exploration/light.html) | [BRANDS.md](set-3-exploration/BRANDS.md) |
| 2B · Obsidian, current palette (follow-up) | Set 2's Obsidian layout in Kiyora's own colours; light theme is tinted, not white | [Obsidian Tide](set-2b-obsidian-current-palette/dark.html) | [Obsidian Mist](set-2b-obsidian-current-palette/light.html) | [BRANDS.md](set-2b-obsidian-current-palette/BRANDS.md) |

Each page contains: a brand sheet (concept, wordmark, app icon, Kira mark,
tokens, type, voice), a **Create** mock, a **Studio** mock (rail, board,
inspector), the **Kira** panel, a states-and-components sheet (empty, active,
queued, completed, warning, destructive, Paid), a phone-width composition, and an
implementation-cost note.

## The six at a glance

| Candidate | Idea | Composition | Shape and density | Type | Accent |
|---|---|---|---|---|---|
| **Afterglow** (1 dark) | Cinematic screening room | Icon rail; media stage ≈65 % of width; floating prompt dock; history filmstrip; metrics ribbon | 18–24 px radii, glass and glow, medium-low density | Manrope-style rounded sans | mint / cyan / violet, gold for Paid |
| **Daybreak** (1 light) | Editorial contact-sheet desk | Underline tabs; list + mounted print + composer sheet; masonry Studio board with captions | 6–10 px radii, hairlines, flat tints, medium-high density | Fraunces-style serif + Inter-style UI | same hues in AA "ink" tones |
| **Obsidian** (2 dark) | Instrument panel | ⌘K command header; dense 3-pane workspace with transport bar and tabbed right panel | 4–6 px radii, hairlines, mono tabular data, high density | Geist / Inter Tight + mono | chartreuse signal on ink; brass = Paid |
| **Porcelain** (2 light) | Quiet gallery | Two-row header; large lightbox; filmstrip; conversational prompt bar with Kira woven in; project tabs and slide-over inspector | 12–14 px radii, soft low shadows, airy, medium density | Instrument Sans + serif accents | lime fill with ink text; brass = Paid |
| **Safelight** (3 dark) | Darkroom | Easel print over 35 mm film strip; clapperboard composer slate; meter column; Studio as film rolls with stamps | 2–4 px corners, double rules, grain, mono captions, medium-high density | Condensed grotesk + Plex-style mono | safelight orange-red; cyanotype blue = Paid |
| **Contact Sheet** (3 light) | Paper proof desk | Index-card tabs; job ticket + taped print; numbered frame grid; margin-notes inspector with grease-pencil marks | 0–3 px corners, hairline rules, paper tones, medium density | Text serif + grotesk + typewriter mono | grease-pencil red; cyanotype blue = Paid |

## Comparison

Ratings are my judgement from building and reviewing the pages (●●● strong,
●●○ solid, ●○○ weak). They are not user-tested.

| Criterion | Afterglow | Daybreak | Obsidian | Porcelain | Safelight | Contact Sheet |
|---|---|---|---|---|---|---|
| Brand distinctiveness | ●●○ | ●●○ | ●●○ | ●●○ | ●●● | ●●● |
| Workflow fit (Create + Studio + Kira) | ●●● | ●●○ | ●●● | ●●○ | ●●○ | ●●○ |
| Media prominence | ●●● | ●●● | ●●○ | ●●● | ●●○ | ●●○ |
| Visual clarity | ●●● | ●●● | ●●● | ●●● | ●●○ | ●●○ |
| Information density | medium | medium-high | high | medium | medium-high | medium |
| Accessibility / contrast | ●●○ | ●●● | ●●● | ●●● | ●●○ | ●●○ |
| Mobile adaptability | ●●● | ●●○ | ●●○ | ●●● | ●●○ | ●●○ |
| Cost vs the current app | M (rail + dock restructure) | M–L (new theme + serif + layout) | L (density, ⌘K, new palette) | L (new layout, slide-overs) | L (ornament, film strips, stamps) | L (paper system, new Studio board) |

Notes behind the ratings:

- **Distinctiveness.** Set 3 is the only set that can be recognised without the
  logo; Set 1 is the most familiar to existing users; Set 2 is polished but
  closest to category conventions, and its chartreuse accent is what carries it.
- **Workflow fit.** Dark Set 1 and Obsidian keep composer, result, metrics and
  Studio's three-panel structure closest to what the app already does. Porcelain
  and Daybreak move the composer or inspector, and Set 3 adds a metaphor layer
  that must stay literal to avoid slowing repeat use.
- **Media prominence.** Afterglow, Daybreak and Porcelain give the result the
  most area; Obsidian trades some for density; Set 3 frames media inside
  ornament.
- **Accessibility.** Each builder computed text and border contrast with a
  script (tables in each set's `BRANDS.md`). Set 1's `--faint` `#5F7188`
  is only 3.57:1 on the panel, so those candidates add a derived faint-text
  tone. Set 3 uses grain, stamps and rotated type that need contrast-mode and
  reduced-motion handling in production. Set 2 uses lime only as a fill (lime
  text on white is 1.3:1) and Obsidian's 28 px controls are below touch-size
  guidance. None of this was audited with assistive technology.
- **Mobile.** Afterglow's dock and Porcelain's single prompt bar collapse most
  naturally. Dense three-pane layouts (Obsidian, Safelight) depend on the
  Studio inspector becoming a sheet, which the current app does not yet do well.
- **Cost.** All six are CSS-and-markup work in `static/app.css`,
  `templates/index.html` and `static/studio.js` with no backend change; the
  difference is how much structure moves. Set 1 can be done incrementally by
  swapping tokens first; the others are closer to a re-skin plus re-layout.
  The current app has **no light theme**, so every light variant also implies
  introducing theming.

## Recommendation

**Primary: Set 1 dark, "Afterglow", with Daybreak's light tokens as the light
theme.** It keeps the palette and semantic roles that already work (gold = Paid,
violet = Studio), puts the media first, and its changes are mostly layout and
treatment, so it can be adopted in steps (tokens, then header/rail, then the
prompt dock). It leaves the brand mark, the Kira mark and the type decision as
real design work rather than inherited defaults.

**Strongest brand upside: Set 3, "Safelight" / "Contact Sheet".** If the goal for
public release is to be recognisable at a glance, the Print Room vocabulary
already matches Kiyora's own words (take, lock, accept, contact sheet). It costs
more and must keep controls literal. A middle path is to adopt Afterglow's
structure and borrow Print Room details selectively: frame numbers and edge-code
captions in metadata, and the safelight-lamp idea for Kira.

**Not recommended as the main direction: Set 2.** Obsidian and Porcelain are the
most polished and the most conventional; they answer "sleek and professional"
well but make Kiyora look like other tools, and the lime accent replaces the
colour semantics users already know.

## Follow-up: Obsidian in the current palette (Set 2B)

Requested after the first review: what Obsidian looks like if it keeps the original Kiyora colour roles,
and a light equivalent that does not use white as the ground. It is a variation, not a seventh
independent concept, so it is not scored in the table above.

- **Obsidian Tide (dark)** keeps Obsidian's layout, type and density and swaps chartreuse for the app's
  own roles: mint→cyan primary, violet Studio, gold Paid, original status hues, navy neutrals.
- **Obsidian Mist (light)** uses a sea-glass tinted ground (`#C9D8DE` page, `#D7E4E8` panes). Near-white
  appears only on input fields and lockup tiles; the media monitor stays deep navy in both themes.
- Against Set 1's Afterglow it is denser and more instrument-like; against Set 2's Obsidian it is less
  distinctive but recognisably the same product as today.
- Costs: colour work is small (the dark palette already exists); the layout cost equals Obsidian's (L);
  the light theme adds M because the app has no theming. Known inherited weakness: gold and warning amber
  are close in hue, so the pages always pair them with a coin icon or a triangle and a word.

Details, tokens and a contrast table: [set-2b-obsidian-current-palette/BRANDS.md](set-2b-obsidian-current-palette/BRANDS.md).

## Known limitations of the pages

- Named fonts are not embedded; renders use system fallbacks (for example Barlow
  Condensed falls back to a wider face in Safelight).
- Full-page captures cap at 16,000 px, so the bottom of the 390 px renders was
  reviewed through each page's phone mock-up rather than the page itself.
- Daybreak's "Library" tab is a placeholder label for the History / See-all page.
- Afterglow/Daybreak show three takes on the selected item (one each: running,
  failed, succeeded) so every take action can be displayed.
- The slide-over inspector and metrics popover in Porcelain are static mocks
  without focus handling.
- A few "avoid" voice samples quote a ✨ emoji as the bad example.

## Open decisions these proposals do not settle

- Final Kiyora mark and wordmark (settled 2026-12-24; see [docs/brand/README.md](../README.md)).
- Kira's symbol and expression states (each set offers one).
- Whether to ship a light theme at all, and whether it follows the system setting.
- Webfonts: pages use system-font fallbacks so they work offline. Named typefaces
  (all open-licence) would need self-hosting to look like the mocks.
- Product tagline and descriptor.

## Verification summary

Pages were rendered in headless Chrome at 1440, 768 and 390 px and checked for
horizontal overflow, missing or broken local assets, missing `alt`, text below
11 px, duplicate ids and console errors, then reviewed visually. Not done:
screen-reader testing, non-Chromium browsers, real-device checks, and user
testing.
