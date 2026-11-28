"""Sandbox for running TARGET-REPO code. CONTRACT (other modules depend on these signatures):

    run_sandboxed(cmd, repo_root, timeout_s=None, network=False) -> ProcResult
        cmd[0] may be python_exe(repo_root). cwd is the repo root.
    python_exe(repo_root) -> str
        Python of the repo's isolated env, as seen by commands passed to run_sandboxed.
    ensure_env(repo_root, extras=("test",), extra_packages=()) -> ProcResult
        Create the env (.rfvenv inside the repo) and install the repo + test deps.

Modes (REPOFLOW_SANDBOX): 'docker' (default) | 'local' (runs on host, NOT isolated) | 'off'.
If docker is requested but unavailable, raise RepoFlowError - never silently fall back to local.

In docker mode the repo is bind-mounted at /repo; host paths under repo_root inside `cmd`
are rewritten to /repo paths. Paths outside the repo are NOT visible in the container.
"""

from __future__ import annotations

import functools
import os
import sys
import uuid
from collections.abc import Callable
from pathlib import Path

from repoflow.core.config import sandbox_mode
from repoflow.core.proc import SECRET_ENV, ProcResult, run
from repoflow.core.workspace import RepoFlowError

ENV_DIR = ".rfvenv"
CONTAINER_ROOT = "/repo"
DEFAULT_IMAGE = "python:3.12-slim"
DOCKER_UNAVAILABLE = (
    "Docker is not running. Start Docker Desktop, or set REPOFLOW_SANDBOX=local "
    "to run repo code on your machine (not isolated)."
)
# Local mode is NOT isolated: repo code runs as you. Do not even tell it where RepoFlow's private
# state (signing key, pending answers) lives. This is a speed bump, not a boundary.
LOCAL_UNSET_ENV = (*SECRET_ENV, "REPOFLOW_HOME", "REPOFLOW_WORKSPACE")
_OFF = "Running repo code is disabled (REPOFLOW_SANDBOX=off). Set REPOFLOW_SANDBOX=docker or local."


def _mode_error(mode: str) -> str:
    if mode == "off":
        return _OFF
    return f"Unknown REPOFLOW_SANDBOX={mode!r}. Use docker, local or off."


Runner = Callable[[list[str], int], ProcResult]


def docker_image() -> str:
    return os.environ.get("REPOFLOW_DOCKER_IMAGE", DEFAULT_IMAGE)


@functools.lru_cache(maxsize=1)
def docker_available() -> bool:
    """`docker info` succeeds (cached for the process lifetime)."""
    return run(["docker", "info", "--format", "{{.ServerVersion}}"], timeout_s=30).ok


def container_user() -> str:
    """Host uid:gid on POSIX so files in the bind mount stay owned by the user; 1000:1000 on Windows."""
    if hasattr(os, "getuid"):
        return f"{os.getuid()}:{os.getgid()}"
    return "1000:1000"


def _local_python(repo_root: Path) -> str:
    sub = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    return str(repo_root / ENV_DIR / sub)


def python_exe(repo_root: Path) -> str:
    mode = sandbox_mode()
    if mode == "local":
        return _local_python(repo_root)
    if mode == "docker":
        return f"{CONTAINER_ROOT}/{ENV_DIR}/bin/python"
    raise RepoFlowError(_mode_error(mode))


def env_flavor(repo_root: Path) -> str | None:
    """'windows' / 'linux' venv layout of an existing .rfvenv, or None if there is none."""
    env = repo_root / ENV_DIR
    if (env / "Scripts").is_dir():
        return "windows"
    if (env / "bin").is_dir():
        return "linux"
    return None


def _expected_flavor() -> str:
    if sandbox_mode() == "docker":
        return "linux"
    return "windows" if os.name == "nt" else "linux"


def check_env_flavor(repo_root: Path) -> None:
    """Fail clearly if .rfvenv was created in a different sandbox mode (Windows vs Linux venv)."""
    found = env_flavor(repo_root)
    if found and found != _expected_flavor():
        raise RepoFlowError(
            f"{repo_root / ENV_DIR} is a {found} venv but REPOFLOW_SANDBOX={sandbox_mode()} needs a "
            f"{_expected_flavor()} one. Delete the {ENV_DIR} folder and re-run setup_environment."
        )


def env_ready(repo_root: Path) -> bool:
    """True if the env exists in the layout the current mode expects."""
    if sandbox_mode() == "docker":
        return (repo_root / ENV_DIR / "bin").is_dir() and (repo_root / ENV_DIR / "pyvenv.cfg").exists()
    return Path(_local_python(repo_root)).exists()


def _to_container_arg(arg: str, root: str) -> str:
    idx = arg.find(root)
    if idx < 0:
        return arg
    rest = arg[idx + len(root) :].replace("\\", "/")
    return arg[:idx] + CONTAINER_ROOT + rest


