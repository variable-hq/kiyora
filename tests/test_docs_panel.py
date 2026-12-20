from __future__ import annotations

import shutil
import subprocess

import pytest

from app import config


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_docs_renderer_links_guides_and_keeps_escaped_pipes_in_cells():
    fixture = config.BASE_DIR / "tests" / "fixtures" / "docs-renderer-harness.js"
    result = subprocess.run(
        ["node", str(fixture), str(config.STATIC_DIR / "app.js")],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert "docs renderer harness passed" in result.stdout
