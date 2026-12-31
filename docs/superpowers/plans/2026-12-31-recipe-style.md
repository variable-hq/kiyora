# Recipe Style Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> Planning asset. Remove this file, the spec and the mock before merge (Task 9).

**Goal:** Recipes carry a reusable Style (template plus style negative) that the server composes with the user's own prompt for every job.

**Architecture:** A new pure module `app/prompt_style.py` composes prompt and negative. `_make_job()` calls it from two new `JobCreate` fields (`style`, `style_negative`) and records the parts in `job.params.style`. Recipes store `style`/`style_negative` (legacy `prompt_suffix` mapped on read). Create sends the active recipe's style instead of pasting text into the box, and Studio items carry the recipe's style through `resolve_generation`. Kira and MCP get typed recipe tools and see the active style in the assistant snapshot.

**Tech Stack:** Python 3.12, FastAPI, pydantic, pytest (+ xdist), vanilla JS with node-run fixtures.

**Spec:** `docs/superpowers/specs/2026-12-31-recipe-style-design.md`

## Global Constraints

- Branch `feat/recipe-style` from `develop`; PR with `gh pr create --base develop`.
- Commits: `<type>(<scope>): <imperative summary>`, impersonal voice, ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Placeholder token: `{prompt}`. Limits: `style` 2000 chars, `style_negative` 1000 chars, composed prompt ≤ 8000 chars.
- No-placeholder join: `f"{user.rstrip().rstrip(',')}, {style}"`; skip the append when `style.lower()` already appears in `user.lower()`.
- `prompt_suffix` is accepted as an input alias for `style`; recipes no longer write it. Studio project `settings.prompt_suffix` and `app/studio_transfer.py` `LOOK_KEYS` are unchanged.
- `job.prompt` / `job.negative` remain the composed values that ran.
- No new dependencies; no frameworks; every Studio take still goes through `_make_job()`.
- Code comments describe current behaviour only; no process or planning references in code or PR text.
- Checks before done: `.venv/bin/ruff check .`, `.venv/bin/pytest -q -n auto -m critical`, plus the touched modules in full (`.venv/bin/pytest -q tests/test_prompt_style.py tests/test_recipes.py tests/test_api.py tests/test_studio.py tests/test_t004_frontend.py tests/test_t006_studio_frontend.py tests/test_agent_tools.py tests/test_chat_actions.py`).
- New agent tools are defined once in `app/agent_tools.py` (shared by Kira and `kiyora mcp`), and every Kira tool name is listed in `.opencode/agents/kira-guide.md` permissions (`test_guide_permissions_and_plugin_cover_every_studio_tool`).

## Review Focus

1. **Retry of a styled job** must apply the style once, not wrap the composed prompt again (Task 3 test `test_retry_applies_style_once`).
2. **Studio item with an empty prompt that falls back to a styled anchor** must not double the style (Task 4 test `test_anchor_from_styled_job_keeps_user_prompt`).
3. **Recall-to-composer of an old pre-style job whose prompt already contains the suffix, then generating with the same recipe** must not duplicate the suffix (Task 1 dedupe test `test_compose_skips_style_already_present`).
4. **Edit profile with a style and no user text** (e.g. "Anime-mize" an upload) must queue, not 422 or fall back to the profile name (Task 3 `test_empty_prompt_allowed_with_style`, Task 5 fixture assertion).
5. **Legacy `recipes.json` with only `prompt_suffix`** must apply identically after upgrade, in both Create and Studio (Task 2 `test_legacy_prompt_suffix_reads_as_style`, Task 4 `test_legacy_item_prompt_suffix_still_applies`).
6. **Kira updating an existing recipe** must keep its LoRAs, presets, params, references and starter prompt. `recipes.upsert` replaces every cleaned field, so a partial payload would wipe them (Task 7 `test_save_recipe_tool_update_keeps_unpassed_fields`).
7. **Kira applying a recipe whose profile is Paid** may set the item's profile but must not queue anything (Task 7 `test_apply_recipe_tool_never_queues_a_job`).
8. **A style that composes to nothing** (`{prompt}` alone, or only separators, with a blank user prompt) is rejected for prompt-required profiles in Create, Studio and the API, while a meaningful style-only input queues in both entry points (Task 3 `test_style_that_composes_to_nothing_is_rejected`, Task 4 `test_studio_style_only_item_generates`, Task 5 fixture).
9. **The new skill reaches the Guide sandbox** on a fresh and on a refreshed runtime (Task 8 `test_guide_runtime_stages_style_and_palette_skill`).

---

### Task 0: Branch and planning assets

**Files:**
- Add: `docs/superpowers/specs/2026-12-31-recipe-style-design.md`, `docs/superpowers/plans/2026-12-31-recipe-style.md`, `docs/superpowers/mocks/2026-12-31-recipe-style.html`

