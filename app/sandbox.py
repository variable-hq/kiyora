"""Filesystem confinement for the in-app assistant.

The permission rules in `.opencode/agents/*.md` decide which commands the model
may attempt; this module decides where their effects can land. OpenCode's shell
matching is best effort, so the mount namespace built here is the real boundary:
a command that writes outside the mounted paths fails with a normal filesystem
error, whatever its spelling.

Three layouts, one per mode:

* ``guide``    - a staged runtime with the live UI snapshot only. The
                 repository, ``data/`` (beyond ``data/chat``), the models and
                 every shell interpreter are absent, so Guide cannot inspect
                 code even if a tool rule changes.
* ``readonly`` - Admin without Workspace: the real repository (including
                 ``.git``), ``data/`` and the models are readable, nothing is
                 writable except ``/tmp``. A write fails with EROFS.
* ``workspace``- Admin + Workspace: a throwaway clone is the only writable
                 tree, so edits and commits cannot reach the real repository.

The wrapper is bubblewrap. `opencode run --standalone` is required, because the
default CLI hands tool execution to OpenCode's shared background service, which
would run outside this namespace.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import os
import shutil
import subprocess
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import config
from .logging_setup import event, log

BACKEND = "bubblewrap"
WORKSPACE_KEEP = 8
GUIDE_KEEP = 8
GUIDE_SKILLS = (
    "prompt-craft",
    "model-selection",
    "comfy-troubleshooting",
    "style-and-palette",
)

# Read-only system roots needed to execute binaries and resolve DNS.
_SYSTEM_RO = ("/usr", "/lib", "/lib64", "/bin", "/sbin", "/etc")
# Never visible inside the assistant namespace. Directories are replaced with
# an empty tmpfs; files are replaced with /dev/null.
_MASKED = (
    "~/.ssh",
    "~/.aws",
    "~/.gnupg",
    "~/.config/gh",
    "~/.docker",
    "~/.kube",
    "~/.netrc",
    "/mnt/c",
    "/mnt/d",
    "/mnt/e",
)
# Guide has no shell tool, so these masks are the second lock: even a tool that
# accidentally gains shell access cannot spawn an interpreter or a network
# client. Admin and Workspace keep them, because both may run read-only git and
# test commands.
_GUIDE_MASKS = (
    "sh",
    "bash",
    "dash",
    "zsh",
    "fish",
    "busybox",
    "curl",
    "wget",
    "git",
    "ssh",
    "scp",
    "socat",
    "python",
    "python3",
)
# The shared OpenCode state directory stays writable for the session database,
# but its worktree/repo/snapshot/shell stores can contain project files or
# command history. Guide must not see them, especially when Kiyora itself runs
# from an OpenCode worktree.
_STATE_MASKS = (
    "~/.local/share/opencode/worktree",
    "~/.local/share/opencode/repos",
    "~/.local/share/opencode/snapshot",
    "~/.local/share/opencode/shell",
)
_ENV_KEYS = {
    "HOME",
    "USER",
    "LOGNAME",
    "SHELL",
    "TERM",
    "LANG",
    "TMPDIR",
    # Non-secret Kiyora settings so assistant actions resolve the running app.
    "KIYORA_PORT",
    "KIYORA_HOST",
    "KIYORA_DATA_DIR",
    "KIYORA_INPUT_DIR",
    "KIYORA_OUTPUT_DIR",
    "KIYORA_STATE_DIR",
    "KIYORA_LOG_DIR",
    "KIYORA_DB_PATH",
    "KIYORA_MODELS_DIR",
    "KIYORA_COMFY_URL",
    "KIYORA_COMFY_INPUT_DIR",
    "KIYORA_LLM_URL",
}
_ENV_PREFIXES = ("LC_", "XDG_")

_guide_build_lock = threading.Lock()


class SandboxError(RuntimeError):
    """The requested confinement could not be established."""


@dataclass(frozen=True)
class Policy:
    """One mount layout: what the assistant may touch for this message."""

    mode: str
    root: Path
    repo: Path
    data: Path
    chat: Path
    models: Path
    workspace: Path | None = None

    def describe(self) -> str:
        if self.mode == "workspace":
            return f"throwaway clone at {self.root} (real repo read-only)"
        if self.mode == "readonly":
            return "repository read-only"
        return "live UI state only"

    def is_guide(self) -> bool:
        return self.mode == "guide"


def chat_mount(policy: Policy) -> Path:
    if policy.mode == "guide":
        return policy.root / "data" / "chat"
    digest = hashlib.sha256(str(policy.root).encode("utf-8")).hexdigest()[:12]
    return Path("/tmp") / f"kiyora-chat-{digest}"


def bwrap_binary() -> str | None:
    candidate = Path(config.BWRAP_BIN).expanduser()
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    return shutil.which(config.BWRAP_BIN)


@functools.lru_cache(maxsize=1)
def available() -> bool:
    """True when bubblewrap can create an unprivileged namespace here."""
    if config.CHAT_SANDBOX == "off":
        return False
    binary = bwrap_binary()
    if not binary:
        return False
    try:
        subprocess.run(
            [
                binary,
                "--ro-bind",
                "/",
                "/",
                "--unshare-pid",
                "--die-with-parent",
                "/bin/true",
            ],
            capture_output=True,
            timeout=5,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("assistant sandbox unavailable: %s", exc)
        return False
    return True


def enabled() -> bool:
    return config.CHAT_SANDBOX != "off" and available()


def required() -> bool:
    return config.CHAT_SANDBOX == "strict"


def status() -> dict:
    return {
        "enabled": enabled(),
        "backend": BACKEND if available() else None,
        "required": required(),
        "workspace": str(workspace_root()),
        "workspace_default": config.CHAT_WORKSPACE,
        "guide": str(guide_root_dir()),
    }


def _opencode_dir() -> str | None:
    candidate = Path(config.OPENCODE_BIN).expanduser()
    if candidate.is_absolute():
        return str(candidate.parent)
    resolved = shutil.which(config.OPENCODE_BIN)
    return str(Path(resolved).parent) if resolved else None


def child_env() -> dict[str, str]:
    """A minimal environment: no app secrets, no inherited agent state."""
    env = {
        key: value
        for key, value in os.environ.items()
        if key in _ENV_KEYS or key.startswith(_ENV_PREFIXES)
    }
    path_parts = [part for part in (_opencode_dir(),) if part]
    env["PATH"] = ":".join([*path_parts, "/usr/local/bin", "/usr/bin", "/bin"])
    env["TERM"] = "dumb"
    env["NO_COLOR"] = "1"
    return env


def workspace_root() -> Path:
    return Path(config.CHAT_WORKSPACE_DIR).expanduser()


def guide_root_dir() -> Path:
    return Path(config.CHAT_GUIDE_DIR).expanduser()


def _session_dir(root: Path, session_id: str | None) -> Path:
    raw = (session_id or "").strip() or "default"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:10]
    stem = "".join(char for char in raw if char.isalnum() or char in "-_")[:32]
    return root / f"{stem or 'session'}-{digest}"


def workspace_dir(session_id: str | None) -> Path:
    return _session_dir(workspace_root(), session_id)


def guide_dir(session_id: str | None) -> Path:
    return _session_dir(guide_root_dir(), session_id)


def _git(args: list[str], cwd: Path) -> None:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()
        raise SandboxError(f"git {args[0]} failed: {detail[-1] if detail else 'unknown error'}")


def ensure_workspace(session_id: str | None) -> Path:
    """Create the session's throwaway clone once, then reuse it."""
    if not shutil.which("git"):
        raise SandboxError("git is required for workspace mode")
    target = workspace_dir(session_id)
    if (target / ".git").exists():
        return target

    root = workspace_root()
    root.mkdir(parents=True, exist_ok=True)
    staging = root / f".staging-{uuid.uuid4().hex}"
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    try:
        _git(["clone", "--dissociate", "--quiet", str(config.BASE_DIR), str(staging)], root)
        # A clone is a complete repository, but an origin pointing at the real
        # repo would still be a push target. Removing it leaves none.
        _git(["remote", "remove", "origin"], staging)
        raw = (session_id or "").strip() or "default"
        stem = "".join(char for char in raw if char.isalnum() or char in "-_")[:32]
        branch = f"kira/{stem or 'session'}"
        _git(["checkout", "-b", branch], staging)
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        staging.rename(target)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    prune_workspaces()
    event("chat_workspace_created", path=str(target))
    return target


