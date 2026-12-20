# Set 3 — Free exploration: “Print Room” (Silver & Safelight)

Two candidates in one family:

| Variant | Concept | Page |
|---|---|---|
| Dark | **Safelight** — the darkroom | [`dark.html`](dark.html) |
| Light | **Contact Sheet** — the paper proof desk | [`light.html`](light.html) |

## Set intent

Kiyora's own vocabulary is already photographic: *takes*, *lock / anchor*, *accept*, *contact-sheet export*, *drafts*, *develop*.
“Print Room” takes that literally and treats the studio as an analogue darkroom and print desk made digital. The metaphor shapes
**character, ornament and microcopy** (frame numbers, roll numbers, edge-codes, proof stamps, grease-pencil marks, “Margin notes”),
never usability: controls keep literal labels (Generate, Accept, Lock, Retry, Free memory) and every state is carried by icon **and** word.

**Preserved from the current app:** every workflow and region (header with scope/view switches and one status pill; Create composer / result / history / metrics;
Studio rail / board / inspector; Kira drawer; Compare modal), the Local│Paid scope model, the semantic roles
(primary, studio/secondary, paid, ok, running, queued/warn, danger, muted/faint, focus), all copy and demo data from the brief, vanilla CSS/JS with no build step.

**Free to change (and changed):** palette (the mint/violet/gold system is replaced by “Silver & Safelight”), Paid colour (gold → cyanotype blue), typography,
shape language (16 px radius → 0–4 px), page composition, and metric/history presentation. The mark and Kira identity are new.

### Palette family — “Silver & Safelight”

* **Neutrals:** warm near-black darkroom greys with paper-cream text (dark); warm paper with ink (light). Silver-gelatin greys for secondary text.
* **One accent — the safelight:** `#FF5A36` family. Primary actions, the active take, running state, focus glow. In light it is a deeper grease-pencil red `#C7300F` so it passes AA as text.
* **Paid scope — cyanotype:** `#4F7CFF` dark / `#1F4FD8` light. Blueprint-print = metered remote. When Paid is on, the primary action, progress bar, active scope key, toast and mark bulb all turn cyanotype and the Generate label gains `· ≈$0.05`.
* **ok** = muted fixer green; **warn / queued** = amber-ochre; **danger** = crimson-magenta, deliberately a different hue from the safelight orange-red **and** always paired with a different icon (✕ / trash) and the word *Failed* / *Delete*. Never colour alone.

---

## 1. Dark — “Safelight”

### Concept & rationale
A darkroom at work: a dark matte, one warm lamp, and frame numbers that keep a long session legible. Create is built around a central **easel** (the result print on a matte with crop and registration marks and the edge-code caption `SAFELIGHT 400 · FRAME 014`), history is a horizontal **35 mm film strip** directly under it, the composer is a **slate** (clapperboard header, mono labels) on the left, and metrics are **meter dials** (numeric readouts plus linear gauges) on the right. Studio becomes a roll: rail = *Rolls* with roll numbers, board = rows of frames on film strips, inspector = *Proof sheet notes* with rotated outline **stamps** (ACCEPTED / PROOF / DRAFT / FAILED).

### Personality & keywords
Darkroom · calm · exacting · warm-lit · frame-by-frame · quietly analogue.

### Wordmark / logo direction
* **Mark:** a square **frame with one chamfered (notched) corner**, like the notch code on sheet film, containing a **K** built from a stem and two arms; a small **safelight bulb dot** (accent colour) sits at the upper arm tip. Short registration ticks extend from the left edge.
* **Wordmark:** `KIYORA` in condensed caps (Barlow Condensed 700), tracking ≈ +0.32 em, between two small **frame brackets** `[ KIYORA ]` drawn with 1.5 px borders at 70 % opacity.
* **Construction:** 48 × 48 grid; frame stroke 3 px, K stroke 3.4 px, bulb radius 3.6.
* **Clearspace:** one bulb diameter (≈ 7 px at 48 px) — in practice, ¼ of the mark height on all sides. **Minimum size:** mark 16 px (favicon; the bulb is kept), lockup 96 px wide / wordmark ≥ 15 px.
* **Mono / on-colour:** monochrome ink-on-paper version and a one-colour version on safelight orange are shown on the page; the bulb takes the same single colour. In Paid scope the bulb becomes cyanotype.
* **App icon:** the mark on `#14100E` with a double inner rule, 3–4 px radius (not a squircle).