- [ ] **Step 1:** `git switch develop && git pull --ff-only && git switch -c feat/recipe-style`
- [ ] **Step 2:** Commit only these paths:

```bash
git add -- docs/superpowers/specs/2026-12-31-recipe-style-design.md docs/superpowers/plans/2026-12-31-recipe-style.md docs/superpowers/mocks/2026-12-31-recipe-style.html
git commit -m "docs(recipes): add style planning notes" -- docs/superpowers/specs/2026-12-31-recipe-style-design.md docs/superpowers/plans/2026-12-31-recipe-style.md docs/superpowers/mocks/2026-12-31-recipe-style.html
```

---

### Task 1: Prompt composer module

**Files:**
- Create: `app/prompt_style.py`
- Create: `tests/test_prompt_style.py`
- Modify: `tests/critical_modules.py` (add `"test_prompt_style"` to the critical list)

**Interfaces:**
- Produces:
  - `PLACEHOLDER = "{prompt}"`, `STYLE_MAX = 2000`, `STYLE_NEGATIVE_MAX = 1000`
  - `compose_prompt(user_prompt: str, style: str) -> str`
  - `merge_negative(negative: str, style_negative: str) -> str`
  - `style_record(user_prompt: str, user_negative: str, style: str, style_negative: str) -> dict[str, str] | None`. Returns `{"text", "negative", "user_prompt", "user_negative"}` (all stripped), or `None` when both style fields are blank.
  - `is_blank(text: str) -> bool`: True when `text` has no letter or digit after stripping separators (`, ; . -` and whitespace). Used on the composed prompt everywhere a prompt is required.

- [ ] **Step 1: Write the failing tests** in `tests/test_prompt_style.py`

```python
from app import prompt_style as ps

def test_blank_style_returns_user_prompt():
    assert ps.compose_prompt("  a fox  ", "") == "a fox"

def test_append_without_placeholder():
    assert ps.compose_prompt("a fox,", "anime key visual") == "a fox, anime key visual"

def test_placeholder_replaced_everywhere():
    assert ps.compose_prompt("a fox", "anime {prompt}, cel shading, {prompt}") == \
        "anime a fox, cel shading, a fox"

def test_empty_user_prompt_with_placeholder_cleans_separators():
    assert ps.compose_prompt("", "anime key visual of {prompt}, cel shading") == \
        "anime key visual of, cel shading"  # see note below

def test_empty_user_prompt_without_placeholder_is_style():
    assert ps.compose_prompt("", "anime key visual") == "anime key visual"

def test_compose_skips_style_already_present():
    assert ps.compose_prompt("a fox, Soft Window Light", "soft window light") == \
        "a fox, Soft Window Light"

def test_merge_negative_dedupes_and_joins():
    assert ps.merge_negative("blurry", "photo, 3d") == "blurry, photo, 3d"
    assert ps.merge_negative("blurry, photo, 3d", "photo, 3d") == "blurry, photo, 3d"
    assert ps.merge_negative("", "photo") == "photo"
    assert ps.merge_negative("blurry", "") == "blurry"

def test_placeholder_alone_composes_to_blank():
    assert ps.is_blank(ps.compose_prompt("", "{prompt}"))
    assert ps.is_blank(ps.compose_prompt("", "{prompt}, , ."))
    assert not ps.is_blank(ps.compose_prompt("", "anime key visual"))

def test_style_record_none_when_blank():
    assert ps.style_record("a", "b", " ", "") is None
    assert ps.style_record("a fox", "", "anime", "") == {
        "text": "anime", "negative": "", "user_prompt": "a fox", "user_negative": ""}
```

Cleanup rule for an empty `{prompt}`: after substitution, collapse whitespace runs to one
space, collapse `", ,"` / `",,"` to `","`, remove a space before `,`, and strip leading and
trailing `", "`. The expected value in `test_empty_user_prompt_with_placeholder_cleans_separators`
follows that rule. Adjust the assertion only if the rule changes.

- [ ] **Step 2:** Run `.venv/bin/pytest -q tests/test_prompt_style.py`. Expected: FAIL (`ModuleNotFoundError: app.prompt_style`).
- [ ] **Step 3:** Implement the three functions and constants in `app/prompt_style.py` (`from __future__ import annotations`, no imports beyond `re`). `merge_negative` uses the same case-insensitive containment dedupe as `compose_prompt`.
- [ ] **Step 4:** Run `.venv/bin/pytest -q tests/test_prompt_style.py`. Expected: PASS.
- [ ] **Step 5:** Run `.venv/bin/ruff check app/prompt_style.py tests/test_prompt_style.py`, then commit `feat(recipes): add prompt style composer`.

---

### Task 2: Recipe schema with style and legacy suffix