def _guide_sources() -> tuple[Path, ...]:
    root = config.ASSETS_DIR / ".opencode"
    return (
        root / "opencode.json",
        root / "agents" / "kira-guide.md",
        *(root / "skills" / skill for skill in GUIDE_SKILLS),
        root / "plugins" / "kiyora",
    )


def _guide_stamp() -> float:
    stamps = []
    for source in _guide_sources():
        if not source.exists():
            continue
        if source.is_dir():
            stamps.extend(path.stat().st_mtime for path in source.rglob("*") if path.is_file())
        else:
            stamps.append(source.stat().st_mtime)
    return max(stamps, default=0.0)


def _copy_guide_runtime(target: Path) -> None:
    root = config.ASSETS_DIR / ".opencode"
    agents = target / ".opencode" / "agents"
    agents.mkdir(parents=True, exist_ok=True)
    # The live chat snapshot is mounted here; bwrap needs the mountpoint to
    # exist inside the read-only staged root.
    (target / "data" / "chat").mkdir(parents=True, exist_ok=True)
    guide = root / "agents" / "kira-guide.md"
    if guide.is_file():
        shutil.copy2(guide, agents / "kira-guide.md")
    for skill in GUIDE_SKILLS:
        source = root / "skills" / skill
        if source.is_dir():
            shutil.copytree(source, target / ".opencode" / "skills" / skill)
    plugin = root / "plugins" / "kiyora"
    if plugin.is_dir():
        shutil.copytree(plugin, target / ".opencode" / "plugins" / "kiyora")
    # Guide has no repository instructions to load: the map, AGENTS.md and the
    # source tree are deliberately absent. Keep providers/compaction from the
    # project config so the paid tier still has its window and buffer.
    base_config: dict = {"$schema": "https://opencode.ai/config.json"}
    source_config = root / "opencode.json"
    if source_config.is_file():
        with contextlib.suppress(OSError, json.JSONDecodeError):
            base_config.update(json.loads(source_config.read_text(encoding="utf-8")))
    base_config.pop("instructions", None)
    # Guide gets its own typed action plugin only; never inherit a project MCP
    # server or another plugin entry. The copied `.opencode/plugins/kiyora`
    # directory loads automatically, so no explicit path is needed (and a
    # config-relative path would resolve under `.opencode/.opencode`).
    base_config.pop("mcp", None)
    base_config.pop("plugin", None)
    base_config.pop("plugins", None)
    (target / ".opencode" / "opencode.json").write_text(
        json.dumps(base_config, indent=2) + "\n",
        encoding="utf-8",
    )
    (target / ".opencode" / ".stamp").write_text(str(_guide_stamp()), encoding="utf-8")


