"""Settings from environment variables. Keep all knobs here."""

from __future__ import annotations

import os
from pathlib import Path


def workspace_dir() -> Path:
    """Where repos are cloned. REPOFLOW_WORKSPACE overrides ~/repoflow-workspace."""
    p = Path(os.environ.get("REPOFLOW_WORKSPACE", Path.home() / "repoflow-workspace"))
    p.mkdir(parents=True, exist_ok=True)
    return p


def sandbox_mode() -> str:
    """'docker' (default when available), 'local', or 'off'. See sandbox/docker.py."""
    return os.environ.get("REPOFLOW_SANDBOX", "docker").lower()


def default_timeout_s() -> int:
    return int(os.environ.get("REPOFLOW_TIMEOUT_S", "900"))


MAX_OUTPUT_CHARS = 12_000