**Files:**
- Modify: `app/recipes.py` (`_clean`, `load`, `from_job`, module docstring)
- Modify: `samples/logo-recipe.json`, `samples/anatomy-recipe.json` (rename `prompt_suffix` → `style`)
- Create: `samples/anime-restyle-recipe.json` (`profile: "flux3_edit"`, `style: "Restyle this image as a cel-shaded anime frame with clean line art and flat shading. {prompt}"`, `style_negative: ""`, SFW)
- Test: `tests/test_recipes.py`

**Interfaces:**
- Consumes: `prompt_style.STYLE_MAX`, `STYLE_NEGATIVE_MAX`.
- Produces: a recipe dict has `style: str` and `style_negative: str`, and never `prompt_suffix`. `recipes.load()` returns legacy entries with `style` filled from `prompt_suffix` (when `style` is absent) and `prompt_suffix` removed. `from_job(job, ...)` reads `job["params"].get("style")` (the Task 3 record).

- [ ] **Step 1: Write failing tests** in `tests/test_recipes.py`:
  - `test_style_fields_are_cleaned_and_capped`: upsert with `style="x"*2100`, `style_negative="y"*1100` gives lengths 2000 / 1000, and `"prompt_suffix" not in entry`.
  - `test_prompt_suffix_alias_maps_to_style`: upsert `{"profile": "sdxl_fast", "prompt_suffix": "soft light"}` gives `entry["style"] == "soft light"`.
  - `test_style_wins_over_prompt_suffix_alias`: both given, so `style` is kept.
  - `test_legacy_prompt_suffix_reads_as_style`: write `{"recipes": [{"id": "a", "profile": "sdxl_fast", "prompt_suffix": "film grain"}]}` to `config.RECIPES_FILE`; `recipes.load()[0]["style"] == "film grain"` and has no `prompt_suffix`.
  - `test_from_job_captures_style_and_user_prompt`: a job with `prompt="a fox, anime"`, `negative="blurry, photo"` and `params={"style": {"text": "anime", "negative": "photo", "user_prompt": "a fox", "user_negative": "blurry"}}` gives `entry["prompt"] == "a fox"`, `entry["style"] == "anime"`, `entry["style_negative"] == "photo"`, `entry["negative"] == "blurry"`, and `"style" not in entry["params"]`.
  - Update `test_from_job_updates_existing_recipe_and_keeps_labels` (~line 168/183): the existing recipe's `prompt_suffix` input now shows as `entry["style"] == "soft window light"` and is kept when the job has no style record.
  - Extend `test_sample_recipes_match_the_post_schema` parametrize with `"anime-restyle-recipe.json"`, and assert `entry["style"] == payload.get("style", "")`.
- [ ] **Step 2:** Run `.venv/bin/pytest -q tests/test_recipes.py`. Expected: the new tests FAIL.
- [ ] **Step 3:** Implement the changes:
  - In `_clean`, take `style = payload.get("style")`, falling back to `payload.get("prompt_suffix")` when `style` is `None`. Store stripped and capped values. Add `"style"` to the dropped params keys set.
  - In `load()`, normalize each entry the same way (no write).
  - In `from_job`, when a style record exists use `user_prompt` (unless an explicit `prompt` argument is given), `user_negative`, `text` and `negative`. Otherwise keep the existing recipe's `style` / `style_negative`.
  - Update the module docstring to say "style template and style negative" instead of "prompt suffix".
- [ ] **Step 4:** Run `.venv/bin/pytest -q tests/test_recipes.py`. Expected: PASS.
- [ ] **Step 5:** Run ruff, then commit `feat(recipes): store style and style negative on recipes`.

---

### Task 3: Compose style in job creation and retry

**Files:**
- Modify: `app/schemas.py` (`JobCreate`)
- Modify: `app/main.py` (`_make_job` ~2167, `retry_job` ~5145, `recipe_from_job` unchanged signature)
- Test: `tests/test_api.py` (model new tests on `test_job_recipe_is_stored_and_reflected_in_snapshot` ~955)

**Interfaces:**
- Consumes: `prompt_style.compose_prompt`, `merge_negative`, `style_record`.
- Produces:
  - `JobCreate.prompt: str = Field(default="", max_length=8000)`
  - `JobCreate.style: str = Field(default="", max_length=2000)`
  - `JobCreate.style_negative: str = Field(default="", max_length=1000)`
  - A `model_validator(mode="after")` that raises `ValueError("prompt is required")` when both `prompt` and `style` are blank. This keeps the 422 for plain empty prompts.
  - In `_make_job`, after composing: when `prompt_style.is_blank(prompt)` and the profile is not `prompt_optional`, raise `WorkflowError("The style has no text of its own. Add a prompt or edit the style.")` (400). The schema check alone can't see this, because `{prompt}` passes it.
  - A job created with a style has `job["params"]["style"]` set to the `style_record(...)` dict; `job["prompt"]` is composed and `job["negative"]` merged.

