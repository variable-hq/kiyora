# Set 2B — Obsidian in the current Kiyora palette

Two variants of the [Set 2 Obsidian](../set-2-professional/BRANDS.md) composition, rewired to the colour
roles the app already uses. The light variant deliberately avoids white as the ground.

| Variant | Concept | Page |
|---|---|---|
| Dark | **Obsidian Tide** | [dark.html](dark.html) |
| Light | **Obsidian Mist** | [light.html](light.html) |

## Intent

Set 2 changed the palette to chartreuse-on-graphite. This set asks the opposite question: what if the
same instrument-panel layout used Kiyora's existing palette? The answer keeps Obsidian's structure,
type and density, and returns to:

- navy neutrals (the app's own `--bg`, `--bg-2`, `--panel`, `--border`),
- **mint → cyan** for the primary action, focus and live state,
- **violet** for Studio and organisation (locked direction, selected board item, recipe chips),
- **gold** for Paid scope only,
- the original ok / warn / danger / running hues.

**Inherited unchanged from Obsidian:** 3-pane Create (composer │ monitor with transport bar │ tabbed
History / Metrics / Recipes), 44 px command header with ⌘K, status bar, tree rail, scene-numbered board,
property-list inspector with sticky "Generate next take", Kira as a header-toggled overlay, 13 px base,
28 px controls, 4 / 6 px radii, hairlines, Geist-style type with tabular mono.

**Changed from Set 2:** palette and every colour role; three gradients (primary, Studio, Paid) replace
the single lime fill; the mark's aperture dot and Kira's dot take the primary gradient; the monitor,
media overlays and status fills stay on dark navy tokens in both themes.

**Changed from the current app:** a derived faint-text tone (the app's `#5F7188` is 3.57:1 on its panel),
darker "ink" tones for text on light surfaces, a tinted light theme (the app has none), hairline
geometry and no glow.

## Shared tokens

| Token | Role | Dark | Light |
|---|---|---|---|
| `--bg` | Page, stage well | `#0A0E14` | `#C9D8DE` |
| `--panel` | Panes | `#0D131C` | `#D7E4E8` |
| `--raised` | Cards, buttons | `#111823` | `#E4EEF1` |
| `--inset` | Fields | `#080C12` | `#F5FAFB` (the near-white accent) |
| `--line` | Hairlines | `#1A2534` | `#B3C5CC` |
| `--ctl` | Control edges (≥3:1) | `#5C7088` | `#5E7587` |
| `--text` | Body | `#E7EEF7` | `#0C1622` |
| `--muted` | Secondary | `#8A9BB0` | `#34495D` |
| `--faint` | Labels, meta | `#7B8EA6` | `#47596C` |
| `--signal` | Mint: text, lines, focus | `#6EE7B7` | `#096048` |
| primary fill | Generate, active switch | `#6EE7B7 → #67E8F9` | same |
| `--studio` | Violet text and lines | `#8B8CF8` | `#4343BA` |
| Studio fill | Studio primaries, Studio switch | `#8B8CF8 → #6EE7B7` | same |
| `--paid` | Gold text | `#FDE047` | `#6E5000` |
| Paid fill | Paid segment, Generate · ≈$ | `#FDE047 → #EAB308`, ink `#241C02` | same |
| `--ok` | Ready, succeeded | `#34D399` | `#086741` |
| `--warn` | Queued, warning | `#FBBF24` | `#7F4B00` |
| `--danger` | Failed, delete | `#FB7185` | `#A81D38` |
| `--run` | Generating, meters | `#67E8F9` | `#085E73` |

Bright originals are kept for **fills**; the light theme only darkens colours used as **text or lines**.
The monitor and the media overlays always use the dark values.

### Contrast (computed with a script, WCAG relative luminance)

Text and edges on the four surfaces (bg / panel / raised / inset):

| Token | Dark | Light |
|---|---|---|
| text | 16.55 / 15.95 / 15.25 / 16.77 | 12.45 / 14.00 / 15.43 / 17.30 |
| muted | 6.81 / 6.56 / 6.27 / 6.90 | 6.36 / 7.16 / 7.89 / 8.84 |
| faint | 5.77 / 5.56 / 5.31 / 5.84 | 4.93 / 5.54 / 6.11 / 6.85 |
| `--ctl` (edges) | 3.80 / 3.66 / 3.50 / 3.85 | 3.29 / 3.70 / 4.07 / 4.56 |
| mint | 12.69 / 12.22 / 11.69 / 12.86 | 5.17 / 5.81 / 6.41 / 7.18 |
| violet | 6.64 / 6.39 / 6.11 / 6.72 | 5.22 / 5.87 / 6.47 / 7.25 |
| gold | 14.67 / 14.13 / 13.51 / 14.86 | 5.11 / 5.75 / 6.33 / 7.10 |
| ok | 10.06 / 9.69 / 9.27 / 10.19 | 4.74 / 5.34 / 5.88 / 6.59 |
| warn | 11.59 / 11.16 / 10.67 / 11.74 | 4.94 / 5.55 / 6.12 / 6.86 |
| danger | 7.19 / 6.92 / 6.62 / 7.28 | 4.96 / 5.57 / 6.14 / 6.88 |
| running | 13.34 / 12.85 / 12.29 / 13.52 | 5.02 / 5.65 / 6.23 / 6.98 |

Ink on fills: mint 12.63, cyan 13.28, violet 6.54, gold 12.83 / 8.82, ok-fill 8.66, running-fill 11.54,
danger-fill 6.87. Status chip text on its own tint over the panel: dark 5.24–10.76; light 4.51 (ok) to
5.20. The lowest light pair is `--ctl` on the page ground (3.29, a UI edge, so the 3:1 threshold applies).

Known weakness inherited from the app: **gold (`#FDE047`) and warning amber (`#FBBF24`) are close in hue.**
The pages never rely on hue alone: Paid always carries a coin icon, warnings a triangle and a word, and
queued uses a dashed outline.

## Obsidian Tide (dark)

**Rationale.** The most direct translation of today's product into the Obsidian instrument panel. Users
who know the current app see the same canvas and the same colour meanings in a calmer, denser layout.

**Personality.** precise · focused · calm · instrumented · familiar.

**Logo.** The Obsidian K (vertical stem plus one diagonal aperture) on a navy tile (`#0E1620`, 1 px edge
`#2A3B52`), K in `#E7EEF7`; the aperture dot is the mint→cyan gradient. Wordmark: uppercase, 600, +0.22em
tracking. Clear space: one K stem-width. Minimum size: 16 px mark alone, 12 px wordmark text. Mono and
on-gradient versions are shown on the page.

**Kira.** A ring with a mint→cyan dot, a standby light: idle = still, thinking = dot pulses, speaking =
ring ticks. It never reuses the K, so product and companion stay separable.

**Typography.** Geist (UI) with Inter Tight / Inter fallback, Geist Mono for data, tabular numerals;
scale 11 mono labels · 12 · **13** · 15 · 20 · 34. Fonts are named first but not embedded, so pages
render with system fallbacks.

**Layout and density.** As Obsidian: 44 px header, 4 px grid, 28 px controls, 4 / 6 px radii, hairlines,
no panel shadows, a 1 px inner highlight on raised surfaces, one quiet vignette on the monitor.

**Components.** Primary: mint→cyan fill, ink text. Studio actions: violet outline, violet→mint fill for
primaries inside Studio. Paid: gold fill with coin icon. Inputs: inset wells with `--ctl` edge. Cards:
panel with hairline. Status: icon + word chips on a 12 % tint. Navigation: segmented controls; active
Create is mint→cyan, active Studio is violet→mint.

**Voice.** Name the action and its consequence. "Three-quarter is sampling, 8 / 16, about 24 s left."
· "Out of VRAM during decode. Free memory, then retry at 480p." · "Paid run: ≈$0.05 from your pool ($4.12
left)." · "VRAM 92 % — the next job may run out of memory. Free memory?" · "Delete 'Steel warrior'? 5 items and 9
takes will be removed from disk." · "Ask Kira about Kiyora."

**Accessibility.** All text pairs ≥ 4.5:1, edges ≥ 3:1 (table above); every status has an icon and a
word; focus ring is the mint 2 px outline; motion stops under `prefers-reduced-motion`. Controls are 28 px,
below touch-target guidance (see Mobile).

**Mobile.** Container queries collapse the 3-pane layouts to one column; the page also ships a 390 px
Create phone and a Studio board with a bottom-sheet inspector, plus a bottom tab bar. The page itself has
no horizontal scroll at 390 px.

**Implementation cost vs the current app.** Colour: **S** — tokens already exist in `static/app.css`
`:root`; add the faint tone. Layout: **L** — identical to Obsidian (3-pane Create, ⌘K header, tree rail,
property-list inspector; `templates/index.html`, `static/app.js`, `static/studio.js`). Mark and favicon:
new.

**Risks.** Density and 28 px controls on touch; ⌘K needs real command infrastructure; gold vs amber hue.

## Obsidian Mist (light)

**Rationale.** A light theme that is not white. Panes sit on a cool sea-glass tint so the product reads
as a tinted instrument, not paper; near-white (`#F5FAFB`) appears only on fields and the lockup tiles
as an accent. Because the monitor stays deep navy, media is judged on the same ground in both themes.

**Personality.** precise · focused · calm · instrumented · daylight.

**Logo.** Same navy tile and gradient aperture as Tide (the tile does not invert). Mono versions: pale on
navy and ink on mist.

**Kira.** Same ring and dot on mist; the ring uses `--muted` (`#34495D`).

**Typography / layout / components.** As Tide. Text accents become ink tones (mint `#096048`, violet
`#4343BA`, gold `#6E5000`); fills keep the bright originals. Shadows are soft blue-grey (`rgba(30,60,80,…)`).

**Voice.** As Tide.

**Accessibility.** Lowest text pair 4.51:1 (ok chip on tint); lowest edge 3.29:1 on the page ground.
Not audited with assistive technology.

**Mobile.** As Tide.

**Implementation cost vs the current app.** **M** on top of Tide: the app has no light theme, so this
needs a second token set and a switch, plus dark-scoped tokens for the monitor, media overlays and status
fills.

**Risks.** A tinted ground lowers contrast headroom; the tint must be tested on real displays and under
colour-management; gold text (`#6E5000`) looks brown on mist.

## Evaluation

Obsidian Tide is the lowest-risk way to adopt the Obsidian layout: it keeps colour meaning intact, so the
work is structural. Obsidian Mist is a credible light theme that honours "no white ground", but it is the
costlier half because the app has no theming today. Compared with Set 2's lime, this palette is less
distinctive but far more recognisable as the same product.

## Verification

Both pages were rendered in headless Chrome at 1440, 768 and 390 px: no horizontal overflow, no broken
local assets, no missing `alt`, no text under 11 px, no duplicate ids, no console errors; reviewed
visually at 1440 px (brand sheet, Create, Studio, Kira, states). The 390 px renders were checked for
overflow but not inspected section by section. Not tested: screen readers, other browsers, real devices.
