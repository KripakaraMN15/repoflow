"""The ONE way RepoFlow runs external commands. Never use shell=True anywhere."""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .config import MAX_OUTPUT_CHARS, default_timeout_s

SECRET_ENV = ("GITHUB_TOKEN", "GH_TOKEN", "GITHUB_PAT", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")
"""Credentials never passed to target-repo code."""


@dataclass
class ProcResult:
    command: list[str]
    exit_code: int | None  # None on timeout
    stdout: str
    stderr: str
    duration_s: float
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_code == 0

    def combined(self, limit: int = MAX_OUTPUT_CHARS) -> str:
        return trim(self.stdout + ("\n" + self.stderr if self.stderr else ""), limit)


def trim(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    """Keep head and tail; failures usually show at the end."""
    if len(text) <= limit:
        return text
    half = limit // 2
    return text[:half] + f"\n... [{len(text) - limit} chars trimmed] ...\n" + text[-half:]


def run(
    cmd: list[str],
    cwd: str | Path | None = None,
    timeout_s: int | None = None,
    env: dict[str, str] | None = None,
    unset_env: tuple[str, ...] = (),
) -> ProcResult:
    """Run trusted tooling (git, uv, docker CLI) on the host. `unset_env` names host variables
    that must not reach the child process (e.g. credentials)."""
    full_env = {**os.environ, **(env or {})}
    for k in unset_env:
        full_env.pop(k, None)
    full_env.setdefault("GIT_TERMINAL_PROMPT", "0")
    start = time.monotonic()
    try:
        p = subprocess.run(
            cmd,
            cwd=cwd,
            env=full_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s or default_timeout_s(),
        )
        return ProcResult(cmd, p.returncode, p.stdout, p.stderr, time.monotonic() - start)
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = e.stderr.decode(errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
        return ProcResult(cmd, None, out, err, time.monotonic() - start, timed_out=True)
    except FileNotFoundError as e:
        return ProcResult(cmd, 127, "", str(e), time.monotonic() - start)


def run_untrusted(
    cmd: list[str],
    repo_root: str | Path,
    timeout_s: int | None = None,
    network: bool = False,
) -> ProcResult:
    """Run code FROM THE TARGET REPO (tests, installs).

    Dispatches to the sandbox (Docker) unless REPOFLOW_SANDBOX=local.
    `cmd` runs with cwd = repo root. Implemented in repoflow.sandbox.docker.
    """
    from repoflow.core import hooks
    from repoflow.sandbox.docker import run_sandboxed  # late import: module owned by sandbox agent

    with hooks.untrusted_run():  # add-ons may check that repo code changed nothing it must not
        return run_sandboxed(cmd, Path(repo_root), timeout_s=timeout_s, network=network)