- [ ] **Step 1: Write failing tests** in `tests/test_api.py`:
  - `test_job_style_composes_prompt_and_records_parts`: POST `/api/jobs` with `prompt="a fox"`, `style="anime {prompt}, cel shading"`. The snapshot's `prompt == "anime a fox, cel shading"` and `params["style"]["user_prompt"] == "a fox"`.
  - `test_job_style_negative_merges`: `negative="blurry"`, `style="anime"`, `style_negative="photo"` give `negative == "blurry, photo"` and `params["style"]["user_negative"] == "blurry"`.
  - `test_empty_prompt_allowed_with_style`: `prompt=""`, `style="anime key visual"` gives 200 and `prompt == "anime key visual"`.
  - `test_empty_prompt_rejected_without_style`: `prompt=""` gives 422.
  - `test_style_that_composes_to_nothing_is_rejected`: `prompt=""`, `style="{prompt}"` on `sdxl_fast` gives 400 with "no text of its own"; on a `prompt_optional` profile it queues.
  - `test_composed_prompt_over_limit_rejected`: `prompt="a"*7990`, `style="{prompt} and more words"` gives 400 with `"too long"` in the detail.
  - `test_job_without_style_has_no_style_record`: `"style" not in params`.
  - `test_retry_applies_style_once`: after a styled job, POST `/api/jobs/{id}/retry`. The new job's `prompt` equals the original composed prompt and `params["style"]` matches.
  - `test_recall_then_generate_composes_once`: POST a job built from a styled job's `params.style.user_prompt` plus the same style (what Create sends after recall). `prompt` equals the original composed prompt, not the style applied twice.
  - `test_retry_revision_appends_to_user_prompt`: retry with `{"revision": "more neon"}` on `prompt="a fox"`, `style="anime {prompt}"` gives `prompt == "anime a fox\n\nAdditional direction: more neon"`.
- [ ] **Step 2:** Run `.venv/bin/pytest -q tests/test_api.py -k "style"`. Expected: FAIL.
- [ ] **Step 3:** Implement the changes:
  - In `_make_job`, before LoRA resolution: `prompt = prompt_style.compose_prompt(data.prompt, data.style)`, `negative = prompt_style.merge_negative(data.negative, data.style_negative)`. Raise `WorkflowError("Prompt with style is too long (max 8000 characters).")` when `len(prompt) > 8000`.
  - Pass the composed `prompt` to `loras.resolve(...)` in place of `data.prompt`. Use `negative` in `validate_request` and in `job_record["negative"]`.
  - After `params` is built, set `params["style"] = record` when `style_record(...)` is not `None`.
  - In `retry_job`, when `job["params"].get("style")` is a dict, rebuild from `user_prompt` (with the revision appended to it) plus `style=text`, `style_negative=negative`, `negative=user_negative`. Otherwise keep the current path. Apply the 8000-char check after composing (it surfaces through `_make_job`).
- [ ] **Step 4:** Run `.venv/bin/pytest -q tests/test_api.py`. Expected: PASS (existing recipe tests updated where they assert `prompt_suffix`; `test_update_recipe_from_job_by_id` ~1009 now asserts `entry["style"] == "soft light"`).
- [ ] **Step 5:** Run ruff and `.venv/bin/pytest -q -n auto -m critical`, then commit `feat(jobs): compose recipe style into job prompts`.

> ⚠️ RECHECK: Confirm the `params["style"]` dict is ignored by `build_workflow` (`app/workflows.py` ~754 merges params into values), by the stable-diffusion.cpp engine (`app/engines/stable_diffusion_cpp.py`) and by paid backend payloads (`app/backends.py`). Verify by grepping for unconditional `params` serialization and by running one styled job per engine family. If a backend forwards unknown params, strip `style` there.

> ⚠️ RECHECK: Other `JobCreate` callers (`app/agent_tools.py`, `app/mcp_server.py`, Studio `_studio_job`, revise paths ~5290) may rely on an empty prompt being rejected by schema. The validator keeps that unless a style is sent. Grep `JobCreate(` and run `tests/test_agent_tools.py` and the MCP tests.

---

### Task 4: Studio items carry the recipe style

**Files:**
- Modify: `app/studio.py` (`recipe_look_params` ~365, `resolve_generation` ~507, `anchor_from_job` ~291)
- Modify: `app/main.py` (`_studio_job` ~7126: pass `style` / `style_negative` into `JobCreate`)
- Modify: `static/studio.js` (preserved keys set ~1929: add `"style", "style_negative"`, keep `"prompt_suffix"` for legacy items)
- Test: `tests/test_studio.py`, `tests/test_t006_studio_frontend.py`

