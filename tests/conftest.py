from __future__ import annotations

import atexit
import json
import os
import shutil
import tempfile

import pytest
from critical_modules import CRITICAL_MODULES

# Hermetic state, set before `app.config` reads the environment: drop every inherited
# KIYORA_* override (config file, db, log and data paths, tokens) and point the XDG roots
# at a temp tree, so tests never touch an operator's data or config. Each xdist worker
# inherits the cleaned environment and gets its own tree. Tests that need an override set
# it themselves with monkeypatch.
for _key in [k for k in os.environ if k.startswith("KIYORA_")]:
    del os.environ[_key]
_STATE_ROOT = tempfile.mkdtemp(prefix="kiyora-tests-")
atexit.register(shutil.rmtree, _STATE_ROOT, ignore_errors=True)
for _name in ("CONFIG", "DATA", "STATE", "CACHE"):
    os.environ[f"XDG_{_name}_HOME"] = os.path.join(_STATE_ROOT, _name.lower())

from app import config, db  # noqa: E402


def pytest_collection_modifyitems(items):
    for item in items:
        if item.module.__name__.rsplit(".", 1)[-1] in CRITICAL_MODULES:
            item.add_marker(pytest.mark.critical)


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    db.init_db()
    return db


@pytest.fixture()
def temp_db_for_api(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "api.db")
    monkeypatch.setattr(config, "INPUT_DIR", tmp_path / "inputs")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "outputs")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(config, "TITLE_LLM", False)
    # Keep the suite hermetic: the developer's own backends.json (a real pod or
    # the local Paid stand-in) must not change which scopes exist in tests.
    backends_file = tmp_path / "backends.json"
    backends_file.write_text(
        json.dumps({
            "default": "local",
            "backends": [{
                "id": "local", "kind": "local",
                "url": "http://127.0.0.1:8188", "check_models": False,
            }],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(config, "BACKENDS_FILE", backends_file)
    (tmp_path / "inputs").mkdir()
    (tmp_path / "outputs").mkdir()
    (tmp_path / "logs").mkdir()
    db.init_db()
    return db


@pytest.fixture(autouse=True)
def pin_app_version(monkeypatch):
    """Download names carry the app version; keep assertions valid across releases."""
    monkeypatch.setattr(config, "VERSION", "1.0.0")


@pytest.fixture(autouse=True)
def isolate_chat_model_discovery(monkeypatch):
    """Keep unit tests off the developer's real OpenCode service and catalog."""
    from app import chat

    chat.reset_model_catalog()
    monkeypatch.setattr(chat, "_opencode_bin", lambda: None)
    yield
    chat.reset_model_catalog()
