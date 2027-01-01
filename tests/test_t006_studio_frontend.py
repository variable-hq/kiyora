import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_studio_stage_b_tree_and_sheet_contracts():
    html = (ROOT / "templates/index.html").read_text()

    assert 'id="studio-project-list"' in html
    assert 'role="navigation"' in html
    assert 'role="tree"' not in html
    assert 'role="treeitem"' not in html
    assert 'id="studio-board"' in html
    assert 'id="studio-inspector"' in html
    assert 'id="studio-inspector-scrim"' in html
    assert 'id="studio-inspector-close"' in html
    assert 'id="studio-inspector-open"' in html
    assert 'aria-labelledby="studio-inspector-title"' in html
    assert 'tabindex="-1"' in html


def test_studio_scene_state_and_property_markers_are_wired():
    js = (ROOT / "static/studio.js").read_text()

    assert "function studioSceneNumber" in js
    assert "function studioItemState" in js
    assert '"Accepted"' in js
    assert '"Generating"' in js
    assert '"Take ready"' in js
    assert "studioNavigationFocusKey" in js
    assert "restoreStudioNavigationFocus" in js
    assert 'scene.className = "studio-tree-scene"' in js
    assert 'card.className = "studio-card"' in js
    assert "studio-property-state" in js
    assert "studio-item-prompt" in js
    assert "studio-item-params" in js
    assert "studio-item-refs" in js
    assert "studio-item-cast" in js


def test_studio_flow_handlers_remain_preserved():
    js = (ROOT / "static/studio.js").read_text()

    for call in (
        '$("#btn-studio-draft").addEventListener("click", draftStudioTakes)',
        'lock.addEventListener("click", () => lockStudioTake(job))',
        'accept.addEventListener("click", () => acceptStudioTake(item, job))',
        'compare.addEventListener("click", () => studioCompareTake(job, item))',
        'generate.addEventListener("click", () => generateStudioItem(item))',
    ):
        assert call in js


def test_studio_sheet_suspends_for_cast_and_compare():
    studio_js = (ROOT / "static/studio.js").read_text()
    compare_js = (ROOT / "static/compare.js").read_text()
    css = (ROOT / "static/app.css").read_text()

    assert "openStudioNestedDialog" in studio_js
    assert "handleStudioNestedDialogKeyboard" in studio_js
    assert "openStudioNestedDialog($(\"#studio-cast-modal\"))" in studio_js
    assert 'openStudioNestedDialog($("#compare-modal"))' in compare_js
    assert ".modal.studio-nested-dialog" in css
    assert ".kiyora-stopped { position: fixed; inset: 0; z-index: 90" in css


def test_stopped_takeover_suspends_studio_without_changing_create_compare():
    studio_js = (ROOT / "static/studio.js").read_text()
    compare_js = (ROOT / "static/compare.js").read_text()
    app_js = (ROOT / "static/app.js").read_text()

    assert "suspendStudioForStopped" in studio_js
    assert "suspendStudioForStopped();" in app_js
    assert 'openStudioNestedDialog($("#compare-modal"))' in compare_js
    nested = compare_js.index("const nested = openStudioNestedDialog")
    focus = compare_js.index('$("#btn-close-compare").focus()', nested)
    assert focus < compare_js.index("return;", focus)
    assert "event.currentTarget" in studio_js


