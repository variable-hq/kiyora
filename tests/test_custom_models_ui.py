from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_custom_models_markup_and_actions():
    html = (ROOT / "templates/index.html").read_text(encoding="utf-8")
    js = (ROOT / "static/app.js").read_text(encoding="utf-8")
    css = (ROOT / "static/app.css").read_text(encoding="utf-8")

    for element_id in (
        "custom-models-card",
        "custom-models-root",
        "custom-models-folders",
        "custom-models-inventory",
        "custom-models-warnings",
        "custom-models-missing",
        "custom-models-operations",
        "custom-models-sources",
        "models-source-list",
        "models-detect-candidates",
        "models-source-manual-form",
        "models-source-path",
        "models-source-category",
        "models-source-preview",
        "models-source-error",
        "models-source-scan-status",
        "models-inventory-progress",
        "models-inventory-pager",
        "btn-models-detect",
        "btn-models-source-manual",
        "btn-models-source-preview",
        "btn-models-source-save",
        "btn-models-source-cancel",
        "btn-models-scan-cancel",
        "btn-custom-models-copy",
        "btn-custom-models-open",
        "btn-custom-models-reload",
        "btn-custom-models-guide",
        "btn-custom-models-import",
    ):
        assert f'id="{element_id}"' in html
    for label in (
        "Custom models",
        "Copy path",
        "Open folder",
        "Reload profiles",
        "Read model guide",
        "Review workflow import",
        "Add your own model files",
        "Model folders",
        "Find existing models",
        "Add model folder manually",
        "Add source",
        "Cancel scan",
    ):
        assert label in html
    assert 'id="profile-warnings"' in html
    assert '"/api/models/inventory"' in js
    assert '"/api/models/sources"' in js
    assert '"/api/models/sources/preview"' in js
    assert '"/api/models/detect"' in js
    assert '"/api/models/open"' in js
    assert '"/api/profiles/reload"' in js
    assert "docs/guides/custom-models.md" in js
    assert "openChat({ ask" in js
    assert "state.customModels.version" in js
    assert "refreshCustomModels({ profiles: true })" in js
    for label in (
        "Copy required filenames",
        "Open models folder",
        "Ask Kira",
    ):
        assert label in js
    assert ".custom-models-card" in css
    assert ".missing-model-actions" in css
    assert ".model-operation-ask" in css


def test_custom_models_browser_harness():
    fixture = ROOT / "tests/fixtures/custom-models-harness.js"
    result = subprocess.run(
        ["node", str(fixture), str(ROOT / "static/app.js")],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "custom models harness passed" in result.stdout


def test_custom_models_guide_links_and_content():
    guide = (ROOT / "docs/guides/custom-models.md").read_text(encoding="utf-8")
    profiles = (ROOT / "docs/guides/profiles.md").read_text(encoding="utf-8")
    interface = (ROOT / "docs/guides/interface-details.md").read_text(encoding="utf-8")

    for phrase in (
        "use an existing profile",
        "add a custom profile",
        "review and import a workflow",
        "hf download",
        "Gated or private repositories",
        "hf auth login",
        "/mnt/c",
        "/mnt/e",
        "ext4",
        "Reload profiles",
    ):
        assert phrase.lower() in guide.lower()
    assert "custom-models.md" in profiles
    assert "Reload profiles" in profiles
    assert "custom-models.md" in interface
    assert "Missing models" in interface
