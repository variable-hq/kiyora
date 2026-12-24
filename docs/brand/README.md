# Kiyora logo: segmented ring and diamond weave (adopted)

**Decision (2026-12-24):** the Kiyora logo is a segmented circular ring around a
layered diamond built from folded chevron ribbons. It replaces Viewfinder Spark
in the header, favicons and app icons. Kira's mark remains the standalone
four-point spark; it is no longer derived from the product mark.

The source artwork was generated with AI for Kiyora and redrawn as clean SVG on
a 280 × 280 grid. No third-party stock, commissioned artwork or logo marks are
used. The emblem is adopted as the Kiyora logo going forward; the earlier
non-commercial logo restriction no longer applies to it.

## Files

| File | Use |
|---|---|
| `kiyora-mark-on-dark.svg` | Standalone Tide master: cyan ribbon ladder (`#67e8f9` family), neutral arc `#e7eef7`; same geometry as `static/brand/kiyora-mark.svg` |
| `kiyora-mark-on-light.svg` | Standalone Mist master: purple ribbon ladder (`#5b5bd6` family), neutral arc `#0c1622`; same geometry as `static/brand/kiyora-mark-on-light.svg` |
| `favicon.svg` | Browser favicon and rounded app icon: cyan mark on a `#0a0e14` rounded tile |
| `logo-preview.png` | Preview sheet: Tide and Mist headers, large mark, transparent master, icon sizes and lockups |
| `kira-spark-currentcolor.svg` | Preferred for Kira in the UI (assistant button, drawer header, message avatar); unchanged |
| `kira-spark.svg` | Kira on dark backgrounds (`#67e8f9`); unchanged |
| `kira-spark-on-light.svg` | Kira on light backgrounds (`#5b5bd6`); unchanged |

The inline header mark lives in `templates/_brand_mark.html` and is shared by
`templates/index.html`, `templates/outputs.html` and `templates/metrics.html`.
It uses CSS classes (`mk-neutral`, `mk-stop-*`) mapped to the `--mk-*` tokens in
`static/app.css`, so the mark follows the active theme without swapping files.

`static/brand/` holds the runtime copies, including
`app-icon-fullbleed.svg`; `static/` holds the exported favicon and app-icon PNGs.

## Geometry

- Mark viewBox `0 0 280 280`. The artwork spans x 11–269 and y 11–269, leaving
  11 units of clear space on every side.
- Outer ring: four annular arcs on a common centre, with the supplied gaps and
  slightly different arc thicknesses (about 14–18 units) retained.
- Inner mark: seven filled shapes forming the layered diamond and folded ribbon
  weave. Edges are straight; no strokes, filters or raster effects.
- Master geometry is in `kiyora-mark-on-dark.svg` and
  `kiyora-mark-on-light.svg`; inline markup uses the same paths and polygons.
- Minimum size: 16 px for the mark and 12 px for Kira. Below 20 px, omit Kira's
  pulse animation.

## Colour

| Part | Tide (dark) | Mist (light) |
|---|---|---|
| Bright ribbon start | `#67e8f9` (`--mk-bright`) | `#5b5bd6` (`--mk-bright`) |
| Soft ribbon mid | `#5cdff2` (`--mk-soft`) | `#5555d0` (`--mk-soft`) |
| Mid ribbon | `#4fd2e9` (`--mk-mid`) | `#4c4cc4` (`--mk-mid`) |
| Deep-mid ribbon | `#39bbd4` (`--mk-deep`) | `#3e3eb0` (`--mk-deep`) |
| Low ribbon | `#1f89a2` (`--mk-low`) | `#2c2c8c` (`--mk-low`) |
| Ribbon end | `#135a70` (`--mk-deeper`) | `#1d1d5c` (`--mk-deeper`) |
| Bottom chevron | `#196c82` → `#1e8096` → `#2494aa` (`--mk-floor-a/b/c`) | `#2d2d80` → `#17173f` → `#0c1622` (`--mk-floor-a/b/c`) |
| Neutral right arc | `#e7eef7` (`--mk-neutral`) | `#0c1622` (`--mk-neutral`) |

- The Tide ladder matches the current cyan (`#67e8f9`); the Mist ladder matches
  the current purple mark colour (`#5b5bd6`). The bottom chevron's floor is lifted
  on Tide so every ribbon remains visible on `#0a0e14`.
- The mark does **not** change with a paid profile. Gold stays on the profile chip
  and Generate; there is no gold product-mark file. Kira never becomes gold.
- The favicon and app icons always use the Tide cyan artwork on a `#0a0e14` tile,
  independent of the browser theme.

## Wordmark and lockup

- Wordmark: **KIYORA** in uppercase, condensed grotesk, weight 700,
  letter-spacing `0.32em`:
  `"Avenir Next Condensed", "DIN Condensed", "Arial Narrow", sans-serif`.
  It is set as live text, not outlined, to avoid a web-font dependency. At
  header size, 15–17px works.
- Lockup: the mark at 26 px in the 44 px header, gap `10px` (`.brand`), then the
  wordmark. Keep the version label (`v0.x`) separate and muted.
- Kira's name sits next to the independent four-point spark in sentence case
  ("Kira") in the UI font.

## Motion and effects

- Kira spark: a gentle opacity pulse (about 2.4 s ease-in-out) while Kira is
  thinking or streaming. Static when idle. Unchanged.
- Busy tab icon: `static/tab-icon.js` swaps the favicon for eight pre-rendered
  cyan-mark frames with a pulsing mint → cyan halo and a subtle mark scale while
  the queue is active (favicons cannot run CSS or SMIL animation reliably). It
  restores the stock favicon when idle and holds one mid-glow frame under
  `prefers-reduced-motion`.
- The header mark itself is static; do not add ambient motion to it.

## Don'ts

- Don't recolour the mark outside the Tide cyan and Mist purple ladders, and
  don't swap the two theme variants in the app.
- Don't box or crop the ring, rotate the mark, or remove the built-in clear space.
- Don't add extra points, sparkles or orbits, and don't place Kira's spark inside
  the ring.
- Don't use the retired Viewfinder Spark or K marks, and don't create a gold
  product-mark variant.
