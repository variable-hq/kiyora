---
name: style-and-palette
description: Suggest a recipe Style or a color palette from an image or description, then save or apply it.
---

## Style from an image

1. Describe the look in one line: medium, rendering, lighting, mood. Skip the subject.
2. Write it as a template with `{prompt}` where the user's text goes, e.g.
   `cel-shaded anime frame, clean line art, flat shading, {prompt}`.
   For edit profiles, phrase it as an instruction: `Restyle this image as … {prompt}`.
3. Add a short style negative only for things the look must avoid.
4. Offer: save as a recipe (`kiyora_save_recipe`) or apply to the selected scene
   (`kiyora_studio_apply_recipe`). Ask before writing.
5. If the user declines, give the template in a code block and the steps:
   Create → Recipes → New → paste into **Style** → Save.

## Palette

1. With an image, call `kiyora_image_palette` (`chat:latest` for an image in the message). If it is unavailable, estimate by eye and say so.
2. Name the closest preset, or Custom.
3. Give the colors as one comma-separated line in a fenced block (ready for **Paste**), e.g.
   `#F4F6F8, #C9D1D9, #A7C4D9, #5B7083, #2E3440`.
4. Offer to apply with `kiyora_studio_set_palette` (project, or the selected scene).
5. If the user declines: "Project brief → Color palette → Paste → Apply".
