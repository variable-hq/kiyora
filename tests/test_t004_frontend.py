import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_create_regions_preserve_contract_ids_and_order():
    html = (ROOT / "templates/index.html").read_text()

    for element_id in (
        "view-create",
        "profile",
        "prompt",
        "history-list",
        "metrics-cards",
        "recipe-list",
        "result-media",
        "create-status-bar",
        "metrics-resources",
        "btn-cmdk",
        "cmdk",
        "phone-tabs",
    ):
        assert f'id="{element_id}"' in html

    # Three panes: composer, monitor stage, then the History / Metrics / Recipes tabs.
    assert (
        html.index('id="view-create"')
        < html.index('id="prompt"')
        < html.index('id="btn-generate"')
        < html.index('class="stagecol result"')
        < html.index('id="result-media"')
        < html.index('id="create-panel-history"')
        < html.index('id="create-panel-metrics"')
        < html.index('id="create-panel-recipes"')
        < html.index('id="btn-save-recipe"')
        < html.index('id="create-status-bar"')
    )
    assert 'class="panel composer"' not in html


def test_create_tabs_and_status_bar_replace_the_old_bottom_bar():
    html = (ROOT / "templates/index.html").read_text()

    for name in ("history", "metrics", "recipes"):
        assert f'data-create-tab="{name}"' in html
        assert f'id="create-panel-{name}"' in html
    assert 'id="history-page-size"' in html
    status = html[html.index('id="create-status-bar"') : html.index("</main>")]
    assert 'id="metrics-resources"' in status
    assert 'id="statusbar-stats"' in status
    assert 'id="btn-free-memory"' in status
    metrics = html[
        html.index('id="create-panel-metrics"') : html.index('id="create-panel-recipes"')
    ]
    assert 'id="metrics-cards"' in metrics
    assert 'id="metrics-panel-resources"' in metrics
    assert 'data-resource-grid' in metrics
    assert 'id="btn-metrics-open"' in metrics
    assert "icon-external" in metrics
    assert 'id="recipes-tray"' not in html
    assert 'id="mode-switch"' not in html


def test_recipe_prompt_is_a_field_and_stays_out_of_recipe_list_labels():
    html = (ROOT / "templates/index.html").read_text()
    js = (ROOT / "static/app.js").read_text()

    assert 'id="recipe-prompt"' in html
    assert 'id="recipe-style"' in html
    assert 'id="recipe-style-negative"' in html
    assert 'id="recipe-style-preview"' in html
    assert '$("#recipe-prompt").value = options.prompt || ""' in js
    assert 'prompt: $("#recipe-prompt").value.trim()' in js
    assert 'appendRecipeViewRow(grid, "Starter prompt", recipe.prompt)' in js
    assert '"prompt", "style", "style_negative"' in js
    assert 'if (recipe.prompt) box.value = recipe.prompt' in js
    tile_start = js.index("function buildRecipeTile(recipe)")
    tile_end = js.index("function renderRecipes()", tile_start)
    tile = js[tile_start:tile_end]
    assert "recipe.prompt" not in tile
    assert '"Prompt"' not in tile


def test_recipe_form_orders_style_and_styles_preview():
    html = (ROOT / "templates/index.html").read_text()
    css = (ROOT / "static/app.css").read_text()

    order = [
        html.index(f'id="{element_id}"')
        for element_id in (
            "recipe-name",
            "recipe-style",
            "recipe-style-negative",
            "recipe-prompt",
            "recipe-description",
        )
    ]
    assert order == sorted(order)
    assert '<span class="hint"><code>{prompt}</code>' in html
    rule = css[css.index(".style-preview {"):]
    rule = rule[: rule.index("}")]
    assert "white-space: nowrap;" in rule
    assert "overflow: hidden;" in rule
    assert "text-overflow: ellipsis;" in rule
    assert "border: 1px dashed var(--line-2);" in rule


