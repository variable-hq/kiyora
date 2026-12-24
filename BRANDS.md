# Kiyora Brands

This document is the home for Kiyora's visual and verbal identity. It is
intentionally a starting direction while the public-share work is in progress.

## Product naming

- Product: **Kiyora**
- Assistant: **Kira**
- Use these names everywhere: UI, docs, CLI, assistant tools (`kiyora_*`), headers
  (`X-Kiyora-*`), `KIYORA_*` variables, CSS and DOM ids, and the plugin folder.

## Direction

**Adopted direction: Obsidian Tide (dark) and Obsidian Mist (light).** Chosen from
the design candidates on 2026-12-16. It keeps Kiyora's existing colour roles and
applies them to a denser, calmer "instrument panel" layout. Live specimens:
[dark](docs/brand/candidates/set-2b-obsidian-current-palette/dark.html) ·
[light](docs/brand/candidates/set-2b-obsidian-current-palette/light.html). Full
definition, token and contrast tables:
[set-2b-obsidian-current-palette/BRANDS.md](docs/brand/candidates/set-2b-obsidian-current-palette/BRANDS.md).
The V1.0 browser uses this direction in Tide and Mist.

**Character.** Precise, focused, calm, instrumented, familiar. Media is the
loudest thing on screen; the machine state stays visible and quiet.

**Colour roles (fixed).** Mint→cyan = primary action, focus, live state. Violet
(→ mint) = Studio and organisation. Gold = Paid scope only. Plus ok, warn, danger
and running status hues. Never convey state by colour alone: every status has an
icon and a word.

| Token | Role | Dark (Tide) | Light (Mist) |
|---|---|---|---|
| `--bg` | Page, stage well | `#0A0E14` | `#C9D8DE` |
| `--panel` | Panes | `#0D131C` | `#D7E4E8` |
| `--raised` | Cards, buttons | `#111823` | `#E4EEF1` |
| `--inset` | Fields | `#080C12` | `#F5FAFB` |
| `--line` / `--ctl` | Hairlines / control edges | `#1A2534` / `#5C7088` | `#B3C5CC` / `#5E7587` |
| `--text` / `--muted` / `--faint` | Text | `#E7EEF7` / `#8A9BB0` / `#7B8EA6` | `#0C1622` / `#34495D` / `#47596C` |
| Primary | Mint text · fill | `#6EE7B7` · `#6EE7B7→#67E8F9` | `#096048` text · purple fill `#6558DC→#4F63D8` (135°) with white label (`--grad-primary`, `--cta-ink`) |
| Studio | Violet text · fill | `#8B8CF8` · `#8B8CF8→#6EE7B7` | `#4343BA` · same fill (violet → mint, dark label) |
| Paid | Gold text · fill | `#FDE047` · `#FDE047→#EAB308` | `#6E5000` · same fill |
| ok / warn / danger / running | Status text | `#34D399` `#FBBF24` `#FB7185` `#67E8F9` | `#086741` `#7F4B00` `#A81D38` `#085E73` |

Rules: bright colours are for **fills**; the light theme only darkens colours used
as **text or lines**. Gradients exist only for primary, Studio and Paid fills.
The light theme's ground is a tinted sea-glass, **never white**; near-white is an
accent (fields, lockup tiles) only. The media monitor, media overlays and
status fills stay on dark navy tokens in both themes. Contrast was computed for
every pair (text ≥ 4.5:1, control edges ≥ 3:1); the lowest text pair is 4.51:1.
Gold and warning amber are close in hue, so Paid always carries a coin icon and
warnings a triangle and a word.

**Type.** Geist (UI) with Inter Tight / Inter / system fallbacks, and Geist Mono
(JetBrains Mono / system mono) for data, with tabular numerals. Scale: 11 mono
labels · 12 secondary · **13 base** · 15 dialog title · 20 section. Weights 400 /
500 / 600. Both families are self-hosted under `static/fonts/`.

