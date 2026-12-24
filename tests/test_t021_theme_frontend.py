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
    assert 'class="mk-neutral"' in partial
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
