---
name: style-and-palette
description: Suggest a recipe Style (and later a colour palette) from an image or description, then save or apply it.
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