**Shape and density.** 4 px control and 6 px pane radii, 1 px hairlines, no panel
shadows (a 1 px inner highlight on raised surfaces), 4 px spacing grid, 28 px
controls, 44 px header. Motion only while work is happening, and none under
`prefers-reduced-motion`.

**Layout.** Create is a three-pane workspace (composer │ monitor stage with
transport bar │ tabbed History / Metrics / Recipes) with a status bar and a ⌘K
command header. Studio keeps rail │ board │ inspector, with a tree rail, scene-
numbered items with state flags, and a property-list inspector with a sticky
"Generate next take". Kira opens as a header-toggled overlay. Below ~700 px the
panes collapse to one column; Studio's inspector becomes a bottom sheet.
Above 1060 px the outer panes are draggable (Create 240–520 / 260–560 px, Studio
200–420 / 280–560 px, never leaving 360 px for the centre), also by arrow keys,
reset by double-click, and remembered per view. The theme control is a single
Tide ↔ Mist toggle (sun/moon swap, no system option or menu).

**Mark and wordmark.** A monolithic K (vertical stem plus one diagonal aperture)
on a navy tile, K in `#E7EEF7`; the aperture dot is the mint→cyan gradient. The
tile is navy in both themes. Wordmark: uppercase **KIYORA**, 600, +0.22 em
tracking. Minimum sizes: 16 px mark, 12 px wordmark text. **The mark is accepted
as the Kiyora logo** (2026-12-16); this is a non-commercial project, so no further
logo design or trademark work is planned. SVG sources are in `static/brand/`.

**Kira.** A ring with a mint→cyan dot, a standby light rather than a face: still =
idle, pulsing dot = thinking, ticking ring = speaking. It never reuses the K.

