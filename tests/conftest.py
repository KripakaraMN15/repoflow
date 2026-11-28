"""Shared test helpers: build each tiny git repo once per session, then copy it per test.

Spawning git is slow on Windows (hundreds of ms per call), so `repo_template(key, build)` runs
`build(root)` once per session into a cache dir and returns that dir; tests copy it with
`copy_repo(template, dest)` (a plain file copy, no git calls).
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
    "GIT_CONFIG_COUNT": "1",
    "GIT_CONFIG_KEY_0": "commit.gpgsign",
    "GIT_CONFIG_VALUE_0": "false",
}


def run_git(root: Path, *args: str, env: dict[str, str] | None = None) -> str:
    """Run git with a fixed identity (no `git config` calls needed); return stripped stdout."""
    full_env = {**os.environ, **GIT_ENV, **(env or {})}
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True, env=full_env
    ).stdout.strip()


def commit_all(root: Path, msg: str, env: dict[str, str] | None = None) -> None:
    run_git(root, "add", "-A", env=env)
    run_git(root, "commit", "-q", "-m", msg, env=env)


def copy_repo(template: Path, dest: Path) -> Path:
    shutil.copytree(template, dest, dirs_exist_ok=True)
    return dest


def _shrink(root: Path) -> None:
    """Fewer files to copy per test: drop sample hooks and pack loose objects."""
    git_dir = root / ".git"
    if not git_dir.is_dir():
        return
    for sample in (git_dir / "hooks").glob("*.sample"):
        sample.unlink()
    run_git(root, "repack", "-a", "-d", "-q")
    run_git(root, "prune-packed", "-q")


@pytest.fixture(scope="session")
def repo_template(tmp_path_factory) -> Callable[[str, Callable[[Path], object]], tuple[Path, object]]:
    """repo_template(key, build) -> (template_dir, build's return value), built once per key."""
    cache: dict[str, tuple[Path, object]] = {}

    def get(key: str, build: Callable[[Path], object]) -> tuple[Path, object]:
        if key not in cache:
            root = tmp_path_factory.mktemp(f"tpl-{key}")
            meta = build(root)
            _shrink(root)
            cache[key] = (root, meta)
        return cache[key]

    return get
