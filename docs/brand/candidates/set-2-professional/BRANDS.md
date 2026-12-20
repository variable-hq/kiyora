# Set 2 · Sleek professional — “Ink & Signal”

Two candidates for Kiyora (assistant: Kira), same palette family and the same mark lineage, deliberately different compositions:

| Variant | Concept | Page |
|---|---|---|
| Dark | **Obsidian**, the instrument panel | [dark.html](dark.html) |
| Light | **Porcelain**, the quiet gallery | [light.html](light.html) |

## Set intent

A sleek, focused, professional redesign that reads as a pro colour-grading / editing suite or a fine instrument, not as enterprise SaaS and not as an “AI” purple gradient. Ink/graphite neutrals, pearl text, and **one** precise chartreuse *signal* (`#C8F135`) used the way a recording tag light is: a fill with ink text on top (primary action, progress, marks), a live-state dot, and (dark theme only) the focus ring. Semantic roles are separated by hue **and** by icon + label: brass = paid, orange = warning/queued, teal-green = ok, red = danger, ice-blue = running.

- **Preserved:** the product model (prompt → media, Local│Paid, Create│Studio, draft → lock → produce, Kira), every semantic role, the sample content.
- **Free to change (and changed):** palette, logo, wordmark, type, radii, density, header composition, Create/Studio layouts, Kira’s symbol and docking, status iconography.
- Both pages are single static files (inline CSS, no network, no scripts). Fonts are named first in system stacks; **they are not embedded**, so renders use the machine’s fallback (see Typography).
- Both pages carry the same candidate scaffold: brand sheet, Create, Studio, Kira, states sheet, mobile, cost footer.

Verification status (checker `/tmp/brandshot/check.mjs` at 1440 / 768 / 390, run on the final files): no horizontal overflow, no broken images, all images have `alt`, no text under 11 px, one `h1`, landmarks present, no duplicate ids, 0 console/network errors. I inspected the PNGs of both pages at the three widths (long pages are captured up to 16 000 px, so the tail of the 390 px renders was reviewed through the 1440 px phone mock instead). I did **not** test with a screen reader, real Geist/Instrument fonts, or real devices.

---

## 1. Obsidian (Dark)

**Concept name:** Obsidian · **Page:** [dark.html](dark.html)

### Rationale
Everything steps back so the frame is the loudest thing on screen. A 44 px command header, a dense three-pane workspace, a “monitor” stage with a transport bar and a timecode-style metadata line, hairlines instead of shadows, tabular mono data. Lime appears only where something is live or primary.

### Personality & keywords
Precise · focused · calm · instrumented · unshowy. Voice: terse, exact, numbers first.

### Wordmark / logo direction
- **Mark:** a monolithic geometric **K** (vertical stem + one diagonal aperture) in pearl on a rounded-square ink tile (radius 25 %), with the lime **signal dot sitting inside the aperture** like a tally light. Drawn on a 32 × 32 grid: tile `rx 8`, K path `M9 8h4v6.4L19 8h5l-7.4 8L24 24h-5l-6-6.8V24H9z`, dot `r 2.1` at (23.2, 16).
- **Wordmark:** uppercase `KIYORA`, Geist/Inter Tight 600, tracking +0.22 em, 12 px in the header. Chosen over lowercase because it reads as an engraved panel label and holds up at 12 px; running text still says “Kiyora”.
- **Clearspace:** one dot-diameter × 4 (≈ ¼ of the tile) on all sides. **Minimum size:** mark 16 px (favicon shown at 32/16), lockup 20 px mark height.
- **Mono / on-colour:** pearl-on-ink (mark tile transparent, edge/K/dot all `currentColor`), ink-on-pearl, and ink-on-signal; the dot is never lime on lime.

### Kira identity
- **Symbol:** a thin ring with a lime dot (a standby / record light). CSS-drawn, 20–56 px.
- **States:** idle = still ring; thinking = the dot pulses (1.1 s); speaking = a dotted lime ring ticks around the ring (3 s).
- **Voice:** a Creative Director who knows the machinery: answer first, 1–3 short paragraphs, one recommendation, exact next step.
- **Vs the product mark:** the product is the K (an object); Kira is the ring-and-dot (a light). They never share a shape, so the assistant is never mistaken for the app.

