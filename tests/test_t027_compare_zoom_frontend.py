import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_compare_modal_wires_zoom_controls_and_pan_stage():
    html = (ROOT / "templates/index.html").read_text()
    js = (ROOT / "static/compare.js").read_text()
    css = (ROOT / "static/app.css").read_text()
    icons = (ROOT / "static/icons.svg").read_text()

    assert 'id="btn-compare-zoom-out"' in html
    assert 'id="btn-compare-zoom-reset"' in html
    assert 'id="btn-compare-zoom-in"' in html
    assert 'id="compare-media-b"' in html
    assert 'id="icon-minus"' in icons
    assert "COMPARE_ZOOM_LEVELS = [0.25, 0.5, 0.75, 1, 1.25" in js
    assert "function compareApplyView()" in js
    assert "function compareStepZoom(direction)" in js
    assert "function compareResetView()" in js
    assert 'stage.addEventListener("pointerdown", start)' in js
    assert 'stage.addEventListener("pointermove", move)' in js
    assert 'stage.classList.add("is-panning")' in js
    assert 'compareApplyView()' in js
    assert "translate(var(--compare-pan-x, 0px), var(--compare-pan-y, 0px))" in css
    assert "scale(var(--compare-zoom, 1))" in css
    assert ".compare-media {" in css
    assert ".compare-media" in css and "overflow: hidden" in css


def test_compare_zoom_pan_fixture():
    result = subprocess.run(
        ["node", str(ROOT / "tests/t027-compare-zoom-fixture.js")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "Compare zoom and pan fixture: PASS" in result.stdout


def test_result_view_reuses_zoom_controls_and_panning():
    html = (ROOT / "templates/index.html").read_text()
    js = (ROOT / "static/app.js").read_text()
    css = (ROOT / "static/app.css").read_text()

    assert 'id="result-zoom"' in html
    assert 'id="btn-result-zoom-out"' in html
    assert 'id="btn-result-zoom-reset"' in html
    assert 'id="btn-result-zoom-in"' in html
    assert "RESULT_ZOOM_LEVELS = [0.25, 0.5, 0.75, 1, 1.25" in js
    assert "function resultApplyView()" in js
    assert "function resultStepZoom(direction)" in js
    assert "function resultResetView()" in js
    assert 'stage.addEventListener("pointerdown", start)' in js
    assert 'stage.addEventListener("pointermove", move)' in js
    assert 'stage.classList.add("is-panning")' in js
    assert 'surface.style?.setProperty?.("--result-zoom", String(view.zoom))' in js
    assert "translate(var(--result-pan-x, 0px), var(--result-pan-y, 0px))" in css
    assert "scale(var(--result-zoom, 1))" in css
    assert ".monitor.is-zoomed" in css

    result = subprocess.run(
        ["node", str(ROOT / "tests/result-zoom-pan-fixture.js")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "Result zoom and pan fixture: PASS" in result.stdout
