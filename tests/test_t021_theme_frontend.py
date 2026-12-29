import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_theme_bootstrap_precedes_styles_on_every_app_route():
    for template in ("index.html", "outputs.html", "metrics.html"):
        html = (ROOT / "templates" / template).read_text()
        bootstrap = html.index('/static/theme.js?v={{ asset_version }}')
        stylesheet = html.index('/static/app.css?v={{ asset_version }}')
        assert bootstrap < stylesheet
        assert 'name="color-scheme"' in html


def test_header_toggles_only_between_dark_and_light():
    html = (ROOT / "templates/index.html").read_text()
    js = (ROOT / "static/app.js").read_text()

    assert 'id="btn-theme"' in html
    assert 'id="theme-preference"' not in html
    assert "<select" not in html[html.index('id="btn-theme"'):html.index('id="btn-docs"')]
    assert 'addEventListener("click", toggleTheme)' in js
    assert "The browser could not save this preference." in js
    assert 'addEventListener("kiyora:themechange", syncThemePreference)' in js


def test_theme_scope_is_browser_only_and_stage_c_scope_is_documented():
    brands = (ROOT / "BRANDS.md").read_text()
    assert "V1.0 ships Tide and Mist" in brands
    assert "Local / Paid header switch is" in brands


def test_theme_tokens_keep_required_text_and_control_contrast():
    css = (ROOT / "static/app.css").read_text()
    themes = {}
    for selector in ('dark', 'light'):
        pattern = (
            rf':root\[data-theme="{selector}"\] \{{(?P<body>.*?)\n\}}'
            if selector == 'light'
            else r':root,\n:root\[data-theme="dark"\] \{(?P<body>.*?)\n\}'
        )
        match = re.search(pattern, css, re.S)
        assert match, selector
        themes[selector] = {
            name: value
            for name, value in re.findall(
                r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", match.group("body")
            )
        }

    def luminance(color):
        channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
        converted = [
            value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
            for value in channels
        ]
        return 0.2126 * converted[0] + 0.7152 * converted[1] + 0.0722 * converted[2]

    def contrast(first, second):
        light, dark = sorted((luminance(first), luminance(second)), reverse=True)
        return (light + 0.05) / (dark + 0.05)

    for name, tokens in themes.items():
        assert contrast(tokens["text"], tokens["panel"]) >= 4.5, name
        assert contrast(tokens["muted"], tokens["panel"]) >= 4.5, name
        assert contrast(tokens["ctl"], tokens["inset"]) >= 3.0, name
        assert contrast(tokens["ctl"], tokens["raised"]) >= 3.0, name

    assert ":focus-visible" in css
    assert "prefers-reduced-motion" in css
    outputs_css = (ROOT / "static/outputs.css").read_text()
    assert ".output-action:focus-visible" in outputs_css
    assert "0 0 0 2px #e7eef7, 0 0 0 4px #0a0e14" in outputs_css
    assert ".compare-chip:focus-visible" in css
    assert "outline: 2px solid #0a0e14 !important" in css


def test_brand_mark_uses_theme_tokens_and_new_assets_are_wired():
    css = (ROOT / "static/app.css").read_text()
    partial = (ROOT / "templates/_brand_mark.html").read_text()
    dark_mark = (ROOT / "static/brand/kiyora-mark.svg").read_text()
    light_mark = (ROOT / "static/brand/kiyora-mark-on-light.svg").read_text()
    favicon = (ROOT / "static/favicon.svg").read_text()

    assert "--mk-bright: #67e8f9;" in css
    assert "--mk-neutral: #e7eef7;" in css
    assert "--mk-bright: #5b5bd6;" in css
    assert "--mk-neutral: #0c1622;" in css
    assert ".mk-neutral { fill: var(--mk-neutral); }" in css
    assert ".mk-stop-bright { stop-color: var(--mk-bright); }" in css
    assert 'class="mk-neutral mk-track"' in partial
    assert "mk-stop-floor-c" in partial
    assert "Viewfinder" not in partial
    assert 'M8 22V8h14' not in partial

    for template in ("index.html", "outputs.html", "metrics.html"):
        html = (ROOT / "templates" / template).read_text()
        assert '{% include "_brand_mark.html" %}' in html
        assert "mk-spark" not in html

    assert "#67e8f9" in dark_mark and "#e7eef7" in dark_mark
    assert "#5b5bd6" in light_mark and "#0c1622" in light_mark
    assert "#67e8f9" in favicon and "#0a0e14" in favicon
    for asset in (
        "static/favicon.svg",
        "static/favicon-32.png",
        "static/icon-512.png",
        "static/apple-touch-icon-180.png",
        "static/brand/app-icon-fullbleed.svg",
        "docs/brand/kiyora-mark-on-dark.svg",
        "docs/brand/kiyora-mark-on-light.svg",
        "docs/brand/favicon.svg",
        "docs/brand/logo-preview.png",
    ):
        path = ROOT / asset
        assert path.is_file() and path.stat().st_size > 0, asset