### Colour tokens (both themes)

| Token | Role | Dark hex (Obsidian) | Light hex (Porcelain) | Usage |
|---|---|---|---|---|
| `--bg` | page / stage well | `#0A0B0D` | `#F2F1EC` | app background |
| `--panel` | panes, chrome | `#101216` | `#FAF9F6` | panes / header rows |
| `--raised` / `--card` | raised surfaces | `#15181D` | `#FFFFFF` | buttons, cards, inputs (light: lightbox, prompt bar) |
| `--inset` / `--sunk` | wells, tracks | `#0D0F12` | `#ECEAE3` | monitor well, segmented tracks |
| `--line` | hairline | `#232830` | `#E2E0D8` | dividers (decorative) |
| `--ctl` | control edge | `#646B78` | `#80838A` | input/segment borders (≥ 3:1) |
| `--text` | primary text | `#ECEDE8` | `#15171B` | body |
| `--muted` | secondary text | `#A2A8B2` | `#555A63` | descriptions |
| `--faint` | meta / labels | `#858B96` | `#62666F` | mono micro-labels |
| `--signal` | the one accent | `#C8F135` | `#C8F135` | primary fill, progress, focus (dark), live marks; ink text on top |
| `--lime-text` | lime as text/stroke on light | (use `--signal`) | `#4A6400` | light only: chips, K-dot edge, bead edge |
| `--paid` | paid scope (brass) | `#D9A441` | `#D9A441` fill / `#7A5206` text | Paid segment, balance chip, paid Generate |
| `--ok` | ready / succeeded | `#2FD1A6` | `#0A7058` | ok chips, pill |
| `--warn` | warning / queued | `#FF8F3F` | `#B4480A` | triangle icon; queued = dashed outline + clock |
| `--danger` | failed / delete | `#FF5D5D` | `#C0262D` | failed chips, delete |
| `--run` | running | `#7CC6F2` | `#1A6FA3` | spinner icon, meters |

### Contrast (WCAG 2.x, computed from the hex values above)

| Pair | Ratio | Passes |
|---|---|---|
| Dark: text `#ECEDE8` on `#0A0B0D` / `#15181D` | 16.7 / 15.1 | AA, AAA |
| Dark: muted `#A2A8B2` on `#101216` | 7.8 | AA, AAA |
| Dark: faint `#858B96` on `#15181D` / `#0D0F12` | 5.2 / 5.6 | AA |
| Dark: ink `#0A0B0D` on signal `#C8F135` | 15.1 | AA, AAA |
| Dark: signal text on `#101216` | 14.4 | AA, AAA |
| Dark: ink `#1B1303` on brass `#D9A441` | 8.2 | AA, AAA |
| Dark: ok / warn / danger / running on `#101216` | 9.6 / 8.3 / 6.2 / 10.0 | AA |
| Dark: control border `#646B78` on `#101216` / `#0D0F12` | 3.5 / 3.6 | ≥ 3:1 UI |
| Light: ink `#15171B` on `#F2F1EC` / `#FFFFFF` | 15.9 / 17.9 | AA, AAA |
| Light: muted `#555A63` on `#F2F1EC` | 6.1 | AA |
| Light: faint `#62666F` on `#F2F1EC` / `#FFFFFF` / `#ECEAE3` | 5.1 / 5.8 / 4.8 | AA |
| Light: ink on signal `#C8F135` | 13.8 | AA, AAA |
| Light: signal `#C8F135` as text on `#FFFFFF` | **1.3** | **fails, so never used as text** |
| Light: deep lime `#4A6400` on `#FFFFFF` / `#EDF7C4` | 6.7 / 6.0 | AA |
| Light: ink `#1B1303` on brass | 8.2 | AA, AAA |
| Light: paid text `#7A5206` on `#FAEFD6` | 6.1 | AA |
| Light: ok `#0A7058` on `#DCF2EA` / `#FFFFFF` | 5.2 / 6.1 | AA |
| Light: warn `#B4480A` on `#FCE8DA` / `#FFFFFF` | 4.6 / 5.4 | AA |
| Light: danger `#C0262D` on `#FBE2E2` | 4.8 | AA |
| Light: running `#1A6FA3` on `#DFEEF8` | 4.6 | AA |
| Light: control border `#80838A` on `#FFFFFF` / `#F2F1EC` | 3.8 / 3.4 | ≥ 3:1 UI |

