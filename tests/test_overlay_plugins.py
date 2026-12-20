from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import config, overlay_plugins, overlays

GOOD = """\
from pathlib import Path

API_VERSION = 1
Path(__file__).with_name("imported").touch()


def register(api):
    @api.router.get("/ping")
    async def ping():
        return {"overlay": api.overlay_id}
"""


def _overlay(root: Path, overlay_id: str, source: str, plugin: str = "plugin.py") -> Path:
    root.mkdir(parents=True)
    (root / "plugin.py").write_text(source, encoding="utf-8")
    (root / "overlay.json").write_text(json.dumps({
        "schema_version": 1, "id": overlay_id, "name": overlay_id, "version": "1.0.0",
        "requires_core": None, "workflows": None, "loras": None, "studio": None,
        "models": None, "backends": None, "plugin": plugin,
    }), encoding="utf-8")
    return root


def _mount(monkeypatch, roots, *, allowed: bool):
    monkeypatch.setattr(config, "OVERLAY_ROOTS", tuple(roots))
    monkeypatch.setattr(config, "ALLOW_OVERLAY_PLUGINS", allowed)
    app = FastAPI()
    return app, overlay_plugins.mount(app)


def test_plugins_are_declared_but_never_imported_without_opt_in(tmp_path, monkeypatch):
    root = _overlay(tmp_path / "good", "good", GOOD)

    app, report = _mount(monkeypatch, [root], allowed=False)

    assert report == [{"overlay": "good", "state": "disabled"}]
    assert not (root / "imported").exists()
    assert TestClient(app).get("/api/plugins/good/ping").status_code == 404


def test_opted_in_plugin_serves_routes_and_a_broken_one_is_isolated(tmp_path, monkeypatch):
    good = _overlay(tmp_path / "good", "good", GOOD)
    crashing = _overlay(tmp_path / "crash", "crash", "raise RuntimeError('boom')\n")
    stale = _overlay(tmp_path / "stale", "stale", GOOD.replace("API_VERSION = 1", "API_VERSION = 9"))

    app, report = _mount(monkeypatch, [crashing, stale, good], allowed=True)

    assert {item["overlay"]: item["state"] for item in report} == {
        "crash": "failed", "stale": "failed", "good": "loaded",
    }
    client = TestClient(app)
    assert client.get("/api/plugins/good/ping").json() == {"overlay": "good"}
    assert client.get("/api/plugins/crash/ping").status_code == 404


@pytest.mark.parametrize("plugin", ["../plugin.py", "plugin.txt", "missing.py"])
def test_bad_plugin_declaration_never_blocks_the_overlay_or_the_server(
    tmp_path, monkeypatch, plugin
):
    bad = _overlay(tmp_path / "bad", "bad", GOOD, plugin=plugin)
    (bad / "plugin.txt").write_text("x", encoding="utf-8")
    good = _overlay(tmp_path / "good", "good", GOOD)

    plan = overlays.load_plan((bad, good))
    assert plan.overlays[0].plugin_error
    with pytest.raises(overlays.OverlayError):
        overlays.validate_plugin(plan.overlays[0])

    app, report = _mount(monkeypatch, [bad, good], allowed=False)
    assert report == [
        {"overlay": "bad", "state": "disabled"},
        {"overlay": "good", "state": "disabled"},
    ]
    app, report = _mount(monkeypatch, [bad, good], allowed=True)
    assert [item["state"] for item in report] == ["failed", "loaded"]
    assert TestClient(app).get("/api/plugins/good/ping").json() == {"overlay": "good"}


LIFESPAN = """\
API_VERSION = 1


def register(api):
    def boom():
        raise RuntimeError("startup")

    api.router.on_startup.append(boom)
"""
ASYNC_REGISTER = "API_VERSION = 1\n\n\nasync def register(api):\n    pass\n"


def test_plugins_cannot_attach_lifecycle_hooks_or_async_registration(tmp_path, monkeypatch):
    hook = _overlay(tmp_path / "hook", "hook", LIFESPAN)
    asynchronous = _overlay(tmp_path / "asyn", "asyn", ASYNC_REGISTER)

    app, report = _mount(monkeypatch, [hook, asynchronous], allowed=True)

    assert [item["state"] for item in report] == ["failed", "failed"]
    with TestClient(app) as client:  # a startup hook would raise here
        assert client.get("/api/plugins/hook/ping").status_code == 404


@pytest.mark.parametrize(
    "source",
    [
        "API_VERSION = 1\n",
        "def register(api):\n    pass\n",
        "API_VERSION = 9\ndef register(api):\n    pass\n",
        "API_VERSION = '1'\ndef register(api):\n    pass\n",
        "API_VERSION = 1\nasync def register(api):\n    pass\n",
        "API_VERSION = 1\ndef register():\n    pass\n",
        "API_VERSION = True\ndef register(api):\n    pass\n",
        "API_VERSION = 1\ndef register(api, *, name):\n    pass\n",
        "API_VERSION = 1\ndef register(api):\n    yield\n",
    ],
)
def test_validation_rejects_what_the_loader_would_reject_without_running_it(tmp_path, source):
    root = _overlay(tmp_path / "o", "o", source + "\nraise SystemExit('executed')\n")

    with pytest.raises(overlays.OverlayError, match="plugin"):
        overlays.validate_plugin(overlays.load_overlay(root))

    overlays.validate_plugin(overlays.load_overlay(_overlay(tmp_path / "ok", "ok", GOOD)))
    assert not (tmp_path / "ok" / "imported").exists()