**Interfaces:**
- Consumes: the Task 2 recipe fields and the Task 3 `JobCreate.style` / `style_negative`.
- Produces: `resolve_generation(...)` returns two new keys, `"style": str` and `"style_negative": str`. `"prompt"` is now the user/item prompt without the recipe style (the project `settings.prompt_suffix` is still appended as today when the item has no style key).

- [ ] **Step 1: Write failing tests** in `tests/test_studio.py`:
  - Update the recipe-apply test (~2585/2636): the recipe is posted with `style`. Assert `updated["params"]["style"] == "soft window light"` and `"prompt_suffix" not in updated["params"]`.
  - `test_resolve_generation_returns_item_style_separately`: item params `{"style": "anime {prompt}", "style_negative": "photo"}` and item prompt `"a lantern"` give `resolved["prompt"] == "a lantern"`, `resolved["style"] == "anime {prompt}"` and `resolved["style_negative"] == "photo"`.
  - `test_item_style_suppresses_project_suffix`: project `settings.prompt_suffix="film grain"` with item params `style` present means `"film grain" not in resolved["prompt"]`.
  - `test_legacy_item_prompt_suffix_still_applies`: item params `{"prompt_suffix": "soft light"}` (no `style`) gives `resolved["style"] == "soft light"`.
  - `test_anchor_from_styled_job_keeps_user_prompt`: `anchor_from_job` on a job whose `params.style.user_prompt == "a fox"` stores `anchor["prompt"] == "a fox"`.
  - `test_studio_generate_sends_style_to_job`: generating a styled item gives a job with `params["style"]["text"]` equal to the item style.
  - `test_studio_style_only_item_generates`: empty item prompt with `style="anime key visual"` → 200; with `style="{prompt}"` → 400.
  - In `tests/test_t006_studio_frontend.py` `test_studio_collect_params_preserves_recipe_look_keys`, add `"style"` and `"style_negative"` to the asserted keys.