Hairline `--line` colours are decorative only; every border that identifies a control uses `--ctl`.

### Typography
- **UI:** Geist, fallback Inter Tight → Inter → `ui-sans-serif, system-ui`. **Data:** Geist Mono, fallback JetBrains Mono → `ui-monospace`. Both OFL; to be self-hosted later. In the checked renders, the system fallback was used.
- **Scale:** 11 mono micro-labels · 12 secondary · **13 base** · 15 dialog title · 18 board title · 20 section · 34 hero. Weights 400 / 500 / 600. `font-feature-settings: "tnum"` and mono for all numbers, seeds and timecodes.

### Layout & density
- 4 px spacing grid; 28 px controls (24 px small, 36 px primary); 44 px header; panes 288 / fluid / 320 px (Studio rail 240 px).
- Radii 4 px (controls) and 6 px (panes, cards); 1 px hairlines; no drop shadows inside panes, only a 1 px inner highlight on raised surfaces and one quiet vignette on the monitor.
- Motion: 1.1 s dot pulse, 1.2 s progress sweep, 3 s ring tick; all disabled under `prefers-reduced-motion`.

### Component treatments
- **Buttons:** primary = signal fill + ink text; studio/secondary = raised with signal border and signal text; paid = brass fill + ink; ghost; danger (outline; solid in confirm); icon buttons 28 px; disabled = inset fill + faint text (no opacity trick).
- **Inputs:** inset fill, `--ctl` border, mono uppercase 11 px labels; dropzone dashed.
- **Cards / tiles:** raised, hairline, inner highlight; Studio items carry a mono scene number (`S01`) top-left and a **corner state flag** top-right (anchor, accepted, generating n/16, queued dashed).
- **Status:** chip = icon + word (ok circle-check, spinner, clock + dashed outline, X-circle, coin, triangle, lock). Header pill has five states with icons.
- **Navigation:** Local│Paid and Create│Studio are tight segmented controls (the active view gets a small signal square); right panel uses underlined tabs; ⌘K command row includes “Ask Kira”.

### Voice & tone
Principles: numbers first, one recommendation, no exclamation marks, never blame the user.
1. Ready: “Ready. SDXL (Fast) is loaded.”
2. Progress: “Three-quarter is sampling, 8 / 16, about 24 s left.”
3. Error: “Walk cycle failed: out of VRAM during decode. Retry at 480p?”
4. Warning: “VRAM 92 % — the next job may run out of memory. Free memory?”
5. Paid: “Paid run: ≈$0.05 from your pool ($4.12 left).”
6. Destructive: “Delete ‘Steel warrior’? 5 items and 9 takes will be removed from disk.”

### Accessibility notes
- Status is always icon + label (queued is also dashed, accepted/anchor are also flags with text).
- `:focus-visible` is a 2 px signal outline with offset; icon-only buttons have `aria-label`; progress bars use `role="progressbar"` with values; toasts and the warning banner use `role="status"`/`alert`.
- Text minimum 12 px except 11 px mono micro-labels. Reduced-motion removes all animation.
- Risk: 28 px controls are below the 44 px touch guideline on touch devices (mobile mock uses the same controls; a touch pass is needed).

### Mobile behaviour
Frames use container queries: ≤ 1060 px the right pane drops beneath and the Kira dock becomes an inline card; ≤ 700 px the layout is a single column with the monitor first, the command field hidden and Docs/pill labels collapsed; ≤ 520 px the wordmark and Settings hide. The phone mock shows monitor → transport → prompt/chips → Generate with a bottom tab bar, and Studio as a two-up board with an inspector bottom sheet. Verified: no horizontal scroll at 390 px.