def test_recipes_capture_reference_pointers_and_use_available_pane_space():
    js = (ROOT / "static/app.js").read_text()
    css = (ROOT / "static/app.css").read_text()

    tile_start = js.index("function buildRecipeTile(recipe)")
    tile_end = js.index("function renderRecipes()", tile_start)
    tile = js[tile_start:tile_end]
    assert "refs.length ? `ref: ${refs.length}` : null" in tile
    assert "Expected references:" not in tile

    payload_start = js.index("function currentRecipePayload(extra = {})")
    payload_end = js.index("function saveCurrentRecipe()", payload_start)
    payload = js[payload_start:payload_end]
    assert 'prompt: $("#prompt").value.trim()' in payload
    assert "upload_id: upload.id" in payload

    apply_start = js.index("async function applyRecipe(")
    apply_end = js.index("function currentRecipePayload", apply_start)
    apply = js[apply_start:apply_end]
    assert "prompt_suffix" not in apply
    assert "resolveRecipeUploads(state.expectedRefs, previousUploads)" in apply
    assert apply.count("if (applyToken !== state.recipeApplyToken) return null;") == 2
    assert "missingRecipeRefLabels()" in apply
    assert "/api/uploads/" in js[js.index("async function resolveRecipeUploads") : apply_start]
    assert "invalidateRecipeApply();" in js[
        js.index("function deselectRecipe(recipe)") : js.index("function recipeRefLabel")
    ]
    uploads = js[js.index("async function uploadFiles"):js.index("function profileAcceptsReference")]
    assert "invalidateRecipeApply();" in uploads
    assert "if (uploadToken !== state.recipeApplyToken) return;" in uploads
    assert "placeReferenceUpload(upload, target);" in uploads
    preview = js[js.index("function renderPreview()"):js.index("async function uploadFiles")]
    assert "state.referenceReplaceTarget = upload;" in preview

    assert ".create .pane.r:has(#create-panel-recipes:not([hidden]))" in css
    assert "align-self: start;" in css[
        css.index(".create .pane.r:has(#create-panel-recipes:not([hidden]))") :
    ][:120]
    menu = css[css.index(".recipe-menu-pop {"):]
    assert "position: fixed;" in menu[: menu.index("}")]
    assert "max-height: calc(100vh - 16px);" in menu[: menu.index("}")]
    assert "placeRecipeMenu(summary, pop)" in js
    assert 'window.addEventListener("resize", closeRecipeMenus)' in js
    assert "max-height: calc(100vh - 44px - 37px);" in css


