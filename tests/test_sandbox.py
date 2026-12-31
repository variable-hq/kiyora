from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app import sandbox


def _policy(tmp_path: Path, mode: str) -> sandbox.Policy:
    repo = tmp_path / "repo"
    data = repo / "data"
    chat = tmp_path / "state" / "chat"
    models = tmp_path / "models"
    for path in (repo, data, chat / "screens", models):
        path.mkdir(parents=True, exist_ok=True)
    (repo / ".git").mkdir(exist_ok=True)
    workspace = tmp_path / "workspaces" / "ses_test"
    workspace.mkdir(parents=True, exist_ok=True)
    guide = tmp_path / "guide" / "ses_test"
    guide.mkdir(parents=True, exist_ok=True)
    root = guide if mode == "guide" else workspace if mode == "workspace" else repo
    return sandbox.Policy(
        mode=mode,
        root=root,
        repo=repo,
        data=data,
        chat=chat,
        models=models,
        workspace=workspace if mode == "workspace" else None,
    )


def _binds(args: list[str]) -> list[tuple[str, str, str]]:
    """(flag, source, destination) for every bind-like mount."""
    found: list[tuple[str, str, str]] = []
    for index, value in enumerate(args):
        if value in {"--bind", "--ro-bind", "--tmpfs"}:
            if value == "--tmpfs":
                found.append((value, args[index + 1], args[index + 1]))
            else:
                found.append((value, args[index + 1], args[index + 2]))
    return found


def _has(binds: list[tuple[str, str, str]], flag: str, source: Path, dest: Path | None = None) -> bool:
    return (flag, str(source), str(dest or source)) in binds


def test_guide_mounts_only_the_staged_runtime(tmp_path):
    policy = _policy(tmp_path, "guide")
    binds = _binds(sandbox.build_mounts(policy))
    assert _has(binds, "--ro-bind", policy.root)
    assert _has(binds, "--ro-bind", policy.chat, policy.root / "data" / "chat")
    # The repository, its history and the model weights are absent.
    assert not _has(binds, "--ro-bind", policy.repo)
    assert not _has(binds, "--bind", policy.repo)
    assert not any(source == str(policy.models) for _, source, _ in binds)
    assert not _has(binds, "--ro-bind", policy.chat.parent)
    # Shells and network clients are masked even though Guide has no shell tool.
    masked = {dest for flag, _, dest in binds if flag == "--ro-bind"}
    assert "/usr/bin/bash" in masked or "/bin/bash" in masked
    assert "/usr/bin/curl" in masked or "/bin/curl" in masked


def test_readonly_mounts_repo_and_data_read_only(tmp_path):
    policy = _policy(tmp_path, "readonly")
    args = sandbox.build_mounts(policy)
    binds = _binds(args)
    chat_target = sandbox.chat_mount(policy)
    assert _has(binds, "--ro-bind", policy.repo)
    assert _has(binds, "--ro-bind", policy.data)
    assert not _has(binds, "--bind", policy.repo)
    assert not _has(binds, "--bind", policy.data)
    assert chat_target.parent == Path("/tmp")
    assert _has(binds, "--ro-bind", policy.chat, chat_target)
    assert args.index("--dir") < args.index(str(chat_target))
    assert not (policy.root / "data" / "chat").exists()


def test_workspace_mounts_only_the_clone_writable(tmp_path):
    policy = _policy(tmp_path, "workspace")
    args = sandbox.build_mounts(policy)
    binds = _binds(args)
    chat_target = sandbox.chat_mount(policy)
    assert _has(binds, "--bind", policy.workspace)
    assert _has(binds, "--ro-bind", policy.repo)
    assert not _has(binds, "--bind", policy.repo)
    # Relative data paths keep working inside the clone, read-only.
    assert _has(binds, "--ro-bind", policy.data, policy.workspace / "data")
    assert chat_target.parent == Path("/tmp")
    assert _has(binds, "--ro-bind", policy.chat, chat_target)
    assert args.index("--dir") < args.index(str(chat_target))
    assert not (policy.workspace / "data" / "chat").exists()


def test_mounts_are_namespaced_and_pinned_to_the_root(tmp_path):
    policy = _policy(tmp_path, "readonly")
    args = sandbox.build_mounts(policy)
    for flag in ("--unshare-pid", "--unshare-ipc", "--unshare-uts", "--die-with-parent"):
        assert flag in args
    assert args[args.index("--chdir") + 1] == str(policy.root)


