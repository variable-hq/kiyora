# Kiyora logo: Viewfinder Spark (final)

**Decision (2026-12-18):** the Kiyora logo is **Viewfinder Spark**, and Kira's
mark is the **Spark** from it. Crop-corner brackets frame a four-point spark,
an idea caught in the frame. The frame is Kiyora; the spark on its own is
Kira. This replaces the `◆` glyph tile in the header. The logo
exploration is not kept in the repository.

## Files

| File | Use |
|---|---|
| `kiyora-mark-currentcolor.svg` | Preferred for inline SVG in templates: the frame takes `currentColor`, the spark keeps its gradient |
| `kiyora-mark-on-dark.svg` | `<img>` or exports on dark backgrounds (frame `#e7eef7`) |
| `kiyora-mark-on-light.svg` | `<img>` or exports on light backgrounds (frame `#15171a`, spark solid `#5b5bd6`) |
| `kiyora-mark-paid-on-dark.svg` | Header mark while the Paid scope is active (gold spark) |
| `favicon.svg` | Browser favicon and app icon: the mark on a `#0a0e14` rounded tile |
| `kira-spark-currentcolor.svg` | Preferred for Kira in the UI (assistant button, drawer header, message avatar) |
| `kira-spark.svg` | Kira on dark backgrounds (`#67e8f9`, the same cyan as the Kiyora spark) |
| `kira-spark-on-light.svg` | Kira on light backgrounds (`#5b5bd6`, which passes AA for non-text contrast) |

## Geometry

- Mark viewBox `0 0 64 64`.
  - Frame path: `M8 22V8h14M42 8h14v14M56 42v14H42M22 56H8V42`, stroke 4, square caps.
  - Spark path: `M32 15c1.3 9.6 7.4 15.7 17 17-9.6 1.3-15.7 7.4-17 17-1.3-9.6-7.4-15.7-17-17 9.6-1.3 15.7-7.4 17-17z`.
- Kira viewBox `0 0 24 24`, path
  `M12 1.5c.9 6.4 4.1 9.6 10.5 10.5-6.4.9-9.6 4.1-10.5 10.5C11.1 16.1 7.9 12.9 1.5 12 7.9 11.1 11.1 7.9 12 1.5z`.
- Clear space: at least one bracket arm (14 units on the 64 grid) on every side.
- Minimum size: 16px for the mark and 12px for Kira. Below 20px, drop the
  Kira glow and animation.

## Colour

| Part | Local / default | Paid scope |
|---|---|---|
| Frame | Text colour (`--text` `#e7eef7` dark; `#15171a` light) | Unchanged |
| Spark | Dark: `--accent` → `--accent-3` (`#6ee7b7` → `#67e8f9`, 135°). Light: solid `#5b5bd6` | `--paid-1` → `--paid-2` (`#fde047` → `#eab308`) |
| Kira | Matches the Kiyora spark: `#67e8f9` (dark), `#5b5bd6` (light) | Unchanged (Kira is never gold) |

The Paid swap mirrors today's behaviour, where the logo tile turns gold in
Paid. Gold stays reserved for Paid; never use it on Kira or outside that scope.

## Wordmark and lockup

- Wordmark: **KIYORA** in uppercase, condensed grotesk, weight 700,
  letter-spacing `0.32em`:
  `"Avenir Next Condensed", "DIN Condensed", "Arial Narrow", sans-serif`.
  It is set as live text, not outlined, to avoid a web-font dependency. At
  header size, 15–17px works.
- Lockup: the mark at 1.6× the cap height, then a gap of 0.5× the mark width,
  then the wordmark. Keep the version label (`v0.x`) separate and muted.
- Kira's name sits next to the spark in sentence case ("Kira") in the UI font.

## Motion

- Kira spark: a gentle opacity pulse (about 2.4s ease-in-out) while Kira is
  thinking or streaming. Static when idle.
- Optionally, the header spark can take the same pulse during **Generating**,
  in place of today's pulsing dot.
- Disable all of it under `prefers-reduced-motion`.

## Don'ts

- Don't recolour the frame with an accent, or put the spark in a box.
- Don't rotate the spark, or add a fifth point or extra sparkles.
- Don't use the K-based marks from earlier exploration.
