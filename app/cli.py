from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import importlib.util
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

from . import config, engine_setup, hardware, processes, setup_guidance, stack
from .engines import stable_diffusion_cpp_runtime as sdcpp_runtime

PID_FILE = config.STATE_DIR / "kiyora-ui.pid"
META_FILE = config.STATE_DIR / "kiyora-ui.json"
PORT_FILE = config.STATE_DIR / "kiyora-ui.port"
LOG_FILE = config.LOG_DIR / "kiyora-ui.log"


class CLIError(RuntimeError):
    pass


def _read_pid() -> int | None:
    try:
        pid = int(PID_FILE.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    return pid if pid > 0 else None


def _pid_alive(pid: int | None) -> bool:
    return processes.pid_alive(pid)


def _pid_is_kiyora_ui(pid: int) -> bool:
    metadata = _metadata()
    identity = _process_identity(pid)
    expected = metadata.get("identity")
    return (
        bool(identity)
        and isinstance(expected, dict)
        and metadata.get("pid") == pid
        and _same_identity(identity, expected)
    )


def _pid_reused(pid: int) -> bool:
    """True when the recorded UI PID now belongs to an unrelated process."""
    metadata = _metadata()
    expected = metadata.get("identity")
    if metadata.get("pid") != pid or not isinstance(expected, dict):
        return False
    start_id = _process_start_id(pid)
    return (
        start_id is not None
        and bool(expected.get("start_id"))
        and start_id != expected["start_id"]
        and _process_argv(pid) != expected.get("argv")
    )


def _process_argv(pid: int) -> list[str] | None:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        if raw:
            return [
                part.decode("utf-8", "replace")
                for part in raw.split(b"\x00")
                if part
            ]
    except OSError:
        try:
            result = subprocess.run(
                ["ps", "-ww", "-p", str(pid), "-o", "command="],
                capture_output=True,
                text=True,
                check=False,
            )
            value = result.stdout.strip()
            return shlex.split(value) if result.returncode == 0 and value else None
        except (OSError, ValueError):
            return None


def _process_start_id(pid: int) -> str | None:
    stat = processes.linux_stat(pid)
    if stat is not None:
        return stat["start_id"]
    try:
        result = subprocess.run(
            ["ps", "-p", str(pid), "-o", "lstart="],
            capture_output=True,
            text=True,
            check=False,
        )
        value = result.stdout.strip()
        return value if result.returncode == 0 and value else None
    except OSError:
        return None


def _process_cwd(pid: int) -> str | None:
    try:
        return str(Path(f"/proc/{pid}/cwd").resolve(strict=True))
    except OSError:
        try:
            result = subprocess.run(
                ["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"],
                capture_output=True,
                text=True,
                check=False,
            )
            if result.returncode == 0:
                for line in result.stdout.splitlines():
                    if line.startswith("n"):
                        return line[1:]
        except OSError:
            pass
    return None


def _process_identity(pid: int) -> dict[str, Any] | None:
    start_id = _process_start_id(pid)
    argv = _process_argv(pid)
    cwd = _process_cwd(pid)
    if start_id is None or not argv or cwd is None:
        return None
    return {
        "start_id": start_id,
        "argv": argv,
        "cwd": cwd,
    }


def _same_identity(current: dict[str, Any], expected: dict[str, Any]) -> bool:
    return (
        current.get("start_id") == expected.get("start_id")
        and current.get("argv") == expected.get("argv")
        and current.get("cwd") == expected.get("cwd")
    )


def _port() -> int:
    try:
        return int(PORT_FILE.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return config.PORT


def _metadata() -> dict[str, Any]:
    try:
        value = json.loads(META_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _probe_host(host: str) -> str:
    if host in {"", "0.0.0.0", "*"}:
        return "127.0.0.1"
    if host in {"::", "[::]"}:
        return "::1"
    return host


def _base_url(port: int | None = None, host: str | None = None) -> str:
    selected_port = port or _port()
    selected_host = _probe_host(host or str(_metadata().get("host") or config.HOST))
    formatted = f"[{selected_host}]" if ":" in selected_host and not selected_host.startswith("[") else selected_host
    return f"http://{formatted}:{selected_port}"


async def _health(port: int, host: str) -> dict[str, Any] | None:
    try:
        async with httpx.AsyncClient(timeout=1.5) as client:
            response = await client.get(f"{_base_url(port, host)}/api/health")
        if response.is_success:
            value = response.json()
            return value if isinstance(value, dict) else None
    except (httpx.HTTPError, ValueError, TypeError):
        pass
    return None


async def _wait_for_health(
    process: subprocess.Popen,
    port: int,
    host: str,
    boot_id: str,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise CLIError(
                f"Kiyora exited before becoming ready (code {process.returncode})"
            )
        health = await _health(port, host)
        if (
            health is not None
            and health.get("app") == config.APP_NAME
            and health.get("boot_id") == boot_id
        ):
            return health
        await asyncio.sleep(0.2)
    raise CLIError(f"Kiyora did not become ready at {_base_url(port, host)}")


def _resolved_child_env(host: str, port: int, boot_id: str) -> dict[str, str]:
    env = os.environ.copy()
    env.update(config.resolved_path_environment())
    env.update(
        {
            "KIYORA_HOST": host,
            "KIYORA_PORT": str(port),
            "KIYORA_BOOT_ID": boot_id,
        }
    )
    env.setdefault("PYTHONUNBUFFERED", "1")
    return env


def _in_wsl() -> bool:
    if os.environ.get("WSL_DISTRO_NAME") or os.environ.get("WSL_INTEROP"):
        return True
    with contextlib.suppress(OSError):
        return "microsoft" in Path("/proc/version").read_text(encoding="utf-8").lower()
    return False


def _is_remote_session() -> bool:
    return any(
        os.environ.get(key)
        for key in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY")
    )


def _windows_command_tokens(line: str) -> list[str]:
    """Tokenize a native Windows command line, including embedded quotes."""
    tokens: list[str] = []
    current: list[str] = []
    in_quotes = False
    token_started = False
    index = 0
    while index < len(line):
        char = line[index]
        if char == "\\":
            end = index
            while end < len(line) and line[end] == "\\":
                end += 1
            count = end - index
            if end < len(line) and line[end] == '"':
                current.append("\\" * (count // 2))
                token_started = True
                if count % 2:
                    current.append('"')
                    index = end + 1
                else:
                    index = end
                continue
            current.append("\\" * count)
            token_started = True
            index = end
            continue
        if char == '"':
            in_quotes = not in_quotes
            token_started = True
            index += 1
            continue
        if char.isspace() and not in_quotes:
            if token_started:
                tokens.append("".join(current))
                current = []
                token_started = False
            index += 1
            continue
        current.append(char)
        token_started = True
        index += 1
    if token_started:
        tokens.append("".join(current))
    return tokens


def _browser_override_tokens(entry: str) -> list[str]:
    if sys.platform == "win32":
        return _windows_command_tokens(entry)
    try:
        return shlex.split(entry)
    except ValueError:
        return []


def _split_browser_entries(raw: str, separator: str) -> list[str]:
    """Split BROWSER alternatives only at separators outside quotes."""
    entries: list[str] = []
    current: list[str] = []
    quote: str | None = None
    index = 0
    while index < len(raw):
        char = raw[index]
        if sys.platform == "win32":
            if char == "\\":
                end = index
                while end < len(raw) and raw[end] == "\\":
                    end += 1
                count = end - index
                if end < len(raw) and raw[end] == '"':
                    current.append(raw[index:end + 1])
                    if count % 2 == 0:
                        quote = None if quote == '"' else '"'
                    index = end + 1
                    continue
                current.append(raw[index:end])
                index = end
                continue
            if char == '"':
                quote = None if quote == '"' else '"'
                current.append(char)
                index += 1
                continue
            if char == separator and quote is None:
                entries.append("".join(current))
                current = []
                index += 1
                continue
            current.append(char)
            index += 1
            continue
        if char == "\\" and quote != "'":
            current.append(char)
            if index + 1 < len(raw):
                current.append(raw[index + 1])
                index += 2
            else:
                index += 1
            continue
        if quote is not None:
            current.append(char)
            if char == quote:
                quote = None
            index += 1
            continue
        if char in {"'", '"'}:
            quote = char
            current.append(char)
            index += 1
            continue
        if char == separator:
            entries.append("".join(current))
            current = []
            index += 1
            continue
        current.append(char)
        index += 1
    entries.append("".join(current))
    return entries


def _browser_override_commands(url: str) -> list[list[str]]:
    raw = os.environ.get("BROWSER", "").strip()
    if not raw:
        return []
    separator = ";" if sys.platform == "win32" else os.pathsep
    commands: list[list[str]] = []
    for entry in _split_browser_entries(raw, separator):
        entry = entry.strip()
        if not entry:
            continue
        parts = _browser_override_tokens(entry)
        if not parts:
            continue
        has_placeholder = any("%s" in part for part in parts)
        command = [
            part.replace("%s", url) if "%s" in part else part
            for part in parts
        ]
        if not has_placeholder:
            command.append(url)
        if not any(sep in command[0] for sep in ("/", "\\")):
            resolved = shutil.which(command[0])
            if resolved:
                command[0] = resolved
        commands.append(command)
    return commands


def _browser_commands(url: str) -> list[list[str]]:
    """Ordered browser opener candidates for this environment."""
    remote = _is_remote_session()
    commands = [] if remote else _browser_override_commands(url)
    in_wsl = _in_wsl()
    if not remote:
        if in_wsl:
            wslview = shutil.which("wslview")
            if wslview:
                commands.append([wslview, url])
            powershell = shutil.which("powershell.exe")
            if powershell:
                commands.append([
                    powershell,
                    "-NoProfile",
                    "-Command",
                    f"Start-Process '{url}'",
                ])
            cmd = shutil.which("cmd.exe")
            if cmd:
                commands.append([cmd, "/c", "start", "", url])
            explorer = shutil.which("explorer.exe")
            if explorer:
                commands.append([explorer, url])
        elif sys.platform == "darwin":
            commands.append([shutil.which("open") or "/usr/bin/open", url])
            return commands
    if sys.platform == "darwin":
        return commands
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return commands
    xdg_open = shutil.which("xdg-open")
    if xdg_open:
        commands.append([xdg_open, url])
    # WSL has gio but no desktop portal, so it silently fails or hangs.
    if not in_wsl:
        gio = shutil.which("gio")
        if gio:
            commands.append([gio, "open", url])
    return commands


def _browser_command(url: str) -> list[str] | None:
    """Pick the preferred browser opener for this environment, or None."""
    commands = _browser_commands(url)
    return commands[0] if commands else None


# One monotonic 3.5 s deadline applies to each opener candidate.
# Accepted: the candidate exits 0 before the deadline (dispatch acknowledged,
# not proof of render).
# Failed: spawn error or nonzero exit before the deadline; try the next
# candidate once. If every candidate definitively fails, worker exits 1.
# Inconclusive: no status observed before the deadline, including a wait that
# returns a status first observed at or after the deadline (stalled helper,
# attached browser, or custom BROWSER command). The worker exits 2 without
# sending a signal, without launching fallback, and relies on the already-printed
# URL. A later exit is not revisited.
BROWSER_ATTEMPT_DEADLINE_S = 3.5
BROWSER_WORKER_INCONCLUSIVE = 2
_BROWSER_WORKER_CODE = r"""
import base64
import json
import os
import subprocess
import sys
import time

DEADLINE_S = __DEADLINE_S__
INCONCLUSIVE_EXIT = __INCONCLUSIVE_EXIT__


def _run_attempt(command):
    deadline = time.monotonic() + DEADLINE_S
    popen_kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True
    try:
        process = subprocess.Popen(command, **popen_kwargs)
    except OSError:
        return "failed"
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return "inconclusive"
    try:
        returncode = process.wait(timeout=remaining)
    except subprocess.TimeoutExpired:
        return "inconclusive"
    if time.monotonic() >= deadline:
        return "inconclusive"
    return "accepted" if returncode == 0 else "failed"


commands = json.loads(base64.urlsafe_b64decode(sys.argv[1]))
for command in commands:
    outcome = _run_attempt(command)
    if outcome == "accepted":
        raise SystemExit(0)
    if outcome == "inconclusive":
        raise SystemExit(INCONCLUSIVE_EXIT)
if len(sys.argv) > 2 and sys.argv[2] == "startfile":
    try:
        os.startfile(sys.argv[3])
    except (AttributeError, OSError):
        raise SystemExit(1)
    raise SystemExit(0)
raise SystemExit(1)
""".strip().replace(
    "__DEADLINE_S__",
    repr(BROWSER_ATTEMPT_DEADLINE_S),
).replace(
    "__INCONCLUSIVE_EXIT__",
    repr(BROWSER_WORKER_INCONCLUSIVE),
)


def _browser_worker_argv(
    commands: list[list[str]],
    *,
    startfile_url: str | None = None,
) -> list[str]:
    payload = base64.urlsafe_b64encode(
        json.dumps(commands, separators=(",", ":")).encode("utf-8")
    ).decode("ascii")
    argv = [sys.executable, "-c", _BROWSER_WORKER_CODE, payload]
    if startfile_url:
        argv.extend(["startfile", startfile_url])
    return argv


def _spawn_browser_worker(
    commands: list[list[str]],
    *,
    startfile_url: str | None = None,
) -> bool:
    argv = _browser_worker_argv(commands, startfile_url=startfile_url)
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0)
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen(argv, **kwargs)
    except OSError:
        return False
    return True


def _open_browser(url: str) -> bool:
    if sys.platform == "win32":
        if _is_remote_session():
            return False
        overrides = _browser_override_commands(url)
        if overrides:
            return _spawn_browser_worker(overrides, startfile_url=url)
        try:
            os.startfile(url)  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            return False
        return True
    commands = _browser_commands(url)
    preferred = _browser_command(url)
    if preferred and (not commands or preferred != commands[0]):
        commands = [preferred, *[
            command for command in commands if command != preferred
        ]]
    if not commands:
        return False
    return _spawn_browser_worker(commands)


def _start_ui(*, port: int, host: str, open_browser: bool) -> dict[str, Any]:
    if not 1 <= port <= 65535:
        raise CLIError("port must be between 1 and 65535")
    pid = _read_pid()
    # A crash can leave a PID file behind whose number another process now holds.
    if _pid_alive(pid) and not _pid_reused(pid):
        metadata = _metadata()
        if not _pid_is_kiyora_ui(pid):
            raise CLIError(f"PID file points to a process that is not Kiyora: {pid}")
        running_port = int(metadata.get("port") or _port())
        running_host = str(metadata.get("host") or config.HOST)
        health = asyncio.run(_health(running_port, running_host))
        if (
            health is not None
            and bool(metadata.get("boot_id"))
            and health.get("boot_id") == metadata.get("boot_id")
        ):
            return {
                "started": False,
                "already_running": True,
                "pid": pid,
                "url": _base_url(running_port, running_host),
            }
        raise CLIError(
            f"Kiyora PID {pid} is alive but is not answering the health endpoint"
        )

    for required in (
        config.ASSETS_DIR / "templates" / "index.html",
        config.ASSETS_DIR / "static",
        config.ASSETS_DIR / "workflows",
    ):
        if not required.exists():
            raise CLIError(f"packaged asset is missing: {required}")

    config.STATE_DIR.mkdir(parents=True, exist_ok=True)
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    boot_id = uuid.uuid4().hex
    env = _resolved_child_env(host, port, boot_id)
    with LOG_FILE.open("ab") as log_file:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                host,
                "--port",
                str(port),
            ],
            cwd=str(config.STATE_DIR),
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env=env,
        )
    identity = _process_identity(process.pid)
    if identity is None:
        _stop_pid(process.pid, force=True)
        raise CLIError("could not verify the spawned Kiyora process identity")
    PID_FILE.write_text(f"{process.pid}\n", encoding="utf-8")
    PORT_FILE.write_text(f"{port}\n", encoding="utf-8")
    META_FILE.write_text(
        json.dumps(
            {
                "pid": process.pid,
                "host": host,
                "port": port,
                "boot_id": boot_id,
                "identity": identity,
            },
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    try:
        asyncio.run(_wait_for_health(process, port, host, boot_id))
    except CLIError:
        _stop_pid(process.pid, force=True, expected_identity=identity)
        PID_FILE.unlink(missing_ok=True)
        PORT_FILE.unlink(missing_ok=True)
        META_FILE.unlink(missing_ok=True)
        raise
    url = _base_url(port, host)
    if open_browser:
        _open_browser(url)
    return {"started": True, "already_running": False, "pid": process.pid, "url": url}


def _stop_pid(
    pid: int,
    *,
    force: bool = False,
    expected_identity: dict[str, Any] | None = None,
) -> None:
    if not _pid_alive(pid):
        return
    try:
        os.killpg(pid, signal.SIGTERM)
    except (OSError, ProcessLookupError):
        with contextlib.suppress(OSError, ProcessLookupError):
            os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + (5.0 if not force else 1.0)
    while _pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    if force and _pid_alive(pid):
        if (
            expected_identity is not None
            and not _same_identity(_process_identity(pid) or {}, expected_identity)
        ):
            raise CLIError(f"Kiyora PID {pid} changed before forced stop")
        with contextlib.suppress(OSError, ProcessLookupError):
            os.killpg(pid, signal.SIGKILL)
        force_deadline = time.monotonic() + 5.0
        while _pid_alive(pid) and time.monotonic() < force_deadline:
            time.sleep(0.1)
    if _pid_alive(pid):
        raise CLIError(f"Kiyora PID {pid} did not stop; retry with --force")


def _stop_ui(
    *,
    force: bool = False,
    expected_pid: int | None = None,
    expected_boot_id: str | None = None,
    expected_host: str | None = None,
    expected_port: int | None = None,
) -> dict[str, Any]:
    pid = _read_pid()
    metadata = _metadata()
    if (
        (expected_pid is not None and pid != expected_pid)
        or (expected_boot_id is not None and metadata.get("boot_id") != expected_boot_id)
        or (expected_host is not None and metadata.get("host") != expected_host)
        or (expected_port is not None and metadata.get("port") != expected_port)
    ):
        raise CLIError("managed Kiyora instance changed before the stop request")
    if not _pid_alive(pid) or _pid_reused(pid):
        PID_FILE.unlink(missing_ok=True)
        PORT_FILE.unlink(missing_ok=True)
        META_FILE.unlink(missing_ok=True)
        return {"stopped": False, "already_stopped": True}
    assert pid is not None
    if not _pid_is_kiyora_ui(pid):
        raise CLIError(f"PID file points to a process that is not Kiyora: {pid}")
    _stop_pid(
        pid,
        force=force,
        expected_identity=metadata.get("identity")
        if isinstance(metadata.get("identity"), dict)
        else None,
    )
    PID_FILE.unlink(missing_ok=True)
    PORT_FILE.unlink(missing_ok=True)
    META_FILE.unlink(missing_ok=True)
    return {"stopped": True, "already_stopped": False, "pid": pid}


def _tail(path: Path, lines: int) -> list[str]:
    if not path.is_file():
        raise CLIError(f"log file does not exist: {path}")
    content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return content[-max(0, lines) :]


def _follow(path: Path) -> None:
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        handle.seek(0, os.SEEK_END)
        try:
            while True:
                line = handle.readline()
                if line:
                    print(line, end="", flush=True)
                else:
                    time.sleep(0.2)
        except KeyboardInterrupt:
            return


def _print_json(value: Any) -> None:
    print(json.dumps(value, indent=2, sort_keys=True, default=str))


async def _stack_status() -> dict[str, Any]:
    return await stack.StackManager().all_status()


def managed_instance(*, pid: int, host: str | None = None, port: int | None = None) -> bool:
    metadata = _metadata()
    return (
        _read_pid() == pid
        and _pid_is_kiyora_ui(pid)
        and (host is None or metadata.get("host") == host)
        and (port is None or metadata.get("port") == port)
        and bool(metadata.get("boot_id"))
        and os.environ.get("KIYORA_BOOT_ID", "") == metadata.get("boot_id")
    )


def managed_endpoint() -> tuple[str, int] | None:
    metadata = _metadata()
    host = metadata.get("host")
    port = metadata.get("port")
    if not isinstance(host, str) or not isinstance(port, int):
        return None
    return host, port


def restart_environment(*, host: str, port: int) -> dict[str, str]:
    return _resolved_child_env(
        host,
        port,
        str(_metadata().get("boot_id") or os.environ["KIYORA_BOOT_ID"]),
    )


def _cmd_start(args: argparse.Namespace) -> int:
    result = _start_ui(
        port=args.port,
        host=args.host,
        open_browser=not args.no_browser
        and os.getenv("KIYORA_NO_BROWSER", "0").lower() not in {"1", "true", "yes"},
    )
    if args.json:
        _print_json(result)
    elif result["already_running"]:
        print(f"Kiyora is already running at {result['url']}")
    else:
        print(f"Kiyora: {result['url']}")
    return 0


def _cmd_up(args: argparse.Namespace) -> int:
    ui = _start_ui(
        port=args.port,
        host=args.host,
        open_browser=not args.no_browser
        and os.getenv("KIYORA_NO_BROWSER", "0").lower() not in {"1", "true", "yes"},
    )
    services = asyncio.run(stack.StackManager().start_all())
    if args.json:
        _print_json({"ui": ui, "stack": services})
    elif ui["already_running"]:
        print(f"Kiyora is already running at {ui['url']}")
    else:
        print(f"Kiyora: {ui['url']}")
    return 0


def _cmd_stop(args: argparse.Namespace) -> int:
    result = _stop_ui(
        force=args.force,
        expected_pid=args.expected_pid,
        expected_boot_id=args.expected_boot_id,
        expected_host=args.expected_host,
        expected_port=args.expected_port,
    )
    if args.json:
        _print_json(result)
    elif result["already_stopped"]:
        print("Kiyora is not running")
    else:
        print("Kiyora stopped")
    return 0


def _cmd_restart(args: argparse.Namespace) -> int:
    metadata = _metadata()
    if args.host is None:
        args.host = str(metadata.get("host") or config.HOST)
    if args.port is None:
        args.port = int(metadata.get("port") or _port())
    _stop_ui(
        force=args.force,
        expected_pid=args.expected_pid,
        expected_boot_id=args.expected_boot_id,
        expected_host=args.expected_host,
        expected_port=args.expected_port,
    )
    return _cmd_start(args)


def _engine_cli_report() -> dict[str, Any]:
    try:
        facts = hardware.probe_hardware(
            models_root=config.MODELS_DIR,
            staging_root=config.STATE_DIR,
        )
        plan = engine_setup.engine_plan(
            facts,
            adopted_paths=engine_setup.stored_adopted_paths(),
            adopted_backends=engine_setup.stored_adopted_backends(),
        )
        sdcpp = sdcpp_runtime.run_plan(
            facts,
            adopted_path=engine_setup.stored_engine_path(
                engine_setup.STABLE_DIFFUSION_CPP
            ),
            adopted_backend=engine_setup.stored_adopted_backends().get(
                engine_setup.STABLE_DIFFUSION_CPP
            ),
        )
    except Exception as exc:
        return {
            "active": engine_setup.active_engine(),
            "error": f"{exc.__class__.__name__}: {exc}",
        }
    return {
        "active": engine_setup.active_engine(),
        "suggested": plan.get("suggested"),
        "compatible": plan.get("compatible_engines") or [],
        "no_default_warning": plan.get("no_default_warning"),
        "hardware": facts,
        "engines": {
            engine_id: {
                "label": evaluation.get("label"),
                "verdict": evaluation.get("verdict"),
                "fit_label": evaluation.get("fit_label"),
                "qualified": evaluation.get("qualified"),
                "selectable": evaluation.get("selectable"),
                "selected_backend": evaluation.get("selected_backend"),
                "starter_variant_id": evaluation.get("starter_variant_id"),
                "reasons": evaluation.get("reasons") or [],
                "requirements": evaluation.get("requirements"),
                "active": engine_id == engine_setup.active_engine(),
            }
            for engine_id, evaluation in (plan.get("engines") or {}).items()
        },
        "stable_diffusion_cpp": {
            key: sdcpp.get(key)
            for key in (
                "ownership",
                "state",
                "action",
                "binary",
                "backend",
                "verified",
                "managed",
                "adopted",
                "adopted_error",
                "reasons",
            )
        },
    }


def _cmd_status(args: argparse.Namespace) -> int:
    pid = _read_pid()
    metadata = _metadata()
    port = int(metadata.get("port") or _port())
    host = str(metadata.get("host") or config.HOST)
    health = asyncio.run(_health(port, host))
    running = (
        _pid_alive(pid)
        and health is not None
        and bool(metadata.get("boot_id"))
        and health.get("boot_id") == metadata.get("boot_id")
    )
    owned = bool(pid and running and _pid_is_kiyora_ui(pid))
    engines = _engine_cli_report()
    result = {
        "ui": {
            "running": owned,
            "pid": pid if owned else None,
            "url": _base_url(port, host),
            "health": health,
        },
        "stack": asyncio.run(_stack_status()),
        "engine": engines.get("active"),
        "engines": engines.get("engines") or {},
        "engine_report": engines,
    }
    if args.json:
        _print_json(result)
    else:
        ui = result["ui"]
        print(f"Kiyora: {'running' if ui['running'] else 'stopped'}  {ui['url']}")
        print(
            f"Active engine: {engine_setup.ENGINE_LABELS.get(engines.get('active') or '', engines.get('active'))}"
        )
        for service in result["stack"]["services"].values():
            print(f"{service.get('label') or service['id']}: {service['state']}")
        for engine_id, info in (engines.get("engines") or {}).items():
            reasons = "; ".join(
                str(reason.get("message") or reason.get("code"))
                for reason in info.get("reasons") or []
            )
            suffix = f" — {reasons}" if reasons else ""
            print(
                f"{info.get('label') or engine_id}: {info.get('fit_label') or info.get('verdict')}{suffix}"
            )
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    services = None
    overlay_report = None
    overlay_error = None
    if args.overlay:
        try:
            from . import overlays

            overlay_report = overlays.validate_content()
        except Exception as exc:
            overlay_error = f"{exc.__class__.__name__}: {exc}"
    else:
        services = asyncio.run(_stack_status())
    result = {
        "config": str(config.CONFIG_FILE),
        "data_dir": str(config.DATA_DIR),
        "state_dir": str(config.STATE_DIR),
        "assets_dir": str(config.ASSETS_DIR),
        "models_dir": str(config.MODELS_DIR),
        "models_present": config.MODELS_DIR.exists(),
        "assets_present": all(
            (
                (config.ASSETS_DIR / "templates" / "index.html").is_file(),
                (config.ASSETS_DIR / "static").is_dir(),
                (config.ASSETS_DIR / "workflows").is_dir(),
                (config.ASSETS_DIR / "studio" / "templates").is_dir(),
                (config.ASSETS_DIR / ".opencode" / "agents" / "kira-guide.md").is_file(),
                (config.ASSETS_DIR / "docs" / "assistant-map.md").is_file(),
            )
        ),
        "stack": services,
        "engine": engine_setup.active_engine(),
        "engines": _engine_cli_report(),
        "overlays": overlay_report,
        "overlay_error": overlay_error,
    }
    _print_json(result)
    return 0 if result["assets_present"] and overlay_error is None else 1


def _cmd_logs(args: argparse.Namespace) -> int:
    selected = {
        "sdcpp": "stable_diffusion_cpp",
        "sd": "stable_diffusion_cpp",
        "stable-diffusion-cpp": "stable_diffusion_cpp",
    }.get(args.service, args.service)
    paths = {
        "ui": LOG_FILE,
        "comfy": stack.STATE_DIR / "comfyui.log",
        "llm": stack.STATE_DIR / "llm.log",
        "stable_diffusion_cpp": stack.STATE_DIR / "stable-diffusion.log",
    }
    path = paths[selected]
    if args.follow:
        _follow(path)
    else:
        for line in _tail(path, args.lines):
            print(line)
    return 0


def _cmd_free(args: argparse.Namespace) -> int:
    result = asyncio.run(
        stack.StackManager().free_memory(include_llm=args.llm)
    )
    if args.json:
        _print_json(result)
    else:
        if result.get("engine") == engine_setup.STABLE_DIFFUSION_CPP:
            message = result.get("message") or (
                result.get("reason") or "stable-diffusion.cpp residency requested"
            )
            print(f"stable-diffusion.cpp: {message}")
        else:
            print("ComfyUI cache unload requested")
        if result.get("llm_stopped"):
            print("LLM stopped")
    return 0


def _model_coordinator():
    from .model_setup import ModelSetupCoordinator

    manager = stack.StackManager()
    return ModelSetupCoordinator(
        runtime_manager=manager.comfy_runtime,
        renderer_starter=lambda: manager.start("comfy"),
        renderer_status=lambda: manager.status("comfy"),
        llm_runtime_manager=manager.llm_runtime,
        external_renderer_configured=config.COMFY_COMMAND is not None,
    )


async def _wait_for_model_operations(coordinator, operations: list[dict]) -> list[dict]:
    return await asyncio.gather(
        *(coordinator.wait(item["operation_id"]) for item in operations)
    )


def _print_setup_blockers(
    reasons: list[dict[str, Any]],
    *,
    stream,
    header: str = "Blocking issues:",
) -> None:
    if not reasons:
        return
    print(f"  {header}", file=stream)
    for reason in reasons:
        code = reason.get("code") or "blocked"
        message = reason.get("message") or "Requirement not met."
        print(f"  - {code}: {message}", file=stream)
        details = []
        if reason.get("detected") is not None:
            details.append(
                f"detected {setup_guidance.format_value(reason['detected'])}"
            )
        if reason.get("required") is not None:
            details.append(
                f"required {setup_guidance.format_value(reason['required'])}"
            )
        if details:
            print("    " + "; ".join(details), file=stream)
        remediation = reason.get("remediation")
        if remediation:
            print(f"    fix: {remediation}", file=stream)


def _print_sdcpp_setup(plan: dict[str, Any], selected: set[str], *, stream) -> None:
    from . import db

    engine = engine_setup.STABLE_DIFFUSION_CPP
    runtime = sdcpp_runtime.run_plan(
        plan["hardware"],
        adopted_path=plan.get("engine_path") or engine_setup.stored_engine_path(engine),
        adopted_backend=plan.get("engine_backend"),
        settings=db.all_settings(),
    )
    asset = runtime.get("asset") or {}
    action = {
        "reuse_adopted": "reuse adopted install",
        "reuse_managed": "reuse managed install",
        "install_managed": (
            f"managed install, build {asset.get('id')} "
            f"({asset.get('size_bytes')} bytes)"
        ),
    }.get(runtime.get("action"), "unavailable")
    print(f"stable-diffusion.cpp: {action}", file=stream)
    evaluation = (plan.get("engines") or {}).get(engine) or {}
    variants = [item for item in plan["variants"] if item["variant_id"] in selected]
    metrics = (evaluation.get("starter_fit") or {}).get("metrics") or {}
    print(
        "Model transfer: "
        f"{sum(item.get('source_bytes') or 0 for item in variants)} bytes; "
        f"disk: {sum(item.get('disk_bytes') or 0 for item in variants)} bytes; "
        f"free: {metrics.get('destination_free_bytes', 'unknown')} bytes",
        file=stream,
    )


def _print_setup_plan(
    plan: dict[str, Any],
    *,
    stream=None,
) -> None:
    target = stream or sys.stdout
    print(
        f"Hardware: {plan['hardware'].get('os')} / "
        f"{plan['hardware'].get('arch')}",
        file=target,
    )
    engine_section = plan.get("engines")
    if isinstance(engine_section, dict):
        suggested = plan.get("suggested_engine") or plan.get("default_engine")
        print(
            "Suggested engine: "
            + (
                engine_setup.ENGINE_LABELS.get(str(suggested), str(suggested))
                if suggested
                else "none"
            ),
            file=target,
        )
        if plan.get("no_default_warning"):
            print(f"Warning: {plan.get('no_default_warning')}", file=target)
        print(
            "Active engine: "
            + engine_setup.ENGINE_LABELS.get(
                str(plan.get("active_engine") or plan.get("engine") or ""),
                str(plan.get("active_engine") or plan.get("engine")),
            ),
            file=target,
        )
        for engine_id, evaluation in engine_section.items():
            if not isinstance(evaluation, dict):
                continue
            label = evaluation.get("label") or engine_id
            verdict = evaluation.get("fit_label") or evaluation.get("verdict") or "Unknown"
            markers = []
            if engine_id == suggested:
                markers.append("suggested")
            if engine_id == (plan.get("active_engine") or plan.get("engine")):
                markers.append("active")
            suffix = f" ({', '.join(markers)})" if markers else ""
            print(f"{label}: {verdict}{suffix}", file=target)
            for reason in evaluation.get("reasons") or []:
                if not isinstance(reason, dict):
                    continue
                message = reason.get("message") or reason.get("code")
                details = []
                if reason.get("detected") is not None:
                    details.append(
                        f"detected {setup_guidance.format_value(reason['detected'])}"
                    )
                if reason.get("required") is not None:
                    details.append(
                        f"required {setup_guidance.format_value(reason['required'])}"
                    )
                extra = f" ({'; '.join(details)})" if details else ""
                print(f"  - {message}{extra}", file=target)
            requirements = evaluation.get("requirements") or {}
            for row in requirements.get("rows") or []:
                if not isinstance(row, dict):
                    continue
                minimum = row.get("minimum") or ""
                detected = row.get("detected")
                line = f"  {row.get('label') or row.get('id')}: minimum {minimum}"
                if detected is not None:
                    line += f"; detected {detected}"
                print(line, file=target)
    llm = plan.get("llm")
    if llm:
        action = llm.get("action")
        print(
            "Local Qwen: "
            + (
                f"ready ({llm.get('kind')})"
                if llm.get("ready")
                else "external reuse"
                if action == "reuse_external"
                else "managed provision + start"
                if action == "provision_managed"
                else "managed start"
                if action == "start_managed"
                else "managed reuse"
                if action == "reuse_managed"
                else "partial/unavailable"
            ),
            file=target,
        )
        print(
            "Local Qwen transfer: "
            f"{llm.get('source_bytes') or 0} bytes; "
            f"disk: {llm.get('disk_bytes') or 0} bytes",
            file=target,
        )
        _print_setup_blockers(
            setup_guidance.blocking_reasons(llm.get("reasons") or [])
            if llm.get("blocked")
            else [],
            stream=target,
        )
    selected = set(
        plan.get("requested_variant_ids") or plan["recommended"]
    )
    sdcpp = plan.get("selected_engine") == engine_setup.STABLE_DIFFUSION_CPP
    if sdcpp:
        _print_sdcpp_setup(plan, selected, stream=target)
    if not sdcpp:
        print(
            "ComfyUI: "
            + (
                "verified MPS"
                if plan["runtime"].get("completion_ready")
                else "managed install + start"
                if plan["runtime"].get("action") == "install_managed"
                else "managed start"
                if plan["runtime"].get("action") == "start_managed"
                else "managed reuse"
                if plan["runtime"].get("action") == "reuse_managed"
                else ("install + start" if plan["runtime"]["install"] else "start")
                if plan["runtime"].get("start")
                else "ready"
                if plan["runtime"]["ready"]
                else "install"
                if plan["runtime"]["install"] and not plan["runtime"]["blocked"]
                else "blocked"
            ),
            file=target,
        )
    _print_setup_blockers(
        setup_guidance.runtime_blockers(plan),
        stream=target,
    )
    for reason in plan["runtime"].get("reasons") or []:
        if (
            isinstance(reason, dict)
            and reason.get("code") == "mps_python_uv_download_planned"
        ):
            print(
                f"  Setup note: {reason.get('message') or 'Setup will download Python 3.12 with uv for ComfyUI.'}",
                file=target,
            )
    _print_setup_blockers(
        setup_guidance.variant_blockers(plan),
        stream=target,
        header="Selected model blocking issues:",
    )
    for item in plan["variants"]:
        marker = "*" if item["variant_id"] in selected else " "
        print(
            f"{marker} {item['bundle_id']}/{item['variant_id']}: "
            f"{item['fit_label']}",
            file=target,
        )
    print("Selected: " + ", ".join(selected), file=target)
    if plan.get("override_exceeds_specs"):
        print("Over-spec override: enabled", file=target)
    elif any(
        item.get("requires_override")
        for item in plan["variants"]
        if item["variant_id"] in selected
    ):
        print(
            "Installing this selection requires --override-exceeds-specs.",
            file=target,
        )
    if plan.get("blocked") and not setup_guidance.plan_blockers(plan):
        print(
            "Blocked: no compatible starter model was selected. Pick an "
            "explicit variant or review the variant fit reasons.",
            file=target,
        )


def _cmd_setup(args: argparse.Namespace) -> int:
    from . import db

    # The CLI can run before the app has ever created the database.
    db.init_db()
    coordinator = _model_coordinator()

    def blocked_error(plan: dict[str, Any]) -> CLIError:
        blockers = setup_guidance.plan_blockers(plan)
        if blockers:
            first = (
                blockers[0].get("message")
                or blockers[0].get("code")
                or "runtime or disk requirements"
            )
            extra = (
                f" (+{len(blockers) - 1} more; see above)"
                if len(blockers) > 1
                else ""
            )
            return CLIError(f"Setup is blocked: {first}{extra}")
        return CLIError(
            "Setup is blocked: no compatible starter model was selected; "
            "see above or run `kiyora setup --plan`."
        )

    async def run() -> dict[str, Any]:
        preview_kwargs: dict[str, Any] = {
            "variant_ids": args.variant or None,
            "override_exceeds_specs": args.override_exceeds_specs,
        }
        if getattr(args, "engine", None):
            preview_kwargs["engine"] = args.engine
        if getattr(args, "engine_path", None):
            preview_kwargs["engine_path"] = args.engine_path
        try:
            plan = await coordinator.preview(**preview_kwargs)
        except SetupModelError as exc:
            blocked_codes = {"RENDERER_BLOCKED", "MODEL_BLOCKED"}
            if args.plan and exc.code == "FIT_OVERRIDE_REQUIRED":
                # Validate the rest of the selection; this preview is not shown.
                try:
                    checked_kwargs = {
                        **preview_kwargs,
                        "override_exceeds_specs": True,
                    }
                    await coordinator.preview(**checked_kwargs)
                except SetupModelError as checked:
                    if checked.code not in blocked_codes:
                        raise
            elif exc.code not in blocked_codes:
                raise
            plan = await (
                coordinator.plan(engine=args.engine)
                if getattr(args, "engine", None)
                else coordinator.plan()
            )
            plan["requested_variant_ids"] = list(
                args.variant
                or plan.get("recommended")
                or []
            )
            if args.plan:
                return {"plan": plan}
            _print_setup_plan(plan, stream=sys.stderr)
            raise blocked_error(plan) from exc
        if args.plan:
            return {"plan": plan}
        if plan["blocked"]:
            _print_setup_plan(plan, stream=sys.stderr)
            raise blocked_error(plan)
        if not args.yes and not sys.stdin.isatty():
            raise CLIError(
                "Setup requires one confirmation; rerun interactively or pass --yes"
            )
        if not args.yes:
            _print_setup_plan(
                plan,
                stream=sys.stderr if args.json else None,
            )
            prompt = "Install the selected Kiyora setup? [y/N] "
            if args.json:
                sys.stderr.write(prompt)
                sys.stderr.flush()
                answer = input().strip()
            else:
                answer = input(prompt).strip()
            if answer.lower() not in {"y", "yes"}:
                raise CLIError("Setup cancelled")
        confirm_kwargs: dict[str, Any] = {
            "variant_ids": args.variant or None,
            "override_exceeds_specs": args.override_exceeds_specs,
            "preview_token": plan["token"],
        }
        if getattr(args, "engine", None):
            confirm_kwargs["engine"] = args.engine
        if getattr(args, "engine_path", None):
            confirm_kwargs["engine_path"] = args.engine_path
        result = await coordinator.confirm(**confirm_kwargs)
        result["completed_operations"] = await _wait_for_model_operations(
            coordinator,
            result["operations"],
        )
        llm_operation = (result.get("llm") or {}).get("operation")
        if llm_operation:
            result["completed_llm_operation"] = (
                await coordinator.wait_llm_operation(
                    llm_operation["operation_id"],
                )
            )
        completed_llm = result.get("completed_llm_operation")
        partial_reasons = []
        if completed_llm and completed_llm.get("state") in {
            "failed",
            "cancelled",
        }:
            partial_reasons.append(
                (completed_llm.get("error") or {}).get("message")
                or f"Local Qwen setup was {completed_llm['state']}."
            )
        elif (result.get("llm") or {}).get("partial"):
            reasons = (result.get("llm") or {}).get("reasons") or []
            partial_reasons.extend(
                reason.get("message")
                for reason in reasons
                if isinstance(reason, dict) and reason.get("message")
            )
            if not partial_reasons:
                partial_reasons.append("Local Qwen remains unavailable.")
        result["partial"] = bool(partial_reasons)
        result["partial_reasons"] = partial_reasons
        failed = [
            item
            for item in result["completed_operations"]
            if item["state"] == "failed"
        ]
        if failed:
            detail = failed[0].get("error") or {}
            raise CLIError(
                f"Setup model operation failed: "
                f"{detail.get('code') or failed[0].get('variant_id')}"
            )
        return result

    from .model_setup import SetupModelError

    try:
        result = asyncio.run(run())
    except SetupModelError as exc:
        raise CLIError(f"{exc.code}: {exc.message}") from exc
    if args.json:
        _print_json(result)
    elif "plan" in result:
        _print_setup_plan(result["plan"])
    else:
        print("Kiyora setup complete")
        for operation in result["completed_operations"]:
            print(f"{operation['variant_id']}: {operation['state']}")
        llm = result.get("completed_llm_operation")
        if llm:
            print(f"Local Qwen: {llm['state']}")
            if llm.get("error"):
                print(
                    "Renderer setup remains available; retry Local Qwen from "
                    "Settings → Models.",
                )
        if result.get("partial"):
            print("Setup partial: " + " ".join(result["partial_reasons"]))
    return 0


def _cmd_models(args: argparse.Namespace) -> int:
    coordinator = _model_coordinator()

    async def run() -> dict[str, Any]:
        if args.models_action == "list":
            return await coordinator.catalog_public()
        if args.models_action in {"install", "verify", "repair"}:
            operation = await coordinator.operation(
                args.models_action,
                args.bundle_id,
                args.variant_id,
                override_exceeds_specs=args.override_exceeds_specs,
            )
            operation = await coordinator.wait(operation["operation_id"])
            if operation["state"] == "failed":
                detail = operation.get("error") or {}
                raise CLIError(
                    f"Model operation failed: "
                    f"{detail.get('code') or operation.get('variant_id')}"
                )
            return operation
        raise CLIError("unsupported model command")

    from .model_setup import SetupModelError

    try:
        result = asyncio.run(run())
    except SetupModelError as exc:
        raise CLIError(f"{exc.code}: {exc.message}") from exc
    if args.json:
        _print_json(result)
    elif args.models_action == "list":
        for item in result["variants"]:
            print(
                f"{item['bundle_id']}/{item['variant_id']}: "
                f"{item['fit_label']}"
            )
    else:
        _print_json(result)
    return 0


async def _ask(message: str, *, admin: bool) -> str:
    binary = Path(config.OPENCODE_BIN).expanduser()
    if not binary.is_file():
        located = shutil.which(config.OPENCODE_BIN)
        if located is None:
            raise CLIError(
                "opencode CLI not found. Install it or set KIYORA_OPENCODE_BIN."
            )
        binary = Path(located)
    agent = "kira-admin" if admin else "kira-guide"
    command = [
        str(binary),
        "run",
        "--format",
        "json",
        "--agent",
        agent,
        "--archived",
    ]
    if admin:
        command.append("--auto")
    command.append(message)
    process = await asyncio.create_subprocess_exec(
        *command,
        cwd=str(config.ASSETS_DIR),
        env=os.environ.copy(),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    assert process.stdout is not None
    chunks: list[str] = []
    while line := await process.stdout.readline():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "text":
            part = event.get("part") or {}
            chunks.append(str(part.get("text") or ""))
    stderr = b""
    if process.stderr is not None:
        stderr = await process.stderr.read()
    code = await process.wait()
    if code:
        detail = stderr.decode("utf-8", "replace").strip()
        raise CLIError(f"OpenCode exited with {code}" + (f": {detail}" if detail else ""))
    return "".join(chunks).strip()


def _cmd_ask(args: argparse.Namespace) -> int:
    answer = asyncio.run(_ask(" ".join(args.question), admin=args.admin))
    if not answer:
        raise CLIError("Kira returned an empty response")
    print(answer)
    return 0


def _cmd_mcp(args: argparse.Namespace) -> int:
    if importlib.util.find_spec("mcp") is None:
        raise CLIError("The MCP server needs the extra: pip install 'kiyora[mcp]'")
    from . import mcp_server

    # stdout carries the protocol on stdio, so only errors may be printed.
    mcp_server.run(args.transport, host=args.host, port=args.port)
    return 0


def _cmd_lora(args: argparse.Namespace) -> int:
    from . import lora_cli

    return int(lora_cli.main(args.rest))


def _cmd_kira(args: argparse.Namespace) -> int:
    from . import kira_cli

    return int(kira_cli.main(args.rest))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kiyora",
        description="Run and inspect the portable Kiyora studio.",
    )
    subcommands = parser.add_subparsers(dest="command", required=True)

    start = subcommands.add_parser("start", help="start only the Kiyora UI")
    start.add_argument("-p", "--port", type=int, default=config.PORT)
    start.add_argument("--host", default=config.HOST)
    start.add_argument("--no-browser", action="store_true")
    start.add_argument("--json", action="store_true")
    start.set_defaults(handler=_cmd_start)

    up = subcommands.add_parser("up", help="start the UI and configured services")
    up.add_argument("-p", "--port", type=int, default=config.PORT)
    up.add_argument("--host", default=config.HOST)
    up.add_argument("--no-browser", action="store_true")
    up.add_argument("--json", action="store_true")
    up.set_defaults(handler=_cmd_up)

    stop = subcommands.add_parser("stop", help="stop only the Kiyora UI")
    stop.add_argument("--force", action="store_true")
    stop.add_argument("--json", action="store_true")
    stop.add_argument("--expected-pid", type=int, help=argparse.SUPPRESS)
    stop.add_argument("--expected-boot-id", help=argparse.SUPPRESS)
    stop.add_argument("--expected-host", help=argparse.SUPPRESS)
    stop.add_argument("--expected-port", type=int, help=argparse.SUPPRESS)
    stop.set_defaults(handler=_cmd_stop)

    restart = subcommands.add_parser("restart", help="restart the Kiyora UI")
    restart.add_argument("-p", "--port", type=int, default=None)
    restart.add_argument("--host", default=None)
    restart.add_argument("--force", action="store_true")
    restart.add_argument("--no-browser", action="store_true")
    restart.add_argument("--json", action="store_true")
    restart.add_argument("--expected-pid", type=int, help=argparse.SUPPRESS)
    restart.add_argument("--expected-boot-id", help=argparse.SUPPRESS)
    restart.add_argument("--expected-host", help=argparse.SUPPRESS)
    restart.add_argument("--expected-port", type=int, help=argparse.SUPPRESS)
    restart.set_defaults(handler=_cmd_restart)

    status = subcommands.add_parser("status", help="show UI and service state")
    status.add_argument("--json", action="store_true")
    status.set_defaults(handler=_cmd_status)

    doctor = subcommands.add_parser("doctor", help="report package and runtime health")
    doctor.add_argument("--overlay", action="store_true")
    doctor.set_defaults(handler=_cmd_doctor)

    logs = subcommands.add_parser("logs", help="show Kiyora service logs")
    logs.add_argument(
        "service",
        choices=(
            "ui",
            "comfy",
            "llm",
            "stable_diffusion_cpp",
            "sdcpp",
            "sd",
            "stable-diffusion-cpp",
        ),
        nargs="?",
        default="ui",
    )
    logs.add_argument("-f", "--follow", action="store_true")
    logs.add_argument("-n", "--lines", type=int, default=100)
    logs.set_defaults(handler=_cmd_logs)

    free = subcommands.add_parser(
        "free", help="ask the active local engine to release cached models"
    )
    free.add_argument("--llm", action="store_true")
    free.add_argument("--json", action="store_true")
    free.set_defaults(handler=_cmd_free)

    setup = subcommands.add_parser(
        "setup",
        help="detect and install the recommended public model setup",
    )
    setup.add_argument("--variant", action="append")
    setup.add_argument(
        "--engine",
        choices=engine_setup.ENGINE_IDS,
        default=None,
        help="select a local engine explicitly",
    )
    setup.add_argument(
        "--engine-path",
        default=None,
        help="point to an existing adopted engine install",
    )
    setup.add_argument("--override-exceeds-specs", action="store_true")
    setup.add_argument("--yes", action="store_true")
    setup.add_argument("--plan", action="store_true")
    setup.add_argument("--json", action="store_true")
    setup.set_defaults(handler=_cmd_setup)

    models = subcommands.add_parser(
        "models",
        help="list and maintain installed model bundles",
    )
    models.set_defaults(handler=_cmd_models)
    model_actions = models.add_subparsers(
        dest="models_action",
        required=True,
    )
    model_list = model_actions.add_parser("list")
    model_list.add_argument("--json", action="store_true")
    for action in ("install", "verify", "repair"):
        command = model_actions.add_parser(action)
        command.add_argument("bundle_id")
        command.add_argument("variant_id")
        command.add_argument("--override-exceeds-specs", action="store_true")
        command.add_argument("--json", action="store_true")

    ask = subcommands.add_parser("ask", help="ask Kira from the terminal")
    ask.add_argument("--admin", action="store_true")
    ask.add_argument("question", nargs="+")
    ask.set_defaults(handler=_cmd_ask)

    for name, text, handler in (
        ("lora", "search, add, verify and convert LoRAs", _cmd_lora),
        ("kira", "list and land Kira workspace clones", _cmd_kira),
    ):
        delegated = subcommands.add_parser(name, help=text, add_help=False)
        delegated.add_argument("rest", nargs=argparse.REMAINDER)
        delegated.set_defaults(handler=handler)

    mcp = subcommands.add_parser(
        "mcp", help="serve Kiyora to external agents over the Model Context Protocol",
    )
    mcp.add_argument("--transport", choices=("stdio", "streamable-http"), default="stdio")
    mcp.add_argument("--host", default="127.0.0.1", help="streamable-http bind (loopback only)")
    mcp.add_argument("--port", type=int, default=7861, help="streamable-http port")
    mcp.set_defaults(handler=_cmd_mcp)
    return parser


_DELEGATED = {"lora": _cmd_lora, "kira": _cmd_kira}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] in _DELEGATED:
        # These forward everything, including --help, to their own parsers.
        return int(_DELEGATED[argv[0]](argparse.Namespace(rest=argv[1:])))
    args = _parser().parse_args(argv)
    try:
        return int(args.handler(args))
    except (CLIError, stack.StackError, OSError) as exc:
        print(f"kiyora: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
