# Set 1 — Current palette, new expression

Two candidates for the Kiyora brand that **keep the app's colour scheme and semantic roles** and change everything else.

| Candidate | Theme | Concept | Page |
|---|---|---|---|
| **Afterglow** | Dark | Cinematic, media-first "screening room" | [dark.html](dark.html) |
| **Daybreak** | Light | Editorial, calm "contact-sheet desk" | [light.html](light.html) |

Both pages are self-contained static HTML (inline CSS, one tiny optional script that previews the Paid scope toggle). They draw media as placeholders (no sample images are committed), name the product **Kiyora** and the assistant **Kira**, and show the same demo content (Steel warrior project, SDXL (Fast) job, Kira exchange, Paid specimen, destructive and warning specimens).

## Set intent

Kiyora's palette is already recognisable and each colour carries a job. Set 1 asks: *what if the expression changes but nobody has to relearn the colours?*

**Preserved (identical in both candidates)**

- Mint `#6EE7B7` → cyan `#67E8F9`: primary / local action, the mark.
- Violet `#8B8CF8`: Studio, organisation, Kira.
- Gold `#FDE047` → `#EAB308` with ink `#241C02`: **Paid scope only** (scope switch, Generate, paid toast/progress/chips).
- ok `#34D399`, warn `#FBBF24`, danger `#FB7185`.
- Dark neutrals `#0A0E14 / #0D131C / #111823 / #223044 / #1A2534`, text `#E7EEF7`, muted `#8A9BB0`, faint `#5F7188`.
- The light theme uses the **same hues and roles**; bright originals remain for fills, gradients and marks, and darker derived "ink" tones carry text and thin strokes.

**Free to change (and changed)**: layout, navigation model, typography, density, radii, elevation, component treatment, brand mark, Kira's mark, motion.

**Derived tokens that are not in the current app** (added so text and control borders pass WCAG; each is marked *derived* below): `--border-strong`, `--faint-text` (dark), `--mint-ink / --violet-ink / --danger-ink` (dark fill-ink for text on bright fills), and every light-theme ink, tint and neutral.

## Placeholders and assumptions (please read)

- **Fonts are not bundled.** Pages name the intended OFL typeface first and fall back to system fonts; screenshots and checks were made with whatever fallback this machine resolved, not necessarily Manrope / Fraunces / Inter.
- **"Library" tab (Daybreak)** is a proposed label for the History / See-all gallery; the current app has no such page. Create and Studio are the only views the mock treats as real.
- Demo content is slightly extended: the Three-quarter board item shows "3 takes" with one succeeded, one failed (out of VRAM) and one generating, so the inspector can show every take action in one place. The brief said "1 take".
- The Create view shows only one recipe (the named one) because the brief lists only one.
- Controls are static mocks; only the Local │ Paid toggle in each Create frame (when JS is on) and native `<details>` / form controls respond.

---

## 1 · Afterglow — dark ([dark.html](dark.html))

### Concept and rationale
*A screening room for your prompts.* The media result owns the room: a large centred stage (about 65 % of the width) with an ambient, blurred echo of the image behind it. Controls recede into a slim vertical icon rail, a floating "prompt dock" and glass sheets, and light is spent only at moments of action (Generate, the active rail item, a focused dock, running progress, gold when Paid). The generating image is shown as a "developing" reveal with a scan line, so the waiting state is part of the cinema.

### Personality and keywords
Cinematic · luminous · media-first · calm · clear (清ら). Warm, rounded and confident; never noisy.