def test_brand_mark_motion_is_event_driven_and_reduced_motion_safe():
    css = (ROOT / "static/app.css").read_text()
    js = (ROOT / "static/app.js").read_text()
    partial = (ROOT / "templates/_brand_mark.html").read_text()
    tab_icon = (ROOT / "static/tab-icon.js").read_text()

    assert "translate(-40.8" not in partial
    for hook in ('class="mk-progress"', 'pathLength="100"', "kiyora-mk-neutral-clip",
                 'class="mk-sweep-anim"', 'class="mk-sweep-tint"', 'class="mk-glint-anim"'):
        assert hook in partial
    assert partial.count('begin="indefinite"') == 2
    for rule in (".mk.mk-busy .mk-progress", ".mk.mk-wait .mk-progress", ".mk.mk-final .mk-progress",
                 ".mk.mk-fail .mk-progress", ".mk .mk-sweep-tint { fill: var(--mk-bright)",
                 ".mk.mk-intro .mk-arc", ".brand:hover .mk .a-top"):
        assert rule in css
    assert ".mk *, .mk.mk-intro * { animation: none !important; transition: none !important; }" in css
    assert ".mk.mk-sweeping .mk-sweep { opacity: 0.75; }" in css
    assert "mk-busy:not(.mk-fail) .mk-sweep" not in css
    assert "setTimeout(pollBrandProgress, BRAND_FAIL_MS" in js
    assert "kickBrandProgress(active > 0)" in js
    assert 'api(scopedPath("/api/jobs?status=running&limit=1", "all"))' in js
    assert "BRAND_FAIL_MS = 1500" in js
    assert 'sessionStorage.getItem("kiyora_brand_intro")' in js
    assert "setProgress(progress)" in tab_icon
    assert "glint()" in tab_icon
    assert "KiyoraTabIcon?.glint()" in js
    assert "#1e8096" in tab_icon
    assert "#6ee7b7" not in tab_icon
    assert "setBusy" not in js and "setBusy" not in tab_icon
    for template in ("index.html", "outputs.html", "metrics.html"):
        html = (ROOT / "templates" / template).read_text()
        for icon in ("favicon.svg", "favicon-32.png", "icon-512.png", "apple-touch-icon-180.png"):
            assert f'/static/{icon}?v={{{{ asset_version }}}}' in html, (template, icon)


def test_tab_icon_frames_follow_emblem_motion_fixture():
    result = subprocess.run(
        ["node", str(ROOT / "tests/tab-icon-fixture.js")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "tab icon fixture: PASS" in result.stdout


def test_asset_version_tracks_icon_content_even_older_than_js(tmp_path, monkeypatch):
    from app import main

    app_js = tmp_path / "app.js"
    app_js.write_text("")
    app_stamp = 2_000_000_000
    os.utime(app_js, ns=(app_stamp, app_stamp))
    icons = ("favicon.svg", "favicon-32.png", "icon-512.png", "apple-touch-icon-180.png")
    for icon in icons:
        path = tmp_path / icon
        path.write_bytes(b"before")
        os.utime(path, ns=(1, 1))
    monkeypatch.setattr(main.config, "STATIC_DIR", tmp_path)
    assert main._asset_version().startswith(f"{app_stamp}-")
    for index, icon in enumerate(icons):
        before = main._asset_version()
        path = tmp_path / icon
        path.write_bytes(f"after-{index}".encode())
        os.utime(path, ns=(1, 1))
        after = main._asset_version()
        assert after != before, icon
        assert after.startswith(f"{app_stamp}-"), icon


def test_kira_mark_is_one_faceted_partial_on_the_mark_ladder():
    html = (ROOT / "templates/index.html").read_text()
    partial = (ROOT / "templates/_kira_mark.html").read_text()
    css = (ROOT / "static/app.css").read_text()
    palette = (ROOT / "static/palette.js").read_text()

    assert partial.count('class="kira-facet') == 8
    assert 'class="kira-core"' in partial
    assert html.count('{% include "_kira_mark.html" %}') == 4
    assert '<template id="kira-mark-template">' in html
    assert "kira-spark" not in html and "kira-spark" not in palette
    assert 'getElementById("kira-mark-template")' in palette
    assert ".kira-mark .kf-bright { fill: var(--mk-bright); }" in css
    assert "--star-kira" not in css
    assert ".kira-mark .kira-core { fill: var(--mk-neutral);" in css
    assert "#btn-chat.chat-caution .kira-facet.lit, #btn-chat.chat-caution .kira-core { fill: var(--warn); }" in css
    assert ".chat-msg-row { display: grid; grid-template-columns: 20px minmax(0, 1fr);" in css
    for asset in ("static/brand/kira-mark.svg", "docs/brand/kira-spark.svg"):
        svg = (ROOT / asset).read_text()
        assert svg.count("<polygon") == 9 and "#67e8f9" in svg and "#e7eef7" in svg
    for asset in ("static/brand/kira-mark-on-light.svg", "docs/brand/kira-spark-on-light.svg"):
        svg = (ROOT / asset).read_text()
        assert svg.count("<polygon") == 9 and "#5b5bd6" in svg and "#0c1622" in svg


def test_kira_caution_shows_reason_only_on_hover_and_in_the_drawer():
    html = (ROOT / "templates/index.html").read_text()
    js = (ROOT / "static/app.js").read_text()
    css = (ROOT / "static/app.css").read_text()

    assert 'id="chat-caution-tip"' in html and 'role="tooltip"' in html
    assert 'id="chat-caution"' in html and 'id="btn-chat-caution-compact"' in html
    assert "state.chat.contextCaution = pct >= 85 ? pct : null;" in js
    assert "state.chat.modelFallback = stored && !valid && state.chat.model" in js
    priority = re.search(r'state\.chat\.errorNotice\s*\?\s*"error"\s*:\s*caution\s*\?\s*"caution"\s*:\s*state\.chat\.unread', js)
    assert priority, "caution must rank below error and above done"
    assert 'if (mode === "caution") button.removeAttribute("title");' in js
    assert "#btn-chat.chat-caution:hover .chat-caution-tip:not(.hidden)" in css


def test_theme_preference_and_os_change_fixture():
    result = subprocess.run(
        ["node", str(ROOT / "tests/t021-theme-fixture.js")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "theme preference and system-change fixture: PASS" in result.stdout