def test_loader_rejects_the_same_sources_before_importing_them(tmp_path, monkeypatch):
    roots = []
    for index, source in enumerate((
        "API_VERSION = True\ndef register(api):\n    pass\n",
        "API_VERSION = 1\ndef register(api, *, name):\n    pass\n",
        "API_VERSION = 1\ndef register(api):\n    yield\n",
    )):
        roots.append(_overlay(tmp_path / f"o{index}", f"o{index}", source + "\nraise SystemExit(1)\n"))
    roots.append(_overlay(tmp_path / "good", "good", GOOD))

    app, report = _mount(monkeypatch, roots, allowed=True)

    assert [item["state"] for item in report] == ["failed", "failed", "failed", "loaded"]
    assert TestClient(app).get("/api/plugins/good/ping").status_code == 200


def test_runtime_checks_cover_what_source_cannot_show(tmp_path, monkeypatch):
    decorated = (
        "API_VERSION = 1\n\n\n"
        "def wrap(fn):\n    return lambda api, extra: None\n\n\n"
        "@wrap\ndef register(api):\n    pass\n"
    )
    delegated = (
        "API_VERSION = 1\n\n\n"
        "def routes(api):\n    yield\n\n\n"
        "def register(api):\n    return routes(api)\n"
    )
    nested = (
        "from fastapi import APIRouter\n\nAPI_VERSION = 1\n\n\n"
        "def register(api):\n    sub = APIRouter()\n    api.router.include_router(sub)\n"
    )
    roots = [
        _overlay(tmp_path / "dec", "dec", decorated),
        _overlay(tmp_path / "del", "del", delegated),
        _overlay(tmp_path / "nest", "nest", nested),
        _overlay(tmp_path / "good", "good", GOOD),
    ]

    # Each source passes the static check; only the runtime guards can reject them.
    for root in roots:
        overlays.validate_plugin(overlays.load_overlay(root))
    _, report = _mount(monkeypatch, roots, allowed=True)

    assert [item["state"] for item in report] == ["failed", "failed", "failed", "loaded"]


def test_plugin_exit_is_contained_and_later_plugins_still_mount(tmp_path, monkeypatch):
    exits = _overlay(tmp_path / "exits", "exits", "API_VERSION = 1\n\n\ndef register(api):\n    raise SystemExit(2)\n")
    at_import = _overlay(tmp_path / "imp", "imp", "import sys\nsys.exit(3)\n")
    good = _overlay(tmp_path / "good", "good", GOOD)

    app, report = _mount(monkeypatch, [exits, at_import, good], allowed=True)

    assert [item["state"] for item in report] == ["failed", "failed", "loaded"]
    assert TestClient(app).get("/api/plugins/good/ping").status_code == 200


def test_an_unresolvable_plugin_path_is_a_declaration_error_not_a_crash(tmp_path, monkeypatch):
    root = _overlay(tmp_path / "loop", "loop", GOOD)
    (root / "plugin.py").unlink()
    (root / "plugin.py").symlink_to(root / "plugin.py")
    good = _overlay(tmp_path / "good", "good", GOOD)

    overlay = overlays.load_overlay(root)
    assert overlay.plugin_error

    monkeypatch.setattr(config, "OVERLAY_ROOTS", (root, good))
    assert [item.id for item in overlays.load_plan().overlays] == ["loop", "good"]
    _, report = _mount(monkeypatch, [root, good], allowed=True)
    assert [item["state"] for item in report] == ["failed", "loaded"]


def test_unusable_plugin_paths_only_fail_the_plugin(tmp_path, monkeypatch):
    nul = _overlay(tmp_path / "nul", "nul", GOOD)
    manifest = json.loads((nul / "overlay.json").read_text(encoding="utf-8"))
    manifest["plugin"] = "plug\x00in.py"
    (nul / "overlay.json").write_text(json.dumps(manifest), encoding="utf-8")
    denied = _overlay(tmp_path / "denied", "denied", GOOD)
    good = _overlay(tmp_path / "good", "good", GOOD)

    real_is_file = Path.is_file

    def is_file(self):
        if self == denied / "plugin.py":
            raise PermissionError("denied")
        return real_is_file(self)

    monkeypatch.setattr(Path, "is_file", is_file)
    monkeypatch.setattr(config, "OVERLAY_ROOTS", (nul, denied, good))

    plan = overlays.load_plan()
    assert [item.id for item in plan.overlays] == ["nul", "denied", "good"]
    assert all(item.plugin_error for item in plan.overlays[:2])
    assert plan.overlays[2].plugin_error is None
    _, report = _mount(monkeypatch, [nul, denied, good], allowed=True)
    assert [item["state"] for item in report] == ["failed", "failed", "loaded"]
