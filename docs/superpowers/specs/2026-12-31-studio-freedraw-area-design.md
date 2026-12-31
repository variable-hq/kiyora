# Studio free-draw area — design

> Planning asset. Remove before merge (see the plan's final task).

## Intent

Studio's area edit marks a rectangle, crops it with context, sends it to an
image-edit model and pastes the result back. A rectangle around an irregular
target ("remove the tree in the background") also lets the model change
everything else inside the box. A free-drawn outline limits the paste-back to
the shape the operator drew, so only the tree changes.

## Goals

- A **Rectangle / Free draw** toggle in the Area modal (`#studio-region-modal`).
- Free draw is a lasso: drag around the target; the shape closes on release.
- Stored on the item as
  `region = {shape: "lasso", points: [[x, y], …], x, y, w, h, source}`,
  all values 0–1 fractions. `x/y/w/h` is the bounding box, derived by the server.
- Edits outside the drawn shape are discarded: pixels outside the outline stay identical to the source. The feather runs inward from the outline (capped at 4 px), never outward.
- Works wherever Area exists today (Canvas, Image Series, Batch Edit).

## Included fix

- Area edits rendered by stable-diffusion.cpp currently skip the paste-back and save the bare crop (`_write_sdcpp_outputs` in `app/jobs.py` never calls `region_edit.composite`). This PR moves the paste-back into one method shared by both output writers, so rectangle and lasso edits behave the same on either engine (user decision: fix in this PR).

## Kira

- Kira can't draw. It gives steps instead: open **Area** → **Free draw** → trace the target → **Use this area**.
- Kira's Studio snapshot reports the selected scene's area as `{shape, w, h, stale}`, never the points, so Kira knows whether one is set.
- Agent tools don't expose item params today (`slim_project`), so lasso points never reach Kira or MCP callers.

## Non-goals

- Brush / paint masks, erasing, multiple shapes, holes.
- Mask-aware inpainting models. The edit model still sees the bounding-box crop.
- Wiring the unwired inpaint canvas (`static/editor-inpaint.js`).
- Video projects.

## Anti-goals

- Rectangle output changing in any way. Rectangle composites must decode to
  the same pixels as today, including the existing symmetric feather.
- A lasso that silently falls back to the whole image or to the bounding box.

## Constraints

- Vanilla JS, no build step, no new dependencies (Pillow `ImageDraw.polygon`
  covers the mask).
- Existing consumers read `region.x/y/w/h` (`StudioRegion.describe/place`,
  `region_edit.prepare`, the job plan). Keeping the derived bbox on a lasso
  region leaves them working unchanged.
- The model only receives the bbox crop plus the full image as context; the
  prompt must name the target.

## Approaches

| Approach | Trade-off | Decision |
|---|---|---|
| **Lasso polygon** (vector points) | Small: ~40 server lines, ~120 frontend lines. Stores compactly in item params, survives resizing, validated as data. Cannot express holes or soft brush edges. | **Chosen** |
| Brush strokes (points + radius, rasterised server-side) | Better for thin or scattered targets; more UI (size control, erase) and more validation. | Later, if lasso proves too coarse |
| Reuse the inpaint brush canvas (`static/editor-inpaint.js`, `app/editor_inpaint.py`) | Already paints masks, but produces a raster mask upload with 8-px alignment rules for the disabled `sdxl_inpaint` candidate; a different storage model and contract. Wiring it pulls in an unqualified feature. | Not reused; its stroke code is a candidate starting point for a future brush |

## Decided

- One shape per area. Switching mode clears the current shape.
- Client thins points closer than 0.5 % of the image and caps at 200; the
  server accepts 3–256 points so a client rounding difference never fails.
- A release with fewer than 3 points or a bbox under 2 % (the existing `MIN`)
  is treated as a stray click and leaves no shape.
- Lasso drawing is pointer-only. The rectangle stays the keyboard path; the
  modal help text says so.
- Self-intersecting outlines are accepted and filled by Pillow's polygon rule.
- Points on the image border (≤ 0.001 or ≥ 0.999) are pushed outward only for
  the blur input, so the shape does not fade out at the image edge. The final
  mask is clipped to the original, unmoved outline, so pixels outside it are
  never changed.

## Left to the builder

- SVG overlay markup and styling details for the lasso and its dimmed outside.
- Exact wording of help text and summary labels within the copy given in the plan.