### Wordmark and logo direction
- **Mark — "aperture-diamond".** A softly rounded diamond (the current diamond's lineage, filled with the mint → cyan gradient) with a **water-drop counterform cut out** of it and a small lens-like highlight inside the drop: clear water seen through a lens. Built on a 32-unit grid: diamond vertices at 3/29, 3 units of rounded stroke on the corners, drop 12.8 wide centred 2 units below the centre, lens a 6-wide drop inside it.
- **Wordmark.** "Kiyora" in Manrope 800, tracking −0.035 em, title case for product use; an all-lowercase "kiyora" variant is shown for compact brand moments.
- **Clearspace.** One drop width (¼ of the mark's height) on all sides.
- **Minimum size.** Mark 12 px (favicon 16 px tile); wordmark 14 px cap height.
- **Mono / on-colour.** A single-colour version uses `currentColor` (light on dark; ink `#04130D` on mint; ink `#241C02` on gold when the mark appears on a Paid surface). The app icon is the gradient mark on a deep radial tile with a 22.5 % radius.

### Kira identity
- **Symbol.** A small luminous orb: radial gradient from a white-mint highlight through mint to violet, a droplet-shaped specular highlight and a soft violet ring outside it.
- **States.** Idle = still ring. Thinking = the ring breathes (scale and opacity, 2.2 s) and the orb brightens slightly; streaming adds three blinking dots and a "streaming" badge; Stop appears as a red-ink round button. All motion stops under `prefers-reduced-motion`.
- **Voice.** A Creative Director who knows the machinery: warm and idea-forward for prompts, precise for operations; answer first, 1–3 short paragraphs, one recommendation, the exact next step.
- **Versus the product mark.** The product mark is angular and mint/cyan; Kira is round, violet-led, and glows. They never share a container.

### Colour tokens (both themes)
Afterglow uses the dark column. The light column is Daybreak's value for the same role.

| Token | Role | Dark hex (this page) | Light hex (Daybreak) | Usage |
|---|---|---|---|---|
| `--bg` | canvas | `#0A0E14` | `#F5F7FA` | page and stage base |
| `--bg-2` | rail / strip | `#0D131C` | `#EAEFF5` | rail, strip, wells |
| `--panel` | surface | `#111823` | `#FFFFFF` | cards, sheets |
| `--border` | decorative hairline | `#223044` | `#C9D4E0` | dividers only |
| `--border-soft` | quiet hairline | `#1A2534` | `#E1E8F0` | list separators |
| `--border-strong` *(derived)* | control edge | `#5C7088` | `#7D8EA4` | inputs, chips, dropzones (≥3:1) |
| `--text` | primary text | `#E7EEF7` | `#101A2A` | |
| `--muted` | secondary text | `#8A9BB0` | `#4A5B70` | |
| `--faint` | decor / disabled | `#5F7188` | — | not used for text |
| `--faint-text` *(derived)* | tertiary text | `#7488A0` | `#536479` | meta, labels |
| mint → cyan | primary / local | `#6EE7B7 → #67E8F9` | fills same; ink `#0B7753` / `#0B6D85` | Generate, active rail, Local |
| violet | Studio / Kira | `#8B8CF8` | fill same; ink `#4A4BC4` | Studio, Kira, Enhance |
| gold | Paid only | `#FDE047 → #EAB308`, ink `#241C02` | fills same; text ink `#7A5800` | Paid scope, paid Generate, paid toast |
| ok | success | `#34D399` | ink `#0A7048` | succeeded, accepted |
| warn | queued / warning | `#FBBF24` | ink `#8A5200` | VRAM warning |
| danger | failed / destructive | `#FB7185` | ink `#B0213D` | failed, delete |
| `--mint-ink` / `--violet-ink` / `--danger-ink` *(derived)* | text on bright fills | `#04130D` / `#0E0F3A` / `#2A0610` | same | button labels |

### Contrast (computed with the WCAG relative-luminance formula)

| Pair | Ratio | Verdict |
|---|---|---|
| text `#E7EEF7` on bg `#0A0E14` | 16.55 | AA/AAA |
| text on panel `#111823` | 15.25 | AA/AAA |
| muted `#8A9BB0` on panel | 6.27 | AA |
| faint-text `#7488A0` on panel | 4.90 | AA |
| faint (original) `#5F7188` on panel | 3.57 | **fails text**; decor/disabled only |
| mint on panel | 11.69 | AA |
| cyan link on panel | 12.29 | AA |
| violet on panel | 6.11 | AA |
| gold on panel | 13.51 | AA |
| ok / warn / danger on panel | 9.27 / 10.67 / 6.62 | AA |
| mint chip text on 12 % mint tint | 8.95 | AA |
| violet chip text on 14 % violet tint | 4.98 | AA |
| danger chip text on 13 % danger tint | 5.51 | AA |
| `#04130D` on mint / on cyan (Generate) | 12.48 / 13.12 | AA |
| `#0E0F3A` on violet (Studio button) | 6.28 | AA |
| `#241C02` on `#FDE047` / `#EAB308` (Paid) | 12.83 / 8.82 | AA |
| `#2A0610` on danger fill | 6.89 | AA |
| muted on glass (≈`#161F2C`) | 5.84 | AA |
| border-strong `#5C7088` vs panel | 3.50 | passes 3:1 for UI edges |
| border `#223044` vs panel | 1.34 | decorative only; never the sole affordance |

Not computed: text over arbitrary media behind glass (the glass is ≥80 % opaque; the figure above uses its flat colour).

### Typography
- **Typefaces.** Manrope (OFL, variable) for UI and display, with fallbacks `ui-rounded, "SF Pro Rounded", system-ui, sans-serif`; JetBrains Mono (OFL) for technical values, fallback `ui-monospace, Menlo, Consolas`.
- **Scale.** Display 28/800 (project title 26/800) · heading 18–20/700–800 · body 14–15/500 · chip & caption 12/700 · mono micro 11–12. The hero word uses up to 88 px.
- **Numerals.** Mono for seeds, steps, GB and times (tabular); Manrope for counts in the metrics ribbon set in mono 800.
- **Weights.** 500 body, 700 controls, 800 titles; tracking −0.02 em on headings.

### Layout and density
- **Grid.** 68 px icon rail │ stage column (≈65 %) │ 300–400 px side sheets. Studio: rail │ 250 px project drawer │ board │ floating 362 px inspector over the board's right edge.
- **Spacing.** 16 px base gutter, 8 px steps; generous. 38 px hit targets (32 px secondary).
- **Radii.** 24 stage / sheets, 18 cards / inputs, 12 small, 999 chips, the dock and the scope switch.
- **Borders and elevation.** Hairlines `#223044`; glass = translucent panel + blur 14–18 px + 1 px light edge over media; deep soft shadows only on floating surfaces; **glow only at moments of action**.
- **Motion.** 200 ms ease for disclosure; running dot blink 1.1 s; Kira ring 2.2 s; all disabled for reduced motion.

### Component treatments
- **Buttons.** Primary = mint→cyan gradient, dark ink, glow; Studio = solid violet with indigo ink; Paid = gold gradient with `#241C02`; ghost, secondary (strong hairline), danger (tinted), solid danger for the final destructive action, round icon buttons; disabled = 50 % opacity with a dashed edge.
- **Inputs.** Glassy 3 %-white fill, `#5C7088` edge, 14–18 px radius; chips inside the dock carry profile / recipe / reference / presets / LoRA; dropzone is a dashed chip (and a full tile in the States sheet).
- **Cards.** Solid panel, 18–20 px radius; item cards are media-first (2:3) with the label and state chip underneath; the selected card gets a violet edge and glow.
- **Status.** Pill chips with icon + text: ready (check), generating (blinking dot), queued (clock), succeeded (check), failed (x), paid (coin), warning (triangle), locked (lock).
- **Navigation.** Vertical icon rail with labels (Create / Studio / History / Metrics / Settings, Kira at the bottom); active item is a filled mint (or violet in Studio) chip; top strip holds the wordmark, Local │ Paid segmented switch, the single status pill and Docs.

### Voice and tone
Principles: answer first; warm about the work, exact about the machine; no exclamation marks, no blame.

1. Success — "Front view is ready. 38 s."
2. Idea — "Nice direction. Try a cooler key light, then lock it."
3. Error — "It ran out of VRAM during decode. Free memory, then retry at 480p."
4. Warning — "VRAM 92 % — the next job may run out of memory. Free memory?"
5. Paid — "Paid run: ≈$0.05 from your pool ($4.12 left)."
6. Destructive — "Delete 'Steel warrior'? 5 items and 9 takes will be removed from disk." [Cancel] [Delete project]

### Accessibility notes
- Landmarks (`header`, one `main`, `nav`, `footer`), one `h1`, alt text on meaningful images and `alt=""` on decorative echoes, `aria-label` on every icon-only button, `role="progressbar"` with values, `role="status"` / `alert` where appropriate.
- `:focus-visible` is a 2 px cyan outline (12.3:1 against the panel); the focused dock also glows mint.
- State is never colour-only (icons + words); Paid is also marked with a coin icon and a `≈$` label.
- Motion respects `prefers-reduced-motion`. No text below 11 px (checker: none); 11 px is used only for mono micro-labels.
- Known gap: the checker does not audit keyboard order; native controls were used so order follows the DOM, but it was not tested with a screen reader.

### Mobile behaviour
Frames use container queries. At ≤980 px the stage and sheets stack; at ≤820 px the rail becomes a bottom tab bar (Create / Studio / History / Metrics / Settings), the dock's chips wrap above a full-width Generate, history is a horizontal strip inside its own scroller, the Studio inspector becomes an in-flow sheet and the hero stacks under the locked-direction card. The page also contains two 390 px phone compositions (Create, and Studio with a 2-up board and a bottom inspector sheet). Verified at 1440 / 768 / 390 with the checker: no horizontal overflow.

### Implementation cost vs the current app
| Area | Change | Effort |
|---|---|---|
| `templates/index.html` | Top-bar nav → rail + strip; composer → dock; result stage and filmstrip regrouped; Kira dock | **L** |
| `static/app.css` | New layout, glass, radii and glow; palette variables unchanged | **L** |
| `static/studio.js` | Project drawer, hero "now showing", floating inspector sheet | **M** |
| Fonts / assets | Self-host Manrope (and optionally JetBrains Mono); new SVG mark and Kira orb | **S** |

### Risks
- `backdrop-filter` is costly on low-end GPUs and needs a solid fallback.
- The floating inspector covers the board's right edge; the mock reserves space for it, real boards must too.
- Strong dark-only glow does not translate directly to light; the sibling shows the translation.
- A full layout re-flow touches the most JS hooks of the three sets.

---

## 2 · Daybreak — light ([light.html](light.html))

### Concept and rationale
*A contact-sheet desk.* Paper-white surfaces, 1 px hairlines and an editorial serif let results be judged calmly: the result is mounted as a framed "print" with a caption (title, profile, seed, time); Studio is a masonry contact sheet where every frame has a caption underneath. There are no shadows; hierarchy comes from rules, type and flat tints. Colour is reserved for meaning, exactly as in the app: mint acts, violet organises, gold pays.

### Personality and keywords
Editorial · calm · precise · printed · clear (清ら). Quiet confidence; dense enough for work, comfortable to read.

### Wordmark and logo direction
- **Mark.** The same diamond lineage drawn as an **outlined ink facet**: a 2 px rounded-join diamond outline with a water-drop outline inside it and a short inner arc for the lens. It is a line glyph first and takes the mint → cyan gradient as an **optional fill** (white drop, mint-ink `#0B7753` outline) for the app icon and favicons.
- **Wordmark.** "Kiyora" in Fraunces 500, tracking −0.045 em; an italic lowercase "kiyora" variant for editorial moments.
- **Clearspace.** One drop width on all sides. **Minimum size.** Outline mark 16 px (use the filled version below 24 px); wordmark 16 px cap height.
- **Mono / on-colour.** `currentColor` ink on light, reversed (white) on `#101A2A`, and `#241C02` ink on gold for Paid surfaces.

### Kira identity
- **Symbol.** A small **outlined droplet with a spark**, drawn in violet ink `#4A4BC4` on a pale violet tint `#E9E9FD`, with a 1 px violet-ink circle and a quiet outer hairline ring (violet at 55 % opacity). No glow.
- **States.** Idle = static rings. Thinking = the outer ring breathes slowly (3 s). Streaming = three blinking violet dots plus a "streaming" chip. Stop = a danger-tinted square button.
- **Voice.** Same Creative Director; replies are set in the serif, user messages in the grotesk, so a conversation reads like margin notes between an editor and a maker.
- **Versus the product mark.** A diamond (angular, mint, ink outline) versus a droplet (round, violet, tinted); Kira lives in margins, notes and the right edge, never in the header wordmark.

### Colour tokens (both themes)
Daybreak uses the light column. The dark column is Afterglow's value.

| Token | Role | Dark hex (Afterglow) | Light hex (this page) | Usage |
|---|---|---|---|---|
| `--paper` | canvas | `#0A0E14` | `#F5F7FA` | page |
| `--paper-2` | bars / wells | `#0D131C` | `#EAEFF5` | metrics bar, window chrome |
| `--panel` | surface | `#111823` | `#FFFFFF` | prints, composer sheet, inputs |
| `--line` | decorative hairline | `#223044` | `#C9D4E0` | dividers |
| `--line-soft` | list rule | `#1A2534` | `#E1E8F0` | list separators |
| `--line-strong` *(derived)* | control edge | `#5C7088` | `#7D8EA4` | inputs, buttons, chips (≥3:1) |
| `--text` | primary | `#E7EEF7` | `#101A2A` | |
| `--muted` | secondary | `#8A9BB0` | `#4A5B70` | |
| `--faint` *(derived for light)* | tertiary text | `#7488A0` (orig. decor `#5F7188`) | `#536479` | labels, meta |
| mint | primary / local | `#6EE7B7` | fill `#6EE7B7`, **ink `#0B7753`**, tint `#DDF6EC` | Generate fill, active tab, running |
| cyan | gradient end, links, focus | `#67E8F9` | fill `#67E8F9`, **ink `#0B6D85`**, tint `#DCF5FA` | links, focus ring, queued |
| violet | Studio / Kira | `#8B8CF8` | fill `#8B8CF8`, **ink `#4A4BC4`**, tint `#E9E9FD` | Studio, Kira, locked |
| gold | Paid only | `#FDE047 → #EAB308` / `#241C02` | fills same; **text ink `#7A5800`**, tint `#FBF3C8` | Paid switch, paid Generate, paid toast |
| ok | success | `#34D399` | ink `#0A7048`, tint `#DCF6EB` | succeeded |
| warn | queued / warning | `#FBBF24` | ink `#8A5200`, tint `#FDF0CC` | warnings |
| danger | failed / destructive | `#FB7185` | ink `#B0213D`, tint `#FDE4E8` | failed, delete |

How the inks were derived: hue and role are kept from the original; lightness is lowered until the ink reaches ≥4.5:1 on white **and** on its own tint. The bright originals are never used for text on light.

### Contrast (computed with the WCAG relative-luminance formula)

| Pair | Ratio | Verdict |
|---|---|---|
| text `#101A2A` on paper `#F5F7FA` / on white | 16.26 / 17.45 | AA/AAA |
| muted `#4A5B70` on paper / on `#EAEFF5` | 6.48 / 6.01 | AA |
| faint `#536479` on paper / `#EAEFF5` / violet tint | 5.64 / 5.24 / 5.06 | AA |
| mint-ink `#0B7753` on white / on mint tint | 5.56 / 4.89 | AA |
| cyan-ink `#0B6D85` on paper / on cyan tint | 5.53 / 5.22 | AA (links, queued) |
| violet-ink `#4A4BC4` on white / on violet tint | 6.79 / 5.67 | AA |
| gold-ink `#7A5800` on white / on gold tint | 6.51 / 5.82 | AA |
| ok-ink `#0A7048` on ok tint | 5.38 | AA |
| warn-ink `#8A5200` on warn tint | 5.63 | AA |
| danger-ink `#B0213D` on white / on danger tint | 6.71 / 5.57 | AA |
| `#04130D` on mint / on cyan (Generate) | 12.48 / 13.12 | AA |
| `#0E0F3A` on violet (Studio button) | 6.28 | AA |
| `#241C02` on `#EAB308` (Paid button, the gradient's lower-contrast end) | 8.82 | AA |
| `#2A0610` on danger fill | 6.89 | AA |
| line-strong `#7D8EA4` vs paper / white | 3.12 / 3.35 | passes 3:1 for UI edges |
| mint-ink edge vs mint fill (button outline) | 3.65 | passes 3:1 |
| line `#C9D4E0` vs paper | 1.40 | decorative only |

Bright mint, cyan, violet, gold, ok, warn and danger on white/paper are all below 3:1, which is why every filled control also carries a 1 px ink outline and a text label.

### Typography
- **Typefaces.** Fraunces (OFL, variable, optical size) for display and headings, fallback `"Iowan Old Style", "Palatino Linotype", Palatino, Georgia, serif`; Inter (OFL) for UI, fallback `system-ui, -apple-system, "Segoe UI", Roboto, sans-serif`; JetBrains Mono (OFL) for technical values.
- **Scale.** Display 30–34/500 serif (view titles, project title) · heading 20/500 serif (sheet titles, captions in italic) · body 14/400 grotesk · label 12/600 uppercase +0.07 em · mono 12–14. The hero word is italic Fraunces at up to 104 px.
- **Numerals.** Mono for metrics, seeds and steps; Inter's tabular figures elsewhere.
- **Weights.** 400 body, 500–600 controls, serif at 500 (never bold).

### Layout and density
- **Grid.** Top bar with underline tabs; Create = 236 px left list │ fluid print │ 340 px composer sheet; Studio = 224 px project list │ fluid board │ 330 px in-flow inspector. A one-line metrics bar sits under the top bar.
- **Spacing.** 8 px rhythm, 14 px base text, 28–32 px controls: denser than Afterglow.
- **Radii.** 6 controls, 8 sheets / dialogs, 10 window; 4 px status tags. No pills.
- **Borders and elevation.** 1 px hairlines divide; 1 px strong borders mark controls; **no drop shadows**. State uses flat tinted fills (mint / violet / gold / etc. tints).
- **Motion.** Almost none: a blinking running dot, Kira's ring, a chevron rotation; all off under reduced motion.

### Component treatments
- **Buttons.** Primary = mint→cyan fill + mint-ink outline + dark ink; Studio = violet fill + violet-ink outline; Paid = gold gradient + gold-ink outline; secondary = white + strong hairline; danger = danger tint + danger-ink; icon buttons 32 px with a strong hairline; disabled = paper-2 fill + dashed edge + faint text.
- **Inputs.** White, 1 px strong border, 6 px radius, 14 px text; segmented controls for quality / aspect / creativity with a tint and an ink underline for the active option; dashed dropzone row with a violet-ink icon.
- **Cards.** Almost none: prints are white mats with a hairline; lists use rules; the inspector is hairline-divided sections (no cards-in-cards); the Kira note is a violet-tint block.
- **Status.** 4 px-radius tags: tint fill + ink text + 1 px ink border + icon (same icon set as Afterglow); progress is a 5 px flat rule.
- **Navigation.** Underline text tabs (Create underlined mint-ink, Studio violet-ink); Local │ Paid is a hairline segmented control that fills mint or gold; metrics are a single line with a sparkline and thin meters.

### Voice and tone
Principles: plain, specific, unhurried; the serif lets Kira sound like an editor, not a bot.

1. Success — "Front view is ready: 38 s."
2. Idea — "Nice direction. Try a cooler key light, then lock it."
3. Error — "It ran out of VRAM during decode. Free memory, then retry at 480p."
4. Warning — "VRAM 92 % — the next job may run out of memory. Free memory?"
5. Paid — "Paid run: ≈$0.05 from your pool ($4.12 left)."
6. Destructive — "Delete 'Steel warrior'? 5 items and 9 takes will be removed from disk." [Cancel] [Delete project]

### Accessibility notes
- Same landmark/alt/label/ARIA discipline as Afterglow (one `h1`, one `main`, labelled icon buttons, progress roles).
- `:focus-visible` is a 2 px cyan-ink `#0B6D85` outline (5.5:1 on paper).
- Every state is icon + text; Paid also has a coin icon and a `≈$` label. Tinted chips keep ≥4.5:1 text.
- Reduced-motion supported. No text below 11 px (checker: none).
- Known gap: serif display sizes rely on the Fraunces fallback stack until the font is self-hosted; contrast does not depend on it. Not tested with a screen reader.

### Mobile behaviour
Container queries: ≤1060 px the left list moves under the print and the Studio inspector drops below the board in two columns; ≤760 px everything is one column in reading order (tabs wrap to their own row, print first, composer sheet next, history list after, masonry to two columns). Two 390 px phone compositions are included (Create; Studio with the inspector **in flow below the board**, not a sheet). Verified at 1440 / 768 / 390 with the checker: no horizontal overflow.

### Implementation cost vs the current app
| Area | Change | Effort |
|---|---|---|
| `static/app.css` | Light token block (values above) plus radii, hairline and no-shadow rules; most rules change by value | **S–M** |
| `templates/index.html` | Create becomes three zones (history left, composer right); top nav becomes underline tabs | **M** |
| `static/studio.js` | Masonry captioned frames, in-flow inspector with hairline sections | **M** |
| Fonts / assets | Self-host Fraunces + Inter; outlined mark and Kira droplet as SVG | **S** |
| Theming | A dark counterpart would still need its own pass (L if both themes ship with different layouts) | **L** |

### Risks
- A light theme is a new surface for the app; the bright mint/cyan/gold fills only work with ink outlines, so the outline rule must be enforced everywhere.
- Serif/grotesk pairing needs two font files; weak fallbacks change the character noticeably.
- Masonry columns read top-to-bottom per column, which can confuse board order; consider an explicit order badge.
- "Library" is a proposed label that needs a product decision.

---

## Verification

Run with the checker at widths 1440, 768 and 390 on both pages (macOS headless Chrome):

- Horizontal overflow: none at any width. Broken images / videos: 0. Images without `alt`: 0. Text under 11 px: none. Console errors / failed requests: 0. Duplicate ids: none. One `h1`, one `main`, `header` / `nav` / `footer` present.
- Visually inspected the full 1440 px renders of both pages, plus 768 px and 390 px sections of Create, Kira and States. The screenshot tool caps the 390 px capture at 16 000 px, so the phone compositions at the very bottom were reviewed in the 1440 px renders only.
- Contrast figures above were computed, not estimated; semi-transparent glass uses its flat approximation.

## Evaluation

**Afterglow** is the stronger *expression*: it makes the media the hero, its rail + dock layout is a clear step away from the current dashboard, and the palette reads richer on dark than it ever did. It is also the larger change: it restructures the page and relies on glass and glow that need fallbacks. **Daybreak** is the stronger *tool for work*: it is denser, quieter and cheaper to build because most of its cost is tokens and a few layout changes, and its ink-outline rule gives the pastel palette the contrast it needs on light. Choose Afterglow if Kiyora should feel like a creative space; choose Daybreak if it should feel like a precise instrument. Because both keep the palette and roles, either could ship as the default with the other as its theme counterpart, at the cost of maintaining two layouts.