### Kira identity
* **Symbol:** a round **safelight lamp in a bezel** — a ring with a filled core. It is round where the product mark is square/notched, so Kira reads as a lamp beside the work.
* **States:** *idle/off* (grey core), *lit / thinking* (safelight core with glow), *flicker / streaming* (core flickers; with reduced motion it stays lit and the word “Streaming” is shown).
* **Voice:** Creative Director who knows the machinery — warm and idea-forward for prompts, precise for operations; answer first, 1–3 short paragraphs, one recommendation, exact next step.
* **Versus the product mark:** product = square frame + K (the studio); Kira = round lamp (the companion). They never share a container.

### Colour tokens (both themes)
Dark values are what `dark.html` uses; light values are what `light.html` uses.

| Token | Role | Dark hex | Light hex | Usage |
|---|---|---|---|---|
| `--bg` | App floor / desk | `#0E0C0B` | `#F3EDE0` | page, app background |
| `--bg-2` / `--paper-2` | Recessed | `#151210` | `#EAE2D1` | wells, inactive tabs, rail |
| `--panel` / `--card` | Slate / sheet | `#1B1714` | `#FBF7EE` | cards, composer, inspector |
| `--matte` / `--mount` | Print matte | `#070606` | `#E4DBC8` | easel, film base / print mount |
| `--text` / `--ink` | Primary text | `#F3EADB` | `#1F1A15` | body, headings |
| `--muted` | Secondary text (silver) | `#BDB2A2` | `#574E43` | captions, labels |
| `--faint` | Tertiary text | `#9A8F81` | `#675E52` | edge codes, hints |
| `--rule-strong` | Borders that carry meaning | `#8A7D6F` | `#8C8170` | inputs, buttons, tiles |
| `--rule` | Decorative hairlines | `#463D35` | `#CFC4AF` | dividers, grid |
| `--safe` / `--pencil` | **Primary / active take / running** | `#FF5A36` | `#C7300F` | Generate, focus glow, active key, circled frames |
| `--safe-ink` | Text on primary | `#1C0B05` | `#FFFDF7` | button label |
| `--paid` | **Paid scope (cyanotype)** | `#4F7CFF` | `#1F4FD8` | Paid key, Generate · ≈$0.05, toast, progress |
| `--paid-ink` | Text on paid | `#06102E` | `#FFFDF7` | button label |
| `--silver` | Studio / secondary action | `#D4CFC6` | `#1F1A15` (ink outline) | outlined secondary buttons |
| `--ok` | Succeeded / accepted | `#86BF8F` | `#2D6A3E` | fixer green |
| `--warn` | Queued / warning | `#E3A93A` | `#7F5200` | ochre |
| `--bad` | Failed / destructive | `#F2587F` | `#B0123F` | crimson-magenta + ✕/trash |
| focus | Focus ring | `#F3EADB` outline + `rgba(255,90,54,.55)` halo | `#1F1A15` outline + `rgba(199,48,15,.45)` halo | `:focus-visible` |

The sibling's light values are also printed in small type under each swatch on `dark.html`, and vice versa.

### Contrast (computed WCAG 2.x ratios, dark values)

