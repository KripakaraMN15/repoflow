"""Repo naming, local paths, cloning, current commit."""

from __future__ import annotations

import re
from pathlib import Path

from mcp.server.mcpserver.exceptions import ResourceError, ToolError

from .config import workspace_dir
from .proc import run

_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class RepoFlowError(ToolError, ResourceError):
    """Raise for user-facing errors; message must say what to do next.

    Subclasses the SDK's anticipated-error types so the message reaches the client
    (any other exception is reported only as a generic "Error executing tool")."""


def parse_repo(repo: str) -> str:
    """Accept 'owner/name' or a github.com URL; return 'owner/name'."""
    repo = repo.strip().removesuffix(".git").rstrip("/")
    m = re.match(r"^(?:https?://)?(?:www\.)?github\.com/([^/]+/[^/]+)", repo)
    if m:
        repo = m.group(1)
    if not _REPO_RE.match(repo) or ".." in repo:
        raise RepoFlowError(f"'{repo}' is not a valid repo. Use 'owner/name', e.g. 'pallets/flask'.")
    return repo


def repo_path(repo: str) -> Path:
    owner, name = parse_repo(repo).split("/")
    return workspace_dir() / owner / name


def ensure_cloned(repo: str, depth: int | None = None) -> Path:
    """Clone the upstream public repo if missing. Returns local path. Full history by default
    (blame/bisect need it)."""
    repo = parse_repo(repo)
    path = repo_path(repo)
    if (path / ".git").exists():
        _exclude_scratch(path)  # idempotent; adds patterns introduced after the clone was made
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["git", "clone", "--filter=blob:none"]
    if depth:
        cmd += ["--depth", str(depth)]
    cmd += [f"https://github.com/{repo}.git", str(path)]
    r = run(cmd, timeout_s=1800)
    if not r.ok:
        raise RepoFlowError(f"Clone of {repo} failed: {r.combined(2000)}")
    _exclude_scratch(path)
    return path


SCRATCH_PATTERNS = (".rfvenv/", ".repoflow-*", "*.egg-info/")  # egg-info: pip install -e in the sandbox


def _exclude_scratch(path: Path) -> None:
    """Keep RepoFlow's env and scratch files out of `git status` and commits (local-only ignore)."""
    exclude = path / ".git" / "info" / "exclude"
    try:
        exclude.parent.mkdir(parents=True, exist_ok=True)
        current = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
        missing = [p for p in SCRATCH_PATTERNS if p not in current.splitlines()]
        if missing:
            sep = "" if not current or current.endswith("\n") else "\n"
            exclude.write_text(current + sep + "\n".join(missing) + "\n", encoding="utf-8")
    except OSError:
        pass  # best effort; contribute also excludes these paths when staging


def head_commit(path: Path) -> str:
    r = run(["git", "rev-parse", "HEAD"], cwd=path)
    return r.stdout.strip() if r.ok else "unknown"


def rel(path: Path, root: Path) -> str:
    """Repo-relative, forward slashes."""
    return path.resolve().relative_to(root.resolve()).as_posix()