def test_secret_directories_are_masked(tmp_path):
    secret = tmp_path / ".ssh"
    secret.mkdir()
    empty_file = tmp_path / ".netrc"
    empty_file.write_text("token")
    assert sandbox._masked(secret) == ["--tmpfs", str(secret)]
    assert sandbox._masked(empty_file) == ["--ro-bind", "/dev/null", str(empty_file)]
    assert sandbox._masked(tmp_path / "missing") is None


def test_child_env_drops_app_secrets(monkeypatch):
    monkeypatch.setenv("KIYORA_WEBHOOK_SECRET", "shh")
    monkeypatch.setenv("DISCORD_WEBHOOK", "https://example.test/hook")
    monkeypatch.setenv("XDG_DATA_HOME", "/home/dev/.local/share")
    env = sandbox.child_env()
    assert "KIYORA_WEBHOOK_SECRET" not in env
    assert "DISCORD_WEBHOOK" not in env
    assert env["XDG_DATA_HOME"] == "/home/dev/.local/share"
    assert env["NO_COLOR"] == "1"
    assert env["PATH"].startswith("/")


def test_workspace_dir_is_stable_and_safe(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox.config, "CHAT_WORKSPACE_DIR", tmp_path)
    first = sandbox.workspace_dir("ses_abc/../../etc")
    second = sandbox.workspace_dir("ses_abc/../../etc")
    assert first == second
    assert first.parent == tmp_path
    assert "/" not in first.name
    assert first.name.startswith("ses_abc")


def _git_repo(path: Path) -> None:
    def run(*args: str) -> None:
        subprocess.run(
            ["git", *args],
            cwd=path,
            check=True,
            capture_output=True,
            text=True,
        )

    path.mkdir(parents=True)
    run("init", "-q")
    run("config", "user.email", "test@example.test")
    run("config", "user.name", "Test")
    (path / "README.md").write_text("hello\n")
    (path / ".gitignore").write_text("data/\n")
    run("add", ".")
    run("commit", "-q", "-m", "init")


