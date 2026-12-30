"""
Where the API key comes from (feature 018, FR-002).

Only `LIMBER_ANTHROPIC_API_KEY`, from the environment or the gitignored `.env` at the repository root.
A personal key (`sk-ant-usr-…`) is not scoped to one workspace, so it also needs `LIMBER_ANTHROPIC_WORKSPACE_ID`,
read the same way and sent as the `anthropic-workspace-id` header (issue #114); workspace keys leave it unset.
The shell's `ANTHROPIC_API_KEY` is deliberately never read: on a developer's machine it can hold a token
the API rejects, and the assistant must not pick up a key nobody configured for Limber. The key is never
printed, logged, or returned in a status line.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

KEY_ENV = "LIMBER_ANTHROPIC_API_KEY"
WORKSPACE_ENV = "LIMBER_ANTHROPIC_WORKSPACE_ID"
ENV_FILE_ENV = "LIMBER_ENV_FILE"            # tests point this away from the real .env
DEFAULT_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


def _from_env_file(name: str = KEY_ENV) -> Optional[str]:
    path = Path(os.environ.get(ENV_FILE_ENV) or DEFAULT_ENV_FILE)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        key, sep, value = line.strip().partition("=")
        if sep and key.strip() == name:
            return value.strip().strip('"').strip("'") or None
    return None


def _setting(name: str) -> Optional[str]:
    return (os.environ.get(name) or "").strip() or _from_env_file(name)


def api_key() -> Optional[str]:
    return _setting(KEY_ENV)


def workspace_id() -> Optional[str]:
    """The workspace a personal key acts in; None for a key scoped to one workspace."""
    return _setting(WORKSPACE_ENV)


def available() -> bool:
    """With no key, every AI control is hidden and nothing is ever sent."""
    return api_key() is not None


def status_line() -> str:
    return "AI assistant: on" if available() else "AI assistant: off (no key)"