| Pair | Ratio | Use |
|---|---|---|
| `#F3EADB` on `#1B1714` | 14.93 | text on panel |
| `#F3EADB` on `#0E0C0B` | 16.36 | text on floor |
| `#BDB2A2` on `#1B1714` | 8.53 | muted on panel |
| `#BDB2A2` on `#241E1A` | 7.88 | muted on raised key |
| `#9A8F81` on `#1B1714` | 5.61 | faint on panel |
| `#9A8F81` on `#070606` | 6.38 | faint on matte |
| `#FF5A36` on `#1B1714` | 5.74 | accent text |
| `#FF5A36` on `#070606` | 6.52 | edge codes on matte |
| `#1C0B05` on `#FF5A36` | 6.16 | primary button label |
| `#06102E` on `#4F7CFF` | 5.05 | paid button label |
| `#4F7CFF` on `#1B1714` | 4.80 | paid text/glyph (chips use `#7F9FFF`: 7.04) |
| `#86BF8F` on `#1B1714` | 8.36 | ok |
| `#E3A93A` on `#1B1714` | 8.48 | warn / queued |
| `#F2587F` on `#1B1714` | 5.49 | danger |
| `#1D0610` on `#F2587F` | 5.97 | solid danger button label |
| `#8A7D6F` on `#1B1714` / `#0E0C0B` | 4.45 / 4.87 | UI borders (≥ 3:1 required) |

All text pairs ≥ 4.5:1; UI borders ≥ 3:1. Ratios were calculated with a script, not with an external audit tool.

### Typography
* **Labels:** Barlow Condensed 600–700, uppercase, +0.12–0.16 em, 12–14 px; stack `"Barlow Condensed","Arial Narrow","Roboto Condensed","Helvetica Neue",Arial,sans-serif`.
* **Data & prompt:** IBM Plex Mono 400–600, tabular numerals, 11–15 px (prompt textarea 15 px); stack `"IBM Plex Mono",ui-monospace,"SF Mono",Menlo,Consolas,monospace`.
* **Body:** IBM Plex Sans 400/500, 15 px; stack `"IBM Plex Sans","Public Sans",system-ui,…`.
* **Scale:** 11 (edge codes only) · 12 (captions) · 13–14 (controls) · 15 (body, prompt) · 19–24 (panel titles) · 30 (section titles) · 52+ (display).
* Numerals: `font-variant-numeric: tabular-nums` for all gauges and readouts.
* The pages were rendered with the system fallbacks (the named OFL fonts are not loaded, per brief); metrics of the real fonts will differ slightly.

### Layout & density
* **Create:** 3 columns `320 px slate │ fluid easel + exposure bar + film strip │ 300 px meters + Kira dock`; collapses to 2 columns ≤ 1120 px frame width and to one column ≤ 720 px (easel first, slate, meters).
* **Studio:** `250 px rolls │ fluid board │ 320 px proof-sheet notes`; board frames are 3-up on 35 mm strips.
* **Spacing:** 4 / 8 / 12 / 14 / 18 px. **Radii:** 2–3 px. **Borders:** 1 px, with **double-rule** (1 px + inset 1 px) on slate, easel, drawers and dialogs; notched top-right corners on main panels.
* **Elevation:** none — depth is matte vs panel. Keys sit 2 px proud and press in when active.
* **Motion:** safelight underline on the active key, blinking status dot, spinner, lamp flicker, blinking stream cursor; all disabled by `prefers-reduced-motion`. Film grain (SVG noise, ≈ 4.5 % opacity) is also disabled for `prefers-reduced-motion` and `prefers-contrast: more`.

### Component treatments
* **Buttons:** primary = solid safelight with 1 px glow; studio = outlined silver; paid = solid cyanotype; ghost = text; danger = crimson outline with trash icon (solid for the confirm); disabled = dashed outline. Labels in condensed caps.
* **Inputs:** near-black fill, 1 px `--rule-strong` border, 2 px radius; safelight border on focus plus halo. Dropzone = dashed with hatched fill.
* **Navigation:** scope and view are **engraved toggle keys** in a double-ruled tray; active key presses in and gets a glowing underline (safelight; cyanotype for Paid) and a lit pip.
* **Cards / panels:** slate (clapperboard header + Roll/Frame/Take meta), easel, film-strip rows with CSS sprocket holes, frame numbers `001…`.
* **Status:** outlined condensed-caps tags with icon + word; stamps are rotated outline type (`ACCEPTED ✓`, `PROOF`, `DRAFT` dashed, `FAILED ✕`).

### Voice & tone
Principles: literal labels; metaphor only in captions/metadata; calm, precise, one next step; terse and warm-free on errors and destructive actions.

