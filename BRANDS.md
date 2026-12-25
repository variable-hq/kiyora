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
transport bar │ tabbed History / Metrics / Recipes) over a full-width status bar,
under a ⌘K command header. Studio is rail │ board │ inspector. Kira opens as a
header-toggled overlay. Panes reflow at 1060 px and collapse to one column at
700 px, where Studio's inspector becomes a bottom sheet. Above 1060 px the outer
panes are draggable, also by arrow keys, reset by double-click and remembered per
view, always leaving at least 360 px for the centre where the window allows. The
theme control is a single Tide ↔ Mist toggle (sun/moon swap, no system option or
menu). The full baseline is
[Current implementation](#current-implementation-tide--mist).

**Mark, wordmark and Kira.** The mark is a segmented circular ring around a
layered diamond woven from gradient ribbons; Kira's mark is a standalone faceted
four-point spark on the same colour ladder. See [Brand system rules](#brand-system-rules). The emblem uses
the brand cyan on Tide and purple on Mist, with the neutral arc taking the text
colour. Wordmark: uppercase **KIYORA**, 700, +0.32 em tracking; minimum sizes:
16 px mark, 12 px wordmark text. **The emblem is adopted as the Kiyora logo**
(2026-12-24). Its source artwork was generated with AI for Kiyora and redrawn as
vector; no third-party logo or stock asset is used, and it is cleared for
Kiyora's use going forward. SVG sources are in `static/brand/`.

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
  The mark is the segmented ring around the layered diamond weave. Use the mark
  alone below ~96 px wide (favicon, app icon, tab, phone header).
- **Clear space:** keep at least 11 of 280 units on every side (the built-in
  margin on the 280 × 280 grid; about 4 % of the mark width). **Minimum size:**
  mark 16 px.
- **Colour:** on Tide (dark) the ribbons use the cyan ladder from `#67e8f9`
  through `#1f89a2` to `#135a70`, with the bottom chevron lifted (`#196c82` →
  `#2494aa`) so it stays visible on dark grounds; the neutral right arc is
  `#e7eef7`. On Mist (light) the ribbons use the purple ladder from `#5b5bd6`
  through `#2c2c8c` to `#1d1d5c`, with the bottom chevron falling to `#17173f` →
  `#0c1622`; the neutral right arc and bottom tip are `#0c1622`. The inline app
  mark switches with the theme through the `--mk-*` tokens. It does **not**
  change with a paid profile: gold is a chip on the profile and on Generate only;
  there is no gold product mark. The favicon and app icons set the cyan mark on
  `#0a0e14`.
- **Motion.** The emblem is static at rest and moves only on events: a one-time
  assembly on the first load of a session, the arcs opening slightly on hover or
  focus of the home link, run progress on the white arc with a sweep round the
  ring while the queue is busy, a glint across the diamond when a job finishes,
  and a red arc for 1.5 s when a job fails. The full specification is in
  [docs/brand/README.md](docs/brand/README.md#motion-and-effects).
- **Don't:** recolour the mark outside the Tide cyan / Mist purple variants (the
  only exception is the red failure arc), crop or box the ring, rotate it at rest
  or as decoration, add ambient motion, add points or sparkles, place Kira's spark
  inside the ring, use the retired Viewfinder Spark or K marks, or write the name
  in all caps in running text.
- **Prose:** always **Kiyora** and **Kira**, title case. Uppercase KIYORA appears
  only in the lockup.

### Kira

- Mark: a **faceted four-point spark**: eight straight-edged facets around a small
  diamond core, with gaps between the points like the gaps in the emblem's ring.
  The facets use the emblem's `--mk-*` ladder lit from the top left (cyan on Tide,
  purple on Mist) and the core takes the neutral arc colour (`--mk-neutral`).
  `--kira` stays violet for text and message edges. Never gold, never inside the
  product mark, never a face or mascot. 12 px minimum, where the flat
  `kira-spark-currentcolor.svg` silhouette is used; 20 px in the header button and
  beside replies, 22 px in the drawer header.
- States: idle is static; opening the drawer gives one quarter turn (500 ms);
  thinking runs a dimming wave clockwise round the facets (1.6 s); replying beats
  the spark while the core flares (1.1 s); an unread reply turns it once and
  glints the core; error switches to the danger ladder with one short shake;
  unavailable shows a muted ladder, a hollow core and a dashed outline.
- Caution: an **amber Kira** on the button marks a problem the user can fix now
  (context at 85 % or more, or the chosen model being unavailable). The button
  shows only the amber mark; the reason appears in a tooltip on hover or focus,
  in the button's accessible name and as a notice at the top of the open drawer.
  The model caution clears when the user picks a model, and once the drawer is
  closed it does not return for that same model in the page session.
  Standing mode warnings (Admin read-only, sandbox off) stay in the drawer.
  Priority: busy › unavailable › error › caution › done. Kira is never gold, so an
  amber Kira cannot read as Paid.
- Reduced motion stops every Kira animation; the label, tooltip and accessible
  name still carry the state.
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
  1.6 s "Generating" blink, the emblem's 2.4 s ring sweep while the queue is busy
  and Kira's thinking and replying loops. No decorative or ambient animation.
- `prefers-reduced-motion` removes every animation and transition; state is still
  carried by icon and text.

### Accessibility budget

- Text ≥ 4.5:1, large text and meaningful UI edges ≥ 3:1, in both themes;
  re-verify when tokens change (the specimen table is the baseline).
- Focus ring: 2 px `--signal` outline, 2 px offset, on every interactive element.
- Status is never colour alone: icon + word. Gold and amber are close in hue, so
  Paid always has the coin and warnings always have the triangle. One exception:
  Kira's closed button shows caution as an amber mark only, with the triangle and
  reason in its tooltip, accessible name and the open drawer.
- Landmarks, one `h1` per page, labelled icon buttons, alt text on media.
- **Touch (judgement):** visual controls stay 28 px, but on `pointer: coarse` the
  hit area grows to at least 40 × 40 px by padding; inspector and tab bars use 44 px
  rows.

### Theme, type and responsive policy

- **Themes:** default follows `prefers-color-scheme`, falling back to
  Tide; the header toggle's choice persists in the browser and overrides it.
  Apply the selection as
  `data-theme` on `<html>` with a token set per theme and `color-scheme` set to
  match. Light is **never white-grounded**: Mist's ground stays the tinted sea-glass.
- **Fonts:** Geist and Geist Mono, self-hosted as WOFF2 subsets under `static/`
  with `font-display: swap`, never from a CDN (local-first, offline). Keep the
  OFL licence text with the files and re-check it when bundling. The system
  stack remains the fallback, so a missing font is harmless.
- **Breakpoints:** 1060 px (three panes → two) and 700 px (one column; Studio
  inspector becomes a bottom sheet; bottom tab bar on phones).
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
| Mark | `static/brand/kiyora-mark.svg` (Tide cyan), `kiyora-mark-on-light.svg` (Mist purple); the header includes `templates/_brand_mark.html` and switches the gradient stops through the `--mk-*` tokens in `static/app.css` |
| Kira mark | `static/brand/kira-mark.svg` (Tide ladder), `kira-mark-on-light.svg` (Mist ladder); in the UI `templates/_kira_mark.html`, whose facets take the `--mk-*` tokens, also cloned for reply avatars and the command palette |
| Wordmark | Live text, condensed grotesk 700, +0.32 em, uppercase. No SVG file and no web font |
| Favicon / app icon | `static/favicon.svg` (cyan mark on a `#0a0e14` rounded tile), `favicon-32.png`, `icon-512.png`, and `apple-touch-icon-180.png` (from `static/brand/app-icon-fullbleed.svg`, full-bleed square, mark at 77 %) |
| Tab icon (busy) | `static/tab-icon.js` mirrors the header emblem while the queue is active: the white arc shows run progress, a sweep circles the ring (cyan over the progress arc) and a failed job turns the arc red. Favicons cannot run CSS or SMIL animation, so frames are drawn on a 220 ms timer and cached by phase, 2 % progress step and sweep angle; the stock icons return when idle, and `prefers-reduced-motion` drops the sweep but keeps progress |
| Source files | [docs/brand/](docs/brand/README.md) holds the master SVGs, the usage spec and `logo-preview.png` |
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
V1.0 ships Tide and Mist with a persisted browser theme preference
across Create, Studio, Outputs and Metrics, the ⌘K command palette, the phone tab
bar and 36 px touch targets at ≤ 700 px. The Local / Paid header switch is
deliberately not part of the UI. Nothing here requires a backend change.

## Current implementation (Tide / Mist)

This section is the **baseline for the UI as it is now**. A layout that matches it
is intended; one that differs has drifted, unless it is listed under
[Known gaps](#known-gaps). Where an adopted mockup or a design candidate differs,
this baseline wins. **A pull request that changes the layout updates this section
in the same change.** How each control behaves is in the
[interface details guide](docs/guides/interface-details.md).

Evidence: `templates/`, `static/app.css`, `static/panes.js`, `static/app.js`,
`static/studio.js`, `static/palette.js`, `static/outputs.css`,
`static/metrics.css`, and a running page at 1440, 1024, 768, 701, 700 and 390 px.

The main breakpoints are **1060 px** and **700 px**. "Phone" means 700 px and
below.

### Header

Sticky, 44 px, on the main page: mark and KIYORA │ ⌘K command bar (up to 440 px) │
Create / Studio switch, status pill, then Setup (only while setup needs
attention), Kira, theme, Docs and Settings. The status pill reads Ready /
Starting / Partial / Offline / Error, or "Generating" while busy.

- **≤ 1060 px:** the command bar loses its text label and takes the free width.
- **Phone:** the command bar, wordmark, view switch and pill label are hidden.
  Navigation moves to the [bottom tab bar](#phone-layout).

### Create

Three panes with the status bar in its own row under them. The page is at least
as tall as the window under the header.

| Area | Default width | Contents, top to bottom |
|---|---|---|
| Composer (left) | 288 px, drag 240–520 | Profile and its notes, Recipe, Prompt with Enhance, Run on (when offered), Reference dropzone, presets, Advanced (values, negative prompt, LoRA, notifiers), Generate |
| Result (centre) | the rest | Monitor, transport bar, result actions, warnings, Details, Revise |
| Side pane (right) | 320 px, drag 260–560 | History / Metrics / Recipes tabs |

- **Monitor.** Dark in both themes, with corner ticks. Job state chip top left,
  profile chip top right, zoom controls bottom right for images (25–500 %).
  Empty state, media, error and progress share the stage. Media is at most 62 % of
  the window height, capped at 640 px (300 px on phones).
- **Transport bar.** Result arrows and `n / N` count, result summary, then
  download, open folder, re-run and delete.
- **Result actions.** Use as input, Describe as prompt, Upscale ×2, Save as
  recipe, Compare with original or reference, Cancel; each shows only when it
  applies.
- **History tab.** Select and See all, the result list, then page size (5 by
  default, up to 20) and paging. Select swaps the top row for Download, Compare
  and Delete.
- **Metrics tab.** Link to `/metrics`, job state chip, summary cards, live GPU,
  VRAM and RAM meters.
- **Recipes tab.** Save current, import, refresh, the recipe list.
- **Side pane height.** Above 1060 px it follows the pane row set by the other two
  panes, at most the window under the header. Its content never makes the row
  taller or moves the status bar; the tab content scrolls inside it.

At **≤ 1060 px** the composer is 264 px, the side pane drops below both other
panes at full width and grows with its content, and resize handles are hidden.
On **phones** the panes stack: Result, Composer, side pane.

#### Status bar

**Rule: the status bar is full width and belongs to Create only.** It reports on
the whole app (the GPU, the queue, today's jobs), not on the open result, so it
never sits inside one pane, and Studio does not have it.

- **Contents:** GPU, VRAM and RAM meters; jobs today, average, queued and success
  rate; Free memory.
- **Position:** the last row of Create, under all panes, at every width: below the
  three panes above 1060 px, below the dropped side pane at ≤ 1060 px, and after
  the stacked panes on phones, clear of the tab bar. It wraps to more lines when
  narrow.
- It is **not sticky**. With little content it sits at the bottom of the window;
  with more, it follows the panes. Resize handles stop above it.

### Studio

| Area | Default width | Contents, top to bottom |
|---|---|---|
| Project rail | 240 px, drag 200–420 | New project, Image and Video groups, projects and their scene tree |
| Board | the rest | Project header and actions, Draft / Lock / Produce steps, locked-direction card, project brief and pins, batch add, stage hint, item cards, summary line, stitch and export row |
| Inspector | 320 px, drag 280–560 | Selected item, Draft, Cast, parameters, references and takes, with a sticky "Generate next take" |

Starter templates are chosen in the New Project dialog, not in the rail. Parts
that do not apply to a project or its stage are hidden. Item cards are at least
168 px wide. The rail and inspector stay in view while the board scrolls.

- **≤ 1060 px:** rail 216 px beside the board; the inspector moves below both.
  Cards are at least 140 px and resize handles are hidden.
- **Phone:** one column. The rail hides the scene tree and its list scrolls
  inside 168 px; cards are two per row; the inspector is a bottom sheet with its
  own close button, above the tab bar.

### Kira

A non-modal panel fixed to the right, under the header, 400 px wide (never wider
than the window less 16 px). Top to bottom: name, mode badge and close; model,
Admin and Workspace; warnings and context use; the conversation; suggested
prompts; attachment; message box with Share view, Attach, Clear, Stop and Send.
Kira's faceted spark sits beside each reply, vertically centred on the bubble,
and replies carry a left edge in the assistant colour. A caution notice appears
above the conversation when one applies. The page behind it stays usable.

### Settings and dialogs

Dialogs are centred over a scrim, at most 88 % of the window height (94 % on
phones), and scroll their body.

| Dialog | Maximum width | Notes |
|---|---|---|
| Settings | 860 px, 660 px tall | Tabs: Services (with Generation, Notifications, Workflows, Policy), Models, Assistant, Paid. Footer: Close, Save settings. The version number is here |
| Docs | 860 px | Guide and Paths tabs |
| Setup & repair, workflow import, recipe import and view, area select | 860 px | |
| Compare A/B | 1100 px | Overlay, side by side and difference, with zoom |
| New project, cast member, recipe editor | 560 px | |
| Project assets | 520 px | |

Toasts stack bottom right; on phones they span the width above the tab bar. The
comparison tray sits bottom left. The "Kiyora stopped" notice covers the page.

### Command palette

A 560 px card near the top, at most 70 % of the window height, opened by ⌘K /
Ctrl+K or the header bar. Groups in order: Go to, Run, Open, Recent (up to five
jobs), Kira. Typed text filters the list and adds "Ask Kira". Phones have no
button for it; it needs a keyboard.

### Outputs and Metrics pages

Standalone pages with their own header. They have no status bar, command palette,
view switch or theme button, and follow the saved theme.

- **`/outputs`** (up to 1440 px): search, folder, tag and trash filters; selection
  actions; a card grid (at least 220 px per card); paging; an Organize dialog. At
  ≤ 640 px cards are at least 150 px and filters take full rows.
- **`/metrics`** (up to 1180 px): summary cards, Status beside Last 7 days, By
  profile, Recent jobs. At ≤ 800 px it is one column and tables scroll sideways.

### Phone layout

A tab bar is fixed to the bottom: **Create, Studio, History, Kira**. History opens
Create's History tab and scrolls to it; it is a jump, so it is never marked
current. Kira opens and closes the panel. Buttons and fields grow to about 36 px.

### Paid

No scope switch. A paid profile shows a gold coin chip beside the profile, and
Generate carries the estimate (`≈$0.05`) in a dark pill; gold is used nowhere
else in the shell. Settings → Paid keeps backends and the ledger. History,
Metrics, the gallery and `/metrics` list every job (`mode=all`); the API still
defaults to Local when `mode` is absent, and `mode=local|paid` still filters.

### Known gaps

Where the running UI does not yet meet this baseline. These are bugs, not intent:

- On phones the Kira panel keeps its desktop box (up to 400 px wide, from 52 px to
  8 px above the bottom) and covers the tab bar. It should fill the width between
  the header and the tab bar.
- At 390 px the Docs and Compare dialogs are wider than the screen, which puts
  their close buttons out of view, and the Settings dialog is slightly too wide.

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