def test_recipe_apply_race_and_partial_references_fixture():
    result = subprocess.run(
        ["node", str(ROOT / "tests/recipe-apply-fixture.js")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "Recipe apply fixture: PASS" in result.stdout


def test_reference_slot_replacement_and_stale_upload_fixture():
    result = subprocess.run(
        ["node", str(ROOT / "tests/reference-slot-fixture.js")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "Reference slot replacement fixture: PASS" in result.stdout


def test_profile_reload_discards_pending_upload_fixture():
    result = subprocess.run(
        ["node", str(ROOT / "tests/profile-reload-upload-fixture.js")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "Profile reload upload fixture: PASS" in result.stdout
    js = (ROOT / "static/app.js").read_text()
    load = js[js.index("async function loadProfiles()"):js.index("function renderProfileHint")]
    assert load.count("invalidateRecipeApply();") == 2


def test_engine_cards_use_the_radio_without_duplicate_select_buttons():
    js = (ROOT / "static/app.js").read_text()
    render = js[js.index("function renderEngines()"):js.index("async function loadEngines()")]
    assert 'radio.type = "radio"' in render
    assert 'radio.addEventListener("change", () => selectEngine(engineId))' in render
    assert "engine-select-" not in render
    assert "useButton" not in render
    assert 'info.active ? "Active" :' not in render


def test_header_command_bar_resizes_without_overlapping_right_controls():
    css = (ROOT / "static/app.css").read_text()
    topbar = css[css.index("\n.topbar {") :]
    topbar = topbar[: topbar.index("}")]
    assert (
        "grid-template-columns: minmax(max-content, 1fr) minmax(0, 440px) minmax(max-content, 1fr);"
        in topbar
    )
    tablet = css[css.index("@media (max-width: 1060px)"):]
    assert "grid-template-columns: max-content minmax(0, 1fr) max-content;" in tablet[:1500]
    cmd = css[css.index("\n.cmd {") :]
    cmd = cmd[: cmd.index("}")]
    assert "width: 100%;" in cmd
    assert "min-width: 0;" in cmd


def test_status_bar_spans_create_below_the_panes():
    html = (ROOT / "templates/index.html").read_text()
    css = (ROOT / "static/app.css").read_text()

    create = html[html.index('id="view-create"') : html.index("</main>")]
    after_side_pane = create[create.index("</aside>", create.index('class="pane r"')) :]
    assert 'id="create-status-bar"' in after_side_pane
    assert 'id="metrics-resources" data-resource-grid' in after_side_pane
    bar = css[css.index("\n.statusbar {") :]
    assert "grid-column: 1 / -1;" in bar[: bar.index("}")]
    assert ".create > .pane-resizer { grid-area: 1 / 1 / 2 / -1; }" in css
    side = css[css.index("\n.pane.r {") :]
    assert "contain: size;" in side[: side.index("}")]
    stacked = css[css.index("  .create .pane.r {\n    grid-column: 1 / -1;") :]
    assert "contain: none;" in stacked[: stacked.index("}")]


def test_history_results_use_native_keyboard_open_controls():
    js = (ROOT / "static/app.js").read_text()

    assert 'open.type = "button"' in js
    assert 'open.className = "history-open"' in js
    assert 'open.setAttribute("aria-label", open.title)' in js
    assert 'open.addEventListener("click", () => openHistoryJob(job, { scroll: true }))' in js
    assert 'item.addEventListener("click"' not in js


def test_result_favorite_toggle_is_wired():
    html = (ROOT / "templates/index.html").read_text()
    js = (ROOT / "static/app.js").read_text()
    css = (ROOT / "static/app.css").read_text()

    assert 'id="btn-favorite"' in html
    assert 'aria-pressed="false"' in html
    assert "icons.svg#icon-star" in html
    assert "function renderFavoriteButton" in js
    assert "async function toggleFavorite" in js
    assert '"/favorite"' in js
    assert "state.favoritePending" in js
    assert "button.disabled = Boolean(job" not in js
    assert 'button.setAttribute("aria-disabled", "true")' in js
    assert 'button.setAttribute("aria-label", `Favorite ${job ? jobTitle(job) : "result"}`)' in js
    assert '$("#btn-favorite").addEventListener("click", toggleFavorite)' in js
    assert "#btn-favorite.on" in css
    assert "#btn-favorite.on svg { fill: currentColor; }" in css


def test_history_controls_support_first_page_twenty_results_and_inline_see_all():
    html = (ROOT / "templates/index.html").read_text()
    js = (ROOT / "static/app.js").read_text()
    css = (ROOT / "static/app.css").read_text()

    assert '<option value="20">20</option>' in html
    assert 'id="btn-history-first"' in html
    assert "icon-first" in html
    history_bar = html[html.index('id="history-bar"') : html.index('id="history-select-bar"')]
    assert 'id="btn-see-all"' in history_bar
    assert "#btn-history-first" in js
    assert "HISTORY_PAGE_SIZES = [5, 10, 15, 20]" in js
    pane = css[css.index(".pane.r {") :]
    pane_rule = pane[: pane.index("}")]
    assert "align-self" not in pane_rule
    assert "max-height: calc(100vh - 44px)" in pane_rule
    assert "overflow-y: auto" in css[css.index(".tab-panel {") :][:300]
    assert ".statusbar .hover-tip::after { box-sizing: border-box; top: auto; bottom:" in css


def test_profile_helper_text_is_neutral_and_warnings_stay_amber():
    html = (ROOT / "templates/index.html").read_text()
    css = (ROOT / "static/app.css").read_text()
    js = (ROOT / "static/app.js").read_text()

    note = css[css.index(".note {") : css.index(".field-error")]
    assert "border: 1px solid var(--line)" in note
    assert "background: var(--inset)" in note
    assert ".note.warn" in note
    assert 'id="profile-warnings"' in html
    assert 'id="profile-description"' in html
    assert 'id="profile-tip"' in html
    assert 'warningsEl.textContent = warnings.join(" ")' in js
    assert "descriptionEl.textContent = description" in js
    assert "tipEl.textContent = helper" in js


def test_create_tabs_support_arrow_home_and_end_navigation():
    js = (ROOT / "static/app.js").read_text()

    assert 'for (const tab of $$("[data-create-tab]"))' in js
    assert "handleCreateTabKeydown" in js
    assert "setCreateTab(tabs[target].dataset.createTab, { focus: true })" in js
    assert "panel.hidden = !active" in js


def test_kira_overlay_and_monitor_status_keep_existing_controls():
    html = (ROOT / "templates/index.html").read_text()
    js = (ROOT / "static/app.js").read_text()

    assert 'id="chat-scrim"' in html
    assert 'id="btn-chat"' in html
    assert 'aria-controls="chat-drawer" aria-expanded="false"' in html
    assert 'role="dialog" aria-modal="true"' in html
    assert 'id="monitor-job-status"' in html
    assert 'id="job-status"' in html
    assert '"#monitor-job-status"' in js
    assert '$("#chat-scrim").addEventListener("click", closeChat)' in js
    assert 'document.addEventListener("keydown", handleChatKeyboard)' in js


def test_create_responsive_layout_and_status_are_wired():
    css = (ROOT / "static/app.css").read_text()
    js = (ROOT / "static/app.js").read_text()

    assert "grid-template-columns: var(--pane-a, 288px) minmax(0, 1fr) var(--pane-c, 320px)" in css
    assert "@media (max-width: 1060px)" in css
    assert "@media (max-width: 700px)" in css
    assert ".tabbar {" in css
    assert "body:has(.chat-drawer:not(.hidden)) { overflow: hidden; }" not in css
    assert "function renderCreateStatusBar()" in js
    assert "renderCreateStatusBar();" in js
    assert "function bindPhoneTabs()" in js


def test_kira_overlay_keyboard_interaction_fixture():
    result = subprocess.run(
        ["node", str(ROOT / "tests/t004-keyboard-fixture.js")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "chat overlay keyboard fixture: PASS" in result.stdout


def test_reference_actions_do_not_switch_the_selected_profile():
    js = (ROOT / "static/app.js").read_text()

    assert "preferredEditProfile" not in js
    assert "maybeAutoProfile" not in js
    assert "galleryReferenceProfile" not in js
    use = js[js.index("async function useAsInput"):js.index("async function compareWithParent")]
    assert "profileAcceptsReference(profile, upload.kind)" in use
    assert "Choose a profile that accepts this" in use
    assert "PROFILE_STORAGE" not in use
    assert "state.uploads = [upload]" in use


def test_history_queued_rows_have_a_delete_icon_action():
    js = (ROOT / "static/app.js").read_text()

    assert 'action.className = "history-action danger"' in js
    assert 'uiIcon(job.status === "running" ? "stop" : "trash")' in js
    assert '"Delete this queued job"' in js
    assert '"Deleted from queue"' in js


def test_staged_reference_fixture():
    result = subprocess.run(
        ["node", str(ROOT / "tests/staged-reference-fixture.js")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "Staged reference fixture: PASS" in result.stdout


def test_staged_reference_stays_visible_with_remove_control():
    app = (ROOT / "static/app.js").read_text()

    assert "function syncReferenceSurface(profile = selectedProfile())" in app
    preview = app[app.index("function renderPreview()"):app.index("async function uploadFiles")]
    assert "syncReferenceSurface();" in preview
    assert 'dropzone.classList.toggle("hidden", !needsInput && !state.uploads.length)' in app
    assert "stays staged but is not sent with this profile" in app


def test_history_rows_include_a_download_icon_next_to_compare_and_delete():
    js = (ROOT / "static/app.js").read_text()

    assert 'download.className = "history-action"' in js
    assert 'download.href = withToken(first.url + "?download=1")' in js
    assert 'download.download = first.download_name || first.path?.split("/").pop() || ""' in js
    assert 'download.appendChild(uiIcon("download"))' in js
    assert 'download.title = "Download result"' in js


def test_result_navigation_keys_walk_toward_latest_and_past():
    html = (ROOT / "templates/index.html").read_text()
    js = (ROOT / "static/app.js").read_text()

    assert 'class="stagecol result" aria-label="Result" tabindex="0"' in html
    assert '$("#btn-result-prev").addEventListener("click", () => navigateResult(1))' in js
    assert '$("#btn-result-next").addEventListener("click", () => navigateResult(-1))' in js
    assert 'resultView?.addEventListener("keydown", handleResultSectionKeydown)' in js
    assert 'document.addEventListener("keydown", handleResultDocumentKeydown)' in js
    assert "function handleResultKeydown(event)" in js
    assert "function handleResultSectionKeydown(event)" in js
    assert "function handleResultDocumentKeydown(event)" in js
    assert "function resultViewIsActive(target)" in js
    section = js[js.index("function handleResultSectionKeydown(event)"):js.index("function handleHistoryKeydown")]
    assert section.count("resultViewIsActive(event.target)") == 2
    assert 'event.key === "ArrowLeft" ? 1 : -1' in js
    start = js.index("async function navigateResult(direction)")
    end = js.index("\nfunction handleResultKeydown", start)
    assert "state.historyJobs" not in js[start:end]
    assert "/neighbors" in js
    assert "ensureResultNav" in js
    assert 'aria-label="Newer result (towards latest)"' in html
    assert 'aria-label="Older result (towards past)"' in html
    assert 'target?.closest?.("input, select, textarea, [contenteditable=\'true\'], video")' in js
    assert "ensureResultNav(jobId, { force: true })" in js
    assert "ensureResultNav(targetId, { force: true })" in js
    assert "ensureResultNav(currentId, { force: true })" in js
    assert "function refreshResultNav()" in js
    assert "refreshResultNav();" in js
    assert "keepResultNavFocus(prev, next, prevDisabled, nextDisabled)" in js

    for fixture, marker in (
        ("result-keyboard-fixture.js", "Result keyboard navigation fixture: PASS"),
        ("result-nav-fixture.js", "Result navigation fixture: PASS"),
    ):
        result = subprocess.run(
            ["node", str(ROOT / "tests" / fixture)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr or result.stdout
        assert marker in result.stdout


def test_history_keyboard_browsing_fixture():
    result = subprocess.run(
        ["node", str(ROOT / "tests/history-keyboard-fixture.js")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "History keyboard fixture: PASS" in result.stdout


def test_history_pane_handles_arrow_navigation():
    app = (ROOT / "static/app.js").read_text()

    assert "function handleHistoryKeydown(event)" in app
    assert '$("#create-panel-history").addEventListener("keydown", handleHistoryKeydown)' in app
    assert 'event.key !== "ArrowUp" && event.key !== "ArrowDown"' in app


def test_metrics_tab_renders_resource_meters_alongside_status_bar():
    html = (ROOT / "templates/index.html").read_text()
    status = html[html.index('id="create-status-bar"') : html.index("</main>")]
    metrics = html[
        html.index('id="create-panel-metrics"') : html.index('id="create-panel-recipes"')
    ]
    assert 'id="metrics-resources"' in status and "data-resource-grid" in status
    assert 'id="metrics-panel-resources"' in metrics
    assert "data-resource-grid" in metrics
    assert 'aria-label="Live GPU, VRAM and RAM meters"' in metrics
    css = (ROOT / "static/app.css").read_text()
    assert ".metrics-resources {\n  position: relative;" in css
    assert ".metrics-resources .hover-tip { position: static; }" in css
    assert "max-width: calc(100% - 16px);" in css

    result = subprocess.run(
        ["node", str(ROOT / "tests/metrics-resources-fixture.js")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "Metrics resource meters fixture: PASS" in result.stdout