- [ ] **Step 2:** Run `.venv/bin/pytest -q tests/test_studio.py -k "style or recipe" tests/test_t006_studio_frontend.py`. Expected: FAIL.
- [ ] **Step 3:** Implement the changes:
  - `recipe_look_params` pops `prompt_suffix` / `style` / `style_negative` and writes `params["style"]` and `params["style_negative"]` from the recipe.
  - `resolve_generation` pops `style`, `style_negative` and legacy `prompt_suffix` from item params. The item style is `style` if present, else the legacy item `prompt_suffix`. Append the project suffix to the prompt only when neither item key was present (today's override rule). Return the new keys.
  - `anchor_from_job` uses `params["style"]["user_prompt"]` when present.
  - `_studio_job` passes `style=resolved["style"]`, `style_negative=resolved["style_negative"]`. The region hint and the revision keep modifying the user prompt only.
  - `_studio_job`'s blank check (~7177, "Give this item a prompt or lock a direction first") runs on `compose_prompt(prompt, resolved["style"])` instead of the bare item prompt, using `prompt_style.is_blank`. A style-only item generates; a `{prompt}`-only style with an empty item still gets the 400.
- [ ] **Step 4:** Run `.venv/bin/pytest -q tests/test_studio.py tests/test_t006_studio_frontend.py`. Expected: PASS.
- [ ] **Step 5:** Run ruff and the critical tier, then commit `feat(studio): apply recipe style through the job composer`.

> ⚠️ RECHECK: The Studio inspector shows item params generically. Confirm `style` / `style_negative` don't render as unknown profile fields in the inspector or the "has look" check (`static/studio.js` ~3381). Verify in the running app.

---

### Task 5: Create panel, recipe form and recall

**Files:**
- Modify: `static/app.js`:
  - `applyRecipe` ~8150–8215: stop appending the suffix. Keep `if (recipe.prompt) box.value = recipe.prompt`.
  - `deselectRecipe` ~8038: clear the box only when it equals the starter prompt, and drop the suffix string surgery.
  - `renderRecipes` ~8000: add the Style preview under the chip.
  - Generate payload ~5045: add `style` / `style_negative` from `activeRecipe()`, and use `prompt: prompt || (activeRecipe()?.style ? "" : profile.name)`.
  - The blank check in `generate()` (~5010, "Write a prompt first.") passes when the active recipe's style has text of its own (a JS mirror of `is_blank` on the style with `{prompt}` removed). A `{prompt}`-only style with an empty box still shows the toast.
  - Recall from job ~9080–9092: the box uses `job.params?.style?.user_prompt ?? job.prompt`, and `#negative` uses `user_negative` when present.
  - Save-result-as-recipe ~8297: prompt from `user_prompt` when present.
  - Recipe form / view / import keys ~8316, 8368, 8401, 8421, 8804, 8819, 8869, 8997: `prompt_suffix` → `style`, plus `style_negative`.
- Modify: `templates/index.html`:
  - `#recipe-form-modal`: rename the Prompt label to "Starter prompt", replace `#recipe-suffix` with `#recipe-style` (maxlength 2000) and add `#recipe-style-negative` (maxlength 1000).
  - `#recipe-active` gains a `#recipe-style-preview` slot.
  - The Recipes tab help text ~465 mentions Style.
- Modify: `tests/recipe-apply-fixture.js`, `tests/test_t004_frontend.py`

**Interfaces:**
- Consumes: the Task 2 recipe fields and the Task 3 request fields.
- Produces: DOM ids `#recipe-style`, `#recipe-style-negative`, `#recipe-style-preview`. Form placeholder for `#recipe-style`: `anime key visual of {prompt}, cel shading, vibrant`, or, when `selectedProfile()?.input_kind === "image"`, `Restyle this image as a cel-shaded anime frame. {prompt}`.

- [ ] **Step 1: Write failing tests:**
  - `tests/recipe-apply-fixture.js`: add a case where applying `{style: "anime {prompt}", prompt: ""}` leaves `#prompt` empty, and the captured `/api/jobs` body has `style === "anime {prompt}"` and `prompt === ""`. Add a case where `{style: "{prompt}"}` with an empty box makes no `/api/jobs` call and shows the "Write a prompt first." toast. Add a case where deselect with user-typed text leaves the text untouched. Update the `recipe(...)` helper to accept `style`.
  - `tests/test_t004_frontend.py`, `test_recipe_prompt_is_a_field_and_stays_out_of_recipe_list_labels`: replace `'"prompt", "prompt_suffix"'` with `'"prompt", "style", "style_negative"'`. Assert `id="recipe-style"`, `id="recipe-style-negative"`, `id="recipe-style-preview"` and `appendRecipeViewRow(grid, "Starter prompt", recipe.prompt)`. Assert `"prompt_suffix"` does not appear in `applyRecipe`'s body.
- [ ] **Step 2:** Run `.venv/bin/pytest -q tests/test_t004_frontend.py`. Expected: FAIL.
- [ ] **Step 3:** Implement the `static/app.js` and `templates/index.html` changes listed above. The preview text is `Style · ${style}`, truncated to 80 chars, with the full text in `title`. It is hidden when the style is blank.
- [ ] **Step 4:** Run `.venv/bin/pytest -q tests/test_t004_frontend.py tests/test_t006_studio_frontend.py`. Expected: PASS.
- [ ] **Step 5:** Manual check: `KIYORA_NO_BROWSER=1 kiyora start`. Apply the anime sample on flux3_edit, type "make the lights look more neon", generate, and confirm the result prompt shows the composed text while the box keeps only the user text. Then commit `feat(recipes): keep the prompt box to user text and show the active style`.

> ⚠️ RECHECK: Auto-enhance on Generate (`prompt_enhance_default`) must still enhance only the box text. Confirm in `static/app.js` that it reads `#prompt` before the payload is built.

---

### Task 6: Kira catalogue, agent guidance and docs

**Files:**
- Modify: `app/main.py` `_live_ui_state` ~3948: replace `"prompt_suffix"` with `"style": (item.get("style") or "")[:200]` and `"style_negative": (item.get("style_negative") or "")[:200]`.
- Modify: `.opencode/skills/model-selection/SKILL.md` ~80: "prompt suffix" → "style and style negative".
- Modify: `docs/guides/recipes-and-studio.md` (Style section, `{prompt}` rule, Starter prompt, legacy `prompt_suffix` alias, Studio application), `docs/reference/api.md` (`POST /api/jobs` optional `style` / `style_negative`; recipe body fields), `docs/assistant-map.md` ~284 (new ids).
- Test: `tests/test_api.py` (or `tests/test_assistant_provider_wiring.py` if `_live_ui_state` is only reachable there)

- [ ] **Step 1: Write the failing test** `test_live_ui_state_lists_recipe_style`: with a recipe `{style: "anime", style_negative: "photo"}` saved, `await main._live_ui_state({}, admin=False)` gives `recipes[0]["style"] == "anime"` and has no `prompt_suffix` key.
- [ ] **Step 2:** Run it. Expected: FAIL.
- [ ] **Step 3:** Implement the catalogue change, then edit the docs and the skill text.
- [ ] **Step 4:** Run the test, ruff, `.venv/bin/pytest -q -n auto -m critical` and the full touched-module list from Global Constraints. Expected: all PASS.
- [ ] **Step 5:** Commit `docs(recipes): document recipe style` (catalogue code may go in the same commit as `feat(kira): expose recipe style in the catalogue` if kept separate).

> ⚠️ RECHECK: `catalog.json` (written ~3553) and the MCP server may expose recipes with their own field list. Grep `"recipes"` in `app/main.py` ~3514 and `app/mcp_server.py`, and confirm external agent tools are not relying on `prompt_suffix`. This field crosses into agent prompts, so mention the rename in the PR description.

---

### Task 7: Kira and MCP recipe tools

**Files:**
- Modify: `app/agent_tools.py` (after the Studio tools, ~line 1040)
- Modify: `.opencode/agents/kira-guide.md` (permission entries after `kiyora_studio_accept` ~line 133; the "Studio" tool line ~243)
- Test: `tests/test_agent_tools.py`, `tests/test_chat_actions.py` (existing permission test covers the names)

**Interfaces:**
- Consumes: `GET /api/recipes` (already filtered by `_allowed_recipes()`), `POST /api/recipes`, `POST /api/studio/projects/{project_id}/items/{item_id}/recipe`; recipe fields from Task 2.
- Produces:
  - `@_tool()` `async def kiyora_list_recipes(api: AgentAPI) -> dict[str, Any]` returning `{"recipes": [{"id", "name", "description", "profile", "style", "style_negative", "has_starter_prompt": bool}]}`. `style` is cut to 400 chars, `style_negative` to 200.
  - `@_tool(writes=True)` `async def kiyora_save_recipe(api: AgentAPI, name: str | None = None, profile: str | None = None, style: str | None = None, style_negative: str | None = None, description: str | None = None, recipe_id: str | None = None) -> dict[str, Any]`. `None` means "leave as is"; `""` means "clear". On create, `name`, `profile` and `style` are required (`AgentToolError` otherwise). On update it first reads the recipe from `GET /api/recipes`, merges only the non-`None` fields onto it, then posts the whole record. It returns the same slim shape. An unknown `recipe_id` raises `AgentToolError("Recipe not found")`.
  - `@_tool(writes=True)` `async def kiyora_studio_apply_recipe(api: AgentAPI, project_id: str, item_id: str, recipe_id: str) -> dict[str, Any]` returning `slim_project(...)` of the updated project.

- [ ] **Step 1: Write the failing tests** in `tests/test_agent_tools.py`, using the file's existing fake-API pattern:
  - `test_list_recipes_tool_returns_slim_style_fields`: one recipe with a 900-char style gives `len(result["recipes"][0]["style"]) == 400` and `has_starter_prompt is False` when `prompt == ""`.
  - `test_save_recipe_tool_creates_with_style`: the posted body has `style`, `style_negative` and `profile`, and has no `prompt_suffix`.
  - `test_save_recipe_tool_update_keeps_unpassed_fields`: an existing recipe with `loras`, `presets`, `prompt="a fox"`, `description="d"`, `style_negative="photo"`. Saving with only a new `style` posts a body with the same `loras`, `presets`, `prompt`, `description` and `style_negative`.
  - `test_save_recipe_tool_empty_string_clears`: `style_negative=""` on update posts `style_negative == ""`; `description` (omitted) is unchanged.
  - `test_save_recipe_tool_unknown_id_errors`: raises `AgentToolError` matching "Recipe not found".
  - `test_apply_recipe_tool_never_queues_a_job`: the only calls made are the recipe POST and no `/api/jobs` call.
  - Extend `test_registry_leaves_out_destructive_actions_and_honours_read_only`: `kiyora_list_recipes` is in the read-only set; `kiyora_save_recipe` and `kiyora_studio_apply_recipe` are not. Kira and MCP both derive their tool lists from this registry (`app/mcp_server.py` ~108); add one assertion that the MCP list in read-only mode omits the two writes.
- [ ] **Step 2:** Run `.venv/bin/pytest -q tests/test_agent_tools.py -k recipe`. Expected: FAIL (unknown tools).
- [ ] **Step 3:** Implement the three tools with one-line docstrings Kira reads as the tool description, e.g. "Save a recipe with a Style template; use {prompt} where the user's text goes." Add the three `- action:` permission entries to `kira-guide.md`, and add the names to its "Studio" tool line.
- [ ] **Step 4:** Run `.venv/bin/pytest -q tests/test_agent_tools.py tests/test_chat_actions.py tests/test_agent_policy.py`. Expected: PASS, including `test_guide_permissions_and_plugin_cover_every_studio_tool`.
- [ ] **Step 5:** Commit `feat(kira): add recipe tools`.

> ⚠️ RECHECK: `tests/test_agent_policy.py` may assert a fixed tool list or per-tool limits (queue cap, waits). Confirm the new writes need no extra policy entry. Grep `AGENT_OPS` and `KIRA_TOOL_SETTINGS` usages.
>
> Kira and MCP both derive tools from the `app/agent_tools.py` registry; run the SDK-gated MCP tests too (`.venv/bin/pytest -q tests -k mcp`).

---

### Task 8: Style in Kira's snapshot, guidance skill and docs

**Files:**
- Modify: `static/app.js` `chatUiSnapshot()` ~11105: add `recipe_id: state.activeRecipeId || null`.
- Modify: `app/main.py` `_assistant_browser_state` ~3784: resolve `recipe_id` against `_allowed_recipes()` into `state["recipe"] = {"id", "name", "style": style[:300]}`; drop it when unknown or not allowed. In `_studio_ui_snapshot` ~3770, add `"style": (params.get("style") or "")[:300]` to `selected_item` when the item has one.
- Create: `.opencode/skills/style-and-palette/SKILL.md` (Style part; PR 2 adds the palette part).
- Modify: `.opencode/agents/kira-guide.md`: add a `- action: skill` / `resource: "style-and-palette"` / `effect: allow` entry beside the other skills (~23–32), and the name to the project skills line (~192).
- Modify: `app/sandbox.py`: Guide staging lists skills by name twice. Replace both lists with one module tuple `GUIDE_SKILLS` (including `"style-and-palette"`) used by `_guide_sources()` (~301, which also drives `_guide_stamp` cache invalidation) and the copy loop in `_copy_guide_runtime` (~335).
- Modify: `tests/test_chat_phase1.py` (`test_project_skills_are_available` ~609: add the skill), `tests/test_sandbox.py`.
- Modify: `docs/guides/kira.md` (tool list ~82 and snapshot paragraph ~138), `docs/guides/mcp.md` (tool list ~67).
- Test: `tests/test_studio.py`, `tests/test_api.py` (or wherever `_assistant_browser_state` is already tested), `tests/test_chat_phase1.py` if it lists skills.

**Interfaces:**
- Consumes: the Task 7 tools; item params `style` from Task 4.
- Produces: snapshot keys `browser.recipe = {id, name, style}` and `studio.selected_item.style`.

- [ ] **Step 1: Write the failing tests:**
  - `test_browser_state_resolves_active_recipe_style`: with a saved recipe `{id: "r1", name: "Anime-mize", style: "anime {prompt}"}`, `main._assistant_browser_state({"recipe_id": "r1"})["recipe"] == {"id": "r1", "name": "Anime-mize", "style": "anime {prompt}"}`.
  - `test_browser_state_drops_unknown_recipe`: `{"recipe_id": "nope"}` gives no `recipe` key.
  - `test_guide_runtime_stages_style_and_palette_skill` (`tests/test_sandbox.py`, modelled on `test_guide_runtime_is_repository_free` ~180): a fresh `ensure_guide_root` copies `.opencode/skills/style-and-palette/SKILL.md`; touching that file and calling it again refreshes the staged copy.
  - `test_studio_ui_snapshot_includes_selected_item_style`, modelled on `test_studio_ui_snapshot_describes_the_open_project` (~1663): item params `{"style": "anime {prompt}"}` give `snapshot["selected_item"]["style"] == "anime {prompt}"`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement the snapshot changes. Write the skill with this content (exact copy, keep it short):

```markdown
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
```

  Update the docs tool lists and add one sentence on the snapshot keys.
- [ ] **Step 4:** Run the Step 1 tests, `.venv/bin/pytest -q tests/test_chat_phase1.py tests/test_chat_actions.py`, ruff and the critical tier. Expected: PASS.
- [ ] **Step 5:** Commit `feat(kira): show recipe style in the assistant snapshot`.

> ⚠️ RECHECK: Kira's vision depends on the selected chat model (`KIYORA_CHAT_VISION_MODEL` fallback). Check that a turn with an attached image and these tools works on the default model, or say in the skill that Kira asks for a description when no vision model is set.

---

### Task 9: Remove planning assets (run only after review passes, immediately before merge)

**Files:**
- Delete: `docs/superpowers/specs/2026-12-31-recipe-style-design.md`, `docs/superpowers/plans/2026-12-31-recipe-style.md`, `docs/superpowers/mocks/2026-12-31-recipe-style.html`

- [ ] **Step 1:** Confirm the review has passed and CI is green on the PR head.
- [ ] **Step 2:** Remove the files and commit:

```bash
git rm -- docs/superpowers/specs/2026-12-31-recipe-style-design.md docs/superpowers/plans/2026-12-31-recipe-style.md docs/superpowers/mocks/2026-12-31-recipe-style.html
git commit -m "chore(recipes): remove planning notes"
```

- [ ] **Step 3:** `git ls-files docs/superpowers | grep recipe-style` prints nothing. `git grep -n "superpowers\|planning mock" -- app static templates tests docs/guides docs/reference` prints nothing, so no process references are left (AGENTS.md).
- [ ] **Step 4:** Re-read the PR description and remove any planning or process references. Push, then wait for CI on the new head before merging (squash per CONTRIBUTING).
