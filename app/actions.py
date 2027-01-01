"""Per-turn action tokens for Kira's stack tools.

The tool plugin in `.opencode/plugins/kiyora` can only reach Kiyora with the token
handed to its process. Each token is bound to one chat request and one mode, so
a tool call cannot outlive its turn or borrow another conversation's scope.
`stop` and `restart` are deliberately not in `TOOL_OPS`: they kill in-flight
work, so the Settings power toggle keeps that decision.
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass

from . import agent_tools

TOOL_OPS = frozenset({"status", "doctor", "logs", "start", "free", "retry"})

# Generation and Studio tools come from the same definitions as `kiyora mcp`, with
# stricter limits: no paid profiles (those stay a UI decision), a short wait.
KIRA_TOOL_SETTINGS = agent_tools.Settings(
    url="http://kiyora.internal",
    max_queue=8,
    max_wait_s=120,
    source="kira",
    link_base="",
)
AGENT_OPS = frozenset(
    tool.name for tool in agent_tools.tools(KIRA_TOOL_SETTINGS, kira=True)
)
TOKEN_TTL_S = 2 * 60 * 60

_lock = threading.Lock()
_tokens: dict[str, ActionContext] = {}


@dataclass(frozen=True)
class ActionContext:
    token: str
    mode: str
    admin: bool
    workspace: bool
    session_id: str | None
    request_id: str
    created_at: float
    attachments: tuple[str, ...] = ()


def issue(
    *,
    mode: str,
    admin: bool,
    workspace: bool,
    session_id: str | None,
    request_id: str,
    attachments: tuple[str, ...] = (),
) -> str:
    token = secrets.token_urlsafe(24)
    context = ActionContext(
        token=token,
        mode=mode,
        admin=admin,
        workspace=workspace,
        session_id=session_id,
        request_id=request_id,
        created_at=time.time(),
        attachments=tuple(str(path) for path in attachments),
    )
    with _lock:
        _prune()
        _tokens[token] = context
    return token


def revoke(token: str | None) -> None:
    if not token:
        return
    with _lock:
        _tokens.pop(token, None)


def resolve(token: str | None) -> ActionContext | None:
    if not token:
        return None
    with _lock:
        context = _tokens.get(token)
        if context is None:
            return None
        if time.time() - context.created_at > TOKEN_TTL_S:
            _tokens.pop(token, None)
            return None
        return context


def allows(context: ActionContext, op: str) -> bool:
    """Every mode may run the safe recovery and Studio ops; stop/restart never appear."""
    return (op in TOOL_OPS or op in AGENT_OPS) and bool(context.request_id)


def _prune() -> None:
    cutoff = time.time() - TOKEN_TTL_S
    for token, context in list(_tokens.items()):
        if context.created_at < cutoff:
            _tokens.pop(token, None)
