from __future__ import annotations

import importlib.util
import subprocess
import sys

import pytest

from app import config

SCRIPT = config.BASE_DIR / "scripts" / "ci_applicability.py"
_spec = importlib.util.spec_from_file_location("ci_applicability", SCRIPT)
ci = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ci)

CRITICAL = frozenset({"test_api"})


@pytest.mark.parametrize(("path", "area"), [
    ("deploy/kiyora-wsl", "installer and launcher"),
    ("install.sh", "installer and launcher"),
    ("pyproject.toml", "packaging"),
    ("requirements-mcp.lock", "packaging"),
    ("static/app.js", "packaging"),
    ("templates/index.html", "packaging"),
    ("workflows/x/workflow.json", "packaging"),
    ("studio/templates/series.json", "packaging"),
    ("app/config.py", "app runtime"),
    ("app/model_catalog.py", "app runtime"),
    ("app/model_downloads.py", "app runtime"),
    ("app/model_setup.py", "app runtime"),
    ("app/a_new_module.py", "app runtime"),
    ("docs/project/v1-qualification.md", "docs the suites read"),
    (".github/workflows/ci.yml", "CI and test plumbing"),
    ("scripts/ci_applicability.py", "CI and test plumbing"),
    ("tests/conftest.py", "CI and test plumbing"),
    ("tests/test_kira_cli.py", "tests only Operations runs"),
    ("somewhere/new.txt", "unlisted path"),
])
def test_each_area_triggers_operations_and_names_itself(path, area):
    assert ci.reason_for(path, CRITICAL).startswith(area)
    assert ci.operations_applies([path], CRITICAL)


@pytest.mark.parametrize("path", [
    "app/agent_tools.py",
    "app/studio_transfer.py",
    "static/studio.js",
    "static/app.css",
    "templates/other.html",
    "README.md",
    "tests/test_api.py",
    "tests/fake_kiyora.py",
])
def test_known_fast_only_changes_stay_on_validate(path):
    assert not ci.operations_applies([path], CRITICAL)


def test_one_triggering_path_among_fast_ones_selects_operations():
    assert ci.operations_reason(["README.md", "app/config.py"], CRITICAL) == (
        "app runtime and setup modules: app/config.py"
    )


def test_the_script_prints_the_decision_and_why():
    def run(*paths):
        return subprocess.run(
            [sys.executable, str(SCRIPT)], input=b"\0".join(paths),
            capture_output=True, check=True,
        ).stdout.decode().splitlines()

    assert run(b"static/app.js") == [
        "operations=true",
        "operations_reason=packaging (inputs of the wheel and its lock files): static/app.js",
    ]
    assert run(b"README.md")[0] == "operations=false"

    # A name that is not UTF-8 cannot be matched, so it selects Operations even under a
    # fast-only prefix, and is printed escaped.
    assert run(b"static/app.css", b"static/\xff.css") == [
        "operations=true",
        "operations_reason=path name is not UTF-8: static/\\xff.css",
    ]