1. Success: “Frame 014 accepted.”
2. Info: “Ask Kira about Kiyora. Bring a prompt, a failed job, or a rough idea.”
3. Error: “Walk cycle failed: out of VRAM. Free memory, then retry at 480p.”
4. Warning: “VRAM 92 % — the next job may run out of memory. Free memory?”
5. Paid: “Paid run: ≈$0.05 from your pool ($4.12 left).”
6. Destructive: “Delete ‘Steel warrior’? 5 items and 9 takes will be removed from disk.” — [Cancel] [Delete project]

### Accessibility notes
Landmarks (`header`, `main`, `nav`, `footer`), one `h1`, `aria-label` on every icon-only button, `role=progressbar` / `meter` with values, `role=alertdialog` for the delete confirm, `role=status` on pills and toasts. State is always icon + text. Strong `:focus-visible` (2 px cream outline + orange halo). Rotated stamps keep readable 15–17 px text. Film grain and all motion are off for reduced motion. Not tested with a screen reader.

### Mobile behaviour
Frame becomes one column: easel → exposure bar → film strip (horizontal scroll inside the strip) → slate (collapsible) → meters. Primary Generate is full-width; a 4-item bottom tab bar (Create, Studio, Kira, Settings) replaces the header icons; the Studio inspector becomes a bottom sheet over a 2-up board. The whole page was checked at 390 px with no horizontal overflow.

### Implementation cost vs the current app
* `static/app.css`: **M** — new tokens, radii, plus new classes for easel, strip, slate, stamps, gauges. Most of the existing selectors stay.
* `templates/index.html`: **M** — wrap the result as an easel, move History under it, restructure Metrics into a right column, add the clapperboard header to the composer.
* `static/studio.js`: **M** — roll numbers on tiles, frame numbering and stamp markup on items/takes; rows-of-frames board.
* Fonts: three self-hosted OFL families (≈ 150 KB). **Overall: M.**

### Risks
* Decorative film ornament can read as costume if overused; kept to strips, crop marks, stamps and captions.
* Condensed uppercase at 12 px is dense; fallback `Arial Narrow` renders wider than Barlow Condensed.
* Orange accent next to amber warn/queued needs the icons and words (they are always present).
* Film grain and glows add paint cost on low-end GPUs — easy to drop.

---

## 2. Light — “Contact Sheet”

### Concept & rationale
The paper proof desk. Navigation is a **tabbed index-card strip**; Create is a **two-page spread** — left page a **job ticket** (typewriter labels, ruled prompt field, perforated stub holding Generate), right page the result as a **taped, mounted print** with a handwritten-style caption; History is a numbered **contact-sheet grid (3 × N)**; Metrics is a printed **run report** table. Studio's board *is* a contact sheet — a strict grid of numbered frames with grease-pencil marks (accepted = circled, failed = crossed, selected = bracketed). It differs from Safelight in composition (spread + band vs three-column easel), density (roomier), shape (hairline ink rules, no glow) and type (serif-led).

### Personality & keywords
Paper · editorial · hand-marked · orderly · unhurried · considered.

### Wordmark / logo direction
* **Mark:** the same frame-and-notch **K** lineage, drawn in ink (2.6 px frame, 3 px K) with a **red grease-pencil circle** around the upper arm tip instead of Safelight's bulb dot.
* **Wordmark:** `Kiyora` in Newsreader 600 (sentence case), tight tracking −0.02 em, with a **hand-drawn underline stroke** in grease-pencil red (a single wobbly SVG path) 6–7 px below the baseline.
* **Clearspace:** the height of the K's stem ÷ 4 on all sides, plus room for the underline. **Minimum size:** mark 16 px, wordmark 20 px tall (the underline is dropped below 20 px).
* **Mono / on-colour:** one-ink version (circle and underline become ink) and a reversed paper-on-ink version are shown; no red is needed for a valid logo.
* **App icon:** ink mark on card paper with a 1 px ink border, 3 px radius.
* In Paid scope the circle in the header mark switches to cyanotype.