def stage_guide_chat(
    root: Path,
    snapshot: bytes,
    catalog: bytes,
    attachments: list[tuple[Path, bytes]],
) -> Path:
    """Build one turn's narrow Guide-visible chat state."""
    target = root / "data" / "chat"
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    (target / "ui-state.json").write_bytes(snapshot)
    (target / "catalog.json").write_bytes(catalog)
    for relative, content in attachments:
        path = (target / relative).resolve()
        if target.resolve() not in path.parents:
            raise SandboxError(f"attachment escapes staged chat root: {relative}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return target


def ensure_guide_root(session_id: str | None) -> Path:
    """Build the staged, repository-free runtime for one Guide conversation."""
    target = guide_dir(session_id)
    stamp = _guide_stamp()
    built = target / ".opencode" / ".stamp"
    try:
        fresh = built.is_file() and float(built.read_text(encoding="utf-8")) >= stamp
    except (OSError, ValueError):
        fresh = False
    if fresh:
        return target

    root = guide_root_dir()
    root.mkdir(parents=True, exist_ok=True)
    with _guide_build_lock:
        if built.is_file():
            try:
                if float(built.read_text(encoding="utf-8")) >= stamp:
                    return target
            except (OSError, ValueError):
                pass
        staging = root / f".staging-{uuid.uuid4().hex}"
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True)
        try:
            _copy_guide_runtime(staging)
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)
            staging.rename(target)
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise
    prune_guides()
    event("chat_guide_ready", path=str(target))
    return target


def prune_workspaces(keep: int = WORKSPACE_KEEP) -> None:
    _prune(workspace_root(), keep)


def prune_guides(keep: int = GUIDE_KEEP) -> None:
    _prune(guide_root_dir(), keep)


