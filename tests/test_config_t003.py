from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from app import config


def _config_snapshot(tmp_path: Path, monkeypatch, *, toml: str = "", extra=None):
    config_home = tmp_path / "xdg-config"
    data_home = tmp_path / "xdg-data"
    state_home = tmp_path / "xdg-state"
    cache_home = tmp_path / "xdg-cache"
    config_file = config_home / "kiyora" / "kiyora.toml"
    config_file.parent.mkdir(parents=True)
    config_file.write_text(toml, encoding="utf-8")
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("KIYORA_")
    }
    env.update(
        {
            "HOME": str(tmp_path / "home"),
            "XDG_CONFIG_HOME": str(config_home),
            "XDG_DATA_HOME": str(data_home),
            "XDG_STATE_HOME": str(state_home),
            "XDG_CACHE_HOME": str(cache_home),
        }
    )
    env.update(extra or {})
    script = """
import json
from app import config
print(json.dumps({
    "config_file": str(config.CONFIG_FILE),
    "data_dir": str(config.DATA_DIR),
    "state_dir": str(config.STATE_DIR),
    "cache_dir": str(config.CACHE_DIR),
    "assets_dir": str(config.ASSETS_DIR),
    "db_path": str(config.DB_PATH),
    "input_dir": str(config.INPUT_DIR),
    "output_dir": str(config.OUTPUT_DIR),
    "log_dir": str(config.LOG_DIR),
    "models_dir": str(config.MODELS_DIR),
    "model_paths": [str(item) for item in config.MODEL_PATHS],
    "comfy_input_dir": str(config.COMFY_INPUT_DIR),
    "chat_dir": str(config.CHAT_DIR),
    "port": config.PORT,
    "allow_private_callbacks": config.ALLOW_PRIVATE_CALLBACKS,
}))
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=config.BASE_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_fresh_config_uses_xdg_kiyora_roots(tmp_path, monkeypatch):
    values = _config_snapshot(tmp_path, monkeypatch)

    assert values["config_file"] == str(
        tmp_path / "xdg-config" / "kiyora" / "kiyora.toml"
    )
    assert values["data_dir"] == str(tmp_path / "xdg-data" / "kiyora")
    assert values["state_dir"] == str(tmp_path / "xdg-state" / "kiyora")
    assert values["cache_dir"] == str(tmp_path / "xdg-cache" / "kiyora")
    assert values["db_path"] == str(tmp_path / "xdg-state" / "kiyora" / "kiyora.db")
    assert values["input_dir"] == str(
        tmp_path / "xdg-data" / "kiyora" / "inputs"
    )
    assert values["output_dir"] == str(
        tmp_path / "xdg-data" / "kiyora" / "outputs"
    )
    assert values["log_dir"] == str(tmp_path / "xdg-state" / "kiyora" / "logs")
    assert values["chat_dir"] == str(tmp_path / "xdg-state" / "kiyora" / "chat")
    assert values["models_dir"] == str(tmp_path / "xdg-data" / "kiyora" / "models")
    assert values["comfy_input_dir"] == str(
        tmp_path / "home" / ".local" / "share" / "ai" / "inputs"
    )
    assert values["assets_dir"] == str(config.BASE_DIR)


def test_toml_precedes_defaults_and_env_precedes_toml(tmp_path, monkeypatch):
    values = _config_snapshot(
        tmp_path,
        monkeypatch,
        toml="""
[paths]
data_dir = "toml-data"
state_dir = "toml-state"

[server]
port = 9001

[security]
allow_private_callbacks = false

[assistant]
state_dir = "toml-chat"
""",
        extra={
            "KIYORA_DATA_DIR": "env-data",
            "KIYORA_PORT": "9002",
        },
    )

    assert values["data_dir"] == str(config.BASE_DIR / "env-data")
    assert values["state_dir"] == str(
        tmp_path / "xdg-config" / "kiyora" / "toml-state"
    )
    assert values["db_path"] == str(
        tmp_path / "xdg-config" / "kiyora" / "toml-state" / "kiyora.db"
    )
    assert values["port"] == 9002
    assert values["allow_private_callbacks"] is False
    assert values["chat_dir"] == str(
        tmp_path / "xdg-config" / "kiyora" / "toml-chat"
    )


def test_toml_integer_rejects_boolean_and_fraction(tmp_path):
    for value in ("true", "1.5"):
        config_file = tmp_path / "kiyora.toml"
        config_file.write_text(f"[server]\nport = {value}\n", encoding="utf-8")
        env = os.environ | {
            "KIYORA_CONFIG": str(config_file),
            "HOME": str(tmp_path / f"home-{value}"),
        }
        result = subprocess.run(
            [sys.executable, "-c", "import app.config"],
            cwd=config.BASE_DIR,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode != 0
        assert "KIYORA_PORT must be an integer" in result.stderr


def test_conftest_ignores_an_operators_kiyora_settings(tmp_path):
    """Runs conftest in a subprocess with an operator's overrides set: a second
    interpreter is the only way to see what `app.config` reads at first import."""
    operator = tmp_path / "operator"
    operator.mkdir()
    operator_config = operator / "kiyora.toml"
    operator_config.write_text("[server]\nport = 9999\n", encoding="utf-8")
    probe = """
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("conftest", "tests/conftest.py")
spec.loader.exec_module(importlib.util.module_from_spec(spec))
from app import config, logging_setup
logging_setup.setup_logging()
print(json.dumps({"port": config.PORT, "paths": [str(config.DB_PATH), str(config.LOG_DIR)]}))
"""
    env = os.environ | {
        "KIYORA_CONFIG": str(operator_config),
        "KIYORA_DB_PATH": str(operator / "kiyora.db"),
        "KIYORA_LOG_DIR": str(operator / "logs"),
        "KIYORA_UI_TOKEN": "operator-token",
        "PYTHONPATH": os.pathsep.join(["tests", str(config.BASE_DIR)]),
    }
    result = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=config.BASE_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    seen = json.loads(result.stdout.splitlines()[-1])
    assert seen["port"] != 9999
    assert not any(str(operator) in path for path in seen["paths"])
    assert sorted(path.name for path in operator.iterdir()) == ["kiyora.toml"]