### Kira identity
* **Symbol:** a **pencil-drawn open circle with a small spark/tick**, like an editor's marginal note — open and hand-drawn where the product mark is closed and ruled.
* **States:** *idle* = still circle with tick; *thinking* = the circle is drawn stroke by stroke (`stroke-dashoffset` animation; fully drawn with reduced motion); *annotating* = circle plus a flashing tick (static with reduced motion).
* **Voice:** same as Safelight; Kira's replies are set in the serif with a red margin rule, which is what makes them feel like margin notes.
* **Versus the product mark:** product mark is a frame; Kira is a gesture.

### Colour tokens (both themes)
The table in the Dark section lists every token with both values (dark hex / light hex). Light-specific notes:
* Primary is `#C7300F` (not `#FF5A36`) because the lighter orange fails AA as text on paper.
* The secondary/studio button is an ink outline instead of silver.
* Notes (warn/danger) use tinted paper backgrounds `#FBF0D4` / `#FBE3E9` with dark text `#4A3000` / `#5C0A21`.

### Contrast (computed WCAG 2.x ratios, light values)

| Pair | Ratio | Use |
|---|---|---|
| `#1F1A15` on `#FBF7EE` | 16.14 | ink on card |
| `#1F1A15` on `#F3EDE0` | 14.79 | ink on desk |
| `#574E43` on `#FBF7EE` | 7.62 | muted on card |
| `#574E43` on `#EAE2D1` | 6.33 | muted on tab/rail |
| `#675E52` on `#FBF7EE` / `#F3EDE0` / `#EAE2D1` | 5.95 / 5.46 / 4.94 | faint |
| `#C7300F` on `#FBF7EE` / `#F3EDE0` | 5.09 / 4.67 | accent text |
| `#FFFDF7` on `#C7300F` | 5.35 | primary button label |
| `#FFFDF7` on `#1F4FD8` | 6.52 | paid button label |
| `#1F4FD8` on `#FBF7EE` | 6.20 | paid text |
| `#2D6A3E` / `#7F5200` / `#B0123F` on `#FFFDF7` | 6.37 / 6.64 / 6.87 | ok / warn / danger text |
| `#FFFDF7` on `#B0123F` | 6.87 | solid danger button label |
| `#4A3000` on `#FBF0D4` · `#5C0A21` on `#FBE3E9` | 10.80 · 11.36 | warn / danger notes |
| `#8C8170` on `#FBF7EE` / `#F3EDE0` | 3.58 / 3.28 | UI borders (≥ 3:1) |

Ratios were calculated with a script, not with an external audit tool.

### Typography
* **Headings, captions, Kira replies:** Newsreader 400–700 (Source Serif 4 is the alternative), italic for hand-written captions; stack `"Newsreader","Source Serif 4","Iowan Old Style",Georgia,serif`.
* **Controls:** Public Sans (Inter alternative) 400–700, 13–15 px.
* **Tickets & data:** Courier Prime (IBM Plex Mono alternative) 400/700, tabular lining numerals; prompt textarea 15 px on a 24 px ruled line.
* **Scale:** 11 mono micro · 12–13 labels/captions · 14–15 UI · 17 hand caption · 20–24 section/panel titles · 32–34 project/section titles · 52–116 display.
* The pages were rendered with system fallbacks (Georgia / Menlo / system-ui on this machine).

### Layout & density
* **Create:** `ticket (≤ 400 px) │ print (fluid)` spread, then a 3-column band `contact sheet │ run report │ Kira margin notes`; ≤ 1100 px the band is 2 + 1, ≤ 720 px everything is one column with the print first.
* **Studio:** `250 px roll index │ fluid contact-sheet board │ 320 px margin notes`; the board is a strict 3-column grid with 1 px cell rules.
* **Spacing:** 4 / 8 / 12 / 16 / 22 px. **Radii:** 0–3 px. **Borders:** 1 px hairline ink; one 1.5–2 px rule per surface. **Paper:** 24 px grid at 5 % ink, no images.
* **Elevation:** shadows only for taped prints and pins; the delete dialog uses a hard offset shadow, not a blur.
* **Motion:** blinking status dot, spinner, circle-drawing for Kira thinking, blinking stream cursor; all off under reduced motion.

