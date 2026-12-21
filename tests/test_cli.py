from __future__ import annotations

import base64
import contextlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from app import cli, config


def _repo() -> Path:
    return config.BASE_DIR


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_cli_exposes_portable_and_setup_commands():
    commands = cli._parser()._subparsers._group_actions[0].choices
    assert set(commands) == {
        "ask",
        "doctor",
        "free",
        "kira",
        "logs",
        "lora",
        "mcp",
        "models",
        "restart",
        "setup",
        "start",
        "status",
        "stop",
        "up",
    }
    assert "setup" in commands
    assert "models" in commands


def test_service_commands_accept_shell_and_toml_shapes(monkeypatch):
    monkeypatch.setenv("KIYORA_COMFY_COMMAND", "python -m comfy --listen 127.0.0.1")
    assert config._command(
        "KIYORA_COMFY_COMMAND",
        ("comfyui", "command"),
    ) == ("python", "-m", "comfy", "--listen", "127.0.0.1")

    monkeypatch.delenv("KIYORA_COMFY_COMMAND")
    monkeypatch.setattr(
        config,
        "_toml_value",
        lambda *keys: ["/opt/comfy/python", "main.py"],
    )
    assert config._command(
        "KIYORA_COMFY_COMMAND",
        ("comfyui", "command"),
    ) == ("/opt/comfy/python", "main.py")