def build_docker_cmd(
    cmd: list[str],
    repo_root: Path,
    image: str,
    network: bool = False,
    user: str | None = None,
    name: str | None = None,
) -> list[str]:
    """Pure: the `docker run` argv that executes `cmd` in an isolated, resource-limited container."""
    root = str(repo_root)
    argv = [
        "docker",
        "run",
        "--rm",
        "-i",
        "--mount",
        f"type=bind,source={root},target={CONTAINER_ROOT}",
    ]
    if (repo_root / ".git").is_dir():
        # Read-only: repo code must not plant hooks / config (e.g. core.fsmonitor) that host git would run.
        argv += ["--mount", f"type=bind,source={repo_root / '.git'},target={CONTAINER_ROOT}/.git,readonly"]
    argv += [
        "-w",
        CONTAINER_ROOT,
        "--network",
        "bridge" if network else "none",
        "--memory",
        "2g",
        "--memory-swap",
        "2g",  # swap == memory: no swap, else RAM limit is doubled
        "--cpus",
        "2",
        "--pids-limit",
        "512",
        "--security-opt",
        "no-new-privileges",
        "--cap-drop",
        "ALL",
        "--tmpfs",
        "/tmp:rw,exec,size=1g",
        "-e",
        "HOME=/tmp",
        "-e",
        "PIP_DISABLE_PIP_VERSION_CHECK=1",
        "-e",
        "PYTHONDONTWRITEBYTECODE=1",
    ]
    if user:
        argv += ["--user", user]
    if name:
        argv += ["--name", name]
    return argv + [image, *(_to_container_arg(a, root) for a in cmd)]


def _run_docker(cmd: list[str], repo_root: Path, timeout_s: int | None, network: bool) -> ProcResult:
    if not docker_available():
        raise RepoFlowError(DOCKER_UNAVAILABLE)
    name = f"repoflow-{uuid.uuid4().hex[:12]}"
    argv = build_docker_cmd(cmd, repo_root, docker_image(), network, container_user(), name)
    r = run(argv, timeout_s=timeout_s)
    if r.timed_out:  # killing the CLI does not stop the container
        run(["docker", "kill", name], timeout_s=30)
    r.command = cmd
    return r


def run_sandboxed(
    cmd: list[str], repo_root: Path, timeout_s: int | None = None, network: bool = False
) -> ProcResult:
    mode = sandbox_mode()
    if mode == "local":
        return run(cmd, cwd=repo_root, timeout_s=timeout_s, unset_env=LOCAL_UNSET_ENV)
    if mode == "docker":
        return _run_docker(cmd, repo_root, timeout_s, network)
    raise RepoFlowError(_mode_error(mode))


def _install(py: str, runner: Runner, extras: tuple[str, ...], extra_packages: tuple[str, ...]) -> ProcResult:
    target = "." + (f"[{','.join(extras)}]" if extras else "")
    r = runner([py, "-m", "pip", "install", "-q", "-e", target], 1800)
    if not r.ok and extras:  # extras may not exist; retry plain
        r = runner([py, "-m", "pip", "install", "-q", "-e", "."], 1800)
    pkgs = ["pytest", "coverage", *extra_packages]
    r2 = runner([py, "-m", "pip", "install", "-q", *pkgs], 900)
    return r2 if r.ok else r


def _ensure_local(repo_root: Path, extras: tuple[str, ...], extra_packages: tuple[str, ...]) -> ProcResult:
    if not env_ready(repo_root):
        r = run([sys.executable, "-m", "venv", str(repo_root / ENV_DIR)], cwd=repo_root)
        if not r.ok:
            return r

    def runner(cmd: list[str], t: int) -> ProcResult:
        return run(cmd, cwd=repo_root, timeout_s=t, unset_env=LOCAL_UNSET_ENV)

    return _install(_local_python(repo_root), runner, extras, extra_packages)


def _ensure_docker(repo_root: Path, extras: tuple[str, ...], extra_packages: tuple[str, ...]) -> ProcResult:
    if not env_ready(repo_root):
        # --copies: symlinks are unreliable on Windows/macOS bind mounts
        r = _run_docker(
            ["python", "-m", "venv", "--copies", f"{CONTAINER_ROOT}/{ENV_DIR}"], repo_root, 300, network=False
        )
        if not r.ok:
            return r

    def runner(cmd: list[str], t: int) -> ProcResult:
        return _run_docker(cmd, repo_root, t, network=True)

    return _install(python_exe(repo_root), runner, extras, extra_packages)


def ensure_env(
    repo_root: Path, extras: tuple[str, ...] = ("test",), extra_packages: tuple[str, ...] = ()
) -> ProcResult:
    mode = sandbox_mode()
    if mode not in ("local", "docker"):
        raise RepoFlowError(_mode_error(mode))
    check_env_flavor(repo_root)
    if mode == "local":
        return _ensure_local(repo_root, extras, extra_packages)
    return _ensure_docker(repo_root, extras, extra_packages)