### Implementation cost vs the current app
- `static/app.css` (**S–M**): new tokens/radii/type, new mark and Kira CSS; existing variables (`--accent`, `--panel`, `--border`) map directly.
- `templates/index.html` + `static/app.js` (**L**): Create becomes a 3-pane grid with a transport bar and a status bar; header gains the ⌘K field and moves Kira to an overlay toggle; Metrics folds into the right-hand tabs and status bar.
- `static/studio.js` (**M**): tree-style rail, scene numbers and corner flags on items, property-list inspector with a sticky action.
- Overall effort: **L**.

### Risks
Density and 13 px type may be tight on small laptops; the three-pane layout needs a deliberate narrow-width fallback (shown, but not user-tested); lime is also the focus colour on dark, so keyboard users see lime on lime-filled buttons (the focus offset keeps it visible, but this should be reviewed); the ⌘K field implies a command palette that does not exist today.

### Evaluation
Obsidian is the most “tool-like” direction: the strongest identity for power use and the best fit for a studio that is mostly about watching one result at a time. Its cost is the largest of the two (new layout, not just a reskin), and its density is the main risk for accessibility.

---

## 2. Porcelain (Light)

**Concept name:** Porcelain · **Page:** [light.html](light.html)

### Rationale
A well-lit room: the result hangs in a large lightbox at the centre, history is a filmstrip directly beneath, and the prompt is one conversational bar (≈ 760 px) with the Generate button attached and Kira woven in as an inline bubble and an “Enhance” bead. Metrics stay out of the way in a status footer with a popover. Studio swaps the rail for project tabs, a spacious board of captioned cards and a slide-over inspector.

### Personality & keywords
Calm · curated · airy · precise · warm-neutral. Voice: warmer and slightly more editorial than Obsidian, same facts.

### Wordmark / logo direction
- **Mark:** the same K/aperture lineage softened: a white **porcelain tile** (radius ≈ 30 %, 1 px warm edge) with an ink **stroked** stem and chevron aperture (3.2 px round caps on 32 grid) and the lime dot in the aperture with a deep-lime hairline so it holds on white (`r 2.4` at (23, 16)).
- **Wordmark:** lowercase `kiyora` in Instrument Serif italic (fallback Iowan Old Style / Georgia), 30 px in the header. Signage-like and warm where Obsidian is an engraved label.
- **Clearspace:** ¼ of the tile on all sides. **Minimum size:** mark 16 px, lockup 24 px mark.
- **Mono / on-colour:** ink on porcelain, pearl on ink, ink on signal (dot becomes a solid knock-out in mono).

### Kira identity
- **Symbol:** a **pearl bead** (radial white-to-warm-grey sphere, 1 px edge, soft shadow) with a lime centre ringed by deep lime.
- **States:** idle = still bead; thinking = the lime centre pulses; speaking = a dotted deep-lime ring turns around the bead.
- **Voice:** same Creative Director; chat bubbles use ink (user) and porcelain (Kira).
- **Vs the product mark:** the K is a flat tile with strokes; Kira is a dimensional bead, so it is an “object you talk to”, not a logo variant.

### Colour tokens (both themes)
Same table as Obsidian above (columns are dark / light). Porcelain-specific additions: `--lime-tint #EDF7C4`, `--paid-tint #FAEFD6`, `--ok-tint #DCF2EA`, `--warn-tint #FCE8DA`, `--danger-tint #FBE2E2`, `--run-tint #DFEEF8`, `--signal-edge #A6C71C` (outline for lime fills on white).

### Contrast
See the combined table above. Porcelain specifics: lime is **only** ever a fill (with ink text), a dot, or an outline; as text it is replaced by deep lime `#4A6400` (6.7:1 on white); brass text uses `#7A5206`; semantic chips use the deepened colours on their tints (4.6–5.2:1).

### Typography
- **Display:** Instrument Serif (italic) for headings, item names and big numerals only; fallback Iowan Old Style → Palatino → Georgia.
- **UI:** Instrument Sans, fallback Inter → `system-ui`. **Data:** Geist Mono. All OFL; not embedded, so renders use system fallbacks.
- **Scale:** 11 mono micro · 12 meta · **14 base** · 16 controls · 26 dialog title · 40 section · 54 hero. Weights 400 / 500 / 600.

