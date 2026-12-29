# Kiyora logo: segmented ring and diamond weave (adopted)

**Decision (2026-12-24):** the Kiyora logo is a segmented circular ring around a
layered diamond built from folded chevron ribbons. It replaces Viewfinder Spark
in the header, favicons and app icons. Kira's mark is a standalone faceted
four-point spark that shares the emblem's colour ladder but never sits inside it.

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
| `kira-spark.svg` | Faceted Kira on dark backgrounds: Tide ladder, neutral core `#e7eef7`; same geometry as `static/brand/kira-mark.svg` |
| `kira-spark-on-light.svg` | Faceted Kira on light backgrounds: Mist ladder, core `#0c1622`; same geometry as `static/brand/kira-mark-on-light.svg` |
| `kira-spark-currentcolor.svg` | Flat single-colour spark for 12 px and other places too small for the facets |

The inline header mark lives in `templates/_brand_mark.html` and is shared by
`templates/index.html`, `templates/outputs.html` and `templates/metrics.html`.
It uses CSS classes (`mk-neutral`, `mk-stop-*`) mapped to the `--mk-*` tokens in
`static/app.css`, so the mark follows the active theme without swapping files.
The partial also carries the motion layers described under
[Motion and effects](#motion-and-effects): a clipped progress stroke on the white
arc, a masked ring sweep and a masked diamond glint, all hidden at rest.

Kira's inline mark lives in `templates/_kira_mark.html` (header button, phone tab
bar and drawer header) and in a `<template id="kira-mark-template">` that
`static/app.js` clones for reply avatars and `static/palette.js` clones for the
command palette. Its facets take the same `--mk-*` tokens.

`static/brand/` holds the runtime copies, including
`app-icon-fullbleed.svg`; `static/` holds the exported favicon and app-icon PNGs.

## Geometry

- Mark viewBox `0 0 280 280`. The artwork spans x 11–269 and y 11–269, leaving
  11 units of clear space on every side.
- Outer ring: four annular arcs on a common centre, with the supplied gaps and
  slightly different arc thicknesses (about 14–18 units) retained.
- Inner mark: six filled shapes forming the layered diamond and folded ribbon
  weave. Edges are straight; no strokes, filters or raster effects.
- Master geometry is in `kiyora-mark-on-dark.svg` and
  `kiyora-mark-on-light.svg`. The inline partial uses the same shapes with the
  master's `translate(-40.8 -8)` baked into the coordinates, so the ring centre
  is (140, 140) for transforms.
- Minimum size: 16 px for the mark and 12 px for Kira (flat spark below 16 px).

### Kira geometry

- viewBox `0 0 100 100`, centred on (50, 50). Four kite-shaped points, each split
  into a lit and a shaded facet, are pushed 4 units out from the centre so gaps
  open between them; tips sit at 4 and 96.
- A diamond core 6 units across sits in the gap at the centre.
- Facet colours, light from the top left: top-left `--mk-bright`; top-right
  `--mk-mid`; right-top and left-top `--mk-soft`; right-bottom and bottom-left
  `--mk-low`; left-bottom `--mk-deep`; bottom-right `--mk-floor-c`; core
  `--mk-neutral`.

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
- Kira's name sits next to the faceted spark in sentence case ("Kira") in the UI
  font.

## Motion and effects

The emblem is static at rest. It moves only on events, never ambiently, and its
orientation never changes. `prefers-reduced-motion` removes every animation and
transition; progress still updates.

| Event | Effect |
|---|---|
| First load of a session | The four arcs swing 38° into place in sequence, then the six ribbons drop in (about 1.2 s). A `sessionStorage` flag keeps it to once per session |
| Hover or focus on the home link | Each arc moves 5 units out from the centre (350 ms ease-out) and returns on leave |
| Queue busy, before the first step | The white arc dims to a track and a short segment scans along it |
| Queue busy, running | The white arc fills clockwise from its top-right end with run progress: (finished jobs + the running job's `progress_value / progress_max`) ÷ every job seen in the run, so a Studio batch reads as one bar. A highlight sweeps round the whole ring every 2.4 s: white over the coloured arcs, the primary tint (`--mk-bright`) over the progress arc |
| Job decoding | The filled part of the arc pulses |
| Job succeeded | One light band crosses the diamond (0.8 s); quick completions do not stack |
| Job failed | The arc turns `--danger` at the point it reached and the sweep stops; after 1.5 s it resets, or carries on if more jobs are queued |
| Queue idle | The arc returns to solid; the emblem looks as it does at rest |

`static/app.js` drives the header emblem (`kickBrandProgress`, polling
`/api/jobs` for the running and queued jobs while the queue is active) and hands
the same phase and percentage to `static/tab-icon.js`. The tab icon draws the
same arc, scan, progress, sweep, decode pulse, success glint and failure colour
as SVG frames on a 200 ms timer (favicons cannot run CSS or SMIL animation
reliably), caches them by phase, 2 % progress step, motion step and glint
position, and restores the stock icons at rest. Favicon links carry the asset
version so a release does not leave the old logo cached in the browser tab.

Kira's mark animates with Kira's state:

| State | Effect |
|---|---|
| Idle | Static |
| Drawer opens | One quarter turn settling from 80 % scale (500 ms); the spark is four-fold symmetric, so it ends where it started |
| Thinking | A dimming wave runs clockwise round the eight facets while the core breathes (1.6 s loop) |
| Replying | The spark contracts to 86 % on each beat while the core flares (1.1 s loop) |
| Unread reply | Quarter turn plus a core glint, with the button's green glow |
| Caution | Amber facets with one gentle swell, then static. Reason in a tooltip on hover or focus and as a notice in the open drawer |
| Error | Danger facets with one short shake, then static |
| Unavailable | Muted facets, hollow core, dashed outline |

## Don'ts

- Don't recolour the mark outside the Tide cyan and Mist purple ladders, and
  don't swap the two theme variants in the app.
- Don't box or crop the ring, rotate the mark, or remove the built-in clear space.
- Don't add extra points, sparkles or orbits, don't add ambient or decorative
  motion, and don't place Kira's spark inside the ring.
- Don't colour the progress arc other than the neutral colour while running and
  `--danger` on failure, and don't show progress anywhere but the white arc.
- Don't use the retired Viewfinder Spark or K marks, and don't create a gold
  product-mark variant.