def test_start_uses_packaged_runtime_and_effective_port(tmp_path, monkeypatch):
    from app import cli

    pid_file = tmp_path / "ui.pid"
    port_file = tmp_path / "ui.port"
    log_file = tmp_path / "ui.log"
    monkeypatch.setattr(cli, "PID_FILE", pid_file)
    monkeypatch.setattr(cli, "PORT_FILE", port_file)
    monkeypatch.setattr(cli, "LOG_FILE", log_file)
    monkeypatch.setattr(cli.config, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(cli.config, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(cli.config, "ASSETS_DIR", config.BASE_DIR)
    monkeypatch.setattr(
        cli,
        "_process_identity",
        lambda pid: {"start_id": "s", "argv": ["python"], "cwd": str(cli.config.STATE_DIR)},
    )
    launches = []

    async def asyncio_health():
        return {"ready": True}

    monkeypatch.setattr(
        cli,
        "_wait_for_health",
        lambda process, port, host, boot_id: asyncio_health(),
    )

    class Process:
        pid = 4242
        returncode = None

        def poll(self):
            return self.returncode

    def popen(command, **kwargs):
        launches.append((command, kwargs))
        return Process()

    monkeypatch.setattr(cli.subprocess, "Popen", popen)
    monkeypatch.setattr(cli, "_pid_alive", lambda pid: False)
    result = cli._start_ui(port=9124, host="0.0.0.0", open_browser=False)

    assert result["started"] is True
    command, kwargs = launches[0]
    assert command[-4:] == ["--host", "0.0.0.0", "--port", "9124"]
    assert kwargs["cwd"] == str(cli.config.STATE_DIR)
    assert kwargs["env"]["KIYORA_CONFIG"] == str(cli.config.CONFIG_FILE.resolve())
    assert kwargs["env"]["KIYORA_DATA_DIR"] == str(cli.config.DATA_DIR.resolve())
    assert kwargs["env"]["KIYORA_HOST"] == "0.0.0.0"
    assert kwargs["env"]["KIYORA_PORT"] == "9124"


def test_browser_command_detects_wsl_and_prefers_windows_openers(monkeypatch):
    from app import cli

    _clear_remote_env(monkeypatch)
    url = "http://127.0.0.1:7860"
    monkeypatch.setattr(cli, "_in_wsl", lambda: True)
    monkeypatch.setattr(cli.sys, "platform", "linux")
    available = ["wslview", "powershell.exe", "cmd.exe", "explorer.exe", "gio"]
    monkeypatch.setattr(
        cli.shutil,
        "which",
        lambda name: f"/usr/bin/{name}" if name in available else None,
    )

    assert cli._browser_command(url) == ["/usr/bin/wslview", url]

    available.remove("wslview")
    assert cli._browser_command(url) == [
        "/usr/bin/powershell.exe",
        "-NoProfile",
        "-Command",
        f"Start-Process '{url}'",
    ]

    available.remove("powershell.exe")
    assert cli._browser_command(url) == [
        "/usr/bin/cmd.exe",
        "/c",
        "start",
        "",
        url,
    ]

    available.remove("cmd.exe")
    assert cli._browser_command(url) == ["/usr/bin/explorer.exe", url]

    available.remove("explorer.exe")
    assert cli._browser_command(url) is None


def test_browser_command_skips_gio_when_headless(monkeypatch):
    from app import cli

    _clear_remote_env(monkeypatch)
    monkeypatch.setattr(cli, "_in_wsl", lambda: False)
    monkeypatch.setattr(cli.sys, "platform", "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(cli.shutil, "which", lambda name: f"/usr/bin/{name}")

    assert cli._browser_command("http://127.0.0.1:7860") is None


def test_browser_command_prefers_xdg_open_then_gio_on_desktop(monkeypatch):
    from app import cli

    _clear_remote_env(monkeypatch)
    url = "http://127.0.0.1:7860"
    monkeypatch.setattr(cli, "_in_wsl", lambda: False)
    monkeypatch.setattr(cli.sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    available = {"xdg-open", "gio"}
    monkeypatch.setattr(
        cli.shutil,
        "which",
        lambda name: f"/usr/bin/{name}" if name in available else None,
    )

    assert cli._browser_command(url) == ["/usr/bin/xdg-open", url]

    available.remove("xdg-open")
    assert cli._browser_command(url) == ["/usr/bin/gio", "open", url]


def _clear_remote_env(monkeypatch):
    for key in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY", "BROWSER"):
        monkeypatch.delenv(key, raising=False)


def _run_browser_worker(attempts, *, timeout=None):
    from app import cli

    if timeout is None:
        timeout = cli.BROWSER_ATTEMPT_DEADLINE_S + 5.0
    return subprocess.run(
        cli._browser_worker_argv(attempts),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def test_browser_command_honors_browser_override(monkeypatch):
    from app import cli

    _clear_remote_env(monkeypatch)
    url = "http://127.0.0.1:7860"
    monkeypatch.setattr(cli, "_in_wsl", lambda: False)
    monkeypatch.setattr(cli.sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv(
        "BROWSER",
        f"custom-browser --profile default %s:{os.pathsep}other %s",
    )
    monkeypatch.setattr(
        cli.shutil,
        "which",
        lambda name: f"/usr/bin/{name}" if name in {"custom-browser", "other", "xdg-open"} else None,
    )

    assert cli._browser_commands(url) == [
        ["/usr/bin/custom-browser", "--profile", "default", url],
        ["/usr/bin/other", url],
        ["/usr/bin/xdg-open", url],
    ]


def test_browser_command_skips_remote_platform_launchers(monkeypatch):
    from app import cli

    _clear_remote_env(monkeypatch)
    url = "http://127.0.0.1:7860"
    monkeypatch.setattr(cli.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setenv("SSH_CONNECTION", "10.0.0.1 50000 10.0.0.2 22")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)

    monkeypatch.setattr(cli, "_in_wsl", lambda: True)
    monkeypatch.setattr(cli.sys, "platform", "linux")
    assert cli._browser_command(url) is None

    monkeypatch.setattr(cli, "_in_wsl", lambda: False)
    monkeypatch.setattr(cli.sys, "platform", "darwin")
    assert cli._browser_command(url) is None

    monkeypatch.setattr(cli.sys, "platform", "linux")
    assert cli._browser_command(url) is None

    # X11-forwarded SSH still has a real Linux display to open onto.
    monkeypatch.setenv("DISPLAY", "localhost:10.0")
    assert cli._browser_commands(url) == [
        ["/usr/bin/xdg-open", url],
        ["/usr/bin/gio", "open", url],
    ]

    monkeypatch.setattr(cli, "_in_wsl", lambda: True)
    assert cli._browser_commands(url) == [["/usr/bin/xdg-open", url]]

    monkeypatch.delenv("SSH_CONNECTION")
    monkeypatch.delenv("DISPLAY")
    monkeypatch.setattr(cli, "_in_wsl", lambda: False)
    monkeypatch.setattr(cli.sys, "platform", "darwin")
    assert cli._browser_command(url) == ["/usr/bin/open", url]


def test_browser_override_windows_paths_preserve_backslashes(monkeypatch):
    from app import cli

    _clear_remote_env(monkeypatch)
    url = "http://127.0.0.1:7860"
    monkeypatch.setattr(cli.sys, "platform", "win32")
    monkeypatch.setenv(
        "BROWSER",
        r'"C:\Program Files\Kiyora\browser.exe" --profile "C:\My Profile" %s;'
        r"C:\Tools\plain.exe %s",
    )

    expected = [
        [
            r"C:\Program Files\Kiyora\browser.exe",
            "--profile",
            r"C:\My Profile",
            url,
        ],
        [r"C:\Tools\plain.exe", url],
    ]
    assert cli._browser_override_commands(url) == expected

    calls = []
    monkeypatch.setattr(
        cli,
        "_spawn_browser_worker",
        lambda attempts, **kwargs: calls.append((attempts, kwargs)) or True,
    )
    assert cli._open_browser(url) is True
    expected_attempts = [
        {"command": command, "mode": "custom"}
        for command in expected
    ]
    assert calls == [(expected_attempts, {"startfile_url": url})]


def test_browser_override_windows_embedded_quoted_argument(monkeypatch):
    from app import cli

    _clear_remote_env(monkeypatch)
    url = "http://127.0.0.1:7860"
    monkeypatch.setattr(cli.sys, "platform", "win32")
    monkeypatch.setenv(
        "BROWSER",
        r'"C:\Program Files\Browser\browser.exe" '
        r'--user-data-dir="C:\My Profile" %s',
    )

    expected = [[
        r"C:\Program Files\Browser\browser.exe",
        r"--user-data-dir=C:\My Profile",
        url,
    ]]
    assert cli._browser_override_commands(url) == expected

    calls = []
    monkeypatch.setattr(
        cli,
        "_spawn_browser_worker",
        lambda attempts, **kwargs: calls.append((attempts, kwargs)) or True,
    )
    assert cli._open_browser(url) is True
    expected_attempts = [
        {"command": command, "mode": "custom"}
        for command in expected
    ]
    assert calls == [(expected_attempts, {"startfile_url": url})]


def test_open_browser_spawns_detached_fallback_worker(monkeypatch):
    from app import cli

    _clear_remote_env(monkeypatch)
    url = "http://127.0.0.1:7860"
    commands = [
        ["/usr/bin/wslview", url],
        ["/usr/bin/powershell.exe", "-Command", "Start-Process"],
        ["/usr/bin/explorer.exe", url],
    ]
    calls = []

    def popen(argv, **kwargs):
        calls.append((argv, kwargs))
        return object()

    monkeypatch.setattr(cli, "_browser_commands", lambda target: commands)
    monkeypatch.setattr(cli, "_browser_command", lambda target: commands[0])
    monkeypatch.setattr(cli.subprocess, "Popen", popen)

    started = time.monotonic()
    assert cli._open_browser(url) is True
    assert time.monotonic() - started < 0.5
    argv, kwargs = calls[0]
    assert argv[0] == sys.executable
    assert argv[1] == "-c"
    assert json.loads(base64.urlsafe_b64decode(argv[3])) == [
        {"command": command, "mode": "helper"}
        for command in commands
    ]
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["stdout"] is subprocess.DEVNULL
    assert kwargs["stderr"] is subprocess.DEVNULL
    assert kwargs["start_new_session"] is True
    assert kwargs["close_fds"] is True


def test_browser_worker_falls_back_after_delayed_failure(tmp_path):
    from app import cli

    marker = tmp_path / "opened.txt"
    attempts = [
        {
            "command": [
                sys.executable,
                "-c",
                "import time; time.sleep(0.75); raise SystemExit(1)",
            ],
            "mode": "helper",
        },
        {
            "command": [
                sys.executable,
                "-c",
                (
                    "import sys; from pathlib import Path; "
                    "Path(sys.argv[1]).write_text('ok', encoding='utf-8')"
                ),
                str(marker),
            ],
            "mode": "helper",
        },
    ]
    started = time.monotonic()
    result = _run_browser_worker(attempts)
    assert result.returncode == 0
    assert marker.read_text(encoding="utf-8") == "ok"
    assert time.monotonic() - started < cli.BROWSER_ATTEMPT_DEADLINE_S


def test_browser_worker_bounds_direct_stall(tmp_path):
    from app import cli

    if os.name == "nt":
        pytest.skip("uses a POSIX helper shim")
    url = "http://127.0.0.1:7860"
    helper = tmp_path / "xdg-open"
    helper.write_text(
        f"#!{sys.executable}\n"
        "import os, sys, time\n"
        "from pathlib import Path\n"
        "Path(sys.argv[1]).write_text(str(os.getpid()), encoding='utf-8')\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    helper.chmod(0o755)
    pid_file = tmp_path / "helper.pid"
    marker = tmp_path / "opened.txt"
    attempts = [
        {
            "command": [str(helper), str(pid_file), url],
            "mode": "helper",
        },
        {
            "command": [
                sys.executable,
                "-c",
                (
                    "import sys; from pathlib import Path; "
                    "Path(sys.argv[1]).write_text('ok', encoding='utf-8')"
                ),
                str(marker),
            ],
            "mode": "helper",
        },
    ]
    started = time.monotonic()
    result = _run_browser_worker(attempts)
    elapsed = time.monotonic() - started
    assert result.returncode == 0
    assert marker.read_text(encoding="utf-8") == "ok"
    assert elapsed >= cli.BROWSER_ATTEMPT_DEADLINE_S - 0.1
    assert elapsed < cli.BROWSER_ATTEMPT_DEADLINE_S + 2.0
    pid = int(pid_file.read_text(encoding="utf-8"))
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_browser_worker_leaves_inconclusive_foreground_child(tmp_path):
    from app import cli

    if os.name == "nt":
        pytest.skip("uses a POSIX helper shim")
    deadline = cli.BROWSER_ATTEMPT_DEADLINE_S
    url = "http://127.0.0.1:7860"
    helper = tmp_path / "xdg-open"
    child_sleep = deadline + 1.0
    helper.write_text(
        f"#!{sys.executable}\n"
        "import subprocess, sys\n"
        "code = (\n"
        "    \"import sys, time; from pathlib import Path; \"\n"
        "    \"Path(sys.argv[1]).write_text('launched', encoding='utf-8'); \"\n"
        f"    \"time.sleep({child_sleep}); \"\n"
        "    \"Path(sys.argv[2]).write_text('survived', encoding='utf-8')\"\n"
        ")\n"
        "child = subprocess.Popen([\n"
        "    sys.executable, '-c', code, sys.argv[1], sys.argv[2]\n"
        "])\n"
        "raise SystemExit(child.wait())\n",
        encoding="utf-8",
    )
    helper.chmod(0o755)
    launch = tmp_path / "launch.txt"
    survive = tmp_path / "survive.txt"
    fallback = tmp_path / "fallback.txt"
    attempts = [
        {
            "command": [str(helper), str(launch), str(survive), url],
            "mode": "helper",
        },
        {
            "command": [
                sys.executable,
                "-c",
                (
                    "import sys; from pathlib import Path; "
                    "Path(sys.argv[1]).write_text('fallback', encoding='utf-8')"
                ),
                str(fallback),
            ],
            "mode": "helper",
        },
    ]
    started = time.monotonic()
    result = _run_browser_worker(attempts)
    assert result.returncode == cli.BROWSER_WORKER_INCONCLUSIVE
    assert time.monotonic() - started < deadline + 2.0
    assert launch.exists()
    assert not fallback.exists()
    limit = time.monotonic() + 3.0
    while time.monotonic() < limit and not survive.exists():
        time.sleep(0.05)
    assert survive.exists()
    assert not fallback.exists()


@pytest.mark.parametrize("child_name", ["sensible-browser", "portal-probe"])
def test_browser_worker_stops_inconclusively_on_delegated_stall(
    tmp_path,
    child_name,
):
    from app import cli

    if os.name == "nt":
        pytest.skip("uses POSIX helper shims")
    url = "http://127.0.0.1:7860"
    child = tmp_path / child_name
    child.write_text(
        f"#!{sys.executable}\n"
        "import os, sys, time\n"
        "from pathlib import Path\n"
        "Path(sys.argv[1]).write_text(\n"
        "    f'{os.getpid()} {os.getpgrp()}', encoding='utf-8'\n"
        ")\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    child.chmod(0o755)
    pid_file = tmp_path / "child.pid"
    gio = tmp_path / "gio"
    gio.write_text(
        f"#!{sys.executable}\n"
        "import subprocess, sys\n"
        "child = subprocess.Popen([sys.argv[1], sys.argv[2], sys.argv[3]])\n"
        "raise SystemExit(child.wait())\n",
        encoding="utf-8",
    )
    gio.chmod(0o755)
    xdg_open = tmp_path / "xdg-open"
    xdg_open.write_text(
        f"#!{sys.executable}\n"
        "import os, sys\n"
        "os.execv(\n"
        "    sys.argv[1],\n"
        "    [sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]],\n"
        ")\n",
        encoding="utf-8",
    )
    xdg_open.chmod(0o755)
    fallback = tmp_path / "fallback.txt"
    attempts = [
        {
            "command": [
                str(xdg_open),
                str(gio),
                str(child),
                str(pid_file),
                url,
            ],
            "mode": "helper",
        },
        {
            "command": [
                sys.executable,
                "-c",
                (
                    "import sys; from pathlib import Path; "
                    "Path(sys.argv[1]).write_text('fallback', encoding='utf-8')"
                ),
                str(fallback),
            ],
            "mode": "helper",
        },
    ]
    started = time.monotonic()
    try:
        result = _run_browser_worker(attempts)
        assert result.returncode == cli.BROWSER_WORKER_INCONCLUSIVE
        assert time.monotonic() - started < (
            cli.BROWSER_ATTEMPT_DEADLINE_S + 2.0
        )
        assert not fallback.exists()
        pid_text = pid_file.read_text(encoding="utf-8")
        pid, pgid = (int(part) for part in pid_text.split())
        os.kill(pid, 0)
    finally:
        if pid_file.exists():
            pid, pgid = (
                int(part)
                for part in pid_file.read_text(encoding="utf-8").split()
            )
            with contextlib.suppress(OSError):
                os.killpg(pgid, signal.SIGKILL)


def test_browser_worker_observes_replacement_failure_before_deadline(tmp_path):
    from app import cli

    if os.name == "nt":
        pytest.skip("uses POSIX helper shims")
    url = "http://127.0.0.1:7860"
    replacement = tmp_path / "portal-probe"
    replacement.write_text(
        f"#!{sys.executable}\n"
        "import time\n"
        "time.sleep(2.0)\n"
        "raise SystemExit(1)\n",
        encoding="utf-8",
    )
    replacement.chmod(0o755)
    helper = tmp_path / "xdg-open"
    helper.write_text(
        f"#!{sys.executable}\n"
        "import os, sys\n"
        "os.execv(sys.argv[1], [sys.argv[1], sys.argv[2]])\n",
        encoding="utf-8",
    )
    helper.chmod(0o755)
    marker = tmp_path / "opened.txt"
    attempts = [
        {
            "command": [str(helper), str(replacement), url],
            "mode": "helper",
        },
        {
            "command": [
                sys.executable,
                "-c",
                (
                    "import sys; from pathlib import Path; "
                    "Path(sys.argv[1]).write_text('ok', encoding='utf-8')"
                ),
                str(marker),
            ],
            "mode": "helper",
        },
    ]
    started = time.monotonic()
    result = _run_browser_worker(attempts)
    assert result.returncode == 0
    assert marker.read_text(encoding="utf-8") == "ok"
    assert time.monotonic() - started < cli.BROWSER_ATTEMPT_DEADLINE_S


def test_browser_worker_observes_replacement_failure_after_fork(tmp_path):
    if os.name == "nt":
        pytest.skip("uses a POSIX helper shim")
    url = "http://127.0.0.1:7860"
    helper = tmp_path / "xdg-open"
    helper.write_text(
        f"#!{sys.executable}\n"
        "import subprocess, sys\n"
        "code = \"import time; time.sleep(2.5); raise SystemExit(1)\"\n"
        "child = subprocess.Popen([sys.executable, '-c', code])\n"
        "raise SystemExit(child.wait())\n",
        encoding="utf-8",
    )
    helper.chmod(0o755)
    marker = tmp_path / "opened.txt"
    attempts = [
        {"command": [str(helper), url], "mode": "helper"},
        {
            "command": [
                sys.executable,
                "-c",
                (
                    "import sys; from pathlib import Path; "
                    "Path(sys.argv[1]).write_text('ok', encoding='utf-8')"
                ),
                str(marker),
            ],
            "mode": "helper",
        },
    ]
    result = _run_browser_worker(attempts)
    assert result.returncode == 0
    assert marker.read_text(encoding="utf-8") == "ok"


def test_browser_worker_custom_browser_command_policy(tmp_path):
    if os.name == "nt":
        pytest.skip("uses a POSIX custom browser shim")
    url = "http://127.0.0.1:7860"
    live = tmp_path / "custom-browser"
    live.write_text(
        f"#!{sys.executable}\n"
        "import os, sys, time\n"
        "from pathlib import Path\n"
        "Path(sys.argv[1]).write_text(\n"
        "    f'{os.getpid()} {os.getpgrp()}', encoding='utf-8'\n"
        ")\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    live.chmod(0o755)
    pid_file = tmp_path / "browser.pid"
    fallback = tmp_path / "fallback.txt"
    fallback_attempt = {
        "command": [
            sys.executable,
            "-c",
            (
                "import sys; from pathlib import Path; "
                "Path(sys.argv[1]).write_text('fallback', encoding='utf-8')"
            ),
            str(fallback),
        ],
        "mode": "helper",
    }
    try:
        result = _run_browser_worker([
            {
                "command": [str(live), str(pid_file), url],
                "mode": "custom",
            },
            fallback_attempt,
        ])
        assert result.returncode == 0
        assert not fallback.exists()
        pid, pgid = (
            int(part)
            for part in pid_file.read_text(encoding="utf-8").split()
        )
        os.kill(pid, 0)
    finally:
        if pid_file.exists():
            pid, pgid = (
                int(part)
                for part in pid_file.read_text(encoding="utf-8").split()
            )
            with contextlib.suppress(OSError):
                os.killpg(pgid, signal.SIGKILL)
    marker = tmp_path / "opened.txt"
    failed = tmp_path / "failing-browser"
    failed.write_text(
        f"#!{sys.executable}\nraise SystemExit(1)\n",
        encoding="utf-8",
    )
    failed.chmod(0o755)
    result = _run_browser_worker([
        {"command": [str(failed), url], "mode": "custom"},
        {
            "command": [
                sys.executable,
                "-c",
                (
                    "import sys; from pathlib import Path; "
                    "Path(sys.argv[1]).write_text('ok', encoding='utf-8')"
                ),
                str(marker),
            ],
            "mode": "helper",
        },
    ])
    assert result.returncode == 0
    assert marker.read_text(encoding="utf-8") == "ok"


def test_browser_attempts_marks_browser_overrides_custom(monkeypatch):
    from app import cli

    _clear_remote_env(monkeypatch)
    url = "http://127.0.0.1:7860"
    monkeypatch.setattr(cli.sys, "platform", "linux")
    monkeypatch.setattr(cli, "_in_wsl", lambda: False)
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("BROWSER", "custom-browser %s")
    available = {"custom-browser", "xdg-open", "gio"}
    monkeypatch.setattr(
        cli.shutil,
        "which",
        lambda name: f"/usr/bin/{name}" if name in available else None,
    )

    attempts = cli._browser_attempts(url)

    assert attempts[0] == {
        "command": ["/usr/bin/custom-browser", url],
        "mode": "custom",
    }
    assert attempts[1:] == [
        {"command": ["/usr/bin/xdg-open", url], "mode": "helper"},
        {"command": ["/usr/bin/gio", "open", url], "mode": "helper"},
    ]


def test_browser_override_windows_preserves_quoted_separators(monkeypatch):
    from app import cli

    _clear_remote_env(monkeypatch)
    url = "http://127.0.0.1:7860"
    monkeypatch.setattr(cli.sys, "platform", "win32")
    monkeypatch.setenv(
        "BROWSER",
        r'"C:\Tools\browser.exe" '
        r'--user-data-dir="C:\Profiles\Work;Home" %s;'
        r"C:\Tools\other.exe %s",
    )

    expected = [
        [
            r"C:\Tools\browser.exe",
            r"--user-data-dir=C:\Profiles\Work;Home",
            url,
        ],
        [r"C:\Tools\other.exe", url],
    ]
    assert cli._browser_override_commands(url) == expected


def test_open_browser_detaches_desktop_opener(monkeypatch):
    from app import cli

    url = "http://127.0.0.1:7860"
    calls = []

    class Process:
        pass

    def popen(command, **kwargs):
        calls.append((command, kwargs))
        return Process()

    monkeypatch.setattr(cli, "_browser_command", lambda target: ["/usr/bin/xdg-open", target])
    monkeypatch.setattr(cli, "_browser_commands", lambda target: [["/usr/bin/xdg-open", target]])
    monkeypatch.setattr(cli.subprocess, "Popen", popen)

    assert cli._open_browser(url) is True
    command, kwargs = calls[0]
    assert command[0] == sys.executable
    assert command[1] == "-c"
    assert json.loads(base64.urlsafe_b64decode(command[3])) == [
        {
            "command": ["/usr/bin/xdg-open", url],
            "mode": "helper",
        },
    ]
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["stdout"] is subprocess.DEVNULL
    assert kwargs["stderr"] is subprocess.DEVNULL
    assert kwargs["start_new_session"] is True
    assert kwargs["close_fds"] is True


def test_open_browser_skips_headless_and_handles_failures(monkeypatch):
    from app import cli

    spawned = []
    monkeypatch.setattr(cli, "_browser_command", lambda url: None)
    monkeypatch.setattr(cli, "_browser_commands", lambda url: [])
    monkeypatch.setattr(
        cli.subprocess,
        "Popen",
        lambda *args, **kwargs: spawned.append((args, kwargs)),
    )
    assert cli._open_browser("http://127.0.0.1:7860") is False
    assert spawned == []

    def broken_popen(*args, **kwargs):
        raise OSError("missing opener")

    monkeypatch.setattr(cli, "_browser_command", lambda url: ["/usr/bin/xdg-open", url])
    monkeypatch.setattr(cli, "_browser_commands", lambda url: [["/usr/bin/xdg-open", url]])
    monkeypatch.setattr(cli.subprocess, "Popen", broken_popen)
    assert cli._open_browser("http://127.0.0.1:7860") is False


def test_open_browser_uses_platform_helpers(monkeypatch):
    from app import cli

    _clear_remote_env(monkeypatch)
    url = "http://127.0.0.1:7860"
    monkeypatch.setattr(cli, "_in_wsl", lambda: False)
    monkeypatch.setattr(cli.shutil, "which", lambda name: f"/bin/{name}")

    monkeypatch.setattr(cli.sys, "platform", "darwin")
    assert cli._browser_command(url) == ["/bin/open", url]

    opened = []
    monkeypatch.setattr(cli.sys, "platform", "win32")
    monkeypatch.setattr(
        cli.os,
        "startfile",
        lambda target: opened.append(target),
        raising=False,
    )
    assert cli._open_browser(url) is True
    assert opened == [url]


def test_child_imports_keep_invocation_relative_config(tmp_path):
    runtime = tmp_path / "runtime"
    state = runtime / "state"
    runtime.mkdir()
    state.mkdir()
    (runtime / "kiyora.toml").write_text(
        """
[server]
port = 9123
[paths]
data_dir = "relative-data"
[comfyui]
working_dir = "relative-comfy"
[llm]
working_dir = "relative-llm"
[assistant]
workspace_dir = "relative-workspaces"
guide_dir = "relative-guide"
opencode_bin = "relative-bin/opencode"
[models]
catalog = "relative-catalog.json"
""".strip()
        + "\n",
        encoding="utf-8",
    )
    script = """
import json
from app import cli, config
env = cli._resolved_child_env("127.0.0.1", config.PORT, "boot-test")
print(json.dumps(env))
"""
    base_env = os.environ | {
        "PYTHONPATH": str(config.BASE_DIR),
        "KIYORA_CONFIG": "kiyora.toml",
        "HOME": str(tmp_path / "home"),
        "XDG_CONFIG_HOME": str(tmp_path / "xdg-config"),
        "XDG_DATA_HOME": str(tmp_path / "xdg-data"),
        "XDG_STATE_HOME": str(tmp_path / "xdg-state"),
        "XDG_CACHE_HOME": str(tmp_path / "xdg-cache"),
        "KIYORA_OVERLAYS": f"overlay-one{os.pathsep}overlay-two",
    }
    parent = subprocess.run(
        [sys.executable, "-c", script],
        cwd=runtime,
        env=base_env,
        capture_output=True,
        text=True,
        check=True,
    )
    resolved = json.loads(parent.stdout)
    assert resolved["KIYORA_CONFIG"] == str(runtime / "kiyora.toml")
    assert resolved["KIYORA_DATA_DIR"] == str(runtime / "relative-data")
    assert resolved["KIYORA_COMFY_WORKDIR"] == str(runtime / "relative-comfy")
    assert resolved["KIYORA_LLM_WORKDIR"] == str(runtime / "relative-llm")
    assert resolved["KIYORA_CHAT_WORKSPACE_DIR"] == str(
        runtime / "relative-workspaces"
    )
    assert resolved["KIYORA_CHAT_GUIDE_DIR"] == str(runtime / "relative-guide")
    assert resolved["KIYORA_OPENCODE_BIN"] == str(
        runtime / "relative-bin/opencode"
    )
    assert "KIYORA_MODEL_CATALOG" not in resolved
    assert resolved["KIYORA_OVERLAYS"] == os.pathsep.join(
        [str(runtime / "overlay-one"), str(runtime / "overlay-two")]
    )
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            "import json; from app import config; "
            "print(json.dumps({'port': config.PORT, 'data': str(config.DATA_DIR), "
            "'config': str(config.CONFIG_FILE), 'comfy': str(config.COMFY_WORKDIR), "
            "'llm': str(config.LLM_WORKDIR), "
            "'workspace': str(config.CHAT_WORKSPACE_DIR), "
            "'guide': str(config.CHAT_GUIDE_DIR), "
            "'opencode': config.OPENCODE_BIN, "
            "'catalog': str(config.MODEL_CATALOG)}))",
        ],
        cwd=state,
        env=resolved,
        capture_output=True,
        text=True,
        check=True,
    )
    imported = json.loads(child.stdout)
    assert imported == {
        "port": 9123,
        "data": str(runtime / "relative-data"),
        "config": str(runtime / "kiyora.toml"),
        "comfy": str(runtime / "relative-comfy"),
        "llm": str(runtime / "relative-llm"),
        "workspace": str(runtime / "relative-workspaces"),
        "guide": str(runtime / "relative-guide"),
        "opencode": str(runtime / "relative-bin/opencode"),
        "catalog": str(runtime / "relative-catalog.json"),
    }


def test_child_forwards_only_user_selected_registry_paths(tmp_path, monkeypatch):
    selected = tmp_path / "selected" / "loras.json"
    monkeypatch.setenv("KIYORA_LORA_REGISTRY", "relative/loras.json")
    monkeypatch.setattr(config, "LORA_REGISTRY", selected)

    resolved = config.resolved_path_environment()

    assert resolved["KIYORA_LORA_REGISTRY"] == str(selected.resolve())
    assert "KIYORA_BACKENDS_FILE" not in resolved


def test_start_rejects_exited_child_and_cleans_metadata(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "PID_FILE", tmp_path / "ui.pid")
    monkeypatch.setattr(cli, "PORT_FILE", tmp_path / "ui.port")
    monkeypatch.setattr(cli, "META_FILE", tmp_path / "ui.json")
    monkeypatch.setattr(cli, "LOG_FILE", tmp_path / "ui.log")
    monkeypatch.setattr(cli.config, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(cli.config, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(cli.config, "ASSETS_DIR", config.BASE_DIR)

    class Process:
        pid = 4242
        returncode = 7

        def poll(self):
            return self.returncode

    monkeypatch.setattr(cli.subprocess, "Popen", lambda *args, **kwargs: Process())
    monkeypatch.setattr(cli, "_pid_alive", lambda pid: False)
    monkeypatch.setattr(
        cli,
        "_stop_pid",
        lambda pid, force=False, expected_identity=None: None,
    )
    monkeypatch.setattr(
        cli,
        "_process_identity",
        lambda pid: {"start_id": "s", "argv": ["python"], "cwd": str(tmp_path)},
    )

    with pytest.raises(cli.CLIError, match="exited before becoming ready"):
        cli._start_ui(port=9124, host="127.0.0.2", open_browser=False)
    assert not cli.PID_FILE.exists()
    assert not cli.PORT_FILE.exists()
    assert not cli.META_FILE.exists()


def test_stop_refuses_changed_or_missing_instance_metadata(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "PID_FILE", tmp_path / "ui.pid")
    monkeypatch.setattr(cli, "PORT_FILE", tmp_path / "ui.port")
    monkeypatch.setattr(cli, "META_FILE", tmp_path / "ui.json")
    cli.PID_FILE.write_text("4243\n")
    cli.META_FILE.write_text(
        json.dumps(
            {
                "pid": 4243,
                "boot_id": "replacement",
                "host": "127.0.0.1",
                "port": 9124,
            }
        )
    )
    monkeypatch.setattr(cli, "_pid_alive", lambda pid: True)
    stopped = []
    monkeypatch.setattr(cli, "_stop_pid", lambda pid, **kwargs: stopped.append(pid))

    with pytest.raises(cli.CLIError, match="instance changed"):
        cli._stop_ui(
            expected_pid=4242,
            expected_boot_id="original",
            expected_port=9124,
        )
    assert stopped == []

    cli.META_FILE.unlink()
    with pytest.raises(cli.CLIError, match="instance changed"):
        cli._stop_ui(expected_pid=4243, expected_boot_id="replacement")
    assert stopped == []


def test_stop_uses_local_identity_when_ui_is_unresponsive(tmp_path, monkeypatch):
    identity = {"start_id": "s", "argv": ["python", "app"], "cwd": str(tmp_path)}
    monkeypatch.setattr(cli, "PID_FILE", tmp_path / "ui.pid")
    monkeypatch.setattr(cli, "PORT_FILE", tmp_path / "ui.port")
    monkeypatch.setattr(cli, "META_FILE", tmp_path / "ui.json")
    cli.PID_FILE.write_text("4242\n")
    cli.META_FILE.write_text(json.dumps({
        "pid": 4242,
        "boot_id": "boot",
        "host": "127.0.0.1",
        "port": 9124,
        "identity": identity,
    }))
    monkeypatch.setattr(cli, "_pid_alive", lambda pid: True)
    monkeypatch.setattr(cli, "_process_identity", lambda pid: identity)
    stopped = []
    monkeypatch.setattr(
        cli,
        "_stop_pid",
        lambda pid, **kwargs: stopped.append((pid, kwargs)),
    )

    result = cli._stop_ui(force=True)

    assert result["stopped"] is True
    assert stopped == [(4242, {"force": True, "expected_identity": identity})]


def test_force_stop_waits_for_delayed_exit(monkeypatch):
    states = iter([True, True, True, False, False])
    times = iter([0, 1, 1, 2])
    monkeypatch.setattr(cli, "_pid_alive", lambda pid: next(states))
    monkeypatch.setattr(
        cli,
        "_process_identity",
        lambda pid: {"start_id": "s", "argv": ["python"], "cwd": "/state"},
    )
    signals = []
    monkeypatch.setattr(cli.os, "killpg", lambda pid, sig: signals.append(sig))
    monkeypatch.setattr(cli.time, "monotonic", lambda: next(times))
    monkeypatch.setattr(cli.time, "sleep", lambda delay: None)

    cli._stop_pid(
        4242,
        force=True,
        expected_identity={"start_id": "s", "argv": ["python"], "cwd": "/state"},
    )
    assert cli.signal.SIGKILL in signals


def test_stop_refuses_pid_reuse_without_signaling(tmp_path, monkeypatch):
    identity = {"start_id": "original", "argv": ["python", "app"], "cwd": str(tmp_path)}
    monkeypatch.setattr(cli, "PID_FILE", tmp_path / "ui.pid")
    monkeypatch.setattr(cli, "PORT_FILE", tmp_path / "ui.port")
    monkeypatch.setattr(cli, "META_FILE", tmp_path / "ui.json")
    cli.PID_FILE.write_text("4242\n")
    cli.META_FILE.write_text(json.dumps({
        "pid": 4242,
        "boot_id": "boot",
        "host": "127.0.0.1",
        "port": 9124,
        "identity": identity,
    }))
    monkeypatch.setattr(cli, "_pid_alive", lambda pid: True)
    monkeypatch.setattr(
        cli,
        "_process_identity",
        lambda pid: {**identity, "start_id": "replacement"},
    )
    stopped = []
    monkeypatch.setattr(cli, "_stop_pid", lambda pid, **kwargs: stopped.append(pid))

    with pytest.raises(cli.CLIError, match="not Kiyora"):
        cli._stop_ui(force=True)
    assert stopped == []


def test_restart_preserves_recorded_host_and_port(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "PID_FILE", tmp_path / "ui.pid")
    monkeypatch.setattr(cli, "PORT_FILE", tmp_path / "ui.port")
    monkeypatch.setattr(cli, "META_FILE", tmp_path / "ui.json")
    cli.META_FILE.write_text(
        json.dumps({"pid": 4242, "host": "127.0.0.2", "port": 9124})
    )
    captured = {}
    monkeypatch.setattr(cli, "_stop_ui", lambda **kwargs: captured.update(stop=kwargs))
    monkeypatch.setattr(
        cli,
        "_start_ui",
        lambda **kwargs: captured.update(start=kwargs)
        or {"already_running": False, "url": "http://127.0.0.2:9124"},
    )
    args = cli._parser().parse_args(["restart", "--no-browser"])

    assert cli._cmd_restart(args) == 0
    assert captured["start"]["host"] == "127.0.0.2"
    assert captured["start"]["port"] == 9124


def test_health_uses_effective_bind_host(monkeypatch):
    seen = {}

    class Response:
        is_success = True

        def json(self):
            return {"app": "Kiyora", "boot_id": "b"}

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            seen["url"] = url
            return Response()

    monkeypatch.setattr(cli.httpx, "AsyncClient", lambda **kwargs: Client())
    import asyncio

    result = asyncio.run(cli._health(9125, "127.0.0.2"))
    assert result["boot_id"] == "b"
    assert seen["url"] == "http://127.0.0.2:9125/api/health"
    assert cli._base_url(9126, "0.0.0.0") == "http://127.0.0.1:9126"
    assert cli._base_url(9126, "::") == "http://[::1]:9126"


def test_health_rejects_non_object_json(monkeypatch):
    class Response:
        is_success = True

        def json(self):
            return ["not", "an", "object"]

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            return Response()

    monkeypatch.setattr(cli.httpx, "AsyncClient", lambda **kwargs: Client())
    import asyncio

    assert asyncio.run(cli._health(9125, "127.0.0.1")) is None


def test_already_running_requires_owned_matching_instance(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "PID_FILE", tmp_path / "ui.pid")
    monkeypatch.setattr(cli, "META_FILE", tmp_path / "ui.json")
    monkeypatch.setattr(cli, "PORT_FILE", tmp_path / "ui.port")
    cli.PID_FILE.write_text("4242\n")
    cli.META_FILE.write_text(
        json.dumps({"pid": 4242, "host": "127.0.0.1", "port": 9124, "boot_id": "b"})
    )
    monkeypatch.setattr(cli, "_pid_alive", lambda pid: True)
    monkeypatch.setattr(cli, "_pid_is_kiyora_ui", lambda pid: False)
    with pytest.raises(cli.CLIError, match="not Kiyora"):
        cli._start_ui(port=9124, host="127.0.0.1", open_browser=False)


def test_wheel_installs_and_serves_outside_checkout(tmp_path):
    repo = _repo()
    dist = tmp_path / "dist"
    runtime = tmp_path / "runtime"
    home = tmp_path / "home"
    dist.mkdir()
    runtime.mkdir()
    home.mkdir()
    subprocess.run(
        [sys.executable, "-m", "build", "--wheel", "--outdir", str(dist)],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    wheel = next(dist.glob("*.whl"))
    venv = tmp_path / "venv"
    subprocess.run(
        [sys.executable, "-m", "venv", str(venv)],
        check=True,
        capture_output=True,
        text=True,
    )
    pip = venv / "bin" / "pip"
    executable = venv / "bin" / "kiyora"
    subprocess.run(
        [str(pip), "install", str(wheel)],
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    )
    env = os.environ | {
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_DATA_HOME": str(home / ".local" / "share"),
        "XDG_STATE_HOME": str(home / ".local" / "state"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "KIYORA_NO_BROWSER": "1",
    }
    doctor = subprocess.run(
        [str(executable), "doctor"],
        cwd=runtime,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert doctor.returncode == 0, doctor.stderr
    doctor_data = json.loads(doctor.stdout)
    assert doctor_data["assets_present"] is True
    assert "site-packages" in doctor_data["assets_dir"]
    assert str(repo) not in doctor_data["assets_dir"]
    assert (
        Path(doctor_data["assets_dir"]) / "docs" / "assistant-map.md"
    ).is_file()

    port = _free_port()
    start = subprocess.run(
        [str(executable), "start", "--no-browser", "-p", str(port), "--json"],
        cwd=runtime,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=45,
    )
    assert start.returncode == 0, start.stderr
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/", timeout=10
        ) as response:
            page = response.read().decode("utf-8")
        assert "Kiyora" in page
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/static/app.js", timeout=10
        ) as response:
            assert response.status == 200
            assert b"Kiyora" in response.read()
        status = subprocess.run(
            [str(executable), "status", "--json"],
            cwd=runtime,
            env=env,
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert status.returncode == 0
        assert json.loads(status.stdout)["ui"]["running"] is True
    finally:
        stop = subprocess.run(
            [str(executable), "stop", "--force", "--json"],
            cwd=runtime,
            env=env,
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert stop.returncode == 0, stop.stderr
    assert json.loads(stop.stdout)["stopped"] is True
    pid_file = home / ".local" / "state" / "kiyora" / "kiyora-ui.pid"
    assert not pid_file.exists()


def test_cli_models_requires_an_operation():
    with pytest.raises(SystemExit) as exc:
        cli.main(["models"])
    assert exc.value.code == 2