def test_studio_keyboard_and_responsive_sheet_fixture():
    result = subprocess.run(
        ["node", str(ROOT / "tests/t006-studio-keyboard-fixture.js")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "Studio activation, refresh, sheet and nested-dialog fixture: PASS" in result.stdout


def test_studio_layout_uses_two_stage_responsive_breakpoints():
    css = (ROOT / "static/app.css").read_text()

    assert "@media (max-width: 1060px)" in css
    assert "@media (max-width: 700px)" in css
    assert ".studio-grid {\n  display: grid;\n  grid-template-columns: var(--pane-a, 240px) minmax(0, 1fr) var(--pane-c, 320px)" in css
    assert ".studio-grid { grid-template-columns: 216px minmax(0, 1fr); }" in css
    assert ".studio-inspector {" in css
    assert ".studio-inspector.sheet-open" in css
    assert "position: fixed" in css
    assert ".studio-inspector-scrim" in css


def test_studio_recipe_and_batch_pause_controls_are_wired():
    html = (ROOT / "templates/index.html").read_text()
    js = (ROOT / "static/studio.js").read_text()

    assert 'id="btn-studio-batch-pause"' in html
    assert "toggleStudioBatchPause" in js
    assert "/batch-pause" in js
    assert "studio-item-recipe" in js
    assert "studio-item-recipe-select" in js
    assert "btn-studio-apply-recipe" in js
    assert "/recipe" in js


def test_batch_edit_profile_selector_is_persisted_per_item():
    html = (ROOT / "templates/index.html").read_text()
    js = (ROOT / "static/studio.js").read_text()

    assert 'id="studio-edit-profile"' in html
    assert "studioEditProfiles" in js or "editProfiles: new Map()" in js
    assert "renderStudioEditProfile" in js
    assert "studioSelectedEditProfile" in js
    assert "STUDIO.editProfiles.set" in js
    assert "profile," in js
    assert "body.profile = profile" in js


def test_studio_recipe_params_and_profile_choice_fixture():
    result = subprocess.run(
        ["node", str(ROOT / "tests/studio-recipes-profile-fixture.js")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "Studio recipe params and profile choice fixture: PASS" in result.stdout


def test_studio_region_lasso_fixture():
    result = subprocess.run(
        ["node", str(ROOT / "tests/studio-region-lasso-fixture.js")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "Studio area lasso fixture: PASS" in result.stdout


def test_studio_region_modal_has_mode_toggle():
    html = (ROOT / "templates/index.html").read_text()
    js = (ROOT / "static/studio-region.js").read_text()

    assert 'id="btn-region-mode-rect"' in html
    assert 'id="btn-region-mode-lasso"' in html
    assert 'id="region-lasso"' in html
    assert 'id="region-hint"' in html
    assert '<kbd class="kbd">Esc</kbd>' in html
    assert '"Drag a box. ← → ↑ ↓ move, Alt + arrows resize."' in js
    assert (
        '"Drag to trace the area to change. Pointer only; use Rectangle for keyboard."'
        in js
    )
    assert "hint.textContent = regionHint(mode);" in js


def test_studio_region_area_threshold_matches_server():
    js = (ROOT / "static/studio-region.js").read_text()
    py = (ROOT / "app/studio.py").read_text()
    assert "const LASSO_MIN_AREA = 0.0001;" in js
    assert "LASSO_MIN_AREA = 0.0001" in py
    assert "const LASSO_COLLINEAR_TOLERANCE = 0.0002;" in js
    assert "LASSO_COLLINEAR_TOLERANCE = 0.0002" in py


def test_studio_region_preview_uses_shared_mark():
    js = (ROOT / "static/studio.js").read_text()

    assert "StudioRegion.mark(region, stale)" in js
    assert 'mark.className = "region-mark"' not in js


def test_studio_collect_params_preserves_recipe_look_keys():
    js = (ROOT / "static/studio.js").read_text()

    for key in (
        "negative", "prompt_suffix", "style", "style_negative", "loras", "lora_mode",
        "seed", "region", "palette",
    ):
        assert f'"{key}"' in js.split("const preserved = new Set([", 1)[1].split("]);", 1)[0]
    assert "function studioItemProfileChoice(item)" in js
    assert "if (chosenProfile) body.profile = chosenProfile;" in js
    assert "delete STUDIO.itemProfiles[item.id];" in js


def test_studio_recipe_shows_style_rows_and_style_help():
    js = (ROOT / "static/studio.js").read_text()
    start = js.index("function renderStudioRecipe(item)")
    end = js.index("\nasync function applyStudioRecipe", start)
    recipe = js[start:end]
    assert "suffix" not in recipe.lower()
    assert "Style negative" in recipe
    assert "The Style is added to the scene prompt when generating." in recipe

    result = subprocess.run(
        ["node", str(ROOT / "tests/studio-recipe-style-fixture.js")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "Studio recipe style fixture: PASS" in result.stdout


def test_studio_palette_controls_are_wired():
    html = (ROOT / "templates/index.html").read_text()
    studio_js = (ROOT / "static/studio.js").read_text()
    main_py = (ROOT / "app/main.py").read_text()

    assert 'id="studio-palette"' in html
    assert "studio-color-palette.js" in html
    assert "studio-item-palette" in studio_js
    assert "studio-item-palette-mode" in studio_js
    assert "studio-take-grade" in studio_js
    assert "/api/studio/palettes" in studio_js
    assert "studio-color-palette.js" in main_py


def test_studio_color_palette_fixture():
    result = subprocess.run(
        ["node", str(ROOT / "tests/studio-color-palette-fixture.js")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "Studio color palette fixture: PASS" in result.stdout


def test_studio_palette_persistence_fixture():
    result = subprocess.run(
        ["node", str(ROOT / "tests/studio-palette-persistence-fixture.js")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "Studio palette persistence fixture: PASS" in result.stdout

def test_studio_extract_controls_are_wired():
    js = (ROOT / "static/studio.js").read_text()
    css = (ROOT / "static/app.css").read_text()
    for marker in ("function renderStudioExtract", "function runStudioExtract",
                   "function fileStudioExtractions", "studio-extract-target",
                   "data-studio-extract", "/extract", "studio-cast-thumb"):
        assert marker in js
    assert ".studio-cast-thumb" in css and ".studio-extract" in css
    assert "Extracting… it joins the cast when done." in js
    assert "Not in cast yet" in js and "Removed from cast" in js
    assert "Extract failed ·" in js
    assert "STUDIO.extractFiling" in js