**Voice.** Name the action and its consequence; answer first. UI copy is literal
and verb-first ("Generate", "Free memory"). Kira is warm and idea-forward about
prompts and precise about operations: one recommendation, the exact next step, no
filler. Errors are terse ("Out of VRAM during decode. Free memory, then retry at
480p."); Paid and destructive actions state the cost or what is lost.

**Reference only, not adopted:** the other five candidates (Afterglow, Daybreak,
Obsidian/Porcelain, Safelight, Contact Sheet) remain in the candidates folder as
explored alternatives.

## Brand system rules

These complete the direction above. Where a value is a judgement rather than
something verified in the specimens, it says so.

### Logo and wordmark usage

- **Lockup.** Mark + uppercase **KIYORA** set as live text in a condensed grotesk
  (`"Avenir Next Condensed", "DIN Condensed", "Arial Narrow", sans-serif`, 700,
  +0.32 em tracking, 16 px in the 44 px header). The full specification (geometry,
  colour mapping, motion, don'ts) is in [docs/brand/README.md](docs/brand/README.md).
  The mark is **Viewfinder Spark**: crop-corner brackets framing a four-point
  spark. Use the mark alone below ~96 px wide (favicon, app icon, tab, phone
  header).
- **Clear space:** at least one bracket arm (14 of 64 units) on all sides.
  **Minimum size:** mark 16 px.
- **Colour:** the frame takes the text colour (`currentColor`). On Tide (dark)
  the spark is the mint → cyan gradient (`#6ee7b7` → `#67e8f9`, 135°); on Mist
  (light) it is solid Kira purple `#5b5bd6` (`--star-a`/`--star-b`). In the app the mark does
  **not** change with a paid profile: gold is a chip on the profile and on
  Generate only (the gold-spark file is for exports). The favicon and app icons
  set the mark on `#0a0e14`.
- **Don't:** recolour the frame, box the spark, rotate it, add points or
  sparkles, use the retired K marks, or write the name in all caps in running
  text.
- **Prose:** always **Kiyora** and **Kira**, title case. Uppercase KIYORA appears
  only in the lockup.

### Kira

- Mark: the **spark on its own**, in the Kiyora star's colour: cyan `#67e8f9` on
  Tide and purple `#5b5bd6` on Mist (`--star-kira`; `--kira` stays violet for
  text and edges). Never gold, never inside the brackets, never a face or mascot.
  12 px minimum; 16–20 px in the UI.
- States: idle is static; thinking and streaming pulse the opacity (2.4 s); the
  button shows a dashed outline and a muted spark when the assistant is
  unavailable (never amber, which would read as Paid); error is danger-tinted.
  Reduced motion stops the pulse and the state is carried by the text label.
- Name in copy: "Kira" with no honorific or role suffix; the mode badge
  (guide / admin / workspace) carries capability.

### Iconography and actions

- **Icons:** inline SVG on a 24 px grid, 1.6 px stroke, round caps and joins,
  `currentColor`, rendered at 16 px by default (13 px inside chips). One shared
  symbol sprite, no icon font and no emoji in the UI.
- **Icon-only buttons** need an `aria-label` and a `title`. Anything repeated per
  item (rename, refresh, delete, pin, download) is icon-first; anything that
  commits work or money is a labelled button.
- **Hierarchy per region:** one gradient primary (Generate, or Generate next take
  inside Studio), outlined secondaries, ghost tertiaries, red-outlined
  destructive. Destructive confirmations name what is lost and use a solid danger
  button only inside the confirmation.
- **Spend:** a Paid primary always shows the estimate (`Generate · ≈$0.05`) and
  the coin icon.

### Components

| Component | Rule |
|---|---|
| Button | 28 px (24 small, 36 large), 4 px radius, 1 px `--ctl` edge, 13 px / 500; primary 600 |
| Input / select / textarea | `--inset` fill, 1 px `--ctl` edge, 4 px radius, mono label above (11 px caps) |
| Segmented control | 2 px inset rail; Create active = mint→cyan, Studio active = violet→mint, Paid active = gold |
| Status chip | Icon + word on a 12 % tint, 22 px high; queued is dashed; never colour only |
| Header pill | Ready · Starting · Partial · Offline · Error; "Generating" replaces Ready while busy |
| Card / pane | `--panel` with 1 px `--line`, 6 px radius, inner highlight, no outer shadow |
| Toast | Left 3 px bar in the role colour (mint, gold, amber, red) + icon + one sentence |
| Dialog | `--raised`, 6 px radius, one primary and one cancel; destructive names the loss |
| Meter / progress | 4 px track; cyan meters turn amber when hot; sampling bar shows step text |
| Empty state | Dashed icon box, one-line title, one-line next step; no illustration |

### Motion

- Transitions 120 ms (press), 150 ms (hover), 180 ms (toast), 400 ms (meter width).
- The only loops report work: 1.1 s dot pulse / spinner, 1.2 s progress sweep,
  1.6 s "Generating" blink. No decorative or ambient animation.
- `prefers-reduced-motion` removes every animation and transition; state is still
  carried by icon and text.

### Accessibility budget

- Text ≥ 4.5:1, large text and meaningful UI edges ≥ 3:1, in both themes;
  re-verify when tokens change (the specimen table is the baseline).
- Focus ring: 2 px `--signal` outline, 2 px offset, on every interactive element.
- Status is never colour alone: icon + word. Gold and amber are close in hue, so
  Paid always has the coin and warnings always have the triangle.
- Landmarks, one `h1` per page, labelled icon buttons, alt text on media.
- **Touch (judgement):** visual controls stay 28 px, but on `pointer: coarse` the
  hit area grows to at least 40 × 40 px by padding; inspector and tab bars use 44 px
  rows.

### Theme, type and responsive policy

- **Themes:** default follows `prefers-color-scheme`, falling back to
  Tide; the Settings choice (System / Dark / Light) persists in the browser and
  overrides it. Apply the selection as
  `data-theme` on `<html>` with a token set per theme and `color-scheme` set to
  match. Light is **never white-grounded**: Mist's ground stays the tinted sea-glass.
- **Fonts:** Geist and Geist Mono, self-hosted as WOFF2 subsets under `static/`
  with `font-display: swap`, never from a CDN (local-first, offline). Keep the
  OFL licence text with the files and re-check it when bundling. The system
  stack remains the fallback, so a missing font is harmless.
- **Breakpoints:** 1060 px (three panes → two) and 700 px (one column; Studio
  inspector becomes a bottom sheet; bottom tab bar on phones). Container queries
  on the app frame, so embedded previews behave the same as the page.
- **Density:** 13 px base is the floor for body text; 11 px only for mono caps
  labels.

### Voice, copy and naming rules

- UI copy is literal, verb-first, sentence case, no exclamation marks and no emoji.
- Errors name the cause and the next step; spend and deletion name the amount or
  what is lost.
- Kira: answer first, one recommendation, exact next step, no filler or closing
  offers; warm and idea-forward for prompts, precise for operations. Reusable
  prompts and commands go in code blocks with a Copy action.
- Say Kiyora and Kira everywhere users meet them: UI strings, page titles,
  tooltips, the stop notice, docs, tests and generated text.
- **Descriptor (decided):** "Kiyora is a local-first prompt-to-media studio."
  **Tagline (provisional, optional):** "Prompt in, picture out." Revisit before the
  public release; do not use it in the app UI until confirmed.

### Assets, screenshots and exports

| Asset | Path and format |
|---|---|
| Mark | `static/brand/kiyora-mark.svg` (on dark), `kiyora-mark-on-light.svg` (purple spark), `kiyora-mark-paid-on-dark.svg` (exports only); the header uses the inline SVG (`templates/index.html`, `templates/_brand_mark.html`) so the frame follows `currentColor` |
| Kira mark | `static/brand/kira-mark.svg` (`#67e8f9`), `kira-mark-on-light.svg` (`#5b5bd6`); in the UI an inline spark filled with `--star-kira` |
| Wordmark | Live text, condensed grotesk 700, +0.32 em, uppercase. No SVG file and no web font |
| Favicon / app icon | `static/favicon.svg` (primary, mark on a `#0a0e14` tile), `favicon-32.png`, `apple-touch-icon-180.png`, `icon-512.png`; the last two export from `static/brand/app-icon-fullbleed.svg` (full-bleed square, mark at 78 %) |
| Tab icon (busy) | `static/tab-icon.js` swaps the favicon for eight pre-rendered mint → cyan spark frames with a pulsing halo while the queue is active (favicons cannot run CSS or SMIL animation); it restores the stock icons when idle and holds one mid-glow frame under `prefers-reduced-motion` |
| Source files | [docs/brand/](docs/brand/README.md) holds the master SVGs and the usage spec |
| Social preview | `docs/brand/social-preview-1280x640.png` (**not yet made**) |
| Screenshots | `docs/screenshots/<view>-<theme>.png`, e.g. `create-tide.png`, `studio-mist.png`; 1440 × 900, 1×, PNG |

Screenshots and previews use only committed sample media (`studio/samples/`),
contain no personal prompts, paths or account data, and show the intended names.
Brand assets are authored as SVG; PNGs are exports, not sources. The favicon,
touch icons and header mark are wired into `templates/`.

### Token migration map (for the implementation pass)

Keep existing variable names working during the transition, then converge on the
new names. `static/app.css` `:root` becomes the dark token set; a
`[data-theme="light"]` block carries Mist.

| Current | New | Note |
|---|---|---|
| `--bg` | `--bg` | unchanged value |
| `--bg-2` | `--panel` | panes |
| `--panel` | `--raised` | cards, buttons |
| `--panel-2` | `--inset` | fields |
| `--border-soft` / `--border` | `--line` / `--line-2` | `--ctl` is new (control edges ≥ 3:1) |
| `--text` / `--muted` / `--faint` | same | `--faint` lightens to `#7B8EA6` |
| `--accent` / `--accent-3` | `--signal` / `--run` | mint / cyan |
| `--accent-2` | `--studio` | violet |
| `--paid-1` / `--paid-2` / `--paid-ink` | `--grad-paid`, `--paid`, `--paid-ink` | gold |
| `--ok` / `--warn` / `--danger` | same | plus `-fill` and `-tint` variants |
| `--radius` (16 px) | `--r` (6 px), `--r-sm` (4 px) | geometry change |
| `--shadow` | removed on panes | kept only for floating layers |

### Implementation staging

Sequenced in [the V1 plan](docs/project/kiyora-shared-core-plan.md):
tokens, marks and type first (with the rename), then the Create/Studio layout.
V1.0 ships Tide and Mist with the persisted System / Dark / Light browser setting
across Create, Studio, Outputs and Metrics, the ⌘K command palette, the phone tab
bar and 36 px touch targets at ≤ 700 px. The Local / Paid header switch is
deliberately not part of the UI. Nothing here requires a backend change.

## Current implementation (Tide / Mist)

Evidence: `templates/index.html`, `static/app.css`, `static/app.js`,
`static/studio.js`, `static/palette.js`; verified in headless Chrome at 1440,
1024, 768 and 390 px in both themes (no horizontal overflow, no duplicate ids, no
text under 11 px on Create and Studio).

- **Header (44 px).** Mark + KIYORA │ ⌘K command bar │ Create / Studio segmented
  switch · status pill (Ready / Starting / Partial / Offline / Error, "Generating"
  while busy) · Kira, theme, docs, settings icon buttons. The version number lives
  in Settings. At ≤ 700 px the header keeps the mark, pill and icons; navigation
  moves to a fixed bottom tab bar (Create, Studio, History, Kira).
- **Create.** Three panes: composer (28 px controls, segmented Quality / Aspect /
  Creativity presets, recipe chip, reference dropzone, Advanced group holding
  negative prompt, LoRA and notifiers, one Generate) │ monitor stage (dark in both
  themes, corner ticks, state chip, sampling overlay, transport bar with n / N, meta,
  download, folder, re-run, delete, then Use as input / Upscale / Save as recipe,
  warnings, folded Details and Revise) │ tabs for History,
  Metrics and Recipes. A resource status bar spans all three panes. ≤ 1060 px the
  third pane drops below; ≤ 700 px the order is monitor, composer, tabs. The bar
  stays after the panes.
- **Studio.** 240 px rail (projects with scene tree, start-from templates) │ board
  (project header, locked-direction card, brief and pins, batch add, scene-numbered
  cards with corner state flags, export row) │ 320 px inspector with a sticky
  "Generate next take". At ≤ 700 px the inspector is a bottom sheet above the tab
  bar.
- **Kira.** A non-modal panel docked under the header (right, 400 px), violet
  spark, assistant-coloured left edge on replies; on phones it fills the area
  above the tab bar.
- **Paid.** No scope switch. A paid profile shows a gold coin chip beside the
  profile, and Generate carries the estimate (`≈$0.05`) in a dark pill; gold is
  used nowhere else in the shell. Settings → Paid keeps backends and the ledger.
  History, Metrics, the gallery and `/metrics` list every job (`mode=all`); the
  API still defaults to Local when `mode` is absent, and `mode=local|paid` still
  filters.

## Pre-Tide baseline (historical)

This section records the app before the Tide / Mist alignment pass; it is kept as
evidence, not as a description of the current UI.

Visual reference: [brand-current-state.html](docs/brand/current-state.html)
(static, opens without a server). Evidence: `templates/index.html`,
`static/app.css`, `static/app.js`, `static/studio.js`, `README.md`, `AGENTS.md`,
`docs/screenshots/`, `studio/samples/`.

**Character.** Focused, local-first "creative machinery": a compact dark studio
tool where generated media is the centre and machine state (GPU, VRAM, steps,
paths) stays visible but quiet. The browser ships Tide and Mist through a shared
`data-theme` and matching `color-scheme`.

**Information architecture.** One page with a sticky top bar: brand ·
**Local │ Paid** scope · **Create │ Studio** view · one status pill (Ready /
Starting / Partial / Offline / Error, "Generating" while busy) · Assistant, Docs,
Settings icons. Scope filters history, metrics and sessions; a job's scope follows
the backend it ran on. Secondary surfaces are modals and drawers (Settings →
Services / Generation / Notifications / Paid / Policy; Docs; recipe import/edit;
Compare A/B; project and cast editors; assistant drawer) plus two pages,
`/outputs` and `/metrics`.

**Create** is a two-column workbench: left = Composer (profile, recipes tray,
prompt, Enhance, reference dropzone, presets, Advanced, big Generate) then
History; right = Metrics (4 cards + GPU/VRAM/RAM meters + Free memory) then the
Result viewer (prev/next, download, folder, re-run, delete). ≤1100px it reads
composer → metrics → result → history.

**Studio** is a three-column workspace for projects that go
**draft → lock → produce**: Projects rail (Image / Video groups; starter
templates are chosen in New Project) │ Board (locked-direction card, brief and pins, batch add, item cards,
exports) │ Inspector (label, prompt, Draft / Cast / Parameters / References,
"Generate next take", Takes). Rail 220–260px, inspector 260–330px.

| Dimension | Observed |
|---|---|
| Canvas / panels | `#0A0E14` → `#0D131C`; panel `#111823`, input `#0F1620`; borders `#223044` / `#1A2534` |
| Text | `#E7EEF7`, muted `#8A9BB0`, faint `#5F7188` |
| Action accents | mint `#6EE7B7` → cyan `#67E8F9` (primary, 135°); violet `#8B8CF8` → mint (Studio primaries and active Studio switch, 90°) |
| Paid scope | gold `#FDE047` → `#EAB308`, ink `#241C02`; recolours mark, scope switch, Generate and toasts together |
| Status | ok `#34D399`, running cyan, queued/warn `#FBBF24`, failed/danger `#FB7185` |
| Type | system sans and system mono, no webfont; 20 / 15 (caps panel titles) / 14 / 13 / 12 / 11px |
| Shape | panels 16px, modals 18px, cards 12px, controls 10px, icon buttons 8px (30px), pills 999px; 1px borders; one shadow `0 18px 50px rgba(0,0,0,.35)`; 22px page padding, 18px gaps |
| Actions | one gradient primary per region, outlined ghost secondaries, 30px line-icon actions with title + aria-label, red-tinted destructive |
| Motion | pulse 1.2s / blink 1.6s while generating, indeterminate bar 1.4s, toast pop 180ms, press 1px; `prefers-reduced-motion` disables all |
| Voice | literal, verb-first UI copy; assistant answers first, ≤5 bullets, one recommendation, no filler; errors terse |
| Identity | typed "◆" in a mint→cyan rounded square plus plain wordmark; no SVG logo, no favicon, no assistant mark |

**Theme.** Tide and Mist ship in V1.0. The shared browser preference supports
System, Dark and Light; System follows the OS while open, and manual choices
persist across navigation and reload.

**Strengths.** Strict semantic colour roles (gold means Paid, violet means
Studio); media-first layouts; Studio's rail/board/inspector; honest, concise
voice; zero-dependency fast UI; committed sample media.

**Undefined.** Mobile patterns beyond column collapse, the provisional tagline,
empty-state art, social and screenshot conventions.

## Design candidates

Six proposals in three sets (each a dark and a light variant), plus the follow-up
Set 2B, with a comparison, live in
[docs/brand/candidates/](docs/brand/candidates/README.md). Set 2B (Obsidian Tide /
Mist) was adopted as the direction above; the rest are kept as a record. Nothing
outside the adopted Tide/Mist direction is implemented in the app.

## Still open

Decided in this document: colour roles and tokens for both themes, type, shape,
layout, mark and wordmark rules, Kira, iconography, components, motion,
accessibility budget, theme/font/touch policy, copy rules, descriptor, asset
paths and token migration.

What remains needs production work or a later decision, not more direction:

- Make the social preview image (the mark was checked at 16 and 32 px).
- Confirm or replace the provisional tagline.
- Continue the T028 host qualification for Mist on real displays and under
  colour management; the tinted ground and brown-looking gold text remain the
  first visual review items.
- Run the Create view against a live ComfyUI host (generating, queued, failed and
  warning states were verified from seeded data and fixtures only).
- Final screen-reader audit of the implemented UI; the offline/browser T021
  fixture verifies keyboard focus, reduced motion and rendered pairs, not
  assistive-technology announcements.
