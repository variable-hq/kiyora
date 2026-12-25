import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_gallery_contract_endpoints_and_filters_are_wired():
    fixture = json.loads(
        (ROOT / "tests/fixtures/gallery_api_contract.json").read_text()
    )
    js = (ROOT / "static/outputs.js").read_text()
    html = (ROOT / "templates/outputs.html").read_text()

    assert fixture["contract"] == "kiyora-gallery-v1"
    assert "/api/gallery?${apiParams}" in js
    assert "/api/gallery/${escapeId(id)}/${action}" in js
    assert "/api/gallery/bulk?mode=${mode}" in js
    assert 'apiParams.set("folder", state.folder)' in js
    assert 'id="outputs-folder"' in html
    assert 'id="outputs-tag"' in html
    assert 'id="outputs-trash-toggle"' in html
    assert 'id="outputs-select-page"' in html
    assert 'id="outputs-bulk-result"' in html
    assert 'role="status" aria-live="polite"' in html
    assert "next.disabled = state.offset + PAGE_SIZE >= total" in js
    assert 'option.textContent = `${selectedFolder} · 0`' in js
    assert 'option.textContent = `${selectedTag} · 0`' in js
    assert "grid.inert = true" in js
    assert "state.actionable = false" in js
    assert "viewOwns(ids, actionView)" in js
    assert '[data-open], [data-folder]' in js
    assert "actionToken !== state.organizeToken" in js
    assert "actionView !== state.view" in js
    assert "state.organizeView = actionView" in js
    assert '() => closeOrganize()' in js
    assert 'submit.disabled = false;' in js


def test_gallery_bulk_reports_distinct_item_outcomes_without_hard_delete():
    js = (ROOT / "static/outputs.js").read_text()
    html = (ROOT / "templates/outputs.html").read_text()

    assert "body.updated || []" in js
    assert "body.unchanged || []" in js
    assert "body.failed || []" in js
    assert "new Set([...groups.unchanged, ...groups.failed.keys()])" in js
    assert "updated: response.changed" in js
    assert js.count("/api/jobs/") == 1
    assert "/api/jobs/${escapeId(id)}/favorite" in js
    assert 'data-delete=' not in html
    assert "method: \"DELETE\"" not in js


def test_gallery_reference_uses_reviewed_registration_and_prefill_only():
    js = (ROOT / "static/outputs.js").read_text()
    app = (ROOT / "static/app.js").read_text()

    assert 'method: item.reference.method || "POST"' in js
    assert "sessionStorage.setItem(HANDOFF_KEY" in js
    assert 'reference=gallery' in js
    assert 'sessionStorage.removeItem(GALLERY_HANDOFF_KEY)' in app
    assert "profileAcceptsReference(profile, kind)" in app
    assert "preferredEditProfile" not in app
    assert "galleryReferenceProfile" not in app
    assert "maybeAutoProfile" not in app
    assert "placeReferenceUpload(upload)" in app
    consume = app[app.index("function consumeGalleryReference"):app.index(
        "/* ---------- jobs ---------- */"
    )]
    assert "generate(" not in consume
    assert "/api/jobs/" not in consume
    assert "Review the prompt, then Generate." in consume
    assert "Choose a profile that accepts this" in consume
    assert 'localStorage.setItem(PROFILE_STORAGE' not in consume


def test_gallery_preserves_scope_focus_and_both_theme_media_controls():
    html = (ROOT / "templates/outputs.html").read_text()
    js = (ROOT / "static/outputs.js").read_text()
    css = (ROOT / "static/outputs.css").read_text()

    assert "data-scope-mode" not in html
    assert '["paid", "local"].includes(body.dataset.mode)' in js
    assert 'id="outputs-organize-dialog"' in html
    assert "dialog.close" in js and "status.focus()" in js
    assert 'data-home-url="{{ home_url }}"' in html
    assert ".output-action:focus-visible" in css
    assert "0 0 0 2px #e7eef7, 0 0 0 4px #0a0e14" in css
    assert ".output-card.selected" in css
    assert ".output-card.failed" in css


def test_gallery_cards_use_download_and_folder_icons():
    html = (ROOT / "templates/outputs.html").read_text()
    js = (ROOT / "static/outputs.js").read_text()

    assert 'actionLink(first.download_url, "download", "Download")' in js
    assert 'actionButton("folder", "Open output folder")' in js
    assert "icon-external" not in html
    assert "icons.svg#icon-download" in html
    assert "icons.svg#icon-folder" in html


def test_gallery_actions_sit_below_output_details():
    html = (ROOT / "templates/outputs.html").read_text()
    js = (ROOT / "static/outputs.js").read_text()
    css = (ROOT / "static/outputs.css").read_text()

    card = html[html.index('<article class="output-card"') : html.index("</article>")]
    assert card.index('class="output-body"') < card.index('class="output-actions"')
    render = js[js.index("  function renderCard(item)"):js.index("  function renderGrid()")]
    assert render.index("card.appendChild(cardBody);") < render.index("card.appendChild(actions);")
    actions_css = css[css.index(".output-actions {"):]
    rule = actions_css[: actions_css.index("}")]
    assert "position: absolute" not in rule
    assert "\n  top:" not in rule
    assert "\n  right:" not in rule
    assert "\n  z-index:" not in rule
    assert "margin-top: auto;" in rule
    assert "padding: 0 12px 12px;" in rule


def test_gallery_favorites_tabs_and_star_controls_are_wired():
    html = (ROOT / "templates/outputs.html").read_text()
    js = (ROOT / "static/outputs.js").read_text()
    css = (ROOT / "static/outputs.css").read_text()
    icons = (ROOT / "static/icons.svg").read_text()

    assert 'id="outputs-tab-all"' in html
    assert 'id="outputs-tab-favorites"' in html
    assert 'id="outputs-favorites-count"' in html
    assert 'id="outputs-bulk-favorite"' in html
    assert 'id="outputs-bulk-unfavorite"' in html
    assert 'class="output-title-row"' in html
    assert 'data-favorite="{{ card.id }}"' in html
    assert 'aria-label="Favorite {{ card.title }}"' in html
    assert "icon-star" in icons
    assert 'icon("star")' in js
    assert 'apiParams.set("favorites", "true")' in js
    assert '`/api/jobs/${escapeId(id)}/favorite?mode=${mode}`' in js
    assert 'bulk("favorite")' in js
    assert 'bulk("unfavorite")' in js
    assert "function setFavoriteButtonState" in js
    assert "state.favoritePending" in js
    assert 'button.setAttribute("aria-disabled", "true")' in js
    assert 'button.setAttribute("aria-label", `Favorite ${title}`)' in js
    assert ".output-title-row" in css
    assert ".output-favorite.on" in css


def test_gallery_fixture():
    result = subprocess.run(
        ["node", str(ROOT / "tests/t024-gallery-fixture.js")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "gallery 207 outcomes and Create reference handoff fixture: PASS" in result.stdout