def _prune(root: Path, keep: int) -> None:
    if not root.is_dir():
        return
    sessions = sorted(
        (
            path
            for path in root.iterdir()
            if path.is_dir() and not path.name.startswith(".staging-")
        ),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    for stale in sessions[keep:]:
        shutil.rmtree(stale, ignore_errors=True)


def _ro(path: Path) -> list[str] | None:
    if not path.exists():
        return None
    return ["--ro-bind", str(path), str(path)]


def _masked(path: Path) -> list[str] | None:
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_dir() and not path.is_symlink():
        return ["--tmpfs", str(path)]
    return ["--ro-bind", "/dev/null", str(path)]


def _guide_masks() -> list[str]:
    args: list[str] = []
    seen: set[str] = set()
    for name in _GUIDE_MASKS:
        for directory in ("/usr/bin", "/bin"):
            path = os.path.join(directory, name)
            if path in seen or not os.path.lexists(path):
                continue
            seen.add(path)
            args += ["--ro-bind", "/dev/null", path]
    return args


def _resolv() -> list[str]:
    link = Path("/etc/resolv.conf")
    if link.is_symlink():
        target = Path(os.path.realpath(link))
        if target.exists():
            return ["--ro-bind", str(target), str(target)]
    if Path("/run/systemd/resolve").is_dir():
        return ["--ro-bind", "/run/systemd/resolve", "/run/systemd/resolve"]
    return []


def build_mounts(policy: Policy) -> list[str]:
    """The bubblewrap mount layout for one policy. Pure and testable."""
    args: list[str] = []
    for path in _SYSTEM_RO:
        if Path(path).exists():
            args += ["--ro-bind", path, path]

    args += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--tmpfs", "/run"]
    args += _resolv()
    for raw in _MASKED:
        masked = _masked(Path(raw).expanduser())
        if masked:
            args += masked

    # OpenCode's own runtime: the binary, project config, session store and the
    # plugin packages it resolves imports from.
    opencode_dir = _opencode_dir()
    runtime = Path.home() / ".opencode"
    if runtime.is_dir():
        args += _ro(runtime) or []
    elif opencode_dir:
        args += _ro(Path(opencode_dir)) or []
    args += _ro(Path.home() / ".config" / "opencode") or []
    for writable in (
        Path.home() / ".local" / "share" / "opencode",
        Path.home() / ".cache" / "opencode",
    ):
        if writable.exists():
            args += ["--bind", str(writable), str(writable)]
    # The session database is writable, but its worktree/repo/snapshot/shell
    # stores are not: they can contain other checkouts or command history.
    # Sources are resolved from the host root, so the repo bind below still
    # works when Kiyora itself runs from an OpenCode worktree.
    for raw in _STATE_MASKS:
        masked = _masked(Path(raw).expanduser())
        if masked:
            args += masked

    if policy.mode == "guide":
        # Only the staged runtime and the live chat snapshot. No repository, no
        # database, no model weights, and no shell binaries.
        args += ["--ro-bind", str(policy.root), str(policy.root)]
        chat_dir = policy.chat
        if chat_dir.is_dir():
            args += ["--ro-bind", str(chat_dir), str(policy.root / "data" / "chat")]
        args += _guide_masks()

    else:
        args += _ro(Path.home() / ".local" / "bin") or []
        args += _ro(Path.home() / ".local" / "state" / "ai") or []
        args += _ro(Path.home() / ".local" / "share" / "ai") or []
        # Model weights stay readable; the assistant never needs to write them.
        # Bind the resolved path: MODELS_DIR is normally a symlink, and bwrap
        # cannot mount through a symlink whose target lives in another bind.
        models = Path(os.path.realpath(policy.models))
        args += _ro(models) or []

        # Runtime state is written by the app, never by the assistant.
        args += ["--ro-bind", str(policy.repo), str(policy.repo)]
        args += _ro(policy.data) or []
        if policy.mode == "workspace" and policy.workspace is not None:
            args += ["--bind", str(policy.workspace), str(policy.workspace)]
            # Relative data paths in the assistant instructions keep working,
            # and the mount is read-only so the clone cannot alter runtime state.
            args += ["--ro-bind", str(policy.data), str(policy.workspace / "data")]
        if policy.chat.is_dir():
            chat_target = chat_mount(policy)
            args += [
                "--dir",
                str(chat_target),
                "--ro-bind",
                str(policy.chat),
                str(chat_target),
            ]

    args += [
        "--unshare-pid",
        "--unshare-ipc",
        "--unshare-uts",
        "--die-with-parent",
        "--new-session",
        "--chdir",
        str(policy.root),
    ]
    return args


def wrap(command: list[str], policy: Policy) -> list[str]:
    binary = bwrap_binary()
    if not binary:
        raise SandboxError("bubblewrap is not installed")
    return [binary, *build_mounts(policy), *command]


def resolve_policy(
    *, admin: bool, workspace: bool, session_id: str | None
) -> Policy | None:
    """Pick the mount layout, or None when the sandbox is off."""
    if workspace and admin and not (config.BASE_DIR / ".git").exists():
        raise SandboxError(
            "Workspace mode requires a Git checkout; the installed package "
            "supports read-only Admin only."
        )
    if not enabled():
        if required():
            raise SandboxError(
                "KIYORA_CHAT_SANDBOX=strict but bubblewrap is unavailable"
            )
        return None
    if not admin:
        return Policy(
            mode="guide",
            root=ensure_guide_root(session_id),
            repo=config.BASE_DIR,
            data=config.DATA_DIR,
            chat=config.CHAT_DIR,
            models=config.MODELS_DIR,
        )
    if workspace:
        root = ensure_workspace(session_id)
        return Policy(
            mode="workspace",
            root=root,
            repo=config.BASE_DIR,
            data=config.DATA_DIR,
            chat=config.CHAT_DIR,
            models=config.MODELS_DIR,
            workspace=root,
        )
    runtime = config.BASE_DIR if (config.BASE_DIR / ".git").exists() else config.ASSETS_DIR
    return Policy(
        mode="readonly",
        root=runtime,
        repo=runtime,
        data=config.DATA_DIR,
        chat=config.CHAT_DIR,
        models=config.MODELS_DIR,
    )