def test_ensure_workspace_clones_and_drops_the_remote(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    _git_repo(repo)
    monkeypatch.setattr(sandbox.config, "BASE_DIR", repo)
    monkeypatch.setattr(sandbox.config, "CHAT_WORKSPACE_DIR", tmp_path / "workspaces")

    first = sandbox.ensure_workspace("ses_test1")
    assert (first / ".git").exists()
    assert (first / "README.md").read_text() == "hello\n"
    assert subprocess.run(
        ["git", "remote"], cwd=first, capture_output=True, text=True
    ).stdout.strip() == ""
    branch = subprocess.run(
        ["git", "branch", "--show-current"], cwd=first, capture_output=True, text=True
    ).stdout.strip()
    assert branch == "kira/ses_test1"

    second = sandbox.ensure_workspace("ses_test1")
    assert second == first
    assert not list((tmp_path / "workspaces").glob(".staging-*"))


def test_guide_runtime_is_repository_free(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / ".opencode/agents").mkdir(parents=True)
    (repo / ".opencode/agents/kira-guide.md").write_text("guide")
    (repo / ".opencode/agents/kira-admin.md").write_text("admin")
    skill = repo / ".opencode/skills/prompt-craft"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("skill")
    plugin = repo / ".opencode/plugins/kiyora"
    plugin.mkdir(parents=True)
    (plugin / "index.ts").write_text("plugin")
    monkeypatch.setattr(sandbox.config, "BASE_DIR", repo)
    monkeypatch.setattr(sandbox.config, "ASSETS_DIR", repo)
    monkeypatch.setattr(sandbox.config, "CHAT_GUIDE_DIR", tmp_path / "guide")

    root = sandbox.ensure_guide_root("ses_x")
    assert (root / ".opencode/agents/kira-guide.md").read_text() == "guide"
    assert not (root / ".opencode/agents/kira-admin.md").exists()
    assert (root / ".opencode/plugins/kiyora/index.ts").read_text() == "plugin"
    assert (root / "data/chat").is_dir()
    config = (root / ".opencode/opencode.json").read_text()
    assert "plugins" not in config
    assert "assistant-map" not in config


def test_guide_runtime_stages_style_and_palette_skill(tmp_path, monkeypatch):
    import os

    repo = tmp_path / "repo"
    (repo / ".opencode/agents").mkdir(parents=True)
    (repo / ".opencode/agents/kira-guide.md").write_text("guide")
    skill = repo / ".opencode/skills/style-and-palette"
    skill.mkdir(parents=True)
    skill_file = skill / "SKILL.md"
    skill_file.write_text("style v1")
    monkeypatch.setattr(sandbox.config, "BASE_DIR", repo)
    monkeypatch.setattr(sandbox.config, "ASSETS_DIR", repo)
    monkeypatch.setattr(sandbox.config, "CHAT_GUIDE_DIR", tmp_path / "guide")

    root = sandbox.ensure_guide_root("ses_style")
    staged = root / ".opencode/skills/style-and-palette/SKILL.md"
    assert staged.read_text() == "style v1"

    skill_file.write_text("style v2")
    newer = skill_file.stat().st_mtime + 10
    os.utime(skill_file, (newer, newer))
    refreshed = sandbox.ensure_guide_root("ses_style")
    assert (refreshed / ".opencode/skills/style-and-palette/SKILL.md").read_text() == "style v2"


def test_guide_dir_is_stable_and_separate(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox.config, "CHAT_GUIDE_DIR", tmp_path / "guide")
    first = sandbox.guide_dir("ses_abc")
    second = sandbox.guide_dir("ses_abc")
    assert first == second
    assert first.parent == tmp_path / "guide"
    assert first.name.startswith("ses_abc")


def test_resolve_policy_picks_the_mode(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "enabled", lambda: True)
    monkeypatch.setattr(sandbox, "ensure_guide_root", lambda session_id: tmp_path / "guide")
    monkeypatch.setattr(sandbox, "ensure_workspace", lambda session_id: tmp_path / "clone")
    guide = sandbox.resolve_policy(admin=False, workspace=True, session_id=None)
    assert guide is not None and guide.mode == "guide"
    assert guide.root == tmp_path / "guide"
    readonly = sandbox.resolve_policy(admin=True, workspace=False, session_id="ses_1")
    assert readonly is not None and readonly.mode == "readonly"
    scoped = sandbox.resolve_policy(admin=True, workspace=True, session_id="ses_1")
    assert scoped is not None and scoped.mode == "workspace"


def test_installed_readonly_policy_uses_packaged_runtime(tmp_path, monkeypatch):
    package = tmp_path / "site-packages" / "app" / "resources"
    agents = package / ".opencode" / "agents"
    agents.mkdir(parents=True)
    (agents / "kira-admin.md").write_text("admin")
    (package / "docs").mkdir()
    (package / "docs" / "assistant-map.md").write_text("map")
    repo = tmp_path / "site-packages" / "app"
    monkeypatch.setattr(sandbox, "enabled", lambda: True)
    monkeypatch.setattr(sandbox.config, "BASE_DIR", repo)
    monkeypatch.setattr(sandbox.config, "ASSETS_DIR", package)
    monkeypatch.setattr(sandbox.config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(sandbox.config, "CHAT_DIR", tmp_path / "state" / "chat")
    monkeypatch.setattr(sandbox.config, "MODELS_DIR", tmp_path / "models")

    policy = sandbox.resolve_policy(admin=True, workspace=False, session_id="ses")

    assert policy is not None
    assert policy.root == package
    assert policy.repo == package
    assert (policy.root / ".opencode/agents/kira-admin.md").is_file()
    assert (policy.root / "docs/assistant-map.md").is_file()


def test_installed_workspace_is_rejected_explicitly(tmp_path, monkeypatch):
    package = tmp_path / "site-packages" / "app" / "resources"
    package.mkdir(parents=True)
    monkeypatch.setattr(sandbox, "enabled", lambda: True)
    monkeypatch.setattr(sandbox.config, "BASE_DIR", package.parent)
    monkeypatch.setattr(sandbox.config, "ASSETS_DIR", package)

    monkeypatch.setattr(sandbox, "enabled", lambda: False)
    with pytest.raises(sandbox.SandboxError, match="requires a Git checkout"):
        sandbox.resolve_policy(admin=True, workspace=True, session_id="ses")


def test_strict_sandbox_refuses_to_run_without_it(monkeypatch):
    monkeypatch.setattr(sandbox, "enabled", lambda: False)
    monkeypatch.setattr(sandbox, "required", lambda: True)
    with pytest.raises(sandbox.SandboxError):
        sandbox.resolve_policy(admin=True, workspace=False, session_id="ses_1")


def test_wrap_requires_bubblewrap(monkeypatch, tmp_path):
    monkeypatch.setattr(sandbox, "bwrap_binary", lambda: None)
    with pytest.raises(sandbox.SandboxError):
        sandbox.wrap(["true"], _policy(tmp_path, "readonly"))