### Layout & density
- 8 px grid; 36 px controls (48 px primary Generate); medium density with generous gutters; content column ≤ 1120 px, prompt bar ≤ 760 px.
- Radii 10 px (controls) / 14 px (cards) / 20–24 px (lightbox, prompt bar, dialogs); chips and Kira are full pills/circles.
- Three very low-contrast shadow levels (`--sh1…3`); hairlines only inside cards.
- Motion identical in kind to Obsidian (pulse, sweep, tick) and disabled under reduced motion.

### Component treatments
- **Buttons:** primary = signal fill, ink text, 1 px lime-edge; studio = ink fill with a lime dot; paid = brass fill + ink; ghost; danger; round 36 px icon buttons.
- **Inputs:** white, `--ctl` border, 10 px radius; the prompt textarea is borderless inside the bar.
- **Cards:** white, soft shadow; Studio cards show a large image, a number tag, a state chip (icon + word) top-right, and a serif caption.
- **Status:** same icon + word set as Obsidian; queued = dashed outline + clock; warning banner uses tinted orange with the triangle.
- **Navigation:** two-row header (utility row: scope, status, Kira, Docs, Settings; main row: wordmark + large Create│Studio switch); Studio project tabs are horizontal; the inspector is a right slide-over with a sticky Generate.

### Voice & tone
Same rules as Obsidian, slightly softer phrasing:
1. “The lightbox is empty. Write a prompt below, then Generate.”
2. “Three-quarter is sampling, 8 / 16, about 24 s left.”
3. “Walk cycle failed: out of VRAM. Retry at 480p?”
4. “VRAM 92 % — the next job may run out of memory. Free memory?”
5. “Paid run: ≈$0.05 from your pool ($4.12 left).”
6. “Delete ‘Steel warrior’? 5 items and 9 takes will be removed from disk.”

### Accessibility notes
- Focus ring is a 2 px **ink** outline (lime would not meet 3:1 on white). Status = icon + word everywhere; icon buttons labelled; progress bars carry `aria-valuenow`.
- Larger targets (36 px controls, 48 px Generate) than Obsidian; text min 12 px (11 px mono micro-labels).
- The history filmstrip is a scrollable region with `tabindex="0"` and a label.
- Risk: the slide-over inspector is shown statically; real focus trapping/return was not designed or tested.

### Mobile behaviour
≤ 1240 px the Metrics popover becomes an inline card and the inspector stacks under the board; ≤ 900 px the header’s right cluster collapses; ≤ 700 px the lightbox gets padding so chips never overlap the media, the prompt bar controls stack, cards go two-up; ≤ 520 px single column. The phone mock shows the lightbox, a swipeable filmstrip and a bottom-docked prompt sheet, and Studio with project chips, a two-up board and a bottom inspector sheet. Verified: no horizontal scroll at 390 px.

### Implementation cost vs the current app
- `static/app.css` (**M**): new tokens, shadows, radii, serif display, new mark and Kira bead.
- `templates/index.html` + `static/app.js` (**L**): re-order Create (lightbox → filmstrip → prompt bar), split the header into two rows, fold Metrics into a footer popover, fold Kira’s Enhance into the prompt bar.
- `static/studio.js` (**L**): replace the rail with project tabs, enlarge cards, make the inspector a slide-over (needs open/close state and focus management).
- Overall effort: **L**.

### Risks
The prompt bar carries about ten controls and could feel heavy; Instrument Serif italic needs self-hosting and a fallback check; lime-on-white relies on edges and deep-lime text, so it must never be reused as a text colour; the slide-over and popover need real keyboard/focus handling.

### Evaluation
Porcelain is the more approachable and more “portfolio-grade” direction: pleasant for browsing and showing results, with larger targets and softer density. It trades some power-user speed for clarity, and it carries as much implementation work as Obsidian. Together the two prove the system holds across themes: same mark lineage, same signal logic, same semantic hues.