### Component treatments
* **Buttons:** primary solid grease-pencil red with serif label on the big Generate; secondary ink outline; paid solid cyanotype; ghost underlined; danger crimson outline + trash icon.
* **Inputs:** white fill, 1 px strong rule, mono ruled textarea; `[+]` / `[–]` bracket disclosure markers.
* **Navigation:** index-card tabs (active tab lifts over the rule with a red top tick); scope = typed checkboxes `[×] Local  [ ] Paid` (cyanotype for Paid).
* **Cards:** job ticket, taped print (tape strips, soft shadow), roll index rows with `R03` numbers.
* **Status & marks:** tags with icon + word; accepted = hand-drawn red circle around the frame number **plus** a green `✓ Accepted` tag; failed = crimson ✕ over the frame **plus** `✕ Failed`; running = dashed circle + spinner; selected = red brackets; queued = ochre clock tag.

### Voice & tone
Same principles as Safelight, slightly more editorial in captions (“Front view — the one to keep.”).

1. Success: “Frame 014 accepted.”
2. Info: “No print mounted yet. Fill in the ticket and press Generate.”
3. Error: “Walk cycle failed: out of VRAM.” + [Retry]
4. Warning: “VRAM 92 % — the next job may run out of memory. Free memory?”
5. Paid: “Paid run: ≈$0.05 from your pool ($4.12 left).”
6. Destructive: “Delete ‘Steel warrior’? 5 items and 9 takes will be removed from disk.” — [Cancel] [Delete project]

### Accessibility notes
Same landmarks and labelling as Safelight; the History and board use `role=list` / `figure`. Marks are never the only signal (every circled/crossed frame has a status tag). Faint text is ≥ 4.9:1 on every surface it appears on. Hand-written captions are an italic serif at ≥ 16 px — not a script font — to stay legible. Ruled textarea lines are 16 % ink so they do not interfere with text. Not tested with a screen reader.

### Mobile behaviour
Print first (taped, 300 px max height), caption, progress, a 3-up contact strip, the ticket in a collapsible fold, then a full-width Generate; a 4-item bottom bar replaces icon buttons; index-card tabs stay at the top. Studio shows a 2-up contact sheet with the inspector as a bottom sheet. The whole page was checked at 390 px with no horizontal overflow.

### Implementation cost vs the current app
* `static/app.css`: **M–L** — new tokens and a larger structural rewrite (spread, band, report table, tabs, tape/print, pencil marks).
* `templates/index.html`: **L** — result moves to the right page, composer becomes a ticket, History becomes a grid, Metrics becomes a table, header becomes tabs.
* `static/studio.js`: **M** — contact-sheet grid markup, numbering, pencil-mark classes, margin-notes inspector.
* Fonts: three self-hosted OFL families. **Overall: M–L** (more markup churn than Safelight).

### Risks
* The paper look can feel dated or “crafty” if the marks multiply; they are limited to numbers, a few tapes and state marks.
* Higher density of hairlines and mono type can look busy on 1× displays.
* Grease-pencil circles are CSS approximations (rotated ellipse with a gap) — they will not match the hand-drawn art on every browser.
* A light, serif-led UI is the bigger visual departure from the current app, so existing users will notice the change the most.

---

## Evaluation

**Safelight** is the stronger identity and the easier build: it keeps the current three-region app structure, so it is mostly a re-skin plus the strip and meter treatments, and the single warm accent against cyanotype for Paid is very clear. Its risks are density and ornament. **Contact Sheet** is the more distinctive layout and gives History and Metrics clearer jobs (a numbered grid and a report table), but it asks for more template and CSS restructuring. Together they show that the “Print Room” language holds up in both themes with the same logo lineage, accent family and Paid colour. Verified: the checker at 1440 / 768 / 390 px reports no horizontal overflow, no broken images or videos, no missing `alt`, no text under 11 px, no duplicate ids and no console errors; both pages were inspected as screenshots. Not verified: real OFL font rendering, screen-reader behaviour and cross-browser rendering beyond headless Chrome.
